# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Envelope sends in the project and on the screens (envelope_sends.py; the
sound itself: mixengine/tests/routing.rs)"""

import re
import time

import numpy as np
import pytest
import soundfile as sf

from mixlab import envelope_sends, envelope_ui, links
from mixlab.envelope_sends import Moved
from mixlab.history import describe
from mixlab.layers import Stretch
from mixlab.project import Effect, Project, Track

from helpers import SR, shown


@pytest.fixture
def ui(project_dir):
    from mixlab.interface import MixLabInterface
    ui = MixLabInterface(output="none")
    assert ui.load_project(project_dir / "test.mixlab")
    yield ui
    ui.controller.disconnect()


def volume(track):
    return Moved(track, track.volume_effect, track.volume_effect.parameters[0])


def add(ui, track, what, **values):
    effect = envelope_ui.new_effect(**values)
    envelope_sends.set_target(ui.project, track, effect, what)
    track.effects.append(effect)
    ui.controller.rebuild_track(track)
    return effect


def its(track):
    """A track's envelope send"""
    return next(e for e in track.effects if e.effect_id == envelope_sends.KIND)


def bus(ui, name):
    track = Track(name, None)
    track.bus = True
    track.ensure_builtin_effects()
    ui.project.add_track(track)
    ui.controller.add_track(track)
    return track


def export(ui, path):
    assert ui.controller.render_to_file(str(path)) is not None
    data, _ = sf.read(path, always_2d=True)
    return data


def test_what_it_moves_is_heard_saved_and_undone(ui, project_dir):
    project = ui.project
    a, b = project.tracks
    for marker in project.markers:          # (no automation in the way)
        for auto in list(marker.automations):
            auto.remove()
            ui.param_service.refresh(auto.track, auto.effect, auto.parameter)
    a.mute = b.mute = False
    # (the lead comes in after 2 s)
    t = np.arange(SR * 6) / SR
    sf.write(project_dir / "a.wav", 0.25 * np.sin(2 * np.pi * 440 * t) * (t >= 2), SR,
             subtype="PCM_24")
    ui.controller.reload_files()
    ui.history.note(project)
    before = export(ui, project_dir / "before.flac")
    send = add(ui, a, volume(b), depth=-12.0)
    ui.history.note(project)
    after = export(ui, project_dir / "after.flac")

    def tone(data, start, freq):
        part = data[int(start * SR):int((start + 1) * SR), 0]
        return abs(np.exp(-2j * np.pi * freq * np.arange(len(part)) / SR) @ part)
    assert tone(after, 0.5, 660) == pytest.approx(tone(before, 0.5, 660), rel=1e-3)
    assert 20 * np.log10(tone(after, 4, 660) / tone(before, 4, 660)) == pytest.approx(-12, abs=0.05)
    assert tone(after, 4, 440) == pytest.approx(tone(before, 4, 440), rel=1e-3)
    # Saved
    project.save(project_dir / "ducked.mixlab")
    again = Project.load(project_dir / "ducked.mixlab")
    found = envelope_sends.target(again, again.tracks[0].effects[-1])
    assert found == volume(again.tracks[1])
    assert "target:" in (project_dir / "ducked.mixlab").read_text()
    # Undone and done again: the same objects, given to the engine
    ui.undo()
    assert send not in a.effects
    ui.redo()
    send = a.effects[-1]
    assert envelope_sends.target(project, send) == volume(b)
    assert np.array_equal(export(ui, project_dir / "again.flac"), after)
    # What it moves changed: said, and undone
    ui.history.note(project)
    envelope_sends.set_target(project, a, send, volume(project.mix_track))
    ui.controller.rebuild_track(a)
    step = ui.history.note(project)
    assert "moves Master" in describe(step.before, step.after)
    ui.undo()
    assert envelope_sends.target(project, send) == volume(b)
    # Deleted, what it moves is none
    project.remove_track(b)
    ui.controller.remove_track(b)
    assert envelope_sends.target(project, send) is None
    assert "target" not in project.to_data()["tracks"][1]["effects"][-1]


def test_loops_are_refused_however_they_are_made(ui):
    project = ui.project
    a, b = project.tracks
    music = bus(ui, "Music")
    project.set_output(b, music)
    ui.controller.apply_routing()
    voices = bus(ui, "Voices")
    ui.controller.route(a, voices)
    send = add(ui, voices, volume(music), depth=-4.0)
    # What is moved into what moves it, by its output or a send
    assert voices not in project.outputs_for(music) and voices in project.outputs_for(b)
    with pytest.raises(ValueError, match="feed itself"):
        ui.controller.route(music, voices)
    with pytest.raises(ValueError, match="feed itself"):
        project.set_send(music, Effect("send", "Send"), voices)
    # (the voices into the music they move: no loop, if of little use)
    ui.controller.route(voices, music)
    ui.controller.route(voices, None)
    # The music moving the voice, back
    back = envelope_ui.new_effect()
    with pytest.raises(ValueError, match="feeds"):
        envelope_sends.set_target(project, music, back, volume(voices))
    with pytest.raises(ValueError, match="itself"):
        envelope_sends.set_target(project, a, back, volume(a))
    with pytest.raises(ValueError, match="master mix"):
        envelope_sends.set_target(project, project.mix_track, back, volume(a))
    # A file that has one anyway: the first one stays, the other is dropped
    data = project.to_data()
    entry = data["tracks"][3]["effects"]
    entry.append(dict(next(e for e in data["tracks"][4]["effects"] if "target" in e),
                      target={"track_id": voices.track_id, "effect_id": "gain", "param": "gain-db"}))
    again = Project.from_data(data, project.filepath)
    assert envelope_sends.target(again, its(again.tracks[2])) == volume(again.tracks[3])
    assert envelope_sends.target(again, its(again.tracks[3])) is None
    assert envelope_sends.target(project, send) == volume(music)


@pytest.mark.parametrize("target", [
    3, [], {}, {"track_id": "x"}, {"track_id": 2}, {"track_id": 2, "effect_id": 5},
    {"track_id": 2, "effect_id": "gain"}, {"track_id": 2, "effect_id": "gain", "param": []},
    {"track_id": 2, "effect_id": "gain", "param": "gain-db", "instance": "1"},
    {"track_id": 2, "effect_id": "gain", "param": "gain-db", "instance": -1},
    {"track_id": [2], "effect_id": "gain", "param": "gain-db"}])
def test_a_target_that_makes_no_sense_is_dropped(ui, target):
    data = ui.project.to_data()
    data["tracks"][1]["effects"].append({"effect_id": "envelope-send", "name": "E",
                                         "parameters": [], "target": target, "not_moved": 7})
    again = Project.from_data(data, ui.project.filepath)
    assert envelope_sends.target(again, again.tracks[0].effects[-1]) is None


def test_what_is_linked_to_it_moves_too_unless_left_out(ui, project_dir):
    project = ui.project
    a, b = project.tracks
    others = [bus(ui, n) for n in ("One", "Two", "Three")]
    one, two, three = others
    pan = [Moved(t, t.pan_effect, t.pan_effect.parameters[0]) for t in others]
    links.link(project, pan[0], pan[1], -1.0, 100.0, keep_here=True)      # (mirrored)
    links.link(project, pan[0], volume(three), 0.5, 0.0, keep_here=True)
    links.link(project, pan[0], Moved(a, a.pan_effect, a.pan_effect.parameters[0]), 1.0, 0.0,
               keep_here=True)
    send = add(ui, a, pan[0], depth=20.0)

    def moved():
        plan = envelope_sends.plans(project)[id(send)]
        return {m.track.name: f for m, f in plan.moved}, {m.track.name: w for m, w in plan.still}
    factors, still = moved()
    assert factors == {"One": 1.0, "Two": -1.0, "Three": 0.5}
    assert still == {"Tone A": "it would move itself"}
    given = ui.controller._moves_given[send._uid]
    assert [m[2] for m in given] == [1.0, -1.0, 0.5]
    # Left out, saved, and back
    envelope_ui.switch_linked(ui, a, send, pan[1])
    assert "Does not move: Two" in ui.status_message
    assert moved()[1]["Two"] == ""
    assert len(ui.controller._moves_given[send._uid]) == 2
    again = Project.from_data(project.to_data(), project.filepath)
    effect = again.tracks[0].effects[-1]
    assert [e for e, _ in effect.not_moved] == [again.tracks[3].pan_effect]
    envelope_ui.switch_linked(ui, a, send, pan[1])
    assert "Also moves: Two" in ui.status_message
    # Unlinked: no more moved, the engine told with it
    links.unlink(project, volume(three).param)
    ui.controller.apply_moves()
    assert set(moved()[0]) == {"One", "Two"}
    assert len(ui.controller._moves_given[send._uid]) == 2


def test_a_route_that_makes_a_loop_of_a_linked_one_leaves_it_still(ui):
    project = ui.project
    a, b = project.tracks
    voices, one, two = (bus(ui, n) for n in ("Voices", "One", "Two"))
    links.link(project, volume(one), volume(two), 1.0, 0.0, keep_here=True)
    send = add(ui, voices, volume(one), depth=-4.0)

    def moved():
        assert ui.controller._given == ui.controller._outputs(
            ui.controller._order, project.buses)
        return len(ui.controller._moves_given[send._uid])
    assert moved() == 2
    ui.controller.route(two, voices)
    assert moved() == 1
    assert "(it would move itself)" in envelope_ui.linked_line(project, send, volume(two))
    ui.controller.route(two, None)
    assert moved() == 2
    # The same by a send, and through another track
    plain = Effect("send", "Send")
    plain.add_parameter("level-db", 0.0)
    two.effects.insert(0, plain)
    project.set_send(two, plain, voices)
    ui.controller.rebuild_track(two)
    assert moved() == 1
    two.remove_effect(plain)
    ui.controller.rebuild_track(two)
    assert moved() == 2
    # One in place of the other, in one undo
    ui.history.note(project)
    voices.remove_effect(send)
    ui.controller.rebuild_track(voices)
    other = add(ui, two, volume(voices), depth=-4.0)
    ui.history.note(project)
    ui.undo()
    def moves(track):
        return [envelope_sends.target(project, e) for e in track.effects if e.moves is not None]
    assert moves(voices) == [volume(one)] and moves(two) == []
    ui.redo()
    assert moves(two) == [volume(voices)] and moves(voices) == []
    assert ui.controller._moves_given[other._uid]


def test_the_depth_is_in_the_unit_of_what_moves(ui):
    from mixlab.effects import param_info
    from mixlab.modes.effect import stepped
    project = ui.project
    a, b = project.tracks
    low = Effect("lowpass", "Lowpass filter")
    low.add_parameter("cutoff-freq", 1000.0)
    amp = Effect("amplitude", "Amplitude")
    amp.add_parameter("amplitude", 1.0)
    b.effects += [low, amp]
    ui.controller.rebuild_track(b)
    send = add(ui, a, volume(b), depth=-4.0)
    depth = param_info(send, "depth")
    assert depth.format(-4.0) == "-4.0 dB" and stepped(depth, -4.0, 1) == -3.5
    # The same unit: kept; another: back to 0
    envelope_sends.set_target(project, a, send, volume(project.mix_track))
    assert send.get_parameter("depth")._base_value == -4.0
    envelope_sends.set_target(project, a, send, Moved(b, low, low.parameters[0]))
    assert send.get_parameter("depth")._base_value == 0.0
    depth = param_info(send, "depth")
    assert depth.format(1.0) == "1.00 octaves" and stepped(depth, 0.0, 1) == pytest.approx(0.1)
    (spec,) = envelope_sends.specs(project, send, envelope_sends.plans(project)[id(send)])
    assert spec[2:6] == (1.0, True, 20.0, 20000.0)
    envelope_sends.set_target(project, a, send, Moved(b, amp, amp.parameters[0]))
    assert param_info(send, "depth").format(-50.0) == "-50.00 %"
    (spec,) = envelope_sends.specs(project, send, envelope_sends.plans(project)[id(send)])
    assert spec[2:6] == (0.01, False, 0.0, 1.0)


def test_a_delay_is_not_moved_into_an_advance_and_a_fade_not_at_all(ui):
    project = ui.project
    a, b = project.tracks
    delay = Effect("time-delay", "Delay")
    delay.add_parameter("delay-ms", 10.0)
    b.effects.append(delay)
    ui.controller.rebuild_track(b)
    send = add(ui, a, Moved(b, delay, delay.parameters[0]), depth=5.0)
    (spec,) = envelope_sends.specs(project, send, envelope_sends.plans(project)[id(send)])
    assert spec[4] == 0.0
    limiter = project.mix_track.effects[-1]
    assert envelope_sends.fixed(limiter, limiter.parameters[0])
    assert envelope_sends.fixed(send, send.get_parameter("ahead-ms"))
    assert not envelope_sends.fixed(send, send.get_parameter("depth"))


def keys(ui, *names):
    for name in names:
        for key in ([name] if len(name) == 1 or name in KEYS else name):
            ui.mode_manager.process_key(key)


KEYS = {"enter", "escape", "up", "down", "left", "right"}


def test_from_the_keyboard(ui):
    from mixlab.modes.effect import EffectListMode
    project = ui.project
    a, b = project.tracks
    ui.select_track(0)
    screen = EffectListMode(ui, 0)
    ui.mode_manager.push_mode(screen)
    screen.on_track = False
    a.current_effect_idx = 0
    keys(ui, ":", "envelope-send", "enter")
    items = [d for d, _ in ui.mode_manager.current_mode.filtered_items]
    assert items == ["Master", "Tone A (this one)", "Tone B"]
    keys(ui, "Tone B", "enter", "volume", "enter")
    send = a.effects[1]
    assert envelope_sends.target(project, send) == volume(b)
    assert "Added Envelope send: Tone B, Volume/Gain" in ui.status_message
    lines, _ = shown(screen)
    assert any(" 2. Envelope send: Tone B, Volume/Gain" in line for line in lines)
    # Its screen
    keys(ui, "enter")
    mode = ui.mode_manager.current_mode
    lines, _ = shown(mode)
    assert any("Moves: Tone B, Volume/Gain" in line for line in lines)
    links.link(project, volume(b), volume(project.mix_track), 1.0, 0.0, keep_here=True)
    ui.controller.apply_moves()
    mode.on_name = True
    keys(ui, "down", "down", "enter")
    assert "Does not move: Master" in ui.status_message
    keys(ui, "enter")
    assert "Also moves: Master" in ui.status_message
    keys(ui, "down")
    assert "follows = Loudness" in ui.status_message
    keys(ui, "down")
    assert "depth = 0.0 dB" in ui.status_message
    # Its Ahead can't be automated
    ui.add_marker("Here", 0.0)
    keys(ui, "down", "down", "down", "down", "down", "down")
    assert "ahead-ms" in ui.status_message
    keys(ui, "A")
    assert "can't be automated" in ui.status_message
    # What it moves says so
    ui.mode_manager.pop_mode()
    ui.mode_manager.pop_mode()
    screen = EffectListMode(ui, 1)
    ui.mode_manager.push_mode(screen)
    lines, _ = shown(screen)
    assert any("gain-db" in line and "[moved by Tone A]" in line for line in lines)


def test_a_bus_can_go_nowhere_and_only_move(ui, project_dir):
    from mixlab.modes.track import output_choices
    project = ui.project
    a, b = project.tracks
    level = bus(ui, "Level")
    assert "nowhere" in [dest for _, dest in output_choices(ui, level)]
    assert "nowhere" not in [dest for _, dest in output_choices(ui, a)]
    ui.controller.route_nowhere(level)
    send = Effect("send", "Send")
    send.add_parameter("level-db", 0.0)
    a.effects.append(send)
    project.set_send(a, send, level)
    ui.controller.rebuild_track(a)
    without = export(ui, project_dir / "without.flac")
    add(ui, level, volume(b), depth=-60.0, attack_ms=1.0)
    moved = export(ui, project_dir / "moved.flac")
    assert not np.array_equal(without, moved)
    # Only b is moved, so only b's tone is gone
    assert np.abs(moved[SR // 2:SR]).max() < np.abs(without[SR // 2:SR]).max()
    # It moves: the master mix may not send to it
    assert level not in project.mix_targets()


def test_a_track_moved_as_it_becomes_pieces_is_still_moved(ui):
    from mixlab import pieces
    project, resolve = ui.project, ui.controller._resolve_file
    a, b = project.tracks
    send = add(ui, a, volume(b), depth=-4.0)
    pieces.make_pieced(project, b)
    pieces.split(project, b, 3.0, resolve)
    ui.controller.reload_tracks()
    assert envelope_sends.target(project, send).track is b
    assert ui.controller._moves_given[send._uid]


def test_duck_lowers_what_comes_after_the_effects_in_one_step(ui):
    from mixlab.modes.effect import EffectListMode
    project = ui.project
    a, b = project.tracks               # (a has two lowpass filters, b none)
    music, band = bus(ui, "Music"), bus(ui, "Band")
    ui.controller.route(a, band)
    ui.select_track(0)
    screen = EffectListMode(ui, 0)
    ui.mode_manager.push_mode(screen)
    ui.history.note(project)
    keys(ui, ":", "duck", "enter")
    labels = [d for d, _ in ui.mode_manager.current_mode.filtered_items]
    assert labels == ["Tone B", "Music (bus)", "Band (bus) (Tone A goes to it: both would be lowered)"]
    keys(ui, "music", "enter")
    effect = its(a)
    assert a.effects[-1] is effect and effect.name == "Ducking"
    assert envelope_sends.target(project, effect) == volume(music)
    assert [p._base_value for p in effect.parameters] \
        == [0.0, -4.0, -40.0, -30.0, 20.0, 300.0, 500.0, 50.0]
    assert "Music goes down by 4 dB while Tone A is heard" in ui.status_message
    lines, at = shown(screen)
    assert "Ducking: Music, Volume/Gain" in lines[at]
    ui.history.note(project)
    ui.undo()
    assert not envelope_sends.sends(project)
    # What it goes to: refused
    keys(ui, ":", "duck", "enter", "band", "enter")
    assert "would be lowered too" in ui.status_message and not envelope_sends.sends(project)
    # A track with effects: a volume added after them, taken again by the
    # next one, and undone with the rest
    ui.history.note(project)
    count = len(a.effects)
    envelope_ui.duck(ui, music)
    keys(ui, "tone a", "enter")
    ui.history.note(project)
    assert music.effects[0].name == "Ducking" and len(music.effects) == 3
    assert len(a.effects) == count + 1 and a.effects[-1].name == "Ducked volume"
    assert envelope_sends.target(project, its(music)).effect is a.effects[-1]
    envelope_ui.duck(ui, b)
    keys(ui, "tone a", "enter")
    assert len(a.effects) == count + 1
    assert envelope_sends.target(project, its(b)).effect is a.effects[-1]
    ui.history.note(project)
    ui.undo()
    ui.undo()
    assert len(a.effects) == count and not envelope_sends.sends(project)
    # A track with none: its own volume
    envelope_ui.duck(ui, a)
    keys(ui, "tone b", "enter")
    assert envelope_sends.target(project, its(a)) == volume(b)
    # The master mix lowers nothing
    envelope_ui.duck(ui, project.mix_track)
    assert "can't lower anything" in ui.status_message


def oscillator(ui, track, **values):
    """The Oscillator, as the list of effects adds it"""
    from mixlab.effects import get_catalog
    info = get_catalog().get("oscillator")
    effect = Effect("oscillator", info.name)
    for p in info.params:
        effect.add_parameter(p.name, values.get(p.name.split("-")[0], p.default))
    effect.ensure_on()
    track.effects.append(effect)
    ui.controller.rebuild_track(track)
    return effect


def test_an_oscillator_in_an_empty_bus_is_heard_and_its_pitch_moved(ui, project_dir):
    from mixlab.effects import format_value
    project = ui.project
    a, b = project.tracks
    a.mute = b.mute = True
    tones = bus(ui, "Tones")
    tone = oscillator(ui, tones, freq=300.0, level=-12.0)
    ui.controller._update_muting()
    assert format_value("oscillator", "wave", 0.0, tone) == "Sine"

    def strongest():
        x = export(ui, project_dir / "x.flac")[SR:2 * SR, 0]
        level = np.abs(np.fft.rfft(x * np.hanning(SR)))
        return int(np.argmax(level)), 4 * level.max() / SR
    freq, level = strongest()
    assert freq == 300 and abs(20 * np.log10(level) + 12) < 0.1
    # An octave up with the sound of a track that is heard
    a.mute = False
    ui.controller._update_muting()
    send = add(ui, a, Moved(tones, tone, tone.get_parameter("freq")), depth=1.0)
    assert envelope_sends.unit(send) == "octaves"
    a.volume_effect.parameters[0]._base_value = -60.0
    ui.controller.rebuild_track(a)
    send.get_parameter("low-db")._base_value = -80.0
    send.get_parameter("high-db")._base_value = -80.0
    ui.controller.rebuild_track(a)
    assert strongest()[0] == 600
    # Its wave is a choice: not moved
    assert envelope_sends.fixed(tone, tone.get_parameter("wave")) == "it is a choice"


def test_a_slow_oscillator_makes_a_tremolo(ui, project_dir):
    from mixlab.modes.effect import EffectParameterMode
    project = ui.project
    a, b = project.tracks
    a.mute = True
    lfo = bus(ui, "Slow")
    ui.controller.route_nowhere(lfo)
    oscillator(ui, lfo, freq=2.0)
    ui.controller._update_muting()

    def levels():
        x = export(ui, project_dir / "x.flac")[SR:3 * SR]
        return [np.abs(x[int(t * SR):int((t + 0.02) * SR)]).max() for t in np.arange(0, 1, 0.125)]
    steady = levels()
    send = add(ui, lfo, volume(b), depth=-6.0, follows=1.0)
    ratio = 20 * np.log10(np.array(levels()) / np.array(steady))
    # (up and down once every half second, as they both are at first)
    want = -6 * np.sin(2 * np.pi * 2 * (np.arange(0, 1, 0.125) + 0.01))
    assert np.abs(ratio - want).max() < 0.8, ratio
    screen = EffectParameterMode(ui, project.tracks.index(lfo), lfo.effects.index(send))
    ui.mode_manager.push_mode(screen)
    lines, _ = shown(screen)
    assert any("follows: Wave" in line for line in lines)
    unused = [line.split(":")[0].strip(" >") for line in lines if "not used" in line]
    assert unused == ["low-db", "attack-ms", "hold-ms", "release-ms"]


def test_a_moved_value_is_shown_where_it_is(ui):
    from mixlab.modes.effect import EffectListMode, EffectParameterMode
    from mixlab.modes.track import TracksView
    project = ui.project
    a, b = project.tracks
    for marker in project.markers:
        for auto in list(marker.automations):
            auto.remove()
            ui.param_service.refresh(auto.track, auto.effect, auto.parameter)
    lfo = bus(ui, "Slow")
    ui.controller.route_nowhere(lfo)
    oscillator(ui, lfo, freq=3.0)
    send = add(ui, lfo, volume(b), depth=-6.0, follows=1.0)
    screens = [TracksView(ui), EffectListMode(ui, 1), EffectParameterMode(ui, 1, 0)]

    def values():
        """The volume on each screen: (the value, the line's end)"""
        lines = [next(line for line in shown(s)[0] if start in line)
                 for s, start in zip(screens, ("Tone B", "gain-db", "gain-db"))]
        found = [re.search(r"([-+]?[0-9.]+) ?dB(.*)", line) for line in lines]
        return [(float(m[1]), m[2]) for m in found]
    assert [v for v, _ in values()] == [0.0] * 3
    assert "moved by Slow]" in values()[1][1]
    assert "    moved by Slow, Envelope send" in shown(screens[2])[0]
    ui.controller.play()
    seen = [set() for _ in screens]
    end = time.monotonic() + 10
    while time.monotonic() < end and not all(s and min(s) < -4 and max(s) > 4 for s in seen):
        for s, (v, text) in zip(seen, values()):
            s.add(v)
            assert abs(v) <= 6.0
        time.sleep(0.01)
    assert all(min(s) < -4 and max(s) > 4 for s in seen), seen
    assert any("moved by Slow from 0.0 dB" in values()[1][1] or time.sleep(0.02)
               for _ in range(100))
    # Its own value is what was set, and shows once stopped
    assert b.volume == 0.0
    ui.controller.pause()
    assert [v for v, _ in values()] == [0.0] * 3
    # Linked and moved as the engine does: in octaves, within the range
    _, mover = envelope_sends._moves(project, lfo, send,
                                     envelope_sends.plans(project)[id(send)])[0]
    octaves = mover._replace(ratio=True, per=1.0, lo=20.0, hi=1000.0)
    assert envelope_sends.moved_value([(octaves, 1.0), (octaves, 0.5)], 100.0) \
        == pytest.approx(100 * 2 ** 1.5)
    assert envelope_sends.moved_value([(octaves, 9.0)], 100.0) == 1000.0
    # (a track's pieces, one movement: the largest)
    piece = octaves._replace(together=5)
    assert envelope_sends.moved_value([(piece, 1.0), (piece, -2.0)], 100.0) == 25.0


def still(ui):
    """The project without its automation, its two tracks heard, the second
    made of one piece: (project, tracks, the file finder)"""
    from mixlab import pieces
    project = ui.project
    for marker in project.markers:
        for auto in list(marker.automations):
            auto.remove()
            ui.param_service.refresh(auto.track, auto.effect, auto.parameter)
    a, b = project.tracks
    a.mute = b.mute = False
    pieces.make_pieced(project, b)
    ui.controller.reload_tracks()
    return project, a, b, ui.controller._resolve_file


def level(data, start, freq):
    """The level of a tone over a tenth of a second (dB)"""
    n = SR // 10
    part = data[int(start * SR):int(start * SR) + n, 0]
    return 20 * np.log10(2 * abs(np.exp(-2j * np.pi * freq * np.arange(n) / SR) @ part) / n)


def test_cutting_a_piece_changes_nothing_of_what_moves(ui, project_dir):
    # A piece that is moved, by a plain send and one automated, and one that
    # moves: cut in two, the same sound; the sends doubled for it go with
    # the pieces
    from mixlab import pieces
    project, a, b, find = still(ui)
    piece = pieces.pieces(project, b, find)[0]
    send = add(ui, a, volume(piece), depth=-20.0)
    before = export(ui, project_dir / "x.flac")
    pieces.split(project, b, 3.0, find)
    ui.controller.reload_tracks()
    after = export(ui, project_dir / "y.flac")
    for t in (1, 2.8, 3.2, 4):
        assert level(after, t, 660) == pytest.approx(level(before, t, 660), abs=0.05), t
    halves = pieces.pieces(project, b, find)
    sends = [e for e in a.effects if e.effect_id == envelope_sends.KIND]
    assert sends[0] is send and [envelope_sends.target(project, e) for e in sends] \
        == [volume(p) for p in halves]
    pieces.remove(project, b, halves[0], find, False)
    assert [e for e in a.effects if e.effect_id == envelope_sends.KIND] == sends[1:]
    # (the last one: kept, its settings are the person's)
    project.remove_track(halves[1])
    assert sends[1] in a.effects and envelope_sends.target(project, sends[1]) is None


def test_a_piece_that_moves_something_cut_in_two(ui, project_dir):
    from mixlab import pieces
    project, a, b, find = still(ui)
    add(ui, pieces.pieces(project, b, find)[0], volume(a), depth=-10.0)
    before = export(ui, project_dir / "x.flac")
    pieces.split(project, b, 3.0, find)
    ui.controller.reload_tracks()
    after = export(ui, project_dir / "y.flac")
    for t in (2, 2.8, 3.05, 3.2, 3.5, 4.5):
        assert level(after, t, 440) == pytest.approx(level(before, t, 440), abs=0.05), t


def test_unpiece_makes_no_loop_and_loses_no_target(ui):
    from mixlab import pieces, pieces_ui
    project, a, b, find = still(ui)
    piece = pieces.pieces(project, b, find)[0]
    # What it moves would be its own track, directly or through another
    for first, then in ((b, None), (a, b)):
        send = add(ui, piece, volume(first), depth=-6.0)
        if then is not None:
            other = add(ui, a, volume(then), depth=-6.0)
        said = pieces.unpiece_refusal(project, b, find)
        assert "can't do that to itself" in said and "Envelope send" in said
        pieces_ui.unpiece(ui, b)
        assert b.pieced and "can't do that to itself" in ui.status_message
        piece.effects.remove(send)
    a.effects.remove(other)
    # What moves the piece's volume then moves the track's
    send = add(ui, a, volume(piece), depth=-6.0)
    pieces_ui.unpiece(ui, b)
    assert not b.pieced and envelope_sends.target(project, send) == volume(b)
    assert envelope_sends.plans(project)[id(send)].moved


def filtered(ui, track):
    from mixlab.effects import get_catalog
    info = get_catalog().get("lowpass")
    effect = Effect("lowpass", info.name)
    for p in info.params:
        effect.add_parameter(p.name, p.default)
    effect.ensure_on()
    track.effects.append(effect)
    ui.controller.rebuild_track(track)
    return Moved(track, effect, effect.parameters[0])


def test_the_depth_keeps_no_number_in_another_unit(ui, project_dir):
    # Whatever came between: nothing moved, what was moved deleted, a file
    project = ui.project
    a, b = project.tracks
    cutoff = filtered(ui, b)

    def depth(send):
        return send.get_parameter("depth")._base_value
    send = add(ui, a, volume(b), depth=-4.0)
    assert depth(send) == -4.0
    envelope_sends.set_target(project, a, send, None)
    envelope_sends.set_target(project, a, send, volume(b))      # (the same unit: kept)
    assert depth(send) == -4.0
    envelope_sends.set_target(project, a, send, None)
    envelope_sends.set_target(project, a, send, cutoff)
    assert depth(send) == 0.0
    send.get_parameter("depth")._base_value = 2.0
    b.remove_effect(cutoff.effect)
    envelope_sends.set_target(project, a, send, volume(b))
    assert depth(send) == 0.0
    send.get_parameter("depth")._base_value = -5.0
    envelope_sends.set_target(project, a, send, None)
    project.save(project_dir / "nothing.mixlab")
    again = Project.load(project_dir / "nothing.mixlab")
    send = its(again.tracks[0])
    assert depth(send) == -5.0
    envelope_sends.set_target(again, again.tracks[0], send, volume(again.tracks[1]))
    assert depth(send) == 0.0


def test_a_stretch_left_empty_by_another_unit_goes(ui):
    project = ui.project
    a, b = project.tracks
    cutoff = filtered(ui, b)
    send = add(ui, a, volume(b), depth=-4.0)
    before = len(project.stretches)
    stretch = project.add_stretch(Stretch(project.markers[0], project.markers[1]))
    stretch.set_value(a, send, send.get_parameter("depth"), -8.0)
    envelope_sends.set_target(project, a, send, cutoff)
    assert len(project.stretches) == before


def test_linked_to_what_moves_by_ratio_only_multiples_move(ui):
    # A volume that follows a cutoff by a formula does not follow it in
    # octaves: still, and said; a cutoff twice as high does
    project = ui.project
    a, b = project.tracks
    one, two = filtered(ui, b), filtered(ui, b)
    links.link(project, tuple(one), tuple(two), 2.0, 0.0, True)
    links.link(project, tuple(one), tuple(volume(b)), 0.002, -10.0, True)
    send = add(ui, a, one, depth=-1.0)
    plan = envelope_sends.plans(project)[id(send)]
    assert [m.param for m, _ in plan.moved] == [one.param, two.param]
    assert [m for m, _ in plan.still] == [volume(b)]
    assert "multiple" in envelope_ui.linked_line(project, send, volume(b))


def test_ahead_is_not_automated_by_a_link(ui):
    project = ui.project
    a, b = project.tracks
    send = add(ui, a, volume(b), depth=-4.0)
    hold, ahead = send.get_parameter("hold-ms"), send.get_parameter("ahead-ms")
    with pytest.raises(ValueError, match="can't be automated"):
        links.link(project, (a, send, hold), (a, send, ahead), 1.0, 0.0, True)
    other = add(ui, a, volume(b), depth=-4.0)
    links.link(project, (a, send, ahead), (a, other, other.get_parameter("ahead-ms")),
               1.0, 0.0, True)


def test_a_bus_that_moves_what_is_gone_can_get_the_mix(ui):
    project = ui.project
    a, b = project.tracks
    phones = bus(ui, "Phones")
    cutoff = filtered(ui, b)
    add(ui, phones, cutoff, depth=-1.0)
    assert phones not in project.mix_targets()
    b.remove_effect(cutoff.effect)
    assert phones in project.mix_targets()


def test_duck_again_uses_the_volume_it_added(ui):
    project = ui.project
    a, b = project.tracks
    filtered(ui, b)
    ui.select_track(0)
    for _ in range(2):
        keys(ui, ":", "duck", "enter", "tone b", "enter")
        a.remove_effect(its(a))
        ui.controller.rebuild_track(a)
    assert [e.name for e in b.effects].count("Ducked volume") == 1


def test_a_step_says_only_what_changed(ui):
    project = ui.project
    a, b = project.tracks
    add(ui, a, volume(b), depth=-4.0)
    ui.history.note(project)
    extra = Effect("gain", "Extra")
    extra.add_parameter("gain-db", 0.0)
    extra.ensure_on()
    b.effects.append(extra)
    project.dirty = True
    ui.controller.rebuild_track(b)
    assert ui.history.note(project).say == f"{b.name}: Extra added"


def test_a_long_line_of_the_list_is_whole(ui, monkeypatch):
    from mixlab.modes.effect import EffectListMode
    from mixlab.terminal import row_text
    project = ui.project
    a, b = project.tracks
    b.name = "Overhead hi-hat side, close microphone, the second take"
    cutoff = filtered(ui, b)
    cutoff.effect.name = "A lowpass filter with a long name"
    send = add(ui, a, cutoff, depth=-1.0)
    ui.select_track(0)
    screen = EffectListMode(ui, 0)
    ui.mode_manager.push_mode(screen)
    screen.on_track, screen.selected_effect_idx = False, a.effects.index(send)
    monkeypatch.setattr(ui, "_size", lambda: (80, 25))
    shown_text = "".join(row_text(r) for r in ui._render()[0])
    text = " ".join(re.sub(r"\x1b\[[0-9;]*m", " ", shown_text).split())
    assert envelope_sends.titled(project, send) in text


def test_what_it_follows_comes_first_in_older_projects_too(ui, project_dir):
    # Their files have it last, or do not have it: each value stays its own
    project = ui.project
    a, b = project.tracks
    send = add(ui, a, volume(b), depth=-7.0, follows=1.0)
    names = [p.name for p in send.engine_parameters]
    assert names[:2] == ["follows", "depth"]
    first = send.parameters.pop(0)
    send.parameters.insert(len(names) - 1, first)
    path = project_dir / "older.mixlab"
    project.save(path)
    assert ui.load_project(path)
    send = its(ui.project.tracks[0])
    assert [p.name for p in send.engine_parameters] == names
    assert send.get_parameter("depth")._base_value == -7.0
    assert envelope_sends.follows_wave(send)


def oscillators(ui):
    """A bus going nowhere with two oscillators, and an envelope send between
    them made from the keyboard, following the wave"""
    from mixlab.modes.effect import EffectListMode
    tones = bus(ui, "Tones")
    ui.controller.route_nowhere(tones)
    for freq in (440.0, 5.0):
        oscillator(ui, tones, freq=freq)
    at = [e.effect_id for e in tones.effects].index("oscillator")
    ui.select_track(ui.project.tracks.index(tones))
    screen = EffectListMode(ui, ui.project.tracks.index(tones))
    ui.mode_manager.push_mode(screen)
    screen.on_track, screen.selected_effect_idx = False, at
    keys(ui, ":", "envelope-send", "enter", "this one", "enter", "oscillator", "enter",
         "freq", "enter")
    return tones, tones.effects[at + 1], tones.effects[at + 2], screen


def test_an_effect_after_it_in_its_own_chain(ui, project_dir):
    project = ui.project
    tones, send, second, screen = oscillators(ui)
    assert send.effect_id == envelope_sends.KIND and second.effect_id == "oscillator"
    what = Moved(tones, second, second.get_parameter("freq"))
    assert envelope_sends.target(project, send) == what
    assert envelope_sends.plans(project)[id(send)].moved
    lines, _ = shown(screen)
    assert any("freq" in line and "[moved by Envelope send]" in line for line in lines)
    assert ui.controller.envelope_send(tones, send) is not None
    send.get_parameter("ahead-ms")._base_value = 20.0
    keys(ui, "enter")
    lines, _ = shown(ui.mode_manager.current_mode)
    assert any("ahead-ms" in line and "not used" in line for line in lines)
    ui.mode_manager.pop_mode()
    send.get_parameter("ahead-ms")._base_value = 0.0
    # Only what is after it
    first = tones.effects[tones.effects.index(send) - 1]
    with pytest.raises(ValueError, match="comes before this effect"):
        envelope_sends.set_target(project, tones, send,
                                  Moved(tones, first, first.get_parameter("freq")))
    # Put after its target: kept, but it does not move it, and says so
    tones.effects.remove(send)
    tones.effects.insert(tones.effects.index(second) + 1, send)
    ui.controller.rebuild_track(tones)
    assert not envelope_sends.plans(project)[id(send)].moved
    assert "must be before it" in envelope_sends.titled(project, send)
    path = project_dir / "own.mixlab"
    project.save(path)
    assert ui.load_project(path)
    project = ui.project
    tones = next(t for t in project.tracks if t.name == "Tones")
    send = its(tones)
    assert "must be before it" in envelope_sends.titled(project, send)
    at = tones.effects.index(send)
    tones.effects[at - 1:at + 1] = [send, tones.effects[at - 1]]
    ui.controller.rebuild_track(tones)
    assert envelope_sends.plans(project)[id(send)].moved


def test_a_copy_of_a_chain_moves_its_own_effects(ui):
    from mixlab import pieces
    project, a, b, find = still(ui)
    piece = pieces.pieces(project, b, find)[0]
    cutoff = filtered(ui, piece)
    send = envelope_ui.new_effect(depth=-1.0)
    envelope_sends.set_target(project, piece, send, cutoff, at=0)
    piece.effects.insert(0, send)
    ui.controller.rebuild_track(piece)
    pieces.split(project, b, 3.0, find)
    ui.controller.reload_tracks()
    one, two = pieces.pieces(project, b, find)
    for p in (one, two):
        assert envelope_sends.target(project, its(p)).track is p
        assert envelope_sends.plans(project)[id(its(p))].moved
    pieces.remove(project, b, two, find, False)
    # It is no obstacle to a plain track again, nor lost by it
    assert "itself" not in pieces.unpiece_refusal(project, b, find)
