// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The engine as seen by MixLab: tracks, transport, output, export
//!
//! The real-time thread reaches the current mixer through a `Slot`.  When
//! the tracks change, a new cache, decoder pool and mixer are built and
//! swapped in; the old mixer is dropped only after the real-time thread has
//! started two more callbacks, so it can no longer be using it.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicPtr, AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

use crate::bail;
use crate::cache::{Cache, CachedSource, Decoders, Hold, Layout};
use crate::error::Result;
use crate::export::{self, ExportBus, ExportTrack};
use crate::effects::{self, Chain, EffectSpec, Garbage};
use crate::envelope::Envelope;
use crate::parallel::Pool;
use crate::mixer::{BLOCK, Command, Cycle, LoopKind, Mixer, Primed, Status, MASTER, SOLO_NOTHING};
use crate::routing::{Reading, Routing, SendRoute};
use crate::queue::{self, Consumer, Producer};
use crate::resample::ResampledSource;
use crate::source::{self, OffsetSource, Source};
use crate::stretch::Stretcher;

/// Where the real-time thread finds the current mixer
pub struct Slot {
    mixer: AtomicPtr<Mixer>,
    /// Callbacks started
    pub tick: AtomicU64,
    /// Whether a real-time thread (the output's) may be running
    pub active: AtomicBool,
    /// Mixers replaced, with the tick of their replacement: freed once
    /// the callback can no longer be using them
    retired: Mutex<Vec<(usize, u64)>>,
}

impl Slot {
    fn new() -> Self {
        Slot { mixer: AtomicPtr::new(std::ptr::null_mut()), tick: AtomicU64::new(0),
               active: AtomicBool::new(false), retired: Mutex::new(Vec::new()) }
    }

    /// The real-time callback: run the current mixer, or output silence.
    /// `cycle`: the output's timing (None: no output, nothing heard).
    pub fn process(&self, out_l: &mut [f32], out_r: &mut [f32], cycle: Option<Cycle>) {
        let _ftz = crate::dsp::NoDenormals::new();
        self.tick.fetch_add(1, Ordering::SeqCst);
        let m = self.mixer.load(Ordering::SeqCst);
        if m.is_null() {
            out_l.fill(0.0);
            out_r.fill(0.0);
        } else {
            // Safety: only this thread uses the mixer while it is in the
            // slot; it is freed two ticks after being replaced
            unsafe { (*m).process_cycle(out_l, out_r, cycle) };
        }
    }

    /// Put a mixer in; the previous one is freed once unused (see reap)
    fn swap(&self, mixer: Option<Box<Mixer>>) {
        let new = mixer.map_or(std::ptr::null_mut(), Box::into_raw);
        let old = self.mixer.swap(new, Ordering::SeqCst);
        if !old.is_null() {
            let t = self.tick.load(Ordering::SeqCst);
            self.retired.lock().unwrap_or_else(|e| e.into_inner()).push((old as usize, t));
        }
        self.reap();
    }

    /// Free the mixers replaced that the callback can no longer be using:
    /// two callbacks have started since, or none runs.  A callback that
    /// stopped being called keeps them (rather than block or free in use).
    fn reap(&self) {
        let Ok(mut retired) = self.retired.try_lock() else { return };
        if retired.is_empty() {
            return;
        }
        let active = self.active.load(Ordering::SeqCst);
        let now = self.tick.load(Ordering::SeqCst);
        retired.retain(|&(m, t)| {
            if active && now < t + 2 {
                return true;
            }
            drop(unsafe { Box::from_raw(m as *mut Mixer) });
            false
        });
    }

    /// No real-time thread runs: apply the current mixer's queued commands
    /// from here (else the queue would fill and commands be lost)
    fn drain(&self) {
        if self.active.load(Ordering::SeqCst) {
            return;
        }
        let m = self.mixer.load(Ordering::SeqCst);
        if !m.is_null() {
            // Safety: no callback runs, and Engine::process (the offline
            // callback) cannot run during a control-side change (&mut)
            unsafe { (*m).apply_pending() };
        }
    }
}

impl Drop for Slot {
    /// The last reference: no callback can run any more
    fn drop(&mut self) {
        let m = *self.mixer.get_mut();
        if !m.is_null() {
            drop(unsafe { Box::from_raw(m) });
        }
        let retired = self.retired.get_mut().unwrap_or_else(|e| e.into_inner());
        for &(m, _) in retired.iter() {
            drop(unsafe { Box::from_raw(m as *mut Mixer) });
        }
        retired.clear();
    }
}

/// A track to play: its file and settings
#[derive(Clone, Debug)]
pub struct TrackSpec {
    pub path: PathBuf,
    pub effects: Vec<EffectSpec>,
    pub mute: bool,
    /// Frames (project rate) the file is shifted by: positive, it starts
    /// that late (silence before); negative, its start is dropped
    pub offset: i64,
    /// Where it is heard at all (project frames, [start, end)): silence
    /// outside, its file not read there (MixLab's tracks with fades,
    /// silent outside them: decoding and caching only what is heard)
    pub window: Option<(u64, u64)>,
    /// The frame its length ends at, whatever its window (MixLab's
    /// pieces: the project ends with the last one); None: its file's end
    pub ends: Option<u64>,
    /// Where it goes
    pub output: Output,
    /// A live track (monitoring): what the input gets, as it gets it,
    /// instead of a file (`path` unused): heard while playing forward at
    /// speed 1 and while stopped, through its effects to where it goes;
    /// never in the output cache, backward, through the stretcher nor in
    /// an export (see Mixer::block_live)
    pub live: bool,
}

impl TrackSpec {
    pub fn new(path: impl Into<PathBuf>) -> Self {
        TrackSpec { path: path.into(), effects: Vec::new(), mute: false, offset: 0,
                    window: None, ends: None, output: Output::Master, live: false }
    }

    /// A live track (see `live`)
    pub fn live() -> Self {
        TrackSpec { live: true, ..TrackSpec::new("") }
    }
}

/// Where a track or bus goes (see docs/technical/ROUTING_DESIGN.md).  A device or
/// a stem has one source at most: to share one, a bus gathers them.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub enum Output {
    /// The master mix
    #[default]
    Master,
    /// A bus, by its index among the buses
    Bus(usize),
    /// A device of its own (a headphone mix): the PipeWire node to play
    /// it to (empty: the system default), in time with the master mix;
    /// not in the master mix
    Device(String),
    /// A stem: not in the master mix nor played; the export writes it to
    /// a file of its own, this name beside its file (see
    /// export::stem_path), as it comes out (no latency to keep in time
    /// with: a file is written frame by frame where it belongs)
    Stem(String),
    /// Nowhere: heard nowhere, not in the master mix (a bus the master
    /// mix sends to, its device yet to be chosen: see Routing::after)
    Nowhere,
}

impl Output {
    /// The bus it goes to, if any
    pub fn bus(&self) -> Option<usize> {
        match self {
            Output::Bus(b) => Some(*b),
            _ => None,
        }
    }
}

impl From<Option<usize>> for Output {
    /// A bus, or None for the master mix
    fn from(bus: Option<usize>) -> Self {
        bus.map_or(Output::Master, Output::Bus)
    }
}

/// A bus: a track without a file, what goes to it summed (stereo), then
/// its effects (see docs/technical/ROUTING_DESIGN.md).  To the effect, parameter
/// and mute calls, bus b is track number (number of tracks + b).
#[derive(Clone, Debug, Default)]
pub struct BusSpec {
    pub effects: Vec<EffectSpec>,
    pub mute: bool,
    /// Where it goes
    pub output: Output,
}

/// A bus as the engine has it
#[derive(Clone, Debug)]
pub struct BusInfo {
    pub spec: BusSpec,
    /// Effects that could not be loaded (see TrackInfo::missing)
    pub missing: Vec<(usize, String)>,
    /// The most its effects may delay the sound
    pub latency: usize,
    /// Its channels in (routing::bus_channels): 1 when all it sums is mono
    pub channels: usize,
}

/// The routing of tracks going to `tracks` (each with its effects, and
/// whether it is live) and
/// buses `buses`, their sends included, and the mix track's (`master`,
/// its effects; checked: see Routing::new and export::outs_of)
fn routing(tracks: &[(&Output, &[EffectSpec], bool)], buses: &[BusSpec], master: &[EffectSpec],
           rate: u32) -> Result<Routing> {
    let mut sends = crate::routing::sends_of(tracks.iter().map(|t| t.1)
                                         .chain(buses.iter().map(|b| &b.effects[..])));
    sends.extend(crate::routing::sends_of(std::iter::once(master))
                 .into_iter().map(|t| SendRoute { node: MASTER, ..t }));
    let nodes: Vec<_> = tracks.iter().map(|t| t.1).chain(buses.iter().map(|b| &b.effects[..]))
        .enumerate().chain([(MASTER, master)]).collect();
    let moves = crate::routing::moves_of(&nodes, rate);
    let outs = export::outs_of(tracks.iter().map(|t| t.0).chain(buses.iter().map(|b| &b.output)))?;
    let (bus_out, track_out) = {
        let mut dests = outs.dests;
        let bus_out = dests.split_off(tracks.len());
        (bus_out, dests)
    };
    let routing = Routing::new(track_out, bus_out, sends, moves).map_err(crate::error::Error)?;
    Ok(routing.with_live(tracks.iter().map(|t| t.2)))
}

fn sending(effects: &[EffectSpec]) -> bool {
    effects.iter().any(|e| e.kind == "send")
}

/// The devices the tracks and buses go to, in node order (see
/// export::outs_of: output o of its own is device o)
fn devices_of(tracks: &[TrackSpec], buses: &[BusSpec]) -> Vec<String> {
    tracks.iter().map(|t| &t.output).chain(buses.iter().map(|b| &b.output))
        .filter_map(|o| match o { Output::Device(name) => Some(name.clone()), _ => None })
        .collect()
}

/// A track as the engine has it
#[derive(Clone, Debug)]
pub struct TrackInfo {
    pub spec: TrackSpec,
    pub channels: usize,
    /// Length at the project rate
    pub frames: u64,
    /// The file's own rate
    pub file_rate: u32,
    /// Its length at that rate
    pub file_frames: u64,
    /// Effects that could not be loaded (index, why): they pass the
    /// audio through
    pub missing: Vec<(usize, String)>,
    /// The most its effects may delay the sound (see Chain::latency_bound)
    pub latency: usize,
}

/// The transport as last asked by the control side
#[derive(Clone, Copy, Debug, Default, PartialEq)]
struct Asked {
    playing: bool,
    reverse: bool,
    looping: bool,
    /// Stopped there (the position heard when stopping)
    stopped_at: Option<u64>,
}

/// The transport at one moment, consistent with every command sent so
/// far (see Engine::state)
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct State {
    /// Playhead (the target of a seek still under way)
    pub position: u64,
    pub playing: bool,
    pub reverse: bool,
    pub looping: bool,
    /// Playback stopped at the end of the project
    pub ended: bool,
    /// Playing backward stopped for want of cached output
    pub exhausted: bool,
}

/// Mix generations, all sessions together (see Session::generation)
static GENERATIONS: AtomicU64 = AtomicU64::new(0);

fn new_generation() -> u64 {
    GENERATIONS.fetch_add(1, Ordering::Relaxed) + 1
}

/// A feed's ring at 48 kHz (frames: 341 ms), and the fill its output
/// keeps when it does not read by the cycles' times, counted in frames as
/// the cycles are (tests: see feed.rs)
const FEED_FRAMES: usize = 16384;
const FEED_FILL: usize = 2048;

/// A feed's ring at `rate`: FEED_FRAMES at 48 kHz, as long in time above
fn feed_frames(rate: u32) -> usize {
    FEED_FRAMES * effects::rate_scale(rate)
}

/// Seconds rendered before a loop: effect tails (reverbs) and envelopes
/// (compressors) are then as when playing through
const PRIME_LEAD: f64 = 3.0;

/// Crossfade at a rendered loop's wrap: its last frames fade into the
/// frames before its start, so that the start follows on as in the song
const PRIME_CROSSFADE: f64 = 0.005;

struct Session {
    /// The longest latency compensated (effects::delay_max at the rate)
    cap: usize,
    tracks: Vec<TrackInfo>,
    buses: Vec<BusInfo>,
    /// The mix track's effects, as Engine::master (for its sends)
    master: Vec<EffectSpec>,
    /// The track or bus soloed (see Engine::set_solo)
    solo: Option<usize>,
    /// The point probed (see Engine::set_probe)
    probe: Option<(usize, usize)>,
    rate: u32,
    /// What the envelope sends (node, effect) do, as the mixer has them
    readings: std::collections::HashMap<(usize, usize), Arc<Reading>>,
    /// Whether the mixer's routing has sends or envelope sends
    branching: bool,
    /// The mix as sent: changes with every change to it
    generation: u64,
    /// How the loop plays (see Engine::set_loop)
    kind: LoopKind,
    /// The generation and region of the last loop rendered and sent
    primed: Option<(u64, (u64, u64))>,
    decoders: Arc<Decoders>,
    workers: Vec<JoinHandle<()>>,
    commands: Producer<Command>,
    garbage: Consumer<Garbage>,
    status: Arc<Status>,
    /// Seeks sent, and the target of the last one
    seq: u64,
    seek_target: u64,
    /// Commands sent
    sent: u64,
    /// Commands not sent yet, in order: the queue was full with the
    /// callback not draining it (a stream suspended); sent before any
    /// other, as room comes (see cmd, Engine::flush_commands)
    backlog: std::collections::VecDeque<Command>,
    /// The transport as asked by the commands sent
    asked: Asked,
    /// The transport was just asked for (ask): the next command, the one
    /// asking, does not catch up with the real-time side (see cmd)
    asking: bool,
    slot: Arc<Slot>,
}

/// How far beyond the position played the mixer reads, its effects'
/// latencies compensated (see Mixer::ready): the decoders read that much
/// further ahead
/// (`cap`: the longest latency compensated, effects::delay_max)
fn latency_ahead(tracks: &[TrackInfo], buses: &[BusInfo], master: usize, cap: usize) -> u64 {
    // (each bus's lead: the latencies of the buses after it; a bus has
    // fewer buses after it than there are buses)
    let lead = |mut out: Option<usize>| {
        let mut lead = 0;
        for _ in 0..=buses.len() {
            let Some(b) = out else { break };
            let Some(bus) = buses.get(b) else { break };
            lead += bus.latency.min(cap);
            out = bus.spec.output.bus();
        }
        lead
    };
    let track = tracks.iter().map(|t| lead(t.spec.output.bus()) + t.latency.min(cap))
        .max().unwrap_or(0);
    crate::mixer::reads_ahead(track, master, cap)
}

impl Session {
    /// The routing as the specs have it now, sent to the mixer with the
    /// chains made for it (node, chain)
    fn rewire(&mut self, chains: Vec<(usize, Chain)>) -> Result<()> {
        let mut routing = self.routing()?.with_rings(self.cap);
        self.follow(&routing);
        routing.chains = chains.into_iter().map(|(t, c)| Some((t, Box::new(c))))
            .collect::<Vec<_>>().into();
        self.cmd(Command::Routing(Box::new(routing)));
        Ok(())
    }

    /// Note the envelope sends of the routing the mixer is given
    fn follow(&mut self, routing: &Routing) {
        self.readings = routing.followers.iter().filter(|f| f.side.is_none())
            .map(|f| ((f.node, f.fx), f.reading.clone())).collect();
        self.branching = routing.branches();
    }

    /// The chains made anew, in place: with the routing where it says
    /// something of effects (sends, envelope sends), else on their own
    fn put_chains(&mut self, chains: Vec<(usize, Chain)>) -> Result<()> {
        if self.branching || self.routing()?.branches() || sending(&self.master) {
            return self.rewire(chains);
        }
        for (node, c) in chains {
            self.cmd(Command::Chain(node, Box::new(c)));
        }
        Ok(())
    }

    /// The routing as the specs have it now
    fn routing(&self) -> Result<Routing> {
        let tracks: Vec<_> = self.tracks.iter()
            .map(|t| (&t.spec.output, &t.spec.effects[..], t.spec.live)).collect();
        let buses: Vec<BusSpec> = self.buses.iter().map(|b| b.spec.clone()).collect();
        routing(&tracks, &buses, &self.master, self.rate)
    }

    /// The buses' channels in, as the tracks and buses are now (see
    /// routing::bus_channels)
    fn bus_channels(&self) -> Result<Vec<usize>> {
        let routing = self.routing()?;
        let ts: Vec<_> = self.tracks.iter().map(|t| (t.channels, &t.spec.effects[..])).collect();
        let bs: Vec<_> = self.buses.iter().map(|b| &b.spec.effects[..]).collect();
        Ok(crate::routing::bus_channels(&routing, &ts, &bs))
    }

    /// Note which effects are moved (routing::mark_moved): the tracks and
    /// buses whose chains are to be made anew for it
    fn mark_moved(&mut self) -> Vec<usize> {
        let mut nodes: Vec<_> = self.tracks.iter_mut().map(|t| &mut t.spec.effects)
            .chain(self.buses.iter_mut().map(|b| &mut b.spec.effects)).collect();
        let count = nodes.len();
        nodes.push(&mut self.master);
        // (the mix track's is made for 2 channels whatever it has)
        crate::routing::mark_moved(&mut nodes).into_iter().filter(|&n| n < count).collect()
    }

    /// A track's chain, from its effects as they are now
    fn track_chain(&mut self, track: usize, rate: u32) -> Chain {
        let t = &mut self.tracks[track];
        let mut c = Chain::new(&t.spec.effects, t.channels, rate);
        c.window = t.spec.window;
        t.missing = c.missing.clone();
        t.latency = c.latency_bound();
        c
    }

    /// The buses given these channels: a chain made for each one whose
    /// channels changed, or that is among the nodes `anew`, by node, for the
    /// mixer (but for node `but`, whose chain the caller makes)
    fn rechannel(&mut self, channels: &[usize], anew: &[usize], but: Option<usize>, rate: u32)
                 -> Vec<(usize, Chain)> {
        let tracks = self.tracks.len();
        let mut chains = Vec::new();
        for (b, (bus, &ch)) in self.buses.iter_mut().zip(channels).enumerate() {
            let changed = bus.channels != ch || anew.contains(&(tracks + b));
            bus.channels = ch;
            if changed && but != Some(tracks + b) {
                let c = Chain::new(&bus.spec.effects, ch, rate);
                bus.missing = c.missing.clone();
                bus.latency = c.latency_bound();
                chains.push((tracks + b, c));
            }
        }
        chains
    }

    /// The decoders read as much further ahead as the effects delay the
    /// sound
    fn follow_latency(&mut self, master: usize) {
        let latency = latency_ahead(&self.tracks, &self.buses, master, self.cap);
        let changed = {
            let mut s = self.decoders.lock();
            let before = s.view.latency;
            s.latency = latency;
            self.decoders.refresh(&mut s);
            s.view.latency != before
        };
        if changed {
            self.decoders.notify();
        }
    }

    /// Whether the real-time side has yet to apply some commands
    fn pending(&self) -> bool {
        self.status.applied.load(Ordering::Acquire) < self.sent || !self.backlog.is_empty()
    }

    /// Send what the backlog holds, as far as the queue has room
    fn flush(&mut self) {
        while let Some(c) = self.backlog.pop_front() {
            match self.commands.try_push(c) {
                Ok(()) => self.sent += 1,
                Err(back) => {
                    self.backlog.push_front(back);
                    return;
                }
            }
        }
    }

    /// Change the transport asked for: from what the real-time side does
    /// when it is up to date (it may have stopped or turned by itself)
    fn ask(&mut self, f: impl FnOnce(&mut Asked)) {
        self.catch_up();
        f(&mut self.asked);
        self.asking = true;
    }

    /// Nothing pending: the transport asked for is what the real-time
    /// side does now (it may have stopped or turned by itself since it
    /// was asked).  Before any command: while one is pending, state()
    /// says what was asked (see state_at), which would otherwise be stale
    /// (playing, after the end stopped it).
    fn catch_up(&mut self) {
        if !self.pending() {
            let st = &self.status;
            self.asked = Asked { playing: st.playing.load(Ordering::Relaxed),
                                 reverse: st.reverse.load(Ordering::Relaxed),
                                 looping: st.looping.load(Ordering::Relaxed),
                                 stopped_at: None };
        }
    }

    /// The mix changes: playing backward goes forward again (the cached
    /// output is stale), unless playing a rendered loop
    fn mix_changes(&mut self) {
        // (a rendered loop keeps its direction, see Engine::set_loop)
        if self.kind != LoopKind::Rendered {
            self.ask(|a| a.reverse = false);
        }
        self.generation = new_generation();
    }

    fn cmd(&mut self, mut c: Command) {
        if !std::mem::take(&mut self.asking) {
            self.catch_up();
        }
        // Free what the real-time thread handed back, and the mixers it
        // no longer uses
        while self.garbage.pop().is_some() {}
        self.slot.reap();
        // The queue holds 1024 commands; the callback drains it every few
        // ms.  Without a callback, they are applied from here when it is
        // full; with one that does not drain it, wait a bit, then keep the
        // command in the backlog (never dropped, the order kept: once
        // there is a backlog, every command goes after it).
        let start = Instant::now();
        loop {
            self.flush();
            if self.backlog.is_empty() {
                match self.commands.try_push(c) {
                    Ok(()) => {
                        self.sent += 1;
                        return;
                    }
                    Err(back) => c = back,
                }
            }
            if !self.slot.active.load(Ordering::SeqCst) {
                self.slot.drain();
                while self.garbage.pop().is_some() {}
                continue;
            }
            if !self.backlog.is_empty() || start.elapsed() > Duration::from_millis(500) {
                self.backlog.push_back(c);
                return;
            }
            std::thread::sleep(Duration::from_millis(1));
        }
    }
}

pub struct Engine {
    pub rate: u32,
    cache_bytes: usize,
    readahead: u64,
    /// Decoder threads (0: see decoder_threads)
    workers: usize,
    /// Output cache for playing backward
    out_cache_bytes: usize,
    /// Threads mixing besides the real-time one (None: automatic), and
    /// those threads, kept from one mixer to the next (started with the
    /// first)
    mix_threads: Option<usize>,
    pool: Option<Pool>,
    slot: Arc<Slot>,
    session: Option<Session>,
    output: Option<crate::output::Output>,
    /// Serializes offline processing with configuration changes
    offline: Mutex<()>,
    /// Playback speed (pitch kept)
    speed: f64,
    /// The mix track's effects (see MASTER), and those that could not be
    /// loaded
    master: Vec<EffectSpec>,
    /// The buses (see BusSpec)
    buses: Vec<BusSpec>,
    /// The outputs of their own: each one's node and feed (see feed.rs),
    /// and their streams while a PipeWire output plays
    feeds: Vec<(String, Arc<crate::feed::Feed>)>,
    /// Each feed's stream (None: it could not start), and the frames its
    /// reader had asked for at the last revive_outputs
    extras: Vec<(Option<crate::output::Output>, u64)>,
    /// What is heard, as the output publishes it (shared by the sessions:
    /// the input places what it records by it)
    heard: Arc<crate::heard::Heard>,
    /// Timing the real-time thread's work (see profile)
    profiling: bool,
    /// The input being recorded from (see record.rs): its writer, and its
    /// capture stream, or its real-time side when synthetic (tests)
    recorder: Option<crate::record::Recorder>,
    input_stream: Option<crate::output::Output>,
    synthetic: Option<crate::record::Input>,
    /// What the input gets, for the live tracks (see TrackSpec::live): a
    /// feed from the capture stream to the mixer, read by the cycles'
    /// times as the outputs' are (see feed.rs)
    live: Arc<crate::feed::Feed>,
    master_missing: Vec<(usize, String)>,
    /// The most the mix track's effects may delay the sound
    master_latency: usize,
    /// The devices' own lags, in frames: the main output's, each output of
    /// its own's (see set_lags)
    lags: (usize, Vec<usize>),
    /// The outputs' sound cards, by device (see set_cards), and what
    /// follows how late they play while there are outputs of their own
    cards: std::collections::HashMap<String, u32>,
    main_card: Option<u32>,
    follower: Option<crate::follow::Follower>,
    /// A take being recorded: playing goes on past the end (see record)
    past_end: bool,
    /// The tracks' files, open (see source::SharedFile)
    files: Files,
    /// The next set_tracks opens them again (see reload_files)
    reload: bool,
}

type Files = std::collections::HashMap<PathBuf, Arc<source::SharedFile>>;

/// Open a file at the project rate
pub fn open_at_rate(path: &Path, rate: u32) -> Result<Box<dyn Source>> {
    let s = source::open(path)?;
    if s.sample_rate() == rate {
        Ok(s)
    } else {
        Ok(Box::new(ResampledSource::new(s, rate)))
    }
}

/// Decoder threads for `tracks` tracks: twice the cores, never more than
/// the tracks.  Each track has one decoder, which a thread takes for a
/// page: a thread beyond the tracks has nothing to do.  From storage slow
/// to answer (a network file system) a thread mostly waits for its reads,
/// taking no core meanwhile, and a seek wants a page of every track at
/// once: the more wait together, the sooner it lands.  Twice the cores
/// leaves a core decoding for each one waiting; more only shares the
/// cores, the pages wanted first waiting their turn.  Measured, 27
/// tracks on a Raspberry Pi 5 (4 cores): over sshfs a seek landed in
/// 0.75 s with 2 threads, 0.48 with 8, no sooner with 27; from memory,
/// 17 ms whatever the count, but its slowest 32 ms with 27 rather than
/// 20.  Decoding, a thread yields to the mixing (real-time priority).
fn decoder_threads(tracks: usize) -> usize {
    let cores = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4);
    (2 * cores).min(tracks).max(1)
}

impl Engine {
    /// workers: decoder threads (0: as decoder_threads has it for the
    /// tracks set)
    pub fn new(rate: u32, cache_bytes: usize, readahead_seconds: f64, workers: usize) -> Self {
        Engine {
            rate,
            cache_bytes,
            readahead: (readahead_seconds * rate as f64) as u64,
            workers,
            out_cache_bytes: 256 << 20,
            mix_threads: None,
            pool: None,
            slot: Arc::new(Slot::new()),
            session: None,
            output: None,
            offline: Mutex::new(()),
            speed: 1.0,
            master: Vec::new(),
            buses: Vec::new(),
            feeds: Vec::new(),
            extras: Vec::new(),
            heard: Arc::new(crate::heard::Heard::default()),
            profiling: false,
            recorder: None,
            input_stream: None,
            synthetic: None,
            live: Arc::new(crate::feed::Feed::new(feed_frames(rate), FEED_FILL, rate)),
            master_missing: Vec::new(),
            master_latency: 0,
            lags: (0, Vec::new()),
            cards: Default::default(),
            main_card: None,
            follower: None,
            past_end: false,
            files: Files::new(),
            reload: false,
        }
    }

    /// The next set_tracks opens the files again: they may have changed on
    /// the disk (otherwise those already open are not looked at)
    pub fn reload_files(&mut self) {
        self.reload = true;
    }

    /// Threads mixing the tracks besides the real-time one (None, the
    /// default: the machine's cores but one; 0: the real-time one alone).
    /// Applies to the next set_tracks.
    pub fn set_mix_threads(&mut self, helpers: Option<usize>) {
        if helpers != self.mix_threads {
            self.mix_threads = helpers;
            self.pool = None;
        }
    }

    /// Size of the output cache for playing backward (applies to the
    /// next set_tracks)
    pub fn set_out_cache(&mut self, bytes: usize) {
        self.out_cache_bytes = bytes;
    }

    /// Replace the tracks.  Everything is rebuilt (the cache is dropped);
    /// position, loop and play state are kept.
    pub fn set_tracks(&mut self, specs: &[TrackSpec]) -> Result<Vec<TrackInfo>> {
        // (the buses as they are now: their effects may have changed)
        let buses = match &self.session {
            Some(s) => s.buses.iter().map(|b| b.spec.clone()).collect(),
            None => self.buses.clone(),
        };
        self.set_tracks_and_buses(specs, buses)
    }

    /// set_tracks and set_buses at once: one rebuild, the routing checked
    /// as a whole (a track may go to a bus given here)
    pub fn set_tracks_and_buses(&mut self, specs: &[TrackSpec], buses: Vec<BusSpec>)
                                -> Result<Vec<TrackInfo>> {
        let outputs: Vec<_> = specs.iter().map(|s| (&s.output, &s.effects[..], s.live)).collect();
        let routing = routing(&outputs, &buses, &self.master, self.rate)?;
        let devices = devices_of(specs, &buses);
        self.buses = buses;
        let mut specs = specs.to_vec();
        crate::routing::mark_moved(&mut specs.iter_mut().map(|t| &mut t.effects)
            .chain(self.buses.iter_mut().map(|b| &mut b.effects)).chain([&mut self.master])
            .collect::<Vec<_>>());
        // (those of the tracks there are kept if one cannot be opened)
        let known = if std::mem::take(&mut self.reload) { Files::new() } else { self.files.clone() };
        let mut files = Files::new();
        let mut users: std::collections::HashMap<&PathBuf, usize> = Default::default();
        let mut sources = Vec::new();
        let mut tracks = Vec::new();
        let mut chains = Vec::new();
        for spec in &specs {
            let raw: Box<dyn Source> = if spec.live {
                Box::new(source::LiveSource(self.rate))
            } else {
                let file = match files.get(&spec.path).or_else(|| known.get(&spec.path)) {
                    Some(f) => f.clone(),
                    None => source::SharedFile::open(&spec.path)?,
                };
                *users.entry(&spec.path).or_default() += 1;
                let source = file.source();
                files.insert(spec.path.clone(), file);
                source
            };
            let (file_rate, file_frames) = (raw.sample_rate(), raw.frames());
            let s: Box<dyn Source> = if file_rate == self.rate { raw } else {
                Box::new(ResampledSource::new(raw, self.rate))
            };
            let s = OffsetSource::new(s, spec.offset);
            let whole = s.frames();
            let s: Box<dyn Source> = Box::new(s.with_window(spec.window));
            let mut chain = Chain::new(&spec.effects, s.channels(), self.rate);
            chain.window = spec.window;
            tracks.push(TrackInfo { spec: spec.clone(), channels: s.channels(),
                                    frames: spec.ends.map_or(whole, |e| whole.min(e)),
                                    file_rate, file_frames, missing: chain.missing.clone(),
                                    latency: chain.latency_bound() });
            chains.push(chain);
            sources.push(s);
        }
        for (path, n) in users {
            files[path].set_users(n);
        }
        self.files = files;
        // Where the transport is asked to be (a seek or play still in
        // the old mixer's queue counts)
        let state = self.state();
        let (position, playing, looping) = match &self.session {
            Some(s) => (state.position, state.playing, s.decoders.lock().view.looping),
            None => (0, false, None),
        };
        let mut bus_chains = Vec::new();
        let channels = {
            let ts: Vec<_> = tracks.iter().map(|t| (t.channels, &t.spec.effects[..])).collect();
            let bs: Vec<_> = self.buses.iter().map(|b| &b.effects[..]).collect();
            crate::routing::bus_channels(&routing, &ts, &bs)
        };
        let buses: Vec<BusInfo> = self.buses.iter().zip(&channels).map(|(spec, &ch)| {
            let chain = Chain::new(&spec.effects, ch, self.rate);
            let info = BusInfo { spec: spec.clone(), missing: chain.missing.clone(),
                                 latency: chain.latency_bound(), channels: ch };
            bus_chains.push(chain);
            info
        }).collect();
        let frames = tracks.iter().map(|t| t.frames).max().unwrap_or(0);
        let layout = Layout::new(tracks.iter().map(|t| t.channels).collect(), frames);
        let cache = Arc::new(Cache::new(layout, self.cache_bytes));
        cache.rt_active.store(self.slot.active.load(Ordering::SeqCst), Ordering::SeqCst);
        let playhead = Arc::new(AtomicU64::new(position));
        let decoders = Decoders::new(cache.clone(), sources, self.readahead_frames(),
                                     playhead.clone());
        let mut status = Status::with_seek_done(tracks.len() + buses.len(),
                                                decoders.seek_done.clone());
        status.reads_ahead = decoders.reads_ahead.clone();
        status.reads_behind = decoders.reads_behind.clone();
        status.heard = self.heard.clone();
        status.profiling.store(self.profiling, Ordering::Relaxed);
        let status = Arc::new(status);
        status.position.store(position, Ordering::Relaxed);
        let (tx, rx) = queue::channel(1024);
        let (gtx, grx) = queue::channel(1024);
        let mut mixer = Box::new(Mixer::new(cache, rx, gtx, status.clone(), playhead, self.rate,
                                            Some(chains)));
        // The mix track's effects (the limiter's settings: below)
        let master = Chain::new(&self.master, 2, self.rate);
        self.master_latency = master.latency_bound();
        mixer.set_master(master);
        let followed: Vec<_> = routing.followers.iter().filter(|f| f.side.is_none())
            .map(|f| ((f.node, f.fx), f.reading.clone())).collect();
        let branching = routing.branches() || sending(&self.master);
        mixer.set_graph(bus_chains, routing);
        mixer.set_live(self.live.clone(), tracks.iter().map(|t| t.spec.live).collect());
        mixer.set_out_cache(self.out_cache_bytes);
        mixer.set_pool(self.pool.get_or_insert_with(|| Pool::new(self.mix_threads)).clone());
        let threads = if self.workers == 0 { decoder_threads(tracks.len()) } else { self.workers };
        let workers = decoders.spawn_workers(threads);
        let kind = self.session.as_ref().map_or(LoopKind::Exact, |s| s.kind);
        let solo = self.session.as_ref().and_then(|s| s.solo)
            .filter(|&s| s == SOLO_NOTHING || s < tracks.len() + buses.len());
        let mut session = Session { cap: effects::delay_max(self.rate),
                                    tracks: tracks.clone(), buses: buses.clone(),
                                    master: self.master.clone(), solo, probe: None,
                                    rate: self.rate, readings: followed.into_iter().collect(),
                                    branching,
                                    generation: new_generation(),
                                    kind, primed: None, decoders, workers, commands: tx,
                                    // (its first seek, to where the previous
                                    // one was: 1, pending until it lands, so
                                    // that the position said is that one,
                                    // not the new mixer's 0 before it runs)
                                    garbage: grx, status, seq: 1, seek_target: position, sent: 0,
                                    backlog: Default::default(),
                                    asked: Asked { playing, reverse: false,
                                                   looping: looping.is_some(), stopped_at: None },
                                    // (as asked: its first command keeps it)
                                    asking: true,
                                    slot: self.slot.clone() };
        session.cmd(Command::Lags(self.lags.0, Box::new(self.lags.1.clone())));
        session.cmd(Command::PastEnd(self.past_end));
        if self.speed != 1.0 {
            session.cmd(Command::Stretcher(Box::new(Stretcher::new(self.rate, self.speed))));
        }
        // The limiter's settings
        session.cmd(Command::Limiter(effects::limiter_config(&self.master)));
        for (t, track) in tracks.iter().enumerate() {
            if track.spec.mute {
                session.cmd(Command::Mute(t, true));
            }
        }
        for (b, bus) in buses.iter().enumerate() {
            if bus.spec.mute {
                session.cmd(Command::Mute(tracks.len() + b, true));
            }
        }
        if solo.is_some() {
            session.cmd(Command::Solo(solo));
        }
        // The outputs of their own: the same feeds while they stay
        let new_feeds = self.feeds.iter().map(|f| &f.0).ne(devices.iter());
        if new_feeds {
            self.feeds = devices.iter()
                .map(|n| {
                    let feed = crate::feed::Feed::new(feed_frames(self.rate), FEED_FILL, self.rate);
                    (n.clone(), Arc::new(feed))
                })
                .collect();
        }
        session.cmd(Command::Feeds(Box::new(self.feeds.iter().map(|f| Some(f.1.clone()))
                                            .collect())));
        // Start where the previous session was
        {
            let mut s = session.decoders.lock();
            s.view.playhead = position;
            s.view.looping = looping;
            s.latency = latency_ahead(&tracks, &buses, self.master_latency,
                                      effects::delay_max(self.rate));
            s.view.latency = s.latency;
        }
        if let Some((s, e)) = looping {
            session.cmd(Command::Loop(s, e, kind));
        }
        session.cmd(Command::Seek(position, 1));
        if playing {
            session.cmd(Command::Play);
        }
        // Playing: the old mixer fades out first (swapped at once, its
        // sound would stop dead: a click), then the new one fades in
        if playing && self.slot.active.load(Ordering::SeqCst) {
            if let Some(old) = self.session.as_mut() {
                old.cmd(Command::Stop);
                let start = Instant::now();
                let within = |start: Instant| start.elapsed() < Duration::from_millis(100);
                while old.pending() && within(start) {
                    std::thread::sleep(Duration::from_millis(1));
                }
                // (the callback that applied it faded out in the same cycle:
                // the next one starting means that one is out)
                let tick = self.slot.tick.load(Ordering::SeqCst);
                while self.slot.tick.load(Ordering::SeqCst) == tick && within(start) {
                    std::thread::sleep(Duration::from_millis(1));
                }
            }
        }
        let _guard = self.offline.lock().unwrap();
        self.slot.swap(Some(mixer));
        if let Some(old) = self.session.replace(session) {
            old.decoders.stop_workers(old.workers);
        }
        drop(_guard);
        // (their streams started once the session is there: what fails is
        // said in its errors)
        if new_feeds {
            self.restart_extras();
        }
        Ok(tracks)
    }

    /// Replace the buses (see BusSpec): everything is rebuilt, as by
    /// set_tracks, when there are tracks.  Refused if a bus would feed
    /// itself, or a track or bus would go to a bus that is not there.
    pub fn set_buses(&mut self, buses: Vec<BusSpec>) -> Result<Vec<BusInfo>> {
        let specs: Vec<TrackSpec> = match &self.session {
            Some(s) => s.tracks.iter().map(|t| t.spec.clone()).collect(),
            None => Vec::new(),
        };
        let outputs: Vec<_> = specs.iter().map(|s| (&s.output, &s.effects[..], s.live)).collect();
        routing(&outputs, &buses, &self.master, self.rate)?;
        if self.session.is_some() {
            self.set_tracks_and_buses(&specs, buses)?;
        } else {
            self.buses = buses;
        }
        Ok(self.buses())
    }

    /// The buses as the engine has them (their effects' latencies and
    /// failures known once there are tracks)
    pub fn buses(&self) -> Vec<BusInfo> {
        match &self.session {
            Some(s) => s.buses.clone(),
            None => self.buses.iter()
                .map(|spec| BusInfo { spec: spec.clone(), missing: Vec::new(), latency: 0,
                                      channels: 2 })
                .collect(),
        }
    }

    /// Where a track or bus (the number of tracks + its index) goes.
    /// Refused if a bus would feed itself, or a device or a stem would
    /// have two sources.  Going to another device, or to none, the
    /// tracks are set anew (a stream to start or stop: see set_tracks).
    pub fn set_output(&mut self, node: usize, output: Output) -> Result<()> {
        let rate = self.rate;
        let master_latency = self.master_latency;
        let s = self.session()?;
        let tracks = s.tracks.len();
        let mut specs: Vec<TrackSpec> = s.tracks.iter().map(|t| t.spec.clone()).collect();
        let mut buses: Vec<BusSpec> = s.buses.iter().map(|b| b.spec.clone()).collect();
        match node.checked_sub(tracks) {
            None if node < tracks => specs[node].output = output.clone(),
            Some(b) if b < buses.len() => buses[b].output = output.clone(),
            _ => bail!("no track or bus {node}"),
        }
        {
            let outputs: Vec<_> = specs.iter().map(|t| (&t.output, &t.effects[..], t.live)).collect();
            routing(&outputs, &buses, &self.master, self.rate)?;
        }
        if devices_of(&specs, &buses).iter().ne(self.feeds.iter().map(|f| &f.0)) {
            self.set_tracks_and_buses(&specs, buses)?;
            return Ok(());
        }
        let s = self.session()?;
        match node.checked_sub(tracks) {
            None => s.tracks[node].spec.output = output,
            Some(b) => s.buses[b].spec.output = output,
        }
        // (a bus now mono, or stereo, from what it sums: its chain made
        // anew)
        let channels = s.bus_channels()?;
        let chains = s.rechannel(&channels, &[], None, rate);
        s.follow_latency(master_latency);
        s.mix_changes();
        s.rewire(chains)
    }

    fn session(&mut self) -> Result<&mut Session> {
        match self.session.as_mut() {
            Some(s) => Ok(s),
            None => bail!("no tracks"),
        }
    }

    /// The decoders' read-ahead, in project frames: as long in time at
    /// any speed above 1 (faster playback needs more of the project ahead)
    fn readahead_frames(&self) -> u64 {
        (self.readahead as f64 * self.speed.max(1.0)) as u64
    }

    /// Playback speed, the pitch kept (0.25 to 4; see stretch.rs).  The
    /// mix and the export are not affected.
    pub fn set_speed(&mut self, speed: f64) -> Result<()> {
        if !(0.25..=4.0).contains(&speed) {
            bail!("speed {speed} out of range (0.25 to 4)");
        }
        let from_normal = self.speed == 1.0;
        self.speed = speed;
        let rate = self.rate;
        let readahead = self.readahead_frames();
        if let Some(s) = self.session.as_mut() {
            {
                let mut sched = s.decoders.lock();
                sched.set_readahead(&s.decoders.cache, readahead);
            }
            s.decoders.notify();
            if from_normal && speed != 1.0 {
                // A stretcher primed here (it allocates): see stretch.rs
                s.cmd(Command::Stretcher(Box::new(Stretcher::new(rate, speed))));
            } else {
                s.cmd(Command::Speed(speed));
            }
        }
        Ok(())
    }

    pub fn speed(&self) -> f64 {
        self.speed
    }

    pub fn tracks(&self) -> Vec<TrackInfo> {
        self.session.as_ref().map(|s| s.tracks.clone()).unwrap_or_default()
    }

    /// Project length in frames
    pub fn frames(&self) -> u64 {
        self.session.as_ref().map_or(0, |s| s.decoders.cache.layout.frames)
    }

    // ------------------------------------------------------------------
    // Transport

    pub fn play(&mut self) -> Result<()> {
        let was_playing = self.state().playing;
        let (rate, speed) = (self.rate, self.speed);
        let s = self.session()?;
        if speed != 1.0 && !was_playing {
            // A fresh stretcher starts at once (the old one went idle)
            s.cmd(Command::Stretcher(Box::new(Stretcher::new(rate, speed))));
        }
        s.ask(|a| a.playing = true);
        s.cmd(Command::Play);
        Ok(())
    }

    /// Stop.  With an output, then back to the frame heard when
    /// stopping: playing again starts from there.
    pub fn stop(&mut self) -> Result<()> {
        let heard = self.session.as_ref().is_some_and(|s| s.status.heard.read().is_some());
        let here = heard.then(|| self.state().position);
        let s = self.session()?;
        s.ask(|a| {
            a.playing = false;
            a.stopped_at = here;
        });
        s.cmd(match here {
            Some(frame) => Command::StopAt(frame),
            None => Command::Stop,
        });
        Ok(())
    }

    pub fn seek(&mut self, frame: u64) -> Result<()> {
        let s = self.session()?;
        s.seq += 1;
        s.seek_target = frame;
        let seq = s.seq;
        {
            let mut sched = s.decoders.lock();
            sched.view.target = Some(frame);
            sched.target_seq = seq;
        }
        s.decoders.notify();
        s.cmd(Command::Seek(frame, seq));
        Ok(())
    }

    /// Send the commands kept back while the callback did not drain the
    /// queue (see Session::cmd), as far as it has room now: asked for
    /// with the state, so that they go even when no new command comes
    pub fn flush_commands(&mut self) {
        if let Some(s) = self.session.as_mut() {
            s.flush();
        }
    }

    /// Whether the last seek has yet to reach the playhead
    pub fn seek_pending(&self) -> bool {
        self.session.as_ref().is_some_and(|s| s.status.seek_done.load(Ordering::Relaxed) < s.seq)
    }

    /// The transport now, consistent with every command sent: until the
    /// real-time side has applied them, what they asked for (and the
    /// target of a seek until the playhead gets there).  What the
    /// real-time side does by itself (stopping at the end, running out of
    /// cached output backward, going forward when the mix changes) shows
    /// once it is up to date.
    pub fn state(&self) -> State {
        self.state_at(self.output.as_ref().map(|_| crate::output::now_ns()))
    }

    /// The state at time `now_ns` (monotonic clock; None: at the start
    /// of the last cycle).  With an output, the position is the one heard
    /// then (see heard.rs).
    #[doc(hidden)]
    pub fn state_at(&self, now_ns: Option<u64>) -> State {
        let Some(s) = &self.session else {
            return State { position: 0, playing: false, reverse: false, looping: false,
                           ended: false, exhausted: false };
        };
        let st = &s.status;
        let pending = s.pending();
        let position = if st.seek_done.load(Ordering::Relaxed) < s.seq {
            s.seek_target
        } else {
            match st.heard.read() {
                Some(h) => h.at(now_ns),
                None => st.position.load(Ordering::Relaxed),
            }
        };
        let ended = st.ended.load(Ordering::Relaxed);
        let exhausted = st.exhausted.load(Ordering::Relaxed);
        if pending {
            let a = s.asked;
            // (stopping: where it stops, rather than the sound fading out)
            let position = match (a.playing, a.stopped_at) {
                (false, Some(p)) if st.seek_done.load(Ordering::Relaxed) >= s.seq => p,
                _ => position,
            };
            State { position, playing: a.playing, reverse: a.reverse, looping: a.looping,
                    ended: ended && !a.playing, exhausted: exhausted && !a.playing }
        } else {
            State { position, playing: st.playing.load(Ordering::Relaxed),
                    reverse: st.reverse.load(Ordering::Relaxed),
                    looping: st.looping.load(Ordering::Relaxed), ended, exhausted }
        }
    }

    /// Play backward from the current position (true), through what
    /// forward playback left in the output cache, or forward again (false)
    pub fn set_reverse(&mut self, reverse: bool) -> Result<()> {
        let s = self.session()?;
        s.ask(|a| {
            a.reverse = reverse;
            if reverse {
                a.playing = true;
            }
        });
        s.cmd(Command::Reverse(reverse));
        Ok(())
    }

    /// Loop [start, end), or stop looping with None.  Rendered: the loop
    /// plays from the output cache, in both directions, once rendered
    /// (`loop_prime_job`, `prime`), and again after every change to the
    /// mix (in silence meanwhile); every pass then sounds as when playing
    /// through.  Else the mixer plays it (the effects' tails at its end
    /// go on at its start), wrapping at the sample (Exact) or with a
    /// seek's fades (Faded: changes to the mix are heard at once, and the
    /// wrap does not click).
    pub fn set_loop(&mut self, region: Option<(u64, u64)>, kind: LoopKind) -> Result<()> {
        if let Some((a, b)) = region {
            // A shorter loop would escape (a block crosses its end twice)
            if b > a && b - a < crate::mixer::BLOCK as u64 {
                bail!("loop of {} frames: at least {} needed", b - a, crate::mixer::BLOCK);
            }
        }
        let s = self.session()?;
        s.decoders.lock().view.looping = region;
        s.decoders.notify();
        s.ask(|a| a.looping = region.is_some_and(|(a, b)| b > a));
        s.kind = if region.is_some() { kind } else { LoopKind::Exact };
        s.primed = None;
        s.cmd(match region {
            Some((a, b)) => Command::Loop(a, b, kind),
            None => Command::Unloop,
        });
        Ok(())
    }

    pub fn set_pins(&mut self, pins: Vec<(u64, u64)>) -> Result<()> {
        let s = self.session()?;
        s.decoders.lock().view.pins = pins;
        s.decoders.notify();
        Ok(())
    }

    // ------------------------------------------------------------------
    // Effects

    /// A track's effects and its channels; MASTER: the mix track's
    /// (stereo, kept by the engine: they outlive the tracks)
    fn effects_of(&mut self, track: usize) -> Result<(&mut Vec<EffectSpec>, usize)> {
        if track == MASTER {
            return Ok((&mut self.master, 2));
        }
        let s = self.session()?;
        let tracks = s.tracks.len();
        if track >= tracks {
            let Some(b) = s.buses.get_mut(track - tracks) else { bail!("no track {track}") };
            let ch = b.channels;
            return Ok((&mut b.spec.effects, ch));
        }
        let Some(t) = s.tracks.get_mut(track) else { bail!("no track {track}") };
        Ok((&mut t.spec.effects, t.channels))
    }

    fn effects_ref(&self, track: usize) -> Option<&Vec<EffectSpec>> {
        if track == MASTER {
            return Some(&self.master);
        }
        let s = self.session.as_ref()?;
        match track.checked_sub(s.tracks.len()) {
            Some(b) => Some(&s.buses.get(b)?.spec.effects),
            None => Some(&s.tracks.get(track)?.spec.effects),
        }
    }

    /// Replace a track's effects (new instances: their state starts
    /// afresh).  Returns the effects that could not be loaded (index,
    /// why): they pass the audio through.
    pub fn set_effects(&mut self, track: usize, effects: Vec<EffectSpec>)
                       -> Result<Vec<(usize, String)>> {
        let rate = self.rate;
        if track == MASTER {
            let was_sending = sending(&self.master);
            if let Some(s) = self.session.as_mut() {
                // (a send to a bus that cannot be fed by the mix track:
                // refused, nothing changed)
                let old = std::mem::replace(&mut s.master, effects.clone());
                if let Err(e) = s.routing() {
                    s.master = old;
                    return Err(e);
                }
            }
            let chain = Chain::new(&effects, 2, rate);
            let missing = chain.missing.clone();
            self.master = effects;
            self.master_missing = missing.clone();
            self.master_latency = chain.latency_bound();
            let limiter = effects::limiter_config(&self.master);
            let master_latency = self.master_latency;
            if let Some(s) = self.session.as_mut() {
                s.mark_moved();
                self.master.clone_from(&s.master);
                s.follow_latency(master_latency);
                s.mix_changes();
                s.branching |= was_sending;
                s.put_chains(vec![(MASTER, chain)])?;
                s.cmd(Command::Limiter(limiter));
            }
            return Ok(missing);
        }
        let old = std::mem::replace(self.effects_of(track)?.0, effects);
        let master_latency = self.master_latency;
        let s = self.session()?;
        // (a send to a bus feeding this one: refused, nothing changed)
        if let Err(e) = s.routing() {
            *self.effects_of(track)?.0 = old;
            return Err(e);
        }
        let tracks = s.tracks.len();
        // What it moves, or no longer does: a pan there may need a chain for
        // other channels
        let anew = s.mark_moved();
        let master_moved: Vec<bool> = s.master.iter().map(|e| e.moved).collect();
        for (e, moved) in self.master.iter_mut().zip(master_moved) {
            e.moved = moved;
        }
        let s = self.session()?;
        // The buses' channels with this change (a track mono or stereo
        // now, a bus's own effects): a bus whose channels changed gets a
        // chain for them, this one first
        let channels = s.bus_channels()?;
        let (chain, missing) = if track >= tracks {
            let b = &mut s.buses[track - tracks];
            let c = Chain::new(&b.spec.effects, channels[track - tracks], rate);
            b.missing = c.missing.clone();
            b.latency = c.latency_bound();
            (c, b.missing.clone())
        } else {
            (s.track_chain(track, rate), s.tracks[track].missing.clone())
        };
        let mut others: Vec<_> = anew.iter().filter(|&&t| t < tracks && t != track)
            .map(|&t| (t, s.track_chain(t, rate))).collect();
        others.extend(s.rechannel(&channels, &anew, Some(track), rate));
        s.follow_latency(master_latency);
        s.mix_changes();
        // (this one first; where its sends go changed with them)
        s.put_chains([(track, chain)].into_iter().chain(others).collect())?;
        Ok(missing)
    }

    /// The mix track's effects that could not be loaded (see set_effects)
    pub fn master_missing(&self) -> Vec<(usize, String)> {
        self.master_missing.clone()
    }

    /// The limiter's settings changed (the mix track's last effect): to
    /// the limiter directly, which runs after the output cache (no mix
    /// change)
    fn send_limiter(&mut self) {
        let config = effects::limiter_config(&self.master);
        if let Some(s) = self.session.as_mut() {
            s.cmd(Command::Limiter(config));
        }
    }

    pub fn set_param(&mut self, track: usize, fx: usize, param: usize, value: f32) -> Result<()> {
        if param == effects::EFFECT_ON {
            let (effects, _) = self.effects_of(track)?;
            let Some(e) = effects.get_mut(fx) else { bail!("no effect {fx} on track {track}") };
            e.on = value;
            if let Some(s) = self.session.as_mut() {
                s.mix_changes();
                s.cmd(Command::Param(track, fx, param, value));
            }
            return Ok(());
        }
        let before = self.channels_after(track, fx)?;
        let (effects, _) = self.effects_of(track)?;
        let Some(e) = effects.get_mut(fx) else { bail!("no effect {fx} on track {track}") };
        // (the effect's parameters are given in full by set_effects:
        // filling gaps here would not know the plugin's defaults)
        if param >= e.params.len() {
            bail!("effect {fx} of track {track} has no parameter {param}");
        }
        e.params[param] = value;
        if e.kind == "limiter" {
            self.send_limiter();
            return Ok(());
        }
        if e.kind == "envelope-send" && param == effects::envelope_send::AHEAD {
            // (the routing's: when things are computed)
            if let Some(s) = self.session.as_mut() {
                s.mix_changes();
                s.rewire(Vec::new())?;
            }
            return Ok(());
        }
        // (following the wave or not: whether it adds up with others, the
        // routing's too)
        let rewire = e.kind == "envelope-send" && param == effects::envelope_send::FOLLOWS
            && e.moves.iter().any(|m| m.together != 0);
        if self.channels_after(track, fx)? != before {
            return self.rebuild(track);
        }
        if let Some(s) = self.session.as_mut() {
            s.mix_changes();
            s.cmd(Command::Param(track, fx, param, value));
            if rewire {
                s.rewire(Vec::new())?;
            }
        }
        Ok(())
    }

    /// Make a parameter follow an envelope (None: its constant value
    /// again).  The limiter's settings do not follow envelopes.
    pub fn set_envelope(&mut self, track: usize, fx: usize, param: usize,
                        envelope: Option<Envelope>) -> Result<()> {
        if param == effects::EFFECT_ON {
            let (effects, _) = self.effects_of(track)?;
            let Some(e) = effects.get_mut(fx) else { bail!("no effect {fx} on track {track}") };
            e.on_envelope = envelope.clone();
            if let Some(s) = self.session.as_mut() {
                s.mix_changes();
                s.cmd(Command::Envelope(track, fx, param, envelope.map(Box::new)));
            }
            return Ok(());
        }
        let before = self.channels_after(track, fx)?;
        let (effects, _) = self.effects_of(track)?;
        let Some(e) = effects.get_mut(fx) else { bail!("no effect {fx} on track {track}") };
        if param >= e.params.len() {
            bail!("effect {fx} of track {track} has no parameter {param}");
        }
        if param >= e.envelopes.len() {
            e.envelopes.resize(param + 1, None);
        }
        e.envelopes[param] = envelope.clone();
        if e.kind == "limiter" {
            return Ok(());
        }
        if self.channels_after(track, fx)? != before {
            return self.rebuild(track);
        }
        if let Some(s) = self.session.as_mut() {
            s.mix_changes();
            s.cmd(Command::Envelope(track, fx, param, envelope.map(Box::new)));
        }
        Ok(())
    }

    /// What an envelope send does now: the highest level it heard since last
    /// read (a peak), how much it moves by; None if it moves nothing there is
    pub fn envelope_send(&self, track: usize, fx: usize) -> Option<(f32, f32)> {
        let s = self.session.as_ref()?;
        let r = s.readings.get(&(track, fx)).or_else(|| {
            // (it may move something in its own chain only)
            let effects = if track == MASTER {
                &self.master
            } else if let Some(t) = s.tracks.get(track) {
                &t.spec.effects
            } else {
                &s.buses.get(track - s.tracks.len())?.spec.effects
            };
            let e = effects.get(fx)?;
            e.moves.iter().any(|m| effects::moved_within(effects, fx, m).is_some())
                .then_some(&e.reading)
        })?;
        Some((Status::take(&r.level), f32::from_bits(r.movement.load(Ordering::Relaxed))))
    }

    /// The effect (track, index) whose movement by envelope sends was
    /// stopped since last read, if any: moving it changed its latency
    pub fn move_stopped(&self) -> Option<(usize, usize)> {
        let at = &self.session.as_ref()?.status.move_stopped;
        crate::mixer::unpack_nonfinite_at(at.swap(u64::MAX, Ordering::Relaxed))
    }

    /// Channels after a track's effect fx (a pan's value or automation
    /// can change them: see effects::Pan)
    fn channels_after(&mut self, track: usize, fx: usize) -> Result<usize> {
        let (effects, ch) = self.effects_of(track)?;
        let end = (fx + 1).min(effects.len());
        Ok(effects::chain_channels(&effects[..end], ch))
    }

    /// A new chain for a track, from its effects as they are now
    fn rebuild(&mut self, track: usize) -> Result<()> {
        let effects = self.effects_of(track)?.0.clone();
        self.set_effects(track, effects)?;
        Ok(())
    }

    /// A parameter's value at a frame: its envelope's there, else its
    /// value (None if there is no such parameter)
    pub fn param_value(&self, track: usize, fx: usize, param: usize, frame: u64) -> Option<f32> {
        let e = self.effects_ref(track)?.get(fx)?;
        if param == effects::EFFECT_ON {
            return Some(e.on_envelope.as_ref().map_or(e.on, |env| env.value(frame)));
        }
        match e.envelopes.get(param) {
            Some(Some(env)) => Some(env.value(frame)),
            _ => e.params.get(param).copied(),
        }
    }

    /// Enable or bypass an effect.  When that changes the channel count
    /// (e.g. a pan on a mono track), the chain is rebuilt instead.
    pub fn set_enabled(&mut self, track: usize, fx: usize, enabled: bool) -> Result<()> {
        let (effects, ch) = self.effects_of(track)?;
        let Some(e) = effects.get_mut(fx) else { bail!("no effect {fx} on track {track}") };
        e.enabled = enabled;
        if e.kind == "limiter" {
            self.send_limiter();
            return Ok(());
        }
        // Would the channels after this effect change?
        let mut other = effects[..=fx].to_vec();
        other[fx].enabled = !enabled;
        let before = effects::chain_channels(&other, ch);
        let after = effects::chain_channels(&effects[..=fx], ch);
        if before == after {
            if let Some(s) = self.session.as_mut() {
                s.mix_changes();
                s.cmd(Command::Enable(track, fx, enabled));
            }
        } else {
            self.rebuild(track)?;
        }
        Ok(())
    }

    /// Solo a track or a bus (the number of tracks + its index), None for
    /// no solo: every feed into the mix track is gated, and what the
    /// soloed one gives out goes to it directly, its own mute aside (see
    /// mixer::SoloSend).  Kept across set_tracks while it exists.
    /// SOLO_NOTHING: soloed, but nothing that is there (silence).
    pub fn set_solo(&mut self, node: Option<usize>) -> Result<()> {
        let s = self.session()?;
        if node.is_some_and(|n| n != SOLO_NOTHING && n >= s.tracks.len() + s.buses.len()) {
            bail!("no track or bus {}", node.unwrap_or(0));
        }
        if s.solo != node {
            s.solo = node;
            s.mix_changes();
            s.cmd(Command::Solo(node));
        }
        Ok(())
    }

    /// The track or bus soloed (see set_solo)
    pub fn solo(&self) -> Option<usize> {
        self.session.as_ref().and_then(|s| s.solo)
    }

    /// Probe a track's or a bus's chain (the number of tracks + its index;
    /// MASTER: the mix track's) just before its effect `fx` (its effect
    /// count: its output); None to stop.  What is there is heard instead
    /// of the mix, around the mix track's effects but through the limiter,
    /// on the mix's frames (docs/technical/ROUTING_DESIGN.md, Probe); a solo is set
    /// aside meanwhile.  Not exported; no loop rendered ahead while it
    /// lasts (one plays as mixed).  Set anew after set_tracks or set_buses.
    pub fn set_probe(&mut self, probe: Option<(usize, usize)>) -> Result<()> {
        if let Some((node, fx)) = probe {
            let Some(effects) = self.effects_ref(node) else { bail!("no track or bus {node}") };
            if fx > effects.len() {
                bail!("no effect {fx} in that chain ({} effects)", effects.len());
            }
        }
        let s = self.session()?;
        if s.probe != probe {
            s.probe = probe;
            s.mix_changes();
            s.cmd(Command::Probe(probe));
        }
        Ok(())
    }

    /// The devices' own lags (frames: how late each plays beyond what the
    /// audio server says; at most effects::delay_max): the main output's,
    /// then each output of its own's, in their order (the devices the
    /// tracks then the buses go to).  Every output is then lined up on
    /// what is heard, the mix held back when one must be ahead of it.
    pub fn set_lags(&mut self, main: usize, outs: Vec<usize>) {
        let cap = effects::delay_max(self.rate);
        let clamp = |x: usize| x.min(cap);
        self.lags = (clamp(main), outs.into_iter().map(clamp).collect());
        if let Some(s) = self.session.as_mut() {
            s.cmd(Command::Lags(self.lags.0, Box::new(self.lags.1.clone())));
        }
    }

    /// The point probed (see set_probe)
    pub fn probe(&self) -> Option<(usize, usize)> {
        self.session.as_ref().and_then(|s| s.probe)
    }

    /// Mute a track or a bus (the number of tracks + its index)
    pub fn set_mute(&mut self, track: usize, mute: bool) -> Result<()> {
        let s = self.session()?;
        let tracks = s.tracks.len();
        let known = match track.checked_sub(tracks) {
            None => {
                s.tracks[track].spec.mute = mute;
                true
            }
            Some(b) => match s.buses.get_mut(b) {
                Some(bus) => {
                    bus.spec.mute = mute;
                    true
                }
                None => false,
            },
        };
        if known {
            s.mix_changes();
            s.cmd(Command::Mute(track, mute));
        }
        Ok(())
    }

    pub fn status(&self) -> Option<Arc<Status>> {
        self.session.as_ref().map(|s| s.status.clone())
    }

    /// Decoding errors so far (taken)
    pub fn take_errors(&self) -> Vec<String> {
        self.session.as_ref().map(|s| std::mem::take(&mut s.decoders.lock().errors))
            .unwrap_or_default()
    }

    /// Time the real-time thread's work, or stop (see profile)
    pub fn set_profiling(&mut self, on: bool) {
        self.profiling = on;
        if let Some(s) = self.status() {
            s.profiling.store(on, Ordering::Relaxed);
            s.take_profile();
        }
    }

    /// Where the real-time thread's time went since last asked, while
    /// profiling: seconds per part of mixer::PROFILE ("frames": the frames
    /// mixed)
    pub fn profile(&self) -> Vec<(&'static str, f64)> {
        self.status().map_or(Vec::new(), |s| s.take_profile())
    }

    /// Pages decoded and rows evicted so far, cache size in rows
    pub fn cache_stats(&self) -> (u64, u64, usize) {
        self.session.as_ref().map_or((0, 0, 0), |s| {
            let sched = s.decoders.lock();
            (sched.decoded, sched.evicted, s.decoders.cache.capacity())
        })
    }

    /// Whether frames [start, end) are cached for every track
    pub fn ready(&self, start: u64, end: u64) -> bool {
        self.session.as_ref().is_some_and(|s| s.decoders.cache.ready(start, end))
    }

    // ------------------------------------------------------------------
    // Output

    /// Start real-time output: a PipeWire stream named `name` playing to
    /// `target` (a node name; empty: PipeWire's default), or a silent
    /// output running at the same pace (None)
    pub fn start_output(&mut self, name: &str, target: Option<&str>) -> Result<()> {
        let (slot, rate) = (self.slot.clone(), self.rate);
        self.start_main(|| crate::output::Output::start(name, slot, target, rate))
    }

    /// Start real-time output as a PipeWire stream linked to no device:
    /// the master mix heard nowhere, the outputs of their own (devices)
    /// playing in time all the same (see Output::start_unlinked)
    pub fn start_unlinked_output(&mut self, name: &str) -> Result<()> {
        let (slot, rate) = (self.slot.clone(), self.rate);
        self.start_main(|| crate::output::Output::start_unlinked(name, slot, rate))
    }

    fn start_main(&mut self, start: impl FnOnce() -> Result<crate::output::Output>) -> Result<()> {
        if self.output_running() {
            return Ok(());
        }
        if self.output.is_some() {
            // (lost: PipeWire was stopped since)
            self.stop_output()?;
        }
        // Before the callback can run: retired cache buffers wait for it
        if let Some(s) = &self.session {
            s.decoders.cache.rt_active.store(true, Ordering::SeqCst);
        }
        let out = match start() {
            Ok(out) => out,
            Err(e) => {
                if let Some(s) = &self.session {
                    s.decoders.cache.rt_active.store(false, Ordering::SeqCst);
                }
                return Err(e);
            }
        };
        self.output = Some(out);
        self.restart_extras();
        Ok(())
    }

    /// The sound cards (ALSA's numbers) the outputs play on: the main
    /// one's (None: not a card's), and those of the outputs of their own,
    /// by device.  Where each device plays against the main one is then
    /// followed (see follow.rs).
    pub fn set_cards(&mut self, main: Option<u32>, outs: std::collections::HashMap<String, u32>) {
        if main == self.main_card && outs == self.cards && self.follower.is_some() {
            return;
        }
        self.main_card = main;
        self.cards = outs;
        self.follow();
    }

    fn follow(&mut self) {
        self.follower = None;
        if matches!(self.output, Some(crate::output::Output::PipeWire(_))) {
            let outs = self.feeds.iter()
                .map(|(name, feed)| (feed.clone(), self.cards.get(name).copied())).collect();
            self.follower = crate::follow::Follower::start(self.main_card, outs);
        }
    }

    /// Each output of its own: how much later than the main output its
    /// device plays, beyond its lag, and how much of it is made up for
    /// (frames; 0 while not followed)
    pub fn outputs_late(&self) -> Vec<(String, i64, i64)> {
        self.feeds.iter().map(|(n, f)| (n.clone(), f.late(), f.trim())).collect()
    }

    /// The streams of the outputs of their own, as the feeds are now
    /// (with a PipeWire output only: the silent output has none); a
    /// device that cannot be played to is reported, the rest go on
    fn restart_extras(&mut self) {
        for (out, _) in self.extras.drain(..) {
            if let Some(out) = out {
                let _ = out.stop();
            }
        }
        if !matches!(self.output, Some(crate::output::Output::PipeWire(_))) {
            return;
        }
        for i in 0..self.feeds.len() {
            let out = self.start_extra(i);
            let asked = self.feeds[i].1.asked.load(Ordering::Relaxed);
            self.extras.push((out, asked));
        }
        self.follow();
    }

    /// Feed i's stream; a device that cannot be played to is reported
    fn start_extra(&self, i: usize) -> Option<crate::output::Output> {
        let (name, feed) = &self.feeds[i];
        // (5 ms, to follow a device playing later: see follow.rs)
        feed.set_reserve(self.rate as u64 / 200);
        match crate::output::Output::start_feed(&format!("mixlab-out-{}", i + 1), feed.clone(),
                                                name, self.rate) {
            Ok(out) => Some(out),
            Err(e) => {
                if let Some(s) = &self.session {
                    s.decoders.lock().errors.push(format!("Output {name}: {e}"));
                }
                None
            }
        }
    }

    /// Start again the streams of the outputs of their own that did not
    /// run since the last call: a device named and not there waits
    /// linked to nothing (never to the default instead), and PipeWire
    /// links it only when it starts.  MixLab calls this when PipeWire
    /// announces a device waited for (mixlab/engine.py, _outputs_seen).
    /// The devices started again, by name.
    pub fn revive_outputs(&mut self) -> Vec<String> {
        let mut revived = Vec::new();
        for i in 0..self.extras.len().min(self.feeds.len()) {
            let asked = self.feeds[i].1.asked.load(Ordering::Relaxed);
            if asked != self.extras[i].1 {
                self.extras[i].1 = asked;
                continue;
            }
            if let Some(out) = self.extras[i].0.take() {
                let _ = out.stop();
            }
            self.extras[i].0 = self.start_extra(i);
            revived.push(self.feeds[i].0.clone());
        }
        revived
    }

    /// Start again the streams of the outputs of their own that play to
    /// these devices, whether they ran or not: a device plugged in again
    /// (PipeWire links a stream only as it starts, and a stream that ran
    /// before its device went is not one revive_outputs starts again).
    /// The devices started again, by name.
    pub fn restart_outputs(&mut self, names: &[String]) -> Vec<String> {
        let mut restarted = Vec::new();
        for i in 0..self.extras.len().min(self.feeds.len()) {
            if !names.contains(&self.feeds[i].0) {
                continue;
            }
            if let Some(out) = self.extras[i].0.take() {
                let _ = out.stop();
            }
            self.extras[i].0 = self.start_extra(i);
            self.extras[i].1 = self.feeds[i].1.asked.load(Ordering::Relaxed);
            restarted.push(self.feeds[i].0.clone());
        }
        restarted
    }

    /// Take an input (see record.rs): a PipeWire node (a source, or
    /// "<sink>.monitor" for what plays there; empty: the default source),
    /// or None for a synthetic one, fed by push_input (tests).  Its level
    /// is measured from then on; record() makes takes of it.
    pub fn start_input(&mut self, target: Option<&str>) -> Result<()> {
        self.take_input(target, false)
    }

    /// As start_input, the input run by its own device's clock, not in
    /// the outputs' group: for an input and outputs on one card, which has
    /// one clock.  In the group, PipeWire resamples one to follow the
    /// other all the same, and takes some 6 s to settle, what is recorded
    /// sliding by 10 ms and more against what is heard meanwhile.  Not for
    /// live tracks (monitoring), which need the group.
    pub fn start_input_apart(&mut self, target: Option<&str>) -> Result<()> {
        self.take_input(target, true)
    }

    fn take_input(&mut self, target: Option<&str>, apart: bool) -> Result<()> {
        self.stop_input();
        let (recorder, input) = crate::record::Recorder::start(self.rate, self.heard.clone());
        match target {
            Some(t) => {
                let stream = crate::output::Output::start_capture("mixlab-input", input, t,
                                                                  self.rate, self.live.clone(), apart)?;
                self.input_stream = Some(stream);
            }
            None => self.synthetic = Some(input),
        }
        self.recorder = Some(recorder);
        Ok(())
    }

    /// Stop taking the input (a take being recorded ends: it is lost if
    /// not stopped first, see stop_recording)
    pub fn stop_input(&mut self) {
        if let Some(stream) = self.input_stream.take() {
            let _ = stream.stop();
        }
        self.synthetic = None;
        self.recorder = None;
    }

    /// Frames the synthetic input gets (see start_input), the first one
    /// entering it at `first_ns` (monotonic clock)
    pub fn push_input(&mut self, l: &[f32], r: &[f32], first_ns: u64) -> Result<()> {
        let Some(input) = self.synthetic.as_mut() else { bail!("no synthetic input") };
        input.capture(l, r, first_ns);
        // (no cycles' times: the live tracks read it by its fill)
        self.live.write(l, r);
        Ok(())
    }

    fn recorder(&self) -> Result<&crate::record::Recorder> {
        match &self.recorder {
            Some(r) => Ok(r),
            None => bail!("no input (start_input)"),
        }
    }

    /// Record a take of the input to `path` (24 bits, FLAC, or WAV if the
    /// name says .wav; mono: its first channel), from the first frames it
    /// gets while playing forward,
    /// placed where they were played (see record.rs).  Until the take is
    /// stopped, playing goes on past the end of the project, in silence
    /// (a take longer than the tracks; a project with none yet).
    pub fn record(&mut self, path: &Path, mono: bool) -> Result<()> {
        self.recorder()?.record(path, mono);
        self.set_past_end(true);
        Ok(())
    }

    /// End the take: what was recorded (None: nothing)
    pub fn stop_recording(&mut self) -> Result<Option<crate::record::Take>> {
        self.set_past_end(false);
        self.recorder()?.stop()
    }

    fn set_past_end(&mut self, on: bool) {
        self.past_end = on;
        if let Some(s) = self.session.as_mut() {
            s.cmd(Command::PastEnd(on));
        }
    }

    /// A take that ended by itself (the playback stopped, a seek, a write
    /// failed), if any;
    /// then the end of the project stops playing again (see record)
    pub fn recording_ended(&mut self) -> Option<Result<Option<crate::record::Take>>> {
        let ended = self.recorder.as_ref()?.ended();
        if ended.is_some() {
            self.set_past_end(false);
        }
        ended
    }

    /// The input's levels and counts (None: no input)
    pub fn input_status(&self) -> Option<Arc<crate::record::InputStatus>> {
        self.recorder.as_ref().map(|r| r.status.clone())
    }

    /// Frames added to where what is recorded is placed: what the input's
    /// latency as reported leaves out (measured, see RECORDING_DESIGN.md)
    pub fn set_input_offset(&self, frames: i64) {
        if let Some(r) = &self.recorder {
            r.offset.store(frames, Ordering::Relaxed);
        }
    }

    /// The outputs of their own (see Output::Device): each one's node,
    /// and its feed (for tests: what it is given)
    pub fn outsides(&self) -> Vec<(String, Arc<crate::feed::Feed>)> {
        self.feeds.clone()
    }

    /// Stop real-time output.  An error: the audio server refused, and
    /// its callback may go on (the output counts as stopped all the same,
    /// but nothing it may use is freed).
    pub fn stop_output(&mut self) -> Result<()> {
        self.follower = None;
        for (out, _) in self.extras.drain(..) {
            if let Some(out) = out {
                let _ = out.stop();
            }
        }
        if let Some(out) = self.output.take() {
            out.stop()?;
        }
        self.slot.active.store(false, Ordering::SeqCst);
        if let Some(s) = &self.session {
            s.decoders.cache.rt_active.store(false, Ordering::SeqCst);
            // (the buffers retired are free at once now, with no tick to
            // come: a worker waiting for one woken, the lock taken so that
            // one about to wait is not missed)
            drop(s.decoders.lock());
            s.decoders.notify();
        }
        Ok(())
    }

    /// Whether an output runs (not one PipeWire took down as it stopped)
    pub fn output_running(&self) -> bool {
        self.output.as_ref().is_some_and(|o| !o.lost())
    }

    /// Whether the output started was taken down since, by PipeWire
    /// stopping (not by stop_output)
    pub fn output_lost(&self) -> bool {
        self.output.as_ref().is_some_and(|o| o.lost())
    }

    /// Frames from the start of an output cycle until its first frame is
    /// heard, as last measured (None: no output)
    pub fn output_latency(&self) -> Option<u32> {
        self.output.as_ref().map(|o| o.latency())
    }

    /// The main output's underruns since it started: (late, gaps), see
    /// output::Xruns ((0, 0) without one, or with the silent output)
    pub fn xruns(&self) -> (u64, u64) {
        self.output.as_ref().map_or((0, 0), |o| o.xruns())
    }

    /// The input's latency as PipeWire reports it (frames), None without
    /// a capture stream
    pub fn input_latency(&self) -> Option<u32> {
        self.input_stream.as_ref().map(|o| o.latency())
    }

    /// How far behind the input the live tracks play what it gets (frames:
    /// its feed's delay, 0 until read by the cycles' times; see feed.rs)
    pub fn live_delay(&self) -> usize {
        self.live.delay()
    }

    /// The cycle the streams ask PipeWire for (frames; 1024 at first),
    /// for those started from now on: smaller while monitoring (the
    /// input heard sooner), larger otherwise (less work)
    pub fn set_stream_frames(&mut self, frames: u32) {
        crate::output::set_stream_frames(frames);
    }

    /// Run the real-time processing from the calling thread (tests and
    /// offline use; not while the output runs)
    pub fn process(&self, out_l: &mut [f32], out_r: &mut [f32]) -> Result<()> {
        if self.output.is_some() {
            bail!("output running");
        }
        let _guard = self.offline.lock().unwrap();
        self.slot.process(out_l, out_r, None);
        Ok(())
    }

    /// Tests: as if a callback ran (on) that drains nothing, a stream
    /// suspended: commands then wait for room (see Session::cmd)
    #[doc(hidden)]
    pub fn pretend_stalled_callback(&self, on: bool) {
        self.slot.active.store(on, Ordering::SeqCst);
    }

    /// As `process`, as an output cycle starting at `start_ns`, its first
    /// frame heard `latency` frames later (tests: see `state_at`)
    #[doc(hidden)]
    pub fn process_as_cycle(&self, out_l: &mut [f32], out_r: &mut [f32], start_ns: u64,
                            latency: u32) -> Result<()> {
        if self.output.is_some() {
            bail!("output running");
        }
        let _guard = self.offline.lock().unwrap();
        self.slot.process(out_l, out_r, Some(Cycle { start_ns, latency }));
        Ok(())
    }

    /// Wait until the decoders have the frames needed at the playhead,
    /// and those the effects' latencies make the mixer read beyond
    /// (offline use)
    pub fn wait_ready(&self, frames: u64, timeout: Duration) -> bool {
        let Some(s) = &self.session else { return true };
        // (the view as the decoders will see it, refreshed each time: a
        // seek target there may be past)
        s.decoders.wait_rows(timeout, |d| {
            let pos = s.status.position.load(Ordering::Relaxed);
            let (target, latency, looping) = (d.view.target, d.view.latency, d.view.looping);
            let at = target.unwrap_or(pos);
            // (following the loop)
            let (mut p, mut left, mut ready) = (at, frames + latency, true);
            while left > 0 && ready {
                let n = match looping {
                    Some((_, e)) if p < e => (e - p).min(left),
                    _ => left,
                };
                ready = s.decoders.cache.ready(p, p + n);
                left -= n;
                p = match looping {
                    Some((ls, e)) if p + n >= e && p < e => ls,
                    _ => p + n,
                };
            }
            ready
        })
    }

    // ------------------------------------------------------------------
    // Playing a loop backward

    /// Whether the loop is to be rendered (again): it has not been since
    /// it was set, or the mix changed since
    pub fn loop_needs_prime(&self) -> bool {
        let Some(s) = &self.session else { return false };
        // (a faded loop plays forward, mixed: a rendering would go unused;
        // probing, one plays as mixed: the probe is not rendered)
        if s.kind == LoopKind::Faded || s.probe.is_some() {
            return false;
        }
        let Some(region) = s.decoders.lock().view.looping else { return false };
        s.primed != Some((s.generation, region))
    }

    /// What to render for the loop (None: no loop, or rendered already).
    /// Run it anywhere, then hand the result to `prime`.
    pub fn loop_prime_job(&self) -> Result<Option<PrimeJob>> {
        let Some(s) = &self.session else { return Ok(None) };
        let Some((start, end)) = s.decoders.lock().view.looping else { return Ok(None) };
        if !self.loop_needs_prime() {
            return Ok(None);
        }
        let lead = frames(PRIME_LEAD, self.rate);
        let from = start.saturating_sub(lead);
        let job = self.export_job(Some((from, end)))?;
        // From the decoded-audio cache, as played (no file opened or sought
        // again: over a network that is most of the time): the lead-in, the
        // loop, and what the effects' latencies make the tracks read beyond
        // (and what the mix track's make it mix)
        let beyond = s.decoders.lock().view.latency + (BLOCK as u64) * 2;
        let hold = s.decoders.hold(from, end + beyond).map(Arc::new);
        Ok(Some(PrimeJob { job, hold, keep: start, generation: s.generation,
                           crossfade: frames(PRIME_CROSSFADE, self.rate) as usize }))
    }

    /// Store a loop rendered by a PrimeJob in the output cache.  False if
    /// the mix or the loop changed since the job was made (render again).
    pub fn prime(&mut self, primed: Box<Primed>) -> Result<bool> {
        let s = self.session()?;
        let region = (primed.start, primed.start + primed.l.len() as u64);
        if primed.generation != s.generation || s.decoders.lock().view.looping != Some(region) {
            return Ok(false);
        }
        s.primed = Some((s.generation, region));
        s.cmd(Command::Prime(primed));
        Ok(true)
    }

    // ------------------------------------------------------------------
    // Export

    /// One track alone over frames [start, end), with these effects (the
    /// mix track's not run): to measure what its effects do to its level
    /// (MixLab's level-matched raw solo).  Run it with `ExportJob::loudness`.
    /// Its sends send nowhere: the track is measured alone.
    pub fn track_job(&self, track: usize, mut effects: Vec<EffectSpec>, range: (u64, u64))
                     -> Result<ExportJob> {
        for k in 0..effects.len() {
            // (what moves an effect of its own chain is part of its effects)
            let mut moves = std::mem::take(&mut effects[k].moves);
            moves.retain(|m| effects::moved_within(&effects, k, m).is_some());
            let e = &mut effects[k];
            (e.bus, e.moves, e.reading) = (None, moves, Default::default());
        }
        let Some(s) = &self.session else { bail!("no tracks") };
        let Some(t) = s.tracks.get(track) else { bail!("no track {track}") };
        let tracks = vec![JobTrack { path: t.spec.path.clone(), effects, mute: false,
                                     offset: t.spec.offset, window: t.spec.window,
                                     output: Output::Master, live: t.spec.live }];
        Ok(ExportJob { tracks, buses: Vec::new(), solo: None, master: Vec::new(),
                       rate: self.rate, start: range.0, end: range.1 })
    }

    /// Everything an export needs, independent of the engine: the tracks'
    /// files (opened when it runs) and settings, and the range (None: all)
    pub fn export_job(&self, range: Option<(u64, u64)>) -> Result<ExportJob> {
        let Some(s) = &self.session else { bail!("no tracks") };
        let tracks = s.tracks.iter()
            .map(|t| JobTrack { path: t.spec.path.clone(), effects: effects::unread(&t.spec.effects),
                                mute: t.spec.mute, offset: t.spec.offset,
                                window: t.spec.window, output: t.spec.output.clone(),
                                live: t.spec.live })
            .collect();
        let buses = s.buses.iter()
            .map(|b| ExportBus { effects: effects::unread(&b.spec.effects), mute: b.spec.mute,
                                 output: b.spec.output.clone() })
            .collect();
        let (start, end) = range.unwrap_or((0, s.decoders.cache.layout.frames));
        Ok(ExportJob { tracks, buses, solo: s.solo, master: effects::unread(&self.master), rate: self.rate,
                       start, end })
    }

    /// An export to a file: export_job without the solo (a listening
    /// tool: the file is the mix, whatever is soloed while it is made)
    pub fn file_job(&self, range: Option<(u64, u64)>) -> Result<ExportJob> {
        Ok(ExportJob { solo: None, ..self.export_job(range)? })
    }

    /// Export frames [start, end) of the mix (None: the whole project) to
    /// a 24-bit FLAC file.  Returns None if cancelled by `progress`, else what
    /// was written: frames clipped, loudness (see export::export).
    pub fn export(&self, path: &Path, range: Option<(u64, u64)>,
                  progress: &mut dyn FnMut(f64) -> bool)
                  -> Result<Option<export::ExportReport>> {
        self.file_job(range)?.run(path, progress)
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.stop_input();
        let _ = self.stop_output();
        self.slot.swap(None);
        if let Some(s) = self.session.take() {
            s.decoders.stop_workers(s.workers);
        }
    }
}

/// A track of an export job: its file is opened when the job runs
pub struct JobTrack {
    pub path: PathBuf,
    pub effects: Vec<EffectSpec>,
    pub mute: bool,
    /// See TrackSpec::offset
    pub offset: i64,
    /// See TrackSpec::window
    pub window: Option<(u64, u64)>,
    /// See TrackSpec::output
    pub output: Output,
    /// See TrackSpec::live: silent here
    pub live: bool,
}

/// Open the tracks' files with fresh sources, all at once: over a network
/// each opening waits for a few round trips (27 files on Wi-Fi: 0.5 s one
/// after the other)
fn open_tracks(tracks: Vec<JobTrack>, rate: u32) -> Result<Vec<ExportTrack>> {
    std::thread::scope(|scope| {
        let opening: Vec<_> = tracks.into_iter()
            .map(|t| scope.spawn(move || -> Result<ExportTrack> {
                // (a monitor track plays the input: nothing in an export)
                let file: Box<dyn Source> = if t.live {
                    Box::new(source::LiveSource(rate))
                } else {
                    open_at_rate(&t.path, rate)?
                };
                let source = Box::new(OffsetSource::new(file, t.offset)
                                      .with_window(t.window));
                // (muted: its two silent channels make no file stereo)
                Ok(ExportTrack { source, effects: t.effects, mute: t.mute || t.live,
                                 output: t.output })
            }))
            .collect();
        opening.into_iter()
            .map(|h| h.join().unwrap_or_else(|_| bail!("opening a track failed (panic)")))
            .collect()
    })
}

/// An export ready to run (see Engine::export_job)
pub struct ExportJob {
    pub tracks: Vec<JobTrack>,
    /// The buses (see BusSpec)
    pub buses: Vec<ExportBus>,
    /// The track or bus soloed (see Engine::set_solo)
    pub solo: Option<usize>,
    /// The mix track's effects (its limiter's settings last)
    pub master: Vec<EffectSpec>,
    pub rate: u32,
    pub start: u64,
    pub end: u64,
}

impl ExportJob {
    /// The same export at another rate: what is in frames (its range, the
    /// tracks' offsets, the effects' envelopes) scaled to it; the files
    /// are opened at it (resampled as they are decoded), and the effects
    /// and the limiter run at it
    pub fn at_rate(mut self, rate: u32) -> ExportJob {
        let from = self.rate;
        if rate == from || rate == 0 {
            return self;
        }
        let frames = |f: u64| ((f as u128 * rate as u128 + from as u128 / 2) / from as u128) as u64;
        self.start = frames(self.start);
        self.end = frames(self.end);
        let effects = |e: &mut Vec<EffectSpec>| {
            *e = e.iter().map(|s| s.rescaled(from, rate)).collect();
        };
        for t in &mut self.tracks {
            t.offset = t.offset.signum() * frames(t.offset.unsigned_abs()) as i64;
            t.window = t.window.map(|(a, b)| (frames(a), frames(b)));
            effects(&mut t.effects);
        }
        for b in &mut self.buses {
            effects(&mut b.effects);
        }
        effects(&mut self.master);
        self.rate = rate;
        self
    }

    /// Its integrated loudness (LUFS, gated), before the mix track's
    /// limiter; None for silence
    pub fn loudness(self) -> Result<Option<f64>> {
        let tracks = open_tracks(self.tracks, self.rate)?;
        let (l, r) = crate::export::render_mix(tracks, &self.buses, self.solo, &self.master,
                                               self.rate,
                                               self.start,
                                               self.end, 1)?;
        let mut meter = crate::loudness::Meter::new(self.rate);
        meter.process(&l, &r);
        Ok(meter.result().integrated)
    }

    pub fn run(self, path: &Path, progress: &mut dyn FnMut(f64) -> bool)
               -> Result<Option<export::ExportReport>> {
        self.run_as(path, &export::ExportFormat::default(), progress)
    }

    /// run, to a file of another format
    pub fn run_as(self, path: &Path, format: &export::ExportFormat,
                  progress: &mut dyn FnMut(f64) -> bool) -> Result<Option<export::ExportReport>> {
        format.check()?;
        // (a stem's file beside the export may be one a track plays)
        let same = |a: &Path, b: &Path| matches!((a.canonicalize(), b.canonicalize()),
                                                 (Ok(a), Ok(b)) if a == b);
        // (and the export itself: by default it is named after the project,
        // as a recording beside it may be)
        if self.tracks.iter().any(|t| same(&t.path, path)) {
            bail!("the export would replace {}, a track's file: give the export another name",
                  path.display());
        }
        let stems = self.tracks.iter().map(|t| &t.output).chain(self.buses.iter().map(|b| &b.output))
            .filter_map(|o| match o { Output::Stem(name) => Some(name), _ => None });
        for name in stems {
            let file = export::stem_path(path, name);
            if self.tracks.iter().any(|t| same(&t.path, &file)) {
                bail!("the stem \"{name}\" would replace {}, a track's file: rename the stem",
                      file.display());
            }
        }
        let workers = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4);
        let tracks = open_tracks(self.tracks, self.rate)?;
        export::export_routed(tracks, &self.buses, self.solo, &self.master, self.rate, self.start,
                              self.end, path, format, workers, progress)
    }
}

/// Rendering a loop for the output cache (see Engine::loop_prime_job)
pub struct PrimeJob {
    job: ExportJob,
    /// The frames held in the cache to read the tracks from (None: too
    /// many, the files are read)
    hold: Option<Arc<Hold>>,
    /// The loop start: what comes before is the lead-in, not kept
    keep: u64,
    generation: u64,
    crossfade: usize,
}

impl PrimeJob {
    /// The same rendering from the files rather than the cache (tests)
    pub fn from_files(mut self) -> Self {
        self.hold = None;
        self
    }

    /// Whether it reads the tracks from the cache
    pub fn cached(&self) -> bool {
        self.hold.is_some()
    }

    pub fn run(self) -> Result<Box<Primed>> {
        let workers = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(4);
        let ExportJob { tracks, buses, solo, master, rate, start, end } = self.job;
        let rendered = match &self.hold {
            Some(hold) => {
                let cached = tracks.iter().enumerate()
                    .map(|(t, j)| ExportTrack {
                        source: Box::new(CachedSource::new(hold.clone(), t, rate)),
                        effects: j.effects.clone(), mute: j.mute, output: j.output.clone() })
                    .collect();
                export::render_mix(cached, &buses, solo, &master, rate, start, end, workers)
            }
            None => Err(crate::error::Error("no hold".into())),
        };
        // (from the files if the cache could not serve it)
        let (mut l, mut r) = match rendered {
            Ok(mix) => mix,
            Err(_) => export::render_mix(open_tracks(tracks, rate)?, &buses, solo, &master, rate,
                                         start, end, workers)?,
        };
        drop(self.hold);
        let skip = (self.keep - start) as usize;
        // The end fades into what precedes the start (the lead-in)
        let len = l.len().saturating_sub(skip);
        let x = self.crossfade.min(skip).min(len / 2);
        for i in 0..x {
            let g = (i as f32 + 0.5) / x as f32;
            let (at, from) = (l.len() - x + i, skip - x + i);
            l[at] = l[at] * (1.0 - g) + l[from] * g;
            r[at] = r[at] * (1.0 - g) + r[from] * g;
        }
        l.drain(..skip.min(l.len()));
        r.drain(..skip.min(r.len()));
        Ok(Box::new(Primed { start: self.keep, l, r, generation: self.generation }))
    }
}

/// Seconds to frames at a rate
pub fn frames(seconds: f64, rate: u32) -> u64 {
    (seconds.max(0.0) * rate as f64).round() as u64
}
