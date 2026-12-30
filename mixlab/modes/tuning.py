# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tuning by ear: a short loop around a point, played again at every
change so that it is heard at once (marker positions, a track's offset)"""

from typing import List, Optional

from .base import Mode, KeyBinding
from ..keyboard import with_letters


class LoopTuning(Mode):
    """A loop before, across or after a point (anchor()), of a length to
    choose: Left/Right where, , and . how long, Space starts and stops
    it, Ctrl+arrows the speed.  A subclass changes something with the
    time keys (MOVES: Insert/Delete 1 ms, Home/End 10 ms, PageUp/PageDown
    100 ms) and calls _restart_loop afterwards."""

    MOVES = with_letters({'insert': -0.001, 'delete': +0.001, 'home': -0.01, 'end': +0.01,
                          'pageup': -0.1, 'pagedown': +0.1})
    LENGTHS = [0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0]
    ORDER = ['before', 'across', 'after']
    # What the loop is placed around, as its placements say it
    POINT = "the point"

    def __init__(self, interface):
        super().__init__(interface)
        self.length_idx = 2                     # 1 s
        self.placement = 'after'
        self.position = interface.controller.current_position

    def anchor(self) -> float:
        raise NotImplementedError

    def move_bindings(self, what: str, category: str) -> List[KeyBinding]:
        """The time keys, each a call of _move(seconds).  what: what they
        do ("The join")"""
        return [KeyBinding(key, lambda k: self._move(self.MOVES[k]),
                           f"{what} {'earlier' if delta < 0 else 'later'} by "
                           f"{self._ms(abs(delta))}", category)
                for key, delta in self.MOVES.items()]

    def end_bindings(self, keep: str, put_back: str) -> List[KeyBinding]:
        return [KeyBinding('enter', lambda k: self._finish(keep=True), keep, "Exit"),
                KeyBinding('escape', lambda k: self._finish(keep=False), put_back, "Exit")]

    def _move(self, delta: float) -> bool:
        raise NotImplementedError

    def _finish(self, keep: bool) -> bool:
        raise NotImplementedError

    def _leave(self, put_back=None, position: Optional[float] = None):
        """The loop stopped, what was tuned put back (put_back()) if it is
        not kept, and out of this screen; at `position` (else where it was
        opened), playing on from there if the loop was playing"""
        controller = self.interface.controller
        was_looping = controller.is_looping
        controller.loop_stop()
        if put_back is not None:
            put_back()
        controller.seek(self.position if position is None else position)
        if was_looping:
            controller.play()
        self.interface.mode_manager.pop_mode()

    def loop_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding(' ', lambda k: self._toggle_loop(), "Start/stop the loop", "Loop"),
            KeyBinding('left', lambda k: self._shift_placement(-1),
                       f"Loop before {self.POINT} (across from after)", "Loop"),
            KeyBinding('right', lambda k: self._shift_placement(+1),
                       f"Loop after {self.POINT} (across from before)", "Loop"),
            KeyBinding('.', lambda k: self._change_length(+1), "Longer loop", "Loop"),
            KeyBinding(',', lambda k: self._change_length(-1), "Shorter loop", "Loop"),
        ]

    @property
    def length(self) -> float:
        return self.LENGTHS[self.length_idx]

    def placement_text(self) -> str:
        return f"{self.placement} {self.POINT}"

    @staticmethod
    def _ms(seconds: float) -> str:
        return f"{round(seconds * 1000, 3):g} ms" if seconds < 1 else f"{seconds:g} s"

    def _region(self):
        t, length = self.anchor(), self.length
        if self.placement == 'before':
            return t - length, t
        if self.placement == 'across':
            return t - length / 2, t + length / 2
        return t, t + length

    def _loop_state(self):
        """Before a change: None if not looping, else whether backward
        (a change to the mix turns backward playback forward: the loop
        restarts as it was)"""
        controller = self.interface.controller
        if not controller.is_looping:
            return None
        return bool(controller.is_reversing)

    def _restart_loop(self, state):
        """Restart the loop over the region as it is now, in the
        direction it had (`state`: from _loop_state)"""
        if state is not None:
            self.interface.controller.loop_play(*self._region(), backward=state)

    def _say(self, text):
        self.interface.status_message = text

    def _shift_placement(self, delta: int) -> bool:
        i = self.ORDER.index(self.placement) + delta
        return self._set_placement(self.ORDER[max(0, min(len(self.ORDER) - 1, i))],
                                   backward=bool(self._loop_state()))

    def _change_length(self, delta: int) -> bool:
        state = self._loop_state()
        self.length_idx = max(0, min(len(self.LENGTHS) - 1, self.length_idx + delta))
        self._restart_loop(state)
        self._say(f"Loop {self._ms(self.length)}")
        return True

    def _set_placement(self, placement: str, backward: bool = False) -> bool:
        self.placement = placement
        if self.interface.controller.loop_play(*self._region(), backward=backward):
            self._say(f"Looping {self._ms(self.length)} {self.placement_text()}")
        else:
            self._say("Cannot play (no audio engine)")
        return True

    def _toggle_loop(self) -> bool:
        controller = self.interface.controller
        if controller.is_looping:
            controller.loop_stop()
            self._say("Loop stopped")
            return True
        return self._set_placement(self.placement)

    def loop_line(self) -> str:
        from ..interface import format_time
        state = "looping" if self.interface.controller.is_looping else "stopped (Space to start)"
        start, end = self._region()
        return (f"Loop       {self._ms(self.length)} {self.placement_text()}: "
                f"{format_time(max(0.0, start))} to {format_time(end)}, {state}")
