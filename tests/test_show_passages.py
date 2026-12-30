# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""What :cut-show and :copy-show do to the markers, the automation, the
stretches and the scenes, for every place they can have around the passage"""

import random

import pytest

from mixlab import links, pieces, pieces_ui
from mixlab.layers import Ramp, Scene, Stretch, curve_value
from mixlab.project import Automation
from mixlab.services import envelope_points

from test_pieces import bare, ui  # noqa: F401 (fixtures)

NAMES = ("Start", "One", "Two", "Three", "Four", "Five", "Six", "Seven")
END = None          # (a stretch to the end of the project)

# What is done: a cut (start, end), or a copy (start, end, target).  Then,
# for a stretch between each two markers (at 0 to 7 s), where it is
# afterwards: nowhere, in one place, in several.
CUT = {
    # (the passage: from Two to Five)
    (0, 1): [(0, 1)], (1, 2): [(1, 2)],                     # before
    (5, 6): [(2, 3)], (5, 7): [(2, 4)], (6, 7): [(3, 4)],   # after
    (6, END): [(3, END)],
    (3, 4): [], (2, 5): [], (2, 4): [], (3, 5): [],         # inside
    (1, 3): [(1, 2)], (1, 5): [(1, 2)],                     # over its start
    (4, 6): [(2, 3)], (2, 6): [(2, 3)],                     # over its end
    (3, END): [(2, END)],
    (1, 6): [(1, 3)], (0, 7): [(0, 4)], (1, END): [(1, END)],   # over it all
}
CUT_BETWEEN_MARKERS = {
    (0, 1): [(0, 1)], (1, 2): [(1, 2)],
    (5, 6): [(3, 4)], (5, 7): [(3, 5)], (6, 7): [(4, 5)], (6, END): [(4, END)],
    (3, 4): [],
    (1, 3): [(1, 2.5)], (2, 4): [(2, 2.5)],
    (4, 6): [(2.5, 4)], (3, 5): [(2.5, 3)], (3, END): [(2.5, END)],
    (2, 5): [(2, 3)], (1, 6): [(1, 4)], (0, 7): [(0, 5)], (1, END): [(1, END)],
}
COPY_LATER = {
    # (played again at Six, from 6 to 9)
    (0, 1): [(0, 1)], (1, 2): [(1, 2)],
    (5, 6): [(5, 6)], (6, 7): [(9, 10)], (6, END): [(9, END)],
    (5, 7): [(5, 6), (9, 10)],                              # the copy in its middle
    (3, 4): [(3, 4), (7, 8)], (2, 5): [(2, 5), (6, 9)],
    (2, 4): [(2, 4), (6, 8)], (3, 5): [(3, 5), (7, 9)],
    (1, 3): [(1, 3), (6, 7)], (1, 5): [(1, 5), (6, 9)],
    (4, 6): [(4, 6), (8, 9)],
    (3, END): [(3, 6), (7, END)],
    (2, 6): [(2, 9)], (1, 6): [(1, 9)], (0, 7): [(0, 10)], (1, END): [(1, END)],
}
COPY_NEXT = {
    # (played again right after itself, at Five, from 5 to 8)
    (0, 1): [(0, 1)], (1, 2): [(1, 2)],
    (5, 6): [(8, 9)], (5, 7): [(8, 10)], (6, 7): [(9, 10)], (6, END): [(9, END)],
    (3, 4): [(3, 4), (6, 7)], (2, 4): [(2, 4), (5, 7)], (3, 5): [(3, 5), (6, 8)],
    (1, 3): [(1, 3), (5, 6)],
    (4, 6): [(4, 5), (7, 9)], (3, END): [(3, 5), (6, END)],
    (2, 5): [(2, 8)], (1, 5): [(1, 8)], (2, 6): [(2, 9)],
    (1, 6): [(1, 9)], (0, 7): [(0, 10)], (1, END): [(1, END)],
}
COPY_EARLIER = {
    # (played again at One, from 1 to 4; the passage itself is then at 5)
    (0, 1): [(0, 1)], (1, 2): [(4, 5)],
    (5, 6): [(8, 9)], (5, 7): [(8, 10)], (6, 7): [(9, 10)], (6, END): [(9, END)],
    (3, 4): [(2, 3), (6, 7)], (2, 5): [(1, 4), (5, 8)],
    (2, 4): [(1, 3), (5, 7)], (3, 5): [(2, 4), (6, 8)],
    (1, 3): [(1, 2), (4, 6)], (4, 6): [(3, 4), (7, 9)], (2, 6): [(1, 4), (5, 9)],
    (3, END): [(2, 4), (6, END)],
    (1, 5): [(1, 8)], (1, 6): [(1, 9)], (0, 7): [(0, 10)], (1, END): [(1, END)],
}
CASES = {"cut": ((2.0, 5.0), CUT), "cut between markers": ((2.5, 4.5), CUT_BETWEEN_MARKERS),
         "copy later": ((2.0, 5.0, 6.0), COPY_LATER), "copy next": ((2.0, 5.0, 5.0), COPY_NEXT),
         "copy earlier": ((2.0, 5.0, 1.0), COPY_EARLIER)}


@pytest.fixture
def show(ui, bare, monkeypatch):  # noqa: F811
    """No sound cut: only what goes with it"""
    monkeypatch.setattr(ui.controller, "reload_tracks", lambda *a, **k: None)
    monkeypatch.setattr(ui.controller, "get_length", lambda: 4000.0)
    monkeypatch.setattr(pieces, "fit_show_join", lambda *a: None)
    monkeypatch.setattr(pieces, "copy_passage", lambda *a: None)
    monkeypatch.setattr(pieces, "file_seconds", lambda path: 4000.0)
    ui.project.default_automation_step_ramp = 0.0
    return ui


def new_markers(ui):
    """Those of the project removed, and One to Seven made"""
    project = ui.project
    for stretch in list(project.stretches):
        project.remove_stretch(stretch)
    for marker in reversed(list(project.markers)):
        if marker.number:
            project.remove_marker(marker.number)
    for t, name in enumerate(NAMES[1:], 1):
        ui.add_marker(name, float(t))
    return list(project.markers)


def do(ui, passage):
    if len(passage) == 2:
        pieces_ui._cut_show(ui, *passage)
    else:
        pieces_ui._copy_show_to(ui, [], *passage, "Two")


def came_from(passage, t):
    """Where what is heard at t afterwards was before"""
    start, end = passage[:2]
    if len(passage) == 2:
        return t if t < start else t + end - start
    target = passage[2]
    return t if t < target else start + t - target if t < target + end - start \
        else t - (end - start)


def value(param, t):
    points = envelope_points(param)
    return curve_value(points, param._base_value, t) if points else param._base_value


@pytest.mark.parametrize("values", ["own", "scene", "both"])
@pytest.mark.parametrize("case", CASES)
def test_a_stretch_everywhere_around_the_passage(show, bare, case, values):  # noqa: F811
    """Where it goes, its scene with it, and what is heard"""
    ui, project = show, show.project
    track, gain, param = bare
    pan = track.pan_effect.parameters[0]
    scene = Scene("Quiet")
    scene.set_value(track, gain, param, -12.0)
    project.scenes.append(scene)
    passage, expected = CASES[case]
    wrong = {}
    for (first, last), places in expected.items():
        markers = new_markers(ui)
        stretch = Stretch(markers[first], markers[last] if last is not END else None,
                          scene if values != "own" else None)
        if values != "scene":
            stretch.set_value(track, gain, param, -12.0)
            stretch.set_value(track, track.pan_effect, pan, 20.0)
        project.add_stretch(stretch)
        ui.param_service.refresh_automations(project.everything_automated())
        # (nothing at the very joins)
        times = [0.05 + k / 10 for k in range(140)]
        was = [(value(param, came_from(passage, t)), value(pan, came_from(passage, t)))
               for t in times]
        do(ui, passage)
        found = sorted((s.start.time, s.end and s.end.time) for s in project.stretches)
        heard = [(value(param, t), value(pan, t)) for t in times]
        if found != places or heard != was:
            wrong[first, last] = (found, places,
                                  [t for t, a, b in zip(times, heard, was) if a != b])
        own = {} if values == "scene" else {param: -12.0, pan: 20.0}
        assert all(s.scene is stretch.scene and {v.parameter: v.value for v in s.values} == own
                   for s in project.stretches)
        assert all(m is None or m in project.markers
                   for s in project.stretches for m in (s.start, s.end))
    assert not wrong


@pytest.mark.parametrize("case, expected", [
    ("cut", [("Start", 0, 0), ("One", 1, 1), ("Two", 2, 2), ("Five", 2, 5), ("Six", 3, 6),
             ("Seven", 4, 7)]),
    ("cut between markers", [("Start", 0, 0), ("One", 1, 1), ("Two", 2, 2), ("Cut", 2.5, 4),
                             ("Five", 3, 5), ("Six", 4, 6), ("Seven", 5, 7)]),
    ("copy later", [("Start", 0, 0), ("One", 1, 1), ("Two", 2, 2), ("Three", 3, 3),
                    ("Four", 4, 4), ("Five", 5, 5), ("Two copy", 6, 2), ("Three copy", 7, 3),
                    ("Four copy", 8, 4), ("Six", 9, 6), ("Seven", 10, 7)]),
    ("copy next", [("Start", 0, 0), ("One", 1, 1), ("Two", 2, 2), ("Three", 3, 3), ("Four", 4, 4),
                   ("Two copy", 5, 2), ("Three copy", 6, 3), ("Four copy", 7, 4), ("Five", 8, 5),
                   ("Six", 9, 6), ("Seven", 10, 7)]),
    ("copy earlier", [("Start", 0, 0), ("Two copy", 1, 2), ("Three copy", 2, 3),
                      ("Four copy", 3, 4), ("One", 4, 1), ("Two", 5, 2), ("Three", 6, 3),
                      ("Four", 7, 4), ("Five", 8, 5), ("Six", 9, 6), ("Seven", 10, 7)]),
])
def test_the_markers_around_the_passage_automate_as_before(show, bare, case,  # noqa: F811
                                                           expected):
    """Each marker sets the volume to minus its number: which are there,
    where, with which value"""
    ui, project = show, show.project
    track, gain, param = bare
    for number, marker in enumerate(new_markers(ui)):
        auto = Automation(marker, track, gain, param, float(-number), "step")
        marker.automations.append(auto)
        param.automations.append(auto)
    ui.param_service.refresh(track, gain, param)
    do(ui, CASES[case][0])
    assert [(m.name, m.time, [-a.value for a in m.automations]) for m in project.markers] == \
        [(name, time, [number]) for name, time, number in expected]
    assert [m.number for m in project.markers] == list(range(len(project.markers)))
    assert [a.marker for a in param.automations] == project.markers


def test_a_stretch_from_inside_a_cut_to_the_end_until_after_the_sound(show, bare,  # noqa: F811
                                                                      monkeypatch):
    """No marker at the cut: one is made, for the stretch to start there"""
    ui, project = show, show.project
    track, gain, param = bare
    talk, after = ui.add_marker("Talk", 4.0), ui.add_marker("After", 7.0)
    project.add_stretch(Stretch(talk, after)).set_value(track, gain, param, -6.0)
    monkeypatch.setattr(pieces_ui, "_known_end", lambda ui: 6.0)
    do(ui, (3.5, 6.0))
    assert [(s.start.name, s.start.time, s.end.time) for s in project.stretches] == \
        [("Cut", 3.5, 4.5)]
    project.to_data()


def test_a_passage_played_again_at_0_after_the_start_markers_value(show, bare):  # noqa: F811
    """The Start marker sets a value; the passage plays at the base one"""
    ui, project = show, show.project
    track, gain, param = bare
    markers = new_markers(ui)
    for marker, volume in ((markers[0], -20.0), (markers[1], 0.0)):
        Automation(marker, track, gain, param, volume, "step").put()
    ui.param_service.refresh(track, gain, param)
    do(ui, (2.0, 3.0, 0.0))
    assert [value(param, t) for t in (0.5, 1.5, 2.5)] == [0.0, -20.0, 0.0]


def test_a_copy_past_the_sound_known_with_a_file_missing(show, bare, monkeypatch):  # noqa: F811
    """The missing file may go on there: the value after the copy put back"""
    ui, project = show, show.project
    track, gain, param = bare
    for (name, time), volume in {("A", 1.0): -10.0, ("B", 2.0): 0.0}.items():
        Automation(ui.add_marker(name, time), track, gain, param, volume, "step").put()
    monkeypatch.setattr(pieces_ui, "_sound_end", lambda ui: 6.0)
    monkeypatch.setattr(ui.controller, "tracks_missing", lambda: [track])
    do(ui, (1.0, 2.0, 6.5))
    assert [value(param, t) for t in (6.0, 7.0, 8.0)] == [0.0, -10.0, 0.0]


def test_a_disabled_automation_at_the_join_gives_its_place(show, bare):  # noqa: F811
    """No marker beside its own for the value put there"""
    ui, project = show, show.project
    track, gain, param = bare
    markers = new_markers(ui)
    Automation(markers[1], track, gain, param, -3.0, "step").put()
    param.automations[0].enabled = False
    Automation(markers[2], track, gain, param, -9.0, "step").put()
    do(ui, (1.0, 2.5))
    assert [(m.name, m.time, [a.value for a in m.automations]) for m in project.markers][:3] == \
        [("Start", 0.0, []), ("One", 1.0, [-9.0]), ("Three", 1.5, [])]


def test_disabled_automations_copied_disabled(show, bare):  # noqa: F811
    ui, project = show, show.project
    track, gain, param = bare
    markers = new_markers(ui)
    auto = Automation(markers[2], track, gain, param, -9.0, "step")
    auto.put()
    auto.enabled = False
    do(ui, (1.0, 3.0, 3.0))
    assert [(a.marker.name, a.time, a.value, a.enabled) for a in param.automations] == \
        [("Two", 2.0, -9.0, False), ("Two copy", 4.0, -9.0, False)]


def draw_automation(draw, where, markers, ramps, passage):
    """Steps and lines drawn at random for a parameter, some disabled, some
    steps with a ramp before them, no longer than from the one before (but
    those at an end of the passage: they keep it, over another sound)"""
    where[2]._base_value = last = 0.0
    for marker in markers:
        if draw.random() < 0.5:
            auto = Automation(marker, *where, float(draw.randrange(-9, 9)),
                              draw.choice(("step", "envelope")))
            auto.put()
            auto.enabled = draw.random() > 0.15
            if auto.enabled:
                if ramps and auto.type == "step" and marker.time not in passage \
                        and draw.random() < 0.7:
                    auto.ramp_duration = draw.random() * (marker.time - last) * 0.95
                    auto.side = "before"
                last = marker.time


@pytest.mark.parametrize("ramps", [False, True])
@pytest.mark.parametrize("formula", [None, (1.0, 0.0), (1.0, 3.0), (-1.0, -5.0),
                                     (1.0, -57.0), (-1.0, 57.0)])   # (held at an end)
@pytest.mark.parametrize("what", ["cut", "copy"])
def test_the_values_around_any_passage(show, bare, what, formula, ramps):  # noqa: F811
    """Steps with or without ramps, lines, stretches, scenes, disabled
    automations and links, drawn at random: the values of what is heard are
    those that were heard with it"""
    ui, project = show, show.project
    track, gain, param = bare
    other = project.tracks[1]
    wheres = [bare, (other, other.volume_effect, other.volume_effect.parameters[0]),
              (track, track.pan_effect, track.pan_effect.parameters[0])]
    draw = random.Random(11)
    for turn in range(120):
        new_markers(ui)
        for marker in project.markers[1:][::-1]:
            project.remove_marker(marker.number)
        for auto in list(project.markers[0].automations):
            auto.remove()
        project.links.clear()
        # (not only times that add up exactly)
        unit = draw.choice((1.0, draw.uniform(0.95, 1.05)))
        times = sorted(draw.choices(range(1, 14), k=8))
        markers = [project.markers[0]] + [ui.add_marker(f"m{t}", t * unit) for t in times]
        project.scenes[:] = [Scene("Quiet"), Scene("Loud")]
        for scene in project.scenes:
            for where in draw.sample(wheres, 2):
                scene.set_value(*where, float(draw.randrange(-8, 5)))
        start, end = (t / 2 * unit for t in sorted(draw.sample(range(28), 2)))
        passage = (start, end)
        if what == "copy":
            passage += (draw.choice([t / 2 * unit for t in range(30)
                                    if not start < t / 2 * unit < end]),)
        for where in wheres:
            draw_automation(draw, where, markers, ramps, passage)
        for _ in range(draw.randrange(4)):
            first, last = sorted(draw.sample(markers, 2), key=lambda m: m.time)
            if first.time < last.time:
                stretch = project.add_stretch(Stretch(first, draw.choice((last, last, None)),
                                                      draw.choice([None, *project.scenes])))
                for where in draw.sample(wheres, 2):
                    stretch.set_value(*where, float(draw.randrange(-8, 9)))
        for stretch in project.stretches if ramps else ():
            # (not where the ramp stays at its marker, over another sound: from
            # an end of the passage or the target, one over all of them, or
            # one that comes in as another goes out)
            first, last = stretch.start.time, stretch.end_time
            over = first <= min(passage) and last >= max(passage)
            if draw.random() < 0.6 and (first not in passage or not (
                    over or any(s.end is stretch.start for s in project.stretches))):
                stretch.entry = Ramp("inner", 0.1 + draw.random() * 0.35)
        if formula:
            links.link(project, wheres[0], wheres[1], *formula, keep_here=draw.random() < 0.5)
        for where in wheres:
            ui.param_service.refresh(*where)
        joins = [start] if what == "cut" else [passage[2], passage[2] + end - start]
        # (not the 10 ms before a join: the change; nor a line or a ramp
        # going on across a cut, with nothing inside)
        kept = [p for _, _, p in wheres if what == "copy"
                or any(a.enabled and start < a.time < end for a in p.automations)
                or not any(a.enabled and a.time >= end and
                           (a.type != "step" or a.ramp_duration) for a in p.automations)]
        times = [t for t in (0.013 + k / 8 for k in range(170))
                 if not any(j - 0.02 < t <= j for j in joins)]
        was = [[value(p, came_from(passage, t)) for t in times] for p in kept]
        told = turn, passage, [[(a.marker.number, a.time, a.type, a.value, a.ramp_duration,
                                 a.enabled) for a in p.automations] for _, _, p in wheres], [
            (s.start.number, s.start.time, s.end_time, s.scene and s.scene.name,
             [v.value for v in s.values]) for s in project.stretches]
        do(ui, passage)
        for p, before in zip(kept, was):
            assert [value(p, t) for t in times] == pytest.approx(before, abs=1e-6), told
        for marker in project.markers:
            there = [a.parameter for a in marker.automations]
            assert len(there) == len(set(there)), told
        assert [m.number for m in project.markers] == list(range(len(project.markers)))
        saved = project.to_data()
        links.sync_all(project)
        assert project.to_data() == saved, told


@pytest.mark.parametrize("passage, shift, made", [
    ((1.5, 3.0), -1.5, ["Cut"]),
    ((3.0, 5.0, 5.5), 2.5, ["Join", "Join"]),       # (the other is at the copy's end)
])
def test_a_stretch_coming_in_slowly_over_one_cut_there(show, bare, passage,  # noqa: F811
                                                       shift, made):
    """The one cut starts at a marker of its own, below it"""
    ui, project = show, show.project
    track, gain, param = bare
    markers = new_markers(ui)
    for first, last, volume in ((2, 4, -20.0), (3, 5, 0.0)):
        stretch = project.add_stretch(Stretch(markers[first], markers[last]))
        stretch.set_value(track, gain, param, volume)
    stretch.entry = Ramp("inner", 0.9)
    ui.param_service.refresh(track, gain, param)
    times = (3.1, 3.4, 3.8, 4.5)
    was = [value(param, t) for t in times]
    do(ui, passage)
    assert [value(param, t + shift) for t in times] == pytest.approx(was)
    assert [m.name for m in project.markers if m.name in ("Cut", "Join")] == made


def test_a_linked_piece_cut_out_leaves_the_others_as_they_were(show, bare):  # noqa: F811
    """The piece the others' values came from goes with the passage; one of
    them is held at the end of its range"""
    ui, project = show, show.project
    resolve = ui.controller._resolve_file
    track, other = project.tracks[:2]
    pieces.make_pieced(project, track)
    pieces.split(project, track, 2.0, resolve)
    pieces.split(project, track, 4.0, resolve)
    first, second = pieces.pieces(project, track, resolve)[:2]
    second, first, other = [(t, t.volume_effect, t.volume_effect.parameters[0])
                            for t in (second, first, other)]
    links.link(project, second, other, 1.0, -50.0, True)
    links.link(project, second, first, 1.0, 0.0, True)
    for name, time, volume in (("Q", 1.0, -30.0), ("R", 3.0, -5.0)):
        Automation(ui.add_marker(name, time), *second, volume, "step").put()
    ui.param_service.refresh(*second)

    def heard():
        return [value(p, t) for _, _, p in (first, other) for t in (0.5, 1.5)]
    assert heard() == [0.0, -30.0, -50.0, -60.0]
    do(ui, (2.0, 4.0))
    assert second[0] not in project.tracks
    assert heard() == [0.0, -30.0, -50.0, -60.0]


def pan_of(track) -> tuple:
    return track, track.pan_effect, track.pan_effect.parameters[0]


def heard_as_before(ui, param, passage, times):
    ui.param_service.refresh_automations(ui.project.everything_automated())
    before = [value(param, came_from(passage, t)) for t in times]
    do(ui, passage)
    assert [value(param, t) for t in times] == pytest.approx(before, abs=1e-6)


@pytest.mark.parametrize("passage", [(0.5, 2.0), (2.0, 2.5, 0.5)])
def test_a_ramp_longer_than_the_time_before_its_marker(show, bare, passage):  # noqa: F811
    for name, time, volume, ramp in ("A", 1.0, -20.0, 2.0), ("B", 3.0, 0.0, None):
        auto = Automation(show.add_marker(name, time), *bare, volume, "step")
        auto.ramp_duration, auto.side = ramp, "before"
        auto.put()
    heard_as_before(show, bare[2], passage, [0.1, 0.3, 0.45, 1.2, 2.0])


def test_three_stretches_over_each_other(show, bare):  # noqa: F811
    """The lowest, which the slow one from the join does not touch, stays
    below the one that is to be under the slow one"""
    markers, pan = new_markers(show), pan_of(bare[0])
    low, middle, slow = (show.project.add_stretch(Stretch(markers[a], markers[b]))
                         for a, b in ((2, 7), (3, 6), (4, 6)))
    low.set_value(*pan, 5.0)
    middle.set_value(*pan, 8.0)
    middle.set_value(*bare, -6.0)
    slow.set_value(*bare, -12.0)
    slow.entry = Ramp("inner", 0.5)
    heard_as_before(show, pan[2], (1.5, 4.0), [1.0, 1.6, 2.5, 3.4, 4.0])


def test_three_stretches_from_two_markers_where_a_copy_starts(show, bare):  # noqa: F811
    """The markers there are one in the copy: the lowest stretch stays
    below the one that the third, coming in slowly, is over"""
    ui, project = show, show.project
    track, gain, volume = bare
    pan = track.pan_effect.parameters[0]
    new_markers(ui)
    do(ui, (2.0, 3.0))                      # (Two and Three both at 2)
    m = {marker.name: marker for marker in project.markers}
    assert m["Two"].time == m["Three"].time == 2.0
    first = project.add_stretch(Stretch(m["Two"], m["Four"]))
    first.set_value(track, track.pan_effect, pan, 22.0)
    first.set_value(track, gain, volume, 17.0)
    project.add_stretch(Stretch(m["Two"], m["Six"])).set_value(track, track.pan_effect, pan, 14.0)
    third = project.add_stretch(Stretch(m["Three"], m["Six"]))
    third.set_value(track, gain, volume, -29.0)
    third.entry = Ramp("inner", 0.5)
    ui.param_service.refresh_automations(
        [v for s in project.stretches for v in s.all_values()])
    times = (0.2, 0.5, 0.8, 1.5)
    before = [value(pan, 2.0 + t) for t in times]
    assert len(set(before)) == 2
    do(ui, (2.0, 5.0, 6.0))
    assert [value(pan, 6.0 + t) for t in times] == before == [value(pan, 2.0 + t) for t in times]


@pytest.mark.parametrize("swapped", [False, True])
def test_two_parameters_share_the_marker_of_a_join(show, bare, swapped):  # noqa: F811
    """One has a line that ends there, the other a value that starts there"""
    line, step = (bare, pan_of(bare[0]))[::-1 if swapped else 1]
    line[2]._base_value = step[2]._base_value = 0.0
    markers = new_markers(show)
    for marker, where, number, kind in ((1, line, 0.0, "envelope"), (2, line, -10.0, "envelope"),
                                        (3, line, -5.0, "step"), (3, step, -7.0, "step")):
        Automation(markers[marker], *where, number, kind).put()
    heard_as_before(show, line[2], (1.5, 3.5), [0.5, 1.2, 1.4, 1.6, 2.0])
    assert [m.name for m in show.project.markers][:3] == ["Start", "One", "Cut"]


def test_a_stretch_to_the_end_keeps_its_exit(show, bare, monkeypatch):  # noqa: F811
    monkeypatch.setattr(pieces_ui, "_known_end", lambda ui: 9.0)
    stretch = show.project.add_stretch(Stretch(new_markers(show)[2], None))
    stretch.set_value(*bare, -5.0)
    stretch.exit = Ramp("outer", 2.0)
    do(show, (5.0, 9.0, 9.0))
    assert show.project.stretches == [stretch] and stretch.exit.duration == 2.0


def test_a_stretch_that_goes_on_in_the_copy_is_told(show, bare):  # noqa: F811
    markers = new_markers(show)
    show.project.add_stretch(Stretch(markers[0], markers[3])).set_value(*bare, -5.0)
    do(show, (2.0, 5.0, 1.0))
    assert "2 markers and 1 stretch copied" in show.status_message
