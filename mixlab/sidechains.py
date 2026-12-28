# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sends to sidechain inputs: a plugin (a compressor, a gate, a dynamic EQ)
that acts on one sound while it listens to another
(docs/technical/ENVELOPE_SEND_DESIGN.md, Sidechains)

Such a send is a send as any other, which goes to an effect instead of a
bus: Effect.moves is then (that effect, None).  Its rules are those of the
envelope sends (envelope_sends.refusal)."""

from typing import List, Optional, Tuple

from . import envelope_sends
from .envelope_sends import Moved


def has_input(effect) -> bool:
    """Whether an effect has a sidechain input"""
    from .effects import effect_info
    info = effect_info(effect.effect_id)
    return info is not None and info.sidechain > 0


def target(project, effect) -> Optional[Moved]:
    """The effect whose sidechain input a send goes to, None for none (or
    for one that is gone)"""
    if not effect.is_send or effect.moves is None:
        return None
    to = effect.moves[0]
    track = project.track_of(to)
    return Moved(track, to, None) if track is not None else None


def refusal(project, track, dest) -> str:
    """Why a send of track cannot go to an effect of dest ("": it can)"""
    return envelope_sends.refusal(project, track, dest, "feed")


def inputs_for(project, track) -> List[Moved]:
    """The effects a send of track may go to: those with a sidechain input,
    where that makes no loop"""
    return [Moved(t, e, None) for t in project.all_tracks()
            if any(has_input(e) for e in t.effects) and not refusal(project, track, t)
            for e in t.effects if has_input(e)]


def set_target(project, track, effect, what: Moved):
    """Make a send of track go to an effect's sidechain input.  ValueError if
    that would make a loop, or if it has none."""
    why = refusal(project, track, what.track) or (
        "" if has_input(what.effect) else f"{what.effect.name} has no sidechain input")
    if why:
        raise ValueError(f"{track.name} can't send there: {why}")
    effect.target_id, effect.moves = None, (what.effect, None)
    project.dirty = True


def name(what: Moved) -> str:
    """"Music, Compressor" (its number when there are several alike)"""
    inst = what.track.instance_of(what.effect)
    return f"{what.track.name}, {what.effect.name}" + (f" {inst + 1}" if inst is not None else "")


def destination(project, effect) -> Optional[str]:
    """Where a send goes: a bus's name, or an effect's; None for nowhere"""
    bus = project.send_target(effect)
    if bus is not None:
        return bus.name
    what = target(project, effect)
    return name(what) if what is not None else None


def sources(project, effect) -> List[Tuple[object, object]]:
    """The sends to an effect's sidechain input: (track, send)"""
    return [(t, e) for t in project.all_tracks() for e in t.effects
            if e.is_send and e.moves is not None and e.moves[0] is effect]


def heard_line(project, effect) -> str:
    """What an effect's sidechain input gets, "" if it has none"""
    if not has_input(effect):
        return ""
    by = [t.name + ("" if e.enabled else " (bypassed)") for t, e in sources(project, effect)]
    return "Sidechain input: " + (f"from {', '.join(by)}" if by else
                                  "nothing (a send of another track can go to it)")
