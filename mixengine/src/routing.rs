// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The routing of the tracks and buses (docs/technical/ROUTING_DESIGN.md): where
//! each one goes, what each bus sums, and when each node's output is
//! computed so that every path reaches its bus in time.  Made and checked
//! on the control side, sent whole to the mixer.

use crate::effects::{self, Buffers};
use crate::mixer::{BLOCK, MASTER};

/// A stream of frames as a node gives them out, read back some frames
/// late: a delay line (docs/technical/ROUTING_DESIGN.md, time).  What was never
/// written reads as silence.  Allocated with the routing (or the mixer),
/// never on the real-time thread.
pub(crate) struct Ring {
    pub(crate) l: Vec<f32>,
    pub(crate) r: Vec<f32>,
    /// Frames written since it began
    pub(crate) written: u64,
}

impl Ring {
    pub(crate) fn new(capacity: usize) -> Self {
        Ring { l: vec![0.0; capacity], r: vec![0.0; capacity], written: 0 }
    }

    /// The longest delay it can be read with, for n frames at a time
    pub(crate) fn max_delay(&self, n: usize) -> usize {
        self.l.len().saturating_sub(n + 1)
    }

    pub(crate) fn push(&mut self, l: &[f32], r: &[f32]) {
        let cap = self.l.len() as u64;
        for (i, (a, b)) in l.iter().zip(r).enumerate() {
            let at = ((self.written + i as u64) % cap) as usize;
            self.l[at] = *a;
            self.r[at] = *b;
        }
        self.written += l.len() as u64;
    }

    /// Add the n frames written `delay` before the last n ones
    pub(crate) fn add_delayed(&self, delay: usize, n: usize, out_l: &mut [f32],
                              out_r: &mut [f32]) {
        let cap = self.l.len() as u64;
        let delay = delay.min(self.max_delay(n));
        for i in 0..n {
            let back = (delay + n - i) as u64;
            if back > self.written {
                continue;
            }
            let at = ((self.written - back) % cap) as usize;
            out_l[i] += self.l[at];
            out_r[i] += self.r[at];
        }
    }
}

/// The delay lines' length at 48 kHz (frames): longer than any lead, four
/// times effects::DELAY_MAX (see ring_len)
pub(crate) const RING: usize = 1 << 18;

/// The delay lines' length (frames) given the longest latency compensated
/// (`cap`, effects::delay_max): RING at 48 kHz, as long in time above
pub(crate) fn ring_len(cap: usize) -> usize {
    RING / effects::DELAY_MAX * cap
}

/// Where a track's or a bus's sound goes, at the end of its chain (see
/// docs/technical/ROUTING_DESIGN.md)
#[derive(Clone, Copy, PartialEq, Eq, Debug, Default)]
pub enum Dest {
    /// The mix track
    #[default]
    Mix,
    /// A bus, by its index among the buses
    Bus(usize),
    /// An output of its own, by its index (see Command::Feeds): a device
    /// when playing (a headphone mix), not part of the mix
    Out(usize),
    /// Nowhere: heard nowhere (a bus fed by the mix track, its device
    /// yet to be chosen)
    Nowhere,
}

/// A send (see effects::builtin::SendFx): node's effect fx sends a copy of
/// what it gets to a bus.  `node` MASTER: the mix track's (see
/// Routing::after)
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub struct SendRoute {
    pub node: usize,
    pub fx: usize,
    pub bus: usize,
}

/// What a bus (or the mix track) sums: a node's output, or a send's copy
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum Input {
    Out(usize),
    Send(usize),
}

/// The routing of the tracks and buses: made on the control side
/// (Routing::new checks it), sent whole.  A node is a track (its index)
/// or a bus (the number of tracks + its index), as for the commands.
///
/// Time (docs/technical/ROUTING_DESIGN.md): each node's output is computed its
/// lead ahead of the position mixed (`lead`), so that every path reaches
/// its bus in time; a path that arrives early goes through a delay line
/// of the difference (`out_delay`, `send_delay`): only a node with sends
/// has one on its output.  Starting, a node must give out the frames
/// from its start (`start`, frames before the position played: what its
/// consumers need first), so it joins the pre-roll at `join`.  All
/// recomputed by `time` as the latencies are now.
pub struct Routing {
    pub track_out: Vec<Dest>,
    pub bus_out: Vec<Dest>,
    pub sends: Vec<SendRoute>,
    /// The buses, each after every node feeding it
    pub(crate) order: Vec<usize>,
    /// The buses fed by the mix track (its sends): computed after it,
    /// from what it sends alone, each going to an output of its own or
    /// nowhere, sending nothing; not in `order`
    pub(crate) after: Vec<usize>,
    /// How late what each output of its own gets is already, against
    /// the mix (see Mixer::feed_outputs): a bus in `after`, the mix
    /// track's latency before the send plus the bus's
    pub(crate) out_early: Vec<usize>,
    /// What each bus sums, in order: the tracks' outputs, the buses',
    /// then the sends
    pub(crate) inputs: Vec<Vec<Input>>,
    /// What the mix track sums: the tracks', then the buses' outputs
    pub(crate) top: Vec<usize>,
    /// The node going to each output of its own (see Dest::Out: one at
    /// most, buses being where sounds are summed), and its last block
    /// (see with_rings)
    pub(crate) outs: Vec<Option<usize>>,
    pub(crate) out_bufs: Vec<Buffers>,
    /// Each one's delay line: what it is given comes out as late as the
    /// mix (the mix track's latency, the limiter's)
    pub(crate) out_late: Vec<Ring>,
    /// Each node's sends
    pub(crate) node_sends: Vec<Vec<usize>>,
    /// The buses each node feeds (in `order`): one entry per input of
    /// theirs it gives (its output, each send), see Mixer::render
    pub(crate) consumers: Vec<Vec<usize>>,
    /// Each bus's inputs still to come in the block being mixed (see
    /// Mixer::render)
    pub(crate) pending: Vec<std::sync::atomic::AtomicU32>,
    /// The buses ready in that block, in the order they got ready (bus +
    /// 1; 0: a slot taken, not written yet), and the next slot to take
    pub(crate) ready: Vec<std::sync::atomic::AtomicU32>,
    pub(crate) ready_end: std::sync::atomic::AtomicUsize,
    pub(crate) lead: Vec<usize>,
    pub(crate) start: Vec<i64>,
    pub(crate) join: Vec<i64>,
    /// Each node's latency, as `time` had it
    pub(crate) latency: Vec<usize>,
    /// Each send's latency before it, as `time` had it
    before: Vec<usize>,
    /// Whether `time` ran (else its results are not there yet)
    timed: bool,
    pub(crate) out_delay: Vec<usize>,
    pub(crate) send_delay: Vec<usize>,
    /// The delay lines (see with_rings): the nodes with sends', the sends'
    pub(crate) out_ring: Vec<Option<Ring>>,
    pub(crate) send_ring: Vec<Ring>,
    /// The solo's delay line, as long as these (the mixer takes it when
    /// its own is not)
    pub(crate) solo_ring: Option<Ring>,
}

impl Routing {
    /// Every track to the mix track, no bus
    pub fn direct(tracks: usize) -> Self {
        Routing::new(vec![Dest::Mix; tracks], Vec::new(), Vec::new()).unwrap()
    }

    /// Checked: every bus and send names a bus that exists, no bus feeds
    /// itself, directly or through others (outputs and sends), no output
    /// of its own has two sources, and a bus the mix track sends to gets
    /// nothing else, sends nothing and goes to an output of its own or
    /// nowhere (see `after`)
    pub fn new(track_out: Vec<Dest>, bus_out: Vec<Dest>, sends: Vec<SendRoute>)
               -> Result<Self, String> {
        let (tracks, buses) = (track_out.len(), bus_out.len());
        let nodes = tracks + buses;
        let exists = |d: &Dest| match *d {
            Dest::Bus(b) if b >= buses => Err(format!("no bus {b}")),
            _ => Ok(()),
        };
        for d in track_out.iter().chain(&bus_out) {
            exists(d)?;
        }
        for t in &sends {
            if (t.node >= nodes && t.node != MASTER) || t.bus >= buses {
                return Err(format!("no bus {} or node {} for a send", t.bus, t.node));
            }
        }
        // (the buses fed by the mix track: nothing else to them, nothing
        // from them but to an output of its own)
        let mut fed_by_mix = vec![false; buses];
        for t in sends.iter().filter(|t| t.node == MASTER) {
            fed_by_mix[t.bus] = true;
        }
        for b in (0..buses).filter(|&b| fed_by_mix[b]) {
            let into = track_out.iter().chain(&bus_out).any(|d| *d == Dest::Bus(b))
                || sends.iter().any(|t| t.node != MASTER && t.bus == b);
            if into {
                return Err(format!("bus {b} is fed by the mix track: nothing else may go to it"));
            }
            if matches!(bus_out[b], Dest::Mix | Dest::Bus(_)) {
                return Err(format!("bus {b} is fed by the mix track: it cannot go back to it"));
            }
            if sends.iter().any(|t| t.node == tracks + b) {
                return Err(format!("bus {b} is fed by the mix track: it cannot send"));
            }
        }
        // The buses each after those feeding it (Kahn's algorithm over the
        // edges between buses): a bus left out feeds itself
        let mut feeds: Vec<Vec<usize>> = vec![Vec::new(); buses];
        let mut fed_by = vec![0usize; buses];
        let mut edges: Vec<(usize, usize)> = bus_out.iter().enumerate()
            .filter_map(|(b, d)| match *d { Dest::Bus(to) => Some((b, to)), _ => None })
            .collect();
        edges.extend(sends.iter().filter(|t| t.node >= tracks && t.node != MASTER)
                     .map(|t| (t.node - tracks, t.bus)));
        for (from, to) in edges {
            feeds[from].push(to);
            fed_by[to] += 1;
        }
        let mut order = Vec::with_capacity(buses);
        let after: Vec<usize> = (0..buses).filter(|&b| fed_by_mix[b]).collect();
        let mut ready: Vec<usize> = (0..buses).rev()
            .filter(|&b| fed_by[b] == 0 && !fed_by_mix[b]).collect();
        while let Some(b) = ready.pop() {
            order.push(b);
            for &to in &feeds[b] {
                fed_by[to] -= 1;
                if fed_by[to] == 0 {
                    ready.push(to);
                }
            }
        }
        if order.len() + after.len() < buses {
            let b = (0..buses).find(|&b| fed_by[b] > 0).unwrap_or(0);
            return Err(format!("bus {b} would feed itself"));
        }
        let mut inputs = vec![Vec::new(); buses];
        let mut top = Vec::new();
        let mut outs: Vec<Option<usize>> = Vec::new();
        for (node, d) in track_out.iter().chain(&bus_out).enumerate() {
            match d {
                Dest::Mix => top.push(node),
                Dest::Nowhere => {}
                Dest::Bus(b) => inputs[*b].push(Input::Out(node)),
                Dest::Out(o) => {
                    if outs.len() <= *o {
                        outs.resize(*o + 1, None);
                    }
                    if let Some(other) = outs[*o].replace(node) {
                        return Err(format!("output {o} has two sources ({other}, {node})"));
                    }
                }
            }
        }
        let mut node_sends = vec![Vec::new(); nodes];
        for (k, t) in sends.iter().enumerate() {
            inputs[t.bus].push(Input::Send(k));
            if t.node != MASTER {
                node_sends[t.node].push(k);
            }
        }
        let mut consumers = vec![Vec::new(); nodes];
        for b in (0..buses).filter(|&b| !fed_by_mix[b]) {
            for input in &inputs[b] {
                let node = match *input { Input::Out(m) => m, Input::Send(k) => sends[k].node };
                if node < nodes {
                    consumers[node].push(b);
                }
            }
        }
        let pending = (0..buses).map(|_| std::sync::atomic::AtomicU32::new(0)).collect();
        let ready = (0..buses).map(|_| std::sync::atomic::AtomicU32::new(0)).collect();
        let k = sends.len();
        let out_early = vec![0; outs.len()];
        Ok(Routing { track_out, bus_out, sends, order, after, out_early, inputs, top, outs,
                     out_bufs: Vec::new(),
                     out_late: Vec::new(),
                     node_sends, consumers, pending, ready,
                     ready_end: std::sync::atomic::AtomicUsize::new(0),
                     lead: vec![0; nodes], start: vec![0; nodes], join: vec![0; nodes],
                     latency: vec![0; nodes], before: vec![0; k], timed: false,
                     out_delay: vec![0; nodes], send_delay: vec![0; k],
                     out_ring: Vec::new(), send_ring: Vec::new(), solo_ring: None })
    }

    /// With its delay lines (for playback: allocates), `cap` the longest
    /// latency compensated (effects::delay_max at the rate)
    pub fn with_rings(mut self, cap: usize) -> Self {
        let size = self.ring_size(cap);
        self.out_ring = self.node_sends.iter()
            .map(|t| if t.is_empty() { None } else { Some(Ring::new(size)) }).collect();
        self.send_ring = self.sends.iter().map(|_| Ring::new(size)).collect();
        self.solo_ring = Some(Ring::new(size));
        self.out_bufs = self.outs.iter().map(|_| effects::new_buffers()).collect();
        self.out_late = self.outs.iter().map(|_| Ring::new(ring_len(cap))).collect();
        self
    }

    /// The delay lines' length: longer than any delay `time` may give,
    /// whatever the latencies.  A node's lead is at most that of a bus
    /// it feeds plus twice `cap` (the bus's latency, the effects before a
    /// send), each delay its lead plus `cap`.
    fn ring_size(&self, cap: usize) -> usize {
        let tracks = self.tracks();
        let mut depth = vec![0usize; tracks + self.bus_out.len()];
        let nodes: Vec<usize> = self.order.iter().rev().map(|&b| tracks + b)
            .chain(0..tracks).collect();
        for node in nodes {
            let into = match self.dest(node) { Dest::Bus(b) => Some(b), _ => None };
            depth[node] = into.into_iter()
                .chain(self.node_sends[node].iter().map(|&k| self.sends[k].bus))
                .map(|b| depth[tracks + b] + 1).max().unwrap_or(0);
        }
        let levels = depth.iter().copied().max().unwrap_or(0);
        ring_len(cap).max(2 * cap * (levels + 1) + BLOCK + 1)
    }

    pub(crate) fn tracks(&self) -> usize {
        self.track_out.len()
    }

    fn dest(&self, node: usize) -> Dest {
        let tracks = self.tracks();
        if node < tracks { self.track_out[node] } else { self.bus_out[node - tracks] }
    }

    /// Each node's lead, start, join, and the delays: `latency(node)` its
    /// chain's latency, `before(send)` that of the effects before the send
    /// (each at most Chain::cap; the mix track's sends' too).  Consumers
    /// first: the buses in reverse order, then the tracks.  The buses
    /// after the mix track (see `after`) have no lead: they get what it
    /// gives as it does, so late against the mix (`out_early`).
    pub(crate) fn time(&mut self, latency: &dyn Fn(usize) -> usize,
                       before: &dyn Fn(&SendRoute) -> usize) {
        // (called every block: nothing to do unless a latency changed)
        let same = self.timed
            && (0..self.latency.len()).all(|node| latency(node) == self.latency[node])
            && (0..self.sends.len()).all(|k| before(&self.sends[k]) == self.before[k]);
        if same {
            return;
        }
        self.timed = true;
        for k in 0..self.sends.len() {
            self.before[k] = before(&self.sends[k]);
        }
        let tracks = self.tracks();
        for &b in &self.after {
            let node = tracks + b;
            self.latency[node] = latency(node);
            (self.lead[node], self.start[node], self.join[node]) = (0, 0, 0);
            if let Dest::Out(o) = self.bus_out[b] {
                let sent = self.sends.iter().filter(|t| t.node == MASTER && t.bus == b)
                    .map(before).min().unwrap_or(0);
                self.out_early[o] = sent + latency(node);
            }
        }
        // (a bus's input: its lead plus its latency, and its start; the
        // mix track's: none, the position mixed)
        let input = |rt: &Routing, d: Dest| match d {
            // (an output of its own: at the position played, as the mix)
            Dest::Mix | Dest::Out(_) | Dest::Nowhere => (0i64, 0i64),
            Dest::Bus(b) => ((rt.lead[tracks + b] + latency(tracks + b)) as i64,
                             rt.start[tracks + b]),
        };
        // (the buses in reverse order, then the tracks)
        let buses = self.order.len();
        for i in 0..buses + tracks {
            let node = if i < buses { tracks + self.order[buses - 1 - i] } else { i - buses };
            self.latency[node] = latency(node);
            let l = latency(node) as i64;
            let (into, from) = input(self, self.dest(node));
            let (mut lead, mut start) = (into, from);
            for &k in &self.node_sends[node] {
                let (into_t, from_t) = input(self, Dest::Bus(self.sends[k].bus));
                let lk = before(&self.sends[k]) as i64;
                lead = lead.max(into_t + lk - l);
                start = start.min(from_t + lk - l);
            }
            self.lead[node] = lead as usize;
            self.start[node] = start;
            self.out_delay[node] = (lead - into) as usize;
            for i in 0..self.node_sends[node].len() {
                let k = self.node_sends[node][i];
                let (into_t, _) = input(self, Dest::Bus(self.sends[k].bus));
                let lk = before(&self.sends[k]) as i64;
                self.send_delay[k] = (lead + l - lk - into_t) as usize;
            }
            // (a track is primed on its own, see TrackState::prime; a bus
            // joins to take in its latency's worth first)
            self.join[node] = if node < tracks { start - lead } else { start - lead - l };
        }
    }

    /// A node's join as used from position `pos` (see Mixer::prime_tracks):
    /// nothing read before the project's start (its start no earlier than
    /// that), unless looping there
    pub(crate) fn joined(&self, node: usize, pos: u64, looping: Option<(u64, u64)>) -> i64 {
        // (what a track reads first is its start plus its latency: before
        // that, its priming gets silence; a bus reads from its start)
        let read = if node < self.tracks() { self.latency[node] as i64 } else { 0 };
        let start = match looping {
            Some((s, e)) if pos >= s && pos < e => self.start[node],
            _ => self.start[node].max(-(pos as i64) - read),
        };
        start - (self.start[node] - self.join[node])
    }
}

/// The sends among the nodes' effects (in node order): each "send" with a
/// bus to send to (see effects::EffectSpec::bus)
pub fn sends_of<'a>(nodes: impl Iterator<Item = &'a [effects::EffectSpec]>) -> Vec<SendRoute> {
    nodes.enumerate()
        .flat_map(|(node, fx)| fx.iter().enumerate().filter_map(move |(i, e)| match e.bus {
            Some(bus) if e.kind == "send" => Some(SendRoute { node, fx: i, bus }),
            _ => None,
        }))
        .collect()
}

/// Each bus's channels in: 1 when everything it sums is mono (a mono
/// track cut into pieces: its effects then run as the track's did, on
/// one channel, until its pan makes it stereo), else 2; a bus summing
/// nothing, 2.  `tracks`: each track's channels and effects; the buses
/// in `order`, so that what feeds one is known before it.
pub fn bus_channels(rt: &Routing, tracks: &[(usize, &[effects::EffectSpec])],
                    buses: &[&[effects::EffectSpec]]) -> Vec<usize> {
    let nt = tracks.len();
    let mut ch = vec![2; buses.len()];
    // (the channels at the end of a node's first `end` effects; None: all)
    let at = |node: usize, end: Option<usize>, ch: &[usize]| -> usize {
        let (fx, inp) = if node < nt { (tracks[node].1, tracks[node].0) }
                        else { (buses[node - nt], ch[node - nt]) };
        let fx = match end { Some(e) => &fx[..e.min(fx.len())], None => fx };
        effects::chain_channels(fx, inp)
    };
    for &b in &rt.order {
        let inputs = &rt.inputs[b];
        if inputs.is_empty() {
            continue;
        }
        let mono = inputs.iter().all(|input| match *input {
            Input::Out(m) => at(m, None, &ch) == 1,
            Input::Send(k) => {
                let s = &rt.sends[k];
                s.node != MASTER && at(s.node, Some(s.fx), &ch) == 1
            }
        });
        ch[b] = if mono { 1 } else { 2 };
    }
    ch
}
