# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The remote control server (mixlab/control.py)"""

import json
import os
import socket
import stat
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mixlab.control import ControlServer, RemoteError
from mixlab.interface import MixLabInterface
from mixlab.project import Project


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    if interface.control is not None:
        interface.control.stop()
    interface.controller.disconnect()


def gain(ui, i=0):
    track = ui.project.tracks[i]
    return track, track.volume_effect, track.volume_effect.parameters[0]


def test_a_change_reaches_the_engine_and_undo_puts_it_back(ui):
    server = ControlServer(ui)
    track, effect, param = gain(ui)
    before = param._base_value
    reply = server.handle({'op': 'py', 'who': 'Claude', 'say': 'gain 3',
                           'code': 'project.tracks[0].volume_effect.parameters[0]._base_value = 3.0'})
    assert reply['changed']
    assert ui.status_message == "Claude: gain 3"
    assert ui.project.dirty
    assert ui.controller.param_value(track, effect, param, 0.0) == pytest.approx(3.0)
    assert server.handle({'op': 'history'}) == [{'who': 'Claude', 'say': 'gain 3', 'undone': False}]

    server.handle({'op': 'undo', 'who': 'Claude'})
    track, effect, param = gain(ui)
    assert param._base_value == before
    assert ui.controller.param_value(track, effect, param, 0.0) == pytest.approx(before)
    assert server.handle({'op': 'history'})[0]['undone']


def test_reading_changes_nothing_and_returns_the_last_expression(ui):
    server = ControlServer(ui)
    reply = server.handle({'op': 'py', 'code': 'x = len(project.tracks)\nprint("hi")\nx * 10'})
    assert reply == {'changed': False, 'value': 20, 'output': 'hi\n'}
    assert server.handle({'op': 'history'}) == []
    # (names kept from one request to the next)
    assert server.handle({'op': 'py', 'code': 'x'})['value'] == 2


def test_undo_never_undoes_the_persons_changes_unless_forced(ui):
    server = ControlServer(ui)
    server.handle({'op': 'py', 'code': 'project.tracks[0].volume_effect.parameters[0]._base_value = 3.0'})
    mine = gain(ui, 1)[2]._base_value
    ui.select_track(1)
    ui.mode_manager.process_key('=')        # the person's own edit
    assert gain(ui, 1)[2]._base_value == mine + 1
    with pytest.raises(RemoteError, match="changed since"):
        server.handle({'op': 'undo'})
    server.handle({'op': 'undo', 'force': True})
    assert gain(ui, 1)[2]._base_value == mine
    # (the person's edit is kept in the history: redo brings it back)
    ui.redo()
    ui.redo()
    assert gain(ui, 1)[2]._base_value == mine + 1


def test_an_error_still_keeps_what_was_changed_for_undo(ui):
    server = ControlServer(ui)
    with pytest.raises(RemoteError, match="(?s)ZeroDivisionError.*line 2.*undo can put it back"):
        server.handle({'op': 'py', 'code':
                       'project.tracks[0].volume_effect.parameters[0]._base_value = 2.0\n1/0'})
    assert len(server.handle({'op': 'history'})) == 1


def test_changes_wait_while_the_person_is_typing(ui):
    server = ControlServer(ui)
    ui.prompt_text("Name", lambda text: None)
    with pytest.raises(RemoteError, match="busy in TextInputMode"):
        server.handle({'op': 'py', 'code': '1'})
    assert server.handle({'op': 'state'})['busy'] == 'TextInputMode'
    ui.mode_manager.pop_mode()
    assert server.handle({'op': 'py', 'code': '1'})['value'] == 1


def test_commands_but_not_quitting(ui):
    server = ControlServer(ui)
    assert server.handle({'op': 'command', 'name': 'refresh'}) == {'changed': False}
    with pytest.raises(RemoteError, match="person's to do"):
        server.handle({'op': 'command', 'name': 'quit!'})
    with pytest.raises(RemoteError, match="Unknown command"):
        server.handle({'op': 'command', 'name': 'nope'})


def test_state_and_project(ui):
    server = ControlServer(ui)
    state = server.handle({'op': 'state'})
    assert state['modes'] == ['TracksView'] and state['busy'] is None
    assert state['project']['dirty'] is False
    data = server.handle({'op': 'project'})
    assert Project.from_data(data, ui.project.filepath).to_data() == ui.project.to_data()


def test_the_socket_is_private_and_goes_away(ui, tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_RUNTIME_DIR', str(tmp_path))
    assert ui.set_control(True)
    path = ui.control.path
    assert path == tmp_path / 'mixlab' / f'{os.getpid()}.sock'
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(str(path))
        s.sendall(b'{"op": "state"}\n')
        reply = json.loads(s.makefile().readline())
    # (the interface is not running here: nothing to run requests in)
    assert reply == {'ok': False, 'error': "MixLab's interface is not running"}
    ui.set_control(False)
    assert not path.exists()


def test_every_request_goes_to_the_session_log(ui, tmp_path, monkeypatch):
    from mixlab.logger import get_logger
    server = ControlServer(ui)
    code = 'project.tracks[0].volume_effect.parameters[0]._base_value = 3.0'
    request = {'op': 'py', 'who': 'Claude', 'say': 'gain 3', 'code': code}
    server.record(request, {'ok': True, 'result': server.handle(request)})
    request = {'op': 'py', 'code': 'len(project.tracks)'}
    server.record(request, {'ok': True, 'result': server.handle(request)})
    server.record({'op': 'command', 'name': 'quit!'}, {'ok': False, 'error': ":quit! is the person's to do"})
    request = {'op': 'undo', 'who': 'You'}
    server.record(request, {'ok': True, 'result': server.handle(request)})

    path = server.log_path()
    assert path.parent == ui.project.filepath.parent / 'logs'
    assert path.name.startswith('test-control-')
    lines = [line.split('] ', 1)[-1] for line in path.read_text(encoding='utf-8').splitlines()]
    assert lines == [
        'Claude: py "gain 3" -> changed',
        f'    | {code}',
        'Remote: py -> unchanged',
        '    | len(project.tracks)',
        '    = {"value": 2, "output": ""}',
        "Remote: command quit! -> refused or failed: :quit! is the person's to do",
        'You: undo -> undone',
        '    = {"undone": "gain 3", "left": 0}',
    ]
    # (changes and undos in :log too)
    messages = [m.message for m in get_logger().messages[-2:]]
    assert messages == ['Claude: gain 3', 'You: undid remote change "gain 3"']


def test_a_track_given_another_file_is_loaded_again(ui, monkeypatch):
    server = ControlServer(ui)
    loads = []
    real = ui.controller._load_tracks
    monkeypatch.setattr(ui.controller, '_load_tracks', lambda: (loads.append(1), real())[1])
    server.handle({'op': 'py', 'who': 'Claude', 'say': 'file',
                   'code': 'project.tracks[0].file = project.tracks[1].file'})
    assert loads


def test_a_script_changing_one_linked_parameter_changes_the_others(ui):
    from mixlab import links
    server = ControlServer(ui)
    a, b = ui.project.tracks
    links.link(ui.project, gain(ui, 0), gain(ui, 1), 1.0, 0.0, True)
    server.handle({'op': 'py', 'who': 'Claude', 'say': 'gain',
                   'code': 'project.tracks[1].volume_effect.parameters[0]._base_value = -4.0'})
    track, effect, param = gain(ui, 0)
    assert param._base_value == -4.0
    assert ui.controller.param_value(track, effect, param, 1.0) == pytest.approx(-4.0)


def test_the_remote_control_guide_examples_work(ui):
    """Every python example of docs/REMOTE_CONTROL.md, in order"""
    import re
    guide = (Path(__file__).resolve().parent.parent / "docs" / "REMOTE_CONTROL.md").read_text()
    examples = re.findall(r"```python\n(.*?)```", guide, re.S)
    assert len(examples) >= 10
    server = ControlServer(ui)
    for code in examples:
        reply = server.handle({'op': 'py', 'who': 'test', 'say': 'guide', 'code': code})
        assert isinstance(reply, dict) and not reply.get('error'), (code, reply)
    assert ui.project.links and not ui.controller._missing


def test_a_remote_solo_reaches_the_engine(ui):
    # (solos are not saved: the file does not change, the engine must)
    server = ControlServer(ui)
    ctl = ui.controller
    track = ui.project.tracks[0]
    reply = server.handle({'op': 'py', 'say': 'solo', 'code': 'project.tracks[0].solo = True'})
    assert reply['changed'] is False
    assert ctl.engine.soloed() == ctl.engine_index(track)
    assert ctl._mutes(ctl._order) == [False for t in ctl._order]


def test_a_change_the_engine_refuses_can_still_be_undone(ui):
    server = ControlServer(ui)
    with pytest.raises(RemoteError, match="engine refused"):
        server.handle({'op': 'py', 'say': 'file', 'code': 'project.tracks[0].file = "missing.wav"'})
    assert server.handle({'op': 'history'}) and ui.project.tracks[0].file == "missing.wav"
    server.handle({'op': 'undo'})
    assert ui.project.tracks[0].file != "missing.wav"


def test_an_undo_while_repeating_goes_on_repeating(ui):
    import time
    ctl = ui.controller
    assert ctl.repeat_play(1.0, 2.0)
    time.sleep(0.2)
    server = ControlServer(ui)
    server.handle({'op': 'py', 'code': 'project.tracks[0].volume_effect.parameters[0]._base_value = 3.0'})
    server.handle({'op': 'undo'})
    time.sleep(0.1)
    # (restored in place: the passage repeated is the same, with the value
    # undone)
    assert ctl.engine.state().looping and ctl.repeating == pytest.approx((1.0, 2.0))
    ctl.pause()


def test_control_undo_is_refused_remotely_and_an_undo_keeps_the_solo(ui):
    server = ControlServer(ui)
    with pytest.raises(RemoteError, match="person's"):
        server.handle({'op': 'command', 'name': 'control-undo'})
    track = ui.project.tracks[1]
    ui.controller.solo_track(track, True)
    server.handle({'op': 'py', 'code': 'project.tracks[0].volume_effect.parameters[0]._base_value = 3.0'})
    server.handle({'op': 'undo'})
    again = ui.project.get_track_by_id(track.track_id)
    assert again is track and again.solo


def test_a_screen_whose_effect_a_remote_change_removed_closes(ui):
    from mixlab.modes.effect import EffectParameterMode
    server = ControlServer(ui)
    manager = ui.mode_manager
    track = ui.project.tracks[0]
    first = next(i for i, e in enumerate(track.effects) if e.effect_id == "lowpass")
    second = track.effects[first + 1]
    # The second lowpass's screen follows it when the first goes
    manager.push_mode(EffectParameterMode(ui, 0, first + 1))
    screen = manager.current_mode
    server.handle({'op': 'py', 'code': f'project.tracks[0].remove_effect(project.tracks[0].effects[{first}])'})
    assert manager.current_mode is screen and screen._get_effect() is second
    # Gone itself: the screen closes, the status says so
    server.handle({'op': 'py', 'say': 'no lowpass',
                   'code': f'project.tracks[0].remove_effect(project.tracks[0].effects[{first}])'})
    assert manager.current_mode is not screen
    assert "no lowpass" in ui.status_message and "gone" in ui.status_message


def test_changes_are_refused_while_a_value_is_adjusted_under_the_help(ui):
    from mixlab.modes.effect import ParamAdjustMode
    server = ControlServer(ui)
    ui.mode_manager.push_mode(ParamAdjustMode(ui, *gain(ui)))
    ui.mode_manager.process_key('?')
    with pytest.raises(RemoteError, match="busy"):
        server.handle({'op': 'py', 'code': 'project.tracks[0].volume_effect.parameters[0]._base_value = 7.0'})


def test_lists_stop_at_their_ends(ui):
    from helpers import details
    from mixlab.modes.track import TracksView
    from mixlab.widgets.selector import GenericSelector
    manager = ui.mode_manager
    assert isinstance(manager.current_mode, TracksView)
    # The tracks view: the mix is at the top, the last track at the bottom
    ui.select_track(ui.MIX)
    manager.process_key('up')
    assert ui.current_track_idx == ui.MIX and ui.status_message == "Already at top"
    last = len(ui.project.tracks) - 1
    ui.select_track(last)
    manager.process_key('down')
    assert ui.current_track_idx == last and ui.status_message == "Already at bottom"
    # A screen's lines
    details(ui, 0)
    manager.process_key('up')
    assert manager.current_mode.details.selected_idx == 0 and ui.status_message == "Already at top"
    manager.pop_mode()
    # A selector's list
    selector = GenericSelector(ui, "Pick", lambda text: [("a", "a"), ("b", "b")],
                               lambda value: None, lambda: None)
    selector.focus = "list"
    selector._update_filtered_items()
    selector._handle_down()
    selector._handle_down()
    assert selector.selected_index == 1 and ui.status_message == "Already at bottom"


def test_a_notice_said_again_sends_the_cursor_back_to_the_selection(ui):
    manager = ui.mode_manager

    def press(key):
        ui._key_pressed = True
        manager.process_key(key)
        ui._follow_cursor()
        return ui._cursor_on_status

    ui.select_track(ui.MIX)
    ui._follow_cursor()
    assert press('up') and ui.status_message == "Already at top"
    # Once more: the message stays, the cursor goes back to the track
    assert not press('up') and ui.status_message == "Already at top"
    # And again: the message is news again
    assert press('up')
    # Another message is news too
    ui.select_track(len(ui.project.tracks) - 1)
    ui._follow_cursor()
    assert press('down') and ui.status_message == "Already at bottom"


def test_an_alert_keeps_the_cursor_on_the_status_line_as_the_screen_changes(ui):
    """At start, a project file not found: the screen drawn for the first
    time (a selection moved) does not take the cursor from the message"""
    from mixlab.modes.devices import DevicesView
    ui._follow_cursor()
    ui.mode_manager.replace_mode(DevicesView(ui))
    ui.alert("No project file x: next save will create it on disk")
    ui._follow_cursor()
    assert ui._cursor_on_status
    # (the next key: back to the selection, as after any message)
    ui._key_pressed = True
    ui._follow_cursor()
    assert not ui._cursor_on_status


def test_playback_keys_work_during_an_export(ui):
    import threading
    from mixlab.modes.export import ExportMode
    manager = ui.mode_manager
    ctl = ui.controller
    track, effect, param = gain(ui)
    volume = param._base_value
    manager.push_mode(ExportMode(ui, ui.project.filepath.with_suffix(".flac"), threading.Event()))
    # Playing, seeking, the speed
    manager.process_key(' ')
    assert ctl.is_playing
    manager.process_key(' ')
    assert not ctl.is_playing
    ctl.seek(0.0)
    manager.process_key('delete')
    assert ctl.current_position == pytest.approx(1.0, abs=0.05)
    manager.process_key('c-left')
    assert ui.speed < 1.0
    manager.process_key('c-down')
    assert ui.speed == 1.0
    # A change to the mix is not taken: the export renders it as it was
    manager.process_key('=')
    assert param._base_value == volume and ui.status_message.startswith("Exporting")
    assert isinstance(manager.current_mode, ExportMode)


def _set_gain(server, i, value, say):
    server.handle({'op': 'py', 'who': 'Claude', 'say': say,
                   'code': f'project.tracks[{i}].volume_effect.parameters[0]._base_value = {value}'})


def test_undo_after_an_undo_and_another_change_undoes_what_is_in_force(ui):
    server = ControlServer(ui)
    _set_gain(server, 0, 1.0, "R1")
    _set_gain(server, 1, 2.0, "R2")
    server.handle({'op': 'undo', 'who': 'Claude'})          # R2 undone
    _set_gain(server, 0, 5.0, "R3")
    steps = server.handle({'op': 'history'})
    assert [(s['who'], s['say'], s['undone']) for s in steps] == [
        ('Claude', 'R1', False), ('Claude', 'R2', True),
        ('Claude', 'back 1 step', False), ('Claude', 'R3', False)]
    assert server.handle({'op': 'undo', 'who': 'Claude'})['undone'] == "R3"
    assert (gain(ui, 0)[2]._base_value, gain(ui, 1)[2]._base_value) == (1.0, 0.0)
    # (R1 is the last remote change in force: undone without forcing)
    assert server.handle({'op': 'undo', 'who': 'Claude'}) == {'undone': "R1", 'left': 0}
    assert (gain(ui, 0)[2]._base_value, gain(ui, 1)[2]._base_value) == (0.0, 0.0)


def test_undo_waits_while_the_person_adjusts_a_value(ui):
    from mixlab.modes.effect import ParamAdjustMode
    server = ControlServer(ui)
    _set_gain(server, 0, 1.0, "R1")
    ui.mode_manager.push_mode(ParamAdjustMode(ui, *gain(ui, 1)))
    with pytest.raises(RemoteError, match="busy in ParamAdjustMode"):
        server.handle({'op': 'undo', 'who': 'Claude'})


def test_a_remote_panic_stops_everything(ui):
    server = ControlServer(ui)
    ui.controller.input = "none"
    ui.select_track(0)
    ui.mode_manager.process_key('M')
    mon = ui.project.tracks[1]
    ui.controller.play()
    assert server.handle({'op': 'panic', 'who': 'Claude'}) is True
    assert not ui.controller.is_playing and not mon.monitor
    assert ui.status_message == ("Claude: Stopped: playback, monitoring of Tone A monitor "
                                 "(Ctrl+Z: back on)")


def test_a_request_begun_when_its_time_runs_out_is_waited_for(ui, monkeypatch):
    """The interface begins the request just before the client's time
    runs out, and finishes it after: its result is the reply (it used to
    be "nothing was done", the change made anyway).  One never begun is
    refused, and never runs later."""
    from mixlab import control
    monkeypatch.setattr(control, "TIMEOUT", 0.2)
    monkeypatch.setattr(type(ui.terminal), "running", property(lambda self: True))
    server = ControlServer(ui)
    ran = []

    def slow(request):
        ran.append(request)
        time.sleep(0.4)
        return "done"
    monkeypatch.setattr(server, "handle", slow)
    calls = []
    monkeypatch.setattr(ui.terminal, "call_soon", calls.append)
    # Begun at 0.1 s, done at 0.5 s: waited for
    timer = threading.Timer(0.1, lambda: calls.pop()())
    timer.start()
    assert server._in_ui({'op': 'py'}) == "done"
    timer.join()
    # Never begun in time: refused, and not run when the loop gets to it
    with pytest.raises(control.RemoteError, match="nothing was done"):
        server._in_ui({'op': 'py', 'n': 2})
    calls.pop()()
    assert len(ran) == 1
