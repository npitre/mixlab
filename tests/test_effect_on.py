# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""An effect's on/off (project.Effect.on_parameter): automated as any
parameter, off it lets what it gets through, as bypassed"""

import numpy as np
import pytest
import soundfile as sf

from helpers import SR
from mixlab.project import ON, Effect, Project


@pytest.fixture
def ui(project_dir):
    from mixlab.interface import MixLabInterface
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    # (Tone B silent: the exports are Tone A's)
    interface.controller.toggle_mute(interface.project.tracks[1])
    yield interface
    interface.controller.disconnect()


def export(ui, path) -> np.ndarray:
    assert ui.controller.render_to_file(str(path))
    x, rate = sf.read(str(path))
    assert rate == SR
    return x[:, 0] if x.ndim > 1 else x


def level(x, a, b):
    part = x[int(a * SR):int(b * SR)]
    return float(np.sqrt(np.mean(part ** 2)))


def lowpass(ui) -> Effect:
    """A lowpass at 100 Hz after Tone A's volume: its 440 Hz all but gone"""
    tone = ui.project.tracks[0]
    effect = Effect("lowpass", "Lowpass filter")
    effect.add_parameter("cutoff-freq", 100.0)
    effect.ensure_on()
    tone.effects.insert(1, effect)
    ui.controller.rebuild_track(tone)
    return effect


def test_every_effect_added_can_be_switched(ui):
    tone = ui.project.tracks[0]
    assert tone.volume_effect.on_parameter is None and tone.pan_effect.on_parameter is None
    others = [e for e in tone.effects if not e.is_builtin]
    assert others and all(e.on_parameter is not None for e in others)
    assert all(e.on_parameter._base_value == 1.0 for e in others)


def test_an_effect_switched_off_is_as_bypassed(ui, project_dir):
    tone = ui.project.tracks[0]
    effect = lowpass(ui)
    filtered = export(ui, project_dir / "on.wav")
    ui.controller.toggle_effect(tone, effect)
    bypassed = export(ui, project_dir / "bypassed.wav")
    ui.controller.toggle_effect(tone, effect)
    assert level(filtered, 0.5, 1.5) < 0.3 * level(bypassed, 0.5, 1.5)
    on = effect.on_parameter
    on._base_value = 0.0
    ui.controller.apply_param(tone, effect, on)
    off = export(ui, project_dir / "off.wav")
    assert np.max(np.abs(off - bypassed)) < 1e-4


def test_an_effect_off_for_a_passage(ui, project_dir):
    """A stretch with it off from 1 s to 3 s: there as bypassed, around it
    as on"""
    from mixlab.layers import Ramp, Stretch
    project, tone = ui.project, ui.project.tracks[0]
    effect = lowpass(ui)
    filtered = export(ui, project_dir / "on.wav")
    ui.controller.toggle_effect(tone, effect)
    bypassed = export(ui, project_dir / "bypassed.wav")
    ui.controller.toggle_effect(tone, effect)
    stretch = Stretch(ui.add_marker("Off", 1.0), ui.add_marker("On again", 3.0))
    stretch.set_value(tone, effect, effect.on_parameter, 0.0)
    stretch.entry, stretch.exit = Ramp("inner", 0.05), Ramp("inner", 0.05)
    project.add_stretch(stretch)
    ui.param_service.refresh(tone, effect, effect.on_parameter)
    x = export(ui, project_dir / "passage.wav")
    assert level(x, 1.2, 2.8) == pytest.approx(level(bypassed, 1.2, 2.8), rel=1e-3)
    assert level(x, 0.2, 0.8) == pytest.approx(level(filtered, 0.2, 0.8), rel=1e-3)
    assert level(x, 3.2, 3.8) == pytest.approx(level(filtered, 3.2, 3.8), rel=1e-3)


def test_on_written_by_hand_without_quotes_is_the_same(ui, project_dir):
    """YAML reads it as true: taken as the name, there and in automations
    (the project did not open, its effect's other parameters aligned)"""
    import yaml
    from mixlab.effects import align_parameters
    from mixlab.project import Project
    path = project_dir / "byhand.mixlab"
    data = yaml.safe_load((project_dir / "test.mixlab").read_text())
    track = next(t for t in data['tracks'] if t.get('track_id') == 1)
    track['effects'].append({'effect_id': 'lowpass', 'name': 'By hand',
                             'parameters': [{'cutoff-freq': 700.0}, {True: 0.0}]})
    n = 2     # (after the project's two, -efl there)
    data['markers'][-1].setdefault('automations', []).append(
        {'track_id': 1, 'effects': [{'effect_id': 'lowpass', 'instance': n,
                                     'params': {True: 1.0}}]})
    data['links'] = [{'members': [
        {'track_id': 1, 'effect_id': 'lowpass', 'instance': n, 'param': True},
        {'track_id': 1, 'effect_id': 'lowpass', 'instance': n, 'param': 'cutoff-freq'}]}]
    path.write_text(yaml.safe_dump(data))
    project = Project.load(path)
    effect = project.tracks[0].effects[-1]
    assert [(m.effect, m.param.name) for m in project.links[0].members] == [
        (effect, "On"), (effect, "cutoff-freq")]
    assert align_parameters(effect) is None
    assert effect.on_parameter.name == "On" and effect.on_parameter._base_value == 0.0
    assert [a.value for a in effect.on_parameter.automations] == [1.0]


def test_on_is_saved_only_when_off(ui, project_dir):
    effect = lowpass(ui)
    ui.project.save(project_dir / "a.mixlab")
    text = (project_dir / "a.mixlab").read_text(encoding="utf-8")
    assert f"{ON}:" not in text
    effect.on_parameter._base_value = 0.0
    ui.project.save(project_dir / "b.mixlab")
    loaded = Project.load(project_dir / "b.mixlab")
    again = next(e for e in loaded.tracks[0].effects if e.effect_id == "lowpass")
    assert again.on_parameter._base_value == 0.0
    loaded = Project.load(project_dir / "a.mixlab")
    again = next(e for e in loaded.tracks[0].effects if e.effect_id == "lowpass")
    assert again.on_parameter._base_value == 1.0
