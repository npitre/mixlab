// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Recording an input (overdubs, docs/technical/RECORDING_DESIGN.md)
//!
//! The input's real-time side (`Input::capture`, from a PipeWire capture
//! stream's callback, or from tests) measures its level and, while armed
//! to record, hands what it gets to a writer thread through a lock-free
//! queue, each block with the project position it belongs at: the
//! position heard when its first frame entered the input (the time it
//! was captured: the stream's time less its latency; see heard.rs), as
//! the person recorded played along with what they heard.  The writer
//! makes a take of it: a FLAC or WAV file (24 bits, mono or stereo)
//! from the first block placed while playing forward, given to the
//! system every second, so that it is readable up to then after a crash
//! (a WAV's header brought up to date; a FLAC needs none);
//! the take ends when stopped, or when the playback stops or jumps (a
//! take is one stretch of time); it goes on through dropouts, noted.  The writer never waits for the disk to
//! have it (fdatasync, against a power cut, waits for all the system has
//! to write: seconds on a busy SD card, the input lost meanwhile): a
//! thread of its own does, one at a time.

use std::ffi::c_void;
use std::fs::File;
use std::io::{BufWriter, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU32, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::{JoinHandle, Thread};
use std::time::{Duration, Instant};

use crate::error::{Error, Result};
use crate::ffi::*;
use crate::heard::Heard;
use crate::queue::{self, Consumer, Producer};

/// Frames in a block handed to the writer (more than an input's cycle)
pub const BLOCK_FRAMES: usize = 4096;

/// Blocks the queue holds at 48 kHz: at 1024 frames a cycle, 5 s of a
/// disk slower than the input before frames are lost (see queue_blocks)
const QUEUE: usize = 256;

/// Blocks the queue holds at `rate`: QUEUE at 48 kHz, as long in time
/// above (effects::rate_scale), cycles being counted in frames
pub fn queue_blocks(rate: u32) -> usize {
    QUEUE * crate::effects::rate_scale(rate)
}

/// Frames a block's placement may differ from where the take is (the
/// rounding of times), the take going on as it is: at 48 kHz, for a block
/// of 1024 (see tolerance)
const JITTER: u64 = 32;

/// How much further than JITTER a block's placement may slide from the
/// last one's, at most, when that one slid already (see TakeWriter::slide)
const SLIDE_MAX: u64 = 64;

/// How many times JITTER and SLIDE_MAX hold for a block of `n` frames at
/// `rate`: what slides by some time a second does by more frames in a
/// longer block, and times are rounded to more at a higher rate
fn tolerance(rate: u32, n: usize) -> u64 {
    (crate::effects::rate_scale(rate) as u64).max(n as u64 / 1024)
}

/// Seconds a block's placement may differ from where the take is without
/// the playback having jumped (a dropout), the take going on
const DROPOUT_MAX: i64 = 60;

/// A jump this soon in a take (a fraction of a second: 1 / this) is of a
/// seek or a repeat left just before it was asked for, heard only then
/// (the output's latency): the take starts over from there
const SETTLING: u64 = 2;

/// Frames the input queues before waking the writer: about 21 ms at
/// 48 kHz, however short the input's cycles (128 frames while monitoring),
/// and far less than the queue holds
const WAKE_FRAMES: usize = 1024;

/// What the input got in a cycle, placed
pub struct Captured {
    /// The project position of its first frame (None: not playing forward
    /// at speed 1 then, nor still)
    pos: Option<u64>,
    /// Still there (rate 0: silence, a pause, a stop): its frames heard
    /// none of the project
    still: bool,
    /// The stretch of playback it is in (another one after a jump: see
    /// heard.rs)
    leg: u64,
    n: usize,
    l: [f32; BLOCK_FRAMES],
    r: [f32; BLOCK_FRAMES],
}

/// The input's levels and counts (shared: the control side reads them)
#[derive(Default)]
pub struct InputStatus {
    /// Peaks since last read (f32 bits)
    pub peaks: [AtomicU32; 2],
    /// Frames at full scale or beyond, so far
    pub clips: AtomicU64,
    /// Frames lost: the writer too slow (the queue full)
    pub lost: AtomicU64,
    /// Frames written to the take being recorded
    pub recorded: AtomicU64,
    /// Where the take being recorded begins (the project position of its
    /// first frame), plus one; 0: none begun (so that a take cut short by
    /// a crash can be placed: see mixlab/recovery.py)
    pub take_start: AtomicU64,
    /// Armed: blocks go to the writer
    pub armed: AtomicBool,
}

/// The input's real-time side
pub struct Input {
    tx: Producer<Box<Captured>>,
    /// Empty blocks, back from the writer (allocated up front)
    free: Consumer<Box<Captured>>,
    pub status: Arc<InputStatus>,
    heard: Arc<Heard>,
    /// Frames to add to where blocks are placed: what the input's latency
    /// as reported leaves out (a converter's delay, measured)
    pub offset: Arc<AtomicI64>,
    /// The writer, woken once WAKE_FRAMES are queued (unparked: no lock,
    /// and a futex wake only when it sleeps), and the frames queued since
    writer: Thread,
    unwoken: usize,
}

fn raise(a: &AtomicU32, v: f32) {
    a.fetch_max(v.to_bits(), Ordering::Relaxed);
}

impl Input {
    /// Frames captured; the first one entered the input at `first_ns`
    /// (monotonic clock).  Never allocates nor waits.
    pub fn capture(&mut self, l: &[f32], r: &[f32], first_ns: u64) {
        let peak = |x: &[f32]| x.iter().fold(0f32, |m, v| m.max(v.abs()));
        raise(&self.status.peaks[0], peak(l));
        raise(&self.status.peaks[1], peak(r));
        let clipped = l.iter().zip(r).filter(|(a, b)| a.abs() >= 1.0 || b.abs() >= 1.0).count();
        if clipped > 0 {
            self.status.clips.fetch_add(clipped as u64, Ordering::Relaxed);
        }
        if !self.status.armed.load(Ordering::Relaxed) {
            return;
        }
        // Each piece placed by the time of its first frame, the input's
        // offset taken in (a frame placed `offset` later), and ending
        // where what is heard changes (a stop, a pause, a seek)
        let offset = self.offset.load(Ordering::Relaxed);
        let mut at = 0;
        while at < l.len() {
            let Some(now) = self.heard.read() else {
                // (nothing heard: nothing placed)
                self.send(&l[at..], &r[at..], None, false, 0);
                return;
            };
            let ns = first_ns as f64 + (at as f64 + offset as f64) * 1e9 / now.rate as f64;
            let placed = place(&now, ns);
            let mut n = (l.len() - at).min(BLOCK_FRAMES);
            if let Some(left) = placed.left {
                // (a time is to the ns: a frame is not split for it)
                n = n.min(((left - 1e-3).ceil() as usize).max(1));
            }
            // (before the project's start: up to there, placed nowhere)
            if let Some(p) = placed.pos.filter(|&p| p < 0.0) {
                n = n.min((-p).ceil() as usize);
            }
            let pos = placed.pos.filter(|&p| p >= 0.0).map(|p| p.round() as u64);
            if !self.send(&l[at..at + n], &r[at..at + n], pos, placed.still, placed.leg) {
                return;
            }
            at += n;
        }
    }

    /// Frames to the writer, in blocks, all placed at `pos` on (still:
    /// all there); false if lost (the writer too slow)
    fn send(&mut self, l: &[f32], r: &[f32], pos: Option<u64>, still: bool, leg: u64) -> bool {
        let mut at = 0;
        while at < l.len() {
            let n = (l.len() - at).min(BLOCK_FRAMES);
            let Some(mut block) = self.free.pop() else {
                self.status.lost.fetch_add((l.len() - at) as u64, Ordering::Relaxed);
                return false;
            };
            block.pos = pos.map(|p| if still { p } else { p + at as u64 });
            block.still = still;
            block.leg = leg;
            block.n = n;
            block.l[..n].copy_from_slice(&l[at..at + n]);
            block.r[..n].copy_from_slice(&r[at..at + n]);
            if let Err(_b) = self.tx.try_push(block) {
                // (cannot happen: as many blocks as places)
                self.status.lost.fetch_add(n as u64, Ordering::Relaxed);
                return false;
            }
            at += n;
            self.unwoken += n;
            if self.unwoken >= WAKE_FRAMES {
                self.unwoken = 0;
                self.writer.unpark();
            }
        }
        true
    }
}

/// Where a frame heard at a time lies (see place)
struct Placed {
    /// The project position (None: not playing forward at speed 1, nor
    /// still)
    pos: Option<f64>,
    still: bool,
    /// Frames until what is heard changes (None: not known to)
    left: Option<f64>,
    /// The stretch of playback it is in (see heard.rs)
    leg: u64,
}

/// The project position heard at time `ns` (playing forward at speed 1,
/// or still), and for how many frames it goes on so.  Before what is
/// published (heard::BEFORE), the first run is followed back.
fn place(now: &crate::heard::HeardNow, ns: f64) -> Placed {
    let d = (ns - now.cycle_ns as f64) * now.rate as f64 / 1e9;
    let runs = &now.runs[..now.count];
    if runs.is_empty() {
        return Placed { pos: None, still: false, left: None, leg: 0 };
    }
    // (a time is to the ns: a frame just short of a run is its first)
    let i = runs.iter().rposition(|r| r.0 as f64 <= d + 1e-3).unwrap_or(0);
    let left = runs.get(i + 1).map(|r| r.0 as f64 - d);
    let ((off, pos, rate), leg) = (runs[i], now.legs[i]);
    if rate == 0.0 {
        Placed { pos: Some(pos), still: true, left, leg }
    } else if rate == 1.0 {
        Placed { pos: Some(pos + (d - off as f64)), still: false, left, leg }
    } else {
        Placed { pos: None, still: false, left, leg }
    }
}

/// A take: the file recorded, the project position of its first frame,
/// its frames, and the pauses it went on through
#[derive(Clone, Debug, PartialEq)]
pub struct Take {
    pub path: PathBuf,
    pub start: u64,
    /// Frames to add to `start`: how far the times reported slid since it
    /// was placed there.  Two devices' clocks just started settle over a
    /// few seconds, the sound itself steady meanwhile: the last times are
    /// the right ones.  (Apart from `start`, as it may bring the take
    /// before the project's start.)
    pub shift: i64,
    pub frames: u64,
    /// The dropouts it went on through: the project position, and the
    /// input's frames left out.  The playback paused where the take was
    /// (the mixer starved), or fell behind (the output interrupted), then
    /// went on from there; or the input's own frames were lost (silence
    /// in their place)
    pub pauses: Vec<(u64, u64)>,
    /// Why the take ended early (a write failed: the disk full...); what
    /// was written before is kept
    pub error: Option<String>,
}

/// What the writer is asked, each take numbered (see Answer)
enum Ask {
    /// Record a take to this file (mono or stereo)
    Record(PathBuf, bool, u64),
    /// End the take: its result to the one asking
    Stop(u64),
}

/// A take's result, with its number and whether it replies to a stop.
/// A take that ended by itself is answered (false); a stop is replied to
/// (true), always, so that it never waits in vain: when both come, the
/// stop takes both, the take's answer the one that counts.  An answer of
/// a take before (one that came after a stop had given up waiting) is
/// told by its number and dropped.
type Answer = (u64, bool, Result<Option<Take>>);

/// The writer thread, and how to reach it
pub struct Recorder {
    asks: Mutex<std::sync::mpsc::Sender<Ask>>,
    done: Mutex<std::sync::mpsc::Receiver<Answer>>,
    /// The number of the take last asked for
    asked: std::sync::atomic::AtomicU64,
    quit: Arc<AtomicBool>,
    thread: Option<JoinHandle<()>>,
    /// (the writer's, to wake it when asked something)
    writer: Thread,
    pub status: Arc<InputStatus>,
    pub offset: Arc<AtomicI64>,
}

impl Recorder {
    /// The writer thread and the input's real-time side (for a capture
    /// stream's callback, or tests), placing blocks by what `heard` says
    pub fn start(rate: u32, heard: Arc<Heard>) -> (Recorder, Input) {
        let blocks = queue_blocks(rate);
        let (tx, mut rx) = queue::channel::<Box<Captured>>(blocks);
        let (mut give, free) = queue::channel::<Box<Captured>>(blocks);
        for _ in 0..blocks {
            let block = Box::new(Captured { pos: None, still: false, leg: 0, n: 0, l: [0.0; BLOCK_FRAMES],
                                            r: [0.0; BLOCK_FRAMES] });
            let _ = give.try_push(block);
        }
        let status = Arc::new(InputStatus::default());
        let offset = Arc::new(AtomicI64::new(0));
        let (ask_tx, ask_rx) = std::sync::mpsc::channel::<Ask>();
        let (done_tx, done_rx) = std::sync::mpsc::channel::<Answer>();
        let quit = Arc::new(AtomicBool::new(false));
        let thread = {
            let (status, quit) = (status.clone(), quit.clone());
            std::thread::Builder::new().name("mixengine-takes".into()).spawn(move || {
                let mut w = Writer { take: None, wanted: None, rate, status,
                                     done: done_tx, number: 0 };
                let mut last_sync = Instant::now();
                loop {
                    let mut idle = true;
                    while let Ok(ask) = ask_rx.try_recv() {
                        match ask {
                            Ask::Record(path, mono, number) => {
                                w.number = number;
                                w.status.recorded.store(0, Ordering::Relaxed);
                                w.status.take_start.store(0, Ordering::Relaxed);
                                w.wanted = Some((path, mono));
                            }
                            Ask::Stop(number) => {
                                // (what is queued, captured before the stop,
                                // goes in first)
                                while let Some(block) = rx.pop() {
                                    w.handle(&block);
                                    let _ = give.try_push(block);
                                }
                                w.wanted = None;
                                let result = w.finish();
                                let _ = w.done.send((number, true, result));
                            }
                        }
                    }
                    while let Some(block) = rx.pop() {
                        idle = false;
                        w.handle(&block);
                        let _ = give.try_push(block);
                    }
                    if let Some((tw, _)) = w.take.as_mut() {
                        if last_sync.elapsed() >= Duration::from_secs(1) {
                            // (what was written failing to reach the
                            // file: the take ends there, as when a write
                            // fails; the buffer holds up to 1 MB)
                            if let Err(e) = tw.flush_to_system() {
                                tw.failed.get_or_insert(e.0);
                            }
                            last_sync = Instant::now();
                        }
                    }
                    // A write failed: the take ends now, as when the
                    // playback jumps, so that the one recording hears
                    // of it at once rather than when they stop
                    if w.take.as_ref().is_some_and(|(tw, _)| tw.failed.is_some()) {
                        w.wanted = None;
                        let result = w.finish();
                        w.answer(result);
                    }
                    if quit.load(Ordering::Relaxed) {
                        let _ = w.finish();
                        return;
                    }
                    // Nothing queued: asleep until the input has queued
                    // enough, something is asked, or a take's next sync
                    // (a wake before parking is not lost)
                    if idle {
                        match w.take {
                            Some(_) => std::thread::park_timeout(
                                Duration::from_secs(1).saturating_sub(last_sync.elapsed())),
                            None => std::thread::park(),
                        }
                    }
                }
            }).expect("the take writer's thread")
        };
        let writer = thread.thread().clone();
        let recorder = Recorder { asks: Mutex::new(ask_tx), done: Mutex::new(done_rx),
                                  asked: Default::default(), quit,
                                  thread: Some(thread), writer: writer.clone(),
                                  status: status.clone(), offset: offset.clone() };
        (recorder, Input { tx, free, status, heard, offset, writer, unwoken: 0 })
    }

    /// Record a take to `path` (mono: the input's first channel), from
    /// the first frames placed while playing forward
    pub fn record(&self, path: &Path, mono: bool) {
        // (what a stop ended earlier is not waited for any more: its
        // answer, if it comes, has another number)
        while self.done.lock().unwrap_or_else(|e| e.into_inner()).try_recv().is_ok() {}
        let number = self.asked.fetch_add(1, Ordering::SeqCst) + 1;
        // The last take's start is no answer for this one from now on (the
        // writer, which sets it, gets to the ask only later)
        self.status.take_start.store(0, Ordering::SeqCst);
        self.status.armed.store(true, Ordering::SeqCst);
        let _ = self.asks.lock().unwrap_or_else(|e| e.into_inner())
            .send(Ask::Record(path.to_path_buf(), mono, number));
        self.writer.unpark();
    }

    /// End the take: what was recorded (None: nothing was), once written
    pub fn stop(&self) -> Result<Option<Take>> {
        self.status.armed.store(false, Ordering::SeqCst);
        let number = self.asked.load(Ordering::SeqCst);
        let done = self.done.lock().unwrap_or_else(|e| e.into_inner());
        // (a take the playback ended already: that one)
        while let Ok((n, _, r)) = done.try_recv() {
            if n == number {
                return r;
            }
        }
        let _ = self.asks.lock().unwrap_or_else(|e| e.into_inner()).send(Ask::Stop(number));
        self.writer.unpark();
        // The reply to the stop; the take, if it ended by itself before
        // the writer got to the stop, first
        let deadline = Instant::now() + Duration::from_secs(10);
        let mut ended = None;
        loop {
            match done.recv_timeout(deadline.saturating_duration_since(Instant::now())) {
                Ok((n, false, r)) if n == number => ended = Some(r),
                Ok((n, true, r)) if n == number => return ended.unwrap_or(r),
                Ok(_) => continue,
                Err(_) => {
                    return ended.unwrap_or_else(
                        || Err(Error("the recording's writer does not answer".into())));
                }
            }
        }
    }

    /// The take that ended by itself (the playback stopped or jumped, a
    /// write failed), if any (without waiting)
    pub fn ended(&self) -> Option<Result<Option<Take>>> {
        let number = self.asked.load(Ordering::SeqCst);
        let done = self.done.lock().unwrap_or_else(|e| e.into_inner());
        while let Ok((n, _, r)) = done.try_recv() {
            if n == number {
                return Some(r);
            }
        }
        None
    }
}

impl Drop for Recorder {
    fn drop(&mut self) {
        self.quit.store(true, Ordering::SeqCst);
        self.writer.unpark();
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

/// The writer thread's state: the take being written (and the position
/// its next frame belongs at), the one asked for
struct Writer {
    take: Option<(TakeWriter, u64)>,
    wanted: Option<(PathBuf, bool)>,
    rate: u32,
    status: Arc<InputStatus>,
    done: std::sync::mpsc::Sender<Answer>,
    /// The number of the take asked for last (its answers carry it)
    number: u64,
}

impl Writer {
    /// The take asked for last ended by itself: its result
    fn answer(&self, result: Result<Option<Take>>) {
        let _ = self.done.send((self.number, false, result));
    }

    /// The take wanted, begun at this block if it is placed
    fn start_at(&mut self, block: &Captured) {
        if let (None, Some((path, mono)), Some(pos), false)
            = (&self.take, &self.wanted, block.pos, block.still) {
            match TakeWriter::create(path, self.rate, !*mono, pos) {
                Ok(mut w) => {
                    w.leg = block.leg;
                    self.take = Some((w, pos));
                    self.status.take_start.store(pos + 1, Ordering::Relaxed);
                }
                Err(e) => {
                    self.wanted = None;
                    self.answer(Err(e));
                }
            }
        }
    }

    /// The take just begun dropped, still wanted: it begins again at the
    /// next block placed
    fn start_over(&mut self) {
        if let Some((w, _)) = self.take.take() {
            let path = w.path.clone();
            drop(w);
            let _ = std::fs::remove_file(path);
        }
        self.status.recorded.store(0, Ordering::Relaxed);
        self.status.take_start.store(0, Ordering::Relaxed);
    }

    /// A block captured: a take begins at the first one placed while one
    /// is wanted, ends when the playback jumps (as it begins: it starts
    /// over, see SETTLING)
    fn handle(&mut self, block: &Captured) {
        self.start_at(block);
        // How many frames the block is behind where the take is.  A frame
        // or two: the rounding of times, the take going on as it is.  More:
        // the playback jumped, which ends it, or, in the same stretch of
        // playback, a dropout
        let Some((w, next)) = self.take.as_mut() else { return };
        // (the times it is placed by may slide, slowly: followed, see Take)
        let off = block.pos.map(|p| *next as i64 + w.shift - p as i64);
        let times = tolerance(self.rate, block.n.max(w.last_n));
        w.last_n = block.n;
        let jitter = (JITTER * times + w.slide.min(SLIDE_MAX * times)) as i64;
        let broken = match off {
            Some(d) => d.abs() > jitter
                && (block.leg != w.leg || d.abs() > DROPOUT_MAX * self.rate as i64),
            None => true,
        };
        if broken && w.frames < self.rate as u64 / SETTLING && w.failed.is_none() {
            self.start_over();
            self.start_at(block);
            if self.take.is_none() {
                return;
            }
            return self.handle(block);
        }
        let (Some(off), Some(pos), false) = (off, block.pos, broken) else {
            self.wanted = None;
            let result = self.finish();
            self.answer(result);
            return;
        };
        w.leg = block.leg;
        // Still where the take is: a pause (a stop too, which the one
        // recording ends the take on), the take going on when the playback
        // does, from there; what the input got meanwhile left out
        if block.still {
            w.pause.get_or_insert(((*next as i64 + w.shift).max(0) as u64, 0)).1 += block.n as u64;
            return;
        }
        let pause = w.pause.take();
        if let Some((at, n)) = pause {
            // (where the last one was: the same one)
            match w.pauses.last_mut() {
                Some(last) if last.0.abs_diff(at) <= jitter as u64 => last.1 += n,
                _ => w.pauses.push((at, n)),
            }
        }
        let behind = w.behind as i64;
        if off > behind + jitter {
            // The output fell behind (interrupted: an underrun): what is
            // heard goes on from `pos`, later than thought.  What the input
            // got meanwhile, heard along with nothing, is in the take from
            // there on: as much of what comes next is left out, for the
            // take to be where it is played again
            let more = (off - behind) as u64;
            match w.pauses.last_mut() {
                Some(last) if pause.is_some() || behind > 0 => last.1 += more,
                _ => w.pauses.push((pos, more)),
            }
        } else if off < -jitter {
            // Frames of the input lost (the disk too slow, the input
            // interrupted)
            w.pauses.push(((*next as i64 + w.shift).max(0) as u64, -off as u64));
        }
        // (then on its frame, to the frame: the sound is broken there
        // anyway)
        let mut skip = 0;
        if pause.is_some() || behind > 0 || off.abs() > jitter {
            let mut gap = (-off).max(0) as usize;
            self.status.recorded.fetch_add(gap as u64, Ordering::Relaxed);
            *next += gap as u64;
            let zero = [0f32; BLOCK_FRAMES];
            while gap > 0 {
                let n = gap.min(BLOCK_FRAMES);
                if w.write(&zero[..n], &zero[..n]).is_err() {
                    return;
                }
                gap -= n;
            }
            skip = (off.max(0) as usize).min(block.n);
            w.behind = off.max(0) as u64 - skip as u64;
            w.slide = JITTER * times;       // (as at a take's start)
        } else {
            w.shift -= off;
            if w.frames > 0 {
                w.slide = off.unsigned_abs();
            }
            self.status.take_start.store((w.start as i64 + w.shift).max(0) as u64 + 1,
                                         Ordering::Relaxed);
        }
        let n = block.n - skip;
        if w.write(&block.l[skip..block.n], &block.r[skip..block.n]).is_err() {
            // (a full disk: the take ends there, what was written kept)
            return;
        }
        *next += n as u64;
        self.status.recorded.fetch_add(n as u64, Ordering::Relaxed);
    }

    fn finish(&mut self) -> Result<Option<Take>> {
        match self.take.take() {
            Some((w, _)) => w.finish().map(Some),
            None => Ok(None),
        }
    }
}

/// How often a take's file is brought to the disk
const SYNC_EVERY: Duration = Duration::from_secs(1);

/// A take's file brought to the disk (fdatasync, against a power cut) by
/// a thread of its own, `mixengine-sync`, every SYNC_EVERY: the writer
/// never waits for the disk (on a Raspberry Pi 5's SD card, with 800 MB
/// pending, an fdatasync took over 10 s).  It syncs, then sleeps; told to
/// end (dropped), it wakes, syncs a last time and ends, nobody waiting
/// for it.  A disk slow to sync only spaces the syncs out.
struct Syncer {
    end: Arc<AtomicBool>,
    thread: Thread,
}

impl Syncer {
    fn start(file: &File) -> Result<Self> {
        let f = file.try_clone()?;
        let end = Arc::new(AtomicBool::new(false));
        let told = end.clone();
        let handle = std::thread::Builder::new().name("mixengine-sync".into()).spawn(move || {
            loop {
                let _ = f.sync_data();
                // (a spurious wake sleeps on until the second is up)
                let until = Instant::now() + SYNC_EVERY;
                while !told.load(Ordering::Acquire) {
                    let now = Instant::now();
                    if now >= until {
                        break;
                    }
                    std::thread::park_timeout(until - now);
                }
                if told.load(Ordering::Acquire) {
                    let _ = f.sync_data();
                    return;
                }
            }
        }).map_err(|e| Error(format!("cannot start the take's sync thread: {e}")))?;
        // (not joined: the last sync goes on by itself)
        Ok(Syncer { end, thread: handle.thread().clone() })
    }
}

impl Drop for Syncer {
    fn drop(&mut self) {
        self.end.store(true, Ordering::Release);
        self.thread.unpark();
    }
}

/// A take's file, as its extension says: FLAC (libFLAC's fastest level:
/// its frames carry their positions and checksums, so that a file cut
/// short, its header not written, reads up to its last whole frame: see
/// source/flac.rs) or WAV (its sizes kept up to date by `sync`); 24 bits
struct TakeWriter {
    /// (boxed: libFLAC writes to it through its callbacks)
    file: Box<BufWriter<File>>,
    /// A FLAC take: its encoder (null once finished)
    is_flac: bool,
    flac: *mut FLAC__StreamEncoder,
    path: PathBuf,
    stereo: bool,
    rate: u32,
    start: u64,
    /// How far the times blocks are placed by slid since `start` (see
    /// Take), and by how much at the last block
    shift: i64,
    slide: u64,
    /// The last block's frames (what it slid by was over them)
    last_n: usize,
    frames: u64,
    buf: Vec<u8>,
    samples: Vec<i32>,
    /// A pause under way (see Writer::handle), and those over
    pause: Option<(u64, u64)>,
    pauses: Vec<(u64, u64)>,
    /// The stretch of playback it is in (see heard.rs)
    leg: u64,
    /// Frames of the input still to leave out, the output having fallen
    /// behind (see Writer::handle)
    behind: u64,
    /// The thread bringing the file to the disk (see Syncer); None once
    /// told to end
    syncer: Option<Syncer>,
    /// A write failed (why): nothing written any more, the take ending
    /// there (written on, a WAV would get a hole in it once the disk has
    /// room again, what follows put early; a FLAC encoder, failed, fails
    /// on)
    failed: Option<String>,
}

// (the encoder is used by the writer thread alone)
unsafe impl Send for TakeWriter {}

const HEADER: u64 = 44;

unsafe extern "C" fn flac_write(_enc: *const FLAC__StreamEncoder, buffer: *const u8, bytes: usize,
                                _samples: u32, _frame: u32, client: *mut c_void)
                                -> FLAC__StreamEncoderWriteStatus {
    let file = unsafe { &mut *(client as *mut BufWriter<File>) };
    match file.write_all(unsafe { std::slice::from_raw_parts(buffer, bytes) }) {
        Ok(()) => FLAC__STREAM_ENCODER_WRITE_STATUS_OK,
        Err(_) => FLAC__STREAM_ENCODER_WRITE_STATUS_FATAL_ERROR,
    }
}

unsafe extern "C" fn flac_seek(_enc: *const FLAC__StreamEncoder, offset: u64, client: *mut c_void)
                               -> FLAC__StreamEncoderSeekStatus {
    let file = unsafe { &mut *(client as *mut BufWriter<File>) };
    match file.seek(SeekFrom::Start(offset)) {
        Ok(_) => FLAC__STREAM_ENCODER_SEEK_STATUS_OK,
        Err(_) => FLAC__STREAM_ENCODER_SEEK_STATUS_ERROR,
    }
}

unsafe extern "C" fn flac_tell(_enc: *const FLAC__StreamEncoder, offset: *mut u64,
                               client: *mut c_void) -> FLAC__StreamEncoderTellStatus {
    let file = unsafe { &mut *(client as *mut BufWriter<File>) };
    match file.stream_position() {
        Ok(at) => {
            unsafe { *offset = at };
            FLAC__STREAM_ENCODER_TELL_STATUS_OK
        }
        Err(_) => FLAC__STREAM_ENCODER_TELL_STATUS_ERROR,
    }
}

impl TakeWriter {
    fn create(path: &Path, rate: u32, stereo: bool, start: u64) -> Result<Self> {
        let ext = path.extension().and_then(|e| e.to_str()).map(|e| e.to_ascii_lowercase());
        let flac = match ext.as_deref() {
            Some("flac") => true,
            Some("wav") => false,
            _ => return Err(Error(format!("{}: a take is a .flac or .wav file",
                                          path.display()))),
        };
        let file = File::create(path).map_err(|e| Error(format!("{}: {e}", path.display())))?;
        let syncer = Syncer::start(&file)?;
        let ch: u16 = if stereo { 2 } else { 1 };
        let mut w = TakeWriter { file: Box::new(BufWriter::with_capacity(1 << 20, file)),
                                 is_flac: flac, flac: std::ptr::null_mut(), path: path.to_path_buf(), stereo,
                                 rate, start, shift: 0,
                                 // (it may slide already)
                                 slide: JITTER * tolerance(rate, 0), last_n: 0, frames: 0, buf: Vec::new(), samples: Vec::new(),
                                 pause: None, pauses: Vec::new(), leg: 0, behind: 0,
                                 syncer: Some(syncer),
                                 failed: None };
        if flac {
            unsafe {
                let enc = FLAC__stream_encoder_new();
                if enc.is_null() {
                    return Err(Error("cannot create a FLAC encoder".into()));
                }
                w.flac = enc;
                FLAC__stream_encoder_set_channels(enc, ch as u32);
                FLAC__stream_encoder_set_bits_per_sample(enc, 24);
                FLAC__stream_encoder_set_sample_rate(enc, rate);
                // (as for an export: see encode.rs)
                if FLAC__format_sample_rate_is_subset(rate) == 0 {
                    FLAC__stream_encoder_set_streamable_subset(enc, 0);
                }
                FLAC__stream_encoder_set_compression_level(enc, 0);
                let client = &mut *w.file as *mut BufWriter<File> as *mut c_void;
                if FLAC__stream_encoder_init_stream(enc, Some(flac_write), Some(flac_seek),
                                                    Some(flac_tell), None, client)
                    != FLAC__STREAM_ENCODER_INIT_STATUS_OK
                {
                    return Err(Error(format!("{}: cannot create the FLAC file",
                                             path.display())));
                }
            }
            return Ok(w);
        }
        let mut h = Vec::with_capacity(HEADER as usize);
        h.extend_from_slice(b"RIFF");
        h.extend_from_slice(&0u32.to_le_bytes());
        h.extend_from_slice(b"WAVEfmt ");
        h.extend_from_slice(&16u32.to_le_bytes());
        h.extend_from_slice(&1u16.to_le_bytes());
        h.extend_from_slice(&ch.to_le_bytes());
        h.extend_from_slice(&rate.to_le_bytes());
        h.extend_from_slice(&(rate * ch as u32 * 3).to_le_bytes());
        h.extend_from_slice(&(ch * 3).to_le_bytes());
        h.extend_from_slice(&24u16.to_le_bytes());
        h.extend_from_slice(b"data");
        h.extend_from_slice(&0u32.to_le_bytes());
        w.file.write_all(&h)?;
        Ok(w)
    }

    fn write(&mut self, l: &[f32], r: &[f32]) -> Result<()> {
        if let Some(why) = &self.failed {
            return Err(Error(why.clone()));
        }
        let result = self.encode(l, r);
        if let Err(e) = &result {
            self.failed = Some(e.0.clone());
        }
        result
    }

    fn encode(&mut self, l: &[f32], r: &[f32]) -> Result<()> {
        let q = |x: f32| ((x as f64 * 8388608.0).round().clamp(-8388608.0, 8388607.0)) as i32;
        if self.is_flac {
            self.samples.clear();
            for (a, b) in l.iter().zip(r) {
                self.samples.push(q(*a));
                if self.stereo {
                    self.samples.push(q(*b));
                }
            }
            if unsafe { FLAC__stream_encoder_process_interleaved(self.flac, self.samples.as_ptr(),
                                                                  l.len() as u32) } == 0 {
                return Err(Error("FLAC encoding failed (disk full?)".into()));
            }
        } else {
            // (a plain RIFF file: 4 GB at most, its sizes 32-bit; the
            // take ends there, whole, rather than with sizes wrapped)
            let block = if self.stereo { 6 } else { 3 };
            if HEADER + (self.frames + l.len() as u64) * block > u32::MAX as u64 {
                let hours = (u32::MAX as u64 - HEADER) / block / self.rate as u64 / 3600;
                return Err(Error(format!("a WAV take holds 4 GB at most (about {hours} \
                                          hours here): record to FLAC for longer")));
            }
            self.buf.clear();
            for (a, b) in l.iter().zip(r) {
                self.buf.extend_from_slice(&q(*a).to_le_bytes()[..3]);
                if self.stereo {
                    self.buf.extend_from_slice(&q(*b).to_le_bytes()[..3]);
                }
            }
            self.file.write_all(&self.buf)?;
        }
        self.frames += l.len() as u64;
        Ok(())
    }

    /// What was written given to the system, so that the file is whole
    /// should MixLab crash: the buffer written out, and a WAV's sizes
    /// brought up to date (a FLAC's frames need none).  Getting it to the
    /// disk, against a power cut, is the Syncer's.
    fn flush_to_system(&mut self) -> Result<()> {
        self.file.flush()?;
        if !self.is_flac {
            let f = self.file.get_mut();
            let data = self.frames * if self.stereo { 6 } else { 3 };
            f.seek(SeekFrom::Start(4))?;
            f.write_all(&((HEADER - 8 + data) as u32).to_le_bytes())?;
            f.seek(SeekFrom::Start(HEADER - 4))?;
            f.write_all(&(data as u32).to_le_bytes())?;
            f.seek(SeekFrom::End(0))?;
        }
        Ok(())
    }

    /// The take, complete; or as far as it could be written, with why
    /// not further (a FLAC take whose last frames or header could not be
    /// written reads up to its last whole frame; a WAV take, its sizes
    /// as last brought up to date)
    fn finish(mut self) -> Result<Take> {
        if !self.flac.is_null() {
            // (the last frame, then the header: the length, the MD5)
            let ok = unsafe { FLAC__stream_encoder_finish(self.flac) } != 0;
            unsafe { FLAC__stream_encoder_delete(self.flac) };
            self.flac = std::ptr::null_mut();
            if !ok && self.failed.is_none() {
                self.failed = Some("the end of the FLAC take could not be written (disk full?)"
                                   .into());
            }
        }
        if let Err(e) = self.flush_to_system() {
            self.failed.get_or_insert(e.0);
        }
        // (the last fdatasync, over all of it, asked and not waited for)
        drop(self.syncer.take());
        // (a pause the take ended in is no pause within it)
        Ok(Take { path: std::mem::take(&mut self.path), start: self.start,
                  shift: self.shift,
                  frames: self.frames, pauses: std::mem::take(&mut self.pauses),
                  error: self.failed.take() })
    }
}

impl Drop for TakeWriter {
    fn drop(&mut self) {
        if !self.flac.is_null() {
            // (left as it is: read up to its last whole frame)
            unsafe { FLAC__stream_encoder_delete(self.flac) };
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_take_queue_holds_as_long_at_any_rate() {
        // (cycles of 1024 frames: 5 s of a disk slower than the input at
        // 48 kHz; it was 1.4 s at 192 kHz)
        for rate in [44100, 48000, 96000, 192000, 384000] {
            let seconds = (queue_blocks(rate) * 1024) as f64 / rate as f64;
            assert!(seconds >= 5.0, "{rate} Hz: {seconds:.1} s");
        }
        assert_eq!(queue_blocks(48000), QUEUE);
    }

    #[test]
    fn a_wav_take_ends_at_4_gb_with_its_sizes_right() {
        // (the frames written so far set as if hours had been: the file
        // itself stays small; its header says what was counted)
        let dir = std::env::temp_dir().join(format!("mixengine-wav4g-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("t.wav");
        let mut w = TakeWriter::create(&path, 48000, true, 0).unwrap();
        let limit = (u32::MAX as u64 - HEADER) / 6;
        w.frames = limit - 100;
        let x = [0.25f32; 100];
        w.write(&x, &x).unwrap();
        let e = w.write(&x[..1], &x[..1]).unwrap_err();
        assert!(e.0.contains("4 GB at most (about 4 hours here)"), "{}", e.0);
        w.flush_to_system().unwrap();
        let h = std::fs::read(&path).unwrap();
        let size = |at: usize| u32::from_le_bytes(h[at..at + 4].try_into().unwrap()) as u64;
        assert_eq!(size(40), limit * 6);
        assert_eq!(size(4), HEADER - 8 + limit * 6);
        drop(w);
        std::fs::remove_dir_all(&dir).unwrap();
    }
}
