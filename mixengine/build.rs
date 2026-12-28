// SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
// SPDX-License-Identifier: GPL-3.0-or-later

// C bindings generated from the system headers: libFLAC and libmpg123
// (decoding, FLAC export), lilv (LV2 plugins), PipeWire (audio output,
// with a few C helpers in pwshim.c, which also asks RealtimeKit through
// libdbus).

use std::path::PathBuf;
use std::process::Command;

fn pkg_config_cflags(lib: &str) -> Vec<String> {
    let out = Command::new("pkg-config").args(["--cflags", lib]).output()
        .unwrap_or_else(|_| panic!("pkg-config not found"));
    assert!(out.status.success(), "pkg-config: {lib} not found (install its development package)");
    String::from_utf8(out.stdout).unwrap().split_whitespace().map(String::from).collect()
}

fn main() {
    println!("cargo:rustc-link-lib=FLAC");
    println!("cargo:rustc-link-lib=mpg123");
    println!("cargo:rustc-link-lib=lilv-0");
    println!("cargo:rustc-link-lib=rubberband");
    println!("cargo:rerun-if-changed=wrapper.h");
    println!("cargo:rerun-if-changed=lilv.h");
    println!("cargo:rerun-if-changed=pipewire.h");
    println!("cargo:rerun-if-changed=pwshim.c");
    let pw_flags = pkg_config_cflags("libpipewire-0.3");
    let mut shim = cc::Build::new();
    shim.file("pwshim.c");
    for f in pw_flags.iter().chain(&pkg_config_cflags("dbus-1")) {
        shim.flag(f);
    }
    shim.compile("pwshim");
    // (for Debian's dh-cargo-built-using, which lists what is linked in: this
    // library's source is ours)
    println!("dh-cargo:deb-built-using=pwshim=0={}", env!("CARGO_MANIFEST_DIR"));
    // (after the shim, which uses it: linked in that order, or the shim's
    // calls are left undefined where the linker drops what nothing used
    // yet, as in the unit tests' build)
    println!("cargo:rustc-link-lib=pipewire-0.3");
    // (RealtimeKit, asked over D-Bus: see pwshim.c)
    println!("cargo:rustc-link-lib=dbus-1");
    let out = PathBuf::from(std::env::var("OUT_DIR").unwrap());
    bindgen::Builder::default()
        .header("wrapper.h")
        .allowlist_function("FLAC__.*")
        .allowlist_type("FLAC__.*")
        .allowlist_var("FLAC__.*")
        .allowlist_function("mpg123_.*")
        .allowlist_type("mpg123_.*")
        .allowlist_var("MPG123_.*")
        .allowlist_type("mpg123_parms|mpg123_flags|mpg123_enc_enum|mpg123_errors")
        .prepend_enum_name(false)
        .layout_tests(false)
        .generate()
        .expect("bindgen failed")
        .write_to_file(out.join("bindings.rs"))
        .expect("cannot write bindings");
    bindgen::Builder::default()
        .header("lilv.h")
        .clang_args(pkg_config_cflags("lilv-0"))
        .allowlist_function("lilv_.*")
        .allowlist_type("LilvInstanceImpl|LV2_Descriptor|LV2_Feature")
        .layout_tests(false)
        .generate()
        .expect("bindgen failed (lilv)")
        .write_to_file(out.join("lilv_bindings.rs"))
        .expect("cannot write lilv bindings");
    bindgen::Builder::default()
        .header("pipewire.h")
        .clang_args(&pw_flags)
        .allowlist_function("pw_init|pw_thread_loop_.*|pw_stream_.*|pw_properties_new|pw_properties_set")
        .allowlist_function("mixengine_pw_.*")
        .allowlist_type("pw_buffer|pw_time|pw_stream_events|pw_stream_state|spa_hook")
        .allowlist_var("PW_VERSION_STREAM_EVENTS")
        .allowlist_type("pw_stream_flags|spa_direction")
        .prepend_enum_name(false)
        .layout_tests(false)
        .generate()
        .expect("bindgen failed (pipewire)")
        .write_to_file(out.join("pw_bindings.rs"))
        .expect("cannot write pipewire bindings");
}
