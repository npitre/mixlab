# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check every installed effect for faults and record the results where
MixLab's effect browser finds them.  The effects that fail are not
offered.

    mixlab-check-plugins [-j N] [WORD...]        (MixLab installed)
    tools/check-plugins.sh [-j N] [WORD...]      (in the source tree)

-j N checks N effects at a time (by default, as many as there are cores).
WORDs limit the check to effects whose name contains one of them; the
results of the other effects are kept.  Run it again after installing or
updating plugins.

The results go to ~/.cache/mixlab/plugin-check.txt (or under
$XDG_CACHE_HOME), one line per effect: "STATUS KIND: details".  STATUS is
one of:
  OK             the effect works
  SILENT         it gives silence at its defaults (offered all the same)
  NAN            it gives invalid samples
  BLOWUP         its output is far louder than its input at its defaults
  REFUSED        it cannot be started
  CRASH          it crashed
  HANG           it did not finish within 30 seconds
  CLEANUP-CRASH  it worked, then crashed when it was freed
  CLEANUP-HANG   it worked, then hung when it was freed
  ERROR          the check could not run
"""

# How it works: the catalog is scanned once, here; each effect is then
# checked in a child process of its own (python3 -m mixlab.check_plugins
# --one KIND, running the engine's Engine.check_effect, see mixengine's
# effects::check), N at a time: a plugin that crashes or hangs takes only
# its child down, and is reported as such.

import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .effects import check_results_path

RATE = 48000
TIMEOUT = 30.0
# prctl(2): whether the process leaves a core dump
PR_SET_DUMPABLE = 4

_RESULT = re.compile(r"^([A-Z-]+) (\S+): ")


def result_line(kind: str, output: str) -> Optional[str]:
    """The result line of a child's output (plugins may print on stdout
    too, before and after it: the last line that is a result for kind)"""
    prefix = re.compile(r"^[A-Z-]+ " + re.escape(kind) + r": ")
    for line in reversed(output.splitlines()):
        if prefix.match(line):
            return line.strip()
    return None


def describe_status(returncode: int) -> str:
    if returncode < 0:
        try:
            return f"killed by {signal.Signals(-returncode).name}"
        except ValueError:
            return f"killed by signal {-returncode}"
    return f"exit status {returncode}"


def outcome(kind: str, returncode: Optional[int], output: str) -> str:
    """The result for kind from its child's exit (None: it was stopped
    after TIMEOUT) and output"""
    line = result_line(kind, output)
    if returncode is None:
        if line is not None:
            # (the check done, the effect hanging when freed)
            return f"CLEANUP-HANG {line.split(' ', 1)[1]}; then no exit after {TIMEOUT:g} s"
        return f"HANG {kind}: no result after {TIMEOUT:g} s"
    if line is None:
        return f"CRASH {kind}: {describe_status(returncode)}"
    if returncode != 0:
        return f"CLEANUP-CRASH {line.split(' ', 1)[1]}; then {describe_status(returncode)} when freed"
    return line


class Checker:
    """Runs the children, jobs at a time; stop() ends them all"""

    def __init__(self, jobs: int, timeout: Optional[float] = None,
                 command: Optional[Callable[[str], List[str]]] = None):
        self.jobs = max(1, jobs)
        self.timeout = TIMEOUT if timeout is None else timeout
        self.command = command or child_command
        self.running: Dict[int, subprocess.Popen] = {}
        self.lock = threading.Lock()
        self.stopping = threading.Event()

    def check(self, kind: str) -> str:
        if self.stopping.is_set():
            return f"ERROR {kind}: not checked (stopped)"
        # Output into a file, not a pipe: a plugin printing a lot cannot
        # block its child, and one leaving processes behind holding the
        # output cannot hang the wait.  A session of its own: stopped, the
        # child goes with whatever it started.
        with tempfile.TemporaryFile() as out:
            try:
                child = subprocess.Popen(self.command(kind), stdin=subprocess.DEVNULL, stdout=out,
                                         stderr=subprocess.DEVNULL, start_new_session=True,
                                         env=child_env())
            except OSError as e:
                return f"ERROR {kind}: cannot run the check: {e}"
            with self.lock:
                self.running[child.pid] = child
                # (stop() came between the check above and now: it did
                # not see this child)
                if self.stopping.is_set():
                    kill_group(child)
            try:
                returncode: Optional[int] = child.wait(self.timeout)
            except subprocess.TimeoutExpired:
                returncode = None
            finally:
                kill_group(child)
                with self.lock:
                    self.running.pop(child.pid, None)
            out.seek(0)
            text = out.read().decode("utf-8", "replace")
        if self.stopping.is_set():
            return f"ERROR {kind}: not checked (stopped)"
        return outcome(kind, returncode, text)

    def run(self, kinds: List[str], report: Callable[[str], None]) -> List[str]:
        results = []
        lock = threading.Lock()

        def one(kind: str) -> None:
            line = self.check(kind)
            with lock:
                results.append(line)
                report(line)

        pool = ThreadPoolExecutor(self.jobs)
        try:
            for future in [pool.submit(one, kind) for kind in kinds]:
                future.result()
        except BaseException:
            # (Ctrl+C) the children running are ended, the others not started
            self.stop()
            pool.shutdown(wait=True, cancel_futures=True)
            raise
        pool.shutdown()
        return results

    def stop(self) -> None:
        self.stopping.set()
        with self.lock:
            children = list(self.running.values())
        for child in children:
            kill_group(child)


def kill_group(child: subprocess.Popen) -> None:
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    child.wait()


def child_env() -> Dict[str, str]:
    """The environment of a child: this MixLab's package importable"""
    env = dict(os.environ)
    root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return env


def child_command(kind: str) -> List[str]:
    # (-P: not the current directory first on sys.path, whose own mixlab
    # package, a source tree's, would be taken for this one)
    return [sys.executable, "-P", "-m", "mixlab.check_plugins", "--one", kind]


def merge(path: Path, results: List[str], keep_others: bool) -> List[str]:
    """Write the results into path, sorted by kind; keep_others: the lines
    of the effects not checked this time are kept"""
    lines = {m.group(2): r for r in results if (m := _RESULT.match(r))}
    if keep_others and path.exists():
        for old in path.read_text(errors="replace").splitlines():
            m = _RESULT.match(old)
            if m and m.group(2) not in lines:
                lines[m.group(2)] = old
    ordered = [lines[k] for k in sorted(lines)]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text("".join(line + "\n" for line in ordered))
    os.replace(tmp, path)
    return ordered


def check_one(kind: str) -> int:
    """In a child: check kind, write its result line on stdout.  The
    plugins' own output goes to /dev/null: what they print (buffered by
    their C library, flushed at any point) would garble the line; the line
    is written at once (one write(2), before the effect is freed).  A
    failure of the check itself (not the plugin's) is an ERROR line, not
    a crash, which would hide the effect.  No core dump of a crashing
    plugin (left behind, and slow enough to pass for a hang): a core
    size limit of 0, and the process made not dumpable, as the limit
    does not keep the kernel from running a program cores are piped to
    (apport, systemd-coredump: a second or more for each crash)."""
    import resource
    try:
        resource.setrlimit(resource.RLIMIT_CORE, (0, resource.getrlimit(resource.RLIMIT_CORE)[1]))
    except (ValueError, OSError):
        pass
    try:
        import ctypes
        ctypes.CDLL(None).prctl(PR_SET_DUMPABLE, 0, 0, 0, 0)
    except (OSError, AttributeError):
        pass
    sys.stdout.flush()
    out = os.dup(1)
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 1)
    os.close(null)
    try:
        from . import mixengine  # the engine alone: nothing else to load here
        mixengine.Engine.check_effect(kind, lambda line: os.write(out, (line + "\n").encode()),
                                      RATE)
    except Exception as e:
        os.write(out, f"ERROR {kind}: {type(e).__name__}: {e}\n".encode())
    finally:
        os.dup2(out, 1)
        os.close(out)
    return 0


def usage() -> str:
    from .effects import check_command
    return f"usage: {check_command()} [-j N] [WORD...]"


def main(argv: List[str]) -> int:
    if len(argv) == 2 and argv[0] == "--one":
        return check_one(argv[1])
    jobs = os.cpu_count() or 4
    words: List[str] = []
    args = iter(argv)
    for a in args:
        if a == "-j":
            n = next(args, "")
            if not n.isdigit() or int(n) < 1:
                print(usage(), file=sys.stderr)
                return 2
            jobs = int(n)
        elif a in ("-h", "--help"):
            print(__doc__)
            return 0
        else:
            words.append(a)
    from .engine import import_mixengine
    try:
        mixengine = import_mixengine()
    except RuntimeError as e:
        print(e, file=sys.stderr)
        return 1
    kinds = [e["kind"] for e in mixengine.Engine.effect_catalog(RATE)
             if not words or any(w in e["kind"] for w in words)]
    print(f"checking {len(kinds)} effects, {jobs} at a time", file=sys.stderr)
    checker = Checker(jobs)

    # (killed, or its terminal closed: its children, in sessions of their
    # own, would otherwise go on, a plugin that hangs spinning for good)
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        results = checker.run(kinds, lambda line: print(line, file=sys.stderr, flush=True))
    except KeyboardInterrupt:
        checker.stop()
        print("stopped: results not recorded", file=sys.stderr)
        return 130
    path = check_results_path()
    lines = merge(path, results, keep_others=bool(words))
    counts: Dict[str, int] = {}
    for line in lines:
        status = line.split(" ", 1)[0]
        counts[status] = counts.get(status, 0) + 1
    print(f"results in {path}:")
    for status in sorted(counts):
        print(f"{counts[status]:7} {status}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
