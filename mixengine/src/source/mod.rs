// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Audio sources: decoders producing planar float32 frames

mod flac;
mod mp3;
mod offset;
mod opus;
mod shared;
pub mod synth;
mod wav;

use std::path::Path;

use crate::bail;
use crate::error::Result;

pub use flac::FlacSource;
pub use mp3::Mp3Source;
pub use offset::OffsetSource;
pub use opus::{opus_decoder, OpusSource};
pub use shared::SharedFile;
pub use wav::WavSource;

/// A seekable stream of audio frames
///
/// Frames are counted from 0 at the source's own sample rate.  Reads are
/// planar: one slice per channel.
pub trait Source: Send {
    fn channels(&self) -> usize;
    fn sample_rate(&self) -> u32;
    /// Total number of frames
    fn frames(&self) -> u64;
    /// Frame the next read starts at
    fn position(&self) -> u64;
    fn seek(&mut self, frame: u64) -> Result<()>;
    /// Fill out[ch][..n] (n = out[0].len()) from the current position.
    /// Returns the number of frames read, less than n only at the end.
    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize>;
    /// Where it is heard at all (see OffsetSource::with_window): silence
    /// outside; None, everywhere
    fn window(&self) -> Option<(u64, u64)> {
        None
    }
}

/// A live track's source (see engine::TrackSpec::live): no frames, two
/// channels; what it plays comes from the input, not from here
pub struct LiveSource(pub u32);

impl Source for LiveSource {
    fn channels(&self) -> usize {
        2
    }
    fn sample_rate(&self) -> u32 {
        self.0
    }
    fn frames(&self) -> u64 {
        0
    }
    fn position(&self) -> u64 {
        0
    }
    fn seek(&mut self, _frame: u64) -> Result<()> {
        Ok(())
    }
    fn read(&mut self, _out: &mut [&mut [f32]]) -> Result<usize> {
        Ok(0)
    }
}

/// Open a source file, choosing the decoder from its extension
pub fn open(path: &Path) -> Result<Box<dyn Source>> {
    let ext = path
        .extension()
        .and_then(|e| e.to_str())
        .map(|e| e.to_ascii_lowercase())
        .unwrap_or_default();
    let source: Box<dyn Source> = match ext.as_str() {
        "flac" => Box::new(FlacSource::open(path)?),
        "mp3" => Box::new(Mp3Source::open(path)?),
        "opus" => Box::new(OpusSource::open(path)?),
        "wav" | "w64" | "rf64" | "bw64" => Box::new(WavSource::open(path)?),
        _ => bail!("{}: unsupported file type (flac, mp3, opus, wav, w64, rf64 and bw64 are)", path.display()),
    };
    if source.channels() == 0 || source.channels() > 2 {
        bail!("{}: {} channels (only mono and stereo are supported)",
              path.display(), source.channels());
    }
    // (a broken header: 0 would divide by zero in the resampler)
    if !(1000..=768_000).contains(&source.sample_rate()) {
        bail!("{}: sample rate {} Hz", path.display(), source.sample_rate());
    }
    Ok(source)
}
