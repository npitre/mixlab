# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Stretches, scenes and their ramps (docs/technical/AUTOMATION_DESIGN.md)"""

import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mixlab.layers import Ramp, Scene, Stretch
from mixlab.project import Automation, Project, Track
from mixlab.services import rebuild_parameter_envelope


def setup(ramp=1.0):
    project = Project("p")
    project.default_automation_step_ramp = ramp
    track = Track("t", "a.wav")
    track.ensure_builtin_effects()
    project.add_track(track)
    markers = {t: project.add_marker(None, t) for t in (10.0, 20.0, 30.0, 40.0)}
    return project, track, track.volume_effect, track.volume_effect.parameters[0], markers


def envelope(project, param):
    rebuild_parameter_envelope(param, project)
    return [(round(t, 6), round(v, 6)) for t, v in param.envelope or []]


def value_at(points, t):
    from mixlab.layers import curve_value
    return curve_value(points, None, t)


def stretch(project, track, effect, param, start, end, value, entry=None, exit=None, scene=None):
    s = Stretch(start, end, scene)
    if value is not None:
        s.set_value(track, effect, param, value)
    s.entry = entry or Ramp()
    s.exit = exit or Ramp()
    return project.add_stretch(s)


def test_default_ramps_hold_the_value_from_marker_to_marker():
    # Outer entry: there at the first marker; inner exit: back at the
    # second
    project, track, effect, param, m = setup(ramp=1.0)
    stretch(project, track, effect, param, m[10.0], m[20.0], -10.0,
            exit=Ramp(duration=2.0))
    assert envelope(project, param) == [(0, 0), (9, 0), (10, -10), (18, -10), (20, 0)]


def test_inner_entry_outer_exit_and_steps():
    project, track, effect, param, m = setup()
    stretch(project, track, effect, param, m[10.0], m[20.0], -10.0,
            entry=Ramp("inner", 1.0), exit=Ramp("outer", 3.0))
    assert envelope(project, param) == [(0, 0), (10, 0), (11, -10), (20, -10), (23, 0)]
    project.stretches[0].entry = Ramp(duration=0.0)
    project.stretches[0].exit = Ramp(duration=0.0)
    assert envelope(project, param) == [(0, 0), (10, 0), (10, -10), (20, -10), (20, 0)]


def test_a_stretch_shorter_than_its_entry_fades_out_from_where_it_got():
    # As step automations: the exit ramp takes over from the value reached
    project, track, effect, param, m = setup()
    short = project.add_marker(None, 11.0)
    stretch(project, track, effect, param, m[10.0], short, -10.0,
            entry=Ramp("inner", 2.0), exit=Ramp("outer", 2.0))
    assert envelope(project, param) == [(0, 0), (10, 0), (11, -5), (13, 0)]
    old = Project("p")
    old.default_automation_step_ramp, old.point_side = 2.0, "after"
    for marker, value in ((m[10.0], -10.0), (short, 0.0)):
        param.automations.append(Automation(marker, track, effect, param, value))
    project.stretches = []
    assert envelope(old, param) == [(10, 0), (11, -5), (13, 0)]
    # An exit ramp starting before the entry ramp: nothing
    param.automations = []
    stretch(project, track, effect, param, m[10.0], short, -10.0,
            entry=Ramp("inner", 2.0), exit=Ramp("inner", 2.0))
    assert all(v == 0 for _, v in envelope(project, param))


def test_the_base_value_comes_back_after_a_stretch():
    project, track, effect, param, m = setup()
    stretch(project, track, effect, param, m[10.0], m[20.0], -10.0, exit=Ramp(duration=0.0))
    param._base_value = 3.0
    assert envelope(project, param)[-1] == (20, 3.0)


def test_a_stretch_inside_another_is_above_it_and_adjacent_ones_crossfade():
    project, track, effect, param, m = setup(ramp=0.0)
    stretch(project, track, effect, param, m[10.0], m[40.0], -10.0)
    stretch(project, track, effect, param, m[20.0], m[30.0], -20.0)
    assert envelope(project, param) == [(0, 0), (10, 0), (10, -10), (20, -10), (20, -20),
                                        (30, -20), (30, -10), (40, -10), (40, 0)]
    # Adjacent, 2 s ramps: the second fades in before 20 (outer entry)
    # over the first, which holds until then: a crossfade, nothing of
    # what is beneath them showing through
    project.stretches = []
    stretch(project, track, effect, param, m[10.0], m[20.0], -10.0,
            entry=Ramp(duration=0.0), exit=Ramp(duration=2.0))
    stretch(project, track, effect, param, m[20.0], m[30.0], -20.0,
            entry=Ramp(duration=2.0), exit=Ramp(duration=0.0))
    assert envelope(project, param) == [(0, 0), (10, 0), (10, -10), (18, -10), (20, -20),
                                        (30, -20), (30, 0)]
    # The same value on both sides: it simply holds
    project.stretches[1].set_value(track, effect, param, -10.0)
    assert envelope(project, param) == [(0, 0), (10, 0), (10, -10), (30, -10), (30, 0)]


def test_a_ramp_over_a_ramp_is_sampled():
    project, track, effect, param, m = setup(ramp=2.0)
    # Below: a step automation ramping 0 -> -20 over 9..11 (arriving at 11)
    auto = Automation(project.add_marker(None, 11.0), track, effect, param, -20.0)
    param.automations.append(auto)
    stretch(project, track, effect, param, m[10.0], m[20.0], 0.0,
            entry=Ramp("inner", 2.0), exit=Ramp(duration=0.0))
    points = envelope(project, param)
    # At 10.5: below, 1.5 s into the 2 s ramp from 9: -15; the stretch at
    # weight 0.25 toward 0: -15 * 0.75
    assert abs(value_at(points, 10.5) - (-15.0 * 0.75)) < 0.05
    assert 20 < len(points) < 200


def test_point_ramps_before_or_after_their_marker():
    project, track, effect, param, m = setup(ramp=2.0)
    auto = Automation(m[10.0], track, effect, param, -6.0)
    param.automations.append(auto)
    assert envelope(project, param) == [(8, 0), (10, -6)]       # project: before
    auto.side = "after"
    assert envelope(project, param) == [(10, 0), (12, -6)]
    # Before the start: cut at 0
    early = Automation(project.add_marker(None, 1.0), track, effect, param, -6.0)
    param.automations = [early]
    assert envelope(project, param) == [(0, -3), (1, -6)]


def test_a_scene_and_its_overrides():
    project, track, effect, param, m = setup(ramp=0.0)
    pan = track.pan_effect
    scene = Scene("Talk")
    scene.set_value(track, effect, param, -10.0)
    scene.set_value(track, pan, pan.parameters[0], 20.0)
    project.scenes.append(scene)
    plain = stretch(project, track, effect, param, m[10.0], m[20.0], None, scene=scene)
    special = stretch(project, track, effect, param, m[30.0], m[40.0], -3.0, scene=scene)
    assert plain.value_for(param).value == -10.0 and special.value_for(param).value == -3.0
    assert envelope(project, param) == [(0, 0), (10, 0), (10, -10), (20, -10), (20, 0),
                                        (30, 0), (30, -3), (40, -3), (40, 0)]
    assert envelope(project, pan.parameters[0])[2] == (10, 20.0)
    # The scene's ramps apply unless the use has its own
    scene.entry = Ramp(duration=1.0)
    special.entry = Ramp(duration=0.0)
    points = envelope(project, param)
    assert (9, 0) in points and (30, 0) in points and (30, -3) in points


def test_markers_and_stretches():
    project, track, effect, param, m = setup()
    s = stretch(project, track, effect, param, m[10.0], m[20.0], -10.0)
    with pytest.raises(ValueError):
        project.move_marker(m[20.0], 5.0)
    assert m[20.0].time == 20.0
    touched = project.move_marker(m[20.0], 25.0)
    assert [v.parameter for v in touched] == [param]
    # Deleting the end: it ends at the next marker; the start: it goes
    project.remove_marker(m[20.0].number)
    assert s.end is m[30.0]
    project.remove_marker(m[10.0].number)
    assert project.stretches == []


def test_removing_an_effect_or_a_track_drops_their_values():
    project, track, effect, param, m = setup()
    lowpass = track.effects[0]
    from mixlab.project import Effect
    lowpass = Effect("lowpass", "Lowpass")
    lowpass.add_parameter("cutoff-freq", 1000.0)
    track.effects.append(lowpass)
    s = stretch(project, track, effect, param, m[10.0], m[20.0], -10.0)
    s.set_value(track, lowpass, lowpass.parameters[0], 500.0)
    track.remove_effect(lowpass)
    assert [v.parameter for v in s.values] == [param]
    project.remove_track(track)
    assert s.values == []


V1 = """\
format: mixlab-project
version: 1
project:
  name: p
  sample_rate: 48000
  default_automation_step_ramp: 1.5
tracks:
- track_id: 1
  description: A
  file: a.wav
  effects:
  - effect_id: gain
    name: Volume/Gain
    parameters:
    - gain-db: 0
- track_id: 2
  description: B
  file: b.wav
markers:
- number: 0
  name: Start
  time: 0.0
- number: 1
  name: Mark
  time: 10.0
  automations:
  - track_id: 1
    type: step
    effects:
    - effect_id: gain
      params:
        gain-db: -6
- number: 2
  name: Mark
  time: 20.0
"""


def test_version_1_steps_stay_after_their_marker(tmp_path):
    (tmp_path / "p.mixlab").write_text(V1)
    project = Project.load(tmp_path / "p.mixlab")
    param = project.tracks[0].volume_effect.parameters[0]
    assert param.automations[0].side == "after"
    assert param.envelope == [(10.0, 0), (11.5, -6)]
    project.save(tmp_path / "q.mixlab")
    data = yaml.safe_load((tmp_path / "q.mixlab").read_text())
    assert data['version'] == 2
    assert data['markers'][1]['automations'][0]['side'] == "after"
    again = Project.load(tmp_path / "q.mixlab")
    assert again.tracks[0].volume_effect.parameters[0].envelope == param.envelope


def test_scenes_and_stretches_round_trip(tmp_path):
    (tmp_path / "p.mixlab").write_text(V1)
    project = Project.load(tmp_path / "p.mixlab")
    a, b = project.tracks
    m1, m2 = project.get_marker(1), project.get_marker(2)
    scene = Scene("Talk")
    scene.exit = Ramp("outer", 0.5)
    for t in (a, b):
        scene.set_value(t, t.volume_effect, t.volume_effect.parameters[0], 8.0)
    scene.set_value(b, b.pan_effect, b.pan_effect.parameters[0], 30.0)
    project.scenes.append(scene)
    use = Stretch(m1, m2, scene)
    use.set_value(a, a.volume_effect, a.volume_effect.parameters[0], 12.0)
    use.entry = Ramp("inner")
    project.add_stretch(use)
    dip = Stretch(m2, None)
    dip.set_value(b, b.pan_effect, b.pan_effect.parameters[0], 70.0)
    project.add_stretch(dip)
    project.point_side = "after"
    project.exit_default = Ramp("inner", 2.0)
    project.save(tmp_path / "q.mixlab")
    data = yaml.safe_load((tmp_path / "q.mixlab").read_text())
    assert data['project']['automation_defaults'] == {
        'ramp': 1.5, 'point_side': 'after', 'entry': {'side': 'outer'},
        'exit': {'side': 'inner', 'ramp': 2.0}}
    assert data['scenes'][0]['exit'] == {'side': 'outer', 'ramp': 0.5}
    assert data['scenes'][0]['automations'][0]['track_id'] == [1, 2]
    assert data['markers'][1]['stretches'][0]['until'] == 2
    assert data['markers'][2]['stretches'][0]['until'] == 'end'

    q = Project.load(tmp_path / "q.mixlab")
    qa, qb = q.tracks
    assert q.point_side == "after" and q.exit_default.duration == 2.0
    (qscene,) = q.scenes
    assert qscene.exit.side == "outer" and len(qscene.values) == 3
    use2, dip2 = q.stretches
    assert use2.scene is qscene and use2.end is q.get_marker(2) and use2.entry.side == "inner"
    assert use2.value_for(qa.volume_effect.parameters[0]).value == 12.0
    assert use2.value_for(qb.volume_effect.parameters[0]).value == 8.0
    assert dip2.end is None
    for t, qt in ((a, qa), (b, qb)):
        for e, qe in zip(t.effects, qt.effects):
            rebuild_parameter_envelope(e.parameters[0], project)
            assert qe.parameters[0].envelope == e.parameters[0].envelope


# ----------------------------------------------------------------------
# Where edits go
# ----------------------------------------------------------------------

class Clock:
    """A controller reduced to a position"""
    current_position = 0.0

    def apply_param(self, *args):
        pass

    def param_value(self, *args):
        return None


def service_setup():
    from mixlab.services import ParameterService
    project, track, effect, param, m = setup(ramp=0.0)
    clock = Clock()
    project.param_service = ParameterService(project, clock)
    return project, track, effect, param, m, clock


def test_edits_go_to_the_stretch_setting_the_parameter_else_point_else_base():
    project, track, effect, param, m, clock = service_setup()
    service = project.param_service
    scene = Scene("Talk")
    scene.set_value(track, effect, param, -10.0)
    project.scenes.append(scene)
    use = stretch(project, track, effect, param, m[20.0], m[30.0], None, scene=scene)
    auto = Automation(m[10.0], track, effect, param, -3.0)
    param.automations.append(auto)
    rebuild_parameter_envelope(param, project)

    clock.current_position = 5.0
    assert service.context(track, effect, param).target.kind == "base"
    clock.current_position = 15.0
    ctx = service.context(track, effect, param)
    assert ctx.target.owner is auto and ctx.value == -3.0 and ctx.where() == f" (marker {m[10.0].number})"
    clock.current_position = 25.0
    ctx = service.context(track, effect, param)
    assert ctx.target.owner is use and ctx.value == -10.0
    assert ctx.where() == f" (Talk at M{m[20.0].number} only)"
    # Changing it here: an override for this use only
    ctx.value = -12.0
    assert use.own_value(param).value == -12.0 and scene.own_value(param).value == -10.0
    assert value_at(param.envelope, 25.0) == -12.0

    # Shift+E: the scene for all its uses, then the point automation, the base
    assert service.next_target(track, effect, param).kind == "scene"
    service.context(track, effect, param).value = -8.0
    assert scene.own_value(param).value == -8.0
    assert service.next_target(track, effect, param).kind == "point"
    assert service.next_target(track, effect, param).kind == "base"
    assert service.next_target(track, effect, param).kind == "stretch"
    service.next_target(track, effect, param)
    # The choice lapses out of the stretch
    clock.current_position = 35.0
    assert service.context(track, effect, param).target.kind == "point"
    assert service.choice is None


def test_a_stretch_not_setting_a_parameter_is_offered_and_gets_it():
    project, track, effect, param, m, clock = service_setup()
    service = project.param_service
    pan = track.pan_effect.parameters[0]
    s = stretch(project, track, effect, param, m[20.0], m[30.0], -10.0)
    clock.current_position = 25.0
    # The pan is not in the stretch: edits go to its base value...
    assert service.context(track, track.pan_effect, pan).target.kind == "base"
    # ...unless the stretch is chosen
    target = service.next_target(track, track.pan_effect, pan)
    assert target.owner is s and not target.sets() and target.value == 50.0
    target.value = 20.0
    assert s.own_value(pan).value == 20.0


def test_making_a_change_an_automation_puts_back_what_it_touched():
    from mixlab.automation_ui import note_change, take_pending
    project, track, effect, param, m, clock = service_setup()

    class Interface:
        def __init__(self):
            self.project, self.param_service, self.pending = project, project.param_service, {}

        def current_marker(self):
            return max((x for x in project.markers if x.time <= clock.current_position),
                       key=lambda x: x.time)

    interface = Interface()
    clock.current_position = 10.0
    ctx = project.param_service.context(track, effect, param)
    note_change(interface, track, effect, param)
    ctx.value = -6.0                                  # the base value, on the way
    note_change(interface, track, effect, param)       # (a second change: same snapshot)
    ctx.value = -7.0
    take_pending(interface, track, effect, param)
    assert param._base_value == 0.0
    # Elsewhere, a change is not put back
    note_change(interface, track, effect, param)
    ctx.value = -6.0
    clock.current_position = 20.0
    take_pending(interface, track, effect, param)
    assert param._base_value == -6.0
