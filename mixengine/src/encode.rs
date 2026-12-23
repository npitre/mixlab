// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! The export's file formats: FLAC and WAV (16 or 24 bits, dithered or
//! not when 16; WAV in 32-bit float too), MP3 (through LAME) and Opus
//! (through libopusenc); LAME and libopusenc loaded when first used: no
//! build dependency, MP3 or Opus export only where they are installed

use std::ffi::{CStr, CString, c_char, c_float, c_int, c_uchar, c_void};
use std::fs::File;
use std::io::{BufWriter, Seek, SeekFrom, Write};
use std::path::Path;
use std::ptr;
use std::sync::OnceLock;

use crate::bail;
use crate::error::{Error, Result};
use crate::ffi::*;

/// How an MP3 is encoded
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Mp3Mode {
    /// A constant bit rate (kbit/s)
    Cbr(u32),
    /// A variable bit rate, LAME's -V quality (0 best, 9 smallest)
    Vbr(u32),
}

impl Mp3Mode {
    /// "320" (kbit/s, constant) or "V0" (variable, quality 0)
    pub fn parse(text: &str) -> Result<Mp3Mode> {
        let bad = || Error(format!("MP3 mode {text:?}: a bit rate (320) or V0 to V9"));
        if let Some(q) = text.strip_prefix(['V', 'v']) {
            let q: u32 = q.parse().map_err(|_| bad())?;
            if q > 9 {
                return Err(bad());
            }
            return Ok(Mp3Mode::Vbr(q));
        }
        let rate: u32 = text.parse().map_err(|_| bad())?;
        if !(32..=320).contains(&rate) {
            return Err(bad());
        }
        Ok(Mp3Mode::Cbr(rate))
    }
}

/// The file written
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Encoding {
    /// bits: 16 or 24; level: libFLAC's compression level, 0 to 8
    Flac { bits: u32, level: u32 },
    /// bits: 16 or 24 (integer PCM), or 32 (floating point)
    Wav { bits: u32 },
    Mp3(Mp3Mode),
    /// kbit/s (variable: the average), 32 to 510
    Opus { kbps: u32 },
}

/// What an export writes
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ExportFormat {
    pub encoding: Encoding,
    /// Triangular (TPDF) dither of one step before rounding to integers
    /// (FLAC and WAV; MP3 and Opus take the floating-point samples)
    pub dither: bool,
}

impl Default for ExportFormat {
    /// 24-bit FLAC, compression level 5, not dithered
    fn default() -> Self {
        ExportFormat { encoding: Encoding::Flac { bits: 24, level: 5 }, dither: false }
    }
}

impl ExportFormat {
    /// The file holds integers, clipped at full scale (FLAC, 16- and
    /// 24-bit WAV); floats otherwise, kept beyond it
    pub fn integer(&self) -> bool {
        matches!(self.encoding, Encoding::Flac { .. } | Encoding::Wav { bits: 16 | 24 })
    }

    pub fn check(&self) -> Result<()> {
        match self.encoding {
            Encoding::Flac { bits, level } => {
                if bits != 16 && bits != 24 {
                    bail!("FLAC: 16 or 24 bits, not {bits}");
                }
                if level > 8 {
                    bail!("FLAC compression level 0 to 8, not {level}");
                }
            }
            Encoding::Wav { bits } => {
                if bits != 16 && bits != 24 && bits != 32 {
                    bail!("WAV: 16 or 24 bits, or 32 (float), not {bits}");
                }
            }
            Encoding::Mp3(_) => {}
            Encoding::Opus { kbps } => {
                if !(32..=510).contains(&kbps) {
                    bail!("Opus bit rate 32 to 510 kbit/s, not {kbps}");
                }
            }
        }
        Ok(())
    }
}

/// A file being written, a chunk of frames at a time
pub trait Writer: Send {
    /// Write frames (a mono file's: l alone); returns how many went beyond full scale (clamped)
    fn write(&mut self, l: &[f32], r: &[f32]) -> Result<u64>;
    /// Complete the file
    fn finish(self: Box<Self>) -> Result<()>;
}

/// Open a writer of `frames` frames of 1 or 2 channels at `rate` to path
pub fn create(path: &Path, rate: u32, channels: usize, frames: u64, format: &ExportFormat)
              -> Result<Box<dyn Writer>> {
    format.check()?;
    Ok(match format.encoding {
        Encoding::Flac { bits, level } =>
            Box::new(FlacWriter::with(path, rate, channels, frames, bits, level,
                                      format.dither)?),
        Encoding::Wav { bits } => Box::new(WavWriter::create(path, rate, channels, frames, bits,
                                                             format.dither)?),
        Encoding::Mp3(mode) => Box::new(Mp3Writer::create(path, rate, channels, mode)?),
        Encoding::Opus { kbps } => Box::new(OpusWriter::create(path, rate, channels, kbps)?),
    })
}

/// The samples as a file of 1 or 2 channels has them: l alone, or l and r
/// in turn
fn interleaved<'a>(l: &'a [f32], r: &'a [f32], channels: usize)
                   -> impl Iterator<Item = f32> + 'a {
    l.iter().zip(r).flat_map(move |(&a, &b)| [a, b].into_iter().take(channels))
}

/// Frames beyond full scale (+1.0 itself is one step above the largest
/// integer: not counted)
fn clipped(l: &[f32], r: &[f32]) -> u64 {
    l.iter().zip(r).filter(|(a, b)| a.abs() > 1.0 || b.abs() > 1.0).count() as u64
}

/// Floating-point samples to integers of `bits`, rounded (after a
/// triangular dither of one step if asked) and clamped
struct Quantizer {
    scale: f64,
    max: i64,
    /// The dither's generator (xorshift64*: the same noise at every
    /// export, so that a file does not depend on when it was made)
    rng: Option<u64>,
}

impl Quantizer {
    fn new(bits: u32, dither: bool) -> Self {
        let scale = (1u64 << (bits - 1)) as f64;
        Quantizer { scale, max: scale as i64 - 1, rng: dither.then_some(0x9E37_79B9_7F4A_7C15) }
    }

    /// Uniform in [0, 1)
    fn uniform(state: &mut u64) -> f64 {
        *state ^= *state >> 12;
        *state ^= *state << 25;
        *state ^= *state >> 27;
        (state.wrapping_mul(0x2545_F491_4F6C_DD1D) >> 11) as f64 / (1u64 << 53) as f64
    }

    fn sample(&mut self, v: f32) -> i32 {
        let mut x = v as f64 * self.scale;
        if let Some(state) = &mut self.rng {
            // The sum of two uniform values: triangular, -1 to 1 step
            x += Self::uniform(state) + Self::uniform(state) - 1.0;
        }
        (x.round() as i64).clamp(-self.max - 1, self.max) as i32
    }
}

// ----------------------------------------------------------------------
// FLAC
// ----------------------------------------------------------------------

/// FLAC writer, mono or stereo
pub struct FlacWriter {
    enc: *mut FLAC__StreamEncoder,
    seektable: *mut FLAC__StreamMetadata,
    channels: usize,
    buf: Vec<i32>,
    quantizer: Quantizer,
}

// (the encoder is used by one thread at a time)
unsafe impl Send for FlacWriter {}

impl FlacWriter {
    /// Stereo, 24 bits, compression level 5
    pub fn create(path: &Path, rate: u32, frames: u64) -> Result<Self> {
        Self::with(path, rate, 2, frames, 24, 5, false)
    }

    pub fn with(path: &Path, rate: u32, channels: usize, frames: u64, bits: u32, level: u32,
                dither: bool) -> Result<Self> {
        let name = path.display();
        let cpath = CString::new(path.as_os_str().as_encoded_bytes())
            .map_err(|_| Error(format!("{name}: bad file name")))?;
        unsafe {
            let enc = FLAC__stream_encoder_new();
            if enc.is_null() {
                bail!("cannot create a FLAC encoder");
            }
            let mut w = FlacWriter { enc, seektable: ptr::null_mut(), channels,
                                     buf: Vec::new(), quantizer: Quantizer::new(bits, dither) };
            FLAC__stream_encoder_set_channels(enc, channels as u32);
            FLAC__stream_encoder_set_bits_per_sample(enc, bits);
            FLAC__stream_encoder_set_sample_rate(enc, rate);
            // (a rate the streamable subset cannot say in its frames, 65536
            // Hz or more and not a multiple of 10: a plain FLAC file, which
            // readers play the same; refused otherwise)
            if FLAC__format_sample_rate_is_subset(rate) == 0 {
                FLAC__stream_encoder_set_streamable_subset(enc, 0);
            }
            FLAC__stream_encoder_set_compression_level(enc, level);
            FLAC__stream_encoder_set_total_samples_estimate(enc, frames);
            // (one thread: libFLAC 1.5 could encode on several, but the
            // encoding runs alongside the mixing and the limiter and never
            // holds them up; asked for 8, an export took as long, here and
            // on a Raspberry Pi 5: see ENGINE_DESIGN.md, Export)
            // A seek point every 10 seconds
            w.seektable = FLAC__metadata_object_new(FLAC__METADATA_TYPE_SEEKTABLE);
            if !w.seektable.is_null()
                && FLAC__metadata_object_seektable_template_append_spaced_points_by_samples(
                    w.seektable, rate * 10, frames) != 0
                && FLAC__metadata_object_seektable_template_sort(w.seektable, 1) != 0
            {
                FLAC__stream_encoder_set_metadata(enc, &mut w.seektable, 1);
            }
            if FLAC__stream_encoder_init_file(enc, cpath.as_ptr(), None, ptr::null_mut::<c_void>())
                != FLAC__STREAM_ENCODER_INIT_STATUS_OK
            {
                bail!("{name}: cannot create the FLAC file");
            }
            Ok(w)
        }
    }

    /// Write frames (clamped: returns how many frames went beyond full
    /// scale)
    pub fn write(&mut self, l: &[f32], r: &[f32]) -> Result<u64> {
        self.buf.clear();
        let quantizer = &mut self.quantizer;
        self.buf.extend(interleaved(l, r, self.channels).map(|v| quantizer.sample(v)));
        if unsafe { FLAC__stream_encoder_process_interleaved(self.enc, self.buf.as_ptr(),
                                                              l.len() as u32) } == 0 {
            bail!("FLAC encoding failed (disk full?)");
        }
        Ok(clipped(l, r))
    }

    pub fn finish(mut self) -> Result<()> {
        let ok = unsafe { FLAC__stream_encoder_finish(self.enc) } != 0;
        self.release();
        if !ok {
            bail!("FLAC encoding failed when finishing the file");
        }
        Ok(())
    }

    fn release(&mut self) {
        unsafe {
            if !self.enc.is_null() {
                FLAC__stream_encoder_delete(self.enc);
                self.enc = ptr::null_mut();
            }
            if !self.seektable.is_null() {
                FLAC__metadata_object_delete(self.seektable);
                self.seektable = ptr::null_mut();
            }
        }
    }
}

impl Drop for FlacWriter {
    fn drop(&mut self) {
        self.release();
    }
}

impl Writer for FlacWriter {
    fn write(&mut self, l: &[f32], r: &[f32]) -> Result<u64> {
        FlacWriter::write(self, l, r)
    }

    fn finish(self: Box<Self>) -> Result<()> {
        FlacWriter::finish(*self)
    }
}

// ----------------------------------------------------------------------
// WAV
// ----------------------------------------------------------------------

/// WAV writer, mono or stereo: integer PCM (16 or 24 bits) or 32-bit float (bits
/// 32: the samples as they are, beyond full scale too; with the fact
/// chunk the format asks for).  A plain RIFF file: at most 4 GB.
pub struct WavWriter {
    file: BufWriter<File>,
    float: bool,
    channels: usize,
    bytes: usize,
    data: u64,
    frames: u64,
    quantizer: Quantizer,
    buf: Vec<u8>,
}

impl WavWriter {
    pub fn create(path: &Path, rate: u32, channels: usize, frames: u64, bits: u32,
                  dither: bool) -> Result<Self> {
        let float = bits == 32;
        let bytes = (bits / 8) as usize;
        let block = (channels * bytes) as u32;
        if Self::header_len(float) + frames * block as u64 > u32::MAX as u64 {
            bail!("too long for a WAV file (4 GB at most): export to FLAC");
        }
        let file = File::create(path)
            .map_err(|e| Error(format!("{}: {e}", path.display())))?;
        let mut w = WavWriter { file: BufWriter::with_capacity(1 << 20, file), float, channels,
                                bytes, data: 0, frames: 0,
                                quantizer: Quantizer::new(bits.min(24), dither && !float),
                                buf: Vec::new() };
        let mut h = Vec::with_capacity(Self::header_len(float) as usize);
        h.extend_from_slice(b"RIFF");
        h.extend_from_slice(&0u32.to_le_bytes());           // (set by finish)
        h.extend_from_slice(b"WAVEfmt ");
        h.extend_from_slice(&(if float { 18u32 } else { 16 }).to_le_bytes());
        h.extend_from_slice(&(if float { 3u16 } else { 1 }).to_le_bytes()); // IEEE float, PCM
        h.extend_from_slice(&(channels as u16).to_le_bytes());
        h.extend_from_slice(&rate.to_le_bytes());
        h.extend_from_slice(&(rate * block).to_le_bytes()); // bytes per second
        h.extend_from_slice(&(block as u16).to_le_bytes());
        h.extend_from_slice(&(bits as u16).to_le_bytes());
        if float {
            h.extend_from_slice(&0u16.to_le_bytes());       // no extension
            h.extend_from_slice(b"fact");
            h.extend_from_slice(&4u32.to_le_bytes());
            h.extend_from_slice(&0u32.to_le_bytes());       // frames (set by finish)
        }
        h.extend_from_slice(b"data");
        h.extend_from_slice(&0u32.to_le_bytes());           // (set by finish)
        debug_assert_eq!(h.len() as u64, Self::header_len(float));
        w.file.write_all(&h)?;
        Ok(w)
    }

    fn header_len(float: bool) -> u64 {
        if float { 58 } else { 44 }
    }
}

impl Writer for WavWriter {
    fn write(&mut self, l: &[f32], r: &[f32]) -> Result<u64> {
        self.buf.clear();
        for v in interleaved(l, r, self.channels) {
            if self.float {
                self.buf.extend_from_slice(&v.to_le_bytes());
            } else {
                let s = self.quantizer.sample(v).to_le_bytes();
                self.buf.extend_from_slice(&s[..self.bytes]);
            }
        }
        self.file.write_all(&self.buf).map_err(|e| Error(format!("WAV writing failed: {e}")))?;
        self.data += self.buf.len() as u64;
        self.frames += l.len() as u64;
        // (floats keep what is beyond full scale: nothing clipped)
        Ok(if self.float { 0 } else { clipped(l, r) })
    }

    fn finish(mut self: Box<Self>) -> Result<()> {
        let data = self.data as u32;
        let header = Self::header_len(self.float) as u32;
        let f = &mut self.file;
        f.seek(SeekFrom::Start(4))?;
        f.write_all(&(header - 8 + data).to_le_bytes())?;
        if self.float {
            f.seek(SeekFrom::Start(46))?;
            f.write_all(&(self.frames as u32).to_le_bytes())?;
        }
        f.seek(SeekFrom::Start(header as u64 - 4))?;
        f.write_all(&data.to_le_bytes())?;
        f.flush().map_err(|e| Error(format!("WAV writing failed: {e}")))?;
        Ok(())
    }
}

// ----------------------------------------------------------------------
// MP3 (LAME)
// ----------------------------------------------------------------------

type Gf = *mut c_void;

/// libmp3lame's functions used
struct Lame {
    init: unsafe extern "C" fn() -> Gf,
    set_in_samplerate: unsafe extern "C" fn(Gf, c_int) -> c_int,
    set_num_channels: unsafe extern "C" fn(Gf, c_int) -> c_int,
    set_quality: unsafe extern "C" fn(Gf, c_int) -> c_int,
    set_brate: unsafe extern "C" fn(Gf, c_int) -> c_int,
    set_vbr: unsafe extern "C" fn(Gf, c_int) -> c_int,
    set_vbr_q: unsafe extern "C" fn(Gf, c_int) -> c_int,
    init_params: unsafe extern "C" fn(Gf) -> c_int,
    encode_float: unsafe extern "C" fn(Gf, *const c_float, *const c_float, c_int,
                                       *mut c_uchar, c_int) -> c_int,
    flush: unsafe extern "C" fn(Gf, *mut c_uchar, c_int) -> c_int,
    lametag: unsafe extern "C" fn(Gf, *mut c_uchar, usize) -> usize,
    close: unsafe extern "C" fn(Gf) -> c_int,
    version: unsafe extern "C" fn() -> *const c_char,
}

/// LAME, loaded on first use (None: not installed)
fn lame() -> Option<&'static Lame> {
    use crate::dl_fn;
    static LAME: OnceLock<Option<Lame>> = OnceLock::new();
    LAME.get_or_init(|| {
        let lib = crate::dl::Lib::open(&[crate::cstr!("libmp3lame.so.0"),
                                         crate::cstr!("libmp3lame.so")])?;
        Some(Lame {
            init: dl_fn!(lib, "lame_init"),
            set_in_samplerate: dl_fn!(lib, "lame_set_in_samplerate"),
            set_num_channels: dl_fn!(lib, "lame_set_num_channels"),
            set_quality: dl_fn!(lib, "lame_set_quality"),
            set_brate: dl_fn!(lib, "lame_set_brate"),
            set_vbr: dl_fn!(lib, "lame_set_VBR"),
            set_vbr_q: dl_fn!(lib, "lame_set_VBR_q"),
            init_params: dl_fn!(lib, "lame_init_params"),
            encode_float: dl_fn!(lib, "lame_encode_buffer_ieee_float"),
            flush: dl_fn!(lib, "lame_encode_flush"),
            lametag: dl_fn!(lib, "lame_get_lametag_frame"),
            close: dl_fn!(lib, "lame_close"),
            version: dl_fn!(lib, "get_lame_version"),
        })
    }).as_ref()
}

/// LAME's version if it can be used (MP3 export), else None
pub fn mp3_encoder() -> Option<String> {
    let l = lame()?;
    let v = unsafe { (l.version)() };
    Some(if v.is_null() { String::new() } else {
        unsafe { CStr::from_ptr(v) }.to_string_lossy().into_owned()
    })
}

/// MP3 writer, mono or joint stereo: LAME's quality 2; a LAME tag (the
/// length, gapless playback) written over the first frame at the end
pub struct Mp3Writer {
    lame: &'static Lame,
    gf: Gf,
    file: BufWriter<File>,
    buf: Vec<u8>,
}

// (the encoder is used by one thread at a time)
unsafe impl Send for Mp3Writer {}

impl Mp3Writer {
    pub fn create(path: &Path, rate: u32, channels: usize, mode: Mp3Mode) -> Result<Self> {
        let Some(lame) = lame() else {
            bail!("MP3 export needs LAME's library, libmp3lame (Fedora: lame-libs; \
                   Debian: libmp3lame0)");
        };
        let file = File::create(path)
            .map_err(|e| Error(format!("{}: {e}", path.display())))?;
        unsafe {
            let gf = (lame.init)();
            if gf.is_null() {
                bail!("cannot create an MP3 encoder");
            }
            let w = Mp3Writer { lame, gf, file: BufWriter::new(file), buf: Vec::new() };
            (lame.set_in_samplerate)(gf, rate as c_int);
            (lame.set_num_channels)(gf, channels as c_int);
            (lame.set_quality)(gf, 2);
            match mode {
                Mp3Mode::Cbr(kbps) => {
                    (lame.set_vbr)(gf, 0);                  // vbr_off
                    (lame.set_brate)(gf, kbps as c_int);
                }
                Mp3Mode::Vbr(q) => {
                    (lame.set_vbr)(gf, 4);                  // vbr_mtrh (the default)
                    (lame.set_vbr_q)(gf, q as c_int);
                }
            }
            if (lame.init_params)(gf) < 0 {
                bail!("the MP3 encoder refused these settings ({mode:?} at {rate} Hz)");
            }
            Ok(w)
        }
    }
}

impl Writer for Mp3Writer {
    fn write(&mut self, l: &[f32], r: &[f32]) -> Result<u64> {
        let n = l.len();
        self.buf.resize(n + n / 4 + 7200, 0);
        let got = unsafe {
            (self.lame.encode_float)(self.gf, l.as_ptr(), r.as_ptr(), n as c_int,
                                     self.buf.as_mut_ptr(), self.buf.len() as c_int)
        };
        if got < 0 {
            bail!("MP3 encoding failed ({got})");
        }
        self.file.write_all(&self.buf[..got as usize])
            .map_err(|e| Error(format!("MP3 writing failed: {e}")))?;
        Ok(clipped(l, r))
    }

    fn finish(mut self: Box<Self>) -> Result<()> {
        self.buf.resize(7200, 0);
        let got = unsafe { (self.lame.flush)(self.gf, self.buf.as_mut_ptr(), 7200) };
        if got < 0 {
            bail!("MP3 encoding failed when finishing the file ({got})");
        }
        self.file.write_all(&self.buf[..got as usize])?;
        // The LAME tag, in place of the first frame written for it
        let mut tag = vec![0u8; 2880];
        let n = unsafe { (self.lame.lametag)(self.gf, tag.as_mut_ptr(), tag.len()) };
        if n > 0 && n <= tag.len() {
            self.file.seek(SeekFrom::Start(0))?;
            self.file.write_all(&tag[..n])?;
        }
        self.file.flush().map_err(|e| Error(format!("MP3 writing failed: {e}")))?;
        Ok(())
    }
}

impl Drop for Mp3Writer {
    fn drop(&mut self) {
        unsafe { (self.lame.close)(self.gf) };
    }
}

// ----------------------------------------------------------------------

type Ope = *mut c_void;

/// libopusenc's functions used
struct OpusEnc {
    comments_create: unsafe extern "C" fn() -> *mut c_void,
    comments_add: unsafe extern "C" fn(*mut c_void, *const c_char, *const c_char) -> c_int,
    comments_destroy: unsafe extern "C" fn(*mut c_void),
    create_file: unsafe extern "C" fn(*const c_char, *mut c_void, i32, c_int, c_int,
                                      *mut c_int) -> Ope,
    ctl: unsafe extern "C" fn(Ope, c_int, ...) -> c_int,
    write_float: unsafe extern "C" fn(Ope, *const c_float, c_int) -> c_int,
    drain: unsafe extern "C" fn(Ope) -> c_int,
    destroy: unsafe extern "C" fn(Ope),
    strerror: unsafe extern "C" fn(c_int) -> *const c_char,
    version: unsafe extern "C" fn() -> *const c_char,
}

/// libopusenc, loaded on first use (None: not installed)
fn opusenc() -> Option<&'static OpusEnc> {
    use crate::dl_fn;
    static LIB: OnceLock<Option<OpusEnc>> = OnceLock::new();
    LIB.get_or_init(|| {
        let lib = crate::dl::Lib::open(&[crate::cstr!("libopusenc.so.0"),
                                         crate::cstr!("libopusenc.so")])?;
        Some(OpusEnc {
            comments_create: dl_fn!(lib, "ope_comments_create"),
            comments_add: dl_fn!(lib, "ope_comments_add"),
            comments_destroy: dl_fn!(lib, "ope_comments_destroy"),
            create_file: dl_fn!(lib, "ope_encoder_create_file"),
            ctl: dl_fn!(lib, "ope_encoder_ctl"),
            write_float: dl_fn!(lib, "ope_encoder_write_float"),
            drain: dl_fn!(lib, "ope_encoder_drain"),
            destroy: dl_fn!(lib, "ope_encoder_destroy"),
            strerror: dl_fn!(lib, "ope_strerror"),
            version: dl_fn!(lib, "ope_get_version_string"),
        })
    }).as_ref()
}

/// libopusenc's version if it can be used (Opus export), else None
pub fn opus_encoder() -> Option<String> {
    let l = opusenc()?;
    let v = unsafe { (l.version)() };
    Some(if v.is_null() { String::new() } else {
        unsafe { CStr::from_ptr(v) }.to_string_lossy().into_owned()
    })
}

/// Opus writer, mono or stereo (Ogg Opus, variable bit rate around `kbps`): any
/// rate in, resampled to 48 kHz by libopusenc; the pre-skip and the
/// end's trimming in the file (gapless)
pub struct OpusWriter {
    lib: &'static OpusEnc,
    enc: Ope,
    channels: usize,
    buf: Vec<f32>,
}

// (the encoder is used by one thread at a time)
unsafe impl Send for OpusWriter {}

impl OpusWriter {
    pub fn create(path: &Path, rate: u32, channels: usize, kbps: u32) -> Result<Self> {
        let Some(lib) = opusenc() else {
            bail!("Opus export needs libopusenc (Fedora: libopusenc; Debian: libopusenc0)");
        };
        let cpath = CString::new(path.as_os_str().as_encoded_bytes())
            .map_err(|_| Error(format!("{}: bad file name", path.display())))?;
        unsafe {
            let comments = (lib.comments_create)();
            if comments.is_null() {
                bail!("cannot create an Opus encoder");
            }
            (lib.comments_add)(comments, crate::cstr!("ENCODER").as_ptr(),
                               crate::cstr!("MixLab").as_ptr());
            let mut err: c_int = 0;
            // (family 0: mono or stereo)
            let enc = (lib.create_file)(cpath.as_ptr(), comments, rate as i32, channels as c_int,
                                        0, &mut err);
            (lib.comments_destroy)(comments);
            if enc.is_null() {
                bail!("{}: cannot create the Opus file: {}", path.display(), lib.error(err));
            }
            let w = OpusWriter { lib, enc, channels, buf: Vec::new() };
            const OPUS_SET_BITRATE_REQUEST: c_int = 4002;
            let ret = (lib.ctl)(enc, OPUS_SET_BITRATE_REQUEST, (kbps * 1000) as i32);
            if ret != 0 {
                bail!("the Opus encoder refused {kbps} kbit/s: {}", lib.error(ret));
            }
            Ok(w)
        }
    }
}

impl OpusEnc {
    fn error(&self, code: c_int) -> String {
        let t = unsafe { (self.strerror)(code) };
        if t.is_null() { format!("error {code}") } else {
            unsafe { CStr::from_ptr(t) }.to_string_lossy().into_owned()
        }
    }
}

impl Writer for OpusWriter {
    fn write(&mut self, l: &[f32], r: &[f32]) -> Result<u64> {
        self.buf.clear();
        self.buf.extend(interleaved(l, r, self.channels));
        let ret = unsafe { (self.lib.write_float)(self.enc, self.buf.as_ptr(), l.len() as c_int) };
        if ret != 0 {
            bail!("Opus encoding failed: {}", self.lib.error(ret));
        }
        Ok(clipped(l, r))
    }

    fn finish(self: Box<Self>) -> Result<()> {
        let ret = unsafe { (self.lib.drain)(self.enc) };
        if ret != 0 {
            bail!("Opus encoding failed when finishing the file: {}", self.lib.error(ret));
        }
        Ok(())
    }
}

impl Drop for OpusWriter {
    fn drop(&mut self) {
        unsafe { (self.lib.destroy)(self.enc) };
    }
}
