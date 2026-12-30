# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""What goes with the sound when a passage of the show is cut or copied:
the markers, the automation, the stretches (docs/technical/PIECES_DESIGN.md)

Cut or copied, the show is then made of parts of what it was, one after
the other: two after a cut, three after a copy (the passage twice).  At
each join, one rule: what is before it ends as it was heard, what is
after it starts as it was heard.  For the automation, points and steps
are added there where the markers do not do it by themselves; a stretch
is cut in as many as it was in parts that do not follow each other.
"""

from . import pieces
from .layers import Ramp, Stretch, comes_in_over, keep_order, stacked
from .project import Automation, Marker
from .services import ramp_through

NEAR = 1e-6
# The steps and the stretches cut at a join: over its own fades
FADE = pieces.DEFAULT_LENGTH_MS / 1000


class _Part:
    """A part of the show as it was, from start (none: -infinity) until end.  marker(m): what
    one of its markers is now (None: not one of this part)"""

    def __init__(self, start: float, end: float, markers: dict):
        self.start, self.end, self.markers = start, end, markers
        self.copied = False             # (played already elsewhere)

    def marker(self, marker):
        return self.markers.get(marker)


class _Join:
    """Where a part now follows another: the markers there of the one
    before (lefts), of the one after (rights), and those made when needed"""

    def __init__(self, project, time, lefts, rights, name):
        self.project, self.time, self.name = project, time, name
        self.lefts, self.rights = lefts, rights
        self.ends_there = bool(lefts)   # (a marker of the part before)

    def _made(self, number) -> Marker:
        marker = Marker(number, self.name, self.time)
        self.project.markers.append(marker)
        self.project._renumber_markers()
        return marker

    def left(self) -> Marker:
        """The last marker of the part before"""
        if not self.lefts:
            self.lefts.append(self._made(self.rights[0].number - 0.5 if self.rights
                                         else len(self.project.markers)))
        return self.lefts[-1]

    def right(self, param=None) -> Marker:
        """The first marker of the part after; for a value of a parameter,
        that of the part before does if it has none"""
        if not self.rights and (param is None or not self.lefts or any(
                a.parameter is param and a.enabled for a in self.lefts[-1].automations)):
            self.rights.append(self._made(len(self.project.markers)))
        return self.rights[0] if self.rights else self.lefts[-1]

    def edge(self, under: bool) -> Marker:
        """Where a stretch cut there starts or ends.  under: another starts
        with the part after, and comes in slowly over it (then on a marker
        before that one's: at the same one, the longest is below, and one
        that ends lasts until the other is in)"""
        if under:
            return self.left()
        return self.lefts[-1] if self.ends_there and not self.rights else self.right()


class _Curve:
    """A parameter's automations as they were"""

    def __init__(self, param, project):
        self.param, self.project = param, project
        self.autos = sorted((a for a in param.automations if a.enabled),
                            key=lambda a: (a.time, a.marker.number))

    def before(self, time):
        return [a for a in self.autos if a.time < time - NEAR]

    def at(self, time):
        return [a for a in self.autos if abs(a.time - time) <= NEAR]

    def after(self, time):
        return [a for a in self.autos if a.time > time + NEAR]

    def state(self, earlier, later, time) -> tuple:
        """From the automations up to a time and those from it on: the value
        there, and whether a line was going to another one (the steps: the
        value they lead to)"""
        if not earlier:
            return self.param._base_value, False
        one = earlier[-1]
        if not later or later[0].type == "step" or later[0].value == one.value:
            return one.value, False
        other = later[0]
        part = (time - one.time) / (other.time - one.time)
        return one.value + (other.value - one.value) * part, True


class _Values:
    """What a parameter's values need at a join, found before anything
    moves, then done"""

    def __init__(self, curve, before: _Part, after: _Part):
        p, n = before.end, after.start
        self.curve, self.after = curve, after
        # -- how the part before ends: the value reached, and by what: a line,
        # a step's ramp (since how long), or none
        own = [a for a in curve.at(p) if before.marker(a.marker)]
        ramp = ramp_through(curve.param, curve.project, p)
        self.line, self.ramp = False, None
        if own:
            self.reached = own[-1].value
        elif ramp:
            self.reached, self.ramp = ramp[2], p - max(ramp[1], before.start)
        else:
            self.reached, self.line = curve.state(curve.before(p), curve.at(p) + curve.after(p), p)
        # -- how the part after starts: with automations of its own there, or
        # the value there was
        # (the first of them; of several now on one marker, the last)
        own = {after.marker(a.marker): a for a in curve.at(n)}
        own.pop(None, None)
        self.own = next(iter(own.values()), None)
        earlier, later = curve.before(n) + curve.at(n), curve.after(n)
        self.value, self.on_a_line = curve.state(earlier, later, n)
        self.next = later[0] if later else None
        # (the first of all: at once there, no line leads to it)
        self.first = self.next is not None and not earlier
        ramp = ramp_through(curve.param, curve.project, n)
        self.rest = None
        if ramp:
            self.value, self.rest = ramp[2], ramp[0].time - n

    def _add(self, marker, value, kind, ramp):
        like = self.curve.autos[0]
        auto = Automation(marker, like.track, like.effect, like.parameter, value, kind)
        auto.ramp_duration, auto.side = ramp, "before" if ramp is not None else None
        auto.put()

    def _to_step(self, auto, ramp):
        """One of the part after, if it is in it"""
        marker = self.after.marker(auto.marker)
        for now in marker.automations if marker is not None else ():
            if now.parameter is self.curve.param and now.enabled:
                now.type, now.ramp_duration, now.side = "step", ramp, "before"

    @property
    def _goes_on(self) -> bool:
        """The line, or the value, goes on to the first one after"""
        return self.own is not None and self.own.type != "step" \
            and self.own.value == self.reached and self.ramp is None

    @property
    def _arrives(self) -> bool:
        return (self.line or self.ramp is not None) and not self._goes_on

    def end_before(self, join):
        if self._arrives:
            self._add(join.left(), self.reached, "envelope" if self.line else "step", self.ramp)

    def start_after(self, join):
        if self._goes_on:
            return
        if self.own is not None:
            if self.own.type != "step":
                self._to_step(self.own, FADE)
        elif self.value != self.reached or (self.on_a_line and not self._arrives):
            self._add(join.right(self.curve.param), self.value, "step", FADE)
        if self.rest is not None:
            self._to_step(self.next, self.rest)
        elif self.first and self.next.type != "step":
            self._to_step(self.next, 0.0)


def _put_values(plans, join, returns: bool) -> list:
    """All that ends at a join, then all that starts there (returns:
    something does), so that they share its markers.  Returns what to
    refresh"""
    for plan in plans:
        plan.end_before(join)
    for plan in plans if returns else ():
        plan.start_after(join)
    return [plan.curve.autos[0] for plan in plans]


def _put_stretches(project, parts, joins, spans) -> tuple:
    """Each stretch over what it covered of each part, in one piece over
    those that follow each other.  spans: (each, its start and its end as
    they were, the number of its start marker), bottom first.
    Returns (those not there any more, how many are in the copy too,
    the values to refresh)"""
    def in_part(first, last, part) -> bool:
        return first < part.end - NEAR and last > part.start + NEAR \
            and part.end > part.start + NEAR

    def pieces_of(first, last) -> list:
        """[the first part, the last part] of each piece"""
        found = []
        for k, part in enumerate(parts):
            if not in_part(first, last, part):
                continue
            if found and found[-1][1] == k - 1 and last >= parts[k - 1].end - NEAR \
                    and first <= part.start + NEAR:
                found[-1][1] = k
            else:
                found.append([k, k])
        return found
    placed = [(s, first, last, number, pieces_of(first, last)) for s, first, last, number in spans]

    def under(rank, k, ending=False) -> bool:
        """Whether another stretch starts with part k, from a later marker,
        slowly over what this one gives there"""
        return any(other is not placed[rank][0] and abs(first - parts[k].start) <= NEAR
                   and any(one == k for one, _ in found)
                   and (ending or number > placed[rank][3])
                   and comes_in_over(project, other, placed[rank][0])
                   for other, first, _, number, found in placed)

    def under_at_start(rank, k) -> bool:
        """The same for where this one starts, cut there; or for one above
        it which leaves its own marker there too (cut, or at the start of a
        copy, whose markers are one): it stays below that one"""
        return under(rank, k) or any(
            under(above, k) for above in range(rank + 1, len(placed))
            if (parts[k].copied or placed[above][1] < parts[k].start - NEAR)
            and any(one == k for one, _ in placed[above][4]))
    ranks, gone, copied, touched = {}, [], 0, []
    changes = []
    for rank, (stretch, first, last, _, found) in enumerate(placed):
        touched += stretch.all_values()
        if not found:
            gone.append(stretch)
            continue
        copied += len(found) > 1 and any(p.copied for one, other in found
                                         for p in parts[one:other + 1])
        mine = next(k for k, (one, other) in enumerate(found)
                    if not (one == other and parts[one].copied))
        for k, (one, other) in enumerate(found):
            entry, leave = stretch.entry, stretch.exit
            # (several markers may be one at the start of a copy)
            start = None if parts[one].copied and first <= parts[one].start + NEAR \
                else parts[one].marker(stretch.start)
            if start is None:
                start = joins[one - 1].edge(under_at_start(rank, one))
                if first < parts[one].start - NEAR:
                    entry = Ramp("outer", FADE)
            part = parts[other]
            end = None if stretch.end is None else part.marker(stretch.end)
            if last > part.end + NEAR or (end is None and stretch.end is not None):
                over = other + 1 < len(parts)
                end = joins[other].edge(under(rank, other + 1, True)) if over else None
                if last > part.end + NEAR and over:
                    leave = Ramp("inner", FADE)
            changes.append((stretch, k == mine, rank, start, end, entry, leave))
    for stretch, itself, rank, start, end, entry, leave in changes:
        if itself:
            stretch.start, stretch.end = start, end
        else:
            scene, values = stretch.scene, stretch.values
            stretch = Stretch(start, end, scene)
            for value in values:
                stretch.set_value(value.track, value.effect, value.parameter, value.value)
            project.stretches.append(stretch)
        stretch.entry, stretch.exit = (Ramp(r.side, r.duration) for r in (entry, leave))
        ranks[stretch] = rank
    for stretch in gone:
        project.remove_stretch(stretch)
    touched += keep_order(project, sorted(ranks, key=ranks.get))
    return gone, copied, touched


def _spans(project) -> list:
    return [(s, s.start.time, s.end_time, s.start.number) for s in stacked(project)]


def _sorted(curves):
    for curve in curves:
        curve.param.automations.sort(key=lambda a: (a.marker.time, a.marker.number))


def _all_params(project):
    return ((t, p) for t in project.all_tracks() for e in t.effects for p in e.parameters)


def cut(project, start: float, end: float, to_end: bool) -> tuple:
    """A passage taken out: the markers inside it gone, those from its end
    on earlier.  to_end: nothing plays after it.  A marker is at the join
    then, one named "Cut" if there was none at either end (none is needed at
    the end of the project).

    Returns (how many markers, how many stretches went with it, what to
    refresh)"""
    before = {m: m for m in project.markers if m.time <= start + NEAR or m.number == 0}
    after = {m: m for m in project.markers if m.time >= end - NEAR and m not in before}
    inside = [m for m in project.markers if m not in before and m not in after]
    parts = [_Part(float("-inf"), start, before), _Part(end, float("inf"), after)]
    join = _Join(project, start, [m for m in before if m.time >= start - NEAR],
                 [m for m in after if m.time <= end + NEAR], "Cut")
    # (one with nothing inside: a line, or a ramp, goes on across the join)
    curves = [_Curve(p, project) for _, p in _all_params(project)]
    curves = [c for c in curves if any(start + NEAR < a.time < end - NEAR for a in c.autos)]
    plans = [_Values(c, *parts) for c in curves]
    spans = [(s, first, end if to_end and s.end is None and first >= start - NEAR else last,
              number) for s, first, last, number in _spans(project)]

    touched = []
    for marker in inside:
        touched += marker.automations
        for auto in list(marker.automations):
            auto.remove()
    for marker in after:
        touched += marker.automations
        marker.time = start if marker.time <= end + NEAR else marker.time - (end - start)
    for marker in inside:
        project.markers.remove(marker)
    project._renumber_markers()
    touched += _put_values(plans, join, not to_end)
    if not to_end and not join.lefts and not join.rights:
        join.right()
    gone, _, values = _put_stretches(project, parts, [join], spans)
    there = (join.lefts + join.rights)[-1:]
    for which in ("start", "end"):
        if getattr(project.export, which) in inside:
            setattr(project.export, which, there[0] if there else None)
    _sorted(curves)
    project.dirty = True
    return len(inside), len(gone), touched + values


def copy(project, start: float, end: float, target: float, name: str, resolve,
         at_the_end: bool = False) -> tuple:
    """A passage played again at a time: the markers from there on later,
    those of the passage copied with what they automate.  The tracks'
    pieces are copied already.  at_the_end: nothing plays from target on.

    Returns (the marker where the copy starts, how many others were copied,
    how many stretches, what to refresh)"""
    length = end - start
    pieced = {t.track_id for t in project.tracks if pieces.is_pieced(t)}
    linked = {m.param: g for g in project.links for m in g.members}

    def near_copy(track, param) -> bool:
        if track.output_id not in pieced or any(a.type != "step" for a in param.automations):
            return True
        first, last = pieces.span(track, resolve)
        return last > target - NEAR and first < target + length + NEAR
    # (not a piece heard nowhere near the copy, unless a line moves it, or it
    # is linked with one that is)
    near = [p for t, p in _all_params(project) if p.automations
            and (any(near_copy(m.track, m.param) for m in linked[p].members) if p in linked
                 else near_copy(t, p))]

    later = {m: m for m in project.markers if m.time >= target - NEAR and m.number}
    before = {m: m for m in project.markers if m not in later}
    starting = [m for m in project.markers if abs(m.time - start) <= NEAR]
    inside = [m for m in project.markers if start + NEAR < m.time < end - NEAR and m.number]
    alone = at_the_end and not later
    copies = {}
    parts = [_Part(float("-inf"), target, before), _Part(start, end, copies)]
    parts[1].copied = True
    if not alone:
        parts.append(_Part(target, float("inf"), later))
    top = Marker(0, f"{name} copy", target)
    copies.update((m, top) for m in starting)
    copies.update((m, Marker(0, f"{m.name} copy", target + m.time - start)) for m in inside)
    curves = [_Curve(p, project) for p in near if any(a.enabled for a in p.automations)]
    plans = [[_Values(c, one, other) for c in curves] for one, other in
             zip(parts, parts[1:] or [])]
    if alone:
        plans.append([_Values(c, parts[1], _Part(target, float("inf"), {})) for c in curves])
    spans = _spans(project)

    joins = [_Join(project, target, [m for m in before if m.time >= target - NEAR], [top], "Join"),
             _Join(project, target + length, [],
                   [m for m in later if m.time <= target + NEAR], "Join")]
    touched = []
    for marker in later:
        marker.time += length
        touched += marker.automations
    # (each after those there already)
    for marker in dict.fromkeys([top, *copies.values()]):
        marker.number = len(project.markers)
        project.markers.append(marker)
        project._renumber_markers()
    for marker, new in copies.items():
        for auto in list(marker.automations):
            if auto.parameter not in near:
                continue
            there = next((a for a in new.automations if a.parameter is auto.parameter), None)
            if there is not None and (auto.enabled or not there.enabled):
                there.remove()
            elif there is not None:
                continue
            twin = Automation(new, auto.track, auto.effect, auto.parameter, auto.value, auto.type)
            twin.enabled, twin.ramp_duration, twin.side = auto.enabled, auto.ramp_duration, auto.side
            new.automations.append(twin)
            auto.parameter.automations.append(twin)
            touched.append(twin)
    for join, values in zip(joins, plans):
        touched += _put_values(values, join, join is joins[0] or not alone)
    _, copied, values = _put_stretches(project, parts, joins, spans)
    _sorted([_Curve(p, project) for p in near])
    project.dirty = True
    return top, len(inside), copied, touched + values
