// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Live tracks (monitoring, docs/technical/RECORDING_DESIGN.md): what the input
//! gets, heard through a track as it comes in, stopped or playing

mod common;

use std::time::Duration;

use common::*;
use mixengine::effects::{EffectSpec, MoveSpec};
use mixengine::engine::{BusSpec, Engine, TrackSpec};

const CYCLE: usize = 1024;

/// What the input gets: frame n of it, distinct and quiet (the limiter
/// leaves it alone)
fn input_at(n: u64) -> f32 {
    ((n % 997) as f32 + 1.0) * 1e-4
}

/// Run `cycles` cycles, the input getting a cycle's frames before each
/// (from frame `from` of it): what came out (left)
fn run(e: &mut Engine, from: u64, cycles: u64, push: bool) -> Vec<f32> {
    let mut out = Vec::new();
    for k in 0..cycles {
        if push {
            let x: Vec<f32> = (0..CYCLE as u64).map(|i| input_at(from + k * CYCLE as u64 + i))
                .collect();
            e.push_input(&x, &x, 0).unwrap();
        }
        let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
        assert!(e.wait_ready(8 * CYCLE as u64, Duration::from_secs(5)));
        e.process(&mut l, &mut r).unwrap();
        out.extend(l);
    }
    out
}

/// Where in `out` the input starts, frame for frame from there to the end
fn lined_up(out: &[f32]) -> usize {
    let d = out.iter().position(|&x| x != 0.0).expect("nothing heard");
    for (i, &x) in out.iter().enumerate().skip(d) {
        assert!((x - input_at((i - d) as u64)).abs() < 1e-6,
                "frame {i}: {x}, the input's {}: {}", i - d, input_at((i - d) as u64));
    }
    d
}

#[test]
fn a_live_track_is_heard_stopped_as_the_input_gets_it() {
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::live()]).unwrap();
    e.start_input(None).unwrap();
    let out = run(&mut e, 0, 40, true);
    let d = lined_up(&out);
    assert!(d < 4 * CYCLE, "heard {d} frames late");
}

#[test]
fn a_live_track_muted_is_not_heard() {
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    let mut spec = TrackSpec::live();
    spec.mute = true;
    e.set_tracks(&[spec]).unwrap();
    e.start_input(None).unwrap();
    let out = run(&mut e, 0, 20, true);
    assert!(out.iter().all(|&x| x == 0.0));
}

#[test]
fn a_live_track_is_heard_with_the_project_playing() {
    // A track playing and a live one: what comes out is the track as
    // without the live one, plus the input
    let dir = tmp_dir("live-playing");
    let path = dir.join("t.wav");
    write_wav24(&path, 1, 48000, 400_000, |_, n| ((n % 5000) as i32 - 2500) * 100);
    let mut with = Engine::new(48000, 64 << 20, 1.0, 2);
    with.set_tracks(&[TrackSpec::new(&path), TrackSpec::live()]).unwrap();
    with.start_input(None).unwrap();
    let mut without = Engine::new(48000, 64 << 20, 1.0, 2);
    without.set_tracks(&[TrackSpec::new(&path)]).unwrap();
    for e in [&mut with, &mut without] {
        e.play().unwrap();
    }
    let a = run(&mut with, 0, 60, true);
    let b = run(&mut without, 0, 60, false);
    let live: Vec<f32> = a.iter().zip(&b).map(|(x, y)| x - y).collect();
    let d = live.iter().position(|&x| x.abs() > 1e-6).expect("the input not heard");
    for (i, &x) in live.iter().enumerate().skip(d) {
        assert!((x - input_at((i - d) as u64)).abs() < 1e-5, "frame {i}: {x}");
    }
}

#[test]
fn what_a_live_track_got_is_not_played_back() {
    // Played forward with the input heard, then backward over the same
    // frames, the input silent: backward, past the turn, the same as with
    // an input that never got anything (what the input got is not the
    // project's: not kept to be played again)
    let dir = tmp_dir("live-backward");
    let path = dir.join("t.wav");
    write_wav24(&path, 1, 48000, 400_000, |_, n| ((n % 5000) as i32 - 2500) * 100);
    let mut backward = Vec::new();
    for push in [true, false] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_tracks(&[TrackSpec::new(&path), TrackSpec::live()]).unwrap();
        e.start_input(None).unwrap();
        e.play().unwrap();
        let forward = run(&mut e, 0, 60, push);
        assert!(forward.iter().any(|&x| x != 0.0));
        e.set_reverse(true).unwrap();
        backward.push(run(&mut e, 0, 30, false));
    }
    assert!(backward[0].iter().any(|&x| x != 0.0), "nothing played backward");
    // (but for the turn: what was playing, the input with it, fading out)
    let turn = 2 * CYCLE;
    assert!(backward[0][turn..] == backward[1][turn..], "the input heard going forward came back");
}

#[test]
fn a_live_track_is_not_played_through_the_stretcher() {
    // At another speed than 1, live tracks are not heard (see
    // TrackSpec::live): what comes out is the stretched track alone, as
    // without the live one.  (The stretcher's blocks used to read the
    // input with a clock behind its cycle: a time that wrapped round.)
    let dir = tmp_dir("live-stretched");
    let path = dir.join("t.wav");
    write_wav24(&path, 1, 48000, 400_000, |_, n| ((n % 5000) as i32 - 2500) * 100);
    let mut with = Engine::new(48000, 64 << 20, 1.0, 2);
    with.set_tracks(&[TrackSpec::new(&path), TrackSpec::live()]).unwrap();
    with.start_input(None).unwrap();
    let mut without = Engine::new(48000, 64 << 20, 1.0, 2);
    without.set_tracks(&[TrackSpec::new(&path)]).unwrap();
    let mut outs = Vec::new();
    for (e, push) in [(&mut with, true), (&mut without, false)] {
        e.set_speed(1.5).unwrap();
        e.play().unwrap();
        let mut out = Vec::new();
        for k in 0..80u64 {
            if push {
                let x: Vec<f32> = (0..CYCLE as u64).map(|i| input_at(k * CYCLE as u64 + i))
                    .collect();
                e.push_input(&x, &x, 1_000_000_000 + k * 21_333_333).unwrap();
            }
            let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
            assert!(e.wait_ready(8 * CYCLE as u64, Duration::from_secs(5)));
            e.process_as_cycle(&mut l, &mut r, 1_000_000_000 + k * 21_333_333, 256).unwrap();
            out.extend(l);
        }
        outs.push(out);
    }
    assert!(outs[1].iter().any(|&x| x != 0.0), "nothing played");
    let differ = outs[0].iter().zip(&outs[1]).filter(|(a, b)| a != b).count();
    assert_eq!(differ, 0, "{differ} frames differ with a live track at speed 1.5");
}

/// A track playing a sound with no silence (through a send to a bus
/// with `send`, else straight to the mix track) and a live one, the input
/// silent; the probe on the track's send, or a node soloed (the track, the
/// bus): what comes out playing, then once stopped
fn stopped_after(send: bool, probe: bool, solo: Option<usize>) -> (Vec<f32>, Vec<f32>) {
    let dir = tmp_dir(&format!("live-stop-{send}-{probe}-{solo:?}"));
    let path = dir.join("t.wav");
    write_wav24(&path, 1, 48000, 400_000, |_, n| ((n % 109) as i32 - 54) * 20000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    let mut track = TrackSpec::new(&path);
    let mut buses = Vec::new();
    if send {
        track.effects = vec![EffectSpec::new("gain", &[-200.0]), EffectSpec::send(0, 0.0)];
        // (the send before the gain: the track itself silent, its send
        // not)
        track.effects.swap(0, 1);
        buses.push(BusSpec::default());
    }
    e.set_tracks_and_buses(&[track, TrackSpec::live()], buses).unwrap();
    e.start_input(None).unwrap();
    if probe {
        e.set_probe(Some((0, 1))).unwrap();
    }
    e.set_solo(solo).unwrap();
    let silent = |e: &mut Engine, cycles: usize| -> Vec<f32> {
        let mut out = Vec::new();
        for _ in 0..cycles {
            let z = vec![0f32; CYCLE];
            e.push_input(&z, &z, 0).unwrap();
            let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
            assert!(e.wait_ready(8 * CYCLE as u64, Duration::from_secs(5)));
            e.process(&mut l, &mut r).unwrap();
            out.extend(l);
        }
        out
    };
    e.play().unwrap();
    let playing = silent(&mut e, 40);
    e.stop().unwrap();
    let stopped = silent(&mut e, 40);
    (playing, stopped)
}

#[test]
fn stopping_with_a_live_track_leaves_only_the_input_heard() {
    // Straight to the mix, through a send to a bus (its copy of the last
    // block played was given again and again: a buzz), or probed before
    // that send, or soloed (the track, the bus): once stopped (faded out),
    // nothing comes out
    for (send, probe, solo) in [(false, false, None), (true, false, None), (true, true, None),
                                (false, false, Some(0)), (true, false, Some(2))] {
        let (playing, stopped) = stopped_after(send, probe, solo);
        assert!(playing[20 * CYCLE..].iter().any(|&x| x.abs() > 0.01),
                "send {send}, probe {probe}, solo {solo:?}: the track is heard");
        let loud = stopped[10 * CYCLE..].iter().filter(|&&x| x != 0.0).count();
        assert_eq!(loud, 0, "send {send}, probe {probe}, solo {solo:?}: stopped, still heard: {:?}",
                   &stopped[10 * CYCLE..10 * CYCLE + 8]);
    }
}

#[test]
fn a_live_track_is_heard_as_soon_whatever_it_moves_or_sends() {
    // An envelope send ahead of the sound, a send to a bus with a latency,
    // on the track or on the bus it goes through: it is not heard later,
    // stopped or playing.  A track from a file going there still is on time.
    let dir = tmp_dir("live-moves");
    let path = dir.join("music.wav");
    write_wav24(&path, 1, 48000, 200_000, |_, _| 0);
    let effect = |kind: &str, params: &[f32]| EffectSpec::new(kind, params);
    let mut ahead = effect("envelope-send", &[0.0, -6.0, -40.0, -30.0, 20.0, 300.0, 500.0, 500.0]);
    ahead.moves = vec![MoveSpec { effect: 1, param: 0, factor: 1.0, log: false, min: -60.0,
                                  max: 24.0, together: 0 }];
    let send = EffectSpec { bus: Some(1), ..effect("send", &[-200.0]) };
    let heard = |on_track: Vec<EffectSpec>, on_bus: Vec<EffectSpec>, playing: bool| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let mut live = TrackSpec::live();
        live.effects = on_track;
        live.output = Some(0).into();
        let mut music = TrackSpec::new(&path);
        music.effects = vec![EffectSpec { id: 1, ..effect("gain", &[0.0]) }];
        let bus = |effects| BusSpec { effects, ..Default::default() };
        e.set_tracks_and_buses(&[live, music], vec![bus(on_bus),
                                                    bus(vec![effect("delay", &[3000.0])])]).unwrap();
        e.start_input(None).unwrap();
        if playing {
            e.play().unwrap();
        }
        let out = run(&mut e, 0, 60, true);
        lined_up(&out)
    };
    for playing in [false, true] {
        let plain = heard(vec![], vec![], playing);
        for fx in [ahead.clone(), send.clone()] {
            assert_eq!(heard(vec![fx.clone()], vec![], playing), plain, "track, {}", fx.kind);
            assert_eq!(heard(vec![], vec![fx.clone()], playing), plain, "bus, {}", fx.kind);
        }
    }
}
