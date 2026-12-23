// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Decode an audio file with the engine's own decoders and print its
//! format and an MD5 of its samples as 24-bit integers (little-endian,
//! interleaved: the same as FLAC's MD5), to compare with other tools.
//!
//!     cargo run --release --example decode -- FILE...

use std::path::Path;

fn main() {
    for arg in std::env::args().skip(1) {
        let mut s = match mixengine::source::open(Path::new(&arg)) {
            Ok(s) => s,
            Err(e) => {
                println!("{arg}: {e}");
                continue;
            }
        };
        let ch = s.channels();
        let mut ctx = md5::Context::new();
        let mut bufs = vec![vec![0f32; 65536]; ch];
        let mut total = 0u64;
        let mut bytes = Vec::with_capacity(65536 * ch * 3);
        loop {
            let mut refs: Vec<&mut [f32]> = bufs.iter_mut().map(|b| b.as_mut_slice()).collect();
            let n = s.read(&mut refs).unwrap();
            if n == 0 {
                break;
            }
            bytes.clear();
            for i in 0..n {
                for b in &bufs {
                    let v = (b[i] * 8388608.0).round() as i32;
                    bytes.extend_from_slice(&v.to_le_bytes()[..3]);
                }
            }
            ctx.consume(&bytes);
            total += n as u64;
        }
        println!("{arg}: {ch} ch, {} Hz, {total} frames, md5 {:x}", s.sample_rate(), ctx.compute());
    }
}
