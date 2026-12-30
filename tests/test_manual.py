# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The manual's reference (docs/manual/12-reference.md) has every key and
command MixLab has, and no other"""

import ast
import re
from pathlib import Path

from mixlab.commands import CommandRegistry
from mixlab.hotkeys import GlobalHotkeyHandler
from mixlab.modes.help import format_key

ROOT = Path(__file__).resolve().parent.parent
REFERENCE = ROOT / "docs" / "manual" / "12-reference.md"

# The classes whose keys each section lists (a screen's own, those of what
# it is made of)
SCREENS = {
    "The top views": ["top.TopView"],
    "The tracks view": ["track.TracksView"],
    "A track's screen": ["effect.EffectListMode"],
    "An effect's parameters": ["effect.EffectParameterMode"],
    "The adjust screen": ["effect.ParamAdjustMode"],
    "The list of a track's pieces": ["piece_list.PieceListMode"],
    "The list of a bus's sources": ["source_list.SourceListMode"],
    "The markers view": ["marker.MarkersView"],
    "A marker's screen": ["marker.MarkerScreen"],
    "The scenes view": ["scene.ScenesView"],
    "A scene's screen": ["scene.SceneScreen"],
    "The default ramps": ["ramps.DefaultRampsScreen"],
    "The devices view": ["devices.DevicesView"],
    "A device's screen": ["devices.DeviceInfoMode"],
    "The export screen": ["export.ExportSettingsMode"],
    "The log": ["log_viewer.LogViewerMode"],
    "Placing a marker by ear": ["marker.MarkerTuneMode", "tuning.LoopTuning"],
    "Tuning a track's offset by ear": ["track.OffsetTuneMode", "tuning.LoopTuning"],
    "The linked parameters": ["linked.LinkedMode"],
    "Choosing a take": ["takes.TakesMode"],
    "Tuning a join by ear": ["join.JoinTuneMode", "tuning.LoopTuning"],
    "Tuning a join of the whole project by ear": ["join.ShowJoinTuneMode", "tuning.LoopTuning"],
}
MOVES = ['insert', 'delete', 'home', 'end', 'pageup', 'pagedown']


def sections() -> dict:
    """{heading: the keys and commands in the first column of its table}"""
    found, title = {}, None
    for line in REFERENCE.read_text(encoding="utf-8").splitlines():
        if line.startswith("#"):
            title = line.lstrip("#").strip()
            found[title] = set()
        elif line.startswith("| ") and title is not None:
            cell = line.split(" | ")[0].strip("| ").replace("`", "")
            if cell in ("Key", "Command", "Key or command"):
                continue
            for key in re.split(r" / | or ", cell):
                found[title].add(key.replace(" twice", "").strip())
    return found


def bound(name: str) -> set:
    """The keys a class of mixlab/modes binds itself, as the help shows
    them (from its source: no screen has to be opened)"""
    module, cls = name.split(".")
    tree = ast.parse((ROOT / "mixlab" / "modes" / f"{module}.py").read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == cls)
    keys = set()
    for call in ast.walk(node):
        if not (isinstance(call, ast.Call) and getattr(call.func, "id", "") == "KeyBinding"):
            continue
        if any(getattr(a, "value", None) == "Internal" for a in call.args):
            continue
        first = call.args[0]
        if isinstance(first, ast.Constant):
            keys.add(format_key(first.value))
        elif cls == "ParamAdjustMode":
            keys.add("0-9 . - +")               # (one binding for each)
        else:
            keys.update(map(format_key, MOVES))
    return keys - {None}


def test_the_reference_has_every_key_of_every_screen():
    listed, wrong = sections(), []
    for title, classes in SCREENS.items():
        real = set().union(*map(bound, classes))
        for key in sorted(real - listed.get(title, set())):
            wrong.append(f"{title}: {key} is missing")
        for key in sorted(listed.get(title, set()) - real):
            wrong.append(f"{title}: {key} does nothing there")
    assert not wrong, "\n".join(wrong)


def test_every_screen_with_keys_is_in_the_reference():
    known = {c for classes in SCREENS.values() for c in classes}
    known |= {"help.HelpMode", "marker.QuickKeyMode", "marker.MarkerKeyMode",
              "export.ExportMode"}             # (said where they are opened)
    missing = []
    for path in (ROOT / "mixlab" / "modes").glob("*.py"):
        for node in ast.parse(path.read_text(encoding="utf-8")).body:
            name = f"{path.stem}.{getattr(node, 'name', '')}"
            if isinstance(node, ast.ClassDef) and name not in known and bound(name):
                missing.append(name)
    assert not missing, missing


def test_the_reference_has_every_key_that_works_everywhere():
    real = {format_key(b.key) for b in GlobalHotkeyHandler(None).get_key_bindings()
            if b.category != "Internal"} | {"?", "Ctrl+L"}
    digits = {str(n) for n in range(10)}
    assert digits <= real
    assert sections()["Everywhere"] == real - digits | {"0 to 9"}


def test_the_reference_has_every_command():
    real = {f":{name}" for name in CommandRegistry(None).commands}
    assert sections()["Commands"] == real


def test_the_reference_has_every_key_of_the_list_of_places():
    """(a list, with the text field's keys: asked from the screen itself)"""
    from types import SimpleNamespace as Fake
    from mixlab.widgets.place import PlaceListener
    ctl = Fake(current_position=1.0, is_playing=False, is_reversing=False, repeating=None, get_length=lambda: 9.0)
    screen = PlaceListener(Fake(controller=ctl, project=Fake(markers=[]), last_marker_jump=None,
                                last_marker_jump_time=0.0), "The start", None, None)
    real = {format_key(b.key) for b in screen.get_key_bindings()
            if b.category != "Internal" and (len(b.key) > 1 and b.key not in ("<printable>", "c-i")
                                             or b.key == " ")}
    assert sections()["Choosing a place by ear"] == real
