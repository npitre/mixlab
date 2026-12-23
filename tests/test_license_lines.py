# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Every source file says whose it is and its license (SPDX lines)"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

COPYRIGHT = "SPDX-FileCopyrightText: "
LICENSE = "SPDX-License-Identifier: GPL-3.0-or-later"


def is_source(path: Path) -> bool:
    """Code of any kind: by its name, or a script by its first line"""
    if path.is_symlink() or not path.is_file():
        return False
    if path.suffix in (".py", ".rs", ".c", ".h", ".sh") or path.name == "Makefile":
        return True
    return path.open("rb").read(2) == b"#!"


def test_every_source_file_has_its_copyright_and_license_lines():
    # (MixLab's own directories: no git needed, and no crates vendored or
    # builds taken in)
    files = [p for d in ("mixlab", "tests", "tools", "mixengine/src", "mixengine/tests",
                         "mixengine/examples") for p in (ROOT / d).rglob("*")]
    files += [p for d in (ROOT, ROOT / "mixengine") for p in d.iterdir()]
    sources = [p for p in files if is_source(p)]
    assert len(sources) > 100
    lacking = []
    for path in sources:
        head = "\n".join(path.read_text().splitlines()[:4])
        if COPYRIGHT not in head or LICENSE not in head:
            lacking.append(str(path.relative_to(ROOT)))
    assert not lacking
