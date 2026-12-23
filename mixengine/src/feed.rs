// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! A feed: stereo frames from the mixer to another output, through a
//! lock-free ring (one writer, the mixer's real-time thread; one reader,
//! the other output's)
//!
//! The mixer writes what a bus going to that output gives out, as it
//! mixes, silence while it plays nothing (see Mixer::feed_outputs),
//! noting when each cycle it writes for starts (`mark`).  The reader, in
//! the same PipeWire cycles (one driver), takes the frames written a
//! fixed delay before its own cycle (`read_at`): the same delay whatever
//! order the two streams run in, which the mixer makes up for (see
//! Mixer::out_ahead).  Without the cycles' times (tests), it keeps the
//! ring at a fill of its own instead: it waits (silence) until that much
//! is there, then takes frames as asked, and drops what goes beyond
//! twice that.  See docs/technical/ROUTING_DESIGN.md, a bus to a device.

use std::cell::UnsafeCell;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU64, Ordering};

/// Frames beyond a cycle's that the reader stays behind the cycle the
/// writer marked: what the times of two cycles may be off by (their
/// wake-ups), so that the frames read are always written
pub const MARGIN: u64 = 128;

/// How far the reader may be off where it should read before it goes
/// there (frames: a jump heard); within it, it reads on
const TOLERANCE: i64 = 48;

/// The reader slides to where its device's lateness asks (see set_late) by
/// this many frames in a thousand: 3 ms in a second, a twentieth of a
/// semitone meanwhile
const SLIDE: u64 = 3;

/// The most followed (ms, either way)
const LATE_MAX_MS: i64 = 20;

/// No cycle marked yet (see Feed::base)
const UNMARKED: i64 = i64::MIN;

pub struct Feed {
    buf: Box<[UnsafeCell<f32>]>,
    /// Frames it holds
    capacity: usize,
    /// Frames written, frames read (written >= read)
    written: AtomicU64,
    read: AtomicU64,
    /// The reader waits for this much before taking (frames)
    fill: u64,
    /// Waiting for `fill` frames (at first, after running dry)
    waiting: AtomicBool,
    /// Times the reader ran dry, and frames it dropped (too much there)
    pub dry: AtomicU64,
    pub dropped: AtomicU64,
    /// Frames the reader asked for: still while its stream does not run
    /// (linked to no device: see Engine::revive_outputs)
    pub asked: AtomicU64,
    /// Frames a second (the times of the cycles, in ns, made frames)
    rate: u64,
    /// The time (frames) of the cycle the writer last marked, less the
    /// frames written before it: where the ring's frame 0 was in time
    /// (UNMARKED: none yet)
    base: AtomicI64,
    /// How far behind the writer's cycles the reader reads (frames; 0:
    /// not reading by the cycles' times), and the times it had to jump to
    /// stay there
    delay: AtomicU64,
    pub jumps: AtomicU64,
    /// The writer's cycles: the most frames written between two marks,
    /// and the frames written at the last mark (the writer's own)
    written_cycle: AtomicU64,
    marked_at: AtomicU64,
    /// Frames the reader may go ahead by without its delay growing (a
    /// growing one is heard: the mix is held back by it), and how much
    /// later than the main output its device plays (see set_late)
    reserve: AtomicU64,
    late: AtomicI64,
    /// Where the reader is of that (frames ahead of its delay), and the
    /// thousandths of a frame it may slide by (the reader's own)
    trim: AtomicI64,
    budget: AtomicU64,
}

// One writer and one reader, each on its own thread: the positions tell
// which frames each may touch
unsafe impl Sync for Feed {}
unsafe impl Send for Feed {}

impl Feed {
    /// `capacity` frames; the reader keeps `fill` frames there when it
    /// does not know the cycles' times; `rate`: frames a second
    pub fn new(capacity: usize, fill: usize, rate: u32) -> Self {
        Feed {
            buf: (0..capacity * 2).map(|_| UnsafeCell::new(0.0)).collect(),
            capacity,
            written: AtomicU64::new(0),
            read: AtomicU64::new(0),
            fill: fill as u64,
            waiting: AtomicBool::new(true),
            dry: AtomicU64::new(0),
            dropped: AtomicU64::new(0),
            asked: AtomicU64::new(0),
            rate: rate as u64,
            base: AtomicI64::new(UNMARKED),
            delay: AtomicU64::new(0),
            jumps: AtomicU64::new(0),
            written_cycle: AtomicU64::new(0),
            marked_at: AtomicU64::new(0),
            reserve: AtomicU64::new(0),
            late: AtomicI64::new(0),
            trim: AtomicI64::new(0),
            budget: AtomicU64::new(0),
        }
    }

    /// Frames it holds
    pub fn capacity(&self) -> usize {
        self.capacity
    }

    /// A time (ns, the cycles' clock) in frames
    fn frames_at(&self, ns: u64) -> i64 {
        (ns as u128 * self.rate as u128 / 1_000_000_000) as i64
    }

    /// The writer: what it writes next is for the cycle starting at
    /// `start_ns` (the time PipeWire gives the cycle, the same for every
    /// stream it runs then)
    pub fn mark(&self, start_ns: u64) {
        let w = self.written.load(Ordering::Relaxed);
        let cycle = w - self.marked_at.swap(w, Ordering::Relaxed);
        if cycle > self.written_cycle.load(Ordering::Relaxed) && cycle < self.capacity as u64 / 4 {
            self.written_cycle.store(cycle, Ordering::Relaxed);
        }
        self.base.store(self.frames_at(start_ns) - w as i64, Ordering::Release);
    }

    /// How far behind the writer's cycles the reader plays (frames; 0
    /// until it reads by the cycles' times): what the mixer makes up for
    pub fn delay(&self) -> usize {
        self.delay.load(Ordering::Relaxed) as usize
    }

    /// Frames kept to follow a device playing later (before reading)
    pub fn set_reserve(&self, frames: u64) {
        self.reserve.store(frames, Ordering::Relaxed);
    }

    /// Those frames as a time (ns)
    pub fn reserve_ns(&self) -> i64 {
        (self.reserve.load(Ordering::Relaxed) * 1_000_000_000 / self.rate) as i64
    }

    /// The reader's device plays this much later than the main output (ns;
    /// negative: sooner), beyond its lag: the reader slides that much
    /// ahead of its delay (see follow.rs)
    pub fn set_late(&self, ns: i64) {
        let ns = ns.clamp(-LATE_MAX_MS * 1_000_000, LATE_MAX_MS * 1_000_000);
        self.late.store((ns as i128 * self.rate as i128 / 1_000_000_000) as i64, Ordering::Relaxed);
    }

    /// That, and how much of it the reader has made up for (frames)
    pub fn late(&self) -> i64 {
        self.late.load(Ordering::Relaxed)
    }

    pub fn trim(&self) -> i64 {
        self.trim.load(Ordering::Relaxed)
    }

    /// Write frames (the writer); what does not fit is left out
    pub fn write(&self, l: &[f32], r: &[f32]) {
        let w = self.written.load(Ordering::Relaxed);
        // (the frame before the next to read is kept: see copy_stretched)
        let free = (self.capacity as u64 - 1)
            .saturating_sub(w - self.read.load(Ordering::Acquire));
        let n = (l.len() as u64).min(free) as usize;
        for i in 0..n {
            let at = ((w + i as u64) % self.capacity as u64) as usize * 2;
            // Safety: frames [written, read + capacity) are the writer's
            unsafe {
                *self.buf[at].get() = l[i];
                *self.buf[at + 1].get() = r[i];
            }
        }
        self.written.store(w + n as u64, Ordering::Release);
    }

    /// Frames there to read
    pub fn available(&self) -> u64 {
        self.written.load(Ordering::Acquire) - self.read.load(Ordering::Relaxed)
    }

    /// Read l.len() frames for the cycle (or the part of one) starting at
    /// `start_ns` (the reader): those written `delay` frames before it,
    /// the delay the longer of the reader's reads and of the writer's
    /// cycles, and MARGIN (growing only, as the cycles do), less what its
    /// device is late by (set_late), slid to.  What is not there is
    /// silence.  Without the cycle's time, or before the
    /// writer marked one: as read_into.
    pub fn read_at(&self, l: &mut [f32], r: &mut [f32], start_ns: Option<u64>) {
        let base = self.base.load(Ordering::Acquire);
        let Some(now) = start_ns.filter(|_| base != UNMARKED) else {
            return self.read_into(l, r);
        };
        let n = l.len();
        self.asked.fetch_add(n as u64, Ordering::Relaxed);
        let cycle = (n as u64).max(self.written_cycle.load(Ordering::Relaxed));
        let late = self.late.load(Ordering::Relaxed);
        // (beyond the reserve: all there may ever be at once, as each
        // growth is a gap in the mix)
        let mut reserve = self.reserve.load(Ordering::Relaxed);
        if late > reserve as i64 {
            reserve = LATE_MAX_MS as u64 * self.rate / 1000;
        }
        let delay = self.delay.load(Ordering::Relaxed).max(cycle + MARGIN + reserve);
        self.delay.store(delay, Ordering::Relaxed);
        self.waiting.store(false, Ordering::Relaxed);
        let w = self.written.load(Ordering::Acquire);
        let mut rd = self.read.load(Ordering::Relaxed);
        let mut trim = self.trim.load(Ordering::Relaxed);
        let mut target = self.frames_at(now) - base - delay as i64 + trim;
        // (frames before those there to read: silence first)
        let mut gap = 0;
        if (target - rd as i64).abs() > TOLERANCE {
            // (a jump anyway: straight to where it is to be)
            target += late - trim;
            trim = late;
            self.trim.store(trim, Ordering::Relaxed);
            // (never past what is written, nor back where the writer may
            // be writing again)
            let lowest = w.saturating_sub(self.capacity as u64 / 2);
            gap = (lowest as i64 - target).clamp(0, n as i64) as usize;
            rd = (target.max(0) as u64).clamp(lowest, w);
            self.jumps.fetch_add(1, Ordering::Relaxed);
        } else if trim != late {
            let budget = self.budget.load(Ordering::Relaxed) + n as u64 * SLIDE;
            let most = (budget / 1000) as i64;
            let step = (late - trim).clamp(-most, most);
            // (the frames around those read there too)
            let m = (n as i64 + step) as u64;
            if step != 0 && rd > 0 && rd + m + 2 <= w {
                self.copy_stretched(rd, m, l, r);
                self.read.store(rd + m, Ordering::Release);
                self.trim.store(trim + step, Ordering::Relaxed);
                self.budget.store(budget - step.unsigned_abs() * 1000, Ordering::Relaxed);
                return;
            }
            // (what is not used now is not all kept for later)
            self.budget.store(budget.min(2000), Ordering::Relaxed);
        }
        l[..gap].fill(0.0);
        r[..gap].fill(0.0);
        let k = ((n - gap) as u64).min(w - rd) as usize;
        self.copy_out(rd, k, &mut l[gap..], &mut r[gap..]);
        if gap + k < n {
            self.dry.fetch_add(1, Ordering::Relaxed);
        }
        self.read.store(rd + k as u64, Ordering::Release);
    }

    /// Frames [rd, rd + k) into l and r, silence after them
    fn copy_out(&self, rd: u64, k: usize, l: &mut [f32], r: &mut [f32]) {
        for i in 0..k {
            let at = ((rd + i as u64) % self.capacity as u64) as usize * 2;
            // Safety: frames [read, written) are the reader's
            unsafe {
                l[i] = *self.buf[at].get();
                r[i] = *self.buf[at + 1].get();
            }
        }
        l[k..].fill(0.0);
        r[k..].fill(0.0);
    }

    /// Frames [rd, rd + m) made l.len() (a few more or fewer), between
    /// frames by a cubic; those before and after are there
    fn copy_stretched(&self, rd: u64, m: u64, l: &mut [f32], r: &mut [f32]) {
        let n = l.len();
        // Safety: frames [read - 1, written) are not written now: the
        // writer keeps a whole ring less one frame at most ahead of read
        // (see write), and rd + m + 2 <= written
        let at = |k: u64, c: usize| unsafe {
            *self.buf[(k % self.capacity as u64) as usize * 2 + c].get()
        };
        for i in 0..n {
            let whole = i as u64 * m / n as u64;
            let x = (i as u64 * m % n as u64) as f32 / n as f32;
            for (c, out) in [&mut *l, &mut *r].into_iter().enumerate() {
                let k = rd + whole;
                let (a, b, d, e) = (at(k - 1, c), at(k, c), at(k + 1, c), at(k + 2, c));
                let c1 = 0.5 * (d - a);
                let c2 = a - 2.5 * b + 2.0 * d - 0.5 * e;
                let c3 = 0.5 * (e - a) + 1.5 * (b - d);
                out[i] = ((c3 * x + c2) * x + c1) * x + b;
            }
        }
    }

    /// Read l.len() frames (the reader): silence while waiting for its
    /// fill, or for what is not there (it then waits again)
    pub fn read_into(&self, l: &mut [f32], r: &mut [f32]) {
        let n = l.len();
        self.asked.fetch_add(n as u64, Ordering::Relaxed);
        let mut there = self.available();
        if self.waiting.load(Ordering::Relaxed) {
            if there < self.fill {
                l.fill(0.0);
                r.fill(0.0);
                return;
            }
            self.waiting.store(false, Ordering::Relaxed);
        }
        let mut rd = self.read.load(Ordering::Relaxed);
        // (more than twice the fill: the writer runs ahead, drop the excess)
        if there > 2 * self.fill + n as u64 {
            let drop = there - self.fill - n as u64;
            rd += drop;
            there -= drop;
            self.dropped.fetch_add(drop, Ordering::Relaxed);
        }
        let k = (n as u64).min(there) as usize;
        self.copy_out(rd, k, l, r);
        if k < n {
            self.waiting.store(true, Ordering::Relaxed);
            self.dry.fetch_add(1, Ordering::Relaxed);
        }
        self.read.store(rd + k as u64, Ordering::Release);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frames_come_out_in_order_after_the_fill() {
        let f = Feed::new(64, 8, 48000);
        let (mut l, mut r) = ([0f32; 4], [0f32; 4]);
        f.write(&[1.0, 2.0, 3.0], &[-1.0, -2.0, -3.0]);
        f.read_into(&mut l, &mut r);
        assert_eq!(l, [0.0; 4], "waiting for its fill");
        let more: Vec<f32> = (4..=10).map(|x| x as f32).collect();
        let neg: Vec<f32> = more.iter().map(|x| -x).collect();
        f.write(&more, &neg);
        f.read_into(&mut l, &mut r);
        assert_eq!(l, [1.0, 2.0, 3.0, 4.0]);
        assert_eq!(r, [-1.0, -2.0, -3.0, -4.0]);
        f.read_into(&mut l, &mut r);
        assert_eq!(l, [5.0, 6.0, 7.0, 8.0]);
        // Running dry: what is there, then silence, and waiting again
        f.read_into(&mut l, &mut r);
        assert_eq!(l, [9.0, 10.0, 0.0, 0.0]);
        assert_eq!(f.dry.load(Ordering::Relaxed), 1);
        f.write(&[11.0], &[-11.0]);
        f.read_into(&mut l, &mut r);
        assert_eq!(l, [0.0; 4]);
        // (every frame asked for counted, given or not)
        assert_eq!(f.asked.load(Ordering::Relaxed), 5 * 4);
    }

    #[test]
    fn a_writer_running_ahead_has_the_excess_dropped() {
        let f = Feed::new(256, 8, 48000);
        let x: Vec<f32> = (0..100).map(|v| v as f32).collect();
        f.write(&x, &x);
        let (mut l, mut r) = ([0f32; 4], [0f32; 4]);
        f.read_into(&mut l, &mut r);
        // (kept: the fill and what is read)
        assert_eq!(l, [88.0, 89.0, 90.0, 91.0]);
        assert_eq!(f.dropped.load(Ordering::Relaxed), 88);
    }

    #[test]
    fn read_a_fixed_delay_behind_the_cycles_whichever_stream_runs_first() {
        // Cycles of 256 frames, their times a little off (wake-ups); the
        // reader before the writer in some, after it in others: it plays
        // frame t - delay at the cycle's frame t all the same
        let (n, rate) = (256usize, 48000u64);
        let f = Feed::new(16384, 2048, rate as u32);
        let (mut l, mut r) = (vec![0f32; n], vec![0f32; n]);
        let delay = n as u64 + MARGIN;
        let mut out = Vec::new();
        // (the clock long started, the writing just starting)
        for k in 1000..1200u64 {
            let ns = k * n as u64 * 1_000_000_000 / rate + [0, 30_000, 12_000][k as usize % 3];
            let first = (k * 7) % 5 < 2;
            if first {
                f.read_at(&mut l, &mut r, Some(ns));
                out.push((k, l.clone()));
            }
            f.mark(ns);
            let x: Vec<f32> = (0..n as u64).map(|i| ((k - 1000) * n as u64 + i) as f32).collect();
            f.write(&x, &x);
            if !first {
                f.read_at(&mut l, &mut r, Some(ns));
                out.push((k, l.clone()));
            }
        }
        assert_eq!(f.delay(), delay as usize);
        assert_eq!(f.jumps.load(Ordering::Relaxed), 1, "only to start");
        assert_eq!(f.dry.load(Ordering::Relaxed), 0);
        for (k, l) in out.iter().skip(4) {
            for (i, &v) in l.iter().enumerate() {
                let t = (k - 1000) * n as u64 + i as u64;
                assert_eq!(v, (t - delay) as f32, "cycle {k}, frame {i}");
            }
        }
    }

    #[test]
    fn a_writer_stopped_gives_silence_then_where_it_should_be_again() {
        let (n, rate) = (256usize, 48000u64);
        let f = Feed::new(16384, 2048, rate as u32);
        let (mut l, mut r) = (vec![0f32; n], vec![0f32; n]);
        let ns = |k: u64| (1000 + k) * n as u64 * 1_000_000_000 / rate;
        let cycle = |k: u64, write: bool, l: &mut Vec<f32>, r: &mut Vec<f32>| {
            if write {
                f.mark(ns(k));
                let x: Vec<f32> = (0..n as u64).map(|i| 1.0 + (k * n as u64 + i) as f32).collect();
                f.write(&x, &x);
            }
            f.read_at(l, r, Some(ns(k)));
        };
        for k in 0..20 {
            cycle(k, true, &mut l, &mut r);
        }
        for k in 20..30 {
            cycle(k, false, &mut l, &mut r);
        }
        assert!(l.iter().all(|&v| v == 0.0), "nothing written: silence");
        for k in 30..40 {
            cycle(k, true, &mut l, &mut r);
        }
        let delay = n as u64 + MARGIN;
        assert_eq!(l[0], 1.0 + (39 * n as u64 - delay) as f32);
    }

    /// A sine through a feed whose device's lateness changes, in cycles of
    /// `n`: what comes out, and the feed
    fn sine_late(n: usize, late_ns: &[(u64, i64)], cycles: u64) -> (Vec<f32>, Feed) {
        let rate = 48000u64;
        let f = Feed::new(16384, 2048, rate as u32);
        f.set_reserve(240);
        let (mut l, mut r) = (vec![0f32; n], vec![0f32; n]);
        let mut out = Vec::new();
        let mut jumps = 0;
        for k in 0..cycles {
            if k == 40 {
                // (started: what was not written yet, silence)
                jumps = f.jumps.load(Ordering::Relaxed);
            }
            if let Some((_, ns)) = late_ns.iter().find(|(at, _)| *at == k) {
                f.set_late(*ns);
            }
            let ns = (100_000 + k * n as u64) * 1_000_000_000 / rate + k % 3 * 20_000;
            f.mark(ns);
            let x: Vec<f32> = (0..n as u64).map(|i| wave((k * n as u64 + i) as f64)).collect();
            f.write(&x, &x);
            f.read_at(&mut l, &mut r, Some(ns));
            assert_eq!(l, r);
            out.extend_from_slice(&l);
        }
        assert_eq!(f.jumps.load(Ordering::Relaxed), jumps, "only to start");
        assert_eq!(f.dry.load(Ordering::Relaxed), 0);
        (out, f)
    }

    fn wave(t: f64) -> f32 {
        (t * std::f64::consts::TAU * 440.0 / 48000.0).sin() as f32
    }

    #[test]
    fn a_device_playing_later_or_sooner_is_slid_to_without_a_click() {
        for n in [128usize, 256, 1024] {
            for ms in [3i64, -3, 5] {
                let cycles = 48000 * 4 / n as u64;
                let start = 48000 / n as u64;
                let (out, f) = sine_late(n, &[(start, ms * 1_000_000)], cycles);
                assert_eq!(f.trim(), ms * 48, "{n}, {ms} ms");
                let delay = f.delay() as f64;
                assert_eq!(f.delay(), n + MARGIN as usize + 240, "the reserve holds it");
                // Before, and once there: exactly the frames so far behind
                let from = start as usize * n - 2000;
                assert_eq!(out[from], wave(from as f64 - delay));
                let end = out.len() - 1;
                assert!((out[end] - wave(end as f64 - delay + ms as f64 * 48.0)).abs() < 1e-6);
                // (3 ms in one second and a bit)
                let there = (start as usize * n) + 48000 * ms.unsigned_abs() as usize / 3 + 4800;
                assert!((out[there] - wave(there as f64 - delay + ms as f64 * 48.0)).abs() < 1e-6);
                // No click: a sine's steps throughout (440 Hz: 0.0576 a frame)
                let step = out[3000..].windows(2).map(|w| (w[1] - w[0]).abs()).fold(0.0, f32::max);
                assert!(step < 0.0582, "{n}, {ms} ms: {step}");
                let bend = out[3000..].windows(3).map(|w| (w[2] - 2.0 * w[1] + w[0]).abs())
                    .fold(0.0, f32::max);
                assert!(bend < 0.0045, "{n}, {ms} ms: {bend}");
            }
        }
    }

    #[test]
    fn later_than_the_reserve_the_delay_grows() {
        let f = Feed::new(16384, 2048, 48000);
        f.set_reserve(240);
        f.set_late(100_000_000);
        assert_eq!(f.late(), LATE_MAX_MS * 48);
        f.mark(1_000_000_000);
        let (mut l, mut r) = ([0f32; 256], [0f32; 256]);
        f.read_at(&mut l, &mut r, Some(1_000_000_000));
        assert_eq!(f.delay(), 256 + MARGIN as usize + 960);
        // At once: later still, nothing more
        let f = Feed::new(16384, 2048, 48000);
        f.set_reserve(240);
        for (k, late) in [4_900_000, 6_000_000, 6_300_000, 15_000_000].into_iter().enumerate() {
            f.set_late(late);
            f.mark(1_000_000_000);
            f.read_at(&mut l, &mut r, Some(1_000_000_000));
            assert_eq!(f.delay(), 256 + MARGIN as usize + if k == 0 { 240 } else { 960 });
        }
    }
}
