# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Warnings and errors not yet read in :log: said as they come, then in
the header, and on the status line while there is room, until :log
shows them"""

from mixlab.logger import Logger, LogLevel, get_logger


def test_the_logger_counts_what_is_new_until_seen():
    log = Logger()
    log.info("plain")
    assert log.new_text() == "" and log.new_messages() == []
    log.warning("one")
    log.error("bad")
    log.warning("two")
    assert log.new_text() == "1 new error, 2 new warnings"
    assert [m.message for m in log.new_messages()] == ["one", "bad", "two"]
    log.mark_seen()
    assert log.new_text() == ""
    log.warning("three")
    assert log.new_text() == "1 new warning"
    # (trimmed messages: what is left still counts by its rank)
    log.max_messages = 2
    log.info("a")
    log.info("b")
    assert log.new_text() == ""
    log.error("e")
    log.clear()
    assert log.new_text() == ""


def test_a_warning_is_said_then_kept_in_the_header_and_status_until_read(project_dir):
    from mixlab.interface import MixLabInterface
    from mixlab.modes.log_viewer import LogViewerMode
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        log = get_logger()
        log.mark_seen()
        assert "new" not in ui._get_header_text()
        log.info("not news")
        log.warning("Plugins produced 2 non-finite samples")
        assert ui.status_message == "Warning: Plugins produced 2 non-finite samples"
        assert ui._get_header_text().endswith(" [1 new warning]")
        assert ui._status_with_log(120) == ("Warning: Plugins produced 2 non-finite samples"
                                            "  (1 new warning, :log to read)")
        # Another status: the note stays while there is room for it
        ui.status_message = "Track 1: Tone A"
        assert ui._status_with_log(80) == "Track 1: Tone A  (1 new warning, :log to read)"
        assert ui._status_with_log(40) == "Track 1: Tone A"
        log.error("worse")
        assert ui._get_header_text().endswith(" [1 new error, 1 new warning]")
        # :log opens on the first one not read; shown, they are read
        first = log.get_messages().index(log.new_messages()[0])
        viewer = LogViewerMode(ui)
        ui.mode_manager.push_mode(viewer)
        assert viewer.current_line == first
        assert log.get_messages()[first].level == LogLevel.WARNING
        viewer.view()
        assert log.new_text() == "" and "new" not in ui._get_header_text()
        assert ui._status_with_log(120) == ui.status_message
    finally:
        ui.controller.disconnect()


def test_a_repeated_problem_is_said_at_once_then_summed_every_period():
    from mixlab.logger import Repeated
    log, now = Logger(), [100.0]
    said = lambda: [m.message for m in log.get_messages()]
    r = Repeated(lambda n, d: f"first {n} {d}", lambda n, s, d: f"more {n} in {s:.0f} s {d}",
                 logger=log, clock=lambda: now[0])
    r.note(0)
    assert said() == []
    r.note(3, "A")                      # the first time: at once
    assert said() == ["first 3 A"]
    for _ in range(50):                 # 5 s of ticks, 2 each: summed
        now[0] += 0.1
        r.note(2, "B")
    assert said() == ["first 3 A"]
    now[0] += 5.05
    r.note(1)                           # 10 s on: one summary, the last detail
    assert said() == ["first 3 A", "more 100 in 10 s B"]
    now[0] += 10.0
    r.note(0)                           # (the one noted then, in the next)
    assert said()[-1] == "more 1 in 10 s B"
    now[0] += 10.0
    r.note(0)                           # quiet for a whole period: over
    assert not r.active and len(said()) == 3
    r.note(1, "C")                      # then a first again
    assert said()[-1] == "first 1 C"
    # Flushed (a take ended): what was summed is said at once
    r.note(4)
    r.flush()
    assert said()[-1].startswith("more 4 in ")
    # Next looked at long after: over, a first again
    now[0] += 60.0
    r.note(2, "D")
    assert said()[-1] == "first 2 D"


class _Engine:
    """What the controller's checks read of the engine"""
    def __init__(self):
        self.nan = self.starved = self.late = self.gaps = 0

    def nonfinite(self):
        return self.nan

    def pauses(self):
        return self.starved

    def xruns(self):
        return (self.late, self.gaps)


def test_the_controller_says_starving_and_underruns_without_flooding():
    from mixlab.engine import MixEngineController
    from mixlab.logger import Repeated
    log, now = Logger(), [0.0]
    ctl = MixEngineController.__new__(MixEngineController)
    ctl.engine, ctl.project = _Engine(), None
    ctl._nonfinite, ctl._pauses, ctl._xruns = 0, 0, (0, 0)
    from mixlab import engine as module
    for name, first, more in (("_nonfinite_log", module._nonfinite_first, module._nonfinite_more),
                              ("_pauses_log", module._pauses_first, module._pauses_more),
                              ("_xruns_log", module._xruns_first, module._xruns_more)):
        setattr(ctl, name, Repeated(first, more, logger=log, clock=lambda: now[0]))
    said = lambda: [m.message for m in log.get_messages()]

    def tick():
        now[0] += 0.125
        ctl._check_plugin_output()
        ctl._check_starving()
        ctl._check_xruns()

    # A plugin giving NaN all along: 12.5 s of ticks, two warnings
    for _ in range(100):
        ctl.engine.nan += 512
        tick()
    nan = [m for m in said() if "non-finite" in m]
    assert len(nan) == 2 and nan[0].startswith("Plugins produced 512 non-finite samples")
    # (the 79 ticks after the first, until 10 s later)
    assert nan[1].startswith(f"Plugins: {79 * 512} more non-finite samples in the last 10 s")
    # Playback starving twice
    ctl.engine.starved = 2
    tick()
    assert said()[-1].startswith("Playback paused 2 times: the tracks' audio could not be read")
    # A late cycle, the next one late to start too: once
    ctl.engine.late, ctl.engine.gaps = 1, 1
    tick()
    assert said()[-1] == ("Sound interrupted 1 time: the mix took longer than the sound it "
                          "makes (a busy machine, or too many effects or "
                          "too high a sample rate for it)")
    # A new output counts afresh: nothing taken for negative
    ctl.engine.late, ctl.engine.gaps = 0, 0
    tick()
    ctl.engine.gaps = 3
    now[0] += 20.0
    tick()
    assert said()[-1] == ("Sound interrupted 3 times: the audio system skipped cycles "
                          "(a busy machine, or too many effects or "
                          "too high a sample rate for it)")


def test_the_log_keeps_its_title_and_keys_in_sight_as_it_scrolls():
    from types import SimpleNamespace
    from mixlab.modes.log_viewer import LogViewerMode
    from mixlab.screen import Scroll, render
    log = Logger()
    for i in range(30):
        log.info(f"message {i}")
    log.warning("a warning")
    viewer = LogViewerMode.__new__(LogViewerMode)
    viewer.interface, viewer.logger = SimpleNamespace(status_message=""), log
    viewer.show_timestamps, viewer.current_line, viewer.scroll = False, 15, Scroll()

    def shown():
        rows, cursor = render(viewer.view(), 70, 16, viewer.scroll)
        return ["".join(t for _, t in r) for r in rows], cursor

    rows, cursor = shown()
    assert rows[1] == " MixLab Log (31 messages: 0 errors, 1 warning)"
    assert rows[3] == "\u2191 More" and rows[12] == "\u2193 More"
    assert rows[cursor[0]] == "INFO: message 15"
    assert rows[14].startswith("ESC/Left: exit")
    # A page: the messages shown, but one kept
    viewer._page(+1)
    rows, cursor = shown()
    assert rows[cursor[0]] == "INFO: message 22" and rows[1].startswith(" MixLab Log")


def test_a_stop_and_play_do_not_make_a_repeated_problem_new_nor_keep_its_detail():
    from mixlab.logger import Repeated
    log, now = Logger(), [0.0]
    said = lambda: [m.message for m in log.get_messages()]
    r = Repeated(lambda n, d: f"first {n} {d}", lambda n, s, d: f"more {n} {d}",
                 logger=log, clock=lambda: now[0])
    r.note(1, "Comp on Vocals")
    for _ in range(5):              # stop, play again a second later
        now[0] += 1.0
        r.note(1)
    assert said() == ["first 1 Comp on Vocals"]
    now[0] += 10.0
    r.note(0)                       # summed: said; then a quiet period: over
    assert said()[-1] == "more 5 Comp on Vocals"
    now[0] += 10.0
    r.note(0)
    now[0] += 30.0
    r.note(2)                       # another episode: the plugin not known
    assert said()[-1] == "first 2 None"


def test_a_summary_is_said_quietly_the_first_time_not():
    from types import SimpleNamespace
    from mixlab.logger import Repeated
    calls = []
    ui = SimpleNamespace(quiet_status=lambda t: calls.append(("quiet", t)))
    log, now = Logger(), [0.0]
    log.set_interface(ui)
    r = Repeated(lambda n, d: f"first {n}", lambda n, s, d: f"more {n}",
                 logger=log, clock=lambda: now[0])
    r.note(1)
    assert ui.status_message == "Warning: first 1" and calls == []
    r.note(3)
    now[0] += 10.0
    r.note(0)
    assert calls == [("quiet", "Warning: more 3")] and ui.status_message == "Warning: first 1"


def test_the_header_keeps_its_notices_in_sight(project_dir):
    """On 80 columns, the project's name is shortened, not what follows
    it: [MODIFIED] and the new errors"""
    from mixlab.interface import MixLabInterface
    from mixlab.terminal import text_width
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        get_logger().mark_seen()
        ui.project.name = "A very long name for a project, and then some more of it"
        ui.project.dirty = True
        get_logger().error("Something went wrong")
        header = ui._get_header_text(80)
        assert text_width(header) <= 80 and "\u2026" in header
        assert header.endswith(" [MODIFIED] [1 new error]")
        assert ui.project.name in ui._get_header_text(200)
    finally:
        get_logger().mark_seen()
        ui.controller.disconnect()


def test_a_long_message_takes_up_to_three_rows(project_dir, monkeypatch):
    """The status line: as many rows as a message needs, up to three, the
    screen giving them, the cursor at its start; its end always there"""
    from mixlab.interface import MixLabInterface
    from mixlab.terminal import text_width
    ui = MixLabInterface(output="none")
    try:
        assert ui.load_project(project_dir / "test.mixlab")
        get_logger().mark_seen()
        size = [80, 25]
        monkeypatch.setattr(ui, "_size", lambda: tuple(size))

        def drawn(text):
            """The status line's rows, and the row the cursor is on"""
            ui.status_message = text
            lines, (row, column) = ui._follow_cursor()
            assert len(lines) == size[1] and column == 0
            assert all(text_width("".join(t for _, t in line)) <= size[0] for line in lines)
            said = ["".join(t for _, t in line) for line in lines
                    if any(style == 'class:status' for style, _ in line)]
            assert row == size[1] - len(said)
            return said

        ui._follow_cursor()
        assert drawn("Track 1: Tone A") == ["Track 1: Tone A"]
        assert drawn("x" * 80) == ["x" * 80]
        show = ("The show: 1:02.310 to 1:24.870 taken out of 17 tracks, what follows 22.560 s "
                "earlier; the join fitted: what follows 3.2 ms later")
        said = drawn(show)
        assert len(said) == 2 and " ".join(said).split() == show.split()
        # Too long for three rows: its middle goes, not what it asks
        said = drawn("Delete " + "a long name " * 40 + "? Press d again to confirm")
        assert len(said) == 3 and said[0].startswith("Delete a long name")
        assert said[-1].endswith("Press d again to confirm")
        # The next message: one row again, the screen has the others back
        assert drawn("Short") == ["Short"]
        # A tiny terminal: the header and a row of the screen stay
        size[:] = [20, 3]
        assert len(drawn(show)) == 1
        size[:] = [1, 3]
        assert len(drawn(show)) == 1
    finally:
        ui.controller.disconnect()
