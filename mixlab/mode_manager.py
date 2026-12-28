# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mode manager for modal interface system

How the interface works:

- One mode at a time is current, on a stack: a top view at the bottom
  (tracks, markers or scenes, switched with Left/Right), then the screens below
  it (effects, parameters, adjusting a value; a marker, fine-tuning),
  selectors, prompts.  Up/Down move in a list, Enter goes deeper, Left goes back to
  the mode below; ESC goes back too but puts back what was changed on
  the screen left (where there is something to put back).
- Time is the six-key block (Insert/Delete, Home/End, PageUp/PageDown),
  or six letters with Shift (keyboard.py): global keys, so the arrows are free for the interface.
- Key dispatch: the current mode gets a key first; a key it does not use
  goes to the global keys (hotkeys.py: play, mute, solo, volume, pan...),
  which therefore work everywhere unless a mode takes the key.  Modes
  with a text field take every printable key, so typing never triggers a
  global key.  After each key, a change it made to the project becomes a
  step of the history (history.py: undo, redo).
- Every mode lists its keys (? shows them, : lists every action of the
  mode and the global ones); the screen always says which mode is
  current.
- Each mode shows what it is as a view (Mode.view, screen.py): its
  lines and where its cursor is (the text being typed, or the selected
  list item).  The terminal cursor goes there, so a screen reader reads
  what the next key acts on, or to the status line when it says
  something new (MixLabInterface._follow_cursor).
"""

from typing import List, Optional, TYPE_CHECKING
from .modes.base import Mode
from .hotkeys import GlobalHotkeyHandler

if TYPE_CHECKING:
    from .interface import MixLabInterface


class ModeManager:
    """Manages mode transitions and key dispatch

    The ModeManager maintains a stack of modes and handles dispatching
    keys to the current mode or global hotkeys.
    """

    def __init__(self, interface: 'MixLabInterface'):
        self.interface = interface
        self.mode_stack: List[Mode] = []
        self.global_hotkeys = GlobalHotkeyHandler(interface)

    @property
    def current_mode(self) -> Optional[Mode]:
        """Get the current mode (top of stack)"""
        if self.mode_stack:
            return self.mode_stack[-1]
        return None

    def get_current_mode(self) -> Optional[Mode]:
        """Get the current mode (method version for consistency)"""
        return self.current_mode

    def push_mode(self, mode: Mode):
        """Open a screen over the current one"""
        # Exit current mode
        if self.current_mode:
            self.current_mode.on_exit()

        # Push new mode
        self.mode_stack.append(mode)

        # Enter new mode (mode sets its own status message in on_enter)
        mode.on_enter()

    def pop_mode(self) -> Optional[Mode]:
        """Close the current screen (the one below comes back); returns it,
        None if there was none"""
        if not self.mode_stack:
            return None

        # Exit current mode
        old_mode = self.mode_stack.pop()
        old_mode.on_exit()

        # Enter previous mode (if any) - mode sets its own status message in on_enter
        if self.current_mode:
            self.current_mode.on_enter()
        else:
            self.interface.status_message = "No mode active"

        return old_mode

    def drop_gone(self, announce: bool = True) -> Optional[str]:
        """Close the screens whose object no longer exists (Mode.gone),
        wherever they are in the stack, and the screens opened over them;
        the lowest one's message is said (announce) and returned"""
        said, depth = None, None
        for i, mode in enumerate(self.mode_stack[1:], 1):
            said = mode.gone()
            if said is not None:
                depth = i
                break
        if depth is None:
            return None
        while len(self.mode_stack) > depth:
            self.pop_mode()
        if announce:
            self.interface.status_message = said
        return said

    def replace_mode(self, mode: Mode):
        """Replace the current screen with another (the stack keeps its depth)"""
        if self.current_mode:
            self.current_mode.on_exit()
            self.mode_stack[-1] = mode
        else:
            self.mode_stack.append(mode)

        # Enter new mode (mode sets its own status message in on_enter)
        mode.on_enter()

    def process_key(self, key: str):
        """Process a key (see _process_key); a change it made to the
        project becomes a step of the history (undo)"""
        try:
            self._process_key(key)
        finally:
            after = getattr(self.interface, 'after_key', None)
            if after is not None:
                after()

    # While recording, the keys that do something: the others are refused, as a
    # seek, a repeat, or the engine given its tracks again (one added,
    # moved or deleted, an undo of that) would end the take, and a solo or
    # the probe change what is played along with.  (No screen has another,
    # harmful use for them but those of Mode.moves_playback: no value being
    # adjusted nor text typed, see record_toggle.)
    RECORDING_KEYS = frozenset({
        ' ', 'R', '?', 'escape', 'up', 'down', 'left', 'right', 's-left', 's-right',
        '=', '+', '-', 'j', 'k', 'l', 'm'})

    def _recording(self) -> bool:
        return getattr(getattr(self.interface, 'controller', None), 'recording', None) is not None

    def _harmless(self, key: str) -> bool:
        from .keyboard import key_above_enter
        if self.current_mode is not None and key in self.current_mode.moves_playback:
            return False
        if key == 'P':
            # (a pass started over; an ordinary take goes on)
            return getattr(self.interface, 'punch', None) is not None
        return key in self.RECORDING_KEYS or key == key_above_enter()

    def _process_key(self, key: str):
        """Process a key through the mode hierarchy

        This is the main key dispatch point. It tries:
        1. Intercept '?' for help
        2. Current mode (if any)
        3. Global hotkeys
        4. Shows error if unknown
        """
        self.drop_gone()
        # Ctrl+Space: everything stops, whatever the screen (see panic)
        if key == 'c-@':
            self.interface.panic()
            return
        # Recording: only the keys that leave the playback alone
        if self._recording() and not self._harmless(key):
            self.interface.notice("Recording: this key does nothing until the take ends "
                                  "(Shift+R or Space)")
            return
        # (its end, from any screen: the help takes every key)
        if self._recording() and key in (' ', 'R'):
            self.interface.record_toggle()
            return
        if self._recording() and key == 'P':
            from .punch import toggle
            toggle(self.interface)
            return
        # Intercept '?' for help (unless current mode explicitly handles it)
        if key == '?' and self.current_mode:
            # Unless the mode takes it (a text field types it)
            bindings = self.current_mode._key_bindings
            if not any(k in bindings for k in ('?', '<printable>', '<any>')):
                self._show_help()
                return

        # Try current mode first
        if self.current_mode:
            if self.current_mode.handle_key(key):
                return  # Mode has binding for this key

        # Mode didn't have binding (or no mode), try global hotkeys
        if self.global_hotkeys.handle_key(key):
            return  # Global hotkey has binding for this key

        # Key not handled anywhere
        self.interface.notice(f"Unknown key: {key}")

    def _show_help(self):
        """Show help for current mode + global hotkeys"""
        from .modes.help import HelpMode

        # Generate help content from key bindings
        mode_bindings = []
        mode_name = "Current Mode"
        if self.current_mode:
            mode_bindings = self.current_mode.get_key_bindings()
            mode_name = self.current_mode.name

        # Get global bindings (exclude keys already in mode bindings)
        mode_keys = {kb.key for kb in mode_bindings}
        global_bindings = [
            kb for kb in self.global_hotkeys.get_key_bindings()
            if kb.key not in mode_keys
        ]

        # Push help mode with generated content
        help_mode = HelpMode(self.interface, mode_bindings, global_bindings, mode_name)
        self.push_mode(help_mode)
