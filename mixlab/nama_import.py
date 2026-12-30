# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Make a MixLab project from a Nama project.

    nama2mixlab [options] PROJECT            (MixLab installed)
    tools/nama2mixlab [options] PROJECT      (in the source tree)

PROJECT is the Nama project's directory, such as ~/nama/my_song.  It is
only read.  The MixLab project plays the same audio files, where they are.

What has no equivalent in MixLab is left out, and listed at the end.
"""

# How it works: Nama saves its whole state in State.json: lists of tracks,
# buses, effects, marks and fades, whose fields are described in Nama's
# sources (track_fields, effect_fields).  The tracks' files are found by
# name, as Nama does: NAME_VERSION.wav in the project's .wav directory.
# A chain's effects are ecasound's chain operators ("eadb", "el:sc4") with
# their values by position; an effect with a parent is a controller, which
# moves a parameter of its parent.  The result is built as the data of a
# project file (docs/technical/PROJECT_FORMAT.md), which MixLab's own
# Project then loads and saves.

import argparse
import ctypes
import json
import math
import os
import re
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Tuple, Union

from .effects import effect_info
from .fades import FADE_IDS

# Nama's own buses: nothing of the mix is in them
SYSTEM_GROUPS = {"Null", "Mixdown", "Mastering", "Insert", "Cooked", "Temp", "Midi"}

# Effects after which a volume can go or before which it can: the result
# is the same
LINEAR = {"gain", "pan", "amplitude", "lowpass", "highpass", "send"}

# Times closer than this (seconds) are the same
SAME_TIME = 0.0005
# How much later a ramp starts when its parameter also jumps at its start
AFTER_JUMP = 0.001

# The controllers that are oscillators (sine, drawn, drawn in a file)
OSCILLATORS = {"kos", "kog", "kf"}
DRAWN_FILES = ("~/.ecasound/generic_oscillators", "/usr/local/share/ecasound/generic_oscillators",
               "/usr/share/ecasound/generic_oscillators")
# A new envelope send's High, and so the level of the oscillator it follows
WAVE_DB = -30.0

PRESET_FILES = ("~/.ecasound/effect_presets", "/usr/local/share/ecasound/effect_presets",
                "/usr/share/ecasound/effect_presets")

# What mixlab2nama keeps in the Nama project it makes: how far ahead each
# track is read to make up for Nama's delays, and the names MixLab had
SIDE_FILE = "mixlab.json"

Points = List[Tuple[float, float]]


class Wave(NamedTuple):
    """A value that an oscillator moves, between two others"""
    low: float
    high: float
    freq: float
    phase: float = 0.0          # (degrees)
    shape: int = 0              # (as the Oscillator effect's: a sine)
    first: float = 0.0          # where it stays without a frequency

    def scaled(self, by: float) -> "Wave":
        return self._replace(low=self.low * by, high=self.high * by, first=self.first * by)

    def later(self, seconds: float) -> "Wave":
        return self._replace(phase=(self.phase - 360 * self.freq * seconds) % 360)


Moves = Dict[int, Union[Points, Wave]]


class NamaError(Exception):
    """The project cannot be converted"""


# ----------------------------------------------------------------------
# LADSPA: ecasound gives a plugin's values by position among all its
# control ports, outputs (meters) included; MixLab names its inputs
# ----------------------------------------------------------------------

class _Descriptor(ctypes.Structure):
    _fields_ = [("unique_id", ctypes.c_ulong), ("label", ctypes.c_char_p),
                ("properties", ctypes.c_int), ("name", ctypes.c_char_p),
                ("maker", ctypes.c_char_p), ("copyright", ctypes.c_char_p),
                ("port_count", ctypes.c_ulong),
                ("port_descriptors", ctypes.POINTER(ctypes.c_int)),
                ("port_names", ctypes.POINTER(ctypes.c_char_p))]


_PORT_INPUT, _PORT_CONTROL = 0x1, 0x4
_ladspa: Optional[dict] = None


def _ladspa_plugins() -> dict:
    """The installed LADSPA plugins, by label and by number: (label, name,
    [(control port's name, whether it is an input)])"""
    global _ladspa
    if _ladspa is not None:
        return _ladspa
    _ladspa = {}
    path = os.environ.get("LADSPA_PATH") or ("/usr/lib64/ladspa:/usr/lib/ladspa:"
                                             "/usr/local/lib64/ladspa:/usr/local/lib/ladspa")
    for directory in path.split(":"):
        for file in sorted(Path(directory).glob("*.so")) if directory else ():
            try:
                get = ctypes.CDLL(str(file)).ladspa_descriptor
            except (OSError, AttributeError):
                continue
            get.argtypes, get.restype = [ctypes.c_ulong], ctypes.POINTER(_Descriptor)
            index = 0
            while True:
                found = get(index)
                if not found:
                    break
                index += 1
                d = found.contents
                ports = [(d.port_names[k].decode(errors="replace"),
                          bool(d.port_descriptors[k] & _PORT_INPUT))
                         for k in range(d.port_count) if d.port_descriptors[k] & _PORT_CONTROL]
                label = d.label.decode(errors="replace")
                plugin = (label, (d.name or b"").decode(errors="replace") or label, ports)
                _ladspa.setdefault(label, plugin)
                _ladspa.setdefault(int(d.unique_id), plugin)
    return _ladspa


def ladspa_plugin(label: str) -> Optional[Tuple[str, str, List[Tuple[str, bool]]]]:
    """A LADSPA plugin by its label, or by its number written as digits"""
    return _ladspa_plugins().get(int(label) if label.isdigit() else label)


# ----------------------------------------------------------------------
# Values that move
# ----------------------------------------------------------------------

def bent(points: Points) -> Points:
    """The points where the line changes direction (and both ends)"""
    out: Points = []
    span = max(v for _, v in points) - min(v for _, v in points)
    for k, (t, v) in enumerate(points):
        if out and k + 1 < len(points):
            (t0, v0), (t1, v1) = out[-1], points[k + 1]
            if t0 < t < t1 and abs(v0 + (v1 - v0) * (t - t0) / (t1 - t0) - v) <= 1e-5 * span:
                continue
        out.append((t, v))
    return out


def controller_points(kind: str, values: List[float]) -> Optional[Points]:
    """The points of an ecasound controller, (seconds, value), joined by
    straight lines and constant outside (None: not one that can be)"""
    if len(values) < 3:
        return None
    low, high, rest = values[1], values[2], values[3:]
    if kind == "klg" and rest:
        count = int(rest[0])
        flat = rest[1:1 + 2 * count]
        if count < 1 or len(flat) < 2 * count:
            return None
        points = list(zip(flat[::2], flat[1::2]))
    elif kind == "kl" and len(rest) >= 1:
        points = [(0.0, 0.0), (rest[0], 1.0)]
    elif kind == "kl2" and len(rest) >= 2:
        points = [(rest[0], 0.0), (rest[0] + rest[1], 1.0)]
    else:
        return None
    return [(t, low + v * (high - low)) for t, v in sorted(points, key=lambda p: p[0])]


def drawn_shape(mode: float, first: float, last: float,
                points: List[float]) -> Optional[Tuple[int, float, float, float]]:
    """Which of the Oscillator's waves a drawn one is: (shape, phase in
    degrees, its lowest value, its highest), None if none of them"""
    import numpy as np
    xs, ys = [0.0] + points[::2] + [1.0], [first] + points[1::2] + [last]
    if len(xs) != len(ys) or any(b < a for a, b in zip(xs, xs[1:])):
        return None
    at = (np.arange(720) + 0.5) / 720
    if mode == 0:               # (each value held until the next point)
        drawn = np.array(ys)[np.searchsorted(xs, at, side="right") - 1]
    else:
        drawn = np.interp(at, xs, ys)
    low, high = (min(ys), max(ys)) if mode else (float(drawn.min()), float(drawn.max()))
    if high - low < 1e-6:
        return None
    drawn = (drawn - low) / (high - low) * 2 - 1
    waves = (np.sin(2 * np.pi * at), 4 * np.abs((at + 0.75) % 1 - 0.5) - 1,
             2 * ((at + 0.5) % 1) - 1, 1 - 2 * ((at + 0.5) % 1), np.where(at < 0.5, 1.0, -1.0))
    off, shape, turn = min((float(np.sqrt(np.mean((np.roll(w, -k) - drawn) ** 2))), s, k)
                           for s, w in enumerate(waves) for k in range(0, 720, 2))
    return (shape, turn / 2, low, high) if off < 0.05 else None


def _within(info, value: float) -> float:
    """A value kept where a parameter's may be"""
    value = value if info.min is None else max(value, info.min)
    return value if info.max is None else min(value, info.max)


def controller_wave(kind: str, values: List[float],
                    drawn: Dict[int, List[float]]) -> Optional[Wave]:
    """What an ecasound controller that is an oscillator does (None: not
    one that can be).  drawn: the waves of its file, by number"""
    if kind not in OSCILLATORS or len(values) < 5:
        return None
    low, high, freq = values[1:4]
    if kind == "kos":
        # (a phase of 1: half a wave)
        return Wave(low, high, freq, 180 * values[4] % 360, 0, high)
    if kind == "kog":
        points = values[6:] if len(values) >= 8 else []
        ends, points = points[:2], points[2:2 + 2 * int(values[5])]
    else:
        points = drawn.get(int(values[5]), []) if len(values) > 5 else []
        ends, points = points[:2], points[2:]
    found = drawn_shape(values[4], *ends, points) if len(ends) == 2 else None
    if found is None:
        return None
    shape, phase, bottom, top = found
    return Wave(low + bottom * (high - low), low + top * (high - low), freq, phase, shape,
                low + ends[0] * (high - low))


# ----------------------------------------------------------------------
# The conversion
# ----------------------------------------------------------------------

class Fx:
    """An effect of the new project: its values, and the points of those
    that move"""

    def __init__(self, effect_id: str, name: str, params: List[Tuple[str, float]],
                 enabled: bool = True, bus: Optional["NewTrack"] = None):
        self.effect_id, self.name, self.params = effect_id, name, dict(params)
        self.enabled, self.bus = enabled, bus
        self.moves: Dict[str, Points] = {}
        self.waves: Dict[str, Wave] = {}
        # An envelope send's: the track, the effect and its parameter
        self.target: Optional[Tuple["NewTrack", "Fx", str]] = None

    def neutral(self) -> bool:
        """Whether it is a volume or a pan that changes nothing"""
        return not self.moves and not self.waves and self.params in ({"gain-db": 0.0}, {"right-%": 50.0})

    def data(self) -> dict:
        data = {"effect_id": self.effect_id, "name": self.name, "enabled": self.enabled,
                "parameters": [{k: v} for k, v in self.params.items()]}
        if self.bus is not None:
            data["bus"] = self.bus.id
        if self.target is not None:
            track, fx, param = self.target
            data["target"] = {"track_id": track.id, "effect_id": fx.effect_id, "param": param}
            same = [e for e in track.effects if e.effect_id == fx.effect_id]
            if len(same) > 1:
                data["target"]["instance"] = next(k for k, e in enumerate(same) if e is fx)
        return data


def gain(db: float = 0.0, name: str = "Volume/Gain") -> Fx:
    return Fx("gain", name, [("gain-db", db)])


def fade_fx(start: float, end: float, rises: bool) -> Fx:
    """A straight fade (MixLab's begin at 0 at the earliest)"""
    at = ("starts-at", round(max(0.0, start), 6)) if rises else ("ends-at", round(end, 6))
    return Fx("fade-in" if rises else "fade-out", "Fade in" if rises else "Fade out",
              [at, ("length-ms", round(1000 * (end - start), 3)), ("curve", 0.0)])


def ramps(points: Optional[Points]) -> List[Tuple[float, float, bool]]:
    """The fades an amplitude in percent makes, when it is no more than a
    rise from silence, a fall to it, or both: (from, to, whether it rises)"""
    levels = [v for _, v in points or []]
    times = [t for t, _ in points or []]
    spans = {(0, 100): [(0, 1, True)], (100, 0): [(0, 1, False)],
             (0, 100, 100, 0): [(0, 1, True), (2, 3, False)]}.get(
                 tuple(round(v, 4) for v in levels), [])
    return [(times[a], times[b], rises) for a, b, rises in spans]


def pan(right: float = 50.0) -> Fx:
    return Fx("pan", "Pan", [("right-%", right)])


class NewTrack:
    """A track of the new project"""

    def __init__(self, track_id: int, name: str, file: Optional[Path] = None, mute: bool = False):
        self.id, self.name, self.file, self.mute = track_id, name, file, mute
        self.offset = 0.0
        self.output: Optional["NewTrack"] = None
        self.length = 0.0                       # (its file's, in seconds)
        self.pieced = False
        self.unheard = False                    # (a bus that goes nowhere)
        self.effects: List[Fx] = []
        self.volume: Optional[Fx] = None        # the one Nama shows as its volume
        self.pan: Optional[Fx] = None           # (the same for its pan)

    def settle(self):
        """Put the volume and the pan where MixLab wants the track's own,
        without changing the sound (see PROJECT_FORMAT.md, "The volume and
        pan of a track"): the others stay ordinary effects"""
        chain = self.effects
        if self.file is not None or self.pieced:
            # (its volume heads the chain: Nama's ends it)
            k = chain.index(self.volume) if self.volume in chain else None
            if k and self.volume.neutral() and chain[0].effect_id == "gain":
                # (Nama's does nothing, and the chain has one of its own)
                del chain[k]
                if self.pan in chain and self.pan.neutral() and any(
                        e.effect_id == "pan" and e is not self.pan for e in chain):
                    chain.remove(self.pan)
            elif k is not None and all(
                    e.effect_id in LINEAR - {"send"} or e.effect_id in FADE_IDS for e in chain[:k]):
                chain.insert(0, chain.pop(k))
            else:
                chain.insert(0, gain())
            return
        tail = []
        for e in reversed(chain):
            if e.effect_id not in ("gain", "pan") or e.effect_id in tail:
                break
            tail.append(e.effect_id)
        if "gain" not in tail:
            chain.append(gain())
        if "pan" not in tail:
            chain.append(pan())

    def data(self) -> dict:
        data: dict = {"track_id": self.id, "description": self.name}
        if self.file is not None:
            data["file"] = str(self.file)
        elif self.id:
            data["bus"] = True
            if self.pieced:
                data["pieced"] = True
        if self.id:
            data["mute"] = self.mute
        if self.offset:
            data["offset"] = self.offset
        if self.unheard:
            data["output"] = "nowhere"
        elif self.output is not None and self.output.id:
            data["output"] = self.output.id
        data["effects"] = [e.data() for e in self.effects]
        return data


class Converter:
    """A Nama project, read, and the MixLab project it gives (convert)"""

    def __init__(self, directory: Path, presets: Tuple[str, ...] = PRESET_FILES):
        self.directory = directory
        path = directory / "State.json"
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            old = " (its State.yml is from an old Nama: open the project with a " \
                  "current one and save it)" if (directory / "State.yml").exists() else ""
            raise NamaError(f"Not a Nama project: no State.json in {directory}{old}")
        except (OSError, ValueError) as e:
            raise NamaError(f"{path} cannot be read: {e}")
        if not isinstance(state, dict) or not isinstance(state.get("tracks_data"), list) \
                or not isinstance(state.get("effects_data"), list):
            raise NamaError(f"{path} is not laid out as a current Nama does: open the "
                            f"project with a current Nama and save it")
        self.nama = [t for t in state["tracks_data"] if t.get("name")]
        self.by_name = {t["name"]: t for t in self.nama}
        self.buses = {b["name"]: b for b in state.get("bus_data") or [] if b.get("name")}
        self.fx = {e["id"]: e for e in state["effects_data"] if e.get("id")}
        self.marks = [(self._mark_name(m), float(m["time"])) for m in state.get("marks_data") or []
                      if m.get("time") is not None]
        self.mark_times = dict(self.marks)
        self.fades = state.get("fade_data") or []
        self.inserts = state.get("inserts_data") or []
        self.edits = state.get("edit_data") or state.get("edits_data") or []
        self.tempo_marks = sum(1 for m in state.get("marks_data") or [] if m.get("time") is None)
        self.aux = self._json("Aux.json")
        side = self._json(SIDE_FILE)
        # (from mixlab2nama: how far ahead tracks are read, in seconds, and
        # the names MixLab had)
        self.delays, self.names, self.mark_names, self.effect_names = (
            side.get(k) if isinstance(side.get(k), dict) else {}
            for k in ("delays", "names", "marks", "effects"))
        self.preset_files = presets
        self._presets: Optional[Dict[str, str]] = None
        self._within: List[str] = []            # (the presets being read)
        # What the person is told: what was left out, what differs
        self.left_out: List[str] = []
        self.notes: List[str] = []
        self.tracks: List[NewTrack] = []
        self.made: Dict[str, NewTrack] = {}
        self.markers: List[dict] = []
        self.rate = 0

    # -- reading ---------------------------------------------------------

    def _json(self, name: str) -> dict:
        try:
            data = json.loads((self.directory / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _late(self, track: dict) -> float:
        """How far ahead mixlab2nama had a track read"""
        late = self.delays.get(track["name"], 0.0)
        return float(late) if isinstance(late, (int, float)) else 0.0

    @staticmethod
    def _mark_name(mark: dict) -> str:
        if mark.get("clip_endpoint"):
            return " ".join(str(w) for w in ("Clip", mark.get("clip_index"), mark.get("clip_name"),
                                             mark["clip_endpoint"]) if w not in (None, ""))
        return str(mark.get("name") or "")

    def time(self, tag) -> Optional[float]:
        """The time a mark's name, its number or a time gives, as Nama reads it"""
        if tag is None or tag == "":
            return None
        tag = str(tag)
        if tag in self.mark_times:
            return self.mark_times[tag]
        if tag.isdigit():
            return self.marks[int(tag)][1] if int(tag) < len(self.marks) else None
        try:
            return float(tag)
        except ValueError:
            return None

    def file(self, track: dict) -> Optional[Path]:
        """The file a track plays: its version, else the last one"""
        root = self.directory
        if track.get("project"):
            root = root.parent / track["project"]
        name = track.get("target") or track["name"]
        versions: Dict[int, Path] = {}
        pattern = re.compile(re.escape(name) + r"(?:_(\d+))?\.wav")
        try:
            files = sorted((root / ".wav").iterdir())
        except OSError:
            files = []
        for f in files:
            match = pattern.fullmatch(f.name)
            # (44 bytes: a header without audio)
            if match and f.is_file() and f.stat().st_size != 44:
                versions[int(match.group(1) or 1)] = f
        if not versions:
            return None
        wanted = str(track.get("version") or "")
        return versions.get(int(wanted) if wanted.isdigit() else 0) or versions[max(versions)]

    def presets(self) -> Dict[str, str]:
        """ecasound's effect presets: their chain operators, by name"""
        if self._presets is None:
            self._presets = {}
            for name in self.preset_files:
                try:
                    text = Path(name).expanduser().read_text(errors="replace")
                except OSError:
                    continue
                for line in text.replace("\\\n", " ").splitlines():
                    key, sep, body = line.partition("=")
                    if sep and not line.lstrip().startswith("#"):
                        self._presets.setdefault(key.strip(), body.strip())
        return self._presets

    def drawn(self) -> Dict[int, List[float]]:
        """ecasound's drawn waves, by number: the values of their start and
        end, then the time and the value of each point"""
        found: Dict[int, List[float]] = {}
        for name in DRAWN_FILES:
            try:
                text = Path(name).expanduser().read_text(errors="replace")
            except OSError:
                continue
            for line in text.replace("\\\n", " ").splitlines():
                key, sep, body = line.partition("=")
                if sep and key.strip().isdigit():
                    try:
                        found.setdefault(int(key), [float(v) for v in body.split()])
                    except ValueError:
                        continue
        # (the one its installation always has)
        found.setdefault(0, [0.0, 0.0, 0.5, 1.0])
        return found

    def _controller(self, kind: str, values: List[float]) -> Union[Points, Wave, None]:
        """What a controller does to its value (None: not one that can be)"""
        if kind in OSCILLATORS:
            return controller_wave(kind, values, self.drawn() if kind == "kf" else {})
        return controller_points(kind, values)

    def _note(self, text: str):
        if text not in self.notes:
            self.notes.append(text)

    # -- effects ---------------------------------------------------------

    def _effect(self, track: str, kind: str, values: List[float], name: str = "",
                moves: Optional[Moves] = None) -> Optional[List[Fx]]:
        """An ecasound chain operator as MixLab effects (None: it has no
        equivalent).  moves: the points of the values that move, or the wave
        that moves them, by position"""
        moves = moves or {}
        value = values[0] if values else 0.0
        if kind == "eadb" and (len(values) < 2 or values[1] == 0):
            fx = gain(value, name or "Volume/Gain")
            self._move(fx, "gain-db", moves.pop(0, None))
            result = [fx]
        elif kind == "ea":
            # (percent; the amplitude goes up to 1, a gain does the rest)
            points = moves.pop(0, None)
            wave = points if isinstance(points, Wave) else None
            top = max([value] + (list(wave[:2]) if wave else [v for _, v in points or []]))
            if not points and value > 0:
                result = [gain(20 * math.log10(value / 100), name or "Volume/Gain")]
            else:
                scale = max(100.0, top)
                fx = Fx("amplitude", name or "Amplitude", [("amplitude", value / scale)])
                self._move(fx, "amplitude", wave.scaled(1 / scale) if wave else
                           [(t, v / scale) for t, v in points or []])
                result = [fx] + ([gain(20 * math.log10(scale / 100))] if scale > 100 else [])
        elif kind in ("epp", "efl", "efh", "eal"):
            effect_id, title, param = {
                "epp": ("pan", "Pan", "right-%"), "eal": ("clip", "Clip", "limit-%"),
                "efl": ("lowpass", "Lowpass filter", "cutoff-freq"),
                "efh": ("highpass", "Highpass filter", "cutoff-freq")}[kind]
            fx = Fx(effect_id, name or title, [(param, value)])
            self._move(fx, param, moves.pop(0, None))
            result = [fx]
        elif kind in ("chcopy", "erc") and values[:2] == [1, 2]:
            return []           # (a mono track on both sides: MixLab does it by itself)
        elif kind.startswith(("el:", "eli:")):
            result = [self._ladspa(track, kind.split(":", 1)[1], values, name, moves)]
        elif kind.startswith("pn:"):
            return self._preset(track, kind[3:], values)
        else:
            return None
        if moves:
            self.left_out.append(f"{track}: the automation of a value of {kind} that MixLab "
                                 f"does not have")
        return result

    def _ladspa(self, track: str, label: str, values: List[float], name: str,
                moves: Moves) -> Fx:
        plugin = ladspa_plugin(label)
        if plugin is None:
            self._note(f"{track}: the LADSPA plugin {label} is not installed here, or does not "
                       f"load: its values are kept, numbered, but it does nothing")
            fx = Fx("ladspa:" + label, name or label,
                    [(f"parameter {k + 1}", v) for k, v in enumerate(values)])
            for k in list(moves):
                self._move(fx, f"parameter {k + 1}", moves.pop(k))
            return fx
        label, title, ports = plugin
        info = effect_info("ladspa:" + label)
        names = [port for port, is_input in ports if is_input]
        if info is not None and len(info.params) == len(names):
            names = [p.name for p in info.params]
        inputs = [k for k, (_, is_input) in enumerate(ports) if is_input]
        fx = Fx("ladspa:" + label, name or title,
                [(n, values[k]) for n, k in zip(names, inputs) if k < len(values)])
        for n, k in zip(names, inputs):
            if k < len(values):
                self._move(fx, n, moves.pop(k, None))
        return fx

    def _preset(self, track: str, name: str, values: List[float]) -> Optional[List[Fx]]:
        """An ecasound preset as the effects it is made of (None: not known,
        or made of more than a chain of effects)"""
        body = self.presets().get(name)
        if body is None or "|" in body or name in self._within:
            return None
        title = str(self.effect_names.get(name) or name.replace("_", " "))
        self._within.append(name)
        try:
            return self._preset_effects(track, body, values, title)
        finally:
            self._within.pop()

    def _preset_effects(self, track: str, body: str, values: List[float],
                        title: str) -> Optional[List[Fx]]:
        body = re.sub(r"%(\d+)", lambda m: repr(values[int(m.group(1)) - 1])
                      if 0 < int(m.group(1)) <= len(values) else m.group(0), body)
        # (each operator, then what moves its values)
        ops: List[Tuple[str, List[float], Moves]] = []
        for word in body.split():
            if word.startswith(("-pp", "-pd:")):
                continue        # (its description, its parameters' names)
            match = re.fullmatch(r"-((?:eli?:)?[^:,]+(?:://[^,]+)?)(?:[:,](.*))?", word)
            if match is None:
                return None
            try:
                numbers = [float(v) for v in (match.group(2) or "").split(",") if v]
            except ValueError:
                return None
            kind = match.group(1)
            if kind in OSCILLATORS or kind in ("kl", "kl2", "klg"):
                moved = self._controller(kind, numbers)
                if moved is None or not ops:
                    return None
                ops[-1][2][int(numbers[0]) - 1] = moved
            else:
                ops.append((kind, numbers, {}))
        result: List[Fx] = []
        for kind, numbers, moves in ops:
            fx = self._effect(track, kind, numbers, title, moves)
            if fx is None:
                return None
            result += fx
        return result

    @staticmethod
    def _move(fx: Fx, param: str, points: Union[Points, Wave, None]):
        """Have a parameter follow points, or a wave.  Its values stay as they
        are, even outside the range shown: both programs play them"""
        if isinstance(points, Wave):
            fx.waves[param] = points
            fx.params[param] = (points.low + points.high) / 2
        elif points:
            fx.moves[param] = points
            fx.params[param] = points[0][1]     # (as ecasound: before its first point)

    def _chain(self, track: dict, new: NewTrack):
        """The track's effects, and its fades"""
        name, late = track["name"], self._late(track)
        ops = [self.fx[i] for i in track.get("ops") or [] if i in self.fx]
        for op in ops:
            if op.get("parent"):
                continue        # (a controller: with the effect it moves)
            kind = op["type"]
            if op["id"] == track.get("latency_op"):
                continue        # (MixLab makes up for the delays itself)
            if op["id"] == track.get("fader"):
                self._fade(track, new, kind)
                continue
            values = [float(v) for v in op.get("params") or []]
            if op["id"] == track.get("vol") and track.get("old_vol_level") is not None:
                values[0] = float(track["old_vol_level"])
                new.mute = True
            elif op["id"] == track.get("pan") and track.get("old_pan_level") is not None:
                values[0] = float(track["old_pan_level"])
            moves: Moves = {}
            for c in self.fx.values():
                if c.get("parent") != op["id"]:
                    continue
                numbers = [float(v) for v in c.get("params") or []]
                points = self._controller(c["type"], numbers)
                if points is None or c.get("owns"):
                    self.left_out.append(f"{name}: the controller {c['type']} on {kind}")
                elif isinstance(points, Wave):
                    moves[int(numbers[0]) - 1] = points.later(late)
                else:
                    moves[int(numbers[0]) - 1] = [(t + late if t > 0 else t, v) for t, v in points]
            if kind == "ea" and not op.get("bypassed") and op["id"] != track.get("vol"):
                spans = ramps(moves[0] if isinstance(moves.get(0), list) else None)
                if spans:
                    for start, end, rises in spans:
                        new.effects.append(fade_fx(start, end, rises))
                    continue
            title = str(op.get("surname") or op.get("name") or "")
            title = str(self.effect_names.get(title) or title)
            effects = self._effect(name, kind, values, title, moves)
            if effects is None:
                shown = ", ".join(f"{v:g}" for v in values)
                shown = f" ({shown})" if shown else ""
                self.left_out.append(f"{name}: the effect {kind}{shown}")
                continue
            if op.get("bypassed"):
                for e in effects:
                    e.enabled = False
            if op["id"] == track.get("vol") and effects and effects[-1].effect_id == "gain":
                new.volume = effects[-1]
            elif op["id"] == track.get("pan") and effects and effects[-1].effect_id == "pan":
                new.pan = effects[-1]
            new.effects += effects

    def _fade(self, track: dict, new: NewTrack, kind: str):
        """A track's fades: MixLab's fades when there is one at the start,
        one at the end or both; else the points of an amplitude"""
        late, spans = self._late(track), []
        for fade in self.fades:
            if fade.get("track") != track["name"]:
                continue
            start, end = self.time(fade.get("mark1")), self.time(fade.get("mark2"))
            if start is not None and end is None:
                length = float(fade.get("duration") or 0)
                if fade.get("relation") == "fade_to_mark":
                    start, end = start - length, start
                else:
                    end = start + length
            if start is None or end is None:
                self.left_out.append(f"{track['name']}: a fade whose mark is missing")
                continue
            start, end = min(start, end), max(start, end)
            # (what starts with the project cannot have been moved earlier)
            spans.append((start + late if start > 0 else start, end + late,
                          fade.get("type") == "in"))
        if not spans:
            return
        spans.sort()
        kinds = [rises for _, _, rises in spans]
        if kind == "ea" and kinds in ([True], [False], [True, False]) \
                and all(b >= 0 and b - a <= 60 for a, b, _ in spans) \
                and (len(spans) < 2 or spans[0][1] <= spans[1][0]):
            for start, end, rises in spans:
                new.effects.append(fade_fx(start, end, rises))
            return
        points: Points = []
        for start, end, rises in spans:
            if kind == "eadb":
                # (in dB, in two stages, as Nama does)
                bend = start + (0.1 if rises else 0.9) * (end - start)
                points += [(start, -96.0 if rises else 0.0), (bend, -24.0),
                           (end, 0.0 if rises else -96.0)]
            else:
                points += [(start, 0.0 if rises else 1.0), (end, 1.0 if rises else 0.0)]
        fx = gain(0.0, "Fades") if kind == "eadb" else \
            Fx("amplitude", "Fades", [("amplitude", 1.0)])
        self._move(fx, "gain-db" if kind == "eadb" else "amplitude", points)
        new.effects.append(fx)

    # -- tracks ----------------------------------------------------------

    def _new(self, name: str, **options) -> NewTrack:
        new = NewTrack(len(self.tracks), str(self.names.get(name) or name), **options)
        self.tracks.append(new)
        return new

    def _place(self, new: NewTrack, track: dict, at: Optional[float], piece: bool = False) -> float:
        """Shift and trim a file track as its region says; returns its
        length in the project (seconds)"""
        import soundfile
        info = soundfile.info(str(new.file))
        self.rate = self.rate or info.samplerate
        length = new.length = info.frames / info.samplerate
        start, end = 0.0, length
        at = self._modifiers(new, track, at)
        if track.get("region_start") not in (None, ""):
            given = self.time(track["region_start"])
            if track.get("region_end") not in (None, "", "END"):
                end = self.time(track["region_end"])
            if given is None or end is None:
                self.left_out.append(f"{new.name}: its region, whose mark is missing")
                end = length
            else:
                start, end = given, min(end, length)
        late, at = self._late(track), at or 0.0
        new.offset = round(at - start + late, 6)
        if abs(new.offset) < 5e-6:
            new.offset = 0.0
        # (a fade there cuts it already)
        soft = self._faded(track)
        cut_in, cut_out = "in" not in soft, "out" not in soft
        shift = late if at > 0 else 0.0
        if cut_in and start > 0 and (piece or at > 0):
            new.effects.append(Fx("fade-in", "Fade in", [
                ("starts-at", round(at + shift, 6)), ("length-ms", 0.0), ("curve", 0.0)]))
        if cut_out and end < length:
            new.effects.append(Fx("fade-out", "Fade out", [
                ("ends-at", round(at + end - start + late, 6)),
                ("length-ms", 0.0), ("curve", 0.0)]))
        return end - start

    def _faded(self, track: dict) -> set:
        """Which ends of a track fade: "in", "out" """
        if track.get("fader"):
            return {f.get("type") for f in self.fades if f.get("track") == track["name"]}
        found = set()
        for c in self.fx.values():
            owner = self.fx.get(c.get("parent") or "", {})
            if owner.get("type") == "ea" and owner.get("id") in (track.get("ops") or []) \
                    and owner["id"] != track.get("vol") and not owner.get("bypassed"):
                points = controller_points(c["type"], [float(v) for v in c.get("params") or []])
                found |= {"in" if rises else "out" for _, _, rises in ramps(points)}
        return found

    def _modifiers(self, new: NewTrack, track: dict, at: Optional[float]) -> Optional[float]:
        """What ecasound is told of a file: where it starts and the part of
        it that plays go as a region, what else is left out; returns where
        it starts"""
        for word in re.split(r"\s+", str(track.get("modifiers") or "").strip()):
            parts = [w for w in word.split(",") if w]
            try:
                numbers = [float(v) for v in parts[1:]]
            except ValueError:
                numbers = []
            if parts and parts[0] == "playat" and len(numbers) == 1 and not at:
                at = numbers[0]
            elif parts and parts[0] == "select" and numbers and not track.get("region_start"):
                track["region_start"] = repr(numbers[0])
                track["region_end"] = repr(numbers[0] + numbers[1]) if len(numbers) > 1 else "END"
            elif parts:
                self.left_out.append(f"{new.name}: its modifier {word}")
        if track.get("looping"):
            self.left_out.append(f"{new.name}: playing in a loop")
        return at

    def _insert(self, insert: dict, new: NewTrack):
        """A track's insert with effects of its own: Nama plays the track
        through them (wet) and beside them (dry)"""
        name = f"{insert['track']}-{insert.get('n')}"
        wet, dry = NewTrack(0, ""), NewTrack(0, "")
        for part, to in (("wet", wet), ("dry", dry)):
            track = self.by_name.get(f"{name}-{part}")
            if track is None:
                self.left_out.append(f"{new.name}: its insert, whose {part} track is missing")
                return
            self._chain(track, to)
        if float(insert.get("wetness") or 0) >= 100:
            new.effects += [e for e in wet.effects if e.data() != gain().data()]
            return
        bus = self._new(f"{new.name} wet")
        bus.effects, bus.output = wet.effects, new.output
        bus.settle()
        new.effects.append(Fx("send", f"Send to {bus.name}", [("level-db", 0.0)], bus=bus))
        new.effects += dry.effects

    def _in_pieces(self, bus: NewTrack) -> bool:
        """Whether what goes to a bus is one track cut into pieces: files
        with nothing but fades, one after the other"""
        spans = []
        for t in self.tracks:
            if t.output is not bus:
                continue
            extra = [e for e in t.effects if not e.effect_id.startswith("fade-")
                     and (e.moves or e.waves or not e.enabled or e.effect_id not in ("gain", "pan"))]
            if t.file is None or extra or t.mute:
                return False
            start, end, soft = max(0.0, t.offset), t.offset + t.length, 0.0
            for e in t.effects:
                if e.effect_id == "fade-in":
                    start = max(start, e.params["starts-at"])
                    soft = max(soft, e.params["length-ms"] / 1000)
                elif e.effect_id == "fade-out":
                    end = min(end, e.params["ends-at"])
                    soft = max(soft, e.params["length-ms"] / 1000)
            spans.append((start, end, soft))
        spans.sort()
        return len(spans) > 1 and all(b[0] >= a[1] - max(a[2], b[2]) - 0.01 and b[1] > a[1]
                                      for a, b in zip(spans, spans[1:]))

    def _sequence(self, track: dict, bus: dict, new: NewTrack):
        """A sequence's clips, one after the other: the pieces of a track"""
        at = 0.0
        for item in bus.get("items") or []:
            clip = self.by_name.get(item)
            if clip is None:
                continue
            if clip.get("duration") not in (None, "") and "Spacer" in str(clip.get("class")):
                at += self.time(clip["duration"]) or float(clip["duration"])
                continue
            file = self.file(clip)
            if file is None:
                self.left_out.append(f"{track['name']}: the clip {item}, whose file is missing")
                continue
            piece = self._new(item, file=file)
            piece.output = new
            at += self._place(piece, clip, at, piece=True)
            self._chain(clip, piece)
            piece.settle()

    def _convert_tracks(self):
        master = self._new("Master")
        skipped = set()
        if "Main" in self.by_name:
            self._chain(self.by_name["Main"], master)
            self.made["Main"] = master
        master.settle()
        master.effects.append(Fx("limiter", "Limiter", [("ceiling-db", 0.0), ("release-ms", 50.0)]))
        used_as_source = {t.get("source_id") for t in self.nama if t.get("source_type") == "track"}
        taps, sequences = [], []
        # The buses Nama plays from a mix made of them (cache-track)
        cached = set()
        for t in self.nama:
            if t.get("source_type") == "bus" and t.get("rw") == "PLAY" \
                    and self.file(t) is not None and t["name"] != "Main":
                cached.add(t.get("source_id"))
        for t in self.nama:
            name, group = t["name"], t.get("group") or "Main"
            if name == "Main" or group in SYSTEM_GROUPS:
                continue
            kind = str(t.get("class") or "")
            if "Midi" in kind:
                self.left_out.append(f"{name}: a MIDI track")
                continue
            if isinstance(self.buses.get(group, {}).get("items"), list):
                continue        # (a clip: with its sequence)
            if group in cached:
                self.left_out.append(f"{name}: {group} plays its cached mix, which has it")
                continue
            off = t.get("rw") == "OFF"
            source, source_id = t.get("source_type"), t.get("source_id")
            if source == "bus" and source_id not in cached:
                new = self._new(name, mute=off)
                bus = self.buses.get(source_id, {})
                if isinstance(bus.get("items"), list):
                    new.pieced = True
                    sequences.append((t, bus, new))
            elif source == "track" and not (t.get("rw") == "PLAY" and self.file(t)):
                if source_id not in self.by_name:
                    self.left_out.append(f"{name}: it plays the track {source_id}, "
                                         f"which is missing")
                    continue
                if source_id == "Main":
                    self.left_out.append(f"{name}: it plays the master mix")
                    continue
                if self._is_send(t, group) and name not in used_as_source:
                    taps.append((t, None))
                    continue
                new = self._new(name, mute=off)
                taps.append((t, new))
            else:
                file = self.file(t)
                if file is None:
                    if not off:
                        self.left_out.append(f"{name}: a track without a recording")
                    else:
                        skipped.add(name)
                    continue
                new = self._new(name, file=file, mute=off)
                if t.get("rw") in ("REC", "MON"):
                    new.mute = True
                    self._note(f"{name}: it was set to its live input: its last recording "
                                      f"is there, muted")
                self._place(new, t, self.time(t.get("playat")))
            self.made[name] = new
            self._chain(t, new)
        for t, bus, new in sequences:
            self._sequence(t, bus, new)
        feeds = {t.get("source_id"): self.made[t["name"]] for t in self.nama
                 if t.get("source_type") == "bus" and t["name"] in self.made}
        feeds["Main"] = master
        for t in self.nama:
            new = self.made.get(t["name"])
            if new is None or new is master:
                continue
            group = t.get("group") or "Main"
            new.output = feeds.get(group)
            if new.output is None or new.output is new:
                new.output, new.mute = None, True
                self._note(f"{new.name}: its bus {group} goes nowhere: muted")
        for insert in self.inserts:
            new = self.made.get(insert.get("track"))
            if new is None or new is master:
                continue
            if insert.get("send_id") or "Pre" in str(insert.get("class")):
                self.left_out.append(f"{new.name}: its insert (to {insert.get('send_id')}, "
                                     f"{insert.get('wetness', 100)}% wet)")
            else:
                self._insert(insert, new)
        self._sends(taps, feeds)
        sequences = {id(new) for _, _, new in sequences}
        for new in list(self.made.values()):
            if new is not master:
                if new.file is None and id(new) not in sequences and self._in_pieces(new):
                    new.pieced = True
                    self._note(f"{new.name}: what goes to this bus is made its pieces")
                new.settle()
        self._convert_waves()
        if skipped:
            self._note(f"Not brought: {len(skipped)} tracks turned off and without a "
                              f"recording ({', '.join(sorted(skipped))})")
        if self.edits:
            self.left_out.append(f"{len(self.edits)} edits of tracks")
        if self.tempo_marks:
            self.left_out.append(f"{self.tempo_marks} tempo marks")
        if isinstance(self.aux.get("mode"), dict) and self.aux["mode"].get("mastering") in (1, "1"):
            self.left_out.append("the mastering mode's effects")
        project = self.aux.get("project")
        comments = project.get("track_comments") if isinstance(project, dict) else None
        for name, comment in sorted((comments or {}).items()):
            self.left_out.append(f"{name}: its comment: {comment}")

    def _convert_waves(self):
        """The values that oscillators move: each by a bus of its own, not
        heard, with an Oscillator and an envelope send that follows its wave"""
        for track in list(self.tracks):
            for fx in track.effects:
                for param, wave in fx.waves.items():
                    self._wave(track, fx, param, wave)

    def _wave(self, track: NewTrack, fx: Fx, param: str, wave: Wave):
        from .envelope_sends import _unit
        title = f"{track.name}: the oscillator on {fx.name}"
        info = effect_info(fx.effect_id)
        info = info.param(param) if info is not None else None
        if info is None or info.kind != "continuous":
            self.left_out.append(title)
            return
        _, per, ratio = _unit(info)
        low, high = wave.low, wave.high
        for limit, over in ((info.min, min), (info.max, max)):
            if limit is not None and over(low, high, limit) != limit:
                self._note(f"{title} goes past what the effect takes: it stops there")
        if ratio:
            low, high = (max(v, info.min or 1e-6) for v in (low, high))
            fx.params[param] = math.sqrt(low * high)
            depth = math.log2(high / low) / 2 / per
            if not info.in_db:
                self._note(f"{title} moves by octaves, not by Hz: it sounds a little different")
        else:
            depth = (high - low) / 2 / per
            fx.params[param] = _within(info, fx.params[param])
        if wave.freq <= 0:              # (as ecasound: it stays there)
            fx.params[param] = _within(info, wave.first)
            return
        if wave.freq < 0.05:
            self.left_out.append(f"{title}, slower than MixLab's")
            return
        bus = self._new(f"{track.name} {fx.name} oscillator")
        bus.unheard = True
        send = Fx("envelope-send", "Envelope send", [
            ("follows", 1.0), ("depth", round(depth, 6)), ("high-db", WAVE_DB)])
        send.target = (track, fx, param)
        bus.effects = [Fx("oscillator", "Oscillator", [
            ("wave", float(wave.shape)), ("freq", wave.freq), ("phase", round(wave.phase, 4)),
            ("level-db", WAVE_DB)]), send]
        bus.settle()

    def _is_send(self, track: dict, group: str) -> bool:
        """Whether a track that plays another one only gives it a level on
        its way to a bus: a send"""
        if group == "Main" or track.get("rw") == "OFF" or track.get("old_vol_level") is not None:
            return False
        for i in track.get("ops") or []:
            op = self.fx.get(i, {})
            values = [float(v) for v in op.get("params") or []]
            plain = not op.get("owns") and not op.get("bypassed")
            if op.get("parent") and op["parent"] == track.get("vol"):
                continue
            if i == track.get("vol") and op.get("type") == "eadb" and not op.get("bypassed"):
                continue        # (its level may move)
            if i == track.get("vol") and op.get("type") == "ea" and plain and values[0] > 0.1:
                continue
            if i == track.get("pan") and plain and values == [50.0]:
                continue
            return False
        return True

    def _sends(self, taps: List[Tuple[dict, Optional[NewTrack]]], feeds: Dict[str, NewTrack]):
        """The tracks that play another track: sends"""
        def send(source: str, to: NewTrack, level: float,
                 points: Union[Points, Wave, None] = None):
            fx = Fx("send", f"Send to {to.name}", [("level-db", level)], bus=to)
            self._move(fx, "level-db", points)
            self.made[source].effects.append(fx)
        for t, new in taps:
            name, source, group = t["name"], t["source_id"], t.get("group") or "Main"
            to = new if new is not None else feeds.get(group)
            if source not in self.made or to is None:
                self.left_out.append(f"{name}: what it plays ({source}) or where it goes ({group}) "
                                     f"was left out")
                continue
            level, points = 0.0, None
            if new is None:
                own = NewTrack(0, name)
                self._chain(t, own)
                if own.volume in own.effects:
                    level = own.volume.params["gain-db"]
                    points = own.volume.moves.get("gain-db") or own.volume.waves.get("gain-db")
            send(source, to, level, points)
        for t in self.nama:
            kind, to = t.get("send_type"), t.get("send_id")
            if t["name"] not in self.made or t["name"] == "Main" or kind in (None, "", "null"):
                continue
            target = self.made.get(to) if kind == "track" else None
            if target is not None and target.file is None and target.id:
                send(t["name"], target, 0.0)
            else:
                self.left_out.append(f"{t['name']}: its send to {kind} {to}")

    # -- markers and automations -----------------------------------------

    def _marker(self, time: float, name: str = "", create: bool = True) -> Optional[dict]:
        """The marker at a time (created if there is none)"""
        found = min(self.markers, key=lambda m: abs(m["time"] - time), default=None)
        if found is not None and abs(found["time"] - time) <= SAME_TIME:
            return found
        if not create:
            return None
        marker = {"name": name, "time": time, "automations": []}
        self.markers.append(marker)
        self.created += 1
        return marker

    def _convert_markers(self):
        for name, time in sorted(self.marks, key=lambda m: m[1]):
            if name in self.mark_names:
                name = self.mark_names[name]
                if not name:
                    continue    # (made by mixlab2nama, for a fade)
            self.markers.append({"name": name or "Mark", "time": max(0.0, time), "automations": []})
        if not self.markers or self.markers[0]["time"] > 0:
            self.markers.insert(0, {"name": "Start", "time": 0.0, "automations": []})
        self.created = 0
        for new in self.tracks:
            for fx in new.effects:
                for param, points in fx.moves.items():
                    self._automate(new, fx, param, points)
        if self.created:
            self._note(f"{self.created} markers were added where automations start or end")
        self.markers.sort(key=lambda m: m["time"])
        for k, marker in enumerate(self.markers):
            marker["number"] = k

    def _automate(self, new: NewTrack, fx: Fx, param: str, points: Points):
        """A value's points as steps: each line that is not flat is a step
        whose ramp starts or ends at a marker, one already there if it can"""
        same = [e for e in new.effects if e.effect_id == fx.effect_id]
        title = f"{new.name} {fx.name}"
        taken = set()

        def step(marker: dict, value: float, ramp: float, side: str):
            taken.add(id(marker))
            effect = {"effect_id": fx.effect_id, "params": {param: round(value, 6)}}
            if len(same) > 1:
                effect["instance"] = next(k for k, e in enumerate(same) if e is fx)
            marker["automations"].append({
                "track_id": new.id, "type": "step", "ramp_period": round(ramp, 6), "side": side,
                "effects": [effect]})

        # (time 0 of the project is as early as a marker goes)
        points = bent([(max(0.0, t), v) for t, v in points])
        jumps, ramps = {}, []
        for (t0, v0), (t1, v1) in zip(points, points[1:]):
            if t1 - t0 <= SAME_TIME:
                if v1 != v0:
                    jumps[t0] = v1
            elif v1 != v0:
                ramps.append((t0, t1, v1))
        for t, value in jumps.items():
            step(self._marker(t, title), value, 0.0, "after")
        for t0, t1, value in ramps:
            if any(abs(t - t0) <= SAME_TIME for t in jumps):
                t0 = min(t0 + AFTER_JUMP, (t0 + t1) / 2)
                start = None
            else:
                start = self._marker(t0, create=False)
            end = self._marker(t1, create=False)
            if start is not None and id(start) not in taken:
                step(start, value, t1 - start["time"], "after")
            elif end is not None and id(end) not in taken:
                step(end, value, end["time"] - t0, "before")
            elif end is None and start is not None:
                step(self._marker(t1, title), value, t1 - t0, "before")
            else:
                # (away from the marker already used)
                if start is not None:
                    t0 = min(t0 + AFTER_JUMP, (t0 + t1) / 2)
                step(self._marker(t0, title), value, t1 - t0, "after")

    # -- the whole -------------------------------------------------------

    def convert(self) -> dict:
        """The MixLab project, as its file's data"""
        self._convert_tracks()
        if len(self.tracks) < 2:
            raise NamaError(f"Nothing to convert: no track of {self.directory} has a recording")
        self._convert_markers()
        self.notes.append("MixLab's master limiter is set to 0 dB: Nama has none")
        return {
            "format": "mixlab-project", "version": 2,
            "project": {"name": self.directory.name, "sample_rate": self.rate or 48000},
            "tracks": [t.data() for t in self.tracks],
            "markers": self.markers}


def print_notes(conversion):
    """What the project made does not have as it was"""
    for title, lines in (("Different", conversion.notes), ("Left out", conversion.left_out)):
        if lines:
            print(f"\n{title}:")
            for line in lines:
                print(f"- {line}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="nama2mixlab", description="Make a MixLab project from a Nama project. The Nama "
        "project is only read; the MixLab project plays the same audio files, where they are. "
        "Experimental: listen to the result before relying on it.")
    parser.add_argument("project", help="the Nama project's directory, such as ~/nama/my_song")
    parser.add_argument("-o", "--output", metavar="FILE",
                        help="the project file to write (NAME.mixlab in the current directory)")
    parser.add_argument("--force", action="store_true", help="write over a file already there")
    parser.add_argument("--presets", metavar="FILE", action="append", default=[],
                        help="a file of ecasound effect presets, besides ecasound's own and "
                        "~/.ecasound/effect_presets")
    args = parser.parse_args(argv)
    directory = Path(args.project).expanduser().absolute()
    output = Path(args.output).expanduser() if args.output else Path(directory.name + ".mixlab")
    if output.exists() and not args.force:
        print(f"{output} is already there (--force writes over it)", file=sys.stderr)
        return 1
    from .project import Project
    try:
        converter = Converter(directory, tuple(args.presets) + PRESET_FILES)
        project = Project.from_data(converter.convert(), output.absolute())
        project.save(output.absolute())
    except (NamaError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    print(f"{output}: {len(project.tracks)} tracks, {len(project.markers)} markers")
    print_notes(converter)
    return 0


if __name__ == "__main__":
    sys.exit(main())
