# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The parameters linked together (links.py), in a screen of their own"""

from typing import List, Optional

from .. import link_ui, links
from ..screen import Page
from .base import KeyBinding, Mode


class LinkedMode(Mode):
    """A group of linked parameters, a line each: where it is, its value
    here, and how it follows the one the screen was opened from.

    Key bindings:
    - Up/Down: select one
    - Enter: its track's screen, on its effect
    - v: adjust its value (the others follow)
    - t: how it follows the one the screen was opened from
    - a: link one more
    - d d: unlink it (it keeps its values)
    - Left/ESC: back
    """

    def __init__(self, interface, param):
        super().__init__(interface)
        self.name = "Linked parameters"
        # (by parameter, not by group: undo makes the groups again)
        self.came_from = interface._get_current_track()
        self.here = self.selected = param
        self.known = [m.param for m in links.group_of(interface.project, param).members]

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous parameter", "Linked"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next parameter", "Linked"),
            KeyBinding('enter', lambda k: self._open(), "Its track's screen, on its effect", "Linked"),
            KeyBinding('v', lambda k: self._adjust(), "Adjust its value: the others follow", "Linked"),
            KeyBinding('t', lambda k: self._relate(),
                       "How it follows the first one: same value, mirrored, offset...", "Linked"),
            KeyBinding('a', lambda k: self._add(), "Link one more parameter", "Linked"),
            KeyBinding('d', lambda k: self._unlink(), "Unlink it (press twice): it keeps its values",
                       "Linked"),
            KeyBinding('left', lambda k: self._exit(), "Back", "Navigation"),
            KeyBinding('escape', lambda k: self._exit(), "Back", "Navigation"),
        ]

    # -- the group ----------------------------------------------------------

    def _members(self) -> list:
        """The one the screen was opened from first, then the others;
        [] if they are linked no more"""
        project = self.interface.project
        if project is None:
            return []
        links.prune(project)
        # (unlinked itself, or gone: the group is that of the others)
        for param in [self.here, self.selected] + self.known:
            group = links.group_of(project, param)
            if group is not None:
                break
        else:
            return []
        self.known = [m.param for m in group.members]
        if group.member(self.here) is None:
            self.here = group.members[0].param
        return [group.member(self.here)] + group.others(self.here)

    def _member(self):
        """The one selected"""
        members = self._members()
        found = next((m for m in members if m.param is self.selected), None)
        if found is None and members:
            found = members[0]
            self.selected = found.param
        return found

    def gone(self) -> Optional[str]:
        return None if self._members() else "Linked no more"

    def automation_target(self):
        """What Shift+A, Shift+L... act on"""
        m = self._member()
        return (m.track, m.effect, m.param) if m is not None else None

    def _text(self, m) -> str:
        """"Backing vocal 2: Pan right-% = L20 (mirrored around 100)\""""
        value = self.interface.param_service.context(m.track, m.effect, m.param).value
        text = (f"{link_ui.param_label(m.track, m.effect, m.param)} = "
                f"{link_ui._value_text(m.effect, m.param, value)}")
        if m.param is self.here:
            return text
        me = next(x for x in self._members() if x.param is self.here)
        how = link_ui.formula_text(me, m)
        return f"{text} ({'same value' if how == 'same' else how})"

    # -- actions --------------------------------------------------------------

    def _navigate(self, delta: int) -> bool:
        members = self._members()
        row = members.index(self._member()) + delta
        if not 0 <= row < len(members):
            self.interface.notice("Already at top" if row < 0 else "Already at bottom")
            return True
        self.selected = members[row].param
        self._follow()
        self.interface.status_message = self._text(members[row])
        return True

    def _follow(self):
        """The track of the one selected is the current one (m, s, =)"""
        m = self._member()
        index = self.interface.index_of_track(m.track) if m is not None else None
        if index is not None:
            self.interface.current_track_idx = index

    def _open(self) -> bool:
        from .effect import EffectListMode
        m = self._member()
        screen = EffectListMode(self.interface, self.interface.index_of_track(m.track))
        screen.selected_effect_idx = m.track.effects.index(m.effect)
        screen.on_track = screen.on_output = False
        m.effect.current_param_idx = m.effect.parameters.index(m.param)
        self.interface.mode_manager.push_mode(screen)
        return True

    def _adjust(self) -> bool:
        from .effect import ParamAdjustMode
        self.interface.mode_manager.push_mode(ParamAdjustMode(self.interface, *self.automation_target()))
        return True

    def _relate(self) -> bool:
        members, m = self._members(), self._member()
        if m.param is self.here:
            if len(members) > 2:
                self.interface.notice("The others follow this one: select the one to change")
                return True
            m = members[1]          # (of two, either says it)
        me = members[0]
        link_ui.relate(self.interface, (me.track, me.effect, me.param), (m.track, m.effect, m.param))
        return True

    def _add(self) -> bool:
        return link_ui.choose_link(self.interface, self.automation_target())

    def _unlink(self) -> bool:
        m, ui = self._member(), self.interface
        name = link_ui.param_label(m.track, m.effect, m.param)
        if not self.confirm(('unlink', m.param), f"Press d again to unlink {name}"):
            return True
        members = self._members()
        row = members.index(m)
        links.unlink(ui.project, m.param)
        ui.controller.apply_moves()
        others = [x for x in members if x is not m]
        self.selected = others[min(row, len(others) - 1)].param
        if not self._members():
            ui.mode_manager.pop_mode()
            ui.status_message = f"{name} unlinked: each keeps its values"
        else:
            self._follow()
            ui.status_message = f"{name} unlinked: it keeps its values"
        return True

    def _exit(self) -> bool:
        self.interface.mode_manager.pop_mode()
        return True

    def on_exit(self):
        # (closed, not another screen over it: the track that was the
        # current one is again)
        if self not in self.interface.mode_manager.mode_stack and self.came_from is not None:
            index = self.interface.index_of_track(self.came_from)
            if index is not None:
                self.interface.current_track_idx = index

    # -- the screen -----------------------------------------------------------

    def on_enter(self):
        self._follow()
        self.interface.status_message = ("Linked: they move together - Enter goes there, v value, "
                                         "t how it follows, a link one more, d d unlink, Left back")

    def view(self):
        page = Page()
        members, selected = self._members(), self._member()
        page.line(f"Linked parameters ({len(members)})", style='class:header')
        page.blank()
        for m in members:
            at = m is selected
            page.line(f"{'> ' if at else '  '}{self._text(m)}",
                      style='class:selected' if at else '', at=at)
        return page.view(wrap=True)
