"""Arrow-key zoom and pan steps, including quick-tap acceleration.

The timing rules live here so tests can drive them without opening the scope.
"""

from __future__ import annotations

from dataclasses import dataclass


DEFAULTS = {
    "quick_tap_ms": 350,
    "zoom_step": 1.25,
    "zoom_fine_step": 1.05,
    "pan_step": 0.10,
    "pan_fine_step": 0.02,
    "accel_factor": 1.5,
    "accel_max": 8.0,
}

SETTING_KEYS = {
    "quick_tap_ms": "nav_quick_tap_ms",
    "zoom_step": "nav_zoom_step",
    "zoom_fine_step": "nav_zoom_fine_step",
    "pan_step": "nav_pan_step",
    "pan_fine_step": "nav_pan_fine_step",
    "accel_factor": "nav_accel_factor",
    "accel_max": "nav_accel_max",
}


def _clamp(value, lo, hi):
    return min(max(value, lo), hi)


def load_nav_settings(settings=None):
    """Read persisted navigation settings, falling back to the defaults."""
    values = dict(DEFAULTS)
    if settings is None:
        return values
    for name, key in SETTING_KEYS.items():
        raw = settings.value(key, DEFAULTS[name])
        try:
            values[name] = float(raw)
        except (TypeError, ValueError):
            values[name] = DEFAULTS[name]
    values["quick_tap_ms"] = int(_clamp(values["quick_tap_ms"], 80, 2000))
    values["zoom_step"] = _clamp(values["zoom_step"], 1.01, 4.0)
    values["zoom_fine_step"] = _clamp(values["zoom_fine_step"], 1.001, values["zoom_step"])
    values["pan_step"] = _clamp(values["pan_step"], 0.005, 0.5)
    values["pan_fine_step"] = _clamp(values["pan_fine_step"], 0.001, values["pan_step"])
    values["accel_factor"] = _clamp(values["accel_factor"], 1.0, 4.0)
    values["accel_max"] = _clamp(values["accel_max"], 1.0, 32.0)
    return values


def save_nav_settings(settings, values):
    for name, key in SETTING_KEYS.items():
        settings.setValue(key, values[name])
    settings.sync()


@dataclass
class TapAccelerator:
    """Turn separated taps into one step, and quick repeats into faster steps."""

    quick_tap_ms: int = DEFAULTS["quick_tap_ms"]
    accel_factor: float = DEFAULTS["accel_factor"]
    accel_max: float = DEFAULTS["accel_max"]
    last_action: str = ""
    last_time_ms: float = -1.0
    streak: int = 0

    def multiplier(self, action, now_ms):
        now_ms = float(now_ms)
        window = max(int(self.quick_tap_ms), 1)
        same = action == self.last_action and self.last_time_ms >= 0
        quick = same and (now_ms - self.last_time_ms) <= window
        if quick:
            self.streak += 1
        else:
            self.streak = 1
        self.last_action = action
        self.last_time_ms = now_ms
        if self.streak <= 1:
            return 1.0
        # First tap is 1x. A quick second tap starts accelerating, and each
        # further quick tap multiplies again, up to the configured cap.
        grown = float(self.accel_factor) ** (self.streak - 1)
        return min(grown, float(self.accel_max))


def zoom_multiplier(zoom_in, step, accel):
    """Return the span factor for TimeViewport.zoom_at. Below 1 zooms in."""
    step = max(float(step), 1.0001)
    accel = max(float(accel), 1.0)
    factor = step ** accel
    return (1.0 / factor) if zoom_in else factor
