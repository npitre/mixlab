# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Controller for MixLab's audio engine (mixengine, in Rust)

* The project model stays here; the engine gets each track's file and
  effect chain (effect ids are the engine's: see mixlab/effects.py),
  envelopes as (time, value) points, mute states, the buses and where
  each track and bus goes, the track or bus soloed.  The engine's nodes
  are the tracks playing a file, then the buses (`_order`; bus b is node
  number of tracks + b), and effect j of a track is the track's
  effects[j]: an effect the engine cannot load (plugin not installed)
  keeps its place and passes the audio through.

* The transport state comes from the engine (`Engine.state()`), which
  reports what was asked until its audio thread has caught up, then what
  it does, including by itself (stopping at the end of the project or
  when playing backward runs out, going forward when the mix changes).
  While playing, a ticker thread calls `on_tick` regularly (positions,
  meters) and `on_event` when the engine stopped or turned by itself.

* Seeks and loops are immediate and gapless, export runs alongside
  playback, the mix goes through a master limiter, and what was played
  can be played backward.  Exports are FLAC files.  See
  docs/technical/ENGINE_DESIGN.md.

* Output: a PipeWire stream.  `output` names the device to play to: a
  PipeWire sink, by description ("ALSA Default Sink (dmix)") or node name
  ("alsa-sink"), "auto" or "none" (silent, but running at the same pace;
  for tests).  "auto" picks the sink ALSA's default goes to when there is
  one, else PipeWire's default sink.  output_devices() lists the sinks
  (mixlab.py --list-outputs).
"""

import json
import subprocess
import threading
import time
import traceback
from contextlib import contextmanager
from pathlib import Path
from typing import Callable, Dict, List, Optional, Set, Tuple

from .effects import align_parameters
from .logger import get_logger
from .project import SYSTEM_DEFAULT, Effect, EffectParameter, Project, Track, file_key, file_trouble


# The engine's interface this code expects: mixengine's INTERFACE (see
# mixengine/src/python.rs), raised with it
ENGINE_INTERFACE = 36


def import_mixengine():
    try:
        from . import mixengine
    except ImportError as e:
        raise RuntimeError("The mixengine module is not built: run make") from e
    built = getattr(mixengine, "INTERFACE", 0)
    if built != ENGINE_INTERFACE:
        raise RuntimeError(f"The mixengine module built is not this MixLab's (interface "
                           f"{built}, {ENGINE_INTERFACE} expected): run make")
    return mixengine


MP3_MODES = {"320": "320 kbit/s", "256": "256 kbit/s", "192": "192 kbit/s",
             "128": "128 kbit/s", "V0": "variable, about 245 kbit/s (V0)",
             "V2": "variable, about 190 kbit/s (V2)", "V4": "variable, about 165 kbit/s (V4)"}

# Opus: variable around these kbit/s (stereo: transparent from about 128)
OPUS_RATES = {256: "256 kbit/s", 192: "192 kbit/s", 160: "160 kbit/s",
              128: "128 kbit/s", 96: "96 kbit/s", 64: "64 kbit/s"}


# The rates MP3 holds (MPEG-1, 2 and 2.5): none above 48 kHz
MP3_RATES = (8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000)


def export_rate(settings, project_rate: int) -> int:
    """The rate an export is written at: the one chosen (None: the master
    mix's); Opus always at 48 kHz (its own rate: rendered at it, rather
    than libopusenc resampling); MP3 at most 48 kHz (a higher rate: 44.1
    kHz for the multiples of 11025, 48 kHz for the others)"""
    if settings is None:
        return project_rate
    if settings.format == "opus":
        return 48000
    rate = settings.rate or project_rate
    if settings.format == "mp3" and rate > 48000:
        return 44100 if rate % 11025 == 0 else 48000
    return rate


def export_options(settings, project_rate: Optional[int] = None) -> dict:
    """The engine's export arguments for an ExportSettings (None: the
    defaults, the whole mix); its rate if it is not the project's"""
    if settings is None:
        return {}
    options = {'format': settings.format, 'bits': settings.bits,
               'dither': settings.format in ("flac", "wav") and settings.bits == 16
               and settings.dither,
               'level': settings.flac_level, 'mp3': settings.mp3, 'opus': settings.opus}
    if project_rate is not None:
        rate = export_rate(settings, project_rate)
        if rate != project_rate:
            options['rate'] = rate
    if settings.start is not None:
        options['start'] = settings.start.time
    if settings.end is not None:
        options['end'] = settings.end.time
    return options


def describe_format(settings, project_rate: Optional[int] = None) -> str:
    """An export's format in words: "FLAC, 24 bits, level 5"... (its rate
    too when it is not the project's)"""
    if settings is None:
        return "FLAC, 24 bits"
    if project_rate is not None and export_rate(settings, project_rate) != project_rate:
        return f"{describe_format(settings)}, {export_rate(settings, project_rate)} Hz"
    if settings.format == "mp3":
        return f"MP3, {MP3_MODES.get(settings.mp3, settings.mp3)}"
    if settings.format == "opus":
        return f"Opus, {settings.opus} kbit/s"
    if settings.bits == 32:
        return "WAV, 32-bit float"
    text = f"{settings.format.upper()}, {settings.bits} bits"
    if settings.bits == 16:
        text += ", dithered" if settings.dither else ", not dithered"
    if settings.format == "flac":
        text += f", level {settings.flac_level}"
    return text


def describe_export(result: dict) -> str:
    """What an export wrote, in a line: -14.8 LUFS, true peak -1.0 dBTP,
    241 frames clipped (or no frames clipped: said either way); mono
    first when its file is"""
    if result["true_peak"] is None:
        text = "silent"
    else:
        # (loudness: None for a sound too quiet to count, below -70 LUFS)
        lufs = result["loudness"]
        text = (f"{lufs:.1f} LUFS" if lufs is not None else "below -70 LUFS")
        text += f", true peak {result['true_peak']:.1f} dBTP"
    if result["channels"] == 1:
        text = f"mono, {text}"
    clipped = result["clipped"]
    text += (", no frames clipped" if not clipped
             else f", {clipped} frame{'s' if clipped != 1 else ''} clipped")
    stems = result.get("stems") or []
    if stems:
        names = ", ".join(Path(s["path"]).name for s in stems)
        clips = sum(s["clipped"] for s in stems)
        text += (f"; {len(stems)} stem{'s' if len(stems) != 1 else ''}: {names}"
                 + (f" ({clips} frame{'s' if clips != 1 else ''} clipped)" if clips else ""))
    return text


def output_devices() -> List[Dict[str, str]]:
    """PipeWire's playback devices (sinks), in its order: dicts with
    "name" (node name), "description", "label" (the description, or the
    device's short name and profile when the description lacks that
    name: PipeWire's device database may describe a card as another, as
    "Audioengine 2+" speakers as a TaoTronics headset) and "alsa_path"
    (the ALSA device it plays to, if any).  Empty if PipeWire cannot be
    asked (pw-dump)."""
    try:
        out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=10).stdout
        objects = json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    devices = []
    for o in objects:
        props = (o.get("info") or {}).get("props") or {}
        if o.get("type") == "PipeWire:Interface:Node" and props.get("media.class") == "Audio/Sink":
            name = props.get("node.name", "")
            description = props.get("node.description", name)
            nick = props.get("node.nick", "")
            label = description
            if nick and nick.lower() not in description.lower():
                label = " ".join(x for x in (nick, props.get("device.profile.description", "")) if x)
            devices.append({"name": name, "description": description, "label": label,
                            "alsa_path": props.get("api.alsa.path", "")})
    return devices


# The master mix heard nowhere, the devices of their own still playing
# (see choose_device: a PipeWire stream linked to nothing)
SILENT = "\0silent"


# What the engine says when there is no PipeWire to connect to (see
# output.rs)
NO_PIPEWIRE = "PipeWire is not running"
# (and when its library does not even start, client.conf missing)
UNUSABLE_PIPEWIRE = "PipeWire cannot be used (its configuration files are missing?)"


def choose_device(output: str) -> Optional[str]:
    """The PipeWire node to play to for an output setting ("": PipeWire's
    default; None: the silent output, no PipeWire at all, for "none";
    SILENT for "silent")"""
    from .devices import pw_objects
    output = (output or "auto").strip()
    if output == "none":
        return None
    if output == "silent":
        return SILENT
    devices = output_devices()
    if output == "auto":
        for d in devices:
            if d["alsa_path"] == "default":
                return d["name"]
        return ""
    for d in devices:
        if output in (d["name"], d["description"], d.get("label")):
            return d["name"]
    if not devices and not pw_objects():
        raise RuntimeError(NO_PIPEWIRE)
    raise RuntimeError(f"no output device {output!r}; devices: "
                       + ", ".join(d["description"] for d in devices))


# Events the engine causes by itself (on_event)
ENDED = "ended"            # stopped at the end of the project
EXHAUSTED = "exhausted"    # playing backward stopped: nothing cached before
FORWARD = "forward"        # playing backward went forward: the mix changed
NO_OUTPUT = "output"       # stopped: PipeWire is gone
TAKE_ENDED = "take"        # a take that ended by itself (stopped, a seek, a write failed): see take_ended


def input_devices(all_monitors: bool = False) -> List[Dict[str, str]]:
    """PipeWire's capture devices (sources), then what the outputs made
    inputs play (monitored_outputs; all of them if all_monitors): their
    monitors, "<sink>.monitor", to record what plays there.  Dicts with
    "name" (the node to take) and "label".  Empty if PipeWire cannot be
    asked."""
    monitored = None if all_monitors else monitored_outputs()
    try:
        out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=10).stdout
        objects = json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []
    sources, monitors = [], []
    for o in objects:
        props = (o.get("info") or {}).get("props") or {}
        if o.get("type") != "PipeWire:Interface:Node":
            continue
        name = props.get("node.name", "")
        description = props.get("node.description", name)
        if props.get("media.class") == "Audio/Source":
            sources.append({"name": name, "label": description})
        elif props.get("media.class") == "Audio/Sink" and (monitored is None
                                                           or name in monitored):
            monitors.append({"name": f"{name}.monitor", "label": f"What {description} plays"})
    return sources + monitors


# A match's peak: this many frames either side of it are its own; the next
# best elsewhere must be this many times lower (find_offset: unrelated
# sound gives about 1.2, a loop 10 to 40; a room's echo half as strong as
# the direct sound still passes)
PEAK_WIDTH = 48
PEAK_OVER_NEXT = 2.0


# How far from where it should be the noise is looked for, either way
REACH = 24000


def find_offset(got, mix, lead: int, reach: int = REACH):
    """Where a recording of the mix lies in it: `got` should be mix[lead
    + j], it is mix[lead + j + shift]; the shift (frames, within `reach`
    either way), None if nothing matches"""
    import numpy as np
    got = np.asarray(got, dtype=np.float64)
    if got.ndim > 1:
        got = got[:, 0]
    if not len(got) or np.abs(got).max() == 0:
        return None
    mix = np.asarray(mix, dtype=np.float64)
    n = len(got)
    size = 1 << int(np.ceil(np.log2(n + len(mix))))
    corr = np.fft.irfft(np.fft.rfft(mix, size) * np.conj(np.fft.rfft(got, size)), size)
    first, last = max(lead - reach, 0), min(lead + reach, len(mix) - 1)
    if first > last:
        return None
    c = corr[first:last + 1]
    # (either polarity: a path may invert it, a microphone often does)
    k = int(np.argmax(np.abs(c)))
    at = first + k
    # A match: the peak standing well above every other shift (an acoustic
    # loop, an earbud by its microphone, comes back colored and noisy:
    # correlated 0.1 to 0.4 where a cable gives near 1, but its peak is
    # still tens of times the next; unrelated sound gives about 1.2), and
    # somewhat correlated, whatever the level it came back at
    window = mix[at:at + n]
    energy = float(np.dot(got, got)) * float(np.dot(window, window))
    if energy <= 0 or abs(corr[at]) < 0.05 * np.sqrt(energy):
        return None
    others = np.abs(c)
    others[max(k - PEAK_WIDTH, 0):k + PEAK_WIDTH] = 0.0
    if others.max() > 0 and abs(c[k]) < PEAK_OVER_NEXT * others.max():
        return None
    return at - lead


# A noise found among others: its peak this many times the rest's rms
# (find_noise: unrelated sound gives 5 at most over the frames searched)
NOISE_PEAK = 9.0


def find_noise(got, noise, lead: int, reach: int = REACH):
    """As find_offset, for white noise played while other noises are, some
    of them much louder: every frequency of what was recorded counts the
    same (whitened), so that the room, the devices' own response and a
    louder output matter less.  `got` should be noise[lead + j]."""
    import numpy as np
    got = np.asarray(got, dtype=np.float64)
    if got.ndim > 1:
        got = got[:, 0]
    if not len(got) or np.abs(got).max() == 0:
        return None
    noise = np.asarray(noise, dtype=np.float64)
    size = 1 << int(np.ceil(np.log2(len(got) + len(noise))))
    spectrum = np.fft.rfft(got, size)
    spectrum /= np.abs(spectrum) + 1e-12
    f = np.arange(len(spectrum)) / size         # (of the rate: 240 Hz to 12 kHz at 48 kHz)
    spectrum[(f < 0.005) | (f > 0.25)] = 0
    corr = np.abs(np.fft.irfft(np.fft.rfft(noise, size) * np.conj(spectrum), size))
    first, last = max(lead - reach, 0), min(lead + reach, len(noise) - 1)
    if first > last:
        return None
    c = corr[first:last + 1]
    k = int(np.argmax(c))
    others = np.concatenate([c[:max(k - PEAK_WIDTH, 0)], c[k + PEAK_WIDTH:]])
    if not len(others) or c[k] < NOISE_PEAK * np.sqrt(np.mean(others ** 2)):
        return None
    return first + k - lead


@contextmanager
def _work_folder():
    """A temporary folder for a measurement, removed at its end, or when
    MixLab quits meanwhile (its thread is not waited for)"""
    import atexit
    import shutil
    import tempfile
    work = Path(tempfile.mkdtemp(prefix="mixlab-latency-"))

    def remove():
        shutil.rmtree(work, ignore_errors=True)
    atexit.register(remove)
    try:
        yield work
    finally:
        remove()
        atexit.unregister(remove)


def measure_together(outputs: List[str], input: str, rate: int = 48000,
                     level_db: float = -20.0,
                     progress: Optional[Callable[[int, Dict[str, Optional[int]]], None]] = None
                     ) -> Tuple[Dict[str, int], Set[str]]:
    """Several outputs heard at once by one microphone, each playing a
    noise of its own from one engine: the frames to move takes by through
    each (as measure_input_offset), those not heard left out; and the
    outputs heard, but never steadily.  Found in
    the same recordings, their differences are the real ones of that start
    (two microphones agree within 0.1 ms); each measured alone, from a
    start of its own, they were up to 4 ms off.  (The next start may
    differ: see docs/technical/DEVICES_DESIGN.md.)  With some not heard,
    all once more, those 10 dB louder.  Plays sound; blocks for twice
    MAX_SECONDS at most.  progress(seconds, each one's shift or
    None) after each piece."""
    levels = {o: level_db for o in outputs}
    found, drifting = _together_once(levels, input, rate, progress)
    missing = [o for o in outputs if o not in found and o not in drifting]
    if missing:
        louder = {o: level_db + (10 if o in missing else 0) for o in outputs}
        again, unsteady = _together_once(louder, input, rate, progress)
        # (another start, not to be mixed with the first: the second only
        # if it lost none)
        if set(again) >= set(found):
            found = again
        drifting = set(drifting) | set(unsteady)
    return found, set(drifting) - set(found)


def _together_once(levels: Dict[str, float], input: str, rate: int, progress):
    """({output: the shift it settled at}, those found but never settled)"""
    global last_heard_db
    import time as _time
    import numpy as np
    import soundfile as sf
    from . import mixengine
    outputs = list(levels)
    last_heard_db = None
    shifts: Dict[str, List[Optional[int]]] = {o: [] for o in outputs}
    peak = 0.0
    take = None
    with _work_folder() as work:
        noises, files = {}, []
        for i, (output, level) in enumerate(levels.items()):
            noises[output] = (np.random.default_rng(7 + i).standard_normal(
                int(rate * (WAKE_SECONDS + MAX_SECONDS + PIECE_SECONDS + 3)))
                * 10 ** (level / 20) / 3).clip(-0.99, 0.99).astype(np.float32)
            files.append(str(work / f"noise{i}.wav"))
            sf.write(files[-1], noises[output], rate, subtype="FLOAT")
        e = mixengine.Engine(rate, 64, 2.0, 2, 64)
        try:
            e.set_tracks(files, outputs=[None] + [("device", o) for o in outputs[1:]])
            # (the input first, as in _measure_once)
            e.start_input(input, one_clock(input, outputs))
            _time.sleep(INPUT_FIRST_SECONDS)
            # (where the devices land in this start is followed, as when a
            # project plays: only what stays at each start is measured)
            cards = output_cards()
            e.set_cards(cards.get(outputs[0]), cards)
            e.start_output("mixlab-latency", outputs[0])
            e.play()
            _time.sleep(WAKE_SECONDS)
            began = _time.monotonic()
            while _time.monotonic() - began < MAX_SECONDS:
                e.record(str(work / "take.wav"), True)
                _time.sleep(PIECE_SECONDS)
                take = e.stop_recording()
                if not take:
                    break
                got, _ = sf.read(str(take["path"]), dtype="float32")
                if len(got):
                    peak = max(peak, float(np.abs(got).max()))
                    last_heard_db = 20 * np.log10(peak) if peak > 0 else -float("inf")
                lead = round(take["start"] * rate)
                first = max(lead - REACH, 0)
                for o in outputs:
                    shifts[o].append(find_noise(got, noises[o][first:lead + len(got) + REACH],
                                                lead - first))
                n = len(shifts[outputs[0]])
                if progress is not None:
                    progress(n, {o: s[-1] for o, s in shifts.items()})
                # (one never heard is not waited for)
                heard = [o for o in outputs if any(x is not None for x in shifts[o])]
                if (len(heard) == len(outputs) or n >= NOT_THERE_PIECES) \
                        and all(settled(shifts[o], TOGETHER_PIECES) is not None for o in heard):
                    break
            e.stop()
        finally:
            e.stop_input()
            e.stop_output()
        at = {o: settled(s, TOGETHER_PIECES) for o, s in shifts.items()}
        if take and None in at.values():
            _keep_failed(work / "take.wav", max(levels.values()), dict(
                outputs=dict(levels), input=input, rate=rate, shifts=shifts,
                take={k: v for k, v in take.items() if k != "path"}))
        return ({o: x for o, x in at.items() if x is not None},
                [o for o, x in at.items()
                 if x is None and any(y is not None for y in shifts[o])])


def measure_input_offset(output: Optional[str], input: str, rate: int = 48000,
                         level_db: float = -20.0,
                         progress: Optional[Callable[[int, Optional[int]], None]] = None
                         ) -> Optional[int]:
    """With `output` looped back into `input` (a cable, an earbud by its
    microphone; or a sink's monitor): play noise there from an engine of
    its own while recording it, and find it in the take, until it comes
    back steadily (settled); never found, once more 10 dB louder (an
    acoustic loop may need it).  The frames to move takes by (see
    Engine.set_input_offset), None if it did not come back, or never
    steadily (last_drifting).  Blocks for MAX_SECONDS at most, and
    NOT_THERE_PIECES more if the noise was never found; plays sound.
    progress(seconds, shift found or None) after each piece recorded."""
    offset, found = _measure_once(output, input, rate, level_db, progress)
    if offset is None and not found:
        offset, _ = _measure_once(output, input, rate, level_db + 10, progress)
    return offset


# The loudest the microphone heard in the last measurement, in dB below
# full scale (None: nothing recorded): what to say when the noise was
# not found (silence: not next to it, muted; loud: not the noise)
last_heard_db: Optional[float] = None
# The last measurement found the noise, but never at the same place
# for long enough (see settled)
last_drifting = False


# Below this, what the input heard is taken for silence
QUIET_DB = -50.0


def not_found_text(heard: Optional[float], where: str, drifting: bool = False,
                   output: str = "it") -> str:
    """Why the noise was not found (heard: last_heard_db; drifting:
    last_drifting), `output` (named, unless what comes before does) being
    `where` the input needs it ("next to it", "looped back into it")"""
    if drifting:
        return ("it came back, but later or sooner each second (the devices' clocks "
                "not settled): measure again")
    if heard is None:
        return "nothing recorded from the input"
    if heard < QUIET_DB:
        return (f"the input heard almost nothing ({max(heard, -99):.0f} dB): "
                f"is {output} {where}, the output's volume up?")
    return f"the input heard sound ({heard:.0f} dB) but not the noise: is {output} {where}?"


# The input running this long before the output joins it
INPUT_FIRST_SECONDS = 1.5

# Before recording, the output is given this long to wake (a USB device
# suspended takes a moment to play: recorded at once, nothing came back)
WAKE_SECONDS = 1.5
# Recorded a piece of this long at a time, the noise found in each.  Two
# devices of their own clocks (a USB microphone, USB speakers), just
# opened: PipeWire brings the one following the other's clock to its
# buffer's target by bending its rate, the noise coming back later or
# sooner meanwhile, unseen in the latencies reported.  Measured: for
# about 10 s, up to 40 frames a second (not found: smeared); then where
# it lands, 4 ms apart from one opening to the next; then it wanders by
# a ms or so, over minutes.  A take moves as much: the measurement waits
# for the fast part to end, and takes where it lands.
PIECE_SECONDS = 1.0
# Settled: found in this many pieces in a row, within SETTLED_FRAMES
# (0.5 ms at 48 kHz)
SETTLED_PIECES = 5
SETTLED_FRAMES = 24
# ... in this many with several outputs at once: just started, one may
# still jump by 6 ms against the other, 8 s in (measured)
TOGETHER_PIECES = 10
# Recording given up after this long (not counting WAKE_SECONDS); never
# found in the first NOT_THERE_PIECES pieces, given up at once
MAX_SECONDS = 40.0
NOT_THERE_PIECES = 15


def progress_text(seconds: int, shift: Optional[int], rate: int) -> str:
    """A measurement under way: how long, what the last second found"""
    found = (f"{-shift * 1000 / rate:.1f} ms" if shift is not None else "not heard yet")
    return f"{seconds} s: {found}, until it holds steady..."


def settled(shifts: List[Optional[int]], pieces: int = SETTLED_PIECES) -> Optional[int]:
    """The shift found in each piece so far: the one it settled at (the
    median of the last `pieces`, all found, within SETTLED_FRAMES
    of each other), None if not yet"""
    last = shifts[-pieces:]
    if len(last) < pieces or any(x is None for x in last):
        return None
    if max(last) - min(last) > SETTLED_FRAMES:
        return None
    return int(sorted(last)[len(last) // 2])


def failed_dir() -> Path:
    """Where a measurement that found nothing leaves what it recorded, to
    be looked at (the noise is made again from its seed)"""
    import os
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / "mixlab" / "failed-measurement"


def _keep_failed(take: Path, level_db: float, info: dict):
    import shutil
    import yaml
    try:
        folder = failed_dir()
        if level_db <= -20:
            # (the first attempt: the last measurement's only)
            shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copy(take, folder / f"take{level_db:+.0f}dB.wav")
        (folder / f"take{level_db:+.0f}dB.yaml").write_text(yaml.safe_dump(info))
    except (OSError, TypeError, ValueError, yaml.YAMLError):
        pass


def _measure_once(output, input, rate, level_db, progress=None):
    """(the shift it settled at or None, whether the noise was found at
    all): see measure_input_offset"""
    global last_heard_db, last_drifting
    import time as _time
    import numpy as np
    import soundfile as sf
    from . import mixengine
    last_heard_db, last_drifting = None, False
    shifts: List[Optional[int]] = []
    peak = 0.0
    take = None
    with _work_folder() as work:
        noise = (np.random.default_rng(7).standard_normal(
            int(rate * (WAKE_SECONDS + MAX_SECONDS + PIECE_SECONDS + 3)))
            * 10 ** (level_db / 20) / 3).clip(-0.99, 0.99).astype(np.float32)
        sf.write(str(work / "noise.wav"), noise, rate, subtype="FLOAT")
        e = mixengine.Engine(rate, 64, 2.0, 2, 64)
        try:
            e.set_tracks([str(work / "noise.wav")])
            # The input first, running before the output joins it, as a
            # take has them (see MixEngineController._take_input): an
            # output opened first and joined by the input plays later,
            # by 28 ms on USB speakers, unseen in what PipeWire reports
            # (on its own clock when a take would be: see _apart)
            if input == "none":
                e.start_input(None)
            else:
                e.start_input(input, one_clock(input, [output or ""]))
            _time.sleep(INPUT_FIRST_SECONDS)
            e.start_output("mixlab-latency", output or "")
            e.play()
            _time.sleep(WAKE_SECONDS)
            began = _time.monotonic()
            while _time.monotonic() - began < MAX_SECONDS:
                e.record(str(work / "take.wav"), True)
                _time.sleep(PIECE_SECONDS)
                take = e.stop_recording()
                if not take:
                    break
                got, _ = sf.read(str(take["path"]), dtype="float32")
                if len(got):
                    peak = max(peak, float(np.abs(got).max()))
                    last_heard_db = 20 * np.log10(peak) if peak > 0 else -float("inf")
                # (the noise around where it should be: the whole of it
                # would take seconds a piece)
                lead = round(take["start"] * rate)
                first = max(lead - REACH, 0)
                shifts.append(find_offset(got, noise[first:lead + len(got) + REACH],
                                          lead - first))
                if progress is not None:
                    progress(len(shifts), shifts[-1])
                offset = settled(shifts)
                if offset is not None:
                    return offset, True
                if len(shifts) >= NOT_THERE_PIECES and all(x is None for x in shifts):
                    break
            e.stop()
        finally:
            e.stop_input()
            e.stop_output()
        found = any(x is not None for x in shifts)
        last_drifting = found
        if take:
            _keep_failed(work / "take.wav", level_db, dict(
                output=output, input=input, rate=rate, level_db=level_db,
                shifts=shifts, take={k: v for k, v in take.items() if k != "path"}))
        return None, found


def config_dir() -> Path:
    """Where MixLab keeps the settings of this machine (not a project's)"""
    import os
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "mixlab"


def _config(name: str) -> dict:
    """A settings file of this machine's (inputs.yaml, devices.yaml)"""
    import yaml
    try:
        data = yaml.safe_load((config_dir() / name).read_text()) or {}
    except (OSError, ValueError, yaml.YAMLError):
        # (damaged, edited by hand wrongly: as if empty, MixLab starting)
        return {}
    return data if isinstance(data, dict) else {}


def _mapping(value) -> dict:
    return value if isinstance(value, dict) else {}


def _save_config(name: str, data: dict):
    """Written whole then renamed: a crash midway loses nothing"""
    import os
    import yaml
    config_dir().mkdir(parents=True, exist_ok=True)
    path = config_dir() / name
    temp = path.with_name(f".{name}.{os.getpid()}.tmp")
    temp.write_text(yaml.safe_dump(data))
    os.replace(temp, path)


# The inputs' measured latencies are kept in frames at this rate, whatever
# the project's was: they are times, a device's, not a project's (settings
# from before 1.1 have the frames of the project then open, most often
# at this rate)
OFFSET_RATE = 48000


def input_offsets() -> Dict[str, int]:
    """Per input: the frames (at OFFSET_RATE) its takes are moved by (what
    its latency as PipeWire reports it leaves out: see
    measure_input_offset)"""
    offsets = _mapping(_config("inputs.yaml").get("offsets"))
    return {str(k): int(v) for k, v in offsets.items()
            if isinstance(v, int) and not isinstance(v, bool)}


def save_input_offset(name: str, frames: int, output: Optional[str] = None,
                      rate: int = OFFSET_RATE):
    """An input's offset (frames at `rate`), measured with the noise played
    by `output` (its node: see take_offset)"""
    data = _config("inputs.yaml")
    data["offsets"] = {**input_offsets(), name: round(frames * OFFSET_RATE / rate)}
    measured_with = {str(k): str(v) for k, v in _mapping(data.get("measured_with")).items()}
    if output:
        measured_with[name] = output
    else:
        measured_with.pop(name, None)
    data["measured_with"] = measured_with
    _save_config("inputs.yaml", data)


def default_node(kind: str) -> str:
    """PipeWire's default sink ("output") or source ("input") now ("" if
    none)"""
    from .devices import scan
    outputs, inputs = scan()
    return next((d.name for d in (outputs if kind == "output" else inputs) if d.default), "")


def output_cards(objects: Optional[list] = None) -> Dict[str, int]:
    """The outputs' sound cards (ALSA's numbers), by node, "" the default
    one's; none for those that are not a card's (Bluetooth)"""
    from .devices import scan
    outputs = scan(objects)[0]
    cards = {d.name: d.card for d in outputs if d.card is not None}
    cards.update({"": d.card for d in outputs if d.default and d.card is not None})
    return cards


def input_channels(name: str) -> Optional[int]:
    """How many channels an input has ("": the default one; an output's
    monitor: the output's), None if PipeWire does not say"""
    from .devices import scan
    outputs, inputs = scan()
    if name in ("", "default"):
        return next((d.channels for d in inputs if d.default), None)
    every = {d.name: d.channels for d in inputs}
    every.update({f"{d.name}.monitor": d.channels for d in outputs})
    return every.get(name)


def input_offset(name: str, rate: int = OFFSET_RATE) -> Optional[int]:
    """An input's offset as measured, in frames at `rate` ("": the default
    input, the device that is now; one measured as "default" before, if
    not)"""
    offsets = input_offsets()
    node = default_node("input") if name in ("", "default") else name
    frames = offsets.get(node)
    if frames is None and "default" in offsets \
            and (name in ("", "default") or node == default_node("input")):
        frames = offsets["default"]
    return None if frames is None else round(frames * rate / OFFSET_RATE)


def take_offset(name: str, heard: Optional[str], rate: int) -> int:
    """The frames (at `rate`) a take from input `name` moves by: its
    offset as measured, which holds the lag of the output the noise was played by
    (see device_lags), made the lag of `heard` instead, the output the
    performer hears (the master mix's device; None: none).  (An output's
    monitor, what it plays: no device's lag in it, and no performer
    hearing: its offset as measured.)"""
    offset = input_offset(name, rate) or 0
    lags = device_lags()
    node = default_node("input") if name in ("", "default") else name
    measured_with = _mapping(_config("inputs.yaml").get("measured_with"))
    output = measured_with.get(node) or measured_with.get(name)
    if node.endswith(".monitor"):
        return offset

    def frames(device):
        return round(lags.get(device, 0.0) * rate / 1000) if device else 0
    return offset + frames(output) - frames(heard)


def one_clock(input: str, outputs: List[str]) -> bool:
    """Whether an input and every one of these outputs ("": the default
    ones) are on one sound card, which has one clock: the input then needs
    not follow the outputs' (see Engine::start_input_apart).  HDMI has a
    clock of its own, the screen's."""
    from .devices import scan
    sinks, sources = scan()

    def card(devices, name):
        device = next((d for d in devices if (d.default if name in ("", "default")
                                              else d.name == name)), None)
        return None if device is None or "hdmi" in device.name.lower() else device.card
    its = card(sources, input)
    return its is not None and bool(outputs) and all(card(sinks, o) == its for o in outputs)


def chosen_input() -> Optional[str]:
    """The input last chosen on this machine (None: none)"""
    chosen = _config("inputs.yaml").get("chosen")
    return chosen if isinstance(chosen, str) else None


def save_chosen_input(name: str):
    data = _config("inputs.yaml")
    data["chosen"] = name
    _save_config("inputs.yaml", data)


def calibration(input: str) -> Dict[str, int]:
    """An input's measurements through each output (calibrate): the
    frames (at OFFSET_RATE) its takes would move by through that output
    (negative: later than the reported latencies say), by output node"""
    data = _mapping(_mapping(_config("inputs.yaml").get("calibration")).get(input))
    return {str(k): int(v) for k, v in data.items()
            if isinstance(v, int) and not isinstance(v, bool)}


def calibrate(input: str, output: str, frames: int, rate: int) -> Dict[str, float]:
    """An input measured through an output (`frames` at `rate`: as
    measure_input_offset gives it), kept with its others; then every
    output so measured gets its lag, how much later it plays than the
    quickest of them (the input's own latency, the same in each, drops
    out; only differences matter: the engine lines outputs up on them),
    and the input its offset through that quickest one (lag 0).  The
    lags set (ms), by output."""
    return calibrate_together(input, {output: frames}, rate, alone=True)


def calibrate_together(input: str, frames: Dict[str, int], rate: int,
                       alone: bool = False) -> Dict[str, float]:
    """calibrate, of the outputs measured at once (measure_together).  The
    outputs measured before, and not now, keep their difference with those
    measured both times, even if only one was heard: another start moves
    them all.  `alone`: one output measured by itself, what it is now
    against the others as they were."""
    data = _config("inputs.yaml")
    every = _mapping(data.get("calibration"))
    before = calibration(input)
    now = {o: round(f * OFFSET_RATE / rate) for o, f in frames.items()}
    both = [now[o] - before[o] for o in now if o in before]
    moved = round(sum(both) / len(both)) if both and not alone else 0
    measured = {**{o: f + moved for o, f in before.items()}, **now}
    data["calibration"] = {**{str(k): v for k, v in every.items()}, input: measured}
    _save_config("inputs.yaml", data)
    # (frames later than reported, through each: the opposite of the
    # offset, which moves takes earlier)
    late = {o: -f for o, f in measured.items()}
    quickest = min(late, key=late.get)
    lags = {o: (t - late[quickest]) * 1000 / OFFSET_RATE for o, t in late.items()}
    for o, ms in lags.items():
        save_device_lag(o, ms, against=(quickest, input))
    save_input_offset(input, measured[quickest], quickest)
    return lags


def monitored_outputs() -> List[str]:
    """The outputs made inputs on this machine (by node): what they play
    is listed among the inputs, to record (docs/technical/DEVICES_DESIGN.md)"""
    monitors = _config("devices.yaml").get("monitors")
    return [str(m) for m in monitors] if isinstance(monitors, list) else []


def set_monitored(name: str, on: bool):
    data = _config("devices.yaml")
    monitors = [m for m in monitored_outputs() if m != name]
    data["monitors"] = monitors + [name] if on else monitors
    _save_config("devices.yaml", data)


def device_lags() -> Dict[str, float]:
    """Per output device (its node): how late it plays beyond what the
    audio server says, in ms (docs/technical/DEVICES_DESIGN.md)"""
    lags = _mapping(_config("devices.yaml").get("lags"))
    return {str(k): float(v) for k, v in lags.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0}


def lag_measured_against(name: str) -> Optional[Tuple[str, str]]:
    """What a device's lag was measured against: (the output, the quickest
    of those calibrated then, itself if it was; the input, the microphone
    that measured them), None if set by hand or not set (devices.yaml:
    measured_against)"""
    return _measured_against(_config("devices.yaml")).get(name)


def _measured_against(data: dict) -> Dict[str, Tuple[str, str]]:
    if "measured_against" not in data:
        # (settings from before it was kept: a lag as a calibration gives
        # it, measured against that calibration's quickest)
        return _against_by_calibration()
    every = {}
    for name, value in _mapping(data.get("measured_against")).items():
        value = _mapping(value)
        if value.get("output") and value.get("input"):
            every[str(name)] = (str(value["output"]), str(value["input"]))
    return every


def _against_by_calibration() -> Dict[str, Tuple[str, str]]:
    every = {}
    lags = device_lags()
    for microphone, measured in _mapping(_config("inputs.yaml").get("calibration")).items():
        late = {str(o): -f for o, f in _mapping(measured).items()
                if isinstance(f, int) and not isinstance(f, bool)}
        if not late:
            continue
        quickest = min(late, key=late.get)
        for name, t in late.items():
            # (at whichever rate the project was)
            if name not in every and any(
                    abs((t - late[quickest]) * 1000 / rate - lags.get(name, 0.0)) < 0.01
                    for rate in (44100, 48000, 88200, 96000)):
                every[name] = (quickest, str(microphone))
    return every


def save_device_lag(name: str, ms: float, against: Optional[Tuple[str, str]] = None):
    """A device's lag (0: none, forgotten); against: what it was measured
    against (calibrate: the quickest output, the microphone), None: set by
    hand"""
    data = _config("devices.yaml")
    lags = device_lags()
    # (worked out first, while the lags are as they were)
    measured = _measured_against(data)
    if ms > 0:
        lags[name] = float(ms)
    else:
        lags.pop(name, None)
    data["lags"] = lags
    if against:
        measured[name] = against
    else:
        measured.pop(name, None)
    data["measured_against"] = {k: {"output": o, "input": i} for k, (o, i) in measured.items()}
    _save_config("devices.yaml", data)


def _times(n: int) -> str:
    return f"{n} time{'s' if n != 1 else ''}"


# What the controller logs of problems that can repeat (see
# logger.Repeated): the first time, then a summary while they go on
def _nonfinite_first(n: int, where: Optional[str]) -> str:
    from .effects import check_command
    return (f"Plugins produced {n} non-finite samples (NaN), replaced with silence: "
            + (f"{where} misbehaves" if where else "a plugin misbehaves")
            + f" ({check_command()} finds the broken ones)")


def _nonfinite_more(n: int, seconds: float, where: Optional[str]) -> str:
    return (f"Plugins: {n} more non-finite samples in the last {seconds:.0f} s"
            + (f" (last from {where})" if where else ""))


def _pauses_first(n: int, _why: Optional[str]) -> str:
    return (f"Playback paused {_times(n)}: the tracks' audio could not be read in time "
            "(a slow disk, or a busy machine)")


def _pauses_more(n: int, seconds: float, _why: Optional[str]) -> str:
    return f"Playback paused {_times(n)} more in the last {seconds:.0f} s"


def _xruns_first(n: int, why: Optional[str]) -> str:
    return (f"Sound interrupted {_times(n)}" + (f": {why}" if why else "")
            + " (a busy machine, or too many effects or too high a sample rate for it)")


def _xruns_more(n: int, seconds: float, why: Optional[str]) -> str:
    return f"Sound interrupted {_times(n)} more in the last {seconds:.0f} s"


class MixEngineController:
    """Plays and exports a project with the mixengine module.

    on_tick(): called about 8 times a second while playing (from the
    ticker thread).  on_event(kind): when the engine stopped or turned by
    itself (ENDED, EXHAUSTED, FORWARD; from the ticker thread)."""

    # Seconds (not 0.1: the hundredths of the position shown would then stay
    # nearly the same from one time to the next)
    TICK = 0.125

    def __init__(self, output: Optional[str] = None,
                 on_tick: Optional[Callable[[], None]] = None,
                 on_event: Optional[Callable[[str], None]] = None, input: Optional[str] = None):
        import os
        # The master mix's device for this session (an --output setting:
        # a node name, a description, "auto" or "none"), None: the
        # project's (see master_target); the PipeWire node played to
        self.output = output
        self._target: Optional[str] = None
        # Why nothing can be heard (PipeWire not running), None if it can:
        # tried again at the next play (see _ready)
        self.no_output: Optional[str] = None
        # The input recorded from (a PipeWire source, "<sink>.monitor", ""
        # the default one, "none" a silent synthetic one), the one the
        # engine takes now, and the take being recorded: {"path",
        # "track" (None: a new track)}; a take the playback ended
        self.input = (os.environ.get("MIXLAB_INPUT") or chosen_input() or ""
                      if input is None else input)
        if self.input == "default":
            self.input = ""
        self._input_taken: Optional[str] = None
        self._input_apart = False       # (on its own clock: see _apart)
        self._output_fresh = False      # opened since its latency was waited for
        # The cycle the streams ask for (frames; see monitor_frames)
        self._frames = self.NORMAL_FRAMES
        self.recording: Optional[dict] = None
        self.take_ended = None
        self.sought = 0.0               # where the last seek went (seconds)
        # A passage recorded again: (tracks, start, end), the track and its
        # pieces silent there (see set_punch)
        self._punch = None
        # (the ticker and stop_recording both take the engine's ended
        # take: one at a time, so neither loses it)
        self._take_lock = threading.Lock()
        self.on_tick = on_tick
        self.on_event = on_event
        self.project: Optional[Project] = None
        self.engine = None
        self.exporting = False
        self._seen = None             # the state as last seen (see _tick)
        # Rendering loops (see _prime_loop): the thread doing it, and
        # whether it is asked again
        self._priming = threading.Lock()
        self._prime_thread: Optional[threading.Thread] = None
        self._prime_wanted = False
        self._ticker: Optional[threading.Thread] = None
        self._nonfinite = 0           # non-finite plugin samples already reported
        # Where to seek once the seek under way lands (see seek); the lock
        # between the keys' thread and the ticker, which sends it
        self._next_seek: Optional[float] = None
        self._seek_lock = threading.Lock()
        self._pauses = 0              # starvation pauses already reported
        self._xruns = (0, 0)          # the output's underruns already counted
        self._rt_refused_said = False  # the mixing threads' refusal reported
        # Problems that can repeat, logged without flooding the log
        from .logger import Repeated
        self._nonfinite_log = Repeated(_nonfinite_first, _nonfinite_more)
        self._pauses_log = Repeated(_pauses_first, _pauses_more)
        self._xruns_log = Repeated(_xruns_first, _xruns_more)
        self._missing: set = set()    # (track, effect index) the engine could not load
        # The tracks in the engine's order (their shadow index), then the
        # buses: the project's list may be reordered without the engine
        # knowing
        self._order: List[Track] = []
        self._missing_files: set = set()        # (their paths: see note_missing)
        self._ntracks = 0
        # Where each one goes, as the engine was given it (see _outputs)
        self._given: list = []
        # The devices of their own: their nodes, those said to be waiting
        # to be plugged in, and PipeWire followed for them (see
        # _watch_outputs)
        self._output_nodes: set = set()
        self._waiting: set = set()
        self.files_reloaded = 0         # times (screens read them again then)
        self._outputs_followed = None
        self._outputs_lock = threading.Lock()
        # The buses being given to the engine (see _bus_index)
        self._giving: Optional[List[Track]] = None
        # What the engine was given of the envelope sends (see _moves)
        self._moves_given: dict = {}
        self._warned: set = set()
        self.speed = 1.0              # playback speed (pitch kept)
        # The point probed: (a track, a bus or the mix track; just before
        # its effect k, its effect count: its output), None (see set_probe)
        self.probe: Optional[tuple] = None
        # The windows the engine has (see _windows)
        self._given_windows: dict = {}
        # and the ends of their lengths (see _ends)
        self._given_ends: dict = {}
        # The passage repeated (r): (start, end), see repeat_play
        self._repeat: Optional[tuple] = None
        # The limiter's gain reductions over the last second ((time, dB)),
        # and the engine's clip count when playback last started
        self._reductions: List = []
        self._clips_base = 0

    # ------------------------------------------------------------------
    # Transport state (from the engine)
    # ------------------------------------------------------------------

    def _state(self):
        if self.engine is None or not self._has_tracks():
            return None
        return self.engine.state()

    def _has_tracks(self) -> bool:
        """The engine has something: tracks or buses, or a take being
        recorded in a project with none yet"""
        return bool(self.project and (self.project.tracks or self.recording is not None))

    def _can_sound(self) -> bool:
        """Something to play: file tracks, a monitor track on, a take being
        recorded (playing goes on past the end: see start_recording), or a
        sound made in a bus or in the master mix"""
        return self._has_tracks() and bool(
            self.playing_tracks() or self.recording is not None or self._makes_sound())

    def _makes_sound(self) -> bool:
        """An oscillator in a bus or in the master mix.  In a project with
        no file, playing then has no end (the engine's rule too:
        Mixer::sounds)"""
        return any(e.effect_id == "oscillator"
                   for t in [*self.project.buses, self.project.mix_track] for e in t.effects)

    def monitoring(self) -> Optional[Track]:
        """The monitor track on, if any"""
        if self.project is None:
            return None
        return next((t for t in self.project.monitor_tracks if t.monitor), None)

    # The cycle the streams ask PipeWire for (frames): small while a
    # monitor track is on (the input heard sooner), else as usual
    NORMAL_FRAMES = 1024
    MONITOR_FRAMES = 128

    def _set_frames(self, frames: int):
        """Streams asking for cycles of `frames`: started anew with it,
        the input first (if taken), the outputs joining it (see
        _take_input); a gap if playing"""
        if frames == self._frames or self.engine is None:
            return
        self._frames = frames
        self.engine.set_stream_frames(frames)
        if not self.engine.output_running():
            return
        taken = self._input_taken
        self.engine.stop_input()
        self._input_taken = None
        self._stop_output()
        if taken is not None:
            self._input_apart = self._apart()
            self.engine.start_input(None if taken == "none" else taken, self._input_apart)
            self._input_taken = taken
        self._start_main(self._target)

    def monitor_latency(self) -> Optional[float]:
        """How late the input is heard through a monitor track on
        (seconds): what PipeWire reports of the input and of the master
        mix's device, the live tracks' delay, and what the input's
        latency as measured adds (None: not known yet)"""
        if self.engine is None or self.monitoring() is None:
            return None
        heard_in, out = self.engine.input_latency(), self.engine.output_latency()
        delay = self.engine.live_delay()
        if heard_in is None or out is None or not delay:
            return None
        offset = input_offset(self.input or "", self.engine.sample_rate)
        hidden = -offset / self.engine.sample_rate if offset is not None else 0.0
        return heard_in + delay + out + max(0.0, hidden)

    def set_monitor(self, track: Track, on: bool):
        """Turn a monitor track on (the input it names taken, heard
        through it; one at a time: the others turned off) or off (no
        monitor track on and no take: the input let go).  RuntimeError if
        its input cannot be taken (left off)."""
        if on:
            for other in self.project.monitor_tracks:
                other.monitor = False
            self.set_input(track.input or None)
            track.monitor = True
        else:
            track.monitor = False
        self._load_tracks()
        if on:
            try:
                self._take_input()
                self._set_frames(self.MONITOR_FRAMES)
            except RuntimeError:
                track.monitor = False
                self._load_tracks()
                try:
                    self.let_input_go()
                except RuntimeError as e:
                    get_logger().error(f"The audio output, after the monitoring failed: {e}")
                raise
            self._start_ticker()
        else:
            self.let_input_go()

    def let_input_go(self):
        """No monitor track on and no take: the input closed"""
        if self.monitoring() is None and self.recording is None and self.engine is not None:
            self.engine.stop_input()
            self._input_taken = None
            self._set_frames(self.NORMAL_FRAMES)

    @property
    def is_playing(self) -> bool:
        s = self._state()
        return bool(s and s.playing)

    @property
    def is_reversing(self) -> bool:
        s = self._state()
        return bool(s and s.playing and s.reverse)

    @property
    def is_looping(self) -> bool:
        s = self._state()
        return bool(s and s.playing and s.looping)

    @property
    def current_position(self) -> float:
        """The position: the one heard, or the target of a seek under way,
        or of one waiting for it to land (see seek)"""
        if self._next_seek is not None:
            return self._next_seek
        s = self._state()
        return s.position if s else 0.0

    def get_length(self) -> float:
        """Length of the project in seconds (0 if unknown)"""
        return self.engine.length() if self.engine is not None else 0.0

    # ------------------------------------------------------------------
    # Project and tracks
    # ------------------------------------------------------------------

    def _resolve_file(self, track: Track) -> str:
        if track.is_monitor:
            return ""
        return str(self.project.resolve_file(track.file) if self.project else Path(track.file))

    # A track whose file is missing when the project is opened is silent:
    # the engine is not given it, as a monitor track that is off.  A file
    # deleted later plays on, as the engine keeps it open.

    def note_missing(self, files, opened=frozenset()):
        """Those of these files (as Track.file) that cannot be opened, but
        for those the engine has open (opened: see open_files): what plays
        them is silent, until they are back when the files are opened again
        (reload_files), or a file is chosen (file_chosen)"""
        paths = {str(self.project.resolve_file(f)) for f in files if f}
        self._missing_files |= {file_key(p) for p in paths
                                if file_key(p) not in opened and file_trouble(Path(p))}

    def open_files(self) -> set:
        """The files the engine plays, by file_key"""
        return {file_key(self._resolve_file(t)) for t in self._order[:self._ntracks]
                if not t.is_monitor and t.file}

    def file_chosen(self, file: str):
        """A file (as Track.file) was chosen, so it is there: what plays it
        is heard again, if it was missing, once the tracks are given"""
        self._missing_files = self._missing_files - {file_key(str(self.project.resolve_file(file)))}

    def file_missing(self, track: Track) -> bool:
        return bool(self._missing_files) and not track.is_bus and not track.is_mix \
            and not track.is_monitor and bool(track.file) \
            and file_key(self._resolve_file(track)) in self._missing_files

    def tracks_missing(self) -> List[Track]:
        """The tracks (pieces too) whose file is missing"""
        return [t for t in self.project.file_tracks if self.file_missing(t)] if self.project else []

    def playing_tracks(self) -> List[Track]:
        """The project's engine_tracks but those whose file is missing"""
        return [t for t in self.project.engine_tracks if not self.file_missing(t)]

    def _effect_specs(self, track: Track) -> list:
        """The engine's effect list for a track"""
        from .services import envelope_points

        from . import envelope_sends
        from .fades import engine_spec, is_fade
        from .project import uid_of
        plans = envelope_sends.plans(self.project) \
            if any(e.moves is not None for e in track.effects) else {}

        def specs(effect):
            if is_fade(effect.effect_id):
                return engine_spec(effect)
            params = [float(p._base_value) for p in effect.engine_parameters]
            extra_keys = {}
            if effect.is_send:
                extra_keys["bus"] = self._bus_index(self.project.send_target(effect))
                if effect.moves is not None:
                    extra_keys["sidechain"] = uid_of(effect.moves[0])
            elif effect.moves is not None:
                extra_keys["moves"] = envelope_sends.specs(
                    self.project, effect, plans.get(id(effect), envelope_sends.NOTHING))
            on = effect.on_parameter
            if on is not None:
                extra_keys["on"] = float(on._base_value)
                extra_keys["on_envelope"] = envelope_points(on)
            envelopes = [envelope_points(p) for p in effect.engine_parameters]
            if self._punched(track, effect):
                params, envelopes = [params[0]], [self._punch_points(effect)]
                return {"kind": effect.effect_id, "id": uid_of(effect), "params": params,
                        "enabled": True, "envelopes": envelopes}
            return {"kind": effect.effect_id, "id": uid_of(effect), "params": params,
                    "enabled": bool(effect.enabled),
                    "envelopes": envelopes, **extra_keys}
        return [specs(effect) for effect in track.effects]

    def _moves(self, tracks) -> dict:
        """What the envelope sends of these tracks move, as the engine takes
        it, by the effect's identity"""
        from . import envelope_sends
        from .project import uid_of
        effects = [e for t in tracks for e in t.effects if e.moves is not None and not e.is_send]
        plans = envelope_sends.plans(self.project) if effects else {}
        return {uid_of(e): envelope_sends.specs(self.project, e,
                                                plans.get(id(e), envelope_sends.NOTHING))
                for e in effects}

    def apply_moves(self):
        """Give the engine what the envelope sends move, where it changed
        with something else: a parameter linked or unlinked, a loop made or
        gone with an output or a send"""
        if self.engine is None or not self._has_tracks():
            return
        for track in self.project.all_tracks():
            if self.engine_index(track) is None:
                continue
            if any(self._moves_given.get(uid) != moves
                   for uid, moves in self._moves([track]).items()):
                self._give_effects(track)

    def _bus_index(self, bus: Optional[Track]) -> Optional[int]:
        """A bus's index among the engine's buses (the project's while
        they are given to it: see _load_tracks), None for none"""
        buses = self._giving if self._giving is not None else self._order[self._ntracks:]
        return next((i for i, b in enumerate(buses) if b is bus), None)

    def engine_index(self, track: Track) -> Optional[int]:
        """The track's index in the engine (None if the engine lacks it);
        the mix track's is the engine's MASTER"""
        if self.project is not None and track is self.project.mix_track:
            return import_mixengine().MASTER
        try:
            return self._order.index(track)
        except ValueError:
            return None

    def _note_missing(self, track: Track, missing):
        """Record (and log once) the effects the engine could not load"""
        i = self.engine_index(track)
        self._missing = {m for m in self._missing if m[0] != i}
        for fx, why in missing:
            self._missing.add((i, fx))
            effect = track.effects[fx]
            if effect.effect_id not in self._warned:
                self._warned.add(effect.effect_id)
                get_logger().warning(f"Effect {effect.effect_id} ({effect.name}) is not available, "
                                     f"passed through: {why}")

    def _mutes(self, order: Optional[List[Track]] = None) -> list:
        """Per engine track and bus: muted?  (A soloed one is heard even
        when muted: the engine's solo, see _update_muting)"""
        order = self._order if order is None else order
        return [bool(t.mute) for t in order]

    def _solo_node(self) -> Optional[int]:
        """What the engine is to solo: _soloed, or nothing while what is
        probed is a track it does not have (silence, not the mix)"""
        if self.probe is not None and self.engine_index(self.probe[0]) is None:
            return import_mixengine().SOLO_NOTHING
        return self._soloed()

    def _soloed(self) -> Optional[int]:
        """The engine node soloed, if any: SOLO_NOTHING for a track the
        engine does not have (a monitor track that is off), which is
        heard alone as any other, giving nothing (silence)"""
        soloed = next((t for t in self.project.tracks if t.solo), None) if self.project else None
        if soloed is None:
            return None
        node = self.engine_index(soloed)
        return import_mixengine().SOLO_NOTHING if node is None else node

    def _outputs(self, order: List[Track], buses: List[Track]) -> list:
        """Per track or bus, where it goes as the engine takes it: the
        index among `buses` of the bus it goes to, None the mix track,
        ("device", node), ("stem", name) or "nowhere".
        """
        index = {id(b): i for i, b in enumerate(buses)}
        out = []
        # (one stream per device: a device two settings name, as the
        # system default and that device by its name, goes to the first;
        # the master mix's first of all)
        used = {self._target} if self._target is not None else set()
        default = None
        for t in order:
            if t.output_nowhere:
                out.append("nowhere")
            elif t.output_device is not None:
                node = t.output_device
                if node == SYSTEM_DEFAULT:
                    default = choose_device("auto") if default is None else default
                    node = default
                if node in used:
                    # (a bus the mix track feeds cannot go back to it: nowhere)
                    fed = self.project.mix_fed(t)
                    key = ("shared", t.track_id, node)
                    if key not in self._warned:
                        self._warned.add(key)
                        get_logger().warning(
                            f"{t.name}: its device ({t.output_device_label or node or 'the system default'}) "
                            "already plays something else (the system default is that device "
                            "now): it goes " + ("nowhere" if fed else "to the master mix"))
                    out.append("nowhere" if fed else None)
                else:
                    used.add(node)
                    out.append(("device", node))
            elif t.output_stem:
                out.append(("stem", t.output_stem))
            else:
                dest = self.project.output_of(t)
                out.append(index.get(id(dest)) if dest is not None else None)
        return out

    def load_project(self, project: Project):
        """Give the project's tracks to the engine and start the output"""
        mixengine = import_mixengine()
        if project is not self.project:
            self._missing_files = set()
        self.project = project
        self._repeat = None
        self._next_seek = None          # (the project before's)
        self.note_missing([t.file for t in project.file_tracks])
        for track in project.all_tracks():
            for effect in track.effects:
                warning = align_parameters(effect)
                if warning:
                    get_logger().warning(warning)
        if self.engine is None or self.engine.sample_rate != project.sample_rate:
            if self.engine is not None:
                self._stop_output()
            self.engine = mixengine.Engine(sample_rate=project.sample_rate, cache_mb=1024,
                                           readahead=2.0)
            self._input_taken = None          # (taken by the engine gone)
            self.engine.set_stream_frames(self._frames)
            if self.speed != 1.0:
                self.engine.set_speed(self.speed)
        if self.engine.state().playing:
            self.engine.stop()
        # (a loop of the project before: a passage repeated, a marker
        # tuned; _repeat is forgotten above, so seeks would not end it)
        if self.engine.state().looping:
            self.engine.clear_loop()
        try:
            target = self.master_target()
        except RuntimeError as e:
            if str(e) != NO_PIPEWIRE:
                raise
            target = ""             # (looked for again once it runs)
        if self.engine.output_running() and target != self._target:
            self._stop_output()
        self._target = target
        self._open_files_again()            # (loaded: as they are now)
        # (a monitor track of the project before: its input let go)
        self.let_input_go()
        if not self.engine.output_running():
            try:
                self._start_main(target)
            except RuntimeError as e:
                if str(e) not in (NO_PIPEWIRE, UNUSABLE_PIPEWIRE):
                    raise RuntimeError(f"Audio output: {e}") from e
                # (all the rest works, exports among it)
                if self.no_output is None:
                    get_logger().warning(
                        f"{e}: nothing can be played or recorded until that is put right.  "
                        "Editing and exporting work.")
                self.no_output = str(e)
                return
        # (a monitor track on, and a new engine: its input taken by that
        # engine, else the monitor track is on but silent)
        if self.monitoring() is not None and self._input_taken is None:
            self._take_input()
            self._set_frames(self.MONITOR_FRAMES)

    def _start_main(self, target: Optional[str]):
        """Start the master mix's output (see choose_device), said in the
        log"""
        if target == SILENT:
            self.engine.start_output("mixlab", None, linked=False)
            get_logger().info("The master mix is silent (the devices of their own play)")
        else:
            self.engine.start_output("mixlab", target)
            if target is not None:
                get_logger().info(f"Playing to {target or 'the default output'}")
        self._output_fresh = True
        self.no_output = None
        self._watch_outputs()

    def _connect_output(self):
        """The output started again after PipeWire was found missing or
        went away: to the device wanted, looked for now, the input taken
        again if a monitor track is on.  RuntimeError if it cannot be."""
        self._stop_output()
        if self._input_taken is not None:
            # (its stream went with PipeWire too)
            self.engine.stop_input()
            self._input_taken = None
        try:
            target = self.master_target()
            self._start_main(target)
        except RuntimeError as e:
            self.no_output = str(e)
            raise
        self._target = target
        self.apply_routing()
        if self.monitoring() is not None:
            self._take_input()
            self._set_frames(self.MONITOR_FRAMES)

    def cannot_play(self) -> str:
        """Why play() did nothing"""
        if not self._can_sound():
            if self.tracks_missing():
                return "Nothing to play: the tracks' files are missing (:log says which)"
            # (buses alone, or a monitor track off, play nothing)
            return "Nothing to play yet: a adds a track, Shift+R records one"
        if self.no_output:
            return f"Cannot play: {self.no_output} (exporting works)"
        return "Cannot play: the audio engine is not running (see :log)"

    def master_target(self) -> Optional[str]:
        """The PipeWire node the master mix plays to ("" PipeWire's
        default, None the silent output): the --output of this session,
        else the project's device (not there: the system default, said
        once), else the system default.  RuntimeError: --output names no
        device."""
        if self.output is not None:
            return choose_device(self.output)
        mix = self.project.mix_track if self.project is not None else None
        if mix is not None and mix.output_device:
            try:
                return choose_device(mix.output_device)
            except RuntimeError as e:
                if str(e) == NO_PIPEWIRE:
                    raise
                key = ("device", mix.output_device)
                if key not in self._warned:
                    self._warned.add(key)
                    get_logger().warning(
                        f"The master mix's device {mix.output_device_label or mix.output_device} "
                        "is not there: playing to the system default")
        return choose_device("auto")
    def _load_tracks(self):
        from .pieces import keep_lengths

        # The mix track's effects (the engine keeps them across set_tracks),
        # its sends to nowhere until the buses they name are given (the
        # engine checks them against the buses it has)
        mix = self.project.mix_track
        master = import_mixengine().MASTER
        bare = [dict(spec, bus=None) if spec.get("bus") is not None else spec
                for spec in self._effect_specs(mix)]
        missing = self.engine.set_effects(master, bare)
        order = self.playing_tracks()
        buses = self.project.buses
        outputs = self._outputs(order + buses, buses)
        mutes = self._mutes(order + buses)
        # The engine's order changes only once it has the tracks (a file
        # that cannot be opened leaves it as it was)
        self._giving = buses
        try:
            paths = [self._resolve_file(t) for t in order]
            tracks = self.engine.set_tracks(
                paths, [self._effect_specs(t) for t in order],
                mutes[:len(order)], self._offsets(order), outputs[:len(order)],
                [{"effects": self._effect_specs(b), "mute": mutes[len(order) + i],
                  "output": outputs[len(order) + i]}
                 for i, b in enumerate(buses)],
                [t.is_monitor for t in order], self._windows(order),
                self._ends(order))
        finally:
            self._giving = None
        keep_lengths({path: (info["file_seconds"], info["file_rate"])
                      for t, path, info in zip(order, paths, tracks) if not t.is_monitor})
        self._order = order + buses
        self._ntracks = len(order)
        self._moves_given = self._moves(self._order)
        self._given = outputs
        self._watch_outputs()
        specs = self._effect_specs(mix)
        if specs != bare:
            missing = self.engine.set_effects(master, specs)
        self._missing.clear()
        self._note_missing(mix, missing)
        for track, info in zip(order, tracks):
            self._note_missing(track, info["missing"])
        for bus, missing in zip(buses, self.engine.bus_missing()):
            self._note_missing(bus, missing)
        # (the engine keeps its solo's index, which may now name another;
        # its probe, none)
        self.engine.set_solo(self._solo_node())
        self._apply_probe()
        self._apply_lags()

    def _apply_lags(self):
        """Give the engine the devices' own lags (see lag_frames)"""
        if self.engine is None or not self._has_tracks():
            return
        self.engine.set_lags(*self.lag_frames())

    def lag_frames(self) -> tuple:
        """The devices' own lags (device_lags) in frames, as the engine
        takes them: the master mix's device's, then each output of its
        own's, in their order (as _given has them)"""
        lags = device_lags()
        if not lags or self.engine is None:
            return 0, []
        rate = self.engine.sample_rate

        def frames(node):
            return max(0, round(lags.get(node, 0.0) * rate / 1000))
        # ("": PipeWire's default, whichever device that is now)
        outs = [out[1] for out in self._given if isinstance(out, tuple) and out[0] == "device"]
        main = self._target
        default = ""
        if "" in outs or main == "":
            from .devices import scan
            default = next((d.name for d in scan()[0] if d.default), "")
        if main == "":
            main = default
        outs = [frames(name or default) for name in outs]
        return (0 if main in (None, SILENT) else frames(main)), outs

    def set_probe(self, track: Optional[Track], fx: int = 0):
        """Probe a track's, a bus's or the mix track's chain just before its
        effect fx (its effect count: its output), None to stop: that is
        heard instead of the mix (docs/technical/ROUTING_DESIGN.md, Probe).  A
        listening state: the project is left as it is."""
        self.probe = (track, fx) if track is not None else None
        if track is not None and self.engine is not None and not self._in_window(track):
            # (what its fades silence is heard at any point before them)
            self.reload_tracks()
            return
        self._apply_probe()

    def _apply_probe(self):
        """Give the engine the probe as it is now (indexes change with the
        tracks and effects)"""
        if self.engine is None or not self._has_tracks():
            return
        point = None
        if self.probe is not None:
            track, fx = self.probe
            i = self.engine_index(track)
            if i is not None:
                point = (i, min(fx, len(track.effects)))
        try:
            self.engine.set_solo(self._solo_node())
            self.engine.set_probe(*point) if point else self.engine.set_probe(None)
        except RuntimeError as e:
            get_logger().warning(f"The probe: {e}")

    def disconnect(self):
        """Stop the output (the engine and its tracks remain)"""
        if self.engine is not None:
            if self._has_tracks():
                self.engine.stop()
            self._stop_output()
        self._stop_ticker()

    def set_output(self, output: str) -> Optional[str]:
        """Play the master mix to another output for this session (an
        --output setting: a node name, a description, "auto", "silent" or
        "none"),
        at once, playback going on; the project keeps its device.
        Returns the PipeWire node now played to ("" the default, None the
        silent output).  On failure the previous output is restarted and
        RuntimeError raised."""
        target = choose_device(output)
        previous = self.output
        self.output = output
        try:
            self._switch_master(target)
        except RuntimeError as e:
            self.output = previous
            raise RuntimeError(f"Audio output {output}: {e}") from e
        return target

    def _switch_master(self, target: Optional[str]):
        """Play the master mix to `target` (a PipeWire node, "" the
        default, None silent) at once, and the tracks and buses to their
        devices again (one may have waited for it, or now share it).  On
        failure the previous one is restarted and RuntimeError raised."""
        if self.engine is None:
            self._target = target
            return
        previous = self._target
        if target != previous or not self.engine.output_running():
            self._stop_output()
            try:
                self._start_main(target)
            except RuntimeError:
                try:
                    self._start_main(previous)
                except RuntimeError:
                    pass
                raise
            self._target = target
        self.apply_routing()

    def _stop_output(self):
        try:
            self.engine.stop_output()
        except RuntimeError as e:
            get_logger().error(f"Stopping the audio output: {e}")
        self._watch_outputs()

    # -- the devices of their own: waited for while not there -----------

    def _watch_outputs(self):
        """Follow PipeWire (the shared monitor: devices.subscribe) while
        some track or bus plays to a device of its own: the master mix
        playing to PipeWire (else those devices have no streams).  The
        system default is always there, but may become another device,
        with another card (_apply_cards).  A device named and not there
        waits, its stream linked to nothing (never to the default
        instead), said once; the moment PipeWire announces it, its stream
        is started again (PipeWire links a stream only as it starts),
        said too.  Nothing polls; with no device of their own, PipeWire is
        not followed for them."""
        from .devices import monitored_objects, subscribe
        nodes = {out[1] for out in self._given
                 if isinstance(out, tuple) and out[0] == "device" and out[1]}
        playing = (self.engine is not None and self._target is not None
                   and self.engine.output_running())
        playing = playing and any(isinstance(out, tuple) and out[0] == "device"
                                  for out in self._given)
        if playing:
            self._apply_cards()
        with self._outputs_lock:
            self._output_nodes = nodes if playing else set()
            if not self._output_nodes:
                self._waiting = set()
            followed = self._outputs_followed
        if not playing:
            if followed is not None:
                self._outputs_followed = None
                followed.close()
            return
        if followed is not None:
            # (the streams just started again: looked at now)
            self._outputs_seen(monitored_objects(), fresh=True)
            return
        self._outputs_followed = subscribe(self._outputs_seen)

    def _apply_cards(self, objects: Optional[list] = None):
        """Tell the engine the outputs' sound cards: it follows how late
        each plays (docs/technical/DEVICES_DESIGN.md)"""
        cards = output_cards(objects)
        main = None if self._target in (None, SILENT) else cards.get(self._target)
        self.engine.set_cards(main, cards)

    def _outputs_seen(self, objects: list, fresh: bool = False):
        """PipeWire's objects now: the devices of their own not there
        said to wait, those back started again (fresh: the streams were
        just started, before PipeWire was looked at: started again if
        they did not run, should a device have come meanwhile)"""
        from .devices import scan
        if not objects:
            return
        present = {d.name for d in scan(objects)[0]}
        with self._outputs_lock:
            nodes = self._output_nodes
            waiting = nodes - present
            back = (self._waiting - waiting) & nodes
            new = waiting - self._waiting
            self._waiting = waiting
        for name in sorted(new):
            get_logger().warning(f"Device {name} is not there: what goes to it waits for it "
                                 "(not played elsewhere)")
        try:
            if back:
                self.engine.restart_outputs(sorted(back))
            if fresh and nodes - waiting:
                self.engine.revive_outputs()
            # (a card plugged in again may have another number)
            self._apply_cards(objects)
        except (RuntimeError, AttributeError):
            return
        for name in sorted(back):
            get_logger().info(f"Device {name}: playing")

    def set_sample_rate(self, rate: int):
        """The project's rate changed, or an undo brought another back: the
        engine made anew at it (its plugins, its cache, its streams), the
        position kept, and playback going on if it was playing (after a
        gap, the new engine starting).  The track files at other rates are
        resampled (see mixengine's resample.rs)."""
        if self.recording is not None:
            # (a take under way would be cut: an undo, redo or remote
            # change of the rate refused as :sample-rate is)
            raise RuntimeError("a take is being recorded: stop it first, then change the "
                               "sample rate")
        position, playing = self.current_position, self.is_playing
        old = self.project.sample_rate
        self.project.sample_rate = rate
        try:
            self.load_project(self.project)
        except Exception:
            # (the new engine or its output could not start: back to the
            # rate before, as it was)
            self.project.sample_rate = old
            self.load_project(self.project)
            self.seek(position)
            raise
        self.seek(position)
        if playing:
            self.play()

    def add_track(self, track: Track):
        """A track was added to the project.  The engine's cache holds
        rows across all tracks, so the tracks are given anew (the
        transport is kept).  The first file track may have set the
        project's rate: an engine made for buses alone is made anew."""
        if self.engine is None or self.engine.sample_rate != self.project.sample_rate:
            self.load_project(self.project)
        else:
            self._load_tracks()

    def remove_track(self, track: Track):
        if self.engine is not None:
            if not self._can_sound():
                # Nothing left to play (pause() needs tracks)
                self.engine.stop()
            self._load_tracks()
            # (a monitor track on deleted: its input let go)
            if track.is_monitor:
                self.let_input_go()

    def _needed(self, track: Track) -> Optional[tuple]:
        """The part of a track's file its sound needs (seconds; None: all):
        what its fades leave (pieces.window); all of it while a point of
        its chain is probed (at its output, its fades have acted: as when
        it is not probed)"""
        from .pieces import window
        if self.probe is not None and self.probe[0] is track \
                and self.probe[1] < len(track.effects):
            return None
        return window(track)

    def _window(self, track: Track) -> Optional[tuple]:
        """That part as the engine takes it (frames, [start, end)): it
        reads the file there only"""
        from .pieces import WINDOW_MARGIN
        bounds = self._needed(track)
        if bounds is None:
            return None
        # (a margin each side: a fade moved a little, by ear, stays in)
        rate = self.engine.sample_rate
        return (max(0, int((bounds[0] - WINDOW_MARGIN) * rate)),
                int(max(0.0, min(bounds[1] + WINDOW_MARGIN, 1e9)) * rate) + 1)

    def _windows(self, tracks) -> list:
        """Per track, its window.  Kept, to know when what its sound needs
        is no longer in it (see _in_window)."""
        windows = [self._window(t) for t in tracks]
        self._given_windows = {id(t): w for t, w in zip(tracks, windows) if w is not None}
        return windows

    def _ends(self, tracks) -> list:
        """Per track, where its length ends (frames): a piece's, its
        fade-out's end, so that the project ends with its last piece; None
        for any other: its file's end"""
        ends = [self._end(t) for t in tracks]
        self._given_ends = {id(t): e for t, e in zip(tracks, ends) if e is not None}
        return ends

    def _end(self, track: Track) -> Optional[int]:
        from .pieces import WINDOW_MARGIN, heard, is_pieced
        bounds = heard(self.project, track) if is_pieced(self.project.folded_into(track)) else None
        if bounds is None or bounds[1] == float("inf"):
            return None
        return int((bounds[1] + WINDOW_MARGIN) * self.engine.sample_rate) + 1

    def _in_window(self, track: Track) -> bool:
        """Whether the engine reads all that a track's sound needs of its
        file, and has it end no sooner than it does; else the tracks are to
        be given again"""
        given = self._given_ends.get(id(track))
        if given is not None:
            from .pieces import heard
            bounds = heard(self.project, track)
            if bounds is None or bounds[1] * self.engine.sample_rate > given:
                return False
        given = self._given_windows.get(id(track))
        if given is None:
            return True
        bounds, rate = self._needed(track), self.engine.sample_rate
        return bounds is not None and bounds[0] * rate >= given[0] \
            and min(bounds[1], 1e9) * rate <= given[1]

    def _ends_sooner(self, track: Track) -> bool:
        """Whether a piece now ends well before the end the engine has"""
        from .pieces import WINDOW_MARGIN
        given, end = self._given_ends.get(id(track)), self._end(track)
        return given is not None and end is not None \
            and given - end > WINDOW_MARGIN * self.engine.sample_rate

    def _window_changed(self, track: Track) -> bool:
        return (self._window(track) != self._given_windows.get(id(track))
                or self._end(track) != self._given_ends.get(id(track)))

    def _offsets(self, tracks) -> list:
        """The tracks' offsets in frames, at the engine's rate"""
        rate = self.engine.sample_rate
        return [round(getattr(t, 'offset', 0.0) * rate) for t in tracks]

    def reload_tracks(self):
        """Give the engine the tracks' files and offsets (Track.file,
        Track.offset) as they are now: the tracks are given again (as
        when one is added; the position, the loop and playing are kept),
        a loop playing is rendered again.  RuntimeError if a file cannot
        be opened (the engine keeps the tracks it had)."""
        if self.engine is None or not self._has_tracks():
            return
        self._load_tracks()
        self._prime_loop()

    def reload_files(self):
        """Open the tracks' files again, as they are on the disk now (the
        engine keeps them open, and does not look at them otherwise); see
        reload_tracks"""
        if self.engine is None or not self._has_tracks():
            return
        self._open_files_again()
        self._prime_loop()

    def _open_files_again(self):
        """_load_tracks, the files opened again and their lengths with
        them; RuntimeError if one cannot be: all stay as they were"""
        from . import pieces
        had = pieces.forget_lengths()
        # (the missing files that are back: only here, as one may be half
        # copied while something else is edited)
        missing = self._missing_files
        self._missing_files = {p for p in missing if file_trouble(Path(p))}
        self.engine.reload_files()
        try:
            self._load_tracks()
        except Exception:
            pieces.restore_lengths(had)
            self._missing_files = missing
            raise
        self.files_reloaded += 1

    def rebuild_track(self, track: Track):
        """A track's effect list changed (the tracks given again if that
        changes what its sound needs of its file: see _windows)"""
        i = self.engine_index(track)
        if self.engine is None or i is None:
            return
        if self._window_changed(track):
            self.reload_tracks()
            return
        self._give_effects(track)
        self.apply_moves()

    def _give_effects(self, track: Track):
        """A track's effects given to the engine"""
        i = self.engine_index(track)
        try:
            missing = self.engine.set_effects(i, self._effect_specs(track))
        except RuntimeError:
            # (refused against what the engine has of the others: that
            # changed too, all given at once and checked once)
            self._load_tracks()
            return
        self._moves_given.update(self._moves([track]))
        self._note_missing(track, missing)
        # (the probe's point may now be another effect, or past the end)
        self._apply_probe()

    # ------------------------------------------------------------------
    # Mix changes
    # ------------------------------------------------------------------

    def _where(self, track: Track, effect: Effect):
        """(engine track, engine effect) of an effect, or None"""
        i = self.engine_index(track)
        if self.engine is None or i is None or effect not in track.effects:
            return None
        return i, track.effects.index(effect)

    def apply_param(self, track: Track, effect: Effect, param: EffectParameter):
        """Push a parameter's current state (value and envelope)"""
        from .services import envelope_points
        where = self._where(track, effect)
        if where is None or param not in effect.parameters:
            return
        from .fades import envelope, is_fade
        if is_fade(effect.effect_id):
            # (the engine's amplitude, its envelope the fade: see fades.py;
            # moved out of where the file is read: the tracks given again,
            # with their windows; so are they when the project now ends
            # sooner, by more than the margin: not at each step by ear)
            if not self._in_window(track) or self._ends_sooner(track):
                self.reload_tracks()
                return
            self.engine.set_param(*where, 0, 1.0, envelope(effect))
            return
        if self._punched(track, effect):
            if param is effect.engine_parameters[0]:
                self.engine.set_param(*where, 0, float(param._base_value),
                                      self._punch_points(effect))
            return
        value, points = float(param._base_value), envelope_points(param)
        self.engine.set_param(*where, self._param_index(effect, param), value, points)

    PUNCHED_DB = -200.0     # (what a track punched is played at: nothing, at 24 bits)

    def set_punch(self, track: Optional[Track], start: float = 0.0, end: float = 0.0):
        """A track silent from start to end while that passage is recorded
        again (None: heard again).  In the engine only, by its volume,
        the first of its effects (they ring on into the passage): the
        project, so its screens and the recovery file, does not change.
        Its pieces there too: one may have a send of its own, or be
        soloed."""
        from . import pieces
        before = self._punch[0] if self._punch is not None else []
        tracks = [] if track is None else [track]
        if pieces.is_pieced(track):
            for piece in pieces.pieces(self.project, track, self._resolve_file):
                a, b = pieces.span(piece, self._resolve_file)
                if a < end + pieces.SAME_CUT and b > start - pieces.SAME_CUT:
                    tracks.append(piece)
        self._punch = (tracks, start, end) if tracks else None
        for t in before + [t for t in tracks if t not in before]:
            if self.engine is not None and self.engine_index(t) is not None:
                self._give_effects(t)

    def _punched(self, track: Track, effect: Effect) -> bool:
        return self._punch is not None and effect is track.volume_effect \
            and any(t is track for t in self._punch[0])

    def _punch_points(self, effect: Effect) -> list:
        """The volume's envelope with the passage silenced, as short
        crossfades will join the take there (bypassed: 0 dB elsewhere)"""
        from .layers import curve_value
        from .pieces import DEFAULT_LENGTH_MS
        from .services import envelope_points
        _, start, end = self._punch
        param = effect.engine_parameters[0]
        base = float(param._base_value) if effect.enabled else 0.0
        points = (envelope_points(param) if effect.enabled else None) or [(0.0, base)]
        half = DEFAULT_LENGTH_MS / 2000
        a, b = max(0.0, start - half), end + half
        silent = [(start + half, self.PUNCHED_DB), (end - half, self.PUNCHED_DB)]
        into = [p for p in points if p[0] < a] + [(a, curve_value(points, base, a))] \
            if start > 0 else [(0.0, self.PUNCHED_DB)]
        return into + silent + [(b, curve_value(points, base, b))] \
            + [p for p in points if p[0] > b]

    def param_value(self, track: Track, effect: Effect, param: EffectParameter,
                    seconds: float) -> Optional[float]:
        """What the engine plays for a parameter at a time (None if the
        engine does not have it)"""
        where = self._where(track, effect)
        if where is None or param not in effect.parameters:
            return None
        from .fades import is_fade
        if is_fade(effect.effect_id):
            return None         # (the engine has an amplitude for it)
        return self.engine.param_value(*where, self._param_index(effect, param), seconds)

    @staticmethod
    def _param_index(effect: Effect, param: EffectParameter) -> int:
        """A parameter's index in the engine (its on/off: EFFECT_ON)"""
        if param is effect.on_parameter:
            return import_mixengine().EFFECT_ON
        return effect.engine_parameters.index(param)

    def toggle_effect(self, track: Track, effect: Effect):
        effect.enabled = not effect.enabled
        if self.project:
            self.project.dirty = True
        where = self._where(track, effect)
        from .fades import is_fade
        if where is not None and (not self._in_window(track) or
                                  is_fade(effect.effect_id) and self._window_changed(track)):
            # (a fade, or what a fade-in after it needs: the part of the
            # file its sound needs changes with it)
            self.reload_tracks()
            return
        if where is not None:
            self.engine.set_enabled(*where, bool(effect.enabled))

    def toggle_mute(self, track: Track):
        """Toggle mute on a track.  A soloed track loses its solo and is
        muted: muting it means silencing it, which its solo would prevent
        (and toggling a mute it had would make it heard)."""
        if track.solo:
            track.solo = False
            track.mute = True
        else:
            track.mute = not track.mute
        self._update_muting()

    def solo_track(self, track: Track, solo: Optional[bool] = None):
        """Solo a track, or remove its solo (toggles by default).  Only
        one track is soloed at a time.  Mute flags are left alone: a muted
        track is heard while soloed, and muted again afterwards."""
        if solo is None:
            solo = not track.solo
        for t in self.project.tracks:
            t.solo = False
        track.solo = solo
        self._update_muting()

    def _update_muting(self):
        if self.project:
            self.project.dirty = True
        if self.engine is None or not self._has_tracks():
            return
        for i, muted in enumerate(self._mutes()):
            self.engine.set_mute(i, muted)
        self.engine.set_solo(self._solo_node())

    def route(self, track: Track, bus: Optional[Track]):
        """Send a track or bus to a bus (None: the mix track), the engine
        following at once.  ValueError if a bus would feed itself."""
        self.project.set_output(track, bus)
        self.apply_routing()

    def route_device(self, track: Track, name: Optional[str], label: Optional[str] = None):
        """Send a track, a bus or the master mix to a device (see
        Project.set_output_device), the engine following at once.  For
        the master mix, the project's device then counts, not --output.
        ValueError if something else plays to that device; RuntimeError
        if the master mix cannot play to it (the device as it was)."""
        if not track.is_mix:
            self.project.set_output_device(track, name, label)
            self.apply_routing()
            return
        before = (track.output_device, track.output_device_label, self.output)
        dirty = self.project.dirty
        self.project.set_output_device(track, name, label)
        self.output = None
        try:
            self._switch_master(self.master_target())
        except RuntimeError:
            track.output_device, track.output_device_label, self.output = before
            self.project.dirty = dirty
            raise

    def route_nowhere(self, track: Track):
        """Send a track or bus nowhere (see Project.set_output_nowhere),
        the engine following"""
        self.project.set_output_nowhere(track)
        self.apply_routing()

    def route_stem(self, track: Track, name: str):
        """Make a track or bus a stem (see Project.set_output_stem), the
        engine following"""
        self.project.set_output_stem(track, name)
        self.apply_routing()

    def apply_routing(self):
        """Give the engine where each track and bus goes, as the project
        has it (a bus added or removed: the tracks are given anew)"""
        if self.engine is None or not self._has_tracks():
            return
        if [t for t in self._order] != self.playing_tracks() + self.project.buses:
            self._load_tracks()
            return
        outputs = self._outputs(self._order, self._order[self._ntracks:])
        # (another device, or one fewer: the streams change, the tracks
        # given anew; else only what changed)
        def devices(outs):
            return [o for o in outs if isinstance(o, tuple) and o[0] == "device"]
        if devices(outputs) != devices(self._given):
            self._load_tracks()
            return
        try:
            for i, out in enumerate(outputs):
                if out != self._given[i]:
                    self.engine.set_output(i, out)
                    self._given[i] = out
        except RuntimeError:
            # (one at a time, a step can make a loop the whole does not:
            # two buses swapped; all given at once, checked once)
            self._load_tracks()
            return
        self._apply_lags()
        self.apply_moves()

    # ------------------------------------------------------------------
    # Transport
    # ------------------------------------------------------------------

    AT_END = 0.05     # seconds: playing from closer to the end starts over

    def _ready(self) -> bool:
        """Whether it can play: the output started again if PipeWire was
        not there, or went away, and is back"""
        if self.engine is None or not self._can_sound():
            return False
        if not self.engine.output_running():
            try:
                self._connect_output()
            except RuntimeError as e:
                # (these two were said when found)
                if str(e) not in (NO_PIPEWIRE, UNUSABLE_PIPEWIRE):
                    get_logger().error(f"Audio output: {e}")
                return False
        return True

    def _started(self):
        """After a transport command: what the ticker compares with"""
        self._seen = self.engine.state()
        self._start_ticker()

    def play(self) -> bool:
        if not self._ready():
            return False
        # At the end (reached, or sought to): from the start.  Not where
        # there is no end (no file, only an oscillator); not after
        # seeking back from the end, which leaves the engine's "ended" set,
        # nor in a passage repeated (paused: it goes on repeating).
        if not self.repeating and (self.get_length() or not self._makes_sound()) \
                and self.engine.state().position >= self.get_length() - self.AT_END:
            self._next_seek = None
            self.engine.seek(0.0)
        self._clips_base = self.engine.clips()
        self.engine.play()
        self._started()
        return True

    def pause(self, keep_repeat: bool = False):
        """Stop where it is (keep_repeat: a passage repeated stays so, and
        play goes on repeating it; else it is left)"""
        if self.engine is None or not self._has_tracks():
            return
        self.engine.stop()
        # (a seek waiting for the one under way: made now, where the keys
        # asked to go; stopped, it lands at once)
        with self._seek_lock:
            target, self._next_seek = self._next_seek, None
            if target is not None:
                self.engine.seek(target)
        if not (keep_repeat and self.repeating):
            self.engine.clear_loop()
            self._repeat = None
        self._seen = self.engine.state()

    def stop(self):
        """Stop playback and rewind"""
        self.pause()
        self.seek(0.0)

    def seek(self, seconds: float):
        """Go there (a passage repeated is left: playback goes on from
        there).  While playing with a seek under way (storage slow to
        answer, a network file system), the new one waits for it to land,
        and only the last one waiting is made then: a key held down
        (End, +8 s) goes on giving a moment of sound at each landing,
        rather than seeks replacing one another before any lands, until
        the old position runs dry (silence until the key is let go).
        From a local disk a seek lands between two key repeats: nothing
        waits."""
        if self.engine is None or not self._has_tracks():
            return
        if self._repeat:
            self.repeat_stop()
        self.sought = target = max(0.0, seconds)
        with self._seek_lock:
            if self.engine.seek_pending() and self.is_playing:
                self._next_seek = target
                self._start_ticker()
                return
            self._next_seek = None
            self.engine.seek(target)

    def _send_next_seek(self):
        """The seek waiting for the one under way, made once it landed"""
        with self._seek_lock:
            if self._next_seek is not None and not self.engine.seek_pending():
                target, self._next_seek = self._next_seek, None
                self.engine.seek(target)

    def set_forward(self):
        """Stopped: play forward at the next play (a stop leaves the
        direction as it was)"""
        if self.engine is not None and self._has_tracks():
            self.engine.set_reverse(False)
            self._seen = self.engine.state()

    def toggle_reverse(self) -> Optional[bool]:
        """Play backward (from playing forward or from a stop), or forward
        again when playing backward.  Returns True when now playing
        backward, False when forward, None if impossible.  Playing
        backward goes through the output the engine cached while playing
        forward (docs/technical/ENGINE_DESIGN.md, "Playing backward"); a loop
        (loop_play) plays its rendering, in both directions."""
        if not self._ready():
            return None
        reverse = not self.is_reversing
        if self.repeating:
            # (backward: rendered, to stay so when the mix changes)
            self.engine.set_loop(*self._repeat, rendered=reverse, faded=not reverse)
            self._prime_loop()
        self.engine.set_reverse(reverse)
        self._started()
        return reverse

    def _prime_loop(self):
        """Render the loop if the engine needs it (just set, or the mix
        changed): a rendered loop is silent until then.  In the
        background: the keys go on meanwhile (over a network, a rendering
        takes a second or two).  One rendering at a time; asked again
        meanwhile (a marker moved again), the latest loop only is rendered
        next, those in between skipped."""
        engine = self.engine
        if engine is None or not engine.loop_needs_prime():
            return
        with self._priming:
            self._prime_wanted = True
            if self._prime_thread is not None:
                return
            self._prime_thread = threading.Thread(target=self._rendering, daemon=True,
                                                  name="mixlab-loop-render")
            self._prime_thread.start()

    def _rendering(self):
        """The rendering thread: until no rendering is asked for.  Whatever
        a rendering raises (a panic in the engine too: not an Exception),
        the thread goes on, and says it is done when it ends: else it
        would seem busy, and no loop be rendered again."""
        try:
            while True:
                with self._priming:
                    if not self._prime_wanted:
                        return
                    self._prime_wanted = False
                engine = self.engine
                try:
                    if engine is not None and engine.loop_needs_prime():
                        engine.prime_loop()
                except RuntimeError as e:
                    get_logger().error(f"Rendering the loop: {e}")
                except BaseException as e:     # (a bug: logged with where)
                    where = traceback.extract_tb(e.__traceback__)[-1]
                    get_logger().error(f"Rendering the loop: {e!r} "
                                       f"({where.filename}:{where.lineno})")
        finally:
            with self._priming:
                self._prime_thread = None

    def wait_loop_rendered(self, timeout: float = 10.0) -> bool:
        """Wait for the loop's rendering, if any (tests, scripts)"""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self._priming:
                idle = self._prime_thread is None
            if idle and (self.engine is None or not self.engine.loop_needs_prime()):
                return True
            time.sleep(0.01)
        return False

    def set_speed(self, speed: float) -> bool:
        """Play at this speed, the pitch kept (what plays only: the mix
        and the export are not affected); False if not possible"""
        self.speed = speed
        if self.engine is None:
            return True
        try:
            self.engine.set_speed(speed)
        except RuntimeError as e:
            get_logger().error(f"Speed {speed:g}: {e}")
            return False
        return True

    def loop_play(self, start: float, end: float, backward: bool = False) -> bool:
        """Play [start, end) over and over, from its start, or backward
        from its end; calling it again while looping changes the region
        and restarts it at once.  The loop is rendered first (in silence:
        a fraction of a second), from a few seconds before its start, so
        that every pass sounds as when playing through, in either
        direction (its end fades into what precedes its start in 5 ms);
        a change to the mix renders it again.  The rendering goes on in
        the background (see _prime_loop)."""
        if not self._ready():
            return False
        start = max(0.0, start)
        end = max(end, start + 0.05)
        self._repeat = None
        self.engine.set_loop(start, end, rendered=True)
        self._next_seek = None
        self.engine.seek(end if backward else start)
        self.engine.set_reverse(backward)
        self.engine.play()
        self._prime_loop()
        self._started()
        return True

    @property
    def repeating(self) -> Optional[tuple]:
        """The passage repeated, (start, end), or None (paused too: it
        stays repeated)"""
        if not self._repeat:
            return None
        s = self._state()
        return self._repeat if s and s.looping else None

    def repeat_play(self, start: float, end: float, backward: bool = False,
                    play: bool = True, at: Optional[float] = None) -> Optional[tuple]:
        """Play [start, end) over and over, from its start (backward: from
        its end; at: from there, within it), until r, ESC or a seek (play False: paused there, Space
        plays it; a pause leaves it repeated: pause(keep_repeat=True)).  Forward, the mixer plays it
        (not a rendering): a change to the mix is heard at once, and its
        wrap fades out and in as a seek.  Backward, it plays rendered (as
        the marker fine-tune's loop): a change to the mix renders it
        again, in silence meanwhile, and it goes on backward.  Returns the
        passage as played (kept inside the project), or None."""
        if not self._ready():
            return None
        length = self.get_length()
        span = end - start
        if length:
            span = min(span, length)
            start = min(start, length - span)
        start = max(0.0, start)
        end = start + span
        self.engine.set_loop(start, end, rendered=backward, faded=not backward)
        self._next_seek = None
        first = end if backward else start
        if at is not None:
            # (short of its ends: past one, it would play on, not over again)
            short = min(0.05, span / 2)
            first = max(start + short, min(at, end)) if backward else max(start, min(at, end - short))
        self.engine.seek(first)
        self.engine.set_reverse(backward)
        if play:
            self.engine.play()
        self._repeat = (start, end)
        self._prime_loop()
        self._started()
        return self._repeat

    def repeat_stop(self):
        """Stop repeating: playback goes on from where it is"""
        self._repeat = None
        if self.engine is not None:
            self.engine.clear_loop()

    def loop_stop(self):
        """Stop the loop, and forget it (even when it stopped by itself:
        playing backward until the cached output ran out)"""
        s = self._state()
        if s and s.looping:
            self.pause()

    # ------------------------------------------------------------------
    # Ticker: positions, meters, what the engine does by itself
    # ------------------------------------------------------------------

    def mix_meter(self) -> tuple:
        """(the limiter's largest gain reduction over the last second, in
        dB (<= 0), frames clipped since playback last started)"""
        if self.engine is None:
            return 0.0, 0
        now = time.monotonic()
        self._reductions = [(t, r) for t, r in self._reductions if now - t < 1.0]
        self._reductions.append((now, self.engine.limiter_reduction_db()))
        clips = self.engine.clips()
        if clips < self._clips_base:
            self._clips_base = 0          # new tracks: the engine counts afresh
        return min(r for _, r in self._reductions), clips - self._clips_base

    def peaks(self) -> Dict[Track, float]:
        """Every track's peak since the last call (linear), the mix
        track's included (before the limiter: see track_peak)"""
        if self.engine is None or self.project is None:
            return {}
        values = self.engine.track_peaks()
        peaks = {t: values[i] for i, t in enumerate(self._order) if i < len(values)}
        peaks[self.project.mix_track] = max(self.engine.mix_peaks())
        return peaks

    def track_peak(self, track: Track) -> Optional[float]:
        """Peak of a track since the last call (linear), or None; the mix
        track's: before the limiter, as its volume sets it (beyond full
        scale, the limiter's work)"""
        i = self.engine_index(track)
        if self.engine is None or i is None:
            return None
        if track is self.project.mix_track:
            return max(self.engine.mix_peaks(), default=None)
        peaks = self.engine.track_peaks()
        return peaks[i] if i < len(peaks) else None

    def _start_ticker(self):
        if self._ticker and self._ticker.is_alive():
            return
        self._ticker = threading.Thread(target=self._tick_loop, daemon=True)
        self._ticker.start()

    def _stop_ticker(self):
        thread, self._ticker = self._ticker, None
        if thread and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def _tick_loop(self):
        # (the output's underruns while nothing was watched: not reported)
        if self.engine is not None:
            self._xruns = self.engine.xruns()
        while self._ticker is threading.current_thread():
            playing = self._tick()
            if self.on_tick:
                self.on_tick()
            # (a take the stop ends comes from the writer a moment after:
            # watched for until it has; a monitor track on: its meter)
            if not playing and not self._take_pending() and self.monitoring() is None:
                break
            time.sleep(self.TICK)
        if self._ticker is threading.current_thread():
            self._ticker = None

    def _take_pending(self) -> bool:
        """A take under way whose end was not seen yet"""
        return self.recording is not None and self.take_ended is None

    def _tick(self) -> bool:
        """Report what the engine did by itself since last seen; returns
        whether it plays"""
        if self.engine is None or not self._has_tracks():
            return False
        if self.engine.output_lost() and self.engine.state().playing:
            # Nothing moves any more.  Stopped there (a take ends, below)
            self._stop_output()
            self.engine.stop()
            self.no_output = "PipeWire closed the output"
            get_logger().error("PipeWire stopped, or closed the output: playback stopped with it")
            if self.on_event:
                self.on_event(NO_OUTPUT)
        ended = None
        with self._take_lock:
            if self.recording is not None and self.take_ended is None:
                try:
                    ended = self.engine.recording_ended()
                    if ended is None and not self.engine.state().playing:
                        # (stopped: the take ends there, begun or not; a
                        # take never begun is not reported by itself)
                        ended = self.engine.stop_recording() or {}
                except RuntimeError as e:
                    get_logger().error(f"Recording: {e}")
                    ended = {"failed": str(e)}
                if ended is not None:
                    self.take_ended = ended
        if ended is not None and self.on_event:
            self.on_event(TAKE_ENDED)
        self._send_next_seek()
        self._check_plugin_output()
        self._check_moves()
        self._check_starving()
        self._check_xruns()
        self._check_mixing_threads()
        # A loop the mix changed under: rendered again (silent meanwhile)
        self._prime_loop()
        now, seen = self.engine.state(), self._seen
        self._seen = now
        if seen is not None and self.on_event:
            if seen.playing and not now.playing and now.ended:
                self.on_event(ENDED)
            elif seen.playing and seen.reverse and not now.reverse:
                self.on_event(EXHAUSTED if now.exhausted else FORWARD)
        return now.playing

    def _check_plugin_output(self):
        """Log when plugins produced NaN or infinities (replaced with
        silence): at once, then summed (see logger.Repeated)"""
        count = self.engine.nonfinite()
        if count < self._nonfinite:
            self._nonfinite = 0       # new tracks: the engine counts afresh
        new, self._nonfinite = count - self._nonfinite, count
        self._nonfinite_log.note(new, self._nonfinite_source() if new else None)

    def _check_starving(self):
        """Log when playback paused, the tracks' audio not decoded in
        time (summed as above)"""
        count = self.engine.pauses()
        if count < self._pauses:
            self._pauses = 0          # new tracks: the engine counts afresh
        new, self._pauses = count - self._pauses, count
        self._pauses_log.note(new)

    def _check_xruns(self):
        """Log when the sound was interrupted: the output's cycles done
        too late, or skipped (see output::Xruns; summed as above)"""
        late, gaps = self.engine.xruns()
        seen_late, seen_gaps = self._xruns
        if late < seen_late or gaps < seen_gaps:
            seen_late = seen_gaps = 0     # a new output: it counts afresh
        self._xruns = (late, gaps)
        new_late, new_gaps = late - seen_late, gaps - seen_gaps
        # (a cycle done late often makes the next one late to start too:
        # counted once)
        new = max(new_late, new_gaps)
        why = None
        if new_late:
            why = "the mix took longer than the sound it makes"
        elif new_gaps:
            why = "the audio system skipped cycles"
        self._xruns_log.note(new, why)

    def _nonfinite_source(self) -> Optional[str]:
        """The plugin whose output had the last non-finite samples, and
        its track: "Calf Compressor (lv2:...) on Vocals"; None if not
        known (an older engine, or the tracks changed since)"""
        try:
            at = self.engine.nonfinite_at()
        except AttributeError:
            return None
        found = self._effect_at(at)
        if found is None:
            return None
        track, effect = found
        return f"{effect.name} ({effect.effect_id}) on {track.name}"

    def _effect_at(self, at):
        """The track and effect at an engine's (node, effect), None if not
        known"""
        if at is None or self.project is None:
            return None
        node, fx = at
        mixengine = import_mixengine()
        if node == mixengine.MASTER:
            track = self.project.mix_track
        elif node < len(self._order):
            track = self._order[node]
        else:
            return None
        if not 0 <= fx < len(track.effects):
            return None
        return track, track.effects[fx]

    def _check_moves(self):
        """Log when an effect is no more moved: moving it changed its
        latency, a jump of the sound each time"""
        found = self._effect_at(self.engine.move_stopped())
        if found is not None:
            track, effect = found
            get_logger().warning(f"{effect.name} on {track.name}: its latency changes as an "
                                 "envelope send moves it, so it is not moved any more")

    def envelope_send(self, track: Track, effect: Effect) -> Optional[tuple]:
        """What an envelope send does: (the highest level heard since last
        asked, 0 to 1; how much it moves by now, in its Depth's unit), None
        if the engine moves nothing with it"""
        where = self._where(track, effect)
        return self.engine.envelope_send(*where) if where is not None else None

    def _check_mixing_threads(self):
        """Log (once) when the threads helping the real-time one mix were
        refused its priority: it then mixes alone, which may not keep up
        at high speeds on a slow machine"""
        if not self._rt_refused_said and self.engine.rt_refused():
            get_logger().warning("The mixing threads were refused real-time priority "
                                 "(RealtimeKit): the audio thread mixes alone until "
                                 "they get it (asked again later)")
            self._rt_refused_said = True

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def render_to_file(self, output_path: str, progress=None,
                       cancel: Optional[threading.Event] = None,
                       settings=None) -> Optional[dict]:
        """Export the mix to a file (blocking; run it in a worker thread):
        as settings say (an ExportSettings: its range, format...; None:
        the whole mix, 24-bit FLAC).  The engine takes a copy of the mix when it starts:
        playback and changes go on meanwhile.  The file is written under a
        temporary name and only replaces output_path once complete.
        Returns what was written if completed ({clipped, loudness,
        true_peak, sample_peak}: see Engine.export), None if cancelled."""
        if not self.project or self.engine is None:
            raise RuntimeError("No project loaded")
        logger = get_logger()
        self.exporting = True
        try:
            options = export_options(settings, self.project.sample_rate)
            start, end = options.get('start') or 0.0, options.get('end') or self.engine.length()
            if end <= start:
                raise RuntimeError("Nothing to export: the end does not come after the start")
            logger.info(f"Exporting {end - start:.1f}s ({start:.3f} to {end:.3f}) to "
                        f"{output_path}: {describe_format(settings, self.project.sample_rate)}")
            start = time.monotonic()

            def report(fraction):
                if progress:
                    progress(fraction * 100.0)
                return not (cancel is not None and cancel.is_set())
            result = self.engine.export(output_path, progress=report, **options)
            logger.info(f"Export {'completed' if result else 'stopped'} "
                        f"after {time.monotonic() - start:.1f}s")
            if result:
                logger.info(f"Export: {describe_export(result)}")
            for e in self.engine.errors():
                logger.warning(f"Decoding: {e}")
            return result
        finally:
            self.exporting = False

    # ------------------------------------------------------------------
    # Recording (docs/technical/RECORDING_DESIGN.md)
    # ------------------------------------------------------------------

    def _take_input(self):
        """The engine takes the input chosen (its offset applied).  The
        outputs then opened anew, joining it, stopped: an output opened
        before the input and joined by it plays later than one joining
        it, by as much as 28 ms (USB speakers, a USB microphone), with
        nothing PipeWire reports telling which; the latencies are
        measured so (measure_input_offset), and so a take must have
        them.  (Taken while playing: left as they are, not cut.)"""
        apart = self._apart()
        if self._input_taken == self.input and self._input_apart == apart:
            return
        # (the one taken closed first, whether the other opens or not)
        self._input_taken = None
        self.engine.start_input(None if self.input == "none" else self.input, apart)
        self._input_taken, self._input_apart = self.input, apart
        # (on its own clock, it changes nothing for the outputs)
        if self.input != "none" and not apart and self.engine.output_running() \
                and not self.is_playing:
            self._stop_output()
            self._start_main(self._target)

    def _apart(self) -> bool:
        """Whether the input is taken on its own clock: on the same card as
        every output playing, and heard through no monitor track (its
        sound must come in the outputs' cycles).  Else PipeWire makes it
        follow the outputs' clock, or them its own, and what is recorded
        slides against what is heard for some seconds."""
        if self.input == "none" or self._target in (None, SILENT) \
                or self.monitoring() is not None:
            return False
        return one_clock(self.input or "", [self._target] + [
            out[1] for out in self._given if isinstance(out, tuple) and out[0] == "device"])

    # A just-opened output's latency is taken as settled once it has held
    # this long (three cycles of 1024 frames at 48 kHz, and a bit), and is
    # waited for this long at most
    LATENCY_HELD_SECONDS = 0.08
    LATENCY_WAIT_SECONDS = 0.6

    def _await_output_latency(self):
        """Wait for a just-opened output's latency to hold.  Over its
        first cycles the device's buffer fills and the latency PipeWire
        reports grows (1095, 2119, then 2631 frames on a USB interface),
        so what is heard slips later twice.  A take begun meanwhile was
        placed by positions that then went back: seen as a jump of the
        playback, it ended after a few ms, and in a project with nothing
        else to play the end of the project stopped everything.  No
        latency reported (the silent output, tests): nothing to wait
        for."""
        end = time.monotonic() + self.LATENCY_WAIT_SECONDS
        last, since = None, time.monotonic()
        while time.monotonic() < end:
            latency = self.engine.output_latency()
            if latency is None:
                return
            now = time.monotonic()
            if latency != last:
                last, since = latency, now
            elif latency > 0 and now - since >= self.LATENCY_HELD_SECONDS:
                return
            time.sleep(0.005)

    def _heard_node(self) -> Optional[str]:
        """The device the master mix plays to, by node (None: silent)"""
        target = self._target
        if target in (None, SILENT):
            return None
        return target or default_node("output")

    def set_input(self, name: str) -> Optional[Track]:
        """Record from another input (taken at the next take).  A monitor
        track on is of the input before: turned off, and returned"""
        track = self.monitoring() if self.recording is None and name != self.input else None
        if track is not None:
            self.set_monitor(track, False)
            self.project.dirty = True
        if self.recording is None and self._input_taken is not None and name != self.input:
            self.engine.stop_input()
            self._input_taken = None
        self.input = name
        return track

    def start_recording(self, path: str, track: Optional[Track]):
        """Record a take to `path`, for a track (None: a new one), playing
        from the position if stopped: mono if the input has one channel,
        else stereo (PipeWire gives the engine two: a mono input on both).
        RuntimeError if the input cannot be taken."""
        if self.project is None:
            raise RuntimeError("no project")
        if self.engine is None or self.engine.sample_rate != self.project.sample_rate:
            # (a project with no tracks yet: an engine all the same, the
            # take its first track)
            self.load_project(self.project)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._take_input()
        if self._target is not None and not self.engine.output_running():
            # (it could not be started again earlier: nothing would play,
            # nor be recorded)
            self._connect_output()
            self._take_input()
        if self._output_fresh and not self.is_playing:
            self._await_output_latency()
        self._output_fresh = False
        # (given at every take: a device's lag may have changed since)
        self.engine.set_input_offset(take_offset(self.input, self._heard_node(),
                                                 self.engine.sample_rate))
        mono = self.input != "none" and input_channels(self.input) == 1
        # (under the lock: the ticker would end a take seen not playing)
        with self._take_lock:
            self.take_ended = None
            self.engine.record(path, mono)
            self.recording = {"path": path, "track": track}
            if not self.is_playing:
                # (from where it is, even the end: no going back to the
                # start, as play does there)
                self._clips_base = self.engine.clips()
                self.engine.play()
                self._started()

    def stop_recording(self) -> Optional[dict]:
        """End the take: {"path", "start" (seconds), "frames", "track"},
        None if nothing was recorded (or no take under way); RuntimeError
        if it could not be written"""
        with self._take_lock:
            if self.recording is None:
                return None
            rec, self.recording = self.recording, None
            if self.take_ended is not None:
                take, self.take_ended = self.take_ended, None
            else:
                take = self.engine.stop_recording()
        if take and "failed" in take:
            raise RuntimeError(take["failed"])
        return dict(take, track=rec["track"]) if take else None

    def input_levels(self) -> Optional[tuple]:
        """(peak left, peak right, frames clipped, lost, recorded), None
        without an input"""
        return self.engine.input_levels() if self.engine is not None else None

    # ------------------------------------------------------------------
    # Debugging
    # ------------------------------------------------------------------

    def describe(self) -> str:
        """Describe what the engine plays"""
        if not self.project or self.engine is None:
            return "Engine not running"
        lines = [f"mixengine at {self.engine.sample_rate} Hz, output "
                 f"{'running' if self.engine.output_running() else 'stopped'}, "
                 f"{self._state() or 'no tracks'}"]
        decoded, evicted, cache_s = self.engine.cache_stats()
        lines.append(f"cache: {cache_s:.0f} s, {decoded} pages decoded, {evicted} rows evicted; "
                     f"{self.engine.pauses()} starvation pauses")
        for name, late, made_up in self.engine.outputs_late():
            lines.append(f"device {name or 'the default'}: its driver has it {1000 * late:+.1f} ms "
                         f"after the master mix's, {1000 * made_up:+.1f} made up for")
        mutes = self._mutes() if self._order else []
        from .services import envelope_points
        master = import_mixengine().MASTER
        mix = self.project.mix_track
        rows = [(master, mix, f"master mix, to {self.project.output_text(mix)}")]
        rows += [(i, t, f"{'bus' if t.is_bus else 'track'} {i}: {t.name}"
                         f"{' (muted)' if mutes[i] else ''}, to {self.project.output_text(t)}")
                 for i, t in enumerate(self._order)]
        for i, t, title in rows:
            lines.append(title)
            for j, e in enumerate(t.effects):
                missing = " (not available)" if (i, j) in self._missing else ""
                params = ", ".join(f"{p.name}={p._base_value}"
                                   + (" (envelope)" if envelope_points(p) else "")
                                   for p in e.parameters)
                lines.append(f"  {e.effect_id}{missing}{'' if e.enabled else ' [bypassed]'}: {params}")
        return "\n".join(lines)
