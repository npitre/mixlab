// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Opus decoding with libopusfile, loaded when first used (no build
//! dependency: Opus files only where it is installed)
//!
//! Opus is always decoded at 48 kHz.  libopusfile removes the encoder's
//! pre-skip and the end's padding (the granule positions), and seeks to
//! the sample: frame 0 is the first real sample.

use std::ffi::{c_float, c_int, c_void, CString};
use std::path::Path;
use std::sync::OnceLock;

use super::Source;
use crate::bail;
use crate::dl::Lib;
use crate::dl_fn;
use crate::error::Result;

type File = *mut c_void;

/// libopusfile's functions used
struct OpusFile {
    open_file: unsafe extern "C" fn(*const std::ffi::c_char, *mut c_int) -> File,
    link_count: unsafe extern "C" fn(File) -> c_int,
    channel_count: unsafe extern "C" fn(File, c_int) -> c_int,
    pcm_total: unsafe extern "C" fn(File, c_int) -> i64,
    pcm_seek: unsafe extern "C" fn(File, i64) -> c_int,
    pcm_tell: unsafe extern "C" fn(File) -> i64,
    read_float: unsafe extern "C" fn(File, *mut c_float, c_int, *mut c_int) -> c_int,
    free: unsafe extern "C" fn(File),
}

/// libopusfile, loaded on first use (None: not installed)
fn opusfile() -> Option<&'static OpusFile> {
    static LIB: OnceLock<Option<OpusFile>> = OnceLock::new();
    LIB.get_or_init(|| {
        let lib = Lib::open(&[crate::cstr!("libopusfile.so.0"), crate::cstr!("libopusfile.so")])?;
        Some(OpusFile {
            open_file: dl_fn!(lib, "op_open_file"),
            link_count: dl_fn!(lib, "op_link_count"),
            channel_count: dl_fn!(lib, "op_channel_count"),
            pcm_total: dl_fn!(lib, "op_pcm_total"),
            pcm_seek: dl_fn!(lib, "op_pcm_seek"),
            pcm_tell: dl_fn!(lib, "op_pcm_tell"),
            read_float: dl_fn!(lib, "op_read_float"),
            free: dl_fn!(lib, "op_free"),
        })
    }).as_ref()
}

/// Whether Opus files can be read (libopusfile installed)
pub fn opus_decoder() -> bool {
    opusfile().is_some()
}

/// What libopusfile's errors mean (its OP_E* codes)
fn error_text(code: c_int) -> &'static str {
    // (opusfile.h's OP_* codes)
    match code {
        -1 => "the decoder failed",
        -3 => "a gap in the data",
        -128 => "cannot read the file",
        -129 => "cannot open the file",
        -130 => "a feature not implemented",
        -131 => "an invalid request",
        -132 => "not an Opus file",
        -133 => "a bad header",
        -134 => "an unsupported Opus version",
        -135 => "not audio",
        -136 => "a bad packet",
        -137 => "a bad link",
        -138 => "cannot seek",
        -139 => "a bad timestamp",
        _ => "cannot decode",
    }
}

pub struct OpusSource {
    lib: &'static OpusFile,
    of: File,
    channels: usize,
    frames: u64,
    pos: u64,
    interleaved: Vec<f32>,
    /// Silence still to give before what the decoder has: the samples of
    /// a page missing (a damaged file), so that what follows keeps its
    /// place
    hole: u64,
}

// The handle is only ever used by one thread at a time
unsafe impl Send for OpusSource {}

/// What op_read_float gives at most at once: 120 ms at 48 kHz, by channel
const MAX_PACKET: usize = 5760;

impl OpusSource {
    pub fn open(path: &Path) -> Result<Self> {
        let name = path.display().to_string();
        let Some(lib) = opusfile() else {
            bail!("{name}: Opus files need libopusfile (Fedora: opusfile; Debian: libopusfile0)");
        };
        let cpath = CString::new(path.as_os_str().as_encoded_bytes())
            .map_err(|_| crate::error::Error(format!("{name}: bad file name")))?;
        let mut err: c_int = 0;
        let of = unsafe { (lib.open_file)(cpath.as_ptr(), &mut err) };
        if of.is_null() {
            bail!("{name}: cannot open as Opus: {}", error_text(err));
        }
        let mut source = OpusSource { lib, of, channels: 0, frames: 0, pos: 0,
                                      interleaved: Vec::new(), hole: 0 };
        unsafe {
            // (a chained file whose links differ: its channels would
            // change midway)
            let channels = (lib.channel_count)(of, 0);
            for li in 1..(lib.link_count)(of) {
                if (lib.channel_count)(of, li) != channels {
                    bail!("{name}: Opus links of different channel counts");
                }
            }
            let total = (lib.pcm_total)(of, -1);
            if total < 0 {
                bail!("{name}: Opus length unknown: {}", error_text(total as c_int));
            }
            source.channels = channels.max(0) as usize;
            source.frames = total as u64;
        }
        Ok(source)
    }
}

impl Drop for OpusSource {
    fn drop(&mut self) {
        unsafe { (self.lib.free)(self.of) };
    }
}

impl Source for OpusSource {
    fn channels(&self) -> usize {
        self.channels
    }

    fn sample_rate(&self) -> u32 {
        48000
    }

    fn frames(&self) -> u64 {
        self.frames
    }

    fn position(&self) -> u64 {
        self.pos
    }

    fn seek(&mut self, frame: u64) -> Result<()> {
        let frame = frame.min(self.frames);
        if frame == self.frames {
            // The end: libopusfile seeks only to a sample it has (OP_EINVAL
            // at the end), and nothing is read from there anyway
            self.pos = frame;
            self.hole = 0;
            return Ok(());
        }
        let ret = unsafe { (self.lib.pcm_seek)(self.of, frame as i64) };
        if ret < 0 {
            bail!("Opus seek to frame {frame} failed: {}", error_text(ret));
        }
        self.pos = frame;
        self.hole = 0;
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        let want = out[0].len();
        let ch = self.channels;
        let mut done = 0;
        let mut holes = 0;
        while done < want && self.pos < self.frames {
            // (what does not fit of a packet waits in the decoder for the
            // next call)
            if self.hole > 0 {
                let n = ((want - done) as u64).min(self.hole) as usize;
                for o in out.iter_mut() {
                    o[done..done + n].fill(0.0);
                }
                done += n;
                self.pos += n as u64;
                self.hole -= n as u64;
                continue;
            }
            let n = (want - done).min(MAX_PACKET);
            self.interleaved.resize(n * ch, 0.0);
            let got = unsafe {
                (self.lib.read_float)(self.of, self.interleaved.as_mut_ptr(), (n * ch) as c_int,
                                      std::ptr::null_mut())
            };
            if got == -3 && holes < 100 {
                // OP_HOLE: a page missing; decoding goes on after it, where
                // the decoder now is: silence until there
                holes += 1;
                let at = unsafe { (self.lib.pcm_tell)(self.of) };
                if at > self.pos as i64 {
                    self.hole = (at as u64 - self.pos).min(self.frames - self.pos);
                }
                continue;
            }
            if got < 0 {
                bail!("Opus decoding error: {}", error_text(got));
            }
            if got == 0 {
                break;
            }
            let got = got as usize;
            for (c, o) in out.iter_mut().enumerate() {
                for i in 0..got {
                    o[done + i] = self.interleaved[i * ch + c];
                }
            }
            done += got;
            self.pos += got as u64;
        }
        Ok(done)
    }
}
