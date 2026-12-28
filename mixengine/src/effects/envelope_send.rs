// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The envelope send: the loudness of the sound at its place in a chain,
//! or its wave itself, made into a movement of a parameter elsewhere
//! (docs/technical/ENVELOPE_SEND_DESIGN.md)

use std::collections::VecDeque;
use std::ops::Range;

use super::{Buffers, Effect, MAX_FRAMES};

/// Its settings, in order: what it follows (which says what the others
/// do), depth, low (dB), high (dB), attack, hold, release (ms), ahead (ms)
///
/// The loudness of the sound, or its wave itself: the movement is then the
/// Depth times each sample, 1 being High's level
pub const FOLLOWS: usize = 0;
const DEPTH: usize = 1;
const LOW: usize = 2;
pub(super) const HIGH: usize = 3;
const ATTACK: usize = 4;
const HOLD: usize = 5;
const RELEASE: usize = 6;
/// How much earlier than the sound the movement comes: the routing's
/// matter (see routing::MoveRoute), nothing here
pub const AHEAD: usize = 7;
pub(super) const FOLLOWED: [&str; 2] = ["Loudness", "Wave"];
pub(super) const DEFAULTS: [f32; 8] = [0.0, 0.0, -40.0, -30.0, 20.0, 300.0, 500.0, 0.0];

/// The most a movement comes ahead of the sound, or after it
pub const AHEAD_MAX_MS: f32 = 1000.0;

/// The level is the highest peak of the last this many milliseconds: long
/// enough not to follow the waves of a low note
const WINDOW_MS: f32 = 10.0;

/// An envelope send: the sound goes through unchanged, and `movement` has,
/// per frame, how much to move by
pub struct EnvelopeSend {
    ch: usize,
    rate: f32,
    params: [f32; 8],
    /// The Depth before it was set by hand: from there to it over a run
    depth_was: Option<f32>,
    /// Frames taken in, and the peaks of the last `window` of them that no
    /// later one exceeds (frame, peak), the highest first
    frame: u64,
    window: u64,
    peaks: VecDeque<(u64, f32)>,
    /// Where the position goes (0 to 1), as of the peak it was found for
    /// (None: to find again)
    target: f32,
    found: Option<f32>,
    /// Where it is, and for how many frames its target has been lower
    position: f64,
    lower: u64,
    movement: Vec<f32>,
}

impl EnvelopeSend {
    pub fn new(ch: usize, rate: u32) -> Self {
        let window = (WINDOW_MS * rate as f32 / 1000.0).round().max(1.0) as u64;
        EnvelopeSend { ch, rate: rate as f32, params: DEFAULTS, depth_was: None,
                       frame: 0, window,
                       peaks: VecDeque::with_capacity(window as usize + 1), target: 0.0,
                       found: None, position: 0.0, lower: 0, movement: vec![0.0; MAX_FRAMES] }
    }

    /// A time setting in frames
    fn frames(&self, i: usize) -> f64 {
        self.params[i].max(0.0) as f64 * self.rate as f64 / 1000.0
    }

    /// Where a peak puts the position: from 0 at Low to 1 at High, in dB;
    /// a switch at Low without room between them
    fn target_of(&self, peak: f32) -> f32 {
        let db = if peak > 0.0 { 20.0 * peak.log10() } else { return 0.0 };
        let (low, high) = (self.params[LOW], self.params[HIGH]);
        if high <= low {
            return if db >= low { 1.0 } else { 0.0 };
        }
        ((db - low) / (high - low)).clamp(0.0, 1.0)
    }
}

impl Effect for EnvelopeSend {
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
            self.found = None;
        }
    }

    fn set_by_hand(&mut self, i: usize, v: f32) {
        if i == DEPTH && self.depth_was.is_none() {
            self.depth_was = Some(self.params[DEPTH]);
        }
        self.set_param(i, v);
    }

    fn process(&mut self, bufs: &mut Buffers, r: Range<usize>) {
        let up = 1.0 / self.frames(ATTACK).max(1.0);
        let down = 1.0 / self.frames(RELEASE).max(1.0);
        let hold = self.frames(HOLD) as u64;
        let to = self.params[DEPTH];
        let from = self.depth_was.take().unwrap_or(to);
        let (first, slope) = (r.start, (to - from) / r.len().max(1) as f32);
        let wave = (self.params[FOLLOWS] >= 0.5)
            .then(|| 10f32.powf(-self.params[HIGH].clamp(-200.0, 200.0) / 20.0));
        for i in r {
            let depth = if from == to { to } else { from + slope * (i - first + 1) as f32 };
            let mut x = bufs[0][i].abs();
            if self.ch == 2 {
                x = x.max(bufs[1][i].abs());
            }
            // (not a number: a peak of nothing)
            let x = if x.is_finite() { x } else { 0.0 };
            while self.peaks.back().is_some_and(|p| p.1 <= x) {
                self.peaks.pop_back();
            }
            self.peaks.push_back((self.frame, x));
            if self.peaks[0].0 + self.window <= self.frame {
                self.peaks.pop_front();
            }
            self.frame += 1;
            let peak = self.peaks[0].1;
            if let Some(scale) = wave {
                let sum = if self.ch == 2 { 0.5 * (bufs[0][i] + bufs[1][i]) } else { bufs[0][i] };
                let at = if sum.is_finite() { (sum * scale).clamp(-1.0, 1.0) } else { 0.0 };
                self.movement[i] = at * depth;
                (self.position, self.lower) = (0.0, 0);
                continue;
            }
            if self.found != Some(peak) {
                self.target = self.target_of(peak);
                self.found = Some(peak);
            }
            let target = self.target as f64;
            if target >= self.position {
                self.lower = 0;
                self.position = (self.position + up).min(target);
            } else {
                self.lower += 1;
                if self.lower > hold {
                    self.position = (self.position - down).max(target);
                }
            }
            self.movement[i] = self.position as f32 * depth;
        }
    }

    fn movement(&self) -> Option<&[f32]> {
        Some(&self.movement)
    }

    fn level(&self) -> f32 {
        self.peaks.front().map_or(0.0, |p| p.1)
    }

    fn moving(&self) -> bool {
        self.position > 0.0
    }

    fn restart(&mut self) {
        self.peaks.clear();
        self.found = None;
        self.position = 0.0;
        self.lower = 0;
    }

    fn state(&self) -> Option<(f64, u64)> {
        Some((self.position, self.lower))
    }

    fn resume(&mut self, (position, lower): (f64, u64)) {
        self.position = position;
        self.lower = lower;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const RATE: u32 = 48000;

    /// The movement for these peaks per millisecond (each held for it),
    /// one value per millisecond (its last frame's)
    fn moved(fx: &mut EnvelopeSend, levels: &[f32]) -> Vec<f32> {
        let mut bufs = super::super::new_buffers();
        levels.iter().map(|&v| {
            bufs[0][..48].fill(v);
            fx.process(&mut bufs, 0..48);
            fx.movement[47]
        }).collect()
    }

    fn with<const N: usize>(params: [f32; N]) -> EnvelopeSend {
        let mut fx = EnvelopeSend::new(1, RATE);
        for (i, &v) in params.iter().enumerate() {
            fx.set_param(i, v);
        }
        fx
    }

    #[test]
    fn it_goes_up_holds_and_comes_back_at_a_constant_speed() {
        // 100 ms of sound, then silence: up over 20 ms; held until 10 ms
        // (the window) and 50 ms (the hold) after; down over 100 ms; then
        // exactly 0
        let mut fx = with([0.0, -4.0, -40.0, -30.0, 20.0, 50.0, 100.0, 0.0]);
        let mut levels = vec![0.5; 100];
        levels.resize(400, 0.0);
        let m = moved(&mut fx, &levels);
        for (ms, want) in [(0, -0.2), (9, -2.0), (19, -4.0), (99, -4.0), (158, -4.0),
                           (209, -2.0), (258, -0.04), (262, 0.0), (399, 0.0)] {
            assert!((m[ms] - want).abs() < 0.05, "{ms} ms: {} for {want}", m[ms]);
        }
        assert!(m[262..].iter().all(|&v| v == 0.0));
        assert!(!fx.moving());
    }

    #[test]
    fn a_gap_shorter_than_the_hold_is_not_seen() {
        let mut fx = with([0.0, 1.0, -40.0, -30.0, 1.0, 300.0, 100.0, 0.0]);
        let mut levels = vec![0.5; 50];
        levels.resize(300, 0.0);
        levels.resize(400, 0.5);
        assert!(moved(&mut fx, &levels)[1..].iter().all(|&v| v == 1.0));
    }

    #[test]
    fn a_depth_set_by_hand_does_not_jump() {
        let mut fx = with([0.0, -12.0, -40.0, -30.0, 1.0, 0.0, 1.0, 0.0]);
        let mut bufs = super::super::new_buffers();
        let mut all = Vec::new();
        for k in 0..8 {
            if k == 4 {
                fx.set_by_hand(DEPTH, 0.0);
            }
            bufs[0].fill(0.5);
            fx.process(&mut bufs, 0..MAX_FRAMES);
            all.extend_from_slice(&fx.movement);
        }
        assert!(all[1000..].windows(2).all(|w| (w[1] - w[0]).abs() < 0.05));
        assert_eq!((all[1000], all[1300]), (-12.0, 0.0));
    }

    #[test]
    fn between_low_and_high_it_is_in_proportion_in_db() {
        for (db, want) in [(-45.0, 0.0), (-40.0, 0.0), (-37.5, 0.25), (-35.0, 0.5), (-30.0, 1.0),
                           (-10.0, 1.0)] {
            let mut fx = with([0.0, 1.0, -40.0, -30.0, 1.0, 0.0, 1.0, 0.0]);
            let m = moved(&mut fx, &[10f32.powf(db / 20.0); 20]);
            assert!((m[19] - want).abs() < 1e-3, "{db} dB: {}", m[19]);
        }
        // High at Low: a switch
        for (db, want) in [(-40.1, 0.0), (-39.9, 1.0)] {
            let mut fx = with([0.0, 1.0, -40.0, -40.0, 1.0, 0.0, 1.0, 0.0]);
            assert_eq!(moved(&mut fx, &[10f32.powf(db / 20.0); 20])[19], want, "{db}");
        }
    }

    #[test]
    fn the_louder_side_counts_and_the_sound_is_unchanged() {
        let mut fx = EnvelopeSend::new(2, RATE);
        fx.set_param(DEPTH, 1.0);
        let mut bufs = super::super::new_buffers();
        bufs[1].fill(-0.25);
        fx.process(&mut bufs, 0..MAX_FRAMES);
        assert_eq!(fx.level(), 0.25);
        assert!(fx.movement[MAX_FRAMES - 1] > 0.0);
        assert!(bufs[0].iter().all(|&x| x == 0.0) && bufs[1].iter().all(|&x| x == -0.25));
    }

    #[test]
    fn the_level_is_the_highest_of_the_last_ten_milliseconds() {
        // (against a plain search, on noise)
        let mut fx = EnvelopeSend::new(1, RATE);
        let mut bufs = super::super::new_buffers();
        let mut seed = 1u32;
        let mut all = Vec::new();
        for _ in 0..40 {
            for x in &mut bufs[0][..100] {
                seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
                *x = (seed >> 16) as f32 / 65536.0;
            }
            for i in 0..100 {
                fx.process(&mut bufs, i..i + 1);
                all.push(bufs[0][i]);
                let from = all.len().saturating_sub(480);
                assert_eq!(fx.level(), all[from..].iter().fold(0f32, |m, &x| m.max(x)));
            }
        }
    }
    #[test]
    fn following_the_wave_it_is_the_depth_times_each_sample() {
        let mut fx = EnvelopeSend::new(2, RATE);
        for (i, v) in [(DEPTH, 6.0), (HIGH, -20.0), (FOLLOWS, 1.0)] {
            fx.set_param(i, v);
        }
        let mut bufs = super::super::new_buffers();
        for (i, (l, r)) in [(0.1, 0.1), (-0.05, -0.05), (0.1, 0.0), (0.0, 0.0), (-0.5, -0.5),
                            (f32::NAN, 0.0)].into_iter().enumerate() {
            (bufs[0][i], bufs[1][i]) = (l, r);
        }
        fx.process(&mut bufs, 0..6);
        for (got, want) in fx.movement.iter().zip([6.0, -3.0, 3.0, 0.0, -6.0, 0.0]) {
            assert!((got - want).abs() < 1e-5, "{got} {want}");
        }
        assert!(!fx.moving());
        // A High far out of its range: a number still
        fx.set_param(HIGH, -1000.0);
        bufs[0][0] = 0.0;
        bufs[1][0] = 0.0;
        fx.process(&mut bufs, 0..1);
        assert_eq!(fx.movement[0], 0.0);
        fx.set_param(HIGH, -20.0);
        // Back to the loudness: from nothing
        fx.set_param(FOLLOWS, 0.0);
        bufs[0][6] = 0.5;
        fx.process(&mut bufs, 6..7);
        assert!(fx.movement[6] > 0.0 && fx.movement[6] < 0.1);
    }
}
