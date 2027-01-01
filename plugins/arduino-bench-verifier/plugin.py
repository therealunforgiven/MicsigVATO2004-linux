"""Verify a capture against the Arduino Nano bench signals."""

from __future__ import annotations

import numpy as np

PROFILES = {
    "d6_square": {
        "name": "D6 1 kHz 5 V square",
        "freq_hz": 1000.0,
        "duty": 0.50,
        "vpp": 5.0,
        "pattern": "square",
    },
    "d4_58x": {
        "name": "D4 GM 58X crank ~966.67 Hz",
        "freq_hz": 966.67,
        "duty": None,
        "vpp": 5.0,
        "pattern": "58x",
    },
}

DEFAULT_TOL = {
    "freq_pct": 3.0,
    "duty": 0.08,
    "vpp_pct": 12.0,
}


def _channel(capture, name=None):
    channels = list(capture.get("channels") or [])
    if not channels:
        return None
    if name:
        for item in channels:
            if item.get("name") == name:
                return item
    return channels[0]


def measure_square(samples, sample_rate):
    y = np.asarray(samples, dtype=np.float64).reshape(-1)
    if len(y) < 8 or sample_rate <= 0:
        return None
    lo = float(np.percentile(y, 5))
    hi = float(np.percentile(y, 95))
    vpp = hi - lo
    mid = 0.5 * (hi + lo)
    high = y >= mid
    edges = np.flatnonzero(high[1:] & ~high[:-1])
    if len(edges) < 2:
        return {"vpp": vpp, "freq_hz": None, "duty": None, "rising": 0}
    periods = np.diff(edges) / float(sample_rate)
    freq = 1.0 / float(np.median(periods)) if len(periods) else None
    duty = float(np.mean(high))
    return {"vpp": vpp, "freq_hz": freq, "duty": duty, "rising": int(len(edges))}


def measure_58x(samples, sample_rate):
    base = measure_square(samples, sample_rate)
    if base is None:
        return None
    y = np.asarray(samples, dtype=np.float64).reshape(-1)
    lo = float(np.percentile(y, 5))
    hi = float(np.percentile(y, 95))
    mid = 0.5 * (hi + lo)
    high = y >= mid
    rising = np.flatnonzero(high[1:] & ~high[:-1])
    gaps = 0
    if len(rising) >= 4:
        dt = np.diff(rising) / float(sample_rate)
        med = float(np.median(dt))
        gaps = int(np.sum(dt > 1.6 * med))
    base["gaps"] = gaps
    base["pattern_ok"] = gaps >= 1
    return base


def _pct_err(actual, expected):
    if actual is None or expected in (None, 0):
        return None
    return abs(float(actual) - float(expected)) / abs(float(expected)) * 100.0


class Plugin:
    def __init__(self, manifest):
        self.manifest = manifest or {}

    def process(self, capture, options=None):
        options = options or {}
        profile_id = str(options.get("profile") or "d6_square")
        profile = PROFILES.get(profile_id) or PROFILES["d6_square"]
        channel = _channel(capture, options.get("channel"))
        if channel is None:
            return {
                "verdict": "unknown",
                "messages": ["No channel samples in this capture."],
                "measurements": [],
                "annotations": [],
            }
        rate = float(capture.get("sample_rate_hz") or 0.0)
        samples = channel.get("samples")
        measured = measure_58x(samples, rate) if profile["pattern"] == "58x" else measure_square(samples, rate)
        if measured is None:
            return {
                "verdict": "fail",
                "messages": ["Capture is too short to measure."],
                "measurements": [],
                "annotations": [],
            }
        tol = dict(DEFAULT_TOL)
        tol.update(options.get("tolerances") or {})
        checks = []
        freq_err = _pct_err(measured.get("freq_hz"), profile["freq_hz"])
        checks.append(("frequency", freq_err is not None and freq_err <= tol["freq_pct"], freq_err))
        vpp_err = _pct_err(measured.get("vpp"), profile["vpp"])
        checks.append(("vpp", vpp_err is not None and vpp_err <= tol["vpp_pct"], vpp_err))
        if profile["duty"] is not None:
            duty_err = abs(float(measured.get("duty") or 0.0) - float(profile["duty"]))
            checks.append(("duty", duty_err <= tol["duty"], duty_err))
        if profile["pattern"] == "58x":
            checks.append(("58x gap", bool(measured.get("pattern_ok")), measured.get("gaps")))
        passed = all(item[1] for item in checks)
        messages = []
        vpp = float(measured.get("vpp") or 0.0)
        if vpp > 0 and profile["vpp"] > 0:
            ratio = profile["vpp"] / vpp
            if 8.0 <= ratio <= 12.0:
                messages.append("Vpp is about 10 times too small. Check x1 vs x10 probe setting.")
            elif 0.08 <= ratio <= 0.125:
                messages.append("Vpp is about 10 times too large. Check x1 vs x10 probe setting.")
        if not passed:
            failed = [name for name, ok, _err in checks if not ok]
            messages.append("Out of tolerance: " + ", ".join(failed))
        else:
            messages.append(f"{profile['name']} matches within tolerance.")
        measurements = [
            {"name": "Frequency", "value": measured.get("freq_hz"), "unit": "Hz", "channel": channel.get("name")},
            {"name": "Duty", "value": None if measured.get("duty") is None else measured["duty"] * 100.0, "unit": "%", "channel": channel.get("name")},
            {"name": "Vpp", "value": measured.get("vpp"), "unit": "V", "channel": channel.get("name")},
        ]
        return {
            "verdict": "pass" if passed else "fail",
            "reason": messages[-1],
            "messages": messages,
            "measurements": measurements,
            "annotations": [],
            "profile": profile_id,
            "checks": [{"name": name, "ok": ok, "error": err} for name, ok, err in checks],
            "expected": profile,
        }
