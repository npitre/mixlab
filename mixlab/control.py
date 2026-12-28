# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Remote control: a local socket through which another program (an
assistant in a terminal, a script) reads and changes the running
session, alongside the person at the keyboard.

Off by default: --control on the command line, or :control.

The socket is $XDG_RUNTIME_DIR/mixlab/<pid>.sock (else
/tmp/mixlab-<uid>/<pid>.sock), in a directory only its owner can enter,
and only a peer of the same user is served.  One request per
connection: a line of JSON, answered by a line of JSON
({"ok": true, "result": ...} or {"ok": false, "error": ...}).

Every request runs in the UI's event loop, between key presses.  A
request that may change the project (py, command) is refused while the
person is typing or adjusting something (a prompt, a selector, a value
being adjusted).  A change is pushed to the audio engine, shown on the
status line ("Remote: ...") and in :log, and kept in the history
(history.py), with the person's own changes: undo puts the project back as
it was before the last remote change, unless the person changed it since
(forced: their changes are undone too, and stay in the history for
redo).  Nothing is ever saved by a remote request unless it asks to.

Every request is written to a log file per session, in a "logs"
folder beside the project file (see log_path): its time, who sent it,
what it says it does, its code or command, and its outcome.

Requests ("op"):
  state                     where things are (position, view, selection...)
  project                   the project as its file would hold it
  py      code, say         run Python (see _namespace); the value of a
                            final expression is returned
  command name, say         run a ":" command
  play | pause | stop
  panic                     everything stops, as Ctrl+Space: playback,
                            recording, monitoring
  seek    time              seconds
  undo    force             undo the last remote change
  history                   the changes kept for undo (the person's too)
"""

import ast
import contextlib
import io
import json
import os
import socket
import struct
import threading
import time
import traceback
from concurrent.futures import Future, TimeoutError as FutureTimeout
from pathlib import Path

from .history import engine_state, sync_engine
from .logger import get_logger

LOG_EXCERPT = 2000      # characters of a result kept in the log file
TIMEOUT = 60.0          # seconds a request may wait for the UI
MAX_REQUEST = 4 << 20   # bytes
# The requests answered during a take: those that leave it alone, and the
# one that stops everything
WHILE_RECORDING = ('state', 'project', 'history', 'panic')


def socket_dir() -> Path:
    runtime = os.environ.get('XDG_RUNTIME_DIR')
    if runtime and os.path.isdir(runtime):
        return Path(runtime) / 'mixlab'
    return Path(f'/tmp/mixlab-{os.getuid()}')


def busy_mode(interface):
    """The screen the person is in the middle of something in (a
    prompt, a selector, a value being adjusted...), or None"""
    from .widgets.text_input import TextInputMode
    from .widgets.selector import GenericSelector
    from .modes.command import CommandMode
    from .modes.effect import ParamAdjustMode
    from .modes.export import ExportMode
    from .modes.marker import QuickKeyMode
    from .modes.takes import TakesMode
    from .modes.tuning import LoopTuning
    from .widgets.value_adjust import ValueAdjustMode
    # (LoopTuning: a marker's time or a track's offset being tuned;
    # TakesMode: the project changed until Enter or ESC)
    busy = (TextInputMode, GenericSelector, CommandMode, ParamAdjustMode, ExportMode,
            LoopTuning, QuickKeyMode, TakesMode, ValueAdjustMode)
    # (anywhere in the stack: the help or the log over a value being
    # adjusted leaves it being adjusted, Esc there puts it back)
    for mode in reversed(interface.mode_manager.mode_stack):
        if isinstance(mode, busy):
            return mode
    return None


class RemoteError(Exception):
    """A request refused or failed (the message goes back to the client)"""


class ControlServer:
    def __init__(self, interface):
        self.interface = interface
        self.path = None
        self._sock = None
        self._thread = None
        self.namespace = {}      # py: kept from one request to the next
        self.started = time.strftime('%Y%m%d-%H%M%S')   # the log file's
        self._log_lock = threading.Lock()

    # ------------------------------------------------------------------
    # The socket
    # ------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._sock is not None

    def start(self) -> Path:
        if self.running:
            return self.path
        directory = socket_dir()
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = directory.stat()
        if st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise RuntimeError(f"{directory} must be the user's own, mode 0700")
        # (sockets of sessions gone)
        for old in directory.glob('*.sock'):
            pid = old.stem
            if pid.isdigit() and not Path(f'/proc/{pid}').exists():
                with contextlib.suppress(OSError):
                    old.unlink()
        path = directory / f'{os.getpid()}.sock'
        with contextlib.suppress(FileNotFoundError):
            path.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old_umask = os.umask(0o177)
        try:
            sock.bind(str(path))
        finally:
            os.umask(old_umask)
        sock.listen(4)
        self._sock, self.path = sock, path
        self._thread = threading.Thread(target=self._accept_loop, args=(sock,), daemon=True)
        self._thread.start()
        get_logger().info(f"Remote control on {path}")
        with contextlib.suppress(Exception):
            self._write([f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Remote control on ({path})"])
        return path

    def stop(self):
        sock, self._sock = self._sock, None
        if sock is None:
            return
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
        sock.close()
        with contextlib.suppress(OSError):
            self.path.unlink()
        get_logger().info("Remote control off")
        with contextlib.suppress(Exception):
            self._write([f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] Remote control off"])

    def _accept_loop(self, sock):
        while self._sock is sock:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            try:
                creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                        struct.calcsize('3i'))
                _pid, uid, _gid = struct.unpack('3i', creds)
                if uid != os.getuid():
                    return
                conn.settimeout(10)
                data = b''
                while not data.endswith(b'\n'):
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                    if len(data) > MAX_REQUEST:
                        raise RemoteError("Request too large")
                request = None
                request = json.loads(data.decode('utf-8'))
                if not isinstance(request, dict):
                    raise RemoteError("A request is a JSON object")
                reply = {'ok': True, 'result': self._in_ui(request)}
            except RemoteError as e:
                reply = {'ok': False, 'error': str(e)}
            except Exception as e:
                reply = {'ok': False, 'error': f"{type(e).__name__}: {e}"}
            self.record(request, reply)
            conn.settimeout(TIMEOUT)
            with contextlib.suppress(OSError):
                conn.sendall(json.dumps(reply, default=repr).encode('utf-8') + b'\n')

    # ------------------------------------------------------------------
    # The log file
    # ------------------------------------------------------------------

    def log_path(self) -> Path:
        """This session's log file: <project dir>/logs/<project>-control-
        <started>.log (no project file: ~/.local/state/mixlab/logs)"""
        project = self.interface.project
        filepath = project.filepath if project is not None else None
        if filepath:
            directory, stem = Path(filepath).parent / 'logs', Path(filepath).stem
        else:
            state = os.environ.get('XDG_STATE_HOME') or os.path.expanduser('~/.local/state')
            directory, stem = Path(state) / 'mixlab' / 'logs', 'untitled'
        return directory / f'{stem}-control-{self.started}.log'

    def record(self, request, reply):
        """Write a request and its outcome to the log file (never raises)"""
        try:
            self._record(request, reply)
        except Exception as e:
            get_logger().warning(f"Remote control log: {e}")

    def _record(self, request, reply):
        request = request if isinstance(request, dict) else {}
        op = request.get('op', '?')
        who = self._who(request)
        result = reply.get('result')
        if not reply.get('ok'):
            error = reply.get('error', '').strip().replace('\n', '\n    ')
            outcome = f"refused or failed: {error}"
        elif isinstance(result, dict) and 'changed' in result:
            outcome = "changed" if result['changed'] else "unchanged"
        elif op == 'undo':
            outcome = "undone"
        else:
            outcome = "ok"
        head = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {who}: {op}"
        detail = {'command': request.get('name'), 'seek': request.get('time'),
                  'undo': 'force' if request.get('force') else None}.get(op)
        if detail is not None:
            head += f" {detail}"
        if request.get('say'):
            head += f" \"{request['say']}\""
        lines = [f"{head} -> {outcome}"]
        if isinstance(request.get('code'), str):
            lines += ['    | ' + line for line in request['code'].rstrip('\n').split('\n')]
        if reply.get('ok') and op in ('py', 'undo'):
            shown = {k: v for k, v in result.items() if k != 'changed'} \
                if isinstance(result, dict) else result
            if shown not in ({}, None, {'value': None, 'output': ''}):
                text = json.dumps(shown, ensure_ascii=False, default=repr)
                if len(text) > LOG_EXCERPT:
                    text = text[:LOG_EXCERPT] + f"... ({len(text)} characters)"
                lines.append(f"    = {text}")
        self._write(lines)

    def _write(self, lines):
        path = self.log_path()
        with self._log_lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, 'a', encoding='utf-8') as f:
                f.write('\n'.join(lines) + '\n')

    def _in_ui(self, request):
        """Handle a request in the UI's event loop, and wait for it"""
        future = Future()
        # (a request given up on, the client told so, must not run later:
        # a client trying again would make its change twice; one already
        # begun is waited for, not said undone)
        lock = threading.Lock()
        state = {"abandoned": False, "started": False}

        def run():
            with lock:
                if state["abandoned"]:
                    return
                state["started"] = True
            try:
                future.set_result(self.handle(request))
            except BaseException as e:
                future.set_exception(e)

        terminal = self.interface.terminal
        if not terminal.running:
            raise RemoteError("MixLab's interface is not running")
        # (the loop redraws after a call)
        terminal.call_soon(run)
        try:
            return future.result(TIMEOUT)
        except FutureTimeout:
            with lock:
                state["abandoned"] = True
                started = state["started"]
            if started:
                # (under way in the interface: its outcome, when it comes)
                return future.result()
            raise RemoteError("MixLab did not answer in time (busy?): nothing was done")

    # ------------------------------------------------------------------
    # Requests (in the UI's event loop)
    # ------------------------------------------------------------------

    def handle(self, request: dict):
        op = request.get('op')
        handler = getattr(self, f'op_{op}', None) if isinstance(op, str) else None
        if handler is None:
            raise RemoteError(f"Unknown request: {op!r}")
        if self.interface.controller.recording is not None and op not in WHILE_RECORDING:
            # (as the keys: see ModeManager.RECORDING_KEYS)
            raise RemoteError("The person is recording a take: try again once it has ended")
        return handler(request)

    def _project(self):
        if self.interface.project is None:
            raise RemoteError("No project loaded")
        return self.interface.project

    def _not_busy(self):
        mode = busy_mode(self.interface)
        if mode is not None:
            raise RemoteError(f"The person is busy in {type(mode).__name__} "
                              f"({self.interface.status_message!r}); try again later")

    def op_state(self, request):
        from .interface import format_time
        ui = self.interface
        ctl = ui.controller
        project = ui.project
        modes = [type(m).__name__ for m in ui.mode_manager.mode_stack]
        state = {
            'position': round(ctl.current_position, 3),
            'position_text': format_time(ctl.current_position),
            'playing': ctl.is_playing,
            'reversing': ctl.is_reversing,
            'looping': ctl.is_looping,
            'speed': ui.speed,
            'modes': modes,
            'busy': type(busy_mode(ui)).__name__ if busy_mode(ui) else None,
            'status': ui.status_message,
            'remote_changes': len(self._remote_steps()),
        }
        if project is not None:
            state['project'] = {'name': project.name,
                                'file': str(project.filepath) if project.filepath else None,
                                'dirty': project.dirty, 'length': ctl.get_length()}
            track = ui._get_current_track()
            if track is not None:
                state['track'] = {'id': track.track_id, 'description': track.description}
            marker = ui.current_marker()
            if marker is not None:
                state['marker'] = {'number': marker.number, 'name': marker.name,
                                   'time': marker.time}
            selected = None
            with contextlib.suppress(Exception):
                mode = ui.mode_manager.current_mode
                target = getattr(mode, 'automation_target', None)
                selected = target() if callable(target) else None
            if selected:
                t, e, p = selected
                state['parameter'] = {'track': t.track_id, 'effect': e.effect_id,
                                      'name': p.name,
                                      'edit_target': ui.param_service.context(t, e, p).target.label()}
        return state

    def op_project(self, request):
        project = self._project()
        return project.to_data(self.interface.controller.current_position)

    def op_play(self, request):
        if not self.interface.controller.play():
            raise RemoteError(self.interface.controller.cannot_play())
        self.interface.status_message = self._prefix(request) + "playing"
        return True

    def op_pause(self, request):
        # (as Space: a passage repeated stays so)
        self.interface.controller.pause(keep_repeat=True)
        self.interface.status_message = self._prefix(request) + "paused"
        return True

    def op_stop(self, request):
        self.interface.controller.stop()
        self.interface.status_message = self._prefix(request) + "stopped"
        return True

    def op_panic(self, request):
        self.interface.panic()
        self.interface.alert(self._prefix(request) + self.interface.status_message)
        return True

    def op_seek(self, request):
        from .interface import format_time
        seconds = float(request.get('time'))
        if seconds < 0:
            raise RemoteError("A time is zero or more")
        self.interface.controller.seek(seconds)
        self.interface.status_message = self._prefix(request) + f"seeked to {format_time(seconds)}"
        return round(self.interface.controller.current_position, 3)

    def op_command(self, request):
        self._not_busy()
        name = request.get('name', '')
        from .commands import CommandRegistry
        commands = CommandRegistry(self.interface)
        if commands.get_command(name) is None:
            raise RemoteError(f"Unknown command: {name}")
        if name in ('quit', 'quit!', 'exit', 'exit!', 'q!', 'x', 'control'):
            raise RemoteError(f":{name} is the person's to do")
        if name == 'control-undo':
            # (it forces: it would undo the person's own changes too)
            raise RemoteError(":control-undo is the person's: use the undo request")
        return self._changing(request, lambda: commands.execute(name), f":{name}")

    def op_py(self, request):
        self._not_busy()
        code = request.get('code')
        if not isinstance(code, str):
            raise RemoteError("py needs code")
        return self._changing(request, lambda: self._run_python(code), "Python")

    def _remote_steps(self):
        """The positions of the remote changes in force (history.py: not
        those a going back undid)"""
        from .history import YOU
        history = self.interface.history
        return [i for i in history.in_force() if history.steps[i].who != YOU]

    def op_undo(self, request):
        """Undo the last remote change: on top of the history, or (force)
        with whatever was changed since (the person's changes are kept in
        the history: redo brings them back)"""
        from . import history as h
        self._not_busy()
        ui = self.interface
        self._project()
        ui.history.note(ui.project)
        remote = self._remote_steps()
        if not remote:
            raise RemoteError("No remote change to undo")
        last = remote[-1]
        step = ui.history.steps[last]
        if last != ui.history.in_force()[-1] and not request.get('force'):
            raise RemoteError("The project changed since the last remote change "
                              "(undoing it would undo those changes too; force to undo anyway)")
        # (the state before it: what the steps before it left)
        who = h.YOU if request.get('who') == 'You' else self._who(request)
        try:
            h.go_to(ui, last, who)
        except ValueError as e:
            raise RemoteError(f"Cannot undo: {e}")
        get_logger().info(f"{self._who(request)}: undid remote change \"{step.say}\"")
        left = len(self._remote_steps())
        ui.status_message = self._prefix(request) + f"undid \"{step.say}\" ({left} left)"
        return {'undone': step.say, 'left': left}

    def op_history(self, request):
        """The steps, oldest first; undone: not in force (undone, or
        undone by a going back)"""
        history = self.interface.history
        in_force = set(history.in_force())
        return [{'who': s.who, 'say': s.say,
                 'undone': i >= history.position or (s.back_to is None and i not in in_force)}
                for i, s in enumerate(history.steps)]

    @staticmethod
    def _who(request) -> str:
        who = request.get('who')
        return who if isinstance(who, str) and who else 'Remote'

    def _prefix(self, request) -> str:
        return f"{self._who(request)}: "

    def _namespace(self):
        """What py code sees (kept between requests; these are refreshed)"""
        from . import layers, project as project_module, services
        ui = self.interface
        ns = self.namespace
        ns.update(ui=ui, app=ui, project=ui.project, ctl=ui.controller,
                  params=ui.param_service, services=services, layers=layers,
                  P=project_module, server=self)
        return ns

    def _run_python(self, code: str):
        """exec code; the value of a final expression is the result.
        What it prints comes back too."""
        tree = ast.parse(code, '<remote>', 'exec')
        last = None
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last = ast.Expression(tree.body.pop().value)
        ns = self._namespace()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            exec(compile(tree, '<remote>', 'exec'), ns)
            value = eval(compile(last, '<remote>', 'eval'), ns) if last is not None else None
        return {'value': _jsonable(value), 'output': out.getvalue()}

    def _changing(self, request, action, what: str):
        """Run an action that may change the project: on a change, the
        engine follows, the status line says it, and undo can put it
        back"""
        ui = self.interface
        project = ui.project
        if project is not None:
            ui.history.note(project)
        before = project.to_data() if project is not None else None
        engine = engine_state(ui) if project is not None else None
        try:
            result = action()
        except Exception as e:
            # (the remote code's lines only)
            frames = [f for f in traceback.extract_tb(e.__traceback__) if f.filename == '<remote>']
            where = "".join(f"  line {f.lineno}\n" for f in frames)
            result = None
            error = RemoteError(f"{type(e).__name__}: {e}\n{where}")
        else:
            error = None
        # (even after an error: what it changed until then)
        changed = False
        engine_error = None
        if project is not None and ui.project is project:
            from .links import sync_all
            sync_all(project)
            after = project.to_data()
            if after != before:
                # (the envelopes: only when something changed, a read
                # costs nothing; then all, whatever the script touched)
                from .services import rebuild_parameter_envelope
                for track in project.all_tracks():
                    for effect in track.effects:
                        for param in effect.parameters:
                            rebuild_parameter_envelope(param, project)
                changed = True
                project.dirty = True
                say = request.get('say') or what
                ui.history.note(project, who=self._who(request), say=say)
                get_logger().info(f"{self._who(request)}: {say}")
                # (a screen showing what the change removed closes)
                gone = ui.mode_manager.drop_gone(announce=False)
                ui.status_message = self._prefix(request) + say + (f" ({gone})" if gone else "")
            # (solos are not in the file, but the engine plays them)
            if changed or engine_state(ui) != engine:
                try:
                    sync_engine(ui, engine)
                except Exception as e:
                    engine_error = f"{type(e).__name__}: {e}"
                    get_logger().error(f"The engine refused a remote change: {engine_error}")
        if engine_error is not None and error is None:
            error = RemoteError(f"The engine refused it: {engine_error}\n")
        if error is not None:
            raise RemoteError(f"{error}(project {'changed: undo can put it back' if changed else 'unchanged'})")
        return {'changed': changed, **(result if isinstance(result, dict) else {})}


def _jsonable(value):
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return repr(value)
