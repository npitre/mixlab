# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Choosing a take by ear, :comp (mixlab/modes/takes.py)"""

import os
from datetime import datetime

import numpy as np
import pytest
import soundfile as sf

from mixlab import pieces
from mixlab.interface import MixLabInterface
from mixlab.modes.takes import TakesMode, recorded_at, when_text
from mixlab.project import Project, Track, new_take

from helpers import SR, details, shown, wait_for


@pytest.fixture
def ui(project_dir):
    """Tone A selected, a passage from 1 s to 2 s, two takes of it that
    the track does not play, on the disk since three days and an hour"""
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    interface.add_marker("In", 1.0)
    (project_dir / "takes").mkdir()
    tone = interface.project.tracks[0]
    for n, age in ((1, 3 * 86400), (2, 3000)):
        name = f"takes/T-{n}.flac"
        t = np.arange(2 * SR) / SR
        sf.write(project_dir / name, 0.1 * np.sin(2 * np.pi * 200 * n * t), SR)
        then = datetime.now().timestamp() - age
        os.utime(project_dir / name, (then, then))
        tone.takes.append({'file': name, 'offset': 0.5})
    interface.history.reset(interface.project)
    interface.select_track(0)
    interface.controller.seek(1.0)
    yield interface
    interface.controller.disconnect()


def opened(ui) -> TakesMode:
    for k in ":comp":
        ui.mode_manager.process_key(k)
    ui.mode_manager.process_key('enter')
    mode = ui.mode_manager.current_mode
    assert isinstance(mode, TakesMode), ui.status_message
    return mode


def heard(ui):
    """The file the passage plays, by the project"""
    tone, resolve = ui.project.tracks[ui.current_track_idx], ui.controller._resolve_file
    return pieces.piece_at(ui.project, tone, 1.5, resolve).file if pieces.is_pieced(tone) else tone.file


def test_when():
    now = datetime(2026, 12, 27, 14, 0, 0).timestamp()

    def at(*when):
        return when_text(datetime(*when).timestamp(), now)
    assert at(2026, 12, 27, 13, 59, 48) == "12 s ago"
    assert at(2026, 12, 27, 13, 56, 10) == "3 min 50 s ago"
    assert at(2026, 12, 27, 9, 5, 0) == "today at 09:05:00"
    assert at(2026, 12, 26, 14, 23, 55) == "yesterday at 14:23:55"
    assert at(2026, 12, 24, 12, 55, 3) == "3 days ago at 12:55:03"
    assert at(2026, 11, 2, 9, 12, 40) == "on 2026-11-02 at 09:12:40"
    assert at(2026, 12, 27, 15, 0, 0) == "today at 15:00:00"      # (a clock set back)


def test_a_take_s_date_is_kept_in_the_project(ui, project_dir):
    project = ui.project
    take = new_take("takes/T-1.flac", 0.5)
    project.tracks[0].takes = [take, {'file': "takes/T-2.flac", 'offset': 0.5}]
    project.save(project_dir / "again.mixlab")
    again = Project.load(project_dir / "again.mixlab").tracks[0].takes
    assert again == project.tracks[0].takes and 'recorded' not in again[1]
    assert abs(recorded_at(again[0], "") - datetime.now().timestamp()) < 60
    # (without one, or one that says nothing: the file's)
    path = project_dir / "takes" / "T-2.flac"
    for kept in (again[1], dict(again[1], recorded="soon")):
        assert recorded_at(kept, str(path)) == path.stat().st_mtime
    assert recorded_at({}, str(project_dir / "gone")) is None


def test_moving_plays_each_take_in_place_and_escape_puts_all_back(ui):
    ctl, key, steps = ui.controller, ui.mode_manager.process_key, len(ui.history.steps)
    before = ui.project.to_data()
    mode = opened(ui)
    lines, at = shown(mode)
    assert lines[at] == "> This track's a.wav (now)"
    assert [x.split(",")[0].strip() for x in lines[2:5]] == ["Take 1", "Take 2", "Track Tone B (b.wav)"]
    assert "3 days ago at " in lines[2] and "50 min " in lines[3]
    assert not any("/" in x for x in lines[2:7])
    assert ctl.is_playing and ctl.repeating == pytest.approx((0.0, 3.0))
    key('up')
    assert heard(ui) == "b.wav"
    key('up')
    key('up')
    assert heard(ui) == "takes/T-1.flac" and ctl.is_playing and ctl.repeating
    assert shown(mode)[0][2].startswith("> Take 1")
    key('up')
    assert ui.status_message == "Already at top"
    # Space stops; the next one plays
    key(' ')
    assert not ctl.is_playing
    key('down')
    assert heard(ui) == "takes/T-2.flac" and ctl.is_playing
    # Back on what it was: exactly
    for _ in range(2):
        key('down')
    assert ui.project.to_data() == before
    key('up')
    key(' ')
    key('escape')
    assert ui.project.to_data() == before and len(ui.history.steps) == steps
    assert not ctl.is_playing and not ctl.repeating
    assert ctl.current_position == pytest.approx(1.0, abs=1e-3)
    assert not ui.project.dirty


def test_enter_keeps_the_take_as_one_step(ui):
    key, steps = ui.mode_manager.process_key, len(ui.history.steps)
    before = ui.project.to_data()
    opened(ui)
    for k in ('up', 'up', 'up', 'down', ' ', 'enter'):
        key(k)
    assert heard(ui) == "takes/T-2.flac" and len(ui.history.steps) == steps + 1
    assert ui.status_message.startswith("Tone A: 0:01.000 to 0:02.000 from Take 2, 50 min ")
    # Again: that one is now
    mode = opened(ui)
    assert [s.now for s in mode.sounds] == [False, True, False, False]
    key('enter')
    assert ui.status_message.endswith("left as it was") and len(ui.history.steps) == steps + 1
    key('c-z')
    assert ui.project.to_data() == before


@pytest.mark.parametrize("leave", ['enter', 'escape'])
def test_playing_it_plays_on_from_where_it_is(ui, leave):
    ctl, key = ui.controller, ui.mode_manager.process_key
    opened(ui)
    key('up')
    key('delete')                   # (from 0 s, where the loop starts, to 1 s)
    at = ctl.current_position
    key(leave)
    assert ctl.is_playing and not ctl.repeating
    assert at - 0.05 <= ctl.current_position < at + 0.8
    wait_for(lambda: ctl.current_position > 3.1)    # (past the loop's end)


def test_the_keys_that_change_how_it_is_heard(ui):
    ctl, key = ui.controller, ui.mode_manager.process_key
    mode = opened(ui)
    tone = mode.target
    key('up')
    key('s')
    assert ui._soloed() is tone and tone.solo
    key('up')
    assert ui._soloed() is tone
    key('s')
    assert ui._soloed() is None
    key('.')
    assert ctl.repeating == pytest.approx((0.0, 4.0))
    for _ in range(4):
        key(',')
    assert ctl.repeating == pytest.approx((1.0, 2.0))
    # In time: within the loop, which stays
    key(' ')
    key('pagedown')
    assert ctl.repeating == pytest.approx((1.0, 2.0))
    assert ctl.current_position == pytest.approx(1.9, abs=0.01) and not ctl.is_playing
    key('home')
    assert ctl.current_position == pytest.approx(1.0, abs=0.01)
    # Not over and over
    key('r')
    assert not ctl.repeating
    key('up')
    assert ctl.is_playing and not ctl.repeating
    # What would change something else is refused; help is not
    for k in ('=', 'c-z', ':', 'P', 'g'):
        key(k)
        assert ui.mode_manager.current_mode is mode and "Choose a take first" in ui.status_message
    position = mode.selected_idx
    key('?')
    assert ui.mode_manager.current_mode is not mode
    key('escape')
    assert ui.mode_manager.current_mode is mode and mode.selected_idx == position


def test_from_the_screen_of_a_piece_taken_out(ui):
    """The piece's screen closes, not the takes over it"""
    project, manager, resolve = ui.project, ui.mode_manager, ui.controller._resolve_file
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    pieces.split(project, tone, 1.0, resolve)
    pieces.split(project, tone, 2.0, resolve)
    ui.controller.reload_tracks()
    ui.history.note(project)
    root = manager.current_mode
    details(ui, project.tracks.index(pieces.pieces(project, tone, resolve)[1]))
    mode = opened(ui)
    manager.process_key('up')
    manager.process_key('up')
    assert manager.current_mode is mode
    manager.process_key('enter')
    assert manager.current_mode is root and ui._get_current_track() is tone
    assert heard(ui) == "takes/T-2.flac"


def test_a_change_by_remote_control_meanwhile_is_not_lost(ui):
    key, project = ui.mode_manager.process_key, ui.project
    mode = opened(ui)
    key('up')
    ui.history.note(project)
    project.tracks[-1].name = "Renamed"
    project.dirty = True
    ui.history.note(project, who="Claude", say="renamed")
    key('escape')
    assert ui.mode_manager.current_mode is mode and "remote control" in ui.status_message
    key('enter')
    assert project.tracks[-1].name == "Renamed"


def test_only_what_plays_there_is_offered_and_what_part(ui):
    tone = ui.project.tracks[0]
    tone.takes[0]['offset'] = 7.0           # (after the passage)
    tone.takes[1]['offset'] = -0.5          # (until 1.5 s)
    mode = opened(ui)
    assert mode.sounds[0].label.startswith("Take 1, 50 min ")
    assert mode.sounds[0].label.endswith(", only until 0:01.500")
    assert [s.label.split(",")[0] for s in mode.sounds[1:]] == [
        "Track Tone B (b.wav)", "This track's a.wav"]


def test_remote_control_waits_until_a_take_is_chosen(ui, project_dir):
    from mixlab.control import ControlServer, RemoteError
    server, key, steps = ControlServer(ui), ui.mode_manager.process_key, len(ui.history.steps)
    before = ui.project.to_data()
    opened(ui)
    key('up')
    for request in ({'op': 'py', 'code': '1 + 1'}, {'op': 'command', 'name': 'save'}, {'op': 'undo'}):
        with pytest.raises(RemoteError, match="busy"):
            server.handle(dict(request, who="Claude"))
    server.handle({'op': 'state', 'who': "Claude"})
    key('escape')
    assert ui.project.to_data() == before and len(ui.history.steps) == steps


@pytest.mark.parametrize("leave", ['enter', 'escape'])
def test_ctrl_space_with_a_monitor_track_on(ui, leave):
    key, project = ui.mode_manager.process_key, ui.project
    ui.controller.input = "none"
    key('M')
    monitor = next(t for t in project.tracks if t.is_monitor)
    name = monitor.name
    assert monitor.monitor
    ui.history.reset(project)
    ui.select_track(0)
    opened(ui)
    key('up')
    ui.panic()
    assert not monitor.monitor and f"monitoring of {name}" in ui.status_message
    key(leave)
    assert not any(isinstance(m, TakesMode) for m in ui.mode_manager.mode_stack), ui.status_message
    mic = next(t for t in project.tracks if t.name == name)
    assert not mic.monitor
    if leave == 'enter':
        assert heard(ui) == "b.wav" and len(ui.history.steps) == 2
        key('c-z')
    assert heard(ui) == "a.wav" and not mic.monitor and len(ui.history.steps) >= 1


def test_a_file_that_cannot_be_played_is_passed(ui, project_dir):
    (project_dir / "takes/T-2.flac").write_bytes(b"")
    key = ui.mode_manager.process_key
    before = ui.project.to_data()
    mode = opened(ui)
    key('up')
    for _ in range(3):
        key('up')
        if mode.sounds[mode.selected_idx].broken:
            assert "cannot be played" in ui.status_message and not ui.controller.is_playing
            key('enter')
            assert ui.mode_manager.current_mode is mode
    assert mode.selected_idx == 0 and heard(ui) == "takes/T-1.flac" and ui.controller.is_playing
    for _ in range(5):
        key('down')
    assert mode.selected_idx == len(mode.sounds)
    key('escape')
    assert ui.project.to_data() == before


def test_at_the_end_of_the_project_it_stays_in_the_loop(ui):
    ctl, key = ui.controller, ui.mode_manager.process_key
    ui.add_marker("Late", 5.0)
    ui.add_marker("Later", 5.9)
    ctl.seek(5.0)
    mode = opened(ui)
    assert (mode.start, mode.end) == pytest.approx((5.0, 5.9))
    assert ctl.repeating == pytest.approx((4.0, 6.0))
    key('end')
    assert ctl.current_position < 6.0
    wait_for(lambda: ctl.current_position < 5.5)    # (over again)
    assert ctl.is_playing


def test_it_says_why_a_take_is_not_heard(ui, monkeypatch):
    ctl, key = ui.controller, ui.mode_manager.process_key
    other = ui.project.tracks[1]
    ctl.solo_track(other, True)
    mode = opened(ui)

    def said():
        return next(x for x in shown(mode)[0] if "olo" in x or "With" in x)
    assert said() == "Solo: Tone B (s: this track instead)"
    key('s')
    assert said() == "Solo: this track alone"
    key('s')
    key('m')
    assert said() == "With the other tracks (s: solo), this track muted (m: unmute)"
    key('m')
    # Nothing to play with: said, rather than the take
    key(' ')
    monkeypatch.setattr(ctl, '_ready', lambda: False)
    ctl.repeat_stop()
    key('up')
    assert ui.status_message == ctl.cannot_play()
    key(' ')
    assert ui.status_message == ctl.cannot_play()


def test_backward_stays_backward_in_the_loop(ui):
    ctl, key = ui.controller, ui.mode_manager.process_key
    opened(ui)
    key('backspace')
    assert ctl.is_reversing
    key('delete')
    assert ctl.is_reversing and ctl.repeating
    key('r')
    key('up')
    assert ctl.is_playing and not ctl.is_reversing


def test_a_date_that_cannot_be_written(ui):
    assert recorded_at({'recorded': "9999-12-31T23:59:59-12:00"}, "/nowhere") is None
