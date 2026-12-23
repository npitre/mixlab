#!/bin/bash
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# The source tarball the packages are built from: dist/mixlab-VERSION.tar.gz
# (make dist).  What is committed (git archive of HEAD: uncommitted
# changes are left out, and said), plus the engine's Rust crates
# vendored in mixengine/vendor, with a cargo configuration that takes
# them from there: the tarball builds offline (`make CARGO="cargo
# --frozen"`), as distributions' build systems do.
#
# The same commit gives the same tarball: files in name order, owned by
# root, dated as the commit.
#
#   tools/make-dist.sh            # dist/mixlab-VERSION.tar.gz
#   DIST_DIR=/tmp/x tools/make-dist.sh
set -euo pipefail

cd "$(dirname "$0")/.."
CARGO=${CARGO:-cargo}
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' mixlab/__init__.py)
[ -n "$version" ] || { echo "no __version__ in mixlab/__init__.py" >&2; exit 1; }
name=mixlab-$version
out=${DIST_DIR:-dist}
mkdir -p "$out"
out=$(cd "$out" && pwd)

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "Note: uncommitted changes are not in the tarball (it is made from HEAD)" >&2
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git archive --format=tar --prefix="$name/" HEAD | tar -x -C "$work"

# The crates, as Cargo.lock pins them
# (cargo's messages only if it fails: its hint about a configuration is
# what follows)
if ! (cd "$work/$name/mixengine" && $CARGO vendor --locked --versioned-dirs vendor \
          >/dev/null 2>"$work/vendor.log"); then
    cat "$work/vendor.log" >&2
    exit 1
fi
# Cargo 1.75 (Ubuntu 24.04's, the baseline) reads every vendored
# manifest, even of crates for other platforms (from the crates.io index
# it does not): one of the 2024 edition stops it.  Pin an older version
# of that crate in Cargo.lock (cargo update -p CRATE --precise VERSION).
newer=$(grep -l '^edition = "2024"' "$work/$name"/mixengine/vendor/*/Cargo.toml || true)
if [ -n "$newer" ]; then
    echo "Crates of the 2024 edition, which cargo 1.75 cannot read:" >&2
    for m in $newer; do echo "  $(basename "$(dirname "$m")")" >&2; done
    exit 1
fi
mkdir -p "$work/$name/.cargo"
cat > "$work/$name/.cargo/config.toml" <<'EOF'
# The engine's crates, vendored (tools/make-dist.sh): no network needed
# (paths are from this directory's parent: the source tree's top)
[source.crates-io]
replace-with = "vendored-sources"

[source.vendored-sources]
directory = "mixengine/vendor"
EOF

stamp=$(git log -1 --format=%ct HEAD)
tar -C "$work" --sort=name --mtime="@$stamp" --owner=0 --group=0 --numeric-owner \
    -cf - "$name" | gzip -9n > "$out/$name.tar.gz.new"
mv -f "$out/$name.tar.gz.new" "$out/$name.tar.gz"
echo "$out/$name.tar.gz ($(du -h "$out/$name.tar.gz" | cut -f1))"
