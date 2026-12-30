# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Markers: their automations, tuning, views and screens"""

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mixlab.project import Project

from helpers import (AdjustInterface, FakeLoopController, FakeModeManager, StubInterface,
                     load, shown, volume_param)


def test_marker_automations_copy_and_remove(project_dir):
    from mixlab.modes.marker import MarkerScreen
    project = load(project_dir)
    t1, t2 = project.tracks
    marker = project.get_marker(1)
    mode = MarkerScreen(StubInterface(project), marker)

    volume = next(a for a in marker.automations if a.effect is t1.volume_effect)
    targets = mode._copy_targets(volume)
    assert [t[0] for t in targets] == [t2] and targets[0][3] is None
    mode._copy_to(volume, targets)
    copy = volume_param(t2).automations[0]
    assert (copy.marker, copy.value, copy.ramp_duration) == (marker, -20, 1.0)
    assert volume_param(t2).envelope == [(2.0, 0), (3.0, -20), (4.0, -20), (4.5, -6)]

    # The second lowpass instance has no counterpart on track 2
    lowpass = next(a for a in marker.automations if a.effect.effect_id == "lowpass")
    assert mode._copy_targets(lowpass) == []

    # Copying again replaces rather than duplicates
    volume.value = -10
    mode._copy_to(volume, mode._copy_targets(volume))
    assert [a.value for a in volume_param(t2).automations] == [-10, -6]


def test_marker_tune_moves_loops_and_reverts(project_dir):
    from mixlab.modes.marker import MarkerTuneMode
    controller = FakeLoopController()
    project = load(project_dir, controller)
    ui = StubInterface(project)
    ui.controller = controller
    ui.mode_manager = FakeModeManager()
    ui.last_marker_jump = None
    marker1, marker2 = project.get_marker(1), project.get_marker(2)
    mode = MarkerTuneMode(ui, marker1)

    mode._set_placement('before')                  # 1s before the marker
    assert controller.region == (1.0, 2.0)
    mode.handle_key('end')                         # 10 ms later
    assert marker1.time == pytest.approx(2.01)
    assert controller.region == pytest.approx((1.01, 2.01))   # loop follows
    mode.handle_key('insert')                      # 1 ms earlier
    mode.handle_key('pagedown')                    # 100 ms later
    assert marker1.time == pytest.approx(2.109)
    mode.handle_key('right')                       # across the marker
    assert controller.region == pytest.approx((1.609, 2.609))
    mode.handle_key(',')                           # shorter loop: 0.5 s
    assert controller.region == pytest.approx((1.859, 2.359))
    vol = volume_param(project.get_track_by_id(1))
    assert vol.envelope[0][0] == pytest.approx(2.109)  # envelope follows

    mode._switch(+1)                               # marker 2
    assert mode.marker is marker2
    mode._move(-1.0)
    mode._undo()
    assert marker2.time == 4.0
    mode._move(-1.0)
    controller.is_reversing = True                 # Backspace: the loop backward
    mode.handle_key('end')
    assert controller.is_reversing                 # restarted backward
    mode.handle_key('left')                        # another placement: still backward
    assert controller.is_reversing and controller.region[1] == pytest.approx(marker2.time)
    mode._finish(keep=False)                       # ESC: everything put back
    assert (marker1.time, marker2.time) == (2.0, 4.0)
    assert vol.envelope[0][0] == 2.0
    assert not controller.is_looping and ui.mode_manager.popped == 1
    # The loop was playing: playback goes on, from the marker
    assert controller.is_playing and controller.current_position == marker2.time
    # Not playing: stays so
    mode = MarkerTuneMode(ui, marker1)
    controller.is_playing = False
    mode._finish(keep=True)
    assert not controller.is_playing


def test_markers_put_back_past_each_other(project_dir):
    """The ends of a stretch both moved beyond where the other was: ESC
    puts them back, whichever was moved first"""
    from mixlab.layers import Stretch
    from mixlab.modes.marker import MarkerTuneMode
    for delta in (1.0, -1.0):
        controller = FakeLoopController()
        project = load(project_dir, controller)
        ui = StubInterface(project)
        ui.controller, ui.mode_manager = controller, FakeModeManager()
        a, c = project.get_marker(1), project.get_marker(2)
        project.move_marker(c, 2.5)
        project.add_stretch(Stretch(a, c))
        first, then = (c, a) if delta > 0 else (a, c)
        mode = MarkerTuneMode(ui, first)
        mode._move(delta)
        mode._switch(-1 if delta > 0 else +1)
        mode._move(delta)
        assert (a.time, c.time) == (2.0 + delta, 2.5 + delta)
        mode._finish(keep=False)
        assert (a.time, c.time) == (2.0, 2.5)
        assert controller.current_position == ui.last_marker_jump_time == then.time


def test_marker_tune_loops_at_once_when_playing(project_dir):
    from mixlab.modes.marker import MarkerTuneMode
    controller = FakeLoopController()
    project = load(project_dir, controller)
    ui = StubInterface(project)
    ui.controller = controller
    # Stopped: stays so (Space starts the loop)
    MarkerTuneMode(ui, project.get_marker(1)).on_enter()
    assert not controller.is_looping
    # Playing: the loop takes over
    controller.is_playing = True
    MarkerTuneMode(ui, project.get_marker(1)).on_enter()
    assert controller.is_looping and controller.region == (2.0, 3.0)


def test_adjust_an_automation_from_its_marker(project_dir):
    from mixlab.modes.effect import ParamAdjustMode

    class Controller:
        current_position = 0.0                 # elsewhere: does not matter

        def apply_param(self, *args):
            pass

    project = load(project_dir, Controller())
    ui = AdjustInterface(project, project.param_service.controller)
    t1 = project.tracks[0]
    auto = volume_param(t1).automations[1]     # marker 2, -6 dB
    mode = ParamAdjustMode(ui, t1, t1.volume_effect, volume_param(t1), automation=auto)
    mode.handle_key('up')
    assert auto.value > -6 and volume_param(t1)._base_value == 0
    mode.handle_key('escape')
    assert auto.value == -6


def test_markers_view_follows_the_position(project_dir):
    from mixlab.modes.marker import MarkersView

    class Controller:
        current_position = 0.0
        is_playing = False

        def get_length(self):
            return 6.0

        def seek(self, position):
            self.current_position = position

    project = load(project_dir)
    ui = StubInterface(project)
    ui.controller = Controller()

    def current_marker():
        reached = [m for m in project.markers if m.time <= ui.controller.current_position + 0.001]
        return max(reached, key=lambda m: m.time) if reached else None

    def jump(marker):
        ui.controller.seek(marker.time)
    ui.current_marker = current_marker
    ui._jump_to_marker = jump
    view = MarkersView(ui)
    assert view._selected_row() == 0
    ui.controller.current_position = 3.0       # past marker 1
    assert view._selected_row() == 1
    view.handle_key('down')
    assert ui.controller.current_position == 4.0 and view._selected_row() == 2
    view.handle_key('down')                    # the End row
    assert ui.controller.current_position == 6.0 and view._selected_row() == 3
    assert view._selected() is None
    view.handle_key('up')
    assert ui.controller.current_position == 4.0
    # A marker at the very end: reachable, and End stays reachable too
    end = project.add_marker("Last", 6.0)
    ui.controller.current_position = 4.0
    view.handle_key('down')
    assert ui.controller.current_position == 6.0 and view._selected() is end
    view.handle_key('down')
    assert view._selected_row() == len(project.markers)
    view.handle_key('up')
    assert view._selected() is end
    view.handle_key('up')
    assert ui.controller.current_position == 4.0


def test_up_goes_back_across_close_markers_while_playing(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.marker import MarkersView

    class Controller:
        current_position = 0.0
        is_playing = True

        def get_length(self):
            return 6.0

        def seek(self, position):
            self.current_position = position

    project = load(project_dir)                # markers at 0, 2 and 4 s
    ui = StubInterface(project)
    ctl = ui.controller = Controller()
    ui.last_marker_jump, ui.last_marker_jump_time = None, 0.0
    ui.current_marker = lambda: MixLabInterface.current_marker(ui)
    ui._jump_to_marker = lambda m: MixLabInterface._jump_to_marker(ui, m)
    view = MarkersView(ui)
    project.add_marker("Glitch", 3.0)
    project.add_marker("Glitch end", 3.06)
    ctl.current_position = 3.5
    view.handle_key('up')
    assert ctl.current_position == 3.0
    ctl.current_position = 3.2                 # past Glitch end already
    assert view._selected().name == "Glitch end"
    view.handle_key('up')
    assert ctl.current_position == 2.0
    # Later than 2 s after, or paused: from the marker selected
    view.handle_key('down')
    ctl.current_position = 5.1
    view.handle_key('up')
    assert ctl.current_position == 3.06
    view.handle_key('up')
    ctl.current_position, ctl.is_playing = 3.2, False
    view.handle_key('up')
    assert ctl.current_position == 3.0


def test_tab_follows_markers_at_the_same_time_across_renumbering(project_dir):
    from mixlab.hotkeys import GlobalHotkeyHandler
    from mixlab.interface import MixLabInterface

    class Controller:
        current_position = 0.0

        def seek(self, position):
            self.current_position = position

    project = load(project_dir)
    ui = StubInterface(project)
    ui.controller = Controller()
    ui.last_marker_jump = None
    ui.last_marker_jump_time = 0.0
    ui.current_marker = lambda: MixLabInterface.current_marker(ui)
    ui._jump_to_marker = lambda m: MixLabInterface._jump_to_marker(ui, m)
    keys = GlobalHotkeyHandler(ui)
    a = project.add_marker("A", 5.0)
    b = project.add_marker("B", 5.0)
    ui._jump_to_marker(a)
    # A marker added before them renumbers both: Tab still goes from A to B
    project.add_marker("Early", 0.5)
    keys._next_marker()
    assert ui.last_marker_jump is b


def test_quick_keys_on_markers(project_dir):
    from mixlab.hotkeys import GlobalHotkeyHandler
    from mixlab.modes.marker import QuickKeyMode

    class ModeManager(FakeModeManager):
        def push_mode(self, mode):
            self.pushed = mode

    class Controller:
        current_position = 0.0

        def seek(self, position):
            self.current_position = position

    # An older file (no keys): 0 is on the start
    project = load(project_dir)
    start, m1, m2 = project.markers[0], project.markers[1], project.markers[2]
    assert [m.key for m in project.markers] == [0] + [None] * (len(project.markers) - 1)
    ui = StubInterface(project)
    ui.controller = Controller()
    ui.mode_manager = ModeManager()
    jumped = []
    ui._jump_to_marker = jumped.append
    keys = GlobalHotkeyHandler(ui)

    def press_b_then(marker, digit):
        mode = QuickKeyMode(ui, marker)
        mode.handle_key(digit)

    press_b_then(m2, '5')
    assert m2.key == 5 and project.dirty
    keys.handle_key('5')
    assert jumped[-1] is m2
    # Not tied to the numbers: a marker added before keeps its key on m2
    project.add_marker("Early", 0.1)
    keys.handle_key('5')
    assert jumped[-1] is m2 and m2.number == 3
    # A key another marker has moves; the marker's own key removes it
    press_b_then(m1, '5')
    assert (m1.key, m2.key) == (5, None)
    assert "no longer marker 3" in ui.status_message
    press_b_then(m1, '5')
    assert m1.key is None
    keys._jump_to_key(5)
    assert "No marker on key 5" in ui.noticed      # the cursor goes there
    # Any other key cancels
    mode = QuickKeyMode(ui, m1)
    mode.handle_key('x')
    assert m1.key is None and ui.status_message == "Quick key unchanged"
    # Saved and loaded; the start may lose 0
    press_b_then(m2, '0')
    assert start.key is None and m2.key == 0
    project.save(project_dir / "keys.mixlab")
    again = Project.load(project_dir / "keys.mixlab")
    assert [m.key for m in again.markers] == [m.key for m in project.markers]
    assert again.markers[0].key is None
    # A key given twice in a file: the first marker keeps it
    data = yaml.safe_load((project_dir / "keys.mixlab").read_text(encoding="utf-8"))
    for m in data["markers"]:
        m["key"] = 7
    (project_dir / "twice.mixlab").write_text(yaml.dump(data), encoding="utf-8")
    twice = Project.load(project_dir / "twice.mixlab")
    assert [m.key for m in twice.markers] == [7] + [None] * (len(twice.markers) - 1)


def test_marker_screen_shows_and_edits_stretches(project_dir):
    from mixlab.layers import Scene, Stretch
    from mixlab.modes.marker import MarkerScreen
    project = load(project_dir)
    t1, t2 = project.tracks
    m1, m2 = project.get_marker(1), project.get_marker(2)
    scene = Scene("Talk")
    scene.set_value(t2, t2.volume_effect, volume_param(t2), 6.0)
    project.scenes.append(scene)
    use = project.add_stretch(Stretch(m1, m2, scene))
    use.set_value(t1, t1.pan_effect, t1.pan_effect.parameters[0], 20.0)
    mode = MarkerScreen(StubInterface(project), m1)
    kinds = [r[0] for r in mode._row_list()]
    # (each step automation with its Ramp line under it)
    assert kinds == ["label", "time", "auto", "step", "auto", "step", "stretch", "entry", "exit",
                     "value", "value"]
    text = "\n".join(shown(mode)[0])
    assert "Stretch M1-M2: Talk scene" in text and "Entry ramp  outer 1s (default)" in text
    # (the cursor goes to the selected row's line)
    mode.selected_idx = kinds.index("exit")
    mode._ramp_side("outer")
    assert use.exit.side == "outer"
    lines, at = shown(mode)
    assert lines[at].startswith(">") and "Exit ramp   outer" in lines[at]
    # The scene's value can't be removed here; the stretch's own can
    scene_row = next(i for i, r in enumerate(mode._row_list()) if r[0] == "value" and r[2].track is t2)
    mode.selected_idx = scene_row
    mode._delete()
    assert scene.own_value(volume_param(t2)) is not None
    own_row = next(i for i, r in enumerate(mode._row_list()) if r[0] == "value" and r[2].track is t1)
    mode.selected_idx = own_row
    mode._delete()
    mode._delete()
    assert use.values == [] and use in project.stretches
    # The marker at the end shows the stretch ending there
    end_screen = MarkerScreen(StubInterface(project), m2)
    assert [r[0] for r in end_screen._row_list()][-1] == "ends"
    # A point automation's type: step after, envelope, step on the default
    # side, before
    auto_row = mode._row_list().index(("auto", mode._automations()[0]))
    mode.selected_idx = auto_row
    auto = mode._automations()[0]
    sides = []
    for _ in range(4):
        mode._toggle_type()
        sides.append((auto.type, auto.side))
    assert sides == [("envelope", "after"), ("step", None), ("step", "before"), ("step", "after")]


def test_scenes_view_screen_and_deleting_a_scene_in_use(project_dir):
    from mixlab.layers import Scene, Stretch
    from mixlab.modes.scene import SceneScreen, ScenesView
    from mixlab.services import rebuild_parameter_envelope
    project = load(project_dir)
    t1, t2 = project.tracks
    m1, m2 = project.get_marker(1), project.get_marker(2)
    scene = Scene("Talk")
    scene.set_value(t2, t2.volume_effect, volume_param(t2), 6.0)
    scene.set_value(t1, t1.pan_effect, t1.pan_effect.parameters[0], 30.0)
    project.scenes.append(scene)
    use = project.add_stretch(Stretch(m1, m2, scene))
    use.set_value(t2, t2.volume_effect, volume_param(t2), 9.0)
    ui = StubInterface(project)
    view = ScenesView(ui)
    lines, at = shown(view)
    assert "Talk" in lines[at] and "M1" in lines[at]
    screen = SceneScreen(ui, scene)
    assert [r[0] for r in screen._rows()] == ["name", "entry", "exit", "value", "value"]
    lines, at = shown(screen)
    assert lines[at] == "> Scene: Talk"
    screen.selected_idx = 1
    screen._side("inner")
    assert scene.entry.side == "inner"
    params = [volume_param(t2), t1.pan_effect.parameters[0]]
    for p in params:
        rebuild_parameter_envelope(p, project)
    before = [p.envelope for p in params]
    # Deleting it: the use keeps the values (its override too) and ramps
    from mixlab.modes.scene import dissolve_scene
    dissolve_scene(project, scene)
    assert project.scenes == [] and use.scene is None and use.entry.side == "inner"
    assert use.own_value(volume_param(t2)).value == 9.0
    for p in params:
        rebuild_parameter_envelope(p, project)
    assert [p.envelope for p in params] == before


def test_adjusting_an_envelope_automation_edits_its_own_value(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectParameterMode, ParamAdjustMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        track = ui.project.tracks[0]
        effect = track.volume_effect
        param = effect.parameters[0]
        auto = param.automations[0]
        assert auto.value == -20.0
        auto.type = "envelope"
        ui.param_service.refresh(track, effect, param)
        # (from a marker's screen: no position; the value heard at 0 is not it)
        ui.mode_manager.push_mode(ParamAdjustMode(ui, track, effect, param, automation=auto))
        adjust = ui.mode_manager.current_mode
        assert adjust.value == -20.0
        ui.mode_manager.process_key('up')
        assert -20.0 < auto.value < -19.0 and adjust.value == auto.value
        # Another project loaded: the screens above the view close
        ui.mode_manager.pop_mode()
        ui.mode_manager.push_mode(EffectParameterMode(ui, 0, 0))
        assert ui.load_project(project_dir / "test.mixlab")
        assert len(ui.mode_manager.mode_stack) == 1
        assert ui.status_message.startswith("Loaded:")
    finally:
        ui.controller.disconnect()
