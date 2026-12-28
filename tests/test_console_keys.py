# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""tools/mixlab-console-keys, on a keymap kept in memory (the console's
ioctls simulated: no console needed)"""

import copy
import importlib.machinery
import importlib.util
import struct
from pathlib import Path

import pytest

TOOL = Path(__file__).parent.parent / "tools" / "mixlab-console-keys"


def load_tool():
    loader = importlib.machinery.SourceFileLoader("mixlab_console_keys", str(TOOL))
    spec = importlib.util.spec_from_loader("mixlab_console_keys", loader)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


tool = load_tool()
K = tool.K
HOLE, NOSUCHMAP = tool.K_HOLE, tool.K_NOSUCHMAP
ALLOCATED = K(tool.KT_SPEC, 126)
KT_SHIFT = 7
SHIFT, CTRL, ALT = 42, 29, 56     # (keycodes)


class Keymap:
    """The kernel's keymap as the ioctls see it: a keymap like the usual
    ones (tables plain, Shift, AltGr, Control and their combinations up
    to 12: Control+Alt, none for Shift+Control+Alt), function keys F1 to
    F20 given strings"""

    def __init__(self, tables=(0, 1, 2, 3, 4, 5, 6, 8, 9, 12)):
        self.maps = {}
        for t in tables:
            row = [HOLE] * 256
            row[SHIFT] = K(KT_SHIFT, 0)
            row[CTRL] = K(KT_SHIFT, 2)
            row[ALT] = K(KT_SHIFT, 3)
            for code, fn, _ in tool.KEYS.values():
                row[code] = K(tool.KT_FN, fn)
            for code, cur, _ in tool.ARROWS.values():
                row[code] = K(tool.KT_CUR, cur)
            row[tool.TAB] = 9 if t == 0 else K(tool.KT_META, 9)
            row[0] = ALLOCATED
            self.maps[t] = row
        self.maps[1][104] = K(tool.KT_SPEC, 20)      # Shift+PageUp: Scroll_Backward
        self.maps[8][105] = K(5, 1)                  # Alt+Left: Decr_Console
        self.maps[4][103] = HOLE                     # (Ctrl+Up: nothing)
        self.strings = {f: b"" for f in range(256)}
        for f in range(20):
            self.strings[f] = f"\x1b[[{f}".encode()

    def ioctl(self, fd, request, arg):
        if request == tool.KDGKBTYPE:
            return 0
        if request == tool.KDGKBENT:
            t, code, _ = struct.unpack("BBH", bytes(arg))
            row = self.maps.get(t)
            arg[:] = struct.pack("BBH", t, code, row[code] if row else (HOLE if code else NOSUCHMAP))
            return 0
        if request == tool.KDSKBENT:
            t, code, v = struct.unpack("BBH", bytes(arg))
            if code == 0 and v == NOSUCHMAP:
                self.maps.pop(t, None)
                return 0
            if t not in self.maps:
                self.maps[t] = [HOLE] * 256
                self.maps[t][0] = ALLOCATED
            self.maps[t][code] = v
            return 0
        if request == tool.KDGKBSENT:
            arg[1:] = self.strings[arg[0]].ljust(tool.KBSENT_LEN, b"\0")
            return 0
        if request == tool.KDSKBSENT:
            self.strings[arg[0]] = bytes(arg[1:]).split(b"\0")[0]
            return 0
        raise OSError(25, "Inappropriate ioctl for device")


class FakeFcntl:
    def __init__(self, keymap):
        self.ioctl = keymap.ioctl


@pytest.fixture
def keymap(monkeypatch, tmp_path):
    km = Keymap()
    monkeypatch.setattr(tool, "fcntl", FakeFcntl(km))
    monkeypatch.setattr(tool, "console_fd", lambda: 0)
    monkeypatch.setattr(tool, "STATE", str(tmp_path / "console-csi-keys.json"))
    return km


def run(monkeypatch, capsys, *args):
    monkeypatch.setattr("sys.argv", ["mixlab-console-keys", *args])
    tool.main()
    return capsys.readouterr().out.strip()


def test_function_strings_go_only_into_the_tables_the_keymap_has(keymap, monkeypatch, capsys):
    tables = set(keymap.maps)
    run(monkeypatch, capsys, "--strings")
    # (a table made for Shift+Ctrl+Alt would hold no Shift, Ctrl or Alt:
    # released there, they would stay held)
    assert set(keymap.maps) == tables
    up = keymap.maps[1][103]
    assert up >> 8 == tool.KT_FN and keymap.strings[up & 0xff] == b"\x1b[1;2A"
    assert keymap.maps[1][104] == K(tool.KT_SPEC, 20)      # (kept)
    assert keymap.maps[8][105] == K(5, 1)


@pytest.mark.parametrize("mode", [["--strings"], []])
def test_restore_gives_back_the_keymap_as_it_was(keymap, monkeypatch, capsys, mode):
    maps, strings = copy.deepcopy(keymap.maps), dict(keymap.strings)
    assert run(monkeypatch, capsys, *mode) != "0 entries changed"
    assert keymap.maps != maps
    assert run(monkeypatch, capsys, *mode) == "0 entries changed"     # (done already)
    # (restoring takes no notice of the mode)
    run(monkeypatch, capsys, "--restore")
    assert keymap.maps == maps and keymap.strings == strings
    assert not Path(tool.STATE).exists()


def test_restore_after_both_modes_gives_back_the_keymap_as_it_was(keymap, monkeypatch, capsys):
    maps, strings = copy.deepcopy(keymap.maps), dict(keymap.strings)
    run(monkeypatch, capsys)
    run(monkeypatch, capsys, "--strings")
    run(monkeypatch, capsys, "--restore")
    assert keymap.maps == maps and keymap.strings == strings


def test_restore_leaves_a_binding_changed_since(keymap, monkeypatch, capsys):
    run(monkeypatch, capsys, "--strings")
    keymap.maps[1][103] = K(tool.KT_CUR, 3)       # (loadkeys, say)
    run(monkeypatch, capsys, "--restore")
    assert keymap.maps[1][103] == K(tool.KT_CUR, 3)


def test_restore_without_a_record_binds_the_legacy_keysyms_back(keymap, monkeypatch, capsys):
    maps = copy.deepcopy(keymap.maps)
    run(monkeypatch, capsys)
    run(monkeypatch, capsys, "--strings")
    Path(tool.STATE).unlink()                     # (a reboot, an earlier version)
    out = run(monkeypatch, capsys, "--restore")
    assert out.startswith("no record of what was changed")
    for code, fn, _ in tool.KEYS.values():
        assert keymap.maps[0][code] == K(tool.KT_FN, fn)
        assert keymap.maps[1][code] in (K(tool.KT_FN, fn), maps[1][code])
    assert not any(tool.ours(text) for text in keymap.strings.values())


def test_a_table_an_earlier_version_made_is_removed(keymap, monkeypatch, capsys):
    # (Shift+Ctrl+Alt, made for the strings: nothing else in it)
    f = 200
    keymap.strings[f] = tool.sequence("Up", 13)
    keymap.ioctl(0, tool.KDSKBENT, struct.pack("BBH", 13, 103, K(tool.KT_FN, f)))
    run(monkeypatch, capsys, "--strings")
    assert 13 not in keymap.maps
    keymap.ioctl(0, tool.KDSKBENT, struct.pack("BBH", 13, 103, K(tool.KT_FN, f)))
    Path(tool.STATE).unlink()
    run(monkeypatch, capsys, "--restore")
    assert 13 not in keymap.maps


@pytest.mark.parametrize("release, has", [
    ("7.1.0", True), ("7.2.11-200.fc44.x86_64", True), ("8.0", True), ("7.10-rc1", True),
    ("7.0-rc3", False), ("6.12.1-arch1", False), ("6.18", False), ("7", False), ("", False),
    ("rpi-7.1", False)])
def test_the_csi_key_type_is_used_only_on_a_kernel_known_to_have_it(release, has):
    assert tool.kernel_has_csi(release) == has


def test_a_kernel_refusing_says_why_and_what_was_done_can_be_restored(keymap, monkeypatch, capsys):
    import errno
    ioctl = keymap.ioctl

    def refusing(fd, request, arg):
        if request == tool.KDSKBENT and struct.unpack("BBH", bytes(arg))[2] >> 8 == tool.KT_CSI:
            raise OSError(errno.EINVAL, "Invalid argument")
        if request == tool.KDSKBSENT and arg[0] < 250 and tool.ours(bytes(arg[1:]).split(b"\0")[0]):
            raise OSError(errno.ENOSPC, "No space left on device")
        return ioctl(fd, request, arg)

    monkeypatch.setattr(tool, "fcntl", type("F", (), {"ioctl": staticmethod(refusing)}))
    monkeypatch.setattr(tool, "kernel_has_csi", lambda release=None: True)
    with pytest.raises(SystemExit, match="refused the CSI key type .*Linux 7.1"):
        run(monkeypatch, capsys)
    maps, strings = copy.deepcopy(keymap.maps), dict(keymap.strings)
    with pytest.raises(SystemExit, match="function key 249 .*no room left for strings"):
        run(monkeypatch, capsys, "--strings")
    assert keymap.maps != maps            # (some done before)
    run(monkeypatch, capsys, "--restore")
    assert keymap.maps == maps and keymap.strings == strings


@pytest.mark.parametrize("release, shift_up, missing", [
    ("6.12.1", K(tool.KT_CUR, 3), True),        # (the usual keymaps)
    ("6.12.1", HOLE, True),
    ("6.12.1", K(tool.KT_FN, 240), False),      # (bound to a string, by the tool)
    ("7.1.0", K(tool.KT_CUR, 3), False),        # (the kernel reports them)
])
def test_mixlab_sees_a_console_without_shifted_arrows(monkeypatch, release, shift_up, missing):
    import fcntl

    from mixlab import keyboard

    def ioctl(fd, request, arg):
        assert request == keyboard.KDGKBENT
        table, code, _ = struct.unpack("BBH", arg)
        assert (table, code) == (1, 103)
        return struct.pack("BBH", table, code, shift_up)
    monkeypatch.setattr(fcntl, "ioctl", ioctl)
    assert keyboard.arrows_lack_modifiers(fd=0, release=release) is missing


def test_a_terminal_window_is_not_such_a_console():
    import os

    from mixlab import keyboard
    master, slave = os.openpty()
    try:
        assert not keyboard.arrows_lack_modifiers(fd=slave, release="6.12.1")
    finally:
        os.close(master)
        os.close(slave)


def test_the_log_says_it_the_first_time_only(monkeypatch, tmp_path):
    from mixlab import interface
    said = []
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(interface.get_logger(), "warning", said.append)
    monkeypatch.setattr(interface, "arrows_lack_modifiers", lambda: False)
    interface.warn_about_console_keys()
    assert not said
    monkeypatch.setattr(interface, "arrows_lack_modifiers", lambda: True)
    interface.warn_about_console_keys()
    interface.warn_about_console_keys()
    assert len(said) == 1 and "mixlab-console-keys" in said[0]
