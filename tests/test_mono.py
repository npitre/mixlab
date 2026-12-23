# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The built-in "Stereo to mono" effect"""

import numpy as np
import pytest
import soundfile as sf

from mixlab.interface import MixLabInterface
from mixlab.project import Effect, Project

from helpers import SR


@pytest.fixture
def ui(project_dir):
    # Tone A replaced by a stereo file: 440 Hz on the left, 660 Hz on the right
    t = np.arange(SR * 3) / SR
    left, right = 0.25 * np.sin(2 * np.pi * 440 * t), 0.25 * np.sin(2 * np.pi * 660 * t)
    sf.write(project_dir / "a.wav", np.stack([left, right], axis=1), SR, subtype="PCM_24")
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    # (its lowpass filters left out: the sound as it is)
    track = interface.project.tracks[0]
    track.effects = [e for e in track.effects if e.effect_id != "lowpass"]
    interface.controller.reload_tracks()
    interface.controller.toggle_mute(interface.project.tracks[1])
    yield interface, left, right
    interface.controller.disconnect()


def mono(left_pct, right_pct):
    effect = Effect('mono', "Stereo to mono")
    effect.add_parameter('left-%', left_pct)
    effect.add_parameter('right-%', right_pct)
    return effect


def export(ui):
    out = ui.project.filepath.parent / "out.wav"
    assert ui.controller.render_to_file(str(out))
    x, _ = sf.read(str(out))
    return x[SR:2 * SR]


@pytest.mark.parametrize("pcts", [(50.0, 50.0), (100.0, 0.0), (20.0, 70.0)])
def test_stereo_to_mono_makes_a_mono_file_of_its_mix_of_the_sides(ui, pcts):
    ui, left, right = ui
    track = ui.project.tracks[0]
    track.effects.insert(0, mono(*pcts))
    ui.controller.reload_tracks()
    x = export(ui)
    want = (left * pcts[0] + right * pcts[1])[SR:2 * SR] / 100
    # (one channel: the track centred, nothing else heard; 24 bits)
    assert x.ndim == 1
    assert np.abs(x - want).max() < 1e-5


def test_stereo_to_mono_is_offered_saved_and_loaded(ui):
    ui, _, _ = ui
    from mixlab.effects import BUILTIN_IDS
    assert "mono" in BUILTIN_IDS
    track = ui.project.tracks[0]
    track.effects.insert(0, mono(100.0, 25.0))
    ui.project.save(ui.project.filepath.parent / "mono.mixlab")
    again = Project.load(ui.project.filepath.parent / "mono.mixlab")
    ids = [e.effect_id for e in again.tracks[0].effects]
    # (before the pan, which places what it makes)
    assert ids.index("mono") < ids.index("pan")
    fx = next(e for e in again.tracks[0].effects if e.effect_id == "mono")
    assert [(p.name, p._base_value) for p in fx.engine_parameters] == [("left-%", 100.0), ("right-%", 25.0)]
    assert fx.on_parameter is not None and fx.on_parameter._base_value == 1.0
