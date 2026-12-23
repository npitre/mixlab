// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The engine's effects against ecasound's, on the same input: ecasound
//! renders float WAV files, compared sample by sample.  Skipped without
//! ecasound.
//!
//! Within TOLERANCE, not to the bit: builds of ecasound differ in the
//! order of their float operations (the filters' rounding, far below
//! hearing), while a real mistake (a coefficient, a parameter on the
//! wrong control, the LADSPA host) differs by 0.1 or more.

mod common;

use std::path::Path;
use std::process::Command;

use common::*;
use mixengine::effects::{Chain, EffectSpec, new_buffers, MAX_FRAMES};
use mixengine::source;

/// The largest difference accepted: -60 dB, inaudible under the signal
const TOLERANCE: f32 = 1e-3;

fn noise(c: usize, n: u64) -> i32 {
    let mut x = n.wrapping_mul(6364136223846793005).wrapping_add(c as u64 * 1442695040888963407 + 1);
    x ^= x >> 33;
    x = x.wrapping_mul(0xff51afd7ed558ccd);
    x ^= x >> 29;
    // Noise, with louder passages to exercise compressors and limiters
    let level = if (n / 20000) % 3 == 1 { 0.9 } else { 0.2 };
    ((x as i64 as f64 / i64::MAX as f64) * level * 8388607.0) as i32
}

fn read_all(path: &Path) -> Vec<Vec<f32>> {
    let mut s = source::open(path).unwrap();
    let n = s.frames() as usize;
    let mut bufs = vec![vec![0f32; n]; s.channels()];
    let mut refs: Vec<&mut [f32]> = bufs.iter_mut().map(|b| b.as_mut_slice()).collect();
    assert_eq!(s.read(&mut refs).unwrap(), n);
    bufs
}

/// ecasound's WAV reader refuses WAVE_FORMAT_EXTENSIBLE: it gets a FLAC
/// copy of the input (same samples, read through libsndfile)
fn ecasound(input: &Path, output: &Path, ops: &[&str]) -> bool {
    let flac = input.with_extension("flac");
    if !flac.exists() {
        flac_encode(input, &flac);
    }
    let Ok(st) = Command::new("ecasound")
        .env("LADSPA_PATH", "/usr/lib64/ladspa:/usr/lib/ladspa:/usr/local/lib64/ladspa:/usr/local/lib/ladspa")
        .args(["-q", "-z:mixmode,sum", "-a:1", "-i"]).arg(&flac).args(ops)
        .args(["-f:f32_le,2,48000", "-o"]).arg(output)
        .status() else { return false };
    st.success()
}

/// Run a chain over the whole input the way the mixer does (blocks of
/// MAX_FRAMES); a mono result goes to both sides
fn engine(input: &[Vec<f32>], specs: &[EffectSpec]) -> Vec<Vec<f32>> {
    let ch = input.len();
    let mut chain = Chain::new(specs, ch, 48000);
    let n = input[0].len();
    let mut out = vec![vec![0f32; n]; 2];
    let mut bufs = new_buffers();
    let mut at = 0;
    while at < n {
        let k = (n - at).min(MAX_FRAMES);
        for c in 0..ch {
            bufs[c][..k].copy_from_slice(&input[c][at..at + k]);
        }
        let och = chain.process(&mut bufs, &[(at as u64, k)]);
        for c in 0..2 {
            out[c][at..at + k].copy_from_slice(&bufs[c.min(och - 1)][..k]);
        }
        at += k;
    }
    out
}

/// Whether ecasound clamps what it writes to [-1, 1], as releases up to
/// 2.9.3 do (later ones write float files as they are): found by asking
/// it for a sample over 1
fn ecasound_clamps() -> bool {
    use std::sync::OnceLock;
    static CLAMPS: OnceLock<bool> = OnceLock::new();
    *CLAMPS.get_or_init(|| {
        let dir = tmp_dir("parity_clamps");
        let input = dir.join("in.wav");
        write_wav24(&input, 1, 48000, 4800, |_, _| 6_000_000);
        let output = dir.join("out.wav");
        assert!(ecasound(&input, &output, &["-chcopy:1,2", "-eadb:12"]));
        let peak = read_all(&output)[0].iter().fold(0f32, |m, x| m.max(x.abs()));
        peak <= 1.0
    })
}

/// The largest difference between ecasound's samples and ours (ours
/// clamped to [-1, 1] first when ecasound clamps)
fn compare(name: &str, eca: &[Vec<f32>], ours: &[Vec<f32>]) -> f32 {
    let clamps = ecasound_clamps();
    let mut worst = 0f32;
    for c in 0..2 {
        assert_eq!(eca[c].len(), ours[c].len(), "{name}: length");
        for (a, b) in eca[c].iter().zip(&ours[c]) {
            let b = if clamps { b.clamp(-1.0, 1.0) } else { *b };
            worst = worst.max((a - b).abs());
        }
    }
    println!("{name}: largest difference {worst:e}");
    worst
}

fn have_ecasound() -> bool {
    Command::new("ecasound").arg("--version").output().is_ok()
}

#[test]
fn builtins_match_ecasound() {
    if !have_ecasound() {
        eprintln!("ecasound not found, skipped");
        return;
    }
    let dir = tmp_dir("parity_builtins");
    for (channels, label) in [(1, "mono"), (2, "stereo")] {
        let input = dir.join(format!("{label}.wav"));
        write_wav24(&input, channels, 48000, 100_000, noise);
        let output = dir.join(format!("{label}-eca.wav"));
        let mut ops = vec![];
        if channels == 1 {
            ops.push("-chcopy:1,2");
        }
        ops.extend(["-eadb:-6", "-efh:120", "-efl:5000", "-epp:30", "-eadb:9", "-eal:50"]);
        assert!(ecasound(&input, &output, &ops));
        let specs = [
            EffectSpec::new("gain", &[-6.0]),
            EffectSpec::new("highpass", &[120.0]),
            EffectSpec::new("lowpass", &[5000.0]),
            EffectSpec::new("pan", &[30.0]),
            EffectSpec::new("gain", &[9.0]),
            EffectSpec::new("clip", &[50.0]),
        ];
        let ours = engine(&read_all(&input), &specs);
        let worst = compare(label, &read_all(&output), &ours);
        assert!(worst < TOLERANCE, "{label} differs from ecasound by {worst}");
    }
}

#[test]
fn ladspa_plugins_match_ecasound() {
    if !have_ecasound() {
        eprintln!("ecasound not found, skipped");
        return;
    }
    let dir = tmp_dir("parity_ladspa");
    // The plugins of a real concert project, with its settings
    let cases: [(&str, &str, &[f32]); 3] = [
        ("sc4", "-el:sc4,0,10,200,-35,12,1,20", &[0.0, 10.0, 200.0, -35.0, 12.0, 1.0, 20.0]),
        ("hardLimiter", "-el:hardLimiter,-6,1,0", &[-6.0, 1.0, 0.0]),
        ("zita-reverb", "-el:zita-reverb,0.06,200,3,3,6000,200,0,2500,0,0.5",
         &[0.06, 200.0, 3.0, 3.0, 6000.0, 200.0, 0.0, 2500.0, 0.0, 0.5]),
    ];
    for channels in [1, 2] {
        let input = dir.join(format!("in{channels}.wav"));
        write_wav24(&input, channels, 48000, 100_000, noise);
        let samples = read_all(&input);
        for (label, op, params) in cases {
            let output = dir.join(format!("{label}-{channels}.wav"));
            let mut ops = vec![];
            if channels == 1 {
                ops.push("-chcopy:1,2");
            }
            ops.push(op);
            assert!(ecasound(&input, &output, &ops));
            let ours = engine(&samples, &[EffectSpec::new(&format!("ladspa:{label}"), params)]);
            let worst = compare(&format!("{label} ({channels} ch)"), &read_all(&output), &ours);
            assert!(worst < TOLERANCE, "{label} with {channels} channels differs by {worst}");
        }
    }
}

#[test]
fn each_builtin_against_ecasound() {
    if !have_ecasound() {
        return;
    }
    let dir = tmp_dir("parity_each");
    let input = dir.join("mono.wav");
    write_wav24(&input, 1, 48000, 100_000, noise);
    let samples = read_all(&input);
    let cases: [(&str, &str, f32); 5] = [("-eadb:-6", "gain", -6.0), ("-efh:120", "highpass", 120.0),
        ("-efl:5000", "lowpass", 5000.0), ("-epp:30", "pan", 30.0), ("-eal:50", "clip", 50.0)];
    let mut bad = Vec::new();
    for (op, kind, v) in cases {
        let output = dir.join(format!("{kind}.wav"));
        assert!(ecasound(&input, &output, &["-chcopy:1,2", op]));
        let ours = engine(&samples, &[EffectSpec::new(kind, &[v])]);
        if compare(kind, &read_all(&output), &ours) >= TOLERANCE {
            bad.push(kind);
        }
    }
    assert!(bad.is_empty(), "differ from ecasound: {bad:?}");
}
