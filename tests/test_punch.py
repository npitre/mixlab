# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Punch in and out (mixlab/punch.py, docs/technical/RECORDING_DESIGN.md), with the
synthetic input of the recording tests"""

import time

import numpy as np
import pytest
import soundfile as sf

from mixlab import pieces, punch
from mixlab.interface import MixLabInterface

from helpers import SR, details, enter, sing, wait_for


@pytest.fixture
def ui(project_dir, monkeypatch):
    """Tone A selected, at the first of two markers 0.6 s apart, the
    pre-roll short"""
    monkeypatch.setattr(punch, "PRE_ROLL", 0.3)
    interface = MixLabInterface(output="none")
    interface.controller.input = "none"
    assert interface.load_project(project_dir / "test.mixlab")
    interface.add_marker("Redo", 1.0)
    interface.add_marker("Redo end", 1.6)
    interface.history.note(interface.project)
    interface.select_track(0)
    interface.controller.seek(1.0)
    yield interface
    interface.controller.disconnect()


def record(ui, to: float, freq=330.0, beyond=0.2):
    """Shift+P, then the input sung until `to` is heard"""
    ui.mode_manager.process_key('P')
    assert ui.controller.recording is not None, ui.status_message
    sing(ui, seconds=to - ui.controller.current_position + beyond, freq=freq)
    wait_for(lambda: ui.controller.current_position >= to)


def spans(ui, track):
    resolve = ui.controller._resolve_file
    return [(p.file.split("/")[0], *pieces.span(p, resolve))
            for p in pieces.pieces(ui.project, track, resolve)]


def test_a_pass_replaces_the_passage_and_nothing_else(ui, project_dir):
    project, ctl, key = ui.project, ui.controller, ui.mode_manager.process_key
    tone, count, steps = project.tracks[0], len(project.tracks), len(ui.history.steps)
    record(ui, 1.9)
    assert ctl.is_playing                       # (nothing stops by itself)
    key(' ')
    assert ctl.recording is None and not ctl.is_playing and ui.punch is None
    assert ui.status_message.startswith("Tone A: 0:01.000 to 0:01.600 from Tone-A-take-1-1.flac")
    got = spans(ui, tone)
    assert [g[0] for g in got] == ["a.wav", "takes", "a.wav"]
    assert [g[1] for g in got[1:]] == pytest.approx([1.0, 1.6], abs=1e-3)
    # No track in the view but those there were; the same selected, back
    # at the first marker, the playback silencing nothing any more
    assert ui._get_current_track() is tone and ctl.current_position == pytest.approx(1.0, abs=1e-3)
    assert len([t for t in project.tracks if project.folded_into(t) is None]) == count
    volume = tone.volume_effect
    assert ctl.param_value(tone, volume, volume.parameters[0], 1.3) == pytest.approx(0.0)
    # The take holds all that was recorded, past the end marker too
    take = pieces.pieces(project, tone, ctl._resolve_file)[1]
    assert take.offset + len(sf.read(project_dir / take.file)[0]) / SR > 1.8
    kept, = take.takes
    assert (kept['file'], kept['offset']) == (take.file, take.offset) and kept['recorded']
    # One step
    assert len(ui.history.steps) == steps + 1
    key('c-z')
    assert not pieces.is_pieced(tone) and tone.file == "a.wav"
    assert "Tone A recorded again from 0:01.000" in ui.status_message


def test_the_old_sound_is_silent_over_the_passage_in_the_engine_only(ui):
    project, ctl = ui.project, ui.controller
    tone = project.tracks[0]
    volume, param = tone.volume_effect, tone.volume_effect.parameters[0]
    before = [ctl.param_value(tone, volume, param, t) for t in (0.5, 0.99, 1.61, 2.5, 3.0, 5.0)]
    generation = project.generation
    record(ui, 0.8)

    def played(*times):
        return [ctl.param_value(tone, volume, param, t) for t in times]
    assert max(played(1.006, 1.3, 1.594)) < -190
    assert played(0.5, 0.99, 1.61, 2.5, 3.0, 5.0) == pytest.approx(before, abs=1e-3)
    assert project.generation == generation and tone.volume == 0.0
    # The volume changed meanwhile: heard outside, not in the passage
    ui.mode_manager.process_key('up')       # (off the take's row)
    ui.select_track(0)
    ui.mode_manager.process_key('=')
    assert tone.volume == 1.0 and played(0.5) == [pytest.approx(1.0)] and played(1.3)[0] < -190
    ui.mode_manager.process_key('R')
    assert played(1.3) == [pytest.approx(1.0)]


def test_a_bypassed_volume_is_silenced_too(ui):
    ctl, tone = ui.controller, ui.project.tracks[0]
    tone.volume_effect.parameters[0]._base_value = 5.0
    ctl.toggle_effect(tone, tone.volume_effect)
    ctl.set_punch(tone, 1.0, 1.6)
    points = ctl._punch_points(tone.volume_effect)
    assert points[0] == (0.0, 0.0) and points[-1][1] == 0.0
    assert ctl._effect_specs(tone)[0]["enabled"]
    ctl.set_punch(None)
    assert not ctl._effect_specs(tone)[0]["enabled"]


def test_a_passage_from_the_start_is_silent_from_there(ui):
    ctl, tone = ui.controller, ui.project.tracks[0]
    ctl.set_punch(tone, 0.0, 1.0)
    param = tone.volume_effect.parameters[0]
    assert max(ctl.param_value(tone, tone.volume_effect, param, t) for t in (0.0, 0.5)) < -190
    assert ctl.param_value(tone, tone.volume_effect, param, 1.2) == pytest.approx(0.0)


def test_shift_p_during_a_pass_starts_it_over(ui, project_dir):
    project, ctl, key = ui.project, ui.controller, ui.mode_manager.process_key
    tone = project.tracks[0]
    record(ui, 1.2)
    first = ctl.recording["path"]
    key('P')
    assert ctl.recording["path"] != first and ctl.current_position < 1.0
    assert "Shift+P starts over" in ui.status_message
    # (a late word of the first pass's end leaves the second alone)
    ui.record_toggle(ended=True)
    assert ctl.recording is not None
    sing(ui, seconds=1.4)
    wait_for(lambda: ctl.current_position >= 1.8)
    key('R')
    take = pieces.pieces(project, tone, ctl._resolve_file)[1]
    assert take.file.endswith("-2.flac") and [t['file'] for t in take.takes] == [take.file]
    assert (project_dir / "takes" / "Tone-A-take-1-1.flac").exists()


def test_a_second_pass_replaces_the_first_and_comp_lists_both(ui):
    project, ctl, key = ui.project, ui.controller, ui.mode_manager.process_key
    tone = project.tracks[0]
    details(ui, 0)
    ctl.seek(1.0)
    screen = ui.mode_manager.current_mode
    for _ in range(2):
        record(ui, 1.8)
        key(' ')
    assert ui.mode_manager.current_mode is screen and screen._get_current_track() is tone
    got = spans(ui, tone)
    assert [g[0] for g in got] == ["a.wav", "takes", "a.wav"]
    second = pieces.pieces(project, tone, ctl._resolve_file)[1].file
    assert second.endswith("-2.flac")
    screen._pieces('comp_here')
    enter(ui)
    takes = ui.mode_manager.current_mode
    # (the one heard marked; then the other track, then what this one was)
    assert [(x.label.split(",")[0], x.now) for x in takes.sounds] == [
        ("Take 1", False), ("Take 2", True), ("Track Tone B (b.wav)", False),
        ("This track's a.wav", False)]
    assert all(x.label.endswith(" s ago") for x in takes.sounds[:2])
    key('up')
    key('enter')
    assert ui.mode_manager.current_mode is screen
    assert pieces.pieces(project, tone, ctl._resolve_file)[1].file.endswith("-1.flac")


def test_comp_from_the_tracks_view(ui):
    """Where Shift+P leaves: :comp typed there, an earlier try chosen, the
    same track still selected"""
    project, ctl, key = ui.project, ui.controller, ui.mode_manager.process_key
    tone, view = project.tracks[0], ui.mode_manager.current_mode
    for _ in range(3):
        record(ui, 1.8)
        key(' ')
    assert ui.mode_manager.current_mode is view
    for k in ":comp":
        key(k)
    enter(ui, 3)
    key('up')
    key('up')
    key('enter')
    assert pieces.pieces(project, tone, ctl._resolve_file)[1].file.endswith("-1.flac")
    assert ui.mode_manager.current_mode is view and ui._get_current_track() is tone


@pytest.mark.parametrize("to, placed", [(0.85, False), (1.3, True)])
def test_a_pass_stopped_early(ui, to, placed):
    """Before the passage: nothing changes; within it: joined there"""
    project, tone = ui.project, ui.project.tracks[0]
    generation = project.generation
    record(ui, to, beyond=0.0)
    ui.mode_manager.process_key(' ')
    if not placed:
        assert "left as it was: stopped before 0:01.000" in ui.status_message
        assert tone.file == "a.wav" and project.generation == generation
        return
    assert "stopped there" in ui.status_message
    got = spans(ui, tone)
    assert [g[0] for g in got] == ["a.wav", "takes", "a.wav"]
    assert 1.2 < got[2][1] < 1.6 and got[1][2] == pytest.approx(got[2][1], abs=1e-3)


def test_what_is_refused(ui):
    ctl, key = ui.controller, ui.mode_manager.process_key
    ui.select_track(ui.MIX)
    key('P')
    assert "needs a track playing a file" in ui.status_message
    ui.select_track(0)
    ctl.seek(4.5)                       # (after the last marker)
    key('P')
    assert "between two markers" in ui.status_message and ctl.recording is None
    ui.add_marker("close", 4.505)
    ctl.seek(4.0)
    ui.add_marker("closer", 4.5)
    ctl.seek(4.5)
    key('P')
    assert "only 5 ms away" in ui.status_message and ctl.recording is None
    # During an ordinary take: it goes on
    key('R')
    sing(ui, seconds=0.2)
    key('P')
    assert ui.status_message.startswith("Recording: this key does nothing")
    assert ctl.recording is not None
    key('R')


def test_an_input_that_cannot_be_opened_leaves_all_as_it_was(ui, monkeypatch):
    def fails():
        raise RuntimeError("no such input")
    monkeypatch.setattr(ui.controller, "_take_input", fails)
    ui.mode_manager.process_key('P')
    assert ui.status_message == "Cannot record: no such input"
    assert ui.punch is None and ui.controller._punch is None and ui.take_row is None


def test_ctrl_space_keeps_the_pass(ui):
    tone = ui.project.tracks[0]
    record(ui, 1.8)
    ui.mode_manager.process_key('c-@')
    assert ui.controller.recording is None and pieces.is_pieced(tone)


def test_dropouts_are_said_with_what_was_put_in_place(ui):
    record(ui, 1.8)
    take = ui.controller.stop_recording()
    punch.finish(ui, dict(take, pauses=[(1.2, 0.05)]))
    assert ui.status_message.startswith("Tone A: 0:01.000 to 0:01.600 from Tone-A-take-1-1.flac, "
                                        "with 1 dropout at 0:01.200")


def test_what_is_heard_is_silent_then_the_take(ui, project_dir):
    """The export of the track after a pass: the tone sung in the passage,
    the old one around it"""
    tone = ui.project.tracks[0]
    ui.controller.toggle_mute(ui.project.tracks[1])
    record(ui, 1.8, freq=1000.0)
    ui.mode_manager.process_key(' ')
    out = project_dir / "out.wav"
    ui.controller.engine.export(str(out), format="wav", bits=24, start=0.5, end=2.0)
    x, _ = sf.read(out, always_2d=True)

    def pitch(a, b):
        y = x[int((a - 0.5) * SR):int((b - 0.5) * SR), 0]
        return np.fft.rfftfreq(len(y), 1 / SR)[np.abs(np.fft.rfft(y * np.hanning(len(y)))).argmax()]
    old = pitch(0.6, 0.95)
    assert pitch(1.1, 1.5) == pytest.approx(1000.0, abs=5) and old != pytest.approx(1000.0, abs=50)
    assert pitch(1.65, 1.95) == pytest.approx(old, abs=5)
    assert tone.pieced


def test_what_was_sung_past_the_end_can_be_brought_in(ui):
    """:tune-join on the piece after the take moves the end of the passage
    later: the take is heard further"""
    from mixlab import pieces_ui
    project, ctl, key = ui.project, ui.controller, ui.mode_manager.process_key
    tone = project.tracks[0]
    record(ui, 2.0)
    key(' ')
    after = pieces.pieces(project, tone, ctl._resolve_file)[2]
    pieces_ui.tune_join(ui, after)
    key('pagedown')
    key('enter')
    got = spans(ui, tone)
    assert [got[1][2], got[2][1]] == pytest.approx([1.7, 1.7], abs=1e-3)


def test_the_passage_listened_to_is_the_one_recorded_again(ui, monkeypatch):
    """Played past its end, then Shift+P: the same passage, not the next;
    from another marker one went to, or a seek past its end, that one's"""
    ctl, key = ui.controller, ui.mode_manager.process_key
    tone = ui.project.tracks[0]
    ui.add_marker("Next", 2.2)

    def recorded(from_time):
        key('P')
        said = ui.status_message
        assert ctl.recording is not None, said
        key(' ')                        # (before the passage: nothing changes)
        return f"again from 0:0{from_time:.3f} " in said or said     # (what it said instead)

    def listen(to):
        key(' ')
        wait_for(lambda: ctl.current_position >= to)
        key(' ')
    record(ui, 1.8)
    key(' ')
    for start in (1.0, 0.7, 1.3):       # (from the marker, before it, inside)
        ctl.seek(start)
        listen(1.8)
        assert recorded(1.0) is True
    # Its end marker moved: up to there
    end = next(m for m in ui.project.markers if m.name == "Redo end")
    ui.project.move_marker(end, 1.7)
    ui.history.note(ui.project)
    listen(1.9)
    key('P')
    assert "0:01.000 to 0:01.700" in ui.status_message
    key(' ')
    # Undone too (the marker, then the pass), it is tried again
    listen(1.9)
    key('c-z')
    key('c-z')
    assert not pieces.is_pieced(tone) and recorded(1.0) is True
    # Elsewhere: a marker, a seek past the end
    ctl.seek(1.6)
    assert recorded(1.6) is True
    ctl.seek(1.0)
    assert recorded(1.0) is True
    ctl.seek(1.9)
    assert recorded(1.6) is True
    ui.add_marker("Last", 2.8)
    ctl.seek(1.0)
    assert recorded(1.0) is True
    # (a marker only played past is not elsewhere; one gone to is)
    listen(2.4)
    assert recorded(1.0) is True
    listen(2.4)
    key('s-tab')
    assert ctl.current_position == pytest.approx(2.2)
    assert recorded(2.2) is True
    # A passage repeated, moved elsewhere with the time keys: gone there
    ctl.seek(1.0)
    assert recorded(1.0) is True
    listen(1.9)
    monkeypatch.setattr(ui.mode_manager.global_hotkeys, "repeat_idx", 0)
    key('r')
    key('delete')
    key('delete')
    start = ctl.repeating[0]
    key('r')
    assert start > 1.7 and ctl.sought == start
    ctl.seek(1.0)
    # Another track: the passage reached
    ctl.seek(1.0)
    assert recorded(1.0) is True
    listen(1.9)
    ui.select_track(ui.index_of_track(next(t for t in ui.project.tracks if t.name == "Tone B")))
    assert recorded(1.6) is True
    assert tone in ui.project.tracks


def peak(ui, name, at=1.2):
    """A track's level heard in the passage"""
    ctl = ui.controller
    wait_for(lambda: ctl.current_position >= at)
    # (reading a level resets it: the screen's meters do not, meanwhile)
    tick, ctl.on_tick = ctl.on_tick, None
    try:
        ctl.peaks()                     # (from here on)
        time.sleep(0.15)
        assert ctl.current_position < 1.59
        return next(v for t, v in ctl.peaks().items() if t.name == name)
    finally:
        ctl.on_tick = tick


def test_no_old_sound_by_a_piece_s_own_send(ui):
    from mixlab.modes.effect import set_destination
    from mixlab.project import Effect, Track
    project, ctl = ui.project, ui.controller
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    piece = pieces.pieces(project, tone, ctl._resolve_file)[0]
    echo = Track("Echo", None)
    echo.bus = True
    echo.ensure_builtin_effects()
    project.add_track(echo)
    send = Effect("send", "Send")
    send.add_parameter("level-db", 0.0)
    set_destination(project, piece, send, echo)
    piece.effects.append(send)
    project.dirty = True
    ctl.reload_tracks()
    ui.select_track(ui.index_of_track(tone))
    ctl.seek(1.0)
    ctl.play()
    assert peak(ui, "Echo") > 0.1
    ctl.pause()
    ctl.seek(1.0)
    record(ui, 1.1)
    assert peak(ui, "Echo") < 1e-9
    ui.mode_manager.process_key(' ')
    volume = piece.volume_effect
    assert ctl.param_value(piece, volume, volume.parameters[0], 0.5) == pytest.approx(0.0)


def test_a_piece_soloed_or_a_probe_on_its_old_sound_is_left(ui):
    project, ctl, key = ui.project, ui.controller, ui.mode_manager.process_key
    tone, other = project.tracks[:2]
    record(ui, 1.8)
    key(' ')
    # The take in place soloed, on its screen: the next pass replaces it
    piece = pieces.pieces(project, tone, ctl._resolve_file)[1]
    details(ui, project.tracks.index(piece))
    key('s')
    assert piece.solo
    ctl.seek(1.0)
    record(ui, 1.1)
    assert "(solo off)" in ui.status_message and ui._soloed() is None
    assert peak(ui, tone.name) < 1e-9
    key(' ')
    ui.mode_manager.pop_mode()
    # The probe before the volume
    ui.select_track(ui.index_of_track(tone))
    screen = details(ui, ui.index_of_track(tone))
    screen.on_track, screen.selected_effect_idx = False, 0
    key('p')
    assert ui.probing
    ctl.seek(1.0)
    record(ui, 1.1)
    assert "(probe off)" in ui.status_message and not ui.probing and ctl.probe is None
    key(' ')
    # Another track soloed stays: it is what one sings along with
    ui.mode_manager.pop_mode()
    ctl.solo_track(other, True)
    ui.current_track_idx = ui.index_of_track(tone)
    ctl.seek(1.0)
    record(ui, 1.1)
    assert other.solo and "solo off" not in ui.status_message
    key(' ')


def test_a_pass_ended_by_itself_stops_at_the_first_marker(ui):
    """Its file could not be written any more: no jump back while playing"""
    ctl = ui.controller
    record(ui, 1.3, beyond=0.0)
    ctl.take_ended = ctl.engine.stop_recording()
    ui.record_toggle(ended=True)
    assert not ctl.is_playing and ctl.current_position == pytest.approx(1.0, abs=1e-3)


def comp_rows(ui):
    from mixlab import pieces_ui
    pieces_ui.comp_here(ui, ui._get_current_track())
    enter(ui)
    takes = ui.mode_manager.current_mode
    rows = [takes._row_text(i) for i in range(len(takes.sounds))]
    ui.mode_manager.process_key(' ')          # (paused: back where it was)
    ui.mode_manager.process_key('escape')
    return rows


def test_a_take_is_offered_for_a_passage_longer_than_it_plays(ui):
    project, key = ui.project, ui.mode_manager.process_key
    record(ui, 2.2)
    key(' ')
    row = comp_rows(ui)[0]
    assert row.startswith("Take 1, ") and row.endswith(" ago (now)")
    end = next(m for m in project.markers if m.name == "Redo end")
    project.remove_marker(end.number)       # (up to the marker at 2.0)
    rows = comp_rows(ui)
    assert rows[0] == "As it is (2 pieces) (now)" and rows[1].startswith("Take 1, ")


def test_a_file_from_before_the_start_has_a_negative_time(ui):
    from mixlab.interface import format_time
    assert [format_time(t) for t in (-0.2, -61.5, -0.0001, 0.0, 61.5)] == \
        ["-0:00.200", "-1:01.500", "0:00.000", "0:00.000", "1:01.500"]
    # (a passage taken out: what follows plays 0.2 s earlier)
    ui.project.tracks[0].offset = -0.2
    ui.project.dirty = True
    ui.controller.reload_tracks()


def test_the_solo_of_a_piece_comp_may_take_out_is_its_track_s(ui):
    project, ctl, key = ui.project, ui.controller, ui.mode_manager.process_key
    tone = project.tracks[0]
    record(ui, 1.8)
    key(' ')
    ctl.solo_track(pieces.pieces(project, tone, ctl._resolve_file)[1], True)
    from mixlab import pieces_ui
    pieces_ui.comp_here(ui, tone)
    enter(ui)
    assert ui._soloed() is tone
    key('up')
    key('enter')
    assert ui._soloed() is tone
