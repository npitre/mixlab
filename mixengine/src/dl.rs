// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

//! Libraries loaded when first used (dlopen): no build dependency, the
//! feature only where the library is installed (LAME, Opus); also the
//! functions only some versions of a linked library have (libFLAC's)

use std::ffi::{c_char, c_int, c_void, CStr};

extern "C" {
    fn dlopen(file: *const c_char, mode: c_int) -> *mut c_void;
    fn dlsym(handle: *mut c_void, name: *const c_char) -> *mut c_void;
}

/// A loaded library
#[derive(Clone, Copy)]
pub struct Lib(*mut c_void);

// (a handle, never closed: the same from every thread)
unsafe impl Send for Lib {}
unsafe impl Sync for Lib {}

impl Lib {
    /// The first of these names that loads (None: not installed)
    pub fn open(names: &[&CStr]) -> Option<Lib> {
        const RTLD_NOW: c_int = 2;
        names.iter().map(|n| unsafe { dlopen(n.as_ptr(), RTLD_NOW) })
            .find(|h| !h.is_null()).map(Lib)
    }

    /// A symbol's address (None: not in the library)
    pub fn sym(&self, name: &CStr) -> Option<*mut c_void> {
        let p = unsafe { dlsym(self.0, name.as_ptr()) };
        (!p.is_null()).then_some(p)
    }
}

/// A function of a Lib, as the type expected (`return None` from the
/// caller if missing): `dl_fn!(lib, "op_free")`
#[macro_export]
macro_rules! dl_fn {
    ($lib:expr, $name:literal) => {{
        let p = $lib.sym($crate::cstr!($name))?;
        #[allow(clippy::missing_transmute_annotations)]
        let f = unsafe { std::mem::transmute::<*mut std::ffi::c_void, _>(p) };
        f
    }};
}

#[cfg(test)]
mod tests {
    use super::Lib;

    #[test]
    fn a_library_is_loaded_by_name_and_its_functions_found() {
        assert!(Lib::open(&[crate::cstr!("libmixengine-no-such-library.so")]).is_none());
        // (libm, always there: loaded by the first name that loads)
        let m = Lib::open(&[crate::cstr!("libmixengine-no-such-library.so"),
                            crate::cstr!("libm.so.6")]).expect("libm");
        assert!(m.sym(crate::cstr!("cos")).is_some());
        assert!(m.sym(crate::cstr!("mixengine_no_such_function")).is_none());
    }
}
