"""PyQtGraph waveform view: probes, math, rulers, reference overlay, and decoders."""

from __future__ import annotations

import os

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, pyqtSignal

from can_decoder import decode_can_trace
from reference_math import (
    apply_probe,
    compare_waveforms,
    format_voltage,
    format_voltage_ticks,
    load_reference_arrays,
    voltage_axis_unit,
)
from serial_decoders import decode_lin_trace, decode_uart_trace

CH_COLORS = {
    "CH1": "#FFD600",
    "CH2": "#00E5FF",
    "CH3": "#FF4081",
    "CH4": "#69F0AE",
    "MATH": "#E040FB",
    "REF": "#8B949E",
}

_CHANNEL_NAMES = ("CH1", "CH2", "CH3", "CH4")


class LevelAxis(pg.AxisItem):
    """Y axis that labels a millivolt grid in mV instead of rounding it to 0.00 V."""

    def __init__(self, orientation="left", **kwargs):
        super().__init__(orientation=orientation, **kwargs)
        self.display_unit = "V/A"

    def tickStrings(self, values, scale, spacing):
        step = abs(float(spacing)) if spacing else 0.0
        # Millivolt windows are scaled in tickStrings. A finer-than-10 mV step
        # on a volt-scale offset (5 mV/div around 12 V) still needs the extra
        # decimals; two places would hide that step.
        if self.display_unit == "mV" or 0.0 < step < 0.01:
            return format_voltage_ticks(values, spacing, millivolts=self.display_unit == "mV")
        return super().tickStrings(values, scale, spacing)


class WaveformView(pg.PlotWidget):
    trigger_dragged = pyqtSignal(float)
    rulers_moved = pyqtSignal(float, float, float)

    def __init__(self, parent=None):
        super().__init__(parent=parent, axisItems={"left": LevelAxis("left")})
        self.setBackground("#121417")
        self.showGrid(x=True, y=True, alpha=0.25)
        self.setLabel("bottom", "Time", units="s")
        self.setLabel("left", "Scaled Level", units="V/A")
        self._y_spacing = None
        self.setMenuEnabled(False)

        self.curves = {}
        for name, color in CH_COLORS.items():
            if name == "REF":
                pen = pg.mkPen(color=color, width=1.4, style=Qt.PenStyle.DashLine)
            else:
                pen = pg.mkPen(color=color, width=2.0 if name == "MATH" else 1.6)
            self.curves[name] = self.plot([], [], pen=pen, name=name)

        self._last_ch1 = (None, None)
        self._ref_data = None
        self._ref_meta = None
        self.can_labels = []
        self.enabled_metrics = ["Mean", "High", "Low", "PK-PK", "RMS", "+Duty", "Freq.", "Period"]
        self._export = {}

        self.hud_text = pg.TextItem(anchor=(0, 0), fill=(13, 17, 23, 215), border=pg.mkPen("#30363D", width=1))
        self.hud_text.setZValue(20)
        # Keep the readout out of auto-range. Its anchor sits on the current
        # view edge, and including it makes the range grow on every frame.
        self.getViewBox().addItem(self.hud_text, ignoreBounds=True)

        self.trig_line = pg.InfiniteLine(
            pos=1.0,
            angle=0,
            movable=True,
            pen=pg.mkPen("#FF6D00", width=1.5, style=Qt.PenStyle.DashLine),
            label="TRIG {value:.2f}",
            labelOpts={"color": "#FF6D00", "position": 0.92},
        )
        self.trig_line.sigPositionChanged.connect(self._refresh_trigger_label)
        self.trig_line.sigPositionChangeFinished.connect(self._on_trig_moved)
        self.addItem(self.trig_line)

        ruler_pen = pg.mkPen("#40C4FF", width=1.2, style=Qt.PenStyle.DotLine)
        self.t1_line = pg.InfiniteLine(pos=0.0005, angle=90, movable=True, pen=ruler_pen, label="T1")
        self.t2_line = pg.InfiniteLine(pos=0.0015, angle=90, movable=True, pen=ruler_pen, label="T2")
        self.v1_line = pg.InfiniteLine(pos=0.0, angle=0, movable=True, pen=ruler_pen, label="V1")
        self.v2_line = pg.InfiniteLine(pos=2.0, angle=0, movable=True, pen=ruler_pen, label="V2")
        for ruler in (self.t1_line, self.t2_line, self.v1_line, self.v2_line):
            ruler.sigPositionChanged.connect(self._emit_rulers)
            ruler.setVisible(False)
            self.addItem(ruler)

    def set_rulers_visible(self, visible):
        for ruler in (self.t1_line, self.t2_line, self.v1_line, self.v2_line):
            ruler.setVisible(visible)
        if visible:
            self._emit_rulers()

    def clear_reference(self):
        self.curves["REF"].setData([], [])
        self._ref_data = None
        self._ref_meta = None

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
        self.curves["REF"].setData(payload["t"], payload["y"])
        self._ref_data = (payload["t"], payload["y"])
        self._ref_meta = {k: str(v) for k, v in (meta or {}).items()}
        return True

    def load_reference_npz(self, path):
        loaded = load_reference_arrays(path)
        if not loaded:
            return None
        t, y, meta = loaded
        self.curves["REF"].setData(t, y)
        self._ref_data = (t, y)
        self._ref_meta = meta
        meta.setdefault("title", os.path.basename(path))
        return meta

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
        self._refresh_trigger_label()

    def _configure_y_axis(self, y0, y1):
        axis = self.getAxis("left")
        unit = voltage_axis_unit(y0, y1)
        axis.display_unit = unit
        if unit == "mV":
            # PyQtGraph would otherwise prefix V/A and draw the title as mV/A.
            axis.enableAutoSIPrefix(False)
            axis.autoSIPrefixScale = 1.0
            axis.setScale(1.0)
            axis.setLabel("Scaled Level", units="mV", unitPrefix="")
        else:
            axis.enableAutoSIPrefix(True)
            axis.setScale(1.0)
            axis.setLabel("Scaled Level", units="V/A", unitPrefix="")

    def _refresh_trigger_label(self, *_args):
        label = getattr(getattr(self, "trig_line", None), "label", None)
        if label is None:
            return
        text = format_voltage(float(self.trig_line.value()), getattr(self, "_y_spacing", None))
        label.setText("TRIG " + text)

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
        data_span = float(t[-1] - t[0]) if count > 1 else 0.0
        pad = max(0.0, (float(span) - data_span) / 2.0)
        return t + pad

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
        self._configure_y_axis(y0, y1)
        self.setXRange(0.0, span, padding=0)
        self.setYRange(y0, y1, padding=0)
        if self.getAxis("left").display_unit == "mV":
            # setYRange must not put the SI prefix back on a millivolt grid.
            axis = self.getAxis("left")
            axis.autoSIPrefix = False
            axis.autoSIPrefixScale = 1.0
            axis.labelUnitPrefix = ""
            axis._updateLabel()
        self._y_spacing = abs(y1 - y0) / 8.0
        self._refresh_trigger_label()

    def update_traces(self, traces, sample_rate, enabled_flags, probe_mults, math_mode="Off", lowpass=False, timebase_us=200.0, pan_pct=0.0, volts_per_div=1.0, lock_vertical=False):
        stats = {}
        scaled = {}
        export = {}
        dt = 1.0 / sample_rate if sample_rate > 0 else 2e-8
        span = max((float(timebase_us) * 1e-6) * 10.0, 1e-9)
        self._screen_span = span
        self._channel_windows = {}
        view = self.getViewBox()
        view.enableAutoRange(x=False, y=False)

        for idx, name in enumerate(_CHANNEL_NAMES):
            if name not in traces or len(traces[name]) == 0:
                self.curves[name].setData([], [])
                continue
            y = apply_probe(traces[name], probe_mults[idx])
            if lowpass and len(y) > 9:
                kernel = np.ones(9) / 9.0
                y = np.convolve(y, kernel, mode="same")
            scaled[name] = y
            if not enabled_flags[idx]:
                self.curves[name].setData([], [])
                continue

            y_win, _start, dt = self._window(y, sample_rate, timebase_us, pan_pct)
            self._channel_windows[name] = y_win
            step = max(1, len(y_win) // 4000)
            y_vis = y_win[::step]
            t = self._display_time(len(y_vis), dt, step, span)
            self.curves[name].setData(t, y_vis)
            export[name] = (t, y_vis)
            if name == "CH1":
                self._last_ch1 = (t, y_vis)
            stats[name] = self._calc_metrics(y_win, sample_rate)

        math_trace = self._math_trace(scaled, math_mode, sample_rate, timebase_us, pan_pct)
        if math_trace is None:
            if math_mode != "CH1 vs REF (Auto-Verify)":
                self.curves["MATH"].setData([], [])
        else:
            t_m, y_m, y_full = math_trace
            self.curves["MATH"].setData(t_m, y_m)
            export["MATH"] = (t_m, y_m)
            stats["MATH"] = self._calc_metrics(y_full, sample_rate)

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
        y_lock = [np.asarray(window, dtype=np.float64) for window in self._channel_windows.values() if len(window)]
        if not lock_vertical:
            _ref_x, ref_y = self.curves["REF"].getData()
            if ref_y is not None and len(ref_y):
                y_lock.append(np.asarray(ref_y, dtype=np.float64))
        self.apply_display_scale(
            span, volts_per_div,
            np.concatenate(y_lock) if y_lock else None,
            lock_vertical=lock_vertical,
        )
        self._update_hud(stats)
        return stats

    def _math_trace(self, scaled, math_mode, sample_rate, timebase_us, pan_pct):
        if math_mode in ("Off", "CH1 vs REF (Auto-Verify)"):
            return None
        if math_mode == "Invert CH2 (-CH2)":
            if "CH2" not in scaled:
                return None
            y = -scaled["CH2"]
        elif math_mode == "CH1 Duty Cycle %":
            if "CH1" not in scaled:
                return None
            src = scaled["CH1"]
            low = float(np.percentile(src, 5))
            high = float(np.percentile(src, 95))
            mid = 0.5 * (high + low)
            y = np.where(src >= mid, 100.0, 0.0) if (high - low) > 0.05 else np.zeros_like(src)
        else:
            if "CH1" not in scaled or "CH2" not in scaled:
                return None
            n = min(len(scaled["CH1"]), len(scaled["CH2"]))
            a = scaled["CH1"][:n]
            b = scaled["CH2"][:n]
            if math_mode.startswith("CH1 - CH2"):
                y = a - b
            elif math_mode.startswith("CH1 + CH2"):
                y = a + b
            elif math_mode.startswith("CH1 * CH2"):
                y = a * b
            else:
                return None
        y_win, _start, dt = self._window(y, sample_rate, timebase_us, pan_pct)
        step = max(1, len(y_win) // 4000)
        y_vis = y_win[::step]
        span = getattr(self, "_screen_span", (float(timebase_us) * 1e-6) * 10.0)
        t = self._display_time(len(y_vis), dt, step, span)
        return t, y_vis, y_win

    def _estimate_freq(self, y, sample_rate):
        if len(y) < 32 or sample_rate <= 0:
            return None
        mid = 0.5 * (float(np.max(y)) + float(np.min(y)))
        span = float(np.max(y)) - float(np.min(y))
        if span < 0.05:
            return None
        above = y > mid
        crossings = np.where((~above[:-1]) & above[1:])[0]
        if len(crossings) < 2:
            return None
        mean_period = float(np.mean(np.diff(crossings)))
        return sample_rate / mean_period if mean_period > 0 else None

    def _verify_against_ref(self, t_live, y_live):
        if not self._ref_data or len(y_live) < 16:
            return None
        rt, ry = self._ref_data
        result = compare_waveforms(t_live, y_live, rt, ry)
        if result is None:
            return None
        self.curves["REF"].setData(t_live, result["aligned_ref"])
        return result["diff"], result["match_pct"], result["rms_err"], result["max_dev"]

    def _calc_metrics(self, y, sample_rate):
        if len(y) < 4:
            return {}
        dt = (1.0 / sample_rate) if sample_rate > 0 else 0.0
        vmin = float(np.min(y))
        vmax = float(np.max(y))
        low = float(np.percentile(y, 5))
        high = float(np.percentile(y, 95))
        amp = max(0.0, high - low)
        pk_pk = max(0.0, vmax - vmin)
        mean = float(np.mean(y))
        rms = float(np.sqrt(np.mean(np.square(y))))
        rov = (100.0 * max(0.0, vmax - high) / amp) if amp > 0.05 else 0.0
        fov = (100.0 * max(0.0, low - vmin) / amp) if amp > 0.05 else 0.0

        mid = 0.5 * (high + low)
        above = y > mid
        pos_duty = (100.0 * float(np.mean(above))) if amp > 0.08 else 0.0
        neg_duty = (100.0 - pos_duty) if amp > 0.08 else 0.0
        freq = self._estimate_freq(y, sample_rate)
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
            "+Duty": f"{pos_duty:.1f}%",
            "-Duty": f"{neg_duty:.1f}%",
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
        if not stats or not active:
            self.hud_text.setHtml("")
            return
        vr = self.viewRange()
        self.hud_text.setPos(vr[0][0] + 0.015 * (vr[0][1] - vr[0][0]), vr[1][1] - 0.02 * (vr[1][1] - vr[1][0]))
        rows = []
        for ch, metrics in stats.items():
            if not isinstance(metrics, dict):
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
                rows.append(
                    f"<span style='color:{color};font-weight:bold;'>{ch}</span> "
                    f"<span style='color:#E6EDF3;'>{' | '.join(items)}</span>"
                )
        self.hud_text.setHtml(
            "<div style='font-family:monospace;font-size:11px;padding:3px;'>" + "<br>".join(rows) + "</div>"
        )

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
        step = max(1, len(y_win) // 10000)
        y_sub = y_win[::step]
        span = getattr(self, "_screen_span", (float(timebase_us) * 1e-6) * 10.0)
        t_sub = self._display_time(len(y_sub), dt, step, span)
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
