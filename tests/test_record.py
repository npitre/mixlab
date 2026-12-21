"""Recording takes (docs/technical/RECORDING_DESIGN.md), with a synthetic input: the
frames are given to it by the test, as an input stream would"""

import time

import numpy as np
import pytest
import soundfile as sf

from mixlab.interface import MixLabInterface

from helpers import SR


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    interface.controller.input = "none"
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    interface.controller.disconnect()


def sing(ui, seconds=0.5, freq=220.0):
    """Give the input `seconds` of a tone, as if played now"""
    n = int(SR * seconds)
    x = (0.3 * np.sin(2 * np.pi * freq * np.arange(n) / SR)).astype(np.float32)
    t0 = time.monotonic_ns()
    block = 4800
    for k in range(0, n, block):
        ui.controller.engine.push_input(x[k:k + block].tolist(), x[k:k + block].tolist(),
                                        t0 + k * 1_000_000_000 // SR)
    time.sleep(0.1)


def test_a_take_of_a_track_is_a_new_track_after_it_as_it_is(ui):
    """Shift+R on a track: the take goes to a new track right after it,
    "<name> take <n>", with its effects and their values (automations
    included) and its output; the track itself left as it is"""
    project, manager = ui.project, ui.mode_manager
    t1, t2 = project.tracks
    ui.select_track(0)
    ui.history.note(project)
    manager.process_key('R')
    assert ui.controller.recording is not None and ui.controller.is_playing
    assert ui._get_header_text().startswith(" RECORDING")
    assert ui.status_message.startswith("Recording Tone A take 1 from ")
    time.sleep(0.2)
    sing(ui)
    manager.process_key('R')
    assert ui.controller.recording is None and not ui.controller.is_playing
    assert project.tracks[0] is t1 and project.tracks[2] is t2 and t1.file == "a.wav"
    take = project.tracks[1]
    assert take.name == "Tone A take 1" and ui._get_current_track() is take
    assert take.file.startswith("takes/Tone-A-") and take.file.endswith(".flac")
    assert ui.status_message.startswith("Tone A take 1: ")
    x, sr = sf.read(str(project.filepath.parent / take.file))
    assert sr == SR and x.ndim == 1 and len(x) >= SR // 2 and np.abs(x).max() > 0.29
    assert 0.0 < take.offset < 2.0              # where it was played
    # Its effects, copies, their values with them (the marker's automation
    # of the volume too)
    assert [e.effect_id for e in take.effects] == [e.effect_id for e in t1.effects]
    assert all(a is not b for a, b in zip(take.effects, t1.effects))
    src, new = t1.volume_effect.parameters[0], take.volume_effect.parameters[0]
    assert [(a.marker, a.value) for a in new.automations] == \
        [(a.marker, a.value) for a in src.automations] and src.automations
    assert ui.controller.engine_index(take) is not None
    # A second take of it: "take 2"
    ui.select_track(0)
    manager.process_key('R')
    time.sleep(0.2)
    sing(ui)
    manager.process_key('R')
    # (after take 1: the series in order)
    assert project.tracks[1] is take and project.tracks[2].name == "Tone A take 2"
    # Undone: gone, the track as it was
    ui.history.note(project)
    manager.process_key('c-z')
    manager.process_key('c-z')
    assert [t.name for t in project.tracks] == ["Tone A", "Tone B"] and t1.file == "a.wav"


def test_on_the_mix_row_a_take_makes_a_new_track(ui):
    project, manager = ui.project, ui.mode_manager
    ui.select_track(ui.MIX)
    manager.process_key('R')
    assert ui.status_message.startswith("Recording Take 1 from ")
    time.sleep(0.2)
    sing(ui, freq=330.0)
    manager.process_key(' ')                  # Space ends it too
    assert len(project.tracks) == 3
    new = project.tracks[2]
    assert new.name == "Take 1" and new.file.startswith("takes/Take-")
    assert ui.controller.engine_index(new) == 2
    assert ui.status_message.startswith("Take 1: ")
    # (the next: Take 2, whatever the tracks' count)
    ui.select_track(ui.MIX)
    ui.finish_take({"path": str(project.filepath.parent / new.file), "start": 1.0,
                    "frames": SR, "track": None})
    assert project.tracks[-1].name == "Take 2"
    # A take of a take: the same series ("Take 3", "Bass take 2"), after it
    ui.select_track(len(project.tracks) - 1)
    second = project.tracks[-1]
    def take_of(source):
        return ui.take_track(ui.take_plan(source), source.file, source)
    second_take, _ = take_of(second)
    assert second_take.name == "Take 3"
    bass = project.tracks[0]
    first, _ = take_of(bass)
    again, _ = take_of(first)
    assert (first.name, again.name) == (f"{bass.name} take 1", f"{bass.name} take 2")
    # From take 1 again: take 3, after take 2 (the series' end)
    third, _ = take_of(first)
    names = [t.name for t in project.tracks]
    assert third.name == f"{bass.name} take 3"
    assert names[names.index(f"{bass.name} take 2") + 1] == third.name


def test_a_take_the_playback_ends_by_itself_is_placed(ui):
    # (as at the project's end: the input goes on, the writer ends the
    # take a moment after the playback stopped)
    project = ui.project
    ui.select_track(0)
    ui.mode_manager.process_key('R')
    time.sleep(0.2)
    sing(ui)
    ui.controller.engine.stop()
    time.sleep(0.3)
    sing(ui, seconds=0.2)
    time.sleep(0.3)
    assert ui.controller.recording is None
    assert project.tracks[1].file.startswith("takes/Tone-A-") and project.tracks[0].file == "a.wav"
    assert not ui._get_header_text().startswith(" RECORDING")


def test_a_take_goes_on_past_the_end_of_the_project(ui):
    # (playing goes on past the end while recording, until stopped; then
    # the end stops it again)
    ctl = ui.controller
    ui.select_track(0)
    ctl.seek(ctl.get_length() - 0.3)
    ui.mode_manager.process_key('R')
    time.sleep(0.8)
    assert ctl.recording is not None and ctl.is_playing
    assert ui._get_header_text().startswith(" RECORDING")
    ui.mode_manager.process_key('R')
    assert ctl.recording is None and not ctl.is_playing


def test_no_other_project_is_loaded_while_recording(ui):
    ui.select_track(0)
    ui.mode_manager.process_key('R')
    assert not ui.load_project(ui.project.filepath)
    assert ui.status_message.startswith("Recording: stop it first")
    ui.mode_manager.process_key('R')
    assert ui.load_project(ui.project.filepath)


def test_a_new_engine_takes_the_input_anew(ui):
    # (a project at another rate gets an engine of its own)
    ctl = ui.controller
    ui.select_track(0)
    ui.mode_manager.process_key('R')
    ui.mode_manager.process_key('R')
    old = ctl.engine
    ui.project.sample_rate = 32000 if SR != 32000 else 22050
    ctl.load_project(ui.project)
    assert ctl.engine is not old
    ui.mode_manager.process_key('R')
    assert ctl.recording is not None, ui.status_message
    ui.mode_manager.process_key('R')


def test_the_outputs_join_the_input_a_take_opens(ui, monkeypatch):
    """An input taken while stopped: the outputs opened anew after it,
    joining it (an output opened first plays later, unseen); taken while
    playing, the outputs are left alone"""
    ctl = ui.controller
    calls = []

    class Engine:
        def start_input(self, name):
            calls.append(("input", name))

        def output_running(self):
            return True
    playing = [False]
    # (the real engine back before the fixture closes it)
    real = ctl.engine
    ctl.engine = Engine()
    try:
        monkeypatch.setattr(type(ctl), "is_playing", property(lambda self: playing[0]))
        monkeypatch.setattr(ctl, "_stop_output", lambda: calls.append(("stop",)))
        monkeypatch.setattr(ctl, "_start_main", lambda target: calls.append(("start", target)))
        ctl.input, ctl._input_taken = "a microphone", None
        ctl._take_input()
        assert calls == [("input", "a microphone"), ("stop",), ("start", ctl._target)]
        calls.clear()
        ctl._take_input()
        assert calls == []                  # (taken already)
        ctl.input, playing[0] = "another", True
        ctl._take_input()
        assert calls == [("input", "another")]
    finally:
        ctl.engine, ctl._input_taken = real, None
        monkeypatch.undo()


def test_a_take_through_dropouts_says_where_and_how_long(ui):
    # (the engine's take, as it reports pauses: where, how long, seconds)
    from mixlab.logger import get_logger
    ui.select_track(ui.MIX)
    ui.finish_take({"path": str(ui.project.filepath.parent / "a.wav"), "start": 2.0,
                    "frames": SR, "track": None, "pauses": [(62.5, 0.25), (75.0, 0.032)]})
    assert ui.status_message.startswith("Take 1, with 2 dropouts at 1:02.500 (0.25 s), "
                                        "1:15.000 (0.03 s)")
    warnings = [m.message for m in get_logger().messages[-2:]]
    assert warnings[0].startswith("Take 1: the playback paused at 1:02.500 for 0.250 s")
    assert "1:15.000 for 0.032 s" in warnings[1]


def test_a_take_cut_short_by_a_full_disk_says_so(ui):
    # (the engine's take ended early: its error, what was written kept)
    from mixlab.logger import get_logger
    ui.select_track(ui.MIX)
    ui.finish_take({"path": str(ui.project.filepath.parent / "a.wav"), "start": 2.0,
                    "frames": SR * 3, "track": None, "pauses": [],
                    "error": "No space left on device (os error 28)"})
    assert ui.status_message == ("Take 1 stops at 0:05.000: it could not be written further "
                                 "(No space left on device (os error 28)). "
                                 "What was recorded before that is kept.")
    assert ui.project.tracks[-1].name == "Take 1"
    assert get_logger().messages[-1].message.startswith("Take 1: recording stopped at 0:05.000")


def test_recording_without_input_frames_records_nothing(ui):
    ui.select_track(0)
    ui.mode_manager.process_key('R')
    ui.mode_manager.process_key('R')
    assert ui.status_message == "Nothing recorded: the input gave nothing while playing"
    assert ui.project.tracks[0].file == "a.wav"


def test_find_offset_finds_a_shifted_copy():
    from mixlab.engine import find_offset
    rng = np.random.default_rng(1)
    mix = rng.standard_normal(SR * 3).astype(np.float32) * 0.2
    lead = SR
    for shift in (0, 1024, -37, 500):
        got = mix[lead + shift:lead + shift + SR]
        assert find_offset(got, mix, lead) == shift
        # (back louder, or softer, than it went)
        assert find_offset(4.0 * got, mix, lead) == shift
        assert find_offset(0.05 * got, mix, lead) == shift
    assert find_offset(np.zeros(SR), mix, lead) is None
    assert find_offset(rng.standard_normal(SR) * 0.2, mix, lead) is None
    # Through the air (an earbud by its microphone): back colored, under
    # the microphone's own noise, correlated about 0.2: found all the same
    colored = np.convolve(mix, [0.8, 0.3, -0.2, 0.1])[:len(mix)].astype(np.float32)
    for shift in (-1024, 300):
        got = 0.1 * colored[lead + shift:lead + shift + SR] + rng.standard_normal(SR) * 0.08
        assert find_offset(got, mix, lead) == shift
    # Inverted (a microphone often is), or with a room's echo half as
    # strong 3 ms after: found
    got = -0.5 * mix[lead + 200:lead + 200 + SR]
    assert find_offset(got, mix, lead) == 200
    echoed = mix + 0.5 * np.concatenate([np.zeros(144), mix[:-144]])
    got = echoed[lead - 300:lead - 300 + SR] + rng.standard_normal(SR) * 0.05
    assert find_offset(got, mix, lead) == -300
    # (the microphone's noise alone, or a little of it: nothing)
    for level in (0.003, 0.2):
        assert find_offset(rng.standard_normal(SR) * level, mix, lead) is None


def test_input_offsets_are_kept_per_input(tmp_path, monkeypatch):
    from mixlab.engine import input_offsets, save_input_offset
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert input_offsets() == {}
    save_input_offset("alsa_input.usb", -1024)
    save_input_offset("default", 12)
    assert input_offsets() == {"alsa_input.usb": -1024, "default": 12}


def test_a_project_not_found_is_a_new_one_so_named(tmp_path):
    """mixlab.py with a name not there: a new empty project, saved under
    that name only when saved"""
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    try:
        project = ui.new_project(tmp_path / "testproj.mixlab")
        assert project.name == "testproj" and not project.tracks
        assert list(tmp_path.iterdir()) == []
        assert ui.save_project()
        assert [p.name for p in tmp_path.iterdir()] == ["testproj.mixlab"]
    finally:
        ui.controller.disconnect()


def test_a_take_in_a_project_with_no_tracks_yet(tmp_path):
    """A new project, nothing in it: Shift+R records all the same (playing
    goes on past the end, silence), the take its first track"""
    ui = MixLabInterface(output="none")
    ui.controller.input = "none"
    try:
        project = ui.new_project(tmp_path / "song.mixlab")
        assert project.sample_rate == 48000
        manager = ui.mode_manager
        manager.process_key('R')
        assert ui.controller.recording is not None and ui.controller.is_playing
        time.sleep(0.3)
        n = 48000
        x = (0.3 * np.sin(2 * np.pi * 220 * np.arange(n) / 48000)).astype(np.float32)
        t0 = time.monotonic_ns()
        for k in range(0, n, 4800):
            ui.controller.engine.push_input(x[k:k + 4800].tolist(), x[k:k + 4800].tolist(),
                                            t0 + k * 1_000_000_000 // 48000)
        time.sleep(1.2)
        assert ui.controller.is_playing      # (past the end: still going)
        manager.process_key('R')
        assert ui.controller.recording is None and not ui.controller.is_playing
        assert [t.name for t in project.tracks] == ["Take 1"]
        take = project.tracks[0]
        y, sr = sf.read(str(tmp_path / take.file))
        assert sr == 48000 and len(y) >= 48000 and np.abs(y).max() > 0.29
        # (nothing written but the take, until saved)
        assert sorted(p.name for p in tmp_path.iterdir()) == ["takes"]
    finally:
        ui.controller.disconnect()


def test_a_take_after_playing_to_the_end(tmp_path):
    """No project: a take; played to the end; Shift+R there records (the
    engine said it played, a command pending, and was not told to)"""
    ui = MixLabInterface(output="none")
    ui.controller.input = "none"
    manager, ctl = ui.mode_manager, ui.controller

    def sing():
        n = 48000
        x = (0.3 * np.sin(2 * np.pi * 220 * np.arange(n) / 48000)).astype(np.float32)
        t0 = time.monotonic_ns()
        for k in range(0, n, 4800):
            ctl.engine.push_input(x[k:k + 4800].tolist(), x[k:k + 4800].tolist(),
                                  t0 + k * 1_000_000_000 // 48000)
        time.sleep(1.0)
    try:
        import os
        os.chdir(tmp_path)
        manager.process_key('R')
        time.sleep(0.3)
        sing()
        manager.process_key(' ')
        assert [t.name for t in ui.project.tracks] == ["Take 1"]
        manager.process_key(' ')
        time.sleep(2.0)
        assert not ctl.is_playing and ui.status_message == "End of project reached"
        manager.process_key('R')
        time.sleep(0.3)
        assert ctl.is_playing
        sing()
        manager.process_key(' ')
        assert [t.name for t in ui.project.tracks] == ["Take 1", "Take 2"]
        assert ui.status_message.startswith("Take 2: ")
    finally:
        ctl.disconnect()


def test_a_take_is_shown_while_recorded_its_effects_from_the_track_selected_then(ui):
    """While recording: a row where the take will go, its name, the
    input's meter; ending: the new track there, its effects from the
    track selected then (the Mix row: the built-in ones only)"""
    from helpers import shown
    from mixlab.modes.track import TracksView
    project, manager = ui.project, ui.mode_manager
    t1, t2 = project.tracks
    view = TracksView(ui)
    manager.replace_mode(view)
    ui.select_track(0)
    manager.process_key('R')
    time.sleep(0.2)
    sing(ui)
    ui._recording_status()
    lines, cursor = shown(view)
    i = next(k for k, line in enumerate(lines) if "Tone A take 1" in line)
    assert lines[i].startswith("> rec") and lines[i].endswith("recording")
    assert "Tone A" in lines[i - 1] and "-inf" not in lines[i]
    # (selected: the cursor on it, for a braille display; Up/Down through it)
    assert cursor == i and ui._get_current_track() is None
    manager.process_key('up')
    assert ui._get_current_track() is t1
    manager.process_key('down')
    assert ui.on_take_row and ui.status_message == "Tone A take 1: recording"
    manager.process_key('down')
    assert ui._get_current_track() is t2
    manager.process_key('up')
    assert ui.on_take_row
    # Tone B selected as it ends (only the built-in effects): as it
    ui.select_track(1)
    manager.process_key('R')
    take = project.tracks[1]
    assert take.name == "Tone A take 1" and project.tracks == [t1, take, t2]
    assert [e.name for e in take.effects] == [e.name for e in t2.effects]
    assert not any(" rec " in line[:6] for line in shown(view)[0])
    # Still on its row as it ends: as Tone A, recorded from (its filters)
    ui.select_track(0)
    manager.process_key('R')
    time.sleep(0.2)
    sing(ui)
    assert ui.on_take_row
    manager.process_key('R')
    again = project.tracks[2]
    assert again.name == "Tone A take 2"
    assert [e.name for e in again.effects] == [e.name for e in t1.effects]
    # The Mix row as it ends: the built-in effects only
    ui.select_track(0)
    manager.process_key('R')
    time.sleep(0.2)
    sing(ui)
    ui.select_track(ui.MIX)
    manager.process_key('R')
    plain = project.tracks[3]
    assert plain.name == "Tone A take 3" and all(e.is_builtin for e in plain.effects)


def test_a_new_take_is_a_flac_file_of_a_number_no_take_has(tmp_path):
    from types import SimpleNamespace

    from mixlab.interface import MixLabInterface
    ui = SimpleNamespace(project=SimpleNamespace(filepath=tmp_path / "song.mixlab"))
    (tmp_path / "takes").mkdir()
    (tmp_path / "takes" / "Voice-1.wav").write_bytes(b"")     # (from before FLAC takes)
    (tmp_path / "takes" / "Voice-2.flac").write_bytes(b"")
    assert MixLabInterface._take_path(ui, "Voice") == tmp_path / "takes" / "Voice-3.flac"


def test_a_flac_take_cut_short_shows_its_details_without_a_length(tmp_path):
    # (libFLAC writes the length when it finishes: a crash leaves 0, which
    # libsndfile takes for a length it does not know)
    from mixlab.modes.track import file_details
    path = tmp_path / "cut.flac"
    sf.write(str(path), np.zeros(48000, dtype=np.float32), 48000, subtype="PCM_24")
    b = bytearray(path.read_bytes())
    b[21] &= 0xF0
    b[22:26] = bytes(4)
    path.write_bytes(bytes(b))
    assert file_details(str(path)) == "FLAC, 24-bit, 48000 Hz, mono"


def test_leaving_is_refused_while_recording(ui, monkeypatch):
    """q, :quit!, :q! and :x leave nothing behind mid-take: refused, said
    (leaving would drop the take and its recovery record)"""
    from mixlab.commands import CommandRegistry
    left = []
    monkeypatch.setattr(ui.terminal, "exit", lambda: left.append(True))
    ui.controller.recording = {"path": "x.flac", "track": None}
    try:
        assert ui.quit() and not left
        for name in ("quit!", "q!", "x"):
            CommandRegistry(ui).execute(name)
        assert not left and not ui._leaving
        assert "stop the take first" in ui.status_message
    finally:
        ui.controller.recording = None
    CommandRegistry(ui).execute("quit!")
    assert left
