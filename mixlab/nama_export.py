# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Make a Nama project from a MixLab project.

    mixlab2nama [options] PROJECT.mixlab DIRECTORY            (MixLab installed)
    tools/mixlab2nama [options] PROJECT.mixlab DIRECTORY      (in the source tree)

DIRECTORY is the Nama project to create, in Nama's own directory:
~/nama/my_song for "nama my_song".  The MixLab project is only read.  Its
audio files are copied to WAV, which Nama needs.

What has no equivalent in Nama is left out, and listed at the end.
"""

# How it works: MixLab's Project gives the tracks, and each value's
# envelope as the engine plays it: scenes, stretches, steps and links are
# all in it, and so is what envelope sends do (movements.py).  The envelopes
# become ecasound controllers (klg, or kos for a sine).  Nama's state
# is written as Nama saves it (State.json, see nama_import.py).
#
# Nama does not make up for the delays of its mix, where MixLab does: a
# track that goes through a bus, or that has a send, comes one buffer later
# for each, and an effect may add its own.  The files of such a track are
# read that much ahead instead.  mixlab.json, in the Nama project, says by
# how much, with the names MixLab had: nama2mixlab undoes it.

import argparse
import json
import math
import re
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .effects import effect_info
from .fades import FADE_IN, FADE_IDS, envelope
from .movements import MOST_POINTS, Sine, write_in
from .nama_import import LINEAR, SIDE_FILE, NamaError, Points, ladspa_plugin
from .project import Project, Track
from .services import envelope_points

# Two points at the same time are put this far apart (seconds): ecasound
# draws a line between any two
JUMP = 0.001

# ecasound reads a controller in a time that grows as the cube of its points:
# half a second for 100, 15 s for 1000.  A volume's are shared among several,
# which add up; others have no more than MOST_POINTS
POINTS_EACH = 100

# Names Nama has uses for
RESERVED = {"main", "mixdown", "eq", "low", "mid", "high", "boost", "midi", "nama", "rtm", "rmd",
            "rtmidi", "here"}

FAT1 = "lv2:http://gareus.org/oss/lv2/fat1"
LSP = "http://lsp-plug.in/plugins/"
NOTES = ("A", "A#", "B", "C", "C#", "D", "D#", "E", "F", "F#", "G", "G#")
# Autotalent's delay when its mix is dry (frames), measured at 48 kHz; what
# it corrects comes about 10 later
AUTOTALENT_DELAY = 2045
# The place of its mix among its values
MIX = 26


def nama_name(name: str, taken: set) -> str:
    """A name as Nama takes them, not among those taken (added to them)"""
    base = re.sub(r"_+", "_", re.sub(r"[^a-z0-9]+", "_", name.lower())).strip("_") or "track"
    if not base[0].isalpha():
        base = "t_" + base
    result, n = base, 1
    while result in taken or result in RESERVED:
        n += 1
        result = f"{base}_{n}"
    taken.add(result)
    return result


class Op:
    """An ecasound chain operator: its values, and the points of those that
    move, by position"""

    def __init__(self, kind: str, values: List[float], name: str = "", enabled: bool = True,
                 moves: Optional[Dict[int, Points]] = None, delay: int = 0,
                 sine: Optional[Sine] = None):
        self.kind, self.values, self.name, self.enabled = kind, list(values), name, enabled
        self.moves = {k: p for k, p in (moves or {}).items() if p}
        self.delay = delay          # (frames)
        self.sine = sine            # (its first value's, instead of points)


class Chain:
    """What a Nama track is made from"""

    def __init__(self, name: str, title: str):
        self.name, self.title = name, title
        self.ops: List[Op] = []
        self.volume, self.pan = Op("eadb", [0.0]), Op("epp", [50.0])
        self.fades: List[Tuple[str, float, float]] = []     # (in or out, from, to)
        self.group = "Main"
        self.track: Optional[Track] = None
        self.source: Optional[str] = None                   # the track it plays (a send)
        self.bus = False
        self.off = False


class Exporter:
    def __init__(self, project: Project, buffer: int = 1024):
        self.project, self.buffer = project, buffer
        self.rate = project.sample_rate
        self.left_out: List[str] = []
        self.notes: List[str] = []
        self.taken: set = set()
        self.chains: List[Chain] = []
        self.by_id: Dict[int, Chain] = {}
        self.presets: Dict[str, str] = {}
        self.wavs: Dict[str, Tuple[str, str]] = {}      # a file: its name in Nama, its path
        self.effects: List[dict] = []
        self.marks: List[dict] = []
        self.mark_names: Dict[str, str] = {}
        self.late = 0.0                 # (that of the track being written, in seconds)
        self.delays: Dict[str, float] = {}
        self.effect_names: Dict[str, str] = {}
        self.sines: Dict[int, Sine] = {}        # (by the parameter's id)
        self.active: set = set()                # (envelope sends, by their id)

    def note(self, text: str):
        if text not in self.notes:
            self.notes.append(text)

    def leave(self, text: str):
        if text not in self.left_out:
            self.left_out.append(text)

    # -- effects ---------------------------------------------------------

    def _op(self, chain: Chain, effect) -> Optional[Op]:
        """An effect as an ecasound operator (None: left out)"""
        kind, title = effect.effect_id, chain.title
        params = effect.engine_parameters
        value = {p.name: float(p._base_value) for p in params}
        points = {p.name: envelope_points(p) for p in params}
        first = params[0] if params else None
        enabled = effect.enabled
        on = effect.on_parameter
        if on is not None:
            if on.envelope and kind != FAT1:
                self.leave(f"{title}: turning {effect.name} on and off along the song")
            elif on._base_value < 0.5:
                enabled = False

        def simple(code: str, scale: float = 1.0) -> Op:
            moved = [(t, v * scale) for t, v in points[first.name] or []]
            sine = self.sines.get(id(first))
            if sine is not None:
                sine = sine._replace(low=sine.low * scale, high=sine.high * scale)
            return Op(code, [value[first.name] * scale], effect.name, enabled, {0: moved},
                      sine=sine)
        codes = {"gain": ("eadb", 1.0), "pan": ("epp", 1.0), "amplitude": ("ea", 100.0),
                 "lowpass": ("efl", 1.0), "highpass": ("efh", 1.0), "clip": ("eal", 1.0)}
        if kind in codes:
            return simple(*codes[kind])
        if kind == "time-delay" and value[first.name] >= 0 and not points[first.name]:
            return Op("el:delay_n", [2.0, value[first.name] / 1000, 0.0], effect.name, enabled)
        if kind in ("limiter", "truepeak-limiter"):
            self.note(f"{title}: the {effect.name.lower()} is replaced by fastLookaheadLimiter, "
                      f"which limits samples and not true peaks")
            return Op("el:fastLookaheadLimiter",
                      [0.0, value["ceiling-db"], max(0.01, value["release-ms"] / 1000), 0.0, 0.0],
                      effect.name, enabled)
        if kind.startswith("ladspa:"):
            return self._ladspa(chain, effect, kind[7:], value, points, enabled)
        if kind.startswith("lv2:" + LSP + "lv2/"):
            # (LSP's plugins come in both forms, the same inside)
            label = LSP + "ladspa/" + kind.rsplit("/", 1)[1]
            if ladspa_plugin(label) is not None:
                return self._ladspa(chain, effect, label, value, points, enabled)
        if kind == FAT1:
            return self._autotalent(chain, effect, value, points, enabled)
        if kind == "lv2:http://calf.sourceforge.net/plugins/Deesser":
            self.note(f"{title}: {effect.name} (Calf Deesser) is replaced by tap_deesser: it does "
                      f"not sound the same")
            return Op("el:tap_deesser", [20 * math.log10(max(1e-4, value.get("Threshold", 0.125))),
                                         min(16000.0, max(2000.0, value.get("Peak", 6000.0))),
                                         0.0, 0.0, 0.0], effect.name, enabled)
        self.leave(f"{title}: the effect {effect.name} ({kind})")
        return None

    def _ladspa(self, chain: Chain, effect, label: str, value: dict, points: dict,
                enabled: bool) -> Optional[Op]:
        plugin = ladspa_plugin(label)
        if plugin is None:
            self.leave(f"{chain.title}: the effect {effect.name}: its plugin {label} is not "
                       f"installed here, or does not load")
            return None
        ports = plugin[2]
        info = effect_info("ladspa:" + label)
        inputs = [k for k, (_, is_input) in enumerate(ports) if is_input]
        values, moves = [0.0] * len(ports), {}

        def plain(name: str) -> str:
            return re.sub(r" \([^()]*\)$", "", name).lower()
        given = {plain(n): n for n in value}
        for n, k in enumerate(inputs):
            known = info.params[n] if info is not None and n < len(info.params) else None
            name = known.name if known is not None else ports[k][0]
            source = name if name in value else given.get(plain(name))
            if plain(name) == "bypass" and "Enabled" in value:
                values[k] = 0.0 if value["Enabled"] >= 0.5 else 1.0
            elif source is None:
                values[k] = known.default if known is not None else 0.0
            else:
                values[k] = value[source]
                if points[source]:
                    moves[k] = points[source]
        if "://" not in label:
            return Op("el:" + label, values, effect.name, enabled, moves)
        # (Nama does not know a plugin named by an address: ecasound does,
        # as a preset)
        if moves:
            self.leave(f"{chain.title}: the automation of {effect.name}")
        preset = nama_name(f"{chain.name}_{effect.name}", set())
        n = 1
        while preset in self.presets:
            n += 1
            preset = nama_name(f"{chain.name}_{effect.name}_{n}", set())
        self.presets[preset] = f"-el:{label}," + ",".join(f"{v:.9g}" for v in values)
        self.effect_names[preset] = effect.name
        return Op("pn:" + preset, [], "", enabled)

    def _autotalent(self, chain: Chain, effect, value: dict, points: dict, enabled: bool) -> Op:
        """fat1 (LV2 only) as Autotalent: the pitch, the scale's notes, the
        correction and the shift"""
        self.note(f"{chain.title}: {effect.name} (fat1) is replaced by autotalent: it does not "
                  f"sound the same")

        def note(v: float) -> float:
            # (the plugin wants whole numbers and takes up to 1.1: a
            # controller's 1 may come as 0.9999999)
            return 1.05 if v >= 0.5 else -1.05
        values = ([value.get("Tuning", 440.0), 0.0, 0.0] + [note(value.get(n, 1.0)) for n in NOTES]
                  + [value.get("Correction", 1.0), value.get("Filter", 0.1),
                     value.get("Offset", 0.0), 0, 0, 5, 0, 0, 0, 0, 0, 1, 0, 0, 0])
        moves = {}
        for name, moved in points.items():
            if not moved:
                continue
            if name in NOTES:
                moves[3 + NOTES.index(name)] = [(t, note(v)) for t, v in moved]
            elif name in ("Correction", "Filter", "Offset"):
                moves[15 + ("Correction", "Filter", "Offset").index(name)] = moved
            else:
                self.leave(f"{chain.title}: the automation of {name} of {effect.name}")
        on = effect.on_parameter
        if on is not None:
            # (its mix, dry to wet, turns it on and off)
            moves[MIX], values[MIX] = envelope_points(on), float(on._base_value)
            enabled = effect.enabled
        return Op("el:autotalent", values, effect.name, enabled, moves,
                  AUTOTALENT_DELAY if enabled else 0)

    # -- tracks ----------------------------------------------------------

    def _new(self, title: str) -> Chain:
        chain = Chain(nama_name(title, self.taken), title)
        self.chains.append(chain)
        return chain

    def _fill(self, chain: Chain, effects: list, sends: List[Tuple[Chain, object, float]]):
        """A chain's operators, from effects in their order.  A send in the
        middle takes the sound at the chain's end: what lies between, when
        it is a plain gain, is taken off its level"""
        kept = []
        for k, effect in enumerate(effects):
            if effect.effect_id in FADE_IDS:
                self._fade(chain, effect, all(e.effect_id in LINEAR or e.effect_id in FADE_IDS
                                              for e in effects[:k]))
                continue
            if effect.is_send:
                self._send(chain, effect, effects[k + 1:], sends)
                continue
            if effect.effect_id == "envelope-send":
                if id(effect) in self.active:
                    self.note(f"{chain.title}: what {effect.name} moves is automated instead: it "
                              f"no longer follows the sound")
                continue
            op = self._op(chain, effect)
            if op is not None:
                kept.append((op, effect))
        # Nama's volume and pan end the chain: MixLab's own go there when
        # what lies between lets them; else they stay where they are, as
        # effects, and Nama's are neutral
        for wanted, attribute in (("gain", "volume"), ("pan", "pan")):
            own = next((k for k, (_, e) in enumerate(kept)
                        if e.effect_id == wanted and e.is_builtin), None)
            if own is not None and all(e.effect_id in LINEAR for _, e in kept[own + 1:]):
                setattr(chain, attribute, kept.pop(own)[0])
        chain.ops = [op for op, _ in kept]

    def _fade(self, chain: Chain, effect, early: bool):
        """A fade: Nama's own when it is a straight line; else the points of
        an amplitude"""
        values = {p.name: float(p._base_value) for p in effect.parameters}
        length, curve = values["length-ms"] / 1000, round(values["curve"])
        rises = effect.effect_id == FADE_IN
        time = values["starts-at" if rises else "ends-at"]
        if not effect.enabled:
            self.leave(f"{chain.title}: {effect.name}, which is bypassed")
        elif length > 0 and curve != 0:
            points = [(t, 100 * v) for t, v in envelope(effect)]
            chain.track_ops = getattr(chain, "track_ops", []) + [Op("ea", [100.0], effect.name,
                                                                    True, {0: points})]
        else:
            chain.fades.append(("in" if rises else "out",) +
                               ((time, time + length) if rises else (time - length, time)))
        if not early and length > 0:
            self.note(f"{chain.title}: {effect.name} comes before the effects, not after")

    def _send(self, chain: Chain, effect, after: list, sends: list):
        bus = effect.target_id
        if effect.moves is not None:
            self.leave(f"{chain.title}: {effect.name} (Nama has no sidechain inputs)")
            return
        level = effect.parameters[0]
        taken_off, exact = 0.0, not level.envelope
        for e in after:
            if e.effect_id in FADE_IDS or e.is_send or e.effect_id == "envelope-send" \
                    or not e.enabled:
                continue
            p = e.parameters[0]
            if e.effect_id == "gain" and not p.envelope:
                taken_off += p._base_value
            elif e.effect_id == "amplitude" and not p.envelope and p._base_value > 0:
                taken_off += 20 * math.log10(p._base_value)
            elif not (e.effect_id == "pan" and p._base_value == 50 and not p.envelope):
                exact = False
        if not effect.enabled:
            self.leave(f"{chain.title}: {effect.name}, which is bypassed")
            return
        if bus is None or bus not in self.by_id:
            return
        if not exact and not level.envelope:
            self.note(f"{chain.title}: {effect.name} takes the sound at the end of the chain")
        sends.append((chain, self.by_id[bus], level, taken_off))

    def _collect(self):
        project = self.project
        master = Chain("Main", "Master")
        self.chains.append(master)
        self.taken.add("Main")
        self.by_id[0] = master
        used = {id(project.output_of(t)) for t in project.all_tracks()}
        for track in project.tracks:
            if track.is_bus and track.output_nowhere and id(track) not in used:
                continue        # (not heard: what it moves is automated)
            chain = self._new(track.name)
            chain.track, chain.bus, chain.off = track, track.is_bus, bool(track.mute)
            self.by_id[track.track_id] = chain
        sends: list = []
        for track in project.all_tracks():
            chain = self.by_id.get(track.track_id)
            effects = track.effects
            if chain is None:
                for e in effects:
                    if id(e) in self.active:
                        self.note(f"{track.name}: what its {e.name} moves is automated instead")
                continue
            if track.is_mix:
                left = [e for e in effects if e.is_send]
                for e in left:
                    self.leave(f"Master: {e.name}")
                effects = [e for e in effects if not e.is_send]
            else:
                if track.is_monitor:
                    chain.off = True
                    self.note(f"{track.name}: a monitor track: off, its input to choose")
                if track.output_id is not None and track.output_id in self.by_id:
                    chain.group = self.by_id[track.output_id].name
                elif track.output_device is not None or track.output_stem or track.output_nowhere:
                    chain.off = True
                    self.leave(f"{track.name}: its output of its own (it does not go to the mix): "
                               f"it is off")
            self._fill(chain, effects, sends)
            chain.ops += getattr(chain, "track_ops", [])
        for source, bus, level, taken_off in sends:
            tap = self._new(f"{source.title} to {bus.title}")
            tap.source, tap.group = source.name, bus.name
            points = [(t, v - taken_off) for t, v in envelope_points(level) or []]
            sine = self.sines.get(id(level))
            if sine is not None:
                sine = sine._replace(low=sine.low - taken_off, high=sine.high - taken_off)
            tap.volume = Op("eadb", [level._base_value - taken_off], moves={0: points}, sine=sine)

    # -- time ------------------------------------------------------------

    def _delay(self, chain: Chain) -> int:
        """How late a track's sound comes to the mix (frames), next to a
        plain one's"""
        by_name = {c.name: c for c in self.chains}
        total, seen = 0, set()
        while chain is not None and chain.name != "Main" and chain.name not in seen:
            seen.add(chain.name)
            total += sum(op.delay for op in chain.ops)
            if any(c.source == chain.name for c in self.chains):
                total += self.buffer
            if chain.group != "Main":
                total += self.buffer
            chain = by_name.get(chain.group)
        return total

    def _place(self, chain: Chain, data: dict, length: float):
        """What a file track plays of its file, and when"""
        late = self._delay(chain) / self.rate
        offset = chain.track.offset
        starts = [a for kind, a, _ in chain.fades if kind == "in"]
        ends = [b for kind, _, b in chain.fades if kind == "out"]
        start, end = max([offset, 0.0] + starts), min([offset + length] + ends)
        if end <= start:
            chain.off = True
            self.note(f"{chain.title}: nothing of it plays: off")
            return
        # (the file's time at the project's time t is t - offset; the
        # sound is wanted that much earlier)
        at = start - late
        source = start - offset
        if at < 0:
            source, at = source - at, 0.0
        if source > 0.5e-6 or end < offset + length - 0.5e-6:
            data["region_start"] = f"{source:.6f}"
            data["region_end"] = f"{end - offset:.6f}" if end < offset + length - 0.5e-6 else "END"
        if at > 0.5e-6:
            data["playat"] = f"{at:.6f}"

    @staticmethod
    def _fades(chain: Chain) -> List[Op]:
        """A track's straight fades, as amplitudes that move.  Not Nama's
        own fades: Nama 2.003 has the controller of a fade move the copy of
        a mono file to the right channel too, which silences that channel"""
        ramps = [[(start, 0.0), (end, 100.0)] if kind == "in" else [(start, 100.0), (end, 0.0)]
                 for kind, start, end in chain.fades if end > start]
        ramps.sort()
        if len(ramps) == 2 and ramps[0][1][1] == ramps[1][0][1] == 100 \
                and ramps[0][1][0] < ramps[1][0][0]:
            ramps = [ramps[0] + ramps[1]]
        return [Op("ea", [100.0], "fade", moves={0: points}) for points in ramps]

    # -- writing ---------------------------------------------------------

    def _effect(self, n: int, op: Op, owner: str = "") -> str:
        points = op.moves.get(0)
        if op.kind == "eadb" and points and op.sine is None and len(points) > POINTS_EACH:
            # (each goes from 0 to where the next one starts, and stays)
            for k in range(POINTS_EACH, len(points) - 1, POINTS_EACH):
                part = points[k:k + POINTS_EACH + 1]
                self._effect(n, Op("eadb", [0.0], f"{op.name or 'Volume'} moves", op.enabled,
                                   {0: [(t, v - part[0][1]) for t, v in part]}))
            op = Op(op.kind, op.values, op.name, op.enabled, {0: points[:POINTS_EACH + 1]})
        identity = self._identity(len(self.effects))
        fx = {"class": "Audio::Nama::Effect", "id": identity, "type": op.kind, "chain": str(n),
              "params": [f"{v:.9g}" for v in op.values], "owns": [], "display": "scale"}
        if op.name and not op.kind.startswith("pn:"):
            fx["surname"] = nama_name(op.name, set())
            self.effect_names[fx["surname"]] = op.name
        if not op.enabled:
            fx["bypassed"] = 1
        self.effects.append(fx)
        self.chain_ids.append(identity)
        if op.sine is not None:
            # (its sound is ahead of the mix; a phase of 1 is half a wave)
            sine = op.sine
            phase = (sine.phase / 180 + 2 * sine.freq * self.late) % 2.0
            fx["params"][0] = f"{(sine.low + sine.high) / 2:.9g}"
            self._controller(n, fx, "kos", ["1", f"{sine.low:.9g}", f"{sine.high:.9g}",
                                            f"{sine.freq:.9g}", f"{phase:.9g}"])
        for position, points in op.moves.items():
            if op.sine is not None and position == 0:
                continue
            if len(points) > MOST_POINTS and op.kind != "eadb":
                self.leave(f"{op.name}: its automation moves too much for ecasound "
                           f"({len(points)} points)")
                continue
            low, high = min(v for _, v in points), max(v for _, v in points)
            fx["params"][position] = f"{points[0][1]:.9g}"
            if high - low < 1e-9:
                continue
            flat: List[str] = []
            last = -1.0
            for t, v in points:
                # (its sound is ahead of the mix: so are its changes)
                t = max(0.0, t - self.late) if t > 0 else 0.0
                t = max(t, last + JUMP) if last >= 0 else t
                last = t
                flat += [f"{t:.6f}", f"{(v - low) / (high - low):.9g}"]
            self._controller(n, fx, "klg", [str(position + 1), f"{low:.9g}", f"{high:.9g}",
                                            str(len(points))] + flat)
        return identity

    def _controller(self, n: int, fx: dict, kind: str, params: List[str]):
        """What moves a value of an effect"""
        child = self._identity(len(self.effects))
        self.effects.append({
            "class": "Audio::Nama::Effect", "id": child, "type": kind, "chain": str(n),
            "parent": fx["id"], "owns": [], "display": "scale", "params": params})
        fx["owns"].append(child)
        self.chain_ids.append(child)

    @staticmethod
    def _identity(n: int) -> str:
        """Nama's names of effects: A to Z, AA..."""
        text = ""
        n += 1
        while n:
            n, k = divmod(n - 1, 26)
            text = chr(65 + k) + text
        return text

    def _wav(self, chain: Chain, path: str) -> str:
        """The name of a track's file in Nama (one for all the tracks
        that play it)"""
        if path not in self.wavs:
            users = sum(1 for t in self.project.file_tracks if t.file == chain.track.file)
            name = chain.name if users == 1 else nama_name(Path(path).stem, self.taken)
            self.wavs[path] = (name, path)
        return self.wavs[path][0]

    def export(self) -> Tuple[dict, dict, dict]:
        """(State.json, Aux.json, mixlab.json)"""
        import soundfile
        self.sines, active, left = write_in(self.project)
        self.active = {id(e) for e in active}
        for track, effect, param, why in left:
            self.leave(f"{track.name}: {effect.name} {param.name}: {why}")
        self._collect()
        tracks, buses = [], []
        base = self.project.filepath.parent if self.project.filepath else Path.cwd()
        for marker in self.project.markers:
            name = nama_name(marker.name, self.taken)
            self.mark_names[name] = marker.name
            self.marks.append({"class": "Audio::Nama::Mark", "name": name,
                               "time": f"{marker.time:.6f}"})
        order = [self.chains[0]] + [None] + self.chains[1:]
        for n, chain in enumerate(order, 1):
            if chain is None:
                tracks.append({"class": "Audio::Nama::MixDownTrack", "name": "Mixdown", "n": "2",
                               "group": "Mixdown", "input_channels": 2, "ops": [], "rw": "OFF",
                               "source_type": "track", "source_id": "Main",
                               "send_type": "soundcard", "send_id": 1, "vol": None, "pan": None})
                continue
            self.chain_ids: List[str] = []
            data = {"class": "Audio::Nama::Track", "name": chain.name, "n": str(n),
                    "group": chain.group, "input_channels": 2, "modifiers": "", "looping": None,
                    "old_vol_level": None, "send_type": None, "send_id": None}
            track = chain.track
            if n == 1:
                data.update({"class": "Audio::Nama::SimpleTrack", "group": "Null", "rw": "MON",
                             "source_type": "bus", "source_id": "Main",
                             "send_type": "soundcard", "send_id": 1})
            elif chain.source is not None:
                data.update(rw="MON", source_type="track", source_id=chain.source)
            elif chain.bus:
                data.update(rw="MON", source_type="bus", source_id=chain.name)
                buses.append({"class": "Audio::Nama::SubBus", "name": chain.name,
                              "send_type": "track", "send_id": chain.name})
            else:
                data.update(rw="PLAY", source_type="soundcard", source_id="1")
                if track.file is not None:
                    path = str((base / track.file).resolve())
                    info = soundfile.info(path)
                    if info.samplerate != self.rate:
                        self.leave(f"{chain.title}: its file is at {info.samplerate} Hz, not the "
                                   f"project's {self.rate}: Nama does not resample it")
                        chain.off = True
                    wav = self._wav(chain, path)
                    data["input_channels"] = info.channels
                    if wav != chain.name:
                        data["target"] = wav
                    self._place(chain, data, info.frames / info.samplerate)
            if chain.off:
                data["rw"] = "OFF"
            self.late = self._delay(chain) / self.rate
            if self.late and n > 1:
                self.delays[chain.name] = round(self.late, 6)
            for op in self._fades(chain):
                self._effect(n, op)
            for op in chain.ops:
                self._effect(n, op)
            data["pan"] = self._effect(n, chain.pan)
            data["vol"] = self._effect(n, chain.volume)
            data["ops"] = self.chain_ids
            tracks.append(data)
        self.marks.sort(key=lambda m: float(m["time"]))
        state = {"tracks_data": tracks, "bus_data": buses, "effects_data": self.effects,
                 "marks_data": self.marks, "fade_data": [], "inserts_data": [], "edit_data": [],
                 "fx": {"applied": None, "params": None, "params_log": None}}
        aux = {"this_track_name": "Main", "fx": {"id_counter": self._identity(len(self.effects))},
               "project": {"sample_rate": str(self.rate)}}
        names = {c.name: c.title for c in self.chains[1:]}
        side = {"delays": self.delays, "names": names, "marks": self.mark_names,
                "effects": self.effect_names}
        if any(c.source for c in self.chains):
            late = 1000 * self.buffer / self.rate
            self.note(f"What goes through a send comes {late:.0f} ms later than in MixLab")
        return state, aux, side


def write_wav(source: str, target: Path):
    """An audio file as a WAV that ecasound reads: 24 bits (16 if it has no
    more), with the plain header"""
    import soundfile
    with soundfile.SoundFile(source) as f:
        subtype = "PCM_16" if f.subtype in ("PCM_16", "PCM_S8", "PCM_U8") else "PCM_24"
        size = f.frames * f.channels * (2 if subtype == "PCM_16" else 3)
        if size >= 2 ** 32 - 4096:
            raise NamaError(f"{source} is too long for a WAV file")
        if target.exists():
            if soundfile.info(str(target)).frames == f.frames:
                return          # (there from an earlier run)
        part = target.with_suffix(".part")
        try:
            with soundfile.SoundFile(str(part), "w", f.samplerate, f.channels, subtype,
                                     format="WAV") as out:
                for block in f.blocks(1 << 18, dtype="int32"):
                    out.write(block)
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="mixlab2nama", description="Make a Nama project from a MixLab project, which is only "
        "read. Its audio files are copied to WAV, which Nama needs. Experimental: listen to "
        "the result before relying on it.")
    parser.add_argument("project", help="the MixLab project file")
    parser.add_argument("directory", help="the Nama project to create, such as ~/nama/my_song")
    parser.add_argument("--force", action="store_true",
                        help="write over the Nama project already there")
    parser.add_argument("--buffer", type=int, default=1024, metavar="FRAMES",
                        help="Nama's buffer size when it mixes down (ecasound_buffersize, "
                        "nonrealtime, in its .namarc; 1024): the delay of each bus and send")
    args = parser.parse_args(argv)
    directory = Path(args.directory).expanduser().absolute()
    state_file = directory / "State.json"
    if state_file.exists() and not args.force:
        print(f"{directory} is already a Nama project (--force writes over it)", file=sys.stderr)
        return 1
    try:
        project = Project.load(Path(args.project).expanduser())
        errors = project.validate_track_files()
        if errors:
            raise NamaError("\n".join(errors))
        exporter = Exporter(project, args.buffer)
        state, aux, side = exporter.export()
        wavs = directory / ".wav"
        wavs.mkdir(parents=True, exist_ok=True)
        from concurrent.futures import ThreadPoolExecutor
        print(f"writing {len(exporter.wavs)} WAV files", file=sys.stderr)
        with ThreadPoolExecutor(4) as pool:
            for _ in pool.map(lambda w: write_wav(w[1], wavs / f"{w[0]}_1.wav"),
                              exporter.wavs.values()):
                pass
        for name, data in (("State.json", state), ("Aux.json", aux), (SIDE_FILE, side)):
            (directory / name).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n",
                                          encoding="utf-8")
        if exporter.presets:
            (directory / "effect_presets").write_text(
                "".join(f"{k} = {v}\n" for k, v in exporter.presets.items()))
    except (NamaError, OSError, ValueError) as e:
        print(e, file=sys.stderr)
        return 1
    except RuntimeError as e:
        print(f"What envelope sends do could not be measured (files of its own in "
              f"{tempfile.gettempdir()}, or in TMPDIR): {e}", file=sys.stderr)
        return 1
    print(f"{directory}: {len(exporter.chains)} tracks, {len(state['marks_data'])} marks")
    print(f"\nIn Nama's .namarc, the sample rate must be {project.sample_rate}.")
    if exporter.presets:
        print(f"Add {directory / 'effect_presets'}\nto ~/.ecasound/effect_presets, and remove "
              f"Nama's .effects_cache.json, before opening the project: {len(exporter.presets)} "
              f"effects are in it.")
    for title, lines in (("Different", exporter.notes), ("Left out", exporter.left_out)):
        if lines:
            print(f"\n{title}:")
            for line in lines:
                print(f"- {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
