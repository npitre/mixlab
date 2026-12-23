// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Sample rate conversion, deterministic and seekable
//!
//! Polyphase windowed sinc.  The ratio out/in = L/M is exact; output frame
//! o sits at input position o*M/L, computed with integers: base index
//! (o*M)/L plus phase (o*M)%L.  Output frame o is the dot product of the
//! input frames around base with the coefficients of its phase, and depends
//! on nothing else: it is the same whether reached by playing or by
//! seeking, on any thread.

use crate::error::Result;
use crate::source::Source;

/// Half the filter length in input frames when upsampling
const HALF_TAPS: usize = 64;
/// Kaiser window shape: about 95 dB of stopband attenuation
const BETA: f64 = 9.5;
/// Above this many phases, use an oversampled table with interpolation
const MAX_PHASES: u64 = 4096;
const OVERSAMPLE: usize = 1024;

fn gcd(a: u64, b: u64) -> u64 {
    if b == 0 { a } else { gcd(b, a % b) }
}

/// Modified Bessel function of the first kind, order 0
fn bessel_i0(x: f64) -> f64 {
    let mut sum = 1.0;
    let mut term = 1.0;
    let q = x * x / 4.0;
    for k in 1..200 {
        term *= q / (k * k) as f64;
        sum += term;
        if term < sum * 1e-17 {
            break;
        }
    }
    sum
}

/// The filter: an ideal lowpass at `cutoff` (cycles per input frame)
/// shaped by a Kaiser window of half-length `half` input frames
#[derive(Clone, Debug)]
pub struct Kernel {
    pub half: usize,
    pub cutoff: f64,
}

impl Kernel {
    pub fn new(in_rate: u32, out_rate: u32) -> Self {
        let ratio = (out_rate as f64 / in_rate as f64).min(1.0);
        let half = (HALF_TAPS as f64 / ratio).ceil() as usize;
        // Transition band width of a Kaiser-windowed filter, in cycles per
        // input frame; the passband ends half of it below the cutoff
        let atten = BETA / 0.1102 + 8.7;
        let transition = (atten - 7.95) / (14.36 * 2.0 * half as f64);
        let cutoff = 0.5 * ratio - transition / 2.0;
        Kernel { half, cutoff }
    }

    /// Kernel value at t input frames from the output position
    pub fn eval(&self, t: f64) -> f64 {
        let h = self.half as f64;
        if t.abs() >= h {
            return 0.0;
        }
        let x = 2.0 * self.cutoff * t;
        let sinc = if x == 0.0 { 1.0 } else {
            (std::f64::consts::PI * x).sin() / (std::f64::consts::PI * x)
        };
        let r = t / h;
        2.0 * self.cutoff * sinc * bessel_i0(BETA * (1.0 - r * r).sqrt()) / bessel_i0(BETA)
    }
}

enum Table {
    /// coef[phase * taps + k], each phase normalized to unity gain
    Exact(Vec<f32>),
    /// Kernel sampled every 1/OVERSAMPLE frame over [-half, half]
    Oversampled(Vec<f32>),
}

/// Rate converter from in_rate to out_rate
pub struct Resampler {
    l: u64,
    m: u64,
    kernel: Kernel,
    table: Table,
}

impl Resampler {
    pub fn new(in_rate: u32, out_rate: u32) -> Self {
        let g = gcd(in_rate as u64, out_rate as u64);
        let (l, m) = (out_rate as u64 / g, in_rate as u64 / g);
        let kernel = Kernel::new(in_rate, out_rate);
        let taps = 2 * kernel.half;
        let table = if l <= MAX_PHASES {
            let mut coef = vec![0f32; l as usize * taps];
            for phase in 0..l as usize {
                let frac = phase as f64 / l as f64;
                let row = &mut coef[phase * taps..(phase + 1) * taps];
                let vals: Vec<f64> = (0..taps)
                    .map(|k| kernel.eval(frac + kernel.half as f64 - 1.0 - k as f64))
                    .collect();
                let sum: f64 = vals.iter().sum();
                for (c, v) in row.iter_mut().zip(&vals) {
                    *c = (v / sum) as f32;
                }
            }
            Table::Exact(coef)
        } else {
            let n = 2 * kernel.half * OVERSAMPLE + 2;
            Table::Oversampled((0..n)
                .map(|i| kernel.eval(i as f64 / OVERSAMPLE as f64 - kernel.half as f64) as f32)
                .collect())
        };
        Resampler { l, m, kernel, table }
    }

    pub fn taps(&self) -> usize {
        2 * self.kernel.half
    }

    /// Input frame of the first tap of output frame o
    pub fn first_input(&self, o: u64) -> i64 {
        ((o * self.m) / self.l) as i64 - self.kernel.half as i64 + 1
    }

    /// Number of output frames for in_frames input frames
    pub fn output_frames(&self, in_frames: u64) -> u64 {
        in_frames * self.l / self.m
    }

    /// Compute output frame o from the input frames starting at
    /// first_input(o) (taps() of them)
    #[inline]
    pub fn compute(&self, o: u64, input: &[f32]) -> f32 {
        let taps = self.taps();
        let phase = ((o * self.m) % self.l) as usize;
        match &self.table {
            Table::Exact(coef) => {
                let row = &coef[phase * taps..(phase + 1) * taps];
                row.iter().zip(&input[..taps]).map(|(c, x)| c * x).sum()
            }
            Table::Oversampled(tab) => {
                // t = frac + half - 1 - k, sampled at (t + half) * OVERSAMPLE
                let mut sum = 0f32;
                for (k, x) in input[..taps].iter().enumerate() {
                    let pos = ((phase as f64 / self.l as f64) + (2 * self.kernel.half - 1 - k) as f64)
                        * OVERSAMPLE as f64;
                    let i = pos as usize;
                    let f = (pos - i as f64) as f32;
                    sum += x * (tab[i] + f * (tab[i + 1] - tab[i]));
                }
                sum
            }
        }
    }
}

/// A source converted to another sample rate
pub struct ResampledSource {
    inner: Box<dyn Source>,
    rs: Resampler,
    out_rate: u32,
    frames: u64,
    pos: u64,
    /// Input frames kept from the previous read, starting at win_start
    win: Vec<Vec<f32>>,
    win_start: i64,
    scratch: Vec<Vec<f32>>,
}

impl ResampledSource {
    pub fn new(inner: Box<dyn Source>, out_rate: u32) -> Self {
        let rs = Resampler::new(inner.sample_rate(), out_rate);
        let frames = rs.output_frames(inner.frames());
        let channels = inner.channels();
        ResampledSource { inner, rs, out_rate, frames, pos: 0,
                          win: vec![Vec::new(); channels], win_start: 0,
                          scratch: vec![Vec::new(); channels] }
    }

    /// Make the window hold input frames [start, end)
    fn fill(&mut self, start: i64, end: i64) -> Result<()> {
        let len = self.win[0].len() as i64;
        if start >= self.win_start && start <= self.win_start + len {
            // Keep the overlap
            let drop = (start - self.win_start) as usize;
            for w in self.win.iter_mut() {
                w.drain(..drop);
            }
        } else {
            for w in self.win.iter_mut() {
                w.clear();
            }
        }
        self.win_start = start;
        let mut next = start + self.win[0].len() as i64;
        if next >= end {
            return Ok(());
        }
        let in_frames = self.inner.frames() as i64;
        // Before the start of the input: zeros
        while next < end && next < 0 {
            for w in self.win.iter_mut() {
                w.push(0.0);
            }
            next += 1;
        }
        let stop = end.min(in_frames);
        if next < stop {
            if self.inner.position() as i64 != next {
                self.inner.seek(next as u64)?;
            }
            let n = (stop - next) as usize;
            for s in self.scratch.iter_mut() {
                s.resize(n, 0.0);
            }
            let mut refs: Vec<&mut [f32]> =
                self.scratch.iter_mut().map(|s| s.as_mut_slice()).collect();
            let got = self.inner.read(&mut refs)?;
            for (w, s) in self.win.iter_mut().zip(&self.scratch) {
                w.extend_from_slice(&s[..got]);
            }
            next += got as i64;
        }
        // Past the end of the input: zeros
        while next < end {
            for w in self.win.iter_mut() {
                w.push(0.0);
            }
            next += 1;
        }
        Ok(())
    }
}

impl Source for ResampledSource {
    fn channels(&self) -> usize {
        self.inner.channels()
    }

    fn sample_rate(&self) -> u32 {
        self.out_rate
    }

    fn frames(&self) -> u64 {
        self.frames
    }

    fn position(&self) -> u64 {
        self.pos
    }

    fn seek(&mut self, frame: u64) -> Result<()> {
        // Input is fetched lazily by the next read
        self.pos = frame.min(self.frames);
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        let n = (out[0].len() as u64).min(self.frames - self.pos) as usize;
        if n == 0 {
            return Ok(0);
        }
        let o0 = self.pos;
        let start = self.rs.first_input(o0);
        let end = self.rs.first_input(o0 + n as u64 - 1) + self.rs.taps() as i64;
        self.fill(start, end)?;
        for (c, o) in out.iter_mut().enumerate() {
            let w = &self.win[c];
            for (i, s) in o[..n].iter_mut().enumerate() {
                let f = o0 + i as u64;
                let off = (self.rs.first_input(f) - start) as usize;
                *s = self.rs.compute(f, &w[off..]);
            }
        }
        self.pos += n as u64;
        Ok(n)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::source::synth::SynthSource;

    fn noise(c: usize, n: u64) -> f32 {
        // Deterministic white-ish noise
        let mut x = n.wrapping_mul(6364136223846793005).wrapping_add(c as u64 * 1442695040888963407);
        x ^= x >> 33;
        x = x.wrapping_mul(0xff51afd7ed558ccd);
        x ^= x >> 33;
        (x as i64 as f64 / i64::MAX as f64 * 0.5) as f32
    }

    fn read_all(s: &mut dyn Source, from: u64, n: usize) -> Vec<Vec<f32>> {
        s.seek(from).unwrap();
        let mut b = vec![vec![0f32; n]; s.channels()];
        let mut r: Vec<&mut [f32]> = b.iter_mut().map(|x| x.as_mut_slice()).collect();
        let got = s.read(&mut r).unwrap();
        b.iter_mut().for_each(|x| x.truncate(got));
        b
    }

    const RATES: [(u32, u32); 6] =
        [(44100, 48000), (48000, 44100), (96000, 48000), (88200, 48000), (32000, 48000),
         (44056, 48000)];

    /// Direct evaluation of the kernel in f64, unnormalized
    fn reference(rs: &Resampler, f: fn(usize, u64) -> f32, in_frames: u64, o: u64) -> f64 {
        let x = o as f64 * rs.m as f64 / rs.l as f64;
        let first = rs.first_input(o);
        let mut sum = 0.0;
        let mut norm = 0.0;
        for k in 0..rs.taps() as i64 {
            let j = first + k;
            let c = rs.kernel.eval(x - j as f64);
            norm += c;
            if j >= 0 && (j as u64) < in_frames {
                sum += c * f(0, j as u64) as f64;
            }
        }
        if rs.l <= MAX_PHASES { sum / norm } else { sum }
    }

    #[test]
    fn matches_reference() {
        for (fin, fout) in RATES {
            let in_frames = 50_000;
            let mut s = ResampledSource::new(
                Box::new(SynthSource::new(1, fin, in_frames, noise)), fout);
            let rs = Resampler::new(fin, fout);
            let out = read_all(&mut s, 0, 40_000);
            for o in (0..out[0].len() as u64).step_by(97) {
                let want = reference(&rs, noise, in_frames, o);
                let got = out[0][o as usize] as f64;
                assert!((got - want).abs() < 2e-6, "{fin}->{fout} frame {o}: {got} vs {want}");
            }
        }
    }

    #[test]
    fn seeking_gives_identical_pages() {
        for (fin, fout) in RATES {
            let mut s = ResampledSource::new(
                Box::new(SynthSource::new(2, fin, 300_000, noise)), fout);
            let total = s.frames();
            let all = read_all(&mut s, 0, total as usize);
            for p in [0u64, 1, 16383, 16384, 100_000, total - 20_000, total - 1] {
                let page = read_all(&mut s, p, 16384);
                for c in 0..2 {
                    assert_eq!(&page[c][..], &all[c][p as usize..p as usize + page[c].len()],
                               "{fin}->{fout} at {p}");
                }
            }
        }
    }

    #[test]
    fn sequential_pages_do_not_seek() {
        let synth = SynthSource::new(1, 44100, 1_000_000, noise);
        let counters = synth.counters.clone();
        let mut s = ResampledSource::new(Box::new(synth), 48000);
        s.seek(16384 * 3).unwrap();
        for _ in 0..10 {
            let mut b = vec![0f32; 16384];
            s.read(&mut [b.as_mut_slice()]).unwrap();
        }
        assert_eq!(counters.seeks.load(std::sync::atomic::Ordering::Relaxed), 1);
    }

    #[test]
    fn lengths() {
        for (fin, fout) in RATES {
            let rs = Resampler::new(fin, fout);
            let s = ResampledSource::new(Box::new(SynthSource::new(1, fin, 123_457, noise)), fout);
            assert_eq!(s.frames(), 123_457 * rs.l / rs.m);
        }
    }

    #[test]
    fn impulses_land_on_time() {
        for (fin, fout) in RATES {
            let rs = Resampler::new(fin, fout);
            // An impulse at an input frame that maps to an exact output frame
            let k = rs.m * 37;
            let f: Box<dyn Fn(u64) -> f32 + Send> = Box::new(move |n| if n == k { 1.0 } else { 0.0 });
            let src = ClosureSource { f, frames: k * 2, rate: fin, pos: 0 };
            let mut s = ResampledSource::new(Box::new(src), fout);
            let total = s.frames() as usize;
            let out = read_all(&mut s, 0, total);
            let peak = out[0].iter().enumerate()
                .max_by(|a, b| a.1.partial_cmp(b.1).unwrap()).unwrap().0 as u64;
            assert_eq!(peak, k * rs.l / rs.m, "{fin}->{fout}");
        }
    }

    struct ClosureSource {
        f: Box<dyn Fn(u64) -> f32 + Send>,
        frames: u64,
        rate: u32,
        pos: u64,
    }

    impl Source for ClosureSource {
        fn channels(&self) -> usize { 1 }
        fn sample_rate(&self) -> u32 { self.rate }
        fn frames(&self) -> u64 { self.frames }
        fn position(&self) -> u64 { self.pos }
        fn seek(&mut self, f: u64) -> Result<()> { self.pos = f; Ok(()) }
        fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
            let n = (out[0].len() as u64).min(self.frames - self.pos) as usize;
            for (i, o) in out[0][..n].iter_mut().enumerate() {
                *o = (self.f)(self.pos + i as u64);
            }
            self.pos += n as u64;
            Ok(n)
        }
    }

    /// Amplitude of a sine of frequency `freq` after resampling, in dB,
    /// measured against the expected output sine
    fn response_db(fin: u32, fout: u32, freq: f64) -> f64 {
        let frames = fin as u64; // one second
        let f: Box<dyn Fn(u64) -> f32 + Send> = Box::new(move |n| {
            (2.0 * std::f64::consts::PI * freq * n as f64 / fin as f64).sin() as f32 * 0.5
        });
        let mut s = ResampledSource::new(Box::new(ClosureSource { f, frames, rate: fin, pos: 0 }), fout);
        let total = s.frames() as usize;
        let out = read_all(&mut s, 0, total);
        // Skip the edges; RMS of the output
        let mid = &out[0][2000..out[0].len() - 2000];
        let rms = (mid.iter().map(|x| (*x as f64).powi(2)).sum::<f64>() / mid.len() as f64).sqrt();
        20.0 * (rms / (0.5 / 2f64.sqrt())).log10()
    }

    #[test]
    fn passband_flat_stopband_rejected() {
        // 44.1 -> 48 kHz: flat up to 19 kHz
        for f in [100.0, 1000.0, 10000.0, 19000.0] {
            let db = response_db(44100, 48000, f);
            assert!(db.abs() < 0.05, "{f} Hz: {db} dB");
        }
        // 48 -> 44.1 kHz: content above the new Nyquist is removed, not
        // folded back
        for f in [100.0, 10000.0, 19000.0] {
            let db = response_db(48000, 44100, f);
            assert!(db.abs() < 0.05, "{f} Hz: {db} dB");
        }
        for f in [23000.0, 23500.0] {
            let db = response_db(48000, 44100, f);
            assert!(db < -90.0, "{f} Hz aliased at {db} dB");
        }
    }
}
