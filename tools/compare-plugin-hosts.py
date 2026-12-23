# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compare mixengine's plugin hosting with the reference hosts (lv2apply
for LV2, applyplugin for LADSPA): same input, plugin at its defaults.

    python3 tools/compare-plugin-hosts.py [WORD...]

WORDs limit the comparison to effects whose kind contains one of them.
Builds the engine's render_effect example first (cargo).
Prints SAME (identical), CLOSE (residual under -60 dB: applyplugin
writes 16-bit files), DIFFERS, or why a host failed, per effect.

Results on Fedora 44, 837 effects: every difference was
explained.  lv2apply runs plugins one frame at a time: rendered that way
(render_effect KIND IN OUT 1), mixengine matches it to the bit;
plugins whose output depends on the block size differ otherwise.
lv2apply does not scale lv2:sampleRate defaults (a 0.1 Hz cutoff instead
of 5.4 kHz).  The rest: random modulation, plugins reading uninitialized
state (dcRemove's activate is empty), and crashes of the reference hosts.
"""

import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mixlab import mixengine  # noqa: E402

ENGINE_DIR = Path(__file__).resolve().parent.parent / "mixengine"
RENDER = str(ENGINE_DIR / "target/release/examples/render_effect")
subprocess.run(["cargo", "build", "--release", "--quiet", "--example", "render_effect",
                "--manifest-path", str(ENGINE_DIR / "Cargo.toml")], check=True)
RATE = 48000
work = Path(tempfile.mkdtemp(dir=os.environ.get("TMPDIR")))

t = np.arange(2 * RATE) / RATE
rng = np.random.default_rng(1)
sig = (0.15 * np.sin(2 * np.pi * 220 * t) + 0.05 * np.sin(2 * np.pi * 1760 * t)
       + 0.05 * rng.standard_normal(len(t))).astype(np.float32)
inputs = {1: work / "in1.wav", 2: work / "in2.wav"}
sf.write(inputs[1], sig, RATE, subtype="FLOAT")
sf.write(inputs[2], np.stack([sig, np.roll(sig, 100) * 0.8], 1), RATE, subtype="FLOAT")

# LADSPA label -> library file
ladspa_file = {}
out = subprocess.run(["listplugins"], capture_output=True, text=True).stdout
current = None
for line in out.splitlines():
    if line.endswith(".so:"):
        current = line[:-1]
    elif "(" in line and current:
        label = line.rsplit("(", 1)[-1].rstrip(")").split("/", 1)[-1]
        ladspa_file.setdefault(label, current)

only = set(sys.argv[1:])
catalog = [e for e in mixengine.Engine.effect_catalog()
           if ":" in e["kind"] and (not only or any(w in e["kind"] for w in only))]


def compare(e):
    kind = e["kind"]
    ch = 2 if e["audio_in"] >= 2 else 1
    if e["audio_in"] > 2:
        return f"SKIP {kind}: {e['audio_in']} inputs"
    tag = str(abs(hash(kind)))
    ours, ref = work / f"{tag}.ours.wav", work / f"{tag}.ref.wav"
    try:
        r = subprocess.run([RENDER, kind, str(inputs[ch]), str(ours)],
                           capture_output=True, text=True, timeout=30)
        if r.returncode:
            return f"OURS-FAIL {kind}: {r.stderr.strip()[-200:]}"
        if kind.startswith("lv2:"):
            cmd = ["lv2apply", "-i", str(inputs[ch]), "-o", str(ref), kind[4:]]
        else:
            label = kind[7:]
            if label not in ladspa_file:
                return f"SKIP {kind}: library unknown"
            controls = [repr(float(p["default"])) for p in e["params"]]
            cmd = ["applyplugin", "-s", "0", str(inputs[ch]), str(ref), ladspa_file[label], label] + controls
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode or not ref.exists():
            return f"REF-FAIL {kind}: rc {r.returncode} {(r.stderr or r.stdout).strip()[-200:]}"
        a, _ = sf.read(ours, dtype="float64", always_2d=True)
        b, _ = sf.read(ref, dtype="float64", always_2d=True)
        n = min(len(a), len(b))
        c = min(a.shape[1], b.shape[1])
        if a.shape[1] != b.shape[1]:
            note = f" (channels {a.shape[1]} vs {b.shape[1]})"
        else:
            note = ""
        a, b = a[:n, :c], b[:n, :c]
        if not np.isfinite(a).all() or not np.isfinite(b).all():
            return f"NONFINITE {kind}: ours {np.isfinite(a).all()}, ref {np.isfinite(b).all()}"
        diff = np.abs(a - b).max()
        energy = (b ** 2).sum()
        res = 10 * np.log10(((a - b) ** 2).sum() / energy) if energy > 0 and diff > 0 else -999
        status = ("SAME" if diff < 1e-6 else "CLOSE" if res < -60 else "DIFFERS")
        return f"{status} {kind}: max diff {diff:.2e}, residual {res:.0f} dB{note}"
    except subprocess.TimeoutExpired:
        return f"TIMEOUT {kind}"
    finally:
        for f in (ours, ref):
            if f.exists():
                f.unlink()


with ThreadPoolExecutor(12) as ex:
    results = sorted(ex.map(compare, catalog))
print("\n".join(results))
from collections import Counter  # noqa: E402
print(Counter(r.split()[0] for r in results))
for f in inputs.values():
    f.unlink()
work.rmdir()
