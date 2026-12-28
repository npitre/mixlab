# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Command mode - execute commands via GenericSelector"""

from .base import Mode, KeyBinding, is_special
from typing import List
from ..widgets import GenericSelector
from ..commands import CommandRegistry


KEY_PREFIX = "key:"


def key_actions(interface):
    """(description, keys as shown, key to press) for every action of the
    current mode and the global keys it leaves through, one entry per
    description (keys doing the same thing are shown together)"""
    from .help import format_key
    manager = interface.mode_manager
    mode = manager.current_mode
    bindings = mode.get_key_bindings() if mode else []
    mode_keys = {kb.key for kb in bindings}
    bindings += [kb for kb in manager.global_hotkeys.get_key_bindings()
                 if kb.key not in mode_keys]
    actions = {}
    for kb in bindings:
        # (an action without a key ('@...'): shown without one)
        shown = "" if kb.key.startswith('@') else format_key(kb.key)
        if kb.category == "Internal" or shown is None or is_special(kb.key) or kb.key == ':':
            continue
        if kb.help_text in actions:
            actions[kb.help_text][0].append(shown)
        else:
            actions[kb.help_text] = ([shown], kb.key)
    return [(text, " or ".join(k for k in keys if k), key) for text, (keys, key) in actions.items()]


class CommandMode(Mode):
    """Command mode - select and execute commands and actions

    Activated with ':' in any mode.  Lists the commands, plus every key
    action of the mode it was opened from and the global keys, each with
    its key ("Mute/unmute current track [m]"), so nothing needs to be
    remembered: choosing an action runs it as if its key was pressed.

    Key bindings:
    - Type to filter commands
    - Up/Down: navigate command list
    - Enter: execute selected command
    - ESC: cancel and return to previous mode
    """

    def __init__(self, interface):
        # Set interface first so it's available for callbacks
        self.interface = interface

        # Create command registry if it doesn't exist
        if not hasattr(interface, 'command_registry'):
            interface.command_registry = CommandRegistry(interface)

        # The actions of the mode we are opened from
        self.key_actions = key_actions(interface)

        # Create GenericSelector (needs self.interface to be set)
        self.selector = GenericSelector(
            interface=interface,
            title="Actions and commands (type to filter)",
            get_items=self._get_commands,
            on_select=self._execute_command,
            on_cancel=self._cancel,
            prompt=":",
            unmatched="No action or command of this screen matches"
        )

        # Call super().__init__() after selector is created
        # (so selector is available when get_key_bindings() is called)
        super().__init__(interface)
        self.name = "Command"

    def _get_commands(self, filter_text: str):
        """Get filtered list of actions (first) and commands.  An action
        without a key goes by its name, as a command does ("rename -
        Rename the track"): typed, it is run."""
        words = filter_text.lower().split()
        actions = []
        for text, keys, key in self.key_actions:
            shown = (f"{key[1:]} - {text}" if key.startswith('@')
                     else f"{text} [{keys}]" if keys else text)
            if all(w in shown.lower() for w in words):
                # (an action's name as its value: typed whole, Enter runs it)
                actions.append((shown, key[1:] if key.startswith('@') else KEY_PREFIX + key))
        return actions + self.interface.command_registry.get_filtered_commands(filter_text)

    def _execute_command(self, command_name: str):
        """Execute the selected command, or press the selected action's key"""
        # Pop CommandMode first, then execute the command
        # This allows commands to push new modes without conflict
        self.interface.mode_manager.pop_mode()
        if command_name.startswith(KEY_PREFIX):
            self.interface.mode_manager.process_key(command_name[len(KEY_PREFIX):])
        elif any(key == '@' + command_name for _, _, key in self.key_actions):
            self.interface.mode_manager.process_key('@' + command_name)
        else:
            self.interface.command_registry.execute(command_name)

    def _cancel(self):
        """Cancel command mode (said once the screen below is back: it says
        its own as it comes back)"""
        self.interface.mode_manager.pop_mode()
        self.interface.status_message = "Command cancelled"

    def get_key_bindings(self) -> List[KeyBinding]:
        """Return key bindings from GenericSelector

        CommandMode delegates all key handling to GenericSelector.
        """
        return self.selector.get_key_bindings()

    def on_enter(self):
        # Update selector's text input when we enter the mode
        # (in case it has stale text from last time)
        self.selector.text_input.text = ""
        self.selector._update_filtered_items()
        self.selector.focus = "input"
        self.interface.status_message = "Actions and commands - Type to filter, Enter to run, ESC to cancel"

    def view(self):
        return self.selector.view()
