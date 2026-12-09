from serial_decoders import decode_lin_trace, decode_uart_trace
from can_decoder import decode_can_trace
import os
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
        self._ref_data = None
        self.can_labels = []
        self.enabled_metrics = ["Mean", "High", "Low", "PK-PK", "RMS", "+Duty", "Freq.", "Period"]
        self.hud_text = pg.TextItem(anchor=(0, 0), fill=(13, 17, 23, 215), border=pg.mkPen("#30363D", width=1))
        self.hud_text.setZValue(20)
        self.addItem(self.hud_text)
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
        self._ref_data = None
        self.can_labels = []
        self.enabled_metrics = ["Mean", "High", "Low", "PK-PK", "RMS", "+Duty", "Freq.", "Period"]

    def save_reference_npz(self, path, meta=None):
        t, y = getattr(self, "_last_ch1", (None, None))
        if t is None or y is None or len(y) == 0:
            return False
        payload = {"t": t, "y": y}
        if isinstance(meta, dict):
            for k, v in meta.items():
                if v is not None:
                    payload[k] = str(v)
        np.savez_compressed(path, **payload)
        self.curves["REF"].setData(t, y)
        self._ref_data = (np.asarray(t, dtype=np.float64), np.asarray(y, dtype=np.float64))
        return True

    def load_reference_npz(self, path):
        data = np.load(path, allow_pickle=False)
        if "t" in data and "y" in data:
            rt, ry = np.asarray(data["t"], dtype=np.float64), np.asarray(data["y"], dtype=np.float64)
            self.curves["REF"].setData(rt, ry)
            self._ref_data = (rt, ry)
            meta = {k: str(data[k]) for k in data.files if k not in ("t", "y")}
            meta.setdefault("title", os.path.basename(path))
            meta.setdefault("notes", "Loaded known-good reference.")
            meta["_span_s"] = float(rt[-1] - rt[0]) if len(rt) > 1 else 0.0
            meta["_vmax"] = float(np.max(np.abs(ry))) if len(ry) > 0 else 1.0
            return meta
        return None
    def load_reference_npz(self, path):
        data = np.load(path, allow_pickle=False)
        if "t" in data and "y" in data:
            rt, ry = np.asarray(data["t"], dtype=np.float64), np.asarray(data["y"], dtype=np.float64)
            self.curves["REF"].setData(rt, ry)
            self._ref_data = (rt, ry)
            title = str(data["title"]) if "title" in data else os.path.basename(path)
            notes = str(data["notes"]) if "notes" in data else "Loaded known-good reference."
            return (title, notes)
        return None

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
            stats[name] = self._calc_metrics(y_win, sample_rate)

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

        if math_mode == "CH1 vs REF (Auto-Verify)" and "CH1" in scaled and getattr(self, "_last_ch1", (None, None))[0] is not None:
            t_vis, y_vis_ch1 = self._last_ch1
            vres = self._verify_against_ref(t_vis, y_vis_ch1)
            if vres is not None:
                diff, match_pct, rms_err, max_dev = vres
                self.curves["MATH"].setData(t_vis, diff)
                verdict = "PASS" if match_pct >= 88.0 else "FAIL"
                stats[f"VERIFY [{verdict}]"] = {
                    "freq": None, "vpp": max_dev, "vmin": float(np.min(diff)),
                    "vmax": float(np.max(diff)), "vrms": rms_err, "duty": match_pct, "verdict": verdict
                }

        self._update_hud(stats)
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


    def _verify_against_ref(self, t_live, y_live):
        if not getattr(self, "_ref_data", None) or len(y_live) < 16:
            return None
        rt, ry = self._ref_data
        if len(ry) < 16:
            return None
        t0_l, t0_r = t_live - t_live[0], rt - rt[0]
        y_ref_interp = np.interp(t0_l, t0_r, ry, left=ry[0], right=ry[-1])
        a = y_live - np.mean(y_live)
        b = y_ref_interp - np.mean(y_ref_interp)
        if np.std(a) > 1e-4 and np.std(b) > 1e-4:
            corr = np.fft.irfft(np.fft.rfft(a) * np.conj(np.fft.rfft(b)), n=len(a))
            shift = int(np.argmax(corr))
            if shift > len(a) // 2:
                shift -= len(a)
            if abs(shift) < len(a) // 3:
                y_ref_interp = np.roll(y_ref_interp, shift)
                self.curves["REF"].setData(t_live, y_ref_interp)
        diff = y_live - y_ref_interp
        span = max(0.1, float(np.percentile(y_ref_interp, 95) - np.percentile(y_ref_interp, 5)))
        rms_err = float(np.sqrt(np.mean(np.square(diff))))
        max_dev = float(np.max(np.abs(diff)))
        match_pct = max(0.0, min(100.0, 100.0 * (1.0 - (rms_err / span))))
        return diff, match_pct, rms_err, max_dev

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

        # Cycle-accurate CMean / CRMS
        cmean, crms = mean, rms
        edges = np.where(np.diff(above.astype(np.int8)) == 1)[0]
        if len(edges) >= 2 and edges[-1] > edges[0]:
            yc = y[edges[0]:edges[-1]]
            cmean = float(np.mean(yc))
            crms = float(np.sqrt(np.mean(np.square(yc))))

        # RiseTime (10%->90%) & FallTime (90%->10%)
        rise_us, fall_us = None, None
        if amp > 0.08 and dt > 0:
            v10, v90 = low + 0.1 * amp, low + 0.9 * amp
            r_idx = np.where((y[:-1] <= v10) & (y[1:] > v10))[0]
            if len(r_idx):
                i0 = r_idx[0]
                i1_arr = np.where(y[i0:min(len(y), i0 + 5000)] >= v90)[0]
                if len(i1_arr):
                    rise_us = float(i1_arr[0]) * dt * 1e6
            f_idx = np.where((y[:-1] >= v90) & (y[1:] < v90))[0]
            if len(f_idx):
                i0 = f_idx[0]
                i1_arr = np.where(y[i0:min(len(y), i0 + 5000)] <= v10)[0]
                if len(i1_arr):
                    fall_us = float(i1_arr[0]) * dt * 1e6

        # Burst width (first active edge to last active edge)
        all_edges = np.where(np.diff(above.astype(np.int8)) != 0)[0]
        burst_ms = (float(all_edges[-1] - all_edges[0]) * dt * 1000.0) if (len(all_edges) >= 2 and dt > 0) else None

        return {
            "freq": freq, "vpp": pk_pk, "vmin": vmin, "vmax": vmax, "vmean": mean, "vrms": rms, "duty": pos_duty,
            "Period": f"{period_ms:.2f}ms" if period_ms else "---",
            "Freq.": f"{freq:.1f}Hz" if freq else "---",
            "RiseTime": f"{rise_us:.2f}us" if rise_us is not None else "---",
            "FallTime": f"{fall_us:.2f}us" if fall_us is not None else "---",
            "+Duty": f"{pos_duty:.1f}%",
            "-Duty": f"{neg_duty:.1f}%",
            "+Width": f"{pos_w_ms:.2f}ms" if pos_w_ms else "---",
            "-Width": f"{neg_w_ms:.2f}ms" if neg_w_ms else "---",
            "BurstW.": f"{burst_ms:.2f}ms" if burst_ms else "---",
            "ROV": f"{rov:.1f}%",
            "FOV": f"{fov:.1f}%",
            "PK-PK": f"{pk_pk:.2f}V",
            "Amp.": f"{amp:.2f}V",
            "High": f"{high:.2f}V",
            "Low": f"{low:.2f}V",
            "Max": f"{vmax:.2f}V",
            "Min": f"{vmin:.2f}V",
            "RMS": f"{rms:.2f}V",
            "CRMS": f"{crms:.2f}V",
            "Mean": f"{mean:.2f}V",
            "CMean": f"{cmean:.2f}V",
        }

    def _update_hud(self, stats):
        if not hasattr(self, "hud_text"):
            return
        if not stats or not getattr(self, "enabled_metrics", None):
            self.hud_text.setHtml("")
            return
        vr = self.viewRange()
        self.hud_text.setPos(vr[0][0] + 0.015 * (vr[0][1] - vr[0][0]), vr[1][1] - 0.02 * (vr[1][1] - vr[1][0]))
        rows = []
        active_keys = self.enabled_metrics
        for ch, m in stats.items():
            if not isinstance(m, dict):
                continue
            if "verdict" in m:
                vcol = "#00E676" if m["verdict"] == "PASS" else "#FF5252"
                rows.append(
                    f"<span style='color:{vcol};font-weight:bold;'>{ch}</span> "
                    f"<span style='color:#E6EDF3;'>Match: <b>{m['duty']:.1f}%</b> | Err RMS: {m['vrms']:.2f} | Max Dev: {m['vpp']:.2f}</span>"
                )
                continue
            key = "MATH" if ch.startswith("MATH") else ch
            col = CH_COLORS.get(key, "#E6EDF3")
            items = [f"{k}:{m[k]}" for k in active_keys if k in m]
            if items:
                rows.append(f"<span style='color:{col};font-weight:bold;'>{ch}</span> <span style='color:#E6EDF3;'>{' | '.join(items)}</span>")
        self.hud_text.setHtml("<div style='font-family:monospace;font-size:11px;padding:3px;'>" + "<br>".join(rows) + "</div>")
    def _update_hud(self, stats):
        if not hasattr(self, "hud_text") or not stats:
            if hasattr(self, "hud_text"):
                self.hud_text.setHtml("")
            return
        vr = self.viewRange()
        self.hud_text.setPos(vr[0][0] + 0.015 * (vr[0][1] - vr[0][0]), vr[1][1] - 0.02 * (vr[1][1] - vr[1][0]))
        rows = []
        for ch, m in stats.items():
            if not isinstance(m, dict):
                continue
            if "verdict" in m:
                vcol = "#00E676" if m["verdict"] == "PASS" else "#FF5252"
                rows.append(
                    f"<span style='color:{vcol};font-weight:bold;'>{ch}</span> "
                    f"<span style='color:#E6EDF3;'>Match: <b>{m['duty']:.1f}%</b> | Err RMS: {m['vrms']:.2f} | Max Dev: {m['vpp']:.2f}</span>"
                )
                continue
            key = "MATH" if ch.startswith("MATH") else ch
            col = CH_COLORS.get(key, "#E6EDF3")
            f_str = f"{m['freq']:.1f}Hz" if m["freq"] else "---Hz"
            p_str = f"{m['period_ms']:.2f}ms" if m.get("period_ms") else "---ms"
            rows.append(
                f"<span style='color:{col};font-weight:bold;'>{ch}</span> "
                f"<span style='color:#E6EDF3;'>Mean:{m['vmean']:.2f} | High:{m['vmax']:.2f} | Low:{m['vmin']:.2f} | "
                f"Vpp:{m['vpp']:.2f} | RMS:{m['vrms']:.2f} | Duty:{m['duty']:.1f}% | {f_str} ({p_str})</span>"
            )
        self.hud_text.setHtml("<div style='font-family:monospace;font-size:11px;padding:3px;'>" + "<br>".join(rows) + "</div>")
    def decode_and_show_bus(self, traces, sample_rate, enabled_flags, probe_mults, timebase_us=200.0, pan_pct=0.0, proto="Off"):
        for lbl in getattr(self, "can_labels", []):
            self.removeItem(lbl)
        self.can_labels = []
        if proto == "Off" or sample_rate <= 0:
            return []
        has_c1 = enabled_flags[0] and "CH1" in traces and len(traces["CH1"]) > 0
        has_c2 = enabled_flags[1] and "CH2" in traces and len(traces["CH2"]) > 0
        if not has_c1:
            return []
        y1 = traces["CH1"].astype(np.float64) * (probe_mults[0] / 10.0)
        if proto.startswith("CAN") and has_c2:
            y2 = traces["CH2"].astype(np.float64) * (probe_mults[1] / 10.0)
            n = min(len(y1), len(y2))
            y, is_diff = y1[:n] - y2[:n], True
        else:
            y, is_diff = y1, False

        dt = 1.0 / sample_rate
        total_span_s = (timebase_us * 1e-6) * 10.0
        max_pts = min(len(y), max(64, int(total_span_s * sample_rate)))
        start_idx = int(round(pan_pct * max(0, len(y) - max_pts)))
        y_win = y[start_idx : start_idx + max_pts]
        step = max(1, len(y_win) // 10000)
        y_sub = y_win[::step]
        t_sub = (start_idx + np.arange(len(y_sub)) * step) * dt
        y_top = float(np.percentile(y_sub, 98)) + 0.35 if len(y_sub) else 4.0

        if proto.startswith("CAN"):
            frames = decode_can_trace(t_sub, y_sub, is_diff=is_diff)
            for fr in frames[:12]:
                hex_str = " ".join(f"{b:02X}" for b in fr["data"])
                col = "#00E676" if fr["crc_ok"] else "#FF5252"
                tag = pg.TextItem(
                    html=f"<div style='background:#0D1117;border:1px solid {col};color:{col};font-family:monospace;font-size:10px;padding:1px 4px;'>CAN 0x{fr['id']:03X} [{fr['dlc']}] {hex_str}</div>",
                    anchor=(0, 1),
                )
                tag.setPos(fr["t_start"], y_top); tag.setZValue(18); self.addItem(tag); self.can_labels.append(tag)
            return frames

        if proto.startswith("LIN"):
            frames = decode_lin_trace(t_sub, y_sub)
            for fr in frames[:12]:
                hex_str = " ".join(f"{b:02X}" for b in fr["data"])
                col = "#00E5FF" if fr["cs_ok"] else "#FF5252"
                tag = pg.TextItem(
                    html=f"<div style='background:#0D1117;border:1px solid {col};color:{col};font-family:monospace;font-size:10px;padding:1px 4px;'>LIN ID:0x{fr['id']:02X} {hex_str}</div>",
                    anchor=(0, 1),
                )
                tag.setPos(fr["t_start"], y_top); tag.setZValue(18); self.addItem(tag); self.can_labels.append(tag)
            return frames

        if proto.startswith("UART"):
            items = decode_uart_trace(t_sub, y_sub)
            for it in items[:20]:
                tag = pg.TextItem(
                    html=f"<div style='background:#0D1117;border:1px solid #FFD600;color:#FFD600;font-family:monospace;font-size:10px;padding:1px 3px;'>0x{it['val']:02X} '{it['ascii']}'</div>",
                    anchor=(0, 1),
                )
                tag.setPos(it["t_start"], y_top); tag.setZValue(18); self.addItem(tag); self.can_labels.append(tag)
            return items
        return []
    def _update_hud(self, stats):
        if not hasattr(self, "hud_text") or not stats:
            if hasattr(self, "hud_text"):
                self.hud_text.setHtml("")
            return
        vr = self.viewRange()
        self.hud_text.setPos(vr[0][0] + 0.015 * (vr[0][1] - vr[0][0]), vr[1][1] - 0.02 * (vr[1][1] - vr[1][0]))
        rows = []
        for ch, m in stats.items():
            if not isinstance(m, dict):
                continue
            if "verdict" in m:
                vcol = "#00E676" if m["verdict"] == "PASS" else "#FF5252"
                rows.append(
                    f"<span style='color:{vcol};font-weight:bold;'>{ch}</span> "
                    f"<span style='color:#E6EDF3;'>Match: <b>{m['duty']:.1f}%</b> | Err RMS: {m['vrms']:.2f} | Max Dev: {m['vpp']:.2f}</span>"
                )
                continue
            key = "MATH" if ch.startswith("MATH") else ch
            col = CH_COLORS.get(key, "#E6EDF3")
            f_str = f"{m['freq']:.1f} Hz" if m["freq"] else "--- Hz"
            rows.append(
                f"<span style='color:{col};font-weight:bold;'>{ch}</span> "
                f"<span style='color:#E6EDF3;'>Vpp:{m['vpp']:.2f} | Min:{m['vmin']:.2f} | Max:{m['vmax']:.2f} | "
                f"RMS:{m['vrms']:.2f} | Duty:{m['duty']:.1f}% | {f_str}</span>"
            )
        self.hud_text.setHtml("<div style='font-family:monospace;font-size:11px;padding:3px;'>" + "<br>".join(rows) + "</div>")


class GraphingMeterView(pg.PlotWidget):
    def __init__(self, parent=None):
        super().__init__(parent=parent)
        self.setBackground("#0D1117")
        self.showGrid(x=True, y=True, alpha=0.25)
        self.setMinimumHeight(145)
        self.setMaximumHeight(190)
        self.setLabel("left", "Meter Value")
        self.setLabel("bottom", "Elapsed Time (s)")
        self.setMenuEnabled(False)
        self.curve_mean = self.plot([], [], pen=pg.mkPen("#FFD600", width=2.0), name="Mean")
        self.curve_high = self.plot([], [], pen=pg.mkPen("#00E676", width=1.2, style=Qt.PenStyle.DashLine), name="High")
        self.curve_low = self.plot([], [], pen=pg.mkPen("#00E5FF", width=1.2, style=Qt.PenStyle.DashLine), name="Low")
        self.t_hist, self.v_mean, self.v_high, self.v_low = [], [], [], []
        self._t0 = None

    def reset_history(self):
        self.t_hist.clear(); self.v_mean.clear(); self.v_high.clear(); self.v_low.clear()
        self._t0 = None
        self.curve_mean.setData([], []); self.curve_high.setData([], []); self.curve_low.setData([], [])

    def push_sample(self, now_s, metric_dict, param="Mean", window_s=30.0):
        if self._t0 is None:
            self._t0 = now_s
        dt = now_s - self._t0
        val = metric_dict.get({"Mean": "vmean", "RMS": "vrms", "High": "vmax", "Low": "vmin", "Vpp": "vpp", "Duty %": "duty"}.get(param, "vmean"), 0.0)
        self.t_hist.append(dt)
        self.v_mean.append(val)
        self.v_high.append(metric_dict.get("vmax", val))
        self.v_low.append(metric_dict.get("vmin", val))
        while self.t_hist and (dt - self.t_hist[0]) > window_s:
            self.t_hist.pop(0); self.v_mean.pop(0); self.v_high.pop(0); self.v_low.pop(0)
        self.curve_mean.setData(self.t_hist, self.v_mean)
        self.curve_high.setData(self.t_hist, self.v_high)
        self.curve_low.setData(self.t_hist, self.v_low)
        return min(self.v_mean), max(self.v_mean), sum(self.v_mean) / len(self.v_mean), val
