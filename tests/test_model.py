# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The project model, without an interface nor an audio engine
(tests/test_mixengine.py has the engine's): run with
"python3 -m pytest tests" from the repo root
"""

import math
import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mixlab.commands import parse_time
from mixlab.effects import canonical_id
from mixlab.project import Effect, Project, Track

from helpers import StubInterface, load, volume_param


def test_parse_time():
    assert parse_time("90") == 90
    assert parse_time("1:30") == 90
    assert parse_time("1:00:01.5") == 3601.5
    assert parse_time("x") is None
    assert parse_time("-3") is None
    assert parse_time("inf") is None and parse_time("1:nan") is None and parse_time("1e309") is None


def test_canonical_id_translates_ecasound_ids():
    assert canonical_id("-eadb:0") == "gain"
    assert canonical_id("-epp") == "pan"
    assert canonical_id("-efl") == "lowpass" and canonical_id("-efh") == "highpass"
    assert canonical_id("-eal") == "clip"
    assert canonical_id("-el:sc4,1,2") == "ladspa:sc4"
    assert canonical_id("-el:zita-reverb") == "ladspa:zita-reverb"
    assert canonical_id("-elv2:http://x.org/p") == "lv2:http://x.org/p"
    assert canonical_id("ladspa:sc4") == "ladspa:sc4" and canonical_id("gain") == "gain"
    assert canonical_id("-etr") == "-etr"       # unknown: kept, then skipped


def test_builtin_effects_added_in_order():
    track = Track("t", "x.wav", track_id=1)
    track.effects.append(Effect("-efl", "Lowpass"))
    track.ensure_builtin_effects()
    assert [e.effect_id for e in track.effects] == ["gain", "pan", "lowpass"]
    assert track.volume_effect.is_builtin and track.pan_effect.is_builtin


def test_load_automations_and_instances(project_dir):
    project = load(project_dir)
    t1 = project.get_track_by_id(1)
    lowpass = [e for e in t1.effects if e.effect_id == "lowpass"]
    assert [t1.instance_of(e) for e in lowpass] == [0, 1]
    assert not lowpass[0].parameters[0].automations
    assert lowpass[1].parameters[0].automations[0].value == 8000

    vol = volume_param(t1)
    # Step to -20 at 2s over 1s, then to -6 at 4s over 0.5s
    assert vol.envelope == [(2.0, 0), (3.0, -20), (4.0, -20), (4.5, -6)]
    # The engine gets the base value until the first point
    from mixlab.services import envelope_points
    assert envelope_points(vol) == [(0.0, 0.0), (2.0, 0.0), (3.0, -20.0), (4.0, -20.0),
                                    (4.5, -6.0)]
    assert envelope_points(t1.pan_effect.parameters[0]) is None
    # A first point away from the base value (an envelope automation):
    # the base value held until it, then a step (not a ramp from 0 s)
    vol.envelope = [(4.0, -12.0)]
    assert envelope_points(vol) == [(0.0, 0.0), (4.0, 0.0), (4.0, -12.0)]


def test_round_trip_is_lossless(project_dir):
    project = load(project_dir)
    project.save(project_dir / "copy.mixlab")
    text = (project_dir / "copy.mixlab").read_text(encoding="utf-8")
    assert "Test é" in text                      # unicode kept readable
    assert "track_id: [1, 2]" in text            # multi-track automation grouped
    # ecasound ids of the original are saved as the engine's ids
    assert "effect_id: lowpass" in text and "-efl" not in text and "-eadb" not in text
    again = Project.load(project_dir / "copy.mixlab")

    def snapshot(p):
        result = []
        for t in p.tracks:
            for e in t.effects:
                for prm in e.parameters:
                    result.append((t.track_id, e.effect_id, t.instance_of(e), prm.name, prm._base_value,
                                   [(a.marker.number, a.value, a.type,
                                     a.ramp_duration or p.default_automation_step_ramp)
                                    for a in prm.automations]))
        return result
    assert snapshot(project) == snapshot(again)


def test_solo_is_not_saved_nor_loaded(project_dir):
    project = load(project_dir)
    project.tracks[0].solo = True
    project.tracks[1].mute = True
    project.save(project_dir / "copy.mixlab")
    data = yaml.safe_load((project_dir / "copy.mixlab").read_text(encoding="utf-8"))
    assert all('solo' not in t for t in data['tracks'])
    again = Project.load(project_dir / "copy.mixlab")
    assert not again.tracks[0].solo and again.tracks[1].mute     # the mute is kept
    # An older file's solo is ignored
    data['tracks'][1]['solo'] = True
    (project_dir / "old.mixlab").write_text(yaml.safe_dump(data), encoding="utf-8")
    assert not any(t.solo for t in Project.load(project_dir / "old.mixlab").tracks)


def test_save_as_other_dir_rebases_paths(project_dir):
    project = load(project_dir)
    (project_dir / "sub").mkdir()
    project.save(project_dir / "sub" / "p.mixlab")
    again = Project.load(project_dir / "sub" / "p.mixlab")
    assert again.tracks[0].file == "../a.wav"
    assert not again.validate_track_files()


def test_files_inside_the_project_folder_are_saved_relative(project_dir, tmp_path_factory):
    """A file inside the project's folder, given absolute (added, or a
    take recorded, before the project had a file), is saved relative to
    it; one outside stays absolute"""
    project = load(project_dir)
    project.filepath = None
    outside = tmp_path_factory.mktemp("elsewhere") / "c.wav"
    project.tracks[0].file = str(project_dir / "a.wav")
    project.tracks[0].takes = [{"file": str(project_dir / "takes" / "a-1.flac"), "offset": 0.0}]
    project.tracks[1].file = str(outside)
    project.save(project_dir / "new.mixlab")
    data = yaml.safe_load((project_dir / "new.mixlab").read_text(encoding="utf-8"))
    tracks = [t for t in data['tracks'] if t.get('file')]
    assert tracks[0]['file'] == "a.wav" and tracks[0]['takes'][0]['file'] == "takes/a-1.flac"
    assert tracks[1]['file'] == str(outside)
    assert project.tracks[0].file == "a.wav" and project.tracks[1].file == str(outside)


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                    reason="root writes in a read-only folder (tools/test-ubuntu.sh's container)")
def test_failed_save_as_leaves_the_paths_alone(project_dir):
    project = load(project_dir)
    project.filepath = project_dir / "test.mixlab"
    (project_dir / "ro").mkdir()
    (project_dir / "ro").chmod(0o500)
    try:
        with pytest.raises(OSError):
            project.save(project_dir / "ro" / "p.mixlab")
    finally:
        (project_dir / "ro").chmod(0o700)
    assert project.tracks[0].file == "a.wav"
    assert not list((project_dir / "ro").iterdir())
    project.save(project_dir / "test.mixlab")
    assert Project.load(project_dir / "test.mixlab").tracks[0].file == "a.wav"


def test_saving_through_a_symlink_keeps_the_link(project_dir):
    project = load(project_dir)
    (project_dir / "real").mkdir()
    (project_dir / "test.mixlab").rename(project_dir / "real" / "t.mixlab")
    (project_dir / "test.mixlab").symlink_to(project_dir / "real" / "t.mixlab")
    project.name = "renamed"
    project.save(project_dir / "test.mixlab")
    assert (project_dir / "test.mixlab").is_symlink()
    again = Project.load(project_dir / "test.mixlab")
    assert again.name == "renamed" and again.tracks[0].file == "a.wav"
    assert not list((project_dir / "real").glob("*.tmp"))
    # (the generation kept is the target's, beside it)
    assert (project_dir / "real" / "t.mixlab.~1~").exists()


def test_saving_keeps_each_previous_file_as_a_generation(project_dir):
    path = project_dir / "test.mixlab"
    original = path.read_text(encoding="utf-8")
    project = load(project_dir)
    project.name = "first"
    project.save(path)
    project.name = "second"
    project.save(path)
    assert (project_dir / "test.mixlab.~1~").read_text(encoding="utf-8") == original
    assert Project.load(project_dir / "test.mixlab.~2~").name == "first"
    assert Project.load(path).name == "second"
    # (a gap, a generation deleted: after the highest)
    (project_dir / "test.mixlab.~1~").unlink()
    project.save(path)
    assert Project.load(project_dir / "test.mixlab.~3~").name == "second"
    # (a new file: nothing to keep)
    project.save(project_dir / "new.mixlab")
    assert not list(project_dir.glob("new.mixlab.~*"))


def test_loading_makes_track_ids_unique(project_dir):
    text = (project_dir / "test.mixlab").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    tracks = data["tracks"]
    assert len(tracks) >= 2
    # The first track without an id, the second one's id given twice
    first_id = tracks[1]["track_id"]
    del tracks[0]["track_id"]
    tracks.append(dict(tracks[1], description="Copy"))
    (project_dir / "dup.mixlab").write_text(yaml.dump(data), encoding="utf-8")
    p = Project.load(project_dir / "dup.mixlab")
    ids = [t.track_id for t in p.tracks]
    assert len(set(ids)) == len(ids)
    assert ids[1] == first_id


def test_loading_numbers_markers_in_time_order(project_dir):
    text = (project_dir / "test.mixlab").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    markers = data["markers"]
    # Added by hand at the end: an early marker, and one named by default
    markers.append({"number": 50, "name": "Early", "time": 0.5})
    markers.append({"number": 51, "name": "Marker 51", "time": 1e6})
    (project_dir / "added.mixlab").write_text(yaml.dump(data), encoding="utf-8")
    p = Project.load(project_dir / "added.mixlab")
    assert [m.number for m in p.markers] == list(range(len(markers)))
    times = [m.time for m in p.markers]
    assert times == sorted(times)
    assert p.markers[0].name == "Start"
    assert p.get_marker(1).name == "Early"
    assert p.markers[-1].name == f"Marker {len(markers) - 1}"
    # The automations stay with their markers
    before = {m.time: [(a.parameter.name, a.value) for a in m.automations]
              for m in Project.load(project_dir / "test.mixlab").markers}
    assert any(before.values())
    for m in p.markers:
        assert [(a.parameter.name, a.value) for a in m.automations] == before.get(m.time, [])
    # Saved in that order
    p.save(project_dir / "added.mixlab")
    saved = yaml.safe_load((project_dir / "added.mixlab").read_text(encoding="utf-8"))["markers"]
    assert [m["number"] for m in saved] == list(range(len(markers)))
    assert [m["time"] for m in saved] == times


def test_markers_stay_numbered_in_time_order(project_dir):
    p = Project.load(project_dir / "test.mixlab")

    def numbered():
        times = [m.time for m in p.markers]
        return ([m.number for m in p.markers] == list(range(len(times)))
                and times == sorted(times))

    first = p.markers[1]
    automated = next(m for m in p.markers if m.automations)
    autos = list(automated.automations)
    # Added before the others: numbered 1, a default name to match
    early = p.add_marker(None, first.time / 2)
    assert numbered() and early.number == 1 and early.name == "Marker 1"
    assert first.number == 2
    # Added at the same time as another: after it
    twin = p.add_marker("Twin", first.time)
    assert numbered() and twin.number == first.number + 1
    # Moved past others
    last = p.markers[-1]
    p.move_marker(early, last.time + 10)
    assert numbered() and early is p.markers[-1] and first.number == 1
    # Deleted: no gap; the automations stay with their markers
    p.remove_marker(twin.number)
    assert numbered() and twin not in p.markers
    assert automated.automations == autos
    for auto in autos:
        assert auto.marker is automated
    # Saved so
    p.save(project_dir / "renumbered.mixlab")
    q = Project.load(project_dir / "renumbered.mixlab")
    assert [(m.number, m.name, m.time) for m in q.markers] == \
        [(m.number, m.name, m.time) for m in p.markers]


def test_envelopes_from_overlapping_and_instant_steps():
    from mixlab.project import Automation, Marker, Project, Track
    from mixlab.services import rebuild_parameter_envelope
    project = Project("p")
    project.default_automation_step_ramp = 2.0
    project.point_side = "after"
    track = Track("t", "a.wav")
    track.ensure_builtin_effects()
    param = track.volume_effect.parameters[0]

    def envelope(*autos):
        param.automations = []
        for time, value, ramp in autos:
            auto = Automation(Marker(len(param.automations) + 1, "m", time), track,
                              track.volume_effect, param, value)
            auto.ramp_duration = ramp
            param.automations.append(auto)
        rebuild_parameter_envelope(param, project)
        return param.envelope

    # A ramp cut by the next marker: that one starts from the value reached
    # and its own value holds afterwards
    assert envelope((10, -6, 2.0), (11, -20, 1.0)) == [(10, 0), (11, -3.0), (12, -20)]
    # Ramp 0: a step at once, not a fade from the start
    assert envelope((60, -20, 0.0),) == [(60, 0), (60, -20)]
    # Two markers at the same time: the later wins, each a step
    assert envelope((10, -6, 0.0), (10, -12, 0.0)) == [(10, 0), (10, -6), (10, -12)]


def test_remove_marker_removes_its_automations(project_dir):
    project = load(project_dir)
    removed = project.remove_marker(2)
    assert len(removed) == 2
    for track in project.tracks:
        assert all(a.marker.number != 2 for a in volume_param(track).automations)
    assert project.remove_marker(0) is None


def test_remove_effect_and_track_remove_their_automations(project_dir):
    project = load(project_dir)
    t1 = project.get_track_by_id(1)
    lowpass = [e for e in t1.effects if e.effect_id == "lowpass"][1]
    assert len(t1.remove_effect(lowpass)) == 1
    marker1 = project.get_marker(1)
    assert all(a.effect is not lowpass for a in marker1.automations)

    removed = project.remove_track(t1)
    assert len(removed) == 2
    assert all(a.track is not t1 for m in project.markers for a in m.automations)


def test_parameter_context_edits_controlling_automation(project_dir):
    class FakeController:
        current_position = 3.5

        def apply_param(self, *args):
            self.applied = args

    controller = FakeController()
    project = load(project_dir, controller)
    t1 = project.get_track_by_id(1)
    ctx = project.param_service.context(t1, t1.volume_effect, volume_param(t1))
    assert ctx.value == -20 and ctx.controlling_marker.number == 1
    ctx.value = -12
    assert volume_param(t1)._base_value == 0          # base untouched
    assert volume_param(t1).automations[0].value == -12
    assert controller.applied[2] is volume_param(t1)  # pushed to the engine


def test_the_volume_heads_the_chain_and_the_pan_stays_where_it_is(project_dir):
    from mixlab.project import Effect, Track
    project = load(project_dir)
    t2 = project.tracks[1]
    assert [e.effect_id for e in t2.effects] == ["gain", "pan"]     # pan added
    # Out of place, a second volume: the first moves to the head; the
    # first pan stays where it is (effects may go before it), the track's
    # own
    track = Track(name="x", file="a.wav")
    for effect_id in ("lowpass", "pan", "gain", "gain", "pan"):
        track.effects.append(Effect(effect_id, effect_id))
    first_gain, first_pan = track.effects[2], track.effects[1]
    track.ensure_builtin_effects()
    assert [e.effect_id for e in track.effects] == ["gain", "lowpass", "pan", "gain", "pan"]
    assert track.volume_effect is first_gain and track.pan_effect is first_pan
    assert [e.is_builtin for e in track.effects] == [True, False, True, False, False]
    # Loading again keeps it so (no pan added at the head)
    track.ensure_builtin_effects()
    assert [e.effect_id for e in track.effects] == ["gain", "lowpass", "pan", "gain", "pan"]


def test_the_mix_track_is_saved_and_loaded(project_dir):
    """A project without one gets the defaults; it is saved first, as
    track 0, and automations refer to it"""
    from mixlab.project import Automation
    project = load(project_dir)
    mix = project.mix_track
    assert mix.is_mix and mix.name == "Master" and mix.file is None
    assert [e.effect_id for e in mix.effects] == ["gain", "pan", "limiter"]
    assert all(e.is_builtin for e in mix.effects)
    assert project.get_track_by_id(0) is mix
    assert project.all_tracks() == [mix] + project.tracks
    # Its volume automated at marker 1, the limiter bypassed
    marker = project.get_marker(1)
    param = mix.volume_effect.parameters[0]
    auto = Automation(marker, mix, mix.volume_effect, param, -4.0)
    marker.automations.append(auto)
    param.automations.append(auto)
    mix.effects[-1].enabled = False
    project.save(project_dir / "saved.mixlab")
    data = yaml.safe_load((project_dir / "saved.mixlab").read_text(encoding="utf-8"))
    first = data["tracks"][0]
    assert first["track_id"] == 0 and "file" not in first and len(data["tracks"]) == 3
    again = Project.load(project_dir / "saved.mixlab")
    mix = again.mix_track
    assert [t.track_id for t in again.tracks] == [t.track_id for t in project.tracks]
    assert not mix.effects[-1].enabled
    autos = mix.volume_effect.parameters[0].automations
    assert len(autos) == 1 and autos[0].value == -4.0 and autos[0].marker.number == 1


def test_the_mix_tracks_volume_pan_and_limiter_stay_last(project_dir):
    from mixlab.modes.effect import EffectListMode

    class Controller:
        def rebuild_track(self, track):
            pass

    project = load(project_dir)
    ui = StubInterface(project)
    ui.controller = Controller()
    mix = project.mix_track
    mode = EffectListMode(ui, -1)
    assert mode._get_current_track() is mix
    ids = lambda: [e.effect_id for e in mix.effects]
    # Not deleted, not moved
    for index in (0, 1, 2):
        mix.current_effect_idx = index
        for key in ('d', 'd', 's-up', 's-down'):
            mode.handle_key(key)
        assert ids() == ["gain", "pan", "limiter"]
    # Inserts come before them, and stay there
    mix.effects.insert(0, Effect("lowpass", "Lowpass"))
    mix.effects.insert(0, Effect("gain", "Gain"))
    mix.current_effect_idx = 1
    mode.handle_key('s-down')
    assert ids() == ["gain", "lowpass", "gain", "pan", "limiter"]
    assert "stay last" in ui.status_message
    mix.current_effect_idx = 0
    mode.handle_key('s-up')
    assert ids() == ["gain", "lowpass", "gain", "pan", "limiter"]
    # Loaded again: the pinned volume is still the last one (the inserted
    # one keeps its place), and a limiter found elsewhere is dropped
    inserted, pinned = mix.effects[0], mix.effects[2]
    mix.effects.insert(1, Effect("limiter", "Limiter"))
    mix.ensure_builtin_effects()
    assert ids() == ["gain", "lowpass", "gain", "pan", "limiter"]
    assert mix.effects[0] is inserted and not inserted.is_builtin
    assert mix.effects[2] is pinned and pinned.is_builtin and mix.volume_effect is pinned


def test_move_marker_rebuilds_envelopes(project_dir):
    project = load(project_dir)
    t1 = project.get_track_by_id(1)
    project.param_service.refresh_automations(project.move_marker(project.get_marker(1), 1.0))
    assert volume_param(t1).envelope == [(1.0, 0), (2.0, -20), (4.0, -20), (4.5, -6)]


def test_parameter_steps_follow_the_parameter_kind():
    from mixlab.effects import EffectInfo, ParamInfo
    from mixlab.modes.effect import stepped, to_end
    info = EffectInfo("lv2:x", "X", "", "Other", [
        ParamInfo("On", 0.0, 0.0, 1.0, "toggle"),
        ParamInfo("Room", 2.0, 0.0, 5.0, "choice",
                  choices=[(0.0, "Small"), (1.0, "Medium"), (2.0, "Large"), (5.0, "Huge")]),
        ParamInfo("Voices", 4.0, 1.0, 8.0, "integer"),
        ParamInfo("Freq", 1000.0, 20.0, 20000.0, logarithmic=True, unit="Hz"),
        ParamInfo("Mix", 0.5, 0.0, 1.0),
    ])

    def step(name, value, steps):
        return stepped(info.param(name), value, steps)
    assert step("On", 0.0, +1) == 1.0 and step("On", 1.0, -1) == 0.0
    assert step("Room", 2.0, +1) == 5.0 and step("Room", 5.0, +1) == 5.0
    assert step("Room", 2.0, -10) == 0.0
    assert step("Voices", 4.0, +1) == 5.0 and step("Voices", 8.0, +1) == 8.0
    # Logarithmic: 100 steps across the range, by ratio
    up = step("Freq", 1000.0, +1)
    assert abs(up / 1000.0 - 1000.0 ** 0.01) < 1e-3
    assert step("Freq", 1000.0, +1000) == 20000.0
    assert step("Mix", 0.5, +1) == 0.51
    # Fractions of a step: whole numbers and choices still move by one
    assert step("Mix", 0.5, +0.1) == pytest.approx(0.501)
    assert step("Voices", 4.0, -0.1) == 3.0
    assert step("Room", 1.0, +0.1) == 2.0
    assert step("Freq", 1000.0, +0.1) > 1000.0
    assert to_end(info.param("Room"), +1) == 5.0 and to_end(info.param("Mix"), -1) == 0.0
    assert info.param("Room").format(5.0) == "Huge"
    assert info.param("On").format(1.0) == "on"
    assert info.param("Voices").format(3.0) == "3"


def test_a_gain_given_as_a_factor_is_shown_stepped_and_typed_in_db():
    # (Linux Studio Plugins' unit "G": 1 is 0 dB)
    from mixlab.effects import ParamInfo
    from mixlab.modes.effect import DB_STEP, stepped
    gain = ParamInfo("Gain 1", 1.0, 0.01585, 63.0957, logarithmic=True, unit="G")
    level = ParamInfo("Input gain", 1.0, 0.0, 10.0, logarithmic=True, unit="G")
    assert gain.in_db and not ParamInfo("Freq", 1000.0, unit="Hz").in_db
    assert gain.format(1.5849) == "4.0 dB" and gain.format(1.0) == "0.0 dB"
    assert gain.format(0.99999) == "0.0 dB" and level.format(0.0) == "-inf dB"
    assert gain.range_text() == "range -36 to 36 dB"
    assert level.range_text() == "range -inf to 20 dB"
    assert gain.stored(6.0) == pytest.approx(1.99526, abs=1e-5)
    assert gain.shown(gain.stored(-12.5)) == pytest.approx(-12.5)
    # By DB_STEP, from -60 dB at 0, within the range
    assert gain.shown(stepped(gain, 1.0, +1)) == pytest.approx(DB_STEP)
    assert gain.shown(stepped(gain, 1.5849, -10)) == pytest.approx(4.0 - 10 * DB_STEP, abs=0.01)
    assert level.shown(stepped(level, 0.0, +1)) == pytest.approx(-60 + DB_STEP)
    assert stepped(gain, gain.max, +1) == gain.max


def test_values_a_plugin_writes_are_shown_ranged_and_typed_as_it_does(monkeypatch):
    # (a CLAP plugin giving a fraction of its range: 20 Hz to 20 kHz)
    import mixlab
    from mixlab.effects import ParamInfo

    class Engine:
        @staticmethod
        def effect_value_text(kind, index, value):
            assert (kind, index) == ("clap:x", 3)
            return f"{20 * 1000 ** value:.0f} Hz"

        @staticmethod
        def effect_text_value(kind, index, text):
            # (only frequencies with their unit)
            if not text.endswith("Hz"):
                return None
            return math.log10(float(text[:-2]) / 20) / 3

    fake = type("mixengine", (), {"Engine": Engine})
    monkeypatch.setattr(mixlab, "mixengine", fake, raising=False)
    monkeypatch.setitem(sys.modules, "mixlab.mixengine", fake)
    cutoff = ParamInfo("Cutoff", 0.5, 0.0, 1.0, unit=None, texts=True, effect_id="clap:x", index=3)
    assert cutoff.format(0.5) == "632 Hz"
    assert cutoff.range_text() == "range 20 Hz to 20000 Hz"
    assert cutoff.parse("2000 Hz") == pytest.approx(math.log10(100) / 3)
    # Not a text it reads: its own value if in its range, else nothing
    assert cutoff.parse("0.25") == 0.25
    assert cutoff.parse("5") is None and cutoff.parse("loud") is None
    plain = ParamInfo("Mix", 0.5, 0.0, 1.0)
    assert plain.format(0.5) == "0.50" and plain.parse("0.25") == 0.25


def test_a_new_project_s_limiter_has_the_engine_s_defaults():
    limiter = Project().mix_track.effects[-1]
    assert limiter.effect_id == "limiter"
    assert limiter.get_parameter("ceiling-db")._base_value == -1.0     # dBTP
    assert limiter.get_parameter("release-ms")._base_value == 50.0
    try:
        from mixlab import mixengine
    except ImportError:
        return
    params = {p["name"]: p["default"] for p in mixengine.Engine.describe_effect("limiter", 48000)}
    assert params == {"ceiling-db": -1.0, "release-ms": 50.0}
