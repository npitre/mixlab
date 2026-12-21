//! What is heard now: the project position of the sound leaving the
//! speakers, rather than of the frames being mixed
//!
//! Between the mix and the speakers lie the master limiter (its
//! lookahead), the stretcher at speeds other than 1 (its own delay), the
//! audio server's period being filled and the device's buffers.  The
//! real-time side keeps a short history of which project positions went
//! out at which output frame (`History`), and publishes, once per output
//! cycle, the runs heard from the start of the cycle on (`Heard`), with
//! the cycle's time: the control side extrapolates from it to the time
//! it asks (Engine::state).  See docs/technical/ENGINE_DESIGN.md, "What is heard".
//!
//! Without an output (tests, offline drivers) nothing is heard: the
//! position is the mixer's.

use std::sync::atomic::{fence, AtomicBool, AtomicU64, Ordering};

/// Runs remembered: far more than a second of output needs (a run per
/// segment of a 256-frame block at most, consecutive ones merged)
const RUNS: usize = 1024;

/// From output frame `clock` on, the sound is project position `pos`,
/// moving by `rate` per frame (1 forward, -1 backward, the speed through
/// the stretcher, 0 still: silence, a stop, a seek not heard yet)
#[derive(Clone, Copy, Debug, Default, PartialEq)]
struct Run {
    clock: u64,
    pos: f64,
    rate: f64,
}

/// The runs of the output, oldest first (real-time side only: allocated
/// up front)
pub struct History {
    runs: Vec<Run>,
    /// Index of the oldest
    head: usize,
    len: usize,
}

impl Default for History {
    fn default() -> Self {
        Self::new()
    }
}

impl History {
    pub fn new() -> Self {
        History { runs: vec![Run::default(); RUNS], head: 0, len: 0 }
    }

    fn get(&self, i: usize) -> &Run {
        &self.runs[(self.head + i) % RUNS]
    }

    /// From output frame `clock` on, position `pos` at `rate`.  Replaces
    /// the runs from `clock` on (not heard yet: a seek or a stop
    /// supersedes them); continuing the last run merges with it.
    pub fn push(&mut self, clock: u64, pos: f64, rate: f64) {
        while self.len > 0 && self.get(self.len - 1).clock >= clock {
            self.len -= 1;
        }
        if self.len > 0 {
            let last = *self.get(self.len - 1);
            let there = last.pos + (clock - last.clock) as f64 * last.rate;
            if last.rate == rate && (there - pos).abs() < 0.5 {
                return;
            }
        }
        if self.len == RUNS {
            self.head = (self.head + 1) % RUNS;
            self.len -= 1;
        }
        self.runs[(self.head + self.len) % RUNS] = Run { clock, pos, rate };
        self.len += 1;
    }

    /// Output frame `clock`: (position, rate, clock of the next run).
    /// Before the oldest run: the oldest one's start, still.
    pub fn at(&self, clock: u64) -> Option<(f64, f64, Option<u64>)> {
        for i in (0..self.len).rev() {
            let r = self.get(i);
            if r.clock <= clock {
                let next = (i + 1 < self.len).then(|| self.get(i + 1).clock);
                return Some((r.pos + (clock - r.clock) as f64 * r.rate, r.rate, next));
            }
        }
        (self.len > 0).then(|| (self.get(0).pos, 0.0, Some(self.get(0).clock)))
    }

    /// The position at output frame `clock` (None: no history)
    pub fn position(&self, clock: u64) -> Option<f64> {
        self.at(clock).map(|(p, _, _)| p)
    }

    /// What is heard from output frame `clock` until `end`: the runs
    /// there, as (frames after `clock`, position, rate), at most
    /// `out.len()` (the last ones dropped).  Returns how many.
    pub fn runs(&self, clock: u64, end: u64, out: &mut [(u64, f64, f64)]) -> usize {
        let Some((pos, rate, next)) = self.at(clock) else { return 0 };
        if out.is_empty() {
            return 0;
        }
        out[0] = (0, pos, rate);
        let mut k = 1;
        // The runs after the first one, in order
        let first = (0..self.len).find(|&i| Some(self.get(i).clock) == next);
        if let Some(first) = first {
            for i in first..self.len {
                let r = self.get(i);
                if k == out.len() || r.clock >= end {
                    break;
                }
                out[k] = (r.clock - clock, r.pos, r.rate);
                k += 1;
            }
        }
        k
    }
}

/// Runs published per cycle: enough for a cycle of a few blocks (a loop's
/// wrap, a fade-in after a silence, a seek)
pub const PUBLISHED: usize = 8;

/// What is heard from the start of the last output cycle on, published
/// by the real-time side (a sequence lock: one writer, readers retry)
#[derive(Default)]
pub struct Heard {
    seq: AtomicU64,
    timed: AtomicBool,
    /// The cycle's start (monotonic clock, ns), and the sample rate
    cycle: AtomicU64,
    rate: AtomicU64,
    /// How many runs, and how many frames from the cycle's start on they
    /// are known for
    count: AtomicU64,
    valid: AtomicU64,
    /// The runs: frames after the cycle's start, position (f64 bits),
    /// rate (f64 bits)
    runs: [[AtomicU64; 3]; PUBLISHED],
}

/// A reading of `Heard`
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct HeardNow {
    pub cycle_ns: u64,
    pub rate: u32,
    pub valid: u64,
    pub count: usize,
    pub runs: [(u64, f64, f64); PUBLISHED],
}

impl HeardNow {
    /// The position heard at time `now_ns` (monotonic clock; None: at the
    /// cycle's start)
    pub fn at(&self, now_ns: Option<u64>) -> u64 {
        let d = now_ns.map_or(0, |n| {
            let ns = n.saturating_sub(self.cycle_ns) as f64;
            (ns * self.rate as f64 / 1e9).round() as u64
        }).min(self.valid);
        let Some(&(off, pos, rate)) = self.runs[..self.count].iter().rev()
            .find(|r| r.0 <= d) else { return 0 };
        (pos + (d - off) as f64 * rate).round().max(0.0) as u64
    }
}

impl Heard {
    /// Real-time side.  None: no output (nothing heard)
    pub fn publish(&self, now: Option<HeardNow>) {
        let s = self.seq.load(Ordering::Relaxed);
        self.seq.store(s + 1, Ordering::Relaxed);
        fence(Ordering::Release);
        self.timed.store(now.is_some(), Ordering::Relaxed);
        if let Some(h) = now {
            self.cycle.store(h.cycle_ns, Ordering::Relaxed);
            self.rate.store(h.rate as u64, Ordering::Relaxed);
            self.count.store(h.count as u64, Ordering::Relaxed);
            self.valid.store(h.valid, Ordering::Relaxed);
            for (a, r) in self.runs.iter().zip(&h.runs[..h.count]) {
                a[0].store(r.0, Ordering::Relaxed);
                a[1].store(r.1.to_bits(), Ordering::Relaxed);
                a[2].store(r.2.to_bits(), Ordering::Relaxed);
            }
        }
        self.seq.store(s + 2, Ordering::Release);
    }

    /// Control side: the last publication (None: nothing heard)
    pub fn read(&self) -> Option<HeardNow> {
        loop {
            let s1 = self.seq.load(Ordering::Acquire);
            if s1 % 2 == 1 {
                std::hint::spin_loop();
                continue;
            }
            let timed = self.timed.load(Ordering::Relaxed);
            let mut h = HeardNow {
                cycle_ns: self.cycle.load(Ordering::Relaxed),
                rate: self.rate.load(Ordering::Relaxed) as u32,
                valid: self.valid.load(Ordering::Relaxed),
                count: (self.count.load(Ordering::Relaxed) as usize).min(PUBLISHED),
                runs: Default::default(),
            };
            for (r, a) in h.runs[..h.count].iter_mut().zip(&self.runs) {
                *r = (a[0].load(Ordering::Relaxed), f64::from_bits(a[1].load(Ordering::Relaxed)),
                      f64::from_bits(a[2].load(Ordering::Relaxed)));
            }
            fence(Ordering::Acquire);
            if self.seq.load(Ordering::Relaxed) == s1 {
                return timed.then_some(h);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn runs_merge_and_are_superseded() {
        let mut h = History::new();
        h.push(100, 1000.0, 1.0);
        h.push(356, 1256.0, 1.0); // continues: merged
        assert_eq!(h.len, 1);
        h.push(612, 5000.0, 1.0); // a loop's wrap
        assert_eq!(h.at(400), Some((1300.0, 1.0, Some(612))));
        assert_eq!(h.at(700), Some((5088.0, 1.0, None)));
        assert_eq!(h.at(50), Some((1000.0, 0.0, Some(100))));
        // A stop at 500 heard: what follows is superseded
        h.push(500, 1400.0, 0.0);
        assert_eq!(h.len, 2);
        assert_eq!(h.position(800), Some(1400.0));
        // Backward from there
        h.push(900, 1400.0, -1.0);
        assert_eq!(h.position(1000), Some(1300.0));
    }

    #[test]
    fn oldest_runs_go_when_full() {
        let mut h = History::new();
        for i in 0..(RUNS as u64 + 10) {
            h.push(i * 10, (i * 1000) as f64, 1.0);
        }
        assert_eq!(h.len, RUNS);
        assert_eq!(h.position(15), Some(10_000.0)); // before the oldest
    }

    #[test]
    fn the_runs_of_a_cycle_are_published() {
        let mut hist = History::new();
        hist.push(0, 900.0, 0.0);
        hist.push(100, 1000.0, 1.0);
        hist.push(400, 5000.0, 1.0);
        hist.push(2000, 7000.0, -1.0);
        // 1000 frames a second: a frame is 1 ms
        let t0 = 5_000_000_000;
        let ms = |f: u64| t0 + f * 1_000_000;
        let mut h = HeardNow { cycle_ns: t0, rate: 1000, valid: 1000, ..Default::default() };
        h.count = hist.runs(200, 1200, &mut h.runs);
        assert_eq!(&h.runs[..h.count], &[(0, 1100.0, 1.0), (200, 5000.0, 1.0)]);
        assert_eq!(h.at(None), 1100);
        assert_eq!(h.at(Some(t0)), 1100);
        assert_eq!(h.at(Some(ms(31))), 1131);
        assert_eq!(h.at(Some(ms(31) + 400_000)), 1131); // rounded to the frame
        assert_eq!(h.at(Some(ms(311))), 5111); // past the wrap
        assert_eq!(h.at(Some(ms(5000))), 5800); // no further than known
        assert_eq!(h.at(Some(t0 - 10_000_000)), 1100); // before the cycle
        // From before the oldest run
        let mut runs = [(0, 0.0, 0.0); 2];
        assert_eq!(hist.runs(0, 5000, &mut runs), 2); // as many as there is room for
        assert_eq!(runs, [(0, 900.0, 0.0), (100, 1000.0, 1.0)]);
        let heard = Heard::default();
        assert_eq!(heard.read(), None);
        heard.publish(Some(h));
        assert_eq!(heard.read(), Some(h));
        heard.publish(None);
        assert_eq!(heard.read(), None);
    }
}
