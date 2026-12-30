# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Undo, redo and the history (mixlab/history.py)"""

import copy

import pytest

from mixlab import history
from mixlab.interface import MixLabInterface
from mixlab.project import Effect


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    interface.controller.disconnect()


def gain(ui, i=0):
    track = ui.project.tracks[i]
    return track, track.volume_effect, track.volume_effect.parameters[0]


def engine_gain(ui, i=0):
    track, effect, param = gain(ui, i)
    return ui.controller.param_value(track, effect, param, 0.0)


def press(ui, *keys):
    for key in keys:
        ui.mode_manager.process_key(key)


def test_a_volume_raised_three_times_is_one_step_undone_and_redone(ui):
    ui.select_track(0)
    press(ui, '=', '=', '=')
    assert gain(ui)[2]._base_value == 3.0
    assert len(ui.history.steps) == 1
    assert ui.history.steps[0].say == "Tone A: Volume/Gain 0.0 dB -> 3.0 dB"
    press(ui, 'c-z')
    assert gain(ui)[2]._base_value == 0.0 and engine_gain(ui) == pytest.approx(0.0)
    assert ui.status_message == "Undone: Tone A: Volume/Gain 0.0 dB -> 3.0 dB"
    press(ui, 'c-z')
    assert ui.status_message == "Nothing to undo"
    press(ui, 'c-y')
    assert gain(ui)[2]._base_value == 3.0 and engine_gain(ui) == pytest.approx(3.0)
    press(ui, 'c-y')
    assert ui.status_message == "Nothing to redo"


def test_another_parameter_or_a_pause_starts_another_step(ui, monkeypatch):
    ui.select_track(0)
    press(ui, '=', '=', 'l')              # the volume, then the pan
    assert len(ui.history.steps) == 2
    clock = [1000.0]
    monkeypatch.setattr(history.time, 'time', lambda: clock[0])
    press(ui, 'l')                        # (the pan again: merged)
    clock[0] += history.MERGE_SECONDS + 1
    press(ui, 'l')                        # (after a pause: a step of its own)
    assert len(ui.history.steps) == 3


def test_undo_restores_in_place_the_screens_and_the_engine_keep_their_objects(ui):
    from mixlab.modes.effect import EffectParameterMode
    track, effect, param = gain(ui)
    lowpass = track.effects[2]
    ui.mode_manager.push_mode(EffectParameterMode(ui, 0, 2))
    lowpass.parameters[0]._base_value = 9000.0
    ui.param_service.refresh(track, lowpass, lowpass.parameters[0])
    ui.project.dirty = True
    ui.after_key()
    ui.undo()
    # The same objects, the old value, the screen still open
    assert ui.project.tracks[0] is track and track.effects[2] is lowpass
    assert lowpass.parameters[0]._base_value == 15000.0
    assert isinstance(ui.mode_manager.current_mode, EffectParameterMode)
    i = ui.controller.engine_index(track)
    assert ui.controller.engine.param_value(i, 2, 0, 0.0) == pytest.approx(15000.0)


def test_an_effect_added_is_removed_by_undo_and_back_by_redo(ui):
    track = ui.project.tracks[1]
    effect = Effect("amplitude", "Amplitude")
    effect.add_parameter("amplitude", 0.5)
    track.effects.append(effect)
    ui.project.dirty = True
    ui.controller.rebuild_track(track)
    ui.after_key()
    assert ui.history.steps[-1].say == "Tone B: Amplitude added"
    ui.undo()
    assert [e.name for e in track.effects] == ["Volume/Gain", "Pan"]
    ui.redo()
    assert track.effects[-1].name == "Amplitude"
    assert track.effects[-1].parameters[0]._base_value == 0.5
    i = ui.controller.engine_index(track)
    assert ui.controller.engine.param_value(i, len(track.effects) - 1, 0, 0.0) == pytest.approx(0.5)


def test_a_mute_is_undone_a_solo_is_not(ui):
    ctl, (a, b) = ui.controller, ui.project.tracks[:2]
    ui.select_track(0)
    press(ui, '=', 'm')
    ui.select_track(1)
    press(ui, 'm', 's')                   # the solo: not a step
    assert [s.say for s in ui.history.steps[1:]] == ["Tone A muted", "Tone B muted"]
    press(ui, 'c-z')
    assert ui.status_message == "Undone: Tone B muted"
    assert a.mute and not b.mute and b.solo
    assert ctl._mutes()[:2] == [True, False]
    press(ui, 'c-z')
    assert not a.mute and gain(ui)[2]._base_value == 1.0
    press(ui, 'c-y', 'c-y')
    assert a.mute and b.mute and b.solo and ctl._mutes()[:2] == [True, True]
    # Unmuted later (not at once, which is no change at all)
    ui.history.seal()
    press(ui, 's')
    ui.select_track(0)
    press(ui, 'm')
    assert ui.history.steps[-1].say == "Tone A unmuted"
    # Muting a soloed track removes its solo: undone, it is heard, not soloed
    press(ui, 's', 'm')
    assert a.mute and not a.solo
    history.go_to(ui, 0)
    assert not a.mute and not a.solo and not ui.project.dirty


def test_undoing_back_to_what_was_saved_clears_the_unsaved_mark(ui):
    ui.select_track(0)
    press(ui, '=')
    assert ui.project.dirty
    ui.undo()
    assert not ui.project.dirty
    ui.redo()
    assert ui.project.dirty
    assert ui.save_project()
    ui.undo()
    assert ui.project.dirty


def test_a_change_after_going_back_keeps_the_steps_undone(ui):
    ui.select_track(0)
    press(ui, '=')
    ui.select_track(1)
    press(ui, '=')
    ui.undo()
    ui.undo()
    press(ui, 'l')                        # a new change, back in time
    says = [s.say for s in ui.history.steps]
    assert says[2] == "back 2 steps" and says[3].startswith("Tone B: Pan ")
    # Undoing walks back through all of it
    ui.undo()
    ui.undo()
    assert gain(ui, 0)[2]._base_value == 1.0 and gain(ui, 1)[2]._base_value == 1.0


def test_the_history_goes_back_to_any_step(ui):
    ui.select_track(0)
    press(ui, '=')
    ui.select_track(1)
    press(ui, '=', 'l')
    from mixlab.commands import CommandRegistry
    CommandRegistry(ui).execute("history")
    selector = ui.mode_manager.current_mode
    lines = [display for display, _ in selector.filtered_items]
    assert lines[0].startswith("(now) you, ") and "Pan " in lines[0]
    assert lines[-1] == "The project as loaded"
    # Down: into the list, on the state now; Down twice more, Enter: the
    # state after the first step
    press(ui, 'down', 'down', 'down', 'enter')
    assert gain(ui, 0)[2]._base_value == 1.0 and gain(ui, 1)[2]._base_value == 0.0
    assert ui.status_message == "Undone 2 steps"
    assert ui.history.position == 1
    ui.go_back_to(3)
    assert gain(ui, 1)[2]._base_value == 1.0 and ui.status_message == "Redone 2 steps"


def test_a_marker_moved_is_put_back_and_stays_the_same_marker(ui):
    from mixlab.modes.marker import MarkerScreen
    marker = ui.project.add_marker("Song", 2.0)
    ui.project.dirty = True
    ui.after_key()
    ui.mode_manager.push_mode(MarkerScreen(ui, marker))
    ui.project.move_marker(marker, 3.0)
    ui.project.dirty = True
    ui.after_key()
    assert "moved 2.000 -> 3.000 s" in ui.history.steps[-1].say
    ui.undo()
    assert marker in ui.project.markers and marker.time == 2.0
    assert isinstance(ui.mode_manager.current_mode, MarkerScreen)
    ui.undo()
    assert marker not in ui.project.markers
    # (its screen closed: the marker is gone)
    assert not isinstance(ui.mode_manager.current_mode, MarkerScreen)


def test_a_marker_time_accepted_as_offered_moves_nothing(ui):
    """The time offered has milliseconds only: Enter keeps the marker on
    its very sample (:goto asks in the same way)"""
    from mixlab.modes.marker import MarkerScreen
    time = 100019 / 48000               # (2.08372916...)
    marker = ui.project.add_marker("Song", time)
    ui.project.dirty = True
    ui.after_key()
    steps = len(ui.history.steps)
    screen = MarkerScreen(ui, marker)
    ui.mode_manager.push_mode(screen)
    screen._type_time()
    press(ui, 'enter')
    ui.after_key()
    assert marker.time == time and len(ui.history.steps) == steps
    assert ui.status_message == f"Marker {marker.number} stays at 0:02.084"
    # Typed, it is the time typed; nonsense is refused, the prompt still open
    screen._type_time()
    press(ui, 'x', 'enter')
    assert ui.status_message == "Expected seconds, M:SS or H:MM:SS"
    press(ui, 'c-u', *"2.084", 'enter')
    assert marker.time == 2.084

    places = []
    ui.prompt_time("Go", time, places.append)
    press(ui, 'enter')
    assert places == [time]


# ----------------------------------------------------------------------
# Found by review
# ----------------------------------------------------------------------

def test_undo_in_a_project_never_saved(project_dir):
    from mixlab.project import Track
    ui = MixLabInterface(output="none")
    try:
        project = ui.ensure_project()
        track = Track("A", str(project_dir / "a.wav"))
        track.ensure_builtin_effects()
        project.add_track(track)
        project.dirty = True
        ui.controller.load_project(project)
        ui.after_key()
        assert ui.undo()
        assert ui.status_message.startswith("Undone: track A removed") or not project.tracks
        assert project.tracks == [] and project.filepath is None
        ui.redo()
        assert [t.name for t in project.tracks] == ["A"]
    finally:
        ui.controller.disconnect()


def test_undo_after_saving_elsewhere_keeps_the_tracks_files(ui, tmp_path_factory):
    from pathlib import Path
    ui.select_track(0)
    press(ui, '=')
    other = tmp_path_factory.mktemp("elsewhere")
    assert ui.save_project(other / "moved.mixlab")
    files = [t.file for t in ui.project.tracks]
    press(ui, 'c-z')
    assert gain(ui)[2]._base_value == 0.0
    assert [t.file for t in ui.project.tracks] == files
    assert all(Path(ui.controller._resolve_file(t)).exists() for t in ui.project.tracks)


def test_a_state_that_cannot_be_loaded_leaves_the_project_as_it_was(ui):
    ui.select_track(0)
    press(ui, '=')
    before = ui.project.to_data()
    tracks = list(ui.project.tracks)
    ui.history.steps[0].before = {'format': 'something else'}
    press(ui, 'c-z')
    assert ui.status_message.startswith("Cannot undo:")
    assert ui.project.to_data() == before and ui.project.tracks == tracks
    assert ui.history.position == 1


def test_undo_waits_while_a_value_is_being_adjusted(ui):
    from mixlab.modes.effect import ParamAdjustMode
    track, effect, param = gain(ui, 1)
    ui.select_track(1)
    press(ui, '=')
    ui.mode_manager.push_mode(ParamAdjustMode(ui, track, effect, param))
    press(ui, 'up')
    press(ui, 'c-z')
    assert ui.status_message == "Finish adjusting the value first (Enter keeps it, Escape puts it back)"
    press(ui, 'escape')
    assert param._base_value == 1.0
    press(ui, 'c-z')
    assert param._base_value == 0.0


def test_things_added_one_after_the_other_are_steps_of_their_own(ui):
    project = ui.project
    track = project.tracks[1]
    for name in ("A", "B"):
        effect = Effect("amplitude", name)
        effect.add_parameter("amplitude", 0.5)
        track.effects.append(effect)
        project.dirty = True
        ui.after_key()
    project.add_marker("One", 5.0)
    ui.after_key()
    project.add_marker("Two", 5.5)
    ui.after_key()
    assert [s.say for s in ui.history.steps] == [
        "Tone B: A added", "Tone B: B added", "marker One added", "marker Two added"]


def test_saving_ends_a_step_so_what_was_saved_can_be_gone_back_to(ui):
    ui.select_track(0)
    press(ui, '=')
    assert ui.save_project()
    press(ui, '=')
    assert len(ui.history.steps) == 2
    press(ui, 'c-z')
    assert gain(ui)[2]._base_value == 1.0 and not ui.project.dirty


def test_a_change_undone_by_hand_leaves_no_step(ui):
    ui.select_track(0)
    press(ui, '=', '-')
    assert ui.history.steps == []
    press(ui, 'c-z')
    assert ui.status_message == "Nothing to undo"


def test_the_default_ramp_is_a_change_even_with_nothing_automated(ui):
    from mixlab.commands import CommandRegistry
    project = ui.project
    for marker in list(project.markers[1:]):
        project.remove_marker(marker.number)
    ui.after_key()
    ui.project.dirty = False
    ui.history.mark_saved(project)
    CommandRegistry(ui).execute("default-ramps")
    press(ui, 'enter')
    mode = ui.mode_manager.current_mode
    mode.buffer.text = "0.7"
    press(ui, 'enter')
    assert project.default_automation_step_ramp == 0.7 and project.dirty
    assert ui.history.steps[-1].say == "automation defaults changed"
    press(ui, 'c-z')
    assert project.default_automation_step_ramp == 1.0


def test_an_effect_among_others_of_the_same_name_gets_its_own_values_back(ui):
    from mixlab.modes.effect import EffectParameterMode
    project = ui.project
    track = project.tracks[0]
    first, second = track.effects[2], track.effects[3]
    ui.mode_manager.push_mode(EffectParameterMode(ui, 0, 3))
    shown = ui.mode_manager.current_mode._shown_effect
    assert shown is second
    track.remove_effect(first)
    project.dirty = True
    ui.controller.rebuild_track(track)
    ui.after_key()
    ui.undo()
    assert track.effects[3] is second and second.parameters[0]._base_value == 16000
    assert track.effects[2].parameters[0]._base_value == 15000


def test_a_marker_deleted_comes_back_and_the_others_stay_themselves(ui):
    project = ui.project
    one = project.add_marker("One", 5.0)
    ui.after_key()
    ui.history.seal()
    two = project.add_marker("Two", 5.5)
    ui.after_key()
    project.remove_marker(one.number)
    ui.after_key()
    assert ui.history.steps[-1].say == "marker One removed"
    ui.undo()
    assert [m.name for m in project.markers][-2:] == ["One", "Two"]
    assert project.markers[-1] is two and two.time == 5.5


def test_a_muted_track_deleted_comes_back_muted(ui):
    project = ui.project
    track = project.tracks[1]
    ui.controller.toggle_mute(track)
    ui.after_key()
    project.remove_track(track)
    ui.controller.remove_track(track)
    ui.after_key()
    ui.undo()
    assert project.tracks[1].mute
    assert ui.controller._mutes()[1]


def test_undo_waits_while_markers_are_tuned_or_text_typed(ui):
    from mixlab.modes.marker import MarkerTuneMode
    ui.select_track(0)
    press(ui, '=')
    ui.mode_manager.push_mode(MarkerTuneMode(ui, ui.project.markers[1]))
    press(ui, 'c-z')
    assert ui.status_message.startswith("Finish tuning the markers first")
    ui.mode_manager.pop_mode()
    ui.prompt_text("Name", lambda text: None)
    press(ui, 'c-z')
    assert ui.status_message.startswith("Finish typing first") or ui.editing() == "typing"
    assert gain(ui)[2]._base_value == 1.0


def test_undo_to_the_state_loaded_keeps_a_plugins_values_on_their_controls(project_dir):
    # A limiter saved with its parameters in another order than the
    # plugin's: loading puts them in the plugin's (the engine takes them
    # by position); undoing back to the state loaded must too
    import yaml
    data = yaml.safe_load((project_dir / "test.mixlab").read_text())
    data['tracks'].insert(0, {'track_id': 0, 'description': 'Mix', 'effects': [
        {'effect_id': 'limiter', 'name': 'Limiter',
         'parameters': [{'release-ms': 300}, {'ceiling-db': -6}]}]})
    (project_dir / "test.mixlab").write_text(yaml.dump(data))
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        mix = ui.project.mix_track
        limiter = next(e for e in mix.effects if e.effect_id == "limiter")
        order = [p.name for p in limiter.parameters]
        assert order != ['release-ms', 'ceiling-db']     # (aligned)
        ui.select_track(0)
        press(ui, '=')
        assert ui.history.steps[0].say == "Tone A: Volume/Gain 0.0 dB -> 1.0 dB"
        press(ui, 'c-z')
        assert [p.name for p in limiter.parameters] == order
        for param in limiter.parameters:
            assert ui.controller.param_value(mix, limiter, param, 0.0) == \
                pytest.approx(param._base_value)
        ceiling = next(p for p in limiter.parameters if p.name == 'ceiling-db')
        assert ui.controller.param_value(mix, limiter, ceiling, 0.0) == pytest.approx(-6.0)
    finally:
        ui.controller.disconnect()


def test_a_state_the_engine_refuses_leaves_the_project_and_the_engine_as_they_were(ui, project_dir):
    project = ui.project
    track = project.tracks[1]
    project.remove_track(track)
    ui.controller.remove_track(track)
    ui.after_key()
    assert len(ui.history.steps) == 1
    names = [t.name for t in project.tracks]
    # The track's file is damaged since: the engine cannot open it
    (project_dir / "b.wav").write_bytes(b"not a sound")
    press(ui, 'c-z')
    assert ui.status_message.startswith("Cannot undo: the engine refused that state")
    assert [t.name for t in project.tracks] == names
    assert ui.controller._order == project.tracks
    assert ui.history.position == 1
    # The next change is a step of its own, undone alone
    ui.select_track(0)
    press(ui, '=')
    assert len(ui.history.steps) == 2
    press(ui, 'c-z')
    assert ui.status_message == "Undone: Tone A: Volume/Gain 0.0 dB -> 1.0 dB"
    assert [t.name for t in project.tracks] == names


def _automation_changed(ui, automation, value):
    automation.value = value
    ui.param_service.refresh(automation.track, automation.effect, automation.parameter)
    ui.project.dirty = True
    ui.after_key()


def test_two_automations_at_a_marker_changed_one_after_the_other_are_two_steps(ui):
    drop = ui.project.markers[1]
    a, b = drop.automations[0], drop.automations[1]
    old_a, old_b = a.value, b.value
    _automation_changed(ui, a, -10.0)
    _automation_changed(ui, a, -11.0)       # (the same value again: merged)
    _automation_changed(ui, b, 5000.0)
    assert len(ui.history.steps) == 2
    values = lambda: [x.value for x in ui.project.markers[1].automations[:2]]  # noqa: E731
    press(ui, 'c-z')
    assert values() == [-11.0, old_b]
    press(ui, 'c-z')
    assert values() == [old_a, old_b]


def test_the_paths_merged_go_down_to_the_values(ui):
    before = history.history_data(ui.project)
    after = copy.deepcopy(before)
    after['markers'][1]['automations'][0]['value'] = 1.0
    after['scenes'] = [{'name': 'S', 'entry': {'side': 'inner'}, 'automations': [1, 2]}]
    before['scenes'] = [{'name': 'S', 'entry': {'side': 'outer'}, 'automations': [1, 2]}]
    assert history.merge_paths(before, after) == [
        ('marker', 1, 'automations', 0, 'value'), ('scene', 'S', 'entry', 'side')]
    # (an automation added: a list grown, never merged)
    after = copy.deepcopy(before)
    after['markers'][1]['automations'].append({})
    assert history.merge_paths(before, after) == [('marker', 1, 'automations', history.RESIZED)]


def test_a_value_adjusted_back_where_it_was_saved_is_not_unsaved(ui):
    ui.select_track(0)
    press(ui, '=', '-')
    assert not ui.history.steps
    assert not ui.project.dirty
    # (adjusted back after another change: still unsaved)
    press(ui, 'l', '=', '-')
    assert len(ui.history.steps) == 1 and ui.project.dirty


def test_a_track_given_a_deleted_ones_id_is_another_track_going_back(ui, project_dir):
    from mixlab.project import Track
    project = ui.project
    b = project.tracks[1]
    ui.controller.toggle_mute(b)
    ui.after_key()
    project.remove_track(b)
    ui.controller.remove_track(b)
    ui.after_key()
    # (remote control can give a track the id of the one deleted)
    c = Track("Tone C", str(project_dir / "a.wav"), b.track_id)
    project.add_track(c)
    ui.controller.add_track(c)
    ui.after_key()
    assert c.track_id == b.track_id
    assert ui.history.steps[-1].say == "track Tone C added"
    history.go_to(ui, 1)
    back = project.tracks[1]
    assert back is not c and c.name == "Tone C"
    assert back.name == "Tone B" and back.mute
    history.go_to(ui, 3)
    assert project.tracks[1] is not back and back.name == "Tone B"
    assert project.tracks[1].name == "Tone C" and not project.tracks[1].mute


def test_a_screen_of_a_track_undone_away_closes_under_another(ui, project_dir):
    from mixlab.modes.effect import EffectListMode
    from mixlab.modes.log_viewer import LogViewerMode
    from mixlab.project import Track
    project, manager = ui.project, ui.mode_manager
    c = Track("Tone C", str(project_dir / "a.wav"), 9)
    project.add_track(c)
    ui.controller.add_track(c)
    ui.after_key()
    depth = len(manager.mode_stack)
    manager.push_mode(EffectListMode(ui, project.tracks.index(c)))
    manager.push_mode(LogViewerMode(ui))      # (over it: shows no track)
    ui.undo()
    assert c not in project.tracks
    assert len(manager.mode_stack) == depth


def test_tuning_an_offset_holds_remote_changes_and_the_view_keys(ui):
    from mixlab.control import busy_mode
    from mixlab.modes.track import OffsetTuneMode
    mode = OffsetTuneMode(ui, ui.project.tracks[0])
    ui.mode_manager.push_mode(mode)
    assert busy_mode(ui) is mode
    # Shift+Right does not leave it (the offset neither kept nor put back)
    press(ui, 's-right')
    assert ui.mode_manager.current_mode is mode


def test_a_solo_or_a_mute_put_back_leaves_the_project_unmodified(ui):
    ui.select_track(0)
    assert not ui.project.dirty
    # A solo is not saved: never a change to save
    press(ui, 's')
    assert ui.project.tracks[0].solo and not ui.project.dirty
    press(ui, 's')
    assert not ui.project.dirty
    # A mute is saved: modified, until it is put back
    press(ui, 'm')
    assert ui.project.dirty
    press(ui, 'm')
    assert not ui.project.dirty


def test_a_device_failing_while_the_engine_catches_up_is_logged(ui, monkeypatch):
    # (undo or redo giving the engine what changed: an output or input
    # that cannot be had is logged, the rest goes on)
    from mixlab.history import engine_state, sync_engine
    from mixlab.logger import get_logger

    def gone(*args):
        raise RuntimeError("device gone")
    before = engine_state(ui)
    before["master"] = "another device"
    monkeypatch.setattr(ui.controller, "_switch_master", gone)
    sync_engine(ui, before)
    assert get_logger().messages[-1].message == "The master mix's device: device gone"
    # Monitoring ended (no monitor track on): said as such
    before = engine_state(ui)
    before["monitors"] = ["one before"]
    monkeypatch.setattr(ui.controller, "let_input_go", gone)
    sync_engine(ui, before)
    assert get_logger().messages[-1].message == "Ending the monitoring: device gone"


def test_going_back_over_new_tracks_brings_the_master_device_back_too(ui, monkeypatch):
    """A step that changed the master mix's device, then one that added a
    track: going back over both gives the engine the tracks and switches
    the device back (the tracks' change used to end it there)"""
    from mixlab.project import Track
    switched = []
    monkeypatch.setattr(ui.controller, "_switch_master", lambda target: switched.append(target))
    ui.project.mix_track.output_device = "alsa_output.phones"
    ui.project.dirty = True
    ui.history.note(ui.project)
    track = Track("Tone C", str(ui.project.tracks[0].file))
    ui.project.add_track(track)
    ui.controller.add_track(track)
    ui.history.note(ui.project)
    ui.go_back_to(0)
    assert ui.project.mix_track.output_device is None
    assert len(ui.project.tracks) == 2 and switched


def test_undo_brings_the_export_settings_back(ui):
    """The export settings are part of the file: a change of them is a
    step, and undo puts them back, markers included (they were left as
    changed, an undone marker still named as the export's start)"""
    project = ui.project
    project.export.format = "mp3"
    project.export.rate = 96000
    project.dirty = True
    ui.history.note(project)
    marker = project.add_marker("Song", 1.0)
    project.export.start = marker
    ui.history.note(project)
    ui.undo()
    assert project.export.start is None
    assert all(m.name != "Song" for m in project.markers)
    assert (project.export.format, project.export.rate) == ("mp3", 96000)
    ui.undo()
    assert (project.export.format, project.export.rate) == ("flac", None)
    ui.redo()
    ui.redo()
    assert project.export.start is not None and project.export.start in project.markers
    assert project.export.start.name == "Song"


def test_undo_after_a_save_elsewhere_keeps_the_takes_files_found(ui, tmp_path):
    """Saved to another folder: the history's track paths follow, and its
    takes' paths too (they were left relative to the old folder, and an
    undo brought them back so)"""
    import os
    project = ui.project
    track = project.tracks[0]
    track.takes = [{'file': track.file, 'offset': 0.0}]
    project.dirty = True
    ui.history.note(project)
    ui.history.seal()           # (the offset's change a step of its own)
    track.offset = 0.5
    project.dirty = True
    ui.history.note(project)
    other = tmp_path / "elsewhere"
    other.mkdir()
    old_dir = project.filepath.parent
    assert ui.save_project(str(other / "moved.mixlab"))
    ui.undo()
    take = project.tracks[0].takes[0]['file']
    assert (other / take).resolve() == (old_dir / os.path.basename(take)).resolve()
    assert project.tracks[0].file == take


def test_a_project_never_named_takes_its_file_s_name(ui, project_dir):
    from mixlab.commands import CommandRegistry
    project = ui.project
    project.name = "Untitled"
    ui.history.reset(project)
    press(ui, '=')
    assert not ui.save_project(project_dir / "missing" / "x.mixlab") and project.name == "Untitled"
    assert ui.save_project(project_dir / "reading.mixlab")
    assert project.name == "reading" and "reading" in ui._get_header_text()
    # Undoing what came before the save leaves the name; so does another file
    press(ui, 'c-z')
    assert ui.project.name == "reading"
    assert ui.save_project(project_dir / "second.mixlab") and ui.project.name == "reading"
    # Changed at any time, a step of its own
    CommandRegistry(ui).execute("project-name")
    ui.mode_manager.current_mode.buffer.text = "Tale of Two Cities"
    press(ui, 'enter')
    assert ui.project.name == "Tale of Two Cities" and ui.project.dirty
    assert ui.history.steps[-1].say == "project named Tale of Two Cities"
    press(ui, 'c-z')
    assert ui.project.name == "reading"


@pytest.mark.parametrize("written, name", [("2026", "2026"), ("", "Untitled"), ("yes", "True")])
def test_a_name_that_is_no_text_in_the_file(project_dir, written, name):
    import re
    from mixlab.project import Project
    path = project_dir / "test.mixlab"
    text = re.sub(r"(?m)^(\s+)name: .*$", lambda m: f"{m[1]}name: {written}", path.read_text(), count=1)
    path.write_text(text)
    assert Project.load(path).name == name
