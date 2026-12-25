# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The tracks' files stay open as the tracks change, and are opened again on
:reload-files (docs/technical/STREAMING_DESIGN.md, Files kept open)"""

import os

import numpy as np
import pytest
import soundfile

from mixlab import pieces
from mixlab.interface import MixLabInterface


@pytest.fixture
def ui(project_dir):
    interface = MixLabInterface(output="none")
    interface.controller.input = "none"
    assert interface.load_project(project_dir / "test.mixlab")
    yield interface
    interface.controller.disconnect()


def seconds(ui):
    """The first track's file's length, as the engine has it open"""
    ctl = ui.controller
    path = ctl._resolve_file(ui.project.tracks[0])
    return ctl.engine.set_tracks([path])[0]["seconds"]


def command(ui, name):
    from mixlab.commands import CommandRegistry
    CommandRegistry(ui).execute(name)


def test_a_file_changed_is_opened_again_when_asked_only(ui):
    ctl, track = ui.controller, ui.project.tracks[0]
    path = ctl._resolve_file(track)
    before = seconds(ui)
    assert pieces.file_seconds(path) == pytest.approx(before)
    rate = soundfile.info(path).samplerate
    soundfile.write(path + ".new.wav", np.zeros(int(rate * (before + 2))), rate)
    os.replace(path + ".new.wav", path)
    # A monitor track on and off: the tracks given again, the file as it was
    ui.select_track(0)
    ui.mode_manager.process_key('M')
    ui.mode_manager.process_key('M')
    assert seconds(ui) == pytest.approx(before)
    assert pieces.file_seconds(path) == pytest.approx(before)
    from mixlab.modes.track import TrackDetails
    screen = TrackDetails(ui, 0)
    details = screen._file_details(track)
    os.utime(path)
    soundfile.write(path + ".new.wav", np.zeros(int(rate * (before + 2))), rate, "PCM_24")
    os.replace(path + ".new.wav", path)
    assert screen._file_details(track) == details
    command(ui, "reload-files")
    assert pieces.file_seconds(path) == pytest.approx(before + 2)
    assert ui.status_message == "Audio files opened again"
    assert screen._file_details(track) != details
    assert seconds(ui) == pytest.approx(before + 2)


def test_a_file_gone_plays_on_and_reloading_says_so(ui):
    ctl = ui.controller
    path = ctl._resolve_file(ui.project.tracks[0])
    os.remove(path)
    before = seconds(ui)
    had = pieces._lengths[path] = before
    ctl.reload_tracks()
    command(ui, "reload-files")
    assert "the files stay as they were" in ui.status_message
    assert pieces.file_seconds(path) == had
    # (and the next change goes on with them)
    ctl.reload_tracks()
    assert seconds(ui) == pytest.approx(before)


def test_a_length_is_the_one_of_the_file_open(ui):
    """Asked for the first time once the file was written again: not the
    new one's"""
    ctl = ui.controller
    path = ctl._resolve_file(ui.project.tracks[0])
    before = soundfile.info(path)
    ctl.reload_tracks()
    soundfile.write(path + ".new.wav", np.zeros(before.frames * 2), before.samplerate)
    os.replace(path + ".new.wav", path)
    assert pieces.file_seconds(path) == pytest.approx(before.frames / before.samplerate)
