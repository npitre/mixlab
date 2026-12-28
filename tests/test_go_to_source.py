# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""An effect's parameters screen: under each parameter, what automates or
moves it, and Enter there goes to it"""

import pytest

from mixlab.interface import MixLabInterface
from mixlab.layers import Scene, Stretch
from mixlab.modes.effect import EffectParameterMode, ParamAdjustMode
from mixlab.modes.marker import MarkerScreen
from mixlab.modes.scene import SceneScreen

from helpers import shown


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    interface.controller.disconnect()


def opened(ui, track, effect) -> EffectParameterMode:
    screen = EffectParameterMode(ui, ui.project.tracks.index(track), track.effects.index(effect))
    ui.mode_manager.push_mode(screen)
    return screen


def test_an_automation_goes_to_its_marker(ui):
    tone, manager = ui.project.tracks[0], ui.mode_manager
    screen = opened(ui, tone, tone.volume_effect)

    def line():
        lines, at = shown(screen)
        return lines[at + 1] if screen.on_source is None else lines[at]
    # Before the first, at it, after the last: always there
    assert line().startswith("    automated later: Auto: M1 Drop")
    ui.controller.seek(2.5)
    assert line().startswith("    Auto: M1 Drop")
    manager.process_key('down')
    assert "Enter goes there" in ui.status_message and line().startswith(">   Auto: M1 Drop")
    # (the parameter's keys work there too)
    kind = tone.volume_effect.parameters[0].automations[0].type
    manager.process_key('t')
    assert tone.volume_effect.parameters[0].automations[0].type != kind
    manager.process_key('enter')
    marker = manager.current_mode
    assert isinstance(marker, MarkerScreen) and marker.marker.name == "Drop"
    assert marker._row()[0] == "auto" and marker._row()[1].parameter is tone.volume_effect.parameters[0]
    # Back: on the same line
    manager.process_key('left')
    assert manager.current_mode is screen and screen.on_source is not None
    # The automation gone: the parameter
    for auto in list(tone.volume_effect.parameters[0].automations):
        auto.remove()
    lines, at = shown(screen)
    assert lines[at].startswith("> gain-db") and screen.on_source is None
    manager.process_key('enter')
    assert isinstance(manager.current_mode, ParamAdjustMode)


def test_a_stretch_and_a_scene(ui):
    project, manager = ui.project, ui.mode_manager
    tone = project.tracks[1]
    volume, param = tone.volume_effect, tone.volume_effect.parameters[0]
    for auto in list(param.automations):
        auto.remove()
    scene = Scene("Talk")
    scene.set_value(tone, volume, param, -12.0)
    project.scenes.append(scene)
    drop, back = project.markers[1:3]
    stretch = Stretch(drop, back)
    stretch.scene = scene
    project.stretches.append(stretch)
    ui.param_service.refresh(tone, volume, param)
    screen = opened(ui, tone, volume)
    # (later, there, before: always a line)
    for at, said in ((0.5, "automated later: Talk at M1"), (3.0, "Talk"), (5.0, "automated before: Talk")):
        ui.controller.seek(at)
        lines, row = shown(screen)
        assert said in lines[row + 1], lines
    ui.controller.seek(3.0)
    manager.process_key('down')
    ui.param_service.choice = None
    source, _ = screen._source_of(tone, volume, param)
    manager.process_key('enter')
    opened_ = manager.current_mode
    assert isinstance(opened_, SceneScreen if source.kind == "scene" else MarkerScreen)
    row = opened_._row()
    assert row[0] == "value" and row[-1].parameter is param
    manager.process_key('left')
    # The scene itself, when that is where edits go (Shift+E)
    for _ in range(4):
        if ui.param_service.context(tone, volume, param).target.kind == "scene":
            break
        manager.process_key('E')
    manager.process_key('enter')
    assert isinstance(manager.current_mode, SceneScreen)
    assert manager.current_mode._row()[-1].parameter is param


def test_an_envelope_send_goes_to_its_settings(ui):
    from mixlab import envelope_ui
    project, manager = ui.project, ui.mode_manager
    voice, music = project.tracks
    ui.select_track(1)
    envelope_ui.duck(ui, voice)
    assert manager.current_mode.name != "Tracks"
    for key in "tone b":
        manager.process_key(key)
    manager.process_key('enter')
    ducking = voice.effects[-1]
    assert ducking.name == "Ducking"
    what = ducking.moves[0]
    screen = opened(ui, music, what)
    lines, at = shown(screen)
    texts = [line.strip(" >") for line in lines]
    assert "moved by Tone A, Ducking" in texts
    while "moved by" not in shown(screen)[0][shown(screen)[1]]:
        manager.process_key('down')
    manager.process_key('enter')
    there = manager.current_mode
    assert isinstance(there, EffectParameterMode) and there._get_effect() is ducking
    assert ui._get_current_track() is voice         # (m, s, =: the voice's)
    manager.process_key('left')
    assert manager.current_mode is screen and ui._get_current_track() is music
