# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Envelope sends: effects that move a parameter elsewhere with the loudness
of the sound (docs/technical/ENVELOPE_SEND_DESIGN.md)

What one moves is its target (Effect.moves: an effect and its parameter,
the track found from the effect, which may go from one to another as pieces
are made), and with it the parameters linked to that one, but those left out
(Effect.not_moved).  A target may name what is gone: it is then none
(target()).
"""

import math
from typing import Dict, List, NamedTuple, Optional, Tuple

KIND = "envelope-send"
DEPTH, AHEAD, FOLLOWS = "depth", "ahead-ms", "follows"
# (what only the loudness needs: following the wave, they do nothing)
LOUDNESS_ONLY = ("low-db", "attack-ms", "hold-ms", "release-ms")

OCTAVES = "octaves"
SENDS_TO = "Send to "           # (a send's own name, then where it goes)


class Moved(NamedTuple):
    """A parameter moved, or that would be"""
    track: object
    effect: object
    param: object


class Plan(NamedTuple):
    """What an envelope send moves (each with its factor: see factor_for),
    its target first, and what linked to it stays still, with why"""
    moved: List[Tuple[Moved, float]]
    still: List[Tuple[Moved, str]]


class Mover(NamedTuple):
    """An envelope send that moves a parameter, and how (as specs gives it
    to the engine): by `per` times its movement, added or (ratio) in
    octaves, kept from lo to hi; of those with the same `together` (not 0),
    the largest"""
    track: object
    effect: object
    per: float
    ratio: bool
    lo: float
    hi: float
    together: int


NOTHING = Plan([], [])


# -- the target --------------------------------------------------------------

def target(project, effect) -> Optional[Moved]:
    """What an envelope send moves, None for nothing (or for what is gone)"""
    return _find(project, *effect.moves) if effect.moves is not None else None


def _find(project, effect, param) -> Optional[Moved]:
    if param is None:
        return None             # (a send to a sidechain input: sidechains.py)
    track = project.track_of(effect)
    if track is None or not any(p is param for p in effect.parameters):
        return None
    return Moved(track, effect, param)


def sends(project):
    """(track, effect) of every envelope send that has a target"""
    return [(t, e) for t in project.all_tracks() for e in t.effects
            if e.effect_id == KIND and e.moves is not None]


def _info(effect, param):
    from .effects import effect_info
    info = effect_info(effect.effect_id)
    return info.param(param.name) if info else None


def fixed(effect, param) -> str:
    """Why a parameter cannot be moved, wherever the movement comes from
    ("": it can)"""
    from .fades import is_fade
    if is_fade(effect.effect_id) or effect.effect_id == "limiter":
        return "its settings can't be automated"
    if effect.effect_id == KIND and param.name == AHEAD:
        return "it can't be automated"
    if param is effect.on_parameter:
        return "it is a switch"
    info = _info(effect, param)
    if info is not None and info.kind != "continuous":
        return {"toggle": "it is a switch", "choice": "it is a choice"}.get(
            info.kind, "it is a whole number")
    return ""


def refusal(project, track, dest, verb: str = "move") -> str:
    """Why an envelope send of track cannot move anything of dest ("": it
    can); or a send feed something there (`verb`: sidechains.py)"""
    if track.is_mix:
        return f"the master mix comes after everything it could {verb}"
    if project.mix_fed(track):
        return f"{track.name} gets the master mix, which comes after everything it could {verb}"
    if dest is track:
        # (an envelope send may move what is after it: see behind)
        return f"{track.name} would {verb} itself" if verb == "feed" else ""
    if project.feeds(dest, track):
        return f"{dest.name} feeds {track.name}: it would {verb} itself"
    return ""


def behind(track, effect, what: Moved, at: Optional[int] = None) -> str:
    """Why an envelope send of track cannot move an effect of its own chain:
    only those after it, whose sound it does not hear ("": it can).  at: the
    place it is to be put at, when it is not there yet"""
    if what.track is not track:
        return ""
    index = {id(e): i for i, e in enumerate(track.effects)}
    to = index.get(id(what.effect), -1)
    mine = index.get(id(effect))
    after = to >= at if mine is None and at is not None else mine is not None and to > mine
    return "" if after else "it comes before this effect: it would move itself"


def own_twins(effects, copies):
    """Effects of a chain copied to another: what an envelope send among
    them moves there is the copy, in its own chain"""
    twins = {id(e): c for e, c in zip(effects, copies)}

    def twin(effect, param):
        copy = twins.get(id(effect))
        at = next((i for i, p in enumerate(effect.parameters) if p is param), None)
        return (copy, copy.parameters[at]) if copy is not None and at is not None else None
    for effect, copy in zip(effects, copies):
        if effect.effect_id != KIND or effect.moves is None:
            continue
        to = twin(*effect.moves)
        if to is not None:
            copy.moves, copy.depth_unit = to, effect.depth_unit
        if copy.moves is not None:
            copy.not_moved = [twin(*pair) or pair for pair in effect.not_moved]


def set_target(project, track, effect, what: Optional[Moved], at: Optional[int] = None):
    """Make an envelope send of track move a parameter (None: nothing).
    ValueError if it cannot be moved.  Its Depth is back to 0, and no more
    automated, if it was in another unit (that of the last one moved, gone
    since or not).  at: see behind."""
    if what is not None:
        why = fixed(what.effect, what.param) or refusal(project, track, what.track) \
            or behind(track, effect, what, at)
        if why:
            raise ValueError(f"{name(what)} can't be moved: {why}")
    effect.moves = (what.effect, what.param) if what is not None else None
    effect.not_moved = []
    depth = effect.get_parameter(DEPTH)
    had = effect.depth_unit
    if what is not None:
        effect.depth_unit = (unit(effect),)
    if what is not None and depth is not None and had is not None and had != effect.depth_unit:
        depth._base_value = 0.0
        for auto in list(depth.automations):
            auto.remove()
        for owner in project.scenes + project.stretches:
            owner.remove_value(depth)
        for stretch in list(project.stretches):
            if not stretch.values and stretch.scene is None:
                project.remove_stretch(stretch)
        from .services import rebuild_parameter_envelope
        rebuild_parameter_envelope(depth, project)
    project.dirty = True


def name(what: Moved, track: bool = True) -> str:
    """"Music, Volume/Gain", "Guitar, Lowpass filter 2 cutoff-freq" (an
    effect of one parameter: its name says what it is)"""
    inst = what.track.instance_of(what.effect)
    text = what.effect.name + (f" {inst + 1}" if inst is not None else "")
    if len(what.effect.engine_parameters) > 1:
        text += f" {what.param.name}"
    return f"{what.track.name}, {text}" if track else text


def titled(project, effect) -> str:
    """An effect's name in a list: an envelope send's says what it moves, a
    send's not where it no longer goes"""
    from .sidechains import destination
    if effect.is_send and effect.name.startswith(SENDS_TO) \
            and destination(project, effect) is None:
        return "Send: goes nowhere"
    if effect.effect_id != KIND:
        return effect.name
    return f"{effect.name}: {moves_text(project, effect) or 'moves nothing yet'}"


def moves_text(project, effect) -> str:
    """What an envelope send moves, "" for nothing; and that it does not
    while it is not before it in their chain"""
    what = target(project, effect)
    if what is None:
        return ""
    track = project.track_of(effect)
    still = behind(track, effect, what) if track is not None else ""
    return name(what) + (" (not moved: this effect must be before it)" if still else "")


def follows_wave(effect) -> bool:
    """Whether an envelope send follows the wave itself of the sound, not
    its loudness"""
    param = effect.get_parameter(FOLLOWS) if effect.effect_id == KIND else None
    return param is not None and param._base_value >= 0.5


# -- the unit of its Depth ---------------------------------------------------

def _unit(info) -> Tuple[Optional[str], float, bool]:
    """How a parameter is moved: the unit of the Depth, what one of it adds
    to the value, whether by ratio (then in octaves)"""
    if info is None:
        return None, 1.0, False
    if info.in_db:              # (a factor, shown in dB)
        return "dB", math.log2(10) / 20, True
    if info.in_percent:
        return "%", 0.01, False
    if info.logarithmic:
        return OCTAVES, 1.0, True
    return info.unit, 1.0, False


def unit(effect) -> Optional[str]:
    """The unit of an envelope send's Depth: its target's (octaves for a
    frequency)"""
    return _unit(_info(*effect.moves))[0] if effect.moves is not None else None


def depth_info(effect, info):
    """The description of an envelope send's Depth (info: the engine's),
    given what it moves"""
    from dataclasses import replace
    if effect.moves is None:
        return replace(info, step=1.0)
    moved = _info(*effect.moves)
    text, per, ratio = _unit(moved)
    if ratio:
        span, step = (60.0, 0.5) if text == "dB" else (10.0, 0.1)
    elif moved is None or moved.min is None or moved.max is None:
        return replace(info, unit=text, step=1.0)
    else:
        span = (moved.max - moved.min) / per
        step = 0.5 if text == "dB" else float(f"{span / 100:.1g}")
    return replace(info, unit=text, min=-span, max=span, step=step)


# -- what each moves ---------------------------------------------------------

def plans(project) -> Dict[int, Plan]:
    """What every envelope send moves, by the effect's id().  Of the
    parameters linked to a target, those that would make a loop stay still:
    looked at one after the other, in the project's order, each with those
    moved before it."""
    from .links import group_of
    out = {}
    also: Dict[int, list] = {}
    for track, effect in sends(project):
        what = target(project, effect)
        if what is None or fixed(what.effect, what.param) or refusal(project, track, what.track) \
                or behind(track, effect, what):
            out[id(effect)] = NOTHING
            continue
        plan = Plan([(what, 1.0)], [])
        group = group_of(project, what.param)
        me = group.member(what.param) if group is not None else None
        ratio = _unit(_info(what.effect, what.param))[2]
        for m in group.others(what.param) if group is not None else ():
            if project.track_of(m.effect) is not m.track:
                continue
            other = Moved(m.track, m.effect, m.param)
            if any(p is m.param for _, p in effect.not_moved):
                plan.still.append((other, ""))
                continue
            why = fixed(m.effect, m.param)
            if not why and (behind(track, effect, other) if m.track is track
                            else project.feeds(m.track, track, also)):
                why = "it would move itself"
            if not why and ratio and not (_unit(_info(m.effect, m.param))[2]
                                          and math.isclose(m.b * me.a, me.b * m.a, abs_tol=1e-9)):
                # (by ratio, the same one for all: only what is a multiple of
                # the target stays in step)
                why = "it is not a plain multiple of the target, which moves by ratio"
            if why:
                plan.still.append((other, why))
                continue
            if m.track is not track:
                also.setdefault(id(track), []).append(m.track)
            plan.moved.append((other, 1.0 if ratio else m.a / me.a))
        out[id(effect)] = plan
    return out


def _together(project, effect) -> int:
    """The envelope sends of a track's pieces that move one parameter are
    one, cut as the track is: a number they share, 0 for any other.  (The
    first of each piece's to that parameter, the second of each...)"""
    from .project import uid_of
    track = project.track_of(effect)
    owner = project.folded_into(track) if track is not None else None
    if owner is None or not owner.pieced:
        return 0
    same = [e for e in track.effects if e.effect_id == KIND and e.moves is not None
            and e.moves[1] is effect.moves[1]]
    return (uid_of(owner) << 8) + 1 + next(i for i, e in enumerate(same) if e is effect)


def _moves(project, track, effect, plan: Plan) -> List[Tuple[Moved, Mover]]:
    """What an envelope send (of track) moves, and how"""
    if not plan.moved:
        return []
    together = _together(project, effect)
    first = plan.moved[0][0]
    _, per, ratio = _unit(_info(first.effect, first.param))
    out = []
    for what, factor in plan.moved:
        info = _info(what.effect, what.param)
        if info is None:
            continue            # (its plugin is not installed)
        lo = -math.inf if info.min is None else float(info.min)
        hi = math.inf if info.max is None else float(info.max)
        if what.effect.effect_id == "time-delay":
            # (under 0 the mix makes up for it: each change would be a jump)
            lo = max(lo, 0.0)
        out.append((what, Mover(track, effect, float(per * factor), ratio, lo, hi, together)))
    return out


def specs(project, effect, plan: Plan) -> list:
    """What an envelope send moves as the engine takes it ("moves": see
    docs/technical/ENGINE_INTERFACE.md)"""
    from .project import uid_of
    # (a copy of the project made to measure it: movements.py)
    meter = getattr(effect, 'meter', None)
    return [(uid_of(what.effect), what.effect.engine_parameters.index(what.param),
             m.per, m.ratio, m.lo, m.hi, m.together)
            for what, m in _moves(project, None, effect, plan)] + ([meter] if meter else [])


def leave_out(project, effect, what: Moved, out: bool):
    """Leave a parameter linked to the target still, or move it again"""
    effect.not_moved = [(e, p) for e, p in effect.not_moved if p is not what.param]
    if out:
        effect.not_moved.append((what.effect, what.param))
    project.dirty = True


def movers(project) -> Dict[int, List[Mover]]:
    """What moves each parameter, by its id(): the envelope sends"""
    out: Dict[int, List[Mover]] = {}
    if not sends(project):
        return out
    by_id = plans(project)
    for track, effect in sends(project):
        for what, mover in _moves(project, track, effect, by_id[id(effect)]):
            out.setdefault(id(what.param), []).append(mover)
    return out


def moved_value(by: List[Tuple[Mover, float]], value: float) -> float:
    """What a parameter's own value becomes, given its movers and how much
    each moves now, in its Depth's unit (as the engine: effects/mod.rs,
    Moved::value)"""
    if not by or not by[0][0].lo <= value <= by[0][0].hi:
        return value
    total, largest = 0.0, {}
    for mover, movement in by:
        movement *= mover.per
        if not mover.together:
            total += movement
        elif abs(movement) > abs(largest.get(mover.together, 0.0)):
            largest[mover.together] = movement
    total += sum(largest.values())
    if total == 0.0:
        return value
    moved = value * 2.0 ** total if by[0][0].ratio else value + total
    return min(max(moved, by[0][0].lo), by[0][0].hi)


def movers_text(moving: Dict[int, List[Mover]], param, track=None) -> str:
    """"moved by Vocal Lead" (by "Envelope send" from the track it is in),
    "" if nothing moves it"""
    by = list(dict.fromkeys(m.effect.name if m.track is track else m.track.name
                            for m in moving.get(id(param), ())))
    return f"moved by {', '.join(by)}" if by else ""


# -- the file ----------------------------------------------------------------

def to_dict(what: Moved) -> dict:
    """An effect, and a parameter of it if there is one, as a file names it"""
    data = {'track_id': what.track.track_id, 'effect_id': what.effect.effect_id}
    inst = what.track.instance_of(what.effect)
    if inst is not None:
        data['instance'] = inst
    if what.param is not None:
        data['param'] = what.param.name
    return data


def to_data(project, tracks_data: list):
    """Add what each envelope send moves, and the sidechain input each send
    goes to, to the tracks' data (all the tracks', in their order)"""
    from . import sidechains
    for track, data in zip(project.all_tracks(), tracks_data):
        for effect, entry in zip(track.effects, data.get('effects') or []):
            side = sidechains.target(project, effect)
            if side is not None:
                entry['sidechain'] = to_dict(side)
            what = target(project, effect)
            if what is None:
                continue
            entry['target'] = to_dict(what)
            left = [_find(project, *pair) for pair in effect.not_moved]
            left = [to_dict(m) for m in left if m is not None]
            if left:
                entry['not_moved'] = left


def _from_dict(project, data, param: bool = True) -> Optional[Moved]:
    """What a file names, None if it is not there (param: with a parameter,
    else the effect alone)"""
    from .project import parameter_name
    if not isinstance(data, dict):
        return None
    track = project.get_track_by_id(data.get('track_id'))
    kind, inst = data.get('effect_id'), data.get('instance')
    if track is None or not isinstance(kind, str) or not (
            inst is None or isinstance(inst, int) and inst >= 0):
        return None
    effect = track.get_effect(kind, inst)
    if not param:
        return Moved(track, effect, None) if effect is not None else None
    param = effect.get_parameter(parameter_name(data.get('param'))) if effect else None
    return Moved(track, effect, param) if param is not None else None


def _listens(effect) -> bool:
    """Whether an effect has a sidechain input, or may have: its plugin is
    not installed here"""
    from .effects import effect_info
    from .sidechains import has_input
    return effect_info(effect.effect_id) is None or has_input(effect)


def from_data(project):
    """Find what each envelope send moves, and the sidechain input each send
    goes to, as its data names it (once every track is there); what is not
    there, cannot be moved or would make a loop is dropped"""
    for track in project.all_tracks():
        for effect in track.effects:
            data, effect.target_data = effect.target_data, None
            if effect.effect_id == KIND:
                # (moving nothing: its Depth's unit is not known)
                effect.depth_unit = ("?",)
            if data is None:
                continue
            if effect.is_send:
                side = _from_dict(project, data[0], param=False)
                if side is not None and effect.target_id is None and _listens(side.effect) \
                        and not refusal(project, track, side.track, "feed"):
                    effect.moves = (side.effect, None)
                continue
            what = _from_dict(project, data[0])
            if what is None or fixed(what.effect, what.param) \
                    or refusal(project, track, what.track):
                continue
            effect.moves = (what.effect, what.param)
            effect.depth_unit = (unit(effect),)
            left = [_from_dict(project, d) for d in data[1]]
            effect.not_moved = [(m.effect, m.param) for m in left if m is not None]
