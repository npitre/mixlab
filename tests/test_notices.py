# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""NOTICES: what the MIT license asks for, for each crate linked into the
engine"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(shutil.which("cargo") is None, reason="no cargo to list the crates")
def test_every_crate_linked_into_the_engine_has_its_notice():
    tree = subprocess.run(
        ["cargo", "tree", "--offline", "--locked", "--features", "python", "--prefix", "none",
         "-e", "normal,no-proc-macro", "-f", "{p}"],
        cwd=ROOT / "mixengine", capture_output=True, text=True)
    assert tree.returncode == 0, tree.stderr
    crates = {line.split()[0] for line in tree.stdout.splitlines() if line.strip()} - {"mixengine"}
    assert "pyo3" in crates
    for name in ("NOTICES", "debian/copyright"):
        words = set(re.findall(r"[\w-]+", (ROOT / name).read_text()))
        assert crates <= words, f"{name} lacks {sorted(crates - words)}"
