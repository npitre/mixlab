// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! FLAC decoding with libFLAC
//!
//! A file whose header gives no length (a take cut short by a crash or a
//! power cut: libFLAC writes the length when it finishes) is read up to
//! its last complete frame: found from the end of the file, each frame
//! carrying its own position and checksums (see complete_length).

use std::ffi::{CString, c_void};
use std::path::Path;
use std::ptr;

use super::Source;
use crate::bail;
use crate::error::Result;
use crate::ffi::*;

/// What the decoder's write callback fills
struct Decoded {
    /// Decoded frames not consumed yet, per channel
    pending: Vec<Vec<f32>>,
    /// Consumed part of pending
    offset: usize,
    /// From the STREAMINFO block: channels, rate, bits per sample, frames
    /// (0: not known), block size (the largest)
    info: Option<(usize, u32, u32, u64, u32)>,
}

pub struct FlacSource {
    dec: *mut FLAC__StreamDecoder,
    decoded: Box<Decoded>,
    channels: usize,
    rate: u32,
    frames: u64,
    pos: u64,
}

// The decoder is only ever used by one thread at a time
unsafe impl Send for FlacSource {}

unsafe extern "C" fn write_cb(
    _dec: *const FLAC__StreamDecoder,
    frame: *const FLAC__Frame,
    buffer: *const *const FLAC__int32,
    client: *mut c_void,
) -> FLAC__StreamDecoderWriteStatus {
    unsafe {
        let d = &mut *(client as *mut Decoded);
        let n = (*frame).header.blocksize as usize;
        // A frame may disagree with the stream info (two FLAC files
        // joined): take its own bit depth, and its channels as far as it
        // has them (a mono frame in a stereo stream feeds both)
        let (channels, bits) = ((*frame).header.channels as usize,
                                (*frame).header.bits_per_sample);
        if channels == 0 || !(1..=32).contains(&bits) || buffer.is_null() {
            return FLAC__STREAM_DECODER_WRITE_STATUS_ABORT;
        }
        let scale = 1.0 / (1u64 << (bits - 1)) as f32;
        if d.offset == d.pending[0].len() {
            for p in d.pending.iter_mut() {
                p.clear();
            }
            d.offset = 0;
        }
        for (c, p) in d.pending.iter_mut().enumerate() {
            let src = *buffer.add(c.min(channels - 1));
            if src.is_null() {
                return FLAC__STREAM_DECODER_WRITE_STATUS_ABORT;
            }
            let src = std::slice::from_raw_parts(src, n);
            p.extend(src.iter().map(|&v| v as f32 * scale));
        }
    }
    FLAC__STREAM_DECODER_WRITE_STATUS_CONTINUE
}

unsafe extern "C" fn metadata_cb(
    _dec: *const FLAC__StreamDecoder,
    metadata: *const FLAC__StreamMetadata,
    client: *mut c_void,
) {
    unsafe {
        if (*metadata).type_ == FLAC__METADATA_TYPE_STREAMINFO {
            let si = &(*metadata).data.stream_info;
            let d = &mut *(client as *mut Decoded);
            d.info = Some((si.channels as usize, si.sample_rate, si.bits_per_sample,
                           si.total_samples, si.max_blocksize));
        }
    }
}

unsafe extern "C" fn error_cb(
    _dec: *const FLAC__StreamDecoder,
    _status: FLAC__StreamDecoderErrorStatus,
    _client: *mut c_void,
) {
    // Lost sync or bad frame: libFLAC skips to the next frame by itself
}

impl FlacSource {
    pub fn open(path: &Path) -> Result<Self> {
        let name = path.display().to_string();
        let cpath = CString::new(path.as_os_str().as_encoded_bytes())
            .map_err(|_| crate::error::Error(format!("{name}: bad file name")))?;
        let dec = unsafe { FLAC__stream_decoder_new() };
        if dec.is_null() {
            bail!("{name}: cannot create a FLAC decoder");
        }
        // Built first so that Drop releases the decoder on errors.  The
        // callbacks get the address of the boxed Decoded, which stays put.
        let mut source = FlacSource {
            dec,
            decoded: Box::new(Decoded { pending: Vec::new(), offset: 0, info: None }),
            channels: 0,
            rate: 0,
            frames: 0,
            pos: 0,
        };
        let client = &mut *source.decoded as *mut Decoded as *mut c_void;
        unsafe {
            if FLAC__stream_decoder_init_file(dec, cpath.as_ptr(), Some(write_cb), Some(metadata_cb),
                                              Some(error_cb), client)
                != FLAC__STREAM_DECODER_INIT_STATUS_OK
            {
                bail!("{name}: cannot open as FLAC");
            }
            if FLAC__stream_decoder_process_until_end_of_metadata(dec) == 0 {
                bail!("{name}: cannot read FLAC metadata");
            }
            let (channels, rate, bits, mut frames, blocksize) =
                source.decoded.info.unwrap_or_default();
            if channels > 0 && bits > 0 {
                // (where the frames start: right after the metadata)
                let mut first: u64 = 0;
                FLAC__stream_decoder_get_decode_position(dec, &mut first);
                let whole = complete_length(path, first, blocksize)
                    .map_err(|e| crate::error::Error(format!("{name}: {e}")))?;
                frames = match (frames, whole) {
                    // (no length in the header: a take cut short)
                    (0, whole) => whole.unwrap_or(0),
                    // (a length, and fewer frames: a file cut short, an
                    // interrupted copy; seeking past its end would fail)
                    (stated, Some(whole)) if whole > 0 && whole < stated => whole,
                    (stated, _) => stated,
                };
            }
            source.channels = channels;
            source.rate = rate;
            source.frames = frames;
            if source.frames == 0 || source.channels == 0 || bits == 0 {
                bail!("{name}: FLAC stream without length or format");
            }
            source.decoded.pending = vec![Vec::new(); source.channels];
        }
        Ok(source)
    }

    fn available(&self) -> usize {
        self.decoded.pending[0].len() - self.decoded.offset
    }
}

impl Drop for FlacSource {
    fn drop(&mut self) {
        unsafe {
            FLAC__stream_decoder_finish(self.dec);
            FLAC__stream_decoder_delete(self.dec);
        }
        self.dec = ptr::null_mut();
    }
}

/// The position after an error: not a frame, so the next user seeks
const LOST: u64 = u64::MAX;

impl Source for FlacSource {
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
        for p in self.decoded.pending.iter_mut() {
            p.clear();
        }
        self.decoded.offset = 0;
        let frame = frame.min(self.frames);
        self.pos = frame;
        if frame == self.frames {
            return Ok(());
        }
        // The next frames delivered start exactly at the target sample
        if unsafe { FLAC__stream_decoder_seek_absolute(self.dec, frame) } == 0 {
            unsafe {
                FLAC__stream_decoder_flush(self.dec);
            }
            // Nowhere known: the next read seeks again
            self.pos = LOST;
            bail!("FLAC seek to frame {frame} failed");
        }
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        let want = out[0].len();
        let mut done = 0;
        while done < want && self.pos < self.frames {
            if self.available() == 0 {
                let ok = unsafe { FLAC__stream_decoder_process_single(self.dec) };
                let state = unsafe { FLAC__stream_decoder_get_state(self.dec) };
                if ok == 0 {
                    self.pos = LOST;
                    bail!("FLAC decoding error (state {state})");
                }
                if self.available() == 0 {
                    if state == FLAC__STREAM_DECODER_END_OF_STREAM {
                        break;
                    }
                    continue;
                }
            }
            let n = self.available().min(want - done);
            let off = self.decoded.offset;
            for (o, p) in out.iter_mut().zip(&self.decoded.pending) {
                o[done..done + n].copy_from_slice(&p[off..off + n]);
            }
            self.decoded.offset += n;
            done += n;
            self.pos += n as u64;
        }
        Ok(done)
    }
}

// ----------------------------------------------------------------------
// The length of a file whose header does not give it
// ----------------------------------------------------------------------

/// CRC-8 of FLAC's frame headers (polynomial 0x07)
fn crc8(data: &[u8]) -> u8 {
    data.iter().fold(0u8, |mut crc, &b| {
        crc ^= b;
        for _ in 0..8 {
            crc = if crc & 0x80 != 0 { (crc << 1) ^ 0x07 } else { crc << 1 };
        }
        crc
    })
}

/// CRC-16 of FLAC's frames, header to the end (polynomial 0x8005)
fn crc16(data: &[u8]) -> u16 {
    data.iter().fold(0u16, |mut crc, &b| {
        crc ^= (b as u16) << 8;
        for _ in 0..8 {
            crc = if crc & 0x8000 != 0 { (crc << 1) ^ 0x8005 } else { crc << 1 };
        }
        crc
    })
}

/// A frame header at the start of `b` (its CRC-8 checked): the frame's
/// first sample and its sample count
fn frame_header(b: &[u8], stream_blocksize: u32) -> Option<(u64, u64)> {
    if b.len() < 6 || b[0] != 0xFF || b[1] & 0xFE != 0xF8 {
        return None;
    }
    let variable = b[1] & 1 != 0;
    let (bs_code, sr_code) = (b[2] >> 4, b[2] & 15);
    if bs_code == 0 || sr_code == 15 || b[3] >> 4 > 10 || (b[3] >> 1) & 7 == 3 || b[3] & 1 != 0 {
        return None;
    }
    // The frame (or sample) number, coded as UTF-8 is (up to 7 bytes)
    let lead = b[4];
    let (extra, mut number) = match lead {
        0x00..=0x7F => (0, lead as u64),
        0xC0..=0xDF => (1, (lead & 0x1F) as u64),
        0xE0..=0xEF => (2, (lead & 0x0F) as u64),
        0xF0..=0xF7 => (3, (lead & 0x07) as u64),
        0xF8..=0xFB => (4, (lead & 0x03) as u64),
        0xFC..=0xFD => (5, (lead & 0x01) as u64),
        0xFE => (6, 0),
        _ => return None,
    };
    let mut at = 5;
    for _ in 0..extra {
        let c = *b.get(at)?;
        if c & 0xC0 != 0x80 {
            return None;
        }
        number = (number << 6) | (c & 0x3F) as u64;
        at += 1;
    }
    let blocksize = match bs_code {
        1 => 192,
        2..=5 => 576u64 << (bs_code - 2),
        6 => {
            at += 1;
            *b.get(at - 1)? as u64 + 1
        }
        7 => {
            at += 2;
            u16::from_be_bytes([*b.get(at - 2)?, *b.get(at - 1)?]) as u64 + 1
        }
        _ => 256u64 << (bs_code - 8),
    };
    at += match sr_code {
        12 => 1,
        13 | 14 => 2,
        _ => 0,
    };
    if crc8(b.get(..at)?) != *b.get(at)? {
        return None;
    }
    let start = if variable { number } else { number * stream_blocksize.max(1) as u64 };
    Some((start, blocksize))
}

/// The length of the frames a FLAC file holds whole (None: not one), its
/// frames starting at byte `first`: its last frame whose CRC-16 holds,
/// from the end (a frame cut short, or what follows it, fails its own:
/// the one before it is checked, ending where that one starts)
pub fn complete_length(path: &Path, first: u64, stream_blocksize: u32)
                       -> std::io::Result<Option<u64>> {
    use std::io::{Read, Seek, SeekFrom};
    let mut file = std::fs::File::open(path)?;
    let size = file.metadata()?.len();
    if size <= first {
        return Ok(None);
    }
    let mut tail: u64 = 1 << 16;
    loop {
        let from = size.saturating_sub(tail).max(first);
        let mut b = Vec::with_capacity((size - from) as usize);
        file.seek(SeekFrom::Start(from))?;
        file.by_ref().take(size - from).read_to_end(&mut b)?;
        // The frame headers in it: where, the first sample, the count
        let heads: Vec<(usize, u64, u64)> = (0..b.len().saturating_sub(1))
            .filter(|&i| b[i] == 0xFF && b[i + 1] & 0xFE == 0xF8)
            .filter_map(|i| frame_header(&b[i..], stream_blocksize).map(|(s, n)| (i, s, n)))
            .collect();
        let ends: Vec<usize> = heads.iter().map(|h| h.0).chain([b.len()]).collect();
        for (k, &(at, start, count)) in heads.iter().enumerate().rev() {
            // (where it ends: where a header follows, or the file does; a
            // few tried, the data may hold what looks like a header)
            for &end in ends[k + 1..].iter().take(8) {
                if end >= at + 8 && crc16(&b[at..end - 2]) == u16::from_be_bytes([b[end - 2], b[end - 1]]) {
                    return Ok(Some(start + count));
                }
            }
        }
        // (no whole frame in the last 16 MB, a few hundred frames: given
        // up rather than reading a corrupt file of gigabytes into memory)
        if from == first || tail >= 1 << 24 {
            return Ok(None);
        }
        tail *= 4;
    }
}
