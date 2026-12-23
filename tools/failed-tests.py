#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Python tests that failed in the last pytest run, one per line
(from pytest's cache, .pytest_cache/v/cache/lastfailed): for make test,
whose summary comes after the engine's tests' output."""

import json
import sys
from pathlib import Path

path = Path(__file__).resolve().parent.parent / ".pytest_cache" / "v" / "cache" / "lastfailed"
try:
    failed = json.loads(path.read_text())
except (OSError, ValueError):
    print("  (see pytest's summary above)")
    sys.exit(0)
for test in sorted(failed):
    print(f"  {test}")
