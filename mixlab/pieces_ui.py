# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pieces from the keyboard: cutting, trimming, splicing and comping a
track on its screen, at the position heard (see pieces.py and
docs/technical/PIECES_DESIGN.md)

The actions work on the track whose screen is open: a file track (made
of pieces by its first cut), a track made of pieces (a folded bus), or
one of its pieces (the actions go to its track).  Each gives the engine
the tracks again and says what it did; each is one step for undo.
"""

from pathlib import Path
from typing import Optional

from . import pieces
from .fades import FADE_IN, FADE_OUT
from .interface import format_time


def owner(interface, track):
    """The track made of pieces an action goes to: the track itself, the
    track a piece belongs to; None for anything else (a bus not made of
    pieces, a monitor track, the master mix)"""
    if track is None:
        return None
    project = interface.project
    if pieces.is_pieced(track):
        return track
    bus = project.folded_into(track)
    if pieces.is_pieced(bus):
        return bus              # (a folded bus not made of pieces: as any track)
    if track.is_bus or track.is_monitor or track.is_mix or not track.file:
        return None
    return track


def _resolve(interface):
    return interface.controller._resolve_file


def _done(interface, text: str):
    """After a change to pieces: the engine given the tracks again, the
    screens following their tracks (pieces added before them move them;
    the change may come after the screen's key, from a selector)"""
    interface.project.dirty = True
    interface.controller.reload_tracks()
    manager = interface.mode_manager
    manager.drop_gone(announce=False)
    follow = getattr(manager.current_mode, '_follow', None)
    if follow is not None:
        follow()
    interface.status_message = text


def _pieced(interface, track):
    """The track made of pieces (a file track made so first), or None
    (said why)"""
    target = owner(interface, track)
    if target is None:
        interface.notice("Only a track playing a file can be cut into pieces")
        return None
    if not pieces.is_pieced(target):
        pieces.make_pieced(interface.project, target)
    return target


def _plays_at(interface, target, time: float) -> bool:
    """Whether a track plays at a time: one of its pieces, or its file
    (to look before making it of pieces)"""
    resolve = _resolve(interface)
    if pieces.is_pieced(target):
        return pieces.piece_at(interface.project, target, time, resolve) is not None
    length = pieces.file_seconds(resolve(target))
    # (a millisecond in from its ends: nothing to cut there)
    return time - max(0.0, target.offset) >= 0.001 and \
        (length is None or target.offset + length - time >= 0.001)


def _in_a_fade(interface, tracks, *times) -> bool:
    """Whether a cut at one of these times would be in a piece's long fade
    (said why it is refused)"""
    for track in tracks:
        for time in times if pieces.is_pieced(track) else ():
            found = pieces.fading_at(interface.project, track, time, _resolve(interface))
            if found is not None:
                piece, kind = found
                interface.notice(f"{piece.name} fades {'in' if kind == FADE_IN else 'out'} at "
                                 f"{format_time(time)}: a cut there would be heard. Cut outside "
                                 "the fade, or make it shorter first")
                return True
    return False


def split_here(interface, track) -> bool:
    """x: the piece heard cut in two at the position heard"""
    time = interface.controller.current_position
    target = owner(interface, track)
    if target is None:
        interface.notice("Only a track playing a file can be cut into pieces")
        return True
    if _in_a_fade(interface, [target], time):
        return True
    if not _plays_at(interface, target, time):
        interface.notice(f"{target.name}: nothing plays at {format_time(time)} to cut")
        return True
    target = _pieced(interface, track)
    if pieces.split(interface.project, target, time, _resolve(interface)) is None:
        interface.notice(f"{target.name}: cut at {format_time(time)} already")
        return True
    count = len(pieces.pieces(interface.project, target, _resolve(interface)))
    _done(interface, f"{target.name}: cut at {format_time(time)}, {count} pieces")
    return True


def trim_here(interface, track, end: bool) -> bool:
    """[ / ]: the piece heard starts (ends) at the position heard"""
    time = interface.controller.current_position
    target = owner(interface, track)
    if target is not None and not _plays_at(interface, target, time):
        interface.notice(f"{target.name}: nothing plays at {format_time(time)}")
        return True
    target = _pieced(interface, track)
    if target is None:
        return True
    piece = pieces.trim(interface.project, target, time, _resolve(interface), end)
    if piece is None:
        interface.notice(f"{target.name}: nothing would be left of the piece at {format_time(time)}")
        return True
    _done(interface, f"{piece.name} {'ends' if end else 'starts'} at {format_time(time)}")
    return True


def remove_piece(interface, piece, close_gap: bool) -> bool:
    """A piece taken out: the gap closed (the pieces after it earlier) or
    left"""
    bus = interface.project.folded_into(piece)
    if not pieces.is_pieced(bus):
        return True
    name = piece.name
    resolve = _resolve(interface)
    end = pieces.span(piece, resolve)[1]
    after = any(pieces.span(p, resolve)[0] >= end - pieces.SAME_CUT
                for p in pieces.pieces(interface.project, bus, resolve) if p is not piece)
    moved = pieces.remove(interface.project, bus, piece, resolve, close_gap)
    if moved and after:
        how = f": the pieces after it play {moved:.3f} s earlier"
    elif close_gap or not after:
        how = ""
    else:
        how = ", a gap left"
    _done(interface, f"{name} taken out{how}")
    return True


def _passage(interface):
    """(start, end): from the current marker to the next one; None (said
    why) without two"""
    if interface.project is None:
        interface.notice("No project loaded")
        return None
    marker = interface.current_marker()
    later = [m for m in interface.project.markers if marker is not None and m.time > marker.time + pieces.SAME_CUT]
    if marker is None or not later:
        interface.notice("Go between two markers first: the passage is from the marker "
                         "reached to the next")
        return None
    return marker.time, min(m.time for m in later)


def splice_out(interface, track) -> bool:
    """:splice-out: the passage from the current marker to the next taken
    out of the track, what follows played earlier"""
    passage = _passage(interface)
    if passage is None:
        return True
    start, end = passage
    if _in_a_fade(interface, [owner(interface, track)], start, end):
        return True
    target = _pieced(interface, track)
    if target is None:
        return True
    pieces.splice(interface.project, target, start, end, _resolve(interface))
    _done(interface, f"{target.name}: {format_time(start)} to {format_time(end)} taken out, "
                     f"what follows plays {end - start:.3f} s earlier")
    return True


def cut_show(interface, track=None) -> bool:
    """:cut-show: the passage from the current marker to the next taken
    out of the whole show: of every track playing a file (each made of
    pieces), the markers from the next one on earlier with it (the next
    one then where the passage started, beside the one reached)"""
    passage = _passage(interface)
    if passage is None:
        return True
    start, end = passage
    project, resolve = interface.project, _resolve(interface)
    if _in_a_fade(interface, project.tracks, start, end):
        return True
    # The stretches lying within the passage go with it (the markers they
    # are between come together: nothing left for them to cover)
    refresh = []
    gone = [s for s in project.stretches if s.end is not None
            and s.start.time >= start - 1e-6 and s.end.time <= end + 1e-6]
    for stretch in gone:
        refresh += project.remove_stretch(stretch)
    targets = _show_tracks(interface)
    for bus in targets:
        pieces.splice(project, bus, start, end, resolve)
    for track in _others(interface, targets):
        pieces.close_fades(track, start, end)
    # The markers from the next one on: earlier, their automation with them
    # (those at its end exactly where it started: a hair before, they would
    # pass the marker there)
    for marker in sorted((m for m in project.markers if m.time >= end - 1e-6),
                         key=lambda m: m.time):
        refresh += project.move_marker(marker, start if marker.time <= end + 1e-6
                                       else marker.time - (end - start))
    interface.param_service.refresh_automations(refresh)
    fitted = pieces.fit_show_join(project, targets, start, resolve)
    _done(interface, f"The show: {format_time(start)} to {format_time(end)} taken out of "
                     f"{len(targets)} tracks, what follows {end - start:.3f} s earlier"
                     + (f", {len(gone)} stretch{'es' if len(gone) > 1 else ''} there with it"
                        if gone else "")
                     + _fitted_text(fitted))
    return True


def _show_tracks(interface) -> list:
    """Every track playing a file, each made of pieces (made so first)"""
    project = interface.project
    targets = []
    for t in list(project.tracks):
        if pieces.is_pieced(t):
            targets.append(t)
        elif (not t.is_bus and not t.is_monitor and t.file
              and not pieces.is_pieced(project.folded_into(t))):
            pieces.make_pieced(project, t)
            targets.append(t)
    return targets


def _others(interface, targets: list) -> list:
    """The tracks (buses, the master mix) which a change to the whole show
    does not cut: only their own fades follow it"""
    project = interface.project
    return [t for t in project.all_tracks()
            if t not in targets and project.folded_into(t) not in targets]


def _fitted_text(fitted: Optional[float]) -> str:
    """What the fitting of a join did, for the status line"""
    if not fitted:
        return ""
    return (f"; the join fitted: what follows {abs(fitted) * 1000:.1f} ms "
            f"{'later' if fitted > 0 else 'earlier'}")


def copy_show(interface, track=None) -> bool:
    """:copy-show: the passage from the current marker to the next played
    again at another marker (asked; "end": after everything), in every
    track playing a file: what was from there on plays later, the markers
    with it, a marker named after the passage's at the copy's start; both
    joins fitted"""
    passage = _passage(interface)
    if passage is None:
        return True
    start, end = passage
    project = interface.project
    name = interface.current_marker().name
    following = [m for m in project.markers if m.time > start]
    initial = str(min(following, key=lambda m: m.time).number)

    def parse(text):
        text = text.strip().lower()
        if text in ("end", "e"):
            return "end", None
        try:
            marker = project.get_marker(int(text.lstrip("m")))
        except ValueError:
            return None, "A marker number, or end"
        if marker is None:
            return None, f"No marker {text}"
        if start + 1e-6 < marker.time < end - 1e-6:
            return None, "Not inside the passage copied"
        return marker.time, None

    def done(text):
        target = parse(text)[0]
        if target == "end":
            # (a file that cannot be read has no end known)
            resolve = _resolve(interface)
            ends = [pieces.span(t, resolve)[1] for t in project.file_tracks if t.file]
            target = max((e for e in ends if e != float("inf")), default=None)
            if target is None:
                interface.notice("No track's file can be read: where the end is is not known")
                return
        if _in_a_fade(interface, project.tracks, start, end, target):
            return
        targets = _show_tracks(interface)
        _copy_show_to(interface, targets, start, end, target, name)

    interface.prompt_text(f"Copy {format_time(start)} to {format_time(end)} to marker "
                          "(number, or end)", done, initial=initial, prompt="To: ",
                          validate=lambda text: parse(text)[1], value=True)
    return True


def _copy_show_to(interface, targets: list, start: float, end: float, target: float,
                  name: str):
    project, resolve = interface.project, _resolve(interface)
    length = end - start
    for bus in targets:
        pieces.copy_passage(project, bus, start, end, target, resolve)
    for track in _others(interface, targets):
        pieces.open_fades(track, target, length)
    # The markers from the target on: later, their automation with them
    # (the latest first: none passes another; marker 0, the start, stays)
    refresh = []
    for marker in sorted((m for m in project.markers if m.time >= target - 1e-6 and m.number != 0),
                         key=lambda m: -m.time):
        refresh += project.move_marker(marker, marker.time + length)
    interface.param_service.refresh_automations(refresh)
    interface.add_marker(f"{name} copy", target)
    fitted = [pieces.fit_show_join(project, targets, time, resolve)
              for time in (target, target + length)]
    text = "; ".join(_fitted_text(f)[2:].replace("the join", f"join {i + 1}")
                     for i, f in enumerate(fitted) if f)
    _done(interface, f"The show: {format_time(start)} to {format_time(end)} played again at "
                     f"{format_time(target)}, what follows {length:.3f} s later"
                     + (f"; {text}" if text else ""))
    return True


def take_offset(interface, target, path: str) -> Optional[float]:
    """Where a take recorded for the track plays (its takes list), None
    if the file is not one of them"""
    for track in [target] + pieces.pieces(interface.project, target, _resolve(interface)):
        for take in track.takes:
            if take['file'] == path:
                return float(take['offset'])
    return None


def comp_here(interface, track) -> bool:
    """:comp: the passage from the current marker to the next played from
    another take: chosen among the other tracks playing a file (a take
    recorded alongside, at its own time: its offset), or another file
    from the file browser (a take recorded for the track at its own
    time, else at the time of the piece it replaces: the same
    performance, recorded alongside)"""
    passage = _passage(interface)
    if passage is None:
        return True
    target = owner(interface, track)
    if target is None:
        interface.notice("Only a track playing a file can be comped")
        return True
    project = interface.project
    start, end = passage
    span_text = f"{format_time(start)} to {format_time(end)}"
    if _in_a_fade(interface, [target], start, end):
        return True

    def comp_from(file: str, offset: Optional[float]):
        nonlocal target
        target = _pieced(interface, track)
        resolve = _resolve(interface)
        if offset is None:
            offset = take_offset(interface, target, file)
        if offset is None:
            under = pieces.piece_at(project, target, start, resolve)
            offset = under.offset if under is not None else 0.0
        pieces.comp(project, target, start, end, file, offset, resolve)
        _done(interface, f"{target.name}: {span_text} from {file}")

    _choose_take(interface, target, f"{target.name}, {span_text}: from which take?",
                 comp_from, "Not comped")
    return True


def _choose_take(interface, target, title: str, use, cancelled_text: str):
    """A take chosen for a track: one of the other tracks playing a file
    (use(its file, its offset)), or another file from the file browser
    (use(the file, None))"""
    from .file_utils import is_audio_file, select_file_interactive, validate_audio_file
    from .modes.track import project_relative
    from .widgets.selector import GenericSelector
    project = interface.project

    def browse():
        select_file_interactive(
            interface=interface, title=title,
            file_filter=is_audio_file, validator=validate_audio_file,
            on_success=lambda path: use(project_relative(project, path), None),
            on_cancel=lambda: setattr(interface, 'status_message', cancelled_text))

    # The other tracks playing a file (not this one's pieces)
    mine = set(id(p) for p in pieces.pieces(project, target, _resolve(interface))) \
        if pieces.is_pieced(target) else {id(target)}
    others = [t for t in project.tracks
              if not t.is_bus and not t.is_monitor and t.file and id(t) not in mine
              and not pieces.is_pieced(project.folded_into(t))]
    if not others:
        browse()
        return

    # (the selector deals in strings: the rows by their index, the last
    # one the browser)
    labels = [f"{t.name}: {t.file}, at {format_time(t.offset)}" for t in others]
    labels.append("Another file...")

    def items(text: str):
        words = text.lower().split()
        return [(label, f"\x00{i}") for i, label in enumerate(labels)
                if all(w in label.lower() for w in words)]

    def chosen(value):
        interface.mode_manager.pop_mode()
        i = int(value[1:])
        if i == len(others):
            browse()
        else:
            use(others[i].file, others[i].offset)

    def cancelled():
        interface.mode_manager.pop_mode()
        interface.status_message = cancelled_text

    interface.mode_manager.push_mode(GenericSelector(
        interface=interface, title=title,
        get_items=items, on_select=chosen, on_cancel=cancelled, prompt="Filter: "))


def insert_here(interface, track) -> bool:
    """:insert-take: a take played whole at the position heard, what follows
    later by its length: chosen among the other tracks playing a file, or
    another file (a sentence read again after the end, say, put where the
    old one was taken out; its silences then cut away)"""
    target = owner(interface, track)
    if target is None:
        interface.notice("Only a track playing a file can take an insert")
        return True
    project = interface.project
    time = interface.controller.current_position
    if _in_a_fade(interface, [target], time):
        return True

    def insert_from(file: str, offset):
        resolve = _resolve(interface)
        path = file if Path(file).is_absolute() else str(
            (project.filepath.parent if project.filepath else Path.cwd()) / file)
        length = pieces.file_seconds(path)
        if not length:
            interface.notice(f"{file} cannot be read")
            return
        target_ = _pieced(interface, track)
        pieces.insert(project, target_, time, file, length, resolve)
        _done(interface, f"{target_.name}: {file} inserted at {format_time(time)}, "
                         f"what follows {length:.3f} s later")

    _choose_take(interface, target, f"Insert into {target.name} at {format_time(time)}: "
                 "which take?", insert_from, "Nothing inserted")
    return True


def fades_text(piece) -> str:
    """Its fades, for its line: "in 10 ms, out 10 ms\""""
    parts = []
    for kind, word in ((FADE_IN, "in"), (FADE_OUT, "out")):
        effect = pieces.fade(piece, kind)
        if effect is not None:
            param = effect.get_parameter("length-ms")
            parts.append(f"{word} {param._base_value:g} ms" if param else word)
    return ", ".join(parts)


def fit_join(interface, piece) -> bool:
    """:fit-join: the piece's audio slid, within 20 ms, to where it best
    continues the piece before it at their join (its fades kept: the join
    stays); once, changed afterwards as its offset is"""
    bus = interface.project.folded_into(piece)
    if not pieces.is_pieced(bus):
        return True
    moved = pieces.fit_join(interface.project, bus, piece, _resolve(interface))
    if moved is None:
        interface.notice(f"{piece.name}: no piece before it to fit to, or no match")
        return True
    _done(interface, f"{piece.name}: its sound moved {moved * 1000:+.1f} ms to continue the "
                     "piece before it (its offset: f tunes it by ear)")
    return True


def place_here(interface, piece, copy: bool) -> bool:
    """:move-here, :copy-here: the piece (or a copy of it) starts at the
    position heard, its fades with it"""
    bus = interface.project.folded_into(piece)
    if not pieces.is_pieced(bus):
        return True
    time = interface.controller.current_position
    new = pieces.place(interface.project, bus, piece, time, _resolve(interface), copy)
    _done(interface, f"{new.name}{' (a copy)' if copy else ''} starts at {format_time(time)}")
    return True


# Around a join heard: a second before it, a second after
JOIN_HEARD = 1.0


def hear_join(interface, piece) -> bool:
    """:hear-join: the join at the piece's start repeated, a second before
    it to a second after (r plays on, as any repeat)"""
    bus = interface.project.folded_into(piece)
    if not pieces.is_pieced(bus):
        return True
    start = pieces.span(piece, _resolve(interface))[0]
    hotkeys = interface.mode_manager.global_hotkeys
    return hotkeys._repeat(max(0.0, start - JOIN_HEARD), start + JOIN_HEARD)


def link_fades(interface, track) -> bool:
    """:link-fades: the lengths of all the track's fades linked, the first
    piece's for all: one length for its joins, a track's default (Shift+L
    on one unlinks it: a join of its own).  Again: the fades made since
    join them."""
    from . import links
    from .fades import LENGTH
    target = owner(interface, track)
    if target is None or not pieces.is_pieced(target):
        interface.notice("Only a track made of pieces has fades to link")
        return True
    project = interface.project
    found = []
    for piece in pieces.pieces(project, target, _resolve(interface)):
        for kind in (FADE_IN, FADE_OUT):
            effect = pieces.fade(piece, kind)
            if effect is not None and effect.get_parameter(LENGTH) is not None:
                found.append((piece, effect, effect.get_parameter(LENGTH)))
    if len(found) < 2:
        interface.notice(f"{target.name}: fewer than two fades to link")
        return True
    first = found[0]
    added = 0
    for member in found[1:]:
        group = links.group_of(project, first[2])
        if group is not None and group.member(member[2]) is not None:
            continue
        if links.group_of(project, member[2]) is not None:
            continue            # (in another group: left as it is)
        links.link(project, first, member, 1.0, 0.0, keep_here=True)
        added += 1
    group = links.group_of(project, first[2])
    if group is not None:
        for m in group.members:
            interface.param_service.refresh(m.track, m.effect, m.param)
    length = first[2]._base_value
    interface.project.dirty = True
    interface.status_message = (f"{target.name}: {added} fades linked, {length:g} ms each"
                                if added else f"{target.name}: its fades are linked already")
    return True


def unpiece(interface, track) -> bool:
    """:unpiece: a track made of one piece a plain track again (its
    effects, fades included, and its volume kept)"""
    target = owner(interface, track)
    if target is None or not pieces.is_pieced(target):
        interface.notice("Only a track made of pieces can be made whole again")
        return True
    refusal = pieces.unpiece_refusal(interface.project, target, _resolve(interface))
    if refusal:
        interface.notice(f"{target.name}: {refusal}")
        return True
    pieces.unpiece(interface.project, target, _resolve(interface))
    _done(interface, f"{target.name}: a plain track again, playing {target.file}")
    return True


def tune_join(interface, piece) -> bool:
    """:tune-join: the piece's join with the one before, moved by ear
    (see modes/join.py)"""
    bus = interface.project.folded_into(piece)
    if not pieces.is_pieced(bus):
        return True
    resolve = _resolve(interface)
    start = pieces.span(piece, resolve)[0]
    before = [p for p in pieces.pieces(interface.project, bus, resolve)
              if p is not piece and abs(pieces.span(p, resolve)[1] - start) < pieces.SAME_CUT]
    if not before or pieces.fade(piece, FADE_IN) is None:
        interface.notice(f"{piece.name}: no piece before it meeting it")
        return True
    from .modes.join import JoinTuneMode
    interface.mode_manager.push_mode(JoinTuneMode(interface, bus, before[0], piece))
    return True


def tune_show_join(interface, track=None) -> bool:
    """:tune-show-join: the join of the show at the marker reached (a cut
    or a copy of the whole show), slid by ear (see modes/join.py)"""
    if interface.project is None:
        interface.notice("No project loaded")
        return True
    marker = interface.current_marker()
    project, resolve = interface.project, _resolve(interface)
    buses = [t for t in project.tracks if pieces.is_pieced(t)]
    if marker is None or not pieces.joins_at(project, buses, marker.time, resolve):
        interface.notice("Go to a marker where the whole song was cut or copied first "
                         "(:cut-show, :copy-show)")
        return True
    from .modes.join import ShowJoinTuneMode
    interface.mode_manager.push_mode(ShowJoinTuneMode(interface, buses, marker.time))
    return True


def comp_scene(interface, track) -> bool:
    """:comp-scene: every passage where a scene is used (its stretches,
    from their marker until theirs) played from another take: the talks
    of a concert from the raw recording, its songs from a cleaned one"""
    target = owner(interface, track)
    if target is None:
        interface.notice("Only a track playing a file can be comped")
        return True
    project = interface.project
    scenes = [s for s in project.scenes
              if any(st.scene is s for st in project.stretches)]
    if not scenes:
        interface.notice("No scene is used yet: apply one with Shift+S first")
        return True
    from .widgets.selector import GenericSelector

    def uses(scene):
        return sorted((st for st in project.stretches if st.scene is scene),
                      key=lambda st: st.start.time)

    labels = [f"{s.name} ({len(uses(s))} uses)" for s in scenes]

    def items(text: str):
        words = text.lower().split()
        return [(label, f"\x00{i}") for i, label in enumerate(labels)
                if all(w in label.lower() for w in words)]

    def chosen(value):
        interface.mode_manager.pop_mode()
        scene = scenes[int(value[1:])]
        if _in_a_fade(interface, [target], *(t for st in uses(scene)
                                             for t in (st.start.time, st.end_time))):
            return

        def comp_from(file: str, offset: Optional[float]):
            bus = _pieced(interface, track)
            resolve = _resolve(interface)
            # (a stretch to the end: the last piece's, else the take's; the
            # track may have no piece left, or a file that cannot be read)
            ends = [pieces.span(p, resolve)[1] for p in pieces.pieces(project, bus, resolve)]
            last = max((e for e in ends if e != float("inf")), default=float("inf"))
            path = file if Path(file).is_absolute() else str(
                (project.filepath.parent if project.filepath else Path.cwd()) / file)
            length = pieces.file_seconds(path)
            done = 0
            for stretch in uses(scene):
                start, end = stretch.start.time, min(stretch.end_time, last)
                at = offset
                if at is None:
                    at = take_offset(interface, bus, file)
                if at is None:
                    under = pieces.piece_at(project, bus, start, resolve)
                    at = under.offset if under is not None else 0.0
                if end == float("inf") and length:
                    end = at + length
                if end <= start or end == float("inf"):
                    continue
                pieces.comp(project, bus, start, end, file, at, resolve)
                done += 1
            _done(interface, f"{bus.name}: {done} passage{'s' if done != 1 else ''} of {scene.name} from {file}")

        _choose_take(interface, target, f"{target.name}, every {scene.name}: from which take?",
                     comp_from, "Not comped")

    def cancelled():
        interface.mode_manager.pop_mode()
        interface.status_message = "Not comped"

    interface.mode_manager.push_mode(GenericSelector(
        interface=interface, title=f"{target.name}: comp where which scene is used?",
        get_items=items, on_select=chosen, on_cancel=cancelled, prompt="Filter: "))
    return True
