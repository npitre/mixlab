# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""MixLab's process is named "mixlab" (top, ps), not "python3\""""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_the_process_is_named_mixlab():
    code = ("from mixlab.process_name import set_process_name\n"
            "assert set_process_name('mixlab')\n"
            "print(open('/proc/self/comm').read().strip())\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True,
                         text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "mixlab"


def test_mixlab_names_itself_first_thing():
    text = (ROOT / "mixlab.py").read_text()
    main = text[text.index("def main():"):]
    assert main.index('set_process_name("mixlab")') < main.index("argparse.ArgumentParser")
