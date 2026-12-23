// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Synthetic source for tests and benchmarks
//!
//! Sample n of channel c is a function of (c, n), so any misplaced sample
//! is detected exactly.  Seeks and reads are counted, and the source can be
//! made slow.

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use super::Source;
use crate::error::Result;

pub type SampleFn = fn(usize, u64) -> f32;

/// Ramp encoding the position: exact in float32 up to 2^24 frames
pub fn ramp(c: usize, n: u64) -> f32 {
    ((n % (1 << 24)) as f32 + 0.25 * c as f32) / (1u32 << 24) as f32
}

#[derive(Default)]
pub struct Counters {
    pub seeks: AtomicU64,
    pub reads: AtomicU64,
    /// Delay applied to every read, in microseconds
    pub delay_us: AtomicU64,
}

pub struct SynthSource {
    channels: usize,
    rate: u32,
    frames: u64,
    pos: u64,
    f: SampleFn,
    pub counters: Arc<Counters>,
}

impl SynthSource {
    pub fn new(channels: usize, rate: u32, frames: u64, f: SampleFn) -> Self {
        SynthSource { channels, rate, frames, pos: 0, f, counters: Arc::default() }
    }
}

impl Source for SynthSource {
    fn channels(&self) -> usize {
        self.channels
    }

    fn sample_rate(&self) -> u32 {
        self.rate
    }

    fn frames(&self) -> u64 {
        self.frames
    }

    fn position(&self) -> u64 {
        self.pos
    }

    fn seek(&mut self, frame: u64) -> Result<()> {
        self.counters.seeks.fetch_add(1, Ordering::Relaxed);
        self.pos = frame.min(self.frames);
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        self.counters.reads.fetch_add(1, Ordering::Relaxed);
        let delay = self.counters.delay_us.load(Ordering::Relaxed);
        if delay > 0 {
            std::thread::sleep(Duration::from_micros(delay));
        }
        let n = (out[0].len() as u64).min(self.frames - self.pos) as usize;
        for (c, o) in out.iter_mut().enumerate() {
            for (i, s) in o[..n].iter_mut().enumerate() {
                *s = (self.f)(c, self.pos + i as u64);
            }
        }
        self.pos += n as u64;
        Ok(n)
    }
}
