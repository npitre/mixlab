# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The manual pages in man/: each names every option its command's
--help lists, and MixLab's version"""

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from mixlab import __version__

ROOT = Path(__file__).resolve().parent.parent

COMMANDS = {
    "mixlab.1": [sys.executable, str(ROOT / "mixlab.py"), "--help"],
    "mixlab-ctl.1": [sys.executable, str(ROOT / "tools" / "mixlab-ctl"), "--help"],
    "mixlab-check-plugins.1": None,    # (no --help: its options are -j and WORDs)
    "mixlab-console-keys.1": [sys.executable, str(ROOT / "tools" / "mixlab-console-keys"), "--help"],
    "nama2mixlab.1": [sys.executable, str(ROOT / "tools" / "nama2mixlab"), "--help"],
    "mixlab2nama.1": [sys.executable, str(ROOT / "tools" / "mixlab2nama"), "--help"],
}


def page(name):
    # (as man shows it: "\-" is a plain hyphen)
    return (ROOT / "man" / name).read_text().replace("\\-", "-")


@pytest.mark.parametrize("name", sorted(COMMANDS))
def test_the_page_has_mixlabs_version(name):
    th = page(name).splitlines()[0]
    assert th.startswith(".TH ") and f'"MixLab {__version__}"' in th


@pytest.mark.parametrize("name", sorted(n for n, c in COMMANDS.items() if c))
def test_the_page_names_every_option(name):
    # (wide: --help wraps to the terminal, and may break a line after a
    # hyphen, "--list-" then "outputs")
    env = {**os.environ, "COLUMNS": "1000"}
    out = subprocess.run(COMMANDS[name], capture_output=True, text=True, timeout=60, env=env)
    assert out.returncode == 0
    options = set(re.findall(r"(?<![\w-])(--?[a-z][\w-]*)", out.stdout))
    text = page(name)
    missing = [o for o in sorted(options) if not re.search(rf"(?<![\w-]){re.escape(o)}(?![\w-])", text)]
    assert not missing, f"man/{name} does not name {missing}"


def test_every_installed_command_has_a_page():
    makefile = (ROOT / "Makefile").read_text()
    pages = re.search(r"^MAN_PAGES = ((?:.*\\\n)*.*)$", makefile, re.M).group(1).replace("\\", "").split()
    assert sorted(pages) == sorted(COMMANDS)
    assert sorted(p.name for p in (ROOT / "man").iterdir()) == sorted(COMMANDS)
