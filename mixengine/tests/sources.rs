// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Decoders: exact samples and positions after seeks

mod common;

use common::*;
use mixengine::source::{self, Source};

fn read_at(s: &mut dyn Source, frame: u64, n: usize) -> Vec<Vec<f32>> {
    s.seek(frame).unwrap();
    let mut bufs = vec![vec![0f32; n]; s.channels()];
    let mut refs: Vec<&mut [f32]> = bufs.iter_mut().map(|b| b.as_mut_slice()).collect();
    let got = s.read(&mut refs).unwrap();
    for b in bufs.iter_mut() {
        b.truncate(got);
    }
    bufs
}

fn check_exact(s: &mut dyn Source, frames: u64) {
    let positions = [0, 1, 4095, 4096, 4097, 12345, frames / 2, frames - 100, frames - 1];
    for &p in &positions {
        let got = read_at(s, p, 5000);
        let expect = (frames - p).min(5000) as usize;
        assert_eq!(got[0].len(), expect, "length at {p}");
        for (c, ch) in got.iter().enumerate() {
            for (i, &v) in ch.iter().enumerate() {
                let want = ramp24(c, p + i as u64) as f32 / 8388608.0;
                assert_eq!(v, want, "channel {c} frame {}", p + i as u64);
            }
        }
        assert_eq!(s.position(), p + expect as u64);
    }
    // Sequential reads continue where the last one stopped
    let a = read_at(s, 1000, 300);
    let mut bufs = vec![vec![0f32; 300]; s.channels()];
    let mut refs: Vec<&mut [f32]> = bufs.iter_mut().map(|b| b.as_mut_slice()).collect();
    s.read(&mut refs).unwrap();
    assert_eq!(bufs[0][0], ramp24(0, 1300) as f32 / 8388608.0);
    assert_eq!(a[0][299], ramp24(0, 1299) as f32 / 8388608.0);
    // At the end
    assert_eq!(read_at(s, frames, 10)[0].len(), 0);
}

#[test]
fn wav_and_flac_are_exact() {
    let dir = tmp_dir("wav_and_flac");
    let frames = 100_000;
    for channels in [1, 2] {
        let wav = dir.join(format!("ramp{channels}.wav"));
        let flac = dir.join(format!("ramp{channels}.flac"));
        write_wav24(&wav, channels, 48000, frames, ramp24);
        flac_encode(&wav, &flac);
        for path in [&wav, &flac] {
            let mut s = source::open(path).unwrap();
            assert_eq!(s.channels(), channels);
            assert_eq!(s.sample_rate(), 48000);
            assert_eq!(s.frames(), frames);
            check_exact(s.as_mut(), frames);
        }
    }
}

/// Sines: MP3 is lossy, so positions are checked by correlation
fn sine(c: usize, n: u64) -> i32 {
    let f = if c == 0 { 440.0 } else { 660.0 };
    let t = n as f64 / 44100.0;
    // A slow amplitude modulation makes the position unambiguous
    let a = 0.3 + 0.2 * (t * 0.7).sin();
    (a * (2.0 * std::f64::consts::PI * f * t).sin() * 8388607.0) as i32
}

#[test]
fn mp3_is_gapless_and_seeks_exactly() {
    let dir = tmp_dir("mp3");
    let frames = 44100 * 4;
    let wav = dir.join("sine.wav");
    let mp3 = dir.join("sine.mp3");
    write_wav24(&wav, 2, 44100, frames, sine);
    mp3_encode(&wav, &mp3);
    let mut s = source::open(&mp3).unwrap();
    assert_eq!(s.channels(), 2);
    assert_eq!(s.sample_rate(), 44100);
    // Encoder delay and padding removed: the length is exact
    assert_eq!(s.frames(), frames);
    for p in [0u64, 1000, 44100, 100_000, frames - 3000] {
        let got = read_at(s.as_mut(), p, 2000);
        for (c, samples) in got.iter().enumerate().take(2) {
            // Best lag between decoded and original samples
            let mut best = (f64::MIN, 0i64);
            for lag in -50i64..=50 {
                let mut dot = 0.0;
                for i in 100..1900u64 {
                    let n = (p + i) as i64 + lag;
                    if n < 0 || n >= frames as i64 {
                        continue;
                    }
                    dot += samples[i as usize] as f64 * sine(c, n as u64) as f64;
                }
                if dot > best.0 {
                    best = (dot, lag);
                }
            }
            assert_eq!(best.1, 0, "MP3 position off by {} at {p}", best.1);
        }
    }
}

/// The sine's position in a decoded block: the lag (-50..=50) that
/// correlates best, by channel
fn best_lags(got: &[Vec<f32>], p: u64, frames: u64, f: fn(usize, u64) -> i32) -> Vec<i64> {
    got.iter().enumerate().map(|(c, samples)| {
        let mut best = (f64::MIN, 0i64);
        for lag in -50i64..=50 {
            let mut dot = 0.0;
            for i in 100..1900u64 {
                let n = (p + i) as i64 + lag;
                if n < 0 || n >= frames as i64 {
                    continue;
                }
                dot += samples[i as usize] as f64 * f(c, n as u64) as f64;
            }
            if dot > best.0 {
                best = (dot, lag);
            }
        }
        best.1
    }).collect()
}

/// sine, at 48 kHz
fn sine48(c: usize, n: u64) -> i32 {
    let f = if c == 0 { 440.0 } else { 660.0 };
    let t = n as f64 / 48000.0;
    let a = 0.3 + 0.2 * (t * 0.7).sin();
    (a * (2.0 * std::f64::consts::PI * f * t).sin() * 8388607.0) as i32
}

#[test]
fn opus_is_gapless_and_seeks_exactly() {
    use mixengine::encode::{create, Encoding, ExportFormat};
    if mixengine::encode::opus_encoder().is_none() || !source::opus_decoder() {
        eprintln!("skipped: no libopusenc or libopusfile");
        return;
    }
    let dir = tmp_dir("opus");
    let frames = 48000 * 4;
    let path = dir.join("sine.opus");
    let l: Vec<f32> = (0..frames).map(|n| sine48(0, n) as f32 / 8388608.0).collect();
    let r: Vec<f32> = (0..frames).map(|n| sine48(1, n) as f32 / 8388608.0).collect();
    let format = ExportFormat { encoding: Encoding::Opus { kbps: 160 }, dither: false };
    let mut w = create(&path, 48000, 2, frames, &format).unwrap();
    // (in uneven chunks, as an export writes them)
    let mut at = 0;
    for chunk in [1000usize, 4096, 333].iter().cycle() {
        let end = (at + chunk).min(frames as usize);
        assert_eq!(w.write(&l[at..end], &r[at..end]).unwrap(), 0);
        at = end;
        if at == frames as usize {
            break;
        }
    }
    w.finish().unwrap();
    let mut s = source::open(&path).unwrap();
    assert_eq!(s.channels(), 2);
    assert_eq!(s.sample_rate(), 48000);
    // Pre-skip and padding removed: the length is exact
    assert_eq!(s.frames(), frames);
    for p in [0u64, 1000, 48000, 100_000, frames - 3000] {
        let got = read_at(s.as_mut(), p, 2000);
        assert_eq!(got[0].len(), 2000);
        assert_eq!(best_lags(&got, p, frames, sine48), [0, 0], "Opus position off at {p}");
    }
    // Read to the end in one go: all of it, then nothing
    s.seek(0).unwrap();
    let mut bufs = vec![vec![0f32; frames as usize + 10]; 2];
    let mut refs: Vec<&mut [f32]> = bufs.iter_mut().map(|b| b.as_mut_slice()).collect();
    assert_eq!(s.read(&mut refs).unwrap(), frames as usize);
    assert_eq!(s.position(), frames);
    // Seeking to the end (or past it) is fine, nothing read there; and
    // back from there
    let mut refs: Vec<&mut [f32]> = bufs.iter_mut().map(|b| b.as_mut_slice()).collect();
    for end in [frames, frames + 5000] {
        s.seek(end).unwrap();
        assert_eq!(s.position(), frames);
        assert_eq!(s.read(&mut refs).unwrap(), 0);
    }
    let got = read_at(s.as_mut(), 1000, 2000);
    assert_eq!(best_lags(&got, 1000, frames, sine48), [0, 0]);
}

#[test]
fn a_mono_opus_file_is_read_mono() {
    let dir = tmp_dir("opus_mono");
    let (wav, opus) = (dir.join("mono.wav"), dir.join("mono.opus"));
    write_wav24(&wav, 1, 48000, 48000, sine48);
    let Ok(st) = std::process::Command::new("opusenc").arg("--quiet").arg(&wav).arg(&opus)
        .status() else {
        eprintln!("skipped: no opusenc tool");
        return;
    };
    assert!(st.success());
    if !source::opus_decoder() {
        eprintln!("skipped: no libopusfile");
        return;
    }
    let mut s = source::open(&opus).unwrap();
    assert_eq!((s.channels(), s.sample_rate(), s.frames()), (1, 48000, 48000));
    let got = read_at(s.as_mut(), 20000, 2000);
    assert_eq!(best_lags(&got, 20000, 48000, sine48), [0]);
}

/// A voice-like signal for FLAC: a sine and some noise (frames of
/// about the same size, so that a cut's place says about how much is
/// before it)
fn hum(c: usize, n: u64) -> i32 {
    let mut x = n.wrapping_mul(0x9E37_79B9_7F4A_7C15) ^ (c as u64 + 1).wrapping_mul(0xC2B2_AE3D);
    x ^= x >> 29;
    x = x.wrapping_mul(0xBF58_476D_1CE4_E5B9);
    x ^= x >> 32;
    sine48(c, n) / 2 + ((x & 0xFFFF) as i32 - 0x8000)
}

/// Where a FLAC file's frames start (after its metadata blocks)
fn first_frame(b: &[u8]) -> usize {
    let mut at = 4;
    loop {
        let last = b[at] & 0x80 != 0;
        at += 4 + u32::from_be_bytes([0, b[at + 1], b[at + 2], b[at + 3]]) as usize;
        if last {
            return at;
        }
    }
}

#[test]
fn a_flac_cut_short_without_its_length_reads_up_to_its_last_whole_frame() {
    // A take cut short by a crash or a power cut: libFLAC writes the
    // length (and the MD5) in the header only when it finishes; zeros
    // after the end, as a power cut may leave
    let dir = tmp_dir("flac_cut");
    let frames: u64 = 200_000;
    for (channels, level) in [(1, "-0"), (2, "-5")] {
        let wav = dir.join(format!("hum{channels}.wav"));
        let flac = dir.join(format!("hum{channels}.flac"));
        write_wav24(&wav, channels, 48000, frames, hum);
        let st = std::process::Command::new("flac")
            .args(["-s", "-f", level, "--no-seektable", "-o"]).arg(&flac).arg(&wav)
            .status().expect("flac tool missing");
        assert!(st.success());
        let mut b = std::fs::read(&flac).unwrap();
        b[21] &= 0xF0;
        b[22..42].fill(0);
        let first = first_frame(&b);
        let cuts: Vec<(usize, usize)> = (1..=12).map(|k| (first + (b.len() - first) * k / 13
                                                           + k * 37, 0))
            .chain([(b.len(), 0), (b.len(), 5000), (first + (b.len() - first) / 2, 5000)])
            .collect();
        for (cut, zeros) in cuts {
            let path = dir.join(format!("cut{channels}.flac"));
            let mut f = b[..cut].to_vec();
            f.resize(cut + zeros, 0);
            std::fs::write(&path, &f).unwrap();
            let mut s = source::open(&path).unwrap();
            let n = s.frames();
            let about = frames as f64 * (cut - first) as f64 / (b.len() - first) as f64;
            assert!((n as f64 - about).abs() < 3.0 * 4608.0,
                    "{channels} channels, cut at {cut}: {n} frames, about {about:.0}");
            if cut == b.len() {
                assert_eq!(n, frames, "whole, {zeros} zeros after it");
            }
            // All of it exact, from the start and after seeks
            let all = read_at(s.as_mut(), 0, n as usize + 1000);
            assert_eq!(all[0].len() as u64, n);
            for (c, ch) in all.iter().enumerate() {
                for (i, &v) in ch.iter().enumerate() {
                    assert_eq!(v, hum(c, i as u64) as f32 / 8388608.0, "cut at {cut}: frame {i}");
                }
            }
            for p in [n / 3, n - 4000, n - 1] {
                let got = read_at(s.as_mut(), p, 5000);
                assert_eq!(got[0].len() as u64, (n - p).min(5000));
                assert_eq!(got[0][0], hum(0, p) as f32 / 8388608.0, "cut at {cut}: seek to {p}");
            }
        }
    }
    // Nothing whole: refused
    let path = dir.join("nothing.flac");
    let b = std::fs::read(dir.join("hum2.flac")).unwrap();
    let mut f = b[..first_frame(&b) + 100].to_vec();
    f[21] &= 0xF0;
    f[22..26].fill(0);
    std::fs::write(&path, &f).unwrap();
    assert!(source::open(&path).is_err());
}

#[test]
fn unsupported_files_are_refused() {
    let dir = tmp_dir("unsupported");
    let p = dir.join("x.ogg");
    std::fs::write(&p, b"OggS").unwrap();
    assert!(source::open(&p).is_err());
    let p = dir.join("x.opus");
    std::fs::write(&p, b"OggS not really").unwrap();
    assert!(source::open(&p).is_err());
    let p = dir.join("x.wav");
    std::fs::write(&p, b"not a wav").unwrap();
    assert!(source::open(&p).is_err());
    let p = dir.join("multi.wav");
    write_wav24(&p, 4, 48000, 10, |_, _| 0);
    assert!(source::open(&p).is_err());
}

/// WAV files as REAPER writes them: 24 bits with the legacy format tag 1
/// (not WAVE_FORMAT_EXTENSIBLE), a bext chunk and a junk chunk before the
/// data, and an odd-sized chunk (padded)
#[test]
fn reaper_style_wav() {
    use std::io::Write;
    let dir = tmp_dir("reaper_wav");
    let path = dir.join("reaper.wav");
    let frames = 5000u64;
    let mut b: Vec<u8> = Vec::new();
    b.extend(b"RIFF\0\0\0\0WAVE");
    b.extend(b"junk");
    b.extend(28u32.to_le_bytes());
    b.extend([0u8; 28]);
    b.extend(b"fmt ");
    b.extend(16u32.to_le_bytes());
    b.extend(1u16.to_le_bytes());
    b.extend(1u16.to_le_bytes());
    b.extend(48000u32.to_le_bytes());
    b.extend((48000u32 * 3).to_le_bytes());
    b.extend(3u16.to_le_bytes());
    b.extend(24u16.to_le_bytes());
    b.extend(b"bext");
    b.extend(603u32.to_le_bytes());
    b.extend([0u8; 604]); // odd size, plus the pad byte
    b.extend(b"data");
    b.extend(((frames * 3) as u32).to_le_bytes());
    for n in 0..frames {
        b.extend(&ramp24(0, n).to_le_bytes()[0..3]);
    }
    let riff = (b.len() - 8) as u32;
    b[4..8].copy_from_slice(&riff.to_le_bytes());
    std::fs::File::create(&path).unwrap().write_all(&b).unwrap();
    let mut s = source::open(&path).unwrap();
    assert_eq!((s.channels(), s.sample_rate(), s.frames()), (1, 48000, frames));
    let got = read_at(s.as_mut(), 1234, 100);
    for (i, &v) in got[0].iter().enumerate() {
        assert_eq!(v, ramp24(0, 1234 + i as u64) as f32 / 8388608.0);
    }
}

/// The fmt chunk's contents and the samples of a file write_wav24 made
fn wav24_parts(path: &std::path::Path) -> (Vec<u8>, Vec<u8>) {
    let b = std::fs::read(path).unwrap();
    assert_eq!((&b[12..16], &b[60..64]), (&b"fmt "[..], &b"data"[..]));
    (b[20..60].to_vec(), b[68..].to_vec())
}

/// RF64 and BW64: WAV whose sizes past 4 GB are in a ds64 chunk (the data
/// chunk's own size saying 0xFFFFFFFF), told by their header whatever the
/// file's extension; also one never finished (its sizes still 0)
#[test]
fn rf64_and_bw64_are_exact() {
    let dir = tmp_dir("rf64");
    let frames = 100_000u64;
    write_wav24(&dir.join("ramp.wav"), 2, 48000, frames, ramp24);
    let (fmt, data) = wav24_parts(&dir.join("ramp.wav"));
    for (magic, file, finished) in [(b"RF64", "rf64.wav", true), (b"BW64", "bw64.bw64", true),
                                    (b"RF64", "cut.rf64", false)] {
        let mut b: Vec<u8> = Vec::new();
        b.extend(magic);
        b.extend(0xFFFF_FFFFu32.to_le_bytes());
        b.extend(b"WAVE");
        b.extend(b"ds64");
        b.extend(28u32.to_le_bytes());
        // (the RIFF size, filled in below; the data's size)
        b.extend(0u64.to_le_bytes());
        b.extend((if finished { data.len() as u64 } else { 0 }).to_le_bytes());
        b.extend((if finished { frames } else { 0 }).to_le_bytes());
        b.extend(0u32.to_le_bytes());
        b.extend(b"fmt ");
        b.extend((fmt.len() as u32).to_le_bytes());
        b.extend(&fmt);
        b.extend(b"junk");
        b.extend(5u32.to_le_bytes());
        b.extend([0u8; 6]); // odd size, plus the pad byte
        b.extend(b"data");
        b.extend(0xFFFF_FFFFu32.to_le_bytes());
        b.extend(&data);
        if finished {
            let riff = b.len() as u64 - 8;
            b[20..28].copy_from_slice(&riff.to_le_bytes());
        }
        let path = dir.join(file);
        std::fs::write(&path, &b).unwrap();
        let mut s = source::open(&path).unwrap();
        assert_eq!((s.channels(), s.sample_rate(), s.frames()), (2, 48000, frames), "{file}");
        check_exact(s.as_mut(), frames);
    }
}

/// Sony Wave64: GUIDs for names, 64-bit sizes counting the chunk's own
/// 24-byte header, chunks padded to 8 bytes; a chunk of a kind not
/// known skipped; also one never finished (its data size still 0)
#[test]
fn wave64_is_exact() {
    let dir = tmp_dir("wave64");
    let frames = 100_000u64;
    write_wav24(&dir.join("ramp.wav"), 2, 48000, frames, ramp24);
    let (fmt, data) = wav24_parts(&dir.join("ramp.wav"));
    let tail = [0xF3, 0xAC, 0xD3, 0x11, 0x8C, 0xD1, 0x00, 0xC0, 0x4F, 0x8E, 0xDB, 0x8A];
    let chunk = |b: &mut Vec<u8>, name: &[u8], body: &[u8], size: Option<u64>| {
        b.extend(name);
        if name.len() == 4 {
            b.extend(tail);
        }
        b.extend(size.unwrap_or(24 + body.len() as u64).to_le_bytes());
        b.extend(body);
        while b.len() % 8 != 0 {
            b.push(0);
        }
    };
    for (file, finished) in [("ramp.w64", true), ("cut.w64", false)] {
        let mut b: Vec<u8> = Vec::new();
        b.extend([b'r', b'i', b'f', b'f', 0x2E, 0x91, 0xCF, 0x11, 0xA5, 0xD6, 0x28, 0xDB, 0x04,
                  0xC1, 0x00, 0x00]);
        b.extend(0u64.to_le_bytes());
        b.extend(b"wave");
        b.extend(tail);
        chunk(&mut b, b"fmt ", &fmt, None);
        // (another kind of GUID, an odd size: its padding skipped too)
        chunk(&mut b, &[0xAB; 16], &[1, 2, 3, 4, 5], None);
        chunk(&mut b, b"data", &data, if finished { None } else { Some(0) });
        if finished {
            let size = b.len() as u64;
            b[16..24].copy_from_slice(&size.to_le_bytes());
        }
        let path = dir.join(file);
        std::fs::write(&path, &b).unwrap();
        let mut s = source::open(&path).unwrap();
        assert_eq!((s.channels(), s.sample_rate(), s.frames()), (2, 48000, frames), "{file}");
        check_exact(s.as_mut(), frames);
        // A file whose header is Wave64's only in part is refused
        b[30] ^= 0xFF;
        std::fs::write(&path, &b).unwrap();
        assert!(source::open(&path).is_err());
    }
}

#[test]
fn malformed_files_are_refused_or_played_not_crashed() {
    let dir = tmp_dir("malformed");
    // Two FLAC files joined: a stereo header, then mono frames too
    write_wav24(&dir.join("s.wav"), 2, 48000, 20000, ramp24);
    write_wav24(&dir.join("m.wav"), 1, 48000, 20000, ramp24);
    flac_encode(&dir.join("s.wav"), &dir.join("s.flac"));
    flac_encode(&dir.join("m.wav"), &dir.join("m.flac"));
    let mut joined = std::fs::read(dir.join("s.flac")).unwrap();
    joined.extend(std::fs::read(dir.join("m.flac")).unwrap());
    std::fs::write(dir.join("joined.flac"), joined).unwrap();
    let mut s = mixengine::source::open(&dir.join("joined.flac")).unwrap();
    assert_eq!(s.channels(), 2);
    let mut out = [vec![0f32; 40000], vec![0f32; 40000]];
    let mut got = 0;
    while got < 40000 {
        let (a, b) = out.split_at_mut(1);
        let n = s.read(&mut [&mut a[0][got..], &mut b[0][got..]]).unwrap_or(0);
        if n == 0 {
            break;
        }
        got += n;
    }
    // A WAV with a sample rate of 0: refused
    write_wav24(&dir.join("z.wav"), 1, 48000, 1000, ramp24);
    let mut b = std::fs::read(dir.join("z.wav")).unwrap();
    let fmt = b.windows(4).position(|w| w == b"fmt ").unwrap();
    b[fmt + 12..fmt + 16].copy_from_slice(&0u32.to_le_bytes());
    std::fs::write(dir.join("z.wav"), &b).unwrap();
    assert!(mixengine::source::open(&dir.join("z.wav")).is_err());
    // A WAV never finalized (data size 0): to the end of the file
    write_wav24(&dir.join("u.wav"), 1, 48000, 1000, ramp24);
    let mut b = std::fs::read(dir.join("u.wav")).unwrap();
    let data = b.windows(4).position(|w| w == b"data").unwrap();
    b[data + 4..data + 8].copy_from_slice(&0u32.to_le_bytes());
    std::fs::write(dir.join("u.wav"), &b).unwrap();
    assert_eq!(mixengine::source::open(&dir.join("u.wav")).unwrap().frames(), 1000);
}

#[test]
fn an_opus_file_missing_a_page_keeps_what_follows_in_place() {
    use mixengine::encode::{create, Encoding, ExportFormat};
    if mixengine::encode::opus_encoder().is_none() || !source::opus_decoder() {
        eprintln!("skipped: no libopusenc or libopusfile");
        return;
    }
    let dir = tmp_dir("opus_hole");
    let frames = 48000 * 4;
    let whole = dir.join("whole.opus");
    let l: Vec<f32> = (0..frames).map(|n| sine48(0, n) as f32 / 8388608.0).collect();
    let r: Vec<f32> = (0..frames).map(|n| sine48(1, n) as f32 / 8388608.0).collect();
    let format = ExportFormat { encoding: Encoding::Opus { kbps: 160 }, dither: false };
    let mut w = create(&whole, 48000, 2, frames, &format).unwrap();
    w.write(&l, &r).unwrap();
    w.finish().unwrap();
    // A page in the middle taken out (a file damaged: Ogg pages start
    // with "OggS")
    let bytes = std::fs::read(&whole).unwrap();
    let pages: Vec<usize> = (0..bytes.len() - 4).filter(|&i| &bytes[i..i + 4] == b"OggS").collect();
    assert!(pages.len() > 6, "{} pages", pages.len());
    let k = pages.len() / 2;
    let mut cut = bytes[..pages[k]].to_vec();
    cut.extend_from_slice(&bytes[pages[k + 1]..]);
    let path = dir.join("hole.opus");
    std::fs::write(&path, cut).unwrap();
    let mut s = source::open(&path).unwrap();
    let total = s.frames();
    let mut bufs = vec![vec![0f32; total as usize + 10]; 2];
    let mut refs: Vec<&mut [f32]> = bufs.iter_mut().map(|b| b.as_mut_slice()).collect();
    let n = s.read(&mut refs).unwrap() as u64;
    assert_eq!(n, total, "read {n} of {total}");
    // The last second where it was: in place after the hole
    let p = total - 48000;
    let got: Vec<Vec<f32>> = bufs.iter().map(|b| b[p as usize..p as usize + 2000].to_vec()).collect();
    assert_eq!(best_lags(&got, p, frames, sine48), [0, 0], "after the hole");
}

#[test]
fn a_flac_cut_short_with_its_length_in_the_header_reads_and_seeks_up_to_its_end() {
    // An interrupted copy: the header says the whole length, the frames
    // stop half way.  Its length is what it holds: read, seeked, and
    // resampled (which seeks within it) without an error
    let dir = tmp_dir("flac_cut_stated");
    let frames: u64 = 480_000;
    let wav = dir.join("hum.wav");
    let flac = dir.join("hum.flac");
    write_wav24(&wav, 2, 48000, frames, hum);
    let st = std::process::Command::new("flac")
        .args(["-s", "-f", "-5", "-o"]).arg(&flac).arg(&wav)
        .status().expect("flac tool missing");
    assert!(st.success());
    let b = std::fs::read(&flac).unwrap();
    let path = dir.join("cut.flac");
    std::fs::write(&path, &b[..b.len() / 2]).unwrap();
    let mut s = source::open(&path).unwrap();
    let n = s.frames();
    assert!(n > frames / 3 && n < frames * 2 / 3, "{n} frames");
    let all = read_at(s.as_mut(), 0, frames as usize);
    assert_eq!(all[0].len() as u64, n);
    assert_eq!(read_at(s.as_mut(), n - 10, 100)[0].len(), 10);
    assert!(s.seek(n + 1000).is_ok());
    let mut r = mixengine::engine::open_at_rate(&path, 44100).unwrap();
    let m = r.frames();
    let got = read_at(r.as_mut(), 0, m as usize + 1000);
    assert!((got[0].len() as i64 - m as i64).abs() <= 1, "{} of {m}", got[0].len());
    // Whole: its length as the header says
    assert_eq!(source::open(&flac).unwrap().frames(), frames);
}
