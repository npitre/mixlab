# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""PipeWire not running, or stopping: said, all but the sound works

No PipeWire is reached: its socket's name is one that does not exist.
"""

import pytest

from mixlab import devices, engine as engine_module
from mixlab.interface import MixLabInterface


@pytest.fixture
def ui(project_dir, monkeypatch):
    monkeypatch.setenv("PIPEWIRE_REMOTE", "mixlab-test-no-such-pipewire")
    monkeypatch.delenv("MIXLAB_OUTPUT", raising=False)
    monkeypatch.setattr(devices, "monitored_objects", lambda: [])
    ui = MixLabInterface()
    ui.path = project_dir / "test.mixlab"
    yield ui
    ui.controller.disconnect()


def test_a_project_loads_and_exports_without_pipewire(ui, tmp_path):
    assert ui.load_project(ui.path)
    assert "no sound: PipeWire is not running" in ui.status_message
    ui.mode_manager.process_key(" ")
    assert ui.status_message == "Cannot play: PipeWire is not running (exporting works)"
    assert not ui.controller.is_playing
    out = tmp_path / "out.flac"
    assert ui.controller.render_to_file(str(out))
    assert out.stat().st_size > 0


def test_a_device_named_does_not_stop_the_loading(ui):
    ui.controller.output = "Some Speakers"
    assert ui.load_project(ui.path)
    assert "PipeWire is not running" in ui.status_message


def test_playing_tries_the_output_again(ui, monkeypatch):
    """PipeWire started since: Space is enough (the silent output here)"""
    assert ui.load_project(ui.path)
    monkeypatch.setattr(ui.controller, "master_target", lambda: None)
    assert ui.controller.play()
    assert ui.controller.no_output is None and ui.controller.is_playing


def test_pipewire_stopping_stops_the_playback(ui, monkeypatch):
    """The output lost while playing: stopped there and said; an output
    only being changed is not lost"""
    assert ui.load_project(ui.path)
    ctl, real, calls = ui.controller, ui.controller.engine, []

    class Lost:
        lost = False

        def output_lost(self):
            return self.lost

        def output_running(self):
            return False

        def state(self):
            return type("State", (), dict(playing=not calls, position=1.0, looping=False,
                                          reverse=False, ended=False, exhausted=False))()

        def stop(self):
            calls.append("stop")

        def stop_output(self):
            calls.append("stop_output")

        def __getattr__(self, name):
            return getattr(real, name)
    ctl.engine = Lost()
    try:
        ctl._tick()
        assert not calls
        ctl.engine.lost = True
        ctl._tick()
        assert calls == ["stop_output", "stop"]
        assert ui.status_message == "Stopped: PipeWire closed the output (Space tries again)"
        assert ctl.no_output != engine_module.NO_PIPEWIRE
    finally:
        ctl.engine = real
