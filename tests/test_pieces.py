# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""A track made of pieces (mixlab/pieces.py): made from a track, split,
spliced, comped; what the export plays"""

from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from helpers import SR, enter, load
from mixlab import pieces, pieces_ui
from mixlab.fades import FADE_IN, FADE_OUT


@pytest.fixture
def engine(project_dir):
    from mixlab.engine import MixEngineController
    controller = MixEngineController(output="none")
    project = load(project_dir, controller)
    controller.project = project
    controller.load_project(project)
    # (Tone B silent: the exports are Tone A's)
    controller.toggle_mute(project.tracks[1])
    yield project, controller
    controller.disconnect()


def export(controller, path) -> np.ndarray:
    assert controller.render_to_file(str(path))
    x, rate = sf.read(str(path))
    assert rate == SR
    return x[:, 0] if x.ndim > 1 else x


def level(x: np.ndarray, a: float, b: float) -> float:
    part = x[int(a * SR):int(b * SR)]
    return float(np.sqrt(np.mean(part ** 2)))


def dominant(x: np.ndarray, a: float, b: float) -> float:
    """The loudest frequency in [a, b) (Hz)"""
    part = x[int(a * SR):int(b * SR)]
    spectrum = np.abs(np.fft.rfft(part * np.hanning(len(part))))
    return float(np.argmax(spectrum) * SR / len(part))


def test_a_track_made_of_pieces_keeps_what_names_it_and_sounds_the_same(engine, project_dir):
    project, ctl = engine
    tone = project.tracks[0]
    before = export(ctl, project_dir / "before.wav")
    track_id, effects = tone.track_id, list(tone.effects)
    piece = pieces.make_pieced(project, tone)
    ctl.reload_tracks()
    assert tone.is_bus and tone.folded and tone.pieced
    assert tone.track_id == track_id and tone.effects == effects
    assert piece.file == "a.wav" and project.output_of(piece) is tone
    assert pieces.pieces(project, tone, ctl._resolve_file) == [piece]
    after = export(ctl, project_dir / "after.wav")
    assert level(after, 0.5, 5.5) == pytest.approx(level(before, 0.5, 5.5), rel=0.02)
    # Saved and loaded: the bus folded, its piece going to it
    project.save(project_dir / "pieced.mixlab")
    from mixlab.project import Project
    loaded = Project.load(project_dir / "pieced.mixlab")
    bus = next(t for t in loaded.tracks if t.track_id == track_id)
    assert bus.pieced and bus.folded
    assert [t.file for t in loaded.tracks if loaded.output_of(t) is bus] == ["a.wav"]
    # Numbered as the tracks view shows them: the pieces not counted
    assert loaded.track_number(bus) == 1 and loaded.track_number(loaded.tracks[0]) is None
    from mixlab.modes.track import track_title
    assert track_title(loaded, bus) == "Track 1 - Tone A (1 piece)"
    assert track_title(loaded, loaded.tracks[0]) == "Tone A 1, a piece of Track 1 - Tone A (1 piece)"


def test_a_track_made_of_pieces_counts_as_one(ui, project_dir):
    """Said when the project is loaded: not as many as its pieces"""
    project, tone = ui.project, ui.project.tracks[0]
    assert project.track_count() == len(project.tracks) == 2
    pieces.make_pieced(project, tone)
    assert pieces.split(project, tone, 1.5, ui.controller._resolve_file)
    assert len(project.tracks) == 4 and project.track_count() == 2
    project.save(project_dir / "pieced.mixlab")
    assert ui.load_project(project_dir / "pieced.mixlab")
    assert ui.status_message.startswith("Loaded: ") and "(2 tracks)" in ui.status_message


def test_a_split_is_heard_as_nothing(engine, project_dir):
    """Cut in two at 2 s, the S-curve crossfade of a file with itself (its
    gains adding up to 1): the same samples as before"""
    project, ctl = engine
    tone = project.tracks[0]
    before = export(ctl, project_dir / "whole.wav")
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, ctl._resolve_file)
    ctl.reload_tracks()
    assert pieces.span(first, ctl._resolve_file) == pytest.approx((0.0, 2.0))
    assert pieces.span(second, ctl._resolve_file)[0] == pytest.approx(2.0)
    assert [p.name for p in pieces.pieces(project, tone, ctl._resolve_file)] == ["Tone A 1",
                                                                                 "Tone A 2"]
    x = export(ctl, project_dir / "split.wav")
    assert np.abs(x - before).max() < 1e-3


def test_a_passage_spliced_out_brings_what_follows_earlier(engine, project_dir):
    """A burst at 3 s; the second from 1 s to 2 s taken out, the gap
    closed: the burst plays at 2 s"""
    project, ctl = engine
    tone = project.tracks[0]
    t = np.arange(SR * 6) / SR
    burst = np.where((t >= 3.0) & (t < 3.2), 0.25 * np.sin(2 * np.pi * 1000 * t), 0.0)
    sf.write(project_dir / "burst.wav", burst, SR, subtype="PCM_24")
    tone.file = "burst.wav"
    ctl.reload_tracks()
    pieces.make_pieced(project, tone)
    pieces.split(project, tone, 1.0, ctl._resolve_file)
    pieces.split(project, tone, 2.0, ctl._resolve_file)
    middle = pieces.piece_at(project, tone, 1.5, ctl._resolve_file)
    moved = pieces.remove(project, tone, middle, ctl._resolve_file, close_gap=True)
    ctl.reload_tracks()
    assert moved == pytest.approx(1.0)
    assert len(pieces.pieces(project, tone, ctl._resolve_file)) == 2
    x = export(ctl, project_dir / "spliced.wav")
    assert level(x, 2.02, 2.18) > 0.1 and level(x, 3.02, 3.18) < 1e-3
    # A gap left instead: nothing moves
    pieces.remove(project, tone, pieces.piece_at(project, tone, 0.5, ctl._resolve_file),
                  ctl._resolve_file, close_gap=False)
    ctl.reload_tracks()
    x = export(ctl, project_dir / "gap.wav")
    assert level(x, 2.02, 2.18) > 0.1


def test_a_fade_in_is_listed_before_the_fade_out(engine):
    """Whichever is added first; an effect of the track's stays after them"""
    from mixlab.project import Effect
    tone = engine[0].tracks[0]
    own = Effect("lowpass", "Lowpass")
    for kinds in ((FADE_IN, FADE_OUT), (FADE_OUT, FADE_IN)):
        tone.effects[2:] = [own]
        for kind in kinds:
            pieces.set_cut(tone, kind, 1.0 if kind == FADE_IN else 2.0)
        assert [e.effect_id for e in tone.effects] == ["gain", "pan", FADE_IN, FADE_OUT, "lowpass"]


def test_comping_plays_a_passage_from_another_take(engine, project_dir):
    """From 1 s to 2 s, b.wav (660 Hz) at its own time; 440 Hz around"""
    project, ctl = engine
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    new = pieces.comp(project, tone, 1.0, 2.0, "b.wav", 0.0, ctl._resolve_file)
    ctl.reload_tracks()
    assert pieces.span(new, ctl._resolve_file) == pytest.approx((1.0, 2.0))
    spans = [pieces.span(p, ctl._resolve_file) for p in pieces.pieces(project, tone, ctl._resolve_file)]
    assert spans[0] == pytest.approx((0.0, 1.0)) and spans[1] == pytest.approx((1.0, 2.0))
    assert spans[2][0] == pytest.approx(2.0)
    x = export(ctl, project_dir / "comped.wav")
    assert dominant(x, 1.2, 1.8) == pytest.approx(660, abs=5)
    assert dominant(x, 0.2, 0.8) == pytest.approx(440, abs=5)
    assert dominant(x, 2.2, 2.8) == pytest.approx(440, abs=5)
    # The joins: equal power, the takes being different sounds
    from mixlab.pieces import fade
    from mixlab.fades import CURVE
    assert fade(new, FADE_IN).get_parameter(CURVE)._base_value == 1.0
    assert fade(new, FADE_OUT).get_parameter(CURVE)._base_value == 1.0


@pytest.fixture
def ui(project_dir):
    from mixlab.interface import MixLabInterface
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    interface.controller.toggle_mute(interface.project.tracks[1])
    yield interface
    interface.controller.disconnect()


def at(ui, seconds: float):
    """The position heard there (stopped: at once)"""
    ui.controller.seek(seconds)
    import time
    t0 = time.monotonic()
    while abs(ui.controller.current_position - seconds) > 1e-3 and time.monotonic() - t0 < 3:
        time.sleep(0.01)
    assert ui.controller.current_position == pytest.approx(seconds, abs=1e-3)


def test_cutting_and_splicing_from_the_keyboard(ui):
    """x cuts the track at the position heard (it becomes pieces: a line
    of its details, Enter lists them in a screen of their own); d d on a
    piece takes it out closing the gap, Shift+D leaves one; [ and ] trim
    the piece heard; undo puts it back"""
    from mixlab.modes.piece_list import PieceListMode
    from helpers import details
    project, manager, resolve = ui.project, ui.mode_manager, ui.controller._resolve_file
    tone = project.tracks[0]
    screen = details(ui, 0)
    at(ui, 1.0)
    manager.process_key('x')
    assert pieces.is_pieced(tone) and ui.status_message == "Tone A: cut at 0:01.000, 2 pieces"
    at(ui, 2.0)
    manager.process_key('x')
    assert len(pieces.pieces(project, tone, resolve)) == 3
    assert screen.details.rows() == ("name", "pieces", "mute", "solo")
    screen.details.selected_idx = 1
    assert screen.details.describe() == "Pieces: 3, 0:00.000 to 0:06.000 - Enter lists them"
    manager.process_key('enter')
    listed = manager.get_current_mode()
    assert isinstance(listed, PieceListMode)
    assert ui.status_message == "Pieces of Tone A: 3, 0:00.000 to 0:06.000"
    # (the piece heard selected; Up goes to the one before, and there)
    assert listed._selected_row() == 2
    manager.process_key('up')
    assert listed._selected_row() == 1
    assert ui.status_message == "Tone A 2 at 0:01.000"
    assert ui.controller.current_position == pytest.approx(1.0, abs=1e-3)
    manager.process_key('d')
    assert "press d again" in ui.status_message.lower()
    manager.process_key('d')
    assert "play 1.000 s earlier" in ui.status_message
    spans = [pieces.span(p, resolve) for p in pieces.pieces(project, tone, resolve)]
    assert spans[0] == pytest.approx((0.0, 1.0)) and spans[1][0] == pytest.approx(1.0)
    manager.process_key('c-z')
    assert len(pieces.pieces(project, tone, resolve)) == 3
    at(ui, 1.5)
    manager.process_key('D')
    manager.process_key('D')
    assert "a gap left" in ui.status_message
    spans = [pieces.span(p, resolve) for p in pieces.pieces(project, tone, resolve)]
    assert spans[1][0] == pytest.approx(2.0)
    # [ at 3 s: the last piece starts there
    at(ui, 3.0)
    manager.process_key('[')
    assert pieces.span(pieces.pieces(project, tone, resolve)[-1], resolve)[0] == pytest.approx(3.0)
    assert ui.status_message == "Tone A 2 starts at 0:03.000"


def test_splicing_and_comping_between_markers(ui, project_dir, monkeypatch):
    from helpers import details
    project, manager, resolve = ui.project, ui.mode_manager, ui.controller._resolve_file
    tone = project.tracks[0]
    ui.add_marker("A", 1.0)
    ui.add_marker("B", 2.0)
    ui.history.note(project)        # (a step of their own: undo keeps them)
    details(ui, 0)
    at(ui, 1.5)
    from mixlab.modes.effect import EffectListMode
    screen = manager.get_current_mode()
    assert isinstance(screen, EffectListMode)
    screen._pieces('splice_out')
    enter(ui)
    ui.history.note(project)
    assert "plays 1.000 s earlier" in ui.status_message
    spans = [pieces.span(p, resolve) for p in pieces.pieces(project, tone, resolve)]
    assert spans[0] == pytest.approx((0.0, 1.0)) and spans[1][0] == pytest.approx(1.0)
    manager.process_key('c-z')
    assert not pieces.is_pieced(tone) and tone.file == "a.wav"
    # :comp lists the other tracks: Tone B's b.wav from 1 s to 2 s
    at(ui, 1.5)
    screen._pieces('comp_here')
    enter(ui)
    assert [s.label for s in manager.get_current_mode().sounds] == [
        "Track Tone B (b.wav)", "This track's a.wav"]
    manager.process_key('up')
    manager.process_key('enter')
    assert ui.status_message == "Tone A: 0:01.000 to 0:02.000 from Track Tone B (b.wav)"
    # (the screen still Tone A's, pieces added before it after its key)
    assert manager.get_current_mode() is screen
    assert screen._get_current_track() is tone and ui._get_current_track() is tone
    files = [p.file for p in pieces.pieces(project, tone, resolve)]
    assert files == ["a.wav", "b.wav", "a.wav"]
    # Or another file, from the browser
    manager.process_key('c-z')
    import mixlab.file_utils as file_utils
    monkeypatch.setattr(file_utils, "select_file_interactive",
                        lambda **kw: kw["on_success"](str(project_dir / "b.wav")))
    at(ui, 1.5)
    screen._pieces('comp_here')
    enter(ui)
    manager.process_key('down')
    manager.process_key('enter')
    # (the browser gave it: selected and heard, Enter keeps it)
    assert [p.file for p in pieces.pieces(project, tone, resolve)] == ["a.wav", "b.wav", "a.wav"]
    manager.process_key('enter')
    assert ui.status_message == "Tone A: 0:01.000 to 0:02.000 from Track Tone B (b.wav)"


def test_a_join_fitted_and_a_piece_moved_or_copied(engine, project_dir):
    """Noise; a piece of it 5 ms off its own time: fitting the join brings
    it back; :move-here and :copy-here place a piece, its fades with it"""
    project, ctl = engine
    tone = project.tracks[0]
    rng = np.random.default_rng(1)
    sf.write(project_dir / "noise.wav", 0.2 * rng.standard_normal(SR * 6), SR, subtype="PCM_24")
    tone.file = "noise.wav"
    ctl.reload_tracks()
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, ctl._resolve_file)
    second.offset = 0.005           # (its sound 5 ms late, its fades where they were)
    moved = pieces.fit_join(project, tone, second, ctl._resolve_file)
    assert moved == pytest.approx(-0.005, abs=1 / SR)
    assert second.offset == pytest.approx(0.0, abs=1 / SR)
    # Moved to start at 4 s: its fades with it; a copy at 1 s
    pieces.place(project, tone, second, 4.0, ctl._resolve_file, copy=False)
    assert pieces.span(second, ctl._resolve_file)[0] == pytest.approx(4.0)
    copy = pieces.place(project, tone, first, 1.0, ctl._resolve_file, copy=True)
    assert copy is not first and pieces.span(copy, ctl._resolve_file) == pytest.approx((1.0, 3.0))
    assert pieces.span(first, ctl._resolve_file) == pytest.approx((0.0, 2.0))
    assert len(pieces.pieces(project, tone, ctl._resolve_file)) == 3


def test_a_join_of_the_same_sound_keeps_its_level(ui, project_dir):
    """Two recordings that overlap, joined with :insert-take and :fit-join:
    S-curves, unless the sounds differ or the curve was chosen"""
    project, ctl = ui.project, ui.controller
    rng = np.random.default_rng(1)
    whole = 0.2 * rng.standard_normal(SR * 8)
    for name, sound in (("one.wav", whole[:SR * 4]), ("two.wav", whole[SR * 3:]),
                        ("other.wav", 0.2 * rng.standard_normal(SR * 5))):
        sf.write(project_dir / name, sound, SR, subtype="PCM_24")
    tone = project.tracks[0]
    tone.file = "one.wav"
    ctl.reload_tracks()
    resolve = ctl._resolve_file

    def joined(file, chosen=None):
        """one.wav to 3.5 s, then the file from 0.505 s: 5 ms off"""
        while pieces.is_pieced(tone) and len(pieces.pieces(project, tone, resolve)) > 1:
            project.remove_track(pieces.pieces(project, tone, resolve)[-1])
        if not pieces.is_pieced(tone):
            pieces.make_pieced(project, tone)
        first = pieces.pieces(project, tone, resolve)[0]
        pieces.set_cut(first, FADE_OUT, 3.5, 10.0, 1.0 if chosen is None else chosen)
        second = pieces._new_piece(project, tone, file, 2.995, "second")
        pieces.set_cut(second, FADE_IN, 3.5, 10.0, 1.0)
        pieces_ui.fit_join(ui, second)
        return [pieces._value(pieces.fade(p, k), "curve", -1)
                for p, k in ((first, FADE_OUT), (second, FADE_IN))]

    assert joined("two.wav") == [2.0, 2.0]
    assert ui.status_message.endswith("+5.0 ms to continue the piece before it (its offset: "
                                      "f tunes it by ear); the same sound on both sides: "
                                      "S-curve fades")
    assert joined("two.wav", chosen=3.0) == [3.0, 2.0]
    assert joined("other.wav") == [1.0, 1.0]
    assert "S-curve" not in ui.status_message


def test_a_track_just_cut_describes_its_lines(ui):
    """The details of a track just made of pieces, every line described
    (its file's details, read when it had one, are not looked for); the
    last piece taken out says nothing moved"""
    from helpers import details
    screen = details(ui, 0, "file")
    screen.details.describe()
    at(ui, 2.0)
    ui.mode_manager.process_key('x')
    for i in range(len(screen.details.rows())):
        screen.details.selected_idx = i
        assert screen.details.describe()
    from mixlab.modes.piece_list import PieceListMode
    ui.mode_manager.push_mode(PieceListMode(ui, screen._get_current_track()))
    ui.mode_manager.process_key('d')
    ui.mode_manager.process_key('d')
    assert ui.status_message == "Tone A 2 taken out"


def test_the_pieces_listed_follow_the_playback(ui):
    """The list of pieces selects the piece heard, as the playback goes;
    Left goes back to the track; made a plain track again, the list
    closes by itself"""
    from helpers import details, shown
    from mixlab.modes.piece_list import PieceListMode
    manager = ui.mode_manager
    screen = details(ui, 0)
    at(ui, 2.0)
    manager.process_key('x')
    tone = screen._get_current_track()
    listed = PieceListMode(ui, tone)
    manager.push_mode(listed)
    lines, cursor = shown(listed)
    # (a row: its name, start, end and file; under the one selected, its
    # offset and fades)
    assert lines[cursor].split() == [">", "Tone", "A", "2", "0:02.000", "0:06.000", "a.wav"]
    assert lines[cursor + 1].strip() == "Offset: +0.000 s; fades in 10 ms"
    at(ui, 0.5)
    lines, cursor = shown(listed)
    assert lines[cursor].split()[:6] == [">", "Tone", "A", "1", "0:00.000", "0:02.000"]
    # A long path: its middle left out on the row, in full under it
    piece = listed._selected()
    file, piece.file = piece.file, "separated/2026-12-21 evening/" + "Lead vocal " * 6 + "3.wav"
    lines, cursor = shown(listed)
    assert len(lines[cursor]) <= 80 and lines[cursor].endswith("3.wav")
    assert "separated/" in lines[cursor] and "\u2026" in lines[cursor]
    assert lines[cursor + 1].strip() == f"File: {piece.file}"
    piece.file = file
    manager.process_key('left')
    assert manager.get_current_mode() is screen
    # One piece left, made whole: the list closes
    manager.push_mode(listed)
    manager.process_key('d')
    manager.process_key('d')
    listed._on_track('unpiece')
    assert manager.get_current_mode() is screen
    assert ui.status_message.startswith("Tone A: a plain track again")


def test_a_join_is_heard_repeated(ui):
    from helpers import details
    screen = details(ui, 0)
    at(ui, 2.0)
    ui.mode_manager.process_key('x')
    from mixlab.modes.piece_list import PieceListMode
    listed = PieceListMode(ui, screen._get_current_track())
    ui.mode_manager.push_mode(listed)
    assert listed._selected_row() == 1      # the second piece, heard
    listed._on_piece('hear_join')
    assert ui.controller.repeating == pytest.approx((1.0, 3.0))
    assert ui.status_message.startswith("Repeating (r to play on) 2 s: 0:01.000 to 0:03.000")


def test_cutting_the_whole_show(ui, project_dir):
    """:cut-show from a marker to the next: every track spliced, the
    markers from the next one on earlier, with their automation"""
    from mixlab.pieces_ui import cut_show
    project, resolve = ui.project, ui.controller._resolve_file
    tone_a, tone_b = project.tracks[0], project.tracks[1]
    talk = ui.add_marker("Talk", 1.0)
    song = ui.add_marker("Song", 2.0)
    coda = ui.add_marker("Coda", 3.5)
    automated = [m for m in project.markers if m.automations]
    times = {id(m): m.time for m in automated}
    at(ui, 1.2)
    cut_show(ui)
    enter(ui)
    assert ui.status_message == ("The show: 0:01.000 to 0:02.000 taken out of 2 tracks, what "
                                 "follows 1.000 s earlier")
    assert talk.time == 1.0 and song.time == pytest.approx(1.0) and coda.time == pytest.approx(2.5)
    for m in automated:
        expected = times[id(m)] - 1.0 if times[id(m)] >= 2.0 else times[id(m)]
        assert m.time == pytest.approx(expected)
    for track in (tone_a, tone_b):
        assert pieces.is_pieced(track)
        spans = [pieces.span(p, resolve) for p in pieces.pieces(project, track, resolve)]
        assert spans[0] == pytest.approx((0.0, 1.0)) and spans[1][0] == pytest.approx(1.0)


def test_a_piece_is_read_only_where_heard(engine, project_dir):
    """A piece's file is read from its fade-in's start to its fade-out's
    end (the engine's window); a fade moved out of it, or bypassed, gives
    the tracks again: what is heard follows"""
    project, ctl = engine
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, ctl._resolve_file)
    ctl.reload_tracks()
    rate = ctl.engine.sample_rate
    given = ctl._given_windows
    margin = pieces.WINDOW_MARGIN
    assert given[id(first)][1] == pytest.approx(int((2.005 + margin) * rate) + 1, abs=2)
    assert given[id(second)][0] == pytest.approx(int((1.995 - margin) * rate), abs=2)
    # The first piece's fade-out moved later, by its parameter: the
    # second taken out, the first heard to 3 s
    pieces.remove(project, tone, second, ctl._resolve_file, close_gap=False)
    ctl.reload_tracks()
    fout = pieces.fade(first, FADE_OUT)
    fout.get_parameter("ends-at")._base_value = 4.0
    ctl.apply_param(first, fout, fout.get_parameter("ends-at"))
    assert ctl._given_windows[id(first)][1] >= int(4.0 * rate)
    x = export(ctl, project_dir / "longer.wav")
    assert level(x, 2.2, 3.9) > 0.02 and level(x, 4.05, 4.5) < 1e-3
    # Bypassed: heard to the file's end
    ctl.toggle_effect(first, fout)
    x = export(ctl, project_dir / "bypassed.wav")
    assert level(x, 4.2, 5.5) > 0.02


def test_the_fades_linked_make_one_length_for_the_joins(ui):
    from helpers import details
    from mixlab import links
    from mixlab.fades import LENGTH
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    screen = details(ui, 0)
    for t in (1.0, 2.0, 3.0):
        at(ui, t)
        ui.mode_manager.process_key('x')
    first = pieces.pieces(project, tone, resolve)[0]
    pieces.fade(first, FADE_OUT).get_parameter(LENGTH)._base_value = 40.0
    screen._pieces('link_fades')
    assert ui.status_message == "Tone A: 5 fades linked, 40 ms each"
    lengths = [pieces.fade(p, k).get_parameter(LENGTH)._base_value
               for p in pieces.pieces(project, tone, resolve)
               for k in (FADE_IN, FADE_OUT) if pieces.fade(p, k) is not None]
    assert lengths == [40.0] * 6
    # One group: changing one changes all
    group = links.group_of(project, pieces.fade(first, FADE_OUT).get_parameter(LENGTH))
    assert len(group.members) == 6
    screen._pieces('link_fades')
    assert "linked already" in ui.status_message


def test_a_track_made_of_pieces_records_takes_beside_it_to_comp_from(project_dir):
    """Shift+R on a track made of pieces: a take beside it, as for any
    track (its effects, its output), in the tracks view; :comp offers it"""
    from mixlab.interface import MixLabInterface
    from helpers import sing
    ui = MixLabInterface(output="none")
    ui.controller.input = "none"
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        project, manager = ui.project, ui.mode_manager
        tone = project.tracks[0]
        pieces.make_pieced(project, tone)
        ui.controller.reload_tracks()
        ui.select_track(project.tracks.index(tone))
        manager.process_key('R')
        assert ui.controller.recording is not None
        sing(ui)
        manager.process_key('R')
        take = next(t for t in project.tracks if t.name == "Tone A take 1")
        assert project.folded_into(take) is None and take.file.endswith(".flac")
        assert [e.effect_id for e in take.effects] == [e.effect_id for e in tone.effects]
    finally:
        ui.controller.disconnect()


def test_a_track_of_one_piece_made_plain_again(engine, project_dir):
    project, ctl = engine
    tone = project.tracks[0]
    track_id = tone.track_id
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, ctl._resolve_file)
    assert not pieces.unpiece(project, tone, ctl._resolve_file)
    pieces.remove(project, tone, second, ctl._resolve_file, close_gap=False)
    assert pieces.unpiece(project, tone, ctl._resolve_file)
    ctl.reload_tracks()
    assert not tone.is_bus and not tone.pieced and tone.file == "a.wav"
    assert tone.track_id == track_id and first not in project.tracks
    assert [e.effect_id for e in tone.effects][2] == FADE_OUT
    x = export(ctl, project_dir / "plain.wav")
    assert level(x, 0.5, 1.9) > 0.05 and level(x, 2.1, 3.0) < 1e-3


def test_a_join_tuned_by_ear(ui):
    """:tune-join: Delete moves the join 1 ms later, End 10 ms, both fades
    with it; ESC puts it back, Enter keeps"""
    from helpers import details
    project, manager, resolve = ui.project, ui.mode_manager, ui.controller._resolve_file
    tone = project.tracks[0]
    screen = details(ui, 0)
    at(ui, 2.0)
    manager.process_key('x')
    first, second = pieces.pieces(project, tone, resolve)
    from mixlab.modes.piece_list import PieceListMode
    screen = PieceListMode(ui, tone)
    manager.push_mode(screen)
    screen._on_piece('tune_join')
    from mixlab.modes.join import JoinTuneMode
    assert isinstance(manager.get_current_mode(), JoinTuneMode)
    manager.process_key('delete')
    manager.process_key('end')
    assert ui.status_message == "Join of Tone A 2: 0:02.011 (+11 ms)"
    assert pieces.span(second, resolve)[0] == pytest.approx(2.011)
    assert pieces.span(first, resolve)[1] == pytest.approx(2.011)
    manager.process_key('escape')
    assert pieces.span(second, resolve)[0] == pytest.approx(2.0)
    screen._on_piece('tune_join')
    manager.process_key('home')
    manager.process_key('enter')
    assert pieces.span(second, resolve)[0] == pytest.approx(1.99)
    assert pieces.span(first, resolve)[1] == pytest.approx(1.99)


def two_joins(ui, time=2.0):
    """Tones A and B cut in two at a time: their (before, after) pieces"""
    project, resolve = ui.project, ui.controller._resolve_file
    pairs = []
    for tone in project.tracks[:2]:
        pieces.make_pieced(project, tone)
        pairs.append(pieces.split(project, tone, time, resolve))
    ui.controller.reload_tracks()
    return pairs


def link_times(ui, pairs):
    from mixlab import links
    from mixlab.fades import TIME
    (a, b), (c, d) = pairs
    for here, there, kind in ((a, c, FADE_OUT), (b, d, FADE_IN)):
        fades = [pieces.fade(p, kind) for p in (here, there)]
        links.link(ui.project, *[(p, f, f.get_parameter(TIME[kind]))
                                 for p, f in zip((here, there), fades)], 1.0, 0.0, True)


def cuts(ui, pairs):
    resolve = ui.controller._resolve_file
    return [round(t, 6) for before, after in pairs
            for t in (pieces.span(before, resolve)[1], pieces.span(after, resolve)[0])]


def test_a_join_tuned_moves_those_linked_with_it(ui):
    """:tune-join moved the join of one track only, those its fades are
    linked with left behind"""
    from helpers import shown
    from mixlab import links
    pairs = two_joins(ui)
    link_times(ui, pairs)
    manager = ui.mode_manager
    pieces_ui.tune_join(ui, pairs[0][1])
    assert "Linked     Tone B: moved with it" in shown(manager.get_current_mode())[0]
    manager.process_key('pagedown')
    manager.process_key('delete')
    assert cuts(ui, pairs) == [2.101] * 4
    manager.process_key('u')
    assert cuts(ui, pairs) == [2.0] * 4
    manager.process_key('home')
    manager.process_key('escape')
    assert cuts(ui, pairs) == [2.0] * 4
    pieces_ui.tune_join(ui, pairs[1][1])
    manager.process_key('end')
    manager.process_key('enter')
    assert cuts(ui, pairs) == [2.01] * 4
    # In step: nothing left for a later change to copy
    for group in ui.project.links:
        assert all(links.signature(ui.project, m) == m.seen for m in group.members)


def test_a_linked_fade_follows_a_trim_and_a_length(ui):
    from mixlab.fades import LENGTH, TIME
    pairs = two_joins(ui)
    link_times(ui, pairs)
    at(ui, 1.5)
    pieces_ui.trim_here(ui, pairs[0][0], end=True)
    assert ui.status_message == "Tone A 1 ends at 0:01.500, linked Tone B too"
    assert cuts(ui, pairs) == [1.5, 2.0, 1.5, 2.0]
    # Its length changed: its time too
    fades = [pieces.fade(after, FADE_IN) for _, after in pairs]
    length = fades[0].get_parameter(LENGTH)
    length._base_value = 100.0
    ui.param_service.refresh(pairs[0][1], fades[0], length)
    # (its length is not linked: its middle stays too)
    assert [f.get_parameter(TIME[FADE_IN])._base_value for f in fades] == [1.95, 1.995]
    assert cuts(ui, pairs) == [1.5, 2.0, 1.5, 2.0]


def choose(ui, *names):
    """Tracks of the list open ticked or unticked, then Enter; its lines"""
    selector = ui.mode_manager.current_mode
    lines = [selector._row_text(*row) for row in selector.filtered_items]
    for name in names:
        ui.mode_manager.process_key('home')
        for _ in range([label for label, _ in selector.filtered_items].index(name)):
            ui.mode_manager.process_key('down')
        ui.mode_manager.process_key(' ')
    ui.mode_manager.process_key('enter')
    return lines


def test_joins_linked_move_together_and_apart_again(ui):
    """:link-join: the two fades of a join, their times and lengths, linked
    with those of another track's join at the same place"""
    from mixlab.fades import LENGTH, TIME
    project = ui.project
    pairs = two_joins(ui)
    (a, b), (c, d) = pairs
    pieces.fade(d, FADE_IN).get_parameter(LENGTH)._base_value = 30.0
    pieces.set_cut(d, FADE_IN, 2.0)
    ui.controller.reload_tracks()
    pieces_ui.link_join(ui, b)
    assert choose(ui, "Tone B") == ["[ ] Tone B"]
    assert ui.status_message == "Tone A: its join at 0:02.000 linked with Tone B"
    assert len(project.links) == 4 and cuts(ui, pairs) == [2.0] * 4
    assert pieces.fade(d, FADE_IN).get_parameter(LENGTH)._base_value == 10.0
    pieces_ui.tune_join(ui, d)
    ui.mode_manager.process_key('pagedown')
    ui.mode_manager.process_key('enter')
    assert cuts(ui, pairs) == [2.1] * 4
    # Each fade of the join set apart, the two pieces overlapping: both tracks

    def give(piece, kind, name, value):
        effect = pieces.fade(piece, kind)
        effect.get_parameter(name)._base_value = value
        ui.param_service.refresh(piece, effect, effect.get_parameter(name))
    give(b, FADE_IN, LENGTH, 120.0)
    give(b, FADE_IN, TIME[FADE_IN], 1.9)
    give(a, FADE_OUT, LENGTH, 30.0)
    give(a, FADE_OUT, TIME[FADE_OUT], 2.2)
    assert cuts(ui, pairs) == [2.185, 1.96] * 2
    # Still found, to be taken out; the values stay
    pieces_ui.link_join(ui, b)
    assert choose(ui, "Tone B") == ["[x] Tone B"]
    assert ui.status_message == "Tone A: its join at 0:01.960 no longer linked with Tone B"
    assert not project.links and cuts(ui, pairs) == [2.185, 1.96] * 2


def test_a_join_linked_with_several_tracks_at_once(ui):
    """Those ticked are linked, those unticked taken out, in one step for
    undo; two that are linked apart from each other are not merged"""
    from mixlab.project import Track
    project, resolve, manager = ui.project, ui.controller._resolve_file, ui.mode_manager
    tones = project.tracks[:2] + [Track(f"Tone {n}", "b.wav") for n in "CDE"]
    for tone in tones[2:]:
        tone.ensure_builtin_effects()
        project.add_track(tone)
    joins = []
    for tone in tones:
        pieces.make_pieced(project, tone)
        joins.append(pieces.split(project, tone, 2.0, resolve))
    ui.controller.reload_tracks()
    ui.history.note(project)

    def names(i):
        """Those linked with a track's join, the fade in's time"""
        from mixlab import links
        param = pieces.join_values(*joins[i])[2][2]
        group = links.group_of(project, param)
        return pieces.owners_text(project, group.others(param)) if group else ""

    pieces_ui.link_join(ui, joins[0][1])
    choose(ui, "Tone B", "Tone D", "Tone E")
    assert ui.status_message == "Tone A: its join at 0:02.000 linked with Tone B, Tone D, Tone E"
    assert [names(i) for i in (0, 2)] == ["Tone B, Tone D, Tone E", ""]
    assert len(project.links) == 4
    pieces_ui.link_join(ui, joins[0][1])
    assert choose(ui, "Tone B", "Tone C") == ["[x] Tone B", "[ ] Tone C", "[x] Tone D", "[x] Tone E"]
    assert ui.status_message == ("Tone A: its join at 0:02.000 linked with Tone D, Tone E, Tone C; "
                                 "no longer with Tone B")
    manager.process_key('c-z')
    assert names(0) == "Tone B, Tone D, Tone E"
    manager.process_key('c-z')
    assert not project.links
    # Two pairs: the first ticked brings the other of its own along, the
    # second is refused (two groups are never merged)
    joins = [pieces.pieces(project, t, resolve) for t in project.tracks if pieces.is_pieced(t)]
    pieces_ui.link_join(ui, joins[1][1])
    choose(ui, "Tone C")
    pieces_ui.link_join(ui, joins[3][1])
    choose(ui, "Tone E")
    pieces_ui.link_join(ui, joins[0][1])
    choose(ui, "Tone D", "Tone B")
    assert ui.status_message == ("Tone A: its join at 0:02.000 linked with Tone B, Tone C; "
                                 "not with Tone D, linked with others already")
    assert names(3) == "Tone E"


def test_a_list_with_boxes(ui):
    """Space ticks, * all those listed, typing filters and keeps the ticks,
    Enter applies only once something changed and out of the filter"""
    from mixlab.widgets.selector import choose_several
    manager, done = ui.mode_manager, []
    rows = [(n, None) for n in ("Kick", "Snare", "Overhead hi-hat side", "Overhead ride side")]

    def keys(*pressed):
        for key in pressed:
            manager.process_key(key)
        screen = manager.get_current_mode()
        return "".join("x" if row[1] in screen.ticked else "." for row in screen.get_items_func(""))

    choose_several(ui, "Link with", rows, {1}, done.append, "Unchanged")
    assert keys() == ".x.."
    assert keys('enter') == ".x.." and not done and "Nothing changed" in ui.status_message
    assert keys(' ') == "xx.." and ui.status_message == "Kick: ticked, 2 in all; Enter applies"
    # A filter of two words; Enter: the only one found ticked, the list whole
    assert keys(*"side ride", 'enter') == "xx.x" and not done
    screen = manager.get_current_mode()
    assert (screen.focus, screen.selected_index, len(screen.filtered_items)) == ("list", 3, 4)
    assert keys(*"over", '*') == "xxxx" and len(screen.filtered_items) == 2
    assert keys('*') == "xx.."
    assert keys(*"zzz", 'enter') == "xx.." and "Nothing in the list matches" in ui.status_message
    for _ in range(3):
        keys('backspace')
    assert keys('down') == "xx.."
    manager.process_key('enter')
    assert done == [{0, 1}]
    choose_several(ui, "Link with", rows, (), done.append, "Unchanged")
    # (from the last row, a filter: the first one found)
    assert keys('down', 'down', 'down', *"over", 'enter', ' ') == "..x."
    assert keys('backspace', *['backspace'] * 3) == "..x." and not manager.get_current_mode().text_input.text
    assert keys(' ') == "...."
    assert keys('up', 'up', ' ') == "x..."
    manager.process_key('escape')
    assert len(done) == 1 and ui.status_message == "Unchanged"


def test_what_a_row_stands_for_is_not_typed(ui):
    """Only a row's text is searched, not the value behind it"""
    from mixlab.widgets.selector import choose as choose_from
    chosen = []
    choose_from(ui, "Where", [("A stem box", 1), ("A file (stem)", "stem")], chosen.append, "No")
    for key in (*"stem", 'enter'):
        ui.mode_manager.process_key(key)
    assert not chosen
    for key in ('down', 'enter'):
        ui.mode_manager.process_key(key)
    assert chosen


def test_a_join_linked_with_none_or_with_the_lengths_linked_already(ui):
    pairs = two_joins(ui)
    (a, b), (c, d) = pairs
    pieces_ui.link_join(ui, a)
    assert ui.status_message == "Tone A 1: no piece before it to have a join with"
    pieces_ui.link_fades(ui, ui.project.folded_into(d))
    pieces_ui.link_join(ui, b)
    choose(ui, "Tone B")
    assert ui.status_message == ("Tone A: its join at 0:02.000 linked with Tone B; not the "
                                 "fades' lengths, linked by :link-fades")
    assert len(ui.project.links) == 3
    # Elsewhere on the other track: not the same join
    pieces_ui.link_join(ui, b)
    choose(ui, "Tone B")
    pieces.shift(d, 0.5)
    pieces_ui.link_join(ui, b)
    assert ui.status_message == "No other track has a join like this one at 0:02.000"


def test_fades_linked_with_other_tracks_are_said_left_out(ui):
    (a, b), _ = two_joins(ui)
    tone = ui.project.folded_into(b)
    pieces_ui.link_join(ui, b)
    choose(ui, "Tone B")
    pieces_ui.link_fades(ui, tone)
    assert ui.status_message == "Tone A: 1 fade left out, linked with others already"
    at(ui, 4.0)
    pieces_ui.split_here(ui, tone)
    pieces_ui.link_fades(ui, tone)
    assert ui.status_message == ("Tone A: 2 fades linked, 10 ms each; "
                                 "1 fade left out, linked with others already")


def test_a_track_of_pieces_is_not_linked_with_its_own(ui):
    """:link-track lists the tracks, not their pieces, and * leaves the
    master mix alone"""
    from mixlab.link_ui import link_track
    (_, b), _ = two_joins(ui)
    link_track(ui, ui.project.folded_into(b))
    mode = ui.mode_manager.current_mode
    ui.mode_manager.process_key('*')
    assert [mode._row_text(*row) for row in mode.filtered_items] == ["[ ] Master", "[x] Tone B"]
    ui.mode_manager.process_key('escape')


def test_a_half_linked_join_is_not_ticked(ui):
    """One side only: ticked, the other side is linked too"""
    from mixlab import links
    pairs = two_joins(ui)
    (a, b), (c, d) = pairs
    here, there = pieces.join_values(a, b), pieces.join_values(c, d)
    for k in (0, 1):
        links.link(ui.project, here[k], there[k], 1.0, 0.0, True)
    pieces_ui.link_join(ui, b)
    assert choose(ui, "Tone B") == ["[ ] Tone B"]
    assert len(ui.project.links) == 4
    pieces_ui.tune_join(ui, b)
    ui.mode_manager.process_key('pagedown')
    ui.mode_manager.process_key('enter')
    assert cuts(ui, pairs) == [2.1] * 4


def test_a_track_deleted_under_the_list(ui):
    from mixlab.link_ui import link_track
    (a, b), (c, d) = two_joins(ui)
    first, second = ui.project.folded_into(b), ui.project.folded_into(d)
    pieces_ui.link_join(ui, b)
    ui.mode_manager.process_key(' ')
    for track in (c, d, second):
        ui.project.remove_track(track)
    ui.mode_manager.process_key('enter')
    assert ui.status_message == "Tone A: its join at 0:02.000 not with Tone B, gone"
    link_track(ui, first)
    ui.mode_manager.process_key(' ')
    ui.project.remove_track(first)
    ui.mode_manager.process_key('enter')
    assert ui.status_message == "Tone A is gone"
    assert not ui.project.links


def test_a_join_tuned_there_and_back_is_put_back_whole(ui):
    """ESC with the join where it was: a fade switched on on the way is
    bypassed again"""
    (a, b), _ = two_joins(ui)
    pieces.fade(a, FADE_OUT).enabled = False
    ui.controller.reload_tracks()
    before = ui.project.to_data()
    pieces_ui.tune_join(ui, b)
    for key in ('delete', 'insert', 'escape'):
        ui.mode_manager.process_key(key)
    assert ui.status_message.endswith("unchanged")
    assert ui.project.to_data() == before


def test_a_linked_piece_is_not_moved_to_nothing(ui):
    """The other track's piece is short: a trim is refused, and the join
    tuned stops before its end"""
    pairs = two_joins(ui)
    (a, b), (c, d) = pairs
    pieces_ui.link_join(ui, b)
    choose(ui, "Tone B")
    at(ui, 2.25)
    pieces_ui.split_here(ui, ui.project.folded_into(d))
    before = cuts(ui, pairs)
    at(ui, 4.0)
    pieces_ui.trim_here(ui, b, end=False)
    assert "Nothing would be left of Tone B 2" in ui.status_message
    assert cuts(ui, pairs) == before
    pieces_ui.tune_join(ui, b)
    for _ in range(4):
        ui.mode_manager.process_key('pagedown')
    assert ui.status_message == "No further: nothing would be left of Tone B 2"
    ui.mode_manager.process_key('enter')
    assert cuts(ui, pairs) == [2.2] * 4
    # (backward, and on its own track too)
    pieces_ui.tune_join(ui, b)
    for _ in range(25):
        ui.mode_manager.process_key('pageup')
    ui.mode_manager.process_key('enter')
    assert cuts(ui, pairs) == [0.1] * 4


@pytest.mark.parametrize("first", ["fades", "join"])
def test_joins_of_two_lengths_linked_still_meet(ui, first):
    """The lengths of each track its own (:link-fades): the middles of the
    fades are what moves together, whatever length is changed"""
    from mixlab import links
    from mixlab.fades import LENGTH
    from mixlab.project import Project
    pairs = two_joins(ui)
    (a, b), (c, d) = pairs

    def length(piece, value):
        fade = pieces.fade(piece, FADE_IN)
        fade.get_parameter(LENGTH)._base_value = value
        ui.param_service.refresh(piece, fade, fade.get_parameter(LENGTH))
    pieces_ui.link_fades(ui, ui.project.folded_into(d))
    pieces_ui.link_fades(ui, ui.project.folded_into(b))
    if first == "fades":
        length(d, 200.0)
    pieces_ui.link_join(ui, b)
    choose(ui, "Tone B")
    assert cuts(ui, pairs) == [2.0] * 4
    length(d, 300.0)
    length(b, 80.0)
    assert cuts(ui, pairs) == [2.0] * 4
    pieces_ui.tune_join(ui, d)
    ui.mode_manager.process_key('pagedown')
    ui.mode_manager.process_key('enter')
    assert cuts(ui, pairs) == [2.1] * 4
    for group in ui.project.links:
        assert all(links.signature(ui.project, m) == m.seen for m in group.members)
    again = Project.from_data(ui.project.to_data(), ui.project.filepath)
    assert [pieces.span(t, ui.controller._resolve_file) for t in again.file_tracks] == \
        [pytest.approx(pieces.span(t, ui.controller._resolve_file)) for t in ui.project.file_tracks]
    # The same length for both: a plain link again
    length(d, 80.0)
    assert all(m.b == 0.0 for g in ui.project.links for m in g.members)


def test_a_linked_join_whose_pieces_move_alone_is_linked_no_more(ui):
    """One track's pieces moved: its fades would be given the times of the
    others', whose sound did not move"""
    project, resolve = ui.project, ui.controller._resolve_file
    pairs = two_joins(ui)
    pieces_ui.link_join(ui, pairs[0][1])
    choose(ui, "Tone B")
    # A cut elsewhere: the join still linked, with the piece ending there
    at(ui, 1.0)
    pieces_ui.split_here(ui, ui.project.folded_into(pairs[1][0]))
    assert "no longer" not in ui.status_message
    tones = [project.folded_into(p) for _, p in pairs]
    b1, b2, b3 = pieces.pieces(project, tones[1], resolve)
    pieces_ui.tune_join(ui, pairs[0][1])
    ui.mode_manager.process_key('end')
    ui.mode_manager.process_key('enter')
    assert pieces.span(b2, resolve)[1] == pytest.approx(2.01)
    # Its first piece taken out, the others earlier
    pieces_ui.remove_piece(ui, b1, close_gap=True)
    assert ui.status_message.endswith("; no longer linked: Tone B")
    assert cuts(ui, [pairs[0]]) == [2.01] * 2
    assert pieces.span(b3, resolve)[0] == pytest.approx(1.01)
    assert all(m.param.name == "length-ms" for g in project.links for m in g.members)


@pytest.mark.parametrize("change", ["removed", "spliced", "moved", "comped"])
def test_a_linked_join_leaves_whole(ui, change):
    """One side of it changed on one track: the other side, and the
    lengths, are linked no more either; :tune-join then moves that track
    only"""
    from mixlab.fades import LENGTH
    project, resolve, key = ui.project, ui.controller._resolve_file, ui.mode_manager.process_key
    pairs = two_joins(ui)
    (a, b), (c, d) = pairs
    tone = project.folded_into(b)
    pieces_ui.link_join(ui, b)
    choose(ui, "Tone B")
    fade_in = pieces.fade(b, FADE_IN)
    fade_in.get_parameter(LENGTH)._base_value = 40.0
    ui.param_service.refresh(b, fade_in, fade_in.get_parameter(LENGTH))
    if change == "removed":
        at(ui, 3.0)
        pieces_ui.split_here(ui, tone)
        assert "no longer" not in ui.status_message
        pieces_ui.remove_piece(ui, b, close_gap=True)
    elif change == "spliced":
        pieces.splice(project, tone, 2.0, 3.0, resolve)
        pieces_ui._done(ui, "Spliced")
    elif change == "moved":
        at(ui, 3.0)
        pieces_ui.place_here(ui, b, copy=False)
    else:
        from mixlab.modes.takes import TakesMode
        ui.controller.reload_tracks()
        project.tracks[-1].mute = False
        mode = TakesMode(ui, tone, 2.0, 3.0)
        mode.piece = pieces.comp(project, tone, 2.0, 3.0, "b.wav", 0.0, resolve)
        mode.playing_idx = mode.selected_idx = 0
        from mixlab.modes.takes import Sound
        mode.sounds = [Sound("B", "b.wav", 0.0)]
        ui.mode_manager.push_mode(mode)
        mode._enter()
    assert "; no longer linked: " in ui.status_message
    assert not project.links
    other = cuts(ui, [(c, d)])
    first, second = pieces.pieces(project, tone, resolve)[:2]
    pieces_ui.tune_join(ui, second)
    if change != "moved":
        key('pagedown')
        key('enter')
        assert pieces.span(first, resolve)[1] == pytest.approx(2.1)
    assert cuts(ui, [(c, d)]) == other == [2.0, 2.0]


def test_the_show_cut_keeps_the_joins_linked(ui):
    project, resolve = ui.project, ui.controller._resolve_file
    pairs = two_joins(ui, 4.0)
    pieces_ui.link_join(ui, pairs[0][1])
    choose(ui, "Tone B")
    for marker in list(project.markers):
        if marker.number:
            project.remove_marker(marker.number)
    ui.add_marker("From", 1.0)
    ui.add_marker("To", 2.0)
    at(ui, 1.0)
    pieces_ui.cut_show(ui)
    enter(ui)
    assert "no longer" not in ui.status_message and len(project.links) == 4
    ends = [pieces.span(after, resolve)[0] for _, after in pairs]
    pieces_ui.tune_join(ui, pairs[1][1])
    ui.mode_manager.process_key('pagedown')
    ui.mode_manager.process_key('enter')
    assert [pieces.span(after, resolve)[0] for _, after in pairs] == \
        [pytest.approx(e + 0.1) for e in ends]


def test_a_cut_where_one_is_already_makes_no_empty_piece(ui):
    from helpers import details
    project, manager, resolve = ui.project, ui.mode_manager, ui.controller._resolve_file
    details(ui, 0)
    at(ui, 2.0)
    manager.process_key('x')
    # (the tracks given again: the position said at once still 2 s, not
    # the new mixer's 0 before its first seek lands)
    assert ui.controller.current_position == pytest.approx(2.0, abs=1e-3)
    manager.process_key('x')
    assert ui.status_message == "Tone A: cut at 0:02.000 already"
    tone = next(t for t in project.tracks if t.name == "Tone A")
    assert len(pieces.pieces(project, tone, resolve)) == 2


def bursts(ui, project_dir):
    """Both tracks: a burst of noise every half second, each track's own,
    louder at every beat (a song's beats, which a join is fitted on, and
    which tell where a passage comes from), 6 s"""
    rng = np.random.default_rng(7)
    for track, name in zip(ui.project.tracks[:2], ("beat-a.wav", "beat-b.wav")):
        burst = rng.standard_normal(int(0.03 * SR)) * np.exp(-np.arange(int(0.03 * SR)) / 200)
        x = np.zeros(6 * SR)
        for k in range(12):
            x[k * SR // 2:k * SR // 2 + len(burst)] += (0.05 + 0.02 * k) * burst
        sf.write(project_dir / name, x, SR, subtype="PCM_24")
        track.file = name
    # (the markers, and the automation on them, gone: heard so too)
    for marker in list(ui.project.markers):
        if marker.number:
            ui.param_service.refresh_automations(ui.project.remove_marker(marker.number))
    ui.controller.reload_tracks()
    ui.history.note(ui.project)       # (undo comes back here, not before)


def test_a_cut_of_the_show_is_fitted_on_the_beat(ui, project_dir):
    """The second marker 7 ms late: :cut-show joins the bursts anyway,
    what follows slid 7 ms later in every track alike (the muted one
    too); :tune-show-join slides it by ear, a searches again"""
    from mixlab.pieces_ui import cut_show, tune_show_join
    bursts(ui, project_dir)
    project, resolve = ui.project, ui.controller._resolve_file
    ui.add_marker("Verse", 1.0)
    ui.add_marker("Chorus", 3.007)
    at(ui, 1.0)
    cut_show(ui)
    enter(ui)
    assert ui.status_message.endswith("the join fitted: what follows 7.0 ms later")
    buses = [t for t in project.tracks if pieces.is_pieced(t)]
    assert len(buses) == 2
    for track in buses:
        after = pieces.pieces(project, track, resolve)[1]
        assert after.offset == pytest.approx(-2.0, abs=2 / SR)
    # By ear: Delete slides 1 ms later, both tracks; a fits it back; ESC
    tune_show_join(ui)
    manager = ui.mode_manager
    manager.process_key('delete')
    assert ui.status_message == "What follows the join: 1.0 ms later"
    offsets = [pieces.pieces(project, t, resolve)[1].offset for t in buses]
    assert offsets == pytest.approx([-1.999, -1.999], abs=2 / SR)
    manager.process_key('a')
    assert pieces.pieces(project, buses[1], resolve)[1].offset == \
        pytest.approx(-2.0, abs=2 / SR)
    manager.process_key('delete')
    manager.process_key('escape')
    assert ui.status_message == "The join put back as it was"
    assert pieces.pieces(project, buses[1], resolve)[1].offset == \
        pytest.approx(-2.0, abs=2 / SR)


def test_a_passage_of_the_show_played_again(ui, project_dir):
    """:copy-show from Chorus to Out, to Out (the default): the chorus
    twice, Out later by its length, a "Chorus copy" marker where the copy
    starts; nothing to fit on a passage cut on the beat"""
    from mixlab.pieces_ui import copy_show
    bursts(ui, project_dir)
    project = ui.project
    ui.add_marker("Chorus", 1.0)
    out = ui.add_marker("Out", 2.0)
    at(ui, 1.0)
    manager = ui.mode_manager
    copy_show(ui)
    enter(ui, 3)
    assert ui.status_message == ("The show: 0:01.000 to 0:02.000 played again at 0:02.000, "
                                 "what follows 1.000 s later")
    assert out.time == pytest.approx(3.0)
    copy = next(m for m in project.markers if m.name == "Chorus copy")
    assert copy.time == pytest.approx(2.0)
    before = export(ui.controller, project_dir / "twice.wav")

    def part(x, t, seconds=0.9):
        return x[int(round(t * SR)):int(round(t * SR)) + int(seconds * SR)]
    # The second chorus is the first again
    assert np.max(np.abs(part(before, 1.05) - part(before, 2.05))) < 1e-3
    assert np.max(np.abs(part(before, 1.05))) > 0.01
    # Undone: what followed was a second earlier, and the copy not there
    manager.process_key('c-z')
    plain = export(ui.controller, project_dir / "once.wav")
    assert np.max(np.abs(part(before, 3.05, 2.9) - part(plain, 2.05, 2.9))) < 1e-3
    assert np.max(np.abs(part(before, 2.05) - part(plain, 2.05))) > 0.01


def test_a_take_inserted_and_trimmed(ui, project_dir):
    """:insert on Tone A at 2 s, Tone B's file chosen (a sentence read
    again elsewhere): it plays from 2 s for its length, what followed
    later by as much; its silence then cut away as any piece's"""
    from helpers import details
    from mixlab.pieces_ui import insert_here
    project, manager, resolve = ui.project, ui.mode_manager, ui.controller._resolve_file
    # (the take: a second of 660 Hz after half a second of silence)
    t = np.arange(int(1.5 * SR)) / SR
    take = np.where(t >= 0.5, 0.25 * np.sin(2 * np.pi * 660 * t), 0.0)
    sf.write(project_dir / "again.wav", take, SR, subtype="PCM_24")
    project.tracks[1].file = "again.wav"
    project.tracks[1].offset = 9.0
    ui.controller.reload_tracks()
    ui.history.note(project)
    details(ui, 0)
    at(ui, 2.0)
    insert_here(ui, project.tracks[0])
    for key in "tone b":
        manager.process_key(key)
    manager.process_key('enter')
    assert ui.status_message == ("Tone A: again.wav inserted at 0:02.000, what follows "
                                 "1.500 s later")
    tone = next(t for t in project.tracks if t.name == "Tone A")
    spans = [(pieces.span(p, resolve), p.file) for p in pieces.pieces(project, tone, resolve)]
    # (flat: pytest.approx takes no tuples in a list since pytest 9)
    assert [t for s, f in spans for t in s] == pytest.approx([0.0, 2.0, 2.0, 3.5, 3.5, 7.5])
    assert [f for s, f in spans] == ["a.wav", "again.wav", "a.wav"]
    # Its silence cut away: x at 2.5 s, then d d on the silent piece
    at(ui, 2.5)
    manager.process_key('x')
    from helpers import shown
    from mixlab.modes.piece_list import PieceListMode
    listed = PieceListMode(ui, tone)
    manager.push_mode(listed)
    at(ui, 2.2)
    lines, cursor = shown(listed)
    assert lines[cursor].split()[4:6] == ["0:02.000", "0:02.500"]
    manager.process_key('d')
    manager.process_key('d')
    spans = [pieces.span(p, resolve) for p in pieces.pieces(project, tone, resolve)]
    assert [t for s in spans for t in s] == pytest.approx([0.0, 2.0, 2.0, 3.0, 3.0, 7.0])
    # (the take's own track muted, as the tests' Tone B: unheard)
    x = export(ui.controller, project_dir / "inserted.wav")
    assert dominant(x, 2.1, 2.9) == pytest.approx(660, abs=5)
    assert dominant(x, 3.1, 3.9) == pytest.approx(440, abs=5)


def test_every_use_of_a_scene_comped(ui, project_dir):
    """:comp-scene on Tone A, scene Talk (used 1-2 s and 3-4 s), Tone B's
    file: both talks play b.wav, the rest a.wav, at their own times"""
    from helpers import details
    from mixlab.pieces_ui import comp_scene
    from mixlab.layers import Scene, Stretch
    project, manager, resolve = ui.project, ui.mode_manager, ui.controller._resolve_file
    talk = Scene("Talk")
    project.scenes.append(talk)
    for a, b in ((1.0, 2.0), (3.0, 4.0)):
        project.stretches.append(Stretch(ui.add_marker("Talk", a), ui.add_marker("Song", b), talk))
    ui.history.note(project)
    details(ui, 0)
    comp_scene(ui, project.tracks[0])
    assert manager.get_current_mode().get_items_func("")[0][0] == "Talk (2 uses)"
    manager.process_key('down')
    manager.process_key('enter')
    for key in "tone b":
        manager.process_key(key)
    manager.process_key('enter')
    assert ui.status_message == "Tone A: 2 passages of Talk from b.wav"
    tone = next(t for t in project.tracks if t.name == "Tone A")
    found = [(pieces.span(p, resolve), p.file) for p in pieces.pieces(project, tone, resolve)]
    assert [f for s, f in found] == ["a.wav", "b.wav", "a.wav", "b.wav", "a.wav"]
    assert [s for s, f in found][1] == pytest.approx((1.0, 2.0))
    assert [s for s, f in found][3] == pytest.approx((3.0, 4.0))


def test_another_file_from_the_folder_of_the_recording(ui, project_dir, monkeypatch):
    """"Another file..." opens where the recording heard there is: :comp,
    :comp-scene and :insert-take, on a file track and on its pieces; the
    project's folder if that one is gone"""
    import shutil
    from helpers import details
    from mixlab import file_utils
    from mixlab.layers import Scene, Stretch
    from mixlab.pieces_ui import comp_here, comp_scene, insert_here, recording_folder
    project, manager, ctl = ui.project, ui.mode_manager, ui.controller
    for name in ("audio", "takes"):
        (project_dir / name).mkdir()
        shutil.copy(project_dir / "a.wav", project_dir / name / "a.wav")
    opened = []
    monkeypatch.setattr(file_utils, "select_file_interactive",
                        lambda **kw: opened.append(kw["initial_dir"]))
    tone = project.tracks[0]
    tone.file = "audio/a.wav"
    ctl.reload_tracks()
    talk = Scene("Talk")
    project.scenes.append(talk)
    project.stretches.append(Stretch(ui.add_marker("Talk", 3.0), ui.add_marker("Song", 4.0), talk))
    ui.history.note(project)
    details(ui, 0)

    def folders():
        opened.clear()
        at(ui, 3.5)
        comp_here(ui, tone)
        enter(ui)
        takes = manager.get_current_mode()
        # (another take heard meanwhile: still the folder of what was there)
        takes._select(next(i for i, s in enumerate(takes.sounds) if s.file == "b.wav"))
        takes._browse()
        manager.process_key('escape')
        for command in (comp_scene, insert_here):
            command(ui, tone)
            if command is comp_scene:
                manager.process_key('down')
                manager.process_key('enter')
            for key in "another":
                manager.process_key(key)
            manager.process_key('enter')
        return [Path(f).name for f in opened]

    assert folders() == ["audio"] * 3
    # In pieces: the one that plays there
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, ctl._resolve_file)
    second.file = "takes/a.wav"
    ctl.reload_tracks()
    ui.history.note(project)
    assert folders() == ["takes"] * 3
    assert recording_folder(ui, tone, 1.0) == str(project_dir / "audio")
    assert recording_folder(ui, tone, 100.0) == str(project_dir / "audio")
    first.file = "gone/a.wav"
    assert recording_folder(ui, tone, 1.0) == str(project_dir)


def test_a_track_made_of_pieces_keeps_its_chain_order_when_saved(engine, project_dir):
    """Its volume heads its chain, before a compressor, as it did before
    the cut: saved and loaded again, still (a bus's volume would end it,
    after the compressor, and change the sound)"""
    from mixlab.project import Project
    project, ctl = engine
    tone = project.tracks[0]
    order = [e.effect_id for e in tone.effects]
    assert order[0] == "gain"
    pieces.make_pieced(project, tone)
    pieces.split(project, tone, 2.0, ctl._resolve_file)
    project.save(project_dir / "cut.mixlab")
    again = Project.load(project_dir / "cut.mixlab")
    bus = next(t for t in again.tracks if t.track_id == tone.track_id)
    assert bus.pieced and [e.effect_id for e in bus.effects] == order
    assert bus.volume_effect is bus.effects[0]


def test_a_pieces_screen_says_what_it_plays_of_its_file(engine):
    """Under the file (6 s): from its fade-in's start to its fade-out's
    end; to the file's own start or end without a fade"""
    from types import SimpleNamespace
    from mixlab.modes.track import TrackDetails
    project, ctl = engine
    tone = project.tracks[0]
    screen = SimpleNamespace(interface=SimpleNamespace(project=project, controller=ctl))
    plays = lambda track: TrackDetails._plays_text(screen, track)
    assert plays(tone) == ""                    # (a plain track)
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, ctl._resolve_file, length_ms=100)
    assert plays(first) == "0:00.000 to 0:02.050 (0:02.050 of the file)"
    assert plays(second) == "0:01.950 to 0:06.000 (0:04.050 of the file)"
    pieces.shift(second, 1.0)                   # (times in the project)
    assert plays(second) == "0:02.950 to 0:07.000 (0:04.050 of the file)"
    pieces.shift(second, 9.0)
    second.offset = 0.0                         # (its fades past its file's end)
    assert plays(second) == "nothing of the file"


def one_piece(project, ctl):
    """Tone A made of one piece, 0 to 2 s: (the track, the piece)"""
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    piece, rest = pieces.split(project, tone, 2.0, ctl._resolve_file)
    pieces.remove(project, tone, rest, ctl._resolve_file, close_gap=False)
    return tone, piece


def lowpass(track, cutoff: float, name: str):
    from mixlab.effects import get_catalog
    from mixlab.project import Effect
    effect = Effect("lowpass", name)
    for p in get_catalog().get("lowpass").params:
        effect.add_parameter(p.name, p.default)
    effect.parameters[0]._base_value = cutoff
    effect.ensure_on()
    track.effects.append(effect)
    return effect


def test_a_plain_track_again_keeps_the_pieces_effects_and_volume(engine, project_dir):
    """The effects, ahead of the track's own, their automation, scene
    values and links with them; the volumes added: the same sound"""
    from mixlab import links
    from mixlab.layers import Scene
    from mixlab.project import Automation, Project
    project, ctl = engine
    tone, piece = one_piece(project, ctl)
    own = [e for e in tone.effects if not e.is_builtin]
    effect = lowpass(piece, 300.0, "Phone")
    cutoff = effect.parameters[0]
    piece.volume_effect.parameters[0]._base_value = -4.0
    volume = tone.volume_effect.parameters[0]
    for auto in list(volume.automations):       # (its own: see the next test)
        auto.remove()
    volume.envelope, volume._base_value = None, -2.0
    marker = project.add_marker("Later", 1.0)
    auto = Automation(marker, piece, effect, cutoff, 900.0)
    marker.automations.append(auto)
    cutoff.automations.append(auto)
    scene = Scene("Dark")
    project.scenes.append(scene)
    scene.set_value(piece, effect, cutoff, 200.0)
    other = lowpass(project.tracks[-1], 300.0, "Other")
    links.link(project, (piece, effect, cutoff),
               (project.tracks[-1], other, other.parameters[0]), 1.0, 0.0, True)
    ctl.load_project(project)
    before = export(ctl, project_dir / "before.wav")

    assert pieces.unpiece(project, tone, ctl._resolve_file)
    ctl.load_project(project)
    after = export(ctl, project_dir / "after.wav")
    n = min(len(before), len(after), 3 * SR)
    assert level(before, 0.2, 0.9) > 1e-3
    assert np.abs(before[:n] - after[:n]).max() < 1e-4
    assert tone.volume_effect.parameters[0]._base_value == -6.0
    assert [e.effect_id for e in tone.effects[:4]] == ["gain", "pan", FADE_OUT, "lowpass"]
    assert tone.effects[3] is effect and tone.effects[4:] == own
    assert auto.track is tone and scene.own_value(cutoff).track is tone
    assert links.group_of(project, cutoff).member(cutoff).track is tone
    # Saved and loaded: all of it still there
    project.save(project_dir / "plain.mixlab")
    loaded = Project.load(project_dir / "plain.mixlab")
    again = loaded.get_track_by_id(tone.track_id)
    assert [e.effect_id for e in again.effects] == [e.effect_id for e in tone.effects]
    assert again.effects[3].parameters[0].automations[0].value == 900.0
    assert loaded.scenes[-1].own_value(again.effects[3].parameters[0]).value == 200.0


def test_a_pieces_volume_is_kept_as_an_effect_beside_an_automated_one(engine):
    """The track's volume automated: one number cannot be added to it"""
    project, ctl = engine
    tone, piece = one_piece(project, ctl)
    volume, own = piece.volume_effect, tone.volume_effect
    assert own.parameters[0].automations
    base = own.parameters[0]._base_value
    volume.parameters[0]._base_value = -4.0
    assert pieces.unpiece(project, tone, ctl._resolve_file)
    assert tone.volume_effect is own and own.parameters[0]._base_value == base
    assert tone.effects[2] is volume and volume.parameters[0]._base_value == -4.0


def test_a_pieces_automated_volume_is_kept_as_an_effect(engine):
    from mixlab.project import Automation
    project, ctl = engine
    tone, piece = one_piece(project, ctl)
    volume = piece.volume_effect
    auto = Automation(project.markers[0], piece, volume, volume.parameters[0], -9.0)
    project.markers[0].automations.append(auto)
    volume.parameters[0].automations.append(auto)
    piece.mute = True
    own = tone.volume_effect
    assert pieces.unpiece(project, tone, ctl._resolve_file)
    assert tone.volume_effect is own and tone.effects[2] is volume and tone.mute
    assert not volume.is_builtin and volume.name == "Piece volume" and auto.track is tone
    assert volume.parameters[0].automations == [auto]


def test_a_plain_track_again_refused_loses_nothing(engine):
    project, ctl = engine
    tone, piece = one_piece(project, ctl)
    refusal = lambda: pieces.unpiece_refusal(project, tone, ctl._resolve_file)
    pan = piece.pan_effect.parameters[0]
    pan._base_value = 30.0
    assert "pan of its own" in refusal()
    assert not pieces.unpiece(project, tone, ctl._resolve_file)
    assert tone.pieced and piece in project.tracks
    pan._base_value = 50.0
    assert refusal() == ""
    # Something else going to it: not left without its destination
    from mixlab.project import Track
    bus = Track("Echo", None)
    bus.bus = True
    bus.ensure_builtin_effects()
    project.add_track(bus)
    project.set_output(bus, tone)
    assert refusal().startswith("Echo goes to it too")
    assert not pieces.unpiece(project, tone, ctl._resolve_file)


def effect_of(kind: str, **values):
    from mixlab.effects import get_catalog
    from mixlab.project import Effect
    effect = Effect(kind, kind)
    for p in get_catalog().get(kind).params:
        effect.add_parameter(p.name, values.get(p.name.replace("-", "_"), p.default))
    effect.ensure_on()
    return effect


def trimmed(project, start=2.0, end=4.0):
    """Tone A (6 s), an ordinary track, with a fade-in and a fade-out"""
    tone = project.tracks[0]
    for auto in [a for e in tone.effects for p in e.parameters for a in list(p.automations)]:
        auto.parameter.envelope = None
        auto.remove()
    pieces.set_cut(tone, FADE_IN, start)
    pieces.set_cut(tone, FADE_OUT, end)
    return tone


def exported_with_and_without(ctl, project_dir, monkeypatch):
    """The export as it is, and with every file read whole"""
    ctl.reload_tracks()
    with_it = export(ctl, project_dir / "with.wav")
    with monkeypatch.context() as m:
        m.setattr(pieces, "window", lambda track: None)
        ctl.reload_tracks()
        assert not ctl._given_windows
        without = export(ctl, project_dir / "without.wav")
    ctl.reload_tracks()
    return with_it, without


def test_an_ordinary_tracks_file_is_read_only_between_its_fades(engine, project_dir, monkeypatch):
    """As a piece's, the same sound; its length still its file's, that of
    the project too"""
    project, ctl = engine
    length = ctl.get_length()
    tone = trimmed(project)
    ctl.reload_tracks()
    assert ctl._given_windows[id(tone)] is not None and ctl.get_length() == length
    x, whole = exported_with_and_without(ctl, project_dir, monkeypatch)
    assert len(x) == len(whole) and np.array_equal(x, whole)
    assert level(x, 2.2, 3.8) > 0.02 and level(x, 0.2, 1.9) < 1e-6 and level(x, 4.2, 5.5) < 1e-6
    # An effect after the fades: given alone, the window the same; the
    # fade-out bypassed: heard to the file's end
    given = []
    reload = ctl.reload_tracks
    monkeypatch.setattr(ctl, "reload_tracks", lambda: (given.append(1), reload()))
    tone.effects.append(effect_of("lowpass"))
    ctl.rebuild_track(tone)
    assert not given
    ctl.toggle_effect(tone, pieces.fade(tone, FADE_OUT))
    assert given
    assert level(export(ctl, project_dir / "on.wav"), 4.2, 5.5) > 0.02
    # The last fade taken out: all of it
    for kind in (FADE_IN, FADE_OUT):
        tone.effects.remove(pieces.fade(tone, kind))
    ctl.rebuild_track(tone)
    assert id(tone) not in ctl._given_windows
    assert level(export(ctl, project_dir / "all.wav"), 0.2, 1.5) > 0.02


def test_what_comes_before_a_fade_still_gets_its_sound(engine, project_dir, monkeypatch):
    """A delay before the fade-in: what it got before is heard after it;
    a send before the fades: what they silence goes to its bus"""
    from mixlab.project import Track
    project, ctl = engine
    tone = trimmed(project)
    delay = effect_of("time-delay", delay_ms=1800.0)
    tone.effects.insert(2, delay)
    assert pieces.window(tone)[0] == 0.0 and pieces.window(tone)[1] == pytest.approx(5.005)
    x, whole = exported_with_and_without(ctl, project_dir, monkeypatch)
    assert np.array_equal(x, whole) and level(x, 2.2, 2.6) > 0.02
    # Bypassed, the fade-in counts; back on, not any more
    ctl.toggle_effect(tone, delay)
    ctl.reload_tracks()
    assert ctl._given_windows[id(tone)][0] > 0
    ctl.toggle_effect(tone, delay)
    assert ctl._given_windows[id(tone)][0] == 0
    tone.effects.remove(delay)
    bus = Track("Echo", None)
    bus.bus = True
    bus.ensure_builtin_effects()
    project.add_track(bus)
    from mixlab.project import Effect
    send = Effect("send", "Send")
    send.add_parameter("level-db", 0.0)
    tone.effects.insert(2, send)
    project.set_send(tone, send, bus)
    assert project.send_target(send) is bus
    assert pieces.window(tone) is None
    x, whole = exported_with_and_without(ctl, project_dir, monkeypatch)
    assert np.array_equal(x, whole) and level(x, 0.2, 1.8) > 0.02
    # (after the fades: what they leave)
    tone.effects.remove(send)
    tone.effects.append(send)
    assert pieces.window(tone) is not None


def test_a_probed_track_is_read_whole(engine, monkeypatch):
    """At any point of its chain, the tracks given again once; not at its
    output, the same sound"""
    project, ctl = engine
    tone = trimmed(project)
    ctl.reload_tracks()
    given = []
    reload = ctl.reload_tracks
    monkeypatch.setattr(ctl, "reload_tracks", lambda: (given.append(1), reload()))
    ctl.set_probe(tone, len(tone.effects))
    assert not given and id(tone) in ctl._given_windows
    for fx in list(range(len(tone.effects))) + [len(tone.effects), 0]:
        ctl.set_probe(tone, fx)
        assert len(given) == 1 and id(tone) not in ctl._given_windows
    ctl.set_probe(None)
    reload()
    assert id(tone) in ctl._given_windows


def test_a_piece_ends_the_project_whatever_is_read_of_it(engine):
    """Probed, or with a send before its fades (its file read whole):
    the project no longer than before"""
    from mixlab.project import Effect
    project, ctl = engine
    while len(project.tracks) > 1:
        project.remove_track(project.tracks[-1])
    tone, piece = one_piece(project, ctl)
    ctl.reload_tracks()
    length = ctl.get_length()
    assert length == pytest.approx(2.005 + pieces.WINDOW_MARGIN, abs=0.01)
    ctl.set_probe(piece, 0)
    assert id(piece) not in ctl._given_windows and ctl.get_length() == length
    ctl.set_probe(None)
    send = Effect("send", "Send")
    send.add_parameter("level-db", 0.0)
    piece.effects.insert(2, send)
    ctl.rebuild_track(piece)
    ctl.reload_tracks()
    assert id(piece) not in ctl._given_windows and ctl.get_length() == length


def automated(ui, marker, param, value, kind="step", ramp=0.0):
    from mixlab.project import Automation
    track = ui.project.tracks[0]
    auto = Automation(marker, track, track.volume_effect, param, value, kind)
    auto.ramp_duration = ramp
    marker.automations.append(auto)
    param.automations.append(auto)
    param.automations.sort(key=lambda a: (a.marker.time, a.marker.number))
    return auto


@pytest.fixture
def bare(ui):
    """Tone A's volume, and no marker but the start"""
    for marker in list(ui.project.markers):
        if marker.number:
            ui.param_service.refresh_automations(ui.project.remove_marker(marker.number))
    ui.history.note(ui.project)
    track = ui.project.tracks[0]
    return track, track.volume_effect, track.volume_effect.parameters[0]


def test_a_cut_with_markers_inside(ui, bare):
    """:cut-show over two markers: what they automate is still in force
    after the join, a stretch from inside starts there; undone at once"""
    from mixlab.layers import Stretch
    project, (track, gain, param) = ui.project, bare
    verse, a, b, chorus, coda = (ui.add_marker(n, t) for n, t in (
        ("Verse", 1.0), ("A", 1.5), ("B", 2.0), ("Chorus", 3.0), ("Coda", 4.0)))
    automated(ui, a, param, -10.0)
    automated(ui, b, param, -4.0)
    pan = track.pan_effect.parameters[0]
    inner = project.add_stretch(Stretch(b, coda))
    inner.set_value(track, track.pan_effect, pan, 20.0)
    ui.param_service.refresh_automations(project.everything_automated())
    ui.history.note(project)
    before = project.to_data()
    at(ui, 1.2)
    pieces_ui.cut_show(ui)
    mode = ui.mode_manager.current_mode
    assert "from" not in mode.title
    ui.mode_manager.process_key('enter')
    assert "from 0:01.000" in ui.mode_manager.current_mode.title
    for key in ('tab', 'tab', 'enter'):
        ui.mode_manager.process_key(key)
    assert "taken out of 2 tracks" in ui.status_message
    assert "2 markers there with it" in ui.status_message
    assert [(m.name, m.time) for m in project.markers] == [
        ("Start", 0.0), ("Verse", 1.0), ("Chorus", 1.0), ("Coda", pytest.approx(2.0))]
    assert [(x.value, x.marker) for x in param.automations] == [(-4.0, chorus)]
    assert inner.start is chorus and inner.end is coda
    assert ui.controller.current_position == pytest.approx(1.0)     # (at the join)
    ui.after_key()
    ui.mode_manager.process_key('c-z')
    assert project.to_data() == before


def test_a_cut_at_two_times_makes_a_marker_at_the_join(ui, bare):
    project, (_, _, param) = ui.project, bare
    automated(ui, ui.add_marker("A", 2.0), param, -10.0)
    end = ui.add_marker("Song", 4.0)
    pieces_ui.cut_show(ui)
    for text in ("0:01.5", "0:03.25"):
        for key in (*text, 'enter'):
            ui.mode_manager.process_key(key)
    assert "0:01.500 to 0:03.250 taken out" in ui.status_message
    assert [(m.name, m.time) for m in project.markers] == [
        ("Start", 0.0), ("Cut", 1.5), ("Song", pytest.approx(2.25))]
    assert end.time == pytest.approx(2.25) and param.automations[0].marker.name == "Cut"
    at(ui, 1.5)
    pieces_ui.tune_show_join(ui)            # (at the marker: found)
    assert type(ui.mode_manager.current_mode).__name__ == "ShowJoinTuneMode"


def test_a_cut_to_the_end_of_the_project(ui, bare):
    from mixlab.layers import Stretch
    project, (track, gain, param) = ui.project, bare
    here, talk = ui.add_marker("Outro", 3.0), ui.add_marker("Talk", 4.0)
    automated(ui, talk, param, -10.0)
    project.add_stretch(Stretch(talk, None)).set_value(track, gain, param, 3.0)
    at(ui, 3.0)
    pieces_ui.cut_show(ui)
    for key in ('enter', *'end', 'enter'):
        ui.mode_manager.process_key(key)
    resolve = ui.controller._resolve_file
    assert all(pieces.span(t, resolve)[1] == pytest.approx(3.0) for t in project.file_tracks)
    assert [m.name for m in project.markers] == ["Start", "Outro"]
    assert not param.automations and not project.stretches


def test_what_is_beside_a_cut_sounds_as_before(ui, bare, monkeypatch):
    """Steps, lines, stretches and scenes drawn at random: the values on both sides
    of the passage taken out are those that were there"""
    import random
    from mixlab.layers import Scene, Stretch, curve_value
    from mixlab.services import envelope_points
    project, (track, gain, param) = ui.project, bare
    scene = Scene("Quiet")
    scene.set_value(track, gain, param, -40.0)
    project.scenes.append(scene)
    monkeypatch.setattr(ui.controller, "reload_tracks", lambda *a, **k: None)
    monkeypatch.setattr(ui.controller, "get_length", lambda: 4000.0)
    monkeypatch.setattr(pieces, "fit_show_join", lambda *a: None)
    monkeypatch.setattr(pieces, "file_seconds", lambda path: 4000.0)
    project.default_automation_step_ramp = 0.0
    draw = random.Random(3)
    checked = 0
    for _ in range(300):
        for stretch in list(project.stretches):
            project.remove_stretch(stretch)
        for marker in list(project.markers):
            if marker.number:
                project.remove_marker(marker.number)
        times = sorted(draw.sample(range(1, 20), 8))
        markers = [ui.add_marker(f"m{t}", float(t)) for t in times]
        for marker in markers:
            if draw.random() < 0.6:
                automated(ui, marker, param, float(draw.randrange(-30, 5)),
                          draw.choice(("step", "envelope")))
        start, end = sorted(draw.sample(range(2, 40), 2))
        start, end = start / 2, end / 2
        if not any(start < a.time < end for a in param.automations):
            continue                # (nothing inside: a line goes on across the join)
        for level in range(draw.randrange(4)):
            one, two = sorted(draw.sample(markers, 2), key=lambda m: m.time)
            stretch = project.add_stretch(Stretch(one, two, draw.choice((None, scene))))
            if stretch.scene is None or draw.random() < 0.3:
                stretch.set_value(track, gain, param, 6.0 + level)
        ui.param_service.refresh(track, gain, param)

        def value(t):
            points = envelope_points(param)
            return curve_value(points, param._base_value, t) if points else param._base_value
        sides = [start * k / 40 for k in range(40)], [end + 0.001 + k / 4 for k in range(40)]
        was = [value(t) for side in sides for t in side]
        pieces_ui._cut_show(ui, start, end)
        now = [value(t if t < start else t - (end - start)) for side in sides for t in side
               if t < start - 0.02 or t > end]
        was = [v for v, t in zip(was, (t for side in sides for t in side))
               if t < start - 0.02 or t > end]
        assert now == pytest.approx(was, abs=1e-6), (times, start, end)
        assert any(abs(m.time - start) < 1e-6 for m in project.markers)
        checked += 1
    assert checked > 100


def test_a_copy_sounds_as_the_passage_and_the_rest_as_before(ui, bare, monkeypatch):
    """Steps, lines, stretches and scenes drawn at random: the values in the copy
    are those of the passage, those on both sides of it as they were"""
    import random
    from mixlab.layers import Scene, Stretch, curve_value
    from mixlab.services import envelope_points
    project, (track, gain, param) = ui.project, bare
    scene = Scene("Quiet")
    scene.set_value(track, gain, param, -40.0)
    project.scenes.append(scene)
    monkeypatch.setattr(ui.controller, "reload_tracks", lambda *a, **k: None)
    monkeypatch.setattr(ui.controller, "get_length", lambda: 4000.0)
    monkeypatch.setattr(pieces, "fit_show_join", lambda *a: None)
    monkeypatch.setattr(pieces, "copy_passage", lambda *a: None)
    monkeypatch.setattr(pieces, "file_seconds", lambda path: 4000.0)
    project.default_automation_step_ramp = 0.0
    draw = random.Random(5)
    for turn in range(600):
        for stretch in list(project.stretches):
            project.remove_stretch(stretch)
        for marker in list(project.markers):
            if marker.number:
                project.remove_marker(marker.number)
        for auto in list(project.markers[0].automations):
            auto.remove()
        markers = [ui.add_marker(f"m{t}", float(t)) for t in sorted(draw.sample(range(1, 20), 8))]
        markers.insert(0, project.markers[0])
        for marker in markers:
            if draw.random() < 0.6:
                automated(ui, marker, param, float(draw.randrange(-30, 5)),
                          draw.choice(("step", "envelope")))
        start, end = (t / 2 for t in sorted(draw.sample(range(0, 40), 2)))
        target = draw.choice([t / 2 for t in range(44) if not start < t / 2 < end])
        for level in range(draw.randrange(4)):
            one, two = sorted(draw.sample(markers, 2), key=lambda m: m.time)
            stretch = project.add_stretch(Stretch(one, draw.choice((two, two, None)),
                                                  draw.choice((None, scene))))
            if stretch.scene is None or draw.random() < 0.3:
                stretch.set_value(track, gain, param, 6.0 + level)
        ui.param_service.refresh(track, gain, param)

        def value(t):
            points = envelope_points(param)
            return curve_value(points, param._base_value, t) if points else param._base_value
        length = end - start
        times = [0.013 + k / 8 for k in range(200)]
        if target > 0:
            times.append(target - 0.02)
        was = [value(t if t < target else t - length if t >= target + length
                     else start + t - target) for t in times]
        what = [(m.time, [(a.type, a.value) for a in m.automations]) for m in markers], \
            [(s.start.time, s.end_time) for s in project.stretches], (start, end, target)
        pieces_ui._copy_show_to(ui, [], start, end, target, "m")
        now = [value(t) for t in times]
        # (the 10 ms before each join are the change)
        assert now == pytest.approx(was, abs=1e-6), (turn, what)
        assert [m.number for m in project.markers] == list(range(len(project.markers)))


def test_a_copy_after_everything_puts_nothing_back(ui, bare):
    """The copy last: no marker made at its end, a stretch cut there goes
    to the end"""
    from mixlab.layers import Stretch
    project, (track, gain, param) = ui.project, bare
    a, b = ui.add_marker("A", 1.0), ui.add_marker("B", 2.0)
    automated(ui, a, param, -10.0)
    project.add_stretch(Stretch(a, None)).set_value(track, gain, param, 3.0)
    automated(ui, b, param, -4.0)
    pieces_ui._copy_show_to(ui, pieces_ui._show_tracks(ui), 0.5, 1.5, 6.0, "Start")
    assert [(m.name, m.time) for m in project.markers] == [
        ("Start", 0.0), ("A", 1.0), ("B", 2.0), ("Start copy", 6.0), ("A copy", 6.5)]
    assert [(s.start.name, s.end and s.end.name) for s in project.stretches] == [
        ("A", "Start copy"), ("A copy", None)]


def test_a_copy_has_the_markers_of_the_passage(ui, bare):
    """:copy-show over A and B: their copies automate the same, the volume
    from before the target is back after it; a stretch too, undone at once"""
    from mixlab.layers import Stretch
    project, (track, gain, param) = ui.project, bare
    verse, a, b, chorus, coda = (ui.add_marker(n, t) for n, t in (
        ("Verse", 1.0), ("A", 1.25), ("B", 1.5), ("Chorus", 2.0), ("Coda", 3.0)))
    automated(ui, a, param, -10.0)
    automated(ui, chorus, param, -3.0)
    pan = track.pan_effect.parameters[0]
    project.add_stretch(Stretch(b, chorus)).set_value(track, track.pan_effect, pan, 20.0)
    ui.param_service.refresh_automations(project.everything_automated())
    ui.history.note(project)
    before = project.to_data()
    at(ui, 1.0)
    pieces_ui.copy_show(ui)
    for key in ('enter', 'tab', 'tab', 'enter', 'tab', 'enter'):    # (to Chorus, then at Coda)
        ui.mode_manager.process_key(key)
    assert "played again at 0:03.000" in ui.status_message
    assert "2 markers and 1 stretch copied with it" in ui.status_message
    assert [(m.name, round(m.time, 6)) for m in project.markers] == [
        ("Start", 0.0), ("Verse", 1.0), ("A", 1.25), ("B", 1.5), ("Chorus", 2.0),
        ("Verse copy", 3.0), ("A copy", 3.25), ("B copy", 3.5), ("Coda", 4.0)]
    assert [(x.marker.name, x.value) for x in param.automations] == [
        ("A", -10.0), ("Chorus", -3.0), ("Verse copy", param._base_value), ("A copy", -10.0),
        ("Coda", -3.0)]
    assert [(s.start.name, s.end.name) for s in project.stretches] == [
        ("B", "Chorus"), ("B copy", "Coda")]
    ui.after_key()
    ui.mode_manager.process_key('c-z')
    assert project.to_data() == before


def test_a_copy_after_everything_of_a_project_cut_to_its_end(ui, bare):
    """The end is that of the sound, not of what is read beyond it"""
    ui.add_marker("A", 1.0), ui.add_marker("B", 3.0)
    at(ui, 3.0)
    key = ui.mode_manager.process_key
    pieces_ui.cut_show(ui)
    for k in ('enter', *'end', 'enter'):
        key(k)
    at(ui, 1.0)
    pieces_ui.copy_show(ui)
    key('enter')
    assert any("The end of the project, at 0:03.000" in text
               for text, _ in ui.mode_manager.current_mode.filtered_items)
    for k in (*'end', 'enter'):
        key(k)
    mode = ui.mode_manager.current_mode
    assert mode.filtered_items[mode.selected_index][0] == "After everything, at 0:03.000"
    key('enter')
    assert "0:01.000 to 0:03.000 played again at 0:03.000" in ui.status_message
    resolve = ui.controller._resolve_file
    assert max(pieces.span(t, resolve)[1] for t in ui.project.file_tracks) == pytest.approx(5.0)


def test_a_copy_after_a_passage_past_the_end(ui, bare):
    ui.add_marker("A", 5.0), ui.add_marker("Far", 8.0)
    at(ui, 5.0)
    pieces_ui.copy_show(ui)
    for k in ('enter', 'enter', *'after', 'enter'):
        ui.mode_manager.process_key(k)
    assert "played again at 0:08.000" in ui.status_message


def test_a_disabled_automation_leaves_its_place_at_the_join(ui, bare):
    project, (_, _, param) = ui.project, bare
    a, m, b = ui.add_marker("A", 1.0), ui.add_marker("M", 1.5), ui.add_marker("B", 2.0)
    automated(ui, m, param, -20.0)
    automated(ui, b, param, -5.0).enabled = False
    pieces_ui._cut_show(ui, 1.0, 2.0)
    assert [(x.value, x.enabled) for x in b.automations] == [(-20.0, True)]
    assert param.automations == b.automations


def test_a_stretch_cut_short_does_not_ramp_beside_the_cut(ui, bare):
    """Slow ramps: that of a marker taken out is not played over what is
    before the join"""
    from mixlab.layers import Stretch, curve_value
    from mixlab.services import envelope_points
    project, (track, gain, param) = ui.project, bare
    project.default_automation_step_ramp = 1.0
    for first, last, value in ((3.0, None, 0.0), (0.0, 3.5, -20.0)):
        a, b = ui.add_marker("a", first), ui.add_marker("b", last or 5.0)
        ui.add_marker("A", 2.0), ui.add_marker("B", 4.0)
        stretch = project.add_stretch(Stretch(a, last and b))
        stretch.set_value(track, gain, param, -20.0)
        ui.param_service.refresh(track, gain, param)
        pieces_ui._cut_show(ui, 2.0, 4.0)
        assert [curve_value(envelope_points(param), 0.0, t) for t in (1.0, 1.5, 1.95)] == [value] * 3
        for marker in list(project.markers):
            project.remove_marker(marker.number)
        ui.param_service.refresh(track, gain, param)


def test_stretches_cut_on_a_piece_are_heard_so(ui, bare):
    """Two stretches of a piece's own volume cut to start at the join: what
    the engine plays is what is in the project"""
    from mixlab.layers import Stretch
    from mixlab.services import rebuild_parameter_envelope
    project = ui.project
    piece = pieces.make_pieced(project, project.tracks[0])
    param = piece.volume_effect.parameters[0]
    x, y = ui.add_marker("X", 1.5), ui.add_marker("Y", 2.0)
    for start, value in ((y, -30.0), (x, 0.0)):
        project.add_stretch(Stretch(start, None)).set_value(piece, piece.volume_effect, param, value)
    ui.param_service.refresh(piece, piece.volume_effect, param)
    pieces_ui._cut_show(ui, 1.0, 3.0)
    for track in project.file_tracks:
        for param in track.volume_effect.parameters:
            played = param.envelope
            rebuild_parameter_envelope(param, project)
            assert played == param.envelope


def test_a_passage_cancelled_changes_nothing(ui, bare):
    """ESC in the second list, for each command: the playback back where
    it was before the first one"""
    ui.add_marker("A", 1.0), ui.add_marker("B", 2.0), ui.add_marker("C", 3.0)
    tone, before = ui.project.tracks[0], ui.project.to_data()
    for act in (pieces_ui.cut_show, pieces_ui.copy_show, pieces_ui.splice_out,
                pieces_ui.comp_here):
        at(ui, 0.5)
        act(ui, tone)
        for key in ('tab', 'enter', 'down', 'escape'):
            ui.mode_manager.process_key(key)
        assert ui.controller.current_position == pytest.approx(0.5)
        assert ui.status_message == "Cancelled: nothing changed"
        assert ui.project.to_data() == before


def test_paused_in_the_list_then_at_the_join(ui, bare):
    """:splice-out, paused with Space where what follows is moved: at the
    join then, not somewhere past it"""
    ui.controller.seek(0.5)
    ui.controller.play()
    pieces_ui.splice_out(ui, ui.project.tracks[0])
    for key in (*'0:01', 'enter', 'down', ' ', *'0:02', 'enter'):
        ui.mode_manager.process_key(key)
    assert "taken out" in ui.status_message and not ui.controller.is_playing
    assert ui.controller.current_position == pytest.approx(1.0)


def test_a_copy_goes_where_it_is_sent(ui, bare):
    a, b, c = (ui.add_marker(n, t) for n, t in (("A", 1.0), ("B", 1.5), ("C", 2.0)))
    at(ui, 1.0)
    pieces_ui.copy_show(ui)
    for key in ('enter', 'down', 'enter'):              # (over B, to C)
        ui.mode_manager.process_key(key)
    mode = ui.mode_manager.current_mode
    assert mode.title == "Where to play 0:01.000 to 0:02.000 again"
    assert "(C)" in mode.filtered_items[mode.selected_index][0]
    assert not any("(B)" in text for text, _ in mode.filtered_items)
    for key in ('b', 'enter'):
        ui.mode_manager.process_key(key)
    assert "is inside the passage" in ui.status_message
    for key in ('backspace', *'0:04', 'enter'):
        ui.mode_manager.process_key(key)
    assert "played again at 0:04.000" in ui.status_message
    assert [(m.name, m.time) for m in ui.project.markers] == [
        ("Start", 0.0), ("A", 1.0), ("B", 1.5), ("C", 2.0), ("A copy", 4.0), ("B copy", 4.5)]


def test_a_stretch_s_end_is_chosen_by_ear(ui, bare):
    """Shift+U on a value just changed: markers only, and the playback back
    where the value is heard"""
    from helpers import details
    project, (track, gain, param) = ui.project, bare
    a, b, c = (ui.add_marker(n, t) for n, t in (("A", 1.0), ("B", 2.0), ("C", 3.0)))
    at(ui, 1.2)
    details(ui, 0)
    key = ui.mode_manager.process_key
    base = param._base_value
    key('+')
    key('U')
    mode = ui.mode_manager.current_mode
    assert mode.title.endswith("from marker 1 until") and "(B)" in mode.filtered_items[0][0]
    assert not any("Here" in text for text, _ in mode.filtered_items)
    key('tab')
    assert ui.controller.current_position == pytest.approx(3.0)
    key('enter')
    stretch, = project.stretches
    assert (stretch.start, stretch.end) == (a, c)
    assert stretch.values[0].value == pytest.approx(base + 1.0)
    assert param._base_value == base
    assert ui.controller.current_position == pytest.approx(1.2)
    key('U')
    for k in (*'end', 'enter'):
        key(k)
    assert project.stretches[-1].end is None


def linked_joins(ui, *times):
    """Tones A and B cut at some times, each join linked with the other
    track's: the two tracks"""
    pairs = two_joins(ui, times[0])
    tones = [ui.project.folded_into(after) for _, after in pairs]
    for time in times[1:]:
        for tone in tones:
            at(ui, time)
            pieces_ui.split_here(ui, tone)
    for k in range(1, len(times) + 1):
        pieces_ui.link_join(ui, pieces.pieces(ui.project, tones[0], ui.controller._resolve_file)[k])
        choose(ui, "Tone B")
    return tones


def give(ui, piece, kind, name, value):
    fade = pieces.fade(piece, kind)
    fade.get_parameter(name)._base_value = value
    ui.param_service.refresh(piece, fade, fade.get_parameter(name))


@pytest.mark.parametrize("how", ["long fades", "ring over"])
def test_a_join_leaves_alone_the_next_one(ui, how):
    """Two joins linked, close together: a fade is paired with the one it
    crosses, not with the nearest in time"""
    from mixlab.fades import LENGTH, TIME
    resolve = ui.controller._resolve_file
    a, b = linked_joins(ui, 2.0, 2.5)
    first, second, third = pieces.pieces(ui.project, a, resolve)
    if how == "ring over":
        give(ui, first, FADE_OUT, TIME[FADE_OUT], 2.4)
    else:
        for piece, kind in ((first, FADE_OUT), (second, FADE_IN), (second, FADE_OUT),
                            (third, FADE_IN)):
            give(ui, piece, kind, LENGTH, 400.0)
    at(ui, 5.0)
    pieces_ui.split_here(ui, a)
    at(ui, 3.5)
    pieces_ui.place_here(ui, pieces.pieces(ui.project, b, resolve)[2], copy=False)
    assert "; no longer linked: " in ui.status_message
    # The first join, both its sides, is linked still
    assert sorted((m.track.name, m.effect.effect_id) for g in ui.project.links
                  for m in g.members if m.param.name in TIME.values()) == [
        ("Tone A 1", FADE_OUT), ("Tone A 2", FADE_IN),
        ("Tone B 1", FADE_OUT), ("Tone B 2", FADE_IN)]


def test_a_side_of_a_join_unlinked_by_hand_leaves_the_other_linked(ui):
    from mixlab import links
    from mixlab.fades import TIME
    project = ui.project
    a, b = linked_joins(ui, 2.0)
    second = pieces.pieces(project, b, ui.controller._resolve_file)[1]
    links.unlink(project, pieces.fade(second, FADE_IN).get_parameter(TIME[FADE_IN]))
    at(ui, 4.0)
    pieces_ui.split_here(ui, a)
    assert "no longer" not in ui.status_message
    assert [m.track.name for g in project.links for m in g.members
            if m.param.name == TIME[FADE_OUT]] == ["Tone A 1", "Tone B 1"]


def test_a_join_linked_by_hand_leaves_whole_at_once(ui):
    """Linked with Shift+L, then a piece taken out, nothing between"""
    pairs = two_joins(ui)
    link_times(ui, pairs)
    pieces_ui.remove_piece(ui, pairs[0][1], close_gap=False)
    assert ui.status_message.endswith("; no longer linked: Tone A, Tone B")
    assert not ui.project.links


def test_the_tracks_of_a_folded_bus_can_be_linked(ui):
    """Folded, a bus hides its tracks, but is not made of pieces"""
    from mixlab.link_ui import link_track
    from mixlab.project import Track
    project = ui.project
    drums = Track("Drums", None)
    drums.bus = drums.folded = True
    drums.ensure_builtin_effects()
    project.add_track(drums)
    project.set_output(project.tracks[1], drums)
    link_track(ui, project.tracks[0])
    assert [label for label, _ in ui.mode_manager.current_mode.filtered_items] == [
        "Master", "Tone B", "Drums"]
    ui.mode_manager.process_key('escape')


def test_a_join_whose_lengths_are_linked_by_a_formula_still_meets(ui):
    from mixlab import links
    from mixlab.fades import LENGTH
    pairs = two_joins(ui)
    (a, b), (c, d) = pairs
    for one, other, kind in ((a, c, FADE_OUT), (b, d, FADE_IN)):
        ends = [(p, pieces.fade(p, kind), pieces.fade(p, kind).get_parameter(LENGTH))
                for p in (one, other)]
        links.link(ui.project, *ends, 20.0, 0.0, True)
        for end in ends:
            ui.param_service.refresh(*end)
    assert cuts(ui, pairs) == [2.0] * 4
    pieces_ui.link_join(ui, b)
    choose(ui, "Tone B")
    assert ui.status_message == "Tone A: its join at 0:02.000 linked with Tone B"
    assert pieces.fade(d, FADE_IN).get_parameter(LENGTH)._base_value == 200.0
    assert cuts(ui, pairs) == [2.0] * 4
    give(ui, b, FADE_IN, LENGTH, 20.0)
    assert cuts(ui, pairs) == [2.0] * 4


def test_a_fade_linked_mirrored_moves_the_other_way(ui):
    """What would be left of its piece is counted so too"""
    from mixlab import links
    from mixlab.fades import TIME
    pairs = two_joins(ui)
    (a, _), (c, _) = pairs
    ends = [(p, pieces.fade(p, FADE_OUT), pieces.fade(p, FADE_OUT).get_parameter(TIME[FADE_OUT]))
            for p in (a, c)]
    links.link(ui.project, *ends, -1.0, 4.01, True)
    at(ui, 1.0)
    pieces_ui.split_here(ui, ui.project.folded_into(c))
    resolve = ui.controller._resolve_file
    second = pieces.pieces(ui.project, ui.project.folded_into(c), resolve)[1]
    pieces_ui.tune_join(ui, pairs[0][1])
    for _ in range(12):
        ui.mode_manager.process_key('pagedown')
    assert ui.status_message == "No further: nothing would be left of Tone B 2"
    ui.mode_manager.process_key('escape')
    assert pieces.span(second, resolve) == pytest.approx((1.0, 2.0))
    at(ui, 0.5)
    pieces_ui.trim_here(ui, a, end=True)        # (the other later: longer)
    assert ui.status_message == "Tone A 1 ends at 0:00.500, linked Tone B too"
    assert pieces.span(second, resolve) == pytest.approx((1.0, 3.5))


def test_a_length_changed_by_remote_control_keeps_the_cut(ui):
    """The values set, then every group brought in step (control.py): on
    a piece linked or not, the middle of its fade stays"""
    from mixlab import links
    from mixlab.fades import LENGTH
    pairs = two_joins(ui)
    for linked in (False, True):
        if linked:
            pieces_ui.link_join(ui, pairs[0][1])
            choose(ui, "Tone B")
        length = pieces.fade(pairs[0][1], FADE_IN).get_parameter(LENGTH)
        length._base_value += 90.0
        links.sync_all(ui.project)
        assert cuts(ui, pairs) == [2.0] * 4
        ui.controller.reload_tracks()
    other = pieces.fade(pairs[1][1], FADE_IN).get_parameter(LENGTH)
    assert other._base_value == length._base_value == 190.0


def spans(ui, bus):
    resolve = ui.controller._resolve_file
    return [tuple(round(t, 3) for t in pieces.span(p, resolve))
            for p in pieces.pieces(ui.project, bus, resolve)]


@pytest.mark.parametrize("passage", [(1.0, 2.0, 2.0), (2.0, 3.0, 2.0), (4.0, 5.0, 2.0)])
def test_the_show_copied_at_a_linked_join(ui, passage):
    """Its two sides now meet the copy, which is not linked: no longer
    linked, and said; tuned on a track, the other one keeps its sound"""
    a, b = linked_joins(ui, 2.0)
    pieces_ui._copy_show_to(ui, pieces_ui._show_tracks(ui), *passage, "M")
    assert "no longer linked: Tone A, Tone B" in ui.status_message
    assert ui.project.links == []


def test_the_show_cut_between_two_linked_joins(ui):
    """The join left has a side of each, both linked: it stays so"""
    a, b = linked_joins(ui, 2.0, 3.0)
    pieces_ui._cut_show(ui, 2.0, 3.0)
    assert "no longer linked" not in ui.status_message
    assert spans(ui, a) == spans(ui, b) and len(spans(ui, a)) == 2
    third = pieces.pieces(ui.project, a, ui.controller._resolve_file)[1]
    pieces_ui.tune_join(ui, third)
    for key in ("pagedown", "pagedown", "enter"):
        ui.mode_manager.process_key(key)
    assert spans(ui, a) == spans(ui, b) and spans(ui, a)[0][1] != 2.0


def test_a_length_leaves_with_its_join(ui):
    """Though linked with others of the other track (:link-fades there)"""
    a, b = linked_joins(ui, 2.0)
    at(ui, 4.0)
    pieces_ui.split_here(ui, a)
    pieces_ui.link_fades(ui, a)
    at(ui, 1.0)
    pieces_ui.split_here(ui, b)
    resolve = ui.controller._resolve_file
    pieces_ui.remove_piece(ui, pieces.pieces(ui.project, b, resolve)[0], True)
    assert "no longer linked: Tone B" in ui.status_message
    ours = {id(p) for p in pieces.pieces(ui.project, b, resolve)}
    assert not any(id(m.track) in ours for g in ui.project.links for m in g.members)


def test_a_script_gives_a_time_and_a_length(ui):
    """By remote control: the linked join is the same on the other track"""
    from mixlab import links
    a, b = linked_joins(ui, 2.0)
    first, second = pieces.pieces(ui.project, a, ui.controller._resolve_file)
    pieces.set_cut(first, FADE_OUT, 2.5, 100.0)
    pieces.set_cut(second, FADE_IN, 2.5, 100.0)
    links.sync_all(ui.project)
    assert spans(ui, a)[0][1] == spans(ui, b)[0][1] == 2.5
    assert spans(ui, a)[1][0] == spans(ui, b)[1][0] == 2.5


def test_linked_joins_through_any_cuts(ui):
    """Joins linked, then the show or one track cut, copied, trimmed or tuned
    at random, often right at a join: a linked fade never meets one that is
    not linked with the same tracks, no piece moves on a track left alone,
    and undone, all is as before"""
    import random
    from mixlab import history
    draw = random.Random(5)
    linked_joins(ui, 2.0, 3.0, 4.0)
    ui.history.note(ui.project)
    start = ui.history.position
    linked = 0
    for turn in range(40):
        for step in range(3):
            tones = [t for t in ui.project.tracks if pieces.is_pieced(t)]
            assert len(tones) == 2
            one, other = draw.sample(tones, 2)
            piece = draw.choice(pieces.pieces(ui.project, one, ui.controller._resolve_file)[1:])
            first, last = sorted(draw.sample((1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 4.5), 2))
            was, what = spans(ui, other), draw.choice(("cut", "copy", "remove", "length", "tune"))
            joined = pieces.linked_fades(ui.project, [pieces.fade(piece, FADE_IN)])
            told = turn, step, what, first, last, piece.name
            if what == "cut":
                pieces_ui._cut_show(ui, first, last)
            elif what == "copy":
                target = draw.choice([t for t in (1.0, 2.0, 3.0, 4.0, 5.0)
                                      if not first < t < last])
                pieces_ui._copy_show_to(ui, pieces_ui._show_tracks(ui), first, last, target, "M")
            elif what == "remove":
                pieces_ui.remove_piece(ui, piece, draw.random() < 0.5)
            elif what == "length":
                give(ui, piece, FADE_IN, "length-ms", draw.choice((10.0, 40.0)))
            else:
                pieces_ui.tune_join(ui, piece)
                for key in (draw.choice(("pageup", "pagedown")), "enter"):
                    ui.mode_manager.process_key(key)
            if what in ("remove", "length") or what == "tune" and not joined:
                assert spans(ui, other) == was, told
            sides = pieces._linked_sides(ui.project).values()
            linked += len(sides)
            assert all(meets is None or both for _, meets, both in sides), told
            assert all(member.pair is both for member, _, both in sides), told
            if len(spans(ui, one)) < 2 or len(spans(ui, other)) < 2:
                break
        ui.history.note(ui.project)
        history.go_to(ui, start)
    assert linked > 100
