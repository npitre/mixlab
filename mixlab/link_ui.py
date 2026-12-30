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


def _ask_whose(ui, here_name, there_name, here_loses, there_loses, then):
    """Both sides have their own values: which are kept"""
    from .widgets.selector import choose
    rows = [(f"Keep {here_name}'s values ({there_name} loses {there_loses})", "here"),
            (f"Keep {there_name}'s values ({here_name} loses {here_loses})", "there")]
    choose(ui, "Their values differ: which to keep?", rows,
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
    from .widgets.selector import choose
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

    choose(ui, f"Link {name} with", rows, chosen, "Not linked")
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
    from .widgets.selector import choose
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

    choose(ui, f"{param_label(*there)} from {param_label(*here)}", rows, chosen, cancelled)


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
    others, ticked in a list (their effects of the same kind, in order;
    not the amplitude).  A track all of whose parameters in common are
    linked is ticked already: unticked, they are unlinked.  One linked in
    part is not, and its row says so: its own links (Shift+L) are not
    lost, and ticking it links the rest."""
    from .widgets.selector import choose, choose_several
    from .pieces import is_pieced
    project = ui.project
    if track is None:
        return True

    def made_of(one):
        """The track a piece is one of (a piece is heard through it: its
        own parameters are those linked); not a folded bus"""
        bus = project.folded_into(one)
        return bus if is_pieced(bus) else None
    bus = made_of(track)
    rows, ticked, not_all = [], set(), set()
    for other in project.all_tracks():
        if other is bus or made_of(other) is track or (bus is None and made_of(other)):
            continue
        pairs, unmatched = links.pairs(track, other) if other is not track else ([], [])
        if not pairs:
            continue
        shared = sum(_linked_together(project, *pair) for pair in pairs)
        if shared == len(pairs):
            ticked.add(len(rows))
        elif other.is_mix:
            not_all.add(len(rows))      # (everything goes through it)
        part = f" ({shared} of {len(pairs)} parameters linked)" if 0 < shared < len(pairs) else ""
        rows.append((other.name + part, (other, pairs, unmatched)))
    if not rows:
        ui.notice(f"No other track has an effect in common with {track.name}")
        return True

    def chosen(now):
        # (deleted while the list was open, by remote control)
        tracks = project.all_tracks()
        if track not in tracks:
            ui.notice(f"{track.name} is gone")
            return
        gone = {i for i, (_, (other, _, _)) in enumerate(rows) if other not in tracks}
        if (now ^ ticked) and not (now ^ ticked) - gone:
            ui.notice(f"{', '.join(rows[i][1][0].name for i in sorted(gone))}: gone")
            return
        now = (now - gone) | (ticked & gone)
        out = [rows[i][1] for i in sorted(ticked - now)]
        new = [rows[i][1] for i in sorted(now - ticked)]
        plan, skipped = _plan_links(project, out, new)
        if not plan and not out:
            ui.notice(f"Nothing to link with {', '.join(o.name for o, _, _ in new)} "
                      f"({len(skipped)} linked to others already)")
            return
        differ = {}
        for other, here, there in plan:
            if _differs(project, here, there, 1.0, 0.0):
                differ[other] = differ.get(other, 0) + 1

        def do(keep):
            _link_tracks(ui, track, out, new, keep)

        joining = list(dict.fromkeys(other for other, _, _ in plan))
        if not differ:
            do(track)
        elif len(joining) == 1:
            loses = f"its values for {differ[joining[0]]} parameters"
            _ask_whose(ui, track.name, joining[0].name, loses, loses,
                       lambda here: do(track if here else joining[0]))
        else:
            choose(ui, "Their values differ: which to keep?",
                   [(f"Keep {t.name}'s values (the others take them)", t)
                    for t in [track] + joining], do, "Links unchanged")

    choose_several(ui, f"Link the parameters of {track.name} with", rows, ticked, chosen,
                   "Links unchanged", not_all)
    return True


def _linked_together(project, here, there) -> bool:
    group = links.group_of(project, here[2])
    return group is not None and group.member(there[2]) is not None


def _plan_links(project, out, new):
    """What linking a track with the new ones, once those out are taken
    out, will do: the pairs to link, (the other track, here, there) each,
    and those left as they are, `there` being linked to others already
    (two groups are never merged).  out, new: (track, pairs, unmatched)"""
    where = {m.param: k for k, g in enumerate(project.links) for m in g.members}
    for _, pairs, _ in out:
        for _, there in pairs:
            where.pop(there[2], None)
    # (a group of one is no more)
    left = list(where.values())
    where = {p: k for p, k in where.items() if left.count(k) > 1}
    plan, skipped = [], []
    for other, pairs, _ in new:
        for here, there in pairs:
            ours, theirs = where.get(here[2]), where.get(there[2])
            if ours is not None and ours == theirs:
                continue            # (linked already, or by one before)
            if ours is not None and theirs is not None:
                skipped.append(there)
                continue
            group = ours if ours is not None else theirs if theirs is not None else here[2]
            where[here[2]] = where[there[2]] = group
            plan.append((other, here, there))
    return plan, skipped


def _link_tracks(ui, track, out, new, keep):
    """What link_track was asked: the tracks out unlinked, the new ones
    linked, the values kept those of one of them, or the track's"""
    project = ui.project
    # (the one whose values are kept first: the others then take them)
    new = sorted(new, key=lambda row: row[0] is not keep)
    plan, skipped = _plan_links(project, out, new)
    for _, pairs, _ in out:
        for here, there in pairs:
            if _linked_together(project, here, there):
                links.unlink(project, there[2])
    # (all linked before any is refreshed: a fade's length changed moves
    # its time)
    groups = [links.link(project, here, there, 1.0, 0.0, other is not keep)
              for other, here, there in plan]
    for group in dict.fromkeys(groups):
        _refresh(ui, group)
    ui.controller.apply_moves()
    said, count = [], {}
    for other, _, _ in plan:
        count[other] = count.get(other, 0) + 1
    if count:
        said.append("linked with " + ", ".join(
            f"{other.name}: {n} parameter{'s' if n != 1 else ''}" for other, n in count.items()))
    if out:
        said.append("no longer linked with " + ", ".join(other.name for other, _, _ in out))
    if skipped:
        what = ", ".join(param_label(*there) for there in skipped) if len(skipped) < 5 \
            else f"{len(skipped)} parameters"
        said.append(f"not linked (linked to others already): {what}")
    lacking = {}
    for other, _, unmatched in new:
        if unmatched:
            lacking.setdefault(", ".join(e.name for e in unmatched), []).append(other.name)
    for effects, names in lacking.items():
        said.append(f"effects {', '.join(names)} lack{'s' if len(names) == 1 else ''}: {effects}")
    ui.status_message = f"{track.name} " + "; ".join(said)
