// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! A real-time thread's rests: never so long at work that it is killed
//!
//! A real-time thread given its priority by RealtimeKit comes with a
//! limit (RLIMIT_RTTIME, 200 ms): the kernel kills the whole process,
//! without a word, once such a thread has run that long without ever
//! sleeping.  A mix that keeps up sleeps at each cycle, waiting for the
//! next one.  One that does not (a speed or a sample rate too much for
//! the machine) finds the next cycle already due each time, and never
//! sleeps.
//!
//! The output's callback therefore asks at each block whether it has to
//! rest (`if_due`): after WORK of processor time without sleeping, it
//! sleeps for REST.  The sound has gaps then in any case; the program
//! lives, and its other threads (the interface, the decoders) get some
//! of the processor, so that what was asked can be undone.  A thread that
//! keeps up never rests.
//!
//! The mixing threads (parallel.rs) need no rest of their own: they sleep
//! when the callback, which gives them their work, does.

use std::cell::Cell;
use std::ffi::{c_int, c_long};
use std::time::Duration;

/// Longest work without sleeping (well below the 200 ms of the limit: a
/// block, or what PipeWire does between two callbacks, comes on top)
const WORK: Duration = Duration::from_millis(50);

/// How long a rest is: a sixth of the time
const REST: Duration = Duration::from_millis(10);

thread_local! {
    /// Times this thread slept, and its processor time then
    static SLEPT: Cell<(u64, Duration)> = const { Cell::new((0, Duration::ZERO)) };
}

/// The calling thread's processor time, and how many times it slept (its
/// voluntary context switches: being preempted is not sleeping, for the
/// limit either)
fn used() -> Option<(Duration, u64)> {
    #[repr(C)]
    #[derive(Default)]
    struct Rusage {
        user: [c_long; 2],
        system: [c_long; 2],
        others: [c_long; 12],
        voluntary: c_long,
        involuntary: c_long,
    }
    extern "C" {
        fn getrusage(who: c_int, usage: *mut Rusage) -> c_int;
    }
    const RUSAGE_THREAD: c_int = 1;
    let mut u = Rusage::default();
    if unsafe { getrusage(RUSAGE_THREAD, &mut u) } != 0 {
        return None;
    }
    let time = |t: [c_long; 2]| Duration::new(t[0] as u64, t[1] as u32 * 1000);
    Some((time(u.user) + time(u.system), u.voluntary as u64))
}

/// Rest if the calling thread is real-time and has worked for long
/// without sleeping: whether it did.  One system call otherwise.
pub fn if_due() -> bool {
    if_due_as(|| crate::parallel::rt_priority().is_some())
}

/// As if_due, with how to tell whether the thread is real-time (tests)
fn if_due_as(real_time: impl Fn() -> bool) -> bool {
    let Some((time, sleeps)) = used() else { return false };
    let (seen, since) = SLEPT.with(|s| s.get());
    if sleeps != seen {
        SLEPT.with(|s| s.set((sleeps, time)));
        return false;
    }
    if time.saturating_sub(since) < WORK {
        return false;
    }
    let rest = real_time();
    if rest {
        std::thread::sleep(REST);
    }
    // (the sleep is seen at the next call; not real-time: asked again
    // after as long)
    SLEPT.with(|s| s.set((sleeps, time)));
    rest
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Instant;

    /// Work for `ms` of processor time by blocks of about 1 ms, asking
    /// at each: the rests, and the longest work without one
    fn work(ms: u64, real_time: bool) -> (u32, Duration) {
        let end = used().unwrap().0 + Duration::from_millis(ms);
        let (mut rests, mut longest) = (0, Duration::ZERO);
        let mut since = used().unwrap().0;
        loop {
            let now = used().unwrap().0;
            longest = longest.max(now - since);
            if now >= end {
                return (rests, longest);
            }
            if if_due_as(|| real_time) {
                rests += 1;
                since = now;
            }
            let t = Instant::now();
            while t.elapsed() < Duration::from_millis(1) {
                std::hint::spin_loop();
            }
        }
    }

    #[test]
    fn a_real_time_thread_never_sleeping_rests() {
        let before = used().unwrap().1;
        let (rests, longest) = work(400, true);
        assert!((5..=8).contains(&rests), "{rests} rests");
        assert!(longest < Duration::from_millis(100), "{longest:?} without a rest");
        // (as the kernel sees it: it slept)
        assert!(used().unwrap().1 - before >= rests as u64);
    }

    #[test]
    fn a_thread_that_sleeps_or_is_not_real_time_never_rests() {
        assert_eq!(work(150, false).0, 0);
        for _ in 0..10 {
            std::thread::sleep(Duration::from_millis(1));
            assert_eq!(work(20, true).0, 0);
        }
    }
}
