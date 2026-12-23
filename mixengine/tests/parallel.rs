// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Mixing the tracks on several threads (src/parallel.rs): the same mix,
//! bit for bit, as on one thread, through every way of playing and every
//! change while playing; the helpers take part, and go away with their
//! mixer.

mod common;

use std::sync::atomic::Ordering;
use std::time::Duration;

use common::*;
use mixengine::effects::EffectSpec;
use mixengine::engine::{Engine, TrackSpec};
use mixengine::envelope::Envelope;
use mixengine::mixer::{BLOCK, LoopKind, MASTER};

const FRAMES: u64 = 400_000;

/// The tests here one at a time (counting the mixing threads needs the
/// others' gone)
static SERIAL: std::sync::Mutex<()> = std::sync::Mutex::new(());

fn serial() -> std::sync::MutexGuard<'static, ()> {
    SERIAL.lock().unwrap_or_else(|e| e.into_inner())
}

/// The project's 12 files: mono and stereo, two at another rate (written
/// before any engine reads them)
fn write_files(dir: &std::path::Path) {
    for t in 0..12u64 {
        let channels = 1 + (t % 3 == 1) as usize;
        let rate = if t % 5 == 4 { 44100 } else { 48000 };
        write_wav24(&dir.join(format!("{t}.wav")), channels, rate, FRAMES, move |c, n| {
            let x = ((n * (t + 2) + c as u64 * 501) % (1 << 18)) as i32 - (1 << 17);
            if n % (997 + t) == 0 { x * 8 } else { x }
        });
    }
}

/// A project of those 12 tracks: every builtin effect, automation,
/// delays (latencies to compensate, chains to prime), one muted; the mix
/// track with a delay and its limiter
fn project(dir: &std::path::Path) -> (Vec<TrackSpec>, Vec<EffectSpec>) {
    let mut specs = Vec::new();
    for t in 0..12u64 {
        let path = dir.join(format!("{t}.wav"));
        let mut gain = EffectSpec::new("gain", &[-(t as f32)]);
        gain.envelopes = vec![Envelope::new(vec![(50_000 + t * 1000, 0.0), (90_000, -12.0),
                                                 (200_000, -12.0), (200_000, 3.0)])];
        let mut effects = vec![gain, EffectSpec::new("pan", &[(t as f32 * 17.0) % 100.0])];
        match t % 4 {
            0 => effects.push(EffectSpec::new("lowpass", &[3000.0 + t as f32 * 500.0])),
            1 => effects.push(EffectSpec::new("highpass", &[80.0 + t as f32 * 10.0])),
            2 => {
                effects.insert(0, EffectSpec::new("delay", &[37.0 * t as f32]));
                let mut after = EffectSpec::new("gain", &[0.0]);
                after.envelopes = vec![Envelope::new(vec![(120_000, 0.0), (130_000, -6.0)])];
                effects.push(after);
            }
            _ => effects.push(EffectSpec::new("truepeak-limiter", &[-6.0, 50.0])),
        }
        if t == 7 {
            effects.push(EffectSpec::new("clip", &[-3.0]));
        }
        let mut spec = TrackSpec::new(path);
        spec.effects = effects;
        spec.mute = t == 5;
        specs.push(spec);
    }
    let master = vec![EffectSpec::new("delay", &[200.0]), EffectSpec::new("gain", &[-3.0]),
                      EffectSpec::new("pan", &[50.0]), EffectSpec::new("limiter", &[-1.0, 50.0])];
    (specs, master)
}

fn engine(dir: &std::path::Path, helpers: usize) -> Engine {
    let (specs, master) = project(dir);
    let mut e = Engine::new(48000, 256 << 20, 1.0, 2);
    e.set_mix_threads(Some(helpers));
    e.set_effects(MASTER, master).unwrap();
    e.set_tracks(&specs).unwrap();
    e
}

/// `blocks` blocks played (those left silent while priming left out),
/// and the positions they started at
fn run(e: &Engine, blocks: usize) -> (Vec<f32>, Vec<f32>, Vec<u64>) {
    // (this thread mixes as the callback would: as its helpers do)
    let _ftz = mixengine::dsp::NoDenormals::new();
    let status = e.status().unwrap();
    let (mut l, mut r, mut starts) = (Vec::new(), Vec::new(), Vec::new());
    while starts.len() < blocks {
        assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(10)));
        let start = status.position.load(Ordering::Relaxed);
        let primings = status.primings.load(Ordering::Relaxed);
        let (mut bl, mut br) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
        e.process(&mut bl, &mut br).unwrap();
        if status.primings.load(Ordering::Relaxed) != primings {
            continue;
        }
        starts.push(start);
        l.extend(bl);
        r.extend(br);
    }
    (l, r, starts)
}

/// Both engines given the same thing to do
fn both(engines: &mut [Engine; 2], f: impl Fn(&mut Engine)) {
    for e in engines.iter_mut() {
        f(e);
    }
}

/// Both play the same, frame for frame
fn same(engines: &[Engine; 2], blocks: usize, what: &str) {
    let ((la, ra, pa), (lb, rb, pb)) = (run(&engines[0], blocks), run(&engines[1], blocks));
    assert_eq!(pa[1..], pb[1..], "{what}: positions");
    assert!(la.iter().any(|&x| x != 0.0) && ra.iter().any(|&x| x != 0.0), "{what}: silence");
    if let Some(i) = (0..la.len()).find(|&i| la[i] != lb[i] || ra[i] != rb[i]) {
        panic!("{what}: frame {i}: {} {} vs {} {}", la[i], ra[i], lb[i], rb[i]);
    }
}

#[test]
fn the_mix_is_the_same_on_one_thread_or_several() {
    let _serial = serial();
    let dir = tmp_dir("parallel-same");
    write_files(&dir);
    let mut engines = [engine(&dir, 0), engine(&dir, 3)];
    both(&mut engines, |e| e.play().unwrap());
    same(&engines, 150, "playing from the start");
    both(&mut engines, |e| e.seek(180_000).unwrap());
    same(&engines, 100, "after a seek (chains primed)");
    for kind in [LoopKind::Exact, LoopKind::Faded] {
        both(&mut engines, |e| {
            e.set_loop(Some((210_000, 222_000)), kind).unwrap();
            e.seek(210_000).unwrap();
        });
        same(&engines, 150, &format!("{kind:?} loop"));
    }
    both(&mut engines, |e| e.set_loop(None, LoopKind::Exact).unwrap());
    // Changes while playing: a chain replaced, a value, an envelope, an
    // effect bypassed, a mute
    both(&mut engines, |e| {
        e.set_effects(3, vec![EffectSpec::new("delay", &[500.0]), EffectSpec::new("gain", &[2.0]),
                              EffectSpec::new("lowpass", &[2000.0])]).unwrap();
        e.set_param(0, 1, 0, 25.0).unwrap();
        e.set_envelope(1, 0, 0, Envelope::new(vec![(240_000, -20.0), (250_000, 0.0)])).unwrap();
        e.set_enabled(4, 2, false).unwrap();
        e.set_mute(5, false).unwrap();
        e.set_mute(6, true).unwrap();
    });
    same(&engines, 100, "after changes while playing");
    both(&mut engines, |e| e.set_speed(4.0).unwrap());
    same(&engines, 120, "at 4 times the speed");
    both(&mut engines, |e| e.set_speed(1.0).unwrap());
    same(&engines, 60, "back at speed 1");
    both(&mut engines, |e| e.set_reverse(true).unwrap());
    same(&engines, 60, "backward");
    both(&mut engines, |e| e.set_reverse(false).unwrap());
    // A rendered loop: rendered as an export would (one thread, or the
    // export's), played from the output cache
    both(&mut engines, |e| {
        e.set_loop(Some((300_000, 310_000)), LoopKind::Rendered).unwrap();
        e.seek(300_000).unwrap();
        let primed = e.loop_prime_job().unwrap().unwrap().run().unwrap();
        assert!(e.prime(primed).unwrap());
    });
    same(&engines, 100, "rendered loop");
    // The export, made by its own threads either way
    let export = |e: &Engine, name: &str| {
        let out = dir.join(name);
        e.export(&out, Some((0, FRAMES)), &mut |_| true).unwrap();
        std::fs::read(out).unwrap()
    };
    assert!(export(&engines[0], "one.flac") == export(&engines[1], "several.flac"));
}

#[test]
fn more_helpers_than_tracks_and_a_single_track() {
    let _serial = serial();
    // 7 helpers for 12 tracks, then for 1 track: the same as one thread
    let dir = tmp_dir("parallel-many");
    write_files(&dir);
    let mut engines = [engine(&dir, 0), engine(&dir, 7)];
    both(&mut engines, |e| {
        e.seek(100_000).unwrap();
        e.play().unwrap();
    });
    same(&engines, 100, "7 helpers");
    let one = || {
        let mut s = TrackSpec::new(dir.join("2.wav"));
        s.effects = vec![EffectSpec::new("delay", &[100.0]), EffectSpec::new("gain", &[-2.0])];
        vec![s]
    };
    both(&mut engines, |e| {
        e.set_tracks(&one()).unwrap();
    });
    same(&engines, 60, "a single track");
}

#[test]
fn the_helpers_take_part() {
    let _serial = serial();
    let dir = tmp_dir("parallel-helped");
    write_files(&dir);
    let mut alone = engine(&dir, 0);
    let mut helped = engine(&dir, 3);
    for e in [&mut alone, &mut helped] {
        e.play().unwrap();
    }
    run(&alone, 200);
    run(&helped, 200);
    assert_eq!(alone.status().unwrap().helped.load(Ordering::Relaxed), 0);
    assert!(helped.status().unwrap().helped.load(Ordering::Relaxed) > 0);
}

/// Mixing threads alive in this process (their ids)
fn mixing_threads() -> std::collections::HashSet<String> {
    std::fs::read_dir("/proc/self/task").unwrap()
        .filter_map(|t| {
            let t = t.ok()?;
            let name = std::fs::read_to_string(t.path().join("comm")).ok()?;
            name.starts_with("mixengine-mix").then(|| t.file_name().to_string_lossy().into())
        })
        .collect()
}

/// mixing_threads once there are `n`, none of them in `gone`, or after
/// 5 s: a thread is named by itself once started (listed a moment after
/// it is spawned), and the helpers of a mixer replaced or of an engine
/// dropped are joined when that mixer is freed (a moment after: on a
/// busy machine, long enough to be counted with the new ones)
fn mixing_threads_settled(n: usize, gone: &std::collections::HashSet<String>)
                          -> std::collections::HashSet<String> {
    let start = std::time::Instant::now();
    loop {
        let threads = mixing_threads();
        if (threads.len() == n && threads.is_disjoint(gone))
            || start.elapsed() > Duration::from_secs(5) {
            return threads;
        }
        std::thread::sleep(Duration::from_millis(1));
    }
}

#[test]
fn the_helpers_are_the_engines_and_go_with_it() {
    let _serial = serial();
    let dir = tmp_dir("parallel-threads");
    write_files(&dir);
    let (specs, _) = project(&dir);
    let before = mixing_threads();
    // (the helpers of the engine before)
    let mut gone = std::collections::HashSet::new();
    for _ in 0..10 {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 1);
        e.set_mix_threads(Some(3));
        // Each set_tracks makes a mixer: the same helpers (not started,
        // nor made real-time, again)
        e.set_tracks(&specs[..4]).unwrap();
        let first = mixing_threads_settled(before.len() + 3, &gone);
        assert_eq!(first.len(), before.len() + 3);
        for _ in 0..3 {
            e.set_tracks(&specs[..4]).unwrap();
            assert_eq!(mixing_threads(), first);
        }
        e.play().unwrap();
        run(&e, 5);
        // Another number of them: others
        e.set_mix_threads(Some(2));
        e.set_tracks(&specs[..4]).unwrap();
        let others = mixing_threads_settled(before.len() + 2, &first);
        assert_eq!(others.len(), before.len() + 2);
        assert!(others.is_disjoint(&first));
        gone = others;
    }
    // (joined when their engine and its last mixer are freed)
    assert_eq!(mixing_threads_settled(before.len(), &gone), before);
}
