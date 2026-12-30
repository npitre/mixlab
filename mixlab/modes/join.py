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
    and the fades of other tracks linked with them, while a loop across it
    plays.  Enter keeps it, ESC puts it back."""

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
        fades = [effect for effect in (pieces.fade(before, FADE_OUT), pieces.fade(after, FADE_IN))
                 if effect is not None]
        # The fades which move with them (linked: links.py)
        self.linked = pieces.linked_fades(interface.project, fades)
        # (all as they were: put back exactly)
        self.kept = [(effect, effect.enabled, [(p, p._base_value) for p in effect.parameters])
                     for effect in fades + [m.effect for m in self.linked]]
        self.time = self.original
        self.set_once = False           # (a fade added or switched on, maybe)
        self.placement = 'across'

    def gone(self):
        if self.interface.index_of_track(self.after) is None or \
                self.interface.index_of_track(self.before) is None:
            return "The pieces are gone"
        return None

    def anchor(self) -> float:
        return self.time

    def get_key_bindings(self) -> List[KeyBinding]:
        return self.move_bindings("The join", "Join") + [
            KeyBinding('u', lambda k: self._undo(),
                       "Put the join back where it was", "Join"),
        ] + self.loop_bindings() + self.end_bindings("Keep the join and exit", "Put the join back and exit")

    def _set(self, time: float):
        """Both fades centred on the join at `time`, heard at once"""
        from .. import links, pieces
        from ..fades import FADE_IN, FADE_OUT, TIME
        self.time, self.set_once = round(time, 6), True
        fades = [pieces.fade(self.before, FADE_OUT), pieces.fade(self.after, FADE_IN)]
        as_they_are = all(f is not None and f.enabled for f in fades)
        pieces.set_cut(self.before, FADE_OUT, self.time)
        pieces.set_cut(self.after, FADE_IN, self.time)
        self.interface.project.dirty = True
        ctl = self.interface.controller
        for track, kind in ((self.before, FADE_OUT), (self.after, FADE_IN)):
            effect = pieces.fade(track, kind)
            param = effect.get_parameter(TIME[kind])
            if as_they_are:
                self.interface.param_service.refresh(track, effect, param)
            else:
                links.sync(self.interface.project, param, lambda *_: None)
        if not as_they_are:
            ctl.reload_tracks()     # (one added, or bypassed and now on)

    def _put_back(self):
        """Both fades as they were, whatever was changed, and those linked"""
        from .. import links, pieces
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
        for effect, _, values in self.kept:
            for param, _ in values:
                group = links.group_of(self.interface.project, param)
                if group is not None:
                    links.mark_in_step(self.interface.project, group)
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
        from .. import pieces
        from ..fades import FADE_IN, FADE_OUT
        resolve = self.interface.controller._resolve_file
        before, after = pieces.fade(self.before, FADE_OUT), pieces.fade(self.after, FADE_IN)
        gone = pieces.none_left(self.interface.project, [e for e in (before, after) if e], delta,
                                resolve)
        if before is None and gone is None \
                and self.time + delta - pieces.span(self.before, resolve)[0] < pieces.SAME_CUT:
            gone = self.before
        if gone is not None:
            self.interface.notice(f"No further: nothing would be left of {gone.name}")
            return True
        state = self._loop_state()
        self._set(self.time + delta)
        self._restart_loop(state)
        self._say(self._text())
        return True

    def _finish(self, keep: bool) -> bool:
        changed = self.time != self.original
        self._leave(self._put_back if not keep and self.set_once else None)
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
        from .. import pieces
        from ..interface import format_time
        page = Page()
        page.line(f"Join of {self.before.name} and {self.after.name}", style='class:bold')
        page.line(f"Join       {format_time(self.time)}   (was {format_time(self.original)}, "
                  f"moved {(self.time - self.original) * 1000:+.0f} ms)", at=True)
        if self.linked:
            names = pieces.owners_text(self.interface.project, self.linked)
            page.line(f"Linked     {names}: moved with it")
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

    def gone(self):
        if any(self.interface.index_of_track(b) is None for b in self.buses):
            return "The tracks are gone"
        return None

    def anchor(self) -> float:
        return self.time

    def get_key_bindings(self) -> List[KeyBinding]:
        return self.move_bindings("What follows the join", "Join") + [
            KeyBinding('a', lambda k: self._fit(), "Search again where what follows fits best",
                       "Join"),
            KeyBinding('u', lambda k: self._move(-self.slid), "Put it back as it was", "Join"),
        ] + self.loop_bindings() + self.end_bindings("Keep it and exit", "Put it back and exit")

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
        self._leave(None if keep else lambda: self._slide(-self.slid))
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
