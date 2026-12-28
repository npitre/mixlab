// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! An oscillator: an effect that adds a sound of its own to what it gets
//! (docs/technical/ENVELOPE_SEND_DESIGN.md, The oscillator)
//!
//! Its wave follows the project's timeline: at a steady pitch, it is at the
//! same point of the wave on a given frame wherever the playback started,
//! so that an export is what plays, and a slow one stays with the song.
//! From where its pitch changes, it goes on from the point it is at.

use std::f64::consts::TAU;
use std::ops::Range;

use super::{Buffers, Effect};
use crate::dsp::db_to_gain;

/// Its settings, in order
const WAVE: usize = 0;
const FREQ: usize = 1;
const PHASE: usize = 2;
const LEVEL: usize = 3;
/// (its level: the envelope send's High, so that one following its wave
/// goes all the way as they both are at first)
pub(super) const DEFAULTS: [f32; 4] = [0.0, 440.0, 0.0, super::envelope_send::DEFAULTS[super::envelope_send::HIGH]];
pub(super) const WAVES: [&str; 5] = ["Sine", "Triangle", "Sawtooth up", "Sawtooth down", "Square"];
/// Down to one wave in 20 seconds, to move something with
pub(super) const FREQ_MIN: f32 = 0.05;
pub(super) const FREQ_MAX: f32 = 20_000.0;

pub struct Oscillator {
    ch: usize,
    rate: f64,
    params: [f32; 4],
    /// The gain now, and how far ahead the wave is (degrees), going to
    /// what they are set to over a run when set by hand
    gain: f32,
    phase: f32,
    started: bool,
    /// The project frame of the next one processed
    frame: u64,
    /// Where the wave was (0 to 1) at a frame, and how much of it a frame
    /// is since; None: along the timeline from its start
    from: Option<(u64, f64)>,
    step: f64,
}

/// What is taken off a jump (from 1 down to -1 at t = 0) so that it holds
/// little above half the rate (PolyBLEP), t and dt in waves
fn blep(t: f64, dt: f64) -> f64 {
    if t < dt {
        let x = t / dt;
        2.0 * x - x * x - 1.0
    } else if t > 1.0 - dt {
        let x = (t - 1.0) / dt;
        x * x + 2.0 * x + 1.0
    } else {
        0.0
    }
}

/// Likewise for a corner (the integral of blep)
fn blamp(t: f64, dt: f64) -> f64 {
    if t < dt {
        let x = t / dt - 1.0;
        -x * x * x / 3.0
    } else if t > 1.0 - dt {
        let x = (t - 1.0) / dt + 1.0;
        x * x * x / 3.0
    } else {
        0.0
    }
}

/// A wave at p (0 to 1), a frame being dt of it.  All begin at 0 and go up
/// (but the square, up already, and the sawtooth that goes down).
fn wave(shape: usize, p: f64, dt: f64) -> f64 {
    let later = |by: f64| (p + by).fract();
    match shape {
        1 => {
            let plain = 4.0 * (later(0.75) - 0.5).abs() - 1.0;
            plain + 4.0 * dt * (blamp(later(0.25), dt) - blamp(later(0.75), dt))
        }
        2 => 2.0 * later(0.5) - 1.0 - blep(later(0.5), dt),
        3 => -wave(2, p, dt),
        4 => (if p < 0.5 { 1.0 } else { -1.0 }) + blep(p, dt) - blep(later(0.5), dt),
        _ => (TAU * p).sin(),
    }
}

impl Oscillator {
    pub fn new(ch: usize, rate: u32) -> Self {
        Oscillator { ch, rate: rate as f64, params: DEFAULTS, gain: db_to_gain(DEFAULTS[LEVEL]),
                     phase: DEFAULTS[PHASE], started: false, frame: 0, from: None, step: 0.0 }
    }

    /// Where the wave is at the next frame
    fn point(&self) -> f64 {
        let (frame, p) = self.from.unwrap_or((0, 0.0));
        (p + (self.frame - frame) as f64 * self.step).fract()
    }

    /// The next frame, at a pitch, the wave so many degrees ahead
    fn next(&mut self, shape: usize, freq: f32, phase: f32) -> f32 {
        let freq = if freq.is_finite() { freq.clamp(0.0, FREQ_MAX) as f64 } else { 0.0 };
        let step = (freq / self.rate).min(0.45);
        if step != self.step {
            if self.started {
                self.from = Some((self.frame, self.point()));
            }
            self.step = step;
        }
        self.started = true;
        let ahead = if phase.is_finite() { phase as f64 / 360.0 } else { 0.0 };
        // (rem_euclid gives 1 for next to nothing below 0)
        let p = (self.point() + ahead).rem_euclid(1.0);
        let x = wave(shape, if p < 1.0 { p } else { 0.0 }, step);
        self.frame += 1;
        x as f32
    }
}

fn shape(v: f32) -> usize {
    v.round().clamp(0.0, (WAVES.len() - 1) as f32) as usize
}

impl Effect for Oscillator {
    fn channels_out(&self) -> usize {
        self.ch
    }

    fn param_count(&self) -> usize {
        DEFAULTS.len()
    }

    fn param_default(&self, i: usize) -> f32 {
        DEFAULTS[i]
    }

    fn set_param(&mut self, i: usize, v: f32) {
        if i < self.params.len() && v.is_finite() {
            self.params[i] = v;
            if i == LEVEL && !self.started {
                self.gain = db_to_gain(v);
            }
            if i == PHASE && !self.started {
                self.phase = v;
            }
        }
    }

    fn at(&mut self, frame: u64) {
        if frame != self.frame {
            // (elsewhere: along the timeline again)
            self.frame = frame;
            self.from = None;
            self.started = false;
        }
    }

    fn sounds(&self) -> bool {
        true
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        let (kind, freq) = (shape(self.params[WAVE]), self.params[FREQ]);
        let to = db_to_gain(self.params[LEVEL]);
        let (from, slope) = (self.gain, (to - self.gain) / r.len() as f32);
        let ahead = self.params[PHASE];
        let (phase, turn) = (self.phase, (ahead - self.phase) / r.len() as f32);
        for (k, i) in r.enumerate() {
            let x = self.next(kind, freq, phase + turn * k as f32) * (from + slope * k as f32);
            for b in bufs[..self.ch].iter_mut() {
                b[i] += x;
            }
        }
        self.gain = to;
        self.phase = ahead;
    }

    fn takes_ramped(&self) -> bool {
        true
    }

    fn process_ramped(&mut self, bufs: &mut Buffers, r: Range<usize>, vals: &[&[f32]]) -> bool {
        let mut at = f32::NAN;
        for (k, i) in r.enumerate() {
            let db = vals[LEVEL][k];
            if db != at && db.is_finite() {
                (at, self.gain) = (db, db_to_gain(db));
            }
            let x = self.next(shape(vals[WAVE][k]), vals[FREQ][k], vals[PHASE][k]) * self.gain;
            for b in bufs[..self.ch].iter_mut() {
                b[i] += x;
            }
            self.phase = vals[PHASE][k];
        }
        true
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use super::super::{new_buffers, MAX_FRAMES};

    const RATE: u32 = 48000;

    fn run(fx: &mut Oscillator, start: u64, frames: usize) -> Vec<f32> {
        let mut out = Vec::new();
        while out.len() < frames {
            let mut bufs = new_buffers();
            fx.at(start + out.len() as u64);
            fx.process(&mut bufs, 0..MAX_FRAMES);
            out.extend_from_slice(&bufs[0]);
        }
        out.truncate(frames);
        out
    }

    fn with(wave: usize, freq: f32, db: f32) -> Oscillator {
        let mut fx = Oscillator::new(1, RATE);
        for (i, v) in [wave as f32, freq, 0.0, db].into_iter().enumerate() {
            fx.set_param(i, v);
        }
        fx
    }

    #[test]
    fn a_steady_wave_is_the_same_from_anywhere() {
        for wave in 0..WAVES.len() {
            let whole = run(&mut with(wave, 441.3, -6.0), 0, 20_000);
            let peak = whole.iter().fold(0f32, |m, x| m.max(x.abs()));
            assert!((peak - 0.5012).abs() < 0.04, "{wave}: {peak}");
            let mut fx = with(wave, 441.3, -6.0);
            run(&mut fx, 9_000, 500);
            assert!(run(&mut fx, 5_120, 10_000) == whole[5_120..15_120], "{wave}");
        }
    }

    #[test]
    fn a_phase_puts_the_wave_ahead() {
        // 100 Hz: 480 frames a wave
        for shape in 0..WAVES.len() {
            let plain = run(&mut with(shape, 100.0, 0.0), 0, 2000);
            for (phase, ahead) in [(90.0, 120), (180.0, 240), (360.0, 0), (-90.0, 360)] {
                let mut fx = with(shape, 100.0, 0.0);
                fx.set_param(PHASE, phase);
                let x = run(&mut fx, 0, 1000);
                // (on a jump, which side of it a frame is on is a matter of
                // rounding: half way at most)
                let far = x.iter().zip(&plain[ahead..]).filter(|(a, b)| (*a - *b).abs() > 1e-4);
                assert!(far.count() <= if shape < 2 { 0 } else { 5 }, "{shape}, {phase}");
            }
        }
        // Set while it sounds: no jump, and there after a block
        let plain = run(&mut with(0, 100.0, 0.0), 0, 4000);
        let mut fx = with(0, 100.0, 0.0);
        let mut x = run(&mut fx, 0, 1024);
        fx.set_param(PHASE, 180.0);
        x.extend(run(&mut fx, 1024, 1024));
        assert!(x.windows(2).all(|w| (w[1] - w[0]).abs() < 0.03));
        assert!((1280..2048).all(|i| (x[i] + plain[i]).abs() < 1e-4));
    }

    #[test]
    fn a_sawtooth_goes_up_or_down() {
        // From 0 at the start, a jump half a wave later
        for (wave, way) in [(2, 1.0), (3, -1.0)] {
            let x = run(&mut with(wave, 48.0, 0.0), 0, 1000);
            for (i, v) in x.iter().enumerate().filter(|(i, _)| i.abs_diff(500) > 1) {
                let want = way * (i as f32 / 500.0 - if i < 500 { 0.0 } else { 2.0 });
                assert!((v - want).abs() < 1e-4, "{wave}, frame {i}: {v} {want}");
            }
        }
    }

    #[test]
    fn a_change_of_pitch_goes_on_from_where_it_is() {
        for wave in 0..2 {
            let mut fx = with(wave, 200.0, 0.0);
            let mut all = run(&mut fx, 0, 1024);
            fx.set_param(FREQ, 300.0);
            all.extend(run(&mut fx, 1024, 1024));
            let vals = [[wave as f32; 256], std::array::from_fn(|i| 300.0 + i as f32), [0.0; 256],
                        [0.0; 256]];
            let mut bufs = new_buffers();
            fx.at(2048);
            fx.process_ramped(&mut bufs, 0..256, &[&vals[0], &vals[1], &vals[2], &vals[3]]);
            all.extend_from_slice(&bufs[0]);
            for (i, w) in all.windows(2).enumerate() {
                assert!((w[1] - w[0]).abs() < 0.075, "{wave}, frame {i}: {} {}", w[0], w[1]);
            }
        }
    }

    #[test]
    fn a_level_set_while_it_sounds_does_not_jump() {
        let mut fx = with(0, 100.0, -60.0);
        let mut all = run(&mut fx, 0, 512);
        fx.set_param(LEVEL, 0.0);
        all.extend(run(&mut fx, 512, 1024));
        assert!(all.windows(2).all(|w| (w[1] - w[0]).abs() < 0.02));
        assert!(all[768..].iter().any(|&x| x > 0.99));
    }

    #[test]
    fn nor_does_one_set_while_its_pitch_is_automated() {
        use super::super::{Chain, EffectSpec};
        use crate::envelope::Envelope;
        let mut spec = EffectSpec::new("oscillator", &[0.0, 100.0, 0.0, -60.0]);
        spec.envelopes = vec![None, Envelope::new(vec![(0, 100.0), (1 << 20, 101.0)]), None, None];
        let mut chain = Chain::new(&[spec], 1, RATE);
        let mut all = Vec::new();
        for k in 0..12 {
            if k == 4 {
                chain.set_param(0, LEVEL, 0.0);
            }
            let mut bufs = new_buffers();
            chain.process(&mut bufs, &[(k * MAX_FRAMES as u64, MAX_FRAMES)]);
            all.extend_from_slice(&bufs[0]);
        }
        let step = all.windows(2).map(|w| (w[1] - w[0]).abs()).fold(0f32, f32::max);
        assert!(step < 0.05 && all.iter().any(|&x| x > 0.99), "{step}");
    }

    #[test]
    fn little_folds_back_from_above_half_the_rate() {
        // 47 periods in 1024 frames (2203 Hz): what is not at a multiple of
        // that was folded back.  Its worst is 8 dB under that of the same
        // waves without corrections
        for (wave, most) in [(0, -120.0), (1, -49.0), (2, -28.0), (3, -28.0), (4, -28.0)] {
            let (n, periods) = (1024usize, 47usize);
            let x = run(&mut with(wave, 48000.0 * periods as f32 / n as f32, 0.0), 0, n);
            let level = |bin: usize| {
                let (mut re, mut im) = (0f64, 0f64);
                for (i, &v) in x.iter().enumerate() {
                    let a = TAU * (bin * i % n) as f64 / n as f64;
                    re += v as f64 * a.cos();
                    im += v as f64 * a.sin();
                }
                20.0 * (2.0 * re.hypot(im) / n as f64 + 1e-12).log10()
            };
            let worst = (1..n / 2).filter(|b| b % periods != 0).map(level)
                .fold(f64::MIN, f64::max);
            assert!(worst < level(periods) + most, "{wave}: {worst} {}", level(periods));
        }
    }
}
