# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Effect modes: the effects of a track, the parameters of an effect,
adjusting a parameter"""

import math
from typing import TYPE_CHECKING, List

from .base import Mode, KeyBinding

if TYPE_CHECKING:
    from ..interface import MixLabInterface

from .. import automation_ui
from ..link_ui import linked_text
from ..effects import catalog_ready, effect_info, format_value, get_catalog, scan_catalog
from ..screen import Page


class EffectListMode(Mode):
    """A track's screen, the signal path top to bottom: the track's name
    and meter (fixed at the top), its details (TrackDetails: its name,
    file, offset, mute, solo...), its effects with their parameters,
    then where it goes (its Output line).  It opens on the selected
    effect; the details are above the effects.

    Key bindings:
    - Up/Down: a line: an effect, a detail above them, the Output below
    - Shift+Up/Down: move the effect in the chain
    - Enter: the effect's parameters; on a detail, change it (see
      TrackDetails); on the Output, where it goes
    - a: add an effect after the selected one (on the details: at the
      start of the chain)
    - d d: delete the effect
    - b: bypass on/off
    - f: tune the track's offset by ear
    - Left/ESC: back to the tracks
    - Rename: :rename (the effect; on the details, the track)

    The track's volume, the first effect, is pinned: it cannot be moved
    or deleted, and nothing goes before it.  Its pan cannot be deleted
    but moves like the others (a mono plugin before it, while the track is
    still mono).  On the mix track, volume, pan and the limiter end the
    chain, pinned there.
    """

    def __init__(self, interface: 'MixLabInterface', track_index: int):
        super().__init__(interface)
        from .track import TrackDetails
        self.name = "Track"
        self.track_index = track_index
        # (followed by object: an index goes stale when tracks change)
        self._shown_track = interface.track_by_index(track_index)
        # On its details, above the effects (which one: details.selected_idx)
        self.details = TrackDetails(interface, track_index)
        self.on_track = False
        # On its Output line, below them (Enter: where it goes)
        self.on_output = False

    def gone(self):
        index = self.interface.index_of_track(self._shown_track)
        if index is None:
            return "The track is gone"
        self.track_index = self.details.track_index = index
        track = self._shown_track
        if track.effects and track.current_effect_idx >= len(track.effects):
            track.current_effect_idx = len(track.effects) - 1
        return None

    @property
    def selected_effect_idx(self) -> int:
        """Selected effect (stored in the track so global keys see it)"""
        track = self._get_current_track()
        return track.current_effect_idx if track else 0

    @selected_effect_idx.setter
    def selected_effect_idx(self, value: int):
        track = self._get_current_track()
        if track:
            track.current_effect_idx = value

    def get_key_bindings(self) -> List[KeyBinding]:
        """Return key bindings for effect list mode"""
        from .top import marker_binding
        return [
            marker_binding(self.interface),
            # Navigation
            KeyBinding('up', lambda k: self._navigate_up(), "Previous line: an effect; above them, the track's details", "Navigation"),
            KeyBinding('down', lambda k: self._navigate_down(), "Next line: an effect; below them, where it goes", "Navigation"),

            KeyBinding('s-up', lambda k: self._shuffle_effect_up(), "Move the effect up in the chain", "Actions"),
            KeyBinding('s-down', lambda k: self._shuffle_effect_down(), "Move the effect down in the chain", "Actions"),
            KeyBinding('a', lambda k: self._add_effect(), "Add an effect after the selected one (on the track's details: at the start)", "Actions"),
            KeyBinding('d', lambda k: self._delete_effect(), "Delete the effect (press twice)", "Actions"),
            KeyBinding('b', lambda k: self._toggle_effect(), "Bypass on/off", "Actions"),
            KeyBinding('f', lambda k: self.details._tune_offset(), "Tune the track's offset by ear", "Actions"),
            # Pieces (pieces_ui.py): at the position heard
            KeyBinding('x', lambda k: self._pieces('split_here'),
                       "Cut the track in two at the position heard (it becomes pieces)", "Pieces"),
            KeyBinding('[', lambda k: self._pieces('trim_here', end=False),
                       "The piece heard starts at the position heard", "Pieces"),
            KeyBinding(']', lambda k: self._pieces('trim_here', end=True),
                       "The piece heard ends at the position heard", "Pieces"),
            KeyBinding('@splice-out', lambda k: self._pieces('splice_out'),
                       "Take out the passage from the marker reached to the next, what follows "
                       "played earlier", "Pieces"),
            KeyBinding('@comp', lambda k: self._pieces('comp_here'),
                       "Play the passage from the marker reached to the next from another take",
                       "Pieces"),
            KeyBinding('@comp-scene', lambda k: self._pieces('comp_scene'),
                       "Play every passage where a scene is used from another take",
                       "Pieces"),
            KeyBinding('@insert-take', lambda k: self._pieces('insert_here'),
                       "Play a take whole where you are, what follows later by its length",
                       "Pieces"),
            KeyBinding('@unpiece', lambda k: self._pieces('unpiece'),
                       "A track made of one piece made a plain track again", "Pieces"),
            KeyBinding('@link-fades', lambda k: self._pieces('link_fades'),
                       "Link the lengths of all the track's fades: one length for its joins",
                       "Pieces"),
            KeyBinding('@fit-join', lambda k: self._on_piece('fit_join'),
                       "The piece's sound slid to best continue the piece before it at their join",
                       "Pieces"),
            KeyBinding('@tune-join', lambda k: self._on_piece('tune_join'),
                       "Move the piece's join with the one before by ear, a loop across it",
                       "Pieces"),
            KeyBinding('@hear-join', lambda k: self._on_piece('hear_join'),
                       "Repeat the piece's join with the one before: a second each side",
                       "Pieces"),
            KeyBinding('@move-here', lambda k: self._on_piece('place_here', copy=False),
                       "The piece starts at the position heard", "Pieces"),
            KeyBinding('@copy-here', lambda k: self._on_piece('place_here', copy=True),
                       "A copy of the piece starts at the position heard", "Pieces"),
            KeyBinding('@rename', lambda k: self._rename_effect(), "Rename the effect (on the track's details: the track)", "Actions"),
            KeyBinding('@send', lambda k: self._send(),
                       "Send to a bus: a copy from here (after the selected effect), at its own "
                       "level", "Actions"),
            KeyBinding('@send-elsewhere', lambda k: self._send_elsewhere(),
                       "Change the send destination (another bus, or nowhere)", "Actions"),
            KeyBinding('enter', lambda k: self._open(), "The effect's parameters; on a detail of the track: change it; on its Output: where it goes", "Navigation"),
            KeyBinding('left', lambda k: self._exit_to_track_list(), "Back to the tracks", "Navigation"),
            KeyBinding('escape', lambda k: self._exit_to_track_list(), "Back to the tracks", "Navigation"),
        ]

    def _to_details(self, index: int):
        """Select the track's detail line index (-1: the last)"""
        self.on_track, self.on_output = True, False
        self.details.selected_idx = index % len(self.details.rows())
        self.interface.status_message = self.details.describe()

    def _navigate_up(self) -> bool:
        """Up: the previous effect; above the first, the track's details,
        a line at a time"""
        track = self._get_current_track()
        if not track:
            return True
        if self.on_output:
            self.on_output = False
            if track.effects:
                self.selected_effect_idx = len(track.effects) - 1
                self.interface.status_message = f"Selected: {track.effects[-1].name}"
            else:
                self._to_details(-1)
        elif self.on_track:
            if self.details.selected_idx == 0:
                self.interface.notice("Already at top")
            else:
                self._to_details(self.details.selected_idx - 1)
        elif not track.effects or self.selected_effect_idx == 0:
            self._to_details(-1)
        else:
            self.selected_effect_idx -= 1
            effect = track.effects[self.selected_effect_idx]
            self.interface.status_message = f"Selected: {effect.name}"
        return True

    def _output_line_status(self, track) -> str:
        from .track import output_text
        return f"Output: {output_text(self.interface, track)}: Enter chooses where it goes"

    def _navigate_down(self) -> bool:
        """Down: the next detail of the track, then the effects; after
        the last, the Output line"""
        track = self._get_current_track()
        if not track:
            return True
        if self.on_output:
            self.interface.notice("Already at bottom")
        elif self.on_track and self.details.selected_idx < len(self.details.rows()) - 1:
            self._to_details(self.details.selected_idx + 1)
        elif self.on_track and track.effects:
            self.on_track = False
            self.selected_effect_idx = 0
            self.interface.status_message = f"Selected: {track.effects[0].name}"
        elif not self.on_track and self.selected_effect_idx < len(track.effects) - 1:
            self.selected_effect_idx += 1
            effect = track.effects[self.selected_effect_idx]
            self.interface.status_message = f"Selected: {effect.name}"
        else:
            self.on_track = False
            self.on_output = True
            self.interface.status_message = self._output_line_status(track)
        return True

    def _not_on_track(self) -> bool:
        """True (and the status says so) when on the track's details or its
        Output line, where the effect keys have no effect to act on"""
        if self.on_track:
            self.interface.notice("That is a detail of the track: select an effect first "
                                  "(Down)")
            return True
        if self.on_output:
            self.interface.notice("That is where it goes: select an effect first (Up)")
            return True
        return False

    def _shuffle_effect_up(self) -> bool:
        """Move the selected effect up in the chain"""
        if self._not_on_track():
            return True
        track = self._get_current_track()
        if not track or not track.effects:
            self.interface.notice("No effects available")
            return True

        if self._pinned(track, self.selected_effect_idx):
            return self._refuse_pinned(track)
        if self.selected_effect_idx <= 0:
            self.interface.notice("Already at top")
            return True
        if self._pinned(track, self.selected_effect_idx - 1):
            self.interface.status_message = "The volume stays first"
            return True

        effect = track.effects[self.selected_effect_idx]

        self._move_effect(track, -1)
        self.interface.status_message = f"Moved {effect.name} up"

        return True

    def _shuffle_effect_down(self) -> bool:
        """Move the selected effect down in the chain"""
        if self._not_on_track():
            return True
        track = self._get_current_track()
        if not track or not track.effects:
            self.interface.notice("No effects available")
            return True

        if self._pinned(track, self.selected_effect_idx):
            return self._refuse_pinned(track)
        if self.selected_effect_idx >= len(track.effects) - 1:
            self.interface.notice("Already at bottom")
            return True
        if self._pinned(track, self.selected_effect_idx + 1):
            self.interface.notice("Volume, pan and the limiter stay last")
            return True

        effect = track.effects[self.selected_effect_idx]

        self._move_effect(track, 1)
        self.interface.status_message = f"Moved {effect.name} down"

        return True

    def _pinned(self, track, index: int) -> bool:
        """An effect that stays in place: the volume at the head of the
        chain; on the mix track, volume, pan and the limiter at its end
        (a track's own pan moves, but is not deleted: is_builtin)"""
        if not 0 <= index < len(track.effects):
            return False
        effect = track.effects[index]
        return effect.is_builtin and (track.ends_with_volume or effect.effect_id == 'gain')

    def _refuse_pinned(self, track) -> bool:
        effect = track.effects[self.selected_effect_idx]
        if effect.effect_id == 'limiter':
            self.interface.notice(f"{effect.name} always stays last (b bypasses it)")
        elif self._pinned(track, self.selected_effect_idx):
            self.interface.notice(f"{effect.name} always stays in place (more can be added with a)")
        else:
            self.interface.notice(f"{effect.name} is the track's own: it moves, but stays "
                                  "(more can be added with a)")
        return True

    def _move_effect(self, track, delta: int):
        i = self.selected_effect_idx
        j = i + delta
        track.effects[i], track.effects[j] = track.effects[j], track.effects[i]
        self.selected_effect_idx = j
        self.interface.project.dirty = True
        self.interface.controller.rebuild_track(track)

    def _add_when_scanned(self):
        """The plugins installed are still being scanned: say so, and open
        the list when they are (if this screen is still the one shown)"""
        self.interface.notice("Scanning the effect plugins: the list opens when done")
        if getattr(self, "_awaiting_scan", False):
            return
        self._awaiting_scan = True
        scan_catalog()

        def wait():
            try:
                get_catalog()
            except Exception as e:
                from ..logger import get_logger
                get_logger().warning(f"Loading the effect catalog failed: {e}")

            def scanned():
                self._awaiting_scan = False
                if self.interface.mode_manager.current_mode is not self:
                    return
                if catalog_ready():
                    self._add_effect()
                else:
                    self.interface.notice("No effects: the plugin scan failed - type :log to view")
                self.interface.refresh()
            self.interface.call_from_thread(scanned)
        import threading
        threading.Thread(target=wait, daemon=True).start()

    def _add_effect(self) -> bool:
        """Add a new effect - opens effect selector"""
        from ..widgets.selector import GenericSelector

        track = self._get_current_track()
        if not track:
            self.interface.notice("No track selected")
            return True

        if not catalog_ready():
            self._add_when_scanned()
            return True
        catalog = get_catalog()
        if not catalog:
            self.interface.notice("No effects: the mixengine module is not built")
            return True
        order = {"Builtin": 0}
        effects = sorted(catalog.offered(),
                         key=lambda e: (order.get(e.category, 1), e.category, e.name.lower()))

        def get_effect_items(filter_text: str):
            """Effects whose description has every word typed"""
            words = filter_text.lower().split()
            items = []
            for e in effects:
                maker = f", {e.maker}" if e.maker and e.category != "Builtin" else ""
                display = f"{e.category}: {e.name} ({e.source}{maker})"
                if all(w in f"{display} {e.effect_id}".lower() for w in words):
                    items.append((display, e.effect_id))
            return items

        def on_effect_selected(effect_id: str):
            """Callback when effect is selected"""
            info = catalog.get(effect_id)
            self.interface.mode_manager.pop_mode()
            if not info:
                self.interface.notice(f"Effect not found: {effect_id}")
                return
            from ..project import Effect
            effect = Effect(effect_id=info.effect_id, name=info.name)
            for p in info.params:
                effect.add_parameter(p.name, p.default)
            effect.ensure_on()
            from ..fades import TIME, is_fade
            if is_fade(info.effect_id):
                # (a fade starts, or ends, where the sound is heard)
                time = round(self.interface.controller.current_position, 3)
                effect.get_parameter(TIME[info.effect_id])._base_value = time

            insert_index = self._insert_index(track)
            track.effects.insert(insert_index, effect)
            self.interface.project.dirty = True
            self.selected_effect_idx = insert_index
            self.on_track = self.on_output = False
            self.interface.controller.rebuild_track(track)

            self.interface.status_message = f"Added effect: {info.name}"

        def on_cancel():
            """Callback when cancelled"""
            self.interface.status_message = "Add effect cancelled"
            self.interface.mode_manager.pop_mode()

        # Create and push selector
        from ..effects import check_command
        hidden = (f" ({catalog.hidden} failing plugins not shown, see {check_command()})"
                  if catalog.hidden else "")
        selector = GenericSelector(
            interface=self.interface,
            title=f"Add an effect: type words to filter{hidden}",
            get_items=get_effect_items,
            on_select=on_effect_selected,
            on_cancel=on_cancel,
            prompt="Filter: ",
            # (typing: the categories stay together, the closest first; the
            # builtins before any)
            group=lambda item: item[0].split(": ", 1)[0],
            first=("Builtin",)
        )

        self.interface.mode_manager.push_mode(selector)
        return True

    def _insert_index(self, track) -> int:
        """Where an effect added goes: after the selected one, never before
        the pinned volume (on the mix track and a bus: never among the
        pinned effects that end it)"""
        first, last = 0, len(track.effects)
        if track.ends_with_volume:
            while last > 0 and self._pinned(track, last - 1):
                last -= 1
        else:
            while first < last and self._pinned(track, first):
                first += 1
        selected = (len(track.effects) - 1 if self.on_output
                    else -1 if self.on_track else self.selected_effect_idx)
        return max(first, min(selected + 1, last))

    def _send(self) -> bool:
        """Send to a bus: a send after the selected effect, at 0 dB (before
        the volume: what consoles call pre-fader; after it: post-fader)"""
        from ..project import Effect
        track = self._get_current_track()
        if not track:
            return True
        if self.interface.project.mix_fed(track):
            self.interface.notice(f"{track.name} gets the master mix: it can't send")
            return True

        def chosen(bus):
            effect = Effect('send', f"Send to {bus.name}")
            effect.add_parameter('level-db', 0.0)
            index = self._insert_index(track)
            after = track.effects[index - 1].name if index > 0 else None
            moved = self.interface.project.set_send(track, effect, bus)
            track.effects.insert(index, effect)
            self.interface.project.dirty = True
            self.selected_effect_idx = index
            self.on_track = self.on_output = False
            apply_send(self.interface, track, moved)
            self.interface.status_message = (f"Send to {bus.name} added"
                                             + (f" after {after}" if after else "")
                                             + ", at 0 dB" + moved_text(bus, moved))
        return choose_bus(self.interface, track, f"Send from {track.name} to", chosen)

    def _send_elsewhere(self) -> bool:
        """The selected send sends to another bus (or nowhere)"""
        track = self._get_current_track()
        if not track or not track.effects or self.on_track or self.on_output:
            return True
        effect = track.effects[self.selected_effect_idx]
        if not effect.is_send:
            self.interface.notice(f"{effect.name} is not a send")
            return True
        return send_elsewhere(self.interface, track, effect)

    def _pieces(self, action: str, **kwargs) -> bool:
        """A pieces action (pieces_ui.py) on this screen's track"""
        from .. import pieces_ui
        result = getattr(pieces_ui, action)(self.interface, self._get_current_track(), **kwargs)
        self._follow()
        return result

    def _follow(self):
        """The screen's track where it is now (pieces were added before
        it), and the current track, whatever was before"""
        if self.gone() is None:
            self.interface.current_track_idx = self.track_index

    def _selected_piece(self):
        """The piece whose screen this is (a track's pieces are selected in
        their own screen: PieceListMode)"""
        from ..pieces import is_pieced
        track = self._get_current_track()
        if track is not None and is_pieced(self.interface.project.folded_into(track)):
            return track
        return None

    def _on_piece(self, action: str, **kwargs) -> bool:
        """A pieces action on the selected piece"""
        from .. import pieces_ui
        piece = self._selected_piece()
        if piece is None:
            self.interface.notice("Select a piece first: Enter on the Pieces line of a "
                                  "track made of pieces lists them")
            return True
        result = getattr(pieces_ui, action)(self.interface, piece, **kwargs)
        self._follow()
        return result

    def _delete_effect(self) -> bool:
        """Delete the selected effect"""
        if self._not_on_track():
            return True
        track = self._get_current_track()
        if not track or not track.effects:
            self.interface.notice("No effects available")
            return True

        effect = track.effects[self.selected_effect_idx]

        if effect.is_builtin:
            return self._refuse_pinned(track)

        effect_name = effect.name
        if not self.confirm(('delete', effect), f"Delete effect {effect_name}? Press d again to confirm"):
            return True

        # Remove from track (with its automations), then from the engine
        removed = track.remove_effect(effect)
        self.interface.project.dirty = True
        self.interface.controller.rebuild_track(track)

        # Adjust selection if needed
        if self.selected_effect_idx >= len(track.effects) and track.effects:
            self.selected_effect_idx = len(track.effects) - 1

        self.interface.status_message = f"Deleted effect: {effect_name}"
        if removed:
            self.interface.status_message += f" ({len(removed)} automation(s) removed)"

        return True

    def _toggle_effect(self) -> bool:
        """Toggle effect enabled/disabled"""
        if self._not_on_track():
            return True
        track = self._get_current_track()
        if not track or not track.effects:
            self.interface.notice("No effects available")
            return True

        effect = track.effects[self.selected_effect_idx]

        self.interface.controller.toggle_effect(track, effect)

        status = "on" if effect.enabled else "bypassed"
        self.interface.status_message = f"{effect.name}: {status}"

        return True

    def _rename_effect(self) -> bool:
        """Rename the effect (its name only: what it is stays its id); on
        the track's details, the track"""
        if self.on_track:
            return self.details._edit_name()
        if self._not_on_track():
            return True
        track = self._get_current_track()
        if not track or not track.effects:
            self.interface.notice("No effects available")
            return True
        rename_effect(self.interface, track.effects[self.selected_effect_idx])
        return True

    def _open(self) -> bool:
        """Enter: the effect's parameters; on a detail of the track, change
        it; on its Output line, where it goes"""
        if self.on_output:
            from .track import choose_output
            track = self._get_current_track()
            if track is not None:
                choose_output(self.interface, track)
            return True
        if not self.on_track:
            return self._edit_parameters()
        return self.details._edit()

    def _edit_parameters(self) -> bool:
        """Edit effect parameters - open EFFECT PARAMETER MODE"""
        track = self._get_current_track()
        if not track or not track.effects:
            self.interface.notice("No effects available")
            return True

        # Create and push EffectParameterMode
        param_mode = EffectParameterMode(
            interface=self.interface,
            track_index=self.track_index,
            effect_index=self.selected_effect_idx
        )

        self.interface.mode_manager.push_mode(param_mode)
        return True

    def _exit_to_track_list(self) -> bool:
        """Exit to track list mode"""
        self.interface.mode_manager.pop_mode()
        self.interface.status_message = "Tracks"
        return True

    def _get_current_track(self):
        """Get the current track or None"""
        return self.interface.track_by_index(self.track_index)

    def _track_title(self, track) -> str:
        """"Track 1 - Kick" (the mix track: its name), its mute and solo
        after it"""
        from .track import track_title
        text = track.name if track.is_mix else track_title(self.interface.project, track)
        flags = [f for f, on in (("muted", track.mute), ("soloed", track.solo)) if on]
        return text + (f"  ({', '.join(flags)})" if flags else "")

    def view(self):
        """At the top the track's name and its meter, fixed; under them its
        details, then its effects, each with its parameters, then its
        Output (they scroll, the selected line kept in sight)"""
        from ..screen import View
        track = self._get_current_track()
        top = Page()
        if not track:
            top.line('(track not found)', style='class:error', at=True)
            return top.view()
        top.title(self._track_title(track))
        # (the meter: the engine's ticks update it; probing, the probe's,
        # which is what plays: the Master row's)
        if self.interface.probing:
            mix = self.interface.project.mix_track
            meter = f"  Probe: {self.interface.meter(mix).format(width=40, label=False)}"
        else:
            meter = f"  {self.interface.meter(track).format(width=40)}"
        if track.is_mix:
            from .track import limiter_text
            meter += limiter_text(self.interface, track)
        top.line(meter)
        head = top.region()
        head.fixed = True

        page = Page()
        page.blank()
        self.details.lines(page, self.on_track)
        page.blank()
        page.line(f"Effect List ({len(track.effects)})", style='class:bold')
        if not track.effects:
            page.line("  (no effects - press 'a' to add)", style='class:empty')
        for i, effect in enumerate(track.effects):
            selected = not self.on_track and not self.on_output and i == self.selected_effect_idx
            page.line(f"{'> ' if selected else '  '}{i+1:2d}. {effect.name}"
                      + ("" if effect.enabled else " [BYPASSED]"),
                      style='class:selected' if selected else '', at=selected)
            for param in effect.parameters:
                ctx = self.interface.param_service.context(track, effect, param) \
                    if self.interface.param_service else None
                value = ctx.value if ctx else param._base_value
                tag = ctx.tag() if ctx else None
                if param is effect.on_parameter and value >= 1.0 and not tag:
                    continue        # (on, as always: not said)
                page.line(f"      {param.name}: {format_value(effect.effect_id, param.name, value)}"
                          + (f"  [{tag}]" if tag else ""), style='class:info')
            if selected:
                page.keep()
        # (where it goes, ending the signal path)
        from .track import output_text
        out = self.on_output
        page.line(f"{'> ' if out else '  '}Output: {output_text(self.interface, track)} […]",
                  style='class:selected' if out else 'class:bold', at=out)
        if out:
            page.keep()
        return View([head, page.region()])

    def on_enter(self):
        self._follow()      # (m, s, =, Shift+A...: on the track shown)
        track = self._get_current_track()

        if track:
            # Clamp selected effect index to valid range
            if track.effects:
                self.selected_effect_idx = min(self.selected_effect_idx, len(track.effects) - 1)
                self.interface.status_message = (f"{track.name}: its effects - Enter "
                                                 "parameters, a add, d d delete, b bypass, "
                                                 "Up its details, Left back")
            else:
                self.selected_effect_idx = 0
                if not self.on_output:
                    self.on_track = True
                self.interface.status_message = f"{track.name}: no effects - a adds one"
        else:
            self.interface.status_message = "Track not found"



from ..fades import FADE_IDS  # noqa: E402

DB_STEP = 0.5     # (a step of a gain shown in dB)


def stepped(info, value: float, steps: float) -> float:
    """value moved by steps (fractions allowed): a choice at a time and 1
    for integers (at least one), DB_STEP for gains shown in dB, by ratio
    for logarithmic parameters (100 steps across the range), 1% of the
    range otherwise; stops at the range edges when starting inside the
    range"""
    lo, hi = (info.min, info.max) if info else (None, None)
    direction = 1 if steps > 0 else -1
    whole = direction * max(1, round(abs(steps)))
    if info and info.kind == "toggle":
        return 1.0 if steps > 0 else 0.0
    if info and info.kind == "choice" and info.choices:
        values = [v for v, _ in info.choices]
        # The current choice, or where the value falls among them
        i = min(range(len(values)), key=lambda k: abs(values[k] - value))
        return values[max(0, min(len(values) - 1, i + whole))]
    if info and info.kind == "integer":
        new = float(round(value) + whole)
    elif info and info.unit == "time":
        # (a time in the project, a fade's: 10 ms a step)
        new = round(value + steps * 0.01, 6)
    elif info and info.effect_id in FADE_IDS and info.unit == "ms":
        # (a fade's length: 1 ms a step, 10 above 100 ms)
        new = round(value + steps * (1.0 if value < 100 else 10.0), 6)
    elif info and info.in_db:
        # (a gain factor: by DB_STEP, from -60 dB if it is 0)
        db = info.shown(value) if value > 0 else -60.0
        new = info.stored(round(db + steps * DB_STEP, 2))
    elif info and info.logarithmic and lo and hi and lo > 0 and hi > lo and value > 0:
        new = value * (hi / lo) ** (steps / 100.0)
        new = float(f"{new:.4g}")
    else:
        if lo is not None and hi is not None and hi > lo:
            step = min(max((hi - lo) / 100.0, 0.01), 100.0)
        else:
            magnitude = abs(value)
            step = 0.01 if magnitude < 1 else 0.1 if magnitude < 10 else 1.0 if magnitude < 100 else 10.0
        new = round(value + steps * step, 6)
    if lo is not None and value >= lo:
        new = max(new, lo)
    if hi is not None and value <= hi:
        new = min(new, hi)
    return new


def to_end(info, direction: int):
    """The minimum (direction < 0) or maximum of a parameter, or None"""
    if info and info.kind == "choice" and info.choices:
        return info.choices[0 if direction < 0 else -1][0]
    if info and info.kind == "toggle":
        return 0.0 if direction < 0 else 1.0
    if not info:
        return None
    return info.min if direction < 0 else info.max


def number_validator(text):
    try:
        value = float(text)
    except ValueError:
        return "Not a number"
    return None if math.isfinite(value) else "Not a number"


class EffectParameterMode(Mode):
    """The parameters of an effect

    Key bindings:
    - Up/Down: select a parameter (above them, the effect's name; a send's
      bus between: its "To" line)
    - Enter: adjust it, or type its value (ParamAdjustMode); switch a
      toggle; list the choices; on the name: rename the effect; on To: the
      bus it sends to
    - z: reset to the plugin's default
    - t: toggle the automation type (step/envelope) at the controlling marker
    - Left/ESC: back to the effects

    The value edited is the one in effect at the current position: if a
    marker automation controls the parameter here, its value is changed,
    otherwise the parameter's base value.
    """

    def __init__(self, interface: 'MixLabInterface', track_index: int, effect_index: int):
        super().__init__(interface)
        self.name = "Effect Parameters"
        self.track_index = track_index
        self.effect_index = effect_index
        # (followed by object: indexes go stale when tracks or effects change)
        self._shown_track = interface.track_by_index(track_index)
        self._shown_effect = (self._shown_track.effects[effect_index]
                        if self._shown_track and effect_index < len(self._shown_track.effects) else None)
        # On the name line (above the parameters) rather than a parameter;
        # a send's, on its To line (between)
        self.on_name = False
        self.on_to = False
        self._effect_info = None
        self._load_effect_info()

    # -- model access ---------------------------------------------------

    def _get_current_track(self):
        return self.interface.track_by_index(self.track_index)

    def _get_effect(self):
        track = self._get_current_track()
        if not track or self.effect_index >= len(track.effects):
            return None
        return track.effects[self.effect_index]

    def gone(self):
        index = self.interface.index_of_track(self._shown_track)
        if index is None:
            return "The track is gone"
        if self._shown_effect not in self._shown_track.effects:
            return "The effect is gone"
        self.track_index = index
        self.effect_index = self._shown_track.effects.index(self._shown_effect)
        return None

    @property
    def selected_param_idx(self) -> int:
        """Selected parameter (stored in the effect so global keys see it)"""
        effect = self._get_effect()
        return effect.current_param_idx if effect else 0

    @selected_param_idx.setter
    def selected_param_idx(self, value: int):
        effect = self._get_effect()
        if effect:
            effect.current_param_idx = value

    def automation_target(self):
        """What Shift+A / Shift+X act on: the selected parameter"""
        track, effect = self._get_current_track(), self._get_effect()
        if not effect or not effect.parameters or self.on_name or self.on_to:
            return None
        return track, effect, effect.parameters[self.selected_param_idx]

    def _selected(self):
        """(track, effect, param, context) for the selected parameter, or None"""
        track = self._get_current_track()
        effect = self._get_effect()
        if not effect or not effect.parameters:
            self.interface.notice("No parameters available")
            return None
        if self.on_name:
            self.interface.notice("That is the effect's name: Enter renames it")
            return None
        if self.on_to:
            self.interface.notice("That is where it sends: Enter chooses the bus")
            return None
        param = effect.parameters[self.selected_param_idx]
        return track, effect, param, self.interface.param_service.context(track, effect, param)

    def _load_effect_info(self):
        """Parameter details (kind, range, unit, choices) from the catalog"""
        effect = self._get_effect()
        self._effect_info = effect_info(effect.effect_id) if effect else None

    def _get_param_info(self, param_name: str):
        return self._effect_info.param(param_name) if self._effect_info else None

    def _format(self, param_name: str, value: float) -> str:
        info = self._get_param_info(param_name)
        return info.format(value) if info else f"{value:.2f}"

    # -- key bindings ---------------------------------------------------

    def get_key_bindings(self) -> List[KeyBinding]:
        return [
            KeyBinding('up', lambda k: self._navigate(-1), "Previous parameter (above them: the name)", "Navigation"),
            KeyBinding('down', lambda k: self._navigate(+1), "Next parameter", "Navigation"),
            KeyBinding('enter', lambda k: self._edit_value(),
                       "Adjust or type the value; switch a toggle; list the choices; on the name: rename",
                       "Actions"),
            KeyBinding('@rename', lambda k: self._rename(), "Rename the effect", "Actions"),
            KeyBinding('z', lambda k: self._reset_to_default(), "Reset to the default value", "Actions"),
            KeyBinding('t', lambda k: self._toggle_automation_type(), "Toggle automation type (step/envelope) here", "Automation"),
            KeyBinding('left', lambda k: self._exit(), "Back to the effects", "Navigation"),
            KeyBinding('escape', lambda k: self._exit(), "Back to the effects", "Navigation"),
        ]

    def _announce(self, param, ctx, prefix=""):
        value = self._format(param.name, ctx.value)
        text = f"{prefix}{param.name} = {value}"
        tag = ctx.tag()
        if tag:
            text += f"  [{tag}]"
        self.interface.status_message = text

    def _to_text(self, effect) -> str:
        """A send's bus, as its To line says it"""
        bus = self.interface.project.send_target(effect)
        return bus.name if bus is not None else "nowhere"

    def _navigate(self, delta: int) -> bool:
        effect = self._get_effect()
        if not effect:
            return True
        # (the name line is row -2, a send's To line -1, above the
        # parameters; an effect not a send has no -1)
        rows = ([-2] + ([-1] if effect.is_send else [])
                + list(range(len(effect.parameters))))
        row = -2 if self.on_name else -1 if self.on_to else self.selected_param_idx
        at = rows.index(row) if row in rows else 0
        if not 0 <= at + delta < len(rows):
            self.interface.notice("Already at top" if delta < 0 else "Already at bottom")
            return True
        new = rows[at + delta]
        self.on_name, self.on_to = new == -2, new == -1
        if self.on_name:
            self.interface.status_message = f"Name: {effect.name} (Enter renames)"
            return True
        if self.on_to:
            self.interface.status_message = (f"To: {self._to_text(effect)} (Enter chooses "
                                             "the bus)")
            return True
        self.selected_param_idx = new
        selected = self._selected()
        self._announce(selected[2], selected[3])
        return True

    def _rename(self) -> bool:
        """Rename the effect (its name only: what it is stays its id)"""
        effect = self._get_effect()
        if effect:
            rename_effect(self.interface, effect)
        return True

    def _edit_value(self) -> bool:
        if self.on_name:
            return self._rename()
        if self.on_to:
            effect = self._get_effect()
            if effect is None:
                return True
            return send_elsewhere(self.interface, self._get_current_track(), effect)
        selected = self._selected()
        if not selected:
            return True
        track, effect, param, ctx = selected
        info = self._get_param_info(param.name)
        if info and info.kind == "toggle":
            # (Shift+A then puts back what this touched: note_change)
            automation_ui.note_change(self.interface, track, effect, param)
            ctx.value = 0.0 if ctx.value >= 0.5 else 1.0
            self._announce(param, ctx)
            return True
        if info and info.kind == "choice" and info.choices:
            prompt_value(self.interface, track, effect, param, info,
                         lambda ctx: self._announce(param, ctx))
            return True
        # (a number: the adjust screen, stepped or typed)
        self.interface.mode_manager.push_mode(ParamAdjustMode(self.interface, track, effect, param))
        return True

    def _reset_to_default(self) -> bool:
        selected = self._selected()
        if not selected:
            return True
        track, effect, param, ctx = selected
        info = self._get_param_info(param.name)
        if not info:
            self.interface.notice(f"No default known for {param.name}")
            return True
        automation_ui.note_change(self.interface, track, effect, param)
        ctx.value = info.default
        self._announce(param, ctx, prefix="Reset ")
        return True

    def _controlling(self):
        selected = self._selected()
        if not selected:
            return None
        auto = selected[3].controlling_automation
        if not auto:
            self.interface.status_message = f"{selected[2].name} is not automated at this position"
        return auto

    def _toggle_automation_type(self) -> bool:
        auto = self._controlling()
        if auto:
            auto.type = "envelope" if auto.type == "step" else "step"
            self.interface.param_service.refresh(auto.track, auto.effect, auto.parameter)
            self.interface.status_message = f"Automation at marker {auto.marker.number}: {auto.type}"
        return True

    def _edit_ramp(self) -> bool:
        auto = self._controlling()
        if auto:
            prompt_ramp(self.interface, auto)
        return True

    def _exit(self) -> bool:
        self.interface.mode_manager.pop_mode()
        return True

    # -- display ----------------------------------------------------------

    def view(self):
        """The effect's name, then its parameters (a line each)"""
        track = self._get_current_track()
        effect = self._get_effect()
        page = Page()
        if not effect:
            page.line('Effect Parameters', style='class:header')
            page.blank()
            page.line('  (effect not found)', style='class:error', at=True)
            return page.view()

        page.line(f'Effect Parameters - {track.name} - {effect.name}', style='class:header')
        page.blank()
        kind = self._effect_info.name if self._effect_info and self._effect_info.name != effect.name else None
        page.line(f"{'> ' if self.on_name else '  '}Name: {effect.name}"
                  + (f" ({kind})" if kind else "") + ("  Enter renames" if self.on_name else ""),
                  style='class:selected' if self.on_name else '', at=self.on_name)
        if effect.is_send:
            page.line(f"{'> ' if self.on_to else '  '}To: {self._to_text(effect)} […]"
                      + ("  Enter chooses the bus" if self.on_to else ""),
                      style='class:selected' if self.on_to else '', at=self.on_to)
        if not effect.parameters:
            page.line('  (no parameters)', style='class:empty')
            return page.view()

        for i, param in enumerate(effect.parameters):
            selected = not self.on_name and not self.on_to and i == self.selected_param_idx
            ctx = self.interface.param_service.context(track, effect, param)
            line = f"{'> ' if selected else '  '}{param.name}: {self._format(param.name, ctx.value)}"
            tag = ctx.tag()
            info = self._get_param_info(param.name)
            linked = linked_text(self.interface.project, param)
            if linked:
                line += f"  ({linked})"
            if tag:
                line += f"  [{tag}]"
            elif param.automations:
                line += "  [automated later]"
            elif info and abs(param._base_value - info.default) < 1e-6:
                line += " (default)"
            if selected and info:
                if info.kind == "toggle":
                    line += "  on/off: Enter switches"
                elif info.kind == "choice" and info.choices:
                    line += f"  {len(info.choices)} choices: Enter for the list"
                else:
                    line += "  " + "; ".join(t for t in (info.range_text(),
                                                         "Enter adjusts or types it") if t)
            page.line(line, style='class:selected' if selected else '', at=selected)
        # (the selected line's hint goes on below rather than cut)
        return page.view(wrap=True)

    def on_enter(self):
        effect = self._get_effect()
        if effect and effect.parameters:
            self.selected_param_idx = min(self.selected_param_idx, len(effect.parameters) - 1)
            self.interface.status_message = (f"{effect.name} parameters - Enter adjusts or types "
                                             "the value, Left back")
        elif effect:
            self.on_name = True
            self.interface.status_message = f"{effect.name} - No parameters available"


def choose_bus(interface, track, title: str, chosen, current=None, nowhere: bool = False):
    """A bus the track can send to (not one feeding it; the master
    mix: one nothing else goes or sends to), from a list"""
    from ..widgets.selector import GenericSelector
    project = interface.project
    manager = interface.mode_manager
    if track.is_mix:
        buses = project.mix_targets()
        if current is not None and not any(b is current for b in buses):
            buses.append(current)
    else:
        buses = project.outputs_for(track)
    if not buses and not nowhere:
        if track.is_mix and project.buses:
            interface.notice("No bus the master mix can send to: it needs a bus of "
                                  "its own, that nothing else goes or sends to")
        else:
            interface.notice("No bus to send to: make one first (: then New bus, in "
                                  "the tracks view)")
        return True
    choices = ([("Nowhere", None)] if nowhere else []) + [(b.name, b) for b in buses]
    items = [(name + (" (current)" if dest is current else ""), str(i))
             for i, (name, dest) in enumerate(choices)]

    def select(value):
        manager.pop_mode()
        chosen(choices[int(value)][1])

    def cancel():
        manager.pop_mode()
        interface.status_message = "Unchanged"

    manager.push_mode(GenericSelector(
        interface=interface, title=title,
        get_items=lambda text: [(d, v) for d, v in items
                                if all(w in d.lower() for w in text.lower().split())],
        on_select=select, on_cancel=cancel, prompt="Filter: "))
    return True


def apply_send(interface, track, moved: bool):
    """A send of the track's changed: the engine follows (the bus a
    master mix's send now feeds gone nowhere first: see set_send)"""
    controller = interface.controller
    if moved:
        controller.apply_routing()
    controller.rebuild_track(track)


def moved_text(bus, moved: bool) -> str:
    return (f"; {bus.name} now goes nowhere: choose its device in its details"
            if moved else "")


def send_elsewhere(interface, track, effect) -> bool:
    """A send of the track sends to another bus (or nowhere), chosen from
    a list"""
    project = interface.project

    def chosen(bus):
        old = project.send_target(effect)
        try:
            moved = project.set_send(track, effect, bus)
        except ValueError as e:
            interface.notice(str(e))
            return
        if old is not None and effect.name == f"Send to {old.name}" or effect.name == "Send":
            effect.name = f"Send to {bus.name}" if bus is not None else "Send"
        apply_send(interface, track, moved)
        interface.status_message = (f"{effect.name}: to {bus.name}"
                                    + moved_text(bus, moved) if bus is not None
                                    else f"{effect.name}: sends nowhere")
    return choose_bus(interface, track, f"{effect.name}: send to", chosen,
                      current=project.send_target(effect), nowhere=True)


def rename_effect(interface, effect):
    """Ask for an effect's new name (its name only: what it is stays its
    id)"""
    def submit(name):
        effect.name = name.strip()
        interface.project.dirty = True
        interface.status_message = f"Effect renamed to: {effect.name}"

    interface.prompt_text("Effect name", submit, initial=effect.name, prompt="Name: ",
                          validate=lambda t: None if t.strip() else "Name cannot be empty")


def value_text(info, value: float) -> str:
    """A value as it is typed: as the plugin writes it (which it reads
    back: "16.0 Hz"), else the number shown ("-3.5" for -3.5 dB)"""
    if info and info.texts and info.plugin_text(value):
        return info.plugin_text(value)
    shown = info.shown(value) if info else value
    if info and info.in_db:
        shown = round(shown, 2) if math.isfinite(shown) else -60.0
    return f"{shown:g}"


def prompt_value(interface, track, effect, param, info, done, automation=None):
    """Ask for a parameter's value (typed, or picked from its choices) and
    set it: the given automation's value, else the value in effect at the
    current position.  done(ctx) is called after (ctx None with an
    automation)."""

    def apply(value):
        if automation is not None:
            automation.value = value
            interface.param_service.refresh(track, effect, param)
            done(None)
            return
        # Re-evaluate the context: the position may have moved meanwhile
        # (Shift+A then puts back what this touched: note_change)
        automation_ui.note_change(interface, track, effect, param)
        ctx = interface.param_service.context(track, effect, param)
        ctx.value = value
        done(ctx)

    def current():
        if automation is not None:
            return automation.value
        return interface.param_service.context(track, effect, param).value

    if info and info.kind == "choice" and info.choices:
        from ..widgets.selector import GenericSelector
        now = current()

        def items(filter_text):
            words = filter_text.lower().split()
            return [(label + (" (current)" if abs(v - now) < 1e-4 else ""), repr(v))
                    for v, label in info.choices if all(w in label.lower() for w in words)]

        def chosen(value):
            interface.mode_manager.pop_mode()
            apply(float(value))

        def cancel():
            interface.mode_manager.pop_mode()
            interface.status_message = "Unchanged"

        interface.mode_manager.push_mode(GenericSelector(
            interface=interface, title=f"{param.name}: choose", get_items=items,
            on_select=chosen, on_cancel=cancel, prompt="Filter: "))
        return

    lo, hi = (info.min, info.max) if info else (None, None)
    title = f"Value for {param.name}"
    if info and info.range_text():
        title += f" (suggested {info.range_text()})"
    elif info and info.shown_unit:
        title += f" (in {info.shown_unit})"

    def submit(text):
        value = info.parse(text) if info else float(text)
        if info and info.kind == "integer" and not info.texts:
            value = float(round(value))
        apply(value)
        if (lo is not None and value < lo) or (hi is not None and value > hi):
            interface.status_message += " (outside suggested range)"

    def validate(text):
        if not info:
            return number_validator(text)
        if info.parse(text) is None:
            return "Not a value" if info.texts else "Not a number"
        return None

    initial = value_text(info, current())
    interface.prompt_text(title, submit, initial=initial,
                          prompt=f"{param.name}: ", validate=validate, value=True)


def prompt_ramp(interface, auto):
    """Ask for the ramp period of a step automation"""
    if auto.type != "step":
        interface.status_message = "Ramp only applies to step automations (press t to change type)"
        return
    default = interface.project.default_automation_step_ramp

    def validate(text):
        if not text:
            return None
        try:
            value = float(text)
        except ValueError:
            return "Not a number"
        if not math.isfinite(value):
            return "Not a number"
        return None if value >= 0 else "Must be zero or more"

    def submit(text):
        auto.ramp_duration = float(text) if text else None
        interface.param_service.refresh(auto.track, auto.effect, auto.parameter)
        ramp = auto.ramp_duration if auto.ramp_duration is not None else default
        interface.status_message = f"Ramp at marker {auto.marker.number}: {ramp:g}s"

    current = "" if auto.ramp_duration is None else f"{auto.ramp_duration:g}"
    interface.prompt_text(
        f"Ramp period in seconds at marker {auto.marker.number} (empty = project default {default:g}s)",
        submit, initial=current, prompt="Ramp: ", validate=validate, value=True)


class ParameterSnapshot:
    """A parameter as it was: its base value, its automations (which
    ones, and their value, type, ramp, side) and the values the scenes and
    stretches give it, to put it back exactly"""

    def __init__(self, param, project=None):
        self.param = param
        self.base = param._base_value
        self.automations = [(a, a.value, a.type, a.ramp_duration, a.enabled, a.side)
                            for a in param.automations]
        self.owners = (project.scenes + project.stretches) if project is not None else []
        self.layers = [self._layer(o) for o in self.owners]

    def _layer(self, owner):
        entry = owner.own_value(self.param)
        return (entry, entry.value) if entry is not None else None

    def changed(self) -> bool:
        if self.param._base_value != self.base:
            return True
        if [a for a, *_ in self.automations] != list(self.param.automations):
            return True
        if [self._layer(o) for o in self.owners] != self.layers:
            return True
        return any((a.value, a.type, a.ramp_duration, a.enabled, a.side) != tuple(rest)
                   for a, *rest in self.automations)

    def restore(self):
        """Put the parameter back (the caller refreshes it)"""
        param = self.param
        param._base_value = self.base
        for owner, layer in zip(self.owners, self.layers):
            owner.remove_value(param)
            if layer is not None:
                entry, value = layer
                entry.value = value
                owner.values.append(entry)
        kept = [a for a, *_ in self.automations]
        for auto in list(param.automations):
            if auto not in kept:
                auto.remove()
        for auto, value, type_, ramp, enabled, side in self.automations:
            auto.value, auto.type, auto.ramp_duration, auto.enabled, auto.side = \
                value, type_, ramp, enabled, side
            if auto not in param.automations:
                param.automations.append(auto)
            if auto not in auto.marker.automations:
                auto.marker.automations.append(auto)
        param.automations.sort(key=lambda a: a.marker.time)


class ParamAdjustMode(Mode):
    """Adjusting one parameter: its value in a field, stepped with the
    arrows or typed

    Key bindings:
    - Up/Down: a step (toggles: on/off; choices: next/previous)
    - Shift+Up/Down: ten steps
    - Ctrl+Up/Down: a tenth of a step
    - Shift+Ctrl+Up/Down: maximum/minimum
    - digits . - +, Backspace, Ctrl+U, Left/Right: edit the value typed
    - Enter: keep (the value typed, if it was); on a choice, the list
    - ESC: put the parameter back as it was (automations too), back

    Only what a number needs is typed: the letters stay the global keys
    (solo, mute, Shift+A...).

    Without an automation given, the value changed is the edit target's
    at the current position (a stretch's, the controlling automation's,
    else the base value); with one (from a marker's screen), that
    automation's value, or a services.Target's.
    """

    # An edit Escape puts back: undo waits (MixLabInterface.editing)
    holds_edit = "adjusting the value"
    TYPED = set("0123456789.-+")

    def __init__(self, interface: 'MixLabInterface', track, effect, param, automation=None):
        from ..services import Target
        from ..screen import LineEdit
        self.track, self.effect, self.param = track, effect, param
        if automation is not None and not isinstance(automation, Target):
            automation = Target(interface.param_service, track, effect, param, "point", automation)
        self.automation = automation
        super().__init__(interface)
        self.name = "Adjust"
        info = effect_info(effect.effect_id)
        self.info = info.param(param.name) if info else None
        self.snapshot = ParameterSnapshot(param, interface.project)
        if automation is None:
            automation_ui.note_change(interface, track, effect, param)
        self.start = self.value
        # The value typed (the field); edited: not yet taken
        self.field = LineEdit()
        self.field.offer(value_text(self.info, self.value))
        self.edited = False

    def gone(self):
        project = self.interface.project
        if (project is None or self.track not in project.all_tracks()
                or self.effect not in self.track.effects or self.param not in self.effect.parameters):
            return "The parameter is gone"
        owner = getattr(self.automation, 'owner', None)
        if getattr(self.automation, 'kind', None) == "point" and owner not in self.param.automations:
            return "The automation is gone"
        return None

    def get_key_bindings(self) -> List[KeyBinding]:
        typed = [KeyBinding(ch, lambda k: self._type(k), "Type the value", "Value typed")
                 for ch in sorted(self.TYPED)]
        return [
            KeyBinding('up', lambda k: self._step(+1), "Increase a step (next choice, on)", "Adjust"),
            KeyBinding('down', lambda k: self._step(-1), "Decrease a step (previous choice, off)", "Adjust"),
            KeyBinding('s-up', lambda k: self._step(+10), "Increase ten steps", "Adjust"),
            KeyBinding('s-down', lambda k: self._step(-10), "Decrease ten steps", "Adjust"),
            KeyBinding('c-up', lambda k: self._step(+0.1), "Increase a tenth of a step", "Adjust"),
            KeyBinding('c-down', lambda k: self._step(-0.1), "Decrease a tenth of a step", "Adjust"),
            KeyBinding('c-s-up', lambda k: self._to_end(+1), "Maximum (last choice)", "Adjust"),
            KeyBinding('c-s-down', lambda k: self._to_end(-1), "Minimum (first choice)", "Adjust"),
        ] + typed + [
            KeyBinding('backspace', lambda k: self._edit(lambda f: f.delete_before_cursor()),
                       "Erase before the cursor", "Value typed"),
            KeyBinding('c-u', lambda k: self._edit(lambda f: f.set("")), "Erase the value typed", "Value typed"),
            KeyBinding('left', lambda k: self._move(-1), "Cursor left in the value", "Value typed"),
            KeyBinding('right', lambda k: self._move(+1), "Cursor right in the value", "Value typed"),
            KeyBinding('enter', lambda k: self._enter(),
                       "Keep the value (the one typed); on a choice: the list", "Navigation"),
            KeyBinding('escape', lambda k: self._leave(keep=False),
                       "Put the value back as it was, back to the parameters", "Navigation"),
        ]

    def automation_target(self):
        """What Shift+A / Shift+X act on: this parameter (ESC puts its
        automations back too)"""
        return self.track, self.effect, self.param

    # -- value ------------------------------------------------------------

    def _ctx(self):
        return self.interface.param_service.context(self.track, self.effect, self.param)

    @property
    def value(self) -> float:
        if self.automation is not None:
            return self.automation.value
        return self._ctx().value

    @value.setter
    def value(self, value: float):
        if self.automation is not None:
            self.automation.value = value
        else:
            self._ctx().value = value

    def _format(self, value: float) -> str:
        return self.info.format(value) if self.info else f"{value:.2f}"

    def _where(self) -> str:
        """Which value changes: " (marker N)", " (Talk at M15 only)"...,
        nothing for the base value"""
        return self.automation.where() if self.automation is not None else self._ctx().where()

    def _announce(self):
        text = f"{self.param.name} {self._format(self.value)}"
        self.interface.status_message = text + self._where()

    def _show(self):
        """The field shows the value (as typed), not edited"""
        self.field.offer(value_text(self.info, self.value))
        self.edited = False

    # -- the value typed --------------------------------------------------

    def _edit(self, change) -> bool:
        change(self.field)
        self.edited = True
        return True

    def _type(self, ch: str) -> bool:
        return self._edit(lambda f: f.insert_text(ch))

    def _move(self, delta: int) -> bool:
        self.field.move(delta)
        return True

    def _typed(self):
        """The value typed (None, said, if it is not one)"""
        text = self.field.text.strip()
        value = self.info.parse(text) if self.info else None
        if value is None and not self.info:
            try:
                value = float(text)
            except ValueError:
                value = None
        if value is None or not math.isfinite(value):
            self.interface.notice(f"Not a value: {text or '(nothing typed)'}")
            return None
        if self.info and self.info.kind == "integer" and not self.info.texts:
            value = float(round(value))
        return value

    def _take_typed(self) -> bool:
        """The value typed becomes the value (if edited); False if it is
        not a value"""
        if not self.edited:
            return True
        value = self._typed()
        if value is None:
            return False
        self.value = value
        self._show()
        return True

    # -- actions ----------------------------------------------------------

    def _step(self, steps: float) -> bool:
        if self._take_typed():
            self.value = stepped(self.info, self.value, steps)
            self._show()
            self._announce()
        return True

    def _to_end(self, direction: int) -> bool:
        end = to_end(self.info, direction)
        if end is None:
            self.interface.status_message = (f"{self.param.name} has no "
                                             f"{'minimum' if direction < 0 else 'maximum'}")
            return True
        self.value = end
        self._show()
        self._announce()
        return True

    def _enter(self) -> bool:
        info = self.info
        if not self.edited and info and info.kind == "choice" and info.choices:
            # (a choice: the list, the one chosen kept)
            prompt_value(self.interface, self.track, self.effect, self.param, info,
                         lambda ctx: (self._show(), self._announce()), automation=self.automation)
            return True
        if not self._take_typed():
            return True
        outside = info and ((info.min is not None and self.value < info.min)
                            or (info.max is not None and self.value > info.max))
        self._leave(keep=True)
        if outside:
            self.interface.status_message += " (outside suggested range)"
        return True

    def _leave(self, keep: bool) -> bool:
        self.interface.mode_manager.pop_mode()
        if keep or not self.snapshot.changed():
            self._announce()
            return True
        self.snapshot.restore()
        self.interface.param_service.refresh(self.track, self.effect, self.param)
        self.interface.status_message = f"{self.param.name} put back: {self._format(self.value)}"
        return True

    # -- display ----------------------------------------------------------

    def view(self):
        """The value being adjusted (the field, the cursor in it), what it
        was, how to adjust it"""
        info = self.info
        page = Page()
        page.line(f"Adjust - {self.track.name} - {self.effect.name}", style='class:header')
        page.blank()
        line, at = self.field.line(f"{self.param.name}: ")
        # (after the field: its unit, or what a choice's number means)
        if info and info.kind in ("toggle", "choice"):
            after = "" if self.edited else f"  ({self._format(self.value)})"
        else:
            after = f" {info.shown_unit}" if info and info.shown_unit else ""
        page.line(*line, ('', f"{after}{self._where()}"), at=at)
        page.line(f"was {self._format(self.start)}")
        linked = linked_text(self.interface.project, self.param)
        if linked:
            page.line(f"{linked}: they move together")
        if info and info.kind == "toggle":
            page.line("on/off: Up on, Down off")
        elif info and info.kind == "choice" and info.choices:
            page.line(f"{len(info.choices)} choices: Up/Down next/previous, Enter lists them")
        elif info and info.range_text():
            page.line(info.range_text())
        page.blank()
        page.line("Up/Down step, Shift ten steps, Ctrl a tenth, Shift+Ctrl max/min; or type a value; "
                  "Enter keep, ESC put back")
        return page.view(wrap=True)

    def on_enter(self):
        self._show()
        self._announce()
