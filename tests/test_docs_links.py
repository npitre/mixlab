# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The documents' links lead somewhere: to files that exist, and to
headings those files have.  The paths of documents named in the code
exist too."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def documents():
    return ([ROOT / "README.md", ROOT / "USAGE.md", ROOT / "CHANGES.md", ROOT / "demos" / "README.md"]
            + sorted((ROOT / "docs").rglob("*.md")))


def anchors(path: Path) -> set:
    """The anchors of a Markdown file's headings, as GitHub makes them"""
    found = set()
    in_code = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("```"):
            in_code = not in_code
        elif not in_code and line.startswith("#"):
            title = line.lstrip("#").strip().lower()
            found.add(re.sub(r"[^\w\- ]", "", title).replace(" ", "-"))
    return found


def test_links_between_documents_lead_somewhere():
    broken = []
    for doc in documents():
        text = re.sub(r"```.*?```", "", doc.read_text(encoding="utf-8"), flags=re.S)
        for target in re.findall(r"\]\(([^)\s]+)\)", text):
            if re.match(r"[a-z]+:", target):
                continue        # (a web address)
            file, _, anchor = target.partition("#")
            path = (doc.parent / file).resolve() if file else doc
            where = f"{doc.relative_to(ROOT)}: {target}"
            if not path.exists():
                broken.append(f"{where} (no such file)")
            elif anchor and path.suffix == ".md" and anchor not in anchors(path):
                broken.append(f"{where} (no such heading)")
    assert not broken, "\n".join(broken)


def sources():
    """The source files (not what a build made), as paths"""
    yield from ROOT.glob("*.py")
    yield from (ROOT / "tools").iterdir()
    yield ROOT / "Makefile"
    for top in ("mixlab", "tests", "docs", "mixengine/src", "mixengine/tests",
                "mixengine/examples"):
        for path in (ROOT / top).rglob("*"):
            if path.suffix in (".py", ".rs", ".md", ".c", ".sh"):
                yield path
    yield from documents()


def test_documents_named_in_the_code_exist():
    missing = []
    for path in sources():
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for doc in set(re.findall(r"\bdocs/[\w/]+\.md", text)):
            if not (ROOT / doc).exists():
                missing.append(f"{path.relative_to(ROOT)}: {doc}")
    assert not missing, "\n".join(missing)
