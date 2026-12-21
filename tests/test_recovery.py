"""Recovering unsaved changes after a crash (mixlab/recovery.py)"""

import os
import time

import numpy as np
import pytest
import yaml

from mixlab import recovery
from mixlab.interface import MixLabInterface
from mixlab.project import Project

from helpers import SR


class FakeProject:
    def __init__(self, filepath, dirty=True):
        self.filepath, self.dirty = filepath, dirty


def state(n: int) -> dict:
    """A project's state as the history holds it (identities too)"""
    return {"format": "mixlab-project", "project": {"name": f"v{n}"},
            "tracks": [{"track_id": 1, "uid": 7, "effects": [{"name": "x", "uid": 8}]}]}


@pytest.fixture
def quick(monkeypatch):
    monkeypatch.setattr(recovery, "QUIET", 0.3)
    monkeypatch.setattr(recovery, "LONGEST", 1.2)


def test_written_once_the_changes_pause_and_at_most_so_long_after_the_first(tmp_path, quick):
    r = recovery.Recovery()
    p = FakeProject(tmp_path / "song.mixlab")
    path = tmp_path / ".song.mixlab.recover"
    # Changes every 0.1 s: nothing written while they go on, until the
    # longest wait
    start = time.monotonic()
    while time.monotonic() - start < 0.9:
        r.changed(p, state(1))
        time.sleep(0.1)
        assert not path.exists()
    while not path.exists() and time.monotonic() - start < 3.0:
        r.changed(p, state(2))
        time.sleep(0.05)
    assert 1.1 < time.monotonic() - start < 2.0
    data = recovery.read(path)
    assert data["pid"] == os.getpid() and data["file"] == str(tmp_path / "song.mixlab")
    # (the identities left out: the project as its file would hold it)
    assert data["project"]["tracks"] == [{"track_id": 1, "effects": [{"name": "x"}]}]
    # A pause: the last change written, QUIET after it
    r.changed(p, state(3))
    time.sleep(0.15)
    assert recovery.read(path)["project"]["project"]["name"] != "v3"
    time.sleep(0.4)
    assert recovery.read(path)["project"]["project"]["name"] == "v3"
    # Back as saved: deleted
    p.dirty = False
    r.changed(p, state(4))
    assert r.flush() and not path.exists()
    r.close()


def test_written_whole_or_not_at_all(tmp_path, quick, monkeypatch):
    r = recovery.Recovery()
    p = FakeProject(tmp_path / "song.mixlab")
    path = tmp_path / ".song.mixlab.recover"
    r.changed(p, state(1))
    assert r.flush()
    # A write failing midway (a full disk): the one before stays whole
    real = os.replace

    def broken(src, dst):
        raise OSError("disk full")
    monkeypatch.setattr(recovery.os, "replace", broken)
    r.changed(p, state(2))
    assert r.flush()
    monkeypatch.setattr(recovery.os, "replace", real)
    assert recovery.read(path)["project"]["project"]["name"] == "v1"
    assert "disk full" in r.error
    assert [f.name for f in tmp_path.iterdir()] == [path.name]       # (no file aside left)
    r.close()
    assert not path.exists()


def test_a_recovery_file_this_session_did_not_write_is_left_alone(tmp_path, quick):
    path = tmp_path / ".song.mixlab.recover"
    theirs = {"format": "mixlab-recovery", "pid": 1, "project": {"name": "theirs"}}
    path.write_text(yaml.safe_dump(theirs))
    r = recovery.Recovery()
    p = FakeProject(tmp_path / "song.mixlab")
    r.changed(p, state(1))
    assert r.flush()
    assert recovery.read(path)["project"] == {"name": "theirs"}
    # Saved, left: still there
    r.clear()
    assert path.exists()
    # Recovered (the person chose to): this session's from then on
    r.adopt(path)
    r.changed(p, state(2))
    assert r.flush() and recovery.read(path)["pid"] == os.getpid()
    r.close()
    assert not path.exists()


def test_a_project_never_saved_has_its_recovery_file_in_the_state_directory(tmp_path, quick):
    r = recovery.Recovery()
    for p in (FakeProject(None), FakeProject(tmp_path / "missing" / "song.mixlab")):
        r.changed(p, state(1))
        assert r.flush()
        path = recovery.state_dir() / f"untitled-{os.getpid()}.recover"
        assert path.exists() and not (tmp_path / "missing").exists()
    # (this MixLab's own: not offered, it runs)
    assert recovery.untitled_left(r.ours()) == []
    r.close()


def test_a_recovery_file_left_by_a_mixlab_still_running_is_not_one_left_by_a_crash(tmp_path):
    import subprocess
    import sys
    path = tmp_path / ".x.recover"
    script = tmp_path / "mixlab.py"
    script.write_text("import time\ntime.sleep(30)\n")
    mixlab = subprocess.Popen([sys.executable, str(script)])
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)",
                              "song.mixlab"])
    try:
        deadline = time.monotonic() + 5
        while not recovery.running(mixlab.pid) and time.monotonic() < deadline:
            time.sleep(0.02)
        # A MixLab running (mixlab.py): its own; a crash's, its pid now
        # another program's (even one naming a .mixlab file), or this
        # session's pid not written by it (given again after a reboot)
        for pid, left in ((mixlab.pid, False), (other.pid, True), (2 ** 22 + 12345, True),
                          (os.getpid(), True)):
            path.write_text(yaml.safe_dump({"format": "mixlab-recovery", "pid": pid,
                                            "project": {}}))
            assert (recovery.left_by_crash(path) is not None) == left, pid
        # One this session wrote: its own
        assert recovery.left_by_crash(path, frozenset([path])) is None
    finally:
        for p in (mixlab, other):
            p.kill()
            p.wait()


# ----------------------------------------------------------------------
# In MixLab
# ----------------------------------------------------------------------

def crashed(ui):
    """MixLab gone without leaving (its recovery file stays): another one
    finds it"""
    assert ui.recovery.flush()
    ui.controller.disconnect()
    path = recovery.recovery_path(ui.project.filepath)
    data = yaml.safe_load(path.read_text())
    data["pid"] = 2 ** 22 + 12345            # (not running)
    path.write_text(yaml.safe_dump(data))
    return path


def chooses(ui, choice):
    from mixlab.widgets.selector import GenericSelector
    selector = ui.mode_manager.current_mode
    assert isinstance(selector, GenericSelector)
    selector.on_select_callback(choice)


def volume(project, track=0) -> float:
    return project.tracks[track].volume_effect.parameters[0]._base_value


def test_after_a_crash_the_unsaved_changes_are_recovered_and_undo_goes_back_to_the_file(project_dir):
    from mixlab import history as h
    ui = MixLabInterface(output="none")
    assert ui.load_project(project_dir / "test.mixlab")
    saved = volume(ui.project)
    ui.project.tracks[0].volume_effect.parameters[0]._base_value = saved - 6.0
    ui.project.dirty = True
    ui.history.note(ui.project)
    path = crashed(ui)

    again = MixLabInterface(output="none")
    try:
        assert again.load_project(project_dir / "test.mixlab")
        assert again.recovery_offered and "stopped unexpectedly" in again.status_message
        assert volume(again.project) == saved
        # (Enter: recover, as the question says)
        again.mode_manager.process_key('enter')
        assert volume(again.project) == saved - 6.0 and again.project.dirty
        assert again.status_message.startswith("Recovered the unsaved changes")
        assert again.history.steps[-1].say == "Recovered unsaved changes"
        h.undo(again)
        assert volume(again.project) == saved
        h.redo(again)
        # This session's now: written over as it goes, deleted when saved
        assert again.recovery.flush() and recovery.read(path)["pid"] == os.getpid()
        assert again.save_project()
        assert not path.exists()
        assert volume(Project.load(project_dir / "test.mixlab")) == saved - 6.0
    finally:
        again.controller.disconnect()


def test_unsaved_changes_left_for_later_or_discarded(project_dir):
    ui = MixLabInterface(output="none")
    assert ui.load_project(project_dir / "test.mixlab")
    ui.project.tracks[1].name = "Changed"
    ui.project.dirty = True
    ui.history.note(ui.project)
    path = crashed(ui)
    later = MixLabInterface(output="none")
    try:
        assert later.load_project(project_dir / "test.mixlab")
        chooses(later, "keep")
        assert "left for later" in later.status_message
        # (this session's changes do not write over it)
        later.project.tracks[0].name = "Other"
        later.project.dirty = True
        later.history.note(later.project)
        assert later.recovery.flush()
        assert recovery.read(path)["project"]["tracks"][2]["description"] == "Changed"
    finally:
        later.controller.disconnect()
    discard = MixLabInterface(output="none")
    try:
        assert discard.load_project(project_dir / "test.mixlab")
        chooses(discard, "discard")
        assert not path.exists() and discard.project.tracks[1].name != "Changed"
    finally:
        discard.controller.disconnect()


def test_leaving_mixlab_deletes_the_recovery_file_and_a_crash_does_not(project_dir):
    ui = MixLabInterface(output="none")
    assert ui.load_project(project_dir / "test.mixlab")
    ui.project.tracks[1].name = "Changed"
    ui.project.dirty = True
    ui.history.note(ui.project)
    assert ui.recovery.flush()
    path = recovery.recovery_path(ui.project.filepath)
    assert path.exists()
    # (run()'s end, after exit(): :quit! discards the changes)
    ui._leaving = True
    ui.recovery.close()
    ui.controller.disconnect()
    assert not path.exists()


@pytest.mark.parametrize("moved", [False, True])
def test_a_take_cut_short_by_a_crash_is_recovered_where_it_was_played(project_dir, moved):
    # (moved: the project's directory renamed after the crash, the take
    # in it found there)
    ui = MixLabInterface(output="none")
    ui.controller.input = "none"
    assert ui.load_project(project_dir / "test.mixlab")
    ui.select_track(0)
    ui.history.note(ui.project)
    ui.mode_manager.process_key('R')
    time.sleep(0.2)
    n = SR
    x = (0.3 * np.sin(2 * np.pi * 220 * np.arange(n) / SR)).astype(np.float32)
    t0 = time.monotonic_ns()
    for k in range(0, n, 4800):
        ui.controller.engine.push_input(x[k:k + 4800].tolist(), x[k:k + 4800].tolist(),
                                        t0 + k * 1_000_000_000 // SR)
    deadline = time.monotonic() + 3
    while not ui._take_noted and time.monotonic() < deadline:
        ui._note_take()
        time.sleep(0.05)
    take_file = ui.controller.recording["path"]
    time.sleep(1.3)                 # (given to the system: a second of it)
    path = crashed(ui)
    take = recovery.read(path)["take"]
    assert take["name"] == "Tone A take 1" and take["source"] == 1 and take["start"] > 0
    assert not os.path.isabs(take["file"])
    if moved:
        moved_dir = project_dir.with_name(project_dir.name + "-moved")
        project_dir.rename(moved_dir)
        project_dir = moved_dir
        path = project_dir / path.name
        take_file = str(project_dir / take["file"])

    again = MixLabInterface(output="none")
    try:
        assert again.load_project(project_dir / "test.mixlab")
        assert "take being recorded" in again.mode_manager.current_mode.title
        chooses(again, "recover")
        names = [t.name for t in again.project.tracks]
        assert names == ["Tone A", "Tone A take 1", "Tone B"], names
        new = again.project.tracks[1]
        assert new.file.endswith(os.path.basename(take_file))
        assert new.offset == pytest.approx(take["start"])
        assert "the take Tone A take 1" in again.status_message
        assert again.controller.get_length() > 0
        from mixlab.logger import get_logger
        said = " ".join(m.message for m in get_logger().messages[-3:])
        assert "Recovered the unsaved changes of" in said and str(path) in said
        assert f"Recovered take Tone A take 1: {take_file}, placed at" in said
    finally:
        again.controller.disconnect()


def test_the_writer_thread_ends_once_nothing_is_pending(tmp_path, quick):
    import threading
    r = recovery.Recovery()
    p = FakeProject(tmp_path / "song.mixlab")
    r.changed(p, state(1))
    assert any(t.name == "recovery" for t in threading.enumerate())
    assert r.flush()
    time.sleep(0.1)
    assert r._thread is None
    # (and again when a change comes)
    r.changed(p, state(2))
    assert r.flush() and recovery.read(tmp_path / ".song.mixlab.recover")["project"]["project"]["name"] == "v2"
    r.close()


def test_a_project_without_unsaved_changes_starts_no_writer(tmp_path, quick):
    r = recovery.Recovery()
    r.changed(FakeProject(tmp_path / "song.mixlab", dirty=False), state(1))
    assert r._thread is None
    # (a take under way is something to protect)
    r.take({"file": str(tmp_path / "t.flac"), "start": 1.0, "name": "Take 1",
            "stem": "Take ", "source": None})
    assert r._thread is not None and r.flush()
    assert recovery.read(tmp_path / ".song.mixlab.recover")["take"]["start"] == 1.0
    r.close()


def test_a_flac_take_cut_short_is_told_by_its_header_and_left_as_it_is(tmp_path):
    import soundfile as sf
    path = tmp_path / "take.flac"
    sf.write(str(path), np.zeros(4800, dtype=np.float32), SR, subtype="PCM_24")
    assert not recovery.flac_without_length(path)
    b = bytearray(path.read_bytes())
    b[21] &= 0xF0
    b[22:26] = bytes(4)
    path.write_bytes(bytes(b))
    assert recovery.flac_without_length(path)
    assert not recovery.flac_without_length(tmp_path / "none.flac")


def test_the_recovery_file_goes_where_the_project_was_when_it_changed(tmp_path, quick,
                                                                         monkeypatch):
    # (the state directory as it was at the change, not at the writing)
    r = recovery.Recovery()
    first = tmp_path / "first"
    monkeypatch.setenv("XDG_STATE_HOME", str(first))
    r.changed(FakeProject(None), state(1))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "second"))
    assert r.flush()
    assert (first / "mixlab" / f"untitled-{os.getpid()}.recover").exists()
    assert not (tmp_path / "second").exists()
    r.close()


def test_a_recovered_file_is_deleted_when_saved_even_before_it_is_written_over(project_dir):
    ui = MixLabInterface(output="none")
    assert ui.load_project(project_dir / "test.mixlab")
    ui.project.tracks[1].name = "Changed"
    ui.project.dirty = True
    ui.history.note(ui.project)
    path = crashed(ui)
    again = MixLabInterface(output="none")
    try:
        assert again.load_project(project_dir / "test.mixlab")
        chooses(again, "recover")
        # Saved at once, before this session wrote the file over
        assert again.save_project()
        assert not path.exists()
    finally:
        again.controller.disconnect()


def test_an_untitled_project_recovered_then_saved_is_not_offered_again(tmp_path, quick):
    old = recovery.state_dir() / "untitled-4194999.recover"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text(yaml.safe_dump({"format": "mixlab-recovery", "pid": 2 ** 22 + 12345,
                                   "written": "2026-12-01 10:00:00", "time": 0, "file": None,
                                   "project": {"format": "mixlab-project", "version": 2,
                                               "project": {"name": "Untitled",
                                                           "sample_rate": 48000},
                                               "tracks": []}}))
    ui = MixLabInterface(output="none")
    try:
        assert ui.offer_recovery(None)
        chooses(ui, "recover")
        assert ui.save_project(str(tmp_path / "saved.mixlab"))
        assert not old.exists() and recovery.untitled_left() == []
    finally:
        ui.controller.disconnect()


def test_two_mixlabs_do_not_both_take_the_same_recovery_file(tmp_path, quick):
    # The first to write claims it; the other's changes are not written
    # there (said once in the log)
    from mixlab.logger import get_logger
    p = FakeProject(tmp_path / "song.mixlab")
    path = tmp_path / ".song.mixlab.recover"
    a, b = recovery.Recovery(), recovery.Recovery()
    a.changed(p, state(1))
    assert a.flush()
    b.changed(p, state(2))
    assert b.flush()
    assert recovery.read(path)["project"]["project"]["name"] == "v1"
    assert path in a.ours() and path not in b.ours()
    assert "not protected against a crash" in get_logger().messages[-1].message
    b.close()
    assert path.exists()
    a.close()
    assert not path.exists()


def test_a_take_stays_protected_when_the_project_is_saved_during_it(project_dir):
    """Saved mid-take: the recovery file, gone with the save, is written
    again with the take (saving used to drop the take from it for good)"""
    ui = MixLabInterface(output="none")
    ui.controller.input = "none"
    assert ui.load_project(project_dir / "test.mixlab")
    ui.select_track(0)
    ui.history.note(ui.project)
    ui.mode_manager.process_key('R')
    time.sleep(0.2)
    n = SR
    x = (0.3 * np.sin(2 * np.pi * 220 * np.arange(n) / SR)).astype(np.float32)
    t0 = time.monotonic_ns()
    for k in range(0, n, 4800):
        ui.controller.engine.push_input(x[k:k + 4800].tolist(), x[k:k + 4800].tolist(),
                                        t0 + k * 1_000_000_000 // SR)
    deadline = time.monotonic() + 3
    while not ui._take_noted and time.monotonic() < deadline:
        ui._note_take()
        time.sleep(0.05)
    assert ui._take_noted
    assert ui.save_project()
    # (the ticker's next look notes it again)
    ui._note_take()
    path = crashed(ui)
    take = recovery.read(path)["take"]
    assert take["name"] == "Tone A take 1" and take["start"] > 0
