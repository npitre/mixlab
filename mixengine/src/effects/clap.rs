// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! CLAP plugin host
//!
//! Plugins are found by id in the .clap files of CLAP_PATH, ~/.clap and
//! the system's clap directories (searched recursively, as the CLAP
//! specification asks).  A library is loaded and initialized once, and
//! never unloaded.
//!
//! Channels are mapped as for LADSPA and LV2: a plugin whose main input or
//! output has more than one channel runs as one instance taking the
//! track's channels (a mono track feeds both of a stereo input); a mono
//! one runs as one instance per channel.  The first other input (a
//! sidechain) is given what is sent there, else silence, as the others;
//! other outputs are dropped.
//!
//! Parameters are the plugin's, in its order, but for the hidden, read-only
//! and bypass ones (MixLab bypasses an effect itself).  Their values reach
//! the plugin as parameter events at the start of each run (sub-blocks
//! end at every envelope point, see Chain::process): sample-exact, as
//! LV2's controls.  CLAP has no units and no choice lists: a stepped
//! parameter of a few values whose texts are words is a choice, and a
//! unit is read from the text of the default value ("1000 Hz").
//!
//! Latency (clap.latency) is read once the plugin is active, and again
//! after a run that changed its parameters (a linear-phase mode, a
//! lookahead) or when it says it changed (latency.changed,
//! request_restart; LSP's do not): read then from the thread processing,
//! which the specification reserves to the main thread, rather than
//! restarting the plugin (a restart cannot be done on the real-time
//! thread, and plugins return a stored value).  A plugin with that
//! extension is run once before mixing (Chain::learn_latency), so that
//! its settings' latency is known from the first frame.
//!
//! Threads: a plugin is created, activated and destroyed by whoever makes
//! and drops the chain (the control side), processed by the thread
//! mixing.  The host gives no thread-check extension, so plugins do not
//! assert which thread calls them.

use std::collections::HashMap;
use std::ffi::{CStr, CString, c_char, c_int, c_void};
use std::ops::Range;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Mutex, OnceLock};

use super::{Buffers, Effect, EffectDesc, MAX_FRAMES, ParamInfo, ParamKind, Sidechain};
use crate::bail;
use crate::error::Result;

// ----------------------------------------------------------------------
// The CLAP ABI (from the CLAP 1.2 headers: clap/entry.h, plugin.h,
// host.h, process.h, events.h, ext/params.h, ext/audio-ports.h,
// ext/latency.h, ext/log.h, ext/state.h, ext/tail.h)
// ----------------------------------------------------------------------

#[repr(C)]
#[derive(Clone, Copy)]
pub(crate) struct ClapVersion {
    pub major: u32,
    pub minor: u32,
    pub revision: u32,
}

const VERSION: ClapVersion = ClapVersion { major: 1, minor: 2, revision: 0 };

#[repr(C)]
pub(crate) struct PluginEntry {
    pub clap_version: ClapVersion,
    pub init: Option<unsafe extern "C" fn(*const c_char) -> bool>,
    pub deinit: Option<unsafe extern "C" fn()>,
    pub get_factory: Option<unsafe extern "C" fn(*const c_char) -> *const c_void>,
}

#[repr(C)]
pub(crate) struct PluginFactory {
    pub get_plugin_count: Option<unsafe extern "C" fn(*const PluginFactory) -> u32>,
    pub get_plugin_descriptor:
        Option<unsafe extern "C" fn(*const PluginFactory, u32) -> *const PluginDescriptor>,
    pub create_plugin: Option<unsafe extern "C" fn(*const PluginFactory, *const Host,
                                                   *const c_char) -> *const Plugin>,
}

#[repr(C)]
pub(crate) struct PluginDescriptor {
    pub clap_version: ClapVersion,
    pub id: *const c_char,
    pub name: *const c_char,
    pub vendor: *const c_char,
    pub url: *const c_char,
    pub manual_url: *const c_char,
    pub support_url: *const c_char,
    pub version: *const c_char,
    pub description: *const c_char,
    pub features: *const *const c_char,
}

#[repr(C)]
pub(crate) struct Plugin {
    pub desc: *const PluginDescriptor,
    pub plugin_data: *mut c_void,
    pub init: Option<unsafe extern "C" fn(*const Plugin) -> bool>,
    pub destroy: Option<unsafe extern "C" fn(*const Plugin)>,
    pub activate: Option<unsafe extern "C" fn(*const Plugin, f64, u32, u32) -> bool>,
    pub deactivate: Option<unsafe extern "C" fn(*const Plugin)>,
    pub start_processing: Option<unsafe extern "C" fn(*const Plugin) -> bool>,
    pub stop_processing: Option<unsafe extern "C" fn(*const Plugin)>,
    pub reset: Option<unsafe extern "C" fn(*const Plugin)>,
    pub process: Option<unsafe extern "C" fn(*const Plugin, *const Process) -> i32>,
    pub get_extension: Option<unsafe extern "C" fn(*const Plugin, *const c_char) -> *const c_void>,
    pub on_main_thread: Option<unsafe extern "C" fn(*const Plugin)>,
}

#[repr(C)]
pub(crate) struct Host {
    pub clap_version: ClapVersion,
    pub host_data: *mut c_void,
    pub name: *const c_char,
    pub vendor: *const c_char,
    pub url: *const c_char,
    pub version: *const c_char,
    pub get_extension: Option<unsafe extern "C" fn(*const Host, *const c_char) -> *const c_void>,
    pub request_restart: Option<unsafe extern "C" fn(*const Host)>,
    pub request_process: Option<unsafe extern "C" fn(*const Host)>,
    pub request_callback: Option<unsafe extern "C" fn(*const Host)>,
}

#[repr(C)]
pub(crate) struct AudioBuffer {
    pub data32: *mut *mut f32,
    pub data64: *mut *mut f64,
    pub channel_count: u32,
    pub latency: u32,
    pub constant_mask: u64,
}

#[repr(C)]
pub(crate) struct Process {
    pub steady_time: i64,
    pub frames_count: u32,
    pub transport: *const c_void,
    pub audio_inputs: *const AudioBuffer,
    pub audio_outputs: *mut AudioBuffer,
    pub audio_inputs_count: u32,
    pub audio_outputs_count: u32,
    pub in_events: *const InputEvents,
    pub out_events: *const OutputEvents,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub(crate) struct EventHeader {
    pub size: u32,
    pub time: u32,
    pub space_id: u16,
    pub type_: u16,
    pub flags: u32,
}

pub(crate) const CORE_EVENT_SPACE_ID: u16 = 0;
pub(crate) const EVENT_PARAM_VALUE: u16 = 5;

#[repr(C)]
#[derive(Clone, Copy)]
pub(crate) struct ParamValueEvent {
    pub header: EventHeader,
    pub param_id: u32,
    pub cookie: *mut c_void,
    pub note_id: i32,
    pub port_index: i16,
    pub channel: i16,
    pub key: i16,
    pub value: f64,
}

#[repr(C)]
pub(crate) struct InputEvents {
    pub ctx: *mut c_void,
    pub size: Option<unsafe extern "C" fn(*const InputEvents) -> u32>,
    pub get: Option<unsafe extern "C" fn(*const InputEvents, u32) -> *const EventHeader>,
}

#[repr(C)]
pub(crate) struct OutputEvents {
    pub ctx: *mut c_void,
    pub try_push: Option<unsafe extern "C" fn(*const OutputEvents, *const EventHeader) -> bool>,
}

pub(crate) const NAME_SIZE: usize = 256;
pub(crate) const PATH_SIZE: usize = 1024;

pub(crate) const PARAM_IS_STEPPED: u32 = 1 << 0;
pub(crate) const PARAM_IS_HIDDEN: u32 = 1 << 2;
pub(crate) const PARAM_IS_READONLY: u32 = 1 << 3;
pub(crate) const PARAM_IS_BYPASS: u32 = 1 << 4;
pub(crate) const PARAM_IS_ENUM: u32 = 1 << 16;

#[repr(C)]
pub(crate) struct ClapParamInfo {
    pub id: u32,
    pub flags: u32,
    pub cookie: *mut c_void,
    pub name: [c_char; NAME_SIZE],
    pub module: [c_char; PATH_SIZE],
    pub min_value: f64,
    pub max_value: f64,
    pub default_value: f64,
}

#[repr(C)]
pub(crate) struct PluginParams {
    pub count: Option<unsafe extern "C" fn(*const Plugin) -> u32>,
    pub get_info: Option<unsafe extern "C" fn(*const Plugin, u32, *mut ClapParamInfo) -> bool>,
    pub get_value: Option<unsafe extern "C" fn(*const Plugin, u32, *mut f64) -> bool>,
    pub value_to_text:
        Option<unsafe extern "C" fn(*const Plugin, u32, f64, *mut c_char, u32) -> bool>,
    pub text_to_value:
        Option<unsafe extern "C" fn(*const Plugin, u32, *const c_char, *mut f64) -> bool>,
    pub flush: Option<unsafe extern "C" fn(*const Plugin, *const InputEvents, *const OutputEvents)>,
}

pub(crate) const AUDIO_PORT_IS_MAIN: u32 = 1 << 0;

#[repr(C)]
pub(crate) struct AudioPortInfo {
    pub id: u32,
    pub name: [c_char; NAME_SIZE],
    pub flags: u32,
    pub channel_count: u32,
    pub port_type: *const c_char,
    pub in_place_pair: u32,
}

#[repr(C)]
pub(crate) struct PluginAudioPorts {
    pub count: Option<unsafe extern "C" fn(*const Plugin, bool) -> u32>,
    pub get: Option<unsafe extern "C" fn(*const Plugin, u32, bool, *mut AudioPortInfo) -> bool>,
}

#[repr(C)]
pub(crate) struct PluginLatency {
    pub get: Option<unsafe extern "C" fn(*const Plugin) -> u32>,
}

#[repr(C)]
struct HostLog {
    log: unsafe extern "C" fn(*const Host, i32, *const c_char),
}

#[repr(C)]
struct HostParams {
    rescan: unsafe extern "C" fn(*const Host, u32),
    clear: unsafe extern "C" fn(*const Host, u32, u32),
    request_flush: unsafe extern "C" fn(*const Host),
}

#[repr(C)]
struct HostLatency {
    changed: unsafe extern "C" fn(*const Host),
}

#[repr(C)]
struct HostState {
    mark_dirty: unsafe extern "C" fn(*const Host),
}

#[repr(C)]
struct HostTail {
    changed: unsafe extern "C" fn(*const Host),
}

#[repr(C)]
struct HostAudioPorts {
    is_rescan_flag_supported: unsafe extern "C" fn(*const Host, u32) -> bool,
    rescan: unsafe extern "C" fn(*const Host, u32),
}

const PLUGIN_FACTORY_ID: &CStr = crate::cstr!("clap.plugin-factory");
const EXT_PARAMS: &CStr = crate::cstr!("clap.params");
const EXT_AUDIO_PORTS: &CStr = crate::cstr!("clap.audio-ports");
const EXT_LATENCY: &CStr = crate::cstr!("clap.latency");

// ----------------------------------------------------------------------
// The host given to plugins
// ----------------------------------------------------------------------

/// What a plugin tells its host (host_data): read by the instance
#[derive(Default)]
struct Requests {
    /// The latency may have changed (latency.changed, request_restart)
    latency: AtomicBool,
}

unsafe fn requests<'a>(host: *const Host) -> Option<&'a Requests> {
    unsafe { (host.as_ref()?.host_data as *const Requests).as_ref() }
}

unsafe extern "C" fn host_get_extension(_h: *const Host, id: *const c_char) -> *const c_void {
    static LOG: HostLog = HostLog { log: host_log };
    static PARAMS: HostParams = HostParams { rescan: host_rescan, clear: host_clear,
                                             request_flush: host_nothing };
    static LATENCY: HostLatency = HostLatency { changed: host_latency_changed };
    static STATE: HostState = HostState { mark_dirty: host_nothing };
    static TAIL: HostTail = HostTail { changed: host_nothing };
    static PORTS: HostAudioPorts = HostAudioPorts { is_rescan_flag_supported: host_no_flag,
                                                    rescan: host_rescan };
    if id.is_null() {
        return std::ptr::null();
    }
    match unsafe { CStr::from_ptr(id) }.to_bytes() {
        b"clap.log" => &LOG as *const HostLog as *const c_void,
        b"clap.params" => &PARAMS as *const HostParams as *const c_void,
        b"clap.latency" => &LATENCY as *const HostLatency as *const c_void,
        b"clap.state" => &STATE as *const HostState as *const c_void,
        b"clap.tail" => &TAIL as *const HostTail as *const c_void,
        b"clap.audio-ports" => &PORTS as *const HostAudioPorts as *const c_void,
        _ => std::ptr::null(),
    }
}

unsafe extern "C" fn host_log(_h: *const Host, _severity: i32, _msg: *const c_char) {}

unsafe extern "C" fn host_rescan(_h: *const Host, _flags: u32) {}

unsafe extern "C" fn host_clear(_h: *const Host, _id: u32, _flags: u32) {}

unsafe extern "C" fn host_nothing(_h: *const Host) {}

unsafe extern "C" fn host_no_flag(_h: *const Host, _flag: u32) -> bool {
    false
}

unsafe extern "C" fn host_latency_changed(h: *const Host) {
    if let Some(r) = unsafe { requests(h) } {
        r.latency.store(true, Ordering::Release);
    }
}

/// A restart is asked when something that needs reactivating changed,
/// the latency first among them
unsafe extern "C" fn host_request_restart(h: *const Host) {
    unsafe { host_latency_changed(h) };
}

/// Each instance gets its own host (host_data: its requests)
fn new_host(requests: &Requests) -> Box<Host> {
    Box::new(Host {
        clap_version: VERSION,
        host_data: requests as *const Requests as *mut c_void,
        name: crate::cstr!("MixLab").as_ptr(),
        vendor: crate::cstr!("MixLab").as_ptr(),
        url: crate::cstr!("").as_ptr(),
        version: crate::cstr!("1").as_ptr(),
        get_extension: Some(host_get_extension),
        request_restart: Some(host_request_restart),
        request_process: Some(host_nothing),
        request_callback: Some(host_nothing),
    })
}

// ----------------------------------------------------------------------
// Finding plugins
// ----------------------------------------------------------------------

/// A plugin found: its factory and descriptor (static data of a library
/// never unloaded)
#[derive(Clone, Copy)]
struct Found {
    factory: *const PluginFactory,
    desc: *const PluginDescriptor,
}
unsafe impl Send for Found {}
unsafe impl Sync for Found {}

extern "C" {
    fn dlopen(file: *const c_char, mode: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, name: *const c_char) -> *mut c_void;
}

const RTLD_NOW: c_int = 2;

fn search_path() -> Vec<PathBuf> {
    let mut v: Vec<PathBuf> = std::env::var("CLAP_PATH").unwrap_or_default().split(':')
        .filter(|s| !s.is_empty()).map(PathBuf::from).collect();
    if let Some(home) = std::env::var_os("HOME") {
        v.push(Path::new(&home).join(".clap"));
    }
    for dir in ["/usr/lib64/clap", "/usr/lib/clap", "/usr/local/lib64/clap", "/usr/local/lib/clap"] {
        v.push(PathBuf::from(dir));
    }
    v
}

/// The .clap files under dir, sorted (a .clap may also be a directory:
/// a macOS bundle, not loaded)
fn clap_files(dir: &Path, out: &mut Vec<PathBuf>, depth: usize) {
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    let mut paths: Vec<PathBuf> = entries.flatten().map(|e| e.path()).collect();
    paths.sort();
    for p in paths {
        if p.extension().is_some_and(|e| e == "clap") && p.is_file() {
            out.push(p);
        } else if p.is_dir() && depth < 8 {
            clap_files(&p, out, depth + 1);
        }
    }
}

/// Adds the plugins of an entry (an initialized library's) to found
unsafe fn add_entry(entry: *const PluginEntry, path: &Path, found: &mut HashMap<String, Found>) {
    unsafe {
        let e = &*entry;
        if e.clap_version.major < 1 {
            return;
        }
        let (Some(init), Some(get_factory)) = (e.init, e.get_factory) else { return };
        let Ok(c) = CString::new(path.as_os_str().as_encoded_bytes()) else { return };
        if !init(c.as_ptr()) {
            return;
        }
        let factory = get_factory(PLUGIN_FACTORY_ID.as_ptr()) as *const PluginFactory;
        let Some(f) = factory.as_ref() else { return };
        let (Some(count), Some(get)) = (f.get_plugin_count, f.get_plugin_descriptor) else { return };
        for i in 0..count(factory) {
            let d = get(factory, i);
            if d.is_null() || (*d).id.is_null() {
                continue;
            }
            let id = CStr::from_ptr((*d).id).to_string_lossy().into_owned();
            found.entry(id).or_insert(Found { factory, desc: d });
        }
    }
}

/// All plugins found, by id (scanned once; tests add theirs)
fn plugins() -> &'static Mutex<HashMap<String, Found>> {
    static PLUGINS: OnceLock<Mutex<HashMap<String, Found>>> = OnceLock::new();
    PLUGINS.get_or_init(|| super::quiet(|| {
        let mut found = HashMap::new();
        let mut files = Vec::new();
        for dir in search_path() {
            clap_files(&dir, &mut files, 0);
        }
        for f in files {
            let Ok(c) = CString::new(f.as_os_str().as_encoded_bytes()) else { continue };
            unsafe {
                let lib = dlopen(c.as_ptr(), RTLD_NOW);
                if lib.is_null() {
                    continue;
                }
                let entry = dlsym(lib, crate::cstr!("clap_entry").as_ptr()) as *const PluginEntry;
                if !entry.is_null() {
                    add_entry(entry, &f, &mut found);
                }
            }
        }
        Mutex::new(found)
    }))
}

/// A library's entry given directly (tests: a plugin built in)
#[cfg(test)]
pub(crate) fn add_test_entry(entry: &'static PluginEntry, path: &str) {
    let mut found = plugins().lock().unwrap();
    unsafe { add_entry(entry, Path::new(path), &mut found) };
}

fn find(id: &str) -> Result<Found> {
    match plugins().lock().unwrap().get(id) {
        Some(&f) => Ok(f),
        None => bail!("CLAP plugin {id} not found (CLAP_PATH, ~/.clap, /usr/lib*/clap)"),
    }
}

/// Ids of all CLAP plugins found
pub fn ids() -> Vec<String> {
    let mut v: Vec<String> = plugins().lock().unwrap().keys().cloned().collect();
    v.sort();
    v
}

fn text(p: *const c_char) -> String {
    if p.is_null() {
        return String::new();
    }
    unsafe { CStr::from_ptr(p) }.to_string_lossy().trim().to_string()
}

fn array_text(a: &[c_char]) -> String {
    let bytes: Vec<u8> = a.iter().take_while(|&&c| c != 0).map(|&c| c as u8).collect();
    String::from_utf8_lossy(&bytes).trim().to_string()
}

fn features(d: &PluginDescriptor) -> Vec<String> {
    let mut v = Vec::new();
    if d.features.is_null() {
        return v;
    }
    let mut i = 0;
    loop {
        let f = unsafe { *d.features.add(i) };
        if f.is_null() || i > 64 {
            break;
        }
        v.push(text(f).to_lowercase());
        i += 1;
    }
    v
}

/// The category shown for the plugin's features (as LV2's classes)
fn category(features: &[String]) -> String {
    for (names, category) in [(&["reverb"][..], "Reverb"), (&["delay"][..], "Delay"),
                              (&["compressor", "limiter", "expander", "gate",
                                 "transient-shaper"][..], "Dynamics"),
                              (&["equalizer"][..], "EQ"), (&["filter"][..], "Filter"),
                              (&["distortion"][..], "Distortion"),
                              (&["chorus", "flanger", "phaser", "tremolo"][..], "Modulator"),
                              (&["pitch-shifter", "pitch-correction"][..], "Pitch"),
                              (&["analyzer"][..], "Analyser")] {
        if features.iter().any(|f| names.contains(&f.as_str())) {
            return category.to_string();
        }
    }
    String::new()
}

// ----------------------------------------------------------------------
// A plugin made (its extensions, ports and parameters)
// ----------------------------------------------------------------------

/// A plugin created and initialized (destroyed when dropped)
struct Made {
    plugin: *const Plugin,
    params: *const PluginParams,
    latency: *const PluginLatency,
    // The host given to it, and what it asks through it (it may keep
    // pointers to both)
    _host: Box<Host>,
    requests: Box<Requests>,
    active: bool,
    processing: bool,
    /// A Linux Studio Plugins plugin (see lv2::display_only)
    lsp: bool,
}

// (kept by describers, used under their lock)
unsafe impl Send for Made {}

/// An audio port: its channels, and whether it is the main one
#[derive(Clone, Copy)]
struct Port {
    channels: usize,
    main: bool,
}

/// A parameter offered: its id and cookie
#[derive(Clone, Copy)]
struct Param {
    id: u32,
    cookie: *mut c_void,
}

impl Made {
    fn new(id: &str) -> Result<Made> {
        let f = find(id)?;
        let requests = Box::<Requests>::default();
        let host = new_host(&requests);
        let cid = CString::new(id).unwrap_or_default();
        let plugin = unsafe {
            match (*f.factory).create_plugin {
                Some(create) => create(f.factory, &*host, cid.as_ptr()),
                None => std::ptr::null(),
            }
        };
        if plugin.is_null() {
            bail!("CLAP plugin {id}: cannot create it");
        }
        let mut made = Made { plugin, params: std::ptr::null(), latency: std::ptr::null(),
                              _host: host, requests, active: false, processing: false,
                              lsp: id.starts_with("in.lsp-plug.") };
        unsafe {
            let p = &*plugin;
            if !p.init.is_some_and(|init| init(plugin)) {
                // (destroyed, as any plugin made, by drop)
                bail!("CLAP plugin {id}: cannot initialize it");
            }
            made.params = made.extension(EXT_PARAMS) as *const PluginParams;
            made.latency = made.extension(EXT_LATENCY) as *const PluginLatency;
        }
        Ok(made)
    }

    unsafe fn extension(&self, id: &CStr) -> *const c_void {
        unsafe {
            match (*self.plugin).get_extension {
                Some(get) => get(self.plugin, id.as_ptr()),
                None => std::ptr::null(),
            }
        }
    }

    /// Its audio ports, inputs or outputs
    fn ports(&self, input: bool) -> Vec<Port> {
        let mut v = Vec::new();
        unsafe {
            let ext = self.extension(EXT_AUDIO_PORTS) as *const PluginAudioPorts;
            let Some(ext) = ext.as_ref() else { return v };
            let (Some(count), Some(get)) = (ext.count, ext.get) else { return v };
            for i in 0..count(self.plugin, input) {
                let mut info: AudioPortInfo = std::mem::zeroed();
                if get(self.plugin, i, input, &mut info) {
                    v.push(Port { channels: info.channel_count as usize,
                                  main: info.flags & AUDIO_PORT_IS_MAIN != 0 });
                }
            }
        }
        v
    }

    /// The parameters offered, with what the UI shows of them
    fn parameters(&self) -> Vec<(Param, ParamInfo)> {
        let mut v = Vec::new();
        unsafe {
            let Some(ext) = self.params.as_ref() else { return v };
            let (Some(count), Some(get_info)) = (ext.count, ext.get_info) else { return v };
            for i in 0..count(self.plugin) {
                let mut info: ClapParamInfo = std::mem::zeroed();
                if !get_info(self.plugin, i, &mut info)
                    || info.flags & (PARAM_IS_HIDDEN | PARAM_IS_READONLY | PARAM_IS_BYPASS) != 0 {
                    continue;
                }
                v.push((Param { id: info.id, cookie: info.cookie }, self.param_info(&info)));
            }
        }
        // Names are how projects keep values (align_parameters): one that
        // another has too is given its module ("Band 2/Gain"), else its id
        let count = |v: &[(Param, ParamInfo)], name: &str| v.iter().filter(|(_, p)| p.name == name)
            .count();
        let modules = self.modules();
        for k in 0..v.len() {
            if count(&v, &v[k].1.name) > 1 {
                let module = modules.get(&v[k].0.id).map(String::as_str).unwrap_or("");
                if !module.is_empty() {
                    v[k].1.name = format!("{module}/{}", v[k].1.name);
                }
            }
        }
        for k in 0..v.len() {
            if count(&v, &v[k].1.name) > 1 {
                v[k].1.name = format!("{} ({})", v[k].1.name, v[k].0.id);
            }
        }
        v
    }

    /// Each parameter's module (what it belongs to, "Band 2"; DPF
    /// plugins put a symbol there), by id
    fn modules(&self) -> HashMap<u32, String> {
        let mut m = HashMap::new();
        unsafe {
            let Some(ext) = self.params.as_ref() else { return m };
            let (Some(count), Some(get_info)) = (ext.count, ext.get_info) else { return m };
            for i in 0..count(self.plugin) {
                let mut info: ClapParamInfo = std::mem::zeroed();
                if get_info(self.plugin, i, &mut info) {
                    m.insert(info.id, array_text(&info.module).trim_matches('/').to_string());
                }
            }
        }
        m
    }

    /// value as the plugin writes it ("1.00 kHz"), None if it does not
    fn value_text(&self, id: u32, value: f64) -> Option<String> {
        unsafe {
            let to_text = self.params.as_ref()?.value_to_text?;
            let mut buf = [0 as c_char; 128];
            if !to_text(self.plugin, id, value, buf.as_mut_ptr(), buf.len() as u32) {
                return None;
            }
            buf[buf.len() - 1] = 0;
            Some(array_text(&buf))
        }
    }

    fn param_info(&self, info: &ClapParamInfo) -> ParamInfo {
        let mut full = array_text(&info.name);
        if full.is_empty() {
            full = format!("{}", info.id);
        }
        let (lo, hi) = (info.min_value, info.max_value);
        // (LSP's spectrum analyses for its window: off, as with LV2)
        let default = if self.lsp && super::lv2::lsp_display_switch(&full) {
            0.0
        } else {
            info.default_value as f32
        };
        let mut p = ParamInfo::new(&full, default, lo as f32, hi as f32);
        // The plugin writes its values (MixLab shows its texts): many
        // give a fraction of their range rather than the value itself
        p.texts = self.value_text(info.id, info.default_value).is_some();
        let stepped = info.flags & PARAM_IS_STEPPED != 0;
        let integers = lo.fract() == 0.0 && hi.fract() == 0.0 && hi - lo > 1.0 && hi - lo <= 64.0;
        if stepped && integers {
            // Each value: named with words, a choice
            p.kind = ParamKind::Integer;
            let labels: Vec<(f32, String)> = (lo as i64..=hi as i64)
                .filter_map(|v| Some((v as f32, self.value_text(info.id, v as f64)?)))
                .collect();
            let words = labels.iter().any(|(_, t)| t.parse::<f64>().is_err());
            if words && labels.len() as f64 == hi - lo + 1.0 {
                p.kind = ParamKind::Choice;
                p.choices = labels;
            }
        } else if stepped {
            // Off and on, or values spread over the range (a fraction):
            // what the plugin calls them, along it
            let runs = if p.texts { self.runs(info.id, lo, hi) } else { Vec::new() };
            let enumeration = info.flags & PARAM_IS_ENUM != 0;
            if runs.len() == 2 && !enumeration && runs.iter().all(|(_, t)| on_off(t))
                || runs.is_empty() {
                p.kind = if hi - lo == 1.0 { ParamKind::Toggle } else { ParamKind::Integer };
            } else if runs.len() >= 2 {
                p.kind = ParamKind::Choice;
                p.choices = runs;
            } else {
                p.kind = ParamKind::Integer;
            }
        } else if let Some(t) = self.value_text(info.id, info.default_value) {
            // A unit, when the values are the plugin's own (not a fraction)
            let plain = |v: f64| self.value_text(info.id, v).and_then(|t| number_of(&t))
                .is_some_and(|n| (n - v).abs() <= 1e-3 * v.abs().max(1.0));
            if plain(lo) && plain(hi) {
                p.unit = unit_of(&t);
                p.logarithmic = matches!(p.unit.as_deref(), Some("Hz") | Some("kHz")) && lo > 0.0;
            }
        }
        p
    }

    /// The texts of a stepped parameter along its range, each with the
    /// value that gives it (the ends for the first and last, else the
    /// middle of where it is written); none for more than CHOICES_MAX.
    /// Read at COARSE points, then where the text changes, narrowed down
    /// by halves.
    fn runs(&self, id: u32, lo: f64, hi: f64) -> Vec<(f32, String)> {
        const COARSE: usize = 48;
        const NARROW: usize = 8;
        let at = |v: f64| self.value_text(id, v);
        let mut points = Vec::with_capacity(COARSE + 1);
        for k in 0..=COARSE {
            let v = lo + (hi - lo) * k as f64 / COARSE as f64;
            let Some(t) = at(v) else { return Vec::new() };
            points.push((v, t));
        }
        // Each change of text: where it is, within (hi - lo) / COARSE / 2^NARROW
        let mut bounds: Vec<(f64, String)> = Vec::new();
        for w in points.windows(2) {
            let ((mut a, ref ta), (mut b, ref tb)) = (w[0].clone(), w[1].clone());
            if ta == tb {
                continue;
            }
            for _ in 0..NARROW {
                let m = (a + b) / 2.0;
                match at(m) {
                    Some(t) if t == *ta => a = m,
                    Some(t) if t == *tb => b = m,
                    // (a third text in between: kept, as a run of its own)
                    Some(t) => {
                        bounds.push((m, t));
                        a = m;
                    }
                    None => return Vec::new(),
                }
            }
            bounds.push((b, tb.clone()));
            if bounds.len() >= CHOICES_MAX {
                return Vec::new();
            }
        }
        // Runs: from lo or a boundary to the next boundary or hi
        let mut starts = vec![(lo, points[0].1.clone())];
        starts.extend(bounds);
        let n = starts.len();
        (0..n).map(|k| {
            let v = if k == 0 {
                lo
            } else if k == n - 1 {
                hi
            } else {
                (starts[k].0 + starts[k + 1].0) / 2.0
            };
            (v as f32, starts[k].1.clone())
        }).collect()
    }
}

/// Most choices a stepped parameter is shown as
const CHOICES_MAX: usize = 64;

/// Whether a value's text says off or on
fn on_off(text: &str) -> bool {
    ["off", "on", "no", "yes", "false", "true", "disabled", "enabled", "0", "1"]
        .contains(&text.trim().to_lowercase().as_str())
}

/// The number a value's text starts with ("16.0 Hz": 16)
fn number_of(text: &str) -> Option<f64> {
    let t = text.trim();
    let end = t.find(|c: char| !(c.is_ascii_digit() || "+-.,eE".contains(c))).unwrap_or(t.len());
    t[..end].replace(',', ".").parse().ok()
}

/// The unit of a value written with one ("1000 Hz", "-6.0 dB", "50%")
fn unit_of(text: &str) -> Option<String> {
    let t = text.trim();
    let split = t.find(|c: char| !(c.is_ascii_digit() || "+-.,".contains(c)))?;
    let (number, unit) = t.split_at(split);
    let unit = unit.trim();
    if number.is_empty() || number.replace(',', ".").parse::<f64>().is_err() {
        return None;
    }
    const UNITS: [&str; 12] = ["dB", "Hz", "kHz", "ms", "s", "%", "dBFS", "cents", "semitones",
                               "st", "samples", "Q"];
    UNITS.iter().find(|u| u.eq_ignore_ascii_case(unit)).map(|u| u.to_string())
}

impl Drop for Made {
    fn drop(&mut self) {
        unsafe {
            let p = &*self.plugin;
            if self.processing {
                if let Some(stop) = p.stop_processing {
                    stop(self.plugin);
                }
            }
            if self.active {
                if let Some(deactivate) = p.deactivate {
                    deactivate(self.plugin);
                }
            }
            if let Some(destroy) = p.destroy {
                destroy(self.plugin);
            }
        }
    }
}

/// What a plugin is: its main ports' channels, all its ports, its
/// parameters
struct Shape {
    ins: Vec<Port>,
    outs: Vec<Port>,
    main_in: usize,
    main_out: usize,
    params: Vec<(Param, ParamInfo)>,
}

impl Shape {
    fn of(made: &Made, id: &str) -> Result<Shape> {
        let (ins, outs) = (made.ports(true), made.ports(false));
        let main = |ports: &[Port]| ports.iter().position(|p| p.main)
            .or(if ports.is_empty() { None } else { Some(0) });
        let (Some(main_in), Some(main_out)) = (main(&ins), main(&outs)) else {
            bail!("CLAP plugin {id} has no audio input or output");
        };
        if ins[main_in].channels == 0 || outs[main_out].channels == 0 {
            bail!("CLAP plugin {id} has no audio input or output");
        }
        Ok(Shape { ins, outs, main_in, main_out, params: made.parameters() })
    }

    /// One instance for all channels (its main ports have more than one)
    fn multi(&self) -> bool {
        self.ins[self.main_in].channels > 1 || self.outs[self.main_out].channels > 1
    }

    /// Its sidechain input: the first that is not the main one; with a
    /// stereo main input, two of one channel are its left and right sides
    /// (LSP's stereo multiband plugins)
    fn side_in(&self) -> Vec<usize> {
        let others: Vec<usize> = (0..self.ins.len())
            .filter(|&k| k != self.main_in && self.ins[k].channels > 0).collect();
        let pair = self.ins[self.main_in].channels == 2 && others.len() == 2
            && others.iter().all(|&k| self.ins[k].channels == 1);
        others.into_iter().take(if pair { 2 } else { 1 }).collect()
    }

    fn channels_out(&self, ch: usize) -> usize {
        if self.multi() { self.outs[self.main_out].channels.min(2) } else { ch }
    }
}

/// What describe and the catalog give, by id (a plugin is made to know it)
fn shape_cache() -> &'static Mutex<HashMap<String, std::result::Result<CachedShape, String>>> {
    static CACHE: OnceLock<Mutex<HashMap<String, std::result::Result<CachedShape, String>>>> =
        OnceLock::new();
    CACHE.get_or_init(Mutex::default)
}

#[derive(Clone)]
struct CachedShape {
    audio_in: usize,
    audio_out: usize,
    sidechain: usize,
    channels_mono: usize,
    channels_stereo: usize,
    params: Vec<ParamInfo>,
}

fn cached(id: &str) -> Result<CachedShape> {
    if let Some(r) = shape_cache().lock().unwrap().get(id) {
        return r.clone().map_err(crate::error::Error);
    }
    // (found first: the search is quiet too, and quiet does not nest)
    plugins();
    let r = super::quiet(|| -> Result<CachedShape> {
        let made = Made::new(id)?;
        let s = Shape::of(&made, id)?;
        Ok(CachedShape { audio_in: s.ins[s.main_in].channels, audio_out: s.outs[s.main_out].channels,
                         sidechain: s.side_in().iter().map(|&k| s.ins[k].channels).sum::<usize>().min(2),
                         channels_mono: s.channels_out(1), channels_stereo: s.channels_out(2),
                         params: s.params.into_iter().map(|(_, p)| p).collect() })
    });
    shape_cache().lock().unwrap().insert(id.to_string(), r.clone().map_err(|e| e.0));
    r
}

pub fn describe(id: &str, _rate: u32) -> Result<Vec<ParamInfo>> {
    Ok(cached(id)?.params)
}

pub fn sidechain_channels(id: &str) -> Result<usize> {
    Ok(cached(id)?.sidechain)
}

pub fn output_channels(id: &str, ch: usize) -> Result<usize> {
    let s = cached(id)?;
    Ok(if ch >= 2 { s.channels_stereo } else { s.channels_mono })
}

/// A plugin made to write and read its parameters' values, by id (the
/// parameters offered: their CLAP ids)
type Describers = HashMap<String, Option<(Made, Vec<u32>)>>;

fn describers() -> &'static Mutex<Describers> {
    static D: OnceLock<Mutex<Describers>> = OnceLock::new();
    D.get_or_init(Mutex::default)
}

fn with_describer<T>(id: &str, index: usize, f: impl FnOnce(&Made, u32) -> Option<T>)
                     -> Option<T> {
    plugins();
    let mut map = describers().lock().unwrap();
    let entry = map.entry(id.to_string()).or_insert_with(|| super::quiet(|| {
        let made = Made::new(id).ok()?;
        let ids = made.parameters().into_iter().map(|(p, _)| p.id).collect();
        Some((made, ids))
    }));
    let (made, ids) = entry.as_ref()?;
    f(made, *ids.get(index)?)
}

/// A parameter's value as the plugin writes it ("1.00 kHz")
pub fn value_text(id: &str, index: usize, value: f64) -> Option<String> {
    // (quiet: plugins print what they cannot do, LSP when it cannot read
    // a text, which would garble a terminal UI)
    with_describer(id, index, |made, pid| super::quiet(|| made.value_text(pid, value)))
}

/// The value of a text as the plugin reads it ("1 kHz", "1000")
pub fn text_value(id: &str, index: usize, text: &str) -> Option<f64> {
    let c = CString::new(text).ok()?;
    with_describer(id, index, |made, pid| unsafe {
        let to_value = made.params.as_ref()?.text_to_value?;
        let mut v = 0.0;
        let read = super::quiet(|| to_value(made.plugin, pid, c.as_ptr(), &mut v));
        (read && v.is_finite()).then_some(v)
    })
}

/// The effects among the plugins (not the instruments) that have audio
/// inputs and outputs
pub fn catalog(_rate: u32) -> Vec<EffectDesc> {
    let found: Vec<(String, Found)> = plugins().lock().unwrap().iter()
        .map(|(k, v)| (k.clone(), *v)).collect();
    // One plugin of each library kept while the others are made: some
    // (LSP) load what they share with their first plugin and free it with
    // their last, which made each one take 50 ms rather than 2
    let mut libraries: HashMap<*const PluginFactory, Option<Made>> = HashMap::new();
    for (id, f) in &found {
        libraries.entry(f.factory).or_insert_with(|| super::quiet(|| Made::new(id).ok()));
    }
    let mut v: Vec<EffectDesc> = found.into_iter().filter_map(|(id, f)| {
        let d = unsafe { &*f.desc };
        let feats = features(d);
        if feats.iter().any(|f| f == "instrument" || f == "note-effect" || f == "note-detector") {
            return None;
        }
        let s = cached(&id).ok()?;
        Some(EffectDesc {
            kind: format!("clap:{id}"),
            name: text(d.name),
            maker: text(d.vendor),
            category: category(&feats),
            audio_in: s.audio_in,
            audio_out: s.audio_out,
            sidechain: s.sidechain,
            params: s.params,
        })
    }).collect();
    drop(libraries);
    v.sort_by(|a, b| a.kind.cmp(&b.kind));
    v
}

// ----------------------------------------------------------------------
// The effect
// ----------------------------------------------------------------------

/// The ports of one instance: buffers, and the pointers the plugin is
/// given to them
struct Ports {
    _data: Vec<Box<[f32]>>,
    /// Per port: its channels' pointers
    _channels: Vec<Box<[*mut f32]>>,
    buffers: Box<[AudioBuffer]>,
    /// The main port's channel pointers, the sidechain input's
    main: Vec<*mut f32>,
    side: Vec<*mut f32>,
}

impl Ports {
    fn new(ports: &[Port], main: usize, side: &[usize]) -> Ports {
        let mut data = Vec::new();
        let mut channels = Vec::new();
        let mut main_ptrs = Vec::new();
        let mut side_ptrs = Vec::new();
        let mut buffers = Vec::new();
        for (k, port) in ports.iter().enumerate() {
            let mut ptrs = Vec::new();
            for _ in 0..port.channels {
                let mut b = vec![0.0f32; MAX_FRAMES].into_boxed_slice();
                ptrs.push(b.as_mut_ptr());
                data.push(b);
            }
            if k == main {
                main_ptrs = ptrs.clone();
            } else if side.contains(&k) {
                side_ptrs.extend(&ptrs);
            }
            let mut ptrs = ptrs.into_boxed_slice();
            buffers.push(AudioBuffer { data32: ptrs.as_mut_ptr(), data64: std::ptr::null_mut(),
                                       channel_count: port.channels as u32, latency: 0,
                                       constant_mask: 0 });
            channels.push(ptrs);
        }
        Ports { _data: data, _channels: channels, buffers: buffers.into_boxed_slice(),
                main: main_ptrs, side: side_ptrs }
    }
}

struct Instance {
    made: Made,
    ins: Ports,
    outs: Ports,
}

/// The parameter changes given at the start of a run
struct Events {
    list: Vec<ParamValueEvent>,
}

unsafe extern "C" fn events_size(list: *const InputEvents) -> u32 {
    unsafe { (*((*list).ctx as *const Events)).list.len() as u32 }
}

unsafe extern "C" fn events_get(list: *const InputEvents, i: u32) -> *const EventHeader {
    let events = unsafe { &*((*list).ctx as *const Events) };
    match events.list.get(i as usize) {
        Some(e) => &e.header,
        None => std::ptr::null(),
    }
}

/// What the plugin sends back (gestures, its own changes) is dropped
unsafe extern "C" fn events_push(_list: *const OutputEvents, _e: *const EventHeader) -> bool {
    true
}

pub struct ClapEffect {
    instances: Vec<Instance>,
    params: Vec<Param>,
    values: Vec<f32>,
    defaults: Vec<f32>,
    /// Parameters changed since the last run
    changed: Vec<bool>,
    events: Box<Events>,
    in_events: Box<InputEvents>,
    out_events: Box<OutputEvents>,
    ch_in: usize,
    ch_out: usize,
    multi: bool,
    latency: usize,
    steady_time: i64,
    sidechain: Sidechain,
}

// Instances are used by one thread at a time
unsafe impl Send for ClapEffect {}

impl ClapEffect {
    pub fn new(id: &str, ch_in: usize, rate: u32) -> Result<Self> {
        // (found first: the search is quiet too, and quiet does not nest)
        plugins();
        super::quiet(|| Self::make(id, ch_in, rate))
    }

    fn make(id: &str, ch_in: usize, rate: u32) -> Result<Self> {
        let first = Made::new(id)?;
        let shape = Shape::of(&first, id)?;
        let multi = shape.multi();
        let count = if multi { 1 } else { ch_in };
        let mut events = Box::new(Events { list: Vec::with_capacity(shape.params.len()) });
        let in_events = Box::new(InputEvents { ctx: &mut *events as *mut Events as *mut c_void,
                                               size: Some(events_size), get: Some(events_get) });
        let out_events = Box::new(OutputEvents { ctx: std::ptr::null_mut(),
                                                 try_push: Some(events_push) });
        let defaults: Vec<f32> = shape.params.iter().map(|(_, p)| p.default).collect();
        let mut e = ClapEffect {
            instances: Vec::new(),
            params: shape.params.iter().map(|(p, _)| *p).collect(),
            values: defaults.clone(),
            changed: vec![true; defaults.len()],
            defaults,
            events, in_events, out_events,
            ch_in,
            ch_out: shape.channels_out(ch_in),
            multi,
            latency: 0,
            steady_time: 0,
            sidechain: Sidechain::new(),
        };
        let mut made = Some(first);
        for _ in 0..count {
            let mut m = match made.take() {
                Some(m) => m,
                None => Made::new(id)?,
            };
            unsafe {
                let activate = (*m.plugin).activate;
                if !activate.is_some_and(|a| a(m.plugin, rate as f64, 1, MAX_FRAMES as u32)) {
                    bail!("CLAP plugin {id}: cannot activate it");
                }
            }
            m.active = true;
            m.requests.latency.store(false, Ordering::Relaxed);
            let ins = Ports::new(&shape.ins, shape.main_in, &shape.side_in());
            let outs = Ports::new(&shape.outs, shape.main_out, &[]);
            e.instances.push(Instance { made: m, ins, outs });
        }
        e.latency = e.read_latency();
        Ok(e)
    }

    fn read_latency(&self) -> usize {
        let Some(inst) = self.instances.first() else { return 0 };
        unsafe {
            match inst.made.latency.as_ref().and_then(|l| l.get) {
                Some(get) => get(inst.made.plugin) as usize,
                None => 0,
            }
        }
    }

    fn run(inst: &mut Instance, n: usize, steady_time: i64, in_events: &InputEvents,
           out_events: &OutputEvents) {
        let made = &mut inst.made;
        unsafe {
            let p = &*made.plugin;
            if !made.processing {
                made.processing = p.start_processing.map_or(true, |s| s(made.plugin));
            }
            let process = Process {
                steady_time,
                frames_count: n as u32,
                transport: std::ptr::null(),
                audio_inputs: inst.ins.buffers.as_ptr(),
                audio_outputs: inst.outs.buffers.as_mut_ptr(),
                audio_inputs_count: inst.ins.buffers.len() as u32,
                audio_outputs_count: inst.outs.buffers.len() as u32,
                in_events,
                out_events,
            };
            let ok = made.processing && p.process.is_some_and(|f| f(made.plugin, &process) != 0);
            if !ok {
                // (a plugin failing passes nothing on)
                for &c in &inst.outs.main {
                    std::slice::from_raw_parts_mut(c, n).fill(0.0);
                }
            }
        }
    }
}

impl Effect for ClapEffect {
    fn channels_out(&self) -> usize {
        self.ch_out
    }

    fn latency(&self) -> usize {
        self.latency
    }

    /// Its settings reach it at its first run, which may change its
    /// latency (a linear-phase mode): Chain::learn_latency runs it first
    fn reports_latency(&self) -> bool {
        self.instances.first().is_some_and(|i| !i.made.latency.is_null())
    }

    fn param_count(&self) -> usize {
        self.params.len()
    }

    fn param_default(&self, i: usize) -> f32 {
        self.defaults.get(i).copied().unwrap_or(0.0)
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if let Some(old) = self.values.get_mut(i) {
            if *old != v {
                *old = v;
                self.changed[i] = true;
            }
        }
    }

    fn set_sidechain(&mut self, side: usize, sound: Option<&[f32]>) {
        self.sidechain.set(side, sound);
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        let n = r.len();
        // The changes since the last run, at its start
        self.events.list.clear();
        for (k, changed) in self.changed.iter_mut().enumerate() {
            if *changed && self.events.list.len() < self.events.list.capacity() {
                *changed = false;
                let p = self.params[k];
                self.events.list.push(ParamValueEvent {
                    header: EventHeader { size: std::mem::size_of::<ParamValueEvent>() as u32, time: 0,
                                          space_id: CORE_EVENT_SPACE_ID, type_: EVENT_PARAM_VALUE,
                                          flags: 0 },
                    param_id: p.id, cookie: p.cookie, note_id: -1, port_index: -1, channel: -1,
                    key: -1, value: self.values[k] as f64,
                });
            }
        }
        let (in_events, out_events) = (&*self.in_events, &*self.out_events);
        if self.multi {
            let inst = &mut self.instances[0];
            for (k, &port) in inst.ins.main.iter().enumerate() {
                let src = &bufs[k.min(self.ch_in - 1)][r.clone()];
                unsafe { std::slice::from_raw_parts_mut(port, n) }.copy_from_slice(src);
            }
            for (k, &port) in inst.ins.side.iter().enumerate() {
                let port = unsafe { std::slice::from_raw_parts_mut(port, n) };
                self.sidechain.give(k, inst.ins.side.len(), r.clone(), port);
            }
            Self::run(inst, n, self.steady_time, in_events, out_events);
            for c in 0..self.ch_out {
                let out = unsafe { std::slice::from_raw_parts(inst.outs.main[c], n) };
                bufs[c][r.clone()].copy_from_slice(out);
            }
        } else {
            let count = self.instances.len();
            for (c, inst) in self.instances.iter_mut().enumerate() {
                for &port in &inst.ins.side {
                    let port = unsafe { std::slice::from_raw_parts_mut(port, n) };
                    self.sidechain.give(c, count, r.clone(), port);
                }
                unsafe { std::slice::from_raw_parts_mut(inst.ins.main[0], n) }
                    .copy_from_slice(&bufs[c][r.clone()]);
                Self::run(inst, n, self.steady_time, in_events, out_events);
                let out = unsafe { std::slice::from_raw_parts(inst.outs.main[0], n) };
                bufs[c][r.clone()].copy_from_slice(out);
            }
        }
        // (a parameter may change the latency: read again when told, and
        // after a run that changed parameters, as plugins (LSP) may not
        // tell)
        let told = self.instances.iter()
            .fold(false, |t, i| t | i.made.requests.latency.swap(false, Ordering::AcqRel));
        if told || !self.events.list.is_empty() {
            self.latency = self.read_latency();
        }
        self.steady_time += n as i64;
    }
}

#[cfg(test)]
mod tests;
