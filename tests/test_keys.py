# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Keys: what each does on the screens, and the help listing them"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from helpers import shown


def test_key_names_in_help():
    from mixlab.modes.help import HelpMode
    mode = HelpMode.__new__(HelpMode)
    assert mode._format_key('c-s-left') == 'Ctrl+Shift+Left'
    # (an action with no key of its own: its name in the : list)
    assert mode._format_key('@rename') == ':rename'
    assert mode._format_key('a-x') == 'Alt+X'
    assert mode._format_key('M') == 'Shift+M'


def test_every_key_action_is_in_the_command_list():
    from mixlab.mode_manager import ModeManager
    from mixlab.modes.command import KEY_PREFIX, key_actions
    from mixlab.modes.track import TracksView

    class Interface:
        status_message = ""
        project = None

    interface = Interface()
    interface.mode_manager = ModeManager(interface)
    interface.mode_manager.mode_stack.append(TracksView(interface))
    actions = {text: (keys, key) for text, keys, key in key_actions(interface)}
    # Mode keys, keys doing the same thing together, then the global keys
    # (the new marker key: not a console here, so the US keyboard's)
    assert actions["New marker here"] == ("\\", "\\")
    assert actions["The track's screen: its details, meter, effects"] == ("Enter", "enter")
    assert actions["Previous view (tracks, markers, scenes, devices)"] == ("Left or Shift+Left", "left")
    assert actions["Forward 8 s"] == ("End or Shift+B", "end")
    assert actions["Mute/unmute current track"] == ("m", "m")
    assert actions["Volume up (+1 dB)"] == ("= or +", "=")
    # Filtering matches words of the description or the key
    from mixlab.modes.command import CommandMode
    mode = CommandMode.__new__(CommandMode)
    mode.interface = interface
    mode.key_actions = key_actions(interface)
    interface.command_registry = type("R", (), {"get_filtered_commands": lambda self, t: []})()
    assert mode._get_commands("mute") == [("Mute/unmute current track [m]", KEY_PREFIX + "m")]
    assert ("Back 1 minute [PageUp or Shift+H]", KEY_PREFIX + "pageup") in mode._get_commands("minute")


def test_key_sequences():
    """What terminals send, as the keys the screens bind: xterm's and the
    Linux console's sequences, the modified editing keys in the tilde
    form (the console with KT_CSI keys), Alt as Escape then the key"""
    from mixlab.terminal import KeyDecoder

    def keys(*chunks):
        decoder = KeyDecoder()
        out = []
        for chunk in chunks:
            out += decoder.feed(chunk)
        return out + decoder.flush()

    assert keys("\x1b[2;5~", "\x1b[1;2~", "\x1b[6;6~", "\x1b[1;6A", "\x1b[1;6B") == [
        "c-insert", "s-home", "c-s-pagedown", "c-s-up", "c-s-down"]
    assert keys("\x1b[1;4A", "\x1b[1;7B", "\x1b[1;8A", "\x1b[1;3D", "\x1b[3;3~") == [
        "a-s-up", "a-c-down", "a-c-s-up", "a-left", "a-delete"]
    assert keys("\x1b[A\x1bOB\x1b[H\x1bOF\x1b[1~\x1b[4~\x1b[3~\x1b[5~\x1b[6~\x1b[2~") == [
        "up", "down", "home", "end", "home", "end", "delete", "pageup", "pagedown", "insert"]
    assert keys("\x1b[[A\x1b[15~\x1bOP\x1b[Z") == ["f1", "f5", "f1", "s-tab"]
    # F1-F5 every way: the Linux console's ESC [ [ A-E, VT220's ESC [ 11-15 ~,
    # xterm's ESC O P-S (F1-F4) with modifiers in either form
    assert keys("\x1b[[B\x1b[[E\x1b[12~\x1bOQ\x1b[1;2P\x1bO2P\x1bO5S\x1b[15;5~") == [
        "f2", "f5", "f2", "f2", "s-f1", "s-f1", "c-f4", "c-f5"]
    # (the console's Shift+F3 to Shift+F10: F13-F20)
    assert keys("\x1b[25~\x1b[34~") == ["f13", "f20"]
    assert keys("a\r\t\x7f\x08\x1a\x19 é:") == [
        "a", "enter", "tab", "backspace", "backspace", "c-z", "c-y", " ", "é", ":"]
    # Alt: Escape then the key; Escape Tab is the console's Shift+Tab
    assert keys("\x1bx\x1b\t\x1b\x1b[C") == ["a-x", "s-tab", "a-right"]
    # (two Escapes pressed quickly, or one held, are Escapes)
    assert keys("\x1b\x1b\x1b") == ["escape"] * 3
    assert keys("\x1b\x1bx") == ["escape", "a-x"]
    # A lone Escape only once nothing follows (flush); a sequence cut in
    # two reads still one key; unknown sequences are dropped whole
    decoder = KeyDecoder()
    assert decoder.feed("\x1b") == [] and decoder.pending()
    assert decoder.feed("[1;5") == [] and decoder.feed("C") == ["c-right"]
    assert decoder.feed("\x1b") == [] and decoder.flush() == ["escape"]
    assert keys("\x1b[200~x") == ["x"] and keys("\x1b[?1;2c") == []
    # UTF-8 split between reads
    decoder = KeyDecoder()
    assert decoder.feed("é".encode()[:1]) == [] and decoder.feed("é".encode()[1:]) == ["é"]


def test_shift_arrows_go_through_the_four_views():
    from mixlab.modes.devices import DevicesView
    from mixlab.modes.marker import MarkersView
    from mixlab.modes.scene import ScenesView
    from mixlab.modes.top import TopView
    from mixlab.modes.track import TracksView
    assert TopView.views() == [TracksView, MarkersView, ScenesView, DevicesView]


def test_shift_arrows_leave_a_screen_for_the_next_view(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.marker import MarkerScreen, MarkersView
    from mixlab.modes.scene import ScenesView
    from mixlab.modes.track import TracksView
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        manager.replace_mode(MarkersView(ui))
        manager.push_mode(MarkerScreen(ui, ui.project.markers[1]))
        manager.process_key('s-left')
        assert [type(m) for m in manager.mode_stack] == [TracksView]
        manager.replace_mode(MarkersView(ui))
        manager.push_mode(MarkerScreen(ui, ui.project.markers[1]))
        manager.process_key('s-right')
        assert [type(m) for m in manager.mode_stack] == [ScenesView]
        # Not while typing: the prompt stays
        ui.prompt_text("Name", lambda text: None)
        manager.process_key('s-left')
        assert len(manager.mode_stack) == 2
        manager.pop_mode()
        # In a top view, plain Left and Right go through the views, stopping
        # at either end as a list does; Enter opens, ESC comes back
        from mixlab.modes.devices import DevicesView
        manager.process_key('right')
        assert [type(m) for m in manager.mode_stack] == [DevicesView]
        manager.process_key('right')
        assert [type(m) for m in manager.mode_stack] == [DevicesView]
        assert ui.status_message == "Already at the last view (Devices)"
        manager.process_key('left')
        assert [type(m) for m in manager.mode_stack] == [ScenesView]
        manager.process_key('left')
        assert [type(m) for m in manager.mode_stack] == [MarkersView]
        manager.process_key('left')
        assert [type(m) for m in manager.mode_stack] == [TracksView]
        manager.process_key('left')
        assert [type(m) for m in manager.mode_stack] == [TracksView]
        assert ui.status_message == "Already at the first view (Tracks)"
        # (Shift+Left there from a screen above it: said, the screen left open)
        manager.push_mode(MarkerScreen(ui, ui.project.markers[1]))
        manager.process_key('s-left')
        assert isinstance(manager.current_mode, MarkerScreen) and "first view" in ui.status_message
        manager.pop_mode()
        manager.process_key('right')
        assert [type(m) for m in manager.mode_stack] == [MarkersView]
        manager.process_key('enter')
        assert isinstance(manager.current_mode, MarkerScreen)
        manager.process_key('escape')
        assert [type(m) for m in manager.mode_stack] == [MarkersView]
    finally:
        ui.controller.disconnect()


def test_volume_pan_mute_solo_keys_show_on_the_row_without_moving_the_cursor(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.marker import MarkersView
    from mixlab.modes.track import TracksView
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        assert isinstance(manager.get_current_mode(), TracksView)
        ui.select_track(1)
        track = ui._get_current_track()
        track.pan = 50.0
        ui._seen_seq = ui._status_seq
        manager.process_key('j')
        manager.process_key('j')
        # (the pan as the track list shows it, not 0-100)
        assert ui.status_message.startswith(f"{track.name}: pan L10")
        manager.process_key('=')
        assert ui.status_message.startswith(f"{track.name}: volume")
        manager.process_key('m')
        assert ui.status_message == f"Track {track.name} muted"
        manager.process_key('s')
        assert ui.status_message.startswith(f"Track {track.name} soloed")
        # (not a new status for _follow_cursor: the cursor stays on the row)
        assert ui._status_seq == ui._seen_seq
        # Elsewhere, the row isn't shown: the cursor goes to the status line
        manager.replace_mode(MarkersView(ui))
        manager.process_key('l')
        assert ui.status_message.startswith(f"{track.name}: pan L5")
        assert ui._status_seq != ui._seen_seq
    finally:
        ui.controller.disconnect()


def test_renaming_has_no_key_but_is_in_the_action_list(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.command import CommandMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        ui.select_track(0)
        manager = ui.mode_manager
        manager.push_mode(CommandMode(ui))
        # (by its name, as a command: "bus" finds new-bus; words in any
        # order, a part of each, find a command too)
        assert ("rename - Rename the track", "rename") in manager.current_mode._get_commands("rename")
        assert [v for _, v in manager.current_mode._get_commands("bus")][0] == "new-bus"
        assert "save-as" in [v for _, v in manager.current_mode._get_commands("as sav")]
        # Its name typed, Enter: run
        for k in "rename":
            manager.process_key(k)
        manager.process_key('enter')
        assert type(manager.current_mode).__name__ not in ("TracksView", "CommandMode")
    finally:
        ui.controller.disconnect()


def test_enter_with_nothing_found_says_so_and_keeps_the_text(project_dir):
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        for k in ":tune-join":              # (a piece's: not in this view)
            manager.process_key(k)
        commands = manager.current_mode
        for keys in (['enter'], ['down', 'enter']):
            for k in keys:
                manager.process_key(k)
            assert manager.current_mode is commands
            assert ui.status_message == "No action or command of this screen matches: tune-join"
            assert commands.selector.text_input.text == "tune-join"
        # Corrected, it is run
        manager.process_key('c')
        for _ in "tune-joinc":
            manager.process_key('backspace')
        for k in "rename":
            manager.process_key(k)
        manager.process_key('enter')
        assert manager.current_mode is not commands
    finally:
        ui.controller.disconnect()


def test_enter_on_a_value_opens_the_adjust_screen(project_dir):
    """An effect's number, a marker's automation, a scene's value: Enter
    opens the adjust screen (stepped or typed there)"""
    from mixlab.interface import MixLabInterface
    from mixlab.layers import Scene
    from mixlab.modes.effect import EffectParameterMode, ParamAdjustMode
    from mixlab.modes.marker import MarkerScreen
    from mixlab.modes.scene import SceneScreen
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        track = ui.project.tracks[0]
        param = track.volume_effect.parameters[0]
        manager.push_mode(EffectParameterMode(ui, 0, 0))
        manager.process_key('enter')
        adjust = manager.current_mode
        assert isinstance(adjust, ParamAdjustMode) and adjust.param is param
        manager.process_key('escape')
        # A marker's automation: its value, not the base value
        marker = next(m for m in ui.project.markers if m.automations)
        auto = marker.automations[0]
        screen = MarkerScreen(ui, marker)
        manager.push_mode(screen)
        screen.selected_idx = screen._row_list().index(("auto", auto))
        manager.process_key('enter')
        adjust = manager.current_mode
        assert isinstance(adjust, ParamAdjustMode) and adjust.value == auto.value
        manager.process_key('escape')
        manager.pop_mode()
        # A scene's value
        scene = Scene("Talk")
        scene.set_value(track, track.volume_effect, param, -3.0)
        ui.project.scenes.append(scene)
        screen = SceneScreen(ui, scene)
        manager.push_mode(screen)
        screen.selected_idx = 3
        manager.process_key('enter')
        adjust = manager.current_mode
        assert isinstance(adjust, ParamAdjustMode) and adjust.value == -3.0
    finally:
        ui.controller.disconnect()


def test_enter_opens_or_changes_the_selection_and_right_does_not(project_dir):
    """Right is not a way in (Left/Right go through the top views): Enter
    is, here on the name lines"""
    from mixlab.interface import MixLabInterface
    from mixlab.modes.marker import MarkerScreen
    from helpers import details
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        # Track details: the name line first; Enter there asks for the name
        details(ui, 0)
        screen = manager.current_mode
        lines, at = shown(screen)
        assert lines[at].startswith("> Name:") and lines[at + 1].startswith("  File:")
        manager.process_key('down')
        assert ui.status_message.startswith("File: ")
        manager.process_key('right')
        assert manager.current_mode is screen and "Unknown key" in ui.status_message
        manager.process_key('enter')
        assert manager.current_mode is not screen      # the file browser
        manager.process_key('escape')
        assert manager.current_mode is screen and ui.status_message == "File unchanged"
        manager.process_key('up')
        manager.process_key('enter')
        assert manager.current_mode is not screen      # the name prompt
        while len(manager.mode_stack) > 1:
            manager.pop_mode()
        # Marker screen: Enter on its name line
        manager.push_mode(MarkerScreen(ui, ui.project.markers[1]))
        screen = manager.current_mode
        assert screen._row() == ("label",)
        manager.process_key('enter')
        assert manager.current_mode is not screen
        while len(manager.mode_stack) > 1:
            manager.pop_mode()
        # Scene screen: its name line first
        from mixlab.layers import Scene
        from mixlab.modes.scene import SceneScreen
        scene = Scene("Talk")
        ui.project.scenes.append(scene)
        manager.push_mode(SceneScreen(ui, scene))
        screen = manager.current_mode
        assert screen._row() == ("name",)
        manager.process_key('enter')
        assert manager.current_mode is not screen
    finally:
        ui.controller.disconnect()


def test_the_key_above_enter_from_the_console_keymap(monkeypatch):
    import fcntl
    import struct

    from mixlab import keyboard
    from mixlab.modes.base import is_special
    from mixlab.modes.help import format_key

    def ioctl(fd, request, arg):
        assert request == keyboard.KDGKBENT
        table, code, _ = struct.unpack('BBH', arg)
        # (cf: <; a dead key; ca: à as a character, a letter, in Unicode)
        value = {43: ord('<'), 26: 0x402, 1: 0x0e0, 2: 0xbe0, 3: 0xf0e0}[code]
        return struct.pack('BBH', table, code, value)
    monkeypatch.setattr(fcntl, 'ioctl', ioctl)
    assert keyboard.console_char(43, fd=0) == '<'
    assert keyboard.console_char(26, fd=0) is None
    assert [keyboard.console_char(code, fd=0) for code in (1, 2, 3)] == ['à'] * 3
    # '<' is a key like another (only '<numbers>' and the like are not)
    assert not is_special('<') and is_special('<numbers>')
    assert format_key('<') == '<'


def test_the_new_marker_key_chosen(project_dir, monkeypatch):
    """:set-marker-key: any key but those that are the same everywhere or
    already used; saved, and in force in the screens open"""
    from mixlab import keyboard
    from mixlab.engine import config_dir
    from mixlab.interface import MixLabInterface
    from mixlab.modes.marker import MarkerKeyMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager, usual = ui.mode_manager, keyboard.key_above_enter()

        def choose(*keys):
            ui.command_registry.execute("set-marker-key")
            for key in keys:
                assert isinstance(manager.current_mode, MarkerKeyMode)
                manager.process_key(key)

        from mixlab.modes.command import CommandMode
        CommandMode(ui)                             # (makes the registry)
        choose()
        assert f"now {usual}:" in ui.status_message
        for key in (' ', 'enter', 'up', 's-left', 'insert', 'end', 'pageup', 'tab', 's-tab',
                    'backspace', 'delete', 'c-z', 'f1', 'a', 'R', '5', *keyboard.USED):
            manager.process_key(key)
            assert isinstance(manager.current_mode, MarkerKeyMode), key
            assert ui.status_message.endswith("press another key, or ESC"), key
        manager.process_key('escape')
        assert ui.status_message == "New marker key unchanged"
        assert keyboard.marker_key() == usual
        before = len(ui.project.markers)
        choose('ù')
        assert ui.status_message == "New marker key: ù (saved)"
        manager.process_key(usual)                  # (no longer)
        assert len(ui.project.markers) == before
        ui.controller.seek(1.0)
        manager.process_key('ù')
        assert len(ui.project.markers) == before + 1
        said = "".join(t for region in manager.current_mode.view().regions
                       for line in region.lines for _, t in line)
        assert "ù new marker" in said
        # Read again at the next start; what cannot be is left aside
        keyboard._chosen_marker_key.cache_clear()
        assert keyboard.marker_key() == 'ù'
        (config_dir() / "keys.yaml").write_text("new_marker: q\n")
        keyboard._chosen_marker_key.cache_clear()
        assert keyboard.marker_key() == usual
        # The usual one chosen again: kept too, for a console where the key
        # above Enter types something else
        choose('#')
        choose(usual)
        assert keyboard.marker_key() == usual
        monkeypatch.setattr(keyboard, "key_above_enter", lambda: "<")
        keyboard._chosen_marker_key.cache_clear()
        assert keyboard.marker_key() == usual
    finally:
        ui.controller.disconnect()


def test_the_characters_used_are_not_offered_as_the_marker_key(project_dir):
    """keyboard.USED: those bound where the new marker key works"""
    from mixlab import keyboard
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode
    from mixlab.modes.piece_list import PieceListMode
    from mixlab.modes.top import TopView
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        screens = [view(ui) for view in TopView.views()]
        screens += [EffectListMode(ui, 0), PieceListMode(ui, ui.project.tracks[0]),
                    ui.mode_manager.global_hotkeys]
        keys = {b.key for screen in screens for b in screen.get_key_bindings()} | {'?'}
        used = {k for k in keys if len(k) == 1 and not k.isalnum() and k != ' '}
        assert used - {keyboard.marker_key()} == set(keyboard.USED)
    finally:
        ui.controller.disconnect()


def test_enter_in_the_effect_list_opens_the_parameters(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode, EffectParameterMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        manager.push_mode(EffectListMode(ui, 0))
        manager.process_key('enter')
        assert isinstance(manager.current_mode, EffectParameterMode)
    finally:
        ui.controller.disconnect()


def test_seeking_keys_leave_the_cursor_where_it_is(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.marker import MarkersView
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        for mode in (None, MarkersView(ui)):
            if mode:
                manager.replace_mode(mode)
            ui._seen_seq = ui._status_seq
            for key in ('end', 'delete', 'pagedown', 'insert', 'home', 'pageup', *'BVNFGH'):
                manager.process_key(key)
                assert ui.status_message.startswith("Seeked to ")
                assert ui._status_seq == ui._seen_seq
            # Space neither
            manager.process_key(' ')
            assert ui.status_message == "Playing..." and ui._status_seq == ui._seen_seq
            manager.process_key(' ')
            assert ui.status_message.startswith("Paused at") and ui._status_seq == ui._seen_seq
    finally:
        ui.controller.disconnect()


def test_r_repeats_the_passage_just_heard_and_the_time_keys_move_it(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.marker import MarkersView
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        ctl = ui.controller
        manager = ui.mode_manager
        length = ctl.get_length()
        assert length > 4
        # Shorter passages first: the test project is short
        for _ in range(3):
            manager.process_key(',')
        assert "Repeat length 3 s" in ui.status_message and not ctl.repeating
        ctl.seek(4.0)
        ui._seen_seq = ui._status_seq
        manager.process_key('r')
        assert ctl.repeating == pytest.approx((1.0, 4.0))
        assert ctl.is_looping and ui.status_message.startswith("Repeating (r to play on) 3 s")
        assert ui._status_seq == ui._seen_seq           # (the cursor stays)
        # The time keys move it, by their usual amounts
        manager.process_key('delete')
        assert ctl.repeating == pytest.approx((2.0, 5.0))
        manager.process_key('insert')
        manager.process_key('insert')
        assert ctl.repeating == pytest.approx((0.0, 3.0))
        manager.process_key('insert')                   # (not before the start)
        assert ctl.repeating == pytest.approx((0.0, 3.0))
        # , and .: its length, its end kept; in another view too
        manager.replace_mode(MarkersView(ui))
        manager.process_key('delete')
        manager.process_key(',')
        assert ctl.repeating == pytest.approx((2.0, 4.0))
        # Another seek leaves it, playback going on
        ctl.seek(1.0)
        assert not ctl.repeating and ctl.is_playing
        manager.process_key('r')
        assert ctl.repeating
        manager.process_key('r')
        assert not ctl.repeating and ctl.is_playing and "Repeat off" in ui.status_message
        # Space pauses it, still repeated, and plays it on again; the
        # time keys move it, paused
        manager.process_key('r')
        passage = ctl.repeating
        manager.process_key(' ')
        assert ctl.repeating == passage and not ctl.is_playing
        # (and so does :pause)
        ctl.play()
        from mixlab.commands import CommandRegistry
        CommandRegistry(ui).execute("pause")
        assert ctl.repeating == passage and not ctl.is_playing and ", paused" in ui.status_message
        assert ui.status_message.startswith("Repeating (r to play on, paused)")
        manager.process_key('delete')
        assert ctl.repeating == pytest.approx((passage[0] + 1, passage[1] + 1))
        assert not ctl.is_playing
        manager.process_key(' ')
        assert ctl.repeating and ctl.is_looping and ctl.is_playing
        # r while paused: no longer repeated, still paused
        manager.process_key(' ')
        manager.process_key('r')
        assert not ctl.repeating and not ctl.is_playing and ui.status_message == "Repeat off"
        # ESC ends it too where the screen does not take ESC
        manager.process_key(' ')
        manager.process_key('r')
        assert ctl.repeating
        manager.process_key('escape')                   # (the markers view)
        assert not ctl.repeating and ctl.is_playing and "Repeat off" in ui.status_message
        manager.process_key('escape')
        assert ui.status_message.startswith("Markers view: the top")
    finally:
        ui.controller.disconnect()


def test_z_resets_a_parameter_and_r_repeats_there_too(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.effect import EffectListMode, EffectParameterMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        manager.push_mode(EffectListMode(ui, 0))
        manager.process_key('enter')
        screen = manager.current_mode
        assert isinstance(screen, EffectParameterMode)
        keys = {kb.key: kb for kb in screen.get_key_bindings()}
        assert 'r' not in keys and keys['z'].help_text == "Reset to the default value"
        ui.controller.seek(4.0)
        manager.process_key('r')
        assert ui.controller.repeating
    finally:
        ui.controller.disconnect()


def test_repeating_backward_stays_so_when_moved_or_the_mix_changes(project_dir):
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        ctl = ui.controller
        manager = ui.mode_manager
        for _ in range(3):
            manager.process_key(',')                    # 3 s
        ctl.seek(5.0)
        manager.process_key('r')
        manager.process_key('backspace')
        assert ctl.repeating and ctl.is_reversing
        assert ui._get_header_text().startswith(" REPEATING BACKWARD 3 s")
        manager.process_key('insert')                   # moved: still backward
        assert ctl.repeating == pytest.approx((1.0, 4.0)) and ctl.is_reversing
        manager.process_key('.')                        # longer: still backward
        # (5 s ending at 4: kept inside the project, from 0)
        assert ctl.repeating == pytest.approx((0.0, 5.0)) and ctl.is_reversing
        ui.select_track(1)
        manager.process_key('=')                        # the mix changes
        assert ctl.repeating and ctl.is_reversing
        manager.process_key('backspace')                # forward again
        assert ctl.repeating and not ctl.is_reversing
        manager.process_key('delete')
        assert ctl.repeating == pytest.approx((1.0, 6.0)) and not ctl.is_reversing
    finally:
        ui.controller.disconnect()


def test_q_quits_from_every_screen_unless_typing(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.log_viewer import LogViewerMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        quits = []
        ui.terminal.exit = lambda: quits.append(len(manager.mode_stack))
        manager.process_key('enter')                  # a track's effects
        manager.process_key('enter')                  # an effect's parameters
        manager.process_key('q')
        assert quits == [3]
        manager.process_key('?')
        manager.process_key('q')
        manager.push_mode(LogViewerMode(ui))
        manager.process_key('q')
        assert len(quits) == 3
        # Unsaved changes: refused, said
        ui.project.dirty = True
        manager.process_key('q')
        assert len(quits) == 3 and "Unsaved changes" in ui.status_message
        # Typed in a prompt, it is a letter
        ui.prompt_text("Name", lambda text: None)
        manager.process_key('q')
        assert len(quits) == 3 and manager.current_mode.buffer.text == "q"
    finally:
        ui.controller.disconnect()


def test_each_top_view_says_what_it_is_when_reached(project_dir):
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        assert ui.status_message.startswith("Loaded: ")
        manager = ui.mode_manager
        for key, start in (('right', "Markers - "), ('right', "Scenes - "),
                           ('left', "Markers - "), ('left', "Tracks - ")):
            manager.process_key(key)
            assert ui.status_message.startswith(start), ui.status_message
    finally:
        ui.controller.disconnect()


def test_a_step_automations_ramp_is_its_own_line_enter_changes_it(project_dir):
    """Under a step automation in its marker's screen, its Ramp line:
    Enter types its duration (p is the probe's, everywhere)"""
    from mixlab.interface import MixLabInterface
    from mixlab.modes.marker import MarkerScreen
    from helpers import shown
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager = ui.mode_manager
        marker = ui.project.markers[1]
        screen = MarkerScreen(ui, marker)
        manager.push_mode(screen)
        rows = screen._row_list()
        at = next(i for i, r in enumerate(rows) if r[0] == "step")
        auto = rows[at][1]
        assert rows[at - 1] == ("auto", auto) and auto.ramp_duration == 1.0
        screen.selected_idx = at
        lines, sel = shown(screen)
        assert lines[sel] == ">   Ramp 1s"
        manager.process_key('enter')
        for _ in range(3):
            manager.process_key('backspace')
        for c in "0.25":
            manager.process_key(c)
        manager.process_key('enter')
        assert auto.ramp_duration == 0.25
        assert manager.current_mode is screen
        lines, sel = shown(screen)
        assert lines[sel] == ">   Ramp 0.25s"
        # (t on that line acts on its automation: its type)
        before = (auto.type, auto.side)
        manager.process_key('t')
        assert (auto.type, auto.side) != before
    finally:
        ui.controller.disconnect()


def test_play_says_when_a_solo_or_the_probe_is_what_is_heard(project_dir):
    """Space: "Playing..." alone for the whole mix; with a track soloed or
    the probe on, it says so (a silent track soloed is only silence)"""
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        manager, ctl = ui.mode_manager, ui.controller
        track = ui.project.tracks[1]
        manager.process_key(' ')
        assert ui.status_message == "Playing..."
        manager.process_key(' ')
        ctl.solo_track(track, True)
        manager.process_key(' ')
        assert ui.status_message == f"Playing... ({track.name} soloed)"
        manager.process_key(' ')
        ui.select_track(0)
        manager.process_key('p')
        manager.process_key(' ')
        assert ui.status_message == f"Playing... (probe: {ui.probe_text()})"
        assert ui.probe_text().startswith("Track 1: ")
        manager.process_key(' ')
    finally:
        ui.controller.disconnect()


def test_solo_and_the_probe_replace_each_other(project_dir):
    """s ends the probe and p the solo, for good: each, pressed again,
    gives the mix"""
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        key, ctl = ui.mode_manager.process_key, ui.controller
        track = ui.project.tracks[0]
        ui.select_track(0)
        key('p')
        assert ui.probing and ctl.probe is not None
        key('s')
        assert track.solo and not ui.probing and ctl.probe is None
        assert ui.status_message == f"Track {track.name} soloed, the probe off"
        # p: the probe, the solo gone
        key('p')
        assert ui.probing and not track.solo and ctl.engine.probed() is not None
        assert ui.status_message == f"Probe: {ui.probe_text()}; solo off"
        key('s')
        assert track.solo and not ui.probing and ctl.probe is None
        # p twice: the mix, not the solo before
        key('p')
        key('p')
        assert ui.status_message == "Probe off: the mix again"
        assert not track.solo and not ui.probing and ctl.probe is None
        # A script soloing while probing: the solo in its place
        key('p')
        ctl.solo_track(track, True)
        ui.after_key()
        assert track.solo and not ui.probing and ctl.engine.probed() is None
        key('s')
        assert not track.solo and ui.status_message == f"Track {track.name} unsoloed"
        key('p')
        key('p')
        assert ui.status_message == "Probe off: the mix again"
    finally:
        ui.controller.disconnect()


def test_the_letters_do_what_the_six_keys_do_wherever_these_move():
    from mixlab.hotkeys import GlobalHotkeyHandler
    from mixlab.keyboard import TIME_LETTERS
    from mixlab.modes.export import LISTENING_KEYS
    from mixlab.modes.takes import TakesMode
    from mixlab.modes.tuning import LoopTuning
    for moves in (GlobalHotkeyHandler.SEEKS, LoopTuning.MOVES, TakesMode.MOVES):
        assert len(moves) == 12
        for letter, key in TIME_LETTERS.items():
            assert moves[letter] == moves[key]
    assert set(TIME_LETTERS) <= set(LISTENING_KEYS)


def test_no_screen_takes_a_time_letter_for_something_else():
    import re
    from pathlib import Path

    import mixlab
    from mixlab.keyboard import TIME_LETTERS
    for path in Path(mixlab.__file__).parent.rglob("*.py"):
        taken = set(re.findall(r"KeyBinding\('(\w)'", path.read_text(encoding="utf-8")))
        assert not taken & set(TIME_LETTERS), path
