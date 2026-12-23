// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Run an audio file through an effect at its defaults, into a 32-bit
//! float WAV, to compare the engine's plugin hosting with other hosts
//! (tools/compare-plugin-hosts.py):
//!
//!     cargo run --release --example render_effect -- KIND IN OUT [BLOCK]
//!
//! BLOCK: frames per process call (MAX_FRAMES by default; 1 to match
//! lv2apply).  (The plugin check is mixlab-check-plugins.)

use mixengine::effects::{self, MAX_FRAMES};

const RATE: u32 = 48000;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() != 3 && args.len() != 4 {
        eprintln!("usage: render_effect KIND IN OUT [BLOCK]");
        std::process::exit(2);
    }
    let block = args.get(3).and_then(|b| b.parse().ok()).unwrap_or(MAX_FRAMES);
    if let Err(e) = render(&args[0], &args[1], &args[2], block.clamp(1, MAX_FRAMES)) {
        eprintln!("{e}");
        std::process::exit(1);
    }
}

/// IN through the effect at its defaults, into OUT (float WAV)
fn render(kind: &str, input: &str, output: &str, block: usize) -> Result<(), String> {
    let mut src = mixengine::source::open(std::path::Path::new(input)).map_err(|e| e.to_string())?;
    let ch = src.channels();
    let frames = src.frames() as usize;
    let mut planes = vec![vec![0f32; frames]; ch];
    {
        let mut refs: Vec<&mut [f32]> = planes.iter_mut().map(|p| &mut p[..]).collect();
        let mut done = 0;
        while done < frames {
            let mut part: Vec<&mut [f32]> = refs.iter_mut().map(|p| &mut p[done..]).collect();
            let n = src.read(&mut part).map_err(|e| e.to_string())?;
            if n == 0 {
                break;
            }
            done += n;
        }
    }
    let mut effect = effects::create(kind, ch, RATE).map_err(|e| e.to_string())?;
    let out_ch = effect.channels_out();
    let mut out = vec![vec![0f32; frames]; out_ch];
    let mut bufs = effects::new_buffers();
    let mut f = 0;
    while f < frames {
        let n = block.min(frames - f);
        for c in 0..ch {
            bufs[c][..n].copy_from_slice(&planes[c][f..f + n]);
        }
        effect.process(&mut bufs, 0..n);
        for c in 0..out_ch {
            out[c][f..f + n].copy_from_slice(&bufs[c][..n]);
        }
        f += n;
    }
    // WAVE_FORMAT_IEEE_FLOAT
    let mut w = Vec::new();
    let data = (frames * out_ch * 4) as u32;
    w.extend_from_slice(b"RIFF");
    w.extend_from_slice(&(36 + data).to_le_bytes());
    w.extend_from_slice(b"WAVEfmt ");
    w.extend_from_slice(&16u32.to_le_bytes());
    w.extend_from_slice(&3u16.to_le_bytes());
    w.extend_from_slice(&(out_ch as u16).to_le_bytes());
    w.extend_from_slice(&RATE.to_le_bytes());
    w.extend_from_slice(&(RATE * out_ch as u32 * 4).to_le_bytes());
    w.extend_from_slice(&((out_ch * 4) as u16).to_le_bytes());
    w.extend_from_slice(&32u16.to_le_bytes());
    w.extend_from_slice(b"data");
    w.extend_from_slice(&data.to_le_bytes());
    for i in 0..frames {
        for channel in &out[..out_ch] {
            w.extend_from_slice(&channel[i].to_le_bytes());
        }
    }
    std::fs::write(output, w).map_err(|e| e.to_string())
}
