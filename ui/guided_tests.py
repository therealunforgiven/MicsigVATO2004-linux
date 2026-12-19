"""Data-driven guided tests loaded from ``tests_catalog/`` and My Tests."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field

from reference_math import (
    COUPLINGS,
    DEFAULT_METRICS,
    MATH_MODES,
    METRIC_NAMES,
    PROBE_SCALES,
    TIMEBASE_LABELS,
    VDIV_LABELS,
)

CATEGORIES = (
    "Calibration",
    "Charging & Starting",
    "Ignition",
    "Sensors",
    "Actuators",
    "Communications",
    "System / Correlation",
    "Pressure",
    "HVAC",
    "My Tests",
)

PANEL_NAMES = (
    "Controls",
    "Channels & Probes",
    "Trigger",
    "Measurements",
    "Decoder Table",
    "Reference / Auto-Verify",
    "Graphing Meter",
    "Test Guide / Hookup",
)

DECODER_PROTOS = ("Off", "CAN", "LIN", "UART")

KNOWN_SIGNALS = (
    "cal",
    "crank_cam",
    "injector",
    "ignition",
    "can_bus",
    "rel_comp",
    "alt_ripple",
    "hvac",
    "lin_bus",
    "uart",
)

TRIGGER_SOURCES = ("CH1", "CH2", "CH3", "CH4")
TRIGGER_SLOPES = ("r", "f", "e")
TRIGGER_MODES = ("Off", "No Trigger (Free-Run)", "Auto", "Normal", "Single")

def user_config_dir():
    """Per-user settings folder. Linux keeps ~/.config; Windows uses %APPDATA%."""
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, "micsig-scope")
    return os.path.expanduser("~/.config/micsig-scope")


USER_TEST_DIR = os.path.join(user_config_dir(), "my_tests")


def repo_root():
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def default_catalog_dir():
    return os.path.join(repo_root(), "tests_catalog")


def _slug(text):
    raw = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return raw or "test"


def _as_bool(value, label):
    if isinstance(value, bool):
        return value
    raise ValueError(f"{label} must be true or false")


def _as_text(value, label, allowed=None):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    text = value.strip()
    if allowed is not None and text not in allowed:
        raise ValueError(f"{label} must be one of {', '.join(allowed)}")
    return text


def _as_number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number")
    return float(value)


def _optional_number(data, key):
    if key not in data or data[key] is None:
        return None
    return _as_number(data[key], key)


@dataclass
class ChannelConfig:
    enabled: bool
    vdiv: str
    coupling: str
    probe: str
    label: str = ""

    def to_dict(self):
        return {
            "enabled": self.enabled,
            "vdiv": self.vdiv,
            "coupling": self.coupling,
            "probe": self.probe,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data, index):
        if not isinstance(data, dict):
            raise ValueError(f"channels[{index}] must be an object")
        label = data.get("label", "")
        if not isinstance(label, str):
            raise ValueError(f"channels[{index}].label must be a string")
        return cls(
            enabled=_as_bool(data.get("enabled"), f"channels[{index}].enabled"),
            vdiv=_as_text(data.get("vdiv", ""), f"channels[{index}].vdiv", VDIV_LABELS),
            coupling=_as_text(data.get("coupling", ""), f"channels[{index}].coupling", COUPLINGS),
            probe=_as_text(data.get("probe", ""), f"channels[{index}].probe", PROBE_SCALES),
            label=label.strip(),
        )


@dataclass
class TriggerConfig:
    source: str = "CH1"
    slope: str = "r"
    level: float = 1.0
    mode: str = "Auto"

    def to_dict(self):
        return {
            "source": self.source,
            "slope": self.slope,
            "level": self.level,
            "mode": self.mode,
        }

    @classmethod
    def from_dict(cls, data):
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("trigger must be an object")
        return cls(
            source=_as_text(data.get("source", "CH1"), "trigger.source", TRIGGER_SOURCES),
            slope=_as_text(data.get("slope", "r"), "trigger.slope", TRIGGER_SLOPES),
            level=_as_number(data.get("level", 1.0), "trigger.level"),
            mode=_as_text(data.get("mode", "Auto"), "trigger.mode", TRIGGER_MODES),
        )


@dataclass
class GuideInfo:
    purpose: str = ""
    hookup: str = ""
    accessories: str = ""
    waveform_notes: str = ""
    diagnosis: str = ""

    def to_dict(self):
        return {
            "purpose": self.purpose,
            "hookup": self.hookup,
            "accessories": self.accessories,
            "waveform_notes": self.waveform_notes,
            "diagnosis": self.diagnosis,
        }

    @classmethod
    def from_dict(cls, data):
        if data is None:
            return cls()
        if not isinstance(data, dict):
            raise ValueError("guide must be an object")
        values = {}
        for key in ("purpose", "hookup", "accessories", "waveform_notes", "diagnosis"):
            val = data.get(key, "")
            if not isinstance(val, str):
                raise ValueError(f"guide.{key} must be a string")
            values[key] = val.strip()
        return cls(**values)


@dataclass
class PassFail:
    channel: str = "CH1"
    min_match_pct: float | None = None
    vpp_min: float | None = None
    vpp_max: float | None = None
    freq_min: float | None = None
    freq_max: float | None = None

    _KEYS = ("channel", "min_match_pct", "vpp_min", "vpp_max", "freq_min", "freq_max")

    def to_dict(self):
        out = {"channel": self.channel}
        for key in self._KEYS[1:]:
            val = getattr(self, key)
            if val is not None:
                out[key] = val
        return out

    def summary(self):
        parts = []
        if self.min_match_pct is not None:
            parts.append(f"reference match ≥ {self.min_match_pct:.0f}%")
        if self.vpp_min is not None or self.vpp_max is not None:
            parts.append(f"{self.channel} Vpp {self.vpp_min} … {self.vpp_max}")
        if self.freq_min is not None or self.freq_max is not None:
            parts.append(f"{self.channel} frequency {self.freq_min} … {self.freq_max} Hz")
        return "; ".join(parts) if parts else "no numeric limits"

    @classmethod
    def from_dict(cls, data):
        if data is None:
            return None
        if not isinstance(data, dict):
            raise ValueError("pass_fail must be an object")
        unknown = set(data) - set(cls._KEYS)
        if unknown:
            raise ValueError(f"pass_fail has unknown fields: {', '.join(sorted(unknown))}")
        channel = data.get("channel", "CH1")
        if channel not in TRIGGER_SOURCES:
            raise ValueError("pass_fail.channel must be CH1–CH4")
        obj = cls(
            channel=channel,
            min_match_pct=_optional_number(data, "min_match_pct"),
            vpp_min=_optional_number(data, "vpp_min"),
            vpp_max=_optional_number(data, "vpp_max"),
            freq_min=_optional_number(data, "freq_min"),
            freq_max=_optional_number(data, "freq_max"),
        )
        if all(getattr(obj, key) is None for key in cls._KEYS[1:]):
            return None
        return obj


@dataclass
class GuidedTest:
    id: str
    category: str
    subcategory: str
    title: str
    channels: list
    timebase: str = "1 ms/div"
    trigger: TriggerConfig = field(default_factory=TriggerConfig)
    math: str = "Off"
    decoder: str = "Off"
    decoder_baud: int | None = None
    measurements: list = field(default_factory=lambda: list(DEFAULT_METRICS))
    panels: list = field(default_factory=lambda: ["Test Guide / Hookup"])
    reference: str | None = None
    sim_signal: str = "cal"
    guide: GuideInfo = field(default_factory=GuideInfo)
    pass_fail: PassFail | None = None
    source_path: str | None = None

    def to_dict(self):
        payload = {
            "id": self.id,
            "category": self.category,
            "subcategory": self.subcategory,
            "title": self.title,
            "channels": [ch.to_dict() for ch in self.channels],
            "timebase": self.timebase,
            "trigger": self.trigger.to_dict(),
            "math": self.math,
            "decoder": self.decoder,
            "decoder_baud": self.decoder_baud,
            "measurements": list(self.measurements),
            "panels": list(self.panels),
            "reference": self.reference,
            "sim_signal": self.sim_signal,
            "guide": self.guide.to_dict(),
        }
        if self.pass_fail is not None:
            payload["pass_fail"] = self.pass_fail.to_dict()
        return payload

    @classmethod
    def from_dict(cls, data, source_path=None):
        if not isinstance(data, dict):
            raise ValueError("test file must contain a JSON object")
        channels = data.get("channels")
        if not isinstance(channels, list) or len(channels) != 4:
            raise ValueError("channels must be a list of 4 channel objects")
        baud = data.get("decoder_baud", None)
        if baud is not None:
            if isinstance(baud, bool) or not isinstance(baud, (int, float)) or int(baud) <= 0:
                raise ValueError("decoder_baud must be a positive number or null")
            baud = int(baud)
        reference = data.get("reference", None)
        if reference is not None and not isinstance(reference, str):
            raise ValueError("reference must be a string path or null")
        measurements = data.get("measurements", list(DEFAULT_METRICS))
        if not isinstance(measurements, list) or not all(isinstance(m, str) for m in measurements):
            raise ValueError("measurements must be a list of strings")
        unknown_metrics = [m for m in measurements if m not in METRIC_NAMES]
        if unknown_metrics:
            raise ValueError(f"unknown measurements: {', '.join(unknown_metrics)}")
        panels = data.get("panels", ["Test Guide / Hookup"])
        if not isinstance(panels, list) or not all(isinstance(p, str) for p in panels):
            raise ValueError("panels must be a list of strings")
        unknown_panels = [p for p in panels if p not in PANEL_NAMES]
        if unknown_panels:
            raise ValueError(f"unknown panels: {', '.join(unknown_panels)}")
        signal = data.get("sim_signal", "cal")
        if not isinstance(signal, str) or signal not in KNOWN_SIGNALS:
            raise ValueError(f"sim_signal must be one of {', '.join(KNOWN_SIGNALS)}")
        subcategory = data.get("subcategory", "")
        if not isinstance(subcategory, str):
            raise ValueError("subcategory must be a string")
        return cls(
            id=_slug(_as_text(data.get("id", ""), "id")),
            category=_as_text(data.get("category", ""), "category", CATEGORIES),
            subcategory=subcategory.strip(),
            title=_as_text(data.get("title", ""), "title"),
            channels=[ChannelConfig.from_dict(ch, i) for i, ch in enumerate(channels)],
            timebase=_as_text(data.get("timebase", "1 ms/div"), "timebase", TIMEBASE_LABELS),
            trigger=TriggerConfig.from_dict(data.get("trigger")),
            math=_as_text(data.get("math", "Off"), "math", MATH_MODES),
            decoder=_as_text(data.get("decoder", "Off"), "decoder", DECODER_PROTOS),
            decoder_baud=baud,
            measurements=list(measurements),
            panels=list(panels),
            reference=reference.strip() if isinstance(reference, str) and reference.strip() else None,
            sim_signal=signal,
            guide=GuideInfo.from_dict(data.get("guide")),
            pass_fail=PassFail.from_dict(data.get("pass_fail")),
            source_path=source_path,
        )


def guide_html(test: GuidedTest) -> str:
    """Rich-text body for the Test Guide dock."""
    import html as html_mod

    def esc(text):
        return html_mod.escape(text or "—")

    rows = []
    for index, ch in enumerate(test.channels, start=1):
        rows.append(
            "<tr>"
            f"<td>CH{index}</td>"
            f"<td>{'On' if ch.enabled else 'Off'}</td>"
            f"<td>{esc(ch.vdiv)}</td>"
            f"<td>{esc(ch.coupling)}</td>"
            f"<td>{esc(ch.probe)}</td>"
            f"<td>{esc(ch.label)}</td>"
            "</tr>"
        )
    ref = esc(test.reference) if test.reference else "—"
    baud = f" @ {test.decoder_baud} baud" if test.decoder_baud else ""
    pf = esc(test.pass_fail.summary()) if test.pass_fail else "—"
    g = test.guide
    return (
        f"<h2 style='margin:0 0 6px 0;'>{esc(test.title)}</h2>"
        f"<p style='color:#8B949E;margin:0 0 8px 0;'>{esc(test.category)}"
        f"{' / ' + esc(test.subcategory) if test.subcategory else ''}</p>"
        f"<p><b>Purpose.</b> {esc(g.purpose)}</p>"
        f"<p><b>Hookup.</b> {esc(g.hookup)}</p>"
        f"<p><b>Accessories.</b> {esc(g.accessories)}</p>"
        f"<p><b>Waveform.</b> {esc(g.waveform_notes)}</p>"
        f"<p><b>Diagnosis.</b> {esc(g.diagnosis)}</p>"
        "<table cellspacing='0' cellpadding='3' style='border-collapse:collapse;'>"
        "<tr><th align='left'>Ch</th><th align='left'>State</th><th align='left'>V/div</th>"
        "<th align='left'>Coup</th><th align='left'>Probe</th><th align='left'>Label</th></tr>"
        + "".join(rows)
        + "</table>"
        f"<p><b>Timebase.</b> {esc(test.timebase)} &nbsp; <b>Trigger.</b> "
        f"{esc(test.trigger.source)} {esc(test.trigger.slope)} @ {test.trigger.level:.2f} "
        f"({esc(test.trigger.mode)})</p>"
        f"<p><b>Math.</b> {esc(test.math)} &nbsp; <b>Decoder.</b> {esc(test.decoder)}{esc(baud)}</p>"
        f"<p><b>Reference.</b> {ref}</p>"
        f"<p><b>Pass / fail.</b> {pf}</p>"
    )


class TestRegistry:
    """Load every JSON guided test and build the Tests menu tree."""

    def __init__(self, catalog_dir=None, user_dir=USER_TEST_DIR, include_user=True):
        self.catalog_dir = catalog_dir or default_catalog_dir()
        self.user_dir = user_dir
        self.include_user = include_user
        self.tests = []
        self.errors = []
        self.reload()

    def reload(self):
        self.tests = []
        self.errors = []
        seen = set()
        for path in self._json_files(self.catalog_dir):
            self._load_file(path, seen)
        if self.include_user and self.user_dir:
            for path in self._json_files(self.user_dir):
                self._load_file(path, seen)
        order = {name: index for index, name in enumerate(CATEGORIES)}
        self.tests.sort(key=lambda t: (order.get(t.category, 99), t.subcategory.lower(), t.title.lower()))

    def _json_files(self, directory):
        if not directory or not os.path.isdir(directory):
            return []
        found = []
        for root, _dirs, files in os.walk(directory):
            for name in files:
                if name.lower().endswith(".json"):
                    found.append(os.path.join(root, name))
        return sorted(found)

    def _load_file(self, path, seen):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            test = GuidedTest.from_dict(data, source_path=path)
            self._check_reference(test)
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            self.errors.append(f"{path}: {exc}")
            return
        if test.id in seen:
            self.errors.append(f"{path}: duplicate test id '{test.id}'")
            return
        seen.add(test.id)
        self.tests.append(test)

    def _check_reference(self, test):
        if not test.reference:
            return
        if os.path.isabs(test.reference):
            full = test.reference
        else:
            full = os.path.join(repo_root(), test.reference)
        if not os.path.isfile(full):
            raise ValueError(f"reference file not found: {test.reference}")

    def by_category(self):
        grouped = {name: [] for name in CATEGORIES}
        for test in self.tests:
            grouped.setdefault(test.category, []).append(test)
        return grouped

    def get(self, test_id):
        for test in self.tests:
            if test.id == test_id:
                return test
        return None

    def search(self, query):
        words = [part for part in str(query).lower().split() if part]
        if not words:
            return list(self.tests)
        hits = []
        for test in self.tests:
            blob = " ".join((
                test.id, test.category, test.subcategory, test.title, test.sim_signal,
                test.guide.purpose, test.guide.hookup, test.guide.accessories,
                test.guide.waveform_notes, test.guide.diagnosis,
                " ".join(ch.label for ch in test.channels),
            )).lower()
            if all(word in blob for word in words):
                hits.append(test)
        return hits

    def resolve_reference(self, test):
        if not test or not test.reference:
            return None
        if os.path.isabs(test.reference):
            return test.reference
        return os.path.join(repo_root(), test.reference)

    def save_user_test(self, test: GuidedTest):
        """Write a test into the My Tests directory and reload."""
        os.makedirs(self.user_dir, exist_ok=True)
        test.category = "My Tests"
        base = _slug(test.id or test.title)
        path = os.path.join(self.user_dir, f"{base}.json")
        suffix = 2
        while os.path.exists(path) and self._file_id(path) != test.id:
            path = os.path.join(self.user_dir, f"{base}-{suffix}.json")
            suffix += 1
        test.id = os.path.splitext(os.path.basename(path))[0]
        test.source_path = path
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(test.to_dict(), handle, indent=2)
            handle.write("\n")
        self.reload()
        return path

    def _file_id(self, path):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return str(data.get("id", ""))
        except (OSError, json.JSONDecodeError):
            return ""
