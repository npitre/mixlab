# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Linked parameters (links.py)"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mixlab import links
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
            manager.process_key('enter')                # (the one found: ticked)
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


def _with_more_tracks(ui, *names):
    from mixlab.project import Track
    for name in names:
        track = Track(name, "b.wav")
        track.ensure_builtin_effects()
        ui.project.add_track(track)
    ui.controller.reload_tracks()
    ui.history.note(ui.project)
    return ui.project.tracks


def _tick(ui, *names):
    """The rows of the list open, those of these tracks ticked or
    unticked, then Enter"""
    manager = ui.mode_manager
    screen = manager.get_current_mode()
    rows = [screen._row_text(*row) for row in screen.filtered_items]
    for name in names:
        at = next(i for i, (label, _) in enumerate(screen.filtered_items) if label.startswith(name))
        for key in ['home'] + ['down'] * at + [' ']:
            manager.process_key(key)
    manager.process_key('enter')
    return rows


def _groups(project):
    return sorted(sorted(f"{m.track.name} {m.param.name}" for m in g.members) for g in project.links)


def test_a_track_linked_with_several_at_once(project_dir):
    """:link-track: those ticked linked, one of them or the track giving
    its values; those unticked unlinked; each time one step for undo"""
    from mixlab.link_ui import link_track
    ui, a, b = _linking(project_dir)
    try:
        project, manager = ui.project, ui.mode_manager
        a, b, c, d = _with_more_tracks(ui, "Tone C", "Tone D")
        for level, track in enumerate((a, b, c, d)):
            _vol(track)[2]._base_value = -float(level)
            ui.param_service.refresh(*_vol(track))
        ui.history.note(project)
        link_track(ui, a)
        rows = _tick(ui, "Tone B", "Tone C")
        assert rows[-3:] == ["[ ] Tone B", "[ ] Tone C", "[ ] Tone D"]
        # Cancelled at the question: nothing done
        assert [label for label, _ in manager.get_current_mode().filtered_items] == [
            f"Keep Tone {n}'s values (the others take them)" for n in "ABC"]
        manager.process_key('escape')
        assert not project.links and ui.status_message == "Links unchanged"
        link_track(ui, a)
        _tick(ui, "Tone B", "Tone C")
        for key in ('down', 'down', 'down', 'enter'):       # (the first goes to the list)
            manager.process_key(key)
        assert ui.status_message == (
            "Tone A linked with Tone C: 2 parameters, Tone B: 2 parameters; "
            "effects Tone C, Tone B lack: Lowpass filter, Lowpass filter")
        assert [_vol(t)[2]._base_value for t in (a, b, c, d)] == [-2.0, -2.0, -2.0, -3.0]
        assert _groups(project) == [[f"Tone {n} gain-db" for n in "ABC"],
                                    [f"Tone {n} right-%" for n in "ABC"]]
        # One out, one in: whose values is asked again, both ways round
        link_track(ui, a)
        assert _tick(ui, "Tone B", "Tone D")[-3:] == ["[x] Tone B", "[x] Tone C", "[ ] Tone D"]
        first = manager.get_current_mode().filtered_items[0][0]
        assert first.startswith("Keep Tone A's values (Tone D loses its values for ")
        manager.process_key('down')
        manager.process_key('enter')
        assert ui.status_message == ("Tone A linked with Tone D: 2 parameters; "
                                     "no longer linked with Tone B; "
                                     "effects Tone D lacks: Lowpass filter, Lowpass filter")
        assert [_vol(t)[2]._base_value for t in (a, b, c, d)] == [-2.0] * 4
        assert _groups(project)[0] == [f"Tone {n} gain-db" for n in "ACD"]
        manager.process_key('c-z')
        assert _groups(project)[0] == [f"Tone {n} gain-db" for n in "ABC"]
        # All out
        link_track(ui, a)
        _tick(ui, "Tone B", "Tone C")
        assert not project.links
        assert ui.status_message == "Tone A no longer linked with Tone B, Tone C"
    finally:
        ui.controller.disconnect()


def test_a_track_linked_in_part_or_with_others(project_dir):
    """A pan linked with Shift+L: the track is not ticked, its row says it;
    ticked, the rest is linked and that link stays.  Two groups are not
    merged, and taking a track out of ours may be what frees it"""
    from mixlab import links
    from mixlab.link_ui import link_track
    ui, a, b = _linking(project_dir)
    try:
        project = ui.project
        a, b, c, d = _with_more_tracks(ui, "Tone C", "Tone D")
        for t in (a, b, c, d):
            links.copy_values(project, links.LinkMember(*_vol(a)), links.LinkMember(*_vol(t))) \
                if t is not a else None
            _pan(t)[2]._base_value = 50.0
        links.link(project, _pan(a), _pan(b), -1.0, 100.0, keep_here=True)
        links.link(project, _vol(c), _vol(d), 1.0, 0.0, keep_here=True)
        link_track(ui, a)
        assert _tick(ui, "Tone B", "Tone C")[-3:] == [
            "[ ] Tone B (1 of 2 parameters linked)", "[ ] Tone C", "[ ] Tone D"]
        assert ui.status_message == (
            "Tone A linked with Tone B: 1 parameter, Tone C: 1 parameter; "
            "not linked (linked to others already): Tone C: Volume/Gain gain-db; "
            "effects Tone B, Tone C lack: Lowpass filter, Lowpass filter")
        assert links.group_of(project, _pan(a)[2]).member(_pan(b)[2]).a == -1.0
        # B taken out: A's volume is then free to join C's and D's
        link_track(ui, a)
        _tick(ui, "Tone B", "Tone C")
        assert ui.status_message == ("Tone A linked with Tone C: 1 parameter; "
                                     "no longer linked with Tone B; "
                                     "effects Tone C lacks: Lowpass filter, Lowpass filter")
        assert _groups(project) == [["Tone A gain-db", "Tone C gain-db", "Tone D gain-db"],
                                    ["Tone A right-%", "Tone C right-%"]]
    finally:
        ui.controller.disconnect()


def test_tracks_linked_with_fades_of_other_lengths(project_dir):
    """A fade's length changed moves its time (its middle stays): linked,
    both fades still have the time and the length of the track's own"""
    from mixlab.fades import FADE_IN, LENGTH, TIME
    from mixlab.link_ui import link_track
    from mixlab import pieces
    ui, a, b = _linking(project_dir)
    try:
        for track, length in ((a, 100.0), (b, 1000.0)):
            pieces.set_cut(track, FADE_IN, 2.0, length)
        ui.controller.reload_tracks()
        fades = [pieces.fade(t, FADE_IN) for t in (a, b)]
        values = [fades[0].get_parameter(n)._base_value for n in (TIME[FADE_IN], LENGTH)]
        link_track(ui, a)
        _tick(ui, "Tone B")
        ui.mode_manager.process_key('up')
        ui.mode_manager.process_key('enter')
        assert "linked with Tone B" in ui.status_message
        for fade in fades:
            assert [fade.get_parameter(n)._base_value
                    for n in (TIME[FADE_IN], LENGTH)] == pytest.approx(values)
    finally:
        ui.controller.disconnect()


@pytest.fixture
def show(project_dir):
    from mixlab.interface import MixLabInterface
    interface = MixLabInterface(output="none")
    assert interface.load_project(project_dir / "test.mixlab")
    for marker in list(interface.project.markers):
        if marker.number:
            interface.param_service.refresh_automations(
                interface.project.remove_marker(marker.number))
    interface.project.default_automation_step_ramp = 0.0
    yield interface
    interface.controller.disconnect()


def played(param, time):
    from mixlab.layers import curve_value
    from mixlab.services import envelope_points
    points = envelope_points(param)
    return curve_value(points, param._base_value, time) if points else param._base_value


def on_marker(ui, marker, track, effect, param, value):
    from mixlab.project import Automation
    auto = Automation(marker, track, effect, param, value)
    marker.automations.append(auto)
    param.automations.append(auto)
    param.automations.sort(key=lambda a: a.marker.time)


def test_a_copy_keeps_the_values_of_a_linked_parameter(show):
    """:copy-show, the partner first in the list and at the end of its
    range: the values are not taken from it"""
    from mixlab import pieces_ui
    ui, project = show, show.project
    first, second = project.tracks[:2]
    held, free = (t.pan_effect.parameters[0] for t in (first, second))
    free._base_value = 60.0
    links.link(project, (second, second.pan_effect, free), (first, first.pan_effect, held),
               1.0, 50.0, True)
    a, m, b, c = (ui.add_marker(n, t) for n, t in (("A", 1.0), ("M", 1.5), ("B", 2.0), ("C", 3.0)))
    on_marker(ui, m, second, second.pan_effect, free, 80.0)
    ui.param_service.refresh(second, second.pan_effect, free)
    pieces_ui._copy_show_to(ui, pieces_ui._show_tracks(ui), 1.0, 2.0, 3.0, "A")
    assert [played(free, t) for t in (0.5, 1.7, 2.5, 3.2, 3.7, 4.5)] == [60, 80, 80, 60, 80, 80]
    assert played(held, 3.7) == 100


def test_a_copy_where_a_linked_piece_is_not(show):
    """A track linked with a piece heard far from the copy: the copy has its
    automation"""
    from mixlab import pieces, pieces_ui
    from mixlab.layers import Stretch
    ui, project = show, show.project
    first, second = project.tracks[:2]
    pieces.make_pieced(project, first)
    piece, _ = pieces.split(project, first, 1.0, ui.controller._resolve_file)
    ours, theirs = piece.volume_effect.parameters[0], second.volume_effect.parameters[0]
    links.link(project, (piece, piece.volume_effect, ours), (second, second.volume_effect, theirs),
               1.0, 0.0, True)
    a, b, c, d, e = (ui.add_marker(n, t) for n, t in (("A", 1.5), ("B", 2.0), ("C", 3.0),
                                                      ("D", 4.0), ("E", 5.0)))
    for marker, value in ((a, -20.0), (c, 0.0), (e, -3.0)):
        on_marker(ui, marker, piece, piece.volume_effect, ours, value)
    project.add_stretch(Stretch(b, c)).set_value(piece, piece.volume_effect, ours, -12.0)
    ui.param_service.refresh(piece, piece.volume_effect, ours)
    pieces_ui._copy_show_to(ui, pieces_ui._show_tracks(ui), 1.5, 2.5, 4.0, "A")
    assert [played(theirs, t) for t in (1.7, 4.2, 4.7, 5.5, 6.5)] == [-20, -20, -12, 0, -3]
