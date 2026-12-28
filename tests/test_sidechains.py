# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sends to sidechain inputs in the project and on the screens (sidechains.py;
the sound itself: mixengine/tests/routing.rs, tests/lv2.rs)

The effect they go to is the engine's "listen", made for the tests: it adds
its sidechain input to its sound."""

import numpy as np
import pytest
import soundfile as sf

from mixlab import sidechains
from mixlab.history import describe
from mixlab.modes.effect import EffectListMode, set_destination
from mixlab.project import Effect, Project, Track
from mixlab.sidechains import Moved

from helpers import SR, shown


@pytest.fixture
def ui(project_dir, monkeypatch):
    from mixlab.interface import MixLabInterface
    real = sidechains.has_input
    monkeypatch.setattr(sidechains, "has_input",
                        lambda e: e.effect_id == "listen" or real(e))
    ui = MixLabInterface(output="none")
    assert ui.load_project(project_dir / "test.mixlab")
    for marker in ui.project.markers:       # (no automation in the way)
        for auto in list(marker.automations):
            auto.remove()
            ui.param_service.refresh(auto.track, auto.effect, auto.parameter)
    a, b = ui.project.tracks
    a.mute = b.mute = False
    t = np.arange(SR * 6) / SR
    sf.write(project_dir / "a.wav", 0.25 * np.sin(2 * np.pi * 440 * t), SR, subtype="PCM_24")
    sf.write(project_dir / "b.wav", 0.0 * t, SR, subtype="PCM_24")
    ui.controller.reload_files()
    b.effects.append(Effect("listen", "Compressor"))
    ui.controller.rebuild_track(b)
    yield ui
    ui.controller.disconnect()


def keys(ui, *names):
    for name in names:
        for key in ([name] if name in ("enter", "down") else name):
            ui.mode_manager.process_key(key)


def bus(ui, name):
    track = Track(name, None)
    track.bus = True
    track.ensure_builtin_effects()
    ui.project.add_track(track)
    ui.controller.add_track(track)
    return track


def heard(ui, project_dir):
    """The level of the lead's tone in an export"""
    path = project_dir / "x.wav"
    assert ui.controller.render_to_file(str(path)) is not None
    data, _ = sf.read(path, always_2d=True)
    part = data[SR:2 * SR, 0]
    t = np.arange(SR) / SR
    return 2 * abs(np.mean(part * np.exp(-2j * np.pi * 440 * t)))


def add(ui, track, dest):
    send = Effect("send", "Send")
    send.add_parameter("level-db", 0.0)
    set_destination(ui.project, track, send, dest)
    track.effects.append(send)
    ui.controller.rebuild_track(track)
    return send


def test_a_send_to_a_sidechain_is_heard_saved_and_undone(ui, project_dir):
    project = ui.project
    a, b = project.tracks
    listener = b.effects[-1]
    ui.history.note(project)
    before = heard(ui, project_dir)
    send = add(ui, a, Moved(b, listener, None))
    ui.history.note(project)
    assert send.name == "Send to Tone B, Compressor"
    after = heard(ui, project_dir)
    assert after > 1.5 * before
    # Saved, and found again
    data = project.to_data()
    entry = data["tracks"][1]["effects"][-1]
    assert entry["sidechain"] == {"track_id": b.track_id, "effect_id": "listen"}
    assert "bus" not in entry and "target" not in entry
    again = Project.from_data(data, project.filepath)
    found = sidechains.target(again, again.tracks[0].effects[-1])
    assert found == Moved(again.tracks[1], again.tracks[1].effects[-1], None)
    # Undone and redone
    ui.undo()
    assert abs(heard(ui, project_dir) - before) < 1e-4
    ui.redo()
    assert abs(heard(ui, project_dir) - after) < 1e-4
    # To a bus instead: one or the other
    a, b = project.tracks
    send = a.effects[-1]
    ui.history.note(project)
    reverb = bus(ui, "Reverb")
    ui.history.note(project)
    set_destination(project, a, send, reverb)
    ui.controller.rebuild_track(a)
    assert send.name == "Send to Reverb"
    assert sidechains.target(project, send) is None and project.send_target(send) is reverb
    send.name = "Key"           # (its own name now: kept)
    ui.history.note(project)
    set_destination(project, a, send, Moved(b, b.effects[-1], None))
    ui.controller.rebuild_track(a)
    step = ui.history.note(project)
    assert "Key to the sidechain of Tone B, listen" in describe(step.before, step.after)
    assert project.send_target(send) is None
    # The effect it goes to deleted: nowhere, and back with an undo
    project.tracks[1].remove_effect(b.effects[-1])
    project.dirty = True
    ui.controller.rebuild_track(b)
    ui.history.note(project)
    assert sidechains.destination(project, send) is None
    assert abs(heard(ui, project_dir) - before) < 1e-4
    ui.undo()
    assert sidechains.destination(project, project.tracks[0].effects[-1]) == "Tone B, Compressor"
    assert abs(heard(ui, project_dir) - after) < 1e-4


def test_loops_are_refused(ui):
    project = ui.project
    a, b = project.tracks
    listener = b.effects[-1]
    voices = bus(ui, "Voices")
    ui.controller.route(b, voices)
    send = Effect("send", "Send")
    with pytest.raises(ValueError, match="feeds Voices: it would feed itself"):
        sidechains.set_target(project, voices, send, Moved(b, listener, None))
    with pytest.raises(ValueError, match="feed itself"):
        sidechains.set_target(project, b, send, Moved(b, listener, None))
    with pytest.raises(ValueError, match="master mix"):
        sidechains.set_target(project, project.mix_track, send, Moved(b, listener, None))
    with pytest.raises(ValueError, match="no sidechain input"):
        sidechains.set_target(project, a, send, Moved(b, b.volume_effect, None))
    assert [m.effect for m in sidechains.inputs_for(project, a)] == [listener]
    assert sidechains.inputs_for(project, voices) == []
    # What feeds it can't go to what it feeds either
    music = bus(ui, "Music")
    music.effects.append(Effect("listen", "Gate"))
    ui.controller.rebuild_track(music)
    add(ui, voices, Moved(music, music.effects[-1], None))
    with pytest.raises(ValueError, match="feed itself"):
        ui.controller.route(music, voices)


@pytest.mark.parametrize("target", [
    3, [], {}, {"track_id": 2}, {"track_id": 2, "effect_id": 5}, {"track_id": 9, "effect_id": "listen"},
    {"track_id": 1, "effect_id": "gain"}, {"track_id": 2, "effect_id": "listen", "instance": 4}])
def test_a_target_that_makes_no_sense_is_dropped(ui, target):
    data = ui.project.to_data()
    data["tracks"][1]["effects"].append({"effect_id": "send", "name": "S", "parameters": [],
                                         "sidechain": target})
    again = Project.from_data(data, ui.project.filepath)
    send = again.tracks[0].effects[-1]
    assert send.is_send and send.moves is None


def test_a_file_can_not_give_a_sidechain_to_what_has_none(ui):
    # A plugin not installed here may have one: kept
    data = ui.project.to_data()     # (its first track: the master mix)
    data["tracks"][2]["effects"].append({"effect_id": "ladspa:not_there", "name": "X",
                                         "parameters": []})
    for kind, kept in (("gain", False), ("ladspa:not_there", True), ("listen", True)):
        data["tracks"][1]["effects"].append(
            {"effect_id": "send", "name": "S", "parameters": [],
             "sidechain": {"track_id": data["tracks"][2]["track_id"], "effect_id": kind}})
        again = Project.from_data(data, ui.project.filepath)
        assert (again.tracks[0].effects[-1].moves is not None) == kept, kind


def test_a_send_whose_effect_is_gone_does_not_say_it_goes_there(ui):
    from mixlab.envelope_sends import titled
    project = ui.project
    a, b = project.tracks
    listener = b.effects[-1]
    send = add(ui, a, Moved(b, listener, None))
    assert titled(project, send) == "Send to Tone B, Compressor"
    b.remove_effect(listener)
    ui.controller.rebuild_track(b)
    assert titled(project, send) == "Send: goes nowhere"
    set_destination(project, a, send, bus(ui, "Reverb"))
    assert send.name == titled(project, send) == "Send to Reverb"


def test_from_the_keyboard(ui):
    project = ui.project
    a, b = project.tracks
    ui.select_track(0)
    screen = EffectListMode(ui, 0)
    ui.mode_manager.push_mode(screen)
    screen.on_track = False
    keys(ui, ":", "send", "enter")
    items = [d for d, _ in ui.mode_manager.current_mode.filtered_items]
    assert items == ["Tone B, Compressor (its sidechain input)"]
    keys(ui, "enter", "enter")
    assert "Send to Tone B, Compressor added" in ui.status_message
    send = next(e for e in a.effects if e.is_send)
    assert sidechains.target(project, send) == Moved(b, b.effects[-1], None)
    # Its screen
    keys(ui, "enter")
    mode = ui.mode_manager.current_mode
    lines, _ = shown(mode)
    assert any("To: Tone B, Compressor (its sidechain input)" in line for line in lines)
    keys(ui, "down", "down") if mode.on_name else None
    mode.on_name, mode.on_to = False, True
    keys(ui, "enter")
    items = [d for d, _ in ui.mode_manager.current_mode.filtered_items]
    assert items == ["Nowhere", "Tone B, Compressor (its sidechain input) (current)"]
    keys(ui, "Nowhere", "enter")
    if ui.mode_manager.current_mode is not mode:
        keys(ui, "enter")
    assert sidechains.destination(project, send) is None and send.name == "Send"
    # The effect it goes to says so
    assert sidechains.heard_line(project, b.effects[-1]).startswith("Sidechain input: nothing")
    set_destination(project, a, send, Moved(b, b.effects[-1], None))
    ui.mode_manager.pop_mode()
    ui.mode_manager.pop_mode()
    screen = EffectListMode(ui, 1)
    ui.mode_manager.push_mode(screen)
    screen.on_track = False
    b.current_effect_idx = len(b.effects) - 1
    keys(ui, "enter")
    lines, _ = shown(ui.mode_manager.current_mode)
    assert any("Sidechain input: from Tone A" in line for line in lines)


def test_the_plugins_with_a_sidechain_input_are_known():
    from mixlab import mixengine
    from mixlab.effects import effect_info
    if effect_info("ladspa:sc2") is None:
        pytest.skip("SWH's plugins are not installed")
    assert sidechains.has_input(Effect("ladspa:sc2", "SC2"))
    assert not sidechains.has_input(Effect("ladspa:sc4", "SC4"))
    assert not sidechains.has_input(Effect("gain", "Volume"))
    assert mixengine.Engine.sidechain_channels("ladspa:no-such-one") == 0
