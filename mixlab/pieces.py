# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""A track made of pieces: trimming, splicing and comping (see
docs/technical/PIECES_DESIGN.md)

A track made of pieces is a folded bus (Track.folded) whose sources are
its pieces: file tracks, each a file at an offset, cut in and out by a
fade-in and a fade-out (fades.py).  Where two pieces meet, their fades
overlap: a crossfade.  The bus is the track the person mixes: its name,
its effects, its automation, its sends and its output.

A track becomes one when first cut: it becomes the bus itself, so that
whatever names it (automations, scenes, links, sends, outputs: by its
track_id and its effects) still does, and its file and offset go to its
first piece.

A piece's span is from the middle of its fade-in to the middle of its
fade-out: where it was cut, the crossfade centred there.  Without a
fade-in it starts where its file does, without a fade-out it ends where
its file does.

What moves when (the person's choice, per action): splicing closes the
gap a piece leaves (the pieces after it move earlier, their fades with
them); comping and deleting a piece with a gap leave the others where
they are.

Every function here changes the project only; the caller gives the
engine the tracks again (MixEngineController.reload_tracks) and says
what changed.
"""

from typing import Callable, List, Optional, Tuple

from .fades import CURVE, DEFAULT_CURVE, DEFAULT_LENGTH_MS, FADE_IN, FADE_OUT, LENGTH, TIME
from .links import (LinkMember, counts, derived, group_of, mark_in_step, param_range, prune,
                    signature, take_out)
from .project import Effect, Project, Track

# The curves a cut takes by default: a split joins a file to itself, the
# same sound on both sides, whose gains must add up to 1 (the S-curve:
# equal power would make the join 3 dB louder); comping joins another
# take, a different sound (equal power keeps the loudness even)
SPLIT_CURVE = 2.0
COMP_CURVE = 1.0

# Two cuts closer than this (seconds) are the same one: a fade's time is
# rounded, a position heard is a frame's and a marker may be a hair off
SAME_CUT = 0.001

# Cut inside a fade at least this long (ms), the sound would jump
LONG_FADE_MS = 50.0

# Files' lengths in seconds and sample rates, by path: kept as long as the
# engine keeps the files open (see keep_lengths, forget_lengths)
_lengths: dict = {}


def file_seconds(path: str) -> Optional[float]:
    """A file's length in seconds (None if it cannot be read)"""
    known = _length_and_rate(path)
    return None if known is None else known[0]


def file_rate(path: str) -> Optional[int]:
    """A file's sample rate (None if it cannot be read)"""
    known = _length_and_rate(path)
    return None if known is None else known[1]


def _length_and_rate(path: str) -> Optional[Tuple[float, int]]:
    """A file's length and rate (None if it cannot be read).  Once known,
    the file is not looked at again: written again by another program, it
    plays as it was until its files are opened again (:reload-files)"""
    known = _lengths.get(path)
    if known is None:
        try:
            import soundfile
            info = soundfile.info(path)
            known = _lengths[path] = (info.frames / info.samplerate, info.samplerate)
        except Exception:
            return None         # (it may come back)
    return known


def keep_lengths(lengths: dict):
    """The files the engine has open, their lengths and rates as it has them
    (one may have been written again since): the others, opened again, may
    differ"""
    _lengths.clear()
    _lengths.update(lengths)


def forget_lengths() -> dict:
    """The files are to be opened again; returns the lengths they had (to
    put back with restore_lengths if they cannot be)"""
    had = dict(_lengths)
    _lengths.clear()
    return had


def restore_lengths(had: dict):
    _lengths.clear()
    _lengths.update(had)


def is_pieced(track: Optional[Track]) -> bool:
    """Whether a track is made of pieces (a bus marked so, folded)"""
    return track is not None and track.is_bus and track.pieced


def pieces(project: Project, bus: Track, resolve: Callable[[Track], str]) -> List[Track]:
    """A track's pieces, by where they start"""
    found = [t for t in project.tracks
             if not t.is_bus and not t.is_monitor and t.file and project.output_of(t) is bus]
    return sorted(found, key=lambda t: span(t, resolve)[0])


def fade(track: Track, kind: str) -> Optional[Effect]:
    return next((e for e in track.effects if e.effect_id == kind), None)


def _value(effect: Effect, name: str, default: float) -> float:
    param = effect.get_parameter(name)
    return float(param._base_value) if param is not None else default


def _set(effect: Effect, name: str, value: float):
    param = effect.get_parameter(name)
    if param is None:
        effect.add_parameter(name, value)
    else:
        param._base_value = value


def _start(track: Track) -> float:
    """Where a piece starts: the middle of its fade in, else its file's start"""
    effect = fade(track, FADE_IN)
    if effect is None:
        return max(0.0, track.offset)
    return _value(effect, TIME[FADE_IN], 0.0) + _value(effect, LENGTH, 0.0) / 2000


def _fade_end(track: Track) -> Optional[float]:
    """Where a piece ends: the middle of its fade out, None without one"""
    effect = fade(track, FADE_OUT)
    if effect is None:
        return None
    return _value(effect, TIME[FADE_OUT], 0.0) - _value(effect, LENGTH, 0.0) / 2000


def span(track: Track, resolve: Callable[[Track], str]) -> Tuple[float, float]:
    """(start, end) of a piece in the project: its cuts, the middle of its
    fades, else its file's start and end"""
    start, end = _start(track), _fade_end(track)
    if end is None:
        length = file_seconds(resolve(track))
        end = track.offset + length if length is not None else float("inf")
    return start, end


# Seconds a track's file is read beyond its fades (the engine's window):
# a fade moved by less needs no new window, and an effect before a
# fade-out that looks ahead has what it looks at
WINDOW_MARGIN = 1.0

# Effects whose output is only what they get at that moment (the engine's
# STATELESS): what comes before a fade-in is not heard after it through
# them, as it is through a delay, a reverb or a compressor
MOMENTARY = ("gain", "amplitude", "pan", "mono", "clip")


# Seconds a Delay may play what follows it early (a negative time; the
# engine's TIME_DELAY_MIN_MS)
DELAY_ADVANCE = 1.0


def _plays_file(track: Track) -> bool:
    return not track.is_mix and not track.is_bus and not track.is_monitor and bool(track.file)


def heard(project: Project, track: Track) -> Optional[Tuple[float, float]]:
    """Where its fades let a track be heard (seconds, [start, end)): from
    its fade-in's start to its fade-out's end (unbounded without one);
    None without fades (but for a piece: all its file)"""
    if not _plays_file(track):
        return None
    fades = [e for e in track.effects if e.enabled and e.effect_id in (FADE_IN, FADE_OUT)]
    if not fades and not is_pieced(project.folded_into(track)):
        return None
    starts = [_value(e, TIME[FADE_IN], 0.0) for e in fades if e.effect_id == FADE_IN]
    ends = [_value(e, TIME[FADE_OUT], 0.0) for e in fades if e.effect_id == FADE_OUT]
    return max([0.0] + starts), min([float("inf")] + ends)


def window(track: Track) -> Optional[Tuple[float, float]]:
    """The part of a track's file its sound needs (seconds, [start, end)),
    None for all of it: what its fades silence, unless something else has
    it first.  A send before a fade sends what the fade silences, and an
    envelope send there hears it; what an
    effect before a fade-in holds (a delay, a reverb's tail, a
    compressor's state) is heard after it, and a Delay before a fade-out
    may have it play what comes later in the file (as far as it may go,
    whatever its time: changed, it needs no other window)."""
    if not _plays_file(track):
        return None
    start, end, momentary, ahead = 0.0, float("inf"), True, 0.0
    for effect in track.effects:
        if not effect.enabled:
            continue
        if effect.is_send or effect.moves is not None:
            break
        if effect.effect_id == FADE_OUT:
            end = min(end, _value(effect, TIME[FADE_OUT], 0.0) + ahead)
        elif effect.effect_id == FADE_IN:
            if momentary:
                start = max(start, _value(effect, TIME[FADE_IN], 0.0))
        elif effect.effect_id not in MOMENTARY:
            momentary = False
            if effect.effect_id == "time-delay":
                ahead += DELAY_ADVANCE
    return None if start <= 0.0 and end == float("inf") else (start, end)


def _new_fade(kind: str, cut: float, length_ms: float, curve: float) -> Effect:
    """A fade centred on a cut"""
    effect = Effect(kind, "Fade in" if kind == FADE_IN else "Fade out")
    half = length_ms / 2000
    effect.add_parameter(TIME[kind], round(cut - half if kind == FADE_IN else cut + half, 6))
    effect.add_parameter(LENGTH, length_ms)
    effect.add_parameter(CURVE, curve)
    return effect


def set_cut(track: Track, kind: str, cut: float, length_ms: Optional[float] = None,
            curve: Optional[float] = None):
    """A piece cut in (FADE_IN) or out (FADE_OUT) at a time, its fade
    centred there: the fade it has (its length and curve kept unless
    given), else a new one, after its volume and pan (and after the
    fade-in there, for a fade-out: listed in the order they are heard)"""
    effect = fade(track, kind)
    if effect is None:
        effect = _new_fade(kind, cut, DEFAULT_LENGTH_MS if length_ms is None else length_ms,
                           DEFAULT_CURVE if curve is None else curve)
        at = sum(1 for e in track.effects if e.is_builtin)
        if kind == FADE_OUT and at < len(track.effects) and track.effects[at].effect_id == FADE_IN:
            at += 1
        track.effects.insert(at, effect)
        return
    effect.enabled = True       # (bypassed: a cut is asked for there)
    if length_ms is not None:
        _set(effect, LENGTH, length_ms)
    if curve is not None:
        _set(effect, CURVE, curve)
    half = _value(effect, LENGTH, 0.0) / 2000
    _set(effect, TIME[kind], round(cut - half if kind == FADE_IN else cut + half, 6))


def keep_cut(project: Project, track: Track, effect: Effect):
    """After a change of a fade's length: on a piece, its time moved so
    that its middle, where the piece was cut, stays (the two fades of a
    join then still meet).  On any other track a fade starts, or ends,
    where it says."""
    if effect.given is None or not is_pieced(project.folded_into(track)):
        return
    kind = effect.effect_id
    time, length = _value(effect, TIME[kind], 0.0), _value(effect, LENGTH, 0.0) / 1000
    if time != effect.given[0] or length == effect.given[1]:
        return
    half = (length - effect.given[1]) / 2
    moved = round(-half if kind == FADE_IN else half, 6)
    # (its time linked with fades of other lengths: only the relation
    # changes, their middles stay too)
    param = effect.get_parameter(TIME[kind])
    group = group_of(project, param)
    member = group.member(param) if group is not None else None
    in_step = member is not None and signature(project, member) == member.seen
    _set(effect, TIME[kind], round(time + moved, 6))
    if in_step:
        member.b = round(member.b + moved, 9)
        if all(m.a == 1.0 and m.b == member.b for m in group.members):
            for m in group.members:
                m.b = 0.0
        member.seen = signature(project, member)


def linked_fades(project: Project, fades: List[Effect]) -> List[LinkMember]:
    """The fades whose times are linked with those of these ones (their
    groups' other members, each fade once): they move with them"""
    found = []
    for effect in fades:
        param = effect.get_parameter(TIME[effect.effect_id])
        group = group_of(project, param) if param is not None else None
        for m in group.others(param) if group is not None else ():
            if not any(m.effect is e for e in fades + [f.effect for f in found]):
                found.append(m)
    return found


def join_at(project: Project, bus: Track, piece: Track,
            resolve: Callable[[Track], str]) -> Optional[Track]:
    """The piece this one follows at its start: the last one starting
    before it, if it ends there or later (the two may overlap)"""
    start = span(piece, resolve)[0]
    earlier = [p for p in pieces(project, bus, resolve)
               if p is not piece and span(p, resolve)[0] < start - SAME_CUT]
    if not earlier or span(earlier[-1], resolve)[1] < start - SAME_CUT:
        return None
    return earlier[-1]


def same_joins(project: Project, bus: Track, before: Track, after: Track,
               resolve: Callable[[Track], str]) -> List[Tuple[Track, Track, Track]]:
    """The other tracks' joins at the place of this one, the piece before
    ending and the one after starting at its times: (track, before, after)"""
    end, start = span(before, resolve)[1], span(after, resolve)[0]
    found = []
    for track in project.tracks:
        if track is bus or not is_pieced(track):
            continue
        for piece in pieces(project, track, resolve):
            if abs(span(piece, resolve)[0] - start) >= SAME_CUT:
                continue
            first = join_at(project, track, piece, resolve)
            if first is not None and abs(span(first, resolve)[1] - end) < SAME_CUT:
                found.append((track, first, piece))
                break
    return found


def join_values(before: Track, after: Track) -> list:
    """The four values a join is made of, (track, effect, parameter): when
    the piece before ends and the length of its fade, when the one after
    starts and the length of its own; none of a fade that is not there"""
    found = []
    for track, kind in ((before, FADE_OUT), (after, FADE_IN)):
        effect = fade(track, kind)
        for name in (TIME[kind], LENGTH) if effect is not None else ():
            if effect.get_parameter(name) is not None:
                found.append((track, effect, effect.get_parameter(name)))
    return found


def _facing_fades(project: Project, bus: Track) -> dict:
    """For each fade at a join of a track's pieces, the one on its other
    side, both ways (as join_at finds the piece before; the files not
    needed)"""
    starts = sorted(((_start(t), t) for t in project.tracks
                     if not t.is_bus and not t.is_monitor and t.file
                     and project.output_of(t) is bus), key=lambda found: found[0])
    facing = {}
    for k, (start, piece) in enumerate(starts):
        before = next((t for s, t in reversed(starts[:k]) if s < start - SAME_CUT), None)
        end = _fade_end(before) if before is not None else None
        fin = fade(piece, FADE_IN)
        if end is not None and end >= start - SAME_CUT and fin is not None:
            fout = fade(before, FADE_OUT)
            facing[id(fin)] = fout
            facing.setdefault(id(fout), fin)
    return facing


def _linked_sides(project: Project) -> dict:
    """For each fade whose time is linked (by effect), as the pieces are
    now: (its member, the fade it meets, the member of that one if it is
    linked with the same tracks, both sides of their join then, or None)"""
    found, facing = {}, {}          # (its member, its group's other tracks)
    for group in project.links:
        if group.members[0].param.name not in TIME.values():
            continue
        owners = [project.folded_into(m.track) for m in group.members]
        for m, bus in zip(group.members, owners):
            found[id(m.effect)] = m, {id(b) for b in owners if b is not None and b is not bus}
            if is_pieced(bus) and id(bus) not in facing:
                facing[id(bus)] = _facing_fades(project, bus)
    meets = {one: other for of_bus in facing.values() for one, other in of_bus.items()}
    sides = {}
    for effect, (member, others) in found.items():
        other, theirs = found.get(id(meets.get(effect)), (None, set()))
        sides[effect] = member, meets.get(effect), other if others & theirs else None
    return sides


def note_joins(project: Project):
    """Which fades are the two sides of a join linked with another track's.
    When one of the two leaves its group, or is at another join, the other
    is to leave too (unlink_moved)."""
    for member, _, other in _linked_sides(project).values():
        member.pair = other


def _alone(project: Project, member: LinkMember, meets: Optional[Effect],
           other: Optional[LinkMember]) -> bool:
    """Whether a fade was one of the two sides of a linked join, and is not
    any more (meets, other: _linked_sides)"""
    if member.pair is None or other is not None:
        return False
    if meets is not None and meets is not member.pair.effect:
        return True                 # (the show copied there, which is not linked)
    # (it meets nothing: trimmed, a gap left.  Still linked, both of them?)
    ours = group_of(project, member.param)
    theirs = group_of(project, member.pair.param)
    return theirs is None or not any(o.pair is m for o in ours.others(member.param)
                                     for m in theirs.members)


def unlink_moved(project: Project) -> List[Track]:
    """After pieces moved: the fades whose times are no longer those of
    the group they are linked in (a piece moved on one track only: its
    join is elsewhere now) leave it, with their lengths and the other side
    of their join.  Those moved alike (the whole show cut) stay.  So does
    a length changed on its own (a passage comped has its own fades).
    Returns the tracks they are on."""
    prune(project)
    left = []

    def leave(member):
        take_out(project, member.param)
        left.append(project.folded_into(member.track) or member.track)

    for group in list(project.links):
        if group.members[0].param.name not in (*TIME.values(), LENGTH):
            continue
        moved = [m for m in group.members if signature(project, m) != m.seen]
        still = next((m for m in group.members if m not in moved), group.members[0])
        for m in moved:
            if m is not still and not derived(project, still, m):
                leave(m)
                if m.param.name != LENGTH:
                    _unlink_length(project, m)
        mark_in_step(project, group)
    while True:
        halves = [side[0] for side in _linked_sides(project).values() if _alone(project, *side)]
        if not halves:
            break
        for m in halves:
            leave(m)
            _unlink_length(project, m)
    note_joins(project)
    return list(dict.fromkeys(left))


def _unlink_length(project: Project, member: LinkMember):
    """The length of a fade that leaves a linked join, unless linked with
    the others of its own track (:link-fades)"""
    param = member.effect.get_parameter(LENGTH)
    group = group_of(project, param) if param is not None else None
    if group is not None:
        own = project.folded_into(member.track)
        if sum(project.folded_into(m.track) is own for m in group.members) == 1:
            take_out(project, param)


def owners_text(project: Project, members: List[LinkMember]) -> str:
    """The tracks some linked parameters are on, a piece's by the track it
    is a piece of: "Hi-hat, Overhead" """
    return ", ".join(dict.fromkeys((project.folded_into(m.track) or m.track).name
                                   for m in members))


def _new_piece(project: Project, bus: Track, file: str, offset: float, name: str) -> Track:
    piece = Track(name, file)
    piece.ensure_builtin_effects()
    piece.offset = offset
    project.add_track(piece)
    # (right before the bus, with the others: the order is the screen's)
    project.tracks.remove(piece)
    project.tracks.insert(project.tracks.index(bus), piece)
    project.set_output(piece, bus)
    return piece


def make_pieced(project: Project, track: Track) -> Track:
    """A file track made of pieces: it becomes the bus, keeping all that
    names it, its file and offset its first piece's.  Returns the piece."""
    file, offset, takes = track.file, track.offset, track.takes
    track.file, track.offset, track.takes = None, 0.0, []
    track.bus, track.folded, track.pieced = True, True, True
    piece = _new_piece(project, track, file, offset, f"{track.name} 1")
    piece.takes = takes
    return piece


def piece_at(project: Project, bus: Track, time: float,
             resolve: Callable[[Track], str]) -> Optional[Track]:
    """The piece heard at a time (the last one starting before it, or
    right there, of those whose span holds it)"""
    found = None
    for piece in pieces(project, bus, resolve):
        start, end = span(piece, resolve)
        if start - SAME_CUT < time < end:
            found = piece
    return found


def fading_at(project: Project, bus: Track, time: float,
              resolve: Callable[[Track], str]) -> Optional[Tuple[Track, str]]:
    """The piece in the middle of a long fade at a time, and which (FADE_IN
    or FADE_OUT): cut there, one side would lose what is left of the
    fade.  None if none is (at its middle, where the piece is cut, nothing
    is to be cut)."""
    for piece in pieces(project, bus, resolve):
        for kind in (FADE_IN, FADE_OUT):
            effect = fade(piece, kind)
            if effect is None or not effect.enabled:
                continue
            at, length = _value(effect, TIME[kind], 0.0), _value(effect, LENGTH, 0.0) / 1000
            start = at if kind == FADE_IN else at - length
            if (length * 1000 >= LONG_FADE_MS and start + SAME_CUT < time < start + length - SAME_CUT
                    and abs(time - start - length / 2) >= SAME_CUT):
                return piece, kind
    return None


def renumber(project: Project, bus: Track, resolve: Callable[[Track], str]):
    """The pieces named after their track, in order: "Vocal 1", "Vocal 2"...,
    and in that order in the project, right before their track (the
    order its screen lists them in)"""
    ordered = pieces(project, bus, resolve)
    for piece in ordered:
        project.tracks.remove(piece)
    at = project.tracks.index(bus)
    project.tracks[at:at] = ordered
    for k, piece in enumerate(ordered):
        piece.name = f"{bus.name} {k + 1}"


def _copy_effect(effect: Effect) -> Effect:
    from .project import EffectParameter
    copy = Effect(effect.effect_id, effect.name, is_builtin=effect.is_builtin)
    copy.enabled = effect.enabled
    copy.target_id = effect.target_id
    copy.moves, copy.not_moved = effect.moves, list(effect.not_moved)
    copy.depth_unit = effect.depth_unit
    for p in effect.parameters:
        # (all of them, in order: a plugin may name two alike)
        copy.parameters.append(EffectParameter(p.name, p._base_value))
    return copy


def _copy_settings(project: Project, piece: Track, new: Track):
    """A piece's mute and effects given to a new one (its other half, a
    copy), with all their values: automation, scenes, stretches; not in
    the groups its parameters are linked in.  What moves the piece, or
    feeds a sidechain input of it, is copied where it is, for the new one."""
    from .envelope_sends import own_twins
    from .links import copy_values
    from .services import rebuild_parameter_envelope
    new.mute = piece.mute
    new.effects = [_copy_effect(e) for e in piece.effects]
    own_twins(piece.effects, new.effects)
    for effect, copy in zip(piece.effects, new.effects):
        for p, q in zip(effect.parameters, copy.parameters):
            copy_values(project, LinkMember(piece, effect, p), LinkMember(new, copy, q))
            rebuild_parameter_envelope(q, project)
    twins = {id(e): c for e, c in zip(piece.effects, new.effects)}
    for track in project.all_tracks():
        if track is piece or track is new:
            continue
        for sender in list(track.effects):
            to = twins.get(id(sender.moves[0])) if sender.moves is not None else None
            if to is None:
                continue
            effect, param = sender.moves
            at = next((i for i, p in enumerate(effect.parameters) if p is param), None)
            if param is not None and at is None:
                continue
            copy = _copy_effect(sender)
            copy.moves, copy.not_moved = (to, None if at is None else to.parameters[at]), []
            track.effects.insert(track.effects.index(sender) + 1, copy)
            for p, q in zip(sender.parameters, copy.parameters):
                copy_values(project, LinkMember(track, sender, p), LinkMember(track, copy, q))
                rebuild_parameter_envelope(q, project)


def split(project: Project, bus: Track, time: float, resolve: Callable[[Track], str],
          length_ms: Optional[float] = None) -> Optional[Tuple[Track, Track]]:
    """The piece heard at a time cut in two there, crossfaded (its fades'
    length and curve, or the defaults): (before, after), None if no piece
    plays there"""
    piece = piece_at(project, bus, time, resolve)
    return None if piece is None else _split_piece(project, bus, piece, time, resolve, length_ms)


def _cut_at(project: Project, bus: Track, time: float, resolve: Callable[[Track], str],
            length_ms: Optional[float] = None):
    """Every piece playing at a time cut in two there: pieces may overlap
    (one moved over another), and a passage is of them all"""
    for piece in pieces(project, bus, resolve):
        _split_piece(project, bus, piece, time, resolve, length_ms)


def _split_piece(project: Project, bus: Track, piece: Track, time: float,
                 resolve: Callable[[Track], str],
                 length_ms: Optional[float]) -> Optional[Tuple[Track, Track]]:
    """A piece cut in two at a time: (before, after), None if it does not
    play there, or is cut there already"""
    start, end = span(piece, resolve)
    if time - start < SAME_CUT or end - time < SAME_CUT:
        return None             # (cut there already: nothing between)
    after = _new_piece(project, bus, piece.file, piece.offset, piece.name)
    _copy_settings(project, piece, after)
    length = DEFAULT_LENGTH_MS if length_ms is None else length_ms
    # (the piece's own fade-out stays the second piece's: copied above,
    # and in the groups it is linked in, its end being the same one)
    if fade(piece, FADE_OUT) is not None:
        old, new = fade(piece, FADE_OUT), fade(after, FADE_OUT)
        for p, q in zip(old.parameters, new.parameters):
            group = group_of(project, p)
            if group is not None:
                m = group.member(p)
                m.track, m.effect, m.param = after, new, q
        piece.effects.remove(old)
    if fade(after, FADE_IN) is not None:
        after.effects.remove(fade(after, FADE_IN))
    set_cut(piece, FADE_OUT, time, length, SPLIT_CURVE)
    set_cut(after, FADE_IN, time, length, SPLIT_CURVE)
    renumber(project, bus, resolve)
    return piece, after


def shift(piece: Track, seconds: float):
    """A piece moved in the project, its fades with it"""
    if seconds > 0 and piece.offset < 0 and fade(piece, FADE_IN) is None:
        # (the start of its file, before the project's, is not heard: cut
        # there, or moved later it would be)
        set_cut(piece, FADE_IN, 0.0, 0.0)
    piece.offset = round(piece.offset + seconds, 6)
    for kind in (FADE_IN, FADE_OUT):
        effect = fade(piece, kind)
        if effect is not None:
            _set(effect, TIME[kind], round(_value(effect, TIME[kind], 0.0) + seconds, 6))


def _move_fades(track: Track, where: Callable[[float], float]):
    """A track's own fades moved with what it plays (where: a time's new
    one)"""
    for effect in track.effects:
        if effect.effect_id in TIME:
            time = _value(effect, TIME[effect.effect_id], 0.0)
            _set(effect, TIME[effect.effect_id], round(where(time), 6))


def close_fades(track: Track, start: float, end: float):
    """[start, end) taken out under a track's own fades: those after it
    earlier, those within it where it was"""
    _move_fades(track, lambda t: t if t <= start else max(start, t - (end - start)))


def open_fades(track: Track, time: float, length: float):
    """Something played at a time, what follows later: the fades from
    there on too (one at the project's start stays, as its marker 0)"""
    _move_fades(track, lambda t: t + length if t >= time - SAME_CUT and t > 0 else t)


def remove(project: Project, bus: Track, piece: Track, resolve: Callable[[Track], str],
           close_gap: bool) -> float:
    """A piece taken out; close_gap: the pieces after it move earlier by
    its length (splicing).  Returns how far they moved (0: a gap left)."""
    start, end = span(piece, resolve)
    later = [p for p in pieces(project, bus, resolve) if p is not piece and span(p, resolve)[0] >= end - SAME_CUT]
    project.remove_track(piece)
    moved = 0.0
    if close_gap and end != float("inf"):
        moved = end - start
        for p in later:
            shift(p, -moved)
        if later:
            close_fades(bus, start, end)
    renumber(project, bus, resolve)
    return moved


def none_left(project: Project, fades: List[Effect], delta: float,
              resolve: Callable[[Track], str], linked_only: bool = False) -> Optional[Track]:
    """The first of the pieces that would have nothing left with these cuts
    (fades in and out) moved by delta, and those linked with them by as
    much as their links say; None if none.  linked_only: of those"""
    moves = {}                      # (track: how much its start and its end move)
    for effect in fades:
        track = next(t for t in project.file_tracks if effect in t.effects)
        param = effect.get_parameter(TIME[effect.effect_id])
        group = group_of(project, param) if param is not None else None
        mine = group.member(param) if group is not None else None
        for m in linked_fades(project, [effect]):
            if not any(m.effect is e for e in fades):
                move = moves.setdefault(m.track, {})
                move[m.effect.effect_id] = delta * m.a / mine.a
        if not linked_only:
            moves.setdefault(track, {})[effect.effect_id] = delta
    for track, move in moves.items():
        start, end = span(track, resolve)
        shorter = move.get(FADE_IN, 0.0) - move.get(FADE_OUT, 0.0)
        if shorter > 0 and end - start - shorter < SAME_CUT:
            return track
    return None


def trim(project: Project, bus: Track, time: float, resolve: Callable[[Track], str],
         end: bool) -> Optional[Track]:
    """The piece heard at a time starts (end False) or ends there; None if
    no piece plays there, or nothing of it would be left"""
    piece = piece_at(project, bus, time, resolve)
    if piece is None:
        return None
    start, stop = span(piece, resolve)
    if (time - start if end else stop - time) < SAME_CUT:
        return None
    set_cut(piece, FADE_OUT if end else FADE_IN, time)
    return piece


def _take_out(project: Project, bus: Track, start: float, end: float,
              resolve: Callable[[Track], str], length_ms: Optional[float] = None):
    """The pieces under [start, end) cut at its ends, those between removed"""
    for time in (start, end):
        _cut_at(project, bus, time, resolve, length_ms)
    for piece in pieces(project, bus, resolve):
        s, e = span(piece, resolve)
        if s >= start - SAME_CUT and e <= end + SAME_CUT:
            project.remove_track(piece)


def _put_in(project: Project, bus: Track, start: float, end: float, file: str, offset: float,
            resolve: Callable[[Track], str], length_ms: Optional[float]) -> Track:
    """A new piece where nothing plays, [start, end) of a file at an
    offset.  It and the pieces it meets cross over with the same curve (a
    different sound meeting)"""
    new = _new_piece(project, bus, file, offset, bus.name)
    length = DEFAULT_LENGTH_MS if length_ms is None else length_ms
    set_cut(new, FADE_IN, start, length, COMP_CURVE)
    set_cut(new, FADE_OUT, end, length, COMP_CURVE)
    for piece in pieces(project, bus, resolve):
        if piece is new:
            continue
        s, e = span(piece, resolve)
        if abs(e - start) < SAME_CUT:
            set_cut(piece, FADE_OUT, start, length, COMP_CURVE)
        if abs(s - end) < SAME_CUT:
            set_cut(piece, FADE_IN, end, length, COMP_CURVE)
    renumber(project, bus, resolve)
    return new


def comp(project: Project, bus: Track, start: float, end: float, file: str, offset: float,
         resolve: Callable[[Track], str], length_ms: Optional[float] = None) -> Track:
    """A passage [start, end) played from another file (a take, at its own
    offset: the time it was recorded), the pieces under it cut there and
    left out between, nothing moved: comping.  Returns the new piece."""
    _take_out(project, bus, start, end, resolve, length_ms)
    return _put_in(project, bus, start, end, file, offset, resolve, length_ms)


def _mono(path: str, start: float, seconds: float):
    """A file's frames from start (seconds) for that long, as one channel,
    and its rate (None if it cannot be read there)"""
    import numpy as np
    import soundfile
    try:
        with soundfile.SoundFile(path) as f:
            rate = f.samplerate
            first = int(round(start * rate))
            if first < 0:
                return None
            f.seek(min(first, f.frames))
            data = f.read(int(round(seconds * rate)), dtype='float32', always_2d=True)
    except Exception:
        return None
    return np.mean(data, axis=1), rate


def best_shift(first: Track, second: Track, time: float, resolve: Callable[[Track], str],
               leeway: float = 0.02, window: float = 0.02) -> Optional[float]:
    """Where the second piece's sound best continues the first's at a join
    (sox's splice): how far its offset moves (seconds, within ±leeway),
    the frames after the join of the first compared with the second's
    (the correlation, normalized); None if they cannot be read"""
    a = _mono(resolve(first), time - first.offset, window)
    b = _mono(resolve(second), time - second.offset - leeway, window + 2 * leeway)
    if a is None or b is None or a[1] != b[1]:
        return None
    return _best_lag(a[0], b[0], a[1], leeway)


def _best_lag(x, y, rate: int, leeway: float, min_score: float = -1.0) -> Optional[float]:
    """Where x (what would have followed the join) best matches y (what
    follows it, from leeway before to leeway after): how far y's sound
    moves (seconds), by the normalized correlation; None if nothing to
    compare, or nothing matching as well as min_score"""
    import numpy as np
    n = len(x)
    if n == 0 or len(y) < n or not np.any(x):
        return None
    best, best_k = -2.0, None
    for k in range(len(y) - n + 1):
        part = y[k:k + n]
        norm = np.sqrt(np.dot(part, part) * np.dot(x, x))
        if norm == 0:
            continue
        score = float(np.dot(part, x) / norm)
        if score > best:
            best, best_k = score, k
    if best_k is None or best < min_score:
        return None
    # (frame k of y is the file at time - leeway + k: the offset moves so
    # that frame plays at the join)
    return round(leeway - best_k / rate, 6)


def fit_join(project: Project, bus: Track, piece: Track, resolve: Callable[[Track], str],
             leeway: float = 0.02) -> Optional[float]:
    """The piece's audio slid (its fades kept) to where it best continues
    the piece before it at their join: how far it moved, None without a
    piece before meeting it, or nothing found"""
    before = _before(project, bus, piece, resolve)
    if before is None:
        return None
    moved = best_shift(before, piece, span(piece, resolve)[0], resolve, leeway)
    if moved is None:
        return None
    piece.offset = round(piece.offset + moved, 6)
    return moved


def _before(project: Project, bus: Track, piece: Track,
            resolve: Callable[[Track], str]) -> Optional[Track]:
    """The piece that ends where this one starts"""
    start = span(piece, resolve)[0]
    return next((p for p in pieces(project, bus, resolve)
                 if p is not piece and abs(span(p, resolve)[1] - start) < SAME_CUT), None)


# The correlation from which two sounds crossfaded at equal power come out
# further from their level than with S-curves (above sqrt(2) - 1 = 0.41)
SAME_SOUND = 0.5


def even_join(project: Project, bus: Track, piece: Track,
              resolve: Callable[[Track], str]) -> bool:
    """The join at the piece's start, if the same sound is on both sides:
    its two fades from equal power, which would make it up to 3 dB louder,
    to S-curves.  The two are compared over the fades.  A fade given
    another curve keeps it.  Returns whether any changed."""
    import numpy as np
    before = _before(project, bus, piece, resolve)
    if before is None:
        return False
    fades = [f for f in (fade(before, FADE_OUT), fade(piece, FADE_IN))
             if f is not None and _value(f, CURVE, DEFAULT_CURVE) == COMP_CURVE]
    if not fades:
        return False
    length = max(_value(f, LENGTH, 0.0) for f in fades) / 1000
    time = span(piece, resolve)[0] - length / 2
    a = _mono(resolve(before), time - before.offset, length)
    b = _mono(resolve(piece), time - piece.offset, length)
    if a is None or b is None or a[1] != b[1]:
        return False
    n = min(len(a[0]), len(b[0]))
    x, y = a[0][:n], b[0][:n]
    norm = np.sqrt(np.dot(x, x) * np.dot(y, y))
    if not norm or np.dot(x, y) / norm < SAME_SOUND:
        return False
    for f in fades:
        _set(f, CURVE, SPLIT_CURVE)
    return True


def place(project: Project, bus: Track, piece: Track, time: float,
          resolve: Callable[[Track], str], copy: bool) -> Track:
    """A piece moved (or a copy of it placed) so that it starts at a time,
    its fades with it: cutting and moving, copying a passage elsewhere"""
    if copy:
        new = _new_piece(project, bus, piece.file, piece.offset, piece.name)
        _copy_settings(project, piece, new)
        piece = new
    shift(piece, time - span(piece, resolve)[0])
    renumber(project, bus, resolve)
    return piece


def splice(project: Project, bus: Track, start: float, end: float,
           resolve: Callable[[Track], str]):
    """[start, end) taken out of a track made of pieces, what follows
    played earlier by its length: the pieces under its ends cut there,
    those between removed, those after moved with their fades"""
    _take_out(project, bus, start, end, resolve)
    for piece in pieces(project, bus, resolve):
        if span(piece, resolve)[0] >= end - SAME_CUT:
            shift(piece, -(end - start))
    close_fades(bus, start, end)
    renumber(project, bus, resolve)


def unpiece_refusal(project: Project, bus: Track, resolve: Callable[[Track], str]) -> str:
    """Why a track made of pieces cannot be made a plain track ("": it can)"""
    found = pieces(project, bus, resolve)
    if len(found) != 1:
        return "take out all its pieces but one first (they cannot be one file)"
    piece = found[0]
    for track in project.all_tracks():
        if track is not piece and (project.output_of(track) is bus or
                                   any(project.send_target(e) is bus for e in track.effects)):
            return f"{track.name} goes to it too, and a plain track takes no other sound"
    # (its effects become the track's: what they reach must not lead there)
    for effect in piece.effects:
        if project.send_target(effect) is bus:
            return f"{piece.name} also sends to it ({effect.name}): delete that send first"
        to = project.track_of(effect.moves[0]) if effect.moves is not None else None
        # (what it moves in its own chain stays in one chain)
        if to is not None and to is not piece and project.feeds(to, bus):
            what = "sends to a sidechain input" if effect.is_send else "moves something"
            return (f"{piece.name} {what} there, or on the way ({effect.name}), and a track "
                    f"can't do that to itself: delete that effect first")
    pan = piece.pan_effect
    if pan is not None and pan.enabled and (
            not _plain(project, pan) or abs(pan.parameters[0]._base_value - 50.0) > 1e-6):
        return f"{piece.name} has a pan of its own: centre it first (its Pan effect)"
    return ""


def _plain(project: Project, effect: Effect) -> bool:
    """Whether an effect's first parameter is a mere value: not automated
    (markers, scenes, stretches), not linked"""
    param = effect.parameters[0]
    return counts(project, param) == (0, 0) and group_of(project, param) is None


def _hand_over(project: Project, effects: List[Effect], track: Track):
    """What is said of effects moving to another track (their automation,
    their values in scenes and stretches, their links) follows them"""
    moving = {id(e) for e in effects}
    said = project.everything_automated() + [v for s in project.scenes for v in s.values]
    for value in said + [m for g in project.links for m in g.members]:
        if id(value.effect) in moving:
            value.track = track


def unpiece(project: Project, bus: Track, resolve: Callable[[Track], str]) -> bool:
    """A track made of one piece made a plain track again: its file and
    offset back, the piece's effects (its fades, still trimming it, and
    any other) before the track's own, after its volume and pan; its
    volume added to the track's, or kept as an effect where one number
    cannot say both (one of them automated or linked, or their sum out
    of range).  False if it cannot (see unpiece_refusal)."""
    if unpiece_refusal(project, bus, resolve):
        return False
    piece = pieces(project, bus, resolve)[0]
    moved = [e for e in piece.effects if not e.is_builtin]
    own, gain = piece.volume_effect, bus.volume_effect
    if own is not None and own.enabled and not (
            _plain(project, own) and own.parameters[0]._base_value == 0.0):
        low, high = param_range(gain, gain.parameters[0])
        total = gain.parameters[0]._base_value + own.parameters[0]._base_value
        if _plain(project, own) and _plain(project, gain) and gain.enabled \
                and (low is None or total >= low) and (high is None or total <= high):
            gain.parameters[0]._base_value = round(total, 6)
        else:
            own.is_builtin, own.name = False, "Piece volume"
            own.ensure_on()
            moved.insert(0, own)
    _hand_over(project, moved, bus)
    piece.effects = [e for e in piece.effects if not any(e is m for m in moved)]
    # (what moved the piece's own volume or pan moves the track's)
    for effect in (e for t in project.all_tracks() for e in t.effects if e.moves is not None):
        for left, kept in ((own, gain), (piece.pan_effect, bus.pan_effect)):
            if left is not None and kept is not None and effect.moves[0] is left \
                    and left in piece.effects and effect.moves[1] is not None:
                effect.moves = (kept, kept.parameters[0])
    bus.mute, bus.solo = bus.mute or piece.mute, bus.solo or piece.solo
    project.remove_track(piece)
    bus.bus, bus.folded, bus.pieced = False, False, False
    # (the piece's takes: handed to it by remove_track)
    bus.file, bus.offset = piece.file, piece.offset
    # (its pan may come later, after effects of its own: before these)
    at = 2 if bus.effects[1:2] == [bus.pan_effect] else 1
    bus.effects[at:at] = moved
    return True


# A join of the whole show (:cut-show, :copy-show): the tracks' sounds
# summed are compared over a longer window than a single track's (the
# drums' attacks in it), its search kept as narrow; and only a good match
# moves anything (two passages unlike each other are left as cut, not
# slid by chance)
SHOW_LEEWAY = 0.02
SHOW_WINDOW = 0.05
SHOW_MIN_MATCH = 0.5


def joins_at(project: Project, buses: List[Track], time: float,
             resolve: Callable[[Track], str]) -> List[Tuple[Track, Track]]:
    """Per track made of pieces, the pieces meeting at a time: (the one
    ending there, the one starting there)"""
    pairs = []
    for bus in buses:
        found = pieces(project, bus, resolve)
        before = [p for p in found if abs(span(p, resolve)[1] - time) < SAME_CUT]
        after = [p for p in found if abs(span(p, resolve)[0] - time) < SAME_CUT]
        if before and after:
            pairs.append((before[0], after[0]))
    return pairs


def starting_after(project: Project, buses: List[Track], time: float,
                   resolve: Callable[[Track], str]) -> List[Track]:
    """Every piece starting at or after a time, in every track given"""
    return [piece for bus in buses for piece in pieces(project, bus, resolve)
            if span(piece, resolve)[0] >= time - SAME_CUT]


def slide(found: List[Track], seconds: float):
    """Pieces' sound slid by seconds under their fades (which stay): the
    tracks moved together, kept in step.  Slid again: the same pieces (one
    without a fade-in starts elsewhere once slid)"""
    for piece in found:
        piece.offset = round(piece.offset + seconds, 6)


def show_shift(project: Project, buses: List[Track], time: float,
               resolve: Callable[[Track], str], leeway: float = SHOW_LEEWAY,
               window: float = SHOW_WINDOW) -> Optional[float]:
    """Where what follows a join of the whole show best continues what came
    before (sox's splice, on the tracks summed; the muted ones left out):
    how far it should slide, None if nothing to compare"""
    import numpy as np
    xs, ys, rate = [], [], None
    for first, second in joins_at(project, [b for b in buses if not b.mute], time, resolve):
        a = _mono(resolve(first), time - first.offset, window)
        b = _mono(resolve(second), time - second.offset - leeway, window + 2 * leeway)
        if a is None or b is None or a[1] != b[1] or (rate is not None and a[1] != rate):
            continue
        rate = a[1]
        xs.append(a[0])
        ys.append(b[0])
    if not xs:
        return None
    n, m = min(len(x) for x in xs), min(len(y) for y in ys)
    x = np.sum([v[:n] for v in xs], axis=0)
    y = np.sum([v[:m] for v in ys], axis=0)
    return _best_lag(x, y, rate, leeway, SHOW_MIN_MATCH)


def fit_show_join(project: Project, buses: List[Track], time: float,
                  resolve: Callable[[Track], str]) -> Optional[float]:
    """A join of the whole show fitted (show_shift), what follows it slid
    in every track alike: how far, None if nothing was found"""
    moved = show_shift(project, buses, time, resolve)
    if moved:
        slide(starting_after(project, buses, time, resolve), moved)
    return moved


def copy_passage(project: Project, bus: Track, start: float, end: float, target: float,
                 resolve: Callable[[Track], str]):
    """[start, end) of a track made of pieces played again at target, what
    was from target on played later by its length (target not inside it):
    the pieces under the three times cut there, those of the passage
    copied, their fades with them"""
    length = end - start
    for time in (start, end, target):
        _cut_at(project, bus, time, resolve)
    found = pieces(project, bus, resolve)
    copies = []
    for piece in found:
        s, e = span(piece, resolve)
        if s >= start - SAME_CUT and e <= end + SAME_CUT:
            new = _new_piece(project, bus, piece.file, piece.offset, piece.name)
            _copy_settings(project, piece, new)
            copies.append(new)
    for piece in found:
        if span(piece, resolve)[0] >= target - SAME_CUT:
            shift(piece, length)
    for new in copies:
        shift(new, target - start)
    open_fades(bus, target, length)
    renumber(project, bus, resolve)


def insert(project: Project, bus: Track, time: float, file: str, length: float,
           resolve: Callable[[Track], str], length_ms: Optional[float] = None) -> Track:
    """A file (a take) played from its start at a time, for length seconds,
    what was from there on played later by as much: the piece under the
    time cut there, the joins equal power (a different sound meeting).
    Returns the new piece."""
    _cut_at(project, bus, time, resolve, length_ms)
    for piece in pieces(project, bus, resolve):
        if span(piece, resolve)[0] >= time - SAME_CUT:
            shift(piece, length)
    open_fades(bus, time, length)
    return _put_in(project, bus, time, time + length, file, time, resolve, length_ms)
