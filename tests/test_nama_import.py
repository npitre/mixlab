# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""nama2mixlab (mixlab/nama_import.py): Nama projects, as Nama saves them,
made into MixLab's"""

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from mixlab import nama_import
from mixlab.nama_import import Converter, NamaError, controller_points, controller_wave
from mixlab.project import Project

ROOT = Path(__file__).resolve().parent.parent
SR = 48000


class Nama:
    """A Nama project written as Nama does: every value a string"""

    def __init__(self, directory: Path):
        self.dir = directory
        (directory / ".wav").mkdir(parents=True)
        self.tracks, self.fx = [], []
        self.marks, self.fades, self.inserts = [], [], []
        self.aux = {}
        self.buses = [{"class": "Audio::Nama::SubBus", "name": "Main"},
                      {"class": "Audio::Nama::Bus", "name": "Mixdown"}]
        self.track("Main", source_type="bus", source_id="Main", group="Null", rw="MON")

    def wav(self, name, seconds=4.0, channels=1, level=0.25):
        t = np.arange(int(SR * seconds)) / SR
        x = level * np.sin(2 * np.pi * 440 * t)
        sf.write(self.dir / ".wav" / name, np.column_stack([x] * channels), SR, subtype="PCM_24")

    def effect(self, kind, *params, **fields):
        fx = {"id": f"E{len(self.fx)}", "type": kind, "params": [str(p) for p in params],
              "owns": [], "class": "Audio::Nama::Effect", **fields}
        self.fx.append(fx)
        return fx["id"]

    def track(self, name, effects=(), vol=0, pan=50, wav=None, **fields):
        ids = [self.effect(*e) for e in effects]
        track = {"name": name, "n": str(len(self.tracks) + 1), "class": "Audio::Nama::Track",
                 "group": "Main", "rw": "PLAY", "source_type": "soundcard", "source_id": "1",
                 "pan": self.effect("epp", pan), "vol": self.effect("eadb", vol), **fields}
        track["ops"] = ids + [track["pan"], track["vol"]]
        self.tracks.append(track)
        if wav:
            self.wav(wav)
        return track

    def bus(self, name, **fields):
        self.buses.append({"class": "Audio::Nama::SubBus", "name": name, **fields})

    def convert(self, **options):
        state = {"tracks_data": self.tracks, "effects_data": self.fx, "bus_data": self.buses,
                 "marks_data": [{"name": n, "time": str(t), "class": "Audio::Nama::Mark"}
                                for n, t in self.marks],
                 "fade_data": self.fades, "inserts_data": self.inserts}
        (self.dir / "State.json").write_text(json.dumps(state))
        (self.dir / "Aux.json").write_text(json.dumps(self.aux))
        converter = Converter(self.dir, **options)
        out = self.dir.parent / "out.mixlab"
        project = Project.from_data(converter.convert(), out)
        project.save(out)
        return converter, Project.load(out)


@pytest.fixture
def nama(tmp_path):
    return Nama(tmp_path / "song")


def named(project, name):
    return next(t for t in project.all_tracks() if t.name == name)


def chain(track):
    return [(e.effect_id, round(e.engine_parameters[0].base_value, 3)
             if hasattr(e.engine_parameters[0], "base_value")
             else round(e.engine_parameters[0]._base_value, 3)) for e in track.effects]


def value_at(project, track, effect, seconds):
    """A value on the envelope the engine plays"""
    from mixlab.services import rebuild_parameter_envelope
    param = effect.parameters[0]
    rebuild_parameter_envelope(param, project)
    points = [(p[0], p[1]) for p in param.envelope] if param.envelope else []
    if not points:
        return param._base_value
    return float(np.interp(seconds, [p[0] for p in points], [p[1] for p in points]))


def test_a_plain_track(nama):
    nama.track("sax", vol=-3, pan=30, wav="sax_1.wav")
    converter, project = nama.convert()
    sax = named(project, "sax")
    assert chain(sax) == [("gain", -3), ("pan", 30)]
    assert Path(sax.file) == Path("song/.wav/sax_1.wav")        # (where it was)
    assert project.sample_rate == SR and not sax.mute and not converter.left_out


def test_the_version_chosen_else_the_last_one(nama):
    for n in (1, 2, 10):
        nama.wav(f"sax_{n}.wav")
    nama.track("sax", version="2")
    nama.track("last", target="sax")
    _, project = nama.convert()
    assert Path(named(project, "sax").file).name == "sax_2.wav"
    assert Path(named(project, "last").file).name == "sax_10.wav"


def test_a_volume_after_a_compressor_stays_after_it(nama):
    nama.track("sax", [("eadb", 6), ("eal", 50)], vol=-3, wav="sax_1.wav")
    nama.track("oboe", [("efh", 200)], vol=-3, wav="oboe_1.wav")
    _, project = nama.convert()
    assert chain(named(project, "sax")) == [("gain", 0), ("gain", 6), ("clip", 50), ("pan", 50),
                                            ("gain", -3)]
    # (a filter does not mind: the track's own volume)
    assert chain(named(project, "oboe")) == [("gain", -3), ("highpass", 200), ("pan", 50)]


def test_a_muted_track_keeps_its_volume(nama):
    nama.track("sax", vol=-96, old_vol_level="-4", wav="sax_1.wav")
    nama.track("oboe", rw="OFF", wav="oboe_1.wav")
    _, project = nama.convert()
    assert named(project, "sax").mute and chain(named(project, "sax"))[0] == ("gain", -4)
    assert named(project, "oboe").mute


def test_values_outside_the_range_shown_are_kept(nama):
    nama.track("sax", vol=39, wav="sax_1.wav")
    assert chain(named(nama.convert()[1], "sax"))[0] == ("gain", 39)


def test_an_amplification_in_percent(nama):
    nama.track("sax", [("ea", 200)], wav="sax_1.wav")
    assert chain(named(nama.convert()[1], "sax")) == [("gain", 6.021), ("pan", 50)]


def test_buses_and_sends(nama):
    nama.track("sax", vol=-2, wav="sax_1.wav")
    nama.track("oboe", group="Winds", wav="oboe_1.wav")
    for name in ("Winds", "Reverb"):
        nama.bus(name)
        nama.track(name, vol=-1, source_type="bus", source_id=name, rw="MON")
    nama.track("sax_rv", vol=-6, group="Reverb", source_type="track", source_id="sax", rw="MON")
    converter, project = nama.convert()
    winds, reverb = named(project, "Winds"), named(project, "Reverb")
    assert winds.is_bus and named(project, "oboe").output_id == winds.track_id
    send = named(project, "sax").effects[-1]
    assert send.effect_id == "send" and send.parameters[0]._base_value == -6
    assert send.to_dict()["bus"] == reverb.track_id
    assert chain(reverb) == [("gain", -1), ("pan", 50)]
    assert "sax_rv" not in [t.name for t in project.tracks] and not converter.left_out


def test_a_track_playing_another_with_effects_is_a_bus(nama):
    nama.track("sax", wav="sax_1.wav")
    nama.track("dirt", [("eal", 20)], source_type="track", source_id="sax", rw="MON")
    _, project = nama.convert()
    dirt = named(project, "dirt")
    assert dirt.is_bus and chain(dirt) == [("clip", 20), ("gain", 0), ("pan", 50)]
    assert named(project, "sax").effects[-1].to_dict()["bus"] == dirt.track_id


def faded(nama, *fades, kind="ea", **fields):
    """A track with fades: (in or out, its mark, a length or a second mark,
    the relation)"""
    track = nama.track("sax", wav="sax_1.wav", **fields)
    fader = nama.effect(kind, 0)
    track["fader"], track["ops"] = fader, [fader] + track["ops"]
    for kind, mark, other, relation in fades:
        given = {"mark2": other, "duration": None} if isinstance(other, str) else \
            {"mark2": None, "duration": str(other)}
        nama.fades.append({"track": "sax", "type": kind, "mark1": mark, "relation": relation, **given})
    return track


def test_a_fade_at_each_end_is_mixlabs_own(nama):
    nama.marks = [("in", 1.0), ("out", 3.0)]
    faded(nama, ("in", "in", 0.5, "fade_from_mark"), ("out", "out", 0.25, "fade_to_mark"))
    _, project = nama.convert()
    fades = [e.to_dict() for e in named(project, "sax").effects if "fade" in e.effect_id]
    assert [(f["effect_id"], f["parameters"]) for f in fades] == [
        ("fade-in", [{"starts-at": 1.0}, {"length-ms": 500.0}, {"curve": 0.0}]),
        ("fade-out", [{"ends-at": 3.0}, {"length-ms": 250.0}, {"curve": 0.0}])]


@pytest.mark.parametrize("kind,effect_id,middle", [("ea", "amplitude", 0.5), ("eadb", "gain", -13.33)])
def test_a_dip_is_an_automation(nama, kind, effect_id, middle):
    nama.marks = [("a", 1.0), ("b", 1.5), ("c", 2.0), ("d", 2.5)]
    faded(nama, ("out", "a", "b", "fade_from_mark"), ("in", "c", "d", "fade_from_mark"), kind=kind)
    _, project = nama.convert()
    sax = named(project, "sax")
    fade = next(e for e in sax.effects if e.effect_id == effect_id and e.name == "Fades")
    full, none = (1, 0) if kind == "ea" else (0, -96)
    for seconds, level in ((0.5, full), (1.25, middle), (1.75, none), (3, full)):
        assert value_at(project, sax, fade, seconds) == pytest.approx(level, abs=0.05), seconds
    if kind == "ea":        # (at the marks there already: none added)
        assert [m.name for m in project.markers] == ["Start", "a", "b", "c", "d"]


@pytest.mark.parametrize("points", [
    [(0, 0), (1, 0), (2, 1), (3, 1)],                       # held, a ramp, held
    [(0, 0), (1, 1), (2, 0.2), (3, 0.6)],                   # ramps one after another
    [(1, 0), (1, 1), (2, 0.5), (2, 0), (3, 0.4)],           # jumps, and ramps between them
])
def test_an_envelope_plays_the_same(nama, points):
    track = nama.track("sax", wav="sax_1.wav")
    flat = [v for p in points for v in p]
    nama.effect("klg", 1, -20, 0, len(points), *flat, parent=track["vol"])
    _, project = nama.convert()
    sax = named(project, "sax")
    for seconds in np.arange(0.05, 3.5, 0.1):
        want = -20 + 20 * float(np.interp(seconds, [p[0] for p in points], [p[1] for p in points]))
        assert value_at(project, sax, sax.effects[0], seconds) == pytest.approx(want, abs=0.1), seconds


def test_ecasound_controllers():
    assert controller_points("kl", [1, 0, 10, 2]) == [(0, 0), (2, 10)]
    assert controller_points("kl2", [1, 0, 10, 2, 3]) == [(2, 0), (5, 10)]
    assert controller_points("kos", [1, 0, 10, 2, 0]) is None


def test_the_oscillators_of_ecasound():
    assert controller_wave("kos", [1, 0, 10, 2, 0.5], {})[:5] == (0, 10, 2, 90, 0)
    # (its triangle starts at the bottom, MixLab's in the middle)
    triangle = [0.0, 0.0, 0.5, 1.0]
    assert controller_wave("kf", [1, 0, 10, 2, 1, 0], {0: triangle})[:5] == (0, 10, 2, 270, 1)
    assert controller_wave("kog", [1, 0, 10, 2, 1, 1, *triangle], {})[:5] == (0, 10, 2, 270, 1)
    assert controller_wave("kf", [1, 0, 10, 2, 1, 1], {1: [0.0, 1.0]})[:5] == (0, 10, 2, 180, 2)
    # (values held: a square; and one that is none of MixLab's)
    assert controller_wave("kf", [1, 0, 10, 2, 0, 0], {0: triangle})[:5] == (0, 10, 2, 180, 4)
    bounces = [0.5, 0.5, 0.2, 0.1, 0.3, 0.7, 0.4, 0.1, 0.5, 0.9, 0.6, 0.05, 0.8, 0.9]
    assert controller_wave("kf", [1, 0, 10, 2, 1, 2], {2: bounces}) is None
    assert controller_wave("kf", [1, 0, 10, 2, 1, 7], {}) is None


def test_a_region_shifted(nama):
    nama.marks = [("a", 1.0), ("b", 2.5)]
    nama.track("sax", region_start="a", region_end="b", playat="5.0", wav="sax_1.wav")
    _, project = nama.convert()
    sax = named(project, "sax")
    assert sax.offset == 4.0
    fades = {e.effect_id: e.parameters[0]._base_value for e in sax.effects if "fade" in e.effect_id}
    assert fades == {"fade-in": 5.0, "fade-out": 6.5}


def test_a_sequence_is_a_track_made_of_pieces(nama):
    nama.marks = [("a", 1.0), ("b", 2.0)]
    nama.wav("talk_1.wav")
    nama.bus("best", items=["best-1", "best-2-spacer", "best-3"])
    nama.track("best", source_type="bus", source_id="best", rw="MON")
    for name in ("best-1", "best-3"):
        nama.track(name, target="talk", group="best", version="1", region_start="a",
                   region_end="b", **{"class": "Audio::Nama::Clip"})
    nama.track("best-2-spacer", group="best", rw="OFF", duration="0.5",
               **{"class": "Audio::Nama::Spacer"})
    _, project = nama.convert()
    best = named(project, "best")
    assert best.pieced
    pieces = [t for t in project.tracks if t.output_id == best.track_id]
    assert [p.offset for p in pieces] == [-1.0, 0.5]
    assert [next(e for e in p.effects if e.effect_id == "fade-out").parameters[0]._base_value
            for p in pieces] == [1.0, 2.5]


@pytest.mark.parametrize("wetness,shape", [(100, 0), (30, 1)])
def test_an_insert_with_effects(nama, wetness, shape):
    nama.track("sax", wav="sax_1.wav")
    for part, level in (("wet", wetness), ("dry", 100 - wetness)):
        track = nama.track(f"sax-1-{part}", group="Insert", **{"class": "Audio::Nama::SlaveTrack"})
        vol = nama.effect("ea", level)
        track.update(vol=None, pan=None, ops=[vol])
        if part == "wet":
            track["ops"].insert(0, nama.effect("eal", 20))
    nama.inserts = [{"track": "sax", "n": "1", "wetness": str(wetness),
                     "class": "Audio::Nama::PostFaderInsert"}]
    converter, project = nama.convert()
    assert not converter.left_out
    sax = named(project, "sax")
    if wetness == 100:
        assert chain(sax) == [("gain", 0), ("pan", 50), ("clip", 20)]
        return
    wet = named(project, "sax wet")
    assert chain(sax) == [("gain", 0), ("pan", 50), ("send", 0), ("gain", -3.098)]
    assert chain(wet)[:2] == [("clip", 20), ("gain", -10.458)]


def test_a_bus_of_pieces_and_a_bus_of_tracks(nama):
    nama.marks = [("a", 1.0), ("b", 2.0)]
    for bus in ("voice", "drums"):
        nama.bus(bus)
        nama.track(bus, source_type="bus", source_id=bus, rw="MON")
    nama.track("v1", group="voice", region_start="0.0", region_end="a", wav="v1_1.wav")
    nama.track("v2", group="voice", region_start="a", region_end="b", playat="a", wav="v2_1.wav")
    nama.track("kick", group="drums", wav="kick_1.wav")
    nama.track("snare", group="drums", wav="snare_1.wav")
    _, project = nama.convert()
    assert named(project, "voice").pieced and not named(project, "drums").pieced


def test_what_ecasound_is_told_of_a_file(nama):
    nama.track("sax", modifiers="playat,2 select,1,1.5 reverse", wav="sax_1.wav")
    converter, project = nama.convert()
    sax = named(project, "sax")
    assert sax.offset == 1.0 and converter.left_out == ["sax: its modifier reverse"]
    assert {e.effect_id: e.parameters[0]._base_value for e in sax.effects if "fade" in e.effect_id} \
        == {"fade-in": 2.0, "fade-out": 3.5}


def test_namas_own_delay_compensation_is_not_brought(nama):
    track = nama.track("sax", [("el:delay_n", 2, 0.1, 0)], wav="sax_1.wav")
    track["latency_op"] = track["ops"][0]
    converter, project = nama.convert()
    assert chain(named(project, "sax")) == [("gain", 0), ("pan", 50)] and not converter.notes[1:]


def test_a_preset_made_of_itself(nama, tmp_path):
    (tmp_path / "presets").write_text("loop = -pn:loop\n")
    nama.track("sax", [("pn:loop",)], wav="sax_1.wav")
    converter, _ = nama.convert(presets=(str(tmp_path / "presets"),))
    assert converter.left_out == ["sax: the effect pn:loop"]


def test_a_cached_bus_plays_its_cached_mix(nama):
    nama.bus("Winds")
    nama.track("Winds", source_type="bus", source_id="Winds", wav="Winds_1.wav")
    nama.track("oboe", group="Winds", wav="oboe_1.wav")
    converter, project = nama.convert()
    assert Path(named(project, "Winds").file).name == "Winds_1.wav"
    assert [t.name for t in project.tracks] == ["Winds"] and "oboe" in converter.left_out[0]


def test_ladspa_values_by_position_with_meters(nama, monkeypatch):
    monkeypatch.setattr(nama_import, "ladspa_plugin", lambda label: (
        "squash", "Squash", [("Level", False), ("Ratio", True), ("Meter", False), ("Gain", True)]))
    track = nama.track("sax", [("el:squash", 9, 4, 8, 12)], wav="sax_1.wav")
    nama.effect("klg", 4, 0, 10, 2, 0, 0, 1, 1, parent=track["ops"][0])
    converter, project = nama.convert()
    squash = named(project, "sax").effects[1]
    assert squash.effect_id == "ladspa:squash" and squash.name == "Squash"
    assert [(p.name, p._base_value) for p in squash.engine_parameters] == [("Ratio", 4), ("Gain", 0)]
    assert len(squash.engine_parameters[1].automations) == 1


def test_a_preset_is_the_effects_it_is_made_of(nama, tmp_path):
    (tmp_path / "presets").write_text("# mine\nwarm = -efl:%1 -eadb:-2\nwide = -a:1 | -a:2\n")
    nama.track("sax", [("pn:warm", 4000), ("pn:wide",)], wav="sax_1.wav")
    converter, project = nama.convert(presets=(str(tmp_path / "presets"),))
    assert ("lowpass", 4000) in chain(named(project, "sax"))
    assert ("gain", -2) in chain(named(project, "sax"))
    assert converter.left_out == ["sax: the effect pn:wide"]


def rendered(project, seconds=4.0):
    """The mix MixLab makes of it"""
    from mixlab.engine import MixEngineController
    controller = MixEngineController(output="none", input="none")
    controller.load_project(project)
    out = project.filepath.parent / "mix.flac"
    controller.render_to_file(str(out))
    return sf.read(out, always_2d=True)[0]


def test_a_tremolo(nama):
    track = nama.track("sax", vol=-3, wav="sax_1.wav")
    sf.write(nama.dir / ".wav" / "sax_1.wav", np.full(SR * 4, 0.25), SR, subtype="PCM_24")
    nama.effect("kos", 1, -9, -1, 3, 0.25, parent=track["vol"])
    converter, project = nama.convert()
    assert not converter.left_out
    slow = named(project, "sax Volume/Gain oscillator")
    assert slow.output_nowhere and [e.effect_id for e in slow.effects[:2]] == \
        ["oscillator", "envelope-send"]
    t = np.arange(SR * 4) / SR
    wanted = -5 + 4 * np.sin(2 * np.pi * 3 * t + 0.25 * np.pi) + 20 * np.log10(0.25)
    assert np.abs(20 * np.log10(rendered(project)[:, 0]) - wanted).max() < 0.02


def test_a_wave_on_the_second_of_two_effects(nama):
    track = nama.track("sax", [("eadb", -1), ("eal", 80), ("eadb", -2), ("ea", 50)], wav="sax_1.wav")
    nama.effect("kos", 1, -4, 0, 2, 0, parent=track["ops"][2])
    nama.effect("kos", 1, 0, 150, 2, 0, parent=track["ops"][3])
    converter, project = nama.convert()
    sax = named(project, "sax")
    moved = [e.moves for t in project.tracks for e in t.effects if e.effect_id == "envelope-send"]
    assert [(m[0].effect_id, m[1]._base_value) for m in moved] == [("gain", -2), ("amplitude", 0.5)]
    assert all(m[0] in sax.effects for m in moved) and not converter.left_out


def test_presets_with_an_oscillator(nama, tmp_path):
    (tmp_path / "presets").write_text(
        "sweep = -epp:0 -kos:1,0,100,%1,5 -pd:Sweeping\nwah = -efl:0 -kf:1,500,5500,%1,1,0\n"
        "twice = -efl:0 -kos:1,1,2,1,0 -kx -kos:4,1,2,1,0\n")
    nama.track("sax", [("pn:sweep", 0.5), ("pn:wah", 1), ("pn:twice",)], wav="sax_1.wav")
    converter, project = nama.convert(presets=(str(tmp_path / "presets"),))
    assert converter.left_out == ["sax: the effect pn:twice"]
    sends = [(t, e) for t in project.tracks for e in t.effects if e.effect_id == "envelope-send"]
    assert [e.get_parameter("depth")._base_value for _, e in sends] == \
        [50, pytest.approx(np.log2(11) / 2, abs=1e-4)]
    assert [t.effects[0].get_parameter("phase")._base_value for t, _ in sends] == [180, 270]
    assert any("by octaves" in n for n in converter.notes)


def test_what_is_left_out_is_named(nama):
    nama.track("sax", [("etp", 1, 2, 3, 4)], send_type="soundcard", send_id="3", wav="sax_1.wav")
    nama.track("keys", **{"class": "Audio::Nama::MidiTrack"})
    nama.inserts = [{"track": "sax", "send_id": "5", "wetness": "80"}]
    nama.aux = {"project": {"track_comments": {"sax": "too loud"}}, "mode": {"mastering": 1}}
    converter, _ = nama.convert()
    told = "\n".join(converter.left_out)
    for words in ("sax: the effect etp (1, 2, 3, 4)", "send to soundcard 3", "keys: a MIDI track",
                  "sax: its insert", "sax: its comment: too loud", "mastering"):
        assert words in told


def test_not_a_nama_project(tmp_path):
    with pytest.raises(NamaError, match="Not a Nama project"):
        Converter(tmp_path)
    (tmp_path / "State.yml").write_text("---\n")
    with pytest.raises(NamaError, match="old Nama"):
        Converter(tmp_path)


def test_the_command_never_writes_over_a_file(nama, tmp_path):
    nama.track("sax", wav="sax_1.wav")
    nama.convert()
    before = sorted(p.name for p in nama.dir.rglob("*"))
    out = tmp_path / "made.mixlab"
    command = [sys.executable, str(ROOT / "tools" / "nama2mixlab"), str(nama.dir), "-o", str(out)]
    first = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert first.returncode == 0 and "1 tracks" in first.stdout, first.stderr
    again = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert again.returncode == 1 and "--force" in again.stderr
    assert sorted(p.name for p in nama.dir.rglob("*")) == before       # (only read)


def test_an_oscillator_that_stands_still(nama):
    """Without a frequency, or below 0: a sine stays at its highest, a drawn
    one where it begins (as ecasound)"""
    nama.track("sax", [("eadb", 0), ("eadb", 0)], wav="sax_1.wav")
    ops = nama.tracks[-1]["ops"]
    nama.effect("kos", 1, -9, -1, -2, 0, parent=ops[0])
    nama.effect("kog", 1, -12, -2, 0, 1, 1, 0, 0, 0.5, 1, parent=ops[1])
    converter, project = nama.convert()
    values = [e.parameters[0]._base_value for e in project.tracks[0].effects if e.effect_id == "gain"]
    assert values[:2] == [-1, -12] and len(project.tracks) == 1, converter.left_out
