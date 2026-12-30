# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recording takes (docs/technical/RECORDING_DESIGN.md), with a synthetic input: the
frames are given to it by the test, as an input stream would"""

import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from mixlab.interface import MixLabInterface

from helpers import SR, sing, wait_for


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    interface.controller.input = "none"
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    interface.controller.disconnect()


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
    sing(ui)
    manager.process_key('R')
    assert ui.controller.recording is None and not ui.controller.is_playing
    assert project.tracks[0] is t1 and project.tracks[2] is t2 and t1.file == "a.wav"
    take = project.tracks[1]
    assert take.name == "Tone A take 1" and ui._get_current_track() is take
    assert take.file.startswith("takes/Tone-A-") and take.file.endswith(".flac")
    assert ui.status_message.startswith("Tone A take 1: ")
    x, sr = sf.read(str(project.filepath.parent / take.file))
    assert sr == SR and x.ndim == 2 and len(x) >= SR // 2 and np.abs(x).max() > 0.29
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
    sing(ui)
    ui.controller.engine.stop()
    time.sleep(0.3)
    sing(ui, seconds=0.2)
    time.sleep(0.3)
    assert ui.controller.recording is None
    assert project.tracks[1].file.startswith("takes/Tone-A-") and project.tracks[0].file == "a.wav"
    assert not ui._get_header_text().startswith(" RECORDING")


@pytest.mark.parametrize("channels", [1, 2, None])
def test_a_take_is_mono_from_one_channel_else_stereo(ui, monkeypatch, channels):
    """(None: PipeWire does not say)  Stereo: each side its own"""
    from mixlab import engine
    ctl = ui.controller
    ui.select_track(0)
    # (an input named, taken as the synthetic one)
    monkeypatch.setattr(engine, "input_channels", lambda name: channels)
    monkeypatch.setattr(ctl, "_take_input", lambda: ctl.engine.start_input(None))
    ctl.input = "line"
    ui.mode_manager.process_key('R')
    sing(ui, right=0.5)
    ui.mode_manager.process_key('R')
    x, _ = sf.read(str(ui.project.filepath.parent / ui.project.tracks[1].file), always_2d=True)
    assert len(x) > 0.3 * SR
    assert list(abs(x).max(axis=0)) == pytest.approx([0.3] if channels == 1 else [0.3, 0.15], abs=1e-3)


@pytest.mark.parametrize("how", ["backward", "backward, paused", "slow", "repeating"])
def test_a_take_started_backward_slow_or_repeating_plays_plainly(ui, how):
    """Those left first, said while the take starts: it held nothing, or
    ended where the passage started over"""
    ctl, key = ui.controller, ui.mode_manager.process_key
    ui.select_track(0)
    if how == "slow":
        key('c-left')
        assert ui.speed < 1.0
    elif how == "repeating":
        ctl.repeat_play(2.0, 2.3)
        wait_for(lambda: ctl.repeating)
    else:
        key(' ')
        wait_for(lambda: ctl.current_position > 1.0)
        key('backspace')
        # (until heard: it is said to play backward as soon as asked)
        top = ctl.current_position
        wait_for(lambda: ctl.is_reversing and ctl.current_position < top - 0.1)
        if "paused" in how:
            key(' ')
    # (paused, the engine is forward again a moment later: nothing to say)
    said = {"slow": " (speed back to 1x)", "repeating": " (repeat off)",
            "backward": " (playing forward)"}.get(how, "")
    key('R')
    # ("Recording Tone A take 1 from...", or already "Recording: 0 s...")
    assert ui.status_message.startswith("Recording") and said in ui.status_message
    assert ui.speed == 1.0 and not ctl.repeating and ctl.is_playing and not ctl.is_reversing
    sing(ui)
    time.sleep(0.5)
    assert ctl.recording is not None and said in ui.status_message
    key('R')
    take = ui.project.tracks[1]
    x, _ = sf.read(str(ui.project.filepath.parent / take.file))
    assert take.name == "Tone A take 1" and len(x) == pytest.approx(0.5 * SR, abs=0.1 * SR)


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


def test_only_keys_that_leave_the_playback_alone_work_while_recording(ui):
    """Whatever would end the take or change what is played along with
    waits: seeks, a repeat, backward, another speed, a solo, the probe,
    the tracks' own edits (the engine given them again), undo"""
    from mixlab.modes.effect import EffectListMode
    from mixlab.modes.marker import MarkersView
    from mixlab.modes.track import TracksView
    ctl, manager, project = ui.controller, ui.mode_manager, ui.project
    ui.select_track(0)
    manager.process_key('=')            # (something to undo)
    manager.process_key('R')
    sing(ui)
    take = ctl.recording
    data, speed = project.to_data(), ui.speed
    waits = "Recording: this key does nothing"
    def refused(*keys):
        for key in keys:
            ui.status_message = ""
            before = ctl.current_position
            manager.process_key(key)
            assert ui.status_message.startswith(waits), key
            assert 0 <= ctl.current_position - before < 0.5, key
    everywhere = ['insert', 'delete', 'home', 'end', 'pageup', 'pagedown', 'tab', 's-tab',
                  '0', '1', 'g', 'r', ',', '.', 'backspace', 'c-left', 'c-right', 'c-up',
                  'c-down', 's', 'p', 'M', 'c-z', 'c-y', 'a', 'd', 'D', 'enter', ':', 'q',
                  's-up', 's-down', 'A', 'S', 'U', 'X', 'E', 'L', *'FGHVBN']
    ui.select_track(0)
    refused(*everywhere)
    assert isinstance(manager.current_mode, TracksView) and len(manager.mode_stack) == 1
    # The markers: Up/Down would go there; the views change
    manager.process_key('right')
    assert isinstance(manager.current_mode, MarkersView)
    refused('up', 'down', 'f', *everywhere)
    assert project.to_data() == data and ui.speed == speed and not ui.probing
    # (said long enough to be read, then the progress again)
    ui._recording_status()
    assert ui.status_message.startswith(waits)
    ui._said_at -= ui.SAID_FOR
    ui._recording_status()
    assert ui.status_message.startswith("Recording: ") and "input" in ui.status_message
    # What does work: the levels, the mute, a marker here, the help
    from mixlab.keyboard import marker_key
    manager.process_key('left')
    volume, markers = project.tracks[0].volume, len(project.markers)
    for key in ('=', 'm', 'l', marker_key(), '?', 'down', 'escape', 'down', 'up'):
        manager.process_key(key)
        assert not ui.status_message.startswith(waits), key
    assert project.tracks[0].volume == volume + 1 and project.tracks[0].mute
    assert len(project.markers) == markers + 1
    assert isinstance(manager.current_mode, TracksView)
    sing(ui, seconds=0.2)
    assert ctl.recording is take and ctl.is_playing
    manager.process_key('R')
    assert ctl.recording is None and project.tracks[1].name == "Tone A take 1"
    # Over: the keys work again
    manager.process_key('home')
    assert not ui.status_message.startswith(waits)
    # In a track's screen: Up/Down go through its lines, Left leaves it
    manager.process_key('enter')
    assert isinstance(manager.current_mode, EffectListMode)
    manager.process_key('R')
    refused('enter', 'x', '[', 'd', 'a')
    for key in ('up', 'down', 'left'):
        manager.process_key(key)
        assert not ui.status_message.startswith(waits), key
    assert isinstance(manager.current_mode, TracksView)
    manager.process_key(' ')
    assert ctl.recording is None


def test_the_probe_stays_where_it_is_while_recording(ui):
    ui.select_track(0)
    ui.mode_manager.process_key('p')
    at = ui.controller.probe
    assert at is not None
    ui.mode_manager.process_key('R')
    for key in ('down', 'down', 'up'):
        ui.mode_manager.process_key(key)
        assert ui.controller.probe == at
    ui.mode_manager.process_key('R')
    assert ui.controller.recording is None and ui.probing


def test_a_take_waits_for_what_is_being_adjusted(ui):
    """(its keys, Enter and ESC, would wait for the end of the take)"""
    from mixlab.modes.marker import MarkerTuneMode
    ui.mode_manager.push_mode(MarkerTuneMode(ui, ui.project.markers[1]))
    ui.mode_manager.process_key('R')
    assert ui.controller.recording is None and ui.status_message.startswith("Finish this first")
    ui.mode_manager.process_key('escape')


def test_remote_control_leaves_a_take_alone(ui):
    from mixlab.control import ControlServer, RemoteError
    server = ControlServer(ui)
    ui.select_track(0)
    ui.mode_manager.process_key('R')
    for request in ({"op": "seek", "time": 1}, {"op": "stop"}, {"op": "pause"}, {"op": "undo"},
                    {"op": "command", "name": "stop"}, {"op": "py", "code": "1"}):
        with pytest.raises(RemoteError, match="recording a take"):
            server.handle(request)
    assert ui.controller.recording is not None and server.handle({"op": "state"})["playing"]
    server.handle({"op": "panic"})
    assert ui.controller.recording is None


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
    joining it (an output opened first plays later, unseen); taken
    while playing, the outputs are left alone"""
    ctl = ui.controller
    calls = []

    class Engine:
        def start_input(self, name, apart=False):
            calls.append(("input", name) + (("apart",) if apart else ()))

        def output_running(self):
            return True

        def output_latency(self):
            calls.append(("latency",))
            return None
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
        # On the card of every output: on its own clock, the outputs left
        # alone (see one_clock); no longer so, taken again as before
        calls.clear()
        ctl.input, playing[0] = "alone", False
        apart = [True]
        monkeypatch.setattr(ctl, "_apart", lambda: apart[0])
        ctl._take_input()
        ctl._take_input()
        assert calls == [("input", "alone", "apart")]
        calls.clear()
        apart[0] = False
        ctl._take_input()
        assert calls == [("input", "alone"), ("stop",), ("start", ctl._target)]
    finally:
        ctl.engine, ctl._input_taken = real, None
        monkeypatch.undo()


def test_an_input_on_the_outputs_card_has_its_own_clock(ui, monkeypatch):
    """One card, one clock: the input is not made to follow the outputs';
    but with an output on another card, a monitor track on, or HDMI (the
    screen's clock), it is"""
    from types import SimpleNamespace as Device
    from mixlab import devices
    from mixlab.engine import one_clock
    outputs = [Device(name="usb", card=3, default=True), Device(name="other", card=4, default=False),
               Device(name="sound.hdmi", card=5, default=False),
               Device(name="virtual", card=None, default=False)]
    inputs = [Device(name="usb-mic", card=3, default=False), Device(name="mic", card=5, default=True),
              Device(name="virtual-mic", card=None, default=False)]
    monkeypatch.setattr(devices, "scan", lambda *_: (outputs, inputs))
    assert one_clock("usb-mic", ["usb"]) and one_clock("usb-mic", ["", "usb"])
    assert not one_clock("usb-mic", ["usb", "other"]) and not one_clock("", ["usb"])
    assert not one_clock("mic", ["sound.hdmi"]) and not one_clock("virtual-mic", ["virtual"])
    assert not one_clock("usb.monitor", ["usb"]) and not one_clock("usb-mic", [])
    ctl = ui.controller
    ctl.input = "usb-mic"
    monkeypatch.setattr(ctl, "_target", "usb")
    assert ctl._apart()
    monkeypatch.setattr(ctl, "_given", [0, ("device", "other")])
    assert not ctl._apart()
    monkeypatch.setattr(ctl, "_given", [0, ("device", "usb")])
    assert ctl._apart()
    monkeypatch.setattr(ctl, "monitoring", lambda: object())
    assert not ctl._apart()
    ctl.input = "none"


def test_a_take_through_dropouts_says_where_and_how_long(ui):
    # (the engine's take, as it reports pauses: where, how long, seconds)
    from mixlab.logger import get_logger
    ui.select_track(ui.MIX)
    ui.finish_take({"path": str(ui.project.filepath.parent / "a.wav"), "start": 2.0,
                    "frames": SR, "track": None, "pauses": [(62.5, 0.25), (75.0, 0.032)]})
    assert ui.status_message.startswith("Take 1, with 2 dropouts at 1:02.500 (0.250 s), "
                                        "1:15.000 (0.032 s)")
    warnings = [m.message for m in get_logger().messages[-2:]]
    assert warnings[0].startswith("Take 1: the sound was interrupted at 1:02.500 for 0.250 s")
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
        sing(ui, 1.0)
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


def test_a_take_waits_for_the_latency_of_an_output_just_opened(ui):
    """The input taken, the outputs are opened anew: their latency grows
    over the first cycles, and a take begun meanwhile was placed by
    positions that then slipped back (it ended at once).  The latency is
    waited for: held for LATENCY_HELD_SECONDS, however it grew before."""
    ctl = ui.controller

    class Growing:
        """An output whose latency grows for 150 ms, then holds"""
        def __init__(self):
            self.t0 = time.monotonic()
            self.asked = 0

        def output_latency(self):
            self.asked += 1
            age = time.monotonic() - self.t0
            return 0.0 if age < 0.03 else 0.023 if age < 0.09 else 0.044 if age < 0.15 else 0.055

    real, ctl.engine = ctl.engine, Growing()
    try:
        t0 = time.monotonic()
        ctl._await_output_latency()
        waited = time.monotonic() - t0
        assert 0.15 + ctl.LATENCY_HELD_SECONDS <= waited < ctl.LATENCY_WAIT_SECONDS
        # A latency that never holds is not waited for longer than that

        class Restless:
            def output_latency(self):
                return time.monotonic()

        ctl.engine = Restless()
        t0 = time.monotonic()
        ctl._await_output_latency()
        assert ctl.LATENCY_WAIT_SECONDS <= time.monotonic() - t0 < ctl.LATENCY_WAIT_SECONDS + 0.2
        # No latency (the silent output): no wait

        class Silent:
            def output_latency(self):
                return None

        ctl.engine = Silent()
        t0 = time.monotonic()
        ctl._await_output_latency()
        assert time.monotonic() - t0 < 0.05
    finally:
        ctl.engine = real


def test_a_take_after_playing_to_the_end(tmp_path, monkeypatch):
    """No project: a take; played to the end; Shift+R there records (the
    engine said it played, a command pending, and was not told to)"""
    ui = MixLabInterface(output="none")
    ui.controller.input = "none"
    manager, ctl = ui.mode_manager, ui.controller
    try:
        monkeypatch.chdir(tmp_path)
        manager.process_key('R')
        sing(ui, 1.0)
        time.sleep(1.0)
        manager.process_key(' ')
        assert [t.name for t in ui.project.tracks] == ["Take 1"]
        manager.process_key(' ')
        wait_for(lambda: ui.status_message == "End of project reached")
        assert not ctl.is_playing and ui.status_message == "End of project reached"
        manager.process_key('R')
        time.sleep(0.3)
        assert ctl.is_playing
        sing(ui, 1.0)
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
    sing(ui)
    assert ui.on_take_row
    manager.process_key('R')
    again = project.tracks[2]
    assert again.name == "Tone A take 2"
    assert [e.name for e in again.effects] == [e.name for e in t1.effects]
    # The Mix row as it ends: the built-in effects only
    ui.select_track(0)
    manager.process_key('R')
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


def test_the_outputs_latency_is_waited_for_whatever_opened_them(ui, monkeypatch):
    """Just before the take: opened by its input, by a monitor track turned
    on for it (after the input was taken), or with the project"""
    ctl = ui.controller
    waited = []
    monkeypatch.setattr(ctl, "_await_output_latency",
                        lambda: waited.append(ctl.engine.output_running()))
    ctl._start_main(ctl._target)
    ui.record_toggle()
    assert waited == [True] and ctl.recording is not None
    ui.record_toggle()
    ui.record_toggle()
    assert waited == [True]         # (open since)
    ui.record_toggle()


def test_a_take_ends_from_the_help_and_leaves_the_solo_alone(ui):
    ctl, keys = ui.controller, ui.mode_manager
    first, second = ui.project.tracks[:2]
    ui.select_track(0)
    ctl.solo_track(first, True)
    for key in ('R', ' '):
        ui.record_toggle()
        assert ctl.recording is not None
        ui.select_track(1)
        assert first.solo and not second.solo
        keys.process_key('?')
        keys.process_key(key)
        assert ctl.recording is None
        keys.process_key('escape')


def test_no_take_while_a_device_is_adjusted(ui):
    from mixlab.widgets.value_adjust import ValueAdjustMode
    mode = ValueAdjustMode.__new__(ValueAdjustMode)
    ui.mode_manager.mode_stack.append(mode)
    try:
        ui.record_toggle()
        assert ui.controller.recording is None and "Finish this first" in ui.status_message
    finally:
        ui.mode_manager.mode_stack.remove(mode)


def test_an_input_that_fails_is_taken_anew_next(ui, monkeypatch):
    ctl = ui.controller
    ctl._take_input()
    assert ctl._input_taken == "none"
    real = ctl.engine

    class Refusing:
        def __getattr__(self, name):
            return getattr(real, name)

        def start_input(self, *_):
            raise RuntimeError("no such device")
    ctl.engine = Refusing()
    try:
        ctl.input = "gone"
        ui.record_toggle()
        assert ui.status_message == "Cannot record: no such device"
    finally:
        ctl.engine, ctl.input = real, "none"
    assert ctl._input_taken is None
    ui.record_toggle()
    assert ctl.recording is not None
    ui.record_toggle()


def test_a_take_that_cannot_be_written_says_why(ui, monkeypatch):
    ctl = ui.controller
    path = Path(ui.project.filepath).parent / "no-such" / "take.flac"
    monkeypatch.setattr(ui, "_take_path", lambda name: path)
    monkeypatch.setattr(Path, "mkdir", lambda *a, **k: None)
    ui.record_toggle()
    sing(ui, 1.0)
    deadline = time.monotonic() + 5
    while ctl._take_pending() and time.monotonic() < deadline:
        time.sleep(0.05)
    ui.record_toggle(ended=True)
    # (or as the log's error shown, when it comes after)
    assert ui.status_message.startswith(("Recording failed: ", "Error: Recording: "))
    assert "take.flac" in ui.status_message
    assert ui.take_row is None and ctl.recording is None
    ctl.pause()
