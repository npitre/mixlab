#!/bin/bash
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# The source tarball the packages are built from: dist/mixlab-VERSION.tar.gz
# (make dist).  What is committed (git archive of HEAD: uncommitted
# changes are left out, and said), plus the engine's Rust crates when
# `make crates` put them in mixengine/vendor: the tarball then builds
# without a network.
#
# The same commit (and crates or not) gives the same tarball: files in name order, owned by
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

with="without the Rust crates: make crates first puts them in"
if [ -e mixengine/vendor/config.toml ]; then
    cp -r mixengine/vendor "$work/$name/mixengine/vendor"
    # (every crate of the committed Cargo.lock, whatever the platform)
    if ! (cd "$work/$name/mixengine" && $CARGO --config vendor/config.toml tree --frozen \
              -e all --target all >/dev/null 2>"$work/tree.log"); then
        cat "$work/tree.log" >&2
        echo "The crates in mixengine/vendor are not those of the committed Cargo.lock: make crates" >&2
        exit 1
    fi
    with="with the Rust crates"
fi

stamp=$(git log -1 --format=%ct HEAD)
tar -C "$work" --sort=name --mtime="@$stamp" --owner=0 --group=0 --numeric-owner \
    -cf - "$name" | gzip -9n > "$out/$name.tar.gz.new"
mv -f "$out/$name.tar.gz.new" "$out/$name.tar.gz"
echo "$out/$name.tar.gz ($(du -h "$out/$name.tar.gz" | cut -f1), $with)"
