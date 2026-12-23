// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Benchmark on a real project: seek latency, decoding throughput, export
//! speed.
//!
//!     cargo run --release --example bench -- DIR [EXPORT_DIR]
//!
//! DIR holds the project's audio files (all .flac/.wav/.mp3, sorted by
//! name).  With EXPORT_DIR, also exports 5 minutes there (then deletes it).

use std::path::PathBuf;
use std::time::{Duration, Instant};

use mixengine::cache::PAGE;
use mixengine::engine::Engine;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let dir = PathBuf::from(args.get(1).expect("usage: bench DIR [EXPORT_DIR]"));
    let mut files: Vec<PathBuf> = std::fs::read_dir(&dir).unwrap()
        .map(|e| e.unwrap().path())
        .filter(|p| matches!(p.extension().and_then(|e| e.to_str()), Some("flac" | "wav" | "mp3")))
        .collect();
    files.sort();
    let mut engine = Engine::new(48000, 1 << 30, 2.0, 0);
    let t = Instant::now();
    let tracks = engine.set_tracks(&files.iter().map(mixengine::engine::TrackSpec::new).collect::<Vec<_>>()).unwrap();
    let channels: usize = tracks.iter().map(|t| t.channels).sum();
    println!("{} tracks, {} channels, {:.1} min, opened in {:.1} ms",
             tracks.len(), channels, engine.frames() as f64 / 48000.0 / 60.0,
             t.elapsed().as_secs_f64() * 1000.0);
    let (_, _, rows) = engine.cache_stats();
    println!("cache: {} rows = {:.1} min of project", rows,
             rows as f64 * PAGE as f64 / 48000.0 / 60.0);

    // Seek latency: time until the first row is complete for every track
    let mut lat = Vec::new();
    for k in 0..20u64 {
        let target = (k * 7919 * 48000 + 12345) % (engine.frames() - 48000 * 10);
        let t = Instant::now();
        engine.seek(target).unwrap();
        while !engine.ready(target, target + 512) {
            std::thread::sleep(Duration::from_micros(100));
        }
        lat.push(t.elapsed().as_secs_f64() * 1000.0);
        // Let the read-ahead finish before the next seek
        let t2 = Instant::now();
        while !engine.ready(target, target + 2 * 48000) && t2.elapsed() < Duration::from_secs(5) {
            std::thread::sleep(Duration::from_millis(1));
        }
    }
    lat.sort_by(|a, b| a.partial_cmp(b).unwrap());
    println!("seek until playable: median {:.1} ms, max {:.1} ms", lat[lat.len() / 2],
             lat[lat.len() - 1]);

    // Decoding throughput: fill the read-ahead for a long stretch
    let (decoded0, _, _) = engine.cache_stats();
    let t = Instant::now();
    let start = 48000 * 600;
    let mut pos = start;
    while pos < start + 48000 * 120 {
        engine.seek(pos).unwrap();
        while !engine.ready(pos, pos + 2 * 48000) {
            std::thread::sleep(Duration::from_micros(200));
        }
        pos += 48000 * 2;
    }
    let (decoded1, _, _) = engine.cache_stats();
    let secs = t.elapsed().as_secs_f64();
    let pages = decoded1 - decoded0;
    println!("decoding: {} pages in {:.2} s = {:.0}x real time for the whole project",
             pages, secs, (pages as f64 / tracks.len() as f64) * PAGE as f64 / 48000.0 / secs);

    if let Some(out) = args.get(2) {
        let out = PathBuf::from(out).join("bench_export.flac");
        let t = Instant::now();
        let range = (48000 * 300, 48000 * 600);
        engine.export(&out, Some(range), &mut |_| true).unwrap();
        let secs = t.elapsed().as_secs_f64();
        println!("export of 5 min: {:.2} s = {:.0}x real time, {:.1} MB",
                 secs, 300.0 / secs, std::fs::metadata(&out).unwrap().len() as f64 / 1e6);
        std::fs::remove_file(&out).unwrap();
    }
    let errors = engine.take_errors();
    if !errors.is_empty() {
        println!("errors: {errors:?}");
    }
}
