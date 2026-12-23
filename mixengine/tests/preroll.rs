// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! A start spread over blocks (priming, then the pre-roll), changed while
//! under way.  Spread only on a slow machine (a Raspberry Pi 5): on a fast
//! one, all of it fits in a block and nothing is tested.

mod common;

use std::sync::atomic::Ordering;
use std::time::Duration;

use common::*;
use mixengine::effects::EffectSpec;
use mixengine::engine::{BusSpec, Engine, TrackSpec};
use mixengine::mixer::BLOCK;

/// One block; whether it was spent priming
fn block(e: &Engine) -> (Vec<f32>, Vec<f32>, bool) {
    let status = e.status().unwrap();
    assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
    let primings = status.primings.load(Ordering::Relaxed);
    let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
    e.process(&mut l, &mut r).unwrap();
    (l, r, status.primings.load(Ordering::Relaxed) != primings)
}

/// Blocks until it plays, then `n` blocks of it (and their positions)
fn started(e: &Engine, n: usize) -> (Vec<f32>, Vec<f32>, Vec<u64>) {
    let status = e.status().unwrap();
    let (mut l, mut r, mut at) = (Vec::new(), Vec::new(), Vec::new());
    let mut waited = 0;
    while at.len() < n {
        let pos = status.position.load(Ordering::Relaxed);
        let (bl, br, priming) = block(e);
        if at.is_empty() && (priming || bl.iter().chain(&br).all(|&x| x == 0.0)) {
            waited += 1;
            assert!(waited < 20000, "never started");
            std::thread::sleep(Duration::from_micros(500));
            continue;
        }
        at.push(pos);
        l.extend(bl);
        r.extend(br);
    }
    (l, r, at)
}

#[test]
fn a_chain_changed_during_a_spread_preroll_is_primed() {
    // 16 tracks sending to a bus ahead of the longest latency; the bus's
    // chain replaced after each priming block in turn: the start as with
    // that chain from the first
    let tracks = 16;
    let dir = tmp_dir("preroll-changed");
    write_wav24(&dir.join("a.wav"), 1, 48000, 600_000, |_, n| ((n * 3) % (1 << 18)) as i32 + 1000);
    let max = mixengine::effects::DELAY_MAX as f32 - 1.0;
    let bus = |gain: f32| vec![EffectSpec::new("delay", &[1000.0]), EffectSpec::new("gain", &[gain])];
    let engine = |gain: f32| {
        let mut e = Engine::new(48000, 512 << 20, 1.0, 2);
        e.set_buses(vec![BusSpec { effects: bus(gain), ..Default::default() }]).unwrap();
        let specs: Vec<TrackSpec> = (0..tracks).map(|t| {
            let mut s = TrackSpec::new(dir.join("a.wav"));
            s.effects = vec![EffectSpec::send(0, -20.0), EffectSpec::new("delay", &[max]),
                             EffectSpec::new("gain", &[-(t as f32) - 20.0])];
            s
        }).collect();
        e.set_tracks(&specs).unwrap();
        e.seek(300_000).unwrap();
        e.play().unwrap();
        e
    };
    let reference = engine(-6.0);
    let (lb, rb, pb) = started(&reference, 80);
    let primed = reference.status().unwrap().primings.load(Ordering::Relaxed) as usize;
    let mut wrong = Vec::new();
    for k in 1..primed {
        let mut changed = engine(0.0);
        let status = changed.status().unwrap();
        let mut waited = 0;
        let mut audible = false;
        while (status.primings.load(Ordering::Relaxed) as usize) < k {
            let (l, _, priming) = block(&changed);
            if l.iter().any(|&x| x != 0.0) {
                audible = true;
                break;
            }
            if !priming {
                std::thread::sleep(Duration::from_micros(500));
            }
            waited += 1;
            assert!(waited < 20000, "never primed");
        }
        if audible {
            continue;           // (primed sooner this time)
        }
        changed.set_effects(tracks, bus(-6.0)).unwrap();
        let (la, ra, pa) = started(&changed, 80);
        let bad = (0..la.len()).filter(|&i| la[i] != lb[i] || ra[i] != rb[i]).count();
        if pa != pb || bad > 0 {
            wrong.push((k, bad, pa[0]));
        }
    }
    assert!(wrong.is_empty(), "changed after k blocks: (k, frames wrong, start) {wrong:?}");
}
