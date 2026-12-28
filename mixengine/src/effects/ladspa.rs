// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! LADSPA plugin host
//!
//! Plugins are found by label in LADSPA_PATH (or the usual directories).
//! As in ecasound: a plugin with more than one audio input or output runs
//! as one instance, its audio ports taking the channels in order; any
//! other runs as one instance per channel.  Parameters are the control
//! inputs, in port order.

use std::collections::HashMap;
use std::ffi::{CStr, CString, c_char, c_int, c_ulong, c_void};
use std::ops::Range;
use std::sync::{Mutex, OnceLock};

use super::{Buffers, Effect, EffectDesc, MAX_FRAMES, ParamInfo, ParamKind, Sidechain};
use crate::bail;
use crate::error::Result;

type Handle = *mut c_void;

#[repr(C)]
struct PortRangeHint {
    hint: c_int,
    lower: f32,
    upper: f32,
}

#[repr(C)]
struct Descriptor {
    unique_id: c_ulong,
    label: *const c_char,
    properties: c_int,
    name: *const c_char,
    maker: *const c_char,
    copyright: *const c_char,
    port_count: c_ulong,
    port_descriptors: *const c_int,
    port_names: *const *const c_char,
    port_range_hints: *const PortRangeHint,
    implementation_data: *mut c_void,
    instantiate: unsafe extern "C" fn(*const Descriptor, c_ulong) -> Handle,
    connect_port: unsafe extern "C" fn(Handle, c_ulong, *mut f32),
    activate: Option<unsafe extern "C" fn(Handle)>,
    run: unsafe extern "C" fn(Handle, c_ulong),
    run_adding: Option<unsafe extern "C" fn(Handle, c_ulong)>,
    set_run_adding_gain: Option<unsafe extern "C" fn(Handle, f32)>,
    deactivate: Option<unsafe extern "C" fn(Handle)>,
    cleanup: unsafe extern "C" fn(Handle),
}

const PORT_INPUT: c_int = 1;
const PORT_OUTPUT: c_int = 2;
const PORT_CONTROL: c_int = 4;
const PORT_AUDIO: c_int = 8;

const HINT_BOUNDED_BELOW: c_int = 0x1;
const HINT_BOUNDED_ABOVE: c_int = 0x2;
const HINT_TOGGLED: c_int = 0x4;
const HINT_SAMPLE_RATE: c_int = 0x8;
const HINT_LOGARITHMIC: c_int = 0x10;
const HINT_INTEGER: c_int = 0x20;
const HINT_DEFAULT_MASK: c_int = 0x3C0;

extern "C" {
    fn dlopen(file: *const c_char, mode: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, name: *const c_char) -> *mut c_void;
}

const RTLD_NOW: c_int = 2;

type DescriptorFn = unsafe extern "C" fn(c_ulong) -> *const Descriptor;

/// Descriptors are static data of libraries that are never unloaded
#[derive(Clone, Copy)]
struct Desc(*const Descriptor);
unsafe impl Send for Desc {}
unsafe impl Sync for Desc {}

fn search_path() -> Vec<String> {
    match std::env::var("LADSPA_PATH") {
        Ok(p) if !p.is_empty() => p.split(':').map(String::from).collect(),
        _ => ["/usr/lib64/ladspa", "/usr/lib/ladspa", "/usr/local/lib64/ladspa",
              "/usr/local/lib/ladspa"].iter().map(|s| s.to_string()).collect(),
    }
}

/// All plugins found, by label (scanned once)
fn plugins() -> &'static Mutex<HashMap<String, Desc>> {
    static PLUGINS: OnceLock<Mutex<HashMap<String, Desc>>> = OnceLock::new();
    PLUGINS.get_or_init(|| super::quiet(|| {
        let mut map = HashMap::new();
        for dir in search_path() {
            let Ok(entries) = std::fs::read_dir(&dir) else { continue };
            let mut files: Vec<_> = entries.flatten().map(|e| e.path())
                .filter(|p| p.extension().is_some_and(|e| e == "so")).collect();
            files.sort();
            for f in files {
                let Ok(c) = CString::new(f.as_os_str().as_encoded_bytes()) else { continue };
                unsafe {
                    let lib = dlopen(c.as_ptr(), RTLD_NOW);
                    if lib.is_null() {
                        continue;
                    }
                    let sym = dlsym(lib, crate::cstr!("ladspa_descriptor").as_ptr());
                    if sym.is_null() {
                        continue;
                    }
                    let get: DescriptorFn = std::mem::transmute(sym);
                    let mut i = 0;
                    loop {
                        let d = get(i);
                        if d.is_null() {
                            break;
                        }
                        let label = CStr::from_ptr((*d).label).to_string_lossy().into_owned();
                        map.entry(label).or_insert(Desc(d));
                        i += 1;
                    }
                }
            }
        }
        Mutex::new(map)
    }))
}

fn find(label: &str) -> Result<&'static Descriptor> {
    match plugins().lock().unwrap().get(label) {
        Some(d) => Ok(unsafe { &*d.0 }),
        None => bail!("LADSPA plugin {label} not found (LADSPA_PATH: {})",
                      search_path().join(":")),
    }
}

/// Labels of all LADSPA plugins found
pub fn labels() -> Vec<String> {
    let mut v: Vec<String> = plugins().lock().unwrap().keys().cloned().collect();
    v.sort();
    v
}

struct Ports {
    /// Audio inputs taking the track's channels
    audio_in: Vec<usize>,
    /// Sidechain inputs (by their name: LADSPA has no other way to tell):
    /// fed what is sent there, else silence, as LV2's
    audio_side: Vec<usize>,
    audio_out: Vec<usize>,
    control_in: Vec<usize>,
    control_out: Vec<usize>,
}

fn is_sidechain(d: &Descriptor, i: usize) -> bool {
    let name = unsafe { *d.port_names.add(i) };
    if name.is_null() {
        return false;
    }
    let name = unsafe { CStr::from_ptr(name) }.to_string_lossy().to_lowercase();
    name.contains("sidechain") || name.contains("side chain") || name.contains("side-chain")
}

fn ports(d: &Descriptor) -> Ports {
    let mut p = Ports { audio_in: vec![], audio_side: vec![], audio_out: vec![], control_in: vec![],
                        control_out: vec![] };
    for i in 0..d.port_count as usize {
        let pd = unsafe { *d.port_descriptors.add(i) };
        let list = match (pd & PORT_AUDIO != 0, pd & PORT_INPUT != 0) {
            (true, true) if is_sidechain(d, i) => &mut p.audio_side,
            (true, true) => &mut p.audio_in,
            (true, false) => &mut p.audio_out,
            (false, true) => &mut p.control_in,
            (false, false) => &mut p.control_out,
        };
        if pd & (PORT_AUDIO | PORT_CONTROL) != 0 && pd & (PORT_INPUT | PORT_OUTPUT) != 0 {
            list.push(i);
        }
    }
    p
}

/// Default value of a control port, from its hints (LADSPA rules)
fn default_value(h: &PortRangeHint, rate: u32) -> f32 {
    let scale = if h.hint & HINT_SAMPLE_RATE != 0 { rate as f32 } else { 1.0 };
    let (lo, hi) = (h.lower * scale, h.upper * scale);
    let log = h.hint & HINT_LOGARITHMIC != 0 && lo > 0.0 && hi > 0.0;
    let mix = |w: f32| if log {
        (lo.ln() * (1.0 - w) + hi.ln() * w).exp()
    } else {
        lo * (1.0 - w) + hi * w
    };
    let v = match h.hint & HINT_DEFAULT_MASK {
        0x40 => lo,
        0x80 => mix(0.25),
        0xC0 => mix(0.5),
        0x100 => mix(0.75),
        0x140 => hi,
        0x200 => 0.0,
        0x240 => 1.0,
        0x280 => 100.0,
        0x2C0 => 440.0,
        // No default given: the lower bound, else the upper one, else 0
        _ if h.hint & HINT_BOUNDED_BELOW != 0 => lo,
        _ if h.hint & HINT_BOUNDED_ABOVE != 0 => hi,
        _ => 0.0,
    };
    if h.hint & HINT_INTEGER != 0 { v.round() } else { v }
}

fn param_info(d: &Descriptor, i: usize, rate: u32) -> ParamInfo {
    let h = unsafe { &*d.port_range_hints.add(i) };
    let name = unsafe { CStr::from_ptr(*d.port_names.add(i)) }.to_string_lossy().into_owned();
    let scale = if h.hint & HINT_SAMPLE_RATE != 0 { rate as f32 } else { 1.0 };
    let mut p = ParamInfo::new(
        &name, default_value(h, rate),
        if h.hint & HINT_BOUNDED_BELOW != 0 { h.lower * scale } else { f32::MIN },
        if h.hint & HINT_BOUNDED_ABOVE != 0 { h.upper * scale } else { f32::MAX });
    p.kind = if h.hint & HINT_TOGGLED != 0 {
        ParamKind::Toggle
    } else if h.hint & HINT_INTEGER != 0 {
        ParamKind::Integer
    } else {
        ParamKind::Continuous
    };
    p.logarithmic = h.hint & HINT_LOGARITHMIC != 0;
    p
}

pub fn describe(label: &str, rate: u32) -> Result<Vec<ParamInfo>> {
    let d = find(label)?;
    Ok(ports(d).control_in.iter().map(|&i| param_info(d, i, rate)).collect())
}

/// The plugins with audio inputs and outputs
pub fn catalog(rate: u32) -> Vec<EffectDesc> {
    let plugins: Vec<(String, Desc)> = plugins().lock().unwrap().iter()
        .map(|(k, v)| (k.clone(), *v)).collect();
    let text = |p: *const c_char| if p.is_null() { String::new() } else {
        unsafe { CStr::from_ptr(p) }.to_string_lossy().trim().to_string()
    };
    let mut v: Vec<EffectDesc> = plugins.into_iter().filter_map(|(label, d)| {
        let d = unsafe { &*d.0 };
        let p = ports(d);
        if p.audio_in.is_empty() || p.audio_out.is_empty() {
            return None;
        }
        Some(EffectDesc {
            kind: format!("ladspa:{label}"),
            name: text(d.name),
            maker: text(d.maker),
            category: String::new(),
            audio_in: p.audio_in.len(),
            audio_out: p.audio_out.len(),
            sidechain: p.audio_side.len().min(2),
            params: p.control_in.iter().map(|&i| param_info(d, i, rate)).collect(),
        })
    }).collect();
    v.sort_by(|a, b| a.kind.cmp(&b.kind));
    v
}

pub fn sidechain_channels(label: &str) -> Result<usize> {
    Ok(ports(find(label)?).audio_side.len().min(2))
}

/// Channels after the plugin, given the channels before it
pub fn output_channels(label: &str, ch: usize) -> Result<usize> {
    let p = ports(find(label)?);
    Ok(if p.audio_in.len() > 1 || p.audio_out.len() > 1 { p.audio_out.len().min(2) } else { ch })
}

struct Instance {
    handle: Handle,
    /// Control outputs (written by the plugin, unused)
    _control_out: Box<[f32]>,
    audio_in: Vec<Box<[f32]>>,
    /// Sidechain inputs (see Sidechain)
    audio_side: Vec<Box<[f32]>>,
    audio_out: Vec<Box<[f32]>>,
}

pub struct LadspaEffect {
    desc: &'static Descriptor,
    instances: Vec<Instance>,
    /// Control input values, shared by all instances (read-only for them)
    controls: Box<[f32]>,
    defaults: Vec<f32>,
    ch_in: usize,
    ch_out: usize,
    /// One instance taking all channels (multi-port plugin)
    multi: bool,
    /// The control output reporting the plugin's latency ("latency", by
    /// convention), if any
    latency_out: Option<usize>,
    sidechain: Sidechain,
}

// Instances are used by one thread at a time
unsafe impl Send for LadspaEffect {}

impl LadspaEffect {
    pub fn new(label: &str, ch_in: usize, rate: u32) -> Result<Self> {
        let d = find(label)?;
        let p = ports(d);
        if p.audio_in.is_empty() || p.audio_out.is_empty() {
            bail!("LADSPA plugin {label} has no audio input or output");
        }
        let multi = p.audio_in.len() > 1 || p.audio_out.len() > 1;
        let count = if multi { 1 } else { ch_in };
        let ch_out = if multi { p.audio_out.len().min(2) } else { ch_in };
        let defaults: Vec<f32> = p.control_in.iter()
            .map(|&i| default_value(unsafe { &*d.port_range_hints.add(i) }, rate)).collect();
        let controls: Box<[f32]> = defaults.clone().into_boxed_slice();
        // The effect first: dropped on a failure, it frees the instances
        // made so far
        let latency_out = p.control_out.iter().position(|&i| {
            let name = unsafe { std::ffi::CStr::from_ptr(*d.port_names.add(i)) };
            name.to_string_lossy().trim().eq_ignore_ascii_case("latency")
        });
        let mut fx = LadspaEffect { desc: d, instances: Vec::new(), controls, defaults, ch_in,
                                    ch_out, multi, latency_out, sidechain: Sidechain::new() };
        for _ in 0..count {
            let handle = unsafe { (d.instantiate)(d, rate as c_ulong) };
            if handle.is_null() {
                bail!("LADSPA plugin {label}: cannot instantiate");
            }
            let buffers = |ports: &[usize]| -> Vec<Box<[f32]>> {
                ports.iter().map(|_| vec![0.0; MAX_FRAMES].into_boxed_slice()).collect()
            };
            let mut inst = Instance {
                handle,
                _control_out: vec![0.0; p.control_out.len()].into_boxed_slice(),
                audio_in: buffers(&p.audio_in),
                audio_side: buffers(&p.audio_side),
                audio_out: buffers(&p.audio_out),
            };
            unsafe {
                for (k, &port) in p.control_in.iter().enumerate() {
                    (d.connect_port)(handle, port as c_ulong, fx.controls.as_mut_ptr().add(k));
                }
                for (k, &port) in p.control_out.iter().enumerate() {
                    (d.connect_port)(handle, port as c_ulong, inst._control_out.as_mut_ptr().add(k));
                }
                for (k, &port) in p.audio_in.iter().enumerate() {
                    (d.connect_port)(handle, port as c_ulong, inst.audio_in[k].as_mut_ptr());
                }
                for (k, &port) in p.audio_side.iter().enumerate() {
                    (d.connect_port)(handle, port as c_ulong, inst.audio_side[k].as_mut_ptr());
                }
                for (k, &port) in p.audio_out.iter().enumerate() {
                    (d.connect_port)(handle, port as c_ulong, inst.audio_out[k].as_mut_ptr());
                }
                if let Some(activate) = d.activate {
                    activate(handle);
                }
            }
            fx.instances.push(inst);
        }
        Ok(fx)
    }
}

impl Drop for LadspaEffect {
    fn drop(&mut self) {
        for inst in &self.instances {
            unsafe {
                if let Some(deactivate) = self.desc.deactivate {
                    deactivate(inst.handle);
                }
                (self.desc.cleanup)(inst.handle);
            }
        }
    }
}

impl Effect for LadspaEffect {
    fn channels_out(&self) -> usize {
        self.ch_out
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

    fn reports_latency(&self) -> bool {
        self.latency_out.is_some()
    }

    fn latency(&self) -> usize {
        match (self.latency_out, self.instances.first()) {
            (Some(k), Some(inst)) => inst._control_out[k].max(0.0).round() as usize,
            _ => 0,
        }
    }

    fn set_sidechain(&mut self, side: usize, sound: Option<&[f32]>) {
        self.sidechain.set(side, sound);
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        let n = r.len();
        if self.multi {
            let inst = &mut self.instances[0];
            // Input port k takes channel k (the last channel if fewer)
            for (k, port) in inst.audio_in.iter_mut().enumerate() {
                let c = k.min(self.ch_in - 1);
                port[..n].copy_from_slice(&bufs[c][r.clone()]);
            }
            let sides = inst.audio_side.len();
            for (k, port) in inst.audio_side.iter_mut().enumerate() {
                self.sidechain.give(k, sides, r.clone(), &mut port[..n]);
            }
            unsafe { (self.desc.run)(inst.handle, n as c_ulong) };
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
                unsafe { (self.desc.run)(inst.handle, n as c_ulong) };
                bufs[c][r.clone()].copy_from_slice(&inst.audio_out[0][..n]);
            }
        }
    }
}
