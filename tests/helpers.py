"""Shared by the tests: the test project and fakes of the interface

The test project uses the ecasound effect ids of older projects, which
are translated when loading.
"""

import sys
from pathlib import Path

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
