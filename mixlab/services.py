# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Service layer for parameter management and automation"""

import math
from typing import TYPE_CHECKING, List, Optional

if TYPE_CHECKING:
    from .project import Automation


def rebuild_parameter_envelope(param, project):
    """Rebuild a parameter's envelope from its automations and the
    stretches: param.envelope becomes a list of (time, value) points (None
    when nothing changes it).

    Shared logic used at both load time and run time.  A "step"
    automation ramps from the value in effect to its value over its ramp
    duration (0: at once): starting at its marker (side "after") or
    arriving there (side "before"); an "envelope" automation is a point at
    its marker, joined to the others by straight lines.  Each automation
    takes over where its ramp starts: a ramp still under way there is
    cut where it is (the next ramp starts from the value reached), and
    of automations at the same time the later in the list wins.  Points
    at the same time make a step (as in the engine).  Then the stretches
    are laid over that curve (layers.compose)."""
    from .layers import compose
    param.envelope = compose(param, project, automation_points(param, project) or None) or None


def step_ramp(auto, project) -> tuple:
    """When a step's ramp starts, and when it arrives"""
    t = auto.marker.time
    ramp = max(0.0, auto.ramp_duration if auto.ramp_duration is not None
               else project.default_automation_step_ramp)
    side = getattr(auto, 'side', None) or getattr(project, 'point_side', 'after')
    return (t - ramp, t) if side == "before" else (t, t + ramp)


def automation_points(param, project) -> list:
    """The curve of a parameter's automations alone (see
    rebuild_parameter_envelope)"""
    points = []

    def value_at(t):
        """The value at time t (after any step at t)"""
        before = [p for p in points if p[0] <= t]
        if not before:
            return param._base_value
        t0, v0 = before[-1]
        after = [p for p in points if p[0] > t]
        if not after:
            return v0
        t1, v1 = after[0]
        return v0 + (v1 - v0) * (t - t0) / (t1 - t0)

    def take_over(t):
        """Drop what comes after t, ending at the value reached at t"""
        nonlocal points
        v = value_at(t)
        cut = any(p[0] > t for p in points)
        points = [p for p in points if p[0] <= t]
        if cut and (not points or points[-1] != (t, v)):
            points.append((t, v))
        return v

    # The automations are sorted by marker time
    for auto in param.automations:
        if not auto.enabled:
            continue
        t = auto.marker.time
        if auto.type == "step":
            start, end = step_ramp(auto, project)
            previous = take_over(start)
            if not points or points[-1] != (start, previous):
                points.append((start, previous))
            points.append((end, auto.value))
        else:
            take_over(t)
            points.append((t, auto.value))
    return points


def ramp_through(param, project, time: float) -> Optional[tuple]:
    """The step whose ramp passes through a time, to arrive at its marker
    after it, no automation being at that time itself: (the step, when its
    ramp starts, the value reached at that time)"""
    from .layers import curve_value
    near = 1e-6
    auto = next((a for a in param.automations if a.enabled and a.time >= time - near), None)
    if auto is None or auto.type != "step" or auto.time <= time + near:
        return None
    start, end = step_ramp(auto, project)
    if start >= time - near or end > auto.time:
        return None
    return auto, start, curve_value(automation_points(param, project), param._base_value, time)


def envelope_points(param):
    """The envelope the engine plays for a parameter, or None: its points,
    after its base value from the start until the first point (held
    there, then a step to the first point's value, as curve_value has it:
    the engine would join the two by a straight line)"""
    if not param.envelope:
        return None
    points = [(float(t), float(v)) for t, v in param.envelope]
    t0, v0 = points[0]
    base = float(param._base_value)
    if t0 > 0:
        points[:0] = [(0.0, base)] + ([(t0, base)] if v0 != base else [])
    return points


def cannot_automate(effect, param) -> Optional[str]:
    """Why a parameter cannot be automated, nor given a value by a stretch
    or a scene; None if it can"""
    from .envelope_sends import AHEAD, KIND
    from .fades import is_fade
    if effect.effect_id == 'limiter':
        return "The limiter's settings can't be automated"
    if effect.effect_id == KIND and param.name == AHEAD:
        # (it changes how far ahead the track is read: a jump each time)
        return "How far ahead an envelope send moves can't be automated"
    if is_fade(effect.effect_id):
        # (the engine plays the curve they make, from their own values)
        return "A fade's settings can't be automated (an Amplitude's can)"
    return None


class Target:
    """What an edit of a parameter changes (docs/technical/AUTOMATION_DESIGN.md,
    "Where an edit goes"):

    - "base": its base value;
    - "point": a point automation (owner: the Automation);
    - "stretch": a stretch's value (owner: the Stretch; its own value,
      an override when it uses a scene);
    - "scene": a scene's value, for all its uses (owner: the Scene,
      reached through `via`, one of its uses).

    A stretch or scene not giving the parameter a value yet gets one
    when the value is set."""

    def __init__(self, service: 'ParameterService', track, effect, param, kind: str,
                 owner=None, via=None, time: float = 0.0):
        self.service = service
        self.track, self.effect, self.parameter = track, effect, param
        self.kind = kind
        self.owner = owner
        self.via = via
        self.time = time

    @property
    def key(self):
        return (self.kind, self.owner)

    def entry(self):
        """The stretch's or scene's value entry for the parameter (None:
        none yet)"""
        if self.kind == "stretch":
            return self.owner.value_for(self.parameter)
        if self.kind == "scene":
            return self.owner.own_value(self.parameter)
        return None

    def sets(self) -> bool:
        """Whether it gives the parameter a value already"""
        if self.kind in ("stretch", "scene"):
            return self.entry() is not None
        return True

    def heard(self) -> float:
        """The value played at the target's time"""
        from .layers import curve_value
        return curve_value(self.parameter.envelope, self.parameter._base_value, self.time)

    @property
    def value(self) -> float:
        if self.kind == "base":
            return self.parameter._base_value
        if self.kind == "point":
            # The automation's own value, which an edit changes (an
            # envelope's, between its points, is not what is heard: shown
            # as that, a step would move the point by the difference)
            return self.owner.value
        entry = self.entry()
        return entry.value if entry is not None else self.heard()

    @value.setter
    def value(self, value: float):
        if self.kind == "base":
            self.parameter._base_value = value
        elif self.kind == "point":
            self.owner.value = value
        elif self.kind == "stretch" and self.owner.own_value(self.parameter) is None:
            # (an override of its scene's value, or a new value)
            self.owner.set_value(self.track, self.effect, self.parameter, value)
        elif self.kind == "stretch":
            self.owner.own_value(self.parameter).value = value
        else:
            self.owner.set_value(self.track, self.effect, self.parameter, value)
        self.service.refresh(self.track, self.effect, self.parameter)

    def label(self) -> str:
        """Where the edit goes, for the status line: "base", "marker 3",
        "Talk at M15 only", "stretch M3-M4", "Talk scene: all uses"
        """
        if self.kind == "base":
            return "base"
        if self.kind == "point":
            return f"marker {self.owner.marker.number}"
        if self.kind == "scene":
            return f"{self.owner.name} scene: all uses"
        stretch = self.owner
        if stretch.scene is not None:
            return f"{stretch.scene.name} at M{stretch.start.number} only"
        return f"stretch {stretch_span(stretch)}"

    def where(self) -> str:
        """" (label)" except for the base value"""
        return "" if self.kind == "base" else f" ({self.label()})"


def stretch_span(stretch) -> str:
    """M3-M4, M3-end"""
    end = f"M{stretch.end.number}" if stretch.end is not None else "end"
    return f"M{stretch.start.number}-{end}"


class ParameterContext:
    """Context-aware wrapper for a parameter that knows about automation:
    its value is the edit target's (ParameterService.target)"""

    def __init__(self, service: 'ParameterService', track, effect,
                 param, current_time: float):
        self._service = service
        self._track = track
        self._effect = effect
        self._param = param
        self._current_time = current_time
        self._controlling_automation: Optional['Automation'] = None  # Cached controlling automation
        self._automation_resolved = False  # Track if we've looked it up
        self._target = None

    def _get_controlling_automation(self):
        """Find and cache controlling automation (walk list once)

        Returns the latest enabled automation at or before current time.
        """
        if not self._automation_resolved:
            self._automation_resolved = True
            self._controlling_automation = controlling_automation(self._param, self._current_time)
        return self._controlling_automation

    @property
    def target(self) -> Target:
        """What an edit changes here"""
        if self._target is None:
            self._target = self._service.target(self._track, self._effect, self._param,
                                                self._current_time)
        return self._target

    @property
    def value(self) -> float:
        """The edit target's value (a stretch's, the controlling
        automation's, else the base value)"""
        return self.target.value

    @value.setter
    def value(self, new_value: float):
        self.target.value = new_value

    def where(self) -> str:
        """" (marker 3)", " (Talk at M15 only)"...: where an edit goes;
        empty for the base value"""
        return self.target.where()

    def tag(self) -> Optional[str]:
        """What controls the value here, for display in brackets (None:
        the base value)"""
        target = self.target
        if target.kind == "point":
            return self._service.describe_automation(target.owner)
        if target.kind in ("stretch", "scene"):
            return target.label()
        return None

    @property
    def controlling_automation(self):
        """Automation controlling this parameter at the current time (or None)"""
        return self._get_controlling_automation()

    @property
    def controlling_marker(self):
        """Get marker controlling this parameter at current time

        Uses cached controlling automation to avoid redundant lookups.
        """
        controlling_auto = self._get_controlling_automation()
        return controlling_auto.marker if controlling_auto else None

    @property
    def base_value(self) -> float:
        """Get base value (ignoring automation)"""
        return self._param._base_value

    @base_value.setter
    def base_value(self, value: float):
        """Set base value directly (ignoring automation)"""
        self._param._base_value = value


def controlling_automation(param, time: float):
    """The latest enabled automation at or before a time (None)"""
    found = None
    for auto in param.automations:   # (sorted by marker time)
        if not auto.enabled:
            continue
        if auto.marker.time <= time:
            found = auto
        else:
            break
    return found


class ParameterService:
    """Access to parameters with automation awareness, and propagation of
    parameter/automation changes to the audio engine"""

    def __init__(self, project, controller):
        self.project = project
        self.controller = controller
        # The edit target chosen with Shift+E: (kind, owner) and the span
        # of time it holds for (it lapses when the position leaves it)
        self.choice = None

    def _current_time(self) -> float:
        return self.controller.current_position if self.controller else 0.0

    # -- edit targets ----------------------------------------------------

    def covering(self, time: float) -> list:
        """The stretches whose markers enclose a time, the top one first"""
        from .hotkeys import MARKER_TOLERANCE
        t = time + MARKER_TOLERANCE
        covering = [s for s in self.project.stretches if s.start.time <= t < s.end_time]
        covering.sort(key=lambda s: s.level)
        return covering[::-1]

    def targets(self, track, effect, param, time: float) -> List[Target]:
        """Where an edit of a parameter can go at a time, in the order
        Shift+E goes through them: each enclosing stretch (top first) and
        its scene, the controlling point automation, the base value"""
        options = []
        for stretch in self.covering(time):
            options.append(Target(self, track, effect, param, "stretch", stretch, time=time))
            if stretch.scene is not None and all(o.owner is not stretch.scene for o in options):
                options.append(Target(self, track, effect, param, "scene", stretch.scene,
                                      via=stretch, time=time))
        auto = controlling_automation(param, time)
        if auto is not None:
            options.append(Target(self, track, effect, param, "point", auto, time=time))
        if cannot_automate(effect, param):
            # (values that earlier versions let in are played: seen, changed
            # and removed, but no new ones)
            options = [o for o in options if o.kind == "point" or o.sets()]
        options.append(Target(self, track, effect, param, "base", time=time))
        return options

    def _span(self, time: float):
        """The span of time a choice holds for: the top enclosing
        stretch's, else from the current marker to the next"""
        covering = self.covering(time)
        if covering:
            return covering[0].start.time, covering[0].end_time
        from .hotkeys import MARKER_TOLERANCE
        t = time + MARKER_TOLERANCE
        starts = [m.time for m in self.project.markers if m.time <= t]
        ends = [m.time for m in self.project.markers if m.time > t]
        return (max(starts) if starts else 0.0), (min(ends) if ends else math.inf)

    def target(self, track, effect, param, time: float) -> Target:
        """Where an edit goes: the choice made with Shift+E while it holds,
        else the top enclosing stretch giving the parameter a value, else
        the controlling point automation, else the base value"""
        options = self.targets(track, effect, param, time)
        if self.choice is not None:
            key, (t0, t1) = self.choice
            from .hotkeys import MARKER_TOLERANCE
            if t0 <= time + MARKER_TOLERANCE < t1:
                chosen = next((o for o in options if o.key == key), None)
                if chosen is not None:
                    return chosen
            else:
                self.choice = None
        return next((o for o in options if o.kind == "stretch" and o.sets()),
                    next(o for o in options if o.kind in ("point", "base")))

    def next_target(self, track, effect, param) -> Target:
        """Shift+E: the next place an edit can go (it then holds while the
        position stays within the span)"""
        time = self._current_time()
        options = self.targets(track, effect, param, time)
        current = self.target(track, effect, param, time)
        i = next(i for i, o in enumerate(options) if o.key == current.key)
        chosen = options[(i + 1) % len(options)]
        self.choice = (chosen.key, self._span(time))
        return chosen

    def describe_automation(self, auto) -> str:
        """Short description of a point automation for display"""
        marker = auto.marker
        text = f"Auto: M{marker.number} {marker.name}"
        if auto.type == "step":
            ramp = auto.ramp_duration
            if ramp is None:
                ramp = self.project.default_automation_step_ramp
            side = auto.side or self.project.point_side
            text += f", step {ramp:g}s {side}"
        else:
            text += ", envelope"
        return text

    def context(self, track, effect, param) -> ParameterContext:
        """Context-aware wrapper for a parameter at the current position"""
        return ParameterContext(self, track, effect, param, self._current_time())

    def get_parameter(self, track_idx: int, effect_idx: int, param_idx: int) -> ParameterContext:
        """Context-aware wrapper for a parameter given by indices (-1:
        the mix track's)"""
        track = self.project.mix_track if track_idx == -1 else self.project.tracks[track_idx]
        effect = track.effects[effect_idx]
        return self.context(track, effect, effect.parameters[param_idx])

    def refresh(self, track, effect, param):
        """Rebuild a parameter's envelope and push it to the audio engine

        Must be called after any change to a parameter's base value or to
        its automations (value, type, ramp, marker time, added or removed).
        """
        from .links import sync
        self._push(track, effect, param)
        # (linked: the others follow; docs in links.py)
        sync(self.project, param, self._push)

    def _push(self, track, effect, param):
        from .fades import LENGTH, is_fade
        if is_fade(effect.effect_id) and param.name == LENGTH:
            from .pieces import keep_cut
            keep_cut(self.project, track, effect)
        rebuild_parameter_envelope(param, self.project)
        self.project.dirty = True
        if self.controller:
            self.controller.apply_param(track, effect, param)

    def refresh_automations(self, automations):
        """refresh() every parameter touched by a list of automations"""
        seen = set()
        for auto in automations:
            if auto.parameter in seen:
                continue
            seen.add(auto.parameter)
            if auto.track in self.project.all_tracks() and auto.effect in auto.track.effects:
                self.refresh(auto.track, auto.effect, auto.parameter)
