# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Choosing a take by ear (:comp): what a passage can be played from, each
heard in place as soon as it is selected (docs/technical/PIECES_DESIGN.md,
Comping)"""

import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .. import pieces
from ..keyboard import with_letters
from ..interface import format_time
from ..project import Track
from ..screen import Page
from .base import KeyBinding, Mode


def when_text(then: float, now: Optional[float] = None) -> str:
    """How long ago, or when: "3 min 50 s ago", "yesterday at 14:23:55",
    "3 days ago at 12:55:03", "on 2026-11-02 at 09:12:40\""""
    now = time.time() if now is None else now
    ago = now - then
    if 0 <= ago < 60:
        return f"{int(ago)} s ago"
    if 0 <= ago < 3600:
        return f"{int(ago) // 60} min {int(ago) % 60} s ago"
    at = datetime.fromtimestamp(then)
    days = (datetime.fromtimestamp(now).date() - at.date()).days
    day = {0: "today", 1: "yesterday"}.get(
        days, f"{days} days ago" if 1 < days < 7 else f"on {at:%Y-%m-%d}")
    return f"{day} at {at:%H:%M:%S}"


def recorded_at(take: dict, path: str) -> Optional[float]:
    """When a take was recorded: as the project says, else its file's date
    (a take from before the project kept it); None if neither is known"""
    try:
        then = datetime.fromisoformat(take['recorded']).timestamp()
        datetime.fromtimestamp(then)    # (one it can be written as)
        return then
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return None


@dataclass
class Sound:
    """What the passage can be played from.  No file: as it is, when that
    is not one sound"""
    label: str
    file: Optional[str] = None
    offset: float = 0.0
    now: bool = False           # what it plays as the screen opens
    broken: bool = False        # cannot be played, as was found


def _by_number(file: str) -> list:
    """Takes in the order recorded: their numbers as numbers"""
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", file)]


def track_label(interface, track) -> str:
    """Another track, as a sound to take: its name, when it was recorded
    if it is a take, else its file's name"""
    path = interface.controller._resolve_file(track)
    take = next((t for t in track.takes if t['file'] == track.file), None)
    when = recorded_at(take, path) if take is not None else None
    return f"{track.name}, {when_text(when)}" if when is not None \
        else f"{track.name} ({Path(track.file).name})"


def sounds(interface, target, start: float, end: float) -> List[Sound]:
    """What the passage can be played from: the takes recorded for the
    track, oldest first; the other tracks playing a file; what else the
    track's pieces play.  Only what plays something there.  What it plays
    now is among them, marked, or first when it is not one sound."""
    project, ctl = interface.project, interface.controller
    resolve = ctl._resolve_file

    def path(file):
        return resolve(Track("", file))

    def reach(file, offset):
        length = pieces.file_seconds(path(file))
        return max(0.0, offset), float("inf") if length is None else offset + length

    def plays(file, offset):
        a, b = reach(file, offset)
        return a < end - pieces.SAME_CUT and b > start + pieces.SAME_CUT and Path(path(file)).exists()

    def part(file, offset):
        """What it plays of the passage, when not all"""
        a, b = reach(file, offset)
        said = ([f"from {format_time(a)}"] if a > start + pieces.SAME_CUT else []) \
            + ([f"until {format_time(b)}"] if b < end - pieces.SAME_CUT else [])
        return f", only {' '.join(said)}" if said else ""

    if pieces.is_pieced(target):
        mine = pieces.pieces(project, target, resolve)
        there = [p for p in mine if pieces.span(p, resolve)[0] < end - pieces.SAME_CUT
                 and pieces.span(p, resolve)[1] > start + pieces.SAME_CUT]
        heard = there[0] if len(there) == 1 else None
        if heard is not None:
            a, b = pieces.span(heard, resolve)
            if a > start + pieces.SAME_CUT or b < end - pieces.SAME_CUT:
                heard = None    # (it can play more of the passage)
    else:
        mine, there, heard = [target], [target], target

    out: List[Sound] = []

    def same(a, b):
        return a[0] == b[0] and abs(a[1] - b[1]) < pieces.SAME_CUT

    def add(label, file, offset):
        now = heard is not None and same((file, offset), (heard.file, heard.offset))
        if (now or plays(file, offset)) and \
                not any(same((file, offset), (s.file, s.offset)) for s in out if s.file):
            said = part(file, offset) if plays(file, offset) else ", silent here"
            out.append(Sound(label + said, file, offset, now))
            return True
        return False

    recorded = {id(t): t for track in [target] + mine for t in track.takes}.values()
    dated = [(recorded_at(t, path(t['file'])), t) for t in recorded]
    dated.sort(key=lambda d: (d[0] or 0.0, _by_number(d[1]['file'])))
    number = 1
    for when, take in dated:
        label = f"Take {number}" + (f", {when_text(when)}" if when is not None else "")
        number += add(label, take['file'], float(take['offset']))
    ours = {id(p) for p in mine}
    for t in project.tracks:
        if not t.is_bus and not t.is_monitor and t.file and id(t) not in ours \
                and not ctl.file_missing(t) and not pieces.is_pieced(project.folded_into(t)):
            add(f"Track {track_label(interface, t)}", t.file, t.offset)
    placed = {}
    for p in mine:
        if not any(abs(p.offset - x) < pieces.SAME_CUT for x in placed.setdefault(p.file, [])):
            placed[p.file].append(p.offset)
    for p in mine:
        # (a file at several places, as after a passage taken out)
        where = f", placed at {format_time(p.offset)}" if len(placed[p.file]) > 1 else ""
        add(f"This track's {Path(p.file).name}{where}", p.file, p.offset)
    if heard is None:
        what = f"{len(there)} pieces" if len(there) > 1 else "part of it silent" if there else "silent"
        out.insert(0, Sound(f"As it is ({what})", now=True))
    return out


class TakesMode(Mode):
    """What a passage can be played from, a line each: Up and Down select
    one, which takes the place of the passage at once and plays, over and
    over, from a little before it to a little after.  Enter keeps it, ESC
    puts back what was there.

    The project really is changed at each selection, as the choice would
    leave it, so that its joins and the track's effects are heard too; it
    is put back from a copy taken as the screen opens.  So the keys that
    would change something else are refused."""

    # An edit Escape puts back: undo waits (MixLabInterface.editing)
    holds_edit = "choosing a take"
    # One step for undo, as it is left (MixLabInterface.after_key)
    one_step = True

    MOVES = with_letters({'insert': -1.0, 'delete': +1.0, 'home': -8.0, 'end': +8.0,
                          'pageup': -60.0, 'pagedown': +60.0})
    # Seconds heard before the passage and after it
    AROUND = [0.0, 0.5, 1.0, 2.0, 4.0, 8.0]
    # The global keys that work here: they only change how it is heard
    LISTENING = ('s', 'm', 'backspace', 'c-left', 'c-right', 'c-up', 'c-down')

    def __init__(self, interface, target, start: float, end: float):
        from ..pieces_ui import recording_folder
        super().__init__(interface)
        self.name = "Takes"
        self.target, self.start, self.end = target, start, end
        self.sounds = sounds(interface, target, start, end)
        self.now = next(i for i, s in enumerate(self.sounds) if s.now)
        self.selected_idx = self.playing_idx = self.now
        self.piece: Optional[Track] = None      # (the one put in place)
        self.around_idx = self.AROUND.index(1.0)
        self.looping = True
        self.position = interface.controller.current_position
        self.opened = False
        # (as it is now: the takes heard replace what plays there)
        self.folder = recording_folder(interface, target, start)

    def get_key_bindings(self) -> List[KeyBinding]:
        moves = [KeyBinding(key, lambda k: self._skip(self.MOVES[k]),
                            f"{'Back' if delta < 0 else 'Forward'} "
                            f"{'1 minute' if abs(delta) == 60 else f'{abs(delta):g} s'}, within "
                            "the loop", "Listening")
                 for key, delta in self.MOVES.items()]
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "The take before, played at once", "Takes"),
            KeyBinding('down', lambda k: self._navigate(+1), "The take after, played at once", "Takes"),
            KeyBinding('enter', lambda k: self._enter(),
                       "Keep the take selected and exit; on the last line, choose a file", "Takes"),
            KeyBinding('escape', lambda k: self._cancel(), "Put back what was there and exit", "Takes"),
            KeyBinding(' ', lambda k: self._toggle_playback(), "Play/Pause", "Listening"),
            KeyBinding('r', lambda k: self._toggle_loop(), "Play over and over, or on after the passage",
                       "Listening"),
            KeyBinding('.', lambda k: self._change_around(+1), "Hear more before and after", "Listening"),
            KeyBinding(',', lambda k: self._change_around(-1), "Hear less before and after", "Listening"),
        ] + moves + [
            KeyBinding(key, lambda k: False, "(as everywhere)", "Internal") for key in self.LISTENING
        ] + [
            KeyBinding('?', lambda k: self._help(), "(help)", "Internal"),
            KeyBinding('<any>', lambda k: self._refuse(), "(ignored)", "Internal"),
        ]

    def _refuse(self) -> bool:
        self.interface.notice("Choose a take first: Enter keeps it, ESC puts back what was there")
        return True

    def _help(self) -> bool:
        from .help import HelpMode
        manager = self.interface.mode_manager
        manager.push_mode(HelpMode(self.interface, self.get_key_bindings(), [
            kb for kb in manager.global_hotkeys.get_key_bindings() if kb.key in self.LISTENING],
            self.name))
        return True

    def gone(self) -> Optional[str]:
        if self.interface.index_of_track(self.target) is None:
            return "The track is gone"
        return None

    # -- what the passage plays --------------------------------------------

    def open(self):
        """The screen shown, what the passage plays now playing"""
        from .. import history
        ui, ctl = self.interface, self.interface.controller
        # (changes made before, by a script say: not this screen's)
        ui.history.note(ui.project)
        self.before = history.history_data(ui.project)
        self.steps = self._steps()
        # A piece alone, or a probe on it: it may be taken out.  The track
        # alone instead; the probe off
        mine = pieces.pieces(ui.project, self.target, ctl._resolve_file) \
            if pieces.is_pieced(self.target) else []
        soloed, probed = ui._soloed(), (ctl.probe or (None, 0))[0]
        if any(p is soloed for p in mine):
            ctl.solo_track(self.target, True)
        if any(p is probed for p in mine):
            ui.probing = False
            ctl.set_probe(None)
        ui.mode_manager.push_mode(self)
        self._play()
        if len(self.sounds) == 1:
            self._browse()              # (nothing else to choose from)

    def _steps(self) -> tuple:
        history = self.interface.history
        return history.position, history.trimmed + len(history.steps)

    def monitors_off(self, tracks):
        """Ctrl+Space, on this screen: ESC leaves them off"""
        from ..project import uid_of
        history = self.interface.history
        self.before = history.monitors_off(self.before, {uid_of(t) for t in tracks})
        self.steps = self._steps()

    def _changed_elsewhere(self) -> bool:
        """The project was changed meanwhile (by remote control): what was
        there before cannot be put back whole without undoing that"""
        if self._steps() == self.steps:
            return False
        self.interface.notice("The project was changed by remote control meanwhile: Enter keeps "
                              "the take playing, then Ctrl+Z goes back")
        return True

    def _put_back(self) -> bool:
        """The project as the screen found it; False (said why) if it
        cannot be"""
        from .. import history
        if self.piece is None:
            return True
        if self._changed_elsewhere():
            return False
        try:
            history.restore(self.interface, self.before)
        except ValueError as e:
            self.interface.notice(f"The passage cannot be put back: {e}")
            return False
        self.piece, self.playing_idx = None, self.now
        self._follow()
        return True

    def _put_in_place(self, index: int) -> bool:
        """The passage played from one of the sounds; False (said why) if
        it cannot be"""
        from ..pieces_ui import _pieced
        sound = self.sounds[index]
        if index == self.playing_idx:
            return True
        if sound.now:
            return self._put_back()
        ui, project = self.interface, self.interface.project
        resolve = ui.controller._resolve_file
        had = self.piece
        if had is not None and ui.index_of_track(had) is None:
            self._changed_elsewhere()   # (its piece removed)
            return False
        if had is not None:
            before = had.file, had.offset
            had.file, had.offset = sound.file, sound.offset
        else:
            target = _pieced(ui, self.target)
            self.piece = pieces.comp(project, target, self.start, self.end, sound.file,
                                     sound.offset, resolve)
        project.dirty = True
        try:
            ui.controller.reload_tracks()
            sound.broken = False
        except RuntimeError as e:
            if had is not None:
                had.file, had.offset = before
                ui.controller.reload_tracks()
            else:
                self._put_back()
            sound.broken = True
            ui.notice(f"{sound.label}: cannot be played ({e})")
            return False
        self.playing_idx = index
        self._close_gone_below()
        self._follow()
        return True

    def _close_gone_below(self):
        """The screens under this one whose piece was taken out (it came
        from a piece's own screen): closed, as they would close this one
        with them"""
        stack = self.interface.mode_manager.mode_stack
        mine = stack.index(self)
        gone = next((i for i in range(1, mine) if stack[i].gone() is not None), None)
        if gone is not None:
            del stack[gone:mine]

    def _follow(self):
        """The track is the current one (s, m), wherever it is now"""
        index = self.interface.index_of_track(self.target)
        if index is not None:
            self.interface.current_track_idx = index

    # -- listening -----------------------------------------------------------

    def _region(self) -> tuple:
        around = self.AROUND[self.around_idx]
        end = self.end + around
        # (not past the project's end: the loop would be moved back whole)
        length = self.interface.controller.get_length()
        if length:
            end = min(end, max(length, self.end))
        return max(0.0, self.start - around), end

    def _play(self, at: Optional[float] = None) -> bool:
        """From a little before the passage (or from `at`), forward;
        False (said why) if it cannot play"""
        ctl = self.interface.controller
        if self.looping:
            started = ctl.repeat_play(*self._region(), at=at) is not None
        else:
            ctl.pause()
            ctl.set_forward()
            ctl.seek(self._region()[0] if at is None else at)
            started = ctl.play()
        if not started:
            self.interface.notice(ctl.cannot_play())
        return started

    def _toggle_playback(self) -> bool:
        ctl = self.interface.controller
        if ctl.is_playing:
            ctl.pause(keep_repeat=True)
            self.interface.quiet_status("Paused")
        else:
            if self.looping and not ctl.repeating:
                if not self._play():
                    return True
            elif not ctl.play():
                self.interface.notice(ctl.cannot_play())
                return True
            self.interface.quiet_status("Playing")
        return True

    def _toggle_loop(self) -> bool:
        ctl = self.interface.controller
        self.looping = not self.looping
        if self.looping:
            if ctl.is_playing:
                self._play()
        elif ctl.repeating:
            ctl.repeat_stop()
        self.interface.quiet_status(self._loop_text())
        return True

    def _change_around(self, delta: int) -> bool:
        self.around_idx = max(0, min(len(self.AROUND) - 1, self.around_idx + delta))
        if self.interface.controller.is_playing:
            self._play()
        elif self.interface.controller.repeating:
            self.interface.controller.pause()   # (Space: from the new start)
        self.interface.quiet_status(self._loop_text())
        return True

    def _skip(self, delta: float) -> bool:
        ctl = self.interface.controller
        first, last = (self.looping and ctl.repeating) or self._region()
        at = max(first, ctl.current_position + delta)
        if self.looping:
            # (short of its end: there it would start again)
            at = min(at, max(first, last - 0.1))
            ctl.repeat_play(first, last, backward=ctl.repeats_backward, at=at,
                            play=ctl.is_playing)
        else:
            ctl.seek(at)
        self.interface.quiet_status(f"Seeked to {format_time(at)}")
        return True

    def _loop_text(self) -> str:
        around = self.AROUND[self.around_idx]
        where = f"from {around:g} s before to {around:g} s after" if around else "the passage alone"
        return f"Repeating {where}" if self.looping else \
            f"Playing on, from {around:g} s before"

    # -- the list ------------------------------------------------------------

    def _navigate(self, delta: int) -> bool:
        row = self.selected_idx + delta
        if not 0 <= row <= len(self.sounds):
            self.interface.notice("Already at top" if row < 0 else "Already at bottom")
            return True
        if row == len(self.sounds):
            self.selected_idx = row
            self.interface.quiet_status("Another file: Enter chooses it")
            return True
        self._select(row)
        return True

    def _select(self, row: int):
        if row != self.playing_idx and not self._put_in_place(row):
            if self.sounds[row].broken:
                # (selected, to go past it; nothing heard for it)
                self.selected_idx = row
                self.interface.controller.pause(keep_repeat=True)
            return
        self.selected_idx = row
        if self._play():
            self.interface.quiet_status(self._row_text(row))

    def _row_text(self, row: int) -> str:
        sound = self.sounds[row]
        return sound.label + (" (now)" if sound.now else "") \
            + (" - cannot be played" if sound.broken else "")

    def _enter(self) -> bool:
        if self.selected_idx == len(self.sounds):
            self._browse()
            return True
        if self.selected_idx != self.playing_idx:
            self.interface.notice("This one cannot be played: select another")
            return True
        sound = self.sounds[self.playing_idx]
        span = f"{format_time(self.start)} to {format_time(self.end)}"
        from ..pieces_ui import no_longer_linked
        self._leave(self.start, f"{self.target.name}: {span} left as it was" if self.piece is None
                    else f"{self.target.name}: {span} from {sound.label}"
                    + no_longer_linked(self.interface))
        return True

    def _cancel(self) -> bool:
        if self._put_back():
            self._leave(self.position, f"{self.target.name}: left as it was")
        return True

    def _leave(self, position: float, text: str):
        """Out of the screen: the playback goes on; paused, at position"""
        ui, ctl = self.interface, self.interface.controller
        if ctl.is_playing:
            ctl.repeat_stop()       # (playing on from where it is)
        else:
            ctl.pause()
            ctl.seek(position)
        manager = ui.mode_manager
        manager.pop_mode()
        # (the screens below follow their tracks, which pieces moved)
        manager.drop_gone(announce=False)
        self._follow()
        follow = getattr(manager.current_mode, '_follow', None)
        if follow is not None:
            follow()
        ui.status_message = text

    def _browse(self):
        """Another file: a line of its own, selected and played"""
        from ..file_utils import is_audio_file, select_file_interactive, validate_audio_file
        from ..pieces_ui import take_offset
        from .track import project_relative
        ui = self.interface

        def picked(path):
            file = project_relative(ui.project, path)
            ui.controller.file_chosen(file)
            offset = take_offset(ui, self.target, file)
            if offset is None:
                # (as a recording of the same performance: at the time of
                # the sound it replaces)
                offset = self._offset_there()
            row = next((i for i, s in enumerate(self.sounds) if s.file == file
                        and abs(s.offset - offset) < pieces.SAME_CUT), None)
            if row is None:
                row = len(self.sounds)
                self.sounds.append(Sound(Path(file).name, file, offset))
            self._select(row)

        select_file_interactive(
            interface=ui, title=f"{self.target.name}: play the passage from",
            file_filter=is_audio_file, validator=validate_audio_file,
            initial_dir=self.folder, on_success=picked,
            on_cancel=lambda: ui.quiet_status("No file chosen"))

    def _offset_there(self) -> float:
        """The offset of what the passage played at its start as the screen
        opened"""
        sound = self.sounds[self.now]
        return self.offset_before if sound.file is None else sound.offset

    # -- the screen ----------------------------------------------------------

    def on_enter(self):
        self._follow()
        if not self.opened:
            self.opened = True
            # (what the passage plays at its start, if anything does)
            under = pieces.piece_at(self.interface.project, self.target, self.start,
                                    self.interface.controller._resolve_file) \
                if pieces.is_pieced(self.target) else self.target
            self.offset_before = under.offset if under is not None else 0.0
        self.interface.status_message = ("Takes: Up/Down select and play, Space stops, s solo, "
                                         "Enter keeps, ESC puts back")

    def view(self):
        page = Page()
        page.line(f"Takes - {self.target.name}, {format_time(self.start)} to "
                  f"{format_time(self.end)}", style='class:header')
        page.blank()
        rows = [self._row_text(i) for i in range(len(self.sounds))] + ["Another file..."]
        for i, text in enumerate(rows):
            at = i == self.selected_idx
            page.line(f"{'> ' if at else '  '}{text}", style='class:selected' if at else '', at=at)
        page.blank()
        playing = "" if self.interface.controller.is_playing else ", paused (Space plays)"
        page.line(self._loop_text() + playing)
        soloed = self.interface._soloed()
        page.line(("Solo: this track alone" if soloed is self.target else
                   f"Solo: {soloed.name} (s: this track instead)" if soloed is not None else
                   "With the other tracks (s: solo)")
                  + (", this track muted (m: unmute)" if self.target.mute else ""))
        page.blank()
        page.line("Up/Down select and play, Enter keep, ESC put back, r repeat or not, "
                  ", and . less or more around;")
        page.line("Insert/Delete Home/End move in time")
        return page.view(wrap=True)
