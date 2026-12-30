# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Found by reviewing what changed since 1.0: pieces, the tracks view and
fades, one test each"""

import pytest

import helpers
from helpers import SR, enter  # noqa: F401
from mixlab import pieces
from mixlab.fades import FADE_IN, FADE_OUT
from test_pieces import at, effect_of, engine, export, level, ui  # noqa: F401


def spans(project, bus, resolve):
    return [pieces.span(p, resolve) for p in pieces.pieces(project, bus, resolve)]


def new_bus(project, name: str, folded: bool = False):
    from mixlab.project import Track
    bus = Track(name, None)
    bus.bus, bus.folded = True, folded
    bus.ensure_builtin_effects()
    project.add_track(bus)
    return bus


def new_track(project, name: str, file: str = "b.wav"):
    from mixlab.project import Track
    track = Track(name, file)
    track.ensure_builtin_effects()
    project.add_track(track)
    return track


def automate(marker, track, effect, param, value):
    from mixlab.project import Automation
    auto = Automation(marker, track, effect, param, value)
    marker.automations.append(auto)
    param.automations.append(auto)
    return auto


def test_cutting_the_show_where_a_scene_covers_the_passage(ui):
    """A talk's stretch, from its marker to the next: gone with the talk"""
    from mixlab.layers import Scene, Stretch
    from mixlab.pieces_ui import cut_show
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    talk, song = ui.add_marker("Talk", 1.0), ui.add_marker("Song", 2.0)
    coda = ui.add_marker("Coda", 3.5)
    scene = Scene("Talk")
    project.scenes.append(scene)
    gain = tone.volume_effect
    scene.set_value(tone, gain, gain.parameters[0], -20.0)
    project.add_stretch(Stretch(talk, song, scene))
    kept = project.add_stretch(Stretch(song, coda, scene))
    at(ui, 1.2)
    cut_show(ui)
    enter(ui)
    assert ui.status_message.startswith("The show: 0:01.000 to 0:02.000 taken out")
    assert project.stretches == [kept] and kept.start is song and scene in project.scenes
    assert song.time == pytest.approx(1.0) and coda.time == pytest.approx(2.5)
    assert spans(project, tone, resolve)[1][0] == pytest.approx(1.0)


def test_a_pieces_fade_changes_length_around_its_cut(ui):
    """Alone or linked: the join stays where it was cut, still a join"""
    from mixlab.fades import LENGTH
    from mixlab.pieces_ui import link_fades
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, resolve)
    ui.controller.reload_tracks()

    def lengthen(piece, kind, ms):
        fade = pieces.fade(piece, kind)
        param = fade.get_parameter(LENGTH)
        param._base_value = ms
        ui.param_service.refresh(piece, fade, param)
    lengthen(second, FADE_IN, 30.0)
    assert spans(project, tone, resolve)[1][0] == pytest.approx(2.0, abs=1e-6)
    link_fades(ui, tone)
    lengthen(first, FADE_OUT, 40.0)
    assert pieces.fade(second, FADE_IN).get_parameter(LENGTH)._base_value == 40.0
    assert pieces.joins_at(project, [tone], 2.0, resolve) == [(first, second)]
    # Undone, then changed again: from what it is, not from what it was
    ui.history.note(project)
    lengthen(first, FADE_OUT, 80.0)
    ui.history.note(project)
    ui.mode_manager.process_key('c-z')
    first = pieces.pieces(ui.project, ui.project.tracks[-2], resolve)[0]
    assert pieces.fade(first, FADE_OUT).get_parameter(LENGTH)._base_value == 40.0
    lengthen(first, FADE_OUT, 60.0)
    assert pieces.span(first, resolve)[1] == pytest.approx(2.0, abs=1e-6)
    # An ordinary track's fade starts, or ends, where it says
    other = ui.project.tracks[-1]
    pieces.set_cut(other, FADE_OUT, 3.0)
    ui.controller.reload_tracks()
    ends = pieces.fade(other, FADE_OUT).get_parameter("ends-at")._base_value
    lengthen(other, FADE_OUT, 500.0)
    assert pieces.fade(other, FADE_OUT).get_parameter("ends-at")._base_value == ends


def test_deleting_a_track_made_of_pieces_deletes_its_pieces(ui, project_dir):
    from mixlab.modes.track import TracksView
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    pieces.split(project, tone, 2.0, resolve)
    ui.controller.reload_tracks()
    other = project.tracks[-1]
    ui.current_track_idx = project.tracks.index(tone)
    view = TracksView(ui)
    view._delete_track()
    view._delete_track()
    assert project.tracks == [other] and ui.status_message == "Deleted track Tone A"
    assert level(export(ui.controller, project_dir / "gone.wav"), 0.2, 1.8) < 1e-6


def test_a_track_of_a_folded_bus_is_cut_as_any_other(ui):
    """A bus showing its sources on its own screen only is not a track
    made of pieces"""
    from mixlab.pieces_ui import _choose_take, cut_show, owner
    project, resolve = ui.project, ui.controller._resolve_file
    kick, other = project.tracks[0], project.tracks[1]
    drums = new_bus(project, "Drums", folded=True)
    project.set_output(kick, drums)
    ui.controller.reload_tracks()
    assert owner(ui, kick) is kick
    _choose_take(ui, other, "Which take?", lambda *_: None, "", 0.0)
    assert any("Tone A" in label for label, _ in ui.mode_manager.current_mode.filtered_items)
    ui.mode_manager.pop_mode()
    ui.add_marker("Verse", 1.0)
    ui.add_marker("Chorus", 2.0)
    at(ui, 1.2)
    cut_show(ui)
    enter(ui)
    assert "of 2 tracks" in ui.status_message
    assert pieces.is_pieced(kick) and project.output_of(kick) is drums
    assert spans(project, kick, resolve)[1][0] == pytest.approx(1.0)


def test_a_piece_cut_or_copied_keeps_all_its_settings(ui):
    """Its send's bus, its mute, its effects' automation"""
    from mixlab.project import Effect
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    piece = pieces.make_pieced(project, tone)
    echo = new_bus(project, "Echo")
    send = Effect("send", "Send")
    send.add_parameter("level-db", 0.0)
    piece.effects.append(send)
    project.set_send(piece, send, echo)
    lowpass = effect_of("lowpass", cutoff_freq=300.0)
    piece.effects.append(lowpass)
    automate(project.markers[1], piece, lowpass, lowpass.parameters[0], 900.0)
    piece.mute = True
    ui.controller.reload_tracks()

    def check(copy):
        assert copy.mute
        sent = next(e for e in copy.effects if e.is_send)
        assert project.send_target(sent) is echo
        param = next(e for e in copy.effects if e.effect_id == "lowpass").parameters[0]
        assert [(a.value, a.track) for a in param.automations] == [(900.0, copy)]
        assert param.envelope
    check(pieces.split(project, tone, 3.0, resolve)[1])
    check(pieces.place(project, tone, piece, 7.0, resolve, copy=True))
    pieces.copy_passage(project, tone, 1.0, 2.0, 12.0, resolve)
    check(pieces.pieces(project, tone, resolve)[-1])


def test_a_track_deleted_leaves_the_selection_on_one_shown(ui):
    from mixlab.modes.track import TracksView
    project, resolve = ui.project, ui.controller._resolve_file
    bass, vocal = project.tracks[0], project.tracks[1]
    pieces.make_pieced(project, vocal)
    pieces.split(project, vocal, 2.0, resolve)
    ui.controller.reload_tracks()
    view = TracksView(ui)
    ui.current_track_idx = project.tracks.index(bass)
    ui.controller.solo_track(bass, True)
    view._delete_track()
    view._delete_track()
    assert ui._get_current_track() is vocal and vocal.solo
    # Down from the row of a take being recorded: past the pieces
    first = new_track(project, "First")
    project.tracks.remove(first)
    project.tracks.insert(0, first)
    ui.take_row = ui.take_plan(first)
    ui.on_take_row = True
    ui.step_track(1)
    assert ui._get_current_track() is vocal


def test_only_its_pieces_go_to_a_track_made_of_pieces(ui):
    """Not offered as an output; a take or a monitor track made from a
    piece goes where its track goes"""
    from mixlab.modes.track import output_choices
    project = ui.project
    tone, other = project.tracks[0], project.tracks[1]
    piece = pieces.make_pieced(project, tone)
    drums = new_bus(project, "Drums")
    project.set_output(tone, drums)
    ui.controller.reload_tracks()

    def offered(track):
        return [where for _, where in output_choices(ui, track)]
    assert not any(where is tone for where in offered(other))
    assert any(where is drums for where in offered(other))
    assert any(where is tone for where in offered(piece))       # (where it is)
    take, _ = ui.take_track(ui.take_plan(piece), "b.wav", piece)
    assert project.output_of(take) is drums


def test_a_copy_of_a_track_keeps_its_effects_on_automated(ui):
    project = ui.project
    tone = project.tracks[0]
    effect = effect_of("lowpass")
    tone.effects.append(effect)
    assert effect.on_parameter._base_value == 1.0
    automate(project.markers[1], tone, effect, effect.on_parameter, 0.0)
    copy, _ = ui.take_track(ui.take_plan(tone), "a.wav", tone)
    on = copy.effects[-1].on_parameter
    assert [(a.value, a.effect) for a in on.automations] == [(0.0, copy.effects[-1])]
    assert copy.volume_effect.on_parameter is None
    assert [p.name for p in copy.volume_effect.parameters] == ["gain-db"]


def test_a_fades_settings_are_not_automated(ui):
    """The engine plays a fade from its own values: refused, as the
    limiter's, by Shift+A and in a scene"""
    from mixlab import automation_ui
    from mixlab.layers import Scene, Stretch
    project = ui.project
    tone = project.tracks[0]
    pieces.set_cut(tone, FADE_OUT, 4.0)
    ui.controller.reload_tracks()
    fade = pieces.fade(tone, FADE_OUT)
    length = fade.get_parameter("length-ms")
    at(ui, 2.5)
    ui.select_track(0)
    ui.mode_manager.process_key('enter')
    ui.mode_manager.current_mode.selected_effect_idx = tone.effects.index(fade)
    ui.mode_manager.current_mode.on_track = False
    ui.mode_manager.process_key('enter')
    ui.mode_manager.current_mode.selected_param_idx = fade.parameters.index(length)
    assert automation_ui.current_param(ui)[2] is length
    automation_ui.automate(ui)
    assert not length.automations and "can't be automated" in ui.status_message
    scene = Scene("Loud")
    project.scenes.append(scene)
    project.add_stretch(Stretch(project.markers[1], project.markers[2], scene))
    options = ui.param_service.targets(tone, fade, length, 2.5)
    assert [o.kind for o in options] == ["base"]


def test_a_take_does_not_get_its_templates_trim(ui):
    """The fades of the track recorded from are at its own times: a take
    has none; a copy of the track (:duplicate) has them"""
    from mixlab.modes.track import TracksView
    project = ui.project
    tone = project.tracks[0]
    pieces.set_cut(tone, FADE_OUT, 3.0)
    ui.controller.reload_tracks()
    take, _ = ui.take_track(ui.take_plan(tone), "b.wav", tone)
    assert pieces.fade(take, FADE_OUT) is None
    assert [e.effect_id for e in take.effects] == \
        [e.effect_id for e in tone.effects if e.effect_id != FADE_OUT]
    project.remove_track(take)
    ui.select_track(0)
    TracksView(ui)._duplicate_track()
    assert pieces.fade(ui._get_current_track(), FADE_OUT) is not None


def test_a_missing_file_does_not_send_the_show_to_infinity(ui, project_dir):
    """:copy-show to the end and :comp-scene to the end, a track's file
    gone: the end is that of what can be read"""
    import math
    from mixlab.pieces_ui import copy_show
    project, resolve = ui.project, ui.controller._resolve_file
    tone, gone = project.tracks[0], project.tracks[1]
    for track in (tone, gone):
        pieces.make_pieced(project, track)
    ui.controller.reload_tracks()
    pieces.pieces(project, gone, resolve)[0].file = "missing.wav"
    ui.controller.reload_tracks = lambda: None      # (it cannot be opened)
    ui.add_marker("Chorus", 1.0)
    ui.add_marker("Out", 2.0)
    at(ui, 1.0)
    copy_show(ui)
    enter(ui)
    for key in ('e', 'n', 'd', 'enter'):
        ui.mode_manager.process_key(key)
    assert all(math.isfinite(t.offset) for t in project.tracks)
    assert max(m.time for m in project.markers) == pytest.approx(6.0)
    assert max(e for s, e in spans(project, tone, resolve)) == pytest.approx(7.0)


def test_a_track_moves_past_the_next_one_shown(ui):
    """The pieces of a track move with it, and are not steps of their own"""
    from mixlab.modes.track import TracksView
    project, resolve = ui.project, ui.controller._resolve_file
    vocal, bass = project.tracks[0], project.tracks[1]
    pieces.make_pieced(project, vocal)
    pieces.split(project, vocal, 2.0, resolve)
    pieces.split(project, vocal, 4.0, resolve)
    ui.controller.reload_tracks()
    mine = pieces.pieces(project, vocal, resolve)
    view = TracksView(ui)
    ui.select_track(project.tracks.index(bass))
    view._move(-1)
    assert project.tracks == [bass] + mine + [vocal] and ui._get_current_track() is bass
    assert ui.status_message == f"{bass.name}: track 1"
    view._move(-1)
    assert ui.status_message == "Already at top"
    ui.select_track(project.tracks.index(vocal))
    view._move(-1)
    assert project.tracks == mine + [vocal, bass] and ui._get_current_track() is vocal
    view._move(1)
    assert project.tracks == [bass] + mine + [vocal]
    assert ui.status_message == f"{vocal.name}: track 2"


def test_a_track_cut_where_nothing_plays_stays_as_it_is(ui):
    from mixlab.pieces_ui import split_here, trim_here
    tone = ui.project.tracks[0]
    at(ui, 5.0)
    tone.offset = -2.0          # (its file ends at 4 s)
    ui.controller.reload_tracks()
    for act in (lambda: split_here(ui, tone), lambda: trim_here(ui, tone, True),
                lambda: trim_here(ui, tone, False)):
        act()
        assert "nothing plays at 0:05.000" in ui.status_message
        assert not tone.is_bus and tone.file == "a.wav"


def test_the_mix_is_reached_past_a_last_track_that_is_folded(ui):
    project = ui.project
    drums = new_bus(project, "Drums", folded=True)
    snare = new_track(project, "Snare")
    project.set_output(snare, drums)
    ui.controller.reload_tracks()
    ui.select_track(0)
    ui.step_track(-1)
    assert ui.current_track_idx == ui.MIX


def test_a_join_of_the_show_put_back_puts_every_track_back(ui):
    """A track starting just after the join, slid before it: still slid
    with the others"""
    from mixlab.modes.join import ShowJoinTuneMode
    project, resolve = ui.project, ui.controller._resolve_file
    tone, late = project.tracks[0], project.tracks[1]
    pieces.make_pieced(project, tone)
    pieces.split(project, tone, 2.0, resolve)
    overdub = pieces.make_pieced(project, late)
    overdub.offset = 2.05
    ui.controller.reload_tracks()
    second = pieces.pieces(project, tone, resolve)[1]
    before = second.offset
    mode = ShowJoinTuneMode(ui, [tone, late], 2.0)
    ui.mode_manager.push_mode(mode)
    mode._move(-0.1)
    assert overdub.offset == pytest.approx(1.95)
    mode._finish(keep=False)
    assert second.offset == pytest.approx(before) and overdub.offset == pytest.approx(2.05)


def test_a_track_keeps_its_takes_when_its_first_piece_goes(ui, project_dir):
    """Where each was recorded, saved with it, and plain again too"""
    from mixlab.pieces_ui import take_offset
    from mixlab.project import Project
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    tone.takes = [{'file': "a.wav", 'offset': 0.5}]
    pieces.make_pieced(project, tone)
    first, _ = pieces.split(project, tone, 2.0, resolve)
    pieces.remove(project, tone, first, resolve, close_gap=True)
    assert take_offset(ui, tone, "a.wav") == 0.5
    project.save(project_dir / "takes.mixlab")
    loaded = Project.load(project_dir / "takes.mixlab")
    assert loaded.get_track_by_id(tone.track_id).takes == [{'file': "a.wav", 'offset': 0.5}]
    assert pieces.unpiece(project, tone, resolve)
    assert tone.takes == [{'file': "a.wav", 'offset': 0.5}]


def test_a_piece_trimmed_with_its_fade_bypassed_ends_there(ui):
    from mixlab.pieces_ui import trim_here
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    first, _ = pieces.split(project, tone, 4.0, resolve)
    ui.controller.reload_tracks()
    fade = pieces.fade(first, FADE_OUT)
    ui.controller.toggle_effect(first, fade)
    assert not fade.enabled
    at(ui, 2.0)
    trim_here(ui, tone, end=True)
    assert fade.enabled and pieces.heard(project, first)[1] == pytest.approx(2.005)


def test_the_project_ends_where_its_last_piece_now_does(ui):
    """A piece with a send before its fade-out (its file read whole),
    lengthened, or the fade bypassed"""
    from mixlab.project import Effect
    project, ctl = ui.project, ui.controller
    tone = project.tracks[0]
    project.remove_track(project.tracks[1])
    piece = pieces.make_pieced(project, tone)
    pieces.set_cut(piece, FADE_OUT, 2.0)
    send = Effect("send", "Send")
    send.add_parameter("level-db", 0.0)
    piece.effects.insert(2, send)
    ctl.reload_tracks()
    assert ctl.get_length() == pytest.approx(3.005, abs=0.01)
    fade = pieces.fade(piece, FADE_OUT)
    param = fade.get_parameter("ends-at")
    param._base_value = 4.0
    ui.param_service.refresh(piece, fade, param)
    assert ctl.get_length() == pytest.approx(5.0, abs=0.01)
    ctl.toggle_effect(piece, fade)
    assert ctl.get_length() == pytest.approx(6.0, abs=0.01)


def test_a_scene_comped_on_a_track_left_without_pieces(ui):
    from mixlab.layers import Scene, Stretch
    from mixlab.pieces_ui import comp_scene
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    piece = pieces.make_pieced(project, tone)
    pieces.remove(project, tone, piece, resolve, close_gap=False)
    ui.controller.reload_tracks()
    scene = Scene("Talk")
    project.scenes.append(scene)
    project.add_stretch(Stretch(project.markers[1], project.markers[2], scene))
    comp_scene(ui, tone)
    for key in ('down', 'enter', 'down', 'enter'):
        ui.mode_manager.process_key(key)
    assert spans(project, tone, resolve) == [pytest.approx((2.0, 4.0))]
    assert "1 passage" in ui.status_message


def test_a_scene_used_to_the_end_comped_with_no_end_known(ui):
    """The track's file gone: the take's end"""
    from mixlab.layers import Scene, Stretch
    from mixlab.pieces_ui import comp_scene
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    piece = pieces.make_pieced(project, tone)
    piece.file = "missing.wav"
    ui.controller.reload_tracks = lambda: None      # (it cannot be opened)
    scene = Scene("Talk")
    project.scenes.append(scene)
    project.add_stretch(Stretch(project.markers[1], None, scene))
    comp_scene(ui, tone)
    for key in ('down', 'enter', 'down', 'enter'):
        ui.mode_manager.process_key(key)
    new = next(p for p in pieces.pieces(project, tone, resolve) if p.file == "b.wav")
    assert pieces.span(new, resolve) == pytest.approx((2.0, 6.0))


def test_a_folded_bus_s_track_is_not_called_a_piece(ui):
    from mixlab.modes.track import track_title
    project = ui.project
    bus = new_bus(project, "Drums", folded=True)
    kick = new_track(project, "Kick")
    kick.output_id = bus.track_id
    number = project.track_number(bus)
    assert track_title(project, kick) == f"Kick, in Track {number} - Drums (bus of 1)"


def test_a_piece_with_a_negative_delay_is_whole_to_its_end(engine, project_dir, monkeypatch):
    """A Delay before its fade-out plays the file up to 1 s early: read that
    much further, the fade-out moved later too; as with the file read whole"""
    from mixlab.project import Effect
    project, controller = engine
    while len(project.tracks) > 1:
        project.remove_track(project.tracks[-1])
    piece = pieces.make_pieced(project, project.tracks[0])
    pieces.set_cut(piece, FADE_OUT, 2.0)
    delay = Effect("time-delay", "Delay")
    delay.add_parameter("delay-ms", -1000.0)
    delay.ensure_on()
    piece.effects.insert(0, delay)
    controller.reload_tracks()
    out = pieces.fade(piece, FADE_OUT)
    out.parameters[0]._base_value += 0.9
    controller.apply_param(piece, out, out.parameters[0])
    sound = export(controller, project_dir / "moved.wav")
    monkeypatch.setattr(pieces, "window", lambda track: None)
    controller.reload_tracks()
    whole = export(controller, project_dir / "whole.wav")[:len(sound)]
    assert level(whole, 2.7, 2.9) > 0.01 and abs(sound - whole).max() < 1e-6


def test_the_project_ends_sooner_with_its_last_piece_s_fade(engine):
    project, controller = engine
    while len(project.tracks) > 1:
        project.remove_track(project.tracks[-1])
    piece = pieces.make_pieced(project, project.tracks[0])
    pieces.set_cut(piece, FADE_OUT, 5.0)
    controller.reload_tracks()
    assert controller.get_length() == pytest.approx(6.0, abs=0.02)
    out = pieces.fade(piece, FADE_OUT)
    out.parameters[0]._base_value = 1.0
    controller.apply_param(piece, out, out.parameters[0])
    assert controller.get_length() == pytest.approx(2.0, abs=0.02)


def current(ui):
    return ui._get_current_track()


def test_the_keys_act_on_the_track_of_the_screen(ui):
    """On a piece's screen, m and = are the piece's, back on the list the
    track's again; so for a bus's source"""
    from mixlab.modes.piece_list import PieceListMode, open_piece
    from mixlab.modes.source_list import SourceListMode, listed_sources, open_source
    project, manager = ui.project, ui.mode_manager
    tone = project.tracks[0]
    at(ui, 2.0)
    helpers.details(ui, 0)
    manager.process_key('x')
    assert current(ui) is tone
    manager.push_mode(PieceListMode(ui, tone))
    at(ui, 1.0)
    manager.process_key('x')
    assert current(ui) is tone
    piece = pieces.pieces(project, tone, ui.controller._resolve_file)[1]
    open_piece(ui, piece)
    manager.process_key('m')
    assert piece.mute and not tone.mute
    manager.process_key('left')
    manager.process_key('m')
    assert tone.mute
    manager.process_key('m')
    ui.close_screens()
    assert current(ui) is tone
    bus = new_bus(project, "Drums")
    kick = new_track(project, "Kick")
    kick.output_id = bus.track_id
    ui.current_track_idx = project.tracks.index(bus)
    manager.push_mode(SourceListMode(ui, bus))
    open_source(ui, listed_sources(project, bus)[0])
    manager.process_key('m')
    assert kick.mute and not bus.mute


def test_the_selection_stays_on_its_track_when_pieces_come_and_go(ui):
    """:cut-show with another track selected, undone and redone; the last
    piece taken out in the list"""
    from mixlab.modes.piece_list import PieceListMode
    from mixlab.pieces_ui import cut_show
    project, manager = ui.project, ui.mode_manager
    tone, other = project.tracks[0], project.tracks[1]
    ui.current_track_idx = 1
    ui.add_marker("Talk", 1.0), ui.add_marker("Song", 2.0)
    ui.history.note(project)
    at(ui, 1.2)
    cut_show(ui)
    enter(ui)
    ui.after_key()
    for key in (None, 'c-z', 'c-y'):
        if key:
            manager.process_key(key)
        assert current(ui) is other and project.folded_into(other) is None
        assert any(line.startswith("> ") and "Tone B" in line for line in helpers.shown(manager.current_mode)[0])
    ui.current_track_idx = project.tracks.index(tone)
    manager.push_mode(PieceListMode(ui, tone))
    at(ui, 2.5)
    for key in 'dd':
        manager.process_key(key)
    assert len(pieces.pieces(project, tone, ui.controller._resolve_file)) == 1
    assert current(ui) is tone
    manager.process_key('left')
    assert current(ui) is tone


def test_a_track_gone_gives_the_selection_to_one_shown(ui):
    project = ui.project
    pieces.make_pieced(project, project.tracks[0])
    ui.current_track_idx = 0        # (the piece)
    tone = project.tracks[1]
    project.remove_track(project.tracks[0])
    assert current(ui) is tone
    while project.tracks:
        project.remove_track(project.tracks[0])
    assert ui.current_track_idx == ui.MIX and current(ui).is_mix


def test_a_take_among_hidden_tracks_is_shown_by_their_bus(ui):
    """Its series' last take in a folded bus, itself in another"""
    project = ui.project
    tone, other = project.tracks[0], project.tracks[1]
    inner, outer = new_bus(project, "Takes", folded=True), new_bus(project, "All", folded=True)
    other.name, other.output_id = "Tone A take 1", inner.track_id
    inner.output_id = outer.track_id
    ui.take_row = ui.take_plan(tone)
    assert project.tracks[ui.take_row_after()] is outer
    assert ui.describe_track(other) == f"Tone A take 1, of Track {project.track_number(outer)}"
    ui.current_track_idx = project.tracks.index(other)
    ui.mode_manager.current_mode.on_enter()
    assert current(ui) is outer


def test_a_take_recorded_from_a_piece_is_its_track_s(ui):
    """Named after the track, right after it, with its effects"""
    project = ui.project
    tone = project.tracks[0]
    at(ui, 2.0)
    piece = pieces.make_pieced(project, tone)
    tone.effects.append(effect_of("lowpass", cutoff_freq=900.0))
    ui.controller.reload_tracks()
    ui.current_track_idx = project.tracks.index(piece)
    assert ui._recorded_from(piece) is tone and ui._recorded_from(tone) is tone
    ui.take_row = plan = ui.take_plan(ui._recorded_from(current(ui)))
    assert plan["name"] == "Tone A take 1"
    ui.finish_take({"path": str(project.filepath.parent / "b.wav"), "start": 1.0, "frames": SR, "track": tone})
    take = next(t for t in project.tracks if t.name == "Tone A take 1")
    assert project.tracks.index(take) == project.tracks.index(tone) + 1
    assert any(e.effect_id == "lowpass" for e in take.effects)
    assert project.folded_into(take) is None and current(ui) is take


def test_cuts_a_hair_apart_are_the_same_cut(ui, monkeypatch):
    """The show cut again and again between markers at sample positions:
    every track cut at the same places, nothing of a passage left in, the
    markers kept in order"""
    import random
    from mixlab.engine import MixEngineController
    from mixlab.pieces_ui import cut_show
    project, resolve = ui.project, ui.controller._resolve_file
    here = [0.0]
    monkeypatch.setattr(MixEngineController, "current_position",
                        property(lambda s: here[0], lambda s, v: None))
    monkeypatch.setattr(ui.controller, "reload_tracks", lambda *a, **k: None)
    monkeypatch.setattr(ui.controller, "get_length", lambda: 4000.0)
    monkeypatch.setattr(pieces, "fit_show_join", lambda *a: None)
    monkeypatch.setattr(pieces, "file_seconds", lambda path: 4000.0)
    tone, other = project.tracks[0], project.tracks[1]
    tone.offset = other.offset = 0.0
    draw, time, markers = random.Random(5), 0.0, []
    for i in range(80):
        time += draw.randrange(48000 * 5, 48000 * 60) / 48000
        markers.append(ui.add_marker(f"m{i}", time))
    expected = [(0.0, 0.0)]          # (where it plays, what of the file) of each piece
    for i in range(0, 78, 2):       # (a talk, then the songs between two cuts)
        for start, end in ((markers[i], markers[i + 1]),) + (
                ((markers[i - 1], markers[i]),) if i % 6 == 4 else ()):
            a, b = start.time, end.time
            here[0] = a
            cut_show(ui)
            enter(ui)
            assert end.time == a and start.number < end.number
            offset = max(e for e in expected if e[0] <= b + 1e-4)
            expected = ([e for e in expected if e[0] < a - 1e-4] + [(a, offset[1] + b - offset[0])]
                        + [(t - (b - a), f) for t, f in expected if t > b + 1e-4])
    for bus in (tone, other):
        found = pieces.pieces(project, bus, resolve)
        assert len(found) == len(expected)
        for piece, (at_, of_file) in zip(found, expected):
            start = pieces.span(piece, resolve)[0]
            assert start == pytest.approx(at_, abs=1e-3)
            assert start - piece.offset == pytest.approx(of_file, abs=1e-3)


def test_down_goes_through_pieces_starting_between_two_frames(ui):
    """The position heard is a frame, just before such a start"""
    from mixlab.modes.piece_list import PieceListMode
    project, resolve, manager = ui.project, ui.controller._resolve_file, ui.mode_manager
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    for k in range(1, 5):
        assert pieces.split(project, tone, k + 0.0000117 * k, resolve)
    ui.controller.reload_tracks()
    at(ui, 0.0)
    screen = PieceListMode(ui, tone)
    manager.push_mode(screen)
    for k in range(1, 5):
        manager.process_key('down')
        at(ui, pieces.span(screen._pieces()[k], resolve)[0])
        assert screen._selected_row() == k
        screen._chosen = None
        assert screen._selected_row() == k
    # (']' there: nothing of the piece would be left)
    manager.process_key(']')
    assert "nothing would be left" in ui.status_message and len(screen._pieces()) == 5


def test_a_passage_is_taken_out_of_every_piece_playing_there(ui):
    """Two pieces one over the other: both cut, or what lies under would
    play on, later than the rest"""
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    piece = pieces.make_pieced(project, tone)
    over = pieces.place(project, tone, piece, 0.5, resolve, copy=True)
    pieces.splice(project, tone, 1.0, 2.0, resolve)
    found = pieces.pieces(project, tone, resolve)
    assert len(found) == 4
    assert sorted(round(p.offset, 6) for p in found) == \
        sorted(round(o, 6) for o in (piece.offset, piece.offset - 1, over.offset, over.offset - 1))
    assert spans(project, tone, resolve)[2][0] == spans(project, tone, resolve)[3][0] == 1.0


def test_a_track_starting_before_the_project_moves_later_as_heard(ui):
    """Its file's first seconds, before 0:00, are not heard: nor once a
    passage is played before it"""
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    tone.offset = -2.0
    pieces.make_pieced(project, tone)
    pieces.copy_passage(project, tone, 1.0, 2.0, 0.0, resolve)
    found = pieces.pieces(project, tone, resolve)
    assert [pieces.span(p, resolve)[0] for p in found] == pytest.approx([0.0, 1.0, 2.0, 3.0])
    assert [p.offset for p in found] == pytest.approx([-3.0, -1.0, -1.0, -1.0])


def test_fades_follow_the_show_as_markers_do(ui, monkeypatch):
    """The master mix's fade-out and a cut track's own, after :cut-show and
    :copy-show; the Start marker stays at 0"""
    from mixlab.fades import TIME
    from mixlab.pieces_ui import _copy_show_to, _show_tracks, cut_show
    project, resolve = ui.project, ui.controller._resolve_file
    tone, mix = project.tracks[0], project.mix_track

    def faded(track, kind, time):
        effect = effect_of(kind, **{TIME[kind].replace("-", "_"): time, "length_ms": 500.0})
        track.effects.append(effect)
        return lambda: effect.get_parameter(TIME[kind])._base_value
    master, start = faded(mix, FADE_OUT, 5.0), faded(mix, FADE_IN, 0.0)
    own, inside = faded(tone, FADE_OUT, 4.0), faded(tone, FADE_IN, 1.5)
    monkeypatch.setattr(pieces, "fit_show_join", lambda *a: None)
    ui.add_marker("Talk", 1.0), ui.add_marker("Song", 2.0)
    ui.controller.reload_tracks()
    at(ui, 1.2)
    cut_show(ui)
    enter(ui)
    assert (master(), start(), own(), inside()) == (4.0, 0.0, 3.0, 1.0)
    _copy_show_to(ui, _show_tracks(ui), 1.0, 2.5, 0.0, "Song")
    assert (master(), start(), own(), inside()) == (5.5, 0.0, 4.5, 2.5)
    assert [m.time for m in project.markers if m.number == 0] == [0.0]
    assert "Song copy" in [m.name for m in project.markers if m.time == 0.0]
    # (on one track: its own fades only)
    pieces.splice(project, tone, 0.0, 1.0, resolve)
    assert (master(), own()) == (5.5, 3.5)
    pieces.insert(project, tone, 1.0, "b.wav", 2.0, resolve)
    assert (master(), own()) == (5.5, 5.5)
    first = pieces.pieces(project, tone, resolve)[0]
    pieces.remove(project, tone, first, resolve, close_gap=True)      # (0.5 s long)
    assert own() == 5.0


def test_a_copy_of_a_track_plays_its_automation(ui):
    """:duplicate, a take, a monitor track: heard at once, not only once
    the project is loaded again"""
    project = ui.project
    tone = project.tracks[0]
    gain = tone.volume_effect
    automate(ui.add_marker("Low", 2.0), tone, gain, gain.parameters[0], -20.0)
    gain.parameters[0].automations.sort(key=lambda a: a.marker.time)
    ui.param_service.refresh(tone, gain, gain.parameters[0])
    new, _ = ui.take_track(ui.take_plan(tone), "b.wav", tone)
    assert gain.parameters[0].envelope
    assert new.volume_effect.parameters[0].envelope == gain.parameters[0].envelope


def test_undo_keeps_two_stretches_over_the_same_passage(ui):
    from mixlab.layers import Stretch
    project = ui.project
    tone, other = project.tracks[0], project.tracks[1]
    here, there = ui.add_marker("Here", 1.0), ui.add_marker("There", 2.0)
    for track, value in ((tone, -6.0), (other, -12.0)):
        gain = track.volume_effect
        project.add_stretch(Stretch(here, there, None)).set_value(track, gain, gain.parameters[0], value)
    project.dirty = True
    ui.history.note(project)
    tone.name = "Voice"
    project.dirty = True
    ui.history.note(project)
    for key in ('c-z', 'c-y'):
        ui.mode_manager.process_key(key)
        assert [v.value for s in ui.project.stretches for v in s.all_values()] == [-6.0, -12.0]


def test_a_piece_s_plugin_with_two_parameters_named_alike(ui):
    from mixlab.project import Effect, EffectParameter
    effect = Effect("lowpass", "Twice")
    effect.parameters = [EffectParameter("Gain", 1.0), EffectParameter("Q", 2.0),
                         EffectParameter("Gain", 3.0)]
    copy = pieces._copy_effect(effect)
    assert [(p.name, p._base_value) for p in copy.parameters] == \
        [("Gain", 1.0), ("Q", 2.0), ("Gain", 3.0)]


def test_no_cut_in_the_middle_of_a_long_fade(ui):
    """It would jump: said, nothing changed; in its outer half too, where x
    said that nothing plays"""
    from mixlab.fades import LENGTH, TIME
    from mixlab.pieces_ui import cut_show, splice_out, split_here
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 3.0, resolve)
    for piece, kind, time in ((first, FADE_OUT, 4.0), (second, FADE_IN, 2.0)):
        fade = pieces.fade(piece, kind)
        fade.get_parameter(LENGTH)._base_value = 2000.0
        fade.get_parameter(TIME[kind])._base_value = time
    ui.add_marker("A", 2.5), ui.add_marker("B", 4.5)
    ui.controller.reload_tracks()
    before = project.to_data()
    at(ui, 2.5)
    for act in (split_here, splice_out, cut_show):
        act(ui, tone)
        if act is not split_here:
            enter(ui)
        assert "a cut there would be heard" in ui.status_message
        assert project.to_data() == before
    assert pieces.fading_at(project, tone, 3.0, resolve) is None      # (the join itself)
    at(ui, 1.5)
    split_here(ui, tone)
    assert len(pieces.pieces(project, tone, resolve)) == 3


def test_a_file_written_again_has_its_new_length_once_opened_again(tmp_path):
    import numpy as np
    import soundfile
    path = str(tmp_path / "take.wav")
    assert pieces.file_seconds(path) is None
    soundfile.write(path, np.zeros(SR), SR)
    assert pieces.file_seconds(path) == 1
    soundfile.write(path, np.zeros(SR * 3), SR)
    assert pieces.file_seconds(path) == 1           # (as the engine plays it)
    had = pieces.forget_lengths()
    assert pieces.file_seconds(path) == 3
    pieces.restore_lengths(had)
    assert pieces.file_seconds(path) == 1
    pieces.keep_lengths({})                         # (no longer open)
    assert pieces.file_seconds(path) == 3


def test_the_show_s_commands_without_a_project():
    from mixlab import pieces_ui
    from mixlab.interface import MixLabInterface
    interface = MixLabInterface(output="none")
    try:
        for act in (pieces_ui.cut_show, pieces_ui.copy_show, pieces_ui.tune_show_join):
            interface.status_message = ""
            assert act(interface) and interface.status_message == "No project loaded"
    finally:
        interface.controller.disconnect()


def tuned(ui, screen, *keys):
    """The history's steps added by keys on a screen, and whether saved"""
    ui.history.note(ui.project)
    ui.project.dirty = False
    ui.history.saved = ui.project.to_data()
    steps = len(ui.history.steps)
    ui.mode_manager.push_mode(screen)
    for key in keys:
        ui.mode_manager.process_key(key)
        ui.after_key()
    # (not the step saying that an undo went back)
    return sum(s.back_to is None for s in ui.history.steps[steps:]), ui.project.dirty


def test_a_join_tuned_is_one_step_and_none_put_back(ui):
    from mixlab.modes.join import JoinTuneMode, ShowJoinTuneMode
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, resolve)
    ui.controller.reload_tracks()

    def screens():
        return JoinTuneMode(ui, tone, first, second), ShowJoinTuneMode(ui, [tone], 2.0)
    for k in (0, 1):
        before = project.to_data()
        assert tuned(ui, screens()[k], 'end', 'delete', 'pagedown', 'escape') == (0, False)
        assert project.to_data() == before
        assert tuned(ui, screens()[k], 'end', 'u', 'enter') == (0, False)
        assert tuned(ui, screens()[k], 'end', 'delete', 'enter') == (1, True)
        ui.mode_manager.process_key('c-z')
        assert project.to_data() == before


def test_a_join_tuned_with_a_fade_bypassed_is_heard_and_put_back(ui, monkeypatch):
    from mixlab.modes.join import JoinTuneMode
    project, resolve = ui.project, ui.controller._resolve_file
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    first, second = pieces.split(project, tone, 2.0, resolve)
    fade = pieces.fade(first, FADE_OUT)
    fade.enabled = False
    ui.controller.reload_tracks()
    given = []
    reload = ui.controller.reload_tracks
    monkeypatch.setattr(ui.controller, "reload_tracks",
                        lambda *a, **k: (given.append(fade.enabled), reload(*a, **k)))
    ui.mode_manager.push_mode(JoinTuneMode(ui, tone, first, second))
    ui.mode_manager.process_key('end')
    assert given == [True]
    ui.mode_manager.process_key('escape')
    assert given == [True, False]


def test_an_object_undo_refreshes_never_lacks_its_values():
    """The display reads it from another thread meanwhile"""
    import threading
    from mixlab.project import Track, _refreshed
    old, stop, lost = Track("Tone", "a.wav"), threading.Event(), []

    def read():
        while not stop.is_set():
            try:
                old.name, old.effects, old.mute
            except AttributeError as e:
                lost.append(e)
                return
    reader = threading.Thread(target=read)
    reader.start()
    try:
        for k in range(20000):
            assert _refreshed(old, Track(f"Tone {k}", "a.wav")) is old
    finally:
        stop.set()
        reader.join()
    assert not lost and old.name == "Tone 19999"


def test_a_value_typed_takes_the_place_of_the_one_shown(ui):
    """3000 on 1000 is 3000, not 10003000; edited first, it is typed on;
    a name offered is typed on"""
    from mixlab.modes.effect import ParamAdjustMode
    manager, tone = ui.mode_manager, ui.project.tracks[0]
    effect = effect_of("lowpass")
    tone.effects.append(effect)
    ui.controller.reload_tracks()
    param = effect.get_parameter("cutoff-freq") or effect.parameters[0]
    param._base_value = 1000.0

    def adjusted(*keys):
        manager.push_mode(ParamAdjustMode(ui, tone, effect, param))
        for key in keys:
            manager.process_key(key)
        manager.process_key('enter')
        return param._base_value
    assert adjusted(*"3000") == 3000.0
    assert adjusted('backspace', '5') == 3005.0
    assert adjusted('left', '1') == 30015.0
    assert adjusted('up', *"200") == 200.0
    asked = []
    for value, expected in ((True, "0.5"), (False, "0.20.5")):
        ui.prompt_text("Ramp", asked.append, initial="0.2", value=value)
        helpers.typed(manager, "0.5")
        manager.process_key('enter')
        assert asked[-1] == expected


def test_the_amplitude_is_typed_as_shown_in_percent(ui):
    from mixlab.effects import effect_info
    from mixlab.modes.effect import ParamAdjustMode, value_text
    manager, tone = ui.mode_manager, ui.project.tracks[0]
    effect = effect_of("amplitude")
    tone.effects.append(effect)
    ui.controller.reload_tracks()
    param = effect.parameters[0]
    info = effect_info("amplitude").param(param.name)
    assert value_text(info, 0.07) == "7" and info.format(0.07) == "7 %"
    assert info.range_text() == "range 0 to 100 %" and info.parse("20%") == 0.2
    manager.push_mode(ParamAdjustMode(ui, tone, effect, param))
    assert any("100 %" in line for line in helpers.shown(manager.current_mode)[0])
    helpers.typed(manager, "20")
    manager.process_key('enter')
    assert param._base_value == 0.2 and "20 %" in ui.status_message


def test_a_marker_is_dropped_from_a_track_s_screen_and_its_pieces(ui):
    from mixlab.keyboard import marker_key
    from mixlab.modes.piece_list import PieceListMode
    project, manager = ui.project, ui.mode_manager
    before = len(project.markers)
    at(ui, 1.0)
    helpers.details(ui, 0)
    manager.process_key(marker_key())
    pieces.make_pieced(project, project.tracks[0])
    ui.controller.reload_tracks()
    manager.push_mode(PieceListMode(ui, project.tracks[1]))
    at(ui, 2.0)
    manager.process_key(marker_key())
    assert len(project.markers) == before + 2
    assert {1.0, 2.0} <= {round(m.time, 3) for m in project.markers}


def test_the_join_tuned_is_the_one_heard(ui):
    """:hear-join repeats from a second before: the piece before is then
    the one selected; Up or Down choose another"""
    from mixlab.modes.piece_list import PieceListMode
    project, resolve, manager = ui.project, ui.controller._resolve_file, ui.mode_manager
    tone = project.tracks[0]
    pieces.make_pieced(project, tone)
    pieces.split(project, tone, 2.0, resolve)
    pieces.split(project, tone, 4.0, resolve)
    ui.controller.reload_tracks()
    screen = PieceListMode(ui, tone)
    manager.push_mode(screen)
    third = screen._pieces()[2]
    at(ui, 4.0)
    screen._on_piece('hear_join')
    manager.global_hotkeys._end_repeat()
    ui.controller.pause()
    at(ui, 3.3)
    assert screen._selected_row() == 1
    screen._on_piece('tune_join')
    assert manager.current_mode.after is third
    manager.process_key('escape')
    at(ui, 2.5)
    screen._on_piece('tune_join')
    assert manager.current_mode.after is screen._pieces()[1]
