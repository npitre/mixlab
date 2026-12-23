# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Linked parameters (links.py)"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mixlab.project import Project

from helpers import in_loop, typed


def _linking(project_dir):
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    assert ui.load_project(project_dir / "test.mixlab")
    a, b = ui.project.tracks
    return ui, a, b


def _vol(track):
    return (track, track.volume_effect, track.volume_effect.parameters[0])


def _pan(track):
    return (track, track.pan_effect, track.pan_effect.parameters[0])


def test_linked_parameters_move_together_whichever_is_edited(project_dir):
    from mixlab import links
    from mixlab.layers import Stretch
    ui, a, b = _linking(project_dir)
    try:
        project, params = ui.project, ui.param_service
        # Values differ: b keeps its own (its automation at Back), a takes them
        links.link(project, _vol(b), _vol(a), 1.0, 0.0, keep_here=True)
        pa, pb = _vol(a)[2], _vol(b)[2]
        assert [x.value for x in pa.automations] == [x.value for x in pb.automations] == [-6.0]
        # Editing either moves both, through the refresh every edit ends with
        pb._base_value = -3.0
        params.refresh(*_vol(b))
        assert pa._base_value == -3.0
        pa._base_value = 2.0
        params.refresh(*_vol(a))
        assert pb._base_value == 2.0
        assert ui.controller.param_value(*_vol(b), 1.0) == pytest.approx(2.0)
        # A stretch value set on one is the other's too; removed, gone from both
        s = project.add_stretch(Stretch(project.get_marker(1), project.get_marker(2)))
        s.set_value(*_vol(a), -9.0)
        params.refresh_automations(s.all_values())
        assert s.own_value(pb).value == -9.0
        project.remove_stretch(s)
        params.refresh(*_vol(b))
        assert pa.envelope == pb.envelope
        # Changed without a refresh (a remote script): brought in step after
        pb._base_value = 1.0
        links.sync_all(project)
        assert pa._base_value == 1.0
        # Saved and loaded
        project.save(project_dir / "linked.mixlab")
        from mixlab.project import Project
        again = Project.load(project_dir / "linked.mixlab")
        (group,) = again.links
        assert sorted(m.track.track_id for m in group.members) == [1, 2]
        # Unlinking: each keeps its values, and they no longer follow
        links.unlink(project, pa)
        assert project.links == [] and pa._base_value == 1.0
        pa._base_value = 5.0
        params.refresh(*_vol(a))
        assert pb._base_value == 1.0
    finally:
        ui.controller.disconnect()


def test_link_formulas_groups_join_but_never_merge(project_dir):
    from mixlab import links
    ui, a, b = _linking(project_dir)
    try:
        project, params = ui.project, ui.param_service
        mix = project.mix_track
        # Mirrored pans: R20 here is L20 there
        links.link(project, _pan(a), _pan(mix), -1.0, 100.0, keep_here=True)
        _pan(a)[2]._base_value = 70.0
        params.refresh(*_pan(a))
        assert _pan(mix)[2]._base_value == pytest.approx(30.0)
        # Another parameter joins the group, related to the member it is linked to:
        # the same as the mix's, so mirrored from a's
        links.link(project, _pan(mix), _pan(b), 1.0, 0.0, keep_here=True)
        assert _pan(b)[2]._base_value == pytest.approx(30.0)
        _pan(b)[2]._base_value = 40.0
        params.refresh(*_pan(b))
        assert (_pan(a)[2]._base_value, _pan(mix)[2]._base_value) == pytest.approx((60.0, 40.0))
        # Offsets, kept within the parameter's range (no bounce back)
        links.link(project, _vol(a), _vol(b), 1.0, 6.0, keep_here=True)
        _vol(a)[2]._base_value = 0.0
        params.refresh(*_vol(a))
        assert _vol(b)[2]._base_value == 6.0
        lo, hi = links.param_range(*_vol(a)[1:])
        _vol(a)[2]._base_value = hi
        params.refresh(*_vol(a))
        assert _vol(b)[2]._base_value == hi                  # clamped
        params.refresh(*_vol(b))
        assert _vol(a)[2]._base_value == hi                  # not pulled back
        # A value set outside the declared range is copied as it is
        _vol(a)[2]._base_value = hi + 10
        params.refresh(*_vol(a))
        assert _vol(b)[2]._base_value == hi + 16
        # Two groups never merge
        with pytest.raises(ValueError, match="unlink one first"):
            links.link(project, _vol(a), _pan(a), 1.0, 0.0, keep_here=True)
        with pytest.raises(ValueError, match="already"):
            links.link(project, _vol(a), _vol(b), 1.0, 0.0, keep_here=True)
        # An effect removed takes its parameter out of its group
        lp = a.effects[2]
        links.link(project, (a, lp, lp.parameters[0]), (a, a.effects[3], a.effects[3].parameters[0]),
                   1.0, 0.0, keep_here=True)
        a.effects.remove(lp)
        links.prune(project)
        assert links.group_of(project, a.effects[2].parameters[0]) is None
    finally:
        ui.controller.disconnect()


def test_shift_l_links_the_current_parameter_and_unlinks_it(project_dir):
    from mixlab.modes.track import TracksView
    ui, a, b = _linking(project_dir)
    try:
        def keys():
            manager = ui.mode_manager
            assert isinstance(manager.get_current_mode(), TracksView)
            ui.select_track(0)
            manager.process_key('l')                        # a's pan: R5, the current parameter
            manager.process_key('L')
            typed(manager, "tone b pan")                    # the other track's pan
            manager.process_key('enter')
            assert "from" in manager.current_mode.title     # the formula
            manager.process_key('down')                     # (into the list)
            manager.process_key('enter')                    # same value
            # a is R5, b centred: which values to keep
            assert "which to keep" in manager.current_mode.title
            manager.process_key('enter')                # (into the list) ...
            manager.process_key('enter')                # ... keep the first one's
            assert _pan(b)[2]._base_value == 55.0
            assert "linked with Tone B: Pan right-%" in ui.status_message
            # b's pan key moves a's too, and says so
            ui.select_track(1)
            manager.process_key('j')
            assert _pan(a)[2]._base_value == 50.0 and "(linked with Tone A" in ui.status_message
            # Shift+L again: unlink, first in the list
            manager.process_key('L')
            typed(manager, "unlink")
            manager.process_key('enter')
            assert ui.project.links == [] and "unlinked" in ui.status_message
        in_loop(keys)
    finally:
        ui.controller.disconnect()


def test_linking_a_whole_track_from_the_action_list(project_dir):
    ui, a, b = _linking(project_dir)
    try:
        def keys():
            manager = ui.mode_manager
            ui.select_track(0)
            manager.process_key(':')
            typed(manager, "link this track")
            manager.process_key('enter')
            typed(manager, "tone b")
            manager.process_key('enter')
            # Their volumes differ (b's automation at Back only): keep a's
            assert "which to keep" in manager.current_mode.title
            manager.process_key('enter')                # (into the list) ...
            manager.process_key('enter')                # ... keep the first one's
            # Volume and pan are in common; a's filters are not on b
            assert "2 parameters" in ui.status_message and "Lowpass" in ui.status_message
            assert [x.value for x in _vol(b)[2].automations] == [-20.0, -6.0]
        in_loop(keys)
    finally:
        ui.controller.disconnect()


def test_the_file_holds_a_linked_groups_values_once(project_dir):
    import yaml
    from mixlab import links
    from mixlab.layers import Stretch
    from mixlab.project import Project
    ui, a, b = _linking(project_dir)
    try:
        project = ui.project
        links.link(project, _vol(a), _vol(b), 1.0, 3.0, keep_here=True)
        s = project.add_stretch(Stretch(project.get_marker(1), project.get_marker(2)))
        s.set_value(*_vol(a), -9.0)
        ui.param_service.refresh(*_vol(a))
        project.save(project_dir / "once.mixlab")
        text = (project_dir / "once.mixlab").read_text()
        data = yaml.safe_load(text)
        # b's (track 2) gain values are not written: a's only
        for m in data['markers']:
            for entry in m.get('automations') or []:
                assert entry['track_id'] in (1, [1])
                for st in m.get('stretches') or []:
                    for e in st.get('automations') or []:
                        assert e['track_id'] == 1
        # Loaded, b has them again, through its formula
        again = Project.load(project_dir / "once.mixlab")
        pa = again.get_track_by_id(1).volume_effect.parameters[0]
        pb = again.get_track_by_id(2).volume_effect.parameters[0]
        assert [x.value for x in pb.automations] == [x.value + 3 for x in pa.automations]
        (st,) = [x for x in again.stretches if x.scene is None]
        assert st.own_value(pb).value == -6.0
    finally:
        ui.controller.disconnect()


def test_a_link_member_a_range_clamped_keeps_its_values_in_the_file(project_dir):
    from mixlab import links
    ui, a, b = _linking(project_dir)
    try:
        project, params = ui.project, ui.param_service
        # b = a - 30: b at 0 dB wants a at 30, which the volume's range
        # (up to 24) clamps; then neither is the other converted
        links.link(project, _vol(a), _vol(b), 1.0, -30.0, keep_here=True)
        params.context(*_vol(b)).value = 0.0
        pa, pb = _vol(a)[2], _vol(b)[2]
        assert (pa._base_value, pb._base_value) == (24.0, 0.0)
        project.save(project_dir / "clamped.mixlab")
        again = Project.load(project_dir / "clamped.mixlab")
        qa = again.get_track_by_id(a.track_id).volume_effect.parameters[0]
        qb = again.get_track_by_id(b.track_id).volume_effect.parameters[0]
        assert (qa._base_value, qb._base_value) == (24.0, 0.0)
        assert links.group_of(again, qb) is not None
        # Back in range: b's values follow a's again, and are left out
        params.context(*_vol(a)).value = 10.0
        assert pb._base_value == -20.0
        assert pb in links.followers(project)
    finally:
        ui.controller.disconnect()
