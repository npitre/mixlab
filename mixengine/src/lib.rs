// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! MixLab audio engine (see docs/technical/ENGINE_DESIGN.md)

/// A C string literal (`c"..."` needs Rust 1.77; the baseline, Ubuntu
/// 24.04, has 1.75): `cstr!("clap.params")`, a `&'static CStr`, in
/// constants too
#[macro_export]
macro_rules! cstr {
    ($s:literal) => {
        match ::std::ffi::CStr::from_bytes_with_nul(concat!($s, "\0").as_bytes()) {
            Ok(c) => c,
            Err(_) => panic!("a C string literal holds a NUL"),
        }
    };
}

pub mod cache;
pub mod dl;
pub mod dsp;
pub mod effects;
pub mod encode;
pub mod engine;
pub mod envelope;
pub mod error;
pub mod export;
pub mod feed;
pub mod mixer;
pub mod outcache;
pub mod output;
pub mod parallel;
pub mod ffi;
pub mod follow;
pub mod heard;
pub mod loudness;
pub mod queue;
pub mod record;
pub mod resample;
pub mod rest;
pub mod routing;
pub mod source;
pub mod stretch;
#[cfg(feature = "python")]
mod python;
