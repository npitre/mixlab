# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tuning a join by ear: where two pieces meet (see pieces.py), moved
while a short loop across it plays again at every change"""

from typing import List

from .base import KeyBinding
from .tuning import LoopTuning
from ..screen import Page


class JoinTuneMode(LoopTuning):
    """The join between a piece and the one before it: the time keys move
    it (Insert/Delete 1 ms, Home/End 10 ms, PageUp/PageDown 100 ms;
    earlier/later), both fades with it, their lengths and curves kept,
    while a loop across it plays.  Enter keeps it, ESC puts it back."""

    # An edit Escape puts back: undo waits (MixLabInterface.editing)
    holds_edit = "tuning a join"
    # One step for undo, as it is left (MixLabInterface.after_key)
    one_step = True
    POINT = "the join"

    def __init__(self, interface, bus, before, after):
        super().__init__(interface)
        from .. import pieces
        from ..fades import FADE_IN, FADE_OUT
        self.name = "Join Fine-Tune"
        self.bus, self.before, self.after = bus, before, after
        self.original = pieces.span(after, interface.controller._resolve_file)[0]
        # (its two fades as they were: put back exactly)
        self.kept = [(effect, effect.enabled, [(p, p._base_value) for p in effect.parameters])
                     for effect in (pieces.fade(before, FADE_OUT), pieces.fade(after, FADE_IN))
                     if effect is not None]
        self.time = self.original
        self.placement = 'across'
        self.position = interface.controller.current_position

    def gone(self):
        if self.interface.index_of_track(self.after) is None or \
                self.interface.index_of_track(self.before) is None:
            return "The pieces are gone"
        return None

    def anchor(self) -> float:
        return self.time

    def get_key_bindings(self) -> List[KeyBinding]:
        moves = [KeyBinding(key, lambda k: self._move(self.MOVES[k]),
                            f"The join {'earlier' if delta < 0 else 'later'} by "
                            f"{self._ms(abs(delta))}", "Join")
                 for key, delta in self.MOVES.items()]
        return moves + [
            KeyBinding('u', lambda k: self._undo(),
                       "Put the join back where it was", "Join"),
        ] + self.loop_bindings() + [
            KeyBinding('enter', lambda k: self._finish(keep=True), "Keep the join and exit", "Exit"),
            KeyBinding('escape', lambda k: self._finish(keep=False),
                       "Put the join back and exit", "Exit"),
        ]

    def _set(self, time: float):
        """Both fades centred on the join at `time`, heard at once"""
        from .. import pieces
        from ..fades import FADE_IN, FADE_OUT, TIME
        self.time = round(time, 6)
        fades = [pieces.fade(self.before, FADE_OUT), pieces.fade(self.after, FADE_IN)]
        as_they_are = all(f is not None and f.enabled for f in fades)
        pieces.set_cut(self.before, FADE_OUT, self.time)
        pieces.set_cut(self.after, FADE_IN, self.time)
        self.interface.project.dirty = True
        ctl = self.interface.controller
        if not as_they_are:
            ctl.reload_tracks()     # (one added, or bypassed and now on)
            return
        for track, kind in ((self.before, FADE_OUT), (self.after, FADE_IN)):
            effect = pieces.fade(track, kind)
            ctl.apply_param(track, effect, effect.get_parameter(TIME[kind]))

    def _put_back(self):
        """Both fades as they were, whatever was changed"""
        from .. import pieces
        from ..fades import FADE_OUT
        self.time = self.original
        known = [effect for effect, _, _ in self.kept]
        added = pieces.fade(self.before, FADE_OUT)
        if added is not None and not any(added is e for e in known):
            self.before.effects.remove(added)
        for effect, enabled, values in self.kept:
            effect.enabled = enabled
            for param, value in values:
                param._base_value = value
        self.interface.project.dirty = True
        self.interface.controller.reload_tracks()

    def _undo(self) -> bool:
        state = self._loop_state()
        self._put_back()
        self._restart_loop(state)
        self._say(self._text())
        return True

    def _text(self) -> str:
        from ..interface import format_time
        return (f"Join of {self.after.name}: {format_time(self.time)} "
                f"({(self.time - self.original) * 1000:+.0f} ms)")

    def _move(self, delta: float) -> bool:
        state = self._loop_state()
        self._set(self.time + delta)
        self._restart_loop(state)
        self._say(self._text())
        return True

    def _finish(self, keep: bool) -> bool:
        controller = self.interface.controller
        was_looping = controller.is_looping
        controller.loop_stop()
        changed = self.time != self.original
        if not keep and changed:
            self._put_back()
        controller.seek(self.position)
        if was_looping:
            controller.play()
        self.interface.mode_manager.pop_mode()
        from ..interface import format_time
        if not changed:
            self._say(f"Join of {self.after.name}: unchanged")
        elif keep:
            self._say(f"Join of {self.after.name}: {format_time(self.time)}")
        else:
            self._say(f"Join of {self.after.name}: put back to {format_time(self.original)}")
        return True

    def on_enter(self):
        self._set_placement(self.placement)
        self._say(f"Tuning the join of {self.after.name}: Insert/Delete Home/End "
                  "PageUp/PageDown move it, Space loops, Enter keeps, ESC puts back")

    def view(self):
        from ..interface import format_time
        page = Page()
        page.line(f"Join of {self.before.name} and {self.after.name}", style='class:bold')
        page.line(f"Join       {format_time(self.time)}   (was {format_time(self.original)}, "
                  f"moved {(self.time - self.original) * 1000:+.0f} ms)", at=True)
        page.line(self.loop_line())
        page.blank()
        page.line("Insert/Delete +/-1 ms, Home/End +/-10 ms, PageUp/PageDown +/-100 ms "
                  "(earlier/later); Left/Right loop before/across/after, , and . loop length, "
                  "Ctrl+arrows speed;")
        page.line("Space loop, u undo, Enter keep, ESC put back")
        return page.view(wrap=True)


class ShowJoinTuneMode(LoopTuning):
    """A join of the whole show (:cut-show, :copy-show): the time keys
    slide what follows it, in every track alike (Insert/Delete 1 ms,
    Home/End 10 ms, PageUp/PageDown 100 ms; earlier/later), the joins'
    fades staying, while a loop across it plays; `a` searches again where
    it fits best.  Enter keeps, ESC puts it back."""

    holds_edit = "tuning a join of the show"
    one_step = True
    POINT = "the join"

    def __init__(self, interface, buses, time: float):
        super().__init__(interface)
        self.name = "Show Join Fine-Tune"
        self.buses = buses
        self.time = time
        # What follows it, chosen once: put back, all of it
        from .. import pieces
        self.following = pieces.starting_after(interface.project, buses, time,
                                               interface.controller._resolve_file)
        self.slid = 0.0
        self.placement = 'across'
        self.position = interface.controller.current_position

    def gone(self):
        if any(self.interface.index_of_track(b) is None for b in self.buses):
            return "The tracks are gone"
        return None

    def anchor(self) -> float:
        return self.time

    def get_key_bindings(self) -> List[KeyBinding]:
        moves = [KeyBinding(key, lambda k: self._move(self.MOVES[k]),
                            f"What follows the join {'earlier' if delta < 0 else 'later'} by "
                            f"{self._ms(abs(delta))}", "Join")
                 for key, delta in self.MOVES.items()]
        return moves + [
            KeyBinding('a', lambda k: self._fit(), "Search again where what follows fits best",
                       "Join"),
            KeyBinding('u', lambda k: self._move(-self.slid), "Put it back as it was", "Join"),
        ] + self.loop_bindings() + [
            KeyBinding('enter', lambda k: self._finish(keep=True), "Keep it and exit", "Exit"),
            KeyBinding('escape', lambda k: self._finish(keep=False), "Put it back and exit",
                       "Exit"),
        ]

    def _slide(self, seconds: float):
        from .. import pieces
        if not seconds:
            return
        pieces.slide(self.following, seconds)
        self.slid = round(self.slid + seconds, 6)
        self.interface.project.dirty = True
        self.interface.controller.reload_tracks()

    def _text(self) -> str:
        if not self.slid:
            return "What follows the join: as it was"
        return (f"What follows the join: {abs(self.slid) * 1000:.1f} ms "
                f"{'later' if self.slid > 0 else 'earlier'}")

    def _move(self, delta: float) -> bool:
        state = self._loop_state()
        self._slide(delta)
        self._restart_loop(state)
        self._say(self._text())
        return True

    def _fit(self) -> bool:
        from .. import pieces
        state = self._loop_state()
        moved = pieces.show_shift(self.interface.project, self.buses, self.time,
                                  self.interface.controller._resolve_file)
        if moved is None:
            self._say("Nothing found to compare at the join")
            return True
        self._slide(moved)
        self._restart_loop(state)
        self._say(f"Fitted: {self._text()[0].lower()}{self._text()[1:]}")
        return True

    def _finish(self, keep: bool) -> bool:
        controller = self.interface.controller
        was_looping = controller.is_looping
        controller.loop_stop()
        if not keep:
            self._slide(-self.slid)
        controller.seek(self.position)
        if was_looping:
            controller.play()
        self.interface.mode_manager.pop_mode()
        self._say(self._text() if keep else "The join put back as it was")
        return True

    def on_enter(self):
        self._set_placement(self.placement)
        self._say("Tuning the join: Insert/Delete Home/End PageUp/PageDown slide what follows, "
                  "a searches again, Space loops, Enter keeps, ESC puts back")

    def view(self):
        from ..interface import format_time
        page = Page()
        page.line(f"Join of the show at {format_time(self.time)}", style='class:bold')
        page.line(self._text(), at=True)
        page.line(self.loop_line())
        page.blank()
        page.line("Insert/Delete +/-1 ms, Home/End +/-10 ms, PageUp/PageDown +/-100 ms "
                  "(earlier/later); a: search again; Left/Right loop before/across/after, "
                  ", and . loop length, Ctrl+arrows speed;")
        page.line("Space loop, u undo, Enter keep, ESC put back")
        return page.view(wrap=True)
