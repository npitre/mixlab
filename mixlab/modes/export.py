# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Export: the export screen (its range, format and file: the project's
export settings), then the screen shown while the mix is rendered"""

import threading
from typing import List

from .base import Mode, KeyBinding
from ..keyboard import TIME_LETTERS
from ..project import Moment
from ..screen import Page

# Keys that only move or change playback: the export goes on meanwhile
# (it renders a copy of the mix), so they pass to the global keys
LISTENING_KEYS = (' ', 'backspace', 'insert', 'delete', 'home', 'end', 'pageup',
                  'pagedown', 'tab', 's-tab', 'r', ',', '.', 'c-left', 'c-right', 'c-up',
                  'c-down') + tuple(TIME_LETTERS) + tuple(str(n) for n in range(10))


class ExportMode(Mode):
    """Displays export progress; ESC cancels.  Playback goes on: playing,
    seeking, markers, repeat and speed keys work; the others (changes to
    the mix, other screens, commands) are ignored until it is done.

    The render itself runs in a worker thread (see
    MixLabInterface.export_project), which calls finish() when done.
    """

    def __init__(self, interface, output_path, cancel: threading.Event):
        super().__init__(interface)
        self.name = "Export"
        self.output_path = output_path
        self.cancel = cancel
        self.progress = 0.0

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('escape', lambda k: self._cancel(), "Cancel export", "Actions"),
        ] + [
            KeyBinding(key, lambda k: False, "(playback keys work during export)", "Internal")
            for key in LISTENING_KEYS
        ] + [
            KeyBinding('?', lambda k: True, "(ignored)", "Internal"),
            KeyBinding('<any>', lambda k: self._busy(), "(ignored during export)", "Internal"),
        ]

    def _busy(self):
        self.interface.status_message = f"Exporting... {self.progress:.0f}% - ESC to cancel"
        return True

    def _cancel(self):
        self.cancel.set()
        self.interface.status_message = "Cancelling export..."
        return True

    def view(self):
        page = Page()
        page.line(f"Exporting to {self.output_path}", style='class:bold', at=True)
        page.line(f"Progress: {self.progress:5.1f}%")
        page.line("Press ESC to cancel.  Playback keys work meanwhile.")
        return page.view(wrap=True)

    def on_enter(self):
        self.interface.status_message = "Exporting... - ESC to cancel"

    def finish(self, result, error):
        """Called in the UI thread when the render is over: what was
        written (see MixEngineController.render_to_file), None if
        cancelled.  A completed export leaves the export screen too; the
        status line keeps what happened"""
        from ..engine import describe_export
        manager = self.interface.mode_manager
        if manager.current_mode is self:
            manager.pop_mode()
            if result and not error and isinstance(manager.current_mode, ExportSettingsMode):
                manager.pop_mode()
        if error:
            self.interface.status_message = f"Export failed: {error}"
        elif result:
            self.interface.status_message = (f"Exported to {self.output_path.name}: "
                                             f"{describe_export(result)}"
                                             + self.interface.missing_note())
        else:
            self.interface.status_message = "Export cancelled (previous export, if any, left untouched)"
        self.interface.refresh()


def clock(seconds: float) -> str:
    """A time as H:MM:SS.mmm (M:SS.mmm under an hour)"""
    millis = round(max(0.0, seconds) * 1000)
    hours, rest = divmod(millis, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs = rest / 1000
    return f"{hours}:{minutes:02d}:{secs:06.3f}" if hours else f"{minutes}:{secs:06.3f}"


FORMAT_NAMES = {"flac": "FLAC (lossless, compressed)", "wav": "WAV (lossless, uncompressed)",
                "mp3": "MP3 (lossy, small)", "opus": "Opus (lossy, smaller than MP3)"}
# What each lossy format needs: (Engine's check, what it says is missing,
# the notice when chosen)
NEEDS = {"mp3": ("mp3_encoder", "LAME (libmp3lame)",
                 "MP3 export needs LAME's library, libmp3lame (Fedora: lame-libs; "
                 "Debian: libmp3lame0)"),
         "opus": ("opus_encoder", "libopusenc",
                  "Opus export needs libopusenc (Fedora: libopusenc; Debian: libopusenc0)")}


class ExportSettingsMode(Mode):
    """The export screen: what is exported (from a marker or a time to another, the
    whole project by default; its start, end and duration shown), the
    format (FLAC, WAV, MP3 or Opus) and its options, the file; then Export.
    The settings are the project's (saved with it).

    Key bindings:
    - Up/Down: a line
    - Enter: change the line (a list, a toggle, a name typed), or on
      Export: export
    - Left or ESC: back
    """

    def __init__(self, interface):
        super().__init__(interface)
        self.name = "Export settings"
        self.selected = "export"

    # ------------------------------------------------------------------

    @property
    def settings(self):
        return self.interface.project.export

    def rows(self) -> List[str]:
        """The selectable lines, as the format has them"""
        s = self.settings
        rows = ["start", "end", "format", "rate"]
        if s.format in ("flac", "wav"):
            rows.append("bits")
            if s.bits == 16:
                rows.append("dither")
        if s.format == "flac":
            rows.append("level")
        if s.format == "mp3":
            rows.append("mp3")
        if s.format == "opus":
            rows.append("opus")
        return rows + ["file", "export"]

    def _range(self):
        """(start, end) in seconds"""
        s = self.settings
        start = s.start.time if s.start is not None else 0.0
        end = s.end.time if s.end is not None else self.interface.controller.get_length()
        return start, end

    def _place_text(self, place, none: str, time: float) -> str:
        if isinstance(place, Moment):
            return clock(time)
        name = none if place is None else f"marker {place.number} ({place.name})"
        return f"{name} at {clock(time)}"

    def describe(self, row: str) -> str:
        """A line's label and value"""
        from ..engine import MP3_MODES, OPUS_RATES
        s = self.settings
        start, end = self._range()
        if row == "start":
            return f"Start: {self._place_text(s.start, 'the start of the project', start)}"
        if row == "end":
            return f"End: {self._place_text(s.end, 'the end of the project', end)}"
        if row == "format":
            return f"Format: {FORMAT_NAMES[s.format]}"
        if row == "rate":
            return f"Sample rate: {self._rate_text()}"
        if row == "bits":
            return f"Sample width: {'32-bit float' if s.bits == 32 else f'{s.bits} bits'}"
        if row == "dither":
            return f"Dither: {'on' if s.dither else 'off'}"
        if row == "level":
            return f"Compression level: {s.flac_level} (0 fastest, 8 smallest)"
        if row == "mp3":
            return f"Bit rate: {MP3_MODES.get(s.mp3, s.mp3)}"
        if row == "opus":
            return f"Bit rate: {OPUS_RATES.get(s.opus, f'{s.opus} kbit/s')} (variable)"
        if row == "file":
            return f"File: {self._file_text()}"
        return "Export"

    # the lines Enter opens a list or a prompt on (marked […], as elsewhere)
    OPENS = ("start", "end", "format", "rate", "bits", "level", "mp3", "opus", "file")
    HINTS = {"start": "Enter sets a marker or a time", "end": "Enter sets a marker or a time",
             "format": "Enter chooses", "rate": "Enter chooses", "bits": "Enter chooses",
             "dither": "Enter toggles", "level": "Enter chooses", "mp3": "Enter chooses",
             "opus": "Enter chooses",
             "file": "Enter types its name", "export": "Enter exports"}

    def _rate_text(self) -> str:
        """The file's rate: the master mix's or its own, what the format
        makes of it, and whether the plugins then run at another rate
        than heard"""
        from ..engine import export_rate
        s = self.settings
        project = self.interface.project.sample_rate
        rate = export_rate(s, project)
        if s.format == "opus":
            text = "48000 Hz (Opus is always 48 kHz)"
        elif s.rate is None:
            text = f"the master mix's ({project} Hz)"
            if rate != project:
                text += f", {rate} Hz in MP3 (it holds no more than 48 kHz)"
        else:
            text = f"{s.rate} Hz"
            if rate != s.rate:
                text += f", {rate} Hz in MP3 (it holds no more than 48 kHz)"
        if rate != project:
            text += "; the plugins run at this rate"
        return text

    def _choose_rate(self) -> bool:
        """The file's rate: the master mix's, or one the format holds
        (Opus: none to choose)"""
        from ..engine import MP3_RATES
        s = self.settings
        if s.format == "opus":
            self.interface.notice("Opus is always 48 kHz")
            return True
        project = self.interface.project.sample_rate
        usual = (44100, 48000, 88200, 96000, 176400, 192000)
        rates = [r for r in MP3_RATES if r >= 32000] if s.format == "mp3" else usual
        items = [(f"The master mix's ({project} Hz)", "-")]
        items += [(f"{r} Hz", str(r)) for r in rates]
        current = "-" if s.rate is None else str(s.rate)
        return self._choose("rate", "Sample rate of the file", items, current,
                            lambda v: setattr(s, 'rate', None if v == "-" else int(v)))

    def _file_text(self) -> str:
        path = self.interface.export_path()
        project = self.interface.project
        folder = project.filepath.parent if project.filepath else None
        try:
            return str(path.relative_to(folder)) if folder else str(path)
        except ValueError:
            return str(path)

    def _file_note(self) -> str:
        """What there is to know of the file's name: a file has it already"""
        path = self.interface.export_path()
        try:
            if not path.is_file():
                return ""
        except OSError as e:        # (before Python 3.14: a folder it may not read, a long name)
            return f"cannot be written: {e.strerror}"
        resolve = self.interface.controller._resolve_file
        for track in self.interface.project.all_tracks():
            try:
                if track.file and path.samefile(resolve(track)):
                    return "a track plays this file: choose another name"
            except OSError:         # (a track's file missing)
                continue
        return "this file exists, and will be overwritten"

    # ------------------------------------------------------------------

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous line", "Navigation"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next line", "Navigation"),
            KeyBinding('enter', lambda k: self._enter(),
                       "Change the line (choose, toggle, type), or on Export: export", "Actions"),
            KeyBinding('left', lambda k: self.interface.mode_manager.pop_mode(), "Back",
                       "Navigation"),
            KeyBinding('escape', lambda k: self.interface.mode_manager.pop_mode(), "Back",
                       "Navigation"),
        ]

    def _navigate(self, delta: int) -> bool:
        rows = self.rows()
        i = rows.index(self.selected) if self.selected in rows else len(rows) - 1
        if not 0 <= i + delta < len(rows):
            self.interface.notice("Already at top" if delta < 0 else "Already at bottom")
            return True
        self.selected = rows[i + delta]
        note = self._file_note() if self.selected == "file" else ""
        self.interface.status_message = (f"{self.describe(self.selected)}"
                                         f"{f' ({note})' if note else ''} - "
                                         f"{self.HINTS[self.selected]}")
        return True

    def _changed(self, row: str):
        self.interface.project.dirty = True
        note = self._file_note() if row in ("file", "format") else ""
        self.interface.status_message = self.describe(row) + (f" - {note}" if note else "")
        if self.selected not in self.rows():
            self.selected = row if row in self.rows() else "export"

    def _enter(self) -> bool:
        row = self.selected if self.selected in self.rows() else "export"
        s = self.settings
        if row in ("start", "end"):
            return self._choose_place(row)
        if row == "rate":
            return self._choose_rate()
        if row == "format":
            return self._choose(row, "Format", [(FORMAT_NAMES[f] + self._needs(f), f)
                                                for f in FORMAT_NAMES],
                                s.format, self._set_format)
        if row == "bits":
            widths = [("24 bits", "24"), ("16 bits", "16")]
            if s.format == "wav":
                widths.append(("32-bit float (unrounded, beyond full scale too)", "32"))
            return self._choose(row, "Sample width", widths,
                                str(s.bits), lambda v: setattr(s, 'bits', int(v)))
        if row == "dither":
            s.dither = not s.dither
            self._changed(row)
            return True
        if row == "level":
            names = {0: " (fastest)", 5: " (the usual)", 8: " (smallest)"}
            return self._choose(row, "FLAC compression level",
                                [(f"{n}{names.get(n, '')}", str(n)) for n in range(9)],
                                str(s.flac_level), lambda v: setattr(s, 'flac_level', int(v)))
        if row == "mp3":
            from ..engine import MP3_MODES
            return self._choose(row, "MP3 bit rate", [(text, mode) for mode, text in MP3_MODES.items()],
                                s.mp3, lambda v: setattr(s, 'mp3', v))
        if row == "opus":
            from ..engine import OPUS_RATES
            return self._choose(row, "Opus bit rate (variable around it)",
                                [(text, str(rate)) for rate, text in OPUS_RATES.items()],
                                str(s.opus), lambda v: setattr(s, 'opus', int(v)))
        if row == "file":
            return self._type_file()
        self.interface.export_project()
        return True

    def _needs(self, fmt: str) -> str:
        if fmt not in NEEDS:
            return ""
        from ..engine import import_mixengine
        check, library, _ = NEEDS[fmt]
        return "" if getattr(import_mixengine().Engine, check)() else \
            f" - needs {library}, not installed"

    def _set_format(self, fmt: str):
        if self._needs(fmt):
            self.interface.notice(NEEDS[fmt][2])
            return False
        self.settings.format = fmt
        if fmt == "flac" and self.settings.bits == 32:
            self.settings.bits = 24         # (FLAC has no floating point)
        return True

    def _list(self, title, items, current, chosen):
        """A list to choose from (the current choice selected and said)"""
        from ..widgets.selector import choose
        choose(self.interface, title,
               [(d + (" (current)" if v == current else ""), v) for d, v in items],
               chosen, "Unchanged",
               selected=next((i for i, (_, v) in enumerate(items) if v == current), None))
        return True

    def _choose(self, row, title, items, current, apply) -> bool:
        def chosen(value):
            if apply(value) is not False:
                self._changed(row)
        return self._list(title, items, current, chosen)

    def _choose_place(self, row: str) -> bool:
        """The start or the end: a marker, a time, or the project's own"""
        from ..widgets.place import PlaceListener
        ui, s = self.interface, self.settings
        length = ui.controller.get_length()
        at = clock(0.0 if row == "start" else length)

        def done(place):
            # (undone meanwhile, by remote control: these settings are others)
            setattr(self.settings, row, place)
            start, end = self._range()
            self._changed(row)
            if end <= start:
                ui.notice(f"{self.describe(row)} - the end must come after the start")

        def cancelled():
            ui.status_message = "Unchanged"
        # (a marker 0 at the start: the project's start, already there)
        ui.mode_manager.push_mode(PlaceListener(
            ui, f"The export's {row}", done, cancelled, current=getattr(s, row),
            own=f"The {row} of the project, at {at}", own_end=row == "end", beyond=True,
            after=self._range()[0] if row == "end" else None, mark_current=True,
            markers=lambda: [m for m in ui.project.markers if m.number != 0 or m.time != 0.0
                             or m is getattr(s, row)]))
        return True

    def _type_file(self) -> bool:
        from ..project import EXPORT_EXTENSIONS
        project = self.interface.project
        s = self.settings
        default = project.filepath.stem if project.filepath else project.name

        def submit(text):
            text = text.strip()
            for ext in EXPORT_EXTENSIONS.values():
                if text.lower().endswith(ext):
                    text = text[:-len(ext)]
            s.file = text if text and text != default else None
            self._changed("file")

        self.interface.prompt_text(
            f"The file's name, without its extension (it follows the format), in the "
            f"project's folder or a path; empty: {default}",
            submit, initial=s.file or default, prompt="File: ")
        return True

    # ------------------------------------------------------------------

    def view(self):
        page = Page()
        page.title("Export")
        page.head()
        start, end = self._range()
        rows = self.rows()
        selected = self.selected if self.selected in rows else "export"
        for row in rows:
            if row == "export":
                page.blank()
            on = row == selected
            text = (self.describe(row) + (" […]" if row in self.OPENS else "")
                    + (f"  {self.HINTS[row]}" if on else ""))
            page.line("> " if on else "  ", text, style='class:selected' if on else '', at=on)
            if row == "end":
                page.line(f"  Duration: {clock(end - start)}"
                          + ("  (the end must come after the start)" if end <= start else ""))
            if row == "file":
                note = self._file_note()
                if note:
                    page.line(f"        ({note})")
        page.blank()
        page.foot()
        page.line("Keys: Up/Down a line | Enter on a line: change it; on Export: export | "
                  "ESC back", style='class:info')
        return page.view(wrap=True)

    def on_enter(self):
        note = self._file_note()
        self.interface.status_message = (f"Export: {self._file_text()}"
                                         f"{f' ({note})' if note else ''} - Up/Down a line, "
                                         "Enter changes it or exports")
