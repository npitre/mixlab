# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""MixEngineController (mixlab/engine.py): playback, seeks, loops, export,
effects, playing backward.  They play to the silent output: no audio
server needed."""

import threading
import time

import numpy as np
import pytest
import soundfile as sf

from mixlab.project import Effect, Project, Track
from mixlab.services import ParameterService

from helpers import SR, load

# (not skipped when the engine is missing or stale: the rest of the tests
# need it too, and a skip would show green)
from mixlab.engine import import_mixengine

mixengine = import_mixengine()


@pytest.fixture
def engine(project_dir):
    from mixlab.engine import MixEngineController
    controller = MixEngineController(output="none")
    project = load(project_dir, controller)
    controller.project = project
    # (output "none": no audio server needed, an error is a failure)
    controller.load_project(project)
    yield project, controller
    controller.disconnect()


def wait_position(controller, cond, timeout=3.0):
    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout:
        if cond(controller.current_position):
            return True
        time.sleep(0.01)
    return False


def test_play_seek_pause(engine):
    project, controller = engine
    assert controller.play()
    assert controller.is_playing            # at once, before the audio thread runs
    assert wait_position(controller, lambda p: p > 0.2)
    controller.seek(3.0)
    assert controller.current_position == 3.0
    assert wait_position(controller, lambda p: 3.0 <= p < 3.5)
    controller.pause()
    assert not controller.is_playing
    time.sleep(0.05)
    stopped = controller.current_position
    time.sleep(0.2)
    assert abs(controller.current_position - stopped) < 0.01
    controller.stop()
    assert controller.current_position == 0.0


def test_after_the_end_playing_resumes_where_sought(engine):
    project, controller = engine
    end = controller.get_length()
    controller.seek(end - 0.3)
    assert controller.play()
    assert wait_position(controller, lambda p: p >= end - 0.01)
    t0 = time.monotonic()
    while controller.is_playing and time.monotonic() - t0 < 3.0:
        time.sleep(0.01)
    assert not controller.is_playing
    # Sought back: from there, not from the start
    controller.seek(3.0)
    assert controller.current_position == 3.0
    assert controller.play()
    assert wait_position(controller, lambda p: p >= 3.2)
    time.sleep(0.1)
    assert 3.2 <= controller.current_position < 4.0
    controller.pause()
    # At the end: from the start
    controller.seek(end)
    assert controller.play()
    assert wait_position(controller, lambda p: p < 0.5)
    controller.pause()


def test_loop_stays_in_the_region(engine):
    project, controller = engine
    assert controller.loop_play(1.0, 1.3)
    assert controller.is_looping
    positions = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < 1.0:
        positions.append(controller.current_position)
        time.sleep(0.01)
    assert all(0.99 <= p <= 1.31 for p in positions[10:]), positions
    assert sum(1 for a, b in zip(positions, positions[1:]) if b < a - 0.1) >= 2
    # A new region restarts at once
    assert controller.loop_play(4.0, 4.5)
    assert wait_position(controller, lambda p: 4.0 <= p <= 4.5)
    controller.loop_stop()
    assert not controller.is_looping and not controller.is_playing



def test_a_loop_plays_backward_too(engine):
    project, controller = engine
    assert controller.loop_play(1.0, 1.3)
    time.sleep(0.8)                         # played through
    assert controller.toggle_reverse() is True
    positions = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < 1.0:
        positions.append(controller.current_position)
        time.sleep(0.01)
    assert controller.is_reversing and controller.is_looping
    assert all(0.99 <= p <= 1.31 for p in positions[10:]), positions
    # Wrapping backward: from the start to the end
    assert sum(1 for a, b in zip(positions, positions[1:]) if b > a + 0.1) >= 2
    assert controller.toggle_reverse() is False
    assert controller.is_looping and controller.is_playing
    controller.loop_stop()
    assert not controller.is_looping and not controller.is_playing


class _Boom(BaseException):
    """As the engine's panics (pyo3's PanicException): not an Exception"""


class _FailingOnce:
    """The engine, its first loop rendering failing"""
    def __init__(self, engine):
        self._engine = engine
        self.failed = False

    def __getattr__(self, name):
        return getattr(self._engine, name)

    def prime_loop(self):
        if not self.failed:
            self.failed = True
            raise _Boom("a bug")
        return self._engine.prime_loop()


def test_a_failed_rendering_does_not_stop_the_next(engine):
    project, controller = engine
    real = controller.engine
    controller.engine = failing = _FailingOnce(real)
    try:
        assert controller.loop_play(2.0, 2.4, backward=True)
        # (asked again by the ticker, the loop still to render)
        assert controller.wait_loop_rendered()
        assert failing.failed
    finally:
        controller.engine = real
    controller.loop_stop()


def test_a_loop_plays_its_rendering_both_ways(engine):
    project, controller = engine
    # Straight backward from its end: rendered first
    assert controller.loop_play(2.0, 2.4, backward=True)
    assert controller.wait_loop_rendered()
    positions = []
    t0 = time.monotonic()
    while time.monotonic() - t0 < 1.2:
        positions.append(controller.current_position)
        time.sleep(0.01)
    assert controller.is_reversing and controller.is_playing
    assert all(1.99 <= p <= 2.41 for p in positions[5:]), positions
    assert sum(1 for a, b in zip(positions, positions[1:]) if b > a + 0.1) >= 2
    # Forward, then backward: nothing more to render
    assert controller.toggle_reverse() is False
    assert not controller.engine.loop_needs_prime()
    assert controller.toggle_reverse() is True
    # A mix change: still backward; the ticker renders it again
    controller.toggle_mute(project.tracks[0])
    assert controller.is_reversing
    assert wait_position(controller, lambda p: not controller.engine.loop_needs_prime())
    at = controller.current_position
    assert wait_position(controller, lambda p: p != at)
    assert controller.is_reversing and not controller.engine.state().exhausted
    controller.loop_stop()
    assert not controller.is_looping and not controller.is_playing


def test_export_matches_automation(engine, project_dir):
    project, controller = engine
    project.get_track_by_id(2).mute = True
    controller._update_muting()
    out = project_dir / "out.flac"
    fractions = []
    assert controller.render_to_file(str(out), lambda p: fractions.append(p), threading.Event())
    assert fractions and fractions[-1] == 100.0
    assert not (project_dir / "out.part.flac").exists()
    info = sf.info(str(out))
    assert info.samplerate == SR and info.subtype == "PCM_24"
    x, _ = sf.read(str(out))
    ref = 0.25 / np.sqrt(2)

    def level(t):
        # 0.1 s centred on t
        seg = x[int(t * SR) - 2400:int(t * SR) + 2400]
        return 20 * np.log10(np.sqrt(np.mean(seg ** 2)) / ref)

    assert abs(level(1.0)) < 0.1               # 0 dB
    assert abs(level(2.5) + 10) < 0.1          # half way down the 1 s ramp (in dB)
    assert abs(level(3.5) + 20) < 0.1
    assert abs(level(5.0) + 6) < 0.1
    # A mono file: mono tracks, centred
    assert info.channels == 1


def test_cancelled_export_keeps_previous_file(engine, project_dir):
    project, controller = engine
    out = project_dir / "out.flac"
    out.write_bytes(b"previous export")
    cancel = threading.Event()
    cancel.set()
    assert not controller.render_to_file(str(out), cancel=cancel)
    assert out.read_bytes() == b"previous export"
    assert not (project_dir / "out.part.flac").exists()
    assert controller.engine.output_running()


def test_parameter_changes_reach_the_export(engine, project_dir):
    project, controller = engine
    t2 = project.get_track_by_id(2)
    t2.mute = True
    controller._update_muting()
    t1 = project.get_track_by_id(1)
    # No automation on the pan: set it fully left
    pan = t1.pan_effect
    param = pan.parameters[0]
    param._base_value = 0.0
    controller.apply_param(t1, pan, param)
    out = project_dir / "pan.flac"
    assert controller.render_to_file(str(out))
    x, _ = sf.read(str(out))
    assert np.abs(x[SR:2 * SR, 1]).max() == 0.0     # right side silent
    assert np.abs(x[SR:2 * SR, 0]).max() > 0.2
    # Bypassing the lowpass and muting change the export too
    lowpass = [e for e in t1.effects if e.effect_id == "lowpass"][0]
    controller.toggle_effect(t1, lowpass)
    assert not lowpass.enabled
    controller.toggle_mute(t1)
    assert controller.render_to_file(str(out))
    x, _ = sf.read(str(out))
    assert np.abs(x).max() == 0.0


def test_the_mix_track_reaches_the_engine(engine, project_dir):
    """Its volume, its limiter's ceiling and bypass, in the export; and a
    project's mix track as loaded"""
    from mixlab.engine import MixEngineController
    project, controller = engine
    mix = project.mix_track
    out = project_dir / "mix.flac"

    def peak():
        assert controller.render_to_file(str(out))
        x, _ = sf.read(str(out))
        return np.abs(x[SR:]).max()

    def set_param(effect, i, value):
        param = effect.parameters[i]
        param._base_value = value
        controller.apply_param(mix, effect, param)

    before = peak()
    set_param(mix.volume_effect, 0, -6.0206)
    assert abs(peak() - before / 2) < 0.002
    # Up 24 dB: the limiter holds its ceiling (-12 dB)...
    limiter = mix.effects[-1]
    set_param(mix.volume_effect, 0, 24.0)
    set_param(limiter, 0, -12.0)
    assert 0.24 < peak() <= 10 ** (-12 / 20) + 1e-4
    # ...bypassed, the conversion to 24 bits clips at full scale
    controller.toggle_effect(mix, limiter)
    assert peak() > 0.999
    # Saved, then loaded into another engine: as it was
    controller.toggle_effect(mix, limiter)
    set_param(mix.volume_effect, 0, -6.0206)
    project.save(project_dir / "mix.mixlab")
    other = MixEngineController(output="none")
    again = Project.load(project_dir / "mix.mixlab")
    again.param_service = ParameterService(again, other)
    other.project = again
    other.load_project(again)
    try:
        assert other.render_to_file(str(out))
        x, _ = sf.read(str(out))
        assert abs(np.abs(x[SR:]).max() - before / 2) < 0.002
    finally:
        other.disconnect()


def test_the_export_says_what_it_wrote(engine, project_dir):
    from mixlab.engine import describe_export
    project, controller = engine
    result = controller.render_to_file(str(project_dir / "report.flac"))
    assert result["clipped"] == 0
    assert -40.0 < result["loudness"] < 0.0
    assert result["sample_peak"] <= result["true_peak"] < 0.0
    text = describe_export(result)
    assert result["channels"] == 1
    assert text.startswith(f"mono, {result['loudness']:.1f} LUFS, true peak ")
    assert text.endswith(" dBTP, no frames clipped")
    silent = {"clipped": 12, "channels": 2, "loudness": None, "true_peak": None, "sample_peak": None}
    assert describe_export(silent) == "silent, 12 frames clipped"
    quiet = {"clipped": 0, "channels": 2, "loudness": None, "true_peak": -80.0, "sample_peak": -80.0}
    assert describe_export(quiet) == "below -70 LUFS, true peak -80.0 dBTP, no frames clipped"
    one = {"clipped": 1, "channels": 2, "loudness": -20.0, "true_peak": -1.0, "sample_peak": -1.2}
    assert describe_export(one) == "-20.0 LUFS, true peak -1.0 dBTP, 1 frame clipped"


def test_solo_leaves_mute_alone(engine):
    project, controller = engine
    t0, t1 = project.tracks[0], project.tracks[1]
    engine = controller.engine
    controller.toggle_mute(t0)
    controller.solo_track(t0)           # a muted track is heard while soloed
    assert t0.solo and t0.mute
    assert controller._mutes()[:2] == [True, False] and engine.soloed() == 0
    controller.solo_track(t1, True)     # the solo moves on: t0 is muted again
    assert t1.solo and not t0.solo and t0.mute
    assert controller._mutes()[:2] == [True, False] and engine.soloed() == 1
    controller.solo_track(t1)           # unsoloing leaves mute alone
    assert not t1.solo and t0.mute and not t1.mute
    assert controller._mutes()[:2] == [True, False] and engine.soloed() is None
    controller.toggle_mute(t0)
    assert controller._mutes()[:2] == [False, False]
    # Muting a soloed track removes its solo first: silent, the others heard
    for muted in (False, True):
        t0.mute = muted
        controller.solo_track(t0, True)
        controller.toggle_mute(t0)
        assert not t0.solo and t0.mute
        assert controller._mutes()[:2] == [True, False] and engine.soloed() is None


def test_reordering_tracks_leaves_the_engine_alone(engine):
    project, controller = engine
    t0, t1 = project.tracks[0], project.tracks[1]
    project.tracks[0], project.tracks[1] = t1, t0
    # Each track keeps its index in the engine
    assert controller.engine_index(t0) == 0 and controller.engine_index(t1) == 1
    controller.toggle_mute(t1)
    assert controller._mutes()[:2] == [False, True]
    vol = t1.volume_effect
    vol.parameters[0]._base_value = -12.0
    controller.apply_param(t1, vol, vol.parameters[0])
    assert controller.param_value(t1, vol, vol.parameters[0], 0.0) == -12.0
    assert controller.param_value(t0, t0.volume_effect, t0.volume_effect.parameters[0], 0.0) != -12.0


def test_add_and_remove_track(engine):
    project, controller = engine
    track = Track("extra", "b.wav")
    track.ensure_builtin_effects()
    project.add_track(track)
    controller.add_track(track)
    assert controller.play()
    assert wait_position(controller, lambda p: p > 0.1)
    project.remove_track(track)
    controller.remove_track(track)
    assert controller.is_playing
    controller.pause()


def test_removing_every_track_stops_the_sound(engine):
    project, controller = engine
    assert controller.play()
    assert wait_position(controller, lambda p: p > 0.1)
    for track in list(project.tracks):
        project.remove_track(track)
        controller.remove_track(track)
    assert not controller.engine.state().playing
    assert controller.engine.track_peaks() == []


def test_a_track_that_cannot_be_added_leaves_the_engine_as_it_was(engine):
    project, controller = engine
    before = list(controller._order)
    track = Track("broken", "no-such-file.wav")
    track.ensure_builtin_effects()
    project.add_track(track)
    with pytest.raises(RuntimeError):
        controller.add_track(track)
    project.remove_track(track)
    assert controller._order == before
    assert controller.engine_index(track) is None


def test_unavailable_effects_pass_through_in_place(engine):
    project, controller = engine
    t1 = project.get_track_by_id(1)
    odd = Effect("-ea", "Amplify %")
    odd.add_parameter("amp-%", 50.0)
    lowpass = [e for e in t1.effects if e.effect_id == "lowpass"][0]
    t1.effects.insert(t1.effects.index(lowpass), odd)
    controller.rebuild_track(t1)
    assert "-ea (not available)" in controller.describe()
    # The effects after it are still where the project has them
    param = lowpass.parameters[0]
    param._base_value = 1234.0
    controller.apply_param(t1, lowpass, param)
    assert controller.param_value(t1, lowpass, param, 0.0) == 1234.0
    assert controller.play()
    controller.pause()


def test_parameters_are_matched_by_name():
    from mixlab.effects import align_parameters
    effect = Effect("-el:hardLimiter", "Hard Limiter")
    effect.add_parameter("Residue level", 0.5)
    effect.add_parameter("dB limit", -3.0)
    assert align_parameters(effect) is None
    assert [(p.name, p._base_value) for p in effect.parameters] == [
        ("dB limit", -3.0), ("Wet level", 1.0), ("Residue level", 0.5)]
    odd = Effect("ladspa:hardLimiter", "Hard Limiter")
    odd.add_parameter("Volume", 1.0)
    assert "Volume" in align_parameters(odd)
    assert [p.name for p in odd.parameters] == ["Volume"]
    # Saved with another version of the plugin, which had one more
    # parameter (before the others): each value still on its control, the
    # unknown one kept after them (saved, not used)
    newer = Effect("-el:hardLimiter", "Hard Limiter")
    newer.add_parameter("Lookahead", 5.0)
    newer.add_parameter("dB limit", -3.0)
    newer.add_parameter("Wet level", 0.8)
    newer.add_parameter("Residue level", 0.5)
    assert "Lookahead" in align_parameters(newer)
    assert [(p.name, p._base_value) for p in newer.parameters] == [
        ("dB limit", -3.0), ("Wet level", 0.8), ("Residue level", 0.5), ("Lookahead", 5.0)]
    # Its on/off is not the plugin's: not said unknown, kept last
    switched = Effect("-el:hardLimiter", "Hard Limiter")
    switched.add_parameter("Residue level", 0.5)
    switched.add_parameter("dB limit", -3.0)
    switched.ensure_on()
    switched.on_parameter._base_value = 0.0
    assert align_parameters(switched) is None
    assert [(p.name, p._base_value) for p in switched.parameters] == [
        ("dB limit", -3.0), ("Wet level", 1.0), ("Residue level", 0.5), ("On", 0.0)]


def test_short_lv2_names():
    from mixlab.effects import canonical_id
    uri = "http://plugin.org.uk/swh-plugins/sc4"
    if uri not in mixengine.Engine.lv2_plugins():
        pytest.skip("SWH's LV2 plugins not installed (lv2-swh-plugins, swh-lv2)")
    assert canonical_id("lv2:sc4") == "lv2:" + uri


def test_end_of_project_is_reported(engine):
    project, controller = engine
    events = []
    controller.on_event = events.append
    controller.seek(controller.get_length() - 0.3)
    assert controller.play()
    assert wait_position(controller, lambda p: not controller.is_playing)
    t0 = time.monotonic()
    while not events and time.monotonic() - t0 < 1.0:
        time.sleep(0.02)
    assert events == ["ended"]
    assert controller.play()                # from the start again
    assert wait_position(controller, lambda p: 0 < p < 1.0)
    controller.pause()


def test_catalog_offers_playable_effects_with_details(tmp_path, monkeypatch):
    from mixlab import effects
    # A plugin found failing by tools/check-plugins.sh is not offered
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    (tmp_path / "mixlab").mkdir()
    (tmp_path / "mixlab" / "plugin-check.txt").write_text(
        "CRASH ladspa:hardLimiter: signal 11\nOK ladspa:sc4: fine\n")
    catalog = effects.load_catalog()
    offered = {e.effect_id for e in catalog.offered()}
    assert {"gain", "pan", "lowpass", "highpass", "clip", "time-delay", "ladspa:sc4"} <= offered
    assert "ladspa:hardLimiter" not in offered and catalog.hidden >= 1
    # but a project using it still gets its parameter details
    assert catalog.get("-el:hardLimiter").param("dB limit") is not None
    cutoff = catalog.get("lowpass").param("cutoff-freq")
    assert cutoff.logarithmic and cutoff.format(250) == "250.0 Hz"
    gain = catalog.get("-eadb").param("gain-db")
    assert gain.format(-3.5) == "-3.5 dB"


def test_play_backward_until_nothing_is_cached(engine):
    project, controller = engine
    assert controller.play()
    assert wait_position(controller, lambda p: p > 1.0)
    assert controller.toggle_reverse() is True
    assert controller.is_reversing
    turned = controller.current_position
    assert wait_position(controller, lambda p: p < turned - 0.3)
    # Back to where forward playback started: nothing cached before it
    assert wait_position(controller, lambda p: not controller.is_playing, timeout=5.0)
    assert not controller.is_reversing
    assert controller.current_position < 0.05
    # Playing again goes forward
    assert controller.play()
    assert wait_position(controller, lambda p: p > 0.3)
    controller.pause()


def test_backward_then_forward_and_mix_changes(engine):
    project, controller = engine
    assert controller.play()
    assert wait_position(controller, lambda p: p > 1.5)
    assert controller.toggle_reverse() is True
    turned = controller.current_position
    assert wait_position(controller, lambda p: p < turned - 0.2)
    # Toggling again: forward from where it is
    assert controller.toggle_reverse() is False
    assert not controller.is_reversing and controller.is_playing
    at = controller.current_position
    assert wait_position(controller, lambda p: p > at + 0.2)
    # A change to the mix while playing backward goes forward again
    events = []
    controller.on_event = events.append
    assert controller.toggle_reverse() is True
    at = controller.current_position
    assert wait_position(controller, lambda p: p < at - 0.1)
    controller.toggle_mute(project.tracks[0])
    assert not controller.is_reversing      # at once
    assert controller.is_playing
    time.sleep(0.3)
    assert events == ["forward"]
    at = controller.current_position
    assert wait_position(controller, lambda p: p > at + 0.1)
    controller.pause()


def test_the_export_settings_give_its_range_format_and_options(engine, project_dir):
    from mixlab.engine import describe_format
    from mixlab.project import ExportSettings
    project, controller = engine
    settings = ExportSettings()
    settings.start, settings.end = project.markers[1], project.markers[2]   # 2 s to 4 s
    for fmt, bits, subtype in (("wav", 16, "PCM_16"), ("wav", 24, "PCM_24"), ("wav", 32, "FLOAT"),
                               ("flac", 16, "PCM_16"), ("flac", 24, "PCM_24")):
        settings.format, settings.bits = fmt, bits
        out = project_dir / f"part-{bits}.{fmt}"
        assert controller.render_to_file(str(out), settings=settings)
        info = sf.info(str(out))
        assert (info.subtype, info.samplerate, info.channels) == (subtype, SR, 1)
        assert info.frames == 2 * SR
    assert describe_format(settings) == "FLAC, 24 bits, level 5"
    settings.bits = 16
    assert describe_format(settings) == "FLAC, 16 bits, dithered, level 5"
    if controller.engine.mp3_encoder():
        settings.format, settings.mp3 = "mp3", "V2"
        out = project_dir / "part.mp3"
        assert controller.render_to_file(str(out), settings=settings)
        x, rate = sf.read(str(out))
        assert rate == SR and abs(len(x) - 2 * SR) < 2 * 1152 + 2000
        assert describe_format(settings) == "MP3, variable, about 190 kbit/s (V2)"
    if controller.engine.opus_encoder():
        settings.format, settings.opus = "opus", 96
        out = project_dir / "part.opus"
        assert controller.render_to_file(str(out), settings=settings)
        info = sf.info(str(out))
        # (Opus is always 48 kHz: the mix resampled to it, the same length)
        assert (info.subtype, info.samplerate, info.channels) == ("OPUS", 48000, 1)
        assert abs(info.frames - 2 * 48000) <= 2
        assert describe_format(settings) == "Opus, 96 kbit/s"


def test_an_opus_file_is_a_track_like_the_others(project_dir):
    from mixlab.file_utils import is_audio_file
    from mixlab.modes.track import file_details
    if not mixengine.Engine.opus_decoder() or not mixengine.Engine.opus_encoder():
        pytest.skip("no libopusfile or libopusenc")
    path = project_dir / "tone.opus"
    t = np.arange(48000) / 48000
    tone = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    sf.write(str(project_dir / "tone.wav"), tone, 48000)
    engine = mixengine.Engine(48000)
    engine.set_tracks([str(project_dir / "tone.wav")])
    assert engine.export(str(path), format="opus", opus=128) is not None
    [track] = engine.set_tracks([str(path)])
    assert (track['channels'], track['file_rate']) == (1, 48000)
    assert abs(track['seconds'] - 1.0) < 0.001
    assert is_audio_file(str(path))
    assert file_details(str(path)).startswith("Opus, 48000 Hz, mono, 0:01.0")


@pytest.mark.parametrize("name,kind", [("live.w64", "W64"), ("long.rf64", "RF64"),
                                       ("long-named-wav.wav", "RF64")])
def test_wave64_and_rf64_files_are_tracks_like_the_others(project_dir, name, kind):
    """The 64-bit variants of WAV, as libsndfile writes them, played as
    they are (an RF64 file named .wav too: told by its header)"""
    from mixlab.file_utils import is_audio_file
    from mixlab.modes.track import file_details
    path = project_dir / name
    tone = (0.3 * np.sin(2 * np.pi * 440 * np.arange(48000) / 48000)).astype(np.float32)
    sf.write(str(path), np.stack([tone, -tone], axis=1), 48000, format=kind,
             subtype="PCM_24")
    engine = mixengine.Engine(48000)
    [track] = engine.set_tracks([str(path)])
    assert (track['channels'], track['file_rate']) == (2, 48000)
    assert abs(track['seconds'] - 1.0) < 0.0001
    assert is_audio_file(str(path))
    assert file_details(str(path)) == f"{kind}, 24-bit, 48000 Hz, stereo, 0:01.000"


def test_a_build_of_another_interface_is_refused(monkeypatch):
    from mixlab import engine
    engine.import_mixengine()
    monkeypatch.setattr(mixengine, "INTERFACE", engine.ENGINE_INTERFACE + 1)
    with pytest.raises(RuntimeError, match="run make"):
        engine.import_mixengine()
    monkeypatch.delattr(mixengine, "INTERFACE")
    with pytest.raises(RuntimeError, match="interface 0"):
        engine.import_mixengine()


def test_an_outputs_lag_is_made_up_for_as_long_at_any_rate():
    # (the devices view's top for a lag typed in: 1 s at any rate; at
    # 96 kHz and above it was cut, 683 ms at 96 kHz, 341 ms at 192 kHz)
    from mixlab.modes.devices import delay_frames
    for rate in (44100, 48000, 96000, 192000, 384000):
        assert delay_frames(rate) == mixengine.delay_max(rate)
        assert delay_frames(rate) * 1000 / rate > 1000, rate


def test_the_warning_of_non_finite_samples_names_the_plugin_and_its_track(engine):
    """When a plugin gives NaN, the log says which one, on which track (the
    engine's last, as (node, effect)); the mix track's too"""
    from mixlab.logger import get_logger
    project, engine = engine
    track = project.tracks[0]
    real = engine.engine
    where = [(0, 1)]

    class Faulty:
        def __getattr__(self, name):
            return getattr(real, name)

        def nonfinite(self):
            return 3

        def nonfinite_at(self):
            return where[0]

    def fresh():
        # (each case a first time, not summed with the one before: see
        # logger.Repeated)
        engine._nonfinite = 0
        engine._nonfinite_log = Repeated(engine._nonfinite_log.first, engine._nonfinite_log.more)

    from mixlab.logger import Repeated
    engine.engine = Faulty()
    try:
        fresh()
        engine._check_plugin_output()
        effect = track.effects[1]
        message = get_logger().messages[-1].message
        assert message.startswith("Plugins produced 3 non-finite samples (NaN), replaced with "
                                  f"silence: {effect.name} ({effect.effect_id}) on {track.name} "
                                  "misbehaves (")
        fresh()
        mix = project.mix_track
        where[0] = (mixengine.MASTER, len(mix.effects) - 1)
        engine._check_plugin_output()
        assert f"on {mix.name} misbehaves" in get_logger().messages[-1].message
        # (not known: the tracks changed since)
        fresh()
        where[0] = (99, 0)
        engine._check_plugin_output()
        assert ": a plugin misbehaves (" in get_logger().messages[-1].message
    finally:
        engine.engine = real


def test_a_seek_waits_for_the_one_under_way_then_the_last_is_made(engine):
    """Storage slow to answer: seeks made while one is under way wait for
    it to land, only the last one is made then; the position said is
    that one meanwhile, so that keys held down add up"""
    project, controller = engine
    real = controller.engine
    pending, sent = [False], []

    class Slow:
        def __getattr__(self, name):
            return getattr(real, name)

        def seek_pending(self):
            return pending[0]

        def seek(self, seconds):
            sent.append(seconds)
            real.seek(seconds)

    controller.engine = Slow()
    try:
        controller.play()
        wait_position(controller, lambda p: p > 0.05)
        controller.seek(2.0)
        assert sent == [2.0]
        pending[0] = True               # not landed yet
        controller.seek(controller.current_position + 8.0)
        controller.seek(controller.current_position + 8.0)
        assert sent == [2.0] and controller.current_position == 18.0
        controller._tick()              # still under way: still waiting
        assert sent == [2.0]
        pending[0] = False              # landed: the last one made
        controller._tick()
        assert sent == [2.0, 18.0] and controller._next_seek is None
        # Stopped, or nothing under way: made at once
        controller.seek(3.0)
        assert sent[-1] == 3.0
        controller.pause()
        pending[0] = True
        controller.seek(4.0)
        assert sent[-1] == 4.0
        # Paused with one waiting: made then, where the keys asked to go
        controller.play()
        controller.seek(30.0)
        assert sent[-1] == 4.0 and controller._next_seek == 30.0
        controller.pause()
        assert sent[-1] == 30.0 and controller._next_seek is None
        # Another project: none left from this one
        controller.play()
        controller.seek(40.0)
        assert controller._next_seek == 40.0
        controller.engine = real
        controller.load_project(project)
        assert controller._next_seek is None
    finally:
        controller.engine = real
