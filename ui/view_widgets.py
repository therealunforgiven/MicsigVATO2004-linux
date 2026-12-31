"""Linked split panes and unlocked per-channel timebase lanes."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from channel_layout import apply_display_offset
from view_layer import (
    CHANNEL_NAMES,
    detail_window,
    format_ms_per_div,
    slice_samples,
    slice_time_window,
    span_seconds,
)
from waveform_view import CH_COLORS, _peak_indices

UNLOCKED_BADGE = "UNLOCKED TIME"


def _pen(name):
    return pg.mkPen(color=CH_COLORS.get(name, "#E6EDF3"), width=1.35)


def _draw_xy(t, y, bins=800):
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    t = np.asarray(t, dtype=np.float64).reshape(-1)
    n = min(len(t), len(y))
    t, y = t[:n], y[:n]
    if n == 0:
        return t, y
    if n <= bins * 2:
        return t, y
    idx = _peak_indices(y, bins)
    return t[idx], y[idx]


def _style_plot(plot, title):
    plot.setBackground("#121417")
    plot.showGrid(x=True, y=True, alpha=0.25)
    plot.setLabel("bottom", title)
    plot.setMenuEnabled(False)
    plot.getViewBox().setMouseEnabled(x=False, y=False)


class LinkedSplitView(QWidget):
    """Wide overview plus a time-locked zoomed detail pane."""

    detail_center_changed = pyqtSignal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.overview_label = QLabel("Overview")
        self.overview_label.setStyleSheet("color: #C9D1D9; font-weight: bold;")
        self.detail_label = QLabel("Detail")
        self.detail_label.setStyleSheet("color: #C9D1D9; font-weight: bold;")
        self.overview = pg.PlotWidget()
        self.detail = pg.PlotWidget()
        _style_plot(self.overview, "Overview time (s)")
        _style_plot(self.detail, "Detail time (s)")
        self.overview.setMinimumHeight(160)
        self.detail.setMinimumHeight(180)
        lay.addWidget(self.overview_label)
        lay.addWidget(self.overview, stretch=2)
        lay.addWidget(self.detail_label)
        lay.addWidget(self.detail, stretch=3)
        self.overview_curves = {}
        self.detail_curves = {}
        for name in CHANNEL_NAMES:
            self.overview_curves[name] = self.overview.plot([], [], pen=_pen(name), name=name)
            self.detail_curves[name] = self.detail.plot([], [], pen=_pen(name), name=name)
        self._region = pg.LinearRegionItem(values=(0.0, 0.01), movable=True, brush=(31, 111, 235, 50))
        self._region.setZValue(10)
        self.overview.addItem(self._region)
        self._region.sigRegionChangeFinished.connect(self._on_region)
        self._overview_span = (0.0, 0.01)
        self._updating_region = False
        self.overview.scene().sigMouseClicked.connect(self._on_overview_click)

    def _on_region(self):
        if self._updating_region:
            return
        t0, t1 = self._region.getRegion()
        center = 0.5 * (float(t0) + float(t1))
        o0, o1 = self._overview_span
        frac = 0.5 if o1 <= o0 else (center - o0) / (o1 - o0)
        self.detail_center_changed.emit(min(max(frac, 0.0), 1.0))

    def _on_overview_click(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.scenePos()
        if not self.overview.sceneBoundingRect().contains(pos):
            return
        mouse = self.overview.getViewBox().mapSceneToView(pos)
        o0, o1 = self._overview_span
        if o1 <= o0:
            return
        frac = (float(mouse.x()) - o0) / (o1 - o0)
        self.detail_center_changed.emit(min(max(frac, 0.0), 1.0))

    def draw_traces(
        self,
        traces,
        enabled,
        sample_rate,
        overview_ms,
        detail_ms,
        detail_center_frac=0.5,
        pan_frac=1.0,
        offsets=None,
        probe_mults=None,
    ):
        traces = traces or {}
        offsets = offsets or {}
        overview_span = span_seconds(overview_ms)
        detail_span = span_seconds(detail_ms)
        n = 0
        for name in CHANNEL_NAMES:
            if name in traces:
                n = max(n, len(np.asarray(traces[name]).reshape(-1)))
        t_over, _y, start, stop = slice_samples(
            np.zeros(max(n, 1)), sample_rate, overview_span, pan_frac=pan_frac
        )
        if len(t_over):
            o0, o1 = float(t_over[0]), float(t_over[-1])
        else:
            o0, o1 = 0.0, overview_span
        self._overview_span = (o0, o1)
        center = o0 + min(max(float(detail_center_frac), 0.0), 1.0) * max(o1 - o0, 1e-15)
        d0, d1 = detail_window(o0, o1, min(detail_span, max(o1 - o0, 1e-15)), center=center)
        self._updating_region = True
        self._region.setRegion((d0, d1))
        self._updating_region = False
        self.overview_label.setText(f"Overview  {format_ms_per_div(overview_ms)}")
        self.detail_label.setText(
            f"Detail  {format_ms_per_div(detail_ms)}   locked to overview  {d0 * 1e3:.3f}–{d1 * 1e3:.3f} ms"
        )
        y_over_all = []
        y_det_all = []
        for idx, name in enumerate(CHANNEL_NAMES):
            on = idx < len(enabled) and enabled[idx] and name in traces
            if not on:
                self.overview_curves[name].setData([], [])
                self.detail_curves[name].setData([], [])
                continue
            raw = np.asarray(traces[name], dtype=np.float64).reshape(-1)
            probe = 1.0
            if probe_mults is not None and idx < len(probe_mults):
                probe = float(probe_mults[idx])
            y = raw * probe
            t_full = np.arange(len(y), dtype=np.float64) / float(sample_rate or 1.0)
            t_o, y_o = slice_time_window(t_full, y, o0, o1)
            t_d, y_d = slice_time_window(t_full, y, d0, d1)
            offset = float(offsets.get(name, 0.0) or 0.0)
            y_o = apply_display_offset(y_o, offset)
            y_d = apply_display_offset(y_d, offset)
            td, yd = _draw_xy(t_o, y_o)
            self.overview_curves[name].setData(td, yd)
            td, yd = _draw_xy(t_d, y_d)
            self.detail_curves[name].setData(td, yd)
            if len(y_o):
                y_over_all.append(y_o)
            if len(y_d):
                y_det_all.append(y_d)
        self.overview.setXRange(o0, o1, padding=0)
        self.detail.setXRange(d0, d1, padding=0)
        self._fit_y(self.overview, y_over_all)
        self._fit_y(self.detail, y_det_all)
        return {"overview": (o0, o1), "detail": (d0, d1), "start": start, "stop": stop}

    def _fit_y(self, plot, chunks):
        if not chunks:
            plot.setYRange(-4.0, 4.0, padding=0)
            return
        samples = np.concatenate(chunks)
        lo = float(np.min(samples))
        hi = float(np.max(samples))
        if not np.isfinite(lo) or not np.isfinite(hi) or hi <= lo:
            plot.setYRange(-4.0, 4.0, padding=0)
            return
        pad = 0.08 * max(hi - lo, 0.1)
        plot.setYRange(lo - pad, hi + pad, padding=0)


class UnlockedLaneView(QWidget):
    """One time axis per channel. Each lane slices its own ms/div window."""

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        badge_row = QHBoxLayout()
        self.badge = QLabel(UNLOCKED_BADGE)
        self.badge.setObjectName("unlockedTimeBadge")
        self.badge.setStyleSheet(
            "background: #9E6A03; color: #FFF8C5; font-weight: bold; "
            "padding: 3px 8px; border-radius: 4px;"
        )
        self.badge.setToolTip(
            "Each channel has its own ms/div window. Do not read phase or delay "
            "between channels while this badge is showing."
        )
        badge_row.addWidget(self.badge)
        self.note = QLabel("Channel times are independent. Compare timing only after clicking All.")
        self.note.setStyleSheet("color: #E3B341;")
        badge_row.addWidget(self.note, stretch=1)
        lay.addLayout(badge_row)
        self.plots = {}
        self.curves = {}
        self.labels = {}
        self._wraps = {}
        for name in CHANNEL_NAMES:
            wrap = QWidget()
            wrap_lay = QVBoxLayout(wrap)
            wrap_lay.setContentsMargins(0, 0, 0, 0)
            wrap_lay.setSpacing(0)
            label = QLabel(name)
            label.setStyleSheet(f"color: {CH_COLORS.get(name, '#E6EDF3')}; font-weight: bold;")
            plot = pg.PlotWidget()
            _style_plot(plot, f"{name} time (s)")
            plot.setMaximumHeight(120)
            curve = plot.plot([], [], pen=_pen(name), antialias=False)
            wrap_lay.addWidget(label)
            wrap_lay.addWidget(plot)
            self.plots[name] = plot
            self.curves[name] = curve
            self.labels[name] = label
            lay.addWidget(wrap)
            self._wraps[name] = wrap

    def set_channel_visible(self, name, visible):
        wrap = self._wraps.get(name)
        if wrap is not None:
            wrap.setVisible(bool(visible))

    def draw_traces(
        self,
        traces,
        enabled,
        sample_rate,
        channel_ms,
        pan_frac=1.0,
        offsets=None,
        probe_mults=None,
    ):
        traces = traces or {}
        offsets = offsets or {}
        channel_ms = channel_ms or {}
        windows = {}
        for idx, name in enumerate(CHANNEL_NAMES):
            on = idx < len(enabled) and enabled[idx] and name in traces
            self.set_channel_visible(name, on)
            if not on:
                self.curves[name].setData([], [])
                continue
            raw = np.asarray(traces[name], dtype=np.float64).reshape(-1)
            probe = 1.0
            if probe_mults is not None and idx < len(probe_mults):
                probe = float(probe_mults[idx])
            y = raw * probe
            ms = float(channel_ms.get(name, 1.0) or 1.0)
            t, sl, start, stop = slice_samples(y, sample_rate, span_seconds(ms), pan_frac=pan_frac)
            sl = apply_display_offset(sl, float(offsets.get(name, 0.0) or 0.0))
            td, yd = _draw_xy(t, sl)
            self.curves[name].setData(td, yd)
            if len(t):
                self.plots[name].setXRange(float(t[0]), float(t[-1]), padding=0)
            if len(sl):
                lo, hi = float(np.min(sl)), float(np.max(sl))
                pad = 0.1 * max(hi - lo, 0.1)
                self.plots[name].setYRange(lo - pad, hi + pad, padding=0)
            stamp = format_ms_per_div(ms)
            self.labels[name].setText(f"{name}   {stamp}   {UNLOCKED_BADGE}")
            windows[name] = {"t": t, "y": sl, "start": start, "stop": stop, "ms_per_div": ms}
        return windows
