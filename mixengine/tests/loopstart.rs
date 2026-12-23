// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! A start in a loop near the project's start, its priming reading back
//! from the loop's end (sends ahead of the longest latency): the first
//! pass as the second, once the loop wrapped.  (The start waits for those
//! frames decoded, be551b4: not seen missing, even on a Raspberry Pi 5,
//! the decoders fetching them before what is ahead.)

mod common;

use std::sync::atomic::Ordering;
use std::time::Duration;

use common::*;
use mixengine::effects::EffectSpec;
use mixengine::engine::{BusSpec, Engine, TrackSpec};
use mixengine::mixer::{BLOCK, LoopKind};

#[test]
fn a_start_in_a_loop_is_primed_from_its_end() {
    let (s, e) = (20_000u64, 400_000u64);
    let dir = tmp_dir("loop-start");
    write_wav24(&dir.join("a.wav"), 2, 48000, 600_000, |c, n| ((n * 3 + c as u64 * 7) % (1 << 18)) as i32 + 1000);
    let max = mixengine::effects::DELAY_MAX as f32 - 1.0;
    let tracks = 8;
    let mut eng = Engine::new(48000, 512 << 20, 1.0, 2);
    eng.set_buses(vec![BusSpec { effects: vec![EffectSpec::new("delay", &[1000.0])], ..Default::default() }]).unwrap();
    let specs: Vec<TrackSpec> = (0..tracks).map(|t| {
        let mut sp = TrackSpec::new(dir.join("a.wav"));
        sp.effects = vec![EffectSpec::send(0, -20.0), EffectSpec::new("delay", &[max]),
                          EffectSpec::new("gain", &[-(t as f32) - 20.0])];
        sp
    }).collect();
    eng.set_tracks(&specs).unwrap();
    eng.set_loop(Some((s, e)), LoopKind::Exact).unwrap();
    eng.seek(s).unwrap();
    eng.play().unwrap();
    let status = eng.status().unwrap();
    let mut first: std::collections::HashMap<u64, (Vec<f32>, Vec<f32>)> = Default::default();
    let (mut started, mut wrapped, mut compared, mut wrong) = (false, false, 0usize, 0usize);
    let mut waited = 0;
    let mut last = 0u64;
    loop {
        assert!(eng.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
        let pos = status.position.load(Ordering::Relaxed);
        let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
        eng.process(&mut l, &mut r).unwrap();
        let after = status.position.load(Ordering::Relaxed);
        if !started {
            if after == pos {
                waited += 1;
                assert!(waited < 20000, "never started");
                std::thread::sleep(Duration::from_micros(200));
                continue;
            }
            started = true;
        }
        if pos < last {
            wrapped = true;
        }
        last = pos;
        if !wrapped {
            first.insert(pos, (l, r));
        } else if let Some((fl, fr)) = first.get(&pos) {
            // (the first blocks: the fade-in)
            if pos >= s + 8 * BLOCK as u64 {
                compared += 1;
                if *fl != l || *fr != r {
                    wrong += 1;
                }
            }
            if pos > s + 200_000 {
                break;
            }
        }
    }
    assert!(compared > 100 && wrong == 0, "{wrong} blocks of {compared} differ");
}
