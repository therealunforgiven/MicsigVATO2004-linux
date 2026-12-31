"""Probe scaling, reference-file loading, and auto-verify math.

Backends emit volts at the BNC. Display units are ``sample * probe_factor``
(1.0 for a 1X probe, 10.0 for a 10X probe, A/V or PSI/V for clamps and
transducers). Reference ``.npz`` files store those display units.
"""

from __future__ import annotations

import csv
import json
import math
import os
import re

import numpy as np

PROBE_SCALES = {
    "x1 (1:1)": 1.0,
    "x10 (10:1)": 10.0,
    "20A Clamp (100mV/A)": 10.0,
    "60A Clamp (10mV/A)": 100.0,
    "600A Clamp (1mV/A)": 1000.0,
    "Pressure (100 PSI/V)": 100.0,
}

# Coarse steps used when a reference is auto-fitted. The channel control
# offers the full front-end list below.
VDIV_STEPS = (("1V", 1.0), ("2V", 2.0), ("5V", 5.0))
HARDWARE_VDIV_LABELS = (
    "5mV", "10mV", "20mV", "50mV", "100mV", "200mV", "500mV",
    "1V", "2V", "5V", "10V",
)

# On-screen vertical zoom. Independent of the hardware V/div sent to the scope.
# The low end of the list is the front-end floor (5 mV/div). Reference auto-fit
# still uses the coarse VDIV_STEPS above.
DISPLAY_VDIV_STEPS = (
    (0.005, "5 mV/div"),
    (0.01, "10 mV/div"),
    (0.02, "20 mV/div"),
    (0.05, "50 mV/div"),
    (0.1, "100 mV/div"),
    (0.2, "200 mV/div"),
    (0.5, "500 mV/div"),
    (1.0, "1 V/div"),
    (2.0, "2 V/div"),
    (5.0, "5 V/div"),
    (10.0, "10 V/div"),
    (20.0, "20 V/div"),
    (50.0, "50 V/div"),
)
DISPLAY_VDIV_BY_LABEL = {label: value for value, label in DISPLAY_VDIV_STEPS}


def voltage_axis_unit(y0, y1):
    """Unit for a Y window. Millivolt grids read as mV; wider grids stay V/A.

    Eight divisions at 100 mV/div is 0.8 V. Anything finer is labeled in
    millivolts, unless the trace sits on a volt-scale offset (a few millivolts
    of ripple around 12 V is still easier to read in volts).
    """
    span = abs(float(y1) - float(y0))
    peak = max(abs(float(y0)), abs(float(y1)))
    if 0.0 < span <= 0.8 + 1e-9 and peak < 1.0 - 1e-12:
        return "mV"
    return "V/A"


def _pretty_number(shown):
    shown = float(shown)
    if abs(shown) < 5e-13:
        shown = 0.0
    av = abs(shown)
    if av >= 100.0:
        text = f"{shown:.0f}"
    elif av >= 10.0:
        text = f"{shown:.1f}"
    elif av >= 1.0:
        text = f"{shown:.2f}"
    else:
        text = f"{shown:.3f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text in ("-0", ""):
        return "0"
    return text


def _fixed_number(shown, step):
    shown = float(shown)
    if step is None or not math.isfinite(step) or step <= 0.0:
        return _pretty_number(shown)
    if step >= 1.0 - 1e-12:
        places = 0
    else:
        places = int(math.ceil(-math.log10(step) - 1e-12))
        places = max(0, min(places, 6))
    text = f"{shown:.{places}f}"
    if text.startswith("-") and abs(float(text)) == 0.0:
        text = text[1:]
    return text


def format_voltage(value, spacing=None):
    """Format one vertical reading so millivolts do not collapse to ``0.00 V``.

    Values below 1 V are written in millivolts (``5 mV``, not ``0.01`` or
    ``0.00``). ``spacing`` is the tick step in volts; a step finer than 10 mV
    on a volt-scale offset keeps enough decimals (``12.005 V``).
    """
    value = float(value)
    if not math.isfinite(value):
        return ""
    step = None
    if spacing is not None:
        step = abs(float(spacing))
        if not math.isfinite(step) or step == 0.0:
            step = None
    if abs(value) < 1.0 - 1e-12 and (step is None or step < 0.1):
        shown_step = None if step is None else step * 1000.0
        return _fixed_number(value * 1000.0, shown_step) + " mV"
    if step is None:
        return f"{value:.2f} V"
    return _fixed_number(value, step) + " V"


def format_voltage_ticks(values, spacing, millivolts=False):
    """Tick labels for one Y-axis level.

    ``millivolts`` prints the numbers in mV (``5`` for 0.005 V) so they match
    an axis titled mV. Otherwise the numbers stay in volts, with enough
    decimals that a 5 mV step does not round to ``0.00``.
    """
    step = abs(float(spacing)) if spacing else 0.0
    if not math.isfinite(step):
        step = 0.0
    scale = 1000.0 if millivolts else 1.0
    shown_step = step * scale if step else None
    return [_fixed_number(float(value) * scale, shown_step) for value in values]


TIMEBASES = (
    (1.0, "1 us/div"),
    (2.0, "2 us/div"),
    (10.0, "10 us/div"),
    (20.0, "20 us/div"),
    (50.0, "50 us/div"),
    (100.0, "100 us/div"),
    (200.0, "200 us/div"),
    (1000.0, "1 ms/div"),
    (2000.0, "2 ms/div"),
    (5000.0, "5 ms/div"),
    (10000.0, "10 ms/div"),
    (20000.0, "20 ms/div"),
    (50000.0, "50 ms/div"),
    (100000.0, "100 ms/div"),
)

TIMEBASE_LABELS = tuple(label for _, label in TIMEBASES)

METRIC_NAMES = (
    "Period", "Freq.", "RiseTime", "FallTime", "Delay", "+Duty", "-Duty",
    "+Width", "-Width", "BurstW.", "ROV", "FOV", "Phase", "PK-PK", "Amp.",
    "High", "Low", "Max", "Min", "RMS", "CRMS", "Mean", "CMean",
)

DEFAULT_METRICS = ("Mean", "High", "Low", "PK-PK", "RMS", "+Duty", "Freq.", "Period")

MATH_MODES = (
    "Off",
    "CH1 - CH2 (Diff)",
    "CH1 + CH2 (Sum)",
    "CH1 * CH2 (Power W)",
    "Invert CH2 (-CH2)",
    "CH1 Duty Cycle %",
    "CH1 vs REF (Auto-Verify)",
)

COUPLINGS = ("DC", "AC", "GND")
VDIV_LABELS = HARDWARE_VDIV_LABELS


def hardware_vdiv_volts(text):
    """Volts per division from a hardware combo label such as ``5mV`` or ``2V``."""
    raw = str(text).strip().lower().replace(" ", "")
    if raw.endswith("mv"):
        return float(raw[:-2]) / 1000.0
    if raw.endswith("v"):
        return float(raw[:-1])
    return float(raw)


def apply_probe(samples, probe_mult):
    """Scale BNC volts into engineering units. A 1X probe is unity gain."""
    return np.asarray(samples, dtype=np.float64) * float(probe_mult)


def choose_display_vdiv(peak_to_peak, steps=None):
    """Pick a display V/div so ``peak_to_peak`` fills about half to three quarters of 8 divisions.

    Returns the volts-per-division value, or ``None`` when there is no signal.
    """
    values = [value for value, _label in (steps or DISPLAY_VDIV_STEPS)]
    pp = float(peak_to_peak)
    if not np.isfinite(pp) or pp <= 1e-9:
        return None
    # 8 divisions. 75% fill → pp = 6*vdiv. 50% fill → pp = 4*vdiv.
    fine = pp / 6.0
    coarse = pp / 4.0
    in_band = [step for step in values if fine <= step <= coarse]
    if in_band:
        return min(in_band)
    fitting = [step for step in values if 8.0 * step + 1e-9 >= pp]
    if fitting:
        return min(fitting)
    return values[-1]


def live_rate_for_timebase(label):
    """Sample rate this VTO2004 reports when a frame holds 100000 samples.

    The soak unit returned 100000 samples at every timebase. Those samples
    stay at the decimated rate, acquisition clock / 5. At 100 us/div that
    is 10 MS/s. Reporting the 50 MHz clock drew a 1 kHz square as 5 kHz.
    """
    text = str(label or "")
    table = {
        "1 us/div": 50_000_000.0,
        "2 us/div": 50_000_000.0,
        "10 us/div": 50_000_000.0,
        "20 us/div": 50_000_000.0,
        "50 us/div": 10_000_000.0,
        "100 us/div": 10_000_000.0,
        "200 us/div": 50_000_000.0,
        "1 ms/div": 10_000_000.0,
        "2 ms/div": 5_000_000.0,
        "5 ms/div": 2_000_000.0,
        "10 ms/div": 1_000_000.0,
        "20 ms/div": 500_000.0,
        "50 ms/div": 200_000.0,
        "100 ms/div": 100_000.0,
    }
    if text in table:
        return table[text]
    if not text.endswith("/div") and (text + "/div") in table:
        return table[text + "/div"]
    compact = text.replace(" ", "")
    for key, rate in table.items():
        if key.replace(" ", "") == compact or key.replace(" ", "").replace("/div", "") == compact:
            return rate
    return 0.0


def timebase_to_us(label):
    text = str(label).strip()
    number = float(text.split()[0])
    if "ms" in text:
        return number * 1000.0
    return number


def _npz_text(val):
    arr = np.asarray(val)
    if arr.shape == ():
        item = arr.item()
    elif arr.size == 1:
        item = arr.reshape(-1)[0]
        item = item.item() if isinstance(item, np.generic) else item
    else:
        return str(val)
    if isinstance(item, bytes):
        return item.decode("utf-8", errors="replace")
    return str(item)


def load_reference_arrays(path):
    """Load a known-good ``t``/``y`` reference.

    Returns ``(t, y, meta)`` or ``None`` when the file is not a reference.
    ``meta`` always includes ``title``, ``notes``, ``_span_s``, ``_ymin``,
    ``_ymax``, and ``_vmax`` so callers can use ``meta.get(...)``.
    """
    data = np.load(path, allow_pickle=False)
    if "t" not in data.files or "y" not in data.files:
        return None
    t = np.asarray(data["t"], dtype=np.float64).reshape(-1)
    y = np.asarray(data["y"], dtype=np.float64).reshape(-1)
    meta = {k: _npz_text(data[k]) for k in data.files if k not in ("t", "y")}
    meta.setdefault("title", os.path.basename(path))
    meta.setdefault("notes", "Loaded known-good reference.")
    meta["_span_s"] = float(t[-1] - t[0]) if len(t) > 1 else 0.0
    meta["_ymin"] = float(np.min(y)) if len(y) else 0.0
    meta["_ymax"] = float(np.max(y)) if len(y) else 1.0
    meta["_vmax"] = float(np.max(np.abs(y))) if len(y) else 1.0
    return t, y, meta


def suggest_timebase(span_s):
    """Pick the 10-division timebase closest to ``span_s``."""
    if span_s <= 0:
        return "1 ms/div"
    per_div_us = (float(span_s) / 10.0) * 1e6
    return min(TIMEBASES, key=lambda item: abs(item[0] - per_div_us))[1]


def suggest_hardware_scale(ymin, ymax, notes=""):
    """Choose a hardware V/div and probe so the reference fits on screen.

    Reference samples are engineering units (tip volts, amps, or PSI). The
    hardware V/div setting is volts at the BNC, so a 315 V COP capture needs
    a 10X probe and 5 V/div (about 50 V/div at the tip), not a 1X probe left
    on a 5 V range.
    """
    peak = max(abs(float(ymin)), abs(float(ymax)), 1e-9)
    span = max(float(ymax) - float(ymin), 1e-9)
    notes_l = (notes or "").lower()
    # Word boundaries so "ramp" / "sample" are not treated as a current clamp.
    currentish = re.search(r"\b(amps?|ampere|current|inrush|clamp|cranking|apk)\b", notes_l) is not None
    if currentish:
        if peak <= 25.0:
            probes = (
                ("20A Clamp (100mV/A)", 10.0),
                ("60A Clamp (10mV/A)", 100.0),
                ("600A Clamp (1mV/A)", 1000.0),
            )
        elif peak <= 100.0:
            probes = (
                ("60A Clamp (10mV/A)", 100.0),
                ("20A Clamp (100mV/A)", 10.0),
                ("600A Clamp (1mV/A)", 1000.0),
            )
        else:
            probes = (
                ("600A Clamp (1mV/A)", 1000.0),
                ("60A Clamp (10mV/A)", 100.0),
                ("20A Clamp (100mV/A)", 10.0),
            )
    else:
        probes = (("x1 (1:1)", 1.0), ("x10 (10:1)", 10.0))

    for probe, mult in probes:
        bnc_peak = peak / mult
        bnc_span = span / mult
        for label, hw in VDIV_STEPS:
            fits_centered = bnc_peak <= 4.0 * hw * 0.95
            fits_shifted = bnc_span <= 8.0 * hw * 0.95 and bnc_peak <= 8.0 * hw * 0.95
            if fits_centered or fits_shifted:
                return label, probe
    return "5V", probes[-1][0]


def compare_waveforms(t_live, y_live, t_ref, y_ref):
    """Align ``y_live`` to a reference and score the match.

    Returns a dict with ``diff``, ``aligned_ref``, ``match_pct``, ``rms_err``,
    ``max_dev``, and ``shift``, or ``None`` when either waveform is too short.
    A time shift of up to one third of the record is corrected before scoring.
    """
    y_live = np.asarray(y_live, dtype=np.float64).reshape(-1)
    t_live = np.asarray(t_live, dtype=np.float64).reshape(-1)
    y_ref = np.asarray(y_ref, dtype=np.float64).reshape(-1)
    t_ref = np.asarray(t_ref, dtype=np.float64).reshape(-1)
    if min(len(y_live), len(y_ref), len(t_live), len(t_ref)) < 16:
        return None
    if len(t_live) != len(y_live) or len(t_ref) != len(y_ref):
        return None

    t0_l = t_live - t_live[0]
    t0_r = t_ref - t_ref[0]
    if np.any(np.diff(t0_r) <= 0):
        t0_r = np.maximum.accumulate(t0_r + np.linspace(0.0, 1e-15, len(t0_r)))
    y_ref_interp = np.interp(t0_l, t0_r, y_ref, left=float(y_ref[0]), right=float(y_ref[-1]))

    shift = 0
    a = y_live - float(np.mean(y_live))
    b = y_ref_interp - float(np.mean(y_ref_interp))
    if float(np.std(a)) > 1e-4 and float(np.std(b)) > 1e-4:
        corr = np.fft.irfft(np.fft.rfft(a) * np.conj(np.fft.rfft(b)), n=len(a))
        shift = int(np.argmax(corr))
        if shift > len(a) // 2:
            shift -= len(a)
        if abs(shift) < max(1, len(a) // 3):
            y_ref_interp = np.roll(y_ref_interp, shift)
        else:
            shift = 0

    diff = y_live - y_ref_interp
    span = max(0.1, float(np.percentile(y_ref_interp, 95) - np.percentile(y_ref_interp, 5)))
    rms_err = float(np.sqrt(np.mean(np.square(diff))))
    max_dev = float(np.max(np.abs(diff)))
    match_pct = max(0.0, min(100.0, 100.0 * (1.0 - (rms_err / span))))
    return {
        "diff": diff,
        "aligned_ref": y_ref_interp,
        "match_pct": float(match_pct),
        "rms_err": rms_err,
        "max_dev": max_dev,
        "shift": int(shift),
    }


# ---------------------------------------------------------------------------
# Waveform files (CSV comments, JSON, NPZ) and two-trace error math.
# Capture files store volts at the BNC plus the probe that was in use.
# Reference t/y files and plain numeric CSVs store display units already.
# ---------------------------------------------------------------------------

WAVEFORM_EXTENSIONS = (".csv", ".npz", ".json")
MAX_COMPARE_POINTS = 120_000

COMPARE_PRESETS = (
    "Off",
    "Raw Diff (A-B)",
    "Abs Error |A-B|",
    "Aligned Voltage Error",
    "Timing / Edge Error",
    "Envelope / Tolerance Check",
)

COMPARE_SOURCES = ("CH1", "CH2", "CH3", "CH4", "Ref A", "Ref B")

COMPARE_PRESET_TIPS = {
    "Off": "Hide the comparison math channel.",
    "Raw Diff (A-B)": "Signed voltage error with no time shift. A timing offset shows up as tall spikes on every edge.",
    "Abs Error |A-B|": "Absolute voltage error. Distance between the traces, ignoring which one is higher.",
    "Aligned Voltage Error": "Shift A so it lines up with B, then show A−B. Voltage faults remain; trigger jitter drops out.",
    "Timing / Edge Error": "Cross-correlation Δt plus a per-edge timing trace. Late cams, a stretched chain, or a missing tooth stand out.",
    "Envelope / Tolerance Check": "Aligned |A−B| with a tolerance band. Only the parts that exceed the voltage limit are flagged.",
}

_ALIGN_PRESETS = {"Aligned Voltage Error", "Envelope / Tolerance Check"}
_ABS_PRESETS = {"Abs Error |A-B|", "Envelope / Tolerance Check"}

_TIME_HEADERS = {"time_s", "time", "t", "times"}
_Y_HEADERS = {"y", "voltage", "volts", "v", "value"}
_CHANNEL_HEADERS = {"ch1": "CH1", "ch2": "CH2", "ch3": "CH3", "ch4": "CH4"}

_SETTINGS_TEXT_KEYS = (
    "timebase", "trigger_mode", "trigger_source", "trigger_slope",
    "title", "notes", "customer", "vehicle", "vin", "units",
)


def is_waveform_path(path):
    return str(path).lower().endswith(WAVEFORM_EXTENSIONS)


def format_delta_t(seconds):
    """Signed time offset. Positive values keep a leading plus."""
    if seconds is None:
        return "—"
    try:
        seconds = float(seconds)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(seconds):
        return "—"
    av = abs(seconds)
    if av < 5e-10:
        return "0 µs"
    if av >= 1.0:
        text = f"{seconds:.3f} s"
    elif av >= 1e-3:
        text = f"{seconds * 1e3:.3f} ms"
    elif av >= 1e-6:
        text = f"{seconds * 1e6:.1f} µs"
    else:
        text = f"{seconds * 1e9:.1f} ns"
    if seconds > 0 and not text.startswith("+"):
        text = "+" + text
    return text


def _comment_value(value):
    return str(value).replace("\r", " ").replace("\n", " ").strip()


def _coerce_bool(value):
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _channel_by_name(settings, name):
    for ch in settings.get("channels") or []:
        if ch.get("name") == name:
            return ch
    return None


def probe_factor(probe_label, explicit=None):
    if explicit is not None and explicit != "":
        try:
            return float(explicit)
        except (TypeError, ValueError):
            pass
    if probe_label in PROBE_SCALES:
        return float(PROBE_SCALES[probe_label])
    return 1.0


def dump_settings(settings):
    """JSON text for an NPZ ``settings_json`` field."""
    return json.dumps(_json_safe(settings))


def settings_comment_lines(settings):
    """Human-readable ``# key: value`` header for a capture CSV."""
    settings = settings or {}
    lines = ["# micsig-scope: 1"]
    if settings.get("units"):
        lines.append(f"# units: {_comment_value(settings['units'])}")
    if settings.get("sample_rate"):
        lines.append(f"# sample_rate: {float(settings['sample_rate']):.9g}")
    for key in _SETTINGS_TEXT_KEYS:
        if key == "units":
            continue
        value = settings.get(key)
        if value is None or value == "":
            continue
        lines.append(f"# {key}: {_comment_value(value)}")
    if settings.get("trigger_level") is not None and settings.get("trigger_level") != "":
        lines.append(f"# trigger_level: {float(settings['trigger_level']):.6g}")
    for ch in settings.get("channels") or []:
        name = str(ch.get("name") or "").strip().upper()
        if name not in ("CH1", "CH2", "CH3", "CH4"):
            continue
        prefix = name.lower()
        if "enabled" in ch:
            lines.append(f"# {prefix}_enabled: {1 if ch.get('enabled') else 0}")
        for field in ("vdiv", "coupling", "probe", "label"):
            value = ch.get(field)
            if value is None or value == "":
                continue
            lines.append(f"# {prefix}_{field}: {_comment_value(value)}")
        if ch.get("probe_factor") not in (None, ""):
            lines.append(f"# {prefix}_probe_factor: {float(ch['probe_factor']):.6g}")
    layout = settings.get("view_layout")
    if isinstance(layout, dict) and layout:
        lines.append("# view_layout: " + json.dumps(_json_safe(layout), separators=(",", ":")))
    elif isinstance(layout, str) and layout.strip():
        lines.append("# view_layout: " + layout.strip())
    return lines


def parse_settings_comments(lines):
    """Parse ``# key: value`` comments into a settings dict.

    Unknown comment lines are ignored. A file with no recognized keys
    returns an empty dict so the caller can infer a fallback.
    """
    raw = {}
    for line in lines:
        text = str(line).strip()
        if not text.startswith("#"):
            continue
        body = text[1:].strip()
        if ":" not in body:
            continue
        key, value = body.split(":", 1)
        key = key.strip().lower().replace(" ", "_")
        raw[key] = value.strip()
    if "triggerlevel" in raw and "trigger_level" not in raw:
        raw["trigger_level"] = raw["triggerlevel"]
    settings = {}
    if raw.get("sample_rate"):
        try:
            settings["sample_rate"] = float(raw["sample_rate"])
        except ValueError:
            pass
    if raw.get("trigger_level"):
        try:
            settings["trigger_level"] = float(raw["trigger_level"])
        except ValueError:
            pass
    if raw.get("view_layout"):
        try:
            parsed = json.loads(raw["view_layout"])
            if isinstance(parsed, dict):
                settings["view_layout"] = parsed
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
    for key in _SETTINGS_TEXT_KEYS:
        if raw.get(key):
            settings[key] = raw[key]
    channels = []
    explicit_probe = False
    for index in range(1, 5):
        prefix = f"ch{index}_"
        keys = [key for key in raw if key.startswith(prefix)]
        legacy_vdiv = raw.get("vdiv") if index == 1 else None
        legacy_probe = raw.get("probe") if index == 1 else None
        legacy_coupling = raw.get("coupling") if index == 1 else None
        if not keys and not any((legacy_vdiv, legacy_probe, legacy_coupling)):
            continue
        ch = {"name": f"CH{index}"}
        if f"{prefix}enabled" in raw:
            ch["enabled"] = _coerce_bool(raw[f"{prefix}enabled"])
        elif index == 1 and (legacy_vdiv or legacy_probe):
            ch["enabled"] = True
        for field in ("vdiv", "coupling", "probe", "label"):
            if raw.get(prefix + field):
                ch[field] = raw[prefix + field]
        if legacy_vdiv and "vdiv" not in ch:
            ch["vdiv"] = legacy_vdiv
        if legacy_probe and "probe" not in ch:
            ch["probe"] = legacy_probe
        if legacy_coupling and "coupling" not in ch:
            ch["coupling"] = legacy_coupling
        if raw.get(prefix + "probe_factor"):
            try:
                ch["probe_factor"] = float(raw[prefix + "probe_factor"])
            except ValueError:
                pass
        if ch.get("probe"):
            explicit_probe = True
        channels.append(ch)
    if channels:
        settings["channels"] = channels
    settings["_explicit_probe"] = explicit_probe
    return settings


def _json_safe(settings):
    """Plain-Python copy so ``json.dumps`` can store a settings header."""
    if not isinstance(settings, dict):
        return {}
    out = {}
    for key, value in settings.items():
        if key.startswith("_") or key == "channels":
            continue
        if value is None:
            continue
        if isinstance(value, (bool, str)):
            out[key] = value
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if math.isfinite(number):
                out[key] = number
        elif isinstance(value, dict):
            out[key] = _json_safe(value)
        elif isinstance(value, (list, tuple)):
            packed = []
            for item in value:
                if isinstance(item, dict):
                    packed.append(_json_safe(item))
                elif isinstance(item, (bool, str, int, float)) or item is None:
                    packed.append(item)
                else:
                    packed.append(str(item))
            out[key] = packed
        else:
            out[key] = str(value)
    channels = []
    for ch in settings.get("channels") or []:
        if not isinstance(ch, dict):
            continue
        item = {"name": str(ch.get("name") or "")}
        if "enabled" in ch:
            item["enabled"] = bool(ch.get("enabled"))
        for field in ("vdiv", "coupling", "probe", "label"):
            if ch.get(field):
                item[field] = str(ch[field])
        if ch.get("probe_factor") not in (None, ""):
            try:
                item["probe_factor"] = float(ch["probe_factor"])
            except (TypeError, ValueError):
                pass
        channels.append(item)
    if channels:
        out["channels"] = channels
    return out


def infer_settings(t, y, notes=""):
    """Timebase, sample rate, and a CH1 scale guessed from the samples."""
    t = np.asarray(t, dtype=np.float64).reshape(-1)
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = min(len(t), len(y))
    t, y = t[:n], y[:n]
    span = float(t[-1] - t[0]) if n > 1 else 0.0
    rate = 0.0
    if n > 2:
        dt = float(np.median(np.diff(t)))
        if dt > 0 and math.isfinite(dt):
            rate = 1.0 / dt
    ymin = float(np.min(y)) if n else 0.0
    ymax = float(np.max(y)) if n else 1.0
    vdiv, probe = suggest_hardware_scale(ymin, ymax, notes)
    return {
        "sample_rate": rate,
        "timebase": suggest_timebase(span),
        "channels": [{
            "name": "CH1",
            "enabled": True,
            "vdiv": vdiv,
            "coupling": "DC",
            "probe": probe,
            "label": "",
            "probe_factor": probe_factor(probe),
        }],
    }


def _merge_inferred(settings, t, y, notes="", explicit_probe=False):
    """Fill timebase, rate, and CH1 scale when the file did not record them."""
    settings = dict(settings or {})
    guessed = infer_settings(t, y, notes)
    inferred = False
    if not settings.get("sample_rate"):
        settings["sample_rate"] = guessed["sample_rate"]
        inferred = True
    if not settings.get("timebase"):
        settings["timebase"] = guessed["timebase"]
        inferred = True
    channels = list(settings.get("channels") or [])
    if not channels:
        settings["channels"] = guessed["channels"]
        inferred = True
    else:
        first = dict(channels[0])
        if not first.get("vdiv"):
            first["vdiv"] = guessed["channels"][0]["vdiv"]
            inferred = True
        if not first.get("probe"):
            first["probe"] = guessed["channels"][0]["probe"]
            first["probe_factor"] = guessed["channels"][0]["probe_factor"]
            inferred = True
        first.setdefault("name", "CH1")
        first.setdefault("coupling", "DC")
        first.setdefault("enabled", True)
        channels[0] = first
        settings["channels"] = channels
    settings["_explicit_probe"] = bool(explicit_probe)
    return settings, inferred


class LoadedWaveform:
    """One waveform file, normalized for overlay and for settings apply."""

    def __init__(self, t, channels, sample_rate, settings, title, notes, units, inferred, explicit_probe, kind, path):
        self.t = np.asarray(t, dtype=np.float64).reshape(-1)
        self.channels = {name: np.asarray(arr, dtype=np.float64).reshape(-1) for name, arr in channels.items()}
        self.sample_rate = float(sample_rate or 0.0)
        self.settings = settings or {}
        self.title = title or ""
        self.notes = notes or ""
        self.units = units if units in ("bnc", "display") else "display"
        self.inferred = bool(inferred)
        self.explicit_probe = bool(explicit_probe)
        self.kind = kind
        self.path = path or ""

    @property
    def primary_name(self):
        for name in ("CH1", "CH2", "CH3", "CH4", "y"):
            if name in self.channels and len(self.channels[name]):
                return name
        return next(iter(self.channels))

    def probe_factor_for(self, name):
        ch = _channel_by_name(self.settings, name) or {}
        return probe_factor(ch.get("probe"), ch.get("probe_factor"))

    def display_y(self, name=None, fallback_factor=None):
        """Samples in the same units as the on-screen traces.

        BNC captures with a saved probe are scaled by that probe. A BNC file
        that forgot the probe uses ``fallback_factor`` (the probe currently
        selected on the scope) so the overlay matches the live trace.
        Display-unit references are returned unchanged.
        """
        name = name or self.primary_name
        y = np.asarray(self.channels[name], dtype=np.float64)
        if self.units != "bnc":
            return y
        if self.explicit_probe:
            return y * self.probe_factor_for(name)
        if fallback_factor is None:
            return y
        return y * float(fallback_factor)

    def scope_settings(self):
        """Settings to push onto the scope controls.

        A BNC capture that did not record a probe must not overwrite the
        probe the user already has selected. Display-unit references still
        carry the inferred 10X / clamp suggestion.
        """
        settings = _json_safe(self.settings)
        if self.units == "bnc" and not self.explicit_probe:
            for ch in settings.get("channels") or []:
                ch.pop("probe", None)
                ch.pop("probe_factor", None)
        return settings


def _finite_pair(t, y):
    t = np.asarray(t, dtype=np.float64).reshape(-1)
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = min(len(t), len(y))
    if n == 0:
        return t[:0], y[:0]
    t, y = t[:n], y[:n]
    mask = np.isfinite(t) & np.isfinite(y)
    return t[mask], y[mask]


def _make_time(n, sample_rate, time=None):
    if time is not None and len(time) >= 2:
        return np.asarray(time, dtype=np.float64).reshape(-1)
    rate = float(sample_rate or 0.0)
    if rate > 0 and n > 0:
        return np.arange(n, dtype=np.float64) / rate
    return np.arange(n, dtype=np.float64)


def _package_waveform(t, channels, settings, path, kind, units, notes=""):
    primary = None
    for name in ("CH1", "CH2", "CH3", "CH4", "y"):
        if name in channels and len(channels[name]):
            primary = channels[name]
            break
    if primary is None:
        return None
    t, primary_f = _finite_pair(t, primary)
    if len(primary_f) < 2:
        return None
    # Keep every channel on the same finite mask length as the time base.
    n = min(len(t), min(len(arr) for arr in channels.values()))
    t = np.asarray(t[:n], dtype=np.float64)
    channels = {name: np.asarray(arr[:n], dtype=np.float64) for name, arr in channels.items()}
    explicit = bool(settings.get("_explicit_probe"))
    notes = notes or str(settings.get("notes") or "")
    title = str(settings.get("title") or os.path.basename(path or "") or "Waveform")
    merged, inferred = _merge_inferred(settings, t, channels.get("CH1", primary_f), f"{notes} {title}", explicit)
    if not merged.get("units"):
        merged["units"] = units
    rate = float(merged.get("sample_rate") or 0.0)
    return LoadedWaveform(
        t=t,
        channels=channels,
        sample_rate=rate,
        settings=merged,
        title=title,
        notes=notes,
        units=units,
        inferred=inferred,
        explicit_probe=explicit,
        kind=kind,
        path=path,
    )


def _normalize_header(cell):
    return str(cell).strip().lower().replace(" ", "_")


def _column_name(cell):
    key = _normalize_header(cell)
    if key in _TIME_HEADERS:
        return "time"
    if key in _CHANNEL_HEADERS:
        return _CHANNEL_HEADERS[key]
    if key in _Y_HEADERS:
        return "y"
    return ""


def _load_csv_waveform(path):
    comments = []
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as handle:
        for raw in handle:
            text = raw.strip()
            if not text:
                continue
            if text.startswith("#"):
                comments.append(text)
                continue
            rows.append(next(csv.reader([raw])))
    if len(rows) < 2:
        return None
    settings = parse_settings_comments(comments)
    header_cells = rows[0]
    named = [_column_name(cell) for cell in header_cells]
    raw_header = [_normalize_header(cell) for cell in header_cells]
    # time_s / CHx is a scope capture (BNC volts). t/y or a bare numeric
    # sheet is a waveform in display units.
    scope_capture = "time_s" in raw_header or any(key in _CHANNEL_HEADERS for key in raw_header)
    if "time" in named or any(name in ("CH1", "CH2", "CH3", "CH4", "y") for name in named):
        header = named
        data_rows = rows[1:]
    else:
        # No names: two numeric columns are time and voltage.
        try:
            [float(cell) for cell in header_cells[:2]]
        except ValueError:
            return None
        header = ["time", "y"]
        data_rows = rows
        scope_capture = False
    index = {}
    for col, name in enumerate(header):
        if name and name not in index:
            index[name] = col
    if "time" not in index:
        return None
    value_names = [name for name in ("CH1", "CH2", "CH3", "CH4", "y") if name in index]
    if not value_names:
        return None
    times = []
    columns = {name: [] for name in value_names}
    width = max(index.values()) + 1
    for row in data_rows:
        if len(row) < width:
            continue
        try:
            times.append(float(row[index["time"]]))
            for name in value_names:
                columns[name].append(float(row[index[name]]))
        except ValueError:
            continue
    if len(times) < 2:
        return None
    channels = {}
    for name, values in columns.items():
        key = "CH1" if name == "y" else name
        channels[key] = np.asarray(values, dtype=np.float64)
    units = str(settings.get("units") or "").lower()
    if units not in ("bnc", "display"):
        # A scope header (time_s / CHx) is a BNC capture. A bare numeric
        # sheet is whatever the meter showed, used as display units.
        units = "bnc" if scope_capture else "display"
    kind = "capture" if units == "bnc" else "reference"
    return _package_waveform(np.asarray(times), channels, settings, path, kind, units, settings.get("notes", ""))


def _settings_from_npz(data):
    files = set(data.files)
    if "settings_json" in files:
        try:
            parsed = json.loads(_npz_text(data["settings_json"]))
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, dict):
            parsed["_explicit_probe"] = any(
                isinstance(ch, dict) and ch.get("probe") for ch in (parsed.get("channels") or [])
            )
            return parsed
    raw_lines = []
    alias = {
        "triggerlevel": "trigger_level",
        "sample_rate": "sample_rate",
    }
    for key in data.files:
        if key in ("t", "y", "time_s", "CH1", "CH2", "CH3", "CH4"):
            continue
        text_key = alias.get(key, key)
        raw_lines.append(f"# {text_key}: {_npz_text(data[key])}")
    if "sample_rate" in files and not any(line.startswith("# sample_rate:") for line in raw_lines):
        rate = float(np.asarray(data["sample_rate"]).reshape(-1)[0])
        raw_lines.append(f"# sample_rate: {rate:.9g}")
    return parse_settings_comments(raw_lines)


def _load_npz_waveform(path):
    data = np.load(path, allow_pickle=False)
    files = set(data.files)
    settings = _settings_from_npz(data)
    channel_names = [name for name in ("CH1", "CH2", "CH3", "CH4") if name in files]
    if channel_names:
        channels = {name: np.asarray(data[name], dtype=np.float64).reshape(-1) for name in channel_names}
        n = min(len(arr) for arr in channels.values())
        rate = settings.get("sample_rate")
        if not rate and "sample_rate" in files:
            rate = float(np.asarray(data["sample_rate"]).reshape(-1)[0])
            settings["sample_rate"] = rate
        if "time_s" in files:
            t = np.asarray(data["time_s"], dtype=np.float64).reshape(-1)
        else:
            t = _make_time(n, rate)
        units = str(settings.get("units") or "bnc").lower()
        if units not in ("bnc", "display"):
            units = "bnc"
        return _package_waveform(t, channels, settings, path, "capture", units, settings.get("notes", ""))
    if "t" in files and "y" in files:
        t = np.asarray(data["t"], dtype=np.float64).reshape(-1)
        y = np.asarray(data["y"], dtype=np.float64).reshape(-1)
        units = "display"
        settings["units"] = "display"
        return _package_waveform(t, {"CH1": y}, settings, path, "reference", units, settings.get("notes", ""))
    return None


def _load_json_waveform(path):
    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    if not isinstance(payload, dict):
        return None
    settings = {key: payload.get(key) for key in (
        "sample_rate", "timebase", "trigger_mode", "trigger_source", "trigger_level",
        "trigger_slope", "title", "notes", "customer", "vehicle", "vin", "units",
        "view_layout",
    ) if payload.get(key) not in (None, "")}
    if isinstance(payload.get("channels"), list):
        settings["channels"] = payload["channels"]
        settings["_explicit_probe"] = any(
            isinstance(ch, dict) and ch.get("probe") for ch in payload["channels"]
        )
    elif isinstance(payload.get("channels"), dict):
        # {"CH1": [samples], ...} plus an optional settings list under "channel_settings".
        if isinstance(payload.get("channel_settings"), list):
            settings["channels"] = payload["channel_settings"]
            settings["_explicit_probe"] = any(
                isinstance(ch, dict) and ch.get("probe") for ch in payload["channel_settings"]
            )
    channels = {}
    for name in ("CH1", "CH2", "CH3", "CH4"):
        if name in payload:
            channels[name] = np.asarray(payload[name], dtype=np.float64).reshape(-1)
    if not channels and isinstance(payload.get("channels"), dict):
        for name, values in payload["channels"].items():
            key = _CHANNEL_HEADERS.get(str(name).lower(), "")
            if key and isinstance(values, list):
                channels[key] = np.asarray(values, dtype=np.float64).reshape(-1)
    single = None
    if "y" in payload:
        single = np.asarray(payload["y"], dtype=np.float64).reshape(-1)
    time = payload.get("time_s", payload.get("t"))
    if channels:
        n = min(len(arr) for arr in channels.values())
        t = _make_time(n, settings.get("sample_rate"), None if time is None else np.asarray(time))
        units = str(settings.get("units") or "bnc").lower()
        if units not in ("bnc", "display"):
            units = "bnc"
        return _package_waveform(t, channels, settings, path, "capture" if units == "bnc" else "reference", units, settings.get("notes", ""))
    if single is not None:
        t = _make_time(len(single), settings.get("sample_rate"), None if time is None else np.asarray(time))
        settings["units"] = "display"
        return _package_waveform(t, {"CH1": single}, settings, path, "reference", "display", settings.get("notes", ""))
    return None


def load_waveform_file(path):
    """Load a ``.csv``, ``.npz``, or ``.json`` waveform.

    Returns a :class:`LoadedWaveform`, or ``None`` when the file is missing,
    unreadable, or not a waveform. Callers can drop a file without guarding
    every parser error.
    """
    if not path or not os.path.isfile(path):
        return None
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".csv":
            return _load_csv_waveform(path)
        if ext == ".npz":
            return _load_npz_waveform(path)
        if ext == ".json":
            return _load_json_waveform(path)
    except (OSError, ValueError, TypeError, json.JSONDecodeError, UnicodeError, csv.Error, KeyError):
        return None
    return None


def _trace_matrix(traces, sample_rate):
    names = [name for name in ("CH1", "CH2", "CH3", "CH4") if name in traces and len(traces[name])]
    if not names:
        return None
    n = min(len(np.asarray(traces[name]).reshape(-1)) for name in names)
    if n < 2:
        return None
    rate = float(sample_rate or 0.0)
    columns = {name: np.asarray(traces[name], dtype=np.float64).reshape(-1)[:n] for name in names}
    return names, n, rate, columns


def write_waveform_csv(path, traces, sample_rate, settings):
    """Write a capture CSV whose ``# key: value`` header round-trips settings."""
    packed = _trace_matrix(traces, sample_rate)
    if packed is None:
        return False
    names, n, rate, columns = packed
    header_settings = _json_safe(settings)
    header_settings["sample_rate"] = rate
    header_settings["units"] = header_settings.get("units") or "bnc"
    dt = 1.0 / rate if rate else 0.0
    with open(path, "w", newline="", encoding="utf-8") as handle:
        for line in settings_comment_lines(header_settings):
            handle.write(line + "\n")
        writer = csv.writer(handle)
        writer.writerow(["time_s", *names])
        for i in range(n):
            writer.writerow([f"{i * dt:.9g}", *[f"{float(columns[name][i]):.9g}" for name in names]])
    return True


def write_waveform_npz(path, traces, sample_rate, settings):
    packed = _trace_matrix(traces, sample_rate)
    if packed is None:
        return False
    names, _n, rate, columns = packed
    header_settings = _json_safe(settings)
    header_settings["sample_rate"] = rate
    header_settings["units"] = header_settings.get("units") or "bnc"
    payload = {name: columns[name] for name in names}
    payload["sample_rate"] = np.float64(rate)
    if header_settings.get("timebase"):
        payload["timebase"] = str(header_settings["timebase"])
    if header_settings.get("title"):
        payload["title"] = str(header_settings["title"])
    payload["settings_json"] = json.dumps(header_settings)
    np.savez_compressed(path, **payload)
    return True


def write_waveform_json(path, traces, sample_rate, settings):
    packed = _trace_matrix(traces, sample_rate)
    if packed is None:
        return False
    names, n, rate, columns = packed
    header_settings = _json_safe(settings)
    header_settings["sample_rate"] = rate
    header_settings["units"] = header_settings.get("units") or "bnc"
    dt = 1.0 / rate if rate else 0.0
    payload = dict(header_settings)
    payload["time_s"] = [float(i * dt) for i in range(n)]
    for name in names:
        payload[name] = [float(value) for value in columns[name]]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle)
    return True


def _monotonic_time(t, y):
    t, y = _finite_pair(t, y)
    if len(t) < 4:
        return None
    t = t - float(t[0])
    if np.any(np.diff(t) <= 0):
        t = np.maximum.accumulate(t + np.linspace(0.0, 1e-15, len(t)))
    return t, y


def resample_pair(t_a, y_a, t_b, y_b, max_points=MAX_COMPARE_POINTS):
    """Interpolate two traces onto one uniform grid covering their overlap.

    Returns ``(t, a, b)`` or ``None`` when either trace is too short. The grid
    uses the finer of the two sample rates, capped so a long capture cannot
    stall the UI.
    """
    pa = _monotonic_time(t_a, y_a)
    pb = _monotonic_time(t_b, y_b)
    if pa is None or pb is None:
        return None
    ta, ya = pa
    tb, yb = pb
    t1 = min(float(ta[-1]), float(tb[-1]))
    if not math.isfinite(t1) or t1 <= 0:
        return None
    span_a = float(ta[-1]) if ta[-1] > 0 else 1.0
    span_b = float(tb[-1]) if tb[-1] > 0 else 1.0
    rate = max((len(ta) - 1) / span_a, (len(tb) - 1) / span_b)
    if not math.isfinite(rate) or rate <= 0:
        return None
    n = int(t1 * rate) + 1
    n = max(32, min(int(n), int(max_points)))
    grid = np.linspace(0.0, t1, n)
    # NaN outside the source, so a trace that starts late is not held at its
    # first sample. That clamp is a flat overhang and a full-scale step where
    # the real samples begin.
    a = np.interp(grid, ta, ya, left=np.nan, right=np.nan)
    b = np.interp(grid, tb, yb, left=np.nan, right=np.nan)
    ok = np.isfinite(a) & np.isfinite(b)
    if int(np.count_nonzero(ok)) < 16:
        return None
    if not np.all(ok):
        grid = grid[ok]
        a = a[ok]
        b = b[ok]
    return grid, a, b


def _pearson(a, b):
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    a = a - float(np.mean(a))
    b = b - float(np.mean(b))
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom < 1e-18:
        return 1.0 if float(np.max(np.abs(a - b))) < 1e-9 else 0.0
    return float(np.dot(a, b) / denom)


def _period_samples(y):
    """Dominant period in samples, or ``None`` when ``y`` is not periodic.

    Rising-edge spacing has to be stable, and the waveform has to still
    correlate with itself one period later. A single pulse fails both checks.
    """
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    if len(y) < 16:
        return None
    span = float(np.max(y) - np.min(y))
    if not math.isfinite(span) or span < 1e-6:
        return None
    mid = 0.5 * (float(np.max(y)) + float(np.min(y)))
    above = y > mid
    rises = np.where((~above[:-1]) & above[1:])[0]
    if len(rises) < 3:
        return None
    gaps = np.diff(rises.astype(np.float64))
    period = float(np.median(gaps))
    if not math.isfinite(period) or period < 4.0:
        return None
    mad = float(np.median(np.abs(gaps - period)))
    if mad > 0.2 * period:
        return None
    k = int(round(period))
    if k < 4 or k >= len(y) // 2:
        return None
    centered = y - float(np.mean(y))
    left = centered[:-k]
    right = centered[k:]
    denom = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denom < 1e-18:
        return None
    if float(np.dot(left, right) / denom) < 0.8:
        return None
    return period


def _shared_period_samples(a, b):
    """Period in samples when both traces repeat at nearly the same rate."""
    pa = _period_samples(a)
    pb = _period_samples(b)
    if pa is None or pb is None:
        return None
    if abs(pa - pb) / max(pa, pb) > 0.15:
        return None
    return 0.5 * (pa + pb)


def correlation_shift(a, b):
    """Samples by which A is late relative to B.

    Positive means A's features happen later. Shifting A earlier by that many
    samples (dropping the ends, not wrapping) lines A up with B. The search
    is limited to one third of the record, matching the auto-verify shift.

    Periodic traces have a correlation peak every cycle, and a longer record
    can make a peak one or two cycles away slightly taller than the nearest
    one. When both traces share a period, the search stays inside ±1/2 period
    so a 1 kHz square lines up within ±0.5 ms.
    """
    a = np.asarray(a, dtype=np.float64).reshape(-1)
    b = np.asarray(b, dtype=np.float64).reshape(-1)
    n = min(len(a), len(b))
    if n < 16:
        return 0, 0.0
    a = a[:n]
    b = b[:n]
    a0 = a - float(np.mean(a))
    b0 = b - float(np.mean(b))
    if float(np.std(a0)) < 1e-9 or float(np.std(b0)) < 1e-9:
        return 0, _pearson(a, b)
    nfft = 1 << int(math.ceil(math.log2(max(16, 2 * n - 1))))
    corr = np.fft.irfft(np.fft.rfft(b0, nfft) * np.conj(np.fft.rfft(a0, nfft)), nfft)
    max_lag = max(1, n // 3)
    period = _shared_period_samples(a, b)
    if period is not None:
        max_lag = min(max_lag, max(1, int(round(period / 2.0))))
    pos = corr[:max_lag + 1]
    neg = corr[-max_lag:]
    best_pos = int(np.argmax(pos))
    best_neg_i = int(np.argmax(neg))
    neg_lag = -max_lag + best_neg_i
    if float(pos[best_pos]) >= float(neg[best_neg_i]):
        lag = best_pos
    else:
        lag = neg_lag
    # corr[k] peaks when A is B delayed by ``-lag`` samples.
    a_late = int(-lag)
    return a_late, _pearson(a, b)


def _overlap_pair(a, b, a_late):
    """Drop the samples that a time shift would only pad.

    The kept samples are the real overlap. Nothing is wrapped or held at the
    end sample, so the cut does not invent a step at t = 0.
    """
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    k = int(a_late)
    if k == 0 or abs(k) >= len(a) - 8:
        return a, b, 0
    if k > 0:
        return a[k:], b[:-k], k
    k = -k
    return a[:-k], b[k:], -k


def _suppress_one_sample_edges(diff, a, b):
    """Drop a one-sample error where both traces step one sample apart.

    An integer lag cannot put an instantaneous edge on the same sample every
    time. That single sample is the full amplitude and is not a voltage fault.
    A spike that exists on only one trace is kept.
    """
    diff = np.array(np.asarray(diff, dtype=np.float64), copy=True)
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    n = min(len(diff), len(a), len(b))
    if n < 3:
        return diff
    diff = diff[:n]
    a = a[:n]
    b = b[:n]
    amp = max(float(np.max(a) - np.min(a)), float(np.max(b) - np.min(b)))
    if not math.isfinite(amp) or amp < 1e-6:
        return diff
    step_a = np.abs(np.diff(a)) > 0.5 * amp
    step_b = np.abs(np.diff(b)) > 0.5 * amp
    on_a = np.zeros(n, dtype=bool)
    on_b = np.zeros(n, dtype=bool)
    on_a[:-1] |= step_a
    on_a[1:] |= step_a
    on_b[:-1] |= step_b
    on_b[1:] |= step_b
    staggered = on_a & on_b
    small = np.abs(diff) < 0.15 * amp
    big = np.abs(diff) > 0.5 * amp
    isolated = np.zeros(n, dtype=bool)
    isolated[1:-1] = big[1:-1] & small[:-2] & small[2:]
    isolated[0] = bool(big[0] and small[1])
    isolated[-1] = bool(big[-1] and small[-2])
    diff[isolated & staggered] = 0.0
    return diff


def _span(y):
    y = np.asarray(y, dtype=np.float64)
    if len(y) < 4:
        return max(0.1, float(np.max(y) - np.min(y)) if len(y) else 0.1)
    return max(0.1, float(np.percentile(y, 95) - np.percentile(y, 5)))


def _voltage_error(diff, a, b):
    diff = np.asarray(diff, dtype=np.float64)
    a = np.asarray(a, dtype=np.float64)
    b = np.asarray(b, dtype=np.float64)
    return {
        "max_pos_v": float(np.max(diff)) if len(diff) else 0.0,
        "max_neg_v": float(np.min(diff)) if len(diff) else 0.0,
        "peak_abs_v": float(np.max(np.abs(diff))) if len(diff) else 0.0,
        "rms_v": float(np.sqrt(np.mean(np.square(diff)))) if len(diff) else 0.0,
        "delta_vpp": float((np.max(a) - np.min(a)) - (np.max(b) - np.min(b))) if len(a) and len(b) else 0.0,
        "delta_vmean": float(np.mean(a) - np.mean(b)) if len(a) and len(b) else 0.0,
    }


def _match_pct(rms_v, reference):
    span = _span(reference)
    return float(max(0.0, min(100.0, 100.0 * (1.0 - (float(rms_v) / span)))))


def estimate_freq(y, sample_rate):
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    if len(y) < 32 or sample_rate <= 0:
        return None
    mid = 0.5 * (float(np.max(y)) + float(np.min(y)))
    if float(np.max(y) - np.min(y)) < 1e-6:
        return None
    above = y > mid
    crossings = np.where((~above[:-1]) & above[1:])[0]
    if len(crossings) < 2:
        return None
    period = float(np.mean(np.diff(crossings)))
    if period <= 0:
        return None
    return float(sample_rate) / period


def pulse_and_duty(y, dt):
    """Median high-time and duty cycle about the 5/95 percent midpoint."""
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    if len(y) < 4 or dt <= 0:
        return None, None
    low = float(np.percentile(y, 5))
    high = float(np.percentile(y, 95))
    amp = high - low
    if amp < 1e-6:
        return None, None
    mid = 0.5 * (high + low)
    above = y >= mid
    duty = 100.0 * float(np.mean(above))
    edges = np.diff(above.astype(np.int8))
    rises = np.where(edges == 1)[0] + 1
    falls = np.where(edges == -1)[0] + 1
    widths = []
    for start in rises:
        later = falls[falls > start]
        if len(later):
            widths.append(float(later[0] - start) * float(dt))
    pulse = float(np.median(widths)) if widths else None
    return pulse, float(duty)


def find_edges(t, y):
    """Schmitt crossings at 30% and 70% of the 5/95 span.

    Returns a list of ``(polarity, time, index)`` with polarity ``r`` or ``f``.
    """
    t = np.asarray(t, dtype=np.float64).reshape(-1)
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = min(len(t), len(y))
    if n < 4:
        return []
    t, y = t[:n], y[:n]
    low = float(np.percentile(y, 5))
    high = float(np.percentile(y, 95))
    amp = high - low
    if amp < 1e-5:
        return []
    hi = low + 0.70 * amp
    lo = low + 0.30 * amp
    rise_idx = np.where((y[:-1] < hi) & (y[1:] >= hi))[0] + 1
    fall_idx = np.where((y[:-1] > lo) & (y[1:] <= lo))[0] + 1
    events = [(int(i), "r") for i in rise_idx] + [(int(i), "f") for i in fall_idx]
    events.sort()
    cleaned = []
    last = None
    for index, kind in events:
        if kind == last:
            continue
        cleaned.append((kind, float(t[index]), int(index)))
        last = kind
    return cleaned


def _edge_window(edges, record_s):
    times = [item[1] for item in edges]
    if len(times) >= 2:
        spacing = float(np.median(np.diff(np.sort(times))))
        if spacing > 0:
            return 0.45 * spacing
    return max(1e-9, 0.33 * float(record_s))


def match_edges(edges_a, edges_b, window_s):
    """Greedy same-polarity match. ``dt_s`` is A time minus B time."""
    pairs = []
    for kind in ("r", "f"):
        group_a = [item for item in edges_a if item[0] == kind]
        group_b = [item for item in edges_b if item[0] == kind]
        if not group_a or not group_b:
            continue
        start = 0
        used = set()
        for _pol, ta, _ia in group_a:
            while start < len(group_b) and group_b[start][1] < ta - window_s:
                start += 1
            best = None
            cursor = start
            while cursor < len(group_b) and group_b[cursor][1] <= ta + window_s:
                if cursor not in used:
                    err = abs(ta - group_b[cursor][1])
                    if best is None or err < best[0]:
                        best = (err, cursor)
                cursor += 1
            if best is None:
                continue
            used.add(best[1])
            tb = group_b[best[1]][1]
            pairs.append({
                "polarity": kind,
                "t_a": float(ta),
                "t_b": float(tb),
                "dt_s": float(ta - tb),
            })
    pairs.sort(key=lambda item: item["t_a"])
    return pairs


def _edge_dt_trace(t, pairs):
    t = np.asarray(t, dtype=np.float64)
    if len(t) == 0:
        return np.zeros(0, dtype=np.float64)
    if not pairs:
        return np.zeros(len(t), dtype=np.float64)
    et = np.array([item["t_a"] for item in pairs], dtype=np.float64)
    ed = np.array([item["dt_s"] for item in pairs], dtype=np.float64)
    order = np.argsort(et)
    et, ed = et[order], ed[order]
    idx = np.searchsorted(et, t, side="right") - 1
    idx = np.clip(idx, 0, len(ed) - 1)
    return ed[idx]


def _excursions(mask, dt):
    mask = np.asarray(mask, dtype=bool)
    if mask.size == 0 or not np.any(mask):
        return 0, 0.0
    padded = np.concatenate(([False], mask, [False]))
    starts = np.where((~padded[:-1]) & padded[1:])[0]
    return int(len(starts)), float(np.sum(mask) * float(dt))


def resolve_tolerance(a, b, tolerance_v, tolerance_pct):
    try:
        absolute = float(tolerance_v) if tolerance_v is not None else 0.0
    except (TypeError, ValueError):
        absolute = 0.0
    if math.isfinite(absolute) and absolute > 0:
        return absolute
    try:
        pct = float(tolerance_pct) if tolerance_pct is not None else 10.0
    except (TypeError, ValueError):
        pct = 10.0
    if not math.isfinite(pct) or pct <= 0:
        pct = 10.0
    # Percent of the reference (B). A flat reference falls back to A.
    ref = b if len(b) and float(np.max(b) - np.min(b)) > 1e-9 else a
    vpp = float(np.max(ref) - np.min(ref)) if len(ref) else 0.0
    return max(1e-9, pct / 100.0 * max(vpp, 1e-9))


def _signed_phase(shift_s, freq):
    if freq is None or not math.isfinite(freq) or freq <= 0:
        return None
    deg = float(shift_s) * float(freq) * 360.0
    return float((deg + 180.0) % 360.0 - 180.0)


def compare_pair(t_a, y_a, t_b, y_b, preset="Aligned Voltage Error", tolerance_v=0.0, tolerance_pct=10.0, source_a="A", source_b="B"):
    """Compare two waveforms for voltage faults and timing faults.

    ``preset`` selects the trace that is plotted. Voltage metrics that name
    the displayed error follow that preset (raw, absolute, or time-aligned).
    ``shift_s`` is always the cross-correlation delay: positive means A is
    late. ``match_pct`` is always the voltage match after that delay is
    removed, so a pure trigger shift still scores as a match.
    """
    if preset not in COMPARE_PRESETS or preset == "Off":
        preset = "Aligned Voltage Error"
    resampled = resample_pair(t_a, y_a, t_b, y_b)
    if resampled is None:
        return None
    t, a, b = resampled
    if min(len(a), len(b)) < 16:
        return None
    dt = float(t[1] - t[0]) if len(t) > 1 else 0.0
    rate = (1.0 / dt) if dt > 0 else 0.0
    a_late, _raw_corr = correlation_shift(a, b)
    a_aligned, b_aligned, trim = _overlap_pair(a, b, a_late)
    if trim > 0:
        t_aligned = t[:len(a_aligned)]
    elif trim < 0:
        t_aligned = t[-trim:-trim + len(a_aligned)]
    else:
        t_aligned = t
    signed_aligned = _suppress_one_sample_edges(a_aligned - b_aligned, a_aligned, b_aligned)
    signed_raw = a - b
    aligned_metrics = _voltage_error(signed_aligned, a_aligned, b_aligned)
    raw_metrics = _voltage_error(signed_raw, a, b)
    align = preset in _ALIGN_PRESETS
    absolute = preset in _ABS_PRESETS
    if align:
        shown_t = t_aligned
        signed = signed_aligned
        shown_metrics = aligned_metrics
    else:
        shown_t = t
        signed = signed_raw
        shown_metrics = raw_metrics
    if preset == "Timing / Edge Error":
        display = None  # the view scales edge_dt_trace onto the voltage grid
    elif absolute:
        display = np.abs(signed)
    else:
        display = signed
    shift_s = float(a_late) * dt
    freq_a = estimate_freq(a, rate)
    freq_b = estimate_freq(b, rate)
    phase = _signed_phase(shift_s, freq_b or freq_a)
    pulse_a, duty_a = pulse_and_duty(a, dt)
    pulse_b, duty_b = pulse_and_duty(b, dt)
    delta_freq = None
    if freq_a is not None and freq_b is not None:
        delta_freq = float(freq_a - freq_b)
    delta_pw = None
    if pulse_a is not None and pulse_b is not None:
        delta_pw = float(pulse_a - pulse_b)
    delta_duty = None
    if duty_a is not None and duty_b is not None:
        delta_duty = float(duty_a - duty_b)

    # Pair edges after the global lag is removed, then put that lag back into
    # dt so skew still shows the constant delay. Matching on the raw times
    # drops every edge once the offset exceeds the edge window, even when
    # nearest-cycle alignment has lined the waveforms up. Jitter is what
    # remains after that global delay is removed.
    edges_a = find_edges(t, a)
    edges_b = find_edges(t, b)
    window = _edge_window(edges_b or edges_a, float(t[-1] - t[0]) if len(t) > 1 else 0.0)
    shifted_a = [(pol, ta - shift_s, idx) for pol, ta, idx in edges_a]
    pairs = match_edges(shifted_a, edges_b, window)
    for item in pairs:
        item["t_a"] = float(item["t_a"] + shift_s)
        item["dt_s"] = float(item["dt_s"] + shift_s)
    residual = [item["dt_s"] - shift_s for item in pairs]
    if pairs:
        max_edge_skew = float(np.max(np.abs([item["dt_s"] for item in pairs])))
        edge_jitter = float(np.max(residual) - np.min(residual))
    else:
        max_edge_skew = None
        edge_jitter = None
    unmatched = (len(edges_a) + len(edges_b)) - 2 * len(pairs)
    edge_trace = _edge_dt_trace(t, pairs)

    tol = resolve_tolerance(a, b, tolerance_v, tolerance_pct)
    if preset == "Timing / Edge Error":
        highlight_src = np.abs(signed_aligned)
        highlight_t = t_aligned
    else:
        highlight_src = np.abs(display) if display is not None else np.abs(signed)
        highlight_t = shown_t
    over = highlight_src > tol
    count, over_time = _excursions(over, dt)
    highlight = np.where(over, highlight_src if preset == "Timing / Edge Error" else display, np.nan)

    direction = "aligned"
    if dt > 0 and abs(shift_s) >= 0.5 * dt:
        direction = "A late" if shift_s > 0 else "A early"
    match = _match_pct(aligned_metrics["rms_v"], b_aligned)
    correlation = _pearson(a_aligned, b_aligned)
    return {
        "preset": preset,
        "source_a": source_a,
        "source_b": source_b,
        "t": shown_t,
        "display": display if display is not None else edge_trace,
        "display_is_time": preset == "Timing / Edge Error",
        "display_is_abs": absolute,
        "highlight": highlight,
        "highlight_t": highlight_t,
        "a": a,
        "b": b,
        "grid_t": t,
        "shift_samples": int(a_late),
        "shift_s": float(shift_s),
        "shift_direction": direction,
        "max_pos_v": shown_metrics["max_pos_v"],
        "max_neg_v": shown_metrics["max_neg_v"],
        "peak_abs_v": shown_metrics["peak_abs_v"],
        "rms_v": shown_metrics["rms_v"],
        "delta_vpp": raw_metrics["delta_vpp"],
        "delta_vmean": raw_metrics["delta_vmean"],
        "aligned_max_pos_v": aligned_metrics["max_pos_v"],
        "aligned_max_neg_v": aligned_metrics["max_neg_v"],
        "aligned_peak_abs_v": aligned_metrics["peak_abs_v"],
        "aligned_rms_v": aligned_metrics["rms_v"],
        "raw_peak_abs_v": raw_metrics["peak_abs_v"],
        "raw_rms_v": raw_metrics["rms_v"],
        "match_pct": match,
        "correlation": float(correlation),
        "phase_deg": phase,
        "freq_a": freq_a,
        "freq_b": freq_b,
        "delta_freq": delta_freq,
        "pulse_a_s": pulse_a,
        "pulse_b_s": pulse_b,
        "delta_pw_s": delta_pw,
        "duty_a": duty_a,
        "duty_b": duty_b,
        "delta_duty": delta_duty,
        "max_edge_skew_s": max_edge_skew,
        "edge_jitter_s": edge_jitter,
        "edge_count": len(pairs),
        "unmatched_edges": int(max(0, unmatched)),
        "edges": pairs,
        "edge_dt_trace": edge_trace,
        "tolerance_v": float(tol),
        "excursion_count": int(count),
        "excursion_time_s": float(over_time),
    }


def format_compare_status(result):
    """One status-bar line for a comparison result."""
    if not result:
        return "Compare: need two waveforms"
    return (
        f"{result['preset']}: peak {format_voltage(result['aligned_peak_abs_v'])} "
        f"RMS {format_voltage(result['aligned_rms_v'])} "
        f"Δt {format_delta_t(result['shift_s'])} ({result['shift_direction']}) "
        f"match {result['match_pct']:.0f}%"
    )


def format_compare_summary(result):
    """HTML time and voltage error panel."""
    if not result:
        return "<p>Need two waveforms. Drop a file, or pick two sources that are on screen.</p>"
    phase = "—" if result.get("phase_deg") is None else f"{result['phase_deg']:+.1f}°"
    dfreq = "—" if result.get("delta_freq") is None else f"{result['delta_freq']:+.2f} Hz"
    dpw = "—" if result.get("delta_pw_s") is None else format_delta_t(result["delta_pw_s"])
    dduty = "—" if result.get("delta_duty") is None else f"{result['delta_duty']:+.2f}%"
    skew = "—" if result.get("max_edge_skew_s") is None else format_delta_t(result["max_edge_skew_s"])
    jitter = "—" if result.get("edge_jitter_s") is None else format_delta_t(result["edge_jitter_s"])
    timing_note = ""
    if result.get("display_is_time"):
        timing_note = (
            "<br><span style='color:#8B949E'>Purple trace is per-edge Δt, scaled to the waveform. "
            "Read the microseconds here, not the volts axis.</span>"
        )
    return (
        "<div style='font-family:monospace;font-size:12px;line-height:1.35;'>"
        f"<b style='color:#E040FB'>{result['preset']}</b>"
        f" &nbsp; {result.get('source_a', 'A')} vs {result.get('source_b', 'B')}<br>"
        f"<span style='color:#FF8A80'>+ΔV {format_voltage(result['max_pos_v'])}</span>"
        f" &nbsp; <span style='color:#82B1FF'>−ΔV {format_voltage(result['max_neg_v'])}</span><br>"
        f"Peak |ΔV| {format_voltage(result['peak_abs_v'])}"
        f" &nbsp; RMS {format_voltage(result['rms_v'])}<br>"
        f"ΔVpp {format_voltage(result['delta_vpp'])}"
        f" &nbsp; ΔVmean {format_voltage(result['delta_vmean'])}<br>"
        f"After align: peak {format_voltage(result['aligned_peak_abs_v'])}"
        f" &nbsp; RMS {format_voltage(result['aligned_rms_v'])}"
        f" &nbsp; match {result['match_pct']:.1f}%"
        f" &nbsp; corr {result['correlation']:.3f}<br>"
        f"<b>Time</b> &nbsp; Δt {format_delta_t(result['shift_s'])} ({result['shift_direction']})"
        f" &nbsp; phase {phase}<br>"
        f"ΔFreq {dfreq} &nbsp; ΔPW {dpw} &nbsp; ΔDuty {dduty}<br>"
        f"Max edge skew {skew} &nbsp; jitter {jitter}<br>"
        f"Edges {result['edge_count']} matched, {result['unmatched_edges']} unmatched<br>"
        f"Band ±{format_voltage(result['tolerance_v'])}"
        f" &nbsp; {result['excursion_count']} excursions"
        f" &nbsp; {format_delta_t(result['excursion_time_s']).lstrip('+')} over"
        f"{timing_note}</div>"
    )


def compare_verdict(result):
    """Badge payload. Match is the aligned voltage score, so a pure delay can pass."""
    if not result:
        return None
    match = float(result["match_pct"])
    return {
        "summary": format_compare_status(result),
        "verdict": "PASS" if match >= 88.0 else "FAIL",
        "duty": match,
        "vpp": float(result["aligned_peak_abs_v"]),
        "vrms": float(result["aligned_rms_v"]),
        "vmin": float(result["aligned_max_neg_v"]),
        "vmax": float(result["aligned_max_pos_v"]),
        "shift_s": float(result["shift_s"]),
        "peak_abs_v": float(result["aligned_peak_abs_v"]),
        "freq": result.get("delta_freq"),
    }
