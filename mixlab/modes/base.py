# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Base Mode class for modal interface system"""

from abc import ABC, abstractmethod
from typing import Optional, TYPE_CHECKING, List, Callable
from dataclasses import dataclass

from ..screen import Scroll, View

if TYPE_CHECKING:
    from ..interface import MixLabInterface


def is_special(key: str) -> bool:
    """'<numbers>', '<printable>', '<any>': not a key of its own ('<' is)"""
    return len(key) > 1 and key.startswith('<') and key.endswith('>')


@dataclass
class KeyBinding:
    """A single key binding with handler and help text

    Special key values:
    - '<numbers>': Matches any numeric key (0-9)
    - '<printable>': Matches any single printable character
    - '<any>': Matches any key not handled by other bindings (catch-all)
    - '@name': no key: an action of the : list only (renaming, say)
    """
    key: str                              # e.g., 'enter', 'space', '<numbers>', '<printable>', '<any>'
    # The handler receives the key pressed; it returns False to pass the
    # key on (to the global keys), anything else (None too): handled
    handler: Callable[[str], Optional[bool]]
    help_text: str                        # Help text for this key
    category: str = "General"             # Category for grouping in help display


class Mode(ABC):
    """Base class for all interface modes

    Modes declare their key bindings via get_key_bindings() which returns a list
    of KeyBinding objects. The base class handles dispatching keys to the appropriate
    handler using an efficient lookup table.
    """

    # Of the keys that work while recording (ModeManager.RECORDING_KEYS),
    # those that would move the playback here: refused too
    moves_playback = ()

    def __init__(self, interface: 'MixLabInterface'):
        self.interface = interface
        self.name = self.__class__.__name__
        # Build key binding lookup table from mode's bindings
        self._key_bindings = {kb.key: kb for kb in self.get_key_bindings()}
        self._pending_confirm = None
        # Where its regions are scrolled to (see screen.render)
        self.scroll = Scroll()

    def bind_again(self):
        """Its bindings anew: a key they name was changed"""
        self._key_bindings = {kb.key: kb for kb in self.get_key_bindings()}

    @abstractmethod
    def view(self) -> View:
        """What the screen shows, and where its cursor is (screen.py):
        the selected row, or where text is typed"""

    def confirm(self, action, prompt: str) -> bool:
        """Ask for the same key to be pressed twice before a destructive action

        Returns True on the second consecutive request for the same action;
        on the first one, shows prompt and returns False.
        """
        if self._pending_confirm == action:
            self._pending_confirm = None
            return True
        self._pending_confirm = action
        self.interface.status_message = prompt
        return False

    @abstractmethod
    def get_key_bindings(self) -> List[KeyBinding]:
        """Return the key bindings for this mode

        Each mode declares its key bindings as a list of KeyBinding objects.
        The mode manager uses this for both key dispatch and help generation.

        Special keys:
        - '<numbers>': Handler will be called for any numeric key (0-9)
        - '<printable>': Handler will be called for any single printable character
        - '<any>': Handler will be called for any unhandled key (catch-all)
        """
        pass

    def handle_key(self, key: str) -> bool:
        """A key pressed in this screen: True if its bindings took it, False
        to pass it on to the global keys.  (Modes define bindings, not
        this.)"""
        # Any key other than a repeat cancels a pending confirmation
        pending = self._pending_confirm
        result = self._dispatch(key)
        if self._pending_confirm is pending:
            self._pending_confirm = None
        # (only False passes the key on: a handler returning nothing handled it)
        return result is not False

    def _dispatch(self, key: str) -> bool:
        # Try exact match first
        binding = self._key_bindings.get(key)
        if binding:
            return binding.handler(key)

        # Try numbers handler
        if len(key) == 1 and key.isdigit():
            numbers_binding = self._key_bindings.get('<numbers>')
            if numbers_binding:
                return numbers_binding.handler(key)

        # Try printable character handler
        if len(key) == 1 and key.isprintable():
            printable_binding = self._key_bindings.get('<printable>')
            if printable_binding:
                return printable_binding.handler(key)

        # Try catch-all handler
        any_binding = self._key_bindings.get('<any>')
        if any_binding:
            return any_binding.handler(key)

        # Key not handled - forward to global hotkeys
        return False

    def columns(self) -> int:
        """The terminal's columns, for a screen fitting its rows to them"""
        size = getattr(self.interface, '_size', None)
        return size()[0] if size is not None else 80

    def gone(self) -> Optional[str]:
        """What this screen shows no longer exists (removed by remote
        control, say): what to say as it closes; None while it does.  A
        screen whose object only moved follows it here."""
        return None

    def on_enter(self):
        """The screen is shown (opened, or back on top): it says on the
        status line what it is"""
        pass

    def on_exit(self):
        """The screen is closed"""
        pass
