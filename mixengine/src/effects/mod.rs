//! Effects and per-track effect chains
//!
//! A chain processes a track's block in place, effect after effect.  A
//! track starts mono or stereo (its file) and can become stereo along the
//! chain (pan, a stereo plugin); see docs/technical/ENGINE_DESIGN.md, "Effects".
//!
//! Automation: parameters may follow an envelope.  Effects that support it
//! (gain, pan) get a value per sample.  The others get their parameters set
//! at the start of each sub-block: sub-blocks end every CONTROL frames of
//! the project timeline and at every envelope point, so steps land exactly
//! on their frame and playback and export see the same values.

mod builtin;
pub mod check;
pub mod clap;
pub mod ladspa;
pub mod lv2;

use std::ops::Range;

use crate::bail;
use crate::envelope::Envelope;
use crate::error::Result;

pub use builtin::{delay_max, rate_scale, Clip, Delay, Gain, Highpass, LimiterSettings, Lowpass,
                  Pan, TruePeakLimiter, DELAY_MAX};

/// Largest number of frames an effect is run on at once
pub const MAX_FRAMES: usize = 256;
/// Control rate for automated plugin parameters, in frames
pub const CONTROL: u64 = 32;

/// Audio of a track being processed: up to 2 channels of MAX_FRAMES
pub type Buffers = [Vec<f32>; 2];

pub fn new_buffers() -> Buffers {
    [vec![0.0; MAX_FRAMES], vec![0.0; MAX_FRAMES]]
}

pub trait Effect: Send {
    /// Channels after this effect, given the channels before it
    fn channels_out(&self) -> usize;
    fn param_count(&self) -> usize;
    /// Value of parameter i when not given
    fn param_default(&self, _i: usize) -> f32 {
        0.0
    }
    fn set_param(&mut self, i: usize, v: f32);
    /// Process bufs[..channels][range] in place (range.len() <= MAX_FRAMES)
    fn process(&mut self, bufs: &mut Buffers, range: Range<usize>);
    /// How many frames the effect delays its input (a plugin's reported
    /// latency, read after it ran: lookahead compressors and limiters)
    fn latency(&self) -> usize {
        0
    }
    /// Whether latency() is known only once the effect ran (a plugin's
    /// latency output): see Chain::learn_latency
    fn reports_latency(&self) -> bool {
        false
    }
    /// Whether process_ramped is supported (else per-sample values are not
    /// computed for it: it gets set_param at the control rate)
    fn takes_ramped(&self) -> bool {
        false
    }
    /// Process with per-sample parameter values (vals[i][k] for frame
    /// range.start + k); false if the effect does not support it
    fn process_ramped(&mut self, _bufs: &mut Buffers, _range: Range<usize>, _vals: &[&[f32]])
                      -> bool {
        false
    }
    /// A send's copy of what it got this block (see builtin::SendFx)
    fn sending(&self) -> Option<&Buffers> {
        None
    }
}

/// What to instantiate
#[derive(Clone, Debug)]
pub struct EffectSpec {
    /// "gain" (dB), "amplitude" (a multiplier, 0-1), "pan" (0-100), "mono" (left %, right %:
    /// stereo to mono), "lowpass" (Hz), "highpass" (Hz),
    /// "clip" (percent of full scale), "ladspa:LABEL", "lv2:URI", "clap:ID";
    /// "limiter" (ceiling dB, release ms): the master limiter's settings,
    /// last on the mix track (see LimiterSettings); "truepeak-limiter"
    /// (ceiling dB, release ms): the same limiter on any track (see
    /// TruePeakLimiter)
    pub kind: String,
    pub params: Vec<f32>,
    pub enabled: bool,
    /// Per parameter: an envelope, or None for the constant value
    pub envelopes: Vec<Option<Envelope>>,
    /// A "send" (see builtin::SendFx): the bus it sends to (None: nowhere)
    pub bus: Option<usize>,
}

impl EffectSpec {
    /// The same effect, its envelopes at another rate (see
    /// Envelope::rescaled); its parameters are in Hz, ms or dB, and need
    /// no change
    pub fn rescaled(&self, from: u32, to: u32) -> Self {
        EffectSpec {
            envelopes: self.envelopes.iter()
                .map(|e| e.as_ref().map(|e| e.rescaled(from, to))).collect(),
            ..self.clone()
        }
    }

    pub fn new(kind: &str, params: &[f32]) -> Self {
        EffectSpec { kind: kind.to_string(), params: params.to_vec(), enabled: true,
                     envelopes: Vec::new(), bus: None }
    }

    /// A send sending to a bus at a level (dB)
    pub fn send(bus: usize, level_db: f32) -> Self {
        EffectSpec { bus: Some(bus), ..EffectSpec::new("send", &[level_db]) }
    }
}

/// Instantiate an effect for a given number of input channels
pub fn create(kind: &str, channels: usize, rate: u32) -> Result<Box<dyn Effect>> {
    Ok(match kind {
        "gain" => Box::new(Gain::new(channels)),
        "amplitude" => Box::new(Gain::amplitude(channels)),
        "pan" => Box::new(Pan::new(channels)),
        "mono" => Box::new(builtin::Mono::new(channels)),
        "lowpass" => Box::new(Lowpass::new(channels, rate)),
        "highpass" => Box::new(Highpass::new(channels, rate)),
        "clip" => Box::new(Clip::new(channels)),
        "limiter" => Box::new(LimiterSettings::new(channels)),
        "truepeak-limiter" => Box::new(TruePeakLimiter::new(channels, rate)),
        "delay" => Box::new(Delay::new(channels)),
        "time-delay" => Box::new(builtin::TimeDelay::new(channels, rate)),
        "send" => Box::new(builtin::SendFx::new(channels)),
        _ => {
            if let Some(label) = kind.strip_prefix("ladspa:") {
                Box::new(ladspa::LadspaEffect::new(label, channels, rate)?)
            } else if let Some(uri) = kind.strip_prefix("lv2:") {
                Box::new(lv2::Lv2Effect::new(uri, channels, rate)?)
            } else if let Some(id) = kind.strip_prefix("clap:") {
                Box::new(clap::ClapEffect::new(id, channels, rate)?)
            } else {
                bail!("unknown effect {kind}")
            }
        }
    })
}

/// Channels after an effect of this kind, given the channels before it
/// (without instantiating it)
pub fn output_channels(kind: &str, ch: usize) -> Result<usize> {
    Ok(match kind {
        "pan" => 2,
        "mono" => 1,
        "gain" | "amplitude" | "lowpass" | "highpass" | "clip" | "limiter" | "delay"
        | "truepeak-limiter" | "send" | "time-delay" => ch,
        _ => {
            if let Some(label) = kind.strip_prefix("ladspa:") {
                ladspa::output_channels(label, ch)?
            } else if let Some(uri) = kind.strip_prefix("lv2:") {
                lv2::output_channels(uri, ch)?
            } else if let Some(id) = kind.strip_prefix("clap:") {
                clap::output_channels(id, ch)?
            } else {
                bail!("unknown effect {kind}")
            }
        }
    })
}

/// A pan that keeps a mono track mono: centered and not automated (see
/// Pan)
fn pan_stays_mono(spec: &EffectSpec, ch: usize) -> bool {
    spec.kind == "pan" && ch == 1
        && spec.envelopes.first().map_or(true, |e| e.is_none())
        && spec.params.first().map_or(true, |&v| v == 50.0)
}

/// Channels after an effect, given the channels before it: as
/// output_channels, with a pan's settings taken into account
pub fn spec_channels(spec: &EffectSpec, ch: usize) -> Result<usize> {
    if pan_stays_mono(spec, ch) {
        return Ok(1);
    }
    output_channels(&spec.kind, ch)
}

/// The master limiter's settings: the last "limiter" effect of the mix
/// track's (the defaults without one)
pub fn limiter_config(specs: &[EffectSpec]) -> crate::dsp::LimiterConfig {
    let mut c = crate::dsp::LimiterConfig::default();
    if let Some(e) = specs.iter().rev().find(|e| e.kind == "limiter") {
        c.enabled = e.enabled;
        if let Some(&v) = e.params.first() {
            c.ceiling_db = v;
        }
        if let Some(&v) = e.params.get(1) {
            c.release_ms = v;
        }
    }
    c
}

/// Channels at the end of a list of effects (an effect that cannot be
/// loaded passes its input through: see Missing)
pub fn chain_channels(specs: &[EffectSpec], ch: usize) -> usize {
    let mut ch = ch;
    for s in specs {
        if s.enabled {
            ch = spec_channels(s, ch).unwrap_or(ch);
        }
    }
    ch
}

/// Stands in for an effect that cannot be loaded (plugin not installed,
/// unknown id): passes the audio through and keeps the parameters, so
/// that the chain's effect indices stay those of the project
struct Missing {
    ch: usize,
    /// The channels the effect would give (what chain_channels says, so
    /// that the chain and the engine agree): a mono input is copied to
    /// both sides when that is 2
    out: usize,
    params: usize,
}

impl Effect for Missing {
    fn channels_out(&self) -> usize {
        self.out
    }

    fn param_count(&self) -> usize {
        self.params
    }

    fn set_param(&mut self, _i: usize, _v: f32) {}

    fn process(&mut self, bufs: &mut Buffers, range: Range<usize>) {
        if self.ch == 1 && self.out == 2 {
            let [l, r] = bufs;
            r[range.clone()].copy_from_slice(&l[range]);
        }
    }
}

/// Frames of silence a chain's plugins run to report their latency
const LEARN_FRAMES: usize = 64;

struct Slot {
    effect: Box<dyn Effect>,
    enabled: bool,
    params: Vec<f32>,
    envelopes: Vec<Option<Box<Envelope>>>,
    /// Channels before and after
    ch_in: usize,
    ch_out: usize,
    /// Per-sample parameter values (automated effects that support it)
    ramp: Vec<Vec<f32>>,
    /// A LADSPA, LV2 or CLAP plugin
    plugin: bool,
}

/// The effects of one track
pub struct Chain {
    slots: Vec<Slot>,
    pub channels_in: usize,
    /// Effects that could not be loaded (index, why): they pass the audio
    /// through
    pub missing: Vec<(usize, String)>,
    /// Non-finite samples (NaN, infinities) a plugin produced so far,
    /// replaced with silence so that they do not spread to the whole mix
    pub nonfinite: u64,
    /// The effect (its index) whose output had the last of them
    pub nonfinite_at: usize,
    /// The project frames given last, as (input count, frame, length)
    /// runs, the latest last: where the audio an effect gets after
    /// delaying effects came from (see `source`).  Allocated once, at most
    /// TRAIL runs.
    trail: std::collections::VecDeque<(u64, u64, usize)>,
    /// Frames given so far, counted from GIVEN (so that a delay never
    /// reaches below 0)
    given: u64,
    /// The point probed (see Mixer's probe): what effect k gets is copied
    /// to `probed` as it goes by, bypassed or not; None, or k at the end
    /// (the chain's output, the node's own), nothing
    pub probe: Option<usize>,
    probed: Buffers,
    probed_ch: usize,
    /// The longest latency compensated at its rate (delay_max)
    pub cap: usize,
}

const GIVEN: u64 = 1 << 40;

/// Runs of frames remembered (a loop wraps or a seek starts a run)
const TRAIL: usize = 512;

/// Something the real-time thread replaced, to free elsewhere
pub enum Garbage {
    Chain(Box<Chain>),
    Envelope(Box<Envelope>),
    Stretcher(Box<crate::stretch::Stretcher>),
    Primed(Box<crate::mixer::Primed>),
    Routing(Box<crate::routing::Routing>),
    Feeds(Box<Vec<Option<std::sync::Arc<crate::feed::Feed>>>>),
    Lags(Box<Vec<usize>>),
}

impl Chain {
    /// Effects that cannot be loaded are replaced by a pass-through (see
    /// `missing`)
    pub fn new(specs: &[EffectSpec], channels: usize, rate: u32) -> Self {
        let mut slots = Vec::new();
        let mut missing = Vec::new();
        let mut ch = channels;
        for (k, spec) in specs.iter().enumerate() {
            let created = if pan_stays_mono(spec, ch) {
                Ok(Box::new(Pan::mono()) as Box<dyn Effect>)
            } else {
                create(&spec.kind, ch, rate)
            };
            let mut effect = match created {
                Ok(e) => e,
                Err(e) => {
                    missing.push((k, e.0));
                    let out = spec_channels(spec, ch).unwrap_or(ch).clamp(1, 2);
                    Box::new(Missing { ch, out, params: spec.params.len() })
                }
            };
            let n = effect.param_count();
            let mut params = spec.params.clone();
            params.truncate(n);
            for i in params.len()..n {
                params.push(effect.param_default(i));
            }
            for (i, &v) in params.iter().enumerate() {
                effect.set_param(i, v);
            }
            let mut envelopes: Vec<Option<Box<Envelope>>> = spec.envelopes.iter()
                .map(|e| e.clone().map(Box::new)).collect();
            envelopes.resize_with(n, || None);
            envelopes.truncate(n);
            let ch_out = if spec.enabled { effect.channels_out() } else { ch };
            // (per-sample values: only for effects that take them)
            let ramp = if effect.takes_ramped() {
                (0..n).map(|_| vec![0.0; MAX_FRAMES]).collect()
            } else {
                Vec::new()
            };
            let plugin = ["ladspa:", "lv2:", "clap:"].iter().any(|p| spec.kind.starts_with(p));
            slots.push(Slot { effect, enabled: spec.enabled, params, envelopes, ch_in: ch, plugin,
                              ch_out, ramp });
            ch = ch_out;
        }
        let mut chain = Chain { slots, channels_in: channels, missing, nonfinite: 0,
                                nonfinite_at: 0,
                                probe: None, probed: new_buffers(), probed_ch: 0,
                                trail: std::collections::VecDeque::with_capacity(TRAIL),
                                given: GIVEN, cap: delay_max(rate) };
        chain.learn_latency();
        chain
    }

    /// Plugins with a latency output report it once they ran: those run
    /// once, on a short silence, so that the chain's latency is known
    /// before it mixes (the tracks read that far ahead, see
    /// Mixer::render).  The others are not run: their output stays the
    /// same as without this.
    fn learn_latency(&mut self) {
        if !self.slots.iter().any(|s| s.effect.reports_latency()) {
            return;
        }
        let mut bufs = new_buffers();
        for slot in self.slots.iter_mut().filter(|s| s.effect.reports_latency()) {
            for b in bufs.iter_mut() {
                b[..LEARN_FRAMES].fill(0.0);
            }
            slot.effect.process(&mut bufs, 0..LEARN_FRAMES);
        }
    }

    /// How many frames the chain delays its input: its enabled effects'
    /// latencies (as last reported)
    pub fn latency(&self) -> usize {
        self.slots.iter().filter(|s| s.enabled).map(|s| s.effect.latency()).sum()
    }

    /// Its latency as the mix compensates it: at most `cap`
    pub fn compensated(&self) -> usize {
        self.latency().min(self.cap)
    }

    /// The latency before effect fx (see latency_before) as the mix
    /// compensates it: at most `cap`
    pub fn compensated_before(&self, fx: usize) -> usize {
        self.latency_before(fx).min(self.cap)
    }

    /// The most the chain may delay its input: all its effects'
    /// latencies, enabled or not (an effect enabled later adds its own)
    pub fn latency_bound(&self) -> usize {
        self.slots.iter().map(|s| s.effect.latency()).sum()
    }

    /// What send effect fx gave out in the last block (see builtin::SendFx),
    /// and its channels; None if it is not a send, or bypassed
    pub fn send(&self, fx: usize) -> Option<(&Buffers, usize)> {
        let slot = self.slots.get(fx).filter(|s| s.enabled)?;
        Some((slot.effect.sending()?, slot.ch_in))
    }

    /// What the probe point (see `probe`) got in the last block, and its
    /// channels; None without a probe in the chain, or at its end (the
    /// chain's output is then the node's)
    pub fn probed(&self) -> Option<(&Buffers, usize)> {
        self.probe.filter(|&k| k < self.slots.len()).map(|_| (&self.probed, self.probed_ch))
    }

    /// How many frames the enabled effects before effect fx delay the
    /// sound (where a send there gets its audio from)
    pub fn latency_before(&self, fx: usize) -> usize {
        self.slots.iter().take(fx).filter(|s| s.enabled).map(|s| s.effect.latency()).sum()
    }

    /// Channels at the end of the chain
    pub fn channels_out(&self) -> usize {
        self.slots.last().map_or(self.channels_in, |s| s.ch_out)
    }

    pub fn set_param(&mut self, fx: usize, i: usize, v: f32) {
        if let Some(s) = self.slots.get_mut(fx) {
            if i < s.params.len() {
                s.params[i] = v;
                if s.envelopes.get(i).map_or(true, |e| e.is_none()) {
                    s.effect.set_param(i, v);
                }
            }
        }
    }

    /// Install an envelope (or none); returns the previous one
    pub fn set_envelope(&mut self, fx: usize, i: usize, env: Option<Box<Envelope>>)
                        -> Option<Box<Envelope>> {
        let s = self.slots.get_mut(fx)?;
        if i >= s.envelopes.len() {
            return env;
        }
        let old = std::mem::replace(&mut s.envelopes[i], env);
        if s.envelopes[i].is_none() {
            if let Some(&v) = s.params.get(i) {
                s.effect.set_param(i, v);
            }
        }
        old
    }

    /// Enabling or disabling an effect that changes the channel count is
    /// refused (it would change the rest of the chain): rebuild instead
    pub fn set_enabled(&mut self, fx: usize, enabled: bool) -> bool {
        let Some(s) = self.slots.get_mut(fx) else { return false };
        let out = if enabled { s.effect.channels_out() } else { s.ch_in };
        if out != s.ch_out {
            return false;
        }
        s.enabled = enabled;
        true
    }

    /// Note the frames given (consecutive in the buffer), forgetting the
    /// runs no effect's delay reaches back to any more
    fn note_given(&mut self, segs: &[(u64, usize)]) {
        let reach = self.latency() as u64;
        while self.trail.len() > 1 {
            let (idx, _, len) = self.trail[0];
            if self.given - (idx + len as u64) < reach {
                break;
            }
            self.trail.pop_front();
        }
        for &(frame, len) in segs {
            if len == 0 {
                continue;
            }
            match self.trail.back_mut() {
                Some((_, f, l)) if *f + *l as u64 == frame => *l += len,
                _ => {
                    if self.trail.len() == TRAIL {
                        self.trail.pop_front();
                    }
                    self.trail.push_back((self.given, frame, len));
                }
            }
            self.given += len as u64;
        }
    }

    /// The project frame of input `i` (counted as `given`), and how many
    /// frames from it on are consecutive; before what is remembered (a
    /// chain still filling), as many frames before the first one
    fn source(&self, i: u64) -> (u64, usize) {
        for &(idx, frame, len) in self.trail.iter().rev() {
            if i >= idx {
                return (frame + (i - idx), (idx + len as u64 - i) as usize);
            }
        }
        match self.trail.front() {
            Some(&(idx, frame, _)) => (frame.saturating_sub(idx - i),
                                       (idx - i).min(MAX_FRAMES as u64) as usize),
            None => (0, MAX_FRAMES),
        }
    }

    /// Process bufs[..channels_in][..n], for the project frames given by
    /// segs (consecutive in the buffer: a loop wraps between them; n at
    /// most MAX_FRAMES).  The envelopes of an effect after effects that
    /// delay the sound are read that much earlier, where its audio comes
    /// from: along the frames given before (a loop's previous pass, not
    /// what precedes its start).
    /// Returns the channels at the end of the chain.
    pub fn process(&mut self, bufs: &mut Buffers, segs: &[(u64, usize)]) -> usize {
        let first = self.given;
        self.note_given(segs);
        let n = (self.given - first) as usize;
        debug_assert!(n <= MAX_FRAMES);
        let mut delay = 0u64;
        for k in 0..self.slots.len() {
            if self.probe == Some(k) {
                let ch = self.slots[k].ch_in.clamp(1, 2);
                for c in 0..ch {
                    self.probed[c][..n].copy_from_slice(&bufs[c][..n]);
                }
                self.probed_ch = ch;
            }
            if !self.slots[k].enabled {
                continue;
            }
            // What this effect gets comes from as many frames before as
            // the effects before it delay (lookahead plugins): its
            // automation is read there, run by run
            let mut at = 0;
            while at < n {
                let (frame, run) = self.source(first + at as u64 - delay);
                let len = run.min(n - at);
                run_slot(&mut self.slots[k], bufs, at..at + len, frame);
                at += len;
            }
            let slot = &self.slots[k];
            delay += slot.effect.latency() as u64;
            if slot.plugin {
                // A plugin's NaN would poison every stateful effect after
                // it (and the master limiter): replace them right away
                // (only plugins make them; the builtins refuse absurd
                // values)
                for buf in bufs.iter_mut().take(slot.ch_out) {
                    let block = &mut buf[..n];
                    // (looked for without a branch, which the compiler
                    // vectorizes; then replaced)
                    if block.iter().fold(false, |bad, x| bad | !x.is_finite()) {
                        for x in block.iter_mut() {
                            if !x.is_finite() {
                                *x = 0.0;
                                self.nonfinite += 1;
                            }
                        }
                        self.nonfinite_at = k;
                    }
                }
            }
        }
        self.channels_out()
    }
}

fn run_slot(slot: &mut Slot, bufs: &mut Buffers, range: Range<usize>, frame: u64) {
    if slot.envelopes.iter().all(|e| e.is_none()) {
        slot.effect.process(bufs, range);
        return;
    }
    // Per-sample values, if the effect takes them
    if slot.effect.takes_ramped() && slot.ramp.len() <= 16 {
        ramped(slot, bufs, range.clone(), frame);
        return;
    }
    control_rate(slot, bufs, range, frame);
}

/// The effect given per-sample values
fn ramped(slot: &mut Slot, bufs: &mut Buffers, range: Range<usize>, frame: u64) {
    let n = range.len();
    for (i, r) in slot.ramp.iter_mut().enumerate() {
        match &slot.envelopes[i] {
            Some(e) => e.fill(frame, &mut r[..n]),
            None => r[..n].fill(slot.params[i]),
        }
    }
    {
        // Avoid allocating: at most 16 automated slices on the stack
        let mut refs: [&[f32]; 16] = [&[]; 16];
        let count = slot.ramp.len().min(16);
        for (k, r) in slot.ramp.iter().take(count).enumerate() {
            refs[k] = &r[..n];
        }
        if slot.effect.process_ramped(bufs, range.clone(), &refs[..count]) {
            return;
        }
    }
    control_rate(slot, bufs, range, frame);
}

/// The effect's parameters set at the control rate and at envelope
/// points, the block processed in sub-blocks between
fn control_rate(slot: &mut Slot, bufs: &mut Buffers, range: Range<usize>, frame: u64) {
    let n = range.len();
    let mut f = frame;
    let end = frame + n as u64;
    while f < end {
        let mut stop = ((f / CONTROL) + 1) * CONTROL;
        for e in slot.envelopes.iter().flatten() {
            if let Some(p) = e.next_point(f) {
                stop = stop.min(p);
            }
        }
        let stop = stop.min(end);
        for (i, e) in slot.envelopes.iter().enumerate() {
            if let Some(e) = e {
                slot.effect.set_param(i, e.value(f));
            }
        }
        let a = range.start + (f - frame) as usize;
        let b = range.start + (stop - frame) as usize;
        slot.effect.process(bufs, a..b);
        f = stop;
    }
}

/// How a parameter is best edited
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum ParamKind {
    Continuous,
    /// Off (0) or on (1)
    Toggle,
    Integer,
    /// One of `choices`
    Choice,
}

/// Information about an effect parameter, for the UI
#[derive(Clone, Debug)]
pub struct ParamInfo {
    pub name: String,
    pub default: f32,
    pub min: f32,
    pub max: f32,
    pub kind: ParamKind,
    /// Best stepped by ratio (frequencies...)
    pub logarithmic: bool,
    /// Short unit ("dB", "Hz", "ms", "%"...)
    pub unit: Option<String>,
    /// Labelled values (LV2 scale points): a choice list when kind is
    /// Choice, otherwise notable values
    pub choices: Vec<(f32, String)>,
    /// The plugin writes and reads its values (CLAP: value_text,
    /// text_value), which may be fractions of the range
    pub texts: bool,
}

impl ParamInfo {
    pub fn new(name: &str, default: f32, min: f32, max: f32) -> Self {
        ParamInfo { name: name.to_string(), default, min, max, kind: ParamKind::Continuous,
                    logarithmic: false, unit: None, choices: Vec::new(), texts: false }
    }

    fn unit(mut self, unit: &str) -> Self {
        self.unit = Some(unit.to_string());
        self
    }

    fn log(mut self) -> Self {
        self.logarithmic = true;
        self
    }
}

/// An effect that can be used, for the effect browser
#[derive(Clone, Debug)]
pub struct EffectDesc {
    /// What `create` takes: "gain", "ladspa:LABEL", "lv2:URI", "clap:ID"...
    pub kind: String,
    pub name: String,
    pub maker: String,
    /// LV2 plugin class ("Reverb", "Filter"...), from a CLAP plugin's
    /// features; empty for LADSPA
    pub category: String,
    pub audio_in: usize,
    pub audio_out: usize,
    pub params: Vec<ParamInfo>,
}

fn builtin_params(kind: &str, rate: u32) -> Option<Vec<ParamInfo>> {
    let p = ParamInfo::new;
    Some(match kind {
        "gain" => vec![p("gain-db", 0.0, -60.0, 24.0).unit("dB")],
        "amplitude" => vec![p("amplitude", 1.0, 0.0, 1.0).unit("%")],
        "pan" => vec![p("right-%", 50.0, 0.0, 100.0).unit("%")],
        "mono" => vec![p("left-%", 50.0, 0.0, 100.0).unit("%"),
                       p("right-%", 50.0, 0.0, 100.0).unit("%")],
        "lowpass" | "highpass" =>
            vec![p("cutoff-freq", 1000.0, 20.0, (rate as f32 / 2.0).min(20000.0)).unit("Hz").log()],
        "clip" => vec![p("limit-%", 100.0, 0.0, 100.0).unit("%")],
        // (not in the catalog: a pure delay reporting its latency, for
        // tests, see Delay)
        "delay" => vec![p("frames", 0.0, 0.0, builtin::DELAY_MAX as f32)],
        // (the sound later, wanted, or earlier: see TimeDelay)
        "time-delay" => vec![p("delay-ms", 0.0, builtin::TIME_DELAY_MIN_MS,
                               builtin::TIME_DELAY_MAX_MS).unit("ms")],
        // (a send to a bus: its level; the bus is the routing's)
        "send" => vec![p("level-db", 0.0, -60.0, 24.0).unit("dB")],
        // ("limiter" is not in the catalog: only the mix track has one,
        // see LimiterSettings; "truepeak-limiter" is the same on any track)
        "limiter" | "truepeak-limiter" =>
            vec![p("ceiling-db", crate::dsp::LIMITER_CEILING_DB, -12.0, 0.0).unit("dBTP"),
                 p("release-ms", crate::dsp::LIMITER_RELEASE_MS, 1.0, 1000.0).unit("ms").log()],
        _ => return None,
    })
}

pub fn describe(kind: &str, rate: u32) -> Result<Vec<ParamInfo>> {
    if let Some(params) = builtin_params(kind, rate) {
        return Ok(params);
    }
    if let Some(label) = kind.strip_prefix("ladspa:") {
        ladspa::describe(label, rate)
    } else if let Some(uri) = kind.strip_prefix("lv2:") {
        lv2::describe(uri, rate)
    } else if let Some(id) = kind.strip_prefix("clap:") {
        clap::describe(id, rate)
    } else {
        bail!("unknown effect {kind}")
    }
}

/// A parameter's value as the plugin writes it, for the plugins that do
/// (ParamInfo::texts)
pub fn value_text(kind: &str, index: usize, value: f64) -> Option<String> {
    clap::value_text(kind.strip_prefix("clap:")?, index, value)
}

/// The value of a text as the plugin reads it (ParamInfo::texts)
pub fn text_value(kind: &str, index: usize, text: &str) -> Option<f64> {
    clap::text_value(kind.strip_prefix("clap:")?, index, text)
}

/// Every effect that can be used: the builtins, then the LADSPA, LV2 and
/// CLAP plugins that have audio inputs and outputs and that this host can
/// run
pub fn catalog(rate: u32) -> Vec<EffectDesc> {
    let mut v: Vec<EffectDesc> = [("amplitude", "Amplitude"), ("gain", "Gain"), ("pan", "Pan"),
                                  ("mono", "Stereo to mono"), ("lowpass", "Lowpass filter"),
                                  ("highpass", "Highpass filter"), ("clip", "Clip"),
                                  ("time-delay", "Delay"),
                                  ("truepeak-limiter", "Track limiter")]
        .iter().map(|&(kind, name)| EffectDesc {
            kind: kind.to_string(), name: name.to_string(), maker: "MixLab".to_string(),
            category: "Builtin".to_string(), audio_in: 1, audio_out: 1,
            params: builtin_params(kind, rate).unwrap(),
        }).collect();
    v.extend(ladspa::catalog(rate));
    v.extend(lv2::catalog(rate));
    v.extend(clap::catalog(rate));
    v
}

/// Run f with the process's stderr sent to /dev/null: plugin libraries and
/// lilv print diagnostics there, which would garble a terminal UI
pub(crate) fn quiet<T>(f: impl FnOnce() -> T) -> T {
    use std::ffi::c_int;
    extern "C" {
        fn dup(fd: c_int) -> c_int;
        fn dup2(old: c_int, new: c_int) -> c_int;
        fn close(fd: c_int) -> c_int;
        fn open(path: *const std::ffi::c_char, flags: c_int, ...) -> c_int;
    }
    static LOCK: std::sync::Mutex<()> = std::sync::Mutex::new(());
    let _g = LOCK.lock().unwrap_or_else(|e| e.into_inner());
    unsafe {
        let saved = dup(2);
        let null = open(crate::cstr!("/dev/null").as_ptr(), 1);
        if saved < 0 || null < 0 {
            return f();
        }
        dup2(null, 2);
        close(null);
        let r = f();
        dup2(saved, 2);
        close(saved);
        r
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::dsp::db_to_gain;

    fn run(chain: &mut Chain, input: &[f32], start: u64) -> Vec<f32> {
        let mut out = Vec::new();
        let mut bufs = new_buffers();
        for (k, block) in input.chunks(MAX_FRAMES).enumerate() {
            bufs[0][..block.len()].copy_from_slice(block);
            chain.process(&mut bufs, &[(start + (k * MAX_FRAMES) as u64, block.len())]);
            out.extend_from_slice(&bufs[0][..block.len()]);
        }
        out
    }

    #[test]
    fn mono_mixes_the_sides_at_their_percentages() {
        // Stereo in, mono out: left at 50 %, right at 50 % by default
        let mut chain = Chain::new(&[EffectSpec::new("mono", &[])], 2, 48000);
        assert_eq!(chain.channels_out(), 1);
        let mut bufs = new_buffers();
        bufs[0][..4].copy_from_slice(&[1.0, 0.5, 0.0, -1.0]);
        bufs[1][..4].copy_from_slice(&[0.0, 0.5, 1.0, -1.0]);
        assert_eq!(chain.process(&mut bufs, &[(0, 4)]), 1);
        assert_eq!(&bufs[0][..4], &[0.5, 0.5, 0.5, -1.0]);
        // The left alone, then 100 % left and 25 % right
        for (params, want) in [([100.0, 0.0], [1.0, 0.5, 0.0, -1.0]),
                               ([100.0, 25.0], [1.0, 0.625, 0.25, -1.25])] {
            let mut chain = Chain::new(&[EffectSpec::new("mono", &params)], 2, 48000);
            bufs[0][..4].copy_from_slice(&[1.0, 0.5, 0.0, -1.0]);
            bufs[1][..4].copy_from_slice(&[0.0, 0.5, 1.0, -1.0]);
            chain.process(&mut bufs, &[(0, 4)]);
            assert_eq!(&bufs[0][..4], &want, "{params:?}");
        }
        // A mono input is both sides; a pan after it makes it stereo
        let mut chain = Chain::new(&[EffectSpec::new("mono", &[50.0, 25.0])], 1, 48000);
        assert_eq!(run(&mut chain, &[0.8], 0), vec![0.6]);
        let chain = Chain::new(&[EffectSpec::new("mono", &[]), EffectSpec::new("pan", &[30.0])],
                               2, 48000);
        assert_eq!(chain.channels_out(), 2);
    }

    #[test]
    fn mono_follows_its_automation_frame_by_frame() {
        let mut mono = EffectSpec::new("mono", &[50.0, 50.0]);
        mono.envelopes = vec![Envelope::new(vec![(80, 50.0), (80, 100.0)]),
                              Envelope::new(vec![(160, 50.0), (160, 0.0)])];
        let mut chain = Chain::new(&[mono], 2, 48000);
        let mut bufs = new_buffers();
        bufs[0][..250].fill(1.0);
        bufs[1][..250].fill(0.5);
        chain.process(&mut bufs, &[(0, 250)]);
        assert_eq!((bufs[0][79], bufs[0][80], bufs[0][159], bufs[0][160]),
                   (0.75, 1.25, 1.25, 1.0));
    }

    #[test]
    fn non_finite_automation_values_never_hang_or_poison() {
        // A NaN or infinite point is left out of the envelope; the ramped
        // effects get through runs of NaN anyway (they used to spin)
        let e = Envelope::new(vec![(0, f32::NAN), (100, f32::INFINITY), (200, -6.0)]).unwrap();
        assert_eq!(e.points(), &[(200, -6.0)]);
        assert!(Envelope::new(vec![(0, f32::NAN)]).is_none());
        for kind in ["gain", "amplitude", "pan", "mono"] {
            let mut fx = create(kind, 1, 48000).unwrap();
            fx.set_param(0, if kind == "pan" || kind == "mono" { 50.0 } else { 0.0 });
            let mut bufs = new_buffers();
            bufs[0][..64].fill(0.5);
            let nan = [f32::NAN; 64];
            let mut vals = [0.0f32; 64];
            vals[..32].copy_from_slice(&nan[..32]);
            let refs: [&[f32]; 2] = [&vals, &vals];
            assert!(fx.process_ramped(&mut bufs, 0..64, &refs));
            assert!(bufs[0][..64].iter().all(|x| x.is_finite()), "{kind}");
            let refs: [&[f32]; 2] = [&nan, &nan];
            assert!(fx.process_ramped(&mut bufs, 0..64, &refs));
            assert!(bufs[0][..64].iter().all(|x| x.is_finite()), "{kind}");
        }
    }

    #[test]
    fn gain_envelope_is_sample_accurate() {
        let mut gain = EffectSpec::new("gain", &[0.0]);
        gain.envelopes = vec![Envelope::new(vec![(1000, 0.0), (1100, -20.0), (1500, -20.0),
                                                 (1500, 6.0)])];
        let mut chain = Chain::new(&[gain], 1, 48000);
        let out = run(&mut chain, &vec![1.0; 2048], 0);
        assert_eq!(out[999], 1.0);
        assert_eq!(out[1050], db_to_gain(-10.0));
        assert_eq!(out[1499], db_to_gain(-20.0));
        // The step lands on its frame
        assert_eq!(out[1500], db_to_gain(6.0));
    }

    #[test]
    fn amplitude_ramps_linearly_down_to_silence() {
        let mut amp = EffectSpec::new("amplitude", &[1.0]);
        amp.envelopes = vec![Envelope::new(vec![(1000, 1.0), (1100, 0.0), (1500, 0.0),
                                                (1500, 0.5)])];
        let mut chain = Chain::new(&[amp], 1, 48000);
        let out = run(&mut chain, &vec![0.8; 2048], 0);
        assert_eq!(out[999], 0.8);
        assert!((out[1050] - 0.4).abs() < 1e-6, "{}", out[1050]);
        assert_eq!(out[1100], 0.0);
        assert_eq!(out[1499], 0.0);
        assert_eq!(out[1500], 0.4);
        // A constant value, as a multiplier
        let mut chain = Chain::new(&[EffectSpec::new("amplitude", &[0.25])], 1, 48000);
        assert_eq!(run(&mut chain, &[0.8; 64], 0)[10], 0.2);
    }

    #[test]
    fn sub_block_automation_steps_on_the_exact_frame() {
        // The clip effect takes its parameter per sub-block
        let mut clip = EffectSpec::new("clip", &[100.0]);
        clip.envelopes = vec![Envelope::new(vec![(1234, 100.0), (1234, 10.0)])];
        let mut chain = Chain::new(&[clip], 1, 48000);
        let out = run(&mut chain, &vec![0.5; 2048], 0);
        assert_eq!(out[1233], 0.5);
        assert_eq!(out[1234], 0.1);
        // A ramp is followed at the control rate
        let mut clip = EffectSpec::new("clip", &[100.0]);
        clip.envelopes = vec![Envelope::new(vec![(0, 100.0), (2048, 0.0)])];
        let mut chain = Chain::new(&[clip], 1, 48000);
        let out = run(&mut chain, &vec![1.0; 2048], 0);
        for f in [0usize, 31, 32, 1000, 2047] {
            let sub = (f as u64 / CONTROL) * CONTROL;
            let limit = (100.0 - 100.0 * sub as f64 / 2048.0) as f32;
            assert_eq!(out[f], (limit as f64 / 100.0) as f32, "frame {f}");
        }
    }

    #[test]
    fn channels_along_the_chain() {
        let specs = [EffectSpec::new("gain", &[0.0]), EffectSpec::new("pan", &[20.0]),
                     EffectSpec::new("lowpass", &[3000.0])];
        let chain = Chain::new(&specs, 1, 48000);
        assert_eq!(chain.channels_out(), 2);
        assert_eq!(chain_channels(&specs, 1), 2);
        let mut off = specs.to_vec();
        off[1].enabled = false;
        assert_eq!(chain_channels(&off, 1), 1);
        assert_eq!(output_channels("ladspa:zita-reverb", 1).unwrap(), 2);
        assert_eq!(output_channels("ladspa:hardLimiter", 2).unwrap(), 2);
        assert_eq!(output_channels("ladspa:hardLimiter", 1).unwrap(), 1);
        assert!(output_channels("ladspa:no-such-plugin", 1).is_err());
    }

    #[test]
    fn a_centered_pan_keeps_a_mono_track_mono() {
        let centered = [EffectSpec::new("pan", &[50.0])];
        let mut chain = Chain::new(&centered, 1, 48000);
        assert_eq!((chain.channels_out(), chain_channels(&centered, 1)), (1, 1));
        assert_eq!(run(&mut chain, &[0.25; 10], 0), vec![0.25; 10]);
        // Stereo tracks stay stereo; off centre or automated, stereo
        assert_eq!(chain_channels(&centered, 2), 2);
        assert_eq!(chain_channels(&[EffectSpec::new("pan", &[50.5])], 1), 2);
        let mut automated = EffectSpec::new("pan", &[50.0]);
        automated.envelopes = vec![Envelope::new(vec![(0, 50.0), (100, 50.0)])];
        assert_eq!(chain_channels(&[automated.clone()], 1), 2);
        assert_eq!(Chain::new(&[automated], 1, 48000).channels_out(), 2);
    }

    #[test]
    fn bypass_keeps_the_signal() {
        let mut chain = Chain::new(&[EffectSpec::new("gain", &[-20.0])], 1, 48000);
        assert!(chain.set_enabled(0, false));
        assert_eq!(run(&mut chain, &[0.25; 10], 0), vec![0.25; 10]);
        // A pan changes the channel count: refused, the chain is rebuilt
        let mut chain = Chain::new(&[EffectSpec::new("pan", &[30.0])], 1, 48000);
        assert!(!chain.set_enabled(0, false));
        // Centered on a mono track it does not
        let mut chain = Chain::new(&[EffectSpec::new("pan", &[50.0])], 1, 48000);
        assert!(chain.set_enabled(0, false));
    }

    #[test]
    fn ladspa_parameters_and_defaults() {
        let params = describe("ladspa:sc4", 48000).unwrap();
        assert_eq!(params.len(), 7);
        assert_eq!(params[3].name, "Threshold level (dB)");
        // Missing parameters take the plugin's defaults
        let chain = Chain::new(&[EffectSpec::new("ladspa:sc4", &[0.0, 10.0])], 2, 48000);
        assert_eq!(chain.slots[0].params.len(), 7);
        assert_eq!(chain.slots[0].params[1], 10.0);
        assert_eq!(chain.slots[0].params[4], 1.0); // ratio: default 1
    }

    /// Run frames 0..n of `input(channel, frame)` through a chain, by
    /// blocks of 128: the channels out
    fn through(chain: &mut Chain, ch: usize, n: usize, input: impl Fn(usize, usize) -> f32)
               -> Vec<Vec<f32>> {
        let mut out = vec![Vec::new(); ch];
        for start in (0..n).step_by(128) {
            let mut bufs = new_buffers();
            for (c, b) in bufs.iter_mut().enumerate().take(ch) {
                for (k, x) in b[..128].iter_mut().enumerate() {
                    *x = input(c, start + k);
                }
            }
            assert_eq!(chain.process(&mut bufs, &[(start as u64, 128)]), ch);
            for (o, b) in out.iter_mut().zip(&bufs) {
                o.extend_from_slice(&b[..128]);
            }
        }
        out
    }

    #[test]
    fn a_time_delay_delays_mono_and_stereo_and_reports_no_latency() {
        // 10 ms at 48 kHz: 480 frames later, each channel, nothing else;
        // wanted, so no latency to compensate
        let input = |c: usize, n: usize| (n as f32 + 1.0) * if c == 0 { 1.0 } else { -1.0 };
        for ch in [1, 2] {
            let mut chain = Chain::new(&[EffectSpec::new("time-delay", &[10.0])], ch, 48000);
            assert_eq!((chain.latency(), chain.latency_bound()), (0, 0));
            for (c, out) in through(&mut chain, ch, 1024, input).iter().enumerate() {
                assert!(out[..480].iter().all(|&x| x == 0.0), "{ch} channels: before");
                for (n, &x) in out.iter().enumerate().skip(480) {
                    assert_eq!(x, input(c, n - 480), "{ch} channels: frame {n}");
                }
            }
        }
    }

    #[test]
    fn a_negative_time_delay_reports_its_time_and_delays_nothing() {
        // -10 ms: 480 frames of latency, for the mix to read the track that
        // much ahead; the sound untouched.  -1000 ms as long at any rate
        // (delay_max: DELAY_MAX frames at 48 kHz, more above).
        let input = |c: usize, n: usize| (n + c) as f32;
        for ch in [1, 2] {
            let mut chain = Chain::new(&[EffectSpec::new("time-delay", &[-10.0])], ch, 48000);
            assert_eq!((chain.latency(), chain.latency_bound()), (480, 480));
            for (c, out) in through(&mut chain, ch, 512, input).iter().enumerate() {
                assert!(out.iter().enumerate().all(|(n, &x)| x == input(c, n)), "{ch} channels");
            }
        }
        for rate in [44100, 48000, 88200, 96000, 192000, 384000] {
            let chain = Chain::new(&[EffectSpec::new("time-delay", &[-1000.0])], 1, rate);
            assert_eq!(chain.compensated(), rate as usize, "{rate} Hz");
        }
        let mut chain = Chain::new(&[EffectSpec::new("time-delay", &[-1000.0])], 1, 192000);
        // (back to a positive time: no latency)
        chain.set_param(0, 0, 5.0);
        assert_eq!(chain.latency(), 0);
    }

    #[test]
    fn the_sizes_holding_a_time_scale_with_the_rate() {
        let scales = [(8000, 1), (44100, 1), (48000, 1), (48001, 2), (88200, 2), (96000, 2),
                      (176400, 4), (192000, 4), (352800, 8), (384000, 8)];
        for (rate, scale) in scales {
            assert_eq!(builtin::rate_scale(rate), scale, "{rate} Hz");
            assert_eq!(builtin::delay_max(rate), builtin::DELAY_MAX * scale, "{rate} Hz");
            // (at least 1.36 s, the time DELAY_MAX holds at 48 kHz)
            assert!(builtin::delay_max(rate) as f64 / rate as f64 >= 1.36, "{rate} Hz");
        }
    }

    #[test]
    fn a_time_delay_changed_while_running_crossfades_without_a_jump() {
        // A slow sine through 5 ms, then 20 ms: the change goes over
        // TIME_DELAY_FADE_MS (480 frames), no step larger than the sine's
        // own plus the fade's share of the gap between the two (at most
        // 2 / 480): a click would step by the signal's size
        let mut fx = create("time-delay", 1, 48000).unwrap();
        fx.set_param(0, 5.0);
        let step = 2.0 * std::f32::consts::PI * 50.0 / 48000.0;
        let sine = |n: usize| (n as f32 * step).sin();
        let mut out = Vec::new();
        for block in 0..40 {
            if block == 20 {
                fx.set_param(0, 20.0);
            }
            let mut bufs = new_buffers();
            for (k, x) in bufs[0][..128].iter_mut().enumerate() {
                *x = sine(block * 128 + k);
            }
            fx.process(&mut bufs, 0..128);
            out.extend_from_slice(&bufs[0][..128]);
        }
        for (n, w) in out.windows(2).enumerate().skip(240) {
            assert!((w[1] - w[0]).abs() <= step + 2.0 / 480.0 + 1e-5, "frame {}: a jump", n + 1);
        }
        // (then the new time exactly)
        for (n, &x) in out.iter().enumerate().skip(20 * 128 + 480 + 1) {
            assert!((x - sine(n - 960)).abs() < 1e-6, "frame {n}");
        }
    }
}
