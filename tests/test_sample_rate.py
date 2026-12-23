# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The project's sample rate changed (:sample-rate): the engine made anew
at it, the position kept, a step of the history"""

import pytest

from mixlab.commands import CommandRegistry, file_rates
from mixlab.interface import MixLabInterface
from mixlab.modes.track import TracksView
from mixlab.widgets.selector import GenericSelector


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    interface.controller.disconnect()


def choose(ui, text):
    """Run :sample-rate and choose the row the text filters to"""
    CommandRegistry(ui).execute("sample-rate")
    selector = ui.mode_manager.current_mode
    assert isinstance(selector, GenericSelector)
    for c in text:
        ui.mode_manager.process_key(c)
    ui.mode_manager.process_key('enter')


def test_the_rates_offered_say_how_many_files_are_at_each(ui):
    rate = ui.project.sample_rate
    assert file_rates(ui) == {rate: 2}
    CommandRegistry(ui).execute("sample-rate")
    selector = ui.mode_manager.current_mode
    labels = [label for label, _ in selector.get_items_func("")]
    assert f"{rate} Hz (current): 2 track files at this rate" in labels
    assert "96000 Hz" in labels and "44100 Hz" in labels
    # (a rate typed that is not in the list: offered too)
    assert [v for _, v in selector.get_items_func("32000")] == ["32000"]
    ui.mode_manager.process_key('escape')
    assert ui.status_message == f"Sample rate unchanged: {rate} Hz"


def test_the_rates_are_told_without_reading_the_files_again(ui, monkeypatch):
    # (hundreds of pieces of a few files on a network's disk: the menu took
    # seconds to appear)
    import soundfile
    rate = ui.project.sample_rate
    TracksView(ui)._duplicate_track()
    assert len(ui.project.file_tracks) == 3
    read = []
    monkeypatch.setattr(soundfile, "info", lambda path: read.append(path))
    # A file played by two tracks counts once
    assert file_rates(ui) == {rate: 2}
    assert read == []


def test_a_new_rate_makes_the_engine_anew_and_is_undone(ui):
    ctl, project = ui.controller, ui.project
    old = project.sample_rate
    ctl.seek(2.5)
    choose(ui, "96000")
    assert project.sample_rate == 96000 and ctl.engine.sample_rate == 96000
    assert project.dirty
    assert ui.status_message == ("Sample rate 96000 Hz: the mix and playback, and exports by default; "
                                 "2 track files resampled")
    assert abs(ctl.current_position - 2.5) < 0.01
    # (the tracks play at the new rate: still 6 seconds long)
    assert abs(ctl.get_length() - 6.0) < 0.01
    assert ui.history.steps[-1].say == f"sample rate {old} -> 96000 Hz"
    # Undone: the engine at the old rate again; redone: at the new one
    assert ui.undo()
    assert project.sample_rate == old and ctl.engine.sample_rate == old
    assert abs(ctl.current_position - 2.5) < 0.01
    assert ui.redo()
    assert ctl.engine.sample_rate == 96000


def test_the_rate_is_saved_and_loaded(ui, tmp_path):
    choose(ui, "88200")
    path = tmp_path / "saved.mixlab"
    ui.project.save(path)
    assert "sample_rate: 88200" in path.read_text()


def test_the_rate_is_not_changed_while_recording(ui):
    ctl = ui.controller
    ctl.recording = {"path": "x.flac", "track": None}
    try:
        CommandRegistry(ui).execute("sample-rate")
        assert not isinstance(ui.mode_manager.current_mode, GenericSelector)
        assert ui.status_message.startswith("Stop recording first")
    finally:
        ctl.recording = None


def test_the_master_mixs_details_have_a_sample_rate_line(ui):
    """The master mix's screen: its Sample rate above its effects, whose
    Enter offers the same list as :sample-rate"""
    from mixlab.modes.effect import EffectListMode
    from helpers import shown
    manager = ui.mode_manager
    ui.select_track(ui.MIX)
    manager.process_key('enter')
    screen = manager.current_mode
    assert isinstance(screen, EffectListMode)
    rate = ui.project.sample_rate
    lines, at = shown(screen)
    assert f"  Sample rate: {rate} Hz […]" in lines
    for _ in range(screen.selected_effect_idx + 1):
        manager.process_key('up')
    lines, at = shown(screen)
    assert lines[at].startswith(f"> Sample rate: {rate} Hz […]")
    assert ui.status_message == f"Sample rate: {rate} Hz - Enter chooses another"
    manager.process_key('enter')
    assert isinstance(manager.current_mode, GenericSelector)
    for c in "96000":
        manager.process_key(c)
    manager.process_key('enter')
    assert manager.current_mode is screen
    assert ui.controller.engine.sample_rate == 96000
    lines, at = shown(screen)
    assert lines[at].startswith("> Sample rate: 96000 Hz […]")


def test_the_rate_each_export_format_is_written_at():
    from mixlab.engine import export_rate
    from mixlab.project import ExportSettings
    s = ExportSettings()
    assert export_rate(s, 44100) == 44100          # the master mix's
    s.rate = 96000
    assert export_rate(s, 44100) == 96000          # its own
    s.format = "mp3"
    assert export_rate(s, 44100) == 48000          # MP3: at most 48 kHz
    s.rate = 88200
    assert export_rate(s, 44100) == 44100          # (a multiple of 11025)
    s.rate = None
    assert export_rate(s, 192000) == 48000
    s.format = "opus"
    s.rate = 96000
    assert export_rate(s, 44100) == 48000          # Opus: always 48 kHz


def test_the_exports_rate_is_saved_with_its_settings():
    from mixlab.project import ExportSettings
    s = ExportSettings()
    assert "sample_rate" not in s.to_dict() and s.is_default()
    s.rate = 96000
    assert s.to_dict()["sample_rate"] == 96000
    assert ExportSettings.from_dict(s.to_dict(), {}).rate == 96000
    assert ExportSettings.from_dict({"sample_rate": 12}, {}).rate is None


def test_the_export_screen_has_a_sample_rate_line(ui):
    """The master mix's rate by default; another chosen, the plugins said
    to run at it; Opus always 48 kHz, nothing to choose"""
    from mixlab.modes.export import ExportSettingsMode
    manager = ui.mode_manager
    rate = ui.project.sample_rate
    screen = ExportSettingsMode(ui)
    manager.push_mode(screen)
    assert screen.describe("rate") == f"Sample rate: the master mix's ({rate} Hz)"
    screen.selected = "rate"
    manager.process_key('enter')
    assert isinstance(manager.current_mode, GenericSelector)
    for c in "96000":
        manager.process_key(c)
    manager.process_key('enter')
    assert manager.current_mode is screen and ui.project.export.rate == 96000
    assert screen.describe("rate") == "Sample rate: 96000 Hz; the plugins run at this rate"
    # (MP3: 48 kHz, the project's own here, so the plugins run as heard)
    ui.project.export.format = "mp3"
    assert screen.describe("rate") == ("Sample rate: 96000 Hz, 48000 Hz in MP3 (it holds no "
                                       "more than 48 kHz)") and rate == 48000
    ui.project.export.format = "opus"
    assert screen.describe("rate").startswith("Sample rate: 48000 Hz (Opus is always 48 kHz)")
    manager.process_key('enter')
    assert manager.current_mode is screen and ui.status_message == "Opus is always 48 kHz"


def test_an_export_is_written_at_its_own_rate(ui, tmp_path):
    import soundfile as sf
    ui.project.export.rate = 96000
    out = tmp_path / "mix96.flac"
    result = ui.controller.render_to_file(str(out), settings=ui.project.export)
    assert result is not None
    info = sf.info(str(out))
    assert info.samplerate == 96000
    assert abs(info.duration - ui.controller.get_length()) < 0.01


def test_playback_goes_on_through_a_rate_change(ui):
    """Playing when the rate changes: playing again at the new rate, from
    where it was; stopped, it stays stopped"""
    ctl = ui.controller
    ctl.seek(1.0)
    assert ctl.play() and ctl.is_playing
    choose(ui, "96000")
    assert ctl.engine.sample_rate == 96000 and ctl.is_playing
    assert 0.9 < ctl.current_position < 2.0
    ctl.pause()
    choose(ui, "44100")
    assert ctl.engine.sample_rate == 44100 and not ctl.is_playing
    # (an undo too: it plays on if it was playing; the two changes made
    # in a row are one step, as a value adjusted several times is)
    ctl.play()
    assert ui.history.steps[-1].say == "sample rate 48000 -> 44100 Hz"
    assert ui.undo()
    assert ctl.engine.sample_rate == 48000 and ctl.is_playing



# A PipeWire graph cut down: a sink taking 32 to 96 kHz, another taking
# 48 kHz only, the default the first; the graph at 48 kHz, allowed to
# switch to 44.1 kHz too
GRAPH = [
    {"id": 20, "type": "PipeWire:Interface:Node", "info": {
        "props": {"media.class": "Audio/Sink", "node.name": "alsa_output.dac",
                  "node.description": "USB DAC"},
        "params": {"EnumFormat": [{"mediaSubtype": "raw", "format": "S24LE",
                                   "rate": {"default": 48000, "min": 32000, "max": 96000},
                                   "channels": 2}]}}},
    {"id": 21, "type": "PipeWire:Interface:Node", "info": {
        "props": {"media.class": "Audio/Sink", "node.name": "alsa_output.phones",
                  "node.description": "Phones"},
        "params": {"EnumFormat": [{"mediaSubtype": "raw", "format": "S16LE", "rate": 48000,
                                   "channels": 2}]}}},
    {"id": 30, "type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "settings"},
     "metadata": [{"subject": 0, "key": "clock.rate", "type": "", "value": 48000},
                  {"subject": 0, "key": "clock.allowed-rates", "type": "",
                   "value": "[ 44100 48000 ]"}]},
    {"id": 31, "type": "PipeWire:Interface:Metadata", "props": {"metadata.name": "default"},
     "metadata": [{"key": "default.audio.sink", "value": {"name": "alsa_output.dac"}}]},
]


def test_what_pipewire_does_with_each_rate():
    from mixlab.devices import rate_note
    # (as it is: the device takes it, and PipeWire may switch to it)
    assert rate_note(44100, "alsa_output.dac", GRAPH) == ("USB DAC plays it as it is", "")
    assert rate_note(48000, "", GRAPH) == ("USB DAC plays it as it is", "")
    # (the device takes it, PipeWire does not switch to it)
    assert rate_note(96000, "alsa_output.dac", GRAPH) == (
        "PipeWire converts it to 48000 Hz for USB DAC",
        "USB DAC could play it as it is if PipeWire's clock.allowed-rates included it")
    # (the device does not take it)
    assert rate_note(44100, "alsa_output.phones", GRAPH) == (
        "PipeWire converts it to 48000 Hz for Phones", "Phones does not take 44100 Hz")
    # (the graph's rate not known: converted, to what not said)
    no_clock = [o for o in GRAPH if (o.get("props") or {}).get("metadata.name") != "settings"]
    assert rate_note(96000, "alsa_output.phones", no_clock)[0] == (
        "PipeWire converts it for Phones")
    # (silent, or a device not there: nothing said)
    assert rate_note(48000, None, GRAPH) == ("", "")
    assert rate_note(48000, "alsa_output.gone", GRAPH) == ("", "")


def test_the_rate_list_and_the_master_mixs_details_say_what_pipewire_does(ui, monkeypatch):
    from mixlab import devices
    from helpers import details, shown
    monkeypatch.setattr(devices, "pw_objects", lambda: GRAPH)
    monkeypatch.setattr(ui.controller, "_heard_node", lambda: "alsa_output.phones")
    rate = ui.project.sample_rate
    assert rate == 48000
    CommandRegistry(ui).execute("sample-rate")
    labels = [label for label, _ in ui.mode_manager.current_mode.get_items_func("")]
    assert ("48000 Hz (current): 2 track files at this rate, Phones plays it as it is"
            in labels)
    assert "96000 Hz: PipeWire converts it to 48000 Hz for Phones" in labels
    ui.mode_manager.process_key('escape')
    screen = details(ui, ui.MIX)
    lines, _ = shown(screen)
    assert "        Phones plays it as it is" in lines
    choose(ui, "96000")
    assert ui.mode_manager.current_mode is screen
    lines, _ = shown(screen)
    assert "        PipeWire converts it to 48000 Hz for Phones" in lines
    assert "        Phones does not take 96000 Hz" in lines
    # The system's default changes with the same key (the output as
    # chosen): the note follows once it is old enough
    from mixlab.modes import track as track_mode
    monkeypatch.setattr(ui.controller, "_heard_node", lambda: "alsa_output.dac")
    assert "        Phones does not take 96000 Hz" in shown(screen)[0]
    monkeypatch.setattr(track_mode, "RATE_NOTE_AGE", 0.0)
    lines, _ = shown(screen)
    assert not any("Phones" in line for line in lines)


def test_an_undone_rate_change_is_refused_while_recording(ui):
    """Undo, redo and remote changes of the rate are refused mid-take, as
    :sample-rate is: the project and the engine stay as they are"""
    ctl = ui.controller
    choose(ui, "96000")
    ctl.recording = {"path": "x.flac", "track": None}
    try:
        engine = ctl.engine
        ui.undo()
        assert ui.project.sample_rate == 96000 and ctl.engine is engine
        assert ui.status_message.startswith("Cannot undo: ")
        assert "stop it first" in ui.status_message
    finally:
        ctl.recording = None
    ui.undo()
    assert ui.project.sample_rate == 48000 and ctl.engine.sample_rate == 48000


def test_a_rate_that_cannot_start_leaves_the_rate_as_it_was(ui, monkeypatch):
    """The new engine's output refusing to start: the rate before, its
    engine running, and nothing changed in the project"""
    ctl = ui.controller
    real = ctl._start_main

    def start(target):
        if ctl.engine.sample_rate == 96000:
            raise RuntimeError("the device refuses")
        real(target)
    monkeypatch.setattr(ctl, "_start_main", start)
    choose(ui, "96000")
    assert ui.project.sample_rate == 48000 and ctl.engine.sample_rate == 48000
    assert not ui.project.dirty
    assert "Sample rate unchanged (48000 Hz)" in ui.status_message
