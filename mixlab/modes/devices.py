# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The Devices view: the machine's audio outputs and inputs, what MixLab
does with each, a device's details (docs/technical/DEVICES_DESIGN.md)"""

import time
from typing import Callable, List, NamedTuple, Optional

from .base import Mode, KeyBinding
from .top import TopView
from ..screen import Page

# While a devices screen is shown, the shared PipeWire monitor tells of
# each change as PipeWire announces it (no polling: devices.subscribe)


def changes(before, after) -> str:
    """What was plugged in or out between two scans (outputs, inputs),
    said: "Plugged in: X", "Gone: Y" ("" if none)"""
    def names(scanned):
        # (an output made an input comes and goes with it: not said twice)
        return {(d.kind, d.name): d.label for d in scanned[0] + scanned[1] if not d.monitors}
    old, new = names(before), names(after)
    added = [label for key, label in new.items() if key not in old]
    gone = [label for key, label in old.items() if key not in new]
    return "; ".join(x for x in (("Plugged in: " + ", ".join(added)) if added else "",
                                 ("Gone: " + ", ".join(gone)) if gone else "") if x)


def watch(interface):
    """A devices screen is shown: the devices are followed through the
    shared PipeWire monitor (devices.subscribe) while it is, each change
    shown at once, a device plugged in or out said.  Nothing polls, and
    with no devices screen shown, nothing is followed (see unwatch)."""
    from ..devices import scan, subscribe
    if getattr(interface, "_devices_followed", None) is not None:
        return
    last = None

    def changed(objects, fresh):
        nonlocal last
        now = scan(objects)
        key = [(d.kind, d.name, d.state, d.default) for d in now[0] + now[1]]
        # (all of PipeWire at once, the first time: only compared with
        # what comes next)
        if not fresh and last is not None and key != last[0]:
            said = changes(last[1], now)
            interface.call_from_thread(lambda: devices_changed(interface, said))
        last = (key, now)
    interface._devices_followed = subscribe(changed)


def unwatch(interface):
    """A devices screen left: the devices no longer followed (watch
    follows them again)"""
    followed = getattr(interface, "_devices_followed", None)
    interface._devices_followed = None
    if followed is not None:
        followed.close()


def devices_changed(interface, said: str):
    """The devices changed: the screen shown reads them again; the
    details of a device that went, back to the list (the device was
    there: details opened of one not there, saved, stay)"""
    manager = interface.mode_manager
    mode = manager.current_mode
    back = False
    if isinstance(mode, DeviceInfoMode):
        was = mode.device.state != "not there"
        mode._refresh()
        if was and mode.device.state == "not there":
            manager.pop_mode()
            mode, back = manager.current_mode, True
    if isinstance(mode, DevicesView):
        mode.reread()
    elif not isinstance(mode, DeviceInfoMode):
        return
    if said and back:
        # (the screen changed: the cursor would go to the selection, but
        # what is said is why, to be read first)
        interface.alert(said)
    elif said:
        interface.status_message = said
    interface.refresh()


class Row(NamedTuple):
    """A line of a device's details"""
    label: str
    value: str
    action: Optional[Callable[[], None]] = None
    hint: str = ""              # what Enter does: shown when selected


# Read again at most this often while shown (seconds)
RESCAN = 3.0


def delay_frames(rate: int) -> int:
    """The most the engine delays an output by at `rate`, in frames: as
    long in time at any rate, over 1.3 s (the engine's delay_max)"""
    from ..engine import import_mixengine
    return import_mixengine().delay_max(rate)


def state_text(device) -> str:
    return device.state or "?"


def format_text(device) -> str:
    """"48000 Hz, stereo, S16LE" (what PipeWire says of it)"""
    parts = []
    if device.rate:
        parts.append(f"{device.rate} Hz")
    if device.channels:
        from ..devices import layout_text
        parts.append(layout_text(device.channels, None))
    if device.format:
        parts.append(device.format)
    return ", ".join(parts) or "not known until it plays"


def latency_text(interface, device) -> str:
    """An input's measured latency, as shown ("" if none): how late what
    it records comes back (the frames takes move by, earlier)"""
    from ..engine import OFFSET_RATE, input_offset
    frames = input_offset(device.name)
    if frames is None:
        return ""
    return f"{-1000 * frames / OFFSET_RATE:.1f} ms measured"


class DevicesView(TopView):
    """The audio devices: the outputs, then the inputs, a line each with
    what MixLab does with it and its state.

    Key bindings:
    - Up/Down: select a device
    - Enter: its details
    """

    def __init__(self, interface):
        super().__init__(interface)
        self.name = "Devices"
        self.selected_idx = 0
        self._scanned = 0.0
        self._outputs: List = []
        self._inputs: List = []

    def view_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous device", "Devices"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next device", "Devices"),
            KeyBinding('enter', lambda k: self._open(), "The device's details", "Devices"),
        ]

    def devices(self, fresh: bool = False):
        """The outputs then the inputs (read again every RESCAN seconds)"""
        from ..devices import scan, with_users
        if fresh or time.monotonic() - self._scanned > RESCAN:
            self._outputs, self._inputs = with_users(self.interface, *scan())
            self._scanned = time.monotonic()
        return self._outputs + self._inputs

    def reread(self):
        """Read the devices again, the one selected staying selected"""
        devices = self.devices()
        selected = devices[self.selected_idx] if 0 <= self.selected_idx < len(devices) else None
        devices = self.devices(fresh=True)
        if selected is not None:
            self.selected_idx = next((i for i, d in enumerate(devices)
                                      if (d.kind, d.name) == (selected.kind, selected.name)),
                                     min(self.selected_idx, max(len(devices) - 1, 0)))

    def _selected(self):
        devices = self.devices()
        if not devices:
            self.interface.notice("No audio devices: is PipeWire running (pw-dump)?")
            return None
        self.selected_idx = max(0, min(self.selected_idx, len(devices) - 1))
        return devices[self.selected_idx]

    def _describe(self, device) -> str:
        used = ", ".join(device.users) if device.users else "not used"
        default = ", the system default" if device.default else ""
        kind = "Output" if device.kind == "output" else "Input"
        return f"{kind}: {device.label} - {used}{default} ({state_text(device)})"

    def _navigate(self, delta: int) -> bool:
        devices = self.devices()
        if not devices:
            self.interface.notice("No audio devices")
            return True
        new = self.selected_idx + delta
        if not 0 <= new < len(devices):
            self.interface.notice("Already at top" if delta < 0 else "Already at bottom")
            return True
        self.selected_idx = new
        self.interface.status_message = self._describe(devices[new])
        return True

    def _open(self) -> bool:
        device = self._selected()
        if device is not None:
            self.interface.mode_manager.push_mode(DeviceInfoMode(self.interface, device))
        return True

    def view(self):
        devices = self.devices()
        page = Page()
        page.line(f"Devices ({len(devices)})", style='class:bold')
        page.line(f"  {'Device':<40} {'Used by':<26} State")
        page.head()
        if not devices:
            page.line("  No audio devices: is PipeWire running?")
        self.selected_idx = max(0, min(self.selected_idx, len(devices) - 1)) if devices else 0
        kind = None
        for i, device in enumerate(devices):
            if device.kind != kind:
                kind = device.kind
                page.line("Outputs" if kind == "output" else "Inputs", style='class:bold')
            used = ", ".join(device.users) if device.users else "-"
            name = device.label + (" (default)" if device.default else "")
            selected = i == self.selected_idx
            page.line(f"{'>' if selected else ' '} {name[:40]:<40} {used[:26]:<26} "
                      f"{state_text(device)}",
                      style='class:selected' if selected else '', at=selected)
        page.foot()
        page.blank()
        page.line("Enter a device's details, Left/Right other views")
        return page.view(wrap=True)

    def on_enter(self):
        watch(self.interface)
        self.devices(fresh=True)
        self.interface.status_message = ("Devices - Up/Down select, Enter its details, "
                                         "Left/Right other views")

    def on_exit(self):
        unwatch(self.interface)


class DeviceInfoMode(Mode):
    """A device's details, a line each: its name, node, format, card,
    state, whether it is the system default, what uses it; then what can
    be done with it, Enter on the line: an output's master mix here, its
    lag, recording what it plays; an input's recording from it, its
    latency measured"""

    def __init__(self, interface, device):
        super().__init__(interface)
        self.name = "Device"
        self.device = device
        self.selected_idx = 0
        self._labels = []               # the lines as last shown
        self.busy = False               # a measurement under way (Measure the lag, Latency)
        self._progress = ""             # how far it is
        self._names = {}                # the devices' labels, by node
        self._thread = None
        # Its controls as last read (PipeWire's volume and mute, the card's
        # ALSA controls): read again on entering, after a change, and every
        # RESCAN seconds, not at every redraw
        self._controls = (None, [])
        self._read_at = 0.0

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous line", "Navigation"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next line", "Navigation"),
            KeyBinding('enter', lambda k: self._act(), "Do what the line offers", "Actions"),
            KeyBinding('left', lambda k: self.interface.mode_manager.pop_mode(), "Back to the devices", "Navigation"),
            KeyBinding('escape', lambda k: self.interface.mode_manager.pop_mode(), "Back to the devices", "Navigation"),
        ]

    def _refresh(self):
        """The device as PipeWire and MixLab have it now (after an action)"""
        from ..devices import scan, with_users
        outputs, inputs = with_users(self.interface, *scan())
        same = next((d for d in outputs + inputs
                     if d.name == self.device.name and d.kind == self.device.kind), None)
        if same is None:
            # (gone: its node id and card number may soon be another's)
            same = self.device
            same.state, same.node_id, same.card = "not there", None, None
        self.device = same
        self._names = {d.name: d.label for d in outputs + inputs}
        self._read_controls()

    def _there(self) -> bool:
        """The device read again, before acting on it: still there?"""
        self._refresh()
        if self.device.state == "not there":
            self.interface.notice(f"{self.device.label} is not there")
            return False
        return True

    def _read_controls(self):
        from ..devices import alsa_controls, pw_volume
        d = self.device
        volume = (pw_volume(d.node_id) if d.node_id is not None and d.state != "not there"
                  else None)
        direction = "playback" if d.kind == "output" else "capture"
        # (a control of no direction, a "Mic Boost", in either's details)
        alsa = ([c for c in alsa_controls(d.card) if c.direction == direction or c.generic]
                if d.card is not None else [])
        self._controls = (volume, alsa)
        self._read_at = time.monotonic()

    def rows(self):
        """Its lines (Row: what Enter does on it, if anything, and the hint
        saying so, shown on the line selected only)"""
        from ..engine import device_lags
        d = self.device
        ctl = self.interface.controller
        rows = [Row("Name", d.label)]
        if d.description and d.description != d.label:
            rows.append(Row("Described as", d.description))
        rows += [Row("Node", d.name), Row("Kind", d.kind), Row("State", state_text(d))]
        if d.state != "not there":
            if d.playing:
                rows.append(Row("Format", f"{d.playing} (now)"))
            if d.accepts and d.accepts != d.playing:
                rows.append(Row("Accepts", d.accepts))
            if not d.playing and not d.accepts:
                rows.append(Row("Format", format_text(d)))
            if d.card is not None:
                rows.append(Row("Card", f"{d.card}"
                                + (f" ({d.card_name})" if d.card_name else "")))
            rows.append(Row("System default", "yes" if d.default else "no"))
        rows.append(Row("Used by", ", ".join(d.users) if d.users else "nothing in MixLab"))
        if d.kind == "output":
            mix = self.interface.project.mix_track if self.interface.project else None
            here = mix is not None and mix.name in d.users
            rows.append(Row("Master", "plays here" if here else "not here",
                            None if here else self._master_here,
                            "" if here else "Enter: play the master mix here"))
            rows.append(Row("Lag", self._lag_text(), self._type_lag,
                            "Enter: adjust it by hand"))
            # (measuring: its progress on the line itself, the cursor
            # staying there)
            rows.append(Row("Measure the lag",
                            f"measuring, {self._progress}" if self.busy
                            else self._calibration_text(), self._calibrate_lag,
                            "" if self.busy
                            else "Enter: the microphone next to it, measures how late it plays"))
            from ..engine import monitored_outputs
            looped = d.name in monitored_outputs()
            rows.append(Row("As an input", "on" if looped else "off", self._toggle_monitor,
                            "Enter: no longer an input" if looped
                            else "Enter: also loop back as an input"))
        else:
            if d.monitors:
                rows.append(Row("Of the output", d.monitors_label or d.monitors))
            recording = "recording from it" in d.users
            rows.append(Row("Record", "recording from it" if recording else "not recorded from",
                            None if recording else lambda: self._record_from(d.name),
                            "" if recording else "Enter: record from it"))
            # (measuring: its progress on the line, as Measure the lag)
            rows.append(Row("Latency",
                            f"measuring, {self._progress}" if self.busy
                            else latency_text(self.interface, d) or "not measured",
                            self._measure,
                            "" if self.busy else
                            "Enter measures it: noise played to the output, no cable needed"
                            if d.monitors else "Enter measures it: its own output, or the "
                            "master mix's device, looped back into it"))

        return rows + self._control_rows()

    def _control_rows(self):
        """Its controls, a line each: PipeWire's volume and mute, then its
        card's ALSA controls of its direction (level and switch)"""
        if time.monotonic() - self._read_at > RESCAN:
            self._refresh()
        volume, alsa = self._controls
        direction = "playback" if self.device.kind == "output" else "capture"
        rows = []
        if volume is not None:
            level, muted = volume
            rows.append(Row("Volume", f"{round(100 * level)}%", self._type_volume,
                            "Enter adjusts it"))
            rows.append(Row("Mute", "yes" if muted else "no", self._toggle_mute,
                            "Enter switches"))
        for c in alsa:
            label = (f"Card's {c.name}" + (f" {c.index}" if c.index else "")
                     + ("" if c.generic else f" {c.direction}"))
            if c.percent is not None:
                db = f", {c.db:g} dB" if c.db is not None else ""
                rows.append(Row(label, f"{c.percent}%{db}", lambda c=c: self._type_alsa(c),
                                "Enter adjusts it"))
            # (a generic control's switch is of a direction: in its details)
            if c.switch is not None and c.direction == direction:
                rows.append(Row(f"{label} switch", "on" if c.switch else "off",
                                lambda c=c: self._toggle_alsa(c), "Enter switches"))
        return rows

    def _adjust(self, name, get, apply, low, high, step=1.0, unit="", describe=None,
                tenths=True):
        """A value adjusted as an effect parameter is (Up/Down, typed)"""
        from ..widgets.value_adjust import ValueAdjustMode
        if not self._there():
            return
        self.interface.mode_manager.push_mode(ValueAdjustMode(
            self.interface, self.device.label, name, get, apply, low, high, step, unit, describe,
            tenths))

    def _type_volume(self):
        from ..devices import pw_volume, set_pw_volume

        def get():
            volume = pw_volume(self.device.node_id) if self.device.node_id is not None else None
            return round(100 * volume[0]) if volume else 0.0

        def apply(percent):
            set_pw_volume(self.device.node_id, percent / 100)
            self._read_controls()
        self._adjust("Volume", get, apply, 0, 150, unit="%", tenths=False)

    def _toggle_mute(self):
        from ..devices import toggle_pw_mute
        if not self._there():
            return
        toggle_pw_mute(self.device.node_id)
        self._read_controls()
        volume = self._controls[0]
        self.interface.status_message = (f"{self.device.label}: "
                                         + ("muted" if volume and volume[1] else "not muted"))

    def _type_alsa(self, control):
        """A card's level, in %, a step the card's own (one raw step)"""
        from ..devices import alsa_controls, set_alsa_raw
        span = control.high - control.low

        def now():
            return next((c for c in alsa_controls(self.device.card)
                         if (c.name, c.index, c.direction) ==
                         (control.name, control.index, control.direction)), None)

        def get():
            c = now()
            return 100 * (c.value - c.low) / span if c is not None and c.value is not None else 0.0

        def apply(percent):
            set_alsa_raw(self.device.card, control, round(control.low + percent * span / 100))
            self._read_controls()

        def describe(percent):
            c = now()
            db = f", {c.db:g} dB" if c is not None and c.db is not None else ""
            return f"{percent:.0f}%{db}"
        self._adjust(f"Card's {control.name}", get, apply, 0, 100, step=100 / span, unit="%",
                     describe=describe, tenths=False)

    def _toggle_alsa(self, control):
        from ..devices import toggle_alsa_switch
        if not self._there():
            return
        toggle_alsa_switch(self.device.card, control)
        self._read_controls()
        now = next((c for c in self._controls[1] if (c.name, c.index) ==
                    (control.name, control.index) and c.switch is not None), None)
        self.interface.status_message = (f"{control.name}: "
                                         + ("on" if now is not None and now.switch else "off"))

    def _master_here(self):
        if not self._there():
            return
        mix = self.interface.ensure_project().mix_track
        try:
            self.interface.controller.route_device(mix, self.device.name, self.device.label)
        except (ValueError, RuntimeError) as e:
            self.interface.notice(str(e))
            return
        self._refresh()
        self.interface.status_message = f"{mix.name}: to {self.device.label}"

    def _record_from(self, name: str):
        from ..engine import save_chosen_input
        off = self.interface.controller.set_input(name)
        save_chosen_input(name)
        self._refresh()
        label = self.device.label if self.device.name == name else name
        self.interface.status_message = (f"Recording from {label} from now on"
                                         + (f"; {off.name} turned off" if off else ""))

    def _microphone(self) -> Optional[str]:
        """The input recorded from, by node (the default one: the device it
        is now), None if none or what an output plays"""
        from ..engine import default_node
        name = self.interface.controller.input or default_node("input")
        return None if not name or name.endswith(".monitor") or name == "none" else name

    def _lag_text(self) -> str:
        """Its lag, and where it comes from: measured against the
        quickest output then, or set by hand"""
        from ..engine import device_lags, lag_measured_against
        lag = device_lags().get(self.device.name, 0.0)
        against = lag_measured_against(self.device.name)
        if against is None:
            return f"{lag:.1f} ms (set by hand)" if lag else "0 ms"
        output, microphone = (self._names.get(x, x) for x in against)
        if against[0] == self.device.name:
            return f"0 ms: the quickest, measured with {microphone}"
        return f"{lag:.1f} ms after {output}, measured with {microphone}"

    def _calibration_text(self) -> str:
        from ..engine import OFFSET_RATE, calibration
        microphone = self._microphone()
        frames = calibration(microphone).get(self.device.name) if microphone else None
        if frames is None:
            # (with the microphone recorded from now: others may have)
            return (f"not measured with {self._names.get(microphone, microphone)}"
                    if microphone else "not measured")
        return (f"{-frames * 1000 / OFFSET_RATE:.1f} ms through it, with "
                f"{self._names.get(microphone, microphone)}")

    def _calibrate_lag(self):
        """The microphone recorded from, next to this output: noise played
        here, how late it comes back; every output so measured with that
        microphone gets its lag, how much later than the quickest it plays
        (engine.calibrate).  The project playing to other outputs too: all
        at once, each its own noise (engine.measure_together)"""
        import threading
        from ..engine import calibrate_together, measure_input_offset, measure_together
        ctl = self.interface.controller
        if self.interface.measuring:
            self.interface.notice("Measuring: a moment")
            return
        if ctl.recording is not None:
            self.interface.notice("Recording: stop it first")
            return
        microphone = self._microphone()
        if microphone is None:
            self.interface.notice("Record from a microphone first (an input's details)")
            return
        if not self._there():
            return
        output = self.device
        others = self._played_with()
        labels = {d.name: d.label for d in [output] + others}
        rate = self.interface.project.sample_rate if self.interface.project else 48000
        self.busy = self.interface.measuring = True
        self._progress = "the microphone next to it..."
        ctl.pause()
        # (the cursor kept on the line, where the progress shows)
        self.interface.quiet_status(
            f"Measuring {' and '.join(labels.values())}: noise until "
            + ("it holds steady, the microphone next to it..." if not others
               else "they hold steady, the microphone next to them..."))

        def run():
            from .. import engine
            def going(n, shift):
                self.interface.call_from_thread(
                    lambda: self._measuring(output.label, n, shift, rate))
            measured, unsteady, error = {}, set(), None
            try:
                if others:
                    measured, unsteady = measure_together(
                        list(labels), microphone, rate,
                        progress=lambda n, shifts: going(n, shifts[output.name]))
                else:
                    frames = measure_input_offset(output.name, microphone, rate, progress=going)
                    if frames is not None:
                        measured = {output.name: frames}
                    elif engine.last_drifting:
                        unsteady = {output.name}
            except Exception as e:      # (said; else measuring for good)
                error = str(e) or type(e).__name__
            frames = measured.get(output.name)
            heard = engine.last_heard_db

            def done():
                self.busy = self.interface.measuring = False
                if frames is None:
                    # (to be read: the cursor goes to the status line)
                    self.interface.status_message = f"{output.label}: " + (
                        error if error else engine.not_found_text(heard, "next to it", output.name in unsteady))
                    return
                lags = calibrate_together(microphone, measured, rate, alone=not others)
                ctl._input_taken = None        # (its offset changed: taken anew)
                ctl._apply_lags()
                # (short, the line's width: the other outputs' lags, which
                # may have moved too, on their own Lag lines)
                top = delay_frames(rate) * 1000 / rate
                lag = lags.get(output.name, 0.0)
                # (the cursor still on the line, which says it too)
                self.interface.quiet_status(
                    f"{output.label}: {-frames * 1000 / rate:.1f} ms, lag {lag:.1f} ms"
                    + (f" (cut to {top:.0f})" if lag > top else "")
                    + (f", {len(lags)} outputs measured" if len(lags) > 1 else ""))
                unheard = [label for name, label in labels.items()
                           if name not in measured and name not in unsteady]
                moving = [label for name, label in labels.items() if name in unsteady]
                if moving:
                    self.interface.status_message = (
                        f"{output.label}: measured, but {' and '.join(moving)} came back "
                        "later or sooner each second: measure again")
                elif unheard:
                    # (to be read: only a part of what was asked)
                    self.interface.status_message = (
                        f"{output.label}: measured, but not {' or '.join(unheard)}: "
                        "the microphone is to hear them all")
                self.interface.refresh()
            self.interface.call_from_thread(done)

        self._thread = threading.Thread(target=run, daemon=True)
        self._thread.start()

    def _played_with(self) -> list:
        """The other outputs that the project plays to, there now"""
        from ..devices import scan, with_users
        outputs, _ = with_users(self.interface, *scan())
        return [d for d in outputs if d.users and d.name != self.device.name
                and d.state != "not there"]

    def _measuring(self, label: str, seconds: int, shift, rate: int):
        from ..engine import progress_text
        if self.busy:
            self._progress = progress_text(seconds, shift, rate)
            self.interface.quiet_status(f"Measuring {label}, {self._progress}")
            self.interface.refresh()

    def _toggle_monitor(self):
        """What the output plays listed among the inputs, or not (not while
        recording from it; recorded from, recording goes back to the
        default input)"""
        from ..engine import monitored_outputs, save_chosen_input, set_monitored
        ctl = self.interface.controller
        name = f"{self.device.name}.monitor"
        on = self.device.name not in monitored_outputs()
        if not on and ctl.input == name and ctl.recording is not None:
            self.interface.notice("Recording from it: stop first")
            return
        set_monitored(self.device.name, on)
        text = (f"What {self.device.label} plays is an input" if on
                else f"What {self.device.label} plays is no longer an input")
        if not on and ctl.input == name:
            ctl.set_input("")
            save_chosen_input("")
            text += ": recording from the default input"
        self._refresh()
        self.interface.status_message = text

    def _measure(self):
        """Its latency measured: the noise played by the output of its own
        card when it has one (a headset, an interface: what loops back
        into it), else by the master mix's device"""
        from ..devices import scan
        if self.interface.measuring:
            self.interface.notice("Measuring: a moment")
            return
        if self.interface.controller.recording is not None:
            self.interface.notice("Recording: stop it first")
            return
        if not self._there():
            return
        self._record_from(self.device.name)
        if self.device.monitors:
            # (what an output plays: through itself, no cable)
            output = self.device.monitors
        else:
            # (its card's sinks, an HDMI one last: nothing loops back from it)
            own = sorted((d for d in scan()[0]
                          if self.device.card is not None and d.card == self.device.card),
                         key=lambda d: "hdmi" in d.name.lower())
            output = own[0].name if own else None
        label = self.device.label

        def progress(text):
            if self.busy:
                self._progress = text
                self.interface.refresh()

        def done(offset, text):
            self.busy = False
            if offset is None:
                # (to be read: the cursor goes to the status line)
                self.interface.status_message = text
            else:
                # (the cursor still on the line, which says it too)
                measured = latency_text(self.interface, self.device)
                self.interface.quiet_status(f"{label}: latency {measured}")
            self.interface.refresh()
        self.busy, self._progress = True, "looped back into it..."
        self._thread = self.interface.measure_latency(output=output, progress=progress, done=done)
        if self._thread is None:
            self.busy = False

    def _type_lag(self):
        from ..engine import device_lags, save_device_lag
        # (the engine delays by at most delay_frames: over 1.3 s)
        rate = self.interface.project.sample_rate if self.interface.project else 48000
        top = min(1000, int(delay_frames(rate) * 1000 / rate))

        from ..engine import lag_measured_against
        start = device_lags().get(self.device.name, 0.0)
        against = lag_measured_against(self.device.name)

        def apply(ms):
            # (changed: set by hand; back where it was, as measured, if it was)
            save_device_lag(self.device.name, ms, against if ms == start else None)
            self.interface.controller._apply_lags()
        self._adjust("Lag", lambda: device_lags().get(self.device.name, 0.0), apply, 0, top,
                     unit=" ms")

    def _place(self, rows):
        """The line selected kept when lines come or go above it (a Format
        line once the device plays): found again by its label"""
        labels = [r.label for r in rows]
        if labels != self._labels and 0 <= self.selected_idx < len(self._labels):
            on = self._labels[self.selected_idx]
            self.selected_idx = labels.index(on) if on in labels else self.selected_idx
        self.selected_idx = max(0, min(self.selected_idx, len(rows) - 1))
        self._labels = labels

    def _act(self) -> bool:
        rows = self.rows()
        self._place(rows)
        label, value, action, _ = rows[self.selected_idx]
        if action is None:
            self.interface.status_message = f"{label}: {value}"
        else:
            action()
        return True

    def _navigate(self, delta: int) -> bool:
        rows = self.rows()
        self._place(rows)
        new = self.selected_idx + delta
        if not 0 <= new < len(rows):
            self.interface.notice("Already at top" if delta < 0 else "Already at bottom")
            return True
        self.selected_idx = new
        row = rows[new]
        self.interface.status_message = f"{row.label}: {row.value}" + (
            f" ({row.hint})" if row.hint else "")
        return True

    def view(self):
        page = Page()
        page.title(self.device.label)
        page.blank()
        rows = self.rows()
        self._place(rows)
        for i, row in enumerate(rows):
            selected = i == self.selected_idx
            hint = f"  {row.hint}" if selected and row.hint else ""
            page.line(f"{'> ' if selected else '  '}{row.label}: {row.value}{hint}",
                      style='class:selected' if selected else '', at=selected)
        page.blank()
        page.line("Up/Down a line, Enter on one: do what it offers, Left back", style='class:info')
        return page.view(wrap=True)

    def on_enter(self):
        watch(self.interface)
        self._refresh()
        self.interface.status_message = f"{self.device.label} - Up/Down its details, Left back"

    def on_exit(self):
        unwatch(self.interface)



def choose_input(interface, title: str, current: Optional[str], chosen):
    """A list of what can be recorded from.  chosen(its name, "" for the
    default one, and its label)"""
    from ..engine import input_devices
    from ..widgets.selector import choose
    inputs = [("", "The default input")] + [(d["name"], d["label"]) for d in input_devices()]
    if current and current not in [name for name, _ in inputs]:
        inputs.append((current, current))   # (even an output not made an input)
    choose(interface, title,
           [(label + (" (current)" if name == (current or "") else ""), (name, label))
            for name, label in inputs],
           lambda found: chosen(*found), "Input unchanged")
