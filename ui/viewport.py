"""Shared time viewport for live channels, references, and math traces.

Zoom and pan change the visible time window only. Sample values stay in
their calibrated units; the viewport never stretches time or normalizes
voltage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass


MIN_SPAN_FRACTION = 1.0 / 500.0
MIN_SPAN_S = 1e-12
# Measurements need a handful of samples. Max zoom must not shrink the
# window below this, even when the timebase is short and the rate is low.
MIN_ZOOM_SAMPLES = 32


@dataclass
class TimeViewport:
    """Visible time window inside a full capture/display span."""

    full_t0: float = 0.0
    full_t1: float = 1.0
    t0: float = 0.0
    t1: float = 1.0

    def __post_init__(self):
        self.full_t0 = float(self.full_t0)
        self.full_t1 = float(self.full_t1)
        if self.full_t1 <= self.full_t0:
            self.full_t1 = self.full_t0 + 1e-9
        self.t0 = float(self.t0)
        self.t1 = float(self.t1)
        self._clamp()

    @classmethod
    def full(cls, t0, t1):
        t0 = float(t0)
        t1 = float(t1)
        if t1 <= t0:
            t1 = t0 + 1e-9
        return cls(full_t0=t0, full_t1=t1, t0=t0, t1=t1)

    @property
    def full_span(self):
        return max(self.full_t1 - self.full_t0, MIN_SPAN_S)

    @property
    def span(self):
        return max(self.t1 - self.t0, MIN_SPAN_S)

    @property
    def min_span(self):
        return max(self.full_span * MIN_SPAN_FRACTION, MIN_SPAN_S)

    def is_zoomed(self, tol=1e-12):
        return (self.t0 > self.full_t0 + tol) or (self.t1 < self.full_t1 - tol)

    def zoom_factor(self):
        """1.0 when the full capture is visible; larger when zoomed in."""
        return self.full_span / self.span

    def max_zoom_factor(self):
        return self.full_span / self.min_span

    def set_zoom_factor(self, factor, center=None):
        """Set magnification. ``1.0`` restores the full span. Keeps the window center."""
        factor = float(factor)
        max_factor = self.max_zoom_factor()
        factor = min(max(factor, 1.0), max_factor)
        if center is None:
            center = 0.5 * (self.t0 + self.t1)
        center = min(max(float(center), self.full_t0), self.full_t1)
        new_span = self.full_span / factor
        self.t0 = center - 0.5 * new_span
        self.t1 = center + 0.5 * new_span
        self._clamp()
        return self

    def fractions(self):
        span = self.full_span
        return (
            (self.t0 - self.full_t0) / span,
            (self.t1 - self.full_t0) / span,
        )

    def reset(self):
        self.t0 = self.full_t0
        self.t1 = self.full_t1
        return self

    def set_full(self, t0, t1, keep_fractions=True):
        """Adopt a new full span. Keep the relative window when zoomed."""
        frac0, frac1 = self.fractions() if keep_fractions and self.is_zoomed() else (0.0, 1.0)
        self.full_t0 = float(t0)
        self.full_t1 = float(t1)
        if self.full_t1 <= self.full_t0:
            self.full_t1 = self.full_t0 + 1e-9
        span = self.full_span
        self.t0 = self.full_t0 + frac0 * span
        self.t1 = self.full_t0 + frac1 * span
        self._clamp()
        return self

    def set_window(self, t0, t1):
        self.t0 = float(t0)
        self.t1 = float(t1)
        self._clamp()
        return self

    def zoom_at(self, center, factor):
        """Zoom around ``center``. ``factor`` < 1 zooms in; > 1 zooms out."""
        factor = float(factor)
        if factor <= 0:
            return self
        center = min(max(float(center), self.full_t0), self.full_t1)
        new_span = min(self.full_span, max(self.min_span, self.span * factor))
        left = center - (center - self.t0) * (new_span / self.span)
        self.t0 = left
        self.t1 = left + new_span
        self._clamp()
        return self

    def pan(self, delta):
        delta = float(delta)
        self.t0 += delta
        self.t1 += delta
        self._clamp()
        return self

    def pan_to_fraction(self, start_frac):
        """Move the window so it starts at ``start_frac`` of the full span."""
        width = self.span
        start_frac = min(max(float(start_frac), 0.0), 1.0)
        self.t0 = self.full_t0 + start_frac * self.full_span
        self.t1 = self.t0 + width
        self._clamp()
        return self

    def box(self, t0, t1):
        lo, hi = (float(t0), float(t1)) if float(t0) <= float(t1) else (float(t1), float(t0))
        if hi - lo < self.min_span:
            mid = 0.5 * (lo + hi)
            lo, hi = mid - 0.5 * self.min_span, mid + 0.5 * self.min_span
        self.t0, self.t1 = lo, hi
        self._clamp()
        return self

    def _clamp(self):
        if self.t1 < self.t0:
            self.t0, self.t1 = self.t1, self.t0
        span = self.t1 - self.t0
        if span < self.min_span:
            mid = 0.5 * (self.t0 + self.t1)
            self.t0 = mid - 0.5 * self.min_span
            self.t1 = mid + 0.5 * self.min_span
            span = self.min_span
        if span >= self.full_span - 1e-18:
            self.t0 = self.full_t0
            self.t1 = self.full_t1
            return
        if self.t0 < self.full_t0:
            self.t0 = self.full_t0
            self.t1 = self.t0 + span
        if self.t1 > self.full_t1:
            self.t1 = self.full_t1
            self.t0 = self.t1 - span
        self.t0 = max(self.full_t0, self.t0)
        self.t1 = min(self.full_t1, max(self.t1, self.t0 + self.min_span))


def zoom_factor_to_slider(factor, max_factor, steps=1000):
    """Map magnification onto a slider. Left/0 is 1.0x; right/steps is max zoom."""
    steps = int(steps)
    max_factor = max(float(max_factor), 1.0 + 1e-12)
    factor = min(max(float(factor), 1.0), max_factor)
    if factor <= 1.0 + 1e-12:
        return 0
    return int(round(steps * math.log(factor) / math.log(max_factor)))


def slider_to_zoom_factor(value, max_factor, steps=1000):
    """Inverse of ``zoom_factor_to_slider``. Left is 1.0x, right is max zoom."""
    steps = max(int(steps), 1)
    max_factor = max(float(max_factor), 1.0 + 1e-12)
    t = min(max(float(value) / steps, 0.0), 1.0)
    if t <= 0.0:
        return 1.0
    return max_factor ** t
