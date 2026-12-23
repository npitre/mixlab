# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Automation from the keyboard: the parameter selected (or the volume or
pan last changed) made an automation at the current marker (Shift+A), a
stretch until a marker (Shift+U), a scene applied (Shift+S) or made from
a marker, where edits go (Shift+E), a value removed (Shift+X).  The
layers themselves: layers.py, services.py."""

from typing import Optional

from .project import Marker


def current_param(ui):
    """(track, effect, param) that Shift+A / Shift+X act on, or None
    with the status set: the screen's own (a parameter being adjusted
    or selected), else the volume or pan of the current track, the
    one last changed with the global keys"""
    mode = ui.mode_manager.get_current_mode()
    target = getattr(mode, 'automation_target', None)
    if target is not None:
        selected = target()
        if selected is None:
            ui.notice("No parameter selected")
        return selected
    track = ui._get_current_track()
    if not track:
        ui.notice("No track selected")
        return None
    effect = track.pan_effect if ui.last_touched == 'pan' else track.volume_effect
    if effect is None or not effect.parameters:
        ui.notice("No volume or pan on this track")
        return None
    return track, effect, effect.parameters[0]


def _last_marker(ui) -> Optional[Marker]:
    """The current marker, or None with the status set"""
    if not ui.project:
        ui.notice("No project loaded")
        return None
    marker = ui.current_marker()
    if not marker:
        ui.notice("No marker reached yet")
    return marker


def describe_param(track, effect, param) -> str:
    inst = track.instance_of(effect)
    inst_str = f"[{inst}]" if inst is not None else ""
    return f"{track.name}.{effect.name}{inst_str}.{param.name}"


# -- what a change goes to, and making it an automation ---------------

def note_change(ui, track, effect, param):
    """About to change a parameter by hand: remember it as it was, so
    that making the value an automation or a stretch (Shift+A,
    Shift+U) puts back what the change touched on the way (the base
    value, a stretch's...)"""
    from .modes.effect import ParameterSnapshot
    key = _pending_key(ui, track, effect, param)
    held = ui.pending.get(param)
    if held is None or held[1:] != key:
        ui.pending[param] = (ParameterSnapshot(param, ui.project),) + key


def _pending_key(ui, track, effect, param):
    target = ui.param_service.context(track, effect, param).target
    return target.key, ui.current_marker()


def take_pending(ui, track, effect, param):
    """Put back what the changes made since note_change touched (when
    still at the same place)"""
    held = ui.pending.pop(param, None)
    if held is None or held[1:] != _pending_key(ui, track, effect, param):
        return
    snapshot = held[0]
    if snapshot.changed():
        snapshot.restore()
        ui.param_service.refresh(track, effect, param)


def _automatable(ui):
    """(marker, (track, effect, param)) for the automation keys, or None
    with the status set"""
    marker = _last_marker(ui)
    selected = current_param(ui) if marker else None
    if not selected:
        return None
    if selected[1].effect_id == 'limiter':
        ui.notice("The limiter's settings can't be automated")
        return None
    from .fades import is_fade
    if is_fade(selected[1].effect_id):
        # (the engine plays the curve they make, from their own values)
        ui.notice("A fade's settings can't be automated (an Amplitude's can)")
        return None
    return marker, selected


def automate(ui) -> bool:
    """Shift+A: from the current marker on, the selected parameter
    takes the value it has (a point automation; that marker's own is
    updated if there is one).  What the change touched on the way is
    put back."""
    from .project import Automation
    found = _automatable(ui)
    if not found:
        return True
    marker, (track, effect, param) = found
    value = ui.param_service.context(track, effect, param).value
    take_pending(ui, track, effect, param)
    existing = next((a for a in param.automations if a.marker is marker), None)
    if existing:
        existing.value = value
    else:
        auto = Automation(marker, track, effect, param, value)
        marker.automations.append(auto)
        param.automations.append(auto)
        param.automations.sort(key=lambda a: a.marker.time)
    ui.param_service.refresh(track, effect, param)

    ui.status_message = (f"Automated {describe_param(track, effect, param)}={value:.2f} "
                           f"from marker {marker.number} ({marker.name})")
    return True


def ask_end_marker(ui, start, what: str, done):
    """Ask until which marker a stretch from a marker goes (Enter: the
    next one; a number; "end"); done(end marker or None for the end)"""
    following = [m for m in ui.project.markers if m.time > start.time]
    initial = str(following[0].number) if following else "end"

    def parse(text):
        text = text.strip().lower()
        if text in ("end", "e"):
            return None, None
        try:
            marker = ui.project.get_marker(int(text.lstrip("m")))
        except ValueError:
            return None, "A marker number, or end"
        if marker is None:
            return None, f"No marker {text}"
        if marker.time <= start.time:
            return None, f"Marker {marker.number} is not after marker {start.number}"
        return marker, None

    ui.prompt_text(f"{what} from marker {start.number} until marker (number, or end)",
                     lambda text: done(parse(text)[0]), initial=initial, prompt="Until: ",
                     validate=lambda text: parse(text)[1], value=True)


def stretch(ui) -> bool:
    """Shift+U: the selected parameter takes the value it has from the
    current marker until a marker (a stretch; afterwards, what it
    would be without it).  What the change touched on the way is put
    back."""
    from .layers import Stretch
    from .services import stretch_span
    found = _automatable(ui)
    if not found:
        return True
    marker, (track, effect, param) = found
    value = ui.param_service.context(track, effect, param).value
    name = describe_param(track, effect, param)

    def done(end):
        take_pending(ui, track, effect, param)
        stretch = next((s for s in ui.project.stretches
                        if s.start is marker and s.end is end), None)
        if stretch is None:
            stretch = ui.project.add_stretch(Stretch(marker, end))
        stretch.set_value(track, effect, param, value)
        ui.param_service.refresh(track, effect, param)
        ui.status_message = f"{name}={value:.2f} for {stretch_span(stretch)}"

    ask_end_marker(ui, marker, f"{name}={value:.2f}", done)
    return True


def apply_scene(ui) -> bool:
    """Shift+S: apply a scene from the current marker until a marker
    (or make a new, empty one)"""
    from .layers import Scene, Stretch
    from .services import stretch_span
    from .widgets.selector import GenericSelector
    marker = _last_marker(ui)
    if not marker:
        return True
    project = ui.project

    def apply(scene):
        def done(end):
            stretch = project.add_stretch(Stretch(marker, end, scene))
            ui.param_service.refresh_automations(stretch.all_values())
            ui.status_message = (f"{scene.name} for {stretch_span(stretch)}"
                                   + ("" if scene.values else
                                      " (no values yet: Shift+E to the scene, then adjust)"))
        ask_end_marker(ui, marker, f"{scene.name}", done)

    def new_scene():
        def named(name):
            if project.scene_named(name):
                ui.notice(f"There is a scene {name} already")
                return
            scene = Scene(name)
            project.scenes.append(scene)
            project.dirty = True
            apply(scene)
        ui.prompt_text("Name of the new scene", named, prompt="Name: ",
                         validate=lambda t: None if t.strip() else "A name, please")

    def items(text):
        rows = [(f"{sc.name} ({len(sc.values)} values, used {len(project.scene_uses(sc))} times)",
                 str(i)) for i, sc in enumerate(project.scenes)]
        rows.append(("New scene...", "new"))
        words = text.lower().split()
        return [r for r in rows if all(w in r[0].lower() for w in words)]

    def chosen(value):
        ui.mode_manager.pop_mode()
        if value == "new":
            new_scene()
        else:
            apply(project.scenes[int(value)])

    def cancel():
        ui.mode_manager.pop_mode()
        ui.status_message = "No scene applied"

    ui.mode_manager.push_mode(GenericSelector(
        interface=ui, title=f"Scene from marker {marker.number}", get_items=items,
        on_select=chosen, on_cancel=cancel, prompt="Filter: "))
    return True


def scene_from_marker(ui) -> bool:
    """A new scene of the current marker's point automations: they
    become its values, and the marker a use of it until a marker
    (asked)"""
    from .layers import Scene, Stretch
    from .services import stretch_span
    marker = _last_marker(ui)
    if not marker:
        return True
    autos = [a for a in marker.automations if a.enabled]
    if not autos:
        ui.notice(f"Marker {marker.number} has no automations to make a scene of")
        return True
    project = ui.project

    def named(name):
        name = name.strip()
        if project.scene_named(name):
            ui.notice(f"There is a scene {name} already")
            return

        def done(end):
            scene = Scene(name)
            for a in autos:
                scene.set_value(a.track, a.effect, a.parameter, a.value)
                a.remove()
            project.scenes.append(scene)
            stretch = project.add_stretch(Stretch(marker, end, scene))
            ui.param_service.refresh_automations(autos)
            ui.status_message = (f"Scene {name} ({len(scene.values)} values), used for "
                                   f"{stretch_span(stretch)}")

        ask_end_marker(ui, marker, f"Scene {name}", done)

    ui.prompt_text(f"Name of the scene made of marker {marker.number}'s {len(autos)} automation(s)",
                     named, prompt="Name: ", validate=lambda t: None if t.strip() else "A name, please")
    return True


def cycle_edit_target(ui) -> bool:
    """Shift+E: edits of the selected parameter go to the next place
    possible here (a stretch, its scene, the point automation, the base
    value); it holds while the position stays in the stretch (or
    between the same markers)"""
    if not ui.project:
        ui.notice("No project loaded")
        return True
    selected = current_param(ui)
    if not selected:
        return True
    track, effect, param = selected
    target = ui.param_service.next_target(track, effect, param)
    count = len(ui.param_service.targets(track, effect, param, target.time))
    ui.status_message = (f"{param.name} edits go to: {target.label()}"
                           + ("" if count > 1 else " (nothing else here)"))
    return True


def remove_value(ui) -> bool:
    """Shift+X: remove the edit target's value for the selected
    parameter (a point automation, a stretch's or a scene's value)"""
    from .services import stretch_span
    if not ui.project:
        ui.notice("No project loaded")
        return False
    selected = current_param(ui)
    if not selected:
        return False
    track, effect, param = selected
    target = ui.param_service.context(track, effect, param).target
    name = describe_param(track, effect, param)
    if target.kind == "base":
        ui.status_message = f"{param.name}: nothing automated here (the base value)"
        return False
    if target.kind == "point":
        auto = target.owner
        auto.remove()
        text = f"Removed the automation of {name} at marker {auto.marker.number}"
    elif target.kind == "scene":
        if target.owner.remove_value(param) is None:
            ui.status_message = f"The {target.owner.name} scene has no {param.name}"
            return False
        text = f"Removed {name} from the {target.owner.name} scene"
    else:
        stretch = target.owner
        if stretch.remove_value(param) is None:
            ui.status_message = (f"{param.name} is the {stretch.scene.name} scene's: "
                                   f"Shift+E to the scene to remove it there")
            return False
        text = f"Removed {name} from {target.label()}"
        if not stretch.values and stretch.scene is None:
            ui.project.remove_stretch(stretch)
            text = f"Removed the stretch {stretch_span(stretch)} ({name})"
    ui.project.dirty = True
    ui.param_service.choice = None
    ui.param_service.refresh(track, effect, param)
    ui.status_message = text
    return True
