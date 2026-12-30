# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""A marker or a time, asked for by g and by the export's start and end
(mixlab/widgets/place.py)"""

import time

import pytest
import soundfile as sf

from mixlab.interface import MixLabInterface
from mixlab.modes.export import ExportSettingsMode
from mixlab.project import Project
from mixlab.widgets.place import PlaceListener, PlaceSelector

from helpers import shown, wait_for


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


def test_a_name_in_full_is_that_marker(ui):
    # Marker 2 is here (Chorus 1): its row has the words of "chorus 2" too
    ui.add_marker("Chorus 1", 1.75)
    chorus1 = next(m for m in ui.project.markers if m.name == "Chorus 1")
    chorus1.number, keep = 2, chorus1.number
    for m in ui.project.markers:
        if m is not chorus1 and m.number == 2:
            m.number = keep
    keys(ui, "g", *"chorus 2", "enter")
    assert at(ui) == 3.0
    # Part of the names of two: the list, to choose in
    keys(ui, "g", *"chorus", "enter")
    assert isinstance(ui.mode_manager.current_mode, PlaceSelector)
    keys(ui, "escape")
    # Two of the same name too
    ui.add_marker("Chorus 2", 3.5)
    keys(ui, "g", *"chorus 2", "enter")
    assert isinstance(ui.mode_manager.current_mode, PlaceSelector)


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
    assert ui.status_message == "0:01.000 is not after 0:01.250, the start"
    keys(ui, *["backspace"] * 4, *"0:02.75", "enter")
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


def test_what_is_selected_after_typing_is_heard(ui, listen):
    ui.add_marker("Chorus 3", 3.5)
    mode = listen()
    # Several found: the first one, and the playback there
    keys(ui, "down", "down", *"chorus", "enter")
    assert mode.focus == "list" and not listen.chosen
    assert at(ui) == mode.places[mode.at].time and "Chorus" in row(mode)
    keys(ui, "escape")
    mode = listen()
    keys(ui, "down", "down", *"chorus", "down")
    assert mode.selected_index == 0 and at(ui) == mode.places[mode.at].time
    keys(ui, "escape")
    # A time typed, gone to, and erased: a row there
    mode = listen()
    keys(ui, *"0:01.3", "down")
    assert at(ui) == 1.3
    keys(ui, *["backspace"] * 6)
    assert not mode.text_input.text and row(mode) == "Time 0:01.300" and at(ui) == 1.3


def test_escape_goes_on_as_it_was(ui, listen):
    ctl = ui.controller
    # Ctrl+Space: neither played nor repeated again
    ctl.repeat_play(1.0, 2.0)
    listen()
    keys(ui, "tab", "c-@", "escape")
    assert not ctl.is_playing and not ctl.repeating
    # Backward: from what was heard before
    ctl.seek(0.0)
    ctl.play()
    wait_for(lambda: ctl.current_position > 1.2, 5)
    assert ctl.toggle_reverse()
    listen()
    keys(ui, "tab", "escape")
    assert ctl.is_reversing
    before = ctl.current_position
    wait_for(lambda: ctl.current_position < before - 0.2, 5)
    # A repeat played backward
    ctl.repeat_play(1.0, 2.0, backward=True)
    listen()
    keys(ui, "tab", "escape")
    assert ctl.repeating == (1.0, 2.0) and ctl.is_reversing


def test_a_stretch_asked_for_while_playing_past_a_marker(ui):
    """Shift+U: the value changed is that of the stretch only, wherever the
    playback is once its end is chosen"""
    from helpers import details
    from mixlab.automation_ui import current_param
    ui.controller.seek(1.9)
    details(ui, 0)
    param = current_param(ui)[2]
    base = param._base_value
    keys(ui, "-", "U")
    ui.controller.seek(2.2)             # (as played, no key pressed)
    keys(ui, "enter")
    assert param._base_value == base
    assert ui.project.stretches[-1].values[0].value == base - 1.0


def test_a_full_name_in_the_list_of_places(ui, listen):
    ui.add_marker("End", 5.0), ui.add_marker("Verse", 1.0), ui.add_marker("Verse 2", 4.5)
    for own in ("The end of the project", None):
        listen(own=own, own_end=True, after=2.0)
        keys(ui, *"end", "enter")
        assert listen.chosen[0].time == 5.0
    listen(own="The end", own_end=True, after=2.0)
    keys(ui, *"verse", "enter")
    assert not listen.chosen and ui.status_message == "0:01.000 is not after 0:02.000, the start"
    keys(ui, " ", "2", "enter")
    assert listen.chosen[0].time == 4.5


def test_an_export_s_name_that_cannot_be_looked_up(ui, monkeypatch):
    """What Path.is_file does before Python 3.14: the screen still shows,
    to give another name"""
    from pathlib import Path
    screen = ExportSettingsMode(ui)

    def refused(self, **_):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(Path, "is_file", refused)
    ui.mode_manager.push_mode(screen)
    assert "cannot be written: Permission denied" in " ".join(shown(screen)[0])


def test_an_export_ends_after_the_project(ui):
    """The sound may go on (an oscillator, a reverb): any time is taken;
    0 is the project's start"""
    screen = ExportSettingsMode(ui)
    ui.mode_manager.push_mode(screen)
    screen.selected = "end"
    keys(ui, "enter", *"0:08", "enter")
    assert ui.project.export.end.time == 8.0
    screen.selected = "start"
    keys(ui, "enter", *"0:01", "enter", "enter", "0", "enter")
    assert ui.project.export.start is None and ui.mode_manager.current_mode is screen


@pytest.fixture
def listen(ui):
    """Opens the list of places; what is chosen goes to its `chosen`"""
    def opened(**options):
        opened.chosen = []
        mode = PlaceListener(ui, "The start", opened.chosen.append,
                             lambda: opened.chosen.append("cancelled"),
                             **{"current": ui.current_marker(), **options})
        ui.mode_manager.push_mode(mode)
        return mode
    return opened


def row(mode):
    return mode.filtered_items[mode.selected_index][0]


def rows(mode):
    return [text for text, _ in mode.filtered_items]


def test_places_are_chosen_by_ear(ui, listen):
    ui.controller.seek(1.3)
    mode = listen()
    # Here, among the markers; the marker reached selected
    assert "Here, at 0:01.300" in rows(mode) and row(mode).startswith("Marker 0")
    assert at(ui) == 1.3
    keys(ui, "down")
    assert row(mode) == "Here, at 0:01.300" and at(ui) == 1.3
    keys(ui, "down")
    assert "(Drop)" in row(mode) and at(ui) == 2.0
    # The time keys move Here, and select it
    keys(ui, "insert")
    assert row(mode) == "Here, at 0:01.000" and at(ui) == 1.0
    keys(ui, "delete", "delete")
    # (at a marker: the marker, no row more)
    assert "(Chorus 2)" in row(mode) and not any("Here" in r for r in rows(mode))
    keys(ui, "s-tab", "F")
    assert row(mode) == "Here, at 0:01.000"
    # Tab: the markers only
    keys(ui, "up", "tab")
    assert "(Drop)" in row(mode)
    keys(ui, "s-tab")
    assert row(mode).startswith("Marker 0") and at(ui) == 0.0
    keys(ui, "down", "enter")
    assert listen.chosen[0].time == 1.0 and at(ui) == 1.0


def test_space_and_backspace_in_the_text_and_in_the_list(ui, listen):
    ctl = ui.controller
    mode = listen()
    keys(ui, " ")
    assert ctl.is_playing
    keys(ui, *"chorus")
    assert ctl.is_playing and mode.focus == "input"
    keys(ui, " ", "2")
    assert mode.text_input.text == "chorus 2" and ctl.is_playing
    # In the list, though something is typed: Space pauses, Backspace erases
    keys(ui, "down", "backspace")
    assert mode.text_input.text == "chorus " and mode.focus == "input"
    keys(ui, "down", " ")
    assert not ctl.is_playing and not mode.text_input.text
    # The field emptied: Backspace nothing more, Space plays
    keys(ui, "x", "backspace")
    assert mode.focus == "input" and len(mode.filtered_items) > 2
    keys(ui, " ")
    assert ctl.is_playing
    keys(ui, "backspace")
    assert not ctl.is_reversing
    keys(ui, "up", "tab", "s-tab", "backspace")
    assert ctl.is_reversing
    keys(ui, "c-@")
    assert not ctl.is_playing


def test_escape_goes_back_where_it_was(ui, listen):
    ctl = ui.controller
    # Paused: there again
    ctl.seek(1.3)
    listen()
    keys(ui, "down", "down", " ", "escape")
    assert at(ui) == 1.3 and not ctl.is_playing and listen.chosen == ["cancelled"]
    # Playing, nothing moved: it just goes on
    ctl.play()
    wait_for(lambda: ctl.current_position > 1.45)
    listen()
    wait_for(lambda: ctl.current_position > 1.6)
    keys(ui, "escape")
    assert ctl.is_playing and at(ui) >= 1.6
    # Playing, moved: plays again from there
    listen()
    keys(ui, "tab", "escape")
    assert ctl.is_playing and 1.5 < at(ui) < 2.0
    # Paused too: there, but it stays paused (played again: it plays)
    listen()
    keys(ui, "tab", " ", "escape")
    assert not ctl.is_playing and 1.5 < at(ui) < 2.0
    ctl.play()
    listen()
    keys(ui, "tab", " ", " ", "escape")
    assert ctl.is_playing and 1.5 < at(ui) < 2.0
    # Paused, no more: it stays where it was paused
    listen()
    was = at(ui)
    wait_for(lambda: at(ui) > was + 0.1)
    keys(ui, " ")
    paused = at(ui)
    keys(ui, "escape")
    assert not ctl.is_playing and at(ui) == paused > was
    # The same for a repeat: it is still one
    ctl.repeat_play(1.0, 2.0)
    listen()
    keys(ui, "tab", " ", "escape")
    assert ctl.repeating == (1.0, 2.0) and not ctl.is_playing
    ctl.pause()
    ctl.seek(1.6)
    ctl.play()
    # Stopped by Ctrl+Space: stays stopped
    listen()
    keys(ui, "tab", "c-@", "escape")
    assert not ctl.is_playing and 1.5 < at(ui) < 2.0


def test_here_is_marked_without_stopping(ui, listen):
    from mixlab.keyboard import marker_key
    ctl = ui.controller
    mode = listen()
    keys(ui, " ")
    wait_for(lambda: ctl.current_position > 0.2)
    assert row(mode).startswith("Marker 0")     # (no line changes by itself)
    keys(ui, marker_key())
    assert ctl.is_playing and row(mode).startswith("Here, at 0:00.")
    assert len(ui.project.markers) == len(rows(mode)) - 1
    keys(ui, "enter")
    assert ctl.is_playing and 0.2 < listen.chosen[0].time < 2.0


def test_an_end_comes_after_the_start(ui, listen):
    drop = next(m for m in ui.project.markers if m.name == "Drop")
    ui.controller.seek(2.0)
    mode = listen(after=2.0, own="The end of the project", own_end=True)
    assert not any("(Drop)" in r or "Here" in r for r in rows(mode))
    assert rows(mode)[-1] == "The end of the project"
    for text in (str(drop.number), "drop", "0:01"):
        keys(ui, *text, "enter")
        assert "is not after 0:02.000, the start" in ui.status_message
        keys(ui, *["backspace"] * len(text))
    keys(ui, *"5:00", "enter")
    assert ui.status_message == "The project ends at 0:06.000"
    keys(ui, *["backspace"] * 4, *"end", "enter")
    assert listen.chosen == [None]
    # Markers only
    mode = listen(after=2.0, here=False)
    keys(ui, "insert", *"0:03", "enter")
    assert "A marker is needed" in ui.status_message
    assert not any("Here" in r for r in rows(mode))


def test_a_number_or_a_time_is_not_a_name(ui, listen):
    """Markers named "3" and "0:03.5": the one shown is the one chosen"""
    ui.add_marker("3", 1.0)
    ui.add_marker("0:03.5", 1.4)
    third = ui.project.get_marker(3)
    assert third.name != "3"
    mode = listen()
    keys(ui, "3")
    assert rows(mode) == [f"Marker 3 ({third.name}) at 0:0{third.time:.3f}"]
    keys(ui, "enter")
    listen.chosen, chosen = [], listen.chosen
    assert chosen == [third]
    listen()
    keys(ui, *"0:03.5", "enter")
    assert listen.chosen[0].time == 3.5
    keys(ui, "g", "3", "enter")
    assert at(ui) == third.time
    keys(ui, "g", *"0:03.5", "enter")
    assert at(ui) == 3.5


def test_markers_numbered_again_under_the_list(ui, listen):
    """One made earlier meanwhile, by remote control: the marker chosen is
    the one named, or shown"""
    back = next(m for m in ui.project.markers if m.name == "Back")
    for typed in ("back", "ac"):
        listen()
        keys(ui, *typed)
        ui.add_marker("New", 0.5)
        keys(ui, "enter")
        assert listen.chosen == [back]
        keys(ui, "g", *typed)
        ui.add_marker("Newer", 0.6)
        keys(ui, "enter")
        assert at(ui) == back.time


def test_a_time_typed_and_heard_then_erased_stays_selected(ui, listen):
    """As a row of its own: Here stays where it was; none where there is
    one already, the project's end too"""
    from mixlab.project import Moment
    ui.controller.seek(1.3)
    mode = listen(own="The end of the project", own_end=True, after=1.0)
    keys(ui, *"0:03.5", "down", *["backspace"] * 6)
    assert row(mode) == "Time 0:03.500" and at(ui) == 3.5
    assert "Here, at 0:01.300" in rows(mode)
    keys(ui, *"0:06", "down", *["backspace"] * 4)
    assert row(mode) == "The end of the project"
    keys(ui, "enter")
    assert listen.chosen == [None]
    # The time set now keeps its row too
    ui.controller.seek(1.3)
    mode = listen(current=Moment(2.75))
    keys(ui, "down", "up", "x", "backspace")
    assert row(mode) == "Time 0:02.750" and "Here, at 0:01.300" in rows(mode)
    keys(ui, *"0:03.5", "down", *["backspace"] * 6, "enter")
    assert listen.chosen[0].time == 3.5


def test_tab_after_a_number_or_a_time_goes_there(ui, listen):
    for typed, time in (("0:01.3", 1.3), ("2", ui.project.get_marker(2).time)):
        mode = listen()
        keys(ui, *typed, "tab")
        assert mode.focus == "list" and len(rows(mode)) == 1 and at(ui) == time
        keys(ui, "enter")
        assert listen.chosen[0].time == time


def test_escape_keeps_a_paused_repeat_backward(ui, listen):
    ctl = ui.controller
    ctl.repeat_play(1.0, 2.0, backward=True)
    ctl.pause(keep_repeat=True)
    time.sleep(0.3)         # (the engine forgets it once silent)
    assert ctl.repeating == (1.0, 2.0) and ctl.repeats_backward and not ctl.is_reversing
    listen()
    keys(ui, "tab", "escape")
    assert ctl.repeating == (1.0, 2.0) and not ctl.is_playing
    ctl.play()
    assert ctl.is_reversing
    # Its passage made longer, while paused: likewise
    ctl.pause(keep_repeat=True)
    time.sleep(0.3)
    keys(ui, ".")
    assert ctl.repeating and ctl.repeats_backward and not ctl.is_playing
    keys(ui, " ")
    wait_for(lambda: ctl.is_reversing and at(ui) < ctl.repeating[1] - 0.1)
    assert ctl.is_reversing and ctl.repeating[0] <= at(ui) < ctl.repeating[1] - 0.1
    # Forward again: so it stays
    keys(ui, "backspace", " ")
    time.sleep(0.3)
    keys(ui, " ")
    assert ctl.is_playing and not ctl.is_reversing


def test_shift_tab_after_a_list_cancelled(ui, listen):
    """A marker only visited in a list is not the one just jumped to"""
    ui.last_marker_jump = None
    ui.controller.seek(1.0)
    jump = ui.last_marker_jump, ui.last_marker_jump_time
    listen()
    keys(ui, "tab", "escape")
    assert (ui.last_marker_jump, ui.last_marker_jump_time) == jump


def test_the_markers_renumbered_while_choosing(ui):
    """By remote control: the row chosen is still its marker"""
    from mixlab.widgets.place import PlaceSelector
    markers = [ui.add_marker(f"m{t}", float(t)) for t in (1, 2, 3)]
    chosen = []
    ui.mode_manager.push_mode(PlaceSelector(ui, "Go to", chosen.append, lambda: None))
    ui.add_marker("new", 0.5)
    number = markers[1].number
    keys(ui, *str(number), "backspace")
    mode = ui.mode_manager.current_mode
    mode.on_select_callback(PlaceSelector._value_of(markers[2]))
    assert chosen == [markers[2]]


def test_the_export_undone_while_its_start_is_chosen(ui):
    from mixlab.project import ExportSettings
    marker = ui.add_marker("Verse", 1.0)
    screen = ExportSettingsMode(ui)
    ui.mode_manager.push_mode(screen)
    screen.selected = "start"
    keys(ui, "enter")
    ui.project.export = ExportSettings()
    keys(ui, *"verse", "enter")
    assert ui.project.export.start is marker


def test_an_accented_marker_key_types_in_the_list(ui, listen, monkeypatch):
    ui.add_marker("école", 3.6)
    monkeypatch.setattr("mixlab.widgets.place.marker_key", lambda: "é")
    mode = listen()
    keys(ui, *"école")
    assert mode.text_input.text == "école"
    keys(ui, "enter")
    assert listen.chosen[0].time == 3.6


def test_a_stretch_made_while_playing_goes_back_where_its_value_is_heard(ui):
    from helpers import details
    details(ui, 0)
    ctl = ui.controller
    ctl.seek(0.5)
    ctl.play()
    keys(ui, "-", "U")
    asked = at(ui)
    wait_for(lambda: at(ui) > asked + 0.6)
    keys(ui, "enter")
    assert ctl.is_playing and at(ui) < asked + 0.4
    assert " for " in ui.status_message


@pytest.mark.parametrize("typed, path", [
    ("/", "/test.flac"), ("//", "//test.flac"), ("..", "../test.flac"), (".", "test.flac"),
    ("a/..", "a/../test.flac"), ("a/", "a/test.flac"), ("~nobody-here/a", "~nobody-here/a.flac"), ("mix", "mix.flac")])
def test_a_name_that_is_a_folder_or_of_nobody(ui, project_dir, typed, path):
    """The screen still shows, with where the export would go"""
    screen = ExportSettingsMode(ui)
    ui.mode_manager.push_mode(screen)
    screen.selected = "file"
    keys(ui, "enter", "c-u", *typed, "enter")
    assert ui.export_path() == project_dir / path
    assert "File: " in " ".join(shown(screen)[0])


def test_a_file_in_the_home_folder(ui, monkeypatch):
    monkeypatch.setenv("HOME", "/home/somebody")
    for typed, path in {"~": "test", "~/": "test", "~/Music/": "Music/test", "~/mix": "mix"}.items():
        ui.project.export.file = typed
        assert str(ui.export_path()) == f"/home/somebody/{path}.flac"


def test_a_new_scene_cancelled_is_not_added(ui):
    ui.controller.seek(1.0)
    keys(ui, "S", "down", "enter", *"Quiet", "enter", "escape")
    assert ui.status_message == "Cancelled: nothing changed" and not ui.project.scenes
    keys(ui, "S", "down", "enter", *"Quiet", "enter", "enter")
    assert [s.name for s in ui.project.scenes] == ["Quiet"] and ui.project.dirty
