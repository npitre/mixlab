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

use std::sync::{Arc, Mutex, PoisonError, Weak};

use crate::dsp::dot;
use crate::error::Result;
use crate::source::Source;

/// Half the filter length in input frames when upsampling
const HALF_TAPS: usize = 128;
/// Kaiser window shape: more than 120 dB of stopband attenuation
const BETA: f64 = 13.0;
/// A ratio with more phases than this takes the coefficients of
/// INTERPOLATED phases, and goes in a straight line from one to the next
const MAX_PHASES: u64 = 4096;
const INTERPOLATED: u64 = 2048;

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
    /// For a ratio out/in of l/m
    fn new(l: u64, m: u64) -> Self {
        let ratio = (l as f64 / m as f64).min(1.0);
        // (a multiple of 8: 16 coefficients at a time, none left over)
        let half = ((HALF_TAPS as f64 / ratio).ceil() as usize).next_multiple_of(8);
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

/// The coefficients for a ratio (out, in: L, M)
struct Table {
    ratio: (u64, u64),
    kernel: Kernel,
    /// The phases it has: L, or INTERPOLATED
    phases: u64,
    /// coef[phase * taps + k], from phase 0 to `phases` (the next input
    /// frame) included, each phase normalized to unity gain
    coef: Vec<f32>,
}

/// The tables in use: the tracks at one rate share one
static TABLES: Mutex<Vec<Weak<Table>>> = Mutex::new(Vec::new());

impl Table {
    fn new(l: u64, m: u64) -> Self {
        let kernel = Kernel::new(l, m);
        let taps = 2 * kernel.half;
        let phases = if l <= MAX_PHASES { l } else { INTERPOLATED };
        let mut coef = vec![0f32; (phases as usize + 1) * taps];
        // The filter is symmetric: the last phases are the first ones
        // backward
        for phase in 0..=phases as usize / 2 {
            let frac = phase as f64 / phases as f64;
            let vals: Vec<f64> = (0..taps)
                .map(|k| kernel.eval(frac + kernel.half as f64 - 1.0 - k as f64))
                .collect();
            let sum: f64 = vals.iter().sum();
            let mirror = phases as usize - phase;
            for (k, v) in vals.iter().enumerate() {
                let c = (v / sum) as f32;
                coef[phase * taps + k] = c;
                coef[mirror * taps + taps - 1 - k] = c;
            }
        }
        Table { ratio: (l, m), kernel, phases, coef }
    }

    /// The table for a ratio, made if no track has it
    fn shared(l: u64, m: u64) -> Arc<Table> {
        // (made with the lock held: tracks opened together wait for it
        // rather than each make its own)
        let mut tables = TABLES.lock().unwrap_or_else(PoisonError::into_inner);
        tables.retain(|t| t.strong_count() > 0);
        if let Some(t) = tables.iter().filter_map(Weak::upgrade).find(|t| t.ratio == (l, m)) {
            return t;
        }
        let table = Arc::new(Table::new(l, m));
        tables.push(Arc::downgrade(&table));
        table
    }

    fn row(&self, phase: usize) -> &[f32] {
        let taps = 2 * self.kernel.half;
        &self.coef[phase * taps..(phase + 1) * taps]
    }
}

/// Rate converter from in_rate to out_rate
pub struct Resampler {
    l: u64,
    m: u64,
    table: Arc<Table>,
}

impl Resampler {
    pub fn new(in_rate: u32, out_rate: u32) -> Self {
        let g = gcd(in_rate as u64, out_rate as u64);
        let (l, m) = (out_rate as u64 / g, in_rate as u64 / g);
        Resampler { l, m, table: Table::shared(l, m) }
    }

    pub fn taps(&self) -> usize {
        2 * self.table.kernel.half
    }

    /// Input frame of the first tap of output frame o
    pub fn first_input(&self, o: u64) -> i64 {
        ((o * self.m) / self.l) as i64 - self.table.kernel.half as i64 + 1
    }

    /// Number of output frames for in_frames input frames
    pub fn output_frames(&self, in_frames: u64) -> u64 {
        in_frames * self.l / self.m
    }

    /// Compute output frame o from the input frames starting at
    /// first_input(o) (taps() of them)
    #[inline]
    pub fn compute(&self, o: u64, input: &[f32]) -> f32 {
        let input = &input[..self.taps()];
        // Where it is among the table's phases (on one, unless they are
        // interpolated)
        let at = (o * self.m) % self.l * self.table.phases;
        let (phase, rest) = ((at / self.l) as usize, at % self.l);
        let x = dot(self.table.row(phase), input);
        if rest == 0 {
            return x;
        }
        let next = dot(self.table.row(phase + 1), input);
        x + (next - x) * (rest as f64 / self.l as f64) as f32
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

    /// Direct evaluation of the kernel in f64
    fn reference(rs: &Resampler, f: fn(usize, u64) -> f32, in_frames: u64, o: u64) -> f64 {
        let x = o as f64 * rs.m as f64 / rs.l as f64;
        let first = rs.first_input(o);
        let mut sum = 0.0;
        let mut norm = 0.0;
        for k in 0..rs.taps() as i64 {
            let j = first + k;
            let c = rs.table.kernel.eval(x - j as f64);
            norm += c;
            if j >= 0 && (j as u64) < in_frames {
                sum += c * f(0, j as u64) as f64;
            }
        }
        sum / norm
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

    /// A sine of frequency `freq` resampled: its level, and that of all
    /// that comes with it (noise, aliases), in dB below the sine it should be
    fn sine(fin: u32, fout: u32, freq: f64) -> (f64, f64) {
        let turn = 2.0 * std::f64::consts::PI * freq;
        let f: Box<dyn Fn(u64) -> f32 + Send> =
            Box::new(move |n| ((turn * n as f64 / fin as f64).sin() * 0.5) as f32);
        let mut s = ResampledSource::new(
            Box::new(ClosureSource { f, frames: fin as u64, rate: fin, pos: 0 }), fout);
        let total = s.frames() as usize;
        let out = read_all(&mut s, 0, total);
        // (without the edges)
        let (level, rest) = crate::dsp::sine_in(&out[0][2000..total - 2000], freq / fout as f64);
        let db = |x: f64, full: f64| 20.0 * (x / full).log10();
        (db(level, 0.5), db(rest, 0.5 / 2f64.sqrt()))
    }

    #[test]
    fn passband_flat_and_clean() {
        // (44056 Hz: the interpolated phases)
        for (fin, fout) in [(44100, 48000), (48000, 44100), (96000, 48000), (44056, 48000)] {
            for f in [100.0, 997.0, 10007.0, 18013.0, 20011.0] {
                let (level, rest) = sine(fin, fout, f);
                assert!(level.abs() < 0.001, "{fin}->{fout}, {f} Hz: {level} dB");
                assert!(rest < -125.0, "{fin}->{fout}, {f} Hz: the rest at {rest} dB");
            }
        }
    }

    #[test]
    fn stopband_rejected() {
        // Above the new Nyquist frequency: removed, not folded back
        for (fin, fout, freqs) in [(48000, 44100, [22057.0, 22157.0, 22507.0, 23507.0]),
                                   (96000, 48000, [24007.0, 24107.0, 30011.0, 47011.0])] {
            for f in freqs {
                // (nothing at `f` itself can come out: all is in the rest)
                let (level, rest) = sine(fin, fout, f);
                assert!(level < -120.0 && rest < -120.0,
                        "{fin}->{fout}, {f} Hz aliased at {level}, {rest} dB");
            }
        }
    }

    #[test]
    fn tracks_at_one_rate_share_a_table() {
        // (a ratio no other test has)
        let (a, b) = (Resampler::new(22050, 32000), Resampler::new(22050, 32000));
        assert!(Arc::ptr_eq(&a.table, &b.table));
        let other = Resampler::new(32000, 22050);
        assert!(!Arc::ptr_eq(&a.table, &other.table));
        let gone = Arc::downgrade(&a.table);
        drop((a, b));
        assert!(gone.upgrade().is_none());
    }
}
