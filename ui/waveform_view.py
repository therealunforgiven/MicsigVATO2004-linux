"""PyQtGraph waveform view: probes, math, rulers, reference overlay, and decoders."""

from __future__ import annotations

import math
import os

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, pyqtSignal

from can_decoder import decode_can_trace
from capture_buffer import (
    default_confidence,
    freeze_trace_map,
    index_window_for_times,
    slice_by_time,
)
from channel_layout import (
    ChannelLayout,
    apply_display_offset,
    format_axis_ticks,
    true_from_display,
    unit_for_probe,
)
from math_channels import MathChannelSpec, evaluate_math, sources_from_windows, spec_from_legacy_mode
from reference_math import (
    apply_probe,
    choose_display_vdiv,
    compare_pair,
    compare_verdict,
    compare_waveforms,
    format_compare_status,
    format_voltage,
    format_voltage_ticks,
    load_reference_arrays,
    voltage_axis_unit,
)
from serial_decoders import decode_lin_trace, decode_uart_trace
from viewport import MIN_ZOOM_SAMPLES, TimeViewport

CH_COLORS = {
    "CH1": "#FFD600",
    "CH2": "#00E5FF",
    "CH3": "#FF4081",
    "CH4": "#69F0AE",
    "CH5": "#FF9100",
    "CH6": "#B388FF",
    "CH7": "#18FFFF",
    "CH8": "#F4FF81",
    "MATH": "#E040FB",
    "REF": "#8B949E",
    "REFA": "#FFAB40",
    "REFB": "#82B1FF",
    "ERR": "#FF5252",
}

_CHANNEL_NAMES = ("CH1", "CH2", "CH3", "CH4", "CH5", "CH6", "CH7", "CH8")

# Live traces stay inside the previous 4000-point draw budget. Peak detect
# emits a min/max pair per bin, so the bin count is half that budget.
DISPLAY_POINT_LIMIT = 4000
CHANNEL_PEN_WIDTH = 1.35
HIRES_BOXCAR = 5


def _trace_pen(color, width, style=None):
    """Cosmetic pixel pen. Flat caps keep a dense trace sharp without the
    round-cap joins that made a few thousand points take hundreds of ms."""
    kwargs = {"color": color, "width": float(width), "cosmetic": True}
    if style is not None:
        kwargs["style"] = style
    pen = pg.mkPen(**kwargs)
    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def _even_bin_bounds(n, bins):
    """Split ``n`` samples across ``bins`` contiguous windows.

    Window widths differ by at most one sample, so a leftover tail is never
    collapsed into a single min/max pair.
    """
    n = int(n)
    bins = int(max(1, bins))
    starts = (np.arange(bins, dtype=np.int64) * n) // bins
    ends = ((np.arange(bins, dtype=np.int64) + 1) * n) // bins
    return starts, ends


def _binned_minmax_indices(y, bins):
    """Min/max sample index of every even-width bin covering ``y``."""
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = int(len(y))
    bins = int(max(1, bins))
    starts, ends = _even_bin_bounds(n, bins)
    widths = ends - starts
    max_w = int(np.max(widths)) if len(widths) else 0
    if max_w <= 0:
        empty = np.zeros(0, dtype=np.int64)
        return empty, empty
    cols = np.arange(max_w, dtype=np.int64)
    idx_mat = starts[:, None] + cols[None, :]
    valid = idx_mat < ends[:, None]
    safe = np.minimum(idx_mat, n - 1)
    yb = y[safe]
    finite = valid & np.isfinite(yb)
    imin = np.argmin(np.where(finite, yb, np.inf), axis=1)
    imax = np.argmax(np.where(finite, yb, -np.inf), axis=1)
    first = starts + np.minimum(imin, imax)
    second = starts + np.maximum(imin, imax)
    return first, second


def _peak_indices(y, bins):
    """Return sample indices that keep every bin's min and max.

    A one-sample spike is the min or the max of its bin, so it stays on
    screen. Indices stay in time order and the draw budget is ``2 * bins``.
    Every sample belongs to a bin, including when ``len(y)`` is not divisible
    by ``bins``.
    """
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = int(len(y))
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    bins = int(max(1, bins))
    if n <= bins * 2:
        return np.arange(n, dtype=np.int64)
    step = n // bins
    if step < 2:
        return np.arange(n, dtype=np.int64)
    if n % bins == 0:
        yb = y.reshape(bins, step)
        finite = np.isfinite(yb)
        imin = np.argmin(np.where(finite, yb, np.inf), axis=1)
        imax = np.argmax(np.where(finite, yb, -np.inf), axis=1)
        base = np.arange(bins, dtype=np.int64) * step
        first = base + np.minimum(imin, imax)
        second = base + np.maximum(imin, imax)
    else:
        first, second = _binned_minmax_indices(y, bins)
    paired = np.empty(bins * 2, dtype=np.int64)
    paired[0::2] = first
    paired[1::2] = second
    keep = np.ones(bins * 2, dtype=bool)
    keep[1::2] = first != second
    idx = paired[keep]
    if idx[-1] != n - 1:
        idx = np.concatenate((idx, np.array([n - 1], dtype=np.int64)))
    if idx[0] != 0:
        idx = np.concatenate((np.array([0], dtype=np.int64), idx))
    return idx


def _rank_pair(y, low_q, high_q):
    """Low/high ranks without a full sort. Same order statistics as percentile."""
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = int(len(y))
    if n == 0:
        return 0.0, 0.0
    i_lo = int(round(float(low_q) * (n - 1)))
    i_hi = int(round(float(high_q) * (n - 1)))
    i_lo = min(max(i_lo, 0), n - 1)
    i_hi = min(max(i_hi, 0), n - 1)
    part = np.partition(y, (i_lo, i_hi))
    return float(part[i_lo]), float(part[i_hi])


def _downsample(t, y, limit=DISPLAY_POINT_LIMIT):
    """Thin a trace for display without dropping a narrow spike or excursion."""
    t = np.asarray(t, dtype=np.float64).reshape(-1)
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = min(len(t), len(y))
    t, y = t[:n], y[:n]
    if n <= limit or n == 0:
        return t, y
    idx = _peak_indices(y, bins=max(2, int(limit) // 2))
    return t[idx], y[idx]


def hires_boxcar(y, width=HIRES_BOXCAR):
    """Display-only moving average. Callers must keep measurements on ``y``."""
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    width = int(width)
    if width < 3 or len(y) < width:
        return y
    if width % 2 == 0:
        width += 1
    kernel = np.ones(width, dtype=np.float64) / float(width)
    return np.convolve(y, kernel, mode="same")


def hires_bin_average(y, bins):
    """One display sample per bin. Output length stays at ``bins``, not ``len(y)``.

    A live VTO frame can be hundreds of thousands of samples. Averaging inside
    each screen bin is vectorized and never hands that raw buffer to Qt.
    """
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = int(len(y))
    bins = int(max(1, bins))
    if n == 0:
        return np.zeros(0, dtype=np.int64), y
    if n <= bins:
        return np.arange(n, dtype=np.int64), y
    step = n // bins
    if step < 2:
        return np.arange(n, dtype=np.int64), y
    if n % bins == 0:
        block = y.reshape(bins, step)
        finite = np.isfinite(block)
        counts = finite.sum(axis=1)
        sums = np.where(finite, block, 0.0).sum(axis=1)
        means = np.divide(sums, counts, out=np.full(bins, np.nan), where=counts > 0)
        idx = np.arange(bins, dtype=np.int64) * step + (step // 2)
        return idx, means
    starts, ends = _even_bin_bounds(n, bins)
    widths = ends - starts
    if np.isfinite(y).all():
        sums = np.add.reduceat(y, starts)
        counts = widths
        means = sums / np.maximum(counts, 1)
    else:
        finite = np.isfinite(y)
        sums = np.add.reduceat(np.where(finite, y, 0.0), starts)
        counts = np.add.reduceat(finite.astype(np.int64), starts)
        means = np.divide(sums, counts, out=np.full(bins, np.nan), where=counts > 0)
    idx = starts + (widths // 2)
    idx = np.minimum(idx, np.maximum(ends - 1, starts))
    return idx, means


def _axis_unit_title(unit):
    """Axis title for a shared scale. Do not name one channel."""
    unit = str(unit or "V")
    if unit in ("V", "mV"):
        return "Millivolts" if unit == "mV" else "Volts"
    if unit == "A":
        return "Amps"
    return unit


def _subsample_for_verify(y, limit=DISPLAY_POINT_LIMIT):
    """Keep the previous every-Nth thinning used by auto-verify and Save Ref."""
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    step = max(1, len(y) // int(limit))
    return y[::step], step


class LevelAxis(pg.AxisItem):
    """Y axis that labels a millivolt grid in mV instead of rounding it to 0.00 V."""

    def __init__(self, orientation="left", **kwargs):
        super().__init__(orientation=orientation, **kwargs)
        self.display_unit = "V/A"
        self.offset = 0.0
        self.unit = "V"
        self.channel = "CH1"

    def tickStrings(self, values, scale, spacing):
        # Offset traces are drawn in display coordinates. Label the active
        # channel's true level so the left axis matches the right-hand scale.
        if self.display_unit == "mV":
            true_values = [float(v) - float(self.offset) for v in values]
            return format_voltage_ticks(true_values, spacing, millivolts=True)
        if self.offset or self.channel:
            return format_axis_ticks(values, self.offset, self.unit, spacing)
        step = abs(float(spacing)) if spacing else 0.0
        # Millivolt windows are scaled in tickStrings. A finer-than-10 mV step
        # on a volt-scale offset (5 mV/div around 12 V) still needs the extra
        # decimals; two places would hide that step.
        if self.display_unit == "mV" or 0.0 < step < 0.01:
            return format_voltage_ticks(values, spacing, millivolts=self.display_unit == "mV")
        return super().tickStrings(values, scale, spacing)


class ChannelSideAxis(pg.AxisItem):
    """Right-hand axis that labels true V/A for the active channel."""

    def __init__(self, orientation="right", **kwargs):
        super().__init__(orientation=orientation, **kwargs)
        self.offset = 0.0
        self.unit = "V"
        self.channel = "CH1"
        self.channel_color = "#FFD600"

    def tickStrings(self, values, scale, spacing):
        return format_axis_ticks(values, self.offset, self.unit, spacing)

    def refresh_style(self):
        pen = pg.mkPen(self.channel_color, width=1.2)
        self.setPen(pen)
        self.setTextPen(pen)
        unit = self.unit or "V"
        # Every enabled channel is drawn on this scale. Naming one channel
        # made the axis look as if it belonged only to that channel.
        self.setLabel(_axis_unit_title(unit), units=unit, color=self.channel_color)


class ChannelZeroHandle(pg.TargetItem):
    """Color-coded zero handle parked on the left gutter.

    The handle stays off the plot body so it cannot steal trigger-line drags.
    Vertical drag still moves the channel offset. Sideways travel is reported
    so a dual-monitor window switch can arm after the pointer leaves the edge.
    """

    def __init__(self, name, color):
        super().__init__(
            pos=(0.0, 0.0),
            size=12,
            symbol="t1",
            pen=pg.mkPen(color, width=1.4),
            brush=pg.mkBrush(color),
            movable=True,
            label=name,
            labelOpts={"color": color, "offset": (8, 0)},
        )
        self.channel_name = name
        self.setZValue(12)
        self._drag_hook = None

    def set_drag_hook(self, hook):
        self._drag_hook = hook

    def mouseDragEvent(self, ev):
        if ev.isStart() and self._drag_hook is not None:
            self._drag_hook("start", self.channel_name)
        super().mouseDragEvent(ev)
        if self._drag_hook is None:
            return
        if ev.isFinish():
            self._drag_hook("finish", self.channel_name)
        elif self.moving:
            self._drag_hook("move", self.channel_name)


class WaveformView(pg.PlotWidget):
    trigger_dragged = pyqtSignal(float)
    rulers_moved = pyqtSignal(float, float, float)
    viewport_changed = pyqtSignal()
    layout_changed = pyqtSignal()
    channel_activated = pyqtSignal(str)
    handle_drag = pyqtSignal(str, str)

    def __init__(self, parent=None):
        self.side_axis = ChannelSideAxis("right")
        super().__init__(parent=parent, axisItems={"left": LevelAxis("left"), "right": self.side_axis})
        self.setBackground("#121417")
        self.showGrid(x=True, y=True, alpha=0.25)
        self.setLabel("bottom", "Time", units="s")
        self.setLabel("left", "Volts", units="V")
        self.showAxis("right", True)
        # Top tick labels are centered on the axis end, so half the text sits
        # above the plot. Keep enough top margin that 1.0 is fully visible on
        # both the left and right Y-axes.
        self.getPlotItem().layout.setContentsMargins(6, 18, 8, 4)
        for axis_name in ("left", "bottom", "right"):
            axis = self.getAxis(axis_name)
            if axis is not None:
                axis.setStyle(maxTickLevel=1)
        self._y_spacing = None
        self.setMenuEnabled(False)
        self.time_viewport = TimeViewport.full(0.0, 0.01)
        self.layout = ChannelLayout()
        self._box_zoom = False
        self._box_origin = None
        self._offset_drag = None
        self._pan_drag = None
        self._math_spec = None
        self._math_result = None
        self._probe_labels = []
        self._channel_units = {}
        self._channel_confidence = {}
        self._raw_traces = {}
        self._raw_windows = {}
        self._channel_times = {}
        self._zero_markers = {}
        view = self.getViewBox()
        view.setMouseEnabled(x=False, y=False)
        view.enableAutoRange(x=False, y=False)

        self.curves = {}
        self._hires_display = False
        for name, color in CH_COLORS.items():
            if name in ("REF", "REFA", "REFB"):
                pen = _trace_pen(color, 1.45, Qt.PenStyle.DashLine)
            elif name == "ERR":
                pen = _trace_pen(color, 2.0)
            elif name == "MATH":
                pen = _trace_pen(color, 1.8)
            else:
                pen = _trace_pen(color, CHANNEL_PEN_WIDTH)
            kwargs = {"connect": "finite"} if name == "ERR" else {}
            # A live frame is already peak-detected to a screen budget.
            # Antialiasing that stroke on the GUI thread is what turned a
            # reset-zoom or offset repaint into a multi-hundred-millisecond stall.
            self.curves[name] = self.plot(
                [], [], pen=pen, name=name, antialias=False, **kwargs
            )
            self.curves[name].setClipToView(True)
            self.curves[name].setZValue({"REFA": 3, "REFB": 3, "REF": 3, "MATH": 5, "ERR": 6}.get(name, 1))

        self._last_ch1 = (None, None)
        self._ref_data = None
        self._ref_meta = None
        self._refs = {}
        self._ref_drawn = {"A": False, "B": False}
        self._ref_visible = {"A": True, "B": True}
        self._source_bank = {}
        self._compare_result = None
        self._compare_error = ""
        self._compare_export = None
        tol_pen = pg.mkPen("#FF5252", width=1.0, style=Qt.PenStyle.DotLine)
        self.tol_pos = pg.InfiniteLine(pos=0.5, angle=0, movable=False, pen=tol_pen)
        self.tol_neg = pg.InfiniteLine(pos=-0.5, angle=0, movable=False, pen=tol_pen)
        self.tol_pos.setZValue(4)
        self.tol_neg.setZValue(4)
        self.tol_pos.setVisible(False)
        self.tol_neg.setVisible(False)
        self.addItem(self.tol_pos)
        self.addItem(self.tol_neg)
        self.can_labels = []
        self.enabled_metrics = ["Mean", "High", "Low", "PK-PK", "RMS", "+Duty", "Freq.", "Period"]
        self._export = {}

        self.hud_text = pg.TextItem(anchor=(0, 0), fill=(13, 17, 23, 215), border=pg.mkPen("#30363D", width=1))
        self.hud_text.setZValue(20)
        # Keep the readout out of auto-range. Its anchor sits on the current
        # view edge, and including it makes the range grow on every frame.
        self.getViewBox().addItem(self.hud_text, ignoreBounds=True)
        self.hud_text.setVisible(False)
        from PyQt6.QtWidgets import QLabel
        self.hud_overlay = QLabel(self)
        self.hud_overlay.setObjectName("hudOverlay")
        self.hud_overlay.setWordWrap(True)
        self.hud_overlay.setTextFormat(Qt.TextFormat.RichText)
        self.hud_overlay.setStyleSheet(
            "QLabel#hudOverlay { background: rgba(13,17,23,215); color: #E6EDF3;"
            " border: 1px solid #30363D; padding: 3px; font-family: monospace; font-size: 11px; }"
        )
        self.hud_overlay.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hud_overlay.hide()

        self.trig_line = pg.InfiniteLine(
            pos=1.0,
            angle=0,
            movable=True,
            pen=pg.mkPen("#FF6D00", width=1.5, style=Qt.PenStyle.DashLine),
            label="TRIG",
            labelOpts={"color": "#FF6D00", "position": 0.92},
        )
        # The true level. The line itself is only a handle and is pinned to
        # the visible range, so it can always be grabbed again.
        self._trig_level = 1.0
        self._trig_channel = "CH1"
        self.trig_line.sigDragged.connect(self._on_trig_dragging)
        self.trig_line.sigPositionChangeFinished.connect(self._on_trig_moved)
        self.addItem(self.trig_line)
        # Startup trigger is Off / free-run, so the level line stays hidden
        # until Auto, Normal, or Single is selected.
        self.trig_line.setVisible(False)

        ruler_pen = pg.mkPen("#40C4FF", width=1.2, style=Qt.PenStyle.DotLine)
        self.t1_line = pg.InfiniteLine(pos=0.0005, angle=90, movable=True, pen=ruler_pen, label="T1")
        self.t2_line = pg.InfiniteLine(pos=0.0015, angle=90, movable=True, pen=ruler_pen, label="T2")
        self._ruler_mode = "time"
        self._degree_items = []
        self._stay_with_zoom = False
        self._ruler_frac = None
        self._applying_ruler_follow = False
        self.v1_line = pg.InfiniteLine(pos=0.0, angle=0, movable=True, pen=ruler_pen, label="V1")
        self.v2_line = pg.InfiniteLine(pos=2.0, angle=0, movable=True, pen=ruler_pen, label="V2")
        for ruler in (self.t1_line, self.t2_line, self.v1_line, self.v2_line):
            ruler.sigPositionChanged.connect(self._emit_rulers)
            ruler.setVisible(False)
            self.addItem(ruler)

        for name, color in CH_COLORS.items():
            if name in ("REF", "REFA", "REFB", "ERR"):
                continue
            marker = ChannelZeroHandle(name, color)
            marker.sigPositionChanged.connect(lambda *_args, n=name: self._on_marker_dragged(n))
            marker.sigPositionChangeFinished.connect(lambda *_args, n=name: self._on_marker_released(n))
            marker.set_drag_hook(self._on_handle_drag_hook)
            marker.setVisible(False)
            self.addItem(marker)
            self._zero_markers[name] = marker

    def _on_handle_drag_hook(self, phase, name):
        self.handle_drag.emit(str(phase), str(name))
        self.side_axis.refresh_style()

    def set_rulers_visible(self, visible):
        for ruler in (self.t1_line, self.t2_line, self.v1_line, self.v2_line):
            ruler.setVisible(visible)
        if visible:
            self._emit_rulers()
        else:
            self._clear_degree_ticks()

    def set_ruler_mode(self, mode):
        """Time rulers, or degree marks across the T1-T2 span."""
        mode = str(mode or "time")
        if mode not in ("time", "180", "720"):
            mode = "time"
        self._ruler_mode = mode
        self._refresh_degree_ticks()
        self._emit_rulers()

    def place_rulers_on_edges(self, channel, count, rising=True):
        """Put T1 on the first edge and T2 on the Nth edge of one channel."""
        window = self._channel_windows.get(channel)
        times = self._channel_times.get(channel)
        if window is None or times is None or len(window) < 8 or len(times) != len(window):
            return False
        y = np.asarray(window, dtype=np.float64).reshape(-1)
        times = np.asarray(times, dtype=np.float64).reshape(-1)
        lo, hi = self._robust_rails(y)
        span = hi - lo
        if span < 0.05:
            return False
        mid = 0.5 * (hi + lo)
        hyst = max(0.05 * span, 0.02)
        low = y < (mid - hyst)
        high = y > (mid + hyst)
        decisive = np.flatnonzero(low | high)
        if len(decisive) < 2:
            return False
        state_high = high[decisive]
        if rising:
            crossings = decisive[1:][state_high[1:] & ~state_high[:-1]]
        else:
            crossings = decisive[1:][~state_high[1:] & state_high[:-1]]
        count = max(2, min(8, int(count)))
        if len(crossings) < count:
            return False
        # The window is the zoomed, panned slice. Its times are the display
        # times, which do not start at zero once the view is zoomed.
        t0 = float(times[int(crossings[0])])
        t1 = float(times[int(crossings[count - 1])])
        self.t1_line.setValue(t0)
        self.t2_line.setValue(t1)
        self.set_rulers_visible(True)
        if self._stay_with_zoom:
            self._capture_ruler_fractions()
        return True

    def set_stay_with_zoom(self, enabled):
        """Keep T1 and T2 on their times, or move them with the zoom window."""
        enabled = bool(enabled)
        if enabled:
            self._bring_rulers_into_view()
            self._stay_with_zoom = True
            self._capture_ruler_fractions()
            self._emit_rulers()
            return
        self._stay_with_zoom = False
        self._ruler_frac = None

    def follow_zoom_viewport(self):
        """Move T1 and T2 with the visible window while Stay with zoom is on."""
        if not self._stay_with_zoom or self._ruler_frac is None:
            return
        if not self.t1_line.isVisible():
            return
        t0 = float(self.time_viewport.t0)
        span = float(self.time_viewport.span)
        f1, f2 = self._ruler_frac
        self._applying_ruler_follow = True
        try:
            self.t1_line.setValue(t0 + f1 * span)
            self.t2_line.setValue(t0 + f2 * span)
        finally:
            self._applying_ruler_follow = False

    def _capture_ruler_fractions(self):
        t0 = float(self.time_viewport.t0)
        span = float(self.time_viewport.span)
        if span <= 0:
            self._ruler_frac = (0.25, 0.75)
            return
        self._ruler_frac = (
            (float(self.t1_line.value()) - t0) / span,
            (float(self.t2_line.value()) - t0) / span,
        )

    def _bring_rulers_into_view(self):
        """If either time ruler is outside the visible window, bring both in."""
        t0 = float(self.time_viewport.t0)
        t1 = float(self.time_viewport.t1)
        span = t1 - t0
        if span <= 0:
            return
        a = float(self.t1_line.value())
        b = float(self.t2_line.value())
        if t0 <= a <= t1 and t0 <= b <= t1:
            return
        lo, hi = (a, b) if a <= b else (b, a)
        inset = 0.02 * span
        usable0 = t0 + inset
        usable1 = t1 - inset
        usable = max(usable1 - usable0, span * 0.5)
        width = hi - lo
        if 0 < width <= usable:
            if lo < usable0:
                shift = usable0 - lo
                lo += shift
                hi += shift
            elif hi > usable1:
                shift = hi - usable1
                lo -= shift
                hi -= shift
        else:
            lo = usable0 + 0.20 * usable
            hi = usable0 + 0.80 * usable
        self._applying_ruler_follow = True
        try:
            if a <= b:
                self.t1_line.setValue(lo)
                self.t2_line.setValue(hi)
            else:
                self.t1_line.setValue(hi)
                self.t2_line.setValue(lo)
        finally:
            self._applying_ruler_follow = False

    def _clear_degree_ticks(self):
        for item in self._degree_items:
            self.removeItem(item)
        self._degree_items = []

    def _refresh_degree_ticks(self):
        self._clear_degree_ticks()
        if self._ruler_mode not in ("180", "720") or not self.t1_line.isVisible():
            return
        t1 = float(self.t1_line.value())
        t2 = float(self.t2_line.value())
        if t2 < t1:
            t1, t2 = t2, t1
        span = t2 - t1
        if span <= 0:
            return
        degrees = 180 if self._ruler_mode == "180" else 720
        step = 30 if degrees == 180 else 90
        pen = pg.mkPen("#80D8FF", width=1, style=Qt.PenStyle.DotLine)
        for deg in range(0, degrees + 1, step):
            pos = t1 + span * (deg / float(degrees))
            line = pg.InfiniteLine(pos=pos, angle=90, movable=False, pen=pen,
                                   label=f"{deg}°")
            line.setVisible(True)
            self.addItem(line)
            self._degree_items.append(line)

    def clear_reference(self):
        self.curves["REF"].setData([], [])
        self.curves["REF"].setVisible(True)
        for name in ("REFA", "REFB", "ERR"):
            self.curves[name].setData([], [])
        self._ref_data = None
        self._ref_meta = None
        self._refs = {}
        self._ref_drawn = {"A": False, "B": False}
        self._compare_result = None
        self._compare_error = ""
        self._compare_export = None
        self._hide_tolerance()

    def store_reference(self, slot, t, y, meta=None, draw=True):
        """Remember a reference waveform.

        ``draw`` paints the orange/blue overlay. The known-good loader keeps
        ``draw`` false so the existing gray reference trace is unchanged.
        """
        slot = "B" if str(slot).upper().endswith("B") else "A"
        t = np.asarray(t, dtype=np.float64).reshape(-1)
        y = np.asarray(y, dtype=np.float64).reshape(-1)
        n = min(len(t), len(y))
        if n < 2:
            return False
        t, y = t[:n], y[:n]
        self._refs[slot] = (t, y, dict(meta or {}))
        if slot == "A":
            self._ref_data = (t, y)
            self._ref_meta = dict(meta or {})
        self._ref_drawn[slot] = bool(draw)
        if draw and slot == "A":
            self.curves["REF"].setData([], [])
        self._paint_ref_slot(slot)
        return True

    def clear_reference_slot(self, slot):
        slot = "B" if str(slot).upper().endswith("B") else "A"
        self._refs.pop(slot, None)
        self._ref_drawn[slot] = False
        self._paint_ref_slot(slot)
        if slot == "A":
            self._ref_data = None
            self._ref_meta = None
            self.curves["REF"].setData([], [])

    def set_ref_visible(self, slot, visible):
        slot = "B" if str(slot).upper().endswith("B") else "A"
        self._ref_visible[slot] = bool(visible)
        self._paint_ref_slot(slot)
        if slot == "A":
            self.curves["REF"].setVisible(bool(visible))

    def _finite_curve(self, key):
        curve = self.curves.get(key)
        if curve is None or not curve.isVisible():
            return None
        _x, y = curve.getData()
        if y is None or len(y) == 0:
            return None
        finite = np.asarray(y, dtype=np.float64)
        finite = finite[np.isfinite(finite)]
        return finite if len(finite) else None

    def _overlay_levels(self):
        """Visible reference and math samples, in display units.

        Full reference arrays are used so a downsampled curve cannot hide the
        low side of a square and leave the fit short. Returns ``(pieces, has_ref)``.
        """
        pieces = []
        has_ref = False
        for slot, key in (("A", "REFA"), ("B", "REFB")):
            if not self._ref_visible.get(slot, True) or not self._ref_drawn.get(slot, False):
                continue
            item = self._refs.get(slot)
            if item is None or not self.curves[key].isVisible():
                continue
            y = np.asarray(item[1], dtype=np.float64)
            y = y[np.isfinite(y)]
            if len(y):
                pieces.append(y)
                has_ref = True
        for key in ("REF", "MATH", "ERR"):
            finite = self._finite_curve(key)
            if finite is None:
                continue
            pieces.append(finite)
            if key == "REF":
                has_ref = True
        return pieces, has_ref

    def _paint_ref_slot(self, slot):
        curve_name = "REFA" if slot == "A" else "REFB"
        item = self._refs.get(slot)
        show = bool(self._ref_visible.get(slot, True) and self._ref_drawn.get(slot, False) and item)
        if not show:
            self.curves[curve_name].setData([], [])
            return
        t, y, _meta = item
        t0 = t - float(t[0])
        if self.time_viewport.is_zoomed():
            t0, y = slice_by_time(t0, y, self.time_viewport.t0, self.time_viewport.t1)
        t_draw, y_draw = _downsample(t0, y)
        self.curves[curve_name].setData(t_draw, y_draw)

    def _hide_tolerance(self):
        if hasattr(self, "tol_pos"):
            self.tol_pos.setVisible(False)
            self.tol_neg.setVisible(False)

    def _show_tolerance(self, tol, absolute):
        tol = abs(float(tol))
        self.tol_pos.setValue(tol)
        self.tol_pos.setVisible(True)
        if absolute:
            self.tol_neg.setVisible(False)
        else:
            self.tol_neg.setValue(-tol)
            self.tol_neg.setVisible(True)

    def _clear_compare_art(self):
        self.curves["ERR"].setData([], [])
        self._compare_export = None
        self._hide_tolerance()

    def _resolve_source(self, name):
        if name in ("Ref A", "Ref B"):
            item = self._refs.get("A" if name.endswith("A") else "B")
            if not item:
                return None
            return item[0], item[1]
        item = self._source_bank.get(name)
        if not item:
            return None
        t_bank, y_bank = item
        if t_bank is None:
            dt = float(getattr(self, "_display_dt", 2e-8) or 2e-8)
            t_bank = np.arange(len(y_bank), dtype=np.float64) * dt
        return t_bank, y_bank

    def _scale_timing(self, edge_dt, reference):
        edge_dt = np.asarray(edge_dt if edge_dt is not None else [], dtype=np.float64).reshape(-1)
        reference = np.asarray(reference if reference is not None else [], dtype=np.float64).reshape(-1)
        if len(edge_dt) == 0:
            return edge_dt
        peak = float(np.max(np.abs(edge_dt)))
        amp = 1.0
        if len(reference):
            amp = max(float(np.max(reference) - np.min(reference)) * 0.35, 1e-3)
        if peak < 1e-15:
            return np.zeros_like(edge_dt)
        return edge_dt / peak * amp

    def _render_compare(self, compare):
        """Draw the math comparison. Returns True when it owns the MATH curve."""
        self._clear_compare_art()
        preset = str((compare or {}).get("preset") or "Off")
        if preset == "Off":
            self._compare_result = None
            self._compare_error = ""
            return False
        src_a = self._resolve_source(compare.get("source_a"))
        src_b = self._resolve_source(compare.get("source_b"))
        if src_a is None or src_b is None:
            missing = []
            if src_a is None:
                missing.append(str(compare.get("source_a") or "A"))
            if src_b is None:
                missing.append(str(compare.get("source_b") or "B"))
            self._compare_result = None
            self._compare_error = "No waveform for " + " or ".join(missing)
            self.curves["MATH"].setData([], [])
            return True
        result = compare_pair(
            src_a[0], src_a[1], src_b[0], src_b[1],
            preset=preset,
            tolerance_v=compare.get("tolerance_v") or 0.0,
            tolerance_pct=10.0 if compare.get("tolerance_pct") is None else compare.get("tolerance_pct"),
            source_a=str(compare.get("source_a") or "A"),
            source_b=str(compare.get("source_b") or "B"),
        )
        self._compare_result = result
        if result is None:
            self._compare_error = "Need at least 16 samples on both waveforms"
            self.curves["MATH"].setData([], [])
            return True
        self._compare_error = ""
        if result.get("display_is_time"):
            y = self._scale_timing(result.get("edge_dt_trace"), result.get("b"))
            t = np.asarray(result["grid_t"], dtype=np.float64)
        else:
            y = np.asarray(result["display"], dtype=np.float64)
            t = np.asarray(result["t"], dtype=np.float64)
        t_draw, y_draw = _downsample(t, y)
        self.curves["MATH"].setData(t_draw, y_draw)
        self._compare_export = (t_draw, y_draw)
        if not result.get("display_is_time"):
            ht = np.asarray(result["highlight_t"], dtype=np.float64)
            hy = np.asarray(result["highlight"], dtype=np.float64)
            if len(ht) == len(hy) and np.any(np.isfinite(hy)):
                ht, hy = _downsample(ht, hy)
                self.curves["ERR"].setData(ht, hy)
            self._show_tolerance(result["tolerance_v"], bool(result.get("display_is_abs")))
        return True

    def refresh_references(self, compare=None, time_span=None, volts_per_div=None):
        """Draw stored references and the math trace when no live frame is on screen."""
        if compare:
            self._ref_visible["A"] = bool(compare.get("show_ref_a", self._ref_visible["A"]))
            self._ref_visible["B"] = bool(compare.get("show_ref_b", self._ref_visible["B"]))
            self.curves["REF"].setVisible(self._ref_visible["A"])
        self._paint_ref_slot("A")
        self._paint_ref_slot("B")
        preset = str((compare or {}).get("preset") or "Off")
        if preset == "Off":
            self._compare_result = None
            self._compare_error = ""
            self._clear_compare_art()
            self.curves["MATH"].setData([], [])
        else:
            self._render_compare(compare)
        pieces, _has_ref = self._overlay_levels()
        xmax = 0.0
        for key in ("REFA", "REFB", "REF", "MATH", "ERR"):
            curve = self.curves.get(key)
            if curve is None or not curve.isVisible():
                continue
            x, _y = curve.getData()
            if x is not None and len(x):
                xmax = max(xmax, float(np.nanmax(x)))
        if time_span:
            self.time_viewport.set_full(0.0, float(time_span), keep_fractions=True)
            self._screen_span = float(time_span)
        if pieces:
            span = float(time_span) if time_span else max(xmax, 1e-6)
            joined = np.concatenate(pieces)
            pp = float(np.max(joined) - np.min(joined))
            if volts_per_div:
                vdiv = float(volts_per_div)
                lock = True
            else:
                # Auto: fit the loaded traces instead of leaving the default
                # hardware grid (1 V/div × 10X is ±40 V) in place.
                chosen = choose_display_vdiv(pp)
                if chosen:
                    vdiv = float(chosen)
                    lock = True
                else:
                    vdiv = max(pp / 6.0, 1e-3)
                    lock = False
            self.apply_display_scale(max(span, 1e-6), vdiv, joined, lock_vertical=lock)
        self._update_hud({})
        return self._compare_result

    def save_reference_npz(self, path, meta=None):
        t, y = getattr(self, "_last_ch1", (None, None))
        if t is None or y is None or len(y) == 0:
            return False
        payload = {"t": np.asarray(t, dtype=np.float64), "y": np.asarray(y, dtype=np.float64)}
        if isinstance(meta, dict):
            for key, value in meta.items():
                if value is not None:
                    payload[key] = str(value)
        np.savez_compressed(path, **payload)
        t_draw, y_draw = _downsample(payload["t"], payload["y"])
        self.curves["REF"].setData(t_draw, y_draw)
        self._ref_data = (payload["t"], payload["y"])
        self._ref_meta = {k: str(v) for k, v in (meta or {}).items()}
        return True

    def load_reference_npz(self, path):
        loaded = load_reference_arrays(path)
        if not loaded:
            return None
        t, y, meta = loaded
        t_draw, y_draw = _downsample(t, y)
        self.curves["REF"].setData(t_draw, y_draw)
        self._ref_data = (t, y)
        self._ref_meta = meta
        meta.setdefault("title", os.path.basename(path))
        return meta

    def _emit_rulers(self):
        dv = abs(float(self.v2_line.value()) - float(self.v1_line.value()))
        dt = abs(float(self.t2_line.value()) - float(self.t1_line.value()))
        hz = (1.0 / dt) if dt > 1e-12 else 0.0
        self._refresh_degree_ticks()
        if self._stay_with_zoom and not self._applying_ruler_follow:
            self._capture_ruler_fractions()
        self.rulers_moved.emit(dv, dt, hz)

    def _visible_y_range(self):
        """Screen range the trigger handle may use, inset so it stays grabbable."""
        y0, y1 = self.getViewBox().viewRange()[1]
        lo, hi = min(y0, y1), max(y0, y1)
        inset = 0.03 * (hi - lo)
        return (lo + inset, hi - inset)

    def _pin_trigger_line(self):
        """Put the handle at the trigger level, or on the nearest screen edge.

        The level may be outside the view (the Level box, a loaded capture, a
        view that re-centres on a new frame). The handle then waits at the
        edge instead of vanishing where the mouse cannot reach it.
        """
        lo, hi = self._visible_y_range()
        display_level = float(self._trig_level) + self.layout.offset(self._trig_channel or "CH1")
        pos = min(max(display_level, lo), hi)
        self.trig_line.blockSignals(True)
        self.trig_line.setValue(pos)
        self.trig_line.blockSignals(False)
        self._refresh_trigger_label()

    def set_trigger_visible(self, visible):
        visible = bool(visible)
        self.trig_line.setVisible(visible)
        if visible:
            # Leaving Trigger Off shows the handle at the current level.
            self._pin_trigger_line()

    def _on_trig_dragging(self, *_args):
        # Clamp to the screen, then follow the mouse. Sign does not matter.
        lo, hi = self._visible_y_range()
        pos = float(self.trig_line.value())
        clamped = min(max(pos, lo), hi)
        if clamped != pos:
            self.trig_line.blockSignals(True)
            self.trig_line.setValue(clamped)
            self.trig_line.blockSignals(False)
        self._trig_level = true_from_display(clamped, self.layout.offset(self._trig_channel or "CH1"))
        self._refresh_trigger_label()

    def _on_trig_moved(self):
        self.trigger_dragged.emit(float(self._trig_level))

    def set_trigger_level(self, val):
        self._trig_level = float(val)
        self._pin_trigger_line()

    def set_trigger_channel(self, name):
        self._trig_channel = str(name or "CH1")
        self._pin_trigger_line()

    def _configure_y_axis(self, y0, y1):
        axis = self.getAxis("left")
        unit = voltage_axis_unit(y0, y1)
        axis.display_unit = unit
        if unit == "mV":
            # PyQtGraph would otherwise prefix V/A and draw the title as mV/A.
            axis.enableAutoSIPrefix(False)
            axis.autoSIPrefixScale = 1.0
            axis.setScale(1.0)
            axis.setLabel("Millivolts", units="mV", unitPrefix="")
        else:
            axis.enableAutoSIPrefix(True)
            axis.setScale(1.0)
            unit = getattr(axis, "unit", None) or "V"
            axis.setLabel(_axis_unit_title(unit), units=unit, unitPrefix="")

    def _refresh_trigger_label(self, *_args):
        label = getattr(getattr(self, "trig_line", None), "label", None)
        if label is None:
            return
        level = float(getattr(self, "_trig_level", self.trig_line.value()))
        unit = self.layout.unit(self.layout.active or "CH1")
        if not np.isfinite(level):
            text = "---"
        elif unit == "V":
            text = format_voltage(level, getattr(self, "_y_spacing", None)) or "---"
        else:
            from channel_layout import format_axis_value
            text = format_axis_value(level, unit, getattr(self, "_y_spacing", None)) or "---"
        lo, hi = self._visible_y_range()
        if level > hi:
            text += " (above screen)"
        elif level < lo:
            text += " (below screen)"
        shown = "TRIG " + text
        if hasattr(label, "setFormat"):
            label.setFormat(shown)
        label.setText(shown)

    def _window(self, y, sample_rate, timebase_us, pan_pct):
        dt = 1.0 / sample_rate if sample_rate > 0 else 2e-8
        total_span_s = (float(timebase_us) * 1e-6) * 10.0
        max_pts = max(64, int(total_span_s * sample_rate)) if sample_rate > 0 else len(y)
        max_pts = min(len(y), max_pts)
        start = int(round(float(pan_pct) * max(0, len(y) - max_pts)))
        y_win = y[start:start + max_pts]
        return y_win, start, dt

    def _display_time(self, count, dt, step, span):
        """Time axis for the on-screen window, starting so the trace stays centered.

        The ring buffer's absolute sample index is not used. A growing capture
        would otherwise march off the right edge while auto-range zoomed out.
        """
        count = int(count)
        if count <= 0:
            return np.zeros(0)
        t = np.arange(count) * float(dt) * float(step)
        # A short or stale frame must not be centered on a wider timebase.
        # Callers size the view to the captured duration instead.
        return t

    def _times_for_indices(self, indices, n_window, dt, span):
        """Map raw window indices onto the centered display timebase."""
        indices = np.asarray(indices, dtype=np.float64).reshape(-1)
        if len(indices) == 0:
            return np.zeros(0)
        return indices * float(dt)

    def _display_bins(self):
        """One min/max pair per pixel, capped at the previous draw budget."""
        width = 0
        try:
            width = int(self.getViewBox().width())
        except Exception:
            width = 0
        if width < 64:
            width = int(self.width()) if self.width() else 1000
        return int(max(200, min(DISPLAY_POINT_LIMIT // 2, width)))

    def set_hires_display(self, enabled):
        """Toggle display-only Hi-Res averaging. Measurements stay on the raw window."""
        self._hires_display = bool(enabled)

    def _display_series(self, y_win, dt, span):
        """Build a screen-bounded draw series. Optional Hi-Res never feeds metrics."""
        y_draw = np.asarray(y_win, dtype=np.float64).reshape(-1)
        bins = self._display_bins()
        if self._hires_display:
            idx, y_out = hires_bin_average(y_draw, bins)
        else:
            idx = _peak_indices(y_draw, bins)
            y_out = y_draw[idx]
        # Hard stop: never hand Qt more points than the previous draw budget.
        limit = DISPLAY_POINT_LIMIT + 4
        if len(idx) > limit:
            idx = idx[:limit]
            y_out = y_out[:limit]
        t = self._times_for_indices(idx, len(y_win), dt, span)
        return t, y_out

    def redraw_cached_display(self):
        """Redraw the last windows with the current Hi-Res flag.

        Toggle must not rerun metrics, decode, or the meter. Those stay on the
        raw window from the last live frame.
        """
        windows = getattr(self, "_channel_windows", None) or {}
        if not windows:
            return False
        self._redraw_offsets_only()
        return True

    def apply_display_scale(self, time_span, volts_per_div, y_values=None, lock_vertical=False):
        """Lock the grid to the timebase and V/div so the trace cannot walk away.

        X is exactly ten divisions. Y is eight divisions of ``volts_per_div``,
        centered on the waveform. A signal taller than that window is expanded
        just enough to stay on screen. Auto-range stays off so the HUD and the
        growing ring buffer cannot change the scale; mouse zoom still works
        once acquisition is paused.
        """
        span = max(float(time_span), 1e-9)
        vdiv = max(float(volts_per_div), 1e-6)
        full = 8.0 * vdiv
        if y_values is not None and len(y_values):
            lo = float(np.min(y_values))
            hi = float(np.max(y_values))
            if not np.isfinite(lo) or not np.isfinite(hi):
                lo, hi = -full / 2.0, full / 2.0
            mid = 0.5 * (lo + hi)
            if lock_vertical or (hi - lo) <= full:
                y0, y1 = mid - full / 2.0, mid + full / 2.0
            else:
                pad = 0.08 * max(hi - lo, vdiv)
                y0, y1 = lo - pad, hi + pad
        else:
            y0, y1 = -full / 2.0, full / 2.0
        view = self.getViewBox()
        view.enableAutoRange(x=False, y=False)
        dragging = bool(getattr(self.trig_line, "moving", False))
        if not dragging:
            self._configure_y_axis(y0, y1)
        self.time_viewport.set_full(0.0, span, keep_fractions=True)
        if self.time_viewport.is_zoomed():
            self.setXRange(self.time_viewport.t0, self.time_viewport.t1, padding=0)
        else:
            self.setXRange(0.0, span, padding=0)
        self.follow_zoom_viewport()
        if dragging:
            # A live frame must not slide the screen under the mouse while the
            # trigger line is held; the new range applies after release.
            self._refresh_trigger_label()
            return
        self.setYRange(y0, y1, padding=0)
        if self.getAxis("left").display_unit == "mV":
            # setYRange must not put the SI prefix back on a millivolt grid.
            axis = self.getAxis("left")
            axis.autoSIPrefix = False
            axis.autoSIPrefixScale = 1.0
            axis.labelUnitPrefix = ""
            axis._updateLabel()
        self._y_spacing = abs(y1 - y0) / 8.0
        self._pin_trigger_line()
        self._place_handles()
        self._refresh_side_axis()

    def _zoom_slice_window(self, y_win, dt, span):
        y_win = np.asarray(y_win, dtype=np.float64).reshape(-1)
        n = len(y_win)
        if not self.time_viewport.is_zoomed() or n == 0:
            return y_win, np.arange(n, dtype=np.float64) * float(dt)
        self._clamp_zoom_to_samples(n, dt)
        start, stop = index_window_for_times(n, dt, span, self.time_viewport.t0, self.time_viewport.t1)
        if stop - start < MIN_ZOOM_SAMPLES and n >= MIN_ZOOM_SAMPLES:
            mid = (start + stop) // 2
            start = max(0, mid - MIN_ZOOM_SAMPLES // 2)
            stop = min(n, start + MIN_ZOOM_SAMPLES)
            start = max(0, stop - MIN_ZOOM_SAMPLES)
        idx = np.arange(start, stop, dtype=np.float64)
        return y_win[start:stop], idx * float(dt)

    def _clamp_zoom_to_samples(self, n_window, dt):
        """Keep max zoom wide enough for a usable measurement window."""
        n_window = int(n_window)
        dt = float(dt)
        if n_window <= 0 or dt <= 0:
            return
        min_span = min(self.time_viewport.full_span, max(MIN_ZOOM_SAMPLES, 1) * dt)
        if self.time_viewport.span + 1e-15 >= min_span:
            return
        center = 0.5 * (self.time_viewport.t0 + self.time_viewport.t1)
        self.time_viewport.set_window(center - 0.5 * min_span, center + 0.5 * min_span)

    def _display_series_times(self, y_win, t_win):
        """Peak-detect a (possibly zoomed) raw window and keep its true times."""
        y_draw = np.asarray(y_win, dtype=np.float64).reshape(-1)
        t_win = np.asarray(t_win, dtype=np.float64).reshape(-1)
        n = min(len(y_draw), len(t_win))
        y_draw, t_win = y_draw[:n], t_win[:n]
        bins = self._display_bins()
        if self._hires_display:
            idx, y_out = hires_bin_average(y_draw, bins)
        else:
            idx = _peak_indices(y_draw, bins)
            y_out = y_draw[idx]
        limit = DISPLAY_POINT_LIMIT + 4
        if len(idx) > limit:
            idx = idx[:limit]
            y_out = y_out[:limit]
        if len(idx) == 0:
            return t_win[:0], y_out
        return t_win[idx], y_out

    def _handle_x(self):
        xr = self.viewRange()[0]
        return float(min(xr[0], xr[1]))

    def _place_handles(self):
        for name in self._zero_markers:
            if self._zero_markers[name].isVisible():
                self._sync_marker(name)

    def _set_marker_visible(self, name, visible):
        marker = self._zero_markers.get(name)
        if marker is not None:
            marker.setVisible(bool(visible))

    def _sync_marker(self, name):
        marker = self._zero_markers.get(name)
        if marker is None:
            return
        marker.blockSignals(True)
        # Stack handles a few pixels apart so CH1–CH4 labels stay readable
        # when several zeros sit on the same level.
        order = list(self._zero_markers).index(name) if name in self._zero_markers else 0
        xr = self.viewRange()[0]
        dx = 0.012 * abs(xr[1] - xr[0]) * order
        marker.setPos(self._handle_x() + dx, self.layout.offset(name))
        marker.blockSignals(False)

    def _on_marker_dragged(self, name):
        marker = self._zero_markers.get(name)
        if marker is None:
            return
        y = float(marker.pos().y())
        self.layout.set_offset(name, y)
        if abs(float(marker.pos().x()) - self._handle_x()) > 1e-12:
            marker.blockSignals(True)
            marker.setPos(self._handle_x(), y)
            marker.blockSignals(False)
        self.layout.set_active(name)
        self._refresh_side_axis()
        self.channel_activated.emit(name)
        self.layout_changed.emit()

    def _on_marker_released(self, name):
        self._on_marker_dragged(name)
        self._redraw_offsets_only()

    def set_channel_offset(self, name, value, redraw=True):
        self.layout.set_offset(name, value)
        self._sync_marker(name)
        self._refresh_side_axis()
        if redraw:
            self._redraw_offsets_only()
        self.layout_changed.emit()

    def reset_channel_offsets(self, name=None):
        self.layout.reset(name)
        for key in self._zero_markers:
            self._sync_marker(key)
        self._refresh_side_axis()
        self._redraw_offsets_only()
        self.layout_changed.emit()

    def set_active_channel(self, name):
        self.layout.set_active(name)
        self._refresh_side_axis()
        self.channel_activated.emit(str(name))

    def _refresh_side_axis(self):
        name = self.layout.active or "CH1"
        color = CH_COLORS.get(name, "#E6EDF3")
        self.side_axis.channel = name
        self.side_axis.channel_color = color
        self.side_axis.offset = self.layout.offset(name)
        self.side_axis.unit = self.layout.unit(name)
        self.side_axis.refresh_style()
        left = self.getAxis("left")
        left.channel = name
        left.offset = self.layout.offset(name)
        left.unit = self.layout.unit(name)
        shown_unit = "mV" if getattr(left, "display_unit", "V") == "mV" else (left.unit or "V")
        left.setLabel(_axis_unit_title(shown_unit), units=shown_unit, color=color)
        try:
            left.picture = None
            left.update()
        except Exception:
            pass
        try:
            self.side_axis.picture = None
            self.side_axis.update()
        except Exception:
            pass

    def _redraw_offsets_only(self):
        """Repaint shifted traces from cached raw windows. Samples stay put."""
        windows = getattr(self, "_raw_windows", None) or {}
        span = float(getattr(self, "_screen_span", 0.01) or 0.01)
        dt = float(getattr(self, "_display_dt", 2e-8) or 2e-8)
        export = dict(getattr(self, "_export", {}) or {})
        for name, y_win in windows.items():
            if name not in self.curves:
                continue
            t_full = self._display_time(len(getattr(self, "_channel_windows", {}).get(name, y_win)), dt, 1, span)
            # Prefer the zoom-sliced times stored alongside the source bank.
            bank = self._resolve_source(name)
            if bank is not None:
                t_bank, y_bank = bank
                if self.time_viewport.is_zoomed():
                    t_use, y_use = slice_by_time(t_bank, y_bank, self.time_viewport.t0, self.time_viewport.t1)
                else:
                    t_use, y_use = t_bank, y_bank
            else:
                t_use, y_use = t_full[:len(y_win)], y_win
            t, y_draw = self._display_series_times(y_use, t_use)
            y_draw = apply_display_offset(y_draw, self.layout.offset(name))
            self.curves[name].setData(t, y_draw)
            export[name] = (t, y_draw)
        math_export = export.get("MATH")
        if math_export is not None and self._math_result is not None and self._math_result.ok:
            t_m = np.asarray(self._math_result.t, dtype=np.float64)
            y_m = np.asarray(self._math_result.v, dtype=np.float64)
            if self.time_viewport.is_zoomed():
                t_m, y_m = slice_by_time(t_m, y_m, self.time_viewport.t0, self.time_viewport.t1)
            t, y_draw = self._display_series_times(y_m, t_m)
            y_draw = apply_display_offset(y_draw, self.layout.offset("MATH"))
            self.curves["MATH"].setData(t, y_draw)
            export["MATH"] = (t, y_draw)
        self._export = export
        self._pin_trigger_line()

    def set_box_zoom(self, enabled):
        self._box_zoom = bool(enabled)

    def reset_zoom(self):
        self.time_viewport.reset()
        span = float(getattr(self, "_screen_span", self.time_viewport.full_span) or self.time_viewport.full_span)
        self.setXRange(0.0, span, padding=0)
        self.follow_zoom_viewport()
        self.viewport_changed.emit()

    def zoom_at_view(self, center, factor):
        self.time_viewport.zoom_at(center, factor)
        self.setXRange(self.time_viewport.t0, self.time_viewport.t1, padding=0)
        self.follow_zoom_viewport()
        self.viewport_changed.emit()

    def cursor_time(self):
        """Time under the mouse when it is over this plot, else None."""
        from PyQt6.QtGui import QCursor
        local = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(local):
            return None
        scene = self.mapToScene(local)
        point = self.getViewBox().mapSceneToView(scene)
        return float(point.x())

    def pan_view(self, delta):
        self.time_viewport.pan(delta)
        self.setXRange(self.time_viewport.t0, self.time_viewport.t1, padding=0)
        self.follow_zoom_viewport()
        self.viewport_changed.emit()

    def set_zoom_factor(self, factor):
        center = 0.5 * (self.time_viewport.t0 + self.time_viewport.t1)
        self.time_viewport.set_zoom_factor(factor, center=center)
        if self.time_viewport.is_zoomed():
            self.setXRange(self.time_viewport.t0, self.time_viewport.t1, padding=0)
        else:
            self.setXRange(self.time_viewport.full_t0, self.time_viewport.full_t1, padding=0)
        self.follow_zoom_viewport()
        self.viewport_changed.emit()

    def set_zoom_fractions(self, frac0, frac1):
        span = self.time_viewport.full_span
        self.time_viewport.set_window(
            self.time_viewport.full_t0 + float(frac0) * span,
            self.time_viewport.full_t0 + float(frac1) * span,
        )
        self.setXRange(self.time_viewport.t0, self.time_viewport.t1, padding=0)
        self.follow_zoom_viewport()
        self.viewport_changed.emit()

    def _view_xy(self, event):
        pos = event.position() if hasattr(event, "position") else event.pos()
        scene = self.mapToScene(pos.toPoint() if hasattr(pos, "toPoint") else pos)
        point = self.getViewBox().mapSceneToView(scene)
        return float(point.x()), float(point.y())

    def wheelEvent(self, event):
        delta = event.angleDelta().y() if hasattr(event, "angleDelta") else 0
        if delta == 0:
            return super().wheelEvent(event)
        x, _y = self._view_xy(event)
        factor = 0.8 if delta > 0 else 1.25
        self.zoom_at_view(x, factor)
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            x, y = self._view_xy(event)
            mods = event.modifiers()
            if self._box_zoom or (mods & Qt.KeyboardModifier.ShiftModifier):
                self._box_origin = (x, y)
                event.accept()
                return
            if mods & Qt.KeyboardModifier.AltModifier:
                nearest = self._nearest_channel(y)
                if nearest:
                    self._offset_drag = (nearest, y, self.layout.offset(nearest))
                    self.layout.set_active(nearest)
                    self._refresh_side_axis()
                    event.accept()
                    return
            if self.time_viewport.is_zoomed():
                self._pan_drag = (x, self.time_viewport.t0, self.time_viewport.t1)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        x, y = self._view_xy(event)
        if self._offset_drag is not None:
            name, y0, off0 = self._offset_drag
            self.set_channel_offset(name, off0 + (y - y0), redraw=True)
            event.accept()
            return
        if self._pan_drag is not None:
            x0, t0, t1 = self._pan_drag
            self.time_viewport.t0, self.time_viewport.t1 = t0, t1
            self.time_viewport.pan(x0 - x)
            self.setXRange(self.time_viewport.t0, self.time_viewport.t1, padding=0)
            self.follow_zoom_viewport()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._box_origin is not None:
            x, _y = self._view_xy(event)
            x0, _y0 = self._box_origin
            self._box_origin = None
            if abs(x - x0) > 1e-15:
                self.time_viewport.box(x0, x)
                self.setXRange(self.time_viewport.t0, self.time_viewport.t1, padding=0)
                self.follow_zoom_viewport()
                self.viewport_changed.emit()
            event.accept()
            return
        if self._offset_drag is not None:
            self._offset_drag = None
            self.layout_changed.emit()
            event.accept()
            return
        if self._pan_drag is not None:
            self._pan_drag = None
            self.viewport_changed.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        _x, y = self._view_xy(event)
        nearest = self._nearest_marker(y)
        if nearest:
            self.reset_channel_offsets(nearest)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _nearest_channel(self, display_y):
        best = None
        best_dist = None
        for name, window in (self._raw_windows or {}).items():
            y = np.asarray(window, dtype=np.float64)
            if len(y) == 0:
                continue
            mid = float(np.median(y)) + self.layout.offset(name)
            dist = abs(mid - float(display_y))
            if best_dist is None or dist < best_dist:
                best, best_dist = name, dist
        if self._math_result is not None and self._math_result.ok:
            mid = float(np.median(self._math_result.v)) + self.layout.offset("MATH")
            dist = abs(mid - float(display_y))
            if best_dist is None or dist < best_dist:
                best = "MATH"
        return best

    def _nearest_marker(self, display_y):
        best = None
        best_dist = None
        yr = self.viewRange()[1]
        tol = 0.04 * abs(yr[1] - yr[0])
        for name, marker in self._zero_markers.items():
            if not marker.isVisible():
                continue
            dist = abs(float(marker.pos().y()) - float(display_y))
            if dist <= tol and (best_dist is None or dist < best_dist):
                best, best_dist = name, dist
        return best

    def true_cursor_voltage(self, display_y, channel=None):
        name = channel or self.layout.active
        return true_from_display(display_y, self.layout.offset(name))

    def update_traces(self, traces, sample_rate, enabled_flags, probe_mults, math_mode="Off", lowpass=False, timebase_us=200.0, pan_pct=0.0, volts_per_div=1.0, lock_vertical=False, compare=None, hires=None, math_spec=None, probe_labels=None, confidence=None, origin=None, channel_vdivs=None, channel_timebase_us=None):
        stats = {}
        scaled = {}
        export = {}
        dt = 1.0 / sample_rate if sample_rate > 0 else 2e-8
        span = max((float(timebase_us) * 1e-6) * 10.0, 1e-9)
        # Keep the axis on the selected timebase. A short or stale frame is
        # drawn at its sample spacing on that axis; the axis itself does not
        # shrink to match a partial capture.
        self._screen_span = span
        self._display_dt = dt
        self.time_viewport.set_full(0.0, span, keep_fractions=True)
        if hires is not None:
            self._hires_display = bool(hires)
        if math_spec is not None:
            self._math_spec = math_spec
        if probe_labels is not None:
            self._probe_labels = list(probe_labels)
        # Keep the capture map as given. Copying a 1M-sample ring on every
        # frame was a large part of the redisplay cost. Windowed samples are
        # copied below before any display transform.
        traces = traces or {}
        self._raw_traces = traces
        self._channel_windows = {}
        self._channel_times = {}
        self._raw_windows = {}
        self._full_windows = {}
        self._source_bank = {}
        view = self.getViewBox()
        view.enableAutoRange(x=False, y=False)
        view.setFlag(view.GraphicsItemFlag.ItemClipsChildrenToShape, True)
        if compare:
            self._ref_visible["A"] = bool(compare.get("show_ref_a", self._ref_visible.get("A", True)))
            self._ref_visible["B"] = bool(compare.get("show_ref_b", self._ref_visible.get("B", True)))
            self.curves["REF"].setVisible(self._ref_visible["A"])

        conf_default = confidence or default_confidence(origin or "hardware")
        for idx, name in enumerate(_CHANNEL_NAMES):
            if name not in traces or len(traces[name]) == 0:
                if name in self.curves:
                    self.curves[name].setData([], [])
                self._set_marker_visible(name, False)
                continue
            probe = probe_mults[idx] if idx < len(probe_mults) else 1.0
            # Probe and filters run on the visible window, not the whole ring.
            y_src, _start, _dt = self._window(traces[name], sample_rate, timebase_us, pan_pct)
            if channel_timebase_us and name in channel_timebase_us:
                y_src, _start, _dt = self._window(
                    traces[name], sample_rate, float(channel_timebase_us[name]), pan_pct
                )
            y = apply_probe(y_src, probe)
            if lowpass and len(y) > 9:
                kernel = np.ones(9) / 9.0
                y = np.convolve(y, kernel, mode="same")
            scaled[name] = y
            label = None
            if self._probe_labels and idx < len(self._probe_labels):
                label = self._probe_labels[idx]
            self._channel_units[name] = unit_for_probe(label) if label else "V"
            self.layout.set_unit(name, self._channel_units[name])
            self._channel_confidence[name] = conf_default
            enabled = enabled_flags[idx] if idx < len(enabled_flags) else False
            if not enabled:
                self.curves[name].setData([], [])
                self._set_marker_visible(name, False)
                continue

            y_win = y
            dt = 1.0 / sample_rate if sample_rate > 0 else 2e-8
            y_win = np.asarray(y_win, dtype=np.float64)
            self._source_bank[name] = (None, y_win)
            y_meas, t_meas = self._zoom_slice_window(y_win, dt, span)
            self._full_windows[name] = y_win
            self._raw_windows[name] = y_meas
            self._channel_windows[name] = y_meas
            self._channel_times[name] = t_meas
            t, y_draw = self._display_series_times(y_meas, t_meas)
            y_draw = apply_display_offset(y_draw, self.layout.offset(name))
            self.curves[name].setData(t, y_draw)
            export[name] = (t, y_draw)
            self._set_marker_visible(name, True)
            self._sync_marker(name)
            if name == "CH1":
                # Auto-verify and Save Ref keep the previous every-Nth series so
                # those scores and files do not change with the sharper draw path.
                y_vis, step = _subsample_for_verify(y_win)
                t_vis = self._display_time(len(y_vis), dt, step, span)
                self._last_ch1 = (t_vis, y_vis)
            stats[name] = self._calc_metrics(
                y_meas, sample_rate,
                volts_per_div=self._channel_metric_vdiv(idx, channel_vdivs, volts_per_div),
                freq_source=y_win,
            )

        self._paint_ref_slot("A")
        self._paint_ref_slot("B")
        compare_owns_math = self._render_compare(compare)

        if compare_owns_math:
            if self._compare_export:
                export["MATH"] = self._compare_export
            verdict = compare_verdict(self._compare_result)
            if verdict:
                stats["COMPARE"] = verdict
            self._set_marker_visible("MATH", False)
        else:
            math_trace = self._math_trace(
                scaled, math_mode, sample_rate, timebase_us, pan_pct, math_spec=self._math_spec,
            )
            if math_trace is None:
                if math_mode != "CH1 vs REF (Auto-Verify)":
                    self.curves["MATH"].setData([], [])
                self._set_marker_visible("MATH", False)
            else:
                t_m, y_m, y_full = math_trace
                y_m = apply_display_offset(y_m, self.layout.offset("MATH"))
                self.curves["MATH"].setData(t_m, y_m)
                export["MATH"] = (t_m, y_m)
                stats["MATH"] = self._calc_metrics(
                    y_full, sample_rate,
                    volts_per_div=self._math_metric_vdiv(channel_vdivs, volts_per_div),
                )
                if self._math_result is not None and self._math_result.ok:
                    stats["MATH"]["confidence"] = self._math_result.confidence
                    stats["MATH"]["unit"] = self._math_result.unit
                    stats["MATH"]["label"] = self._math_result.label
                    self.layout.set_unit("MATH", self._math_result.unit or "V")
                self._set_marker_visible("MATH", True)
                self._sync_marker("MATH")

            if math_mode == "CH1 vs REF (Auto-Verify)" and self._last_ch1[0] is not None and "CH1" in scaled:
                t_vis, y_vis = self._last_ch1
                verdict = self._verify_against_ref(t_vis, y_vis)
                if verdict is not None:
                    diff, match_pct, rms_err, max_dev = verdict
                    self.curves["MATH"].setData(t_vis, diff)
                    export["MATH"] = (t_vis, diff)
                    label = "PASS" if match_pct >= 88.0 else "FAIL"
                    stats[f"VERIFY [{label}]"] = {
                        "freq": None,
                        "vpp": max_dev,
                        "vmin": float(np.min(diff)),
                        "vmax": float(np.max(diff)),
                        "vrms": rms_err,
                        "duty": match_pct,
                        "verdict": label,
                    }
                else:
                    self.curves["MATH"].setData([], [])
            elif math_mode == "CH1 vs REF (Auto-Verify)":
                self.curves["MATH"].setData([], [])

        self._export = export
        self._refresh_side_axis()
        y_lock = []
        lock_src = getattr(self, "_full_windows", None) or self._channel_windows
        for window in lock_src.values():
            y = np.asarray(window, dtype=np.float64).reshape(-1)
            if len(y) == 0:
                continue
            # Rare open-input spikes must not stretch the shared grid and
            # squash the other channels. The body of each trace still sets
            # the window; a real signal taller than the grid still expands.
            if len(y) >= 32:
                y_lock.append(np.array([
                    float(np.percentile(y, 0.5)),
                    float(np.percentile(y, 99.5)),
                ], dtype=np.float64))
            else:
                y_lock.append(y)
        if not lock_vertical:
            overlay, has_ref = self._overlay_levels()
            if has_ref and overlay:
                y_lock.extend(overlay)
                samples = np.concatenate(y_lock)
                chosen = choose_display_vdiv(float(np.max(samples) - np.min(samples)))
                if chosen:
                    # Auto follows the traces on screen. Hardware 1 V/div with a
                    # 10X probe would otherwise leave a 2 V square inside ±40 V.
                    volts_per_div = float(chosen)
        self.apply_display_scale(
            span, volts_per_div,
            np.concatenate(y_lock) if y_lock else None,
            lock_vertical=lock_vertical,
        )
        self._update_hud(stats)
        return stats

    def _math_trace(self, scaled, math_mode, sample_rate, timebase_us, pan_pct, math_spec=None):
        if math_mode in ("Off", "CH1 vs REF (Auto-Verify)") and not (math_spec and math_spec.enabled):
            self._math_result = None
            return None
        spec = math_spec if math_spec and math_spec.enabled else spec_from_legacy_mode(math_mode)
        y = None
        t_src = None
        if spec is not None:
            windows = {}
            enabled = {}
            units = {}
            confidences = {}
            span = getattr(self, "_screen_span", (float(timebase_us) * 1e-6) * 10.0)
            dt = 1.0 / sample_rate if sample_rate > 0 else 2e-8
            for name, samples in scaled.items():
                # scaled already holds the timebase window from update_traces.
                y_win = np.asarray(samples, dtype=np.float64).reshape(-1)
                t_full = self._display_time(len(y_win), dt, 1, span)
                windows[name] = (t_full, y_win)
                enabled[name] = True
                units[name] = self._channel_units.get(name, "V")
                confidences[name] = self._channel_confidence.get(name, "B")
            sources = sources_from_windows(
                windows, units=units, confidences=confidences, enabled=enabled, sample_rate=sample_rate,
            )
            result = evaluate_math(spec, sources)
            self._math_result = result
            if not result.ok:
                return None
            t_src = np.asarray(result.t, dtype=np.float64)
            y = np.asarray(result.v, dtype=np.float64)
        elif math_mode == "CH1 Duty Cycle %":
            if "CH1" not in scaled:
                return None
            src = scaled["CH1"]
            low, high = _rank_pair(src, 0.05, 0.95)
            mid = 0.5 * (high + low)
            y = np.where(src >= mid, 100.0, 0.0) if (high - low) > 0.05 else np.zeros_like(src)
            self._math_result = None
        else:
            return None
        if t_src is None:
            y_win = np.asarray(y, dtype=np.float64).reshape(-1)
            span = getattr(self, "_screen_span", (float(timebase_us) * 1e-6) * 10.0)
            y_meas, t_meas = self._zoom_slice_window(y_win, dt, span)
            t, y_vis = self._display_series_times(y_meas, t_meas)
            return t, y_vis, y_meas
        span = getattr(self, "_screen_span", (float(timebase_us) * 1e-6) * 10.0)
        dt = 1.0 / sample_rate if sample_rate > 0 else 2e-8
        if self.time_viewport.is_zoomed():
            t_src, y = slice_by_time(t_src, y, self.time_viewport.t0, self.time_viewport.t1)
        t, y_vis = self._display_series_times(y, t_src)
        return t, y_vis, y

    def _channel_metric_vdiv(self, idx, channel_vdivs, fallback):
        if channel_vdivs is not None and idx < len(channel_vdivs):
            try:
                value = float(channel_vdivs[idx])
            except (TypeError, ValueError):
                value = 0.0
            if value > 0:
                return value
        try:
            value = float(fallback)
        except (TypeError, ValueError):
            value = 1.0
        return value if value > 0 else 1.0

    def _math_metric_vdiv(self, channel_vdivs, fallback):
        """Math frequency uses the larger source-channel V/div."""
        spec = self._math_spec
        scales = []
        names = ()
        if spec is not None and getattr(spec, "enabled", False) and hasattr(spec, "sources"):
            names = spec.sources()
        for name in names:
            text = str(name or "")
            if text.startswith("CH") and text[2:].isdigit():
                idx = int(text[2:]) - 1
                scales.append(self._channel_metric_vdiv(idx, channel_vdivs, fallback))
        if scales:
            return max(scales)
        if channel_vdivs:
            vals = []
            for item in channel_vdivs:
                try:
                    value = float(item)
                except (TypeError, ValueError):
                    continue
                if value > 0:
                    vals.append(value)
            if vals:
                return max(vals)
        return self._channel_metric_vdiv(0, None, fallback)

    def _frequency_is_periodic(self, y, pk_pk, volts_per_div=None):
        """Keep a real periodic swing, including small signals and narrow pulses.

        The swing has to clear a fraction of the channel V/div and the
        sample-to-sample noise floor. Both rails must be present, but a
        5-10% duty pulse only spends a few percent of the record on the
        narrow rail, so the old 12% both-plateaus rule is not used.
        """
        y = np.asarray(y, dtype=np.float64).reshape(-1)
        if len(y) < 8 or pk_pk <= 0:
            return False
        noise = float(np.median(np.abs(np.diff(y))))
        floor = max(0.012, 8.0 * noise)
        if volts_per_div:
            try:
                vdiv = float(volts_per_div)
            except (TypeError, ValueError):
                vdiv = 0.0
            if vdiv > 0:
                floor = max(floor, 0.04 * vdiv)
        if pk_pk < floor:
            return False
        # Rank rails, not the single min and max. One CH1 spike pulled the
        # rails off a clean crank and blanked the frequency for that frame.
        vmin, vmax = self._robust_rails(y)
        pk_pk = max(0.0, vmax - vmin)
        if pk_pk < floor:
            return False
        low_frac = float(np.mean(y <= (vmin + 0.25 * pk_pk)))
        high_frac = float(np.mean(y >= (vmax - 0.25 * pk_pk)))
        # A sine spends about a third of the record in each outer quarter.
        # Noise spreads through the middle, so the two rails together stay low.
        # A 2 ms injector pulse at 10 Hz is 2% duty. The old 2.5% floor
        # dropped that pulse even though both rails are real.
        if low_frac < 0.015 or high_frac < 0.015:
            return False
        if (low_frac + high_frac) < 0.55:
            return False
        # A fixed rail width cannot separate a real 2-sample pulse from a
        # short spike. The clipped CH1 capture steps to the rail for one
        # sample and then falls back into the noise. A real pulse, even a
        # narrow one, stays on the rail for the samples that follow.
        if not self._rail_runs_are_not_chatter(y, vmin, vmax, pk_pk):
            return False
        raw_pk = float(np.max(y) - np.min(y))
        return not self._short_spike_train(y, raw_pk, volts_per_div)

    def _peak_to_peak(self, y, low, high, vmin, vmax):
        """Logic swing, unless a peak or dip lasts longer than a short spike.

        High and Low are the 1% / 99% rails. A one-sample glitch can push
        max-min well past High minus Low. A real peak, such as an injector
        spike, stays up for many samples and still sets the peak-to-peak.
        """
        swing = max(0.0, float(high) - float(low))
        raw = max(0.0, float(vmax) - float(vmin))
        if raw <= swing + 1e-9:
            return raw
        margin = max(0.08 * swing, 0.02)
        y = np.asarray(y, dtype=np.float64).reshape(-1)
        # At 10 ms/div a glitch of tens of samples is still thinner than one
        # pixel, so an 8-sample limit left the bench PK-PK overread in place.
        # 0.2% of the record stays below a real injector peak.
        spike_limit = max(8, int(round(0.002 * len(y))))
        if (self._longest_run(y > (high + margin)) > spike_limit
                or self._longest_run(y < (low - margin)) > spike_limit):
            return raw
        return swing

    @staticmethod
    def _longest_run(mask):
        mask = np.asarray(mask, dtype=bool).reshape(-1)
        if len(mask) == 0 or not np.any(mask):
            return 0
        padded = np.concatenate(([False], mask, [False]))
        edges = np.diff(padded.astype(np.int8))
        starts = np.flatnonzero(edges == 1)
        stops = np.flatnonzero(edges == -1)
        if len(starts) == 0:
            return 0
        return int(np.max(stops - starts))

    def _robust_rails(self, y):
        """Low and high levels that one spike cannot move."""
        y = np.asarray(y, dtype=np.float64).reshape(-1)
        if len(y) < 16:
            return float(np.min(y)), float(np.max(y))
        # A full percentile on a 1M-sample ring made the hires toggle miss
        # its paint budget. A stride still ignores a one-sample spike.
        # 1% and 99% stay inside a 2% pulse rail. 2% and 98% sat on the
        # edge of that pulse and collapsed the measured swing.
        if len(y) > 8000:
            y = y[:: max(1, len(y) // 8000)]
        k_lo = max(0, int(0.01 * (len(y) - 1)))
        k_hi = min(len(y) - 1, int(0.99 * (len(y) - 1)))
        part = np.partition(y, (k_lo, k_hi))
        return float(part[k_lo]), float(part[k_hi])

    def _short_spike_train(self, y, pk_pk, volts_per_div):
        """Reject the soak's 5-sample, ~0.4 V chatter without dropping real pulses.

        A 2-3 ms injector pulse and a 4 V square are wider or taller than
        this band. A 100 mV or 220 mV pulse stays measurable.
        """
        if pk_pk < 0.30 or pk_pk >= 0.50:
            return False
        if volts_per_div:
            try:
                if float(volts_per_div) < 0.5:
                    return False
            except (TypeError, ValueError):
                pass
        vmin = float(np.min(y))
        vmax = float(np.max(y))
        widths = []
        for mask in (y <= (vmin + 0.25 * pk_pk), y >= (vmax - 0.25 * pk_pk)):
            padded = np.concatenate(([False], mask, [False]))
            edges = np.diff(padded.astype(np.int8))
            starts = np.flatnonzero(edges == 1)
            stops = np.flatnonzero(edges == -1)
            if len(starts) == 0 or len(starts) != len(stops):
                return False
            widths.append(float(np.median(stops - starts)))
        duty = float(np.mean(y > (0.5 * (vmin + vmax))))
        return min(widths) <= 6.0 and 0.15 <= duty <= 0.40

    def _rail_runs_are_not_chatter(self, y, vmin, vmax, pk_pk):
        widths = []
        for mask in (y <= (vmin + 0.25 * pk_pk), y >= (vmax - 0.25 * pk_pk)):
            if not np.any(mask):
                return False
            padded = np.concatenate(([False], mask, [False]))
            edges = np.diff(padded.astype(np.int8))
            starts = np.flatnonzero(edges == 1)
            stops = np.flatnonzero(edges == -1)
            if len(starts) == 0 or len(starts) != len(stops):
                return False
            widths.append(float(np.median(stops - starts)))
        return min(widths) >= 2.0

    def _estimate_freq(self, y, sample_rate):
        """Rising-edge frequency with hysteresis and a median period.

        A mean of raw mid-level crossings counted noise as edges and reported
        megahertz on a 1 kHz square wave. Reject periods shorter than a few
        samples and periods that disagree with the median.
        """
        y = np.asarray(y, dtype=np.float64).reshape(-1)
        if len(y) < 32 or not math.isfinite(sample_rate) or sample_rate <= 0:
            return None
        finite = y[np.isfinite(y)]
        if len(finite) < 32:
            return None
        lo, hi = self._robust_rails(finite)
        span = hi - lo
        if span < 0.05:
            return None
        mid = 0.5 * (hi + lo)
        hyst = max(0.05 * span, 0.02)
        low = finite < (mid - hyst)
        high = finite > (mid + hyst)
        # Walk the hysteresis state without a Python sample loop on 1M points:
        # a rising crossing is a high sample whose previous decisive sample was low.
        decisive = np.flatnonzero(low | high)
        if len(decisive) < 4:
            return None
        state_high = high[decisive]
        crossings = decisive[1:][state_high[1:] & ~state_high[:-1]]
        if len(crossings) < 3:
            return None
        periods = np.diff(np.asarray(crossings, dtype=np.float64))
        periods = periods[periods >= 4.0]
        if len(periods) < 2:
            return None
        median = float(np.median(periods))
        if median <= 0:
            return None
        kept = periods[np.abs(periods - median) <= 0.35 * median]
        if len(kept) < 2:
            return None
        period = float(np.median(kept))
        freq = float(sample_rate) / period
        # One cycle cannot be faster than the sample clock allows.
        if freq <= 0 or freq > float(sample_rate) / 8.0:
            return None
        return freq

    def _verify_against_ref(self, t_live, y_live):
        if not self._ref_data or len(y_live) < 16:
            return None
        rt, ry = self._ref_data
        result = compare_waveforms(t_live, y_live, rt, ry)
        if result is None:
            return None
        t_draw, y_draw = _downsample(t_live, result["aligned_ref"])
        self.curves["REF"].setData(t_draw, y_draw)
        return result["diff"], result["match_pct"], result["rms_err"], result["max_dev"]

    def _calc_metrics(self, y, sample_rate, volts_per_div=None, freq_source=None):
        y = np.asarray(y, dtype=np.float64).reshape(-1)
        if len(y):
            y = y[np.isfinite(y)]
        if len(y) == 0:
            return {
                "freq": None, "vpp": 0.0, "vmin": 0.0, "vmax": 0.0,
                "vmean": 0.0, "vrms": 0.0, "duty": 0.0,
                "PK-PK": format_voltage(0.0), "RMS": format_voltage(0.0),
                "Mean": format_voltage(0.0), "High": "---", "Low": "---",
                "Max": "---", "Min": "---", "Period": "---", "Freq.": "---",
            }
        if len(y) < 4:
            vmin = float(np.min(y))
            vmax = float(np.max(y))
            mean = float(np.mean(y))
            rms = float(np.sqrt(np.mean(np.square(y))))
            pk_pk = max(0.0, vmax - vmin)
            return {
                "freq": None, "vpp": pk_pk, "vmin": vmin, "vmax": vmax,
                "vmean": mean, "vrms": rms, "duty": 0.0,
                "Period": "---", "Freq.": "---", "RiseTime": "---", "FallTime": "---",
                "Delay": "---", "+Duty": "0.0%", "-Duty": "0.0%",
                "+Width": "---", "-Width": "---", "BurstW.": "---",
                "ROV": "0.0%", "FOV": "0.0%", "Phase": "---",
                "PK-PK": format_voltage(pk_pk), "Amp.": format_voltage(pk_pk),
                "High": format_voltage(vmax), "Low": format_voltage(vmin),
                "Max": format_voltage(vmax), "Min": format_voltage(vmin),
                "RMS": format_voltage(rms), "CRMS": format_voltage(rms),
                "Mean": format_voltage(mean), "CMean": format_voltage(mean),
            }
        dt = (1.0 / sample_rate) if sample_rate > 0 else 0.0
        vmin = float(np.min(y))
        vmax = float(np.max(y))
        # 1% / 99% rails ignore a one-sample spike and still sit on a 2% pulse.
        # Raw max and min stay on Max and Min.
        low, high = self._robust_rails(y)
        amp = max(0.0, high - low)
        pk_pk = self._peak_to_peak(y, low, high, vmin, vmax)
        mean = float(np.mean(y))
        rms = float(np.sqrt(np.mean(np.square(y))))
        rov = (100.0 * max(0.0, vmax - high) / amp) if amp > 0.05 else 0.0
        fov = (100.0 * max(0.0, low - vmin) / amp) if amp > 0.05 else 0.0

        mid = 0.5 * (high + low)
        above = y > mid
        # Duty stays defined for a 100 mV square. The old 0.08 V floor
        # zeroed duty and then the frequency gate treated that as a reject.
        duty_floor = 0.02
        if volts_per_div:
            duty_floor = min(duty_floor, 0.04 * float(volts_per_div))
        periodic = self._frequency_is_periodic(y, pk_pk, volts_per_div)
        # A flat rail still crosses its own noise midpoint. Duty is a pulse
        # measurement, so leave it blank unless the capture has a real swing.
        if periodic and pk_pk > duty_floor:
            pos_duty = 100.0 * float(np.mean(above))
            neg_duty = 100.0 - pos_duty
            duty_txt = f"{pos_duty:.1f}%"
            neg_txt = f"{neg_duty:.1f}%"
        else:
            pos_duty = 0.0
            neg_duty = 0.0
            duty_txt = "---"
            neg_txt = "---"
        freq = self._estimate_freq(y, sample_rate)
        if freq is not None and (not math.isfinite(freq) or freq <= 0):
            freq = None
        if freq and not periodic:
            freq = None
        # A short screen can hold too few edges. The rest of the capture
        # still has the period, so use it when the visible slice cannot.
        if not freq and freq_source is not None:
            source = np.asarray(freq_source, dtype=np.float64).reshape(-1)
            source = source[np.isfinite(source)]
            if len(source) > len(y):
                src_freq = self._estimate_freq(source, sample_rate)
                src_pk = float(np.max(source) - np.min(source)) if len(source) else 0.0
                if src_freq and self._frequency_is_periodic(source, src_pk, volts_per_div):
                    freq = src_freq
        period_ms = (1000.0 / freq) if (freq and freq > 0) else None
        pos_w_ms = (period_ms * (pos_duty / 100.0)) if period_ms else None
        neg_w_ms = (period_ms * (neg_duty / 100.0)) if period_ms else None

        cmean, crms = mean, rms
        edges = np.where(np.diff(above.astype(np.int8)) == 1)[0]
        if len(edges) >= 2 and edges[-1] > edges[0]:
            yc = y[edges[0]:edges[-1]]
            cmean = float(np.mean(yc))
            crms = float(np.sqrt(np.mean(np.square(yc))))

        rise_us, fall_us = None, None
        if amp > 0.08 and dt > 0:
            v10, v90 = low + 0.1 * amp, low + 0.9 * amp
            r_idx = np.where((y[:-1] <= v10) & (y[1:] > v10))[0]
            if len(r_idx):
                i0 = int(r_idx[0])
                i1_arr = np.where(y[i0:min(len(y), i0 + 5000)] >= v90)[0]
                if len(i1_arr):
                    rise_us = float(i1_arr[0]) * dt * 1e6
            f_idx = np.where((y[:-1] >= v90) & (y[1:] < v90))[0]
            if len(f_idx):
                i0 = int(f_idx[0])
                i1_arr = np.where(y[i0:min(len(y), i0 + 5000)] <= v10)[0]
                if len(i1_arr):
                    fall_us = float(i1_arr[0]) * dt * 1e6

        all_edges = np.where(np.diff(above.astype(np.int8)) != 0)[0]
        burst_ms = (float(all_edges[-1] - all_edges[0]) * dt * 1000.0) if (len(all_edges) >= 2 and dt > 0) else None

        rises = np.where((~above[:-1]) & above[1:])[0]
        delay_s = float(rises[0] + 1) / sample_rate if (len(rises) and sample_rate > 0) else None
        if freq and delay_s:
            phase = (delay_s * freq * 360.0) % 360.0
            phase_txt = f"{phase:.1f}°"
        else:
            phase_txt = "---"
        delay_txt = f"{delay_s * 1e3:.3f}ms" if delay_s is not None else "---"

        return {
            "freq": freq,
            "vpp": pk_pk,
            "vmin": vmin,
            "vmax": vmax,
            "vmean": mean,
            "vrms": rms,
            "duty": pos_duty,
            "Period": f"{period_ms:.2f}ms" if period_ms else "---",
            "Freq.": f"{freq:.1f}Hz" if freq else "---",
            "RiseTime": f"{rise_us:.2f}us" if rise_us is not None else "---",
            "FallTime": f"{fall_us:.2f}us" if fall_us is not None else "---",
            "Delay": delay_txt,
            "+Duty": duty_txt,
            "-Duty": neg_txt,
            "+Width": f"{pos_w_ms:.2f}ms" if pos_w_ms else "---",
            "-Width": f"{neg_w_ms:.2f}ms" if neg_w_ms else "---",
            "BurstW.": f"{burst_ms:.2f}ms" if burst_ms else "---",
            "ROV": f"{rov:.1f}%",
            "FOV": f"{fov:.1f}%",
            "Phase": phase_txt,
            "PK-PK": format_voltage(pk_pk),
            "Amp.": format_voltage(amp),
            "High": format_voltage(high),
            "Low": format_voltage(low),
            "Max": format_voltage(vmax),
            "Min": format_voltage(vmin),
            "RMS": format_voltage(rms),
            "CRMS": format_voltage(crms),
            "Mean": format_voltage(mean),
            "CMean": format_voltage(cmean),
        }

    def _update_hud(self, stats):
        if not hasattr(self, "hud_text"):
            return
        active = list(getattr(self, "enabled_metrics", []) or [])
        if (not stats or not active) and not getattr(self, "_compare_result", None):
            self.hud_text.setHtml("")
            self._place_hud_overlay("")
            return
        vr = self.viewRange()
        self.hud_text.setPos(vr[0][0] + 0.015 * (vr[0][1] - vr[0][0]), vr[1][1] - 0.02 * (vr[1][1] - vr[1][0]))
        rows = []
        ordered = [name for name in _CHANNEL_NAMES if name in (stats or {})]
        ordered.extend(name for name in (stats or {}) if name not in ordered)
        for ch in ordered:
            metrics = stats[ch]
            if not isinstance(metrics, dict) or not active:
                continue
            if metrics.get("summary") or "vpp" not in metrics:
                if "vpp" not in metrics and "verdict" not in metrics:
                    continue
            if "verdict" in metrics:
                color = "#00E676" if metrics["verdict"] == "PASS" else "#FF5252"
                rows.append(
                    f"<span style='color:{color};font-weight:bold;'>{ch}</span> "
                    f"<span style='color:#E6EDF3;'>Match: <b>{metrics['duty']:.1f}%</b> | "
                    f"Err RMS: {format_voltage(metrics['vrms'])} | Max Dev: {format_voltage(metrics['vpp'])}</span>"
                )
                continue
            key = "MATH" if str(ch).startswith("MATH") else ch
            color = CH_COLORS.get(key, "#E6EDF3")
            items = [f"{name}:{metrics[name]}" for name in active if name in metrics]
            if items:
                extra = ""
                if metrics.get("confidence"):
                    extra = f" [{metrics['confidence']}]"
                if metrics.get("label"):
                    extra = f" {metrics['label']}{extra}"
                rows.append(
                    f"<span style='color:{color};font-weight:bold;'>{ch}{extra}</span> "
                    f"<span style='color:#E6EDF3;'>{' | '.join(items)}</span>"
                )
        if getattr(self, "_compare_result", None):
            rows.append(
                "<span style='color:#E040FB;font-weight:bold;'>"
                + format_compare_status(self._compare_result)
                + "</span>"
            )
        html = "<div style='font-family:monospace;font-size:11px;padding:3px;'>" + "<br>".join(rows) + "</div>"
        self.hud_text.setHtml(html)
        self._place_hud_overlay(html)

    def _place_hud_overlay(self, html=None):
        overlay = getattr(self, "hud_overlay", None)
        if overlay is None:
            return
        if html is None:
            html = overlay.text()
        if not html:
            overlay.hide()
            return
        if html == getattr(self, "_hud_overlay_html", None) and overlay.isVisible():
            return
        self._hud_overlay_html = html
        overlay.setText(html)
        margin = 8
        width = max(160, int(self.width()) - 2 * margin)
        overlay.setFixedWidth(width)
        overlay.adjustSize()
        overlay.move(margin, margin)
        overlay.show()
        overlay.raise_()

    def clear_plugin_overlay(self):
        for item in getattr(self, "plugin_labels", []):
            self.removeItem(item)
        self.plugin_labels = []

    def show_plugin_overlay(self, annotations, violations=None, sample_rate=1.0):
        """Draw plugin annotations. The plugin only described the marks."""
        self.clear_plugin_overlay()
        y_top = 4.0
        try:
            y_top = float(self.viewRange()[1][1]) - 0.2
        except Exception:
            pass
        rate = float(sample_rate or 1.0)
        for mark in annotations or []:
            start = float(mark.get("start") or 0) / rate
            color = mark.get("color") or "#58A6FF"
            tag = pg.TextItem(
                html=(
                    f"<div style='background:#0D1117;border:1px solid {color};color:{color};"
                    f"font-family:monospace;font-size:10px;padding:1px 4px;'>"
                    f"{mark.get('label') or ''}</div>"
                ),
                anchor=(0, 1),
            )
            tag.setPos(start, y_top)
            tag.setZValue(19)
            self.addItem(tag)
            self.plugin_labels.append(tag)
        for sample in violations or []:
            line = pg.InfiniteLine(
                pos=float(sample) / rate,
                angle=90,
                pen=pg.mkPen("#FF5252", width=1.4),
            )
            line.setZValue(18)
            self.addItem(line)
            self.plugin_labels.append(line)

    def decode_and_show_bus(self, traces, sample_rate, enabled_flags, probe_mults, timebase_us=200.0, pan_pct=0.0, proto="Off", baud=None):
        for label in self.can_labels:
            self.removeItem(label)
        self.can_labels = []
        if proto == "Off" or sample_rate <= 0:
            return []
        has_c1 = enabled_flags[0] and "CH1" in traces and len(traces["CH1"]) > 0
        has_c2 = enabled_flags[1] and "CH2" in traces and len(traces["CH2"]) > 0
        if not has_c1:
            return []
        y1 = apply_probe(traces["CH1"], probe_mults[0])
        if str(proto).startswith("CAN") and has_c2:
            y2 = apply_probe(traces["CH2"], probe_mults[1])
            n = min(len(y1), len(y2))
            y, is_diff = y1[:n] - y2[:n], True
        else:
            y, is_diff = y1, False

        dt = 1.0 / sample_rate
        y_win, _start, _dt = self._window(y, sample_rate, timebase_us, pan_pct)
        span = getattr(self, "_screen_span", (float(timebase_us) * 1e-6) * 10.0)
        y_win, t_win = self._zoom_slice_window(y_win, dt, span)
        step = max(1, len(y_win) // 10000)
        y_sub = y_win[::step]
        t_sub = t_win[::step] if len(t_win) else self._display_time(len(y_sub), dt, step, span)
        y_top = float(np.percentile(y_sub, 98)) + 0.35 if len(y_sub) else 4.0

        if str(proto).startswith("CAN"):
            frames = decode_can_trace(t_sub, y_sub, is_diff=is_diff, baud=baud)
            for fr in frames[:12]:
                hex_str = " ".join(f"{b:02X}" for b in fr["data"])
                col = "#00E676" if fr["crc_ok"] else "#FF5252"
                tag = pg.TextItem(
                    html=(
                        f"<div style='background:#0D1117;border:1px solid {col};color:{col};"
                        f"font-family:monospace;font-size:10px;padding:1px 4px;'>"
                        f"CAN 0x{fr['id']:03X} [{fr['dlc']}] {hex_str}</div>"
                    ),
                    anchor=(0, 1),
                )
                tag.setPos(fr["t_start"], y_top)
                tag.setZValue(18)
                self.addItem(tag)
                self.can_labels.append(tag)
            return frames

        if str(proto).startswith("LIN"):
            frames = decode_lin_trace(t_sub, y_sub, baud=baud)
            for fr in frames[:12]:
                hex_str = " ".join(f"{b:02X}" for b in fr["data"])
                col = "#00E5FF" if fr["cs_ok"] else "#FF5252"
                tag = pg.TextItem(
                    html=(
                        f"<div style='background:#0D1117;border:1px solid {col};color:{col};"
                        f"font-family:monospace;font-size:10px;padding:1px 4px;'>"
                        f"LIN ID:0x{fr['id']:02X} {hex_str}</div>"
                    ),
                    anchor=(0, 1),
                )
                tag.setPos(fr["t_start"], y_top)
                tag.setZValue(18)
                self.addItem(tag)
                self.can_labels.append(tag)
            return frames

        if str(proto).startswith("UART"):
            items = decode_uart_trace(t_sub, y_sub, baud=baud)
            for item in items[:20]:
                tag = pg.TextItem(
                    html=(
                        "<div style='background:#0D1117;border:1px solid #FFD600;color:#FFD600;"
                        "font-family:monospace;font-size:10px;padding:1px 3px;'>"
                        f"0x{item['val']:02X} '{item['ascii']}'</div>"
                    ),
                    anchor=(0, 1),
                )
                tag.setPos(item["t_start"], y_top)
                tag.setZValue(18)
                self.addItem(tag)
                self.can_labels.append(tag)
            return items
        return []


class GraphingMeterView(pg.PlotWidget):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setBackground("#0D1117")
        self.showGrid(x=True, y=True, alpha=0.25)
        self.setMinimumHeight(140)
        self.setLabel("left", "Meter Value")
        self.setLabel("bottom", "Elapsed Time (s)")
        self.setMenuEnabled(False)
        self.curve_mean = self.plot([], [], pen=pg.mkPen("#FFD600", width=2.0), name="Mean")
        self.curve_high = self.plot([], [], pen=pg.mkPen("#00E676", width=1.2, style=Qt.PenStyle.DashLine), name="High")
        self.curve_low = self.plot([], [], pen=pg.mkPen("#00E5FF", width=1.2, style=Qt.PenStyle.DashLine), name="Low")
        self.t_hist, self.v_mean, self.v_high, self.v_low = [], [], [], []
        self._t0 = None

    def reset_history(self):
        self.t_hist.clear()
        self.v_mean.clear()
        self.v_high.clear()
        self.v_low.clear()
        self._t0 = None
        self.curve_mean.setData([], [])
        self.curve_high.setData([], [])
        self.curve_low.setData([], [])

    def push_sample(self, now_s, metric_dict, param="Mean", window_s=30.0):
        if self._t0 is None:
            self._t0 = now_s
        elapsed = now_s - self._t0
        key = {"Mean": "vmean", "RMS": "vrms", "High": "vmax", "Low": "vmin", "Vpp": "vpp", "Duty %": "duty"}.get(param, "vmean")
        val = metric_dict.get(key, 0.0) or 0.0
        self.t_hist.append(elapsed)
        self.v_mean.append(val)
        self.v_high.append(metric_dict.get("vmax", val))
        self.v_low.append(metric_dict.get("vmin", val))
        while self.t_hist and (elapsed - self.t_hist[0]) > window_s:
            self.t_hist.pop(0)
            self.v_mean.pop(0)
            self.v_high.pop(0)
            self.v_low.pop(0)
        self.curve_mean.setData(self.t_hist, self.v_mean)
        self.curve_high.setData(self.t_hist, self.v_high)
        self.curve_low.setData(self.t_hist, self.v_low)
        return min(self.v_mean), max(self.v_mean), sum(self.v_mean) / len(self.v_mean), val
