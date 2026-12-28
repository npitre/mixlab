// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The CLAP host, with plugins built in (no library needed): a gain that
//! delays its input by a latency its mode sets, mono (with a sidechain
//! input) or stereo, and an instrument (not offered)

use super::*;
use crate::effects::{Chain, EffectSpec, new_buffers};
use crate::envelope::Envelope;
use std::cell::Cell;

const MONO: &CStr = crate::cstr!("mixlab.test.mono");
const STEREO: &CStr = crate::cstr!("mixlab.test.stereo");
const SYNTH: &CStr = crate::cstr!("mixlab.test.synth");

thread_local! {
    /// Parameter events received by the test plugins run on this thread
    /// (each test runs its chain on its own)
    static EVENTS: Cell<usize> = const { Cell::new(0) };
}

const GAIN: u32 = 10;
const MODE: u32 = 20;
const ON: u32 = 30;
const BYPASS: u32 = 40;
const HIDDEN: u32 = 50;
const BAND_GAIN: u32 = 60;
const SHAPE: u32 = 70;
const CUTOFF: u32 = 80;
const DELAY: usize = 16;

#[repr(C)]
struct TestPlugin {
    // (first: the plugin pointer is this one's)
    clap: Plugin,
    host: *const Host,
    channels: usize,
    gain_db: f64,
    mode: f64,
    on: f64,
    line: [[f32; DELAY]; 2],
    at: usize,
}

impl TestPlugin {
    fn latency(&self) -> usize {
        3 + 2 * self.mode as usize
    }
}

unsafe fn me<'a>(p: *const Plugin) -> &'a mut TestPlugin {
    unsafe { &mut *(p as *mut TestPlugin) }
}

unsafe extern "C" fn p_init(_p: *const Plugin) -> bool {
    true
}

unsafe extern "C" fn p_destroy(p: *const Plugin) {
    drop(unsafe { Box::from_raw(p as *mut TestPlugin) });
}

unsafe extern "C" fn p_activate(_p: *const Plugin, _rate: f64, _min: u32, max: u32) -> bool {
    max as usize >= MAX_FRAMES
}

unsafe extern "C" fn p_nothing(_p: *const Plugin) {}

unsafe extern "C" fn p_start(_p: *const Plugin) -> bool {
    true
}

unsafe extern "C" fn p_process(p: *const Plugin, process: *const Process) -> i32 {
    let me = unsafe { me(p) };
    let pr = unsafe { &*process };
    let events = unsafe { &*pr.in_events };
    let count = unsafe { (events.size.unwrap())(events) };
    for i in 0..count {
        let h = unsafe { (events.get.unwrap())(events, i) };
        let h = unsafe { &*h };
        assert_eq!((h.space_id, h.type_, h.time), (CORE_EVENT_SPACE_ID, EVENT_PARAM_VALUE, 0));
        let e = unsafe { &*(h as *const EventHeader as *const ParamValueEvent) };
        EVENTS.set(EVENTS.get() + 1);
        match e.param_id {
            GAIN => me.gain_db = e.value,
            ON => me.on = e.value,
            MODE => {
                if e.value != me.mode {
                    me.mode = e.value;
                    // (the latency changed: a restart, by the book)
                    unsafe { ((*me.host).request_restart.unwrap())(me.host) };
                }
            }
            BAND_GAIN | SHAPE | CUTOFF => {}
            id => panic!("parameter {id} sent"),
        }
    }
    assert_eq!(pr.audio_inputs_count as usize, if me.channels == 1 { 2 } else { 1 });
    // (the mono one's main input is its second, after the sidechain)
    let main = if me.channels == 1 { 1 } else { 0 };
    let input = unsafe { &*pr.audio_inputs.add(main) };
    let output = unsafe { &*pr.audio_outputs };
    assert_eq!(input.channel_count as usize, me.channels);
    let gain = if me.on >= 0.5 { 10f64.powf(me.gain_db / 20.0) as f32 } else { 0.0 };
    let lat = me.latency();
    for c in 0..me.channels {
        let (src, dst) = unsafe { (*input.data32.add(c), *output.data32.add(c)) };
        let mut at = me.at;
        for k in 0..pr.frames_count as usize {
            me.line[c][at] = unsafe { *src.add(k) };
            unsafe { *dst.add(k) = me.line[c][(at + DELAY - lat) % DELAY] * gain };
            if me.channels == 1 {
                // (its sidechain added as it is)
                unsafe { *dst.add(k) += *(*(*pr.audio_inputs).data32).add(k) };
            }
            at = (at + 1) % DELAY;
        }
    }
    me.at = (me.at + pr.frames_count as usize) % DELAY;
    1
}

// Extensions

unsafe extern "C" fn ports_count(p: *const Plugin, input: bool) -> u32 {
    if input && unsafe { me(p) }.channels == 1 { 2 } else { 1 }
}

unsafe extern "C" fn ports_get(p: *const Plugin, i: u32, input: bool, info: *mut AudioPortInfo)
                               -> bool {
    let info = unsafe { &mut *info };
    info.id = i;
    // (the mono one's sidechain first: the main port is found by its flag)
    let side = input && unsafe { me(p) }.channels == 1 && i == 0;
    info.flags = if side { 0 } else { AUDIO_PORT_IS_MAIN };
    info.channel_count = unsafe { me(p) }.channels as u32;
    info.port_type = std::ptr::null();
    info.in_place_pair = u32::MAX;
    true
}

static PORTS: PluginAudioPorts = PluginAudioPorts { count: Some(ports_count), get: Some(ports_get) };

fn copy_name(dst: &mut [c_char], s: &str) {
    for (d, b) in dst.iter_mut().zip(s.bytes().chain(std::iter::once(0))) {
        *d = b as c_char;
    }
}

const PARAMS_LIST: [(u32, u32, &str, &str, f64, f64, f64); 8] = [
    (GAIN, 0, "Gain", "", -60.0, 24.0, 0.0),
    (HIDDEN, PARAM_IS_HIDDEN, "Hidden", "", 0.0, 1.0, 0.0),
    (MODE, PARAM_IS_STEPPED | PARAM_IS_ENUM, "Mode", "", 0.0, 2.0, 0.0),
    (ON, PARAM_IS_STEPPED, "On", "", 0.0, 1.0, 1.0),
    (BYPASS, PARAM_IS_STEPPED | PARAM_IS_BYPASS, "Bypass", "", 0.0, 1.0, 0.0),
    (BAND_GAIN, 0, "Gain", "Band 2/", -12.0, 12.0, 0.0),
    // (fractions of their range, as LSP's: the texts say what they are)
    (SHAPE, PARAM_IS_STEPPED, "Shape", "", 0.0, 1.0, 0.0),
    (CUTOFF, 0, "Cutoff", "", 0.0, 1.0, 0.5),
];

/// The cutoff a fraction of its range is: 20 Hz to 20 kHz
fn cutoff_hz(v: f64) -> f64 {
    20.0 * 1000f64.powf(v)
}

unsafe extern "C" fn params_count(_p: *const Plugin) -> u32 {
    PARAMS_LIST.len() as u32
}

unsafe extern "C" fn params_info(_p: *const Plugin, i: u32, info: *mut ClapParamInfo) -> bool {
    let Some(&(id, flags, name, module, min, max, default)) = PARAMS_LIST.get(i as usize) else {
        return false;
    };
    let info = unsafe { &mut *info };
    info.id = id;
    info.flags = flags;
    info.cookie = std::ptr::null_mut();
    copy_name(&mut info.name, name);
    copy_name(&mut info.module, module);
    (info.min_value, info.max_value, info.default_value) = (min, max, default);
    true
}

unsafe extern "C" fn params_text(_p: *const Plugin, id: u32, v: f64, out: *mut c_char, cap: u32)
                                 -> bool {
    let text = match id {
        GAIN | BAND_GAIN => format!("{v:.1} dB"),
        MODE => ["Clean", "Warm", "Hot"].get(v as usize).copied().unwrap_or("?").to_string(),
        ON => (if v >= 0.5 { "on" } else { "off" }).to_string(),
        SHAPE => (if v < 0.4 { "Soft" } else if v < 0.8 { "Hard" } else { "Clip" }).to_string(),
        CUTOFF => format!("{:.0} Hz", cutoff_hz(v)),
        _ => return false,
    };
    copy_name(unsafe { std::slice::from_raw_parts_mut(out, cap as usize) }, &text);
    true
}

unsafe extern "C" fn params_value(_p: *const Plugin, id: u32, text: *const c_char, out: *mut f64)
                                  -> bool {
    let text = unsafe { CStr::from_ptr(text) }.to_string_lossy();
    let Ok(hz) = text.trim().trim_end_matches("Hz").trim().parse::<f64>() else { return false };
    if id != CUTOFF || hz <= 0.0 {
        return false;
    }
    unsafe { *out = (hz / 20.0).log10() / 3.0 };
    true
}

static PARAMS: PluginParams = PluginParams {
    count: Some(params_count), get_info: Some(params_info), get_value: None,
    value_to_text: Some(params_text), text_to_value: Some(params_value), flush: None,
};

unsafe extern "C" fn latency_get(p: *const Plugin) -> u32 {
    unsafe { me(p) }.latency() as u32
}

static LATENCY: PluginLatency = PluginLatency { get: Some(latency_get) };

unsafe extern "C" fn p_extension(_p: *const Plugin, id: *const c_char) -> *const c_void {
    match unsafe { CStr::from_ptr(id) }.to_bytes() {
        b"clap.audio-ports" => &PORTS as *const PluginAudioPorts as *const c_void,
        b"clap.params" => &PARAMS as *const PluginParams as *const c_void,
        b"clap.latency" => &LATENCY as *const PluginLatency as *const c_void,
        _ => std::ptr::null(),
    }
}

// The library: its descriptors, factory and entry

struct Descriptors([PluginDescriptor; 3]);
unsafe impl Sync for Descriptors {}

struct Features([*const c_char; 3]);
unsafe impl Sync for Features {}

static EFFECT_FEATURES: Features = Features([crate::cstr!("audio-effect").as_ptr(), crate::cstr!("delay").as_ptr(),
                                             std::ptr::null()]);
static SYNTH_FEATURES: Features = Features([crate::cstr!("instrument").as_ptr(), std::ptr::null(),
                                            std::ptr::null()]);

const fn descriptor(id: &'static CStr, name: &'static CStr, features: &'static Features)
                    -> PluginDescriptor {
    PluginDescriptor { clap_version: VERSION, id: id.as_ptr(), name: name.as_ptr(),
                       vendor: crate::cstr!("MixLab tests").as_ptr(), url: std::ptr::null(),
                       manual_url: std::ptr::null(), support_url: std::ptr::null(),
                       version: crate::cstr!("1").as_ptr(), description: std::ptr::null(),
                       features: features.0.as_ptr() }
}

static DESCRIPTORS: Descriptors = Descriptors([
    descriptor(MONO, crate::cstr!("Test gain (mono)"), &EFFECT_FEATURES),
    descriptor(STEREO, crate::cstr!("Test gain (stereo)"), &EFFECT_FEATURES),
    descriptor(SYNTH, crate::cstr!("Test synth"), &SYNTH_FEATURES),
]);

unsafe extern "C" fn f_count(_f: *const PluginFactory) -> u32 {
    3
}

unsafe extern "C" fn f_descriptor(_f: *const PluginFactory, i: u32) -> *const PluginDescriptor {
    DESCRIPTORS.0.get(i as usize).map_or(std::ptr::null(), |d| d as *const PluginDescriptor)
}

unsafe extern "C" fn f_create(_f: *const PluginFactory, host: *const Host, id: *const c_char)
                              -> *const Plugin {
    let id = unsafe { CStr::from_ptr(id) };
    let Some(desc) = DESCRIPTORS.0.iter().find(|d| unsafe { CStr::from_ptr(d.id) } == id) else {
        return std::ptr::null();
    };
    // The host answers what a plugin asks
    assert!(!unsafe { ((*host).get_extension.unwrap())(host, crate::cstr!("clap.latency").as_ptr()) }.is_null());
    let plugin = Box::new(TestPlugin {
        clap: Plugin {
            desc, plugin_data: std::ptr::null_mut(), init: Some(p_init), destroy: Some(p_destroy),
            activate: Some(p_activate), deactivate: Some(p_nothing),
            start_processing: Some(p_start), stop_processing: Some(p_nothing),
            reset: Some(p_nothing), process: Some(p_process), get_extension: Some(p_extension),
            on_main_thread: Some(p_nothing),
        },
        host,
        channels: if id == STEREO { 2 } else { 1 },
        gain_db: 0.0, mode: 0.0, on: 1.0,
        line: [[0.0; DELAY]; 2], at: 0,
    });
    Box::into_raw(plugin) as *const Plugin
}

struct Factory(PluginFactory);
unsafe impl Sync for Factory {}

static FACTORY: Factory = Factory(PluginFactory {
    get_plugin_count: Some(f_count), get_plugin_descriptor: Some(f_descriptor),
    create_plugin: Some(f_create),
});

unsafe extern "C" fn e_init(_path: *const c_char) -> bool {
    true
}

unsafe extern "C" fn e_deinit() {}

unsafe extern "C" fn e_factory(id: *const c_char) -> *const c_void {
    if unsafe { CStr::from_ptr(id) } == PLUGIN_FACTORY_ID {
        &FACTORY.0 as *const PluginFactory as *const c_void
    } else {
        std::ptr::null()
    }
}

static ENTRY: PluginEntry = PluginEntry { clap_version: VERSION, init: Some(e_init),
                                          deinit: Some(e_deinit), get_factory: Some(e_factory) };

fn install() {
    static ONCE: OnceLock<()> = OnceLock::new();
    ONCE.get_or_init(|| add_test_entry(&ENTRY, "/tests/mixlab-test.clap"));
}

fn run(chain: &mut Chain, input: &[[f32; 2]], start: u64) -> Vec<[f32; 2]> {
    let mut out = Vec::new();
    let mut bufs = new_buffers();
    for (k, block) in input.chunks(MAX_FRAMES).enumerate() {
        for (i, f) in block.iter().enumerate() {
            bufs[0][i] = f[0];
            bufs[1][i] = f[1];
        }
        chain.process(&mut bufs, &[(start + (k * MAX_FRAMES) as u64, block.len())]);
        out.extend((0..block.len()).map(|i| [bufs[0][i], bufs[1][i]]));
    }
    out
}

fn ramp(n: usize) -> Vec<[f32; 2]> {
    (0..n).map(|i| [i as f32 / 1000.0, -(i as f32) / 1000.0]).collect()
}

#[test]
fn the_effects_are_offered_with_their_parameters_not_the_instruments() {
    install();
    let catalog = catalog(48000);
    let kinds: Vec<&str> = catalog.iter().map(|e| e.kind.as_str())
        .filter(|k| k.starts_with("clap:mixlab.test")).collect();
    assert_eq!(kinds, ["clap:mixlab.test.mono", "clap:mixlab.test.stereo"]);
    let mono = catalog.iter().find(|e| e.kind == "clap:mixlab.test.mono").unwrap();
    assert_eq!((mono.name.as_str(), mono.maker.as_str(), mono.category.as_str()),
               ("Test gain (mono)", "MixLab tests", "Delay"));
    assert_eq!((mono.audio_in, mono.audio_out), (1, 1));
    // Not the hidden one, nor the bypass (MixLab bypasses by itself); a
    // module names the one whose name another has
    let names: Vec<&str> = mono.params.iter().map(|p| p.name.as_str()).collect();
    assert_eq!(names, ["Gain", "Mode", "On", "Band 2/Gain", "Shape", "Cutoff"]);
    let p = &mono.params;
    assert_eq!((p[0].kind, p[0].unit.as_deref(), p[0].min, p[0].max, p[0].default),
               (ParamKind::Continuous, Some("dB"), -60.0, 24.0, 0.0));
    assert_eq!(p[1].kind, ParamKind::Choice);
    assert_eq!(p[1].choices, [(0.0, "Clean".to_string()), (1.0, "Warm".to_string()),
                              (2.0, "Hot".to_string())]);
    assert_eq!((p[2].kind, p[2].default), (ParamKind::Toggle, 1.0));
    assert_eq!(crate::effects::describe("clap:mixlab.test.stereo", 48000).unwrap().len(), 6);
    assert!(crate::effects::describe("clap:mixlab.test.none", 48000).is_err());
}

#[test]
fn a_mono_plugin_runs_once_per_channel_a_stereo_one_takes_both() {
    install();
    assert_eq!(crate::effects::output_channels("clap:mixlab.test.mono", 1).unwrap(), 1);
    assert_eq!(crate::effects::output_channels("clap:mixlab.test.mono", 2).unwrap(), 2);
    assert_eq!(crate::effects::output_channels("clap:mixlab.test.stereo", 1).unwrap(), 2);
    // A stereo track through the mono one: each channel its own
    let input = ramp(600);
    let mut chain = Chain::new(&[EffectSpec::new("clap:mixlab.test.mono", &[-6.0])], 2, 48000);
    assert!(chain.missing.is_empty());
    assert_eq!((chain.channels_out(), chain.latency()), (2, 3));
    let out = run(&mut chain, &input, 0);
    let g = 10f32.powf(-6.0 / 20.0);
    assert_eq!(out[2], [0.0, 0.0]);
    for i in [3, 300, 599] {
        assert_eq!(out[i], [input[i - 3][0] * g, input[i - 3][1] * g], "frame {i}");
    }
    // A mono track through the stereo one: both of its inputs
    let mut chain = Chain::new(&[EffectSpec::new("clap:mixlab.test.stereo", &[0.0])], 1, 48000);
    assert_eq!(chain.channels_out(), 2);
    let out = run(&mut chain, &input, 0);
    assert_eq!(out[100], [input[97][0], input[97][0]]);
}

#[test]
fn parameters_reach_the_plugin_on_their_frame_and_only_when_changed() {
    install();
    let mut spec = EffectSpec::new("clap:mixlab.test.stereo", &[0.0, 0.0, 1.0, 0.0, 0.0, 0.5]);
    spec.envelopes = vec![Envelope::new(vec![(1000, 0.0), (1000, -20.0)])];
    let before = EVENTS.get();
    let mut chain = Chain::new(&[spec], 2, 48000);
    // (given to it before mixing, to learn its latency)
    assert_eq!(EVENTS.get() - before, 6);
    let input = vec![[0.5f32, 0.25]; 2048];
    let out = run(&mut chain, &input, 0);
    // (the plugin applies its gain where its output is)
    let g = 10f32.powf(-20.0 / 20.0);
    assert_eq!(out[999], [0.5, 0.25]);
    assert_eq!(out[1000], [0.5 * g, 0.25 * g]);
    // Then only the gain's step
    assert_eq!(EVENTS.get() - before, 7);
}

#[test]
fn a_latency_a_parameter_changes_is_read_again() {
    install();
    // Known before mixing, from the settings given
    let chain = Chain::new(&[EffectSpec::new("clap:mixlab.test.mono", &[0.0, 1.0])], 1, 48000);
    assert_eq!(chain.latency(), 5);
    let mut chain = Chain::new(&[EffectSpec::new("clap:mixlab.test.mono", &[0.0, 0.0])], 1, 48000);
    assert_eq!(chain.latency(), 3);
    chain.set_param(0, 1, 2.0);
    run(&mut chain, &ramp(64), 0);
    assert_eq!(chain.latency(), 7);
}

#[test]
fn a_plugin_that_cannot_be_found_passes_the_sound_through() {
    install();
    let mut chain = Chain::new(&[EffectSpec::new("clap:mixlab.test.none", &[1.0])], 1, 48000);
    assert_eq!(chain.missing.len(), 1);
    assert!(chain.missing[0].1.contains("not found"), "{}", chain.missing[0].1);
    let input = ramp(10);
    let out: Vec<f32> = run(&mut chain, &input, 0).iter().map(|f| f[0]).collect();
    assert_eq!(out, input.iter().map(|f| f[0]).collect::<Vec<_>>());
}

#[test]
fn values_with_units_are_read() {
    assert_eq!(unit_of("1000 Hz").as_deref(), Some("Hz"));
    assert_eq!(unit_of("-6.0 dB").as_deref(), Some("dB"));
    assert_eq!(unit_of("50%").as_deref(), Some("%"));
    assert_eq!(unit_of("2,5 ms").as_deref(), Some("ms"));
    assert_eq!(unit_of("Warm"), None);
    assert_eq!(unit_of("12 parsecs"), None);
}

#[test]
fn values_given_as_fractions_are_shown_and_read_as_the_plugin_writes_them() {
    install();
    let params = crate::effects::describe("clap:mixlab.test.mono", 48000).unwrap();
    let (shape, cutoff) = (&params[4], &params[5]);
    // A stepped one: its texts along the range, each with a value giving it
    assert_eq!(shape.kind, ParamKind::Choice);
    let labels: Vec<&str> = shape.choices.iter().map(|(_, t)| t.as_str()).collect();
    assert_eq!(labels, ["Soft", "Hard", "Clip"]);
    assert_eq!((shape.choices[0].0, shape.choices[2].0), (0.0, 1.0));
    assert!((shape.choices[1].0 - 0.6).abs() < 0.01, "{}", shape.choices[1].0);
    for (v, t) in &shape.choices {
        assert_eq!(crate::effects::value_text("clap:mixlab.test.mono", 4, *v as f64).as_deref(),
                   Some(t.as_str()));
    }
    // A continuous one: no unit of its own (the texts say it), not
    // stepped by ratio
    assert!(cutoff.texts && shape.texts);
    assert_eq!((cutoff.kind, cutoff.unit.as_deref(), cutoff.logarithmic),
               (ParamKind::Continuous, None, false));
    assert_eq!(crate::effects::value_text("clap:mixlab.test.mono", 5, 0.5).as_deref(),
               Some("632 Hz"));
    let v = crate::effects::text_value("clap:mixlab.test.mono", 5, "2000 Hz").unwrap();
    assert!((cutoff_hz(v) - 2000.0).abs() < 1e-6);
    assert_eq!(crate::effects::text_value("clap:mixlab.test.mono", 5, "loud"), None);
    // (the gain is the plugin's own value: its unit is read)
    assert_eq!(params[0].unit.as_deref(), Some("dB"));
    // Not for the other effects
    assert_eq!(crate::effects::value_text("gain", 0, 1.0), None);
    assert_eq!(crate::effects::value_text("clap:mixlab.test.mono", 99, 1.0), None);
}

#[test]
fn a_sidechain_input_gets_what_is_sent_there() {
    install();
    let (mono, stereo) = ("clap:mixlab.test.mono", "clap:mixlab.test.stereo");
    assert_eq!(crate::effects::sidechain_channels(mono, 48000), 1);
    assert_eq!(crate::effects::sidechain_channels(stereo, 48000), 0);
    let left: Vec<f32> = (0..MAX_FRAMES).map(|i| i as f32).collect();
    let right: Vec<f32> = (0..MAX_FRAMES).map(|i| 3.0 * i as f32).collect();
    for ch in [1, 2] {
        let mut e = crate::effects::create(mono, ch, 48000).unwrap();
        e.set_sidechain(0, Some(&left));
        e.set_sidechain(1, Some(&right));
        let mut bufs = new_buffers();
        // (in two runs, as between envelope points)
        e.process(&mut bufs, 0..100);
        e.process(&mut bufs, 100..MAX_FRAMES);
        for i in 0..MAX_FRAMES {
            let x = i as f32;
            let want = if ch == 1 { [2.0 * x, 0.0] } else { [x, 3.0 * x] };
            assert_eq!([bufs[0][i], bufs[1][i]], want, "{ch}, frame {i}");
        }
        e.set_sidechain(0, None);
        e.set_sidechain(1, None);
        let mut bufs = new_buffers();
        e.process(&mut bufs, 0..MAX_FRAMES);
        assert!(bufs[0].iter().all(|&x| x == 0.0));
    }
}

#[test]
fn a_latency_changed_by_hand_or_automation_does_not_stop_a_movement() {
    // Its gain moved, its mode (which sets its latency) set by hand, then
    // by automation: still moved.  The mode itself moved: no more.
    install();
    let mode = describe("mixlab.test.stereo", 48000).unwrap().iter()
        .position(|p| p.name == "Mode").unwrap();
    let go = |moved: usize, by: f32, change: &dyn Fn(&mut Chain)| {
        let mut c = Chain::new(&[EffectSpec::new("clap:mixlab.test.stereo", &[])], 2, 48000);
        let m = crate::effects::MoveSpec { effect: 1, param: moved, factor: 1.0, log: false,
                                           min: -60.0, max: 24.0, together: 0 };
        c.set_moved(&mut vec![crate::effects::Moved::new(0, &m)]);
        let mut last = 0.0;
        for k in 0..60u64 {
            if k == 20 {
                change(&mut c);
            }
            c.moved_mut()[0].buf.fill(if k > 10 { by } else { 0.0 });
            let mut b = new_buffers();
            b.iter_mut().for_each(|x| x.fill(0.5));
            c.process(&mut b, &[(k * MAX_FRAMES as u64, MAX_FRAMES)]);
            last = b[0][MAX_FRAMES - 1];
        }
        (c.stopped, last, c.latency())
    };
    let (stopped, level, latency) = go(0, -20.0, &|c| c.set_param(0, mode, 1.0));
    assert!(stopped.is_none() && (level - 0.05).abs() < 1e-3 && latency == 5, "{level} {latency}");
    let step = Envelope::new(vec![(0, 0.0), (9000, 0.0), (9000, 1.0)]);
    let (stopped, level, latency) = go(0, -20.0, &|c| {
        c.set_envelope(0, mode, step.clone().map(Box::new));
    });
    assert!(stopped.is_none() && (level - 0.05).abs() < 1e-3 && latency == 5, "{level} {latency}");
    assert_eq!(go(mode, 1.0, &|_| {}).0, Some(0));
}
