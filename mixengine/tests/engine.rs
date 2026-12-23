// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The engine end to end, offline: real files, resampling, transport,
//! reconfiguration

mod common;

use std::sync::atomic::Ordering;
use std::time::Duration;

use common::*;
use mixengine::dsp::LIMITER_LATENCY;
use mixengine::effects::EffectSpec;
use mixengine::engine::{Engine, TrackSpec};

fn specs(paths: &[std::path::PathBuf]) -> Vec<TrackSpec> {
    paths.iter().map(TrackSpec::new).collect()
}
use mixengine::mixer::{BLOCK, LoopKind, MASTER};

const LAT: usize = LIMITER_LATENCY;

/// Play `blocks` blocks, the blocks left silent while the tracks' chains
/// are being primed left out (as many as their latencies and the time
/// take: see Mixer::prime_tracks).  The positions at the start of each:
/// the first one read before the commands pending are applied (a seek's
/// target only if priming took a block).
fn run(e: &Engine, blocks: usize) -> (Vec<f32>, Vec<f32>, Vec<u64>) {
    let status = e.status().unwrap();
    let (mut l, mut r, mut starts) = (Vec::new(), Vec::new(), Vec::new());
    // (a priming block right after one played, as after a seek, carries
    // the faded-out end the limiter and the mix track still held)
    let mut played = false;
    while starts.len() < blocks {
        assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
        let start = status.position.load(Ordering::Relaxed);
        let primings = status.primings.load(Ordering::Relaxed);
        let (mut bl, mut br) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
        e.process(&mut bl, &mut br).unwrap();
        if status.primings.load(Ordering::Relaxed) != primings {
            assert!(played || bl.iter().chain(&br).all(|&x| x == 0.0));
            played = false;
            continue;
        }
        played = true;
        starts.push(start);
        l.extend(bl);
        r.extend(br);
    }
    (l, r, starts)
}

#[test]
fn engine_plays_files_seeks_loops_and_reconfigures() {
    let dir = tmp_dir("engine");
    let frames = 200_000u64;
    // Small values so that the sum stays below the limiter threshold
    let small = |c: usize, n: u64| ramp24(c, n) / 64;
    write_wav24(&dir.join("a.wav"), 1, 48000, frames, small);
    write_wav24(&dir.join("b.wav"), 2, 48000, frames, small);
    flac_encode(&dir.join("b.wav"), &dir.join("b.flac"));
    // A 44.1 kHz file: resampled to 48 kHz
    write_wav24(&dir.join("c.wav"), 1, 44100, 150_000, |_, _| 0);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 3);
    let tracks = e.set_tracks(&specs(&[dir.join("a.wav"), dir.join("b.flac"), dir.join("c.wav")])).unwrap();
    assert_eq!(tracks[2].frames, 150_000 * 48000 / 44100);
    assert_eq!(tracks[2].file_rate, 44100);
    assert_eq!(e.frames(), frames);
    let v = |c: usize, n: u64| small(c, n) as f32 / 8388608.0;
    // Left: a + b.left, right: a + b.right
    let expect = |n: u64| (v(0, n) + v(0, n), v(0, n) + v(1, n));

    e.seek(50_000).unwrap();
    run(&e, 1);
    e.play().unwrap();
    let (l, r, starts) = run(&e, 40);
    assert_eq!(starts[0], 50_000);
    for i in BLOCK..39 * BLOCK - LAT {
        let (el, er) = expect(50_000 + i as u64);
        assert!((l[i + LAT] - el).abs() < 1e-6 && (r[i + LAT] - er).abs() < 1e-6, "at {i}");
    }

    // Loop: the output repeats the region exactly
    e.set_loop(Some((100_000, 103_000)), LoopKind::Exact).unwrap();
    e.seek(100_000).unwrap();
    let (l, _, starts) = run(&e, 100);
    let switch = starts.iter().position(|&p| p == 100_000).unwrap();
    let mut n = 100_000u64;
    for i in (switch + 1) * BLOCK..99 * BLOCK - LAT {
        if i == (switch + 1) * BLOCK {
            n = starts[switch + 1];
        }
        let (el, _) = expect(n);
        assert!((l[i + LAT] - el).abs() < 1e-6, "loop at {i}, frame {n}");
        n += 1;
        if n == 103_000 {
            n = 100_000;
        }
    }

    // Reconfigure while playing: position, loop and play state are kept
    let before = e.status().unwrap().position.load(Ordering::Relaxed);
    e.set_tracks(&specs(&[dir.join("a.wav"), dir.join("b.wav")])).unwrap();
    let status = e.status().unwrap();
    assert_eq!(status.position.load(Ordering::Relaxed), before);
    let (l, _, starts) = run(&e, 20);
    assert!(status.playing.load(Ordering::Relaxed));
    assert!(starts.iter().all(|&p| (100_000..103_000).contains(&p)));
    assert!(l.iter().any(|&x| x != 0.0));
    e.set_loop(None, LoopKind::Exact).unwrap();
    e.stop().unwrap();
    run(&e, 2);
    assert!(!status.playing.load(Ordering::Relaxed));
    assert!(e.take_errors().is_empty());
}

#[test]
fn a_tracks_offset_shifts_it_both_ways() {
    let dir = tmp_dir("engine_offset");
    let frames = 200_000u64;
    let small = |c: usize, n: u64| ramp24(c, n) / 64;
    write_wav24(&dir.join("a.wav"), 1, 48000, frames, small);
    let v = |n: i64| if n < 0 { 0.0 } else { small(0, n as u64) as f32 / 8388608.0 };
    let mut e = Engine::new(48000, 64 << 20, 1.0, 3);
    let mut spec = TrackSpec::new(dir.join("a.wav"));
    spec.offset = 1000;
    let tracks = e.set_tracks(&[spec]).unwrap();
    // Delayed: silence first, the project longer
    assert_eq!(tracks[0].frames, frames + 1000);
    assert_eq!(e.frames(), frames + 1000);
    let check = |l: &[f32], starts: &[u64], offset: i64, from_block: usize| {
        let at = starts[from_block];
        for i in from_block * BLOCK..(starts.len() - 1) * BLOCK - LAT {
            let n = at as i64 + (i - from_block * BLOCK) as i64 - offset;
            assert!((l[i + LAT] - v(n)).abs() < 1e-6, "offset {offset}: at {i}, file frame {n}");
        }
    };
    e.seek(500).unwrap();
    run(&e, 1);
    e.play().unwrap();
    let (l, _, starts) = run(&e, 20);
    assert_eq!(starts[0], 500);
    check(&l, &starts, 1000, 1);

    // Changed while playing (the tracks given again, the position kept):
    // the file 600 frames earlier than its start
    let status = e.status().unwrap();
    let mut spec = TrackSpec::new(dir.join("a.wav"));
    spec.offset = -600;
    e.set_tracks(&[spec]).unwrap();
    assert_eq!(e.frames(), frames - 600);
    let (l, _, starts) = run(&e, 40);
    assert!(status.playing.load(Ordering::Relaxed));
    // (the new mixer fades in where the old one was: checked after)
    assert!(starts.windows(2).all(|w| w[1] == w[0] + BLOCK as u64), "{starts:?}");
    check(&l, &starts, -600, 2);
    e.stop().unwrap();
    run(&e, 2);

    // The export shifts it alike
    let out = dir.join("mix.flac");
    e.export(&out, None, &mut |_| true).unwrap();
    let mut s = mixengine::source::open(&out).unwrap();
    assert_eq!(s.frames(), frames - 600);
    let mut l = vec![0f32; 100];
    s.seek(10_000).unwrap();
    s.read(&mut [&mut l[..]]).unwrap();
    assert!((l[0] - v(10_600)).abs() < 2.0 / 8388608.0);
    assert!(e.take_errors().is_empty());
}

#[test]
fn engine_exports_flac() {
    let dir = tmp_dir("engine_export");
    write_wav24(&dir.join("a.wav"), 1, 48000, 30_000, |c, n| ramp24(c, n) / 64);
    let mut e = Engine::new(48000, 16 << 20, 1.0, 2);
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    e.set_effects(0, vec![EffectSpec::new("gain", &[-6.0])]).unwrap();
    let out = dir.join("mix.flac");
    assert_eq!(e.export(&out, None, &mut |_| true).unwrap().map(|r| r.clipped), Some(0));
    let mut s = mixengine::source::open(&out).unwrap();
    assert_eq!(s.frames(), 30_000);
    // Mono: one channel, at -6 dB
    assert_eq!(s.channels(), 1);
    let mut l = vec![0f32; 1000];
    s.seek(20_000).unwrap();
    s.read(&mut [&mut l[..]]).unwrap();
    let want = (ramp24(0, 20_500) / 64) as f32 / 8388608.0 * mixengine::dsp::db_to_gain(-6.0);
    assert!((l[500] - want).abs() < 2.0 / 8388608.0);
}

#[test]
fn state_follows_the_commands_then_the_audio_thread() {
    let dir = tmp_dir("engine-state");
    write_wav24(&dir.join("a.wav"), 1, 48000, 20_000, |_, _| 1000);
    let mut e = Engine::new(48000, 16 << 20, 1.0, 2);
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    run(&e, 1);
    // Before the audio thread runs: what was asked
    e.seek(5000).unwrap();
    e.play().unwrap();
    let s = e.state();
    assert!(s.playing && !s.reverse && !s.looping);
    assert_eq!(s.position, 5000);
    e.set_loop(Some((5000, 6000)), LoopKind::Exact).unwrap();
    assert!(e.state().looping);
    // Once it has: what it does
    run(&e, 4);
    let s = e.state();
    assert!(s.playing && s.looping && (5000..6000).contains(&s.position));
    e.set_loop(None, LoopKind::Exact).unwrap();
    e.stop().unwrap();
    assert!(!e.state().playing && !e.state().looping);
    run(&e, 2);
    assert!(!e.state().playing);
    // Stopping at the end by itself shows once the audio thread is there
    e.seek(19_000).unwrap();
    e.play().unwrap();
    run(&e, 10);
    let s = e.state();
    assert!(!s.playing && s.ended);
    // Playing again asks to play: no longer ended, even before it runs
    e.seek(0).unwrap();
    e.play().unwrap();
    let s = e.state();
    assert!(s.playing && !s.ended);
}

#[test]
fn effects_that_cannot_be_loaded_keep_their_place() {
    let dir = tmp_dir("engine-missing");
    write_wav24(&dir.join("a.wav"), 1, 48000, 20_000, |_, _| 1 << 20);
    let mut e = Engine::new(48000, 16 << 20, 1.0, 2);
    let mut spec = TrackSpec::new(dir.join("a.wav"));
    spec.effects = vec![EffectSpec::new("ladspa:no-such-plugin", &[1.0, 2.0]),
                        EffectSpec::new("gain", &[-6.0])];
    let tracks = e.set_tracks(&[spec]).unwrap();
    assert_eq!(tracks[0].missing.len(), 1);
    assert_eq!(tracks[0].missing[0].0, 0);
    // The gain is still effect 1, and the missing one takes its parameters
    e.set_param(0, 0, 1, 3.0).unwrap();
    e.set_param(0, 1, 0, -12.0).unwrap();
    e.set_enabled(0, 0, false).unwrap();
    e.play().unwrap();
    let (l, _, _) = run(&e, 20);
    let expected = (1 << 20) as f32 / 8388608.0 * 10f32.powf(-12.0 / 20.0);
    assert!((l[10 * BLOCK] - expected).abs() < 1e-4, "{} vs {expected}", l[10 * BLOCK]);
    let missing = e.set_effects(0, vec![EffectSpec::new("gain", &[0.0]),
                                        EffectSpec::new("lv2:urn:nothing", &[])]).unwrap();
    assert_eq!(missing.iter().map(|m| m.0).collect::<Vec<_>>(), vec![1]);
}

#[test]
fn state_when_playing_backward() {
    let dir = tmp_dir("engine-reverse");
    write_wav24(&dir.join("a.wav"), 1, 48000, 100_000, |_, n| (n % 1000) as i32 * 100);
    let mut e = Engine::new(48000, 16 << 20, 1.0, 2);
    let mut spec = TrackSpec::new(dir.join("a.wav"));
    spec.effects = vec![EffectSpec::new("gain", &[0.0])];
    e.set_tracks(&[spec]).unwrap();
    e.play().unwrap();
    run(&e, 100);
    e.set_reverse(true).unwrap();
    assert!(e.state().reverse && e.state().playing);
    run(&e, 10);
    assert!(e.state().reverse && e.state().playing);
    // Going forward again shows at once, before the fade-out is over
    e.set_reverse(false).unwrap();
    assert!(!e.state().reverse);
    run(&e, 1);
    assert!(!e.state().reverse && e.state().playing);
    // Backward again, then a mix change: forward at once
    run(&e, 20);
    e.set_reverse(true).unwrap();
    run(&e, 10);
    e.set_param(0, 0, 0, -3.0).unwrap();
    assert!(!e.state().reverse && e.state().playing);
    run(&e, 1);
    assert!(!e.state().reverse && e.state().playing);
    // Backward until nothing is cached: stops by itself
    e.set_reverse(true).unwrap();
    run(&e, 200);
    let s = e.state();
    assert!(!s.playing && !s.reverse && s.exhausted);
}

#[test]
fn the_mix_track_and_its_limiter() {
    let dir = tmp_dir("engine-master");
    // A sine at 0.9, up to 1.8 with the mix track's gain
    let sine = |n: u64| (2.0 * std::f64::consts::PI * 440.0 * n as f64 / 48000.0).sin() * 0.9;
    write_wav24(&dir.join("a.wav"), 1, 48000, 400_000, |_, n| (sine(n) * 8388607.0) as i32);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    // Set before the tracks: kept for them
    let master = |limiter_on: bool| {
        let mut limiter = EffectSpec::new("limiter", &[-6.0, 50.0]);
        limiter.enabled = limiter_on;
        vec![EffectSpec::new("gain", &[6.0206]), EffectSpec::new("pan", &[50.0]), limiter]
    };
    assert!(e.set_effects(MASTER, master(true)).unwrap().is_empty());
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    let peak = |l: &[f32]| l.iter().fold(0f32, |m, v| m.max(v.abs()));
    let clips = |e: &Engine| e.status().unwrap().clips.load(Ordering::Relaxed);
    e.play().unwrap();
    let (l, _, _) = run(&e, 200);
    // Doubled, then limited to its ceiling (-6 dB: 0.5); before the
    // limiter, the mix as doubled (1.8)
    let p = peak(&l[100 * BLOCK..]);
    assert!(p <= 0.5012 && p > 0.49, "limited to {p}");
    let status = e.status().unwrap();
    let before = mixengine::mixer::Status::take(&status.mix_peaks[0]);
    assert!((before - 1.8).abs() < 0.01, "before the limiter: {before}");
    assert_eq!(clips(&e), 0);
    // Bypassed: 1.8 clipped at full scale, counted
    e.set_enabled(MASTER, 2, false).unwrap();
    let (l, _, _) = run(&e, 100);
    let p = peak(&l[50 * BLOCK..]);
    assert!(p == 1.0, "clipped to {p}");
    assert!(clips(&e) > 0);
    // The gain halved: 0.9 again, nothing clipped any more (once what
    // the limiter and the block under way held has gone out)
    e.set_param(MASTER, 0, 0, 0.0).unwrap();
    run(&e, 2);
    let before = clips(&e);
    let (l, _, _) = run(&e, 100);
    let p = peak(&l[50 * BLOCK..]);
    assert!((p - 0.9).abs() < 0.001, "unity: {p}");
    assert_eq!(clips(&e), before);
    // The limiter's settings do not change what is cached (it comes
    // after): playing backward goes on; the mix track's gain does
    e.set_reverse(true).unwrap();
    run(&e, 10);
    e.set_param(MASTER, 2, 0, -3.0).unwrap();
    e.set_enabled(MASTER, 2, true).unwrap();
    assert!(e.state().reverse);
    run(&e, 10);
    assert!(e.state().reverse && e.state().playing);
    e.set_param(MASTER, 0, 0, -1.0).unwrap();
    assert!(!e.state().reverse);
}

#[test]
fn the_mix_tracks_latency_is_compensated() {
    // The same mix played with and without a delay on the mix track (as a
    // lookahead plugin): the same frames at the same positions, once the
    // delay has gone through after a start or a seek; backward too
    let dir = tmp_dir("engine-latency");
    write_wav24(&dir.join("a.wav"), 2, 48000, 400_000, ramp24);
    const D: usize = 300;
    let engine = |delay: bool| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let mut master = vec![EffectSpec::new("gain", &[0.0]), EffectSpec::new("pan", &[50.0]),
                              EffectSpec::new("limiter", &[0.0, 50.0])];
        if delay {
            master.insert(0, EffectSpec::new("delay", &[D as f32]));
        }
        e.set_effects(MASTER, master).unwrap();
        e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
        e
    };
    let (mut plain, mut delayed) = (engine(false), engine(true));
    let both = |a: &mut Engine, b: &mut Engine, f: &dyn Fn(&mut Engine)| {
        f(a);
        f(b);
    };
    let same = |a: &Engine, b: &Engine, blocks: usize, from: usize, what: &str| {
        let ((la, ra, pa), (lb, rb, pb)) = (run(a, blocks), run(b, blocks));
        assert_eq!(pa[from / BLOCK + 1..], pb[from / BLOCK + 1..], "{what}: positions");
        for i in from..blocks * BLOCK {
            assert!(la[i] == lb[i] && ra[i] == rb[i], "{what}: frame {i}: {} vs {}", la[i], lb[i]);
        }
    };
    both(&mut plain, &mut delayed, &|e| e.play().unwrap());
    // (the first D frames: what the delay held; then its fade-in)
    same(&plain, &delayed, 100, D + BLOCK + LAT, "playing");
    both(&mut plain, &mut delayed, &|e| e.seek(200_000).unwrap());
    same(&plain, &delayed, 100, D + 3 * BLOCK + LAT, "after a seek");
    both(&mut plain, &mut delayed, &|e| e.set_reverse(true).unwrap());
    same(&plain, &delayed, 60, 2 * BLOCK + LAT, "backward");
    assert!(plain.state().reverse && delayed.state().reverse);
}

#[test]
fn param_value_follows_the_envelope() {
    let dir = tmp_dir("engine-value");
    write_wav24(&dir.join("a.wav"), 1, 48000, 1000, |_, _| 0);
    let mut e = Engine::new(48000, 16 << 20, 1.0, 2);
    let mut spec = TrackSpec::new(dir.join("a.wav"));
    spec.effects = vec![EffectSpec::new("gain", &[-3.0])];
    e.set_tracks(&[spec]).unwrap();
    assert_eq!(e.param_value(0, 0, 0, 500), Some(-3.0));
    e.set_envelope(0, 0, 0, mixengine::envelope::Envelope::from_seconds(
        &[(0.0, 0.0), (1.0, -10.0)], 48000)).unwrap();
    assert_eq!(e.param_value(0, 0, 0, 24000), Some(-5.0));
    assert_eq!(e.param_value(0, 0, 1, 0), None);
    e.set_envelope(0, 0, 0, None).unwrap();
    assert_eq!(e.param_value(0, 0, 0, 24000), Some(-3.0));
}

#[test]
fn moving_a_mono_tracks_pan_off_centre_makes_it_stereo() {
    let dir = tmp_dir("engine-pan");
    write_wav24(&dir.join("a.wav"), 1, 48000, 100_000, |_, _| 1 << 16);
    let mut e = Engine::new(48000, 16 << 20, 1.0, 2);
    let mut spec = TrackSpec::new(dir.join("a.wav"));
    spec.effects = vec![EffectSpec::new("pan", &[50.0])];
    e.set_tracks(&[spec]).unwrap();
    let v = (1 << 16) as f32 / 8388608.0;
    let last = |e: &Engine| {
        let (l, r, _) = run(e, 8);
        (l[l.len() - 1], r[r.len() - 1])
    };
    e.play().unwrap();
    assert_eq!(last(&e), (v, v));
    // Off centre: the chain is rebuilt stereo, the left side attenuated
    e.set_param(0, 0, 0, 75.0).unwrap();
    assert_eq!(last(&e), (v * 0.5, v));
    // Centered again: mono again, the same level on both sides
    e.set_param(0, 0, 0, 50.0).unwrap();
    assert_eq!(last(&e), (v, v));
    // An envelope (automation), even centered: stereo
    e.set_envelope(0, 0, 0, mixengine::envelope::Envelope::from_seconds(
        &[(0.0, 50.0), (1.0, 50.0)], 48000)).unwrap();
    assert_eq!(last(&e), (v, v));
}

#[test]
fn slower_playback_then_back_to_normal_speed_bit_exact() {
    let dir = tmp_dir("engine-speed");
    let frames = 400_000u64;
    let small = |c: usize, n: u64| ramp24(c, n) / 64;
    write_wav24(&dir.join("a.wav"), 1, 48000, frames, small);
    let v = |n: u64| small(0, n) as f32 / 8388608.0;
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    assert!(e.set_speed(4.1).is_err() && e.set_speed(0.1).is_err());
    e.play().unwrap();
    run(&e, 20);
    let before = e.state().position;
    e.set_speed(0.5).unwrap();
    let (l, _, _) = run(&e, 200);
    // Half speed: half the frames heard, from the start (no silence for
    // the stretcher's start delay; up to a block out dropped to align it)
    let moved = e.state().position as i64 - before as i64 - 100 * BLOCK as i64;
    assert!(moved > -4 && moved < 4 + BLOCK as i64 / 2, "moved {moved} more");
    let rms = |s: &[f32]| (s.iter().map(|x| (x * x) as f64).sum::<f64>() / s.len() as f64).sqrt();
    assert!(rms(&l[..BLOCK]) > 0.5 * rms(&l[20 * BLOCK..21 * BLOCK]), "a gap at the start");
    // Back to 1: from the position heard, then exactly the file again
    let heard = e.state().position;
    e.set_speed(1.0).unwrap();
    let (l, _, starts) = run(&e, 20);
    assert!(starts[1] >= heard && starts[1] < heard + 2 * BLOCK as u64, "{} {heard}", starts[1]);
    for (k, &start) in starts.iter().enumerate().take(19).skip(4) {
        for j in 0..BLOCK {
            let i = k * BLOCK + j;
            assert!((l[i + LAT] - v(start + j as u64)).abs() < 1e-6, "block {k} frame {j}");
        }
    }
}

#[test]
fn changing_speed_goes_on_without_a_glitch() {
    // A sine: to 0.5, back to 1, to 2, back to 1, to 4, back to 1; each
    // change joins the sound (no step larger than the sine's own, no dip)
    let dir = tmp_dir("engine-speed-join");
    let sine = |n: u64| (2.0 * std::f64::consts::PI * 440.0 * n as f64 / 48000.0).sin() * 0.5;
    write_wav24(&dir.join("a.wav"), 1, 48000, 1_000_000,
                |_, n| (sine(n) * 8388607.0) as i32);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    e.play().unwrap();
    let mut out = run(&e, 40).0;
    for speed in [0.5, 1.0, 2.0, 1.0, 4.0, 1.0] {
        e.set_speed(speed).unwrap();
        out.extend(run(&e, 40).0);
    }
    // (from where the fade-in at the start is over)
    let start = 8 * BLOCK;
    for i in start + 1..out.len() {
        assert!((out[i] - out[i - 1]).abs() < 0.045,
                "a step at frame {i} (block {}): {} then {}", i / BLOCK, out[i - 1], out[i]);
    }
    for (k, w) in out[start..].chunks(BLOCK).enumerate() {
        let rms = (w.iter().map(|x| (x * x) as f64).sum::<f64>() / w.len() as f64).sqrt();
        assert!(rms > 0.32 && rms < 0.38, "block {}: rms {rms}", k + start / BLOCK);
    }
}

#[test]
fn seeking_while_stretched_shows_the_target_and_keeps_it() {
    let dir = tmp_dir("engine-speed-seek");
    write_wav24(&dir.join("a.wav"), 1, 48000, 2_000_000, |c, n| ramp24(c, n) / 64);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    e.set_speed(0.25).unwrap();
    e.play().unwrap();
    run(&e, 100);
    e.seek(1_000_000).unwrap();
    for _ in 0..40 {
        run(&e, 1);
        let p = e.state().position;
        assert!(p >= 1_000_000 && p < 1_000_000 + 40 * BLOCK as u64, "position {p}");
    }
    // Back to speed 1 right away: from the target, not the old place
    e.seek(1_500_000).unwrap();
    run(&e, 2);
    e.set_speed(1.0).unwrap();
    run(&e, 4);
    let p = e.state().position;
    assert!(p >= 1_500_000 && p < 1_500_000 + 10 * BLOCK as u64, "position {p}");
    // Loops shorter than a block are refused
    assert!(e.set_loop(Some((1000, 1100)), LoopKind::Exact).is_err());
}

#[test]
fn edits_without_output_are_neither_slow_nor_lost() {
    let dir = tmp_dir("engine-nooutput");
    write_wav24(&dir.join("a.wav"), 1, 48000, 100_000, |_, _| 1 << 16);
    let mut e = Engine::new(48000, 16 << 20, 1.0, 2);
    let mut spec = TrackSpec::new(dir.join("a.wav"));
    spec.effects = vec![EffectSpec::new("gain", &[0.0])];
    e.set_tracks(&[spec]).unwrap();
    // More edits than the queue holds, nothing draining it
    let start = std::time::Instant::now();
    for i in 0..3000 {
        e.set_param(0, 0, 0, -(i % 7) as f32).unwrap();
    }
    e.set_param(0, 0, 0, -6.0).unwrap();
    assert!(start.elapsed() < Duration::from_secs(2), "{:?}", start.elapsed());
    // The last one is what plays
    e.play().unwrap();
    let (l, _, _) = run(&e, 8);
    let v = (1 << 16) as f32 / 8388608.0 * 10f32.powf(-6.0 / 20.0);
    assert!((l[l.len() - 1] - v).abs() < 1e-6, "{} {}", l[l.len() - 1], v);
}

/// Render the loop for the output cache, as the Python side does
fn prime(e: &mut Engine) -> bool {
    match e.loop_prime_job().unwrap() {
        Some(job) => {
            let primed = job.run().unwrap();
            assert!(e.prime(primed).unwrap());
            true
        }
        None => false,
    }
}

#[test]
fn a_loop_never_played_plays_backward_once_primed() {
    let dir = tmp_dir("engine-prime");
    let frames = 400_000u64;
    let small = |c: usize, n: u64| ramp24(c, n) / 64;
    write_wav24(&dir.join("a.wav"), 1, 48000, frames, small);
    write_wav24(&dir.join("b.wav"), 2, 48000, frames, small);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 3);
    e.set_out_cache(64 << 20);
    e.set_tracks(&specs(&[dir.join("a.wav"), dir.join("b.wav")])).unwrap();
    let v = |c: usize, n: u64| small(c, n) as f32 / 8388608.0;
    let (s, end) = (200_000u64, 230_000u64);
    e.set_loop(Some((s, end)), LoopKind::Exact).unwrap();
    e.seek(end).unwrap();
    run(&e, 2);
    assert!(e.loop_needs_prime());
    assert!(prime(&mut e));
    assert!(!e.loop_needs_prime());
    assert!(!prime(&mut e));                // nothing more to do
    e.set_reverse(true).unwrap();
    let (l, r, starts) = run(&e, 400);
    let st = e.state();
    assert!(st.playing && st.reverse && !st.exhausted);
    // From the loop end backward, wrapping from its start to its end
    let first = starts.iter().position(|&p| p == end).unwrap() + 1;
    let mut n = starts[first];
    let mut wraps = 0;
    let xf = 240;                           // the crossfade at the end (5 ms)
    for i in first * BLOCK..399 * BLOCK - LAT {
        if n == s {
            n = end;
            wraps += 1;
        }
        n -= 1;
        let (el, er) = (v(0, n) + v(0, n), v(0, n) + v(1, n));
        assert!(n >= end - xf
                || ((l[i + LAT] - el).abs() < 1e-6 && (r[i + LAT] - er).abs() < 1e-6),
                "at {i}, frame {n}");
    }
    assert!(wraps >= 2, "{wraps} wraps");

    // A mix change while backward, the loop primed again at once: backward
    // goes on, with the change
    e.set_mute(0, true).unwrap();
    assert!(prime(&mut e));
    e.set_reverse(true).unwrap();
    let (l, _, starts) = run(&e, 200);
    let st = e.state();
    assert!(st.playing && st.reverse && !st.exhausted);
    // (one block fades out, one fades in)
    for k in 3..199 {
        // (forward first: going back is measured only then)
        assert!(starts[k + 1] > starts[k] || starts[k] - starts[k + 1] == BLOCK as u64,
                "block {k}: {starts:?}");
    }
    let mut n = starts[3];
    for i in 3 * BLOCK..199 * BLOCK - LAT {
        if n == s {
            n = end;
        }
        n -= 1;
        assert!(n >= end - xf || (l[i + LAT] - v(0, n)).abs() < 1e-6,
                "muted, at {i}, frame {n}");
    }
}

#[test]
fn a_rendered_loop_plays_as_rendered_both_ways_and_after_mix_changes() {
    let dir = tmp_dir("engine-rendered");
    let frames = 400_000u64;
    let small = |c: usize, n: u64| ramp24(c, n) / 64;
    write_wav24(&dir.join("a.wav"), 1, 48000, frames, small);
    write_wav24(&dir.join("b.wav"), 2, 48000, frames, small);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 3);
    e.set_out_cache(64 << 20);
    e.set_tracks(&specs(&[dir.join("a.wav"), dir.join("b.wav")])).unwrap();
    let v = |c: usize, n: u64| small(c, n) as f32 / 8388608.0;
    let mix = |n: u64, a: bool| (if a { v(0, n) } else { 0.0 } + v(0, n),
                                 if a { v(0, n) } else { 0.0 } + v(1, n));
    let (s, end) = (200_000u64, 230_000u64);
    let xf = 240u64;
    // The frame heard at n: the end fades into the frames before the start
    let heard = |n: u64, a: bool| {
        if n < end - xf {
            return mix(n, a);
        }
        let i = n - (end - xf);
        let g = (i as f32 + 0.5) / xf as f32;
        let (x, y) = (mix(n, a), mix(s - xf + i, a));
        (x.0 * (1.0 - g) + y.0 * g, x.1 * (1.0 - g) + y.1 * g)
    };
    let check = |l: &[f32], r: &[f32], i: usize, n: u64, a: bool| {
        let (el, er) = heard(n, a);
        assert!((l[i + LAT] - el).abs() < 1e-6 && (r[i + LAT] - er).abs() < 1e-6,
                "at {i}, frame {n}: ({}, {}) expected ({el}, {er})", l[i + LAT], r[i + LAT]);
    };
    e.set_loop(Some((s, end)), LoopKind::Rendered).unwrap();
    e.seek(s).unwrap();
    e.play().unwrap();
    // Silent until rendered
    let (l, _, _) = run(&e, 20);
    assert!(l.iter().all(|&x| x == 0.0));
    assert!(prime(&mut e));
    let (l, r, starts) = run(&e, 400);
    // Forward from the start (one block fades in), across the wrap
    let first = starts.iter().position(|&p| p > s).unwrap();
    let mut n = starts[first];
    let mut wraps = 0;
    for i in (first + 1) * BLOCK - 1..399 * BLOCK - LAT {
        if i == (first + 1) * BLOCK - 1 {
            n = starts[first + 1] - 1;
        }
        check(&l, &r, i, n, true);
        n += 1;
        if n == end {
            n = s;
            wraps += 1;
        }
    }
    assert!(wraps >= 2, "{wraps} wraps");
    // Backward: the same frames
    e.set_reverse(true).unwrap();
    let (l, r, starts) = run(&e, 300);
    let mut n = starts[3];
    for i in 3 * BLOCK..299 * BLOCK - LAT {
        if n == s {
            n = end;
        }
        n -= 1;
        check(&l, &r, i, n, true);
    }
    // A mix change: still backward, silent until rendered again, then
    // with the change
    e.set_mute(0, true).unwrap();
    assert!(e.state().reverse);
    let (l, _, _) = run(&e, 20);
    assert!(l[2 * BLOCK..].iter().all(|&x| x == 0.0));
    assert!(e.loop_needs_prime());
    assert!(prime(&mut e));
    let (l, r, starts) = run(&e, 200);
    let st = e.state();
    assert!(st.reverse && st.playing && !st.exhausted);
    let mut n = starts[3];
    for i in 3 * BLOCK..199 * BLOCK - LAT {
        if n == s {
            n = end;
        }
        n -= 1;
        check(&l, &r, i, n, false);
    }
}

/// The time output frame `f` (since the first cycle) leaves the engine,
/// on a monotonic clock in ns
fn at_frame(f: usize) -> u64 {
    1_000_000_000_000 + f as u64 * 1_000_000_000 / 48000
}
const CYCLE: usize = 1024;
const HEARD_LATENCY: u32 = 2048;

/// Run output cycles; `out` collects the output (index: output frame
/// since the first cycle, heard HEARD_LATENCY frames after it left)
fn cycles(e: &Engine, n: usize, out: &mut Vec<f32>) {
    for _ in 0..n {
        assert!(e.wait_ready(2 * CYCLE as u64, Duration::from_secs(5)));
        let start = at_frame(out.len());
        let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
        e.process_as_cycle(&mut l, &mut r, start, HEARD_LATENCY).unwrap();
        out.extend(l);
    }
}

/// The frame a sample of the frame-numbered file holds
fn frame_of(x: f32) -> i64 {
    (x as f64 * 8388608.0).round() as i64
}

/// Check the positions reported during the last cycle against what the
/// output holds at the speakers then (where it is no fade: consecutive
/// frames around); returns the position at the cycle's start
fn check_heard(e: &Engine, out: &[f32]) -> u64 {
    let start = out.len() - CYCLE;
    for d in [0usize, 1, 300, 700, CYCLE - 1] {
        let now = at_frame(start + d);
        let p = e.state_at(Some(now)).position as i64;
        let Some(j) = (start + d).checked_sub(HEARD_LATENCY as usize + 1) else { continue };
        let j = j + 1;
        let (a, b, c) = (frame_of(out[j - 1]), frame_of(out[j]), frame_of(out[j + 1]));
        if b - a == 1 && c - b == 1 {
            assert_eq!(p, b, "forward, {d} into the cycle at {start}");
        } else if a - b == 1 && b - c == 1 {
            // (backward, the position is the end of the frame heard)
            assert_eq!(p, b + 1, "backward, {d} into the cycle at {start}");
        }
    }
    e.state_at(Some(at_frame(start))).position
}

#[test]
fn the_position_is_the_one_heard_and_stopping_goes_back_there() {
    let dir = tmp_dir("engine-heard");
    write_wav24(&dir.join("a.wav"), 1, 48000, 1_000_000, |_, n| n as i32);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    let mut out = Vec::new();
    e.seek(100_000).unwrap();
    cycles(&e, 2, &mut out);
    e.play().unwrap();
    let mut seen = 0;
    for _ in 0..30 {
        cycles(&e, 1, &mut out);
        let p = check_heard(&e, &out);
        // Not before the sound reaches the speakers
        assert!(p <= 100_000 + out.len() as u64, "{p}");
        seen = seen.max(p);
    }
    // Well behind the mixer: by the latency and the limiter's lookahead
    let behind = 100_000 + 30 * CYCLE as u64 - seen;
    assert!(behind >= (HEARD_LATENCY as usize + LAT) as u64, "{behind}");

    // A loop's wrap, heard when it is
    e.set_loop(Some((120_000, 125_000)), LoopKind::Exact).unwrap();
    for _ in 0..20 {
        cycles(&e, 1, &mut out);
        check_heard(&e, &out);
    }

    // Stopping: shown stopped where it was heard, and back there once
    // faded out; playing again starts there
    e.set_loop(None, LoopKind::Exact).unwrap();
    let here = e.state_at(None).position;
    e.stop().unwrap();
    // Before the audio thread knows
    assert_eq!(e.state_at(Some(at_frame(out.len() + 700))).position, here);
    for _ in 0..5 {
        cycles(&e, 1, &mut out);
        for d in [0, 500, 1000] {
            let now = at_frame(out.len() - CYCLE + d);
            assert_eq!(e.state_at(Some(now)).position, here);
        }
    }
    let resumed = out.len();
    e.play().unwrap();
    cycles(&e, 4, &mut out);
    let first = (resumed..out.len()).find(|&j| out[j] != 0.0).unwrap();
    assert_eq!(frame_of(out[first + 300]), here as i64 + 300);
    for _ in 0..5 {
        cycles(&e, 1, &mut out);
        check_heard(&e, &out);
    }

    // A seek shows its target until heard (rather than what drains to
    // the speakers meanwhile), then moves on from there
    e.seek(500_000).unwrap();
    for _ in 0..10 {
        cycles(&e, 1, &mut out);
        let start = out.len() - CYCLE;
        for d in [0, 500, 1000] {
            let p = e.state_at(Some(at_frame(start + d))).position;
            assert!((500_000..500_000 + 10 * CYCLE as u64).contains(&p), "{p}");
        }
    }
    for _ in 0..3 {
        cycles(&e, 1, &mut out);
        check_heard(&e, &out);
    }

    // Backward: forward still until the turn reaches the speakers
    e.set_reverse(true).unwrap();
    let mut seen = Vec::new();
    for _ in 0..12 {
        cycles(&e, 1, &mut out);
        seen.push(check_heard(&e, &out));
    }
    let top = seen.iter().position(|&p| p == *seen.iter().max().unwrap()).unwrap();
    assert!(top <= 3, "{seen:?}");
    assert!(seen[top..].windows(2).all(|w| w[1] < w[0]), "{seen:?}");
}

#[test]
fn the_position_heard_through_the_stretcher_moves_at_its_speed() {
    let dir = tmp_dir("engine-heard-speed");
    write_wav24(&dir.join("a.wav"), 1, 48000, 1_000_000, |c, n| ramp24(c, n) / 64);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    e.set_speed(0.5).unwrap();
    let mut out = Vec::new();
    e.seek(100_000).unwrap();
    cycles(&e, 1, &mut out);
    e.play().unwrap();
    cycles(&e, 40, &mut out);
    let at = |out: &Vec<f32>, d: usize| {
        e.state_at(Some(at_frame(out.len() - CYCLE + d))).position as i64
    };
    // Half a frame per frame, within the cycle as across it
    let (a, b) = (at(&out, 0), at(&out, 1000));
    assert!((b - a - 500).abs() <= 2, "{a} {b}");
    cycles(&e, 10, &mut out);
    let c = at(&out, 0);
    assert!((c - a - 5 * CYCLE as i64).abs() <= 2 * BLOCK as i64, "{a} {c}");
    // 50 cycles at half speed, less the output latency (in frames of
    // the project: half of it)
    let heard = c;
    assert!(heard <= 100_000 + 25 * CYCLE as i64 - HEARD_LATENCY as i64 / 2, "heard {heard}");
    // Stopping goes back there
    e.stop().unwrap();
    cycles(&e, 30, &mut out);
    assert_eq!(e.state_at(None).position as i64, heard);
}

#[test]
fn a_seek_with_the_return_to_speed_1_is_not_lost() {
    // Stopped at 4, back to 1, then a seek, all before the next cycle:
    // playing goes on from the seek's target, not from where it was
    let dir = tmp_dir("engine-seek-speed-1");
    write_wav24(&dir.join("a.wav"), 1, 48000, 3_000_000, |_, n| ramp24(0, n) / 64);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&specs(&[dir.join("a.wav")])).unwrap();
    e.set_speed(4.0).unwrap();
    e.seek(1_000_000).unwrap();
    e.play().unwrap();
    run(&e, 200);
    e.stop().unwrap();
    e.set_speed(1.0).unwrap();
    e.seek(2_000_000).unwrap();
    e.play().unwrap();
    run(&e, 20);
    let p = e.state().position;
    assert!((2_000_000..=2_000_000 + 20 * BLOCK as u64).contains(&p), "at {p}");
}

#[test]
fn the_tracks_latencies_are_compensated() {
    // Tracks whose samples tell their time (a ramp of their own slope, a
    // spike every 1009 frames), through chains that delay them by
    // different amounts (none; one delay; two around a gain; a longer
    // chain; one longer than the loop below): the mix is the same as
    // without the delays, frame for frame, from the first one, played
    // from the start, after a seek, in a loop shorter than a delay (read
    // ahead round it several times), backward, and with a delay on the mix
    // track too
    let dir = tmp_dir("engine-track-latency");
    let frames = 400_000;
    let channels = [1, 2, 1, 2, 1];
    for (t, &c) in channels.iter().enumerate() {
        let slope = t as u64 + 2;
        write_wav24(&dir.join(format!("{t}.wav")), c, 48000, frames, move |c, n| {
            let ramp = ((n * slope + c as u64 * 333) % (1 << 18)) as i32;
            if n % 1009 == 0 { ramp + (1 << 20) } else { ramp }
        });
    }
    let chains = |delays: bool| -> Vec<Vec<EffectSpec>> {
        let all = vec![
            vec![EffectSpec::new("gain", &[0.0])],
            vec![EffectSpec::new("gain", &[0.0]), EffectSpec::new("delay", &[37.0])],
            vec![EffectSpec::new("delay", &[100.0]), EffectSpec::new("gain", &[-1.0]),
                 EffectSpec::new("delay", &[211.0])],
            vec![EffectSpec::new("gain", &[0.0]), EffectSpec::new("pan", &[30.0]),
                 EffectSpec::new("delay", &[1000.0]), EffectSpec::new("delay", &[5.0])],
            vec![EffectSpec::new("delay", &[30_000.0]), EffectSpec::new("gain", &[0.0])],
        ];
        all.into_iter()
            .map(|c| c.into_iter().filter(|e| delays || e.kind != "delay").collect())
            .collect()
    };
    let engine = |delays: bool, master_delay: bool| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let mut master = vec![EffectSpec::new("gain", &[0.0]), EffectSpec::new("pan", &[50.0]),
                              EffectSpec::new("limiter", &[0.0, 50.0])];
        if master_delay {
            master.insert(0, EffectSpec::new("delay", &[300.0]));
        }
        e.set_effects(MASTER, master).unwrap();
        let mut tracks = specs(&(0..channels.len()).map(|t| dir.join(format!("{t}.wav")))
            .collect::<Vec<_>>());
        for (spec, chain) in tracks.iter_mut().zip(chains(delays)) {
            spec.effects = chain;
        }
        e.set_tracks(&tracks).unwrap();
        e
    };
    let same = |a: &Engine, b: &Engine, blocks: usize, what: &str| {
        let ((la, ra, pa), (lb, rb, pb)) = (run(a, blocks), run(b, blocks));
        assert_eq!(pa[1..], pb[1..], "{what}: positions");
        assert!(la.iter().any(|&x| x != 0.0), "{what}: silence");
        for i in 0..blocks * BLOCK {
            assert!(la[i] == lb[i] && ra[i] == rb[i],
                    "{what}: frame {i}: {} {} vs {} {}", la[i], ra[i], lb[i], rb[i]);
        }
    };
    for master_delay in [false, true] {
        let (mut plain, mut delayed) = (engine(false, master_delay), engine(true, master_delay));
        let what = |s: &str| format!("{s}{}", if master_delay { ", mix track delayed" } else { "" });
        for e in [&mut plain, &mut delayed] {
            e.play().unwrap();
        }
        same(&plain, &delayed, 100, &what("playing"));
        for e in [&mut plain, &mut delayed] {
            e.seek(200_000).unwrap();
        }
        same(&plain, &delayed, 100, &what("after a seek"));
        for e in [&mut plain, &mut delayed] {
            e.set_loop(Some((220_000, 232_000)), LoopKind::Exact).unwrap();
            e.seek(220_000).unwrap();
        }
        // (more than four passes of the loop)
        same(&plain, &delayed, 200, &what("looping"));
        for e in [&mut plain, &mut delayed] {
            e.set_loop(None, LoopKind::Exact).unwrap();
            e.set_reverse(true).unwrap();
        }
        same(&plain, &delayed, 60, &what("backward"));
    }
}

#[test]
fn automation_lands_on_its_frames_through_delays() {
    // A time-coded track whose gains follow envelopes (steps and a ramp),
    // placed before, between and after delays: each gain reads its
    // automation at the time of the audio it gets, so the mix is the same
    // as with the same automation and no delays, frame for frame, played
    // and exported
    use mixengine::envelope::Envelope;
    let dir = tmp_dir("engine-automation-latency");
    write_wav24(&dir.join("a.wav"), 1, 48000, 300_000, |_, n| ((n * 5) % (1 << 18)) as i32);
    let gain = |points: Vec<(u64, f32)>| {
        let mut g = EffectSpec::new("gain", &[0.0]);
        g.envelopes = vec![Envelope::new(points)];
        g
    };
    let chain = |delays: bool| {
        let all = vec![
            gain(vec![(40_000, 0.0), (40_000, -6.0)]),
            EffectSpec::new("delay", &[300.0]),
            gain(vec![(60_000, 0.0), (70_000, -12.0)]),
            EffectSpec::new("delay", &[77.0]),
            gain(vec![(80_000, 0.0), (80_000, 6.0)]),
        ];
        all.into_iter().filter(|e| delays || e.kind != "delay").collect::<Vec<_>>()
    };
    let engine = |delays: bool| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let mut spec = TrackSpec::new(dir.join("a.wav"));
        spec.effects = chain(delays);
        e.set_tracks(&[spec]).unwrap();
        e
    };
    let (mut plain, mut delayed) = (engine(false), engine(true));
    for e in [&mut plain, &mut delayed] {
        e.seek(35_000).unwrap();
        e.play().unwrap();
    }
    let ((la, ra, _), (lb, rb, _)) = (run(&plain, 200), run(&delayed, 200));
    assert!(la.iter().any(|&x| x != 0.0));
    for i in 0..la.len() {
        assert!(la[i] == lb[i] && ra[i] == rb[i], "played: frame {i}: {} vs {}", la[i], lb[i]);
    }
    let export = |e: &Engine, name: &str| {
        let out = dir.join(name);
        e.export(&out, Some((0, 300_000)), &mut |_| true).unwrap();
        out
    };
    let read = |p: &std::path::Path| std::fs::read(p).unwrap();
    assert!(read(&export(&plain, "plain.flac")) == read(&export(&delayed, "delayed.flac")),
            "exported: not the same");
}

#[test]
fn automation_after_delays_follows_the_loop() {
    // In a loop, an effect after a delay gets, just after the wrap, the
    // end of the previous pass: its automation is read there (the first
    // pass, from before the loop: there), so the loop plays as without
    // the delay, frame for frame, exact or faded
    use mixengine::envelope::Envelope;
    use mixengine::mixer::LoopKind;
    let dir = tmp_dir("engine-automation-loop");
    write_wav24(&dir.join("a.wav"), 1, 48000, 300_000, |_, n| ((n * 5) % (1 << 18)) as i32 + 1000);
    let gain = || {
        let mut g = EffectSpec::new("gain", &[0.0]);
        // -20 dB before the loop, 0 dB from its start, -6 dB near its end
        g.envelopes = vec![Envelope::new(vec![(100_000, -20.0), (100_000, 0.0),
                                              (108_000, 0.0), (109_000, -6.0)])];
        g
    };
    let engine = |effects: Vec<EffectSpec>| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let mut spec = TrackSpec::new(dir.join("a.wav"));
        spec.effects = effects;
        e.set_tracks(&[spec]).unwrap();
        e
    };
    for kind in [LoopKind::Exact, LoopKind::Faded] {
        let mut delayed = engine(vec![EffectSpec::new("delay", &[2000.0]), gain(),
                                      EffectSpec::new("delay", &[333.0]), gain()]);
        let mut plain = engine(vec![gain(), gain()]);
        for e in [&mut plain, &mut delayed] {
            e.set_loop(Some((100_000, 110_000)), kind).unwrap();
            e.seek(98_000).unwrap();
            e.play().unwrap();
        }
        let ((la, ra, pa), (lb, rb, pb)) = (run(&plain, 300), run(&delayed, 300));
        assert_eq!(pa[1..], pb[1..]);
        assert!(la.iter().any(|&x| x != 0.0));
        for i in 0..la.len() {
            assert!(la[i] == lb[i] && ra[i] == rb[i],
                    "{kind:?}: frame {i}: {} vs {}", la[i], lb[i]);
        }
    }
}

#[test]
fn latencies_longer_than_the_read_ahead_still_play() {
    // A track's and the mix track's latencies together longer than the
    // decoders' read-ahead (1 s here): they read that much further, and it
    // plays as without (once the mix track has let out what it held, and
    // faded in)
    let dir = tmp_dir("engine-latency-readahead");
    write_wav24(&dir.join("a.wav"), 1, 48000, 400_000, |_, n| ((n * 3) % (1 << 18)) as i32 + 1000);
    let engine = |track: f32, master: f32| {
        let mut e = Engine::new(48000, 256 << 20, 1.0, 2);
        let mut spec = TrackSpec::new(dir.join("a.wav"));
        spec.effects = vec![EffectSpec::new("delay", &[track])];
        e.set_tracks(&[spec]).unwrap();
        e.set_effects(MASTER, vec![EffectSpec::new("delay", &[master])]).unwrap();
        e.seek(100_000).unwrap();
        e.play().unwrap();
        e
    };
    let (plain, delayed) = (engine(0.0, 0.0), engine(40_000.0, 30_000.0));
    let ((la, _, pa), (lb, _, pb)) = (run(&plain, 400), run(&delayed, 400));
    assert_eq!(pa[1..], pb[1..]);
    let (la, lb) = (&la[30_000 + BLOCK + LAT..], &lb[30_000 + BLOCK + LAT..]);
    assert!(la.iter().any(|&x| x != 0.0));
    let diff = (0..la.len()).find(|&i| la[i] != lb[i]);
    assert!(diff.is_none(), "frame {diff:?}: {:?} vs {:?}", diff.map(|i| la[i]), diff.map(|i| lb[i]));
    assert_eq!(delayed.status().unwrap().pauses.load(Ordering::Relaxed), 0);
}

#[test]
fn a_latency_a_parameter_lengthens_is_read_ahead_too() {
    // A track's latency made longer than the read-ahead (1 s here) by a
    // parameter (as a lookahead setting does), not when its chain was
    // made: the decoders read further ahead as soon as the mixer has it.
    // (The mixer may starve once as it finds the latency, at its first
    // block: it learns it from the plugin, then the decoders follow.)
    let dir = tmp_dir("engine-latency-param");
    write_wav24(&dir.join("a.wav"), 1, 48000, 600_000, |_, n| ((n * 3) % (1 << 18)) as i32 + 1000);
    let engine = |delay: f32, later: Option<f32>| {
        let mut e = Engine::new(48000, 256 << 20, 1.0, 2);
        let mut spec = TrackSpec::new(dir.join("a.wav"));
        spec.effects = vec![EffectSpec::new("delay", &[delay])];
        e.set_tracks(&[spec]).unwrap();
        if let Some(v) = later {
            e.set_param(0, 0, 0, v).unwrap();
        }
        e.seek(100_000).unwrap();
        e.play().unwrap();
        e
    };
    let later = engine(0.0, Some(60_000.0));
    run(&later, 50);
    let pauses = || later.status().unwrap().pauses.load(Ordering::Relaxed);
    let first = pauses();
    let (l, _, starts) = run(&later, 600);
    assert_eq!(pauses(), first, "starving");
    assert!(starts.windows(2).all(|w| w[1] == w[0] + BLOCK as u64));
    assert!(l.iter().any(|&x| x != 0.0));
}

#[test]
fn priming_long_latencies_is_spread_over_blocks() {
    // 64 tracks each delayed by the longest latency compensated: priming
    // them all at a start would take far longer than a block (a dropout).
    // It is spread over several blocks, left silent, before the fade-in;
    // what follows is as without the delays.
    let dir = tmp_dir("engine-prime-spread");
    write_wav24(&dir.join("a.wav"), 1, 48000, 600_000, |_, n| ((n * 3) % (1 << 18)) as i32 + 1000);
    let engine = |delay: f32| {
        let mut e = Engine::new(48000, 512 << 20, 1.0, 2);
        let specs: Vec<TrackSpec> = (0..64).map(|t| {
            let mut s = TrackSpec::new(dir.join("a.wav"));
            s.effects = vec![EffectSpec::new("delay", &[delay]),
                             EffectSpec::new("gain", &[-(t as f32) - 20.0])];
            s
        }).collect();
        e.set_tracks(&specs).unwrap();
        e.seek(300_000).unwrap();
        e.play().unwrap();
        e
    };
    let max = mixengine::effects::DELAY_MAX as f32;
    let (plain, delayed) = (engine(0.0), engine(max));
    let ((la, ra, pa), (lb, rb, pb)) = (run(&plain, 60), run(&delayed, 60));
    let primings = delayed.status().unwrap().primings.load(Ordering::Relaxed);
    assert!(primings >= 2, "primed in {primings} blocks");
    assert_eq!(pa[1..], pb[1..]);
    assert!(la.iter().any(|&x| x != 0.0));
    assert!(la == lb && ra == rb, "not the same");
}

#[test]
fn a_loop_renders_from_the_cache_as_from_the_files() {
    // A loop's rendering reads the tracks from the decoded-audio cache (no
    // file opened again): the same frames as from the files, with effects
    // that delay a track and the mix track (read beyond the loop's end);
    // and once the files are gone, still rendered (from the cache)
    let dir = tmp_dir("engine-loop-cache");
    write_wav24(&dir.join("a.wav"), 1, 48000, 300_000, |_, n| ((n * 5) % (1 << 18)) as i32);
    write_wav24(&dir.join("b.wav"), 2, 44100, 280_000, |c, n| ((n * 3 + c as u64 * 77) % (1 << 18)) as i32);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    let mut a = TrackSpec::new(dir.join("a.wav"));
    a.effects = vec![EffectSpec::new("delay", &[500.0]), EffectSpec::new("gain", &[-3.0])];
    let mut b = TrackSpec::new(dir.join("b.wav"));
    b.effects = vec![EffectSpec::new("pan", &[30.0])];
    e.set_tracks(&[a, b]).unwrap();
    e.set_effects(MASTER, vec![EffectSpec::new("delay", &[300.0]),
                               EffectSpec::new("limiter", &[-1.0, 50.0])]).unwrap();
    e.set_loop(Some((150_000, 170_000)), LoopKind::Rendered).unwrap();
    let job = e.loop_prime_job().unwrap().unwrap();
    assert!(job.cached());
    let cached = job.run().unwrap();
    let files = e.loop_prime_job().unwrap().unwrap().from_files().run().unwrap();
    assert!(cached.l.iter().any(|&x| x != 0.0));
    assert!(cached.l == files.l && cached.r == files.r, "not the same");
    std::fs::remove_file(dir.join("a.wav")).unwrap();
    std::fs::remove_file(dir.join("b.wav")).unwrap();
    let again = e.loop_prime_job().unwrap().unwrap().run().unwrap();
    assert!(again.l == files.l && again.r == files.r);
    assert!(e.prime(again).unwrap());
}

#[test]
fn a_time_delay_plays_a_track_later_or_earlier() {
    // The built-in Delay on a track: 10 ms (480 frames) later, uncompensated
    // (a wanted delay, no latency for the mix to make up for), the first
    // frames silent; -10 ms, that much earlier (its latency made up for,
    // nothing delayed).  Played and exported.
    let dir = tmp_dir("engine_time_delay");
    let frames = 100_000u64;
    let small = |c: usize, n: u64| ramp24(c, n) / 64;
    write_wav24(&dir.join("a.wav"), 1, 48000, frames, small);
    let v = |n: i64| if n < 0 { 0.0 } else { small(0, n as u64) as f32 / 8388608.0 };
    for (ms, shift) in [(10.0, 480i64), (-10.0, -480)] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 3);
        let mut spec = TrackSpec::new(dir.join("a.wav"));
        spec.effects = vec![EffectSpec::new("time-delay", &[ms])];
        e.set_tracks(&[spec]).unwrap();
        e.play().unwrap();
        let (l, _, starts) = run(&e, 20);
        assert_eq!(starts[0], 0);
        for (i, &x) in l[LAT..19 * BLOCK].iter().enumerate() {
            let n = i as i64 - shift;
            // (the first block fades in)
            assert!(i < BLOCK || (x - v(n)).abs() < 1e-6, "{ms} ms, at {i}: file frame {n}");
        }
        e.stop().unwrap();
        run(&e, 2);
        let out = dir.join("mix.flac");
        e.export(&out, None, &mut |_| true).unwrap();
        let mut s = mixengine::source::open(&out).unwrap();
        let (mut l, mut r) = (vec![0f32; 600], vec![0f32; 600]);
        s.read(&mut [&mut l[..], &mut r[..]]).unwrap();
        for (i, &x) in l.iter().enumerate() {
            assert!((x - v(i as i64 - shift)).abs() < 2.0 / 8388608.0, "{ms} ms exported, at {i}");
        }
        assert!(e.take_errors().is_empty());
    }
}

#[test]
fn a_negative_time_delay_is_as_long_at_any_rate() {
    // -1000 ms at 192 kHz: 192000 frames earlier, played and exported.
    // The latency compensated is as long in time as at 48 kHz (it was
    // 65536 frames at any rate: 341 ms here)
    let dir = tmp_dir("engine_time_delay_192k");
    let (rate, shift) = (192000u32, 192000i64);
    let frames = 260_000u64;
    let small = |c: usize, n: u64| ramp24(c, n) / 64;
    write_wav24(&dir.join("a.wav"), 1, rate, frames, small);
    let v = |n: i64| if n < 0 { 0.0 } else { small(0, n as u64) as f32 / 8388608.0 };
    let mut e = Engine::new(rate, 64 << 20, 2.0, 3);
    let mut spec = TrackSpec::new(dir.join("a.wav"));
    spec.effects = vec![EffectSpec::new("time-delay", &[-1000.0])];
    e.set_tracks(&[spec]).unwrap();
    e.play().unwrap();
    let (l, _, starts) = run(&e, 20);
    assert_eq!(starts[0], 0);
    for (i, &x) in l[LAT..19 * BLOCK].iter().enumerate() {
        let n = i as i64 + shift;
        // (the first block fades in)
        assert!(i < BLOCK || (x - v(n)).abs() < 1e-6, "at {i}: {x}, not file frame {n}");
    }
    e.stop().unwrap();
    run(&e, 2);
    let out = dir.join("mix.flac");
    e.export(&out, None, &mut |_| true).unwrap();
    let mut s = mixengine::source::open(&out).unwrap();
    let (mut l, mut r) = (vec![0f32; 600], vec![0f32; 600]);
    s.read(&mut [&mut l[..], &mut r[..]]).unwrap();
    for (i, &x) in l.iter().enumerate() {
        let n = i as i64 + shift;
        assert!((x - v(n)).abs() < 2.0 / 8388608.0, "exported, at {i}: not file frame {n}");
    }
    assert!(e.take_errors().is_empty());
}

#[test]
fn commands_wait_while_the_callback_drains_none_and_none_is_lost() {
    // A stream suspended: its callback, active, drains no command.  The
    // queue full, commands are kept back in order (they were dropped
    // after half a second each: a seek lost, the engine waiting for it
    // for good); the callback back, they all apply
    let dir = tmp_dir("engine-backlog");
    let path = dir.join("t.wav");
    write_wav24(&path, 1, 48000, 480_000, |_, n| (n % 1000) as i32);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&path)]).unwrap();
    e.pretend_stalled_callback(true);
    let t0 = std::time::Instant::now();
    for k in 0..1100u64 {
        e.seek(1000 + k).unwrap();
    }
    let waited = t0.elapsed();
    assert!(waited < Duration::from_secs(2), "{waited:?}: waited for each command");
    assert!(e.seek_pending());
    e.pretend_stalled_callback(false);
    let (mut l, mut r) = (vec![0f32; 256], vec![0f32; 256]);
    for _ in 0..4 {
        e.process(&mut l, &mut r).unwrap();
        let _ = e.state();
    }
    e.flush_commands();
    e.process(&mut l, &mut r).unwrap();
    assert!(!e.seek_pending(), "a seek lost");
    assert_eq!(e.state().position, 1000 + 1099);
}
