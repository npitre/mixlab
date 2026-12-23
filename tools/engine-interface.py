# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check that the engine built is this MixLab's (make install calls it).

    python3 tools/engine-interface.py ENGINE.so

The engine's INTERFACE (mixengine/src/python.rs) must equal
ENGINE_INTERFACE in mixlab/engine.py: after updating MixLab without
running make, the build left is older, and installing it would give a
MixLab that refuses to start.  The engine must also be newer than its
sources, as cargo judges it: an update that fixed the engine alone
leaves the interface as it was, and its fix would not be installed.
The engine must load in this python3 too, the one the launchers run.
Exits 1, saying which, otherwise.
"""

import importlib.machinery
import importlib.util
import re
import sys
from pathlib import Path


RUN_MAKE = "run make first (as yourself), then make install"


def newer_sources(engine: Path, crate: Path) -> list:
    """The engine's sources changed since it was built"""
    sources = [crate / "Cargo.toml", crate / "Cargo.lock", crate / "build.rs"]
    sources += [p for p in crate.glob("*.[ch]")]
    sources += [p for p in (crate / "src").rglob("*") if p.is_file()]
    built = engine.stat().st_mtime
    return [p for p in sources if p.exists() and p.stat().st_mtime > built]


def main(engine: str) -> int:
    root = Path(__file__).resolve().parent.parent
    newer = newer_sources(Path(engine), root / "mixengine")
    if newer:
        print(f"The engine built is older than its sources ({newer[0].relative_to(root)} "
              f"among them): {RUN_MAKE}", file=sys.stderr)
        return 1
    source = (root / "mixlab" / "engine.py").read_text()
    expected = int(re.search(r"^ENGINE_INTERFACE = (\d+)", source, re.M).group(1))
    loader = importlib.machinery.ExtensionFileLoader("mixengine", engine)
    spec = importlib.util.spec_from_file_location("mixengine", engine, loader=loader)
    module = importlib.util.module_from_spec(spec)
    try:
        loader.exec_module(module)
    except ImportError as e:
        print(f"The engine built does not load in {sys.executable} (Python "
              f"{sys.version.split()[0]}), the python3 MixLab's launchers run: {e}",
              file=sys.stderr)
        return 1
    built = getattr(module, "INTERFACE", 0)
    if built != expected:
        print(f"The engine built is not this MixLab's (interface {built}, {expected} expected): "
              f"{RUN_MAKE}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
