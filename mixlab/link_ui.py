# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Linking parameters from the keyboard: Shift+L, and a whole track (the
`:` list of the tracks view).  The groups themselves: links.py."""

import math

from . import links


def param_label(track, effect, param) -> str:
    """"Vocal Keys: Pan right-%" (an effect's instance when there are several)"""
    inst = track.instance_of(effect)
    inst = f" {inst + 1}" if inst is not None else ""
    return f"{track.name}: {effect.name}{inst} {param.name}"


def formula_text(me, other) -> str:
    """How a member's value follows from another's: "same", "offset -3"..."""
    a = other.a / me.a
    b = other.b - a * me.b
    return links.describe_formula(round(a, 9), round(b, 9))


def linked_line(project, param) -> str:
    """linked_text, short when there are many: "linked with 5 others\""""
    group = links.group_of(project, param)
    if group is None or len(group.members) == 2:
        return linked_text(project, param) or ""
    return f"linked with {len(group.members) - 1} others"


def linked_text(project, param):
    """"linked with Vocal Keys clean: Pan right-%" (and others), or None"""
    group = links.group_of(project, param)
    if group is None:
        return None
    me = group.member(param)
    parts = []
    for m in group.others(param):
        formula = formula_text(me, m)
        parts.append(param_label(m.track, m.effect, m.param)
                     + ("" if formula == "same" else f" ({formula})"))
    return "linked with " + ", ".join(parts)


def _value_text(effect, param, value) -> str:
    from .effects import format_value
    return format_value(effect.effect_id, param.name, value, effect)


def _differs(project, here, there, a, b) -> bool:
    """Whether linking would change `there`: its values are not here's
    through the formula"""
    return not links.derived(project, links.LinkMember(*here), links.LinkMember(*there, a=a, b=b))


def _loses(project, param) -> str:
    """What a parameter (and its group) would lose: "3 automations, 1
    stretch or scene value" """
    group = links.group_of(project, param)
    members = [m.param for m in group.members] if group else [param]
    autos = sum(links.counts(project, p)[0] for p in members)
    layers = sum(links.counts(project, p)[1] for p in members)
    what = [f"{autos} automation{'s' if autos != 1 else ''}"] if autos else []
    if layers:
        what.append(f"{layers} stretch or scene value{'s' if layers != 1 else ''}")
    lost = ", ".join(what) if what else "its value"
    return lost + (f", for its {len(members)} linked parameters" if group else "")


def _refresh(ui, group):
    for m in group.members:
        ui.param_service.refresh(m.track, m.effect, m.param)


def _choose(ui, title, rows, on_chosen, on_cancel_text):
    from .widgets.selector import GenericSelector

    # (the selector deals in strings: the rows' values by their index)
    keyed = [(label, f"\x00{i}") for i, (label, _) in enumerate(rows)]

    def items(text):
        words = text.lower().split()
        return [r for r in keyed if all(w in r[0].lower() for w in words)]

    def chosen(key):
        ui.mode_manager.pop_mode()
        on_chosen(rows[int(key[1:])][1])

    def cancel():
        ui.mode_manager.pop_mode()
        ui.status_message = on_cancel_text

    ui.mode_manager.push_mode(GenericSelector(interface=ui, title=title, get_items=items,
                                              on_select=chosen, on_cancel=cancel,
                                              prompt="Selection filter: "))


def _ask_whose(ui, here_name, there_name, here_loses, there_loses, then):
    """Both sides have their own values: which are kept"""
    rows = [(f"Keep {here_name}'s values ({there_name} loses {there_loses})", "here"),
            (f"Keep {there_name}'s values ({here_name} loses {here_loses})", "there")]
    _choose(ui, "Their values differ: which to keep?", rows,
            lambda v: then(v == "here"), "Not linked")


def link_current(ui) -> bool:
    """Shift+L: link the current parameter with another; linked already,
    the screen of what it is linked with (modes/linked.py)"""
    from .automation_ui import current_param
    from .modes.linked import LinkedMode
    from .modes.effect import ParamAdjustMode
    here = current_param(ui)
    if not here:
        return True
    mode = ui.mode_manager.current_mode
    if isinstance(mode, ParamAdjustMode):
        # (the value adjusted is kept: put back by ESC after this, it would
        # leave what was linked or unlinked meanwhile behind)
        if not mode._take_typed():
            return True
        mode._leave(keep=True)
    if links.group_of(ui.project, here[2]) is not None \
            and not isinstance(ui.mode_manager.current_mode, LinkedMode):
        ui.mode_manager.push_mode(LinkedMode(ui, here[2]))
        return True
    return choose_link(ui, here)


def choose_link(ui, here) -> bool:
    """What to link a parameter (track, effect, param) with, from a list"""
    project = ui.project
    track, effect, param = here
    name = param_label(*here)
    group = links.group_of(project, param)
    same, rest = [], []
    for t in project.all_tracks():
        for e in t.effects:
            for p in e.parameters:
                if p is param or (group is not None and group.member(p)) \
                        or links.automatable(e, p) != links.automatable(effect, param):
                    continue
                other = links.group_of(project, p)
                label = f"{param_label(t, e, p)} = {_value_text(e, p, p._base_value)}"
                if other is not None:
                    label += " (linked to others)"
                row = (label, (t, e, p))
                (same if (e.effect_id, p.name) == (effect.effect_id, param.name) else rest).append(row)
    rows = same + rest

    def chosen(there):
        if group is not None and links.group_of(project, there[2]) is not None:
            ui.notice(f"{name} is {linked_text(project, param)}; {param_label(*there)} is "
                      f"{linked_text(project, there[2])}. Unlink one first")
            return
        ask_formula(ui, here, there)

    _choose(ui, f"Link {name} with", rows, chosen, "Not linked")
    return True


def relate(ui, here, there):
    """How there follows here, both in a group, chosen again"""
    def then(ui, here, there, a, b):
        group = links.group_of(ui.project, here[2])
        if group is None or group.member(there[2]) is None:
            ui.notice("They are linked no more")
            return
        links.relate(ui.project, here[2], there[2], a, b)
        _refresh(ui, links.group_of(ui.project, here[2]))
        ui.controller.apply_moves()
        how = formula_text(group.member(here[2]), group.member(there[2]))
        ui.status_message = (f"{param_label(*there)}: {'same value' if how == 'same' else how} "
                             f"(from {param_label(*here)})")
    ask_formula(ui, here, there, then, "Unchanged")


def ask_formula(ui, here, there, then=None, cancelled="Not linked"):
    """How the other's value follows from this one's, then link (or
    then(ui, here, there, a, b))"""
    from .links import param_range
    then = then or finish
    rows = [("Same value", (1.0, 0.0))]
    lo, hi = param_range(*there[1:])
    hlo, hhi = param_range(*here[1:])
    if None not in (lo, hi) and (lo, hi) == (hlo, hhi):
        rows.append((f"Mirrored ({lo:g} here is {hi:g} there: pans left and right)",
                     (-1.0, lo + hi)))
    rows += [("Offset: the other is this one plus a number...", "offset"),
             ("Custom: the other is a × this one + b...", "custom")]

    def number_or_none(text):
        try:
            number = float(text.strip().rstrip(",").replace(",", "."))
        except ValueError:
            return None
        return number if math.isfinite(number) else None

    def chosen(value):
        if value == "offset":
            ui.prompt_text(f"Offset of {param_label(*there)} from {param_label(*here)}",
                           lambda t: then(ui, here, there, 1.0, number_or_none(t)),
                           prompt="Offset: ",
                           validate=lambda t: None if number_or_none(t) is not None else "A number")
        elif value == "custom":
            def parse(text):
                # ("1.5 3", "1,5 3", "1.5, 3")
                numbers = [number_or_none(part) for part in text.split()]
                if not 1 <= len(numbers) <= 2 or None in numbers or numbers[0] == 0:
                    return None
                return numbers[0], numbers[1] if len(numbers) > 1 else 0.0
            ui.prompt_text(f"{param_label(*there)} = a × {param_label(*here)} + b: a and b",
                           lambda t: then(ui, here, there, *parse(t)), prompt="a b: ",
                           validate=lambda t: None if parse(t) else "Two numbers, a not 0 (1 3: plus 3)")
        else:
            then(ui, here, there, *value)

    _choose(ui, f"{param_label(*there)} from {param_label(*here)}", rows, chosen, cancelled)


def finish(ui, here, there, a, b):
    """Link, asking whose values to keep when they differ"""
    project = ui.project
    hn, tn = param_label(*here), param_label(*there)

    def do(keep_here):
        try:
            group = links.link(project, here, there, a, b, keep_here)
        except ValueError as e:
            ui.notice(str(e))
            return
        _refresh(ui, group)
        ui.controller.apply_moves()
        ui.status_message = f"{hn} {linked_text(project, here[2])}"

    if _differs(project, here, there, a, b):
        _ask_whose(ui, hn, tn, _loses(project, here[2]), _loses(project, there[2]), do)
    else:
        do(True)


def link_track(ui, track) -> bool:
    """The `:` action: link every parameter this track has in common with
    another (their effects of the same kind, in order; not the
    amplitude)"""
    project = ui.project
    if track is None:
        return True
    rows = [(t.name, t) for t in project.all_tracks() if t is not track]

    def chosen(other):
        pairs, unmatched = links.pairs(track, other)
        todo, skipped = [], []
        for here, there in pairs:
            gh, gt = links.group_of(project, here[2]), links.group_of(project, there[2])
            if gh is not None and gh is gt:
                continue
            if gh is not None and gt is not None:
                skipped.append(param_label(*here))
                continue
            todo.append((here, there))
        if not todo:
            ui.notice(f"Nothing to link with {other.name}"
                      + (f" ({len(skipped)} linked to others already)" if skipped else ""))
            return
        differ = [p for p in todo if _differs(project, *p, 1.0, 0.0)]

        def do(keep_here):
            for here, there in todo:
                _refresh(ui, links.link(project, here, there, 1.0, 0.0, keep_here))
            ui.controller.apply_moves()
            text = f"{track.name} linked with {other.name}: {len(todo)} parameters"
            if skipped:
                text += f"; not linked (linked to others already): {', '.join(skipped)}"
            if unmatched:
                text += f"; effects {other.name} lacks: {', '.join(e.name for e in unmatched)}"
            ui.status_message = text

        if differ:
            _ask_whose(ui, track.name, other.name,
                       f"its values for {len(differ)} parameters",
                       f"its values for {len(differ)} parameters", do)
        else:
            do(True)

    _choose(ui, f"Link the parameters of {track.name} with", rows, chosen, "Not linked")
    return True
