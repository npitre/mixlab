# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Marker-related modes"""

from .base import Mode, KeyBinding
from .top import TopView
from typing import List
from .. import automation_ui
from .tuning import LoopTuning
from ..screen import LineEdit, Page, Region, View, styled


class GotoMarkerMode(Mode):
    """Go to a marker by number ("12"), or to a time ("1:05:30", "2:10")

    Key bindings:
    - digits, ":" and ".": type the marker number or the time
    - Backspace: erase
    - Enter: go
    - ESC (or any other key): cancel
    """

    def __init__(self, interface):
        super().__init__(interface)
        self.name = "Go To"

        self.marker_input = LineEdit()

    def get_key_bindings(self) -> List[KeyBinding]:
        """Return key bindings for goto marker mode"""
        return [
            KeyBinding('<numbers>', lambda k: self._type(k), "Type the marker number or the time", "Input"),
            KeyBinding(':', lambda k: self._type(k), "Separate hours, minutes and seconds", "Input"),
            KeyBinding('.', lambda k: self._type(k), "Decimal point (seconds)", "Input"),
            KeyBinding('backspace', lambda k: self._erase(), "Erase", "Input"),
            KeyBinding('escape', lambda k: self._cancel(), "Cancel", "Navigation"),
            KeyBinding('enter', lambda k: self._execute() if self.marker_input.text else self._cancel(), "Go", "Input"),
            KeyBinding('<any>', lambda k: self._cancel(), "(any other key cancels)", "Internal"),
        ]

    def _type(self, key: str) -> bool:
        self.marker_input.set(self.marker_input.text + key)
        return True

    def _erase(self) -> bool:
        self.marker_input.set(self.marker_input.text[:-1])
        return True

    def _execute(self):
        """Go to the typed marker or time"""
        text = self.marker_input.text.strip()
        # Pop back first: the jump sets the status message
        self.interface.mode_manager.pop_mode()
        if not self.interface.project:
            self.interface.notice("No project loaded")
            return
        if ':' in text:
            from ..commands import parse_time
            from ..interface import format_time
            seconds = parse_time(text)
            if seconds is None:
                self.interface.notice(f"Invalid time: {text}")
                return
            self.interface.controller.seek(seconds)
            self.interface.status_message = f"Seeked to {format_time(seconds)}"
            return
        try:
            marker_num = int(text)
        except ValueError:
            self.interface.notice(f"Invalid marker number: {text}")
            return
        marker = self.interface.project.get_marker(marker_num)
        if marker:
            self.interface._jump_to_marker(marker)
        else:
            self.interface.notice(f"Marker {marker_num} not found")

    def _cancel(self):
        """Cancel goto mode (said once the screen below is back: it says
        its own as it comes back)"""
        self.interface.mode_manager.pop_mode()
        self.interface.status_message = "Go to cancelled"

    def view(self):
        line, at = self.marker_input.line("go to ")
        return View([Region([styled('', "Go to a marker number (12) or a time (1:05:30, "
                                        "2:10), then Enter:"), [], line], (2, at))])

    def on_enter(self):
        self.interface.status_message = "Go to: marker number or time, Enter to go, ESC to cancel"

        self.marker_input.set("")


class QuickKeyMode(Mode):
    """Put a quick access key (0-9) on a marker: the digit then jumps to it
    from anywhere.  The digit the marker has removes it; a digit another
    marker has moves to this one.  The screen lists the keys in use.
    """

    def __init__(self, interface, marker):
        super().__init__(interface)
        self.name = "Quick Key"
        self.marker = marker

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('<numbers>', lambda k: self._set(int(k)),
                       "Put that key on the marker (its own key: remove it)", "Input"),
            KeyBinding('escape', lambda k: self._cancel(), "Cancel", "Navigation"),
            KeyBinding('<any>', lambda k: self._cancel(), "(any other key cancels)", "Internal"),
        ]

    def _set(self, key: int) -> bool:
        project = self.interface.project
        self.interface.mode_manager.pop_mode()
        m = self.marker
        if m.key == key:
            project.set_marker_key(m, None)
            message = f"Key {key} removed from marker {m.number} ({m.name})"
        else:
            previous = project.set_marker_key(m, key)
            message = f"Key {key}: marker {m.number} ({m.name})"
            if previous is not None:
                message += f", no longer marker {previous.number} ({previous.name})"
        self.interface.status_message = message
        return True

    def _cancel(self) -> bool:
        self.interface.mode_manager.pop_mode()
        self.interface.status_message = "Quick key unchanged"
        return True

    def view(self):
        from ..interface import format_time
        m = self.marker
        page = Page()
        page.line(('class:bold', f"Quick key for marker {m.number} ({m.name}): press 0-9"),
                  f"{f' (its key, {m.key}, removes it)' if m.key is not None else ''}, ESC cancels",
                  at=True)
        page.blank()
        for key in range(10):
            on = self.interface.project.marker_for_key(key)
            text = f"{on.number:>3} {on.name} at {format_time(on.time)}" if on else "  -"
            page.line(f"  {key}  {text}", style='class:selected' if on is m else '')
        return page.view(wrap=True)

    def on_enter(self):
        self.interface.status_message = f"Quick key for marker {self.marker.number}: 0-9, ESC cancels"


def quick_key(interface, marker):
    interface.mode_manager.push_mode(QuickKeyMode(interface, marker))


class MarkersView(TopView):
    """The markers view: the markers in time order, then an End row

    The selection is the current marker (the last one reached), following
    the playback; marker 0, always at the start, is the Start row.

    Key bindings:
    - Up/Down: select a marker and go there (End: the end of the project)
    - Enter: the marker's screen
    - f: fine-tune the marker by ear
    - Rename: the : list (or Enter on the label in its screen)
    - d d: delete the marker and its automations
    - the top view keys and the global keys
    """

    moves_playback = ('up', 'down')

    def __init__(self, interface):
        super().__init__(interface)
        self.name = "Markers"
        self._chosen = None   # among markers at the same time, the one picked
        self._on_end = False  # End picked (a marker may sit at the end too)


    def view_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous marker (and go there)", "Markers"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next marker (and go there)", "Markers"),
            KeyBinding('enter', lambda k: self._open(), "The marker's screen", "Markers"),
            KeyBinding('f', lambda k: self._fine_tune(), "Fine-tune the marker by ear", "Markers"),
            KeyBinding('@rename', lambda k: self._rename(), "Rename the marker", "Markers"),
            KeyBinding('b', lambda k: self._quick_key(), "Quick key: a digit that jumps to the marker", "Markers"),
            KeyBinding('d', lambda k: self._delete(), "Delete the marker and its automations (press twice)", "Markers"),
        ]

    # -- rows -------------------------------------------------------------

    def _markers(self):
        if not self.interface.project:
            return []
        return sorted(self.interface.project.markers, key=lambda m: (m.time, m.number))

    def _at_end(self) -> bool:
        from ..hotkeys import MARKER_TOLERANCE
        controller = self.interface.controller
        length = controller.get_length()
        return bool(length) and controller.current_position >= length - MARKER_TOLERANCE

    def _selected_row(self) -> int:
        """The current marker's row (len(markers) for End)"""
        from ..hotkeys import MARKER_TOLERANCE
        markers = self._markers()
        if not markers:
            return 0
        current = self.interface.current_marker()
        if self._at_end():
            length = self.interface.controller.get_length()
            # The End row, unless a marker is there and End was not picked
            if self._on_end or current is None or current.time < length - MARKER_TOLERANCE:
                return len(markers)
        self._on_end = False
        if current is None:
            return 0
        chosen = self._chosen
        if chosen in markers and abs(chosen.time - current.time) < MARKER_TOLERANCE:
            current = chosen
        return markers.index(current)

    def _selected(self):
        """The selected marker, None on the End row (with the status set)"""
        markers = self._markers()
        row = self._selected_row()
        if row >= len(markers):
            self.interface.notice("That is the end of the project: no marker there")
            return None
        return markers[row]

    # -- actions ----------------------------------------------------------

    def _navigate(self, delta: int) -> bool:
        from ..interface import format_time
        markers = self._markers()
        if not markers:
            self.interface.notice("No markers")
            return True
        row = self._selected_row() + delta
        if row < 0:
            self.interface.notice("Already at top")
            return True
        if row > len(markers):
            self.interface.notice("Already at bottom")
            return True
        if row == len(markers):
            length = self.interface.controller.get_length()
            self.interface.controller.seek(length)
            self._chosen = None
            self._on_end = True
            self.interface.status_message = f"End at {format_time(length)}"
            return True
        self._chosen = markers[row]
        self._on_end = False
        self.interface._jump_to_marker(markers[row])
        return True

    def _open(self) -> bool:
        marker = self._selected()
        if marker:
            self.interface.mode_manager.push_mode(MarkerScreen(self.interface, marker))
        return True

    def _fine_tune(self) -> bool:
        marker = self._selected()
        if marker:
            fine_tune(self.interface, marker)
        return True

    def _quick_key(self) -> bool:
        marker = self._selected()
        if marker:
            quick_key(self.interface, marker)
        return True

    def _rename(self) -> bool:
        marker = self._selected()
        if marker:
            rename_marker(self.interface, marker)
        return True

    def _delete(self) -> bool:
        marker = self._selected()
        if not marker:
            return True
        if marker.number == 0:
            self.interface.notice("Marker 0 is the start: it cannot be deleted")
            return True
        extra = f" and its {len(marker.automations)} automation(s)" if marker.automations else ""
        project = self.interface.project
        starting = len(project.stretches_from(marker))
        ending = len([st for st in project.stretches if st.end is marker])
        if starting:
            extra += f", the {starting} stretch(es) starting there"
        if ending:
            extra += f" ({ending} stretch(es) ending there will end at the next marker)"
        if not self.confirm(('delete', marker),
                            f"Delete marker {marker.number} ({marker.name}){extra}? Press d again to confirm"):
            return True
        removed = self.interface.project.remove_marker(marker.number)
        if removed is None:
            return True
        self.interface.param_service.refresh_automations(removed)
        from ..project import Automation
        removed = [a for a in removed if isinstance(a, Automation)]
        if self.interface.last_marker_jump is marker:
            self.interface.last_marker_jump = None
        if self._chosen is marker:
            self._chosen = None
        msg = f"Deleted marker {marker.number}: {marker.name}"
        if removed:
            msg += f" and {len(removed)} automation(s)"
        self.interface.status_message = msg
        return True

    # -- display ----------------------------------------------------------

    def view(self):
        from ..interface import format_time
        from ..keyboard import key_above_enter
        markers = self._markers()
        selected = self._selected_row()
        page = Page()
        page.line(f"Markers ({len(markers)})", style='class:bold')
        page.line(f"  {'#':>3}  {'Key':>3}  {'Name':<30} {'Time':>12}  {'Autos':>5}  Stretches")
        page.head()
        for i, marker in enumerate(markers):
            autos = len(marker.automations)
            key = marker.key if marker.key is not None else ''
            page.line(f"{'>' if i == selected else ' '} {marker.number:>3}  {key:>3}  "
                      f"{marker.name[:30]:<30} {format_time(marker.time):>12}  "
                      f"{autos if autos else '':>5}  {stretches_text(self.interface.project, marker)}",
                      style='class:selected' if i == selected else '', at=i == selected)
        length = self.interface.controller.get_length()
        end = len(markers) == selected
        page.line(f"{'>' if end else ' '} {'':>3}  {'':>3}  {'End':<30} {format_time(length or 0.0):>12}",
                  style='class:selected' if end else '', at=end)
        page.foot()
        page.blank()
        page.line(f"Enter marker, f fine-tune, b quick key, d d delete, "
                  f"{key_above_enter()} new marker, Left/Right other views")
        # (its stretches all listed: a long row goes on below)
        return page.view(wrap=True)

    def on_enter(self):
        self.interface.status_message = "Markers - Up/Down go to a marker, Enter its screen, Left/Right other views"


def stretches_text(project, marker) -> str:
    """The stretches starting at a marker, shortly: Talk -> 16, -> end"""
    if project is None:
        return ""
    texts = []
    for st in project.stretches_from(marker):
        end = st.end.number if st.end is not None else "end"
        texts.append(f"{st.scene.name + ' ' if st.scene else ''}-> {end}")
    return ", ".join(texts)


def describe_marker(marker, project=None) -> str:
    from ..interface import format_time
    autos = len(marker.automations)
    extra = f", {autos} automation(s)" if autos else ""
    stretches = stretches_text(project, marker)
    if stretches:
        extra += f", stretch {stretches}"
    key = f", key {marker.key}" if marker.key is not None else ""
    return f"Marker {marker.number}: {marker.name} at {format_time(marker.time)}{key}{extra}"


def rename_marker(interface, marker):
    def submit(name):
        marker.name = name
        interface.project.dirty = True
        interface.status_message = f"Marker {marker.number} renamed to {name}"

    interface.prompt_text(f"Name for marker {marker.number}", submit, initial=marker.name,
                          prompt="Name: ", validate=lambda t: None if t else "Name cannot be empty")


def move_marker(interface, marker, time: float):
    """Move a marker (with its automations)"""
    from ..interface import format_time
    try:
        autos = interface.project.move_marker(marker, time)
    except ValueError as e:
        interface.notice(str(e))
        return
    interface.param_service.refresh_automations(autos)
    interface.status_message = f"Moved marker {marker.number} to {format_time(marker.time)}"


def fine_tune(interface, marker):
    if marker.number == 0:
        interface.notice("Marker 0 always stays at the start")
        return
    interface.mode_manager.push_mode(MarkerTuneMode(interface, marker))


class MarkerScreen(Mode):
    """A marker: its label, its time, the point automations it carries,
    the stretches starting there (their ramps and values) and those ending
    there

    Key bindings:
    - Up/Down: select a line
    - Enter: on the label rename, on the time type it, on an automation or
      a stretch's value adjust it or type it (ParamAdjustMode), on a
      stretch change its end, on a ramp (a stretch's, a step automation's,
      the line under it) type its duration
    - h: move the marker here (the current position), with its automations
    - f: fine-tune by ear
    - on an automation: t type (step before its marker, step after,
      envelope), c copy to other tracks, d d remove
    - on a stretch's ramp: i inner, o outer
    - on a stretch or its value: d d remove
    - Left/ESC: back to the markers
    """

    def __init__(self, interface, marker):
        super().__init__(interface)
        self.name = "Marker"
        self.marker = marker
        self.selected_idx = 0

    def gone(self):
        project = self.interface.project
        if project is None or self.marker not in project.markers:
            return f"Marker {self.marker.number} is gone"
        return None

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous line", "Navigation"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next line", "Navigation"),
            KeyBinding('enter', lambda k: self._enter(),
                       "Rename; type the time; adjust or type a value; a stretch's end; a ramp's duration",
                       "Actions"),
            KeyBinding('h', lambda k: self._move_here(), "Move the marker here, with its automations", "Actions"),
            KeyBinding('f', lambda k: fine_tune(self.interface, self.marker), "Fine-tune by ear", "Actions"),
            KeyBinding('b', lambda k: quick_key(self.interface, self.marker),
                       "Quick key: a digit that jumps to the marker", "Actions"),
            KeyBinding('t', lambda k: self._toggle_type(),
                       "The automation's type: step before its marker, step after, envelope", "Automation"),
            KeyBinding('i', lambda k: self._ramp_side("inner"), "The stretch's ramp inside it", "Automation"),
            KeyBinding('o', lambda k: self._ramp_side("outer"), "The stretch's ramp outside it", "Automation"),
            KeyBinding('c', lambda k: self._copy(), "Copy the automation to other tracks", "Automation"),
            KeyBinding('d', lambda k: self._delete(), "Remove the automation, the stretch or its value (press twice)", "Automation"),
            KeyBinding('left', lambda k: self._exit(), "Back to the markers", "Navigation"),
            KeyBinding('escape', lambda k: self._exit(), "Back to the markers", "Navigation"),
        ]

    # -- data -------------------------------------------------------------

    def _order(self, item):
        """Track, effect and parameter order of an automation or value"""
        tracks = self.interface.project.all_tracks()
        track = item.track
        t = tracks.index(track) if track in tracks else len(tracks)
        e = track.effects.index(item.effect) if item.effect in track.effects else 0
        p = item.effect.parameters.index(item.parameter) if item.parameter in item.effect.parameters else 0
        return (t, e, p)

    def _automations(self):
        """The marker's automations in track, effect and parameter order"""
        return sorted(self.marker.automations, key=self._order)

    def _stretches(self):
        project = self.interface.project
        return sorted(project.stretches_from(self.marker), key=lambda s: -s.end_time)

    def _ending(self):
        project = self.interface.project
        return [s for s in project.stretches if s.end is self.marker]

    def _row_list(self):
        """The selectable lines: ("label",), ("time",), ("auto", a) and
        under a step one ("step", a), ("stretch", s), ("entry", s),
        ("exit", s), ("value", s, v), ("ends", s)"""
        rows = [("label",), ("time",)]
        for a in self._automations():
            rows.append(("auto", a))
            if a.type == "step":
                rows.append(("step", a))
        for stretch in self._stretches():
            rows += [("stretch", stretch), ("entry", stretch), ("exit", stretch)]
            rows += [("value", stretch, v) for v in sorted(stretch.all_values(), key=self._order)]
        rows += [("ends", s) for s in self._ending()]
        return rows

    def _rows(self) -> int:
        return len(self._row_list())

    def _row(self):
        rows = self._row_list()
        self.selected_idx = max(0, min(self.selected_idx, len(rows) - 1))
        return rows[self.selected_idx]

    def _selected(self, quiet=False):
        """The selected automation, or None (status set unless quiet)"""
        row = self._row()
        # (its ramp's line counts as the automation)
        if row[0] not in ("auto", "step"):
            if not quiet:
                self.interface.status_message = "Select an automation first (Down)"
            return None
        return row[1]

    def _target(self, row):
        """A stretch value's row as an edit target (services.Target)"""
        from ..services import Target
        _, stretch, v = row
        return Target(self.interface.param_service, v.track, v.effect, v.parameter, "stretch", stretch,
                      time=stretch.start.time)

    def _effect_label(self, auto) -> str:
        track, effect = auto.track, auto.effect
        same = [e for e in track.effects if e.effect_id == effect.effect_id]
        if len(same) > 1:
            return f"{effect.name} #{track.instance_of(effect) + 1}"
        return effect.name

    def _type_label(self, auto, short: bool = False) -> str:
        if auto.type != "step":
            return "envelope"
        project = self.interface.project
        side = auto.side or project.point_side
        if auto.ramp_duration is None:
            return (f"step {project.default_automation_step_ramp:g}s {side}"
                    + ("" if short else " (default)"))
        return f"step {auto.ramp_duration:g}s {side}"

    def _step_text(self, auto) -> str:
        """"Ramp 0.5s" (a step automation's: the time its step takes;
        "(default)" when it is the project's)"""
        project = self.interface.project
        if auto.ramp_duration is None:
            return f"Ramp {project.default_automation_step_ramp:g}s (default)"
        return f"Ramp {auto.ramp_duration:g}s"

    def _describe(self, auto) -> str:
        return (f"{auto.track.name}: {self._effect_label(auto)} {auto.parameter.name} = "
                f"{self._format(auto, auto.value)}, {self._type_label(auto)}")

    def _format(self, auto, value) -> str:
        from ..effects import effect_info
        info = effect_info(auto.effect.effect_id)
        param = info.param(auto.parameter.name) if info else None
        return param.format(value) if param else f"{value:g}"

    def _stretch_name(self, stretch) -> str:
        from ..services import stretch_span
        what = f"{stretch.scene.name} scene" if stretch.scene else "values"
        return f"Stretch {stretch_span(stretch)}: {what}"

    def _ramp_text(self, stretch, which) -> str:
        """"Exit ramp   inner 1.2s (duration: default)": where what is not
        the stretch's own comes from"""
        side, duration = stretch.ramp(self.interface.project, which)
        own = getattr(stretch, which)
        scene = getattr(stretch.scene, which) if stretch.scene else None

        def origin(attr):
            if getattr(own, attr) is not None:
                return None
            return "scene" if scene is not None and getattr(scene, attr) is not None else "default"

        sources = {"side": origin("side"), "duration": origin("duration")}
        inherited = {k: v for k, v in sources.items() if v}
        if len(inherited) == 2 and len(set(inherited.values())) == 1:
            note = f" ({next(iter(inherited.values()))})"
        elif inherited:
            note = " (" + ", ".join(f"{k}: {v}" for k, v in inherited.items()) + ")"
        else:
            note = ""
        label = "Entry ramp" if which == 'entry' else "Exit ramp"
        return f"{label:<10}  {side} {duration:g}s{note}"

    def _value_origin(self, stretch, v) -> str:
        if stretch.scene is None:
            return ""
        if stretch.own_value(v.parameter) is None:
            return "scene"
        return "override" if stretch.scene.own_value(v.parameter) is not None else "added"

    def _describe_row(self, row) -> str:
        from ..interface import format_time
        from ..services import stretch_span
        kind = row[0]
        if kind == "label":
            return f"Label: {self.marker.name}"
        if kind == "time":
            return f"Time: {format_time(self.marker.time)}"
        if kind == "auto":
            return self._describe(row[1])
        if kind == "step":
            return f"{self._step_text(row[1])}: Enter changes it"
        stretch = row[1]
        if kind == "stretch":
            return self._stretch_name(stretch)
        if kind in ("entry", "exit"):
            return self._ramp_text(stretch, kind)
        if kind == "ends":
            what = f" ({stretch.scene.name})" if stretch.scene else ""
            return f"Ends here: stretch {stretch_span(stretch)}{what}"
        v = row[2]
        origin = self._value_origin(stretch, v)
        return (f"{v.track.name}: {self._effect_label(v)} {v.parameter.name} = "
                f"{self._format(v, v.value)}{f' ({origin})' if origin else ''}")

    def _changed(self, auto, message):
        self.interface.param_service.refresh(auto.track, auto.effect, auto.parameter)
        self.interface.status_message = message

    def _stretch_changed(self, stretch, message):
        self.interface.project.dirty = True
        self.interface.param_service.refresh_automations(stretch.all_values())
        self.interface.status_message = message

    # -- actions ----------------------------------------------------------

    def _navigate(self, delta: int) -> bool:
        rows = self._rows()
        self.selected_idx = (self.selected_idx + delta) % rows
        text = self._describe_row(self._row())
        self.interface.status_message = text
        return True

    def _enter(self) -> bool:
        row = self._row()
        kind = row[0]
        if kind == "label":
            rename_marker(self.interface, self.marker)
        elif kind == "time":
            self._type_time()
        elif kind == "auto":
            self._adjust()
        elif kind == "stretch":
            self._change_end(row[1])
        elif kind in ("entry", "exit"):
            self._edit_ramp()
        elif kind == "step":
            self._edit_ramp()
        elif kind == "value":
            self._adjust()
        else:
            self._say(self._describe_row(row))
        return True

    def _say(self, text):
        self.interface.status_message = text

    def _change_end(self, stretch):
        from ..services import stretch_span

        def done(end):
            stretch.end = end
            self._stretch_changed(stretch, f"{self._stretch_name(stretch)}")

        automation_ui.ask_end_marker(self.interface, self.marker, f"Stretch {stretch_span(stretch)}", done)

    def _type_time(self):
        from ..interface import format_time
        from ..commands import parse_time
        if self.marker.number == 0:
            self.interface.notice("Marker 0 always stays at the start")
            return

        def validate(text):
            return None if parse_time(text) is not None else "Expected seconds, M:SS or H:MM:SS"

        self.interface.prompt_text(
            f"Time for marker {self.marker.number} ({self.marker.name})",
            lambda text: move_marker(self.interface, self.marker, parse_time(text)),
            initial=format_time(self.marker.time), prompt="Time: ", validate=validate,
            value=True)

    def _move_here(self) -> bool:
        if self.marker.number == 0:
            self.interface.notice("Marker 0 always stays at the start")
            return True
        move_marker(self.interface, self.marker, self.interface.controller.current_position)
        return True

    def _info(self, auto):
        from ..effects import effect_info
        info = effect_info(auto.effect.effect_id)
        return info.param(auto.parameter.name) if info else None

    def _adjust(self) -> bool:
        """An automation's or a stretch's value: the adjust screen"""
        from .effect import ParamAdjustMode
        row = self._row()
        if row[0] == "value":
            v = row[2]
            self.interface.mode_manager.push_mode(
                ParamAdjustMode(self.interface, v.track, v.effect, v.parameter, automation=self._target(row)))
            return True
        auto = self._selected()
        if auto:
            self.interface.mode_manager.push_mode(
                ParamAdjustMode(self.interface, auto.track, auto.effect, auto.parameter, automation=auto))
        return True

    def _toggle_type(self) -> bool:
        """Step before its marker -> step after -> envelope -> step before"""
        auto = self._selected()
        if auto:
            side = auto.side or self.interface.project.point_side
            if auto.type != "step":
                auto.type, auto.side = "step", "before"
            elif side == "before":
                auto.side = "after"
            else:
                auto.type = "envelope"
            self._changed(auto, f"{auto.parameter.name}: {self._type_label(auto)}")
        return True

    def _edit_ramp(self) -> bool:
        """Enter on a ramp: a stretch's, or a step automation's (its
        line under it)"""
        from .effect import prompt_ramp
        row = self._row()
        if row[0] in ("entry", "exit"):
            self._prompt_stretch_ramp(row[1], row[0])
        elif row[0] == "step":
            prompt_ramp(self.interface, row[1])
        return True

    def _prompt_stretch_ramp(self, stretch, which):
        from ..layers import Ramp
        ramp = getattr(stretch, which)

        def validate(text):
            if not text.strip():
                return None
            try:
                return None if float(text) >= 0 else "Zero or more"
            except ValueError:
                return "Not a number"

        def submit(text):
            setattr(stretch, which, Ramp(ramp.side, float(text) if text.strip() else None))
            self._stretch_changed(stretch, self._ramp_text(stretch, which))

        self.interface.prompt_text(
            f"{which.capitalize()} ramp of the stretch in seconds (empty: the scene's or the default)",
            submit, initial="" if ramp.duration is None else f"{ramp.duration:g}", prompt="Ramp: ",
            validate=validate, value=True)

    def _ramp_side(self, side) -> bool:
        from ..layers import Ramp
        row = self._row()
        if row[0] not in ("entry", "exit"):
            self.interface.status_message = "Select a stretch's entry or exit ramp first"
            return True
        stretch, which = row[1], row[0]
        setattr(stretch, which, Ramp(side, getattr(stretch, which).duration))
        self._stretch_changed(stretch, self._ramp_text(stretch, which))
        return True

    def _delete(self) -> bool:
        row = self._row()
        if row[0] == "stretch":
            stretch = row[1]
            if self.confirm(('delete', stretch),
                            f"Remove the {self._stretch_name(stretch)}? Press d again to confirm"):
                touched = self.interface.project.remove_stretch(stretch)
                self.interface.param_service.refresh_automations(touched)
                self._say(f"Removed the {self._stretch_name(stretch)}")
                self._row()
            return True
        if row[0] == "value":
            _, stretch, v = row
            if stretch.own_value(v.parameter) is None:
                self.interface.notice(f"{v.parameter.name} is the {stretch.scene.name} scene's "
                                      f"(the scenes view changes the scene)")
                return True
            if self.confirm(('delete', stretch, v.parameter),
                            f"Remove {self._describe_row(row)}? Press d again to confirm"):
                stretch.remove_value(v.parameter)
                if not stretch.values and stretch.scene is None:
                    self.interface.project.remove_stretch(stretch)
                self.interface.project.dirty = True
                self.interface.param_service.refresh(v.track, v.effect, v.parameter)
                self._say(f"Removed {v.parameter.name} of {v.track.name} from the stretch")
                self._row()
            return True
        auto = self._selected()
        if not auto:
            return True
        if not self.confirm(('delete', auto),
                            f"Remove {self._describe(auto)}? Press d again to confirm"):
            return True
        auto.remove()
        self._changed(auto, f"Removed {auto.parameter.name} of {auto.track.name} from marker {self.marker.number}")
        self._row()  # clamp the selection
        return True

    def _copy_targets(self, auto):
        """Other tracks having the same effect (same instance) and parameter

        Returns a list of (track, effect, parameter, existing automation or None).
        """
        instance = auto.track.instance_of(auto.effect) or 0   # None: only one
        targets = []
        for track in self.interface.project.tracks:
            if track is auto.track:
                continue
            same = [e for e in track.effects if e.effect_id == auto.effect.effect_id]
            if instance >= len(same):
                continue
            effect = same[instance]
            param = next((p for p in effect.parameters if p.name == auto.parameter.name), None)
            if param is None:
                continue
            existing = next((a for a in param.automations if a.marker is self.marker), None)
            targets.append((track, effect, param, existing))
        return targets

    def _copy_to(self, auto, targets):
        from ..project import Automation
        for track, effect, param, existing in targets:
            copy = existing
            if copy is None:
                copy = Automation(self.marker, track, effect, param, auto.value)
                self.marker.automations.append(copy)
                param.automations.append(copy)
                param.automations.sort(key=lambda a: a.marker.time)
            copy.value = auto.value
            copy.type = auto.type
            copy.ramp_duration = auto.ramp_duration
            copy.side = auto.side
            self.interface.param_service.refresh(track, effect, param)
        names = ", ".join(t.name for t, _, _, _ in targets)
        self.interface.status_message = f"Copied {auto.parameter.name}={auto.value:g} to {names}"

    def _copy(self) -> bool:
        from ..widgets.selector import GenericSelector
        auto = self._selected()
        if not auto:
            return True
        targets = self._copy_targets(auto)
        if not targets:
            self.interface.notice(f"No other track has {self._effect_label(auto)}")
            return True

        def label(target):
            track, _, _, existing = target
            index = self.interface.project.tracks.index(track) + 1
            note = f" (replaces {existing.value:g})" if existing else ""
            return f"{index:2d}. {track.name}{note}"

        def get_items(text):
            items = [(f"All {len(targets)} tracks having {self._effect_label(auto)}", "all")]
            items += [(label(t), str(i)) for i, t in enumerate(targets)]
            text = text.lower()
            return [item for item in items if text in item[0].lower()] if text else items

        def on_select(value):
            self.interface.mode_manager.pop_mode()
            chosen = targets if value == "all" else [targets[int(value)]]
            self._copy_to(auto, chosen)

        def on_cancel():
            self.interface.mode_manager.pop_mode()
            self.interface.status_message = "Copy cancelled"

        self.interface.mode_manager.push_mode(GenericSelector(
            interface=self.interface,
            title=f"Copy {auto.parameter.name}={auto.value:g}, {self._type_label(auto)}, at marker "
                  f"{self.marker.number} to",
            get_items=get_items, on_select=on_select, on_cancel=on_cancel, prompt="Filter: "))
        return True

    def _exit(self) -> bool:
        self.interface.mode_manager.pop_mode()
        return True

    # -- display ----------------------------------------------------------

    def view(self):
        """The marker's label and time, its automations, the stretches
        starting there (their ramps and values), those ending there; a
        selectable line each (_row_list, in the same order)"""
        from ..interface import format_time
        from ..services import stretch_span
        m = self.marker
        self._row()             # (the selection kept among the rows)
        page = Page()
        count = 0

        def line(text):
            nonlocal count
            selected = count == self.selected_idx
            count += 1
            page.line(f"{'>' if selected else ' '} {text}", style='class:selected' if selected else '',
                      at=selected)

        key = f"   quick key {m.key}" if m.key is not None else ""
        page.line(f"Marker {m.number}{key}", style='class:bold')
        line(f"Label  {m.name}")
        line(f"Time   {format_time(m.time)}")
        page.blank()
        page.line(f"  {'Track':<15} {'Effect':<18} {'Parameter':<14} {'Value':>10}  Type",
                  style='class:header')
        autos = self._automations()
        if not autos:
            page.line("  No automations: go to this marker, set a value there and press Shift+A.")
        for auto in autos:
            # (the type without "(default)": the status line says it)
            line(f"{auto.track.name[:15]:<15} {self._effect_label(auto)[:18]:<18} "
                 f"{auto.parameter.name[:14]:<14} {self._format(auto, auto.value)[:10]:>10}  "
                 f"{self._type_label(auto, short=True)}")
            if auto.type == "step":
                line("  " + self._step_text(auto))
        for stretch in self._stretches():
            page.blank()
            line(self._stretch_name(stretch))
            line("  " + self._ramp_text(stretch, "entry"))
            line("  " + self._ramp_text(stretch, "exit"))
            for v in sorted(stretch.all_values(), key=self._order):
                origin = self._value_origin(stretch, v)
                line(f"  {v.track.name[:13]:<13} {self._effect_label(v)[:18]:<18} "
                     f"{v.parameter.name[:14]:<14} {self._format(v, v.value)[:10]:>10}  {origin}")
        ending = self._ending()
        if ending:
            page.blank()
        for stretch in ending:
            what = f" ({stretch.scene.name})" if stretch.scene else ""
            line(f"Ends here: stretch {stretch_span(stretch)}{what}")
        page.foot()
        page.blank()
        page.line("Enter edit, h move here, f fine-tune, b quick key, Left back")
        page.line("automation: Enter adjust, t type, c copy, d d remove; stretch: Enter its end, "
                  "d d remove")
        page.line("ramp: Enter its duration, i/o inner/outer; value: Enter adjust, d d remove; "
                  "Shift+U a stretch, Shift+S a scene (from the marker played, not necessarily this one)")
        # (a long row goes on below: none is cut)
        return page.view(wrap=True)

    def on_enter(self):
        if self.marker not in (self.interface.project.markers if self.interface.project else []):
            # Deleted meanwhile
            self.interface.mode_manager.pop_mode()
            return
        self.interface.status_message = describe_marker(self.marker, self.interface.project)


class MarkerTuneMode(LoopTuning):
    """Fine-tune marker positions by ear

    The marker moves with the time keys (Insert/Delete 1 ms, Home/End
    10 ms, PageUp/PageDown 100 ms) and a short region before, across or
    after it (Left/Right) plays in a loop, restarted at every move so the
    new placement is heard right away.  , and .: shorter/longer loop (as
    when repeating); Ctrl+arrows: speed.  Changes apply live; Enter keeps them, ESC puts
    every marker touched back where it was.
    """

    # An edit Escape puts back: undo waits (MixLabInterface.editing)
    holds_edit = "tuning the markers"
    POINT = "the marker"

    def __init__(self, interface, marker):
        super().__init__(interface)
        self.name = "Marker Fine-Tune"
        self.marker = marker
        self.original = {marker: marker.time}   # every marker touched

    def anchor(self) -> float:
        return self.marker.time

    def get_key_bindings(self) -> List[KeyBinding]:
        moves = [KeyBinding(key, lambda k: self._move(self.MOVES[k]),
                            f"Move the marker {'earlier' if delta < 0 else 'later'} by "
                            f"{self._ms(abs(delta))}", "Move")
                 for key, delta in self.MOVES.items()]
        return moves + [
            KeyBinding('u', lambda k: self._undo(), "Put this marker back where it was", "Move"),
        ] + self.loop_bindings() + [
            KeyBinding('tab', lambda k: self._switch(+1), "Next marker (in time)", "Markers"),
            KeyBinding('s-tab', lambda k: self._switch(-1), "Previous marker (in time)", "Markers"),
            KeyBinding('enter', lambda k: self._finish(keep=True), "Keep the new positions and exit", "Exit"),
            KeyBinding('escape', lambda k: self._finish(keep=False), "Put the markers back and exit", "Exit"),
        ]

    # -- helpers ----------------------------------------------------------

    def _position_text(self) -> str:
        from ..interface import format_time
        moved = self.marker.time - self.original.get(self.marker, self.marker.time)
        return f"Marker {self.marker.number} at {format_time(self.marker.time)} ({moved:+.3f} s)"

    def _set_time(self, marker, time) -> bool:
        """Move a marker; False (said) when a stretch forbids it"""
        try:
            autos = self.interface.project.move_marker(marker, time)
        except ValueError as e:
            self._say(str(e))
            return False
        self.interface.param_service.refresh_automations(autos)
        return True

    def _markers(self):
        return sorted((m for m in self.interface.project.markers if m.number != 0),
                      key=lambda m: (m.time, m.number))

    # -- actions ----------------------------------------------------------

    def _move(self, delta: float) -> bool:
        state = self._loop_state()
        if not self._set_time(self.marker, max(0.001, round(self.marker.time + delta, 6))):
            return True
        self._restart_loop(state)
        self._say(self._position_text())
        return True

    def _undo(self) -> bool:
        state = self._loop_state()
        self._set_time(self.marker, self.original[self.marker])
        self._restart_loop(state)
        self._say(self._position_text())
        return True

    def _switch(self, delta: int) -> bool:
        state = self._loop_state()
        markers = self._markers()
        if self.marker not in markers:
            return True
        i = markers.index(self.marker) + delta
        if not 0 <= i < len(markers):
            self.interface.notice("Already at the first marker" if delta < 0
                                  else "Already at the last marker")
            return True
        self.marker = markers[i]
        self.original.setdefault(self.marker, self.marker.time)
        self._restart_loop(state)
        self._say(f"{self._position_text()}: {self.marker.name}")
        return True

    def _finish(self, keep: bool) -> bool:
        from ..interface import format_time
        controller = self.interface.controller
        was_looping = controller.is_looping
        controller.loop_stop()
        moved = [m for m, t in self.original.items() if m.time != t]
        if not keep:
            for marker in moved:
                self._set_time(marker, self.original[marker])
        self.interface.last_marker_jump = self.marker
        self.interface.last_marker_jump_time = self.marker.time
        controller.seek(self.marker.time)
        if was_looping:
            # The loop was playing: playback goes on, from the marker
            controller.play()
        self.interface.mode_manager.pop_mode()
        if not moved:
            self._say("No marker moved")
        elif keep:
            self._say("Moved " + ", ".join(f"marker {m.number} to {format_time(m.time)}" for m in moved))
        else:
            self._say(f"Put {len(moved)} marker(s) back")
        return True

    # -- display ----------------------------------------------------------

    def view(self):
        from ..interface import format_time
        m = self.marker
        markers = sorted(self.interface.project.markers, key=lambda x: (x.time, x.number))
        idx = markers.index(m) if m in markers else -1
        prev = markers[idx - 1] if idx > 0 else None
        nxt = markers[idx + 1] if 0 <= idx < len(markers) - 1 else None

        page = Page()
        page.line(f"Fine-tune marker {m.number}: {m.name}", style='class:bold')
        page.line(f"Position   {format_time(m.time)}   (was {format_time(self.original[m])}, "
                  f"moved {m.time - self.original[m]:+.3f} s)", at=True)
        page.line(self.loop_line())
        page.line(f"Previous   {f'{prev.number} {prev.name} at {format_time(prev.time)}' if prev else '-'}")
        page.line(f"Next       {f'{nxt.number} {nxt.name} at {format_time(nxt.time)}' if nxt else '-'}")
        page.blank()
        page.line("Automations at this marker:", style='class:bold')
        if not m.automations:
            page.line("  none")
        for auto in m.automations:
            if auto.type == "step":
                ramp = auto.ramp_duration
                kind = (f"step {ramp:g}s" if ramp is not None
                        else f"step {self.interface.project.default_automation_step_ramp:g}s (default)")
            else:
                kind = "envelope"
            page.line(f"  {auto.track.name}: {auto.effect.name} {auto.parameter.name} = "
                      f"{auto.value:g}, {kind}")
        page.blank()
        page.line("Insert/Delete +/-1 ms, Home/End +/-10 ms, PageUp/PageDown +/-100 ms; "
                  "Left/Right loop before/across/after, , and . loop length, Ctrl+arrows speed;")
        page.line("Space loop, Tab next marker, u undo this marker, Enter keep, ESC put back")
        return page.view(wrap=True)

    def on_enter(self):
        controller = self.interface.controller
        if controller.is_playing and (not controller.is_looping or controller.repeating):
            # Playing (or repeating): the loop takes over at once
            controller.loop_play(*self._region())
        self._say(f"Fine-tune {self._position_text()} - Insert/Delete Home/End PageUp/PageDown move, "
                  "Space loops, Enter keeps, ESC puts back")
