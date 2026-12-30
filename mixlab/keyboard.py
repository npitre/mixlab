# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The time keys of every keyboard, and the layout where it can be known

A terminal sends characters, not keys: which character a physical key
gives depends on the layout.  On the Linux console (where MixLab is used
with a braille display), the kernel's keymap says it: any program can
read it from its own terminal (KDGKBENT), without privileges.  Elsewhere
(a terminal window: the layout is the display server's), a fallback.
"""

import fcntl
import functools
import os
import re
import struct
import sys

KDGKBENT = 0x4B46         # linux/kd.h: read a keymap entry
KT_LATIN, KT_LETTER = 0, 11
UNICODE = 0x1000          # from there: a Unicode character, xor 0xf000
PLAIN, SHIFT = 0, 1       # the tables without modifiers, with Shift
UP = 103                  # (keycode)
K_UP, K_HOLE = 0x603, 0x200     # the plain Up arrow, nothing

# The key directly above Enter (backslash on a US keyboard: kernel keycode
# 43; on a tall ISO Enter, it is left of Enter's lower half)
ABOVE_ENTER = 43
ABOVE_ENTER_FALLBACK = '\\'

# The six keys above the arrows, for keyboards without them (laptops):
# letters in the same shape, which QWERTY, QWERTZ and AZERTY have at the
# same places, with Shift
TIME_LETTERS = {'F': 'insert', 'G': 'home', 'H': 'pageup',
                'V': 'delete', 'B': 'end', 'N': 'pagedown'}


def with_letters(moves: dict) -> dict:
    """What the six keys do ({key: move}), and the letters like them"""
    return {**moves, **{letter: moves[key] for letter, key in TIME_LETTERS.items()}}


def console_char(keycode: int, fd=None):
    """The character a key gives without modifiers on the Linux console,
    or None (not a console, or not a plain character: a dead key...)"""
    try:
        if fd is None:
            fd = sys.stdin.fileno()
        entry = struct.pack('BBH', PLAIN, keycode, 0)
        _, _, value = struct.unpack('BBH', fcntl.ioctl(fd, KDGKBENT, entry))
    except (OSError, ValueError, AttributeError):
        return None
    kind, code = value >> 8, value & 0xff
    if value >= UNICODE:
        code = value ^ 0xf000
    elif kind not in (KT_LATIN, KT_LETTER):
        return None
    char = chr(code)
    return char if char.isprintable() and not char.isspace() else None


@functools.lru_cache(maxsize=None)
def key_above_enter() -> str:
    """The character of the key above Enter: from the console's keymap, else
    the US keyboard's.  It is the new marker key unless another was chosen
    (marker_key)."""
    return console_char(ABOVE_ENTER) or ABOVE_ENTER_FALLBACK


# The characters the screens where the new marker key works have a use for,
# besides letters and digits (tests/test_keys.py checks them)
USED = "=+-,.?:[]"


def marker_key_refusal(key: str) -> str:
    """Why a key cannot be the new marker key ("": it can).  Only the
    characters that change place from one keyboard to another, and that
    MixLab has no use for."""
    from .modes.help import format_key
    if key == ' ' or len(key) != 1:
        return f"{format_key(key) or key} cannot be the new marker key"
    if key.isascii() and key.isalnum():
        return f"{key}: letters and digits are kept for MixLab's other actions"
    if key in USED:
        return f"{key} already does something else"
    if not key.isprintable() or key.isspace():
        return "This key types nothing that can be shown"
    return ""


KEYS_FILE = "keys.yaml"


@functools.lru_cache(maxsize=None)
def _chosen_marker_key(folder) -> str:
    from .engine import _config
    key = _config(KEYS_FILE).get("new_marker")
    # (edited by hand to what cannot be: as if not chosen)
    return key if isinstance(key, str) and key and not marker_key_refusal(key) else ""


def marker_key() -> str:
    """The character of the new marker key: the one chosen
    (:set-marker-key), else that of the key above Enter"""
    from .engine import config_dir
    return _chosen_marker_key(config_dir()) or key_above_enter()


def choose_marker_key(key: str):
    """Make it the new marker key, on this machine (OSError if it cannot be
    saved).  Kept even if it is the one used until then: which one that is
    differs between a console and a terminal window"""
    from .engine import _config, _save_config
    data = _config(KEYS_FILE)
    data["new_marker"] = key
    _save_config(KEYS_FILE, data)
    _chosen_marker_key.cache_clear()


def arrows_lack_modifiers(fd=None, release=None) -> bool:
    """Whether this is a Linux console where Shift and Ctrl with the arrows
    send nothing of their own: before Linux 7.1, unless its keymap was
    changed (tools/mixlab-console-keys)"""
    version = re.match(r"(\d+)\.(\d+)", os.uname().release if release is None else release)
    if version is not None and (int(version[1]), int(version[2])) >= (7, 1):
        return False
    try:
        if fd is None:
            fd = sys.stdin.fileno()
        entry = fcntl.ioctl(fd, KDGKBENT, struct.pack('BBH', SHIFT, UP, 0))
    except (OSError, ValueError, AttributeError):
        return False                # (not a console)
    return struct.unpack('BBH', entry)[2] in (K_UP, K_HOLE)
