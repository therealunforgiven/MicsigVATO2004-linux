"""Synthetic battery, crank, and charge waveforms for tests. Not a vehicle capture."""

from __future__ import annotations

import numpy as np


def _time(rate, duration):
    n = max(int(round(rate * duration)), 8)
    return np.arange(n, dtype=np.float64) / float(rate)


def rest_phase(voltage=12.65, rate=2000.0, duration=0.4, noise=0.005, rng=None):
    t = _time(rate, duration)
    v = np.full_like(t, float(voltage))
    i = np.zeros_like(t)
    if noise and rng is not None:
        v = v + rng.normal(0.0, noise, len(t))
    return {"t": t, "v": v, "i": i, "rate": float(rate)}


def crank_phase(
    rest_v=12.65,
    crank_v=10.3,
    peak_a=220.0,
    crank_a=140.0,
    resistance=0.008,
    rate=5000.0,
    duration=1.6,
    cylinders=4,
    rpm=220.0,
    weak_cylinder=None,
    rng=None,
):
    """Crank capture: inrush, then compression ripple on the current."""
    t = _time(rate, duration)
    v = np.full_like(t, float(rest_v))
    i = np.zeros_like(t)
    start = int(0.15 * rate)
    # Inrush over a few milliseconds, then settle to cranking current.
    for k, idx in enumerate(range(start, min(len(t), start + int(0.04 * rate)))):
        frac = (k + 1) / max(int(0.04 * rate), 1)
        i[idx] = peak_a * min(frac * 1.4, 1.0)
        v[idx] = rest_v - i[idx] * resistance
    run = slice(start + int(0.04 * rate), len(t))
    tt = t[run] - t[start]
    hump_hz = (rpm / 60.0) * (cylinders / 2.0)
    ripple = 18.0 * np.sin(2.0 * np.pi * hump_hz * tt)
    if weak_cylinder is not None and cylinders:
        # Drop every Nth hump to mimic one weak cylinder.
        phase = np.mod(hump_hz * tt, 1.0)
        ripple = np.where(phase < (1.0 / cylinders), ripple * 0.45, ripple)
    i[run] = crank_a + ripple
    # Loaded voltage follows the requested cranking voltage, with a small ripple.
    v[run] = crank_v + 0.12 * np.sin(2.0 * np.pi * hump_hz * tt)
    if rng is not None:
        v = v + rng.normal(0.0, 0.01, len(t))
        i = i + rng.normal(0.0, 0.4, len(t))
    return {"t": t, "v": v, "i": i, "rate": float(rate)}


def charge_phase(voltage=14.2, current=28.0, ripple_v=0.04, rate=5000.0, duration=0.6, rng=None):
    t = _time(rate, duration)
    v = np.full_like(t, float(voltage)) + 0.5 * float(ripple_v) * np.sin(2.0 * np.pi * 120.0 * t)
    i = np.full_like(t, float(current))
    if rng is not None:
        v = v + rng.normal(0.0, 0.005, len(t))
    return {"t": t, "v": v, "i": i, "rate": float(rate)}


def key_on_phase(voltage=12.55, current=8.0, rate=2000.0, duration=0.5):
    """Ignition on, engine off. Pulls surface charge and shows key-on draw."""
    t = _time(rate, duration)
    v = np.full_like(t, float(voltage))
    i = np.full_like(t, float(current))
    return {"t": t, "v": v, "i": i, "rate": float(rate)}


def scenario(name):
    """Named synthetic tests used by the unit tests and screenshots."""
    rest = rest_phase(12.65)
    key_on = key_on_phase(12.55, 8.0)
    crank = crank_phase()
    charge = charge_phase()
    if name == "healthy":
        pass
    elif name == "weak":
        crank = crank_phase(rest_v=12.55, crank_v=8.7, peak_a=160.0, crank_a=110.0, resistance=0.024)
        rest = rest_phase(12.55)
        key_on = key_on_phase(12.45, 8.0)
    elif name == "discharged":
        rest = rest_phase(12.05)
        key_on = key_on_phase(11.95, 7.0)
        crank = crank_phase(rest_v=12.05, crank_v=9.4, peak_a=150.0, crank_a=100.0, resistance=0.016)
        charge = charge_phase(voltage=13.9, current=40.0)
    elif name == "bad_starter":
        crank = crank_phase(rest_v=12.6, crank_v=9.8, peak_a=480.0, crank_a=360.0, resistance=0.007)
    elif name == "bad_diode":
        charge = charge_phase(voltage=14.1, current=22.0, ripple_v=0.60)
    elif name == "undercharge":
        charge = charge_phase(voltage=12.9, current=4.0, ripple_v=0.03)
    else:
        raise KeyError(name)
    return {"rest": rest, "key_on": key_on, "crank": crank, "charge": charge}
