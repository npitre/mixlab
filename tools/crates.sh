#!/bin/bash
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# The Rust crates the engine is built from, and cargo run with them.
#
#   tools/crates.sh check [--tests]   are they here? (make, before it builds)
#   tools/crates.sh where [--tests]   say which ones a build takes
#   tools/crates.sh cargo COMMAND...  cargo on the engine, with them (add
#                                     --tests before COMMAND for the tests')
#   tools/crates.sh fetch             download them (make crates)
#
# They are the first of these that has all that is needed:
#   - bundled: in mixengine/vendor, where fetch puts them (not in the
#     repository; make clean removes it);
#   - kept: what cargo has kept from earlier downloads (~/.cargo);
#   - system: the distribution's packages (/usr/share/cargo/registry).
# The first two are at the versions of Cargo.lock; the system's are any that
# Cargo.toml accepts.  RUST_CRATES=bundled, kept or system takes only that one.
# Nothing but fetch downloads.
set -euo pipefail

cd "$(dirname "$0")/.."
# (a command as the Makefile's recipes take it: "cargo --locked", say)
CARGO=${CARGO:-cargo}
run_cargo() { eval "$CARGO \"\$@\""; }
RUST_CRATES=${RUST_CRATES:-}
case "$RUST_CRATES" in
    ""|bundled|kept|system) ;;
    *) echo "RUST_CRATES is bundled, kept or system, not \"$RUST_CRATES\"" >&2; exit 2 ;;
esac
REGISTRY=${REGISTRY:-/usr/share/cargo/registry}     # (another one: the tests)

if ! run_cargo --version >/dev/null 2>&1; then
    echo "The audio engine needs Rust's cargo, and \"$CARGO\" does not run." >&2
    echo "Install it: README.md, Install, has the command for your system." >&2
    exit 1
fi

tests=
from=()                             # (cargo's options for the crates taken)
manifest=mixengine/Cargo.toml

# The crate as the system's crates build it, without Cargo.lock: a directory
# of links to it, where cargo writes a Cargo.lock of its own.  Without the
# crates of the tests in its Cargo.toml, unless they are run: cargo wants
# even those it does not use.
system_tree() {
    local tree=mixengine/target/system-crates${tests:+-tests} file
    mkdir -p "$tree"
    for file in mixengine/*; do
        case "${file##*/}" in
            Cargo.*|target|vendor|vendor.new) ;;
            *) ln -sfn "../../${file##*/}" "$tree/${file##*/}" ;;
        esac
    done
    if [ -n "$tests" ]; then
        cat mixengine/Cargo.toml
    else
        sed '/^\[dev-dependencies\]/,/^$/d' mixengine/Cargo.toml
    fi > "$tree/Cargo.toml.new"
    # (written only when it changes: cargo builds again what is newer)
    if cmp -s "$tree/Cargo.toml.new" "$tree/Cargo.toml"; then
        rm "$tree/Cargo.toml.new"
    else
        mv "$tree/Cargo.toml.new" "$tree/Cargo.toml"
    fi
    # (the versions installed now, not those of an earlier build)
    rm -f "$tree/Cargo.lock"
    manifest=$tree/Cargo.toml
}

# Whether all that a build needs is there (tree reads every crate it does,
# and those only: cargo keeps just what a build used)
errors=
complete() {
    local edges=normal,build
    [ -z "$tests" ] || edges=all
    errors=$(run_cargo "${from[@]}" tree --offline --manifest-path "$manifest" -e "$edges" \
                 --features python 2>&1 >/dev/null)
}

# Chooses the crates: source, from, manifest.  Fails if none are complete.
source=
choose() {
    # (a distribution's package, which removes Cargo.lock and sets cargo to
    # its own crates: cargo says itself what is missing)
    if [ ! -e mixengine/Cargo.lock ]; then source=package; return 0; fi
    if [ -e mixengine/vendor/config.toml ] && [[ $RUST_CRATES = "" || $RUST_CRATES = bundled ]]; then
        source=bundled from=(--config mixengine/vendor/config.toml)
        complete
        return
    fi
    if [[ $RUST_CRATES = "" || $RUST_CRATES = kept ]]; then
        source=kept
        if complete; then return 0; fi
        case "$errors" in
            *offline*) ;;
            *) printf '%s\n' "$errors" >&2; exit 1 ;;
        esac
    fi
    if [[ $RUST_CRATES = "" || $RUST_CRATES = system ]] && [ -d "$REGISTRY" ]; then
        source=system
        from=(--config 'source.crates-io.replace-with="system"'
              --config "source.system.directory=\"$REGISTRY\"")
        system_tree
        if complete; then return 0; fi
    fi
    source=
    return 1
}

# What the distribution packages: distro is "good" (and install the command
# that installs its crates), "old", or empty (none, or not known).  The
# version of pyo3 tells: Cargo.toml's range (tests/test_makefile.py checks it).
PYO3_MINORS="27 30"
distro= install=
ask_distribution() {
    local version=
    if command -v dnf >/dev/null; then
        # (from what dnf has kept: no network, and quick)
        version=$(dnf -q --cacheonly repoquery --latest-limit=1 --qf '%{version}\n' \
                      rust-pyo3+default-devel 2>/dev/null | tail -1) || version=
        # (Fedora 44 and later have it: nothing kept to ask)
        if [ -z "$version" ] && [ "$(rpm -E '%{?fedora}')" -ge 44 ] 2>/dev/null; then version=0.27; fi
        install="sudo dnf install --setopt=install_weak_deps=False rust-bindgen+default-devel rust-cc+default-devel"
        install+=" rust-pyo3+default-devel rust-pyo3+extension-module-devel"
        [ -z "$tests" ] || install+=" rust-md5+default-devel rust-proptest+default-devel"
    elif command -v apt-cache >/dev/null; then
        version=$(apt-cache policy librust-pyo3-dev 2>/dev/null | sed -n 's/^ *Candidate: \([0-9].*\)/\1/p')
        install="sudo apt install --no-install-recommends librust-bindgen-dev librust-cc-dev librust-pyo3-dev"
        [ -z "$tests" ] || install+=" librust-md5-dev librust-proptest-dev"
    fi
    if [[ $version =~ ^0\.([0-9]+) ]]; then
        distro=good
        (( BASH_REMATCH[1] <= ${PYO3_MINORS#* } )) || distro=
        (( BASH_REMATCH[1] >= ${PYO3_MINORS% *} )) || distro=old
    fi
}

check() {
    if choose; then return 0; fi
    if [ "$source" = bundled ]; then
        echo "The Rust crates in mixengine/vendor are not those this version needs."
        printf '%s\n' "To download them again:" "  make crates" "Then run make again."
        exit 1
    fi
    case "$RUST_CRATES" in
        bundled) echo "The Rust crates are not bundled in mixengine/vendor." ;;
        kept) echo "Cargo has not kept the Rust crates that the audio engine is built from." ;;
        system) echo "The Rust crates of the system do not have all that the audio engine needs." ;;
        *) echo "The Rust crates that the audio engine is built from are not here." ;;
    esac
    local or=
    if [[ $RUST_CRATES = "" || $RUST_CRATES = system ]]; then
        ask_distribution
        case "$distro" in
            good) printf '%s\n' "To install your distribution's:" "  $install"; or="Or to" ;;
            old) echo "Your distribution's are too old." ;;
        esac
    fi
    if [ "$RUST_CRATES" != system ] || [ "$distro" != good ]; then
        printf '%s\n' "${or:-To} download them:" "  make crates"
    fi
    echo "Then run make again."
    exit 1
} >&2

where() {
    choose || exit 1
    case "$source" in
        bundled) echo "bundled, in mixengine/vendor (make crates)" ;;
        kept) echo "downloaded earlier by cargo, in ${CARGO_HOME:-~/.cargo}" ;;
        *) echo "the system's packages" ;;
    esac
}

# cargo COMMAND..., on the crate, with the crates chosen
with_crates() {
    check
    local command=$1
    shift
    CARGO_NET_OFFLINE=true run_cargo "${from[@]}" "$command" --manifest-path "$manifest" "$@"
}

fetch() {
    cd mixengine
    local new=vendor.new
    rm -rf "$new"
    log=$(mktemp)
    trap 'rm -rf "$log" vendor.new' EXIT
    # (cargo's messages only if it fails)
    if ! run_cargo vendor --locked --versioned-dirs "$new" >/dev/null 2>"$log"; then
        cat "$log" >&2
        exit 1
    fi
    # Cargo 1.75 (Ubuntu 24.04's, the baseline) reads every vendored
    # manifest, even of crates for other platforms (from the crates.io
    # index it does not): one of the 2024 edition stops it.  Pin an older
    # version of that crate in Cargo.lock (cargo update -p CRATE --precise
    # VERSION).
    local newer m
    newer=$(grep -l '^edition = "2024"' "$new"/*/Cargo.toml || true)
    if [ -n "$newer" ]; then
        echo "Crates of the 2024 edition, which cargo 1.75 cannot read:" >&2
        for m in $newer; do echo "  $(basename "$(dirname "$m")")" >&2; done
        exit 1
    fi
    cat > "$new/config.toml" <<'END'
# The engine's crates, from this directory (tools/crates.sh)
[source.crates-io]
replace-with = "vendored-sources"

[source.vendored-sources]
directory = "vendor"
END
    rm -rf vendor
    mv "$new" vendor
    echo "The engine's Rust crates are in mixengine/vendor ($(du -sh vendor | cut -f1))"
}

what=${1:-}
[ $# = 0 ] || shift
if [ "${1:-}" = --tests ]; then tests=1; shift; fi
case "$what" in
    check) check ;;
    where) where ;;
    cargo) with_crates "$@" ;;
    fetch) fetch ;;
    *) echo "usage: tools/crates.sh check | where | cargo [--tests] ... | fetch" >&2; exit 2 ;;
esac
