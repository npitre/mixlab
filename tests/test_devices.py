# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Devices view (docs/technical/DEVICES_DESIGN.md): the machine's outputs and
inputs from pw-dump, what MixLab does with each"""

import time

import pytest

from mixlab.devices import scan, with_users

# What pw-dump says, cut down: two sinks, a source, their cards, the defaults
OBJECTS = [
    {"id": 10, "type": "PipeWire:Interface:Device",
     "info": {"props": {"api.alsa.card": "3", "alsa.card_name": "Audioengine 2+"}}},
    {"id": 11, "type": "PipeWire:Interface:Device",
     "info": {"props": {"api.alsa.card": "4", "alsa.card_name": "USB-C adapter"}}},
    {"id": 20, "type": "PipeWire:Interface:Node",
     "info": {"state": "running", "props": {
         "media.class": "Audio/Sink", "node.name": "alsa_output.speakers",
         "node.description": "CSRA64210 [TaoTronics Headset]", "node.nick": "Audioengine 2+",
         "device.profile.description": "Analog Stereo", "device.id": 10,
         "audio.rate": 48000, "audio.channels": 2, "audio.format": "S16LE"}}},
    {"id": 21, "type": "PipeWire:Interface:Node",
     "info": {"state": "suspended", "props": {
         "media.class": "Audio/Sink", "node.name": "alsa_output.phones",
         "node.description": "USB-C adapter Analog Stereo", "device.id": 11}}},
    {"id": 22, "type": "PipeWire:Interface:Node",
     "info": {"state": "idle", "props": {
         "media.class": "Audio/Source", "node.name": "alsa_input.mic",
         "node.description": "USB-C adapter Mono", "device.id": 11, "audio.channels": 1}}},
    {"id": 23, "type": "PipeWire:Interface:Node",
     "info": {"props": {"media.class": "Stream/Output/Audio", "node.name": "a stream"}}},
    {"id": 30, "type": "PipeWire:Interface:Metadata", "metadata": [
        {"key": "default.audio.sink", "value": {"name": "alsa_output.speakers"}},
        {"key": "default.audio.source", "value": {"name": "alsa_input.mic"}}]},
]


def test_the_devices_as_pipewire_has_them():
    outputs, inputs = scan(OBJECTS)
    assert [d.name for d in outputs] == ["alsa_output.speakers", "alsa_output.phones"]
    assert [d.name for d in inputs] == ["alsa_input.mic"]
    speakers = outputs[0]
    # (its name from the card's nick: the description is another's)
    assert speakers.label == "Audioengine 2+ Analog Stereo"
    assert (speakers.state, speakers.rate, speakers.channels, speakers.format) == \
        ("running", 48000, 2, "S16LE")
    assert (speakers.card, speakers.card_name, speakers.default) == (3, "Audioengine 2+", True)
    assert not outputs[1].default and inputs[0].default and inputs[0].card == 4


def test_the_channels_of_an_input(monkeypatch):
    """One: a mono take, else a stereo one (see start_recording): the
    default input's, an output's monitor's, those of an input that only
    gives their positions; none said: None"""
    from mixlab import devices as devices_module
    from mixlab.engine import input_channels

    def source(name, **props):
        return {"type": "PipeWire:Interface:Node", "info": {"props": {
            "media.class": "Audio/Source", "node.name": name, **props}}}
    objects = OBJECTS + [source("line", **{"audio.position": "[ FL, FR ]"}),
                         source("one", **{"audio.position": "[ MONO ]"}), source("unsaid")]
    monkeypatch.setattr(devices_module, "pw_objects", lambda: objects)
    names = ["", "alsa_input.mic", "alsa_output.speakers.monitor", "line", "one", "unsaid", "gone"]
    assert [input_channels(n) for n in names] == [1, 1, 2, 2, 1, None, None]


def test_what_mixlab_does_with_each(ui_dir=None):
    class Ctl:
        _target = "alsa_output.speakers"
        input = ""

    class Track:
        def __init__(self, name, device=None):
            self.name, self.output_device, self.output_device_label = name, device, None

    class Project:
        mix_track = Track("Master")
        tracks = [Track("Kick"), Track("Phones", "alsa_output.phones"),
                  Track("Cue", "alsa_output.gone")]

    class UI:
        controller = Ctl()
        project = Project()

    ctl = UI.controller
    ctl._order = UI.project.tracks
    ctl._given = [None, ("device", "alsa_output.phones"), ("device", "alsa_output.gone")]
    # (and one on the system default: listed under the device that is now)
    UI.project.tracks.append(Track("Monitor", ""))
    ctl._given.append(("device", ""))
    outputs, inputs = with_users(UI(), *scan(OBJECTS))
    users = {d.name: d.users for d in outputs}
    assert users["alsa_output.speakers"] == ["Master", "Monitor"]
    assert "" not in users
    assert users["alsa_output.phones"] == ["Phones"]
    # (chosen, not there: listed so)
    gone = next(d for d in outputs if d.name == "alsa_output.gone")
    assert gone.state == "not there" and gone.users == ["Cue"]
    # (no input chosen: the default one)
    assert inputs[0].users == ["recording from it"]


def test_a_devices_lag_is_remembered_and_given_to_the_engine(project_dir, monkeypatch):
    """A device's details: its lag typed (remembered on this machine), the
    engine given each output's in frames; record from it (remembered too)"""
    from mixlab import devices as devices_module
    from mixlab.engine import chosen_input, device_lags
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        ctl, manager = ui.controller, ui.mode_manager
        t2 = ui.project.tracks[1]
        ctl.route_device(t2, "alsa_output.phones", "Phones")
        outputs, inputs = scan(OBJECTS)
        screen = DeviceInfoMode(ui, outputs[1])
        manager.push_mode(screen)
        labels = [r[0] for r in screen.rows()]
        screen.selected_idx = labels.index("Lag")
        manager.process_key('enter')
        manager.process_key('c-u')
        for c in "10":
            manager.process_key(c)
        manager.process_key('enter')
        assert device_lags() == {"alsa_output.phones": 10.0}
        # (the master mix silent here: no lag of its; Tone B's device: 10 ms)
        assert ctl.lag_frames() == (0, [480])
        # A track on the system default: the lag of the device that is now
        from mixlab.engine import save_device_lag
        save_device_lag("alsa_output.speakers", 5)
        # (as the engine would be given them, the master mix elsewhere)
        given = ctl._given
        ctl._given = [("device", ""), ("device", "alsa_output.phones")]
        assert ctl.lag_frames() == (0, [240, 480])
        ctl._given = given
        assert ui.status_message == "Lag 10 ms"
        # Record from the input: taken, and remembered
        manager.pop_mode()
        ctl.input = "something else"
        manager.push_mode(DeviceInfoMode(ui, inputs[0]))
        rows = manager.current_mode.rows()
        assert dict((r[0], r[1]) for r in rows)["Record"] == "not recorded from"
        manager.current_mode.selected_idx = [r[0] for r in rows].index("Record")
        manager.process_key('enter')
        assert ctl.input == "alsa_input.mic" and chosen_input() == "alsa_input.mic"
    finally:
        ui.controller.disconnect()


# amixer -c N scontents, as a USB headset adapter and an HDMI card give it
AMIXER = """Simple mixer control 'Sidetone Mixing',0
  Capabilities: volume volume-joined pswitch pswitch-joined
  Playback channels: Mono
  Capture channels: Mono
  Limits: 0 - 38
  Mono: 34 [89%] [-28.00dB] Playback [off]
Simple mixer control 'Headset',0
  Capabilities: pvolume cvolume cvolume-joined pswitch pswitch-joined cswitch cswitch-joined
  Playback channels: Front Left - Front Right
  Capture channels: Mono
  Limits: Playback 0 - 120 Capture 0 - 70
  Mono: Capture 70 [100%] [32.00dB] [on]
  Front Left: Playback 73 [61%] [-23.50dB] [on]
  Front Right: Playback 73 [61%] [-23.50dB] [on]
Simple mixer control 'IEC958',1
  Capabilities: pswitch pswitch-joined
  Playback channels: Mono
  Mono: Playback [on]
Simple mixer control 'Trim',0
  Capabilities: pvolume
  Playback channels: Mono
  Limits: Playback -20 - 20
  Mono: Playback -5 [38%] [-5.00dB]
"""


def test_a_cards_controls_as_amixer_gives_them():
    from mixlab.devices import parse_controls
    got = [(c.name, c.index, c.direction, c.generic, c.value, c.low, c.high, c.percent, c.db,
            c.switch) for c in parse_controls(AMIXER)]
    assert got == [
        ("Sidetone Mixing", 0, "playback", True, 34, 0, 38, 89, -28.0, False),
        ("Headset", 0, "capture", False, 70, 0, 70, 100, 32.0, True),
        ("Headset", 0, "playback", False, 73, 0, 120, 61, -23.5, True),
        ("IEC958", 1, "playback", False, None, 0, 0, None, None, True),
        # (a level below zero)
        ("Trim", 0, "playback", False, -5, -20, 20, 38, -5.0, None),
    ]


def test_a_devices_controls_are_lines_of_its_details(project_dir, monkeypatch):
    """PipeWire's volume and mute, then the card's controls of its
    direction; Enter types a level, switches a switch (the commands
    recorded here, nothing run)"""
    from mixlab import devices as devices_module
    from mixlab.devices import parse_controls
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    calls = []
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: (0.4, False))
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: parse_controls(AMIXER))
    monkeypatch.setattr(devices_module, "_run", lambda args: calls.append(args) or "")
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        outputs, inputs = scan(OBJECTS)
        screen = DeviceInfoMode(ui, outputs[1])
        manager.push_mode(screen)
        rows = {label: value for label, value, *_ in screen.rows()}
        assert rows["Volume"].startswith("40%") and rows["Mute"].startswith("no")
        # (an output: the playback controls only)
        assert rows["Card's Headset playback"].startswith("61%, -23.5 dB")
        assert rows["Card's Headset playback switch"].startswith("on")
        assert rows["Card's Sidetone Mixing switch"].startswith("off")
        assert not any("capture" in label for label in rows)
        labels = [label for label, *_ in screen.rows()]
        screen.selected_idx = labels.index("Card's Headset playback")
        manager.process_key('enter')
        manager.process_key('c-u')
        for c in "50":
            manager.process_key(c)
        manager.process_key('enter')
        # (in the card's own steps: 50 % of 0 to 120)
        assert calls[-1] == ["amixer", "-c", "4", "sset", "Headset,0", "playback", "60"]
        screen.selected_idx = labels.index("Card's Sidetone Mixing switch")
        manager.process_key('enter')
        assert calls[-1] == ["amixer", "-c", "4", "sset", "Sidetone Mixing,0", "toggle"]
        screen.selected_idx = labels.index("Mute")
        manager.process_key('enter')
        assert calls[-1] == ["wpctl", "set-mute", "21", "toggle"]
        # An input: the capture controls
        manager.pop_mode()
        screen = DeviceInfoMode(ui, inputs[0])
        manager.push_mode(screen)
        rows = {label: value for label, value, *_ in screen.rows()}
        assert rows["Card's Headset capture"].startswith("100%, 32 dB")
        assert not any("playback" in label for label in rows)
        # (a control of no direction: its level in either's details, its
        # switch, a playback one, in the output's only)
        assert rows["Card's Sidetone Mixing"].startswith("89%")
        assert "Card's Sidetone Mixing switch" not in rows
    finally:
        ui.controller.disconnect()


def test_damaged_machine_settings_are_as_if_empty():
    """A settings file damaged or edited wrongly by hand: MixLab starts all
    the same, as if it were empty; saving writes it whole again"""
    from mixlab.engine import (chosen_input, config_dir, device_lags, input_offsets,
                               save_device_lag)
    config_dir().mkdir(parents=True, exist_ok=True)
    for text in ("lags: [1\n", "lags: [1]\n", "lags: 3\n", "- a list\n"):
        (config_dir() / "devices.yaml").write_text(text)
        (config_dir() / "inputs.yaml").write_text(text.replace("lags", "offsets"))
        assert device_lags() == {} and input_offsets() == {} and chosen_input() is None
    save_device_lag("speakers", 25)
    assert device_lags() == {"speakers": 25.0}
    # (no temporary file left behind)
    assert sorted(p.name for p in config_dir().iterdir()) == ["devices.yaml", "inputs.yaml"]


def test_a_device_gone_is_not_acted_on(project_dir, monkeypatch):
    """Unplugged while its details are open: marked "not there", its old
    node id and card (soon another's) never set; measuring refused while
    recording, the input left as it was"""
    from mixlab import devices as devices_module
    from mixlab.devices import parse_controls
    from mixlab.engine import chosen_input
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    calls, objects = [], list(OBJECTS)
    monkeypatch.setattr(devices_module, "pw_objects", lambda: objects)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: (0.4, False))
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: parse_controls(AMIXER))
    monkeypatch.setattr(devices_module, "_run", lambda args: calls.append(args) or "")
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        outputs, inputs = scan(OBJECTS)
        screen = DeviceInfoMode(ui, outputs[1])
        manager.push_mode(screen)
        labels = [label for label, *_ in screen.rows()]
        objects[:] = [o for o in OBJECTS if o.get("id") != 21]
        screen.selected_idx = labels.index("Mute")
        manager.process_key('enter')
        assert calls == [] and screen.device.state == "not there"
        assert "not there" in ui.status_message
        manager.pop_mode()
        # Measuring while recording: refused, nothing changed
        ctl = ui.controller
        ctl.input, ctl.recording = "before", {"path": "x", "track": None}
        screen = DeviceInfoMode(ui, inputs[0])
        manager.push_mode(screen)
        screen.selected_idx = [label for label, *_ in screen.rows()].index("Latency")
        manager.process_key('enter')
        assert ctl.input == "before" and chosen_input() is None
        assert ui.status_message.startswith("Recording: ")
        ctl.recording = None
    finally:
        ui.controller.disconnect()


def test_a_takes_offset_follows_the_lag_of_the_output_heard(monkeypatch):
    """Measured through an output lagging 5 ms, the performer hearing one
    lagging 20 ms: their takes move 15 ms more; through a monitor, the
    measurement held no device's lag"""
    from mixlab import devices as devices_module
    from mixlab.engine import input_offset, save_device_lag, save_input_offset, take_offset
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    save_device_lag("alsa_output.phones", 5)
    save_device_lag("alsa_output.speakers", 20)
    save_input_offset("alsa_input.mic", -1000, "alsa_output.phones")
    assert take_offset("alsa_input.mic", "alsa_output.phones", 48000) == -1000
    assert take_offset("alsa_input.mic", "alsa_output.speakers", 48000) == -1000 + 240 - 960
    assert take_offset("alsa_input.mic", None, 48000) == -1000 + 240
    # ("": the default input, the mic here)
    assert take_offset("", "alsa_output.speakers", 48000) == -1000 + 240 - 960
    save_input_offset("alsa_output.speakers.monitor", -50, "alsa_output.speakers")
    # (what an output plays: no performer hearing, as measured)
    assert take_offset("alsa_output.speakers.monitor", "alsa_output.speakers", 48000) == -50
    # (measured before as "default": still found for the default input)
    save_input_offset("default", 12)
    assert input_offset("alsa_input.mic") == -1000
    save_input_offset("alsa_input.mic", 0)
    assert input_offset("") == 0


def test_a_latency_measured_at_one_rate_holds_at_another(monkeypatch):
    """A latency is a time: measured in a project at 48 kHz, a take in one
    at 96 kHz moves by twice the frames (it moved by the same ones: 7.5 ms
    late, on a real interface)"""
    from mixlab import devices as devices_module
    from mixlab.engine import calibrate, calibration, device_lags, save_input_offset, take_offset
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    save_input_offset("alsa_input.mic", -960, "alsa_output.phones", 48000)
    assert [take_offset("alsa_input.mic", "alsa_output.phones", rate)
            for rate in (44100, 48000, 96000)] == [-882, -960, -1920]
    save_input_offset("alsa_input.mic", -1920, "alsa_output.phones", 96000)
    assert take_offset("alsa_input.mic", "alsa_output.phones", 48000) == -960
    # The outputs' lags, each measured in a project at another rate
    calibrate("alsa_input.mic", "alsa_output.phones", -960, 48000)
    calibrate("alsa_input.mic", "alsa_output.speakers", -2880, 96000)
    assert calibration("alsa_input.mic") == {"alsa_output.phones": -960,
                                             "alsa_output.speakers": -1440}
    assert device_lags() == {"alsa_output.speakers": 10.0}


def test_a_device_plugged_in_or_out_is_said_and_shown(project_dir, monkeypatch):
    """What the watcher does when the devices change: the list read again,
    the device selected staying so, the change said; a hint only on the
    line selected in a device's details"""
    from mixlab import devices as devices_module
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode, DevicesView, changes, devices_changed
    objects = list(OBJECTS)
    monkeypatch.setattr(devices_module, "pw_objects", lambda: objects)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: None)
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: [])
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        view = DevicesView(ui)
        manager.replace_mode(view)
        view.selected_idx = 2          # the microphone
        before = scan(objects)
        objects[:] = [o for o in OBJECTS if o.get("id") != 21]
        said = changes(before, scan(objects))
        assert said == "Gone: USB-C adapter Analog Stereo"
        devices_changed(ui, said)
        assert [d.name for d in view.devices()] == ["alsa_output.speakers", "alsa_input.mic"]
        assert view.selected_idx == 1 and ui.status_message == said
        assert changes(scan(objects), scan(OBJECTS)) == "Plugged in: USB-C adapter Analog Stereo"
        # A device's details: the hint on the line selected only
        screen = DeviceInfoMode(ui, scan(OBJECTS)[0][1])
        manager.push_mode(screen)
        labels = [row.label for row in screen.rows()]
        screen.selected_idx = labels.index("Lag")
        from helpers import shown
        text = "\n".join(shown(screen)[0])
        assert "Enter: adjust it by hand" in text
        assert "Enter: play the master mix here" not in text
        # Lines gone above it (the device unplugged): the selection stays on it
        objects[:] = [o for o in OBJECTS if o.get("id") != 21]
        screen._refresh()
        shown(screen)
        assert screen.rows()[screen.selected_idx].label == "Lag"
    finally:
        ui.controller.disconnect()


def test_details_of_a_device_gone_go_back_to_the_list(project_dir, monkeypatch):
    """Unplugged while its details are shown: back to the list, which
    says it went; details of a device not there already stay"""
    from mixlab import devices as devices_module
    from mixlab.devices import Device
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode, DevicesView, devices_changed
    objects = list(OBJECTS)
    monkeypatch.setattr(devices_module, "pw_objects", lambda: objects)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: None)
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: [])
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        view = DevicesView(ui)
        manager.replace_mode(view)
        manager.push_mode(DeviceInfoMode(ui, scan(objects)[0][1]))
        objects[:] = [o for o in OBJECTS if o.get("id") != 21]
        devices_changed(ui, "Gone: USB-C adapter Analog Stereo")
        assert manager.current_mode is view
        assert ui.status_message == "Gone: USB-C adapter Analog Stereo"
        assert [d.name for d in view.devices()] == ["alsa_output.speakers", "alsa_input.mic"]
        # (one not there when opened: its details stay)
        absent = Device("output", "alsa_output.old", "Old speakers", state="not there")
        screen = DeviceInfoMode(ui, absent)
        manager.push_mode(screen)
        devices_changed(ui, "Plugged in: USB-C adapter Analog Stereo")
        assert manager.current_mode is screen
    finally:
        ui.controller.disconnect()


def test_a_bus_alone_is_nothing_to_play():
    """MixLab started without a project, a bus made: Space, r and :play say
    there is nothing to play, not that the engine is not running"""
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    try:
        for key in (":", *"new-bus", "enter", *"Drums", "enter"):
            ui.mode_manager.process_key(key)
        assert [t.name for t in ui.project.tracks] == ["Drums"]
        for keys in ((" ",), ("r",), (":", *"play", "enter")):
            ui.status_message = ""
            for key in keys:
                ui.mode_manager.process_key(key)
            assert ui.status_message.startswith("Nothing to play yet"), keys
    finally:
        ui.controller.disconnect()


def test_an_oscillator_in_a_bus_plays_without_any_track(tmp_path):
    """... an oscillator added to that bus: it plays until paused, goes on
    from there, and is over when the oscillator is deleted"""
    from mixlab.effects import get_catalog
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    from mixlab.project import Marker
    import soundfile
    get_catalog()           # (scanned: a waits for it otherwise)
    ui = MixLabInterface(output="none")
    controller = ui.controller

    def keys(*names):
        for key in names:
            ui.mode_manager.process_key(key)

    def wait(what):
        end = time.monotonic() + 5
        while not what() and time.monotonic() < end:
            time.sleep(0.01)
        assert what()
    try:
        keys(":", *"new-bus", "enter", *"Tone", "enter")
        ui.mode_manager.push_mode(EffectListMode(ui, 0))
        keys("a", *"oscillator", "enter")
        assert "oscillator" in [e.effect_id for e in ui.project.tracks[0].effects]
        keys(" ")
        assert ui.status_message.startswith("Playing")
        wait(lambda: controller.current_position > 0.3)
        assert controller.is_playing
        keys(" ")
        wait(lambda: not controller.is_playing)
        paused = controller.current_position
        keys(" ")
        wait(lambda: controller.current_position > paused + 0.1)
        assert controller.is_playing and paused > 0.3
        # Backward: what was heard, to the start
        controller.toggle_reverse()
        assert controller.is_reversing
        wait(lambda: not controller.is_playing)
        wait(lambda: ui.status_message == "Start reached")
        assert controller.current_position < 0.1
        # It has no length: not to be exported, unless a marker gives one
        mode = ui.mode_manager.current_mode
        ui.export_project()
        assert "has no length" in ui.status_message and ui.mode_manager.current_mode is mode
        path = tmp_path / "x.flac"
        with pytest.raises(RuntimeError, match="Nothing to export"):
            controller.render_to_file(str(path))
        assert not list(tmp_path.iterdir())
        marker = Marker(1, "End", 0.5)
        ui.project.markers.append(marker)
        ui.project.export.end = marker
        assert controller.render_to_file(str(path), settings=ui.project.export)
        data, rate = soundfile.read(path, always_2d=True)
        assert len(data) == rate // 2 and abs(data[-1000:]).max() > 0.02
        bus = ui.project.tracks[0]
        bus.remove_effect(next(e for e in bus.effects if e.effect_id == "oscillator"))
        controller.rebuild_track(bus)
        wait(lambda: not controller.is_playing)
        keys(" ")
        assert ui.status_message.startswith("Nothing to play yet")
    finally:
        controller.disconnect()


def test_no_project_yet(monkeypatch):
    """MixLab started without a project: Space says there is nothing to
    play, not an error; the master mix sent to a device makes the project"""
    from mixlab import devices as devices_module
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: None)
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: [])
    ui = MixLabInterface(output="none")
    try:
        assert ui.project is None
        ui.mode_manager.process_key(' ')
        assert ui.status_message.startswith("Nothing to play yet")
        routed = []
        monkeypatch.setattr(ui.controller, "route_device",
                            lambda track, name, label: routed.append((track, name)))
        screen = DeviceInfoMode(ui, scan(OBJECTS)[0][1])
        ui.mode_manager.push_mode(screen)
        # The input chosen, still no project: its Record line says so
        microphone = DeviceInfoMode(ui, scan(OBJECTS)[1][0])
        microphone._record_from("alsa_input.mic")
        rows = {row.label: row.value for row in microphone.rows()}
        assert rows["Record"] == "recording from it"
        assert ui.status_message == "Recording from USB-C adapter Mono from now on"
        screen._master_here()
        assert ui.project is not None and routed == [(ui.project.mix_track, "alsa_output.phones")]
    finally:
        ui.controller.disconnect()


def test_a_failed_measurement_kept_to_be_looked_at(tmp_path, monkeypatch):
    """What a measurement that found nothing recorded, in the cache: the
    last measurement's only, its attempts each"""
    import yaml
    from mixlab import engine
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    take = tmp_path / "t.wav"
    for level, data in [(-20, b"a"), (-10, b"b"), (-20, b"c")]:
        take.write_bytes(data)
        engine._keep_failed(take, level, {"lead": 7, "level_db": level})
    folder = engine.failed_dir()
    assert sorted(p.name for p in folder.iterdir()) == ["take-20dB.wav", "take-20dB.yaml"]
    assert (folder / "take-20dB.wav").read_bytes() == b"c"
    assert yaml.safe_load((folder / "take-20dB.yaml").read_text())["lead"] == 7


def test_an_inputs_latency_measured_on_its_line(project_dir, monkeypatch):
    """Its Latency line shows the measurement going, the cursor kept
    there, then what was measured; a failure goes to the status line"""
    from mixlab import devices as devices_module
    from mixlab import engine as engine_module
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: None)
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: [])
    shown_then, played = [], []
    result = [-480]

    def measure(output, input, rate, progress):
        played.append(output)
        progress(7, -480)
        shown_then.append({r.label: r for r in screen.rows()}["Latency"])
        return result[0]
    monkeypatch.setattr(engine_module, "measure_input_offset", measure)
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        ui.project.sample_rate = 48000
        screen = DeviceInfoMode(ui, scan(OBJECTS)[1][0])
        ui.mode_manager.push_mode(screen)
        screen.selected_idx = [r.label for r in screen.rows()].index("Latency")
        ui.mode_manager.process_key('enter')
        screen._thread.join()
        # (through its own card's output)
        assert played == ["alsa_output.phones"]
        assert shown_then[-1].value == "measuring, 7 s: 10.0 ms, until it holds steady..."
        assert shown_then[-1].hint == ""
        assert {r.label: r.value for r in screen.rows()}["Latency"] == "10.0 ms measured"
        assert ui.status_message == "USB-C adapter Mono: latency 10.0 ms measured"
        assert ui._seen_seq == ui._status_seq
        result[0] = None
        monkeypatch.setattr(engine_module, "last_heard_db", -62.4)
        monkeypatch.setattr(engine_module, "last_drifting", False)
        ui.mode_manager.process_key('enter')
        screen._thread.join()
        # (the output that played the noise named)
        label = next(d.label for d in scan(OBJECTS)[0] if d.name == "alsa_output.phones")
        assert ui.status_message.startswith("Nothing matched: ")
        assert f"is {label} looped back into it" in ui.status_message
        assert ui._seen_seq != ui._status_seq
    finally:
        ui.controller.disconnect()


def test_lags_saved_before_their_origin_was_kept():
    """devices.yaml without measured_against: a lag as a microphone's
    calibration gives it counts as measured against its quickest"""
    from mixlab import engine
    engine._save_config("inputs.yaml", {"calibration": {"mic": {
        "dmix": -247, "phones": -950, "speakers": -1175}}})
    engine._save_config("devices.yaml", {"lags": {"phones": (950 - 247) / 48,
                                                  "hdmi": 3.0}})
    assert engine.lag_measured_against("phones") == ("dmix", "mic")
    assert engine.lag_measured_against("dmix") == ("dmix", "mic")
    # (not what the calibration gives: set by hand since; not calibrated)
    assert engine.lag_measured_against("speakers") is None
    assert engine.lag_measured_against("hdmi") is None
    # Kept from the first lag saved on, what was worked out with it
    engine.save_device_lag("hdmi", 4.0)
    assert engine._config("devices.yaml")["measured_against"] == {
        "phones": {"output": "dmix", "input": "mic"},
        "dmix": {"output": "dmix", "input": "mic"}}
    assert engine.lag_measured_against("phones") == ("dmix", "mic")
    assert engine.lag_measured_against("hdmi") is None


def test_a_measurement_waits_for_the_devices_to_settle():
    """The noise found a second at a time: where it lands, five in a row
    within 24 frames (0.5 ms), once the fast drift of devices just opened
    is over.  Runs measured from cold, a USB microphone recording:"""
    from mixlab.engine import progress_text, settled

    def lands(shifts):
        return next(((n, settled(shifts[:n])) for n in range(len(shifts) + 1)
                     if settled(shifts[:n]) is not None), None)
    assert settled([]) is None and settled([-254] * 4) is None
    assert settled([-254] * 5) == -254
    assert settled([None] + [-254] * 4) is None
    # (the computer's jack through a shared dmix: drifting, then turning
    # back; USB speakers: not found while it drifts fast, then landing;
    # the microphone's own adapter)
    assert lands([None, -491, None, None, None, -234, -232, -223, -208, -206, -208, -206,
                  -212, -216]) == (12, -208)
    assert lands([None, -2940, None, None, None, None, None, -2611, -2603, -2603, -2602,
                  -2601, -2601]) == (12, -2603)
    assert lands([None, -3004] + [None] * 9 + [-2423, -2416, -2417, -2418, -2420, -2421]
                 ) == (16, -2418)
    assert lands([None, None, -1155, None, None, None, None, -1082, -1080, -1080, -1084,
                  -1084]) == (12, -1082)
    assert progress_text(12, -240, 48000) == "12 s: 5.0 ms, until it holds steady..."
    assert progress_text(3, None, 48000) == "3 s: not heard yet, until it holds steady..."


def test_why_a_measurement_found_nothing():
    """From the loudest the input heard: silence, or sound but not the noise"""
    from mixlab.engine import not_found_text
    assert not_found_text(None, "next to it") == "nothing recorded from the input"
    assert not_found_text(-float("inf"), "next to it").startswith(
        "the input heard almost nothing (-99 dB): is it next to it")
    assert not_found_text(-62.4, "next to it").startswith("the input heard almost nothing (-62 dB)")
    assert not_found_text(-20.2, "looped back into it") == (
        "the input heard sound (-20 dB) but not the noise: is it looped back into it?")
    # The output named, where nothing else says which one played
    assert not_found_text(-62.4, "looped back into it", output="USB Speakers") == (
        "the input heard almost nothing (-62 dB): is USB Speakers looped back into it, "
        "the output's volume up?")
    assert not_found_text(-20.2, "next to it", drifting=True).startswith(
        "it came back, but later or sooner each second")


def test_an_output_made_an_input(project_dir, monkeypatch):
    """An output's "As an input" switched on: what it plays listed among
    the inputs (and in :input), remembered; recorded from, switched off:
    recording goes back to the default input"""
    from mixlab import devices as devices_module
    from mixlab.engine import chosen_input, input_devices, monitored_outputs
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: None)
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: [])
    assert [d.name for d in scan(OBJECTS)[1]] == ["alsa_input.mic"]
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager, ctl = ui.mode_manager, ui.controller
        screen = DeviceInfoMode(ui, scan(OBJECTS)[0][1])
        manager.push_mode(screen)
        rows = {row.label: row.value for row in screen.rows()}
        assert rows["As an input"] == "off" and "Record" not in rows
        screen.selected_idx = [row.label for row in screen.rows()].index("As an input")
        manager.process_key('enter')
        assert monitored_outputs() == ["alsa_output.phones"]
        assert {row.label: row.value for row in screen.rows()}["As an input"] == "on"
        inputs = scan(OBJECTS)[1]
        assert [(d.name, d.label, d.monitors) for d in inputs][1] == \
            ("alsa_output.phones.monitor", "What USB-C adapter Analog Stereo plays",
             "alsa_output.phones")
        monkeypatch.setattr("mixlab.engine.subprocess.run", lambda *a, **k: type(
            "R", (), {"stdout": __import__("json").dumps(OBJECTS)})())
        assert [d["name"] for d in input_devices()] == ["alsa_input.mic",
                                                        "alsa_output.phones.monitor"]
        # Recorded from, then switched off: back to the default input
        monitor = DeviceInfoMode(ui, inputs[1])
        manager.push_mode(monitor)
        assert {row.label: row.value for row in monitor.rows()}["Of the output"] == \
            "USB-C adapter Analog Stereo"
        monitor.selected_idx = [row.label for row in monitor.rows()].index("Record")
        manager.process_key('enter')
        assert ctl.input == "alsa_output.phones.monitor"
        manager.pop_mode()
        manager.process_key('enter')
        assert monitored_outputs() == [] and ctl.input == "" and chosen_input() == ""
        assert ui.status_message.endswith("recording from the default input")
    finally:
        ui.controller.disconnect()


def test_a_devices_values_are_adjusted_with_the_arrows(project_dir, monkeypatch):
    """Volume, lag, a card's level: Enter opens them as an effect
    parameter's, Up/Down step them (applied at once), ESC puts them back"""
    from mixlab import devices as devices_module
    from mixlab.devices import parse_controls
    from mixlab.engine import device_lags
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    state = {"volume": 0.4, "raw": 73}
    calls = []

    def run(args):
        calls.append(args)
        if args[:2] == ["wpctl", "set-volume"]:
            state["volume"] = float(args[3])
        elif args[0] == "amixer" and args[-1].isdigit():
            state["raw"] = int(args[-1])
        return ""
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: (state["volume"], False))
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: parse_controls(
        AMIXER.replace("Playback 73 [61%]", f"Playback {state['raw']} [61%]")))
    monkeypatch.setattr(devices_module, "_run", run)
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        screen = DeviceInfoMode(ui, scan(OBJECTS)[0][1])
        manager.push_mode(screen)

        def open_line(label):
            screen.selected_idx = [row.label for row in screen.rows()].index(label)
            manager.process_key('enter')
        open_line("Volume")
        manager.process_key('up')
        manager.process_key('s-up')
        assert abs(state["volume"] - 0.51) < 1e-9 and ui.status_message == "Volume 51%"
        manager.process_key('escape')
        assert abs(state["volume"] - 0.4) < 1e-9 and manager.current_mode is screen
        open_line("Lag")
        for _ in range(3):
            manager.process_key('up')
        manager.process_key('enter')
        assert device_lags() == {"alsa_output.phones": 3.0}
        # (a card's level: a step is one of the card's own)
        open_line("Card's Headset playback")
        manager.process_key('down')
        assert state["raw"] == 72 and ui.status_message.startswith("Card's Headset 60%")
        manager.process_key('escape')
        assert state["raw"] == 73
    finally:
        ui.controller.disconnect()


def test_a_devices_formats_as_pipewire_gives_them():
    """The format it plays in now (Format, while running) and those it
    accepts (EnumFormat): a value, a choice, a range of rates"""
    from mixlab.devices import format_of, sample_format
    assert sample_format("S16LE") == "16-bit (S16LE)"
    assert sample_format("S24_32LE") == "24-bit in 32 (S24_32LE)"
    assert sample_format("F32LE") == "32-bit float (F32LE)"
    assert format_of({"format": "S16LE", "rate": 48000, "channels": 2,
                      "position": ["FL", "FR"]}) == "48000 Hz, 16-bit (S16LE), stereo"
    assert format_of({"format": {"default": "S32LE", "alt1": "S32LE", "alt2": "S16LE"},
                      "rate": {"default": 48000, "min": 32000, "max": 48000}, "channels": 1,
                      "position": ["MONO"]}) == \
        "32000 to 48000 Hz (48000 by default), 32-bit (S32LE) or 16-bit (S16LE), mono"
    from mixlab.devices import layout_text
    assert layout_text(6, ["FL", "FR", "FC", "LFE", "RL", "RR"]) == \
        "6 channels: front left, front right, front center, subwoofer, rear left, rear right"
    assert layout_text(2, ["AUX0", "AUX1"]) == "2 channels: channel 1, channel 2"
    assert layout_text(4, None) == "4 channels"
    objects = [dict(o) for o in OBJECTS]
    node = next(o for o in objects if o["id"] == 20)
    node["info"] = dict(node["info"], params={
        "Format": [{"mediaSubtype": "raw", "format": "S16LE", "rate": 48000, "channels": 2}],
        "EnumFormat": [{"mediaSubtype": "raw", "format": "S16LE", "rate": 48000, "channels": 2},
                       {"mediaSubtype": "iec958", "rate": 48000}]})
    speakers = scan(objects)[0][0]
    assert speakers.playing == speakers.accepts == "48000 Hz, 16-bit (S16LE), stereo"



def test_outputs_calibrated_with_one_microphone(project_dir, monkeypatch):
    """Each output's "Measure the lag", the microphone recorded from next
    to it: each gets its lag, how much later than the quickest it plays;
    a take then moves by what was measured through the output heard,
    whichever it is (the quickest, the slowest, one in between)"""
    import copy
    import pytest
    from helpers import shown
    from mixlab import devices as devices_module
    from mixlab import engine as engine_module
    from mixlab.engine import calibration, device_lags, take_offset
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    objects = copy.deepcopy(OBJECTS)
    third = copy.deepcopy(next(o for o in objects if o["id"] == 21))
    third["id"], third["info"]["props"]["node.name"] = 24, "alsa_output.hdmi"
    third["info"]["props"]["node.description"] = "HDMI"
    objects.insert(3, third)
    monkeypatch.setattr(devices_module, "pw_objects", lambda: objects)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: None)
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: [])
    # (2.9 ms, 10 ms, 13 ms later than reported, at 48 kHz)
    late = {"alsa_output.speakers": 139, "alsa_output.phones": 480, "alsa_output.hdmi": 624}
    shown_then = []                     # the line while measuring

    def measure(output, input, rate, progress):
        progress(12, -late[output])
        shown_then.append({r.label: r for r in screen.rows()}["Measure the lag"])
        return -late[output]
    monkeypatch.setattr(engine_module, "measure_input_offset", measure)
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        ui.project.sample_rate = 48000
        manager = ui.mode_manager
        ui.controller.input = "alsa_input.mic"
        outputs = {o.name: o for o in scan(objects)[0]}
        # The phones first (not the quickest), then the others
        for name in ("alsa_output.phones", "alsa_output.speakers", "alsa_output.hdmi"):
            screen = DeviceInfoMode(ui, outputs[name])
            manager.push_mode(screen)
            screen.selected_idx = [r.label for r in screen.rows()].index("Measure the lag")
            manager.process_key('enter')
            screen._thread.join()
            said = ui.status_message
            # (its progress on the line, the cursor kept there: the status
            # line's updates did not take it)
            assert shown_then[-1].value.startswith("measuring, 12 s: ")
            assert shown_then[-1].hint == ""
            assert ui._seen_seq == ui._status_seq
            manager.pop_mode()
        assert calibration("alsa_input.mic") == {o: -f for o, f in late.items()}
        assert device_lags() == pytest.approx({"alsa_output.phones": (480 - 139) / 48,
                                               "alsa_output.hdmi": (624 - 139) / 48})
        assert said == "HDMI: 13.0 ms, lag 10.1 ms, 3 outputs measured"
        # A take: as measured through the output heard, whichever it is
        for heard, frames in late.items():
            assert take_offset("alsa_input.mic", heard, 48000) == -frames
        # Each Lag line says against which output it was measured
        screen = DeviceInfoMode(ui, outputs["alsa_output.phones"])
        manager.push_mode(screen)
        rows = {r.label: r.value for r in screen.rows()}
        assert rows["Measure the lag"] == "10.0 ms through it, with USB-C adapter Mono"
        assert rows["Lag"] == ("7.1 ms after Audioengine 2+ Analog Stereo, "
                               "measured with USB-C adapter Mono")
        assert "Measure the lag: 10.0 ms through it" in "\n".join(shown(screen)[0])
        quickest = DeviceInfoMode(ui, outputs["alsa_output.speakers"])
        quickest._refresh()
        assert {r.label: r.value for r in quickest.rows()}["Lag"] == (
            "0 ms: the quickest, measured with USB-C adapter Mono")
        # Adjusted, then put back (Escape): still measured; changed: by hand
        labels = [r.label for r in screen.rows()]
        screen.selected_idx = labels.index("Lag")
        manager.process_key('enter')
        manager.process_key('up')
        manager.process_key('escape')
        assert {r.label: r.value for r in screen.rows()}["Lag"].endswith(
            "measured with USB-C adapter Mono")
        manager.process_key('enter')
        manager.process_key('up')
        manager.process_key('enter')
        assert {r.label: r.value for r in screen.rows()}["Lag"] == "8.1 ms (set by hand)"
    finally:
        ui.controller.disconnect()


# A stand-in for pw-dump --monitor: the batches in the file named by its
# argument, one per line (JSON), each printed as pw-dump does, a pause
# between them; then it says nothing more until it is ended
FAKE_MONITOR = """
import json, sys, time
for line in open(sys.argv[1]):
    print(json.dumps(json.loads(line), indent=2), flush=True)
    time.sleep(float(sys.argv[2]))
time.sleep(3600)
"""


def fake_monitor(tmp_path, batches, pause=0.05):
    """The command of a stand-in monitor printing these batches"""
    import json
    import sys
    script = tmp_path / "monitor.py"
    script.write_text(FAKE_MONITOR)
    data = tmp_path / "batches.jsonl"
    data.write_text("".join(json.dumps(b) + "\n" for b in batches))
    return [sys.executable, str(script), str(data), str(pause)]


def test_the_monitor_keeps_pipewires_objects(tmp_path):
    """pw-dump's monitor: all the objects, then those added or changed
    whole, those removed as their id with "info": null"""
    import threading
    from mixlab.devices import Monitor, scan
    woken = dict(OBJECTS[3], info=dict(OBJECTS[3]["info"], state="running"))
    batches = [OBJECTS, [{"id": 21, "info": None}], [woken]]
    monitor = Monitor(fake_monitor(tmp_path, batches))
    seen = []

    def batch(objects):
        seen.append(objects)
        if len(seen) == 3:
            monitor.stop()
    thread = threading.Thread(target=lambda: monitor.run(batch))
    thread.start()
    thread.join(10)
    assert not thread.is_alive() and len(seen) == 3
    outputs, _ = scan(seen[1])
    assert [d.name for d in outputs] == ["alsa_output.speakers"]
    outputs, _ = scan(seen[2])
    assert outputs[0].state == "running"


def until(condition, what, seconds=5.0):
    """Wait for a condition (a thread's doing), failing after `seconds`"""
    import time
    t0 = time.monotonic()
    while not condition():
        assert time.monotonic() - t0 < seconds, what
        time.sleep(0.01)


def test_the_devices_are_followed_only_while_a_devices_screen_is_shown(
        project_dir, monkeypatch, tmp_path):
    """The devices screens follow PipeWire through the shared monitor, a
    change said as PipeWire tells it; going from one devices screen to
    the next keeps the monitor; once none is shown, it ends"""
    from mixlab import devices as devices_module
    from mixlab.devices import Monitor
    from mixlab.interface import MixLabInterface
    from mixlab.modes import devices as devices_mode
    from mixlab.modes.devices import DeviceInfoMode, DevicesView
    from mixlab.modes.track import TracksView
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: None)
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: [])
    monkeypatch.setattr(Monitor, "COMMAND",
                        fake_monitor(tmp_path, [OBJECTS, [{"id": 21, "info": None}]], 0.3))
    said = []
    monkeypatch.setattr(devices_mode, "devices_changed",
                        lambda interface, what: said.append(what))
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        manager.replace_mode(DevicesView(ui))
        until(lambda: said, "the device unplugged was not said")
        assert said == ["Gone: USB-C adapter Analog Stereo"]
        monitor = devices_module._monitor
        assert {o["id"] for o in devices_module.monitored_objects()} \
            == {o["id"] for o in OBJECTS} - {21}
        # A device's details over the list: the same monitor
        manager.push_mode(DeviceInfoMode(ui, devices_module.scan(OBJECTS)[0][0]))
        manager.pop_mode()
        assert devices_module._monitor is monitor
        # Another view: the monitor ended
        process = monitor._process
        manager.replace_mode(TracksView(ui))
        until(lambda: process.poll() is not None, "the monitor was not ended")
        until(lambda: devices_module._monitor is None, "the monitor was not let go")
        assert ui._devices_followed is None
        # Back: a monitor again
        manager.replace_mode(DevicesView(ui))
        until(lambda: devices_module._monitor is not None, "no monitor")
    finally:
        ui.controller.disconnect()


def test_one_monitor_is_shared_by_its_followers(monkeypatch, tmp_path):
    """Two followers, one pw-dump: the second given what the monitor has
    at once; each batch given to both; the monitor ended only once the
    last one stops following; pw_objects answers from it meanwhile"""
    import threading
    from mixlab import devices as devices_module
    from mixlab.devices import Monitor, pw_objects, subscribe
    started = []
    command = fake_monitor(tmp_path, [OBJECTS, [{"id": 21, "info": None}]], 0.5)
    monkeypatch.setattr(Monitor, "COMMAND", command)
    real_popen = devices_module.subprocess.Popen

    def popen(*args, **kwargs):
        started.append(args[0])
        return real_popen(*args, **kwargs)
    monkeypatch.setattr(devices_module.subprocess, "Popen", popen)
    first, second = [], []
    a = subscribe(lambda objects, fresh: first.append((len(objects), fresh)))
    until(lambda: first, "the first follower was given nothing")
    assert first == [(len(OBJECTS), True)]
    me = threading.current_thread()
    b = subscribe(lambda objects, fresh: second.append((len(objects), fresh,
                                                        threading.current_thread() is me)))
    # (at once, from this thread)
    assert second == [(len(OBJECTS), True, True)]
    until(lambda: len(first) == 2 and len(second) == 2, "a batch reached one follower only")
    assert first[1] == (len(OBJECTS) - 1, False) and second[1][:2] == (len(OBJECTS) - 1, False)
    assert len(pw_objects()) == len(OBJECTS) - 1
    monitor = devices_module._monitor
    a.close()
    import time
    time.sleep(devices_module.MONITOR_LINGER + 0.3)
    assert devices_module._monitor is monitor and monitor._process.poll() is None
    b.close()
    until(lambda: monitor._process.poll() is not None, "the monitor was not ended")
    until(lambda: devices_module._monitor is None, "the monitor was not let go")
    assert started == [command]


def test_noises_played_at_once_are_each_found():
    """One 20 dB under the other, in a room's noise; one not played: not"""
    import numpy as np
    from mixlab.engine import REACH, find_noise
    noises = [np.random.default_rng(seed).standard_normal(48000 * 4) for seed in (7, 8, 9)]
    lead = 60000
    room = np.random.default_rng(1).standard_normal(48000) * 0.05
    got = (noises[0][lead + 850:lead + 850 + 48000]
           - 0.1 * noises[1][lead - 300:lead - 300 + 48000] + room)
    first = lead - REACH
    assert [find_noise(got, n[first:lead + 48000 + REACH], REACH) for n in noises] \
        == [850, -300, None]
    assert find_noise(np.zeros(48000), noises[0], lead) is None


def test_outputs_measured_together_move_the_one_measured_before(monkeypatch):
    """Another start moves them all: the one not measured this time keeps
    its difference with the others"""
    from mixlab import devices as devices_module
    from mixlab.engine import calibrate, calibrate_together, calibration
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    calibrate("mic", "a", -500, 48000)
    calibrate("mic", "b", -600, 48000)
    calibrate("mic", "c", -800, 48000)
    # (b alone: b only)
    calibrate("mic", "b", -620, 48000)
    assert calibration("mic") == {"a": -500, "b": -620, "c": -800}
    lags = calibrate_together("mic", {"a": -600, "b": -720}, 48000)
    assert calibration("mic") == {"a": -600, "b": -720, "c": -900}
    assert lags == {"a": 0.0, "b": 2.5, "c": 6.25}


def test_the_outputs_a_project_plays_to_are_measured_at_once(project_dir, monkeypatch):
    from mixlab import devices as devices_module
    from mixlab import engine as engine_module
    from mixlab.engine import calibration, device_lags
    from mixlab.interface import MixLabInterface
    from mixlab.modes.devices import DeviceInfoMode
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    monkeypatch.setattr(devices_module, "pw_volume", lambda node: None)
    monkeypatch.setattr(devices_module, "alsa_controls", lambda card: [])
    speakers, phones = "alsa_output.speakers", "alsa_output.phones"
    answers = [({phones: -480, speakers: -240}, set()), ({phones: -600}, set()),
               ({phones: -600}, {speakers}), ({speakers: -240}, set()), OSError("disk full")]
    asked = []

    def together(outputs, input, rate, progress):
        asked.append((outputs, input))
        progress(3, dict.fromkeys(outputs))
        # (no take, no other measurement meanwhile)
        ui.record_toggle()
        assert ui.controller.recording is None and "Measuring" in ui.status_message
        assert ui.measure_latency() is None
        if isinstance(answers[0], Exception):
            raise answers.pop(0)
        return answers.pop(0)
    monkeypatch.setattr(engine_module, "measure_together", together)
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        ui.project.sample_rate = 48000
        ui.controller.input = "alsa_input.mic"
        by_name = {o.name: o for o in scan(OBJECTS)[0]}

        def used(interface, outputs, inputs):
            for d in outputs:
                d.users = ["Master"] if d.name == speakers else []
            return outputs, inputs
        monkeypatch.setattr(devices_module, "with_users", used)
        screen = DeviceInfoMode(ui, by_name[phones])
        ui.mode_manager.push_mode(screen)

        def measure():
            screen.selected_idx = [r.label for r in screen.rows()].index("Measure the lag")
            ui.mode_manager.process_key('enter')
            screen._thread.join()
            return ui.status_message
        assert measure().endswith("10.0 ms, lag 5.0 ms, 2 outputs measured")
        assert asked == [([phones, speakers], "alsa_input.mic")]
        assert device_lags() == {phones: 5.0}
        # One not heard: said, the other kept, and their difference
        assert "measured, but not Audioengine" in measure()
        assert calibration("alsa_input.mic") == {phones: -600, speakers: -360}
        assert device_lags() == {phones: 5.0}
        assert "came back later or sooner" in measure()
        # The one asked for not heard: nothing kept
        before = calibration("alsa_input.mic")
        assert "measured" not in measure()
        assert calibration("alsa_input.mic") == before
        # Any error: said, and no longer measuring
        assert "disk full" in measure()
        assert not ui.measuring and not screen.busy
    finally:
        ui.controller.disconnect()


class NoiseEngine:
    """An engine whose take has each output's noise `late` frames later
    than it should be (None: not heard)"""
    late: dict = {}

    def __init__(self, rate, *_):
        self.rate, self.takes = rate, 0

    def set_tracks(self, files, outputs):
        import soundfile
        self.noises = [soundfile.read(f, dtype="float32")[0] for f in files]

    def record(self, path, _):
        self.path = path

    def stop_recording(self):
        import numpy as np
        import soundfile
        self.takes += 1
        start = self.takes * self.rate
        got = np.zeros(self.rate, dtype="float32")
        for noise, late in zip(self.noises, self.late.values()):
            late = late(self.takes, float(np.abs(noise).max())) if callable(late) else late
            if late is not None:
                got += noise[start - late:start - late + self.rate]
        soundfile.write(self.path, got, self.rate, subtype="FLOAT")
        return {"path": self.path, "start": start / self.rate}

    def __getattr__(self, name):
        return lambda *args: None


@pytest.fixture
def noises(monkeypatch, tmp_path):
    import tempfile
    import time
    from mixlab import devices as devices_module, mixengine
    monkeypatch.setattr(devices_module, "pw_objects", lambda: OBJECTS)
    monkeypatch.setattr(mixengine, "Engine", NoiseEngine)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds
    monkeypatch.setattr(time, "sleep", sleep)
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    yield lambda **late: monkeypatch.setattr(NoiseEngine, "late", late)
    assert not list(tmp_path.glob("mixlab-latency-*"))


def test_outputs_measured_together_each_found_by_its_noise(noises):
    from mixlab.engine import failed_dir, measure_together
    noises(a=480, b=240)
    assert measure_together(["a", "b"], "mic", 8000) == ({"a": -480, "b": -240}, set())
    # One moving all along: told apart from one not heard
    noises(a=480, b=lambda n, peak: 20 * n)
    assert measure_together(["a", "b"], "mic", 8000) == ({"a": -480}, {"b"})
    noises(a=480, b=None)
    assert measure_together(["a", "b"], "mic", 8000) == ({"a": -480}, set())
    assert len(list(failed_dir().glob("*.wav"))) == 2


def test_the_louder_attempt_never_loses_one_found(noises):
    """b heard only once louder, a then moving: what the first attempt
    found is kept"""
    from mixlab.engine import measure_together
    starts = []

    def a(n, peak):
        starts.extend([n] if n == 1 else [])
        return 480 if len(starts) == 1 else 20 * n
    noises(a=a, b=lambda n, peak: 240 if len(starts) == 2 else None)
    assert measure_together(["a", "b"], "mic", 8000) == ({"a": -480}, set())


def test_the_engine_is_told_the_outputs_cards(monkeypatch):
    """By node, the system default's too; the master mix heard nowhere: no
    card for it"""
    import copy
    from mixlab import devices as devices_module
    from mixlab.engine import SILENT, MixEngineController, output_cards
    objects = copy.deepcopy(OBJECTS)
    monkeypatch.setattr(devices_module, "pw_objects", lambda: objects)
    outputs = scan(objects)[0]
    expected = {d.name: d.card for d in outputs if d.card is not None}
    default = next(d for d in outputs if d.default)
    assert len(expected) == 2 and default.card is not None
    assert output_cards() == {**expected, "": default.card}

    class Engine:
        def set_cards(self, main, outs):
            self.told = main, outs
    ctl = MixEngineController(output="none")
    ctl.engine = Engine()
    other = next(name for name in expected if name != default.name)
    for target, card in ((other, expected[other]), ("", default.card), (SILENT, None),
                         ("bluez_output.x", None)):
        ctl._target = target
        ctl._apply_cards()
        assert ctl.engine.told == (card, {**expected, "": default.card})
