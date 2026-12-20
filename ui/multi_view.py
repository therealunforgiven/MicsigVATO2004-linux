"""8-channel layouts and a detachable CH5–CH8 plot window."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QMainWindow, QVBoxLayout, QWidget

from app_icon import apply_window_icon
from waveform_view import CH_COLORS, _peak_indices, hires_bin_average

LAYOUT_OVERLAY = "Overlay"
LAYOUT_STACKED = "Stacked Lanes"
LAYOUT_SPLIT = "Split CH1–4 / CH5–8"
LAYOUT_MODES = (LAYOUT_OVERLAY, LAYOUT_STACKED, LAYOUT_SPLIT)

PRESET_SINGLE = "Single Screen"
PRESET_DUAL_CONTROLS = "Dual: Waveforms | Controls"
PRESET_DUAL_SPLIT = "Dual: CH1–4 | CH5–8"
LAYOUT_PRESETS = (PRESET_SINGLE, PRESET_DUAL_CONTROLS, PRESET_DUAL_SPLIT)

CHANNEL_NAMES = ("CH1", "CH2", "CH3", "CH4", "CH5", "CH6", "CH7", "CH8")


def _pen(name):
    return pg.mkPen(color=CH_COLORS.get(name, "#E6EDF3"), width=1.5)


def _display_xy(y, sample_rate, hires=False, bins=400):
    """Peak-detect or Hi-Res draw series. Raw samples stay with the caller."""
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    dt = 1.0 / sample_rate if sample_rate else 1e-6
    if y.size == 0:
        return np.zeros(0), y
    if hires:
        idx, y_out = hires_bin_average(y, bins)
    else:
        idx = _peak_indices(y, bins=max(2, int(bins) // 2))
        y_out = y[idx]
    t = np.asarray(idx, dtype=np.float64) * dt
    return t, y_out


class StackedLaneView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.plots = {}
        self.curves = {}
        for name in CHANNEL_NAMES:
            plot = pg.PlotWidget()
            plot.setBackground("#121417")
            plot.showGrid(x=True, y=True, alpha=0.2)
            plot.setLabel("left", name)
            plot.setMaximumHeight(110)
            plot.setMenuEnabled(False)
            curve = plot.plot([], [], pen=_pen(name), antialias=True)
            self.plots[name] = plot
            self.curves[name] = curve
            lay.addWidget(plot)

    def set_channel_visible(self, name, visible):
        plot = self.plots.get(name)
        if plot is not None:
            plot.setVisible(bool(visible))

    def draw_traces(self, traces, enabled, sample_rate, hires=False):
        for idx, name in enumerate(CHANNEL_NAMES):
            on = idx < len(enabled) and enabled[idx] and name in (traces or {})
            self.set_channel_visible(name, on)
            if not on:
                self.curves[name].setData([], [])
                continue
            t, y = _display_xy(traces[name], sample_rate, hires=hires)
            self.curves[name].setData(t, y)


class SplitBankView(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.low = pg.PlotWidget()
        self.high = pg.PlotWidget()
        for plot, title in ((self.low, "CH1–CH4"), (self.high, "CH5–CH8")):
            plot.setBackground("#121417")
            plot.showGrid(x=True, y=True, alpha=0.25)
            plot.setLabel("bottom", title)
            plot.setMenuEnabled(False)
            lay.addWidget(plot)
        self.curves = {}
        for name in CHANNEL_NAMES[:4]:
            self.curves[name] = self.low.plot([], [], pen=_pen(name), name=name, antialias=True)
        for name in CHANNEL_NAMES[4:]:
            self.curves[name] = self.high.plot([], [], pen=_pen(name), name=name, antialias=True)

    def draw_traces(self, traces, enabled, sample_rate, hires=False):
        for idx, name in enumerate(CHANNEL_NAMES):
            on = idx < len(enabled) and enabled[idx] and name in (traces or {})
            if not on:
                self.curves[name].setData([], [])
                continue
            t, y = _display_xy(traces[name], sample_rate, hires=hires)
            self.curves[name].setData(t, y)


class PopoutPlotWindow(QMainWindow):
    """Second plot surface that can sit on another monitor."""

    def __init__(self, title="CH5–CH8", channels=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        apply_window_icon(self)
        self.resize(900, 520)
        self.channels = tuple(channels or CHANNEL_NAMES[4:])
        self.plot = pg.PlotWidget()
        self.plot.setBackground("#121417")
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setMenuEnabled(False)
        self.setCentralWidget(self.plot)
        self.curves = {
            name: self.plot.plot([], [], pen=_pen(name), name=name, antialias=True)
            for name in self.channels
        }
        self._closed = False

    def draw_traces(self, traces, enabled, sample_rate, hires=False):
        if self._closed or not self.isVisible() or self.isMinimized():
            return False
        for name in self.channels:
            idx = int(name[2:]) - 1
            on = idx < len(enabled) and enabled[idx] and name in (traces or {})
            if not on:
                self.curves[name].setData([], [])
                continue
            t, y = _display_xy(traces[name], sample_rate, hires=hires)
            self.curves[name].setData(t, y)
        return True

    def closeEvent(self, event):
        self._closed = True
        super().closeEvent(event)
