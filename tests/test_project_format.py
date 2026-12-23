# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""docs/technical/PROJECT_FORMAT.md: its example is what MixLab saves"""

import re
from pathlib import Path

import pytest
import yaml

from mixlab.project import Project

DOC = Path(__file__).resolve().parent.parent / "docs" / "technical" / "PROJECT_FORMAT.md"


def example() -> str:
    """The example project file in the document"""
    text = DOC.read_text(encoding="utf-8")
    found = re.search(r"<!-- example: begin -->\n```yaml\n(.*?)```\n<!-- example: end -->",
                      text, re.S)
    assert found, "the example is not marked in docs/technical/PROJECT_FORMAT.md"
    return found.group(1)


def test_the_documented_example_is_saved_back_as_it_is(tmp_path):
    path = tmp_path / "show.mixlab"
    path.write_text(example(), encoding="utf-8")
    project = Project.load(path)
    project.save(path, project.current_position)
    assert path.read_text(encoding="utf-8") == example()


def test_the_documented_example_holds_what_the_document_says(tmp_path):
    path = tmp_path / "show.mixlab"
    path.write_text(example(), encoding="utf-8")
    project = Project.load(path)
    kinds = [("bus" if t.is_bus else "monitor" if t.is_monitor else "file", t.name)
             for t in project.tracks]
    assert kinds == [("file", "Vocal Lead"), ("file", "Vocal Lead clean"),
                     ("file", "Guitar take"), ("bus", "Reverb"), ("monitor", "Mic monitor")]
    lead, clean, guitar, reverb, mic = project.tracks
    send = lead.effects[-1]
    assert send.is_send and project.send_target(send) is reverb
    assert guitar.output_device.startswith("alsa_output.") and guitar.offset == 61.25
    assert mic.output_stem == "mic" and not mic.monitor and mic.mute
    assert [s.scene.name for s in project.stretches] == ["Talk"]
    assert project.export.start is project.get_marker(1)
    assert len(project.links) == 1
    # (a step on two tracks at once, written once)
    data = yaml.safe_load(example())
    assert data["markers"][3]["automations"][1]["track_id"] == [3, 4]
    assert [a.track.name for a in project.get_marker(3).automations
            if a.type == "step"] == ["Guitar take", "Reverb"]


def test_a_sample_rate_out_of_range_is_refused_on_loading(tmp_path):
    """A damaged file's rate (0, a string): refused with a message, not
    given to the engine (filters of NaN, a resampler of no frames)"""
    import yaml
    from mixlab.project import Project
    for rate in (0, 1000, 500000, "48000", True):
        path = tmp_path / "bad.mixlab"
        path.write_text(yaml.safe_dump({"format": "mixlab-project", "version": 2,
                                        "project": {"name": "x", "sample_rate": rate}}))
        with pytest.raises(ValueError, match="sample rate"):
            Project.load(path)
