# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Makefile's check of the paths it installs to and removes"""

import subprocess
from pathlib import Path

import pytest


@pytest.mark.parametrize("prefix", ["/nowhere ", "/no where", "/nowhere*", "/no;where"])
@pytest.mark.parametrize("target", ["install", "uninstall"])
def test_a_prefix_the_shell_would_split_is_refused(prefix, target):
    # (-n: nothing is run, were it taken)
    made = subprocess.run(["make", "-n", target, f"PREFIX={prefix}"], capture_output=True,
                          text=True, cwd=Path(__file__).resolve().parent.parent)
    assert made.returncode != 0 and "PREFIX and DESTDIR" in made.stderr
