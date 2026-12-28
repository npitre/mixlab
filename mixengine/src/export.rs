// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Export: the mix rendered offline to a file (FLAC, WAV, MP3: encode.rs)
//!
//! Uses the same effect chains, run on the same block size with envelopes
//! evaluated at the same frames, the same summing order and the same
//! master limiter as playback, so the file holds exactly what plays (apart
//! from playback's fades).  Tracks and buses are processed in parallel,
//! chunk by chunk, each bus after what feeds it, a few chunks under way at
//! once; the mix track follows; the sums are done in the same order.

use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::{Condvar, Mutex, MutexGuard, RwLock};
use std::time::{Duration, Instant};

use crate::dsp::{silent, Limiter};
use crate::engine::Output;
use crate::effects::{self, Buffers, Chain, EffectSpec, MAX_FRAMES, new_buffers};
use crate::bail;
use crate::error::{Error, Result};
use crate::loudness::{Loudness, Meter};
use crate::mixer::{MASTER, offset_in, preroll_step, SOLO_NOTHING};
use crate::routing::{moves_of, sends_of, Dest, Input, Line, Ring, Routing};
use crate::source::Source;

const CHUNK: usize = 65536;

/// Chunks under way at once (see Jobs): a bus's effects take one while its
/// tracks take the next and the bus after it the one before
const AHEAD: usize = 3;

/// What an export wrote
#[derive(Clone, Debug, Default, PartialEq)]
pub struct ExportReport {
    /// Frames clipped (by the limiter's safety clip, or at full scale)
    pub clipped: u64,
    /// The file's channels: 1 when all that is heard in it is mono, else 2
    pub channels: usize,
    /// The file's loudness and peaks
    pub loudness: Loudness,
    /// The stems written (see Output::Stem): each one's file, frames
    /// clipped (at full scale: no limiter), loudness, channels
    pub stems: Vec<(PathBuf, u64, Loudness, usize)>,
}

/// One track as exported
pub struct ExportTrack {
    pub source: Box<dyn Source>,
    pub effects: Vec<EffectSpec>,
    pub mute: bool,
    /// Where it goes
    pub output: Output,
}

/// One bus as exported (see engine::BusSpec)
#[derive(Clone, Debug, Default)]
pub struct ExportBus {
    pub effects: Vec<EffectSpec>,
    pub mute: bool,
    /// Where it goes
    pub output: Output,
}

/// Where the tracks and buses go, as the routing has it (see outs_of)
pub struct Outs {
    /// The devices gone to (see Output::Device), in node order: output
    /// o of its own is device o
    pub devices: Vec<String>,
    /// Then the stems: output devices.len() + k is stem k
    pub stems: Vec<String>,
    /// Each node's destination, the tracks then the buses
    pub dests: Vec<Dest>,
}

/// Where each node goes (the tracks' outputs then the buses'), and the
/// devices and stems.  Refused if a device or a stem has two sources:
/// only one may go to each (a bus gathers them, the one place where
/// sounds are summed).
pub fn outs_of<'a>(outputs: impl IntoIterator<Item = &'a Output>) -> Result<Outs> {
    let mut outs = Outs { devices: Vec::new(), stems: Vec::new(), dests: Vec::new() };
    let mut stems = Vec::new();
    for output in outputs {
        let node = outs.dests.len();
        outs.dests.push(match output {
            Output::Master => Dest::Mix,
            Output::Bus(b) => Dest::Bus(*b),
            Output::Nowhere => Dest::Nowhere,
            Output::Device(name) => {
                if outs.devices.contains(name) {
                    let device = if name.is_empty() { "the system default device".to_string() }
                                 else { format!("the device {name}") };
                    bail!("{device} has two sources: only one may go to a device (a bus can \
                           gather them)");
                }
                outs.devices.push(name.clone());
                Dest::Out(outs.devices.len() - 1)
            }
            Output::Stem(name) => {
                if stems.iter().any(|(n, _)| n == name) {
                    bail!("the stem \"{name}\" has two sources: only one may go to a stem (a \
                           bus can gather them)");
                }
                stems.push((name.clone(), node));
                Dest::Out(usize::MAX)
            }
        });
    }
    // (the stems after the devices)
    for (k, (name, node)) in stems.into_iter().enumerate() {
        outs.dests[node] = Dest::Out(outs.devices.len() + k);
        outs.stems.push(name);
    }
    Ok(outs)
}

/// The routing of an export's tracks and buses, and what their envelope
/// sends move, in the mix track (`master`) too (checked)
fn routing_of(tracks: &[ExportTrack], buses: &[ExportBus], master: &[EffectSpec], rate: u32)
              -> Result<(Routing, Outs)> {
    let sends = sends_of(tracks.iter().map(|t| &t.effects[..])
                       .chain(buses.iter().map(|b| &b.effects[..])));
    let nodes: Vec<_> = tracks.iter().map(|t| &t.effects[..])
        .chain(buses.iter().map(|b| &b.effects[..])).enumerate()
        .chain([(MASTER, master)]).collect();
    let moves = moves_of(&nodes, rate);
    let mut outs = outs_of(tracks.iter().map(|t| &t.output).chain(buses.iter().map(|b| &b.output)))?;
    let bus_out = outs.dests.split_off(tracks.len());
    let routing = Routing::new(std::mem::take(&mut outs.dests), bus_out, sends, moves).map_err(Error)?;
    Ok((routing, outs))
}

/// The channels of the export's file, and of each stem's: 1 when all that
/// is heard there is mono (then both sides are the same), else 2.  Known
/// from the tracks' files and the effects, before anything runs, as
/// bus_channels; but what is muted counts for nothing here, since nothing
/// unmutes it while the file is made.  The mix track's effects count: one
/// giving two channels makes a stereo file, one giving one a mono file.
fn file_channels(rt: &Routing, tracks: &[ExportTrack], buses: &[ExportBus], solo: Option<usize>,
                 master: &[EffectSpec], devices: usize) -> (usize, Vec<usize>) {
    let nt = tracks.len();
    let muted = |node: usize| if node < nt { tracks[node].mute } else { buses[node - nt].mute };
    // Each node's channels in, and out; the buses in order, what feeds
    // one known before it
    let mut into: Vec<usize> = tracks.iter().map(|t| t.source.channels()).collect();
    into.resize(nt + buses.len(), 2);
    let mut out: Vec<usize> = tracks.iter().zip(&into)
        .map(|(t, &ch)| effects::chain_channels(&t.effects, ch)).collect();
    out.resize(nt + buses.len(), 2);
    for b in rt.order.iter().filter_map(|&m| m.checked_sub(nt)) {
        // (nothing heard going in: silence, as good as mono)
        let mono = rt.inputs[b].iter().all(|input| match *input {
            Input::Out(m) => muted(m) || out[m] == 1,
            Input::Send(k) => {
                let s = &rt.sends[k];
                // (the mix track's: such a bus is in no file)
                s.node != MASTER && (muted(s.node) || {
                    let fx = if s.node < nt { &tracks[s.node].effects }
                             else { &buses[s.node - nt].effects };
                    effects::chain_channels(&fx[..s.fx.min(fx.len())], into[s.node]) == 1
                })
            }
        });
        into[nt + b] = if mono { 1 } else { 2 };
        out[nt + b] = effects::chain_channels(&buses[b].effects, into[nt + b]);
    }
    let heard: Vec<usize> = match solo {
        Some(s) => out.get(s).copied().into_iter().collect(),
        None => rt.top.iter().filter(|&&n| !muted(n)).map(|&n| out[n]).collect(),
    };
    let mono = !heard.is_empty() && heard.iter().all(|&ch| ch == 1);
    (effects::chain_channels(master, if mono { 1 } else { 2 }),
     rt.outs.iter().skip(devices).map(|n| n.map_or(2, |n| out[n])).collect())
}

/// Where a stem goes: `name` beside the export's file, its extension
pub fn stem_path(path: &Path, name: &str) -> PathBuf {
    let ext = path.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
    path.with_file_name(format!("{name}{ext}"))
}

pub use crate::encode::{ExportFormat, FlacWriter};

/// Temporary name used while exporting: name.part.flac
pub fn part_path(path: &Path) -> PathBuf {
    let stem = path.file_stem().map(|s| s.to_string_lossy().into_owned()).unwrap_or_default();
    let ext = path.extension().map(|e| format!(".{}", e.to_string_lossy())).unwrap_or_default();
    path.with_file_name(format!("{stem}.part{ext}"))
}

struct Work {
    track: ExportTrack,
    chain: Chain,
    bufs: Buffers,
    /// How far ahead it reads: its effects' latency (see process_track),
    /// None before its first chunk
    ahead: Option<usize>,
    /// Where its next input is (from its start plus its latency, see
    /// Routing::time: as playback has it; its priming reads the latency
    /// before, silence before the project's start), and where what it
    /// plays ends (the end of the export, its lead and latency added:
    /// silence after, as the mix track's extra frames are; the mix track's
    /// latency too when envelope sends move something in it)
    read: u64,
    limit: u64,
    /// Its source was left where it was while nothing was read of it (see
    /// process_track): to be put at `read` before the next frames
    moved: bool,
    rings: Rings,
}

/// A chunk of a node's sound, left and right (CHUNK frames each)
type Sound = Box<[Vec<f32>; 2]>;

/// What a node gives in one chunk: None, silence
#[derive(Default)]
struct Gave {
    /// Its output, as late as its delay (Routing::out_delay)
    out: Option<Sound>,
    /// Each of its sends, likewise (as in Rings::sends)
    sends: Vec<Option<Sound>>,
    /// What its envelope sends move each parameter by (the first side of
    /// each, already as late as it is to be: see Rings::moves)
    moves: Vec<Option<Sound>>,
    /// Soloed: its output as late as its lead (see Graph::gave)
    solo: Option<Sound>,
}

/// Chunks of sound to use again, their contents left as they were: only
/// what sounds takes any, few of the hundreds of tracks of a project cut
/// into pieces
#[derive(Default)]
struct Pool(Mutex<Vec<Sound>>);

impl Pool {
    fn take(&self) -> Sound {
        lock(&self.0).pop().unwrap_or_else(|| Box::new([vec![0.0; CHUNK], vec![0.0; CHUNK]]))
    }

    fn give(&self, sound: Option<Sound>) {
        lock(&self.0).extend(sound);
    }

    /// What `ring` gives `delay` late, over the last n frames
    fn delayed(&self, ring: &Ring, delay: usize, n: usize) -> Option<Sound> {
        if !ring.sounds(delay, n) {
            return None;
        }
        let mut sound = self.take();
        let [l, r] = &mut *sound;
        l[..n].fill(0.0);
        r[..n].fill(0.0);
        ring.add_delayed(delay, n, &mut l[..n], &mut r[..n]);
        if silent(&l[..n]) && silent(&r[..n]) {
            self.give(Some(sound));
            return None;
        }
        Some(sound)
    }
}

/// A node's delay lines (see Routing::time), filled as it gives out: the
/// node reads them itself, as late as each is to be, so that what takes
/// its sound needn't know how far it has got since
struct Rings {
    /// Its output's, if it has sends, and its delay
    out: Option<(Ring, usize)>,
    /// Its sends' (their effect, their delay)
    sends: Vec<(usize, usize, Ring)>,
    /// Its envelope sends' (see routing::Follower), by number
    lines: Vec<(usize, Line)>,
    /// What they move: which move (Routing::moves), its line's index here,
    /// its delay, its factor
    moves: Vec<(usize, usize, usize, f32)>,
    /// Its output's, soloed, and its lead
    solo: Option<(Ring, usize)>,
}

impl Rings {
    fn new(routing: &Routing, node: usize, capacity: usize, solo: bool) -> Self {
        let sends: Vec<_> = routing.node_sends[node].iter()
            .map(|&k| (routing.sends[k].fx, routing.send_delay[k], Ring::new(capacity)))
            .collect();
        let lines: Vec<_> = routing.node_followers[node].iter()
            .map(|&f| (f, Line::new(capacity))).collect();
        let moves = routing.moves.iter().enumerate()
            .filter_map(|(k, m)| {
                let line = lines.iter().position(|l| l.0 == m.from)?;
                Some((k, line, m.delay, m.factor))
            })
            .collect();
        Rings { out: routing.is_late(node)
                    .then(|| (Ring::new(capacity), routing.out_delay[node])),
                sends, lines, moves, solo: solo.then(|| (Ring::new(capacity), routing.lead[node])) }
    }

    /// Its sends gave silence for n frames (its effects not run)
    fn silent(&mut self, n: usize) {
        push_silence(self.sends.iter_mut().map(|s| &mut s.2), n);
        for (_, line) in self.lines.iter_mut() {
            line.push(None, n);
        }
    }

    /// Note what a chain's sends gave in the k frames it just processed
    fn sending(&mut self, chain: &Chain, k: usize, routing: &Routing) {
        for (f, line) in self.lines.iter_mut() {
            routing.followers[*f].note(chain, false, false, k, line);
        }
        for (fx, _, ring) in self.sends.iter_mut() {
            match chain.send(*fx) {
                Some((bufs, ch)) => ring.push(&bufs[0][..k], &bufs[ch.min(2) - 1][..k]),
                None => push_silence([ring], k),
            }
        }
    }

    /// The node's n frames done, its output `out` (None: silence) and its
    /// sends noted: what it gives of them
    fn gave(&mut self, out: Option<Sound>, n: usize, pool: &Pool) -> Gave {
        for (ring, _) in self.out.iter_mut().chain(self.solo.iter_mut()) {
            match &out {
                Some(s) => ring.push(&s[0][..n], &s[1][..n]),
                None => push_silence([ring], n),
            }
        }
        let late = |line: &Option<(Ring, usize)>| {
            line.as_ref().and_then(|(ring, delay)| pool.delayed(ring, *delay, n))
        };
        let solo = late(&self.solo);
        let sends = self.sends.iter().map(|(_, d, ring)| pool.delayed(ring, *d, n)).collect();
        let out = match &self.out {
            Some(_) => {
                pool.give(out);
                late(&self.out)
            }
            None => out,
        };
        let moves = self.moves.iter().map(|&(_, i, delay, factor)| {
            let mut sound = pool.take();
            let m = &mut sound[0][..n];
            m.fill(0.0);
            self.lines[i].1.add_delayed(delay, factor, m);
            if silent(m) {
                pool.give(Some(sound));
                return None;
            }
            Some(sound)
        }).collect();
        Gave { out, sends, moves, solo }
    }
}

fn push_silence<'a>(rings: impl IntoIterator<Item = &'a mut Ring>, n: usize) {
    let zero = [0f32; MAX_FRAMES];
    for ring in rings {
        let mut at = 0;
        while at < n {
            let k = (n - at).min(MAX_FRAMES);
            ring.push(&zero[..k], &zero[..k]);
            at += k;
        }
    }
}

/// A bus being exported: what feeds it summed, through its chain
struct BusWork {
    chain: Chain,
    bufs: Buffers,
    /// The position of its first frame in (from its join: see Routing),
    /// and the frames given to its chain so far
    base: u64,
    in_done: u64,
    rings: Rings,
}

/// What is to do of the chunks under way, for threads to take one job (a
/// node over a chunk) at a time: the earliest chunk first, then the
/// costliest.  A node takes a chunk once it is done with the one before,
/// and a bus once all that feeds it is done with the same (the same as
/// Mixer's order when playing, see Routing::consumers).  A bus of costly
/// effects feeding another is thus not waited for by the whole of the next
/// chunk: only its own effects set the pace.
struct Jobs<'a> {
    routing: &'a Routing,
    state: Mutex<State>,
    /// For the workers: a job is ready, or the end
    ready: Condvar,
    /// For the caller: a chunk is done, or a failure
    done: Condvar,
}

struct State {
    /// The chunks under way, `first` the number of the first
    chunks: VecDeque<Under>,
    first: usize,
    /// The jobs ready: chunk, node
    ready: Vec<(usize, usize)>,
    /// Each node's time on the last chunk it did
    cost: Vec<Duration>,
    /// No more jobs are to be taken
    stop: bool,
    /// A worker panicked: its chunk will never be done
    failed: bool,
    error: Option<Error>,
}

/// A chunk under way
struct Under {
    /// Its frames
    n: usize,
    /// What each node waits for: its inputs, itself over the chunk before
    waiting: Vec<usize>,
    done: Vec<bool>,
    left: usize,
    /// Each node's cost, those after it that wait for it included
    cost: Vec<Duration>,
}

impl<'a> Jobs<'a> {
    /// `cost`: a first guess at each node's
    fn new(routing: &'a Routing, cost: Vec<Duration>) -> Self {
        Jobs { routing, ready: Condvar::new(), done: Condvar::new(),
               state: Mutex::new(State { chunks: VecDeque::new(), first: 0, ready: Vec::new(),
                                         cost, stop: false, failed: false, error: None }) }
    }

    /// One more chunk to do, of n frames
    fn open(&self, n: usize) {
        let mut state = lock(&self.state);
        let state = &mut *state;
        // (the longest way to the end from each: a track of little cost
        // feeding a costly bus goes early)
        let routing = self.routing;
        let mut cost = state.cost.clone();
        let nodes = cost.len();
        for node in routing.last_first() {
            let after = routing.consumers[node].iter().map(|&m| cost[m]).max();
            cost[node] += after.unwrap_or_default();
        }
        let mut waiting = routing.waiting.clone();
        if let Some(before) = state.chunks.back() {
            for (w, done) in waiting.iter_mut().zip(&before.done) {
                *w += usize::from(!done);
            }
        }
        let chunk = state.first + state.chunks.len();
        state.ready.extend((0..nodes).filter(|&k| waiting[k] == 0).map(|k| (chunk, k)));
        state.chunks.push_back(Under { n, waiting, done: vec![false; nodes], left: nodes, cost });
        self.ready.notify_all();
    }

    /// Wait for the first chunk under way to be done: its number and its
    /// frames; or the error of a track, None if a worker panicked
    fn first_done(&self) -> Result<Option<(usize, usize)>> {
        let mut state = lock(&self.state);
        loop {
            if let Some(e) = state.error.take() {
                return Err(e);
            }
            if state.failed {
                return Ok(None);
            }
            if state.chunks[0].left == 0 {
                return Ok(Some((state.first, state.chunks[0].n)));
            }
            state = self.done.wait(state).unwrap_or_else(|e| e.into_inner());
        }
    }

    /// The first chunk is done with: what the nodes gave is taken
    fn close(&self) {
        let mut state = lock(&self.state);
        state.chunks.pop_front();
        state.first += 1;
    }

    /// The next job, waiting for one if need be: chunk, node, frames; None
    /// once stopped
    fn take(&self) -> Option<(usize, usize, usize)> {
        let mut state = lock(&self.state);
        loop {
            if state.stop {
                return None;
            }
            let s = &*state;
            let next = (0..s.ready.len()).max_by_key(|&i| {
                let (chunk, node) = s.ready[i];
                (std::cmp::Reverse(chunk), s.chunks[chunk - s.first].cost[node])
            });
            if let Some(i) = next {
                let (chunk, node) = state.ready.swap_remove(i);
                return Some((chunk, node, state.chunks[chunk - state.first].n));
            }
            state = self.ready.wait(state).unwrap_or_else(|e| e.into_inner());
        }
    }

    /// A job was done, in this time, or it failed
    fn finish(&self, chunk: usize, node: usize, result: Result<Duration>) {
        let mut state = lock(&self.state);
        let state = &mut *state;
        match result {
            Ok(cost) => state.cost[node] = cost,
            Err(e) => {
                state.error.get_or_insert(e);
                state.stop = true;
                self.ready.notify_all();
                self.done.notify_all();
                return;
            }
        }
        let at = chunk - state.first;
        let had = state.ready.len();
        let State { chunks, ready, .. } = state;
        let under = &mut chunks[at];
        under.done[node] = true;
        under.left -= 1;
        if at == 0 && under.left == 0 {
            self.done.notify_all();
        }
        let mut one_less = |under: &mut Under, chunk: usize, node: usize| {
            under.waiting[node] -= 1;
            if under.waiting[node] == 0 {
                ready.push((chunk, node));
            }
        };
        for &m in &self.routing.consumers[node] {
            one_less(under, chunk, m);
        }
        if let Some(next) = chunks.get_mut(at + 1) {
            one_less(next, chunk + 1, node);
        }
        // (this thread takes one of them)
        for _ in had + 1..state.ready.len() {
            self.ready.notify_one();
        }
    }
}

/// Dropped, stops the workers: when the caller leaves, however it does,
/// and when a worker panics, so that none waits forever for another
struct Stop<'a>(&'a Jobs<'a>);

impl Drop for Stop<'_> {
    fn drop(&mut self) {
        let mut state = lock(&self.0.state);
        state.stop = true;
        state.failed |= std::thread::panicking();
        self.0.ready.notify_all();
        self.0.done.notify_all();
    }
}

/// Render frames [start, end) of the mix to a 24-bit FLAC file.  `progress` gets
/// the fraction done after each chunk and returns false to cancel.
/// Returns None if cancelled, else what was written: the frames clipped
/// (by the limiter's safety clip, or beyond full scale), the loudness.  The target file is
/// replaced only by a complete export; the temporary file is removed
/// otherwise, even on a panic.
#[allow(clippy::too_many_arguments)]
pub fn export(tracks: Vec<ExportTrack>, master: &[EffectSpec], rate: u32, start: u64, end: u64,
              path: &Path, workers: usize, progress: &mut dyn FnMut(f64) -> bool)
              -> Result<Option<ExportReport>> {
    export_as(tracks, master, rate, start, end, path, &ExportFormat::default(), workers, progress)
}

/// export, to a file of another format (encode.rs)
#[allow(clippy::too_many_arguments)]
pub fn export_as(tracks: Vec<ExportTrack>, master: &[EffectSpec], rate: u32, start: u64,
                 end: u64, path: &Path, format: &ExportFormat, workers: usize,
                 progress: &mut dyn FnMut(f64) -> bool) -> Result<Option<ExportReport>> {
    export_routed(tracks, &[], None, master, rate, start, end, path, format, workers, progress)
}

/// export_as, the tracks going to buses as they say, and one track or bus
/// soloed (see Command::Solo) if any
#[allow(clippy::too_many_arguments)]
pub fn export_routed(tracks: Vec<ExportTrack>, buses: &[ExportBus], solo: Option<usize>,
                     master: &[EffectSpec],
                     rate: u32, start: u64, end: u64, path: &Path, format: &ExportFormat,
                     workers: usize, progress: &mut dyn FnMut(f64) -> bool)
                     -> Result<Option<ExportReport>> {
    struct Part<'a>(&'a Path, bool);
    impl Drop for Part<'_> {
        fn drop(&mut self) {
            if !self.1 {
                let _ = std::fs::remove_file(self.0);
            }
        }
    }
    let part = part_path(path);
    let mut guard = Part(&part, false);
    // (the stems: their files beside it, each complete or not there)
    let stems = routing_of(&tracks, buses, master, rate)?.1.stems;
    if let Some(name) = stems.iter().find(|n| n.is_empty() || **n == "." || **n == ".."
                                          || n.contains(['/', '\\'])) {
        bail!("the stem \"{name}\" is no file name: rename it");
    }
    let stem_files: Vec<PathBuf> = stems.iter().map(|n| stem_path(path, n)).collect();
    let stem_parts: Vec<PathBuf> = stem_files.iter().map(|p| part_path(p)).collect();
    // (every file written or renamed onto its own: a stem's file or its
    // part being the export's, or its part, would replace the export)
    let ours = [path, part.as_path()];
    if let Some(name) = stems.iter().zip(stem_files.iter().zip(&stem_parts))
        .find(|(_, (f, p))| ours.contains(&f.as_path()) || ours.contains(&p.as_path()))
        .map(|x| x.0) {
        bail!("the stem \"{name}\" would be the export's own file: rename the stem or the export");
    }
    let mut stem_guards: Vec<Part> = stem_parts.iter().map(|p| Part(p, false)).collect();
    let result = render(tracks, buses, solo, master, rate, start, end, &part, &stem_parts, format,
                        workers, progress)?;
    if let Some(mut report) = result {
        for ((p, file), g) in stem_parts.iter().zip(&stem_files).zip(stem_guards.iter_mut()) {
            std::fs::rename(p, file)?;
            g.1 = true;
        }
        std::fs::rename(&part, path)?;
        guard.1 = true;
        for (s, file) in report.stems.iter_mut().zip(&stem_files) {
            s.0 = file.clone();
        }
        return Ok(Some(report));
    }
    Ok(None)
}

#[allow(clippy::too_many_arguments)]
fn render(tracks: Vec<ExportTrack>, buses: &[ExportBus], solo: Option<usize>,
          master: &[EffectSpec], rate: u32,
          start: u64, end: u64, part: &Path, stem_parts: &[PathBuf], format: &ExportFormat,
          workers: usize, progress: &mut dyn FnMut(f64) -> bool)
          -> Result<Option<ExportReport>> {
    let total = end.saturating_sub(start);
    let (routing, outs) = routing_of(&tracks, buses, master, rate)?;
    let devices = outs.devices;
    let (channels, stem_channels) = file_channels(&routing, &tracks, buses, solo, master,
                                                  devices.len());
    let mut writer = crate::encode::create(part, rate, channels, total, format)?;
    let mut stems = stem_parts.iter().zip(&stem_channels)
        .map(|(p, &ch)| {
            let mut meter = Meter::new(rate).with_channels(ch);
            if !format.integer() {
                meter = meter.keeping_overs();
            }
            Ok((crate::encode::create(p, rate, ch, total, format)?, 0u64, meter))
        })
        .collect::<Result<Vec<_>>>()?;
    let mut limiter = Limiter::with_config(rate, effects::limiter_config(master));
    let latency = limiter.latency();
    // The limiter delays by `latency` frames: skip that many at the start
    // and feed as many frames of silence at the end
    let mut skip = latency;
    let mut clipped = 0;
    // The loudness is measured on a thread of its own, a chunk while the
    // next one is mixed
    let (to_meter, chunks) = std::sync::mpsc::sync_channel::<(Vec<f32>, Vec<f32>)>(2);
    let integer = format.integer();
    let metering = std::thread::spawn(move || {
        let _ftz = crate::dsp::NoDenormals::new();
        let mut meter = Meter::new(rate).with_channels(channels);
        if !integer {
            meter = meter.keeping_overs();
        }
        for (l, r) in chunks {
            meter.process(&l, &r);
        }
        meter.result()
    });
    let complete = mix(tracks, buses, solo, master, rate, start, end, latency as u64, workers,
                       &mut |l, r, done| {
        let n = l.len();
        limiter.process(l, r);
        let from = skip.min(n);
        skip -= from;
        clipped += writer.write(&l[from..], &r[from..])?;
        let _ = to_meter.send((l[from..].to_vec(), r[from..].to_vec()));
        Ok(progress(((done + n as u64) as f64 / (total + latency as u64) as f64).min(1.0)))
    }, &mut |o, l, r| {
        // (a stem: as it comes out of its bus, no limiter)
        if let Some((w, clips, meter)) = o.checked_sub(devices.len()).and_then(|k| stems.get_mut(k)) {
            *clips += w.write(l, r)?;
            meter.process(l, r);
        }
        Ok(())
    })?;
    drop(to_meter);
    let loudness = metering.join().unwrap_or_default();
    if !complete {
        return Ok(None);
    }
    let mut report = ExportReport { clipped: clipped + limiter.clips, channels, loudness,
                                    stems: Vec::new() };
    for (((w, clips, meter), p), ch) in stems.into_iter().zip(stem_parts).zip(stem_channels) {
        w.finish()?;
        report.stems.push((p.clone(), clips, meter.result(), ch));
    }
    writer.finish()?;
    Ok(Some(report))
}

/// The mix of frames [start, end) before the master limiter, as playback
/// computes it from `start` on (for the output cache: see
/// Engine::loop_prime_job)
#[allow(clippy::too_many_arguments)]
pub fn render_mix(tracks: Vec<ExportTrack>, buses: &[ExportBus], solo: Option<usize>,
                  master: &[EffectSpec], rate: u32, start: u64, end: u64, workers: usize)
                  -> Result<(Vec<f32>, Vec<f32>)> {
    let total = end.saturating_sub(start) as usize;
    let (mut out_l, mut out_r) = (Vec::with_capacity(total), Vec::with_capacity(total));
    mix(tracks, buses, solo, master, rate, start, end, 0, workers, &mut |l, r, _| {
        out_l.extend_from_slice(l);
        out_r.extend_from_slice(r);
        Ok(true)
    }, &mut |_, _, _| Ok(()))?;
    Ok((out_l, out_r))
}

/// Run every track's chain over frames [start, end), then `extra` frames
/// of silence, and the mix track's chain (`master`) over their sum,
/// handing the result (before the limiter) to `sink` chunk by chunk, with
/// the number of frames handed before.  `sink` returns false to stop:
/// then so does this (false).  The mix track's latency (its plugins'
/// lookahead) is compensated as playback does: its first frames out are
/// dropped, and as many more mixed at the end.
///
/// The tracks and buses of the chunks under way (AHEAD at most) are shared
/// out among `workers` threads one at a time, the costliest first (by
/// their time on the chunk before), each bus after what feeds it (see
/// Jobs); the sums, the mix track's chain and `sink` run on this thread,
/// one chunk after the other as they are done.
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn mix(tracks: Vec<ExportTrack>, buses: &[ExportBus], solo: Option<usize>,
       master: &[EffectSpec], rate: u32, start: u64, end: u64, extra: u64, workers: usize,
       sink: &mut dyn FnMut(&mut [f32], &mut [f32], u64) -> Result<bool>,
       outs: &mut dyn FnMut(usize, &[f32], &[f32]) -> Result<()>) -> Result<bool> {
    // (the caller's thread runs the mix track: its mode put back after)
    let _ftz = crate::dsp::NoDenormals::new();
    let mut routing = routing_of(&tracks, buses, master, rate)?.0;
    let mut master = Chain::new(master, 2, rate);
    let mut master_bufs = new_buffers();
    let total = end.saturating_sub(start);
    let ntracks = tracks.len();
    let mut track_chains: Vec<Chain> = tracks.iter()
        .map(|t| {
            let mut c = Chain::new(&t.effects, t.source.channels(), rate);
            c.window = t.source.window();
            c
        })
        .collect();
    let bus_ch = {
        let ts: Vec<_> = tracks.iter().map(|t| (t.source.channels(), &t.effects[..])).collect();
        let bs: Vec<_> = buses.iter().map(|b| &b.effects[..]).collect();
        crate::routing::bus_channels(&routing, &ts, &bs)
    };
    let mut bus_chains: Vec<Chain> = buses.iter().zip(&bus_ch)
        .map(|(b, &ch)| Chain::new(&b.effects, ch, rate)).collect();
    // Each one's lead, start and join, as playback has them
    // (Mixer::follow_latency), the latencies known now
    {
        let chain = |node: usize| {
            if node < ntracks { &track_chains[node] } else { &bus_chains[node - ntracks] }
        };
        let latency = |node: usize| chain(node).compensated();
        let before = |node: usize, fx: usize| {
            if node == MASTER { &master } else { chain(node) }.compensated_before(fx)
        };
        routing.time(&latency, &before);
    }
    // (each one's parameters moved, the mix track's last)
    for (chain, moved) in track_chains.iter_mut().chain(&mut bus_chains).chain([&mut master])
        .zip(&mut routing.moved) {
        chain.set_moved(moved);
    }
    // (the delay lines hold a chunk plus the longest delay read from
    // them: a send's can exceed its node's lead by the latency after it)
    let longest = routing.lead.iter().chain(&routing.out_delay).chain(&routing.send_delay)
        .copied().chain(routing.moves.iter().map(|m| m.delay)).max().unwrap_or(0);
    let capacity = longest + CHUNK + MAX_FRAMES + 1;
    let joined = |node: usize| routing.joined(node, start, None);
    let nodes = ntracks + buses.len();
    let solo = solo.filter(|&s| s == SOLO_NOTHING || s < nodes);
    let muted: Vec<bool> = tracks.iter().map(|t| t.mute).chain(buses.iter().map(|b| b.mute))
        .collect();
    // (a first guess at each one's cost: its effects)
    let cost = tracks.iter().map(|t| t.effects.len()).chain(buses.iter().map(|b| b.effects.len()))
        .map(|n| Duration::from_nanos(n as u64)).collect();
    // (the last frames come out of the mix track its latency later: what
    // moves it is then to be real still, not the silence after the end)
    let held = if routing.movers[nodes].is_empty() { 0 } else { master.compensated() as u64 };
    let bus_work: Vec<Mutex<BusWork>> = buses.iter().enumerate()
        .map(|(b, _)| {
            let chain = std::mem::replace(&mut bus_chains[b], Chain::new(&[], 2, rate));
            let node = ntracks + b;
            let into = joined(node) + (routing.lead[node]
                                       + chain.compensated()) as i64;
            Mutex::new(BusWork { chain, bufs: new_buffers(),
                                 base: offset_in(None, start, into), in_done: 0,
                                 rings: Rings::new(&routing, node, capacity, solo == Some(node)) })
        })
        .collect();
    let work: Vec<Mutex<Work>> = tracks
        .into_iter()
        .enumerate()
        .map(|(t, track)| {
            let chain = std::mem::replace(&mut track_chains[t], Chain::new(&[], 1, rate));
            let ahead = (routing.lead[t] + chain.compensated()) as u64;
            let read = offset_in(None, start, joined(t) + ahead as i64);
            // (moved: it joined for its latency's worth, as a bus, instead
            // of being primed: see Routing::time)
            let ahead_known = routing.waits[t].then(|| chain.compensated());
            Mutex::new(Work { track, chain, bufs: new_buffers(), ahead: ahead_known,
                              read, limit: end + ahead + held, moved: false,
                              rings: Rings::new(&routing, t, capacity, solo == Some(t)) })
        })
        .collect();
    // (all at once: over a network each seek waits for a few round trips)
    std::thread::scope(|scope| -> Result<()> {
        let seeking: Vec<_> = work.iter()
            .map(|w| scope.spawn(move || {
                let mut w = lock(w);
                // (its priming reads its latency before its input)
                let primed = if w.ahead.is_none() { w.chain.compensated() as u64 } else { 0 };
                let from = w.read.saturating_sub(primed);
                w.track.source.seek(from)
            }))
            .collect();
        for h in seeking {
            h.join().unwrap_or_else(|_| Err(Error("seeking a track failed (panic)".into())))?;
        }
        Ok(())
    })?;
    // The pre-roll, as playback's (Mixer::prime_tracks): from the
    // earliest join to the start, each node joining at its own, the same
    // steps; nothing mixed
    let gave = (0..AHEAD).map(|_| (0..nodes).map(|_| RwLock::default()).collect()).collect();
    let graph = ExportGraph { work, buses: bus_work, muted, routing: &routing, gave,
                              pool: Pool::default() };
    {
        let mut at = (0..nodes).map(joined).min().unwrap_or(0);
        while at < 0 {
            let next = preroll_step(&routing, start, None, at);
            let n = (next - at) as usize;
            let free = (0..ntracks).filter(|&t| !routing.waits[t]);
            for node in free.chain(routing.order.iter().copied()) {
                if joined(node) <= at {
                    graph.process(0, node, n)?;
                }
            }
            graph.recycle(0);
            at = next;
        }
    }
    let jobs = Jobs::new(&routing, cost);
    std::thread::scope(|scope| -> Result<bool> {
        let (jobs, graph) = (&jobs, &graph);
        let _stop = Stop(jobs);
        for _ in 0..workers.clamp(1, nodes.max(1)) {
            scope.spawn(move || {
                let _ftz = crate::dsp::NoDenormals::new();
                let _stop = Stop(jobs);
                while let Some((chunk, node, n)) = jobs.take() {
                    let began = Instant::now();
                    let result = graph.process(chunk, node, n);
                    jobs.finish(chunk, node, result.map(|()| began.elapsed()));
                }
            });
        }
        let (mut mix_l, mut mix_r) = (vec![0f32; CHUNK], vec![0f32; CHUNK]);
        // Frames given to the workers, summed, and run through the mix track
        let (mut given, mut done, mut mixed) = (0u64, 0u64, 0u64);
        // The mix track's latency, known once it ran (plugins report it
        // then), and the frames handed
        let mut latency: Option<u64> = None;
        let mut handed = 0u64;
        let mut under = 0;
        // What moves the mix track's parameters, a chunk's worth each
        let movers = &routing.movers[nodes];
        let mut master_moves = vec![vec![0f32; CHUNK]; master.moved_mut().len()];
        loop {
            // As many chunks as may be under way: all of them but for the
            // latency's, not known before the mix track's first chunk
            while under < AHEAD {
                let n = match latency {
                    Some(l) => (total + extra + l).saturating_sub(given).min(CHUNK as u64),
                    None if given == 0 => (total + extra).min(CHUNK as u64),
                    None if given + CHUNK as u64 <= total + extra => CHUNK as u64,
                    None => 0,
                };
                if n == 0 {
                    break;
                }
                jobs.open(n as usize);
                given += n;
                under += 1;
            }
            if under == 0 {
                return Ok(true);
            }
            let Some((chunk, n)) = jobs.first_done()? else {
                // (a worker panicked: so does the scope, once they ended)
                return Ok(false);
            };
            // The outputs of their own (the stems), of the export's frames
            let k = total.saturating_sub(done).min(n as u64) as usize;
            if k > 0 {
                for (o, node) in routing.outs.iter().enumerate() {
                    mix_l[..n].fill(0.0);
                    mix_r[..n].fill(0.0);
                    if let Some(node) = *node {
                        graph.add_input(chunk, Input::Out(node), &mut mix_l[..n], &mut mix_r[..n]);
                    }
                    outs(o, &mix_l[..k], &mix_r[..k])?;
                }
            }
            // The sum: the tracks, then the buses, going to the mix track;
            // or soloing, the soloed one alone, its lead late (see
            // Graph::gave)
            mix_l[..n].fill(0.0);
            mix_r[..n].fill(0.0);
            match solo {
                Some(SOLO_NOTHING) => {}
                Some(s) => add(&read(&graph.gave[chunk % AHEAD][s]).solo, &mut mix_l[..n],
                               &mut mix_r[..n]),
                None => {
                    for &node in &routing.top {
                        graph.add_input(chunk, Input::Out(node), &mut mix_l[..n],
                                        &mut mix_r[..n]);
                    }
                }
            }
            for (slot, m) in master_moves.iter_mut().enumerate() {
                m[..n].fill(0.0);
                graph.add_moves(chunk, movers, slot, &mut m[..n]);
            }
            done += n as u64;
            // (room for one more chunk, for the workers to go on with
            // meanwhile)
            graph.recycle(chunk);
            jobs.close();
            under -= 1;
            if let Some(l) = latency {
                let more = (total + extra + l).saturating_sub(given).min(CHUNK as u64);
                if more > 0 {
                    jobs.open(more as usize);
                    given += more;
                    under += 1;
                }
            }
            // The mix track over it
            let mut at = 0;
            while at < n {
                let b = (n - at).min(MAX_FRAMES);
                master_bufs[0][..b].copy_from_slice(&mix_l[at..at + b]);
                master_bufs[1][..b].copy_from_slice(&mix_r[at..at + b]);
                for (m, by) in master.moved_mut().iter_mut().zip(&master_moves) {
                    m.buf[..b].copy_from_slice(&by[at..at + b]);
                }
                let ch = master.process(&mut master_bufs, &[(start + mixed + at as u64, b)]);
                mix_l[at..at + b].copy_from_slice(&master_bufs[0][..b]);
                mix_r[at..at + b].copy_from_slice(&master_bufs[ch.min(2) - 1][..b]);
                if latency.is_none() {
                    latency = Some(master.compensated() as u64);
                }
                at += b;
            }
            // (what the mix track held at first: not part of the mix)
            let skip = latency.unwrap_or(0).saturating_sub(mixed).min(n as u64) as usize;
            if skip < n {
                if !sink(&mut mix_l[skip..n], &mut mix_r[skip..n], handed)? {
                    return Ok(false);
                }
                handed += (n - skip) as u64;
            }
            mixed += n as u64;
        }
    })
}

/// The tracks and buses of an export, and what they give
struct ExportGraph<'a> {
    work: Vec<Mutex<Work>>,
    buses: Vec<Mutex<BusWork>>,
    /// The nodes muted
    muted: Vec<bool>,
    routing: &'a Routing,
    /// What each node gave, for each chunk under way (its number modulo
    /// AHEAD): written by the node, then read by the buses it feeds and
    /// for the sums, then given back (recycle)
    gave: Vec<Vec<RwLock<Gave>>>,
    pool: Pool,
}

/// Add what a node gave to l and r (as long as the chunk)
fn add(sound: &Option<Sound>, l: &mut [f32], r: &mut [f32]) {
    if let Some(s) = sound {
        // (slices of one length: no bounds checks, vectorized)
        let n = l.len();
        for (m, x) in l.iter_mut().zip(&s[0][..n]) {
            *m += x;
        }
        for (m, x) in r.iter_mut().zip(&s[1][..n]) {
            *m += x;
        }
    }
}

impl ExportGraph<'_> {
    /// A node's next n frames, its part of a chunk
    fn process(&self, chunk: usize, node: usize, n: usize) -> Result<()> {
        let gave = match node.checked_sub(self.work.len()) {
            None => {
                let moves = self.moves_into(chunk, node, n);
                process_track(&mut lock(&self.work[node]), n, &self.pool, self.routing, &moves)?
            }
            Some(b) => self.process_bus(chunk, b, n),
        };
        *self.gave[chunk % AHEAD][node].write().unwrap_or_else(|e| e.into_inner()) = gave;
        Ok(())
    }

    /// What the nodes gave of a chunk is not needed any more
    fn recycle(&self, chunk: usize) {
        for gave in &self.gave[chunk % AHEAD] {
            let gave = std::mem::take(&mut *gave.write().unwrap_or_else(|e| e.into_inner()));
            for sound in gave.sends.into_iter().chain(gave.moves).chain([gave.out, gave.solo]) {
                self.pool.give(sound);
            }
        }
    }

    /// Add what an input gives of a chunk (nothing from a muted node) to l
    /// and r, as Graph::add_input: false if it gives only silence
    fn add_input(&self, chunk: usize, input: Input, l: &mut [f32], r: &mut [f32]) -> bool {
        let rt = self.routing;
        let (node, send) = match input {
            Input::Out(m) => (m, None),
            Input::Send(k) => (rt.sends[k].node, Some(k)),
        };
        if self.muted[node] {
            return false;
        }
        let gave = read(&self.gave[chunk % AHEAD][node]);
        let sound = match send {
            None => &gave.out,
            // (nothing there before the node joined: see the pre-roll)
            Some(k) => match rt.node_sends[node].iter().position(|&x| x == k)
                .and_then(|i| gave.sends.get(i)) {
                Some(sound) => sound,
                None => return false,
            },
        };
        add(sound, l, r);
        sound.is_some()
    }

    /// Add all that moves a node's parameter (`slot`), over a chunk, to `to`
    fn add_moves(&self, chunk: usize, movers: &[usize], slot: usize, to: &mut [f32]) {
        let together = movers.iter().any(|&k| self.routing.moves[k].together != 0);
        let mut room = if together { vec![0.0; to.len()] } else { Vec::new() };
        crate::routing::sum_moves(self.routing, movers, slot, to, &mut room,
                                  |k, to, most| self.add_move(chunk, k, to, most));
    }

    /// Add what move k gives of a chunk to `to` (nothing from a muted node);
    /// `most`: keep the largest instead
    fn add_move(&self, chunk: usize, k: usize, to: &mut [f32], most: bool) {
        let node = self.routing.followers[self.routing.moves[k].from].node;
        if self.muted[node] {
            return;
        }
        let gave = read(&self.gave[chunk % AHEAD][node]);
        // (nothing there before the node joined)
        let at = self.routing.node_moves(node).position(|m| m == k);
        if let Some(Some(by)) = at.and_then(|i| gave.moves.get(i)) {
            for (o, v) in to.iter_mut().zip(&by[0]) {
                if most {
                    crate::routing::largest(o, *v);
                } else {
                    *o += v;
                }
            }
        }
    }

    /// A node's movements over a chunk, one per parameter moved: None, not
    /// moved
    fn moves_into(&self, chunk: usize, node: usize, n: usize) -> Vec<Option<Vec<f32>>> {
        let rt = self.routing;
        let movers = &rt.movers[node];
        let slots = movers.iter().map(|&k| rt.moves[k].slot + 1).max().unwrap_or(0);
        let mut moves: Vec<Option<Vec<f32>>> = (0..slots).map(|slot| {
            let mut to = vec![0.0; n];
            self.add_moves(chunk, movers, slot, &mut to);
            Some(to)
        }).collect();
        for m in &mut moves {
            if m.as_ref().is_some_and(|m| silent(m)) {
                *m = None;
            }
        }
        moves
    }

    /// Bus b's next n frames out: what feeds it summed (see add_input), run
    /// through its chain (by blocks, as when playing)
    fn process_bus(&self, chunk: usize, b: usize, n: usize) -> Gave {
        let mut bus = lock(&self.buses[b]);
        let bus = &mut *bus;
        let mut sum = self.pool.take();
        let [sum_l, sum_r] = &mut *sum;
        let (sum_l, sum_r) = (&mut sum_l[..n], &mut sum_r[..n]);
        sum_l.fill(0.0);
        sum_r.fill(0.0);
        let mut fed = false;
        for &input in &self.routing.inputs[b] {
            fed |= self.add_input(chunk, input, sum_l, sum_r);
        }
        let moves = self.moves_into(chunk, self.work.len() + b, n);
        let mut at = 0;
        let mut silence = true;
        while at < n {
            let k = (n - at).min(MAX_FRAMES);
            let segs = [(bus.base + bus.in_done, k)];
            let silent_in = !fed || silent(&sum_l[at..at + k]) && silent(&sum_r[at..at + k]);
            bus.in_done += k as u64;
            moving(&mut bus.chain, &moves, at, k);
            if silent_in && bus.chain.rests(&segs, bus.chain.is_moved(k)) {
                // (its effects at rest: silence, already there)
                bus.rings.silent(k);
                at += k;
                continue;
            }
            bus.bufs[0][..k].copy_from_slice(&sum_l[at..at + k]);
            bus.bufs[1][..k].copy_from_slice(&sum_r[at..at + k]);
            let ch = bus.chain.process(&mut bus.bufs, &segs);
            bus.chain.rest(silent_in, &bus.bufs, ch, k);
            silence &= bus.chain.gave_silence();
            bus.rings.sending(&bus.chain, k, self.routing);
            sum_l[at..at + k].copy_from_slice(&bus.bufs[0][..k]);
            sum_r[at..at + k].copy_from_slice(&bus.bufs[ch.min(2) - 1][..k]);
            at += k;
        }
        let mut out = Some(sum);
        if silence {
            self.pool.give(out.take());
        }
        bus.rings.gave(out, n, &self.pool)
    }
}

/// A chain's movements for its next k frames, `at` in a chunk's (see
/// ExportGraph::moves_into)
fn moving(chain: &mut Chain, moves: &[Option<Vec<f32>>], at: usize, k: usize) {
    for (m, by) in chain.moved_mut().iter_mut().zip(moves) {
        match by {
            Some(by) => m.buf[..k].copy_from_slice(&by[at..at + k]),
            None => m.buf[..k].fill(0.0),
        }
    }
}

fn read<T>(w: &RwLock<T>) -> std::sync::RwLockReadGuard<'_, T> {
    w.read().unwrap_or_else(|e| e.into_inner())
}

fn lock<T>(w: &Mutex<T>) -> MutexGuard<'_, T> {
    w.lock().unwrap_or_else(|e| e.into_inner())
}

/// The next n frames out of a track (from `start` on): decoded (silence once past the end of the export, its lead
/// added: see Work::lead), run through its effects.  A track whose
/// effects delay the sound reads that far ahead, as when playing
/// (Mixer::render): before its first frames, its chain is given the
/// frames from the start, what comes out dropped; its input then goes on
/// from there, and comes out as the frames from the start.
fn process_track(w: &mut Work, n: usize, pool: &Pool, routing: &Routing,
                 moves: &[Option<Vec<f32>>]) -> Result<Gave> {
    let channels = w.track.source.channels();
    match w.ahead {
        Some(_) => {}
        None => {
            let a = w.chain.compensated();
            w.ahead = Some(a);
            // (before the project's start: silence, as playback gives it,
            // at position 0 for the automation: see TrackState::prime)
            let silent = a.saturating_sub(w.read as usize);
            let from = w.read.saturating_sub(a as u64);
            let mut at = 0;
            while at < a {
                let mut k = (a - at).min(MAX_FRAMES);
                if at < silent {
                    k = k.min(silent - at);
                    for b in w.bufs.iter_mut() {
                        b[..k].fill(0.0);
                    }
                    w.chain.process(&mut w.bufs, &[(0, k)]);
                    at += k;
                    continue;
                }
                let mut got = 0;
                while got < k {
                    let mut bufs: Vec<&mut [f32]> =
                        w.bufs.iter_mut().take(channels).map(|b| &mut b[got..k]).collect();
                    match w.track.source.read(&mut bufs)? {
                        0 => break,
                        r => got += r,
                    }
                }
                for b in w.bufs.iter_mut().take(channels) {
                    b[got..k].fill(0.0);
                }
                w.chain.process(&mut w.bufs, &[(from + (at - silent) as u64, k)]);
                at += k;
            }
        }
    }
    let frame = w.read;
    let real = w.limit.saturating_sub(frame).min(n as u64) as usize;
    w.read += n as u64;
    let segs = [(frame, n)];
    // (outside its window: silence, known without reading it)
    let outside = w.track.source.window()
        .is_some_and(|(from, to)| frame + n as u64 <= from || frame >= to);
    let moved = moves.iter().any(|m| m.is_some());
    if outside && (w.chain.quiet(&segs) || w.chain.rests(&segs, moved)) {
        w.moved = true;
        w.rings.silent(n);
        return Ok(w.rings.gave(None, n, pool));
    }
    if std::mem::take(&mut w.moved) {
        w.track.source.seek(frame)?;
    }
    let mut sound = pool.take();
    let mut got = 0;
    while got < real {
        let mut bufs: Vec<&mut [f32]> = sound.iter_mut().take(channels).map(|b| &mut b[got..real]).collect();
        match w.track.source.read(&mut bufs)? {
            0 => break,
            k => got += k,
        }
    }
    for b in sound.iter_mut().take(channels) {
        b[got..n].fill(0.0);
    }
    // (its input silent: past its end, or the file's own silence)
    let silent_in = sound.iter().take(channels).all(|b| silent(&b[..n]));
    if silent_in && w.chain.rests(&segs, moved) {
        // (its effects at rest on silence: silence, not processed)
        pool.give(Some(sound));
        w.rings.silent(n);
        return Ok(w.rings.gave(None, n, pool));
    }
    // Same block size as playback
    let mut at = 0;
    let mut silence = true;
    while at < n {
        let k = (n - at).min(MAX_FRAMES);
        for (c, inp) in sound.iter().take(channels).enumerate() {
            w.bufs[c][..k].copy_from_slice(&inp[at..at + k]);
        }
        moving(&mut w.chain, moves, at, k);
        let ch = w.chain.process(&mut w.bufs, &[(frame + at as u64, k)]);
        w.chain.rest(silent_in, &w.bufs, ch, k);
        silence &= w.chain.gave_silence();
        w.rings.sending(&w.chain, k, routing);
        sound[0][at..at + k].copy_from_slice(&w.bufs[0][..k]);
        sound[1][at..at + k].copy_from_slice(&w.bufs[ch.min(2) - 1][..k]);
        at += k;
    }
    let mut out = Some(sound);
    if silence {
        pool.give(out.take());
    }
    Ok(w.rings.gave(out, n, pool))
}
