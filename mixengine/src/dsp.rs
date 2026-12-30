// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Signal processing shared by playback and export
//!
//! Playback and export call the very same functions, so an export is
//! bit-identical to what plays.

/// Pan as ecasound's -epp: 0 = left, 50 = centre, 100 = right.  A linear
/// balance: the far side is attenuated, the near side stays at unity.
pub fn pan_gains(pan: f32) -> (f32, f32) {
    let pan = pan.clamp(0.0, 100.0);
    if pan < 50.0 {
        (1.0, pan / 50.0)
    } else if pan > 50.0 {
        ((100.0 - pan) / 50.0, 1.0)
    } else {
        (1.0, 1.0)
    }
}

/// dB to linear gain, computed as ecasound's -eadb does (in float)
pub fn db_to_gain(db: f32) -> f32 {
    10f32.powf(db * 0.05)
}

/// Add a track to the stereo mix: gain ramping linearly from g0 to g1 over
/// the block, then pan.  Mono input feeds both sides; stereo input is
/// balanced.  Returns the peak of the track after gain.
pub fn mix_track(input: &[&[f32]], g0: f32, g1: f32, pan: (f32, f32),
                 out_l: &mut [f32], out_r: &mut [f32], add: bool) -> f32 {
    let n = out_l.len();
    let (lg, rg) = pan;
    let step = if n > 0 { (g1 - g0) / n as f32 } else { 0.0 };
    let mut peak = 0f32;
    if input.len() == 1 {
        let x = &input[0][..n];
        for i in 0..n {
            let v = x[i] * (g0 + step * i as f32);
            peak = peak.max(v.abs());
            if add {
                out_l[i] += v * lg;
                out_r[i] += v * rg;
            }
        }
    } else {
        let (xl, xr) = (&input[0][..n], &input[1][..n]);
        for i in 0..n {
            let g = g0 + step * i as f32;
            let (vl, vr) = (xl[i] * g, xr[i] * g);
            peak = peak.max(vl.abs()).max(vr.abs());
            if add {
                out_l[i] += vl * lg;
                out_r[i] += vr * rg;
            }
        }
    }
    peak
}

/// The largest absolute value (0 for none; a NaN does not count)
pub fn peak(samples: &[f32]) -> f32 {
    // (without their sign, the bits of floats are in the order of their
    // values: compared as integers, which the compiler vectorizes, as it
    // would not f32::max)
    let bits = samples.iter().fold(0, |m: i32, v| m.max(v.abs().to_bits() as i32));
    let peak = f32::from_bits(bits as u32);
    if peak.is_nan() {
        return samples.iter().fold(0f32, |m, v| m.max(v.abs()));
    }
    peak
}

/// Whether these are all zeros
pub fn silent(samples: &[f32]) -> bool {
    // (the bits but the sign, which -0 has)
    by_groups(samples, |g| g.iter().fold(0, |bits, v| bits | v.to_bits()) << 1 == 0)
}

/// Whether samples are all below `level`, in absolute value
pub fn below(samples: &[f32], level: f32) -> bool {
    by_groups(samples, |g| g.iter().fold(true, |all, v| all & (v.abs() < level)))
}

/// Whether `f` holds for all of the samples, asked for 16 at a time (then
/// for the rest), up to the first group for which it does not: sound is
/// told at once, and the compiler vectorizes `f`, as it would not a loop
/// that may end at any sample (silence is told 10 times as fast)
#[inline]
fn by_groups(samples: &[f32], f: impl Fn(&[f32]) -> bool) -> bool {
    let mut groups = samples.chunks_exact(16);
    groups.by_ref().all(&f) && f(groups.remainder())
}

/// The sum of the products of two slices of one length.  Added in 16
/// sums side by side: the compiler, which keeps additions of floats in
/// the order written, vectorizes these, as it would not a single sum.  The
/// order is the same on any machine, and so is the result.
#[inline]
pub fn dot(a: &[f32], b: &[f32]) -> f32 {
    let (mut a, mut b) = (a.chunks_exact(16), b.chunks_exact(16));
    let mut sums = [0f32; 16];
    for (a, b) in a.by_ref().zip(b.by_ref()) {
        for (s, (x, y)) in sums.iter_mut().zip(a.iter().zip(b)) {
            *s += x * y;
        }
    }
    let rest: f32 = a.remainder().iter().zip(b.remainder()).map(|(x, y)| x * y).sum();
    sums.iter().sum::<f32>() + rest
}

/// A second-order filter on two channels at once (a mono sound: either).
///
/// Computed in f64: at a low cutoff its poles are next to 1, and the
/// rounding of f32 coefficients and states adds up (a highpass at 20 Hz
/// gave noise at -87 dBFS at 48 kHz, -69 at 192).  It holds its last inputs
/// and outputs (direct form I), not sums scaled by its coefficients: these
/// can change while it runs without a click.
#[derive(Clone, Copy, Debug, Default)]
pub struct Biquad {
    b: [f64; 3],
    a: [f64; 2],
    /// The last two inputs and outputs, the latest first
    x: [[f64; 2]; 2],
    y: [[f64; 2]; 2],
}

impl Biquad {
    pub fn new(b: [f64; 3], a: [f64; 2]) -> Self {
        Biquad { b, a, ..Default::default() }
    }

    /// Its coefficients made a Butterworth highpass's or lowpass's
    /// (12 dB/octave, 3 dB down at the cutoff)
    pub fn set_butterworth(&mut self, high: bool, cutoff: f64, rate: f64) {
        let k = (std::f64::consts::PI * cutoff / rate).tan();
        let damping = std::f64::consts::SQRT_2 * k;
        let a0 = 1.0 + damping + k * k;
        let b = (if high { 1.0 } else { k * k }) / a0;
        self.b = [b, if high { -2.0 * b } else { 2.0 * b }, b];
        self.a = [2.0 * (k * k - 1.0) / a0, (1.0 - damping + k * k) / a0];
    }

    /// The next frame
    #[inline]
    pub fn run(&mut self, x: [f64; 2]) -> [f64; 2] {
        let (a, b) = (self.a, self.b);
        let mut y = [0.0; 2];
        for (c, y) in y.iter_mut().enumerate() {
            // (what waits for the last output added last: faster)
            *y = b[0] * x[c]
                + (b[1] * self.x[0][c] + b[2] * self.x[1][c] - a[1] * self.y[1][c])
                - a[0] * self.y[0][c];
        }
        self.x = [x, self.x[0]];
        self.y = [y, self.y[0]];
        y
    }

    /// Whether it holds nothing: what is left of a sound fades for ever
    pub fn settled(&self) -> bool {
        self.x.iter().chain(&self.y).flatten().all(|v| v.abs() < 1e-30)
    }

    /// A channel that holds next to nothing: nothing (it would become
    /// denormal numbers, which are slow)
    pub fn flush(&mut self) {
        for c in 0..2 {
            if self.x.iter().chain(&self.y).all(|v| v[c].abs() < 1e-30) {
                for v in self.x.iter_mut().chain(&mut self.y) {
                    v[c] = 0.0;
                }
            }
        }
    }
}

/// Add a track's processed block to the stereo mix: a mono track feeds
/// both sides at unity (as ecasound's channel copy), stereo goes left and
/// right.
pub fn add_to_mix(bufs: &[Vec<f32>; 2], channels: usize, n: usize, out_l: &mut [f32],
                  out_r: &mut [f32]) {
    let (l, r) = (&bufs[0][..n], &bufs[channels.min(2) - 1][..n]);
    // (slices of one length: no bounds checks, vectorized)
    for (o, x) in out_l[..n].iter_mut().zip(l) {
        *o += x;
    }
    for (o, x) in out_r[..n].iter_mut().zip(r) {
        *o += x;
    }
}

/// Lookahead brickwall limiter on the stereo master, true peak
///
/// A sample's peak is its true peak: the largest of the sample and of the
/// values the signal reaches between it and its neighbours, found by
/// oversampling 4 times (as the export's meter does, loudness.rs).  So
/// the ceiling holds between the samples too, where a later conversion
/// (MP3, AAC, a player's DAC) would otherwise go above it.  The
/// oversampling filter delays its view by TP_DELAY samples: the audio is
/// delayed as much before the limiting proper.
///
/// For each sample the needed gain is thr / peak (at most 1).  The gain
/// applied to sample p is the average, over the LA samples up to p, of the
/// minimum needed gain in the LA samples following each of them (with a
/// release).  Every one of those windows contains p, so the gain at p never
/// exceeds what p needs: no overshoot, and no step in the gain (it ramps
/// down over LA samples before a peak).  The output is delayed by LA - 1
/// samples (plus TP_DELAY: LIMITER_LATENCY in all).
pub struct Limiter {
    thr: f32,
    /// The oversampling filter (loudness::by_tap; in f32: the detection
    /// needs no more precision, and vectors hold twice as many)
    oversampling: [[f32; PHASES]; TAPS],
    /// Per channel: the last TAPS - 1 samples, then the block being
    /// processed (made finite), at most TP_BLOCK
    ext: [Vec<f32>; 2],
    /// The block's largest oversampled values, and a phase's sums
    between: Vec<f32>,
    acc: Vec<f32>,
    /// The previous step's largest oversampled value
    prev_between: f32,
    /// The audio, TP_DELAY samples behind the oversampled view (ring)
    pre_l: [f32; TP_DELAY],
    pre_r: [f32; TP_DELAY],
    pre_pos: usize,
    /// Bypassed: the gain goes back to 1 (released), clipped at full scale
    enabled: bool,
    rate: u32,
    release: f64,
    /// Audio delay line, LA - 1 samples (ring)
    delay_l: Vec<f32>,
    delay_r: Vec<f32>,
    dpos: usize,
    /// Needed gains of the last LA input samples, for the sliding minimum
    need: Vec<f32>,
    /// Monotonic deque of indices into `need`, increasing values
    deque: Vec<u64>,
    dq_head: usize,
    dq_len: usize,
    t: u64,
    /// Released gain and box filter over the last LA values of it
    r_prev: f64,
    boxbuf: Vec<f64>,
    box_sum: f64,
    bpos: usize,
    /// Lowest gain applied since last taken
    pub min_gain: f32,
    /// Samples clamped by the final safety clip
    pub clips: u64,
}

use crate::loudness::{by_tap, oversampling_filter, run_phase, PHASES, TAPS};

/// Denormal floats flushed to zero on this thread while it lives (FTZ
/// and DAZ), the previous mode put back when dropped.  A reverb's tail
/// fading out reaches denormals, each operation on which costs about
/// 100 cycles on x86: in the real-time callback, CPU spikes and xruns.
/// Their values are far below anything heard (under -700 dBFS).
pub struct NoDenormals {
    #[cfg(target_arch = "x86_64")]
    old: u32,
}

impl NoDenormals {
    #[allow(deprecated)]
    pub fn new() -> Self {
        #[cfg(target_arch = "x86_64")]
        {
            use std::arch::x86_64::{_mm_getcsr, _mm_setcsr};
            // (bit 15: flush to zero; bit 6: denormals are zero)
            let old = unsafe { _mm_getcsr() };
            unsafe { _mm_setcsr(old | 0x8040) };
            NoDenormals { old }
        }
        #[cfg(not(target_arch = "x86_64"))]
        NoDenormals {}
    }
}

impl Default for NoDenormals {
    fn default() -> Self {
        Self::new()
    }
}

impl Drop for NoDenormals {
    #[allow(deprecated)]
    fn drop(&mut self) {
        #[cfg(target_arch = "x86_64")]
        unsafe { std::arch::x86_64::_mm_setcsr(self.old) };
    }
}

pub const LIMITER_LOOKAHEAD: usize = 64;
/// How far the oversampled view lags the input: the filter's delay
/// (TAPS * PHASES - 1) / 2 / PHASES = 7.875 samples, rounded up
pub const TP_DELAY: usize = 8;
/// The limiter's output delay
pub const LIMITER_LATENCY: usize = LIMITER_LOOKAHEAD - 1 + TP_DELAY;
/// The blocks the oversampling is computed by (before the limiting proper)
const TP_BLOCK: usize = 256;
/// The values between samples, taken that much larger (+0.03 dB)
const TP_MARGIN: f32 = 1.0035;
/// The master limiter's defaults: its ceiling (dBTP: true peak, see
/// Limiter) and release
pub const LIMITER_CEILING_DB: f32 = -1.0;
pub const LIMITER_RELEASE_MS: f32 = 50.0;

/// The master limiter's settings (the mix track's last effect)
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct LimiterConfig {
    /// Bypassed (false): no gain reduction, only the delay (unchanged,
    /// so that the sound does not jump)
    pub enabled: bool,
    pub ceiling_db: f32,
    pub release_ms: f32,
}

impl Default for LimiterConfig {
    fn default() -> Self {
        LimiterConfig { enabled: true, ceiling_db: LIMITER_CEILING_DB,
                        release_ms: LIMITER_RELEASE_MS }
    }
}

/// Clip the output at full scale, as its conversion to integers does
/// (the export's, or the audio server's for playback): returns how many
/// frames went beyond it
pub fn clip_output(l: &mut [f32], r: &mut [f32]) -> u64 {
    let mut clipped = 0;
    for (a, b) in l.iter_mut().zip(r.iter_mut()) {
        if a.abs() > 1.0 || b.abs() > 1.0 {
            clipped += 1;
            *a = a.clamp(-1.0, 1.0);
            *b = b.clamp(-1.0, 1.0);
        }
    }
    clipped
}

/// The release's one-pole coefficient: about 63% of the way back to unity
/// gain in `ms`
fn release_coefficient(ms: f32, rate: u32) -> f64 {
    1.0 - (-1.0 / (ms as f64 / 1000.0 * rate as f64)).exp()
}

impl Limiter {
    pub fn new(sample_rate: u32, thr: f32) -> Self {
        let la = LIMITER_LOOKAHEAD;
        Limiter {
            thr,
            oversampling: by_tap(oversampling_filter()).map(|t| t.map(|h| h as f32)),
            ext: [vec![0.0; TAPS - 1 + TP_BLOCK], vec![0.0; TAPS - 1 + TP_BLOCK]],
            between: vec![0.0; TP_BLOCK],
            acc: vec![0.0; TP_BLOCK],
            prev_between: 0.0,
            pre_l: [0.0; TP_DELAY],
            pre_r: [0.0; TP_DELAY],
            pre_pos: 0,
            enabled: true,
            rate: sample_rate,
            release: release_coefficient(LIMITER_RELEASE_MS, sample_rate),
            delay_l: vec![0.0; la - 1],
            delay_r: vec![0.0; la - 1],
            dpos: 0,
            need: vec![1.0; la],
            deque: vec![0; la],
            dq_head: 0,
            dq_len: 0,
            t: 0,
            r_prev: 1.0,
            boxbuf: vec![1.0; la],
            box_sum: la as f64,
            bpos: 0,
            min_gain: 1.0,
            clips: 0,
        }
    }

    /// Apply settings (in place: the gain goes on from where it is)
    pub fn configure(&mut self, c: LimiterConfig) {
        self.enabled = c.enabled;
        self.thr = 10f32.powf(c.ceiling_db.min(0.0) / 20.0);
        self.release = release_coefficient(c.release_ms.max(0.1), self.rate);
    }

    /// A limiter with these settings
    pub fn with_config(sample_rate: u32, c: LimiterConfig) -> Self {
        let mut l = Limiter::new(sample_rate, 1.0);
        l.configure(c);
        l
    }

    /// Output delay in samples
    pub fn latency(&self) -> usize {
        LIMITER_LATENCY
    }

    /// Its gain back at 1, exactly (see its release)
    pub fn released(&self) -> bool {
        self.r_prev == 1.0 && self.boxbuf.iter().all(|&g| g == 1.0)
    }

    /// Forget the audio held (the lookahead): the input jumps elsewhere,
    /// what was held is not to be played.  The gain goes on.
    pub fn clear(&mut self) {
        self.delay_l.fill(0.0);
        self.delay_r.fill(0.0);
        for e in self.ext.iter_mut() {
            e.fill(0.0);
        }
        self.prev_between = 0.0;
        self.pre_l = [0.0; TP_DELAY];
        self.pre_r = [0.0; TP_DELAY];
        self.need.fill(1.0);
        self.dq_len = 0;
    }

    pub fn process(&mut self, l: &mut [f32], r: &mut [f32]) {
        let mut at = 0;
        while at < l.len() {
            let m = (l.len() - at).min(TP_BLOCK);
            self.oversample(&l[at..at + m], &r[at..at + m]);
            self.limit(&mut l[at..at + m], &mut r[at..at + m]);
            at += m;
        }
    }

    /// Between the samples, for a block: the largest of the 4 phases of
    /// the oversampled signal, both channels (TP_DELAY samples back),
    /// into self.between (over the block, vectorized: see run_phase; the
    /// limiting proper goes sample by sample)
    fn oversample(&mut self, l: &[f32], r: &[f32]) {
        let m = l.len();
        // A non-finite sample (from a builtin given absurd values) would
        // stick in the gain computation: silence instead
        for (ext, src) in self.ext.iter_mut().zip([l, r]) {
            for (e, &x) in ext[TAPS - 1..TAPS - 1 + m].iter_mut().zip(src) {
                *e = if x.is_finite() { x } else { 0.0 };
            }
        }
        let between = &mut self.between[..m];
        between.fill(0.0);
        let acc = &mut self.acc[..m];
        for ext in &self.ext {
            for p in 0..PHASES {
                run_phase(&self.oversampling, p, ext, acc);
                for (b, a) in between.iter_mut().zip(acc.iter()) {
                    *b = b.max(a.abs());
                }
            }
        }
    }

    /// The limiting proper, sample by sample, after oversample()
    fn limit(&mut self, l: &mut [f32], r: &mut [f32]) {
        let la = LIMITER_LOOKAHEAD;
        let m = l.len();
        for i in 0..m {
            let (il, ir) = (self.ext[0][TAPS - 1 + i], self.ext[1][TAPS - 1 + i]);
            let between = self.between[i];
            // The sample those values surround (they span about one
            // sample: with the previous step's, both sides of it)
            let (xl, xr) = (self.pre_l[self.pre_pos], self.pre_r[self.pre_pos]);
            self.pre_l[self.pre_pos] = il;
            self.pre_r[self.pre_pos] = ir;
            self.pre_pos = (self.pre_pos + 1) % TP_DELAY;
            // (the values between are credited 0.03 dB more: they also
            // depend on the neighbours' gains, a little higher before a
            // peak, which put the true peak up to 0.015 dB over)
            let peak = xl.abs().max(xr.abs()).max(between.max(self.prev_between) * TP_MARGIN);
            self.prev_between = between;
            // (2 float steps under: the gain's rounding would otherwise
            // put a sample one step past the ceiling, for the safety clip)
            let need = if peak > self.thr && self.enabled {
                self.thr / peak * (1.0 - 2.0 * f32::EPSILON)
            } else {
                1.0
            };
            // Sliding minimum of the needed gain over the last LA samples:
            // the head leaves the window first (the deque holds at most LA)
            let t = self.t;
            if self.dq_len > 0 && self.deque[self.dq_head] + la as u64 <= t {
                self.dq_head = (self.dq_head + 1) % la;
                self.dq_len -= 1;
            }
            self.need[(t % la as u64) as usize] = need;
            while self.dq_len > 0 {
                let back = self.deque[(self.dq_head + self.dq_len - 1) % la];
                if self.need[(back % la as u64) as usize] >= need {
                    self.dq_len -= 1;
                } else {
                    break;
                }
            }
            self.deque[(self.dq_head + self.dq_len) % la] = t;
            self.dq_len += 1;
            let held = self.need[(self.deque[self.dq_head] % la as u64) as usize];
            self.t += 1;
            // Release towards 1, never above the held minimum (in f64: near
            // 1 the step is below float32 resolution and would get stuck)
            let mut rel = self.r_prev + (1.0 - self.r_prev) * self.release;
            if rel > 0.99999 {
                // Back to exactly unity: quiet passages pass untouched
                rel = 1.0;
            }
            let rel = rel.min(held as f64);
            self.r_prev = rel;
            // Box average over LA values
            self.box_sum += rel - self.boxbuf[self.bpos];
            self.boxbuf[self.bpos] = rel;
            self.bpos = (self.bpos + 1) % la;
            let mut g = (self.box_sum / la as f64) as f32;
            if self.bpos == 0 {
                // Avoid drift of the running sum
                self.box_sum = self.boxbuf.iter().sum();
                g = (self.box_sum / la as f64) as f32;
            }
            // Delay the audio by LA - 1 samples
            let (dl, dr) = (self.delay_l[self.dpos], self.delay_r[self.dpos]);
            self.delay_l[self.dpos] = xl;
            self.delay_r[self.dpos] = xr;
            self.dpos = (self.dpos + 1) % (la - 1);
            self.min_gain = self.min_gain.min(g);
            let (mut ol, mut or) = (dl * g, dr * g);
            // The safety clip, at the ceiling (bypassed: none; what goes
            // beyond full scale is clipped where it becomes integers, see
            // clip_output and the export)
            let thr = self.thr;
            if self.enabled && (ol.abs() > thr || or.abs() > thr) {
                self.clips += 1;
                ol = ol.clamp(-thr, thr);
                or = or.clamp(-thr, thr);
            }
            l[i] = ol;
            r[i] = or;
        }
        // (the block's last TAPS - 1 samples: the next block's history)
        for ext in self.ext.iter_mut() {
            ext.copy_within(m..m + TAPS - 1, 0);
        }
    }
}

/// A sound as the closest sine of `step` turns a frame (least squares): its
/// amplitude, and the RMS level of what is left (noise, distortion, aliases)
#[cfg(test)]
pub(crate) fn sine_in(sound: &[f32], step: f64) -> (f64, f64) {
    let wave = |i: usize| (std::f64::consts::TAU * step * i as f64).sin_cos();
    let (mut ss, mut cc, mut sc, mut xs, mut xc) = (0.0, 0.0, 0.0, 0.0, 0.0);
    for (i, &x) in sound.iter().enumerate() {
        let ((s, c), x) = (wave(i), x as f64);
        ss += s * s;
        cc += c * c;
        sc += s * c;
        xs += x * s;
        xc += x * c;
    }
    let det = ss * cc - sc * sc;
    let (a, b) = ((xs * cc - xc * sc) / det, (xc * ss - xs * sc) / det);
    let rest = sound.iter().enumerate().map(|(i, &x)| {
        let (s, c) = wave(i);
        (x as f64 - a * s - b * c).powi(2)
    }).sum::<f64>();
    (a.hypot(b), (rest / sound.len() as f64).sqrt())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dot_adds_every_product() {
        for n in [0, 1, 15, 16, 17, 100, 256] {
            let a: Vec<f32> = (0..n).map(|i| i as f32).collect();
            let want: usize = (0..n).map(|i| i * (n - i)).sum();
            let b: Vec<f32> = (0..n).map(|i| (n - i) as f32).collect();
            assert_eq!(dot(&a, &b), want as f32);
        }
    }

    #[test]
    fn the_peak_is_the_largest_absolute_value() {
        let mut x: Vec<f32> = (0..100).map(|i| ((i * 37) % 100) as f32 / -200.0).collect();
        assert_eq!(peak(&x), 0.495);
        x[99] = 0.75;
        assert_eq!(peak(&x), 0.75);
        x[3] = -2.0;
        assert_eq!(peak(&x), 2.0);
        // (a NaN of either sign: the others' peak)
        (x[50], x[51]) = (f32::NAN, -f32::NAN);
        assert_eq!(peak(&x), 2.0);
        x[7] = f32::NEG_INFINITY;
        assert_eq!(peak(&x), f32::INFINITY);
        for none in [&[][..], &[0.0, -0.0], &[f32::NAN]] {
            assert_eq!(peak(none).to_bits(), 0);
        }
    }

    #[test]
    fn silence_is_told_wherever_a_sound_is() {
        for n in 0..70 {
            let mut s = vec![0.0f32; n];
            s.iter_mut().step_by(3).for_each(|v| *v = -0.0);
            assert!(silent(&s) && below(&s, 1e-7));
            for i in 0..n {
                for (v, low) in [(1e-40, true), (-9e-8, true), (1e-7, false), (-0.5, false),
                                 (f32::NAN, false), (f32::NEG_INFINITY, false)] {
                    let was = std::mem::replace(&mut s[i], v);
                    assert!(!silent(&s), "{v} at {i} of {n}");
                    assert_eq!(below(&s, 1e-7), low, "{v} at {i} of {n}");
                    s[i] = was;
                }
            }
        }
    }

    #[test]
    fn pan_law_matches_ecasound() {
        assert_eq!(pan_gains(50.0), (1.0, 1.0));
        assert_eq!(pan_gains(0.0), (1.0, 0.0));
        assert_eq!(pan_gains(100.0), (0.0, 1.0));
        assert_eq!(pan_gains(25.0), (1.0, 0.5));
        assert_eq!(pan_gains(75.0), (0.5, 1.0));
    }

    #[test]
    fn mix_track_mono_and_stereo() {
        let mono = [1.0f32, -2.0, 0.5];
        let (mut l, mut r) = ([0f32; 3], [0f32; 3]);
        let peak = mix_track(&[&mono], 2.0, 2.0, pan_gains(25.0), &mut l, &mut r, true);
        assert_eq!(l, [2.0, -4.0, 1.0]);
        assert_eq!(r, [1.0, -2.0, 0.5]);
        assert_eq!(peak, 4.0);
        let (sl, sr) = ([1.0f32, 1.0, 1.0], [3.0f32, 3.0, 3.0]);
        let (mut l, mut r) = ([0f32; 3], [0f32; 3]);
        mix_track(&[&sl, &sr], 1.0, 1.0, pan_gains(75.0), &mut l, &mut r, true);
        assert_eq!(l, [0.5, 0.5, 0.5]);
        assert_eq!(r, [3.0, 3.0, 3.0]);
        // Muted: nothing added, peak still measured
        let (mut l, mut r) = ([0f32; 3], [0f32; 3]);
        let peak = mix_track(&[&mono], 1.0, 1.0, (1.0, 1.0), &mut l, &mut r, false);
        assert_eq!((l, peak), ([0.0; 3], 2.0));
    }

    #[test]
    fn limiter_never_overshoots_and_is_transparent_below_threshold() {
        let sr = 48000;
        let mut lim = Limiter::new(sr, 1.0);
        let n = 96000;
        // Quiet sine, then loud bursts, then quiet again
        let sig: Vec<f32> = (0..n).map(|i| {
            let s = (i as f32 * 0.05).sin();
            let a = if (10000..12000).contains(&i) || (20000..20005).contains(&i) { 4.0 } else { 0.5 };
            s * a
        }).collect();
        let mut l = sig.clone();
        let mut r: Vec<f32> = sig.iter().map(|v| -v).collect();
        for (cl, cr) in l.chunks_mut(256).zip(r.chunks_mut(256)) {
            lim.process(cl, cr);
        }
        assert!(l.iter().chain(&r).all(|v| v.abs() <= 1.0));
        assert_eq!(lim.clips, 0, "the gain alone must keep the peaks in");
        // Delayed by LA - 1, untouched where quiet
        let d = lim.latency();
        for i in 1000..9000 {
            assert_eq!(l[i + d], sig[i]);
        }
        assert!(lim.min_gain < 0.3);
        // Released back to unity a while after the bursts
        for i in 60000..n - d {
            assert!((l[i + d] - sig[i]).abs() < 1e-6, "at {i}: {} vs {}, gain {}", l[i + d], sig[i], lim.r_prev);
        }
    }

    #[test]
    fn limiter_keeps_the_true_peak_under_its_ceiling() {
        // A sine at a quarter of the rate, its samples 45 degrees off its
        // tops: they stay at 0.71 of its peak.  Swelling up to a peak of
        // 1.2 (+1.6 dBTP) while no sample reaches -1 dBFS, with a short
        // burst of another sound on top
        let sr = 48000;
        let mut lim = Limiter::with_config(sr, LimiterConfig { ceiling_db: -1.0, ..Default::default() });
        let n = 96000;
        let sig: Vec<f32> = (0..n).map(|i| {
            let swell = 0.3 + 0.9 * (std::f32::consts::PI * i as f32 / n as f32).sin();
            let s = swell * (std::f32::consts::FRAC_PI_2 * i as f32 + std::f32::consts::FRAC_PI_4).sin();
            if (50000..50300).contains(&i) { s + 0.3 * (i as f32 * 0.7).sin() } else { s }
        }).collect();
        // (no sample reaches the ceiling before the burst: a sample-peak
        // limiter would let all that through)
        assert!(sig[..50000].iter().all(|v| v.abs() < 0.89));
        let mut l = sig.clone();
        let mut r = sig.clone();
        for (cl, cr) in l.chunks_mut(256).zip(r.chunks_mut(256)) {
            lim.process(cl, cr);
        }
        let mut before = crate::loudness::Meter::new(sr);
        before.process(&sig, &sig);
        assert!(before.result().true_peak.unwrap() > 1.0);
        let mut after = crate::loudness::Meter::new(sr);
        after.process(&l, &r);
        let tp = after.result().true_peak.unwrap();
        assert!(tp <= -1.0 + 0.05, "true peak {tp:.2} dBTP");
        assert!(tp > -1.5, "limited more than needed: {tp:.2} dBTP");
        // Quiet at first: untouched (delayed)
        let d = lim.latency();
        for i in 1000..3000 {
            assert_eq!(l[i + d], sig[i]);
        }
    }

    #[test]
    fn limiter_follows_a_decaying_peak_without_clipping() {
        // Needs rising sample after sample (a decay): the window minimum
        // must leave the deque in order
        let mut lim = Limiter::new(48000, 1.0);
        let n = 20000;
        let sig: Vec<f32> = (0..n).map(|i| {
            let decay = 4.0 * (-(i as f32) / 3000.0).exp() + 0.2;
            decay * (i as f32 * 0.003).sin().signum()
        }).collect();
        let (mut l, mut r) = (sig.clone(), sig.clone());
        for (cl, cr) in l.chunks_mut(256).zip(r.chunks_mut(256)) {
            lim.process(cl, cr);
        }
        assert_eq!(lim.clips, 0);
        assert!(l.iter().all(|v| v.abs() <= 1.0));
    }

    #[test]
    fn limiter_turns_non_finite_samples_into_silence() {
        let mut lim = Limiter::new(48000, 1.0);
        let mut l = vec![0.5f32; 512];
        let mut r = vec![0.5f32; 512];
        l[10] = f32::NAN;
        r[20] = f32::INFINITY;
        lim.process(&mut l, &mut r);
        assert!(l.iter().chain(&r).all(|v| v.is_finite()));
        assert_eq!(lim.min_gain, 1.0);
    }
}

