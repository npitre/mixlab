# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""The test project, as a fixture every test file gets"""

import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from helpers import PROJECT_YAML, SR


@pytest.fixture(autouse=True)
def machine_settings(tmp_path_factory, monkeypatch):
    """The machine's settings (~/.config/mixlab: the input chosen, the
    inputs' latencies, the devices' lags) are the test's own, empty: a
    test never reads nor writes the person's; its cache too (a failed
    measurement's recording)"""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path_factory.mktemp("config")))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path_factory.mktemp("cache")))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path_factory.mktemp("state")))
    monkeypatch.delenv("MIXLAB_INPUT", raising=False)


@pytest.fixture
def project_dir(tmp_path):
    t = np.arange(SR * 6) / SR
    sf.write(tmp_path / "a.wav", 0.25 * np.sin(2 * np.pi * 440 * t), SR, subtype="PCM_24")
    sf.write(tmp_path / "b.wav", 0.25 * np.sin(2 * np.pi * 660 * t), SR, subtype="PCM_24")
    (tmp_path / "test.mixlab").write_text(PROJECT_YAML, encoding="utf-8")
    return tmp_path


@pytest.fixture(autouse=True)
def engines_freed(monkeypatch):
    """Each test's audio engines let go when it ends: its controllers
    disconnected, their engines dropped (whatever still holds the
    controller: the logger keeps the last interface), so that their
    threads do not pile up over the session (Ubuntu's container allows
    2048)"""
    import gc
    import weakref
    from mixlab.engine import MixEngineController
    made = []
    init = MixEngineController.__init__

    def tracked(self, *args, **kwargs):
        init(self, *args, **kwargs)
        made.append(weakref.ref(self))
    monkeypatch.setattr(MixEngineController, "__init__", tracked)
    yield
    for ref in made:
        controller = ref()
        if controller is not None:
            try:
                controller.disconnect()
            except Exception:
                pass
            controller.engine = None
    gc.collect()


@pytest.fixture(autouse=True)
def recovery_writers_stopped(machine_settings, monkeypatch):
    """Each test's recovery writers stopped when it ends, while its state
    directory is still set (a writer outliving its test wrote, seconds
    later, into the person's ~/.local/state/mixlab: files the next start
    of MixLab offered to recover)"""
    import weakref
    from mixlab.recovery import Recovery
    made = []
    init = Recovery.__init__

    def tracked(self, *args, **kwargs):
        init(self, *args, **kwargs)
        made.append(weakref.ref(self))
    monkeypatch.setattr(Recovery, "__init__", tracked)
    yield
    for ref in made:
        writer = ref()
        if writer is not None:
            with writer._cond:
                writer._stop = True
                writer._pending = None
                writer._cond.notify()
                thread = writer._thread
            if thread is not None:
                thread.join(timeout=5)


@pytest.fixture(autouse=True)
def devices_watchers_asleep(monkeypatch):
    """Each test's devices watchers follow a monitor that says nothing
    (not the machine's PipeWire, whose changes would reach the test), and
    are put to sleep when it ends, their monitor ended (a test ending on a
    devices screen left its watcher reading PipeWire for the rest of the
    session)"""
    import sys
    import weakref
    from mixlab import devices as devices_module
    from mixlab.modes import devices
    monkeypatch.setattr(devices_module.Monitor, "COMMAND",
                        [sys.executable, "-c", "import time; time.sleep(3600)"])
    made = []
    watch = devices.watch

    def tracked(interface):
        made.append(weakref.ref(interface))
        watch(interface)
    monkeypatch.setattr(devices, "watch", tracked)
    yield
    for ref in made:
        interface = ref()
        if interface is not None:
            devices.unwatch(interface)
    # (the shared monitor too, whoever followed it: the next test starts
    # without one)
    devices_module.stop_monitoring()
