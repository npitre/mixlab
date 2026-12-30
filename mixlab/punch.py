# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Punch in and out: a passage of a track recorded again, in place
(docs/technical/RECORDING_DESIGN.md, Punch in and out)

A pass is a take recorded from a little before the passage, the track
silent over it (in the engine only: EngineController.set_punch).  Once
stopped, the passage is played from the take, as :comp does.
"""

from pathlib import Path
from typing import Optional

from . import pieces, pieces_ui
from .interface import format_time
from .project import new_take

PRE_ROLL = 4.0      # seconds played before the passage
SHORTEST = 0.1      # seconds: a passage recorded again
AROUND = 10.0       # seconds before a passage, from where one listens to it


def toggle(ui):
    """Shift+P: a pass over the passage from the marker reached to the
    next; during one, it is dropped and started over"""
    if ui.controller.recording is not None:
        _again(ui)
        return
    refusal = ui.take_refusal("Shift+P")
    if refusal:
        ui.notice(refusal)
        return
    track = ui._get_current_track()
    target = pieces_ui.owner(ui, track)
    if target is None:
        ui.notice("Select the track to record again: punch-in needs a track playing a file")
        return
    marker = _again_there(ui, target) or ui.current_marker()
    passage = pieces_ui._passage(ui, marker)
    if passage is None or pieces_ui._in_a_fade(ui, [target], *passage):
        return
    if passage[1] - passage[0] < SHORTEST:
        ui.notice(f"The next marker is only {1000 * (passage[1] - passage[0]):.0f} ms away: "
                  "too short a passage to record")
        return
    ui.last_punch = (target, marker)
    _start(ui, target, passage)


def _again_there(ui, target):
    """The marker of the last passage recorded, when Shift+P is to record it
    again: listened to since, from a little before it, and however far
    past its end, without a seek elsewhere (another marker is elsewhere;
    one that was only played past is not).  None: the passage is that of the marker reached, as for :comp."""
    track, marker = ui.last_punch or (None, None)
    markers = ui.project.markers
    if track is not target or marker not in markers:
        return None
    end = min((m for m in markers if m.time > marker.time + pieces.SAME_CUT),
              key=lambda m: m.time, default=None)
    if end is None:
        return None
    sought, position = ui.controller.sought, ui.controller.current_position
    at_another = any(abs(m.time - sought) < pieces.SAME_CUT < abs(m.time - marker.time)
                     for m in markers)
    around = marker.time - AROUND <= sought < end.time - pieces.SAME_CUT \
        and marker.time - AROUND <= position
    return marker if around and not at_another else None


def _start(ui, target, passage: tuple):
    """A pass: the playback from before the passage, recorded"""
    ctl = ui.controller
    changed = ui._play_plainly() + _hear_the_mix(ui, target)
    if ui.speed != 1.0:
        return                  # (said why: the take would hold nothing)
    ctl.pause()
    ctl.seek(max(0.0, passage[0] - PRE_ROLL))
    ui.punch = {"track": target, "passage": passage}
    ctl.set_punch(target, *passage)
    if not ui.start_take(target, changed):
        leave(ui)
        ctl.seek(passage[0])
        return
    ui.status_message = (f"Recording {target.name} again from {format_time(passage[0])} to "
                         f"{format_time(passage[1])}: Space stops, Shift+P starts over"
                         + ui._take_note)


def _hear_the_mix(ui, target) -> list:
    """The solo of a piece of the track off (the pass may take the piece
    out), and a probe that would let its old sound be heard: on a piece, or
    before the track's volume.  What changed, to say."""
    ctl, changed = ui.controller, []
    mine = pieces.pieces(ui.project, target, ctl._resolve_file) if pieces.is_pieced(target) else []
    soloed = ui._soloed()
    if any(p is soloed for p in mine):
        ctl.solo_track(soloed, False)
        changed.append("solo off")
    track, fx = ctl.probe or (None, 0)
    if any(p is track for p in mine) or \
            track is target and fx <= target.effects.index(target.volume_effect):
        ui.probing = False
        ctl.set_probe(None)
        changed.append("probe off")
    return changed


def _again(ui):
    """The pass under way dropped (its file stays), another started"""
    punch, ctl = ui.punch, ui.controller
    ctl.pause()
    try:
        ctl.stop_recording()
    except RuntimeError as e:
        from .logger import get_logger
        get_logger().warning(f"The pass dropped: {e}")
    ui.end_take()
    ui.recovery.take(None)
    _start(ui, punch["track"], punch["passage"])


def leave(ui):
    """The pass is over: the track heard over the passage again"""
    ui.punch = None
    ui.controller.set_punch(None)


def finish(ui, take: Optional[dict]):
    """A pass stopped: the passage played from the take, up to where it
    was stopped if that was sooner; back at its start"""
    from .modes.track import project_relative
    ctl, project = ui.controller, ui.project
    target, (start, end) = ui.punch["track"], ui.punch["passage"]
    # (still playing if the take ended by itself, its file refused)
    ctl.pause()
    leave(ui)
    _, on_row = ui.end_take()
    text = _place(ui, target, start, end, take, project_relative) if take else \
        "Nothing recorded: the input gave nothing while playing"
    # (a step now, before the take stops being under way for the recovery
    # file)
    ui.history.note(project, say=f"{target.name} recorded again from {format_time(start)}")
    ui.recovery.take(None)
    if on_row:
        ui.select_track(ui.shown_index(ui.index_of_track(target)))
    ui._follow_screen()
    ctl.seek(start)
    ui.status_message = text
    if take:
        recorded_to = take["start"] + take["frames"] / project.sample_rate
        ui.say_take_troubles(take, text, recorded_to)


def _place(ui, target, start: float, end: float, take: dict, relative) -> str:
    """The take put in place; what to say"""
    project = ui.project
    file = relative(project, str(take["path"]))
    recorded_to = take["start"] + take["frames"] / project.sample_rate
    fade = pieces.DEFAULT_LENGTH_MS / 1000
    # (stopped within the passage: the crossfade within what was recorded)
    until = min(end, recorded_to - fade / 2)
    if until - start < 2 * fade:
        return (f"{target.name} left as it was: stopped before {format_time(start)} "
                f"(the take is in {file})")
    kept = new_take(file, take["start"])
    if until < end and pieces_ui._in_a_fade(ui, [target], until):
        target.takes = target.takes + [kept]
        project.dirty = True
        return (f"{target.name} left as it was: stopped at {format_time(until)}, within a fade "
                "of a piece (:comp can play the take)")
    bus = pieces_ui._pieced(ui, target)
    piece = pieces.comp(project, bus, start, until, file, take["start"],
                        ui.controller._resolve_file)
    piece.takes = [kept]
    text = f"{bus.name}: {format_time(start)} to {format_time(until)} from {Path(file).name}"
    if until < end:
        text += ", stopped there"
    pieces_ui._done(ui, text)
    return ui.status_message
