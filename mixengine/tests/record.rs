// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Recording (docs/technical/RECORDING_DESIGN.md): a take lands where it was played

mod common;

use std::sync::atomic::Ordering;
use std::time::Duration;

use common::*;
use mixengine::engine::{Engine, TrackSpec};
use mixengine::mixer::BLOCK;

const CYCLE: usize = 1024;
/// Frames from an output cycle's start until it is heard
const HEARD_LATENCY: u32 = 2048;

/// The time of output frame f (monotonic clock, ns)
fn at_frame(f: u64) -> u64 {
    1_000_000_000_000 + f * 1_000_000_000 / 48000
}

/// A track whose sample at frame n is n (in 24-bit steps): the frame a
/// sample comes from shows
fn frame_numbered(dir: &std::path::Path, frames: u64) -> std::path::PathBuf {
    let path = dir.join("frames.wav");
    write_wav24(&path, 1, 48000, frames, |_, n| (n % (1 << 22)) as i32);
    path
}

fn frame_of(x: f32) -> i64 {
    (x as f64 * 8388608.0).round() as i64
}

fn read(path: &std::path::Path) -> (usize, Vec<f32>) {
    let mut s = mixengine::source::open(path).unwrap();
    let (ch, n) = (s.channels(), s.frames() as usize);
    let mut bufs = vec![vec![0f32; n]; ch];
    let mut refs: Vec<&mut [f32]> = bufs.iter_mut().map(|b| &mut b[..]).collect();
    assert_eq!(s.read(&mut refs).unwrap(), n);
    (ch, bufs.swap_remove(0))
}

/// Play `cycles` output cycles from cycle `k0` on, each heard
/// HEARD_LATENCY frames after its start; `input` gets the output back as
/// it is heard (the person recorded playing it along), in pieces of
/// `piece` frames, `late` frames later (more than the input's latency
/// says: a converter's delay)
fn play(e: &mut Engine, k0: u64, cycles: u64, piece: usize, late: u64) {
    for k in k0..k0 + cycles {
        let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
        assert!(e.wait_ready(8 * CYCLE as u64, Duration::from_secs(5)));
        e.process_as_cycle(&mut l, &mut r, at_frame(k * CYCLE as u64), HEARD_LATENCY).unwrap();
        let heard = k * CYCLE as u64 + HEARD_LATENCY as u64;
        let mut at = 0;
        while at < CYCLE {
            let n = piece.min(CYCLE - at);
            e.push_input(&l[at..at + n], &r[at..at + n], at_frame(heard + at as u64 + late))
                .unwrap();
            at += n;
        }
    }
}

/// As play, but each cycle's sound pushed into the input 3 cycles later,
/// once heard (play pushes it at once, ahead of what is heard: placed by
/// guessing, which a take started as the playback starts gets wrong)
fn play_as_heard(e: &mut Engine, k0: u64, cycles: u64) {
    let mut held = std::collections::VecDeque::new();
    for k in k0..k0 + cycles {
        let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
        assert!(e.wait_ready(8 * CYCLE as u64, Duration::from_secs(5)));
        e.process_as_cycle(&mut l, &mut r, at_frame(k * CYCLE as u64), HEARD_LATENCY).unwrap();
        held.push_back((l, r, at_frame(k * CYCLE as u64 + HEARD_LATENCY as u64)));
        if held.len() > 3 {
            let (l, r, t) = held.pop_front().unwrap();
            e.push_input(&l, &r, t).unwrap();
        }
    }
}

/// One output cycle (k), not waiting for the decoders, its sound back
/// into the input as it is heard
/// One cycle `cycles` times as long as CYCLE, from cycle `k` on, without
/// waiting for the decoders
fn play_long(e: &mut Engine, k: u64, cycles: u64) {
    let n = CYCLE * cycles as usize;
    let (mut l, mut r) = (vec![0f32; n], vec![0f32; n]);
    e.process_as_cycle(&mut l, &mut r, at_frame(k * CYCLE as u64), HEARD_LATENCY).unwrap();
    let heard = k * CYCLE as u64 + HEARD_LATENCY as u64;
    for (i, (l, r)) in l.chunks(CYCLE).zip(r.chunks(CYCLE)).enumerate() {
        e.push_input(l, r, at_frame(heard + (i * CYCLE) as u64)).unwrap();
    }
}

#[test]
fn a_take_lands_where_it_was_played() {
    // What the output plays comes back into the input as it is heard:
    // the take, frame for frame, is the track at the positions it holds
    // (a null test).  In pieces other than the output's cycles, starting
    // from a seek; and arriving later than its latency says, the offset
    // set to that.
    let dir = tmp_dir("record-lands");
    let track = frame_numbered(&dir, 400_000);
    for (piece, late) in [(CYCLE, 0), (333, 0), (500, 96)] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
        e.start_input(None).unwrap();
        e.set_input_offset(-(late as i64));
        e.seek(100_000).unwrap();
        e.play().unwrap();
        play(&mut e, 0, 8, piece, late);
        // (FLAC and WAV takes alike)
        let ext = if late == 0 { "flac" } else { "wav" };
        let take_path = dir.join(format!("take-{piece}-{late}.{ext}"));
        e.record(&take_path, true).unwrap();
        play(&mut e, 8, 40, piece, late);
        let take = e.stop_recording().unwrap()
            .unwrap_or_else(|| panic!("piece {piece}, late {late}: no take"));
        // (known from its first block on: a take cut short placed by it)
        let begun = e.input_status().unwrap().take_start.load(std::sync::atomic::Ordering::Relaxed);
        assert_eq!(begun, take.start + 1);
        // A new take: the last one's start is gone at once
        e.record(&dir.join(format!("again-{piece}-{late}.{ext}")), true).unwrap();
        assert_eq!(e.input_status().unwrap().take_start.load(std::sync::atomic::Ordering::Relaxed), 0);
        let _ = e.stop_recording();
        assert_eq!(take.path, take_path);
        assert!(take.frames >= 39 * CYCLE as u64, "{} frames, {} pauses", take.frames,
                e.status().unwrap().pauses.load(std::sync::atomic::Ordering::Relaxed));
        let (ch, x) = read(&take_path);
        assert_eq!((ch, x.len() as u64), (1, take.frames));
        assert!(take.start > 100_000);
        for (j, &v) in x.iter().enumerate() {
            assert_eq!(frame_of(v), (take.start + j as u64) as i64 % (1 << 22),
                       "piece {piece}, late {late}: frame {j} of the take");
        }
    }
}

#[test]
fn a_take_goes_on_through_the_mixer_starving() {
    // A cycle longer than the read-ahead (as when the system stalls the
    // output): the decoders, woken between cycles only, cannot keep up
    // within it, so the mixer starves, pauses where it is and goes on from
    // there once decoded.  The take goes on, frame for frame, what the
    // input got meanwhile left out, each pause noted with it
    let dir = tmp_dir("record-starve");
    let track = frame_numbered(&dir, 6_000_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.seek(100_000).unwrap();
    e.play().unwrap();
    play(&mut e, 0, 8, CYCLE, 0);
    let path = dir.join("take.wav");
    e.record(&path, true).unwrap();
    play(&mut e, 8, 4, CYCLE, 0);
    let status = e.status().unwrap();
    let paused = status.pauses.load(Ordering::Relaxed);
    // (two seconds in one cycle, the read-ahead one second)
    let long = 2 * 48000 / CYCLE as u64;
    play_long(&mut e, 12, long);
    assert!(status.pauses.load(Ordering::Relaxed) > paused, "never starved");
    let k = 12 + long;
    play(&mut e, k, 20, CYCLE, 0);
    assert!(e.recording_ended().is_none(), "the take ended at a pause");
    let take = e.stop_recording().unwrap().expect("a take");
    let (_, x) = read(&path);
    assert_eq!(x.len() as u64, take.frames);
    assert!(!take.pauses.is_empty(), "no pause noted");
    // Frame for frame where it was played, but for the blocks faded out
    // and in around each pause (heard so; a short one may leave nothing
    // still to hear, nor to note): each a stretch of two blocks at most
    let wrong: Vec<usize> = x.iter().enumerate()
        .filter(|&(j, &v)| frame_of(v) != (take.start + j as u64) as i64 % (1 << 22))
        .map(|(j, _)| j).collect();
    let starts: Vec<usize> = (0..wrong.len())
        .filter(|&i| i == 0 || wrong[i] != wrong[i - 1] + 1).collect();
    for &i in &starts {
        let len = wrong[i..].iter().enumerate().take_while(|&(k, &j)| j == wrong[i] + k).count();
        assert!(len <= 2 * BLOCK + 2, "{len} frames wrong from frame {}, pauses {:?}",
                wrong[i], take.pauses);
    }
    let pauses = status.pauses.load(Ordering::Relaxed) - paused;
    assert!(starts.len() as u64 <= pauses, "{} stretches wrong, {pauses} pauses", starts.len());
    for &(at, frames) in &take.pauses {
        assert!(at > take.start && at < take.start + take.frames && frames > 0, "{at} {frames}");
    }
}

/// Record a frame-numbered track from cycle 8 on, its sound back into the
/// input as it is heard.  At each (cycle, frames) of `slips` the output
/// falls that much further behind, the input going on (0.5 meanwhile); the
/// input's cycles `lost` are never given to it.  The take, and its
/// samples.
fn record_with_dropouts(name: &str, slips: &[(u64, u64)], lost: std::ops::Range<u64>)
                        -> (mixengine::record::Take, Vec<f32>) {
    let dir = tmp_dir(name);
    let track = frame_numbered(&dir, 2_000_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.seek(100_000).unwrap();
    e.play().unwrap();
    let path = dir.join("take.wav");
    let mut late = 0;
    for k in 0..60 {
        if k == 8 {
            e.record(&path, true).unwrap();
        }
        if let Some(&(_, more)) = slips.iter().find(|s| s.0 == k) {
            // (what the input gets before the output is known to be late)
            let gap = vec![0.5; more as usize];
            let from = k * CYCLE as u64 + late + HEARD_LATENCY as u64;
            for (i, x) in gap.chunks(CYCLE).enumerate() {
                e.push_input(x, x, at_frame(from + (i * CYCLE) as u64)).unwrap();
            }
            late += more;
        }
        let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
        assert!(e.wait_ready(8 * CYCLE as u64, Duration::from_secs(5)));
        let at = k * CYCLE as u64 + late;
        e.process_as_cycle(&mut l, &mut r, at_frame(at), HEARD_LATENCY).unwrap();
        if !lost.contains(&k) {
            e.push_input(&l, &r, at_frame(at + HEARD_LATENCY as u64)).unwrap();
        }
    }
    assert!(e.recording_ended().is_none(), "the take ended by itself");
    let take = e.stop_recording().unwrap().expect("a take");
    let (_, x) = read(&path);
    assert_eq!(x.len() as u64, take.frames);
    (take, x)
}

/// The take's frames not the ones played there: (position, how many) of
/// each stretch
fn misplaced(take: &mixengine::record::Take, x: &[f32]) -> Vec<(u64, u64)> {
    let mut wrong: Vec<(u64, u64)> = Vec::new();
    for (j, &v) in x.iter().enumerate() {
        let at = take.start + j as u64;
        if frame_of(v) != at as i64 % (1 << 22) {
            match wrong.last_mut() {
                Some(last) if last.0 + last.1 == at => last.1 += 1,
                _ => wrong.push((at, 1)),
            }
        }
    }
    wrong
}

#[test]
fn a_take_follows_times_that_slide_and_lands_by_the_last() {
    // Two clocks just started: the sound steady, frame for frame, but the
    // times it is reported at settling over some seconds, by up to 34
    // frames a cycle, past where they end and back.  No dropout, nothing
    // left out: the take placed by the last times.  A real dropout
    // meanwhile is still one
    let dir = tmp_dir("record-slide");
    let track = frame_numbered(&dir, 2_000_000);
    for gap in [0u64, 2000] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
        e.start_input(None).unwrap();
        e.seek(100_000).unwrap();
        e.play().unwrap();
        let path = dir.join(format!("take-{gap}.wav"));
        let mut slid = Vec::new();
        for k in 0..240 {
            if k == 8 {
                e.record(&path, true).unwrap();
            }
            let late = if k >= 100 { gap } else { 0 };
            if k == 100 && gap > 0 {
                let from = k * CYCLE as u64 + HEARD_LATENCY as u64;
                let x = vec![0.5; gap as usize];
                e.push_input(&x, &x, at_frame(from)).unwrap();
            }
            let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
            assert!(e.wait_ready(8 * CYCLE as u64, Duration::from_secs(5)));
            let at = k * CYCLE as u64 + late;
            e.process_as_cycle(&mut l, &mut r, at_frame(at), HEARD_LATENCY).unwrap();
            let t = k as f64;
            let slide = (-900.0 * (-t / 25.0).exp() * (t / 25.0).cos()).round() as i64;
            slid.push(slide);
            e.push_input(&l, &r, at_frame((at + HEARD_LATENCY as u64).wrapping_add_signed(slide)))
                .unwrap();
        }
        let step = slid.windows(2).skip(8).map(|w| (w[1] - w[0]).abs()).max().unwrap();
        assert!((30..=34).contains(&step), "{step}");
        let take = e.stop_recording().unwrap().expect("a take");
        let (_, x) = read(&path);
        let start = take.start as i64 + take.shift;
        assert!(take.shift.abs() > 400, "{}", take.shift);
        let begun = e.input_status().unwrap().take_start.load(Ordering::Relaxed);
        assert_eq!(begun as i64, start + 1);
        let wrong = x.iter().enumerate().filter(|&(j, &v)| frame_of(v) != start + j as i64).count();
        if gap == 0 {
            assert_eq!((take.pauses.len(), wrong), (0, 0));
            assert_eq!(take.frames, 232 * CYCLE as u64);
        } else {
            assert_eq!(take.pauses.len(), 1, "{:?}", take.pauses);
            assert!((take.pauses[0].1 as i64 - gap as i64).abs() <= 34, "{:?}", take.pauses);
        }
    }
}

#[test]
fn a_take_goes_on_through_the_output_falling_behind() {
    // An output interrupted (an underrun): what is heard goes on from
    // where it was, later.  The take goes on, every frame where it was
    // played but for as many as the interruption lasted, noted
    for slips in [&[(20, 48)][..], &[(20, 1024)], &[(20, 3000)], &[(20, 700), (40, 5000)]] {
        let (take, x) = record_with_dropouts("record-behind", slips, 0..0);
        assert_eq!(misplaced(&take, &x), take.pauses, "{slips:?}");
        assert_eq!(take.pauses.iter().map(|p| p.1).sum::<u64>(),
                   slips.iter().map(|s| s.1).sum::<u64>(), "{slips:?}");
        // (all of it up to the end)
        assert_eq!(take.frames, 52 * CYCLE as u64);
    }
    // Again before the first is made up for: one dropout, as long as both,
    // over the first's frames only
    let (take, x) = record_with_dropouts("record-behind", &[(20, 3000), (21, 1000)], 0..0);
    let at = take.start + 12 * CYCLE as u64;
    assert_eq!((misplaced(&take, &x), take.pauses), (vec![(at, 3000)], vec![(at, 4000)]));
}

#[test]
fn a_take_goes_on_where_the_input_lost_frames() {
    // Silence in their place, what follows where it was played
    let (take, x) = record_with_dropouts("record-lost", &[], 20..25);
    let gap = 5 * CYCLE as u64;
    assert_eq!(take.pauses, [(take.start + 12 * CYCLE as u64, gap)]);
    assert_eq!(misplaced(&take, &x), take.pauses);
    assert!(x[12 * CYCLE..17 * CYCLE].iter().all(|&v| v == 0.0));
    assert_eq!(take.frames, 52 * CYCLE as u64);
}

#[test]
fn a_take_asked_for_right_after_a_seek_starts_where_it_went() {
    // What was heard before the seek goes on for the output's latency: a
    // take asked for meanwhile starts over at the jump, whole from there
    let dir = tmp_dir("record-after-seek");
    let track = frame_numbered(&dir, 400_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.play().unwrap();
    play_as_heard(&mut e, 0, 20);
    e.seek(200_000).unwrap();
    let path = dir.join("a.wav");
    e.record(&path, true).unwrap();
    play_as_heard(&mut e, 20, 60);
    assert!(e.recording_ended().is_none(), "the take ended by itself");
    let take = e.stop_recording().unwrap().expect("a take");
    let (_, x) = read(&path);
    assert_eq!(x.len() as u64, take.frames);
    // (a little early: the sound is given to the input 3 cycles late here)
    assert!((199_000..203_000).contains(&take.start), "{}", take.start);
    assert!(take.frames > 50 * CYCLE as u64, "{}", take.frames);
    // (its first frames: the seek's fade in)
    assert_eq!(misplaced(&take, &x[..]).iter().filter(|w| w.0 > take.start + 1024).count(), 0);
}

#[test]
fn a_take_ends_when_the_playback_jumps() {
    let dir = tmp_dir("record-ends");
    let track = frame_numbered(&dir, 400_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.play().unwrap();
    play(&mut e, 0, 4, CYCLE, 0);
    e.record(&dir.join("a.wav"), false).unwrap();
    play(&mut e, 4, 30, CYCLE, 0);
    // A seek, near or far: the take ends there (a near one is no dropout)
    let here = e.state().position;
    e.seek(here + 2000).unwrap();
    play(&mut e, 34, 10, CYCLE, 0);
    let near = (0..100).find_map(|_| {
        std::thread::sleep(Duration::from_millis(10));
        e.recording_ended()
    }).expect("the take ended").unwrap().unwrap();
    assert_eq!(near.pauses, []);
    e.record(&dir.join("a.wav"), false).unwrap();
    play(&mut e, 44, 30, CYCLE, 0);
    e.seek(300_000).unwrap();
    play(&mut e, 74, 10, CYCLE, 0);
    let ended = (0..100).find_map(|_| {
        std::thread::sleep(Duration::from_millis(10));
        e.recording_ended()
    }).expect("the take ended").unwrap().unwrap();
    let (ch, x) = read(&dir.join("a.wav"));
    assert_eq!((ch, x.len() as u64), (2, ended.frames));
    assert!(ended.start < 300_000 && ended.start + ended.frames <= 300_000);
    // (nothing more after it)
    assert_eq!(e.stop_recording().unwrap(), None);
    // Stopped: recording waits for the playback
    e.stop().unwrap();
    e.record(&dir.join("b.wav"), true).unwrap();
    play(&mut e, 84, 6, CYCLE, 0);
    assert_eq!(e.stop_recording().unwrap(), None);
    assert!(!dir.join("b.wav").exists());
}

#[test]
fn a_take_being_recorded_can_be_read_up_to_the_last_second() {
    // (given to the system every second: after a crash, the file holds
    // what was recorded until then; a WAV's header brought up to date, a
    // FLAC read up to its last whole frame)
    for ext in ["wav", "flac"] {
        take_readable_while_recorded(ext);
    }
}

fn take_readable_while_recorded(ext: &str) {
    let dir = tmp_dir(&format!("record-crash-{ext}"));
    let track = frame_numbered(&dir, 400_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.play().unwrap();
    play(&mut e, 0, 4, CYCLE, 0);
    let path = dir.join(format!("take.{ext}"));
    e.record(&path, true).unwrap();
    play(&mut e, 4, 30, CYCLE, 0);
    // (given to the system once a second: on a busy machine, a little
    // later; waited for, up to 5 s, rather than a fixed time)
    std::thread::sleep(Duration::from_millis(1000));
    play(&mut e, 34, 1, CYCLE, 0);
    let deadline = std::time::Instant::now() + Duration::from_secs(5);
    let x = loop {
        std::thread::sleep(Duration::from_millis(100));
        let readable = std::fs::metadata(&path).is_ok_and(|m| m.len() > 0)
            && mixengine::source::open(&path).is_ok_and(|s| s.frames() >= 29 * CYCLE as u64);
        if readable || std::time::Instant::now() > deadline {
            break read(&path).1;
        }
    };
    assert!(x.len() >= 29 * CYCLE, "{ext}: {} frames readable while recording", x.len());
    let first = frame_of(x[0]);
    for (j, &v) in x.iter().enumerate() {
        assert_eq!(frame_of(v), first + j as i64, "{ext}: frame {j}");
    }
    let status = e.input_status().unwrap();
    assert!(status.recorded.load(std::sync::atomic::Ordering::Relaxed) >= x.len() as u64);
    assert_eq!(status.lost.load(std::sync::atomic::Ordering::Relaxed), 0);
    e.stop_recording().unwrap().unwrap();
}

#[test]
fn the_inputs_level_and_clips_are_measured() {
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.start_input(None).unwrap();
    let st = e.input_status().unwrap();
    e.push_input(&[0.25, -0.5, 1.0], &[0.0, 0.1, -0.2], 0).unwrap();
    let peak = |i: usize| f32::from_bits(st.peaks[i].swap(0, std::sync::atomic::Ordering::Relaxed));
    assert_eq!((peak(0), peak(1)), (1.0, 0.2));
    assert_eq!(st.clips.load(std::sync::atomic::Ordering::Relaxed), 1);
}

#[test]
fn a_take_goes_on_through_a_frame_of_rounding() {
    // Blocks placed a few frames off where the take is (the rounding of
    // the times): the take goes on, contiguous; a jump ends it
    let dir = tmp_dir("record-jitter");
    let track = frame_numbered(&dir, 400_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.play().unwrap();
    play(&mut e, 0, 4, CYCLE, 0);
    e.record(&dir.join("t.wav"), true).unwrap();
    for k in 4..20u64 {
        let (mut l, mut r) = (vec![0f32; CYCLE], vec![0f32; CYCLE]);
        e.process_as_cycle(&mut l, &mut r, at_frame(k * CYCLE as u64), HEARD_LATENCY).unwrap();
        // (one frame early or late every other cycle)
        let wobble = if k % 2 == 0 { 1 } else { 0 };
        let heard = k * CYCLE as u64 + HEARD_LATENCY as u64 + wobble;
        e.push_input(&l, &r, at_frame(heard)).unwrap();
    }
    assert!(e.recording_ended().is_none(), "the take was cut");
    let take = e.stop_recording().unwrap().unwrap();
    assert_eq!(take.frames, 16 * CYCLE as u64);
}

#[test]
fn a_take_goes_on_past_the_end_of_the_project() {
    // Playing stops at the end of the project, but not while a take is
    // being recorded: past the end (silence), and with no tracks at all;
    // once the take is stopped, the end stops playing again
    let dir = tmp_dir("record-past-end");
    let track = frame_numbered(&dir, 60_000);
    for tracks in [vec![TrackSpec::new(&track)], vec![]] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_tracks(&tracks).unwrap();
        e.start_input(None).unwrap();
        // (as MixLab does: recording, then playing from where it is; the
        // input arriving after what it holds was heard, as a device's
        // does, not before: see play_as_heard)
        let take_path = dir.join(format!("take-{}.wav", tracks.len()));
        e.record(&take_path, true).unwrap();
        e.play().unwrap();
        // (108 cycles: 110592 frames, beyond the track's 60000)
        play_as_heard(&mut e, 0, 108);
        assert!(e.state().playing, "{} tracks: stopped at the end", tracks.len());
        let take = e.stop_recording().unwrap().expect("a take");
        assert!(take.frames > 90_000, "{} tracks: {} frames", tracks.len(), take.frames);
        if !tracks.is_empty() {
            // (what the track played, then silence)
            let (_, x) = read(&take_path);
            let end = (60_000 - take.start) as usize;
            assert_eq!(frame_of(x[end - 1]), 59_999);
            assert!(x[end + 100..].iter().all(|&v| v == 0.0));
        }
        play_as_heard(&mut e, 108, 4);
        assert!(!e.state().playing, "{} tracks: played on after the take", tracks.len());
    }
}

#[test]
fn a_take_ended_by_itself_lets_the_end_stop_playing_again() {
    // No tracks: a take, ended by a seek (a jump): the end stops playing
    // again, without the take being stopped
    let dir = tmp_dir("record-past-end-ended");
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[]).unwrap();
    e.start_input(None).unwrap();
    e.record(&dir.join("a.wav"), true).unwrap();
    e.play().unwrap();
    play_as_heard(&mut e, 0, 30);
    e.seek(1000).unwrap();
    play_as_heard(&mut e, 30, 10);
    let ended = (0..100).find_map(|_| {
        std::thread::sleep(Duration::from_millis(10));
        e.recording_ended()
    });
    assert!(ended.is_some(), "the take did not end");
    play_as_heard(&mut e, 40, 4);
    assert!(!e.state().playing, "played on past the end after the take");
}

#[test]
fn the_state_is_not_stale_while_a_command_is_pending() {
    // Played to the end (stopped by itself): a command then (recording
    // armed) leaves the state saying stopped, not what was last asked
    let dir = tmp_dir("record-state");
    let track = frame_numbered(&dir, 30_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.play().unwrap();
    play_as_heard(&mut e, 0, 40);
    assert!(!e.state().playing && e.state().ended);
    e.record(&dir.join("a.wav"), true).unwrap();
    assert!(!e.state().playing, "playing, said while the command is pending");
    e.play().unwrap();
    assert!(e.state().playing);
    // (and what is asked is said at once: a stop while playing)
    play_as_heard(&mut e, 40, 10);
    assert!(e.state().playing);
    e.stop().unwrap();
    assert!(!e.state().playing, "stopping, said still playing");
}

/// How many times this process's thread of that name was switched out
/// (it slept or was preempted), from /proc
fn switches(name: &str) -> u64 {
    let mut found = None;
    for task in std::fs::read_dir("/proc/self/task").unwrap().flatten() {
        let comm = std::fs::read_to_string(task.path().join("comm")).unwrap_or_default();
        if comm.trim() == name {
            let status = std::fs::read_to_string(task.path().join("status")).unwrap();
            let n: u64 = status.lines()
                .filter(|l| l.starts_with("voluntary_ctxt_switches")
                        || l.starts_with("nonvoluntary_ctxt_switches"))
                .map(|l| l.split_whitespace().last().unwrap().parse::<u64>().unwrap())
                .sum();
            assert!(found.is_none(), "two threads named {name}");
            found = Some(n);
        }
    }
    found.unwrap_or_else(|| panic!("no thread named {name}"))
}

#[test]
fn the_take_writer_sleeps_while_nothing_is_recorded() {
    // (in a child: the other tests' writers have the same name)
    let out = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "take_writer_asleep_child", "--nocapture", "--include-ignored"])
        .env("TAKE_WRITER_ASLEEP", "1")
        .output().unwrap();
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(out.status.success() && stdout.contains("ASLEEP OK"),
            "{stdout}{}", String::from_utf8_lossy(&out.stderr));
}

#[test]
#[ignore = "run by the_take_writer_sleeps_while_nothing_is_recorded"]
fn take_writer_asleep_child() {
    // The input open, as while monitoring, without a take: the input's
    // side sends the writer nothing, and the writer does not wake (it
    // polled every 5 ms)
    if std::env::var("TAKE_WRITER_ASLEEP").is_err() {
        return;
    }
    let dir = tmp_dir("record-asleep");
    let track = frame_numbered(&dir, 400_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.play().unwrap();
    std::thread::sleep(Duration::from_millis(50));
    let before = switches("mixengine-takes");
    play(&mut e, 0, 20, CYCLE, 0);
    std::thread::sleep(Duration::from_millis(300));
    let woke = switches("mixengine-takes") - before;
    assert!(woke <= 1, "the writer woke {woke} times with nothing to write");
    // Recording: it wakes about once per 1024 frames queued, and the
    // take holds every frame
    let path = dir.join("take.wav");
    e.record(&path, true).unwrap();
    play(&mut e, 20, 40, CYCLE, 0);
    let take = e.stop_recording().unwrap().expect("a take");
    let (_, x) = read(&path);
    assert_eq!(x.len() as u64, take.frames);
    assert!(take.frames >= 30 * CYCLE as u64, "{} frames", take.frames);
    println!("ASLEEP OK (woke {woke} times with nothing to write)");
}

/// This process's threads of that name, by id
fn threads_named(name: &str) -> Vec<String> {
    std::fs::read_dir("/proc/self/task").unwrap().flatten()
        .filter(|t| std::fs::read_to_string(t.path().join("comm")).unwrap_or_default().trim()
                == name)
        .map(|t| t.file_name().to_string_lossy().into_owned())
        .collect()
}

#[test]
fn a_take_is_synced_by_one_thread_that_ends_with_it() {
    // (in a child: the other tests' takes have such threads too)
    let out = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", "take_sync_child", "--nocapture", "--include-ignored"])
        .env("TAKE_SYNC", "1")
        .output().unwrap();
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(out.status.success() && stdout.contains("SYNC OK"),
            "{stdout}{}", String::from_utf8_lossy(&out.stderr));
}

#[test]
#[ignore = "run by a_take_is_synced_by_one_thread_that_ends_with_it"]
fn take_sync_child() {
    // One thread syncs the take every second for as long as it lasts
    // (one was started for each sync before); the take ended, it syncs a
    // last time and ends by itself, the stop not waiting for it
    if std::env::var("TAKE_SYNC").is_err() {
        return;
    }
    let dir = tmp_dir("record-sync");
    let track = frame_numbered(&dir, 1_000_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.play().unwrap();
    play(&mut e, 0, 8, CYCLE, 0);
    assert!(threads_named("mixengine-sync").is_empty());
    e.record(&dir.join("take.wav"), true).unwrap();
    play(&mut e, 8, 10, CYCLE, 0);
    let t0 = std::time::Instant::now();
    while threads_named("mixengine-sync").is_empty() {
        assert!(t0.elapsed() < Duration::from_secs(2), "no sync thread");
        std::thread::sleep(Duration::from_millis(5));
    }
    let first = threads_named("mixengine-sync");
    assert_eq!(first.len(), 1);
    for k in 0..25 {
        play(&mut e, 18 + k * 4, 4, CYCLE, 0);
        std::thread::sleep(Duration::from_millis(100));
        assert!(e.recording_ended().is_none(), "the take ended");
        assert_eq!(threads_named("mixengine-sync"), first, "another sync thread");
    }
    e.stop_recording().unwrap().expect("a take");
    let t0 = std::time::Instant::now();
    while !threads_named("mixengine-sync").is_empty() {
        assert!(t0.elapsed() < Duration::from_secs(5), "the sync thread did not end");
        std::thread::sleep(Duration::from_millis(5));
    }
    println!("SYNC OK (ended {} ms after the stop)", t0.elapsed().as_millis());
}

#[test]
fn a_take_that_cannot_be_written_ends_saying_why() {
    // The disk full, as a file size limit (in a child: the limit is the
    // whole process's), FLAC and WAV
    for ext in ["flac", "wav"] {
        let out = std::process::Command::new(std::env::current_exe().unwrap())
            .args(["--exact", "take_cut_short_child", "--nocapture", "--include-ignored"])
            .env("TAKE_CUT_SHORT", ext)
            .output().unwrap();
        let stdout = String::from_utf8_lossy(&out.stdout);
        assert!(out.status.success() && stdout.contains("CUT SHORT OK"),
                "{ext}: {stdout}{}", String::from_utf8_lossy(&out.stderr));
    }
}

#[test]
#[ignore = "run by a_take_that_cannot_be_written_ends_saying_why"]
fn take_cut_short_child() {
    let Ok(ext) = std::env::var("TAKE_CUT_SHORT") else { return };
    let dir = tmp_dir(&format!("record-full-{ext}"));
    let track = frame_numbered(&dir, 400_000);
    let take_path = dir.join(format!("full.{ext}"));
    let _ = std::fs::remove_file(&take_path);
    let limit: u64 = if ext == "flac" { 4_000 } else { 16_000 };
    // Files may not grow past LIMIT (FLAC: this compresses well; past it
    // before the writer's first update of the file) (writes past it fail, EFBIG, rather
    // than the process being killed)
    #[repr(C)]
    struct Rlimit { cur: u64, max: u64 }
    extern "C" {
        fn setrlimit(resource: i32, limit: *const Rlimit) -> i32;
        fn signal(sig: i32, handler: usize) -> usize;
    }
    const RLIMIT_FSIZE: i32 = 1;
    const SIGXFSZ: i32 = 25;
    const SIG_IGN: usize = 1;
    unsafe {
        signal(SIGXFSZ, SIG_IGN);
        assert_eq!(setrlimit(RLIMIT_FSIZE, &Rlimit { cur: limit, max: u64::MAX }), 0);
    }
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.seek(100_000).unwrap();
    e.play().unwrap();
    play(&mut e, 0, 8, CYCLE, 0);
    e.record(&take_path, true).unwrap();
    play(&mut e, 8, 60, CYCLE, 0);
    // (the writer brings the file up to date every second: the failure
    // found then, what is written buffered until then)
    std::thread::sleep(Duration::from_millis(1500));
    play(&mut e, 68, 140, CYCLE, 0);
    let recorded = e.input_status().unwrap().recorded.load(Ordering::Relaxed);
    // The take ended by itself, without a stop: the one recording hears
    // of it at once
    let mut ended = None;
    for _ in 0..200 {
        ended = e.recording_ended();
        if ended.is_some() {
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    let take = ended.expect("the take did not end by itself").unwrap()
        .expect("a take, cut short");
    assert!(e.stop_recording().unwrap().is_none(), "a stop found a take still under way");
    let size = std::fs::metadata(&take_path).map(|m| m.len()).unwrap_or(0);
    let error = take.error.unwrap_or_else(|| panic!("no error reported: {recorded} frames, {} in the take, file {size} bytes", take.frames));
    // Nothing counted after the failure: fewer frames than played, the
    // take as far as it was written, readable
    assert!(recorded < 150 * CYCLE as u64, "{recorded} frames counted ({error}; file {size} bytes, take {})", take.frames);
    assert!(size <= limit);
    let mut src = mixengine::source::open(&take_path).unwrap();
    let mut buf = vec![0f32; 300_000];
    let n = src.read(&mut [&mut buf]).unwrap();
    assert!(n > 0 && n as u64 <= take.frames, "{n} frames read of {}", take.frames);
    println!("CUT SHORT OK ({error}; {n} frames read, {} counted)", take.frames);
}

#[test]
fn a_take_that_ends_by_itself_as_it_is_stopped_is_answered_once() {
    // The playback jumps, and the take is stopped at once: stop gives
    // that take, nothing is left over to be told later as a take that
    // "ended by itself", and the next take's answer is its own.  (When
    // the writer sees the jump only while answering the stop, it answers
    // twice, the take and the stop's reply, and the stop takes both: a
    // race this test hits now and then, with the other tests running.)
    let dir = tmp_dir("record-once");
    let track = frame_numbered(&dir, 400_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&track)]).unwrap();
    e.start_input(None).unwrap();
    e.play().unwrap();
    play(&mut e, 0, 4, CYCLE, 0);
    e.record(&dir.join("a.wav"), false).unwrap();
    play(&mut e, 4, 30, CYCLE, 0);
    e.seek(300_000).unwrap();
    // (stopped at once: the writer may not have seen the jump yet, and
    // sees it while answering the stop)
    play(&mut e, 34, 10, CYCLE, 0);
    let take = e.stop_recording().unwrap().expect("the take");
    assert!(take.frames > 0);
    std::thread::sleep(Duration::from_millis(300));
    assert!(e.recording_ended().is_none(), "an answer left over");
    // The next take's answer is its own
    e.record(&dir.join("b.wav"), false).unwrap();
    play(&mut e, 44, 10, CYCLE, 0);
    let b = e.stop_recording().unwrap().expect("the next take");
    assert_eq!(b.path, dir.join("b.wav"));
}

/// A take of `cycles` cycles of `cycle` frames at `rate`, from cycle 8 on,
/// of what `history` says is heard, each cycle's input coming `latency`
/// frames after it was captured, at times off by `slide(cycle)` frames;
/// the input: each frame's own project position where the playback runs,
/// else 0.  The take, and the frames not where they were played
fn take_of(name: &str, rate: u32, cycle: u64, cycles: u64, latency: u64,
           history: &mixengine::heard::History, slide: impl Fn(u64) -> f64)
           -> (mixengine::record::Take, Vec<(u64, u64)>) {
    use mixengine::heard::{Heard, HeardNow};
    let path = tmp_dir(name).join("take.wav");
    let heard = std::sync::Arc::new(Heard::default());
    let (recorder, mut input) = mixengine::record::Recorder::start(rate, heard.clone());
    let ns = |f: f64| (1e12 + f * 1e9 / rate as f64).round() as u64;
    for k in 0..cycles {
        let c = (k + 4) * cycle;
        heard.publish(Some(HeardNow::of(history, ns(c as f64), c, c + 2 * cycle, rate)));
        if k == 8 {
            recorder.record(&path, true);
        }
        let first = c - latency;
        let x: Vec<f32> = (first..first + cycle).map(|f| match history.at(f) {
            Some((p, 1.0, _)) => p as f32 / 8388608.0,
            _ => 0.0,
        }).collect();
        input.capture(&x, &x, ns(first as f64 + slide(k)));
        if k % 20 == 0 {
            // (the writer keeping up)
            std::thread::sleep(Duration::from_millis(5));
        }
    }
    let take = recorder.stop().unwrap().expect("a take");
    let (_, x) = read(&path);
    let wrong = misplaced(&take, &x);
    (take, wrong)
}

#[test]
fn a_slide_is_followed_at_any_rate_and_cycle() {
    for (rate, cycle) in [(48000, 1024), (48000, 128), (48000, 4096), (96000, 1024),
                          (96000, 2048), (192000, 4096)] {
        let mut h = mixengine::heard::History::new();
        h.push(0, 100_000.0, 1.0);
        // (by the time: up to 33 frames per 1024 at 48 kHz)
        let slide = |k: u64| {
            let t = (k * cycle) as f64 * 48000.0 / rate as f64 / 1024.0;
            -900.0 * (-t / 25.0).exp() * (t / 25.0).cos() * rate as f64 / 48000.0
        };
        let cycles = 240 * 1024 * (rate as u64 / 48000) / cycle;
        let (take, _) = take_of("record-rates", rate, cycle, cycles, cycle, &h, slide);
        assert_eq!(take.pauses, vec![], "{rate} {cycle}");
        assert_eq!(take.frames, (cycles - 8) * cycle, "{rate} {cycle}");
    }
}

#[test]
fn nothing_played_before_a_pause_is_lost_however_late_the_input_comes() {
    for (latency, pause) in [(300, 3000), (1024, 3000), (1200, 3000), (2048, 1024), (1500, 20000),
                             (4000, 500)] {
        let at = 60 * 1024 + 300;
        let mut h = mixengine::heard::History::new();
        h.push(0, 100_000.0, 1.0);
        h.push(at, 100_000.0 + at as f64, 0.0);
        h.push(at + pause, 100_000.0 + at as f64, 1.0);
        let (take, wrong) = take_of("record-pause", 48000, 1024, 140, latency, &h, |_| 0.0);
        assert_eq!(wrong, vec![], "{latency} {pause}");
        assert_eq!(take.pauses, vec![(100_000 + at, pause)], "{latency} {pause}");
    }
}

#[test]
fn a_take_from_the_start_has_its_first_frame() {
    for (start, latency) in [(0.0, 1024), (0.0, 1500), (0.0, 3000), (300.0, 2048)] {
        let mut h = mixengine::heard::History::new();
        h.push(0, start, 0.0);
        h.push(20 * 1024 + 100, start, 1.0);
        let (take, wrong) = take_of("record-zero", 48000, 1024, 100, latency, &h, |_| 0.0);
        assert_eq!((take.start, take.shift, wrong), (start as u64, 0, vec![]), "{latency}");
    }
}
