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
