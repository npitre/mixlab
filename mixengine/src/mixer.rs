// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The real-time side: transport and mixing
//!
//! `Mixer::process` runs in the output's callback (or is called directly by
//! tests and offline drivers).  It never allocates, locks, does I/O or
//! waits.  It only reads complete cache rows, so all tracks always play
//! the same frames: if any track misses its samples, the whole mix pauses
//! (see docs/technical/ENGINE_DESIGN.md, "Transport").
//!
//! Playing backward reads the mix back from the output cache, which
//! forward playback fills (see outcache.rs and "Playing backward").

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::time::{Duration, Instant};

use crate::cache::{Cache, PAGE};
use crate::dsp::{self, Limiter, LimiterConfig};
use crate::effects::{self, Buffers, Chain, Garbage};
use crate::envelope::Envelope;
use crate::heard::{Heard, HeardNow, History};
use crate::outcache::OutCache;
use crate::parallel::Pool;
use crate::queue::{Consumer, Producer};
use crate::routing::{fill_moves, ring_len, Input, Line, Ring, Routing};
use crate::stretch::{Feed, Fed, Stretcher};

/// Internal processing block, also the fade length
pub const BLOCK: usize = effects::MAX_FRAMES;

/// The mix track (track 0 to the user): its effects run on the sum of
/// the tracks, before the output cache (see docs/technical/ENGINE_DESIGN.md, "The
/// mix track").  Commands and Engine calls take it as a track index.
pub const MASTER: usize = usize::MAX;

/// Soloed, but nothing that is there: a track the engine does not have
/// (a monitor track that is off).  Every feed into the mix track is
/// gated, and nothing takes their place: silence, as the solo means
/// (only that one heard, and it gives nothing).  Commands and Engine
/// calls take it as a solo's node.
pub const SOLO_NOTHING: usize = usize::MAX - 1;

/// (node, effect) packed into a u64 for Status::nonfinite_at (MASTER as
/// u32::MAX)
fn pack_nonfinite_at(node: usize, effect: usize) -> u64 {
    let node = if node == MASTER { u32::MAX as u64 } else { node as u64 };
    (node << 32) | effect as u64
}

/// Status::nonfinite_at unpacked: (node, effect), MASTER for the mix
/// track; None before any
pub fn unpack_nonfinite_at(packed: u64) -> Option<(usize, usize)> {
    if packed == u64::MAX {
        return None;
    }
    let node = (packed >> 32) as u32;
    let node = if node == u32::MAX { MASTER } else { node as usize };
    Some((node, (packed & 0xffff_ffff) as usize))
}

/// How a loop plays (Command::Loop, Engine::set_loop)
#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub enum LoopKind {
    /// Mixed as it plays, wrapping from its end to its start at the sample
    #[default]
    Exact,
    /// Mixed as it plays, its wrap faded as a seek (out at its end, in at
    /// its start): no click where the end and the start do not join
    Faded,
    /// Played from the output cache in both directions, as stored there
    /// with Prime (see `rendered`)
    Rendered,
}

pub enum Command {
    Play,
    Stop,
    /// Stop, then go back to this frame once faded out: where the sound
    /// was heard when stopping (see heard.rs)
    StopAt(u64),
    /// Seek to a frame; the sequence number is published once done
    Seek(u64, u64),
    /// Loop [start, end), played as LoopKind says
    Loop(u64, u64, LoopKind),
    Unloop,
    /// Replace a track's effect chain (the old one is sent back)
    Chain(usize, Box<Chain>),
    /// Track, effect, parameter, value
    Param(usize, usize, usize, f32),
    /// Track, effect, parameter, envelope (None: back to the value)
    Envelope(usize, usize, usize, Option<Box<Envelope>>),
    /// Track, effect, enabled
    Enable(usize, usize, bool),
    Mute(usize, bool),
    /// Play backward (true; starts playing), or forward again (false)
    Reverse(bool),
    /// The stretcher for playback speeds (the old one is sent back)
    Stretcher(Box<Stretcher>),
    /// Playback speed (pitch kept; needs a stretcher)
    Speed(f64),
    /// Frames of the mix rendered elsewhere, for the output cache (sent
    /// back once stored)
    Prime(Box<Primed>),
    /// The master limiter's settings
    Limiter(LimiterConfig),
    /// Where each track and bus goes (the old routing is sent back)
    Routing(Box<Routing>),
    /// Solo a track or bus (None: no solo): every feed into the mix track
    /// is gated, and what the soloed one gives out goes to it directly
    /// (see Graph::gave); SOLO_NOTHING: nothing does
    Solo(Option<usize>),
    /// Probe a node's chain (MASTER: the mix track's) just before its
    /// effect k (k = its effect count: its output), None to stop: what is
    /// there replaces the mix on the output, around the mix track's
    /// effects, as late as the mix would be (docs/technical/ROUTING_DESIGN.md,
    /// Probe).  A solo is set aside meanwhile.
    Probe(Option<(usize, usize)>),
    /// The devices' own lags (frames: how late each plays beyond what the
    /// audio server says): the main output's, then each output of its
    /// own's (Dest::Out order).  Every output is lined up on what is heard
    /// (see follow_latency, feed_outputs).
    Lags(usize, Box<Vec<usize>>),
    /// Playing goes on past the end of the project (silence there): while
    /// a take is being recorded, it ends only when stopped
    PastEnd(bool),
    /// Where each output of its own goes (see Dest::Out, feed.rs; the old
    /// ones are sent back)
    Feeds(Box<Vec<Option<std::sync::Arc<crate::feed::Feed>>>>),
}

impl Ring {
    /// Note a node's last n frames out (its channels: a mono one on both
    /// sides)
    fn push_node(&mut self, st: &TrackState, n: usize) {
        let (l, r) = (&st.bufs[0][..n], &st.bufs[st.out_ch.min(2) - 1][..n]);
        self.push(l, r);
    }
}

/// The position `off` frames from pos (before it if negative), following
/// the loop both ways
pub(crate) fn offset_in(looping: Option<(u64, u64)>, pos: u64, off: i64) -> u64 {
    if off >= 0 {
        return advance_in(looping, pos, off as usize);
    }
    match looping {
        Some((s, e)) if pos >= s && pos < e => {
            s + ((pos - s) as i64 + off).rem_euclid((e - s) as i64) as u64
        }
        _ => pos.saturating_sub(off.unsigned_abs()),
    }
}

/// Frames [start, start + l.len()) of the mix, before the master limiter
pub struct Primed {
    pub start: u64,
    pub l: Vec<f32>,
    pub r: Vec<f32>,
    /// The mix they were rendered from (see Engine::prime)
    pub generation: u64,
}

/// State published by the real-time thread
pub struct Status {
    pub position: AtomicU64,
    pub playing: AtomicBool,
    /// Looping over a region
    pub looping: AtomicBool,
    /// Commands applied so far (the control side counts those it sent:
    /// until they match, the fields here predate its last commands).
    /// Stored last, with Release ordering.
    pub applied: AtomicU64,
    /// Starvation pauses so far
    pub pauses: AtomicU64,
    /// Set when playback stopped at the end of the project
    pub ended: AtomicBool,
    /// Playing backward (false as soon as it is to go forward again, even
    /// while the backward playback fades out)
    pub reverse: AtomicBool,
    /// Set when playing backward stopped for want of cached output
    pub exhausted: AtomicBool,
    /// Shared with the decoders, which then stop favouring the target
    pub seek_done: Arc<AtomicU64>,
    /// Peaks since last read (f32 bits; positive floats order like u32)
    pub track_peaks: Box<[AtomicU32]>,
    pub master_peaks: [AtomicU32; 2],
    /// The mix's peaks before the limiter (the mix track's level, which
    /// its volume sets: it may go beyond full scale)
    pub mix_peaks: [AtomicU32; 2],
    /// Largest limiter gain reduction since last read (1 - gain, f32 bits)
    pub reduction: AtomicU32,
    /// Frames clipped so far: by the limiter's safety clip at its ceiling,
    /// or at full scale at the output (whatever the limiter does)
    pub clips: AtomicU64,
    /// Non-finite samples from plugins, replaced with silence (all tracks)
    pub nonfinite: AtomicU64,
    /// Where the last of them came from (see note_nonfinite): its node
    /// (a track, tracks + a bus, or MASTER as u32::MAX) in the high 32
    /// bits, its effect's index in the low ones; u64::MAX: none yet
    pub nonfinite_at: AtomicU64,
    /// What is heard (see heard.rs), with an output
    pub heard: Arc<Heard>,
    /// Longest time an output cycle took since last read (ns)
    pub cycle_ns: AtomicU64,
    /// Blocks left silent while the tracks' chains were being primed
    /// (see Mixer::prime_tracks)
    pub primings: AtomicU64,
    /// Tracks' blocks processed by the mixing threads other than the
    /// real-time one so far (see parallel.rs)
    pub helped: AtomicU64,
    /// Times those threads were refused the real-time priority so far
    /// (mixing then on the real-time one alone until they have it)
    pub rt_refused: AtomicU64,
    /// The effect whose movement was stopped last (its latency changed as
    /// it was moved: see Chain::check_moved), as nonfinite_at
    pub move_stopped: AtomicU64,
    /// How far beyond a position the mixer reads, its effects' latencies as
    /// they report them now (see reads_ahead): shared with the decoders
    /// (Decoders::reads_ahead), which read that much further
    pub reads_ahead: Arc<AtomicU64>,
    /// How far before a position the mixer reads when starting there (a
    /// send before a lookahead: see Routing::time): shared with the
    /// decoders (Decoders::reads_behind)
    pub reads_behind: Arc<AtomicU64>,
    /// Timing the real-time thread's work (see PROFILE), off by default
    pub profiling: AtomicBool,
    /// Nanoseconds spent in each part of PROFILE since last read
    pub profile: [AtomicU64; PROFILE.len()],
}

/// The parts of the real-time thread's work timed when profiling (see
/// Engine::profile), in nanoseconds; "frames" counts the frames mixed.
/// "tracks" is the time the real-time thread spends having the tracks
/// rendered (its own share and waiting for the mixing threads'),
/// "track-work" the time all threads spent rendering them, "track-work-rt"
/// the real-time thread's share of it.
pub const PROFILE: [&str; 12] = ["callback", "commands", "render", "tracks", "track-work",
                                 "track-work-rt", "gave", "buses", "sum", "master", "latency",
                                 "frames"];
const P_CALLBACK: usize = 0;
const P_COMMANDS: usize = 1;
const P_RENDER: usize = 2;
const P_TRACKS: usize = 3;
const P_TRACK_WORK: usize = 4;
const P_TRACK_WORK_RT: usize = 5;
const P_GAVE: usize = 6;
const P_BUSES: usize = 7;
const P_SUM: usize = 8;
const P_MASTER: usize = 9;
const P_LATENCY: usize = 10;
const P_FRAMES: usize = 11;

thread_local! {
    /// Set on the real-time thread while it mixes (profiling)
    static ON_RT: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

impl Status {
    /// When profiling, the time now (see lap)
    fn clock(&self) -> Option<std::time::Instant> {
        self.profiling.load(Ordering::Relaxed).then(std::time::Instant::now)
    }

    /// Add the time since `since` to part i of the profile; the time now
    fn lap(&self, i: usize, since: Option<std::time::Instant>) -> Option<std::time::Instant> {
        let since = since?;
        let now = std::time::Instant::now();
        self.profile[i].fetch_add((now - since).as_nanos() as u64, Ordering::Relaxed);
        Some(now)
    }

    /// The profile since last read, in seconds (frames: a count), reset
    pub fn take_profile(&self) -> Vec<(&'static str, f64)> {
        PROFILE.iter().zip(&self.profile).map(|(&name, v)| {
            let v = v.swap(0, Ordering::Relaxed);
            (name, if name == "frames" { v as f64 } else { v as f64 * 1e-9 })
        }).collect()
    }

    /// Count the non-finite samples node's chain made since it had
    /// `before`, and note where they came from (see nonfinite_at)
    fn note_nonfinite(&self, node: usize, chain: &Chain, before: u64) {
        if chain.nonfinite != before {
            self.nonfinite.fetch_add(chain.nonfinite - before, Ordering::Relaxed);
            self.nonfinite_at.store(pack_nonfinite_at(node, chain.nonfinite_at),
                                    Ordering::Relaxed);
        }
    }

    /// Note an effect of node's chain whose movement was stopped
    fn note_stopped(&self, node: usize, chain: &mut Chain) {
        if let Some(k) = chain.stopped.take() {
            self.move_stopped.store(pack_nonfinite_at(node, k), Ordering::Relaxed);
        }
    }

    pub fn new(tracks: usize) -> Self {
        Self::with_seek_done(tracks, Arc::new(AtomicU64::new(0)))
    }

    pub fn with_seek_done(tracks: usize, seek_done: Arc<AtomicU64>) -> Self {
        Status {
            position: AtomicU64::new(0),
            playing: AtomicBool::new(false),
            looping: AtomicBool::new(false),
            applied: AtomicU64::new(0),
            pauses: AtomicU64::new(0),
            ended: AtomicBool::new(false),
            reverse: AtomicBool::new(false),
            exhausted: AtomicBool::new(false),
            seek_done,
            track_peaks: (0..tracks).map(|_| AtomicU32::new(0)).collect(),
            master_peaks: [AtomicU32::new(0), AtomicU32::new(0)],
            mix_peaks: [AtomicU32::new(0), AtomicU32::new(0)],
            reduction: AtomicU32::new(0),
            clips: AtomicU64::new(0),
            nonfinite: AtomicU64::new(0),
            nonfinite_at: AtomicU64::new(u64::MAX),
            move_stopped: AtomicU64::new(u64::MAX),
            heard: Arc::new(Heard::default()),
            cycle_ns: AtomicU64::new(0),
            primings: AtomicU64::new(0),
            helped: AtomicU64::new(0),
            rt_refused: AtomicU64::new(0),
            reads_ahead: Arc::new(AtomicU64::new(0)),
            reads_behind: Arc::new(AtomicU64::new(0)),
            profiling: AtomicBool::new(false),
            profile: std::array::from_fn(|_| AtomicU64::new(0)),
        }
    }

    /// Take a peak (resets it)
    pub fn take(a: &AtomicU32) -> f32 {
        f32::from_bits(a.swap(0, Ordering::Relaxed))
    }
}

fn raise(a: &AtomicU32, v: f32) {
    a.fetch_max(v.to_bits(), Ordering::Relaxed);
}

struct TrackState {
    chain: Box<Chain>,
    mute: bool,
    /// Where the track's input goes on: the frame after the last one its
    /// chain was given (None: nothing given yet, or a new chain).  A
    /// track whose effects delay the sound reads that far ahead (see
    /// render); when its next input is not this one, its chain is primed
    /// first.
    next_in: Option<u64>,
    /// Priming under way, spread over several blocks: the input it is
    /// for, and the frames given so far (see prime_tracks)
    priming: Option<(u64, usize)>,
    /// Its own buffers, and the channels at the end of its chain: what it
    /// made of the last block (tracks are processed on several threads,
    /// then summed in order: see render)
    bufs: Buffers,
    out_ch: usize,
    /// A live track (see engine::TrackSpec::live): what the input gets
    /// instead of its frames
    live: bool,
    /// Left silent without going through its chain (stopped, the live
    /// tracks alone: see render; or at rest): what its chain kept of the last block
    /// processed (a send's copy, the probe's) is not to be given again
    skipped: bool,
    /// Whether the input gathered last was all silence (the cache's zero
    /// page, or past the end; a bus's, what feeds it): see Chain::rest
    in_silent: bool,
}

/// What a track's processing reads besides its own state (shared by the
/// threads mixing the tracks)
#[derive(Clone, Copy)]
struct TrackCtx<'a> {
    cache: &'a Cache,
    status: &'a Status,
    looping: Option<(u64, u64)>,
    /// What the input got for this block, for the live tracks (None:
    /// silence, a block not played live: see Mixer::live_now)
    live: Option<(&'a [f32], &'a [f32])>,
    /// Only the live tracks: the others give silence (stopped, see
    /// Mixer::block_live)
    live_only: bool,
}

/// The tracks, for the threads mixing them: each takes its own (see
/// parallel.rs), so no two use one at once
struct TracksPtr(*mut TrackState);
unsafe impl Sync for TracksPtr {}

impl TracksPtr {
    /// Safety: t within the tracks, and used by one thread at a time
    #[allow(clippy::mut_from_ref)]
    unsafe fn track(&self, t: usize) -> &mut TrackState {
        unsafe { &mut *self.0.add(t) }
    }

    /// Safety: t within the tracks, written by no thread meanwhile
    unsafe fn read(&self, t: usize) -> &TrackState {
        unsafe { &*self.0.add(t) }
    }
}

impl TrackState {
    fn new(chain: Box<Chain>) -> Self {
        TrackState { chain, mute: false, next_in: None, priming: None,
                     bufs: effects::new_buffers(), out_ch: 1, live: false, skipped: false,
                     in_silent: false }
    }

    /// Track t's frames for segs (consecutive in the buffers), from the
    /// cache rows (silence past the end of the project)
    fn gather(&mut self, t: usize, segs: &[(u64, usize)], ctx: &TrackCtx) {
        let channels = ctx.cache.layout.channels[t];
        let mut at = 0;
        self.in_silent = true;
        for &(p, len) in segs {
            let mut f = p;
            let mut left = len;
            while left > 0 {
                let r = (f / PAGE as u64) as usize;
                let off = (f % PAGE as u64) as usize;
                let m = left.min(PAGE - off);
                match ctx.cache.complete_row(r) {
                    Some(row) => {
                        self.in_silent &= row.silent(t);
                        for (c, buf) in self.bufs[..channels].iter_mut().enumerate() {
                            buf[at..at + m].copy_from_slice(&row.channel(t, c)[off..off + m]);
                        }
                    }
                    // Past the end of the project
                    None => {
                        for buf in &mut self.bufs[..channels] {
                            buf[at..at + m].fill(0.0);
                        }
                    }
                }
                at += m;
                f += m as u64;
                left -= m;
            }
        }
    }

    /// Process segs through the chain of node `node` (counting the
    /// non-finite samples its plugins made); the channels out
    fn process(&mut self, node: usize, segs: &[(u64, usize)], ctx: &TrackCtx) -> usize {
        self.skipped = false;
        let before = self.chain.nonfinite;
        let ch = self.chain.process(&mut self.bufs, segs);
        ctx.status.note_nonfinite(node, &self.chain, before);
        ctx.status.note_stopped(node, &mut self.chain);
        let n: usize = segs.iter().map(|s| s.1).sum();
        self.chain.rest(self.in_silent, &self.bufs, ch, n);
        ch
    }

    /// Whether its last frames out are silence (its sends may sound)
    fn gave_silence(&self) -> bool {
        self.skipped || self.chain.gave_silence()
    }

    /// process, for a bus, its buffers holding what feeds it summed: not
    /// run, its effects at rest, while that is silence (as a track's, see
    /// render_from).  `fed`: something was added; else it is known to be
    fn process_sum(&mut self, node: usize, segs: &[(u64, usize)], fed: bool, ctx: &TrackCtx)
                   -> usize {
        let n: usize = segs.iter().map(|s| s.1).sum();
        self.in_silent = !fed
            || dsp::silent(&self.bufs[0][..n]) && dsp::silent(&self.bufs[1][..n]);
        if self.in_silent && self.chain.rests(segs, self.chain.is_moved(n)) {
            self.skipped = true;
            return 1;
        }
        self.process(node, segs, ctx)
    }

    /// Whether track t's input for segs is all silence (the cache's zero
    /// page, or past the end of the project)
    fn silent_input(&self, t: usize, segs: &[(u64, usize)], ctx: &TrackCtx) -> bool {
        segs.iter().filter(|s| s.1 > 0).all(|&(p, len)| {
            let r0 = (p / PAGE as u64) as usize;
            let r1 = ((p + len as u64 - 1) / PAGE as u64) as usize;
            (r0..=r1).all(|r| ctx.cache.complete_row(r).map_or(true, |row| row.silent(t)))
        })
    }

    /// Its chain's latency, as compensated (Chain::compensated)
    fn latency(&self) -> usize {
        self.chain.compensated()
    }

    /// Fill track t's chain with `latency` frames, what comes out dropped:
    /// `silent` frames of silence (before the project's start, as the
    /// export gives them, at position 0 for the automation), then the
    /// frames from `from` (following the loop).  Its next input, after
    /// them, then comes out as the frames from `latency` before.  From
    /// frame `done` of those on (a priming resumed), until `deadline` if
    /// any has passed (checked every BLOCK frames): returns the frames
    /// given in all.
    #[allow(clippy::too_many_arguments)]
    fn prime(&mut self, t: usize, from: u64, silent: usize, latency: usize, done: usize,
             deadline: Option<Instant>, ctx: &TrackCtx) -> usize {
        let mut done = done;
        while done < latency {
            if deadline.is_some_and(|d| Instant::now() >= d) {
                break;
            }
            if done < silent {
                let len = (silent - done).min(BLOCK);
                for b in self.bufs.iter_mut() {
                    b[..len].fill(0.0);
                }
                self.in_silent = true;
                self.process(t, &[(0, len)], ctx);
                done += len;
                continue;
            }
            let p = advance_in(ctx.looping, from, done - silent);
            let to_end = match ctx.looping {
                Some((_, e)) if p < e => (e - p) as usize,
                _ => usize::MAX,
            };
            let len = (latency - done).min(to_end).min(BLOCK);
            self.gather(t, &[(p, len)], ctx);
            self.process(t, &[(p, len)], ctx);
            done += len;
        }
        done
    }

    /// Track t's frames for the block [pos, pos + n) mixed, into its
    /// buffers (out_ch channels).  A track whose effects delay the sound
    /// reads that far ahead, so that what comes out is these frames, as
    /// the others'; its chain primed first with the frames before, when
    /// its input does not go on from the last (a start, a seek, a new
    /// chain, another latency)
    fn render(&mut self, t: usize, pos: u64, n: usize, ctx: &TrackCtx) {
        if self.live || ctx.live_only {
            // (what the input got, as it got it: no reading ahead; the
            // others silent)
            let live = ctx.live.filter(|_| self.live);
            for (c, buf) in self.bufs[..2].iter_mut().enumerate() {
                match live {
                    Some((l, r)) => buf[..n].copy_from_slice(&[l, r][c][..n]),
                    None => buf[..n].fill(0.0),
                }
            }
            if !self.live {
                self.out_ch = 1;
                self.skipped = true;
                return;
            }
            let (segs, k) = segments_in(ctx.looping, pos, n);
            self.in_silent = false;
            self.out_ch = self.process(t, &segs[..k], ctx);
            return;
        }
        if self.unready(pos, ctx) {
            // (at once: a chain replaced while playing, see prime_tracks
            // for a start)
            self.make_ready(t, pos, ctx);
        }
        let read = advance_in(ctx.looping, pos, self.latency());
        self.render_from(t, read, n, ctx);
    }

    /// Whether its chain is to be primed to give out the frames from `pos`
    /// on: its effects delay the sound, and were last given others
    fn unready(&self, pos: u64, ctx: &TrackCtx) -> bool {
        let latency = self.latency();
        latency > 0 && !self.live && !ctx.live_only
            && self.next_in != Some(advance_in(ctx.looping, pos, latency))
    }

    /// Its chain primed at once, to give out the frames from `pos` on; what
    /// moves it held as filled for them (to be filled again after)
    fn make_ready(&mut self, t: usize, pos: u64, ctx: &TrackCtx) {
        let latency = self.latency();
        self.chain.hold_moved();
        self.prime(t, pos, 0, latency, 0, None, ctx);
        self.priming = None;
        self.next_in = Some(advance_in(ctx.looping, pos, latency));
    }

    /// render, given where its input is (`read`: in a pre-roll, primed by
    /// prime_tracks, its output may be before the project's start)
    fn render_from(&mut self, t: usize, read: u64, n: usize, ctx: &TrackCtx) {
        let (tsegs, tk) = segments_in(ctx.looping, read, n);
        self.next_in = Some(advance_in(ctx.looping, read, n));
        if self.chain.quiet(&tsegs[..tk])
            || (self.chain.resting() && self.silent_input(t, &tsegs[..tk], ctx)
                && self.chain.rests(&tsegs[..tk], self.chain.is_moved(n))) {
            // (outside its window, or its effects at rest on silence:
            // silence, nothing read or processed; its sends and probe give
            // silence too)
            for b in self.bufs[..2].iter_mut() {
                b[..n].fill(0.0);
            }
            self.out_ch = 1;
            self.skipped = true;
            return;
        }
        self.gather(t, &tsegs[..tk], ctx);
        self.out_ch = self.process(t, &tsegs[..tk], ctx);
    }
}

/// Split frames [pos, pos + n) at the loop's end: up to 2 segments
fn segments_in(looping: Option<(u64, u64)>, pos: u64, n: usize) -> ([(u64, usize); 2], usize) {
    if let Some((s, e)) = looping {
        if pos < e && pos + n as u64 > e {
            let first = (e - pos) as usize;
            return ([(pos, first), (s, n - first)], 2);
        }
    }
    ([(pos, n), (0, 0)], 1)
}

/// The position n frames after pos, following the loop
fn advance_in(looping: Option<(u64, u64)>, pos: u64, n: usize) -> u64 {
    let next = pos + n as u64;
    match looping {
        // (any number of times round: a track reading ahead may go round
        // a short loop more than once)
        Some((s, e)) if pos < e && next >= e => s + (next - e) % (e - s),
        _ => next,
    }
}

/// The tracks and buses with their routing, for processing the buses
/// (on the real-time thread, after the tracks: see Mixer::render) and
/// priming them.  A node: a track's index, or the number of tracks + a
/// bus's.
struct Graph<'a> {
    tracks: &'a mut [TrackState],
    buses: &'a mut [TrackState],
    routing: &'a mut Routing,
    ctx: TrackCtx<'a>,
    /// The node soloed, and where its output is noted (see Command::Solo)
    solo: Option<usize>,
    solo_ring: &'a mut Ring,
    /// The node probed, if any (then its signal is noted in solo_ring)
    probe: Option<usize>,
}

impl Graph<'_> {
    fn st(&self, node: usize) -> &TrackState {
        let tracks = self.tracks.len();
        if node < tracks { &self.tracks[node] } else { &self.buses[node - tracks] }
    }

    /// A node gave out n frames: its level measured, and noted where they
    /// are read later (the soloed output, its delay lines) unless `note`
    /// is false (what a pre-rolled bus gives out is dropped)
    fn gave(&mut self, node: usize, n: usize, note: bool) {
        let tracks = self.tracks.len();
        let st = if node < tracks { &self.tracks[node] } else { &self.buses[node - tracks] };
        // (silence: nothing to measure)
        if !st.gave_silence() {
            let (l, r) = (&st.bufs[0][..n], &st.bufs[st.out_ch.min(2) - 1][..n]);
            let peak = dsp::peak(l).max(dsp::peak(r));
            raise(&self.ctx.status.track_peaks[node], peak);
        }
        if !note {
            return;
        }
        // (skipped: its sends and its probe give silence, as its output)
        let zero = [0f32; BLOCK];
        let skipped = st.skipped;
        if self.probe == Some(node) && skipped {
            self.solo_ring.push(&zero[..n], &zero[..n]);
        } else if self.probe == Some(node) {
            match st.chain.probed() {
                Some((b, ch)) => self.solo_ring.push(&b[0][..n], &b[ch.min(2) - 1][..n]),
                None => self.solo_ring.push_node(st, n),
            }
        } else if self.probe.is_none() && self.solo == Some(node) {
            self.solo_ring.push_node(st, n);
        }
        if let Some(Some(ring)) = self.routing.out_ring.get_mut(node) {
            ring.push_node(st, n);
        }
        for i in 0..self.routing.node_sends[node].len() {
            let k = self.routing.node_sends[node][i];
            let fx = self.routing.sends[k].fx;
            let Some(ring) = self.routing.send_ring.get_mut(k) else { continue };
            match st.chain.send(fx).filter(|_| !skipped) {
                Some((bufs, ch)) => ring.push(&bufs[0][..n], &bufs[ch.min(2) - 1][..n]),
                // (bypassed: it sends nothing)
                None => ring.push(&zero[..n], &zero[..n]),
            }
        }
        for i in 0..self.routing.node_followers[node].len() {
            let f = self.routing.node_followers[node][i];
            if let Some(line) = self.routing.lines.get_mut(f) {
                self.routing.followers[f].note(&st.chain, skipped, st.mute, n, line);
            }
        }
    }

    /// A node's movements for its next n frames, what moves it done (see
    /// routing::fill_moves)
    fn fill_moves(&mut self, node: usize, n: usize) {
        for i in 0..self.routing.movers[node].len() {
            let k = self.routing.movers[node][i];
            let from = self.routing.followers[self.routing.moves[k].from].node;
            self.routing.moves[k].muted = self.st(from).mute;
        }
        let tracks = self.tracks.len();
        let rt = &*self.routing;
        let st = if node < tracks { &mut self.tracks[node] } else { &mut self.buses[node - tracks] };
        fill_moves(rt, &rt.movers[node], &mut st.chain, n, |f| rt.lines.get(f), |k| rt.moves[k].muted);
    }

    /// Track t, moved: rendered once what moves it is (`read`: where its
    /// input is, in the pre-roll; else its output is at `pos`)
    fn render_moved(&mut self, t: usize, pos: u64, read: Option<u64>, n: usize) {
        self.fill_moves(t, n);
        let ctx = self.ctx;
        match read {
            Some(read) => self.tracks[t].render_from(t, read, n, &ctx),
            None => {
                if self.tracks[t].unready(pos, &ctx) {
                    self.tracks[t].make_ready(t, pos, &ctx);
                    self.fill_moves(t, n);
                }
                self.tracks[t].render(t, pos, n, &ctx);
            }
        }
        self.gave(t, n, true);
    }

    /// Add what an input gives (its last n frames out, as late as its
    /// delay; nothing from a muted node) to l and r
    fn add_input(&self, input: Input, n: usize, l: &mut [f32], r: &mut [f32]) -> bool {
        add_input(self.routing, &|m| self.st(m), input, n, l, r)
    }

    /// Make a node's next output be the frames from `out` on (following
    /// the loop), while playing on (a chain or the routing changed): a
    /// track's chain primed (see TrackState::prime); a bus whose effects
    /// delay the sound pre-rolled, what feeds it made ready from `out`,
    /// then run through it for its latency, what comes out dropped.
    /// Without sends only (each node then has one consumer); see
    /// Mixer::prime_tracks for a start.  Priming tracks stops at
    /// `deadline` if any: whether the node is ready.
    fn ready_from(&mut self, node: usize, out: u64, deadline: Option<Instant>) -> bool {
        let looping = self.ctx.looping;
        let tracks = self.tracks.len();
        if node < tracks {
            return prime_track(&mut self.tracks[node], node, out, 0, deadline, &self.ctx);
        }
        let b = node - tracks;
        let latency = self.buses[b].latency();
        let read = advance_in(looping, out, latency);
        if latency == 0 || self.buses[b].next_in == Some(read) {
            return self.inputs_ready_from(b, read, deadline);
        }
        if !self.inputs_ready_from(b, out, deadline) {
            return false;
        }
        let (mut done, mut p) = (0, out);
        while done < latency {
            let to_end = match looping {
                Some((_, e)) if p < e => (e - p) as usize,
                _ => usize::MAX,
            };
            let len = (latency - done).min(to_end).min(BLOCK);
            self.render_inputs(b, p, len);
            // (what comes out is dropped)
            self.process_bus(b, p, len, false);
            done += len;
            p = advance_in(looping, p, len);
        }
        true
    }

    fn inputs_ready_from(&mut self, b: usize, out: u64, deadline: Option<Instant>) -> bool {
        // (by index: a clone of the list would allocate, on the
        // real-time thread)
        for k in 0..self.routing.inputs[b].len() {
            if let Input::Out(c) = self.routing.inputs[b][k] {
                if !self.ready_from(c, out, deadline) {
                    return false;
                }
            }
        }
        true
    }

    /// What feeds bus b, frames [pos, pos + n) out of each (one after the
    /// other, on this thread; without sends, see ready_from)
    fn render_inputs(&mut self, b: usize, pos: u64, n: usize) {
        let tracks = self.tracks.len();
        for i in 0..self.routing.inputs[b].len() {
            let Input::Out(c) = self.routing.inputs[b][i] else { continue };
            if c < tracks {
                // (nothing moved: see Routing::branches)
                self.tracks[c].render(c, pos, n, &self.ctx);
                self.gave(c, n, true);
            } else {
                let read = advance_in(self.ctx.looping, pos, self.buses[c - tracks].latency());
                self.render_bus(c - tracks, read, n, true, false);
            }
        }
    }

    /// Bus b's frames out for frames [read, read + n) in (its latency
    /// before): what feeds it summed and run through its chain.  What
    /// feeds it is processed first if `inputs` (else it was: the tracks in
    /// parallel, the buses before this one).  A bus whose chain is not
    /// where it should be (it or the routing changed while playing) is
    /// primed first, without sends; in a pre-roll (`preroll`) it is
    /// joining, and needs nothing.
    fn render_bus(&mut self, b: usize, read: u64, n: usize, inputs: bool, preroll: bool) {
        let latency = self.buses[b].latency();
        let mut inputs = inputs;
        if !preroll && latency > 0 && self.buses[b].next_in != Some(read)
            && !self.routing.branches() {
            // (at once: a chain or the routing changed while playing; its
            // output there, its latency before what it is given)
            let out = offset_in(self.ctx.looping, read, -(latency as i64));
            self.ready_from(self.tracks.len() + b, out, None);
            inputs = true;
        }
        if inputs {
            self.render_inputs(b, read, n);
        }
        self.process_bus(b, read, n, true);
    }

    /// Sum what feeds bus b (its last n frames, see add_input) and run it
    /// through the bus's chain, as frames [read, read + n) in; then noted
    /// (see gave) if `note`
    fn process_bus(&mut self, b: usize, read: u64, n: usize, note: bool) {
        let tracks = self.tracks.len();
        let mut bufs = std::mem::take(&mut self.buses[b].bufs);
        bufs[0][..n].fill(0.0);
        bufs[1][..n].fill(0.0);
        let mut fed = false;
        {
            let (l, r) = bufs.split_at_mut(1);
            for i in 0..self.routing.inputs[b].len() {
                fed |= self.add_input(self.routing.inputs[b][i], n, &mut l[0][..n], &mut r[0][..n]);
            }
        }
        self.fill_moves(tracks + b, n);
        let bus = &mut self.buses[b];
        bus.bufs = bufs;
        let (segs, k) = segments_in(self.ctx.looping, read, n);
        bus.next_in = Some(advance_in(self.ctx.looping, read, n));
        bus.out_ch = bus.process_sum(tracks + b, &segs[..k], fed, &self.ctx);
        self.gave(tracks + b, n, note);
    }
}

/// Add what an input gives (its last n frames out, as late as its delay;
/// nothing from a muted node) to l and r; st: a node's state.  False if it
/// gives only silence: nothing was added
fn add_input<'a>(rt: &Routing, st: &dyn Fn(usize) -> &'a TrackState, input: Input, n: usize,
                 l: &mut [f32], r: &mut [f32]) -> bool {
    match input {
        Input::Out(m) => {
            let st = st(m);
            if st.mute {
                return false;
            }
            match rt.out_ring.get(m) {
                Some(Some(ring)) => ring.add_delayed(rt.out_delay[m], n, l, r),
                // (nothing to add)
                _ if st.gave_silence() => false,
                _ => {
                    dsp::add_to_mix(&st.bufs, st.out_ch, n, l, r);
                    true
                }
            }
        }
        Input::Send(k) => {
            if rt.sends[k].node != MASTER && st(rt.sends[k].node).mute {
                return false;
            }
            rt.send_ring.get(k).is_some_and(|ring| ring.add_delayed(rt.send_delay[k], n, l, r))
        }
    }
}

/// A block's nodes as they get done on the mixing threads (see
/// Mixer::render, when nothing is soloed or probed and no bus is to be
/// made ready first): each node noted as it is done (its level, its own
/// delay lines: as Graph::gave), each bus, and each track moved by an
/// envelope send, ready as soon as all that feeds or moves it is done, then
/// processed by the real-time thread (see drain: each
/// bus on the same thread every block, its plugins' state at hand,
/// rather than wherever its last input was done)
struct Flow<'a> {
    rt: &'a Routing,
    /// The routing's delay lines, each written by its node only
    out_rings: RingsPtr<Option<Ring>>,
    send_rings: RingsPtr<Ring>,
    lines: RingsPtr<Line>,
    tracks: TracksPtr,
    buses: TracksPtr,
    count: usize,
    ctx: &'a TrackCtx<'a>,
    pos: u64,
    n: usize,
}

struct RingsPtr<T>(*mut T, usize);
unsafe impl<T> Sync for RingsPtr<T> {}

impl<T> RingsPtr<T> {
    /// Safety: written by one thread at a time (its node's), read once
    /// written (by what that node feeds, after it)
    #[allow(clippy::mut_from_ref)]
    unsafe fn get(&self, i: usize) -> Option<&mut T> {
        (i < self.1).then(|| unsafe { &mut *self.0.add(i) })
    }
}

impl Flow<'_> {
    /// A node's state: done, or being done by the calling thread
    unsafe fn st(&self, node: usize) -> &TrackState {
        unsafe {
            if node < self.count { self.tracks.read(node) } else { self.buses.read(node - self.count) }
        }
    }

    /// Node done: noted (as Graph::gave, with no solo nor probe), then
    /// the buses it feeds counted down, those it gives the last input
    /// processed here
    unsafe fn done(&self, node: usize) {
        let (st, n) = (unsafe { self.st(node) }, self.n);
        if !st.gave_silence() {
            let (l, r) = (&st.bufs[0][..n], &st.bufs[st.out_ch.min(2) - 1][..n]);
            let peak = dsp::peak(l).max(dsp::peak(r));
            raise(&self.ctx.status.track_peaks[node], peak);
        }
        if let Some(Some(ring)) = unsafe { self.out_rings.get(node) } {
            ring.push_node(st, n);
        }
        let zero = [0f32; BLOCK];
        for &k in &self.rt.node_sends[node] {
            let Some(ring) = (unsafe { self.send_rings.get(k) }) else { continue };
            match st.chain.send(self.rt.sends[k].fx).filter(|_| !st.skipped) {
                Some((bufs, ch)) => ring.push(&bufs[0][..n], &bufs[ch.min(2) - 1][..n]),
                // (bypassed: it sends nothing)
                None => ring.push(&zero[..n], &zero[..n]),
            }
        }
        for &f in &self.rt.node_followers[node] {
            if let Some(line) = unsafe { self.lines.get(f) } {
                self.rt.followers[f].note(&st.chain, st.skipped, st.mute, n, line);
            }
        }
        for &m in &self.rt.consumers[node] {
            if self.rt.pending[m].fetch_sub(1, Ordering::AcqRel) == 1 {
                self.ready(m);
            }
        }
    }

    /// Node m ready: listed for the real-time thread
    fn ready(&self, m: usize) {
        let slot = self.rt.ready_end.fetch_add(1, Ordering::AcqRel);
        self.rt.ready[slot].store(m as u32 + 1, Ordering::Release);
    }

    /// Process the nodes ready from slot `next` on (the real-time thread
    /// only); whether there was any
    unsafe fn drain(&self, next: &mut usize) -> bool {
        let mut any = false;
        while *next < self.rt.ready_end.load(Ordering::Acquire) {
            let m = self.rt.ready[*next].load(Ordering::Acquire);
            if m == 0 {
                break; // (its slot taken, not written yet)
            }
            *next += 1;
            let m = m as usize - 1;
            match m.checked_sub(self.count) {
                Some(b) => unsafe { self.bus(b) },
                None => unsafe { self.track(m) },
            }
            any = true;
        }
        any
    }

    /// The movements of a node ready, for these frames
    unsafe fn fill(&self, node: usize, chain: &mut Chain) {
        let rt = self.rt;
        fill_moves(rt, &rt.movers[node], chain, self.n,
                   |f| unsafe { self.lines.get(f) }.map(|l| &*l),
                   |k| unsafe { self.st(rt.followers[rt.moves[k].from].node) }.mute);
    }

    /// Track t, moved, all that moves it done: processed, then done
    unsafe fn track(&self, t: usize) {
        // Safety: as for a bus (see below)
        let tr = unsafe { self.tracks.track(t) };
        let at = self.ctx.status.clock();
        let pos = advance_in(self.ctx.looping, self.pos, self.rt.lead[t]);
        unsafe { self.fill(t, &mut tr.chain) };
        if tr.unready(pos, self.ctx) {
            tr.make_ready(t, pos, self.ctx);
            unsafe { self.fill(t, &mut tr.chain) };
        }
        tr.render(t, pos, self.n, self.ctx);
        self.ctx.status.lap(P_BUSES, at);
        unsafe { self.done(t) };
    }

    /// Bus b, all that feeds it done: summed, processed, then done
    unsafe fn bus(&self, b: usize) {
        let (rt, n, node) = (self.rt, self.n, self.count + b);
        // Safety: each bus is processed once, by the real-time thread,
        // once ready; what feeds it is done, only read
        let bus = unsafe { self.buses.track(b) };
        let at = self.ctx.status.clock();
        let read = advance_in(self.ctx.looping, self.pos, rt.lead[node] + bus.latency());
        let mut bufs = std::mem::take(&mut bus.bufs);
        bufs[0][..n].fill(0.0);
        bufs[1][..n].fill(0.0);
        let mut fed = false;
        {
            let (l, r) = bufs.split_at_mut(1);
            for &input in &rt.inputs[b] {
                fed |= add_input(rt, &|m| unsafe { self.st(m) }, input, n, &mut l[0][..n],
                                 &mut r[0][..n]);
            }
        }
        bus.bufs = bufs;
        unsafe { self.fill(node, &mut bus.chain) };
        let (segs, k) = segments_in(self.ctx.looping, read, n);
        bus.next_in = Some(advance_in(self.ctx.looping, read, n));
        bus.out_ch = bus.process_sum(node, &segs[..k], fed, self.ctx);
        self.ctx.status.lap(P_BUSES, at);
        unsafe { self.done(node) };
    }
}

/// Prime a track to give out from `from` on, `silent` frames of it before
/// the project's start (see TrackState::prime), stopping at `deadline` if
/// any (resumed at the next call): whether it is
fn prime_track(tr: &mut TrackState, t: usize, from: u64, silent: usize,
               deadline: Option<Instant>, ctx: &TrackCtx) -> bool {
    let latency = tr.latency();
    let read = advance_in(ctx.looping, from, latency.saturating_sub(silent));
    if latency == 0 || tr.next_in == Some(read) {
        return true;
    }
    let done = match tr.priming {
        Some((p, done)) if p == read => done,
        _ => 0,
    };
    let done = tr.prime(t, from, silent, latency, done, deadline, ctx);
    if done < latency {
        tr.priming = Some((read, done));
        return false;
    }
    tr.priming = None;
    tr.next_in = Some(read);
    true
}

/// The pre-roll's next step from `at` (frames before pos): at the next
/// join, or a block on, or pos (see Mixer::prime_tracks; the export takes
/// the same steps, so that the effects get the same blocks)
pub(crate) fn preroll_step(rt: &Routing, pos: u64, looping: Option<(u64, u64)>, at: i64) -> i64 {
    let nodes = rt.lead.len();
    let mut next = (at + BLOCK as i64).min(0);
    for m in 0..nodes {
        let j = rt.joined(m, pos, looping);
        if j > at && j < next {
            next = j;
        }
    }
    next
}

/// Share of a block's time that priming the tracks' chains may take,
/// before a start (see Mixer::prime_tracks)
const PRIME_SHARE: f64 = 0.4;

/// How far ahead of what the mix track gives output o is to be (frames):
/// as a bus after the mix track asks, its device's lag, and how late its
/// feed's reader plays what it is given (see feed.rs)
fn out_ahead(rt: &Routing, lags: &[usize], feeds: &[Option<std::sync::Arc<crate::feed::Feed>>],
             o: usize) -> usize {
    rt.out_early.get(o).copied().unwrap_or(0)
        + lags.get(o).copied().unwrap_or(0)
        + feeds.get(o).and_then(|f| f.as_ref()).map_or(0, |f| f.delay())
}

/// An output cycle: when it started (monotonic clock, ns), and the frames
/// from then until the first frame given is heard
#[derive(Clone, Copy, Debug)]
pub struct Cycle {
    pub start_ns: u64,
    pub latency: u32,
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Fade {
    None,
    In,
    Out,
}

pub struct Mixer {
    cache: Arc<Cache>,
    commands: Consumer<Command>,
    status: Arc<Status>,
    /// Published for the decoders
    playhead: Arc<AtomicU64>,
    tracks: Vec<TrackState>,
    /// The buses (see Routing): tracks without a file, what feeds them
    /// summed (nodes tracks.len() + their index)
    buses: Vec<TrackState>,
    routing: Box<Routing>,
    /// The mix track's effects (see MASTER)
    master: TrackState,
    pos: u64,
    want_play: bool,
    /// Whether the last block produced sound (from the transport)
    audible: bool,
    looping: Option<(u64, u64)>,
    seek: Option<(u64, u64)>,
    /// Replaced chains and envelopes, freed by the control side
    garbage: Producer<Garbage>,
    bufs: Buffers,
    mix_l: Vec<f32>,
    mix_r: Vec<f32>,
    limiter: Limiter,
    /// The mix as played forward, to play it backward
    out: OutCache,
    reverse: bool,
    /// Go forward again once the backward playback faded out
    leave_reverse: bool,
    /// Fade the forward playback out (without moving) before going backward
    forward_fade_out: bool,
    /// Flush the output cache once backward playback has faded out
    flush_pending: bool,
    /// Frames to store in the output cache once flushed
    primed: Option<Box<Primed>>,
    /// The loop is rendered: it plays from the output cache, forward as
    /// well as backward, and nothing played is written there.  Until its
    /// frames are there (after a mix change: until rendered again), it
    /// waits in silence.
    rendered: bool,
    /// The loop's wrap fades (LoopKind::Faded)
    faded: bool,
    /// The last seek's sequence number (a faded wrap is a seek too)
    seek_seq: u64,
    /// Commands applied so far
    applied: u64,
    /// Playback speed (see stretch.rs); bypassed at speed 1
    stretch: Option<Box<Stretcher>>,
    rate: u32,
    /// What went out when (see heard.rs); kept only with an output
    history: History,
    /// Output frames so far, and the first one of the current block
    clock: u64,
    block_clock: u64,
    /// The output frame heard at the start of this cycle (with an
    /// output, else None)
    heard_clock: Option<u64>,
    /// Feeding the stretcher: its output is noted, not the blocks
    stretching: bool,
    /// A seek landed in the current block
    landed: bool,
    /// The last seek landed this cycle (0: none): said done (seek_done)
    /// once the cycle's position heard is published, never before, or
    /// the control side would read the position heard before the seek
    landed_seq: u64,
    /// The seek pending is a faded loop's wrap, not a seek asked for: it
    /// supersedes nothing (the end of the pass is still to be heard)
    wrap_pending: bool,
    /// A faded loop's wrap just landed: note() records the faded block
    /// played, then the start
    wrapped: bool,
    /// Where to go back once a stop faded out (StopAt)
    stop_at: Option<u64>,
    /// Frames clipped at full scale at the output (see dsp::clip_output)
    clipped: u64,
    /// The mix track's latency (its plugins' lookahead), compensated by
    /// mixing that many frames ahead of the position played (see
    /// `ahead_of`); the fades' gains, delayed by as much (a ring by frame
    /// rendered, see `fade_delayed`); frames after a fade or a change of
    /// latency not to write to the output cache yet (what the chain held)
    latency: usize,
    /// The tracks' largest latency: how far beyond what is mixed they read
    /// (see render), which must be decoded too
    track_ahead: usize,
    gains: Vec<f32>,
    frames_rendered: u64,
    settle: usize,
    /// The last frames mixed, to start a stretcher from (see
    /// Feed::preceding): a ring, `recent_at` the next one written
    recent: [Vec<f32>; 2],
    recent_at: usize,
    /// The node soloed (see Command::Solo), and its output noted
    solo: Option<usize>,
    solo_ring: Ring,
    /// The point probed (see Command::Probe), its signal noted in
    /// solo_ring instead
    probe: Option<(usize, usize)>,
    /// How long the mix is held back after the mix track's chain, so that
    /// a bus it feeds plays ahead of it as that bus asks (a negative Delay
    /// in it: the device's own lag made up for; see follow_latency): part
    /// of `latency`, through `extra_ring`
    extra: usize,
    extra_ring: Ring,
    /// The devices' own lags (see Command::Lags; boxed as the command
    /// brings them: the old ones go back to be freed, never allocating
    /// here)
    lag_main: usize,
    /// Playing goes on past the end (see Command::PastEnd)
    past_end: bool,
    #[allow(clippy::box_collection)]
    lags: Box<Vec<usize>>,
    /// The outputs of their own (see Dest::Out), and the frames written
    /// to them this cycle (see feed_outputs).  (Boxed as the command
    /// brings them: the old ones go back to be freed, never allocating
    /// here)
    #[allow(clippy::box_collection)]
    feeds: Box<Vec<Option<std::sync::Arc<crate::feed::Feed>>>>,
    fed: usize,
    /// A pre-roll under way, spread over blocks (see prime_tracks): the
    /// position it is for, and how far it got (frames before it)
    starting: Option<(u64, i64)>,
    /// The start whose envelope sends were put back to nothing (see
    /// prime_tracks), until it is ready
    restarted: Option<u64>,
    /// The threads mixing the tracks with this one (see render)
    pool: Pool,
    /// The live tracks' input (see engine::TrackSpec::live): its feed,
    /// whether any track is live, what it got for the block (read once a
    /// block, whatever the live tracks), and whether the block now mixed
    /// plays it (only as it is played: not ahead, backward, through the
    /// stretcher; live_only: stopped, the live tracks alone)
    live: Option<std::sync::Arc<crate::feed::Feed>>,
    has_live: bool,
    live_l: Vec<f32>,
    live_r: Vec<f32>,
    live_now: bool,
    live_only: bool,
    /// The output cycle's time (ns, PipeWire's) and the clock then (see
    /// read_live)
    cycle_ns: Option<u64>,
    cycle_clock: u64,
}

/// How far beyond a position the mixer reads, given the longest track
/// latency and the mix track's (see Mixer::ready): the decoders read that
/// much further ahead
/// (`cap`: the longest latency compensated, effects::delay_max)
pub fn reads_ahead(track: usize, master: usize, cap: usize) -> u64 {
    // (a track's: its own latency and the buses' after it, each at most
    // `cap`)
    let total = track + master.min(cap);
    if total == 0 { 0 } else { (total + 2 * BLOCK) as u64 }
}

/// Frames remembered for a stretcher's start: more than its padding
const RECENT: usize = 8192;

/// The fades' gains remembered at 48 kHz: twice the longest latency
/// compensated (effects::DELAY_MAX), as the mix track's latency and the
/// extra delay may add up to that, at any rate; a block more for the
/// gains a block writes before it reads (see Mixer::gains)
const GAINS: usize = 1 << 17;

impl Mixer {
    /// chains: one per track (empty chains if None)
    pub fn new(cache: Arc<Cache>, commands: Consumer<Command>, garbage: Producer<Garbage>,
               status: Arc<Status>, playhead: Arc<AtomicU64>, sample_rate: u32,
               chains: Option<Vec<Chain>>) -> Self {
        let cap = effects::delay_max(sample_rate);
        let chains = chains.unwrap_or_else(|| {
            cache.layout.channels.iter()
                .map(|&c| Chain::new(&[], c, sample_rate))
                .collect()
        });
        Mixer {
            cache,
            commands,
            status,
            playhead,
            routing: Box::new(Routing::direct(chains.len()).with_rings(cap)),
            tracks: chains.into_iter().map(|c| TrackState::new(Box::new(c))).collect(),
            buses: Vec::new(),
            master: TrackState::new(Box::new(Chain::new(&[], 2, sample_rate))),
            pos: 0,
            want_play: false,
            audible: false,
            looping: None,
            seek: None,
            garbage,
            bufs: effects::new_buffers(),
            mix_l: vec![0.0; BLOCK],
            mix_r: vec![0.0; BLOCK],
            limiter: Limiter::new(sample_rate, 1.0),
            out: OutCache::new(0, 0),
            reverse: false,
            leave_reverse: false,
            forward_fade_out: false,
            flush_pending: false,
            primed: None,
            rendered: false,
            faded: false,
            seek_seq: 0,
            applied: 0,
            stretch: None,
            rate: sample_rate,
            history: History::new(),
            clock: 0,
            block_clock: 0,
            heard_clock: None,
            stretching: false,
            landed: false,
            landed_seq: 0,
            wrap_pending: false,
            wrapped: false,
            stop_at: None,
            clipped: 0,
            latency: 0,
            gains: vec![1.0; GAINS / effects::DELAY_MAX * cap + BLOCK],
            frames_rendered: 0,
            settle: 0,
            track_ahead: 0,
            recent: [vec![0.0; RECENT], vec![0.0; RECENT]],
            recent_at: 0,
            solo: None,
            solo_ring: Ring::new(ring_len(cap)),
            probe: None,
            extra: 0,
            extra_ring: Ring::new(ring_len(cap)),
            lag_main: 0,
            past_end: false,
            lags: Box::new(Vec::new()),
            feeds: Box::new(Vec::new()),
            fed: 0,
            starting: None,
            restarted: None,
            pool: Pool::new(Some(0)),
            live: None,
            has_live: false,
            live_l: vec![0.0; BLOCK],
            live_r: vec![0.0; BLOCK],
            live_now: false,
            live_only: false,
            cycle_ns: None,
            cycle_clock: 0,
        }
    }

    /// The live tracks (flags, by track) and their input's feed: before
    /// the mixer runs
    pub fn set_live(&mut self, feed: std::sync::Arc<crate::feed::Feed>, live: Vec<bool>) {
        for (tr, &l) in self.tracks.iter_mut().zip(&live) {
            tr.live = l;
        }
        self.has_live = live.iter().any(|&l| l);
        self.live = Some(feed);
    }

    /// What the input got for the block now mixed (n frames), read once
    /// for all the live tracks: by the cycle's time, the block's part of
    /// it (see feed.rs)
    fn read_live(&mut self, n: usize) {
        let Some(feed) = self.live.as_ref() else {
            self.live_l[..n].fill(0.0);
            self.live_r[..n].fill(0.0);
            return;
        };
        // (block_clock is the plain block loop's: never behind its cycle
        // there; the stretcher's blocks do not read the input)
        let ns = self.cycle_ns.map(|c| {
            c + self.block_clock.saturating_sub(self.cycle_clock) * 1_000_000_000
                / self.rate as u64
        });
        feed.read_at(&mut self.live_l[..n], &mut self.live_r[..n], ns);
    }

    /// Stopped with live tracks: they are mixed alone, as they come in,
    /// through their effects to where they go (the other tracks silent);
    /// the position stays
    fn block_live(&mut self, n: usize) {
        self.follow_latency();
        self.read_live(n);
        self.live_now = true;
        self.live_only = true;
        self.render(self.ahead_of(self.pos), n);
        self.live_now = false;
        self.live_only = false;
        self.feed_outputs(n, Fade::None, true);
    }

    /// Mix with these threads besides the real-time one (see
    /// parallel.rs; none by default): before the mixer runs
    pub fn set_pool(&mut self, pool: Pool) {
        self.pool = pool;
    }

    /// The buses' chains (2 channels) and the routing (Routing::new):
    /// before the mixer runs
    pub fn set_graph(&mut self, buses: Vec<Chain>, routing: Routing) {
        assert!(routing.track_out.len() == self.tracks.len() && routing.bus_out.len() == buses.len());
        self.buses = buses.into_iter().map(|c| TrackState::new(Box::new(c))).collect();
        *self.routing = routing.with_rings(effects::delay_max(self.rate));
        self.install_moved();
        if let Some(ring) = self.routing.solo_ring.take() {
            self.solo_ring = ring;
        }
    }

    /// The mix track's effects: before the mixer runs, and before set_graph
    pub fn set_master(&mut self, chain: Chain) {
        *self.master.chain = chain;
    }

    /// Each chain's parameters moved, as the routing now has them (what
    /// they had goes to it, to free with it)
    fn install_moved(&mut self) {
        let nodes = self.tracks.iter_mut().chain(&mut self.buses).chain([&mut self.master]);
        for (st, moved) in nodes.zip(&mut self.routing.moved) {
            st.chain.set_moved(moved);
        }
    }

    /// A node's new chain in place of the one it has
    fn install_chain(&mut self, t: usize, mut chain: Box<Chain>) {
        // (the probe stays where it was in the new chain)
        chain.probe = self.probe.filter(|p| p.0 == t).map(|p| p.1);
        if let Some(tr) = self.track_mut(t) {
            chain.resume(&tr.chain);
            let old = std::mem::replace(&mut tr.chain, chain);
            // (a new chain holds nothing: primed before its input)
            tr.next_in = None;
            tr.priming = None;
            self.discard(Garbage::Chain(old));
        } else {
            self.discard(Garbage::Chain(chain));
        }
    }

    /// The tracks and buses, for processing the buses and priming
    fn graph(&mut self) -> Graph<'_> {
        Graph { tracks: &mut self.tracks, buses: &mut self.buses, routing: &mut self.routing,
                ctx: TrackCtx { cache: &self.cache, status: &self.status, looping: self.looping,
                               live: None, live_only: false },
                solo: self.solo, solo_ring: &mut self.solo_ring,
                probe: self.probe.map(|p| p.0) }
    }

    /// Give the output cache (for playing backward) about `bytes`
    /// (allocates: before the mixer runs)
    pub fn set_out_cache(&mut self, bytes: usize) {
        self.out = OutCache::new(bytes, self.cache.layout.frames);
    }

    /// Whether playing a rendered loop (from the output cache)
    fn playing_cached(&self) -> bool {
        // (live tracks: never from the cache, they are not in it)
        self.rendered && self.looping.is_some() && !self.has_live
    }

    /// The mix changes: the cached output is stale, and playing backward
    /// goes forward again from where it is (a rendered loop waits for its
    /// new rendering instead, in the same direction)
    fn mix_changed(&mut self) {
        if self.reverse || self.playing_cached() {
            // The fade-out still reads the cache: flush after it
            self.leave_reverse = !self.playing_cached();
            self.flush_pending = true;
            // (rendered from the mix as it was)
            if let Some(p) = self.primed.take() {
                self.discard(Garbage::Primed(p));
            }
        } else {
            self.out.flush();
        }
    }

    /// A track, a bus (the number of tracks + its index), or the mix
    /// track (MASTER)
    fn track_mut(&mut self, t: usize) -> Option<&mut TrackState> {
        let tracks = self.tracks.len();
        if t == MASTER {
            Some(&mut self.master)
        } else if t < tracks {
            self.tracks.get_mut(t)
        } else {
            self.buses.get_mut(t - tracks)
        }
    }

    fn apply(&mut self, cmd: Command) {
        // (a pre-roll under way primed what these replace: it starts over)
        if matches!(cmd, Command::Stop | Command::Loop(..) | Command::Unloop
                         | Command::Chain(..) | Command::Routing(..)) {
            self.starting = None;
            self.restarted = None;
        }
        match cmd {
            Command::Play => {
                self.want_play = true;
                self.stop_at = None;
                self.status.ended.store(false, Ordering::Relaxed);
                self.status.exhausted.store(false, Ordering::Relaxed);
            }
            Command::Stop => {
                self.want_play = false;
                self.stop_at = None;
            }
            Command::StopAt(frame) => {
                self.want_play = false;
                self.stop_at = Some(frame);
                // Shown stopped there at once, even while fading out
                if let Some(c) = self.heard_clock {
                    self.history.push(c, frame as f64, 0.0);
                }
            }
            Command::Reverse(true) => {
                if !self.reverse {
                    self.reverse = true;
                    self.forward_fade_out = self.audible;
                }
                // (unless the mix changed: the cache is about to be
                // flushed, and nothing rendered is to replace it)
                self.leave_reverse = self.flush_pending && self.primed.is_none()
                    && !self.playing_cached();
                self.want_play = true;
                self.stop_at = None;
                self.status.ended.store(false, Ordering::Relaxed);
                self.status.exhausted.store(false, Ordering::Relaxed);
            }
            Command::Reverse(false) => {
                if self.reverse {
                    self.leave_reverse = true;
                }
            }
            Command::Seek(frame, seq) => {
                self.seek = Some((frame, seq));
                self.wrap_pending = false;
                self.seek_seq = seq;
                self.stop_at = None;
            }
            Command::Loop(s, e, kind) if e > s => {
                self.looping = Some((s, e));
                self.rendered = kind == LoopKind::Rendered;
                self.faded = kind == LoopKind::Faded;
            }
            Command::Loop(..) | Command::Unloop => self.looping = None,
            Command::Chain(t, chain) => {
                self.mix_changed();
                self.install_chain(t, chain);
            }
            Command::Param(t, fx, i, v) => {
                self.mix_changed();
                if let Some(tr) = self.track_mut(t) {
                    tr.chain.set_param(fx, i, v);
                }
            }
            Command::Envelope(t, fx, i, env) => {
                self.mix_changed();
                let old = match self.track_mut(t) {
                    Some(tr) => tr.chain.set_envelope(fx, i, env),
                    None => env,
                };
                if let Some(old) = old {
                    self.discard(Garbage::Envelope(old));
                }
            }
            Command::Enable(t, fx, on) => {
                self.mix_changed();
                if let Some(tr) = self.track_mut(t) {
                    tr.chain.set_enabled(fx, on);
                }
            }
            Command::Mute(t, m) => {
                self.mix_changed();
                if let Some(tr) = self.track_mut(t).filter(|_| t != MASTER) {
                    tr.mute = m;
                }
            }
            Command::Routing(mut routing) => {
                self.mix_changed();
                let fits = routing.track_out.len() == self.tracks.len()
                    && routing.bus_out.len() == self.buses.len();
                // (the chains made with it)
                for new in routing.chains.get_mut().into_iter().flatten() {
                    if let Some((t, chain)) = new.take() {
                        self.install_chain(t, chain);
                    }
                }
                if fits {
                    // The delay lines of what stays (the same send, a
                    // node's output) carried over with what they hold:
                    // new ones would be read empty for their delay
                    let old = &mut self.routing;
                    for k in 0..routing.sends.len().min(routing.send_ring.len()) {
                        let s = routing.sends[k];
                        if let Some(j) = old.sends.iter().position(|o| *o == s) {
                            if let Some(ring) = old.send_ring.get_mut(j) {
                                routing.send_ring[k].take_over(ring, old.send_delay[j] + BLOCK);
                            }
                        }
                    }
                    for (node, (new, ring)) in routing.out_ring.iter_mut()
                        .zip(old.out_ring.iter_mut()).enumerate() {
                        if let (Some(a), Some(b)) = (new.as_mut(), ring.as_mut()) {
                            a.take_over(b, old.out_delay[node] + BLOCK);
                        }
                    }
                    // (an envelope send keeps its own wherever it is now)
                    for k in 0..routing.followers.len().min(routing.lines.len()) {
                        let (node, fx, id, side) = {
                            let f = &routing.followers[k];
                            (f.node, f.fx, f.id, f.side)
                        };
                        let was = old.followers.iter().position(|o| {
                            o.side == side
                                && if id != 0 { o.id == id } else { (o.node, o.fx) == (node, fx) }
                        });
                        if let Some((j, line)) = was.and_then(|j| Some((j, old.lines.get_mut(j)?))) {
                            let delay = old.moves.iter().filter(|m| m.from == j).map(|m| m.delay)
                                .max().unwrap_or(0);
                            routing.lines[k].take_over(line, delay + BLOCK);
                        }
                    }
                    for (new, ring) in routing.out_late.iter_mut().zip(old.out_late.iter_mut()) {
                        std::mem::swap(new, ring);
                    }
                    if let Some(ring) = routing.solo_ring.as_mut() {
                        if self.solo_ring.l.len() < ring.l.len() {
                            std::mem::swap(ring, &mut self.solo_ring);
                            self.solo_ring.clear();
                        }
                    }
                }
                // (the nodes whose lead changes are primed again when
                // rendered: their next input is not where the last ended)
                let mut old = routing;
                if fits {
                    std::mem::swap(&mut self.routing, &mut old);
                    self.install_moved();
                }
                self.discard(Garbage::Routing(old));
            }
            Command::Feeds(feeds) => {
                let old = std::mem::replace(&mut self.feeds, feeds);
                self.discard(Garbage::Feeds(old));
            }
            Command::Solo(node) => {
                self.mix_changed();
                if node != self.solo {
                    self.solo = node;
                    self.solo_ring.clear();
                }
            }
            Command::PastEnd(on) => self.past_end = on,
            Command::Lags(main, lags) => {
                self.lag_main = main;
                let old = std::mem::replace(&mut self.lags, lags);
                self.discard(Garbage::Lags(old));
            }
            Command::Probe(probe) => {
                self.mix_changed();
                if probe != self.probe {
                    if let Some(tr) = self.probe.and_then(|(m, _)| self.track_mut(m)) {
                        tr.chain.probe = None;
                    }
                    if let Some((m, k)) = probe {
                        if let Some(tr) = self.track_mut(m) {
                            tr.chain.probe = Some(k);
                        }
                    }
                    self.probe = probe;
                    self.solo_ring.clear();
                }
            }
            Command::Stretcher(st) => {
                if let Some(old) = self.stretch.replace(st) {
                    self.discard(Garbage::Stretcher(old));
                }
            }
            Command::Speed(speed) => {
                if let Some(st) = self.stretch.as_mut() {
                    st.set_speed(speed);
                }
            }
            Command::Limiter(c) => self.limiter.configure(c),
            Command::Prime(p) => {
                if self.flush_pending {
                    if let Some(old) = self.primed.replace(p) {
                        self.discard(Garbage::Primed(old));
                    }
                } else {
                    self.store(p);
                }
            }
        }
    }

    fn store(&mut self, p: Box<Primed>) {
        self.out.write(p.start, &p.l, &p.r);
        self.discard(Garbage::Primed(p));
    }

    /// Flush the output cache now that backward playback no longer reads
    /// it, then store what was rendered meanwhile
    fn flush_now(&mut self) {
        self.out.flush();
        self.flush_pending = false;
        if let Some(p) = self.primed.take() {
            self.store(p);
        }
    }

    /// Hand something back to the control side to free (never freed here;
    /// leaked if the queue is full, which should not happen)
    fn discard(&mut self, g: Garbage) {
        if let Err(g) = self.garbage.try_push(g) {
            std::mem::forget(g);
        }
    }

    /// Split frames [pos, pos + n) at the loop end: up to 2 segments
    fn segments(&self, pos: u64, n: usize) -> ([(u64, usize); 2], usize) {
        segments_in(self.looping, pos, n)
    }

    fn advance(&self, pos: u64, n: usize) -> u64 {
        advance_in(self.looping, pos, n)
    }

    /// Frames [pos, pos + n) following the loop, in pieces that do not
    /// wrap (as many as it takes, for any n)
    fn spans(&self, pos: u64, n: usize, mut f: impl FnMut(u64, usize)) {
        let (mut p, mut left) = (pos, n);
        while left > 0 {
            let len = match self.looping {
                Some((_, e)) if p < e => ((e - p) as usize).min(left),
                _ => left,
            };
            f(p, len);
            left -= len;
            p = self.advance(p, len);
        }
    }

    /// Frames [pos - n, pos) going backward, following the loop: up to 2
    /// segments (end, length), each read backward from its end.  `pos`
    /// is the loop start only when not looping backward (see
    /// block_backward).
    fn back_segments(&self, pos: u64, n: usize) -> ([(u64, usize); 2], usize) {
        if let Some((s, e)) = self.looping {
            if pos > s && pos <= e && pos - s < n as u64 {
                let first = (pos - s) as usize;
                return ([(pos, first), (e, (n - first).min((e - s) as usize))], 2);
            }
        }
        ([(pos, n), (0, 0)], 1)
    }

    /// Whether the output cache has frames [pos - n, pos), following the loop
    fn back_available(&self, pos: u64, n: usize) -> bool {
        let (segs, k) = self.back_segments(pos, n);
        segs[..k].iter().all(|&(end, len)| self.out.available_before(end, len) >= len)
    }

    /// The position n frames before pos, following the loop (its end
    /// rather than its start)
    fn retreat(&self, pos: u64, n: usize) -> u64 {
        match self.looping {
            Some((s, e)) if pos > s && pos <= e && pos - s <= n as u64 => {
                e - (n as u64 - (pos - s))
            }
            // (at the start, backward: no further than it)
            _ => pos.saturating_sub(n as u64),
        }
    }

    /// Whether the output cache has frames [pos, pos + n), following the loop
    fn fwd_available(&self, pos: u64, n: usize) -> bool {
        let (segs, k) = self.segments(pos, n);
        segs[..k].iter().all(|&(p, len)| self.out.available_after(p, len) >= len)
    }

    /// Read frames [pos, pos + n) (following the loop) from the output
    /// cache into mix_l/mix_r
    fn read_forward(&mut self, pos: u64, n: usize) {
        let (segs, k) = self.segments(pos, n);
        let mut at = 0;
        for &(p, len) in &segs[..k] {
            self.out.read_forward(p, &mut self.mix_l[at..at + len], &mut self.mix_r[at..at + len]);
            at += len;
        }
    }

    /// The next n frames forward faded out, without moving: from the
    /// output cache for a rendered loop, else mixed if decoded, else
    /// silence
    fn fade_out_here(&mut self, n: usize) {
        self.follow_latency();
        let ahead = self.ahead_of(self.pos);
        if self.playing_cached() && self.fwd_available(self.pos, n) {
            self.read_forward(self.pos, n);
            self.fade(n, Fade::Out);
        } else if self.ready(ahead, n) {
            self.render(ahead, n);
            self.fade_delayed(n, Fade::Out);
        } else {
            self.mix_l[..n].fill(0.0);
            self.mix_r[..n].fill(0.0);
        }
    }

    /// Where to mix for position `pos` to be heard: the mix track's
    /// latency ahead (following the loop)
    fn ahead_of(&self, pos: u64) -> u64 {
        if self.latency == 0 { pos } else { self.advance(pos, self.latency) }
    }

    /// The mix track's latency as its plugins report it now: a change is
    /// a discontinuity (nothing cached until it has gone through)
    fn follow_latency(&mut self) {
        // Each node's lead, start and join (see Routing::time)
        let (tracks, buses) = (&self.tracks, &self.buses);
        let count = tracks.len();
        let latency = |node: usize| {
            if node < count { tracks[node].latency() } else { buses[node - count].latency() }
        };
        let master = &self.master;
        let before = |node: usize, fx: usize| {
            let st = if node == MASTER { master }
                     else if node < count { &tracks[node] } else { &buses[node - count] };
            st.chain.compensated_before(fx)
        };
        self.routing.time(&latency, &before);
        let rt = &*self.routing;
        self.track_ahead = (0..count).map(|t| rt.lead[t] + rt.latency[t]).max().unwrap_or(0);
        // (a track's chain is primed from its start, which may be before
        // the position played: read that far behind)
        let behind = (0..count).map(|t| -rt.start[t]).max().unwrap_or(0).max(0) as u64;
        // (a bus the mix track feeds asking to be ahead of it by more than
        // the limiter's delay: the mix held back by the difference, as a
        // latency of the mix track's)
        // (and the devices' own lags: an output lagging more than the main
        // one is to be that much ahead of it, its feed's delay counted in
        // its lag; see feed_outputs)
        let base = self.master.chain.compensated();
        let ahead = (0..rt.out_early.len()).map(|o| out_ahead(rt, &self.lags, &self.feeds, o))
            .max().unwrap_or(0);
        let extra = ahead.saturating_sub(self.lag_main + base + crate::dsp::LIMITER_LATENCY)
            .min(self.master.chain.cap);
        if extra != self.extra {
            self.extra = extra;
            self.extra_ring.clear();
        }
        let latency = base + extra;
        if latency != self.latency {
            self.latency = latency;
            self.settle = latency + BLOCK;
        }
        // (a plugin's latency may follow a parameter: the decoders read
        // further ahead from the next block on)
        self.status.reads_ahead.store(reads_ahead(self.track_ahead, latency, self.master.chain.cap),
                                     Ordering::Relaxed);
        self.status.reads_behind.store(behind, Ordering::Relaxed);
    }

    /// Apply a fade to what was just rendered (mix_l/mix_r), delayed as
    /// the mix track delays the sound: its gains go into a ring, and the
    /// frames out take the gains of the frames rendered `latency` before
    /// (with no latency, the fade as it is).  After a fade, what comes out
    /// for `latency` frames still carries it: not to be cached.
    fn fade_delayed(&mut self, n: usize, fade: Fade) {
        let start = self.frames_rendered;
        for i in 0..n {
            let x = (i as f32 + 0.5) / n as f32;
            let g = match fade {
                Fade::None => 1.0,
                Fade::In => x,
                Fade::Out => 1.0 - x,
            };
            let len = self.gains.len() as u64;
            self.gains[((start + i as u64) % len) as usize] = g;
        }
        self.frames_rendered += n as u64;
        if fade != Fade::None {
            self.settle = self.settle.max(self.latency + n);
        }
        if self.latency == 0 && fade == Fade::None {
            return;
        }
        for i in 0..n {
            let len = self.gains.len() as u64;
            let at = (start + i as u64 + len - self.latency as u64) % len;
            let g = self.gains[at as usize];
            self.mix_l[i] *= g;
            self.mix_r[i] *= g;
        }
    }

    /// Whether frames [pos, pos + n) (following the loop) are all cached,
    /// and the frames the tracks read beyond them (see render), and
    /// before them when starting there (see prime_tracks)
    fn ready(&self, pos: u64, n: usize) -> bool {
        // (a track's priming reads its latency before its input's start;
        // not before the project's start, unless in a loop: there it
        // wraps to the loop's end, as joined() has it)
        let in_loop = matches!(self.looping, Some((s, e)) if pos >= s && pos < e);
        let behind = (0..self.tracks.len())
            .map(|t| -self.routing.reads_from(t, pos, self.looping))
            .max().unwrap_or(0).max(0);
        let behind = if in_loop { behind } else { behind.min(pos as i64) };
        let from = offset_in(self.looping, pos, -behind);
        let mut all = true;
        self.spans(from, behind as usize + n + self.track_ahead, |p, len| {
            all = all && self.cache.ready(p, p + len as u64);
        });
        all
    }

    /// Before starting to mix at `pos` (a start, a seek, a faded loop's
    /// wrap): every track and bus is made to give out what its consumers
    /// need first (see Routing::time).  The tracks' chains are primed to
    /// give out their frames from their start; then the pre-roll: from
    /// the earliest join to `pos`, each node joining at its own, processed
    /// as when playing (the delay lines and the buses' chains filling),
    /// what the mix track would get dropped.  For a share of the block's
    /// time at most, the rest in the next blocks (long latencies on many
    /// tracks would otherwise take longer than a block: a dropout).
    /// Whether all is ready (else the block stays silent).
    fn prime_tracks(&mut self, pos: u64, n: usize) -> bool {
        let deadline = Instant::now()
            + Duration::from_secs_f64(n as f64 * PRIME_SHARE / self.rate as f64);
        let looping = self.looping;
        let nodes = self.tracks.len() + self.buses.len();
        let first = (0..nodes).map(|m| self.routing.joined(m, pos, looping)).min().unwrap_or(0);
        let mut at = match self.starting {
            Some((p, at)) if p == pos => at,
            _ => {
                // (the envelope sends begin at nothing: once for a start)
                if self.restarted != Some(pos) {
                    self.restarted = Some(pos);
                    for st in self.tracks.iter_mut().chain(&mut self.buses) {
                        st.chain.restart();
                    }
                    // (what the master mix still holds is heard)
                    self.master.chain.restart_after_tail();
                }
                // The tracks primed first, to give out their start (one
                // moved joins later, as a bus: see Routing::time)
                let ctx = TrackCtx { cache: &self.cache, status: &self.status, looping,
                                     live: None, live_only: false };
                for (t, tr) in self.tracks.iter_mut().enumerate() {
                    if self.routing.waits[t] {
                        continue;
                    }
                    // (its output's start: before the project's start,
                    // silence for that much)
                    let off = self.routing.joined(t, pos, looping) + self.routing.lead[t] as i64;
                    let in_loop = matches!(looping, Some((s, e)) if pos >= s && pos < e);
                    let silent = if in_loop { 0 } else { (-(pos as i64 + off)).max(0) as usize };
                    let from = offset_in(looping, pos, off);
                    if !prime_track(tr, t, from, silent, Some(deadline), &ctx) {
                        return false;
                    }
                }
                // (a soloed node's output noted from its start on)
                self.solo_ring.clear();
                for ring in self.routing.out_ring.iter_mut().flatten() {
                    ring.clear();
                }
                for ring in self.routing.send_ring.iter_mut() {
                    ring.clear();
                }
                for line in self.routing.lines.iter_mut() {
                    line.written = 0;
                }
                first
            }
        };
        while at < 0 {
            if Instant::now() >= deadline {
                self.starting = Some((pos, at));
                return false;
            }
            let next = preroll_step(&self.routing, pos, looping, at);
            self.preroll_piece(pos, at, (next - at) as usize);
            at = next;
        }
        self.starting = None;
        self.restarted = None;
        true
    }

    /// The pre-roll's frames [at, at + n) before `pos` (see prime_tracks):
    /// the nodes that joined, each at its lead, processed as when playing;
    /// nothing mixed
    fn preroll_piece(&mut self, pos: u64, at: i64, n: usize) {
        let looping = self.looping;
        {
            let ctx = TrackCtx { cache: &self.cache, status: &self.status, looping,
                                     live: None, live_only: false };
            let tracks = TracksPtr(self.tracks.as_mut_ptr());
            let rt = &*self.routing;
            self.pool.run(self.tracks.len(), &|t| {
                if !rt.waits[t] && rt.joined(t, pos, looping) <= at {
                    // Safety: as in render
                    let tr = unsafe { tracks.track(t) };
                    // (by its input: its output may be before the start)
                    let read = at + (rt.lead[t] + tr.latency()) as i64;
                    tr.render_from(t, offset_in(looping, pos, read), n, &ctx);
                }
            });
        }
        let mut graph = self.graph();
        for t in 0..graph.tracks.len() {
            if !graph.routing.waits[t] && graph.routing.joined(t, pos, looping) <= at {
                graph.gave(t, n, true);
            }
        }
        let tracks = graph.tracks.len();
        for i in 0..graph.routing.order.len() {
            let m = graph.routing.order[i];
            if graph.routing.joined(m, pos, looping) <= at {
                // (its input's position: its output's may be before the
                // project's start, what comes out then being dropped)
                let into = at + (graph.routing.lead[m] + graph.st(m).latency()) as i64;
                let read = offset_in(looping, pos, into);
                match m.checked_sub(tracks) {
                    Some(b) => graph.render_bus(b, read, n, false, true),
                    None => graph.render_moved(m, pos, Some(read), n),
                }
            }
        }
    }

    /// Mix frames [pos, pos + n) of every track into mix_l/mix_r, through
    /// the mix track's effects.  The tracks are processed on the pool's
    /// threads and this one (see parallel.rs), each into its own buffers,
    /// each its lead ahead (see Routing::time); then the buses, each after
    /// those feeding it; the sums are in a fixed order: the same as one
    /// thread's.
    fn render(&mut self, pos: u64, n: usize) {
        let began = self.status.clock();
        let mut lap = began;
        self.mix_l[..n].fill(0.0);
        self.mix_r[..n].fill(0.0);
        let (segs, k) = self.segments(pos, n);
        // The buses done as soon as what feeds them is (see Flow), unless
        // something is soloed or probed (one ring for it) or a bus must
        // first be made ready (see render_bus)
        let count = self.tracks.len();
        let flowing = self.solo.is_none() && self.probe.is_none()
            && (self.routing.branches() || self.routing.order.iter().all(|&m| {
                let bus = &self.buses[m - count];
                let read = advance_in(self.looping, pos, self.routing.lead[m] + bus.latency());
                bus.latency() == 0 || bus.next_in == Some(read)
            }));
        {
            let live = self.live_now.then_some((&self.live_l[..n], &self.live_r[..n]));
            let ctx = TrackCtx { cache: &self.cache, status: &self.status,
                                 looping: self.looping, live, live_only: self.live_only };
            let tracks = TracksPtr(self.tracks.as_mut_ptr());
            let rt = &mut *self.routing;
            let out_rings = RingsPtr(rt.out_ring.as_mut_ptr(), rt.out_ring.len());
            let send_rings = RingsPtr(rt.send_ring.as_mut_ptr(), rt.send_ring.len());
            let lines = RingsPtr(rt.lines.as_mut_ptr(), rt.lines.len());
            let rt: &Routing = rt;
            for &m in &rt.order {
                rt.pending[m].store(rt.waiting[m] as u32, Ordering::Relaxed);
            }
            for slot in &rt.ready {
                slot.store(0, Ordering::Relaxed);
            }
            rt.ready_end.store(0, Ordering::Release);
            let flow = Flow { rt, out_rings, send_rings, lines, tracks: TracksPtr(self.tracks.as_mut_ptr()),
                              buses: TracksPtr(self.buses.as_mut_ptr()), count, ctx: &ctx, pos, n };
            let status = &*self.status;
            let profiling = began.is_some();
            // (the buses fed by nothing: ready at once)
            if flowing {
                for &m in &rt.order {
                    if rt.waiting[m] == 0 {
                        flow.ready(m);
                    }
                }
            }
            let mut next = 0;
            self.pool.run_with(count, &|t| {
                // (a track moved: after what moves it)
                if rt.waits[t] {
                    return;
                }
                // Safety: the pool runs each t once, on one thread, and
                // returns once all are done; nothing else uses the tracks
                // meanwhile
                let tr = unsafe { tracks.track(t) };
                let at = profiling.then(std::time::Instant::now);
                tr.render(t, advance_in(ctx.looping, pos, rt.lead[t]), n, &ctx);
                if let Some(at) = at {
                    let ns = at.elapsed().as_nanos() as u64;
                    status.profile[P_TRACK_WORK].fetch_add(ns, Ordering::Relaxed);
                    if ON_RT.with(|r| r.get()) {
                        status.profile[P_TRACK_WORK_RT].fetch_add(ns, Ordering::Relaxed);
                    }
                }
                if flowing {
                    // Safety: track t is done; see Flow
                    unsafe { flow.done(t) };
                }
            }, &mut || flowing && unsafe { flow.drain(&mut next) });
            // (the buses ready last, and what they feed)
            if flowing {
                while next < rt.order.len() {
                    if !unsafe { flow.drain(&mut next) } {
                        std::hint::spin_loop();
                    }
                }
            }
        }
        lap = self.status.lap(P_TRACKS, lap);
        self.status.helped.store(self.pool.helped(), Ordering::Relaxed);
        self.status.rt_refused.store(self.pool.refused(), Ordering::Relaxed);
        let looping = self.looping;
        // (a bus after the mix track is never soloed: it is not in it)
        let after = |s: usize| s >= self.tracks.len()
            && self.routing.after.contains(&(s - self.tracks.len()));
        let solo = self.solo.filter(|&s| (s == SOLO_NOTHING
                                           || s < self.tracks.len() + self.buses.len() && !after(s))
                                    && self.probe.is_none());
        {
            let live = self.live_now.then_some((&self.live_l[..n], &self.live_r[..n]));
            let mut graph = Graph {
                tracks: &mut self.tracks, buses: &mut self.buses, routing: &mut self.routing,
                ctx: TrackCtx { cache: &self.cache, status: &self.status, looping,
                                live, live_only: self.live_only },
                solo: self.solo, solo_ring: &mut self.solo_ring,
                probe: self.probe.map(|p| p.0) };
            if !flowing {
                for t in 0..graph.tracks.len() {
                    if !graph.routing.waits[t] {
                        graph.gave(t, n, true);
                    }
                }
                lap = graph.ctx.status.lap(P_GAVE, lap);
                // The buses, each after those feeding it
                let tracks = graph.tracks.len();
                for i in 0..graph.routing.order.len() {
                    let m = graph.routing.order[i];
                    let lead = graph.routing.lead[m];
                    match m.checked_sub(tracks) {
                        Some(b) => {
                            let into = lead + graph.buses[b].latency();
                            graph.render_bus(b, advance_in(looping, pos, into), n, false, false);
                        }
                        None => graph.render_moved(m, advance_in(looping, pos, lead), None, n),
                    }
                }
                lap = graph.ctx.status.lap(P_BUSES, lap);
            }
            // The sum: the tracks, then the buses, going to the mix track;
            // or soloing, the soloed one alone, its lead late
            let (l, r) = (&mut self.mix_l[..n], &mut self.mix_r[..n]);
            match solo {
                None => {
                    for i in 0..graph.routing.top.len() {
                        graph.add_input(Input::Out(graph.routing.top[i]), n, l, r);
                    }
                }
                Some(SOLO_NOTHING) => {}
                Some(s) => { graph.solo_ring.add_delayed(graph.routing.lead[s], n, l, r); }
            }
        }
        lap = self.status.lap(P_SUM, lap);
        // The mix track's effects, on the sum
        self.bufs[0][..n].copy_from_slice(&self.mix_l[..n]);
        self.bufs[1][..n].copy_from_slice(&self.mix_r[..n]);
        let m = &mut self.master;
        {
            let (rt, tracks, buses) = (&*self.routing, &self.tracks, &self.buses);
            let muted = |k: usize| {
                let node = rt.followers[rt.moves[k].from].node;
                node.checked_sub(count).map_or_else(|| tracks[node].mute, |b| buses[b].mute)
            };
            fill_moves(rt, &rt.movers[count + buses.len()], &mut m.chain, n, |f| rt.lines.get(f),
                       muted);
        }
        let before = m.chain.nonfinite;
        let ch = m.chain.process(&mut self.bufs, &segs[..k]);
        self.status.note_nonfinite(MASTER, &m.chain, before);
        self.status.note_stopped(MASTER, &mut m.chain);
        self.mix_l[..n].copy_from_slice(&self.bufs[0][..n]);
        self.mix_r[..n].copy_from_slice(&self.bufs[ch.min(2) - 1][..n]);
        self.status.lap(P_MASTER, lap);
        // Held back if a bus it feeds is to be ahead (see `extra`; its
        // sends have their copy already)
        if self.extra > 0 {
            self.extra_ring.push(&self.mix_l[..n], &self.mix_r[..n]);
            self.mix_l[..n].fill(0.0);
            self.mix_r[..n].fill(0.0);
            let (l, r) = (&mut self.mix_l[..n], &mut self.mix_r[..n]);
            self.extra_ring.add_delayed(self.extra, n, l, r);
        }
        // The buses after the mix track (see Routing::after): what it
        // sends, as it gives it out
        let rt = &mut *self.routing;
        for k in 0..rt.sends.len() {
            let t = rt.sends[k];
            let Some(ring) = rt.send_ring.get_mut(k).filter(|_| t.node == MASTER) else {
                continue;
            };
            match self.master.chain.send(t.fx) {
                Some((bufs, ch)) => ring.push(&bufs[0][..n], &bufs[ch.min(2) - 1][..n]),
                // (bypassed: it sends nothing)
                None => {
                    let zero = [0f32; BLOCK];
                    ring.push(&zero[..n], &zero[..n]);
                }
            }
        }
        let mut graph = self.graph();
        for i in 0..graph.routing.after.len() {
            let b = graph.routing.after[i];
            graph.process_bus(b, pos, n, true);
        }
        // The outputs of their own (not gated by a solo)
        for o in 0..graph.routing.outs.len() {
            let mut bufs = std::mem::take(&mut graph.routing.out_bufs[o]);
            bufs[0][..n].fill(0.0);
            bufs[1][..n].fill(0.0);
            if let Some(node) = graph.routing.outs[o] {
                let (l, r) = bufs.split_at_mut(1);
                graph.add_input(Input::Out(node), n, &mut l[0][..n], &mut r[0][..n]);
            }
            graph.routing.out_bufs[o] = bufs;
        }
        // A probe: what is at its point replaces the mix, as late as the
        // mix would be: the mix track's latency after it (see
        // Command::Probe; the solo's delay line notes it, see Graph::gave)
        if let Some((node, k)) = self.probe {
            let nodes = self.tracks.len() + self.buses.len();
            let late = self.latency;
            let delay = if node == MASTER {
                let m = &self.master.chain;
                let before = m.compensated_before(k);
                match m.probed() {
                    Some((b, ch)) => {
                        self.solo_ring.push(&b[0][..n], &b[ch.min(2) - 1][..n]);
                        Some(late.saturating_sub(before))
                    }
                    // (its end: the mix as it is)
                    None => None,
                }
            } else if node < nodes {
                let rt = &*self.routing;
                let chain = if node < self.tracks.len() { &self.tracks[node].chain }
                            else { &self.buses[node - self.tracks.len()].chain };
                // (a send's rule: the node's lead and latency, less the
                // effects' before the point; its end: its output)
                let before = match chain.probed() {
                    Some(_) => chain.compensated_before(k),
                    None => rt.latency[node],
                };
                Some(rt.lead[node] + rt.latency[node] - before.min(rt.latency[node]) + late)
            } else {
                None
            };
            if let Some(d) = delay {
                self.mix_l[..n].fill(0.0);
                self.mix_r[..n].fill(0.0);
                let (l, r) = (&mut self.mix_l[..n], &mut self.mix_r[..n]);
                self.solo_ring.add_delayed(d, n, l, r);
            }
        }
        for &(p, len) in &segs[..k] {
            let r0 = (p / PAGE as u64) as usize;
            let r1 = ((p + len as u64 - 1) / PAGE as u64) as usize;
            for r in r0..=r1 {
                self.cache.touch(r);
            }
        }
        self.status.lap(P_RENDER, began);
    }

    fn fade(&mut self, n: usize, fade: Fade) {
        if fade == Fade::None {
            return;
        }
        for i in 0..n {
            let x = (i as f32 + 0.5) / n as f32;
            let g = if fade == Fade::In { x } else { 1.0 - x };
            self.mix_l[i] *= g;
            self.mix_r[i] *= g;
        }
    }

    /// One block of at most BLOCK frames
    fn block(&mut self, out_l: &mut [f32], out_r: &mut [f32]) {
        // (a mix that does not keep up never sleeps by itself, and would
        // be killed for it)
        crate::rest::if_due();
        let n = out_l.len();
        let before = self.pos;
        let backward = self.reverse && !self.forward_fade_out;
        if self.forward_fade_out {
            // Turning backward: fade out what follows, without moving, so
            // that backward playback starts with the last frame heard
            self.fade_out_here(n);
            self.audible = false;
            self.forward_fade_out = false;
        } else if self.reverse && self.has_live && !self.want_play && !self.audible {
            self.block_live(n);
        } else if self.reverse {
            self.block_backward(n);
        } else if self.playing_cached() {
            self.block_rendered(n);
        } else {
            self.block_forward(n);
        }
        out_l.copy_from_slice(&self.mix_l[..n]);
        out_r.copy_from_slice(&self.mix_r[..n]);
        raise(&self.status.mix_peaks[0], dsp::peak(out_l));
        raise(&self.status.mix_peaks[1], dsp::peak(out_r));
        self.limiter.process(out_l, out_r);
        for (ring, out) in self.recent.iter_mut().zip([&*out_l, &*out_r]) {
            let k = (RECENT - self.recent_at).min(n);
            ring[self.recent_at..self.recent_at + k].copy_from_slice(&out[..k]);
            ring[..n - k].copy_from_slice(&out[k..n]);
        }
        self.recent_at = (self.recent_at + n) % RECENT;
        // A stop faded out: back to where it was heard
        if let (Some(p), false, false, None) = (self.stop_at, self.want_play, self.audible,
                                                self.seek) {
            self.pos = p;
            self.playhead.store(p, Ordering::Relaxed);
            self.stop_at = None;
        }
        if self.heard_clock.is_some() && !self.stretching {
            self.note(before, n, backward);
        }
        self.landed = false;
        self.wrapped = false;
    }

    /// Note in the history what the block just mixed sounds like, once
    /// through the limiter: frames from `before` on, forward or backward,
    /// or still
    fn note(&mut self, before: u64, n: usize, backward: bool) {
        // (backward, a loop's start is its end: see block_backward)
        let before = match self.looping {
            Some((s, e)) if backward && before == s => e,
            _ => before,
        };
        let clock = self.block_clock + self.limiter.latency() as u64;
        if std::mem::take(&mut self.wrapped) {
            // A faded loop's last block, played, then its start (still
            // until the next block's frames are heard)
            self.history.push(clock, before as f64, 1.0);
            self.history.push(clock + n as u64, self.pos as f64, 0.0);
            return;
        }
        let moved = if backward { self.retreat(before, n) } else { self.advance(before, n) };
        if self.landed || !self.want_play || self.pos != moved || before == self.pos {
            // A seek landed (its target, still until heard), stopping, or
            // nothing played
            let p = self.stop_at.unwrap_or(self.pos);
            self.history.push(clock, p as f64, 0.0);
        } else if backward {
            let (segs, k) = self.back_segments(before, n);
            let mut at = 0;
            for &(end, len) in &segs[..k] {
                self.history.push(clock + at as u64, end as f64, -1.0);
                at += len;
            }
        } else {
            let (segs, k) = self.segments(before, n);
            let mut at = 0;
            for &(p, len) in &segs[..k] {
                self.history.push(clock + at as u64, p as f64, 1.0);
                at += len;
            }
        }
    }

    /// Play backward from the output cache: frames pos - 1, pos - 2...
    fn block_backward(&mut self, n: usize) {
        // Looping: the loop start is its end, going backward
        if let Some((s, e)) = self.looping {
            if self.pos == s {
                self.pos = e;
            }
        }
        if self.flush_pending && !self.audible {
            self.flush_now();
        }
        let need = n + BLOCK;
        let mut fade = Fade::None;
        let mut play = false;
        let mut exhausted = false;
        if self.audible {
            // (a mix change fades out too: the cache is flushed then)
            let leaving = self.seek.is_some() || self.leave_reverse || !self.want_play
                || self.flush_pending;
            if !leaving && self.back_available(self.pos, need) {
                play = true;
            } else {
                // Fade out (a seek then lands, or the direction changes,
                // or playback stops)
                if self.back_available(self.pos, n) {
                    play = true;
                    fade = Fade::Out;
                }
                self.audible = false;
                exhausted = !leaving;
            }
        } else {
            if let Some((target, seq)) = self.seek.take() {
                self.pos = target;
                self.seek_landed(target, seq);
            }
            if self.want_play && !self.leave_reverse {
                if self.back_available(self.pos, need) {
                    play = true;
                    fade = Fade::In;
                    self.audible = true;
                } else {
                    exhausted = true;
                }
            }
        }
        if play {
            let (segs, k) = self.back_segments(self.pos, n);
            let mut at = 0;
            for &(end, len) in &segs[..k] {
                self.out.read_backward(end, &mut self.mix_l[at..at + len],
                                       &mut self.mix_r[at..at + len]);
                at += len;
            }
            self.fade(n, fade);
            self.pos = self.retreat(self.pos, n);
        } else {
            self.mix_l[..n].fill(0.0);
            self.mix_r[..n].fill(0.0);
        }
        if !self.audible {
            if self.flush_pending {
                self.flush_now();
            }
            // (a rendered loop waits for its frames instead)
            let exhausted = exhausted && !self.playing_cached();
            if exhausted {
                // Stop where the cached output ends: playing again goes forward
                self.want_play = false;
                self.status.exhausted.store(true, Ordering::Relaxed);
            }
            if exhausted || self.leave_reverse || !self.want_play {
                // A pending seek is left to the forward transport
                self.reverse = false;
                self.leave_reverse = false;
            }
        }
    }

    /// Play a rendered loop forward, from the output cache
    fn block_rendered(&mut self, n: usize) {
        if self.flush_pending && !self.audible {
            self.flush_now();
        }
        let need = n + BLOCK;
        let mut fade = Fade::None;
        let mut play = false;
        let mut fade_out_done = false;
        if self.audible {
            let leaving = self.seek.is_some() || !self.want_play || self.flush_pending;
            if !leaving && self.fwd_available(self.pos, need) {
                play = true;
            } else {
                // (a seek lands, playback stops, the mix changed, or the
                // frames are missing: the loop just replaced playback)
                if self.fwd_available(self.pos, n) {
                    play = true;
                    fade = Fade::Out;
                } else {
                    self.fade_out_here(n);
                    fade_out_done = true;
                }
                self.audible = false;
            }
        } else {
            if let Some((target, seq)) = self.seek.take() {
                self.pos = target;
                self.seek_landed(target, seq);
            }
            if self.want_play && self.fwd_available(self.pos, need) {
                play = true;
                fade = Fade::In;
                self.audible = true;
            }
        }
        if play {
            self.read_forward(self.pos, n);
            self.fade(n, fade);
            self.pos = self.advance(self.pos, n);
        } else if !fade_out_done {
            self.mix_l[..n].fill(0.0);
            self.mix_r[..n].fill(0.0);
        }
        if self.flush_pending && !self.audible {
            self.flush_now();
        }
    }

    fn block_forward(&mut self, n: usize) {
        // (the cache is not read going forward: flushed at once)
        if self.flush_pending {
            self.flush_now();
        }
        // (what is mixed: the mix track's latency ahead of what is played)
        let lap = self.status.clock();
        self.follow_latency();
        self.status.lap(P_LATENCY, lap);
        // A faded loop: the block reaching its end is its last, faded out,
        // then a seek to its start (when that is ready: else it wraps)
        if let (true, Some((s, e)), None, true, true) =
            (self.faded, self.looping, self.seek, self.audible, self.want_play) {
            if self.pos < e && self.pos + (n + BLOCK) as u64 > e
                && self.ready(self.ahead_of(s), n + BLOCK) {
                self.seek = Some((s, self.seek_seq));
                self.wrap_pending = true;
            }
        }
        let mut fade = Fade::None;
        let mut play = false;
        if let Some((target, seq)) = self.seek {
            if !self.audible {
                self.pos = target;
                self.seek = None;
                self.seek_landed(target, seq);
            } else if self.ready(self.ahead_of(target), n + BLOCK) {
                // Fade the old position out, switch right after
                play = true;
                fade = Fade::Out;
                self.audible = false;
            }
            // Otherwise the old position keeps playing meanwhile
        }
        if !play {
            if self.audible {
                if !self.want_play {
                    play = true;
                    fade = Fade::Out;
                    self.audible = false;
                } else if self.ready(self.ahead_of(self.pos), n + BLOCK) {
                    play = true;
                } else {
                    // Starving: fade out now if this block is there,
                    // resume exactly where we stop.  A pause, unless a
                    // seek is under way: then it is the position being
                    // left that ran dry (the decoders gone to the
                    // target), nothing the listener waits for.
                    if self.ready(self.ahead_of(self.pos), n) {
                        play = true;
                        fade = Fade::Out;
                    }
                    self.audible = false;
                    if self.seek.is_none() {
                        self.status.pauses.fetch_add(1, Ordering::Relaxed);
                    }
                }
            } else if self.want_play && self.seek.is_none()
                && self.ready(self.ahead_of(self.pos), n + BLOCK) {
                if self.prime_tracks(self.ahead_of(self.pos), n) {
                    play = true;
                    fade = Fade::In;
                    self.audible = true;
                } else {
                    self.status.primings.fetch_add(1, Ordering::Relaxed);
                }
            }
        }
        if play {
            // (live tracks are never stretched: what the input gets plays
            // at once, not at another speed; see TrackSpec::live)
            if self.has_live && !self.stretching {
                self.read_live(n);
                self.live_now = true;
            }
            self.render(self.ahead_of(self.pos), n);
            self.live_now = false;
            self.feed_outputs(n, fade, true);
            // (what comes out is the frames played: cached unless what the
            // mix track held is still coming out, see fade_delayed)
            if fade == Fade::None && self.settle == 0 && !self.has_live {
                // (both sides of a loop's wrap: what was heard there; not
                // with live tracks: what they got is not the project's)
                let (segs, k) = self.segments(self.pos, n);
                let mut at = 0;
                for &(p, len) in &segs[..k] {
                    self.out.write(p, &self.mix_l[at..at + len], &self.mix_r[at..at + len]);
                    at += len;
                }
            }
            let settling = self.settle;
            self.fade_delayed(n, fade);
            if self.settle == settling {
                self.settle = self.settle.saturating_sub(n);
            }
            self.pos = self.advance(self.pos, n);
            if let (Some((target, seq)), false) = (self.seek, self.audible) {
                self.pos = target;
                self.seek = None;
                self.seek_landed(target, seq);
            }
        } else if self.has_live && !self.want_play && !self.audible {
            self.block_live(n);
        } else {
            self.mix_l[..n].fill(0.0);
            self.mix_r[..n].fill(0.0);
            self.feed_outputs(n, Fade::None, false);
        }
        // Frames past the end are silence: reaching it simply stops (but
        // while recording: see Command::PastEnd; and a project with no file,
        // whose sound is made by an effect, has no end)
        if self.want_play && self.looping.is_none() && !self.past_end
            && self.pos >= self.cache.layout.frames
            && !(self.cache.layout.frames == 0 && self.sounds())
        {
            self.want_play = false;
            self.audible = false;
            self.status.ended.store(true, Ordering::Relaxed);
        }
    }

    /// Whether an effect of a bus or of the master mix makes a sound of its
    /// own (an oscillator)
    fn sounds(&self) -> bool {
        self.master.chain.sounds() || self.buses.iter().any(|b| b.chain.sounds())
    }

    /// Write the last block of the outputs of their own to their feeds,
    /// faded as the mix (`played`; else silence), as late as the mix:
    /// rendered ahead by the mix track's latency, and not through the
    /// limiter, they are delayed by both.  Only blocks played as they are
    /// mixed: through the stretcher, backward or from the output cache,
    /// they get silence (see process_cycle)
    fn feed_outputs(&mut self, n: usize, fade: Fade, played: bool) {
        if self.feeds.is_empty() || self.stretching {
            return;
        }
        let zero = [0f32; BLOCK];
        let late = self.latency + crate::dsp::LIMITER_LATENCY;
        let rt = &mut *self.routing;
        for (o, feed) in self.feeds.iter().enumerate() {
            let Some(feed) = feed else { continue };
            let ahead = out_ahead(rt, &self.lags, &self.feeds, o);
            let (Some(bufs), Some(ring)) = (rt.out_bufs.get_mut(o), rt.out_late.get_mut(o)) else {
                feed.write(&zero[..n], &zero[..n]);
                continue;
            };
            // (the fade goes with the frames it fades, as the mix's)
            if !played {
                bufs[0][..n].fill(0.0);
                bufs[1][..n].fill(0.0);
            } else if fade != Fade::None {
                for i in 0..n {
                    let x = (i as f32 + 0.5) / n as f32;
                    let g = if fade == Fade::In { x } else { 1.0 - x };
                    bufs[0][i] *= g;
                    bufs[1][i] *= g;
                }
            }
            ring.push(&bufs[0][..n], &bufs[1][..n]);
            let (l, r) = bufs.split_at_mut(1);
            l[0][..n].fill(0.0);
            r[0][..n].fill(0.0);
            // (a bus after the mix track: already that late, or nearly; a
            // device lagging less than the main one waits for it)
            let late = (late + self.lag_main).saturating_sub(ahead);
            ring.add_delayed(late, n, &mut l[0][..n], &mut r[0][..n]);
            feed.write(&l[0][..n], &r[0][..n]);
        }
        self.fed += n;
    }

    /// Apply the commands queued.  Also called by the control side when
    /// no real-time thread runs and the queue is full (Slot::drain): the
    /// status is left as it was, the control side going by what it asked.
    pub fn apply_pending(&mut self) {
        while let Some(cmd) = self.commands.pop() {
            self.apply(cmd);
            self.applied += 1;
        }
    }

    /// A seek reached its target: the decoders learn it (the playhead
    /// first, see Decoders::refresh)
    fn seek_landed(&mut self, target: u64, seq: u64) {
        if std::mem::take(&mut self.wrap_pending) {
            // A faded loop's wrap: what was mixed before it is still to be
            // heard (see note)
            self.wrapped = true;
            self.playhead.store(target, Ordering::Relaxed);
            self.landed_seq = self.landed_seq.max(seq);
            return;
        }
        // What was to be heard from now on is superseded: the target,
        // still until its frames are heard
        if let Some(c) = self.heard_clock {
            self.history.push(c, target as f64, 0.0);
        }
        self.landed = true;
        self.playhead.store(target, Ordering::Relaxed);
        self.landed_seq = self.landed_seq.max(seq);
    }

    /// Fill the output buffers, nothing heard (tests and offline drivers)
    pub fn process(&mut self, out_l: &mut [f32], out_r: &mut [f32]) {
        self.process_cycle(out_l, out_r, None);
    }

    /// Fill the output buffers (the real-time callback): for an output
    /// cycle, the position published is the one heard (see heard.rs)
    pub fn process_cycle(&mut self, out_l: &mut [f32], out_r: &mut [f32], cycle: Option<Cycle>) {
        let began = std::time::Instant::now();
        self.cache.tick.fetch_add(1, Ordering::SeqCst);
        let start = self.clock;
        self.clock += out_l.len() as u64;
        self.heard_clock = cycle.map(|c| start.saturating_sub(c.latency as u64));
        self.cycle_ns = cycle.map(|c| c.start_ns);
        self.cycle_clock = start;
        let profiling = self.status.clock();
        if profiling.is_some() {
            ON_RT.with(|r| r.set(true));
        }
        self.apply_pending();
        self.status.lap(P_COMMANDS, profiling);
        self.fed = 0;
        // (what the outputs of their own are given is for this cycle)
        if let Some(c) = cycle {
            for feed in self.feeds.iter().flatten() {
                feed.mark(c.start_ns);
            }
        }
        // Through the stretcher when not at speed 1 (see stretch.rs); the
        // rest of the output, if any, directly
        let mut i = 0;
        let mut heard = None;
        if let Some(mut st) = self.stretch.take() {
            if st.speed() != 1.0 {
                let idle = !self.want_play && !self.audible;
                if self.heard_clock.is_some() && st.running() {
                    self.note_stretched(&st, start);
                }
                self.stretching = true;
                let stretched = st.process(out_l, out_r, idle, self);
                self.stretching = false;
                if stretched {
                    i = out_l.len();
                    heard = st.heard_position();
                }
            } else if st.running() {
                // Back to speed 1: the mixer plays on from the position
                // heard (after what the stretcher plays alone), the
                // stretcher's output fading out into it (after the blocks,
                // below); what the limiter held is not played
                self.stretching = true;
                // (feeding the stretcher would land a pending seek, which
                // would then be lost: no fade from it then)
                let seeking = self.seek.is_some();
                let (at, alone) = st.finish(self, out_l.len(), !seeking);
                self.stretching = false;
                i = alone;
                if let (Some(p), None) = (at, self.seek) {
                    self.pos = p;
                }
                self.limiter.clear();
                if !st.blending() {
                    // (nothing to fade from: fading in from there, even when
                    // nothing was heard a moment ago, the playhead having
                    // run ahead of the sound)
                    self.audible = false;
                }
                if self.heard_clock.is_some() {
                    let p = at.unwrap_or(self.pos);
                    self.history.push(start + alone as u64, p as f64, 0.0);
                }
            }
            self.stretch = Some(st);
        }
        while i < out_l.len() {
            let n = (out_l.len() - i).min(BLOCK);
            let (l, r) = (&mut out_l[i..i + n], &mut out_r[i..i + n]);
            self.block_clock = start + i as u64;
            self.block(l, r);
            i += n;
        }
        if let Some(st) = self.stretch.as_mut().filter(|st| st.blending()) {
            st.blend_out(out_l, out_r);
        }
        // (the outputs of their own get a cycle's worth each cycle: silence
        // for what was not mixed forward)
        let mut left = out_l.len().saturating_sub(self.fed);
        let zero = [0f32; BLOCK];
        while left > 0 {
            let k = left.min(BLOCK);
            for feed in self.feeds.iter().flatten() {
                feed.write(&zero[..k], &zero[..k]);
            }
            left -= k;
        }
        // As converting to integers will (the audio server): whatever the
        // limiter does, nothing beyond full scale
        self.clipped += dsp::clip_output(out_l, out_r);
        raise(&self.status.master_peaks[0], dsp::peak(out_l));
        raise(&self.status.master_peaks[1], dsp::peak(out_r));
        raise(&self.status.reduction, 1.0 - self.limiter.min_gain);
        self.limiter.min_gain = 1.0;
        self.status.clips.store(self.limiter.clips + self.clipped, Ordering::Relaxed);
        match (cycle, self.heard_clock) {
            (Some(c), Some(x)) => {
                // Known as far as mixed
                let end = self.clock + self.limiter.latency() as u64;
                let mut now = HeardNow::of(&self.history, c.start_ns, x, end, self.rate);
                if now.count == 0 {
                    now.runs[0] = (0, self.pos as f64, 0.0);
                    now.count = 1;
                }
                self.status.heard.publish(Some(now));
                self.status.position.store(now.at(None), Ordering::Relaxed);
            }
            _ => {
                self.status.heard.publish(None);
                self.status.position.store(heard.unwrap_or(self.pos), Ordering::Relaxed);
            }
        }
        self.status.playing.store(self.want_play, Ordering::Relaxed);
        self.status.reverse.store(self.reverse && !self.leave_reverse, Ordering::Relaxed);
        self.status.looping.store(self.looping.is_some(), Ordering::Relaxed);
        self.playhead.store(self.pos, Ordering::Relaxed);
        // (the seeks landed: their position is now the one published)
        if self.landed_seq != 0 {
            self.status.seek_done.store(std::mem::take(&mut self.landed_seq), Ordering::Release);
        }
        // (the decoders woken if that changes what they decode: see Bell)
        self.cache.bell.published(self.pos, self.status.seek_done.load(Ordering::Relaxed),
                                  self.status.reads_ahead.load(Ordering::Relaxed),
                                  self.status.reads_behind.load(Ordering::Relaxed),
                                  self.cache.tick.load(Ordering::Relaxed));
        self.status.applied.store(self.applied, Ordering::Release);
        let took = began.elapsed().as_nanos() as u64;
        self.status.cycle_ns.fetch_max(took, Ordering::Relaxed);
        if profiling.is_some() {
            self.status.profile[P_CALLBACK].fetch_add(took, Ordering::Relaxed);
            self.status.profile[P_FRAMES].fetch_add(out_l.len() as u64, Ordering::Relaxed);
            ON_RT.with(|r| r.set(false));
        }
    }

    /// Note in the history what the stretcher gives out from output
    /// frame `clock` on (its input went through the limiter)
    fn note_stretched(&mut self, st: &Stretcher, clock: u64) {
        match st.heard_run(self.limiter.latency() as u64) {
            Some((p, rate)) => self.history.push(clock, p as f64, rate),
            None => {
                // Silence: still, where the sound was last
                let p = self.history.position(clock).unwrap_or(self.pos as f64);
                self.history.push(clock, p, 0.0);
            }
        }
    }

    /// Output delay added by the master limiter, in frames
    pub fn latency(&self) -> usize {
        self.limiter.latency()
    }
}

/// The stretcher takes the mix a block at a time
impl Feed for Mixer {
    fn feed(&mut self, l: &mut [f32], r: &mut [f32]) -> Fed {
        let (from, before, seeking) = (self.pos, self.audible, self.seek.is_some());
        self.block(l, r);
        Fed { from, to: self.pos, audible: before || self.audible,
              seek: seeking && self.seek.is_none() }
    }

    fn preceding(&self, back: usize, l: &mut [f32], r: &mut [f32]) {
        for (ring, out) in self.recent.iter().zip([l, r]) {
            for (i, x) in out.iter_mut().enumerate() {
                *x = match back.checked_sub(i) {
                    Some(b) if b > 0 && b <= RECENT => ring[(self.recent_at + RECENT - b) % RECENT],
                    _ => 0.0,
                };
            }
        }
    }
}
