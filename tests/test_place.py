# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""A marker or a time, asked for by g and by the export's start and end
(mixlab/widgets/place.py)"""

import pytest
import soundfile as sf

from mixlab.interface import MixLabInterface
from mixlab.modes.export import ExportSettingsMode
from mixlab.project import Project
from mixlab.widgets.place import PlaceSelector

from helpers import shown


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    interface.add_marker("Chorus 2", 3.0)
    yield interface
    interface.controller.disconnect()


def keys(ui, *names):
    for name in names:
        ui.mode_manager.process_key(name)


def at(ui):
    return round(ui.controller.current_position, 3)


def test_g_goes_to_a_marker_or_a_time(ui):
    drop = next(m for m in ui.project.markers if m.name == "Drop")
    keys(ui, "g", *str(drop.number), "enter")
    assert at(ui) == 2.0 and "Drop" in ui.status_message
    keys(ui, "g", *"0:01.5", "enter")
    assert at(ui) == 1.5 and ui.status_message == "Seeked to 0:01.500"
    keys(ui, "g", *"2.5", "enter")
    assert at(ui) == 2.5
    keys(ui, "g", *"chorus 2", "enter")
    assert at(ui) == 3.0
    # The list, from the marker reached
    keys(ui, "g", "up", "enter")
    assert at(ui) == 2.0
    keys(ui, "g", "down", "down", "up", "escape")
    assert at(ui) == 2.0 and ui.status_message == "Go to cancelled"
    # What is no place: said, still asked
    for text, said in (("99", "No marker 99"), ("1:2:3:4", "Not a time"), ("zz", "No marker's name")):
        keys(ui, "g", *text, "enter")
        assert ui.status_message.startswith(said)
        assert isinstance(ui.mode_manager.current_mode, PlaceSelector)
        keys(ui, "escape")
    assert at(ui) == 2.0


def test_an_export_from_a_time_to_a_time(ui, project_dir):
    screen = ExportSettingsMode(ui)
    ui.mode_manager.push_mode(screen)
    text = lambda: "\n".join(shown(screen)[0])
    screen.selected = "start"
    keys(ui, "enter", *"0:01.25", "enter")
    assert "Start: 0:01.250 [" in text()
    screen.selected = "end"
    keys(ui, "enter", *"chorus", "enter")
    assert "(Chorus 2) at 0:03.000" in text() and "Duration: 0:01.750" in text()
    keys(ui, "enter", *"0:01", "enter")
    assert "must come after the start" in ui.status_message
    keys(ui, "enter", *"0:02.75", "enter")
    # Asked again, it is the row selected; Enter keeps it
    keys(ui, "enter")
    assert any("> Time 0:02.750 (current)" in r for r in shown(ui.mode_manager.current_mode)[0])
    keys(ui, "enter")
    assert "End: 0:02.750 [" in text() and "Duration: 0:01.500" in text()
    ui.controller.render_to_file(str(project_dir / "part.flac"), settings=ui.project.export)
    assert sf.info(project_dir / "part.flac").duration == pytest.approx(1.5, abs=1e-3)
    # Kept in the file, and by undo
    ui.project.save(project_dir / "saved.mixlab")
    again = Project.load(project_dir / "saved.mixlab").export
    assert (again.start.time, again.end.time) == (1.25, 2.75)
    # Back to the project's own
    screen.selected = "start"
    keys(ui, "enter", "up", "enter")
    assert ui.project.export.start is None and "the start of the project at" in text()
