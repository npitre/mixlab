# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""MixLab's version: what mixlab --version says, and the engine crate's,
the same (packages take it from there)"""

import re
import subprocess
import sys
from pathlib import Path

from mixlab import __version__

ROOT = Path(__file__).resolve().parent.parent


def test_mixlab_says_its_version():
    out = subprocess.run([sys.executable, str(ROOT / "mixlab.py"), "--version"],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0 and out.stdout.strip() == f"MixLab {__version__}"


def test_the_engine_crate_has_the_same_version():
    cargo = (ROOT / "mixengine" / "Cargo.toml").read_text()
    crate = re.search(r'^version = "([^"]+)"', cargo, re.M).group(1)
    # (the crate's is semver: 1.0.0 for MixLab's 1.0)
    assert crate == __version__ or crate == f"{__version__}.0"


def test_archs_package_has_the_same_version():
    pkgbuild = (ROOT / "packaging" / "PKGBUILD").read_text()
    assert re.search(r"^pkgver=(.+)$", pkgbuild, re.M).group(1) == __version__


def test_gentoos_package_has_the_crates_of_the_lock_file():
    """Portage fetches the crates the ebuild lists, and builds offline"""
    lock = (ROOT / "mixengine" / "Cargo.lock").read_text()
    locked = {f"{name}@{version}" for name, version in
              re.findall(r'^name = "(.+)"\nversion = "(.+)"', lock, re.M) if name != "mixengine"}
    ebuild = (ROOT / "packaging" / "mixlab.ebuild").read_text()
    listed = re.search(r'^CRATES="\n(.*?)^"', ebuild, re.M | re.S).group(1).split()
    assert sorted(listed) == sorted(locked)
