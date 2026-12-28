# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The scenes: a top view listing them, and a scene's screen (its ramps
and values)"""

from typing import List

from .base import Mode, KeyBinding
from .top import TopView
from ..screen import Page


def ramp_text(scene, which) -> str:
    ramp = getattr(scene, which)
    side = ramp.side or "default side"
    duration = f"{ramp.duration:g}s" if ramp.duration is not None else "default duration"
    label = "Entry ramp" if which == 'entry' else "Exit ramp"
    return f"{label:<10}  {side}, {duration}"


def describe_scene(project, scene) -> str:
    uses = project.scene_uses(scene)
    where = ", ".join(f"M{u.start.number}" for u in uses[:8]) + (", ..." if len(uses) > 8 else "")
    return (f"Scene {scene.name}: {len(scene.values)} value(s), used {len(uses)} time(s)"
            + (f" (at {where})" if uses else ""))


class ScenesView(TopView):
    """The scenes view: the scenes, their values and uses

    Key bindings:
    - Up/Down: select a scene
    - Enter: the scene's screen (its ramps and values)
    - a: add a scene (empty: give it values with Shift+E at one of its uses)
    - Rename: the : list
    - d d: delete (a scene in use: its uses keep their values, as plain
      stretches)
    """

    def __init__(self, interface):
        super().__init__(interface)
        self.name = "Scenes"
        self.selected_idx = 0

    def view_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous scene", "Scenes"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next scene", "Scenes"),
            KeyBinding('enter', lambda k: self._open(), "The scene's screen: its ramps and values", "Scenes"),
            KeyBinding('a', lambda k: self._new(), "Add a scene (empty)", "Scenes"),
            KeyBinding('@rename', lambda k: self._rename(), "Rename the scene", "Scenes"),
            KeyBinding('d', lambda k: self._delete(),
                       "Delete the scene (its uses keep its values; press twice)", "Scenes"),
        ]

    def _scenes(self):
        return self.interface.project.scenes if self.interface.project else []

    def _selected(self):
        scenes = self._scenes()
        if not scenes:
            self.interface.notice("No scenes: a adds one, Shift+S applies one from the current marker")
            return None
        self.selected_idx = max(0, min(self.selected_idx, len(scenes) - 1))
        return scenes[self.selected_idx]

    def _say(self, text):
        self.interface.status_message = text

    def _navigate(self, delta: int) -> bool:
        scenes = self._scenes()
        if not scenes:
            return self._selected() is None
        self._selected()
        if not 0 <= self.selected_idx + delta < len(scenes):
            self.interface.notice("Already at top" if delta < 0 else "Already at bottom")
            return True
        self.selected_idx += delta
        self._say(describe_scene(self.interface.project, scenes[self.selected_idx]))
        return True

    def _open(self) -> bool:
        scene = self._selected()
        if scene:
            self.interface.mode_manager.push_mode(SceneScreen(self.interface, scene))
        return True

    def _new(self) -> bool:
        from ..layers import Scene
        project = self.interface.ensure_project()

        def named(name):
            name = name.strip()
            if project.scene_named(name):
                self.interface.notice(f"There is a scene {name} already")
                return
            project.scenes.append(Scene(name))
            project.dirty = True
            self.selected_idx = len(project.scenes) - 1
            self._say(f"Scene {name} made: Shift+S applies it from the current marker")

        self.interface.prompt_text("Name of the new scene", named, prompt="Name: ",
                                   validate=lambda t: None if t.strip() else "A name, please")
        return True

    def _rename(self) -> bool:
        scene = self._selected()
        if scene:
            rename_scene(self.interface, scene)
        return True

    def _delete(self) -> bool:
        scene = self._selected()
        if not scene:
            return True
        project = self.interface.project
        uses = project.scene_uses(scene)
        extra = (f": its {len(uses)} use(s) keep its values, as plain stretches" if uses else "")
        if not self.confirm(('delete', scene), f"Delete the scene {scene.name}{extra}? Press d again to confirm"):
            return True
        dissolve_scene(project, scene)
        self._selected() if project.scenes else None
        self._say(f"Deleted the scene {scene.name}" + (f" ({len(uses)} use(s) kept as stretches)" if uses else ""))
        return True

    def view(self):
        project = self.interface.project
        scenes = self._scenes()
        page = Page()
        page.line(f"Scenes ({len(scenes)})", style='class:bold')
        page.line(f"  {'Name':<24} {'Values':>6} {'Uses':>5}  Where")
        page.head()
        if not scenes:
            page.line("  No scenes: a adds one; Shift+S applies one (or a new one) from the current marker")
        self.selected_idx = max(0, min(self.selected_idx, len(scenes) - 1)) if scenes else 0
        for i, scene in enumerate(scenes):
            uses = project.scene_uses(scene)
            where = " ".join(f"M{u.start.number}" for u in uses)
            selected = i == self.selected_idx
            page.line(f"{'>' if selected else ' '} {scene.name[:24]:<24} {len(scene.values):>6} "
                      f"{len(uses):>5}  {where}",
                      style='class:selected' if selected else '', at=selected)
        page.foot()
        page.blank()
        page.line("Enter the scene, a add, d d delete, Left/Right other views")
        # (its uses all listed: a long row goes on below)
        return page.view(wrap=True, cursor=(1, 0))

    def on_enter(self):
        self.interface.status_message = "Scenes - Up/Down select, Enter its values, a add, Left/Right other views"


def dissolve_scene(project, scene):
    """Delete a scene; its uses become plain stretches with its values
    (their own overrides kept)"""
    for use in project.scene_uses(scene):
        for v in scene.values:
            if use.own_value(v.parameter) is None:
                use.set_value(v.track, v.effect, v.parameter, v.value)
        if use.entry.side is None:
            use.entry.side = scene.entry.side
        if use.entry.duration is None:
            use.entry.duration = scene.entry.duration
        if use.exit.side is None:
            use.exit.side = scene.exit.side
        if use.exit.duration is None:
            use.exit.duration = scene.exit.duration
        use.scene = None
    if scene in project.scenes:
        project.scenes.remove(scene)
    project.dirty = True


def rename_scene(interface, scene):
    """Ask for a scene's new name (unique among the scenes)"""
    project = interface.project

    def named(name):
        name = name.strip()
        if name != scene.name and project.scene_named(name):
            interface.notice(f"There is a scene {name} already")
            return
        scene.name = name
        project.dirty = True
        interface.status_message = f"Scene renamed {name}"

    interface.prompt_text(f"New name for the scene {scene.name}", named, initial=scene.name,
                          prompt="Name: ", validate=lambda t: None if t.strip() else "A name, please")


class SceneScreen(Mode):
    """A scene: its ramps and its values

    Key bindings:
    - Up/Down: select a line
    - on the name: Enter renames the scene
    - on a ramp: i inner, o outer (again: the default side), Enter
      duration (empty: the default)
    - on a value: Enter adjusts or types it (heard at the current
      position when within one of the scene's uses), d d removes it
    - Left/ESC: back to the scenes
    """

    def __init__(self, interface, scene):
        super().__init__(interface)
        self.name = "Scene"
        self.scene = scene
        self.selected_idx = 0

    def gone(self):
        project = self.interface.project
        if project is None or self.scene not in project.scenes:
            return f"The {self.scene.name} scene is gone"
        return None

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous line", "Navigation"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next line", "Navigation"),
            KeyBinding('enter', lambda k: self._enter(),
                       "Rename; adjust or type the value; the ramp's duration", "Actions"),
            KeyBinding('@rename', lambda k: rename_scene(self.interface, self.scene),
                       "Rename the scene", "Actions"),
            KeyBinding('i', lambda k: self._side("inner"), "The ramp inside the scene's stretches (again: the default side)", "Ramps"),
            KeyBinding('o', lambda k: self._side("outer"), "The ramp outside the scene's stretches (again: the default side)", "Ramps"),
            KeyBinding('d', lambda k: self._delete(), "Remove the value from the scene (press twice)", "Actions"),
            KeyBinding('left', lambda k: self._exit(), "Back to the scenes", "Navigation"),
            KeyBinding('escape', lambda k: self._exit(), "Back to the scenes", "Navigation"),
        ]

    # -- rows -------------------------------------------------------------

    def _values(self):
        tracks = self.interface.project.all_tracks()

        def order(v):
            t = tracks.index(v.track) if v.track in tracks else len(tracks)
            e = v.track.effects.index(v.effect) if v.effect in v.track.effects else 0
            return (t, e, v.effect.parameters.index(v.parameter) if v.parameter in v.effect.parameters else 0)
        return sorted(self.scene.values, key=order)

    def _rows(self):
        return [("name",), ("entry",), ("exit",)] + [("value", v) for v in self._values()]

    def _clamp(self) -> int:
        self.selected_idx = max(0, min(self.selected_idx, len(self._rows()) - 1))
        return self.selected_idx

    def _row(self):
        return self._rows()[self._clamp()]

    def _format(self, v) -> str:
        from ..effects import format_value
        return format_value(v.effect.effect_id, v.parameter.name, v.value, v.effect)

    def _describe(self, row) -> str:
        if row[0] == "name":
            return f"Scene {self.scene.name} (Enter to rename)"
        if row[0] in ("entry", "exit"):
            return ramp_text(self.scene, row[0])
        v = row[1]
        return f"{v.track.name}: {v.effect.name} {v.parameter.name} = {self._format(v)}"

    def _say(self, text):
        self.interface.status_message = text

    def _target(self, v):
        from ..services import Target
        service = self.interface.param_service
        return Target(service, v.track, v.effect, v.parameter, "scene", self.scene,
                      time=service._current_time())

    def _refresh(self):
        self.interface.project.dirty = True
        uses = self.interface.project.scene_uses(self.scene)
        self.interface.param_service.refresh_automations(self.interface.project.stretch_values(uses))

    # -- actions ----------------------------------------------------------

    def _navigate(self, delta: int) -> bool:
        if not 0 <= self._clamp() + delta < len(self._rows()):
            self.interface.notice("Already at top" if delta < 0 else "Already at bottom")
            return True
        self.selected_idx += delta
        self._say(self._describe(self._row()))
        return True

    def _enter(self) -> bool:
        row = self._row()
        if row[0] == "name":
            rename_scene(self.interface, self.scene)
            return True
        if row[0] != "value":
            return self._duration()
        from .effect import ParamAdjustMode
        v = row[1]
        self.interface.mode_manager.push_mode(
            ParamAdjustMode(self.interface, v.track, v.effect, v.parameter, automation=self._target(v)))
        return True

    def _side(self, side) -> bool:
        from ..layers import Ramp
        row = self._row()
        if row[0] not in ("entry", "exit"):
            self.interface.status_message = "Select the entry or exit ramp first"
            return True
        ramp = getattr(self.scene, row[0])
        # (the side it has already: the default again)
        setattr(self.scene, row[0], Ramp(None if ramp.side == side else side, ramp.duration))
        self._refresh()
        self._say(self._describe(row))
        return True

    def _duration(self) -> bool:
        from ..layers import Ramp
        row = self._row()
        if row[0] not in ("entry", "exit"):
            self.interface.status_message = "Select the entry or exit ramp first"
            return True
        which = row[0]
        ramp = getattr(self.scene, which)

        def validate(text):
            if not text.strip():
                return None
            try:
                return None if float(text) >= 0 else "Zero or more"
            except ValueError:
                return "Not a number"

        def submit(text):
            setattr(self.scene, which, Ramp(ramp.side, float(text) if text.strip() else None))
            self._refresh()
            self._say(self._describe((which,)))

        self.interface.prompt_text(
            f"{which.capitalize()} ramp of the scene {self.scene.name} in seconds (empty: the default)",
            submit, initial="" if ramp.duration is None else f"{ramp.duration:g}", prompt="Ramp: ",
            validate=validate, value=True)
        return True

    def _delete(self) -> bool:
        row = self._row()
        if row[0] != "value":
            self.interface.status_message = "Select a value first"
            return True
        v = row[1]
        if not self.confirm(('delete', v), f"Remove {self._describe(row)} from the scene? Press d again"):
            return True
        self.scene.remove_value(v.parameter)
        self.interface.project.dirty = True
        self.interface.param_service.refresh(v.track, v.effect, v.parameter)
        self._say(f"Removed {v.parameter.name} of {v.track.name} from the scene")
        return True

    def _exit(self) -> bool:
        self.interface.mode_manager.pop_mode()
        return True

    # -- display ----------------------------------------------------------

    def view(self):
        rows = self._rows()
        selected = self._clamp()
        page = Page()

        def line(i, text):
            mine = i == selected
            page.line(f"{'>' if mine else ' '} {text}", style='class:selected' if mine else '',
                      at=mine)

        line(0, f"Scene: {self.scene.name}")
        line(1, ramp_text(self.scene, "entry"))
        line(2, ramp_text(self.scene, "exit"))
        page.blank()
        page.line(f"  {'Track':<20} {'Effect':<22} {'Parameter':<16} {'Value':>12}",
                  style='class:header')
        if len(rows) == 3:
            page.line("  No values yet: at one of its uses, Shift+E until edits go to the scene, "
                      "then adjust")
        for i, (_, v) in enumerate(rows[3:], 3):
            line(i, f"{v.track.name[:20]:<20} {v.effect.name[:22]:<22} {v.parameter.name[:16]:<16} "
                    f"{self._format(v)[:12]:>12}")
        page.foot()
        page.blank()
        page.line("name: Enter rename; ramp: Enter its duration, i/o inner/outer (again: default); value: Enter adjust or type, "
                  "d d remove; Left back")
        return page.view()

    def on_enter(self):
        if self.scene not in self.interface.project.scenes:
            self.interface.mode_manager.pop_mode()
            return
        self.interface.status_message = describe_scene(self.interface.project, self.scene)
