# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The audio devices of the machine, as PipeWire has them, and what MixLab
does with each (the Devices view: docs/technical/DEVICES_DESIGN.md)"""

import json
import subprocess
import threading
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class Device:
    """A PipeWire sink (an output) or source (an input)"""
    kind: str                       # "output" or "input"
    name: str                       # its node name
    label: str
    description: str = ""
    state: str = ""                 # running, idle, suspended; "not there"
    rate: Optional[int] = None
    channels: Optional[int] = None
    format: str = ""
    default: bool = False           # PipeWire's default sink or source
    card: Optional[int] = None      # its ALSA card's number
    card_name: str = ""
    alsa_path: str = ""
    node_id: Optional[int] = None   # PipeWire's object id (wpctl)
    playing: str = ""               # the format it plays in now (format_of)
    accepts: str = ""               # the formats it accepts
    monitors: str = ""              # an input made of an output: its node
    monitors_label: str = ""        # and its label
    users: List[str] = field(default_factory=list)


def pw_objects() -> list:
    """What pw-dump says (empty if PipeWire cannot be asked); while the
    shared monitor runs, what it keeps up to date (see subscribe)"""
    objects = monitored_objects()
    if objects:
        return objects
    try:
        out = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=10).stdout
        return json.loads(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        return []


class Monitor:
    """PipeWire's objects as `pw-dump --monitor` tells them: all of them
    first, then each one added, changed or removed, as PipeWire announces
    it.  Nothing polls: the reading blocks until PipeWire says something.
    One runs at a time, shared by whatever follows PipeWire (see
    subscribe)."""

    COMMAND = ["pw-dump", "--monitor", "--no-colors"]

    def __init__(self, command: Optional[List[str]] = None):
        self.command = command or self.COMMAND
        self._lock = threading.Lock()
        self._objects: dict = {}
        self._process: Optional[subprocess.Popen] = None
        self._stopped = False

    def run(self, on_batch) -> bool:
        """Read until the monitor ends (stopped, or PipeWire gone), calling
        on_batch(objects) after each batch PipeWire sends; whether it ran
        at all"""
        try:
            process = subprocess.Popen(self.command, stdout=subprocess.PIPE,
                                       stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return False
        with self._lock:
            self._process = process
            stopped = self._stopped
        if stopped:
            process.terminate()
        try:
            lines: List[str] = []
            for line in process.stdout:
                lines.append(line)
                # (each batch an array, its brackets on lines of their own)
                if line.rstrip("\n") != "]":
                    continue
                try:
                    batch = json.loads("".join(lines))
                except ValueError:
                    batch = []
                lines = []
                self._apply(batch if isinstance(batch, list) else [])
                on_batch(self.current())
        finally:
            process.stdout.close()
            if process.poll() is None:
                process.terminate()
            process.wait()
        return True

    def _apply(self, batch: list):
        """A batch: objects added or changed whole, removed ones as their
        id with "info": null"""
        with self._lock:
            for obj in batch:
                if not isinstance(obj, dict) or "id" not in obj:
                    continue
                if obj.keys() == {"id", "info"} and obj["info"] is None:
                    self._objects.pop(obj["id"], None)
                else:
                    self._objects[obj["id"]] = obj

    def current(self) -> list:
        with self._lock:
            return list(self._objects.values())

    def stop(self):
        """End the monitor (from any thread): run returns"""
        with self._lock:
            self._stopped = True
            process = self._process
        if process is not None and process.poll() is None:
            process.terminate()


# The shared monitor: one `pw-dump --monitor` for all that follow
# PipeWire (the devices screens, the outputs waiting for their device),
# running while any does.  If it ends by itself (PipeWire restarted), it
# is started again after MONITOR_RETRY seconds, or five times that if
# pw-dump could not be run at all.  The last subscriber gone, it ends
# MONITOR_LINGER seconds later unless another comes meanwhile (moving
# from one devices screen to the next leaves and subscribes again).
MONITOR_RETRY = 2.0
MONITOR_LINGER = 0.5

_shared = threading.Condition()
_subscribers: dict = {}     # (id: [callback, whether it has been given objects])
_next_id = 0
_monitor: Optional[Monitor] = None
_server: Optional[threading.Thread] = None


class Subscription:
    """A follower of the shared monitor; close() to stop following"""

    def __init__(self, key: int):
        self._key = key

    def close(self):
        with _shared:
            if _subscribers.pop(self._key, None) is None or _subscribers:
                return
        threading.Timer(MONITOR_LINGER, _end_if_unfollowed).start()


def subscribe(callback) -> Subscription:
    """Follow PipeWire: callback(objects, fresh) after each change it
    announces, with all its objects (fresh: the first objects this
    follower is given, all of PipeWire then, or all of it again after the
    monitor started anew).  A follower coming while the monitor runs is
    given what it has at once, from the calling thread; later calls come
    from the monitor's thread."""
    global _next_id, _server
    with _shared:
        _next_id += 1
        key = _next_id
        entry = [callback, False]
        _subscribers[key] = entry
        objects = _monitor.current() if _monitor is not None else []
        if objects:
            entry[1] = True
        if _server is None:
            _server = threading.Thread(target=_serve, daemon=True, name="pipewire-monitor")
            _server.start()
    if objects:
        callback(objects, True)
    return Subscription(key)


def monitored_objects() -> list:
    """PipeWire's objects as the shared monitor has them ([] if none runs)"""
    with _shared:
        monitor = _monitor
    return monitor.current() if monitor is not None else []


def _end_if_unfollowed():
    with _shared:
        monitor = _monitor if not _subscribers else None
    if monitor is not None:
        monitor.stop()


def _serve():
    """The shared monitor's thread: a monitor while anything follows,
    each batch given to every follower"""
    global _monitor, _server
    restarted = False
    while True:
        with _shared:
            if not _subscribers:
                _monitor = _server = None
                return
            monitor = _monitor = Monitor()
            if restarted:
                # (all of PipeWire again: fresh for everyone)
                for entry in _subscribers.values():
                    entry[1] = False

        def batch(objects):
            with _shared:
                followers = list(_subscribers.values())
            for entry in followers:
                fresh = not entry[1]
                entry[1] = True
                try:
                    entry[0](objects, fresh)
                except Exception as e:      # (a follower's bug: logged, not fatal)
                    from .logger import get_logger
                    get_logger().error(f"Following PipeWire: {e!r}")
        ran = monitor.run(batch)
        with _shared:
            if not _subscribers:
                _monitor = _server = None
                return
        restarted = True
        if monitor._stopped:
            continue        # (ended as a follower came back: at once)
        # (ended by itself: PipeWire restarted, or pw-dump missing)
        import time
        time.sleep(MONITOR_RETRY if ran else MONITOR_RETRY * 5)


def stop_monitoring():
    """Every follower dropped and the shared monitor ended at once (the
    tests, between one and the next)"""
    global _monitor, _server
    with _shared:
        _subscribers.clear()
        monitor, server = _monitor, _server
    if monitor is not None:
        monitor.stop()
    if server is not None:
        server.join(5)
    with _shared:
        _monitor = _server = None


def label_of(props: dict) -> str:
    """How a node is shown: its description, or its device's short name
    and profile when the description lacks that name (PipeWire's device
    database may describe a card as another: "Audioengine 2+" speakers
    as a TaoTronics headset)"""
    name = props.get("node.name", "")
    description = props.get("node.description", name)
    nick = props.get("node.nick", "")
    if nick and nick.lower() not in description.lower():
        return " ".join(x for x in (nick, props.get("device.profile.description", "")) if x)
    return description


def device_label(name: str) -> str:
    """How a device is shown, by its node name (the name itself if it
    is not there)"""
    outputs, inputs = scan()
    return next((d.label for d in outputs + inputs if d.name == name), name)


def sample_format(name: str) -> str:
    """A sample format said: "16-bit (S16LE)", "32-bit float (F32LE)"
    """
    import re
    m = re.match(r"([SUF])(\d+)(?:_(\d+))?", name or "")
    if not m:
        return name
    kind, bits, container = m.groups()
    text = f"{bits}-bit" + (" float" if kind == "F" else "")
    if container:
        text += f" in {container}"
    return f"{text} ({name})"


def _choices(value) -> list:
    """A format's value as PipeWire gives it: a value, or a choice
    ({"default", "alt1"...}) or a range ({"default", "min", "max"})"""
    if not isinstance(value, dict):
        return [value]
    alts = [v for k, v in value.items() if k.startswith("alt")]
    if alts:
        return list(dict.fromkeys(alts))
    if "min" in value and "max" in value:
        return [("range", value["min"], value["max"], value.get("default"))]
    return [value.get("default")]


def device_takes_rate(obj: dict, rate: int) -> bool:
    """Whether a node's formats (its EnumFormat) include this rate, a
    value, a choice or a range"""
    info = obj.get("info") if isinstance(obj.get("info"), dict) else {}
    for entry in _raw((info.get("params") or {}).get("EnumFormat")):
        for r in _choices(entry.get("rate")):
            if isinstance(r, tuple) and r[1] <= rate <= r[2]:
                return True
            if r == rate:
                return True
    return False


def clock_rates(objects: list) -> Tuple[Optional[int], List[int]]:
    """PipeWire's graph rate (clock.rate) and the rates it may switch the
    hardware to (clock.allowed-rates), from its settings metadata"""
    rate, allowed = None, []
    for obj in objects:
        if not str(obj.get("type", "")).endswith("Metadata") \
                or (obj.get("props") or {}).get("metadata.name") != "settings":
            continue
        for entry in obj.get("metadata") or []:
            value = entry.get("value")
            if entry.get("key") == "clock.rate":
                try:
                    rate = int(value)
                except (TypeError, ValueError):
                    pass
            elif entry.get("key") == "clock.allowed-rates":
                text = value if isinstance(value, str) else json.dumps(value)
                allowed = [int(x) for x in text.strip("[] ").replace(",", " ").split()
                           if x.isdigit()]
    return rate, allowed


def rate_note(rate: int, node: Optional[str], objects: Optional[list] = None) -> Tuple[str, str]:
    """What PipeWire does with the master mix at this rate, on its device
    (node: its node name, "" the default, None silent): ("the X plays it
    as it is" or "PipeWire converts it to N Hz for the X", and what would
    let the device play it as it is, "" if nothing or not known)"""
    if node is None:
        return "", ""
    objects = pw_objects() if objects is None else objects
    if node == "":
        node = next((d.name for d in scan(objects)[0] if d.default), "")
    sink = next((o for o in objects if isinstance(o.get("info"), dict)
                 and (o["info"].get("props") or {}).get("node.name") == node), None)
    if sink is None:
        return "", ""
    label = label_of(sink["info"].get("props") or {})
    clock, allowed = clock_rates(objects)
    allowed = allowed or ([clock] if clock else [])
    takes = device_takes_rate(sink, rate)
    if takes and rate in allowed:
        return f"{label} plays it as it is", ""
    # (the graph's rate not known: converted, to what not said)
    note = (f"PipeWire converts it to {clock} Hz for {label}" if clock
            else f"PipeWire converts it for {label}")
    if takes:
        return note, (f"{label} could play it as it is if PipeWire's clock.allowed-rates "
                      "included it")
    return note, f"{label} does not take {rate} Hz"


def format_of(entry: dict) -> str:
    """A format (or the formats an EnumFormat entry allows) said:
    "48000 Hz, 16-bit (S16LE), 2 channels (FL FR)"; choices with "or",
    a range of rates "32000 to 48000 Hz"
    """
    parts = []
    rates = _choices(entry.get("rate"))
    if rates and rates[0] is not None:
        if isinstance(rates[0], tuple):
            _, low, high, default = rates[0]
            parts.append(f"{low} to {high} Hz" + (f" ({default} by default)" if default else ""))
        else:
            parts.append(" or ".join(str(r) for r in rates) + " Hz")
    formats = [f for f in _choices(entry.get("format")) if f]
    if formats:
        parts.append(" or ".join(sample_format(f) for f in formats))
    channels = _choices(entry.get("channels"))
    if channels and channels[0] is not None and not isinstance(channels[0], tuple):
        parts.append(layout_text(channels[0], entry.get("position")))
    return ", ".join(parts)


# PipeWire's channel positions, said
POSITIONS = {
    "MONO": "mono", "FL": "front left", "FR": "front right", "FC": "front center",
    "LFE": "subwoofer", "SL": "side left", "SR": "side right", "RL": "rear left",
    "RR": "rear right", "RC": "rear center", "FLC": "front left of center",
    "FRC": "front right of center", "TC": "top center", "TFL": "top front left",
    "TFR": "top front right", "TFC": "top front center", "TRL": "top rear left",
    "TRR": "top rear right", "TRC": "top rear center", "LFE2": "second subwoofer",
}


def layout_text(n: int, position) -> str:
    """Channels said: "stereo", "mono", else their count and positions in
    full ("6 channels: front left, front right, ..."; AUX0: "channel 1")"""
    position = position if isinstance(position, list) else []
    if position == ["FL", "FR"] or (n == 2 and not position):
        return "stereo"
    if position == ["MONO"] or (n == 1 and not position):
        return "mono"
    named = [POSITIONS.get(p) or (f"channel {int(p[3:]) + 1}" if p.startswith("AUX")
                                  and p[3:].isdigit() else p) for p in position]
    count = f"{n} channel{'s' if n != 1 else ''}"
    return f"{count}: {', '.join(named)}" if named else count


def _raw(entries) -> list:
    return [e for e in entries or [] if isinstance(e, dict) and e.get("mediaSubtype") == "raw"]


def _channels(props: dict) -> Optional[int]:
    """A node's channels: their number, else as many as positions"""
    try:
        return int(props["audio.channels"])
    except (KeyError, TypeError, ValueError):
        positions = str(props.get("audio.position") or "").strip("[] ").replace(",", " ").split()
        return len(positions) or None


def scan(objects: Optional[list] = None) -> Tuple[List[Device], List[Device]]:
    """The outputs and the inputs, in PipeWire's order (objects: pw-dump's,
    read if not given)"""
    objects = pw_objects() if objects is None else objects
    defaults = {}
    parents = {}
    for o in objects:
        if o.get("type") == "PipeWire:Interface:Metadata":
            for m in o.get("metadata") or []:
                if m.get("key") in ("default.audio.sink", "default.audio.source"):
                    value = m.get("value")
                    if isinstance(value, dict):
                        defaults[m["key"]] = value.get("name")
        elif o.get("type") == "PipeWire:Interface:Device":
            parents[o.get("id")] = (o.get("info") or {}).get("props") or {}
    outputs, inputs = [], []
    for o in objects:
        info = o.get("info") or {}
        props = info.get("props") or {}
        kind = {"Audio/Sink": "output", "Audio/Source": "input"}.get(props.get("media.class"))
        if o.get("type") != "PipeWire:Interface:Node" or kind is None:
            continue
        parent = parents.get(props.get("device.id"), {})
        card = parent.get("api.alsa.card", props.get("api.alsa.card"))
        try:
            card = int(card) if card is not None else None
        except (TypeError, ValueError):
            card = None
        name = props.get("node.name", "")
        key = "default.audio.sink" if kind == "output" else "default.audio.source"
        device = Device(
            kind=kind, name=name, label=label_of(props),
            description=props.get("node.description", name),
            state=str(info.get("state") or ""),
            rate=props.get("audio.rate"), channels=_channels(props),
            format=str(props.get("audio.format") or ""),
            default=defaults.get(key) == name, card=card,
            card_name=str(parent.get("alsa.card_name") or parent.get("device.description") or ""),
            alsa_path=str(props.get("api.alsa.path") or ""), node_id=o.get("id"),
            playing="; ".join(format_of(e) for e in _raw((info.get("params") or {}).get("Format"))),
            accepts="; ".join(format_of(e) for e in _raw((info.get("params") or {})
                                                         .get("EnumFormat"))))
        (outputs if kind == "output" else inputs).append(device)
    return outputs, inputs + [monitor_of(o) for o in outputs if o.name in monitored_set()]


def monitored_set() -> set:
    from .engine import monitored_outputs
    return set(monitored_outputs())


def monitor_of(output: Device) -> Device:
    """An output as an input: what it plays (its monitor)"""
    return Device("input", f"{output.name}.monitor", f"What {output.label} plays",
                  state=output.state, rate=output.rate, channels=output.channels,
                  format=output.format, playing=output.playing, accepts=output.accepts,
                  monitors=output.name, monitors_label=output.label)


def with_users(interface, outputs: List[Device], inputs: List[Device]):
    """What MixLab does with each (Device.users), from what the engine was
    given: the master mix's device, the tracks' and buses' outputs, the
    input; the devices chosen but not there added, "not there"."""
    ctl = interface.controller
    project = interface.project
    if ctl is None:
        return outputs, inputs
    by_name = {d.name: d for d in outputs}
    _input_users(ctl, by_name, inputs)
    if project is None:
        # (the input chosen all the same: no project needed for that)
        return outputs, inputs
    from .engine import SILENT
    target = getattr(ctl, "_target", None)
    if target is not None and target != SILENT:
        master = (by_name.get(target) if target
                  else next((d for d in outputs if d.default), None))
        if master is not None:
            master.users.append(project.mix_track.name)
    given = getattr(ctl, "_given", None) or []
    default = next((d for d in outputs if d.default), None)
    for track, out in zip(getattr(ctl, "_order", []), given):
        if isinstance(out, tuple) and out[0] == "device":
            # ("": the system default, whichever device that is now)
            if out[1] == "" and default is not None:
                default.users.append(track.name)
                continue
            device = by_name.get(out[1])
            if device is None:
                device = by_name[out[1]] = Device("output", out[1], out[1], state="not there")
                outputs.append(device)
            device.users.append(track.name)
    # (chosen in the project, not there now)
    mix = project.mix_track
    if mix.output_device and mix.output_device not in by_name:
        device = Device("output", mix.output_device,
                        mix.output_device_label or mix.output_device, state="not there")
        device.users.append(f"{mix.name} (saved)")
        outputs.append(device)
        by_name[device.name] = device
    for track in project.tracks:
        name = track.output_device
        if name and name not in by_name:
            device = Device("output", name, track.output_device_label or name, state="not there")
            outputs.append(device)
            by_name[name] = device
        if name and by_name[name].state == "not there" and track.name not in by_name[name].users:
            by_name[name].users.append(track.name)
    return outputs, inputs


def _input_users(ctl, by_name, inputs: List[Device]):
    """The input recorded from (the default one if none chosen)"""
    chosen = getattr(ctl, "input", None)
    # (recorded from, an output not made an input: listed all the same)
    if chosen and chosen.endswith(".monitor") and chosen not in [d.name for d in inputs]:
        sink = chosen[:-len(".monitor")]
        output = by_name.get(sink) or Device("output", sink, sink, state="not there")
        inputs.append(monitor_of(output))
    for device in inputs:
        if device.name == chosen or (not chosen and device.default):
            device.users.append("recording from it")


# -- Controls (docs/technical/DEVICES_DESIGN.md, A device's details) -------------------

def _run(args: List[str]) -> str:
    """A tool's output ("" if it cannot be run)"""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        # (not there; or not text in the locale's encoding)
        return ""


def pw_volume(node_id: int) -> Optional[Tuple[float, bool]]:
    """A node's volume as PipeWire has it (1.0: 100%) and whether it is
    muted; None if wpctl cannot tell"""
    out = _run(["wpctl", "get-volume", str(node_id)]).strip()
    if not out.startswith("Volume:"):
        return None
    try:
        volume = float(out.split()[1])
    except (IndexError, ValueError):
        return None
    return volume, "[MUTED]" in out


def set_pw_volume(node_id: int, volume: float):
    _run(["wpctl", "set-volume", str(node_id), f"{max(0.0, volume):.4f}"])


def toggle_pw_mute(node_id: int):
    _run(["wpctl", "set-mute", str(node_id), "toggle"])


@dataclass
class Control:
    """One direction of an ALSA card's simple control (amixer): its level
    (raw, within its limits; dB when known) and/or its switch"""
    name: str
    index: int
    direction: str                  # "playback" or "capture"
    generic: bool = False           # its volume not of a direction (amixer's "volume")
    value: Optional[int] = None
    low: int = 0
    high: int = 0
    db: Optional[float] = None
    switch: Optional[bool] = None

    @property
    def percent(self) -> Optional[int]:
        if self.value is None or self.high <= self.low:
            return None
        return round(100 * (self.value - self.low) / (self.high - self.low))


def parse_controls(text: str) -> List[Control]:
    """amixer scontents' controls, one per (control, direction), in order"""
    import re
    controls: List[Control] = []
    head = re.compile(r"^Simple mixer control '(.*)',(\d+)$")
    name, index, caps, limits, seen = None, 0, set(), {}, {}
    for line in text.splitlines():
        m = head.match(line)
        if m:
            name, index, caps, limits, seen = m.group(1), int(m.group(2)), set(), {}, {}
            continue
        if name is None:
            continue
        line = line.strip()
        if line.startswith("Capabilities:"):
            caps = set(line.split(":", 1)[1].split())
            continue
        if line.startswith("Limits:"):
            words = line.split(":", 1)[1].split()
            direction = "playback"
            for i, w in enumerate(words):
                if w in ("Playback", "Capture"):
                    direction = w.lower()
                elif w.lstrip("-").isdigit() and i + 2 < len(words) and words[i + 1] == "-":
                    limits[direction] = (int(w), int(words[i + 2]))
                    if not {"pvolume", "cvolume"} & caps:
                        limits["capture"] = limits["playback"]
            continue
        label, _, rest = line.partition(":")
        if label in ("Playback channels", "Capture channels") or not rest:
            continue
        # A channel's line: "Playback 73 [61%] [-23.50dB] [on]", "34 [89%]
        # [-28.00dB] Playback [off]", "Capture 70 [100%] [32.00dB] [on]",
        # "Playback [on]": the first channel's values stand for the control
        direction = None
        for token in rest.split():
            if token in ("Playback", "Capture"):
                direction = token.lower()
                continue
            here = direction or ("capture" if "cvolume" in caps and "pvolume" not in caps
                                 and "volume" not in caps else "playback")
            key = (name, index, here)
            if key not in seen:
                seen[key] = Control(name, index, here, generic=("volume" in caps
                                                                and direction is None))
                controls.append(seen[key])
            control = seen[key]
            if token.lstrip("-").isdigit() and control.value is None:
                control.value = int(token)
                control.low, control.high = limits.get(here, (0, 0))
            elif token.startswith("[") and token.endswith("dB]") and control.db is None:
                try:
                    control.db = float(token[1:-3])
                except ValueError:
                    pass
            elif token in ("[on]", "[off]") and control.switch is None:
                # (a switch after a generic level: the direction's it names,
                # else the one the switch is of)
                if direction is None and "pswitch" not in caps and "cswitch" in caps:
                    control = seen.setdefault((name, index, "capture"),
                                              Control(name, index, "capture"))
                    if control not in controls:
                        controls.append(control)
                control.switch = token == "[on]"
    # (a direction seen twice, its other channels, adds nothing)
    return controls


def alsa_controls(card: int) -> List[Control]:
    return parse_controls(_run(["amixer", "-c", str(card), "scontents"]))


def _target(control: Control) -> List[str]:
    target = [f"{control.name},{control.index}"]
    return target if control.generic else target + [control.direction]


def set_alsa_percent(card: int, control: Control, percent: float):
    _run(["amixer", "-c", str(card), "sset", *_target(control),
          f"{max(0.0, min(100.0, percent)):g}%"])


def set_alsa_raw(card: int, control: Control, value: int):
    """A level in the card's own steps (within its limits)"""
    value = max(control.low, min(control.high, int(value)))
    _run(["amixer", "-c", str(card), "sset", *_target(control), str(value)])


def toggle_alsa_switch(card: int, control: Control):
    _run(["amixer", "-c", str(card), "sset", *_target(control), "toggle"])
