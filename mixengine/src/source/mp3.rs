// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! MP3 decoding with libmpg123
//!
//! The file is scanned at open so that seeks are sample-exact, and gapless
//! decoding removes the encoder delay and padding declared in the
//! LAME/Xing header: frame 0 is the first real sample.

use std::ffi::{CStr, CString, c_int, c_long, c_void};
use std::path::Path;

use super::Source;
use crate::bail;
use crate::error::Result;
use crate::ffi::*;

pub struct Mp3Source {
    mh: *mut mpg123_handle,
    channels: usize,
    rate: u32,
    frames: u64,
    pos: u64,
    interleaved: Vec<f32>,
}

// The handle is only ever used by one thread at a time
unsafe impl Send for Mp3Source {}

impl Mp3Source {
    pub fn open(path: &Path) -> Result<Self> {
        let name = path.display().to_string();
        let cpath = CString::new(path.as_os_str().as_encoded_bytes())
            .map_err(|_| crate::error::Error(format!("{name}: bad file name")))?;
        let mut err: c_int = 0;
        let mh = unsafe { mpg123_new(std::ptr::null(), &mut err) };
        if mh.is_null() {
            bail!("{name}: cannot create an MP3 decoder");
        }
        let mut source = Mp3Source { mh, channels: 0, rate: 0, frames: 0, pos: 0,
                                     interleaved: Vec::new() };
        unsafe {
            let flags = (MPG123_FORCE_FLOAT | MPG123_GAPLESS | MPG123_QUIET) as c_long;
            mpg123_param2(mh, MPG123_FLAGS as c_int, flags, 0.0);
            if mpg123_open(mh, cpath.as_ptr()) != MPG123_OK {
                bail!("{name}: cannot open as MP3: {}", source.error());
            }
            if mpg123_scan(mh) != MPG123_OK {
                bail!("{name}: cannot scan MP3: {}", source.error());
            }
            let (mut rate, mut channels, mut encoding): (c_long, c_int, c_int) = (0, 0, 0);
            if mpg123_getformat(mh, &mut rate, &mut channels, &mut encoding) != MPG123_OK {
                bail!("{name}: cannot read MP3 format: {}", source.error());
            }
            // Lock the output format: float32, the file's rate and channels
            mpg123_format_none(mh);
            mpg123_format(mh, rate, channels, MPG123_ENC_FLOAT_32 as c_int);
            let length = mpg123_length64(mh);
            if length <= 0 {
                bail!("{name}: MP3 length unknown");
            }
            source.channels = channels as usize;
            source.rate = rate as u32;
            source.frames = length as u64;
        }
        Ok(source)
    }

    fn error(&self) -> String {
        unsafe { CStr::from_ptr(mpg123_strerror(self.mh)) }.to_string_lossy().into_owned()
    }
}

impl Drop for Mp3Source {
    fn drop(&mut self) {
        unsafe {
            mpg123_close(self.mh);
            mpg123_delete(self.mh);
        }
    }
}

impl Source for Mp3Source {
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
        if unsafe { mpg123_seek64(self.mh, frame as i64, 0 /* SEEK_SET */) } < 0 {
            bail!("MP3 seek to frame {frame} failed: {}", self.error());
        }
        self.pos = frame;
        Ok(())
    }

    fn read(&mut self, out: &mut [&mut [f32]]) -> Result<usize> {
        let want = out[0].len();
        let ch = self.channels;
        let mut done = 0;
        while done < want && self.pos < self.frames {
            let n = want - done;
            self.interleaved.resize(n * ch, 0.0);
            let mut bytes: usize = 0;
            let ret = unsafe {
                mpg123_read(self.mh, self.interleaved.as_mut_ptr() as *mut c_void,
                            n * ch * 4, &mut bytes)
            };
            let got = bytes / 4 / ch;
            for (c, o) in out.iter_mut().enumerate() {
                for i in 0..got {
                    o[done + i] = self.interleaved[i * ch + c];
                }
            }
            done += got;
            self.pos += got as u64;
            match ret {
                MPG123_OK | MPG123_NEW_FORMAT => {}
                MPG123_DONE => break,
                _ => bail!("MP3 decoding error: {}", self.error()),
            }
        }
        Ok(done)
    }
}
