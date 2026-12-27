"""Per-channel display offsets and side-axis unit mapping.

Vertical dragging shifts only the viewport transform. Raw ``(t, V)`` /
``(t, A)`` samples stay untouched, so measurements and math keep the
calibrated values.
"""

from __future__ import annotations

from reference_math import format_voltage, format_voltage_ticks

PROBE_UNITS = {
    "x1 (1:1)": "V",
    "x10 (10:1)": "V",
    "20A Clamp (100mV/A)": "A",
    "60A Clamp (10mV/A)": "A",
    "600A Clamp (1mV/A)": "A",
    "Pressure (100 PSI/V)": "PSI",
}


def unit_for_probe(probe_label):
    return PROBE_UNITS.get(str(probe_label or ""), "V")


def format_axis_value(value, unit="V", spacing=None):
    """Format one side-axis reading in V, A, PSI, or W."""
    unit = str(unit or "V")
    value = float(value)
    if unit in ("V", "mV"):
        text = format_voltage(value, spacing)
        if unit == "mV" and text.endswith(" V"):
            return text
        return text
    step = abs(float(spacing)) if spacing else None
    if step is not None and step >= 10:
        shown = f"{value:.0f}"
    elif step is not None and step >= 1:
        shown = f"{value:.1f}"
    elif abs(value) >= 100:
        shown = f"{value:.0f}"
    elif abs(value) >= 10:
        shown = f"{value:.1f}"
    else:
        shown = f"{value:.2f}"
    return f"{shown} {unit}"


def format_axis_ticks(display_values, offset, unit="V", spacing=None):
    """Map display-grid ticks back to true channel units after a vertical offset."""
    unit = str(unit or "V")
    true_values = [float(v) - float(offset) for v in display_values]
    if unit in ("V", "mV"):
        millivolts = unit == "mV" or (
            spacing is not None and 0.0 < abs(float(spacing)) < 0.01
            and max(abs(v) for v in true_values) < 1.0
        )
        return format_voltage_ticks(true_values, spacing or 0.0, millivolts=millivolts)
    return [format_axis_value(v, unit, spacing).rsplit(" ", 1)[0] for v in true_values]


def display_from_true(true_y, offset):
    """Viewport Y for a calibrated sample. Does not modify ``true_y``."""
    return true_y + float(offset)


def true_from_display(display_y, offset):
    return float(display_y) - float(offset)


def apply_display_offset(y, offset):
    """Return a shifted copy for drawing. ``y`` is left unchanged."""
    import numpy as np

    arr = np.array(y, dtype=np.float64, copy=True).reshape(-1)
    if offset:
        arr = arr + float(offset)
    return arr


class ChannelLayout:
    """Display-only vertical offsets keyed by channel name."""

    def __init__(self):
        self.offsets = {}
        self.units = {}
        self.active = "CH1"

    def offset(self, name):
        return float(self.offsets.get(str(name), 0.0))

    def set_offset(self, name, value):
        self.offsets[str(name)] = float(value)
        return self.offset(name)

    def add_offset(self, name, delta):
        return self.set_offset(name, self.offset(name) + float(delta))

    def reset(self, name=None):
        if name is None:
            self.offsets = {}
        else:
            self.offsets.pop(str(name), None)

    def set_unit(self, name, unit):
        self.units[str(name)] = str(unit or "V")

    def unit(self, name):
        return self.units.get(str(name), "V")

    def set_active(self, name):
        if name:
            self.active = str(name)
        return self.active

    def snapshot(self):
        return dict(self.offsets)
