# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stretches and scenes: values in force from one marker until another,
fading in and out over what lies beneath them (docs/technical/AUTOMATION_DESIGN.md)

A stretch has its own values and optionally a scene's (its own win), an
entry and an exit ramp, each inner or outer.  Each stretch is a layer with
a weight from 0 to 1 over time; for each parameter it sets:

    value(t) = below(t) * (1 - w(t)) + stretch value * w(t)

where below is the base value and the point automations (the underlying
curve), with the lower stretches applied.  Stretches are stacked by their
start (a later one above; at the same time, the one at the later marker),
then the shorter above: so one inside another is above it.  Adjacent
stretches setting the same parameter crossfade.

`compose` turns a parameter's underlying curve and the stretches into the
breakpoints the engine plays (linear between points, a step where two
points share a time).
"""

import bisect
import math
from typing import List, Optional, Tuple

SIDES = ("inner", "outer")
POINT_SIDES = ("after", "before")

# Where a stretch's weight and the curve below it both change, the result
# is not a straight line: sampled this often (seconds)
SAMPLE = 0.02


class Ramp:
    """An entry or exit ramp: its side (inner/outer) and duration (s);
    None: from the scene, else the project's defaults"""

    def __init__(self, side: Optional[str] = None, duration: Optional[float] = None):
        self.side = side
        self.duration = duration

    def to_dict(self) -> dict:
        data = {}
        if self.side is not None:
            data['side'] = self.side
        if self.duration is not None:
            data['ramp'] = self.duration
        return data

    @classmethod
    def from_dict(cls, data) -> 'Ramp':
        if not isinstance(data, dict):
            return cls()
        side = data.get('side')
        duration = data.get('ramp')
        return cls(side if side in SIDES else None,
                   max(0.0, float(duration)) if isinstance(duration, (int, float)) else None)

    def is_default(self) -> bool:
        return self.side is None and self.duration is None


class LayerValue:
    """A value a stretch or scene gives a parameter"""

    def __init__(self, track, effect, parameter, value: float):
        self.track = track
        self.effect = effect
        self.parameter = parameter
        self.value = value


class ValueSet:
    """Values for parameters (one per parameter)"""

    def __init__(self):
        self.values: List[LayerValue] = []

    def own_value(self, parameter) -> Optional[LayerValue]:
        return next((v for v in self.values if v.parameter is parameter), None)

    def set_value(self, track, effect, parameter, value: float) -> LayerValue:
        entry = self.own_value(parameter)
        if entry is None:
            entry = LayerValue(track, effect, parameter, value)
            self.values.append(entry)
        else:
            entry.value = value
        return entry

    def remove_value(self, parameter) -> Optional[LayerValue]:
        entry = self.own_value(parameter)
        if entry is not None:
            self.values.remove(entry)
        return entry

    def drop(self, track=None, effect=None) -> List[LayerValue]:
        """Remove the values of a track's or an effect's parameters"""
        gone = [v for v in self.values
                if (track is not None and v.track is track)
                or (effect is not None and v.effect is effect)]
        self.values = [v for v in self.values if v not in gone]
        return gone


class Scene(ValueSet):
    """A named set of values, applied as stretches"""

    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.entry = Ramp()
        self.exit = Ramp()


class Stretch(ValueSet):
    """Values in force from a marker until another (None: the end)"""

    def __init__(self, start, end, scene: Optional[Scene] = None):
        super().__init__()
        self.start = start
        self.end = end
        self.scene = scene
        self.entry = Ramp()
        self.exit = Ramp()

    def value_for(self, parameter) -> Optional[LayerValue]:
        """The value it gives a parameter: its own, else its scene's"""
        own = self.own_value(parameter)
        if own is not None or self.scene is None:
            return own
        return self.scene.own_value(parameter)

    def all_values(self) -> List[LayerValue]:
        """Every value in force: its own and its scene's others"""
        values = list(self.values)
        if self.scene is not None:
            mine = {v.parameter for v in values}
            values += [v for v in self.scene.values if v.parameter not in mine]
        return values

    @property
    def end_time(self) -> float:
        return self.end.time if self.end is not None else math.inf

    @property
    def level(self) -> tuple:
        """Where it is among the others: one with a greater level is above"""
        return self.start.time, self.start.number, -self.end_time

    def ramp(self, project, which: str) -> Tuple[str, float]:
        """(side, duration) of the entry or exit ramp, as resolved: the
        stretch's, else its scene's, else the project's"""
        own = getattr(self, which)
        scene = getattr(self.scene, which) if self.scene is not None else Ramp()
        default = project.entry_default if which == 'entry' else project.exit_default
        side = own.side or scene.side or default.side or ('outer' if which == 'entry' else 'inner')
        duration = next((d for d in (own.duration, scene.duration, default.duration)
                         if d is not None), project.default_automation_step_ramp)
        return side, max(0.0, duration)

    def knots(self, project) -> Tuple[float, float, float, float]:
        """Where its weight starts rising, reaches 1, starts falling and
        reaches 0"""
        start, end = self.start.time, self.end_time
        side, d = self.ramp(project, 'entry')
        a0, a1 = (start - d, start) if side == 'outer' else (start, start + d)
        side, d = self.ramp(project, 'exit')
        b0, b1 = (end, end + d) if side == 'outer' else (end - d, end)
        return a0, a1, b0, b1


def weight(knots, t: float, left: bool = False) -> float:
    """A stretch's weight at t (left: the limit from before t, where it
    steps).  The exit ramp starts from the weight reached then (as a step
    automation's ramp takes over from the value reached): a stretch
    shorter than its entry ramp fades out from where it got to."""
    a0, a1, b0, b1 = knots

    def entry(t, left):
        if left:
            return 0.0 if t <= a0 else 1.0 if t > a1 else (t - a0) / (a1 - a0)
        return 0.0 if t < a0 else 1.0 if t >= a1 else (t - a0) / (a1 - a0)

    def leave(t, left):
        if left:
            return 1.0 if t <= b0 else 0.0 if t > b1 else 1.0 - (t - b0) / (b1 - b0)
        return 1.0 if t < b0 else 0.0 if t >= b1 else 1.0 - (t - b0) / (b1 - b0)

    # (an exit starting before the entry: from 0)
    start = max(b0, a0)
    if t < start or (left and t == start):
        return entry(t, left)
    return entry(start, False) * leave(t, left)


def curve_value(points, base: float, t: float, left: bool = False) -> float:
    """A breakpoint curve's value at t (after any step at t; left: before
    it); base before the first point"""
    if not points:
        return base
    if left:
        before = [p for p in points if p[0] < t]
        after = [p for p in points if p[0] >= t]
    else:
        before = [p for p in points if p[0] <= t]
        after = [p for p in points if p[0] > t]
    if not before:
        return base
    t0, v0 = before[-1]
    if not after:
        return v0
    t1, v1 = after[0]
    if t1 == t0:
        return v1 if not left else v0
    return v0 + (v1 - v0) * (t - t0) / (t1 - t0)


def layers_for(parameter, project) -> list:
    """The stretches setting a parameter, bottom first, with their value
    and knots

    A stretch followed by another setting the parameter too, starting at
    its end marker, holds until that one is fully in instead of fading
    out by itself: the two crossfade (fading out under one fading in
    would let what is beneath them through half way)."""
    layers = []
    for stretch in project.stretches:
        entry = stretch.value_for(parameter)
        if entry is None or stretch.end_time <= stretch.start.time:
            continue
        layers.append((stretch, entry.value, stretch.knots(project)))
    for i, (stretch, value, knots) in enumerate(layers):
        if stretch.end is None:
            continue
        follower = next((k for s, _, k in layers if s.start is stretch.end and s is not stretch), None)
        if follower is not None:
            full = max(follower[1], stretch.end_time)
            layers[i] = (stretch, value, (knots[0], knots[1], full, full))
    layers.sort(key=lambda l: l[0].level)
    return layers


def stacked(project) -> list:
    """The stretches in their order, bottom first"""
    return sorted(project.stretches, key=lambda s: s.level)


def comes_in_over(project, other, one) -> bool:
    """Whether a stretch comes in slowly from where it starts, over a
    value of another one: started at the same time (one is cut there), it
    must still be above it, on a later marker"""
    side, duration = other.ramp(project, 'entry')
    return side == "inner" and duration > 0.0 and \
        any(other.value_for(v.parameter) is not None for v in one.all_values())


def keep_order(project, order: list) -> list:
    """Stretches cut to start later than they did may now be above one
    that was above them (order: as stacked before).  That one covers them
    whole: they get its value for the parameters both set.  Returns the
    values that may be heard otherwise, to refresh"""
    changed = []
    # (nothing else tells apart two that now start and end together)
    project.stretches.sort(key=order.index)
    now = {stretch: k for k, stretch in enumerate(stacked(project))}
    for k, one in enumerate(order):
        for other in order[k + 1:]:
            if one.level == other.level:
                changed += other.all_values()
            if now[one] < now[other] or one.end_time > other.end_time + 1e-6:
                continue
            for value in one.all_values():
                above = other.value_for(value.parameter)
                if above is not None and above.value != value.value:
                    changed.append(one.set_value(value.track, value.effect, value.parameter,
                                                 above.value))
    return changed


def compose(parameter, project, points) -> Optional[list]:
    """A parameter's breakpoints with the stretches applied, from its
    underlying curve (points, None: its base value throughout).  Points
    before 0 are dropped (the value at 0 kept)."""
    base = parameter._base_value
    layers = layers_for(parameter, project)
    if not layers:
        return _from_zero(points, base)
    curve = _curve(points, base)
    active = range(len(layers))

    def value(t, left=False):
        v = curve(t, left)
        for i in active:
            _, target, knots = layers[i]
            w = weight(knots, t, left)
            if w:
                v = v * (1.0 - w) + target * w
        return v

    times = {0.0}
    times.update(t for t, _ in points or [])
    for _, _, knots in layers:
        times.update(k for k in knots if math.isfinite(k))
    times = sorted(t for t in times if t >= 0.0)
    # Only the layers whose ramps span [t0, t1] weigh anything there (a
    # layer weighs 0 before its a0 and from its b1 on, and every knot is
    # one of the times): a sweep keeps those, in their order, so that
    # each value looks at a few layers instead of all
    by_start = sorted(range(len(layers)), key=lambda i: layers[i][2][0])
    started, live = 0, []

    def spanning(t0, t1):
        nonlocal started, live
        while started < len(by_start) and layers[by_start[started]][2][0] <= t1:
            live.append(by_start[started])
            started += 1
        live = [i for i in live if layers[i][2][3] >= t0]
        return sorted(live)

    active = spanning(0.0, 0.0)
    out = [(0.0, value(0.0))]
    for t0, t1 in zip(times, times[1:]):
        active = spanning(t0, t1)
        v0 = value(t0)
        v1 = value(t1, left=True)
        mid = value((t0 + t1) / 2)
        if abs(mid - (v0 + v1) / 2) > 1e-9 * (1.0 + abs(mid)):
            # Not a straight line: sampled
            n = max(2, math.ceil((t1 - t0) / SAMPLE))
            for k in range(1, n):
                t = t0 + (t1 - t0) * k / n
                out.append((t, value(t)))
        out.append((t1, v1))
        after = value(t1)
        if after != v1:
            out.append((t1, after))
    return _simplified(out)


def _curve(points, base):
    """curve_value for these points, found by bisection (they are
    sorted by time: else as curve_value does, scanning them)"""
    points = points or []
    times = [p[0] for p in points]
    if any(a > b for a, b in zip(times, times[1:])):
        return lambda t, left=False: curve_value(points, base, t, left)

    def curve(t, left=False):
        # (as curve_value: the last point at or before t, or before it
        # when left, and the next one)
        i = bisect.bisect_left(times, t) if left else bisect.bisect_right(times, t)
        if i == 0:
            return base
        t0, v0 = points[i - 1]
        if i == len(points):
            return v0
        t1, v1 = points[i]
        if t1 == t0:
            return v1 if not left else v0
        return v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return curve


def _from_zero(points, base):
    """Points from 0 on: those before 0 replaced by the value at 0"""
    if not points or points[0][0] >= 0.0:
        return points
    later = [p for p in points if p[0] > 0.0]
    return [(0.0, curve_value(points, base, 0.0))] + later


def _simplified(points):
    """Without the points in the middle of a straight line or of a flat
    stretch (a step's two points kept)"""
    out = []
    for p in points:
        if out and p == out[-1]:
            continue
        while len(out) >= 2:
            (ta, va), (tb, vb) = out[-2], out[-1]
            tc, vc = p
            if ta == tb or tb == tc:
                break
            expected = va + (vc - va) * (tb - ta) / (tc - ta)
            if abs(expected - vb) > 1e-9 * (1.0 + abs(vb)):
                break
            out.pop()
        out.append(p)
    # (the value holds after the last point anyway)
    while len(out) >= 2 and out[-1][1] == out[-2][1] and out[-1][0] != out[-2][0]:
        out.pop()
    return out
