// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Export: FLAC output identical to playback, cancellation; WAV, MP3,
//! 16 bits and dither

mod common;

use std::process::Command as Cmd;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};

use common::{tmp_dir, write_wav24};
use mixengine::cache::{Cache, Decoders, Layout, PAGE};
use mixengine::dsp::LIMITER_LATENCY;
use mixengine::effects::{self, Chain, EffectSpec};
use mixengine::envelope::Envelope;
use mixengine::encode::{Encoding, ExportFormat, Mp3Mode};
use mixengine::engine::{Engine, Output, TrackSpec};
use mixengine::export::{ExportBus, ExportTrack, export, export_as, export_routed};
use mixengine::mixer::{BLOCK, Command, MASTER, Mixer, Status};
use mixengine::queue;
use mixengine::source::synth::SynthSource;
use mixengine::source::{self, OffsetSource, Source};

fn a(_c: usize, n: u64) -> f32 {
    ((n as f32) * 0.01).sin() * 0.4
}
fn b(c: usize, n: u64) -> f32 {
    ((n as f32) * (0.003 + c as f32 * 0.001)).sin() * 0.5
}
fn loud(_c: usize, n: u64) -> f32 {
    // Bursts that drive the limiter
    if (20_000..21_000).contains(&n) { ((n as f32) * 0.2).sin() * 1.5 } else { 0.0 }
}

const FRAMES: u64 = 3 * PAGE as u64 + 777;
/// A synthetic track: its channels, its samples (channel, frame)
type Synth = (usize, fn(usize, u64) -> f32);
const FNS: [Synth; 3] = [(1, a), (2, b), (1, loud)];
const GAIN_DB: [f32; 3] = [-3.0, 1.5, 0.0];
const PAN: [f32; 3] = [30.0, 50.0, 80.0];

/// Gain and pan per track; track 1's gain follows an envelope with a
/// ramp and a step, after a delay (a lookahead plugin: the track reads
/// ahead), track 0 goes through a highpass and a LADSPA plugin
fn effects(t: usize) -> Vec<EffectSpec> {
    let mut gain = EffectSpec::new("gain", &[GAIN_DB[t]]);
    if t == 1 {
        gain.envelopes = vec![Envelope::new(vec![(5000, 0.0), (15000, -12.0), (30000, -12.0),
                                                 (30000, 3.0)])];
    }
    let mut v = vec![gain, EffectSpec::new("pan", &[PAN[t]])];
    if t == 1 {
        v.insert(0, EffectSpec::new("delay", &[150.0]));
    }
    if t == 0 {
        v.insert(0, EffectSpec::new("highpass", &[150.0]));
        let mut lim = EffectSpec::new("ladspa:hardLimiter", &[-3.0, 1.0, 0.0]);
        lim.envelopes = vec![Envelope::new(vec![(0, 0.0), (40000, -20.0)])];
        v.push(lim);
    }
    v
}

/// The mix track: a highpass, its gain automated, a pan, and the limiter,
/// which keeps 1 dB below full scale
fn master() -> Vec<EffectSpec> {
    let mut gain = EffectSpec::new("gain", &[2.0]);
    gain.envelopes = vec![Envelope::new(vec![(10000, 2.0), (25000, -4.0)])];
    vec![EffectSpec::new("highpass", &[80.0]), gain, EffectSpec::new("pan", &[45.0]),
         EffectSpec::new("limiter", &[-1.0, 30.0])]
}

fn sources() -> Vec<Box<dyn Source>> {
    FNS.iter().map(|&(c, f)| Box::new(SynthSource::new(c, 48000, FRAMES, f)) as Box<dyn Source>)
        .collect()
}

/// What playback produces, from frame 0
fn playback() -> (Vec<f32>, Vec<f32>) {
    let layout = Layout::new(FNS.iter().map(|f| f.0).collect(), FRAMES);
    let cache = Arc::new(Cache::new(layout, 64 << 20));
    let playhead = Arc::new(AtomicU64::new(0));
    let dec = Decoders::new(cache.clone(), sources(), 10 * PAGE as u64, playhead.clone());
    dec.run_all();
    let (mut tx, rx) = queue::channel(64);
    let (gtx, _grx) = queue::channel(64);
    let chains = FNS.iter().enumerate()
        .map(|(t, f)| Chain::new(&effects(t), f.0, 48000)).collect();
    let mut mixer = Mixer::new(cache, rx, gtx, Arc::new(Status::new(3)), playhead, 48000,
                               Some(chains));
    tx.push(Command::Chain(MASTER, Box::new(Chain::new(&master(), 2, 48000))));
    tx.push(Command::Limiter(effects::limiter_config(&master())));
    tx.push(Command::Play);
    let (mut l, mut r) = (vec![0f32; FRAMES as usize + 2048], vec![0f32; FRAMES as usize + 2048]);
    for (cl, cr) in l.chunks_mut(BLOCK).zip(r.chunks_mut(BLOCK)) {
        mixer.process(cl, cr);
    }
    // Remove the limiter's delay
    l.drain(..LIMITER_LATENCY);
    r.drain(..LIMITER_LATENCY);
    (l, r)
}

fn export_tracks() -> Vec<ExportTrack> {
    sources().into_iter().enumerate().map(|(t, s)| ExportTrack {
        source: s, effects: effects(t), mute: false, output: None.into(),
    }).collect()
}

/// A file's two sides (a mono one's: the same twice)
fn read_flac(path: &std::path::Path) -> (Vec<f32>, Vec<f32>) {
    let mut s = source::open(path).unwrap();
    let n = s.frames() as usize;
    if s.channels() == 1 {
        let mut m = vec![0f32; n];
        assert_eq!(s.read(&mut [&mut m[..]]).unwrap(), n);
        return (m.clone(), m);
    }
    let (mut l, mut r) = (vec![0f32; n], vec![0f32; n]);
    assert_eq!(s.read(&mut [&mut l[..], &mut r[..]]).unwrap(), n);
    (l, r)
}

fn q24(v: f32) -> f32 {
    ((v * 8388608.0).round().clamp(-8388608.0, 8388607.0)) / 8388608.0
}

#[test]
fn export_is_identical_to_playback() {
    let dir = tmp_dir("export_identical");
    let out = dir.join("mix.flac");
    let mut calls = 0;
    let done = export(export_tracks(), &master(), 48000, 0, FRAMES, &out, 2, &mut |_| {
        calls += 1;
        true
    }).unwrap();
    assert!(done.is_some_and(|r| r.clipped == 0) && calls > 0);
    assert!(!dir.join("mix.part.flac").exists());
    let (el, er) = read_flac(&out);
    assert_eq!(el.len() as u64, FRAMES);
    let (pl, pr) = playback();
    // Playback fades in over its first block; the rest must be identical
    for i in BLOCK..FRAMES as usize {
        assert_eq!(el[i], q24(pl[i]), "left {i}");
        assert_eq!(er[i], q24(pr[i]), "right {i}");
    }
    // The limiter kept the bursts below its ceiling (-1 dB), which they
    // reached
    let ceiling = 10f32.powf(-1.0 / 20.0);
    let peak = el.iter().chain(&er).fold(0f32, |m, v| m.max(v.abs()));
    assert!(peak <= ceiling + 1e-6 && peak > ceiling - 0.01, "peak {peak}");
    // The flac tool agrees the file is valid
    assert!(Cmd::new("flac").args(["-s", "-t"]).arg(&out).status().unwrap().success());
}

#[test]
fn export_range() {
    let dir = tmp_dir("export_range");
    let out = dir.join("part.flac");
    let (s, e) = (10_000u64, 30_000u64);
    assert!(export(export_tracks(), &[], 48000, s, e, &out, 3, &mut |_| true).unwrap().is_some());
    let (el, _) = read_flac(&out);
    assert_eq!(el.len() as u64, e - s);
    let (full, _) = {
        let full = dir.join("full.flac");
        export(export_tracks(), &[], 48000, 0, FRAMES, &full, 1, &mut |_| true).unwrap();
        read_flac(&full)
    };
    // The same part of the mix, once the effects' state (filters) has
    // settled: a range export starts them afresh
    for i in 3000..8000 {
        assert!((el[i] - full[s as usize + i]).abs() < 1e-5, "at {i}");
    }
}

#[test]
fn cancelled_export_keeps_the_previous_file() {
    let dir = tmp_dir("export_cancel");
    let out = dir.join("mix.flac");
    std::fs::write(&out, b"previous export").unwrap();
    let done = export(export_tracks(), &[], 48000, 0, FRAMES, &out, 2, &mut |f| f < 0.3).unwrap();
    assert!(done.is_none());
    assert_eq!(std::fs::read(&out).unwrap(), b"previous export");
    assert!(!dir.join("mix.part.flac").exists());
}

#[test]
fn frames_beyond_full_scale_are_counted() {
    let dir = tmp_dir("export_clip");
    let mut w = mixengine::export::FlacWriter::create(&dir.join("c.flac"), 48000, 4).unwrap();
    // Full scale itself is not a clip; beyond it on either side is
    assert_eq!(w.write(&[1.0, 1.5, 0.0, -2.0], &[-1.0, 0.0, 1.01, 0.0]).unwrap(), 3);
    w.finish().unwrap();
}

/// What ffmpeg's ebur128 filter reads in a file: (integrated loudness,
/// true peak), or None without ffmpeg
fn ffmpeg_ebur128(path: &std::path::Path) -> Option<(f64, f64)> {
    let out = Cmd::new("ffmpeg").args(["-nostats", "-hide_banner", "-i"]).arg(path)
        .args(["-af", "ebur128=peak=true", "-f", "null", "-"]).output().ok()?;
    let text = String::from_utf8_lossy(&out.stderr);
    // The summary at the end: "I: -23.0 LUFS" and "Peak: -0.5 dBFS"
    let summary = &text[text.rfind("Summary:")?..];
    let value = |key: &str| -> Option<f64> {
        let at = summary.find(key)? + key.len();
        summary[at..].split_whitespace().next()?.parse().ok()
    };
    Some((value("I:")?, value("Peak:")?))
}

#[test]
fn the_export_measures_its_loudness_as_ffmpeg_does() {
    let dir = tmp_dir("export_loudness");
    let out = dir.join("mix.flac");
    let report = export(export_tracks(), &master(), 48000, 0, FRAMES, &out, 2, &mut |_| true)
        .unwrap().unwrap();
    let l = report.loudness;
    let (lufs, tp) = (l.integrated.unwrap(), l.true_peak.unwrap());
    // Our own expectations: the limiter's ceiling is -1 dB
    assert!(l.sample_peak.unwrap() <= -0.99 && tp >= l.sample_peak.unwrap(), "{l:?}");
    let Some((f_lufs, f_tp)) = ffmpeg_ebur128(&out) else {
        println!("skipped the comparison: no ffmpeg");
        return;
    };
    println!("ours: {lufs:.2} LUFS, {tp:.2} dBTP; ffmpeg: {f_lufs} LUFS, {f_tp} dBTP");
    assert!((lufs - f_lufs).abs() <= 0.1, "loudness {lufs} vs ffmpeg {f_lufs}");
    assert!((tp - f_tp).abs() <= 0.2, "true peak {tp} vs ffmpeg {f_tp}");
}

#[test]
fn the_mix_tracks_latency_is_compensated_in_the_export() {
    // A pure delay on the mix track (as a lookahead plugin): the file is
    // the same as without it (also longer than a chunk)
    let dir = tmp_dir("export_latency");
    let plain = dir.join("plain.flac");
    export(export_tracks(), &master(), 48000, 0, FRAMES, &plain, 2, &mut |_| true).unwrap();
    let (pl, pr) = read_flac(&plain);
    for delay in [300.0, 70000.0] {
        let mut delayed = master();
        delayed.insert(1, EffectSpec::new("delay", &[delay]));
        let out = dir.join("delayed.flac");
        export(export_tracks(), &delayed, 48000, 0, FRAMES, &out, 2, &mut |_| true).unwrap();
        let (l, r) = read_flac(&out);
        assert_eq!(l.len(), pl.len());
        let delay = (delay as usize).min(mixengine::effects::DELAY_MAX);
        if delay < FRAMES as usize {
            assert!(l == pl && r == pr, "delay {delay}: not the same");
        }
    }
}

#[test]
fn the_file_does_not_depend_on_how_tracks_are_shared_out() {
    // More tracks than workers, of unequal costs (track 0's effects), over
    // several chunks, with a mix track that has a latency: one worker,
    // three, or one per track give the same mix
    let dir = tmp_dir("export_workers");
    let frames = 200_000u64;
    let tracks = || -> Vec<ExportTrack> {
        (0..9).map(|i| {
            let (c, f) = FNS[i % FNS.len()];
            ExportTrack { source: Box::new(SynthSource::new(c, 48000, frames, f)),
                          effects: effects(i % FNS.len()), mute: i == 4, output: None.into() }
        }).collect()
    };
    let mut delayed = master();
    delayed.insert(1, EffectSpec::new("delay", &[300.0]));
    let mut first = None;
    for workers in [1, 3, 9] {
        let out = dir.join(format!("mix{workers}.flac"));
        export(tracks(), &delayed, 48000, 0, frames, &out, workers, &mut |_| true).unwrap();
        let mix = read_flac(&out);
        assert_eq!(mix.0.len() as u64, frames);
        match &first {
            None => first = Some(mix),
            Some(f) => assert!(*f == mix, "{workers} workers"),
        }
    }
}

#[test]
fn the_file_does_not_depend_on_how_buses_are_shared_out() {
    // Buses feeding others, one fed by nothing, of unequal costs: the same
    // file whatever the number of threads, with and without a solo, over
    // more chunks than are under way at once
    let dir = tmp_dir("export_bus_workers");
    let frames = 500_000u64;
    let to = [Output::Bus(0), Output::Bus(1), Output::Bus(3), Output::Master];
    for solo in [None, Some(7), Some(10)] {
        let mut first = None;
        for workers in [1, 2, 5, 20] {
            let tracks = (0..9).map(|i| {
                let (c, f) = FNS[i % FNS.len()];
                ExportTrack { source: Box::new(SynthSource::new(c, 48000, frames, f)),
                              effects: effects(i % FNS.len()), mute: i == 4,
                              output: to[i % to.len()].clone() }
            }).collect();
            // (bus 2, nothing goes to; 0 and 1 to bus 3, it to bus 4)
            let buses: Vec<ExportBus> = [Output::Bus(3), Output::Bus(3), Output::Master,
                                         Output::Bus(4), Output::Master].into_iter().enumerate()
                .map(|(b, output)| ExportBus { effects: effects(b % FNS.len()), mute: false, output })
                .collect();
            let out = dir.join(format!("mix{workers}.flac"));
            export_routed(tracks, &buses, solo, &master(), 48000, 0, frames, &out,
                          &ExportFormat::default(), workers, &mut |_| true).unwrap();
            let mix = read_flac(&out);
            assert!(mix.0.iter().any(|&x| x != 0.0));
            match &first {
                None => first = Some(mix),
                Some(f) => assert!(*f == mix, "{workers} workers, solo {solo:?}"),
            }
        }
    }
}

/// A sample that tells its time: a ramp, a spike every 1009 frames
fn timecode(c: usize, n: u64) -> f32 {
    let ramp = ((n * 3 + c as u64 * 333) % (1 << 18)) as f32 / 8388608.0;
    if n % 1009 == 0 { ramp + 0.125 } else { ramp }
}

#[test]
fn the_tracks_latencies_are_compensated_in_the_export() {
    // Time-coded tracks through chains that delay them by different
    // amounts (none; one delay; two around a gain; one longer than a
    // chunk): the file is the same as without the delays, frame for frame;
    // with a delayed mix track too, and whatever the number of workers
    let dir = tmp_dir("export_track_latency");
    let frames = 200_000u64;
    let tracks = |delays: bool| -> Vec<ExportTrack> {
        let chains = [
            vec![EffectSpec::new("gain", &[0.0])],
            vec![EffectSpec::new("gain", &[0.0]), EffectSpec::new("delay", &[37.0])],
            vec![EffectSpec::new("delay", &[100.0]), EffectSpec::new("gain", &[-1.0]),
                 EffectSpec::new("delay", &[211.0])],
            vec![EffectSpec::new("delay", &[65_000.0]), EffectSpec::new("pan", &[30.0])],
        ];
        chains.into_iter().enumerate().map(|(t, chain)| {
            let effects = chain.into_iter().filter(|e| delays || e.kind != "delay").collect();
            ExportTrack { source: Box::new(SynthSource::new(1 + t % 2, 48000, frames, timecode)),
                          effects, mute: false, output: None.into() }
        }).collect()
    };
    for master_delay in [false, true] {
        let mut mix = master();
        if master_delay {
            mix.insert(1, EffectSpec::new("delay", &[300.0]));
        }
        let plain = dir.join("plain.flac");
        export(tracks(false), &mix, 48000, 0, frames, &plain, 2, &mut |_| true).unwrap();
        let reference = read_flac(&plain);
        assert!(reference.0.iter().any(|&x| x != 0.0), "silence");
        for workers in [1, 4] {
            let out = dir.join("delayed.flac");
            export(tracks(true), &mix, 48000, 0, frames, &out, workers, &mut |_| true).unwrap();
            let got = read_flac(&out);
            assert_eq!(got.0.len(), reference.0.len());
            if let Some(i) = (0..got.0.len()).find(|&i| got.0[i] != reference.0[i]
                                                     || got.1[i] != reference.1[i]) {
                panic!("mix track delayed: {master_delay}, {workers} workers: frame {i} differs");
            }
        }
    }
}

#[test]
fn a_tracks_limiter_keeps_it_below_its_ceiling_and_in_time() {
    // Below its ceiling, the limiter on a track (a lookahead of 71
    // frames, read ahead) leaves the mix as it is, frame for frame
    let dir = tmp_dir("export_track_limiter");
    let frames = 100_000u64;
    let quiet = |limited: bool| -> Vec<ExportTrack> {
        (0..2).map(|t| {
            let mut effects = vec![EffectSpec::new("gain", &[0.0])];
            if limited && t == 1 {
                effects.push(EffectSpec::new("truepeak-limiter", &[-1.0, 50.0]));
            }
            ExportTrack { source: Box::new(SynthSource::new(1 + t, 48000, frames, timecode)),
                          effects, mute: false, output: None.into() }
        }).collect()
    };
    let (plain, limited) = (dir.join("plain.flac"), dir.join("limited.flac"));
    export(quiet(false), &[], 48000, 0, frames, &plain, 2, &mut |_| true).unwrap();
    export(quiet(true), &[], 48000, 0, frames, &limited, 2, &mut |_| true).unwrap();
    assert!(read_flac(&plain) == read_flac(&limited), "a limiter below its ceiling moved the mix");
    // Above it: the track comes out at its ceiling (-6 dBTP), not over
    let loud_track = vec![ExportTrack {
        source: Box::new(SynthSource::new(1, 48000, frames, loud)),
        effects: vec![EffectSpec::new("truepeak-limiter", &[-6.0, 50.0])], mute: false,
        output: None.into() }];
    let out = dir.join("loud.flac");
    let report = export(loud_track, &[], 48000, 0, frames, &out, 1, &mut |_| true).unwrap().unwrap();
    let ceiling = 10f32.powf(-6.0 / 20.0);
    let (l, r) = read_flac(&out);
    let peak = l.iter().chain(&r).fold(0f32, |m, v| m.max(v.abs()));
    assert!(peak <= ceiling + 1e-6 && peak > ceiling - 0.01, "peak {peak}");
    let tp = report.loudness.true_peak.unwrap();
    assert!(tp <= -5.98, "true peak {tp} dBTP");
}

fn export_to(name: &str, format: ExportFormat) -> (Vec<f32>, Vec<f32>) {
    let dir = tmp_dir(&format!("export_{name}"));
    let out = dir.join(name);
    let done = export_as(export_tracks(), &master(), 48000, 0, FRAMES, &out, &format, 2,
                         &mut |_| true).unwrap();
    assert!(done.is_some());
    assert!(!dir.join(name.replace('.', ".part.")).exists());
    read_flac(&out)
}

#[test]
fn a_wav_export_holds_what_the_flac_one_does() {
    let flac = export_to("same.flac", ExportFormat::default());
    let wav = export_to("same.wav", ExportFormat { encoding: Encoding::Wav { bits: 24 },
                                                   dither: false });
    assert_eq!(flac, wav);
    // 16 bits, not dithered: the same rounded to 16 bits
    let w16 = export_to("w16.wav", ExportFormat { encoding: Encoding::Wav { bits: 16 },
                                                  dither: false });
    let f16 = export_to("f16.flac", ExportFormat { encoding: Encoding::Flac { bits: 16, level: 8 },
                                                   dither: false });
    assert_eq!(w16, f16);
    // 32-bit float: the samples as they are, unrounded
    let wf = export_to("float.wav", ExportFormat { encoding: Encoding::Wav { bits: 32 },
                                                   dither: true });
    let (pl, pr) = playback();
    for i in BLOCK..FRAMES as usize {
        assert_eq!((wf.0[i], wf.1[i]), (pl[i], pr[i]), "{i}");
    }
    let q16 = |v: f32| ((v * 32768.0).round().clamp(-32768.0, 32767.0)) / 32768.0;
    for i in 0..FRAMES as usize {
        assert!((w16.0[i] - q16(flac.0[i])).abs() <= 1.0 / 32768.0, "left {i}");
    }
}

#[test]
fn dither_adds_one_step_of_triangular_noise_and_is_the_same_every_time() {
    let plain = ExportFormat { encoding: Encoding::Flac { bits: 16, level: 5 }, dither: false };
    let dithered = ExportFormat { dither: true, ..plain };
    let (pl, _) = export_to("plain.flac", plain);
    let (dl, _) = export_to("dith.flac", dithered);
    let step = 1.0 / 32768.0;
    let diffs: Vec<f32> = pl.iter().zip(&dl).map(|(a, b)| (b - a) / step).collect();
    // At most one step away from the plain rounding, both ways, often
    assert!(diffs.iter().all(|d| d.abs() <= 1.0 + 1e-3));
    let moved = diffs.iter().filter(|d| d.abs() > 0.5).count();
    assert!(moved > diffs.len() / 5 && moved < diffs.len() * 4 / 5, "{moved}");
    let mean = diffs.iter().map(|d| *d as f64).sum::<f64>() / diffs.len() as f64;
    assert!(mean.abs() < 0.02, "mean {mean}");
    // The same noise at every export
    assert_eq!(export_to("dith2.flac", dithered).0, dl);
}

#[test]
fn an_mp3_export_is_as_long_as_the_mix_and_sounds_like_it() {
    if mixengine::encode::mp3_encoder().is_none() {
        eprintln!("skipped: no LAME");
        return;
    }
    let flac = export_to("ref.flac", ExportFormat::default());
    for mode in [Mp3Mode::Cbr(320), Mp3Mode::Vbr(2)] {
        let mp3 = export_to("mix.mp3", ExportFormat { encoding: Encoding::Mp3(mode),
                                                      dither: false });
        // The LAME tag gives the length (gapless): the same frames
        assert_eq!(mp3.0.len(), flac.0.len(), "{mode:?}");
        let (mut err, mut sig) = (0f64, 0f64);
        for (x, y) in mp3.0.iter().zip(&flac.0).chain(mp3.1.iter().zip(&flac.1)) {
            err += ((x - y) as f64).powi(2);
            sig += (*y as f64).powi(2);
        }
        let snr = 10.0 * (sig / err).log10();
        assert!(snr > 20.0, "{mode:?}: {snr:.1} dB");
    }
}

#[test]
fn an_opus_export_is_as_long_as_the_mix_and_sounds_like_it() {
    if mixengine::encode::opus_encoder().is_none() || !source::opus_decoder() {
        eprintln!("skipped: no libopusenc or libopusfile");
        return;
    }
    let flac = export_to("opus_ref.flac", ExportFormat::default());
    for kbps in [256, 96] {
        let opus = export_to("mix.opus", ExportFormat { encoding: Encoding::Opus { kbps },
                                                        dither: false });
        // The pre-skip and the end's trimming give the length: the same
        // frames (the mix is at 48 kHz, Opus's own rate)
        assert_eq!(opus.0.len(), flac.0.len(), "{kbps}");
        let (mut err, mut sig) = (0f64, 0f64);
        for (x, y) in opus.0.iter().zip(&flac.0).chain(opus.1.iter().zip(&flac.1)) {
            err += ((x - y) as f64).powi(2);
            sig += (*y as f64).powi(2);
        }
        let snr = 10.0 * (sig / err).log10();
        eprintln!("Opus {kbps} kbit/s: {snr:.1} dB");
        assert!(snr > 10.0, "{kbps}: {snr:.1} dB");
    }
}

#[test]
fn formats_out_of_range_are_refused() {
    let dir = tmp_dir("export_refused");
    for format in [ExportFormat { encoding: Encoding::Flac { bits: 20, level: 5 }, dither: false },
                   ExportFormat { encoding: Encoding::Flac { bits: 24, level: 9 }, dither: false },
                   ExportFormat { encoding: Encoding::Wav { bits: 20 }, dither: false },
                   ExportFormat { encoding: Encoding::Flac { bits: 32, level: 5 }, dither: false },
                   ExportFormat { encoding: Encoding::Opus { kbps: 16 }, dither: false },
                   ExportFormat { encoding: Encoding::Opus { kbps: 600 }, dither: false }] {
        assert!(export_as(export_tracks(), &[], 48000, 0, 100, &dir.join("x.flac"), &format, 1,
                          &mut |_| true).is_err(), "{format:?}");
    }
    assert!(Mp3Mode::parse("V10").is_err() && Mp3Mode::parse("500").is_err());
    assert_eq!(Mp3Mode::parse("V0").unwrap(), Mp3Mode::Vbr(0));
    assert_eq!(Mp3Mode::parse("192").unwrap(), Mp3Mode::Cbr(192));
}

#[test]
fn an_export_at_another_rate_keeps_its_times_and_pitch() {
    // A 1 kHz tone at 48 kHz, its gain stepping down 60 dB at 1 s,
    // exported at 96 kHz: twice the frames, the step at frame 96000, the
    // tone still 1 kHz (see ExportJob::at_rate)
    use mixengine::engine::{Engine, TrackSpec};
    let dir = tmp_dir("export-rate");
    let tone = dir.join("tone.wav");
    common::write_wav24(&tone, 2, 48000, 96000, |_, n| {
        ((2.0 * std::f64::consts::PI * 1000.0 * n as f64 / 48000.0).sin() * 0.25 * 8388607.0)
            as i32
    });
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    let mut track = TrackSpec::new(&tone);
    let mut gain = EffectSpec::new("gain", &[0.0]);
    gain.envelopes = vec![Envelope::new(vec![(48000, 0.0), (48000, -60.0)])];
    track.effects = vec![gain];
    e.set_tracks(&[track]).unwrap();
    let out = dir.join("out96.wav");
    let format = ExportFormat { encoding: Encoding::Wav { bits: 32 }, dither: false };
    e.file_job(None).unwrap().at_rate(96000).run_as(&out, &format, &mut |_| true)
        .unwrap().expect("exported");
    let mut s = mixengine::source::open(&out).unwrap();
    assert_eq!(s.sample_rate(), 96000);
    let n = s.frames() as usize;
    assert!(n.abs_diff(192000) <= 2, "{n} frames");
    let (mut l, mut r) = (vec![0f32; n], vec![0f32; n]);
    s.read(&mut [&mut l[..], &mut r[..]]).unwrap();
    let rms = |x: &[f32]| (x.iter().map(|v| (*v as f64).powi(2)).sum::<f64>() / x.len() as f64).sqrt();
    let db = |x: &[f32]| 20.0 * rms(x).log10();
    // Loud up to the step, 60 dB down after it, the step where it was
    let before = db(&l[19200..95000]);
    let after = db(&l[97000..172800]);
    assert!((before - db(&[0.25 / 2f32.sqrt()])).abs() < 0.2, "before the step: {before:.1} dB");
    assert!((before - after - 60.0).abs() < 0.5, "the step: {before:.1} then {after:.1} dB");
    // Still 1 kHz: 2000 zero crossings a second
    let crossings = l[19200..86400].windows(2).filter(|w| (w[0] < 0.0) != (w[1] < 0.0)).count();
    assert!(crossings.abs_diff(1400) <= 2, "{crossings} crossings in 0.7 s");
}

#[test]
fn a_flac_export_takes_any_rate() {
    // 88201 Hz: no rate of the streamable subset (65536 Hz or more, not a
    // multiple of 10), refused by libFLAC as it was asked for; a plain
    // FLAC file now, read back at that rate
    use mixengine::engine::{Engine, TrackSpec};
    let dir = tmp_dir("export-flac-rate");
    let tone = dir.join("tone.wav");
    common::write_wav24(&tone, 2, 48000, 4800, |_, n| ((n % 100) as i32 - 50) * 1000);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&tone)]).unwrap();
    for rate in [88201, 96000] {
        let out = dir.join(format!("out{rate}.flac"));
        let format = ExportFormat { encoding: Encoding::Flac { bits: 24, level: 5 },
                                    dither: false };
        e.file_job(None).unwrap().at_rate(rate).run_as(&out, &format, &mut |_| true)
            .unwrap().expect("exported");
        let s = mixengine::source::open(&out).unwrap();
        assert_eq!(s.sample_rate(), rate);
        assert!(s.frames().abs_diff(4800 * rate as u64 / 48000) <= 2, "{}", s.frames());
    }
}

#[test]
fn an_export_does_not_replace_a_track_s_file() {
    let dir = tmp_dir("export_over");
    let wav = dir.join("song.wav");
    write_wav24(&wav, 1, 48000, 4800, |_, n| n as i32 * 100);
    let before = std::fs::read(&wav).unwrap();
    let mut e = Engine::new(48000, 64 << 20, 2.0, 2);
    e.set_tracks(&[TrackSpec::new(&wav)]).unwrap();
    let wav_format = ExportFormat { encoding: Encoding::Wav { bits: 24 }, dither: false };
    // (by another way to the same file)
    let other = dir.join("..").join(dir.file_name().unwrap()).join("song.wav");
    for path in [&wav, &other] {
        let said = e.file_job(None).unwrap().run_as(path, &wav_format, &mut |_| true)
            .expect_err("refused").to_string();
        assert!(said.contains("a track's file"), "{said}");
    }
    assert_eq!(std::fs::read(&wav).unwrap(), before);
}

#[test]
fn a_monitor_track_is_silent_in_an_export() {
    let dir = tmp_dir("export_live");
    let wav = dir.join("song.wav");
    write_wav24(&wav, 1, 48000, 48000, |_, n| ((n % 100) as i32 - 50) * 50_000);
    let monitor = TrackSpec { effects: vec![EffectSpec::new("lowpass", &[800.0])],
                              ..TrackSpec::live() };
    let mut files = Vec::new();
    for tracks in [vec![TrackSpec::new(&wav)], vec![monitor, TrackSpec::new(&wav)]] {
        let mut e = Engine::new(48000, 64 << 20, 2.0, 2);
        e.set_tracks(&tracks).unwrap();
        // (at another rate too)
        for rate in [48000, 44100] {
            let path = dir.join(format!("{}-{rate}.flac", tracks.len()));
            e.file_job(None).unwrap().at_rate(rate).run(&path, &mut |_| true).unwrap().unwrap();
            files.push(std::fs::read(&path).unwrap());
        }
    }
    assert!(files[0] == files[2] && files[1] == files[3], "the same export without it");
}

/// The channels of a file
fn channels_of(path: &std::path::Path) -> usize {
    source::open(path).unwrap().channels()
}

#[test]
fn the_file_is_mono_when_all_that_is_heard_in_it_is() {
    use mixengine::engine::{BusSpec, Output};
    let dir = tmp_dir("export_mono");
    let (one, two) = (dir.join("one.wav"), dir.join("two.wav"));
    write_wav24(&one, 1, 48000, 24000, |_, n| ((n % 100) as i32 - 50) * 50_000);
    write_wav24(&two, 2, 48000, 24000, |c, n| ((n % (90 + 20 * c as u64)) as i32 - 50) * 40_000);
    let fx = |kind: &str, v: &[f32]| vec![EffectSpec::new(kind, v)];
    let track = |path: &std::path::Path, effects: Vec<EffectSpec>| TrackSpec { effects, ..TrackSpec::new(path) };
    let send = |bus: usize| {
        let mut s = EffectSpec::new("send", &[-6.0]);
        s.bus = Some(bus);
        s
    };
    let to_bus = |mut t: TrackSpec| { t.output = Output::Bus(0); t };
    let to_stem = |mut t: TrackSpec| { t.output = Output::Stem("stem".into()); t };
    let muted = |mut t: TrackSpec| { t.mute = true; t };
    let bus = |effects: Vec<EffectSpec>| BusSpec { effects, ..Default::default() };
    let pan = |v: f32| fx("pan", &[v]);
    let mono = || track(&one, pan(50.0));
    let stereo = || track(&two, Vec::new());
    type Case = (&'static str, Vec<TrackSpec>, Vec<BusSpec>, Vec<EffectSpec>, usize);
    let cases: Vec<Case> = vec![
        ("mono tracks, centred", vec![mono(), mono()], vec![], vec![], 1),
        ("one panned", vec![mono(), track(&one, pan(30.0))], vec![], vec![], 2),
        ("a stereo file", vec![mono(), stereo()], vec![], vec![], 2),
        ("a stereo file, muted", vec![mono(), muted(stereo())], vec![], vec![], 1),
        ("a stereo file made mono", vec![mono(), track(&two, fx("mono", &[50.0, 50.0]))],
         vec![], vec![], 1),
        ("a monitor track", vec![mono(), TrackSpec::live()], vec![], vec![], 1),
        ("a bus", vec![to_bus(mono()), mono()], vec![bus(pan(50.0))], vec![], 1),
        ("a bus panned", vec![to_bus(mono()), mono()], vec![bus(pan(20.0))], vec![], 2),
        ("a muted stereo file in a bus", vec![to_bus(mono()), muted(to_bus(stereo()))],
         vec![bus(fx("lowpass", &[900.0]))], vec![], 1),
        ("a send before a pan, to a bus alone heard",
         vec![track(&one, [vec![send(0)], pan(50.0)].concat())], vec![bus(vec![])], vec![], 1),
        ("a stereo track's send", vec![to_stem(track(&two, vec![send(0)]))],
         vec![bus(vec![])], vec![], 2),
        ("a muted stereo track's send", vec![mono(), muted(track(&two, vec![send(0)]))],
         vec![bus(vec![])], vec![], 1),
        ("stereo in a stem, mono in the mix", vec![mono(), to_stem(stereo())], vec![], vec![], 1),
        ("the mix panned", vec![mono()], vec![], pan(40.0), 2),
        ("the mix made mono", vec![stereo()], vec![], fx("mono", &[50.0, 50.0]), 1),
        ("nothing heard", vec![muted(mono())], vec![], vec![], 2),
    ];
    let wav = ExportFormat { encoding: Encoding::Wav { bits: 32 }, dither: false };
    for (what, tracks, buses, master, want) in cases {
        let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
        e.set_tracks_and_buses(&tracks, buses).unwrap();
        e.set_effects(MASTER, master).unwrap();
        let out = dir.join("mix.wav");
        let job = || e.file_job(None).unwrap();
        let report = job().run_as(&out, &wav, &mut |_| true).unwrap().unwrap();
        assert_eq!((report.channels, channels_of(&out)), (want, want), "{what}");
        // What a stereo file would have held: both sides, the same when mono
        let (l, r) = read_flac(&out);
        for (stem, _, _, ch) in &report.stems {
            assert_eq!((*ch, channels_of(stem)), (2, 2), "{what}: its stem");
        }
        let j = job();
        let whole = dir.join("stereo.wav");
        // (a silent stereo track more: the same mix, on two channels)
        if want == 1 {
            let mut more = tracks.clone();
            more.push(TrackSpec { effects: fx("amplitude", &[0.0]), ..TrackSpec::new(&two) });
            if what == "the mix made mono" {
                continue;
            }
            let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
            e.set_tracks_and_buses(&more, j.buses.iter().map(|b| BusSpec {
                effects: b.effects.clone(), mute: b.mute, output: b.output.clone() }).collect())
                .unwrap();
            let report = e.file_job(None).unwrap().run_as(&whole, &wav, &mut |_| true)
                .unwrap().unwrap();
            assert_eq!(report.channels, 2, "{what}");
            assert!(read_flac(&whole) == (l, r), "{what}: not the same sound");
        }
    }
}

#[test]
fn each_stem_is_mono_or_stereo_on_its_own() {
    use mixengine::engine::Output;
    let dir = tmp_dir("export_mono_stems");
    let (one, two) = (dir.join("one.wav"), dir.join("two.wav"));
    write_wav24(&one, 1, 48000, 24000, |_, n| ((n % 100) as i32 - 50) * 50_000);
    write_wav24(&two, 2, 48000, 24000, |c, n| ((n % (90 + 20 * c as u64)) as i32 - 50) * 40_000);
    let to = |path: &std::path::Path, output: Output| TrackSpec { output, ..TrackSpec::new(path) };
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[to(&one, Output::Stem("voice".into())), to(&two, Output::Stem("room".into())),
                   to(&two, Output::Master)]).unwrap();
    let out = dir.join("mix.flac");
    let report = e.file_job(None).unwrap().run(&out, &mut |_| true).unwrap().unwrap();
    assert_eq!((report.channels, channels_of(&out)), (2, 2));
    let stems: Vec<_> = report.stems.iter().map(|s| (s.3, channels_of(&s.0))).collect();
    assert_eq!(stems, [(1, 1), (2, 2)]);
    assert_eq!(read_flac(&dir.join("voice.flac")).0, read_flac(&one).0);
}

#[test]
fn a_mono_file_holds_the_same_sound_in_every_format() {
    let dir = tmp_dir("export_mono_formats");
    let wav = dir.join("one.wav");
    write_wav24(&wav, 1, 48000, 96000, |_, n| ((n as f64 * 0.03).sin() * 3e6) as i32);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(&wav)]).unwrap();
    let mut formats = vec![("a.flac", Encoding::Flac { bits: 24, level: 5 }, true),
                           ("b.flac", Encoding::Flac { bits: 16, level: 8 }, true),
                           ("c.wav", Encoding::Wav { bits: 16 }, true),
                           ("d.wav", Encoding::Wav { bits: 24 }, false),
                           ("e.wav", Encoding::Wav { bits: 32 }, false)];
    if mixengine::encode::mp3_encoder().is_some() {
        formats.push(("f.mp3", Encoding::Mp3(Mp3Mode::Cbr(320)), false));
        formats.push(("g.mp3", Encoding::Mp3(Mp3Mode::Vbr(2)), false));
    }
    if mixengine::encode::opus_encoder().is_some() && source::opus_decoder() {
        formats.push(("h.opus", Encoding::Opus { kbps: 160 }, false));
        formats.push(("i.opus", Encoding::Opus { kbps: 510 }, false));
    }
    let (want, _) = read_flac(&wav);
    for (name, encoding, dither) in formats {
        let out = dir.join(name);
        let report = e.file_job(None).unwrap()
            .run_as(&out, &ExportFormat { encoding, dither }, &mut |_| true).unwrap().unwrap();
        assert_eq!((report.channels, channels_of(&out)), (1, 1), "{name}");
        let (got, _) = read_flac(&out);
        assert_eq!(got.len(), want.len(), "{name}");
        let (mut err, mut sig) = (0f64, 0f64);
        for (x, y) in got.iter().zip(&want) {
            err += ((x - y) as f64).powi(2);
            sig += (*y as f64).powi(2);
        }
        let snr = 10.0 * (sig / err.max(1e-30)).log10();
        assert!(snr > if name.ends_with("flac") || name.ends_with("wav") { 60.0 } else { 15.0 },
                "{name}: {snr:.1} dB");
        // Its loudness: what another meter reads in this mono file
        if let (Some((lufs, _)), true) = (ffmpeg_ebur128(&out), name.starts_with(['a', 'c'])) {
            let ours = report.loudness.integrated.unwrap();
            assert!((ours - lufs).abs() <= 0.1, "{name}: {ours} vs ffmpeg {lufs}");
        }
    }
}

/// A track heard in a window only, noting what is read of it
struct Piece {
    inner: OffsetSource,
    reads: Arc<AtomicU64>,
}

impl Source for Piece {
    fn channels(&self) -> usize {
        self.inner.channels()
    }
    fn sample_rate(&self) -> u32 {
        self.inner.sample_rate()
    }
    fn frames(&self) -> u64 {
        self.inner.frames()
    }
    fn position(&self) -> u64 {
        self.inner.position()
    }
    fn seek(&mut self, frame: u64) -> mixengine::error::Result<()> {
        self.inner.seek(frame)
    }
    fn read(&mut self, out: &mut [&mut [f32]]) -> mixengine::error::Result<usize> {
        self.reads.fetch_add(1, Ordering::Relaxed);
        self.inner.read(out)
    }
    fn window(&self) -> Option<(u64, u64)> {
        self.inner.window()
    }
}

#[test]
fn a_piece_is_read_only_where_it_sounds() {
    // Pieces far apart in an export of many chunks, with and without
    // effects holding something: the same file as whole tracks silent
    // outside, and nothing read elsewhere
    const WINDOWS: [(u64, u64); 3] = [(10_000, 40_000), (600_000, 700_000), (950_000, 1_000_000)];
    fn cut<const W: usize>(c: usize, n: u64) -> f32 {
        if (WINDOWS[W].0..WINDOWS[W].1).contains(&n) { b(c, n) } else { 0.0 }
    }
    let whole: [fn(usize, u64) -> f32; 3] = [cut::<0>, cut::<1>, cut::<2>];
    let dir = tmp_dir("export_pieces");
    let frames = 2_000_000u64;
    let effects = |t: usize| match t {
        0 => vec![EffectSpec::new("gain", &[-3.0])],
        1 => vec![EffectSpec::new("gain", &[2.0]), EffectSpec::new("highpass", &[150.0])],
        _ => vec![EffectSpec::new("delay", &[150.0]), EffectSpec::new("pan", &[30.0])],
    };
    let reads: Vec<Arc<AtomicU64>> = (0..3).map(|_| Arc::default()).collect();
    let mut mixes = Vec::new();
    for pieces in [false, true] {
        let tracks = (0..3).map(|t| {
            let source: Box<dyn Source> = if pieces {
                let synth = Box::new(SynthSource::new(2, 48000, frames, b));
                Box::new(Piece { inner: OffsetSource::new(synth, 0).with_window(Some(WINDOWS[t])),
                                 reads: reads[t].clone() })
            } else {
                Box::new(SynthSource::new(2, 48000, frames, whole[t]))
            };
            ExportTrack { source, effects: effects(t), mute: false, output: None.into() }
        }).collect();
        let out = dir.join(format!("pieces-{pieces}.flac"));
        export(tracks, &[], 48000, 5_000, frames, &out, 2, &mut |_| true).unwrap();
        mixes.push(read_flac(&out));
    }
    assert!(mixes[0].0.iter().any(|&x| x != 0.0));
    assert!(mixes[0] == mixes[1]);
    for r in &reads {
        // (31 chunks: at most 3 of them hold a piece; one more at the
        // start, for the effects not known yet to be at rest)
        let r = r.load(Ordering::Relaxed);
        assert!((1..=12).contains(&r), "{r} reads");
    }
}

/// Fails, or panics, once read past frame 300000
struct Failing(u64, bool);

impl Source for Failing {
    fn channels(&self) -> usize {
        1
    }
    fn sample_rate(&self) -> u32 {
        48000
    }
    fn frames(&self) -> u64 {
        2_000_000
    }
    fn position(&self) -> u64 {
        self.0
    }
    fn seek(&mut self, frame: u64) -> mixengine::error::Result<()> {
        self.0 = frame;
        Ok(())
    }
    fn read(&mut self, out: &mut [&mut [f32]]) -> mixengine::error::Result<usize> {
        if self.0 > 300_000 {
            assert!(!self.1, "a panic, as asked");
            return Err(mixengine::error::Error("the disk is gone".into()));
        }
        out[0].fill(0.1);
        self.0 += out[0].len() as u64;
        Ok(out[0].len())
    }
}

#[test]
fn a_track_that_fails_ends_the_export() {
    // Several chunks under way, a bus waiting for the track: its error is
    // the export's; a panic goes to the caller; no thread waits forever,
    // and no file is left
    let dir = tmp_dir("export_failing");
    let out = dir.join("mix.flac");
    for workers in [1, 4] {
        for panics in [false, true] {
            let track = |source: Box<dyn Source>| ExportTrack {
                source, effects: effects(0), mute: false, output: Output::Bus(0) };
            let tracks = vec![track(Box::new(Failing(0, panics))),
                              track(Box::new(SynthSource::new(1, 48000, 2_000_000, FNS[0].1)))];
            let buses = [ExportBus { effects: effects(1), mute: false, output: Output::Master }];
            let result = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                export_routed(tracks, &buses, None, &master(), 48000, 0, 2_000_000, &out,
                              &ExportFormat::default(), workers, &mut |_| true)
            }));
            match result {
                Ok(r) => assert!(!panics && r.unwrap_err().to_string().contains("the disk is gone")),
                Err(_) => assert!(panics),
            }
            assert_eq!(std::fs::read_dir(&dir).unwrap().count(), 0, "a file left");
        }
    }
}
