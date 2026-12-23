// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Files kept open from one set of tracks to the next
//!
//! Every change to the tracks (one added, a take ended, a monitor track
//! turned on) makes their sources anew.  The files stay open meanwhile,
//! with their decoders: a source here is only a place in a file, and
//! borrows one of the file's decoders for each read, the one already there
//! if there is one.  The pieces of a track, mostly of the same few files
//! and playing one after the other, share them too.  Opening a file takes
//! several reads, each a round trip over a network.
//!
//! A file is not looked at again: written again by another program, it
//! goes on as it was until Engine::reload_files.

use std::path::{Path, PathBuf};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::SystemTime;

use super::{open, Source};
use crate::bail;
use crate::error::Result;

/// The most decoders one file keeps: as many of its pieces may sound at
/// once without a seek at every page
const MOST: usize = 8;

/// When a file was written, and its size
type Stamp = (Option<SystemTime>, u64);

fn stamp(path: &Path) -> Option<Stamp> {
    std::fs::metadata(path).ok().map(|m| (m.modified().ok(), m.len()))
}

/// An open file
pub struct SharedFile {
    path: PathBuf,
    stamp: Option<Stamp>,
    channels: usize,
    rate: u32,
    frames: u64,
    state: Mutex<State>,
    /// A decoder came back
    back: Condvar,
}

struct State {
    /// The decoders nobody reads from, the last used last
    idle: Vec<Box<dyn Source>>,
    /// Those and the ones borrowed
    open: usize,
    /// The most to keep: the tracks of the file (MOST at most)
    most: usize,
}

impl SharedFile {
    pub fn open(path: &Path) -> Result<Arc<SharedFile>> {
        // (before: written again while it is opened, it is another file)
        let stamp = stamp(path);
        let source = open(path)?;
        Ok(Arc::new(SharedFile {
            path: path.to_path_buf(), stamp,
            channels: source.channels(), rate: source.sample_rate(), frames: source.frames(),
            state: Mutex::new(State { idle: vec![source], open: 1, most: 1 }),
            back: Condvar::new() }))
    }

    /// How many tracks play it
    pub fn set_users(&self, users: usize) {
        let mut s = self.lock();
        s.most = users.clamp(1, MOST);
        while s.open > s.most && !s.idle.is_empty() {
            s.idle.remove(0);
            s.open -= 1;
        }
    }

    /// A source of its own place in the file, at the start
    pub fn source(self: &Arc<Self>) -> Box<dyn Source> {
        Box::new(SharedSource { file: self.clone(), pos: 0 })
    }

    fn lock(&self) -> MutexGuard<'_, State> {
        self.state.lock().unwrap_or_else(|e| e.into_inner())
    }

    /// A decoder to read from at `pos`: the one there; else one more, up to
    /// the most; else the one unused the longest, once there is one.  No
    /// more can be opened (the file changed, or gone): those there do, as
    /// long as there are any
    fn borrow(&self, pos: u64) -> Result<Borrowed<'_>> {
        let mut s = self.lock();
        loop {
            if let Some(i) = s.idle.iter().position(|d| d.position() == pos) {
                let source = Some(s.idle.remove(i));
                return Ok(Borrowed { file: self, source });
            }
            if s.open < s.most {
                s.open += 1;
                drop(s);
                // (counted: given up if it cannot be opened)
                let mut borrowed = Borrowed { file: self, source: None };
                match self.another() {
                    Ok(d) => {
                        borrowed.source = Some(d);
                        return Ok(borrowed);
                    }
                    Err(e) => {
                        drop(borrowed);
                        s = self.lock();
                        if s.open == 0 {
                            return Err(e);
                        }
                        s.most = s.open;
                        continue;
                    }
                }
            }
            if !s.idle.is_empty() {
                let source = Some(s.idle.remove(0));
                return Ok(Borrowed { file: self, source });
            }
            s = self.back.wait(s).unwrap_or_else(|e| e.into_inner());
        }
    }

    /// One more decoder, of the same file still
    fn another(&self) -> Result<Box<dyn Source>> {
        let now = stamp(&self.path);
        let d = open(&self.path)?;
        if now != self.stamp || (d.channels(), d.sample_rate(), d.frames())
                                != (self.channels, self.rate, self.frames) {
            bail!("{}: changed since it was opened", self.path.display());
        }
        Ok(d)
    }
}

/// A decoder borrowed: given back when put, closed when dropped (a read
/// that failed or panicked, its state unknown)
struct Borrowed<'a> {
    file: &'a SharedFile,
    source: Option<Box<dyn Source>>,
}

impl Borrowed<'_> {
    fn put(mut self) {
        let mut s = self.file.lock();
        // (fewer wanted meanwhile: closed, as dropped)
        if s.open <= s.most {
            s.idle.extend(self.source.take());
            drop(s);
            self.file.back.notify_one();
            // (given back: still counted)
            std::mem::forget(self);
        }
    }
}

impl Drop for Borrowed<'_> {
    fn drop(&mut self) {
        self.file.lock().open -= 1;
        self.file.back.notify_one();
    }
}

struct SharedSource {
    file: Arc<SharedFile>,
    pos: u64,
}

impl Source for SharedSource {
    fn channels(&self) -> usize {
        self.file.channels
    }

    fn sample_rate(&self) -> u32 {
        self.file.rate
    }

    fn frames(&self) -> u64 {
        self.file.frames
    }

    fn position(&self) -> u64 {
        self.pos
    }

    fn seek(&mut self, frame: u64) -> Result<()> {
        self.pos = frame.min(self.file.frames);
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        if self.pos >= self.file.frames {
            return Ok(0);
        }
        let mut d = self.file.borrow(self.pos)?;
        let source = d.source.as_mut().unwrap();
        if source.position() != self.pos {
            source.seek(self.pos)?;
        }
        let n = source.read(out)?;
        self.pos += n as u64;
        d.put();
        Ok(n)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::source::synth::{ramp, SynthSource};

    fn shared(most: usize) -> (Arc<SharedFile>, Arc<crate::source::synth::Counters>) {
        let s = SynthSource::new(1, 48000, 100_000, ramp);
        let counters = s.counters.clone();
        let file = Arc::new(SharedFile {
            path: "/nonexistent/x.wav".into(), stamp: None, channels: 1, rate: 48000,
            frames: 100_000,
            state: Mutex::new(State { idle: vec![Box::new(s)], open: 1, most }),
            back: Condvar::new() });
        (file, counters)
    }

    fn read(s: &mut dyn Source, n: usize) -> Vec<f32> {
        let mut x = vec![0f32; n];
        assert_eq!(s.read(&mut [&mut x[..]]).unwrap(), n);
        x
    }

    #[test]
    fn a_source_made_anew_goes_on_with_the_decoder_there() {
        let (file, counters) = shared(1);
        let mut a = file.source();
        read(&mut *a, 1000);
        drop(a);
        let mut b = file.source();
        b.seek(1000).unwrap();
        let mut whole = SynthSource::new(1, 48000, 100_000, ramp);
        whole.seek(1000).unwrap();
        assert_eq!(read(&mut *b, 500), read(&mut whole, 500));
        assert_eq!(counters.seeks.load(std::sync::atomic::Ordering::Relaxed), 0);
    }

    #[test]
    fn sources_of_one_decoder_read_from_several_threads_each_at_its_place() {
        let (file, _) = shared(1);
        std::thread::scope(|scope| {
            for t in 0..4u64 {
                let mut s = file.source();
                scope.spawn(move || {
                    let mut whole = SynthSource::new(1, 48000, 100_000, ramp);
                    s.seek(t * 20_000).unwrap();
                    whole.seek(t * 20_000).unwrap();
                    for _ in 0..100 {
                        assert_eq!(read(&mut *s, 100), read(&mut whole, 100));
                    }
                });
            }
        });
        let s = file.lock();
        assert_eq!((s.open, s.idle.len()), (1, 1));
    }

    #[test]
    fn no_more_can_be_opened_the_one_there_does() {
        // (no such file: gone, or changed, since it was opened)
        let (file, _) = shared(2);
        let (mut a, mut b) = (file.source(), file.source());
        let mut whole = SynthSource::new(1, 48000, 100_000, ramp);
        read(&mut *a, 10);
        b.seek(5000).unwrap();
        whole.seek(5000).unwrap();
        assert_eq!(read(&mut *b, 10), read(&mut whole, 10));
        whole.seek(10).unwrap();
        assert_eq!(read(&mut *a, 10), read(&mut whole, 10));
        assert_eq!(file.lock().open, 1);
        // None there: said
        let gone = file.lock().idle.pop();
        file.lock().open = 0;
        let mut x = [0f32; 10];
        assert!(a.read(&mut [&mut x[..]]).is_err());
        assert_eq!(file.lock().open, 0);
        drop(gone);
    }
}
