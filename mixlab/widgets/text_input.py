# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""TextInputMode - a single line text prompt

Used for typing values (parameter values, names, times, file names).
Unlike GenericSelector there is no list to pick from: Enter submits
exactly what was typed.
"""

from typing import Callable, List, Optional, TYPE_CHECKING

from ..modes.base import Mode, KeyBinding
from ..screen import LineEdit, Region, View, styled

if TYPE_CHECKING:
    from ..interface import MixLabInterface


class TextInputMode(Mode):
    """Prompt for one line of text

    on_submit(text) is called with the typed text after the mode is popped.
    If validate(text) returns an error string, the error is shown and the
    prompt stays open.
    """

    # An edit Escape puts back: undo waits (MixLabInterface.editing)
    holds_edit = "typing"

    def __init__(self, interface: 'MixLabInterface', title: str,
                 on_submit: Callable[[str], None], initial: str = "",
                 prompt: str = "> ", validate: Optional[Callable[[str], Optional[str]]] = None,
                 on_cancel: Optional[Callable[[], None]] = None, value: bool = False):
        # A value (a number, a time): typing replaces the one offered; a
        # name offered is typed on (Ctrl+U clears it)
        self.value = value
        self.title = title
        self.on_submit = on_submit
        self.on_cancel = on_cancel
        self.validate = validate
        self.initial = initial
        self.error = ""
        self.prompt = prompt
        self.text_input = LineEdit()
        super().__init__(interface)
        self.name = title

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('enter', lambda k: self._submit(), "Accept", "Actions"),
            KeyBinding('escape', lambda k: self._cancel(), "Cancel", "Actions"),
            KeyBinding('left', lambda k: self._move(-1), "Cursor left", "Editing"),
            KeyBinding('right', lambda k: self._move(1), "Cursor right", "Editing"),
            KeyBinding('home', lambda k: self._set_cursor(0), "Start of line", "Editing"),
            KeyBinding('end', lambda k: self._set_cursor(len(self.buffer.text)), "End of line", "Editing"),
            KeyBinding('backspace', lambda k: self._backspace(), "Delete before cursor", "Editing"),
            KeyBinding('delete', lambda k: self._delete(), "Delete at cursor", "Editing"),
            KeyBinding('c-u', lambda k: self._clear(), "Clear line", "Editing"),
            KeyBinding('<printable>', lambda k: self._insert(k), "Insert character", "Editing"),
            KeyBinding('<any>', lambda k: True, "(other keys ignored)", "Internal"),
        ]

    @property
    def buffer(self) -> LineEdit:
        return self.text_input

    def _insert(self, key):
        self.buffer.insert_text(key)
        self.error = ""
        return True

    def _move(self, delta):
        self._set_cursor(self.buffer.cursor_position + delta)
        return True

    def _set_cursor(self, pos):
        self.buffer.offered = False
        self.buffer.cursor_position = max(0, min(len(self.buffer.text), pos))
        return True

    def _backspace(self):
        self.buffer.delete_before_cursor()
        return True

    def _delete(self):
        self.buffer.delete()
        return True

    def _clear(self):
        self.buffer.set("")
        return True

    def _submit(self):
        text = self.buffer.text.strip()
        if self.validate:
            error = self.validate(text)
            if error:
                self.error = error
                self.interface.status_message = error
                return True
        self.interface.mode_manager.pop_mode()
        self.on_submit(text)
        return True

    def _cancel(self):
        self.interface.mode_manager.pop_mode()
        self.interface.status_message = "Cancelled"
        if self.on_cancel:
            self.on_cancel()
        return True

    def view(self):
        line, at = self.text_input.line(self.prompt)
        return View([Region([styled('class:title', self.title), line,
                             styled('class:error', self.error)], (1, at))])

    def on_enter(self):
        (self.buffer.offer if self.value else self.buffer.set)(self.initial)
        self.interface.status_message = f"{self.title} - Enter to accept, ESC to cancel"
