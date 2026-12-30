# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""A project whose audio files are missing opens, the tracks that play them
silent (MixEngineController.note_missing)"""

import numpy as np
import pytest
import soundfile as sf

from mixlab import pieces, pieces_ui
from mixlab.interface import MixLabInterface

from helpers import details, enter, shown


@pytest.fixture
def ui():
    interface = MixLabInterface(output="none")
    interface.controller.input = "none"
    yield interface
    interface.controller.disconnect()


@pytest.fixture
def gone(ui, project_dir):
    """Tone B's file away when the project is opened; where it went"""
    away = project_dir / "away.wav"
    (project_dir / "b.wav").rename(away)
    assert ui.load_project(project_dir / "test.mixlab")
    return away


def exported(ui, path):
    ui.controller.render_to_file(str(path))
    return sf.read(path, always_2d=True)[0]


def test_it_opens_the_track_silent(ui, gone, project_dir):
    tone_a, tone_b = ui.project.tracks[:2]
    ctl, key = ui.controller, ui.mode_manager.process_key
    assert "1 audio file missing (see :log), silent: Tone B" in ui.status_message
    assert not ui.project.dirty and tone_b.file == "b.wav"
    assert ctl.file_missing(tone_b) and not ctl.file_missing(tone_a)
    rows = shown(ui.mode_manager.current_mode)[0]
    assert any("Tone B (missing)" in r for r in rows) and not any("Tone A (missing)" in r for r in rows)
    ui.select_track(1)
    assert "its file is missing" in ui.status_message
    # Heard: Tone A alone, as with Tone B muted
    alone = exported(ui, project_dir / "alone.wav")
    assert np.abs(alone).max() > 0.01
    # What is done to it is harmless, and kept
    for k in ("+", "l", "m", "m", "s", " ", " ", "s", "x"):
        key(k)
    tone_b.offset = 0.5
    ctl.reload_tracks()
    ui.history.note(ui.project)
    key("c-z")
    assert ui.project.track_count() == 2
    assert ui.save_project(project_dir / "again.mixlab")
    assert "b.wav" in (project_dir / "again.mixlab").read_text()


def test_the_file_put_back_is_heard(ui, gone, project_dir):
    alone = exported(ui, project_dir / "alone.wav")
    gone.rename(project_dir / "b.wav")
    ui.controller.reload_files()
    assert not ui.controller.tracks_missing() and ui.missing_note() == ""
    both = exported(ui, project_dir / "both.wav")
    n = min(len(alone), len(both))
    assert np.abs(both[:n] - alone[:n]).max() > 0.01


def test_another_file_is_chosen_for_all_that_play_it(ui, gone, project_dir, monkeypatch):
    from mixlab import file_utils
    project, ctl = ui.project, ui.controller
    # (cut into pieces before: they all play the file)
    tone = project.tracks[1]
    gone.rename(project_dir / "b.wav")
    ctl.reload_files()
    ctl.seek(2.0)
    pieces_ui.split_here(ui, tone)
    ui.save_project(project_dir / "cut.mixlab")
    (project_dir / "b.wav").rename(gone)
    assert ui.load_project(project_dir / "cut.mixlab")
    project = ui.project
    tone = next(t for t in project.tracks if pieces.is_pieced(t))
    assert ui.status_message.endswith("1 audio file missing (see :log), silent: Tone B")
    assert any("Tone B (missing)" in r for r in shown(ui.mode_manager.current_mode)[0])
    found = pieces.pieces(project, tone, ctl._resolve_file)
    assert len(found) == 2 and all(ctl.file_missing(p) for p in found)
    ui.history.note(project)
    monkeypatch.setattr(file_utils, "select_file_interactive",
                        lambda on_success, **_: on_success(str(gone)))
    screen = details(ui, project.tracks.index(found[0]), "file")
    assert "missing: the track is silent" in "\n".join(shown(ui.mode_manager.current_mode)[0])
    screen.details._choose_file()
    assert [p.file for p in found] == ["away.wav"] * 2 and not ctl.tracks_missing()
    assert "and 1 more that played b.wav" in ui.status_message
    # Undone: missing again, silent, without an error
    ui.history.note(project)
    ui.mode_manager.process_key("c-z")
    assert len(ctl.tracks_missing()) == 2, ui.status_message


def test_a_project_saved_elsewhere_keeps_its_tracks_missing(ui, gone, project_dir):
    """Its files' paths are written another way: sub/../b.wav"""
    ctl, key = ui.controller, ui.mode_manager.process_key
    (project_dir / "sub").mkdir()
    assert ui.save_project(project_dir / "sub" / "x.mixlab")
    tone_a, tone_b = ui.project.tracks[:2]
    assert tone_b.file == "../b.wav" and ctl.tracks_missing() == [tone_b]
    ctl.seek(2.0)
    pieces_ui.trim_here(ui, tone_a, end=True)
    ui.history.note(ui.project)
    out = exported(ui, project_dir / "cut.wav")
    assert np.abs(out[int(2.5 * 48000):]).max(initial=0) == 0
    key("c-z")
    assert not pieces.is_pieced(tone_a), ui.status_message


def test_a_file_that_comes_back_damaged_stays_missing(ui, gone, project_dir):
    """Or half copied: only opening the files again takes it"""
    ctl = ui.controller
    back = project_dir / "b.wav"
    back.write_bytes(gone.read_bytes()[:20])
    with pytest.raises(RuntimeError):
        ctl.reload_files()
    ctl.seek(2.0)
    pieces_ui.split_here(ui, ui.project.tracks[0])
    assert [t.name for t in ctl.tracks_missing()] == ["Tone B"]
    back.write_bytes(gone.read_bytes())
    ctl.reload_tracks()
    assert ctl.tracks_missing()
    ctl.reload_files()
    assert not ctl.tracks_missing()


def test_undo_goes_back_to_a_missing_file(ui, gone, project_dir):
    """After a change of rate, or for a file deleted since"""
    ctl, key, project = ui.controller, ui.mode_manager.process_key, ui.project
    ui.history.note(project)
    tone_a, tone_b = project.tracks[:2]
    project.remove_track(tone_b)
    ctl.remove_track(tone_b)
    ui.history.note(project)
    ctl.set_sample_rate(44100)
    ui.history.note(project)
    key("c-z")
    key("c-z")
    assert [t.name for t in ctl.tracks_missing()] == ["Tone B"], ui.status_message
    project.remove_track(tone_a)
    ctl.remove_track(tone_a)
    ui.history.note(project)
    (project_dir / "a.wav").unlink()
    ctl.reload_files()
    key("c-z")
    assert len(project.tracks) == 2 and "Tone A" in [t.name for t in ctl.tracks_missing()]


def test_what_is_said_and_offered(ui, gone, project_dir):
    from mixlab.widgets.selector import GenericSelector
    ctl, key = ui.controller, ui.mode_manager.process_key
    # A probe on it: silence, not the mix
    ui.select_track(1)
    key("p")
    assert ui.probing and "its file is missing" in ui.status_message
    assert ctl._solo_node() is not None
    key("p")
    assert ctl._solo_node() is None
    # :comp does not offer it
    ui.select_track(0)
    ui.add_marker("Far", 4.0)
    ctl.seek(2.0)
    pieces_ui.comp_here(ui, ui.project.tracks[0])
    enter(ui)
    mode = ui.mode_manager.current_mode
    if isinstance(mode, GenericSelector):
        assert not any("Tone B" in d for d, _ in mode.filtered_items)
    key("escape")
    # Where the end is is not known
    ctl.seek(2.0)
    pieces_ui.copy_show(ui)
    enter(ui)
    for ch in ("e", "n", "d", "enter"):
        key(ch)
    assert "choose a marker or a time" in ui.status_message and len(ui.project.tracks) == 2


def test_every_file_missing(ui, project_dir):
    for name in ("a.wav", "b.wav"):
        (project_dir / name).rename(project_dir / f"away-{name}")
    assert ui.load_project(project_dir / "test.mixlab")
    ui.mode_manager.process_key(" ")
    assert ui.status_message.startswith("Nothing to play: the tracks' files are missing")
    for name in ("a.wav", "b.wav"):
        (project_dir / f"away-{name}").rename(project_dir / name)
    ui.controller.reload_files()
    assert ui.controller.play() and ui.controller.get_length() > 1


def test_a_file_deleted_while_open_plays_on(ui, project_dir):
    assert ui.load_project(project_dir / "test.mixlab")
    (project_dir / "b.wav").unlink()
    ui.controller.reload_tracks()
    assert not ui.controller.tracks_missing()
    with pytest.raises(RuntimeError):
        ui.controller.reload_files()
    # At another rate, the engine is made anew: it is missing from then on
    ui.controller.set_sample_rate(44100)
    assert [t.name for t in ui.controller.tracks_missing()] == ["Tone B"]
