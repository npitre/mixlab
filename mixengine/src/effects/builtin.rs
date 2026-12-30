// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Built-in effects.  Gain, pan, the filters and clip follow ecasound's
//! formulas, so that both engines agree

use std::ops::Range;

use super::{Buffers, Effect};
use crate::dsp;

/// Gain in dB (ecasound's -eadb), or as an amplitude (a plain multiplier,
/// 0 to 1: the "amplitude" effect, whose ramps are linear in amplitude and
/// so reach silence).  Changes made with set_param ramp over the next block
/// instead of jumping.
pub struct Gain {
    ch: usize,
    target: f32,
    current: f32,
    /// Before the first block, values apply at once (no ramp)
    started: bool,
    /// The parameter to a multiplier
    to_gain: fn(f32) -> f32,
}

impl Gain {
    pub fn new(ch: usize) -> Self {
        Gain { ch, target: 1.0, current: 1.0, started: false, to_gain: dsp::db_to_gain }
    }

    pub fn amplitude(ch: usize) -> Self {
        Gain { to_gain: |a| a.max(0.0), ..Gain::new(ch) }
    }
}

impl Effect for Gain {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_count(&self) -> usize {
        1
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if i == 0 && v.is_finite() {
            self.target = (self.to_gain)(v);
            if !self.started {
                self.current = self.target;
            }
        }
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        self.started = true;
        let n = r.len();
        if self.current == self.target {
            let g = self.current;
            for b in bufs[..self.ch].iter_mut() {
                for x in b[r.clone()].iter_mut() {
                    *x *= g;
                }
            }
        } else {
            let (g0, step) = (self.current, (self.target - self.current) / n as f32);
            for b in bufs[..self.ch].iter_mut() {
                for (k, x) in b[r.clone()].iter_mut().enumerate() {
                    *x *= g0 + step * k as f32;
                }
            }
            self.current = self.target;
        }
    }

    fn takes_ramped(&self) -> bool {
        true
    }

    fn process_ramped(&mut self, bufs: &mut Buffers, r: Range<usize>, vals: &[&[f32]]) -> bool {
        let db = vals[0];
        let mut g = 1.0;
        let mut k = 0;
        // (runs of the same value: one gain, a loop the compiler vectorizes)
        while k < r.len() {
            let v = db[k];
            // (compared by bits: a run is never empty, even of NaNs)
            let end = k + 1 + db[k + 1..r.len()].iter().position(|&x| x.to_bits() != v.to_bits())
                .unwrap_or(r.len() - k - 1);
            if v.is_finite() {
                g = (self.to_gain)(v);
            }
            for b in bufs[..self.ch].iter_mut() {
                for x in b[r.start + k..r.start + end].iter_mut() {
                    *x *= g;
                }
            }
            k = end;
        }
        self.current = g;
        self.target = g;
        self.started = true;
        true
    }
}

/// Pan as ecasound's -epp (0 left, 50 centre, 100 right; a balance).  The
/// output is stereo, a mono input feeding both sides, except for a pan
/// left centered on a mono track (`mono`): the track stays mono, which
/// sounds the same (a mono track feeds both sides of the mix at unity)
/// and keeps mono-only plugins after it possible.  Its value then stays
/// 50: changing it is a change of channels, made by rebuilding the chain.
pub struct Pan {
    ch: usize,
    out: usize,
    gains: (f32, f32),
}

impl Pan {
    pub fn new(ch: usize) -> Self {
        Pan { ch, out: 2, gains: (1.0, 1.0) }
    }

    /// The centered pan of a mono track, which stays mono
    pub fn mono() -> Self {
        Pan { ch: 1, out: 1, gains: (1.0, 1.0) }
    }
}

impl Effect for Pan {
    fn channels_out(&self) -> usize {
        self.out
    }

    fn param_default(&self, _i: usize) -> f32 {
        50.0
    }

    fn param_count(&self) -> usize {
        1
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if i == 0 && v.is_finite() {
            self.gains = dsp::pan_gains(v);
        }
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        if self.out == 1 {
            return;
        }
        let (lg, rg) = self.gains;
        let [l, rr] = bufs;
        // (slices of one length: no bounds checks, vectorized)
        if self.ch == 1 {
            for (o, x) in rr[r.clone()].iter_mut().zip(l[r].iter_mut()) {
                *o = *x * rg;
                *x *= lg;
            }
        } else {
            for x in l[r.clone()].iter_mut() {
                *x *= lg;
            }
            for x in rr[r].iter_mut() {
                *x *= rg;
            }
        }
    }

    fn takes_ramped(&self) -> bool {
        true
    }

    fn process_ramped(&mut self, bufs: &mut Buffers, r: Range<usize>, vals: &[&[f32]]) -> bool {
        if self.out == 1 {
            return true;
        }
        let [l, rr] = bufs;
        let pan = vals[0];
        let mut j = 0;
        // (runs of the same value: its gains computed once)
        while j < r.len() {
            let v = pan[j];
            // (compared by bits: a run is never empty, even of NaNs)
            let end = j + 1 + pan[j + 1..r.len()].iter().position(|&x| x.to_bits() != v.to_bits())
                .unwrap_or(r.len() - j - 1);
            if v.is_finite() {
                self.gains = dsp::pan_gains(v);
            }
            let (lg, rg) = self.gains;
            let (a, b) = (r.start + j, r.start + end);
            if self.ch == 1 {
                for (o, x) in rr[a..b].iter_mut().zip(l[a..b].iter_mut()) {
                    *o = *x * rg;
                    *x *= lg;
                }
            } else {
                for x in l[a..b].iter_mut() {
                    *x *= lg;
                }
                for x in rr[a..b].iter_mut() {
                    *x *= rg;
                }
            }
            j = end;
        }
        true
    }
}

/// Stereo to mono: the left channel at `left` % plus the right one at
/// `right` % (50 and 50: their average).  A mono input is taken as both
/// sides.  Its output is mono: what follows sees one channel, and the
/// track's pan places it as any mono track.
pub struct Mono {
    ch: usize,
    gains: (f32, f32),
}

impl Mono {
    pub fn new(ch: usize) -> Self {
        Mono { ch, gains: (0.5, 0.5) }
    }

    fn mix(&self, bufs: &mut Buffers, a: usize, b: usize) {
        let (lg, rg) = self.gains;
        let [l, rr] = bufs;
        if self.ch == 1 {
            for x in l[a..b].iter_mut() {
                *x *= lg + rg;
            }
        } else {
            for (x, y) in l[a..b].iter_mut().zip(rr[a..b].iter()) {
                *x = *x * lg + *y * rg;
            }
        }
    }
}

impl Effect for Mono {
    fn channels_out(&self) -> usize {
        1
    }

    fn param_default(&self, _i: usize) -> f32 {
        50.0
    }

    fn param_count(&self) -> usize {
        2
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if v.is_finite() {
            let g = v.clamp(0.0, 100.0) / 100.0;
            match i {
                0 => self.gains.0 = g,
                1 => self.gains.1 = g,
                _ => {}
            }
        }
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        self.mix(bufs, r.start, r.end);
    }

    fn takes_ramped(&self) -> bool {
        true
    }

    fn process_ramped(&mut self, bufs: &mut Buffers, r: Range<usize>, vals: &[&[f32]]) -> bool {
        // (runs where both values hold: their gains set once)
        let mut j = 0;
        while j < r.len() {
            let (u, v) = (vals[0][j], vals[1][j]);
            let end = j + 1 + (j + 1..r.len())
                .position(|k| vals[0][k].to_bits() != u.to_bits()
                          || vals[1][k].to_bits() != v.to_bits())
                .unwrap_or(r.len() - j - 1);
            self.set_param(0, u);
            self.set_param(1, v);
            self.mix(bufs, r.start + j, r.start + end);
            j = end;
        }
        true
    }
}

/// Lowpass or highpass, parameter: cutoff in Hz.  A second-order
/// Butterworth, as ecasound's -efl and -efh, but computed in f64 (see
/// dsp::Biquad)
pub struct Cut {
    ch: usize,
    rate: u32,
    high: bool,
    filter: dsp::Biquad,
}

impl Cut {
    const DEFAULT: f32 = 1000.0;

    pub fn new(high: bool, ch: usize, rate: u32) -> Self {
        let mut f = Cut { ch, rate, high, filter: dsp::Biquad::default() };
        f.set_param(0, Self::DEFAULT);
        f
    }
}

impl Effect for Cut {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_default(&self, _i: usize) -> f32 {
        Self::DEFAULT
    }

    fn param_count(&self) -> usize {
        1
    }

    fn set_param(&mut self, i: usize, cutoff: f32) {
        // Out of range (0 Hz, above Nyquist, not a number): the
        // coefficients would be infinite or NaN and poison the state
        if i == 0 && cutoff.is_finite() {
            let rate = self.rate as f64;
            self.filter.set_butterworth(self.high, (cutoff as f64).clamp(1.0, rate * 0.49), rate);
        }
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        let [left, right] = bufs;
        // (a copy, which nothing else sees: it stays in registers, and runs
        // 5 times as fast on x86-64)
        let mut f = self.filter;
        if self.ch == 1 {
            for x in left[r].iter_mut() {
                *x = f.run([*x as f64, 0.0])[0] as f32;
            }
        } else {
            for (x, y) in left[r.clone()].iter_mut().zip(right[r].iter_mut()) {
                let out = f.run([*x as f64, *y as f64]);
                (*x, *y) = (out[0] as f32, out[1] as f32);
            }
        }
        self.filter = f;
        self.filter.flush();
    }

    fn settled(&self) -> bool {
        self.filter.settled()
    }
}

/// Hard clip at a percentage of full scale (ecasound's -eal)
pub struct Clip {
    ch: usize,
    limit: f32,
}

impl Clip {
    pub fn new(ch: usize) -> Self {
        Clip { ch, limit: 1.0 }
    }
}

impl Effect for Clip {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_default(&self, _i: usize) -> f32 {
        100.0
    }

    fn param_count(&self) -> usize {
        1
    }

    fn set_param(&mut self, i: usize, v: f32) {
        // (a negative limit would invert the signal)
        if i == 0 && v.is_finite() {
            self.limit = (v as f64 / 100.0).max(0.0) as f32;
        }
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        let lim = self.limit;
        for b in bufs[..self.ch].iter_mut() {
            for x in b[r.clone()].iter_mut() {
                if *x < 0.0 {
                    if -*x > lim {
                        *x = -lim;
                    }
                } else if *x > lim {
                    *x = lim;
                }
            }
        }
    }
}

/// The master limiter's place in the mix track's chain: its settings
/// (ceiling dB, release ms), passing the audio through.  The limiter
/// itself runs after the output cache, on everything played (see
/// mixer.rs and docs/technical/ENGINE_DESIGN.md, "The mix track"); Engine reads
/// these settings from the spec (limiter_settings).
pub struct LimiterSettings {
    ch: usize,
}

impl LimiterSettings {
    pub fn new(ch: usize) -> Self {
        LimiterSettings { ch }
    }
}

impl Effect for LimiterSettings {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_default(&self, i: usize) -> f32 {
        [dsp::LIMITER_CEILING_DB, dsp::LIMITER_RELEASE_MS].get(i).copied().unwrap_or(0.0)
    }

    fn param_count(&self) -> usize {
        2
    }

    fn set_param(&mut self, _i: usize, _v: f32) {}

    fn process(&mut self, _bufs: &mut Buffers, _r: Range<usize>) {}
}

/// The master limiter as an effect of any chain ("truepeak-limiter"): a
/// true-peak lookahead limiter (dsp::Limiter), its delay reported as its
/// latency, which the mixer compensates (the track reads that far ahead).
/// Parameters: ceiling (dBTP), release (ms).  A mono track is limited as
/// itself on both sides.
pub struct TruePeakLimiter {
    ch: usize,
    limiter: dsp::Limiter,
    config: dsp::LimiterConfig,
    /// A mono track's other side (a copy)
    other: Vec<f32>,
}

impl TruePeakLimiter {
    pub fn new(ch: usize, rate: u32) -> Self {
        let config = dsp::LimiterConfig::default();
        TruePeakLimiter { ch, limiter: dsp::Limiter::with_config(rate, config), config,
                          other: vec![0.0; super::MAX_FRAMES] }
    }
}

impl Effect for TruePeakLimiter {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_default(&self, i: usize) -> f32 {
        [dsp::LIMITER_CEILING_DB, dsp::LIMITER_RELEASE_MS].get(i).copied().unwrap_or(0.0)
    }

    fn param_count(&self) -> usize {
        2
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if !v.is_finite() {
            return;
        }
        match i {
            0 => self.config.ceiling_db = v,
            1 => self.config.release_ms = v,
            _ => return,
        }
        self.limiter.configure(self.config);
    }

    fn process(&mut self, bufs: &mut Buffers, range: Range<usize>) {
        let [l, r] = bufs;
        if self.ch == 2 {
            self.limiter.process(&mut l[range.clone()], &mut r[range]);
        } else {
            let n = range.len();
            self.other[..n].copy_from_slice(&l[range.clone()]);
            self.limiter.process(&mut l[range], &mut self.other[..n]);
        }
    }

    fn latency(&self) -> usize {
        self.limiter.latency()
    }

    fn settled(&self) -> bool {
        self.limiter.released()
    }
}

/// A send (see docs/technical/ROUTING_DESIGN.md): lets the sound through
/// unchanged, and keeps a copy of it at its level (dB, ramped and
/// automated as a gain), which the mixer adds to a bus
pub struct SendFx {
    ch: usize,
    gain: Gain,
    copy: Buffers,
}

impl SendFx {
    pub fn new(ch: usize) -> Self {
        SendFx { ch, gain: Gain::new(ch), copy: super::new_buffers() }
    }

    fn take(&mut self, bufs: &Buffers, r: &Range<usize>) {
        for c in 0..self.ch {
            self.copy[c][r.clone()].copy_from_slice(&bufs[c][r.clone()]);
        }
    }
}

impl Effect for SendFx {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_count(&self) -> usize {
        1
    }

    fn set_param(&mut self, i: usize, v: f32) {
        self.gain.set_param(i, v);
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        self.take(bufs, &r);
        self.gain.process(&mut self.copy, r);
    }

    fn takes_ramped(&self) -> bool {
        true
    }

    fn process_ramped(&mut self, bufs: &mut Buffers, r: Range<usize>, vals: &[&[f32]]) -> bool {
        self.take(bufs, &r);
        self.gain.process_ramped(&mut self.copy, r, vals)
    }

    fn sending(&self) -> Option<&Buffers> {
        Some(&self.copy)
    }
}

/// The longest time a TimeDelay delays the sound, in milliseconds
pub const TIME_DELAY_MAX_MS: f32 = 2000.0;
/// The most a TimeDelay advances it (a negative time), in milliseconds
/// (within the longest latency compensated, delay_max, at any rate)
pub const TIME_DELAY_MIN_MS: f32 = -1000.0;
/// How long a TimeDelay takes to go from one time to another (a crossfade
/// between the two, so that a change does not click), in milliseconds
const TIME_DELAY_FADE_MS: f32 = 10.0;

/// "Delay" in the catalog: the sound later by a time, as an effect (an echo
/// without its dry sound, a track moved later through its chain), on any
/// number of channels.  Wanted, so not a latency: it reports none, and
/// nothing compensates for it.  A change of time crossfades from the old
/// time to the new one over TIME_DELAY_FADE_MS; one more waits for it.
///
/// A negative time is the other way round: the sound earlier.  Nothing is
/// delayed, but that time is reported as a latency, which the mix makes
/// up for by reading the track that much ahead (a latency changed while
/// playing is a discontinuity, as any: see Mixer::follow_latency).
pub struct TimeDelay {
    ch: usize,
    rate: f32,
    ring: Vec<Vec<f32>>,
    at: usize,
    /// The time now, the one asked (frames), and while going from one to
    /// the other the time left from and the frames of the fade left
    frames: usize,
    want: usize,
    from: usize,
    fading: usize,
    fade: usize,
    /// Whether it has processed anything (before, a time is taken at once)
    started: bool,
    /// A negative time, as the latency reported (frames), at most `cap`
    /// (delay_max at its rate)
    declared: usize,
    cap: usize,
}

impl TimeDelay {
    pub fn new(ch: usize, rate: u32) -> Self {
        let rate = rate as f32;
        let len = (TIME_DELAY_MAX_MS * rate / 1000.0).ceil() as usize + 1;
        TimeDelay { ch, rate, ring: vec![vec![0.0; len]; ch], at: 0, frames: 0, want: 0,
                    from: 0, fading: 0,
                    fade: ((TIME_DELAY_FADE_MS * rate / 1000.0) as usize).max(1),
                    started: false, declared: 0, cap: delay_max(rate as u32) }
    }
}

impl Effect for TimeDelay {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_count(&self) -> usize {
        1
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if i == 0 {
            let ms = if v.is_finite() { v.clamp(TIME_DELAY_MIN_MS, TIME_DELAY_MAX_MS) } else { 0.0 };
            let frames = (ms.abs() * self.rate / 1000.0).round() as usize;
            let len = self.ring.first().map_or(1, |r| r.len());
            self.want = if ms > 0.0 { frames.min(len - 1) } else { 0 };
            self.declared = if ms < 0.0 { frames.min(self.cap) } else { 0 };
            if !self.started {
                self.frames = self.want;
            }
        }
    }

    fn latency(&self) -> usize {
        self.declared
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        self.started = true;
        let Some(len) = self.ring.first().map(|r| r.len()) else { return };
        for k in r {
            if self.fading == 0 && self.want != self.frames {
                self.from = self.frames;
                self.frames = self.want;
                self.fading = self.fade;
            }
            let w = self.at;
            // (the old time's share while fading, from 1 down)
            let old = self.fading as f32 / self.fade as f32;
            for (b, ring) in bufs[..self.ch].iter_mut().zip(self.ring.iter_mut()) {
                ring[w] = b[k];
                let new = ring[(w + len - self.frames) % len];
                b[k] = if self.fading > 0 {
                    new + (ring[(w + len - self.from) % len] - new) * old
                } else {
                    new
                };
            }
            self.fading = self.fading.saturating_sub(1);
            self.at = (w + 1) % len;
        }
    }
}

/// The longest latency compensated at 48 kHz or less, in frames (1.37 s
/// at 48 kHz); above, as long in time (see delay_max)
pub const DELAY_MAX: usize = 1 << 16;

/// How many times more frames than at 48 kHz the sizes that hold a time
/// take at `rate`: 1 up to 48 kHz, 2 up to 96 kHz, 4 up to 192 kHz, 8 up
/// to 384 kHz (a power of two, as the sizes it multiplies)
pub fn rate_scale(rate: u32) -> usize {
    (rate as usize).div_ceil(48000).max(1).next_power_of_two()
}

/// The longest latency compensated at `rate`, in frames: DELAY_MAX at
/// 48 kHz, at least as long in time above
pub fn delay_max(rate: u32) -> usize {
    DELAY_MAX * rate_scale(rate)
}

/// A pure delay of `frames` frames, reporting it as its latency: what a
/// lookahead plugin does, known exactly (not in the catalog: for tests,
/// see Mixer's latency compensation)
pub struct Delay {
    ch: usize,
    frames: usize,
    ring: Vec<Vec<f32>>,
    at: usize,
}

impl Delay {
    pub fn new(ch: usize) -> Self {
        Delay { ch, frames: 0, ring: vec![vec![0.0; DELAY_MAX]; ch], at: 0 }
    }
}

impl Effect for Delay {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_count(&self) -> usize {
        1
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if i == 0 {
            self.frames = (v.max(0.0) as usize).min(DELAY_MAX - 1);
        }
    }

    fn latency(&self) -> usize {
        self.frames
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        let at = self.at;
        for (b, ring) in bufs[..self.ch].iter_mut().zip(self.ring.iter_mut()) {
            for (k, x) in b[r.clone()].iter_mut().enumerate() {
                let w = (at + k) % DELAY_MAX;
                ring[w] = *x;
                *x = ring[(w + DELAY_MAX - self.frames) % DELAY_MAX];
            }
        }
        self.at = (at + r.len()) % DELAY_MAX;
    }
}

/// What it gets plus its sidechain input: what a plugin with one hears,
/// known exactly (not in the catalog: for tests, as Delay)
pub struct Listen {
    ch: usize,
    sidechain: super::Sidechain,
    heard: Vec<f32>,
}

impl Listen {
    pub fn new(ch: usize) -> Self {
        Listen { ch, sidechain: super::Sidechain::new(), heard: vec![0.0; super::MAX_FRAMES] }
    }
}

impl Effect for Listen {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_count(&self) -> usize {
        0
    }

    fn set_param(&mut self, _i: usize, _v: f32) {}

    fn set_sidechain(&mut self, side: usize, sound: Option<&[f32]>) {
        self.sidechain.set(side, sound);
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        for (c, buf) in bufs.iter_mut().enumerate().take(self.ch) {
            let heard = &mut self.heard[..r.len()];
            self.sidechain.give(c, self.ch, r.clone(), heard);
            for (x, h) in buf[r.clone()].iter_mut().zip(heard) {
                *x += *h;
            }
        }
    }
}
