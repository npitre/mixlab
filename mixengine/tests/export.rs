//! Export: FLAC output identical to playback, cancellation; WAV, MP3,
//! 16 bits and dither

mod common;

use std::process::Command as Cmd;
use std::sync::Arc;
use std::sync::atomic::AtomicU64;

use common::tmp_dir;
use mixengine::cache::{Cache, Decoders, Layout, PAGE};
use mixengine::dsp::LIMITER_LATENCY;
use mixengine::effects::{self, Chain, EffectSpec};
use mixengine::envelope::Envelope;
use mixengine::encode::{Encoding, ExportFormat, Mp3Mode};
use mixengine::export::{ExportTrack, export, export_as};
use mixengine::mixer::{BLOCK, Command, MASTER, Mixer, Status};
use mixengine::queue;
use mixengine::source::synth::SynthSource;
use mixengine::source::{self, Source};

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

fn read_flac(path: &std::path::Path) -> (Vec<f32>, Vec<f32>) {
    let mut s = source::open(path).unwrap();
    assert_eq!(s.channels(), 2);
    let n = s.frames() as usize;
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
