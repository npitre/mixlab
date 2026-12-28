# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""PlaceSelector - a place in the project: a marker, or a time

Typed (a marker's number, words of its name, or a time), or chosen in the
list of the markers.  Used by g and for the export's start and end.
"""

import re
from typing import Callable, List, Optional, Tuple

from ..project import Moment
from .selector import GenericSelector


class PlaceSelector(GenericSelector):
    """done gets the marker chosen, or a Moment (project.py) for a time.
    current: the place selected at first, if any.  own: a row before the
    markers, for no place at all (done gets None)."""

    def __init__(self, interface, title: str, done: Callable, on_cancel: Callable[[], None],
                 current=None, own: Optional[str] = None, markers=None):
        project = interface.project
        markers = project.markers if markers is None else markers
        rows: List[Tuple[str, str]] = [(own, "-")] if own else []
        if isinstance(current, Moment):
            rows.append(self._time_row(current.time))
        rows += [self._marker_row(m) for m in markers]
        if current is not None:
            selected = self._time_row(current.time)[1] if isinstance(current, Moment) \
                else str(current.number)
        else:
            selected = "-" if own else None

        def items(text):
            text = text.strip()
            if text.isdecimal():
                marker = project.get_marker(int(text))
                return [self._marker_row(marker)] if marker is not None else []
            if re.fullmatch(r"[0-9:.]+", text):
                from ..commands import parse_time
                seconds = parse_time(text)
                return [self._time_row(seconds)] if seconds is not None else []
            words = text.lower().split()
            return [(d + (" (current)" if own and v == selected else ""), v) for d, v in rows
                    if all(w in d.lower() for w in words)]

        def select(value):
            interface.mode_manager.pop_mode()
            done(None if value == "-" else Moment(float(value[1:])) if value.startswith("@")
                 else project.get_marker(int(value)))

        def cancel():
            interface.mode_manager.pop_mode()
            on_cancel()

        super().__init__(interface, title, items, select, cancel,
                         prompt="Marker or time: ", selected=selected)

    @staticmethod
    def _marker_row(marker) -> Tuple[str, str]:
        from ..interface import format_time
        return f"Marker {marker.number} ({marker.name}) at {format_time(marker.time)}", str(marker.number)

    @staticmethod
    def _time_row(seconds: float) -> Tuple[str, str]:
        from ..interface import format_time
        return f"Time {format_time(seconds)}", f"@{seconds!r}"

    def _handle_enter(self) -> bool:
        text = self.text_input.text.strip()
        if not text or self.filtered_items:
            return super()._handle_enter()
        if text.isdecimal():
            self.interface.notice(f"No marker {text} (a time has a colon: 1:30)")
        elif re.fullmatch(r"[0-9:.]+", text):
            self.interface.notice(f"Not a time: {text}")
        else:
            self.interface.notice(f"No marker's name has: {text}")
        return True

    def on_enter(self):
        super().on_enter()
        self.interface.status_message = (f"{self.title}: type a marker's number or name, or a time "
                                         "(1:30), or Up/Down in the markers; ESC cancels")
