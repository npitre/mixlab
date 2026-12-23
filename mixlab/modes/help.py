# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Help mode"""

from typing import List
from collections import defaultdict

from .base import Mode, KeyBinding
from ..screen import Page


def format_key(key: str) -> str:
    """Format key name for display"""
    # Handle special keys
    special_keys = {
        ' ': 'Space',
        'c-@': 'Ctrl+Space',
        'enter': 'Enter',
        'escape': 'ESC',
        'left': 'Left',
        'right': 'Right',
        'up': 'Up',
        'down': 'Down',
        'pageup': 'PageUp',
        'pagedown': 'PageDown',
        'insert': 'Insert',
        's-tab': 'Shift+Tab',
        's-up': 'Shift+Up',
        's-down': 'Shift+Down',
        'home': 'Home',
        'end': 'End',
        'tab': 'Tab',
        'c-i': 'Tab',
        'backspace': 'Backspace',
        'delete': 'Delete',
        'c-u': 'Ctrl+U',
    }

    if key == '<numbers>':
        return '0-9'
    # (an action without a key: by its name in the : list)
    if key.startswith('@'):
        return ':' + key[1:]
    # Skip special internal keys
    from .base import is_special
    if is_special(key):
        return None
    if key in special_keys:
        return special_keys[key]
    # Modifier prefixes as terminal.py names them (a-, c-, s-), e.g.
    # "c-s-left" -> "Ctrl+Shift+Left"
    prefixes = []
    rest = key
    for prefix, name in (('a-', 'Alt'), ('c-', 'Ctrl'), ('s-', 'Shift')):
        if rest.startswith(prefix) and len(rest) > len(prefix):
            prefixes.append(name)
            rest = rest[len(prefix):]
    if prefixes:
        base = format_key(rest) or rest
        if len(rest) == 1:
            base = rest.upper()
        return '+'.join(prefixes) + '+' + base
    if len(key) == 1 and key.isupper():
        return f"Shift+{key}"
    return key


class HelpMode(Mode):
    """Help mode - display keyboard shortcuts and commands

    Automatically generates help text from the current mode's key bindings
    and global hotkeys.

    Key bindings:
    - ESC or ?: Exit help
    """

    def __init__(self, interface, mode_bindings: List[KeyBinding] = None,
                 global_bindings: List[KeyBinding] = None, mode_name: str = "Current Mode"):
        """mode_bindings: the keys of the screen help was opened from
        (mode_name); global_bindings: the keys valid everywhere"""
        self.mode_bindings = mode_bindings or []
        self.global_bindings = global_bindings or []
        self.mode_name = mode_name

        super().__init__(interface)
        self.name = "Help"

        self.line = 0

    def get_key_bindings(self) -> List[KeyBinding]:
        """Return key bindings for help mode"""
        return [
            KeyBinding('escape', lambda k: self.interface.mode_manager.pop_mode(), "Exit help", "Navigation"),
            KeyBinding('?', lambda k: self.interface.mode_manager.pop_mode(), "Exit help", "Navigation"),
            KeyBinding('left', lambda k: self.interface.mode_manager.pop_mode(), "Exit help", "Navigation"),
            KeyBinding('up', lambda k: self._scroll(-1), "Scroll up", "Navigation"),
            KeyBinding('down', lambda k: self._scroll(1), "Scroll down", "Navigation"),
            KeyBinding('pageup', lambda k: self._scroll(-self.scroll.page()), "Page up", "Navigation"),
            KeyBinding('pagedown', lambda k: self._scroll(self.scroll.page()), "Page down", "Navigation"),
            KeyBinding('home', lambda k: self._scroll(-10**6), "Top", "Navigation"),
            KeyBinding('end', lambda k: self._scroll(10**6), "Bottom", "Navigation"),
            KeyBinding('q', lambda k: self.interface.quit(), "Quit (refuses if there are unsaved changes)", "General"),
            KeyBinding('<any>', lambda k: True, "(other keys ignored)", "Internal"),
        ]

    def _scroll(self, delta: int) -> bool:
        total = len(self._page().lines)
        self.line = max(0, min(total - 1, self.line + delta))
        return True

    def _format_key(self, key: str) -> str:
        return format_key(key)

    def _group_bindings_by_category(self, bindings: List[KeyBinding]) -> dict:
        """Group bindings by category, keys doing the same thing together"""
        grouped = defaultdict(dict)
        for binding in bindings:
            # Skip internal/debugging bindings
            if binding.category == "Internal":
                continue
            formatted_key = self._format_key(binding.key)
            if formatted_key:  # Skip None (internal keys)
                grouped[binding.category].setdefault(binding.help_text, []).append(formatted_key)
        return {category: [(" or ".join(keys), text) for text, keys in actions.items()]
                for category, actions in grouped.items()}

    def _page(self) -> Page:
        """The help: the screen's keys, then those valid everywhere"""
        page = Page()
        page.title('MixLab - Keyboard Reference')
        page.blank()
        for title, bindings in ((f'{self.mode_name} keys:', self.mode_bindings),
                                ('Keys available everywhere:', self.global_bindings)):
            if not bindings:
                continue
            page.line(title, style='class:bold')
            page.line('-' * 70)
            grouped = self._group_bindings_by_category(bindings)
            for category in sorted(grouped.keys()):
                page.blank()
                page.line(f'  {category}:', style='class:category')
                for key_display, help_text in grouped[category]:
                    if len(key_display) < 18:
                        page.line(f'    {key_display:<18} {help_text}')
                    else:
                        # (keys too long for the column: the action under them)
                        page.line(f'    {key_display}')
                        page.line(f'    {"":<18} {help_text}')
            page.blank()
        page.line('=' * 70)
        page.line('Every action is also in the : list: with its key, or by its name (:rename).', style='class:info')
        page.line('Arrows/PageUp/PageDown scroll. Press ? or ESC to close help', style='class:info')
        return page

    def view(self):
        # (long descriptions wrapped, not cut)
        return self._page().view(wrap=True, cursor=(self.line, 0))

    def on_enter(self):
        self._before = self.interface.status_message
        self.interface.status_message = "Help - Press ESC or ? to exit"

    def on_exit(self):
        """The status line says again what it said before (quietly: the
        cursor goes back to the selection)"""
        self.interface.quiet_status(self._before)
