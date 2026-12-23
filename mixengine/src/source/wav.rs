// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! WAV reader: PCM 8/16/24/32-bit integer and 32/64-bit float,
//! including WAVE_FORMAT_EXTENSIBLE; also the 64-bit variants of WAV for
//! files past 4 GB (RF64, BW64 and Sony Wave64)

use std::fs::File;
use std::io::{BufReader, Read, Seek, SeekFrom};
use std::path::Path;

use super::Source;
use crate::bail;
use crate::error::Result;

#[derive(Clone, Copy, Debug, PartialEq)]
enum Format {
    Int(u16),
    Float(u16),
}

pub struct WavSource {
    file: BufReader<File>,
    format: Format,
    channels: usize,
    rate: u32,
    frames: u64,
    data_start: u64,
    block_align: usize,
    pos: u64,
    bytes: Vec<u8>,
}

fn u16le(b: &[u8]) -> u16 {
    u16::from_le_bytes([b[0], b[1]])
}

fn u32le(b: &[u8]) -> u32 {
    u32::from_le_bytes([b[0], b[1], b[2], b[3]])
}

/// How a file's chunks are laid out
#[derive(Clone, Copy, PartialEq)]
enum Layout {
    /// WAV: 4-letter tags, 32-bit sizes, chunks padded to 2 bytes
    Riff,
    /// RF64 (EBU Tech 3306) and BW64 (ITU-R BS.2088): as WAV, but a ds64
    /// chunk first holds the 64-bit sizes that do not fit in 32 bits
    Rf64,
    /// Sony Wave64: 16-byte GUIDs, 64-bit sizes that count the chunk's
    /// own header, chunks padded to 8 bytes
    W64,
}

/// What follows the 4 letters of a Wave64 chunk's GUID ("fmt ", "data"...)
const W64_TAIL: [u8; 12] = [0xF3, 0xAC, 0xD3, 0x11, 0x8C, 0xD1, 0x00, 0xC0, 0x4F, 0x8E, 0xDB,
                            0x8A];
/// A Wave64 file's first GUID ("riff", then a tail of its own)
const W64_RIFF: [u8; 16] = [b'r', b'i', b'f', b'f', 0x2E, 0x91, 0xCF, 0x11, 0xA5, 0xD6, 0x28,
                            0xDB, 0x04, 0xC1, 0x00, 0x00];

/// The next chunk's header: its 4-letter name (zeros for a Wave64 GUID
/// of another kind), its contents' size, and the padding after them;
/// None at the end of the file
fn next_chunk(file: &mut impl Read, layout: Layout) -> Option<([u8; 4], u64, u64)> {
    if layout == Layout::W64 {
        let mut h = [0u8; 24];
        file.read_exact(&mut h).ok()?;
        let id = if h[4..16] == W64_TAIL { h[0..4].try_into().unwrap() } else { [0; 4] };
        let total = u64::from_le_bytes(h[16..24].try_into().unwrap());
        Some((id, total.saturating_sub(24), (8 - total % 8) % 8))
    } else {
        let mut h = [0u8; 8];
        file.read_exact(&mut h).ok()?;
        let size = u32le(&h[4..8]) as u64;
        Some((h[0..4].try_into().unwrap(), size, size % 2))
    }
}

impl WavSource {
    /// A WAV, RF64, BW64 or Wave64 file, whatever its extension
    pub fn open(path: &Path) -> Result<Self> {
        let name = path.display();
        let mut file = BufReader::new(File::open(path)
            .map_err(|e| crate::error::Error(format!("{name}: {e}")))?);
        let mut header = [0u8; 12];
        file.read_exact(&mut header)?;
        let layout = match (&header[0..4], &header[8..12]) {
            (b"RIFF", b"WAVE") => Layout::Riff,
            (b"RF64" | b"BW64", b"WAVE") => Layout::Rf64,
            _ if header[..] == W64_RIFF[..12] => {
                let mut rest = [0u8; 28];
                file.read_exact(&mut rest)?;
                if rest[0..4] != W64_RIFF[12..] || &rest[12..16] != b"wave"
                    || rest[16..28] != W64_TAIL {
                    bail!("{name}: not a Wave64 file");
                }
                Layout::W64
            }
            _ => bail!("{name}: not a WAV, RF64 or Wave64 file"),
        };
        let mut fmt: Option<(Format, usize, u32, usize)> = None;
        // (RF64: the data chunk's size, from the ds64 chunk)
        let mut data64: Option<u64> = None;
        loop {
            let Some((id, size, pad)) = next_chunk(&mut file, layout) else {
                bail!("{name}: no data chunk");
            };
            match &id {
                b"ds64" if layout == Layout::Rf64 => {
                    if !(16..=1 << 20).contains(&size) {
                        bail!("{name}: bad ds64 chunk");
                    }
                    let mut b = vec![0u8; size as usize];
                    file.read_exact(&mut b)?;
                    data64 = Some(u64::from_le_bytes(b[8..16].try_into().unwrap()));
                    file.seek_relative(pad as i64)?;
                }
                b"fmt " => {
                    if size > 1 << 16 {
                        bail!("{name}: bad fmt chunk");
                    }
                    let mut b = vec![0u8; size as usize];
                    file.read_exact(&mut b)?;
                    if b.len() < 16 {
                        bail!("{name}: short fmt chunk");
                    }
                    let mut tag = u16le(&b[0..2]);
                    let channels = u16le(&b[2..4]) as usize;
                    let rate = u32le(&b[4..8]);
                    let block_align = u16le(&b[12..14]) as usize;
                    let bits = u16le(&b[14..16]);
                    if tag == 0xFFFE {
                        if b.len() < 26 {
                            bail!("{name}: short extensible fmt chunk");
                        }
                        // The sub-format GUID starts with the format tag
                        tag = u16le(&b[24..26]);
                    }
                    let format = match (tag, bits) {
                        (1, 8 | 16 | 24 | 32) => Format::Int(bits),
                        (3, 32 | 64) => Format::Float(bits),
                        _ => bail!("{name}: unsupported WAV format {tag} with {bits} bits"),
                    };
                    let width = match format {
                        Format::Int(b) | Format::Float(b) => b as usize / 8,
                    };
                    if channels == 0 || block_align != channels * width {
                        bail!("{name}: inconsistent WAV format");
                    }
                    fmt = Some((format, channels, rate, block_align));
                    file.seek_relative(pad as i64)?;
                }
                b"data" => {
                    let Some((format, channels, rate, block_align)) = fmt else {
                        bail!("{name}: data chunk before fmt chunk");
                    };
                    // (RF64: a size that does not fit says 0xFFFFFFFF,
                    // the real one in the ds64 chunk)
                    let size = match (layout, data64) {
                        (Layout::Rf64, Some(real)) if size == 0xFFFF_FFFF => real,
                        _ => size,
                    };
                    let data_start = file.stream_position()?;
                    let file_len = file.get_ref().metadata()?.len();
                    // Tolerate a truncated file or a placeholder size (0 or
                    // 0xFFFFFFFF: a recording never finalized)
                    let rest = file_len.saturating_sub(data_start);
                    let size = if size == 0 { rest } else { size.min(rest) };
                    return Ok(WavSource {
                        file,
                        format,
                        channels,
                        rate,
                        frames: size / block_align as u64,
                        data_start,
                        block_align,
                        pos: 0,
                        bytes: Vec::new(),
                    });
                }
                _ => {
                    let skip = size.checked_add(pad).and_then(|n| i64::try_from(n).ok());
                    let Some(skip) = skip else { bail!("{name}: bad chunk size") };
                    file.seek_relative(skip)?;
                }
            }
        }
    }
}

impl Source for WavSource {
    fn channels(&self) -> usize {
        self.channels
    }

    fn sample_rate(&self) -> u32 {
        self.rate
    }

    fn frames(&self) -> u64 {
        self.frames
    }

    fn position(&self) -> u64 {
        self.pos
    }

    fn seek(&mut self, frame: u64) -> Result<()> {
        let frame = frame.min(self.frames);
        self.file.seek(SeekFrom::Start(self.data_start + frame * self.block_align as u64))?;
        self.pos = frame;
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        let want = out[0].len();
        let n = (want as u64).min(self.frames - self.pos) as usize;
        self.bytes.resize(n * self.block_align, 0);
        self.file.read_exact(&mut self.bytes)?;
        let ch = self.channels;
        let b = &self.bytes;
        match self.format {
            Format::Int(8) => {
                for (c, o) in out.iter_mut().enumerate() {
                    for (i, s) in o[..n].iter_mut().enumerate() {
                        *s = (b[i * ch + c] as f32 - 128.0) / 128.0;
                    }
                }
            }
            Format::Int(16) => {
                for (c, o) in out.iter_mut().enumerate() {
                    for (i, s) in o[..n].iter_mut().enumerate() {
                        let k = (i * ch + c) * 2;
                        *s = i16::from_le_bytes([b[k], b[k + 1]]) as f32 / 32768.0;
                    }
                }
            }
            Format::Int(24) => {
                for (c, o) in out.iter_mut().enumerate() {
                    for (i, s) in o[..n].iter_mut().enumerate() {
                        let k = (i * ch + c) * 3;
                        let v = i32::from_le_bytes([0, b[k], b[k + 1], b[k + 2]]) >> 8;
                        *s = v as f32 / 8388608.0;
                    }
                }
            }
            Format::Int(_) => {
                for (c, o) in out.iter_mut().enumerate() {
                    for (i, s) in o[..n].iter_mut().enumerate() {
                        let k = (i * ch + c) * 4;
                        let v = i32::from_le_bytes([b[k], b[k + 1], b[k + 2], b[k + 3]]);
                        *s = (v as f64 / 2147483648.0) as f32;
                    }
                }
            }
            Format::Float(32) => {
                for (c, o) in out.iter_mut().enumerate() {
                    for (i, s) in o[..n].iter_mut().enumerate() {
                        let k = (i * ch + c) * 4;
                        *s = finite(f32::from_le_bytes([b[k], b[k + 1], b[k + 2], b[k + 3]]));
                    }
                }
            }
            Format::Float(_) => {
                for (c, o) in out.iter_mut().enumerate() {
                    for (i, s) in o[..n].iter_mut().enumerate() {
                        let k = (i * ch + c) * 8;
                        *s = finite(f64::from_le_bytes(b[k..k + 8].try_into().unwrap()) as f32);
                    }
                }
            }
        }
        self.pos += n as u64;
        Ok(n)
    }
}

/// A float file's NaN or infinity as silence: it would stick in every
/// filter after it (their state) and silence the track for good
fn finite(x: f32) -> f32 {
    if x.is_finite() { x } else { 0.0 }
}
