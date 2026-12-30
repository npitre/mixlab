# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Linked parameters: groups of parameters that move together

Every member of a group is equal: editing or automating any of them
changes them all.  Each member shows the group's value through its own
formula, y = a * g + b (the same value, an offset, a mirror...): a member
and another are related by a linear formula, so any member can stand for
the group.

How: each member keeps its own values, as any parameter (base value,
marker automations, stretch and scene values).  A change to a parameter
always ends with ParameterService.refresh() (it must, to be heard);
there, the member whose values changed since the group was last in step
is copied to the others, through their formulas.  So whatever made the
change (a key, a screen, a scene, remote control), the group follows,
and a member leaving the group simply keeps its values.

Groups never merge: a parameter in a group can only be linked to one in
no group (or to its own group's).  Merging would tie together
parameters not chosen, and drop one group's values beyond recovery.
"""

from typing import Callable, List, Optional, Tuple


class LinkMember:
    """A parameter in a group: its value is a * g + b, g the group's"""

    def __init__(self, track, effect, param, a: float = 1.0, b: float = 0.0):
        self.track = track
        self.effect = effect
        self.param = param
        self.a = a
        self.b = b
        # Its values when the group was last in step (see signature)
        self.seen = None
        # The member for the other side of its join (pieces.note_joins)
        self.pair = None

    @property
    def parameter(self):
        """(as an automation or a stretch's value names it)"""
        return self.param

    def to_group(self, value: float) -> float:
        return (value - self.b) / self.a

    def from_group(self, g: float) -> float:
        return self.a * g + self.b


class LinkGroup:
    def __init__(self, members: Optional[List[LinkMember]] = None):
        self.members: List[LinkMember] = members or []

    def member(self, param) -> Optional[LinkMember]:
        return next((m for m in self.members if m.param is param), None)

    def others(self, param) -> List[LinkMember]:
        return [m for m in self.members if m.param is not param]


# -- formulas ----------------------------------------------------------------

def param_range(effect, param) -> Tuple[Optional[float], Optional[float]]:
    from .effects import effect_info
    info = effect_info(effect.effect_id)
    p = info.param(param.name) if info else None
    return (p.min, p.max) if p else (None, None)


def clamp(effect, param, value: float) -> float:
    lo, hi = param_range(effect, param)
    if lo is not None:
        value = max(lo, value)
    if hi is not None:
        value = min(hi, value)
    return value


def convert(source: LinkMember, target: LinkMember, value: float) -> float:
    """A source member's value as the target member's, kept in its range
    when the formula would take it out (a value set outside its declared
    range is taken as it is: plugins' ranges are hints, and SC4's
    threshold, said to stop at -30 dB, works below)"""
    converted = target.from_group(source.to_group(value))
    if clamp(source.effect, source.param, value) != value:
        return converted
    return clamp(target.effect, target.param, converted)


def describe_formula(a: float, b: float) -> str:
    """y = a x + b in words, x the other parameter's value"""
    if a == 1 and b == 0:
        return "same"
    if a == 1:
        return f"offset {b:+g}"
    if a == -1:
        return f"mirrored around {b / 2:g}"
    return f"{a:g} × the other {b:+g}" if b else f"{a:g} × the other"


# -- the values of a member --------------------------------------------------

def signature(project, member: LinkMember):
    """Everything that sets a member's value, comparable (its own values,
    not converted: a value its range clamps stays as it is)"""
    p = member.param
    autos = tuple((id(a.marker), round(a.value, 9), a.type, a.ramp_duration, a.side, a.enabled)
                  for a in p.automations)
    layers = []
    for owner in list(project.stretches) + list(project.scenes):
        v = owner.own_value(p)
        if v is not None:
            layers.append((id(owner), round(v.value, 9)))
    return (round(p._base_value, 9), autos, tuple(layers))


def copy_values(project, source: LinkMember, target: LinkMember):
    """Give target the source's values, converted"""
    from .project import Automation
    sp, tp = source.param, target.param
    tp._base_value = convert(source, target, sp._base_value)
    for auto in list(tp.automations):
        auto.remove()
    for a in sp.automations:
        b = Automation(a.marker, target.track, target.effect, tp, convert(source, target, a.value),
                       type=a.type)
        b.enabled, b.ramp_duration, b.side = a.enabled, a.ramp_duration, a.side
        a.marker.automations.append(b)
        tp.automations.append(b)
    tp.automations.sort(key=lambda x: x.marker.time)
    for owner in list(project.stretches) + list(project.scenes):
        v = owner.own_value(sp)
        if v is not None:
            owner.set_value(target.track, target.effect, tp, convert(source, target, v.value))
        else:
            owner.remove_value(tp)


def derived(project, source: LinkMember, target: LinkMember) -> bool:
    """Whether target's values are exactly source's through their
    formulas (copy_values would change nothing); not when a range clamped
    one of them (then neither gives back the other)"""
    p, q = source.param, target.param
    if abs(convert(source, target, p._base_value) - q._base_value) > 1e-6:
        return False
    pa = [(id(x.marker), round(convert(source, target, x.value), 6), x.type, x.ramp_duration,
           x.side, x.enabled) for x in p.automations]
    qa = [(id(x.marker), round(x.value, 6), x.type, x.ramp_duration, x.side, x.enabled)
          for x in q.automations]
    if pa != qa:
        return False
    for owner in list(project.stretches) + list(project.scenes):
        v, w = owner.own_value(p), owner.own_value(q)
        if (v is None) != (w is None):
            return False
        if v is not None and abs(convert(source, target, v.value) - w.value) > 1e-6:
            return False
    return True


def counts(project, param) -> Tuple[int, int]:
    """(marker automations, stretch and scene values) of a parameter"""
    layers = sum(1 for o in list(project.stretches) + list(project.scenes)
                 if o.own_value(param) is not None)
    return len(param.automations), layers


# -- the project's groups ----------------------------------------------------

def prune(project):
    """Drop members whose effect or track is gone, and groups left alone"""
    tracks = project.all_tracks()
    for group in list(project.links):
        group.members = [m for m in group.members
                         if m.track in tracks and m.effect in m.track.effects
                         and m.param in m.effect.parameters]
        if len(group.members) < 2:
            project.links.remove(group)


def group_of(project, param) -> Optional[LinkGroup]:
    return next((g for g in project.links if g.member(param)), None)


def mark_in_step(project, group: LinkGroup):
    for m in group.members:
        m.seen = signature(project, m)


def sync(project, param, push: Callable) -> List[LinkMember]:
    """After a change to param (ParameterService.refresh): if it is in a
    group, copy the member that changed to the others and push them
    (push(track, effect, param): rebuild and send); returns them"""
    prune(project)
    group = group_of(project, param)
    if group is None:
        return []
    changed = [m for m in group.members if signature(project, m) != m.seen]
    if not changed:
        return []
    # (several changed at once: the one refreshed wins, else the first)
    source = group.member(param) if group.member(param) in changed else changed[0]
    others = group.others(source.param)
    for m in others:
        copy_values(project, source, m)
    mark_in_step(project, group)
    for m in others:
        push(m.track, m.effect, m.param)
    return others


def sync_all(project):
    """Bring every group in step (after changes not refreshed one by one:
    remote control's scripts); the caller rebuilds and sends"""
    from .fades import LENGTH, is_fade
    from .pieces import keep_cut
    # (the pieces' fades first: their times follow their lengths, those
    # changed, then those linked with them; as refresh does)
    for track in project.file_tracks:
        for effect in track.effects:
            if is_fade(effect.effect_id):
                keep_cut(project, track, effect)
    # (the times, then the lengths: a time given with a new length has it
    # counted in)
    for group in sorted(project.links, key=lambda g: g.members[0].param.name == LENGTH):
        length = group.members[0].param.name == LENGTH
        sync(project, group.members[0].param,
             lambda track, effect, param: keep_cut(project, track, effect) if length else None)


def all_in_step(project):
    """After a change made to every member of each group alike, each from
    its own values (the show cut or copied: passages.py): they are
    in step as they are.  Copied from one of them, a member kept at the end
    of its range would give the others its own values, or be given other
    ones than were heard.  Not the fades', which follow their times."""
    from .fades import is_fade
    prune(project)
    for group in project.links:
        if not is_fade(group.members[0].effect.effect_id):
            mark_in_step(project, group)


def automatable(effect, param) -> bool:
    """Whether a parameter follows automation: not the limiter's settings, a
    fade's, or how far ahead an envelope send moves (services.py)"""
    from .services import cannot_automate
    return cannot_automate(effect, param) is None


def link(project, here: Tuple, there: Tuple, a: float, b: float, keep_here: bool) -> LinkGroup:
    """Link parameter `there` to `here` (each (track, effect, param)):
    there's value = a * here's + b.  keep_here: the values kept are
    here's (else there's, and so its group's).  ValueError if both are
    in groups (never merged), if only one can be automated (it would give
    the other its automation), or a == 0."""
    if a == 0:
        raise ValueError("The formula must not be constant (a = 0)")
    if automatable(*here[1:]) != automatable(*there[1:]):
        fixed = there if automatable(*here[1:]) else here
        raise ValueError(f"{fixed[1].name} {fixed[2].name} can't be automated: it can't be linked "
                         "to what can")
    prune(project)
    gh, gt = group_of(project, here[2]), group_of(project, there[2])
    if gh is not None and gh is gt:
        raise ValueError("They are linked already")
    if gh is not None and gt is not None:
        raise ValueError("Both are linked to others already: unlink one first")
    if gh is None and gt is None:
        mh = LinkMember(*here)
        mt = LinkMember(*there, a=a, b=b)
        group = LinkGroup([mh, mt])
        project.links.append(group)
    elif gh is not None:
        group, mh = gh, gh.member(here[2])
        # there = a * (ah g + bh) + b
        mt = LinkMember(*there, a=a * mh.a, b=a * mh.b + b)
        group.members.append(mt)
    else:
        group, mt = gt, gt.member(there[2])
        # here = (there - b) / a = (at g + bt - b) / a
        mh = LinkMember(*here, a=mt.a / a, b=(mt.b - b) / a)
        group.members.append(mh)
    source = mh if keep_here else mt
    for m in group.others(source.param):
        copy_values(project, source, m)
    mark_in_step(project, group)
    project.dirty = True
    _note_joins(project, here[2])
    return group


def _note_joins(project, param):
    """A fade's time linked, or unlinked, by itself: which sides of a join
    are linked now"""
    from .fades import TIME
    if param.name in TIME.values():
        from .pieces import note_joins
        note_joins(project)


def relate(project, here, there, a: float, b: float):
    """How two parameters of a group are related, changed: there's value =
    a * here's + b; here and the others keep their values"""
    if a == 0:
        raise ValueError("The formula must not be constant (a = 0)")
    group = group_of(project, here)
    mh, mt = group.member(here), group.member(there)
    mt.a, mt.b = a * mh.a, a * mh.b + b
    copy_values(project, mh, mt)
    mark_in_step(project, group)
    project.dirty = True


def unlink(project, param) -> Optional[LinkGroup]:
    """Take a parameter out of its group (it keeps its values); returns
    the group it was in"""
    group = take_out(project, param)
    if group is not None:
        _note_joins(project, param)
    return group


def take_out(project, param) -> Optional[LinkGroup]:
    """The same, for a fade no longer where it was: the other side of its
    join is to leave too (pieces.unlink_moved)"""
    group = group_of(project, param)
    if group is None:
        return None
    group.members = group.others(param)
    if len(group.members) < 2:
        project.links.remove(group)
    project.dirty = True
    return group


def pairs(here_track, there_track):
    """The parameters two tracks have in common to link: effects of the
    same kind, in order (the first of a kind with the first...), but the
    amplitude (what tells one from the other) and the mix's limiter"""
    skip = ('amplitude', 'limiter')
    result, unmatched = [], []
    seen = {}
    for effect in here_track.effects:
        if effect.effect_id in skip:
            continue
        k = seen.get(effect.effect_id, 0)
        seen[effect.effect_id] = k + 1
        same = [e for e in there_track.effects if e.effect_id == effect.effect_id]
        if k >= len(same):
            unmatched.append(effect)
            continue
        for p in effect.parameters:
            q = same[k].get_parameter(p.name)
            if q is not None:
                result.append(((here_track, effect, p), (there_track, same[k], q)))
    return result, unmatched


# -- saving ------------------------------------------------------------------

def followers(project) -> frozenset:
    """The parameters whose values the file leaves out: the members but
    the first of each group whose values are the first's through their
    formulas (given them again by from_data).  A member a range clamped
    (its values are not the first's converted, nor the first's its own)
    keeps its own values in the file: marked "own"."""
    prune(project)
    return frozenset(m.param for g in project.links for m in g.members[1:]
                     if derived(project, g.members[0], m))


def to_data(project) -> list:
    from .envelope_sends import to_dict
    prune(project)
    data = []
    skipped = followers(project)
    for group in project.links:
        members = []
        for k, m in enumerate(group.members):
            entry = to_dict(m)
            if (m.a, m.b) != (1.0, 0.0):
                entry['a'], entry['b'] = m.a, m.b
            if k > 0 and m.param not in skipped:
                entry['own'] = True
            members.append(entry)
        data.append({'members': members})
    return data


def from_data(project, data):
    """Load the groups (after the tracks and every value), giving the
    members their first one's values; unknown parameters are skipped"""
    from .envelope_sends import from_dict
    project.links = []
    for entry in data or []:
        members, own = [], set()
        for md in (entry or {}).get('members') or []:
            found = from_dict(project, md)
            if found is None or any(m.param is found.param for m in members):
                continue
            members.append(LinkMember(*found, float(md.get('a', 1.0)), float(md.get('b', 0.0))))
            if md.get('own'):
                own.add(found.param)
        if len(members) >= 2 and all(m.a != 0 for m in members):
            group = LinkGroup(members)
            project.links.append(group)
            # (the file holds the first member's values, and those of
            # members marked own: see followers)
            for m in members[1:]:
                if m.param not in own:
                    copy_values(project, members[0], m)
            mark_in_step(project, group)
    from .pieces import note_joins
    note_joins(project)
