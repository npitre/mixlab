# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Log viewer mode - view and scroll through collected log messages"""

from typing import List

from .base import Mode, KeyBinding
from ..logger import get_logger
from ..screen import Line, Page, height_of, styled


class LogViewerMode(Mode):
    """Log viewer mode - display scrollable log messages

    Key bindings:
    - ESC or q: Exit log viewer
    - Up/Down or j/k: Scroll
    - PageUp/PageDown: Scroll page
    - Home/End: Jump to top/bottom
    - c: Clear log
    - t: Toggle timestamps
    - w: Write log to file
    """

    def __init__(self, interface):
        super().__init__(interface)
        self.name = "Log"
        self.logger = get_logger()

        # Scrolling state
        self.current_line = 0  # Current line index (for cursor tracking)
        self.show_timestamps = False  # Timestamps off by default

    def get_key_bindings(self) -> List[KeyBinding]:
        """Return key bindings for log viewer mode"""
        return [
            KeyBinding('escape', self._exit_viewer, "Exit log viewer", "Navigation"),
            KeyBinding('q', lambda k: self.interface.quit(), "Quit (refuses if there are unsaved changes)", "General"),
            KeyBinding('left', self._exit_viewer, "Exit log viewer", "Navigation"),
            KeyBinding('up', self._scroll_up, "Scroll up", "Scrolling"),
            KeyBinding('down', self._scroll_down, "Scroll down", "Scrolling"),
            KeyBinding('pageup', self._page_up, "Page up", "Scrolling"),
            KeyBinding('pagedown', self._page_down, "Page down", "Scrolling"),
            KeyBinding('home', self._jump_to_top, "Jump to top", "Scrolling"),
            KeyBinding('end', self._jump_to_bottom, "Jump to bottom", "Scrolling"),
            KeyBinding('c', self._clear_log, "Clear log", "Actions"),
            KeyBinding('t', self._toggle_timestamps, "Toggle timestamps", "Display"),
            KeyBinding('w', self._write_log_to_file, "Write log to file", "Actions"),
            KeyBinding('<any>', lambda k: True, "(other keys ignored)", "Internal"),
        ]

    def _exit_viewer(self, key_event) -> bool:
        """Exit the log viewer"""
        self.interface.mode_manager.pop_mode()
        return True

    def _scroll_up(self, key_event) -> bool:
        """Scroll up one line"""
        messages = self.logger.get_messages()
        if messages and self.current_line > 0:
            self.current_line -= 1
            self._update_status()
        return True

    def _scroll_down(self, key_event) -> bool:
        """Scroll down one line"""
        messages = self.logger.get_messages()
        if messages and self.current_line < len(messages) - 1:
            self.current_line += 1
            self._update_status()
        return True

    def _page_up(self, key_event) -> bool:
        return self._page(-1)

    def _page_down(self, key_event) -> bool:
        return self._page(+1)

    def _page(self, direction: int) -> bool:
        """A page up or down: the messages that fit in the rows shown
        (messages wrap: some take several rows), at least one"""
        messages = self.logger.get_messages()
        if not messages:
            return True
        # (the messages: the region under the title, see view)
        room = self.scroll.page(1)
        line = self.current_line
        used = 0
        while 0 <= line + direction < len(messages):
            used += height_of(self._message_lines(messages[line + direction]), self.scroll.width)
            if used > room and line != self.current_line:
                break
            line += direction
        self.current_line = line
        self._update_status()
        return True

    def _jump_to_top(self, key_event) -> bool:
        """Jump to top of log"""
        self.current_line = 0
        self._update_status()
        return True

    def _jump_to_bottom(self, key_event) -> bool:
        """Jump to bottom of log (newest messages)"""
        messages = self.logger.get_messages()
        if messages:
            self.current_line = len(messages) - 1
            self._update_status()
        return True

    def _clear_log(self, key_event) -> bool:
        """Clear all log messages"""
        self.logger.clear()
        self.current_line = 0
        self.interface.status_message = "Log cleared"
        return True

    def _toggle_timestamps(self, key_event) -> bool:
        """Toggle timestamp display"""
        self.show_timestamps = not self.show_timestamps
        status = "shown" if self.show_timestamps else "hidden"
        self.interface.status_message = f"Timestamps {status}"
        return True

    def _write_log_to_file(self, key_event) -> bool:
        """Write log to file"""
        from datetime import datetime
        from pathlib import Path

        messages = self.logger.get_messages()
        if not messages:
            self.interface.status_message = "Log is empty, nothing to write"
            return True

        # Generate filename with timestamp
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"mixlab_log_{timestamp}.txt"

        try:
            with open(filename, 'w') as f:
                # Write header
                f.write("=" * 70 + "\n")
                f.write(f"MixLab Log - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
                f.write(f"Total messages: {len(messages)}\n")
                f.write(f"Errors: {self.logger.get_error_count()}\n")
                f.write(f"Warnings: {self.logger.get_warning_count()}\n")
                f.write("=" * 70 + "\n\n")

                # Write messages (always with timestamps for file)
                for msg in messages:
                    f.write(msg.format(show_timestamp=True) + "\n")

            # Get absolute path for display
            abs_path = Path(filename).absolute()

            self.interface.status_message = f"Log written to {filename}"
            self.logger.info(f"Log saved to {abs_path}")

        except Exception as e:
            self.interface.status_message = f"Error writing log: {e}"
            self.logger.error(f"Failed to write log to file: {e}")

        return True

    def _update_status(self):
        """Update status message with current line position"""
        messages = self.logger.get_messages()
        total = len(messages)
        if total == 0:
            self.interface.status_message = "Log is empty"
        else:
            position = self.current_line + 1  # 1-indexed for display
            self.interface.status_message = f"Log: line {position}/{total}"

    def _message_lines(self, msg) -> List[Line]:
        """A message's lines (some hold line breaks), in its style"""
        style = f'class:{msg.get_style_class()}'
        return [styled(style, part) for part in msg.format(self.show_timestamps).split('\n')]

    def view(self):
        """The messages, the oldest first (they wrap), the cursor on the
        current one's first line, between the title and the keys, which
        stay in sight as they scroll; shown, they are read"""
        messages = self.logger.get_messages()
        self.logger.mark_seen()
        page = Page()
        page.line('=' * 70, style='class:header')
        def count(n, what):
            return f"{n} {what}{'s' if n != 1 else ''}"
        page.line(('class:header', f" MixLab Log ({count(len(messages), 'message')}: "),
                  ('class:log-error', count(self.logger.get_error_count(), 'error')),
                  ('class:header', ', '),
                  ('class:log-warning', count(self.logger.get_warning_count(), 'warning')),
                  ('class:header', ')'))
        page.line('=' * 70, style='class:header')
        page.head()
        if not messages:
            page.line('No messages in log.', style='class:info', at=True)
        for k, msg in enumerate(messages):
            for n, line in enumerate(self._message_lines(msg)):
                page.line(*line, at=n == 0 and k == self.current_line)
        page.foot()
        page.line('=' * 70)
        page.line('ESC/Left: exit | Up/Down: scroll | PgUp/PgDn: page | c: clear | t: timestamps '
                  '| w: write to file', style='class:info')
        return page.view(wrap=True)

    def on_enter(self):
        """At the first warning or error not yet read, else the first
        message"""
        messages = self.logger.get_messages()
        new = self.logger.new_messages()
        self.current_line = messages.index(new[0]) if new else 0
        self._update_status()
