# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""What envelope sends do to the parameters they move, written as those
parameters' own envelopes: for a program that has nothing like them
(nama_export.py)

The engine tells how much each one moves: a copy of the project is exported,
where each also moves the volume of a constant sound of its own, written to a
stem.  Their timing, what they hear (moved by others, perhaps) and what
silences them are then as in the mix.
"""

import math
import tempfile
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple

import numpy as np

from .envelope_sends import AHEAD, DEPTH, KIND, Mover, follows_wave, movers, target

# How often a movement is looked at (seconds, about); how far from it
# straight lines may be, next to all of it (more, if there are too many
# otherwise); and how many a second are too many: it is then too fast for
# ecasound, which sets values some 47 times a second.  For the same reason,
# the fastest oscillator that stays one (Hz).
EVERY = 0.002
CLOSE = (0.01, 0.03, 0.1)
FASTEST = 40
FASTEST_SINE = 10.0
# How many lines the values of effects other than volumes may take
MOST_POINTS = 500

# The constant sound, the volume it is given, and how much the largest
# movement changes it (dB)
STEADY, AT_REST, SWING = 0.5, -20.0, 20.0

# What can be moved by a sine as it is
SWUNG = {"gain", "pan", "amplitude", "send"}

Points = List[Tuple[float, float]]


class Sine(NamedTuple):
    """A parameter that a slow oscillator moves, and nothing else"""
    low: float
    high: float
    freq: float
    phase: float        # (degrees)


def corners(times: np.ndarray, values: np.ndarray, close: float) -> Points:
    """Straight lines that stay close to a curve"""
    # (what stays the same from one point to the next one: its ends)
    turns = np.ones(len(values), bool)
    turns[1:-1] = (values[1:-1] != values[:-2]) | (values[1:-1] != values[2:])
    t, v = times[turns].tolist(), values[turns].tolist()
    out = [(t[0], v[0])]
    (t0, v0), low, high = out[0], -math.inf, math.inf
    for k in range(1, len(t)):
        slope = (v[k] - v0) / (t[k] - t0)
        if not low <= slope <= high:
            t0, v0 = t[k - 1], v[k - 1]
            out.append((t0, v0))
            low, high, slope = -math.inf, math.inf, (v[k] - v0) / (t[k] - t0)
        room = close / (t[k] - t0)
        low, high = max(low, slope - room), min(high, slope + room)
    if len(t) > 1:
        out.append((t[-1], v[-1]))
    return out


class Movement(NamedTuple):
    """How much an envelope send moves, in its Depth's unit: at each step,
    and by how much that varies until the next one"""
    by: np.ndarray
    varies: np.ndarray


def _measure(project, by_param) -> Tuple[Dict[int, Movement], float]:
    """What each envelope send does, by its id(); and the seconds of a
    step"""
    import soundfile

    from .engine import MixEngineController
    from .project import Effect, Project, Track, uid_of
    step = max(1, round(EVERY * project.sample_rate))
    copy = Project.load(project.filepath)
    pairs = [(e, c) for t, u in zip(project.all_tracks(), copy.all_tracks())
             for e, c in zip(t.effects, u.effects)]
    for track in copy.all_tracks():
        track.monitor = False
        track.output_device = track.output_stem = None
    controller = MixEngineController(output="none", input="none")
    with tempfile.TemporaryDirectory(prefix="mixlab-") as directory:
        steady = Path(directory) / "steady.flac"
        controller.load_project(copy)
        length = controller.get_length()
        frames = math.ceil(length * project.sample_rate)
        with soundfile.SoundFile(str(steady), "w", project.sample_rate, 1, "PCM_24") as f:
            for at in range(0, frames, 1 << 20):
                f.write(np.full(min(1 << 20, frames - at), STEADY, np.float32))
        meters = {}
        for effect, twin in pairs:
            if effect.effect_id != KIND or target(project, effect) is None:
                continue
            depth = effect.get_parameter(DEPTH)
            most = max(abs(v) for v in [depth._base_value] + [v for _, v in depth.envelope or []])
            moved = by_param.get(id(depth))
            if moved:               # (as far as it can go)
                most = max([most] + [abs(v) for v in (moved[0].lo, moved[0].hi) if np.isfinite(v)])
            if most == 0:
                continue
            scale = SWING / most
            meter = Track(f"meter {len(meters)}", str(steady))
            meter.ensure_builtin_effects()
            meter.output_stem = f"meter-{len(meters)}"
            copy.add_track(meter)
            volume = meter.volume_effect
            volume.parameters[0]._base_value = AT_REST
            twin.meter = (uid_of(volume), 0, scale, False, AT_REST - SWING, AT_REST + SWING, 0)
            meters[id(effect)] = (meter.output_stem, scale)
        found = {}
        if meters:
            # (the mix itself is not wanted: silence takes no room)
            mute = Effect("amplitude", "Silence")
            mute.add_parameter("amplitude", 0.0)
            copy.mix_track.effects.append(mute)
            controller.load_project(copy)
            controller.render_to_file(str(Path(directory) / "mix.flac"))
            for key, (name, scale) in meters.items():
                found[key] = _movement(Path(directory) / f"{name}.flac", step, scale)
    return found, step / project.sample_rate


def _movement(path: Path, step: int, scale: float) -> Movement:
    """What a meter's file says"""
    import soundfile
    by, varies = [], []
    with soundfile.SoundFile(str(path)) as f:
        for block in f.blocks(step * 4096, dtype="float32", always_2d=True):
            moved = 20 * np.log10(np.maximum(np.abs(block[:, 0]), 1e-7) / STEADY) - AT_REST
            # (the file's own steps, some 0.0002 dB)
            moved[np.abs(moved) < 1e-3] = 0.0
            starts = np.arange(0, len(moved), step)
            by.append(moved[starts] / scale)
            varies.append((np.maximum.reduceat(moved, starts)
                           - np.minimum.reduceat(moved, starts)) / scale)
    return Movement(np.concatenate(by), np.concatenate(varies))


def _too_many(times) -> bool:
    """Whether changes at these times are too many a second, for more than
    a tenth of the seconds that have some"""
    if len(times) == 0:
        return False
    each = np.bincount(np.asarray(times).astype(int))
    each = each[each > 1]
    return len(each) > 0 and bool(np.mean(each > FASTEST) > 0.1)


def _lines(times: np.ndarray, values: np.ndarray, most: float, varies: np.ndarray,
           limit: Optional[int]) -> Tuple[Points, str]:
    """A movement as straight lines, and why it cannot be ("": it can)"""
    # (what goes up and down between two looks at it)
    if _too_many(times[varies > most / 4]):
        return [], "it is moved too fast for ecasound"
    points: Points = []
    for close in CLOSE:
        points = corners(times, values, close * most)
        fast = _too_many([t for t, _ in points])
        if not fast and (limit is None or len(points) <= limit):
            return points, ""
    return [], ("it is moved too fast for ecasound" if fast else
                f"it is moved too much for ecasound ({len(points)} points)")


def _ahead(what_track, mover: Mover) -> float:
    """What an envelope send does not do ahead in its own chain (seconds)"""
    ahead = mover.effect.get_parameter(AHEAD)._base_value / 1000
    return max(0.0, ahead) if mover.track is what_track else 0.0


def _value(by: List[Tuple[Mover, np.ndarray]], own: np.ndarray) -> np.ndarray:
    """What a parameter becomes (as envelope_sends.moved_value)"""
    total, largest = np.zeros_like(own), {}
    for mover, movement in by:
        movement = movement * mover.per
        if not mover.together:
            total += movement
        elif mover.together in largest:
            other = largest[mover.together]
            largest[mover.together] = np.where(np.abs(movement) > np.abs(other), movement, other)
        else:
            largest[mover.together] = movement
    for movement in largest.values():
        total += movement
    first = by[0][0]
    moved = np.clip(own * 2.0 ** total if first.ratio else own + total, first.lo, first.hi)
    return np.where((total == 0) | (own < first.lo) | (own > first.hi), own, moved)


def _sine(project, param, by: List[Mover], by_param) -> Optional[Sine]:
    """A parameter moved by nothing but the slow sine of one oscillator,
    alone in its bus, both as they are all along"""
    if len(by) != 1 or param.envelope or by[0].ratio or not follows_wave(by[0].effect):
        return None
    mover = by[0]
    track, chain = mover.track, [e for e in mover.track.effects if e.enabled]
    at = next((k for k, e in enumerate(chain) if e is mover.effect), None)
    if at is None or not track.is_bus or track.mute or any(
            project.output_of(t) is track or any(project.send_target(e) is track for e in t.effects)
            for t in project.all_tracks()):
        return None
    if [e.effect_id for e in chain[:at]] != ["oscillator"]:
        return None
    if any(p.envelope or id(p) in by_param for e in (chain[0], mover.effect) for p in e.parameters):
        return None
    on = chain[0].on_parameter
    tone = {p.name: float(p._base_value) for p in chain[0].parameters}
    send = {p.name: float(p._base_value) for p in mover.effect.parameters}
    if round(tone["wave"]) != 0 or (on is not None and on._base_value < 0.5) or send[AHEAD] != 0:
        return None
    gain = 10 ** ((tone["level-db"] - send["high-db"]) / 20)
    middle, swing = float(param._base_value), send[DEPTH] * mover.per * gain
    if tone["freq"] > FASTEST_SINE or gain > 1.0001 or not (mover.lo <= middle - abs(swing) and middle + abs(swing) <= mover.hi):
        return None             # (it goes flat at its ends)
    return Sine(middle - swing, middle + swing, tone["freq"], tone["phase"])


def write_in(project) -> Tuple[Dict[int, Sine], List[object],
                               List[Tuple[object, object, object, str]]]:
    """Give the parameters that envelope sends move envelopes of their own,
    which do the same, in a project loaded from its file.  Returns those that
    are sines, by the parameter's id(); the envelope sends that move
    something; and what cannot be (track, effect, parameter, why)"""
    from .effects import align_parameters
    for track in project.all_tracks():
        for effect in track.effects:
            if effect.effect_id in (KIND, "oscillator"):
                align_parameters(effect)        # (a file may leave some out)
    by_param = movers(project)
    sines: Dict[int, Sine] = {}
    active, left = [], []
    if not by_param:
        return sines, active, left
    movements, step = _measure(project, by_param)
    for track in project.all_tracks():
        for effect in track.effects:
            for param in effect.engine_parameters:
                by = [(m, movements[id(m.effect)]) for m in by_param.get(id(param), ())
                      if id(m.effect) in movements
                      and (movements[id(m.effect)].by.any() or movements[id(m.effect)].varies.any())]
                if not by:
                    continue
                active += [m.effect for m, _ in by]
                sine = _sine(project, param, [m for m, _ in by], by_param) \
                    if effect.effect_id in SWUNG else None
                if sine is not None:
                    sines[id(param)] = sine
                times = np.arange(len(by[0][1].by)) * step
                own = np.full(len(times), float(param._base_value))
                if param.envelope:
                    from .services import envelope_points
                    own = np.interp(times, *zip(*envelope_points(param)))
                varies = np.zeros(len(times))
                for m, x in by:
                    varies += np.interp(times - _ahead(track, m), times, x.varies) * abs(m.per)
                by = [(m, np.interp(times - _ahead(track, m), times, x.by)) for m, x in by]
                value = _value(by, own)
                shown = np.log2(value) if by[0][0].ratio else value
                most = max(varies.max(), *(np.abs(x * m.per).max() for m, x in by))
                if sine is None:
                    volume = effect.effect_id in ("gain", "amplitude", "send")
                    points, why = _lines(times, shown, most, varies, None if volume else MOST_POINTS)
                    if why:
                        left.append((track, effect, param, why))
                        continue
                else:
                    points = [(0.0, sine.low), (1.0, sine.high)]    # (the sine is written)
                param.envelope = [(t, 2.0 ** v if by[0][0].ratio else v) for t, v in points]
    return sines, active, left
