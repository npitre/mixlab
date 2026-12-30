# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fade-in and fade-out (mixlab/fades.py): MixLab's own effects, played by
the engine as an amplitude with an envelope"""

import math

import numpy as np
import pytest
import soundfile as sf

from helpers import SR, load
from mixlab.fades import (CURVE, FADE_IN, FADE_OUT, LENGTH, TIME, curve_value, describe,
                          envelope)
from mixlab.project import Effect


def fade(kind: str, time: float, length_ms: float, curve: float = 0.0) -> Effect:
    effect = Effect(kind, "Fade in" if kind == FADE_IN else "Fade out")
    effect.add_parameter(TIME[kind], time)
    effect.add_parameter(LENGTH, length_ms)
    effect.add_parameter(CURVE, curve)
    return effect


def test_the_curves_rise_from_silence_to_full():
    for curve in range(5):
        assert curve_value(curve, 0.0) == pytest.approx(0.0, abs=1e-3)
        assert curve_value(curve, 1.0) == pytest.approx(1.0)
        values = [curve_value(curve, k / 20) for k in range(21)]
        assert values == sorted(values)
    # Equal power: the two halves of a crossfade add up to full power
    x = 0.3
    assert curve_value(1, x) ** 2 + curve_value(1, 1 - x) ** 2 == pytest.approx(1.0)


def test_a_fade_is_an_envelope_and_a_cut_a_step():
    points = envelope(fade(FADE_IN, 2.0, 100))
    assert points[0] == (2.0, 0.0) and points[-1] == pytest.approx((2.1, 1.0))
    assert envelope(fade(FADE_OUT, 3.0, 0)) == [(3.0, 1.0), (3.0, 0.0)]
    points = envelope(fade(FADE_OUT, 3.0, 500))
    assert points[0] == pytest.approx((2.5, 1.0)) and points[-1] == (3.0, 0.0)
    assert describe(fade(FADE_IN, 61.25, 10, 1)) == "starts at 1:01.250, 10 ms, equal power"


def test_fades_trim_a_track_in_the_export(project_dir):
    """A cut in at 0.5 s and a linear fade-out ending at 1 s over 200 ms:
    silence before and after, the tone between, halfway down at 0.9 s"""
    from mixlab.engine import MixEngineController
    controller = MixEngineController(output="none")
    try:
        project = load(project_dir, controller)
        controller.project = project
        controller.load_project(project)
        tone, other = project.tracks[0], project.tracks[1]
        controller.toggle_mute(other)
        tone.effects[1:1] = [fade(FADE_IN, 0.5, 0), fade(FADE_OUT, 1.0, 200)]
        controller.rebuild_track(tone)
        out = project_dir / "faded.wav"
        assert controller.render_to_file(str(out))
        x, rate = sf.read(str(out))
        left = x[:, 0] if x.ndim > 1 else x

        def level(a: float, b: float) -> float:
            part = left[int(a * rate):int(b * rate)]
            return float(np.sqrt(np.mean(part ** 2)))

        full = level(0.6, 0.75)
        assert full > 0.05
        assert level(0.0, 0.49) < 1e-4 and level(1.01, 2.0) < 1e-4
        # (the gain halfway down the fade, over a few cycles of the tone)
        assert level(0.895, 0.905) / full == pytest.approx(0.5, abs=0.05)
        # A parameter changed: the engine plays the new fade
        tone.effects[1].get_parameter(TIME[FADE_IN])._base_value = 0.7
        controller.apply_param(tone, tone.effects[1], tone.effects[1].parameters[0])
        assert controller.render_to_file(str(out))
        x, rate = sf.read(str(out))
        left = x[:, 0] if x.ndim > 1 else x
        assert level(0.5, 0.69) < 1e-4 and level(0.75, 0.79) > 0.05
        assert math.isfinite(full)
    finally:
        controller.disconnect()


def test_a_fade_added_starts_on_the_very_sample(project_dir):
    """Its time is the position's, not rounded to the millisecond shown"""
    from helpers import in_loop
    from mixlab.effects import get_catalog
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    get_catalog()               # (the list opens at once)
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        frame = 35217               # (not on a millisecond at 48 or 44.1 kHz)
        rate = ui.controller.engine.sample_rate
        ui.controller.seek(frame / rate)
        mode = EffectListMode(ui, 0)
        ui.mode_manager.push_mode(mode)

        def add():
            mode._add_effect()
            ui.mode_manager.current_mode.on_select_callback(FADE_IN)
        in_loop(add)
        added = next(t for t in ui.project.tracks
                     if any(e.effect_id == FADE_IN for e in t.effects))
        effect = next(e for e in added.effects if e.effect_id == FADE_IN)
        assert round(effect.get_parameter(TIME[FADE_IN])._base_value * rate) == frame
    finally:
        ui.controller.disconnect()
