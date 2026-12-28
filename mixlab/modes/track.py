# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Track modes: TracksView (the main view), and TrackDetails, the lines
at the top of a track's screen (EffectListMode)"""

import re
from pathlib import Path
from typing import TYPE_CHECKING, List

from .base import KeyBinding
from .top import TopView
from .tuning import LoopTuning
from .. import envelope_sends, envelope_ui
from ..project import SYSTEM_DEFAULT
from ..screen import Page, column, fit
from ..terminal import text_width

# Seconds a rate note is kept before PipeWire is asked again (see
# TrackDetails._rate_notes)
RATE_NOTE_AGE = 2.0

if TYPE_CHECKING:
    from ..interface import MixLabInterface


def derive_track_name_from_filename(filepath: str) -> str:
    """Derive a clean track name from a filename

    Applies heuristics to remove noise from filenames:
    - Removes file extension
    - Strips track number prefixes (01-, 02_, etc.)
    - Removes date/timestamp patterns (YYMMDD, HHMM, etc.)
    - Replaces separators (-, _) with spaces
    - Collapses multiple spaces
    - Converts to lowercase
    - Preserves "take" numbers

    Examples:
        '06-RACK TOM-241208_1905.flac' -> 'rack tom'
        '01_kick_drum.wav' -> 'kick drum'
        'bass-line-take2.mp3' -> 'bass line take2'
    """
    # Get basename without extension
    name = Path(filepath).stem

    # Remove track number prefixes (e.g., "01-", "02_", "03 ")
    name = re.sub(r'^\d+[-_\s.]+', '', name)

    # Remove date patterns (YYYYMMDD - 8 digits, or YYMMDD/DDMMYY - 6 digits)
    name = re.sub(r'\d{8}', '', name)  # 8-digit dates (YYYYMMDD)
    name = re.sub(r'\d{6}', '', name)  # 6-digit dates (YYMMDD)

    # Remove time patterns (HHMM - 4 digits, but preserve if it's part of "take")
    # Only remove if preceded by separator or at start/end
    name = re.sub(r'[-_\s]\d{4}(?=[-_\s]|$)', '', name)
    name = re.sub(r'^(\d{4})[-_\s]', '', name)

    # Replace common separators with spaces
    name = re.sub(r'[-_]+', ' ', name)

    # Collapse multiple spaces to single space
    name = re.sub(r'\s+', ' ', name)

    # Convert to lowercase
    name = name.lower()

    # Trim whitespace
    name = name.strip()

    # Fallback to original stem if we ended up with empty string
    if not name:
        name = Path(filepath).stem.lower()

    return name


def file_details(path: str) -> str:
    """What a track's file holds: "FLAC, 24-bit, 48000 Hz, mono, 9:46.794"
    (what can be read of it)"""
    from ..interface import format_time
    try:
        import soundfile
        info = soundfile.info(path)
    except Exception as e:      # (a missing or unreadable file: said)
        return f"cannot be read ({type(e).__name__})"
    depth = {'PCM_S8': "8-bit", 'PCM_U8': "8-bit", 'PCM_16': "16-bit", 'PCM_24': "24-bit",
             'PCM_32': "32-bit", 'FLOAT': "32-bit float", 'DOUBLE': "64-bit float"}
    channels = {1: "mono", 2: "stereo"}.get(info.channels, f"{info.channels} channels")
    kind = "Opus" if info.subtype == "OPUS" else info.format
    # (a length libsndfile does not know: a FLAC cut short, its header not
    # written, which the engine reads up to its last whole frame)
    length = format_time(info.duration) if info.frames < 2 ** 62 else None
    parts = [kind, depth.get(info.subtype), f"{info.samplerate} Hz", channels, length]
    return ", ".join(p for p in parts if p)


def parse_offset(text: str):
    """Seconds from "0.25", "-1.5", "+12 ms"; None if not a time"""
    text = text.strip().lower().replace(" ", "")
    scale = 1.0
    if text.endswith("ms"):
        text, scale = text[:-2], 0.001
    elif text.endswith("s"):
        text = text[:-1]
    try:
        value = float(text) * scale
    except ValueError:
        return None
    return value if abs(value) < 24 * 3600 else None


def offset_text(seconds: float) -> str:
    return f"{seconds:+.3f} s"


def output_choices(interface: 'MixLabInterface', track) -> list:
    """Where a track, a bus or the mix track may go, as (label, where):
    the mix track (None) and the buses not making a loop, for a track or
    bus; the devices (output_devices' dicts, the system default first,
    each saying what else plays to it); a stem ("stem"), for a track or
    bus; nowhere ("nowhere"), for a bus.  A bus fed by the mix track:
    the devices, then nowhere.  The current one marked."""
    from ..engine import output_devices
    project = interface.project
    mix = project.mix_track
    fed = project.mix_fed(track)
    choices = []
    if not track.is_mix and not fed:
        choices.append((mix.name, None))
        # (a track made of pieces: its pieces only, anything else would be
        # hidden there, or taken for one)
        choices += [(b.name, b) for b in project.outputs_for(track)
                    if not b.pieced or project.output_of(track) is b]
    devices = [{"name": SYSTEM_DEFAULT, "label": "System default"}] + output_devices()
    device = project.device_of(track)
    if device is not None and all(d["name"] != device for d in devices):
        # (its device, not there now)
        devices.append({"name": device, "label": track.output_device_label or device,
                        "missing": True})
    for d in devices:
        user = project.device_user(d["name"], besides=track)
        choices.append((f"Device: {d['label']}" + (" (not there)" if d.get("missing") else "")
                        + (f" (used by {user.name})" if user else ""), d))
    if fed:
        choices.append(("Nowhere (it gets the master mix: a device, or nowhere)", "nowhere"))
    elif not track.is_mix:
        choices.append(("A file when exporting (stem)", "stem"))
        if track.is_bus:
            choices.append(("Nowhere (not heard)", "nowhere"))
    else:
        # (for this session: the project keeps its device)
        choices.append(("Silent (no sound; devices of their own still play; this session "
                        "only)", "silent"))
    # (the master mix played elsewhere for this session: that is current,
    # its own device saved)
    session = track.is_mix and interface.controller.output is not None

    def current(dest):
        if dest == "silent":
            return session and interface.controller.output in ("silent", "none")
        if session:
            return False
        if isinstance(dest, dict):
            return dest["name"] == device
        if dest == "stem":
            return bool(track.output_stem)
        if dest == "nowhere":
            return track.output_nowhere
        return device is None and not track.output_stem and not track.output_nowhere \
            and dest is project.output_of(track)
    def saved(dest):
        return session and isinstance(dest, dict) and dest["name"] == device
    return [(label + (" (current)" if current(dest) else "") + (" (saved)" if saved(dest) else ""),
             dest) for label, dest in choices]


def output_text(interface: 'MixLabInterface', track) -> str:
    """Where a track, a bus or the mix track goes, as shown (see
    Project.output_text); the mix track played elsewhere for this session
    says so"""
    text = interface.project.output_text(track)
    override = interface.controller.output if track.is_mix else None
    if override is None:
        return text
    now = "Silent" if override in ("silent", "none") else f"Device: {override}"
    return f"{now}, this session (saved: {text})"


def choose_output(interface: 'MixLabInterface', track):
    """Where a track, a bus or the mix track goes (output_choices), at
    once.  A device something else plays to is refused, saying so: one
    thing plays to a device, a bus gathering what should share it."""
    from ..widgets.selector import GenericSelector
    manager = interface.mode_manager
    controller = interface.controller
    project = interface.project
    choices = output_choices(interface, track)
    items = [(label, str(i)) for i, (label, _) in enumerate(choices)]

    def select(value):
        manager.pop_mode()
        dest = choices[int(value)][1]
        if dest == "stem":
            return name_stem(interface, track)
        try:
            if dest == "silent":
                controller.set_output("silent")
            elif dest == "nowhere":
                controller.route_nowhere(track)
            elif isinstance(dest, dict):
                controller.route_device(track, dest["name"],
                                        dest["label"] if dest["name"] else None)
            else:
                controller.route(track, dest)
        except (ValueError, RuntimeError) as e:
            interface.notice(f"{e} ({track.name} still to {output_text(interface, track)})")
            return
        interface.status_message = f"{track.name}: to {output_text(interface, track)}"

    def cancel():
        manager.pop_mode()
        interface.status_message = f"{track.name}: still to {output_text(interface, track)}"

    manager.push_mode(GenericSelector(
        interface=interface, title=f"Where {track.name} goes",
        get_items=lambda text: [(d, v) for d, v in items
                                if all(w in d.lower() for w in text.lower().split())],
        on_select=select, on_cancel=cancel, prompt="Selection filter: ",
        selected=str(next((i for i, c in enumerate(choices) if c[0].endswith(" (current)")),
                          0))))


def name_stem(interface: 'MixLabInterface', track):
    """A track or bus as a stem: its name (the file beside the export's,
    its extension)"""
    def submit(name):
        try:
            interface.controller.route_stem(track, name)
        except ValueError as e:
            interface.notice(f"{e} ({track.name} still to "
                             f"{interface.project.output_text(track)})")
            return
        interface.status_message = (f"{track.name}: a stem, {name.strip()} beside the "
                                    "export's file")
    interface.prompt_text(
        f"{track.name} as a stem: the name of its file, written beside the export's",
        submit, initial=track.output_stem or track.name, prompt="Stem: ",
        validate=lambda t: None if t.strip() and "/" not in t else "A name, without /")


class TrackDetails:
    """A track's details, the lines at the top of its screen
    (EffectListMode), above its meter and its effects: its name, its file
    (what it holds), its offset, its mute and solo; a bus's: its name,
    what lands in it (a line each: a track's output, a send; Enter: that
    one's effects), its mute and solo; a monitor track's: its name, its
    input, its monitoring, its mute and solo; the master mix's: its sample
    rate.  Where it goes is the screen's last line, its Output, ending the
    signal path.

    The screen's keys, on these lines:
    - Enter on the name: rename the track (also :rename)
    - Enter on the file: another file (the file browser)
    - On the offset: Enter types it; f (anywhere on the screen) tunes it
      by ear
    - Enter on mute or solo: toggle it (as m and s anywhere)
    - Enter on Pieces (a track made of pieces): the list of its pieces
      (PieceListMode)
    """

    # The lines (a bus's: no file, no offset, its sources; the mix
    # track's: its rate)
    ROWS = ("name", "file", "offset", "mute", "solo")
    BUS_ROWS = ("name", "mute", "solo")
    MIX_ROWS = ("rate",)
    MONITOR_ROWS = ("name", "input", "monitor", "mute", "solo")
    TOGGLE = "Enter (or {key} anywhere) toggles"

    def __init__(self, interface: 'MixLabInterface', track_index: int):
        self.interface = interface
        # (kept up to date by the screen: an index goes stale when tracks
        # change)
        self.track_index = track_index
        self.selected_idx = 0
        self._details = (None, "")      # ((file, times opened again), its details), read once

    def _track(self):
        return self.interface.track_by_index(self.track_index)

    def rows(self):
        track = self._track()
        if track is not None and track.is_mix:
            return self.MIX_ROWS
        if track is not None and track.is_monitor:
            return self.MONITOR_ROWS
        if track is not None and track.is_bus:
            # (what lands in it on one line, listed in a screen of their
            # own: SourceListMode; a track made of pieces, its pieces so
            # (PieceListMode), its other sources only if it has some, and
            # folded always)
            from ..pieces import is_pieced
            if is_pieced(track):
                from .source_list import listed_sources
                others = ("sources",) if listed_sources(self.interface.project, track) else ()
                return ("name", "pieces") + others + self.BUS_ROWS[1:]
            return ("name", "sources", "folded") + self.BUS_ROWS[1:]
        return self.ROWS

    def _row(self) -> str:
        rows = self.rows()
        self.selected_idx = min(self.selected_idx, len(rows) - 1)
        return rows[self.selected_idx]

    def _describe(self, row: str) -> str:
        track = self._track()
        if track is None:
            return "Track not found"
        if row == "sources":
            from .source_list import listed_sources, sources_text
            text = sources_text(self.interface, track)
            return f"Sources: {text}" + (" - Enter lists them"
                                         if listed_sources(self.interface.project, track) else "")
        if row == "pieces":
            from .piece_list import pieces_text
            return f"Pieces: {pieces_text(self.interface, track)} - Enter lists them"
        return {
            "name": f"Name: {track.name} (Enter to rename)",
            "file": f"File: {track.file} ({self._file_details(track)}) - Enter chooses another",
            "input": f"Input: {self._input_text(track)} - Enter chooses another",
            "monitor": (f"Monitor: {'on' if track.monitor else 'off'} - "
                        f"{self.TOGGLE.format(key='Shift+M')}"),
            "offset": f"Offset: {offset_text(track.offset)} - Enter types it, f tunes it by ear",
            "rate": (f"Sample rate: {self.interface.project.sample_rate} Hz"
                     + "".join(f", {n}" for n in self._rate_notes() if n)
                     + " - Enter chooses another"),
            "folded": (f"Sources shown: {'here only' if track.folded else 'in the tracks view too'}"
                       " - Enter toggles"),
            "mute": f"Mute: {self._yes_no(track.mute)} - {self.TOGGLE.format(key='m')}",
            "solo": f"Solo: {self._yes_no(track.solo)} - {self.TOGGLE.format(key='s')}",
        }[row]

    def _rate_notes(self):
        """What PipeWire does with the master mix at the project's rate, on
        its device, and what would let it play it as it is (see
        devices.rate_note)"""
        from ..devices import rate_note
        # (asked of PipeWire once per rate and device: the screen is
        # drawn again and again while playing)
        # (the key without asking PipeWire: the output as chosen, its node
        # found only when the key changes)
        # (and asked again after RATE_NOTE_AGE seconds: the system's
        # default device, or PipeWire's allowed rates, may have changed
        # meanwhile, with the same key)
        import time
        ctl = self.interface.controller
        key = (self.interface.project.sample_rate, ctl._target)
        now = time.monotonic()
        cached = getattr(self, "_rate_cache", None)
        if cached is None or cached[0] != key or now - cached[2] > RATE_NOTE_AGE:
            try:
                notes = rate_note(key[0], ctl._heard_node())
            except Exception:       # (PipeWire not answering: no note)
                notes = ("", "")
            cached = self._rate_cache = (key, notes, now)
        return cached[1]

    def _yes_no(self, on: bool) -> str:
        return "yes" if on else "no"

    def _plays_text(self, track) -> str:
        """What a piece, or a track with fades, plays of its file, the
        fades included: "59:15.700 to 62:46.400 (3:30.700 of the file)",
        times in the project; "" for any other track"""
        from ..interface import format_time
        from ..pieces import file_seconds, heard
        bounds = heard(self.interface.project, track)
        if bounds is None:
            return ""
        start, end = max(bounds[0], track.offset), bounds[1]
        length = file_seconds(self.interface.controller._resolve_file(track))
        if length is not None:
            end = min(end, track.offset + length)
        if end == float("inf"):
            return ""           # (an unknown length: nothing to say)
        if end <= start:
            return "nothing of the file"
        return (f"{format_time(start)} to {format_time(end)} "
                f"({format_time(end - start)} of the file)")

    def _file_details(self, track) -> str:
        if track.file is None:
            # (a bus: a track made of pieces had a file a moment ago)
            return ""
        ctl = self.interface.controller
        if ctl.file_missing(track):
            return "missing: the track is silent"
        key = (track.file, ctl.files_reloaded)
        if self._details[0] != key:
            self._details = (key, file_details(ctl._resolve_file(track)))
        return self._details[1]

    def _edit(self) -> bool:
        """Enter: rename on the name line, another file on the file's,
        type the offset on its, toggle mute or solo on theirs"""
        row = self._row()
        if row == "name":
            return self._edit_name()
        if row == "file":
            return self._choose_file()
        if row == "input":
            return self._choose_input()
        if row == "monitor":
            track = self._track()
            if track is not None:
                self.interface.switch_monitor(track)
            return True
        if row == "sources":
            from .source_list import SourceListMode
            track = self._track()
            if track is not None:
                self.interface.mode_manager.push_mode(SourceListMode(self.interface, track))
            return True
        if row == "pieces":
            from .piece_list import PieceListMode
            track = self._track()
            if track is not None:
                self.interface.mode_manager.push_mode(PieceListMode(self.interface, track))
            return True
        if row == "folded":
            track = self._track()
            if track is not None:
                track.folded = not track.folded
                self.interface.project.dirty = True
                self.interface.row_status(
                    f"{track.name}: its sources " + ("shown here only" if track.folded
                                                     else "in the tracks view too"))
            return True
        if row == "rate":
            from ..commands import choose_sample_rate
            choose_sample_rate(self.interface)
            return True
        if row in ("mute", "solo"):
            # (as m and s: on the current track, the one shown here)
            hotkeys = self.interface.mode_manager.global_hotkeys
            return (hotkeys._mute_current_track() if row == "mute"
                    else hotkeys._solo_current_track())
        return self._type_offset()

    def _choose_file(self) -> bool:
        """Another file for the track (the file browser, from the current
        file's folder), heard at once; its name, effects and offset kept"""
        from ..file_utils import select_file_interactive, is_audio_file, validate_audio_file
        track = self._track()
        if track is None:
            return True
        controller = self.interface.controller

        def chosen(path):
            old = track.file
            # (a missing file: in all that plays it, as the pieces cut from it)
            tracks = [track]
            if controller.file_missing(track):
                tracks = [t for t in self.interface.project.file_tracks if t.file == old]
            takes = [(t, t.takes) for t in self.interface.project.tracks if t.takes]
            file = project_relative(self.interface.project, path)
            if controller.file_missing(track):
                # (the sounds kept for :comp too)
                for t, had in takes:
                    t.takes = [dict(k, file=file) if k['file'] == old else k for k in had]
            missing = controller._missing_files
            controller.file_chosen(file)
            for t in tracks:
                t.file = file
            if file == old and missing == controller._missing_files:
                self.interface.status_message = f"{track.name}: same file"
                return
            try:
                controller.reload_tracks()
            except RuntimeError as e:
                for t in tracks:
                    t.file = old
                for t, had in takes:
                    t.takes = had
                controller._missing_files = missing
                controller.reload_tracks()
                self.interface.status_message = f"Error: {e} (the file is unchanged)"
                return
            self.interface.project.dirty = True
            self.interface.status_message = (f"{track.name}: file {track.file} "
                                             f"({self._file_details(track)})")
            if len(tracks) > 1:
                self.interface.status_message += f", and {len(tracks) - 1} more that played {old}"

        current = Path(controller._resolve_file(track)).parent
        select_file_interactive(interface=self.interface,
                                title=f"Another file for {track.name}",
                                file_filter=is_audio_file, validator=validate_audio_file,
                                initial_dir=str(current) if current.is_dir() else None,
                                on_success=chosen, selected=controller._resolve_file(track),
                                on_cancel=lambda: setattr(self.interface, 'status_message',
                                                          "File unchanged"))
        return True

    def _input_text(self, track) -> str:
        from ..devices import device_label
        return device_label(track.input) if track.input else "the default input"

    def _choose_input(self) -> bool:
        """A monitor track's input, from the inputs there (on: taken at
        once)"""
        from ..engine import input_devices
        from ..widgets.selector import GenericSelector
        track = self._track()
        if track is None:
            return True
        interface = self.interface
        rows = [("The default input" + (" (current)" if not track.input else ""), "")]
        rows += [(d["label"] + (" (current)" if d["name"] == track.input else ""), d["name"])
                 for d in input_devices()]
        if track.input and track.input not in [name for _, name in rows]:
            rows.append((f"{track.input} (current)", track.input))

        def items(text):
            words = text.lower().split()
            return [r for r in rows if all(w in r[0].lower() for w in words)]

        def chosen(name):
            interface.mode_manager.pop_mode()
            if name == track.input:
                interface.status_message = "Input unchanged"
                return
            track.input = name
            interface.project.dirty = True
            if track.monitor:
                interface.switch_monitor(track, True)
            else:
                interface.status_message = f"{track.name}: input {self._input_text(track)}"

        def cancel():
            interface.mode_manager.pop_mode()
            interface.status_message = "Input unchanged"

        interface.mode_manager.push_mode(GenericSelector(
            interface=interface, title=f"Input of {track.name}", get_items=items,
            on_select=chosen, on_cancel=cancel, prompt="Selection filter: "))
        return True

    def _type_offset(self) -> bool:
        track = self._track()
        if track is None:
            return True

        def submit(text):
            set_offset(self.interface, track, parse_offset(text))
            self.interface.status_message = f"{track.name}: offset {offset_text(track.offset)}"

        self.interface.prompt_text(
            f"Offset of {track.name} in seconds (positive: it starts later, silence before; "
            "negative: its start is left out; \"12 ms\" works too)",
            submit, initial=f"{track.offset:g}", prompt="Offset: ",
            validate=lambda t: None if parse_offset(t) is not None else "Seconds, e.g. 0.25, -1.5 or 12 ms",
            value=True)
        return True

    def _tune_offset(self) -> bool:
        track = self._track()
        if track is not None and (track.is_bus or track.is_mix or track.is_monitor):
            self.interface.notice(f"{track.name} has no file to offset")
            return True
        if track is not None:
            self.interface.mode_manager.push_mode(OffsetTuneMode(self.interface, track))
        return True

    def _edit_name(self) -> bool:
        """Rename the track"""
        track = self._track()
        if track is None or track.is_mix:
            if track is not None:
                self.interface.notice(f"{track.name} keeps its name")
            return True

        def submit(name):
            track.name = name
            self.interface.project.dirty = True
            self.interface.status_message = f"Track renamed to: {track.name}"

        self.interface.prompt_text("Track name", submit, initial=track.name, prompt="Name: ",
                                   validate=lambda t: None if t else "Name cannot be empty")
        return True

    def describe(self) -> str:
        """What the status line says of the selected line"""
        return self._describe(self._row())

    def lines(self, page: Page, on: bool):
        """The details, a line each (the selected one marked when on
        them; the file's details under its name, so that a long name
        does not push them away)"""
        track = self._track()
        if track is None:
            return
        selected = self._row() if on else None

        def row(name, label, value, hint=""):
            at = name == selected
            style = 'class:selected' if at else ''
            page.line("> " if at else "  ", ('class:bold ' + style, f"{label}: "),
                      value + (f"  {hint}" if at and hint else ""), style=style, at=at)
            if at:
                page.keep()

        if track.is_mix:
            row("rate", "Sample rate", f"{self.interface.project.sample_rate} Hz […]",
                "Enter chooses another")
            for note in self._rate_notes():
                if note:
                    page.line(f"        {note}")
            return
        row("name", "Name", track.name, "Enter renames it")
        if track.is_monitor:
            row("input", "Input", self._input_text(track), "Enter chooses another")
            late = self.interface.controller.monitor_latency() if track.monitor else None
            row("monitor", "Monitor", ("on" if track.monitor else "off")
                + (f", heard {1000 * late:.0f} ms late" if late is not None else ""),
                self.TOGGLE.format(key='Shift+M'))
            if track.monitor and track.mute:
                page.line("        Muted, it is not heard, but its input stays open: "
                          "Shift+M closes it")
        if track.is_bus:
            for name in self.rows():
                if name == "pieces":
                    from .piece_list import pieces_text
                    row(name, "Pieces", pieces_text(self.interface, track) + " […]",
                        "Enter lists them")
                elif name == "sources":
                    from .source_list import listed_sources, sources_text
                    listed = listed_sources(self.interface.project, track)
                    row(name, "Sources", sources_text(self.interface, track)
                        + (" […]" if listed else ""), "Enter lists them" if listed else "")
            if "folded" in self.rows():
                row("folded", "Sources shown", "here only" if track.folded
                    else "in the tracks view too", "Enter toggles")
        if not track.is_bus and not track.is_monitor:
            row("file", "File", track.file, "Enter chooses another")
            page.line(f"        {self._file_details(track)}")
            plays = self._plays_text(track)
            if plays:
                page.line(f"  Plays: {plays}")
            row("offset", "Offset", offset_text(track.offset), "Enter types it, f tunes it by ear")
        for name, key in (("mute", "m"), ("solo", "s")):
            row(name, name.capitalize(), self._yes_no(getattr(track, name)),
                self.TOGGLE.format(key=key))


def track_title(project, track) -> str:
    """"Track 3 - Bass", "Track 28 - Reverb (bus)", "Track 4 - Vocal (3
    pieces)": the number is its row's in the tracks view (the mix track:
    its name; a piece: "Vocal 2, a piece of Track 4 - Vocal"; a folded
    bus's track: "Kick, in Track 5 - Drums (bus of 3)")"""
    if track.is_mix:
        return track.name
    number = project.track_number(track)
    if number is None:
        bus = project.folded_into(track)
        from ..pieces import is_pieced
        inside = "a piece of" if is_pieced(bus) else "in"
        return f"{track.name}, {inside} {track_title(project, bus)}"
    return f"Track {number} - {track.name}" + kind_text(project, track)


def kind_text(project, track) -> str:
    """" (bus)", " (3 pieces)", "" for a plain track"""
    from ..pieces import is_pieced
    if is_pieced(track):
        count = sum(1 for t, send in bus_sources(project, track) if send is None)
        return f" ({count} piece{'s' if count != 1 else ''})"
    if track.folded:
        return f" (bus of {len(bus_sources(project, track))})"
    return " (bus)" if track.is_bus else ""


def bus_sources(project, bus) -> list:
    """What lands in a bus, as (track, send): a track's or a bus's output
    (send None), a send (the mix track's included), in the project's order
    (the mix track first), a track's output before its sends"""
    if project is None or bus is None:
        return []
    sources = []
    for t in project.all_tracks():
        if not t.is_mix and project.output_of(t) is bus:
            sources.append((t, None))
        sources += [(t, e) for e in t.effects if project.send_target(e) is bus]
    return sources


def source_text(interface, source) -> str:
    """"Kick (its output)", "Vocal Lead clean: Send to Reverb, -5.8 dB"
    (a send's level as set; "bypassed" when it is)"""
    track, send = source
    name = interface.project.mix_track.name if track.is_mix else track.name
    if send is None:
        return f"{name} (its output)"
    level = send.get_parameter("level-db")
    text = f"{name}: {send.name}"
    if level is not None:
        text += f", {level._base_value:+.1f} dB"
    return text + ("" if send.enabled else " (bypassed)")


def project_relative(project, path: str) -> str:
    """A file's path as a track stores it: relative to the project
    file when there is one (and it can be)"""
    import os
    if project is not None and project.filepath:
        try:
            return os.path.relpath(path, project.filepath.parent)
        except ValueError:
            pass
    return path


def limiter_text(interface, mix) -> str:
    """After the Mix track's meter: the limiter's gain reduction over the
    last second (or that it is bypassed), and the frames clipped since
    playback started"""
    reduction, clipped = interface.mix_meter
    limiter = mix.effects[-1]
    text = ""
    if interface.probing and interface.probe_text():
        # (the meter is the probe's)
        text += f" probe: {interface.probe_text()}"
    if not limiter.enabled:
        text += " limiter bypassed"
    elif reduction < -0.05:
        text += f" limiting {reduction:.1f}dB"
    if clipped:
        text += f" clipped {clipped}"
    return text


def format_pan(pan: float) -> str:
    """Pan for display: C, L20, R35 (0-100 scale, 50 is the centre)"""
    if abs(pan - 50.0) < 0.5:
        return "C"
    return f"L{50 - pan:.0f}" if pan < 50 else f"R{pan - 50:.0f}"


class TracksView(TopView):
    """The tracks view: the main view

    Key bindings:
    - Up/Down: select the current track (a solo moves along)
    - Shift+Up/Down: move the track in the list (the sound is unchanged)
    - Enter: the track's screen (the track, its meter, its effects)
    - a: add a track, d d: delete it
    - the top view keys (the new marker key, Left/Right
      other views) and the global keys
    """

    def __init__(self, interface: 'MixLabInterface'):
        super().__init__(interface)
        self.name = "Tracks"


    def view_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._select(-1), "Previous track", "Tracks"),
            KeyBinding('down', lambda k: self._select(+1), "Next track", "Tracks"),
            KeyBinding('s-up', lambda k: self._move(-1), "Move the track up in the list", "Tracks"),
            KeyBinding('s-down', lambda k: self._move(+1), "Move the track down in the list", "Tracks"),
            KeyBinding('enter', lambda k: self._open_effects(), "The track's screen: its details, meter, effects", "Tracks"),
            KeyBinding('a', lambda k: self._add_track(), "Add a track", "Tracks"),
            KeyBinding('@new-bus', lambda k: self._new_bus(),
                       "New bus: a track without a file, where tracks can go", "Tracks"),
            KeyBinding('d', lambda k: self._delete_track(), "Delete the track (press twice)", "Tracks"),
            KeyBinding('@rename', lambda k: self._rename_track(), "Rename the track", "Tracks"),
            KeyBinding('@link-track', lambda k: self._link_track(),
                       "Link this track's parameters with another track's (they move together)", "Tracks"),
            KeyBinding('@duck', lambda k: self._duck(),
                       "Duck another track: lower it, or a bus, while this one is heard",
                       "Tracks"),
            KeyBinding('@comp', lambda k: self._comp(),
                       "Play the passage from the marker reached to the next from another take",
                       "Tracks"),
            KeyBinding('@duplicate', lambda k: self._duplicate_track(),
                       "A copy of the track right after it: its file, offset, effects with all "
                       "their values, and output", "Tracks"),
        ]

    def _tracks(self):
        return self.interface.project.tracks if self.interface.project else []

    def _current(self):
        """The selected track (the mix track included)"""
        track = self.interface._get_current_track()
        if track is None:
            self.interface.notice(
                "The take being recorded: a track once stopped" if self.interface.on_take_row
                else "No tracks: press a to add one")
        return track

    def _not_mix(self, what: str):
        """The selected track, unless it is the mix track (then says why
        not: `what` can't be done to it)"""
        track = self._current()
        if track is not None and track.is_mix:
            self.interface.notice(f"The master mix can't be {what}")
            return None
        return track

    def _select(self, delta: int) -> bool:
        if self.interface.on_take_row or self._current():
            self.interface.step_track(delta)
        return True

    def _move(self, delta: int) -> bool:
        """Past the next track shown, its pieces moving with it.  Display
        and file order only: the engine keeps its own order"""
        track = self._not_mix("moved: it stays first")
        if not track:
            return True
        tracks = self._tracks()
        project = self.interface.project
        shown = [t for t in tracks if project.folded_into(t) is None]
        j = shown.index(track) + delta if track in shown else -1
        if not 0 <= j < len(shown):
            self.interface.notice("Already at top" if delta < 0 else "Already at bottom")
            return True

        def group(t):
            """A track, its pieces before it if it is made of them"""
            return [p for p in tracks if t.pieced and project.folded_into(p) is t] + [t]
        moving, other = group(track), group(shown[j])
        rest = [t for t in tracks if not any(t is m for m in moving)]
        at = rest.index(other[0]) if delta < 0 else rest.index(other[-1]) + 1
        tracks[:] = rest[:at] + moving + rest[at:]
        self.interface.current_track_idx = tracks.index(track)
        project.dirty = True
        self.interface.status_message = f"{track.name}: track {project.track_number(track)}"
        return True

    def _open_effects(self) -> bool:
        from .effect import EffectListMode
        if self._current():
            self.interface.mode_manager.push_mode(
                EffectListMode(self.interface, self.interface.current_track_idx))
        return True

    def _delete_track(self) -> bool:
        track = self._not_mix("deleted")
        if not track:
            return True
        if not self.confirm(('delete', track), f"Delete track {track.name}? Press d again to confirm"):
            return True
        project = self.interface.project
        # (its pieces, right before it, go with it)
        index = sum(1 for t in project.tracks[:self.interface.current_track_idx]
                    if not (track.pieced and project.folded_into(t) is track))
        project.remove_track(track)
        self.interface.controller.remove_track(track)
        # The one after it now selected, else the last (of those shown)
        index = self.interface.next_shown(index)
        if index is None:
            index = max((i for i, t in enumerate(project.tracks)
                         if project.folded_into(t) is None), default=self.interface.MIX)
        self.interface.current_track_idx = index
        if track.solo and index != self.interface.MIX:
            # The solo moves to it
            self.interface.controller.solo_track(project.tracks[index], True)
        self.interface.status_message = f"Deleted track {track.name}"
        return True

    def _duck(self) -> bool:
        from ..envelope_ui import duck
        return duck(self.interface, self._current())

    def _comp(self) -> bool:
        """:comp from here too: Shift+P leaves you in this view"""
        from ..pieces_ui import comp_here
        track = self._current()
        return track is None or comp_here(self.interface, track)

    def _add_track(self) -> bool:
        """Add a track (file browser)"""
        from ..file_utils import select_file_interactive, is_audio_file, validate_audio_file
        from ..project import Track

        def on_file_selected(file_path: str):
            track_name = derive_track_name_from_filename(file_path)
            track = Track(name=track_name, file=file_path)
            track.ensure_builtin_effects()
            project = self.interface.ensure_project()
            # Stored relative to the project file when possible
            track.file = project_relative(project, file_path)
            if not project.file_tracks:
                # The first file track sets the project's sample rate (a
                # bus made before it has none)
                try:
                    import soundfile as sf
                    project.sample_rate = sf.info(file_path).samplerate
                except Exception:
                    pass
            project.add_track(track)
            if self.interface.controller.project is project:
                self.interface.controller.file_chosen(track.file)
            try:
                self.interface.controller.add_track(track)
            except RuntimeError as e:
                project.remove_track(track)
                self.interface.status_message = f"Error: {e}"
                return
            self.interface.select_track(len(project.tracks) - 1)
            self.interface.status_message = f"Added track {track_name}"

        def on_cancel():
            self.interface.status_message = "Add track cancelled"

        initial_dir = None
        if self.interface.project and self.interface.project.filepath:
            initial_dir = str(self.interface.project.filepath.parent)
        select_file_interactive(interface=self.interface, title="Select Audio File for New Track",
                                file_filter=is_audio_file, validator=validate_audio_file,
                                initial_dir=initial_dir, on_success=on_file_selected,
                                on_cancel=on_cancel)
        return True

    def _new_bus(self) -> bool:
        """A new bus (its name asked), after the selected track"""
        from ..project import Track
        project = self.interface.ensure_project()

        def submit(name):
            bus = Track(name, None, bus=True)
            bus.ensure_builtin_effects()
            project.add_track(bus)
            try:
                self.interface.controller.add_track(bus)
            except RuntimeError as e:
                project.remove_track(bus)
                self.interface.status_message = f"Error: {e}"
                return
            self.interface.select_track(len(project.tracks) - 1)
            self.interface.status_message = (f"New bus {name}: send tracks to it from their "
                                             "details (Output)")

        self.interface.prompt_text("Name of the new bus", submit, prompt="Name: ",
                                   validate=lambda t: None if t.strip() else "A name, please")
        return True

    def _duplicate_track(self) -> bool:
        """:duplicate: a copy of the track after it, as a take is made from
        the track selected (its effects with all their values, its output),
        its file and offset too: a cleaned-up version of a recording, say,
        then given its own file on the File line"""
        interface = self.interface
        track = interface._get_current_track()
        if track is None or track.is_mix or track.is_bus or track.is_monitor or not track.file:
            interface.notice("Only a track playing a file can be duplicated")
            return True
        name = f"{track.name} copy"
        plan = {"name": name, "source": track, "stem": name + " "}
        new, note = interface.take_track(plan, track.file, track, fades=True)
        new.offset = track.offset
        new.mute = track.mute
        interface.project.dirty = True
        interface.controller.add_track(new)
        interface.select_track(interface.project.tracks.index(new))
        interface.status_message = f"{name}: a copy of {track.name}{note}"
        return True

    def _link_track(self) -> bool:
        from ..link_ui import link_track
        return link_track(self.interface, self.interface._get_current_track())

    def _rename_track(self) -> bool:
        if self._not_mix("renamed"):
            TrackDetails(self.interface, self.interface.current_track_idx)._edit_name()
        return True

    def view(self):
        tracks = self._tracks()
        page = Page()
        shown = [t for t in tracks if self.interface.project.folded_into(t) is None]
        rows = []
        if self.interface.project:
            # The mix track first, without a number
            rows.append((self.interface.MIX, "", self.interface.project.mix_track))
        # (the tracks a folded bus gathers: on its screen, not here)
        project = self.interface.project
        rows += [(i, str(project.track_number(t)), t) for i, t in enumerate(tracks)
                 if project.folded_into(t) is None]
        # The take being recorded: where it will go, the input's level
        plan = self.interface.take_row

        silent = {id(project.folded_into(t) or t)
                  for t in self.interface.controller.tracks_missing()}

        def shown_name(track):
            # (a monitor track: "(off)" after its name when off)
            off = " (off)" if track.is_monitor and not track.monitor else ""
            if id(track) in silent:
                off = " (missing)"
            return column(track.name, min(text_width(track.name), 24 - len(off))) + off

        def after(track):
            """After its meter: what it is, and where it goes, when not
            the master mix (whose device is in its details, too long a
            line here)"""
            usual = track.is_mix or project.output_text(track) == project.mix_track.name
            return (kind_text(project, track).replace("(", "").replace(")", "")
                    + ("" if usual else f" to {output_text(self.interface, track)}"))

        moving = envelope_sends.movers(project) if project else {}

        def now(effect, value):
            """A volume or a pan, as an envelope send moves it"""
            return envelope_ui.value_now(self.interface, moving, effect.parameters[0], value) \
                if moving and effect is not None and effect.parameters else value

        names = {id(t): shown_name(t) for _, _, t in rows}
        ends = {id(t): after(t) for _, _, t in rows}
        # The columns: names on 24 and meters on 12, less where the
        # terminal has no room for what follows them: the names on the
        # longest, then the meters shorter, then none (the level stays)
        room = self.columns() - 39 - max(map(text_width, ends.values()), default=0)
        wide = 24 if room >= 24 + 12 else max(
            [12, *map(text_width, names.values())]
            + ([min(24, text_width(plan['name']))] if plan is not None else []))
        bar = min(12, room - wide)
        if bar < 6:
            bar = 0

        def level(meter, end=""):
            """A row's level, its meter and what follows, within the row"""
            left = self.columns() - 26 - wide
            if bar and bar + 13 + text_width(end) <= left:
                return meter.format(width=bar, label=False) + end
            # (no room for the meter: the level alone)
            return fit(meter.format(width=1, label=False)[:9] + end, left)

        page.line(f"Tracks ({len(shown)})", style='class:bold')
        page.line(f"  {'#':>2}  {'Track':<{wide}} {'Volume':>8}  {'Pan':>4}      {'Level':<8}")
        page.head()
        take_after, take_line = self.interface.take_row_after(), ""
        on_take = self.interface.on_take_row and plan is not None
        if plan is not None:
            take_line = (f"{'>' if on_take else ' '} rec {column(plan['name'], wide)} {'':>8}  {'':>4}     "
                         + level(self.interface.input_meter, " recording"))
        for i, number, track in rows:
            selected = i == self.interface.current_track_idx and not on_take
            flags = ("M" if track.mute else " ") + ("S" if track.solo else " ")
            # (a monitor track: its meter the input's)
            meter = self.interface.input_meter if track.is_monitor else self.interface.meter(track)
            end = ends[id(track)]
            if track.is_mix:
                limiter = limiter_text(self.interface, track)
                if text_width(limiter + end) > self.columns() - 35 - wide and " clipped " in limiter:
                    # (no room for both: the clipping; its screen has all)
                    limiter = limiter[limiter.index(" clipped "):]
                end = limiter + end
            line = (f"{'>' if selected else ' '} {number:>2}  {column(names[id(track)], wide)} "
                    f"{now(track.volume_effect, track.volume):>+6.1f}dB  "
                    f"{format_pan(now(track.pan_effect, track.pan)):>4}  {flags} "
                    f"{level(meter, end)}")
            page.line(line, style='class:selected' if selected else '', at=selected)
            if i == take_after:
                page.line(take_line, style='class:selected' if on_take else '', at=on_take)
        if not tracks:
            page.line("  No tracks: press a to add one (or : then load)")
        from ..keyboard import key_above_enter
        page.foot()
        page.blank()
        page.line(f"Enter the track, {key_above_enter()} new marker, Left/Right other views, ? keys")
        return page.view()

    def on_enter(self):
        # (no tracks: the mix track)
        self.interface.current_track_idx = min(self.interface.current_track_idx,
                                               len(self._tracks()) - 1)
        # (back from a track a folded bus gathers: on its bus)
        if self.interface.project:
            self.interface.current_track_idx = self.interface.shown_index(
                self.interface.current_track_idx)
        # (as the other top views: else the one left still speaks; a
        # project loaded says so after this)
        self.interface.status_message = ("Tracks - Up/Down select a track, Enter its screen, "
                                         "Left/Right other views")


def set_offset(interface, track, seconds: float):
    """Give a track an offset (seconds), heard at once"""
    seconds = round(seconds, 6) + 0.0
    if seconds == track.offset:
        return
    track.offset = seconds
    interface.project.dirty = True
    interface.controller.reload_tracks()


class OffsetTuneMode(LoopTuning):
    """Tune a track's offset by ear: the time keys shift its file
    (Insert/Delete 1 ms, Home/End 10 ms, PageUp/PageDown 100 ms; the
    earlier keys make it start earlier) while a short loop before, across
    or after the playback position (as it was when opened) plays, again
    from its start at every change.  Enter keeps the offset, ESC puts it
    back."""

    # An edit Escape puts back: undo waits (MixLabInterface.editing)
    holds_edit = "tuning the offset"
    POINT = "the position"

    def __init__(self, interface, track):
        super().__init__(interface)
        self.name = "Offset Fine-Tune"
        self.track = track
        self.original = track.offset
        self.position = interface.controller.current_position

    def gone(self):
        if self.interface.index_of_track(self.track) is None:
            return "The track is gone"
        return None

    def anchor(self) -> float:
        return self.position

    def get_key_bindings(self) -> List[KeyBinding]:
        moves = [KeyBinding(key, lambda k: self._move(self.MOVES[k]),
                            f"The track {'earlier' if delta < 0 else 'later'} by "
                            f"{self._ms(abs(delta))}", "Offset")
                 for key, delta in self.MOVES.items()]
        return moves + [
            KeyBinding('u', lambda k: self._move(self.original - self.track.offset),
                       "Put the offset back as it was", "Offset"),
        ] + self.loop_bindings() + [
            KeyBinding('enter', lambda k: self._finish(keep=True), "Keep the offset and exit", "Exit"),
            KeyBinding('escape', lambda k: self._finish(keep=False), "Put the offset back and exit", "Exit"),
        ]

    def _offset_text(self) -> str:
        moved = self.track.offset - self.original
        return f"{self.track.name}: offset {offset_text(self.track.offset)} ({moved:+.3f} s)"

    def _move(self, delta: float) -> bool:
        state = self._loop_state()
        set_offset(self.interface, self.track, self.track.offset + delta)
        self._restart_loop(state)
        self._say(self._offset_text())
        return True

    def _finish(self, keep: bool) -> bool:
        controller = self.interface.controller
        was_looping = controller.is_looping
        controller.loop_stop()
        changed = self.track.offset != self.original
        if not keep:
            set_offset(self.interface, self.track, self.original)
        controller.seek(self.position)
        if was_looping:
            # The loop was playing: playback goes on, from the position
            controller.play()
        self.interface.mode_manager.pop_mode()
        if not changed:
            self._say(f"{self.track.name}: offset unchanged")
        elif keep:
            self._say(f"{self.track.name}: offset {offset_text(self.track.offset)}")
        else:
            self._say(f"{self.track.name}: offset put back to {offset_text(self.original)}")
        return True

    def on_enter(self):
        controller = self.interface.controller
        if controller.is_playing and not controller.is_looping:
            self._set_placement(self.placement)
        self._say(f"Tuning the offset of {self.track.name}: Insert/Delete Home/End "
                  "PageUp/PageDown shift it, Space loops, Enter keeps, ESC puts back")

    def view(self):
        from ..interface import format_time
        page = Page()
        page.line(f"Offset of {self.track.name}", style='class:bold')
        page.line(f"Offset     {offset_text(self.track.offset)}   (was {offset_text(self.original)}, "
                  f"moved {self.track.offset - self.original:+.3f} s)", at=True)
        page.line(self.loop_line())
        page.line(f"Position   {format_time(self.position)}")
        page.blank()
        page.line("Insert/Delete +/-1 ms, Home/End +/-10 ms, PageUp/PageDown +/-100 ms "
                  "(earlier/later); Left/Right loop before/across/after, , and . loop length, "
                  "Ctrl+arrows speed;")
        page.line("Space loop, u undo, Enter keep, ESC put back")
        return page.view(wrap=True)
