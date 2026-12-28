# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""A track made of pieces (mixlab/pieces.py): made from a track, split,
spliced, comped; what the export plays"""

import numpy as np
import pytest
import soundfile as sf

from helpers import SR, load
from mixlab import pieces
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
    ui.history.note(project)
    assert "plays 1.000 s earlier" in ui.status_message
    spans = [pieces.span(p, resolve) for p in pieces.pieces(project, tone, resolve)]
    assert spans[0] == pytest.approx((0.0, 1.0)) and spans[1][0] == pytest.approx(1.0)
    manager.process_key('c-z')
    assert not pieces.is_pieced(tone) and tone.file == "a.wav"
    # :comp lists the other tracks: Tone B's b.wav from 1 s to 2 s
    at(ui, 1.5)
    screen._pieces('comp_here')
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
    manager.process_key('enter')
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
