# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Undo, redo and the history of changes

Every change to the project, the person's (any key) and remote control's,
is a step: the project as its file would hold it before and after
(Project.to_data, and the identity of its effects and markers, see
history_data).  The tracks' mutes are there, but changing them makes no
step (muting is a listening tool, not undone): a track deleted comes back
as it was.  One step is a mute, undone as any (Step.mutes): the
monitor track muted as the project opens.  Undo and redo restore one or the other; the history screen
goes back to any step.

A copy of the project is taken only when it changed: what changes it marks
it dirty, which counts a change (Project.generation).  The person's steps
are noticed after each key (ModeManager.process_key: after_key); remote
control records its own (control.py).  Repeated changes of one value
(= pressed five times) make one step, until another change, a pause of
MERGE_SECONDS, an undo or a save; back where it started, no step.  The
same value means the same one inside markers and scenes too (an
automation at a marker, a stretch: merge_paths).
Adding or removing things (effects, tracks, markers, automations,
stretches) never merges.

Restoring rebuilds the project from the step's data in place
(Project.from_data(reuse=...)): the tracks, effects, parameters, markers,
scenes and stretches still there stay the same objects, so the screens
showing them stay, and the engine is given only what differs
(sync_engine): a value undone is a new value, without reloading or a gap.

A change made after going back keeps the steps undone: going back
becomes a step of its own ("back 2 steps", from the latest state to the
one gone back to, by whoever went back), then the change; undoing walks
back through all of it.  Nothing is lost.  The steps a going back undid
are not in force (History.in_force: remote control undoes its own).

Undo is refused while a screen holds an edit that Escape would put back
(a value being adjusted, markers being tuned, text being typed): what it
would put back may no longer be there (MixLabInterface.editing).
"""

import copy
import os
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from .effects import format_value

DEPTH = 200
MERGE_SECONDS = 5.0
YOU = "you"


# Merged when changed again soon (see History.note): values, not lists
MERGEABLE = {'param', 'enabled', 'track', 'marker', 'scene', 'project'}
# (the end of a path (merge_paths) to a list that grew or shrank: an
# automation, a stretch added or removed, never merged)
RESIZED = '+/-'


def history_data(project) -> dict:
    """What a step holds: the project as its file would, each track,
    effect and marker given its identity (uid: not in the file), so that
    restoring gives each its own object back, even among effects of the
    same name, markers renumbered or a track given a deleted one's id"""
    from .project import uid_of
    data = project.to_data()
    tracks = {t.track_id: t for t in project.all_tracks()}
    for entry in data.get('tracks', []):
        track = tracks.get(entry.get('track_id'))
        if track is not None:
            entry['uid'] = uid_of(track)
        for effect, e in zip(track.effects if track else [], entry.get('effects') or []):
            e['uid'] = uid_of(effect)
    for marker, m in zip(project.markers, data.get('markers', [])):
        m['uid'] = uid_of(marker)
    return data


def _without_mutes(data: dict) -> dict:
    """data as compared: the mutes left out"""
    return dict(data, tracks=[{k: v for k, v in t.items() if k != 'mute'}
                              for t in data.get('tracks', [])])


def same_state(a: dict, b: dict) -> bool:
    """Whether a and b differ by mutes at most"""
    return a == b or _without_mutes(a) == _without_mutes(b)


class Step:
    """One change: the project before and after, who made it, what it was"""

    def __init__(self, who: str, before: dict, after: dict, say: Optional[str] = None,
                 back_to: Optional[int] = None):
        self.who = who
        self.before, self.after = before, after
        self.when = time.time()          # the last change in it
        self.paths = merge_paths(before, after)
        self.said = say                  # (remote control, going back: its words)
        # Going back: to the state after this many steps (counted from
        # the first ever, trimmed ones included)
        self.back_to = back_to
        # Whether the mutes it changed are undone and redone with it
        self.mutes = False

    @property
    def say(self) -> str:
        return self.said or describe(self.before, self.after)

    def line(self) -> str:
        return f"{self.who}, {time.strftime('%H:%M', time.localtime(self.when))}: {self.say}"


class History:
    """The steps, oldest first; position: how many are in force (the ones
    after it are undone, for redo)"""

    def __init__(self):
        self.steps: List[Step] = []
        self.position = 0
        # Called with the current state whenever it changes (the recovery
        # file's writer: recovery.py)
        self.on_change = None
        self.current: Optional[dict] = None  # the project as the last step left it
        self.saved: Optional[dict] = None    # as last saved (to_data: mutes too)
        self.generation = None
        self.trimmed = 0                     # steps dropped at the start (DEPTH)
        self.mover = YOU                     # who undid, redid or went back last

    @property
    def current(self) -> Optional[dict]:
        return self._current

    @current.setter
    def current(self, data: Optional[dict]):
        self._current = data
        if data is not None and self.on_change is not None:
            self.on_change(data)

    def reset(self, project):
        """A project loaded: no history"""
        self.steps, self.position, self.trimmed = [], 0, 0
        self.current = history_data(project) if project is not None else None
        self.saved = project.to_data() if project is not None else None
        self.generation = project.generation if project is not None else None

    def opened_muted(self, project, track):
        """A project just loaded, its track muted by the loading: the
        first step, undone to the project as its file has it"""
        from .project import uid_of
        self.reset(project)
        uid = uid_of(track)
        before = dict(self.current, tracks=[
            dict(t, mute=False) if t.get('uid') == uid else t for t in self.current['tracks']])
        step = Step(YOU, before, self.current, f"{track.name} muted at start")
        step.mutes = True
        self._append(step)
        self.saved = dict(self.saved, tracks=[
            dict(t, mute=False) if t.get('track_id') == track.track_id else t
            for t in self.saved['tracks']])

    def mark_saved(self, project, old_dir: Optional[Path] = None):
        """Saved (save-as may have changed the tracks' paths: no step).  The
        next change starts a step of its own (the state saved can be gone
        back to).  old_dir: the directory saved from, when another: the
        relative track paths of every step are made relative to the new
        one, as saving did to the tracks'"""
        new_dir = project.filepath.parent if project.filepath else None
        if old_dir is not None and new_dir is not None and Path(old_dir) != new_dir:
            self._rebase(Path(old_dir), new_dir)
        # (named by its first save: a name undo does not take back)
        from .project import UNTITLED
        for step in self.steps:
            for data in (step.before, step.after):
                if data['project'].get('name') == UNTITLED:
                    data['project']['name'] = project.name
        self.saved = project.to_data()
        self.current = history_data(project)
        self.generation = project.generation
        self.seal()

    def _rebase(self, old_dir: Path, new_dir: Path):
        seen = set()
        for step in self.steps:
            for data in (step.before, step.after):
                if id(data) in seen:
                    continue
                seen.add(id(data))
                for track in data.get('tracks', []):
                    # (its file, and its takes' files, as saving makes them)
                    for entry in [track] + list(track.get('takes') or []):
                        f = entry.get('file')
                        if f and not Path(f).is_absolute():
                            entry['file'] = os.path.relpath(old_dir / f, new_dir)

    def note(self, project, who: str = YOU, say: Optional[str] = None) -> Optional[Step]:
        """After a change may have happened: a new step if the project
        changed since the last (None if not)"""
        if project is None or self.current is None:
            return None
        if project.generation == self.generation:
            return None
        self.generation = project.generation
        now = history_data(project)
        if same_state(now, self.current):
            # (a mute: no step, but what a track deleted comes back as;
            # a solo, not saved, or a mute put back: unsaved only if the
            # file would differ)
            # (unsaved or not first: what on_change is told goes with it)
            project.dirty = project.to_data() != self.saved
            self.current = now
            self.generation = project.generation
            return None
        before, self.current = self.current, now
        top = self.steps[self.position - 1] if self.position else None
        if (who == YOU and say is None and top is not None and top.who == YOU
                and top.said is None and top.back_to is None
                and self.position == len(self.steps)
                and len(top.paths) == 1 and top.paths[0][0] in MERGEABLE
                and top.paths[0][-1] != RESIZED
                and top.paths == merge_paths(before, now)
                and time.time() - top.when < MERGE_SECONDS):
            top.after = now
            top.when = time.time()
            if same_state(top.before, top.after):
                # (back where it started: no step, and unsaved only if
                # it was before)
                self.steps.pop()
                self.position -= 1
                project.dirty = project.to_data() != self.saved
                self.generation = project.generation
                return None
            return top
        return self._add(Step(who, before, now, say), before)

    def _add(self, step: Step, before: dict) -> Step:
        """A step after the one gone back to, if any"""
        if self.position < len(self.steps):
            # (back in time: going back becomes a step, nothing is dropped)
            back = len(self.steps) - self.position
            self._append(Step(self.mover, self.steps[-1].after, before,
                              f"back {back} step{'s' if back > 1 else ''}",
                              back_to=self.trimmed + self.position))
        self._append(step)
        return step

    def monitors_off(self, before: dict, uids) -> dict:
        """Monitor tracks turned off while a screen is to put the project
        back as in `before`: a step of its own, without what the screen
        changed since.  Returns before, with them off."""
        after = dict(before, tracks=[dict(t, monitor='off') if t.get('uid') in uids else t
                                     for t in before['tracks']])
        self._add(Step(YOU, before, after), before)
        self.current = after
        self.generation = None      # (what the screen changed: still to note)
        return after

    def in_force(self, position: Optional[int] = None) -> List[int]:
        """The steps whose changes are in force after the first position
        steps (default: now), oldest first: not those a going back undid,
        nor the going back steps themselves"""
        i = self.position if position is None else position
        out = []
        while i > 0:
            step = self.steps[i - 1]
            if step.back_to is not None:
                i = step.back_to - self.trimmed
            else:
                out.append(i - 1)
                i -= 1
        return out[::-1]

    def _append(self, step: Step):
        self.steps.append(step)
        if len(self.steps) > DEPTH:
            extra = len(self.steps) - DEPTH
            del self.steps[:extra]
            self.trimmed += extra
        self.position = len(self.steps)

    def seal(self):
        """The next change starts a step of its own"""
        if self.position:
            self.steps[self.position - 1].when = 0.0


def _mutes_between(steps: List[Step], back: bool) -> Dict[int, bool]:
    """The mutes that undoing (back) or redoing steps gives, by track
    identity: those changed by the steps that undo them (Step.mutes)"""
    out = {}
    for step in reversed(steps) if back else steps:
        if step.mutes:
            was = {t.get('uid'): t.get('mute', False) for t in step.before['tracks']}
            now = {t.get('uid'): t.get('mute', False) for t in step.after['tracks']}
            out.update({uid: (was if back else now)[uid] for uid in was.keys() & now.keys()
                        if uid is not None and was[uid] != now[uid]})
    return out


def restore(ui, data: dict, mutes: Optional[Dict[int, bool]] = None):
    """The project becomes data, in place (see the module's docstring).
    Raises ValueError, the project untouched, if data cannot be loaded or
    the engine refuses it (a track's file gone since): the project is put
    back as it was, and the engine with it.  mutes: those that change too,
    by track identity (_mutes_between)."""
    from .project import Project
    project = ui.project
    # (a project never saved: relative paths from the current directory,
    # as the engine takes them; the project keeps no file name)
    path = project.filepath or Path.cwd() / "untitled.mixlab"
    # Loaded aside first: reusing the objects changes them as it goes, so
    # a failure half way would leave the project half replaced
    try:
        Project.from_data(copy.deepcopy(data), path)
    except Exception as e:
        raise ValueError(f"cannot restore that state: {e}") from e
    was, track_idx = history_data(project), ui.current_track_idx
    engine = engine_state(ui)
    opened = ui.controller.open_files()
    _rebuild(ui, data, path)
    # (a file gone since: its track silent, rather than that state lost)
    ui.controller.note_missing([t.file for t in project.file_tracks], opened)
    muted = [(t, t.mute) for t in project.tracks if t.__dict__.get('_uid') in (mutes or {})]
    for track, _ in muted:
        track.mute = mutes[track._uid]
    try:
        sync_engine(ui, engine)
    except Exception as e:
        engine = engine_state(ui)
        _rebuild(ui, was, path)
        for track, mute in muted:
            track.mute = mute
        ui.current_track_idx = track_idx
        sync_engine(ui, engine)
        raise ValueError(f"the engine refused that state: {e}") from e
    history = ui.history
    # (unsaved or not first: what on_change is told goes with it)
    project.dirty = project.to_data() != history.saved
    history.current = history_data(project)
    history.generation = project.generation
    ui.mode_manager.drop_gone(announce=False)


def _rebuild(ui, data: dict, path: Path):
    """The project made data, its objects reused (data loads: restore
    checked)"""
    from .effects import align_parameters
    from .project import Project
    from .services import rebuild_parameter_envelope
    project = ui.project
    new = Project.from_data(copy.deepcopy(data), path, reuse=project)
    # (all that the file holds: export too, its markers those of data)
    for name in ('name', 'sample_rate', 'format', 'default_automation_step_ramp', 'tracks',
                 'mix_track', 'markers', 'scenes', 'stretches', 'links', 'point_side',
                 'entry_default', 'exit_default', 'export'):
        setattr(project, name, getattr(new, name))
    for track in project.all_tracks():
        track._project = project
        for effect in track.effects:
            # (the engine takes parameters by position: in the plugin's
            # order, as loading puts them, whatever order data has)
            align_parameters(effect)
            for param in effect.parameters:
                rebuild_parameter_envelope(param, project)
    ui.pending = {}         # (values kept for Shift+A: of the state left)
    if ui.current_track_idx != ui.MIX and ui.current_track_idx >= len(project.tracks):
        ui.current_track_idx = len(project.tracks) - 1 if project.tracks else ui.MIX


def undo(ui, who: str = YOU) -> Optional[Step]:
    history = ui.history
    if not history.position:
        return None
    step = history.steps[history.position - 1]
    restore(ui, step.before, _mutes_between([step], back=True))
    history.position -= 1
    history.mover = who
    history.seal()
    return step


def redo(ui, who: str = YOU) -> Optional[Step]:
    history = ui.history
    if history.position >= len(history.steps):
        return None
    step = history.steps[history.position]
    restore(ui, step.after, _mutes_between([step], back=False))
    history.position += 1
    history.mover = who
    history.seal()
    return step


def go_to(ui, position: int, who: str = YOU) -> int:
    """The state after the first position steps (0: before them all):
    how many steps were undone (negative) or redone"""
    history = ui.history
    position = max(0, min(position, len(history.steps)))
    moved = position - history.position
    if moved:
        data = history.steps[position - 1].after if position else history.steps[0].before
        crossed = history.steps[min(position, history.position):max(position, history.position)]
        restore(ui, data, _mutes_between(crossed, back=moved < 0))
        history.position = position
        history.mover = who
        history.seal()
    return moved


# ----------------------------------------------------------------------
# What changed
# ----------------------------------------------------------------------

def _tracks(data) -> Dict[int, dict]:
    return {t.get('track_id'): t for t in data.get('tracks', []) if isinstance(t, dict)}


def _effects(track: dict) -> list:
    return track.get('effects') or []


def _params(effect: dict) -> Dict[str, float]:
    out = {}
    for p in effect.get('parameters') or []:
        if isinstance(p, dict):
            out.update(p)
    return out


def _named(tracks: dict, value, tid=None):
    """Data that names effects (a target, a marker's automations, a scene's
    values, links...), each named by its identity: its number among those of
    its kind changes as others come and go"""
    if isinstance(value, list):
        # (values the same on several tracks are written once for them all:
        # apart here, as they may be grouped otherwise after)
        return sorted((named for v in value for named in (
            [{**{k: x for k, x in v.items() if k != 'effects'}, 'track_id': t,
              'effects': [_named(tracks, e, t)]}
             for t in (v['track_id'] if isinstance(v['track_id'], list) else [v['track_id']])
             for e in v['effects']]
            if isinstance(v, dict) and v.get('effects') and 'track_id' in v
            else [_named(tracks, v, tid)])), key=repr)
    if not isinstance(value, dict):
        return value
    tid = value.get('track_id', tid)        # (of those inside it too)
    out = {k: _named(tracks, v, tid) for k, v in value.items()}
    if 'effect_id' in value:
        same = [e for e in _effects(tracks.get(tid, {}))
                if e.get('effect_id') == value['effect_id']]
        at = out.pop('instance', None) or 0
        out['uid'] = same[at].get('uid') if at < len(same) else at
    return out


def changed_paths(before: dict, after: dict) -> List[Tuple]:
    """What differs, as paths: ('param', track id, effect index, name),
    ('enabled', track id, effect index), ('bus', track id, effect index),
    ('moves', track id, effect index), ('effects', track id),
    ('track', id, field), ('tracks',), ('marker', index, field),
    ('markers',), ('scene', name), ('scenes',), ('links',),
    ('project', key).  Mutes are not changes."""
    paths = []
    tb, ta = _tracks(before), _tracks(after)
    if [(k, t.get('uid')) for k, t in tb.items()] != [(k, t.get('uid')) for k, t in ta.items()]:
        paths.append(('tracks',))
    for tid in ta:
        if tid not in tb or tb[tid].get('uid') != ta[tid].get('uid'):
            continue
        b, a = tb[tid], ta[tid]
        for key in sorted(set(b) | set(a)):
            if key in ('effects', 'mute') or b.get(key) == a.get(key):
                continue
            paths.append(('track', tid, key))
        eb, ea = _effects(b), _effects(a)
        if [(e.get('effect_id'), e.get('name'), e.get('uid')) for e in eb] != \
                [(e.get('effect_id'), e.get('name'), e.get('uid')) for e in ea]:
            paths.append(('effects', tid))
            continue
        for i, (x, y) in enumerate(zip(eb, ea)):
            if x.get('enabled', True) != y.get('enabled', True):
                paths.append(('enabled', tid, i))
            px, py = _params(x), _params(y)
            for name in py:
                if px.get(name) != py[name]:
                    paths.append(('param', tid, i, name))
            # (where a send sends, what an envelope send moves)
            for key in ('bus', 'sidechain', 'target', 'not_moved'):
                if _named(tb, x.get(key)) != _named(ta, y.get(key)):
                    paths.append(('bus' if key in ('bus', 'sidechain') else 'moves', tid, i))
                    break
    mb, ma = before.get('markers', []), after.get('markers', [])
    if [m.get('uid') for m in mb] != [m.get('uid') for m in ma]:
        paths.append(('markers',))
    else:
        for i, (x, y) in enumerate(zip(mb, ma)):
            for key in sorted(set(x) | set(y)):
                if x.get(key) != y.get(key) and _named(tb, x.get(key)) != _named(ta, y.get(key)):
                    paths.append(('marker', i, key))
    sb, sa = before.get('scenes') or [], after.get('scenes') or []
    if [s.get('name') for s in sb] != [s.get('name') for s in sa]:
        paths.append(('scenes',))
    else:
        paths.extend(('scene', y.get('name')) for x, y in zip(sb, sa)
                     if x != y and _named(tb, x) != _named(ta, y))
    if before.get('links') != after.get('links') \
            and _named(tb, before.get('links')) != _named(ta, after.get('links')):
        paths.append(('links',))
    pb, pa = before.get('project', {}), after.get('project', {})
    for key in sorted(set(pb) | set(pa)):
        if key != 'current_position' and pb.get(key) != pa.get(key):
            paths.append(('project', key))
    return paths


def _leaves(x, y, path: Tuple) -> List[Tuple]:
    """Where x and y differ, as paths below path: into dicts by key and
    into lists of the same length by index, down to the values"""
    if x == y:
        return []
    if isinstance(x, dict) and isinstance(y, dict):
        return [p for key in sorted(set(x) | set(y), key=str)
                for p in _leaves(x.get(key), y.get(key), path + (key,))]
    if isinstance(x, list) and isinstance(y, list):
        if len(x) == len(y):
            return [p for i, (a, b) in enumerate(zip(x, y)) for p in _leaves(a, b, path + (i,))]
        return [path + (RESIZED,)]
    return [path]


def merge_paths(before: dict, after: dict) -> List[Tuple]:
    """changed_paths, down to the values that differ inside markers,
    scenes, tracks and the project's settings (an automation at a
    marker, a stretch, a scene's value): two changes merge only if they
    change the same value"""
    out = []
    tb, ta = _tracks(before), _tracks(after)
    scenes = lambda data: {s.get('name'): s for s in data.get('scenes') or []}  # noqa: E731
    for path in changed_paths(before, after):
        kind = path[0]
        if kind == 'marker':
            _, i, key = path
            x, y = before['markers'][i].get(key), after['markers'][i].get(key)
        elif kind == 'scene':
            x, y = scenes(before).get(path[1]), scenes(after).get(path[1])
        elif kind == 'track':
            _, tid, key = path
            x, y = tb[tid].get(key), ta[tid].get(key)
        elif kind == 'project':
            x, y = before.get('project', {}).get(path[1]), after.get('project', {}).get(path[1])
        else:
            out.append(path)
            continue
        out.extend(_leaves(x, y, path))
    return out


def _number(value) -> str:
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)


def _marker_name(marker: dict) -> str:
    return f"marker {marker.get('number')} ({marker.get('name')})"


def describe(before: dict, after: dict) -> str:
    """What changed from before to after, in words ("Bass: Volume/Gain
    gain-db 10.2 -> 12.2"): the first two changes, and how many more"""
    tb, ta = _tracks(before), _tracks(after)
    words = []
    for path in changed_paths(before, after):
        kind = path[0]
        if kind == 'param':
            _, tid, i, name = path
            track = ta[tid]
            effect = _effects(track)[i]
            old = _params(_effects(tb[tid])[i]).get(name)
            new = _params(effect)[name]
            kind_id = effect.get('effect_id', '')
            # (an effect of one parameter: its name says what it is)
            label = effect.get('name') if len(_params(effect)) == 1 else f"{effect.get('name')} {name}"
            words.append(f"{track.get('description')}: {label} "
                         f"{format_value(kind_id, name, old) if old is not None else '?'} -> "
                         f"{format_value(kind_id, name, new)}")
        elif kind == 'enabled':
            _, tid, i = path
            effect = _effects(ta[tid])[i]
            state = "on" if effect.get('enabled', True) else "bypassed"
            words.append(f"{ta[tid].get('description')}: {effect.get('name')} {state}")
        elif kind == 'bus':
            _, tid, i = path
            effect = _effects(ta[tid])[i]
            to = ta.get(effect.get('bus'), {}).get('description', 'nowhere')
            side = effect.get('sidechain')
            if side:
                to = (f"the sidechain of {ta.get(side.get('track_id'), {}).get('description')}, "
                      f"{side.get('effect_id')}")
            words.append(f"{ta[tid].get('description')}: {effect.get('name')} to {to}")
        elif kind == 'moves':
            _, tid, i = path
            effect = _effects(ta[tid])[i]
            what = effect.get('target') or {}
            to = ta.get(what.get('track_id'), {}).get('description')
            words.append(f"{ta[tid].get('description')}: {effect.get('name')} moves "
                         + (f"{to}, {what.get('effect_id')} {what.get('param')}" if to else "nothing"))
        elif kind == 'effects':
            tid = path[1]
            old = [e.get('name') for e in _effects(tb[tid])]
            new = [e.get('name') for e in _effects(ta[tid])]
            added = [n for n in new if n not in old]
            removed = [n for n in old if n not in new]
            what = ", ".join([f"{n} added" for n in added] + [f"{n} removed" for n in removed])
            words.append(f"{ta[tid].get('description')}: {what or 'effects reordered'}")
        elif kind == 'track':
            _, tid, field = path
            old, new = tb[tid].get(field), ta[tid].get(field)
            name = tb[tid].get('description')
            if field == 'description':
                words.append(f"{name}: renamed {new}")
            elif field == 'file':
                words.append(f"{name}: file {old} -> {new}")
            elif field == 'offset':
                words.append(f"{name}: offset {old or 0:+.3f} -> {new or 0:+.3f} s")
            else:
                words.append(f"{name}: {field} {_number(old)} -> {_number(new)}")
        elif kind == 'tracks':
            # (by identity too: a track given a deleted one's id is another)
            kb = {(k, t.get('uid')) for k, t in tb.items()}
            ka = {(k, t.get('uid')) for k, t in ta.items()}
            added = [t.get('description') for k, t in ta.items() if (k, t.get('uid')) not in kb]
            removed = [t.get('description') for k, t in tb.items() if (k, t.get('uid')) not in ka]
            what = [f"track {n} added" for n in added] + [f"track {n} removed" for n in removed]
            words.append(", ".join(what) or "tracks reordered")
        elif kind == 'marker':
            _, i, field = path
            x, y = before['markers'][i], after['markers'][i]
            if field == 'time':
                words.append(f"{_marker_name(y)} moved {x.get('time', 0):.3f} -> "
                             f"{y.get('time', 0):.3f} s")
            elif field == 'name':
                words.append(f"marker {y.get('number')} renamed {y.get('name')}")
            elif field == 'key':
                words.append(f"{_marker_name(y)}: quick key {y.get('key')}")
            else:
                words.append(f"{_marker_name(y)}: {field} changed")
        elif kind == 'markers':
            mb = {m.get('uid'): m for m in before.get('markers', [])}
            ma = {m.get('uid'): m for m in after.get('markers', [])}
            if None in mb or None in ma:
                # (no identities: by name and time)
                mb = {(m.get('name'), m.get('time')): m for m in before.get('markers', [])}
                ma = {(m.get('name'), m.get('time')): m for m in after.get('markers', [])}
            when = lambda m: m.get('time') or 0  # noqa: E731
            what = ([f"marker {m.get('name')} added" for k, m in sorted(ma.items(), key=lambda x: when(x[1]))
                     if k not in mb]
                    + [f"marker {m.get('name')} removed" for k, m in sorted(mb.items(), key=lambda x: when(x[1]))
                       if k not in ma]
                    + [f"{_marker_name(m)} moved {mb[k].get('time', 0):.3f} -> {m.get('time', 0):.3f} s"
                       for k, m in ma.items() if k in mb and mb[k].get('time') != m.get('time')])
            words.append(", ".join(what) or "markers changed")
        elif kind == 'scene':
            words.append(f"scene {path[1]} changed")
        elif kind == 'scenes':
            words.append("scenes changed")
        elif kind == 'links':
            words.append("links changed")
        elif kind == 'project' and path[1] == 'sample_rate':
            words.append(f"sample rate {before.get('project', {}).get('sample_rate')} -> "
                         f"{after.get('project', {}).get('sample_rate')} Hz")
        elif kind == 'project' and path[1] == 'name':
            words.append(f"project named {after.get('project', {}).get('name')}")
        elif kind == 'project':
            words.append(f"{str(path[1]).replace('_', ' ')} changed")
    if not words:
        return "no visible change"
    more = len(words) - 2
    return "; ".join(words[:2]) + (f" (and {more} more)" if more > 0 else "")


# ----------------------------------------------------------------------
# The engine: given what changed only
# ----------------------------------------------------------------------

def engine_state(ui):
    """What the engine was given: tracks, their effects, mutes"""
    ctl = ui.controller
    project = ui.project
    return {
        # (a track given another file is loaded again too)
        'tracks': [(t, t.file) for t in project.tracks],
        'effects': {t: [(e, e.effect_id, bool(e.enabled), len(e.parameters), e.target_id,
                         e.moves)
                        for e in t.effects]
                    for t in project.all_tracks()},
        'params': {t: ctl._effect_specs(t) for t in project.all_tracks()},
        'mutes': [(t.mute, t.solo) for t in project.tracks],
        'offsets': [t.offset for t in project.tracks],
        'outputs': [(t, t.output_id, t.output_device, t.output_stem, t.output_nowhere)
                    for t in project.tracks],
        'master': project.mix_track.output_device,
        'monitors': [(t, t.monitor, t.input) for t in project.monitor_tracks],
    }


def sync_engine(ui, before):
    """Give the engine what changed since before (engine_state)"""
    ctl = ui.controller
    if ctl.engine is None:
        return
    if ctl.engine.sample_rate != ui.project.sample_rate:
        # (the rate changed: an engine made anew at it, given everything)
        ctl.set_sample_rate(ui.project.sample_rate)
        return
    now = engine_state(ui)
    # (the tracks given anew, everything with them but the master mix's
    # device, which is looked at below either way)
    given = False
    if now['monitors'] != before.get('monitors'):
        # (a monitor track turned on or off: its input taken or let go)
        on = ctl.monitoring()
        try:
            if on is not None:
                ctl.set_monitor(on, True)
            else:
                ctl._load_tracks()
                ctl.let_input_go()
        except RuntimeError as e:
            from .logger import get_logger
            what = f"Monitoring {on.name}" if on is not None else "Ending the monitoring"
            get_logger().error(f"{what}: {e}")
        given = True
    elif now['tracks'] != before['tracks']:
        ctl._load_tracks()
        given = True
    if not given:
        for track in ui.project.all_tracks():
            if now['effects'][track] != before['effects'].get(track):
                ctl.rebuild_track(track)
            elif now['params'][track] != before['params'].get(track):
                for effect in track.effects:
                    for param in effect.parameters:
                        ctl.apply_param(track, effect, param)
        if now['mutes'] != before['mutes']:
            ctl._update_muting()
        if now['offsets'] != before.get('offsets'):
            ctl.reload_tracks()
    if now['master'] != before.get('master'):
        try:
            ctl._switch_master(ctl.master_target())
        except RuntimeError as e:
            from .logger import get_logger
            get_logger().error(f"The master mix's device: {e}")
    if not given and now['outputs'] != before.get('outputs'):
        ctl.apply_routing()
    # (what is linked, or left out, may have changed alone)
    ctl.apply_moves()
