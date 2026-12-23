// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Concurrency stress test: real decoder threads filling a small cache
//! (constant eviction and buffer reuse) while the mixer runs flat out with
//! random seeks and loops.  Every block played in full must hold exactly
//! the expected samples: a buffer reused while the real-time side still
//! reads it, a row published too early or a wrong page would show.

use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

use mixengine::cache::{Cache, Decoders, Layout, PAGE};
use mixengine::dsp::LIMITER_LATENCY;
use mixengine::effects::Chain;
use mixengine::mixer::{BLOCK, Command, LoopKind, Mixer, Status};
use mixengine::parallel::Pool;
use mixengine::queue;
use mixengine::source::Source;
use mixengine::source::synth::SynthSource;

fn t0(_c: usize, n: u64) -> f32 {
    ((n * 7) % 1009) as f32 / 8192.0
}
fn t1(c: usize, n: u64) -> f32 {
    ((n * 13 + c as u64 * 501) % 997) as f32 / 8192.0
}
fn t2(_c: usize, n: u64) -> f32 {
    -(((n * 3) % 1013) as f32) / 8192.0
}

fn expected(n: u64, frames: u64) -> (f32, f32) {
    if n >= frames {
        return (0.0, 0.0);
    }
    (t0(0, n) + t1(0, n) + t2(0, n), t0(0, n) + t1(1, n) + t2(0, n))
}

/// Small deterministic generator (no dependency)
struct Rng(u64);
impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 << 13;
        self.0 ^= self.0 >> 7;
        self.0 ^= self.0 << 17;
        self.0
    }
}

#[test]
fn decoders_and_mixer_under_pressure() {
    // (this thread mixes as the callback would: as its helpers do)
    let _ftz = mixengine::dsp::NoDenormals::new();
    let frames = 300 * PAGE as u64;
    let sources: Vec<Box<dyn Source>> = vec![
        Box::new(SynthSource::new(1, 48000, frames, t0)),
        Box::new(SynthSource::new(2, 48000, frames, t1)),
        Box::new(SynthSource::new(1, 48000, frames, t2)),
    ];
    let layout = Layout::new(vec![1, 2, 1], frames);
    let row_bytes = layout.row_floats() * 4;
    // 12 rows: read-ahead of 4, the rest evicted all the time
    let cache = Arc::new(Cache::new(layout, 12 * row_bytes));
    cache.rt_active.store(true, Ordering::SeqCst);
    let playhead = Arc::new(AtomicU64::new(0));
    let dec = Decoders::new(cache.clone(), sources, 4 * PAGE as u64, playhead.clone());
    let workers = dec.spawn_workers(4);
    let (mut tx, rx) = queue::channel(64);
    let (gtx, _grx) = queue::channel(64);
    let status = Arc::new(Status::with_seek_done(3, dec.seek_done.clone()));
    let chains = [1, 2, 1].iter().map(|&c| Chain::new(&[], c, 48000)).collect();
    let mut mixer = Mixer::new(cache.clone(), rx, gtx, status.clone(), playhead, 48000, Some(chains));
    // (mixing threads, as an engine's)
    mixer.set_pool(Pool::new(None));
    tx.push(Command::Play);

    let lat = LIMITER_LATENCY;
    let mut rng = Rng(0x9e3779b97f4a7c15);
    let mut seq = 0;
    let (mut out_l, mut out_r) = (Vec::new(), Vec::new());
    let mut starts = Vec::new();
    let mut looping: Vec<Option<(u64, u64)>> = Vec::new();
    // Starvation pauses so far, before each block (a pause fades out, and
    // may fade back in at once without the position stopping)
    let mut pauses = Vec::new();
    let mut current_loop = None;
    let blocks = 40_000;
    for i in 0..blocks {
        if i % 97 == 0 {
            // Random seek; sometimes a loop around it, sometimes no loop
            let target = rng.next() % (frames - 2 * PAGE as u64);
            seq += 1;
            {
                let mut s = dec.lock();
                s.view.target = Some(target);
                s.target_seq = seq;
                match rng.next() % 3 {
                    0 => {
                        let len = 3000 + rng.next() % (2 * PAGE as u64);
                        s.view.looping = Some((target, target + len));
                        current_loop = Some((target, target + len));
                        tx.push(Command::Loop(target, target + len, LoopKind::Exact));
                    }
                    1 => {
                        s.view.looping = None;
                        current_loop = None;
                        tx.push(Command::Unloop);
                    }
                    _ => {}
                }
            }
            dec.notify();
            tx.push(Command::Seek(target, seq));
        }
        starts.push(status.position.load(Ordering::Relaxed));
        looping.push(current_loop);
        pauses.push(status.pauses.load(Ordering::Relaxed));
        let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
        mixer.process(&mut l, &mut r);
        out_l.extend(l);
        out_r.extend(r);
        // Run at about 50 times real time (a block is 5.3 ms of audio),
        // and when the mix starves leave the decoders a little more time,
        // as the next real callback would
        let starved = status.pauses.load(Ordering::Relaxed) != pauses[i];
        std::thread::sleep(std::time::Duration::from_micros(if starved { 1000 } else { 100 }));
    }
    dec.stop_workers(workers);

    // Check every block played in full: the blocks before and after it
    // continue it (no fade, no seek, no pause), without loop wrap inside
    let mut checked = 0;
    for i in 1..blocks - 2 {
        let s = starts[i];
        let lp = looping[i];
        let wraps = |a: u64, b: u64| lp.is_some_and(|(_, e)| a < e && a + BLOCK as u64 > e)
            || lp.is_some_and(|(ls, _)| b == ls && a != ls);
        let next = |a: u64| match lp {
            Some((ls, e)) if a + BLOCK as u64 >= e && a < e => ls + (a + BLOCK as u64 - e),
            _ => a + BLOCK as u64,
        };
        if starts[i - 1] + BLOCK as u64 != s || next(s) != starts[i + 1]
            || next(starts[i + 1]) != starts[i + 2] || wraps(s, starts[i + 1])
            || looping[i - 1] != lp || looping[i + 1] != lp
            || pauses[i - 1] != pauses[i + 2]
        {
            continue;
        }
        for j in 0..BLOCK {
            let k = i * BLOCK + j + lat;
            let (el, er) = expected(s + j as u64, frames);
            assert!((out_l[k] - el).abs() < 1e-6 && (out_r[k] - er).abs() < 1e-6,
                    "block {i} frame {}: ({}, {}) expected ({el}, {er})", s + j as u64,
                    out_l[k], out_r[k]);
        }
        checked += 1;
    }
    let (decoded, evicted) = { let s = dec.lock(); (s.decoded, s.evicted) };
    println!("{checked} of {blocks} blocks checked; {} pauses; {decoded} pages decoded, \
              {evicted} rows evicted", status.pauses.load(Ordering::Relaxed));
    assert!(checked > blocks / 10, "too few blocks played in full: {checked}");
    assert!(evicted > 100, "eviction was not exercised");
}
