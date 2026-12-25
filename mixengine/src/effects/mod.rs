// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Effects and per-track effect chains
//!
//! A chain processes a track's block in place, effect after effect.  A
//! track starts mono or stereo (its file) and can become stereo along the
//! chain (pan, a stereo plugin); see docs/technical/EFFECTS_DESIGN.md.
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
    /// Whether it is on, from 1 (on) to 0 (off: what it gets goes through
    /// as if it were bypassed), in between its output crossfading to its
    /// input; following on_envelope if any.  Unlike `enabled` (a bypass,
    /// as a mute), it changes along the song: see Chain::process.
    pub on: f32,
    pub on_envelope: Option<Envelope>,
}

/// The parameter index standing for an effect's on/off (EffectSpec::on)
/// in set_param, set_envelope and param_value
pub const EFFECT_ON: usize = usize::MAX;

impl EffectSpec {
    /// The same effect, its envelopes at another rate (see
    /// Envelope::rescaled); its parameters are in Hz, ms or dB, and need
    /// no change
    pub fn rescaled(&self, from: u32, to: u32) -> Self {
        EffectSpec {
            envelopes: self.envelopes.iter()
                .map(|e| e.as_ref().map(|e| e.rescaled(from, to))).collect(),
            on_envelope: self.on_envelope.as_ref().map(|e| e.rescaled(from, to)),
            ..self.clone()
        }
    }

    pub fn new(kind: &str, params: &[f32]) -> Self {
        EffectSpec { kind: kind.to_string(), params: params.to_vec(), enabled: true,
                     envelopes: Vec::new(), bus: None, on: 1.0, on_envelope: None }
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
    /// On (EffectSpec::on) and its envelope; per-sample values, and what
    /// it got (to crossfade to), for a run when not simply on
    on: f32,
    on_env: Option<Box<Envelope>>,
    on_buf: Vec<f32>,
    dry: Buffers,
    /// What it got, as late as it delays the sound (a plugin reporting a
    /// latency: see DryLine), so that off it is as late as on
    dry_line: Option<DryLine>,
    /// Its automated values as its chain came to rest: each parameter's,
    /// then its On (see Chain::rests)
    at_rest: Vec<f32>,
}

impl Slot {
    /// Whether an automated value is, anywhere in n frames, other than as
    /// its chain came to rest: at both ends, and around each point between
    /// (an export's chunk may hold a whole passage)
    fn moves(&self, frame: u64, n: usize) -> bool {
        let last = frame + n as u64 - 1;
        self.envelopes.iter().map(|e| e.as_ref()).chain([self.on_env.as_ref()])
            .zip(&self.at_rest)
            .filter_map(|(e, &rest)| e.map(|e| (e, rest)))
            .any(|(e, rest)| {
                let mut at = frame;
                loop {
                    if e.value(at) != rest || (at > frame && e.value(at - 1) != rest) {
                        return true;
                    }
                    match e.next_point(at) {
                        Some(p) if p <= last => at = p,
                        _ => return e.value(last) != rest,
                    }
                }
            })
    }
}

/// A delay line for an effect's input, its latency long (see Slot::dry_line)
struct DryLine {
    bufs: [Vec<f32>; 2],
    pos: usize,
}

impl DryLine {
    fn new(cap: usize) -> Self {
        DryLine { bufs: [vec![0.0; cap + MAX_FRAMES], vec![0.0; cap + MAX_FRAMES]], pos: 0 }
    }

    /// In: channels of `input` (n frames); out: the same, `delay` frames
    /// later, into `input`
    fn delay(&mut self, input: &mut Buffers, channels: usize, n: usize, delay: usize) {
        let len = self.bufs[0].len();
        let delay = delay.min(len - n);
        for (c, line) in self.bufs.iter_mut().enumerate().take(channels) {
            for i in 0..n {
                line[(self.pos + i) % len] = input[c][i];
            }
            for i in 0..n {
                input[c][i] = line[(self.pos + len + i - delay) % len];
            }
        }
        self.pos = (self.pos + n) % len;
    }
}

/// Effects whose output for silence is silence at once, keeping no state
/// that silence would have changed (see Chain::quiet)
const STATELESS: [&str; 6] = ["gain", "amplitude", "pan", "mono", "clip", "send"];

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
    /// Only effects keeping no state (volumes, pans, sends...): silence in
    /// gives silence out, at once (see quiet)
    stateless: bool,
    /// Where its track is heard at all (TrackSpec::window), None:
    /// everywhere
    pub window: Option<(u64, u64)>,
    /// Frames of silence in that gave silence out, in a row (see rest)
    quiet_run: usize,
    /// Its effects at rest: silence in gives silence out until its input
    /// sounds again, so that it need not run (see rest)
    resting: bool,
    /// Frames of silence out for silence in, beyond its latency, before
    /// it rests (see rest_after)
    rest_after: usize,
    /// Frames not given to its effects since they rest (see catch_up)
    skipped: usize,
    /// The plugins' cycle (see plugin_cycle), and what they get to end
    /// it: None without a plugin
    cycle: Option<(usize, Buffers)>,
}

/// Below this, what a chain gives counts as silence (-140 dB) for resting
const REST_LEVEL: f32 = 1e-7;

/// Frames a chain of builtin effects gives silence for silence, beyond
/// its latency, before it rests
pub const REST_FRAMES: usize = 4096;

/// Seconds a chain with a plugin gives silence for silence before it
/// rests: what a plugin holds is unknown (an echo's next repeat after a
/// pause, a long reverb's tail)
pub const REST_PLUGIN_SECONDS: usize = 10;

/// How long a chain of these effects must give silence for silence
/// before it rests: REST_FRAMES for builtins, which hold nothing longer
/// than their latency, but a Delay's time (it reports none: what it
/// holds comes out up to 2 s later, after a pause perhaps); with a
/// plugin, REST_PLUGIN_SECONDS
fn rest_after(specs: &[EffectSpec], rate: u32) -> usize {
    let plugin = specs.iter().any(|s| ["ladspa:", "lv2:", "clap:"].iter()
        .any(|p| s.kind.starts_with(p)));
    if plugin {
        return REST_PLUGIN_SECONDS * rate as usize;
    }
    let mut frames = REST_FRAMES;
    if specs.iter().any(|s| s.kind == "time-delay") {
        frames += (builtin::TIME_DELAY_MAX_MS * rate as f32 / 1000.0).ceil() as usize;
    }
    frames
}

/// Frames after which a plugin with a cycle of its own is taken to be at
/// the same point of it: an autotune looks for the pitch every 512 frames
/// at 48 kHz, in a buffer of 2048 (x42's fat1), others work on such
/// blocks too; twice that at 96 kHz, 4 times at 192
fn plugin_cycle(rate: u32) -> usize {
    2048 * match rate { 0..=63_999 => 1, 64_000..=127_999 => 2, _ => 4 }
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
            // (a Delay has a latency once its time is made negative)
            let dry_line = (effect.reports_latency() || effect.latency() > 0
                            || spec.kind == "time-delay")
                .then(|| DryLine::new(delay_max(rate)));
            slots.push(Slot { effect, enabled: spec.enabled, params, envelopes, ch_in: ch, plugin,
                              ch_out, ramp, on: spec.on,
                              on_env: spec.on_envelope.clone().map(Box::new),
                              on_buf: vec![0.0; MAX_FRAMES], dry: new_buffers(), dry_line,
                              at_rest: vec![0.0; n + 1] });
            ch = ch_out;
        }
        let stateless = specs.iter().all(|s| STATELESS.contains(&s.kind.as_str()));
        let mut chain = Chain { slots, channels_in: channels, missing, nonfinite: 0,
                                nonfinite_at: 0,
                                probe: None, probed: new_buffers(), probed_ch: 0,
                                trail: std::collections::VecDeque::with_capacity(TRAIL),
                                given: GIVEN, cap: delay_max(rate), stateless, window: None,
                                quiet_run: 0, resting: false,
                                rest_after: rest_after(specs, rate), skipped: 0,
                                cycle: None };
        if chain.slots.iter().any(|s| s.plugin) {
            chain.cycle = Some((plugin_cycle(rate), new_buffers()));
        }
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

    /// Whether these frames of its input (segments) are all outside its
    /// track's window and the chain keeps no state: its output is then
    /// silence, without processing them (a piece's track, between its
    /// passages: see Mixer's TrackState::render_from, export's
    /// process_track)
    pub fn quiet(&self, segs: &[(u64, usize)]) -> bool {
        let Some((start, end)) = self.window else { return false };
        self.stateless && self.latency() == 0
            && segs.iter().all(|&(p, n)| p + n as u64 <= start || p >= end)
    }

    /// Whether its effects are at rest (see rest): silence in then gives
    /// silence out without running them
    pub fn resting(&self) -> bool {
        self.resting
    }

    /// Whether its effects are at rest for these frames of silence
    /// (segments): then they are not to be given to it (see catch_up).  With a plugin in the chain, an automated value other
    /// than when it came to rest wakes it: a generator may be brought in
    /// (its On, its level, an Amplitude after it), which its input, still
    /// silent, does not tell.
    pub fn rests(&mut self, segs: &[(u64, usize)]) -> bool {
        if self.resting && self.slots.iter().any(|s| s.plugin) {
            let changed = segs.iter().filter(|s| s.1 > 0)
                .any(|&(frame, n)| self.slots.iter().any(|s| s.moves(frame, n)));
            if changed {
                self.wake();
            }
        }
        if self.resting {
            self.skipped += segs.iter().map(|s| s.1).sum::<usize>();
        }
        self.resting
    }

    /// Before its next frames, from project frame `from` on: its plugins
    /// given the end of the silence they rested through, all but a whole
    /// number of cycles.  Silence leaves an autotune as it was one cycle before, so it
    /// goes on as if it had never stopped; stopped in the middle, it would
    /// look for the pitch at other moments, and splice the sound elsewhere.
    fn catch_up(&mut self, from: u64) {
        let skipped = std::mem::take(&mut self.skipped);
        let Some((cycle, mut bufs)) = self.cycle.take() else { return };
        let mut left = skipped % cycle;
        while left > 0 {
            let n = left.min(MAX_FRAMES);
            for b in bufs.iter_mut() {
                b[..n].fill(0.0);
            }
            self.run(&mut bufs, &[(from.saturating_sub(left as u64), n)]);
            left -= n;
        }
        self.cycle = Some((cycle, bufs));
    }

    /// Not at rest any more: what it gives is to be looked at again
    fn wake(&mut self) {
        self.quiet_run = 0;
        self.resting = false;
    }

    /// After processing n frames (its output in bufs, ch channels): whether
    /// its input was silent (the cache's zero page: a piece's track
    /// between passages, a file's silence).  Once silence in has given
    /// silence out (its sends and its probe too) for its latency and
    /// rest_after more, its effects are at rest: a filter's or a
    /// reverb's tail has died away, a delay line holds only silence, and
    /// the chain need not run until its input sounds again (see Mixer's
    /// TrackState::render_from, export's process_track).  An effect that
    /// makes sound of silence (a generator) never lets it rest.
    pub fn rest(&mut self, silent_in: bool, bufs: &Buffers, ch: usize, n: usize) {
        if !silent_in {
            self.quiet_run = 0;
            self.resting = false;
            return;
        }
        if self.resting {
            return;
        }
        let quiet = |b: &Buffers, ch: usize| {
            b[..ch.clamp(1, 2)].iter().all(|c| c[..n].iter().all(|v| v.abs() < REST_LEVEL))
        };
        let sends = self.slots.iter().filter(|s| s.enabled)
            .all(|s| s.effect.sending().map_or(true, |b| quiet(b, s.ch_in)));
        let probed = self.probed().map_or(true, |(b, ch)| quiet(b, ch));
        if quiet(bufs, ch) && sends && probed {
            self.quiet_run += n;
            self.resting = self.quiet_run >= self.latency_bound() + self.rest_after;
            if self.resting {
                let (frame, _) = self.source(self.given - 1);
                for s in &mut self.slots {
                    for i in 0..s.at_rest.len() {
                        let env = s.envelopes.get(i).unwrap_or(&s.on_env);
                        s.at_rest[i] = env.as_ref().map_or(0.0, |e| e.value(frame));
                    }
                }
            }
        } else {
            self.quiet_run = 0;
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
        self.wake();
        if let Some(s) = self.slots.get_mut(fx) {
            if i == EFFECT_ON {
                s.on = v;
            } else if i < s.params.len() {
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
        self.wake();
        let s = self.slots.get_mut(fx)?;
        if i == EFFECT_ON {
            return std::mem::replace(&mut s.on_env, env);
        }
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
        self.wake();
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
        if self.skipped > 0 {
            self.catch_up(segs[0].0);
        }
        self.run(bufs, segs)
    }

    fn run(&mut self, bufs: &mut Buffers, segs: &[(u64, usize)]) -> usize {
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
                run_switched(&mut self.slots[k], bufs, at..at + len, frame);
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

/// run_slot, as the effect is on: on, it runs; off, what it got goes
/// through; in between, its output crossfades to what it got.  Off, it
/// runs all the same, unheard: not run, it would hold what it got before
/// (a delay's line, a reverb's tail) and give it out once back on, long
/// after.  (The bypass is what spares its processing.)  What it got is as
/// late as it delays the sound (its dry line), so that the timing does not
/// change.
fn run_switched(slot: &mut Slot, bufs: &mut Buffers, range: Range<usize>, frame: u64) {
    if slot.on_env.is_none() && slot.on >= 1.0 && slot.dry_line.is_none() {
        run_slot(slot, bufs, range, frame);
        return;
    }
    let n = range.len();
    match &slot.on_env {
        Some(e) => e.fill(frame, &mut slot.on_buf[..n]),
        None => slot.on_buf[..n].fill(slot.on),
    }
    let all_on = slot.on_buf[..n].iter().all(|&v| v >= 1.0);
    let all_off = slot.on_buf[..n].iter().all(|&v| v <= 0.0);
    // What it got, for its channels out (a mono input on both sides, a
    // stereo one to mono halved), late by its latency
    let (ci, co) = (slot.ch_in.clamp(1, 2), slot.ch_out.clamp(1, 2));
    for c in 0..co {
        for i in 0..n {
            let x = if ci == 2 && co == 1 {
                0.5 * (bufs[0][range.start + i] + bufs[1][range.start + i])
            } else {
                bufs[c.min(ci - 1)][range.start + i]
            };
            slot.dry[c][i] = x;
        }
    }
    if let Some(line) = slot.dry_line.as_mut() {
        let latency = slot.effect.latency();
        line.delay(&mut slot.dry, co, n, latency);
    }
    run_slot(slot, bufs, range.clone(), frame);
    if all_on {
        return;
    }
    for c in 0..co {
        let out = &mut bufs[c][range.clone()];
        let dry = &slot.dry[c][..n];
        let on = &slot.on_buf[..n];
        if all_off {
            out.copy_from_slice(dry);
        } else {
            for ((o, &d), &g) in out.iter_mut().zip(dry).zip(on) {
                let g = g.clamp(0.0, 1.0);
                *o = *o * g + d * (1.0 - g);
            }
        }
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

    #[test]
    fn an_effect_switched_off_lets_its_input_through() {
        let input: Vec<f32> = (0..2048).map(|i| ((i * 37) % 101) as f32 / 101.0 - 0.5).collect();
        let gain = |on: f32| {
            let mut spec = EffectSpec::new("gain", &[6.0]);
            spec.on = on;
            Chain::new(&[spec], 1, 48000)
        };
        // On: +6 dB; off: as it came
        let on = run(&mut gain(1.0), &input, 0);
        assert!((on[100] - input[100] * db_to_gain(6.0)).abs() < 1e-5);
        assert_eq!(run(&mut gain(0.0), &input, 0), input);
        // Half on: halfway between
        let half = run(&mut gain(0.5), &input, 0);
        assert!((half[100] - 0.5 * (on[100] + input[100])).abs() < 1e-5);
        // Following an envelope: off, then on from frame 1000 (ramped over
        // 100 frames)
        let mut spec = EffectSpec::new("gain", &[6.0]);
        spec.on_envelope = Envelope::new(vec![(0, 0.0), (1000, 0.0), (1100, 1.0)]);
        let out = run(&mut Chain::new(&[spec], 1, 48000), &input, 0);
        assert_eq!(out[500], input[500]);
        assert!((out[1500] - on[1500]).abs() < 1e-5);
        assert!((out[1050] - 0.5 * (on[1050] + input[1050])).abs() < 1e-3);
        // Switched off at once while running (EFFECT_ON)
        let mut c = gain(1.0);
        c.set_param(0, EFFECT_ON, 0.0);
        assert_eq!(run(&mut c, &input, 0), input);
    }

    #[test]
    fn an_effect_back_on_does_not_give_out_what_it_held() {
        // A 10 ms Delay, on, off for 4000 frames, on again: sound only
        // while it was first on.  Nothing of it comes out the second time
        let input: Vec<f32> = (0..8000).map(|i| if i < 1000 { 0.5 } else { 0.0 }).collect();
        let mut spec = EffectSpec::new("time-delay", &[10.0]);
        spec.on_envelope = Envelope::new(vec![(0, 1.0), (1000, 1.0), (1000, 0.0), (5000, 0.0),
                                              (5000, 1.0)]);
        let out = run(&mut Chain::new(&[spec], 1, 48000), &input, 0);
        assert!(out[900] > 0.4 && out[4999] == 0.0);
        let late = out[5000..].iter().fold(0.0f32, |m, v| m.max(v.abs()));
        assert_eq!(late, 0.0, "the sound from before it was switched off");
    }

    #[test]
    fn a_generator_s_passage_within_a_chunk_wakes_its_chain() {
        // An export asks for 65536 frames at once: On 0, 1 and 0 again
        // within them
        let mut tone = EffectSpec::new("lv2:urn:none", &[]);
        tone.on_envelope = Envelope::new(vec![(0, 0.0), (700_000, 0.0), (700_000, 1.0),
                                              (720_000, 1.0), (720_000, 0.0)]);
        let mut chain = Chain::new(&[tone], 1, 48000);
        chain.slots[0].effect = Box::new(Tone);
        let mut bufs = new_buffers();
        let mut pos = 0u64;
        while !chain.resting() {
            bufs[0][..256].fill(0.0);
            let ch = chain.process(&mut bufs, &[(pos, 256)]);
            chain.rest(true, &bufs, ch, 256);
            pos += 256;
        }
        assert!(pos < 600_000);
        assert!(chain.rests(&[(600_000, 65536)]), "nothing there");
        assert!(!chain.rests(&[(680_000, 65536)]), "the passage inside");
    }

    #[test]
    fn a_delay_made_negative_while_off_is_as_late_as_on() {
        // Its time set by hand to -10 ms, its On 0: what it gets comes out
        // as late as a chain made with that time gives it
        let input: Vec<f32> = (0..4096).map(|i| if i == 2000 { 1.0 } else { 0.0 }).collect();
        let chain = |ms: f32| {
            let mut spec = EffectSpec::new("time-delay", &[ms]);
            spec.on = 0.0;
            Chain::new(&[spec], 1, 48000)
        };
        let mut changed = chain(0.0);
        changed.set_param(0, 0, -10.0);
        assert_eq!(changed.latency(), 480);
        let out = run(&mut changed, &input, 0);
        assert_eq!(out, run(&mut chain(-10.0), &input, 0));
        assert_eq!(out.iter().position(|&v| v != 0.0), Some(2480));
    }

    #[test]
    fn an_effect_switched_back_on_by_hand_does_not_give_out_what_it_held() {
        let mut c = Chain::new(&[EffectSpec::new("time-delay", &[10.0])], 1, 48000);
        run(&mut c, &[0.5; 1024], 0);
        c.set_param(0, EFFECT_ON, 0.0);
        run(&mut c, &[0.0; 4096], 1024);
        c.set_param(0, EFFECT_ON, 1.0);
        assert!(run(&mut c, &[0.0; 1024], 5120).iter().all(|&v| v == 0.0));
    }

    #[test]
    fn an_effect_with_a_latency_is_as_late_off_as_on() {
        // A 100-frame delay (a lookahead plugin's latency): off, what it
        // got still comes out 100 frames later
        let input: Vec<f32> = (0..2048).map(|i| (i % 50) as f32 / 50.0).collect();
        let mut on = Chain::new(&[EffectSpec::new("delay", &[100.0])], 1, 48000);
        let mut spec = EffectSpec::new("delay", &[100.0]);
        spec.on = 0.0;
        let mut off = Chain::new(&[spec], 1, 48000);
        assert_eq!(run(&mut off, &input, 0), run(&mut on, &input, 0));
    }

    #[test]
    fn a_chain_is_quiet_outside_its_window_if_it_keeps_no_state() {
        // A piece's: volume, pan, its fades (amplitudes), a send
        let piece = [EffectSpec::new("gain", &[0.0]), EffectSpec::new("pan", &[50.0]),
                     EffectSpec::new("amplitude", &[1.0]), EffectSpec::send(0, -6.0)];
        let mut chain = Chain::new(&piece, 1, 48000);
        assert!(!chain.quiet(&[(0, 64)]), "no window: heard everywhere");
        chain.window = Some((1000, 2000));
        assert!(chain.quiet(&[(0, 1000)]) && chain.quiet(&[(2000, 64)]));
        assert!(!chain.quiet(&[(990, 64)]) && !chain.quiet(&[(1500, 64)]));
        assert!(!chain.quiet(&[(0, 64), (1990, 64)]), "a loop's second segment inside");
        // A filter rings on after its input: never skipped
        let mut filtered = Chain::new(&[EffectSpec::new("highpass", &[100.0])], 1, 48000);
        filtered.window = Some((1000, 2000));
        assert!(!filtered.quiet(&[(5000, 64)]));
    }

    #[test]
    fn a_chain_rests_once_its_tail_has_died_away() {
        // A filter and a delay: a burst, then silence.  Not at rest until
        // the delayed burst and the filter's ringing are out, and
        // REST_FRAMES of silence more; sound again wakes it
        let specs = [EffectSpec::new("highpass", &[100.0]), EffectSpec::new("delay", &[3000.0])];
        let mut chain = Chain::new(&specs, 1, 48000);
        let mut bufs = new_buffers();
        let block = 256;
        let (mut heard, mut rested) = (0, None);
        for k in 0..200 {
            let pos = k * block;
            let burst = pos < 1024;
            for (i, v) in bufs[0][..block].iter_mut().enumerate() {
                *v = if burst { ((pos + i) as f32 * 0.1).sin() } else { 0.0 };
            }
            let ch = chain.process(&mut bufs, &[(pos as u64, block)]);
            if bufs[0][..block].iter().any(|v| v.abs() >= REST_LEVEL) {
                heard = pos + block;
            }
            chain.rest(!burst, &bufs, ch, block);
            if chain.resting() && rested.is_none() {
                rested = Some(pos + block);
            }
        }
        let rested = rested.expect("never at rest");
        assert!(heard > 3000, "the delayed burst never came out ({heard})");
        assert!(rested >= heard + 3000 + REST_FRAMES, "at rest at {rested}, heard until {heard}");
        bufs[0][..block].fill(0.5);
        let ch = chain.process(&mut bufs, &[(200 * block as u64, block)]);
        chain.rest(false, &bufs, ch, block);
        assert!(!chain.resting());
        // A builtin Delay (no latency reported) waits its longest time
        // more, a plugin (here missing: passing the sound) 10 s
        assert_eq!(rest_after(&[EffectSpec::new("time-delay", &[500.0])], 48000),
                   REST_FRAMES + 96000);
        let mut plugin = Chain::new(&[EffectSpec::new("lv2:urn:none", &[])], 1, 48000);
        let mut at = 0;
        while !plugin.resting() {
            bufs[0][..block].fill(0.0);
            let ch = plugin.process(&mut bufs, &[(at as u64, block)]);
            plugin.rest(true, &bufs, ch, block);
            at += block;
        }
        assert_eq!(at.div_ceil(block), (10 * 48000usize).div_ceil(block));
    }

    /// A plugin working by cycles of 512 frames, as an autotune does: its
    /// gain depends on where in one it is
    struct Cyclic(usize);

    impl Effect for Cyclic {
        fn channels_out(&self) -> usize { 1 }
        fn param_count(&self) -> usize { 0 }
        fn set_param(&mut self, _i: usize, _v: f32) {}
        fn process(&mut self, bufs: &mut Buffers, range: Range<usize>) {
            for v in &mut bufs[0][range] {
                *v *= 1.0 + (self.0 % 512) as f32 / 512.0;
                self.0 += 1;
            }
        }
    }

    #[test]
    fn a_plugin_goes_on_after_a_rest_as_if_it_had_run() {
        // Sound, silences of any length, sound again: the same as without
        // a rest
        for rate in [48000, 96000] {
            for pause in [500_000, 1_100_000, 1_100_123] {
                let sound = |pos: usize| !(1000..1000 + pause).contains(&pos);
                let mut outs = Vec::new();
                for rests in [false, true] {
                    let mut chain = Chain::new(&[EffectSpec::new("lv2:urn:none", &[])], 1, rate);
                    chain.slots[0].effect = Box::new(Cyclic(0));
                    let (mut bufs, mut out, mut rested) = (new_buffers(), Vec::new(), 0);
                    let mut pos = 0;
                    while pos < pause + 5000 {
                        // (blocks cut short, as at the end of a loop)
                        let n = if pos == 300 * 256 { 77 } else { 256 };
                        for (i, v) in bufs[0][..n].iter_mut().enumerate() {
                            *v = if sound(pos + i) { 0.5 } else { 0.0 };
                        }
                        let silent = crate::dsp::silent(&bufs[0][..n]);
                        let segs = [(pos as u64, n)];
                        if rests && silent && chain.rests(&segs) {
                            rested += n;
                        } else {
                            let ch = chain.process(&mut bufs, &segs);
                            if rests {
                                chain.rest(silent, &bufs, ch, n);
                            }
                        }
                        out.extend_from_slice(&bufs[0][..n]);
                        pos += n;
                    }
                    assert_eq!(rested > 0, rests && pause > 10 * rate as usize);
                    outs.push(out);
                }
                assert!(outs[0] == outs[1], "{rate} Hz, {pause} frames");
            }
        }
    }

    /// A plugin's tone: sound whatever it gets
    struct Tone;

    impl Effect for Tone {
        fn channels_out(&self) -> usize { 1 }
        fn param_count(&self) -> usize { 0 }
        fn set_param(&mut self, _i: usize, _v: f32) {}
        fn process(&mut self, bufs: &mut Buffers, range: Range<usize>) {
            bufs[0][range].fill(0.5);
        }
    }

    #[test]
    fn a_generator_brought_in_by_automation_wakes_its_chain() {
        // Its On 0 until 12 s, on a silent track: at rest after 10 s, it
        // is heard from 12 s on; so is one let through by an Amplitude, or
        // switched on by hand
        let (block, change) = (256usize, 12 * 48000u64);
        let step = Envelope::new(vec![(0, 0.0), (change, 0.0), (change, 1.0)]);
        let chain = |on: Option<Envelope>, amplitude: Option<Envelope>, by_hand: bool| {
            let mut tone = EffectSpec::new("lv2:urn:none", &[]);
            tone.on_envelope = on;
            tone.on = if by_hand { 0.0 } else { 1.0 };
            let mut level = EffectSpec::new("amplitude", &[1.0]);
            level.envelopes = vec![amplitude];
            let mut chain = Chain::new(&[tone, level], 1, 48000);
            chain.slots[0].effect = Box::new(Tone);
            chain
        };
        for (mut chain, by_hand) in [(chain(step.clone(), None, false), false),
                                     (chain(None, step, false), false),
                                     (chain(None, None, true), true)] {
            let mut bufs = new_buffers();
            let (mut rested, mut heard) = (false, None);
            for k in 0..13 * 48000 / block {
                let pos = (k * block) as u64;
                if by_hand && pos < change && pos + block as u64 >= change {
                    chain.set_param(0, EFFECT_ON, 1.0);
                }
                let segs = [(pos, block)];
                if chain.rests(&segs) {
                    rested = true;
                    continue;
                }
                bufs[0][..block].fill(0.0);
                let ch = chain.process(&mut bufs, &segs);
                chain.rest(true, &bufs, ch, block);
                if heard.is_none() {
                    heard = bufs[0][..block].iter().position(|&v| v > 0.4).map(|i| pos + i as u64);
                }
            }
            assert!(rested, "never at rest");
            let heard = heard.expect("never heard");
            if by_hand {
                assert!(heard.abs_diff(change) <= block as u64);
            } else {
                assert_eq!(heard, change);
            }
        }
    }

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
