# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Command registry for command mode

Provides a registry of all available commands that can be executed
from command mode (activated with ':' key).
"""

import math
from pathlib import Path
from typing import Callable, Dict, List, Tuple, TYPE_CHECKING

from . import automation_ui

if TYPE_CHECKING:
    from .interface import MixLabInterface


class Command:
    """A command that can be executed"""

    def __init__(
        self,
        name: str,
        description: str,
        execute: Callable[['MixLabInterface'], None],
        category: str = "General"
    ):
        self.name = name
        self.description = description
        self.execute = execute
        self.category = category


class CommandRegistry:
    """Registry of all available commands"""

    def __init__(self, interface: 'MixLabInterface'):
        self.interface = interface
        # Build command lookup table from the command list
        self.commands: Dict[str, Command] = {cmd.name: cmd for cmd in self.get_commands()}

    def get_commands(self) -> List[Command]:
        """All the commands of the : list (name, description, handler, category)"""
        return [
            # Project commands
            Command("save", "Save the current project", self._cmd_save, "Project"),
            Command("save-as", "Save the project under a new file name", self._cmd_save_as, "Project"),
            Command("project-name", "Change the project's name, which the header shows (its file "
                    "keeps its own)", self._cmd_project_name, "Project"),
            Command("load", "Load a project file", self._cmd_load, "Project"),
            Command("reload-files", "Open the tracks' audio files again, after another program "
                    "changed them", self._cmd_reload_files, "Project"),
            Command("sample-rate", "The project's sample rate: what the mix runs and plays at, "
                    "and what exports use unless given their own (track files at other rates "
                    "are resampled)",
                    self._cmd_sample_rate, "Project"),
            Command("default-ramps", "The project's default ramps: their length, and on which side "
                    "of a marker automations and stretches have theirs",
                    self._cmd_default_ramps, "Automation"),
            Command("scene-from-marker",
                    "Make a scene of the current marker's automations; they become its use until a marker",
                    lambda interface: automation_ui.scene_from_marker(interface), "Automation"),
            Command("export", "Export the mix: its range, format and file, then Export", self._cmd_export, "Project"),
            Command("quit", "Quit MixLab (warns if unsaved changes)", self._cmd_quit, "Project"),
            Command("quit!", "Quit MixLab without saving", self._cmd_quit_force, "Project"),
            Command("exit", "Exit MixLab (same as quit)", self._cmd_quit, "Project"),
            Command("exit!", "Exit MixLab without saving", self._cmd_quit_force, "Project"),

            # Vi-style shortcuts
            Command("q!", "Quit without saving (vi-style)", self._cmd_quit_force, "Project"),
            Command("x", "Save and quit (vi-style)", self._cmd_save_and_quit, "Project"),

            # Playback commands
            Command("play", "Start playback", self._cmd_play, "Playback"),
            Command("pause", "Pause playback", self._cmd_pause, "Playback"),
            Command("stop", "Stop playback", self._cmd_stop, "Playback"),
            Command("output", "Where the master mix plays (speakers, headphones...), at once; "
                    "saved with the project",
                    self._cmd_output, "Playback"),
            Command("input", "Choose what to record from (a microphone, an interface's input; "
                    "what an output plays)", self._cmd_input, "Recording"),
            Command("measure-latency", "Measure the input's latency with a loopback cable "
                    "(your output into your input): takes land exactly where played",
                    self._cmd_measure_latency, "Recording"),

            # Navigation commands
            Command("goto", "Go to time position (seconds, M:SS or H:MM:SS)", self._cmd_goto, "Navigation"),
            Command("cut-show", "Take out the passage from the marker reached to the next, from "
                    "every track, the markers after it earlier too",
                    lambda ui: __import__('mixlab.pieces_ui', fromlist=['cut_show']).cut_show(ui),
                    "Pieces"),
            Command("copy-show", "Play the passage from the marker reached to the next again "
                    "at another marker, in every track, what follows later",
                    lambda ui: __import__('mixlab.pieces_ui', fromlist=['copy_show']).copy_show(ui),
                    "Pieces"),
            Command("tune-show-join", "Slide what follows a cut or copy of the whole song, at "
                    "the marker reached, by ear; or search again where it fits",
                    lambda ui: __import__('mixlab.pieces_ui',
                                          fromlist=['tune_show_join']).tune_show_join(ui),
                    "Pieces"),

            # Display commands
            Command("help", "Show help", self._cmd_help, "Help"),
            Command("refresh", "Refresh the display", self._cmd_refresh, "Display"),
            Command("log", "View log messages and errors", self._cmd_log, "Display"),

            # Undo
            Command("undo", "Undo the last change (Ctrl+Z)", lambda ui: ui.undo(), "Undo"),
            Command("redo", "Redo the change undone (Ctrl+Y)", lambda ui: ui.redo(), "Undo"),
            Command("history", "The changes made: go back (or forward) to any of them",
                    self._cmd_history, "Undo"),

            # Remote control
            Command("control", "Open or close the remote control socket (mixlab-ctl)",
                    self._cmd_control, "Remote"),
            Command("control-undo", "Undo the last change made through remote control",
                    self._cmd_control_undo, "Remote"),

            # Debug commands
            Command("dump", "Describe what the engine plays, in the log", self._cmd_dump, "Debug"),
        ]

    def _cmd_history(self, interface):
        """The steps, newest first; Enter: the project as that step left it"""
        from .widgets.selector import GenericSelector
        history = interface.history
        if interface.project is None:
            interface.notice("No project loaded")
            return
        history.note(interface.project)
        rows = []
        in_force = set(history.in_force())
        for i in reversed(range(len(history.steps))):
            position = i + 1
            # (undone: after the position, or undone by a going back since)
            undone = position > history.position or (history.steps[i].back_to is None
                                                     and i not in in_force)
            mark = ("(now) " if position == history.position
                    else "(undone) " if undone else "")
            rows.append((mark + history.steps[i].line(), str(position)))
        start = "The project as loaded" if not history.trimmed else "The oldest state kept"
        rows.append((("(now) " if history.position == 0 else "") + start, "0"))

        def items(text):
            words = text.lower().split()
            return [r for r in rows if all(w in r[0].lower() for w in words)]

        def chosen(value):
            interface.mode_manager.pop_mode()
            interface.go_back_to(int(value))

        def cancel():
            interface.mode_manager.pop_mode()
            interface.status_message = "History closed, nothing changed"

        selector = GenericSelector(
            interface=interface, title=f"History ({len(history.steps)} change{'s' if len(history.steps) != 1 else ''})", get_items=items,
            on_select=chosen, on_cancel=cancel, prompt="Selection filter: ")
        interface.mode_manager.push_mode(selector)
        # (the selection on the state now)
        now = next((k for k, (_, v) in enumerate(rows) if v == str(history.position)), 0)
        selector._update_filtered_items()
        selector.selected_index = now

    def _cmd_output(self, interface):
        """Where the master mix goes: its Output (as in its details)"""
        from .modes.track import choose_output
        if interface.project is None:
            interface.notice("No project")
            return
        choose_output(interface, interface.project.mix_track)
    def _cmd_input(self, interface):
        """A list of what can be recorded from; the one chosen is taken at
        the next take"""
        from .engine import input_devices
        from .widgets.selector import GenericSelector
        ctl = interface.controller
        rows = [("The default input" + (" (current)" if not ctl.input else ""), "")]
        rows += [(d["label"] + (" (current)" if d["name"] == ctl.input else ""), d["name"])
                 for d in input_devices()]
        # (the one recorded from, even an output not made an input)
        if ctl.input and ctl.input not in [name for _, name in rows]:
            rows.append((f"{ctl.input} (current)", ctl.input))
        names = {name: label.replace(" (current)", "") for label, name in rows}

        def items(text):
            words = text.lower().split()
            return [r for r in rows if all(w in r[0].lower() for w in words)]

        def chosen(name):
            from .engine import save_chosen_input
            interface.mode_manager.pop_mode()
            off = ctl.set_input(name)
            save_chosen_input(name)
            interface.status_message = (f"Recording from {names.get(name, name)}"
                                        + (f"; {off.name} turned off" if off else ""))

        def cancel():
            interface.mode_manager.pop_mode()
            interface.status_message = "Input unchanged"

        interface.mode_manager.push_mode(GenericSelector(
            interface=interface, title="Record from", get_items=items, on_select=chosen,
            on_cancel=cancel, prompt="Selection filter: "))

    def _cmd_measure_latency(self, interface):
        interface.measure_latency()

    def register(self, command: Command):
        """Add a command"""
        self.commands[command.name] = command

    def get_command(self, name: str) -> Command:
        """The command of that name, or None"""
        return self.commands.get(name)

    def get_filtered_commands(self, filter_text: str) -> List[Tuple[str, str]]:
        """The commands whose name or description matches filter_text, as
        (display, value) pairs for the selector"""
        words = filter_text.lower().split()

        results = []
        for name, cmd in sorted(self.commands.items()):
            # Each word typed somewhere in its name, description or category
            where = f"{name} {cmd.description} {cmd.category}".lower()
            if all(w in where for w in words):

                # Create display string: "name - description"
                display = f"{name} - {cmd.description}"
                results.append((display, name))

        return results

    def execute(self, command_name: str):
        """Run the command of that name"""
        command = self.get_command(command_name)
        if command:
            command.execute(self.interface)
        else:
            self.interface.notice(f"Unknown command: {command_name}")

    # Command implementations

    def _cmd_save(self, interface: 'MixLabInterface'):
        """Save the current project"""
        if interface.project and not interface.project.filepath:
            self._cmd_save_as(interface)
            return
        interface.save_project()

    def _cmd_save_as(self, interface: 'MixLabInterface'):
        """Save the project under a new file name"""
        if not interface.project:
            interface.notice("No project loaded")
            return
        current = str(interface.project.filepath or Path.cwd() / "project.mixlab")

        def submit(text):
            path = Path(text).expanduser()
            if not path.suffix:
                path = path.with_suffix(".mixlab")
            interface.save_project(path)

        interface.prompt_text("Save project as", submit, initial=current, prompt="File: ",
                              validate=lambda t: None if t else "File name required")

    def _cmd_project_name(self, interface: 'MixLabInterface'):
        """The project's name"""
        project = interface.project
        if not project:
            interface.notice("No project loaded")
            return

        def submit(text):
            project.name = text.strip()
            project.dirty = True
            interface.status_message = f"Project named {project.name}"

        interface.prompt_text("Name of the project", submit, initial=project.name, prompt="Name: ",
                              validate=lambda t: None if t.strip() else "A name, please")

    def _cmd_load(self, interface: 'MixLabInterface'):
        """Load a project file"""
        from .file_utils import select_file_interactive

        if interface.project and interface.project.dirty:
            interface.status_message = "Unsaved changes! Save first (or :quit! and restart)"
            return

        def is_project(path):
            return path.endswith(('.mixlab', '.yaml', '.yml'))

        initial = str(interface.project.filepath.parent) if interface.project and interface.project.filepath else None
        select_file_interactive(
            interface=interface,
            title="Load Project",
            file_filter=is_project,
            initial_dir=initial,
            on_success=lambda path: interface.load_project(path),
            on_cancel=lambda: setattr(interface, 'status_message', "Load cancelled"),
        )

    def _cmd_export(self, interface: 'MixLabInterface'):
        """The export screen (its range, format and file; then Export)"""
        if not interface.project or not interface.project.tracks:
            interface.notice("Nothing to export")
            return
        from .modes.export import ExportSettingsMode
        interface.mode_manager.push_mode(ExportSettingsMode(interface))

    def _cmd_quit(self, interface: 'MixLabInterface'):
        """Quit the application (warns if unsaved changes)"""
        interface.quit()

    def _cmd_quit_force(self, interface: 'MixLabInterface'):
        """Quit the application without checking for unsaved changes"""
        interface.exit()

    def _cmd_save_and_quit(self, interface: 'MixLabInterface'):
        """Save the current project and quit (vi-style :x)"""
        if interface.controller.recording is not None:
            interface.exit()        # (refused, said: the take first)
            return
        if interface.project and interface.project.dirty:
            if not interface.save_project():
                return
        interface.exit()

    def _cmd_play(self, interface: 'MixLabInterface'):
        if interface.controller.play():
            interface.status_message = "Playing" + interface.listening_note()
        else:
            interface.notice(interface.controller.cannot_play())

    def _cmd_pause(self, interface: 'MixLabInterface'):
        # (as Space: a passage repeated stays so)
        interface.controller.pause(keep_repeat=True)
        passage = interface.controller.repeating
        interface.status_message = (
            interface.mode_manager.global_hotkeys._repeat_text(passage) if passage else "Paused")

    def _cmd_stop(self, interface: 'MixLabInterface'):
        interface.controller.stop()
        interface.status_message = "Stopped"

    def _cmd_goto(self, interface: 'MixLabInterface'):
        """Go to a time position"""
        from .interface import format_time

        def submit(text):
            seconds = parse_time(text)
            interface.controller.seek(seconds)
            interface.status_message = f"Seeked to {format_time(seconds)}"

        interface.prompt_text("Go to time (seconds, M:SS or H:MM:SS)", submit,
                              initial=format_time(interface.controller.current_position),
                              prompt="Time: ",
                              validate=lambda t: None if parse_time(t) is not None else "Invalid time",
                              value=True)

    def _cmd_sample_rate(self, interface: 'MixLabInterface'):
        """The project's rate (see choose_sample_rate)"""
        choose_sample_rate(interface)

    def _cmd_default_ramps(self, interface: 'MixLabInterface'):
        """The project's default ramps (modes/ramps.py)"""
        from .modes.ramps import DefaultRampsScreen
        if not interface.project:
            interface.notice("No project loaded")
            return
        interface.mode_manager.push_mode(DefaultRampsScreen(interface))

    def _cmd_help(self, interface: 'MixLabInterface'):
        interface.mode_manager._show_help()

    def _cmd_refresh(self, interface: 'MixLabInterface'):
        interface.refresh_display()
        interface.status_message = "Display refreshed"

    def _cmd_log(self, interface: 'MixLabInterface'):
        from .modes.log_viewer import LogViewerMode
        interface.mode_manager.push_mode(LogViewerMode(interface))

    def _cmd_control(self, interface: 'MixLabInterface'):
        control = interface.control
        interface.set_control(not (control is not None and control.running))

    def _cmd_control_undo(self, interface: 'MixLabInterface'):
        from .control import RemoteError
        if interface.control is None or not interface.control._remote_steps():
            interface.notice("No remote change to undo")
            return
        request = {'op': 'undo', 'who': 'You', 'force': True}
        try:
            reply = {'ok': True, 'result': interface.control.op_undo(request)}
        except RemoteError as e:
            reply = {'ok': False, 'error': str(e)}
            interface.notice(str(e))
        interface.control.record(request, reply)

    def _cmd_reload_files(self, interface: 'MixLabInterface'):
        """The files as they are now; the project and the playback stay"""
        ctl = interface.controller
        if interface.project is None:
            interface.notice("No project loaded")
            return
        if ctl.recording is not None:
            interface.notice("Recording: stop the take first")
            return
        if not any(t.file for t in interface.project.engine_tracks):
            interface.notice("No audio file in this project")
            return
        try:
            ctl.reload_files()
        except RuntimeError as e:
            interface.notice(f"{e}: the files stay as they were")
            return
        interface.status_message = "Audio files opened again" + interface.missing_note()

    def _cmd_dump(self, interface: 'MixLabInterface'):
        """Describe what the engine plays (tracks, effects, cache) in the log"""
        from .logger import get_logger
        logger = get_logger()
        logger.info("=== Engine state ===")
        for line in interface.controller.describe().split('\n'):
            logger.info(line)
        interface.status_message = "Engine state written to the log (use :log to view)"


def parse_time(text: str):
    """Parse "SS[.mmm]", "M:SS[.mmm]" or "H:MM:SS[.mmm]" into seconds (None if invalid)"""
    try:
        parts = [float(p) for p in text.strip().split(':')]
    except ValueError:
        return None
    if not parts or len(parts) > 3 or any(p < 0 or not math.isfinite(p) for p in parts):
        return None
    seconds = 0.0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


def _validate_non_negative(text: str):
    try:
        value = float(text)
    except ValueError:
        return "Not a number"
    if not math.isfinite(value):
        return "Not a number"
    return None if value >= 0 else "Must be zero or more"


def file_rates(interface) -> dict:
    """How many of the project's track files are at each rate (those that
    cannot be read left out).  A file is counted once, however many tracks
    or pieces play it, and those the engine has open are not read again:
    from a network's disk, hundreds of tracks took seconds."""
    from .pieces import file_rate
    rates: dict = {}
    for path in {interface.controller._resolve_file(t)
                 for t in interface.project.file_tracks if t.file}:
        rate = file_rate(path)
        if rate is not None:
            rates[rate] = rates.get(rate, 0) + 1
    return rates


def choose_sample_rate(interface):
    """The project's rate, chosen from the usual ones (or typed), each
    with how many track files are at it (:sample-rate, and the master
    mix's details)"""
    from .widgets.selector import GenericSelector
    project, ctl = interface.project, interface.controller
    if project is None:
        interface.notice("No project loaded")
        return
    if ctl.recording is not None:
        interface.notice("Stop recording first: the engine is made anew at another rate")
        return
    from .devices import pw_objects, rate_note
    rates = file_rates(interface)
    usual = [44100, 48000, 88200, 96000, 176400, 192000]
    # (PipeWire once, for every row: what it does with each rate)
    objects = pw_objects()
    node = ctl._heard_node()

    def row(rate):
        n = rates.get(rate, 0)
        label = f"{rate} Hz"
        if rate == project.sample_rate:
            label += " (current)"
        notes = []
        if n:
            notes.append(f"{n} track file{'s' if n > 1 else ''} at this rate")
        heard = rate_note(rate, node, objects)[0]
        if heard:
            notes.append(heard)
        if notes:
            label += ": " + ", ".join(notes)
        return (label, str(rate))

    def items(text):
        text = text.strip().lower().removesuffix("hz").strip()
        shown = sorted(set(usual) | set(rates) | {project.sample_rate})
        if text.isdigit() and 8000 <= int(text) <= 384000 and int(text) not in shown:
            shown.append(int(text))
        return [row(r) for r in shown if not text or text in str(r)]

    def chosen(value):
        rate = int(value)
        interface.mode_manager.pop_mode()
        if rate == project.sample_rate:
            interface.status_message = f"Sample rate unchanged: {rate} Hz"
            return
        try:
            ctl.set_sample_rate(rate)
        except RuntimeError as e:
            interface.notice(f"Sample rate unchanged ({project.sample_rate} Hz): {e}")
            return
        project.dirty = True
        others = sum(n for r, n in rates.items() if r != rate)
        interface.status_message = (
            f"Sample rate {rate} Hz: the mix and playback, and exports by default"
            + (f"; {others} track file{'s' if others > 1 else ''} resampled" if others else ""))

    def cancel():
        interface.mode_manager.pop_mode()
        interface.status_message = f"Sample rate unchanged: {project.sample_rate} Hz"

    interface.mode_manager.push_mode(GenericSelector(
        interface=interface, title="Sample rate", get_items=items, on_select=chosen,
        on_cancel=cancel, prompt="Selection filter, or type a rate: "))
