#!/bin/bash
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# Build MixLab and run its tests on Ubuntu 24.04, the baseline (its own
# packages: cargo 1.75, PipeWire 1.0...), in a container (podman).
#
#   tools/test-ubuntu.sh      the working tree (uncommitted changes too)
#
# Builds (make), runs the tests (make test), then installs MixLab (make
# install) and checks the installed copy starts and finds its engine, its
# plugin checker too.
#
# The image (mixlab-ubuntu-24.04) holds the packages README.md's install
# asks for, plus what the tests use (pytest, numpy, scipy, the flac,
# lame and opusenc tools, the Opus libraries, ffmpeg, the plugins
# docs/RECOMMENDED_PLUGINS.md installs, the LADSPA ones of the engine's
# tests, and PipeWire with the ALSA headers for the engine's device
# test).  It is built once, then reused until its recipe here changes.
# The cargo registry is kept in a volume (mixlab-ubuntu-cargo) so that
# crates are downloaded once.  Nothing plays through a real device: the
# device test runs a private PipeWire with a test device of its own.
set -e
cd "$(dirname "$0")/.."
IMAGE=mixlab-ubuntu-24.04

RECIPE=$(cat <<'EOF'
FROM docker.io/library/ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    make cargo pkg-config libclang-dev \
    libflac-dev libmpg123-dev liblilv-dev librubberband-dev libpipewire-0.3-dev libdbus-1-dev \
    python3-yaml python3-soundfile \
    python3-pytest python3-numpy python3-scipy \
    flac lame opus-tools libopusfile0 libopusenc0 ffmpeg cmt ca-certificates \
    rev-plugins swh-plugins lsp-plugins-lv2 x42-plugins dragonfly-reverb-lv2 calf-plugins \
    pipewire pipewire-bin libasound2-dev gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*
EOF
)
# (built again when the recipe above changes: the image is labelled with
# its hash)
HASH=$(sha256sum <<<"$RECIPE" | cut -c1-16)
if [ "$(podman image inspect --format '{{index .Labels "mixlab.recipe"}}' "$IMAGE" 2>/dev/null)" \
     != "$HASH" ]; then
    podman build -t "$IMAGE" - <<<"$RECIPE
LABEL mixlab.recipe=$HASH"
fi

# The working tree's files (tracked, and new ones not ignored), not the
# builds
git ls-files -z -co --exclude-standard | tar --null -T - -c | \
    podman run --rm -i -v mixlab-ubuntu-cargo:/root/.cargo/registry "$IMAGE" \
               bash -c 'mkdir /src && tar -x -C /src && cd /src && make crates && make && make test &&
                        make install PREFIX=/opt/mixlab && /opt/mixlab/bin/mixlab --help >/dev/null &&
                        /opt/mixlab/bin/mixlab-ctl --help >/dev/null &&
                        python3 -c "import sys; sys.path.insert(0, \"/opt/mixlab/lib/mixlab\")
from mixlab.engine import import_mixengine; f = import_mixengine().__file__
assert f.startswith(\"/opt/mixlab/\"), f; print(\"installed:\", f)" &&
                        cd / && XDG_CACHE_HOME=/tmp/check /opt/mixlab/bin/mixlab-check-plugins lowpass &&
                        grep "^OK lowpass: " /tmp/check/mixlab/plugin-check.txt && cd /src &&
                        make uninstall PREFIX=/opt/mixlab && test ! -e /opt/mixlab/bin/mixlab'
