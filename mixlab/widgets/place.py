# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""PlaceSelector - a place in the project: a marker, or a time

Typed (a marker's number, words of its name, or a time), or chosen in the
list of the markers.  Used by g.

PlaceListener: the same, chosen by ear, the playback following the list:
the ends of a passage (choose_passage), of the export, of a stretch.
"""

import re
from typing import Callable, List, Optional, Tuple

from ..keyboard import marker_key, with_letters
from ..project import Moment
from .selector import GenericSelector, matching

# Two places closer than this are the same one, seconds
SAME = 0.001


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
        shown = {self._value_of(m): m for m in markers}
        if current is not None:
            selected = self._value_of(current)
        else:
            selected = "-" if own else None

        def items(text):
            text = text.strip()
            if text.isdecimal():
                marker = project.get_marker(int(text))
                if marker is None:
                    return []
                shown[self._value_of(marker)] = marker
                return [self._marker_row(marker)]
            if self._is_number(text):
                from ..commands import parse_time
                seconds = parse_time(text)
                return [self._time_row(seconds)] if seconds is not None else []
            return matching([(d + (" (current)" if own and v == selected else ""), v)
                             for d, v in rows], text)

        def select(value):
            interface.mode_manager.pop_mode()
            if value in shown and shown[value] not in project.markers:
                interface.notice("This marker is gone")
                return
            done(None if value == "-" else Moment(float(value[1:])) if value.startswith("@")
                 else shown[value])

        def cancel():
            interface.mode_manager.pop_mode()
            on_cancel()

        self.shown = shown
        super().__init__(interface, title, items, select, cancel,
                         prompt="Marker or time: ", selected=selected)

    @staticmethod
    def _value_of(place) -> str:
        """A row's value.  A marker's is its own whatever its number, which
        may change meanwhile (by remote control)"""
        if place is None:
            return "-"
        return PlaceSelector._time_row(place.time)[1] if isinstance(place, Moment) \
            else f"marker {id(place)}"

    @staticmethod
    def _marker_row(marker) -> Tuple[str, str]:
        from ..interface import format_time
        return (f"Marker {marker.number} ({marker.name}) at {format_time(marker.time)}",
                PlaceSelector._value_of(marker))

    @staticmethod
    def _time_row(seconds: float) -> Tuple[str, str]:
        from ..interface import format_time
        return f"Time {format_time(seconds)}", f"@{seconds!r}"

    @staticmethod
    def _is_number(text: str) -> bool:
        """A marker's number, or a time"""
        return re.fullmatch(r"[0-9:.]+", text) is not None

    def _handle_enter(self) -> bool:
        text = self.text_input.text.strip()
        # (a name in full is that marker, though its words may be found in
        # others': "Chorus 2" in "Marker 2 (Chorus 1)")
        # (but a number or a time is that, whatever a marker is named)
        named = [value for value, m in self.shown.items() if m.name.lower() == text.lower()] \
            if not self._is_number(text) else []
        if self.focus != "list" and len(named) == 1 \
                and any(value == named[0] for _, value in self.filtered_items):
            self.on_select_callback(named[0])
            return True
        if not text or self.filtered_items:
            return super()._handle_enter()
        if text.isdecimal():
            self.interface.notice(f"No marker {text} (a time has a colon: 1:30)")
        elif self._is_number(text):
            self.interface.notice(f"Not a time: {text}")
        else:
            self.interface.notice(f"No marker's name has: {text}")
        return True

    def on_enter(self):
        super().on_enter()
        self.interface.status_message = (f"{self.title}: type a marker's number or name, or a time "
                                         "(1:30), or Up/Down in the markers; ESC cancels")


class Listening:
    """Where the playback is as places start being chosen: ESC puts it back
    there, if choosing moved it.  Paused with Space meanwhile, it stays
    so."""

    def __init__(self, interface):
        self.interface, self.controller = interface, interface.controller
        self.jump = interface.last_marker_jump, interface.last_marker_jump_time
        self.position = self.controller.current_position
        self.playing = self.controller.is_playing
        self.repeating = self.controller.repeating
        self.backward = self.controller.repeats_backward if self.repeating \
            else self.controller.is_reversing
        self.moved = self.paused = False

    def toggled(self, playing: bool):
        """Space: one who listened and paused, no more, is where they want
        to be; one who had paused, and listened, is to be put back"""
        self.paused = not playing
        self.moved = self.moved or not self.playing

    def stopped(self):
        """Ctrl+Space: stopped for good, ESC does not play again, nor
        repeat"""
        self.playing, self.repeating, self.backward = False, None, False

    def put_back(self, always: bool = False):
        if not self.moved and not (always and (self.controller.is_playing or self.paused)):
            return                  # (it plays on, or is paused where it is to be)
        ctl, self.moved = self.controller, False
        ui = self.interface
        ui.last_marker_jump, ui.last_marker_jump_time = self.jump
        ctl.pause()
        ctl.set_forward()
        playing = self.playing and not self.paused
        if self.repeating:
            ctl.repeat_play(*self.repeating, self.backward, at=self.position, play=playing)
            return
        ctl.seek(self.position)
        if playing and self.backward:
            ctl.toggle_reverse()
        elif playing:
            ctl.play()


class PlaceListener(PlaceSelector):
    """A place chosen by ear: going to a marker in the list goes there in
    the project too, playing or not.  In the list, Space and Backspace are
    those of the playback, in the text field they edit the text (Backspace
    from the list too, if there is some); the time keys are those of the
    playback until something is typed.

    Here: a row of its own, for the place where the playback was as the
    screen opened (none if a marker is there).  It does not follow the
    playback (a line changing by itself is hard to read): a time key,
    Space pausing, or the new marker key put it where the playback is.

    after: only the places after this time are offered.  refuse(time): why
    a place cannot be chosen, else None (or "").  own: a row for the
    project's own start (at the top) or end (own_end, at the bottom; end:
    where that is, if not its length; beyond: a time typed may be after it).
    here False: markers only.  current: the place selected at first (a
    marker, a Moment, None: the own row)."""

    TIME_KEYS = with_letters({'insert': -1.0, 'delete': +1.0, 'home': -8.0, 'end': +8.0,
                              'pageup': -60.0, 'pagedown': +60.0})
    SPEED_KEYS = ('c-left', 'c-right', 'c-up', 'c-down')

    def __init__(self, interface, title: str, done: Callable, on_cancel: Callable[[], None],
                 current=None, own: Optional[str] = None, own_end: bool = False,
                 after: Optional[float] = None, refuse: Optional[Callable] = None,
                 here: bool = True, markers: Optional[Callable] = None,
                 mark_current: bool = False, end: Optional[float] = None,
                 beyond: bool = False, listening: Optional[Listening] = None):
        self.own, self.own_end, self.end, self.beyond = own, own_end, end, beyond
        self.after, self.refuse = after, refuse
        self.with_here = here
        self.listening = listening or Listening(interface)
        self.here = interface.controller.current_position
        self.typed_time = current if isinstance(current, Moment) else None
        self.heard = None               # (the last time typed, and gone to)
        self.offered = markers or (lambda: interface.project.markers)
        self.places, self.shown = {}, {}
        self.at = self._value_of(current)
        self.at_place = None            # (what it is, once gone to)
        self.mark = self.at if mark_current else None

        def select(value):
            place = self.places.get(value)
            if place is not None and not isinstance(place, Moment) \
                    and place not in interface.project.markers:
                interface.notice("This marker is gone")
                self._refresh()
                return
            interface.mode_manager.pop_mode()
            done(place)

        def cancel():
            interface.mode_manager.pop_mode()
            self.listening.put_back()
            on_cancel()

        GenericSelector.__init__(self, interface, title, self._items, select, cancel,
                                 prompt="Marker or time: " if here else "Marker: ",
                                 selected=self.at)

    # -- the rows ------------------------------------------------------------

    def _why_not(self, time: float) -> str:
        """Why a time cannot be chosen ("": it can)"""
        if self.after is not None and time <= self.after + SAME:
            from ..interface import format_time
            return f"{format_time(time)} is not after {format_time(self.after)}, the start"
        return (self.refuse(time) if self.refuse is not None else None) or ""

    def _why_not_typed(self, time: float) -> str:
        """The same for a time typed: past the project's end neither"""
        from ..interface import format_time
        if self.own_end and self.own and not self.beyond and time > self._own_time() + SAME:
            return f"The project ends at {format_time(self._own_time())}"
        return self._why_not(time)

    @property
    def markers(self):
        return [m for m in self.offered() if not self._why_not(m.time)]

    def _rows(self) -> List[Tuple[str, str]]:
        """Each (its text, its value), in the order of time; places: what
        each value is"""
        from ..interface import format_time
        found = [(m.time, *self._marker_row(m), m) for m in self.markers]

        def free(time) -> bool:
            return not self._why_not(time) \
                and not any(abs(other - time) < SAME for other, *_ in found) \
                and not (self.own is not None and abs(self._own_time() - time) < SAME)
        moment = self.typed_time
        if moment is not None and not self._why_not(moment.time):
            found.append((moment.time, *self._time_row(moment.time), moment))
        if self.heard is not None and free(self.heard.time):
            found.append((self.heard.time, *self._time_row(self.heard.time), self.heard))
        if self.with_here and free(self.here):
            found.append((self.here, f"Here, at {format_time(self.here)}", "here",
                          Moment(self.here)))
        found.sort(key=lambda row: row[0])
        if self.own is not None:
            found.insert(len(found) if self.own_end else 0, (0.0, self.own, "-", None))
        self.places = {value: place for _, _, value, place in found}
        return [(text + (" (current)" if value == self.mark else ""), value)
                for _, text, value, _ in found]

    def _own_time(self) -> float:
        if self.own_end and self.end is not None:
            return self.end
        return self.interface.controller.get_length() if self.own_end else 0.0

    def _row_at(self, time: float) -> str:
        """The value of the row at a time (Here if none)"""
        return next((value for value, place in self.places.items()
                     if abs((self._own_time() if place is None else place.time) - time) < SAME),
                    "here")

    def _items(self, text):
        rows = self._rows()
        text = text.strip()
        if text.isdecimal():
            # (0: the project's own start, a row of its own)
            if int(text) == 0 and self.own and not self.own_end:
                return [row for row in rows if row[1] == "-"]
            return [row for row in rows
                    if getattr(self.places[row[1]], 'number', None) == int(text)]
        if self._is_number(text):
            from ..commands import parse_time
            seconds = parse_time(text) if self.with_here else None
            if seconds is None or self._why_not_typed(seconds):
                return []
            row = self._time_row(seconds)
            self.places[row[1]] = Moment(seconds)
            return [row]
        return matching(rows, text)

    def _refresh(self):
        """The whole list again, on the row it was on"""
        self.text_input.text = ""
        place = self.at_place
        if self.with_here and isinstance(place, Moment) and self.at != "here":
            # (a time typed, and gone to: a row of its own from now on, but
            # where there is one)
            self.heard = place
            self._rows()
            self.at = self._row_at(place.time)
        self._update_filtered_items()
        values = [value for _, value in self.filtered_items]
        if self.at in values:
            self.selected_index = values.index(self.at)
        self.focus = "list"

    # -- the playback --------------------------------------------------------

    def _went(self):
        """A row selected with the arrows: the playback goes there (but to
        the project's end, where it would stop)"""
        if not self.filtered_items:
            return
        self.at = self.selected = self.filtered_items[self.selected_index][1]
        self.at_place = place = self.places.get(self.at)
        if place is None and self.own_end:
            return
        self._seek(place.time if place is not None else 0.0)
        if place is not None and not isinstance(place, Moment):
            self.interface.last_marker_jump = place
            self.interface.last_marker_jump_time = place.time

    def _seek(self, time: float):
        self.listening.moved = True
        self.interface.controller.seek(time)
        self.interface.quiet_status(self._help())

    def _here_is(self, time: float):
        """Here moved, and selected (a marker there: it instead)"""
        self.here, self.at_place = time, None
        if self.with_here and not self._why_not(time):
            self._rows()
            self.at = self._row_at(time)
            self.selected = self.at
        self._refresh()
        if self.with_here and self._why_not(time):
            self.interface.quiet_status(self._why_not(time))

    def _skip(self, delta: float) -> bool:
        ctl = self.interface.controller
        time = max(0.0, ctl.current_position + delta)
        length = ctl.get_length()
        time = min(time, length) if length else time
        self._seek(time)
        self._here_is(time)
        return True

    def _toggle_playback(self) -> bool:
        from ..interface import format_time
        ctl = self.interface.controller
        if not ctl.is_playing:
            if ctl.play():
                self.listening.toggled(True)
                self.interface.quiet_status("Playing")
            else:
                self.interface.notice(ctl.cannot_play())
            return True
        ctl.pause(keep_repeat=True)
        self.listening.toggled(False)
        self._here_is(ctl.current_position)
        if not self._why_not(self.here):
            self.interface.quiet_status(f"Paused at {format_time(self.here)}")
        return True

    # -- the keys ------------------------------------------------------------

    def get_key_bindings(self):
        from ..modes.base import KeyBinding
        typing = {kb.key: kb for kb in super().get_key_bindings()}

        def or_text(key, handler, text, category="Listening", in_list=False):
            """Its own use while nothing is typed (in_list: and in the
            list), else the text field's"""
            typed = typing.get(key) or typing['<printable>' if len(key) == 1 else '<any>']

            def pressed(k):
                if not self.text_input.text or (in_list and self.focus == "list"):
                    return handler(k)
                self.focus = "input"
                return typed.handler(k)
            return KeyBinding(key, pressed, text, category)
        own = [
            or_text(' ', lambda k: self._toggle_playback(), "Play/Pause; paused, Here is there",
                    in_list=True),
            or_text('backspace', lambda k: self._backward(), "While playing: play backward, or forward again"),
            or_text('tab', lambda k: self._to_marker(+1), "Next marker", "Navigation", in_list=True),
            or_text('s-tab', lambda k: self._to_marker(-1), "Previous marker", "Navigation", in_list=True),
            or_text('left', lambda k: self._ring_bell(), "Move in the text", "Editing"),
            or_text('right', lambda k: self._ring_bell(), "Move in the text", "Editing"),
        ] + [or_text(key, lambda k: self._skip(self.TIME_KEYS[k]),
                     f"{'Back' if delta < 0 else 'Forward'} "
                     f"{'1 minute' if abs(delta) == 60 else f'{abs(delta):g} s'}, Here with it")
             for key, delta in self.TIME_KEYS.items()
             ] + [KeyBinding(key, lambda k: False, "(as everywhere)", "Internal")
                  for key in self.SPEED_KEYS]
        # (a letter, é or ù: it types, names have it)
        if self.with_here and not marker_key().isalpha():
            own.append(or_text(marker_key(), lambda k: self._mark_here(),
                               "Here is where the playback is"))
        used = {kb.key for kb in own}
        return own + [kb for kb in super().get_key_bindings() if kb.key not in used]

    def _mark_here(self):
        self._here_is(self.interface.controller.current_position)

    def _backward(self):
        ctl = self.interface.controller
        if self.focus == "list" and ctl.is_playing:
            self.listening.moved = True
            self.interface.quiet_status("Playing backward" if ctl.toggle_reverse()
                                        else "Playing forward")

    def _handle_backspace(self) -> bool:
        super()._handle_backspace()
        self._emptied()
        return True

    def _handle_delete(self) -> bool:
        super()._handle_delete()
        self._emptied()
        return True

    def _emptied(self):
        """The text all erased: the list whole again, on the row it was on"""
        if not self.text_input.text:
            self._refresh()
            self.focus = "input"

    def _move(self, handler) -> bool:
        if not self.text_input.text:
            self.focus = "list"
        focus, index = self.focus, self.selected_index
        handler()
        if (focus, index) != (self.focus, self.selected_index):
            self._went()
        return True

    def _handle_up(self) -> bool:
        return self._move(super()._handle_up)

    def _handle_down(self) -> bool:
        return self._move(super()._handle_down)

    def _handle_tab(self) -> bool:
        """Something typed: completed; a number or a time is whole already
        (its row, with more than itself, would not be found again)"""
        if self._is_number(self.text_input.text.strip()):
            return self._handle_down()
        return super()._handle_tab()

    def _to_marker(self, delta: int):
        """The next marker of the list from the row selected, or the one
        before (not Here, nor a time)"""
        rows = [self.places.get(value) for _, value in self.filtered_items]
        step = range(self.selected_index + delta, len(rows) if delta > 0 else -1, delta)
        found = next((i for i in step if rows[i] is not None and not isinstance(rows[i], Moment)),
                     None)
        if found is None:
            self.interface.notice("No next marker" if delta > 0 else "No previous marker")
            return
        self.focus, self.selected_index = "list", found
        self._went()

    def _handle_enter(self) -> bool:
        text = self.text_input.text.strip()
        if not text:
            self.focus = "list"
            if self.filtered_items:
                self.on_select_callback(self.filtered_items[self.selected_index][1])
            return True
        # (a name in full is that marker, before any word it is made of)
        named = [m for m in self.offered() if m.name.lower() == text.lower()] \
            if self.focus != "list" and not self._is_number(text) else []
        can = [m for m in named if not self._why_not(m.time)]
        if named and not can:
            self.interface.notice(self._why_not(named[0].time))
            return True
        if len(can) == 1:
            # (itself: the numbers may not be those of the rows any more)
            value = str(can[0].number)
            self.places[value] = can[0]
            self.on_select_callback(value)
            return True
        if not named and self.focus != "list" and self.own_end and self.own \
                and text.lower() == "end":
            self.places["-"] = None
            self.on_select_callback("-")
            return True
        if not named and self.focus != "list" and self.own_end and not self.own and text.lower() == "end":
            self.interface.notice("Where the end is is not known" + self.interface.missing_note()
                                  + ": choose a marker or a time")
            return True
        if not self.filtered_items:
            # (there, but not to be chosen: why)
            project = self.interface.project
            marker = project.get_marker(int(text)) if text.isdecimal() else \
                next((m for m in project.markers if m.name.lower() == text.lower()), None)
            time = marker.time if marker is not None else None
            if marker is None and not text.isdecimal() and self._is_number(text):
                if not self.with_here:
                    self.interface.notice("A marker is needed here, not a time")
                    return True
                from ..commands import parse_time
                time = parse_time(text)
            why = self._why_not_typed(time) if time is not None else ""
            if why:
                self.interface.notice(why)
                return True
        typing, mode = self.focus != "list", self.interface.mode_manager.current_mode
        done = super()._handle_enter()
        if typing and self.focus == "list" and self.filtered_items \
                and self.interface.mode_manager.current_mode is mode:
            self._went()                # (several: the first one selected, and heard)
        return done

    def _help(self) -> str:
        what = "a marker or a time" if self.with_here else "a marker"
        return (f"{self.title}: Up/Down or type {what}, Space plays or pauses, Enter chooses, "
                "ESC cancels")

    def on_enter(self):
        GenericSelector.on_enter(self)
        self.focus = "list"
        self.interface.status_message = self._help()
