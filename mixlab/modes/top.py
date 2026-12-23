# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The top views (tracks, markers, scenes, devices): what they share"""

from typing import List

from .base import Mode, KeyBinding

# Playback speeds offered by Ctrl+Left/Right (pitch kept): each step the
# same ratio (2 ** (1/4), about 1.19), 8 of them from 0.25 to 1 and 8 on
# to 4, the engine's fastest.  (Powers of 2 exactly: 0.5, 1, 2 and 4 are
# among them.)
SPEEDS = [0.25 * 2 ** (i / 4) for i in range(17)]


def speed_text(speed: float) -> str:
    """A speed as shown: at most 2 decimals, then x (0.3x, 0.84x, 1x, 1.19x)"""
    return f"{speed:.2f}".rstrip("0").rstrip(".") + "x"


def marker_binding(interface) -> KeyBinding:
    """The new marker key: a marker where the music is heard (the top
    views, a track's screen, its pieces)"""
    from ..keyboard import key_above_enter
    return KeyBinding(key_above_enter(), lambda k: new_marker(interface),
                      "New marker here", "Markers")


def new_marker(interface) -> bool:
    from ..interface import format_time
    if not interface.project or not interface.project.tracks:
        interface.notice("No project loaded")
        return True
    time = interface.controller.current_position
    try:
        marker = interface.add_marker(None, time)
    except ValueError as e:
        interface.status_message = str(e)
        return True
    interface.status_message = f"Marker {marker.number} at {format_time(time)}"
    return True


class TopView(Mode):
    """A top view: the bottom of the mode stack, never left with ESC.
    Left/Right go through the views (tracks, markers, scenes: the primary
    move; Shift+Left/Right do it from any screen), stopping at either end
    as a list does; Enter opens the
    selection (its view binds 'enter'), ESC comes back out; the new
    marker key (keyboard.key_above_enter: < on a Canadian French console, \\ on
    a US keyboard) drops a marker here."""

    def view_bindings(self) -> List[KeyBinding]:
        """The view's own keys"""
        return []

    def get_key_bindings(self) -> List[KeyBinding]:
        own = self.view_bindings()
        return own + [
            marker_binding(self.interface),
            KeyBinding('left', lambda k: self._switch(-1), "Previous view (tracks, markers, scenes, devices)", "Views"),
            KeyBinding('right', lambda k: self._switch(+1), "Next view (tracks, markers, scenes, devices)", "Views"),
            KeyBinding('s-left', lambda k: self._switch(-1), "Previous view (tracks, markers, scenes, devices)", "Views"),
            KeyBinding('s-right', lambda k: self._switch(+1), "Next view (tracks, markers, scenes, devices)", "Views"),
            KeyBinding('escape', lambda k: self._top(), "(the top: nothing above)", "Views"),
        ]

    def _top(self) -> bool:
        """ESC: ends a repeat (as r); else, there is nothing above"""
        if self.interface.mode_manager.global_hotkeys._end_repeat():
            return True
        self.interface.status_message = f"{self.name} view: the top (Left/Right the other views)"
        return True

    @staticmethod
    def views() -> list:
        """The top views, in Right order"""
        from .track import TracksView
        from .marker import MarkersView
        from .scene import ScenesView
        from .devices import DevicesView
        return [TracksView, MarkersView, ScenesView, DevicesView]

    def _index(self) -> int:
        return next(i for i, v in enumerate(self.views()) if isinstance(self, v))

    def edge_text(self, delta: int):
        """What stops a move by delta among the views (they end, as a
        list does: no wrapping round), None if it can go"""
        i, views = self._index(), self.views()
        if 0 <= i + delta < len(views):
            return None
        return f"Already at the {'first' if delta < 0 else 'last'} view ({self.name})"

    def _switch(self, delta: int) -> bool:
        edge = self.edge_text(delta)
        if edge is not None:
            self.interface.notice(edge)
            return True
        views = self.views()
        self.interface.mode_manager.replace_mode(views[self._index() + delta](self.interface))
        return True


def _set_speed(interface, speed: float) -> bool:
    if not interface.controller.set_speed(speed):
        interface.status_message = "Changing the speed is not available (see :log)"
        return True
    if speed != interface.speed:
        interface.previous_speed = interface.speed
    interface.speed = speed
    interface.status_message = f"Speed {speed_text(speed)}" + interface.monitor_note()
    return True


def speed_step(interface, direction: int) -> bool:
    current = interface.speed
    if direction > 0:
        faster = [s for s in SPEEDS if s > current + 1e-9]
        if not faster:
            interface.status_message = (f"Speed {speed_text(current)} (fastest)"
                                        + interface.monitor_note())
            return True
        return _set_speed(interface, faster[0])
    slower = [s for s in SPEEDS if s < current - 1e-9]
    if not slower:
        interface.status_message = (f"Speed {speed_text(current)} (slowest)"
                                    + interface.monitor_note())
        return True
    return _set_speed(interface, slower[-1])


def speed_normal(interface) -> bool:
    if interface.speed == 1.0:
        interface.status_message = f"Speed {speed_text(1.0)}" + interface.monitor_note()
        return True
    return _set_speed(interface, 1.0)


def speed_previous(interface) -> bool:
    if interface.previous_speed == interface.speed:
        interface.status_message = (f"Speed {speed_text(interface.speed)}"
                                    + interface.monitor_note())
        return True
    return _set_speed(interface, interface.previous_speed)
