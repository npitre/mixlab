# SPDX-FileCopyrightText: 2025-2026 Nicolas Pitre <nico@fluxnic.net>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Effects: ids, and the catalog of available effects (from mixengine)

An effect id is what the engine takes: "gain", "pan", "lowpass",
"highpass", "clip" (the builtins), "ladspa:LABEL", "lv2:URI" or
"clap:ID" (a CLAP plugin's id).  Projects written for the ecasound
engine used ecasound's ids ("-eadb", "-el:sc4"); canonical_id()
translates them when a project is loaded.

The catalog comes from the engine in one call (about 1.5 s for hundreds
of plugins, done in the background at startup): names, makers,
categories, and per parameter its range, default, kind (continuous,
toggle, integer, choice), logarithmic hint, unit and labelled values.
Plugins that tools/check-plugins.sh found failing (crashes, hangs, NaN or
blow-ups at their defaults) are not offered (but projects using them
still get their parameter details).
"""

import math
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

BUILTIN_IDS = ("amplitude", "gain", "pan", "mono", "lowpass", "highpass", "clip", "truepeak-limiter",
               "time-delay", "oscillator")

# ecasound ids of the effects the engine implements itself
_LEGACY_BUILTINS = {"-eadb": "gain", "-epp": "pan", "-efl": "lowpass", "-efh": "highpass",
                    "-eal": "clip"}

# Statuses of tools/check-plugins.sh for which an effect is not offered
_FAILING = {"CRASH", "CLEANUP-CRASH", "HANG", "CLEANUP-HANG", "NAN", "BLOWUP", "REFUSED"}


def check_command() -> str:
    """The plugin checker as this MixLab has it: installed (make install),
    mixlab-check-plugins; in the source tree, its tools/check-plugins.sh,
    by its full path (run from any directory)"""
    root = Path(__file__).resolve().parent.parent
    if (root / "mixengine" / "Cargo.toml").exists():
        return str(root / "tools" / "check-plugins.sh")
    return "mixlab-check-plugins"


def check_results_path() -> Path:
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(cache) / "mixlab" / "plugin-check.txt"


def canonical_id(effect_id: str) -> str:
    """The effect id for an id as found in a project file: ecasound ids
    ("-eadb", "-el:sc4", "-elv2:URI", "-eadb:0" with values) become engine
    ids; engine ids are returned as they are."""
    effect_id = effect_id.strip()
    if effect_id.startswith("-el:") or effect_id.startswith("-eli:"):
        # "-el:sc4,1,2": parameter values after the label
        return "ladspa:" + effect_id.split(":", 1)[1].split(",", 1)[0]
    for prefix in ("-elv2:", "-lv2:"):
        if effect_id.startswith(prefix):
            return _lv2_id(effect_id[len(prefix):].split(",", 1)[0])
    if effect_id.startswith("-"):
        base = effect_id.split(":", 1)[0]
        return _LEGACY_BUILTINS.get(base, base)
    if effect_id.startswith("lv2:"):
        return _lv2_id(effect_id[4:])
    return effect_id


_lv2_uris: Optional[List[str]] = None


def _lv2_id(name: str) -> str:
    """lv2:URI, also for the last part of a URI only ("sc4")"""
    global _lv2_uris
    if "://" in name or name.startswith("urn:"):
        return "lv2:" + name
    if _lv2_uris is None:
        try:
            from . import mixengine
            _lv2_uris = mixengine.Engine.lv2_plugins()
        except ImportError:
            _lv2_uris = []
    for uri in _lv2_uris:
        if uri.endswith("/" + name) or uri.endswith("#" + name):
            return "lv2:" + uri
    return "lv2:" + name


@dataclass
class ParamInfo:
    name: str
    default: float
    min: Optional[float] = None
    max: Optional[float] = None
    kind: str = "continuous"          # continuous, toggle, integer, choice
    logarithmic: bool = False
    unit: Optional[str] = None
    choices: List[Tuple[float, str]] = field(default_factory=list)
    # The plugin writes and reads its values (CLAP: often fractions of the
    # range, "16.0 Hz" for 0.06): shown and typed as it does
    texts: bool = False
    effect_id: str = ""
    index: int = -1
    # A step of the adjusting keys (None: from the range, see
    # modes/effect.stepped)
    step: Optional[float] = None
    _texts: Dict[float, Optional[str]] = field(default_factory=dict, repr=False, compare=False)

    def plugin_text(self, value: float) -> Optional[str]:
        """value as the plugin writes it (None if it does not)"""
        if not self.texts:
            return None
        if value not in self._texts:
            if len(self._texts) > 4096:
                self._texts.clear()
            try:
                from . import mixengine
                self._texts[value] = mixengine.Engine.effect_value_text(
                    self.effect_id, self.index, float(value))
            except (ImportError, AttributeError):
                self._texts[value] = None
        return self._texts[value]

    def parse(self, text: str) -> Optional[float]:
        """The value of a typed text: as the plugin reads it, else a plain
        number (None if neither)"""
        if self.texts:
            try:
                from . import mixengine
                value = mixengine.Engine.effect_text_value(self.effect_id, self.index, text)
            except (ImportError, AttributeError):
                value = None
            if value is not None:
                return value
        if self.unit == "time":
            from .commands import parse_time
            return parse_time(text)
        try:
            value = float(text.strip().rstrip("%") if self.unit == "%" else text)
        except ValueError:
            return None
        if not math.isfinite(value):
            return None
        if self.texts:
            # (a plugin that reads no text: its own value, if in its range,
            # which may be a fraction)
            inside = (self.min is None or value >= self.min) and \
                (self.max is None or value <= self.max)
            return value if inside else None
        return self.stored(value)

    def label(self, value: float) -> Optional[str]:
        """The label of a value: a choice's, or on/off for a toggle"""
        if self.kind == "toggle":
            return "on" if value >= 0.5 else "off"
        for v, text in self.choices:
            if abs(v - value) < 1e-4:
                return text
        return None

    @property
    def in_db(self) -> bool:
        """A gain given as a factor (Linux Studio Plugins' unit "G": 1 is
        0 dB): shown, stepped and typed in dB (shown, stored)"""
        return self.unit == "G" and self.kind == "continuous"

    @property
    def in_percent(self) -> bool:
        """A fraction shown and typed as a percentage (the Amplitude)"""
        return self.unit == "%" and self.max == 1.0

    @property
    def shown_unit(self) -> Optional[str]:
        # (a time is shown as one, M:SS.mmm, without a unit)
        return "dB" if self.in_db else None if self.unit == "time" else self.unit

    def shown(self, value: float) -> float:
        """value as shown and typed (in dB for a factor: -inf for 0)"""
        if self.in_percent:
            return value * 100
        if not self.in_db:
            return value
        return 20 * math.log10(value) if value > 0 else -math.inf

    def stored(self, shown: float) -> float:
        """The value of what is shown or typed (shown's inverse)"""
        if self.in_percent:
            return shown / 100
        if not self.in_db:
            return shown
        return 10 ** (shown / 20) if shown > -math.inf else 0.0

    def range_text(self) -> Optional[str]:
        """"range -36 to 36 dB", None without a range"""
        if self.min is None or self.max is None:
            return None
        if self.texts:
            lo, hi = self.plugin_text(self.min), self.plugin_text(self.max)
            if lo and hi:
                return f"range {lo} to {hi}"
        unit = f" {self.shown_unit}" if self.shown_unit else ""
        lo, hi = self.shown(self.min), self.shown(self.max)
        if self.in_db:
            lo, hi = round(lo, 1), round(hi, 1)
        return f"range {lo:g} to {hi:g}{unit}"

    def format(self, value: float) -> str:
        """A value as shown and spoken: "on", "Large", "250 Hz", "-3.5 dB"..."""
        text = self.label(value)
        if text is not None and (self.kind in ("toggle", "choice")):
            return text
        if self.unit == "time":
            from .interface import format_time
            return format_time(max(0.0, value))
        written = self.plugin_text(value)
        if written:
            return written
        if self.in_db:
            value = self.shown(value)
            if value == -math.inf:
                return "-inf dB"
            value = 0.0 if abs(value) < 0.05 else value     # (no "-0.0")
        if self.kind == "integer":
            number = f"{value:.0f}"
        elif self.in_percent:
            number = f"{self.shown(value):.0f}"
        elif abs(value) >= 1000:
            number = f"{value:.0f}"
        elif abs(value) >= 100 or self.shown_unit == "dB":
            # (a dB value: a tenth is already below what is heard)
            number = f"{value:.1f}"
        else:
            number = f"{value:.2f}"
        unit = self.shown_unit
        number = f"{number} {unit}" if unit else number
        return f"{number} ({text})" if text else number


# An effect's on/off (project.Effect.on_parameter): a switch, on (1) by
# default; ramped by its automation, the effect fades in or out
ON_INFO = ParamInfo(name="On", default=1.0, min=0.0, max=1.0, kind="toggle")


def own_param(effect_id: str, name: str) -> bool:
    """Whether an effect kind has a parameter of that name of its own,
    as far as it is known already (the catalog loaded, or the effect
    described): nothing is loaded for it"""
    info = _catalog.get(effect_id) if _catalog is not None else _described.get(effect_id)
    return info is not None and any(p.name == name for p in info.params)


@dataclass
class EffectInfo:
    effect_id: str
    name: str
    maker: str
    category: str
    params: List[ParamInfo]
    # tools/check-plugins.sh found it failing: not offered for new uses
    failing: bool = False
    # Not offered either: the mix track's limiter (one, always there)
    internal: bool = False
    # The channels of its sidechain input (0: none; see sidechains.py)
    sidechain: int = 0

    @property
    def source(self) -> str:
        if self.effect_id.startswith("ladspa:"):
            return "LADSPA"
        if self.effect_id.startswith("lv2:"):
            return "LV2"
        if self.effect_id.startswith("clap:"):
            return "CLAP"
        return "Builtin"

    def param(self, name: str) -> Optional[ParamInfo]:
        found = next((p for p in self.params if p.name == name), None)
        if found is None and name == ON_INFO.name:
            return ON_INFO
        return found


def _category(kind: str, name: str, lv2_class: str) -> str:
    """A short category: the LV2 class (or the one a CLAP plugin's
    features give) when there is one, else guessed from the name"""
    if kind in BUILTIN_IDS:
        return "Builtin"
    if lv2_class and lv2_class not in ("Plugin", "Utility Plugin"):
        return lv2_class.replace(" Plugin", "").strip() or "Other"
    n = name.lower()
    for words, category in ((("reverb",), "Reverb"), (("delay", "echo"), "Delay"),
                            (("compress", "limit", "expander"), "Dynamics"),
                            (("gate",), "Gate"),
                            (("filter", "pass", " eq", "eq ", "equaliz"), "Filter"),
                            (("chorus", "flange", "phaser"), "Modulator"),
                            (("pitch",), "Pitch"), (("pan",), "Spatial"),
                            (("distort", "overdrive", "saturat"), "Distortion"),
                            (("amp", "gain", "volume"), "Amplifier")):
        if any(w in n for w in words):
            return category
    return "Other"


class Catalog:
    """The effects that can be used, by id"""

    def __init__(self, effects: List[EffectInfo]):
        self.effects: Dict[str, EffectInfo] = {e.effect_id: e for e in effects}

    @property
    def hidden(self) -> int:
        """Failing plugins (not offered)"""
        return sum(e.failing for e in self.effects.values())

    def get(self, effect_id: str) -> Optional[EffectInfo]:
        return self.effects.get(canonical_id(effect_id))

    def offered(self) -> List[EffectInfo]:
        """The effects to offer: all but the failing plugins (and the mix
        track's limiter)"""
        return [e for e in self.effects.values() if not e.failing and not e.internal]


def _failing_plugins() -> set:
    try:
        lines = check_results_path().read_text().splitlines()
    except OSError:
        return set()
    failing = set()
    for line in lines:
        status, _, rest = line.partition(" ")
        if status in _FAILING:
            failing.add(rest.split(": ", 1)[0])
    return failing


def _maker(text: str) -> str:
    """A maker's name without e-mail addresses or URLs ("Steve Harris
    <steve@...>", "CMT (http://...)"): they are noise when read aloud"""
    text = re.sub(r"<[^>]*>|\([^)]*(https?://|@)[^)]*\)|https?://\S+", "", text)
    return re.sub(r"\s+", " ", text).strip(" ,;")


def _params(described, effect_id: str = "") -> List[ParamInfo]:
    return [ParamInfo(p["name"], p["default"], p["min"], p["max"], p["kind"],
                      p["logarithmic"], p["unit"], [tuple(c) for c in p["choices"]],
                      bool(p.get("texts")), effect_id, i)
            for i, p in enumerate(described)]


def load_catalog(sample_rate: int = 48000) -> Catalog:
    from . import mixengine
    failing = _failing_plugins()
    effects = []
    for e in mixengine.Engine.effect_catalog(sample_rate):
        effects.append(EffectInfo(e["kind"], e["name"], _maker(e["maker"]),
                                  _category(e["kind"], e["name"], e["category"]),
                                  _params(e["params"], e["kind"]), e["kind"] in failing,
                                  sidechain=e["sidechain"]))
    # The mix track's limiter: described (its parameters' ranges and
    # units), not offered
    effects.append(EffectInfo("limiter", "Limiter", "MixLab", "Builtin",
                              _params(mixengine.Engine.describe_effect("limiter", sample_rate), "limiter"),
                              internal=True))
    # A send to a bus: added by "Send to a bus", not from the list
    effects.append(EffectInfo("send", "Send", "MixLab", "Builtin",
                              _params(mixengine.Engine.describe_effect("send", sample_rate), "send"),
                              internal=True))
    # An envelope send: added by its own command, which asks what it moves
    effects.append(EffectInfo("envelope-send", "Envelope send", "MixLab", "Builtin",
                              _params(mixengine.Engine.describe_effect("envelope-send", sample_rate),
                                      "envelope-send"),
                              internal=True))
    # MixLab's own (the engine plays them as other effects: see fades.py)
    from .fades import infos
    effects.extend(infos())
    return Catalog(effects)


_catalog: Optional[Catalog] = None
_lock = threading.Lock()
_scan: Optional[threading.Thread] = None
# The effects described one by one before the catalog is there (a
# project's own: opening it does not wait for every plugin installed)
_described: Dict[str, Optional[EffectInfo]] = {}
_described_lock = threading.Lock()


def get_catalog() -> Optional[Catalog]:
    """The catalog (loaded once, waiting for it if it is being loaded:
    every plugin installed, a few seconds; None if the engine is not
    built)"""
    global _catalog
    with _lock:
        if _catalog is None:
            try:
                _catalog = load_catalog()
            except ImportError:
                return None
        return _catalog


def catalog_ready() -> bool:
    """Is the catalog loaded (get_catalog would not wait)?"""
    return _catalog is not None


def scan_catalog():
    """Load the catalog in the background (once)"""
    global _scan
    with _described_lock:
        if _scan is not None or _catalog is not None:
            return
        _scan = threading.Thread(target=_scan_catalog, daemon=True)
    _scan.start()


def _scan_catalog():
    try:
        get_catalog()
    except Exception as e:
        from .logger import get_logger
        get_logger().warning(f"Loading the effect catalog failed: {e}")


def _describe(effect_id: str) -> Optional[EffectInfo]:
    """One effect's parameters, asked of its plugin alone (its name, maker
    and category come with the catalog)"""
    effect_id = canonical_id(effect_id)
    from .fades import FADE_IDS, infos
    if effect_id in FADE_IDS:
        return next(i for i in infos() if i.effect_id == effect_id)
    with _described_lock:
        if effect_id in _described:
            return _described[effect_id]
    try:
        from . import mixengine
    except ImportError:
        return None
    try:
        params = _params(mixengine.Engine.describe_effect(effect_id, 48000), effect_id)
        info = EffectInfo(effect_id, "", "", "", params, internal=effect_id == "limiter",
                          sidechain=mixengine.Engine.sidechain_channels(effect_id, 48000))
    except Exception:
        info = None             # not installed: the engine passes it through
    with _described_lock:
        _described[effect_id] = info
    return info


def effect_info(effect_id: str) -> Optional[EffectInfo]:
    """What is known of an effect: from the catalog once it is loaded,
    else from its plugin alone (never waiting for the catalog)"""
    catalog = _catalog
    if catalog is not None:
        return catalog.get(effect_id)
    return _describe(effect_id)


def align_parameters(effect) -> Optional[str]:
    """Match an effect's parameters with the plugin's, by name: put them in
    the plugin's order (the engine takes them by position) and add the
    plugin's other parameters at their defaults, so that a plugin that
    gained, lost or reordered ports still gets each value on the right
    control.  Parameters the plugin does not know (saved with another
    version of it) are kept after its own, not used (the engine ignores
    positions beyond the plugin's), so that saving keeps them: returns a
    warning then.  When most names are unknown (not the same naming), the
    parameters are left as they are, with a warning.  Nothing to do for an
    effect the catalog does not know (not installed: the engine passes it
    through).  Its on/off is not the plugin's: it stays last."""
    info = effect_info(effect.effect_id)
    if info is None:
        return None
    on = effect.on_parameter
    own = effect.engine_parameters
    names = [p.name for p in info.params]
    have = [p.name for p in own]
    if have == names or len(set(names)) != len(names):
        return None
    unknown = [n for n in have if n not in names]
    if len(set(have)) != len(have) or 2 * len(unknown) > len(have):
        return (f"{effect.effect_id} ({effect.name}): parameters {', '.join(unknown)} unknown "
                f"to the plugin; values kept in their order, which may be wrong")
    from .project import EffectParameter
    by_name = {p.name: p for p in own}
    effect.parameters = ([by_name.get(p.name) or EffectParameter(p.name, p.default)
                          for p in info.params]
                         + [by_name[n] for n in unknown] + ([on] if on is not None else []))
    if unknown:
        return (f"{effect.effect_id} ({effect.name}): parameters {', '.join(unknown)} unknown "
                f"to the installed plugin (saved with another version?): kept, not used")
    return None


def param_info(effect, name: str) -> Optional[ParamInfo]:
    """What is known of a parameter of an effect of the project (an
    envelope send's Depth: in the unit of what it moves)"""
    info = effect_info(effect.effect_id)
    return _of_effect(effect, info.param(name) if info else None)


def _of_effect(effect, param: Optional[ParamInfo]) -> Optional[ParamInfo]:
    from . import envelope_sends
    if param is not None and effect.effect_id == envelope_sends.KIND \
            and param.name == envelope_sends.DEPTH:
        return envelope_sends.depth_info(effect, param)
    return param


def format_value(effect_id: str, param_name: str, value: float, effect=None) -> str:
    """A parameter value as shown and spoken (unit, choice label, on/off);
    effect: the one it is of, if there (see param_info)"""
    # Never wait for a plugin here (the screen is being drawn): plain
    # numbers for an effect not described yet
    from .fades import FADE_IDS
    info = (_catalog.get(effect_id) if _catalog is not None
            else _describe(effect_id) if effect_id in FADE_IDS
            else _described.get(canonical_id(effect_id)))
    param = info.param(param_name) if info else None
    if effect is not None:
        param = _of_effect(effect, param)
    return param.format(value) if param else f"{value:.2f}"
