#!/bin/sh
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

# Check every installed LADSPA, LV2 and CLAP effect (crashes, hangs, NaN or
# blow-ups at its defaults...) and record the results where MixLab's
# effect browser finds them: the effects that fail are not offered.
#
#   tools/check-plugins.sh [-j N] [WORD...]
#
# For the source tree.  When MixLab is installed, mixlab-check-plugins
# does the same.  This script builds the engine if needed, then runs
# mixlab/check_plugins.py, which documents the results and statuses.
set -e
cd "$(dirname "$0")/.."
make -s engine
exec python3 -m mixlab.check_plugins "$@"
