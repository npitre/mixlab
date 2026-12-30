# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Interactive interface with proper container layout"""

from pathlib import Path
import os
import threading
import time
import weakref
from typing import Optional
from .terminal import Terminal, text_width
from .logger import get_logger

from .project import UNTITLED, Project, Track, Marker, new_take
from .services import ParameterService
from .engine import MixEngineController
from .widgets import VUMeter
from .keyboard import arrows_lack_modifiers
from .mode_manager import ModeManager
from .recovery import state_dir
from .modes.track import TracksView
from .modes.top import speed_text


def format_time(seconds: float) -> str:
    """Format seconds as MM:SS.mmm (a negative one, such as the offset of a
    file whose start is cut: -MM:SS.mmm)"""
    if seconds < 0:
        text = format_time(-seconds)
        return text if text == "0:00.000" else f"-{text}"
    minutes = int(seconds // 60)
    secs = seconds % 60
    return f"{minutes}:{secs:06.3f}"


def warn_about_console_keys():
    """Once for each user: on a console where Shift and Ctrl with the
    arrows do nothing, what makes them work"""
    if not arrows_lack_modifiers():
        return
    said = state_dir() / "console-keys-said"
    try:
        if said.exists():
            return
        said.parent.mkdir(parents=True, exist_ok=True)
        said.touch()
    except OSError:
        pass
    get_logger().warning("This console does not report Shift and Ctrl with the arrows: "
                         "\"sudo mixlab-console-keys\" makes them work (said once; the "
                         "manual's chapter 11, Usual troubles, has more)")


class MixLabInterface:
    """Interactive interface with container-based layout"""

    def __init__(self, output: Optional[str] = None, input: Optional[str] = None):
        self.project: Optional[Project] = None
        self._current, self._current_idx = None, 0      # (see current_track_idx)
        self.last_marker_jump = None  # Last Marker jumped to (Shift+Tab within 2 s)
        # What Shift+A automates outside parameter screens: 'volume' or
        # 'pan', the one last changed with the global keys
        self.last_touched = 'volume'
        # Changes not yet made automations: param -> (snapshot before them,
        # the edit target's key and the current marker then); see
        # automation_ui.note_change / take_pending
        self.pending = {}
        self.last_marker_jump_time = 0.0
        self.speed = 1.0              # playback speed (pitch kept)
        self.previous_speed = 1.0     # for Ctrl+Up
        # The limiter's gain reduction (dB, last second) and frames clipped
        # since playback started, for the Mix row (kept when stopped)
        self.mix_meter = (0.0, 0)
        # Probe mode (P): the probe follows the selection (see _follow_probe)
        self.probing = False
        # The status line: each update counts (_status_seq), and the cursor
        # goes there unless the selection moved meanwhile, until a key that
        # changes neither puts it back (_follow_cursor, before each redraw)
        self._status_seq = 0
        self.measuring = False      # a latency or a lag (noise plays): one at a time, no take
        self.status_message = "Welcome to MixLab - ? for keys, : for all actions"
        # A take's frames lost, logged without flooding the log (see
        # _recording_status)
        from .logger import Repeated
        self._lost: Optional[int] = None      # (None: no take)
        # What starting the take changed (see _play_plainly), said while it
        # starts
        self._take_note = ""
        self._lost_log = Repeated(
            lambda n, _: f"Recording: {n} frames of the input lost, the disk too slow to keep up",
            lambda n, s, _: f"Recording: {n} more frames lost in the last {s:.0f} s")
        self._cursor_on_status = False
        # The next draw puts the cursor on the status line whatever moved
        # (see alert)
        self._status_forced = False
        self._seen_selection = None
        self._seen_seq = None
        self._key_pressed = False
        self._warned = set()      # errors logged once (see _follow_cursor)
        self._saved_stderr = None     # see capture_stderr
        self.project_saved_this_session = False  # Track if project was saved during this session
        self.control = None       # the remote control server (see set_control)
        from .history import History
        self.history = History()  # undo, redo (history.py)
        # What a crash would lose, written aside (recovery.py)
        from .recovery import Recovery
        self.recovery = Recovery()
        self.history.on_change = lambda data: self.recovery.changed(self.project, data)
        self._take_noted = False      # the take's start given to it
        # (_note_take runs on the ticker thread, finish_take on this one: a
        # take ended must not be noted after)
        self._take_lock = threading.Lock()
        self._take_noted_at: Optional[tuple] = None    # (its start noted, when)
        self.recovery_offered = False # (see offer_recovery)
        self._leaving = False         # exit() asked (not a crash)

        # Connect logger to interface for status updates
        from .logger import get_logger
        logger = get_logger()
        logger.set_interface(self)

        # Create mode manager early (needed by layout)
        self.mode_manager = ModeManager(self)

        # The terminal (terminal.py): keys go to on_key, the screen is
        # made by _render before each redraw: the header line, the current
        # screen's view (screen.py), the status line; the cursor goes where
        # _follow_cursor says
        self.terminal = Terminal()

        # The audio engine; while playing, it ticks (positions, meters) and
        # reports what it does by itself
        # A meter per track (the mix track's included), gone with it
        self.meters = weakref.WeakKeyDictionary()
        # The take being recorded, shown in the tracks view where it will
        # go (take_plan), its meter the input's
        self.take_row: Optional[dict] = None
        # The pass under way (punch.py): its track and its passage
        self.punch: Optional[dict] = None
        # The last one made: its track and its marker (punch._again_there)
        self.last_punch: Optional[tuple] = None
        self.input_meter = VUMeter()
        # The selection on that row (no track selected meanwhile)
        self.on_take_row = False
        # The progress of the take last said, and what else was said since
        # (and when: see _recording_status)
        self._progress: Optional[str] = None
        self._said, self._said_at = None, 0.0
        self.controller = MixEngineController(output=output, on_tick=self._on_engine_tick,
                                              on_event=self._on_engine_event, input=input)

        # Create parameter service (will be updated when project loads)
        self.param_service = None

        # Set initial mode (mode_manager was created earlier)
        self.mode_manager.push_mode(TracksView(self))

    def _jump_to_marker(self, marker: Marker):
        """Jump to a marker and update tracking/status"""
        self.controller.seek(marker.time)
        self.last_marker_jump = marker
        self.last_marker_jump_time = marker.time
        self.status_message = f"Marker {marker.number}: {marker.name} at {format_time(marker.time)}"

    def add_marker(self, name: str, time: float) -> Marker:
        """Add a marker (it becomes the current marker: it is here)"""
        marker = self.project.add_marker(name, time)
        self.last_marker_jump = marker
        self.last_marker_jump_time = time
        return marker

    def current_marker(self) -> Optional[Marker]:
        """The current marker: the last one reached, i.e. the last at or
        before the current position"""
        from .hotkeys import MARKER_TOLERANCE
        if not self.project or not self.project.markers:
            return None
        position = self.controller.current_position + MARKER_TOLERANCE
        reached = [m for m in self.project.markers if m.time <= position]
        return max(reached, key=lambda m: (m.time, m.number)) if reached else None

    # ------------------------------------------------------------------
    # Project management
    # ------------------------------------------------------------------

    def load_project(self, path) -> bool:
        """Load a project file and hand it to the audio engine

        Returns True on success.  Errors go to the log and status line.
        """
        from .logger import get_logger
        logger = get_logger()
        path = Path(path)
        # (the take belongs to this project: it would end in the next one)
        if self.controller.recording is not None:
            self.notice("Recording: stop it first (Shift+R or Space)")
            return False
        try:
            project = Project.load(path)
        except Exception as e:
            logger.error(f"Error loading project {path}: {e}")
            self.status_message = f"Error loading project: {e}"
            return False

        errors = project.validate_track_files()
        for error in errors:
            logger.error(f"{error} (silent until it is back, or another file is chosen)")

        self.set_project(project)
        try:
            self.controller.load_project(project)
        except Exception as e:
            logger.error(f"Error starting audio engine: {e}")
            self.status_message = f"Error starting audio engine: {e}"
            return False
        # (the engine put the effects' parameters in their plugins' order:
        # the history starts from the project as the engine has it)
        self.history.reset(project)
        # The monitor track saved on (one at a time): on again, but muted
        # (see Track), which Ctrl+Z undoes
        monitor = next((t for t in project.monitor_tracks if t.saved_monitor), None)
        monitor_said = ""
        if monitor is not None:
            monitor_said = f"; {monitor.name} on, muted"
            try:
                self.controller.set_monitor(monitor, True)
            except RuntimeError as e:
                logger.error(f"Monitoring {monitor.name}: {e}")
                monitor_said = f"; {monitor.name} off: {e}"
                monitor.mute = monitor.saved_mute
            self.history.reset(project)
            if monitor.monitor and not monitor.saved_mute:
                self.history.opened_muted(project, monitor)
                monitor_said += " (Ctrl+Z unmutes it)"
            # (as loaded: nothing unsaved)
            project.dirty = False

        if project.current_position > 0:
            self.controller.seek(project.current_position)
        self.close_screens()
        logger.info(f"Loaded project: {project.name} from {path}")
        self.status_message = f"Loaded: {project.name} ({project.track_count()} tracks)"
        self.status_message += monitor_said + self.missing_note()
        if self.controller.no_output:
            self.status_message += f"; no sound: {self.controller.no_output} (exporting works)"
        self.offer_recovery(path)
        return True

    def missing_note(self) -> str:
        """After a message: the tracks whose files are missing"""
        tracks = self.controller.tracks_missing()
        if not tracks:
            return ""
        files = len({t.file for t in tracks})
        names = list(dict.fromkeys(
            (self.project.folded_into(t) or t).name for t in tracks))
        more = f" and {len(names) - 3} more" if len(names) > 3 else ""
        return (f"; {files} audio file{'s' if files > 1 else ''} missing (see :log), "
                f"silent: {', '.join(names[:3])}{more}")

    def set_project(self, project: Project):
        """Make a project current (without touching the audio engine)"""
        if project is not self.project:
            # (the last one's unsaved changes are let go: not to recover)
            self.recovery.clear()
        self.project = project
        self.last_punch = None
        self.param_service = ParameterService(project, self.controller)
        project.param_service = self.param_service
        # The first track (none: the mix track)
        self.current_track_idx = 0 if project.tracks else self.MIX
        self.last_marker_jump = None
        self.pending = {}
        self.history.reset(project)

    def new_project(self, path) -> Project:
        """A new empty project, to be saved as `path` (nothing written until
        then: its takes go beside it)"""
        path = Path(path)
        project = Project(path.stem)
        project.filepath = path
        # (PipeWire's usual rate: a first file added sets its own)
        project.sample_rate = 48000
        self.set_project(project)
        self.controller.project = project
        self.offer_recovery(path)
        return project

    def ensure_project(self) -> Project:
        """Return the current project, creating an empty one if needed"""
        if self.project is None:
            self.set_project(Project())
            self.project.sample_rate = 48000     # (as new_project)
            self.controller.project = self.project
        return self.project

    def save_project(self, path=None) -> bool:
        """Save the project (to its own file, or to path)"""
        if not self.project:
            self.notice("No project loaded")
            return False
        path = Path(path) if path else self.project.filepath
        if not path:
            self.notice("No file name yet - use :save-as")
            return False
        old_dir = self.project.filepath.parent if self.project.filepath else Path.cwd()
        name = self.project.name
        if name == UNTITLED:
            # (never named: as its file, until :project-name)
            self.project.name = path.stem
        try:
            self.project.save(path, current_position=self.controller.current_position)
        except Exception as e:
            self.project.name = name
            self.status_message = f"Error saving: {e}"
            return False
        self.project_saved_this_session = True
        # (nothing to recover: before mark_saved, which may rewrite the
        # history's paths)
        self.recovery.clear()
        self.history.mark_saved(self.project, old_dir)
        # (a take under way stays protected: noted again, with the project
        # as saved, by the ticker's next look)
        if self.controller.recording is not None:
            with self._take_lock:
                self._take_noted, self._take_noted_at = False, None
        self.status_message = f"Saved to {path}"
        return True

    # ------------------------------------------------------------------
    # Undo, redo, the history (history.py)
    # ------------------------------------------------------------------

    def after_key(self):
        """After a key: a change to the project becomes a step; the probe
        follows the selection"""
        # (a join tuned by ear: one step as its screen is left, none if put
        # back)
        if not any(getattr(m, 'one_step', False) for m in self.mode_manager.mode_stack):
            self.history.note(self.project)
        self._follow_probe()

    # ------------------------------------------------------------------
    # The probe (docs/technical/ROUTING_DESIGN.md, Probe)
    # ------------------------------------------------------------------

    def probe_point(self):
        """Where the probe is, from the screen and its selection: (track,
        k), just before its effect k (its effect count: its output); None
        on a screen that says nothing (it stays where it was)"""
        from .modes.effect import EffectListMode, EffectParameterMode
        from .modes.track import TracksView
        for mode in reversed(self.mode_manager.mode_stack):
            if isinstance(mode, EffectParameterMode):
                track = mode._get_current_track()
                return None if track is None else (track, mode.effect_index)
            if isinstance(mode, EffectListMode):
                track = mode._get_current_track()
                if track is None:
                    return None
                if mode.on_track or mode.on_output or not track.effects:
                    return (track, len(track.effects))
                return (track, mode.selected_effect_idx)
            if isinstance(mode, TracksView):
                track = self._get_current_track()
                return None if track is None else (track, len(track.effects))
        return None

    def probe_text(self) -> str:
        """Where the probe is, in words: "Track 2: Bass, before Compressor",
        "Track 2: Bass, its output".
        """
        probe = self.controller.probe if self.controller else None
        if probe is None:
            return ""
        track, k = probe
        where = (f"before {track.effects[k].name}" if k < len(track.effects)
                 else "its output")
        if self.controller.file_missing(track):
            where += " (its file is missing: silent)"
        return f"{self.describe_track(track)}, {where}"

    def listening_note(self) -> str:
        """" (Bass soloed)", " (probe: Track 2: Bass, before Compressor)":
        what is heard when not the whole mix, for the play messages (a
        silent track soloed is otherwise only silence); "" for the mix"""
        if self.probing and self.probe_text():
            return f" (probe: {self.probe_text()})"
        soloed = self._soloed()
        return f" ({soloed.name} soloed)" if soloed is not None else ""

    def monitor_note(self, reverse: bool = False) -> str:
        """For the play and speed messages, a monitor track on: the input
        is not heard backward nor at another speed"""
        if self.controller.monitoring() is None:
            return ""
        if reverse:
            return " (the input monitored is not heard backward)"
        if getattr(self, 'speed', 1.0) != 1.0:
            return " (the input monitored is not heard at another speed)"
        return ""

    def toggle_probe(self):
        """P: the probe mode on (the probe at the selection), in place of a
        solo, or off: the mix again"""
        self.probing = not self.probing
        if not self.probing:
            self.controller.set_probe(None)
            self.status_message = "Probe off: the mix again"
            return
        self.controller.probe = None
        soloed = self._soloed()
        self._follow_probe(started=True)
        if self.controller.probe is None:
            self.probing = False
            self.notice("Nothing to probe here: select a track or an effect")
        elif soloed is not None:
            # (the probe first: the whole mix is not heard between them)
            self.controller.solo_track(soloed, False)
            self.status_message += "; solo off"

    def _soloed(self):
        """The track soloed, None if none"""
        return next((t for t in self.project.tracks if t.solo), None) if self.project else None

    def _follow_probe(self, started: bool = False):
        """While probing, the probe at the selection (said when it moves).
        A track soloed since it started (by a script): the solo in its
        place, as `s` does"""
        if not self.probing or self.controller is None or self.project is None:
            return
        if self.controller.recording is not None:
            return              # (what is heard stays as it is during a take)
        if not started and self._soloed() is not None:
            self.probing = False
            self.controller.set_probe(None)
            return
        point = self.probe_point()
        if point is None or point[0] not in self.project.all_tracks():
            point = self.controller.probe
        if point is not None and point[0] not in self.project.all_tracks():
            point = None
        if point != self.controller.probe:
            self.controller.set_probe(*point) if point else self.controller.set_probe(None)
            self.status_message = (f"Probe: {self.probe_text()}" if point
                                   else "Probe: nothing here")

    def editing(self) -> Optional[str]:
        """What a screen is editing, which Escape would put back (a value
        being adjusted, markers being tuned, text being typed): undo then
        waits, as what it would put back may no longer be there.  None if
        nothing."""
        for mode in self.mode_manager.mode_stack:
            what = getattr(mode, 'holds_edit', None)
            if what:
                return what
        return None

    def _refuse_while_editing(self) -> bool:
        what = self.editing()
        if what:
            self.notice(f"Finish {what} first (Enter keeps it, Escape puts it back)")
            return True
        return False

    def _undo_redo(self, which: str) -> bool:
        from . import history
        if self.project is None:
            self.notice("No project loaded")
            return True
        if self._refuse_while_editing():
            return True
        self.history.note(self.project)
        try:
            step = (history.undo if which == "undo" else history.redo)(self)
        except ValueError as e:
            self.notice(f"Cannot {which}: {e}")
            return True
        if step is None:
            self.notice("Nothing to undo" if which == "undo" else "Nothing to redo")
            return True
        who = "" if step.who == history.YOU else f" ({step.who})"
        self.status_message = f"{'Undone' if which == 'undo' else 'Redone'}: {step.say}{who}"
        return True

    def undo(self) -> bool:
        return self._undo_redo("undo")

    def redo(self) -> bool:
        return self._undo_redo("redo")

    def go_back_to(self, position: int) -> bool:
        """The state after the first position steps of the history"""
        from . import history
        if self._refuse_while_editing():
            return True
        self.history.note(self.project)
        try:
            moved = history.go_to(self, position)
        except ValueError as e:
            self.notice(f"Cannot go back there: {e}")
            return True
        if not moved:
            self.notice("Already there")
        else:
            n = abs(moved)
            self.status_message = (f"{'Undone' if moved < 0 else 'Redone'} {n} "
                                   f"step{'s' if n > 1 else ''}")
        return True

    def export_path(self) -> Path:
        """Where the export goes (the project's export settings): the
        file's name, else the project file's, with the format's extension,
        in the project's folder.  Only a folder named (music/, .., ~):
        the project file's name in it"""
        settings = self.project.export
        folder = self.project.filepath.parent if self.project.filepath else Path.cwd()
        if settings.file:
            base = Path(settings.file)
            try:
                base = base.expanduser()
            except RuntimeError:        # (~name: nobody has this name here)
                pass
            if settings.file == "~" or settings.file.rsplit("/", 1)[-1] in ("", ".", ".."):
                base /= self.project.filepath.stem if self.project.filepath else self.project.name
            base = base if base.is_absolute() else folder / base
        else:
            base = self.project.filepath or folder / self.project.name
        return base.with_name(base.name + settings.extension) if settings.file \
            else base.with_suffix(settings.extension)

    def export_project(self):
        """Export the mix in the background, as the project's export
        settings say (the export screen: modes/export.py)"""
        import threading
        from .modes.export import ExportMode

        if not self.project or not self.project.tracks:
            self.notice("Nothing to export")
            return
        settings = self.project.export
        end = settings.end.time if settings.end is not None else self.controller.get_length()
        if end <= 0.0:
            # (no file, only a sound made in a bus, say)
            self.notice("The project has no length: set the export's end" + self.missing_note())
            return
        if end <= (settings.start.time if settings.start else 0.0):
            self.notice("The export's end must come after its start")
            return
        output_path = self.export_path()
        cancel = threading.Event()
        mode = ExportMode(self, output_path, cancel)
        self.mode_manager.push_mode(mode)

        def progress(percent):
            mode.progress = percent
            self.refresh()

        def worker():
            error = None
            result = None
            try:
                result = self.controller.render_to_file(str(output_path), progress, cancel,
                                                        settings)
            except Exception as e:
                error = e
            self.call_from_thread(lambda: mode.finish(result, error))

        threading.Thread(target=worker, daemon=True).start()

    def call_from_thread(self, fn):
        """Run fn in the UI event loop (now, if it is not running)"""
        if self.terminal.running:
            self.terminal.call_soon(fn)
        else:
            fn()

    def refresh(self):
        """Redraw soon (from any thread)"""
        self.terminal.refresh()

    def exit(self) -> bool:
        """Leave MixLab (run() returns): its recovery file deleted then
        (left as it is by a crash).  Refused while recording, said (q,
        :quit!, :q! and :x alike): leaving would drop the take, and the
        recovery file that points to it.  Whether it left."""
        if self.controller.recording is not None:
            self.notice("Recording: stop the take first (Space), then quit")
            return False
        self._leaving = True
        self.terminal.exit()
        return True

    def quit(self) -> bool:
        """q, :quit: leave MixLab, unless there are unsaved changes (said)"""
        if self.project and self.project.dirty:
            self.status_message = "Unsaved changes! Use :x to save and quit, or :quit! to discard"
        else:
            self.exit()
        return True

    def prompt_text(self, title: str, on_submit, initial: str = "", prompt: str = "> ",
                    validate=None, value: bool = False):
        """Ask for a line of text (pushes a TextInputMode); value: a
        number or a time, the one offered replaced by typing"""
        from .widgets.text_input import TextInputMode
        self.mode_manager.push_mode(
            TextInputMode(self, title, on_submit, initial=initial, prompt=prompt, validate=validate,
                          value=value))

    def prompt_time(self, title: str, time: float, on_submit):
        """Ask for a time in the project, `time` (seconds) offered: accepted
        as it is, on_submit gets it whole, not the milliseconds shown"""
        from .commands import parse_time
        offered = format_time(time)
        self.prompt_text(
            title, lambda text: on_submit(time if text == offered else parse_time(text)),
            initial=offered, prompt="Time: ",
            validate=lambda text: (None if parse_time(text) is not None
                                   else "Expected seconds, M:SS or H:MM:SS"),
            value=True)

    def on_key(self, key: str):
        """A key pressed: Ctrl+L redraws the whole screen; the others go to
        the screens (mode_manager.process_key: the current screen, then the
        global hotkeys in hotkeys.py)"""
        if key == 'c-l':
            self.refresh_display()
            return
        self._key_pressed = True
        self.mode_manager.process_key(key)

    def _on_error(self, error: BaseException):
        """An exception from a key or a call in the loop: logged, said on
        the status line; MixLab goes on"""
        import traceback
        from .logger import get_logger
        get_logger().error("".join(traceback.format_exception(error)).rstrip())
        self.status_message = f"Error: {type(error).__name__}: {error} - type :log to view"

    # current_track_idx of the mix track: the row above the tracks
    MIX = -1

    @property
    def current_track_idx(self) -> int:
        """The current track, as its index in the project's tracks (MIX:
        the mix track).  The track itself is what is kept: tracks added,
        removed or moved before it (pieces, an undo) leave it current.
        Gone, the next one shown takes its place, else the last."""
        tracks = self.project.tracks if self.project else []
        if self._current is None:
            if not 0 <= self._current_idx < len(tracks):
                return self._current_idx
            self._current = tracks[self._current_idx]
        index = next((i for i, t in enumerate(tracks) if t is self._current), None)
        if index is None:
            index = self.next_shown(min(self._current_idx, len(tracks)))
            if index is None:
                index = max((i for i, t in enumerate(tracks)
                             if self.project.folded_into(t) is None), default=self.MIX)
            self.current_track_idx = index
        self._current_idx = index
        return index

    @current_track_idx.setter
    def current_track_idx(self, index: int):
        tracks = self.project.tracks if self.project else []
        self._current = tracks[index] if 0 <= index < len(tracks) else None
        self._current_idx = index

    def shown_index(self, index: int) -> int:
        """The index of the row the tracks view shows a track on: its own,
        or that of the folded bus (a track made of pieces) it is in"""
        track = self.track_by_index(index)
        bus = self.project.folded_into(track) if track is not None else None
        while bus is not None:
            index, bus = self.index_of_track(bus), self.project.folded_into(bus)
        return index

    def _follow_screen(self):
        """After another track was made current (a take, a monitor track):
        a track's screen, if open, keeps its own current"""
        follow = getattr(self.mode_manager.current_mode, '_follow', None)
        if follow is not None:
            follow()

    def index_of_track(self, track) -> Optional[int]:
        """A track's index (MIX for the mix track), None if it is gone"""
        if not self.project:
            return None
        if track is self.project.mix_track:
            return self.MIX
        try:
            return self.project.tracks.index(track)
        except ValueError:
            return None

    def close_screens(self):
        """Back to the top view, made again (another project: a screen
        above it would show the old one's objects)"""
        manager = self.mode_manager
        while len(manager.mode_stack) > 1:
            manager.pop_mode()
        root = manager.current_mode
        if root is not None:
            manager.replace_mode(type(root)(self))

    def track_by_index(self, index: int) -> Optional[Track]:
        """The track at an index of project.tracks, or the mix track for
        MIX (never Python's negative indexing)"""
        if not self.project:
            return None
        if index == self.MIX:
            return self.project.mix_track
        if 0 <= index < len(self.project.tracks):
            return self.project.tracks[index]
        return None

    def _get_current_track(self) -> Optional[Track]:
        """Get currently selected track (the mix track included; none on
        the row of a take being recorded)"""
        if self.on_take_row and self.take_row is not None:
            return None
        return self.track_by_index(self.current_track_idx)

    def take_row_after(self) -> Optional[int]:
        """The row the take being recorded is shown after (MIX, or a
        track's index), None if none is"""
        if self.take_row is None or not self.project:
            return None
        after = self.take_after(self.take_row)
        if after is None:
            after = len(self.project.tracks) - 1 if self.project.tracks else self.MIX
        return self.shown_index(after)

    def describe_track(self, track: Track) -> str:
        """How a track is named on the status line: Mix, Track 3: Bass"""
        if track.is_mix:
            return track.name
        number = self.project.track_number(track)
        if number is None:
            # (a piece, a folded bus's track: the number of the row it is on)
            bus = self.track_by_index(self.shown_index(self.index_of_track(track)))
            return f"{track.name}, of Track {self.project.track_number(bus)}"
        return f"Track {number}: {track.name}"

    def select_track(self, index: int):
        """Make a track current (MIX, then the tracks); a solo
        moves along with the selection, from track to track"""
        if not self.project:
            return
        self.on_take_row = False
        rows = len(self.project.tracks) + 1
        self.current_track_idx = (index - self.MIX) % rows + self.MIX
        track = self._get_current_track()
        soloed = any(t.solo for t in self.project.tracks)
        # (not to a bus the mix track feeds: not in the mix, never soloed)
        # (nor while recording: what is played along with stays)
        if soloed and not track.is_mix and not track.solo and not self.project.mix_fed(track) \
                and self.controller.recording is None:
            self.controller.solo_track(track, True)
        state = " (muted)" if track.mute and not track.solo else ""
        if self.controller.file_missing(track):
            state = " (its file is missing: silent)"
        if track.is_monitor:
            # (on or off, and how to change it: a monitor track's state)
            states = ["enabled" if track.monitor else "disabled"]
            states += ["muted"] if track.mute and not track.solo else []
            states += ["soloed: nothing heard"] if track.solo and not track.monitor else []
            state = f" ({', '.join(states)}, Shift+M to toggle)"
        self.status_message = f"{self.describe_track(track)}{state}"

    def next_shown(self, index: int) -> Optional[int]:
        """The first track the tracks view shows from an index on (the
        pieces of a track, a folded bus's sources passed), None if none"""
        return next((i for i, t in enumerate(self.project.tracks)
                     if i >= index and self.project.folded_into(t) is None), None)

    def step_track(self, delta: int):
        """Up or Down in the tracks view: stops at the mix and at the last
        track"""
        # (the row of a take being recorded, between two others)
        after = self.take_row_after()
        if after is not None:
            below = self.next_shown(after + 1)
            if self.on_take_row:
                if delta < 0:
                    self.select_track(after)
                elif below is not None:
                    self.select_track(below)
                else:
                    self.notice("Already at bottom")
                return
            if (delta > 0 and self.current_track_idx == after) or \
                    (delta < 0 and self.current_track_idx == below):
                self.select_take_row()
                return
        index = self.current_track_idx + delta
        # (the tracks a folded bus gathers are on its screen, not here)
        while 0 <= index < len(self.project.tracks) and \
                self.project.folded_into(self.project.tracks[index]) is not None:
            index += delta
        if not self.MIX <= index < len(self.project.tracks):
            self.notice("Already at top" if delta < 0 else "Already at bottom")
            return
        self.select_track(index)

    def select_take_row(self):
        """The selection on the row of the take being recorded (the track
        recorded from stays current underneath: see finish_take)"""
        if self.take_row is None:
            return
        self.on_take_row = True
        self.status_message = f"{self.take_row['name']}: recording"

    def _get_header_text(self, columns: Optional[int] = None) -> str:
        """The header; on columns, the project's name then the marker's
        shortened as needed: what follows them ([MODIFIED], the new
        errors) must stay in sight"""
        project_name = self.project.name if self.project else "No Project"
        dirty = " [MODIFIED]" if self.project and self.project.dirty else ""
        if self.controller.recording is not None:
            state = "RECORDING"
        elif self.controller.exporting:
            state = "EXPORTING"
        else:
            repeat = self.controller.repeating
            backward = " BACKWARD" if self.controller.is_reversing else ""
            state = (f"REPEATING{backward} {repeat[1] - repeat[0]:g} s" if repeat
                     else "PLAYING BACKWARD" if self.controller.is_reversing
                     else "PLAYING" if self.controller.is_playing else "STOPPED")
        pos = format_time(self.controller.current_position)
        speed = f" {speed_text(self.speed)}" if self.speed != 1.0 else ""
        marker = self.current_marker()
        name = marker.name if marker else ""
        new = get_logger().new_text()
        unread = f" [{new}]" if new else ""

        def text():
            where = f" - marker {marker.number} {name}" if marker else ""
            return f" {state}{speed} {pos}{where} - {project_name}{dirty}{unread}"

        if columns is not None:
            from .screen import fit
            over = text_width(text()) - columns
            if over > 0:
                project_name = fit(project_name, max(12, text_width(project_name) - over))
                over = text_width(text()) - columns
            if over > 0:
                name = fit(name, max(8, text_width(name) - over))
        return text()

    # ------------------------------------------------------------------
    # Recording (docs/technical/RECORDING_DESIGN.md)
    # ------------------------------------------------------------------

    def _take_path(self, name: str) -> Path:
        """A new take's file: takes/<name>-<n>.flac beside the project (a
        number no take has, WAV ones from before too)"""
        import re
        base = self.project.filepath.parent if self.project and self.project.filepath \
            else Path.cwd()
        stem = re.sub(r'[^\w.-]+', '-', name).strip('-') or "take"
        n = 1
        while any((base / "takes" / f"{stem}-{n}{ext}").exists() for ext in (".flac", ".wav")):
            n += 1
        return base / "takes" / f"{stem}-{n}.flac"

    def _recorded_from(self, track: Track) -> Track:
        """The track a take or a monitor track is made from: from a piece,
        the track it is a piece of (its effects are that one's)"""
        bus = self.project.folded_into(track)
        return bus if bus is not None and bus.pieced else track

    def record_toggle(self, ended: bool = False):
        """Shift+R: record a take from the position, playing along, for a
        new track (after the current one, as it is: see take_track; on the
        Mix row, at the end); again (or Space): stop, the take placed where
        it was played.  `ended`: the playback ended it."""
        from . import punch
        ctl = self.controller
        if ended and ctl.take_ended is None:
            return      # (said late: of a take stopped since, another may be under way)
        if ctl.recording is not None:
            if not ended:
                ctl.pause()
            try:
                take = ctl.stop_recording()
            except RuntimeError as e:
                self.take_row, self.on_take_row = None, False
                self.recovery.take(None)
                if self.punch is not None:
                    punch.leave(self)
                self.status_message = f"Recording failed: {e}"
                return
            if self.punch is not None:
                punch.finish(self, take)
            else:
                self.finish_take(take)
            return
        if ended:
            return
        refusal = self.take_refusal("Shift+R")
        if refusal:
            self.notice(refusal)
            return
        self.ensure_project()
        track = self._get_current_track()
        target = None if track is None or track.is_mix else self._recorded_from(track)
        # (a track made of pieces records as a track: its take beside it,
        # for :comp)
        if target is not None and target.is_bus and not target.pieced:
            self.notice(f"{target.name} is a bus: record on a track, or on the master mix for a new one")
            return
        if target is not None and target.is_monitor and not target.monitor:
            # (its input: taken first)
            self.switch_monitor(target, True)
            if not target.monitor:
                return
        changed = self._play_plainly()
        if self.speed != 1.0:
            return              # (said why: the take would hold nothing)
        if self.start_take(target, changed):
            self.status_message = (f"Recording {self.take_row['name']} from "
                                   f"{format_time(ctl.current_position)}: Shift+R or Space stops"
                                   + self._take_note)

    def take_refusal(self, key: str) -> Optional[str]:
        """Why a take cannot start now, None if it can"""
        from .control import busy_mode
        if busy_mode(self) is not None:
            # (its keys would wait for the end of the take)
            return f"Finish this first (Enter or ESC), then {key}"
        if self.measuring:
            # (its noise would be recorded, the input taken from it)
            return f"Measuring: a moment, then {key}"
        return None

    def start_take(self, target: Optional[Track], changed: list) -> bool:
        """Record a take of a track (None: a new one) from the position;
        changed: what _play_plainly left.  False (said why) if it cannot."""
        ctl = self.controller
        plan = self.take_plan(target)
        path = self._take_path(plan["name"])
        self._take_note = f" ({', '.join(changed)})" if changed else ""
        try:
            ctl.start_recording(str(path), target)
        except (RuntimeError, OSError) as e:
            try:
                ctl.let_input_go()
            except RuntimeError:
                pass
            self.status_message = f"Cannot record: {e}"
            return False
        self.take_row = plan
        with self._take_lock:
            self._take_noted = False
            self._take_noted_at = None
        self._lost = 0
        self.input_meter.update(None, None)
        # (the selection on its row: a braille display shows it)
        self.on_take_row = True
        return True

    def _play_plainly(self) -> list:
        """Before a take: playing backward, at another speed or repeating
        is left (stopped where it is: the take plays on from there), as
        what is recorded is placed only while playing forward at normal
        speed, and a repeat starting over would end it.  What changed."""
        from .modes.top import _set_speed
        ctl = self.controller
        state = ctl._state()
        backward = state is not None and state.reverse
        repeating = bool(ctl.repeating)
        changed = []
        if backward or repeating or self.speed != 1.0:
            ctl.pause()
        if repeating:
            changed.append("repeat off")
        if backward:
            ctl.set_forward()
            changed.append("playing forward")
        if self.speed != 1.0:
            _set_speed(self, 1.0)
            changed.append("speed back to 1x")
        return changed

    def monitor_toggle(self):
        """Shift+M: on a monitor track, turn it on or off; elsewhere, a new
        monitor track from the track selected (its effects and output, as
        a take gets them: see take_track; on the Mix row, the built-in
        effects only), after it, on: the input chosen heard through it"""
        from .engine import default_node
        ctl = self.controller
        if ctl.recording is not None:
            self.notice("Recording: stop it first")
            return
        project = self.ensure_project()
        track = self._get_current_track()
        if track is not None and track.is_monitor:
            self.switch_monitor(track)
            return
        source = None if track is None or track.is_mix else self._recorded_from(track)
        if source is not None and source.is_bus and not source.pieced:
            self.notice(f"{source.name} is a bus: monitor from a track, or the master mix")
            return
        # ("none": no device, the synthetic input of the tests)
        node = ctl.input if ctl.input not in (None, "", "default") else default_node("input")
        if not node:
            self.notice("No input to monitor: choose one in the Devices view")
            return
        plan = self.take_plan(source)
        name = "Monitor" if plan["stem"] == "Take " else plan["stem"][:-len(" take ")] + " monitor"
        new, note = self.take_track(dict(plan, name=name), None, source)
        new.input = node
        new.monitor = False
        if ctl.engine is None or ctl.engine.sample_rate != project.sample_rate:
            ctl.load_project(project)
        try:
            ctl.set_monitor(new, True)
        except RuntimeError as e:
            project.remove_track(new)
            ctl._load_tracks()
            self.status_message = f"Cannot monitor: {e}"
            return
        self.select_track(self.shown_index(project.tracks.index(new)))
        self._follow_screen()
        self.status_message = self.monitor_text(new) + note

    def panic(self):
        """Ctrl+Space, anywhere: everything stops at once (a howl, a
        sound too loud): a take ended (kept), the playback stopped (a
        repeat with it), every monitor track off, as Shift+M does (its mute
        left as it was); and back to plain listening: the probe off,
        playing forward, at normal speed (Ctrl+Up: the speed it had).
        The status line says what was on and stopped, or that nothing
        was."""
        from .modes.top import _set_speed, speed_text
        ctl = self.controller
        state = ctl._state()
        playing = ctl.is_playing
        backward = state is not None and state.reverse
        stopped, after = [], []
        if ctl.recording is not None:
            self.record_toggle()
            stopped.append("recording (the take kept)")
        if ctl.repeating:
            stopped.append("the repeat")
        if playing:
            stopped.append("backward playback" if backward else "playback")
        ctl.pause()
        for mode in self.mode_manager.mode_stack:
            if getattr(mode, 'listening', None) is not None:
                mode.listening.stopped()
        on = [t for t in self.project.monitor_tracks if t.monitor] if self.project else []
        if on:
            from .modes.takes import TakesMode
            choosing = next((m for m in self.mode_manager.mode_stack
                             if isinstance(m, TakesMode)), None)
            # (a take just ended: a step of its own, before this one)
            if choosing is None:
                self.history.note(self.project)
            for track in on:
                ctl.set_monitor(track, False)
            self.project.dirty = True
            if choosing is not None:
                choosing.monitors_off(on)
            stopped.append("monitoring of " + ", ".join(t.name for t in on)
                           + " (Ctrl+Z: back on)")
            # (a monitor track off gives nothing: soloed, nothing is heard)
            after += [f"{t.name} still soloed, nothing heard (s: solo off)"
                      for t in on if t.solo]
        if self.probing:
            self.probing = False
            ctl.set_probe(None)
            stopped.append("the probe")
        if backward:
            ctl.set_forward()
            after.append("Space plays forward")
        if self.speed != 1.0:
            was = self.speed
            _set_speed(self, 1.0)
            if self.speed == 1.0:
                after.append(f"speed back to 1x (Ctrl+Up: {speed_text(was)} again)")
        if not stopped and not after:
            self.alert("Nothing to stop")
            return
        self.alert("; ".join(([f"Stopped: {', '.join(stopped)}"] if stopped else []) + after))

    def switch_monitor(self, track: Track, on: Optional[bool] = None):
        """Turn a monitor track on or off (None: the other way), said"""
        if self.controller.recording is not None:
            self.notice("Recording: stop it first")
            return
        try:
            self.controller.set_monitor(track, not track.monitor if on is None else on)
        except RuntimeError as e:
            self.status_message = f"Cannot monitor: {e}"
            return
        self.project.dirty = True
        self.status_message = self.monitor_text(track)

    def monitor_text(self, track: Track) -> str:
        """A monitor track's state, for the status line"""
        from .devices import device_label
        what = device_label(track.input) if track.input else "the default input"
        if not track.monitor:
            # (soloed, it is heard alone, and gives nothing)
            return f"{track.name}: monitoring off" + (", soloed: nothing heard" if track.solo else "")
        late = self.controller.monitor_latency()
        return (f"{track.name}: monitoring {what}"
                + (f", heard {1000 * late:.0f} ms late" if late is not None else "")
                + (" (muted: m)" if track.mute else "") + ", Shift+M turns it off"
                + self.monitor_note(self.controller.is_reversing))

    def _note_take(self):
        """The take being recorded, for the recovery file, once its start
        is known, and again as it moves (the clocks settling: see
        docs/technical/RECORDING_DESIGN.md), once a second at most (from
        the ticker thread)"""
        import time
        ctl = self.controller
        with self._take_lock:
            if self._take_noted or ctl.recording is None or ctl.engine is None:
                return
            try:
                start = ctl.engine.take_start()
            except (RuntimeError, AttributeError):
                return
            plan = self.take_row
            if start is None or plan is None:
                return
            if self._take_noted_at is not None:
                before, when = self._take_noted_at
                if abs(start - before) < 0.001 or time.monotonic() - when < 1.0:
                    return
            self._take_noted_at = (start, time.monotonic())
            source = plan.get("source")
            # (relative to the project's directory, as its files are: found
            # again if the directory moves)
            file = Path(ctl.recording["path"]).absolute()
            if self.project is not None and self.project.filepath:
                file = Path(os.path.relpath(file, Path(self.project.filepath).absolute().parent))
            self.recovery.take({"file": str(file), "start": start,
                                "name": plan["name"], "stem": plan["stem"],
                                "source": source.track_id if source is not None else None})

    # ------------------------------------------------------------------
    # Recovering what a crash lost (recovery.py)
    # ------------------------------------------------------------------

    def offer_recovery(self, project_file: Optional[Path]) -> bool:
        """A project just opened (project_file: its file; None: a new
        project never saved, at start): if a MixLab that ended without
        saving left a recovery file for it, ask what to do with it.
        Whether one was found."""
        from . import recovery
        self.recovery_offered = False
        ours = self.recovery.ours()
        if project_file is not None:
            if not Path(project_file).absolute().parent.is_dir():
                return False            # (a new project's: nothing there yet)
            path = recovery.recovery_path(project_file)
            data = recovery.read(path)
            if data is None or path in ours:
                return False
            if data.get("pid") != os.getpid() and recovery.running(data.get("pid")):
                self.status_message = (f"Another MixLab (pid {data['pid']}) has this project "
                                       "open, so its unsaved changes are left alone")
                return False
        else:
            found = recovery.untitled_left(ours)
            if not found:
                return False
            path, data = found[0]
        newer = ""
        try:
            if project_file is not None and Path(project_file).exists() \
                    and Path(project_file).stat().st_mtime > float(data.get("time", 0)):
                newer = " The project file was saved after these changes."
        except (OSError, ValueError, TypeError):
            pass
        take = data.get("take")
        what = "unsaved changes" + (" and a take being recorded" if take else "")
        items = [("Recover them (Ctrl+Z goes back to the file as saved)", "recover"),
                 ("Leave them for later (your new changes are not protected until you "
                  "recover or discard these)", "keep"),
                 ("Discard them (the recovery file is deleted)", "discard")]

        def chosen(choice):
            self.mode_manager.pop_mode()
            if choice == "recover":
                self.recover(path, data)
            elif choice == "discard":
                try:
                    path.unlink()
                except OSError:
                    pass
                self.status_message = "Unsaved changes discarded"
            else:
                self.status_message = (f"Unsaved changes left for later in {path}. Until you "
                                       "recover or discard them, your new changes are not "
                                       "protected.")

        from .widgets.selector import GenericSelector
        self.mode_manager.push_mode(GenericSelector(
            interface=self,
            title=(f"MixLab stopped unexpectedly: {what} from {data.get('written', '?')}."
                   f"{newer} Recover them?"),
            get_items=lambda text: items, on_select=chosen,
            on_cancel=lambda: chosen("keep"), prompt="Selection filter: ", selected="recover"))
        self.recovery_question = (f"MixLab stopped unexpectedly: {what} found "
                                  "(Enter: recover)")
        self.status_message = self.recovery_question
        self.recovery_offered = True
        return True

    def recover(self, path: Path, data: dict) -> bool:
        """Recover what a recovery file holds: the project's unsaved
        changes, one step (undo: the file as saved), then the take being
        recorded, as a new track where it was played (read up to its last
        whole frame).  The recovery file is this session's from then on."""
        from .history import Step, YOU, restore
        project = self.ensure_project()
        before = self.history.current
        # (a monitor track it turns on: muted, as when opening a project)
        on = [t for t in data["project"].get("tracks", [])
              if t.get("input") and t.get("monitor") == "on"]
        ids = [t.get("track_id") for t in on]
        mutes = [(t, t.mute) for t in project.monitor_tracks if t.track_id in ids]
        for entry in on:
            entry["mute"] = True
        for track, _ in mutes:
            track.mute = True
        self.controller.note_missing([t.get("file") for t in data["project"].get("tracks", [])])
        try:
            restore(self, data["project"])
        except ValueError as e:
            for track, mute in mutes:
                track.mute = mute
            self.status_message = f"Cannot recover the unsaved changes: {e}"
            return False
        self.history._append(Step(YOU, before, self.history.current,
                                  "Recovered unsaved changes"))
        self.recovery.adopt(path)
        from .logger import get_logger
        from . import recovery
        logger = get_logger()
        logger.info(f"Recovered the unsaved changes of {project.name} from {path} "
                    f"(written {data.get('written', '?')} by MixLab pid {data.get('pid', '?')})")
        text = "Recovered the unsaved changes" + self.missing_note()
        take = data.get("take")
        if isinstance(take, dict) and take.get("file"):
            take = dict(take)
            if not Path(take["file"]).is_absolute() and project.filepath:
                take["file"] = str(Path(project.filepath).absolute().parent / take["file"])
            if not Path(take["file"]).exists():
                text += f"; the take's file {take['file']} is gone"
                logger.warning(f"Take {take.get('name', '')} under way at the crash: its file "
                               f"{take['file']} is gone")
            else:
                source = next((t for t in project.tracks if t.track_id == take.get("source")), None)
                self.take_row = {"name": take.get("name", "Take 1"),
                                 "stem": take.get("stem", "Take "), "source": source}
                self.on_take_row = True
                self.finish_take({"path": take["file"], "start": float(take.get("start", 0.0)),
                                  "frames": 0, "pauses": []})
                text += (f" and the take {take.get('name', '')}, up to where it was cut off "
                         "(details in :log)")
                note = (f"Recovered take {take.get('name', '')}: {take['file']}, placed at "
                        f"{format_time(float(take.get('start', 0.0)))}")
                if recovery.flac_without_length(take["file"]):
                    # (left as it is: no writing to a file system that may
                    # have suffered; fixing it is for other tools)
                    note += (". Cut short by the crash, its FLAC header gives no length: "
                             "MixLab reads it up to its last whole frame and leaves it as "
                             "it is; programs using libsndfile may not read it. To make a "
                             "whole file of it with another tool: ffmpeg -i "
                             f"'{take['file']}' -c:a flac <new file>.flac")
                logger.info(note)
        self.history.note(project)
        project.dirty = True
        self.status_message = text + " (Ctrl+Z undoes it)" + "".join(
            f"; {t.name} on, muted" for t in project.monitor_tracks if t.monitor)
        return True

    SAID_FOR = 2.0      # seconds a message stays before the recording's progress

    def _recording_status(self):
        """While recording: the time recorded, the input's peak (quietly:
        the cursor stays), a clip said once"""
        levels = self.controller.input_levels()
        if not levels or not self.project:
            return
        left, right, clips, lost, recorded = levels
        # (not before: until then it may start over elsewhere, see
        # SETTLING in mixengine's record.rs)
        if recorded >= self.project.sample_rate / 2:
            self._note_take()
        import math
        peak = max(left, right)
        self.input_meter.update(0, peak)
        db = f"{20 * math.log10(peak):.1f} dBFS" if peak > 0 else "silence"
        text = f"Recording: {recorded / self.project.sample_rate:.0f} s, input {db}"
        if clips:
            text += f", {clips} frames clipped"
        if lost:
            text += f", {lost} frames lost (disk too slow)"
        if recorded < 5 * self.project.sample_rate:
            text += self._take_note
        # (what a key just said is left there a moment, to be read)
        said = (self._status_text, self._status_seq)
        if said[0] != self._progress and said != self._said:
            self._said, self._said_at = said, time.monotonic()
        if said[0] != self._progress and time.monotonic() - self._said_at < self.SAID_FOR:
            text = None
        # (None: the take ended meanwhile, its losses said: a late look
        # at the levels says nothing again)
        seen = self._lost
        if seen is not None:
            self._lost = lost
            self._lost_log.note(max(0, lost - seen))
        if text is not None:
            self._progress = text
            self.quiet_status(text)

    def measure_latency(self, output: Optional[str] = None, progress=None, done=None):
        """With an output looped back into the input (a cable, an earbud by
        its microphone): play noise there while recording it, find it in
        what came back, and keep the offset for that input (see
        input_offsets).  output: the PipeWire node to play to (None: the
        master mix's device).  For a screen showing it on a line of its
        own (the cursor left there: the status line updated quietly):
        progress(text) as it goes, done(offset or None, text) at the end
        (the screen saying it); both in the UI's thread.  The thread
        measuring, None if it could not start."""
        import threading
        ctl = self.controller
        if ctl.recording is not None:
            self.notice("Recording: stop it first")
            return None
        if self.measuring:
            self.notice("Measuring: a moment")
            return None
        from .engine import SILENT
        try:
            target = ctl.master_target() if output is None else output
        except RuntimeError as e:
            self.notice(f"Cannot measure: {e}")
            return None
        if target in (None, SILENT):
            self.notice("The master mix is silent: choose its device first (:output)")
            return None
        ctl.pause()
        text = "Measuring: noise through the loopback until it holds steady..."
        if done is None:
            self.status_message = text
        else:
            self.quiet_status(text)

        def going(n, shift, rate):
            from . import engine
            said = engine.progress_text(n, shift, rate)
            self.quiet_status("Measuring, " + said)
            if progress is not None:
                progress(said)
            self.refresh()

        def retake():
            """(on the interface's thread) The input taken again, with the
            offset measured: at once for a monitor track on, at the next
            take otherwise (a take under way keeps it)"""
            if ctl.engine is None or ctl.recording is not None:
                return
            ctl._input_taken = None
            ctl.engine.stop_input()
            if ctl.monitoring() is not None:
                try:
                    ctl._take_input()
                except RuntimeError as e:
                    from .logger import get_logger
                    get_logger().error(f"Monitoring after the measurement: {e}")

        def run():
            from . import engine
            from .engine import default_node, measure_input_offset, save_input_offset
            # (by the device: the default one may be another later)
            name = ctl.input or default_node("input") or "default"
            played = target or default_node("output")
            rate = self.project.sample_rate if self.project else 48000
            try:
                # (at the project's rate: the offset is in its frames, kept
                # for projects at any rate)
                offset = measure_input_offset(
                    target, ctl.input, rate,
                    progress=lambda n, shift: self.call_from_thread(
                        lambda: going(n, shift, rate)))
            except Exception as e:      # (said; else measuring for good)
                offset, text = None, f"Cannot measure: {str(e) or type(e).__name__}"
            else:
                if offset is None:
                    from .devices import device_label
                    text = "Nothing matched: " + engine.not_found_text(
                        engine.last_heard_db, "looped back into it", engine.last_drifting,
                        device_label(played) if played else "the output")
                else:
                    save_input_offset(name, offset, played, rate)
                    self.call_from_thread(retake)
                    text = (f"Input latency measured: takes move by {offset} frames "
                            f"({1000 * offset / rate:.1f} ms), kept for {name}")

            def ended():
                self.measuring = False
                if done is not None:
                    done(offset, text)
                else:
                    self.status_message = text
            self.call_from_thread(ended)

        self.measuring = True
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def _take_name(self, stem: str) -> str:
        """"<stem><n>": n one more than the takes named so already ("Take 1",
        "Bass take 2")"""
        taken = [t.name[len(stem):] for t in self.project.tracks if t.name.startswith(stem)]
        return f"{stem}{max([int(x) for x in taken if x.isdigit()] + [0]) + 1}"

    def take_plan(self, source: Optional[Track]) -> dict:
        """Where a take of `source` goes, decided as it starts: {"name",
        "source", "stem"}: "<name> take <n>" (a take of a take: the same
        series, "Bass take 2" after "Bass take 1"; "Take <n>" from the Mix
        row), after the source or the last of its series (take_after)"""
        import re
        name = source.name if source is not None else ""
        if source is not None and source.is_monitor:
            # (a monitor track: its takes go right before it, "<name>
            # take <n>" from "<name> monitor", "Take <n>" from "Monitor")
            name = re.sub(r"(^| )monitor$", "", name, flags=re.IGNORECASE)
        if not name or re.fullmatch(r"Take \d+", name):
            stem = "Take "
        else:
            stem = re.sub(r" take \d+$", "", name) + " take "
        return {"name": self._take_name(stem), "source": source, "stem": stem}

    def take_after(self, plan: dict) -> Optional[int]:
        """The index of the track a take goes after (None: at the end):
        its source's, or the last of its series'"""
        import re
        tracks = self.project.tracks
        source = plan["source"]
        if source is None or source not in tracks:
            return None
        if source.is_monitor:
            return tracks.index(source) - 1
        return max([tracks.index(source)]
                   + [i for i, t in enumerate(tracks)
                      if re.fullmatch(re.escape(plan["stem"]) + r"\d+", t.name)])

    def take_track(self, plan: dict, file: str, template: Optional[Track],
                   fades: bool = False) -> tuple:
        """The new track for a take (see take_plan), its effects (copies)
        with all their values (base, automations, stretch and scene values:
        links.copy_values) and its output from `template`, the track
        selected as it ends (None, the Mix row: the built-in effects only;
        a device or a stem: one source each, so the master mix, said).
        Its fades are left out, unless told otherwise: at its own times,
        they would silence a take made elsewhere.
        The template is left as it is.  (the track, a note)"""
        from .fades import is_fade
        from . import links
        from .project import Effect
        from .envelope_sends import own_twins
        from .services import rebuild_parameter_envelope
        project = self.project
        track = Track(plan["name"], file)
        note = ""
        if template is not None:
            effects = [e for e in template.effects if fades or not is_fade(e.effect_id)]
            track.effects = [Effect.from_dict(e.to_dict()) for e in effects]
            for src, new in zip(effects, track.effects):
                new.enabled = src.enabled
                new.moves, new.not_moved = src.moves, list(src.not_moved)
                if src.on_parameter is not None:
                    new.ensure_on()     # (not in to_dict when simply on)
                for p in src.parameters:
                    q = new.get_parameter(p.name)
                    if q is not None:
                        links.copy_values(project, links.LinkMember(template, src, p),
                                          links.LinkMember(track, new, q))
                        rebuild_parameter_envelope(q, project)
            own_twins(effects, track.effects)
            # (from a piece: where its track goes, not among its pieces)
            bus = project.folded_into(template)
            goes = bus if bus is not None and bus.pieced else template
            if goes.output_device is not None or goes.output_stem:
                note = f" (to the master mix: {project.output_text(goes)} takes one source)"
            elif goes.output_nowhere:
                track.output_nowhere = True
            else:
                track.output_id = goes.output_id
        track.ensure_builtin_effects()
        after = self.take_after(plan)
        project.add_track(track)
        if after is not None:
            project.tracks.remove(track)
            project.tracks.insert(after + 1, track)
        return track, note

    def end_take(self) -> tuple:
        """A take is no longer under way: (its plan, whether the selection
        was on its row)"""
        with self._take_lock:
            # (the ticker notes no take from now on: this one ended)
            self._take_noted = True
        # (its frames lost summed so far: said now)
        self._lost_log.flush()
        self._lost = None
        plan, self.take_row = self.take_row, None
        on_row, self.on_take_row = self.on_take_row, False
        return plan, on_row

    def finish_take(self, take: Optional[dict]):
        """A take recorded: a new track where take_plan put it, placed where
        it was played, its effects from the track selected now
        (take_track)"""
        from .modes.track import project_relative
        plan, on_row = self.end_take()
        if not take:
            self.recovery.take(None)
            self.status_message = "Nothing recorded: the input gave nothing while playing"
            return
        project = self.project
        self._take_noted = True
        file = project_relative(project, str(take["path"]))
        start, seconds = take["start"], take["frames"] / project.sample_rate
        new = new_take(file, start)
        if plan is None:
            plan = self.take_plan(take["track"])
        # (the selection still on the take's row: as the track recorded from;
        # from a monitor track: as it, what was heard)
        monitor = plan["source"] if plan["source"] is not None and plan["source"].is_monitor \
            and plan["source"] in project.tracks else None
        selected = plan["source"] if on_row or monitor else self._get_current_track()
        if selected is not None and selected not in project.all_tracks():
            selected = None
        template = None if selected is None or selected.is_mix else self._recorded_from(selected)
        track, note = self.take_track(plan, file, template)
        track.offset = start
        track.takes = [new]
        project.dirty = True
        self.controller.add_track(track)
        # (a step now, the take in the project: no longer under way for
        # the recovery file)
        self.history.note(project)
        self.recovery.take(None)
        # (from a monitor track: it right under the take, selected, on)
        self.select_track(self.shown_index(project.tracks.index(monitor if monitor else track)))
        self._follow_screen()
        what = f"{track.name}{note}"
        self.status_message = (f"{what}: "
                               f"{format_time(max(start, 0.0))} to {format_time(start + seconds)} "
                               f"({seconds:.1f} s)")
        self.say_take_troubles(take, what, start + seconds)

    def say_take_troubles(self, take: dict, what: str, end: float):
        """What went wrong during a take, logged and said, if anything did;
        end: where it was recorded to"""
        # Dropouts it went on through (see record.rs, Take.pauses)
        pauses = take.get("pauses") or []
        if pauses:
            from .logger import get_logger
            for at, length in pauses:
                get_logger().warning(
                    f"{what}: the sound was interrupted at {format_time(at)} for {length:.3f} s "
                    "(the computer could not keep up: a dropout); the take goes on from "
                    f"there, {length:.3f} s of input missing")
            where = ", ".join(f"{format_time(at)} ({length:.3f} s)" for at, length in pauses)
            self.status_message = (f"{what}, with {len(pauses)} dropout"
                                   f"{'s' if len(pauses) > 1 else ''} at {where}: "
                                   "some of the input is missing there (:log)")
        # Writing failed (the disk full...): the take ends there
        error = take.get("error")
        if error:
            from .logger import get_logger
            at = format_time(end)
            get_logger().error(f"{what}: recording stopped at {at}, the take could not be "
                               f"written further: {error}")
            self.status_message = (f"{what} stops at {at}: it could not be written further "
                                   f"({error}). What was recorded before that is kept.")

    def meter(self, track: Track) -> VUMeter:
        """A track's meter"""
        meter = self.meters.get(track)
        if meter is None:
            meter = self.meters[track] = VUMeter()
        return meter

    def _on_engine_tick(self):
        """While playing (from the engine's ticker thread): meters, redraw"""
        if self.controller.recording is not None:
            self._recording_status()
        elif self.controller.monitoring() is not None:
            levels = self.controller.input_levels()
            self.input_meter.update(0, max(levels[0], levels[1]) if levels else None)
        if self.controller.is_playing or self.controller.monitoring() is not None:
            self.mix_meter = self.controller.mix_meter()
            for track, peak in self.controller.peaks().items():
                self.meter(track).update(0, peak)
        else:
            for meter in self.meters.values():
                meter.update(None, None)
        self.refresh()

    def _on_engine_event(self, kind: str):
        """The engine stopped or turned by itself (from its ticker thread)"""
        from . import engine
        if kind == engine.ENDED:
            self.status_message = "End of project reached"
        elif kind == engine.EXHAUSTED:
            position = self.controller.current_position
            # (its first moments, faded in, are not kept to be played back)
            self.status_message = ("Start reached" if position <= 0.1 else
                                   f"Stopped at {format_time(position)}: nothing played "
                                   "before it (Space plays forward)")
        elif kind == engine.FORWARD:
            self.status_message = "The mix changed: playing forward"
        elif kind == engine.NO_OUTPUT:
            self.status_message = "Stopped: PipeWire closed the output (Space tries again)"
        elif kind == engine.TAKE_ENDED:
            # (the playback stopped or jumped: the take ends there)
            self.call_from_thread(lambda: self.record_toggle(ended=True))

    @property
    def status_message(self) -> str:
        return self._status_text

    @status_message.setter
    def status_message(self, text: str):
        """Any update of the status line, from any thread: the cursor goes
        there at the next redraw (see _follow_cursor)"""
        self._status_text = text
        self._status_seq += 1

    def row_status(self, text: str):
        """A status update about the selected row, for a change the row
        shows itself (a track's volume, pan, mute or solo in the tracks
        view): the cursor stays on the row, already showing it.  Elsewhere
        (another screen) it is an ordinary status update."""
        from .modes.track import TracksView
        if not isinstance(self.mode_manager.get_current_mode(), TracksView):
            self.status_message = text
            return
        self.quiet_status(text)

    def quiet_status(self, text: str):
        """A status update that leaves the cursor where it is: for keys
        pressed in a row whose result is known already (seeking: the time
        is spoken)"""
        self._status_text = text
        # (not counted as a new status: _follow_cursor keeps the selection)
        self._seen_seq = self._status_seq

    def alert(self, text: str):
        """Say something on the status line that must be read, the cursor
        going there even as the screen changes (see run: at start)"""
        self.status_message = text
        self._status_forced = True

    def notice(self, text: str):
        """Say on the status line why a key did nothing ("No marker on key
        1").  Said again while the cursor is on it ("Already at top", Up
        pressed once more), it is not news: the cursor goes back to the
        selection."""
        if text == self._status_text and self._cursor_on_status:
            self.quiet_status(text)
        else:
            self.status_message = text

    def _view(self):
        """The current screen's view (screen.py), and the screen"""
        from .screen import View
        mode = self.mode_manager.get_current_mode()
        return (mode.view() if mode is not None else View([])), mode

    def _render(self):
        """Before each redraw: the screen's rows and the cursor's (row,
        column), placed by _follow_cursor.

        Never raises: this runs before every redraw, and an exception here
        would stop every redraw (and every key) from then on.  On one, the
        header and the status line are shown, the error logged."""
        try:
            return self._follow_cursor()
        except Exception as e:
            # (once each: it would come again at every redraw)
            text = f"Drawing the screen: {type(e).__name__}: {e}"
            if text not in self._warned:
                self._warned.add(text)
                from .logger import get_logger
                get_logger().error(text)
            columns, rows = self._size()
            said = self._status_rows(text, columns, rows)
            return [[] for _ in range(rows - len(said))] + said, (rows - len(said), 0)

    def _follow_cursor(self):
        """The cursor goes where something changed.  The selection moved
        (another screen, another row): there.  Else the status line was
        updated (by a key or not): there, at its start, where a braille
        display shows it.  Else a key was pressed: back to the selection.
        Else it stays.  Returns what _draw makes."""
        view, mode = self._view()
        # (the selection: the screen, and where its cursor is)
        selection = (id(mode), view.cursor)
        seq = self._status_seq
        key, self._key_pressed = self._key_pressed, False
        if self._status_forced:
            self._status_forced = False
            self._cursor_on_status = True
        elif selection != self._seen_selection:
            self._cursor_on_status = False
        elif seq != self._seen_seq:
            self._cursor_on_status = True
        elif key:
            self._cursor_on_status = False
        self._seen_selection, self._seen_seq = selection, seq
        return self._draw(view, mode)

    def _size(self):
        """The terminal's (columns, rows)"""
        columns, rows = self.terminal.size()
        return max(1, columns), max(3, rows)

    def _draw(self, view, mode):
        """The screen's rows and the cursor's (row, column): the header
        line, the view's rows (rendered: wrapped, cut, scrolled), the
        status line (several rows for a long message: the view gives
        them).  The cursor on the status line's start
        (_cursor_on_status, or a view without one), else on the view's"""
        from .screen import Scroll, render, _cut
        columns, rows = self._size()
        said = self._status_rows(self._status_with_log(columns), columns, rows)
        status = rows - len(said)       # (its first row)
        scroll = mode.scroll if mode is not None else Scroll()
        body, cursor = render(view, columns, status - 1, scroll)
        header = _cut([('class:header', self._get_header_text(columns))], 0, columns)
        width = text_width("".join(t for _, t in header))
        lines = [header + [('class:header', ' ' * (columns - width))]] + body
        lines += said
        if self._cursor_on_status or cursor is None:
            return lines, (status, 0)
        return lines, (cursor[0] + 1, cursor[1])

    # The rows a long message on the status line may take
    STATUS_ROWS = 3

    def _status_rows(self, text: str, columns: int, rows: int) -> list:
        """The status line's rows, on a terminal of rows: one, or as many
        as a long message needs, up to STATUS_ROWS (the header and a row
        of the screen left); longer still, it loses its middle: its end is
        often what must be read ("Press d again to confirm")"""
        from .screen import _split, fit
        most = max(1, min(self.STATUS_ROWS, rows - 2))
        room = most * columns
        while True:
            said = _split([('class:status', fit(text, room))], columns)[0]
            if len(said) <= most:
                return said
            # (broken between words, it may need more rows than its length)
            room -= 1

    def _status_with_log(self, columns: int) -> str:
        """The status line, followed by the warnings and errors not yet
        read in :log when there is room for them: "(2 new warnings, :log
        to read)" (the header says it in any case)"""
        text = self.status_message
        new = get_logger().new_text()
        if not new:
            return text
        note = f"({new}, :log to read)"
        if text_width(text) + 2 + text_width(note) > columns:
            return text
        return f"{text}  {note}" if text else note

    def set_control(self, on: bool) -> bool:
        """Open or close the remote control socket (see control.py)"""
        from .control import ControlServer
        if self.control is None:
            self.control = ControlServer(self)
        if not on:
            self.control.stop()
            self.status_message = "Remote control off"
            return True
        try:
            path = self.control.start()
        except Exception as e:
            self.status_message = f"Remote control: {e}"
            return False
        self.status_message = f"Remote control on: {path}"
        return True

    def bell(self):
        """The terminal's bell"""
        try:
            self.terminal.bell()
        except OSError:
            pass

    def refresh_display(self):
        """Force a complete screen refresh"""
        self.terminal.refresh(full=True)

    def _capture_stderr(self):
        """Send everything written to fd 2 to the log while the UI runs

        Anything written straight to the terminal (Python warnings, thread
        tracebacks, messages from C libraries or child processes inheriting
        stderr) would corrupt the full screen display.
        Returns the saved fd to restore, or None.
        """
        import os
        import sys
        import threading
        try:
            sys.stderr.flush()
            saved = os.dup(2)
            read_fd, write_fd = os.pipe()
            os.dup2(write_fd, 2)
            os.close(write_fd)
        except OSError:
            return None

        from .logger import get_logger

        def drain():
            logger = get_logger()
            with os.fdopen(read_fd, 'rb') as pipe:
                for line in pipe:
                    text = line.decode('utf-8', errors='replace').rstrip()
                    if text:
                        logger.warning(f"stderr: {text}")

        threading.Thread(target=drain, daemon=True).start()
        return saved

    def _restore_stderr(self, saved):
        import os
        import sys
        if saved is None:
            return
        try:
            sys.stderr.flush()
        except Exception:
            pass
        os.dup2(saved, 2)   # also closes the pipe's write end: drain() ends
        os.close(saved)

    def capture_stderr(self):
        """Send fd 2 to the log from now on (until run() ends): nothing
        written while a project loads lands on the terminal"""
        if self._saved_stderr is None:
            self._saved_stderr = self._capture_stderr()

    def run(self):
        """Start the interactive interface: the cursor on the status line,
        whatever it says ("Loaded: ...", a project file not found, the
        welcome), where a braille display shows it"""
        self._status_forced = True
        self.capture_stderr()
        warn_about_console_keys()
        saved_stderr, self._saved_stderr = self._saved_stderr, None
        try:
            self.terminal.run(self.on_key, self._render, self._on_error)
        finally:
            if self._leaving:
                self.recovery.close()
            if self.control is not None:
                self.control.stop()
            self.controller.disconnect()
            # (the PipeWire monitor, if a devices screen or an output
            # waiting for its device followed it: pw-dump ended with us)
            from .devices import stop_monitoring
            stop_monitoring()
            self._restore_stderr(saved_stderr)

            # Print final status to stdout after display is torn down
            print()  # Blank line for clarity
            if self.project:
                project_name = self.project.name
                print(f"MixLab - {project_name} ({self.project.track_count()} tracks)")

                # Show save status
                if self.project.dirty:
                    print("⚠ Unsaved changes discarded")
                elif self.project_saved_this_session:
                    print("✓ Project saved")
                else:
                    print("✓ Project unchanged")

            print("Goodbye!")
            print()
