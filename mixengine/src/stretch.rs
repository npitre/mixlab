// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Playback speed with the pitch kept: Rubber Band on the master output
//! (see docs/technical/ENGINE_DESIGN.md, "Playback speed")
//!
//! The mixer feeds the stretcher blocks of BLOCK frames and takes from it
//! what the output needs.  Each block fed is recorded, so that the
//! playhead of the frame being heard can be told.
//!
//! Real time: Rubber Band allocates when created and when reset, so a
//! stretcher is created on the control side for each start
//! (Engine::set_speed from 1, Engine::play) and never reset by the mixer.
//!
//! No gap at the start: Rubber Band wants some audio before the first
//! frame (its preferred start pad), and its output begins with its start
//! delay.  The pad is the mix that preceded (the last frames played at
//! speed 1, or silence), and the start delay is dropped: the first frame
//! given out is the first one fed, right after what was heard.  Its
//! waveform does not join that one's, though (a phase vocoder keeps the
//! sound, not the phase), and it takes a few ms to reach its level: the
//! output fades over FADE frames from the first frames fed, as they are
//! (what speed 1 would have played next), into the stretched sound.  So
//! that the two do not cancel out where their phases differ, the stretched
//! sound is first aligned to the other (as WSOLA does): up to SHIFT more
//! of its first frames are dropped, as many as make the two most alike.
//!
//! Back to speed 1 likewise: the output fades from what the stretcher had
//! still to give into the mixer playing on directly from the position
//! heard.  The stretcher's sound must go on from its last frame given, so
//! the alignment moves the mixer's instead: the stretcher plays on alone
//! for up to SHIFT frames, as many as make the two most alike over the
//! fade, and the mixer starts there.  What the mixer will play is known
//! beforehand: it is what was fed to the stretcher from what is heard on
//! (`input`).

use std::os::raw::{c_double, c_float, c_int, c_uint, c_void};

use crate::dsp::dot;
use crate::mixer::BLOCK;

type State = *mut c_void;

const PROCESS_REAL_TIME: c_int = 0x0000_0001;
const CHANNELS_TOGETHER: c_int = 0x1000_0000;
const ENGINE_FINER: c_int = 0x2000_0000;

#[link(name = "rubberband")]
extern "C" {
    fn rubberband_new(rate: c_uint, channels: c_uint, options: c_int, time_ratio: c_double,
                      pitch_scale: c_double) -> State;
    fn rubberband_delete(s: State);
    fn rubberband_reset(s: State);
    fn rubberband_set_time_ratio(s: State, ratio: c_double);
    fn rubberband_get_preferred_start_pad(s: State) -> c_uint;
    fn rubberband_get_start_delay(s: State) -> c_uint;
    fn rubberband_set_max_process_size(s: State, samples: c_uint);
    fn rubberband_process(s: State, input: *const *const c_float, samples: c_uint, last: c_int);
    fn rubberband_available(s: State) -> c_int;
    fn rubberband_retrieve(s: State, output: *const *mut c_float, samples: c_uint) -> c_uint;
}

/// The fade into the stretched sound at the start, and how far it may be
/// shifted to match (see the top)
const FADE: usize = 2 * BLOCK;
const SHIFT: usize = BLOCK;

/// Input frames kept: more than the stretcher holds (its delay: 2048
/// frames out, 8192 in at speed 4) plus what the fade back to speed 1
/// needs
const INPUT: usize = 32768;

/// Input frames that get the stretcher through its first analysis (its
/// start pad and as much again), with room to spare
const WARM_UP: usize = 8192;

/// Blocks remembered: more than the stretcher can hold at the slowest
/// speed (its latency is well under a second)
const RING: usize = 1024;

/// A block fed to the stretcher
#[derive(Clone, Copy, Default)]
pub struct Fed {
    /// Playhead before and after the block
    pub from: u64,
    pub to: u64,
    pub audible: bool,
    /// A seek landed in this block: `to` is its target
    pub seek: bool,
}

pub struct Stretcher {
    state: State,
    speed: f64,
    /// Running (else idle: nothing fed, nothing given)
    running: bool,
    /// Its start pad fed (on its first run), and the output still to be
    /// dropped (its start delay)
    primed: bool,
    skip: usize,
    /// Faster than 1: the input played as it is first, while the
    /// stretcher catches up (see the top); how much of it was, and how
    /// much of the stretched sound (after the start delay) was dropped
    /// for it
    leading: bool,
    lead: u64,
    dropped: u64,
    /// The first output (FADE + SHIFT frames, aligned and faded into once
    /// there: `joined`), and how much of it was given
    head: [Vec<f32>; 2],
    joined: bool,
    head_at: usize,
    /// Leaving: what it had still to give (FADE + SHIFT frames, `tail_len`
    /// of them known), how many of them were given, and how many it plays
    /// alone before the fade
    tail: [Vec<f32>; 2],
    tail_len: usize,
    tail_at: usize,
    tail_shift: usize,
    /// The last INPUT frames fed (a ring, by input frame)
    input: [Vec<f32>; 2],
    /// Frames fed since priming, and output given since, in input frames
    fed: u64,
    heard: f64,
    ring: Vec<Fed>,
    scratch: [Vec<f32>; 2],
}

// The state is only used by one thread at a time (created on the control
// side, then owned by the mixer)
unsafe impl Send for Stretcher {}

/// The mixer side: renders the next BLOCK frames of the mix (after the
/// limiter) and says what they were
pub trait Feed {
    fn feed(&mut self, l: &mut [f32], r: &mut [f32]) -> Fed;

    /// The frames that preceded the next block, from `back` frames before
    /// it on (silence where not known)
    fn preceding(&self, _back: usize, l: &mut [f32], r: &mut [f32]) {
        l.fill(0.0);
        r.fill(0.0);
    }
}

/// The input kept (a ring of INPUT frames) from a frame on, into `out`
fn from_ring(ring: &[f32], frame: u64, out: &mut [f32]) {
    let at = (frame % INPUT as u64) as usize;
    let first = out.len().min(INPUT - at);
    let (a, b) = out.split_at_mut(first);
    a.copy_from_slice(&ring[at..at + first]);
    b.copy_from_slice(&ring[..b.len()]);
}

/// The input over a fade that starts at a frame
fn to_fade(input: &[Vec<f32>; 2], frame: u64) -> [[f32; FADE]; 2] {
    let mut out = [[0.0; FADE]; 2];
    for (o, x) in out.iter_mut().zip(input) {
        from_ring(x, frame, o);
    }
    out
}

/// Where in the stretched sound, `most` frames from its start at most, it
/// is most like the input over a fade (the first such place)
fn best_shift(input: &[[f32; FADE]; 2], stretched: &[Vec<f32>; 2], most: usize) -> usize {
    let mut best = (0, f32::MIN);
    for e in 0..=most {
        let like = dot(&input[0], &stretched[0][e..e + FADE])
            + dot(&input[1], &stretched[1][e..e + FADE]);
        if like > best.1 {
            best = (e, like);
        }
    }
    best.0
}

impl Stretcher {
    /// A stretcher for a speed (allocates: on the control side), primed
    /// on its first run
    pub fn new(rate: u32, speed: f64) -> Self {
        let options = PROCESS_REAL_TIME | ENGINE_FINER | CHANNELS_TOGETHER;
        let state = unsafe { rubberband_new(rate, 2, options, 1.0 / speed, 1.0) };
        assert!(!state.is_null(), "rubberband_new failed");
        unsafe {
            rubberband_set_max_process_size(state, BLOCK as c_uint);
            // Its first analysis takes milliseconds (setting up, once):
            // done here on silence, then forgotten, so that starting in
            // real time costs only the frames it must compute (the start
            // delay dropped: a few blocks)
            let mut buf = vec![0.0f32; BLOCK];
            let mut fed = 0;
            while fed < WARM_UP || rubberband_available(state) > 0 {
                let available = rubberband_available(state).max(0) as usize;
                if available > 0 {
                    let outs = [buf.as_mut_ptr(), buf.as_mut_ptr()];
                    rubberband_retrieve(state, outs.as_ptr(), available.min(BLOCK) as c_uint);
                    buf.fill(0.0);
                } else {
                    let ins = [buf.as_ptr(), buf.as_ptr()];
                    rubberband_process(state, ins.as_ptr(), BLOCK as c_uint, 0);
                    fed += BLOCK;
                }
            }
            rubberband_reset(state);
        }
        Stretcher { state, speed, running: true, primed: false, skip: 0,
                    leading: false, lead: 0, dropped: 0,
                    head: [vec![0.0; FADE + SHIFT], vec![0.0; FADE + SHIFT]], joined: false,
                    head_at: FADE + SHIFT,
                    tail: [vec![0.0; FADE + SHIFT], vec![0.0; FADE + SHIFT]], tail_len: 0,
                    tail_at: 0, tail_shift: 0,
                    input: [vec![0.0; INPUT], vec![0.0; INPUT]], fed: 0, heard: 0.0,
                    ring: vec![Fed::default(); RING],
                    scratch: [vec![0.0; BLOCK], vec![0.0; BLOCK]] }
    }

    /// Feed the start pad (what preceded), and drop the start delay from
    /// the output: see the top
    fn prime(&mut self, feed: &dyn Feed) {
        self.primed = true;
        let mut back = unsafe { rubberband_get_preferred_start_pad(self.state) } as usize;
        while back > 0 {
            let n = back.min(BLOCK);
            let [a, b] = &mut self.scratch;
            feed.preceding(back, &mut a[..n], &mut b[..n]);
            let ins = [a.as_ptr(), b.as_ptr()];
            unsafe { rubberband_process(self.state, ins.as_ptr(), n as c_uint, 0) };
            back -= n;
        }
        self.skip = unsafe { rubberband_get_start_delay(self.state) } as usize;
        self.leading = self.speed > 1.0;
    }

    /// Whether the stretched sound has caught up with the input played as
    /// it is (none below speed 1), and can be joined
    fn caught_up(&self) -> bool {
        self.skip == 0 && self.dropped as f64 * self.speed >= self.lead as f64
    }

    /// Drop what comes out of the stretcher before the stretched sound
    /// can be joined (its start delay, and what was played as it is
    /// meanwhile), and make sure enough of it is there to join: at most
    /// `budget` output frames' worth of work (the work is in feeding: a
    /// block counts as what it gives out; taking the output is a copy)
    fn catch_up(&mut self, feed: &mut dyn Feed, budget: usize) {
        let mut spent = 0;
        while spent < budget {
            let available = unsafe { rubberband_available(self.state) }.max(0) as usize;
            let behind = if self.skip > 0 {
                self.skip
            } else {
                (self.lead as f64 / self.speed).ceil() as usize
                    - (self.dropped as usize).min((self.lead as f64 / self.speed).ceil() as usize)
            };
            if behind == 0 && available >= FADE + SHIFT
                && self.fed >= self.lead + FADE as u64 {
                return;
            }
            if behind > 0 && available > 0 {
                let k = available.min(behind).min(BLOCK);
                let [a, b] = &mut self.scratch;
                let outs = [a.as_mut_ptr(), b.as_mut_ptr()];
                let got = unsafe { rubberband_retrieve(self.state, outs.as_ptr(), k as c_uint) }
                    as usize;
                if self.skip > 0 {
                    self.skip -= got;
                } else {
                    self.dropped += got as u64;
                }
                if got == 0 {
                    break;
                }
                continue;
            }
            self.feed_block(feed);
            spent += (BLOCK as f64 / self.speed) as usize + 1;
        }
    }

    pub fn speed(&self) -> f64 {
        self.speed
    }

    pub fn set_speed(&mut self, speed: f64) {
        self.speed = speed;
        if speed != 1.0 {
            unsafe { rubberband_set_time_ratio(self.state, 1.0 / speed) };
        }
    }

    /// Whether the output goes through the stretcher (else the mixer
    /// plays directly)
    pub fn running(&self) -> bool {
        self.running
    }

    /// The block holding input frame `index` (since priming)
    fn block_of(&self, index: u64) -> Option<&Fed> {
        let b = index / BLOCK as u64;
        let newest = self.fed / BLOCK as u64;
        if b >= newest || newest - b > RING as u64 {
            return None;
        }
        Some(&self.ring[(b % RING as u64) as usize])
    }

    /// The playhead heard now (None: not known, or silence).  A seek fed
    /// but not heard yet counts as heard: its target.
    pub fn heard_position(&self) -> Option<u64> {
        self.heard_run(0).map(|(p, _)| p)
    }

    /// The playhead `delay` input frames before what is heard now, and
    /// its rate (output frames per frame: the speed, negative backward;
    /// 0 for a seek not heard yet, at its target)
    pub fn heard_run(&self, delay: u64) -> Option<(u64, f64)> {
        if !self.running || self.heard < delay as f64 {
            return None;
        }
        let index = self.heard as u64 - delay;
        let mut b = index / BLOCK as u64 * BLOCK as u64;
        let mut seek = None;
        while let Some(fed) = self.block_of(b) {
            if fed.seek {
                seek = Some(fed.to);
            }
            b += BLOCK as u64;
        }
        if let Some(target) = seek {
            return Some((target, 0.0));
        }
        let fed = self.block_of(index)?;
        if !fed.audible {
            return None;
        }
        // (the input as it is, before the stretched sound is joined)
        let speed = if self.joined { self.speed } else { 1.0 };
        let rate = if fed.to < fed.from { -speed } else { speed };
        // Within the block, linearly; a block that wrapped (a loop) is
        // not linear: its start
        if fed.to != fed.from + BLOCK as u64 && fed.from != fed.to + BLOCK as u64 {
            return Some((fed.from, rate));
        }
        let k = (index % BLOCK as u64) as f64 / BLOCK as f64;
        let (from, to) = (fed.from as f64, fed.to as f64);
        Some(((from + (to - from) * k).round() as u64, rate))
    }

    /// The start of the stretched sound: FADE + SHIFT frames of it taken,
    /// aligned to the input as it is from what was played of it on (`lead`:
    /// none below speed 1) and faded into from it (see the top)
    fn join(&mut self) {
        let [l, r] = &mut self.head;
        let outs = [l.as_mut_ptr(), r.as_mut_ptr()];
        let got = unsafe { rubberband_retrieve(self.state, outs.as_ptr(),
                                               (FADE + SHIFT) as c_uint) } as usize;
        l[got..].fill(0.0);
        r[got..].fill(0.0);
        // Shifted to be most like the input as it is, over the fade
        let input = to_fade(&self.input, self.lead);
        let e = best_shift(&input, &self.head, SHIFT);
        let [l, r] = &mut self.head;
        for i in 0..FADE {
            let g = 0.5 - 0.5 * (std::f32::consts::PI * (i as f32 + 0.5) / FADE as f32).cos();
            l[e + i] = input[0][i] * (1.0 - g) + l[e + i] * g;
            r[e + i] = input[1][i] * (1.0 - g) + r[e + i] * g;
        }
        // Heard from there: what was dropped, and the shift
        self.heard = (self.dropped + e as u64) as f64 * self.speed;
        self.head_at = e;
        self.joined = true;
    }

    /// Whether everything audible fed has been given out
    fn drained(&self) -> bool {
        if self.heard < 0.0 {
            return false;
        }
        let mut index = self.heard as u64;
        while let Some(fed) = self.block_of(index) {
            if fed.audible {
                return false;
            }
            index += BLOCK as u64;
        }
        true
    }

    /// Fill out_l/out_r with the stretched mix.  `idle`: the transport is
    /// silent and stays so; once the sound fed has been given out, the
    /// stretcher stops running (returns false: the caller plays the
    /// rest directly), and goes on where it was when needed again
    /// (Engine::play sends a fresh one anyway, which starts faster).
    pub fn process(&mut self, out_l: &mut [f32], out_r: &mut [f32], idle: bool,
                   feed: &mut dyn Feed) -> bool {
        if !self.running {
            if idle {
                return false;
            }
            self.running = true;
        } else if idle && self.drained() {
            self.running = false;
            return false;
        }
        if !self.primed {
            self.prime(feed);
        }
        let n = out_l.len();
        if !self.joined && self.leading {
            // Catching up a little each time, the input playing as it is:
            // what it costs most is the mix fed (budget * speed frames), at
            // most 3 times what speed 1 would mix
            self.catch_up(feed, (3.0 * n as f64 / self.speed) as usize);
        }
        let mut done = 0;
        while done < n {
            if !self.joined {
                if !self.leading {
                    self.catch_up(feed, usize::MAX);
                }
                let available = unsafe { rubberband_available(self.state) }.max(0) as usize;
                if self.caught_up() && available >= FADE + SHIFT
                    && self.fed >= self.lead + FADE as u64 {
                    self.join();
                    continue;
                }
                // The input as it is, meanwhile
                if self.fed <= self.lead {
                    self.feed_block(feed);
                }
                let k = ((self.fed - self.lead) as usize).min(n - done)
                    .min(INPUT - (self.lead % INPUT as u64) as usize);
                let at = (self.lead % INPUT as u64) as usize;
                out_l[done..done + k].copy_from_slice(&self.input[0][at..at + k]);
                out_r[done..done + k].copy_from_slice(&self.input[1][at..at + k]);
                self.lead += k as u64;
                self.heard += k as f64;
                done += k;
                continue;
            }
            let available = unsafe { rubberband_available(self.state) }.max(0) as usize;
            if self.head_at < FADE + SHIFT {
                let k = (FADE + SHIFT - self.head_at).min(n - done);
                let at = self.head_at;
                out_l[done..done + k].copy_from_slice(&self.head[0][at..at + k]);
                out_r[done..done + k].copy_from_slice(&self.head[1][at..at + k]);
                self.head_at += k;
                done += k;
                self.heard += k as f64 * self.speed;
                continue;
            }
            if available > 0 && self.joined {
                let k = available.min(n - done);
                let outs = [out_l[done..].as_mut_ptr(), out_r[done..].as_mut_ptr()];
                let got = unsafe { rubberband_retrieve(self.state, outs.as_ptr(), k as c_uint) }
                    as usize;
                done += got;
                self.heard += got as f64 * self.speed;
                if got == 0 {
                    break;
                }
                continue;
            }
            // Needs more input: the next block of the mix
            self.feed_block(feed);
        }
        out_l[done..].fill(0.0);
        out_r[done..].fill(0.0);
        true
    }

    /// Feed the next block of the mix
    fn feed_block(&mut self, feed: &mut dyn Feed) {
        {
            let [a, b] = &mut self.scratch;
            let fed = feed.feed(a, b);
            let at = (self.fed % INPUT as u64) as usize;
            self.input[0][at..at + BLOCK].copy_from_slice(a);
            self.input[1][at..at + BLOCK].copy_from_slice(b);
            let i = ((self.fed / BLOCK as u64) % RING as u64) as usize;
            self.ring[i] = fed;
            let ins = [a.as_ptr(), b.as_ptr()];
            unsafe { rubberband_process(self.state, ins.as_ptr(), BLOCK as c_uint, 0) };
            self.fed += BLOCK as u64;
        }
    }

    /// Leave (back to speed 1): returns the playhead heard (None:
    /// silence), from where the mixer plays on directly, and how many
    /// frames of what the stretcher had still to give come before the
    /// mixer's sound (at most `most`): `blend_out` then fades from it into
    /// the mixer's.  `tail`: false when a seek is pending (taking more of
    /// the stretcher would feed it, and so land the seek): no fade then,
    /// the seek fades in by itself.  Bypassed afterwards.
    pub fn finish(&mut self, feed: &mut dyn Feed, most: usize, tail: bool)
                  -> (Option<u64>, usize) {
        let heard = self.heard_position();
        self.tail_len = 0;
        self.tail_at = 0;
        self.tail_shift = 0;
        if !self.running {
            return (heard, 0);
        }
        self.running = false;
        if heard.is_none() || (!self.joined && self.lead == 0) || !tail {
            return (heard, 0);
        }
        // The input frame heard: the mixer's sound from it on is known
        let h = self.heard as u64;
        let want = FADE + SHIFT;
        if !self.joined {
            // Still playing the input as it is: that goes on
            while self.fed < self.lead + want as u64 {
                self.feed_block(feed);
            }
            for (t, x) in self.tail.iter_mut().zip(&self.input) {
                from_ring(x, self.lead, t);
            }
            self.tail_len = want;
            return (heard, 0);
        }
        // What is left of the start, then more
        let from_head = FADE + SHIFT - self.head_at;
        for (t, x) in self.tail.iter_mut().zip(&self.head) {
            t[..from_head].copy_from_slice(&x[self.head_at..]);
        }
        self.head_at = FADE + SHIFT;
        let mut got = from_head;
        while got < want {
            let available = unsafe { rubberband_available(self.state) }.max(0) as usize;
            if available == 0 {
                self.feed_block(feed);
                continue;
            }
            let k = available.min(want - got);
            let [l, r] = &mut self.tail;
            let outs = [l[got..].as_mut_ptr(), r[got..].as_mut_ptr()];
            let n = unsafe { rubberband_retrieve(self.state, outs.as_ptr(), k as c_uint) } as usize;
            if n == 0 {
                break;
            }
            got += n;
        }
        self.tail_len = got;
        if got < want {
            return (heard, 0);
        }
        // How long the stretcher plays alone: the mixer's sound most like
        // its own over the fade (when that sound is still known)
        while self.fed < h + FADE as u64 {
            self.feed_block(feed);
        }
        if self.fed - h <= INPUT as u64 {
            self.tail_shift = best_shift(&to_fade(&self.input, h), &self.tail, SHIFT.min(most));
        }
        (heard, self.tail_shift)
    }

    /// Whether leaving, the output still fading out of the stretcher's
    pub fn blending(&self) -> bool {
        self.tail_len >= FADE + SHIFT && self.tail_at < self.tail_shift + FADE
    }

    /// The next frames of the output (l/r) faded from what the stretcher
    /// had still to give into the mixer's sound there (which starts after
    /// the first `finish` said: see the top)
    pub fn blend_out(&mut self, l: &mut [f32], r: &mut [f32]) {
        if !self.blending() {
            return;
        }
        let [tl, tr] = &self.tail;
        let e = self.tail_shift;
        let n = l.len().min(e + FADE - self.tail_at);
        for i in 0..n {
            let j = self.tail_at + i;
            let g = if j < e {
                0.0
            } else {
                let k = (j - e) as f32 + 0.5;
                0.5 - 0.5 * (std::f32::consts::PI * k / FADE as f32).cos()
            };
            l[i] = tl[j] * (1.0 - g) + l[i] * g;
            r[i] = tr[j] * (1.0 - g) + r[i] * g;
        }
        self.tail_at += n;
    }

}

impl Drop for Stretcher {
    fn drop(&mut self) {
        unsafe { rubberband_delete(self.state) };
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A sine, and the playhead moving one frame per frame
    struct Sine {
        pos: u64,
    }

    fn sine(pos: i64) -> f32 {
        (2.0 * std::f64::consts::PI * 440.0 * pos as f64 / 48000.0).sin() as f32 * 0.5
    }

    impl Feed for Sine {
        fn feed(&mut self, l: &mut [f32], r: &mut [f32]) -> Fed {
            let from = self.pos;
            for i in 0..l.len() {
                l[i] = sine(self.pos as i64 + i as i64);
                r[i] = l[i];
            }
            self.pos += l.len() as u64;
            Fed { from, to: self.pos, audible: true, seek: false }
        }

        fn preceding(&self, back: usize, l: &mut [f32], r: &mut [f32]) {
            for i in 0..l.len() {
                l[i] = sine(self.pos as i64 - back as i64 + i as i64);
                r[i] = l[i];
            }
        }
    }

    #[test]
    fn the_shift_is_where_the_sounds_are_alike() {
        // Noise in the ring, from near its end on (it wraps in the fade);
        // the stretched sound is the same, later by `shift`
        let mut x = 1u32;
        let mut noise = |n: usize| -> Vec<f32> {
            (0..n).map(|_| {
                x = x.wrapping_mul(1664525).wrapping_add(1013904223);
                (x >> 8) as f32 / 16777216.0 - 0.5
            }).collect()
        };
        let input = [noise(INPUT), noise(INPUT)];
        let start = 3 * INPUT as u64 - 100;
        let fade = to_fade(&input, start);
        for i in 0..FADE {
            let at = ((start + i as u64) % INPUT as u64) as usize;
            assert_eq!([fade[0][i], fade[1][i]], [input[0][at], input[1][at]]);
        }
        for shift in [0, 1, 77, SHIFT] {
            let mut stretched = [noise(FADE + SHIFT), noise(FADE + SHIFT)];
            for (s, f) in stretched.iter_mut().zip(&fade) {
                s[shift..shift + FADE].copy_from_slice(f);
            }
            assert_eq!(best_shift(&fade, &stretched, SHIFT), shift);
            assert!(best_shift(&fade, &stretched, 50) <= 50);
        }
        // Silence: no shift
        assert_eq!(best_shift(&fade, &[vec![0.0; FADE + SHIFT], vec![0.0; FADE + SHIFT]], SHIFT), 0);
    }

    #[test]
    fn the_sound_goes_on_at_once() {
        // Played at speed 1 until frame 48000, then at another speed: the
        // output goes on from there, without a gap
        for speed in [0.25, 0.5, 0.8, 1.19, 1.5, 2.0, 3.0, 4.0] {
            let mut s = Stretcher::new(48000, speed);
            let mut feed = Sine { pos: 48000 };
            let (mut l, mut r) = (vec![0f32; 256], vec![0f32; 256]);
            // Joined to what was heard: no step larger than the sine's own
            // (0.029 a frame at most)
            let mut last = sine(47999);
            for k in 0..64 {
                assert!(s.process(&mut l, &mut r, false, &mut feed));
                for (i, &x) in l.iter().enumerate() {
                    assert!((x - last).abs() < 0.045, "speed {speed}, block {k}, frame {i}: \
                             {last} then {x}");
                    last = x;
                }
                // At the sine's level from the start: no dip in the fade
                let rms = (l.iter().map(|x| (x * x) as f64).sum::<f64>() / 256.0).sqrt();
                assert!(rms > 0.32 && rms < 0.38, "speed {speed}, block {k}: rms {rms}");
            }
            // Heard: faster, what was played as it is first (the lead-in,
            // well under 0.2 s), then stretched; and what was dropped to
            // align it, at most SHIFT frames out
            let heard = s.heard_position().unwrap();
            assert!(s.joined, "speed {speed}: not joined");
            let lead = s.lead as f64;
            assert!(lead == 0.0 || speed > 1.0 && lead < 8192.0, "speed {speed}: lead {lead}");
            let want = 48000.0 + lead + (16384.0 - lead) * speed;
            let over = heard as f64 - want;
            assert!(over > -2.0 && over < (SHIFT + 1) as f64 * speed + 2.0,
                    "speed {speed}: heard {heard}, {want} (lead {lead})");
        }
    }

    #[test]
    fn slower_takes_less_input_and_reports_what_is_heard() {
        let mut s = Stretcher::new(48000, 0.5);
        let mut feed = Sine { pos: 0 };
        let (mut l, mut r) = (vec![0f32; 1024], vec![0f32; 1024]);
        let mut energy = 0.0;
        for _ in 0..200 {
            assert!(s.process(&mut l, &mut r, false, &mut feed));
            energy += l.iter().map(|x| (x * x) as f64).sum::<f64>();
        }
        // 204800 frames out at half speed: 102400 in (and what was dropped
        // at the start to align it, at most SHIFT frames out), plus what
        // the stretcher holds
        let heard = s.heard_position().unwrap() as i64;
        assert!(heard > 102_398 && heard < 102_402 + SHIFT as i64 / 2, "heard {heard}");
        assert!(feed.pos as i64 > heard && feed.pos as i64 - heard < 48000, "fed {}", feed.pos);
        // The sound has the sine's level (rms 0.35)
        let rms = (energy / 204_800.0).sqrt();
        assert!((rms - 0.354).abs() < 0.05, "rms {rms}");
        // Idle: stops once drained
        struct Silence(u64);
        impl Feed for Silence {
            fn feed(&mut self, l: &mut [f32], r: &mut [f32]) -> Fed {
                l.fill(0.0);
                r.fill(0.0);
                Fed { from: self.0, to: self.0, audible: false, seek: false }
            }
        }
        let mut silence = Silence(feed.pos);
        let mut calls = 0;
        while s.process(&mut l, &mut r, true, &mut silence) {
            calls += 1;
            assert!(calls < 200);
        }
        assert!(!s.running());
    }
}


