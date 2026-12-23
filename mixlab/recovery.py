# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recovering unsaved changes after a crash

What a crash would lose, the project as the history last left it (its
current state: history.py) and the take being recorded, is written to a
recovery file, from a thread of its own (the screen never waits for it):
once QUIET seconds passed without a change, or LONGEST seconds after the
first change not written yet, should the changes go on.  Written whole,
then renamed over the last one: a crash while writing leaves the one
before.

The file is beside the project, hidden: ".song.mixlab.recover" (a
project never saved: in MixLab's state directory, untitled-<pid>.recover).
It holds the project as its file would, what MixLab wrote it (its pid),
when, and the take being recorded if any: its file and where it begins
(a take is in the project only once it ends).  Saving the project, or
leaving MixLab (quitting, even without saving), deletes it; a crash
leaves it.

Opening a project that has one, written by a MixLab no longer running:
MixLab offers to recover it (the unsaved changes as one step, which undo
takes back to the file as saved; the take, read up to its last whole
frame, as a new track where it was played), to discard it, or to leave
it for later.  A recovery file this session did not write is never
written over nor deleted, unless the person chose to: one left for later
stays as it is (this session's changes then unprotected, said), and one
another MixLab running writes is that one's.
"""

import copy
import os
import threading
import time
from pathlib import Path
from typing import Optional

import yaml

QUIET = 5.0       # seconds without a change before writing
LONGEST = 60.0    # seconds after the first change not written, at most
SUFFIX = ".recover"


def state_dir() -> Path:
    """Where MixLab keeps what is not settings: the recovery files of
    projects never saved"""
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "mixlab"


def recovery_path(project_file: Optional[Path], pid: Optional[int] = None) -> Path:
    """A project's recovery file: beside it, hidden (never saved, or its
    directory not there yet: in the state directory, by the pid of the
    MixLab writing it)"""
    if project_file is not None and Path(project_file).absolute().parent.is_dir():
        project_file = Path(project_file).absolute()
        return project_file.with_name(f".{project_file.name}{SUFFIX}")
    return state_dir() / f"untitled-{os.getpid() if pid is None else pid}{SUFFIX}"


def running(pid) -> bool:
    """Whether a MixLab runs as this pid: its command line runs mixlab.py
    (a pid given to another program since is not one, "vim song.mixlab"
    neither)"""
    try:
        pid = int(pid)
        if pid <= 0:
            return False
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            args = f.read().split(b"\0")
    except (OSError, ValueError, TypeError):
        return False
    return any(os.path.basename(a) == b"mixlab.py" for a in args)


def read(path: Path) -> Optional[dict]:
    """A recovery file's contents (None: not one, or unreadable)"""
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict) or data.get("format") != "mixlab-recovery" \
            or not isinstance(data.get("project"), dict):
        return None
    return data


def left_by_crash(path: Path, ours=frozenset()) -> Optional[dict]:
    """A recovery file a MixLab left (not one still running), its
    contents; None if there is none.  ours: the files this session wrote
    (one with this session's pid that it did not write is a crash's from
    before a reboot, the pid given again)"""
    data = read(path)
    if data is None or Path(path) in ours:
        return None
    if data.get("pid") != os.getpid() and running(data.get("pid")):
        return None
    return data


def untitled_left(ours=frozenset()) -> list:
    """The recovery files of projects never saved that a crash left:
    [(path, contents)], the latest first (ours: see left_by_crash)"""
    found = []
    for path in state_dir().glob(f"untitled-*{SUFFIX}"):
        data = left_by_crash(path, ours)
        if data is not None:
            found.append((path, data))
    return sorted(found, key=lambda x: str(x[1].get("written", "")), reverse=True)


def flac_without_length(path) -> bool:
    """Whether a FLAC file's header gives no length (0: a take cut short,
    libFLAC writing it when it finishes; the engine reads such a file up
    to its last whole frame, libsndfile does not)"""
    try:
        with open(path, "rb") as f:
            head = f.read(26)
    except OSError:
        return False
    if len(head) < 26 or head[:4] != b"fLaC" or head[4] & 0x7F != 0:
        return False
    return int.from_bytes(head[18:26], "big") & ((1 << 36) - 1) == 0


def _without_uids(data):
    """The history's data as the file would hold it (its identities, uid,
    left out)"""
    if isinstance(data, dict):
        return {k: _without_uids(v) for k, v in data.items() if k != "uid"}
    if isinstance(data, list):
        return [_without_uids(v) for v in data]
    return data


def _write_aside(path: Path, text: str) -> Path:
    """Written to a file beside path, on disk (then renamed over it: the
    one before stays whole until then)"""
    if path.name.startswith("untitled-"):
        # (in the state directory, made on first use; a project's
        # directory is there already)
        path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(temp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
    except BaseException:
        _unlink(temp)
        raise
    return temp


def _unlink(path: Path):
    try:
        path.unlink()
    except OSError:
        pass


class Recovery:
    """The recovery file's writer (see the module's docstring).  The
    screen's side tells it what changed (changed, take); a thread of its
    own writes, when the changes have paused"""

    def __init__(self):
        self._cond = threading.Condition()
        # What to write: the project's state (the history's: not changed
        # afterwards, history.py), whether it has unsaved changes, where
        # its file is, the take under way; None: nothing new
        self._pending: Optional[dict] = None
        self._latest: Optional[dict] = None   # (the last one, written or not)
        self._first = self._last = 0.0
        self._take: Optional[dict] = None
        # Recovery files this session wrote (only those are written over
        # or deleted), and those it may write over (the person chose to)
        self._written = set()
        self._adopted = set()
        # (those found another's, warned about once)
        self._foreign = set()
        # (bumped by clear: a write begun before is dropped)
        self._version = 0
        self._stop = False
        self._thread: Optional[threading.Thread] = None
        self.error: Optional[str] = None      # the last write's, if it failed

    # ------------------------------------------------------------------
    # The screen's side
    # ------------------------------------------------------------------

    def changed(self, project, data: Optional[dict]):
        """The project's state changed (data: the history's current state;
        not changed afterwards)"""
        if project is None or data is None:
            return
        # (the path now: where the file goes is where the project is when
        # it changes, not when the writer gets to it)
        pending = {"data": data, "project": project, "file": project.filepath,
                   "path": recovery_path(project.filepath), "cwd": os.getcwd()}
        with self._cond:
            if not project.dirty and self._take is None and not self._written:
                # (nothing to protect, nothing written to delete: no
                # thread for it, a project opened and left as it is)
                self._latest = pending
                return
        self._note(pending)

    def take(self, info: Optional[dict]):
        """The take being recorded: {"file" (relative to the project's
        directory; absolute for a project never saved), "start" (seconds),
        "name", "stem", "source" (the track_id recorded from, or None)};
        None once it ended (in the project then)"""
        with self._cond:
            self._take = copy.deepcopy(info)
            if self._latest is not None:
                # (written again, the project as it last was)
                self._queue(self._latest)

    def _note(self, pending: dict):
        with self._cond:
            self._latest = pending
            self._queue(pending)

    def _queue(self, pending: dict):
        """(the lock held)"""
        now = time.monotonic()
        if self._pending is None:
            self._first = now
        self._pending = pending
        self._last = now
        self._start()
        self._cond.notify()

    def adopt(self, path: Path):
        """A recovery file this session may write over (recovered: this
        session's now)"""
        with self._cond:
            self._adopted.add(Path(path))

    def ours(self) -> frozenset:
        """The recovery files this session wrote or adopted"""
        with self._cond:
            return frozenset(self._written | self._adopted)

    def clear(self, project_file: Optional[Path] = None):
        """Saved, or left: what is pending dropped, the recovery files this
        session wrote or adopted deleted (a file recovered, written over or
        not yet: its changes are in this session now, saved or let go with
        it); project_file: its file's too, written or not (the person
        discarded it)"""
        with self._cond:
            self._pending = self._latest = None
            self._take = None
            self._version += 1
            paths = self._written | self._adopted
            self._written.clear()
            self._adopted.clear()
            if project_file is not None:
                paths.add(recovery_path(project_file))
        for path in paths:
            _unlink(path)

    def close(self):
        """Leaving MixLab: deleted (see clear), the thread ended"""
        self.clear()
        with self._cond:
            self._stop = True
            self._cond.notify()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)

    def flush(self, timeout: float = 5.0) -> bool:
        """Write what is pending now (tests: no waiting QUIET)"""
        with self._cond:
            self._first = self._last = 0.0
            self._cond.notify()
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._cond:
                if self._pending is None and not self._writing:
                    return True
            time.sleep(0.01)
        return False

    # ------------------------------------------------------------------
    # The writer's side
    # ------------------------------------------------------------------

    _writing = False

    def _start(self):
        """(the lock held) The writer, unless it runs: it ends once nothing
        is pending (no thread kept by each MixLab, the tests' many)"""
        if self._thread is None:
            self._stop = False
            self._thread = threading.Thread(target=self._run, name="recovery", daemon=True)
            self._thread.start()

    def _due(self) -> float:
        """Seconds until what is pending is written (0: now)"""
        now = time.monotonic()
        return max(0.0, min(self._last + QUIET, self._first + LONGEST) - now)

    def _run(self):
        while True:
            with self._cond:
                while not self._stop and self._pending is not None and self._due() > 0:
                    self._cond.wait(self._due())
                if self._stop or self._pending is None:
                    self._thread = None
                    return
                pending, self._pending = self._pending, None
                take = self._take
                version = self._version
                self._writing = True
            try:
                self._write(pending, take, version)
            except Exception as e:
                self.error = f"{type(e).__name__}: {e}"
                from .logger import get_logger
                get_logger().error(f"Writing the recovery file: {self.error}")
            finally:
                with self._cond:
                    self._writing = False

    def _write(self, pending: dict, take: Optional[dict], version: int):
        project = pending["project"]
        path = pending["path"]
        if not project.dirty and take is None:
            # (back as saved: nothing to recover, a file this session
            # wrote deleted)
            with self._cond:
                if version != self._version or path not in self._written:
                    return
                self._written.discard(path)
                _unlink(path)
            return
        claimed = path in self._written or path in self._adopted
        if path.exists() and not claimed:
            self._not_ours(path)
            return
        data = {"format": "mixlab-recovery", "pid": os.getpid(),
                "written": time.strftime("%Y-%m-%d %H:%M:%S"), "time": time.time(),
                "file": str(Path(pending["file"]).absolute()) if pending["file"] else None,
                "cwd": pending["cwd"],
                "project": _without_uids(pending["data"])}
        if take is not None:
            data["take"] = take
        text = yaml.dump(data, default_flow_style=False, sort_keys=False, allow_unicode=True)
        temp = _write_aside(path, text)
        with self._cond:
            # (cleared meanwhile: saved, or left)
            if version != self._version:
                _unlink(temp)
                return
            try:
                if claimed:
                    os.replace(temp, path)
                else:
                    # A first write: only if no file is there (another
                    # MixLab may be writing its own first one now): the
                    # name claimed, created empty, then written over
                    try:
                        os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))
                    except FileExistsError:
                        _unlink(temp)
                        self._not_ours(path)
                        return
                    self._written.add(path)
                    os.replace(temp, path)
            except BaseException:
                _unlink(temp)
                raise
            self._written.add(path)
            self.error = None

    def _not_ours(self, path: Path):
        """A recovery file not this session's where this one's goes (left
        for later, or another MixLab's): this session's changes are not
        written there, said once"""
        if path in self._foreign:
            return
        self._foreign.add(path)
        from .logger import get_logger
        get_logger().warning(f"Your unsaved changes are not protected against a crash: "
                             f"{path} is used by another MixLab, or holds changes left for "
                             "later.")
