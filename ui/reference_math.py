"""Probe scaling, reference-file loading, and auto-verify math.

Backends emit volts at the BNC. Display units are ``sample * probe_factor``
(1.0 for a 1X probe, 10.0 for a 10X probe, A/V or PSI/V for clamps and
transducers). Reference ``.npz`` files store those display units.
"""

from __future__ import annotations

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
DISPLAY_VDIV_STEPS = (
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
