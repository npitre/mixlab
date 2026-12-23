# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fade-in and fade-out: built-in effects of MixLab's own, which the
engine plays as an amplitude with an envelope (see
docs/technical/PIECES_DESIGN.md)

A fade-in starts at a time: silence before it, then the sound rises
over its length along its curve.  A fade-out ends at a time: the sound
falls over its length, silence after.  Their times are the project's,
as markers' are.  A length of 0 is a cut.  Together they trim a track
(a fade-in where it is to start, a fade-out where it is to end), and
pieces of files overlapping with their fades make crossfades.

The engine knows nothing of them: an effect of theirs goes to it as an
"amplitude" whose envelope is the fade (its curve as short straight
segments, too short to be told from it), its own parameters given
nowhere else.
"""

import math
from typing import List, Optional, Tuple

FADE_IN = "fade-in"
FADE_OUT = "fade-out"
FADE_IDS = (FADE_IN, FADE_OUT)

# Parameter names, as saved (see Effect.parameters)
TIME = {FADE_IN: "starts-at", FADE_OUT: "ends-at"}
LENGTH = "length-ms"
CURVE = "curve"

# The curves, sox's set (its fade's t, q, h, l and p): rising from 0 to
# 1 as x goes from 0 to 1
CURVES = [
    (0.0, "linear"),
    (1.0, "equal power"),       # a quarter sine: two different sounds crossfaded
    (2.0, "S-curve"),           # a half sine: the same sound, smoothly
    (3.0, "logarithmic"),       # even in dB, from -60 dB
    (4.0, "parabolic"),         # an inverted parabola: quick at first
]

DEFAULT_LENGTH_MS = 10.0
DEFAULT_CURVE = 1.0

# Straight segments a curve is drawn with (64: the largest difference
# from the curve is below 0.1 dB where it matters)
SEGMENTS = 64


def curve_value(curve: float, x: float) -> float:
    """The curve's gain at x (0: the fade's silent end, 1: full)"""
    x = min(1.0, max(0.0, x))
    kind = int(round(curve))
    if kind == 1:
        return math.sin(x * math.pi / 2)
    if kind == 2:
        return (1 - math.cos(x * math.pi)) / 2
    if kind == 3:
        return 0.0 if x <= 0 else 10 ** ((x - 1) * 60 / 20)
    if kind == 4:
        return 1 - (1 - x) ** 2
    return x


def is_fade(effect_id: str) -> bool:
    return effect_id in FADE_IDS


def infos() -> list:
    """The two effects' descriptions, for the catalog (see effects.py)"""
    from .effects import EffectInfo, ParamInfo

    def params(kind: str) -> list:
        return [ParamInfo(TIME[kind], 0.0, 0.0, 360000.0, unit="time", effect_id=kind, index=0),
                ParamInfo(LENGTH, DEFAULT_LENGTH_MS, 0.0, 60000.0, unit="ms",
                          effect_id=kind, index=1),
                ParamInfo(CURVE, DEFAULT_CURVE, 0.0, float(len(CURVES) - 1), kind="choice",
                          choices=list(CURVES), effect_id=kind, index=2)]
    return [EffectInfo(FADE_IN, "Fade in", "MixLab", "Builtin", params(FADE_IN)),
            EffectInfo(FADE_OUT, "Fade out", "MixLab", "Builtin", params(FADE_OUT))]


def _values(effect) -> Tuple[float, float, float]:
    """(its time, its length in seconds, its curve)"""
    def value(name: str, default: float) -> float:
        param = effect.get_parameter(name)
        return float(param._base_value) if param is not None else default
    time = value(TIME[effect.effect_id], 0.0)
    length = max(0.0, value(LENGTH, DEFAULT_LENGTH_MS)) / 1000.0
    return time, length, value(CURVE, DEFAULT_CURVE)


def envelope(effect) -> List[Tuple[float, float]]:
    """The amplitude's envelope a fade effect plays as: (seconds, gain)"""
    time, length, curve = _values(effect)
    effect.given = (time, length)
    fade_in = effect.effect_id == FADE_IN
    if length <= 0:
        # (a cut: a step, two points at the same time)
        return [(time, 0.0), (time, 1.0)] if fade_in else [(time, 1.0), (time, 0.0)]
    start = time if fade_in else time - length
    points = []
    for k in range(SEGMENTS + 1):
        x = k / SEGMENTS
        gain = curve_value(curve, x if fade_in else 1 - x)
        points.append((start + x * length, gain))
    return points


def engine_spec(effect) -> dict:
    """What the engine gets for a fade effect (see MixEngineController's
    _effect_specs)"""
    return {"kind": "amplitude", "params": [1.0], "enabled": bool(effect.enabled),
            "envelopes": [envelope(effect)]}


def describe(effect) -> Optional[str]:
    """"Fade in at 4:21.400, 10 ms, equal power", for lists"""
    if not is_fade(effect.effect_id):
        return None
    from .interface import format_time
    time, length, curve = _values(effect)
    name = dict(CURVES).get(float(round(curve)), "linear")
    where = "starts at" if effect.effect_id == FADE_IN else "ends at"
    return f"{where} {format_time(time)}, {length * 1000:g} ms, {name}"
