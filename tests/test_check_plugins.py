# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The plugin checker (mixlab-check-plugins) on LADSPA effects with known
faults (mixengine/tests/plugins/faulty.c): every fault named, crashes and
hangs included, the results merged into the file the effect browser
reads"""

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from mixlab import check_plugins
from mixlab.check_plugins import Checker, merge, outcome, result_line

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def faulty(tmp_path_factory):
    """A directory holding the faulty plugins, built"""
    if not shutil.which("cc"):
        pytest.skip("no C compiler")
    d = tmp_path_factory.mktemp("faulty-ladspa")
    subprocess.run(["cc", "-O2", "-shared", "-fPIC", "-o", str(d / "faulty.so"),
                    str(ROOT / "mixengine/tests/plugins/faulty.c")], check=True)
    return d


def run_checker(faulty, args, timeout=2):
    """The checker as a program of its own (the catalog it scans has the
    faulty plugins: LADSPA_PATH is read once per process), TIMEOUT short"""
    env = dict(os.environ, LADSPA_PATH=str(faulty))
    code = ("import sys; from mixlab import check_plugins as c; "
            f"c.TIMEOUT = {timeout}; sys.exit(c.main(sys.argv[1:]))")
    return subprocess.run([sys.executable, "-c", code, *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=120)


def results(path):
    return {line.split(" ", 2)[1].rstrip(":"): line for line in path.read_text().splitlines()}


def test_every_fault_is_named(faulty):
    path = check_plugins.check_results_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    # Results of an earlier check: those of the effects not checked again
    # stay, the others are replaced
    path.write_text("OK lowpass: rms -20/-22/-20 dB\nCRASH ladspa:faulty_ok: from before\n")
    r = run_checker(faulty, ["-j", "4", "faulty"])
    assert r.returncode == 0, r.stderr
    assert "checking 11 effects, 4 at a time" in r.stderr
    found = results(path)
    status = {kind: line.split(" ", 1)[0] for kind, line in found.items()}
    assert status == {
        "lowpass": "OK",
        "ladspa:faulty_ok": "OK",
        "ladspa:faulty_chatter": "OK",
        "ladspa:faulty_slow": "OK",
        "ladspa:faulty_silent": "SILENT",
        "ladspa:faulty_nan": "NAN",
        "ladspa:faulty_blowup": "BLOWUP",
        "ladspa:faulty_refuse": "REFUSED",
        "ladspa:faulty_crash": "CRASH",
        "ladspa:faulty_hang": "HANG",
        "ladspa:faulty_cleanup_crash": "CLEANUP-CRASH",
        "ladspa:faulty_cleanup_hang": "CLEANUP-HANG",
    }
    assert found["ladspa:faulty_crash"] == "CRASH ladspa:faulty_crash: killed by SIGSEGV"
    assert found["ladspa:faulty_hang"] == "HANG ladspa:faulty_hang: no result after 2 s"
    # The check's own result, then the crash when the effect was freed
    assert found["ladspa:faulty_cleanup_crash"].startswith(
        "CLEANUP-CRASH ladspa:faulty_cleanup_crash: rms ")
    assert found["ladspa:faulty_cleanup_crash"].endswith("; then killed by SIGSEGV when freed")
    assert found["ladspa:faulty_cleanup_hang"].startswith(
        "CLEANUP-HANG ladspa:faulty_cleanup_hang: rms ")
    assert found["ladspa:faulty_cleanup_hang"].endswith("; then no exit after 2 s")
    # The plugin's own chatter on stdout, a fake result line too, is not
    # taken for the result
    assert found["ladspa:faulty_chatter"].startswith("OK ladspa:faulty_chatter: rms ")
    assert list(found) == sorted(found)
    assert f"results in {path}:" in r.stdout
    assert "      1 CRASH" in r.stdout and "      4 OK" in r.stdout


def test_the_failing_effects_are_not_offered(faulty):
    from mixlab import effects
    r = run_checker(faulty, ["faulty_crash", "faulty_ok"])
    assert r.returncode == 0, r.stderr
    failing = effects._failing_plugins()
    assert "ladspa:faulty_crash" in failing and "ladspa:faulty_ok" not in failing


def test_stopping_ends_the_children_at_once(faulty, monkeypatch):
    monkeypatch.setenv("LADSPA_PATH", str(faulty))
    checker = Checker(2, timeout=60)
    out = []
    t = threading.Thread(target=lambda: out.extend(
        checker.run(["ladspa:faulty_hang"] * 4, lambda line: None)))
    t.start()
    deadline = time.monotonic() + 30
    while len(checker.running) < 2 and time.monotonic() < deadline:
        time.sleep(0.05)
    pids = list(checker.running)
    assert len(pids) == 2
    start = time.monotonic()
    checker.stop()
    t.join(10)
    assert not t.is_alive() and time.monotonic() - start < 5
    assert out == ["ERROR ladspa:faulty_hang: not checked (stopped)"] * 4
    for pid in pids:
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_outcomes():
    ok = "OK k: rms -20/-20/-20 dB"
    assert outcome("k", 0, f"noise\n{ok}\nmore noise\n") == ok
    assert outcome("k", -11, "") == "CRASH k: killed by SIGSEGV"
    assert outcome("k", 3, "OK other: x\n") == "CRASH k: exit status 3"
    assert outcome("k", -6, ok + "\n") == ("CLEANUP-CRASH k: rms -20/-20/-20 dB; "
                                           "then killed by SIGABRT when freed")
    assert outcome("k", None, "noise\n").startswith("HANG k: no result after ")
    assert outcome("k", None, ok + "\n").startswith("CLEANUP-HANG k: rms -20/-20/-20 dB; "
                                                    "then no exit after ")
    # A kind with regex characters, a line naming it in passing
    kind = "lv2:http://x.org/p+q"
    assert result_line(kind, f"say OK {kind}: hi\nNAN {kind}: bad\n") == f"NAN {kind}: bad"


def test_merge_without_words_drops_the_effects_gone(tmp_path):
    path = tmp_path / "sub" / "plugin-check.txt"
    merge(path, ["OK b: x", "NAN a: y"], keep_others=False)
    assert path.read_text() == "NAN a: y\nOK b: x\n"
    merge(path, ["HANG c: z"], keep_others=True)
    assert path.read_text() == "NAN a: y\nOK b: x\nHANG c: z\n"
    merge(path, ["OK c: z"], keep_others=False)
    assert path.read_text() == "OK c: z\n"


def test_a_failure_of_the_check_itself_is_an_error_not_a_crash(monkeypatch, capfd):
    # (in the child: the engine failing to load, say; a CRASH would hide
    # every effect from the browser)
    import types
    broken = types.SimpleNamespace(Engine=types.SimpleNamespace(
        check_effect=lambda *a: (_ for _ in ()).throw(RuntimeError("no engine"))))
    monkeypatch.setitem(sys.modules, "mixlab.mixengine", broken)
    import mixlab
    monkeypatch.setattr(mixlab, "mixengine", broken, raising=False)
    assert check_plugins.check_one("ladspa:x") == 0
    assert capfd.readouterr().out == "ERROR ladspa:x: RuntimeError: no engine\n"


def test_no_core_dump_is_left_by_a_crashing_plugin():
    """A child checking an effect has a core size limit of 0 and is not
    dumpable (a crashing plugin's core dump, left behind, slow enough to
    pass for a hang; where cores are piped to apport or systemd-coredump
    the limit alone does not keep the kernel from running it, and a
    crash took over a second on Ubuntu).  Asked of the child itself:
    looking for a core file proves nothing there."""
    code = ("import ctypes, resource, sys, types\n"
            "fake = types.ModuleType('mixlab.mixengine')\n"
            "class Engine:\n"
            "    @staticmethod\n"
            "    def check_effect(kind, say, rate):\n"
            "        say('LIMIT %d' % resource.getrlimit(resource.RLIMIT_CORE)[0])\n"
            "        say('DUMPABLE %d' % ctypes.CDLL(None).prctl(3, 0, 0, 0, 0))\n"
            "fake.Engine = Engine\n"
            "sys.modules['mixlab.mixengine'] = fake\n"
            "resource.setrlimit(resource.RLIMIT_CORE, (resource.getrlimit(resource.RLIMIT_CORE)[1],) * 2)\n"
            "from mixlab import check_plugins\n"
            "sys.exit(check_plugins.check_one('x'))\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr
    assert r.stdout == "LIMIT 0\nDUMPABLE 0\n"


def test_a_checker_killed_ends_its_children(faulty, tmp_path):
    """SIGTERM or SIGHUP (its terminal closed): the children, in sessions
    of their own, end with it (a hanging plugin went on spinning)"""
    import signal

    def children_of(pid):
        found = []
        try:
            tasks = list(Path(f"/proc/{pid}/task").iterdir())
        except FileNotFoundError:
            return found
        for task in tasks:
            try:
                found += (task / "children").read_text().split()
            except FileNotFoundError:
                pass        # (a thread gone meanwhile)
        return found

    env = dict(os.environ, LADSPA_PATH=str(faulty), XDG_STATE_HOME=str(tmp_path))
    for sig in (signal.SIGTERM, signal.SIGHUP):
        code = ("import sys; from mixlab import check_plugins as c; "
                "c.TIMEOUT = 60; sys.exit(c.main(sys.argv[1:]))")
        p = subprocess.Popen([sys.executable, "-c", code, "-j", "2", "faulty_hang"],
                             cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        children = []
        try:
            deadline = time.monotonic() + 30
            while not children and time.monotonic() < deadline:
                time.sleep(0.1)
                children = children_of(p.pid)
            assert children, "no child started"
            time.sleep(0.5)
            children = sorted(set(children) | set(children_of(p.pid)))
            p.send_signal(sig)
            assert p.wait(10) == 130
            for pid in children:
                deadline = time.monotonic() + 5
                while Path(f"/proc/{pid}").exists() and time.monotonic() < deadline:
                    time.sleep(0.05)
                assert not Path(f"/proc/{pid}").exists(), f"{sig.name}: child {pid} left"
        finally:
            # (failed: nothing of it left running, children started late
            # included)
            for pid in set(children) | set(children_of(p.pid)):
                try:
                    os.killpg(int(pid), signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            if p.poll() is None:
                p.kill()
                p.wait()
