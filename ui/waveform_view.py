import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, pyqtSignal

CH_COLORS = {
    "CH1": "#FFD600",
    "CH2": "#00E5FF",
    "CH3": "#FF4081",
    "CH4": "#69F0AE",
    "MATH": "#E040FB", "REF": "#8B949E",
}

class WaveformView(pg.PlotWidget):
    trigger_dragged = pyqtSignal(float)
    rulers_moved = pyqtSignal(float, float, float)

    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setBackground("#121417")
        self.showGrid(x=True, y=True, alpha=0.25)
        self.setLabel("bottom", "Time", units="s")
        self.setLabel("left", "Scaled Level", units="V/A")
        self.setMenuEnabled(False)

        self.curves = {}
        self.curves["REF"] = self.plot([], [], pen=pg.mkPen(color="#8B949E", width=1.4, style=Qt.PenStyle.DashLine), name="REF")
        self._last_ch1 = (None, None)
        for name, color in CH_COLORS.items():
            width = 2.0 if name == "MATH" else 1.6
            pen = pg.mkPen(color=color, width=width)
            self.curves[name] = self.plot([], [], pen=pen, name=name)

        self.trig_line = pg.InfiniteLine(
            pos=1.0,
            angle=0,
            movable=True,
            pen=pg.mkPen("#FF6D00", width=1.5, style=Qt.PenStyle.DashLine),
            label="TRIG {value:.2f}",
            labelOpts={"color": "#FF6D00", "position": 0.92},
        )
        self.trig_line.sigPositionChangeFinished.connect(self._on_trig_moved)
        self.addItem(self.trig_line)

        ruler_pen = pg.mkPen("#40C4FF", width=1.2, style=Qt.PenStyle.DotLine)
        self.t1_line = pg.InfiniteLine(pos=0.0005, angle=90, movable=True, pen=ruler_pen, label="T1")
        self.t2_line = pg.InfiniteLine(pos=0.0015, angle=90, movable=True, pen=ruler_pen, label="T2")
        self.v1_line = pg.InfiniteLine(pos=0.0, angle=0, movable=True, pen=ruler_pen, label="V1")
        self.v2_line = pg.InfiniteLine(pos=2.0, angle=0, movable=True, pen=ruler_pen, label="V2")

        for r in (self.t1_line, self.t2_line, self.v1_line, self.v2_line):
            r.sigPositionChanged.connect(self._emit_rulers)
            r.setVisible(False)
            self.addItem(r)

    def set_rulers_visible(self, visible):
        for r in (self.t1_line, self.t2_line, self.v1_line, self.v2_line):
            r.setVisible(visible)
        if visible:
            self._emit_rulers()


    def clear_reference(self):
        self.curves["REF"].setData([], [])

    def save_reference_npz(self, path):
        t, y = getattr(self, "_last_ch1", (None, None))
        if t is None or y is None or len(y) == 0:
            return False
        np.savez_compressed(path, t=t, y=y)
        self.curves["REF"].setData(t, y)
        return True

    def load_reference_npz(self, path):
        data = np.load(path)
        if "t" in data and "y" in data:
            self.curves["REF"].setData(data["t"], data["y"])
            return True
        return False

    def _emit_rulers(self):
        dv = abs(float(self.v2_line.value()) - float(self.v1_line.value()))
        dt = abs(float(self.t2_line.value()) - float(self.t1_line.value()))
        hz = (1.0 / dt) if dt > 1e-12 else 0.0
        self.rulers_moved.emit(dv, dt, hz)

    def _on_trig_moved(self):
        self.trigger_dragged.emit(float(self.trig_line.value()))

    def set_trigger_level(self, val):
        self.trig_line.blockSignals(True)
        self.trig_line.setValue(val)
        self.trig_line.blockSignals(False)

    def update_traces(self, traces, sample_rate, enabled_flags, probe_mults, math_mode='Off', lowpass=False, timebase_us=200.0):
        stats = {}
        dt = 1.0 / sample_rate if sample_rate > 0 else 2e-8
        scaled = {}

        for idx, name in enumerate(["CH1", "CH2", "CH3", "CH4"]):
            if name not in traces or len(traces[name]) == 0:
                self.curves[name].setData([], [])
                continue
            y = traces[name].astype(np.float64) * (probe_mults[idx] / 10.0)
            if lowpass and len(y) > 9:
                kernel = np.ones(9) / 9.0
                y = np.convolve(y, kernel, mode="same")
            scaled[name] = y

            if not enabled_flags[idx]:
                self.curves[name].setData([], [])
                continue

            total_span_s = (timebase_us * 1e-6) * 10.0
            max_pts = max(64, int(total_span_s * sample_rate)) if sample_rate > 0 else len(y)
            y_win = y[:min(len(y), max_pts)]
            step = max(1, len(y_win) // 4000)
            y_vis = y_win[::step]
            t = np.arange(len(y_vis)) * (dt * step)
            self.curves[name].setData(t, y_vis)
            if name == "CH1": self._last_ch1 = (t, y_vis)

            vpp = float(np.max(y) - np.min(y))
            freq = self._estimate_freq(y, sample_rate)
            stats[name] = (freq, vpp)

        if math_diff and "CH1" in scaled and "CH2" in scaled:
            n = min(len(scaled["CH1"]), len(scaled["CH2"]))
            ym = scaled["CH1"][:n] - scaled["CH2"][:n]
            step = max(1, n // 4000)
            ym_vis = ym[::step]
            tm = np.arange(len(ym_vis)) * (dt * step)
            self.curves["MATH"].setData(tm, ym_vis)
            stats["MATH (CH1-CH2)"] = (self._estimate_freq(ym, sample_rate), float(np.max(ym) - np.min(ym)))
        else:
            self.curves["MATH"].setData([], [])

        return stats

    def _estimate_freq(self, y, sample_rate):
        if len(y) < 32:
            return None
        mid = 0.5 * (float(np.max(y)) + float(np.min(y)))
        span = float(np.max(y)) - float(np.min(y))
        if span < 0.05:
            return None
        above = y > mid
        crossings = np.where((~above[:-1]) & above[1:])[0]
        if len(crossings) < 2:
            return None
        periods = np.diff(crossings)
        mean_period = float(np.mean(periods))
        return sample_rate / mean_period if mean_period > 0 else None
