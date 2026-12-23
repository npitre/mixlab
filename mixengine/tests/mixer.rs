// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Transport and mixing: all tracks in sync, exact samples, gapless loops,
//! seeks, starvation pauses

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

use mixengine::cache::{Cache, Decoders, Layout, PAGE};
use mixengine::mixer::{BLOCK, Command, Cycle, LoopKind, Mixer, Status};
use mixengine::parallel::Pool;
use mixengine::queue::{self, Producer};
use mixengine::source::Source;
use mixengine::source::synth::SynthSource;

// Each track has its own pattern, so a track playing one frame off shows
fn t0(_c: usize, n: u64) -> f32 {
    ((n * 7) % 1000) as f32 / 4000.0
}
fn t1(c: usize, n: u64) -> f32 {
    ((n * 13 + c as u64 * 500) % 1000) as f32 / 4000.0
}
fn t2(_c: usize, n: u64) -> f32 {
    -(((n * 3) % 1000) as f32) / 4000.0
}

const LAT: usize = mixengine::dsp::LIMITER_LATENCY;

struct Rig {
    mixer: Mixer,
    tx: Producer<Command>,
    status: Arc<Status>,
    dec: Arc<Decoders>,
    frames: u64,
    seq: u64,
    /// Mixer output so far (left, right)
    out: (Vec<f32>, Vec<f32>),
    /// Position before each block
    starts: Vec<u64>,
}

impl Rig {
    fn new(frames: u64) -> Self {
        let sources: Vec<Box<dyn Source>> = vec![
            Box::new(SynthSource::new(1, 48000, frames, t0)),
            Box::new(SynthSource::new(2, 48000, frames, t1)),
            Box::new(SynthSource::new(1, 48000, frames - 1000, t2)),
        ];
        let layout = Layout::new(vec![1, 2, 1], frames);
        let cache = Arc::new(Cache::new(layout, 64 * 4 * 4 * PAGE));
        let playhead = Arc::new(AtomicU64::new(0));
        let dec = Decoders::new(cache.clone(), sources, 4 * PAGE as u64, playhead.clone());
        let (tx, rx) = queue::channel(64);
        let status = Arc::new(Status::new(3));
        let (gtx, _grx) = queue::channel(64);
        let mut mixer = Mixer::new(cache, rx, gtx, status.clone(), playhead, 48000, None);
        // (mixing threads, as an engine's)
        mixer.set_pool(Pool::new(None));
        Rig { mixer, tx, status, dec, frames, seq: 0, out: (Vec::new(), Vec::new()),
              starts: Vec::new() }
    }

    fn cmd(&mut self, c: Command) {
        assert!(self.tx.push(c));
    }

    fn seek(&mut self, frame: u64) {
        self.seq += 1;
        self.dec.lock().view.target = Some(frame);
        let seq = self.seq;
        self.cmd(Command::Seek(frame, seq));
    }

    /// Process blocks, decoding everything wanted before each one (or not)
    fn run(&mut self, blocks: usize, decode: bool) {
        for _ in 0..blocks {
            if decode {
                if self.status.seek_done.load(Ordering::Relaxed) == self.seq {
                    self.dec.lock().view.target = None;
                }
                self.dec.run_all();
            }
            self.starts.push(self.status.position.load(Ordering::Relaxed));
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            self.mixer.process(&mut l, &mut r);
            self.out.0.extend(l);
            self.out.1.extend(r);
        }
    }

    /// The mix of every track at frame n (unmuted, unity gain, centre)
    fn expected(&self, n: u64, mute: [bool; 3]) -> (f32, f32) {
        let (mut l, mut r) = (0f32, 0f32);
        if n >= self.frames {
            return (0.0, 0.0);
        }
        if !mute[0] {
            l += t0(0, n);
            r += t0(0, n);
        }
        if !mute[1] {
            l += t1(0, n);
            r += t1(1, n);
        }
        if !mute[2] && n < self.frames - 1000 {
            l += t2(0, n);
            r += t2(0, n);
        }
        (l, r)
    }

    /// Mixer output frame i (before the limiter's delay)
    fn at(&self, i: usize) -> (f32, f32) {
        (self.out.0[i + LAT], self.out.1[i + LAT])
    }

    fn check(&self, i: usize, n: u64, mute: [bool; 3]) {
        let (l, r) = self.at(i);
        let (el, er) = self.expected(n, mute);
        assert!((l - el).abs() < 1e-6 && (r - er).abs() < 1e-6,
                "output {i}: ({l}, {r}) expected frame {n}: ({el}, {er})");
    }
}

#[test]
fn plays_every_track_in_sync() {
    let mut rig = Rig::new(20 * PAGE as u64);
    rig.cmd(Command::Play);
    rig.run(200, true);
    // First block fades in, then exact samples from frame 0
    assert!(rig.at(10).0.abs() < rig.expected(10, [false; 3]).0.abs() + 1e-6);
    for i in BLOCK..199 * BLOCK - LAT {
        rig.check(i, i as u64, [false; 3]);
    }
    assert_eq!(rig.status.pauses.load(Ordering::Relaxed), 0);
}

#[test]
fn loops_are_gapless_and_exact() {
    let mut rig = Rig::new(20 * PAGE as u64);
    // A loop that does not align with blocks or pages
    let (s, e) = (PAGE as u64 - 1000, PAGE as u64 + 3333);
    rig.cmd(Command::Loop(s, e, LoopKind::Exact));
    rig.seek(s);
    rig.run(1, true);
    rig.cmd(Command::Play);
    rig.run(300, true);
    // Block 0 applies the seek, block 1 fades in; from block 2 on, the
    // output is the region repeated
    assert_eq!(rig.starts[1], s);
    let first = 2;
    let mut n = rig.starts[first];
    for i in first * BLOCK..299 * BLOCK - LAT {
        rig.check(i, n, [false; 3]);
        n += 1;
        if n == e {
            n = s;
        }
    }
}

#[test]
fn faded_loops_fade_out_at_their_end_and_in_at_their_start() {
    let mut rig = Rig::new(20 * PAGE as u64);
    let (s, e) = (PAGE as u64 - 1000, PAGE as u64 + 3333);
    rig.cmd(Command::Loop(s, e, LoopKind::Faded));
    rig.seek(s);
    rig.run(1, true);
    rig.cmd(Command::Play);
    rig.run(300, true);
    // Blocks play inside the region, never across its end; each pass
    // starts at its start again
    let first = 2;
    let wraps: Vec<usize> = (first + 1..299).filter(|&k| rig.starts[k] == s).collect();
    assert!(wraps.len() >= 3, "{wraps:?}");
    for (k, &start) in rig.starts.iter().enumerate().take(299).skip(first) {
        assert!(start >= s && start + BLOCK as u64 <= e, "block {k}");
    }
    for &k in &wraps {
        // The block before faded out, this one fades in: both near
        // silent where they join
        let (l, r) = rig.at(k * BLOCK - 1);
        assert!(l.abs() < 0.01 && r.abs() < 0.01, "fade out before block {k}");
        let (l, r) = rig.at(k * BLOCK);
        assert!(l.abs() < 0.01 && r.abs() < 0.01, "fade in at block {k}");
        // Exact samples between the fades
        let next = wraps.iter().find(|&&w| w > k).copied().unwrap_or(298);
        for i in (k + 1) * BLOCK..(next - 1) * BLOCK {
            rig.check(i, s + (i - k * BLOCK) as u64, [false; 3]);
        }
    }
}

#[test]
fn seeking_while_playing_switches_every_track() {
    let mut rig = Rig::new(400 * PAGE as u64);
    rig.cmd(Command::Play);
    rig.run(50, true);
    let target = 300 * PAGE as u64 + 123;
    rig.seek(target);
    // Not decoded yet: the old position keeps playing
    rig.run(3, false);
    for k in 50..52 {
        assert_eq!(rig.starts[k + 1], rig.starts[k] + BLOCK as u64);
    }
    rig.run(10, true);
    let switch = rig.starts.iter().position(|&p| p == target).expect("switched");
    // One faded block, then exact samples from the target
    for i in (switch + 1) * BLOCK..(switch + 8) * BLOCK {
        rig.check(i, target + (i - switch * BLOCK) as u64, [false; 3]);
    }
}

#[test]
fn starvation_pauses_all_tracks_and_resumes_exactly() {
    let mut rig = Rig::new(400 * PAGE as u64);
    rig.cmd(Command::Play);
    rig.run(10, true);
    // Stop decoding: the read-ahead runs out, then the mix pauses
    rig.run(600, false);
    assert!(rig.status.pauses.load(Ordering::Relaxed) >= 1);
    let paused_at = rig.status.position.load(Ordering::Relaxed);
    let silent_from = rig.starts.iter().position(|&p| p == paused_at).unwrap() + 1;
    for i in silent_from * BLOCK..600 * BLOCK {
        assert_eq!(rig.out.0[i + LAT.min(BLOCK)], 0.0);
    }
    // Decoding again: playback resumes at the exact frame, all tracks
    rig.run(20, true);
    let resumed = rig.starts.len() - 20;
    assert_eq!(rig.starts[resumed], paused_at);
    for i in (resumed + 1) * BLOCK..(resumed + 18) * BLOCK {
        rig.check(i, paused_at + (i - resumed * BLOCK) as u64, [false; 3]);
    }
    // Block silent_from - 1 starts at paused_at (silent), block
    // silent_from - 2 faded out; before it, the stream was continuous
    let last_full = silent_from - 2;
    for i in BLOCK..last_full * BLOCK {
        rig.check(i, i as u64, [false; 3]);
    }
}

#[test]
fn mute_is_instant() {
    let mut rig = Rig::new(20 * PAGE as u64);
    rig.cmd(Command::Play);
    rig.run(10, true);
    rig.cmd(Command::Mute(1, true));
    rig.run(10, true);
    for i in 11 * BLOCK..19 * BLOCK {
        rig.check(i, i as u64, [false, true, false]);
    }
    rig.cmd(Command::Mute(1, false));
    rig.run(10, true);
    for i in 21 * BLOCK..29 * BLOCK {
        rig.check(i, i as u64, [false; 3]);
    }
    assert_eq!(rig.status.pauses.load(Ordering::Relaxed), 0);
}

#[test]
fn stops_at_the_end() {
    let mut rig = Rig::new(3 * PAGE as u64);
    rig.seek(3 * PAGE as u64 - 1000);
    rig.run(1, true);
    rig.cmd(Command::Play);
    rig.run(20, true);
    assert!(rig.status.ended.load(Ordering::Relaxed));
    assert!(!rig.status.playing.load(Ordering::Relaxed));
    // Track 2 ends 1000 frames before the others: silence there
    rig.check(2 * BLOCK + 10, 3 * PAGE as u64 - 1000 + BLOCK as u64 + 10, [false; 3]);
}

#[test]
fn stop_fades_out_and_play_resumes_at_the_same_frame() {
    let mut rig = Rig::new(20 * PAGE as u64);
    rig.cmd(Command::Play);
    rig.run(10, true);
    rig.cmd(Command::Stop);
    rig.run(10, true);
    let stopped = rig.status.position.load(Ordering::Relaxed);
    assert_eq!(stopped, 11 * BLOCK as u64);
    for i in 12 * BLOCK..20 * BLOCK - LAT {
        assert_eq!(rig.out.0[i + LAT], 0.0);
    }
    rig.cmd(Command::Play);
    rig.run(10, true);
    for i in 21 * BLOCK..29 * BLOCK - LAT {
        rig.check(i, stopped + (i - 20 * BLOCK) as u64, [false; 3]);
    }
}

/// Play forward for `blocks`, then turn backward: returns the frame
/// backward playback starts from (exclusive)
fn forward_then_backward(rig: &mut Rig, blocks: usize) -> u64 {
    rig.mixer.set_out_cache(64 << 20);
    rig.cmd(Command::Play);
    rig.run(blocks, true);
    let turn = rig.status.position.load(Ordering::Relaxed);
    rig.cmd(Command::Reverse(true));
    turn
}

#[test]
fn plays_backward_what_was_played_until_the_cache_runs_out() {
    let mut rig = Rig::new(400 * PAGE as u64);
    let turn = forward_then_backward(&mut rig, 200);
    rig.run(400, true);
    // Block 200 fades out without moving, block 201 fades in backward,
    // then the frames before the turn, exactly, in reverse order
    assert_eq!(rig.starts[201], turn);
    for i in 202 * BLOCK..380 * BLOCK {
        let back = (i - 201 * BLOCK) as u64;
        rig.check(i, turn - 1 - back, [false; 3]);
    }
    for k in 202..380 {
        assert_eq!(rig.starts[k + 1], rig.starts[k] - BLOCK as u64);
    }
    // The first block (faded in) was not cached: playback stops before it,
    // and goes forward again from there
    assert!(rig.status.exhausted.load(Ordering::Relaxed));
    assert!(!rig.status.playing.load(Ordering::Relaxed));
    assert!(!rig.status.reverse.load(Ordering::Relaxed));
    let stopped = rig.status.position.load(Ordering::Relaxed);
    assert!(stopped >= BLOCK as u64 && stopped < 4 * BLOCK as u64, "stopped at {stopped}");
    rig.cmd(Command::Play);
    rig.run(10, true);
    let k = rig.starts.len() - 10;
    assert_eq!(rig.starts[k], stopped);
    assert_eq!(rig.starts[k + 5], stopped + 5 * BLOCK as u64);
}

#[test]
fn changing_the_mix_goes_forward_again() {
    let mut rig = Rig::new(400 * PAGE as u64);
    let turn = forward_then_backward(&mut rig, 100);
    rig.run(20, true);
    assert!(rig.status.reverse.load(Ordering::Relaxed));
    rig.cmd(Command::Mute(1, true));
    rig.run(20, true);
    assert!(!rig.status.reverse.load(Ordering::Relaxed));
    assert!(rig.status.playing.load(Ordering::Relaxed));
    // One block fades out backward, the next one fades in forward from
    // there, muted
    let at = rig.starts[121];
    assert!(at < turn);
    assert_eq!(rig.starts[120], at + BLOCK as u64);
    for i in 122 * BLOCK..139 * BLOCK {
        rig.check(i, at + (i - 121 * BLOCK) as u64, [false, true, false]);
    }
    // The cache was flushed: backward again only has what played since
    rig.cmd(Command::Reverse(true));
    rig.run(60, true);
    assert!(rig.status.exhausted.load(Ordering::Relaxed));
    assert!(rig.status.position.load(Ordering::Relaxed) > at);
}

#[test]
fn seeking_backward_lands_or_stops() {
    let mut rig = Rig::new(400 * PAGE as u64);
    let turn = forward_then_backward(&mut rig, 300);
    rig.run(10, true);
    // Within what was played: backward playback goes on from there
    let target = turn / 2 + 77;
    rig.seek(target);
    rig.run(10, true);
    // The block that lands fades in from the target at once
    let landed = rig.starts.iter().position(|&p| p == target - BLOCK as u64).expect("landed") - 1;
    for i in (landed + 1) * BLOCK..(landed + 8) * BLOCK {
        rig.check(i, target - 1 - (i - landed * BLOCK) as u64, [false; 3]);
    }
    assert!(rig.status.reverse.load(Ordering::Relaxed));
    // Beyond it: playback stops at the target
    let far = turn + 50 * PAGE as u64;
    rig.seek(far);
    rig.run(5, true);
    assert!(rig.status.exhausted.load(Ordering::Relaxed));
    assert!(!rig.status.playing.load(Ordering::Relaxed));
    assert_eq!(rig.status.position.load(Ordering::Relaxed), far);
    assert_eq!(rig.status.seek_done.load(Ordering::Relaxed), rig.seq);
}

#[test]
fn backward_then_forward_resumes_where_it_is() {
    let mut rig = Rig::new(400 * PAGE as u64);
    forward_then_backward(&mut rig, 100);
    rig.run(30, true);
    rig.cmd(Command::Reverse(false));
    rig.run(20, true);
    assert!(!rig.status.reverse.load(Ordering::Relaxed));
    let at = rig.starts[131];
    assert_eq!(rig.starts[130], at + BLOCK as u64);
    for i in 132 * BLOCK..149 * BLOCK {
        rig.check(i, at + (i - 131 * BLOCK) as u64, [false; 3]);
    }
    // Stopping while backward: playing again goes forward
    rig.cmd(Command::Reverse(true));
    rig.run(10, true);
    rig.cmd(Command::Stop);
    rig.run(3, true);
    assert!(!rig.status.reverse.load(Ordering::Relaxed));
    let stopped = rig.status.position.load(Ordering::Relaxed);
    rig.cmd(Command::Play);
    rig.run(5, true);
    assert!(rig.status.position.load(Ordering::Relaxed) > stopped);
}

#[test]
fn a_loop_played_backward_loops_backward() {
    let mut rig = Rig::new(20 * PAGE as u64);
    rig.mixer.set_out_cache(64 << 20);
    // A loop that does not align with blocks or pages
    let (s, e) = (PAGE as u64 - 1000, 2 * PAGE as u64 + 3333);
    rig.cmd(Command::Loop(s, e, LoopKind::Exact));
    rig.seek(s);
    rig.run(1, true);
    rig.cmd(Command::Play);
    // A few passes forward (the first one fades in: the next ones fill in
    // what it left out)
    rig.run(200, true);
    rig.cmd(Command::Reverse(true));
    rig.run(300, true);
    assert!(rig.status.reverse.load(Ordering::Relaxed));
    assert!(rig.status.playing.load(Ordering::Relaxed));
    assert!(!rig.status.exhausted.load(Ordering::Relaxed));
    // Past the turn (one block fading out, one fading in): the region
    // backward, over and over, across its wrap
    let first = 203;
    let mut n = rig.starts[first];
    let mut wraps = 0;
    for i in first * BLOCK..499 * BLOCK {
        if n == s {
            n = e;
            wraps += 1;
        }
        n -= 1;
        rig.check(i, n, [false; 3]);
    }
    assert!(wraps >= 3, "{wraps} wraps");
    // Forward again: still looping
    rig.cmd(Command::Reverse(false));
    rig.run(100, true);
    assert!(!rig.status.reverse.load(Ordering::Relaxed));
    assert!(rig.status.looping.load(Ordering::Relaxed));
    let p = rig.status.position.load(Ordering::Relaxed);
    assert!(p >= s && p < e, "at {p}");
}

#[test]
fn a_rendered_loop_replacing_playback_fades_it_out_then_waits() {
    let mut rig = Rig::new(20 * PAGE as u64);
    rig.mixer.set_out_cache(64 << 20);
    rig.cmd(Command::Play);
    rig.run(50, true);
    let at = rig.status.position.load(Ordering::Relaxed);
    rig.cmd(Command::Loop(PAGE as u64, 2 * PAGE as u64, LoopKind::Rendered));
    rig.seek(PAGE as u64);
    rig.run(10, true);
    // Block 50 fades the mix out where it was, then silence: nothing
    // rendered yet
    for i in 50 * BLOCK..51 * BLOCK - LAT {
        let (el, _) = rig.expected(at + (i - 50 * BLOCK) as u64, [false; 3]);
        let g = 1.0 - ((i - 50 * BLOCK) as f32 + 0.5) / BLOCK as f32;
        assert!((rig.at(i).0 - el * g).abs() < 1e-6, "fade out at {i}");
    }
    assert!((51 * BLOCK..60 * BLOCK - LAT).all(|i| rig.at(i) == (0.0, 0.0)));
    assert!(rig.status.playing.load(Ordering::Relaxed));
}

/// The position reported heard through a loop, against the frames
/// actually mixed, with an output latency: a faded loop's wrap is heard
/// when its frames are (it used to show the start a latency early, so
/// that a marker set or a stop then went to the loop's start)
#[test]
fn a_loop_s_wrap_is_heard_when_it_is_played() {
    for kind in [LoopKind::Exact, LoopKind::Faded] {
        let frames = 20 * PAGE as u64;
        let sources: Vec<Box<dyn Source>> = vec![Box::new(SynthSource::new(1, 48000, frames, t0))];
        let cache = Arc::new(Cache::new(Layout::new(vec![1], frames), 64 * 4 * 4 * PAGE));
        let playhead = Arc::new(AtomicU64::new(0));
        let dec = Decoders::new(cache.clone(), sources, 4 * PAGE as u64, playhead.clone());
        let (mut tx, rx) = queue::channel(64);
        let status = Arc::new(Status::new(1));
        let (gtx, grx) = queue::channel(64);
        let mut mixer = Mixer::new(cache, rx, gtx, status.clone(), playhead.clone(), 48000, None);
        mixer.set_out_cache(64 << 20);
        let (s, e) = (PAGE as u64 - 1000, PAGE as u64 + 3333);
        let lat = 1024u32;
        assert!(tx.push(Command::Loop(s, e, kind)));
        dec.lock().view.target = Some(s);
        assert!(tx.push(Command::Seek(s, 1)));
        let (mut starts, mut heard, mut clock) = (Vec::new(), Vec::new(), 0u64);
        for k in 0..201 {
            if k == 1 {
                assert!(tx.push(Command::Play));
            }
            if status.seek_done.load(Ordering::Relaxed) == 1 {
                dec.lock().view.target = None;
            }
            dec.run_all();
            starts.push(playhead.load(Ordering::Relaxed));
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            let cycle = Cycle { start_ns: 1_000_000_000 + clock * 1000, latency: lat };
            mixer.process_cycle(&mut l, &mut r, Some(cycle));
            if k > 0 {
                if let Some(h) = status.heard.read() {
                    heard.push((clock, h.at(None)));
                }
            }
            clock += BLOCK as u64;
        }
        drop(grx);
        // Output frame f, heard at a cycle's start, was mixed LIMITER_LATENCY
        // frames earlier, in block f / BLOCK (where blocks follow linearly)
        let la = mixengine::dsp::LIMITER_LATENCY as u64;
        let mut checked = 0;
        for &(clock, pos) in heard.iter().skip(30) {
            let mixed = clock - lat as u64 - la;
            let b = (mixed / BLOCK as u64) as usize;
            let (b0, b1) = (starts[b], starts.get(b + 1).copied().unwrap_or(0));
            if b1 != b0 + BLOCK as u64 {
                continue;
            }
            let truth = b0 + mixed % BLOCK as u64;
            assert!((pos as i64 - truth as i64).abs() <= 1, "{kind:?}: heard {pos}, played {truth}");
            checked += 1;
        }
        assert!(checked > 100, "{kind:?}: {checked}");
    }
}

#[test]
fn the_position_left_running_dry_during_a_seek_is_no_pause() {
    // Storage slow to answer: the seek takes long, the old position plays
    // on from its read-ahead and runs dry.  Silence, but not a pause:
    // nothing the listener waits for (the starvation pauses are left for
    // playback that ran dry)
    let mut rig = Rig::new(400 * PAGE as u64);
    rig.cmd(Command::Play);
    rig.run(10, true);
    let target = 300 * PAGE as u64 + 123;
    rig.seek(target);
    rig.run(600, false);
    assert!(rig.out.0[590 * BLOCK..600 * BLOCK].iter().all(|&x| x == 0.0), "ran dry");
    assert_eq!(rig.status.pauses.load(Ordering::Relaxed), 0);
    rig.run(10, true);
    assert!(rig.starts.contains(&target), "the seek landed");
    assert_eq!(rig.status.pauses.load(Ordering::Relaxed), 0);
}
