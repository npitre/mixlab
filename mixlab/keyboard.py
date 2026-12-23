# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The keyboard's layout, where it can be known

A terminal sends characters, not keys: which character a physical key
gives depends on the layout.  On the Linux console (where MixLab is used
with a braille display), the kernel's keymap says it: any program can
read it from its own terminal (KDGKBENT), without privileges.  Elsewhere
(a terminal window: the layout is the display server's), a fallback.
"""

import fcntl
import functools
import struct
import sys

KDGKBENT = 0x4B46         # linux/kd.h: read a keymap entry
KT_LATIN, KT_LETTER = 0, 11
PLAIN = 0                 # the table without modifiers

# The key directly above Enter (backslash on a US keyboard: kernel keycode
# 43; on a tall ISO Enter, it is left of Enter's lower half)
ABOVE_ENTER = 43
ABOVE_ENTER_FALLBACK = '\\'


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
    if kind not in (KT_LATIN, KT_LETTER):
        return None
    char = chr(code)
    return char if char.isprintable() and not char.isspace() else None


@functools.lru_cache(maxsize=None)
def key_above_enter() -> str:
    """The character of the new marker key (the key above Enter): from the
    console's keymap, else the US keyboard's"""
    return console_char(ABOVE_ENTER) or ABOVE_ENTER_FALLBACK
