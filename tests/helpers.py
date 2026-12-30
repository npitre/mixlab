# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared by the tests: the test project and fakes of the interface

The test project uses the ecasound effect ids of older projects, which
are translated when loading.
"""

import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from mixlab.project import Project
from mixlab.services import ParameterService

SR = 48000


PROJECT_YAML = """\
format: mixlab-project
version: 1
project:
  name: Test é
  sample_rate: 48000
  format: s24_le
  default_automation_step_ramp: 1.0
tracks:
- track_id: 1
  description: Tone A
  file: a.wav
  effects:
  - effect_id: -eadb
    name: Volume/Gain
    parameters:
    - gain-db: 0
  - effect_id: -epp
    name: Pan
    parameters:
    - right-%: 50
  - effect_id: -efl
    name: Lowpass filter
    parameters:
    - cutoff-freq: 15000
  - effect_id: -efl
    name: Lowpass filter
    parameters:
    - cutoff-freq: 16000
- track_id: 2
  description: Tone B
  file: b.wav
  effects:
  - effect_id: -eadb
    name: Volume/Gain
    parameters:
    - gain-db: 0
markers:
- number: 0
  name: Start
  time: 0.0
- number: 1
  name: Drop
  time: 2.0
  automations:
  - track_id: 1
    effects:
    - effect_id: -eadb
      params:
        gain-db:
          value: -20
          ramp_period: 1.0
    - effect_id: -efl
      instance: 1
      params:
        cutoff-freq: 8000
- number: 2
  name: Back
  time: 4.0
  automations:
  - track_id: [1, 2]
    ramp_period: 0.5
    effects:
    - effect_id: -eadb
      params:
        gain-db: -6
"""


def load(project_dir, controller=None):
    project = Project.load(project_dir / "test.mixlab")
    project.param_service = ParameterService(project, controller)
    return project


def shown(mode):
    """A screen's lines (text) and the line its cursor is on"""
    view = mode.view()
    region = view.regions[view.focused or 0]
    lines = ["".join(t for _, t in line) for line in region.lines]
    return lines, region.cursor[0] if region.cursor else None


def details(ui, index, row=None):
    """A track's screen pushed, on its details: on row ("file", "mute"...),
    else on the first"""
    from mixlab.modes.effect import EffectListMode
    screen = EffectListMode(ui, index)
    ui.mode_manager.push_mode(screen)
    screen.on_track, screen.on_output = True, False
    rows = screen.details.rows()
    screen.details.selected_idx = rows.index(row) if row else 0
    return screen


def volume_param(track):
    return track.volume_effect.parameters[0]


class StubInterface:
    """Just enough of MixLabInterface for mode logic tests"""

    def __init__(self, project):
        self.project = project
        self.param_service = project.param_service
        self.status_message = ""
        self.pending = {}         # (automation_ui.note_change)

    def notice(self, text):
        self.status_message = text
        self.noticed = text

    def current_marker(self):
        return None

    MIX = -1

    def track_by_index(self, index):
        from mixlab.interface import MixLabInterface
        return MixLabInterface.track_by_index(self, index)


class FakeLoopController:
    """Records loop requests instead of playing"""
    current_position = 0.0
    is_looping = False
    is_playing = False
    is_reversing = False

    def loop_play(self, start, end, backward=False):
        self.region = (start, end)
        self.is_looping = self.is_playing = True
        self.is_reversing = backward
        return True

    def loop_stop(self):
        self.is_looping = self.is_playing = self.is_reversing = False

    def play(self):
        self.is_playing = True

    def seek(self, position):
        self.current_position = position

    def apply_param(self, *args):
        pass


class FakeModeManager:
    def __init__(self):
        self.popped = 0

    def pop_mode(self):
        self.popped += 1


class AdjustInterface(StubInterface):
    def __init__(self, project, controller):
        super().__init__(project)
        self.controller = controller
        self.mode_manager = FakeModeManager()

    def describe_automation(self, auto):
        return ""


def typed(manager, text):
    for ch in text:
        manager.process_key(ch)


def in_loop(f):
    """Run f inside an event loop (the selectors' filter field needs one)"""
    import asyncio

    async def run():
        f()
    asyncio.run(run())


def enter(ui, times: int = 2):
    """Enter, as many times: the places offered at first are chosen"""
    for _ in range(times):
        ui.mode_manager.process_key('enter')


def wait_for(true, timeout: float = 10.0):
    """Wait until true(): at once on a quiet machine, longer on a busy
    one, where a fixed pause may be too short"""
    deadline = time.monotonic() + timeout
    while not true():
        assert time.monotonic() < deadline, "waited in vain"
        time.sleep(0.01)


def playing_on(ui, timeout: float = 10.0):
    """Wait until what plays is heard moving (a moment after the key; far
    longer on a busy machine): what the input gets before is not placed"""
    ctl = ui.controller
    start = ctl.current_position
    wait_for(lambda: not ctl.is_playing or ctl.current_position > start, timeout)


def sing(ui, seconds=0.5, freq=220.0, left=1.0, right=1.0):
    """Give the synthetic input `seconds` of a tone (its peak 0.3; left,
    right: times that), as if played from now on, once playback is heard
    moving (playing)"""
    playing_on(ui)
    rate = ui.project.sample_rate
    n = int(rate * seconds)
    x = (0.3 * np.sin(2 * np.pi * freq * np.arange(n) / rate)).astype(np.float32)
    t0 = time.monotonic_ns()
    for k in range(0, n, 4800):
        ui.controller.engine.push_input((left * x[k:k + 4800]).tolist(),
                                        (right * x[k:k + 4800]).tolist(),
                                        t0 + k * 1_000_000_000 // rate)
    time.sleep(0.1)
