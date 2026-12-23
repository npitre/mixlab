// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Mixing the tracks on several threads (see Mixer::render)
//!
//! A block's tracks are independent until they are summed: each has its
//! own chain and buffers.  The pool's helper threads and the calling one
//! (the real-time callback) share them out, each taking the next track not
//! taken (one atomic counter), then the caller sums them in track order:
//! the mix is the same, bit for bit, as when one thread does it all.
//!
//! The caller works too, and waits only for the tracks a helper has
//! already taken: a helper that wakes late finds nothing left, it never
//! holds the caller up.  A helper that has taken a track could be
//! preempted, though: in a real-time callback, helpers are used only once
//! they run at its priority (asked of PipeWire, as for its own threads,
//! see `output::acquire_rt`); until then, or if refused, the caller does
//! it all, as without helpers.  A helper refused asks again later (with
//! a growing wait: RealtimeKit limits requests); refusals are counted
//! (Status::rt_refused).  The helpers are an engine's, kept from one
//! mixer to the next (set_tracks), not asked again each time.
//!
//! Between blocks the helpers spin a little (the next block of the same
//! cycle comes right after: at 4 times the speed, 16 blocks per cycle),
//! then sleep (park) until woken (unpark).  A job is published by its
//! generation, in one word with its size and the next track to take, so
//! that a helper can only ever take a track of the job in force.
//!
//! A track that panics (a bug) is counted done all the same, wherever it
//! ran: the job ends as any other, every track taken done, and the panic
//! is then passed on to the caller (a helper lives on).

use std::sync::atomic::{AtomicBool, AtomicI32, AtomicPtr, AtomicU32, AtomicU64, Ordering};
use std::any::Any;
use std::panic::{catch_unwind, resume_unwind, AssertUnwindSafe};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

/// How long a helper spins for the next job before sleeping
const SPIN: Duration = Duration::from_micros(50);

/// Most items a job shares out (its size and next item take 16 bits
/// each in Shared::state): more are run on the caller alone
const MAX_ITEMS: usize = 0xffff;

/// Most helpers (the machine's cores but one, at most this)
const MAX_HELPERS: usize = 7;

/// A helper refused the real-time priority asks again after this, then
/// twice as long each time, up to RETRY_MAX (RealtimeKit allows a user
/// 25 requests per 20 s by default)
const RETRY_FIRST: Duration = Duration::from_secs(1);
const RETRY_MAX: Duration = Duration::from_secs(64);

/// A job: what to run for each of its items
struct Job<'a> {
    run: &'a (dyn Fn(usize) + Sync),
}

struct Shared {
    /// generation << 32 | items << 16 | next item to take
    state: AtomicU64,
    /// Items done in the current job
    done: AtomicU32,
    /// The current job (on the caller's stack while it runs)
    job: AtomicPtr<Job<'static>>,
    /// A caller is running a job
    busy: AtomicBool,
    quit: AtomicBool,
    /// The real-time priority to run at (the caller's), -1: none
    rt_want: AtomicI32,
    /// The real-time priority each helper has (-1: none)
    have: Vec<AtomicI32>,
    /// Times a helper was refused it
    refused: AtomicU64,
    /// Items done by helpers so far (tests, diagnostics)
    helped: AtomicU64,
    /// An item of the current job panicked: the first one's panic, passed
    /// on to the caller once the job is done
    panicked: AtomicBool,
    panic: Mutex<Option<Box<dyn Any + Send>>>,
    /// How a helper takes a real-time priority (output::acquire_rt; tests
    /// replace it)
    acquire: fn(i32) -> bool,
}

fn pack(generation: u64, items: usize, next: usize) -> u64 {
    generation << 32 | (items as u64) << 16 | next as u64
}

impl Shared {
    /// Take the next item of job `generation`, if any is left
    fn take(&self, generation: u64) -> Option<usize> {
        let mut s = self.state.load(Ordering::Acquire);
        loop {
            let (g, items, next) = (s >> 32, (s >> 16 & 0xffff) as usize, (s & 0xffff) as usize);
            if g != generation || next >= items {
                return None;
            }
            match self.state.compare_exchange_weak(s, s + 1, Ordering::AcqRel, Ordering::Acquire) {
                Ok(_) => return Some(next),
                Err(now) => s = now,
            }
        }
    }

    /// Run item i of the job in force (taken: the job stays until done).
    /// Done even if it panics (kept for the caller).
    fn run(&self, i: usize) {
        let job = self.job.load(Ordering::Acquire);
        // Safety: the caller keeps the job alive until every item taken
        // is done (see Pool::run)
        if let Err(p) = catch_unwind(AssertUnwindSafe(|| unsafe { ((*job).run)(i) })) {
            let mut kept = self.panic.lock().unwrap_or_else(|e| e.into_inner());
            if kept.is_none() {
                *kept = Some(p);
            }
            self.panicked.store(true, Ordering::Release);
        }
        self.done.fetch_add(1, Ordering::Release);
    }
}

/// The helper threads.  A handle: clones share them (an engine's mixers,
/// one after the other), and they go with the last.
#[derive(Clone)]
pub struct Pool {
    inner: Arc<Inner>,
}

struct Inner {
    shared: Arc<Shared>,
    helpers: Vec<JoinHandle<()>>,
    /// How the caller's real-time priority is found (rt_priority; tests
    /// replace it)
    priority: fn() -> Option<i32>,
}

impl Pool {
    /// A pool of `helpers` threads (None: the machine's cores but one)
    pub fn new(helpers: Option<usize>) -> Self {
        Self::with_rt(helpers, rt_priority, crate::output::acquire_rt)
    }

    /// As new, with how the caller's real-time priority is found and how a
    /// helper takes it (tests)
    pub fn with_rt(helpers: Option<usize>, priority: fn() -> Option<i32>,
                   acquire: fn(i32) -> bool) -> Self {
        let count = helpers.unwrap_or_else(|| {
            std::thread::available_parallelism().map_or(1, |n| n.get()).saturating_sub(1)
        }).min(MAX_HELPERS);
        let shared = Arc::new(Shared {
            state: AtomicU64::new(0),
            done: AtomicU32::new(0),
            job: AtomicPtr::new(std::ptr::null_mut()),
            busy: AtomicBool::new(false),
            quit: AtomicBool::new(false),
            rt_want: AtomicI32::new(-1),
            have: (0..count).map(|_| AtomicI32::new(-1)).collect(),
            refused: AtomicU64::new(0),
            helped: AtomicU64::new(0),
            panicked: AtomicBool::new(false),
            panic: Mutex::new(None),
            acquire,
        });
        let helpers = (0..count)
            .map(|i| {
                let shared = shared.clone();
                std::thread::Builder::new()
                    .name(format!("mixengine-mix{i}"))
                    .spawn(move || helper(&shared, i))
                    .expect("cannot start a mixing thread")
            })
            .collect();
        Pool { inner: Arc::new(Inner { shared, helpers, priority }) }
    }

    pub fn helpers(&self) -> usize {
        self.inner.helpers.len()
    }

    /// Items helpers ran so far
    pub fn helped(&self) -> u64 {
        self.inner.shared.helped.load(Ordering::Relaxed)
    }

    /// Times a helper was refused the caller's real-time priority so far
    /// (asked again later)
    pub fn refused(&self) -> u64 {
        self.inner.shared.refused.load(Ordering::Relaxed)
    }

    /// Whether the helpers can take part: the caller is not real-time, or
    /// they all run at its priority.  The caller's is looked up each time
    /// (one system call): it may change under a thread (RealtimeKit acts
    /// from outside), and the caller may be another thread.  Helpers are
    /// asked to take it when it changes.
    fn usable(&self) -> bool {
        let inner = &*self.inner;
        let sh = &*inner.shared;
        let want = (inner.priority)().unwrap_or(-1);
        if sh.rt_want.load(Ordering::Acquire) != want {
            sh.rt_want.store(want, Ordering::Release);
            // (woken to take the priority, with no job)
            for h in &inner.helpers {
                h.thread().unpark();
            }
        }
        want < 0 || sh.have.iter().all(|h| h.load(Ordering::Acquire) == want)
    }

    /// run(i) for every i in 0..items, on the helpers and this thread
    /// (all on this thread if there are none, they cannot take part, or
    /// another thread is running a job of this pool).  Returns once all
    /// are done; if one panicked, then panics as it did.
    pub fn run(&self, items: usize, run: &(dyn Fn(usize) + Sync)) {
        self.run_with(items, run, &mut || false);
    }

    /// As run, the caller doing `own` work of its own as it comes: before
    /// each item it takes, and while it waits for the helpers' (own says
    /// whether it did any; work coming at the end is the caller's to do
    /// after this returns).  If own panics, it is not called again, and
    /// this panics as it did once all items are done.
    pub fn run_with(&self, items: usize, run: &(dyn Fn(usize) + Sync),
                    own: &mut dyn FnMut() -> bool) {
        let inner = &*self.inner;
        let sh = &*inner.shared;
        let serial = || {
            for i in 0..items {
                run(i);
            }
        };
        if items <= 1 || items > MAX_ITEMS || inner.helpers.is_empty() {
            return serial();
        }
        // (one job at a time)
        if sh.busy.swap(true, Ordering::Acquire) {
            return serial();
        }
        if !self.usable() {
            sh.busy.store(false, Ordering::Release);
            return serial();
        }
        let job = Job { run };
        // Safety: the pointer is only used for items of this generation,
        // all done before this returns (below)
        sh.job.store(&job as *const Job as *mut Job<'static>, Ordering::Release);
        sh.done.store(0, Ordering::Relaxed);
        let generation = ((sh.state.load(Ordering::Relaxed) >> 32) + 1) & 0xffff_ffff;
        sh.state.store(pack(generation, items, 0), Ordering::Release);
        for h in &inner.helpers {
            h.thread().unpark();
        }
        // (its panic kept until every item is done: the helpers use the
        // job, on this stack, and what it borrows)
        let mut own_panic = None;
        let mut own = || {
            own_panic.is_none() && catch_unwind(AssertUnwindSafe(&mut *own)).unwrap_or_else(|p| {
                own_panic = Some(p);
                false
            })
        };
        loop {
            own();
            let Some(i) = sh.take(generation) else { break };
            sh.run(i);
        }
        // (the items helpers took, being done)
        while (sh.done.load(Ordering::Acquire) as usize) < items {
            if !own() {
                std::hint::spin_loop();
            }
        }
        sh.job.store(std::ptr::null_mut(), Ordering::Release);
        let panicked = sh.panicked.swap(false, Ordering::AcqRel);
        sh.busy.store(false, Ordering::Release);
        if panicked {
            let p = sh.panic.lock().unwrap_or_else(|e| e.into_inner()).take();
            resume_unwind(p.unwrap_or_else(|| Box::new("a mixing thread panicked")));
        }
        if let Some(p) = own_panic {
            resume_unwind(p);
        }
    }
}

impl Drop for Inner {
    fn drop(&mut self) {
        self.shared.quit.store(true, Ordering::Release);
        for h in &self.helpers {
            h.thread().unpark();
        }
        for h in self.helpers.drain(..) {
            let _ = h.join();
        }
    }
}

/// Helper `me`
fn helper(sh: &Shared, me: usize) {
    // (as the callback: the same results, and no denormal slowdowns)
    let _ftz = crate::dsp::NoDenormals::new();
    let mut seen = sh.state.load(Ordering::Acquire) >> 32;
    // The priority last asked for (-1: none); refused, when to ask again
    let mut asked = -1;
    let mut retry: Option<Instant> = None;
    let mut wait = RETRY_FIRST;
    loop {
        if sh.quit.load(Ordering::Acquire) {
            return;
        }
        let generation = sh.state.load(Ordering::Acquire) >> 32;
        if generation != seen {
            seen = generation;
            while let Some(i) = sh.take(generation) {
                // (counted before it is done: once the caller sees every
                // item done, the count has them all)
                sh.helped.fetch_add(1, Ordering::Relaxed);
                sh.run(i);
            }
            continue;
        }
        // Between jobs: the caller's priority, if it changed, or again if
        // refused (slow: never while a job waits).  What it has is said
        // once it has it: if the caller's changed meanwhile, that is not
        // the one wanted, and this asks again.
        let want = sh.rt_want.load(Ordering::Acquire);
        if want != asked || retry.is_some_and(|t| Instant::now() >= t) {
            if want != asked {
                wait = RETRY_FIRST;
            }
            asked = want;
            retry = None;
            if want >= 0 && sh.have[me].load(Ordering::Acquire) != want {
                if (sh.acquire)(want) {
                    sh.have[me].store(want, Ordering::Release);
                } else {
                    sh.refused.fetch_add(1, Ordering::Relaxed);
                    retry = Some(Instant::now() + wait);
                    wait = (wait * 2).min(RETRY_MAX);
                }
            }
            continue;
        }
        // The next job comes soon (the next block): spin, then sleep
        let start = Instant::now();
        while sh.state.load(Ordering::Acquire) >> 32 == seen && start.elapsed() < SPIN
            && !sh.quit.load(Ordering::Relaxed) {
            std::hint::spin_loop();
        }
        if sh.state.load(Ordering::Acquire) >> 32 == seen
            && sh.rt_want.load(Ordering::Acquire) == asked {
            match retry {
                Some(t) => std::thread::park_timeout(t.saturating_duration_since(Instant::now())),
                None => std::thread::park(),
            }
        }
    }
}

/// The calling thread's real-time priority, if it runs real-time: asked
/// of the kernel (sched_getparam(0): this thread; its priority is 0 unless
/// real-time).  Not pthread_getschedparam: the C library remembers what
/// it last saw of a thread's policy, and misses a change RealtimeKit
/// makes.
pub(crate) fn rt_priority() -> Option<i32> {
    #[repr(C)]
    struct SchedParam {
        priority: std::ffi::c_int,
    }
    extern "C" {
        fn sched_getparam(pid: std::ffi::c_int, param: *mut SchedParam) -> std::ffi::c_int;
    }
    let mut param = SchedParam { priority: 0 };
    let ok = unsafe { sched_getparam(0, &mut param) } == 0;
    (ok && param.priority > 0).then_some(param.priority)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::Mutex;

    #[test]
    fn every_item_runs_once_whatever_the_helpers() {
        for helpers in [0, 1, 3, 7] {
            let pool = Pool::new(Some(helpers));
            for items in [0, 1, 2, 5, 27, 64] {
                for _ in 0..50 {
                    let runs: Vec<AtomicU32> = (0..items).map(|_| AtomicU32::new(0)).collect();
                    pool.run(items, &|i| {
                        runs[i].fetch_add(1, Ordering::Relaxed);
                    });
                    assert!(runs.iter().all(|r| r.load(Ordering::Relaxed) == 1),
                            "{helpers} helpers, {items} items");
                }
            }
        }
    }

    #[test]
    fn more_items_than_a_job_takes_run_too() {
        let pool = Pool::new(Some(3));
        for items in [MAX_ITEMS, MAX_ITEMS + 1, 70_000] {
            let runs: Vec<AtomicU32> = (0..items).map(|_| AtomicU32::new(0)).collect();
            pool.run(items, &|i| {
                runs[i].fetch_add(1, Ordering::Relaxed);
            });
            assert!(runs.iter().all(|r| r.load(Ordering::Relaxed) == 1), "{items} items");
        }
    }

    #[test]
    fn helpers_take_part_and_go_away() {
        let pool = Pool::new(Some(3));
        let threads = Mutex::new(std::collections::HashSet::new());
        for _ in 0..200 {
            pool.run(16, &|_| {
                threads.lock().unwrap().insert(std::thread::current().id());
                // (long enough for helpers to wake and take some)
                let t = Instant::now();
                while t.elapsed() < Duration::from_micros(200) {
                    std::hint::spin_loop();
                }
            });
        }
        assert!(pool.helped() > 0);
        assert!(threads.lock().unwrap().len() > 1);
        drop(pool);   // (joins them: would hang if one did not quit)
    }

    /// Run jobs long enough for helpers to wake and take some: how many
    /// they took
    fn helped_in(pool: &Pool) -> u64 {
        let before = pool.helped();
        for _ in 0..100 {
            pool.run(16, &|_| {
                let t = Instant::now();
                while t.elapsed() < Duration::from_micros(100) {
                    std::hint::spin_loop();
                }
            });
        }
        pool.helped() - before
    }

    #[test]
    fn a_real_time_caller_uses_helpers_only_at_its_priority() {
        // Helpers refused the priority: the real-time caller does it all
        let pool = Pool::with_rt(Some(3), || Some(60), |_| false);
        assert_eq!(helped_in(&pool), 0);
        // Given it: they take part (once each has it)
        let pool = Pool::with_rt(Some(3), || Some(60), |p| p == 60);
        let t = Instant::now();
        while !pool.inner.shared.have.iter().all(|h| h.load(Ordering::Acquire) == 60) {
            pool.run(2, &|_| {});
            assert!(t.elapsed() < Duration::from_secs(5), "the helpers never took the priority");
        }
        assert!(helped_in(&pool) > 0);
        // A caller not real-time: helpers in any case
        let pool = Pool::with_rt(Some(3), || None, |_| false);
        assert!(helped_in(&pool) > 0);
    }

    static NOW_RT: AtomicI32 = AtomicI32::new(-1);
    fn now_rt() -> Option<i32> {
        Some(NOW_RT.load(Ordering::SeqCst)).filter(|&p| p > 0)
    }

    #[test]
    fn a_caller_made_real_time_later_is_seen() {
        // The same thread, first not real-time, then made so (as
        // RealtimeKit does to PipeWire's thread): the helpers, refused the
        // priority, no longer take part
        let pool = Pool::with_rt(Some(3), now_rt, |_| false);
        assert!(helped_in(&pool) > 0);
        NOW_RT.store(60, Ordering::SeqCst);
        assert_eq!(helped_in(&pool), 0);
    }

    static CALLER_RT: AtomicI32 = AtomicI32::new(60);
    static GRANTED: Mutex<Vec<(String, i32)>> = Mutex::new(Vec::new());
    fn caller_rt() -> Option<i32> {
        Some(CALLER_RT.load(Ordering::SeqCst))
    }
    /// Takes a while, as RealtimeKit (a D-Bus call); granted: recorded
    fn slow_acquire(p: i32) -> bool {
        std::thread::sleep(Duration::from_millis(100));
        let me = std::thread::current().name().unwrap().to_string();
        let mut g = GRANTED.lock().unwrap();
        g.retain(|(t, _)| *t != me);
        g.push((me, p));
        true
    }

    #[test]
    fn helpers_are_used_once_they_have_the_priority_wanted_now() {
        // The caller's priority changes while the helpers are still
        // getting the first one: they are used only once they have the
        // second
        let pool = Pool::with_rt(Some(3), caller_rt, slow_acquire);
        pool.run(2, &|_| {});
        std::thread::sleep(Duration::from_millis(20));
        CALLER_RT.store(70, Ordering::SeqCst);
        let wrong = AtomicU32::new(0);
        let t = Instant::now();
        let mut helped = 0;
        while helped == 0 && t.elapsed() < Duration::from_secs(5) {
            let before = pool.helped();
            pool.run(16, &|_| {
                let me = std::thread::current().name().unwrap_or("").to_string();
                if me.starts_with("mixengine-mix")
                    && !GRANTED.lock().unwrap().contains(&(me, 70)) {
                    wrong.fetch_add(1, Ordering::Relaxed);
                }
                busy(100);
            });
            helped = pool.helped() - before;
        }
        assert_eq!(wrong.load(Ordering::Relaxed), 0, "helpers used without the priority");
        assert!(helped > 0, "the helpers were never used");
    }

    static REFUSALS_LEFT: AtomicI32 = AtomicI32::new(3);
    fn refuses_at_first(_: i32) -> bool {
        REFUSALS_LEFT.fetch_sub(1, Ordering::SeqCst) <= 0
    }

    #[test]
    fn a_helper_refused_the_priority_asks_again_later() {
        // (RealtimeKit refuses beyond its rate limit, then grants again)
        let pool = Pool::with_rt(Some(3), || Some(60), refuses_at_first);
        let t = Instant::now();
        let mut helped = 0;
        while helped == 0 {
            assert!(t.elapsed() < Duration::from_secs(10), "never asked again");
            helped = helped_in(&pool);
        }
        assert!(pool.refused() >= 3);
        assert!(t.elapsed() >= RETRY_FIRST);
    }

    #[test]
    fn two_callers_at_once_each_run_their_jobs() {
        // A pool shared (an engine's mixers: one at a time in practice);
        // one caller meanwhile runs its job alone
        let pool = Pool::new(Some(3));
        std::thread::scope(|scope| {
            for _ in 0..2 {
                let pool = pool.clone();
                scope.spawn(move || {
                    for _ in 0..300 {
                        let runs: Vec<AtomicU32> = (0..12).map(|_| AtomicU32::new(0)).collect();
                        pool.run(12, &|i| {
                            busy(20);
                            runs[i].fetch_add(1, Ordering::Relaxed);
                        });
                        assert!(runs.iter().all(|r| r.load(Ordering::Relaxed) == 1));
                    }
                });
            }
        });
        assert!(pool.helped() > 0);
    }

    /// Spin for `us` microseconds (long enough for helpers to take items)
    fn busy(us: u64) {
        let t = Instant::now();
        while t.elapsed() < Duration::from_micros(us) {
            std::hint::spin_loop();
        }
    }

    #[test]
    fn a_panic_on_a_helper_reaches_the_caller() {
        // (on a thread of its own: a caller that never returns fails the
        // test rather than hanging it)
        let (tx, rx) = std::sync::mpsc::channel();
        std::thread::spawn(move || {
            let pool = Pool::new(Some(3));
            let caller = std::thread::current().id();
            let mut caught = 0;
            for _ in 0..20 {
                let r = catch_unwind(AssertUnwindSafe(|| {
                    pool.run(16, &|_| {
                        busy(300);
                        if std::thread::current().id() != caller {
                            panic!("a bug, on a helper");
                        }
                    })
                }));
                caught += r.is_err() as usize;
            }
            // (helpers still there, and the pool as good as new)
            let runs: Vec<AtomicU32> = (0..16).map(|_| AtomicU32::new(0)).collect();
            pool.run(16, &|i| {
                busy(100);
                runs[i].fetch_add(1, Ordering::Relaxed);
            });
            let once = runs.iter().all(|r| r.load(Ordering::Relaxed) == 1);
            tx.send((caught, pool.helped(), once)).unwrap();
        });
        let (caught, helped, once) = rx.recv_timeout(Duration::from_secs(10))
            .expect("the caller never returned");
        assert!(helped > 0 && caught > 0, "helpers never took part ({helped}, {caught})");
        assert!(once);
    }

    #[test]
    fn a_panic_on_the_caller_waits_for_the_helpers() {
        // Pool::run panics only once no item of its job can run any more:
        // nothing runs after, through what the job pointed to
        let pool = Pool::new(Some(3));
        let caller = std::thread::current().id();
        let returned = AtomicBool::new(false);
        let after = AtomicU32::new(0);
        let mut panics = 0;
        for _ in 0..20 {
            let r = catch_unwind(AssertUnwindSafe(|| {
                pool.run(64, &|_| {
                    if std::thread::current().id() == caller {
                        busy(100);
                        panic!("a bug, on the caller");
                    }
                    busy(300);
                    if returned.load(Ordering::SeqCst) {
                        after.fetch_add(1, Ordering::SeqCst);
                    }
                })
            }));
            // (the helpers may have run every item, the caller none: a
            // loaded machine)
            if r.is_ok() {
                continue;
            }
            panics += 1;
            returned.store(true, Ordering::SeqCst);
            std::thread::sleep(Duration::from_millis(5));
            assert_eq!(after.load(Ordering::SeqCst), 0);
            assert!(pool.inner.shared.job.load(Ordering::SeqCst).is_null());
            returned.store(false, Ordering::SeqCst);
        }
        assert!(panics > 0, "the caller never ran an item");
        assert!(pool.helped() > 0);
    }

    #[test]
    fn a_panic_in_the_caller_s_own_work_waits_for_the_items() {
        let pool = Pool::new(Some(3));
        let mut panics = 0;
        for _ in 0..20 {
            let running = AtomicU32::new(0);
            let r = catch_unwind(AssertUnwindSafe(|| {
                pool.run_with(32, &|_| {
                    running.fetch_add(1, Ordering::SeqCst);
                    busy(300);
                    running.fetch_sub(1, Ordering::SeqCst);
                }, &mut || {
                    if running.load(Ordering::SeqCst) > 0 {
                        panic!("a bug, in a bus");
                    }
                    false
                })
            }));
            assert_eq!(running.load(Ordering::SeqCst), 0);
            assert!(!pool.inner.shared.busy.load(Ordering::SeqCst));
            assert!(pool.inner.shared.job.load(Ordering::SeqCst).is_null());
            panics += r.is_err() as u32;
        }
        assert!(panics > 0, "no helper ran beside the caller");
        // (still sharing out work)
        let before = pool.helped();
        pool.run(64, &|_| busy(300));
        assert!(pool.helped() > before);
    }

    #[test]
    fn a_job_waits_for_the_items_helpers_took() {
        // Items finish in any order; run returns only once all are done,
        // and what they wrote is seen
        let pool = Pool::new(Some(3));
        for round in 0..100u32 {
            let out: Vec<AtomicU32> = (0..9).map(|_| AtomicU32::new(0)).collect();
            pool.run(9, &|i| {
                if i % 3 == 0 {
                    std::thread::sleep(Duration::from_micros(300));
                }
                out[i].store(round + i as u32, Ordering::Relaxed);
            });
            for (i, o) in out.iter().enumerate() {
                assert_eq!(o.load(Ordering::Relaxed), round + i as u32);
            }
        }
    }
}
