// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Buses and outputs (docs/technical/ROUTING_DESIGN.md): every path lands on the
//! same frame, played and exported, whatever the buses' latencies

mod common;

use std::sync::atomic::Ordering;
use std::time::Duration;

use common::*;
use mixengine::effects::{EffectSpec, MoveSpec};
use mixengine::engine::{BusSpec, Engine, Output, TrackSpec};
use mixengine::mixer::{BLOCK, LoopKind, MASTER, SOLO_NOTHING};
use proptest::prelude::*;

/// Play `blocks` blocks, leaving out those left silent while chains are
/// primed (as engine.rs's `run`); the positions at the start of each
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

/// Time-coded tracks: a ramp of their own slope, a spike every 1009
/// frames, so that a frame off anywhere shows
fn timecoded(dir: &std::path::Path, channels: &[usize], frames: u64) -> Vec<std::path::PathBuf> {
    channels.iter().enumerate().map(|(t, &c)| {
        let slope = t as u64 + 2;
        let path = dir.join(format!("{t}.wav"));
        write_wav24(&path, c, 48000, frames, move |c, n| {
            let ramp = ((n * slope + c as u64 * 333 + t as u64 * 77) % (1 << 18)) as i32;
            if n % 1009 == 0 { ramp + (1 << 20) } else { ramp }
        });
        path
    }).collect()
}

fn delay(frames: usize) -> EffectSpec {
    EffectSpec::new("delay", &[frames as f32])
}

/// The same chain without its delays
fn plain(chain: &[EffectSpec]) -> Vec<EffectSpec> {
    chain.iter().filter(|e| e.kind != "delay").cloned().collect()
}

/// A graph: each track's chain and output, each bus's chain and output,
/// the mix track's chain
#[derive(Clone, Debug)]
struct Graph {
    tracks: Vec<(Vec<EffectSpec>, Option<usize>)>,
    buses: Vec<(Vec<EffectSpec>, Option<usize>)>,
    master: Vec<EffectSpec>,
}

impl Graph {
    fn without_delays(&self) -> Graph {
        Graph {
            tracks: self.tracks.iter().map(|(c, o)| (plain(c), *o)).collect(),
            buses: self.buses.iter().map(|(c, o)| (plain(c), *o)).collect(),
            // (the mix track's kept: its latency delays the fades)
            master: self.master.clone(),
        }
    }

    fn engine(&self, paths: &[std::path::PathBuf]) -> Engine {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_effects(MASTER, self.master.clone()).unwrap();
        e.set_buses(self.buses.iter()
            .map(|(c, o)| BusSpec { effects: c.clone(), mute: false, output: (*o).into() })
            .collect()).unwrap();
        let specs: Vec<TrackSpec> = self.tracks.iter().zip(paths).map(|((c, o), p)| {
            let mut s = TrackSpec::new(p);
            s.effects = c.clone();
            s.output = (*o).into();
            s
        }).collect();
        e.set_tracks(&specs).unwrap();
        e
    }
}

/// The same frames, block by block, once faded in (the first block fades
/// in, as late as the mix track delays the sound); the positions too
fn same(a: &Engine, b: &Engine, blocks: usize, what: &str) {
    same_from(a, b, FADED, blocks, what)
}

/// The same frames from `from` on
fn same_from(a: &Engine, b: &Engine, from: usize, blocks: usize, what: &str) {
    let ((la, ra, pa), (lb, rb, pb)) = (run(a, blocks), run(b, blocks));
    assert_eq!(pa[1..], pb[1..], "{what}: positions");
    assert!(la.iter().any(|&x| x != 0.0), "{what}: silence");
    for i in from..blocks * BLOCK {
        assert!(la[i] == lb[i] && ra[i] == rb[i],
                "{what}: frame {i}: {} {} vs {} {}", la[i], ra[i], lb[i], rb[i]);
    }
}

/// Frames from the start of playback on which the fade-in is over (the
/// mix track's delays here: at most 3000 frames)
const FADED: usize = 14 * BLOCK;

fn exported(e: &Engine, path: &std::path::Path, range: (u64, u64)) -> Vec<u8> {
    e.export(path, Some(range), &mut |_| true).unwrap();
    std::fs::read(path).unwrap()
}

/// What plays, rendered offline as a loop is (its solo included, unlike
/// an export), written to `path`
fn rendered(e: &Engine, path: &std::path::Path, range: (u64, u64)) -> Vec<u8> {
    e.export_job(Some(range)).unwrap().run(path, &mut |_| true).unwrap();
    std::fs::read(path).unwrap()
}

#[test]
fn buses_delaying_the_sound_change_nothing_else() {
    // Buses nested two deep, with delays on the buses, on the tracks
    // going to them and on the mix track: the mix is the same as with
    // the same graph and no delays, frame for frame (a null test: one
    // frame off on any path leaves a residue), played from the start,
    // after a seek, in a loop shorter than the delays, backward, and
    // exported
    let dir = tmp_dir("routing-delays");
    let paths = timecoded(&dir, &[1, 2, 1, 2, 1, 1], 400_000);
    let g = Graph {
        tracks: vec![
            (vec![EffectSpec::new("gain", &[0.0]), delay(37)], Some(1)),
            (vec![EffectSpec::new("gain", &[-1.0])], Some(0)),
            (vec![delay(1000), EffectSpec::new("pan", &[30.0])], None),
            (vec![EffectSpec::new("gain", &[0.0])], Some(2)),
            (vec![delay(5), EffectSpec::new("gain", &[0.0])], Some(1)),
            (vec![EffectSpec::new("gain", &[-2.0])], Some(2)),
        ],
        buses: vec![
            (vec![EffectSpec::new("gain", &[0.0]), delay(64)], None),
            (vec![delay(300), EffectSpec::new("gain", &[-1.0]), delay(7)], Some(0)),
            (vec![EffectSpec::new("pan", &[-20.0]), delay(20_000)], None),
        ],
        master: vec![delay(100), EffectSpec::new("gain", &[0.0]),
                     EffectSpec::new("limiter", &[0.0, 50.0])],
    };
    let (mut delayed, mut plain) = (g.engine(&paths), g.without_delays().engine(&paths));
    for e in [&mut plain, &mut delayed] {
        e.play().unwrap();
    }
    same(&plain, &delayed, 100, "playing");
    for e in [&mut plain, &mut delayed] {
        e.seek(200_000).unwrap();
    }
    same(&plain, &delayed, 100, "after a seek");
    for e in [&mut plain, &mut delayed] {
        e.set_loop(Some((220_000, 232_000)), LoopKind::Exact).unwrap();
        e.seek(220_000).unwrap();
    }
    // (more than four passes of the loop, shorter than the longest delay)
    same(&plain, &delayed, 200, "looping");
    for e in [&mut plain, &mut delayed] {
        e.set_loop(None, LoopKind::Exact).unwrap();
        e.set_reverse(true).unwrap();
    }
    same(&plain, &delayed, 60, "backward");
    let range = (10_000, 150_000);
    assert!(exported(&plain, &dir.join("plain.flac"), range)
                == exported(&delayed, &dir.join("delayed.flac"), range),
            "exported: not the same");
}

#[test]
fn a_bus_with_one_track_and_nothing_in_it_is_that_track() {
    // The routing itself: a track through a bus that does nothing is the
    // same, to the bit, as the track going to the mix track (the last
    // track: the sum in the same order)
    let dir = tmp_dir("routing-transparent");
    let paths = timecoded(&dir, &[1, 2, 2], 100_000);
    let chain = || vec![EffectSpec::new("gain", &[-3.0]), EffectSpec::new("pan", &[40.0])];
    let direct = Graph { tracks: vec![(chain(), None), (chain(), None), (chain(), None)],
                         buses: Vec::new(), master: Vec::new() };
    let mut through = direct.clone();
    through.tracks[2].1 = Some(0);
    through.buses = vec![(vec![EffectSpec::new("gain", &[0.0])], None)];
    let (mut a, mut b) = (direct.engine(&paths), through.engine(&paths));
    for e in [&mut a, &mut b] {
        e.play().unwrap();
    }
    same(&a, &b, 50, "playing");
    let range = (0, 80_000);
    assert!(exported(&a, &dir.join("a.flac"), range) == exported(&b, &dir.join("b.flac"), range),
            "exported: not the same");
}

#[test]
fn changing_where_a_track_goes_while_playing_lands_on_the_frame() {
    // Playing on across a change of output (the latencies after the
    // track change: it is primed again at once): from the block after the
    // change, the same frames as an engine made with the new routing
    // played from there
    let dir = tmp_dir("routing-live-change");
    let paths = timecoded(&dir, &[1, 2], 300_000);
    let mut g = Graph {
        tracks: vec![(vec![delay(50)], None), (vec![EffectSpec::new("gain", &[0.0])], Some(0))],
        buses: vec![(vec![delay(700), EffectSpec::new("gain", &[-1.0])], None),
                    (vec![delay(90)], Some(0))],
        master: vec![delay(30)],
    };
    let mut live = g.engine(&paths);
    live.play().unwrap();
    run(&live, 40);
    live.set_output(0, Some(1).into()).unwrap();
    // (a bus moved too: under the other one, a deeper lead)
    live.set_output(2 + 1, None.into()).unwrap();
    let (ll, lr, starts) = run(&live, 60);
    g.tracks[0].1 = Some(1);
    g.buses[1].1 = None;
    let mut fresh = g.engine(&paths);
    fresh.seek(starts[0]).unwrap();
    fresh.play().unwrap();
    let (fl, fr, fstarts) = run(&fresh, 60);
    assert_eq!(starts[1..], fstarts[1..]);
    for i in FADED..ll.len() {
        assert!(ll[i] == fl[i] && lr[i] == fr[i], "frame {i}: {} vs {}", ll[i], fl[i]);
    }
}

#[test]
fn a_muted_bus_silences_what_goes_through_it() {
    // A bus muted is as its tracks muted (the mix track adding nothing
    // either way); its level is still measured, as a muted track's
    let dir = tmp_dir("routing-mute");
    let paths = timecoded(&dir, &[1, 2, 1], 100_000);
    let g = Graph {
        tracks: vec![(vec![delay(10)], Some(0)), (Vec::new(), None), (Vec::new(), Some(0))],
        buses: vec![(vec![delay(40)], None)],
        master: Vec::new(),
    };
    let (mut a, mut b) = (g.engine(&paths), g.engine(&paths));
    a.set_mute(3, true).unwrap();
    b.set_mute(0, true).unwrap();
    b.set_mute(2, true).unwrap();
    for e in [&mut a, &mut b] {
        e.play().unwrap();
    }
    same(&a, &b, 40, "playing");
    let peaks = a.status().unwrap();
    assert!(f32::from_bits(peaks.track_peaks[3].load(Ordering::Relaxed)) > 0.0,
            "the muted bus's level");
    let range = (0, 50_000);
    assert!(exported(&a, &dir.join("a.flac"), range) == exported(&b, &dir.join("b.flac"), range),
            "exported: not the same");
}

#[test]
fn a_bus_feeding_itself_is_refused() {
    let dir = tmp_dir("routing-loop");
    let paths = timecoded(&dir, &[1], 10_000);
    let g = Graph { tracks: vec![(Vec::new(), Some(0))],
                    buses: vec![(Vec::new(), Some(1)), (Vec::new(), None)],
                    master: Vec::new() };
    let mut e = g.engine(&paths);
    assert!(e.set_output(1 + 1, Some(0).into()).is_err(), "bus 1 to bus 0, which goes to bus 1");
    assert!(e.set_output(1, Some(0).into()).is_err(), "bus 0 to itself");
    assert!(e.set_output(0, Some(5).into()).is_err(), "no bus 5");
    // (nothing changed: still playing through both)
    assert_eq!(e.buses()[0].spec.output, Output::Bus(1));
    assert!(e.set_buses(vec![BusSpec { output: Output::Bus(0), ..Default::default() }]).is_err());
}

/// A random graph: up to 4 buses, each going to the mix track or to a
/// bus made before it (so no loop), shuffled; 4 tracks going anywhere;
/// delays of random lengths (or none) everywhere
fn graphs() -> impl Strategy<Value = Graph> {
    let chain = || prop::collection::vec(prop_oneof![
        3 => (1usize..3000).prop_map(delay),
        1 => (-6.0f32..0.0).prop_map(|g| EffectSpec::new("gain", &[g])),
    ], 0..3);
    (1usize..=4, prop::collection::vec(chain(), 9), prop::collection::vec(any::<u32>(), 8),
     any::<u64>())
        .prop_map(move |(buses, chains, picks, seed)| {
            // Bus b goes to the mix track or a bus before it; then the
            // indices shuffled
            let mut perm: Vec<usize> = (0..buses).collect();
            let mut s = seed;
            for i in (1..buses).rev() {
                s = s.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
                perm.swap(i, (s >> 33) as usize % (i + 1));
            }
            let mut bus_out = vec![None; buses];
            for b in 1..buses {
                let k = picks[b] as usize % (b + 1);
                bus_out[perm[b]] = if k == b { None } else { Some(perm[k]) };
            }
            let tracks = (0..4).map(|t| {
                let k = picks[4 + t] as usize % (buses + 1);
                (chains[t].clone(), if k == buses { None } else { Some(k) })
            }).collect();
            Graph {
                tracks,
                buses: (0..buses).map(|b| (chains[4 + b].clone(), bus_out[b])).collect(),
                master: chains[8].clone(),
            }
        })
}

proptest! {
    #![proptest_config(ProptestConfig { cases: 24, ..ProptestConfig::default() })]

    #[test]
    fn random_graphs_land_every_path_on_its_frame(g in graphs()) {
        // Each random graph against itself without delays: the same frames
        // played from the start and after a seek, and exported
        let dir = tmp_dir("routing-random");
        let paths = timecoded(&dir, &[1, 2, 1, 2], 120_000);
        let (mut delayed, mut plain) = (g.engine(&paths), g.without_delays().engine(&paths));
        for e in [&mut plain, &mut delayed] {
            e.play().unwrap();
        }
        same(&plain, &delayed, 30, "playing");
        for e in [&mut plain, &mut delayed] {
            e.seek(60_000).unwrap();
        }
        same(&plain, &delayed, 30, "after a seek");
        let range = (5_000, 40_000);
        prop_assert!(exported(&plain, &dir.join("plain.flac"), range)
                         == exported(&delayed, &dir.join("delayed.flac"), range),
                     "exported: not the same");
    }
}

#[test]
fn the_export_through_buses_is_what_plays() {
    // Buses with effects that keep a state (filters, a lookahead
    // limiter), nested, with delays: the file holds what playback gives,
    // frame for frame (quantized to 24 bits), once faded in
    use mixengine::dsp::LIMITER_LATENCY;
    let dir = tmp_dir("routing-export-plays");
    let paths = timecoded(&dir, &[1, 2, 1], 100_000);
    let g = Graph {
        tracks: vec![
            (vec![EffectSpec::new("highpass", &[120.0]), delay(30)], Some(1)),
            (vec![EffectSpec::new("gain", &[-4.0])], Some(0)),
            (vec![EffectSpec::new("lowpass", &[3000.0])], None),
        ],
        buses: vec![
            (vec![EffectSpec::new("highpass", &[60.0]),
                  EffectSpec::new("truepeak-limiter", &[-12.0, 40.0])], None),
            (vec![delay(500), EffectSpec::new("lowpass", &[8000.0])], Some(0)),
        ],
        // (no delay on the mix track: playback feeds it from its latency
        // ahead of the position played, the export from the start, so a
        // filter before a delay there starts from another state)
        master: vec![EffectSpec::new("highpass", &[40.0]),
                     EffectSpec::new("limiter", &[-1.0, 50.0])],
    };
    let mut e = g.engine(&paths);
    e.play().unwrap();
    let (pl, pr, starts) = run(&e, 300);
    assert_eq!(starts[0], 0);
    let file = dir.join("mix.flac");
    let n = 60_000;
    e.export(&file, Some((0, n)), &mut |_| true).unwrap();
    let mut s = mixengine::source::open(&file).unwrap();
    let (mut el, mut er) = (vec![0f32; n as usize], vec![0f32; n as usize]);
    assert_eq!(s.read(&mut [&mut el[..], &mut er[..]]).unwrap(), n as usize);
    let q24 = |v: f32| ((v * 8388608.0).round().clamp(-8388608.0, 8388607.0)) / 8388608.0;
    assert!(el.iter().any(|&x| x != 0.0));
    for i in FADED..n as usize {
        let p = i + LIMITER_LATENCY;
        assert!(el[i] == q24(pl[p]) && er[i] == q24(pr[p]),
                "frame {i}: {} {} vs {} {}", el[i], er[i], q24(pl[p]), q24(pr[p]));
    }
}


#[test]
fn a_bus_rests_while_what_feeds_it_is_silent() {
    // A tone, a long silence, the tone again, through two buses in a row
    // and a send, each bus with a filter whose tail goes on far below what
    // is heard: at rest, exactly nothing comes out.  Playing and exported,
    // the same frames, the second tone whole
    use mixengine::dsp::LIMITER_LATENCY;
    use mixengine::encode::{Encoding, ExportFormat};
    let dir = tmp_dir("routing-bus-rests");
    let path = dir.join("tones.wav");
    write_wav24(&path, 1, 48000, 120_000, |_, n| {
        if n < 5_000 || (90_000..100_000).contains(&n) {
            ((n as f32 * 0.05).sin() * 2e6) as i32
        } else { 0 }
    });
    let filter = || EffectSpec::new("highpass", &[80.0]);
    let g = Graph {
        tracks: vec![(vec![EffectSpec::send(2, -6.0)], Some(1))],
        buses: vec![(vec![filter()], None), (vec![delay(300), filter()], Some(0)),
                    (vec![filter()], None)],
        master: Vec::new(),
    };
    let mut e = g.engine(&[path]);
    e.play().unwrap();
    let (pl, pr, starts) = run(&e, 460);
    assert_eq!(starts[0], 0);
    let file = dir.join("mix.wav");
    let n = 110_000;
    let format = ExportFormat { encoding: Encoding::Wav { bits: 32 }, dither: false };
    e.file_job(Some((0, n))).unwrap().run_as(&file, &format, &mut |_| true).unwrap();
    let mut s = mixengine::source::open(&file).unwrap();
    let mut el = vec![0f32; n as usize];
    assert_eq!(s.read(&mut [&mut el[..]]).unwrap(), n as usize);
    for (i, &x) in el.iter().enumerate().skip(FADED) {
        let p = i + LIMITER_LATENCY;
        assert!(x == pl[p] && x == pr[p], "frame {i}: {x} vs {}", pl[p]);
    }
    assert!(el[10_000..12_000].iter().all(|&x| x != 0.0), "the filters' tails");
    assert!(el[60_000..89_000].iter().all(|&x| x == 0.0), "at rest");
    assert!(el[90_100..99_900].iter().any(|&x| x.abs() > 0.1), "awake again");
}

#[test]
fn buses_mix_the_same_on_one_thread_and_several() {
    // The tracks are processed on several threads, each bus as soon as
    // what feeds it is done (1, 2 and 3 fed by tracks, one of them a
    // send; 0 by 1 and 3): the same mix, to the bit, as on the real-time
    // thread alone, playing and after a seek (the buses made ready first,
    // one by one)
    let dir = tmp_dir("routing-threads");
    let paths = timecoded(&dir, &[1, 2, 1, 2, 1, 2], 200_000);
    let g = Graph {
        tracks: (0..6).map(|t| {
            let mut chain = vec![EffectSpec::new("highpass", &[50.0 + t as f32]), delay(t * 7)];
            if t == 2 {
                chain.push(EffectSpec::send(3, -4.0));
            }
            (chain, [Some(0), Some(1), None, Some(1), Some(2), Some(3)][t])
        }).collect(),
        buses: vec![(vec![EffectSpec::new("lowpass", &[5000.0]), delay(40)], None),
                    (vec![delay(9)], Some(0)), (vec![EffectSpec::new("gain", &[-2.0])], None),
                    (vec![EffectSpec::new("highpass", &[120.0]), delay(25)], Some(0))],
        master: Vec::new(),
    };
    let engine = |helpers| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_mix_threads(Some(helpers));
        e.set_buses(g.buses.iter()
            .map(|(c, o)| BusSpec { effects: c.clone(), mute: false, output: (*o).into() })
            .collect()).unwrap();
        let specs: Vec<TrackSpec> = g.tracks.iter().zip(&paths).map(|((c, o), p)| {
            let mut s = TrackSpec::new(p);
            s.effects = c.clone();
            s.output = (*o).into();
            s
        }).collect();
        e.set_tracks(&specs).unwrap();
        e
    };
    let (mut one, mut several) = (engine(0), engine(3));
    for e in [&mut one, &mut several] {
        e.play().unwrap();
    }
    same(&one, &several, 100, "playing");
    for e in [&mut one, &mut several] {
        e.seek(120_000).unwrap();
    }
    same(&one, &several, 100, "after a seek");
}

#[test]
fn soloing_gives_the_mix_track_that_output_alone_on_its_frame() {
    // A track and a bus soloed, deep under buses delaying the sound:
    // what the mix track gets is that one's output alone, on its frame,
    // the rest processed as usual and gated: the same as that one going
    // to the mix track with everything else muted.  Played from the
    // start, after a seek, and rendered offline as a loop is (an export
    // leaves the solo out).  (No filter: an effect's state
    // goes on across a seek, and the two read ahead differently before
    // it)
    let dir = tmp_dir("routing-solo");
    let paths = timecoded(&dir, &[1, 2, 1, 2], 200_000);
    let g = Graph {
        tracks: vec![
            (vec![delay(13), EffectSpec::new("gain", &[-1.0])], Some(1)),
            (vec![EffectSpec::new("pan", &[20.0])], Some(2)),
            (vec![EffectSpec::new("gain", &[0.0])], None),
            (vec![delay(70)], Some(1)),
        ],
        buses: vec![
            (vec![delay(64), EffectSpec::new("gain", &[0.0])], None),
            (vec![delay(300), EffectSpec::new("gain", &[-2.0])], Some(0)),
            (vec![delay(9)], Some(1)),
        ],
        master: vec![EffectSpec::new("limiter", &[-1.0, 50.0])],
    };
    let tracks = g.tracks.len();
    for solo in [0, tracks + 2, tracks + 1] {
        let what = |s: &str| format!("solo {solo}: {s}");
        let mut soloed = g.engine(&paths);
        soloed.set_solo(Some(solo)).unwrap();
        // The reference: that one to the mix track, every other feed muted
        let mut alone = g.clone();
        match solo.checked_sub(tracks) {
            None => alone.tracks[solo].1 = None,
            Some(b) => alone.buses[b].1 = None,
        }
        let mut reference = alone.engine(&paths);
        let top: Vec<usize> = (0..tracks).filter(|&t| alone.tracks[t].1.is_none())
            .chain((0..alone.buses.len()).filter(|&b| alone.buses[b].1.is_none())
                   .map(|b| tracks + b))
            .filter(|&n| n != solo).collect();
        for n in top {
            reference.set_mute(n, true).unwrap();
        }
        for e in [&mut soloed, &mut reference] {
            e.play().unwrap();
        }
        same(&soloed, &reference, 60, &what("playing"));
        for e in [&mut soloed, &mut reference] {
            e.seek(100_000).unwrap();
        }
        same(&soloed, &reference, 60, &what("after a seek"));
        let range = (3_000, 60_000);
        assert!(rendered(&soloed, &dir.join("solo.flac"), range)
                    == rendered(&reference, &dir.join("reference.flac"), range),
                "{}", what("rendered: not the same"));
    }
}

#[test]
fn a_solo_on_nothing_is_silence() {
    // A solo on a track the engine does not have (MixLab's monitor track
    // that is off): only that one heard, and it gives nothing.  Silence,
    // played, through a rebuild and rendered, until the solo goes.
    let dir = tmp_dir("routing-solo-nothing");
    let paths = timecoded(&dir, &[1, 1], 50_000);
    let g = Graph { tracks: vec![(Vec::new(), None), (Vec::new(), None)],
                    buses: Vec::new(), master: Vec::new() };
    let mut e = g.engine(&paths);
    e.set_solo(Some(SOLO_NOTHING)).unwrap();
    assert_eq!(e.solo(), Some(SOLO_NOTHING));
    e.play().unwrap();
    let (l, r, _) = run(&e, 20);
    assert!(l.iter().chain(&r).all(|&x| x == 0.0), "a solo on nothing let the mix through");
    e.set_buses(vec![BusSpec::default()]).unwrap();
    assert_eq!(e.solo(), Some(SOLO_NOTHING), "lost in the rebuild");
    e.play().unwrap();
    let (l, r, _) = run(&e, 20);
    assert!(l.iter().chain(&r).all(|&x| x == 0.0), "after a rebuild");
    let mut muted = g.engine(&paths);
    muted.set_mute(0, true).unwrap();
    muted.set_mute(1, true).unwrap();
    let range = (3_000, 30_000);
    assert!(rendered(&e, &dir.join("nothing.flac"), range)
                == rendered(&muted, &dir.join("muted.flac"), range),
            "rendered: not silence");
    e.set_solo(None).unwrap();
    e.seek(10_000).unwrap();
    e.play().unwrap();
    let (l, _, _) = run(&e, 20);
    assert!(l[FADED..].iter().any(|&x| x != 0.0), "still silent with the solo gone");
}

#[test]
fn a_solo_stays_through_a_rebuild_and_goes() {
    let dir = tmp_dir("routing-solo-kept");
    let paths = timecoded(&dir, &[1, 1], 50_000);
    let g = Graph { tracks: vec![(Vec::new(), None), (Vec::new(), None)],
                    buses: Vec::new(), master: Vec::new() };
    let mut e = g.engine(&paths);
    e.set_solo(Some(1)).unwrap();
    e.set_buses(vec![BusSpec::default()]).unwrap();
    let mut alone = g.engine(&paths);
    alone.set_mute(0, true).unwrap();
    for x in [&mut e, &mut alone] {
        x.play().unwrap();
    }
    same(&e, &alone, 20, "soloed after a rebuild");
    assert!(e.set_solo(Some(3)).is_err(), "no node 3");
    e.set_solo(None).unwrap();
    let mut both = g.engine(&paths);
    both.play().unwrap();
    run(&both, 20);
    for x in [&mut e, &mut both] {
        x.seek(10_000).unwrap();
        x.play().unwrap();
    }
    same(&e, &both, 20, "no solo");
}

// ----------------------------------------------------------------------
// Sends: a copy of what a chain has at a point, to a bus
// ----------------------------------------------------------------------

fn send(bus: usize, db: f32) -> EffectSpec {
    EffectSpec::send(bus, db)
}

#[test]
fn a_send_is_what_its_chain_has_where_it_is() {
    // The track's own output to a muted bus, a send at 0 dB to a bus
    // going to the mix track: the mix is exactly what the chain has at
    // the send.  After every effect: the track itself; before a delay (and
    // a gain): the track undelayed, on its frame.  Played, after a seek,
    // looping, exported.
    let dir = tmp_dir("routing-send-null");
    let paths = timecoded(&dir, &[1, 2], 200_000);
    let reference = Graph { tracks: vec![(vec![EffectSpec::new("pan", &[30.0])], None),
                                         (vec![EffectSpec::new("gain", &[-3.0])], None)],
                            buses: Vec::new(), master: Vec::new() };
    // (bus 0 muted: where the outputs go; bus 1: the sends')
    for (what, chains) in [
        ("after the chain", [vec![EffectSpec::new("pan", &[30.0]), send(1, 0.0)],
                             vec![EffectSpec::new("gain", &[-3.0]), send(1, 0.0)]]),
        ("before delays", [vec![EffectSpec::new("pan", &[30.0]), send(1, 0.0), delay(700)],
                           vec![EffectSpec::new("gain", &[-3.0]), send(1, 0.0), delay(50),
                                EffectSpec::new("gain", &[-20.0])]]),
    ] {
        let mut sending = Graph {
            tracks: chains.iter().map(|c| (c.clone(), Some(0))).collect(),
            buses: vec![(Vec::new(), None), (Vec::new(), None)],
            master: Vec::new(),
        };
        sending.buses[1].0 = vec![delay(0)];
        let (mut a, mut b) = (sending.engine(&paths), reference.engine(&paths));
        a.set_mute(2, true).unwrap();
        for e in [&mut a, &mut b] {
            e.play().unwrap();
        }
        same(&a, &b, 60, &format!("{what}: playing"));
        for e in [&mut a, &mut b] {
            e.seek(100_000).unwrap();
        }
        same(&a, &b, 60, &format!("{what}: after a seek"));
        for e in [&mut a, &mut b] {
            e.set_loop(Some((120_000, 125_000)), LoopKind::Exact).unwrap();
            e.seek(120_000).unwrap();
        }
        same(&a, &b, 80, &format!("{what}: looping"));
        let range = (2_000, 60_000);
        assert!(exported(&a, &dir.join("a.flac"), range)
                    == exported(&b, &dir.join("b.flac"), range),
                "{what}: exported: not the same");
    }
}

#[test]
fn a_track_with_a_send_is_measured_alone() {
    // The level-matched raw solo's measure: a send in the chain changes
    // nothing (the bus is not in the job)
    let dir = tmp_dir("routing-send-measured");
    let paths = timecoded(&dir, &[1], 100_000);
    let g = Graph { tracks: vec![(vec![EffectSpec::new("gain", &[-3.0]), send(0, 0.0)], None)],
                    buses: vec![(Vec::new(), None)], master: Vec::new() };
    let e = g.engine(&paths);
    let measure = |chain: Vec<EffectSpec>| e.track_job(0, chain, (0, 100_000)).unwrap()
        .loudness().unwrap();
    let sent = measure(vec![EffectSpec::new("gain", &[-3.0]), send(0, 0.0)]);
    assert_eq!(sent, measure(vec![EffectSpec::new("gain", &[-3.0])]));
    assert!(sent.is_some());
}

#[test]
fn a_sends_level_is_automated_as_a_gain_is() {
    // A send whose level follows an envelope sends what a gain following
    // it gives, frame for frame
    use mixengine::envelope::Envelope;
    let dir = tmp_dir("routing-send-automation");
    let paths = timecoded(&dir, &[2], 150_000);
    let env = || Envelope::new(vec![(20_000, 0.0), (20_000, -6.0), (30_000, -6.0),
                                    (40_000, 3.0)]);
    let mut t = send(1, 0.0);
    t.envelopes = vec![env()];
    let mut g = EffectSpec::new("gain", &[0.0]);
    g.envelopes = vec![env()];
    let sending = Graph { tracks: vec![(vec![delay(33), t], Some(0))],
                         buses: vec![(Vec::new(), None), (Vec::new(), None)],
                         master: Vec::new() };
    let gained = Graph { tracks: vec![(vec![delay(33), g], None)], buses: Vec::new(),
                         master: Vec::new() };
    let (mut a, mut b) = (sending.engine(&paths), gained.engine(&paths));
    a.set_mute(1, true).unwrap();
    for e in [&mut a, &mut b] {
        e.seek(15_000).unwrap();
        e.play().unwrap();
    }
    same(&a, &b, 120, "playing");
    let range = (10_000, 50_000);
    assert!(exported(&a, &dir.join("a.flac"), range) == exported(&b, &dir.join("b.flac"), range),
            "exported: not the same");
}

/// A graph with sends everywhere: tracks sending before, between and after
/// delays, a bus sending to another, buses delaying the sound
fn sending_graph() -> Graph {
    Graph {
        tracks: vec![
            (vec![EffectSpec::new("gain", &[-1.0]), send(1, -6.0), delay(40), send(2, -3.0)], Some(0)),
            (vec![send(1, 0.0), EffectSpec::new("pan", &[70.0]), delay(300)], None),
            (vec![delay(5), EffectSpec::new("gain", &[0.0]), send(2, -10.0)], Some(2)),
            (vec![EffectSpec::new("gain", &[-2.0])], Some(1)),
        ],
        buses: vec![
            (vec![delay(64), send(1, -12.0), EffectSpec::new("gain", &[0.0])], None),
            (vec![delay(500), EffectSpec::new("gain", &[-1.0])], None),
            (vec![EffectSpec::new("pan", &[40.0]), delay(9)], Some(1)),
        ],
        master: vec![delay(20)],
    }
}

#[test]
fn sends_with_delays_everywhere_change_nothing_else() {
    // The null test with sends: the same frames as without the delays,
    // played from the start, after a seek, looping, backward, exported
    let dir = tmp_dir("routing-send-delays");
    let paths = timecoded(&dir, &[1, 2, 1, 2], 300_000);
    let g = sending_graph();
    let (mut delayed, mut plain) = (g.engine(&paths), g.without_delays().engine(&paths));
    for e in [&mut plain, &mut delayed] {
        e.play().unwrap();
    }
    same(&plain, &delayed, 100, "playing");
    for e in [&mut plain, &mut delayed] {
        e.seek(150_000).unwrap();
    }
    same(&plain, &delayed, 100, "after a seek");
    for e in [&mut plain, &mut delayed] {
        e.set_loop(Some((160_000, 166_000)), LoopKind::Exact).unwrap();
        e.seek(160_000).unwrap();
    }
    same(&plain, &delayed, 150, "looping");
    for e in [&mut plain, &mut delayed] {
        e.set_loop(None, LoopKind::Exact).unwrap();
        e.set_reverse(true).unwrap();
    }
    same(&plain, &delayed, 40, "backward");
    let range = (5_000, 120_000);
    assert!(exported(&plain, &dir.join("plain.flac"), range)
                == exported(&delayed, &dir.join("delayed.flac"), range),
            "exported: not the same");
}

#[test]
fn the_export_through_sends_is_what_plays() {
    // Sends feeding buses with effects keeping a state, nested: the file
    // holds what playback gives, frame for frame (24 bits)
    use mixengine::dsp::LIMITER_LATENCY;
    let dir = tmp_dir("routing-send-export");
    let paths = timecoded(&dir, &[1, 2, 1, 2], 100_000);
    let mut g = sending_graph();
    g.buses[1].0.push(EffectSpec::new("lowpass", &[5000.0]));
    g.buses[0].0.insert(0, EffectSpec::new("truepeak-limiter", &[-20.0, 30.0]));
    g.tracks[1].0.insert(0, EffectSpec::new("highpass", &[150.0]));
    g.master = vec![EffectSpec::new("limiter", &[-1.0, 50.0])];
    let mut e = g.engine(&paths);
    e.play().unwrap();
    let (pl, pr, starts) = run(&e, 300);
    assert_eq!(starts[0], 0);
    let file = dir.join("mix.flac");
    let n = 60_000;
    e.export(&file, Some((0, n)), &mut |_| true).unwrap();
    let mut s = mixengine::source::open(&file).unwrap();
    let (mut el, mut er) = (vec![0f32; n as usize], vec![0f32; n as usize]);
    assert_eq!(s.read(&mut [&mut el[..], &mut er[..]]).unwrap(), n as usize);
    let q24 = |v: f32| ((v * 8388608.0).round().clamp(-8388608.0, 8388607.0)) / 8388608.0;
    assert!(el.iter().any(|&x| x != 0.0));
    for i in FADED..n as usize {
        let p = i + LIMITER_LATENCY;
        assert!(el[i] == q24(pl[p]) && er[i] == q24(pr[p]),
                "frame {i}: {} {} vs {} {}", el[i], er[i], q24(pl[p]), q24(pr[p]));
    }
}

#[test]
fn a_send_to_a_bus_feeding_its_own_node_is_refused() {
    let dir = tmp_dir("routing-send-loop");
    let paths = timecoded(&dir, &[1], 10_000);
    let g = Graph { tracks: vec![(vec![send(1, 0.0)], Some(0))],
                    buses: vec![(Vec::new(), Some(1)), (Vec::new(), None)],
                    master: Vec::new() };
    let mut e = g.engine(&paths);
    // Bus 1 sending to bus 0, which goes to bus 1
    assert!(e.set_effects(1 + 1, vec![send(0, 0.0)]).is_err());
    assert!(e.buses()[1].spec.effects.is_empty(), "left as it was");
    // A bus sending to itself
    assert!(e.set_effects(1, vec![send(0, 0.0)]).is_err());
}

/// A random graph with sends: as `graphs`, and each chain may send to
/// buses (a bus only to one made before it: no loop)
fn sending_graphs() -> impl Strategy<Value = Graph> {
    (graphs(), prop::collection::vec((any::<u8>(), any::<u8>(), any::<u8>()), 0..6))
        .prop_map(|(mut g, sends)| {
            let buses = g.buses.len();
            // (a send making a loop is refused: such graphs are skipped)
            for (node, at, to) in sends {
                let nodes = g.tracks.len() + buses;
                let node = node as usize % nodes;
                let bus = to as usize % buses;
                let chain = if node < g.tracks.len() { &mut g.tracks[node].0 }
                            else { &mut g.buses[node - g.tracks.len()].0 };
                let at = at as usize % (chain.len() + 1);
                chain.insert(at, send(bus, -6.0));
            }
            g
        })
}

proptest! {
    #![proptest_config(ProptestConfig { cases: 32, ..ProptestConfig::default() })]

    #[test]
    fn random_graphs_with_sends_land_every_path_on_its_frame(g in sending_graphs()) {
        // Graphs where a send would make a loop are refused: skipped
        let dir = tmp_dir("routing-random-sends");
        let paths = timecoded(&dir, &[1, 2, 1, 2], 120_000);
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let specs: Vec<TrackSpec> = g.tracks.iter().zip(&paths).map(|((c, o), p)| {
            let mut s = TrackSpec::new(p);
            s.effects = c.clone();
            s.output = (*o).into();
            s
        }).collect();
        prop_assume!(e.set_tracks_and_buses(&specs, g.buses.iter()
            .map(|(c, o)| BusSpec { effects: c.clone(), mute: false, output: (*o).into() })
            .collect()).is_ok());
        let (mut delayed, mut plain) = (g.engine(&paths), g.without_delays().engine(&paths));
        for x in [&mut plain, &mut delayed] {
            x.play().unwrap();
        }
        same(&plain, &delayed, 30, "playing");
        for x in [&mut plain, &mut delayed] {
            x.seek(60_000).unwrap();
        }
        same(&plain, &delayed, 30, "after a seek");
        let range = (5_000, 40_000);
        prop_assert!(exported(&plain, &dir.join("plain.flac"), range)
                         == exported(&delayed, &dir.join("delayed.flac"), range),
                     "exported: not the same");
    }
}

// ----------------------------------------------------------------------
// A bus to an output of its own (a headphone mix)
// ----------------------------------------------------------------------

#[test]
fn a_bus_to_an_output_of_its_own_gets_it_alone_on_its_frame() {
    // A cue bus: one track going to it, another sending to it; the bus
    // to an output of its own.  What that output is given is the bus's
    // output, on the frames the mix plays when the mix plays them: the
    // same as that bus going to the mix track with everything else muted
    // (the bus below the limiter's ceiling), with or without latency on
    // the mix track.  Its feed is given silence for the blocks left
    // silent while priming, as the mix.
    let dir = tmp_dir("routing-outside");
    let paths = timecoded(&dir, &[1, 2], 100_000);
    for master in [Vec::new(), vec![delay(500)]] {
        let g = |outside: bool| {
            let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
            e.set_effects(MASTER, master.clone()).unwrap();
            e.set_buses(vec![
                BusSpec { effects: vec![delay(90), EffectSpec::new("gain", &[-6.0])],
                          output: if outside { Output::Device("cue".into()) } else { Output::Master },
                          ..Default::default() },
                BusSpec { mute: !outside, ..Default::default() },
            ]).unwrap();
            let mut a = TrackSpec::new(&paths[0]);
            a.effects = vec![delay(20)];
            a.output = Some(0).into();
            let mut b = TrackSpec::new(&paths[1]);
            b.effects = vec![send(0, -3.0), EffectSpec::new("gain", &[-1.0])];
            b.output = if outside { Output::Master } else { Output::Bus(1) };
            e.set_tracks(&[a, b]).unwrap();
            e
        };
        let (mut cue, mut reference) = (g(true), g(false));
        assert_eq!(cue.outsides().len(), 1);
        let blocks = 60;
        for e in [&mut cue, &mut reference] {
            e.play().unwrap();
        }
        // The cue engine block by block, its feed read at the end (the blocks
        // left silent while priming left out, as run() leaves them out)
        let status = cue.status().unwrap();
        let mut primed_blocks = Vec::new();
        for k in 0..blocks {
            assert!(cue.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
            let primings = status.primings.load(Ordering::Relaxed);
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            cue.process(&mut l, &mut r).unwrap();
            if status.primings.load(Ordering::Relaxed) != primings {
                primed_blocks.push(k);
            }
        }
        let feed = cue.outsides()[0].1.clone();
        let (mut fl, mut fr) = (vec![0f32; blocks * BLOCK], vec![0f32; blocks * BLOCK]);
        feed.read_into(&mut fl, &mut fr);
        let keep = |v: &[f32]| -> Vec<f32> {
            v.chunks(BLOCK).enumerate().filter(|(k, _)| !primed_blocks.contains(k))
                .flat_map(|(_, c)| c.to_vec()).collect()
        };
        let (fl, fr) = (keep(&fl), keep(&fr));
        let (rl, rr, _) = run(&reference, blocks - primed_blocks.len());
        assert!(fl.iter().any(|&x| x != 0.0), "the output got nothing");
        for i in FADED..fl.len() {
            assert!(fl[i] == rl[i] && fr[i] == rr[i], "{} on the mix track: frame {i}: {} {} vs {} {}",
                    master.len(), fl[i], fr[i], rl[i], rr[i]);
        }
        // The mix track does not get it
        let mut other = g(true);
        other.set_mute(1, true).unwrap();
        other.play().unwrap();
        let (ml, _, _) = run(&other, 20);
        assert!(ml.iter().all(|&x| x == 0.0), "the cue bus reached the mix");
    }
}

#[test]
fn a_track_to_an_output_of_its_own_gets_it_alone_on_its_frame() {
    // As a bus: a track (with latency) straight to an output of its own
    // gives it what it gives the mix track when it goes there alone
    let dir = tmp_dir("routing-track-outside");
    let paths = timecoded(&dir, &[2, 1], 100_000);
    for master in [Vec::new(), vec![delay(500)]] {
        let g = |outside: bool| {
            let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
            e.set_effects(MASTER, master.clone()).unwrap();
            let mut a = TrackSpec::new(&paths[0]);
            a.effects = vec![delay(70), EffectSpec::new("gain", &[-6.0])];
            a.output = if outside { Output::Device("cue".into()) } else { Output::Master };
            let mut b = TrackSpec::new(&paths[1]);
            b.mute = !outside;
            e.set_tracks(&[a, b]).unwrap();
            e
        };
        let (mut cue, mut reference) = (g(true), g(false));
        assert_eq!(cue.outsides().len(), 1);
        assert!(reference.outsides().is_empty());
        let blocks = 60;
        for e in [&mut cue, &mut reference] {
            e.play().unwrap();
        }
        let status = cue.status().unwrap();
        let mut primed_blocks = Vec::new();
        for k in 0..blocks {
            assert!(cue.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
            let primings = status.primings.load(Ordering::Relaxed);
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            cue.process(&mut l, &mut r).unwrap();
            if status.primings.load(Ordering::Relaxed) != primings {
                primed_blocks.push(k);
            }
        }
        let feed = cue.outsides()[0].1.clone();
        let (mut fl, mut fr) = (vec![0f32; blocks * BLOCK], vec![0f32; blocks * BLOCK]);
        feed.read_into(&mut fl, &mut fr);
        let keep = |v: &[f32]| -> Vec<f32> {
            v.chunks(BLOCK).enumerate().filter(|(k, _)| !primed_blocks.contains(k))
                .flat_map(|(_, c)| c.to_vec()).collect()
        };
        let (fl, fr) = (keep(&fl), keep(&fr));
        let (rl, rr, _) = run(&reference, blocks - primed_blocks.len());
        assert!(fl.iter().any(|&x| x != 0.0), "the output got nothing");
        for i in FADED..fl.len() {
            assert!(fl[i] == rl[i] && fr[i] == rr[i], "{} on the mix track: frame {i}: {} {} vs {} {}",
                    master.len(), fl[i], fr[i], rl[i], rr[i]);
        }
    }
}

#[test]
fn a_device_or_a_stem_has_one_source() {
    // Two tracks, or a track and a bus, to one device or one stem are
    // refused (a bus gathers them); to two devices, or a device and the
    // system default, they are not
    let dir = tmp_dir("routing-one-source");
    let paths = timecoded(&dir, &[1, 1], 20_000);
    let device = |name: &str| Output::Device(name.into());
    let stem = |name: &str| Output::Stem(name.into());
    let tracks = |a: Output, b: Output| {
        let mut x = TrackSpec::new(&paths[0]);
        x.output = a;
        let mut y = TrackSpec::new(&paths[1]);
        y.output = b;
        vec![x, y]
    };
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    for (a, b) in [(device("cue"), device("cue")), (device(""), device("")),
                   (stem("x"), stem("x"))] {
        let err = e.set_tracks(&tracks(a, b)).unwrap_err().to_string();
        assert!(err.contains("two sources") && err.contains("bus"), "{err}");
    }
    let err = e.set_tracks_and_buses(&tracks(device("cue"), Output::Bus(0)),
                                     vec![BusSpec { output: device("cue"), ..Default::default() }])
        .unwrap_err().to_string();
    assert!(err.contains("the device cue has two sources"), "{err}");
    e.set_tracks(&tracks(device("cue"), device(""))).unwrap();
    assert_eq!(e.outsides().iter().map(|o| o.0.as_str()).collect::<Vec<_>>(), ["cue", ""]);
    // (set_output alike, the routing left as it was)
    assert!(e.set_output(1, device("cue")).is_err());
    e.set_output(1, stem("x")).unwrap();
    assert!(e.set_output(0, stem("x")).is_err());
    assert_eq!(e.outsides().len(), 1, "the system default's stream stopped");
    e.set_output(0, Output::Master).unwrap();
    assert!(e.outsides().is_empty());
}

#[test]
fn a_track_can_be_a_stem() {
    // A track straight to a stem: its file is what that track alone gives
    // the mix (float WAV, the limiter below its ceiling), the mix the
    // other track alone
    let dir = tmp_dir("routing-track-stem");
    let paths = timecoded(&dir, &[2, 1], 60_000);
    let engine = |stem: bool, mute: (bool, bool)| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let mut a = TrackSpec::new(&paths[0]);
        a.effects = vec![delay(90), EffectSpec::new("gain", &[-3.0])];
        a.output = if stem { Output::Stem("lead".into()) } else { Output::Master };
        a.mute = mute.0;
        let mut b = TrackSpec::new(&paths[1]);
        b.mute = mute.1;
        e.set_tracks(&[a, b]).unwrap();
        e
    };
    let range = (500, 40_000);
    let export = |e: &Engine, name: &str| {
        let out = dir.join(format!("{name}.wav"));
        let report = e.export_job(Some(range)).unwrap()
            .run_as(&out, &float_wav(), &mut |_| true).unwrap().unwrap();
        (read_wav(&out), report)
    };
    let (mix, report) = export(&engine(true, (false, false)), "with-stem");
    assert_eq!(report.stems.len(), 1);
    let lead = read_wav(&dir.join("lead.wav"));
    assert!(lead.0.iter().any(|&x| x != 0.0));
    assert!(lead == export(&engine(false, (false, true)), "lead-alone").0, "the stem");
    assert!(mix == export(&engine(false, (true, false)), "other-alone").0, "the mix");
}

#[test]
fn a_send_before_a_long_latency_is_heard_from_the_projects_start() {
    // A track whose send comes before 3514 frames of delays: to send its
    // first frames on time, it is processed from before the project's
    // start (its input from the start: priming before it gets silence).
    // Found by the random graphs: the first 3514 frames were silent.
    let dir = tmp_dir("routing-send-at-start");
    let paths = timecoded(&dir, &[1, 2, 1, 2], 120_000);
    let g = Graph {
        tracks: vec![(vec![], None),
                     (vec![send(2, -6.0), delay(1249), delay(2265)], Some(2)),
                     (vec![], Some(1)), (vec![], Some(2))],
        buses: vec![(vec![], Some(2)), (vec![], Some(2)), (vec![], None)],
        master: vec![],
    };
    let (mut delayed, mut plain) = (g.engine(&paths), g.without_delays().engine(&paths));
    for x in [&mut plain, &mut delayed] {
        x.play().unwrap();
    }
    let ((la, ra, _), (lb, rb, _)) = (run(&plain, 60), run(&delayed, 60));
    // (from the first frame after the fade-in: no mix track delay here)
    for i in BLOCK..la.len() {
        assert!(la[i] == lb[i] && ra[i] == rb[i], "frame {i}: {} vs {}", la[i], lb[i]);
    }
    let range = (0, 20_000);
    assert!(exported(&plain, &dir.join("plain.flac"), range)
                == exported(&delayed, &dir.join("delayed.flac"), range),
            "exported: not the same");
}

// ----------------------------------------------------------------------
// Stems: buses written to files of their own by the export
// ----------------------------------------------------------------------

fn float_wav() -> mixengine::encode::ExportFormat {
    use mixengine::encode::{Encoding, ExportFormat};
    ExportFormat { encoding: Encoding::Wav { bits: 32 }, dither: false }
}

fn read_wav(path: &std::path::Path) -> (Vec<f32>, Vec<f32>) {
    let mut s = mixengine::source::open(path).unwrap();
    let n = s.frames() as usize;
    let (mut l, mut r) = (vec![0f32; n], vec![0f32; n]);
    if s.channels() == 1 {
        assert_eq!(s.read(&mut [&mut l[..]]).unwrap(), n);
        return (l.clone(), l);      // (mono: both sides)
    }
    assert_eq!(s.read(&mut [&mut l[..], &mut r[..]]).unwrap(), n);
    (l, r)
}

/// Drums and voice buses (with delays and a send between them), as
/// stems or going to the mix track
fn stems_engine(paths: &[std::path::PathBuf], stems: bool, delays: bool) -> Engine {
    let d = |f: usize| if delays { vec![delay(f)] } else { Vec::new() };
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    let stem = |name: &str| if stems { Output::Stem(name.into()) } else { Output::Master };
    e.set_buses(vec![
        BusSpec { effects: [d(300), vec![EffectSpec::new("gain", &[-2.0])]].concat(),
                  output: stem("drums"), ..Default::default() },
        BusSpec { effects: [vec![EffectSpec::new("pan", &[60.0])], d(45)].concat(),
                  output: stem("voice"), ..Default::default() },
    ]).unwrap();
    let specs: Vec<TrackSpec> = paths.iter().enumerate().map(|(t, p)| {
        let mut s = TrackSpec::new(p);
        s.effects = match t {
            0 => [d(70), vec![send(1, -12.0)]].concat(),
            1 => vec![EffectSpec::new("gain", &[-1.0])],
            _ => [vec![EffectSpec::new("gain", &[-3.0])], d(5)].concat(),
        };
        s.output = Some(if t == 1 { 1 } else { 0 }).into();
        s
    }).collect();
    e.set_tracks(&specs).unwrap();
    e
}

#[test]
fn stems_are_their_buses_on_the_mixs_frames_and_add_up_to_it() {
    // Exported to 32-bit float WAV: the stems, added, are exactly the mix
    // of the same buses going to the mix track (no mix track effect, the
    // limiter below its ceiling); with delays everywhere, the same stems
    // as without; the mix file itself silent (nothing goes to it)
    let dir = tmp_dir("routing-stems");
    let paths = timecoded(&dir, &[1, 2, 1], 100_000);
    let range = (1_000, 60_000);
    let export = |e: &Engine, name: &str| {
        let out = dir.join(format!("{name}.wav"));
        let report = e.export_job(Some(range)).unwrap()
            .run_as(&out, &float_wav(), &mut |_| true).unwrap().unwrap();
        (out, report)
    };
    let (mix_file, report) = export(&stems_engine(&paths, true, true), "with-stems");
    assert_eq!(report.stems.len(), 2);
    assert_eq!(report.stems[0].0, dir.join("drums.wav"));
    let (drums, voice) = (read_wav(&dir.join("drums.wav")), read_wav(&dir.join("voice.wav")));
    let (silent, _) = read_wav(&mix_file);
    assert!(silent.iter().all(|&x| x == 0.0), "the mix got a stem");
    assert_eq!(drums.0.len() as u64, range.1 - range.0);
    let (reference, _) = export(&stems_engine(&paths, false, true), "reference");
    let (ml, mr) = read_wav(&reference);
    assert!(drums.0.iter().any(|&x| x != 0.0) && voice.0.iter().any(|&x| x != 0.0));
    for i in 0..ml.len() {
        assert!(drums.0[i] + voice.0[i] == ml[i] && drums.1[i] + voice.1[i] == mr[i],
                "frame {i}: {} + {} vs {}", drums.0[i], voice.0[i], ml[i]);
    }
    // Without the delays: the same stems
    let renamed = |from: &str, to: &str| std::fs::rename(dir.join(from), dir.join(to)).unwrap();
    renamed("drums.wav", "drums-delayed.wav");
    renamed("voice.wav", "voice-delayed.wav");
    export(&stems_engine(&paths, true, false), "plain");
    for name in ["drums", "voice"] {
        assert!(read_wav(&dir.join(format!("{name}.wav")))
                    == read_wav(&dir.join(format!("{name}-delayed.wav"))),
                "{name}: not the same with the delays");
    }
}

#[test]
fn a_solo_changes_no_export_and_a_cancel_leaves_no_stem() {
    // Soloing is for listening: the mix and the stems exported are the
    // same with a track soloed
    let dir = tmp_dir("routing-stems-solo");
    let paths = timecoded(&dir, &[1, 2, 1], 60_000);
    let mut e = stems_engine(&paths, true, true);
    let range = (0, 30_000);
    let out = dir.join("mix.wav");
    e.file_job(Some(range)).unwrap().run_as(&out, &float_wav(), &mut |_| true).unwrap();
    // (every track to a stem: the mix silent, unless a solo got in)
    let (mix, drums) = (read_wav(&out), read_wav(&dir.join("drums.wav")));
    e.set_solo(Some(1)).unwrap();
    e.file_job(Some(range)).unwrap().run_as(&out, &float_wav(), &mut |_| true).unwrap();
    assert!(read_wav(&dir.join("drums.wav")) == drums, "the solo changed a stem");
    assert!(read_wav(&out) == mix, "the solo changed the mix exported");
    // Cancelled: neither the mix nor the stems written, no part left
    let other = dir.join("other.wav");
    std::fs::remove_file(dir.join("voice.wav")).unwrap();
    let done = e.file_job(Some(range)).unwrap().run_as(&other, &float_wav(), &mut |_| false)
        .unwrap();
    assert!(done.is_none() && !other.exists() && !dir.join("voice.wav").exists());
    assert!(!std::fs::read_dir(&dir).unwrap()
                .any(|f| f.unwrap().file_name().to_string_lossy().contains(".part")));
}

#[test]
fn a_reverb_bus_set_up_while_playing_is_heard() {
    // As MixLab does it live: tracks playing; a bus and sends at the end
    // of their chains added (all reloaded); the bus's chain changed; one
    // track's send removed.  Each time, what plays is what an engine made
    // with that setup plays.
    let dir = tmp_dir("routing-live-reverb-bus");
    let paths = timecoded(&dir, &[1, 2, 1], 400_000);
    let fx = |send: bool| {
        // (a delay after the send: the bus reads it that much later, from
        // what its delay line holds)
        let mut c = vec![EffectSpec::new("gain", &[-1.0])];
        if send { c.push(self::send(0, -5.85)); c.push(EffectSpec::new("amplitude", &[0.91])); }
        c.push(delay(150));
        c
    };
    let specs = |sends: [bool; 3]| -> Vec<TrackSpec> {
        paths.iter().zip(sends).map(|(p, s)| { let mut t = TrackSpec::new(p); t.effects = fx(s); t }).collect()
    };
    let bus = |amp: bool| {
        let mut c = vec![delay(300), EffectSpec::new("gain", &[-3.0])];
        if amp { c.push(EffectSpec::new("amplitude", &[1.0])); }
        BusSpec { effects: c, ..Default::default() }
    };
    let fresh = |sends: [bool; 3], amp: bool, at: u64| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_tracks_and_buses(&specs(sends), vec![bus(amp)]).unwrap();
        e.seek(at).unwrap();
        e.play().unwrap();
        e
    };
    let check = |live: &Engine, sends: [bool; 3], amp: bool, what: &str| {
        let (ll, lr, starts) = run(live, 60);
        let f = fresh(sends, amp, starts[0]);
        let (fl, fr, fstarts) = run(&f, 60);
        assert_eq!(starts[1..], fstarts[1..], "{what}: positions");
        let differ = (FADED..ll.len()).filter(|&i| ll[i] != fl[i] || lr[i] != fr[i]).count();
        let energy = |x: &[f32]| x[FADED..].iter().map(|v| (*v as f64).powi(2)).sum::<f64>();
        assert!(differ == 0, "{what}: {differ} frames differ; energy live {:.3} vs fresh {:.3}",
                energy(&ll), energy(&fl));
    };
    let mut live = Engine::new(48000, 64 << 20, 1.0, 2);
    live.set_tracks(&specs([false; 3])).unwrap();
    live.play().unwrap();
    run(&live, 40);
    live.set_tracks_and_buses(&specs([true; 3]), vec![bus(true)]).unwrap();
    check(&live, [true; 3], true, "bus added");
    live.set_effects(3, bus(false).effects).unwrap();
    check(&live, [true; 3], false, "bus chain changed");
    live.set_effects(0, fx(false)).unwrap();
    check(&live, [false, true, true], false, "a send removed");
}

#[test]
fn a_routing_change_while_playing_drops_nothing() {
    // Two engines playing the same: one gets its sending track's chain
    // again (the same chain: a new routing, the same sound).  From the
    // change on, every frame the same, none skipped.
    let dir = tmp_dir("routing-live-no-dropout");
    let paths = timecoded(&dir, &[1, 2], 300_000);
    let g = Graph {
        tracks: vec![(vec![self::send(0, -3.0), delay(500)], None),
                     (vec![EffectSpec::new("gain", &[-1.0])], Some(0))],
        buses: vec![(vec![delay(200)], None)],
        master: Vec::new(),
    };
    let (mut a, mut b) = (g.engine(&paths), g.engine(&paths));
    a.play().unwrap();
    b.play().unwrap();
    run(&a, 40);
    run(&b, 40);
    a.set_effects(1, g.tracks[1].0.clone()).unwrap();
    a.set_effects(0, g.tracks[0].0.clone()).unwrap();
    let ((la, ra, _), (lb, rb, _)) = (run(&a, 30), run(&b, 30));
    let differ: Vec<usize> = (0..la.len()).filter(|&i| la[i] != lb[i] || ra[i] != rb[i]).collect();
    assert!(differ.is_empty(), "{} frames differ, from {} to {}", differ.len(),
            differ.first().unwrap(), differ.last().unwrap());
}

#[test]
fn a_long_export_with_a_send_before_a_latency_is_what_plays() {
    // Longer than an export chunk (65536 frames), a send ahead of a
    // 1000-frame delay: its copy is read 1000 frames late, from a delay
    // line that must hold that much beyond a chunk
    use mixengine::dsp::LIMITER_LATENCY;
    let dir = tmp_dir("routing-long-send-export");
    let paths = timecoded(&dir, &[1, 2], 200_000);
    let g = Graph {
        tracks: vec![(vec![send(0, -3.0), delay(1000)], None),
                     (vec![EffectSpec::new("gain", &[-1.0])], None)],
        buses: vec![(vec![EffectSpec::new("gain", &[-2.0])], None)],
        master: vec![EffectSpec::new("limiter", &[-1.0, 50.0])],
    };
    let mut e = g.engine(&paths);
    e.play().unwrap();
    let n = 150_000u64;
    let blocks = (n as usize + LIMITER_LATENCY) / BLOCK + 2;
    let (pl, pr, starts) = run(&e, blocks);
    assert_eq!(starts[0], 0);
    let file = dir.join("mix.wav");
    e.export_job(Some((0, n))).unwrap().run_as(&file, &float_wav(), &mut |_| true).unwrap();
    let (el, er) = read_wav(&file);
    let bad: Vec<usize> = (FADED..n as usize)
        .filter(|&i| el[i] != pl[i + LIMITER_LATENCY] || er[i] != pr[i + LIMITER_LATENCY]).collect();
    assert!(bad.is_empty(), "{} frames differ, first {}", bad.len(), bad[0]);
}

#[test]
fn a_stem_with_a_send_holds_its_bus_to_the_last_frame() {
    // Bus 0 sends to bus 1 (itself a stem: not in the mix).  Exported
    // over more than a chunk (its last one shorter than processed, by the
    // limiter's latency), bus 0 as a stem holds what bus 0 gives the mix
    // when it goes there
    let dir = tmp_dir("routing-stem-send");
    let paths = timecoded(&dir, &[1, 2], 200_000);
    let engine = |stem: bool| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_effects(MASTER, vec![EffectSpec::new("limiter", &[-1.0, 50.0])]).unwrap();
        e.set_buses(vec![
            BusSpec { effects: vec![send(1, -6.0), delay(300), EffectSpec::new("gain", &[-12.0])],
                      output: if stem { Output::Stem("drums".into()) } else { Output::Master }, ..Default::default() },
            BusSpec { effects: vec![delay(40)], output: Output::Stem("verb".to_string()), ..Default::default() },
        ]).unwrap();
        let specs: Vec<TrackSpec> = paths.iter().map(|p| {
            let mut s = TrackSpec::new(p);
            s.effects = vec![EffectSpec::new("gain", &[-12.0])];
            s.output = Some(0).into();
            s
        }).collect();
        e.set_tracks(&specs).unwrap();
        e
    };
    let range = (0, 150_000);
    engine(true).export_job(Some(range)).unwrap()
        .run_as(&dir.join("a.wav"), &float_wav(), &mut |_| true).unwrap();
    engine(false).export_job(Some(range)).unwrap()
        .run_as(&dir.join("b.wav"), &float_wav(), &mut |_| true).unwrap();
    let (stem, _) = read_wav(&dir.join("drums.wav"));
    let (mix, _) = read_wav(&dir.join("b.wav"));
    assert!(stem.iter().any(|&x| x != 0.0));
    let bad: Vec<usize> = (0..stem.len()).filter(|&i| stem[i] != mix[i]).collect();
    assert!(bad.is_empty(), "{} frames differ, first {} last {}", bad.len(), bad[0], bad[bad.len() - 1]);
}

#[test]
fn a_stem_named_as_the_export_is_refused() {
    // (both would write the same file)
    let dir = tmp_dir("routing-stem-clash");
    let paths = timecoded(&dir, &[1], 20_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_buses(vec![BusSpec { output: Output::Stem("song".to_string()), ..Default::default() }]).unwrap();
    let mut s = TrackSpec::new(&paths[0]);
    s.output = Some(0).into();
    e.set_tracks(&[s]).unwrap();
    let err = e.export_job(Some((0, 10_000))).unwrap()
        .run_as(&dir.join("song.wav"), &float_wav(), &mut |_| true).unwrap_err();
    assert!(err.to_string().contains("would be the export's own file"), "{err}");
    assert!(!dir.join("song.wav").exists());
    // Named as the export's part file (song.part.wav): it would be renamed
    // onto it, then the export onto song.wav, the stem in it
    e.set_buses(vec![BusSpec { output: Output::Stem("song.part".to_string()),
                               ..Default::default() }]).unwrap();
    let err = e.export_job(Some((0, 10_000))).unwrap()
        .run_as(&dir.join("song.wav"), &float_wav(), &mut |_| true).unwrap_err();
    assert!(err.to_string().contains("would be the export's own file"), "{err}");
    assert!(!dir.join("song.wav").exists());
    e.set_buses(vec![BusSpec { output: Output::Stem("song".to_string()), ..Default::default() }]).unwrap();
    e.export_job(Some((0, 10_000))).unwrap()
        .run_as(&dir.join("mix.wav"), &float_wav(), &mut |_| true).unwrap();
    assert!(dir.join("song.wav").exists() && dir.join("mix.wav").exists());
}

#[test]
fn a_stem_named_as_a_tracks_file_is_refused() {
    // (exported beside it, the stem would replace what the track plays)
    let dir = tmp_dir("routing-stem-source");
    let paths = timecoded(&dir, &[1], 20_000);
    let before = std::fs::read(&paths[0]).unwrap();
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_buses(vec![BusSpec { output: Output::Stem("0".to_string()), ..Default::default() }]).unwrap();
    let mut s = TrackSpec::new(&paths[0]);
    s.output = Some(0).into();
    e.set_tracks(&[s]).unwrap();
    let err = e.export_job(Some((0, 10_000))).unwrap()
        .run_as(&dir.join("mix.wav"), &float_wav(), &mut |_| true).unwrap_err();
    assert!(err.to_string().contains("a track's file"), "{err}");
    assert!(std::fs::read(&paths[0]).unwrap() == before && !dir.join("mix.wav").exists());
}

#[test]
fn a_stem_named_as_a_path_is_refused() {
    // (its file would be elsewhere than beside the export)
    let dir = tmp_dir("routing-stem-path");
    let paths = timecoded(&dir, &[1], 20_000);
    for name in ["../up", "sub/x", ".."] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_buses(vec![BusSpec { output: Output::Stem(name.to_string()), ..Default::default() }]).unwrap();
        let mut s = TrackSpec::new(&paths[0]);
        s.output = Some(0).into();
        e.set_tracks(&[s]).unwrap();
        let err = e.export_job(Some((0, 10_000))).unwrap()
            .run_as(&dir.join("mix.wav"), &float_wav(), &mut |_| true).unwrap_err();
        assert!(err.to_string().contains("is no file name"), "{name}: {err}");
    }
    assert!(!dir.join("mix.wav").exists() && !dir.parent().unwrap().join("up.wav").exists());
}

#[test]
fn latencies_deeper_than_the_shortest_delay_lines_change_nothing_else() {
    // Four buses one into the next, each delaying by the most a chain
    // is compensated for; a track sends to the last one ahead of as much
    // again, and goes to the first: its send is read 4 * 65535 frames
    // late, its solo as much.  The same as with no delays, frame for
    // frame, played and soloed
    let d = mixengine::effects::DELAY_MAX - 1;
    let dir = tmp_dir("routing-deep-delays");
    let paths = timecoded(&dir, &[1, 2], 200_000);
    let g = Graph {
        tracks: vec![(vec![send(3, -3.0), delay(d)], Some(0)),
                     (vec![EffectSpec::new("gain", &[-1.0])], None)],
        buses: vec![(vec![delay(d)], Some(1)), (vec![delay(d)], Some(2)),
                    (vec![delay(d)], Some(3)), (vec![delay(d)], None)],
        master: Vec::new(),
    };
    let (mut delayed, mut plain) = (g.engine(&paths), g.without_delays().engine(&paths));
    for e in [&mut plain, &mut delayed] {
        e.play().unwrap();
    }
    same(&plain, &delayed, 100, "playing");
    for e in [&mut plain, &mut delayed] {
        e.set_solo(Some(0)).unwrap();
        e.seek(50_000).unwrap();
    }
    same(&plain, &delayed, 100, "soloed");
}

// ----------------------------------------------------------------------
// The master mix sent to a bus (Routing::after)
// ----------------------------------------------------------------------

#[test]
fn the_master_mix_sent_to_a_bus_reaches_its_device_on_the_mixs_frames() {
    // The mix track sends (at -6 dB) to a bus going to a device of its
    // own: that device gets the mix, as the mix track has it where the
    // send is, through the bus, on the frames the mix plays when the mix
    // plays them, whatever the latencies before the send, after it and
    // in the bus (the mix below the limiter's ceiling: what it plays is
    // the mix track's output)
    let dir = tmp_dir("routing-master-send");
    let paths = timecoded(&dir, &[1, 2], 100_000);
    let gain = 10f32.powf(-6.0 / 20.0);
    let cases = [(vec![send(0, -6.0)], vec![]),
                 (vec![delay(300), send(0, -6.0), delay(200)], vec![delay(90)]),
                 (vec![send(0, -6.0), delay(40)], vec![delay(30)])];
    for (master, bus) in cases {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_buses(vec![BusSpec { effects: bus.clone(), output: Output::Device("cue".into()),
                                   ..Default::default() }]).unwrap();
        e.set_tracks(&[TrackSpec::new(&paths[0]), TrackSpec::new(&paths[1])]).unwrap();
        e.set_effects(MASTER, master.clone()).unwrap();
        assert_eq!(e.outsides().len(), 1);
        e.play().unwrap();
        let blocks = 60;
        let status = e.status().unwrap();
        let (mut ml, mut mr, mut primed) = (Vec::new(), Vec::new(), Vec::new());
        for k in 0..blocks {
            assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
            let primings = status.primings.load(Ordering::Relaxed);
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            e.process(&mut l, &mut r).unwrap();
            if status.primings.load(Ordering::Relaxed) != primings {
                primed.push(k);
            }
            ml.extend(l);
            mr.extend(r);
        }
        let feed = e.outsides()[0].1.clone();
        let (mut fl, mut fr) = (vec![0f32; blocks * BLOCK], vec![0f32; blocks * BLOCK]);
        feed.read_into(&mut fl, &mut fr);
        let keep = |v: &[f32]| -> Vec<f32> {
            v.chunks(BLOCK).enumerate().filter(|(k, _)| !primed.contains(k))
                .flat_map(|(_, c)| c.to_vec()).collect()
        };
        let (fl, fr, ml, mr) = (keep(&fl), keep(&fr), keep(&ml), keep(&mr));
        assert!(fl.iter().any(|&x| x != 0.0), "the device got nothing");
        for i in FADED..fl.len() {
            assert!((fl[i] - ml[i] * gain).abs() < 1e-6 && (fr[i] - mr[i] * gain).abs() < 1e-6,
                    "{master:?} {bus:?}: frame {i}: {} {} vs the mix {} {}",
                    fl[i], fr[i], ml[i], mr[i]);
        }
    }
}

#[test]
fn a_bus_the_master_mix_sends_to_gets_nothing_else_and_goes_back_nowhere() {
    let dir = tmp_dir("routing-master-send-refused");
    let paths = timecoded(&dir, &[1], 20_000);
    let buses = |output: Output, effects: Vec<EffectSpec>| vec![
        BusSpec { output, effects, ..Default::default() }, BusSpec::default()];
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_buses(buses(Output::Nowhere, vec![])).unwrap();
    e.set_tracks(&[TrackSpec::new(&paths[0])]).unwrap();
    e.set_effects(MASTER, vec![send(0, 0.0)]).unwrap();
    // (back to the master mix, to another bus, sending, or fed by a track)
    assert!(e.set_output(1, Output::Master).is_err());
    assert!(e.set_output(1, Output::Bus(1)).is_err());
    assert!(e.set_effects(1, vec![send(1, 0.0)]).is_err());
    assert!(e.set_output(0, Output::Bus(0)).is_err());
    assert!(e.set_effects(0, vec![send(0, 0.0)]).is_err());
    // (to a device, or nowhere: fine)
    e.set_output(1, Output::Device("cue".into())).unwrap();
    e.set_output(1, Output::Nowhere).unwrap();
    // The send refused while the bus goes to the master mix, nothing changed
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_buses(buses(Output::Master, vec![])).unwrap();
    e.set_tracks(&[TrackSpec::new(&paths[0])]).unwrap();
    assert!(e.set_effects(MASTER, vec![send(0, 0.0)]).is_err());
    e.set_output(1, Output::Nowhere).unwrap();
}

#[test]
fn a_bus_going_nowhere_is_not_heard() {
    let dir = tmp_dir("routing-nowhere");
    let paths = timecoded(&dir, &[1, 1], 50_000);
    let g = |nowhere: bool| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_buses(vec![BusSpec { output: if nowhere { Output::Nowhere } else { Output::Master },
                                   mute: !nowhere, ..Default::default() }]).unwrap();
        let mut a = TrackSpec::new(&paths[0]);
        a.output = Output::Bus(0);
        e.set_tracks(&[a, TrackSpec::new(&paths[1])]).unwrap();
        e
    };
    let (mut nowhere, mut muted) = (g(true), g(false));
    nowhere.play().unwrap();
    muted.play().unwrap();
    same(&nowhere, &muted, 20, "a bus going nowhere, a muted one");
}

// ----------------------------------------------------------------------
// The probe: the signal at any point of a chain (docs/technical/ROUTING_DESIGN.md)
// ----------------------------------------------------------------------

#[test]
fn a_probe_hears_a_chain_at_any_point_on_the_mixs_frames() {
    // A track deep under buses delaying the sound, its chain with delays,
    // probed just before each of its effects and at its end: what plays
    // is what that point gives, alone, around the mix track's effects but
    // as late as they make the mix.  The same as an engine where that
    // track, its chain cut there, goes alone to the mix track, whose
    // effects are only its delays.  Played, then after a seek.
    let dir = tmp_dir("routing-probe");
    let paths = timecoded(&dir, &[1, 2, 1], 200_000);
    let chain = vec![delay(13), EffectSpec::new("gain", &[-1.0]), delay(40),
                     EffectSpec::new("pan", &[20.0])];
    let limiter = EffectSpec::new("limiter", &[-1.0, 50.0]);
    let g = Graph {
        tracks: vec![(chain.clone(), Some(1)), (vec![delay(70)], Some(0)), (vec![], None)],
        buses: vec![(vec![delay(64)], None),
                    (vec![delay(300), EffectSpec::new("gain", &[-2.0])], Some(0))],
        master: vec![delay(200), EffectSpec::new("gain", &[-6.0]), limiter.clone()],
    };
    for k in 0..=chain.len() {
        let what = |s: &str| format!("probe before {k}: {s}");
        let mut probed = g.engine(&paths);
        probed.set_probe(Some((0, k))).unwrap();
        assert_eq!(probed.probe(), Some((0, k)));
        let alone = Graph {
            tracks: vec![(chain[..k].to_vec(), None), g.tracks[1].clone(), g.tracks[2].clone()],
            buses: g.buses.clone(),
            master: vec![delay(200), limiter.clone()],
        };
        let mut reference = alone.engine(&paths);
        for n in 1..5 {
            reference.set_mute(n, true).unwrap();
        }
        for e in [&mut probed, &mut reference] {
            e.play().unwrap();
        }
        same(&probed, &reference, 60, &what("playing"));
        for e in [&mut probed, &mut reference] {
            e.seek(100_000).unwrap();
        }
        same(&probed, &reference, 60, &what("after a seek"));
    }
}

#[test]
fn a_probe_in_the_mix_tracks_chain_is_its_effects_from_there_on_bypassed() {
    // The mix track probed just before its effect k: the mix through its
    // effects before k only, as late as all of them make it; at its end,
    // the mix as it is.  Not exported; a solo set aside meanwhile.
    let dir = tmp_dir("routing-probe-master");
    let paths = timecoded(&dir, &[1, 2], 200_000);
    let limiter = EffectSpec::new("limiter", &[-1.0, 50.0]);
    let master = vec![delay(200), EffectSpec::new("gain", &[-6.0]), delay(100), limiter.clone()];
    let g = Graph { tracks: vec![(vec![], None), (vec![delay(30)], None)], buses: vec![],
                    master: master.clone() };
    let cut = |k: usize| -> Vec<EffectSpec> {
        master.iter().enumerate()
            .filter(|(i, e)| *i < k || e.kind == "delay" || e.kind == "limiter")
            .map(|(_, e)| e.clone()).collect()
    };
    for k in 0..master.len() {
        let mut probed = g.engine(&paths);
        probed.set_probe(Some((MASTER, k))).unwrap();
        let mut reference = Graph { master: cut(k), ..g.clone() }.engine(&paths);
        for e in [&mut probed, &mut reference] {
            e.play().unwrap();
        }
        same(&probed, &reference, 60, &format!("the mix track probed before {k}"));
    }
    // Not exported
    let mut probed = g.engine(&paths);
    probed.set_probe(Some((MASTER, 0))).unwrap();
    let plain = g.engine(&paths);
    let range = (3_000, 60_000);
    assert!(exported(&probed, &dir.join("probed.flac"), range)
                == exported(&plain, &dir.join("plain.flac"), range), "a probe exported");
    // A solo set aside while probing, back after it
    let mut soloed = g.engine(&paths);
    soloed.set_solo(Some(1)).unwrap();
    soloed.set_probe(Some((0, 0))).unwrap();
    let mut track0 = g.engine(&paths);
    track0.set_mute(1, true).unwrap();
    track0.set_effects(MASTER, vec![delay(200), delay(100), limiter.clone()]).unwrap();
    for e in [&mut soloed, &mut track0] {
        e.play().unwrap();
    }
    same(&soloed, &track0, 40, "probing a soloed engine");
    soloed.set_probe(None).unwrap();
    assert_eq!((soloed.probe(), soloed.solo()), (None, Some(1)));
    assert!(probed.set_probe(Some((0, 5))).is_err() && probed.set_probe(Some((9, 0))).is_err());
}

#[test]
fn a_bus_the_master_mix_feeds_plays_ahead_by_a_negative_delay() {
    // The bus to a device whose own lag is to be made up for: a Delay of
    // -10 ms in it.  The bus cannot be ahead of the mix it gets: the mix
    // is held back instead, so that the device gets it 480 frames before
    // the main output does; with the mix track delaying the sound enough
    // already, nothing more held back.  +10 ms: 480 frames after.
    let dir = tmp_dir("routing-master-send-ahead");
    let paths = timecoded(&dir, &[1, 2], 100_000);
    let gain = 10f32.powf(-6.0 / 20.0);
    let cases = [(vec![send(0, -6.0)], -10.0, 480i64), (vec![send(0, -6.0), delay(1000)], -10.0, 480),
                 (vec![send(0, -6.0)], 10.0, -480)];
    for (master, ms, ahead) in cases {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_buses(vec![BusSpec { effects: vec![EffectSpec::new("time-delay", &[ms])],
                                   output: Output::Device("cue".into()), ..Default::default() }])
            .unwrap();
        e.set_tracks(&[TrackSpec::new(&paths[0]), TrackSpec::new(&paths[1])]).unwrap();
        e.set_effects(MASTER, master.clone()).unwrap();
        e.play().unwrap();
        // (what the device's feed holds: 64 blocks)
        let blocks = 60;
        let status = e.status().unwrap();
        let (mut ml, mut primed) = (Vec::new(), Vec::new());
        for k in 0..blocks {
            assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
            let primings = status.primings.load(Ordering::Relaxed);
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            e.process(&mut l, &mut r).unwrap();
            if status.primings.load(Ordering::Relaxed) != primings {
                primed.push(k);
            }
            ml.extend(l);
        }
        let feed = e.outsides()[0].1.clone();
        let (mut fl, mut fr) = (vec![0f32; blocks * BLOCK], vec![0f32; blocks * BLOCK]);
        feed.read_into(&mut fl, &mut fr);
        let keep = |v: &[f32]| -> Vec<f32> {
            v.chunks(BLOCK).enumerate().filter(|(k, _)| !primed.contains(k))
                .flat_map(|(_, c)| c.to_vec()).collect()
        };
        let (fl, ml) = (keep(&fl), keep(&ml));
        assert!(fl.iter().any(|&x| x != 0.0), "the device got nothing");
        let what = format!("{master:?}, {ms} ms");
        let end = fl.len() - 1000;
        for (i, &x) in fl.iter().enumerate().take(end).skip(FADED + 1000) {
            let j = (i as i64 + ahead) as usize;
            assert!((x - ml[j] * gain).abs() < 1e-6,
                    "{what}: frame {i}: {x} vs the mix's {j}: {}", ml[j]);
        }
    }
}

#[test]
fn an_outputs_feed_holds_as_long_at_any_rate() {
    // (16384 frames at 48 kHz, 341 ms: it was 85 ms at 192 kHz)
    let dir = tmp_dir("routing-feed-rate");
    for rate in [48000u32, 96000, 192000] {
        let paths = timecoded(&dir, &[1], 1000);
        let mut e = Engine::new(rate, 64 << 20, 1.0, 1);
        e.set_buses(vec![BusSpec { output: Output::Device("cue".into()), ..Default::default() }])
            .unwrap();
        e.set_tracks(&[TrackSpec::new(&paths[0])]).unwrap();
        let feeds = e.outsides();
        assert_eq!(feeds.len(), 1);
        let ms = feeds[0].1.capacity() as f64 * 1000.0 / rate as f64;
        assert!(ms >= 341.0, "{rate} Hz: {ms:.0} ms");
    }
}

#[test]
fn every_output_is_lined_up_on_what_is_heard_whatever_its_lag() {
    // The mix sent to a bus on a device, no Delay: a device lagging 480
    // frames is played 480 before the main output; the main output
    // lagging 480 frames, the device waits 480 after it.
    let dir = tmp_dir("routing-lags");
    let paths = timecoded(&dir, &[1, 2], 100_000);
    let gain = 10f32.powf(-6.0 / 20.0);
    for (main, out, ahead) in [(0usize, 480usize, 480i64), (480, 0, -480), (100, 580, 480)] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_buses(vec![BusSpec { output: Output::Device("cue".into()), ..Default::default() }])
            .unwrap();
        e.set_tracks(&[TrackSpec::new(&paths[0]), TrackSpec::new(&paths[1])]).unwrap();
        e.set_effects(MASTER, vec![send(0, -6.0)]).unwrap();
        e.set_lags(main, vec![out]);
        e.play().unwrap();
        // (what the device's feed holds: 64 blocks)
        let blocks = 60;
        let status = e.status().unwrap();
        let (mut ml, mut primed) = (Vec::new(), Vec::new());
        for k in 0..blocks {
            assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
            let primings = status.primings.load(Ordering::Relaxed);
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            e.process(&mut l, &mut r).unwrap();
            if status.primings.load(Ordering::Relaxed) != primings {
                primed.push(k);
            }
            ml.extend(l);
        }
        let feed = e.outsides()[0].1.clone();
        let (mut fl, mut fr) = (vec![0f32; blocks * BLOCK], vec![0f32; blocks * BLOCK]);
        feed.read_into(&mut fl, &mut fr);
        let keep = |v: &[f32]| -> Vec<f32> {
            v.chunks(BLOCK).enumerate().filter(|(k, _)| !primed.contains(k))
                .flat_map(|(_, c)| c.to_vec()).collect()
        };
        let (fl, ml) = (keep(&fl), keep(&ml));
        assert!(fl.iter().any(|&x| x != 0.0), "the device got nothing");
        let end = fl.len() - 1000;
        for (i, &x) in fl.iter().enumerate().take(end).skip(FADED + 1000) {
            let j = (i as i64 + ahead) as usize;
            assert!((x - ml[j] * gain).abs() < 1e-6,
                    "lags {main}, {out}: frame {i}: {x} vs the mix's {j}: {}", ml[j]);
        }
    }
}

#[test]
fn a_track_on_a_device_is_lined_up_whatever_its_lag_and_kept_across_rebuilds() {
    // The same file twice: one track to a device of its own, the other to
    // the mix; the lags given before the tracks are given again (a session
    // rebuilt keeps them)
    let dir = tmp_dir("routing-track-lags");
    let paths = timecoded(&dir, &[2], 100_000);
    for (main, out, ahead) in [(0usize, 480usize, 480i64), (480, 0, -480), (300, 100, -200)] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let mut cue = TrackSpec::new(&paths[0]);
        cue.output = Output::Device("cue".into());
        e.set_tracks(&[cue.clone(), TrackSpec::new(&paths[0])]).unwrap();
        e.set_lags(main, vec![out]);
        e.set_tracks(&[cue, TrackSpec::new(&paths[0])]).unwrap();
        e.play().unwrap();
        let blocks = 60;
        let status = e.status().unwrap();
        let (mut ml, mut primed) = (Vec::new(), Vec::new());
        for k in 0..blocks {
            assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
            let primings = status.primings.load(Ordering::Relaxed);
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            e.process(&mut l, &mut r).unwrap();
            if status.primings.load(Ordering::Relaxed) != primings {
                primed.push(k);
            }
            ml.extend(l);
        }
        let feed = e.outsides()[0].1.clone();
        let (mut fl, mut fr) = (vec![0f32; blocks * BLOCK], vec![0f32; blocks * BLOCK]);
        feed.read_into(&mut fl, &mut fr);
        let keep = |v: &[f32]| -> Vec<f32> {
            v.chunks(BLOCK).enumerate().filter(|(k, _)| !primed.contains(k))
                .flat_map(|(_, c)| c.to_vec()).collect()
        };
        let (fl, ml) = (keep(&fl), keep(&ml));
        assert!(fl.iter().any(|&x| x != 0.0), "the device got nothing");
        let end = fl.len() - 1000;
        for (i, &x) in fl.iter().enumerate().take(end).skip(FADED + 1000) {
            let j = (i as i64 + ahead) as usize;
            assert!((x - ml[j]).abs() < 1e-6,
                    "lags {main}, {out}: frame {i}: {x} vs the mix's {j}: {}", ml[j]);
        }
    }
}

#[test]
fn outputs_lag_less_more_or_as_much_as_the_main_one() {
    // The same file three times: to two devices of their own and to the
    // mix; the main output lagging less than both, more than both, and in
    // between: each device lined up on the mix all the same (a device
    // lagging more played ahead of it, one lagging less after it)
    let dir = tmp_dir("routing-three-lags");
    let paths = timecoded(&dir, &[2], 100_000);
    for (main, a, b) in [(0usize, 100usize, 500usize), (600, 100, 500), (200, 100, 500),
                         (200, 500, 100)] {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let mut ta = TrackSpec::new(&paths[0]);
        ta.output = Output::Device("a".into());
        let mut tb = TrackSpec::new(&paths[0]);
        tb.output = Output::Device("b".into());
        e.set_tracks(&[ta, tb, TrackSpec::new(&paths[0])]).unwrap();
        e.set_lags(main, vec![a, b]);
        e.play().unwrap();
        let blocks = 60;
        let status = e.status().unwrap();
        let (mut ml, mut primed) = (Vec::new(), Vec::new());
        for k in 0..blocks {
            assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
            let primings = status.primings.load(Ordering::Relaxed);
            let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
            e.process(&mut l, &mut r).unwrap();
            if status.primings.load(Ordering::Relaxed) != primings {
                primed.push(k);
            }
            ml.extend(l);
        }
        let keep = |v: &[f32]| -> Vec<f32> {
            v.chunks(BLOCK).enumerate().filter(|(k, _)| !primed.contains(k))
                .flat_map(|(_, c)| c.to_vec()).collect()
        };
        let ml = keep(&ml);
        for (o, lag) in [(0usize, a), (1, b)] {
            let feed = e.outsides()[o].1.clone();
            let (mut fl, mut fr) = (vec![0f32; blocks * BLOCK], vec![0f32; blocks * BLOCK]);
            feed.read_into(&mut fl, &mut fr);
            let fl = keep(&fl);
            assert!(fl.iter().any(|&x| x != 0.0), "device {o} got nothing");
            let ahead = lag as i64 - main as i64;
            let end = fl.len() - 1000;
            for (i, &x) in fl.iter().enumerate().take(end).skip(FADED + 1000) {
                let j = (i as i64 + ahead) as usize;
                assert!((x - ml[j]).abs() < 1e-6,
                        "lags main {main}, {a}, {b}: device {o} frame {i}: {x} vs {}", ml[j]);
            }
        }
    }
}

#[test]
fn a_device_read_by_the_cycles_times_is_lined_up_whichever_stream_runs_first() {
    // Output cycles with their times, the feed read by them (as PipeWire
    // runs its stream), before the mix in some cycles, after it in others:
    // the feed's delay made up for, the device is lined up on the mix as
    // without it (its lag 480 frames more than the main output's)
    let dir = tmp_dir("routing-timed-feed");
    let paths = timecoded(&dir, &[2], 100_000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    let mut cue = TrackSpec::new(&paths[0]);
    cue.output = Output::Device("cue".into());
    e.set_tracks(&[cue, TrackSpec::new(&paths[0])]).unwrap();
    e.set_lags(100, vec![580]);
    let feed = e.outsides()[0].1.clone();
    e.play().unwrap();
    let blocks = 80;
    let status = e.status().unwrap();
    let (mut ml, mut fl, mut primed) = (Vec::new(), Vec::new(), Vec::new());
    for k in 0..blocks {
        assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
        let primings = status.primings.load(Ordering::Relaxed);
        // (the clock long started; the cycles' wake-ups a little off)
        let ns = (1000 + k as u64) * BLOCK as u64 * 1_000_000_000 / 48000
            + [0, 30_000, 12_000][k % 3];
        let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
        let (mut l2, mut r2) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
        let first = (k * 7) % 5 < 2;
        if first {
            feed.read_at(&mut l2, &mut r2, Some(ns));
        }
        e.process_as_cycle(&mut l, &mut r, ns, 0).unwrap();
        if !first {
            feed.read_at(&mut l2, &mut r2, Some(ns));
        }
        if status.primings.load(Ordering::Relaxed) != primings {
            primed.push(k);
        }
        ml.extend(l);
        fl.extend(l2);
    }
    assert_eq!(feed.delay(), BLOCK + mixengine::feed::MARGIN as usize);
    let keep = |v: &[f32]| -> Vec<f32> {
        v.chunks(BLOCK).enumerate().filter(|(k, _)| !primed.contains(k))
            .flat_map(|(_, c)| c.to_vec()).collect()
    };
    let (fl, ml) = (keep(&fl), keep(&ml));
    assert!(fl.iter().any(|&x| x != 0.0), "the device got nothing");
    let ahead = 480;
    let end = fl.len() - 1000;
    for (i, &x) in fl.iter().enumerate().take(end).skip(FADED + 2000) {
        let j = i + ahead;
        assert!((x - ml[j]).abs() < 1e-6, "frame {i}: {x} vs the mix's {j}: {}", ml[j]);
    }
}

#[test]
fn a_stem_in_floats_reports_its_peak_over_full_scale() {
    // A stem has no limiter: a track 6 dB up past full scale, in a float
    // WAV, keeps its overs, and its report says so (its peaks were taken
    // clipped at full scale: 0 dBFS at most, the loudness understated);
    // in 24-bit, clipped, the peak is full scale
    use mixengine::encode::{Encoding, ExportFormat};
    let dir = tmp_dir("routing-stem-overs");
    let path = dir.join("loud.wav");
    write_wav24(&path, 2, 48000, 48_000, |_, n| {
        ((2.0 * std::f64::consts::PI * 997.0 * n as f64 / 48000.0).sin() * 0.9 * 8388607.0)
            as i32
    });
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    let mut t = TrackSpec::new(&path);
    t.effects = vec![EffectSpec::new("gain", &[6.0])];
    t.output = Output::Stem("loud-stem".into());
    e.set_tracks(&[t]).unwrap();
    let peak = |format: &ExportFormat, name: &str| {
        let out = dir.join(format!("{name}.wav"));
        let report = e.export_job(None).unwrap().run_as(&out, format, &mut |_| true)
            .unwrap().unwrap();
        report.stems[0].2.sample_peak.unwrap()
    };
    let float = peak(&float_wav(), "mix-float");
    assert!((float - 20.0 * (0.9f64 * 2.0f64.powf(6.0 / 6.0206)).log10()).abs() < 0.1,
            "float: {float:.2} dBFS");
    let int24 = ExportFormat { encoding: Encoding::Wav { bits: 24 }, dither: false };
    let clipped = peak(&int24, "mix-24");
    assert!(clipped.abs() < 0.01, "24-bit: {clipped:.2} dBFS");
}

#[test]
fn a_bus_of_mono_tracks_is_mono() {
    // Two mono tracks to a bus: it runs on one channel, as a mono track
    // cut into pieces did before; a track panned (stereo) makes it
    // stereo, and back
    let dir = tmp_dir("routing-mono-bus");
    let paths = timecoded(&dir, &[1, 1, 2], 20_000);
    let mut e = Engine::new(48000, 64 << 20, 2.0, 2);
    let mut specs: Vec<TrackSpec> = paths[..2].iter().map(TrackSpec::new).collect();
    for s in &mut specs {
        s.output = Output::Bus(0);
    }
    e.set_tracks_and_buses(&specs, vec![BusSpec::default()]).unwrap();
    assert_eq!(e.buses()[0].channels, 1);
    // A pan off centre: that track stereo, the bus too
    e.set_effects(0, vec![EffectSpec::new("pan", &[30.0])]).unwrap();
    assert_eq!(e.buses()[0].channels, 2);
    e.set_effects(0, vec![EffectSpec::new("pan", &[50.0])]).unwrap();
    assert_eq!(e.buses()[0].channels, 1);
    // A stereo track sent there
    specs.push(TrackSpec { output: Output::Bus(0), ..TrackSpec::new(&paths[2]) });
    e.set_tracks_and_buses(&specs, vec![BusSpec::default()]).unwrap();
    assert_eq!(e.buses()[0].channels, 2);
    // Moved to the master mix: the bus mono again
    e.set_output(2, Output::Master).unwrap();
    assert_eq!(e.buses()[0].channels, 1);
}

#[test]
fn a_track_heard_in_a_window_keeps_its_length_unless_told_its_end() {
    // Silence outside its window; its length its file's (a fade-out on a
    // track does not shorten the project), or up to the end given (a
    // piece's), its file read whole or not
    let dir = tmp_dir("routing-window-length");
    let paths = timecoded(&dir, &[1], 20_000);
    let mut e = Engine::new(48000, 64 << 20, 2.0, 2);
    let spec = TrackSpec { window: Some((4_000, 9_000)), ..TrackSpec::new(&paths[0]) };
    assert_eq!(e.set_tracks(std::slice::from_ref(&spec)).unwrap()[0].frames, 20_000);
    assert_eq!(e.frames(), 20_000);
    for window in [spec.window, None] {
        let piece = TrackSpec { window, ends: Some(9_000), ..spec.clone() };
        assert_eq!(e.set_tracks(&[piece]).unwrap()[0].frames, 9_000);
        assert_eq!(e.frames(), 9_000);
    }
    let past = TrackSpec { ends: Some(50_000), ..spec };
    assert_eq!(e.set_tracks(&[past]).unwrap()[0].frames, 20_000);
}

#[test]
fn a_bus_made_stereo_by_an_output_keeps_the_probe_and_the_sound() {
    // A stereo track sent to a mono bus while playing: no pause, the probe
    // kept, and the bus's effects as with the tracks given so
    let dir = tmp_dir("routing-output-channels");
    let paths = timecoded(&dir, &[1, 2], 60_000);
    let bus = BusSpec { effects: vec![EffectSpec::new("gain", &[-6.0])], ..Default::default() };
    let specs = |second: Output| [TrackSpec { output: Output::Bus(0), ..TrackSpec::new(&paths[0]) },
                                  TrackSpec { output: second, ..TrackSpec::new(&paths[1]) }];
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks_and_buses(&specs(Output::Master), vec![bus.clone()]).unwrap();
    assert_eq!(e.buses()[0].channels, 1);
    e.set_probe(Some((0, 0))).unwrap();
    e.play().unwrap();
    run(&e, 20);
    e.set_output(1, Output::Bus(0)).unwrap();
    assert_eq!((e.probe(), e.buses()[0].channels), (Some((0, 0)), 2));
    let at = run(&e, 1).2[0];
    assert_eq!(at, 20 * BLOCK as u64, "played on");
    e.set_probe(None).unwrap();
    let mut fresh = Engine::new(48000, 64 << 20, 1.0, 2);
    fresh.set_tracks_and_buses(&specs(Output::Bus(0)), vec![bus]).unwrap();
    let sound = |e: &mut Engine| {
        e.seek(30_000).unwrap();
        e.play().unwrap();
        run(e, 60)
    };
    let (a, b) = (sound(&mut e), sound(&mut fresh));
    // (from where both have landed)
    let from = |x: &(Vec<f32>, Vec<f32>, Vec<u64>)| {
        x.2.iter().position(|&p| p == 34_096).unwrap() * BLOCK
    };
    let (i, j) = (from(&a), from(&b));
    for k in 0..20 * BLOCK {
        assert!((a.0[i + k] - b.0[j + k]).abs() < 1e-6 && (a.1[i + k] - b.1[j + k]).abs() < 1e-6);
    }
}

// ----------------------------------------------------------------------
// Envelope sends (docs/technical/ENVELOPE_SEND_DESIGN.md)
// ----------------------------------------------------------------------

/// An effect that can be moved: named `id`
fn named(id: u64, mut e: EffectSpec) -> EffectSpec {
    e.id = id;
    e
}

fn gain(db: f32) -> EffectSpec {
    EffectSpec::new("gain", &[db])
}

/// An envelope send moving effect `to`'s first parameter by `depth`, within
/// ±200 (or by ratio, in octaves, within 20 to 20000), with short times
/// (attack 1 ms, hold 2 ms, release 3 ms)
fn moving(to: u64, depth: f32, ahead_ms: f32) -> EffectSpec {
    moving_as(to, depth, ahead_ms, false)
}

fn moving_as(to: u64, depth: f32, ahead_ms: f32, log: bool) -> EffectSpec {
    let mut e = EffectSpec::new("envelope-send",
                                &[0.0, depth, -40.0, -30.0, 1.0, 2.0, 3.0, ahead_ms]);
    let (min, max) = if log { (20.0, 20000.0) } else { (-200.0, 200.0) };
    e.moves = vec![MoveSpec { effect: to, param: 0, factor: 1.0, log, min, max, together: 0 }];
    // (its own name: what it does goes on across a change)
    e.id = 1000 + to;
    e
}

/// Bursts at full scale / 4, `on` frames every `period`, from `first` on:
/// a voice, a drum
fn bursts(path: &std::path::Path, frames: u64, first: u64, period: u64, on: u64) {
    write_wav24(path, 1, 48000, frames, move |_, n| {
        if n >= first && (n - first) % period < on { 1 << 21 } else { 0 }
    });
}

/// A constant, at 1/16 of full scale
fn constant(path: &std::path::Path, frames: u64) {
    write_wav24(path, 1, 48000, frames, |_, _| 1 << 19);
}

/// The movement (0 to 1) that bursts give, computed apart: 1 ms up, 10 ms
/// of window and 2 of hold, 3 ms down
fn expected(frames: usize, first: usize, period: usize, on: usize) -> Vec<f32> {
    let loud = |n: usize| n >= first && (n - first) % period < on;
    let (mut p, mut since) = (0f64, usize::MAX);
    (0..frames).map(|n| {
        since = if loud(n) { 0 } else { since.saturating_add(1) };
        if since < 480 {
            p = (p + 1.0 / 48.0).min(1.0);
        } else if since >= 480 + 96 {
            p = (p - 1.0 / 144.0).max(0.0);
        }
        p as f32
    }).collect()
}

/// `e` exported in floats: its left side
fn floats(e: &Engine, path: &std::path::Path, range: (u64, u64)) -> Vec<f32> {
    e.file_job(Some(range)).unwrap().run_as(path, &float_wav(), &mut |_| true).unwrap();
    read_wav(path).0
}

/// Two tracks (a voice in bursts, a constant), the voice to a muted bus: the
/// mix is the constant alone, moved
fn ducked(voice: Vec<EffectSpec>, music: Vec<EffectSpec>, buses: Vec<(Vec<EffectSpec>, Option<usize>)>,
          music_to: Option<usize>, master: Vec<EffectSpec>) -> Graph {
    let mut all = vec![(Vec::new(), None)];
    all.extend(buses);
    Graph { tracks: vec![(voice, Some(0)), (music, music_to)], buses: all, master }
}

#[test]
fn an_envelope_send_moves_a_gain_on_the_frame() {
    // Whatever delays the sound before and after the envelope send and the
    // effect moved, in a track, in nested buses or in the mix track, and
    // however much ahead: the constant follows the envelope computed apart,
    // frame for frame, exported and played
    let dir = tmp_dir("routing-moves");
    let paths = [dir.join("voice.wav"), dir.join("music.wav")];
    let (frames, first, period, on) = (100_000, 9_000, 7_001, 1_500);
    bursts(&paths[0], frames, first, period, on);
    constant(&paths[1], frames);
    let g = || named(7, gain(0.0));
    let cases: Vec<(&str, f32, Graph)> = vec![
        ("a track", 0.0, ducked(vec![moving(7, -6.0, 0.0)], vec![g()], vec![], None, vec![])),
        ("a track, delays", 0.0,
         ducked(vec![delay(700), moving(7, -6.0, 0.0), delay(90)],
                vec![delay(1200), g(), delay(333)], vec![], None, vec![])),
        ("a track, ahead", 50.0,
         ducked(vec![delay(70), moving(7, -6.0, 50.0)], vec![delay(12), g()], vec![], None, vec![])),
        ("a track, later", -20.0,
         ducked(vec![delay(70), moving(7, -6.0, -20.0)], vec![delay(12), g()], vec![], None,
                vec![])),
        ("a bus", 0.0,
         ducked(vec![moving(7, -6.0, 0.0), delay(500)], vec![delay(31)],
                vec![(vec![delay(100), g(), delay(45)], None)], Some(1), vec![])),
        ("nested buses", 50.0,
         ducked(vec![delay(9), moving(7, -6.0, 50.0), delay(500)], vec![delay(31)],
                vec![(vec![delay(100), g(), delay(45)], Some(2)), (vec![delay(2000)], None)],
                Some(1), vec![])),
        ("the mix track", 0.0,
         ducked(vec![delay(20), moving(7, -6.0, 0.0)], vec![], vec![], None,
                vec![delay(300), g(), delay(80)])),
        ("the mix track, ahead", 50.0,
         ducked(vec![delay(20), moving(7, -6.0, 50.0)], vec![], vec![], None, vec![delay(300), g()])),
    ];
    let want = expected(frames as usize, first as usize, period as usize, on as usize);
    for (what, ahead_ms, graph) in cases {
        let ahead = (ahead_ms * 48.0) as i64;
        let mut e = graph.engine(&paths);
        e.set_mute(2, true).unwrap();
        // (a muted bus: the voice itself still moves)
        let n = 60_000;
        let got = floats(&e, &dir.join("got.wav"), (0, n));
        for (i, &x) in got.iter().enumerate() {
            let at = i as i64 + ahead;
            let p = if at < 0 { 0.0 } else { want[at as usize] };
            let y = 0.0625 * 10f32.powf(-6.0 * p / 20.0);
            assert!((x - y).abs() < 2e-5, "{what}: frame {i}: {x} for {y}");
        }
        e.play().unwrap();
        let (l, _, starts) = run(&e, 200);
        assert_eq!(starts[0], 0);
        use mixengine::dsp::LIMITER_LATENCY;
        for i in FADED..200 * BLOCK - LIMITER_LATENCY {
            assert!(l[i + LIMITER_LATENCY] == got[i], "{what}: played: frame {i}");
        }
    }
}

#[test]
fn starting_in_the_middle_begins_unmoved_and_goes_on_on_the_frame() {
    // From within a burst: the movement begins at 0, as exported from
    // there; from then on, it is what it is from the start of the project
    let dir = tmp_dir("routing-moves-middle");
    let paths = [dir.join("voice.wav"), dir.join("music.wav")];
    bursts(&paths[0], 200_000, 9_000, 7_001, 1_500);
    constant(&paths[1], 200_000);
    let graph = ducked(vec![delay(700), moving(7, -6.0, 10.0), delay(90)],
                       vec![delay(1200), named(7, gain(0.0)), delay(333)], vec![], None, vec![]);
    let mut e = graph.engine(&paths);
    e.set_mute(2, true).unwrap();
    let whole = floats(&e, &dir.join("whole.wav"), (0, 150_000));
    let from = 9_000 + 7_001 * 10 + 300;
    let part = floats(&e, &dir.join("part.wav"), (from, 150_000));
    assert!(part[2_000..] == whole[from as usize + 2_000..], "goes on");
    // Played from there, after having played elsewhere: the export's frames
    e.play().unwrap();
    run(&e, 60);
    e.stop().unwrap();
    run(&e, 4);
    let plain = {
        let mut p = graph.engine(&paths);
        p.set_mute(2, true).unwrap();
        p.seek(from).unwrap();
        p.play().unwrap();
        run(&p, 60)
    };
    e.seek(from).unwrap();
    e.play().unwrap();
    let again = run(&e, 60);
    assert_eq!(again.2[1..], plain.2[1..]);
    for i in FADED..60 * BLOCK {
        assert!(again.0[i] == plain.0[i], "frame {i}");
    }
}

#[test]
fn a_chain_of_movements_and_its_loops() {
    // One track moves another, which moves a third; the other way round
    // too is a loop, refused, as moving what feeds it
    let dir = tmp_dir("routing-moves-chain");
    let paths = timecoded(&dir, &[1, 1, 1], 60_000);
    let g = |a: Vec<EffectSpec>, b, c| Graph {
        tracks: vec![(a, None), (b, Some(0)), (c, None)],
        buses: vec![(vec![named(9, gain(0.0))], None)], master: vec![] };
    let chained = g(vec![moving(2, -90.0, 0.0)], vec![named(2, gain(0.0)), moving(3, -6.0, 0.0)],
                    vec![named(3, gain(0.0))]);
    let e = chained.engine(&paths);
    let alone = g(vec![], vec![named(2, gain(0.0)), moving(3, -6.0, 0.0)],
                  vec![named(3, gain(0.0))]).engine(&paths);
    let (a, b) = (floats(&e, &dir.join("a.wav"), (0, 50_000)),
                  floats(&alone, &dir.join("b.wav"), (0, 50_000)));
    assert!(a != b);
    let refused = |g: Graph| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let specs: Vec<TrackSpec> = g.tracks.iter().zip(&paths).map(|((c, o), p)| {
            let mut s = TrackSpec::new(p);
            s.effects = c.clone();
            s.output = (*o).into();
            s
        }).collect();
        e.set_tracks_and_buses(&specs, g.buses.iter()
            .map(|(c, o)| BusSpec { effects: c.clone(), mute: false, output: (*o).into() })
            .collect()).err().map(|e| e.0)
    };
    assert_eq!(refused(chained), None);
    let why = refused(g(vec![named(1, gain(0.0)), moving(2, -6.0, 0.0)],
                        vec![named(2, gain(0.0)), moving(1, -6.0, 0.0)], vec![])).unwrap();
    assert!(why.contains("would move itself"), "{why}");
    let own = refused(g(vec![named(1, gain(0.0)), moving(1, -6.0, 0.0)], vec![], vec![]));
    assert_eq!(own.unwrap(), "track 0 would move itself");
    // (track 1 goes to bus 0, whose envelope would move it)
    let mut fed = g(vec![], vec![named(2, gain(0.0))], vec![]);
    fed.buses[0].0.push(moving(2, -6.0, 0.0));
    assert!(refused(fed).unwrap().contains("itself"));
    // (moving what it goes to is no loop)
    assert_eq!(refused(g(vec![], vec![moving(9, -6.0, 0.0)], vec![])), None);
}

#[test]
fn a_depth_of_0_changes_nothing() {
    let dir = tmp_dir("routing-moves-nothing");
    let paths = timecoded(&dir, &[1, 2], 120_000);
    let g = |fx: &dyn Fn() -> Option<EffectSpec>| Graph {
        tracks: vec![(fx().into_iter().collect(), Some(0)),
                     (vec![named(1, gain(-3.0)), named(2, EffectSpec::new("lowpass", &[3000.0]))],
                      None)],
        buses: vec![(vec![named(3, EffectSpec::new("pan", &[30.0]))], None)], master: vec![] };
    let moves = || {
        let mut m = moving(1, 0.0, 0.0);
        for effect in [2, 3] {
            m.moves.push(MoveSpec { effect, ..m.moves[0].clone() });
        }
        // (bus 0 is fed by it: that is no loop)
        Some(m)
    };
    let (mut a, mut b) = (g(&moves).engine(&paths), g(&|| None).engine(&paths));
    for e in [&mut a, &mut b] {
        e.play().unwrap();
    }
    same(&a, &b, 100, "playing");
    assert!(exported(&a, &dir.join("a.flac"), (0, 100_000))
            == exported(&b, &dir.join("b.flac"), (0, 100_000)));
}

#[test]
fn movements_add_up_multiply_by_their_factor_and_stay_in_range() {
    let dir = tmp_dir("routing-moves-sum");
    let paths = [dir.join("a.wav"), dir.join("b.wav"), dir.join("music.wav")];
    constant(&paths[0], 50_000);
    constant(&paths[1], 50_000);
    constant(&paths[2], 50_000);
    let level = |depths: [f32; 2], factor: f32, min: f32, muted: bool| {
        let send = |d: f32| {
            let mut m = moving(1, d, 0.0);
            m.moves[0].factor = factor;
            m.moves[0].min = min;
            m
        };
        let g = Graph {
            tracks: vec![(vec![send(depths[0])], Some(0)), (vec![send(depths[1])], Some(0)),
                         (vec![named(1, gain(-2.0))], None)],
            buses: vec![(vec![], None)], master: vec![] };
        let mut e = g.engine(&paths);
        e.set_mute(3, true).unwrap();
        e.set_mute(1, muted).unwrap();
        let x = floats(&e, &dir.join("x.wav"), (0, 40_000))[20_000];
        20.0 * (x / 0.0625).log10()
    };
    for (got, want) in [(level([-3.0, -4.0], 1.0, -200.0, false), -9.0),
                        (level([-3.0, 5.0], 1.0, -200.0, false), 0.0),
                        (level([-3.0, -4.0], -0.5, -200.0, false), 1.5),
                        (level([-30.0, -40.0], 1.0, -60.0, false), -60.0),
                        // (a value set outside is not moved)
                        (level([-3.0, -4.0], 1.0, 0.0, false), -2.0),
                        // (nor by a muted track)
                        (level([-3.0, -4.0], 1.0, -200.0, true), -5.0)] {
        assert!((got - want).abs() < 0.01, "{got} dB for {want}");
    }
}

#[test]
fn a_frequency_is_moved_in_octaves_under_its_automation() {
    // A lowpass whose cutoff is moved down by an octave all along is one
    // whose automation is an octave lower
    use mixengine::envelope::Envelope;
    let dir = tmp_dir("routing-moves-octaves");
    let paths = [dir.join("a.wav"), dir.join("0.wav")];
    constant(&paths[0], 90_000);
    timecoded(&dir, &[2], 90_000);
    let filter = |points: Vec<(u64, f32)>| {
        let mut f = named(1, EffectSpec::new("lowpass", &[500.0]));
        f.envelopes = vec![Envelope::new(points)];
        f
    };
    let g = |send: Vec<EffectSpec>, f| Graph { tracks: vec![(send, Some(0)), (vec![f], None)],
                                               buses: vec![(vec![], None)], master: vec![] };
    let moved = g(vec![moving_as(1, -1.0, 0.0, true)],
                  filter(vec![(10_000, 4000.0), (40_000, 1000.0), (40_000, 2000.0)]));
    let plain = g(vec![], filter(vec![(10_000, 2000.0), (40_000, 500.0), (40_000, 1000.0)]));
    let (mut a, mut b) = (moved.engine(&paths), plain.engine(&paths));
    for e in [&mut a, &mut b] {
        e.set_mute(2, true).unwrap();
    }
    let (a, b) = (floats(&a, &dir.join("x.wav"), (0, 80_000)),
                  floats(&b, &dir.join("y.wav"), (0, 80_000)));
    for i in 5_000..80_000 {
        assert!((a[i] - b[i]).abs() < 1e-5, "frame {i}: {} {}", a[i], b[i]);
    }
}

#[test]
fn an_effect_whose_latency_a_movement_changes_is_not_moved_any_more() {
    let dir = tmp_dir("routing-moves-latency");
    let paths = [dir.join("voice.wav"), dir.join("0.wav")];
    bursts(&paths[0], 90_000, 9_000, 7_001, 1_500);
    timecoded(&dir, &[1], 90_000);
    let g = Graph { tracks: vec![(vec![moving(1, 50.0, 0.0)], Some(0)),
                                 (vec![named(1, delay(100)), gain(0.0)], None)],
                    buses: vec![(vec![], None)], master: vec![] };
    let mut e = g.engine(&paths);
    e.set_mute(2, true).unwrap();
    assert_eq!(e.move_stopped(), None);
    e.play().unwrap();
    let (l, _, _) = run(&e, 150);
    assert_eq!(e.move_stopped(), Some((1, 0)));
    assert_eq!(e.move_stopped(), None);
    // (then as if it were not moved)
    let mut plain = Graph { tracks: vec![(vec![], Some(0)), g.tracks[1].clone()], ..g }.engine(&paths);
    plain.set_mute(2, true).unwrap();
    plain.play().unwrap();
    let (p, _, _) = run(&plain, 150);
    assert!(l[80 * BLOCK..] == p[80 * BLOCK..]);
}

#[test]
fn what_an_envelope_send_does_is_said_and_goes_on_across_a_change() {
    // A constant sound: the movement complete.  An effect put before, in
    // its chain and in the one moved, while playing: the movement goes on,
    // the constant's level never leaves what it is
    let dir = tmp_dir("routing-moves-reading");
    let paths = [dir.join("a.wav"), dir.join("b.wav")];
    constant(&paths[0], 400_000);
    constant(&paths[1], 400_000);
    let mut slow = moving(1, -6.0, 0.0);
    slow.params[4] = 100.0;
    let g = Graph { tracks: vec![(vec![slow.clone()], Some(0)), (vec![named(1, gain(0.0))], None)],
                    buses: vec![(vec![], None)], master: vec![] };
    let mut e = g.engine(&paths);
    e.set_mute(2, true).unwrap();
    assert_eq!(e.envelope_send(0, 0), Some((0.0, 0.0)));
    assert_eq!(e.envelope_send(1, 0), None);
    e.play().unwrap();
    run(&e, 100);
    let (level, by) = e.envelope_send(0, 0).unwrap();
    assert!((level - 0.0625).abs() < 1e-6 && by == -6.0, "{level} {by}");
    e.set_effects(0, vec![gain(0.0), slow]).unwrap();
    e.set_effects(1, vec![EffectSpec::new("clip", &[100.0]), named(1, gain(0.0))]).unwrap();
    let (l, _, _) = run(&e, 40);
    let want = 0.0625 * 10f32.powf(-6.0 / 20.0);
    assert!(l.iter().all(|x| (x - want).abs() < 1e-5));
    assert_eq!(e.envelope_send(0, 0), None);
    assert_eq!(e.envelope_send(0, 1).unwrap().1, -6.0);
    // Without what it moves: nothing; the effect moved elsewhere: moved
    // there
    e.set_effects(1, vec![]).unwrap();
    run(&e, 4);
    assert_eq!(e.envelope_send(0, 1), None);
    e.set_effects(1, vec![gain(0.0), named(1, gain(0.0))]).unwrap();
    let (l, _, _) = run(&e, 60);
    assert!((l[59 * BLOCK] - want).abs() < 1e-5);
}

#[test]
fn a_moved_chain_rests_and_wakes_and_a_send_in_hold_does_not_rest() {
    // The voice's file is silent after its burst: its chain goes to rest
    // only once the movement is over, long after its silence began
    let dir = tmp_dir("routing-moves-rest");
    let paths = [dir.join("voice.wav"), dir.join("music.wav")];
    write_wav24(&paths[0], 1, 48000, 200_000, |_, n| {
        if !(1000..190_000).contains(&n) { 1 << 21 } else { 0 }
    });
    constant(&paths[1], 200_000);
    let mut m = moving(1, -6.0, 0.0);
    m.params[5] = 1000.0; // (a hold of 48000 frames)
    let g = Graph { tracks: vec![(vec![m], Some(0)), (vec![named(1, gain(0.0))], None)],
                    buses: vec![(vec![], None)], master: vec![] };
    let mut e = g.engine(&paths);
    e.set_mute(2, true).unwrap();
    let x = floats(&e, &dir.join("x.wav"), (0, 195_000));
    let low = 0.0625 * 10f32.powf(-6.0 / 20.0);
    for (at, want) in [(500, low), (49_000, low), (50_000, 0.0625), (180_000, 0.0625),
                       (190_100, low)] {
        assert!((x[at] - want).abs() < 1e-6, "frame {at}: {}", x[at]);
    }
    e.play().unwrap();
    let (l, _, _) = run(&e, 750);
    for i in FADED..190_100 {
        assert!(l[i + mixengine::dsp::LIMITER_LATENCY] == x[i], "frame {i}");
    }
}

#[test]
fn movements_are_the_same_on_one_thread_and_several_soloed_or_not() {
    // Tracks moved by tracks and by a bus, buses moved, a filter among
    // what is moved: played on one thread and on several, soloed (computed
    // one after the other) or not, exported
    let dir = tmp_dir("routing-moves-threads");
    let paths = timecoded(&dir, &[1, 2, 1, 2, 1], 200_000);
    let g = Graph {
        tracks: vec![
            (vec![delay(40), moving(11, -5.0, 3.0)], Some(0)),
            (vec![delay(500), named(11, gain(0.0)), moving(12, 1.0, 0.0)], Some(0)),
            (vec![named(12, EffectSpec::new("pan", &[50.0])), delay(70),
                  EffectSpec::new("highpass", &[60.0])], None),
            (vec![], Some(1)),
            (vec![delay(8), named(14, EffectSpec::new("lowpass", &[4000.0])), send(1, -3.0)], None),
        ],
        buses: vec![(vec![delay(33), moving_as(14, -2.0, 7.0, true)], None),
                    (vec![named(15, gain(-1.0))], None)],
        master: vec![named(16, gain(0.0))],
    };
    let mut g = g;
    g.tracks[2].0.push(moving(15, -8.0, 0.0));
    g.buses[1].0.push(moving(16, -2.0, 0.0));
    let engine = |helpers| {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_mix_threads(Some(helpers));
        e.set_effects(MASTER, g.master.clone()).unwrap();
        let specs: Vec<TrackSpec> = g.tracks.iter().zip(&paths).map(|((c, o), p)| {
            let mut s = TrackSpec::new(p);
            s.effects = c.clone();
            s.output = (*o).into();
            s
        }).collect();
        e.set_tracks_and_buses(&specs, g.buses.iter()
            .map(|(c, o)| BusSpec { effects: c.clone(), mute: false, output: (*o).into() })
            .collect()).unwrap();
        e
    };
    let (mut one, mut several) = (engine(0), engine(3));
    for e in [&mut one, &mut several] {
        e.play().unwrap();
    }
    same(&one, &several, 100, "playing");
    for e in [&mut one, &mut several] {
        e.seek(120_000).unwrap();
    }
    same(&one, &several, 60, "after a seek");
    // (a track soloed that is moved: as in the mix; probed at its end,
    // the same)
    for e in [&mut one, &mut several] {
        e.set_solo(Some(4)).unwrap();
        e.seek(50_000).unwrap();
    }
    same(&one, &several, 60, "soloed");
    let (a, b) = (rendered(&one, &dir.join("a.flac"), (0, 90_000)),
                  rendered(&several, &dir.join("b.flac"), (0, 90_000)));
    assert!(a == b);
    // Played as exported (from a start: a filter keeps the rounding of what
    // it played before a seek)
    let mut one = engine(0);
    one.play().unwrap();
    let (l, _, starts) = run(&one, 340);
    assert_eq!(starts[0], 0);
    let x = floats(&one, &dir.join("x.wav"), (0, 80_000));
    for i in FADED..80_000 {
        assert!(l[i + mixengine::dsp::LIMITER_LATENCY] == x[i], "exported: frame {i}");
    }
}

// ----------------------------------------------------------------------
// Sends to sidechain inputs
// ----------------------------------------------------------------------

/// An effect giving what it gets plus its sidechain input
fn listen(id: u64) -> EffectSpec {
    named(id, EffectSpec::new("listen", &[]))
}

#[test]
fn a_sidechain_input_gets_what_a_bus_would() {
    // Whatever delays the sound before and after the send and the effect it
    // goes to: what the effect adds of it is what a bus gets of the same
    // send, exported and played, in a track, a bus and the mix track; the
    // voice's file and the listener's are silent now and then, longer than
    // it takes a chain to rest
    let dir = tmp_dir("routing-sidechain");
    let paths = [dir.join("voice.wav"), dir.join("music.wav")];
    write_wav24(&paths[0], 2, 48000, 100_000, |c, n| {
        if n % 30_000 < 9_000 { (n % 2_003 * 400) as i32 + c as i32 * 90_000 } else { 0 }
    });
    write_wav24(&paths[1], 2, 48000, 100_000, |c, n| {
        if n % 40_000 < 11_000 { (n % 1_009 * 300) as i32 - c as i32 * 70_000 } else { 0 }
    });
    let to = || EffectSpec::sidechain_send(7, -6.0);
    let g = |voice: Vec<EffectSpec>, music: Vec<EffectSpec>, bus: Vec<EffectSpec>, master| Graph {
        tracks: vec![(voice, Some(0)), (music, Some(1))],
        buses: vec![(vec![], None), (bus, None)], master };
    // (the voice's own bus is muted)
    let (d, l) = (delay, listen);
    let cases = [
        ("a track", g(vec![d(700), to(), d(90)], vec![d(1200), l(7), d(333)], vec![], vec![])),
        ("a track, no delay", g(vec![to()], vec![l(7)], vec![], vec![])),
        ("a bus", g(vec![to(), d(500)], vec![d(31)], vec![d(100), l(7), d(45)], vec![])),
        ("the mix track", g(vec![d(20), to()], vec![], vec![], vec![d(300), l(7), d(80)])),
    ];
    let plain = g(vec![send(1, -6.0)], vec![], vec![], vec![]);
    let mut want = plain.engine(&paths);
    want.set_mute(2, true).unwrap();
    let whole = floats(&want, &dir.join("want.wav"), (0, 90_000));
    assert!(whole.iter().any(|&x| x > 0.03));
    for (what, graph) in cases {
        let mut e = graph.engine(&paths);
        e.set_mute(2, true).unwrap();
        let got = floats(&e, &dir.join("got.wav"), (0, 90_000));
        for (i, (a, b)) in got.iter().zip(&whole).enumerate() {
            assert!((a - b).abs() < 1e-6, "{what}: frame {i}: {a} {b}");
        }
        e.play().unwrap();
        let (l, _, _) = run(&e, 340);
        let late = mixengine::dsp::LIMITER_LATENCY;
        for i in FADED..85_000 {
            assert!(l[i + late] == got[i], "{what}: played: frame {i}");
        }
        // The voice muted: its send too
        e.set_mute(0, true).unwrap();
        let alone = floats(&e, &dir.join("alone.wav"), (0, 90_000));
        assert!(alone[12_000..29_000].iter().all(|&x| x == 0.0), "{what}: muted");
        e.stop().unwrap();
    }
}

#[test]
fn a_mono_listener_gets_both_sides_and_a_loop_is_refused() {
    let dir = tmp_dir("routing-sidechain-mono");
    let paths = [dir.join("voice.wav"), dir.join("music.wav")];
    write_wav24(&paths[0], 2, 48000, 20_000, |c, _| if c == 0 { 1 << 20 } else { 3 << 20 });
    write_wav24(&paths[1], 1, 48000, 20_000, |_, _| 0);
    let to = || EffectSpec::sidechain_send(7, 0.0);
    let g = Graph { tracks: vec![(vec![to()], Some(0)), (vec![listen(7)], None)],
                    buses: vec![(vec![], None)], master: vec![] };
    let mut e = g.engine(&paths);
    e.set_mute(2, true).unwrap();
    let x = floats(&e, &dir.join("x.wav"), (0, 10_000));
    assert!(x.iter().all(|&v| (v - 0.25).abs() < 1e-6));
    // Nothing to an effect that is not there; and none to itself
    e.set_effects(1, vec![]).unwrap();
    assert!(floats(&e, &dir.join("y.wav"), (0, 10_000)).iter().all(|&v| v == 0.0));
    assert!(e.set_effects(0, vec![listen(7), to()]).is_err());
    assert!(e.set_buses(vec![BusSpec { effects: vec![listen(8), EffectSpec::sidechain_send(8, 0.0)],
                                           mute: false, output: None.into() }]).is_err());
}

/// A random graph with sends and envelope sends: as `sending_graphs`, each
/// envelope send moving a gain put anywhere in another chain (or the mix
/// track's), the times short; or a send to a sidechain input there (an
/// uneven `ahead`)
fn moving_graphs() -> impl Strategy<Value = Graph> {
    (sending_graphs(),
     prop::collection::vec((any::<u8>(), any::<u8>(), any::<u8>(), any::<u8>(), -40i32..60), 1..5))
        .prop_map(|(mut g, moves)| {
            let nodes = g.tracks.len() + g.buses.len();
            for (i, (node, at, to, to_at, ahead)) in moves.into_iter().enumerate() {
                fn chain(g: &mut Graph, node: usize) -> &mut Vec<EffectSpec> {
                    let t = g.tracks.len();
                    if node < t { return &mut g.tracks[node].0; }
                    if node < t + g.buses.len() { return &mut g.buses[node - t].0; }
                    &mut g.master
                }
                let id = i as u64 + 1;
                let to = chain(&mut g, to as usize % (nodes + 1));
                let sidechain = ahead % 2 != 0;
                let moved = if sidechain { listen(id) } else { named(id, gain(0.0)) };
                to.insert(to_at as usize % (to.len() + 1), moved);
                let from = chain(&mut g, node as usize % nodes);
                let send = if sidechain { EffectSpec::sidechain_send(id, -7.0) }
                           else { moving(id, -7.0, ahead as f32) };
                from.insert(at as usize % (from.len() + 1), send);
            }
            // (no limiter: it would hear the start, before anything is
            // moved, and remember it as it releases)
            let mut limiter = EffectSpec::new("limiter", &[]);
            limiter.enabled = false;
            g.master.push(limiter);
            g
        })
}

proptest! {
    #![proptest_config(ProptestConfig { cases: 48, ..ProptestConfig::default() })]

    #[test]
    fn random_graphs_with_envelope_sends_move_on_the_frame(g in moving_graphs()) {
        // As the graph without its delays, playing, after a seek and
        // exported (one that moves or feeds itself is refused: skipped).
        // (Playing starts after the project's start, the mix track's
        // latency on: the envelopes begin at 0 there, some frames earlier
        // or later with the pre-roll's length, and agree once each has gone
        // down in turn)
        let caught_up = FADED + 5 * 800;
        let dir = tmp_dir("routing-random-moves");
        let paths = timecoded(&dir, &[1, 2, 1, 2], 120_000);
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        let specs: Vec<TrackSpec> = g.tracks.iter().zip(&paths).map(|((c, o), p)| {
            let mut s = TrackSpec::new(p);
            s.effects = c.clone();
            s.output = (*o).into();
            s
        }).collect();
        prop_assume!(e.set_tracks_and_buses(&specs, g.buses.iter()
            .map(|(c, o)| BusSpec { effects: c.clone(), mute: false, output: (*o).into() })
            .collect()).is_ok());
        let (mut delayed, mut plain) = (g.engine(&paths), g.without_delays().engine(&paths));
        for x in [&mut plain, &mut delayed] {
            x.play().unwrap();
        }
        same_from(&plain, &delayed, caught_up, 60, "playing");
        for x in [&mut plain, &mut delayed] {
            x.seek(60_000).unwrap();
        }
        same_from(&plain, &delayed, caught_up, 60, "after a seek");
        let range = (0, 40_000);
        prop_assert!(exported(&plain, &dir.join("plain.flac"), range)
                         == exported(&delayed, &dir.join("delayed.flac"), range),
                     "exported: not the same");
    }
}

// ----------------------------------------------------------------------
// Oscillators
// ----------------------------------------------------------------------

#[test]
fn an_oscillator_at_the_head_of_a_bus_nothing_goes_to_is_heard() {
    // The same frames wherever the playback starts, and exported; behind a
    // latency, those of the timeline it has without
    let dir = tmp_dir("routing-oscillator");
    let paths = [dir.join("0.wav")];
    write_wav24(&paths[0], 1, 48000, 800_000, |_, _| 0);
    let tone = || EffectSpec::new("oscillator", &[1.0, 331.7, 0.0, -12.0]);
    let engine = |bus: Vec<EffectSpec>| Graph { tracks: vec![(vec![], None)],
                                                buses: vec![(bus, None)], master: vec![] }
        .engine(&paths);
    let mut e = engine(vec![tone()]);
    // (long enough for a chain given silence to rest)
    let x = floats(&e, &dir.join("x.wav"), (0, 700_000));
    assert!(x[690_000..].iter().any(|v| v.abs() > 0.2));
    let late = engine(vec![delay(777), tone(), delay(1234)]);
    assert!(floats(&late, &dir.join("y.wav"), (0, 100_000)) == x[..100_000]);
    let part = floats(&e, &dir.join("z.wav"), (54_321, 100_000));
    assert!(part == x[54_321..100_000]);
    e.play().unwrap();
    run(&e, 60);
    e.seek(200_000).unwrap();
    run(&e, 1);
    let (l, _, starts) = run(&e, 100);
    let from = starts[0] as usize;
    assert!(from >= 200_000);
    let want = &x[from - mixengine::dsp::LIMITER_LATENCY..];
    for (i, (a, b)) in l.iter().zip(want).enumerate().skip(FADED) {
        assert!(a == b, "frame {i}: {a} {b}");
    }
}

#[test]
fn a_bus_with_an_oscillator_plays_without_any_track() {
    // No file, so no end: it plays until stopped, or until the oscillator
    // goes; a bus that makes no sound ends at once
    let engine = |bus: Vec<EffectSpec>| Graph { tracks: vec![], buses: vec![(bus, None)],
                                                master: vec![] }.engine(&[]);
    let tone = || EffectSpec::new("oscillator", &[0.0, 440.0, 0.0, -12.0]);
    let mut e = engine(vec![tone()]);
    e.play().unwrap();
    let (l, _, _) = run(&e, 200);
    assert!(l[l.len() - 1000..].iter().any(|v| v.abs() > 0.2));
    assert!(e.state().playing && !e.state().ended);
    e.set_effects(0, vec![]).unwrap();
    run(&e, 10);
    assert!(!e.state().playing && e.state().ended);
    let mut e = engine(vec![]);
    e.play().unwrap();
    run(&e, 10);
    assert!(!e.state().playing && e.state().ended);
}

#[test]
fn an_oscillators_pitch_is_moved_by_a_sound() {
    // An octave up while the voice is there: twice the periods
    let dir = tmp_dir("routing-oscillator-moved");
    let paths = [dir.join("voice.wav")];
    bursts(&paths[0], 200_000, 50_000, 100_000, 48_000);
    let mut up = moving_as(3, 1.0, 0.0, true);
    up.moves[0].param = 1;
    let g = Graph { tracks: vec![(vec![up], Some(0))],
                    buses: vec![(vec![], None),
                                (vec![named(3, EffectSpec::new("oscillator", &[0.0, 500.0, 0.0, -6.0]))], None)],
                    master: vec![] };
    let mut e = g.engine(&paths);
    e.set_mute(1, true).unwrap();
    let x = floats(&e, &dir.join("x.wav"), (0, 200_000));
    let periods = |from: usize| x[from..from + 24_000].windows(2)
        .filter(|w| w[0] < 0.0 && w[1] >= 0.0).count();
    let got = [10_000, 60_000, 120_000].map(periods);
    assert!([250usize, 500, 250].iter().zip(got).all(|(w, g)| g.abs_diff(*w) <= 1), "{got:?}");
}

#[test]
fn a_slow_oscillator_moves_a_gain_with_its_wave() {
    // A tremolo: the constant's level goes up and down with a sine of 4 Hz
    // in a bus that goes nowhere, on the frame, played and exported, from
    // anywhere and whatever delays the sound
    let dir = tmp_dir("routing-tremolo");
    let paths = [dir.join("0.wav")];
    constant(&paths[0], 150_000);
    let mut send = moving(7, -6.0, 0.0);
    send.params[3] = -20.0;
    send.params[0] = 1.0;
    let bus = BusSpec {
        effects: vec![EffectSpec::new("oscillator", &[0.0, 4.0, 0.0, -20.0]), delay(300), send],
        mute: false, output: Output::Nowhere };
    let g = Graph { tracks: vec![(vec![delay(500), named(7, gain(0.0)), delay(90)], None)],
                    buses: vec![(vec![], None)], master: vec![] };
    let mut e = g.engine(&paths);
    e.set_buses(vec![bus]).unwrap();
    let x = floats(&e, &dir.join("x.wav"), (0, 100_000));
    for (i, &v) in x.iter().enumerate() {
        let wave = (std::f64::consts::TAU * 4.0 * i as f64 / 48000.0).sin() as f32;
        let want = 0.0625 * 10f32.powf(-6.0 * wave / 20.0);
        assert!((v - want).abs() < 1e-5, "frame {i}: {v} {want}");
    }
    assert!(floats(&e, &dir.join("y.wav"), (31_000, 100_000)) == x[31_000..]);
    e.play().unwrap();
    let (l, _, _) = run(&e, 300);
    for (i, (a, b)) in l[mixengine::dsp::LIMITER_LATENCY..].iter().zip(&x).enumerate().skip(FADED) {
        assert!(a == b, "played: frame {i}: {a} {b}");
    }
}

#[test]
fn an_envelope_send_moves_an_effect_after_it_in_its_chain() {
    // As the same sound would from another track: on a track, on a bus and
    // on the mix track, with a latency between, earlier and later, played
    // and exported, from anywhere, and beside a movement from elsewhere
    let dir = tmp_dir("routing-within");
    let paths = [dir.join("a.wav"), dir.join("b.wav")];
    for p in &paths {
        bursts(p, 200_000, 20_000, 30_000, 10_000);
    }
    let after = || vec![delay(300), named(5, gain(-1.0)), delay(70)];
    for ahead in [0.0, 3.0, -4.0] {
        let from = || EffectSpec { id: 77, ..moving(5, -6.0, ahead) };
        // (ahead of its own sound, it cannot be: as at 0)
        let elsewhere = || EffectSpec { id: 77, ..moving(5, -6.0, ahead.min(0.0)) };
        for both in [false, true] {
            let first = if both { vec![moving(5, 2.0, 0.0)] } else { vec![] };
            let apart = Graph { tracks: vec![([&first[..], &[elsewhere()]].concat(), Some(0)), (after(), None)],
                                buses: vec![(vec![], None)], master: vec![] };
            let mut e = apart.engine(&paths);
            e.set_mute(2, true).unwrap();
            let want = floats(&e, &dir.join("w.wav"), (0, 100_000));
            let late = floats(&e, &dir.join("w.wav"), (25_000, 100_000));
            assert!(want[25_000] != 0.0);
            for place in 0..3 {
                let at = |k: usize| if place == k { [vec![from()], after()].concat() } else { vec![] };
                let g = Graph { tracks: vec![(first.clone(), Some(0)), (at(0), Some(1))],
                                buses: vec![(vec![], None), (at(1), None)], master: at(2) };
                let mut e = g.engine(&paths);
                e.set_mute(2, true).unwrap();
                let what = format!("{ahead} {both} {place}");
                assert!(floats(&e, &dir.join("x.wav"), (0, 100_000)) == want, "{what}");
                let x = floats(&e, &dir.join("x.wav"), (25_000, 100_000));
                // (started in a burst, one that comes later begins elsewhere)
                let skip = if ahead < 0.0 { 1000 } else { 0 };
                assert!(x[skip..] == late[skip..], "{what}");
                let node = [1, 3, mixengine::mixer::MASTER][place];
                e.play().unwrap();
                let (l, _, _) = run(&e, 200);
                for (i, (a, b)) in l[mixengine::dsp::LIMITER_LATENCY..].iter().zip(&want).enumerate().skip(FADED) {
                    assert!((a - b).abs() < 1e-7, "{what}, played: frame {i}: {a} {b}");
                }
                assert!(e.envelope_send(node, 0).unwrap().0 > 0.2, "{what}");
                // Its chain made anew while it plays: it goes on
                let chain = [vec![from()], after(), vec![gain(0.0)]].concat();
                e.set_effects(node, chain).unwrap();
                assert!(e.envelope_send(node, 0).is_some());
                run(&e, 5);
            }
        }
    }
}

#[test]
fn an_oscillator_moves_the_pitch_of_the_next_one() {
    // In one chain, as from a bus of its own: at every frame, so that one
    // at an audible pitch makes a new tone of the other
    let dir = tmp_dir("routing-fm");
    let osc = |freq: f32| EffectSpec::new("oscillator", &[0.0, freq, 0.0, -30.0]);
    let mut fm = moving_as(9, 0.5, 0.0, true);
    (fm.params[0], fm.moves[0].param) = (1.0, 1);
    let bus = |effects| BusSpec { effects, mute: false, output: Output::Master };
    let mut e = Graph { tracks: vec![], buses: vec![(vec![], None)], master: vec![] }.engine(&[]);
    let mut give = |buses| {
        e.set_buses(buses).unwrap();
        floats(&e, &dir.join("x.wav"), (0, 50_000))
    };
    let one = give(vec![bus(vec![osc(300.0), fm.clone(), named(9, osc(440.0))])]);
    let two = give(vec![bus(vec![osc(300.0), fm]), bus(vec![named(9, osc(440.0))])]);
    let still = give(vec![bus(vec![osc(300.0)]), bus(vec![named(9, osc(440.0))])]);
    let apart = |a: &[f32], b: &[f32]| a.iter().zip(b).map(|(a, b)| (a - b).abs()).fold(0.0, f32::max);
    assert!(apart(&one, &two) < 1e-6, "{}", apart(&one, &two));
    assert!(apart(&one, &still) > 0.02);
}

#[test]
fn a_chain_waits_for_a_late_movement_within_it_before_it_rests() {
    // A movement 500 ms after the sound, on an oscillator's level: heard
    // after the sound is over, and the chain at rest is what it would be
    let dir = tmp_dir("routing-within-rest");
    let paths = [dir.join("a.wav")];
    bursts(&paths[0], 200_000, 1_000, 200_000, 2_000);
    let g = |tail| Graph { tracks: vec![([vec![EffectSpec { id: 77, ..moving(5, 60.0, -500.0) },
                                              named(5, gain(-60.0))], tail].concat(), None)],
                           buses: vec![], master: vec![] };
    let x = floats(&g(vec![]).engine(&paths), &dir.join("x.wav"), (0, 100_000));
    // (never at rest: an oscillator, silent)
    let quiet = EffectSpec { on: 0.0, ..EffectSpec::new("oscillator", &[0.0, 440.0, 0.0, -60.0]) };
    let y = floats(&g(vec![quiet]).engine(&paths), &dir.join("y.wav"), (0, 100_000));
    assert!(x == y);
}

// ----------------------------------------------------------------------
// Found by review
// ----------------------------------------------------------------------

#[test]
fn a_centered_pan_is_moved_on_a_mono_track_too() {
    // Its pan at the middle keeps a mono track mono, but not moved: on a
    // track, on a bus of mono tracks, on the mix track; set at once or
    // while there; played as exported.  Mono again once not moved.
    let dir = tmp_dir("routing-pan-moved");
    let paths = [dir.join("a.wav"), dir.join("b.wav")];
    constant(&paths[0], 90_000);
    constant(&paths[1], 90_000);
    let mut to_right = moving(1, 40.0, 0.0);
    (to_right.moves[0].min, to_right.moves[0].max) = (0.0, 100.0);
    let pan = || vec![named(1, EffectSpec::new("pan", &[50.0]))];
    for place in 0..3 {
        for later in [false, true] {
            let at = |k: usize| if place == k { pan() } else { vec![] };
            let sender = if later { vec![] } else { vec![to_right.clone()] };
            let g = Graph { tracks: vec![(sender, Some(0)), (at(0), Some(1))],
                            buses: vec![(vec![], None), (at(1), None)], master: at(2) };
            let mut e = g.engine(&paths);
            e.set_mute(2, true).unwrap();
            let sides = |e: &Engine| {
                let x = dir.join("x.wav");
                let r = e.file_job(Some((0, 60_000))).unwrap()
                    .run_as(&x, &float_wav(), &mut |_| true).unwrap().unwrap();
                let (l, rr) = read_wav(&x);
                (r.channels, l[40_000], rr[40_000])
            };
            e.play().unwrap();
            if later {
                run(&e, 50);
                assert_eq!(sides(&e).0, 1);
                e.set_effects(0, vec![to_right.clone()]).unwrap();
            }
            let (ch, l, r) = sides(&e);
            assert!(ch == 2 && l < 0.5 * r, "{place} {later}: {ch} channels, {l} {r}");
            let (pl, pr, _) = run(&e, 100);
            assert_eq!((pl[25_000], pr[25_000]), (l, r), "{place} {later}");
            e.set_effects(0, vec![]).unwrap();
            assert_eq!(sides(&e).0, 1, "{place} {later}");
        }
    }
}

#[test]
fn a_change_of_routing_leaves_the_delayed_sound_of_others_as_it_is() {
    // A track that sends to a bus of 4000 frames of latency waits as long
    // for it: heard without a hole when a first envelope send is put
    // elsewhere, and taken away, and when buses are more deeply nested
    let dir = tmp_dir("routing-carried");
    let paths = [dir.join("a.wav"), dir.join("b.wav"), dir.join("c.wav")];
    for p in &paths {
        constant(p, 600_000);
    }
    let g = Graph { tracks: vec![(vec![send(0, -200.0)], None), (vec![gain(-200.0)], Some(1)),
                                 (vec![named(1, gain(-200.0))], None)],
                    buses: vec![(vec![delay(4000)], None), (vec![], Some(2)), (vec![], Some(3)),
                                (vec![gain(-200.0)], None)],
                    master: vec![] };
    let mut e = g.engine(&paths);
    e.play().unwrap();
    run(&e, 100);
    let whole = |e: &Engine, what: &str| {
        let (l, _, _) = run(e, 60);
        assert!(l.iter().all(|&v| (v - 0.0625).abs() < 1e-4), "{what}: {:?}",
                l.iter().position(|&v| (v - 0.0625).abs() >= 1e-4));
    };
    whole(&e, "before");
    e.set_effects(4, vec![moving(1, -6.0, 50.0)]).unwrap();
    whole(&e, "an envelope send");
    e.set_effects(4, vec![]).unwrap();
    whole(&e, "none");
    // (the first bus nested or not: the longest way through the graph)
    for out in [None, Some(2), None] {
        e.set_output(4, out.into()).unwrap();
        whole(&e, &format!("bus to {out:?}"));
    }
}

#[test]
fn a_muted_envelope_send_reads_as_moving_nothing() {
    let dir = tmp_dir("routing-muted-reading");
    let paths = [dir.join("a.wav"), dir.join("b.wav")];
    constant(&paths[0], 90_000);
    constant(&paths[1], 90_000);
    let g = Graph { tracks: vec![(vec![moving(1, -6.0, 0.0)], None),
                                 (vec![named(1, gain(0.0))], None)],
                    buses: vec![], master: vec![] };
    let mut e = g.engine(&paths);
    e.play().unwrap();
    for (mute, by) in [(false, -6.0), (true, 0.0), (false, -6.0)] {
        e.set_mute(0, mute).unwrap();
        run(&e, 50);
        assert_eq!(e.envelope_send(0, 0).unwrap().1, by, "{mute}");
    }
}

#[test]
fn the_pieces_of_a_track_move_together() {
    // Two pieces, the second going on where the first ends, each with the
    // same envelope send: held after the first, the movement is not twice as
    // large, played or exported.  Following the wave they do add up.
    let dir = tmp_dir("routing-together");
    let paths = [dir.join("1.wav"), dir.join("2.wav"), dir.join("music.wav")];
    write_wav24(&paths[0], 1, 48000, 200_000, |_, n| if n < 100_000 { 1 << 19 } else { 0 });
    write_wav24(&paths[1], 1, 48000, 200_000, |_, n| if n >= 100_000 { 1 << 19 } else { 0 });
    constant(&paths[2], 200_000);
    for (together, follows, most) in [(9, 0.0, -6.0), (0, 0.0, -12.0), (9, 1.0, -12.0)] {
        let mut send = moving(1, -6.0, 0.0);
        send.params[5] = 1000.0;
        send.params[0] = follows;
        send.moves[0].together = together;
        let other = named(1002, send.clone());
        let g = Graph { tracks: vec![(vec![send], Some(0)), (vec![other], Some(0)),
                                     (vec![named(1, gain(0.0))], None)],
                        buses: vec![(vec![], None)], master: vec![] };
        // (following the wave: both sounding at once)
        let files = if follows > 0.0 { [&paths[2], &paths[2], &paths[2]] }
                    else { [&paths[0], &paths[1], &paths[2]] }.map(|p| p.clone());
        let mut e = g.engine(&files);
        e.set_mute(3, true).unwrap();
        let x = floats(&e, &dir.join("x.wav"), (0, 150_000));
        let least = x[2000..].iter().fold(1f32, |m, &v| m.min(v));
        assert!((least - 0.0625 * 10f32.powf(most / 20.0)).abs() < 1e-4, "{most}: {least}");
        if together != 0 && follows == 0.0 {
            // (no gap either as one takes over)
            assert!(x[2000..].iter().all(|v| (v - least).abs() < 1e-5));
        }
        e.play().unwrap();
        let (l, _, _) = run(&e, 550);
        for (i, (a, b)) in l[mixengine::dsp::LIMITER_LATENCY..].iter().zip(&x).enumerate()
            .skip(FADED) {
            assert!(a == b, "played: frame {i}: {a} {b}");
        }
    }
}

#[test]
fn a_seek_while_playing_begins_unmoved_everywhere() {
    // An envelope send moving an effect after it, on a track, a bus and the
    // master mix, held by its long release: from a sound to a soft passage
    // (below its Low), as from there with nothing before
    let dir = tmp_dir("routing-seek-unmoved");
    let paths = [dir.join("a.wav")];
    write_wav24(&paths[0], 1, 48000, 400_000, |_, n| if n < 48_000 { 1 << 21 } else { 1 << 14 });
    let mut send = moving(5, -12.0, 0.0);
    (send.params[5], send.params[6]) = (5000.0, 5000.0);
    for (place, what) in ["track", "bus", "master mix"].into_iter().enumerate() {
        let at = |k: usize| if place == k { vec![send.clone(), named(5, gain(0.0))] } else { vec![] };
        let graph = Graph { tracks: vec![(at(0), Some(0))], buses: vec![(at(1), None)], master: at(2) };
        let mut e = graph.engine(&paths);
        e.play().unwrap();
        run(&e, 200);
        e.seek(100_000).unwrap();
        let (l, _, _) = run(&e, 60);
        let x = floats(&e, &dir.join("x.wav"), (100_000, 110_000));
        let (played, exported) = (l[l.len() - 1], x[5_000]);
        assert!((played - exported).abs() < 1e-6, "{what} differs: {played} {exported}");
    }
}

#[test]
fn a_seek_leaves_the_end_of_the_master_mix_moved() {
    // A steady sound lowered 12 dB by an envelope send on the master mix,
    // with a latency there: what it still holds at a seek stays lowered,
    // and what follows is as an export from there
    let dir = tmp_dir("routing-seek-tail");
    let paths = [dir.join("a.wav")];
    write_wav24(&paths[0], 1, 48000, 400_000, |_, _| 1 << 21);
    for ahead in [0.0, -20.0] {
        for order in [[0usize, 1, 2], [1, 0, 2]] {
            let mut send = moving(5, -12.0, ahead);
            (send.params[4], send.params[5], send.params[6]) = (10.0, 50.0, 200.0);
            let all = [send, delay(2000), named(5, gain(0.0))];
            let master = order.iter().map(|&i| all[i].clone()).collect();
            let graph = Graph { tracks: vec![(vec![], None)], buses: vec![], master };
            let mut e = graph.engine(&paths);
            e.play().unwrap();
            let (l, _, _) = run(&e, 300);
            let steady = l[l.len() - 1].abs();
            e.seek(200_000).unwrap();
            let (l, _, _) = run(&e, 60);
            // (the 2000 frames held, and the block that fades out)
            let tail = l[..2000].iter().fold(0f32, |m, v| m.max(v.abs()));
            assert!(tail < 1.05 * steady, "ahead {ahead}, {order:?}: {tail} for {steady}");
            // The movement begins again after it: up, then down to `steady`
            let after = l[2000..].iter().fold(0f32, |m, v| m.max(v.abs()));
            assert!(after > 1.5 * steady, "ahead {ahead}, {order:?}: {after} for {steady}");
            assert!((l[l.len() - 1].abs() - steady).abs() < 1e-4 * steady);
        }
    }
}
