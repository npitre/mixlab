# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Global logger for collecting messages and errors"""

import time
from datetime import datetime
from enum import Enum
from typing import Callable, List, Optional


class LogLevel(Enum):
    """Log message severity levels"""
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


class LogMessage:
    """A single log message with timestamp and level"""

    def __init__(self, level: LogLevel, message: str, serial: int = 0):
        self.timestamp = datetime.now()
        self.level = level
        self.message = message
        # (its rank among every message logged: see Logger.seen)
        self.serial = serial

    def format(self, show_timestamp: bool = True) -> str:
        """Format the message for display"""
        if show_timestamp:
            time_str = self.timestamp.strftime("%H:%M:%S")
            return f"[{time_str}] {self.level.value}: {self.message}"
        else:
            return f"{self.level.value}: {self.message}"

    def get_style_class(self) -> str:
        """Get the style class for this message level"""
        if self.level == LogLevel.ERROR:
            return "log-error"
        elif self.level == LogLevel.WARNING:
            return "log-warning"
        elif self.level == LogLevel.DEBUG:
            return "log-debug"
        else:
            return "log-info"


class Logger:
    """Global logger for collecting messages"""

    def __init__(self, max_messages: int = 1000):
        self.messages: List[LogMessage] = []
        self.max_messages = max_messages
        self.interface = None  # Reference to interface for status updates
        self.debug_enabled = False  # Debug logging disabled by default
        # Messages logged so far, and those of them seen in :log (the
        # warnings and errors after are new: see new_text)
        self.serial = 0
        self.seen = 0

    def log(self, level: LogLevel, message: str, *args, quiet: bool = False):
        """Add a message to the log

        Args:
            level: The log level for this message
            message: The message format string (use %s, %d, %r for placeholders)
            *args: Arguments to format into the message string. If an argument is
                   callable, it will be invoked only if the message is actually logged.
            quiet: a warning or error said on the status line without the
                   cursor going there (news of something already said)
        """
        # Skip debug messages if debug is not enabled
        if level == LogLevel.DEBUG and not self.debug_enabled:
            return

        if args:
            # Evaluate any callable arguments (for lazy evaluation)
            evaluated_args = tuple(arg() if callable(arg) else arg for arg in args)
            message = message % evaluated_args

        self.serial += 1
        log_msg = LogMessage(level, message, self.serial)
        self.messages.append(log_msg)

        # Trim old messages if we exceed the limit
        if len(self.messages) > self.max_messages:
            self.messages = self.messages[-self.max_messages:]

        # The status line says it as it comes (the header, and the status
        # line when there is room, say it until :log is read)
        if self.interface and level in (LogLevel.ERROR, LogLevel.WARNING):
            text = f"{level.value.capitalize()}: {message}"
            if quiet:
                self.interface.quiet_status(text)
            else:
                self.interface.status_message = text

    def debug(self, message: str, *args):
        """Log a debug message (only logged if debug mode is enabled)

        PERFORMANCE NOTE: Use printf-style formatting with arguments instead of f-strings
        to avoid wasting CPU cycles on string formatting when debug is disabled:

            # GOOD - formatting only happens if debug enabled:
            logger.debug("Processing %d items from %s", len(items), source)

            # BAD - f-string evaluated even when debug disabled:
            logger.debug(f"Processing {len(items)} items from {source}")

        For expensive operations (list comprehensions, function calls, etc.), use one of:

            # Option 1: Wrap in lambda for automatic lazy evaluation
            logger.debug("Points: %s", lambda: [(p.time, p.value) for p in envelope.points])

            # Option 2: Guard with is_debug_enabled for very expensive cases
            if logger.is_debug_enabled:
                logger.debug("Expensive data: %s", compute_expensive_data())

        Args:
            message: The message format string (use %s, %d, %r for placeholders)
            *args: Arguments to format into the message string. Callables are evaluated
                   lazily only if debug is enabled.
        """
        self.log(LogLevel.DEBUG, message, *args)

    def info(self, message: str, *args):
        """Log an info message (printf-style arguments, as debug())"""
        self.log(LogLevel.INFO, message, *args)

    def warning(self, message: str, *args, quiet: bool = False):
        """Log a warning (printf-style arguments, as debug(); quiet: see log)"""
        self.log(LogLevel.WARNING, message, *args, quiet=quiet)

    def error(self, message: str, *args):
        """Log an error (printf-style arguments, as debug())"""
        self.log(LogLevel.ERROR, message, *args)

    @property
    def is_debug_enabled(self) -> bool:
        """Whether debug messages are logged (to guard expensive ones)"""
        return self.debug_enabled

    def set_debug_enabled(self, enabled: bool):
        """Log debug messages, or not"""
        self.debug_enabled = enabled
        if enabled:
            self.info("Debug logging enabled")

    def clear(self):
        """Clear all messages"""
        self.messages.clear()
        self.mark_seen()

    def mark_seen(self):
        """Every message so far read (:log shows them)"""
        self.seen = self.serial

    def new_messages(self) -> List[LogMessage]:
        """The warnings and errors not yet read in :log"""
        return [m for m in self.messages if m.serial > self.seen
                and m.level in (LogLevel.ERROR, LogLevel.WARNING)]

    def new_text(self) -> str:
        """The warnings and errors not yet read: "1 new error, 2 new
        warnings" ("" if none)"""
        new = self.new_messages()
        errors = sum(1 for m in new if m.level == LogLevel.ERROR)
        warnings = len(new) - errors
        parts = [f"{n} new {what}{'s' if n > 1 else ''}"
                 for n, what in ((errors, "error"), (warnings, "warning")) if n]
        return ", ".join(parts)

    def get_messages(self) -> List[LogMessage]:
        """Get all messages"""
        return self.messages

    def get_error_count(self) -> int:
        """Get count of error messages"""
        return sum(1 for msg in self.messages if msg.level == LogLevel.ERROR)

    def get_warning_count(self) -> int:
        """Get count of warning messages"""
        return sum(1 for msg in self.messages if msg.level == LogLevel.WARNING)

    def set_interface(self, interface):
        """The interface whose status line shows errors"""
        self.interface = interface


class Repeated:
    """A problem that can happen over and over (a plugin's invalid
    samples, playback starving, the device's underruns), logged without
    flooding the log: the first time at once, then while it goes on one
    summary at most every PERIOD seconds, and a last one after it stops
    (at the next check a period on: a playback stopped and started again
    goes on summing).
    Quiet for a whole period, it is over: the next time is a first again.
    The first time is
    said on the status line, the cursor going there; the summaries
    quietly, the cursor left where the user works.

    note(n, detail) every time it is checked (n: how many happened since,
    0 if none); first(n, detail) and more(n, seconds, detail) give the
    warnings' text; detail is the last one given in this episode, or
    None."""

    PERIOD = 10.0

    def __init__(self, first: Callable[[int, Optional[str]], str],
                 more: Callable[[int, float, Optional[str]], str],
                 logger: Optional[Logger] = None, clock: Callable[[], float] = time.monotonic):
        self.first, self.more = first, more
        self.logger = logger
        self.clock = clock
        self.active = False         # said lately: the next ones are summed
        self.since = 0.0            # when last said
        self.pending = 0            # how many since then
        self.detail: Optional[str] = None

    def _log(self) -> Logger:
        return self.logger if self.logger is not None else get_logger()

    def note(self, n: int, detail: Optional[str] = None):
        now = self.clock()
        if self.active and now - self.since >= self.PERIOD:
            if self.pending:
                self.flush(now)
            else:
                # (quiet for a whole period: over)
                self.active, self.detail = False, None
        if n <= 0:
            return
        if self.active:
            self.pending += n
            self.detail = detail if detail is not None else self.detail
            return
        self.detail = detail
        self._log().warning(self.first(n, self.detail))
        self.active, self.since, self.pending = True, now, 0

    def flush(self, now: Optional[float] = None):
        """Say what was summed so far, if anything (the episode goes on:
        it is over only after a quiet period, see note)"""
        now = self.clock() if now is None else now
        if self.pending:
            self._log().warning(self.more(self.pending, now - self.since, self.detail),
                                quiet=True)
            self.since, self.pending = now, 0


# Global logger instance
_global_logger = Logger()


def get_logger() -> Logger:
    """Get the global logger instance"""
    return _global_logger
