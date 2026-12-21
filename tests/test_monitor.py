"""Monitor tracks (docs/technical/RECORDING_DESIGN.md, monitoring): the input heard
as it comes in through a track, Shift+M; with the tests' synthetic input"""

import pytest

from mixlab.interface import MixLabInterface
from mixlab.project import Project


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    interface.controller.input = "none"
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    interface.controller.disconnect()


def test_shift_m_makes_a_monitor_track_from_the_track_selected(ui):
    """After the track, named after it, its effects copied, on: the
    engine plays it (live), the input taken; selected"""
    project, ctl = ui.project, ui.controller
    t1 = project.tracks[0]
    ui.select_track(0)
    ui.mode_manager.process_key('M')
    mon = project.tracks[1]
    assert mon.is_monitor and mon.monitor and mon.input == "none"
    assert mon.name == "Tone A monitor" and mon.file is None
    assert [e.effect_id for e in mon.effects] == [e.effect_id for e in t1.effects]
    assert ui._get_current_track() is mon
    assert ctl.monitoring() is mon and ctl.engine_index(mon) is not None
    assert ctl._input_taken == "none"
    assert ui.status_message.startswith("Tone A monitor: monitoring ")
    assert project.file_tracks == [t1, project.tracks[2]]
    # Shift+M on it: off, out of the engine, the input let go
    ui.mode_manager.process_key('M')
    assert not mon.monitor and ctl.monitoring() is None
    assert ctl.engine_index(mon) is None and ctl._input_taken is None
    assert ui.status_message == "Tone A monitor: monitoring off"
    # and on again
    ui.mode_manager.process_key('M')
    assert mon.monitor and ctl.engine_index(mon) is not None


def test_one_monitor_track_on_at_a_time(ui):
    project = ui.project
    ui.select_track(0)
    ui.mode_manager.process_key('M')
    first = project.tracks[1]
    ui.select_track(2)
    ui.mode_manager.process_key('M')
    second = project.tracks[3]
    assert second.is_monitor and second.monitor and not first.monitor
    assert ui.controller.monitoring() is second


def test_on_the_mix_row_a_monitor_track_at_the_end(ui):
    project = ui.project
    ui.select_track(ui.MIX)
    ui.mode_manager.process_key('M')
    mon = project.tracks[-1]
    assert mon.is_monitor and mon.name == "Monitor"
    assert all(e.is_builtin for e in mon.effects)


def test_a_monitor_track_is_saved_and_loaded_off_and_muted(ui, project_dir):
    project = ui.project
    ui.select_track(0)
    ui.mode_manager.process_key('M')
    mon = project.tracks[1]
    assert not mon.mute
    project.save(project_dir / "test.mixlab")
    text = (project_dir / "test.mixlab").read_text()
    assert "input: none" in text and "monitor: 'on'" in text and "file: null" not in text
    loaded = Project.load(project_dir / "test.mixlab")
    again = loaded.tracks[1]
    assert again.is_monitor and again.input == "none" and again.name == "Tone A monitor"
    assert not again.monitor and again.mute and again.saved_monitor
    assert loaded.engine_tracks == loaded.file_tracks


def test_undo_turns_a_monitor_track_back_on_and_d_deletes_it(ui):
    project, ctl, manager = ui.project, ui.controller, ui.mode_manager
    ui.select_track(0)
    ui.history.note(project)
    manager.process_key('M')
    mon = project.tracks[1]
    manager.process_key('M')
    assert not mon.monitor and ctl._input_taken is None
    manager.process_key('c-z')
    mon = project.tracks[1]
    assert mon.monitor and ctl.monitoring() is mon and ctl._input_taken == "none"
    assert ctl.engine_index(mon) is not None
    # d deletes it, as any track: the input let go
    ui.select_track(1)
    manager.process_key('d')
    manager.process_key('d')
    assert not project.monitor_tracks and ctl.monitoring() is None
    assert ctl._input_taken is None


def test_no_monitor_track_from_a_bus_nor_while_recording(ui):
    from mixlab.project import Track
    project, ctl = ui.project, ui.controller
    bus = Track("Reverb", None, bus=True)
    bus.ensure_builtin_effects()
    project.add_track(bus)
    ctl.add_track(bus)
    ui.select_track(len(project.tracks) - 1)
    ui.mode_manager.process_key('M')
    assert not project.monitor_tracks and "is a bus" in ui.status_message
    ui.select_track(0)
    ui.mode_manager.process_key('R')
    ui.mode_manager.process_key('M')
    assert not project.monitor_tracks and ui.status_message == "Recording: stop it first"
    ui.mode_manager.process_key('R')


def test_a_monitor_tracks_details_its_input_and_state(ui):
    """Name, Input, Monitor, Output, Mute, Solo; Enter on Monitor turns it
    on or off; no file, no offset"""
    from helpers import details
    project = ui.project
    ui.select_track(0)
    ui.mode_manager.process_key('M')
    mon = project.tracks[1]
    info = details(ui, 1)
    assert info.details.rows() == ("name", "input", "monitor", "mute", "solo")
    text = "\n".join("".join(t for _, t in line)
                     for region in info.view().regions for line in region.lines)
    assert "Input" in text and "Monitor" in text and "File" not in text
    info.details.selected_idx = 2
    ui.mode_manager.process_key('enter')
    assert not mon.monitor and ui.status_message == "Tone A monitor: monitoring off"
    ui.mode_manager.process_key('f')
    assert "no file to offset" in ui.status_message


def test_a_take_from_a_monitor_track_goes_right_above_it(ui):
    """Shift+R on a monitor track: its input recorded, the take shown
    above it while recorded, then a track there with the monitor track's
    effects and output ("Tone A take 1" from "Tone A monitor"); the
    monitor track right under it, selected, still on"""
    import time
    from test_record import sing
    project, ctl, manager = ui.project, ui.controller, ui.mode_manager
    ui.select_track(0)
    manager.process_key('M')
    mon = project.tracks[1]
    mon.volume_effect.parameters[0]._base_value = -6.0
    manager.process_key('R')
    assert ctl.recording is not None and ui.take_row["name"] == "Tone A take 1"
    assert ui.take_row_after() == 0          # (shown right above it)
    time.sleep(0.2)
    sing(ui)
    manager.process_key('R')
    assert ctl.recording is None
    take = project.tracks[1]
    assert take.name == "Tone A take 1" and not take.is_monitor and take.file
    assert project.tracks[2] is mon and mon.monitor and ctl.monitoring() is mon
    assert ui._get_current_track() is mon
    assert take.volume_effect.parameters[0]._base_value == -6.0
    assert ctl._input_taken == "none"
    # Again: "take 2", above it too
    manager.process_key('R')
    time.sleep(0.2)
    sing(ui)
    manager.process_key('R')
    assert [t.name for t in project.tracks[1:4]] == \
        ["Tone A take 1", "Tone A take 2", "Tone A monitor"]


def test_shift_r_on_a_monitor_track_off_turns_it_on(ui):
    project, manager = ui.project, ui.mode_manager
    ui.select_track(0)
    manager.process_key('M')
    manager.process_key('M')
    mon = project.tracks[1]
    assert not mon.monitor
    manager.process_key('R')
    assert mon.monitor and ui.controller.recording is not None
    manager.process_key('R')


def test_small_cycles_while_a_monitor_track_is_on(ui):
    """On (muted too): the streams ask for small cycles; off: as usual"""
    ctl, manager = ui.controller, ui.mode_manager
    assert ctl._frames == ctl.NORMAL_FRAMES
    ui.select_track(0)
    manager.process_key('M')
    assert ctl._frames == ctl.MONITOR_FRAMES
    manager.process_key('m')
    assert ctl._frames == ctl.MONITOR_FRAMES
    manager.process_key('M')
    assert ctl._frames == ctl.NORMAL_FRAMES


def test_ctrl_space_stops_everything_undo_brings_monitoring_back_muted(ui):
    """Anywhere, even typing: the take ended and kept, the playback
    stopped, the monitor track off; Ctrl+Z: on again, muted"""
    import time
    from test_record import sing
    project, ctl, manager = ui.project, ui.controller, ui.mode_manager
    ui.select_track(0)
    ui.history.note(project)
    manager.process_key('M')
    mon = project.tracks[1]
    assert mon.monitor and not mon.mute
    manager.process_key('R')
    time.sleep(0.2)
    sing(ui)
    # (typing a name: the key still stops everything)
    ui.prompt_text("Name", lambda t: None, prompt="Name: ")
    manager.process_key('c-@')
    assert ctl.recording is None and not ctl.is_playing
    assert not mon.monitor and ctl.monitoring() is None and ctl._input_taken is None
    assert project.tracks[1].name == "Tone A take 1"       # (the take kept)
    assert ui.status_message == ("Stopped: recording (the take kept), playback, monitoring of "
                                 "Tone A monitor (Ctrl+Z: back on, muted)")
    manager.process_key('escape')
    manager.process_key('c-z')
    assert mon.monitor and mon.mute and ctl.monitoring() is mon


def test_ctrl_space_also_ends_the_probe_a_repeat_backward_and_a_speed(ui):
    """Back to plain listening: the probe off, the repeat left, forward
    (Space then plays forward), the normal speed (Ctrl+Up: the one it
    had); all said"""
    import time
    from mixlab.modes.top import speed_text
    ctl, manager = ui.controller, ui.mode_manager
    ui.select_track(0)
    manager.process_key('p')
    manager.process_key('c-left')
    slow = ui.speed
    assert ui.probing and slow < 1.0
    manager.process_key(' ')
    time.sleep(0.3)
    manager.process_key('r')
    assert ctl.repeating
    manager.process_key('c-@')
    assert not ui.probing and ctl.probe is None and not ctl.repeating
    assert ui.speed == 1.0
    assert ui.status_message == ("Stopped: the repeat, playback, the probe; speed back to 1x "
                                 f"(Ctrl+Up: {speed_text(slow)} again)")
    manager.process_key('c-up')
    assert ui.speed == slow
    # Playing backward: Space then plays forward
    manager.process_key('c-down')
    manager.process_key(' ')
    time.sleep(0.3)
    manager.process_key('backspace')
    assert ctl.is_reversing
    manager.process_key('c-@')
    assert ui.status_message == "Stopped: backward playback; Space plays forward"
    manager.process_key(' ')
    time.sleep(0.1)
    assert ctl.is_playing and not ctl.is_reversing
    # Then playing forward: only that; nothing on: said
    manager.process_key('c-@')
    assert ui.status_message == "Stopped: playback"
    manager.process_key('c-@')
    assert ui.status_message == "Nothing to stop"


def test_ctrl_space_as_terminals_send_it():
    from mixlab.terminal import KeyDecoder
    for seq in ("\x00", "\x1b[32;5u", "\x1b[27;5;32~"):
        d = KeyDecoder()
        assert d.feed(seq) + d.flush() == ['c-@'], repr(seq)


def test_monitor_tracks_saved_on_load_off_ctrl_z_turns_them_on_muted(ui, project_dir):
    ctl, manager = ui.controller, ui.mode_manager
    ui.select_track(0)
    manager.process_key('M')
    ui.project.save(project_dir / "test.mixlab")
    assert ui.load_project(project_dir / "test.mixlab")
    project = ui.project
    mon = project.tracks[1]
    assert mon.is_monitor and not mon.monitor and mon.mute and not project.dirty
    assert ctl.monitoring() is None and ctl._input_taken is None
    assert "Tone A monitor off (Ctrl+Z: on again, muted)" in ui.status_message
    manager.process_key('c-z')
    assert mon.monitor and mon.mute and ctl.monitoring() is mon
    assert ctl._input_taken == "none"
    assert "Monitor tracks off at start" in ui.status_message


def test_a_monitor_tracks_effects_screen_and_probe(ui):
    """Enter on it: its effects, as any track's; the probe on its first
    effect is the input as it comes in (the engine probes it)"""
    project, ctl, manager = ui.project, ui.controller, ui.mode_manager
    ui.select_track(0)
    manager.process_key('M')
    mon = project.tracks[1]
    manager.process_key('enter')
    view = ui.mode_manager.current_mode.view()
    text = "\n".join("".join(t for _, t in line)
                     for region in view.regions for line in region.lines)
    assert mon.name in text
    manager.process_key('p')
    assert ctl.probe == (mon, 0) or ctl.probe[0] is mon
    assert "Probe: " in ui.status_message
    manager.process_key('p')


def test_a_monitor_track_keeps_its_number_off_after_its_name(ui):
    from mixlab.modes.track import TracksView
    project, manager = ui.project, ui.mode_manager
    ui.select_track(0)
    manager.process_key('M')
    assert ui.status_message.startswith("Tone A monitor: monitoring ")
    ui.select_track(1)
    assert ui.status_message == "Track 2: Tone A monitor (enabled, Shift+M to toggle)"
    manager.process_key('M')
    ui.select_track(1)
    assert ui.status_message == "Track 2: Tone A monitor (disabled, Shift+M to toggle)"
    view = TracksView(ui).view()
    rows = ["".join(t for _, t in line) for region in view.regions for line in region.lines]
    assert any(" 2  Tone A monitor (off)" in r for r in rows), rows


def test_backward_or_at_another_speed_the_input_is_said_not_heard(ui):
    from mixlab.modes.top import speed_step
    manager = ui.mode_manager
    ui.select_track(0)
    manager.process_key('M')
    ui.controller.play()
    manager.process_key('backspace')
    assert ui.status_message.endswith("(the input monitored is not heard backward)")
    manager.process_key('backspace')
    assert "not heard" not in ui.status_message
    speed_step(ui, +1)
    assert ui.status_message.endswith("(the input monitored is not heard at another speed)")


def test_a_monitor_track_stays_heard_when_the_engine_is_made_anew(ui):
    """A rate change (or any rebuild) while a monitor track is on: the new
    engine takes the input too (it was on, silent, the input let go)"""
    ctl = ui.controller
    ui.select_track(0)
    ui.mode_manager.process_key('M')
    mon = ctl.monitoring()
    assert mon is not None and ctl._input_taken == "none"
    old = ctl.engine
    ctl.set_sample_rate(96000)
    assert ctl.engine is not old and ctl.engine.sample_rate == 96000
    assert ctl.monitoring() is mon and ctl._input_taken == "none"
    assert ctl.engine.input_levels() is not None


def test_a_monitor_track_stays_heard_after_a_latency_measurement(ui, monkeypatch):
    """A measurement lets the input go so that it is taken again with the
    offset found: with a monitor track on, at once (it stayed off, the
    monitor track silent)"""
    from mixlab import engine as engine_module
    ctl = ui.controller
    ui.select_track(0)
    ui.mode_manager.process_key('M')
    assert ctl.monitoring() is not None and ctl._input_taken == "none"
    monkeypatch.setattr(engine_module, "measure_input_offset",
                        lambda output, input, rate, progress: 120)
    monkeypatch.setattr(engine_module, "save_input_offset", lambda name, offset, played: None)
    ui.measure_latency(output="").join()
    assert ctl.monitoring() is not None and ctl._input_taken == "none"
    assert ctl.engine.input_levels() is not None
    assert ui.status_message.startswith("Input latency measured: takes move by 120 frames")


def test_a_monitor_track_off_soloed_is_heard_alone_giving_nothing(ui):
    """Off, a monitor track is not in the engine: soloed, it is heard
    alone as any other, and gives nothing (silence, not the whole mix),
    whether soloed with s, reached by a solo moving along the tracks,
    turned off while soloed, or by Ctrl+Space"""
    from mixlab.engine import import_mixengine
    nothing = import_mixengine().SOLO_NOTHING
    project, ctl, manager = ui.project, ui.controller, ui.mode_manager
    ui.select_track(0)
    manager.process_key('M')
    mon = project.tracks[1]
    manager.process_key('s')
    assert mon.solo and ctl.engine.soloed() == ctl.engine_index(mon)
    # Shift+M: off, still soloed, nothing heard
    manager.process_key('M')
    assert mon.solo and not mon.monitor and ctl.engine.soloed() == nothing
    assert ui.status_message == "Tone A monitor: monitoring off, soloed: nothing heard"
    # s: the solo off, the mix heard; s again: soloed, said why it is silent
    manager.process_key('s')
    assert not mon.solo and ctl.engine.soloed() is None
    manager.process_key('s')
    assert ctl.engine.soloed() == nothing
    assert ui.status_message == ("Track Tone A monitor soloed: monitoring off, nothing heard "
                                 "(Shift+M turns it on)")
    # The solo moving along: to the track above, then back to the monitor
    ui.select_track(0)
    assert project.tracks[0].solo and ctl.engine.soloed() == ctl.engine_index(project.tracks[0])
    ui.select_track(1)
    assert mon.solo and ctl.engine.soloed() == nothing
    assert "soloed: nothing heard" in ui.status_message
    # On again: heard alone; Ctrl+Space: off, and the solo it keeps said
    manager.process_key('M')
    assert mon.monitor and ctl.engine.soloed() == ctl.engine_index(mon)
    manager.process_key('c-@')
    assert ctl.engine.soloed() == nothing
    assert ui.status_message.endswith("; Tone A monitor still soloed, nothing heard (s: solo off)")
