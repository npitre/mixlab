# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""What lands in a bus, in a screen of its own: the bus's screen has one
Sources line, Enter there opens this list"""

from typing import TYPE_CHECKING, List, Optional

from .base import Mode, KeyBinding
from ..screen import Page

if TYPE_CHECKING:
    from ..interface import MixLabInterface

NOTHING_YET = "nothing yet: send tracks here (their Output line, or :send in their effects)"


def listed_sources(project, bus) -> list:
    """What lands in a bus, as bus_sources gives it (track, send); for a
    track made of pieces, besides its pieces (listed apart)"""
    from .track import bus_sources
    from ..pieces import is_pieced
    sources = bus_sources(project, bus)
    if is_pieced(bus):
        sources = [(t, send) for t, send in sources if send is not None]
    return sources


def sources_text(interface: 'MixLabInterface', bus) -> str:
    """For the bus's Sources line: how many, or nothing yet"""
    count = len(listed_sources(interface.project, bus))
    return str(count) if count else NOTHING_YET


def open_source(interface: 'MixLabInterface', source) -> bool:
    """A source's track screen: on the send, or on its Output line"""
    from .effect import EffectListMode
    track, send = source
    index = interface.index_of_track(track)
    if index is None:
        return True
    screen = EffectListMode(interface, index)
    if send is not None:
        screen.selected_effect_idx = track.effects.index(send)
    else:
        screen.on_output = True
    interface.mode_manager.push_mode(screen)
    return True


class SourceListMode(Mode):
    """What lands in a bus, a line each: a track's or a bus's output, a
    send with its level, in the project's order.

    Key bindings:
    - Up/Down: select a source
    - Enter: its track's screen, on the send or on its Output line
    - Left/ESC: back to the bus's screen
    """

    def __init__(self, interface: 'MixLabInterface', bus):
        self.bus = bus
        super().__init__(interface)
        self.name = "Sources"
        self.selected_idx = 0

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous source", "Sources"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next source", "Sources"),
            KeyBinding('enter', lambda k: self._open(),
                       "Its track's screen: on the send, or on its Output", "Sources"),
            KeyBinding('left', lambda k: self._exit(), "Back to the bus", "Navigation"),
            KeyBinding('escape', lambda k: self._exit(), "Back to the bus", "Navigation"),
        ]

    def _sources(self) -> list:
        return listed_sources(self.interface.project, self.bus)

    def _row(self) -> int:
        count = len(self._sources())
        self.selected_idx = max(0, min(self.selected_idx, count - 1))
        return self.selected_idx

    def gone(self) -> Optional[str]:
        if self.interface.index_of_track(self.bus) is None:
            return "The bus is gone"
        return None

    def _navigate(self, delta: int) -> bool:
        from .track import source_text
        sources = self._sources()
        if not sources:
            self.interface.notice(f"{self.bus.name}: {NOTHING_YET}")
            return True
        row = self._row() + delta
        if row < 0:
            self.interface.notice("Already at top")
            return True
        if row >= len(sources):
            self.interface.notice("Already at bottom")
            return True
        self.selected_idx = row
        self.interface.status_message = f"From: {source_text(self.interface, sources[row])}"
        return True

    def _open(self) -> bool:
        sources = self._sources()
        if not sources:
            self.interface.notice(f"{self.bus.name}: {NOTHING_YET}")
            return True
        return open_source(self.interface, sources[self._row()])

    def _exit(self) -> bool:
        self.interface.mode_manager.pop_mode()
        return True

    def _follow(self):
        """The bus is the current track (m, s, =)"""
        index = self.interface.index_of_track(self.bus)
        if index is not None:
            self.interface.current_track_idx = index

    def on_enter(self):
        self._follow()
        self.interface.status_message = (f"Sources of {self.bus.name}: "
                                         f"{sources_text(self.interface, self.bus)}")

    def view(self):
        from .track import source_text
        sources = self._sources()
        selected = self._row()
        page = Page()
        page.line(f"Sources - {self.bus.name} ({len(sources)})", style='class:header')
        page.blank()
        if not sources:
            page.line(f"  ({NOTHING_YET})", style='class:empty', at=True)
        for i, source in enumerate(sources):
            at = i == selected
            page.line(f"{'> ' if at else '  '}{source_text(self.interface, source)}",
                      style='class:selected' if at else '', at=at)
            if at:
                page.keep()
        return page.view()
