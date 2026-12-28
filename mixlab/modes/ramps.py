# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The project's default ramps (:default-ramps): their length, the side of
a step automation's, of a stretch's entry and of its exit"""

from typing import List

from .base import Mode, KeyBinding
from ..layers import Ramp
from ..screen import Page


class DefaultRampsScreen(Mode):
    """The ramps of the automations, stretches and scenes that do not set
    their own

    Key bindings:
    - Up/Down: select a line
    - Enter: on a length or a stretch's ramp, type its length (a stretch's
      ramp, empty: the length of the first line); on the steps, before or
      after their marker
    - on a stretch's ramp: i inner, o outer
    - Left/ESC: back
    """

    ROWS = ("length", "steps", "entry", "exit")

    def __init__(self, interface):
        super().__init__(interface)
        self.name = "Default ramps"
        self.selected_idx = 0

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous line", "Navigation"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next line", "Navigation"),
            KeyBinding('enter', lambda k: self._enter(),
                       "The ramp's length; the steps before or after their marker", "Actions"),
            KeyBinding('i', lambda k: self._side("inner"), "The ramp inside the stretches", "Actions"),
            KeyBinding('o', lambda k: self._side("outer"), "The ramp outside the stretches", "Actions"),
            KeyBinding('left', lambda k: self._exit(), "Back", "Navigation"),
            KeyBinding('escape', lambda k: self._exit(), "Back", "Navigation"),
        ]

    # -- what the lines say -------------------------------------------------

    def _describe(self, row: str) -> str:
        project = self.interface.project
        length = project.default_automation_step_ramp
        if row == "length":
            return f"Ramp length: {length:g}s"
        if row == "steps":
            return ("Automation steps: " + ("before the marker (they arrive there)"
                                            if project.point_side == "before"
                                            else "after the marker (they start there)"))
        ramp = getattr(project, f"{row}_default")
        side = "outer (outside the stretch)" if ramp.side == "outer" else "inner (inside the stretch)"
        own = f", {ramp.duration:g}s" if ramp.duration is not None else f", {length:g}s (the ramp length)"
        return f"Stretch {row} ramp: {side}{own}"

    def _say(self, row: str):
        self.interface.status_message = self._describe(row)

    # -- actions ------------------------------------------------------------

    @property
    def _row(self) -> str:
        return self.ROWS[self.selected_idx]

    def _navigate(self, delta: int) -> bool:
        if not 0 <= self.selected_idx + delta < len(self.ROWS):
            self.interface.notice("Already at top" if delta < 0 else "Already at bottom")
            return True
        self.selected_idx += delta
        self._say(self._row)
        return True

    def _changed(self, row: str):
        """All that follows the defaults follows at once"""
        project = self.interface.project
        project.dirty = True
        self.interface.param_service.refresh_automations(project.everything_automated())
        self._say(row)

    def _enter(self) -> bool:
        project, row = self.interface.project, self._row
        if row == "steps":
            project.point_side = "after" if project.point_side == "before" else "before"
            self._changed(row)
            return True
        from ..commands import _validate_non_negative
        if row == "length":
            def submit(text):
                project.default_automation_step_ramp = float(text)
                self._changed(row)

            self.interface.prompt_text(
                "Default ramp length (seconds)", submit,
                initial=f"{project.default_automation_step_ramp:g}", prompt="Ramp: ",
                validate=_validate_non_negative, value=True)
            return True
        duration = getattr(project, f"{row}_default").duration

        def submit_own(text):
            text = text.strip()
            side = getattr(project, f"{row}_default").side
            setattr(project, f"{row}_default", Ramp(side, float(text) if text else None))
            self._changed(row)

        self.interface.prompt_text(
            f"Default {row} ramp of the stretches in seconds (empty: the ramp length, "
            f"{project.default_automation_step_ramp:g}s)", submit_own,
            initial="" if duration is None else f"{duration:g}", prompt="Ramp: ",
            validate=lambda text: _validate_non_negative(text) if text.strip() else None, value=True)
        return True

    def _side(self, side: str) -> bool:
        project, row = self.interface.project, self._row
        if row not in ("entry", "exit"):
            self.interface.notice("Select the entry or exit ramp of the stretches first")
            return True
        setattr(project, f"{row}_default", Ramp(side, getattr(project, f"{row}_default").duration))
        self._changed(row)
        return True

    def _exit(self) -> bool:
        self.interface.mode_manager.pop_mode()
        return True

    # -- display ------------------------------------------------------------

    def view(self):
        page = Page()
        page.line("Default ramps of the project", style='class:bold')
        page.head()
        for i, row in enumerate(self.ROWS):
            mine = i == self.selected_idx
            page.line(f"{'>' if mine else ' '} {self._describe(row)}",
                      style='class:selected' if mine else '', at=mine)
        page.foot()
        page.blank()
        page.line("For the automations, stretches and scenes that do not set their own.")
        page.line("Enter: the length, or steps before/after; i/o: a stretch's ramp inner/outer; "
                  "Left back")
        return page.view(wrap=True)

    def on_enter(self):
        self._say(self._row)
