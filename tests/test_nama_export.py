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
    song.track("Sax", gain(), pan(), fx("lv2:http://example.org/nothing"))
    song.export()
    assert song.exporter.left_out == [
        "Sax: the effect lv2:http://example.org/nothing (lv2:http://example.org/nothing)"]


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
