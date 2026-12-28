# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""mixlab2nama: a Nama project from a MixLab one, and back"""

import json

import numpy as np
import pytest
import soundfile
import yaml

from mixlab import nama_export, nama_import
from mixlab.nama_export import AUTOTALENT_DELAY, FAT1, Exporter
from mixlab.project import Project

RATE = 48000


def fx(kind, enabled=True, bus=None, name=None, **values):
    data = {"effect_id": kind, "name": name or kind, "enabled": enabled,
            "parameters": [{k.replace("_", "-"): v} for k, v in values.items()]}
    if bus is not None:
        data["bus"] = bus
    return data


def gain(db=0.0):
    return fx("gain", name="Volume/Gain", gain_db=db)


def pan(right=50.0):
    return {"effect_id": "pan", "name": "Pan", "enabled": True, "parameters": [{"right-%": right}]}


def fade(kind, at, ms, curve=0.0):
    return fx(kind, **{"starts_at" if kind == "fade-in" else "ends_at": at}, length_ms=ms, curve=curve)


class Song:
    def __init__(self, directory):
        self.dir, self.tracks, self.markers = directory, [], []
        self.master = [gain(), pan()]

    def track(self, name, *effects, seconds=4.0, file=None, channels=1, **fields):
        number = len(self.tracks) + 1
        data = {"track_id": number, "description": name, "effects": list(effects) or [gain(), pan()]}
        if not fields.get("bus"):
            data["file"] = file or f"{name}.flac"
            if not (self.dir / data["file"]).exists():
                soundfile.write(self.dir / data["file"],
                                np.zeros((int(seconds * RATE), channels)), RATE, subtype="PCM_16")
        data.update(fields)
        self.tracks.append(data)
        return number

    def save(self):
        path = self.dir / "song.mixlab"
        path.write_text(yaml.safe_dump({
            "format": "mixlab-project", "project": {"name": "song", "sample_rate": RATE},
            "tracks": [{"track_id": 0, "description": "Master", "effects": self.master}] + self.tracks,
            "markers": self.markers or [{"number": 0, "name": "Start", "time": 0.0, "automations": []}]}))
        return path

    def export(self):
        exporter = Exporter(Project.load(self.save()))
        state, aux, side = exporter.export()
        self.exporter, self.aux, self.side = exporter, aux, side
        self.by_name = {t["name"]: t for t in state["tracks_data"]}
        self.fx = {e["id"]: e for e in state["effects_data"]}
        return state

    def ops(self, name):
        return [(self.fx[i]["type"], *(round(float(v), 3) for v in self.fx[i]["params"]))
                for i in self.by_name[name]["ops"]]


@pytest.fixture
def song(tmp_path):
    return Song(tmp_path)


def test_names_nama_takes():
    taken = set()
    assert [nama_export.nama_name(n, taken) for n in
            ("Vocal Lead", "vocal lead", "2nd guitar", "Main", "Été", "***")] == \
        ["vocal_lead", "vocal_lead_2", "t_2nd_guitar", "main_2", "t", "track"]


def test_identities_are_namas():
    assert [Exporter._identity(n) for n in (0, 25, 26, 701, 702)] == ["A", "Z", "AA", "ZZ", "AAA"]


def test_volume_and_pan_become_namas(song):
    song.track("Sax", gain(-3), pan(30))
    song.track("Bass", gain(-6), pan(40), fx("highpass", cutoff_hz=80.0))
    song.export()
    assert song.ops("sax") == [("epp", 30), ("eadb", -3)]
    # (a filter does not mind either; what is not linear does)
    assert ("eadb", -6) in song.ops("bass") and song.by_name["bass"]["rw"] == "PLAY"


def test_a_volume_before_a_clip_stays_there(song):
    song.track("Sax", gain(-3), pan(), {"effect_id": "clip", "name": "Clip", "enabled": False,
                                        "parameters": [{"level-%": 80.0}]})
    song.export()
    ops = song.ops("sax")
    assert [o[0] for o in ops] == ["eadb", "epp", "eal", "epp", "eadb"] and ops[-1] == ("eadb", 0)
    sax = song.by_name["sax"]
    assert song.fx[sax["ops"][2]]["bypassed"] == 1 and sax["vol"] == sax["ops"][-1]


def test_fades_and_offsets(song):
    song.track("Sax", gain(), pan(), fade("fade-in", 2.0, 500), fade("fade-out", 4.0, 250), offset=1.0)
    state = song.export()
    sax = song.by_name["sax"]
    assert (sax["playat"], sax["region_start"], sax["region_end"]) == ("2.000000", "1.000000",
                                                                      "3.000000")
    # (not Nama's own fades: see _fades)
    assert not state["fade_data"] and [m["name"] for m in state["marks_data"]] == ["start"]
    controller = song.fx[song.fx[sax["ops"][0]]["owns"][0]]
    assert nama_import.controller_points("klg", [float(v) for v in controller["params"]]) == \
        [(2.0, 0), (2.5, 100), (3.75, 100), (4.0, 0)]


def test_what_goes_through_a_bus_is_read_ahead(song):
    bus = song.track("Drums", bus=True)
    song.track("Kick", output=bus, offset=1.0)
    song.track("Sax")
    song.export()
    late = 1024 / RATE
    kick = song.by_name["kick"]
    assert kick["group"] == "drums" and float(kick["playat"]) == pytest.approx(1 - late, abs=1e-5)
    assert song.side["delays"]["kick"] == pytest.approx(late, abs=1e-5)
    assert "playat" not in song.by_name["sax"]


def test_automations_become_controllers(song):
    song.track("Sax")
    song.markers = [{"number": 0, "name": "Start", "time": 0.0, "automations": []},
                    {"number": 1, "name": "Solo", "time": 2.0, "automations": [
                        {"track_id": 1, "type": "step", "ramp_period": 0.5, "effects": [
                            {"effect_id": "gain", "params": {"gain-db": -6.0}}]}]}]
    song.export()
    sax = song.by_name["sax"]
    controller = song.fx[song.fx[sax["vol"]]["owns"][0]]
    assert controller["type"] == "klg" and controller["parent"] == sax["vol"]
    points = nama_import.controller_points("klg", [float(v) for v in controller["params"]])
    assert points[0][1] == 0 and points[-1][1] == -6
    assert all(1.0 < t < 3.0 for t, _ in points[1:-1])


def test_what_nama_has_no_equivalent_of(song):
    song.track("Sax", gain(), pan(), fx("lv2:http://example.org/nothing"),
               fx("envelope-send", name="Ducking"), fx("oscillator", name="Hum"))
    song.export()
    assert song.exporter.left_out == [
        "Sax: the effect lv2:http://example.org/nothing (lv2:http://example.org/nothing)",
        "Sax: the effect Hum (oscillator)"]


# -- envelope sends ----------------------------------------------------------

def moves(to, param="gain-db", kind="gain", **values):
    """An envelope send that moves a parameter of a track"""
    data = fx("envelope-send", name="Ducking", **values)
    data["target"] = {"track_id": to, "effect_id": kind, "param": param}
    return data


def voice(song, name="voice.flac"):
    """A voice: words of half a second at 1 s, 1.7 s and 3 s"""
    x = np.zeros(4 * RATE)
    for at in (1.0, 1.7, 3.0):
        k = round(at * RATE)
        x[k:k + RATE // 2] = 0.3 * np.sin(2 * np.pi * 300 * np.arange(RATE // 2) / RATE)
    soundfile.write(song.dir / name, x, RATE, subtype="PCM_24")
    return name


def played(song, name, steady=0.25):
    """What MixLab does to a track that plays a constant sound: its level at
    every frame (dB), from an export of it alone"""
    from mixlab.engine import MixEngineController
    project = Project.load(song.dir / "song.mixlab")
    next(t for t in project.tracks if t.name == name).output_stem = "it"
    controller = MixEngineController(output="none", input="none")
    controller.load_project(project)
    controller.render_to_file(str(song.dir / "out.flac"))
    return 20 * np.log10(np.abs(soundfile.read(song.dir / "it.flac", always_2d=True)[0][:, 0]) / steady)


def written(song, name):
    """What the volumes of the Nama track do, added up, at every frame"""
    times, total = np.arange(4 * RATE) / RATE, np.zeros(4 * RATE)
    for i in song.by_name[name]["ops"]:
        op = song.fx[i]
        if op["type"] != "eadb":
            continue
        own = [nama_import.controller_points("klg", [float(v) for v in song.fx[c]["params"]])
               for c in op["owns"]]
        assert all(len(p) <= nama_export.POINTS_EACH + 1 for p in own)
        total += np.interp(times, *zip(*own[0])) if own else float(op["params"][0])
    return times, total


def music(song, *effects, **fields):
    soundfile.write(song.dir / "music.flac", np.full(4 * RATE, 0.25), RATE, subtype="PCM_24")
    return song.track("Music", *(effects or [gain(), pan()]), file="music.flac", **fields)


@pytest.mark.parametrize("ahead", [0.0, 100.0, -50.0])
def test_ducking_becomes_automation(song, ahead):
    to = music(song, gain(-3), pan())
    song.track("Voice", gain(), pan(), moves(to, depth=-6.0, ahead_ms=ahead),
               file=voice(song))
    song.export()
    times, total = written(song, "music")
    real = played(song, "Music")
    assert real.min() < -8.9 and real.max() > -3.1
    # (a point at most 2 ms off, on a slope of 6 dB in 20 ms)
    assert np.abs(total - real).max() < 0.7 and np.abs(total - real).mean() < 0.04
    assert not song.exporter.left_out
    assert song.exporter.notes[-1:] == ["Voice: what Ducking moves is automated instead: it no longer "
                                   "follows the sound"]


def test_ducking_adds_to_the_automation_there_is(song):
    to = music(song)
    song.track("Voice", gain(), pan(), moves(to, depth=-6.0), file=voice(song))
    song.markers = [{"number": 0, "name": "Start", "time": 0.0, "automations": []},
                    {"number": 1, "name": "Up", "time": 2.0, "automations": [
                        {"track_id": to, "type": "envelope", "effects": [
                            {"effect_id": "gain", "params": {"gain-db": 6.0}}]}]}]
    song.export()
    _, total = written(song, "music")
    assert np.abs(total - played(song, "Music")).mean() < 0.05


def test_a_long_movement_is_shared_among_volumes(song):
    # (a triangle at 8 Hz)
    to = music(song)
    song.track("Slow", fx("oscillator", wave=1.0, freq=8.0), moves(to, depth=4.0, follows=1.0),
               gain(), pan(), bus=True, output="nowhere")
    song.export()
    assert sum(o[0] == "eadb" for o in song.ops("music")) >= 2
    _, total = written(song, "music")
    assert np.abs(total - played(song, "Music")).max() < 0.4
    # (not heard: not there)
    assert "slow" not in song.by_name and not song.exporter.left_out


def test_a_slow_sine_stays_one(song):
    to = music(song, gain(-2), pan())
    song.track("Slow", fx("oscillator", freq=5.0, phase=90.0), moves(to, depth=3.0, follows=1.0),
               gain(), pan(), bus=True, output="nowhere")
    song.export()
    volume = song.fx[song.by_name["music"]["vol"]]
    controller = song.fx[volume["owns"][0]]
    assert controller["type"] == "kos" and len(volume["owns"]) == 1
    assert [round(float(v), 4) for v in controller["params"]] == [1, -5, 1, 5, 0.5]
    times = np.arange(4 * RATE) / RATE
    low, high, freq, phase = (float(v) for v in controller["params"][1:])
    total = low + (high - low) * (np.sin(2 * np.pi * freq * times + np.pi * phase) + 1) / 2
    assert np.abs(total - played(song, "Music")).max() < 0.02


def test_a_slow_sine_there_and_back(song, tmp_path):
    bus = song.track("Drums", bus=True)
    to = music(song, gain(-2), pan(), output=bus)
    song.track("Slow", fx("oscillator", freq=5.0, phase=90.0), moves(to, depth=3.0, follows=1.0),
               gain(), pan(), bus=True, output="nowhere")
    state = song.export()
    nama = tmp_path / "nama"
    (nama / ".wav").mkdir(parents=True)
    soundfile.write(nama / ".wav" / "music_1.wav", np.full(4 * RATE, 0.25), RATE, subtype="PCM_24")
    for name, data in (("State.json", state), ("Aux.json", song.aux), ("mixlab.json", song.side)):
        (nama / name).write_text(json.dumps(data))
    back = Project.from_data(nama_import.Converter(nama).convert(), tmp_path / "back.mixlab")
    slow = next(t for t in back.tracks if t.output_nowhere)
    assert {p.name: p._base_value for p in slow.effects[0].parameters if p.name in ("freq", "phase")} \
        == {"freq": 5, "phase": pytest.approx(90, abs=0.01)}
    assert slow.effects[1].get_parameter("depth")._base_value == 3
    moved, param = slow.effects[1].moves
    assert param._base_value == -2 and back.track_of(moved).name == "Music"


def test_what_is_moved_too_fast_is_told(song):
    to = music(song)
    song.track("Tone", fx("oscillator", wave=1.0, freq=200.0), moves(to, depth=3.0, follows=1.0),
               gain(), pan(), bus=True, output="nowhere")
    song.export()
    assert song.exporter.left_out == [
        "Music: Volume/Gain gain-db: it is moved too fast for ecasound"]
    assert not song.fx[song.by_name["music"]["vol"]]["owns"]


@pytest.mark.parametrize("wave, freq", [(0, 47), (0, 440), (0, 500), (0, 1000), (1, 499), (1, 500),
                                        (4, 1000)])
def test_no_oscillator_too_fast_is_forgotten(song, wave, freq):
    """Even one that is the same each time it is looked at"""
    to = music(song)
    song.track("Tone", fx("oscillator", wave=float(wave), freq=float(freq)),
               moves(to, depth=3.0, follows=1.0), gain(), pan(), bus=True, output="nowhere")
    song.export()
    assert song.exporter.left_out == [
        "Music: Volume/Gain gain-db: it is moved too fast for ecasound"]
    assert not song.fx[song.by_name["music"]["vol"]]["owns"]


def test_a_filter_moved_slowly_stays_moved(song):
    """3 Hz: too many lines when they are to be very close"""
    to = music(song, gain(), pan(), fx("lowpass", **{"cutoff_freq": 1000.0}))
    song.track("Slow", fx("oscillator", freq=3.0), moves(to, "cutoff-freq", "lowpass", depth=1.0,
                                                         follows=1.0),
               gain(), pan(), bus=True, output="nowhere")
    song.export()
    assert not song.exporter.left_out
    owns = [song.fx[i]["owns"] for i in song.by_name["music"]["ops"] if song.fx[i]["type"] == "efl"]
    points = nama_import.controller_points("klg", [float(v) for v in song.fx[owns[0][0]]["params"]])
    assert max(v for _, v in points) == pytest.approx(2000, rel=0.05)


def test_ducking_stays_in_time(song):
    """At 44.1 kHz, 2 ms are not a whole number of frames"""
    rate, seconds = 44100, 40
    soundfile.write(song.dir / "music.flac", np.full(seconds * rate, 0.25), rate, subtype="PCM_24")
    x = np.zeros(seconds * rate)
    x[38 * rate:39 * rate] = 0.3 * np.sin(2 * np.pi * 300 * np.arange(rate) / rate)
    soundfile.write(song.dir / "voice.flac", x, rate, subtype="PCM_24")
    to = song.track("Music", gain(), pan(), file="music.flac")
    song.track("Voice", gain(), pan(), moves(to, depth=-6.0), file="voice.flac")
    song.export()
    volume = song.fx[song.by_name["music"]["vol"]]
    points = nama_import.controller_points("klg", [float(v) for v in
                                                   song.fx[volume["owns"][0]]["params"]])
    assert next(t for t, v in points if v < -1) == pytest.approx(38.0, abs=0.03)


def test_what_ducks_is_ducked_itself(song):
    """The voice lowers the guitar, whose sound then lowers the music less"""
    to = music(song)
    soundfile.write(song.dir / "guitar.flac", np.full(4 * RATE, 0.02), RATE, subtype="PCM_24")
    short = dict(hold_ms=0.0, release_ms=50.0)
    guitar = song.track("Guitar", gain(), pan(),
                        moves(to, depth=-9.0, low_db=-40.0, high_db=-34.0, **short), file="guitar.flac")
    song.track("Voice", gain(), pan(), moves(guitar, depth=-12.0, **short), file=voice(song))
    song.export()
    _, total = written(song, "music")
    real = played(song, "Music")
    assert real.max() > -0.1 and real.min() < -8.9
    assert np.abs(total - real).mean() < 0.05


def test_a_tremolo_of_a_depth_that_moves(song):
    to = music(song)
    slow = song.track("Slow", fx("oscillator", freq=2.0), moves(to, depth=3.0, follows=1.0),
                      gain(), pan(), bus=True, output="nowhere")
    song.track("Slower", fx("oscillator", freq=0.5), moves(slow, "depth", "envelope-send",
                                                           depth=2.0, follows=1.0),
               gain(), pan(), bus=True, output="nowhere")
    song.export()
    _, total = written(song, "music")
    real = played(song, "Music")
    assert real.max() > 4.5 and np.abs(total - real).mean() < 0.1, song.exporter.left_out


def test_no_room_to_measure_is_said(song, monkeypatch, capsys):
    from mixlab.engine import MixEngineController
    to = music(song)
    song.track("Voice", gain(), pan(), moves(to, depth=-6.0), file=voice(song))
    song.export()

    def full(*args, **kwargs):
        raise RuntimeError("FLAC encoding failed (disk full?)")
    monkeypatch.setattr(MixEngineController, "render_to_file", full)
    assert nama_export.main([str(song.dir / "song.mixlab"), str(song.dir / "nama")]) == 1
    assert "TMPDIR" in capsys.readouterr().err


def test_a_muted_voice_moves_nothing(song):
    to = music(song)
    song.track("Voice", gain(), pan(), moves(to, depth=-6.0), file=voice(song), mute=True)
    song.export()
    assert not song.fx[song.by_name["music"]["vol"]]["owns"]
    assert not any("Ducking" in n for n in song.exporter.notes + song.exporter.left_out)


def test_a_filter_moves_by_octaves(song):
    to = music(song, gain(), pan(), fx("lowpass", **{"cutoff_freq": 1000.0}))
    song.track("Voice", gain(), pan(), moves(to, "cutoff-freq", "lowpass", depth=-1.0),
               file=voice(song))
    song.export()
    filters = [song.fx[i] for i in song.by_name["music"]["ops"] if song.fx[i]["type"] == "efl"]
    points = nama_import.controller_points("klg", [float(v) for v in
                                                   song.fx[filters[0]["owns"][0]]["params"]])
    assert min(v for _, v in points) == pytest.approx(500, abs=10)
    assert max(v for _, v in points) == pytest.approx(1000, abs=10)


def test_one_file_on_two_tracks(song):
    song.track("Sax", file="take.flac")
    song.track("Sax high", file="take.flac", offset=1.0)
    song.export()
    assert len(song.exporter.wavs) == 1
    assert song.by_name["sax"]["target"] == song.by_name["sax_high"]["target"] == "take"


def test_there_and_back(song, tmp_path, capsys):
    voice = song.track("Vocal Lead", gain(-2), pan(), bus=True, pieced=True)
    room = song.track("Room", gain(-4), pan(), bus=True)
    song.track("Verse 1", gain(-1), pan(), fade("fade-out", 2.0, 100), output=voice)
    song.track("Verse 2", gain(-5), pan(), fade("fade-in", 1.9, 100), output=voice)
    song.track("Sax", gain(-3), pan(30), fx("send", bus=room, name="Send to Room", level_db=-9.0),
               offset=0.5)
    song.track("Quiet", mute=True)
    before = Project.load(song.save())
    target, back = tmp_path / "nama", tmp_path / "back.mixlab"
    assert nama_export.main([str(tmp_path / "song.mixlab"), str(target)]) == 0
    assert nama_export.main([str(tmp_path / "song.mixlab"), str(target)]) == 1     # (it is there)
    assert soundfile.info(target / ".wav" / "sax_1.wav").format == "WAV"
    assert nama_import.main([str(target), "-o", str(back)]) == 0
    after = Project.load(back)

    def known(project):
        # (fades and pans come in either order: the sound is the same)
        names = {t.track_id: t.name for t in project.all_tracks()}
        return {t.name: (t.is_bus, bool(t.mute), round(t.offset or 0, 5), names.get(t.output_id),
                         bool(t.is_bus and t.pieced),
                         sorted((e.effect_id, [round(float(p._base_value), 3) for p in e.parameters])
                          for e in t.effects)) for t in project.tracks}
    assert known(after) == known(before)
    assert [m.name for m in after.markers] == ["Start"]
    capsys.readouterr()


def test_the_state_is_json_with_a_newline(song, tmp_path):
    song.track("Sax")
    nama_export.main([str(song.save()), str(tmp_path / "nama")])
    for name in ("State.json", "Aux.json", "mixlab.json"):
        text = (tmp_path / "nama" / name).read_text()
        assert text.endswith("\n") and json.loads(text)


def test_fat1_becomes_autotalent(song):
    project = Project.load(song.save())
    exporter = Exporter(project)

    class Tuner:
        name, enabled, on_parameter = "Tuner", True, None
    op = exporter._autotalent(nama_export.Chain("sax", "Sax"), Tuner,
                              {"C": 0.0, "Correction": 0.4}, {}, True)
    assert FAT1.endswith("fat1") and op.kind == "el:autotalent" and len(op.values) == 30
    assert op.values[3 + 3] == -1.05 and op.values[3] == 1.05 and op.values[15] == 0.4
    assert op.delay == AUTOTALENT_DELAY
