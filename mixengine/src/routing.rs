// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The routing of the tracks and buses (docs/technical/ROUTING_DESIGN.md): where
//! each one goes, what each bus sums, and when each node's output is
//! computed so that every path reaches its bus in time.  Made and checked
//! on the control side, sent whole to the mixer.

use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::Arc;

use crate::effects::{self, envelope_send, Buffers, EffectSpec, Moved};
use crate::mixer::{BLOCK, MASTER};

/// A stream of frames as a node gives them out, read back some frames
/// late: a delay line (docs/technical/ROUTING_DESIGN.md, time).  What was never
/// written reads as silence.  Allocated with the routing (or the mixer),
/// never on the real-time thread.
pub(crate) struct Ring {
    pub(crate) l: Vec<f32>,
    pub(crate) r: Vec<f32>,
    /// Frames written since it began
    written: u64,
    /// How many it had with the last that sounded: silence since
    sounded: u64,
}

impl Ring {
    pub(crate) fn new(capacity: usize) -> Self {
        Ring { l: vec![0.0; capacity], r: vec![0.0; capacity], written: 0, sounded: 0 }
    }

    /// Go on from `old`, which it replaces: that one itself if it is long
    /// enough, else with its last `keep` frames (what is still to be read of
    /// it).  Empty, it would be silent for its delay.
    pub(crate) fn take_over(&mut self, old: &mut Ring, keep: usize) {
        if old.l.len() >= self.l.len() {
            std::mem::swap(self, old);
            return;
        }
        (self.written, self.sounded) = (old.written, old.sounded);
        carry(&mut self.l, &old.l, old.written, keep);
        carry(&mut self.r, &old.r, old.written, keep);
    }

    /// Nothing written
    pub(crate) fn clear(&mut self) {
        (self.written, self.sounded) = (0, 0);
    }

    /// Whether any of the n frames written `delay` before the last n ones
    /// may sound: else there is nothing to add
    pub(crate) fn sounds(&self, delay: usize, n: usize) -> bool {
        let delay = delay.min(self.max_delay(n)) as u64;
        self.written > delay && self.written.saturating_sub(delay + n as u64) < self.sounded
    }

    /// The longest delay it can be read with, for n frames at a time
    pub(crate) fn max_delay(&self, n: usize) -> usize {
        self.l.len().saturating_sub(n + 1)
    }

    pub(crate) fn push(&mut self, l: &[f32], r: &[f32]) {
        let cap = self.l.len() as u64;
        let n = l.len() as u64;
        let silent = crate::dsp::silent(l) && crate::dsp::silent(r);
        // (nothing but silence in it: nothing to write)
        if !silent || self.written - self.sounded < cap {
            put(&mut self.l, self.written, l);
            put(&mut self.r, self.written, r);
        }
        self.written += n;
        if !silent {
            self.sounded = self.written;
        }
    }

    /// Add the n frames written `delay` before the last n ones; false if
    /// there was only silence, not read
    pub(crate) fn add_delayed(&self, delay: usize, n: usize, out_l: &mut [f32],
                              out_r: &mut [f32]) -> bool {
        if !self.sounds(delay, n) {
            return false;
        }
        let back = (delay.min(self.max_delay(n)) + n) as u64;
        // (the first frames may be before what was written)
        let skip = back.saturating_sub(self.written).min(n as u64);
        let from = self.written + skip - back;
        add(&self.l, from, &mut out_l[skip as usize..n]);
        add(&self.r, from, &mut out_r[skip as usize..n]);
        true
    }
}

/// Write frames in a ring's channel, from its frame `at` on (at most as many
/// as it holds)
pub(crate) fn put(ring: &mut [f32], at: u64, from: &[f32]) {
    let at = (at % ring.len() as u64) as usize;
    let k = from.len().min(ring.len() - at);
    ring[at..at + k].copy_from_slice(&from[..k]);
    ring[..from.len() - k].copy_from_slice(&from[k..]);
}

/// Add a ring's channel, from its frame `at` on, to a buffer
fn add(ring: &[f32], at: u64, to: &mut [f32]) {
    take(ring, at, to, |o, v| *o += v);
}

/// Give a buffer's frames, one by one, with a ring's channel's from its
/// frame `at` on (in two runs at most: a position in the ring worked out for
/// each frame would cost a division)
#[inline]
pub(crate) fn take(ring: &[f32], at: u64, to: &mut [f32], give: impl Fn(&mut f32, f32)) {
    let at = (at % ring.len() as u64) as usize;
    let k = to.len().min(ring.len() - at);
    let (a, b) = to.split_at_mut(k);
    for (out, v) in [(a, &ring[at..]), (b, ring)] {
        for (o, &v) in out.iter_mut().zip(v) {
            give(o, v);
        }
    }
}

/// The last `keep` frames of a ring of which `written` were, put where a
/// longer one has them
fn carry(to: &mut [f32], from: &[f32], written: u64, keep: usize) {
    let (a, b) = (from.len() as u64, to.len() as u64);
    for at in written - written.min(keep as u64).min(a)..written {
        to[(at % b) as usize] = from[(at % a) as usize];
    }
}

/// A stream of movements, as an envelope send gives them out: a Ring of
/// one channel
pub(crate) struct Line {
    v: Vec<f32>,
    pub(crate) written: u64,
}

impl Line {
    pub(crate) fn new(capacity: usize) -> Self {
        Line { v: vec![0.0; capacity], written: 0 }
    }

    /// As Ring::take_over
    pub(crate) fn take_over(&mut self, old: &mut Line, keep: usize) {
        if old.v.len() >= self.v.len() {
            std::mem::swap(self, old);
            return;
        }
        self.written = old.written;
        carry(&mut self.v, &old.v, old.written, keep);
    }

    /// Nothing noted
    pub(crate) fn clear(&mut self) {
        self.written = 0;
    }

    /// Go on from another as long, whose last `keep` frames count
    pub(crate) fn resume(&mut self, old: &Line, keep: usize) {
        if old.v.len() == self.v.len() {
            self.written = old.written;
            carry(&mut self.v, &old.v, old.written, keep);
        }
    }

    /// Note n frames, None: no movement
    pub(crate) fn push(&mut self, v: Option<&[f32]>, n: usize) {
        match v {
            Some(v) => put(&mut self.v, self.written, &v[..n]),
            None => {
                let at = (self.written % self.v.len() as u64) as usize;
                let k = n.min(self.v.len() - at);
                self.v[at..at + k].fill(0.0);
                self.v[..n - k].fill(0.0);
            }
        }
        self.written += n as u64;
    }

    /// Add to out the frames written `delay` before the last out.len()
    /// ones, multiplied by `factor`
    pub(crate) fn add_delayed(&self, delay: usize, factor: f32, out: &mut [f32]) {
        self.delayed(delay, factor, out, |o, v| *o += v);
    }

    /// Give out those frames, one by one, with what is there
    fn delayed(&self, delay: usize, factor: f32, out: &mut [f32], give: impl Fn(&mut f32, f32)) {
        let n = out.len();
        let back = (delay.min(self.v.len().saturating_sub(n + 1)) + n) as u64;
        // (the first frames may be before what was written)
        let skip = back.saturating_sub(self.written).min(n as u64);
        let from = self.written + skip - back;
        take(&self.v, from, &mut out[skip as usize..], |o, v| give(o, factor * v));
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

/// An envelope send (see effects::envelope_send), node's effect fx, and
/// what it moves: node `to`'s (MASTER: the mix track's) effect `to_fx`
#[derive(Clone, PartialEq, Debug)]
pub struct MoveRoute {
    pub node: usize,
    pub fx: usize,
    pub to: usize,
    pub to_fx: usize,
    /// How much earlier than the sound the movement comes (frames)
    pub ahead: i64,
    /// The envelope send's EffectSpec::id
    pub id: u64,
    /// The parameter, and how it is moved
    pub spec: effects::MoveSpec,
}

/// What an envelope send does now, for the interface: the highest level it
/// heard since last read (a peak), and how much it moves by
#[derive(Default, Debug)]
pub struct Reading {
    pub level: AtomicU32,
    pub movement: AtomicU32,
}

/// An envelope send that moves something: it gives one stream of
/// movements, which each parameter it moves reads as late as it is to be
/// (see Move).  Or one side of a send to an effect's sidechain input
/// (`side`), whose stream is sound: all the rest is the same.
pub(crate) struct Follower {
    pub(crate) node: usize,
    pub(crate) fx: usize,
    pub(crate) id: u64,
    pub(crate) side: Option<usize>,
    pub(crate) reading: Arc<Reading>,
}

/// One parameter moved by an envelope send
pub(crate) struct Move {
    /// Its Follower
    pub(crate) from: usize,
    /// The node moved (MASTER: the mix track), its effect
    to: usize,
    to_fx: usize,
    /// Which of the node's parameters moved (see Routing::moved)
    pub(crate) slot: usize,
    pub(crate) factor: f32,
    /// MoveSpec::together
    pub(crate) together: u64,
    ahead: i64,
    /// How late it reads the stream (see Routing::time)
    pub(crate) delay: usize,
    /// The latencies before the envelope send and before the effect moved,
    /// as `time` had them
    before: (usize, usize),
    /// Its envelope send's node muted (see Graph::fill_moves)
    pub(crate) muted: bool,
}

/// What a bus (or the mix track) sums: a node's output, or a send's copy
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub(crate) enum Input {
    Out(usize),
    Send(usize),
}

/// Chains to put in place with a routing (see Routing::chains)
pub(crate) type NewChains = Vec<Option<(usize, Box<effects::Chain>)>>;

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
    /// The nodes that wait for others: the buses, and the tracks moved by
    /// envelope sends, each after every node feeding or moving it.  (The
    /// other tracks wait for nothing: any order, all in parallel.)
    pub(crate) order: Vec<usize>,
    /// Whether a node is in `order`
    pub(crate) waits: Vec<bool>,
    /// The envelope sends, each node's, and what they move; those moving
    /// each node (its index; the mix track's last)
    pub(crate) followers: Vec<Follower>,
    pub(crate) node_followers: Vec<Vec<usize>>,
    pub(crate) moves: Vec<Move>,
    pub(crate) movers: Vec<Vec<usize>>,
    /// Each node's parameters moved (the mix track's last), for its chain:
    /// exchanged with those it has as the routing is put in place
    pub(crate) moved: Vec<Vec<Moved>>,
    /// The envelope sends' streams (see with_rings)
    pub(crate) lines: Vec<Line>,
    /// Chains made anew with it (node, chain), put in place at the same
    /// time: what it says of their effects is of these.  (A Mutex, never
    /// locked: the threads mixing share the routing, a chain cannot be.)
    pub(crate) chains: std::sync::Mutex<NewChains>,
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
    /// The nodes that give what a live track gets, itself or through buses
    /// (see with_live): heard as it comes, never delayed for what they send
    /// or move
    live: Vec<bool>,
    /// Each node's sends
    pub(crate) node_sends: Vec<Vec<usize>>,
    /// The nodes each node feeds or moves (in `order`): one entry per
    /// input of theirs it gives (its output, each send) and per parameter
    /// moved, see Mixer::render
    pub(crate) consumers: Vec<Vec<usize>>,
    /// How many such each node gets, and those still to come in the block
    /// being mixed (see Mixer::render)
    pub(crate) waiting: Vec<usize>,
    pub(crate) pending: Vec<AtomicU32>,
    /// The nodes of `order` ready in that block, in the order they got
    /// ready (node + 1; 0: a slot taken, not written yet), and the next
    /// slot to take
    pub(crate) ready: Vec<AtomicU32>,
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
        Routing::new(vec![Dest::Mix; tracks], Vec::new(), Vec::new(), Vec::new()).unwrap()
    }

    /// Checked: every bus and send names a bus that exists, no bus feeds
    /// itself, directly or through others (outputs and sends), no output
    /// of its own has two sources, and a bus the mix track sends to gets
    /// nothing else, sends nothing and goes to an output of its own or
    /// nowhere (see `after`).  Likewise for the envelope sends: what feeds
    /// one is never moved by it, and they are in the tracks and in the buses
    /// before the mix track.
    pub fn new(track_out: Vec<Dest>, bus_out: Vec<Dest>, sends: Vec<SendRoute>,
               moves: Vec<MoveRoute>) -> Result<Self, String> {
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
        let after: Vec<usize> = (0..buses).filter(|&b| fed_by_mix[b]).collect();
        let is_after = |node: usize| node != MASTER && node >= tracks && fed_by_mix[node - tracks];
        for m in &moves {
            if m.node >= nodes || is_after(m.node) || (m.to >= nodes && m.to != MASTER) {
                return Err(format!("no node {} or {} for an envelope send", m.node, m.to));
            }
        }
        // The nodes that wait for others, each after those feeding or
        // moving it (Kahn's algorithm over the edges between them): one
        // left out feeds or moves itself
        let mut waits = vec![false; tracks];
        waits.extend(fed_by_mix.iter().map(|m| !m));
        for m in moves.iter().filter(|m| m.to < tracks) {
            waits[m.to] = true;
        }
        let mut feeds: Vec<Vec<usize>> = vec![Vec::new(); nodes];
        let mut fed_by = vec![0usize; nodes];
        let outputs = track_out.iter().chain(&bus_out).enumerate()
            .filter_map(|(m, d)| match *d { Dest::Bus(to) => Some((m, tracks + to)), _ => None });
        let sent = sends.iter().filter(|t| t.node != MASTER).map(|t| (t.node, tracks + t.bus));
        let moved = moves.iter().filter(|m| m.to != MASTER).map(|m| (m.node, m.to));
        for (from, to) in outputs.chain(sent).chain(moved) {
            if waits[from] && waits[to] {
                feeds[from].push(to);
                fed_by[to] += 1;
            }
        }
        let mut order = Vec::with_capacity(nodes);
        let mut ready: Vec<usize> = (0..nodes).rev()
            .filter(|&m| waits[m] && fed_by[m] == 0).collect();
        while let Some(m) = ready.pop() {
            order.push(m);
            for &to in &feeds[m] {
                fed_by[to] -= 1;
                if fed_by[to] == 0 {
                    ready.push(to);
                }
            }
        }
        if let Some(m) = (0..nodes).find(|&m| waits[m] && fed_by[m] > 0) {
            return Err(match m.checked_sub(tracks) {
                Some(b) if moves.is_empty() => format!("bus {b} would feed itself"),
                Some(b) => format!("bus {b} would feed or move itself"),
                None => format!("track {m} would move itself"),
            });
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
        let mut waiting = vec![0; nodes];
        let mut consumers = vec![Vec::new(); nodes];
        for b in (0..buses).filter(|&b| !fed_by_mix[b]) {
            waiting[tracks + b] = inputs[b].len();
            for input in &inputs[b] {
                let node = match *input { Input::Out(m) => m, Input::Send(k) => sends[k].node };
                if node < nodes {
                    consumers[node].push(tracks + b);
                }
            }
        }
        // The envelope sends, each once whatever it moves
        let mut followers: Vec<Follower> = Vec::new();
        let mut node_followers = vec![Vec::new(); nodes];
        let mut movers = vec![Vec::new(); nodes + 1];
        let mut moved: Vec<Vec<Moved>> = (0..=nodes).map(|_| Vec::new()).collect();
        let moves: Vec<Move> = moves.into_iter().enumerate().map(|(k, m)| {
            let side = effects::sidechain_side(m.spec.param);
            let from = followers.iter()
                .position(|f| (f.node, f.fx, f.side) == (m.node, m.fx, side))
                .unwrap_or_else(|| {
                    node_followers[m.node].push(followers.len());
                    followers.push(Follower { node: m.node, fx: m.fx, id: m.id, side,
                                              reading: Default::default() });
                    followers.len() - 1
                });
            let at = m.to.min(nodes);
            movers[at].push(k);
            let slots = &mut moved[at];
            let slot = slots.iter().position(|s| (s.fx, s.param) == (m.to_fx, m.spec.param))
                .unwrap_or_else(|| {
                    slots.push(Moved::new(m.to_fx, &m.spec));
                    slots.len() - 1
                });
            if m.to != MASTER && waits[m.to] {
                consumers[m.node].push(m.to);
                waiting[m.to] += 1;
            }
            Move { from, to: m.to, to_fx: m.to_fx, slot, factor: m.spec.factor,
                   together: m.spec.together, ahead: m.ahead,
                   delay: 0, before: (0, 0), muted: false }
        }).collect();
        let pending = (0..nodes).map(|_| AtomicU32::new(0)).collect();
        let ready = order.iter().map(|_| AtomicU32::new(0)).collect();
        let k = sends.len();
        let out_early = vec![0; outs.len()];
        Ok(Routing { live: vec![false; nodes], track_out, bus_out, sends, order, after, out_early, inputs, top, outs,
                     out_bufs: Vec::new(),
                     out_late: Vec::new(),
                     node_sends, consumers, waiting, pending, ready, waits,
                     followers, node_followers, moves, movers, moved, lines: Vec::new(), chains: Default::default(),
                     ready_end: std::sync::atomic::AtomicUsize::new(0),
                     lead: vec![0; nodes], start: vec![0; nodes], join: vec![0; nodes],
                     latency: vec![0; nodes], before: vec![0; k], timed: false,
                     out_delay: vec![0; nodes], send_delay: vec![0; k],
                     out_ring: Vec::new(), send_ring: Vec::new(), solo_ring: None })
    }

    /// With these tracks live (see engine::TrackSpec::live).  What the input
    /// gets cannot be read ahead: computing it ahead of what it is heard for
    /// would only delay it.  So what these tracks, and the buses they go
    /// through, send or move comes late instead, if it is needed earlier.
    pub fn with_live(mut self, tracks: impl Iterator<Item = bool>) -> Self {
        for (node, live) in tracks.enumerate() {
            self.live[node] = live;
        }
        let count = self.tracks();
        for b in self.order.iter().filter_map(|&m| m.checked_sub(count)) {
            self.live[count + b] = self.inputs[b].iter().any(|input| match *input {
                Input::Out(m) => self.live[m],
                Input::Send(k) => self.live.get(self.sends[k].node).copied().unwrap_or(false),
            });
        }
        self
    }

    /// With its delay lines (for playback: allocates), `cap` the longest
    /// latency compensated (effects::delay_max at the rate)
    pub fn with_rings(mut self, cap: usize) -> Self {
        let size = self.ring_size(cap);
        self.out_ring = (0..self.node_sends.len())
            .map(|m| self.is_late(m).then(|| Ring::new(size))).collect();
        self.lines = self.followers.iter().map(|_| Line::new(size)).collect();
        self.send_ring = self.sends.iter().map(|_| Ring::new(size)).collect();
        self.solo_ring = Some(Ring::new(size));
        self.out_bufs = self.outs.iter().map(|_| effects::new_buffers()).collect();
        self.out_late = self.outs.iter().map(|_| Ring::new(ring_len(cap))).collect();
        self
    }

    /// Whether a node may give out ahead of what its output is for (it
    /// sends, or moves something): its output then has a delay line
    pub(crate) fn is_late(&self, node: usize) -> bool {
        !self.node_sends[node].is_empty() || !self.node_followers[node].is_empty()
    }

    /// Whether a node may give something to more than one other: what is
    /// before it is then never run again on its own (see Graph::ready_from)
    pub(crate) fn branches(&self) -> bool {
        !self.moves.is_empty() || self.sends.iter().any(|t| t.node != MASTER)
    }

    /// What a node's envelope sends move, in order
    pub(crate) fn node_moves(&self, node: usize) -> impl Iterator<Item = usize> + '_ {
        (0..self.moves.len()).filter(move |&k| self.followers[self.moves[k].from].node == node)
    }

    /// The delay lines' length: longer than any delay `time` may give,
    /// whatever the latencies.  A node's lead is at most that of a node
    /// it feeds or moves plus twice `cap` (that one's latency, the effects
    /// before a send), and the most a movement is ahead; each delay its
    /// lead plus `cap`.
    /// (With or without moves: the first envelope send would else change
    /// them all, see Ring::take_over.)
    fn ring_size(&self, cap: usize) -> usize {
        let tracks = self.tracks();
        let ahead = ahead_max(cap);
        let mut depth = vec![0usize; tracks + self.bus_out.len()];
        for node in self.last_first() {
            let into = match self.dest(node) { Dest::Bus(b) => Some(b), _ => None };
            let fed = into.into_iter()
                .chain(self.node_sends[node].iter().map(|&k| self.sends[k].bus))
                .map(|b| tracks + b);
            let moved = self.node_followers[node].iter()
                .flat_map(|&f| self.moves.iter().filter(move |m| m.from == f)).map(|m| m.to);
            depth[node] = fed.chain(moved)
                .map(|m| depth.get(m).map_or(1, |d| d + 1)).max().unwrap_or(0);
        }
        let levels = depth.iter().copied().max().unwrap_or(0);
        ring_len(cap).max((2 * cap + ahead) * (levels + 1) + BLOCK + 1)
    }

    /// The nodes, each before those feeding or moving it: `order` backward,
    /// then the tracks that wait for nothing
    pub(crate) fn last_first(&self) -> Vec<usize> {
        let free = (0..self.tracks()).filter(|&t| !self.waits[t]);
        self.order.iter().rev().copied().chain(free).collect()
    }

    pub(crate) fn tracks(&self) -> usize {
        self.track_out.len()
    }

    fn dest(&self, node: usize) -> Dest {
        let tracks = self.tracks();
        if node < tracks { self.track_out[node] } else { self.bus_out[node - tracks] }
    }

    /// Each node's lead, start, join, and the delays: `latency(node)` its
    /// chain's latency, `before(node, fx)` that of the effects before one
    /// (each at most Chain::cap; the mix track's too).  Consumers
    /// first: `order` backward, then the other tracks.  The buses
    /// after the mix track (see `after`) have no lead: they get what it
    /// gives as it does, so late against the mix (`out_early`).
    pub(crate) fn time(&mut self, latency: &dyn Fn(usize) -> usize,
                       before: &dyn Fn(usize, usize) -> usize) {
        // (called every block: nothing to do unless a latency changed)
        let same = self.timed
            && (0..self.latency.len()).all(|node| latency(node) == self.latency[node])
            && self.sends.iter().zip(&self.before).all(|(t, &b)| before(t.node, t.fx) == b)
            && self.moves.iter().all(|m| {
                let f = &self.followers[m.from];
                (before(f.node, f.fx), before(m.to, m.to_fx)) == m.before
            });
        if same {
            return;
        }
        self.timed = true;
        for k in 0..self.sends.len() {
            self.before[k] = before(self.sends[k].node, self.sends[k].fx);
        }
        for m in &mut self.moves {
            let f = &self.followers[m.from];
            m.before = (before(f.node, f.fx), before(m.to, m.to_fx));
        }
        let tracks = self.tracks();
        for i in 0..self.after.len() {
            let b = self.after[i];
            let node = tracks + b;
            self.latency[node] = latency(node);
            (self.lead[node], self.start[node], self.join[node]) = (0, 0, 0);
            if let Dest::Out(o) = self.bus_out[b] {
                self.out_early[o] = self.sent_late(b) + latency(node);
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
        // What a move needs of its envelope send's stream: how far ahead of
        // the position mixed, and from which frame (see docs, Time)
        let moved = |rt: &Routing, m: &Move| {
            let lk = m.before.1 as i64;
            if m.to == MASTER {
                (m.ahead - lk, m.ahead)
            } else if m.to >= tracks && rt.after.contains(&(m.to - tracks)) {
                (m.ahead - lk - rt.sent_late(m.to - tracks) as i64, m.ahead)
            } else {
                ((rt.lead[m.to] + latency(m.to)) as i64 - lk + m.ahead, rt.start[m.to] + m.ahead)
            }
        };
        let (count, waiting) = (self.waits.len(), self.order.len());
        for i in 0..waiting + tracks {
            // (as last_first, which allocates)
            let node = if i < waiting { self.order[waiting - 1 - i] } else { i - waiting };
            if i >= waiting && self.waits[node] {
                continue;
            }
            debug_assert!(node < count);
            self.latency[node] = latency(node);
            let l = latency(node) as i64;
            let (into, from) = input(self, self.dest(node));
            let (mut lead, mut start) = (into, from);
            for &k in &self.node_sends[node] {
                let (into_t, from_t) = input(self, Dest::Bus(self.sends[k].bus));
                let lk = self.before[k] as i64;
                lead = lead.max(into_t + lk - l);
                start = start.min(from_t + lk - l);
            }
            if !self.node_followers[node].is_empty() {
                for m in self.moves.iter().filter(|m| self.followers[m.from].node == node) {
                    let (into_m, from_m) = moved(self, m);
                    let lj = m.before.0 as i64;
                    lead = lead.max(into_m + lj - l);
                    start = start.min(from_m + lj - l);
                }
            }
            if self.live[node] {
                lead = into;
            }
            self.lead[node] = lead as usize;
            self.start[node] = start;
            self.out_delay[node] = (lead - into) as usize;
            for i in 0..self.node_sends[node].len() {
                let k = self.node_sends[node][i];
                let (into_t, _) = input(self, Dest::Bus(self.sends[k].bus));
                // (less than 0: late, a live one)
                self.send_delay[k] = (lead + l - self.before[k] as i64 - into_t).max(0) as usize;
            }
            if !self.node_followers[node].is_empty() {
                for k in 0..self.moves.len() {
                    let m = &self.moves[k];
                    if self.followers[m.from].node == node {
                        let delay = lead + l - m.before.0 as i64 - moved(self, m).0;
                        self.moves[k].delay = delay.max(0) as usize;
                    }
                }
            }
            // (a track is primed on its own, see TrackState::prime; a bus,
            // and a track moved, joins to take in its latency's worth first)
            self.join[node] = if self.waits[node] { start - lead - l } else { start - lead };
        }
    }

    /// How late what the mix track sends bus b is against the mix: its
    /// latency before the send
    fn sent_late(&self, b: usize) -> usize {
        self.sends.iter().zip(&self.before).filter(|(t, _)| t.node == MASTER && t.bus == b)
            .map(|(_, &k)| k).min().unwrap_or(0)
    }

    /// Where track t reads from in the pre-roll, against the position
    /// played: a moved one from its input's start, the others from their
    /// priming's, its latency before (see `joined`, TrackState::prime)
    pub(crate) fn reads_from(&self, t: usize, pos: u64, looping: Option<(u64, u64)>) -> i64 {
        let primed = if self.waits[t] { self.latency[t] as i64 } else { 0 };
        self.joined(t, pos, looping) + self.lead[t] as i64 + primed
    }

    /// A node's join as used from position `pos` (see Mixer::prime_tracks):
    /// nothing read before the project's start (its start no earlier than
    /// that), unless looping there
    pub(crate) fn joined(&self, node: usize, pos: u64, looping: Option<(u64, u64)>) -> i64 {
        // (what a track reads first is its start plus its latency: before
        // that, its priming gets silence; a bus, or a track moved, reads
        // from its start)
        let read = if self.waits[node] { 0 } else { self.latency[node] as i64 };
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

/// The most a movement is ahead of the sound, in frames, given the longest
/// latency compensated (`cap`, effects::delay_max, which goes with the
/// rate)
fn ahead_max(cap: usize) -> usize {
    (48.0 * envelope_send::AHEAD_MAX_MS) as usize * cap.div_ceil(effects::DELAY_MAX)
}

/// The parameters moved by the nodes' envelope sends, and the sidechain
/// inputs their sends go to (each node with its
/// index, the mix track's MASTER): those there are, an effect being named by
/// its EffectSpec::id
pub fn moves_of(nodes: &[(usize, &[EffectSpec])], rate: u32) -> Vec<MoveRoute> {
    // (mostly none: nothing to look for)
    let mut sending = nodes.iter()
        .flat_map(|&(node, fx)| fx.iter().enumerate().map(move |(k, e)| (node, k, e)))
        .filter(|(_, _, e)| ["envelope-send", "send"].contains(&&e.kind[..]) && !e.moves.is_empty()).peekable();
    if sending.peek().is_none() {
        return Vec::new();
    }
    let mut at = std::collections::HashMap::new();
    for &(node, fx) in nodes {
        for (k, e) in fx.iter().enumerate().filter(|(_, e)| e.id != 0) {
            at.entry(e.id).or_insert((node, k, e.params.len()));
        }
    }
    let mut moves = Vec::new();
    for (node, fx, e) in sending {
        let max = envelope_send::AHEAD_MAX_MS;
        let ms = e.params.get(envelope_send::AHEAD).copied().unwrap_or(0.0).clamp(-max, max);
        let ahead = (ms as f64 * rate as f64 / 1000.0).round() as i64;
        let wave = e.params.get(envelope_send::FOLLOWS).is_some_and(|&v| v >= 0.5);
        for spec in &e.moves {
            // (in the same chain, after it: the chain sees to it)
            if nodes.iter().any(|n| n.0 == node && effects::moved_within(n.1, fx, spec).is_some()) {
                continue;
            }
            let mut spec = spec.clone();
            if wave {
                spec.together = 0;
            }
            let Some(&(to, to_fx, params)) = at.get(&spec.effect) else { continue };
            if spec.param < params || effects::sidechain_side(spec.param).is_some() {
                moves.push(MoveRoute { node, fx, to, to_fx, ahead, id: e.id, spec });
            }
        }
    }
    moves
}

/// Note in the nodes' effects which ones have their first parameter moved
/// by an envelope send (EffectSpec::moved).  Returns the nodes with a pan
/// that is so now or was until now: their chains are to be made anew, as
/// their channels may be others.
pub fn mark_moved(nodes: &mut [&mut Vec<EffectSpec>]) -> Vec<usize> {
    let ids: std::collections::HashSet<u64> = nodes.iter().flat_map(|fx| fx.iter())
        .filter(|e| e.kind == "envelope-send")
        .flat_map(|e| e.moves.iter().filter(|m| m.param == 0).map(|m| m.effect)).collect();
    let mut changed = Vec::new();
    for (node, fx) in nodes.iter_mut().enumerate() {
        for e in fx.iter_mut() {
            let moved = e.id != 0 && ids.contains(&e.id);
            if std::mem::replace(&mut e.moved, moved) != moved && e.kind == "pan"
                && changed.last() != Some(&node) {
                changed.push(node);
            }
        }
    }
    changed
}

/// A movement given what others of its MoveSpec::together give
pub(crate) fn largest(o: &mut f32, v: f32) {
    if v.abs() > o.abs() {
        *o = v;
    }
}

/// Add to `to` all that moves a node's parameter (`slot`), given its
/// `movers`: `give(k, to, largest)` adds what move k gives, or keeps the
/// largest of it and what is there.  `room`: as long as `to`.
pub(crate) fn sum_moves(rt: &Routing, movers: &[usize], slot: usize, to: &mut [f32],
                        room: &mut [f32], mut give: impl FnMut(usize, &mut [f32], bool)) {
    for (i, &k) in movers.iter().enumerate().filter(|(_, &k)| rt.moves[k].slot == slot) {
        let with = rt.moves[k].together;
        let same = |j: &&usize| rt.moves[**j].slot == slot && rt.moves[**j].together == with;
        if with == 0 || movers.iter().filter(same).count() == 1 {
            give(k, to, false);
        } else if !movers[..i].iter().any(|j| same(&j)) {
            let room = &mut room[..to.len()];
            room.fill(0.0);
            for &j in movers[i..].iter().filter(same) {
                give(j, room, true);
            }
            for (o, v) in to.iter_mut().zip(room) {
                *o += *v;
            }
        }
    }
}

/// Fill a chain's movements for its next n frames: what its movers give, as
/// late as each is to be (nothing from a muted node).  `line` and `muted`:
/// an envelope send's stream, whether a move's node is muted.
pub(crate) fn fill_moves<'a>(rt: &Routing, movers: &[usize], chain: &mut effects::Chain, n: usize,
                             line: impl Fn(usize) -> Option<&'a Line>,
                             muted: impl Fn(usize) -> bool) {
    if movers.is_empty() {
        return;
    }
    let mut room = [0f32; BLOCK];
    for (slot, moved) in chain.moved_mut().iter_mut().enumerate() {
        let to = &mut moved.buf[..n];
        to.fill(0.0);
        sum_moves(rt, movers, slot, to, &mut room, |k, to, most| {
            let m = &rt.moves[k];
            let Some(line) = line(m.from).filter(|_| !muted(k)) else { return };
            if most {
                line.delayed(m.delay, m.factor, to, largest);
            } else {
                line.add_delayed(m.delay, m.factor, to);
            }
        });
    }
}

impl Follower {
    /// What its chain's last n frames give it, noted for the interface and
    /// in its line; None: its chain not run (or `skipped`, at rest).  Its
    /// node `muted`, it moves nothing (see fill_moves).
    pub(crate) fn note(&self, chain: &effects::Chain, skipped: bool, muted: bool, n: usize,
                       line: &mut Line) {
        let given = match self.side {
            None => chain.movement(self.fx),
            // (a mono send gives both sides the same)
            Some(c) => chain.send(self.fx).map(|(b, ch)| (&b[c.min(ch - 1)][..], 0.0)),
        };
        let (movement, level) = match given.filter(|_| !skipped) {
            Some((m, level)) => (Some(&m[..n]), level),
            None => (None, 0.0),
        };
        line.push(movement, n);
        self.reading.level.fetch_max(level.to_bits(), Ordering::Relaxed);
        let now = movement.filter(|_| !muted).and_then(|m| m.last()).copied().unwrap_or(0.0);
        self.reading.movement.store(now.to_bits(), Ordering::Relaxed);
    }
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
    for b in rt.order.iter().filter_map(|&m| m.checked_sub(nt)) {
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_line_gives_what_was_written_so_much_later() {
        // (none written in every third block)
        let mut all: Vec<f32> = Vec::new();
        let mut line = Line::new(1000);
        for (k, n) in [256, 1, 255, 100, 256, 37].into_iter().cycle().take(60).enumerate() {
            let v: Vec<f32> = (0..n).map(|i| (all.len() + i + 1) as f32).collect();
            let v = (k % 3 != 2).then_some(v);
            line.push(v.as_deref(), n);
            all.extend(v.unwrap_or(vec![0.0; n]));
            for delay in [0, 1, 255, 700] {
                let mut out = vec![0.5; n];
                line.add_delayed(delay, 2.0, &mut out);
                for (i, o) in out.iter().enumerate() {
                    let v = (all.len() + i).checked_sub(n + delay).map_or(0.0, |at| all[at]);
                    assert_eq!(*o, 0.5 + 2.0 * v, "block {k}, {delay}, {i}");
                }
            }
        }
    }

    #[test]
    fn a_ring_gives_what_was_written_silence_or_not() {
        // Blocks of any length, sounding or silent (for longer than it
        // holds), read as late as any delay: as from all that was ever
        // written; the same once emptied
        let mut ring = Ring::new(1000);
        let mut seed = 1u64;
        let mut any = |n: u64| {
            seed = seed.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            (seed >> 33) % n
        };
        for _ in 0..3 {
            let mut all: Vec<f32> = vec![0.0; 2000];
            ring.clear();
            let mut silent = 0;
            for k in 0..3000 {
                let n = 1 + any(256) as usize;
                silent = if silent > 0 { silent - 1 } else if any(12) == 0 { any(20) } else { 0 };
                let l: Vec<f32> = (0..n)
                    .map(|i| if silent > 0 { 0.0 } else { (k * 256 + i) as f32 }).collect();
                let r: Vec<f32> = l.iter().map(|v| -v).collect();
                ring.push(&l, &r);
                all.extend(&l);
                let delay = any(740) as usize;
                let want = &all[all.len() - delay - n..][..n];
                let (mut a, mut b) = (vec![0.0; n], vec![0.0; n]);
                ring.add_delayed(delay, n, &mut a, &mut b);
                assert!(a == want && b.iter().zip(want).all(|(b, w)| *b == -w), "{k}: {delay}, {n}");
                assert!(ring.sounds(delay, n) || want.iter().all(|&v| v == 0.0));
            }
        }
    }
}
