// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Test helpers: generated audio files

#![allow(dead_code)]

use std::fs::File;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::Command;

pub fn tmp_dir(test: &str) -> PathBuf {
    let dir = Path::new(env!("CARGO_TARGET_TMPDIR")).join(test);
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

/// 24-bit integer sample value of channel c at frame n: a ramp
pub fn ramp24(c: usize, n: u64) -> i32 {
    let v = (n as i64 * 2 + c as i64 * 1000) % (1 << 23);
    v as i32
}

/// Write a 24-bit PCM WAV file with sample(c, n) as integer values
pub fn write_wav24(path: &Path, channels: usize, rate: u32, frames: u64,
                   sample: impl Fn(usize, u64) -> i32) {
    let data_len = frames * channels as u64 * 3;
    let mut b: Vec<u8> = Vec::with_capacity(44 + data_len as usize);
    b.extend(b"RIFF");
    b.extend(((60 + data_len) as u32).to_le_bytes());
    // WAVE_FORMAT_EXTENSIBLE, as tools expect for 24 bits
    b.extend(b"WAVEfmt ");
    b.extend(40u32.to_le_bytes());
    b.extend(0xFFFEu16.to_le_bytes());
    b.extend((channels as u16).to_le_bytes());
    b.extend(rate.to_le_bytes());
    b.extend((rate * channels as u32 * 3).to_le_bytes());
    b.extend((channels as u16 * 3).to_le_bytes());
    b.extend(24u16.to_le_bytes());
    b.extend(22u16.to_le_bytes());
    b.extend(24u16.to_le_bytes());
    b.extend((if channels == 1 { 4u32 } else { 3u32 }).to_le_bytes());
    // KSDATAFORMAT_SUBTYPE_PCM
    b.extend([1, 0, 0, 0, 0, 0, 0x10, 0, 0x80, 0, 0, 0xAA, 0, 0x38, 0x9B, 0x71]);
    b.extend(b"data");
    b.extend((data_len as u32).to_le_bytes());
    for n in 0..frames {
        for c in 0..channels {
            b.extend(&sample(c, n).to_le_bytes()[0..3]);
        }
    }
    File::create(path).unwrap().write_all(&b).unwrap();
}

/// Encode a WAV file with the flac tool
pub fn flac_encode(wav: &Path, flac: &Path) {
    let st = Command::new("flac").args(["-s", "-f", "-o"]).arg(flac).arg(wav)
        .status().expect("flac tool missing");
    assert!(st.success());
}

/// Encode a WAV file with the lame tool
pub fn mp3_encode(wav: &Path, mp3: &Path) {
    let st = Command::new("lame").args(["--quiet", "-b", "192"]).arg(wav).arg(mp3)
        .status().expect("lame tool missing");
    assert!(st.success());
}
