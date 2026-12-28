# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Buses and outputs (docs/technical/ROUTING_DESIGN.md): the project model, its file,
the engine following, solo, undo"""

import numpy as np
import pytest
import soundfile as sf
import yaml

from mixlab.interface import MixLabInterface
from mixlab.project import Project, Track

from helpers import SR


def new_bus(project, name="Drums"):
    bus = Track(name, None, bus=True)
    bus.ensure_builtin_effects()
    project.add_track(bus)
    return bus


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    interface.controller.disconnect()


def test_a_bus_is_saved_and_loaded_with_where_each_goes(project_dir):
    project = Project.load(project_dir / "test.mixlab")
    t1, t2 = project.tracks
    drums = new_bus(project)
    room = new_bus(project, "Room")
    project.set_output(t1, drums)
    project.set_output(drums, room)
    # A bus's volume and pan come after its inserts, as the mix track's;
    # no limiter
    assert [e.effect_id for e in drums.effects] == ['gain', 'pan']
    project.save(project_dir / "buses.mixlab")
    data = yaml.safe_load((project_dir / "buses.mixlab").read_text())
    saved = {t['description']: t for t in data['tracks']}
    assert saved['Drums']['bus'] is True and 'file' not in saved['Drums']
    assert saved['Tone A']['output'] == drums.track_id
    assert saved['Drums']['output'] == room.track_id
    assert 'output' not in saved['Tone B'] and 'output' not in saved['Room']
    again = Project.load(project_dir / "buses.mixlab")
    a1, a2, d, r = again.tracks
    assert d.is_bus and r.is_bus and not a1.is_bus and d.file is None
    assert again.output_of(a1) is d and again.output_of(d) is r
    assert again.output_of(a2) is None and again.output_of(r) is None
    assert again.file_tracks == [a1, a2] and again.buses == [d, r]
    assert again.validate_track_files() == []


def test_outputs_that_name_no_bus_or_loop_go_to_the_mix_track(project_dir):
    data = yaml.safe_load((project_dir / "test.mixlab").read_text())
    data['tracks'][0]['output'] = 99            # no such track
    data['tracks'][1]['output'] = 1             # a track, not a bus
    data['tracks'] += [{'track_id': 5, 'description': 'A', 'bus': True, 'output': 6},
                       {'track_id': 6, 'description': 'B', 'bus': True, 'output': 5}]
    project = Project.from_data(data, project_dir / "x.mixlab")
    t1, t2, a, b = project.tracks
    assert t1.output_id is None and t2.output_id is None
    # (one of the two feeding each other is sent to the mix track)
    assert [a.output_id, b.output_id].count(None) == 1


def test_a_bus_cannot_feed_itself(project_dir):
    project = Project.load(project_dir / "test.mixlab")
    t1 = project.tracks[0]
    a, b = new_bus(project, "A"), new_bus(project, "B")
    project.set_output(a, b)
    with pytest.raises(ValueError):
        project.set_output(b, a)
    with pytest.raises(ValueError):
        project.set_output(a, a)
    with pytest.raises(ValueError):
        project.set_output(a, t1)               # not a bus
    assert project.outputs_for(b) == []         # A goes to B: B can go to neither
    assert project.outputs_for(a) == [b]
    assert project.outputs_for(t1) == [a, b]


def test_deleting_a_bus_sends_what_went_to_it_where_it_went(project_dir):
    project = Project.load(project_dir / "test.mixlab")
    t1, t2 = project.tracks
    a, b = new_bus(project, "A"), new_bus(project, "B")
    project.set_output(t1, a)
    project.set_output(t2, a)
    project.set_output(a, b)
    project.remove_track(a)
    assert project.output_of(t1) is b and project.output_of(t2) is b


def peak(ui, name="out.flac"):
    out = ui.project.filepath.parent / name
    assert ui.controller.render_to_file(str(out))
    x, _ = sf.read(str(out))
    return np.abs(x[SR:]).max()


def test_the_engine_plays_through_buses_mutes_and_solos_them(ui):
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    ctl.toggle_mute(t2)
    alone = peak(ui)
    bus = new_bus(project)
    ctl.add_track(bus)
    assert ctl.engine_index(bus) == 2
    ctl.route(t1, bus)
    assert peak(ui) == pytest.approx(alone, abs=1e-6)
    # The bus's volume: half
    gain = bus.volume_effect.parameters[0]
    gain._base_value = -6.0206
    ctl.apply_param(bus, bus.volume_effect, gain)
    assert peak(ui) == pytest.approx(alone / 2, abs=2e-3)
    # The bus muted: silence; soloed, the engine has it, the export
    # still the mix (a solo is for listening)
    ctl.toggle_mute(bus)
    assert peak(ui) == 0.0
    ctl.solo_track(bus, True)
    assert ctl.engine.soloed() == 2
    assert peak(ui) == 0.0
    ctl.solo_track(t2, True)
    assert ctl.engine.soloed() == 1
    ctl.solo_track(t2, False)
    assert ctl.engine.soloed() is None
    ctl.toggle_mute(bus)
    # Back to the mix track
    ctl.route(t1, None)
    assert peak(ui) == pytest.approx(alone, abs=1e-6)
    with pytest.raises(ValueError):
        ctl.route(bus, bus)


def test_where_a_track_goes_is_undone_and_redone(ui):
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    ctl.toggle_mute(t2)
    bus = new_bus(project)
    gain = bus.volume_effect.parameters[0]
    gain._base_value = -6.0206
    ctl.add_track(bus)
    ui.history.note(project)
    alone = peak(ui)
    ctl.route(t1, bus)
    ui.history.note(project)
    assert peak(ui) == pytest.approx(alone / 2, abs=2e-3)
    ui.mode_manager.process_key('c-z')
    assert t1.output_id is None
    assert peak(ui) == pytest.approx(alone, abs=1e-6)
    ui.mode_manager.process_key('c-y')
    assert project.output_of(t1) is bus
    assert peak(ui) == pytest.approx(alone / 2, abs=2e-3)


def test_a_bus_is_made_and_a_track_sent_to_it_from_the_screens(ui):
    from helpers import details, shown
    manager = ui.mode_manager
    project = ui.project
    t1 = project.tracks[0]
    # New bus, from the : list of the tracks view
    manager.process_key(':')
    for c in "new bus":
        manager.process_key(c)
    manager.process_key('enter')
    for c in "Drums":
        manager.process_key(c)
    manager.process_key('enter')
    bus = project.tracks[-1]
    assert bus.is_bus and bus.name == "Drums"
    assert ui.controller.engine_index(bus) == 2
    lines, at = shown(manager.current_mode)
    assert "Drums" in lines[at] and lines[at].endswith(" bus")
    # The track's screen: its output, Enter chooses among the mix track
    # and the buses
    ui.select_track(0)
    screen = details(ui, 0)
    screen.on_track, screen.on_output = False, True
    lines, at = shown(screen)
    assert lines[at] == "> Output: Master […]"
    manager.process_key('enter')
    for c in "drums":
        manager.process_key(c)
    manager.process_key('enter')
    assert project.output_of(t1) is bus
    assert ui.status_message == "Tone A: to Drums"
    lines, at = shown(screen)
    assert lines[at].startswith("> Output: Drums")
    # A bus's details: no file, no offset; it cannot go to itself
    manager.pop_mode()
    bus_screen = details(ui, project.tracks.index(bus))
    lines, _ = shown(bus_screen)
    top = ["".join(t for _, t in line) for line in bus_screen.view().regions[0].lines]
    assert any("Track 3 - Drums (bus)" in line for line in top)
    assert not any(line.lstrip("> ").startswith(("File", "Offset")) for line in lines)
    # (under its name, what lands in it; at the bottom, its output)
    manager.process_key('down')
    assert bus_screen.details._row() == "sources"
    bus_screen.on_track, bus_screen.on_output = False, True
    manager.process_key('enter')
    lines, _ = shown(manager.current_mode)
    assert any("Master" in line for line in lines) and not any("Drums" in line for line in lines[1:])


# ----------------------------------------------------------------------
# Sends: a copy from a point of a chain to a bus
# ----------------------------------------------------------------------

def add_send(project, track, bus, index=None, db=0.0):
    from mixlab.project import Effect
    effect = Effect('send', f"Send to {bus.name}")
    effect.add_parameter('level-db', db)
    project.set_send(track, effect, bus)
    track.effects.insert(len(track.effects) if index is None else index, effect)
    return effect


def test_a_send_is_saved_and_loaded_and_goes_with_its_bus(project_dir):
    project = Project.load(project_dir / "test.mixlab")
    t1, t2 = project.tracks
    reverb = new_bus(project, "Reverb")
    send = add_send(project, t1, reverb, index=1)
    project.save(project_dir / "send.mixlab")
    data = yaml.safe_load((project_dir / "send.mixlab").read_text())
    saved = data['tracks'][1]['effects'][1]
    assert saved['effect_id'] == 'send' and saved['bus'] == reverb.track_id
    again = Project.load(project_dir / "send.mixlab")
    a1 = again.tracks[0]
    assert again.send_target(a1.effects[1]) is again.tracks[2]
    # A send making a loop: refused; a bus sending to itself too
    other = new_bus(project, "Other")
    project.set_output(reverb, other)
    with pytest.raises(ValueError):
        add_send(project, other, reverb)
    with pytest.raises(ValueError):
        add_send(project, reverb, reverb)
    # (and an output making one through a send)
    add_send(project, other, new_bus(project, "Third"))
    third = project.tracks[-1]
    with pytest.raises(ValueError):
        project.set_output(third, reverb)
    # Deleting the bus deletes the sends to it
    project.remove_track(reverb)
    assert send not in t1.effects


def test_a_send_is_heard_through_its_bus_and_solo_is_dry(ui):
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    ctl.toggle_mute(t2)
    alone = peak(ui)
    reverb = new_bus(project, "Reverb")
    gain = reverb.volume_effect.parameters[0]
    gain._base_value = -6.0206
    add_send(project, t1, reverb)
    ctl.add_track(reverb)
    # The track, and its copy at half through the bus
    assert peak(ui) == pytest.approx(alone * 1.5, abs=3e-3)
    # Soloed, the engine has it (what it plays: tests/routing.rs); the
    # export the mix all the same
    ctl.solo_track(t1, True)
    assert ctl.engine.soloed() == 0
    assert peak(ui) == pytest.approx(alone * 1.5, abs=3e-3)
    ctl.solo_track(reverb, True)
    assert ctl.engine.soloed() == 2
    assert peak(ui) == pytest.approx(alone * 1.5, abs=3e-3)
    ctl.solo_track(reverb, False)
    # The track muted: silent everywhere, its send too
    ctl.toggle_mute(t1)
    assert peak(ui) == 0.0


def test_a_send_is_added_from_a_tracks_effects_and_sent_elsewhere(ui):
    from mixlab.modes.effect import EffectListMode
    manager = ui.mode_manager
    project = ui.project
    t1 = project.tracks[0]
    for name in ("Reverb", "Delay"):
        bus = new_bus(project, name)
        ui.controller.add_track(bus)
    reverb, delay_bus = project.tracks[2], project.tracks[3]
    ui.select_track(0)
    screen = EffectListMode(ui, 0)
    manager.push_mode(screen)
    t1.current_effect_idx = 0           # after the volume: pre-fader... after it
    screen.on_track = False

    def command(name):
        from mixlab.modes.command import CommandMode
        manager.process_key(':')
        for c in name:
            manager.process_key(c)
        manager.process_key('enter')
        if isinstance(manager.current_mode, CommandMode):
            manager.process_key('enter')       # (several matched: the first)

    command("send to a bus")
    for c in "reverb":
        manager.process_key(c)
    manager.process_key('enter')
    send = t1.effects[1]
    assert send.is_send and project.send_target(send) is reverb and send.name == "Send to Reverb"
    assert ui.status_message == "Send to Reverb added after Volume/Gain, at 0 dB"
    assert t1.current_effect_idx == 1
    command("change the send destination")
    for c in "delay":
        manager.process_key(c)
    manager.process_key('enter')
    assert project.send_target(send) is delay_bus and send.name == "Send to Delay"
    # Undone: back to the reverb
    ui.history.note(project)
    manager.process_key('c-z')
    assert project.send_target(t1.effects[1]) is reverb


# ----------------------------------------------------------------------
# A bus to a device of its own (a headphone mix)
# ----------------------------------------------------------------------

def test_a_bus_to_a_device_is_saved_given_to_the_engine_and_kept_out_of_the_mix(ui):
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    ctl.toggle_mute(t2)
    alone = peak(ui)
    cue = new_bus(project, "Cue")
    ctl.add_track(cue)
    ctl.route(t1, cue)
    ui.history.note(project)
    assert peak(ui) == pytest.approx(alone, abs=1e-6)
    ctl.route_device(cue, "alsa_output.test", "Test phones")
    ui.history.note(project)
    # (the silent output starts no stream; the engine has the feed)
    assert [o[0] for o in ctl.engine.outsides()] == ["alsa_output.test"]
    assert project.output_of(cue) is None and cue.output_device == "alsa_output.test"
    # Not in the mix any more: the export (the mix) is silent
    assert peak(ui) == 0.0
    project.save(project.filepath.parent / "cue.mixlab")
    data = yaml.safe_load((project.filepath.parent / "cue.mixlab").read_text())
    saved = next(t for t in data['tracks'] if t['description'] == "Cue")
    assert saved['device'] == "alsa_output.test" and saved['device_label'] == "Test phones"
    assert 'output' not in saved
    again = Project.load(project.filepath.parent / "cue.mixlab")
    assert again.tracks[2].output_device == "alsa_output.test"
    # Its screen says where it goes
    from mixlab.modes.effect import EffectListMode
    screen = EffectListMode(ui, 2)
    assert screen._output_line_status(cue).startswith("Output: Device: Test phones")
    # Undone: back to the mix track, the engine's output gone
    ui.mode_manager.process_key('c-z')
    assert cue.output_device is None
    assert ctl.engine.outsides() == []
    assert peak(ui) == pytest.approx(alone, abs=1e-6)


def test_a_track_goes_to_a_device_or_a_stem_as_a_bus_does(ui):
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    ctl.toggle_mute(t2)
    alone = peak(ui)
    ctl.route_device(t1, "alsa_output.test", "Test phones")
    assert [o[0] for o in ctl.engine.outsides()] == ["alsa_output.test"]
    assert peak(ui) == 0.0
    ctl.route_stem(t1, "lead")
    assert ctl.engine.outsides() == [] and t1.output_device is None
    out = project.filepath.parent / "song.flac"
    result = ctl.render_to_file(str(out))
    assert [s["path"].name for s in result["stems"]] == ["lead.flac"]
    x, _ = sf.read(str(project.filepath.parent / "lead.flac"))
    assert np.abs(x).max() == pytest.approx(alone, abs=1e-3)
    project.save(project.filepath.parent / "track-out.mixlab")
    data = yaml.safe_load((project.filepath.parent / "track-out.mixlab").read_text())
    assert data['tracks'][1]['stem'] == "lead" and 'output' not in data['tracks'][1]
    assert Project.load(project.filepath.parent / "track-out.mixlab").tracks[0].output_stem == "lead"


def test_a_device_or_a_stem_takes_one_source(ui):
    # One thing plays to a device (the master mix included) and goes to a
    # stem: a bus gathers them; the system default is a device of its own
    from mixlab.project import SYSTEM_DEFAULT
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    ctl.route_device(t1, "alsa_output.test", "Test phones")
    with pytest.raises(ValueError, match="Tone A plays to Test phones.*bus"):
        project.set_output_device(t2, "alsa_output.test", "Test phones")
    with pytest.raises(ValueError, match="plays to the system default"):
        project.set_output_device(t2, SYSTEM_DEFAULT)        # the master mix's
    project.set_output_device(project.mix_track, "alsa_output.usb")
    project.set_output_device(t2, SYSTEM_DEFAULT)            # free now
    with pytest.raises(ValueError, match="Tone B plays to the system default"):
        project.set_output_device(project.mix_track, None)
    with pytest.raises(ValueError, match="Tone A plays to"):
        project.set_output_device(project.mix_track, "alsa_output.test")
    project.set_output_stem(t1, "x")
    with pytest.raises(ValueError, match="Tone A goes to the stem x.*bus"):
        project.set_output_stem(t2, "x")
    with pytest.raises(ValueError):
        project.set_output_stem(project.mix_track, "y")
    # (the system default of a track saved as such, the mix track's not)
    data = {t['description']: t for t in project.to_data(None, [t.file for t in project.tracks])['tracks']}
    assert data['Tone B']['device'] == "" and data['Master']['device'] == "alsa_output.usb"
    project.set_output_device(t2, "alsa_output.other")
    project.set_output_device(project.mix_track, None)
    assert project.mix_track.output_device is None
    data = {t['description']: t for t in project.to_data(None, [t.file for t in project.tracks])['tracks']}
    assert 'device' not in data['Master']


def test_the_master_mix_plays_to_the_projects_device_unless_told_otherwise(ui, monkeypatch):
    # (no device opened: every one chosen stands for the silent output)
    from mixlab import engine as engine_module
    asked = []

    def choose(output):
        asked.append(output)
        if output == "alsa_output.gone":
            raise RuntimeError("no such device")
        return None
    monkeypatch.setattr(engine_module, "choose_device", choose)
    ctl, project = ui.controller, ui.project
    mix = project.mix_track
    assert ctl.master_target() is None and asked == ["none"]       # --output
    ctl.route_device(mix, "alsa_output.usb", "USB DAC")
    # (chosen: the project's from now on, not --output)
    assert ctl.output is None and asked[-1] == "alsa_output.usb"
    assert mix.output_device == "alsa_output.usb" and project.dirty
    # Saved, loaded again: played to
    path = project.filepath.parent / "master.mixlab"
    project.save(path)
    asked.clear()
    assert ui.load_project(path)
    assert asked[0] == "alsa_output.usb"
    # Undone: the system default again
    ui.history.note(ui.project)
    ctl.route_device(ui.project.mix_track, "alsa_output.other")
    ui.history.note(ui.project)
    ui.mode_manager.process_key('c-z')
    assert ui.project.mix_track.output_device == "alsa_output.usb"
    assert asked[-1] == "alsa_output.usb"
    # Gone: the system default, said
    asked.clear()
    ui.project.mix_track.output_device = "alsa_output.gone"
    ctl.master_target()
    assert asked == ["alsa_output.gone", "auto"]


def test_two_settings_naming_one_device_give_it_one_stream(ui, monkeypatch):
    # The system default and a device by its name, being the same one:
    # the first plays to it, the other goes to the master mix (said)
    from mixlab import engine as engine_module
    from mixlab.project import SYSTEM_DEFAULT
    monkeypatch.setattr(engine_module, "choose_device",
                        lambda output: "alsa_output.usb" if output == "auto" else output)
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    project.set_output_device(project.mix_track, "alsa_output.hdmi")
    project.set_output_device(t1, "alsa_output.usb")
    project.set_output_device(t2, SYSTEM_DEFAULT)
    assert ctl._outputs([t1, t2], []) == [("device", "alsa_output.usb"), None]
    # (the master mix's first of all)
    ctl._target = "alsa_output.usb"
    assert ctl._outputs([t1, t2], []) == [None, None]
    ctl._target = None


def test_one_output_list_for_tracks_buses_and_the_mix(ui, monkeypatch):
    # Each lists the mix track (but itself), the buses not making a loop
    # (a bus never itself), the system default and the devices, each with
    # what plays to it, a stem; the mix track's, the devices
    from mixlab import engine as engine_module
    from helpers import details
    from mixlab.modes.track import output_choices
    fake = [{"name": "alsa_output.usb", "description": "USB DAC", "label": "USB DAC",
             "alsa_path": ""}]
    monkeypatch.setattr(engine_module, "output_devices", lambda: fake)
    project = ui.project
    t1, t2 = project.tracks
    drums, room = new_bus(project, "Drums"), new_bus(project, "Room")
    ui.controller.add_track(drums)
    ui.controller.add_track(room)
    ui.controller.route(room, drums)
    ui.controller.route_device(t2, "alsa_output.usb", "USB DAC")

    def labels(track):
        return [label for label, _ in output_choices(ui, track)]
    assert labels(t1) == ["Master (current)", "Drums", "Room", "Device: System default (used by Master)",
                          "Device: USB DAC (used by Tone B)", "A file when exporting (stem)"]
    assert labels(drums) == ["Master (current)", "Device: System default (used by Master)",
                             "Device: USB DAC (used by Tone B)", "A file when exporting (stem)",
                             "Nowhere (not heard)"]
    # (--output none here: played to nothing this session, its device saved)
    silent = "Silent (no sound; devices of their own still play; this session only)"
    assert labels(project.mix_track) == ["Device: System default (saved)",
                                         "Device: USB DAC (used by Tone B)", silent + " (current)"]
    # A device something else plays to: refused, said, nothing changed
    manager = ui.mode_manager
    screen = details(ui, 0)
    screen.on_track, screen.on_output = False, True
    manager.process_key('enter')
    for c in "usb":
        manager.process_key(c)
    manager.process_key('enter')
    assert t1.output_device is None and project.output_of(t1) is None
    assert "Tone B plays to USB DAC" in ui.status_message and "bus" in ui.status_message
    # The mix track's details: its sample rate; its output at the bottom
    manager.pop_mode()
    mix_screen = details(ui, ui.MIX)
    assert mix_screen.details.rows() == ("rate",)
    assert mix_screen._output_line_status(project.mix_track).startswith(
        "Output: Silent, this session (saved: Device: System default)")
    # (a device not there now, still listed: its own)
    ui.controller.route_device(t2, "alsa_output.gone", "Old phones")
    assert labels(t2)[-2:] == ["Device: Old phones (not there) (current)",
                               "A file when exporting (stem)"]


def test_the_master_mix_silent_for_a_session_its_device_kept(ui, monkeypatch):
    # Silent in its list: played to nothing (a stream linked to nothing,
    # the devices of their own still playing), the project unchanged;
    # a device chosen then: the project's again
    from mixlab import engine as engine_module
    from mixlab.modes.track import choose_output, output_choices
    monkeypatch.setattr(engine_module, "output_devices", lambda: [
        {"name": "alsa_output.usb", "description": "USB DAC", "label": "USB DAC",
         "alsa_path": ""}])
    monkeypatch.setattr(engine_module, "choose_device",
                        lambda o: engine_module.SILENT if o == "silent" else o)
    ctl, project, manager = ui.controller, ui.project, ui.mode_manager
    started = []
    monkeypatch.setattr(ctl, "_start_main", started.append)
    mix = project.mix_track
    ctl.route_device(mix, "alsa_output.usb", "USB DAC")
    assert started == ["alsa_output.usb"]
    project.dirty = False

    def pick(words):
        choose_output(ui, mix)
        for c in words:
            manager.process_key(c)
        manager.process_key('enter')
    pick("silent")
    assert started[-1] == engine_module.SILENT and ctl.output == "silent"
    assert mix.output_device == "alsa_output.usb" and not project.dirty
    assert ui.status_message == ("Master: to Silent, this session "
                                 "(saved: Device: USB DAC)")
    assert [label for label, _ in output_choices(ui, mix)][1] == "Device: USB DAC (saved)"
    # (the Master row leaves its device out: its details say it)
    from mixlab.modes.track import TracksView
    rows = ["".join(t for _, t in line) for region in TracksView(ui).view().regions
            for line in region.lines]
    master = next(r for r in rows if r.strip().startswith(mix.name))
    assert " to " not in master and "Silent" not in master
    pick("usb")
    assert started[-1] == "alsa_output.usb" and ctl.output is None
    assert ui.status_message == "Master: to Device: USB DAC"


def test_a_device_not_there_is_waited_for_and_said_once(ui, monkeypatch):
    # A device of its own not there waits, said once; the moment PipeWire
    # announces it (its monitor: see _watch_outputs), its stream is
    # started again (Engine::revive_outputs), said too.  Nothing is
    # restarted while nothing changes.
    from mixlab.logger import get_logger
    from test_devices import OBJECTS
    ctl = ui.controller
    said = []
    monkeypatch.setattr(get_logger(), "warning", said.append)
    monkeypatch.setattr(get_logger(), "info", said.append)
    phones = next(o for o in OBJECTS if o.get("id") == 21)
    without = [o for o in OBJECTS if o is not phones]

    class Engine:
        revived = 0
        restarted: list = []

        def revive_outputs(self):
            self.revived += 1
            return []

        def restart_outputs(self, names):
            self.restarted = self.restarted + list(names)
            return list(names)

        def set_cards(self, main, outs):
            pass
    real, ctl.engine = ctl.engine, Engine()
    try:
        ctl._output_nodes = {"alsa_output.phones"}
        ctl._waiting = set()
        for _ in range(3):
            ctl._outputs_seen(without)
        assert said == ["Device alsa_output.phones is not there: what goes to it waits for "
                        "it (not played elsewhere)"]
        assert ctl.engine.restarted == [] and ctl.engine.revived == 0
        ctl._outputs_seen(OBJECTS)
        assert said[-1] == "Device alsa_output.phones: playing"
        assert ctl.engine.restarted == ["alsa_output.phones"]
        ctl._outputs_seen(OBJECTS)
        assert ctl.engine.restarted == ["alsa_output.phones"] and len(said) == 2
        # Unplugged and plugged in again: started again again (whether its
        # stream ran before or not)
        ctl._outputs_seen(without)
        ctl._outputs_seen(OBJECTS)
        assert ctl.engine.restarted == ["alsa_output.phones"] * 2 and len(said) == 4
        # (just started: a stream that did not run started again, should
        # its device have come meanwhile)
        ctl._outputs_seen(OBJECTS, fresh=True)
        assert ctl.engine.revived == 1 and len(said) == 4
    finally:
        ctl.engine = real


def test_pipewire_is_followed_only_while_a_device_of_its_own_is_named(
        ui, monkeypatch, tmp_path):
    # PipeWire is followed (the shared monitor) while a track or bus plays
    # to a device of its own, and no longer when none does; what it tells
    # reaches _outputs_seen
    from mixlab import devices as devices_module
    from mixlab.devices import Monitor
    from test_devices import OBJECTS, fake_monitor, until
    ctl = ui.controller
    monkeypatch.setattr(Monitor, "COMMAND", fake_monitor(tmp_path, [OBJECTS]))
    seen = []
    monkeypatch.setattr(ctl, "_outputs_seen", lambda objects, fresh=False: seen.append(fresh))

    class Engine:
        def output_running(self):
            return True

        def set_cards(self, main, outs):
            pass
    real_engine, ctl.engine = ctl.engine, Engine()
    real_given, real_target = ctl._given, ctl._target
    try:
        ctl._target = ""
        ctl._given = [("device", "alsa_output.phones"), None]
        ctl._watch_outputs()
        assert ctl._outputs_followed is not None
        until(lambda: seen, "nothing reached _outputs_seen")
        assert seen[0] is True
        monitor = devices_module._monitor
        # The system default, alone: followed too (it may become another)
        ctl._given = [("device", ""), None]
        ctl._watch_outputs()
        assert ctl._outputs_followed is not None and not ctl._output_nodes
        # No device of their own any more: not followed, the monitor ended
        ctl._given = [None, None]
        ctl._watch_outputs()
        assert ctl._outputs_followed is None
        until(lambda: monitor._process.poll() is not None, "the monitor was not ended")
    finally:
        ctl._given, ctl._target = [], real_target
        ctl._watch_outputs()
        ctl._given, ctl.engine = real_given, real_engine


def test_a_bus_made_a_stem_is_exported_beside_the_mix(ui):
    from mixlab.engine import describe_export
    from helpers import details
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    drums = new_bus(project, "Drums")
    ctl.add_track(drums)
    ctl.route(t1, drums)
    # From the bus's screen: Output, "A file when exporting", its name
    manager = ui.mode_manager
    screen = details(ui, 2)
    screen.on_track, screen.on_output = False, True
    manager.process_key('enter')
    for c in "file when":
        manager.process_key(c)
    manager.process_key('enter')
    for _ in "Drums":
        manager.process_key('backspace')
    for c in "kit":
        manager.process_key(c)
    manager.process_key('enter')
    assert drums.output_stem == "kit" and ui.status_message.startswith("Drums: a stem, kit")
    assert screen._output_line_status(drums).startswith("Output: Stem: kit")
    out = project.filepath.parent / "song.flac"
    result = ctl.render_to_file(str(out))
    stem = project.filepath.parent / "kit.flac"
    assert stem.exists() and [str(s["path"]) for s in result["stems"]] == [str(stem)]
    x, _ = sf.read(str(stem))
    mix, _ = sf.read(str(out))
    assert np.abs(x[SR:]).max() > 0.1          # Tone A, in the stem...
    # ...not in the mix: Tone B only, at its own level
    ctl.toggle_mute(t1)
    alone_b = peak(ui, "b.flac")
    assert np.abs(mix[SR:]).max() == pytest.approx(alone_b, abs=1e-6)
    assert describe_export(result).endswith("; 1 stem: kit.flac")


def test_two_buses_swapped_reach_the_engine(ui):
    # X <- Y becomes Y <- X: one output at a time, a step would make a loop
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    ctl.toggle_mute(t2)
    alone = peak(ui)
    x, y = new_bus(project, "X"), new_bus(project, "Y")
    ctl.add_track(x)
    ctl.add_track(y)
    ctl.route(t1, x)
    ctl.route(y, x)
    project.set_output(y, None)
    project.set_output(x, y)
    ctl.apply_routing()
    assert project.output_of(x) is y and project.output_of(y) is None
    assert peak(ui) == pytest.approx(alone, abs=1e-6)


def test_a_bus_made_first_leaves_the_rate_to_the_first_file(tmp_path, monkeypatch):
    import numpy as np
    from mixlab.modes import track as T
    sf.write(tmp_path / "t.wav", np.zeros(4410), 44100, subtype="PCM_16")
    import mixlab.file_utils as FU
    monkeypatch.setattr(FU, "select_file_interactive",
                        lambda **kw: kw["on_success"](str(tmp_path / "t.wav")))
    ui = MixLabInterface(output="none")
    try:
        project = ui.ensure_project()
        ui.controller.add_track(new_bus(project, "Reverb"))
        assert project.sample_rate != 44100
        T.TracksView(ui)._add_track()
        assert [t.name for t in project.file_tracks] == ["t"]
        assert project.sample_rate == 44100
        # (the engine made for the bus alone: made anew at that rate)
        assert ui.controller.engine.sample_rate == 44100
    finally:
        ui.controller.disconnect()


def test_a_soloed_track_deleted_leaves_nothing_soloed(ui):
    # Its node index then names the bus after it: not soloed for that
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    bus = new_bus(project)
    ctl.add_track(bus)
    ctl.solo_track(t2, True)
    assert ctl.engine.soloed() == 1
    project.remove_track(t2)
    ctl.remove_track(t2)
    assert ctl.engine_index(bus) == 1
    assert ctl.engine.soloed() is None


def test_a_stem_named_as_a_path_is_not_loaded(project_dir):
    data = yaml.safe_load((project_dir / "test.mixlab").read_text())
    data['tracks'] += [{'track_id': 5, 'description': 'A', 'bus': True, 'stem': '../../x'},
                       {'track_id': 6, 'description': 'B', 'bus': True, 'stem': 'Drums'}]
    (project_dir / "paths.mixlab").write_text(yaml.safe_dump(data))
    project = Project.load(project_dir / "paths.mixlab")
    a, b = project.buses
    assert a.output_stem is None and b.output_stem == "Drums"
    with pytest.raises(ValueError):
        project.set_output_stem(b, "sub/x")


# ----------------------------------------------------------------------
# The master mix sent to a bus (a bus of its own, to a device)
# ----------------------------------------------------------------------

def test_the_master_mix_sends_only_to_a_bus_of_its_own_which_goes_nowhere_first(project_dir):
    from mixlab.project import Effect
    project = Project.load(project_dir / "test.mixlab")
    t1, t2 = project.tracks
    mix = project.mix_track
    phones, drums = new_bus(project, "Phones"), new_bus(project, "Drums")
    project.set_output(t1, drums)
    # (a bus something goes to: not offered, refused)
    assert project.mix_targets() == [phones]
    send = Effect('send', "Send to Phones")
    send.add_parameter('level-db', 0.0)
    with pytest.raises(ValueError):
        project.set_send(mix, send, drums)
    # Going to the mix track, it goes nowhere now
    assert project.set_send(mix, send, phones)
    mix.effects.append(send)
    assert phones.output_nowhere and project.output_text(phones) == "Nowhere"
    assert project.mix_fed(phones) and not project.mix_fed(drums)
    # Nothing else to it, nothing from it, never back to the mix
    assert phones not in project.outputs_for(t2) and project.outputs_for(phones) == []
    with pytest.raises(ValueError):
        project.set_output(t2, phones)
    with pytest.raises(ValueError):
        project.set_output(phones, None)
    with pytest.raises(ValueError):
        project.set_output_stem(phones, "phones")
    other = Effect('send', "Send to Phones")
    other.add_parameter('level-db', 0.0)
    with pytest.raises(ValueError):
        project.set_send(t2, other, phones)
    with pytest.raises(ValueError):
        project.set_send(phones, other, drums)
    # A device: kept by a later send (it goes nowhere only from a bus or the mix)
    project.set_output_device(phones, "alsa_output.test", "Test phones")
    assert not project.set_send(mix, send, phones) and phones.output_device == "alsa_output.test"
    project.set_output_nowhere(phones)
    # Saved and loaded
    project.save(project_dir / "phones.mixlab")
    data = yaml.safe_load((project_dir / "phones.mixlab").read_text())
    assert next(t for t in data['tracks'] if t['description'] == "Phones")['output'] == 'nowhere'
    again = Project.load(project_dir / "phones.mixlab")
    bus = next(t for t in again.tracks if t.name == "Phones")
    sent = next(e for e in again.mix_track.effects if e.is_send)
    assert bus.output_nowhere and again.send_target(sent) is bus


def test_a_master_mix_send_in_a_file_breaking_the_rules_is_mended(project_dir):
    path = project_dir / "test.mixlab"
    data = yaml.safe_load(path.read_text())
    data['tracks'].append({'track_id': 50, 'description': "Phones", 'bus': True})
    data['tracks'].append({'track_id': 51, 'description': "Fed", 'bus': True})
    data['tracks'][1]['output'] = 51
    # (the mix track: track 0, without a file)
    mix = {'track_id': 0, 'description': "Master"}
    data['tracks'].insert(0, mix)
    mix.setdefault('effects', []).extend([
        {'effect_id': 'send', 'name': "Send to Phones", 'bus': 50,
         'parameters': [{'name': 'level-db', 'value': 0.0}]},
        {'effect_id': 'send', 'name': "Send to Fed", 'bus': 51,
         'parameters': [{'name': 'level-db', 'value': 0.0}]}])
    (project_dir / "rules.mixlab").write_text(yaml.safe_dump(data))
    project = Project.load(project_dir / "rules.mixlab")
    phones = next(t for t in project.tracks if t.name == "Phones")
    sends = [e for e in project.mix_track.effects if e.is_send]
    # (to the bus going to the mix track: nowhere now; to a bus a track
    # goes to: the send goes nowhere)
    assert project.send_target(sends[0]) is phones and phones.output_nowhere
    assert project.send_target(sends[1]) is None


def test_the_master_mix_sent_to_a_bus_from_its_effects_to_a_device_and_undone(ui, monkeypatch):
    from mixlab import engine as engine_module
    from mixlab.modes.command import CommandMode
    from mixlab.modes.effect import EffectListMode
    from mixlab.modes.track import output_choices
    fake = [{"name": "alsa_output.usb", "description": "USB DAC", "label": "USB DAC",
             "alsa_path": ""}]
    monkeypatch.setattr(engine_module, "output_devices", lambda: fake)
    ctl, project, manager = ui.controller, ui.project, ui.mode_manager
    mix = project.mix_track
    alone = peak(ui)
    phones = new_bus(project, "Phones")
    ctl.add_track(phones)
    ui.history.note(project)
    ui.select_track(ui.MIX)
    manager.push_mode(EffectListMode(ui, ui.MIX))
    manager.process_key(':')
    for c in "send to a bus":
        manager.process_key(c)
    manager.process_key('enter')
    if isinstance(manager.current_mode, CommandMode):
        manager.process_key('enter')
    for c in "phones":
        manager.process_key(c)
    manager.process_key('enter')
    send = next(e for e in mix.effects if e.is_send)
    assert project.send_target(send) is phones and phones.output_nowhere
    assert "Phones now goes nowhere: choose its device" in ui.status_message
    ui.history.note(project)
    assert ctl._given[ctl._order.index(phones)] == "nowhere"
    # The mix as it was (the bus is not in it, nor exported)
    assert peak(ui) == pytest.approx(alone, abs=1e-6)
    # Its outputs: the devices, nowhere
    assert [label for label, _ in output_choices(ui, phones)] == [
        "Device: System default (used by Master)", "Device: USB DAC",
        "Nowhere (it gets the master mix: a device, or nowhere) (current)"]
    ctl.route_device(phones, "alsa_output.usb", "USB DAC")
    ui.history.note(project)
    assert [o[0] for o in ctl.engine.outsides()] == ["alsa_output.usb"]
    # Undone (the device, then the send: the bus back to the mix), redone
    manager.pop_mode()
    manager.process_key('c-z')
    assert phones.output_nowhere and ctl.engine.outsides() == []
    manager.process_key('c-z')
    assert not any(e.is_send for e in project.mix_track.effects)
    assert project.output_of(phones) is None and not phones.output_nowhere
    # (the engine too: back from nowhere to the mix track)
    assert ctl._given[ctl._order.index(phones)] is None
    manager.process_key('c-y')
    manager.process_key('c-y')
    phones = next(t for t in project.tracks if t.name == "Phones")
    assert project.mix_fed(phones) and phones.output_device == "alsa_output.usb"
    assert [o[0] for o in ctl.engine.outsides()] == ["alsa_output.usb"]


def test_a_bus_the_master_mix_feeds_on_the_masters_own_device_goes_nowhere(ui):
    # The master mix plays to a device, the bus it feeds names that same
    # device: one stream per device, the master mix's first; the bus
    # cannot go back to the master mix, as another would: nowhere.  Its
    # device kept, undone and redone through the engine.
    from mixlab.project import Effect
    ctl, project, manager = ui.controller, ui.project, ui.mode_manager
    phones = new_bus(project, "Phones")
    ctl.add_track(phones)
    ui.history.note(project)
    send = Effect('send', "Send to Phones")
    send.add_parameter('level-db', 0.0)
    project.set_send(project.mix_track, send, phones)
    project.mix_track.effects.insert(0, send)
    ctl.apply_routing()
    ctl.rebuild_track(project.mix_track)
    ui.history.note(project)
    ctl._target = "alsa_output.usb"
    try:
        ctl.route_device(phones, "alsa_output.usb", "USB DAC")
        ui.history.note(project)
        assert phones.output_device == "alsa_output.usb"
        assert ctl._given[ctl._order.index(phones)] == "nowhere"
        manager.process_key('c-z')
        assert phones.output_nowhere and "refused" not in ui.status_message
        manager.process_key('c-z')
        assert not phones.output_nowhere and project.output_of(phones) is None
        # (the engine follows a bus back from nowhere to the master mix)
        assert ctl._given[ctl._order.index(phones)] is None
        manager.process_key('c-y')
        assert ctl._given[ctl._order.index(phones)] == "nowhere"
        manager.process_key('c-y')
        assert ctl._given[ctl._order.index(phones)] == "nowhere"
        assert phones.output_device == "alsa_output.usb" and "refused" not in ui.status_message
    finally:
        ctl._target = None


def test_a_buss_details_list_what_lands_in_it(ui):
    """A bus has no file: its details have a Sources line instead, and
    Enter there lists them in a screen of their own, a line each (a
    track's output, a send with its level); Enter on one shows that
    track's effects, the send selected.  Its title numbers it as a
    track: "Track 3 - Reverb (bus)\""""
    from mixlab.modes.effect import EffectListMode
    from mixlab.modes.source_list import SourceListMode
    from helpers import details, shown
    ctl, project, manager = ui.controller, ui.project, ui.mode_manager
    t1, t2 = project.tracks
    reverb = new_bus(project, "Reverb")
    ctl.add_track(reverb)
    screen = details(ui, 2)
    info = screen.details
    assert info.rows() == ("name", "sources", "folded", "mute", "solo")
    assert "nothing yet" in info._describe("sources")
    ctl.route(t1, reverb)
    add_send(project, t2, reverb)
    ctl.rebuild_track(t2)
    assert info.rows() == ("name", "sources", "folded", "mute", "solo")
    assert info._describe("sources") == "Sources: 2 - Enter lists them"
    assert info._describe("folded").startswith("Sources shown: in the tracks view too")
    top = ["".join(t for _, t in line) for line in screen.view().regions[0].lines]
    assert " Track 3 - Reverb (bus)" in top
    lines = ["".join(t for _, t in line) for line in screen.view().regions[1].lines]
    assert any(line.strip() == "Sources: 2 […]" for line in lines)
    # Enter on the Sources line: the list, a line each
    info.selected_idx = 1
    manager.process_key('enter')
    listed = manager.current_mode
    assert isinstance(listed, SourceListMode)
    assert ui.status_message == "Sources of Reverb: 2"
    send = next(e for e in t2.effects if e.is_send)
    lines, at = shown(listed)
    assert lines[0] == "Sources - Reverb (2)"
    assert lines[at] == f"> {t1.name} (its output)"
    assert lines[at + 1] == f"  {t2.name}: {send.name}, +0.0 dB"
    # Enter on the send: its track's effects, the send selected
    manager.process_key('down')
    manager.process_key('enter')
    effects = manager.current_mode
    assert isinstance(effects, EffectListMode) and effects.track_index == 1
    assert t2.effects[effects.selected_effect_idx] is send and not effects.on_track
    manager.pop_mode()
    # Enter on the output: its track's effects, on its Output line
    manager.process_key('up')
    manager.process_key('enter')
    assert manager.current_mode.on_output and manager.current_mode.track_index == 0
    # Back to the list, then Left to the bus's screen
    manager.pop_mode()
    manager.process_key('left')
    assert manager.current_mode is screen


def test_a_sends_bus_is_a_line_of_its_parameters(ui):
    """A send's parameters: its name, To (the bus it sends to: Enter
    chooses another, or nowhere), its level"""
    from mixlab.modes.effect import EffectParameterMode
    from mixlab.widgets.selector import GenericSelector
    from helpers import shown
    ctl, project, manager = ui.controller, ui.project, ui.mode_manager
    t1 = project.tracks[0]
    reverb, delay_bus = new_bus(project, "Reverb"), new_bus(project, "Delay")
    for bus in (reverb, delay_bus):
        ctl.add_track(bus)
    send = add_send(project, t1, reverb)
    ctl.rebuild_track(t1)
    ui.history.note(project)
    screen = EffectParameterMode(ui, 0, t1.effects.index(send))
    manager.push_mode(screen)
    lines, at = shown(screen)
    assert lines[at].startswith("> level-db: ") and "  To: Reverb […]" in lines
    manager.process_key('up')
    lines, at = shown(screen)
    assert screen.on_to and lines[at].startswith("> To: Reverb […]")
    assert screen.automation_target() is None
    manager.process_key('up')
    assert screen.on_name and not screen.on_to
    manager.process_key('down')
    manager.process_key('enter')
    assert isinstance(manager.current_mode, GenericSelector)
    for c in "delay":
        manager.process_key(c)
    manager.process_key('enter')
    assert manager.current_mode is screen
    assert project.send_target(send) is delay_bus and send.name == "Send to Delay"
    assert shown(screen)[0][shown(screen)[1]].startswith("> To: Delay […]")
    # The engine follows; undone, back to the reverb
    i = t1.effects.index(send)
    assert ctl._effect_specs(t1)[i]["bus"] == ctl._bus_index(delay_bus)
    ui.history.note(project)
    manager.process_key('c-z')
    assert project.send_target(send) is reverb


def test_a_folded_bus_shows_its_sources_on_its_screen_only(ui):
    """Folded, a bus's sources leave the tracks view (Up/Down pass them),
    its row says how many it gathers; its screen lists them still; back
    from one, the selection is on the bus.  Saved and loaded."""
    from mixlab.modes.track import TracksView
    from helpers import details, shown
    ctl, project, manager = ui.controller, ui.project, ui.mode_manager
    t1, t2 = project.tracks
    vocal = new_bus(project, "Vocal")
    ctl.add_track(vocal)
    ctl.route(t1, vocal)
    screen = details(ui, 2)
    info = screen.details
    info.selected_idx = info.rows().index("folded")
    info._edit()
    assert vocal.folded and "shown here only" in ui.status_message
    while not isinstance(manager.get_current_mode(), TracksView):
        manager.process_key('left')
    view = manager.get_current_mode()
    lines, _ = shown(view)
    assert not any(" Tone A " in line for line in lines)
    assert any("Vocal" in line and "bus of 1" in line for line in lines)
    ui.select_track(ui.MIX)
    manager.process_key('down')
    assert ui._get_current_track() is t2
    manager.process_key('down')
    assert ui._get_current_track() is vocal
    manager.process_key('up')
    manager.process_key('up')
    assert ui._get_current_track() is project.mix_track
    # Back from the track it gathers: on the bus
    ui.current_track_idx = project.tracks.index(t1)
    view.on_enter()
    assert ui._get_current_track() is vocal
    project.save(project.filepath.parent / "folded.mixlab")
    loaded = Project.load(project.filepath.parent / "folded.mixlab")
    assert [t.folded for t in loaded.tracks] == [False, False, True]


def test_a_track_duplicated(ui):
    """:duplicate in the tracks view: a copy right after the track, its
    file, offset, effects with their values (automation too) and output;
    the original left as it is"""
    project, manager = ui.project, ui.mode_manager
    tone = project.tracks[0]
    tone.offset = 0.25
    ui.select_track(project.tracks.index(tone))
    manager.process_key(':')
    for key in "duplicate":
        manager.process_key(key)
    manager.process_key('enter')
    copy = project.tracks[1]
    assert copy.name == "Tone A copy" and copy is not tone and ui._get_current_track() is copy
    assert ui.status_message == "Tone A copy: a copy of Tone A"
    assert copy.file == tone.file and copy.offset == 0.25 and copy.output_id == tone.output_id
    assert [e.effect_id for e in copy.effects] == [e.effect_id for e in tone.effects]
    src, new = tone.volume_effect.parameters[0], copy.volume_effect.parameters[0]
    assert [(a.marker, a.value) for a in new.automations] == \
        [(a.marker, a.value) for a in src.automations] and src.automations
    assert ui.controller.engine_index(copy) is not None


def test_the_tracks_view_fits_80_columns(ui, monkeypatch):
    """On 80 columns, no row of the tracks view is cut: where a track goes
    is in sight, the meters giving way, and what the limiter does.  Wider:
    whole meters."""
    from mixlab.terminal import text_width
    from helpers import shown
    ctl, project = ui.controller, ui.project
    t1, t2 = project.tracks
    size = [80, 25]
    monkeypatch.setattr(ui, "_size", lambda: tuple(size))
    view = ui.mode_manager.get_current_mode()

    def rows():
        lines, _ = shown(view)
        lines = [line for line in lines if "dB" in line]
        assert all(text_width(line) <= size[0] for line in lines)
        assert len({line.index("dB") for line in lines}) == 1      # (aligned)
        return lines

    t1.description = "Overhead ride side far left 12"
    bus = new_bus(project, "Drums")
    ctl.add_track(bus)
    ctl.route(t1, bus)
    mix, first, second, last = rows()
    assert first.endswith(" to Drums") and "[" in first and "\u2026" in first
    assert last.endswith(" bus")
    # The limiter at work: the Master row's meter leaves; frames clipped
    # too, no room for both: these
    ui.mix_meter = (-12.3, 0)
    assert rows()[0].endswith("dB limiting -12.3dB")
    ui.mix_meter = (-12.3, 1234)
    assert rows()[0].endswith(" clipped 1234") and "limiting" not in rows()[0]
    # A bus with a long name: no meters, its name's ends kept
    bus.description = "All the drums and the percussions of the evening"
    assert "[" not in rows()[1] and rows()[1].endswith("evening")
    size[0] = 160
    assert all(f"[{' ' * 12}]" in line for line in rows())
    assert rows()[1].endswith(f" to {bus.name}")
    assert rows()[0].endswith(" limiting -12.3dB clipped 1234")
