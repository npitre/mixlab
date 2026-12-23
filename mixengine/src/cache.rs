// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Decoded-audio cache: rows of pages, decoder scheduling and eviction
//!
//! See docs/technical/ENGINE_DESIGN.md, "Disk streaming and cache".  Row r holds page
//! r (PAGE frames) of every track: one entry per channel, naming a page of
//! the pool, or the shared zero page (silence: a piece's track outside its
//! window, or a page decoded as pure silence), so that the memory a row
//! takes is that of the channels that sound in it.
//!
//! Sharing with the real-time thread: each row has one atomic `state`
//! packing a generation and the number of tracks decoded.  Workers take
//! pages for a track, name them in its entries, write them, and increment
//! the count with release ordering.  The real-time thread loads the state
//! with acquire ordering and reads only complete rows; reading an entry,
//! it loads the state again: a row evicted meanwhile (a new generation)
//! reads as silence, so that a reader can never pair a complete row with
//! pages taken for its next generation.
//!
//! Eviction starts a row's next generation (no track decoded) and retires
//! its pages with the current tick; the real-time thread increments the
//! tick at the start of every callback, and a page is reused only once the
//! tick has advanced by 2, i.e. once any callback that could have loaded
//! the old state is over.

use std::cell::UnsafeCell;
use std::ops::Range;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, AtomicUsize, Ordering};
use std::sync::{Arc, Condvar, Mutex, MutexGuard, OnceLock};
use std::thread::{JoinHandle, Thread};
use std::time::Duration;

use crate::bail;
use crate::error::Result;
use crate::source::Source;

/// Frames per page
pub const PAGE: usize = 16384;
/// An entry naming no page (not decoded)
const NO_PAGE: u32 = u32::MAX;
/// An entry naming the shared zero page
const ZERO_PAGE: u32 = u32::MAX - 1;

/// The shared zero page: every silent page of every row
static ZEROS: [f32; PAGE] = [0.0; PAGE];

fn pack(generation: u32, done: u32) -> u64 {
    (generation as u64) << 32 | done as u64
}

fn unpack(state: u64) -> (u32, u32) {
    ((state >> 32) as u32, state as u32)
}

/// Where each track's channels are in a row
#[derive(Clone, Debug)]
pub struct Layout {
    pub channels: Vec<usize>,
    /// First channel of each track in a row
    pub offsets: Vec<usize>,
    /// Channels per row
    pub stride: usize,
    /// Project length in frames (the longest track)
    pub frames: u64,
    pub rows: usize,
}

impl Layout {
    pub fn new(channels: Vec<usize>, frames: u64) -> Self {
        let mut offsets = Vec::with_capacity(channels.len());
        let mut stride = 0;
        for &c in &channels {
            offsets.push(stride);
            stride += c;
        }
        let rows = frames.div_ceil(PAGE as u64) as usize;
        Layout { channels, offsets, stride, frames, rows }
    }

    pub fn tracks(&self) -> usize {
        self.channels.len()
    }

    /// Floats a row takes when every channel sounds in it
    pub fn row_floats(&self) -> usize {
        self.stride * PAGE
    }
}

struct RowEntry {
    /// Generation and tracks decoded (pack)
    state: AtomicU64,
    last_used: AtomicU64,
}

/// Cache memory and row table, shared with the real-time thread
pub struct Cache {
    pub layout: Layout,
    /// The pool: npages pages of PAGE frames
    mem: Box<[UnsafeCell<f32>]>,
    npages: usize,
    rows: Box<[RowEntry]>,
    /// Each row's entries: pages[row * stride + channel] (a page of the
    /// pool, ZERO_PAGE or NO_PAGE)
    pages: Box<[AtomicU32]>,
    /// Rows that fit in the pool, each taking as many pages as the most
    /// any row may need (see Sched::new): what read-ahead, loops and holds
    /// are measured against
    capacity: AtomicUsize,
    /// Incremented by the real-time thread at the start of every callback
    pub tick: AtomicU64,
    /// False when no real-time thread runs: retired buffers are free at once
    pub rt_active: AtomicBool,
    /// How the real-time thread wakes the decoders when what it publishes
    /// changes (see Bell)
    pub bell: Bell,
}

/// How far the playhead moves before the real-time thread rings the bell:
/// the decoders learn of a page coming into the read-ahead within this
/// many frames of it, far less than the read-ahead (at least a page)
pub const BELL_FRAMES: u64 = PAGE as u64 / 8;

/// The real-time thread's way of waking the decoders without a lock or a
/// wait: what it publishes (the playhead, a seek done, how far the mixer
/// reads) changing in a way the decoders act on, or buffers they retired
/// coming free, it unparks the watcher (see Decoders::watch), which wakes
/// a worker.  Nothing changing, nothing wakes: a stopped engine's decoders
/// sleep until something does.
pub struct Bell {
    watcher: OnceLock<Thread>,
    /// What was published when the bell last rang: the playhead in steps
    /// of BELL_FRAMES, the last seek done, how far ahead and behind the
    /// mixer reads
    rang: [AtomicU64; 4],
    /// The tick from which the oldest retired buffer comes free (0: none
    /// waiting); set by the decoders, cleared by the real-time thread as
    /// it rings
    at_tick: AtomicU64,
}

impl Bell {
    fn new() -> Self {
        Bell { watcher: OnceLock::new(), rang: Default::default(), at_tick: AtomicU64::new(0) }
    }

    /// From the real-time thread, once it published a cycle's playhead,
    /// seek done and read distances, and at tick `tick`: rings if they
    /// changed since it last rang, or if retired buffers came free
    /// (real-time safe: atomics, and a futex wake only when the watcher
    /// sleeps); whether it rang
    pub fn published(&self, playhead: u64, seek_done: u64, ahead: u64, behind: u64,
                     tick: u64) -> bool {
        let mut ring = false;
        for (rang, now) in self.rang.iter().zip([playhead / BELL_FRAMES, seek_done, ahead, behind]) {
            if rang.load(Ordering::Relaxed) != now {
                rang.store(now, Ordering::Relaxed);
                ring = true;
            }
        }
        let at = self.at_tick.load(Ordering::Acquire);
        if at != 0 && tick >= at
            && self.at_tick.compare_exchange(at, 0, Ordering::AcqRel, Ordering::Relaxed).is_ok() {
            ring = true;
        }
        if ring {
            self.ring();
        }
        ring
    }

    /// Wake the watcher (from any thread)
    pub fn ring(&self) {
        if let Some(t) = self.watcher.get() {
            t.unpark();
        }
    }
}

// Buffers are written only by the worker that decodes a page, into its own
// region, before publishing it; complete rows are read-only until evicted.
unsafe impl Sync for Cache {}
unsafe impl Send for Cache {}

/// A complete row, valid until the end of the current callback
#[derive(Clone, Copy)]
pub struct Row<'a> {
    cache: &'a Cache,
    r: usize,
    /// The row's state when found complete
    state: u64,
}

impl<'a> Row<'a> {
    /// The page of channel c of track t
    fn page(&self, t: usize, c: usize) -> u32 {
        let layout = &self.cache.layout;
        let page = self.cache.pages[self.r * layout.stride + layout.offsets[t] + c]
            .load(Ordering::Acquire);
        // (evicted since: silence, rather than pages perhaps taken for
        // its next generation)
        if self.cache.rows[self.r].state.load(Ordering::Acquire) != self.state {
            return ZERO_PAGE;
        }
        page
    }

    /// Channel c of track t: PAGE frames
    pub fn channel(&self, t: usize, c: usize) -> &'a [f32] {
        match self.page(t, c) {
            page if page >= ZERO_PAGE => &ZEROS,
            // Safety: a complete row's pages are not written until retired
            // and reclaimed, two ticks after its eviction
            page => unsafe {
                std::slice::from_raw_parts(self.cache.page_ptr(page) as *const f32, PAGE)
            },
        }
    }

    /// Whether track t is silent in this row (the shared zero page for
    /// all its channels)
    pub fn silent(&self, t: usize) -> bool {
        (0..self.cache.layout.channels[t]).all(|c| self.page(t, c) >= ZERO_PAGE)
    }
}

impl Cache {
    /// A cache of about budget_bytes, at least 4 rows of every channel
    pub fn new(layout: Layout, budget_bytes: usize) -> Self {
        let stride = layout.stride;
        let npages = if stride == 0 { 0 } else { (budget_bytes / 4 / PAGE).max(4 * stride) };
        // Zeroed allocation (calloc): the OS provides the pages lazily, so a
        // large budget costs nothing until used.  UnsafeCell<f32> has the
        // layout of f32.
        let mem: Box<[f32]> = vec![0f32; npages * PAGE].into_boxed_slice();
        let mem = unsafe { Box::from_raw(Box::into_raw(mem) as *mut [UnsafeCell<f32>]) };
        let rows = (0..layout.rows)
            .map(|_| RowEntry { state: AtomicU64::new(pack(0, 0)), last_used: AtomicU64::new(0) })
            .collect();
        let pages = (0..layout.rows * stride).map(|_| AtomicU32::new(NO_PAGE)).collect();
        let capacity = AtomicUsize::new(npages.checked_div(stride).unwrap_or(0));
        Cache { layout, mem, npages, rows, pages, capacity, tick: AtomicU64::new(0),
                rt_active: AtomicBool::new(false), bell: Bell::new() }
    }

    /// Rows the cache can keep (see capacity)
    pub fn capacity(&self) -> usize {
        self.capacity.load(Ordering::Relaxed)
    }

    /// Pages in the pool
    pub fn pages(&self) -> usize {
        self.npages
    }

    /// The row if every track's page is decoded (real-time safe)
    pub fn complete_row(&self, r: usize) -> Option<Row<'_>> {
        let entry = self.rows.get(r)?;
        let state = entry.state.load(Ordering::SeqCst);
        if unpack(state).1 as usize != self.layout.tracks() || self.layout.tracks() == 0 {
            return None;
        }
        Some(Row { cache: self, r, state })
    }

    /// Whether every row overlapping frames [start, end) is complete.
    /// Frames past the end of the project count as ready (silence).
    pub fn ready(&self, start: u64, end: u64) -> bool {
        let end = end.min(self.layout.frames);
        if start >= end {
            return true;
        }
        let r0 = (start / PAGE as u64) as usize;
        let r1 = ((end - 1) / PAGE as u64) as usize;
        (r0..=r1).all(|r| self.complete_row(r).is_some())
    }

    /// Record that the real-time thread played from row r
    pub fn touch(&self, r: usize) {
        if let Some(e) = self.rows.get(r) {
            e.last_used.store(self.tick.load(Ordering::Relaxed), Ordering::Relaxed);
        }
    }

    fn page_ptr(&self, page: u32) -> *mut f32 {
        unsafe { self.mem_ptr().add(page as usize * PAGE) }
    }

    /// The entry of channel c of track t in row r
    fn entry(&self, r: usize, t: usize, c: usize) -> &AtomicU32 {
        &self.pages[r * self.layout.stride + self.layout.offsets[t] + c]
    }

    /// The whole memory (a pointer from one element would only cover it)
    fn mem_ptr(&self) -> *mut f32 {
        UnsafeCell::raw_get(self.mem.as_ptr())
    }
}

/// What the decoders should work on, given the transport state
#[derive(Clone, Debug, Default)]
pub struct View {
    pub playhead: u64,
    /// Pending seek target
    pub target: Option<u64>,
    pub looping: Option<(u64, u64)>,
    /// Extra ranges to keep (marker neighbourhoods), decoded last
    pub pins: Vec<(u64, u64)>,
    /// Frames the mixer reads beyond a position, its effects' latencies
    /// compensated: read ahead that much further.  The most of what the
    /// engine expects (Sched::latency) and what the mixer reports
    /// (Decoders::reads_ahead), see Decoders::refresh.
    pub latency: u64,
    /// Frames before a position the mixer reads when starting there (see
    /// Decoders::reads_behind): decoded first after the position's page
    pub behind: u64,
}

/// Rows to decode, most urgent first, and the rows that must not be
/// evicted: at most `max_pinned`, the least urgent left out (a loop or
/// pins larger than the cache would otherwise leave no row to decode into).
/// First the frames held for another thread (holds: see Hold), then the
/// read-ahead, the loop, the pins.  A row wanted twice (the read-ahead
/// within a loop, a loop's rendering held over the loop) counts once.
pub fn wanted_rows(view: &View, layout: &Layout, readahead: u64, max_pinned: usize,
                   holds: &[(u64, u64)]) -> (Vec<usize>, Vec<bool>) {
    let rows = layout.rows;
    let mut order = Vec::new();
    let mut pinned = vec![false; rows];
    let mut add = |order: &mut Vec<usize>, pinned: &mut Vec<bool>, frames: Range<u64>| {
        let end = frames.end.min(layout.frames);
        if frames.start >= end {
            return;
        }
        let r0 = (frames.start / PAGE as u64) as usize;
        let r1 = ((end - 1) / PAGE as u64) as usize;
        let last = r1.min(rows.saturating_sub(1));
        for (r, p) in pinned.iter_mut().enumerate().take(last + 1).skip(r0) {
            if order.len() >= max_pinned {
                return;
            }
            if !*p {
                *p = true;
                order.push(r);
            }
        }
    };
    // Read-ahead from a position, following the loop if any
    let ahead = |order: &mut Vec<usize>, pinned: &mut Vec<bool>, add: &mut AddRows<'_>,
                 from: u64| {
        match view.looping {
            Some((s, e)) if from >= s && from < e => {
                let mut left = readahead + view.latency;
                let mut pos = from;
                while left > 0 {
                    let n = left.min(e - pos);
                    add(order, pinned, pos..pos + n);
                    left -= n;
                    pos += n;
                    if pos >= e {
                        pos = s;
                    }
                    if e - s <= n && pos == s && left > 0 && n == e - s {
                        break; // the whole loop is in
                    }
                }
            }
            _ => add(order, pinned, from..from + readahead + view.latency),
        }
    };
    // The page playing now (or about to, at the target) before the holds:
    // a long one is decoded after it, not before (see Decoders::hold, which
    // leaves room for it)
    let now = view.target.unwrap_or(view.playhead);
    add(&mut order, &mut pinned, now..now + 1);
    // The holds before the rows behind: a hold's rows are read by another
    // thread (CachedSource) with no grace period, so they must stay pinned
    // whatever happens to the rows behind since the hold was given; a row
    // behind left out is only a row the real-time thread may wait for
    for &(start, end) in holds {
        add(&mut order, &mut pinned, start..end);
    }
    if view.behind > 0 {
        let (first, second) = match view.looping {
            // (a loop's start is preceded by its end)
            Some((s, e)) if now >= s && now < e && now - s < view.behind => {
                (s..now, Some(e.saturating_sub(view.behind - (now - s))..e))
            }
            _ => (now.saturating_sub(view.behind)..now, None),
        };
        for range in std::iter::once(first).chain(second) {
            add(&mut order, &mut pinned, range);
        }
    }
    if let Some(t) = view.target {
        ahead(&mut order, &mut pinned, &mut add, t);
        // The old position keeps playing until the switch
        add(&mut order, &mut pinned,
            view.playhead..view.playhead + PAGE as u64 + view.latency);
    } else {
        ahead(&mut order, &mut pinned, &mut add, view.playhead);
    }
    if let Some((s, e)) = view.looping {
        add(&mut order, &mut pinned, s..e);
    }
    for &(s, e) in &view.pins {
        add(&mut order, &mut pinned, s..e);
    }
    (order, pinned)
}

/// wanted_rows' adding of a range of frames' rows (order, pinned, frames)
type AddRows<'a> = dyn FnMut(&mut Vec<usize>, &mut Vec<bool>, Range<u64>) + 'a;

/// A decoding job: page `row` of track `track`
pub struct Job {
    pub row: usize,
    pub track: usize,
    /// The pages it writes, one per channel
    pages: Vec<u32>,
    source: Box<dyn Source>,
    /// Whether the page came out pure silence (run_job): its pages then
    /// go back to the pool, the shared zero page named instead
    silent: bool,
}

/// Decoder-side bookkeeping, under the scheduler mutex
pub struct Sched {
    /// Each track's window (Source::window): its pages outside it are
    /// silence, written without a job (a piece's track, between passages)
    windows: Vec<Option<(u64, u64)>>,
    sources: Vec<Option<Box<dyn Source>>>,
    /// done[row * tracks + track]
    done: Vec<bool>,
    busy: Vec<bool>,
    /// Jobs in progress per row
    writers: Vec<u32>,
    /// Pages of the pool each row names
    held: Vec<u32>,
    free: Vec<u32>,
    retired: Vec<(u32, u64)>,
    pub view: View,
    /// Sequence number of the pending seek (view.target)
    pub target_seq: u64,
    pub readahead: u64,
    /// How far beyond a position the engine expects the mixer to read, from
    /// the effects' latencies when their chains were made (see View::latency)
    pub latency: u64,
    pub errors: Vec<String>,
    pub quit: bool,
    /// Statistics: pages decoded, rows evicted
    pub decoded: u64,
    pub evicted: u64,
    /// Frames held for another thread to read (see Hold): (id, start, end)
    holds: Vec<(u64, u64, u64)>,
    next_hold: u64,
    /// Threads waiting for pages (see Decoders::wait_rows): a page
    /// published is announced only then
    waiting: usize,
    /// Whether next_job published pages of silence by itself: with no job
    /// to finish after them, they are announced by its caller (see
    /// Decoders::next_job)
    silenced: bool,
}

impl Sched {
    pub fn new(cache: &Cache, sources: Vec<Box<dyn Source>>, readahead: u64) -> Self {
        let n = cache.layout.rows * cache.layout.tracks();
        let windows: Vec<Option<(u64, u64)>> = sources.iter().map(|s| s.window()).collect();
        cache.capacity.store(capacity(cache, &windows), Ordering::Relaxed);
        let mut s = Sched {
            windows,
            sources: sources.into_iter().map(Some).collect(),
            done: vec![false; n],
            busy: vec![false; n],
            writers: vec![0; cache.layout.rows],
            held: vec![0; cache.layout.rows],
            free: (0..cache.npages as u32).rev().collect(),
            retired: Vec::new(),
            view: View::default(),
            target_seq: 0,
            readahead: 0,
            latency: 0,
            errors: Vec::new(),
            quit: false,
            decoded: 0,
            evicted: 0,
            holds: Vec::new(),
            next_hold: 0,
            waiting: 0,
            silenced: false,
        };
        s.set_readahead(cache, readahead);
        s
    }

    /// Set the read-ahead window (frames), at most half the cache
    pub fn set_readahead(&mut self, cache: &Cache, frames: u64) {
        let max = (cache.capacity() / 2) as u64 * PAGE as u64;
        self.readahead = frames.min(max).max(PAGE as u64);
    }

    fn reclaim(&mut self, cache: &Cache) {
        let tick = cache.tick.load(Ordering::SeqCst);
        let active = cache.rt_active.load(Ordering::SeqCst);
        let free = &mut self.free;
        self.retired.retain(|&(buf, t)| {
            if !active || tick >= t + 2 {
                free.push(buf);
                false
            } else {
                true
            }
        });
        self.ring_when_free(cache);
    }

    /// Buffers still retired: the real-time thread rings once the oldest
    /// comes free, so that a job waiting for a buffer gets it
    fn ring_when_free(&self, cache: &Cache) {
        if let Some(t) = self.retired.iter().map(|&(_, t)| t + 2).min() {
            cache.bell.at_tick.store(t, Ordering::Release);
        }
    }

    /// Evict least recently used rows until `want` pages are free or
    /// retired (or nothing more can go): rows naming pages of the pool
    /// only (a silent row costs nothing kept)
    fn evict(&mut self, cache: &Cache, pinned: &[bool], want: usize) {
        let tracks = cache.layout.tracks();
        let stride = cache.layout.stride;
        let mut need = want.saturating_sub(self.free.len() + self.retired.len());
        if need == 0 {
            return;
        }
        let mut candidates: Vec<(u64, usize)> = (0..cache.layout.rows)
            .filter(|&r| !pinned[r] && self.writers[r] == 0 && self.held[r] > 0)
            .map(|r| (cache.rows[r].last_used.load(Ordering::Relaxed), r))
            .collect();
        candidates.sort_unstable();
        let tick = cache.tick.load(Ordering::SeqCst);
        for &(_, r) in &candidates {
            if need == 0 {
                break;
            }
            // The next generation first: a reader then takes the pages it
            // may still load for silence (see Row::page)
            let (generation, _) = unpack(cache.rows[r].state.load(Ordering::SeqCst));
            cache.rows[r].state.store(pack(generation.wrapping_add(1), 0), Ordering::SeqCst);
            let at = cache.tick.load(Ordering::SeqCst).max(tick);
            for e in &cache.pages[r * stride..(r + 1) * stride] {
                let page = e.swap(NO_PAGE, Ordering::SeqCst);
                if page < ZERO_PAGE {
                    self.retired.push((page, at));
                }
            }
            self.done[r * tracks..(r + 1) * tracks].fill(false);
            need = need.saturating_sub(self.held[r] as usize);
            self.held[r] = 0;
            self.evicted += 1;
        }
        self.ring_when_free(cache);
    }

    /// n free pages, evicting if needed
    fn alloc(&mut self, cache: &Cache, pinned: &[bool], n: usize) -> Option<Vec<u32>> {
        self.reclaim(cache);
        if self.free.len() < n {
            // Evict in batches: up to 5% of the cache at once
            let batch = (cache.npages / 20).max(n);
            self.evict(cache, pinned, batch);
            self.reclaim(cache);
        }
        if self.free.len() < n {
            return None;
        }
        Some(self.free.split_off(self.free.len() - n))
    }

    /// The most urgent job, if any can start now
    pub fn next_job(&mut self, cache: &Cache) -> Option<Job> {
        let tracks = cache.layout.tracks();
        if tracks == 0 {
            return None;
        }
        self.reclaim(cache);
        let holds: Vec<(u64, u64)> = self.holds.iter().map(|&(_, s, e)| (s, e)).collect();
        let (order, pinned) = wanted_rows(&self.view, &cache.layout, self.readahead,
                                          max_pinned(cache), &holds);
        for r in order {
            for t in 0..tracks {
                let i = r * tracks + t;
                if self.done[i] || self.busy[i] || self.sources[t].is_none() {
                    continue;
                }
                let channels = cache.layout.channels[t];
                if !overlaps(self.windows[t], r) {
                    // (outside its window: silence, at once, no page taken)
                    for c in 0..channels {
                        cache.entry(r, t, c).store(ZERO_PAGE, Ordering::Release);
                    }
                    self.done[i] = true;
                    self.decoded += 1;
                    self.silenced = true;
                    cache.rows[r].state.fetch_add(1, Ordering::Release);
                    continue;
                }
                let pages = self.alloc(cache, &pinned, channels)?;
                if self.held[r] == 0 {
                    cache.rows[r].last_used.store(cache.tick.load(Ordering::Relaxed), Ordering::Relaxed);
                }
                self.held[r] += channels as u32;
                for (c, &page) in pages.iter().enumerate() {
                    cache.entry(r, t, c).store(page, Ordering::Release);
                }
                self.busy[i] = true;
                self.writers[r] += 1;
                let source = self.sources[t].take().unwrap();
                return Some(Job { row: r, track: t, pages, source, silent: false });
            }
        }
        None
    }

    /// Record a finished job and publish its page
    pub fn finish(&mut self, cache: &Cache, job: Job, result: Result<()>) {
        let tracks = cache.layout.tracks();
        let i = job.row * tracks + job.track;
        if let Err(e) = result {
            // The page holds silence; keep playing rather than stall
            self.errors.push(format!("track {} page {}: {}", job.track, job.row, e));
        }
        if job.silent {
            // (its pages back to the pool at once: read by nobody, the
            // track not done)
            for (c, &page) in job.pages.iter().enumerate() {
                cache.entry(job.row, job.track, c).store(ZERO_PAGE, Ordering::Release);
                self.free.push(page);
            }
            self.held[job.row] -= job.pages.len() as u32;
        }
        self.sources[job.track] = Some(job.source);
        self.busy[i] = false;
        self.done[i] = true;
        self.writers[job.row] -= 1;
        self.decoded += 1;
        cache.rows[job.row].state.fetch_add(1, Ordering::Release);
    }

    /// Whether track t's page of row r is decoded (tests)
    pub fn is_done(&self, cache: &Cache, r: usize, t: usize) -> bool {
        self.done[r * cache.layout.tracks() + t]
    }

    /// Pages of the pool free (not named by any row, nor retired)
    pub fn free_pages(&self) -> usize {
        self.free.len()
    }

    /// Pages of the pool the rows name
    pub fn pages_held(&self) -> usize {
        self.held.iter().map(|&h| h as usize).sum()
    }
}

/// Whether row r overlaps a track's window (no window: everywhere)
fn overlaps(window: Option<(u64, u64)>, r: usize) -> bool {
    let first = r as u64 * PAGE as u64;
    window.map_or(true, |(s, e)| first + PAGE as u64 > s && first < e)
}

/// Rows the pool holds, each taking the most pages any row may need: the
/// channels of the tracks whose windows overlap it (a project of pieces
/// needs far fewer than all its channels in any row)
fn capacity(cache: &Cache, windows: &[Option<(u64, u64)>]) -> usize {
    let layout = &cache.layout;
    if layout.stride == 0 {
        return 0;
    }
    // (counted as differences along the rows: +channels where a window
    // starts, -channels after it ends)
    let mut diff = vec![0i64; layout.rows + 1];
    for (t, w) in windows.iter().enumerate() {
        let ch = layout.channels[t] as i64;
        let (a, b) = match *w {
            None => (0, layout.rows),
            Some((s, e)) => {
                let a = (s / PAGE as u64) as usize;
                let b = (e.div_ceil(PAGE as u64) as usize).min(layout.rows);
                if a >= b {
                    continue;
                }
                (a, b)
            }
        };
        diff[a] += ch;
        diff[b] -= ch;
    }
    let mut most = 1;
    let mut at = 0;
    for d in &diff[..layout.rows] {
        at += d;
        most = most.max(at as usize);
    }
    (cache.npages / most).max(1)
}

/// Rows that may be kept from eviction at once (wanted_rows): 3/4 of the
/// cache, so that a quarter can always be evicted to decode into
fn max_pinned(cache: &Cache) -> usize {
    (cache.capacity() * 3 / 4).max(1)
}

/// The rows overlapping frames [start, end), within the project
fn rows_of(layout: &Layout, start: u64, end: u64) -> Range<usize> {
    let end = end.min(layout.frames);
    if start >= end {
        return 0..0;
    }
    (start / PAGE as u64) as usize..((end - 1) / PAGE as u64) as usize + 1
}

/// Frames [start, end) held in the cache for a thread other than the
/// real-time one (a loop's rendering): its rows are decoded first and not
/// evicted until the hold is dropped, so that they can be read safely
/// (an evicted buffer is reused once the real-time thread's callbacks have
/// moved on, which says nothing about other threads)
pub struct Hold {
    decoders: Arc<Decoders>,
    id: u64,
    pub start: u64,
    pub end: u64,
}

impl Drop for Hold {
    fn drop(&mut self) {
        self.decoders.lock().holds.retain(|h| h.0 != self.id);
    }
}

/// One track read from held rows of the cache (at the project rate), as a
/// file would be: waits for rows not decoded yet.  Reading outside the
/// hold is an error.
pub struct CachedSource {
    hold: Arc<Hold>,
    track: usize,
    rate: u32,
    pos: u64,
}

/// How long a read waits for the decoders (they may be stopped: the
/// tracks replaced meanwhile)
const HOLD_WAIT: Duration = Duration::from_secs(20);

impl CachedSource {
    pub fn new(hold: Arc<Hold>, track: usize, rate: u32) -> Self {
        CachedSource { pos: hold.start, hold, track, rate }
    }
}

impl Source for CachedSource {
    fn channels(&self) -> usize {
        self.hold.decoders.cache.layout.channels[self.track]
    }

    fn sample_rate(&self) -> u32 {
        self.rate
    }

    fn frames(&self) -> u64 {
        self.hold.decoders.cache.layout.frames
    }

    fn position(&self) -> u64 {
        self.pos
    }

    fn seek(&mut self, frame: u64) -> Result<()> {
        self.pos = frame;
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        let decoders = &self.hold.decoders;
        let cache = &decoders.cache;
        let n = out.first().map_or(0, |o| o.len());
        let end = (self.pos + n as u64).min(cache.layout.frames);
        if self.pos >= end {
            return Ok(0);
        }
        if self.pos < self.hold.start || end > self.hold.end {
            bail!("frames {}..{} read outside the cache's hold ({}..{})", self.pos, end,
                  self.hold.start, self.hold.end);
        }
        let mut at = 0;
        while self.pos < end {
            let r = (self.pos / PAGE as u64) as usize;
            let off = (self.pos % PAGE as u64) as usize;
            let m = (PAGE - off).min((end - self.pos) as usize);
            if cache.complete_row(r).is_none()
                && !decoders.wait_rows(HOLD_WAIT, |_| cache.complete_row(r).is_some()) {
                bail!("row {r} not decoded (the decoders stopped)");
            }
            let row = cache.complete_row(r).expect("a held row stays decoded");
            // (used, as when played: evicted no sooner)
            cache.touch(r);
            // Safety: a held row is not evicted, so its buffer stays as
            // published until the hold is dropped
            for (c, o) in out.iter_mut().enumerate() {
                o[at..at + m].copy_from_slice(&row.channel(self.track, c)[off..off + m]);
            }
            at += m;
            self.pos += m as u64;
        }
        Ok(at)
    }
}

/// Decode a job's page into its row buffer (no lock held)
/// run_job, a panic in it (a decoder's bug, a damaged file) made an
/// error: the job is then finished as any failed one (its page silent,
/// the error said), its track's source given back.  Unwinding out of the
/// worker instead left the job's track checked out and its row pinned:
/// that track never decoded again, the session silent for good.
fn run_job_caught(cache: &Cache, job: &mut Job) -> Result<()> {
    std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| run_job(cache, job)))
        .unwrap_or_else(|panic| {
            // (the page silent: a panic may have left it half written, or
            // holding what the pages held before)
            job.silent = true;
            let why = panic.downcast_ref::<&str>().map(|s| s.to_string())
                .or_else(|| panic.downcast_ref::<String>().cloned())
                .unwrap_or_else(|| "a panic".into());
            Err(crate::error::Error(format!("decoding failed: {why}")))
        })
}

pub fn run_job(cache: &Cache, job: &mut Job) -> Result<()> {
    // Safety: these pages are written by this job only, and read by nobody
    // until the row completes
    let mut dest: Vec<&mut [f32]> = job.pages.iter()
        .map(|&page| unsafe { std::slice::from_raw_parts_mut(cache.page_ptr(page), PAGE) })
        .collect();
    let first = job.row as u64 * PAGE as u64;
    let mut got = 0;
    let mut decode = |got: &mut usize| -> Result<()> {
        *got = 0;
        if first < job.source.frames() {
            if job.source.position() != first {
                job.source.seek(first)?;
            }
            while *got < PAGE {
                let mut part: Vec<&mut [f32]> = dest.iter_mut().map(|d| &mut d[*got..]).collect();
                let n = job.source.read(&mut part)?;
                if n == 0 {
                    break;
                }
                *got += n;
            }
        }
        Ok(())
    };
    // Once more after an error (a source that failed seeks again: its
    // decoder may only have lost its place)
    let result = decode(&mut got).or_else(|_| decode(&mut got));
    // Past the end of the track (or after an error): silence
    for d in dest.iter_mut() {
        d[got..].fill(0.0);
    }
    // (pure silence: the shared zero page instead, see Sched::finish)
    job.silent = dest.iter().all(|d| d.iter().all(|&v| v == 0.0));
    result
}

/// The decoder pool
pub struct Decoders {
    pub cache: Arc<Cache>,
    pub sched: Mutex<Sched>,
    wake: Condvar,
    /// Notified (the scheduler's lock held) as each page is published, and
    /// as the workers stop: what waits for pages wakes then (see
    /// wait_rows), rather than polling
    decoded: Condvar,
    /// Playhead published by the real-time thread
    pub playhead: Arc<AtomicU64>,
    /// Sequence number of the last seek the real-time thread completed
    pub seek_done: Arc<AtomicU64>,
    /// How far beyond a position the mixer reads, its effects' latencies
    /// as they report them now (a parameter may change one), published by
    /// the real-time thread (Status::reads_ahead)
    pub reads_ahead: Arc<AtomicU64>,
    /// How far before a position the mixer reads when starting there,
    /// published by the real-time thread (Status::reads_behind)
    pub reads_behind: Arc<AtomicU64>,
}

impl Decoders {
    pub fn new(cache: Arc<Cache>, sources: Vec<Box<dyn Source>>, readahead: u64,
               playhead: Arc<AtomicU64>) -> Arc<Self> {
        let sched = Sched::new(&cache, sources, readahead);
        Arc::new(Decoders { cache, sched: Mutex::new(sched), wake: Condvar::new(),
                            decoded: Condvar::new(), playhead,
                            reads_ahead: Arc::new(AtomicU64::new(0)),
                            reads_behind: Arc::new(AtomicU64::new(0)),
                            seek_done: Arc::new(AtomicU64::new(0)) })
    }

    pub fn lock(&self) -> MutexGuard<'_, Sched> {
        self.sched.lock().unwrap()
    }

    /// Hold frames [start, end) in the cache (see Hold); None if that
    /// is more than may be kept from eviction (with the other holds: they
    /// come first in wanted_rows, within its limit, after the page
    /// playing)
    pub fn hold(self: &Arc<Self>, start: u64, end: u64) -> Option<Hold> {
        let rows = rows_of(&self.cache.layout, start, end).len();
        let id = {
            let mut s = self.lock();
            let held: usize = s.holds.iter()
                .map(|&(_, a, b)| rows_of(&self.cache.layout, a, b).len()).sum();
            // (room left for the page playing and the rows behind it, as
            // wanted_rows pins them: across a row's edge, and a loop's)
            let behind = match s.view.behind as usize {
                0 => 0,
                b => b.div_ceil(PAGE) + 2,
            };
            if rows + held + 1 + behind > max_pinned(&self.cache) {
                return None;
            }
            s.next_hold += 1;
            let id = s.next_hold;
            s.holds.push((id, start, end));
            id
        };
        self.notify();
        Some(Hold { decoders: self.clone(), id, start, end })
    }

    /// Wake the workers (after changing the view)
    pub fn notify(&self) {
        self.wake.notify_all();
    }

    /// Wait until `ready` says yes (asked with the scheduler's lock held,
    /// the view refreshed: pages are published under it, so none is
    /// missed), woken as each page is published; false if `timeout`
    /// passes first or the workers stop
    pub fn wait_rows(&self, timeout: Duration, mut ready: impl FnMut(&Sched) -> bool) -> bool {
        let end = std::time::Instant::now() + timeout;
        let mut s = self.lock();
        let mut woken = false;
        loop {
            self.refresh(&mut s);
            if ready(&s) {
                return true;
            }
            let now = std::time::Instant::now();
            if s.quit || now >= end {
                return false;
            }
            // (the workers told once: they then take job after job)
            if !woken {
                self.wake.notify_all();
                woken = true;
            }
            s.waiting += 1;
            s = self.decoded.wait_timeout(s, end - now).unwrap().0;
            s.waiting -= 1;
        }
    }

    /// Refresh the view from what the real-time thread published
    pub(crate) fn refresh(&self, s: &mut Sched) {
        // The seek done first: the mixer publishes the playhead at the
        // target before it (else the rows at the target, no longer the
        // target's, could look like the old playhead's and be evicted)
        let seek_done = self.seek_done.load(Ordering::Acquire);
        s.view.playhead = self.playhead.load(Ordering::Relaxed);
        if s.view.target.is_some() && s.target_seq != 0 && seek_done >= s.target_seq {
            s.view.target = None;
        }
        s.view.latency = s.latency.max(self.reads_ahead.load(Ordering::Relaxed));
        s.view.behind = self.reads_behind.load(Ordering::Relaxed);
    }

    /// The next job (Sched::next_job), who waits for a page told of the
    /// silent ones done on the way
    fn next_job(&self, s: &mut Sched) -> Option<Job> {
        let job = s.next_job(&self.cache);
        if std::mem::take(&mut s.silenced) && s.waiting > 0 {
            self.decoded.notify_all();
        }
        job
    }

    /// Run one job on the calling thread; false if there was none (tests)
    pub fn run_one(&self) -> bool {
        let mut s = self.lock();
        self.refresh(&mut s);
        let Some(mut job) = self.next_job(&mut s) else { return false };
        drop(s);
        let r = run_job_caught(&self.cache, &mut job);
        let mut s = self.lock();
        s.finish(&self.cache, job, r);
        if s.waiting > 0 {
            self.decoded.notify_all();
        }
        true
    }

    /// Run jobs until there is nothing left to do (tests, offline use)
    pub fn run_all(&self) {
        while self.run_one() {}
    }

    /// The workers, and the watcher that the real-time thread wakes (the
    /// last handle)
    pub fn spawn_workers(self: &Arc<Self>, n: usize) -> Vec<JoinHandle<()>> {
        let mut handles: Vec<JoinHandle<()>> = (0..n)
            .map(|i| {
                let d = self.clone();
                std::thread::Builder::new()
                    .name(format!("mixengine-dec{i}"))
                    .spawn(move || {
                        let _ftz = crate::dsp::NoDenormals::new();
                        d.worker()
                    })
                    .unwrap()
            })
            .collect();
        let d = self.clone();
        let watcher = std::thread::Builder::new()
            .name("mixengine-watch".into())
            .spawn(move || d.watch())
            .unwrap();
        let _ = self.cache.bell.watcher.set(watcher.thread().clone());
        handles.push(watcher);
        handles
    }

    /// A worker: takes the jobs there are, then sleeps until notified.
    /// The control side notifies the workers of what it changes, and the
    /// watcher of what the real-time thread publishes.  A worker taking a
    /// job wakes another, so that work there is gets its workers one by
    /// one.
    fn worker(&self) {
        let mut s = self.lock();
        loop {
            if s.quit {
                return;
            }
            self.refresh(&mut s);
            match self.next_job(&mut s) {
                Some(mut job) => {
                    self.wake.notify_one();
                    drop(s);
                    let r = run_job_caught(&self.cache, &mut job);
                    s = self.lock();
                    s.finish(&self.cache, job, r);
                    if s.waiting > 0 {
                        self.decoded.notify_all();
                    }
                }
                None => s = self.wake.wait(s).unwrap(),
            }
        }
    }

    /// The watcher: sleeps until the real-time thread rings the bell (see
    /// Bell), then wakes a worker to look at what changed.  (Parked, not
    /// waiting on the workers' condition: unparking takes no lock, and a
    /// ring before it parks is not lost.)
    fn watch(&self) {
        loop {
            std::thread::park();
            // (the lock taken first: a worker between looking and waiting
            // has waited by then, and the notification reaches it)
            if self.lock().quit {
                return;
            }
            self.wake.notify_one();
        }
    }

    pub fn stop_workers(&self, handles: Vec<JoinHandle<()>>) {
        self.lock().quit = true;
        self.notify();
        self.decoded.notify_all();
        self.cache.bell.ring();
        for h in handles {
            let _ = h.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::source::synth::{SynthSource, ramp};

    fn setup(channels: &[usize], frames: u64, budget_rows: usize, readahead_pages: u64)
             -> (Arc<Decoders>, Vec<Arc<crate::source::synth::Counters>>) {
        let mut sources: Vec<Box<dyn Source>> = Vec::new();
        let mut counters = Vec::new();
        for &c in channels {
            let s = SynthSource::new(c, 48000, frames, ramp);
            counters.push(s.counters.clone());
            sources.push(Box::new(s));
        }
        let layout = Layout::new(channels.to_vec(), frames);
        let budget = budget_rows * layout.row_floats() * 4;
        let cache = Arc::new(Cache::new(layout, budget));
        let d = Decoders::new(cache, sources, readahead_pages * PAGE as u64,
                              Arc::new(AtomicU64::new(0)));
        (d, counters)
    }

    fn seeks(c: &[Arc<crate::source::synth::Counters>]) -> u64 {
        c.iter().map(|c| c.seeks.load(Ordering::Relaxed)).sum()
    }

    #[test]
    fn rows_hold_exact_samples() {
        let (d, _) = setup(&[1, 2, 1], 10 * PAGE as u64 + 123, 32, 20);
        d.run_all();
        for r in 0..11 {
            let row = d.cache.complete_row(r).expect("row complete");
            for (t, ch) in [(0, 1), (1, 2), (2, 1)] {
                for c in 0..ch {
                    let data = row.channel(t, c);
                    for i in [0, 1, PAGE / 2, PAGE - 1] {
                        let n = (r * PAGE + i) as u64;
                        let want = if n < 10 * PAGE as u64 + 123 { ramp(c, n) } else { 0.0 };
                        assert_eq!(data[i], want, "row {r} track {t} ch {c} frame {i}");
                    }
                }
            }
        }
    }

    #[test]
    fn shorter_tracks_complete_with_silence() {
        let layout = Layout::new(vec![1, 1], 5 * PAGE as u64);
        let cache = Arc::new(Cache::new(layout, 1 << 24));
        let sources: Vec<Box<dyn Source>> = vec![
            Box::new(SynthSource::new(1, 48000, 5 * PAGE as u64, ramp)),
            Box::new(SynthSource::new(1, 48000, PAGE as u64 + 10, ramp)),
        ];
        let d = Decoders::new(cache, sources, 10 * PAGE as u64, Arc::new(AtomicU64::new(0)));
        d.run_all();
        let row = d.cache.complete_row(3).unwrap();
        assert!(row.channel(1, 0).iter().all(|&v| v == 0.0));
        assert_eq!(d.cache.complete_row(1).unwrap().channel(1, 0)[9], ramp(0, PAGE as u64 + 9));
        assert_eq!(d.cache.complete_row(1).unwrap().channel(1, 0)[10], 0.0);
    }

    #[test]
    fn read_ahead_follows_the_playhead_without_seeking() {
        let (d, counters) = setup(&[1, 2], 100 * PAGE as u64, 40, 6);
        d.run_all();
        assert!(d.cache.ready(0, 6 * PAGE as u64));
        assert!(d.cache.complete_row(6).is_none());
        let first = seeks(&counters);
        for p in 1..30u64 {
            d.playhead.store(p * PAGE as u64, Ordering::Relaxed);
            d.run_all();
            assert!(d.cache.ready(p * PAGE as u64, (p + 6) * PAGE as u64));
        }
        // Sequential pages: no seek at all after the first ones
        assert_eq!(seeks(&counters), first);
    }

    #[test]
    fn holds_share_the_limit_of_rows_kept_and_come_first() {
        // 20 rows of cache: 15 may be kept.  A loop of 10 rows, and a
        // rendering holding 3 rows before it and the loop: counted once
        let (d, _) = setup(&[1, 2], 100 * PAGE as u64, 20, 2);
        let page = PAGE as u64;
        {
            let mut s = d.lock();
            s.view.looping = Some((50 * page, 60 * page));
            s.view.playhead = 50 * page;
        }
        let hold = Arc::new(d.hold(47 * page, 60 * page).expect("13 rows: within 15"));
        let order = wanted(&d);
        // (the page playing first, in the hold)
        assert_eq!(order[..13], [50, 47, 48, 49, 51, 52, 53, 54, 55, 56, 57, 58, 59]);
        assert_eq!(order.len(), 13);
        // (with the other holds and the page playing: 13 + 3 + 1 is too
        // many)
        assert!(d.hold(80 * page, 83 * page).is_none());
        // Its rows decoded first, read back exactly
        d.run_all();
        let mut src = CachedSource::new(hold.clone(), 1, 48000);
        src.seek(55 * page + 7).unwrap();
        let (mut a, mut b) = (vec![0.0; 1000], vec![0.0; 1000]);
        assert_eq!(src.read(&mut [&mut a[..], &mut b[..]]).unwrap(), 1000);
        assert_eq!((a[3], b[3]), (ramp(0, 55 * page + 10), ramp(1, 55 * page + 10)));
        // Outside the hold: refused
        src.seek(60 * page).unwrap();
        assert!(src.read(&mut [&mut a[..], &mut b[..]]).is_err());
        drop(src);
        drop(hold);
        assert!(d.hold(80 * page, 83 * page).is_some());
    }

    /// The rows wanted, in order, as the workers see them
    fn wanted(d: &Decoders) -> Vec<usize> {
        let s = d.lock();
        let holds: Vec<_> = s.holds.iter().map(|&(_, a, b)| (a, b)).collect();
        wanted_rows(&s.view, &d.cache.layout, s.readahead, max_pinned(&d.cache), &holds).0
    }

    #[test]
    fn the_page_playing_comes_before_a_hold() {
        // 20 rows of cache: 15 may be kept.  Playing at row 10; a hold of
        // 14 rows elsewhere: the page playing first, then all the hold's
        let (d, _) = setup(&[1], 100 * PAGE as u64, 20, 2);
        let page = PAGE as u64;
        d.lock().view.playhead = 10 * page + 5;
        assert!(d.hold(30 * page, 45 * page).is_none(), "15 rows and the page playing: 16");
        let _hold = d.hold(30 * page, 44 * page).expect("14 rows and the page playing: 15");
        let order = wanted(&d);
        assert_eq!(order[0], 10);
        assert_eq!(order[1..], (30..44).collect::<Vec<_>>()[..]);
        // Seeking: the target's page first
        d.lock().view.target = Some(70 * page);
        assert_eq!(wanted(&d)[..2], [70, 30]);
    }

    #[test]
    fn a_hold_leaves_room_for_the_rows_behind_and_stays_pinned_before_them() {
        // 20 rows of cache: 15 may be kept.  Reading 2.5 rows behind the
        // playhead (a chain primed from before it): 5 rows kept for that
        // and 1 for the page playing, so 9 for a hold; and a hold given,
        // the rows behind growing since, the hold's rows all stay pinned
        let (d, _) = setup(&[1], 100 * PAGE as u64, 20, 2);
        let page = PAGE as u64;
        {
            let mut s = d.lock();
            s.view.playhead = 10 * page + 5;
            s.view.behind = 5 * page / 2;
        }
        assert!(d.hold(30 * page, 40 * page).is_none(), "10 rows: no room left behind");
        let _hold = d.hold(30 * page, 39 * page).expect("9 rows");
        d.lock().view.behind = 6 * page;
        let s = d.lock();
        let holds: Vec<_> = s.holds.iter().map(|&(_, a, b)| (a, b)).collect();
        let (order, pinned) = wanted_rows(&s.view, &d.cache.layout, s.readahead,
                                          max_pinned(&d.cache), &holds);
        assert_eq!(order[1..10], (30..39).collect::<Vec<_>>()[..]);
        assert!((30..39).all(|r| pinned[r]), "the hold's rows not all pinned");
    }

    #[test]
    fn read_ahead_is_at_most_half_the_cache() {
        let (d, _) = setup(&[1], 1000 * PAGE as u64, 10, 100);
        assert_eq!(d.lock().readahead, 5 * PAGE as u64);
    }

    /// The worked example of docs/technical/ENGINE_DESIGN.md
    #[test]
    fn worked_example_seek_during_read_ahead() {
        let tracks = [1, 2, 1, 1];
        let (d, counters) = setup(&tracks, 200 * PAGE as u64, 40, 6);
        let cache = d.cache.clone();
        // Pages 0, 1 and 2 of every track, then page 3 of track 0 in
        // progress
        for _ in 0..3 * tracks.len() {
            assert!(d.run_one());
        }
        assert!(cache.ready(0, 3 * PAGE as u64));
        let mut s = d.lock();
        let job3 = s.next_job(&cache).unwrap();
        assert_eq!((job3.row, job3.track), (3, 0));
        // Seek to a frame inside page 100
        let target = 100 * PAGE as u64 + 500;
        s.view.target = Some(target);
        // The next jobs: page 100 of the other tracks first (track 0 is
        // checked out by the page 3 job)
        let mut jobs = Vec::new();
        for _ in 0..tracks.len() - 1 {
            let j = s.next_job(&cache).unwrap();
            assert_eq!(j.row, 100);
            jobs.push(j);
        }
        assert_eq!(jobs.iter().map(|j| j.track).collect::<Vec<_>>(), [1, 2, 3]);
        // Page 3 finishes and is cached anyway
        drop(s);
        let mut job3 = job3;
        let r = run_job(&cache, &mut job3);
        d.lock().finish(&cache, job3, r);
        assert!(d.lock().is_done(&cache, 3, 0));
        // Track 0's next job is page 100, with a seek
        let before = counters[0].seeks.load(Ordering::Relaxed);
        let mut s = d.lock();
        let mut j0 = s.next_job(&cache).unwrap();
        assert_eq!((j0.row, j0.track), (100, 0));
        drop(s);
        let r = run_job(&cache, &mut j0);
        d.lock().finish(&cache, j0, r);
        assert_eq!(counters[0].seeks.load(Ordering::Relaxed), before + 1);
        for mut j in jobs {
            let r = run_job(&cache, &mut j);
            d.lock().finish(&cache, j, r);
        }
        assert!(cache.complete_row(100).is_some());
        // Pages 4 and 5 were never decoded: read-ahead went to the target
        assert!(!d.lock().is_done(&cache, 4, 0));
        // Next: page 101 of track 0, without seeking
        let before = counters[0].seeks.load(Ordering::Relaxed);
        let mut s = d.lock();
        let j = s.next_job(&cache).unwrap();
        assert_eq!((j.row, j.track), (101, 0));
        drop(s);
        let mut j = j;
        let r = run_job(&cache, &mut j);
        d.lock().finish(&cache, j, r);
        assert_eq!(counters[0].seeks.load(Ordering::Relaxed), before);
        // After the switch, pages 0 to 3 stay cached
        {
            let mut s = d.lock();
            s.view.target = None;
            s.view.playhead = target;
        }
        d.playhead.store(target, Ordering::Relaxed);
        d.run_all();
        assert!(cache.ready(0, 3 * PAGE as u64));
        assert!(d.lock().is_done(&cache, 3, 0));
        assert!(cache.ready(target, target + 5 * PAGE as u64));
    }

    #[test]
    fn eviction_keeps_budget_pins_and_recent_rows() {
        let (d, counters) = setup(&[1, 2], 400 * PAGE as u64, 30, 4);
        let cache = d.cache.clone();
        assert_eq!(cache.capacity(), 30);
        // Loop region of rows 0-2, then play far away
        d.lock().view.looping = Some((0, 3 * PAGE as u64));
        d.run_all();
        let loop_seeks = seeks(&counters);
        for p in (10..200u64).step_by(3) {
            d.playhead.store(p * PAGE as u64, Ordering::Relaxed);
            cache.tick.fetch_add(1, Ordering::SeqCst);
            for r in p as usize..p as usize + 2 {
                cache.touch(r);
            }
            d.lock().view.looping = None;
            d.lock().view.pins = vec![(0, 3 * PAGE as u64)];
            d.run_all();
            let s = d.lock();
            assert!(s.pages_held() <= cache.pages());
            drop(s);
            // Pinned rows survive
            assert!(cache.ready(0, 3 * PAGE as u64), "loop rows evicted at {p}");
            // The rows just behind the playhead (the previous read-ahead)
            // are still there
            if p > 10 {
                assert!(cache.ready((p - 3) * PAGE as u64, p * PAGE as u64), "at {p}");
            }
        }
        assert!(d.lock().evicted > 100);
        // The pinned region was decoded once: its pages were never decoded
        // again (each row of 2 tracks decoded once, plus the read-ahead)
        let _ = loop_seeks;
        assert!(d.lock().decoded <= 3 * 2 + 205 * 2);
    }

    #[test]
    fn looped_region_is_decoded_once() {
        let (d, counters) = setup(&[2], 400 * PAGE as u64, 40, 6);
        d.lock().view.looping = Some((50 * PAGE as u64, 52 * PAGE as u64 + 100));
        d.playhead.store(50 * PAGE as u64, Ordering::Relaxed);
        d.run_all();
        let decoded = d.lock().decoded;
        assert_eq!(decoded, 3);
        for i in 0..20 {
            d.playhead.store(50 * PAGE as u64 + (i * 7919) % (2 * PAGE as u64), Ordering::Relaxed);
            d.run_all();
        }
        assert_eq!(d.lock().decoded, decoded);
        assert_eq!(seeks(&counters), 1);
    }

    #[test]
    fn retired_buffers_wait_for_two_ticks() {
        let (d, _) = setup(&[1], 400 * PAGE as u64, 8, 2);
        let cache = d.cache.clone();
        cache.rt_active.store(true, Ordering::SeqCst);
        for p in 0..40u64 {
            d.playhead.store(p * PAGE as u64, Ordering::Relaxed);
            // Without ticks, retired buffers are never reused: decoding
            // stalls rather than overwrite a row that may be in use
            d.run_all();
        }
        let stalled = d.lock().decoded;
        assert!(stalled <= 8, "{stalled} pages decoded with 8 buffers and no tick");
        cache.tick.fetch_add(2, Ordering::SeqCst);
        d.run_all();
        assert!(d.lock().decoded > stalled);
    }

    #[test]
    fn workers_fill_the_cache_concurrently() {
        let (d, _) = setup(&[1, 2, 1, 2, 1], 300 * PAGE as u64, 60, 8);
        let workers = d.spawn_workers(4);
        let cache = d.cache.clone();
        for p in [0u64, 100, 37, 250, 3] {
            let target = p * PAGE as u64 + 77;
            d.lock().view.target = Some(target);
            d.notify();
            let t0 = std::time::Instant::now();
            while !cache.ready(target, target + 2 * PAGE as u64) {
                assert!(t0.elapsed() < Duration::from_secs(5));
                std::thread::yield_now();
            }
            d.playhead.store(target, Ordering::Relaxed);
            d.lock().view.target = None;
            let row = cache.complete_row(p as usize).unwrap();
            assert_eq!(row.channel(3, 1)[77], ramp(1, target));
        }
        d.stop_workers(workers);
    }

    fn zeros(_c: usize, _n: u64) -> f32 {
        0.0
    }

    #[test]
    fn silent_pages_take_no_memory() {
        // Three pieces, windowed one after the other, and a silent file:
        // every row takes the pages of one piece only, the shared zero
        // page for the rest
        let page = PAGE as u64;
        let frames = 30 * page;
        let mut sources: Vec<Box<dyn Source>> = (0..3u64)
            .map(|i| {
                let s = SynthSource::new(2, 48000, frames, ramp);
                Box::new(crate::source::OffsetSource::new(Box::new(s), 0)
                    .with_window(Some((10 * i * page, 10 * (i + 1) * page)))) as Box<dyn Source>
            })
            .collect();
        sources.push(Box::new(SynthSource::new(1, 48000, frames, zeros)));
        let layout = Layout::new(vec![2, 2, 2, 1], frames);
        // (room for 10 rows of every channel: 30 rows of one piece)
        let cache = Arc::new(Cache::new(layout, 10 * 7 * PAGE * 4));
        let d = Decoders::new(cache.clone(), sources, 10 * page, Arc::new(AtomicU64::new(0)));
        // (the silent file has no window: its channel counted everywhere)
        assert_eq!(cache.capacity(), 23, "70 pages, 3 a row at most");
        d.run_all();
        assert!(cache.ready(0, 10 * page));
        assert_eq!(d.lock().pages_held(), 10 * 2);
        let row = cache.complete_row(5).unwrap();
        assert!(!row.silent(0) && row.silent(1) && row.silent(2) && row.silent(3));
        assert_eq!(row.channel(0, 1)[3], ramp(1, 5 * page + 3));
        assert!(row.channel(3, 0).iter().all(|&v| v == 0.0));
        // Played through, the whole project fits: nothing evicted
        for p in 1..30 {
            d.playhead.store(p * page, Ordering::Relaxed);
            d.run_all();
        }
        assert!(cache.ready(0, frames));
        let s = d.lock();
        assert_eq!((s.pages_held(), s.evicted), (60, 0));
    }

    #[test]
    fn a_wait_for_a_row_of_silence_ends_as_it_is_done() {
        // Rows outside every window are done without a job: nothing else
        // to decode, who waits for one is still woken
        let page = PAGE as u64;
        let source = Box::new(crate::source::OffsetSource::new(
            Box::new(SynthSource::new(1, 48000, 40 * page, ramp)), 0)
            .with_window(Some((0, page)))) as Box<dyn Source>;
        let cache = Arc::new(Cache::new(Layout::new(vec![1], 40 * page), 20 * PAGE * 4));
        let d = Decoders::new(cache.clone(), vec![source], 2 * page, Arc::new(AtomicU64::new(0)));
        d.run_all();
        let _hold = d.hold(30 * page, 31 * page).unwrap();
        assert!(cache.complete_row(30).is_none());
        let (waiter, seen) = (d.clone(), cache.clone());
        let t0 = std::time::Instant::now();
        let wait = std::thread::spawn(move || {
            waiter.wait_rows(Duration::from_secs(4), |_| seen.complete_row(30).is_some())
        });
        while d.lock().waiting == 0 {
            std::thread::yield_now();
        }
        d.run_all();        // (as a worker: the row done, no job found)
        assert!(cache.complete_row(30).is_some());
        assert!(wait.join().unwrap());
        assert!(t0.elapsed() < Duration::from_secs(2), "slept until its timeout");
    }

    #[test]
    fn a_row_evicted_while_read_reads_as_silence() {
        let (d, _) = setup(&[1], 20 * PAGE as u64, 4, 1);
        let cache = d.cache.clone();
        d.run_all();
        let row = cache.complete_row(0).unwrap();
        assert_eq!(row.channel(0, 0)[1], ramp(0, 1));
        let mut s = d.lock();
        let pinned = vec![false; cache.layout.rows];
        s.evict(&cache, &pinned, cache.pages());
        assert!(cache.complete_row(0).is_none());
        assert_eq!(s.pages_held(), 0);
        assert!(row.channel(0, 0).iter().all(|&v| v == 0.0));
        assert!(row.silent(0));
    }

    /// A source whose reads panic (a decoder's bug)
    struct Panicking;

    impl Source for Panicking {
        fn channels(&self) -> usize { 1 }
        fn sample_rate(&self) -> u32 { 48000 }
        fn frames(&self) -> u64 { 100 * PAGE as u64 }
        fn position(&self) -> u64 { 0 }
        fn seek(&mut self, _frame: u64) -> Result<()> { Ok(()) }
        fn read(&mut self, _out: &mut [&mut [f32]]) -> Result<usize> {
            panic!("a decoder's bug")
        }
    }

    #[test]
    fn a_decoder_that_panics_leaves_its_pages_silent_and_says_why() {
        // The worker survives, the page is finished (silent), the error
        // said, the other tracks decoded, and the track tried again
        let synth: Box<dyn Source> = Box::new(SynthSource::new(1, 48000, 100 * PAGE as u64, ramp));
        let layout = Layout::new(vec![1, 1], 100 * PAGE as u64);
        let budget = 20 * layout.row_floats() * 4;
        let cache = Arc::new(Cache::new(layout, budget));
        // (pages that held sound before: what a panic leaves must not
        // show through)
        for page in 0..cache.pages() {
            unsafe { std::slice::from_raw_parts_mut(cache.page_ptr(page as u32), PAGE).fill(0.5) };
        }
        let d = Decoders::new(cache, vec![synth, Box::new(Panicking)], 4 * PAGE as u64,
                              Arc::new(AtomicU64::new(0)));
        // (the panics said by Rust's hook as they happen: quiet here)
        let hook = std::panic::take_hook();
        std::panic::set_hook(Box::new(|_| {}));
        let workers = d.spawn_workers(2);
        let t0 = std::time::Instant::now();
        while !d.cache.ready(0, 4 * PAGE as u64) {
            assert!(t0.elapsed() < Duration::from_secs(5), "stalled");
            std::thread::yield_now();
        }
        std::panic::set_hook(hook);
        let errors = d.lock().errors.clone();
        assert!(!errors.is_empty() && errors[0].contains("a decoder's bug"), "{errors:?}");
        let row = d.cache.complete_row(0).unwrap();
        assert_eq!(row.channel(0, 0)[5], ramp(0, 5));
        assert!(row.channel(1, 0).iter().all(|&x| x == 0.0));
        d.stop_workers(workers);
    }

    #[test]
    fn the_bell_rings_only_for_what_the_decoders_act_on() {
        let (d, _) = setup(&[1], 100 * PAGE as u64, 10, 2);
        let bell = &d.cache.bell;
        assert!(!bell.published(0, 0, 0, 0, 1), "nothing changed");
        assert!(!bell.published(BELL_FRAMES - 1, 0, 0, 0, 2), "a step not taken yet");
        assert!(bell.published(BELL_FRAMES, 0, 0, 0, 3), "a step taken");
        assert!(!bell.published(BELL_FRAMES, 0, 0, 0, 4), "stopped there");
        assert!(bell.published(BELL_FRAMES, 1, 0, 0, 5), "a seek done");
        assert!(bell.published(BELL_FRAMES, 1, 64, 0, 6), "reading further ahead");
        assert!(bell.published(BELL_FRAMES, 1, 64, 32, 7), "reading further behind");
        // Retired buffers coming free: once, at their tick
        bell.at_tick.store(10, Ordering::Release);
        assert!(!bell.published(BELL_FRAMES, 1, 64, 32, 9));
        assert!(bell.published(BELL_FRAMES, 1, 64, 32, 10));
        assert!(!bell.published(BELL_FRAMES, 1, 64, 32, 11));
    }

    #[test]
    fn the_bell_alone_keeps_the_read_ahead_decoded() {
        // The playhead moving as the real-time thread moves it, nothing
        // notifying the workers: the bell wakes them, and the pages ahead
        // are decoded; stopped, the watcher sleeps
        let (d, _) = setup(&[1, 2], 200 * PAGE as u64, 40, 4);
        d.cache.rt_active.store(true, Ordering::SeqCst);
        let workers = d.spawn_workers(2);
        let mut tick = 0;
        for p in (0..60 * PAGE as u64).step_by(1024) {
            d.playhead.store(p, Ordering::Relaxed);
            let t0 = std::time::Instant::now();
            // (a cycle: the real-time thread ticks and publishes, waiting
            // or not; the buffers retired come free two ticks on, which a
            // worker short of them, behind on a busy machine, waits for)
            loop {
                tick += 1;
                d.cache.tick.store(tick, Ordering::SeqCst);
                d.cache.bell.published(p, 0, 0, 0, tick);
                if d.cache.ready(p, p + 1024) {
                    break;
                }
                assert!(t0.elapsed() < Duration::from_secs(5), "stalled at frame {p}");
                std::thread::sleep(Duration::from_micros(100));
            }
        }
        // Stopped there: the real-time thread still ticks every cycle (5 ms
        // here), which brings back the buffers retired for the last pages
        let last = 60 * PAGE as u64 - 1024;
        // (how many times the bell rang meanwhile)
        let mut stopped = |ms: u64| {
            let mut rings = 0;
            for _ in 0..ms / 5 {
                tick += 1;
                d.cache.tick.store(tick, Ordering::SeqCst);
                rings += d.cache.bell.published(last, 0, 0, 0, tick) as u32;
                std::thread::sleep(Duration::from_millis(5));
            }
            rings
        };
        // (once the read-ahead is in: no page decoded for 100 ms)
        let t0 = std::time::Instant::now();
        let mut decoded = d.lock().decoded;
        loop {
            stopped(100);
            let now = d.lock().decoded;
            if now == decoded {
                break;
            }
            decoded = now;
            assert!(t0.elapsed() < Duration::from_secs(5), "decoding never settled");
        }
        assert!(d.cache.ready(last, last + 4 * PAGE as u64), "the read-ahead was not decoded");
        // Then nothing rings, and nothing is decoded
        assert_eq!(stopped(300), 0, "the bell rang while stopped");
        assert_eq!(d.lock().decoded, decoded, "decoding went on, nothing having changed");
        d.stop_workers(workers);
    }

    #[test]
    fn a_loop_longer_than_the_cache_keeps_playing() {
        // 10 rows of cache, a loop of 30 pages: the rows ahead of the
        // playhead are always decoded (the loop's far end is not pinned)
        let (d, _) = setup(&[1], 100 * PAGE as u64, 10, 2);
        d.lock().view.looping = Some((0, 30 * PAGE as u64));
        for lap in 0..2 {
            for p in 0..30u64 {
                d.playhead.store(p * PAGE as u64, Ordering::Relaxed);
                d.cache.tick.fetch_add(3, Ordering::SeqCst);
                d.run_all();
                let next = (p + 1) % 30;
                assert!(d.cache.ready(p * PAGE as u64, (p + 1) * PAGE as u64)
                        && d.cache.ready(next * PAGE as u64, (next + 1) * PAGE as u64),
                        "stalled at page {p}, lap {lap}");
            }
        }
    }

    #[test]
    fn a_page_that_fails_once_is_decoded_again() {
        // A source whose first read fails, and loses its place
        // (0: claims its position but fails, 1: lost, 2: sought again)
        struct Flaky(SynthSource, u8);
        impl Source for Flaky {
            fn channels(&self) -> usize { self.0.channels() }
            fn sample_rate(&self) -> u32 { self.0.sample_rate() }
            fn frames(&self) -> u64 { self.0.frames() }
            fn position(&self) -> u64 { if self.1 == 1 { u64::MAX } else { self.0.position() } }
            fn seek(&mut self, f: u64) -> Result<()> { self.1 = 2; self.0.seek(f) }
            fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
                if self.1 == 0 {
                    self.1 = 1;
                    crate::bail!("transient");
                }
                self.0.read(out)
            }
        }
        let layout = Layout::new(vec![1], 4 * PAGE as u64);
        let cache = Arc::new(Cache::new(layout, 8 * PAGE * 4));
        let mut s = SynthSource::new(1, 48000, 4 * PAGE as u64, ramp);
        s.seek(0).unwrap();
        let d = Decoders::new(cache, vec![Box::new(Flaky(s, 0))], 2 * PAGE as u64,
                              Arc::new(AtomicU64::new(0)));
        // (position 0 claimed, the first read fails)
        d.run_all();
        assert!(d.lock().errors.is_empty(), "{:?}", d.lock().errors);
        let row = d.cache.complete_row(0).unwrap();
        assert_eq!(row.channel(0, 0)[5], ramp(0, 5));
    }
}
