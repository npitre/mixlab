// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! A source shifted in time: a track's offset
//!
//! A positive offset delays the source (silence first), a negative one
//! drops the start of the file.  It wraps the source at the project rate
//! (after resampling), so the offset is exact in project frames.

use super::Source;
use crate::error::Result;

pub struct OffsetSource {
    inner: Box<dyn Source>,
    offset: i64,
    /// Where the source is heard at all, in the shifted frames (see
    /// TrackSpec::window): silence outside, the file not read
    window: Option<(u64, u64)>,
    /// Position in the shifted frames
    pos: u64,
}

impl OffsetSource {
    pub fn new(inner: Box<dyn Source>, offset: i64) -> Self {
        OffsetSource { inner, offset, window: None, pos: 0 }
    }

    /// Heard only within [start, end) (shifted frames): silence before,
    /// nothing after (its length ends there), the file not read outside
    pub fn with_window(mut self, window: Option<(u64, u64)>) -> Self {
        self.window = window;
        self
    }

    /// The first frame read from the file: where it starts (a positive
    /// offset), or the window, whichever is later
    fn first(&self) -> u64 {
        let start = self.offset.max(0) as u64;
        self.window.map_or(start, |(w, _)| w.max(start))
    }

    /// The inner frame of a shifted one (None: before the source starts)
    fn inner_frame(&self, frame: u64) -> Option<u64> {
        let f = frame as i128 - self.offset as i128;
        (f >= 0).then_some(f as u64)
    }
}

impl Source for OffsetSource {
    fn channels(&self) -> usize {
        self.inner.channels()
    }

    fn sample_rate(&self) -> u32 {
        self.inner.sample_rate()
    }

    fn frames(&self) -> u64 {
        let all = (self.inner.frames() as i128 + self.offset as i128).max(0) as u64;
        self.window.map_or(all, |(_, end)| all.min(end))
    }

    fn position(&self) -> u64 {
        self.pos
    }

    fn window(&self) -> Option<(u64, u64)> {
        self.window
    }

    fn seek(&mut self, frame: u64) -> Result<()> {
        self.pos = frame;
        // (before the start: the inner source is read from its first frame)
        let inner = self.inner_frame(frame).unwrap_or(0).min(self.inner.frames());
        if self.inner.position() != inner {
            self.inner.seek(inner)?;
        }
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        let n = out.first().map_or(0, |o| o.len());
        let mut done = 0;
        // Silence before the source starts (a positive offset) or before
        // its window
        let first = self.first();
        if self.pos < first {
            let k = ((first - self.pos) as usize).min(n);
            for o in out.iter_mut() {
                o[..k].fill(0.0);
            }
            done = k;
            self.pos += k as u64;
        }
        // (nothing after the window's end: the length ends there)
        let n = n.min(done + self.frames().saturating_sub(self.pos) as usize);
        if done < n {
            // (where the file is to be read from: a first read comes
            // without a seek, the file at its start)
            let want = self.inner_frame(self.pos).unwrap_or(0).min(self.inner.frames());
            if self.inner.position() != want {
                self.inner.seek(want)?;
            }
            let mut rest: Vec<&mut [f32]> = out.iter_mut().map(|o| &mut o[done..n]).collect();
            let got = self.inner.read(&mut rest)?;
            done += got;
            self.pos += got as u64;
        }
        Ok(done)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::source::synth::{ramp, SynthSource};

    fn read_all(s: &mut dyn Source, from: u64, n: usize) -> Vec<f32> {
        s.seek(from).unwrap();
        let mut buf = vec![0.0f32; n];
        let mut got = 0;
        while got < n {
            let k = s.read(&mut [&mut buf[got..]]).unwrap();
            if k == 0 {
                break;
            }
            got += k;
        }
        buf.truncate(got);
        buf
    }

    fn source(frames: u64) -> Box<dyn Source> {
        Box::new(SynthSource::new(1, 48000, frames, ramp))
    }

    #[test]
    fn a_positive_offset_delays_the_source() {
        let plain = read_all(&mut *source(100), 0, 100);
        let mut s = OffsetSource::new(source(100), 30);
        assert_eq!(s.frames(), 130);
        let got = read_all(&mut s, 0, 200);
        assert_eq!(got.len(), 130);
        assert!(got[..30].iter().all(|&v| v == 0.0));
        assert_eq!(&got[30..], &plain[..]);
        // A read starting inside the silence, or after it
        assert_eq!(&read_all(&mut s, 20, 20)[10..], &plain[..10]);
        assert_eq!(read_all(&mut s, 50, 10), plain[20..30].to_vec());
    }

    #[test]
    fn a_window_is_silence_before_and_the_end_after() {
        let plain = read_all(&mut *source(100), 0, 100);
        let mut s = OffsetSource::new(source(100), 10).with_window(Some((30, 70)));
        assert_eq!(s.frames(), 70);
        let got = read_all(&mut s, 0, 200);
        assert_eq!(got.len(), 70);
        assert!(got[..30].iter().all(|&v| v == 0.0));
        assert_eq!(&got[30..], &plain[20..60]);
        assert_eq!(read_all(&mut s, 50, 10), plain[40..50].to_vec());
        // A window past the file's end: the file's end
        let mut long = OffsetSource::new(source(100), 0).with_window(Some((0, 500)));
        assert_eq!(long.frames(), 100);
        assert_eq!(read_all(&mut long, 0, 200), plain);
    }

    #[test]
    fn a_negative_offset_drops_the_start() {
        let plain = read_all(&mut *source(100), 0, 100);
        let mut s = OffsetSource::new(source(100), -40);
        assert_eq!(s.frames(), 60);
        assert_eq!(read_all(&mut s, 0, 100), plain[40..].to_vec());
        assert_eq!(read_all(&mut s, 10, 5), plain[50..55].to_vec());
        // A first read without a seek starts where the shift says
        let mut fresh = OffsetSource::new(source(100), -40);
        let mut buf = vec![0.0f32; 5];
        assert_eq!(fresh.read(&mut [&mut buf[..]]).unwrap(), 5);
        assert_eq!(buf, plain[40..45].to_vec());
        // More than the whole file: nothing left
        let mut gone = OffsetSource::new(source(100), -150);
        assert_eq!(gone.frames(), 0);
        assert!(read_all(&mut gone, 0, 10).is_empty());
    }
}
