#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Make the Linux console report modifiers with the arrows, Insert,
Delete, Home, End, PageUp and PageDown

Linux 7.1 added the KT_CSI key type: such a key sends ESC [ N ~, or
ESC [ N ; M ~ with Shift, Alt or Ctrl held (M as in xterm), and its
arrows report modifiers by themselves.  The usual keymaps still bind the
six keys to the legacy function keysyms (Find, Insert, Remove, Select,
Prior, Next), which send the same sequence whatever the modifiers, and
kbd before 2.10 cannot load Csi_* keysyms.  This rebinds the six keys in
the loaded keymap, without kbd: in every table where a key has its
legacy keysym, the keysym becomes the CSI one.

Older kernels (--strings, the default before 7.1): the arrows and the six
keys, with Shift, Ctrl, Alt and their combinations, are bound to function
keys the keymap does not use, whose strings are set to what xterm sends
(ESC [ 1 ; M A for Shift+Up, ESC [ N ; M ~ for the six keys), in the
modifier tables the keymap has (many have none for Shift+Ctrl+Alt).

Either way, Shift+Tab sends BackTab (ESC [ Z, a function key string) where
the keymap has it send Tab or Alt+Tab (Meta_Tab, as many do).  Only
bindings that are the same as the key's without modifiers (or nothing)
are changed: Shift+PageUp/PageDown keep scrolling the console,
Alt+Left/Right keep switching consoles, Ctrl+Alt+Delete stays.  The
keymap is shared by all consoles and lasts until the next keymap is
loaded (a reboot, loadkeys, setupcon).

What each change replaced is kept in /run/console-csi-keys.json (until
the next boot, as the keymap), and --restore puts it back: the keymap as
it was, whichever way it was changed (bindings since changed by someone
else are left).  Without that record (a reboot since, or an earlier
version of this tool), --restore binds the six keys and the arrows back
to their legacy keysyms wherever this tool's bindings are, and BackTab
stays.  Either way, a modifier table made by an earlier version (holding
nothing but this tool's strings) is removed.

    sudo tools/console-csi-keys.py            # rebind
    sudo tools/console-csi-keys.py --restore  # the keymap as it was
    tools/console-csi-keys.py --show          # current bindings

Changing the keymap needs root.  Reading it works for anyone from a
console; elsewhere (a terminal emulator, ssh) it needs root too, to
open /dev/tty0.
"""

import argparse
import errno
import fcntl
import json
import os
import struct
import sys

KDGKBTYPE = 0x4B33
KDGKBENT = 0x4B46
KDSKBENT = 0x4B47
KDGKBSENT = 0x4B48
KDSKBSENT = 0x4B49
MAX_NR_KEYMAPS = 256
MAX_NR_FUNC = 256
NR_KEYS = 256
KBSENT_LEN = 512   # (struct kbsentry's string, before Linux 6.8 too)

KT_FN = 1
KT_SPEC = 2
KT_CUR = 6
KT_META = 8
KT_CSI = 15
TAB = 15                # (keycode)
BACKTAB = b"\x1b[Z"
K_HOLE = (KT_SPEC << 8) | 0
K_NOSUCHMAP = (KT_SPEC << 8) | 127

# Key: (keycode, legacy FN value, CSI parameter)
KEYS = {
    "Home": (102, 20, 1),       # Find
    "Insert": (110, 21, 2),
    "Delete": (111, 22, 3),     # Remove
    "End": (107, 23, 4),        # Select
    "PageUp": (104, 24, 5),     # Prior
    "PageDown": (109, 25, 6),   # Next
}

# Arrows (--strings): keycode, KT_CUR value, xterm's final letter
ARROWS = {
    "Up": (103, 3, "A"),
    "Down": (108, 0, "B"),
    "Right": (106, 2, "C"),
    "Left": (105, 1, "D"),
}

# Tables given strings (--strings): Shift, Ctrl, Alt and their
# combinations (keymap table bits: Shift 1, Control 4, Alt 8)
STRING_TABLES = [1, 4, 5, 8, 9, 12, 13]

MODIFIERS = ["Shift", "AltGr", "Control", "Alt",
             "ShiftL", "ShiftR", "CtrlL", "CtrlR", "CapsShift"]


def table_name(t):
    names = [m for i, m in enumerate(MODIFIERS) if t & (1 << i)]
    return "+".join(names) or "plain"


def K(ktype, value):
    return (ktype << 8) | value


def console_fd():
    """The console to work on: standard input if it is one, else /dev/tty0"""
    for path in (None, "/dev/tty0"):
        try:
            fd = sys.stdin.fileno() if path is None else os.open(path, os.O_RDWR)
        except OSError as e:
            sys.exit(f"cannot open {path}: {e.strerror} (run it from a console, "
                     "or with sudo)")
        try:
            fcntl.ioctl(fd, KDGKBTYPE, bytearray(1))
            return fd
        except OSError:
            if path is not None:
                sys.exit(f"{path} is not a console")
    sys.exit("not a console")


def get(fd, table, keycode):
    buf = bytearray(struct.pack("BBH", table, keycode, 0))
    fcntl.ioctl(fd, KDGKBENT, buf)
    return struct.unpack("BBH", buf)[2]


def put(fd, table, keycode, value):
    try:
        fcntl.ioctl(fd, KDSKBENT, struct.pack("BBH", table, keycode, value))
    except PermissionError:
        sys.exit("not allowed to change the keymap: run it with sudo")
    except OSError as e:
        if value >> 8 & 0x0f == KT_CSI:
            sys.exit(f"the kernel refused the CSI key type ({e.strerror}): it needs Linux 7.1 "
                     "or later (--strings works on older kernels)")
        sys.exit(f"the kernel refused to bind key {keycode} in the {table_name(table)} table "
                 f"({e.strerror})")


# What --restore puts back (see above)
STATE = "/run/console-csi-keys.json"


class Record:
    """The entries and strings changed: (was, made) of each, in STATE"""

    def __init__(self):
        self.entries, self.strings = {}, {}
        try:
            with open(STATE) as f:
                data = json.load(f)
            self.entries = {tuple(int(x) for x in k.split(",")): [int(a), int(b)]
                            for k, (a, b) in data["entries"].items()}
            self.strings = {int(k): [bytes.fromhex(a), bytes.fromhex(b)]
                            for k, (a, b) in data["strings"].items()}
            self.found = True
        except FileNotFoundError:
            self.found = False
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
            sys.exit(f"{STATE} cannot be read ({e}): remove it to go on without it")

    def put(self, fd, table, keycode, value):
        was = get(fd, table, keycode)
        put(fd, table, keycode, value)
        self.entries.setdefault((table, keycode), [was, value])[1] = value

    def put_string(self, fd, func, text: bytes):
        was = get_string(fd, func)
        put_string(fd, func, text)
        self.strings.setdefault(func, [was, text])[1] = text

    def save(self):
        if not self.entries and not self.strings:
            return
        data = {"entries": {f"{t},{c}": v for (t, c), v in self.entries.items()},
                "strings": {str(f): [a.hex(), b.hex()] for f, (a, b) in self.strings.items()}}
        try:
            with open(STATE + ".new", "w") as f:
                json.dump(data, f)
                f.write("\n")
            os.replace(STATE + ".new", STATE)
        except OSError as e:
            print(f"cannot keep what was changed in {STATE} ({e.strerror}): "
                  "--restore will bind the legacy keysyms back", file=sys.stderr)

    def restore(self, fd) -> int:
        """Puts back what was changed and is still as made: entries
        changed"""
        changed = 0
        for (t, code), (was, made) in self.entries.items():
            if get(fd, t, code) == made:
                put(fd, t, code, was)
                changed += 1
        for f, (was, made) in self.strings.items():
            if get_string(fd, f) == made:
                put_string(fd, f, was)
        os.remove(STATE)
        return changed


def kernel_has_csi(release=None):
    """KT_CSI exists from Linux 7.1 on (older kernels might take the
    value in Unicode mode and bind the keys to nothing): a release not
    understood is taken for an older one (the strings work on any)"""
    import re
    if release is None:
        release = os.uname().release
    match = re.match(r"(\d+)\.(\d+)", release)
    return match is not None and (int(match[1]), int(match[2])) >= (7, 1)


def get_string(fd, func):
    buf = bytearray(struct.pack(f"B{KBSENT_LEN}s", func, b""))
    fcntl.ioctl(fd, KDGKBSENT, buf)
    return bytes(buf[1:]).split(b"\0")[0]


def put_string(fd, func, text: bytes):
    try:
        fcntl.ioctl(fd, KDSKBSENT, struct.pack(f"B{KBSENT_LEN}s", func, text))
    except PermissionError:
        sys.exit("not allowed to change the keymap: run it with sudo")
    except OSError as e:
        sys.exit(f"the kernel refused the string of function key {func} ({e.strerror}"
                 f"{': no room left for strings' if e.errno == errno.ENOSPC else ''})")


def ours(text: bytes) -> bool:
    """A string this tool set: ESC [ 1 ; M letter, or ESC [ N ; M ~"""
    import re
    return re.fullmatch(rb"\x1b\[\d;\d+[ABCD~]", text) is not None


def sequence(key: str, table: int) -> bytes:
    """What xterm sends for key with the modifiers of a keymap table"""
    m = 1 + (1 if table & 1 else 0) + (2 if table & 8 else 0) + (4 if table & 4 else 0)
    if key in ARROWS:
        return f"\x1b[1;{m}{ARROWS[key][2]}".encode()
    return f"\x1b[{KEYS[key][2]};{m}~".encode()


def plain_keysym(key: str) -> int:
    if key in ARROWS:
        return K(KT_CUR, ARROWS[key][1])
    return K(KT_FN, KEYS[key][1])


def keycode(key: str) -> int:
    return (ARROWS[key] if key in ARROWS else KEYS[key])[0]


def slots(fd, tables):
    """Function keys used (bound somewhere, or with a string not this
    tool's), and this tool's strings: {string: function key}"""
    used, mine = set(), {}
    for t in tables:
        for code in range(NR_KEYS):
            v = get(fd, t, code)
            if v >> 8 & 0x0f == KT_FN:
                used.add(v & 0xff)
    for f in range(MAX_NR_FUNC):
        text = get_string(fd, f)
        if ours(text):
            mine[text] = f
        elif text:
            used.add(f)
    return used, mine


def back_tab(fd, record: Record) -> int:
    """Shift+Tab sends BackTab where it sends Tab or Meta_Tab: entries
    changed"""
    tables = [t for t in range(MAX_NR_KEYMAPS) if get(fd, t, 0) != K_NOSUCHMAP]
    v = get(fd, 1, TAB) if 1 in tables else K_NOSUCHMAP
    if v != K_NOSUCHMAP and v & 0x0fff not in (9, K(KT_META, 9)):
        return 0        # (something else, BackTab already)
    f = next((f for f in range(MAX_NR_FUNC) if get_string(fd, f) == BACKTAB), None)
    if f is None:
        used, mine = slots(fd, tables)
        free = [f for f in range(MAX_NR_FUNC - 1, 0, -1)
                if f not in used and f not in mine.values()]
        if not free:
            sys.exit("no function key left for BackTab")
        f = free[0]
        record.put_string(fd, f, BACKTAB)
    record.put(fd, 1, TAB, K(KT_FN, f))
    return 1


def strings(fd, record: Record) -> int:
    """Bind the modified arrows and six keys to function strings: entries
    changed"""
    tables = [t for t in range(MAX_NR_KEYMAPS) if get(fd, t, 0) != K_NOSUCHMAP]
    used, mine = slots(fd, tables)
    changed = 0
    free = [f for f in range(MAX_NR_FUNC - 1, 0, -1) if f not in used and f not in mine.values()]
    for key in list(ARROWS) + list(KEYS):
        code, plain = keycode(key), plain_keysym(key)
        # (only the tables the keymap has: one made here would hold no
        # Shift, Ctrl or Alt, which released in it would stay held)
        for t in [t for t in STRING_TABLES if t in tables]:
            text = sequence(key, t)
            v = get(fd, t, code)
            if v >> 8 & 0x0f == KT_FN and mine.get(text) == v & 0xff:
                continue        # (done already)
            if v not in (plain, K_HOLE):
                continue        # (something else: kept)
            f = mine.get(text)
            if f is None:
                if not free:
                    sys.exit("no function key left for the strings")
                f = free.pop(0)
                record.put_string(fd, f, text)
                mine[text] = f
            record.put(fd, t, code, K(KT_FN, f))
            changed += 1
    return changed


def csi(fd, record: Record) -> int:
    """Bind the six keys to their CSI keysyms where they have their legacy
    ones: entries changed"""
    changed = 0
    for t in [t for t in range(MAX_NR_KEYMAPS) if get(fd, t, 0) != K_NOSUCHMAP]:
        for code, fn, n in KEYS.values():
            if get(fd, t, code) == K(KT_FN, fn):
                record.put(fd, t, code, K(KT_CSI, n))
                changed += 1
    return changed


def drop_made_tables(fd) -> int:
    """Remove the modifier tables an earlier version made (holding nothing
    but this tool's strings): tables removed"""
    dropped = 0
    for t in range(1, MAX_NR_KEYMAPS):
        if get(fd, t, 0) == K_NOSUCHMAP:
            continue
        values = [get(fd, t, code) for code in range(1, NR_KEYS)]
        bound = [v for v in values if v != K_HOLE]
        if bound and all(v >> 8 & 0x0f == KT_FN and ours(get_string(fd, v & 0xff))
                         for v in bound):
            put(fd, t, 0, K_NOSUCHMAP)
            dropped += 1
    return dropped


def legacy(fd) -> int:
    """Without a record: the six keys and the arrows bound back to their
    legacy keysyms wherever this tool bound them, its strings cleared:
    entries changed"""
    tables = [t for t in range(MAX_NR_KEYMAPS) if get(fd, t, 0) != K_NOSUCHMAP]
    _, mine = slots(fd, tables)
    changed = 0
    for key in list(ARROWS) + list(KEYS):
        for t in tables:
            v = get(fd, t, keycode(key))
            if (v >> 8 & 0x0f == KT_CSI and key in KEYS and v & 0xff == KEYS[key][2]) or \
                    (t and v >> 8 & 0x0f == KT_FN and (v & 0xff) in mine.values()):
                put(fd, t, keycode(key), plain_keysym(key))
                changed += 1
    for f in mine.values():
        put_string(fd, f, b"")
    return changed


def restore(fd) -> int:
    """The keymap as it was (see above): entries changed"""
    changed = drop_made_tables(fd)
    record = Record()
    if record.found:
        return changed + record.restore(fd)
    print(f"no record of what was changed ({STATE}): the legacy keysyms are bound back")
    return changed + legacy(fd)


def describe(v, fd=None):
    t, n = v >> 8 & 0x0f, v & 0xff
    if v == K_HOLE:
        return "-"
    if t == KT_CSI:
        return f"CSI {n}"
    if t == KT_CUR:
        return {0: "Down", 1: "Left", 2: "Right", 3: "Up"}.get(n, f"0x{v:04x}")
    if t == KT_FN:
        legacy = {20: "Find", 21: "Insert", 22: "Remove", 23: "Select", 24: "Prior",
                  25: "Next"}.get(n)
        if legacy:
            return legacy
        text = get_string(fd, n) if fd is not None else b""
        return f"fn{n}" + (f"({text[1:].decode()})" if ours(text) or text == BACKTAB else "")
    if t == KT_META and n == 9:
        return "Meta_Tab"
    if v & 0x0fff == 9:
        return "Tab"
    return f"0x{v:04x}"


def show_tab(fd):
    v = get(fd, 1, TAB) if get(fd, 1, 0) != K_NOSUCHMAP else K_NOSUCHMAP
    print(f"{'Shift+Tab':9} {describe(v, fd) if v != K_NOSUCHMAP else '(no Shift table)'}")


def show(fd, use_strings: bool):
    tables = [t for t in range(MAX_NR_KEYMAPS) if get(fd, t, 0) != K_NOSUCHMAP]
    for key in (list(ARROWS) if use_strings else []) + list(KEYS):
        row = [f"{table_name(t)}={describe(get(fd, t, keycode(key)), fd)}" for t in tables
               if t == 0 or get(fd, t, keycode(key)) != K_HOLE]
        print(f"{key:9} {' '.join(row)}")
    show_tab(fd)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--restore", action="store_true", help="the keymap as it was")
    ap.add_argument("--show", action="store_true", help="show the current bindings")
    ap.add_argument("--strings", action="store_true",
                    help="function strings rather than the CSI key type (the default "
                         "before Linux 7.1)")
    args = ap.parse_args()
    use_strings = args.strings or not kernel_has_csi()
    fd = console_fd()
    if args.show:
        show(fd, use_strings)
        return
    if args.restore:
        changed = restore(fd)
    else:
        changed = drop_made_tables(fd)
        record = Record()
        try:
            changed += strings(fd, record) if use_strings else csi(fd, record)
            changed += back_tab(fd, record)
        finally:
            record.save()
    print(f"{changed} entries changed")


if __name__ == "__main__":
    main()
