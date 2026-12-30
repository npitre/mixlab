# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The screens: tracks, effects, parameters, details, output and export"""

import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mixlab.project import Project

from helpers import SR, AdjustInterface, StubInterface, in_loop, load, shown, typed, volume_param


def test_effects_list_keeps_the_volume_first_and_the_pan_movable(project_dir):
    from mixlab.modes.effect import EffectListMode

    class Controller:
        def rebuild_track(self, track):
            pass

    project = load(project_dir)
    ui = StubInterface(project)
    ui.controller = Controller()
    t1 = project.tracks[0]
    mode = EffectListMode(ui, 0)
    ids = lambda: [e.effect_id for e in t1.effects]
    before = ids()
    assert before == ["gain", "pan", "lowpass", "lowpass"]
    # The volume: neither moved nor deleted, nothing above it
    t1.current_effect_idx = 0
    for key in ('s-down', 's-up', 'd', 'd'):
        mode.handle_key(key)
    assert ids() == before
    # The pan: not deleted, but it moves (a lowpass before it)
    t1.current_effect_idx = 1
    mode.handle_key('d')
    mode.handle_key('d')
    assert ids() == before
    mode.handle_key('s-down')
    assert ids() == ["gain", "lowpass", "pan", "lowpass"] and t1.current_effect_idx == 2
    assert t1.pan_effect is t1.effects[2]
    mode.handle_key('s-up')
    mode.handle_key('s-up')                    # never above the volume
    assert ids() == before and t1.current_effect_idx == 1
    # Another effect goes before the pan, never before the volume
    t1.current_effect_idx = 2
    mode.handle_key('s-up')
    assert ids() == ["gain", "lowpass", "pan", "lowpass"]
    mode.handle_key('s-up')
    assert ids() == ["gain", "lowpass", "pan", "lowpass"] and t1.current_effect_idx == 1


def test_adjust_escape_puts_the_parameter_back(project_dir):
    """ESC after adjusting: the base value and the automations as they
    were, including ones added or removed meanwhile"""
    from mixlab.modes.effect import ParamAdjustMode
    from mixlab.project import Automation

    class Controller:
        current_position = 1.0                 # before marker 1: base value

        def apply_param(self, *args):
            pass

    project = load(project_dir, Controller())
    ui = AdjustInterface(project, project.param_service.controller)
    t1 = project.tracks[0]
    effect, param = t1.volume_effect, volume_param(t1)
    envelope = list(param.envelope)
    mode = ParamAdjustMode(ui, t1, effect, param)
    mode.handle_key('up')
    mode.handle_key('s-up')
    assert param._base_value != 0
    # Meanwhile: an automation removed, another added, one changed
    first, second = param.automations
    first.remove()
    second.value = 3
    marker0 = project.get_marker(0)
    added = Automation(marker0, t1, effect, param, 5.0)
    marker0.automations.append(added)
    param.automations.insert(0, added)
    mode.handle_key('escape')
    assert param._base_value == 0
    assert param.automations == [first, second] and second.value == -6
    assert first in project.get_marker(1).automations and added not in marker0.automations
    assert param.envelope == envelope
    assert ui.mode_manager.popped == 1

    # Enter keeps
    mode = ParamAdjustMode(ui, t1, effect, param)
    mode.handle_key('c-s-down')                # minimum
    mode.handle_key('enter')
    assert param._base_value != 0 and ui.mode_manager.popped == 2

    # The value typed in its field: erased, retyped, kept by Enter; the
    # arrows step from it; a letter is not typed (a global key)
    mode = ParamAdjustMode(ui, t1, effect, param)
    mode.on_enter()
    assert mode.field.text == f"{param._base_value:g}"
    mode.handle_key('c-u')
    for ch in "-4.5":
        assert mode.handle_key(ch)
    assert not mode.handle_key('m')
    assert mode.field.text == "-4.5" and param._base_value != -4.5      # not yet
    mode.handle_key('up')                      # -4.5 taken, a step up
    assert -4.5 < param._base_value < -3 and mode.field.text == f"{param._base_value:g}"
    mode.handle_key('c-u')
    mode.handle_key('-')
    mode.handle_key('6')
    mode.handle_key('enter')
    assert param._base_value == -6.0 and ui.mode_manager.popped == 3
    # Not a value: said, the screen stays
    mode = ParamAdjustMode(ui, t1, effect, param)
    mode.handle_key('c-u')
    mode.handle_key('.')
    mode.handle_key('enter')
    assert param._base_value == -6.0 and ui.mode_manager.popped == 3


def test_escape_without_change_changes_nothing(project_dir):
    from mixlab.modes.effect import ParamAdjustMode

    class Controller:
        current_position = 3.0

        def apply_param(self, *args):
            raise AssertionError("nothing to push")

    project = load(project_dir, Controller())
    project.dirty = False
    ui = AdjustInterface(project, project.param_service.controller)
    t1 = project.tracks[0]
    mode = ParamAdjustMode(ui, t1, t1.volume_effect, volume_param(t1))
    mode.handle_key('escape')
    assert not project.dirty and "put back" not in ui.status_message


def test_a_gain_given_as_a_factor_is_typed_in_db(project_dir):
    from mixlab.effects import ParamInfo
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import prompt_value
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        track = ui.project.tracks[0]
        effect = track.volume_effect
        param = effect.parameters[0]
        info = ParamInfo("Gain", 1.0, 0.01585, 63.0957, logarithmic=True, unit="G")
        asked, done = {}, []
        ui.prompt_text = lambda title, submit, initial="", **kw: asked.update(
            title=title, submit=submit, initial=initial)
        prompt_value(ui, track, effect, param, info, done.append)
        assert asked['title'] == "Value for gain-db (suggested range -36 to 36 dB)"
        assert asked['initial'] == "-60"         # (0: the floor of the steps)
        asked['submit']("6")
        assert done[0].value == pytest.approx(1.99526, abs=1e-5)
    finally:
        ui.controller.disconnect()


def test_terminal_screen_redraws_changed_rows():
    """Only the rows that changed are sent; the cursor placed last"""
    from mixlab.terminal import Screen
    sent = []
    screen = Screen(sent.append)
    screen.draw([[("class:header", " top")], [("", "one")], []], (1, 3))
    first = sent[-1]
    assert "\x1b[1;1H\x1b[K\x1b[0;7m top\x1b[0m" in first and "\x1b[2;1H\x1b[Kone" in first
    assert first.endswith("\x1b[2;4H\x1b[?25h")
    screen.draw([[("class:header", " top")], [("", "two")], []], (1, 0))
    assert "\x1b[1;1H" not in sent[-1] and "\x1b[2;1H\x1b[Ktwo" in sent[-1]
    # (a control character would move the cursor: shown as ?)
    screen.draw([[("class:header", " top")], [("", "a\x1bb")], []], (1, 0))
    assert "a?b" in sent[-1]


def test_the_mix_track_screen_shows_what_the_limiter_does(project_dir):
    """The Mix track's screen: after its meter, as on the tracks list,
    the limiter's reduction, clipped frames, or that it is bypassed"""
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        screen = EffectListMode(ui, ui.MIX)
        ui.mode_manager.push_mode(screen)

        def meter_line():
            return "".join(t for _, t in screen.view().regions[0].lines[-1])
        assert "limiting" not in meter_line()
        ui.mix_meter = (-2.34, 241)
        assert meter_line().endswith(" limiting -2.3dB clipped 241")
        ui.project.mix_track.effects[-1].enabled = False
        assert "limiter bypassed" in meter_line()
    finally:
        ui.controller.disconnect()


def test_the_effects_screen_has_the_tracks_details_above_its_effects(project_dir):
    """Enter on a track: its screen, on its selected effect; its name and
    meter at the top; above the effects, its details (name, file, offset,
    mute, solo), Up reaching them a line at a time"""
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        track = ui.project.tracks[0]
        manager.process_key('enter')
        screen = manager.current_mode
        assert isinstance(screen, EffectListMode)
        lines, at = shown(screen)
        assert lines[at].startswith(f">  1. {track.effects[0].name}")
        # (each effect's parameters under it)
        assert lines[at + 1].strip().startswith(track.effects[0].parameters[0].name + ":")
        top = ["".join(t for _, t in line) for line in screen.view().regions[0].lines]
        assert top[1] == f" Track 1 - {track.name}" and top[-1].startswith("  ")
        # The details, above the effects
        assert [line.split(":")[0] for line in lines[:at] if line.startswith("  ")
                and ":" in line and not line.startswith("   ")] == [
            "  Name", "  File", "  Offset", "  Mute", "  Solo"]
        assert lines[at - 1] == f"Effect List ({len(track.effects)})"
        manager.process_key('up')
        lines, at = shown(screen)
        assert screen.on_track and lines[at].startswith("> Solo: no")
        assert ui.status_message.startswith("Solo: no")
        # Effect keys have nothing to act on there
        manager.process_key('d')
        assert "select an effect" in ui.status_message and len(track.effects) >= 2
        for _ in range(4):
            manager.process_key('up')
        lines, at = shown(screen)
        assert lines[at].startswith(f"> Name: {track.name}")
        manager.process_key('up')
        assert ui.status_message == "Already at top"
        for _ in range(5):
            manager.process_key('down')
        assert not screen.on_track and screen.selected_effect_idx == 0
        # The speed keys work here and on the details
        manager.process_key('c-left')
        assert ui.speed < 1.0
        manager.process_key('c-down')
        assert ui.speed == 1.0
        manager.process_key('up')
        manager.process_key('c-right')
        assert ui.speed > 1.0
        manager.process_key('c-down')
        assert ui.speed == 1.0 and screen.on_track
        manager.process_key('escape')
        manager.process_key('i')
        assert "Unknown key" in ui.status_message
    finally:
        ui.controller.disconnect()


def test_the_effects_screen_ends_with_where_the_track_goes(project_dir):
    """Below the last effect, the Output line: the signal path top to
    bottom; Enter there: the output list; the effect keys refuse, a adds
    at the end"""
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    from mixlab.widgets.selector import GenericSelector
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        track = ui.project.tracks[0]
        manager.process_key('enter')
        screen = manager.current_mode
        assert isinstance(screen, EffectListMode)
        for _ in track.effects:
            manager.process_key('down')
        lines, at = shown(screen)
        assert screen.on_output and lines[at] == "> Output: Master […]"
        assert ui.status_message.startswith("Output: Master")
        manager.process_key('down')
        assert screen.on_output and "bottom" in ui.status_message
        # Effect keys have nothing to act on there
        count = len(track.effects)
        manager.process_key('b')
        assert "where it goes" in ui.status_message and all(e.enabled for e in track.effects)
        # Enter: where it goes
        manager.process_key('enter')
        assert isinstance(manager.current_mode, GenericSelector)
        manager.process_key('escape')
        assert manager.current_mode is screen and screen.on_output
        # Up: back to the last effect
        manager.process_key('up')
        assert not screen.on_output and screen.selected_effect_idx == count - 1
        # The mix track's: its device
        manager.process_key('escape')
        ui.select_track(ui.MIX)
        manager.process_key('enter')
        mix_screen = manager.current_mode
        for _ in ui.project.mix_track.effects:
            manager.process_key('down')
        lines, at = shown(mix_screen)
        assert mix_screen.on_output and lines[at].startswith("> Output: Silent, this session")
    finally:
        ui.controller.disconnect()


def test_the_output_command_lists_the_outputs_and_switches_at_once(project_dir, monkeypatch):
    # :output is the master mix's Output: the system default, the devices;
    # chosen, played to at once (here the silent output stands for it)
    # and saved with the project
    from mixlab import engine as engine_module
    from mixlab.interface import MixLabInterface
    fake = [{"name": "alsa_output.usb-speakers", "description": "USB speakers",
             "label": "USB speakers", "alsa_path": ""}]
    monkeypatch.setattr(engine_module, "output_devices", lambda: fake)
    asked = []
    monkeypatch.setattr(engine_module, "choose_device", lambda o: asked.append(o))
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        ctl, manager = ui.controller, ui.mode_manager
        assert ctl.play() and ctl.is_playing

        def keys():
            manager.process_key(':')
            typed(manager, "output")
            manager.process_key('enter')
            labels = [label for label, _ in manager.current_mode.get_items_func("")]
            assert labels == ["Device: System default (saved)", "Device: USB speakers",
                              "Silent (no sound; devices of their own still play; this "
                              "session only) (current)"]
            typed(manager, "usb")
            manager.process_key('enter')
        in_loop(keys)
        assert ui.project.mix_track.output_device == "alsa_output.usb-speakers"
        assert asked[-1] == "alsa_output.usb-speakers" and ctl.output is None
        assert ctl.is_playing and ctl.engine.output_running()
        assert ui.status_message == "Master: to Device: USB speakers"
    finally:
        ui.controller.disconnect()


def test_an_effect_is_renamed_from_the_colon_list(project_dir, tmp_path):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        manager.push_mode(EffectListMode(ui, 0))
        mode = manager.current_mode
        mode.selected_effect_idx = 1
        effect = ui.project.tracks[0].effects[1]
        assert any(kb.key == '@rename' for kb in mode.get_key_bindings())
        next(kb for kb in mode.get_key_bindings() if kb.key == '@rename').handler('@rename')
        prompt = manager.current_mode
        assert prompt is not mode and prompt.buffer.text == effect.name
        prompt.buffer.text = "Width"
        prompt._submit()
        assert manager.current_mode is mode
        assert effect.name == "Width" and ui.project.dirty
        assert ui.status_message == "Effect renamed to: Width"
        # Saved and loaded with its name
        ui.project.save(tmp_path / "p.mixlab")
        again = Project.load(tmp_path / "p.mixlab")
        assert again.tracks[0].effects[1].name == "Width"
    finally:
        ui.controller.disconnect()


def test_the_parameters_screen_has_a_name_line_to_rename_the_effect(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectParameterMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        effect = ui.project.tracks[0].effects[0]
        other = ui.project.tracks[1].effects[0]      # the same kind of effect, elsewhere
        assert other.effect_id == effect.effect_id and other.name == effect.name
        manager.push_mode(EffectParameterMode(ui, 0, 0))
        mode = manager.current_mode
        mode.on_enter()
        lines, at = shown(mode)
        assert not mode.on_name and lines[at].startswith(f"> {effect.parameters[0].name}: ")
        manager.process_key('up')                    # above the first parameter
        lines, at = shown(mode)
        assert mode.on_name and lines[at].startswith(f"> Name: {effect.name}")
        assert ui.status_message.startswith(f"Name: {effect.name}")
        assert mode.automation_target() is None      # no parameter there
        manager.process_key('z')
        assert "renames it" in ui.status_message
        manager.process_key('enter')
        prompt = manager.current_mode
        assert prompt is not mode and prompt.buffer.text == effect.name
        prompt.buffer.text = "Level"
        prompt._submit()
        assert manager.current_mode is mode and effect.name == "Level" and ui.project.dirty
        assert other.name != "Level"                 # this instance only
        manager.process_key('down')                  # back to the parameters
        assert not mode.on_name and mode.selected_param_idx == 0
        assert mode.automation_target()[2] is effect.parameters[0]
    finally:
        ui.controller.disconnect()


def test_meter_keeps_its_decimal_point_in_place():
    """The level takes 9 columns, one decimal, the point always in the
    same column: the bar never moves either.  A zero peak is -inf."""
    from mixlab.widgets.vu_meter import VUMeter

    def shown(peak):
        meter = VUMeter()
        if peak is not None:
            meter.update(0, peak)
        return meter.format(width=12)

    texts = [shown(p) for p in (1.5, 1.0, 0.999, 0.5, 10 ** (-99.9 / 20), 10 ** (-102.12 / 20),
                                10 ** (-140 / 20))]
    assert len({t.index(".") for t in texts}) == 1 and len({t.index("[") for t in texts}) == 1
    assert "-102.1 dB" in texts[5] and "+0.0 dB" in texts[2]
    assert shown(0.0).startswith("VU:   -inf dB") and shown(None).startswith("VU:   -inf dB")
    assert len({t.index("[") for t in texts + [shown(0.0)]}) == 1


def test_mute_and_solo_are_toggled_in_a_tracks_details(project_dir):
    """The details' mute and solo lines: Enter or Right toggles them, as
    m and s do anywhere"""
    from mixlab.interface import MixLabInterface
    from helpers import details
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        ui.select_track(0)
        track = ui.project.tracks[0]
        screen = details(ui, 0)
        for _ in range(3):
            manager.process_key('down')
        lines, at = shown(screen)
        assert lines[at] == "> Mute: no  Enter (or m anywhere) toggles"
        manager.process_key('enter')
        assert track.mute and "muted" in ui.status_message
        manager.process_key('m')
        assert not track.mute
        manager.process_key('down')
        lines, at = shown(screen)
        assert lines[at] == "> Solo: no  Enter (or s anywhere) toggles"
        manager.process_key('enter')
        assert track.solo and shown(screen)[0][at].startswith("> Solo: yes")
        manager.process_key('enter')
        assert not track.solo and manager.current_mode is screen
    finally:
        ui.controller.disconnect()


def test_a_track_is_given_another_file_from_its_details(project_dir):
    """Enter on the file's line: the file browser; the file chosen is
    heard at once (relative to the project), undone; one that cannot be
    read leaves the track as it was"""
    from mixlab.interface import MixLabInterface
    from helpers import details
    sf.write(project_dir / "long.wav", np.zeros(SR * 9), SR, subtype="PCM_16")
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        track = ui.project.tracks[0]
        length = ui.controller.get_length()
        screen = details(ui, 0)
        manager.process_key('down')
        for k in range(30):
            sf.write(project_dir / f"take{k:02d}.wav", np.zeros(100), SR, subtype="PCM_16")
        manager.process_key('enter')
        browser = manager.current_mode
        assert browser is not screen
        # The current file selected, the cursor on it; ten items between
        # the "More" lines
        assert browser.focus == "list"
        assert browser.filtered_items[browser.selected_index][1] == str(project_dir / "a.wav")
        from mixlab.screen import Scroll, render
        ui._size = lambda: (80, 40)
        rows, cursor = render(browser.view(), 80, 38, Scroll())
        rows = ["".join(t for _, t in r) for r in rows]
        assert rows[cursor[0]].endswith("a.wav") and rows[4].strip() == f"item {browser.selected_index + 1} of 34"
        end = rows.index("↓ More")
        assert len([r for r in rows[5:end] if r != "↑ More"]) >= 10
        browser.on_select_callback(str(project_dir / "long.wav"))
        assert manager.current_mode is screen
        assert track.file == "long.wav" and ui.project.dirty
        assert ui.controller.get_length() == pytest.approx(9.0) and length < 9.0
        assert "PCM" not in ui.status_message and "WAV, 16-bit" in ui.status_message
        lines, at = shown(screen)
        assert lines[at].startswith("> File: long.wav") and "16-bit" in lines[at + 1]
        ui.undo()
        assert track.file == "a.wav" and ui.controller.get_length() == pytest.approx(length)
        # A file the engine cannot open: unchanged
        (project_dir / "bad.wav").write_bytes(b"RIFF....not audio")
        manager.process_key('enter')
        manager.current_mode.on_select_callback(str(project_dir / "bad.wav"))
        assert track.file == "a.wav" and "unchanged" in ui.status_message
        assert ui.controller.get_length() == pytest.approx(length)
    finally:
        ui.controller.disconnect()


def test_a_tracks_offset_is_saved_typed_tuned_and_undone(project_dir):
    """A track's offset: in the file, in the track's details (typed or
    tuned by ear), in the engine (the project's length follows), undone"""
    from mixlab.interface import MixLabInterface
    from mixlab.modes.track import OffsetTuneMode, file_details, parse_offset
    from helpers import details
    assert parse_offset("0.25") == 0.25 and parse_offset("-12 ms") == -0.012
    assert parse_offset("+1.5s") == 1.5 and parse_offset("soon") is None
    assert parse_offset("44:06.5") == 2646.5 and parse_offset("-1:30") == -90
    assert parse_offset("1:02:03") == 3723 and parse_offset("--1:30") is None
    assert parse_offset("1:") is None and parse_offset("25:00:00") is None
    assert file_details(str(project_dir / "a.wav")) == "WAV, 24-bit, 48000 Hz, mono, 0:06.000"
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        track = ui.project.tracks[0]
        length = ui.controller.get_length()
        details(ui, 0)
        screen = manager.current_mode
        manager.process_key('down')
        lines, at = shown(screen)
        assert lines[at] == "> File: a.wav  Enter chooses another"
        assert lines[at + 1].strip() == "WAV, 24-bit, 48000 Hz, mono, 0:06.000"
        # Typed: 1.5 s later, the project 1.5 s longer
        manager.process_key('down')
        manager.process_key('enter')
        for _ in range(5):
            manager.process_key('backspace')
        for ch in "1.5":
            manager.process_key(ch)
        manager.process_key('enter')
        assert track.offset == 1.5 and ui.project.dirty
        assert ui.controller.get_length() == pytest.approx(length + 1.5)
        lines, at = shown(screen)
        assert lines[at].startswith("> Offset: +1.500 s")
        # Tuned by ear: Delete 1 ms later, Insert back, PageUp 100 ms
        # earlier; ESC puts it back, Enter keeps it
        manager.process_key('f')
        assert isinstance(manager.current_mode, OffsetTuneMode)
        manager.process_key('delete')
        manager.process_key('delete')
        manager.process_key('insert')
        assert track.offset == pytest.approx(1.501)
        manager.process_key('N')                    # (as PageDown, PageUp)
        assert track.offset == pytest.approx(1.601)
        manager.process_key('H')
        assert track.offset == pytest.approx(1.501)
        manager.process_key('escape')
        assert track.offset == 1.5 and manager.current_mode is screen
        manager.process_key('f')
        manager.process_key('pageup')
        manager.process_key('enter')
        assert track.offset == pytest.approx(1.4)
        assert ui.controller.get_length() == pytest.approx(length + 1.4)
        # Saved and loaded again
        ui.project.save(project_dir / "offset.mixlab")
        from mixlab.project import Project
        again = Project.load(project_dir / "offset.mixlab")
        assert again.tracks[0].offset == pytest.approx(1.4) and again.tracks[1].offset == 0.0
        assert "offset" not in again.tracks[1].to_dict()
        # Undone: back to no offset, in the engine too
        while len(manager.mode_stack) > 1:
            manager.pop_mode()
        # (changes of one setting in a row: one step)
        ui.undo()
        assert ui.status_message == "Undone: Tone A: offset +0.000 -> +1.400 s"
        assert track.offset == 0.0
        assert ui.controller.get_length() == pytest.approx(length)
    finally:
        ui.controller.disconnect()


def test_opening_a_project_describes_its_effects_and_the_add_list_waits_for_the_scan(
        project_dir, monkeypatch):
    import threading

    from mixlab import effects
    from mixlab.effects import Catalog, EffectInfo
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    from mixlab.widgets.selector import GenericSelector
    monkeypatch.setattr(effects, "_catalog", None)
    monkeypatch.setattr(effects, "_scan", None)
    monkeypatch.setattr(effects, "_described", {})
    release = threading.Event()
    scans = []

    def load_catalog(sample_rate=48000):
        scans.append(1)
        release.wait(10)
        return Catalog([EffectInfo("gain", "Gain", "MixLab", "Builtin", [])])
    monkeypatch.setattr(effects, "load_catalog", load_catalog)
    ui = MixLabInterface(output="none")
    try:
        # The project's own effects only: no scan of every plugin
        assert ui.load_project(project_dir / "test.mixlab")
        assert not scans
        assert {"gain", "pan", "lowpass"} <= set(effects._described)
        assert effects.effect_info("-eadb").params[0].name == "gain-db"
        manager = ui.mode_manager
        screen = EffectListMode(ui, 0)
        manager.push_mode(screen)
        # The add list waits for the scan (started then if it was not)
        manager.process_key('a')
        assert ui.status_message.startswith("Scanning the effect plugins")
        assert manager.current_mode is screen
        manager.process_key('a')
        release.set()
        for _ in range(200):
            if isinstance(manager.current_mode, GenericSelector):
                break
            threading.Event().wait(0.01)
        assert isinstance(manager.current_mode, GenericSelector)
        assert scans == [1] and effects.catalog_ready()
    finally:
        release.set()
        ui.controller.disconnect()


def test_the_export_screen_sets_the_projects_export_and_it_is_saved(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.export import ExportSettingsMode
    from mixlab.project import Project
    from mixlab.widgets.selector import GenericSelector
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        from mixlab.commands import CommandRegistry
        CommandRegistry(ui).execute("export")
        screen = manager.current_mode
        assert isinstance(screen, ExportSettingsMode)

        def shown():
            return "\n".join("".join(t for _, t in line)
                             for region in screen.view().regions for line in region.lines)
        text = shown()
        assert "Start: the start of the project at 0:00.000" in text
        assert "Duration: 0:06.000" in text
        assert "Format: FLAC (lossless, compressed)" in text
        assert "File: test.flac […]" in text
        assert "Compression level: 5 (0 fastest, 8 smallest) […]" in text
        assert "> Export  Enter exports" in text
        assert screen.rows() == ["start", "end", "format", "rate", "bits", "level", "file", "export"]

        def choose(row, value):
            screen.selected = row
            manager.process_key('enter')
            selector = manager.current_mode
            assert isinstance(selector, GenericSelector)
            for key in value:
                manager.process_key(key)
            manager.process_key('enter')
            assert manager.current_mode is screen
        for row, number in (("start", 1), ("end", 2)):
            choose(row, str(number))
        choose("format", "wav")
        choose("bits", "16")
        assert screen.rows() == ["start", "end", "format", "rate", "bits", "dither", "file", "export"]
        # WAV: 32-bit float too (no dither); FLAC has none: 24 bits then
        choose("bits", "32")
        assert screen.rows() == ["start", "end", "format", "rate", "bits", "file", "export"]
        assert "Sample width: 32-bit float" in shown()
        choose("format", "flac")
        assert ui.project.export.bits == 24
        choose("format", "wav")
        choose("bits", "16")
        screen.selected = "dither"
        manager.process_key('enter')
        assert not ui.project.export.dither
        assert "Duration: 0:02.000" in shown()
        assert ui.export_path() == project_dir / "test.wav"
        assert ui.project.dirty
        # Kept in the file; a marker gone: from the project's start again
        ui.project.save(project_dir / "saved.mixlab")
        again = Project.load(project_dir / "saved.mixlab")
        e = again.export
        assert (e.format, e.bits, e.dither, e.start.number, e.end.number) == ("wav", 16, False, 1, 2)
        # Opus: its bit rate, kept too
        if ui.controller.engine.opus_encoder():
            choose("format", "opus")
            assert screen.rows() == ["start", "end", "format", "rate", "opus", "file", "export"]
            choose("opus", "96")
            assert "Bit rate: 96 kbit/s (variable)" in shown()
            assert ui.export_path() == project_dir / "saved.opus"
            ui.project.save(project_dir / "saved.mixlab")
            assert Project.load(project_dir / "saved.mixlab").export.opus == 96
        again.remove_marker(1)
        assert again.export.start is None and again.export.end.number == 1
        # A project never exported has no export section
        assert 'export' not in Project.load(project_dir / "test.mixlab").to_data()['project']
    finally:
        ui.controller.disconnect()


def test_the_export_screen_says_that_its_file_exists(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.export import ExportSettingsMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        screen = ExportSettingsMode(ui)
        manager.push_mode(screen)
        note = "this file exists, and will be overwritten"

        def below():
            """The line under the File line"""
            lines = shown(screen)[0]
            return lines[next(i for i, l in enumerate(lines) if "File: " in l) + 1].strip()
        assert below() == "" and "exists" not in ui.status_message
        (project_dir / "test.flac").write_bytes(b"")
        assert below() == f"({note})"
        # Said when the screen opens, on its line, and when the name is typed
        screen.on_enter()
        assert ui.status_message.startswith(f"Export: test.flac ({note}) - ")
        manager.process_key('up')
        assert ui.status_message == f"File: test.flac ({note}) - Enter types its name"

        def name(text):
            manager.process_key('enter')
            manager.process_key('c-u')
            for c in text:
                manager.process_key(c)
            manager.process_key('enter')
        name("other")
        assert ui.status_message == "File: other.flac" and below() == ""
        name("test")
        assert ui.status_message == f"File: test.flac - {note}"
        # A track's own file: the export would be refused
        ui.project.export.format = "wav"
        name("a")
        assert ui.status_message == "File: a.wav - a track plays this file: choose another name"
        assert below() == "(a track plays this file: choose another name)"
    finally:
        ui.controller.disconnect()


def test_a_finished_export_leaves_the_export_screen_and_says_so(project_dir):
    import threading

    from mixlab.interface import MixLabInterface
    from mixlab.modes.export import ExportMode, ExportSettingsMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        below = manager.current_mode
        path = project_dir / "test.flac"
        # Cancelled: back on the export screen, to change something
        manager.push_mode(ExportSettingsMode(ui))
        export = ExportMode(ui, path, threading.Event())
        manager.push_mode(export)
        export.finish(None, None)
        assert isinstance(manager.current_mode, ExportSettingsMode)
        assert ui.status_message.startswith("Export cancelled")
        # Completed: the export screen is left, the result stays said
        export = ExportMode(ui, path, threading.Event())
        manager.push_mode(export)
        export.finish({"channels": 2, "loudness": -14.8, "true_peak": -1.0, "sample_peak": -1.2,
                       "clipped": 0}, None)
        assert manager.current_mode is below
        assert ui.status_message == ("Exported to test.flac: -14.8 LUFS, "
                                     "true peak -1.0 dBTP, no frames clipped")
    finally:
        ui.controller.disconnect()


def test_the_probe_follows_the_selection_through_the_screens(project_dir):
    """P: the probe at the selection, moving with it (tracks view: a
    track's output; its effects: just before the one selected; its
    Output line: its output), said on the status line and on the Master
    row; P again: the mix"""
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    from mixlab.modes.track import limiter_text
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager, ctl = ui.mode_manager, ui.controller
        track = ui.project.tracks[0]
        n = len(track.effects)
        ui.select_track(0)
        manager.process_key('p')
        assert ui.probing and ctl.engine.probed() == (0, n)
        assert ui.status_message == f"Probe: Track 1: {track.name}, its output"
        assert "probe: Track 1" in limiter_text(ui, ui.project.mix_track)
        # Its effects: before the one selected
        manager.process_key('enter')
        assert isinstance(manager.current_mode, EffectListMode)
        assert ctl.engine.probed() == (0, 0)
        assert ui.status_message == f"Probe: Track 1: {track.name}, before {track.effects[0].name}"
        # (its meter, at the top: the probe's)
        top = ["".join(t for _, t in line) for line in manager.current_mode.view().regions[0].lines]
        assert top[-1].startswith("  Probe: ")
        manager.process_key('down')
        assert ctl.engine.probed() == (0, 1)
        for _ in range(n):
            manager.process_key('down')
        assert manager.current_mode.on_output and ctl.engine.probed() == (0, n)
        # (the details on top: the probe stays)
        manager.process_key('up')
        assert ctl.engine.probed() == (0, n - 1)
        # The other track, from the tracks view
        manager.process_key('escape')
        manager.process_key('down')
        assert ctl.engine.probed() == (1, len(ui.project.tracks[1].effects))
        # The mix track: its output is the mix as it is
        ui.select_track(ui.MIX)
        ui.after_key()
        assert ctl.engine.probed() == (ui.controller.engine_index(ui.project.mix_track),
                                       len(ui.project.mix_track.effects))
        # Off: the mix
        manager.process_key('p')
        assert not ui.probing and ctl.engine.probed() is None and ctl.probe is None
        assert "probe" not in limiter_text(ui, ui.project.mix_track)
    finally:
        ui.controller.disconnect()


def test_on_a_tracks_details_a_adds_at_the_start_and_rename_names_the_track(project_dir):
    """On the details above the effects: a adds an effect at the start of
    the chain (after the pinned volume), :rename renames the track, f
    tunes its offset by ear from anywhere on its screen"""
    from mixlab.interface import MixLabInterface
    from mixlab.modes.track import OffsetTuneMode
    from helpers import details
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        track = ui.project.tracks[0]
        screen = details(ui, 0, "mute")
        assert screen._insert_index(track) == 1      # (after the volume)
        asked = {}
        ui.prompt_text = lambda title, submit, initial="", **kw: asked.update(
            title=title, submit=submit, initial=initial)
        next(kb for kb in screen.get_key_bindings() if kb.key == '@rename').handler('@rename')
        assert asked['title'] == "Track name" and asked['initial'] == track.name
        asked['submit']("Kick")
        assert track.name == "Kick"
        # f, from an effect: the offset tuned by ear
        screen.on_track = False
        manager.process_key('f')
        assert isinstance(manager.current_mode, OffsetTuneMode)
        manager.process_key('escape')
        assert manager.current_mode is screen
    finally:
        ui.controller.disconnect()


def test_a_fades_time_is_typed_with_its_minutes(project_dir):
    """The colon opens the list of commands on any other value"""
    from mixlab.effects import effect_info
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import ParamAdjustMode
    from mixlab.project import Effect
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        track, key = ui.project.tracks[0], ui.mode_manager.process_key
        fade = Effect("fade-in", "Fade in")
        for info in effect_info("fade-in").params:
            fade.add_parameter(info.name, info.default)
        track.effects.append(fade)
        ui.controller.rebuild_track(track)
        time, length = fade.parameters[:2]
        ui.mode_manager.push_mode(ParamAdjustMode(ui, track, fade, time))
        for ch in ("c-u", *"1:05.5", "enter"):
            key(ch)
        assert time._base_value == 65.5
        ui.mode_manager.push_mode(ParamAdjustMode(ui, track, fade, length))
        key(":")
        assert not isinstance(ui.mode_manager.current_mode, ParamAdjustMode)
    finally:
        ui.controller.disconnect()
