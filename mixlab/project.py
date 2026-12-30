# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Project and Track models for MixLab, and the project file they are
saved to and loaded from (Project.save, Project.to_data, Project.from_data).

The file's format is described in docs/technical/PROJECT_FORMAT.md, whose example
tests/test_project_format.py checks against what save writes.  A change
to what the file holds goes there too.
"""

import datetime
import functools
import itertools
import math
import os
import shutil
from pathlib import Path
from typing import List, Optional, Tuple, Union
import yaml

from .effects import canonical_id
from .layers import POINT_SIDES, LayerValue, Ramp, Scene, Stretch


UNTITLED = "Untitled"       # a project's name until it has one

# Custom list class that hints to YAML to use flow style (inline: [1, 2, 3])
def backups(path: Path) -> List[Tuple[int, Path]]:
    """The kept generations of a project file (<name>.~N~), oldest first"""
    path = Path(path)
    found = []
    prefix = path.name + '.~'
    try:
        names = os.listdir(path.parent)
    except OSError:
        return []
    for name in names:
        if name.startswith(prefix) and name.endswith('~') and name[len(prefix):-1].isdigit():
            found.append((int(name[len(prefix):-1]), path.parent / name))
    return sorted(found)


def next_backup(path: Path) -> Path:
    """Where saving keeps the previous file: <name>.~N~, N the next
    generation"""
    kept = backups(path)
    n = kept[-1][0] + 1 if kept else 1
    return Path(path).parent / f"{Path(path).name}.~{n}~"


class FlowList(list):
    pass

def flow_list_representer(dumper, data):
    return dumper.represent_sequence('tag:yaml.org,2002:seq', data, flow_style=True)

yaml.add_representer(FlowList, flow_list_representer)


def parameter_name(key):
    """A parameter's name as a file gives it: On without quotes, written
    by hand, is true to YAML"""
    return ON if key is True else key


class EffectParameter:
    """Parameter for an effect

    NOTE: All parameters are currently stored as float values, even though
    semantically they may represent:
    - Boolean flags (e.g., surround-mode: 0.0=off, 1.0=on)
    - Integer counts (e.g., sample delays)
    - Enum values (e.g., mode selectors: 0, 1, 2)
    - Continuous values (e.g., frequencies, gains)

    Future enhancement: Add explicit typing to improve UI representation
    (toggles for booleans, dropdowns for enums, integer stepping, etc.)
    """

    def __init__(self, name: str, value: float):
        self.name = name  # Parameter name (e.g., "cutoff-freq")
        self._base_value = value  # Base value (not considering automation)
        self.automations: List['Automation'] = []  # Automations controlling this parameter (ordered by marker time)
        self.envelope = None  # [(time, value), ...] from the automations (services.rebuild_parameter_envelope)

    def to_dict(self):
        """Serialize to compact format: {param-name: value}"""
        return {self.name: self._base_value}

    @classmethod
    def from_dict(cls, data):
        """Create EffectParameter from dict (supports two formats)

        Format 1 (verbose): {'name': 'param-name', 'value': 1.0}
        Format 2 (compact): {'param-name': 1.0}
        """
        if 'name' in data and 'value' in data:
            # Old verbose format
            return cls(data['name'], data['value'])
        else:
            # New compact format: single key-value pair
            # Get the first (and only) key-value pair
            name = next(iter(data.keys()))
            value = data[name]
            return cls(parameter_name(name), value)


# An effect's on/off (see Effect.on_parameter): its last parameter
ON = "On"
# Effects without one: a fade, the sends and the master limiter have their
# own ways (a send its level, an envelope send its Depth), a track's own volume and pan are always on
NOT_SWITCHED = ("limiter", "send", "envelope-send", "fade-in", "fade-out")


class Effect:
    """Audio effect with parameters"""

    def __init__(self, effect_id: str, name: str, is_builtin: bool = False):
        # Engine effect id ("gain", "ladspa:sc4", "lv2:URI", "clap:ID"); ecasound ids
        # from older projects ("-eadb", "-el:sc4") are translated
        self.effect_id = canonical_id(effect_id)
        self.name = name  # Display name (e.g., "Lowpass filter")
        self.parameters: List['EffectParameter'] = []
        self.current_param_idx = 0  # Currently selected parameter (UI state, not saved to YAML)
        self.enabled = True
        self.is_builtin = is_builtin  # True for volume/pan effects (non-deletable)
        # A send (effect_id "send"): the track_id of the bus it sends
        # a copy of what it gets to (see Project.set_send); to an effect's
        # sidechain input instead: `moves`, that effect and None
        # (sidechains.py)
        self.target_id: Optional[int] = None
        # An envelope send (effect_id "envelope-send"): the effect and the
        # parameter it moves, and those linked to that one that it does not
        # (envelope_sends.py); as the file names them, until found
        self.moves: Optional[Tuple['Effect', 'EffectParameter']] = None
        self.not_moved: List[Tuple['Effect', 'EffectParameter']] = []
        self.target_data: Optional[tuple] = None
        # ... and the unit its Depth was set in, as (unit,); None: not known
        # to be any (a new one, given its target next)
        self.depth_unit: Optional[tuple] = None
        # A fade: its time and length (seconds) as last given to the
        # engine (fades.envelope), to know where a piece's cut was when its
        # length changes (pieces.keep_cut)
        self.given: Optional[Tuple[float, float]] = None

    def add_parameter(self, name: str, value: float):
        """Add or update a parameter"""
        # Remove existing parameter with same name
        self.parameters = [p for p in self.parameters if p.name != name]
        self.parameters.append(EffectParameter(name, value))

    def get_parameter(self, name: str) -> Optional['EffectParameter']:
        """Get parameter by name"""
        for param in self.parameters:
            if param.name == name:
                return param
        return None

    @property
    def switchable(self) -> bool:
        """Whether it has an on/off (On): any effect added to a chain but
        a fade, a send, the limiter, and a plugin with an On of its own"""
        if self.is_builtin or self.effect_id in NOT_SWITCHED:
            return False
        from .effects import own_param
        return not own_param(self.effect_id, ON)

    @property
    def on_parameter(self) -> Optional['EffectParameter']:
        """Its on/off: 1, on; 0, off (what it gets goes through, as
        bypassed); automated as any parameter, so that it switches along
        the song, where the bypass (as a mute) holds everywhere.  Its last
        parameter; None if it has none."""
        if not self.switchable or not self.parameters or self.parameters[-1].name != ON:
            return None
        return self.parameters[-1]

    def ensure_on(self):
        """Its on/off, on, if it is switchable and has none yet"""
        if self.switchable and self.on_parameter is None:
            self.parameters.append(EffectParameter(ON, 1.0))

    @property
    def engine_parameters(self) -> List['EffectParameter']:
        """Its parameters as the effect has them (its on/off left out:
        the engine has it apart)"""
        on = self.on_parameter
        return [p for p in self.parameters if p is not on]

    def to_dict(self):
        """Convert to dictionary for YAML serialization"""
        # (its on/off only when not simply on: older files stay as they were)
        on = self.on_parameter
        data = {
            'effect_id': self.effect_id,
            'name': self.name,
            'enabled': self.enabled,
            'parameters': [p.to_dict() for p in self.parameters
                           if p is not on or p._base_value != 1.0]
        }
        if self.is_send and self.target_id is not None:
            data['bus'] = self.target_id
        return data

    @property
    def is_send(self) -> bool:
        return self.effect_id == 'send'

    @classmethod
    def from_dict(cls, data):
        """Create Effect from dictionary"""
        # Note: is_builtin is not loaded from dict - it's determined by ensure_builtin_effects()
        effect = cls(data['effect_id'], data['name'])
        effect.enabled = data.get('enabled', True)
        bus = data.get('bus')
        if effect.is_send and isinstance(bus, int) and not isinstance(bus, bool):
            effect.target_id = bus
        if effect.is_send and data.get('sidechain') is not None:
            effect.target_data = (data['sidechain'], [])
        if effect.effect_id == 'envelope-send' and data.get('target') is not None:
            left = data.get('not_moved')
            effect.target_data = (data['target'], left if isinstance(left, list) else [])
        for param_data in data.get('parameters', []):
            param = EffectParameter.from_dict(param_data)
            effect.parameters.append(param)
        _take_uid(effect, data)
        return effect


class Automation:
    """An automation: from a marker on, a parameter takes a value.  It is in
    both the marker's automations and the parameter's.

    Attributes:
        marker: Direct reference to the controlling marker
        track: Direct reference to the track containing the effect
        effect: Direct reference to the effect containing the parameter
        parameter: Direct reference to the automated parameter
        value: The target value at this marker
        enabled: Whether this automation is active (default True)
        type: Automation type ("step" or "envelope")
        ramp_duration: Duration of ramp transition (None = use project default)
        side: Where a step's ramp is: "after" its marker (starting there)
            or "before" (arriving there); None = the project's point_side
    """

    def __init__(self, marker: 'Marker', track: 'Track', effect: 'Effect',
                 parameter: 'EffectParameter', value: float, type: str = "step"):
        self.marker = marker
        self.track = track
        self.effect = effect
        self.parameter = parameter
        self.value = value
        self.enabled = True
        self.type = type  # "step" or "envelope"
        self.ramp_duration: Optional[float] = None  # None = use project default
        self.side: Optional[str] = None  # None = the project's point_side

    def put(self):
        """Put it on its marker and its parameter, in the place of any
        disabled one there for this parameter: a marker has one of each"""
        for old in list(self.marker.automations):
            if old.parameter is self.parameter and not old.enabled:
                old.remove()
        self.marker.automations.append(self)
        self.parameter.automations.append(self)

    def remove(self):
        """Remove this automation from both marker and parameter"""
        if self in self.marker.automations:
            self.marker.automations.remove(self)
        if self in self.parameter.automations:
            self.parameter.automations.remove(self)

    @property
    def time(self) -> float:
        """Get automation time from marker"""
        return self.marker.time


class Marker:
    """Playback marker at a specific time position

    Markers can store automation data for track effect parameters
    that are applied as automation points when the project is loaded.
    """

    def __init__(self, number: int, name: str, time: float, key: Optional[int] = None):
        self.number = number  # 0: the start, then in time order
        self.name = name  # e.g., "Start", "Verse 1"
        self.time = time  # Seconds
        self.key = key  # Quick access digit (0-9), or None
        self.automations: List['Automation'] = []  # Automations controlled by this marker
        self._automation_data: List[dict] = []  # Raw YAML automation data (converted to Automation objects during load)
        self._stretch_data: List[dict] = []  # Raw YAML stretches starting here (see Project.load)

    def to_dict(self, skip=frozenset()):
        """Serialize to dict for YAML with hierarchical type/ramp defaults

        Implements hierarchical defaults to minimize repetition:
        - Track level: type/ramp_period applies to all effects/params in track
        - Effect level: overrides track, applies to all params in effect
        - Param level: overrides effect/track, applies to specific param

        Instance numbering: if multiple tracks share a name OR multiple effects
        share an ID, ALL instances get numbered (starting from 0).

        A step's ramp and side are written if they are its own, even when
        the same as the project's defaults: it does not follow those.

        Args:
            skip: parameters whose automations are not written (linked
                parameters but one of each group: links.py)
        """
        automations = [a for a in self.automations if a.parameter not in skip]
        data = {'number': self.number, 'name': self.name, 'time': self.time}
        if self.key is not None:
            data['key'] = self.key

        if automations:
            # Group automations, detecting duplicates across tracks
            from collections import defaultdict

            # Track which automations we've already written
            written = set()

            # Group automations: {frozenset(track_ids): {effect: {param: (value, ramp, type)}}}
            track_groups = {}

            for auto in automations:
                if not auto.enabled:
                    continue  # Skip disabled automations

                if id(auto) in written:
                    continue  # Already processed

                # (None: the project's defaults)
                auto_ramp, auto_side = auto.ramp_duration, auto.side
                auto_inst = auto.track.instance_of(auto.effect)

                # Find all identical automations on other tracks
                matching_track_ids = [auto.track.track_id]
                written.add(id(auto))

                # Search for duplicates
                for other_auto in automations:
                    if not other_auto.enabled:
                        continue
                    if id(other_auto) in written:
                        continue
                    if other_auto.track.track_id == auto.track.track_id:
                        continue  # Same track

                    # Check if identical
                    if (other_auto.effect.effect_id == auto.effect.effect_id and
                        other_auto.track.instance_of(other_auto.effect) == auto_inst and
                        other_auto.parameter.name == auto.parameter.name and
                        other_auto.value == auto.value and
                        other_auto.type == auto.type and
                        other_auto.side == auto_side and
                        other_auto.ramp_duration == auto_ramp):
                        # Identical automation!
                        matching_track_ids.append(other_auto.track.track_id)
                        written.add(id(other_auto))

                # Create group key for these tracks
                track_ids_key = frozenset(matching_track_ids)
                if track_ids_key not in track_groups:
                    track_groups[track_ids_key] = defaultdict(lambda: {})

                # Add automation to group
                effect_id_base = auto.effect.effect_id
                effect_key = (effect_id_base, auto_inst)
                track_groups[track_ids_key][effect_key][auto.parameter.name] = (auto.value, auto_ramp, auto.type, auto_side)

            # Serialize with hierarchical defaults
            automations_data = []
            for track_ids_set, effects in track_groups.items():
                # Convert frozenset to sorted list
                track_ids_list = sorted(list(track_ids_set))

                # Output as single value or list
                if len(track_ids_list) == 1:
                    track_dict = {'track_id': track_ids_list[0]}
                else:
                    track_dict = {'track_id': FlowList(track_ids_list)}

                # Determine track-level defaults (if all automations share same type/ramp)
                # Trade-off: Only promotes to higher level if ALL children match.
                # One outlier prevents promotion (e.g., 10 params with ramp 0.5, 1 with 0.3: no track-level ramp)
                all_params = [(v, r, t) for effect_params in effects.values() for v, r, t, _ in effect_params.values()]
                all_types = [t for _, _, t in all_params]
                all_ramps = [r for _, r, t in all_params if t == "step"]
                # (side: written at the track level when the same for all
                # its steps, else per parameter)
                all_sides = {sd for effect_params in effects.values()
                             for _, _, t, sd in effect_params.values() if t == "step"}
                track_side = next(iter(all_sides)) if len(all_sides) == 1 else None

                track_default_type = all_types[0] if all_types and all(t == all_types[0] for t in all_types) else None
                track_default_ramp = all_ramps[0] if all_ramps and all(r == all_ramps[0] for r in all_ramps) else None

                # Set track-level defaults if applicable
                if track_default_type:
                    track_dict['type'] = track_default_type
                if track_default_ramp is not None:
                    track_dict['ramp_period'] = track_default_ramp
                if track_side is not None:
                    track_dict['side'] = track_side

                # Serialize effects
                effects_data = []
                for (effect_id, effect_inst), params in effects.items():
                    effect_dict = {'effect_id': effect_id}

                    # Include instance if multiple effects of this type on any track
                    include_instance = effect_inst is not None
                    if include_instance:
                        effect_dict['instance'] = effect_inst

                    # Determine effect-level defaults (if all params share same type/ramp)
                    param_types = [t for _, _, t, _ in params.values()]
                    param_ramps = [r for _, r, t, _ in params.values() if t == "step"]

                    effect_default_type = param_types[0] if param_types and all(t == param_types[0] for t in param_types) else None
                    effect_default_ramp = param_ramps[0] if param_ramps and all(r == param_ramps[0] for r in param_ramps) else None

                    # Set effect-level defaults if different from track defaults
                    if effect_default_type and effect_default_type != track_default_type:
                        effect_dict['type'] = effect_default_type
                    if effect_default_ramp is not None and effect_default_ramp != track_default_ramp:
                        effect_dict['ramp_period'] = effect_default_ramp

                    # Serialize parameters with overrides
                    params_dict = {}
                    for param_name, (value, ramp, type_, side) in params.items():
                        # Determine effective defaults for this param
                        effective_type = effect_default_type if effect_default_type else track_default_type
                        effective_ramp = effect_default_ramp if effect_default_ramp is not None else track_default_ramp

                        # Check if param needs overrides
                        needs_type_override = type_ != effective_type if effective_type else type_ != "step"
                        needs_ramp_override = (type_ == "step" and ramp is not None and
                                             ramp != effective_ramp)

                        needs_side_override = (type_ == "step" and track_side is None
                                               and side is not None)

                        if needs_type_override or needs_ramp_override or needs_side_override:
                            # Param-level override: use dict format
                            param_dict = {'value': value}
                            if needs_type_override:
                                param_dict['type'] = type_
                            if needs_ramp_override:
                                param_dict['ramp_period'] = ramp
                            if needs_side_override:
                                param_dict['side'] = side
                            params_dict[param_name] = param_dict
                        else:
                            # Simple value: inherit from effect/track defaults
                            params_dict[param_name] = value

                    effect_dict['params'] = params_dict
                    effects_data.append(effect_dict)

                track_dict['effects'] = effects_data
                automations_data.append(track_dict)

            data['automations'] = automations_data

        return data

    @classmethod
    def from_dict(cls, data):
        """Deserialize from dict"""
        key = data.get('key')
        if not (isinstance(key, int) and 0 <= key <= 9):
            key = None
        marker = cls(data['number'], data['name'], data['time'], key)
        # The automations as written (Automation objects: _build_automations)
        marker._automation_data = data.get('automations') or []
        marker._stretch_data = data.get('stretches') or []
        _take_uid(marker, data)
        return marker



# A track's or bus's output_device for the system default (see
# Track.output_device; the mix track's is None)
SYSTEM_DEFAULT = ""


def new_take(file: str, offset: float) -> dict:
    """A take just recorded, for its track's list (Track.takes): its file,
    its time in the project, and when it was"""
    now = datetime.datetime.now().astimezone()
    return {'file': file, 'offset': offset, 'recorded': now.isoformat(timespec='seconds')}


def stem_name_ok(name: str) -> bool:
    """A stem's name makes a file beside the export: not elsewhere"""
    return bool(name) and name not in (".", "..") and "/" not in name and "\\" not in name

class Track:
    """Audio track with settings and automation

    The mix track (track_id 0, `Project.mix_track`) has no file: its
    effects run on the sum of the tracks (inserts, then volume, pan and the
    master limiter, pinned last, as a console's master fader comes after
    its inserts).  It cannot be deleted, moved, muted or soloed.

    A monitor track (`is_monitor`) has an input instead of a file
    (`input`, its PipeWire node): what the input gets, heard as it comes
    in through the track's effects to where it goes, while it is on
    (`monitor`; see docs/technical/RECORDING_DESIGN.md, monitoring).  Saved with its
    state; one saved on is loaded muted, so that opening a project does
    not play the input back (turned on by MixLabInterface.load_project).

    A bus (`is_bus`) has no file either: what goes to it is summed, then
    its effects run on it (inserts, then volume and pan, as the mix
    track's, without a limiter).  Each track and bus goes to the mix track,
    to a bus (`output_id`, the bus's track_id; see Project.set_output and
    docs/technical/ROUTING_DESIGN.md), to a device (`output_device`) or to a stem
    (`output_stem`).  The mix track goes to a device: `output_device`,
    None for the system default.
    """

    # Class variable: next available track ID (starts at 1; 0 is the mix
    # track's)
    _next_track_id = 1
    MIX_ID = 0
    MIX_NAME = "Master"

    def __init__(self, name: str, file: Optional[str], track_id: Optional[int] = None,
                 bus: bool = False):
        # Stable numeric identifier (saved in YAML)
        if track_id is not None:
            self.track_id = track_id
            # Update class counter if this ID is >= current
            if track_id >= Track._next_track_id:
                Track._next_track_id = track_id + 1
        else:
            # Auto-assign next available ID
            self.track_id = Track._next_track_id
            Track._next_track_id += 1

        self.description = name  # Display name (what was 'name')
        self.file = None if bus else file
        self.bus = bus
        # A bus whose sources are not in the tracks view, only on its own
        # screen; and a track made of pieces, its sources (see pieces.py),
        # always folded
        self.folded = False
        self.pieced = False
        # Where it goes: a bus's track_id, None for the mix track
        self.output_id: Optional[int] = None
        # Or a device of its own (a headphone mix): its PipeWire node name
        # (SYSTEM_DEFAULT: the system default), and how it is shown; the
        # mix track's (None: the system default)
        self.output_device: Optional[str] = None
        self.output_device_label: Optional[str] = None
        # Or a stem: written to a file of its own when exporting (this
        # name beside the export's file), not in the mix
        self.output_stem: Optional[str] = None
        # Or nowhere (a bus the mix track sends to, its device to choose;
        # one whose envelope only is of use: envelope_sends.py)
        self.output_nowhere = False
        self.mute = False
        self.solo = False
        # Seconds the file is shifted by (positive: it starts that late;
        # negative: its start is left out)
        self.offset = 0.0
        # The takes recorded for it (see RECORDING_DESIGN.md): each a file
        # and its offset, the one playing among them
        self.takes: List[dict] = []
        self.effects: List[Effect] = []
        # A monitor track's input (None: not one), whether it is on, and
        # whether it was when saved (see from_dict)
        self.input: Optional[str] = None
        self.monitor = False
        self.saved_monitor = False
        self.saved_mute = False
        self.current_effect_idx = 0  # Currently selected effect (UI state, not saved to YAML)

        # Parent project reference (set when added to project)
        self._project: Optional['Project'] = None

    @classmethod
    def mix(cls) -> 'Track':
        """A mix track at its defaults"""
        track = cls(cls.MIX_NAME, None, track_id=cls.MIX_ID)
        track.ensure_builtin_effects()
        return track

    @property
    def is_mix(self) -> bool:
        return (self.track_id == Track.MIX_ID and self.file is None and not self.bus
                and self.input is None)

    @property
    def is_monitor(self) -> bool:
        return self.input is not None and not self.bus

    @property
    def ends_with_volume(self) -> bool:
        """Its volume and pan end its chain (the mix track, a bus) rather
        than its volume heading it (a track; a track made of pieces too,
        its effects as they were before it was cut)"""
        return self.is_mix or (self.is_bus and not self.pieced)

    @property
    def is_bus(self) -> bool:
        return self.bus

    @property
    def name(self) -> str:
        """Display name (alias of description)"""
        return self.description

    @name.setter
    def name(self, value: str):
        self.description = value

    @property
    def volume_effect(self) -> Optional[Effect]:
        return self.get_builtin_effect('gain')

    @property
    def pan_effect(self) -> Optional[Effect]:
        return self.get_builtin_effect('pan')

    def _builtin_context(self, effect: Optional[Effect]):
        if effect is None or not effect.parameters or not self._project or not self._project.param_service:
            return None
        return self._project.param_service.context(self, effect, effect.parameters[0])

    @property
    def volume(self) -> float:
        """Track volume in dB at the current position (automation-aware)"""
        ctx = self._builtin_context(self.volume_effect)
        return ctx.value if ctx else 0.0

    @volume.setter
    def volume(self, db: float):
        ctx = self._builtin_context(self.volume_effect)
        if ctx:
            ctx.value = db

    @property
    def pan(self) -> float:
        """Track pan at the current position (0-100, 50=center, automation-aware)"""
        ctx = self._builtin_context(self.pan_effect)
        return ctx.value if ctx else 50.0

    @pan.setter
    def pan(self, value: float):
        ctx = self._builtin_context(self.pan_effect)
        if ctx:
            ctx.value = float(value)

    def instance_of(self, effect: Effect) -> Optional[int]:
        """Instance number of an effect among same-ID effects on this track

        None if the effect ID is unique on the track, otherwise 0..N-1.
        """
        same = [e for e in self.effects if e.effect_id == effect.effect_id]
        if len(same) < 2:
            return None
        return same.index(effect)

    def remove_effect(self, effect: Effect) -> List['Automation']:
        """Remove an effect and the automations of its parameters

        Returns the removed automations.
        """
        removed = []
        for param in effect.parameters:
            for auto in list(param.automations):
                auto.remove()
                removed.append(auto)
        if self._project is not None:
            self._project._drop_values(effect=effect)
        if effect in self.effects:
            self.effects.remove(effect)
        return removed

    def get_builtin_effect(self, effect_id: str) -> Optional[Effect]:
        """Get a builtin effect by ID ('gain' or 'pan')"""
        for effect in self.effects:
            if effect.is_builtin and effect.effect_id == effect_id:
                return effect
        return None

    def get_effect(self, effect_id: str, instance: Optional[int] = None) -> Optional[Effect]:
        """Get effect by effect_id and instance number (None/0 for first)"""
        effect_id = canonical_id(effect_id)
        same = [e for e in self.effects if e.effect_id == effect_id]
        index = instance or 0
        return same[index] if index < len(same) else None

    def ensure_builtin_effects(self):
        """The track's own volume ("gain") heads the chain, pinned there;
        its own pan ("pan") is wherever it is after it (effects may go
        before it: a mono plugin on a mono track, before the pan makes it
        stereo), right after the volume when there was none.  On the mix
        track, volume and pan end the chain instead, pinned there, with the
        limiter after them.

        The first of each in the chain becomes the track's own (the volume
        moved to its place if it was elsewhere; on the mix track and a
        plain bus, the last of each); missing ones are added.
        Both are kept (not deleted); further volume and pan effects are
        ordinary effects.  A track made of pieces is a bus but keeps a
        track's chain (its volume first: before a compressor, as it was).
        """
        if not self.ends_with_volume:
            gain = next((e for e in self.effects if e.effect_id == 'gain'), None)
            if gain is None:
                gain = Effect('gain', 'Volume/Gain')
                gain.add_parameter('gain-db', 0.0)
            else:
                self.effects.remove(gain)
            # (a limiter is the mix track's only)
            rest = [e for e in self.effects if e.effect_id != 'limiter']
            pan = next((e for e in rest if e.effect_id == 'pan'), None)
            if pan is None:
                pan = Effect('pan', 'Pan')
                pan.add_parameter('right-%', 50.0)
                rest.insert(0, pan)
            for effect in rest:
                effect.is_builtin = False
            gain.is_builtin = pan.is_builtin = True
            self.effects = [gain] + rest
            for effect in self.effects:
                effect.ensure_on()
            return
        # The mix track and the buses: their volume and pan after the
        # inserts (the last of each: inserted volumes and pans come before
        # them); then the mix track's limiter, pinned last (the first one;
        # no other kept), a bus having none
        order = list(reversed(self.effects))
        tail = []
        for effect_id, name, param, default in (('gain', 'Volume/Gain', 'gain-db', 0.0),
                                                ('pan', 'Pan', 'right-%', 50.0)):
            effect = next((e for e in order if e.effect_id == effect_id), None)
            if effect is None:
                effect = Effect(effect_id, name)
                effect.add_parameter(param, default)
            else:
                self.effects.remove(effect)
            tail.append(effect)
        if not self.is_bus:
            limiter = next((e for e in self.effects if e.effect_id == 'limiter'), None)
            if limiter is None:
                limiter = Effect('limiter', 'Limiter')
                # (the engine's defaults: LIMITER_CEILING_DB, a true peak,
                # and LIMITER_RELEASE_MS in mixengine/src/dsp.rs)
                limiter.add_parameter('ceiling-db', -1.0)
                limiter.add_parameter('release-ms', 50.0)
            tail.append(limiter)
        self.effects = [e for e in self.effects if e.effect_id != 'limiter']
        for effect in self.effects:
            effect.is_builtin = False
        for effect in tail:
            effect.is_builtin = True
        self.effects = self.effects + tail
        for effect in self.effects:
            effect.ensure_on()

    def to_dict(self):
        """Convert to dictionary for YAML serialization

        Note: volume and pan are stored in builtin effects, not as separate fields
        Note: automation is stored in markers, not on tracks
        """
        if self.is_mix:
            data = {'track_id': self.track_id, 'description': self.description}
        elif self.is_bus:
            data = {'track_id': self.track_id, 'description': self.description, 'bus': True,
                    'mute': self.mute}
            if self.pieced:
                data['pieced'] = True
            elif self.folded:
                data['folded'] = True
            if self.takes:
                data['takes'] = self._takes_data()
        elif self.is_monitor:
            data = {'track_id': self.track_id, 'description': self.description,
                    'input': self.input, 'monitor': 'on' if self.monitor else 'off',
                    'mute': self.mute}
        else:
            data = {
                'track_id': self.track_id,
                'description': self.description,
                'file': self.file,
                'mute': self.mute,
            }
            if self.offset:
                data['offset'] = round(self.offset, 6)
            if self.takes:
                data['takes'] = self._takes_data()
        # (the system default: "device: ''", the mix track's not saved)
        if self.output_device is not None and (self.output_device or not self.is_mix):
            data['device'] = self.output_device
            if self.output_device_label:
                data['device_label'] = self.output_device_label
        elif self.output_stem and not self.is_mix:
            data['stem'] = self.output_stem
        elif self.output_nowhere and not self.is_mix:
            data['output'] = 'nowhere'
        elif self.output_id is not None and not self.is_mix:
            data['output'] = self.output_id

        if self.effects:
            data['effects'] = [effect.to_dict() for effect in self.effects]

        return data

    def _takes_data(self) -> list:
        return [{'file': t['file'], 'offset': round(t['offset'], 6),
                 **({'recorded': t['recorded']} if t.get('recorded') else {})} for t in self.takes]

    @classmethod
    def from_dict(cls, data, restoring: bool = False):
        """Create Track from dictionary (restoring: a step of the history,
        not a file: a monitor track as it was)

        Note: volume and pan are loaded from builtin effects (legacy format ignored)
        Note: automation is loaded from markers, not tracks
        """
        # Support both new format (track_id + description) and legacy format (name)
        track_id = data.get('track_id')
        description = data.get('description') or data.get('name', 'Untitled')

        # The mix track and the buses have no file (see is_mix)
        bus = data.get('bus') is True
        monitor = isinstance(data.get('input'), str) and not bus
        mix = track_id == cls.MIX_ID and not data.get('file') and not bus and not monitor
        track = cls(
            name=cls.MIX_NAME if mix else description,
            file=None if mix or bus or monitor else data['file'],
            track_id=track_id,
            bus=bus,
        )
        track.pieced = bus and data.get('pieced') is True
        track.folded = track.pieced or (bus and data.get('folded') is True)
        if monitor:
            # (saved on: loaded muted, and turned on once the engine has
            # the project: see the class)
            track.input = data['input']
            track.saved_monitor = data.get('monitor') == 'on'
            track.saved_mute = data.get('mute') is True
            track.monitor = restoring and track.saved_monitor
        output = data.get('output')
        if isinstance(output, int) and not isinstance(output, bool) and not mix:
            track.output_id = output
        elif output == 'nowhere' and not mix:
            track.output_nowhere = True
        device = data.get('device')
        if isinstance(device, str) and (device or not mix):
            track.output_id = None
            track.output_nowhere = False
            track.output_device = device
            label = data.get('device_label')
            track.output_device_label = label if isinstance(label, str) and device else None
        elif not mix and isinstance(data.get('stem'), str) and stem_name_ok(data['stem'].strip()):
            track.output_id = None
            track.output_nowhere = False
            track.output_stem = data['stem'].strip()

        track.mute = data.get('mute', False) or (track.saved_monitor and not restoring)
        offset = data.get('offset', 0.0)
        track.offset = float(offset) if isinstance(offset, (int, float)) and not mix else 0.0
        for take in data.get('takes') or []:
            if isinstance(take, dict) and isinstance(take.get('file'), str) \
                    and isinstance(take.get('offset', 0.0), (int, float)):
                kept = {'file': take['file'], 'offset': float(take.get('offset', 0.0))}
                # (written without quotes, YAML reads it as a date)
                if isinstance(take.get('recorded'), (str, datetime.datetime)):
                    kept['recorded'] = str(take['recorded'])
                track.takes.append(kept)
        # (solo is a listening state: never loaded, even from older files)

        # Load effects
        for effect_data in data.get('effects', []):
            effect = Effect.from_dict(effect_data)
            track.effects.append(effect)

        # Ensure builtin effects exist (volume/pan)
        track.ensure_builtin_effects()

        # Note: Old 'automation' field in YAML is ignored (legacy format)
        # Automation is now loaded from markers and converted to envelopes

        return track


EXPORT_FORMATS = ("flac", "wav", "mp3", "opus")
EXPORT_EXTENSIONS = {"flac": ".flac", "wav": ".wav", "mp3": ".mp3", "opus": ".opus"}


class Moment:
    """A time, where a marker could be: an end of what is exported"""

    def __init__(self, time: float):
        self.time = time


class ExportSettings:
    """How the mix is exported: the export screen's settings, kept in the
    project (its file's export section)"""

    def __init__(self):
        self.start: Union[Marker, Moment, None] = None     # None: the project's start
        self.end: Union[Marker, Moment, None] = None       # None: its end
        self.format = "flac"
        self.bits = 24                         # FLAC and WAV (WAV: 32, float, too)
        self.dither = True                     # (at 16 bits)
        self.flac_level = 5
        self.mp3 = "320"                       # kbit/s, or "V0" to "V9"
        self.opus = 160                        # kbit/s (variable around it)
        self.file: Optional[str] = None        # None: the project file's name
        # The file's sample rate (None: the master mix's; see
        # engine.export_rate for what each format makes of it)
        self.rate: Optional[int] = None

    def to_dict(self) -> dict:
        data = {'format': self.format, 'bits': self.bits, 'dither': self.dither,
                'flac_level': self.flac_level, 'mp3': self.mp3, 'opus': self.opus}
        for key, place in (('start', self.start), ('end', self.end)):
            if isinstance(place, Moment):
                data[f'{key}_time'] = round(place.time, 6)
            elif place is not None:
                data[key] = place.number
        if self.file:
            data['file'] = self.file
        if self.rate is not None:
            data['sample_rate'] = self.rate
        return data

    @classmethod
    def from_dict(cls, data, by_number) -> 'ExportSettings':
        """From a file's export section (by_number: the markers by the
        numbers the file gives them); what is not valid keeps its default"""
        settings = cls()
        if not isinstance(data, dict):
            return settings
        if data.get('format') in EXPORT_FORMATS:
            settings.format = data['format']
        if data.get('bits') in (16, 24) or data.get('bits') == 32 and settings.format == "wav":
            settings.bits = data['bits']
        if isinstance(data.get('dither'), bool):
            settings.dither = data['dither']
        if isinstance(data.get('flac_level'), int) and 0 <= data['flac_level'] <= 8:
            settings.flac_level = data['flac_level']
        mp3 = str(data.get('mp3', ''))
        if mp3.isdigit() and 32 <= int(mp3) <= 320 or \
                len(mp3) == 2 and mp3[0] in 'Vv' and mp3[1].isdigit():
            settings.mp3 = mp3.upper()
        opus = data.get('opus')
        if isinstance(opus, int) and not isinstance(opus, bool) and 32 <= opus <= 510:
            settings.opus = opus
        for key in ('start', 'end'):
            place, time = by_number.get(data.get(key)), data.get(f'{key}_time')
            if place is None and isinstance(time, (int, float)) and not isinstance(time, bool) \
                    and math.isfinite(time) and time >= 0:
                place = Moment(float(time))
            setattr(settings, key, place)
        if data.get('file'):
            settings.file = str(data['file'])
        rate = data.get('sample_rate')
        if isinstance(rate, int) and not isinstance(rate, bool) and 8000 <= rate <= 384000:
            settings.rate = rate
        return settings

    def is_default(self) -> bool:
        return self.to_dict() == ExportSettings().to_dict()

    @property
    def extension(self) -> str:
        return EXPORT_EXTENSIONS[self.format]


class Project:
    """MixLab project containing tracks and settings"""

    def __init__(self, name: str = UNTITLED):
        self.name = name
        self.sample_rate = 44100
        self.format = "s24_le"
        self.default_automation_step_ramp = 0.2  # Default ramp duration in seconds for automation transitions
        self.tracks: List[Track] = []
        # The mix track (track 0): its effects run on the sum of the tracks
        self.mix_track = Track.mix()
        self.mix_track._project = self
        self.markers: List[Marker] = [Marker(0, "Start", 0.0, key=0)]  # Marker 0 always exists
        # Stretches and scenes (layers.py); where step ramps go by default
        # ("before": arriving at their marker), and the stretches' default
        # ramps (duration None: default_automation_step_ramp)
        self.scenes: List[Scene] = []
        self.stretches: List[Stretch] = []
        # Linked parameters (links.LinkGroup)
        self.links: list = []
        self.point_side = "before"
        self.entry_default = Ramp("outer")
        self.exit_default = Ramp("inner")
        # Changes counted (history.py takes a copy only when it moved)
        self.generation = 0
        self.dirty = False  # Has unsaved changes
        self.filepath: Optional[Path] = None  # Original file path for save
        self.param_service = None  # Parameter service (set when controller is available)
        self.current_position: float = 0.0  # Saved playback position (loaded from/saved to file)
        self.export = ExportSettings()

    @property
    def dirty(self) -> bool:
        """Has unsaved changes.  Marking it counts a change
        (`generation`): what changes the project marks it"""
        return self._dirty

    @dirty.setter
    def dirty(self, value: bool):
        self._dirty = bool(value)
        if value:
            self.generation = getattr(self, 'generation', 0) + 1

    def all_tracks(self) -> List[Track]:
        """The mix track, then the tracks"""
        return [self.mix_track] + self.tracks

    def add_track(self, track: Track):
        """Add a track to the project (its track_id is made unique)"""
        used = {t.track_id for t in self.all_tracks()}
        if track.track_id in used:
            track.track_id = max(used) + 1
        track._project = self
        self.tracks.append(track)
        self.dirty = True

    def remove_track(self, track: Track) -> List[Automation]:
        """Remove a track and all automations of its parameters; a track
        made of pieces with its pieces, which are its sound

        Returns the removed automations.
        """
        removed = []
        if track.pieced:
            for piece in [t for t in self.file_tracks if self.output_of(t) is track]:
                removed += self.remove_track(piece)
        for effect in track.effects:
            for param in effect.parameters:
                for auto in list(param.automations):
                    auto.remove()
                    removed.append(auto)
        self._drop_values(track=track)
        bus = self.folded_into(track)
        if bus is not None and bus.pieced and track.takes:
            # (a piece: when its takes were recorded, its track's to keep)
            bus.takes = bus.takes + track.takes
        if bus is not None and bus.pieced:
            removed += self._drop_twins(track, bus)
        if track in self.tracks:
            self.tracks.remove(track)
            # (what went to a bus deleted goes where the bus went; the
            # sends to it are deleted)
            for t in self.all_tracks():
                if track.is_bus and t.output_id == track.track_id:
                    t.output_id = track.output_id
                for effect in list(t.effects):
                    if track.is_bus and effect.is_send and effect.target_id == track.track_id:
                        removed += t.remove_effect(effect)
            self.dirty = True
        return removed

    def get_track_by_id(self, track_id: int) -> Optional[Track]:
        """The track of an id (0: the mix track), None if none"""
        for track in self.all_tracks():
            if track.track_id == track_id:
                return track
        return None

    @property
    def file_tracks(self) -> List[Track]:
        """The tracks playing a file (not the buses, nor the monitor
        tracks)"""
        return [t for t in self.tracks if not t.is_bus and not t.is_monitor]

    @property
    def monitor_tracks(self) -> List[Track]:
        return [t for t in self.tracks if t.is_monitor]

    @property
    def engine_tracks(self) -> List[Track]:
        """The tracks the engine plays, in order: the file tracks, and the
        monitor tracks that are on (live tracks)"""
        return [t for t in self.tracks
                if not t.is_bus and (not t.is_monitor or t.monitor)]

    @property
    def buses(self) -> List[Track]:
        return [t for t in self.tracks if t.is_bus]

    def output_of(self, track: Track) -> Optional[Track]:
        """The bus a track or bus goes to (None: the mix track, or a
        device: see Track.output_device)"""
        if track.output_id is None or track.output_device is not None or track.output_stem \
                or track.output_nowhere:
            return None
        dest = self.get_track_by_id(track.output_id)
        return dest if dest is not None and dest.is_bus else None

    def track_number(self, track: Track) -> Optional[int]:
        """A track's number as the tracks view shows it: its row among the
        tracks shown there (from 1); None for one a folded bus gathers"""
        if track not in self.tracks or self.folded_into(track) is not None:
            return None
        shown = [t for t in self.tracks if self.folded_into(t) is None]
        return shown.index(track) + 1

    def folded_into(self, track: Track) -> Optional[Track]:
        """The folded bus a track goes to, whose screen shows it instead
        of the tracks view (None: shown there)"""
        bus = self.output_of(track)
        return bus if bus is not None and bus.folded else None

    def track_count(self) -> int:
        """How many tracks and buses there are, to say it: a track made of
        pieces counts as one, not as many as its pieces (tracks inside)"""
        buses = {t.track_id for t in self.tracks if t.pieced}
        return sum(1 for t in self.tracks if t.output_id not in buses)

    def send_target(self, effect: Effect) -> Optional[Track]:
        """The bus a send sends to (None: none)"""
        if not effect.is_send or effect.target_id is None:
            return None
        dest = self.get_track_by_id(effect.target_id)
        return dest if dest is not None and dest.is_bus else None

    def _drop_twins(self, piece: Track, bus: Track) -> List['Automation']:
        """A piece goes: what moved it, or fed a sidechain input of it, goes
        too where the same track has the same for another piece (it was
        copied for each: pieces._copy_settings); else it stays, moving
        nothing"""
        others = [t for t in self.tracks if t is not piece and self.output_of(t) is bus]
        removed = []
        for track in self.all_tracks():
            mine = [e for e in track.effects if e.moves is not None
                    and any(e.moves[0] is x for x in piece.effects)]
            for effect in mine:
                if track is not piece and any(
                        e.effect_id == effect.effect_id and e.moves is not None
                        and any(e.moves[0] is x for t in others for x in t.effects)
                        for e in track.effects):
                    removed += track.remove_effect(effect)
        return removed

    def track_of(self, effect: Effect) -> Optional[Track]:
        """The track an effect is in, None if none"""
        return next((t for t in self.all_tracks() if any(e is effect for e in t.effects)), None)

    def feeds(self, track: Track, bus: Track, also: Optional[dict] = None) -> bool:
        """Whether a track or bus's sound reaches bus (through its output
        or its sends, directly or through other buses), or moves something
        there or on the way (envelope_sends.py) or goes to a sidechain input
        there (sidechains.py), or is that bus.  also:
        tracks others move too, by the others' id()"""
        seen = set()
        todo = [track]
        while todo:
            at = todo.pop()
            if at is bus:
                return True
            if id(at) in seen:
                continue
            seen.add(id(at))
            todo += [d for d in [self.output_of(at)] + [self.send_target(e) for e in at.effects]
                     + [self.track_of(e.moves[0]) for e in at.effects if e.moves is not None]
                     if d is not None]
            if also:
                todo += also.get(id(at), [])
        return False

    def outputs_for(self, track: Track) -> List[Track]:
        """The buses a track or bus may go to: those not making a loop,
        nor fed by the mix track (none for one fed by it: see mix_fed)"""
        if self.mix_fed(track):
            return []
        return [b for b in self.buses if not self.feeds(b, track) and not self.mix_fed(b)]

    def mix_fed(self, track: Track) -> bool:
        """Whether a bus is fed by the mix track (one of its sends): it
        then gets nothing else, sends nothing, and goes to a device or
        nowhere, never back to the mix (docs/technical/ROUTING_DESIGN.md)"""
        return track.is_bus and any(self.send_target(e) is track for e in self.mix_track.effects)

    def mix_targets(self) -> List[Track]:
        """The buses the mix track may send to: those nothing else goes
        or sends to, sending and moving nothing themselves"""
        others = [t for t in self.tracks if not t.is_mix]
        fed = {id(d) for t in others
               for d in [self.output_of(t)] + [self.send_target(e) for e in t.effects]
               if d is not None}
        return [b for b in self.buses if id(b) not in fed
                and not any(self.send_target(e) is not None or e.moves is not None
                            and self.track_of(e.moves[0]) is not None for e in b.effects)]

    def set_output(self, track: Track, bus: Optional[Track]):
        """Send a track or bus to a bus (None: the mix track).  ValueError
        if that would make a bus feed itself, or concerns a bus fed by the
        mix track."""
        if bus is not None and (not bus.is_bus or self.feeds(bus, track)):
            raise ValueError(f"{track.name} cannot go to {bus.name}: it would feed itself")
        if track.is_mix:
            raise ValueError("the master mix goes to a device, not to a bus")
        if self.mix_fed(track):
            raise ValueError(f"{track.name} gets the master mix: it cannot go back to it, nor "
                             "to a bus")
        if bus is not None and self.mix_fed(bus):
            raise ValueError(f"{bus.name} gets the master mix: nothing else can go to it")
        new = bus.track_id if bus is not None else None
        if new != track.output_id or track.output_device is not None or track.output_stem \
                or track.output_nowhere:
            track.output_id = new
            track.output_device = track.output_device_label = track.output_stem = None
            track.output_nowhere = False
            self.dirty = True

    def set_output_nowhere(self, track: Track):
        """Send a track or bus nowhere: heard nowhere"""
        if track.is_mix:
            raise ValueError("the master mix goes to a device")
        if not track.output_nowhere:
            track.output_id = track.output_stem = None
            track.output_device = track.output_device_label = None
            track.output_nowhere = True
            self.dirty = True

    @staticmethod
    def device_of(track: Track) -> Optional[str]:
        """The device a track, bus or the mix track plays to (its node
        name, SYSTEM_DEFAULT the system default), None if not a device"""
        if track.is_mix:
            return track.output_device or SYSTEM_DEFAULT
        return track.output_device

    def device_user(self, name: str, besides: Optional[Track] = None) -> Optional[Track]:
        """What plays to a device (SYSTEM_DEFAULT: the system default),
        besides `besides`: one at most (see set_output_device)"""
        for t in self.all_tracks():
            if t is not besides and self.device_of(t) == name:
                return t
        return None

    def output_text(self, track: Track) -> str:
        """Where a track, bus or the mix track goes, as shown: the mix
        track's name, a bus's, "Device: <label>" ("System default") or
        "Stem: <name>".
        """
        device = self.device_of(track)
        if device is not None:
            label = track.output_device_label or device or "System default"
            return f"Device: {label}"
        if track.output_stem:
            return f"Stem: {track.output_stem}"
        if track.output_nowhere:
            return "Nowhere"
        dest = self.output_of(track)
        return dest.name if dest is not None else self.mix_track.name

    def stem_user(self, name: str, besides: Optional[Track] = None) -> Optional[Track]:
        """What goes to a stem, besides `besides`"""
        for t in self.tracks:
            if t is not besides and t.output_stem == name:
                return t
        return None

    def set_output_device(self, track: Track, name: Optional[str],
                          label: Optional[str] = None):
        """Send a track, a bus or the mix track to a device (a PipeWire
        node; SYSTEM_DEFAULT the system default, as None is for the mix
        track).  A track or bus there is not in the mix (a headphone
        mix).  ValueError if something else plays to that device: one
        thing plays to a device, a bus gathering what should share it."""
        name = name or SYSTEM_DEFAULT
        user = self.device_user(name, besides=track)
        if user is not None:
            device = label or ("the system default" if name == SYSTEM_DEFAULT else name)
            raise ValueError(f"{user.name} plays to {device}: only one may; send both to a "
                             "bus going there")
        if track.is_mix and name == SYSTEM_DEFAULT:
            name, label = None, None
        if (name, label) != (track.output_device, track.output_device_label) \
                or track.output_id is not None or track.output_stem or track.output_nowhere:
            track.output_id = track.output_stem = None
            track.output_nowhere = False
            track.output_device, track.output_device_label = name, label
            self.dirty = True

    def set_output_stem(self, track: Track, name: str):
        """Make a track or bus a stem: written to a file of its own when
        exporting (`name` beside the export's file), not in the mix.
        ValueError if another goes to that stem (a bus gathers them)."""
        if track.is_mix:
            raise ValueError("the master mix is the export's own file, no stem")
        if self.mix_fed(track):
            raise ValueError(f"{track.name} gets the master mix: it is not exported (no stem)")
        name = name.strip()
        if not stem_name_ok(name):
            raise ValueError("a stem needs a name, without /")
        user = self.stem_user(name, besides=track)
        if user is not None:
            raise ValueError(f"{user.name} goes to the stem {name}: only one may; send both to "
                             "a bus going there")
        if name != track.output_stem or track.output_id is not None \
                or track.output_device is not None or track.output_nowhere:
            track.output_id = None
            track.output_device = track.output_device_label = None
            track.output_nowhere = False
            track.output_stem = name
            self.dirty = True

    def set_send(self, track: Track, effect: Effect, bus: Optional[Track]) -> bool:
        """Make a send of a track, a bus or the mix track send to a bus
        (None: nowhere).  ValueError if that would make a bus feed itself,
        or break a bus fed by the mix track (see mix_fed).  The mix
        track's: a bus going to the mix track or to a bus then goes
        nowhere, and True is returned."""
        if bus is not None and not bus.is_bus:
            raise ValueError(f"{bus.name} is not a bus")
        if bus is not None and track.is_mix:
            if not any(b is bus for b in self.mix_targets()):
                raise ValueError(f"the master mix cannot send to {bus.name}: other sounds go to "
                                 "it, or it sends")
        elif bus is not None and self.feeds(bus, track):
            raise ValueError(f"{track.name} cannot send to {bus.name}: it would feed itself")
        elif bus is not None and self.mix_fed(track):
            raise ValueError(f"{track.name} gets the master mix: it cannot send")
        elif bus is not None and self.mix_fed(bus):
            raise ValueError(f"{bus.name} gets the master mix: nothing else can go to it")
        new = bus.track_id if bus is not None else None
        if new != effect.target_id or effect.moves is not None:
            effect.target_id, effect.moves = new, None
            self.dirty = True
        moved = track.is_mix and bus is not None and bus.output_device is None \
            and not bus.output_nowhere
        if moved:
            self.set_output_nowhere(bus)
        return moved

    def _check_outputs(self):
        """Outputs naming no bus, or making a loop, go to the mix track;
        such sends go nowhere"""
        for track in self.tracks:
            if track.output_id is None:
                continue
            dest = self.get_track_by_id(track.output_id)
            track.output_id = None
            if dest is not None and dest.is_bus and dest is not track \
                    and not self.feeds(dest, track):
                track.output_id = dest.track_id
        for track in self.tracks:
            for effect in track.effects:
                if effect.target_id is None:
                    continue
                dest = self.get_track_by_id(effect.target_id)
                effect.target_id = None
                if effect.is_send and not track.is_mix and dest is not None and dest.is_bus and dest is not track \
                        and not self.feeds(dest, track):
                    effect.target_id = dest.track_id
        # The mix track's sends: to a bus nothing else goes or sends to,
        # sending nothing, which goes to a device or nowhere
        mix = self.mix_track
        for effect in mix.effects:
            if not effect.is_send or effect.target_id is None:
                continue
            dest = self.get_track_by_id(effect.target_id)
            effect.target_id = None
            if dest is not None and any(b is dest for b in self.mix_targets()):
                effect.target_id = dest.track_id
                if dest.output_device is None and not dest.output_nowhere:
                    self.set_output_nowhere(dest)

    def get_track(self, name: str, instance: Optional[int] = None) -> Optional[Track]:
        """The first track of a name (instance ignored), None if none.
        Deprecated: get_track_by_id."""
        # Using track.name (property) intentionally - will break when property removed
        for track in self.tracks:
            if track.name == name:
                return track
        return None

    def add_marker(self, name: Optional[str], time: float) -> Marker:
        """Add a marker at the given time (default name: "Marker N"); the
        markers are numbered in time order again (after those already at
        that time)"""
        marker = Marker(max(m.number for m in self.markers) + 1, name or "", time)
        self.markers.append(marker)
        self._renumber_markers()
        if not name:
            marker.name = f"Marker {marker.number}"
        self.dirty = True
        return marker

    def remove_marker(self, number: int) -> Optional[list]:
        """Remove marker by number (marker 0 cannot be removed)

        The marker's automations are removed from their parameters; the
        stretches starting there are removed, those ending there end at
        the next marker (or the end).

        Returns:
            The removed automations, then the values of the stretches
            removed or changed (to rebuild their parameters), or None if
            the marker was not removed
        """
        marker = self.get_marker(number)
        if number == 0 or marker is None:
            return None
        removed = list(marker.automations)
        for auto in removed:
            auto.remove()
        touched = []
        for stretch in self.stretches_touching(marker):
            if stretch.start is marker:
                touched += self.remove_stretch(stretch)
            else:
                stretch.end = self.marker_after(marker)
                touched += stretch.all_values()
        self.markers.remove(marker)
        if self.export.start is marker:
            self.export.start = None
        if self.export.end is marker:
            self.export.end = None
        self._renumber_markers()
        self.dirty = True
        return removed + touched

    def marker_after(self, marker) -> Optional[Marker]:
        """The next marker in time order (None: the last)"""
        i = self.markers.index(marker)
        return self.markers[i + 1] if i + 1 < len(self.markers) else None

    def move_marker(self, marker: Marker, time: float) -> list:
        """Move a marker to a new time (ValueError when that would put a
        stretch's end at or before its start)

        Returns the marker's automations and the values of the stretches
        it starts or ends (their envelopes need rebuilding).
        """
        time = max(0.0, time)
        for stretch in self.stretches_touching(marker):
            start = time if stretch.start is marker else stretch.start.time
            end = time if stretch.end is marker else stretch.end_time
            if end <= start:
                what = f"the {stretch.scene.name} stretch" if stretch.scene else "a stretch"
                raise ValueError(f"Marker {marker.number} would put the end of {what} "
                                 f"(markers {stretch.start.number} to "
                                 f"{stretch.end.number if stretch.end else 'the end'}) before its start")
        marker.time = time
        for auto in marker.automations:
            auto.parameter.automations.sort(key=lambda a: a.marker.time)
        self._renumber_markers()
        self.dirty = True
        return list(marker.automations) + self.stretch_values(self.stretches_touching(marker))

    def _renumber_markers(self):
        """Number the markers in time order (when loading: markers added
        by hand to a file may come in any order; then as markers are
        added, moved or deleted): marker 0, the start, stays first;
        the others are numbered from 1 by time (ties: by their former
        number).  A default name ("Marker 12") follows its number."""
        start = next(m for m in self.markers if m.number == 0)
        others = sorted((m for m in self.markers if m is not start),
                        key=lambda m: (m.time, m.number))
        for number, marker in enumerate(others, 1):
            if marker.name == f"Marker {marker.number}":
                marker.name = f"Marker {number}"
            marker.number = number
        self.markers = [start] + others

    def marker_for_key(self, key: int) -> Optional[Marker]:
        """The marker on a quick access key (0-9)"""
        return next((m for m in self.markers if m.key == key), None)

    def set_marker_key(self, marker: Marker, key: Optional[int]) -> Optional[Marker]:
        """Put a quick access key on a marker (None: remove its key).
        Returns the marker that had that key before, if another."""
        previous = self.marker_for_key(key) if key is not None else None
        if previous is not None and previous is not marker:
            previous.key = None
        else:
            previous = None
        marker.key = key
        self.dirty = True
        return previous

    def get_marker(self, number: int) -> Optional[Marker]:
        """Get marker by number"""
        for marker in self.markers:
            if marker.number == number:
                return marker
        return None

    def get_prev_marker(self, time: float) -> Optional[Marker]:
        """Get previous marker before given time"""
        past_markers = [m for m in self.markers if m.time < time]
        return max(past_markers, key=lambda m: m.time) if past_markers else None

    def parse_automations(self, entries, default_side: Optional[str] = None):
        """The automations a list of YAML entries describes (a marker's, a
        scene's, a stretch's): (track, effect, param, value, type, ramp,
        side) for each, the type, ramp and side resolved through the
        track, effect and param levels (ramp None: the project default;
        side default_side when none given).  Unknown tracks, effects and
        parameters are skipped."""
        for track_data in entries or []:
            if not isinstance(track_data, dict):
                continue
            track_id = track_data.get('track_id')
            if track_id is not None:
                track_ids = track_id if isinstance(track_id, list) else [track_id]
            else:
                # Legacy format: track name
                track = self.get_track(track_data.get('track'))
                track_ids = [track.track_id] if track else []
            track_type = track_data.get('type', "step")
            track_ramp = track_data.get('ramp_period')
            track_side = track_data.get('side', default_side)
            for tid in track_ids:
                track = self.get_track_by_id(tid)
                if not track:
                    continue
                for effect_data in track_data.get('effects', []):
                    effect = track.get_effect(effect_data['effect_id'], effect_data.get('instance'))
                    if not effect:
                        continue
                    effect_type = effect_data.get('type', track_type)
                    effect_ramp = effect_data.get('ramp_period', track_ramp)
                    effect_side = effect_data.get('side', track_side)
                    for param_name, param_data in (effect_data.get('params') or {}).items():
                        param_name = parameter_name(param_name)
                        param = effect.get_parameter(param_name)
                        if not param:
                            continue
                        if isinstance(param_data, dict):
                            value = param_data['value']
                            type_ = param_data.get('type', effect_type)
                            ramp = param_data.get('ramp_period', effect_ramp)
                            side = param_data.get('side', effect_side)
                        else:
                            value, type_, ramp, side = param_data, effect_type, effect_ramp, effect_side
                        if side not in POINT_SIDES:
                            side = default_side
                        yield track, effect, param, float(value), type_, ramp, side

    def _build_automations(self, default_side: Optional[str] = None):
        """Build Automation objects from YAML marker data (default_side:
        the side of steps not saying theirs, None: the project's)

        Each goes into its marker's automations and its parameter's.
        """
        for marker in self.markers:
            for track, effect, param, value, type_, ramp, side in \
                    self.parse_automations(marker._automation_data, default_side):
                auto = Automation(marker, track, effect, param, value, type=type_)
                if type_ == "step" and ramp is not None:
                    auto.ramp_duration = ramp
                auto.side = side
                marker.automations.append(auto)
                param.automations.append(auto)

        # Sort all parameter automations by marker time for efficient lookup
        for track in self.all_tracks():
            for effect in track.effects:
                for param in effect.parameters:
                    param.automations.sort(key=lambda a: a.marker.time)

    def _load_values(self, owner, entries):
        """A scene's or a stretch's values from their YAML entries"""
        for track, effect, param, value, *_ in self.parse_automations(entries):
            owner.set_value(track, effect, param, value)

    @staticmethod
    def values_to_data(values) -> list:
        """A scene's or a stretch's values as YAML entries (the form of a
        marker's automations: the same value on several tracks grouped)"""
        groups = {}
        for v in values:
            key = (v.effect.effect_id, v.track.instance_of(v.effect), v.parameter.name, v.value)
            groups.setdefault(key, []).append(v.track.track_id)
        by_tracks = {}
        for (effect_id, inst, name, value), tids in groups.items():
            effects = by_tracks.setdefault(tuple(sorted(tids)), {})
            effects.setdefault((effect_id, inst), {})[name] = value
        data = []
        for tids, effects in by_tracks.items():
            entry = {'track_id': tids[0] if len(tids) == 1 else FlowList(tids), 'effects': []}
            for (effect_id, inst), params in effects.items():
                effect = {'effect_id': effect_id}
                if inst is not None:
                    effect['instance'] = inst
                effect['params'] = params
                entry['effects'].append(effect)
            data.append(entry)
        return data

    # -- stretches and scenes --------------------------------------------

    def scene_named(self, name: str) -> Optional[Scene]:
        return next((s for s in self.scenes if s.name == name), None)

    def stretches_from(self, marker) -> List[Stretch]:
        return [s for s in self.stretches if s.start is marker]

    def stretches_touching(self, marker) -> List[Stretch]:
        return [s for s in self.stretches if s.start is marker or s.end is marker]

    def scene_uses(self, scene: Scene) -> List[Stretch]:
        return [s for s in self.stretches if s.scene is scene]

    def stretch_values(self, stretches) -> List[LayerValue]:
        """Every value in force in some stretches (to rebuild their
        parameters)"""
        return [v for s in stretches for v in s.all_values()]

    def everything_automated(self) -> list:
        """Every automation and stretch value (anything with track, effect
        and parameter): to rebuild all that is automated"""
        return ([a for m in self.markers for a in m.automations]
                + self.stretch_values(self.stretches))

    def add_stretch(self, stretch: Stretch) -> Stretch:
        if stretch.end is not None and stretch.end.time <= stretch.start.time:
            raise ValueError("A stretch ends after it starts")
        self.stretches.append(stretch)
        self.dirty = True
        return stretch

    def remove_stretch(self, stretch: Stretch) -> List[LayerValue]:
        """Remove a stretch; returns its values (to rebuild)"""
        values = stretch.all_values()
        if stretch in self.stretches:
            self.stretches.remove(stretch)
            self.dirty = True
        return values

    def _drop_values(self, track=None, effect=None):
        """Remove a track's or an effect's parameters from the scenes and
        stretches"""
        for owner in self.scenes + self.stretches:
            owner.drop(track=track, effect=effect)

    def _scene_to_dict(self, scene: Scene, skip=frozenset()) -> dict:
        data = {'name': scene.name}
        for which in ('entry', 'exit'):
            ramp = getattr(scene, which)
            if not ramp.is_default():
                data[which] = ramp.to_dict()
        data['automations'] = self.values_to_data([v for v in scene.values if v.parameter not in skip])
        return data

    def _stretch_to_dict(self, stretch: Stretch, skip=frozenset()) -> dict:
        data = {'until': stretch.end.number if stretch.end is not None else 'end'}
        if stretch.scene is not None:
            data['scene'] = stretch.scene.name
        for which in ('entry', 'exit'):
            ramp = getattr(stretch, which)
            if not ramp.is_default():
                data[which] = ramp.to_dict()
        values = [v for v in stretch.values if v.parameter not in skip]
        if values:
            data['automations'] = self.values_to_data(values)
        return data

    def save(self, path: Path, current_position: Optional[float] = None):
        """Save to a file (current_position: the playback position, saved
        with it)"""
        path = Path(path).absolute()

        # Saving to another directory: keep relative track paths valid; a
        # file inside the project's directory is stored relative to it (one
        # added, or a take recorded, before the project had a file), so
        # that the directory can be moved whole.  (Applied to the tracks
        # only once the file is written: a failed save-as must not leave
        # them relative to a directory not used.)
        old_dir = self.filepath.parent if self.filepath else Path.cwd()

        def stored(f):
            if f is None:
                return f
            if Path(f).is_absolute():
                try:
                    return str(Path(f).relative_to(path.parent))
                except ValueError:
                    return f
            if path.parent != old_dir:
                return os.path.relpath(old_dir / f, path.parent)
            return f

        files = [stored(track.file) for track in self.tracks]
        # (the takes' files likewise, while the data is made)
        old_takes = [t.takes for t in self.tracks]
        for t in self.tracks:
            t.takes = [dict(x, file=stored(x['file'])) for x in t.takes]
        try:
            data = self.to_data(current_position, files)
        finally:
            moved_takes = [t.takes for t in self.tracks]
            for t, takes in zip(self.tracks, old_takes):
                t.takes = takes

        # Write to a temporary file first so a failure never truncates the
        # project.  A symbolic link stays one: its target is replaced
        # (track paths stay relative to the link's directory, which loading
        # through the link uses).
        target = Path(os.path.realpath(path))
        tmp_path = target.with_name(target.name + '.tmp')
        try:
            with open(tmp_path, 'w', encoding='utf-8') as f:
                yaml.dump(data, f, default_flow_style=False, sort_keys=False, allow_unicode=True)
                f.flush()
                os.fsync(f.fileno())   # on disk before it replaces the old one
            if target.exists():
                shutil.copymode(target, tmp_path)
                # The previous file is kept, as the next generation
                # (a link: the project's name never lacks a file)
                backup = next_backup(target)
                try:
                    os.link(target, backup)
                except OSError:
                    shutil.copy2(target, backup)
            os.replace(tmp_path, target)
        except BaseException:
            try:
                tmp_path.unlink()
            except OSError:
                pass
            raise
        for track, f, takes in zip(self.tracks, files, moved_takes):
            track.file = f
            track.takes = takes

        self.filepath = path
        self.dirty = False

    def to_data(self, current_position: Optional[float] = None, files=None) -> dict:
        """The project as the file holds it (files: the tracks' file
        paths to write, if not their own)"""
        if files is None:
            files = [track.file for track in self.tracks]
        project_dict = {
            'name': self.name,
            'sample_rate': self.sample_rate,
            'format': self.format,
        }

        # Save current position if provided
        if current_position is not None:
            project_dict['current_position'] = current_position

        defaults = {'ramp': self.default_automation_step_ramp, 'point_side': self.point_side,
                    'entry': self.entry_default.to_dict(), 'exit': self.exit_default.to_dict()}
        project_dict['automation_defaults'] = {k: v for k, v in defaults.items() if v != {}}
        if not self.export.is_default():
            project_dict['export'] = self.export.to_dict()

        # Linked parameters: the values of one of each group only (the
        # others are given them again on loading: links.py)
        from .links import followers
        skip = followers(self)
        markers = []
        for marker in self.markers:
            entry = marker.to_dict(skip)
            stretches = [self._stretch_to_dict(st, skip) for st in self.stretches_from(marker)]
            if stretches:
                entry['stretches'] = stretches
            markers.append(entry)

        data = {
            'format': 'mixlab-project',  # File format identifier
            'version': 2,  # File format version
            'project': project_dict,
            # (the mix track first, always: track 0)
            'tracks': [self.mix_track.to_dict()]
                      + [dict(track.to_dict(), file=f) if f is not None else track.to_dict()
                         for track, f in zip(self.tracks, files)],
        }
        from .envelope_sends import to_data as targets_to_data
        targets_to_data(self, data['tracks'])
        if self.scenes:
            data['scenes'] = [self._scene_to_dict(sc, skip) for sc in self.scenes]
        data['markers'] = markers
        from .links import to_data as links_to_data
        links = links_to_data(self)
        if links:
            data['links'] = links
        return data

    @classmethod
    def load(cls, path: Path):
        """Load project from YAML file"""
        with open(path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f)
        return cls.from_data(data, path)

    @classmethod
    def from_data(cls, data, path: Path, reuse: Optional['Project'] = None):
        """A project from what its file holds (path: the file, which
        relative track paths start from).  reuse: a project whose tracks,
        effects, parameters, markers, scenes and stretches are taken back
        where data still has them, given data's values (undo: the screens
        and the engine keep them, history.py)"""
        if not isinstance(data, dict):
            raise ValueError(f"Not a MixLab project file: {path}")

        # Validate file format signature
        file_format = data.get('format')
        if file_format != 'mixlab-project':
            raise ValueError(
                f"Not a MixLab project file: {path}\n"
                f"Expected format 'mixlab-project', found '{file_format}'"
            )

        # Check version (for future compatibility)
        file_version = data.get('version', 1)
        if file_version > 2:
            raise ValueError(
                f"Unsupported project file version: {file_version}\n"
                f"This version of MixLab supports versions 1 and 2."
            )

        project_data = data.get('project', {})
        # (a name written by hand may be a number to YAML, or nothing)
        name = project_data.get('name')
        project = cls(name=UNTITLED if name is None else str(name))
        project.sample_rate = project_data.get('sample_rate', 44100)
        rate = project.sample_rate
        if isinstance(rate, bool) or not isinstance(rate, int) or not 8000 <= rate <= 384000:
            raise ValueError(f"The project's sample rate is {rate!r}: 8000 to 384000 Hz")
        project.format = project_data.get('format', 's24_le')
        project.default_automation_step_ramp = project_data.get('default_automation_step_ramp', 0.2)
        defaults = project_data.get('automation_defaults') or {}
        if isinstance(defaults, dict):
            if isinstance(defaults.get('ramp'), (int, float)):
                project.default_automation_step_ramp = float(defaults['ramp'])
            if defaults.get('point_side') in POINT_SIDES:
                project.point_side = defaults['point_side']
            entry, exit_ = Ramp.from_dict(defaults.get('entry')), Ramp.from_dict(defaults.get('exit'))
            project.entry_default = Ramp(entry.side or "outer", entry.duration)
            project.exit_default = Ramp(exit_.side or "inner", exit_.duration)
        project.current_position = project_data.get('current_position', 0.0)  # Load saved position

        # Load tracks.  Ids must be unique (marker automations refer to
        # them): the tracks giving one keep it, the first one only if
        # several give the same; the others get new ones.
        explicit = set()
        renumber = []
        for track_data in data.get('tracks', []):
            track = Track.from_dict(track_data, restoring=reuse is not None)
            _take_uid(track, track_data)
            track._project = project
            if track.is_mix:
                # The mix track (an older file has none: its defaults)
                project.mix_track = track
                continue
            project.tracks.append(track)
            # (0 is the mix track's)
            if isinstance(track_data, dict) and track_data.get('track_id') is not None \
                    and track.track_id not in explicit and track.track_id != Track.MIX_ID:
                explicit.add(track.track_id)
            else:
                renumber.append(track)
        next_id = max(explicit, default=0) + 1
        for track in renumber:
            track.track_id = next_id
            next_id += 1
        project._check_outputs()
        if reuse is not None:
            _reuse_tracks(project, reuse)
        from mixlab.envelope_sends import from_data as targets_from_data
        targets_from_data(project)

        # Load markers (replace default marker 0 if provided)
        markers_data = data.get('markers', [])
        # (stretches name their end marker by its number in the file)
        by_number = {}
        if markers_data:
            project.markers = [Marker.from_dict(m) for m in markers_data]
            if reuse is not None:
                project.markers = _reused(project.markers, reuse.markers, _identity)
            for marker in project.markers:
                by_number.setdefault(marker.number, marker)
            project.markers.sort(key=lambda m: m.number)
            # Ensure marker 0 exists
            if not any(m.number == 0 for m in project.markers):
                project.markers.insert(0, Marker(0, "Start", 0.0))
            project._renumber_markers()
            # Quick keys: one marker each (the first keeps it); none at all
            # (an older file): 0 on the start
            taken = set()
            for marker in project.markers:
                if marker.key in taken:
                    marker.key = None
                elif marker.key is not None:
                    taken.add(marker.key)
            if not taken:
                project.markers[0].key = 0
        # else: keep default marker 0

        # Build new Automation objects from loaded old-format data
        # (each automation in its marker's and its parameter's)
        # (version 1: steps ramped after their marker)
        project._build_automations("after" if file_version < 2 else None)

        # Scenes, then the stretches using them
        for scene_data in data.get('scenes') or []:
            if not isinstance(scene_data, dict) or not scene_data.get('name') \
                    or project.scene_named(str(scene_data['name'])):
                continue
            scene = Scene(str(scene_data['name']))
            if reuse is not None:
                scene = _refreshed(reuse.scene_named(scene.name), scene)
            scene.entry = Ramp.from_dict(scene_data.get('entry'))
            scene.exit = Ramp.from_dict(scene_data.get('exit'))
            project._load_values(scene, scene_data.get('automations'))
            project.scenes.append(scene)
        for marker in project.markers:
            for st in marker._stretch_data:
                if not isinstance(st, dict):
                    continue
                until = st.get('until', 'end')
                end = None if until == 'end' else by_number.get(until)
                if until != 'end' and end is None:
                    continue
                scene = project.scene_named(str(st['scene'])) if st.get('scene') else None
                stretch = Stretch(marker, end, scene)
                if reuse is not None:
                    # (each taken once: two may be alike but for their values)
                    old = next((o for o in reuse.stretches
                                if o.start is marker and o.end is end and o.scene is scene
                                and not any(o is s for s in project.stretches)), None)
                    stretch = _refreshed(old, stretch)
                stretch.entry = Ramp.from_dict(st.get('entry'))
                stretch.exit = Ramp.from_dict(st.get('exit'))
                project._load_values(stretch, st.get('automations'))
                if stretch.end_time > marker.time and (stretch.values or scene):
                    project.stretches.append(stretch)

        from mixlab.links import from_data as links_from_data
        links_from_data(project, data.get('links'))
        project.export = ExportSettings.from_dict(project_data.get('export'), by_number)

        # Build automation envelopes for all parameters (shared load/runtime logic)
        from mixlab.services import rebuild_parameter_envelope
        for track in project.all_tracks():
            for effect in track.effects:
                for param in effect.parameters:
                    rebuild_parameter_envelope(param, project)

        project.dirty = False
        project.filepath = Path(path).absolute()  # Remember where we loaded from
        return project

    def validate_track_files(self) -> List[str]:
        """An error message for each track file that cannot be loaded (none: all can)"""
        troubles = [(t, file_trouble(self.resolve_file(t.file))) for t in self.file_tracks]
        return [f"Track '{t.name}': {trouble}: {t.file}" for t, trouble in troubles if trouble]

    def resolve_file(self, file: str) -> Path:
        """Where a track's file is: relative to the project's directory"""
        path = Path(file)
        if path.is_absolute():
            return path
        return (self.filepath.parent if self.filepath else Path.cwd()) / path


def file_trouble(path: Path) -> str:
    """Why a file cannot be opened ("": it can, if it is one of sound)"""
    try:
        if not path.exists():
            return "File not found"
        if not path.is_file():
            return "Not a file"
        return "" if os.access(path, os.R_OK) else "File not readable"
    except OSError as e:        # (a network's disk gone, a directory closed)
        return f"File not readable ({e.strerror or e})"


@functools.lru_cache(maxsize=8192)
def file_key(path: str) -> str:
    """One text for a file, however its path is written ("sub/../b.wav")"""
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


# ----------------------------------------------------------------------
# Reuse (Project.from_data(reuse=...)): the objects of a project taken
# back, given new values, where the new data still has them
# ----------------------------------------------------------------------

# Identity of tracks, effects and markers within a session (history.history_data
# gives it with their data; the file has none): restoring a step gives each
# its own object back
_uids = itertools.count(1)


def uid_of(obj) -> int:
    """obj's identity (given on first use)"""
    uid = obj.__dict__.get('_uid')
    if uid is None:
        uid = obj._uid = next(_uids)
    return uid


def _take_uid(obj, data):
    if isinstance(data, dict) and isinstance(data.get('uid'), int):
        obj._uid = data['uid']


# What an object keeps that its file does not hold: the selection in it,
# and the solo (undo does not change them)
_KEPT = {'Track': ('current_effect_idx', 'solo'),
         'Effect': ('current_param_idx',)}


def _refreshed(old, new):
    """old, given new's values (new itself if old is None)"""
    if old is None or old is new:
        return new
    # (never without its values: the display and the audio's thread may be
    # reading it)
    keep = [k for k in _KEPT.get(type(old).__name__, ()) if k in old.__dict__]
    old.__dict__.update({k: v for k, v in new.__dict__.items() if k not in keep})
    for k in [k for k in old.__dict__ if k not in new.__dict__ and k not in keep]:
        del old.__dict__[k]
    return old


def _reused(new_items: list, old_items: list, key, loose=None) -> list:
    """new_items, each replaced by the old item matching it (in order:
    the longest common runs of key, then of loose for those left, e.g. a
    marker renamed or moved), refreshed with its values"""
    from difflib import SequenceMatcher
    match = {}
    for k in (key, loose) if loose else (key,):
        free_new = [i for i in range(len(new_items)) if i not in match]
        used = set(match.values())
        free_old = [j for j in range(len(old_items)) if j not in used]
        sm = SequenceMatcher(None, [k(old_items[j]) for j in free_old],
                             [k(new_items[i]) for i in free_new], autojunk=False)
        for a, b, size in sm.get_matching_blocks():
            for n in range(size):
                match[free_new[b + n]] = free_old[a + n]
    return [_refreshed(old_items[match[i]], item) if i in match else item
            for i, item in enumerate(new_items)]


def _identity(obj):
    """What matches an object with its older self: its identity, if it has
    one (data from history_data), else what it is"""
    uid = obj.__dict__.get('_uid')
    if uid is not None:
        return ('uid', uid)
    return (getattr(obj, 'effect_id', None), obj.name, getattr(obj, 'number', None))


def _reuse_tracks(project, reuse):
    """The tracks of reuse taken back by identity (by id without one: an
    id can be given again to another track), their effects by kind and
    name, their parameters by name"""
    old_tracks = {t.track_id: t for t in reuse.all_tracks()}
    by_uid = {t.__dict__['_uid']: t for t in reuse.all_tracks() if '_uid' in t.__dict__}

    def take(new):
        uid = new.__dict__.get('_uid')
        old = old_tracks.get(new.track_id) if uid is None else by_uid.get(uid)
        if old is None:
            return new
        # (an effect taken back is given the new one's values, parameter
        # list included: its old parameters are kept aside first)
        old_params = {id(e): list(e.parameters) for e in old.effects}
        effects = _reused(new.effects, list(old.effects), _identity)
        for effect in effects:
            if id(effect) in old_params:
                by_name = {}
                for param in old_params[id(effect)]:
                    by_name.setdefault(param.name, param)
                effect.parameters = [_refreshed(by_name.pop(p.name, None), p)
                                     for p in effect.parameters]
        track = _refreshed(old, new)
        track.effects = effects
        track._project = project
        return track

    project.mix_track = take(project.mix_track)
    project.tracks = [take(t) for t in project.tracks]
