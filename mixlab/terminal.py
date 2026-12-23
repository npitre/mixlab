# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The terminal: keys in, the screen out, and the loop between them

MixLab's own, replacing prompt_toolkit (which did more than MixLab
needs, and decoded some keys wrongly).  Three parts:

- KeyDecoder turns what the terminal sends into key names, the names
  the screens bind: characters as themselves, "enter", "escape", "up",
  "c-up" (Ctrl), "s-up" (Shift), "c-s-up", "a-x" (Alt), "c-z", "f5"...
  It knows xterm's sequences (and those of terminals like it) and the
  Linux console's, including the modified editing keys in the tilde
  form, ESC [ N ; M ~, that tools/console-csi-keys.py gives the console.
  Alt+key arrives as Escape then the key: a lone Escape is only known
  as one once nothing follows it for ESCAPE_DELAY seconds.

- Screen draws rows of (style, text) fragments, redrawing only the rows
  that changed, and puts the cursor where it is asked to: a screen
  reader or a braille display follows it.

- Terminal runs the loop: it waits for keys, and for redraw requests
  and calls from other threads (refresh(), call_soon(), both thread
  safe), and redraws when something asked for it.
"""

import codecs
import os
import selectors
import signal
import sys
import termios
import threading
import time
import tty
import unicodedata
from collections import deque
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Tuple

ESCAPE_DELAY = 0.05     # seconds: a lone Escape, not the start of a sequence


@lru_cache(maxsize=4096)
def char_width(ch: str) -> int:
    """Columns a character takes on a terminal: 0 (combining), 1 or 2 (wide)"""
    if unicodedata.combining(ch) or unicodedata.category(ch) in ('Mn', 'Me', 'Cf'):
        return 0
    if unicodedata.east_asian_width(ch) in ('W', 'F'):
        return 2
    return 1


def text_width(text: str) -> int:
    return sum(char_width(ch) for ch in text)


# ----------------------------------------------------------------------
# Keys
# ----------------------------------------------------------------------

# The final character of ESC [ ... X and ESC O X
_LETTER_KEYS = {'A': 'up', 'B': 'down', 'C': 'right', 'D': 'left',
                'H': 'home', 'F': 'end', 'E': 'begin',
                'P': 'f1', 'Q': 'f2', 'R': 'f3', 'S': 'f4'}
# N of ESC [ N ~ (7 and 8: rxvt's Home and End)
_TILDE_KEYS = {1: 'home', 2: 'insert', 3: 'delete', 4: 'end', 5: 'pageup', 6: 'pagedown',
               7: 'home', 8: 'end',
               11: 'f1', 12: 'f2', 13: 'f3', 14: 'f4', 15: 'f5', 17: 'f6', 18: 'f7',
               19: 'f8', 20: 'f9', 21: 'f10', 23: 'f11', 24: 'f12',
               # (F13-F20: the Linux console's Shift+F3 to Shift+F10)
               25: 'f13', 26: 'f14', 28: 'f15', 29: 'f16', 31: 'f17', 32: 'f18',
               33: 'f19', 34: 'f20'}
# The Linux console's F1-F5: ESC [ [ A to E
_CONSOLE_F = {'A': 'f1', 'B': 'f2', 'C': 'f3', 'D': 'f4', 'E': 'f5'}
# Control characters (Tab, Enter and Backspace by their names)
_CONTROL = {'\t': 'tab', '\r': 'enter', '\x7f': 'backspace', '\x08': 'backspace',
            '\x00': 'c-@', '\x1c': 'c-\\', '\x1d': 'c-]', '\x1e': 'c-^', '\x1f': 'c-_'}


def _modified(name: str, mod: int) -> str:
    """A key's name with the modifiers of an xterm modifier parameter
    (1 + Shift 1 + Alt 2 + Ctrl 4): s-up, c-up, c-s-up, a-c-up..."""
    bits = max(0, mod - 1)
    prefix = ('a-' if bits & 2 else '') + ('c-' if bits & 4 else '') + ('s-' if bits & 1 else '')
    return prefix + name


class KeyDecoder:
    """Text from the terminal in, key names out (see the module's
    docstring).  feed() what was read; keys() then gives the keys
    complete so far.  An Escape alone at the end waits for what may
    follow it: pending() says so, and flush() (ESCAPE_DELAY later, if
    nothing came) makes it a key."""

    def __init__(self):
        self._utf8 = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self._buffer = ""

    def feed(self, data) -> List[str]:
        if isinstance(data, bytes):
            data = self._utf8.decode(data)
        self._buffer += data
        return self._decode(final=False)

    def pending(self) -> bool:
        return bool(self._buffer)

    def flush(self) -> List[str]:
        return self._decode(final=True)

    def _decode(self, final: bool) -> List[str]:
        keys: List[str] = []
        while self._buffer:
            found = self._one(self._buffer, final)
            if found is None:       # (incomplete: wait for more)
                break
            key, used = found
            self._buffer = self._buffer[used:]
            if key:
                keys.append(key)
        return keys

    def _one(self, text: str, final: bool) -> Optional[Tuple[Optional[str], int]]:
        """The first key of text and the characters it took (None as the
        key: a sequence ignored); None if text may be the start of a key
        still coming"""
        ch = text[0]
        if ch != '\x1b':
            return self._plain(ch), 1
        if len(text) == 1:
            return ('escape', 1) if final else None
        nxt = text[1]
        if nxt in '[O':
            if nxt == '[':
                found = self._csi(text)
            else:
                found = self._ss3(text)
            if found is not None:
                return found
            if not final:
                return None
            # (an incomplete sequence, nothing more came: Alt+[ or Alt+O)
            return 'a-' + nxt, 2
        # Escape then a key: Alt+key
        if nxt == '\x1b':
            # Escape, then a sequence: Alt with that key; else two Escapes
            # (pressed quickly, or held)
            if len(text) < 3:
                return None if not final else ('escape', 1)
            if text[2] not in '[O':
                return 'escape', 1
            inner = self._one(text[1:], final)
            if inner is None:
                return None
            key, used = inner
            if key is None or key.startswith('a-'):
                # (Escape, then Alt+[ or Alt+O: nothing more came)
                return 'escape', 1
            return 'a-' + key, used + 1
        if nxt == '\t':
            # (the Linux console's Shift+Tab: Meta_Tab in its keymaps)
            return 's-tab', 2
        return 'a-' + self._plain(nxt), 2

    @staticmethod
    def _plain(ch: str) -> str:
        if ch in _CONTROL:
            return _CONTROL[ch]
        code = ord(ch)
        if code < 0x20:
            return 'c-' + chr(code + 0x60)
        return ch

    @staticmethod
    def _ss3(text: str) -> Optional[Tuple[Optional[str], int]]:
        """ESC O X, or ESC O M X with a modifier (some terminals' Shift+F1:
        ESC O 2 P): (key, length), None if incomplete"""
        k = 2
        while k < len(text) and text[k].isdigit():
            k += 1
        if k >= len(text):
            return None if k - 2 < 4 else (None, k)
        name = _LETTER_KEYS.get(text[k])
        mod = int(text[2:k]) if k > 2 else 1
        return (_modified(name, mod) if name else None), k + 1

    @staticmethod
    def _csi(text: str) -> Optional[Tuple[Optional[str], int]]:
        """ESC [ ...: (key, length), None if incomplete"""
        if len(text) >= 3 and text[2] == '[':
            # (the Linux console's F1-F5)
            if len(text) < 4:
                return None
            return _CONSOLE_F.get(text[3]), 4
        k = 2
        while k < len(text) and not ('\x40' <= text[k] <= '\x7e'):
            k += 1
        if k >= len(text):
            return None if k - 2 < 32 else (None, k)     # (too long: dropped)
        final, params = text[k], text[2:k]
        length = k + 1
        try:
            numbers = [int(p) if p else 1 for p in params.split(';')] if params else []
        except ValueError:
            return None, length
        if final == 'Z' and not params:
            return 's-tab', length
        # (Ctrl+Space where it is not NUL: "CSI 32;5u", or xterm's
        # modifyOtherKeys "CSI 27;5;32~")
        if (final == 'u' and numbers[:2] == [32, 5]) or \
                (final == '~' and numbers[:3] == [27, 5, 32]):
            return 'c-@', length
        if final == '~':
            name = _TILDE_KEYS.get(numbers[0]) if numbers else None
            if name is None:
                return None, length
            return _modified(name, numbers[1] if len(numbers) > 1 else 1), length
        name = _LETTER_KEYS.get(final)
        if name is None:
            return None, length
        return _modified(name, numbers[1] if len(numbers) > 1 else 1), length


# ----------------------------------------------------------------------
# The screen
# ----------------------------------------------------------------------

Fragment = Tuple[str, str]
Row = List[Fragment]

# What the styles of the fragments are drawn with (SGR parameters)
STYLES: Dict[str, str] = {
    'class:header': '7',
    'class:selected': '7',
    'class:bold': '1',
    'class:status': '1',
    'class:title': '1',
    'class:error': '1;31',
    'class:log-error': '31',
    'class:log-warning': '33',
    'class:log-debug': '90',
}
_WORDS = {'bold': '1', 'reverse': '7', 'underline': '4', 'italic': '3', 'dim': '2'}
_COLOURS = {'black': 0, 'red': 1, 'green': 2, 'yellow': 3, 'blue': 4, 'magenta': 5,
            'cyan': 6, 'white': 7}


@lru_cache(maxsize=256)
def sgr(style: str) -> str:
    """The escape sequence drawing with a style ("class:x", "bold",
    "ansired"... separated by spaces): reset, then its attributes"""
    codes = []
    for word in style.split():
        if word.startswith('class:'):
            code = STYLES.get(word)
        elif word in _WORDS:
            code = _WORDS[word]
        else:
            colour = word[3:] if word.startswith('fg:') else word
            code = None
            if colour.startswith('ansibright') and colour[10:] in _COLOURS:
                code = str(90 + _COLOURS[colour[10:]])
            elif colour.startswith('ansi') and colour[4:] in _COLOURS:
                code = str(30 + _COLOURS[colour[4:]])
        if code:
            codes.append(code)
    return '\x1b[0' + ''.join(';' + c for c in codes) + 'm'


def row_text(row: Row) -> str:
    """A row as the terminal is sent it (drawn from no style, which it
    ends with)"""
    out = []
    style = ''
    for s, text in row:
        if not text:
            continue
        # (control characters would move the terminal's cursor)
        text = ''.join(ch if ch >= ' ' and ch != '\x7f' else '?' for ch in text)
        if s != style:
            out.append(sgr(s))
            style = s
        out.append(text)
    if style:
        out.append('\x1b[0m')
    return ''.join(out)


class Screen:
    """Rows drawn on the terminal: draw() sends only those that changed
    since the last drawing (all of them after clear())"""

    def __init__(self, write: Callable[[str], None]):
        self._write = write
        self._shown: List[str] = []

    def clear(self):
        self._shown = []
        self._write('\x1b[0m\x1b[2J')

    def draw(self, rows: List[Row], cursor: Tuple[int, int]):
        out = ['\x1b[?25l']
        texts = [row_text(r) for r in rows]
        for k, text in enumerate(texts):
            if k < len(self._shown) and self._shown[k] == text:
                continue
            # (cleared first: erasing after it would take a full row's last
            # character, the cursor being on it)
            out.append(f'\x1b[{k + 1};1H\x1b[K{text}')
        if len(texts) < len(self._shown):
            out.append(f'\x1b[{len(texts) + 1};1H\x1b[J')
        self._shown = texts
        out.append(f'\x1b[{cursor[0] + 1};{cursor[1] + 1}H\x1b[?25h')
        self._write(''.join(out))


# ----------------------------------------------------------------------
# The loop
# ----------------------------------------------------------------------

class Terminal:
    """The terminal as MixLab uses it: full screen, keys one by one.

    run(on_key, render) until exit(): on_key(name) for each key;
    render() -> (rows, (row, column) of the cursor) whenever the screen
    may have changed (after keys, refresh(), call_soon() calls, a new
    terminal size)."""

    def __init__(self, stdin=None, stdout=None):
        self._in = stdin if stdin is not None else sys.stdin
        self._out = stdout if stdout is not None else sys.stdout
        self._calls: deque = deque()
        self._dirty = True
        self._full = False
        self._running = False
        self._exit = False
        self._wake_r = self._wake_w = None
        self._lock = threading.Lock()
        self.screen = Screen(self._write)

    # -- from any thread ---------------------------------------------------

    @property
    def running(self) -> bool:
        return self._running

    def refresh(self, full: bool = False):
        """Redraw soon (full: every row, as after Ctrl+L)"""
        self._dirty = True
        if full:
            self._full = True
        self._wake()

    def call_soon(self, fn: Callable[[], None]):
        """Run fn in the loop, then redraw"""
        self._calls.append(fn)
        self._wake()

    def exit(self):
        self._exit = True
        self._wake()

    def _wake(self):
        w = self._wake_w
        if w is not None:
            try:
                os.write(w, b'x')
            except (BlockingIOError, OSError):
                pass        # (full: it will wake anyway)

    # -- the terminal --------------------------------------------------------

    def size(self) -> Tuple[int, int]:
        """(columns, rows)"""
        try:
            size = os.get_terminal_size(self._out.fileno())
            return size.columns, size.lines
        except (OSError, ValueError, AttributeError):
            return 80, 24

    def _write(self, text: str):
        data = text.encode('utf-8', errors='replace')
        fd = self._out.fileno()
        while data:
            try:
                n = os.write(fd, data)
            except BlockingIOError:
                selectors.DefaultSelector().select(0.01)
                continue
            data = data[n:]

    def bell(self):
        self._write('\a')

    # -- the loop -------------------------------------------------------------

    def run(self, on_key: Callable[[str], None], render: Callable[[], Tuple[List[Row], Tuple[int, int]]],
            on_error: Callable[[BaseException], None] = None):
        fd = self._in.fileno()
        saved = termios.tcgetattr(fd)
        self._wake_r, self._wake_w = os.pipe()
        os.set_blocking(self._wake_r, False)
        os.set_blocking(self._wake_w, False)
        old_winch = signal.signal(signal.SIGWINCH, lambda *_: self.refresh(full=True))
        decoder = KeyDecoder()
        selector = selectors.DefaultSelector()
        selector.register(fd, selectors.EVENT_READ, 'keys')
        selector.register(self._wake_r, selectors.EVENT_READ, 'wake')
        escape_at = None

        def guarded(fn, *args):
            try:
                fn(*args)
            except Exception as e:
                if on_error is None:
                    raise
                on_error(e)

        try:
            tty.setraw(fd, termios.TCSANOW)
            # (the alternate screen, kept by the terminal apart from what
            # was there, which comes back at the end; no automatic wrap:
            # a full last row would scroll the screen)
            self._write('\x1b[?1049h\x1b[?7l')
            self.screen.clear()
            self._running = True
            self._exit = False
            while not self._exit:
                if self._full:
                    self._full = False
                    self.screen.clear()
                if self._dirty:
                    self._dirty = False
                    rows, cursor = render()
                    self.screen.draw(rows, cursor)
                timeout = None
                if escape_at is not None:
                    timeout = max(0.0, escape_at - time.monotonic())
                events = selector.select(timeout)
                keys: List[str] = []
                for key, _ in events:
                    if key.data == 'wake':
                        try:
                            while os.read(self._wake_r, 4096):
                                pass
                        except BlockingIOError:
                            pass
                    else:
                        try:
                            data = os.read(fd, 4096)
                        except BlockingIOError:
                            data = b''
                        if data:
                            keys.extend(decoder.feed(data))
                if decoder.pending():
                    if escape_at is None or any(k.data == 'keys' for k, _ in events):
                        escape_at = time.monotonic() + ESCAPE_DELAY
                    if time.monotonic() >= escape_at:
                        keys.extend(decoder.flush())
                        escape_at = None
                else:
                    escape_at = None
                for name in keys:
                    guarded(on_key, name)
                    self._dirty = True
                    if self._exit:
                        break
                while self._calls:
                    guarded(self._calls.popleft())
                    self._dirty = True
        finally:
            self._running = False
            # (the cursor to the last row first: a terminal without an
            # alternate screen keeps MixLab's, and what is printed after
            # goes below it; with one, the cursor saved on entering it
            # comes back)
            self._write(f'\x1b[0m\x1b[{self.size()[1]};1H'
                        '\x1b[?7h\x1b[?25h\x1b[?1049l')
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
            signal.signal(signal.SIGWINCH, old_winch)
            selector.close()
            r, w = self._wake_r, self._wake_w
            self._wake_r = self._wake_w = None
            os.close(r)
            os.close(w)
