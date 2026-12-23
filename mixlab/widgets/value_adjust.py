# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Adjusting a number that is not an effect parameter (a device's volume,
lag, card level), as an effect parameter is (modes/effect.py:
ParamAdjustMode): applied at each step, ESC puts it back"""

import math
from typing import Callable, List, Optional

from ..modes.base import Mode, KeyBinding
from ..screen import LineEdit, Page


class ValueAdjustMode(Mode):
    """A value in a field, stepped with the arrows or typed

    Key bindings:
    - Up/Down: a step; Shift: ten; Ctrl: a tenth (if `tenths`: a volume
      read back in whole percent, a card's own steps have none);
      Shift+Ctrl: max/min
    - digits . - +, Backspace, Ctrl+U, Left/Right: edit the value typed
    - Enter: keep (the value typed, if it was)
    - ESC: put it back as it was

    get(): the value now; apply(value): sets it (within low and high);
    describe(value): how it is said (default: the number and unit)."""

    TYPED = set("0123456789.-+")

    def __init__(self, interface, title: str, name: str, get: Callable[[], float],
                 apply: Callable[[float], None], low: float, high: float, step: float = 1.0,
                 unit: str = "", describe: Optional[Callable[[float], str]] = None,
                 tenths: bool = True):
        self.tenths = tenths            # (before: Mode reads the keys)
        super().__init__(interface)
        self.name = "Adjust"
        self.title, self.label = title, name
        self.get, self.apply = get, apply
        self.low, self.high, self.step, self.unit = low, high, step, unit
        self.describe = describe or (lambda v: f"{self._text(v)}{unit}")
        self.start = self.value = get()
        self.field = LineEdit()
        self.field.offer(self._text(self.value))
        self.edited = False

    def _text(self, value: float) -> str:
        """The value as the field shows it (to a tenth of a step)"""
        fine = self.step / 10 if self.tenths else self.step
        decimals = max(0, -math.floor(math.log10(fine))) if fine < 1 else 0
        text = f"{value:.{decimals}f}"
        return text.rstrip("0").rstrip(".") if "." in text else text

    def get_key_bindings(self) -> List[KeyBinding]:
        typed = [KeyBinding(ch, lambda k: self._edit(lambda f: f.insert_text(k)),
                            "Type the value", "Value typed") for ch in sorted(self.TYPED)]
        return [
            KeyBinding('up', lambda k: self._step(+1), "Increase a step", "Adjust"),
            KeyBinding('down', lambda k: self._step(-1), "Decrease a step", "Adjust"),
            KeyBinding('s-up', lambda k: self._step(+10), "Increase ten steps", "Adjust"),
            KeyBinding('s-down', lambda k: self._step(-10), "Decrease ten steps", "Adjust"),
        ] + ([
            KeyBinding('c-up', lambda k: self._step(+0.1), "Increase a tenth of a step", "Adjust"),
            KeyBinding('c-down', lambda k: self._step(-0.1), "Decrease a tenth of a step", "Adjust"),
        ] if self.tenths else []) + [
            KeyBinding('c-s-up', lambda k: self._set(self.high), "Maximum", "Adjust"),
            KeyBinding('c-s-down', lambda k: self._set(self.low), "Minimum", "Adjust"),
        ] + typed + [
            KeyBinding('backspace', lambda k: self._edit(lambda f: f.delete_before_cursor()),
                       "Erase before the cursor", "Value typed"),
            KeyBinding('c-u', lambda k: self._edit(lambda f: f.set("")), "Erase the value typed",
                       "Value typed"),
            KeyBinding('left', lambda k: self._move(-1), "Cursor left in the value", "Value typed"),
            KeyBinding('right', lambda k: self._move(+1), "Cursor right in the value", "Value typed"),
            KeyBinding('enter', lambda k: self._enter(), "Keep the value (the one typed)", "Navigation"),
            KeyBinding('escape', lambda k: self._leave(keep=False), "Put the value back as it was",
                       "Navigation"),
        ]

    # -- the value typed --------------------------------------------------

    def _edit(self, change) -> bool:
        change(self.field)
        self.edited = True
        return True

    def _move(self, delta: int) -> bool:
        self.field.move(delta)
        return True

    def _take_typed(self) -> bool:
        """The value typed becomes the value (if edited); False if it is
        not one (said)"""
        if not self.edited:
            return True
        text = self.field.text.strip().rstrip("%")
        try:
            value = float(text)
        except ValueError:
            value = math.nan
        if not math.isfinite(value):
            self.interface.notice(f"Not a value: {text or '(nothing typed)'}")
            return False
        if not self.low <= value <= self.high:
            self.interface.notice(f"From {self._text(self.low)} to {self._text(self.high)}"
                                  f"{self.unit}")
            return False
        self._set(value)
        return True

    # -- actions ----------------------------------------------------------

    def _set(self, value: float) -> bool:
        value = min(self.high, max(self.low, value))
        self.apply(value)
        self.value = self.get()
        self.field.offer(self._text(self.value))
        self.edited = False
        self.interface.status_message = f"{self.label} {self.describe(self.value)}"
        return True

    def _step(self, steps: float) -> bool:
        if self._take_typed():
            self._set(self.value + steps * self.step)
        return True

    def _enter(self) -> bool:
        if self._take_typed():
            self._leave(keep=True)
        return True

    def _leave(self, keep: bool) -> bool:
        self.interface.mode_manager.pop_mode()
        if not keep and self.value != self.start:
            self.apply(self.start)
            self.value = self.get()
            self.interface.status_message = f"{self.label} put back: {self.describe(self.value)}"
        else:
            self.interface.status_message = f"{self.label} {self.describe(self.value)}"
        return True

    # -- display ----------------------------------------------------------

    def view(self):
        page = Page()
        page.line(f"Adjust - {self.title}", style='class:header')
        page.blank()
        line, at = self.field.line(f"{self.label}: ")
        after = "" if self.edited else f"  ({self.describe(self.value)})"
        page.line(*line, ('', after), at=at)
        page.line(f"was {self.describe(self.start)}")
        page.line(f"From {self._text(self.low)} to {self._text(self.high)}{self.unit}")
        page.blank()
        page.line("Up/Down step, Shift ten steps, " + ("Ctrl a tenth, " if self.tenths else "")
                  + "Shift+Ctrl max/min; or type a value; Enter keep, ESC put back")
        return page.view(wrap=True)

    def on_enter(self):
        self.interface.status_message = f"{self.label} {self.describe(self.value)}"
