// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! LV2 plugin host, through lilv
//!
//! Plugins are found by URI.  Channels are mapped as for LADSPA: one
//! instance taking all channels if the plugin has more than one audio input
//! or output, otherwise one instance per channel.  Parameters are the
//! control inputs, in port order.
//!
//! Features provided: urid:map and urid:unmap, options with the block
//! length bounds, buf-size:boundedBlockLength, worker:schedule.  Atom
//! (event) ports get an empty sequence as input and room for output.
//! Plugins requiring other features are refused at instantiation.
//!
//! Worker: a plugin may hand slow jobs (loading a file...) from run() to a
//! thread of the host.  Each instance with a worker interface gets its own
//! thread; requests and responses go through lock-free queues of messages
//! of up to MESSAGE_SIZE bytes, and responses are delivered after run(),
//! followed by end_run().

use std::collections::HashMap;
use std::ffi::{CStr, CString, c_char, c_void};
use std::ops::Range;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread::{JoinHandle, Thread};

use super::{Buffers, Effect, EffectDesc, MAX_FRAMES, ParamInfo, ParamKind, Sidechain};
use crate::bail;
use crate::error::Result;
use crate::ffi::lilv::*;
use crate::queue::{self, Consumer, Producer};

// lilv is not thread-safe: the world and every lilv call go through this
struct World(*mut LilvWorld);
unsafe impl Send for World {}

fn world() -> &'static Mutex<World> {
    static WORLD: OnceLock<Mutex<World>> = OnceLock::new();
    WORLD.get_or_init(|| unsafe {
        let w = lilv_world_new();
        // Broken plugin bundles make lilv print errors
        super::quiet(|| lilv_world_load_all(w));
        Mutex::new(World(w))
    })
}

// URID map shared by all plugins (urid:map, urid:unmap)
#[derive(Default)]
struct Urids {
    ids: HashMap<String, u32>,
    uris: Vec<CString>,
}

fn urids() -> &'static Mutex<Urids> {
    static URIDS: OnceLock<Mutex<Urids>> = OnceLock::new();
    URIDS.get_or_init(Mutex::default)
}

fn map(uri: &str) -> u32 {
    let mut u = urids().lock().unwrap();
    if let Some(&id) = u.ids.get(uri) {
        return id;
    }
    u.uris.push(CString::new(uri).unwrap_or_default());
    let id = u.uris.len() as u32;
    u.ids.insert(uri.to_string(), id);
    id
}

unsafe extern "C" fn urid_map(_h: *mut c_void, uri: *const c_char) -> u32 {
    if uri.is_null() {
        return 0;
    }
    map(&unsafe { CStr::from_ptr(uri) }.to_string_lossy())
}

unsafe extern "C" fn urid_unmap(_h: *mut c_void, urid: u32) -> *const c_char {
    let u = urids().lock().unwrap();
    match u.uris.get((urid as usize).wrapping_sub(1)) {
        // The CStrings are never removed: the pointer stays valid
        Some(s) => s.as_ptr(),
        None => std::ptr::null(),
    }
}

#[repr(C)]
struct UridMap {
    handle: *mut c_void,
    map: unsafe extern "C" fn(*mut c_void, *const c_char) -> u32,
}

#[repr(C)]
struct UridUnmap {
    handle: *mut c_void,
    unmap: unsafe extern "C" fn(*mut c_void, u32) -> *const c_char,
}

#[repr(C)]
struct OptionsOption {
    context: u32,
    subject: u32,
    key: u32,
    size: u32,
    type_: u32,
    value: *const c_void,
}

const URID_MAP: &str = "http://lv2plug.in/ns/ext/urid#map";
const URID_UNMAP: &str = "http://lv2plug.in/ns/ext/urid#unmap";
const OPTIONS: &str = "http://lv2plug.in/ns/ext/options#options";
const BOUNDED: &str = "http://lv2plug.in/ns/ext/buf-size#boundedBlockLength";
const WORKER_SCHEDULE: &str = "http://lv2plug.in/ns/ext/worker#schedule";
const WORKER_INTERFACE: &[u8] = b"http://lv2plug.in/ns/ext/worker#interface\0";
const WORKER_SCHEDULE_C: &CStr = crate::cstr!("http://lv2plug.in/ns/ext/worker#schedule");
const LV2_INPUT: &str = "http://lv2plug.in/ns/lv2core#InputPort";
const LV2_OUTPUT: &str = "http://lv2plug.in/ns/lv2core#OutputPort";
const LV2_AUDIO: &str = "http://lv2plug.in/ns/lv2core#AudioPort";
const LV2_CONTROL: &str = "http://lv2plug.in/ns/lv2core#ControlPort";
const ATOM_PORT: &str = "http://lv2plug.in/ns/ext/atom#AtomPort";
const ATOM_SEQUENCE: &str = "http://lv2plug.in/ns/ext/atom#Sequence";
const ATOM_CHUNK: &str = "http://lv2plug.in/ns/ext/atom#Chunk";
const ATOM_INT: &str = "http://lv2plug.in/ns/ext/atom#Int";
const OPTIONAL: &str = "http://lv2plug.in/ns/lv2core#connectionOptional";
const SIDECHAIN: &str = "http://lv2plug.in/ns/lv2core#isSideChain";
const MINIMUM_SIZE: &str = "http://lv2plug.in/ns/ext/resize-port#minimumSize";
const TOGGLED: &str = "http://lv2plug.in/ns/lv2core#toggled";
const INTEGER: &str = "http://lv2plug.in/ns/lv2core#integer";
const ENUMERATION: &str = "http://lv2plug.in/ns/lv2core#enumeration";
const SAMPLE_RATE: &str = "http://lv2plug.in/ns/lv2core#sampleRate";
const LOGARITHMIC: &str = "http://lv2plug.in/ns/ext/port-props#logarithmic";
const UNIT: &str = "http://lv2plug.in/ns/extensions/units#unit";
const UNIT_SYMBOL: &str = "http://lv2plug.in/ns/extensions/units#symbol";
const REPORTS_LATENCY: &str = "http://lv2plug.in/ns/lv2core#reportsLatency";
const DESIGNATION: &str = "http://lv2plug.in/ns/lv2core#designation";
const LATENCY: &str = "http://lv2plug.in/ns/lv2core#latency";
/// Features given to plugins (others, when required, make them unusable)
const PROVIDED: [&str; 5] = [URID_MAP, URID_UNMAP, OPTIONS, BOUNDED, WORKER_SCHEDULE];

/// Short symbol for an LV2 unit URI
fn unit_symbol(uri: &str) -> Option<&'static str> {
    let name = uri.rsplit_once('#')?.1;
    Some(match name {
        "db" => "dB",
        "hz" => "Hz",
        "khz" => "kHz",
        "mhz" => "MHz",
        "ms" => "ms",
        "s" => "s",
        "min" => "min",
        "pc" => "%",
        "cent" => "cents",
        "semitone12TET" => "semitones",
        "oct" => "octaves",
        "bpm" => "BPM",
        "beat" => "beats",
        "bar" => "bars",
        "degree" => "°",
        "frame" => "frames",
        "m" => "m",
        "cm" => "cm",
        "mm" => "mm",
        "km" => "km",
        "midiNote" => "note",
        _ => return None,
    })
}

/// Features handed to every instance (static: plugins may keep pointers)
struct Features {
    _map: Box<UridMap>,
    _unmap: Box<UridUnmap>,
    _options: Box<[OptionsOption; 3]>,
    _block: Box<[i32; 2]>,
    feats: Vec<LV2_Feature>,
    ptrs: Vec<*const LV2_Feature>,
}
unsafe impl Send for Features {}
unsafe impl Sync for Features {}

fn features() -> &'static Features {
    static FEATURES: OnceLock<Features> = OnceLock::new();
    FEATURES.get_or_init(|| {
        let mut map_f = Box::new(UridMap { handle: std::ptr::null_mut(), map: urid_map });
        let mut unmap_f = Box::new(UridUnmap { handle: std::ptr::null_mut(), unmap: urid_unmap });
        let block = Box::new([1i32, MAX_FRAMES as i32]);
        let int = map(ATOM_INT);
        let options = Box::new([
            OptionsOption { context: 0, subject: 0,
                            key: map("http://lv2plug.in/ns/ext/buf-size#minBlockLength"),
                            size: 4, type_: int, value: &block[0] as *const i32 as *const c_void },
            OptionsOption { context: 0, subject: 0,
                            key: map("http://lv2plug.in/ns/ext/buf-size#maxBlockLength"),
                            size: 4, type_: int, value: &block[1] as *const i32 as *const c_void },
            OptionsOption { context: 0, subject: 0, key: 0, size: 0, type_: 0,
                            value: std::ptr::null() },
        ]);
        let uri = |s: &str| Box::leak(CString::new(s).unwrap().into_boxed_c_str()).as_ptr();
        let feats = vec![
            LV2_Feature { URI: uri(URID_MAP), data: &mut *map_f as *mut UridMap as *mut c_void },
            LV2_Feature { URI: uri(URID_UNMAP), data: &mut *unmap_f as *mut UridUnmap as *mut c_void },
            LV2_Feature { URI: uri(OPTIONS), data: options.as_ptr() as *mut c_void },
            LV2_Feature { URI: uri(BOUNDED), data: std::ptr::null_mut() },
        ];
        let mut f = Features { _map: map_f, _unmap: unmap_f, _options: options, _block: block,
                               feats, ptrs: Vec::new() };
        f.ptrs = f.feats.iter().map(|x| x as *const LV2_Feature).collect();
        f.ptrs.push(std::ptr::null());
        f
    })
}

// Worker (LV2 worker extension)

const WORKER_SUCCESS: u32 = 0;
const WORKER_ERR_NO_SPACE: u32 = 2;
/// Largest worker message (requests and responses)
const MESSAGE_SIZE: usize = 1024;
/// Messages queued each way
const MESSAGES: usize = 16;

type RespondFn = unsafe extern "C" fn(*mut c_void, u32, *const c_void) -> u32;

#[repr(C)]
struct WorkerSchedule {
    handle: *mut c_void,
    schedule_work: unsafe extern "C" fn(*mut c_void, u32, *const c_void) -> u32,
}

#[repr(C)]
struct WorkerInterface {
    work: Option<unsafe extern "C" fn(*mut c_void, RespondFn, *mut c_void, u32, *const c_void)
                                      -> u32>,
    work_response: Option<unsafe extern "C" fn(*mut c_void, u32, *const c_void) -> u32>,
    end_run: Option<unsafe extern "C" fn(*mut c_void) -> u32>,
}

/// A worker request or response (moved through the queues: no allocation)
struct Message {
    size: usize,
    data: [u8; MESSAGE_SIZE],
}

impl Message {
    fn new(size: u32, data: *const c_void) -> Option<Message> {
        let size = size as usize;
        if size > MESSAGE_SIZE || (size > 0 && data.is_null()) {
            return None;
        }
        let mut m = Message { size, data: [0; MESSAGE_SIZE] };
        if size > 0 {
            unsafe { std::ptr::copy_nonoverlapping(data as *const u8, m.data.as_mut_ptr(), size) };
        }
        Some(m)
    }
}

/// The plugin's side of schedule_work: requests to the worker thread
struct Schedule {
    requests: Producer<Message>,
    /// Set once the thread is started (requests made before wait for it)
    thread: OnceLock<Thread>,
}

unsafe extern "C" fn schedule_work(h: *mut c_void, size: u32, data: *const c_void) -> u32 {
    let s = unsafe { &mut *(h as *mut Schedule) };
    let Some(m) = Message::new(size, data) else { return WORKER_ERR_NO_SPACE };
    if !s.requests.push(m) {
        return WORKER_ERR_NO_SPACE;
    }
    if let Some(t) = s.thread.get() {
        t.unpark();
    }
    WORKER_SUCCESS
}

unsafe extern "C" fn respond(h: *mut c_void, size: u32, data: *const c_void) -> u32 {
    let responses = unsafe { &mut *(h as *mut Producer<Message>) };
    match Message::new(size, data) {
        Some(m) => if responses.push(m) { WORKER_SUCCESS } else { WORKER_ERR_NO_SPACE },
        None => WORKER_ERR_NO_SPACE,
    }
}

/// An instance's worker: its thread, and the responses for run()
struct Worker {
    iface: *const WorkerInterface,
    responses: Consumer<Message>,
    stop: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
}

struct SendPtr(*mut c_void, *const WorkerInterface);
unsafe impl Send for SendPtr {}

impl Worker {
    /// Start the thread calling the plugin's work() for each request
    fn start(handle: *mut c_void, iface: *const WorkerInterface, sched: &Schedule,
             mut requests: Consumer<Message>) -> Result<Worker> {
        let (mut tx, responses) = queue::channel::<Message>(MESSAGES);
        let stop = Arc::new(AtomicBool::new(false));
        let stopped = stop.clone();
        let p = SendPtr(handle, iface);
        let thread = std::thread::Builder::new().name("lv2-worker".into()).spawn(move || {
            let _ftz = crate::dsp::NoDenormals::new();
            let p = p;
            let work = unsafe { (*p.1).work };
            loop {
                while let Some(m) = requests.pop() {
                    if let Some(work) = work {
                        unsafe {
                            work(p.0, respond, &mut tx as *mut Producer<Message> as *mut c_void,
                                 m.size as u32, m.data.as_ptr() as *const c_void);
                        }
                    }
                }
                if stopped.load(Ordering::Acquire) {
                    break;
                }
                std::thread::park();
            }
        }).map_err(|e| crate::error::Error(format!("cannot start an LV2 worker: {e}")))?;
        let _ = sched.thread.set(thread.thread().clone());
        Ok(Worker { iface, responses, stop, thread: Some(thread) })
    }

    /// After run(): deliver the responses, then end_run()
    fn deliver(&mut self, handle: *mut c_void) {
        let iface = unsafe { &*self.iface };
        while let Some(m) = self.responses.pop() {
            if let Some(f) = iface.work_response {
                unsafe { f(handle, m.size as u32, m.data.as_ptr() as *const c_void) };
            }
        }
        if let Some(f) = iface.end_run {
            unsafe { f(handle) };
        }
    }

    fn join(&mut self) {
        if let Some(t) = self.thread.take() {
            self.stop.store(true, Ordering::Release);
            t.thread().unpark();
            let _ = t.join();
        }
    }
}

impl Drop for Worker {
    fn drop(&mut self) {
        self.join();
    }
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Kind {
    AudioIn,
    AudioOut,
    /// A sidechain input (a compressor's key): not one of the track's
    /// channels; fed what is sent there, else silence
    AudioSide,
    ControlIn,
    ControlOut,
    AtomIn,
    AtomOut,
    /// Optional port of another type, left unconnected
    Unused,
}

struct PluginInfo {
    plugin: *const LilvPlugin,
    kinds: Vec<Kind>,
    /// Per port; complete for control inputs
    params: Vec<ParamInfo>,
    /// Per port: the atom buffer size the plugin asks for (0 if none)
    atom_size: Vec<usize>,
    /// The control output reporting the plugin's latency, if any
    latency_port: Option<usize>,
}

fn node_string(n: *const LilvNode) -> Option<String> {
    if n.is_null() {
        return None;
    }
    let s = unsafe { lilv_node_as_string(n) };
    (!s.is_null()).then(|| unsafe { CStr::from_ptr(s) }.to_string_lossy().trim().to_string())
}

/// Same, freeing the node
/// An audio input named as a sidechain ("Sidechain input Left"): older
/// LSP (1.2.14, Ubuntu 24.04's) does not mark its sidechain inputs
/// lv2:isSideChain, which made its mono compressor with one take two
/// channels, a stereo track's, and give back one
unsafe fn named_sidechain(plugin: *const LilvPlugin, port: *const LilvPort) -> bool {
    take_string(lilv_port_get_name(plugin, port)).is_some_and(|name| {
        let name = name.to_ascii_lowercase();
        name.contains("sidechain") || name.contains("side chain") || name.contains("side-chain")
    })
}

fn take_string(n: *mut LilvNode) -> Option<String> {
    let s = node_string(n);
    if !n.is_null() {
        unsafe { lilv_node_free(n) };
    }
    s
}

/// A switch that only feeds a plugin's own window, which MixLab never
/// shows, yet costs: LSP's spectrum analyses ("Input FFT graph enable",
/// "Return FFT graph enable Left"...), on by default, take most of the
/// time of its equalizers.  Off by default here.  (Not switches that look
/// alike but feed the processing: autogain's metering, matcher's FFTs.)
fn display_only(uri: &str, name: &str) -> bool {
    uri.starts_with("http://lsp-plug.in/") && lsp_display_switch(name)
}

/// Whether an LSP plugin's parameter is one of those switches (by its
/// name, the same in its LV2 and CLAP versions)
pub(crate) fn lsp_display_switch(name: &str) -> bool {
    let name = ["Left", "Right", "Mid", "Side"].iter()
        .find_map(|c| name.strip_suffix(c).map(str::trim_end))
        .unwrap_or(name);
    ["Input", "Output", "Return"].iter().any(|what| {
        name == format!("{what} FFT graph enable") || name == format!("{what} FFT enable")
    })
}

/// Look a plugin up and classify its ports (world lock held by the caller)
fn info(w: &World, uri: &str, rate: u32) -> Result<PluginInfo> {
    unsafe {
        let curi = CString::new(uri).unwrap_or_default();
        let node = lilv_new_uri(w.0, curi.as_ptr());
        if node.is_null() {
            bail!("LV2: bad URI {uri}");
        }
        let plugin = lilv_plugins_get_by_uri(lilv_world_get_all_plugins(w.0), node);
        lilv_node_free(node);
        if plugin.is_null() {
            bail!("LV2 plugin {uri} not found");
        }
        let uri_node = |s: &str| {
            let c = CString::new(s).unwrap();
            lilv_new_uri(w.0, c.as_ptr())
        };
        let (input, output, audio, control, atom, optional) =
            (uri_node(LV2_INPUT), uri_node(LV2_OUTPUT), uri_node(LV2_AUDIO), uri_node(LV2_CONTROL),
             uri_node(ATOM_PORT), uri_node(OPTIONAL));
        let (toggled, integer, enumeration, sample_rate, logarithmic, unit, unit_symbol_node) =
            (uri_node(TOGGLED), uri_node(INTEGER), uri_node(ENUMERATION), uri_node(SAMPLE_RATE),
             uri_node(LOGARITHMIC), uri_node(UNIT), uri_node(UNIT_SYMBOL));
        let (sidechain, minimum_size) = (uri_node(SIDECHAIN), uri_node(MINIMUM_SIZE));
        let (reports_latency, designation, latency) =
            (uri_node(REPORTS_LATENCY), uri_node(DESIGNATION), uri_node(LATENCY));
        let mut latency_port = None;
        let mut atom_size = Vec::new();
        let n = lilv_plugin_get_num_ports(plugin) as usize;
        let (mut min, mut max, mut default) = (vec![f32::NAN; n], vec![f32::NAN; n], vec![f32::NAN; n]);
        lilv_plugin_get_port_ranges_float(plugin, min.as_mut_ptr(), max.as_mut_ptr(),
                                          default.as_mut_ptr());
        let mut kinds = Vec::new();
        let mut params = Vec::new();
        let mut result = Ok(());
        for i in 0..n {
            let port = lilv_plugin_get_port_by_index(plugin, i as u32);
            let is = |c| lilv_port_is_a(plugin, port, c);
            let inp = is(input);
            let k = if is(audio) {
                if !inp {
                    Kind::AudioOut
                } else if lilv_port_has_property(plugin, port, sidechain)
                    || named_sidechain(plugin, port) {
                    Kind::AudioSide
                } else {
                    Kind::AudioIn
                }
            } else if is(control) {
                if inp { Kind::ControlIn } else { Kind::ControlOut }
            } else if is(atom) {
                if inp { Kind::AtomIn } else { Kind::AtomOut }
            } else if lilv_port_has_property(plugin, port, optional) {
                Kind::Unused
            } else {
                result = Err(crate::error::Error(format!(
                    "LV2 plugin {uri}: port {i} has an unsupported type")));
                Kind::Unused
            };
            let _ = output;
            if k == Kind::ControlOut && latency_port.is_none() {
                let designated = lilv_port_get(plugin, port, designation);
                let is_latency = !designated.is_null() && lilv_node_equals(designated, latency);
                if !designated.is_null() {
                    lilv_node_free(designated);
                }
                if is_latency || lilv_port_has_property(plugin, port, reports_latency) {
                    latency_port = Some(i);
                }
            }
            let mut size = 0;
            if matches!(k, Kind::AtomIn | Kind::AtomOut) {
                let n = lilv_port_get(plugin, port, minimum_size);
                if !n.is_null() {
                    size = lilv_node_as_int(n).max(0) as usize;
                    lilv_node_free(n);
                }
            }
            atom_size.push(size);
            kinds.push(k);
            let name = take_string(lilv_port_get_name(plugin, port))
                .unwrap_or_else(|| format!("port {i}"));
            let has = |p| lilv_port_has_property(plugin, port, p);
            // Bounds of lv2:sampleRate ports are fractions of the rate
            let scale = if has(sample_rate) { rate as f32 } else { 1.0 };
            let mut p = ParamInfo::new(
                &name,
                if default[i].is_nan() || display_only(uri, &name) {
                    0.0
                } else {
                    default[i] * scale
                },
                if min[i].is_nan() { f32::MIN } else { min[i] * scale },
                if max[i].is_nan() { f32::MAX } else { max[i] * scale });
            if k == Kind::ControlIn {
                let mut choices = Vec::new();
                let points = lilv_port_get_scale_points(plugin, port);
                if !points.is_null() {
                    let mut it = lilv_scale_points_begin(points);
                    while !lilv_scale_points_is_end(points, it) {
                        let sp = lilv_scale_points_get(points, it);
                        let label = node_string(lilv_scale_point_get_label(sp)).unwrap_or_default();
                        choices.push((lilv_node_as_float(lilv_scale_point_get_value(sp)), label));
                        it = lilv_scale_points_next(points, it);
                    }
                    lilv_scale_points_free(points);
                }
                choices.sort_by(|a, b| a.0.total_cmp(&b.0));
                p.kind = if has(toggled) {
                    ParamKind::Toggle
                } else if has(enumeration) && !choices.is_empty() {
                    ParamKind::Choice
                } else if has(integer) {
                    ParamKind::Integer
                } else {
                    ParamKind::Continuous
                };
                p.choices = choices;
                p.logarithmic = has(logarithmic);
                let u = lilv_port_get(plugin, port, unit);
                if !u.is_null() {
                    p.unit = if lilv_node_is_uri(u) {
                        let uri = CStr::from_ptr(lilv_node_as_uri(u)).to_string_lossy();
                        unit_symbol(&uri).map(String::from)
                    } else {
                        // A custom unit: its symbol
                        take_string(lilv_world_get(w.0, u, unit_symbol_node, std::ptr::null()))
                    };
                    lilv_node_free(u);
                }
            }
            params.push(p);
        }
        for node in [input, output, audio, control, atom, optional, toggled, integer, enumeration,
                     sample_rate, logarithmic, unit, unit_symbol_node, sidechain, minimum_size,
                     reports_latency, designation, latency] {
            lilv_node_free(node);
        }
        result?;
        Ok(PluginInfo { plugin, kinds, params, atom_size, latency_port })
    }
}

fn ports_of(info: &PluginInfo, kind: Kind) -> Vec<usize> {
    info.kinds.iter().enumerate().filter(|(_, k)| **k == kind).map(|(i, _)| i).collect()
}

pub fn describe(uri: &str, rate: u32) -> Result<Vec<ParamInfo>> {
    let w = world().lock().unwrap();
    // A malformed URI makes lilv print an error
    let info = super::quiet(|| info(&w, uri, rate))?;
    Ok(ports_of(&info, Kind::ControlIn).into_iter().map(|i| info.params[i].clone()).collect())
}

pub fn sidechain_channels(uri: &str, rate: u32) -> Result<usize> {
    let w = world().lock().unwrap();
    let info = super::quiet(|| info(&w, uri, rate))?;
    Ok(ports_of(&info, Kind::AudioSide).len().min(2))
}

/// The plugins with audio inputs and outputs whose ports and required
/// features this host supports
pub fn catalog(rate: u32) -> Vec<EffectDesc> {
    let uris = uris();
    let w = world().lock().unwrap();
    // Broken plugin descriptions make lilv print errors
    let mut v: Vec<EffectDesc> = super::quiet(|| uris.iter().filter_map(|uri| {
        let info = info(&w, uri, rate).ok()?;
        let (ins, outs) = (ports_of(&info, Kind::AudioIn).len(), ports_of(&info, Kind::AudioOut).len());
        if ins == 0 || outs == 0 {
            return None;
        }
        unsafe {
            let required = lilv_plugin_get_required_features(info.plugin);
            let mut ok = true;
            if !required.is_null() {
                let mut it = lilv_nodes_begin(required);
                while !lilv_nodes_is_end(required, it) {
                    let n = lilv_nodes_get(required, it);
                    let f = node_string(n).unwrap_or_default();
                    ok &= PROVIDED.contains(&f.as_str());
                    it = lilv_nodes_next(required, it);
                }
                lilv_nodes_free(required);
            }
            if !ok {
                return None;
            }
            let class = lilv_plugin_get_class(info.plugin);
            let category = if class.is_null() { None } else {
                node_string(lilv_plugin_class_get_label(class))
            };
            Some(EffectDesc {
                kind: format!("lv2:{uri}"),
                name: take_string(lilv_plugin_get_name(info.plugin)).unwrap_or_else(|| uri.clone()),
                maker: take_string(lilv_plugin_get_author_name(info.plugin)).unwrap_or_default(),
                category: category.unwrap_or_default(),
                audio_in: ins,
                audio_out: outs,
                sidechain: ports_of(&info, Kind::AudioSide).len().min(2),
                params: ports_of(&info, Kind::ControlIn).into_iter()
                    .map(|i| info.params[i].clone()).collect(),
            })
        }
    }).collect());
    v.sort_by(|a, b| a.kind.cmp(&b.kind));
    v
}

pub fn output_channels(uri: &str, ch: usize) -> Result<usize> {
    let w = world().lock().unwrap();
    let info = info(&w, uri, 48000)?;
    let (ins, outs) = (ports_of(&info, Kind::AudioIn).len(), ports_of(&info, Kind::AudioOut).len());
    Ok(if ins > 1 || outs > 1 { outs.min(2) } else { ch })
}

/// URIs of all LV2 plugins
pub fn uris() -> Vec<String> {
    let w = world().lock().unwrap();
    let mut v = Vec::new();
    unsafe {
        let plugins = lilv_world_get_all_plugins(w.0);
        let mut it = lilv_plugins_begin(plugins);
        while !lilv_plugins_is_end(plugins, it) {
            let p = lilv_plugins_get(plugins, it);
            v.push(CStr::from_ptr(lilv_node_as_uri(lilv_plugin_get_uri(p))).to_string_lossy()
                .into_owned());
            it = lilv_plugins_next(plugins, it);
        }
    }
    v.sort();
    v
}

/// Atom buffer size when the plugin asks for less (or nothing)
const ATOM_CAPACITY: usize = 8192;

struct Instance {
    inst: *mut LilvInstance,
    /// Dropped (thread joined) before the instance is freed
    worker: Option<Worker>,
    // Features of this instance (the plugin may keep pointers to them)
    _schedule: Box<Schedule>,
    _schedule_feature: Box<WorkerSchedule>,
    _features: Vec<LV2_Feature>,
    _feature_ptrs: Vec<*const LV2_Feature>,
    audio_in: Vec<Box<[f32]>>,
    audio_out: Vec<Box<[f32]>>,
    /// Sidechain inputs (see Sidechain)
    audio_side: Vec<Box<[f32]>>,
    _control_out: Box<[f32]>,
    /// Atom buffers (u64 for alignment): (port is input, buffer)
    atoms: Vec<(bool, Box<[u64]>)>,
}

pub struct Lv2Effect {
    instances: Vec<Instance>,
    controls: Box<[f32]>,
    defaults: Vec<f32>,
    ch_in: usize,
    ch_out: usize,
    multi: bool,
    seq_type: u32,
    chunk_type: u32,
    /// The control output reporting the latency (index among them)
    latency_out: Option<usize>,
    sidechain: Sidechain,
}

// Instances are used by one thread at a time
unsafe impl Send for Lv2Effect {}

impl Lv2Effect {
    pub fn new(uri: &str, ch_in: usize, rate: u32) -> Result<Self> {
        let feats = features();
        let (seq_type, chunk_type) = (map(ATOM_SEQUENCE), map(ATOM_CHUNK));
        let w = world().lock().unwrap();
        let info = info(&w, uri, rate)?;
        let (ains, aouts) = (ports_of(&info, Kind::AudioIn), ports_of(&info, Kind::AudioOut));
        let (cins, couts) = (ports_of(&info, Kind::ControlIn), ports_of(&info, Kind::ControlOut));
        if ains.is_empty() || aouts.is_empty() {
            bail!("LV2 plugin {uri} has no audio input or output");
        }
        let multi = ains.len() > 1 || aouts.len() > 1;
        let count = if multi { 1 } else { ch_in };
        let ch_out = if multi { aouts.len().min(2) } else { ch_in };
        let sides = ports_of(&info, Kind::AudioSide);
        let defaults: Vec<f32> = cins.iter().map(|&i| info.params[i].default).collect();
        let controls: Box<[f32]> = defaults.clone().into_boxed_slice();
        // Instances go into the effect as they are made: if a later one
        // fails, dropping the effect deactivates and frees them
        let latency_out = info.latency_port.and_then(|p| couts.iter().position(|&c| c == p));
        let mut e = Lv2Effect { instances: Vec::new(), controls, defaults, ch_in, ch_out, multi,
                                seq_type, chunk_type, latency_out, sidechain: Sidechain::new() };
        for _ in 0..count {
            let (requests, pending) = queue::channel::<Message>(MESSAGES);
            let mut schedule = Box::new(Schedule { requests, thread: OnceLock::new() });
            let mut schedule_feature = Box::new(WorkerSchedule {
                handle: &mut *schedule as *mut Schedule as *mut c_void, schedule_work });
            let mut features = feats.feats.clone();
            features.push(LV2_Feature {
                URI: WORKER_SCHEDULE_C.as_ptr(),
                data: &mut *schedule_feature as *mut WorkerSchedule as *mut c_void,
            });
            let mut feature_ptrs: Vec<*const LV2_Feature> =
                features.iter().map(|f| f as *const LV2_Feature).collect();
            feature_ptrs.push(std::ptr::null());
            let inst = unsafe { lilv_plugin_instantiate(info.plugin, rate as f64, feature_ptrs.as_ptr()) };
            if inst.is_null() {
                bail!("LV2 plugin {uri}: cannot instantiate (missing feature?)");
            }
            let worker = unsafe {
                let d = &*(*inst).lv2_descriptor;
                let iface = match d.extension_data {
                    Some(f) => f(WORKER_INTERFACE.as_ptr() as *const c_char) as *const WorkerInterface,
                    None => std::ptr::null(),
                };
                if iface.is_null() {
                    None
                } else {
                    match Worker::start((*inst).lv2_handle, iface, &schedule, pending) {
                        Ok(w) => Some(w),
                        Err(e) => {
                            lilv_instance_free(inst);
                            return Err(e);
                        }
                    }
                }
            };
            let mut i = Instance {
                inst,
                worker,
                _schedule: schedule,
                _schedule_feature: schedule_feature,
                _features: features,
                _feature_ptrs: feature_ptrs,
                audio_in: ains.iter().map(|_| vec![0.0; MAX_FRAMES].into_boxed_slice()).collect(),
                audio_out: aouts.iter().map(|_| vec![0.0; MAX_FRAMES].into_boxed_slice()).collect(),
                audio_side: sides.iter().map(|_| vec![0.0; MAX_FRAMES].into_boxed_slice()).collect(),
                _control_out: vec![0.0; couts.len()].into_boxed_slice(),
                atoms: Vec::new(),
            };
            unsafe {
                let d = &*(*inst).lv2_descriptor;
                let connect = d.connect_port.unwrap();
                let h = (*inst).lv2_handle;
                for (k, &p) in cins.iter().enumerate() {
                    connect(h, p as u32, e.controls.as_mut_ptr().add(k) as *mut c_void);
                }
                for (k, &p) in couts.iter().enumerate() {
                    connect(h, p as u32, i._control_out.as_mut_ptr().add(k) as *mut c_void);
                }
                for (k, &p) in ains.iter().enumerate() {
                    connect(h, p as u32, i.audio_in[k].as_mut_ptr() as *mut c_void);
                }
                for (k, &p) in aouts.iter().enumerate() {
                    connect(h, p as u32, i.audio_out[k].as_mut_ptr() as *mut c_void);
                }
                for (k, &p) in sides.iter().enumerate() {
                    connect(h, p as u32, i.audio_side[k].as_mut_ptr() as *mut c_void);
                }
                for (p, kind) in info.kinds.iter().enumerate() {
                    if matches!(kind, Kind::AtomIn | Kind::AtomOut) {
                        let bytes = info.atom_size[p].max(ATOM_CAPACITY).next_multiple_of(8);
                        let mut buf = vec![0u64; bytes / 8].into_boxed_slice();
                        connect(h, p as u32, buf.as_mut_ptr() as *mut c_void);
                        i.atoms.push((*kind == Kind::AtomIn, buf));
                    }
                }
                if let Some(activate) = d.activate {
                    activate(h);
                }
            }
            e.instances.push(i);
        }
        e.reset_atoms();
        Ok(e)
    }

    /// Before each run: inputs hold an empty sequence, outputs announce
    /// their capacity
    fn reset_atoms(&mut self) {
        for inst in self.instances.iter_mut() {
            for (input, buf) in inst.atoms.iter_mut() {
                // LV2_Atom { size, type } then the sequence body { unit, pad }
                let words = buf.as_mut_ptr() as *mut u32;
                unsafe {
                    if *input {
                        *words = 8;
                        *words.add(1) = self.seq_type;
                    } else {
                        *words = (buf.len() * 8 - 8) as u32;
                        *words.add(1) = self.chunk_type;
                    }
                    *words.add(2) = 0;
                    *words.add(3) = 0;
                }
            }
        }
    }

    fn run(inst: &mut Instance, n: usize) {
        unsafe {
            let d = &*(*inst.inst).lv2_descriptor;
            let h = (*inst.inst).lv2_handle;
            (d.run.unwrap())(h, n as u32);
            if let Some(w) = inst.worker.as_mut() {
                w.deliver(h);
            }
        }
    }
}

impl Drop for Lv2Effect {
    fn drop(&mut self) {
        // No work() may run while the instance is deactivated and freed
        for inst in self.instances.iter_mut() {
            inst.worker = None;
        }
        let _w = world().lock().unwrap();
        for inst in &self.instances {
            unsafe {
                let d = &*(*inst.inst).lv2_descriptor;
                if let Some(deactivate) = d.deactivate {
                    deactivate((*inst.inst).lv2_handle);
                }
                lilv_instance_free(inst.inst);
            }
        }
    }
}

impl Effect for Lv2Effect {
    fn channels_out(&self) -> usize {
        self.ch_out
    }

    fn reports_latency(&self) -> bool {
        self.latency_out.is_some()
    }

    fn latency(&self) -> usize {
        match (self.latency_out, self.instances.first()) {
            (Some(k), Some(inst)) => inst._control_out[k].max(0.0).round() as usize,
            _ => 0,
        }
    }

    fn param_count(&self) -> usize {
        self.controls.len()
    }

    fn param_default(&self, i: usize) -> f32 {
        self.defaults.get(i).copied().unwrap_or(0.0)
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if let Some(c) = self.controls.get_mut(i) {
            *c = v;
        }
    }

    fn set_sidechain(&mut self, side: usize, sound: Option<&[f32]>) {
        self.sidechain.set(side, sound);
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        let n = r.len();
        self.reset_atoms();
        if self.multi {
            let inst = &mut self.instances[0];
            for (k, port) in inst.audio_in.iter_mut().enumerate() {
                port[..n].copy_from_slice(&bufs[k.min(self.ch_in - 1)][r.clone()]);
            }
            let sides = inst.audio_side.len();
            for (k, port) in inst.audio_side.iter_mut().enumerate() {
                self.sidechain.give(k, sides, r.clone(), &mut port[..n]);
            }
            Self::run(inst, n);
            for c in 0..self.ch_out {
                bufs[c][r.clone()].copy_from_slice(&inst.audio_out[c][..n]);
            }
        } else {
            let count = self.instances.len();
            for (c, inst) in self.instances.iter_mut().enumerate() {
                inst.audio_in[0][..n].copy_from_slice(&bufs[c][r.clone()]);
                for port in &mut inst.audio_side {
                    self.sidechain.give(c, count, r.clone(), &mut port[..n]);
                }
                Self::run(inst, n);
                bufs[c][r.clone()].copy_from_slice(&inst.audio_out[0][..n]);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::AtomicUsize;

    // A fake plugin: work() answers each request with its bytes reversed
    struct Fake {
        responses: Mutex<Vec<Vec<u8>>>,
        end_runs: AtomicUsize,
    }

    unsafe extern "C" fn work(_h: *mut c_void, respond: RespondFn, rh: *mut c_void, size: u32,
                              data: *const c_void) -> u32 {
        let mut v = unsafe { std::slice::from_raw_parts(data as *const u8, size as usize) }.to_vec();
        v.reverse();
        unsafe { respond(rh, v.len() as u32, v.as_ptr() as *const c_void) }
    }

    unsafe extern "C" fn work_response(h: *mut c_void, size: u32, body: *const c_void) -> u32 {
        let f = unsafe { &*(h as *const Fake) };
        let v = unsafe { std::slice::from_raw_parts(body as *const u8, size as usize) }.to_vec();
        f.responses.lock().unwrap().push(v);
        WORKER_SUCCESS
    }

    unsafe extern "C" fn end_run(h: *mut c_void) -> u32 {
        unsafe { &*(h as *const Fake) }.end_runs.fetch_add(1, Ordering::Relaxed);
        WORKER_SUCCESS
    }

    #[test]
    fn worker_round_trip() {
        let fake = Fake { responses: Mutex::new(Vec::new()), end_runs: AtomicUsize::new(0) };
        let h = &fake as *const Fake as *mut c_void;
        let iface = WorkerInterface { work: Some(work), work_response: Some(work_response),
                                      end_run: Some(end_run) };
        let (requests, pending) = queue::channel::<Message>(MESSAGES);
        let mut sched = Box::new(Schedule { requests, thread: OnceLock::new() });
        let sh = &mut *sched as *mut Schedule as *mut c_void;
        // A request made before the thread starts waits for it
        let first = [1u8, 2, 3];
        assert_eq!(unsafe { schedule_work(sh, 3, first.as_ptr() as *const c_void) }, WORKER_SUCCESS);
        let mut w = Worker::start(h, &iface, &sched, pending).unwrap();
        let second = [4u8, 5];
        assert_eq!(unsafe { schedule_work(sh, 2, second.as_ptr() as *const c_void) }, WORKER_SUCCESS);
        let big = vec![0u8; MESSAGE_SIZE + 1];
        assert_eq!(unsafe { schedule_work(sh, big.len() as u32, big.as_ptr() as *const c_void) },
                   WORKER_ERR_NO_SPACE);
        let mut runs = 0;
        while fake.responses.lock().unwrap().len() < 2 {
            assert!(runs < 10_000, "no responses");
            w.deliver(h);
            runs += 1;
            std::thread::sleep(std::time::Duration::from_millis(1));
        }
        assert_eq!(*fake.responses.lock().unwrap(), vec![vec![3, 2, 1], vec![5, 4]]);
        assert_eq!(fake.end_runs.load(Ordering::Relaxed), runs);
        drop(w);
    }

    #[test]
    fn lsp_spectrum_displays_are_off_by_default() {
        let lsp = "http://lsp-plug.in/plugins/lv2/para_equalizer_x8_stereo";
        for name in ["Input FFT graph enable", "Return FFT graph enable Left",
                     "Output FFT graph enable Right", "Input FFT enable"] {
            assert!(display_only(lsp, name), "{name}");
        }
        // Not those feeding the processing, nor other makers' plugins
        for name in ["Input FFT enabled", "Capture FFT enabled", "FFT reactivity",
                     "Input metering enable for long period", "Gain 0"] {
            assert!(!display_only(lsp, name), "{name}");
        }
        assert!(!display_only("http://example.org/eq", "Input FFT graph enable"));
    }
}
