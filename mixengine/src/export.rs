// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Export: the mix rendered offline to a file (FLAC, WAV, MP3: encode.rs)
//!
//! Uses the same effect chains, run on the same block size with envelopes
//! evaluated at the same frames, the same summing order and the same
//! master limiter as playback, so the file holds exactly what plays (apart
//! from playback's fades).  Tracks are processed in parallel, chunk by
//! chunk, while the mix track runs over the chunk before; then the buses,
//! each after those feeding it; the sums are done in the same order.

use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};

use crate::dsp::Limiter;
use crate::engine::Output;
use crate::effects::{self, Buffers, Chain, EffectSpec, MAX_FRAMES, new_buffers};
use crate::bail;
use crate::error::{Error, Result};
use crate::loudness::{Loudness, Meter};
use crate::mixer::{MASTER, offset_in, preroll_step, SOLO_NOTHING};
use crate::routing::{Dest, Input, Ring, Routing, SendRoute, sends_of};
use crate::source::Source;

const CHUNK: usize = 65536;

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

/// The routing of an export's tracks and buses (checked)
fn routing_of(tracks: &[ExportTrack], buses: &[ExportBus]) -> Result<(Routing, Outs)> {
    let sends = sends_of(tracks.iter().map(|t| &t.effects[..])
                       .chain(buses.iter().map(|b| &b.effects[..])));
    let mut outs = outs_of(tracks.iter().map(|t| &t.output).chain(buses.iter().map(|b| &b.output)))?;
    let bus_out = outs.dests.split_off(tracks.len());
    let routing = Routing::new(std::mem::take(&mut outs.dests), bus_out, sends).map_err(Error)?;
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
    for &b in &rt.order {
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
    input: Vec<Vec<f32>>,
    out_l: Vec<f32>,
    out_r: Vec<f32>,
    error: Option<Error>,
    /// Its time on the last chunk
    cost: Duration,
    /// How far ahead it reads: its effects' latency (see process_track),
    /// None before its first chunk
    ahead: Option<usize>,
    /// Where its next input is (from its start plus its latency, see
    /// Routing::time: as playback has it; its priming reads the latency
    /// before, silence before the project's start), and where what it
    /// plays ends (the end of the export, its lead and latency added:
    /// silence after, as the mix track's extra frames are)
    read: u64,
    limit: u64,
    /// Its delay lines: its output's, if it has sends, and its sends' (the
    /// send's index among the routing's, its effect)
    rings: Rings,
}

/// A node's delay lines (see Routing::time), filled as it gives out
#[derive(Default)]
struct Rings {
    out: Option<Ring>,
    sends: Vec<(usize, usize, Ring)>,
}

impl Rings {
    fn new(routing: &Routing, node: usize, capacity: usize) -> Self {
        let sends: Vec<_> = routing.node_sends[node].iter()
            .map(|&k| (k, routing.sends[k].fx, Ring::new(capacity))).collect();
        Rings { out: if sends.is_empty() { None } else { Some(Ring::new(capacity)) }, sends }
    }

    /// Its sends gave silence for k frames (its track not processed)
    fn silent(&mut self, k: usize) {
        let zero = [0f32; MAX_FRAMES];
        for (_, _, ring) in self.sends.iter_mut() {
            ring.push(&zero[..k], &zero[..k]);
        }
    }

    /// Note what a chain's sends gave in the k frames it just processed
    fn sending(&mut self, chain: &Chain, k: usize) {
        for (_, fx, ring) in self.sends.iter_mut() {
            match chain.send(*fx) {
                Some((bufs, ch)) => ring.push(&bufs[0][..k], &bufs[ch.min(2) - 1][..k]),
                None => {
                    let zero = [0f32; MAX_FRAMES];
                    ring.push(&zero[..k], &zero[..k]);
                }
            }
        }
    }
}

/// A bus being exported: what feeds it summed, through its chain
struct BusWork {
    chain: Chain,
    bufs: Buffers,
    out_l: Vec<f32>,
    out_r: Vec<f32>,
    mute: bool,
    /// The position of its first frame in (from its join: see Routing),
    /// and the frames given to its chain so far
    base: u64,
    in_done: u64,
    rings: Rings,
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
    let stems = routing_of(&tracks, buses)?.1.stems;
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
    let (routing, outs) = routing_of(&tracks, buses)?;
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
/// The tracks of a chunk are shared out among `workers` threads one at a
/// time, the costliest first (by their time on the chunk before), so
/// that one costly track does not hold the others up behind it; and the
/// mix track's chain and `sink` run on this thread over one chunk while
/// the workers process the next.
#[allow(clippy::too_many_arguments, clippy::type_complexity)]
fn mix(tracks: Vec<ExportTrack>, buses: &[ExportBus], solo: Option<usize>,
       master: &[EffectSpec], rate: u32, start: u64, end: u64, extra: u64, workers: usize,
       sink: &mut dyn FnMut(&mut [f32], &mut [f32], u64) -> Result<bool>,
       outs: &mut dyn FnMut(usize, &[f32], &[f32]) -> Result<()>) -> Result<bool> {
    // (the caller's thread runs the mix track and the buses: its mode put
    // back after)
    let _ftz = crate::dsp::NoDenormals::new();
    let mut master = Chain::new(master, 2, rate);
    let mut master_bufs = new_buffers();
    let total = end.saturating_sub(start);
    let mut routing = routing_of(&tracks, buses)?.0;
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
        let before = |t: &SendRoute| {
            chain(t.node).compensated_before(t.fx)
        };
        routing.time(&latency, &before);
    }
    // (the delay lines hold a chunk plus the longest delay read from
    // them: a send's can exceed its node's lead by the latency after it)
    let longest = routing.lead.iter().chain(&routing.out_delay).chain(&routing.send_delay)
        .max().copied().unwrap_or(0);
    let capacity = longest + CHUNK + MAX_FRAMES + 1;
    let joined = |node: usize| routing.joined(node, start, None);
    let mut bus_work: Vec<BusWork> = buses.iter().enumerate()
        .map(|(b, spec)| {
            let chain = std::mem::replace(&mut bus_chains[b], Chain::new(&[], 2, rate));
            let node = ntracks + b;
            let into = joined(node) + (routing.lead[node]
                                       + chain.compensated()) as i64;
            BusWork { chain, bufs: new_buffers(), out_l: vec![0.0; CHUNK],
                      out_r: vec![0.0; CHUNK], mute: spec.mute,
                      base: offset_in(None, start, into), in_done: 0,
                      rings: Rings::new(&routing, node, capacity) }
        })
        .collect();
    let work: Vec<Mutex<Work>> = tracks
        .into_iter()
        .enumerate()
        .map(|(t, track)| {
            let ch = track.source.channels();
            // (a first guess at its cost: its effects)
            let cost = Duration::from_nanos(track.effects.len() as u64);
            let chain = std::mem::replace(&mut track_chains[t], Chain::new(&[], 1, rate));
            let ahead = (routing.lead[t] + chain.compensated()) as u64;
            let read = offset_in(None, start, joined(t) + ahead as i64);
            Mutex::new(Work { track, chain, bufs: new_buffers(),
                              input: vec![vec![0.0; CHUNK]; ch], out_l: vec![0.0; CHUNK],
                              out_r: vec![0.0; CHUNK], error: None, cost, ahead: None,
                              read, limit: end + ahead,
                              rings: Rings::new(&routing, t, capacity) })
        })
        .collect();
    // (all at once: over a network each seek waits for a few round trips)
    std::thread::scope(|scope| -> Result<()> {
        let seeking: Vec<_> = work.iter()
            .map(|w| scope.spawn(move || {
                let mut w = lock(w);
                // (its priming reads its latency before its input)
                let from = w.read.saturating_sub(w.chain.compensated() as u64);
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
    let solo = solo.filter(|&s| s == SOLO_NOTHING || s < work.len() + bus_work.len());
    let mut solo_ring = Ring::new(capacity);
    {
        let mut graph = ExportGraph { work: &work, buses: &mut bus_work, routing: &routing,
                                      solo, solo_ring: &mut solo_ring };
        let nodes = routing.lead.len();
        let mut at = (0..nodes).map(joined).min().unwrap_or(0);
        while at < 0 {
            let next = preroll_step(&routing, start, None, at);
            let n = (next - at) as usize;
            for (t, w) in work.iter().enumerate() {
                if joined(t) <= at {
                    process_track(&mut lock(w), n);
                    graph.note_solo(t, n);
                }
            }
            for &b in &routing.order {
                if joined(ntracks + b) <= at {
                    graph.process_bus(b, n);
                }
            }
            at = next;
        }
    }
    if let Some(e) = work.iter().find_map(|w| lock(w).error.take()) {
        return Err(e);
    }
    let workers = workers.clamp(1, work.len().max(1));
    let (mut mix_l, mut mix_r) = (vec![0f32; CHUNK], vec![0f32; CHUNK]);
    let (mut out_l, mut out_r) = (vec![0f32; CHUNK], vec![0f32; CHUNK]);
    // Frames processed by the tracks, and by the mix track
    let (mut done, mut mixed) = (0u64, 0u64);
    // The mix track's latency, known once it ran (plugins report it
    // then), and the frames handed
    let mut latency: Option<u64> = None;
    let mut handed = 0u64;
    // Frames of the chunk summed in mix_l/mix_r, waiting for the mix track
    let mut pending = 0;
    loop {
        // The next chunk of the tracks: all of them but for the
        // latency's, not known before the mix track's first chunk
        let length = total + extra + latency.unwrap_or(0);
        let n = if latency.is_none() && pending > 0 {
            0
        } else {
            (length.saturating_sub(done)).min(CHUNK as u64) as usize
        };
        if n == 0 && pending == 0 {
            break;
        }
        let mut stop = false;
        let mut order: Vec<usize> = (0..work.len()).collect();
        order.sort_by_key(|&i| std::cmp::Reverse(lock(&work[i]).cost));
        let next = AtomicUsize::new(0);
        std::thread::scope(|scope| -> Result<()> {
            if n > 0 {
                let (order, next, work) = (&order, &next, &work);
                for _ in 0..workers {
                    scope.spawn(move || {
                        let _ftz = crate::dsp::NoDenormals::new();
                        while let Some(&i) = order.get(next.fetch_add(1, Ordering::Relaxed)) {
                            process_track(&mut lock(&work[i]), n);
                        }
                    });
                }
            }
            // Meanwhile, the mix track over the chunk before
            if pending > 0 {
                let k = pending;
                let mut at = 0;
                while at < k {
                    let b = (k - at).min(MAX_FRAMES);
                    master_bufs[0][..b].copy_from_slice(&mix_l[at..at + b]);
                    master_bufs[1][..b].copy_from_slice(&mix_r[at..at + b]);
                    let ch = master.process(&mut master_bufs, &[(start + mixed + at as u64, b)]);
                    mix_l[at..at + b].copy_from_slice(&master_bufs[0][..b]);
                    mix_r[at..at + b].copy_from_slice(&master_bufs[ch.min(2) - 1][..b]);
                    if latency.is_none() {
                        latency = Some(master.compensated() as u64);
                    }
                    at += b;
                }
                // (what the mix track held at first: not part of the mix)
                let skip = latency.unwrap_or(0).saturating_sub(mixed).min(k as u64) as usize;
                if skip < k {
                    if !sink(&mut mix_l[skip..k], &mut mix_r[skip..k], handed)? {
                        stop = true;
                    }
                    handed += (k - skip) as u64;
                }
                mixed += k as u64;
            }
            Ok(())
        })?;
        if stop {
            return Ok(false);
        }
        pending = 0;
        if n == 0 {
            continue;
        }
        if let Some(e) = work.iter().find_map(|w| lock(w).error.take()) {
            return Err(e);
        }
        // The buses, each after those feeding it
        let mut graph = ExportGraph { work: &work, buses: &mut bus_work, routing: &routing,
                                      solo, solo_ring: &mut solo_ring };
        for t in 0..ntracks {
            graph.note_solo(t, n);
        }
        for &b in &routing.order {
            graph.process_bus(b, n);
        }
        // The outputs of their own (the stems), of the export's frames
        let k = total.saturating_sub(done).min(n as u64) as usize;
        if k > 0 {
            for (o, node) in routing.outs.iter().enumerate() {
                // (the chunk's n frames, of which the first k are the
                // export's: a node read from its delay line gives its
                // last frames)
                out_l[..n].fill(0.0);
                out_r[..n].fill(0.0);
                if let Some(node) = *node {
                    graph.add_input(Input::Out(node), n, &mut out_l[..n], &mut out_r[..n]);
                }
                outs(o, &out_l[..k], &out_r[..k])?;
            }
        }
        // The sum: the tracks, then the buses, going to the mix track; or
        // soloing, the soloed one alone, its lead late (see Graph::gave)
        mix_l[..n].fill(0.0);
        mix_r[..n].fill(0.0);
        match solo {
            Some(SOLO_NOTHING) => {}
            Some(s) => solo_ring.add_delayed(routing.lead[s], n, &mut mix_l[..n],
                                             &mut mix_r[..n]),
            None => {
                for &node in &routing.top {
                    graph.add_input(Input::Out(node), n, &mut mix_l[..n], &mut mix_r[..n]);
                }
            }
        }
        pending = n;
        done += n as u64;
    }
    Ok(true)
}

/// The tracks and buses of an export, for the buses: on the caller's
/// thread, the tracks' frames of a chunk being done
struct ExportGraph<'a> {
    work: &'a [Mutex<Work>],
    buses: &'a mut [BusWork],
    routing: &'a Routing,
    /// The node soloed, and its output noted (see Graph::gave)
    solo: Option<usize>,
    solo_ring: &'a mut Ring,
}

impl ExportGraph<'_> {
    /// Note the soloed node's last n frames out
    fn note_solo(&mut self, node: usize, n: usize) {
        if self.solo != Some(node) {
            return;
        }
        match node.checked_sub(self.work.len()) {
            None => {
                let w = lock(&self.work[node]);
                self.solo_ring.push(&w.out_l[..n], &w.out_r[..n]);
            }
            Some(b) => {
                let bus = &self.buses[b];
                self.solo_ring.push(&bus.out_l[..n], &bus.out_r[..n]);
            }
        }
    }

    /// Add what an input gives (its last n frames out, as late as its
    /// delay; nothing from a muted node) to l and r, as Graph::add_input
    fn add_input(&self, input: Input, n: usize, l: &mut [f32], r: &mut [f32]) {
        let rt = self.routing;
        let tracks = self.work.len();
        let (node, send) = match input {
            Input::Out(m) => (m, None),
            Input::Send(k) => (rt.sends[k].node, Some(k)),
        };
        let add = |rings: &Rings, out_l: &[f32], out_r: &[f32], l: &mut [f32], r: &mut [f32]| {
            match send {
                Some(k) => {
                    if let Some((_, _, ring)) = rings.sends.iter().find(|t| t.0 == k) {
                        ring.add_delayed(rt.send_delay[k], n, l, r);
                    }
                }
                None => match &rings.out {
                    Some(ring) => ring.add_delayed(rt.out_delay[node], n, l, r),
                    None => {
                        // (slices of one length: no bounds checks, vectorized)
                        for (m, x) in l[..n].iter_mut().zip(&out_l[..n]) {
                            *m += x;
                        }
                        for (m, x) in r[..n].iter_mut().zip(&out_r[..n]) {
                            *m += x;
                        }
                    }
                },
            }
        };
        match node.checked_sub(tracks) {
            None => {
                let w = lock(&self.work[node]);
                if !w.track.mute {
                    add(&w.rings, &w.out_l, &w.out_r, l, r);
                }
            }
            Some(b) => {
                let bus = &self.buses[b];
                if !bus.mute {
                    add(&bus.rings, &bus.out_l, &bus.out_r, l, r);
                }
            }
        }
    }

    /// Bus b's next n frames out: what feeds it summed (its last n frames,
    /// see add_input), run through its chain (by blocks, as when playing)
    fn process_bus(&mut self, b: usize, n: usize) {
        let mut sum_l = std::mem::take(&mut self.buses[b].out_l);
        let mut sum_r = std::mem::take(&mut self.buses[b].out_r);
        sum_l[..n].fill(0.0);
        sum_r[..n].fill(0.0);
        for &input in &self.routing.inputs[b] {
            self.add_input(input, n, &mut sum_l, &mut sum_r);
        }
        let bus = &mut self.buses[b];
        let mut at = 0;
        while at < n {
            let k = (n - at).min(MAX_FRAMES);
            bus.bufs[0][..k].copy_from_slice(&sum_l[at..at + k]);
            bus.bufs[1][..k].copy_from_slice(&sum_r[at..at + k]);
            let ch = bus.chain.process(&mut bus.bufs, &[(bus.base + bus.in_done, k)]);
            bus.rings.sending(&bus.chain, k);
            sum_l[at..at + k].copy_from_slice(&bus.bufs[0][..k]);
            sum_r[at..at + k].copy_from_slice(&bus.bufs[ch.min(2) - 1][..k]);
            bus.in_done += k as u64;
            at += k;
        }
        if let Some(ring) = bus.rings.out.as_mut() {
            ring.push(&sum_l[..n], &sum_r[..n]);
        }
        bus.out_l = sum_l;
        bus.out_r = sum_r;
        self.note_solo(self.work.len() + b, n);
    }
}

fn lock(w: &Mutex<Work>) -> std::sync::MutexGuard<'_, Work> {
    w.lock().unwrap_or_else(|e| e.into_inner())
}

/// The next n frames out of a track (from `start` on), into its own
/// buffers: decoded (silence once past the end of the export, its lead
/// added: see Work::lead), run through its effects.  A track whose
/// effects delay the sound reads that far ahead, as when playing
/// (Mixer::render): before its first frames, its chain is given the
/// frames from the start, what comes out dropped; its input then goes on
/// from there, and comes out as the frames from the start.
fn process_track(w: &mut Work, n: usize) {
    let began = Instant::now();
    let ahead = match w.ahead {
        Some(a) => a,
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
                        w.bufs.iter_mut().take(w.input.len()).map(|b| &mut b[got..k]).collect();
                    match w.track.source.read(&mut bufs) {
                        Ok(0) => break,
                        Ok(r) => got += r,
                        Err(e) => {
                            w.error = Some(e);
                            return;
                        }
                    }
                }
                for b in w.bufs.iter_mut().take(w.input.len()) {
                    b[got..k].fill(0.0);
                }
                w.chain.process(&mut w.bufs, &[(from + (at - silent) as u64, k)]);
                at += k;
            }
            a
        }
    };
    let _ = ahead;
    let frame = w.read;
    let real = w.limit.saturating_sub(frame).min(n as u64) as usize;
    w.read += n as u64;
    let mut got = 0;
    while got < real {
        let mut bufs: Vec<&mut [f32]> = w.input.iter_mut().map(|b| &mut b[got..real]).collect();
        match w.track.source.read(&mut bufs) {
            Ok(0) => break,
            Ok(k) => got += k,
            Err(e) => {
                w.error = Some(e);
                return;
            }
        }
    }
    for b in w.input.iter_mut() {
        b[got..n].fill(0.0);
    }
    // (its input silent: past its end, or the file's own silence)
    let silent_in = w.input.iter().take(w.track.source.channels())
        .all(|b| b[..n].iter().all(|&v| v == 0.0));
    if w.chain.quiet(&[(frame, n)]) || (silent_in && w.chain.rests(&[(frame, n)])) {
        // (outside its window, or its effects at rest on silence: silence,
        // not processed; its sends silent)
        w.out_l[..n].fill(0.0);
        w.out_r[..n].fill(0.0);
        let mut at = 0;
        while at < n {
            let k = (n - at).min(MAX_FRAMES);
            w.rings.silent(k);
            at += k;
        }
        if let Some(ring) = w.rings.out.as_mut() {
            ring.push(&w.out_l[..n], &w.out_r[..n]);
        }
        w.cost = began.elapsed();
        return;
    }
    // Same block size as playback
    let mut at = 0;
    while at < n {
        let k = (n - at).min(MAX_FRAMES);
        for (c, inp) in w.input.iter().enumerate() {
            w.bufs[c][..k].copy_from_slice(&inp[at..at + k]);
        }
        let ch = w.chain.process(&mut w.bufs, &[(frame + at as u64, k)]);
        w.chain.rest(silent_in, &w.bufs, ch, k);
        w.rings.sending(&w.chain, k);
        w.out_l[at..at + k].copy_from_slice(&w.bufs[0][..k]);
        w.out_r[at..at + k].copy_from_slice(&w.bufs[ch.min(2) - 1][..k]);
        at += k;
    }
    if let Some(ring) = w.rings.out.as_mut() {
        ring.push(&w.out_l[..n], &w.out_r[..n]);
    }
    w.cost = began.elapsed();
}
