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

from . import links, pieces
from .fades import FADE_IN, FADE_OUT, TIME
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


def no_longer_linked(interface) -> str:
    """After pieces changed: the linked joins which are no longer the same
    taken out of their groups, and that said"""
    left = pieces.unlink_moved(interface.project)
    return f"; no longer linked: {', '.join(t.name for t in left)}" if left else ""


def _done(interface, text: str):
    """After a change to pieces: the engine given the tracks again, the
    screens following their tracks (pieces added before them move them;
    the change may come after the screen's key, from a selector)"""
    interface.project.dirty = True
    text += no_longer_linked(interface)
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
    kind = FADE_OUT if end else FADE_IN
    heard = pieces.piece_at(interface.project, target, time, _resolve(interface))
    effect = pieces.fade(heard, kind) if heard is not None else None
    if effect is not None:
        gone = pieces.none_left(interface.project, [effect],
                                time - pieces.span(heard, _resolve(interface))[end],
                                _resolve(interface), linked_only=True)
        if gone is not None:
            interface.notice(f"Nothing would be left of {gone.name}, linked with this one: "
                             "unlink their joins first (:link-join)")
            return True
    piece = pieces.trim(interface.project, target, time, _resolve(interface), end)
    if piece is None:
        interface.notice(f"{target.name}: nothing would be left of the piece at {format_time(time)}")
        return True
    # (the fades linked with the one moved: with it)
    effect = pieces.fade(piece, kind)
    links.sync(interface.project, effect.get_parameter(TIME[effect.effect_id]), lambda *_: None)
    linked = pieces.linked_fades(interface.project, [effect])
    also = f", linked {pieces.owners_text(interface.project, linked)} too" if linked else ""
    _done(interface, f"{piece.name} {'ends' if end else 'starts'} at {format_time(time)}{also}")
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


def _passage(interface, marker=None):
    """(start, end): from the current marker (or this one) to the next one;
    None (said why) without two"""
    if interface.project is None:
        interface.notice("No project loaded")
        return None
    marker = marker or interface.current_marker()
    later = [m for m in interface.project.markers if marker is not None and m.time > marker.time + pieces.SAME_CUT]
    if marker is None or not later:
        interface.notice("Go between two markers first: the passage is from the marker "
                         "reached to the next")
        return None
    return marker.time, min(m.time for m in later)


def _sound_end(interface) -> float:
    """Where the last file played ends (0: none that can be read).  The
    project's length is a second more with pieces: what is read beyond
    their fades."""
    resolve = _resolve(interface)
    ends = [pieces.span(t, resolve)[1] for t in interface.project.file_tracks if t.file]
    return max((e for e in ends if e != float("inf")), default=0.0)


def _known_end(interface) -> float:
    """The same, 0 if a file is missing: where the project ends is not
    known"""
    return 0.0 if interface.controller.tracks_missing() else _sound_end(interface)


def choose_passage(interface, what: str, done) -> bool:
    """A passage chosen by ear (widgets/place.py): where it starts, at first
    the marker reached, then where it ends, at first the next marker.
    done(start, end, listening), in seconds; listening.put_back() goes back
    to where the playback was.  what: "cut", "play again"..."""
    from .widgets.place import Listening, PlaceListener
    ui, project = interface, interface.project
    if project is None:
        ui.notice("No project loaded")
        return True
    length = _known_end(ui)
    listening = Listening(ui)

    def cancelled():
        ui.status_message = "Cancelled: nothing changed"

    def past_the_end(time):
        if length and time >= length - pieces.SAME_CUT:
            return f"The project ends at {format_time(length)}"

    def started(place):
        start = place.time
        following = [m for m in project.markers if m.time > start + pieces.SAME_CUT]
        own = f"The end of the project, at {format_time(length)}" if length else None
        if not following and own is None:
            listening.put_back()
            ui.notice("Make a marker where the passage ends first")
            return
        ui.mode_manager.push_mode(PlaceListener(
            ui, f"The end of the passage to {what}, from {format_time(start)}",
            lambda end: done(start, length if end is None else end.time, listening), cancelled,
            current=min(following, key=lambda m: (m.time, m.number), default=None),
            after=start, own=own, own_end=True, end=length, listening=listening))

    ui.mode_manager.push_mode(PlaceListener(
        ui, f"The start of the passage to {what}", started, cancelled,
        current=ui.current_marker(), refuse=past_the_end, listening=listening))
    return True


def splice_out(interface, track) -> bool:
    """:splice-out: a passage taken out of the track, what follows played
    earlier"""
    if owner(interface, track) is None:
        return _pieced(interface, track) is None    # (said why)

    def done(start, end, listening):
        if interface.index_of_track(track) is None:
            interface.notice("This track is gone")
            return
        if _in_a_fade(interface, [owner(interface, track)], start, end):
            listening.put_back()
            return
        target = _pieced(interface, track)
        pieces.splice(interface.project, target, start, end, _resolve(interface))
        if listening.moved or listening.paused:
            interface.controller.seek(start)
        _done(interface, f"{target.name}: {format_time(start)} to {format_time(end)} taken out, "
                         f"what follows plays {end - start:.3f} s earlier")
    return choose_passage(interface, "take out", done)


def cut_show(interface, track=None) -> bool:
    """:cut-show: a passage taken out of the whole show: of every track
    playing a file (each made of pieces), the markers from its end on
    earlier with it (one there then where the passage started, beside the
    one there)"""
    def done(start, end, listening):
        if _in_a_fade(interface, interface.project.tracks, start, end):
            listening.put_back()
            return
        _cut_show(interface, start, end)
    return choose_passage(interface, "cut", done)


def _cut_show(interface, start: float, end: float):
    from . import passages
    project, resolve = interface.project, _resolve(interface)
    ctl = interface.controller
    position = ctl.current_position
    to_end = 0.0 < _known_end(interface) <= end + pieces.SAME_CUT
    targets = _show_tracks(interface)
    for bus in targets:
        pieces.splice(project, bus, start, end, resolve)
    for track in _others(interface, targets):
        pieces.close_fades(track, start, end)
    # The markers, the automation and the stretches
    inside, gone, refresh = passages.cut(project, start, end, to_end)
    links.all_in_step(project)
    interface.param_service.refresh_automations(refresh)
    fitted = pieces.fit_show_join(project, targets, start, resolve)
    # (what was heard is still, or if it is gone, what follows)
    if position > start:
        ctl.seek(max(start, position - (end - start)))
    _done(interface, f"The show: {format_time(start)} to {format_time(end)} taken out of "
                     f"{len(targets)} tracks, what follows {end - start:.3f} s earlier"
                     + _also(inside, gone, "there with it")
                     + _fitted_text(fitted))


def _also(markers: int, stretches: int, how: str) -> str:
    """The markers and stretches of a passage, for the status line"""
    also = [f"{n} {what}{'' if n == 1 else plural}" for n, what, plural in
            ((markers, "marker", "s"), (stretches, "stretch", "es")) if n]
    return f", {' and '.join(also)} {how}" if also else ""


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
    """:copy-show: a passage played again at another place (chosen too, at
    first right after it), in every track playing a file: what was from
    there on plays later, the markers with it, a marker named after the
    passage's at the copy's start, those inside copied with what they
    automate; both joins fitted"""
    from .project import Moment
    from .widgets.place import PlaceListener
    project = interface.project

    def passage(start, end, listening):
        reached = [m for m in project.markers if m.time <= start + pieces.SAME_CUT]
        name = max(reached, key=lambda m: (m.time, m.number)).name

        def inside(time):
            if start + pieces.SAME_CUT < time < end - pieces.SAME_CUT:
                return f"{format_time(time)} is inside the passage to play again"

        def chosen(place):
            target = place.time if place is not None else None
            if target is None:
                # (a passage may go on after the sound, to a marker there)
                target = _sound_end(interface)
                if not target:
                    interface.notice("No track's file can be read: where the end is is not known")
                    return
                target = target if end < target else end
            if _in_a_fade(interface, project.tracks, start, end, target):
                listening.put_back()
                return
            _copy_show_to(interface, _show_tracks(interface), start, end, target, name)

        def cancelled():
            interface.status_message = "Cancelled: nothing changed"
        length = _known_end(interface)
        length = max(length, end) if length else length
        after_all = length and end >= length - pieces.SAME_CUT
        here = min((m for m in project.markers if abs(m.time - end) <= pieces.SAME_CUT),
                   key=lambda m: m.number, default=Moment(end))
        interface.mode_manager.push_mode(PlaceListener(
            interface, f"Where to play {format_time(start)} to {format_time(end)} again",
            chosen, cancelled, current=None if after_all else here, refuse=inside,
            own=f"After everything, at {format_time(length)}" if length else None,
            own_end=True, end=length, listening=listening))
    return choose_passage(interface, "play again", passage)


def _copy_show_to(interface, targets: list, start: float, end: float, target: float,
                  name: str):
    from . import passages
    project, resolve = interface.project, _resolve(interface)
    length = end - start
    at_the_end = 0.0 < _known_end(interface) <= target + pieces.SAME_CUT
    for bus in targets:
        pieces.copy_passage(project, bus, start, end, target, resolve)
    for track in _others(interface, targets):
        pieces.open_fades(track, target, length)
    # The markers from the target on: later, their automation with them;
    # those of the passage copied (marker 0, the start, stays)
    top, inside, stretches, refresh = passages.copy(project, start, end, target, name, resolve,
                                                    at_the_end)
    interface.last_marker_jump, interface.last_marker_jump_time = top, target
    links.all_in_step(project)
    interface.param_service.refresh_automations(refresh)
    fitted = [pieces.fit_show_join(project, targets, time, resolve)
              for time in (target, target + length)]
    text = "; ".join(_fitted_text(f)[2:].replace("the join", f"join {i + 1}")
                     for i, f in enumerate(fitted) if f)
    _done(interface, f"The show: {format_time(start)} to {format_time(end)} played again at "
                     f"{format_time(target)}, what follows {length:.3f} s later"
                     + _also(inside, stretches, "copied with it")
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
    """:comp: a passage played from another take, chosen by ear
    (modes/takes.py)"""
    if owner(interface, track) is None:
        interface.notice("Only a track playing a file can be comped")
        return True

    def done(start, end, listening):
        target = owner(interface, track) if interface.index_of_track(track) is not None else None
        if target is None:
            interface.notice("This track is gone")
            return
        if _in_a_fade(interface, [target], start, end):
            listening.put_back()
            return
        from .modes.takes import TakesMode
        TakesMode(interface, target, start, end).open()
    return choose_passage(interface, "play from another take", done)


def recording_folder(interface, target, time: float) -> Optional[str]:
    """Where the file browser starts for a track: the folder of the
    recording it plays at a time, or if none plays there, of its first
    one; the project's folder if that one is gone"""
    project, resolve = interface.project, _resolve(interface)
    playing = target
    if pieces.is_pieced(target):
        playing = pieces.piece_at(project, target, time, resolve) \
            or next(iter(pieces.pieces(project, target, resolve)), None)
    folder = Path(resolve(playing)).parent if playing is not None else None
    if folder is None or not folder.is_dir():
        folder = project.filepath.parent if project.filepath else None
    return str(folder) if folder is not None else None


def _choose_take(interface, target, title: str, use, cancelled_text: str, time: float):
    """A take chosen for a track: one of the other tracks playing a file
    (use(its file, its offset)), or another file from the file browser
    (use(the file, None)), from the folder of what the track plays at a
    time"""
    from .file_utils import is_audio_file, select_file_interactive, validate_audio_file
    from .modes.takes import track_label
    from .modes.track import project_relative
    from .widgets.selector import choose
    project = interface.project

    def picked(path):
        file = project_relative(project, path)
        interface.controller.file_chosen(file)
        use(file, None)

    def browse():
        select_file_interactive(
            interface=interface, title=title,
            file_filter=is_audio_file, validator=validate_audio_file,
            initial_dir=recording_folder(interface, target, time), on_success=picked,
            on_cancel=lambda: setattr(interface, 'status_message', cancelled_text))

    # The other tracks playing a file (not this one's pieces)
    mine = set(id(p) for p in pieces.pieces(project, target, _resolve(interface))) \
        if pieces.is_pieced(target) else {id(target)}
    others = [t for t in project.tracks
              if not t.is_bus and not t.is_monitor and t.file and id(t) not in mine
              and not interface.controller.file_missing(t)
              and not pieces.is_pieced(project.folded_into(t))]
    if not others:
        browse()
        return
    choose(interface, title, [(track_label(interface, t), (t.file, t.offset)) for t in others]
           + [("Another file...", None)],
           lambda take: use(*take) if take is not None else browse(), cancelled_text)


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
                 "which take?", insert_from, "Nothing inserted", time)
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
    continues the piece before it at their join (the join stays where it
    is); once, changed afterwards as its offset is.  The same sound on both
    sides: fades that keep its level (pieces.even_join)"""
    bus = interface.project.folded_into(piece)
    if not pieces.is_pieced(bus):
        return True
    moved = pieces.fit_join(interface.project, bus, piece, _resolve(interface))
    if moved is None:
        interface.notice(f"{piece.name}: no piece before it to fit to, or no match")
        return True
    evened = pieces.even_join(interface.project, bus, piece, _resolve(interface))
    _done(interface, f"{piece.name}: its sound moved {moved * 1000:+.1f} ms to continue the "
                     "piece before it (its offset: f tunes it by ear)"
                     + ("; the same sound on both sides: S-curve fades" if evened else ""))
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
    added, elsewhere = 0, 0
    for member in found[1:]:
        group = links.group_of(project, first[2])
        if group is not None and group.member(member[2]) is not None:
            continue
        if links.group_of(project, member[2]) is not None:
            elsewhere += 1      # (in another group: left as it is)
            continue
        links.link(project, first, member, 1.0, 0.0, keep_here=True)
        added += 1
    group = links.group_of(project, first[2])
    if group is not None:
        for m in group.members:
            interface.param_service.refresh(m.track, m.effect, m.param)
    length = first[2]._base_value
    interface.project.dirty = True
    # (with other tracks', by :link-join: two groups are not merged)
    others = f"{elsewhere} fade{'s' if elsewhere > 1 else ''} left out, linked with others already"
    interface.status_message = f"{target.name}: " + (
        f"{added} fade{'s' if added > 1 else ''} linked, {length:g} ms each"
        + (f"; {others}" if elsewhere else "") if added
        else others if elsewhere else "its fades are linked already")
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


def link_join(interface, piece) -> bool:
    """:link-join: the piece's join with the one before linked with those
    of other tracks at the same place, ticked in a list (those linked
    already are ticked; unticked: taken out): its two fades' times and
    lengths, so that they move together (:tune-join, or any of the values
    changed)"""
    from .widgets.selector import choose_several
    project, resolve = interface.project, _resolve(interface)
    bus = project.folded_into(piece)
    if not pieces.is_pieced(bus):
        return True
    before = pieces.join_at(project, bus, piece, resolve)
    here = pieces.join_values(before, piece) if before is not None else []
    if len(here) < 4:
        interface.notice(f"{piece.name}: no piece before it to have a join with")
        return True
    time = format_time(pieces.span(piece, resolve)[0])
    rows = [(track.name, (track, pieces.join_values(*join)))
            for track, *join in pieces.same_joins(project, bus, before, piece, resolve)]
    rows = [row for row in rows if len(row[1][1]) == 4]
    if not rows:
        interface.notice(f"No other track has a join like this one at {time}")
        return True
    linked = {i for i, (_, (_, there)) in enumerate(rows) if _joined(project, here, there)}

    def chosen(ticked):
        # (deleted while the list was open, by remote control)
        tracks = project.all_tracks()
        if before not in tracks or piece not in tracks:
            interface.notice(f"{bus.name}: this join is gone")
            return
        gone = {i for i, (_, (_, there)) in enumerate(rows)
                if any(m[0] not in tracks for m in there)}
        ticked = ticked - gone
        out = sorted(linked - ticked - gone)
        for i in out:
            for _, b in _shared(project, here, rows[i][1][1]):
                links.take_out(project, b[2])
        kept, refused = False, []
        for i in sorted(ticked - linked):
            name, (_, there) = rows[i]
            if _joined(project, here, there):
                continue            # (it came with one it was linked with)
            lengths = _link_joins(interface, here, there)
            if lengths is None:
                refused.append(name)
            else:
                kept = kept or not lengths
        pieces.note_joins(project)
        said = []
        # (the time of the join: what it always links)
        group = links.group_of(project, here[0][2])
        if group is not None:
            said.append(f"linked with {pieces.owners_text(project, group.others(here[0][2]))}")
        if out:
            said.append(f"no longer {'' if group is not None else 'linked '}with "
                        + ", ".join(rows[i][0] for i in out))
        if kept:
            said.append("not the fades' lengths, linked by :link-fades")
        if refused:
            said.append(f"not with {', '.join(refused)}, linked with others already")
        if gone:
            said.append(f"not with {', '.join(rows[i][0] for i in sorted(gone))}, gone")
        interface.status_message = f"{bus.name}: its join at {time} " + "; ".join(said)

    choose_several(interface, f"Link the join of {bus.name} at {time} with", rows, linked,
                   chosen, "Links unchanged")
    return True


def _joined(project, here: list, there: list) -> bool:
    """Whether two joins move together: both their times linked"""
    return sum(a[2].name != "length-ms" for a, _ in _shared(project, here, there)) == 2


def _shared(project, here: list, there: list) -> list:
    """The values of two joins already linked with each other"""
    found = []
    for a, b in zip(here, there):
        group = links.group_of(project, a[2])
        if group is not None and group.member(b[2]) is not None:
            found.append((a, b))
    return found


def _link_joins(interface, here: list, there: list) -> Optional[bool]:
    """The four values of a join linked with another's, each with its own:
    whether the lengths are too, or None if nothing can be (both joins are
    linked with others already)"""
    project = interface.project

    def one_length(param) -> bool:
        """Linked with other fades of its own track (:link-fades)"""
        group = links.group_of(project, param)
        owners = [project.folded_into(m.track) for m in group.members] if group else []
        return len(set(map(id, owners))) < len(owners)

    todo, apart, kept = [], {}, True
    for a, b in zip(here, there):
        ga, gb = links.group_of(project, a[2]), links.group_of(project, b[2])
        together = ga is not None and ga is gb      # (one side linked already)
        if a[2].name == "length-ms" and (together or one_length(a[2]) or one_length(b[2])
                                         or (ga and gb)):
            # (of two lengths, their middles are what stays together)
            half = (b[2]._base_value - a[2]._base_value) / 2000
            apart[a[1]] = round(-half if a[1].effect_id == FADE_IN else half, 9)
            kept = kept and together
            continue
        if together:
            continue
        if ga is not None and gb is not None:
            return None
        todo.append((a, b))
    # (all of them linked before any is refreshed: a length changed moves
    # its fade's time)
    groups = [links.link(project, a, b, 1.0,
                         0.0 if a[2].name == "length-ms" else apart.get(a[1], 0.0), keep_here=True)
              for a, b in todo]
    for group in groups:
        for m in group.members:
            interface.param_service.refresh(m.track, m.effect, m.param)
    return kept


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
    from .widgets.selector import choose

    def uses(scene):
        return sorted((st for st in project.stretches if st.scene is scene),
                      key=lambda st: st.start.time)

    def chosen(scene):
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
                     comp_from, "Not comped", uses(scene)[0].start.time)

    choose(interface, f"{target.name}: comp where which scene is used?",
           [(f"{s.name} ({len(uses(s))} uses)", s) for s in scenes], chosen, "Not comped")
    return True
