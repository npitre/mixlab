# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The demo projects (demos/): each one listed for make demos is there,
exactly as MixLab saves it, its tracks in its audio folder.  The audio
itself is not needed (make demos downloads it)."""

from pathlib import Path

import pytest

from mixlab.project import Project

DEMOS = Path(__file__).resolve().parent.parent / "demos"


def listed():
    """(name, artist) of each demo in demos.list"""
    demos = []
    for line in (DEMOS / "demos.list").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            name, checksum, url, artist = line.split(" ", 3)
            assert len(checksum) == 64 and url.startswith("https://"), line
            demos.append((name, artist))
    return demos


def test_every_demo_folder_is_listed():
    folders = sorted(p.name for p in DEMOS.iterdir() if p.is_dir() and not p.name.startswith("."))
    assert folders == sorted(name for name, _ in listed())


@pytest.mark.parametrize("name", [name for name, _ in listed()])
def test_a_demo_is_as_mixlab_saves_it(name, tmp_path):
    # (saved in a folder of the same name: its tracks' paths stay relative)
    source = DEMOS / name / f"{name}.mixlab"
    copy = tmp_path / name / f"{name}.mixlab"
    copy.parent.mkdir()
    copy.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    project = Project.load(copy)
    project.save(copy, project.current_position)
    assert copy.read_text(encoding="utf-8") == source.read_text(encoding="utf-8")
    files = [t for t in project.tracks if not t.is_bus and not t.is_monitor]
    assert files
    for track in files:
        assert Path(track.file).parent == Path("audio"), track.name
    # (the README names each demo)
    assert f"`{name}`" in (DEMOS / "README.md").read_text(encoding="utf-8")
