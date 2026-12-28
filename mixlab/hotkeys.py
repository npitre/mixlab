# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Global hotkey handler for MixLab

These hotkeys work in all modes unless the mode has a binding for that key.
"""

from typing import TYPE_CHECKING, List

if TYPE_CHECKING:
    from .interface import MixLabInterface

from . import automation_ui
from .keyboard import with_letters
from .modes.base import KeyBinding
from .modes.track import format_pan
from .modes.top import speed_normal, speed_previous, speed_step

# Positions within this of a marker are at the marker (seeks land on frames)
MARKER_TOLERANCE = 0.001


def just_jumped_to(interface):
    """The marker last jumped to, if the position is still within 2 s of
    it (going back then starts from it, not from a marker the playback
    reached since); else None"""
    marker = interface.last_marker_jump
    if marker is None:
        return None
    since = abs(interface.controller.current_position - interface.last_marker_jump_time)
    return marker if since < 2.0 else None


class GlobalHotkeyHandler:
    """Handles global hotkeys that work across all modes

    Time: the six-key block above the arrows seeks (top row back, bottom
    row forward: Insert/Delete 1 s, Home/End 8 s, PageUp/PageDown 1 min;
    or Shift with F G H over V B N, see keyboard.py),
    Backspace plays backward, Tab/Shift+Tab go to markers, digits to the
    markers given those quick keys (b in the markers view), g to a marker
    number or a time, Ctrl+arrows change the playback speed.  The current track: volume, pan, mute, solo,
    automation at the current marker.
    """

    SEEKS = with_letters({'insert': -1.0, 'delete': +1.0, 'home': -8.0, 'end': +8.0,
                          'pageup': -60.0, 'pagedown': +60.0})
    # Repeat (r): the passage's lengths (, and .), seconds
    REPEAT_LENGTHS = [2.0, 3.0, 5.0, 8.0, 10.0, 15.0, 20.0, 30.0, 45.0, 60.0]

    def __init__(self, interface: 'MixLabInterface'):
        self.interface = interface
        self.repeat_idx = self.REPEAT_LENGTHS.index(10.0)
        # Build key binding lookup table
        self._key_bindings = {kb.key: kb for kb in self.get_key_bindings()}

    def get_key_bindings(self) -> List[KeyBinding]:
        """Return global hotkey bindings"""
        seek = [KeyBinding(key, lambda k: self._seek(self.SEEKS[k]),
                           f"{'Back' if delta < 0 else 'Forward'} "
                           f"{'1 minute' if abs(delta) == 60 else f'{abs(delta):g} s'}", "Time")
                for key, delta in self.SEEKS.items()]
        markers = [KeyBinding(str(n), lambda k: self._jump_to_key(int(k)),
                              "Go to the marker on quick key 0-9 (b in the markers view sets them)",
                              "Time")
                   for n in range(10)]
        return [
            KeyBinding(' ', lambda k: self._toggle_playback(), "Play/Pause", "Playback"),
            KeyBinding('backspace', lambda k: self._toggle_reverse(), "Play backward / forward again", "Playback"),
        ] + seek + [
            KeyBinding('tab', lambda k: self._next_marker(), "Next marker", "Time"),
            KeyBinding('s-tab', lambda k: self._prev_marker(), "Previous marker", "Time"),
        ] + markers + [
            KeyBinding('g', lambda k: self._goto(), "Go to a marker or a time, typed or chosen in the list", "Time"),
            KeyBinding('r', lambda k: self._toggle_repeat(),
                       "Repeat the passage just heard, over and over (again: play on); "
                       "the time keys move it", "Repeat"),
            # (ESC, where the screen does not take it, ends a repeat too:
            # not listed, r says it)
            KeyBinding('escape', lambda k: self._end_repeat(), "End the repeat", "Internal"),
            KeyBinding(',', lambda k: self._repeat_length(-1), "Repeat a shorter passage (its end kept)", "Repeat"),
            KeyBinding('.', lambda k: self._repeat_length(+1), "Repeat a longer passage (its end kept)", "Repeat"),
            KeyBinding('c-left', lambda k: speed_step(self.interface, -1), "Play slower", "Speed"),
            KeyBinding('c-right', lambda k: speed_step(self.interface, +1), "Play faster", "Speed"),
            KeyBinding('c-down', lambda k: speed_normal(self.interface), "Normal speed", "Speed"),
            KeyBinding('c-up', lambda k: speed_previous(self.interface), "Back to the previous speed", "Speed"),
            KeyBinding('s-left', lambda k: self._switch_view(-1),
                       "Previous view (tracks, markers, scenes, devices), leaving this screen", "Views"),
            KeyBinding('s-right', lambda k: self._switch_view(+1),
                       "Next view (tracks, markers, scenes, devices), leaving this screen", "Views"),
            KeyBinding(':', lambda k: self._command_mode(), "All actions and commands (type to filter)", "General"),
            KeyBinding('q', lambda k: self.interface.quit(), "Quit (refuses if there are unsaved changes)", "General"),
            KeyBinding('R', lambda k: self.interface.record_toggle(),
                       "Record a take from here: a new track with the current track's effects, "
                       "volume, pan and output; again or Space: stop", "Playback"),
            KeyBinding('P', lambda k: self._punch(),
                       "Punch in: record the passage from the marker reached to the next again, "
                       "in place, from 4 s before; Space or Shift+R stops; again meanwhile: "
                       "start over", "Playback"),
            KeyBinding('c-@', lambda k: self.interface.panic(),
                       "Stop everything at once: playback, recording, monitoring (a howl); the "
                       "probe, a repeat, playing backward and a changed speed end too",
                       "Playback"),
            KeyBinding('M', lambda k: self.interface.monitor_toggle(),
                       "Hear the input through a new monitor track with the current track's "
                       "effects, volume, pan and output (on a monitor track: off or on)",
                       "Playback"),
            KeyBinding('m', lambda k: self._mute_current_track(), "Mute/unmute current track", "Track Control"),
            KeyBinding('s', lambda k: self._solo_current_track(), "Solo/unsolo current track", "Track Control"),
            KeyBinding('p', lambda k: self.interface.toggle_probe() or True,
                       "Probe: hear the signal just before the effect selected (on a track or "
                       "its Output: its output) instead of the mix; it follows the selection; "
                       "again: the mix", "Track Control"),
            KeyBinding('=', lambda k: self._volume_up(), "Volume up (+1 dB)", "Track Control"),
            KeyBinding('+', lambda k: self._volume_up(), "Volume up (+1 dB)", "Track Control"),
            KeyBinding('-', lambda k: self._volume_down(), "Volume down (-1 dB)", "Track Control"),
            KeyBinding('j', lambda k: self._pan_left(), "Pan left (-5)", "Track Control"),
            KeyBinding('k', lambda k: self._pan_center(), "Pan to the centre", "Track Control"),
            KeyBinding('l', lambda k: self._pan_right(), "Pan right (+5)", "Track Control"),
            KeyBinding('A', lambda k: self._automate(), "Automate: the parameter adjusted or selected (else the volume or pan last changed) takes this value from the current marker", "Automation"),
            KeyBinding('L', lambda k: self._link_current(),
                       "Link the parameter adjusted or selected (else the volume or pan last changed) "
                       "with others: they move together (linked: the list of them, to change or "
                       "unlink)", "Automation"),
            KeyBinding('X', lambda k: automation_ui.remove_value(self.interface) or True, "Remove the value where edits go (Shift+E): the automation at its marker, a stretch's or a scene's", "Automation"),
            KeyBinding('U', lambda k: automation_ui.stretch(self.interface), "Stretch: the parameter adjusted or selected takes this value from the current marker until a marker", "Automation"),
            KeyBinding('S', lambda k: automation_ui.apply_scene(self.interface), "Apply a scene from the current marker until a marker (or a new one)", "Automation"),
            KeyBinding('c-z', lambda k: self.interface.undo(), "Undo the last change (yours or remote control's)", "Undo"),
            KeyBinding('c-y', lambda k: self.interface.redo(), "Redo the change undone", "Undo"),
            KeyBinding('E', lambda k: automation_ui.cycle_edit_target(self.interface), "Where edits go here: the stretch, its scene, the marker's automation, the base value (next)", "Automation"),
        ]

    # -- time -------------------------------------------------------------

    def _ready(self) -> bool:
        if not self.interface.project or not self.interface.project.tracks:
            self.interface.notice("No tracks loaded")
            return False
        return True

    def _seek(self, delta: float) -> bool:
        from .interface import format_time
        if not self._ready():
            return True
        controller = self.interface.controller
        if controller.repeating:
            start, end = controller.repeating
            self._repeat(start + delta, end + delta)
            if controller.repeating:
                # (gone there, as a seek does: see punch._again_there)
                controller.sought = controller.repeating[0]
            return True
        length = controller.get_length()
        position = max(0.0, controller.current_position + delta)
        if length:
            position = min(position, length)
        controller.seek(position)
        # (the cursor stays: the time is spoken, and seeks come in rows)
        self.interface.quiet_status(f"Seeked to {format_time(position)}")
        return True

    # -- repeat -----------------------------------------------------------

    @property
    def repeat_length(self) -> float:
        return self.REPEAT_LENGTHS[self.repeat_idx]

    def _repeat(self, start: float, end: float) -> bool:
        """Repeat [start, end), and say it (the cursor stays, as seeking)"""
        from .interface import format_time
        controller = self.interface.controller
        # (in the direction it plays; a passage repeated, paused, moved or
        # made longer stays paused)
        repeating = controller.repeating
        passage = controller.repeat_play(start, end,
                                         backward=bool(repeating and controller.is_reversing),
                                         play=not repeating or controller.is_playing)
        if passage is None:
            self.interface.notice(self.interface.controller.cannot_play())
            return True
        self.interface.quiet_status(self._repeat_text(passage))
        return True

    def _repeat_text(self, passage) -> str:
        from .interface import format_time
        start, end = passage
        paused = "" if self.interface.controller.is_playing else ", paused"
        return (f"Repeating (r to play on{paused}) {end - start:g} s: "
                f"{format_time(start)} to {format_time(end)}")

    def _toggle_repeat(self) -> bool:
        """The last repeat_length seconds heard (or before where it is
        stopped), over and over; again: play on from where it is"""
        if not self._ready():
            return True
        controller = self.interface.controller
        if controller.repeating:
            return self._end_repeat()
        end = controller.current_position
        return self._repeat(end - self.repeat_length, end)

    def _end_repeat(self) -> bool:
        """r (or ESC) in a passage repeated: playback goes on from where it
        is (paused: stays paused there)"""
        controller = self.interface.controller
        if not controller.repeating:
            return False
        controller.repeat_stop()
        self.interface.status_message = ("Repeat off: playing on" if controller.is_playing
                                          else "Repeat off")
        return True

    def _repeat_length(self, delta: int) -> bool:
        """A shorter or longer passage, its end kept (else for the next r)"""
        self.repeat_idx = max(0, min(len(self.REPEAT_LENGTHS) - 1, self.repeat_idx + delta))
        controller = self.interface.controller
        if controller.repeating:
            _, end = controller.repeating
            return self._repeat(end - self.repeat_length, end)
        self.interface.status_message = f"Repeat length {self.repeat_length:g} s (r repeats)"
        return True

    def _toggle_reverse(self) -> bool:
        if not self._ready():
            return True
        reverse = self.interface.controller.toggle_reverse()
        if reverse is None:
            self.interface.notice(self.interface.controller.cannot_play())
            return True
        self.interface.status_message = (("Playing backward" if reverse else "Playing forward")
                                         + self.interface.listening_note()
                                         + self.interface.monitor_note(reverse))
        return True

    def _next_marker(self) -> bool:
        if not self._ready():
            return True
        interface = self.interface
        position = interface.controller.current_position
        markers = sorted(interface.project.markers, key=lambda m: (m.time, m.number))
        # After the marker here (the one just jumped to, among several at
        # the same time), else the first one ahead
        here = interface.last_marker_jump
        if here not in markers:
            here = None
        if here is None or abs(here.time - position) > MARKER_TOLERANCE:
            here = interface.current_marker()
            if here is not None and abs(here.time - position) > MARKER_TOLERANCE:
                here = None
        if here in markers:
            following = markers[markers.index(here) + 1:]
        else:
            following = [m for m in markers if m.time > position + MARKER_TOLERANCE]
        marker = following[0] if following else None
        if not marker:
            self.interface.notice("No next marker")
            return True
        self.interface._jump_to_marker(marker)
        return True

    def _prev_marker(self) -> bool:
        """The marker before the current one; within 2 s of a marker just
        jumped to, the one before it (as a player's "previous")"""
        if not self._ready():
            return True
        interface = self.interface
        position = interface.controller.current_position
        if just_jumped_to(interface) is not None:
            position = interface.last_marker_jump_time
        marker = interface.project.get_prev_marker(position)
        if not marker:
            interface.notice("No previous marker")
            return True
        interface._jump_to_marker(marker)
        return True

    def _jump_to_key(self, key: int) -> bool:
        if not self._ready():
            return True
        marker = self.interface.project.marker_for_key(key)
        if not marker:
            self.interface.notice(f"No marker on key {key} "
                                  "(b in the markers view or a marker's screen sets one)")
            return True
        self.interface._jump_to_marker(marker)
        return True

    def _goto(self) -> bool:
        """g: to a marker or a time, typed or chosen in the list"""
        from .interface import format_time
        from .widgets.place import PlaceSelector
        ui = self.interface
        if not ui.project:
            ui.notice("No project loaded")
            return True

        def go(place):
            if place in ui.project.markers:
                ui._jump_to_marker(place)
                return
            ui.controller.seek(place.time)
            ui.status_message = f"Seeked to {format_time(place.time)}"

        def cancelled():
            ui.status_message = "Go to cancelled"
        ui.mode_manager.push_mode(PlaceSelector(ui, "Go to", go, cancelled,
                                                current=ui.current_marker()))
        return True

    def _switch_view(self, delta: int) -> bool:
        """Shift+Left/Right from a screen above a top view: the screens
        close, and the view before or after that one comes (the top
        views bind these keys themselves).  Not while typing or adjusting
        something."""
        from .control import busy_mode
        from .modes.top import TopView
        manager = self.interface.mode_manager
        if busy_mode(self.interface) is not None:
            self.interface.notice("Finish this first (Enter or ESC), then Shift+Left/Right")
            return True
        if not manager.mode_stack or not isinstance(manager.mode_stack[0], TopView):
            return False
        # (at either end: said, the screens left open)
        edge = manager.mode_stack[0].edge_text(delta)
        if edge is not None:
            self.interface.notice(edge)
            return True
        while len(manager.mode_stack) > 1:
            manager.pop_mode()
        return manager.current_mode._switch(delta)

    def handle_key(self, key: str) -> bool:
        """A global key: True if bound here"""
        from .logger import get_logger
        logger = get_logger()
        logger.debug("Global hotkey received: %r", key)

        binding = self._key_bindings.get(key)
        if binding:
            # (only False: not handled)
            return binding.handler(key) is not False
        return False

    def _punch(self) -> bool:
        from .punch import toggle
        toggle(self.interface)
        return True

    def _toggle_playback(self) -> bool:
        """Toggle play/pause"""
        if not self.interface.controller:
            return False

        controller = self.interface.controller
        if controller.recording is not None:
            # (recording: Space ends the take, and the playback)
            self.interface.record_toggle()
            return True
        if controller.is_playing:
            # (a passage repeated stays so: r leaves it)
            controller.pause(keep_repeat=True)
            from .interface import format_time
            # (the cursor stays: the header shows it, and it is spoken)
            if controller.repeating:
                self.interface.quiet_status(self._repeat_text(controller.repeating))
            else:
                self.interface.quiet_status(f"Paused at {format_time(controller.current_position)}")
        else:
            if controller.play():
                self.interface.quiet_status((self._repeat_text(controller.repeating)
                                             if controller.repeating else "Playing...")
                                            + self.interface.listening_note())
            else:
                self.interface.notice(controller.cannot_play())
        return True

    def _mute_current_track(self) -> bool:
        """Mute/unmute current track"""
        track = self._current_track()
        if not track:
            return True
        if track.is_mix:
            self.interface.notice("The master mix can't be muted (its volume can be turned down)")
            return True
        soloed = track.solo
        self.interface.controller.toggle_mute(track)
        status = "muted" if track.mute else "unmuted"
        if soloed:
            status = "solo removed, muted"
        self.interface.row_status(f"Track {track.name} {status}")
        return True

    def _solo_current_track(self) -> bool:
        """Solo/unsolo current track"""
        track = self._current_track()
        if not track:
            return True
        if track.is_mix:
            self.interface.notice("The master mix can't be soloed: it is every track")
            return True
        if self.interface.project.mix_fed(track):
            self.interface.notice(f"{track.name} can't be soloed: it gets the master mix, not "
                                  "in it")
            return True
        ctl = self.interface.controller
        if self.interface.probing:
            # (the solo in place of the probe; set first: the whole mix is
            # not heard between them)
            ctl.solo_track(track, True)
            self.interface.probing = False
            ctl.set_probe(None)
            self._say_solo(track, "soloed, the probe off", quiet=False)
            return True
        ctl.solo_track(track)
        self._say_solo(track, "soloed" if track.solo else "unsoloed")
        return True

    def _say_solo(self, track, status: str, quiet: bool = True):
        if track.mute:
            status += " (heard while soloed)" if track.solo else ", muted"
        if track.solo and track.is_monitor and not track.monitor:
            # (heard alone, as any soloed track, and it gives nothing)
            status += ": monitoring off, nothing heard (Shift+M turns it on)"
        text = f"Track {track.name} {status}"
        if quiet:
            self.interface.row_status(text)
        else:                   # (more than its row shows)
            self.interface.status_message = text

    def _linked(self, effect) -> str:
        """" (linked with ...)" when the parameter moves others too"""
        from .link_ui import linked_text
        text = linked_text(self.interface.project, effect.parameters[0]) if effect else None
        return f" ({text})" if text else ""

    def _current_track(self):
        track = self.interface._get_current_track()
        if track is None:
            self.interface.notice("No tracks loaded")
        return track

    def _adjust_volume(self, delta: float) -> bool:
        track = self._current_track()
        if not track:
            return True
        automation_ui.note_change(self.interface, track, track.volume_effect, track.volume_effect.parameters[0])
        track.volume = track.volume + delta
        self.interface.last_touched = 'volume'
        auto = self._controlling_marker(track.volume_effect) + self._linked(track.volume_effect)
        self.interface.row_status(f"{track.name}: volume {track.volume:+.1f} dB{auto}")
        return True

    def _set_pan(self, value: float, label: str = None) -> bool:
        track = self._current_track()
        if not track:
            return True
        automation_ui.note_change(self.interface, track, track.pan_effect, track.pan_effect.parameters[0])
        track.pan = max(0.0, min(100.0, value))
        self.interface.last_touched = 'pan'
        auto = self._controlling_marker(track.pan_effect) + self._linked(track.pan_effect)
        self.interface.row_status(f"{track.name}: pan {label or format_pan(track.pan)}{auto}")
        return True

    def _controlling_marker(self, effect) -> str:
        """Where a change of the effect's first parameter goes: " (marker
        N)", " (Talk at M15 only)"..., empty for the base value"""
        track = self._current_track()
        if not effect or not effect.parameters:
            return ""
        return self.interface.param_service.context(track, effect, effect.parameters[0]).where()

    def _volume_up(self) -> bool:
        return self._adjust_volume(+1.0)

    def _volume_down(self) -> bool:
        return self._adjust_volume(-1.0)

    def _pan_left(self) -> bool:
        track = self._current_track()
        return self._set_pan(track.pan - 5) if track else True

    def _pan_right(self) -> bool:
        track = self._current_track()
        return self._set_pan(track.pan + 5) if track else True

    def _pan_center(self) -> bool:
        return self._set_pan(50.0, "centered")

    def _command_mode(self) -> bool:
        from .modes.command import CommandMode
        self.interface.mode_manager.push_mode(CommandMode(self.interface))
        return True

    def _link_current(self) -> bool:
        from .link_ui import link_current
        if not self.interface.project:
            self.interface.notice("No project loaded")
            return True
        return link_current(self.interface)

    def _automate(self) -> bool:
        """Shift+A (automation_ui.automate)"""
        automation_ui.automate(self.interface)
        return True
