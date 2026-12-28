// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Loudness and true peak of the exported mix (ITU-R BS.1770-4, as EBU
//! R128 and the streaming services use them)
//!
//! - Integrated loudness (LUFS): the channels K-weighted (a high shelf
//!   for the head's effect, then a highpass), their mean square over
//!   400 ms blocks every 100 ms; blocks below -70 LUFS are left out, then
//!   those more than 10 LU below the loudness of the rest.
//!   A mono file has one channel to sum: it reads 3 dB lower than the
//!   same sound on both sides, here as with any other meter.
//! - True peak (dBTP): the peak of the signal between its samples too,
//!   found by oversampling it 4 times (what a later conversion, to MP3 or
//!   to an analog output, can reach).
//! - Sample peak (dBFS): the largest sample.
//!
//! The filters' coefficients are computed for any rate from their analog
//! prototypes, as libebur128 does.  Checked against ffmpeg's ebur128
//! filter (tests/export.rs).

use std::f64::consts::PI;

/// Taps of the 4x oversampling filter, per phase
pub(crate) const TAPS: usize = 16;
pub(crate) const PHASES: usize = 4;
/// The blocks a meter oversamples by
const BLOCK: usize = 256;

#[derive(Clone, Copy, Default)]
struct Biquad {
    b: [f64; 3],
    a: [f64; 2],
    z: [f64; 2],
}

impl Biquad {
    fn run(&mut self, x: f64) -> f64 {
        let y = self.b[0] * x + self.z[0];
        self.z[0] = self.b[1] * x - self.a[0] * y + self.z[1];
        self.z[1] = self.b[2] * x - self.a[1] * y;
        y
    }
}

/// The K-weighting filters for a rate: (high shelf, highpass)
fn k_weighting(rate: u32) -> (Biquad, Biquad) {
    let rate = rate as f64;
    let (f0, g, q) = (1681.974450955533, 3.999843853973347, 0.7071752369554196);
    let k = (PI * f0 / rate).tan();
    let vh = 10f64.powf(g / 20.0);
    let vb = vh.powf(0.4996667741545416);
    let a0 = 1.0 + k / q + k * k;
    let shelf = Biquad {
        b: [(vh + vb * k / q + k * k) / a0, 2.0 * (k * k - vh) / a0,
            (vh - vb * k / q + k * k) / a0],
        a: [2.0 * (k * k - 1.0) / a0, (1.0 - k / q + k * k) / a0],
        z: [0.0; 2],
    };
    let (f0, q) = (38.13547087602444, 0.5003270373238773);
    let k = (PI * f0 / rate).tan();
    let a0 = 1.0 + k / q + k * k;
    let highpass = Biquad {
        b: [1.0, -2.0, 1.0],
        a: [2.0 * (k * k - 1.0) / a0, (1.0 - k / q + k * k) / a0],
        z: [0.0; 2],
    };
    (shelf, highpass)
}

/// The 4x oversampling filter: a Kaiser-windowed sinc cut a little below
/// the original Nyquist frequency, each phase normalized to unity gain
pub(crate) fn oversampling_filter() -> [[f64; TAPS]; PHASES] {
    let n = TAPS * PHASES;
    let cutoff = 0.5 / PHASES as f64 * 0.95;
    let beta = 8.0;
    let bessel_i0 = |x: f64| {
        let (mut sum, mut term, mut k) = (1.0, 1.0, 1.0);
        while term > 1e-12 * sum {
            term *= (x / (2.0 * k)).powi(2);
            sum += term;
            k += 1.0;
        }
        sum
    };
    let mut h = [[0.0; TAPS]; PHASES];
    let mid = (n - 1) as f64 / 2.0;
    for i in 0..n {
        let t = i as f64 - mid;
        let sinc = if t == 0.0 { 1.0 } else { (2.0 * PI * cutoff * t).sin() / (PI * t) / (2.0 * cutoff) };
        let r = t / mid;
        let w = bessel_i0(beta * (1.0 - r * r).max(0.0).sqrt()) / bessel_i0(beta);
        h[i % PHASES][i / PHASES] = sinc * w;
    }
    for phase in h.iter_mut() {
        let sum: f64 = phase.iter().sum();
        for v in phase.iter_mut() {
            *v /= sum;
        }
    }
    h
}

/// The filter by tap, the oldest sample's first, each the 4 phases'
pub(crate) fn by_tap(phases: [[f64; TAPS]; PHASES]) -> [[f64; PHASES]; TAPS] {
    let mut t = [[0.0; PHASES]; TAPS];
    for (p, phase) in phases.iter().enumerate() {
        for (k, &h) in phase.iter().enumerate() {
            t[TAPS - 1 - k][p] = h;
        }
    }
    t
}

/// A phase of the filter (`by_tap`, in f32 or f64) over a block, into
/// `sums`; `ext`: the TAPS - 1 samples before the block, then the block.
/// 4 taps at a time over the whole block, which the compiler vectorizes
/// (added in the taps' order: the sums are those of a filter run sample by
/// sample, to the last bit)
#[inline]
pub(crate) fn run_phase<T>(filter: &[[T; PHASES]; TAPS], p: usize, ext: &[T], sums: &mut [T])
where T: Copy + Default + std::ops::Add<Output = T> + std::ops::Mul<Output = T> {
    let n = sums.len();
    sums.fill(T::default());
    for (k, taps) in filter.chunks_exact(4).enumerate() {
        let h = [taps[0][p], taps[1][p], taps[2][p], taps[3][p]];
        let x = |tap: usize| &ext[4 * k + tap..][..n];
        for ((((s, &a), &b), &c), &d) in sums.iter_mut().zip(x(0)).zip(x(1)).zip(x(2)).zip(x(3)) {
            *s = *s + h[0] * a + h[1] * b + h[2] * c + h[3] * d;
        }
    }
}

/// What was measured (dB values: None for silence)
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct Loudness {
    /// Integrated loudness, LUFS
    pub integrated: Option<f64>,
    /// True peak, dBTP
    pub true_peak: Option<f64>,
    /// Sample peak, dBFS
    pub sample_peak: Option<f64>,
}

/// Measures a signal given chunk by chunk, stereo unless made mono
pub struct Meter {
    channels: usize,
    filters: [(Biquad, Biquad); 2],
    /// 100 ms: frames, frames so far, and the sum of squares so far (both
    /// channels, K-weighted)
    step: usize,
    filled: usize,
    acc: f64,
    /// Each 100 ms's sum of squares
    steps: Vec<f64>,
    /// The oversampling filter, by tap (oldest sample's first): the 4
    /// phases' coefficients
    oversampling: [[f64; PHASES]; TAPS],
    /// Per channel, for oversampling: the last TAPS - 1 samples, then the
    /// block being measured
    ext: [Vec<f64>; 2],
    /// A phase's sums over the block
    sums: Vec<f64>,
    /// The samples taken as they are, beyond full scale too (a format
    /// keeping floats: see keeping_overs), not clipped at it
    overs: bool,
    true_peak: f64,
    sample_peak: f64,
}

fn db(x: f64) -> Option<f64> {
    (x > 0.0).then(|| 20.0 * x.log10())
}

impl Meter {
    pub fn new(rate: u32) -> Self {
        let k = k_weighting(rate);
        Meter { channels: 2, filters: [k, k], step: (rate as usize).div_ceil(10), filled: 0, acc: 0.0,
                steps: Vec::new(), oversampling: by_tap(oversampling_filter()),
                ext: [vec![0.0; TAPS - 1 + BLOCK], vec![0.0; TAPS - 1 + BLOCK]],
                sums: vec![0.0; BLOCK], true_peak: 0.0, sample_peak: 0.0, overs: false }
    }

    /// Measuring for a format that keeps what is beyond full scale (32-bit
    /// float WAV, MP3, Opus): the samples as they are, peaks over 0 dBFS
    /// included
    pub fn keeping_overs(mut self) -> Self {
        self.overs = true;
        self
    }

    /// Measuring a file of that many channels (1: the left one alone)
    pub fn with_channels(mut self, channels: usize) -> Self {
        self.channels = channels;
        self
    }

    /// Measure frames, as converted to integers: clipped at full scale
    /// (unless keeping_overs)
    pub fn process(&mut self, l: &[f32], r: &[f32]) {
        for (l, r) in l.chunks(BLOCK).zip(r.chunks(BLOCK)) {
            self.measure(l, r);
            self.oversample(l.len());
        }
    }

    /// The loudness and the sample peak of a block, put in self.ext
    fn measure(&mut self, l: &[f32], r: &[f32]) {
        for (i, (&a, &b)) in l.iter().zip(r).enumerate() {
            let mut sq = 0.0;
            for (c, x) in [a, b].into_iter().take(self.channels).enumerate() {
                let x = if self.overs { x as f64 } else { x.clamp(-1.0, 1.0) as f64 };
                let (shelf, highpass) = &mut self.filters[c];
                let y = highpass.run(shelf.run(x));
                sq += y * y;
                self.sample_peak = self.sample_peak.max(x.abs());
                self.ext[c][TAPS - 1 + i] = x;
            }
            self.acc += sq;
            self.filled += 1;
            if self.filled == self.step {
                self.steps.push(self.acc);
                self.acc = 0.0;
                self.filled = 0;
            }
        }
    }

    /// Between the n samples of self.ext: the largest of the 4 phases of
    /// the oversampled signal
    fn oversample(&mut self, n: usize) {
        let sums = &mut self.sums[..n];
        for ext in self.ext.iter_mut().take(self.channels) {
            for p in 0..PHASES {
                run_phase(&self.oversampling, p, ext, sums);
                // (8 maxima side by side, compared by hand: f64::max would
                // not be vectorized; a NaN does not count)
                let mut most = [0f64; 8];
                for group in sums.chunks(8) {
                    for (m, s) in most.iter_mut().zip(group) {
                        *m = if s.abs() > *m { s.abs() } else { *m };
                    }
                }
                self.true_peak = most.into_iter().fold(self.true_peak, f64::max);
            }
            ext.copy_within(n..n + TAPS - 1, 0);
        }
    }

    pub fn result(&self) -> Loudness {
        // 400 ms blocks every 100 ms: their mean square (the channels' added)
        let blocks: Vec<f64> = self.steps.windows(4)
            .map(|w| w.iter().sum::<f64>() / (4 * self.step) as f64)
            .collect();
        let lufs = |z: f64| -0.691 + 10.0 * z.log10();
        let mean = |v: &[f64]| (!v.is_empty()).then(|| v.iter().sum::<f64>() / v.len() as f64);
        let gated: Vec<f64> = blocks.iter().copied().filter(|&z| z > 0.0 && lufs(z) > -70.0)
            .collect();
        let integrated = mean(&gated).and_then(|z| {
            let relative = lufs(z) - 10.0;
            let kept: Vec<f64> = gated.iter().copied().filter(|&z| lufs(z) > relative).collect();
            mean(&kept).map(lufs)
        });
        // (a true peak below the sample peak: the filter's ripple)
        Loudness { integrated, true_peak: db(self.true_peak.max(self.sample_peak)),
                   sample_peak: db(self.sample_peak) }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sine(freq: f64, amplitude: f64, phase: f64, seconds: f64) -> Vec<f32> {
        (0..(48000.0 * seconds) as usize)
            .map(|n| (amplitude * (2.0 * PI * freq * n as f64 / 48000.0 + phase).sin()) as f32)
            .collect()
    }

    #[test]
    fn a_1khz_sine_reads_its_level() {
        // EBU Tech 3341, case 1 and 2: 1 kHz stereo at -23 and -33 dBFS
        for level in [-23.0, -33.0] {
            let x = sine(1000.0, 10f64.powf(level / 20.0), 0.0, 20.0);
            let mut m = Meter::new(48000);
            m.process(&x, &x);
            let lufs = m.result().integrated.unwrap();
            assert!((lufs - level).abs() < 0.1, "{level} dBFS: {lufs} LUFS");
        }
    }

    #[test]
    fn the_blocks_given_do_not_matter() {
        // (the filter written plainly, sample by sample, tells the peak)
        let x: Vec<f32> = (0..5000u32)
            .map(|i| (i.wrapping_mul(2654435761) >> 8) as f32 / 1.4e7 - 0.6).collect();
        let y: Vec<f32> = x.iter().rev().map(|v| v * 0.7).collect();
        let peak = |x: &[f32]| {
            let x: Vec<f64> = [0.0; TAPS - 1].into_iter().chain(x.iter().map(|&v| v as f64))
                .collect();
            let taps = by_tap(oversampling_filter());
            x.windows(TAPS).flat_map(|w| (0..PHASES).map(move |p| {
                taps.iter().zip(w).fold(0.0, |s, (t, x)| s + t[p] * x).abs()
            })).fold(0.0, f64::max)
        };
        for channels in [1, 2] {
            let mut whole = Meter::new(48000).with_channels(channels);
            whole.process(&x, &y);
            assert_eq!(whole.true_peak, if channels == 2 { peak(&x).max(peak(&y)) } else { peak(&x) });
            for n in [1, 7, 256, 300] {
                let mut m = Meter::new(48000).with_channels(channels);
                for (l, r) in x.chunks(n).zip(y.chunks(n)) {
                    m.process(l, r);
                }
                assert_eq!((m.true_peak, m.sample_peak, m.acc, &m.steps),
                           (whole.true_peak, whole.sample_peak, whole.acc, &whole.steps), "{n}");
            }
        }
    }

    #[test]
    fn the_gates_leave_silence_and_quiet_parts_out() {
        // 10 s at -20, 10 s of silence: as 10 s at -20; with -50 instead
        // of silence (more than 10 LU below): the same
        let loud = sine(1000.0, 0.1, 0.0, 10.0);
        for quiet in [0.0, 10f64.powf(-50.0 / 20.0)] {
            let x: Vec<f32> = loud.iter().copied()
                .chain(sine(1000.0, quiet, 0.0, 10.0)).collect();
            let mut m = Meter::new(48000);
            m.process(&x, &x);
            let lufs = m.result().integrated.unwrap();
            assert!((lufs + 20.0).abs() < 0.1, "with {quiet}: {lufs}");
        }
        let mut m = Meter::new(48000);
        m.process(&[0.0; 48000], &[0.0; 48000]);
        assert_eq!(m.result(), Loudness::default());
    }

    #[test]
    fn the_true_peak_is_found_between_samples() {
        // A quarter of the rate, 45 degrees off: every sample at 0.707 of
        // the sine's peak (3 dB below)
        let x = sine(12000.0, 1.0, PI / 4.0, 1.0);
        let mut m = Meter::new(48000);
        m.process(&x, &x);
        let r = m.result();
        assert!((r.sample_peak.unwrap() + 3.01).abs() < 0.01, "{:?}", r.sample_peak);
        assert!(r.true_peak.unwrap().abs() < 0.3, "{:?}", r.true_peak);
        // A slow sine: the true peak is the sample peak
        let x = sine(100.0, 0.5, 0.0, 1.0);
        let mut m = Meter::new(48000);
        m.process(&x, &x);
        let r = m.result();
        assert!((r.true_peak.unwrap() - r.sample_peak.unwrap()).abs() < 0.05);
    }
}

