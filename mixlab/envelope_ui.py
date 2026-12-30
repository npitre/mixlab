# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Envelope sends from the keyboard: choosing what one moves, and :duck
(what they are: envelope_sends.py)"""

import math

from . import envelope_sends
from .envelope_sends import KIND, Moved


def new_effect(name: str = "Envelope send", **values):
    """An envelope send at its defaults, but for the values given (their
    names with _ for -)"""
    from .effects import effect_info
    from .project import Effect
    effect = Effect(KIND, name)
    info = effect_info(KIND)
    for p in info.params if info is not None else ():
        effect.add_parameter(p.name, values.get(p.name.replace("-", "_"), p.default))
    return effect


def _movable(effect) -> list:
    return [p for p in effect.parameters if not envelope_sends.fixed(effect, p)]


def _track_label(project, track) -> str:
    bus = project.folded_into(track)
    return track.name + (" (bus)" if track.is_bus and not track.pieced else "") \
        + (f", in {bus.name}" if bus is not None else "")


def choose(ui, track, title: str, chosen, current=None, effect=None, at=None):
    """What an envelope send of track moves: a track, then an effect of it,
    then a parameter (those that can be moved; not asked where there is one
    only); of its own track, the effects after it (effect: the envelope
    send, or at: the place it is to have).  chosen(Moved) is called, or chosen(None) for nothing (offered if
    there is a current one)."""
    from .widgets import selector
    from .link_ui import _value_text
    project = ui.project
    why = envelope_sends.refusal(project, track, None) if track.is_mix \
        or project.mix_fed(track) else ""
    if why:
        ui.notice(f"It can't move anything: {why}")
        return True
    def effects_of(dest):
        return [e for e in dest.effects if _movable(e)
                and not envelope_sends.behind(track, effect, Moved(dest, e, None), at)]

    # (those a folded bus gathers after the others: a track's pieces...)
    tracks = sorted((t for t in project.all_tracks()
                     if effects_of(t)
                     and not envelope_sends.refusal(project, track, t)),
                    key=lambda t: project.folded_into(t) is not None)
    if not tracks:
        ui.notice(f"Nothing to move: every other track feeds {track.name}, "
                  "and no effect after this one can be moved")
        return True
    unchanged = "Unchanged"

    def param_of(dest, effect):
        params = _movable(effect)
        if len(params) == 1:
            chosen(Moved(dest, effect, params[0]))
            return
        rows = [(f"{p.name} = {_value_text(effect, p, p._base_value)}"
                 + (" (current)" if current is not None and p is current.param else ""), p)
                for p in params]
        selector.choose(ui, f"{title}: which parameter of {effect.name}?", rows,
                        lambda p: chosen(Moved(dest, effect, p)), unchanged)

    def effect_of(dest):
        if dest is None:
            chosen(None)
            return
        effects = effects_of(dest)

        def label(e):
            inst = dest.instance_of(e)
            return (e.name + (f" {inst + 1}" if inst is not None else "")
                    + (" (current)" if current is not None and e is current.effect else ""))
        selector.choose(ui, f"{title}: which effect of {dest.name}?", [(label(e), e) for e in effects],
                        lambda e: param_of(dest, e), unchanged)

    rows = [("Nothing", None)] if current is not None else []
    rows += [(_track_label(project, t) + (" (this one)" if t is track else "")
              + (" (current)" if current is not None and t is current.track else ""), t)
             for t in tracks]
    selector.choose(ui, f"{title}: in which track?", rows, effect_of, unchanged)
    return True


def choose_again(ui, track, effect) -> bool:
    """An envelope send moves something else"""
    project = ui.project

    def chosen(what):
        depth = effect.get_parameter(envelope_sends.DEPTH)
        was = depth._base_value if depth is not None else 0.0
        try:
            envelope_sends.set_target(project, track, effect, what)
        except ValueError as e:
            ui.notice(str(e))
            return
        ui.controller.rebuild_track(track)
        text = f"moves {envelope_sends.name(what)}" if what is not None else "moves nothing"
        if depth is not None and was != depth._base_value:
            text += "; its Depth is in another unit: back to 0"
        ui.status_message = f"{effect.name}: {text}"
    return choose(ui, track, f"{effect.name} moves", chosen,
                  current=envelope_sends.target(project, effect), effect=effect)


def switch_linked(ui, track, effect, what) -> bool:
    """A parameter linked to the target moves with it, or stays still"""
    left = any(p is what.param for _, p in effect.not_moved)
    envelope_sends.leave_out(ui.project, effect, what, not left)
    ui.controller.apply_moves()
    ui.status_message = linked_line(ui.project, effect, what)
    return True


def linked_rows(project, effect) -> list:
    """The parameters linked to what an envelope send moves"""
    from .links import group_of
    what = envelope_sends.target(project, effect)
    group = group_of(project, what.param) if what is not None else None
    return [Moved(m.track, m.effect, m.param) for m in group.others(what.param)] \
        if group is not None else []


def linked_line(project, effect, what) -> str:
    """"Also moves: Guitar 2, Volume/Gain", "Does not move: ..." (and why,
    when it cannot)"""
    plan = envelope_sends.plans(project).get(id(effect), envelope_sends.NOTHING)
    text = envelope_sends.name(what)
    for m, why in plan.still:
        if m.param is what.param:
            return f"Does not move: {text}" + (f" ({why})" if why else "")
    return f"Also moves: {text}"


def heard(ui, track, effect) -> str:
    """The level heard and the movement now, "" if the engine moves nothing
    with it"""
    from .effects import param_info
    now = ui.controller.envelope_send(track, effect)
    if now is None:
        return ""
    peak, moved = now
    level = f"{20 * math.log10(peak):.1f} dB" if peak > 1e-5 else "silence"
    info = param_info(effect, envelope_sends.DEPTH)
    if info is not None and abs(moved) < (info.step or 1.0) / 10:
        moved = 0.0             # (no "-0.0")
    return f"Heard: {level}; moved by: {info.format(moved) if info else f'{moved:.2f}'}"


def value_now(ui, moving: dict, param, value: float) -> float:
    """A parameter's value as it is moved at the moment, given its own, and
    what moves each (envelope_sends.movers); its own when not playing"""
    by = moving.get(id(param))
    if not by or not ui.controller.is_playing:
        return value
    now = [(m, ui.controller.envelope_send(m.track, m.effect)) for m in by]
    return envelope_sends.moved_value([(m, r[1]) for m, r in now if r is not None], value)


def moved_text(ui, moving: dict, track, param, own: str, now: str) -> str:
    """"moved by Vocal Lead", then its own value where another is shown:
    "moved by Vocal Lead from 0.0 dB"; "" if nothing moves it"""
    by = envelope_sends.movers_text(moving, param, track)
    return f"{by} from {own}" if by and ui.controller.is_playing and own != now else by


# -- :duck -------------------------------------------------------------------

# What changes a sound's level or place only: lowered before one of them or
# after it, the sound is the same
_LEVELS = ("gain", "pan", "amplitude", "mono", "fade-in", "fade-out")
DUCK_DB, DUCK_AHEAD_MS = -4.0, 50.0
DUCKED = "Ducked volume"        # (the volume it adds where one is needed)


def _goes_to(project, track) -> list:
    """The buses a track's sound goes through by its output"""
    out = []
    bus = project.output_of(track)
    while bus is not None and not any(b is bus for b in out):
        out.append(bus)
        bus = project.output_of(bus)
    return out


def _volume_to_lower(project, dest):
    """The volume of a track that comes after its other effects (lowered
    before a compressor, the sound would be compressed less): (the effect,
    whether it is to be added)"""
    own = dest.volume_effect
    after = dest.effects[dest.effects.index(own) + 1:]
    if all(e.effect_id in _LEVELS for e in after):
        return own, False
    last = dest.effects[-1]
    if last.effect_id == "gain" and (last.name == DUCKED or any(
            e.moves is not None and e.moves[0] is last for _, e in envelope_sends.sends(project))):
        return last, False      # (added by another track's :duck, or one deleted since)
    from .project import Effect
    volume = Effect("gain", DUCKED)
    volume.add_parameter("gain-db", 0.0)
    volume.ensure_on()
    return volume, True


def duck(ui, track, done=None) -> bool:
    """:duck: another track or a bus lowered while this one is heard: an
    envelope send at the end of this one's chain, moving the other's volume.
    done(), once made."""
    from .widgets import selector
    project = ui.project
    if track is None:
        return True
    if track.is_mix or project.mix_fed(track):
        ui.notice(f"{track.name} can't lower anything: "
                  + envelope_sends.refusal(project, track, None))
        return True
    through = _goes_to(project, track)
    rows = []
    for t in sorted((t for t in project.tracks if t is not track),
                    key=lambda t: project.folded_into(t) is not None):
        bus = project.folded_into(t)
        if (bus is not None and bus.pieced) or envelope_sends.refusal(project, track, t):
            continue            # (a piece: its track is there)
        inside = any(t is b for b in through)
        rows.append((_track_label(project, t)
                     + (f" ({track.name} goes to it: both would be lowered)" if inside else ""), t))
    if not rows:
        ui.notice(f"No other track or bus to lower while {track.name} is heard")
        return True

    def chosen(dest):
        if any(dest is b for b in through):
            ui.notice(f"{track.name} goes to {dest.name}, and would be lowered too: send what "
                      "is to be lowered to a bus of its own first")
            return
        volume, new = _volume_to_lower(project, dest)
        effect = new_effect("Ducking", depth=DUCK_DB, ahead_ms=DUCK_AHEAD_MS)
        if new:
            dest.effects.append(volume)
        try:
            envelope_sends.set_target(project, track, effect,
                                      Moved(dest, volume, volume.parameters[0]))
        except ValueError as e:
            if new:
                dest.effects.remove(volume)
            ui.notice(str(e))
            return
        at = len(track.effects)
        if track.ends_with_volume:
            while at > 0 and track.effects[at - 1].is_builtin:
                at -= 1
        track.effects.insert(at, effect)
        track.current_effect_idx = at   # (its screen opens on it)
        if new:
            ui.controller.rebuild_track(dest)
        ui.controller.rebuild_track(track)
        if done is not None:
            done()
        ui.status_message = (f"{dest.name} goes down by {-DUCK_DB:g} dB while {track.name} is "
                             f"heard: set it in {track.name}'s Ducking effect")
    selector.choose(ui, f"Lower which while {track.name} is heard?", rows, chosen, "Unchanged")
    return True
