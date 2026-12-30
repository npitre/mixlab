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
pub mod envelope_send;
pub mod ladspa;
pub mod lv2;
mod oscillator;

use std::ops::Range;
use std::sync::atomic::Ordering;
use std::sync::Arc;

use crate::bail;
use crate::envelope::Envelope;
use crate::error::Result;
use crate::routing::{put, take, Line, Reading};

pub use builtin::{delay_max, rate_scale, Clip, Cut, Delay, Gain, LimiterSettings, Pan,
                  TruePeakLimiter, DELAY_MAX};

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
    /// A setting changed while it may be heard: as set_param, without a jump
    /// where it can
    fn set_by_hand(&mut self, i: usize, v: f32) {
        self.set_param(i, v);
    }
    /// The project frame of the first one it is about to process
    fn at(&mut self, _frame: u64) {}
    /// Whether it makes sound of silence (its chain then never rests: see
    /// Chain::rest)
    fn sounds(&self) -> bool {
        false
    }
    /// Whether more silence would change nothing in it: it, or its chain,
    /// may rest (a plugin does not tell: see REST_PLUGIN_SECONDS)
    fn settled(&self) -> bool {
        true
    }
    /// What its sidechain input gets over the next block (`side`: 0 left, 1
    /// right), None: silence, until told otherwise.  Nothing to an effect
    /// without one.
    fn set_sidechain(&mut self, _side: usize, _sound: Option<&[f32]>) {}
    /// An envelope send's movement this block, per frame (see
    /// envelope_send::EnvelopeSend); then the level it hears (a peak),
    /// whether it is away from 0, back to it (a start), and where it is
    /// (to go on from in a chain made anew)
    fn movement(&self) -> Option<&[f32]> {
        None
    }
    fn level(&self) -> f32 {
        0.0
    }
    fn moving(&self) -> bool {
        false
    }
    fn restart(&mut self) {}
    fn state(&self) -> Option<(f64, u64)> {
        None
    }
    fn resume(&mut self, _state: (f64, u64)) {}
}

/// A parameter an envelope send moves
/// (docs/technical/ENVELOPE_SEND_DESIGN.md)
#[derive(Clone, Debug, PartialEq)]
pub struct MoveSpec {
    /// The effect moved, by its EffectSpec::id (none there: nothing is
    /// moved), and which parameter
    pub effect: u64,
    pub param: usize,
    /// What the movement is multiplied by (a link's formula)
    pub factor: f32,
    /// Moved by ratio: the movement in octaves
    pub log: bool,
    /// Where it stays; a value set outside is not moved
    pub min: f32,
    pub max: f32,
    /// Those of one number (but 0) moving one parameter do not add up: the
    /// largest movement counts (the pieces of one track, which are one
    /// sound).  Not those following the wave.
    pub together: u64,
}

impl MoveSpec {
    /// What a "send" to the sidechain input of an effect (its id) has
    pub fn sidechain(effect: u64) -> [MoveSpec; 2] {
        [0, 1].map(|c| MoveSpec { effect, param: SIDECHAIN + c, factor: 1.0, log: false,
                                  min: f32::MIN, max: f32::MAX, together: 0 })
    }
}

/// What an effect's sidechain input is given, for the plugin hosts
pub(crate) struct Sidechain {
    bufs: Buffers,
}

impl Sidechain {
    pub(crate) fn new() -> Self {
        Sidechain { bufs: new_buffers() }
    }

    /// See Effect::set_sidechain
    pub(crate) fn set(&mut self, side: usize, sound: Option<&[f32]>) {
        match sound {
            Some(s) => self.bufs[side][..s.len()].copy_from_slice(s),
            None => self.bufs[side].fill(0.0),
        }
    }

    /// What channel k of `count` gets of it, for these frames of the block:
    /// its side, or both together when there is one channel only
    pub(crate) fn give(&self, k: usize, count: usize, r: Range<usize>, out: &mut [f32]) {
        if count > 1 {
            out.copy_from_slice(&self.bufs[k.min(1)][r]);
            return;
        }
        let [left, right] = &self.bufs;
        for ((o, a), b) in out.iter_mut().zip(&left[r.clone()]).zip(&right[r]) {
            *o = 0.5 * (a + b);
        }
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
    /// Which one it is, for an envelope send to name it (0: none does); it
    /// stays its own as the chain around it changes
    pub id: u64,
    /// An "envelope-send": what it moves.  A "send": the sidechain input it
    /// goes to, if it does (see MoveSpec::sidechain)
    pub moves: Vec<MoveSpec>,
    /// Whether an envelope send moves its first parameter: a pan is then
    /// not one that keeps a mono track mono (see pan_stays_mono).  The
    /// engine's to say (routing::mark_moved).
    pub moved: bool,
    /// What an "envelope-send" does now, where it moves something of its own
    /// chain (elsewhere: routing::Follower's)
    pub reading: Arc<Reading>,
}

/// The parameter index standing for an effect's on/off (EffectSpec::on)
/// in set_param, set_envelope and param_value
pub const EFFECT_ON: usize = usize::MAX;

/// In place of a parameter in a MoveSpec: the left side of the effect's
/// sidechain input, SIDECHAIN + 1 the right one.  A "send" gives them
/// sound, as an envelope send gives a parameter its movement.
pub const SIDECHAIN: usize = usize::MAX - 2;

/// The side of a sidechain input a MoveSpec's `param` stands for, if it does
pub(crate) fn sidechain_side(param: usize) -> Option<usize> {
    param.checked_sub(SIDECHAIN).filter(|&c| c < 2)
}

/// Effects for an export: they are not to say what they do
pub(crate) fn unread(specs: &[EffectSpec]) -> Vec<EffectSpec> {
    specs.iter().map(|s| EffectSpec { reading: Default::default(), ..s.clone() }).collect()
}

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
                     envelopes: Vec::new(), bus: None, on: 1.0, on_envelope: None, id: 0,
                     moves: Vec::new(), moved: false, reading: Default::default() }
    }

    /// A send sending to a bus at a level (dB)
    pub fn send(bus: usize, level_db: f32) -> Self {
        EffectSpec { bus: Some(bus), ..EffectSpec::new("send", &[level_db]) }
    }

    /// A send to the sidechain input of an effect (its id), at a level (dB)
    pub fn sidechain_send(effect: u64, level_db: f32) -> Self {
        EffectSpec { moves: MoveSpec::sidechain(effect).into(),
                     ..EffectSpec::new("send", &[level_db]) }
    }
}

/// Instantiate an effect for a given number of input channels
pub fn create(kind: &str, channels: usize, rate: u32) -> Result<Box<dyn Effect>> {
    Ok(match kind {
        "gain" => Box::new(Gain::new(channels)),
        "amplitude" => Box::new(Gain::amplitude(channels)),
        "pan" => Box::new(Pan::new(channels)),
        "mono" => Box::new(builtin::Mono::new(channels)),
        "lowpass" | "highpass" => Box::new(Cut::new(kind == "highpass", channels, rate)),
        "clip" => Box::new(Clip::new(channels)),
        "limiter" => Box::new(LimiterSettings::new(channels)),
        "truepeak-limiter" => Box::new(TruePeakLimiter::new(channels, rate)),
        "delay" => Box::new(Delay::new(channels)),
        "oscillator" => Box::new(oscillator::Oscillator::new(channels, rate)),
        "listen" => Box::new(builtin::Listen::new(channels)),
        "time-delay" => Box::new(builtin::TimeDelay::new(channels, rate)),
        "send" => Box::new(builtin::SendFx::new(channels)),
        "envelope-send" => Box::new(envelope_send::EnvelopeSend::new(channels, rate)),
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
        | "truepeak-limiter" | "send" | "envelope-send" | "time-delay" => ch,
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

/// A pan that keeps a mono track mono: centered, neither automated nor
/// moved (see Pan)
fn pan_stays_mono(spec: &EffectSpec, ch: usize) -> bool {
    spec.kind == "pan" && ch == 1 && !spec.moved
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
    /// EffectSpec::id
    id: u64,
    /// Each parameter's value at the end of the last block, of an effect
    /// that takes per-sample values (see ramped): one changed by hand goes
    /// there over a block, as a Gain does
    last: Vec<f32>,
    /// Whether each side of its sidechain input was given sound last
    sidechain: [bool; 2],
    /// Runs left in which another latency is taken to come from a setting
    /// changed otherwise than by a movement (see Chain::check_moved)
    settling: u8,
    /// Its own rest (see Chain::slot_rests): whether it may, whether it
    /// holds nothing (STATELESS: silence at once, whatever its values),
    /// frames of silence for silence before it rests (beyond its latency),
    /// how many in a row so far, whether it is at rest, and the frames it
    /// was not given since
    may_rest: bool,
    stateless: bool,
    rest_after: usize,
    quiet_run: usize,
    resting: bool,
    skipped: usize,
    /// An envelope send: frames until it starts again (see
    /// Chain::restart_after_tail), 0: it has
    restart_in: usize,
}

/// Slot::settling once a setting changed: a plugin may give its new latency
/// a few runs later
const SETTLING: u8 = 8;

/// A parameter of a chain moved by envelope sends elsewhere (MoveSpec):
/// how much, per frame of the block about to be processed, filled by what
/// moves it (see routing::fill_moves).  Or one side of an effect's sidechain
/// input (`param`: SIDECHAIN), the sound it gets.  Made with the routing.
pub struct Moved {
    pub(crate) fx: usize,
    pub(crate) param: usize,
    log: bool,
    min: f32,
    max: f32,
    pub(crate) buf: Vec<f32>,
    /// Not moved any more: moving it changed its effect's latency
    pub(crate) stopped: bool,
}

impl Moved {
    pub(crate) fn new(fx: usize, m: &MoveSpec) -> Self {
        Moved { fx, param: m.param, log: m.log, min: m.min, max: m.max,
                buf: vec![0.0; MAX_FRAMES], stopped: false }
    }

    /// The side of a sidechain input it is, if not a parameter
    fn side(&self) -> Option<usize> {
        sidechain_side(self.param)
    }

    /// The parameter moved by so much, given its value without
    fn value(&self, base: f32, by: f32) -> f32 {
        if by == 0.0 || !(base >= self.min && base <= self.max) {
            return base;
        }
        let v = if self.log { base * by.exp2() } else { base + by };
        if v.is_finite() { v.clamp(self.min, self.max) } else { base }
    }
}

/// A parameter moved by an envelope send before it in the same chain.  The
/// chain sees to it, at each block, between the two effects: nothing else
/// has to be done first, and nothing is read further ahead.
struct Within {
    from: usize,
    to: Moved,
    factor: f32,
    /// The movements, late by the latency of the effects between
    line: Line,
    delay: usize,
    /// Frames until the last movement given is out of the line
    left: usize,
    /// After a start with a tail (see Chain::restart_after_tail): how many
    /// frames are still moved as they were, and how many more not at all
    tail: usize,
    unmoved: usize,
}

/// What each envelope send of these effects moves after it in the chain
fn within(specs: &[EffectSpec], slots: &[Slot], rate: u32) -> Vec<Within> {
    let mut out = Vec::new();
    for (from, spec) in specs.iter().enumerate() {
        for m in &spec.moves {
            let Some(fx) = moved_within(specs, from, m) else { continue };
            if m.param < slots[fx].params.len() {
                let size = delay_max(rate) + MAX_FRAMES + 2
                    + (envelope_send::AHEAD_MAX_MS * rate as f32 / 1000.0).ceil() as usize;
                out.push(Within { from, to: Moved::new(fx, m), factor: m.factor,
                                  line: Line::new(size), delay: 0, left: 0,
                                  tail: 0, unmoved: 0 });
            }
        }
    }
    out
}

/// The effect that envelope send `from` of a chain moves by `m`, if it is
/// after it in that chain
pub(crate) fn moved_within(specs: &[EffectSpec], from: usize, m: &MoveSpec) -> Option<usize> {
    if specs[from].kind != "envelope-send" || m.effect == 0 {
        return None;
    }
    specs.iter().position(|s| s.id == m.effect).filter(|&to| to > from)
}

impl Slot {
    /// Not at rest any more: what it gives is to be looked at again
    fn wake(&mut self) {
        self.quiet_run = 0;
        self.resting = false;
    }

    /// Note its automated values at a frame, as it comes to rest
    fn note_values(&mut self, frame: u64) {
        for i in 0..self.at_rest.len() {
            let env = self.envelopes.get(i).unwrap_or(&self.on_env);
            self.at_rest[i] = env.as_ref().map_or(0.0, |e| e.value(frame));
        }
    }

    /// Whether an automated parameter changes within n frames
    fn automated(&self, frame: u64, n: usize) -> bool {
        self.envelopes.iter().flatten().any(|e| {
            e.next_point(frame).is_some_and(|p| p <= frame + n as u64)
                || e.value(frame) != e.value(frame + n as u64)
        })
    }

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
            put(line, self.pos as u64, &input[c][..n]);
            take(line, (self.pos + len - delay) as u64, &mut input[c][..n], |o, v| *o = v);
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
    rate: u32,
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
    /// Its parameters moved from elsewhere (installed with the routing:
    /// see set_moved)
    moved: Vec<Moved>,
    /// Those moved from within
    within: Vec<Within>,
    /// Its envelope sends that do so, and where to say what they do
    readings: Vec<(usize, Arc<Reading>)>,
    /// What it last gave is silence, exactly (see gave_silence)
    silent: bool,
    /// An effect whose latency changed as it was moved (see run), to say
    pub(crate) stopped: Option<usize>,
}

/// Below this, what a chain gives counts as silence (-140 dB) for resting
const REST_LEVEL: f32 = 1e-7;

/// Whether n frames of a buffer's channels count as silence
fn near_silent(bufs: &Buffers, ch: usize, n: usize) -> bool {
    bufs[..ch.clamp(1, 2)].iter().all(|b| crate::dsp::below(&b[..n], REST_LEVEL))
}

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
            let may_rest = !effect.sounds() && effect.movement().is_none();
            let stateless = STATELESS.contains(&spec.kind.as_str());
            let dry_line = (effect.reports_latency() || effect.latency() > 0
                            || spec.kind == "time-delay")
                .then(|| DryLine::new(delay_max(rate)));
            slots.push(Slot { effect, enabled: spec.enabled, params, envelopes, ch_in: ch, plugin,
                              ch_out, ramp, on: spec.on,
                              on_env: spec.on_envelope.clone().map(Box::new),
                              on_buf: vec![0.0; MAX_FRAMES], dry: new_buffers(), dry_line,
                              at_rest: vec![0.0; n + 1], id: spec.id,
                              last: vec![f32::NAN; n], sidechain: [false; 2],
                              settling: SETTLING, may_rest, stateless,
                              rest_after: if stateless { 0 }
                                          else { rest_after(std::slice::from_ref(spec), rate) },
                              quiet_run: 0, resting: false, skipped: 0,
                              restart_in: 0 });
            ch = ch_out;
        }
        let stateless = specs.iter().all(|s| STATELESS.contains(&s.kind.as_str()));
        let within = within(specs, &slots, rate);
        let readings = specs.iter().enumerate()
            .filter(|&(k, _)| within.iter().any(|w| w.from == k))
            .map(|(k, s)| (k, s.reading.clone())).collect();
        let mut chain = Chain { slots, channels_in: channels, missing, nonfinite: 0,
                                nonfinite_at: 0,
                                probe: None, probed: new_buffers(), probed_ch: 0,
                                trail: std::collections::VecDeque::with_capacity(TRAIL),
                                given: GIVEN, cap: delay_max(rate), rate, stateless, window: None,
                                quiet_run: 0, resting: false,
                                rest_after: rest_after(specs, rate), skipped: 0,
                                cycle: None, moved: Vec::new(), within, readings,
                                silent: false, stopped: None };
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
    /// (`moved`: a parameter of it is moved from elsewhere in them, or a
    /// sidechain input gets sound.)
    pub fn rests(&mut self, segs: &[(u64, usize)], moved: bool) -> bool {
        if self.resting && self.slots.iter().any(|s| s.plugin || s.sidechain != [false; 2]) {
            let changed = moved || segs.iter().filter(|s| s.1 > 0)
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
            self.unmoved(|c| c.run(&mut bufs, &[(from.saturating_sub(left as u64), n)]));
            left -= n;
        }
        self.cycle = Some((cycle, bufs));
    }

    /// Run f with nothing moved: over frames other than those the movements
    /// were filled for
    fn unmoved<R>(&mut self, f: impl FnOnce(&mut Self) -> R) -> R {
        let moved = std::mem::take(&mut self.moved);
        let r = f(self);
        self.moved = moved;
        r
    }

    /// Its parameters moved from elsewhere: exchanged with `moved`, which
    /// gets the old ones (to free elsewhere).  One no longer moved goes back
    /// to its value; one that was stopped stays so.
    pub(crate) fn set_moved(&mut self, moved: &mut Vec<Moved>) {
        std::mem::swap(&mut self.moved, moved);
        for new in &self.moved {
            if !moved.iter().any(|m| m.fx == new.fx && m.param == new.param) {
                if let Some(v) = self.slots.get_mut(new.fx).and_then(|s| s.last.get_mut(new.param)) {
                    *v = f32::NAN;
                }
            }
        }
        for old in moved.iter() {
            let new = self.moved.iter_mut().find(|m| m.fx == old.fx && m.param == old.param);
            if let Some(new) = new {
                new.stopped |= old.stopped;
                new.buf.copy_from_slice(&old.buf);
            } else if let Some(s) = self.slots.get_mut(old.fx) {
                if s.envelopes.get(old.param).is_some_and(|e| e.is_none()) {
                    s.effect.set_param(old.param, s.params[old.param]);
                }
            }
        }
    }

    /// Its parameters moved, to fill before its next frames
    pub(crate) fn moved_mut(&mut self) -> &mut [Moved] {
        &mut self.moved
    }

    /// Whether any is, in its next n frames
    pub(crate) fn is_moved(&self, n: usize) -> bool {
        self.moved.iter().any(|m| !crate::dsp::silent(&m.buf[..n]))
    }

    /// The movements held at their first value, for the frames before those
    /// filled (a chain made ready while playing); a sidechain input gets
    /// silence
    pub(crate) fn hold_moved(&mut self) {
        for m in &mut self.moved {
            let v = if m.side().is_some() { 0.0 } else { m.buf[0] };
            m.buf.fill(v);
        }
    }

    /// What envelope send fx moves by, per frame of the last block, and the
    /// level it hears; None bypassed
    pub(crate) fn movement(&self, fx: usize) -> Option<(&[f32], f32)> {
        let slot = self.slots.get(fx).filter(|s| s.enabled)?;
        Some((slot.effect.movement()?, slot.effect.level()))
    }

    /// Its envelope sends back to moving nothing (a start)
    pub(crate) fn restart(&mut self) {
        for s in &mut self.slots {
            s.effect.restart();
            s.restart_in = 0;
        }
        for w in &mut self.within {
            w.line.clear();
            (w.left, w.tail, w.unmoved) = (0, 0, 0);
        }
    }

    /// The same, but what the chain still holds is to be heard (the master
    /// mix's, at a seek): it is moved as it was, each envelope send starting
    /// again once that has gone by it
    pub(crate) fn restart_after_tail(&mut self) {
        if self.resting {
            self.restart();
            return;
        }
        let mut before = 0;
        for s in &mut self.slots {
            if before == 0 || !s.enabled || s.resting {
                s.effect.restart();
                s.restart_in = 0;
            } else {
                s.restart_in = before;
            }
            if s.enabled {
                before += s.effect.latency();
            }
        }
        for i in 0..self.within.len() {
            let tail = self.latency_before(self.within[i].to.fx);
            let between = tail - self.latency_before(self.within[i].from);
            let w = &mut self.within[i];
            // (what a negative Ahead would still bring from before)
            (w.tail, w.unmoved) = (tail, w.delay.saturating_sub(between));
        }
    }

    /// Its envelope sends go on from where they are in `old`, the chain it
    /// replaces while playing
    pub(crate) fn resume(&mut self, old: &Chain) {
        for s in self.slots.iter_mut().filter(|s| s.id != 0) {
            let was = old.slots.iter().find(|o| o.id == s.id).and_then(|o| o.effect.state());
            if let Some(was) = was {
                s.effect.resume(was);
            }
            s.restart_in = old.slots.iter().find(|o| o.id == s.id).map_or(0, |o| o.restart_in);
        }
        let key = |c: &Chain, w: &Within| (c.slots[w.from].id, c.slots[w.to.fx].id, w.to.param);
        for i in 0..self.within.len() {
            let me = key(self, &self.within[i]);
            if let Some(was) = old.within.iter().find(|w| key(old, w) == me) {
                let w = &mut self.within[i];
                w.line.resume(&was.line, was.delay + MAX_FRAMES);
                (w.delay, w.left, w.to.stopped) = (was.delay, was.left, was.to.stopped);
                (w.tail, w.unmoved) = (was.tail, was.unmoved);
            }
        }
    }

    /// Not at rest any more: what it gives is to be looked at again
    fn wake(&mut self) {
        self.quiet_run = 0;
        self.resting = false;
    }

    /// Whether the frames it last gave are all silence (0, exactly): there
    /// is nothing to add to a mix, or to measure
    pub fn gave_silence(&self) -> bool {
        self.silent
    }

    /// Whether one of its effects makes sound of silence (switched off or
    /// not: it may be on again)
    pub fn sounds(&self) -> bool {
        self.slots.iter().any(|s| s.effect.sounds())
    }

    /// After processing n frames (its output in bufs, ch channels): whether
    /// its input was silent (the cache's zero page: a piece's track
    /// between passages, a file's silence).  Once silence in has given
    /// silence out (its sends and its probe too, its envelope sends back at 0) for its latency and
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
        let sends = self.slots.iter().filter(|s| s.enabled && !s.resting)
            .all(|s| s.effect.sending().map_or(true, |b| near_silent(b, s.ch_in, n)));
        let probed = self.probed().map_or(true, |(b, ch)| near_silent(b, ch, n));
        let moving = self.slots.iter().any(|s| s.enabled && (s.effect.moving() || s.effect.sounds()))
            || self.within.iter().any(|w| w.left > 0);
        // (what a movement or a sidechain does to a plugin goes on after it)
        let moved = self.is_moved(n)
            && self.slots.iter().any(|s| s.plugin || s.sidechain != [false; 2]);
        let settled = self.slots.iter().all(|s| !s.enabled || s.effect.settled());
        if near_silent(bufs, ch, n) && sends && probed && !moving && !moved {
            self.quiet_run += n;
            self.resting = settled && self.quiet_run >= self.latency_bound() + self.rest_after;
            if self.resting {
                let (frame, _) = self.source(self.given - 1);
                for s in &mut self.slots {
                    s.note_values(frame);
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
    /// and its channels; None if it is not a send, or bypassed, or it gave
    /// silence, at rest
    pub fn send(&self, fx: usize) -> Option<(&Buffers, usize)> {
        let slot = self.slots.get(fx).filter(|s| s.enabled && !s.resting)?;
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
            s.wake();
            if i == EFFECT_ON {
                s.on = v;
            } else if i < s.params.len() {
                s.params[i] = v;
                s.settling = SETTLING;
                if s.envelopes.get(i).map_or(true, |e| e.is_none()) {
                    s.effect.set_by_hand(i, v);
                }
            }
        }
    }

    /// Install an envelope (or none); returns the previous one
    pub fn set_envelope(&mut self, fx: usize, i: usize, env: Option<Box<Envelope>>)
                        -> Option<Box<Envelope>> {
        self.wake();
        let s = self.slots.get_mut(fx)?;
        s.wake();
        if i == EFFECT_ON {
            return std::mem::replace(&mut s.on_env, env);
        }
        if i >= s.envelopes.len() {
            return env;
        }
        let old = std::mem::replace(&mut s.envelopes[i], env);
        s.settling = SETTLING;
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
        s.wake();
        s.settling = SETTLING;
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
        // Whether what goes from an effect to the next is silence, exactly
        // (all its frames 0): those at rest pass it on without a look at it.
        // (Sound is told by its first sample or so)
        let all_zeros = |bufs: &Buffers, ch: usize| {
            bufs[..ch.clamp(1, 2)].iter().all(|b| crate::dsp::silent(&b[..n]))
        };
        let mut silent = all_zeros(bufs, self.channels_in);
        for k in 0..self.slots.len() {
            if self.probe == Some(k) {
                let ch = self.slots[k].ch_in.clamp(1, 2);
                for c in 0..ch {
                    self.probed[c][..n].copy_from_slice(&bufs[c][..n]);
                }
                self.probed_ch = ch;
            }
            self.move_within(k, n);
            if !self.slots[k].enabled {
                continue;
            }
            let latency = self.slots[k].effect.latency();
            if silent && self.slot_rests(k, first - delay, n) {
                if std::mem::take(&mut self.slots[k].restart_in) > 0 {
                    self.slots[k].effect.restart();
                }
                if self.slots[k].ch_out > self.slots[k].ch_in {
                    bufs[1][..n].fill(0.0);
                }
                delay += latency as u64;
                continue;
            }
            if self.slots[k].resting {
                self.slots[k].wake();
            }
            if self.slots[k].skipped > 0 {
                self.slot_catches_up(k, first - delay);
            }
            // (after what it catches up with, which is silence there too)
            self.give_sidechain(k, n);
            let quiet_in = self.slots[k].may_rest
                && (silent || near_silent(bufs, self.slots[k].ch_in, n))
                && (self.slots[k].stateless || !self.slot_moved(k, n));
            // What this effect gets comes from as many frames before as
            // the effects before it delay (lookahead plugins): its
            // automation is read there, run by run
            let mut at = 0;
            while at < n {
                let (frame, run) = self.source(first + at as u64 - delay);
                let mut len = run.min(n - at);
                if self.slots[k].restart_in > 0 {
                    len = len.min(self.slots[k].restart_in);
                }
                run_switched(&mut self.slots[k], bufs, at..at + len, frame, moves(&self.moved, &self.within, k));
                at += len;
                let slot = &mut self.slots[k];
                if slot.restart_in > 0 {
                    slot.restart_in -= len;
                    if slot.restart_in == 0 {
                        slot.effect.restart();
                    }
                }
            }
            if self.moves_of(k).any(|m| !m.stopped) {
                let (frame, _) = self.source(first - delay);
                if self.slots[k].automated(frame, n) {
                    self.slots[k].settling = SETTLING;
                }
                self.check_moved(k, latency, n);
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
            let slot = &mut self.slots[k];
            silent = all_zeros(bufs, slot.ch_out);
            if quiet_in && (silent || near_silent(bufs, slot.ch_out, n)) {
                slot.quiet_run += n;
            } else {
                slot.quiet_run = 0;
            }
        }
        self.silent = silent;
        for (fx, r) in &self.readings {
            let (now, level) = self.movement(*fx).map_or((0.0, 0.0), |(m, l)| (m[n.max(1) - 1], l));
            r.level.fetch_max(level.to_bits(), Ordering::Relaxed);
            r.movement.store(now.to_bits(), Ordering::Relaxed);
        }
        self.channels_out()
    }

    /// Whether effect k is moved in the next n frames, or its sidechain gets
    /// sound
    fn slot_moved(&self, k: usize, n: usize) -> bool {
        self.moved.iter().chain(self.within.iter().map(|w| &w.to))
            .any(|m| m.fx == k && !crate::dsp::silent(&m.buf[..n]))
    }

    /// Whether effect k is at rest for the next n frames, silent, the first
    /// being input `at` (see source): it then gives silence without running,
    /// as a whole chain does (see rest), whatever silences what it gets,
    /// such as an Amplitude at 0 before it; the effects after it get silence
    /// too.  It wakes with its input, or as a value of its own changes.
    /// Such a change, or a sound on its sidechain, counts as sound: what it
    /// left (a compressor's release) goes on before it rests again.
    /// (One gets silence, exactly, soon after the effect before it is at
    /// rest, if that one's tail lingers.)
    fn slot_rests(&mut self, k: usize, at: u64, n: usize) -> bool {
        let slot = &self.slots[k];
        if !slot.resting && (!slot.may_rest || slot.quiet_run == 0 || !slot.effect.settled()
                             || slot.quiet_run < slot.effect.latency() + slot.rest_after) {
            return false;
        }
        if !slot.stateless {
            if self.slot_moved(k, n) {
                self.slots[k].quiet_run = 0;
                return false;
            }
            if !slot.resting {
                let (frame, _) = self.source(at);
                self.slots[k].note_values(frame);
            }
            let mut done = 0;
            while done < n {
                let (frame, run) = self.source(at + done as u64);
                let len = run.min(n - done);
                if self.slots[k].moves(frame, len) {
                    self.slots[k].quiet_run = 0;
                    return false;
                }
                done += len;
            }
        }
        self.slots[k].resting = true;
        self.slots[k].skipped += n;
        true
    }

    /// Effect k, before its next frames: given the end of the silence it
    /// rested through (see catch_up)
    fn slot_catches_up(&mut self, k: usize, at: u64) {
        if !self.slots[k].plugin {
            self.slots[k].skipped = 0;
            return;
        }
        // (None while the whole chain catches up: at its next frames, then)
        let Some((cycle, mut bufs)) = self.cycle.take() else { return };
        let skipped = std::mem::take(&mut self.slots[k].skipped);
        let mut left = skipped % cycle;
        while left > 0 {
            let n = left.min(MAX_FRAMES);
            for b in bufs.iter_mut() {
                b[..n].fill(0.0);
            }
            // (silence on its sidechain too, whatever it last got there)
            for side in 0..2 {
                if self.slots[k].sidechain[side] {
                    self.slots[k].effect.set_sidechain(side, Some(&bufs[0][..n]));
                }
            }
            let (frame, _) = self.source(at - left as u64);
            run_switched(&mut self.slots[k], &mut bufs, 0..n, frame, moves(&[], &[], k));
            left -= n;
        }
        self.cycle = Some((cycle, bufs));
    }

    /// What moves effect k's parameters, from elsewhere or from within
    fn moves_of(&self, k: usize) -> impl Iterator<Item = &Moved> {
        self.moved.iter().filter(|m| m.side().is_none())
            .chain(self.within.iter().map(|w| &w.to)).filter(move |m| m.fx == k)
    }

    /// Effect k's movements by the envelope sends before it in the chain,
    /// for the next n frames: those of the frames it is to get, late by the
    /// latency between.  A negative Ahead adds to it; above 0, it does
    /// nothing: the sound is heard as it is given.
    fn move_within(&mut self, k: usize, n: usize) {
        for i in 0..self.within.len() {
            let from = self.within[i].from;
            if self.within[i].to.fx != k {
                continue;
            }
            let between = self.latency_before(k) - self.latency_before(from);
            let later = (-self.slots[from].params[envelope_send::AHEAD]
                         .clamp(-envelope_send::AHEAD_MAX_MS, 0.0)
                         * self.rate as f32 / 1000.0).round() as usize;
            let w = &mut self.within[i];
            let slot = &self.slots[from];
            let by = if slot.enabled { slot.effect.movement().map(|m| &m[..n]) } else { None };
            w.delay = between + later;
            w.line.push(by, n);
            w.left = if by.is_some_and(|m| !crate::dsp::silent(m)) { w.delay + n }
                     else { w.left.min(w.delay + n).saturating_sub(n) };
            w.to.buf[..n].fill(0.0);
            w.line.add_delayed(w.delay, w.factor, &mut w.to.buf[..n]);
            if w.unmoved > 0 {
                let tail = w.tail.min(n);
                let none = w.unmoved.min(n - tail);
                w.to.buf[tail..tail + none].fill(0.0);
                (w.tail, w.unmoved) = (w.tail - tail, w.unmoved - none);
            }
        }
    }

    /// Effect k's sidechain input for the next n frames: what is sent there,
    /// silence once nothing is
    fn give_sidechain(&mut self, k: usize, n: usize) {
        let slot = &mut self.slots[k];
        for side in 0..2 {
            let sent = self.moved.iter().find(|m| m.fx == k && m.side() == Some(side));
            if sent.is_some() || slot.sidechain[side] {
                slot.effect.set_sidechain(side, sent.map(|m| &m.buf[..n]));
            }
            slot.sidechain[side] = sent.is_some();
        }
    }

    /// Effect k was run moved, its latency `before`: another now, the
    /// movement made it so.  The mix makes up for a latency by reading
    /// ahead, so that the sound would jump each time: it is not moved any
    /// more, its settings back to what they are without.  Not so if another
    /// setting was just changed by hand, or is changing by automation.
    fn check_moved(&mut self, k: usize, before: usize, n: usize) {
        let slot = &mut self.slots[k];
        let settling = slot.settling > 0;
        slot.settling = slot.settling.saturating_sub(1);
        if settling || self.slots[k].effect.latency() == before
            || !self.moves_of(k).any(|m| !crate::dsp::silent(&m.buf[..n])) {
            return;
        }
        let within = self.within.iter_mut().map(|w| &mut w.to);
        for m in self.moved.iter_mut().chain(within).filter(|m| m.fx == k && m.side().is_none()) {
            m.stopped = true;
        }
        self.stopped = Some(k);
    }
}

/// What moves a chain's effect k (None: nothing moves in the chain, as
/// mostly)
#[derive(Clone, Copy)]
struct Moves<'a> {
    moved: &'a [Moved],
    within: &'a [Within],
    k: usize,
}

fn moves<'a>(moved: &'a [Moved], within: &'a [Within], k: usize) -> Moves<'a> {
    let any = moved.iter().any(|m| m.fx == k && m.side().is_none());
    let inside = within.iter().any(|w| w.to.fx == k);
    Moves { moved: if any { moved } else { &[] }, within: if inside { within } else { &[] }, k }
}

impl Moves<'_> {
    fn none(&self) -> bool {
        self.moved.is_empty() && self.within.is_empty()
    }

    fn all(&self, param: usize) -> impl Iterator<Item = &Moved> {
        let k = self.k;
        self.moved.iter().chain(self.within.iter().map(|w| &w.to))
            .filter(move |m| m.fx == k && m.param == param)
    }

    fn any(&self, param: usize) -> bool {
        self.all(param).next().is_some()
    }

    /// A parameter at frame i of the block, given its value without
    fn value(&self, param: usize, base: f32, i: usize) -> f32 {
        let by = self.all(param).filter(|m| !m.stopped).map(|m| m.buf[i]).sum();
        self.all(param).next().map_or(base, |m| m.value(base, by))
    }
}

/// run_slot, as the effect is on: on, it runs; off, what it got goes
/// through; in between, its output crossfades to what it got.  Off, it
/// runs all the same, unheard: not run, it would hold what it got before
/// (a delay's line, a reverb's tail) and give it out once back on, long
/// after.  (The bypass is what spares its processing.)  What it got is as
/// late as it delays the sound (its dry line), so that the timing does not
/// change.
fn run_switched(slot: &mut Slot, bufs: &mut Buffers, range: Range<usize>, frame: u64,
                moves: Moves) {
    if slot.on_env.is_none() && slot.on >= 1.0 && slot.dry_line.is_none() {
        run_slot(slot, bufs, range, frame, moves);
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
    run_slot(slot, bufs, range.clone(), frame, moves);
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

fn run_slot(slot: &mut Slot, bufs: &mut Buffers, range: Range<usize>, frame: u64, moves: Moves) {
    slot.effect.at(frame);
    if moves.none() && slot.envelopes.iter().all(|e| e.is_none()) {
        slot.effect.process(bufs, range);
        if !slot.ramp.is_empty() {
            // (see ramped)
            slot.last.copy_from_slice(&slot.params);
        }
        return;
    }
    // Per-sample values, if the effect takes them
    if slot.effect.takes_ramped() && slot.ramp.len() <= 16 {
        ramped(slot, bufs, range.clone(), frame, moves);
        return;
    }
    control_rate(slot, bufs, range, frame, moves);
}

/// The effect given per-sample values
fn ramped(slot: &mut Slot, bufs: &mut Buffers, range: Range<usize>, frame: u64, moves: Moves) {
    let n = range.len();
    for (i, r) in slot.ramp.iter_mut().enumerate() {
        match &slot.envelopes[i] {
            Some(e) => e.fill(frame, &mut r[..n]),
            None => r[..n].fill(slot.params[i]),
        }
        // (changed by hand: there over the block, not at once)
        let now = slot.params[i];
        let was = std::mem::replace(&mut slot.last[i], now);
        if slot.envelopes[i].is_none() && was != now && was.is_finite() {
            for (k, v) in r[..n].iter_mut().enumerate() {
                *v = was + (now - was) * (k + 1) as f32 / n as f32;
            }
        }
        if moves.any(i) {
            for (k, v) in r[..n].iter_mut().enumerate() {
                *v = moves.value(i, *v, range.start + k);
            }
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
    control_rate(slot, bufs, range, frame, moves);
}

/// The effect's parameters set at the control rate and at envelope
/// points, the block processed in sub-blocks between
fn control_rate(slot: &mut Slot, bufs: &mut Buffers, range: Range<usize>, frame: u64,
                moves: Moves) {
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
            match (e, moves.any(i)) {
                (None, false) => {}
                (e, _) => {
                    let base = e.as_ref().map_or(slot.params[i], |e| e.value(f));
                    let at = range.start + (f - frame) as usize;
                    slot.effect.set_param(i, moves.value(i, base, at));
                }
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

    /// One of these, from 0 on
    fn choice(mut self, labels: &[&str]) -> Self {
        self.kind = ParamKind::Choice;
        self.choices = labels.iter().enumerate().map(|(i, l)| (i as f32, l.to_string())).collect();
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
    /// Its sidechain input's channels (0: it has none)
    pub sidechain: usize,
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
        "oscillator" => {
            use oscillator::{DEFAULTS as d, FREQ_MAX, FREQ_MIN, WAVES};
            vec![p("wave", d[0], 0.0, (WAVES.len() - 1) as f32).choice(&WAVES),
                 p("freq", d[1], FREQ_MIN, FREQ_MAX).unit("Hz").log(),
                 p("phase", d[2], 0.0, 360.0).unit("degrees"),
                 p("level-db", d[3], -60.0, 0.0).unit("dB")]
        }
        // (a send to a bus: its level; the bus is the routing's)
        "send" => vec![p("level-db", 0.0, -60.0, 24.0).unit("dB")],
        // (an envelope send: its Depth is in the unit of what it moves)
        "envelope-send" => {
            let d = envelope_send::DEFAULTS;
            let a = envelope_send::AHEAD_MAX_MS;
            vec![p("follows", d[0], 0.0, 1.0).choice(&envelope_send::FOLLOWED),
                 p("depth", d[1], -2000.0, 2000.0), p("low-db", d[2], -80.0, 0.0).unit("dB"),
                 p("high-db", d[3], -80.0, 0.0).unit("dB"),
                 p("attack-ms", d[4], 1.0, 1000.0).unit("ms").log(),
                 p("hold-ms", d[5], 0.0, 5000.0).unit("ms"),
                 p("release-ms", d[6], 1.0, 5000.0).unit("ms").log(),
                 p("ahead-ms", d[7], -a, a).unit("ms")]
        }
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

/// The channels of an effect's sidechain input: 0 if it has none (or
/// cannot be loaded)
pub fn sidechain_channels(kind: &str, rate: u32) -> usize {
    let found = if let Some(label) = kind.strip_prefix("ladspa:") {
        ladspa::sidechain_channels(label)
    } else if let Some(uri) = kind.strip_prefix("lv2:") {
        lv2::sidechain_channels(uri, rate)
    } else if let Some(id) = kind.strip_prefix("clap:") {
        clap::sidechain_channels(id)
    } else {
        Ok(0)
    };
    found.unwrap_or(0)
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
                                  ("time-delay", "Delay"), ("oscillator", "Oscillator"),
                                  ("truepeak-limiter", "Track limiter")]
        .iter().map(|&(kind, name)| EffectDesc {
            kind: kind.to_string(), name: name.to_string(), maker: "MixLab".to_string(),
            category: "Builtin".to_string(), audio_in: 1, audio_out: 1, sidechain: 0,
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
    use std::sync::atomic::AtomicU64;

    #[test]
    fn a_dry_line_gives_what_it_got_so_much_later() {
        let sample = |i: i64| if i < 0 { 0.0 } else { i as f32 + 1.0 };
        for delay in [0, 1, 255, 256, 700, 1000] {
            let mut line = DryLine::new(1000);
            let mut at = 0;
            // (blocks of all sizes, several times around the line)
            for n in [256, 1, 255, 100, 256, 37].into_iter().cycle().take(60) {
                let mut bufs = new_buffers();
                for i in 0..n {
                    let x = sample(at + i as i64);
                    (bufs[0][i], bufs[1][i]) = (x, -x);
                }
                line.delay(&mut bufs, 2, n, delay);
                for i in 0..n {
                    let x = sample(at + i as i64 - delay as i64);
                    assert_eq!((bufs[0][i], bufs[1][i]), (x, -x), "{delay}, {n}, {i}");
                }
                at += n as i64;
            }
        }
    }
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
        assert!(chain.rests(&[(600_000, 65536)], false), "nothing there");
        assert!(!chain.rests(&[(680_000, 65536)], false), "the passage inside");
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
                        if rests && silent && chain.rests(&segs, false) {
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

    #[test]
    fn effects_rest_once_what_they_get_is_silenced() {
        // An Amplitude at 0 from 1 s on, for a while, its input sounding
        // all along: the effects after it rest, those before do not, and
        // what comes out is the same as if none did
        for (kind, pause) in [("highpass", 60_123u64), ("truepeak-limiter", 100_123),
                              ("lv2:urn:none", 700_123)] {
            for by_hand in [false, true] {
                let (from, to) = (48_000u64, 48_000 + pause);
                let mut outs = Vec::new();
                for rests in [false, true] {
                    let mut level = EffectSpec::new("amplitude", &[1.0]);
                    if !by_hand {
                        level.envelopes = vec![Envelope::new(vec![(0, 1.0), (from, 1.0),
                            (from, 0.0), (to, 0.0), (to, 1.0)])];
                    }
                    let fx = || EffectSpec::new(kind, match kind {
                        "highpass" => &[100.0],
                        "truepeak-limiter" => &[-12.0, 200.0],
                        _ => &[],
                    });
                    let mut chain = Chain::new(&[fx(), level, fx(), fx()], 1, 48000);
                    for s in &mut chain.slots {
                        if s.plugin {
                            s.effect = Box::new(Cyclic(0));
                        }
                        s.may_rest &= rests;
                    }
                    let (mut bufs, mut out, mut most) = (new_buffers(), Vec::new(), 0);
                    for k in 0..(to + 20_000) / 256 {
                        let pos = k * 256;
                        if by_hand && (pos / 256 == from / 256 || pos / 256 == to / 256) {
                            chain.set_param(1, 0, if pos < to - 256 { 0.0 } else { 1.0 });
                        }
                        for (i, v) in bufs[0][..256].iter_mut().enumerate() {
                            *v = 0.3 + 0.2 * ((pos + i as u64) as f32 * 0.05).sin();
                        }
                        chain.process(&mut bufs, &[(pos, 256)]);
                        assert!(!chain.slots[0].resting);
                        let resting: Vec<bool> = chain.slots[2..].iter().map(|s| s.resting).collect();
                        most = most.max(resting.iter().filter(|&&r| r).count());
                        out.extend_from_slice(&bufs[0][..256]);
                    }
                    assert_eq!(most, if rests { 2 } else { 0 }, "{kind}");
                    outs.push(out);
                }
                for (i, (a, b)) in outs[0].iter().zip(&outs[1]).enumerate() {
                    // (what a filter holds as it rests is nothing: below 1e-30)
                    assert!((a - b).abs() < 1e-29, "{kind}, by hand {by_hand}, {i}: {a} {b}");
                }
                assert!(outs[1][to as usize + 5000..].iter().any(|v| v.abs() > 0.1));
            }
        }
    }

    #[test]
    fn filters_are_exact_and_add_no_noise() {
        // Sines through the filters, at cutoffs and rates where f32 is not
        // precise enough: their level is a Butterworth filter's, and what
        // comes with them is the rounding of the f32 samples only
        for rate in [48000u32, 192_000] {
            for (kind, cutoff) in [("highpass", 20.0f64), ("highpass", 100.0), ("lowpass", 30.0),
                                   ("lowpass", 1000.0)] {
                for hz in [cutoff, 0.7 * cutoff, 3.0 * cutoff] {
                    let step = hz / rate as f64;
                    let mut chain = Chain::new(&[EffectSpec::new(kind, &[cutoff as f32])], 2, rate);
                    let (mut bufs, mut out) = (new_buffers(), [Vec::new(), Vec::new()]);
                    for k in 0..rate as u64 * 2 / 256 {
                        for i in 0..256 {
                            let x = (std::f64::consts::TAU * step * (k * 256 + i) as f64).sin();
                            (bufs[0][i as usize], bufs[1][i as usize]) = (x as f32, -0.5 * x as f32);
                        }
                        chain.process(&mut bufs, &[(k * 256, 256)]);
                        for (o, b) in out.iter_mut().zip(&bufs) {
                            o.extend_from_slice(&b[..256]);
                        }
                    }
                    let turn = |f: f64| (std::f64::consts::PI * f / rate as f64).tan();
                    let ratio = turn(cutoff) / turn(hz);
                    let ratio = if kind == "highpass" { ratio } else { 1.0 / ratio };
                    let want = 1.0 / (1.0 + ratio.powi(4)).sqrt();
                    for (o, gain) in out.iter().zip([1.0, 0.5]) {
                        // (the second second: the filter's start has faded)
                        let (level, rest) = crate::dsp::sine_in(&o[rate as usize..], step);
                        let at = format!("{kind} {cutoff} Hz at {rate}, {hz} Hz");
                        assert!((level / (want * gain) - 1.0).abs() < 1e-6, "{at}: {level}, not {want}");
                        assert!(rest < 1e-7, "{at}: {rest} left");
                    }
                }
            }
        }
    }

    #[test]
    fn filters_settle_at_any_cutoff() {
        for kind in ["highpass", "lowpass"] {
            for hz in 20..200 {
                let mut chain = Chain::new(&[EffectSpec::new(kind, &[hz as f32])], 1, 48000);
                let (mut bufs, mut seed) = (new_buffers(), hz as u32);
                let settled = (0..5 * 48000 / 256u64).any(|k| {
                    for v in bufs[0][..256].iter_mut() {
                        seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
                        *v = if k < 100 { seed as i32 as f32 / 4294967296.0 } else { 0.0 };
                    }
                    chain.process(&mut bufs, &[(k * 256, 256)]);
                    k > 100 && chain.slots[0].effect.settled()
                });
                assert!(settled, "{kind} at {hz} Hz");
            }
        }
    }

    /// A plugin ducked by its sidechain, which comes back slowly; counts the
    /// frames of the sidechain's sound it was given
    struct Duck {
        side: Sidechain,
        gain: f32,
        heard: Arc<AtomicU64>,
    }

    impl Effect for Duck {
        fn channels_out(&self) -> usize { 1 }
        fn param_count(&self) -> usize { 0 }
        fn set_param(&mut self, _i: usize, _v: f32) {}
        fn set_sidechain(&mut self, side: usize, sound: Option<&[f32]>) {
            self.side.set(side, sound);
        }
        fn process(&mut self, bufs: &mut Buffers, range: Range<usize>) {
            let mut key = vec![0.0; range.len()];
            self.side.give(0, 1, range.clone(), &mut key);
            for (v, k) in bufs[0][range].iter_mut().zip(key) {
                if k != 0.0 {
                    self.heard.fetch_add(1, Ordering::Relaxed);
                    self.gain = 0.1;
                } else {
                    self.gain += (1.0 - self.gain) * 0.0005;
                }
                *v *= self.gain;
            }
        }
    }

    /// Duck after an Amplitude at 0 until `voice`, its sidechain sounding
    /// over `key`: what comes out, and how much of the key it was given
    fn ducked(rests: bool, key: Range<u64>, voice: u64) -> (Vec<f32>, u64) {
        let mut level = EffectSpec::new("amplitude", &[1.0]);
        level.envelopes = vec![Envelope::new(vec![(0, 0.0), (voice, 0.0), (voice, 1.0)])];
        let mut chain = Chain::new(&[level, EffectSpec::new("lv2:urn:none", &[])], 1, 48000);
        let heard = Arc::new(AtomicU64::new(0));
        chain.slots[1].effect = Box::new(Duck { side: Sidechain::new(), gain: 1.0,
                                                heard: heard.clone() });
        chain.slots[1].may_rest = rests;
        let mut moved: Vec<Moved> = MoveSpec::sidechain(5).iter().map(|m| Moved::new(1, m)).collect();
        chain.set_moved(&mut moved);
        let (mut bufs, mut out, mut rested) = (new_buffers(), Vec::new(), false);
        for k in 0..(voice + 48000) / 256 {
            let pos = k * 256;
            bufs[0][..256].fill(0.5);
            for m in chain.moved_mut() {
                for (i, v) in m.buf[..256].iter_mut().enumerate() {
                    *v = if key.contains(&(pos + i as u64)) { 0.5 } else { 0.0 };
                }
            }
            chain.process(&mut bufs, &[(pos, 256)]);
            rested |= chain.slots[1].resting;
            out.extend_from_slice(&bufs[0][..256]);
        }
        assert_eq!(rested, rests);
        (out, heard.load(Ordering::Relaxed))
    }

    #[test]
    fn a_plugin_whose_sidechain_stops_releases_before_it_rests() {
        // The key for 15 s, nothing to duck meanwhile; the voice long after
        // it: heard as if the plugin had never rested, at its full level
        let voice = 30 * 48000;
        let (awake, _) = ducked(false, 0..15 * 48000, voice);
        let (rested, _) = ducked(true, 0..15 * 48000, voice);
        assert!(awake == rested);
        assert!(rested[voice as usize + 10] > 0.49);
    }

    #[test]
    fn a_silent_track_whose_sidechain_stops_releases_before_it_rests() {
        // The whole chain silent, or nearly so and then exactly, the key
        // stopping at any moment of the time it takes to come to rest
        for (dither, key) in [(false, 9.8), (false, 10.0), (false, 19.95), (true, 15.0)] {
            let frames = |s: f64| (s * 48000.0) as u64;
            let (stop, voice) = (frames(key), frames(key + 15.0));
            let mut outs = Vec::new();
            for rests in [false, true] {
                let mut chain = Chain::new(&[EffectSpec::new("lv2:urn:none", &[])], 1, 48000);
                chain.slots[0].effect = Box::new(Duck { side: Sidechain::new(), gain: 1.0,
                                                        heard: Arc::new(AtomicU64::new(0)) });
                chain.slots[0].may_rest = rests;
                let mut moved: Vec<Moved> = MoveSpec::sidechain(5).iter().map(|m| Moved::new(0, m)).collect();
                chain.set_moved(&mut moved);
                let (mut bufs, mut out, mut rested) = (new_buffers(), Vec::new(), false);
                for k in 0..(voice + 24000) / 256 {
                    let pos = k * 256;
                    let input = if pos >= voice { 0.5 } else if dither && pos < stop + 256 { 1e-9 } else { 0.0 };
                    bufs[0][..256].fill(input);
                    for m in chain.moved_mut() {
                        m.buf[..256].fill(if pos < stop { 0.5 } else { 0.0 });
                    }
                    let (segs, silent) = ([(pos, 256)], input == 0.0);
                    if !(rests && silent && chain.rests(&segs, chain.is_moved(256))) {
                        let ch = chain.process(&mut bufs, &segs);
                        if rests {
                            chain.rest(silent, &bufs, ch, 256);
                        }
                    }
                    rested |= chain.resting || chain.slots[0].resting;
                    if pos >= voice {
                        out.extend_from_slice(&bufs[0][..256]);
                    }
                }
                assert_eq!(rested, rests);
                outs.push(out);
            }
            assert!(outs[0] == outs[1], "stopping at {key} s, dither {dither}: {} {}", outs[0][0], outs[1][0]);
        }
    }

    #[test]
    fn a_plugin_woken_by_its_sidechain_hears_it_once() {
        // (20 frames of key, long after the plugin came to rest)
        let start = 12 * 48000 + 256 * 4 + 7;
        let (_, heard) = ducked(true, start..start + 20, 13 * 48000);
        assert_eq!(heard, 20);
    }

    #[test]
    fn silence_goes_through_sends_volumes_and_pans_untouched() {
        // Sound, silence, sound: the same as effects that never rest, in
        // the block of each change; a send at rest gives nothing
        let specs = [EffectSpec::new("gain", &[-3.0]), EffectSpec::send(0, -6.0),
                     EffectSpec::new("pan", &[20.0]), EffectSpec::new("amplitude", &[0.7])];
        let (mut resting, mut awake) = (Chain::new(&specs, 1, 48000), Chain::new(&specs, 1, 48000));
        for s in &mut awake.slots {
            s.may_rest = false;
        }
        for k in 0..12u64 {
            let sound = |i: usize| if (3..7).contains(&k) || k == 8 && i < 200 { 0.0 } else { 0.4 };
            if k == 5 {
                // (a volume set in the silence is there at once after it)
                resting.set_param(0, 0, -9.0);
                awake.set_param(0, 0, -9.0);
            }
            let mut out = Vec::new();
            for chain in [&mut resting, &mut awake] {
                let mut bufs = new_buffers();
                // (nothing is to be left of what the buffers had)
                bufs[1].fill(9.0);
                (0..256).for_each(|i| bufs[0][i] = sound(i));
                assert_eq!(chain.process(&mut bufs, &[(k * 256, 256)]), 2);
                assert_eq!(chain.gave_silence(), (3..7).contains(&k), "{k}");
                let sent = chain.send(1).map_or(vec![0.0; 256], |(b, _)| b[0][..256].to_vec());
                out.push((bufs[0][..256].to_vec(), bufs[1][..256].to_vec(), sent));
            }
            assert!(out[0] == out[1], "block {k}");
            assert_eq!(resting.send(1).is_none(), (4..7).contains(&k), "{k}");
        }
    }

    #[test]
    fn an_effect_at_rest_wakes_as_it_is_changed() {
        // A generator (a plugin) after silence, brought in by its own On
        // or set by hand
        let change = 12 * 48000u64;
        for how in 0..3 {
            let mut tone = EffectSpec::new("lv2:urn:none", &[]);
            tone.on = 0.0;
            if how == 0 {
                tone.on_envelope = Envelope::new(vec![(0, 0.0), (change, 0.0), (change, 1.0)]);
            }
            let mut chain = Chain::new(&[EffectSpec::new("amplitude", &[0.0]), tone], 1, 48000);
            chain.slots[1].effect = Box::new(Tone);
            let (mut bufs, mut heard) = (new_buffers(), None);
            for k in 0..13 * 48000 / 256u64 {
                if k == change / 256 {
                    assert!(chain.slots[1].resting);
                    match how {
                        1 => chain.set_param(1, EFFECT_ON, 1.0),
                        2 => drop(chain.set_envelope(1, EFFECT_ON,
                            Envelope::new(vec![(0, 1.0), (1, 1.0)]).map(Box::new))),
                        _ => {}
                    }
                }
                bufs[0][..256].fill(0.5);
                chain.process(&mut bufs, &[(k * 256, 256)]);
                if heard.is_none() {
                    heard = bufs[0][..256].iter().position(|&v| v > 0.4).map(|i| k * 256 + i as u64);
                }
            }
            assert_eq!(heard, Some(change), "{how}");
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
                if chain.rests(&segs, false) {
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
