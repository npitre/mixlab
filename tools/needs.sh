#!/bin/bash
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# Whether what MixLab needs is installed.  What is missing is said together,
# with the command that installs it where the distribution is known.
#
#   tools/needs.sh           what builds the engine: silent when all is here
#                            (make, before it builds)
#   tools/needs.sh --report  what is here, with its version, the Rust crates
#                            (tools/crates.sh) and what MixLab runs with too
#                            (make checks)
set -euo pipefail
cd "$(dirname "$0")/.."

CARGO=${CARGO:-cargo}
OS_RELEASE=${OS_RELEASE:-/etc/os-release}     # (another one: the tests)
report=
[ "${1:-}" != --report ] || report=1

system= as=
if [ -r "$OS_RELEASE" ]; then
    # (its own words first: "ubuntu debian")
    for id in $(. "$OS_RELEASE"; echo "${ID:-} ${ID_LIKE:-}"); do
        case "$id" in
            fedora) system=1 install="sudo dnf install" ;;
            debian|ubuntu) system=2 install="sudo apt install" ;;
            gentoo) system=3 install="emerge --ask --noreplace" as=", as root" ;;
        esac
        [ -z "$system" ] || break
    done
fi

missing=() packages=()
# lacks WHAT FEDORA DEBIAN GENTOO: what it is, and its package in each
lacks() {
    missing+=("$1")
    [ -z "$system" ] || packages+=("${@:system+1:1}")
}
# has WHAT [VERSION]
has() {
    [ -z "$report" ] || echo "  $1${2:+ $2}"
}
# say_missing INTRODUCTION: what lacks noted, and how to install it.  Fails if
# nothing was.
say_missing() {
    [ ${#missing[@]} != 0 ] || return 1
    local list
    printf -v list ', %s' "${missing[@]}"
    echo "$1: ${list:2}."
    if [ -n "$system" ]; then
        echo "To install them$as:"
        echo "  $install ${packages[*]}"
    else
        echo "Install them from your distribution (libraries: with their development files)."
    fi
    missing=() packages=()
}

# Where bindgen (clang-sys) finds libclang: its path, or nothing
find_libclang() {
    local dirs=(${LIBCLANG_PATH:+"$LIBCLANG_PATH"}
                /usr/lib* /usr/lib/*-linux-* /usr/lib*/llvm* /usr/lib*/llvm*/lib*
                /usr/lib/llvm/*/lib* /usr/local/lib* /usr/local/llvm*/lib*)
    local llvm dir
    if llvm=$("${LLVM_CONFIG_PATH:-llvm-config}" --libdir 2>/dev/null); then dirs+=("$llvm"); fi
    for dir in "${dirs[@]}"; do
        # (not libclang-cpp.so, which is something else)
        compgen -G "$dir/libclang.so*" || compgen -G "$dir/libclang-[0-9]*.so*" || continue
        return 0
    done
    { ldconfig -p 2>/dev/null || /sbin/ldconfig -p 2>/dev/null || true; } |
        grep -oE '/.*/libclang(-[0-9.]+)?\.so.*' || true
}

# -- What builds the engine --------------------------------------------------

[ -z "$report" ] || echo "To build the audio engine:"
cargo=
if version=$(eval "$CARGO --version" 2>/dev/null); then
    if [[ $version =~ ([0-9]+)\.([0-9]+)[0-9.]* ]] &&
       (( BASH_REMATCH[1] * 1000 + BASH_REMATCH[2] < 1075 )); then
        echo "The audio engine needs Rust 1.75 or newer, and this is $version." >&2
        echo "https://rustup.rs has the latest, if your distribution does not." >&2
        exit 1
    fi
    cargo=1
    has "Rust (cargo)" "${BASH_REMATCH[0]:-}"
else
    lacks "Rust's cargo" cargo cargo dev-lang/rust-bin
fi
compiler=${CC:-cc}
command -v "$compiler" >/dev/null || compiler=gcc
if command -v "$compiler" >/dev/null; then
    [ -z "$report" ] || has "C compiler" "$("$compiler" -dumpfullversion -dumpversion 2>/dev/null || true)"
else
    lacks "a C compiler" gcc gcc sys-devel/gcc
fi
# (the engine is a module of the Python that runs the build)
python=
if command -v python3 >/dev/null; then
    python=1
    [ -z "$report" ] || has "Python" "$(python3 -c 'import platform; print(platform.python_version())')"
else
    lacks "Python" python3 python3 dev-lang/python
fi
libclang=$(find_libclang)
if [ -n "$libclang" ]; then
    # (the version: in the name of the file the links lead to)
    [ -z "$report" ] ||
        has "libclang" "$(readlink -f "${libclang%%$'\n'*}" | grep -oE '[0-9]+(\.[0-9]+)*(\.so)?$' |
                          sed 's/\.so$//' || true)"
elif [ -z "${LIBCLANG_PATH:-}" ]; then
    lacks "libclang" clang-devel libclang-dev llvm-core/clang
fi
# (pkg-config finds the libraries: without it, which ones are missing is not
# known, and all of them are listed as required)
list_is=Missing
if command -v pkg-config >/dev/null; then
    has_library() { pkg-config --exists "$1"; }
    [ -z "$report" ] || has "pkg-config" "$(pkg-config --version)"
else
    has_library() { false; }
    list_is=Required
    lacks "pkg-config" pkgconf-pkg-config pkg-config virtual/pkgconfig
fi
while read -r module what fedora debian gentoo; do
    if has_library "$module"; then
        [ -z "$report" ] || has "${what//_/ }" "$(pkg-config --modversion "$module")"
    else
        lacks "${what//_/ }" "$fedora" "$debian" "$gentoo"
    fi
done <<'END'
flac libFLAC flac-devel libflac-dev media-libs/flac
libmpg123 mpg123 mpg123-devel libmpg123-dev media-sound/mpg123-base
lilv-0 lilv lilv-devel liblilv-dev media-libs/lilv
rubberband Rubber_Band rubberband-devel librubberband-dev media-libs/rubberband
libpipewire-0.3 PipeWire pipewire-devel libpipewire-0.3-dev media-video/pipewire
dbus-1 libdbus dbus-devel libdbus-1-dev sys-apps/dbus
END

if [ -z "$report" ]; then
    if say_missing "The audio engine cannot be built yet.  $list_is" >&2; then
        echo "Then run make again." >&2
        exit 1
    fi
    exit 0
fi

# -- The rest, for the report --------------------------------------------------

ready=1
crates=
if [ -n "$cargo" ]; then
    crates=$(tools/crates.sh check 2>&1) || ready=0
    [ $ready = 0 ] || has "Rust crates: $(tools/crates.sh where)"
fi
if say_missing "The audio engine cannot be built yet.  $list_is"; then ready=0; fi
[ -z "$crates" ] || printf '%s\n' "$crates"

echo "To run MixLab:"
while read -r module distribution fedora debian gentoo; do
    if version=$([ -n "$python" ] && python3 - "$module" "$distribution" 2>/dev/null <<'END'
import importlib, importlib.metadata, sys
module = importlib.import_module(sys.argv[1])
try:
    print(importlib.metadata.version(sys.argv[2]))
except importlib.metadata.PackageNotFoundError:
    print(getattr(module, "__version__", ""))
END
    ); then
        has "$distribution" "$version"
    else
        lacks "$distribution" "$fedora" "$debian" "$gentoo"
    fi
done <<'END'
yaml PyYAML python3-pyyaml python3-yaml dev-python/pyyaml
numpy NumPy python3-numpy python3-numpy dev-python/numpy
soundfile soundfile python3-soundfile python3-soundfile dev-python/soundfile
END
if version=$(pw-dump --version 2>/dev/null); then
    has "PipeWire's tools" "$(grep -oE '[0-9]+(\.[0-9]+)+' <<<"$version" | tail -1 || true)"
else
    lacks "PipeWire's tools" pipewire-utils pipewire-bin media-video/pipewire
fi
if say_missing "MixLab cannot run yet.  Missing"; then ready=0; fi

echo "Optional:"
# (loaded as the engine loads them; opusfile does not say its version.
# Without Python: looked for only)
in_cache() { { ldconfig -p 2>/dev/null || /sbin/ldconfig -p 2>/dev/null || true; } | grep -F "$1" >/dev/null; }
while read -r library function what fedora debian gentoo; do
    if [ -z "$python" ]; then
        version=
        in_cache "$library"
    else
        version=$(python3 - "$library" "$function" 2>/dev/null <<'END'
import ctypes, re, sys
library = ctypes.CDLL(sys.argv[1])
if sys.argv[2] != "-":
    function = getattr(library, sys.argv[2])
    function.restype = ctypes.c_char_p
    print(re.sub(r"^\D+", "", function().decode()))
END
        )
    fi && has "${what//_/ }" "$version" ||
        lacks "${what//_/ }" "$fedora" "$debian" "$gentoo"
done <<'END'
libmp3lame.so.0 get_lame_version LAME_(MP3_export) lame-libs libmp3lame0 media-sound/lame
libopusenc.so.0 ope_get_version_string libopusenc_(Opus_export) libopusenc libopusenc0 media-libs/libopusenc
libopusfile.so.0 - opusfile_(Opus_files) opusfile libopusfile0 media-libs/opusfile
END
while read -r command what fedora debian gentoo; do
    if command -v "$command" >/dev/null; then
        has "${what//_/ }"
    else
        lacks "${what//_/ }" "$fedora" "$debian" "$gentoo"
    fi
done <<'END'
wpctl WirePlumber_(volume_of_the_devices) wireplumber wireplumber media-video/wireplumber
amixer ALSA's_tools_(volume_of_the_sound_cards) alsa-utils alsa-utils media-sound/alsa-utils
END
say_missing "Not installed, and MixLab works without them" || true

if [ $ready = 1 ]; then
    echo "Everything needed is here: run make."
else
    echo "Something needed is missing: see above."
    exit 1
fi
