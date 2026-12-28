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
    from mixlab.modes.linked import LinkedMode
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
            # Shift+L again: the list of them; d twice unlinks
            manager.process_key('L')
            assert isinstance(manager.current_mode, LinkedMode)
            manager.process_key('d')
            assert ui.project.links and "again" in ui.status_message
            manager.process_key('d')
            assert ui.project.links == [] and "unlinked" in ui.status_message
            assert isinstance(manager.current_mode, TracksView)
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


def test_the_screen_of_linked_parameters(project_dir):
    from helpers import shown
    from mixlab import links
    from mixlab.modes.effect import EffectListMode, EffectParameterMode, ParamAdjustMode
    from mixlab.modes.linked import LinkedMode
    ui, a, b = _linking(project_dir)
    try:
        project, manager, key = ui.project, ui.mode_manager, ui.mode_manager.process_key
        pa, pb = _pan(a)[2], _pan(b)[2]
        links.link(project, _pan(a), _pan(b), 1.0, 0.0, keep_here=True)
        ui.history.note(project)
        # From the parameters screen, the line under it
        screen = EffectParameterMode(ui, 0, a.effects.index(a.pan_effect))
        manager.push_mode(screen)
        assert "    linked with Tone B: Pan right-%" in shown(screen)[0]
        while screen.on_source is not screen.LINKED:
            key('down')
        key('enter')
        mode = manager.current_mode
        assert isinstance(mode, LinkedMode)
        lines, at = shown(mode)
        assert lines[0] == "Linked parameters (2)"
        assert lines[at].startswith("> Tone A: Pan right-% = ")
        assert lines[at + 1].endswith("(same value)")
        # Its value: the other follows
        key('v')
        assert isinstance(manager.current_mode, ParamAdjustMode)
        for k in ("3", "0", "enter"):
            key(k)
        assert manager.current_mode is mode and (pa._base_value, pb._base_value) == (30.0, 30.0)
        # How it follows: mirrored
        key('down')
        assert ui._get_current_track() is b
        key('t')
        typed(manager, "mirrored")
        key('enter')
        assert manager.current_mode is mode and (pa._base_value, pb._base_value) == (30.0, 70.0)
        assert "mirrored around 50" in shown(mode)[0][at + 1]
        key('c-z')
        assert (pa._base_value, pb._base_value) == (30.0, 30.0) and manager.current_mode is mode
        # Its track's effects, on that one; Left comes back
        key('enter')
        there = manager.current_mode
        assert isinstance(there, EffectListMode) and there._get_current_track() is b
        assert b.effects[there.selected_effect_idx] is b.pan_effect
        key('left')
        assert manager.current_mode is mode and mode.selected is pb
        # One more; then there are three, each unlinked by itself
        key('a')
        for text in ("tone a volume gain-db", "same", "keep tone b: pan"):
            chooser = manager.current_mode
            typed(manager, text)
            key('enter')
            if manager.current_mode is chooser:     # (several rows: the first)
                key('enter')
        assert manager.current_mode is mode, manager.current_mode.title
        assert len(project.links[0].members) == 3 and len(shown(mode)[0]) == 5
        key('d')
        key('up')
        key('d')                    # (another one: asked again)
        assert len(project.links[0].members) == 3
        key('d')
        assert manager.current_mode is mode and len(project.links[0].members) == 2
        assert links.group_of(project, pa) is None and pa._base_value == 30.0
        key('d')
        key('d')
        assert project.links == [] and manager.current_mode is screen
        assert screen.on_source is None or not shown(screen)[0][-1].startswith("> linked")
    finally:
        ui.controller.disconnect()


@pytest.fixture
def linked_ui(project_dir):
    """Two tracks, their volumes linked (b = a), the first one current"""
    from mixlab import links
    ui, a, b = _linking(project_dir)
    links.link(ui.project, _vol(a), _vol(b), 1.0, 0.0, keep_here=True)
    ui.history.note(ui.project)
    ui.select_track(0)
    ui.last_touched = 'volume'
    yield ui, a, b
    ui.controller.disconnect()


def _choose_row(manager, text):
    chooser = manager.current_mode
    typed(manager, text)
    manager.process_key('enter')
    if manager.current_mode is chooser:
        manager.process_key('enter')


def test_leaving_the_linked_screen_leaves_the_current_track_as_it_was(linked_ui):
    ui, a, b = linked_ui
    key = ui.mode_manager.process_key
    for leave in ('left', 'escape'):
        key('L')
        key('down')
        assert ui._get_current_track() is b
        key(leave)
        assert ui._get_current_track() is a
    # Unlinked, which closes it
    for k in ('L', 'down', 'd', 'd'):
        key(k)
    assert ui.project.links == [] and ui._get_current_track() is a


def test_the_linked_screen_over_a_value_being_adjusted_keeps_it(linked_ui):
    from mixlab.modes.effect import EffectParameterMode, ParamAdjustMode
    from mixlab.modes.linked import LinkedMode
    ui, a, b = linked_ui
    manager, key = ui.mode_manager, ui.mode_manager.process_key
    va, vb = _vol(a)[2], _vol(b)[2]
    screen = EffectParameterMode(ui, 0, a.effects.index(a.volume_effect))
    manager.push_mode(screen)
    before = va._base_value
    key('enter')
    assert isinstance(manager.current_mode, ParamAdjustMode)
    key('s-up')
    kept = va._base_value
    key('L')
    assert isinstance(manager.current_mode, LinkedMode)
    key('d')
    key('d')
    assert manager.current_mode is screen and ui.project.links == []
    assert va._base_value == vb._base_value == kept != before
    # Each a step of its own to undo
    key('c-z')
    assert ui.project.links and va._base_value == vb._base_value == kept
    key('c-z')
    assert va._base_value == vb._base_value == before


def test_escape_puts_back_a_linked_one_its_range_stopped(linked_ui):
    from mixlab import links
    from mixlab.modes.effect import ParamAdjustMode
    ui, a, b = linked_ui
    va, vb = _vol(a)[2], _vol(b)[2]
    links.unlink(ui.project, vb)
    vb._base_value = 0.0
    links.link(ui.project, _vol(b), _vol(a), 1.0, 30.0, keep_here=True)     # a = b + 30: 24 at most
    assert (va._base_value, vb._base_value) == (24.0, 0.0)
    ui.mode_manager.push_mode(ParamAdjustMode(ui, *_vol(a)))
    ui.mode_manager.process_key('down')
    assert vb._base_value < 0
    ui.mode_manager.process_key('escape')
    assert (va._base_value, vb._base_value) == (24.0, 0.0)


def test_back_from_a_linked_one_the_selection_is_where_it_was(linked_ui):
    from mixlab import links
    from mixlab.modes.effect import EffectListMode
    ui, a, b = linked_ui
    manager, key = ui.mode_manager, ui.mode_manager.process_key
    links.link(ui.project, _vol(a), _pan(a), 1.0, 0.0, keep_here=True)
    screen = EffectListMode(ui, 0)
    manager.push_mode(screen)
    pan = a.effects.index(a.pan_effect)
    screen.selected_effect_idx = pan
    ui.last_touched = 'volume'
    manager.process_key('L')
    if manager.current_mode.automation_target()[2] is not _vol(a)[2]:
        while manager.current_mode.automation_target()[2] is not _vol(a)[2]:
            key('down')
    key('enter')
    assert manager.current_mode.selected_effect_idx == a.effects.index(a.volume_effect)
    key('left')
    key('left')
    assert manager.current_mode is screen and screen.selected_effect_idx == pan


def test_a_formula_typed_and_how_one_follows_changed(linked_ui):
    from mixlab import links
    ui, a, b = linked_ui
    manager, key = ui.mode_manager, ui.mode_manager.process_key
    va, vb = _vol(a)[2], _vol(b)[2]

    def custom(text):
        """The formula of b from a, after typing it (None: refused)"""
        key('t')
        _choose_row(manager, "custom")
        for ch in text:
            key(ch)
        key('enter')
        if manager.current_mode is not screen:
            while manager.current_mode is not screen:
                key('escape')
            return None
        m = links.group_of(ui.project, va)
        return m.member(vb).a, m.member(vb).b

    key('L')
    screen = manager.current_mode
    key('down')
    assert custom("1,5 0") == (1.5, 0.0)
    assert ui.status_message.startswith("Tone B: Volume/Gain gain-db: 1.5 × the other (from Tone A")
    assert custom("0.5, -3") == (0.5, -3.0)
    for wrong in ("2 3 4", "nan", "inf 1", "0 1", "1 x"):
        assert custom(wrong) is None, wrong
    # Unlinked meanwhile by remote control, a third keeping the group
    links.link(ui.project, _vol(a), _pan(a), 1.0, 0.0, keep_here=True)
    key('t')
    links.unlink(ui.project, vb)
    _choose_row(manager, "same")
    assert "no more" in ui.status_message


def test_the_automation_line_says_where_edits_go(linked_ui):
    from helpers import shown
    from mixlab.modes.effect import EffectParameterMode
    from mixlab.project import Automation
    ui, a, b = linked_ui
    marker = ui.project.add_marker("Drop", 1.0)
    auto = Automation(marker, *_vol(a), -20.0)
    marker.automations.append(auto)
    _vol(a)[2].automations.append(auto)
    ui.param_service.refresh(*_vol(a))
    ui.controller.seek(2.5)
    screen = EffectParameterMode(ui, 0, a.effects.index(a.volume_effect))
    ui.mode_manager.push_mode(screen)

    def line():
        return next(x for x in shown(screen)[0] if "Drop" in x)
    assert "edits go to" not in line()
    ui.mode_manager.process_key('E')
    assert "(edits go to the base value)" in line()
