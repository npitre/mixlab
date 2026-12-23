// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Play part of a project through PipeWire, optionally looping.
//!
//!     cargo run --release --example play -- DIR START END SECONDS [loop] [DEVICE]
//!
//! START/END in seconds.  DEVICE: the PipeWire sink to play to, by node
//! name (see `pw-cli ls Node`; default: PipeWire's default sink); "none"
//! plays silently.

use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::time::{Duration, Instant};

use mixengine::engine::{Engine, frames};
use mixengine::mixer::LoopKind;

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let dir = PathBuf::from(&a[1]);
    let (start, end, secs): (f64, f64, f64) = (a[2].parse().unwrap(), a[3].parse().unwrap(),
                                               a[4].parse().unwrap());
    let looping = a.get(5).is_some_and(|s| s == "loop");
    let target = match a.get(6).map(String::as_str) {
        Some("none") => None,
        Some(t) => Some(t.to_string()),
        None => Some(String::new()),
    };
    let mut files: Vec<PathBuf> = std::fs::read_dir(&dir).unwrap().map(|e| e.unwrap().path())
        .filter(|p| matches!(p.extension().and_then(|e| e.to_str()), Some("flac" | "wav" | "mp3")))
        .collect();
    files.sort();
    let mut e = Engine::new(48000, 1 << 30, 2.0, 0);
    e.set_tracks(&files.iter().map(mixengine::engine::TrackSpec::new).collect::<Vec<_>>()).unwrap();
    e.start_output("mixengine", target.as_deref()).unwrap();
    let (s, t) = (frames(start, 48000), frames(end, 48000));
    if looping {
        e.set_loop(Some((s, t)), LoopKind::Exact).unwrap();
    }
    e.seek(s).unwrap();
    std::thread::sleep(Duration::from_millis(300));
    e.play().unwrap();
    let status = e.status().unwrap();
    let t0 = Instant::now();
    while t0.elapsed().as_secs_f64() < secs && !status.ended.load(Ordering::Relaxed) {
        std::thread::sleep(Duration::from_millis(50));
        if !looping && status.position.load(Ordering::Relaxed) >= t {
            break;
        }
    }
    e.stop().unwrap();
    std::thread::sleep(Duration::from_millis(100));
    println!("pauses: {}, limiter clips: {}, errors: {:?}",
             status.pauses.load(Ordering::Relaxed), status.clips.load(Ordering::Relaxed),
             e.take_errors());
}
