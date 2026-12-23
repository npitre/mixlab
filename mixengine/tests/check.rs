// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The plugin check (effects::check) on LADSPA effects with known faults
//! (tests/plugins/faulty.c).  The faults that take the process down
//! (crash, hang, crash when freed) are the caller's to catch: see MixLab's
//! tests/test_check_plugins.py.

mod common;

use std::path::PathBuf;
use std::process::Command;
use std::sync::OnceLock;
use std::sync::atomic::Ordering;
use std::time::Duration;

use mixengine::effects::{self, EffectSpec};
use mixengine::engine::{Engine, TrackSpec};
use mixengine::mixer::{BLOCK, unpack_nonfinite_at};

/// Build the faulty plugins and make them the only LADSPA ones this test
/// process sees (before the first scan).  None: no C compiler here.
fn faulty() -> Option<&'static PathBuf> {
    static DIR: OnceLock<Option<PathBuf>> = OnceLock::new();
    DIR.get_or_init(|| {
        // (a child of the_result_comes_before_the_effect_is_freed: the
        // parent's, not built again while sibling tests may be loading it)
        if let Ok(dir) = std::env::var("FAULTY_DIR") {
            std::env::set_var("LADSPA_PATH", &dir);
            return Some(PathBuf::from(dir));
        }
        let dir = PathBuf::from(env!("CARGO_TARGET_TMPDIR")).join("faulty-ladspa");
        std::fs::create_dir_all(&dir).unwrap();
        let src = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("tests/plugins/faulty.c");
        let built = Command::new("cc")
            .args(["-O2", "-shared", "-fPIC", "-o"]).arg(dir.join("faulty.so")).arg(src)
            .status().is_ok_and(|s| s.success());
        if !built {
            eprintln!("no C compiler: skipped");
            return None;
        }
        std::env::set_var("LADSPA_PATH", &dir);
        Some(dir)
    }).as_ref()
}

fn check(kind: &str) -> String {
    let mut out = None;
    effects::check::check(kind, 48000, |line| out = Some(line.to_string()));
    out.expect("a result line")
}

#[test]
fn a_sound_effect_is_ok() {
    if faulty().is_none() {
        return;
    }
    let line = check("ladspa:faulty_ok");
    assert!(line.starts_with("OK ladspa:faulty_ok: rms "), "{line}");
    assert!(check("lowpass").starts_with("OK lowpass: "));
}

#[test]
fn faults_found_in_process_are_named() {
    if faulty().is_none() {
        return;
    }
    for (label, status) in [("nan", "NAN"), ("blowup", "BLOWUP"), ("silent", "SILENT"),
                            ("refuse", "REFUSED")] {
        let kind = format!("ladspa:faulty_{label}");
        let line = check(&kind);
        assert!(line.starts_with(&format!("{status} {kind}: ")), "{line}");
    }
    assert!(check("ladspa:faulty_nan").contains("non-finite output at 0.00s (phase 0)"));
}

#[test]
fn an_unknown_effect_is_an_error() {
    if faulty().is_none() {
        return;
    }
    let line = check("ladspa:no_such_plugin");
    assert!(line.starts_with("ERROR ladspa:no_such_plugin: "), "{line}");
    assert!(check("nonsense").starts_with("ERROR nonsense: "));
}

#[test]
fn the_result_comes_before_the_effect_is_freed() {
    if faulty().is_none() {
        return;
    }
    // The line is reported while the effect still exists: checked by a
    // crash in its destructor not preventing the report (in a child: the
    // crash is real)
    let exe = std::env::current_exe().unwrap();
    let out = Command::new(exe)
        .env("FAULTY_DIR", faulty().unwrap())
        .args(["--exact", "cleanup_crash_child", "--nocapture", "--include-ignored"])
        .env("FAULTY_CHILD", "1")
        .output().unwrap();
    let stdout = String::from_utf8_lossy(&out.stdout);
    assert!(!out.status.success());
    assert!(stdout.contains("RESULT OK ladspa:faulty_cleanup_crash: "), "{stdout}");
}

#[test]
#[ignore = "run by the_result_comes_before_the_effect_is_freed"]
fn cleanup_crash_child() {
    if std::env::var("FAULTY_CHILD").is_err() || faulty().is_none() {
        return;
    }
    effects::check::check("ladspa:faulty_cleanup_crash", 48000, |line| {
        use std::io::Write;
        println!("RESULT {line}");
        let _ = std::io::stdout().flush();
    });
}


#[test]
fn the_engine_says_which_effect_of_which_track_made_non_finite_samples() {
    if faulty().is_none() {
        return;
    }
    let dir = common::tmp_dir("nonfinite");
    let small = |c: usize, n: u64| common::ramp24(c, n) / 64;
    common::write_wav24(&dir.join("a.wav"), 1, 48000, 100_000, small);
    common::write_wav24(&dir.join("b.wav"), 1, 48000, 100_000, small);
    let mut e = Engine::new(48000, 64 << 20, 1.0, 2);
    e.set_tracks(&[TrackSpec::new(dir.join("a.wav")), TrackSpec::new(dir.join("b.wav"))])
        .unwrap();
    let status = e.status().unwrap();
    assert_eq!(unpack_nonfinite_at(status.nonfinite_at.load(Ordering::Relaxed)), None);
    // Track 1's third effect gives NaN: replaced with silence, counted,
    // and said to be its
    e.set_effects(1, vec![EffectSpec::new("gain", &[0.0]), EffectSpec::new("ladspa:faulty_ok", &[1.0]),
                          EffectSpec::new("ladspa:faulty_nan", &[1.0])]).unwrap();
    e.play().unwrap();
    let (mut l, mut r) = (vec![0f32; BLOCK], vec![0f32; BLOCK]);
    for _ in 0..20 {
        assert!(e.wait_ready(2 * BLOCK as u64, Duration::from_secs(5)));
        e.process(&mut l, &mut r).unwrap();
        assert!(l.iter().chain(&r).all(|x| x.is_finite()));
    }
    assert!(status.nonfinite.load(Ordering::Relaxed) > 0);
    assert_eq!(unpack_nonfinite_at(status.nonfinite_at.load(Ordering::Relaxed)), Some((1, 2)));
}
