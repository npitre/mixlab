#!/bin/bash
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# Download the demos' audio (make demos): each archive listed in
# demos/demos.list, checked against its SHA-256, unpacked into
# demos/NAME/audio beside the demo's project file.  A demo already
# unpacked is skipped.  An archive put by hand in demos/.zips (fetched
# from the library's listing, its address having moved) is used as it
# is, if its checksum matches.
#
#   tools/fetch-demos.sh [NAME...]    (all of them without a name)
#   KEEP_ZIPS=1 tools/fetch-demos.sh  keeps the archives in demos/.zips
set -u
cd "$(dirname "$0")/../demos" || exit 1
for tool in curl unzip sha256sum; do
    command -v $tool >/dev/null || { echo "$tool is needed: please install it" >&2; exit 1; }
done
mkdir -p .zips
failed=0
LISTING=https://cambridge-mt.com/ms3/mtk/
while read -r name sum url artist; do
    case "$name" in ''|'#'*) continue ;; esac
    if [ $# -gt 0 ] && ! printf '%s\n' "$@" | grep -qx -- "$name"; then
        continue
    fi
    if [ -e "$name/audio/.complete" ]; then
        echo "$name: already there"
        continue
    fi
    zip=".zips/${url##*/}"
    if [ ! -e "$zip" ]; then
        echo "$name: downloading ${url##*/}"
        if ! curl -fL --retry 3 --progress-bar -o "$zip.part" "$url"; then
            rm -f "$zip.part"
            echo "$name: the download failed.  Download the archive of $artist" >&2
            echo "  from $LISTING into demos/.zips/, and run make demos again." >&2
            failed=1
            continue
        fi
        mv "$zip.part" "$zip"
    fi
    if [ "$(sha256sum < "$zip" | cut -d' ' -f1)" != "$sum" ]; then
        echo "$name: ${zip#.zips/} is not the archive the demo was made with" >&2
        echo "  (its checksum differs: the library may have changed it)." >&2
        echo "  It is listed under $artist at $LISTING" >&2
        failed=1
        continue
    fi
    rm -rf "$name/audio"
    mkdir -p "$name/audio"
    if ! unzip -q -j -o "$zip" -d "$name/audio"; then
        echo "$name: ${zip#.zips/} could not be unpacked" >&2
        failed=1
        continue
    fi
    # (the copies of macOS's file details some archives hold, ._NAME)
    rm -f "$name/audio"/._*
    touch "$name/audio/.complete"
    [ -n "${KEEP_ZIPS:-}" ] || rm -f "$zip"
    echo "$name: ready (open demos/$name/$name.mixlab)"
done < demos.list
exit $failed
