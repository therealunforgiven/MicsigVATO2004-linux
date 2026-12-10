import tempfile
import os, sys, time
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QMainWindow, QPushButton, QVBoxLayout, QWidget,
)
from presets import GUIDED_PRESETS, PROBE_SCALES
from scope_backend import ScopeWorker
from simulator import SimulatorWorker
from waveform_view import CH_COLORS, WaveformView

class OscilloscopeWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Car & Computer Electric — Diagnostic Oscilloscope Suite (V2)")
        self.resize(1360, 820)
        self.setStyleSheet("""
            QMainWindow, QWidget { background-color: #181B20; color: #E6EDF3; font-size: 13px; }
            QGroupBox { border: 1px solid #30363D; border-radius: 6px; margin-top: 8px; padding-top: 10px; font-weight: bold; }
            QPushButton { background-color: #21262D; border: 1px solid #30363D; border-radius: 5px; padding: 6px 10px; }
            QPushButton:hover { background-color: #30363D; }
            QPushButton#runBtn { background-color: #1F6FEB; border-color: #388BFD; font-weight: bold; }
            QPushButton#stopBtn { background-color: #DA3633; border-color: #F85149; font-weight: bold; }
            QComboBox, QDoubleSpinBox { background-color: #0D1117; border: 1px solid #30363D; border-radius: 4px; padding: 4px; }
        """)
        self.usb_worker = ScopeWorker()
        self.sim_worker = SimulatorWorker()
        for w in (self.usb_worker, self.sim_worker):
            w.frame_ready.connect(self.on_frame)
            w.status_changed.connect(self.on_status)
            w.error_occurred.connect(self.on_error)

        central = QWidget(); self.setCentralWidget(central); root = QHBoxLayout(central)
        left = QVBoxLayout()
        self.view = WaveformView()
        self.view.trigger_dragged.connect(self.on_trigger_line_dragged)
        self.view.rulers_moved.connect(self.on_rulers_moved)
        left.addWidget(self.view, stretch=1)

        self.ruler_label = QLabel("Rulers: Off (Toggle 'Show Dual Rulers' on right)")
        self.ruler_label.setStyleSheet("padding: 5px; background: #121820; color: #40C4FF; border-radius: 4px; font-family: monospace;")
        left.addWidget(self.ruler_label)

        self.guide_label = QLabel("Guide: Select a Preset or press Run.")
        self.guide_label.setStyleSheet("padding: 5px; background: #161B22; color: #A5D6FF; border-radius: 4px;")
        left.addWidget(self.guide_label)

        self.readout_label = QLabel("Ready — Select Live USB or Simulator and press Run")
        self.readout_label.setStyleSheet("padding: 6px; background: #0D1117; border-radius: 4px; font-family: monospace;")
        left.addWidget(self.readout_label)
        self.can_lbl = QLabel("Serial Bus Decoder: Off (select CAN, LIN, or UART under Analysis & Math)"); self.can_lbl.setStyleSheet("background: #0D1117; border: 1px solid #30363D; padding: 5px; font-family: monospace; color: #8B949E;"); left.addWidget(self.can_lbl)
        root.addLayout(left, stretch=4)

        right = QVBoxLayout()
        src_box = QGroupBox("Hardware / Guided Presets"); src_lay = QVBoxLayout(src_box)
        hw_row = QHBoxLayout(); hw_row.addWidget(QLabel("Input:"))
        self.hw_cb = QComboBox(); self.hw_cb.addItems(["Micsig VTO2004 (Live USB)", "Automotive / HVAC Simulator"])
        self.hw_cb.currentIndexChanged.connect(self.on_hw_changed)
        hw_row.addWidget(self.hw_cb); src_lay.addLayout(hw_row)

        pre_row = QHBoxLayout(); pre_row.addWidget(QLabel("Preset:"))
        self.preset_cb = QComboBox(); self.preset_cb.addItems(list(GUIDED_PRESETS.keys()))
        self.preset_cb.currentTextChanged.connect(self.apply_preset)
        pre_row.addWidget(self.preset_cb); src_lay.addLayout(pre_row)
        right.addWidget(src_box)

        acq_box = QGroupBox("Acquisition"); acq_lay = QVBoxLayout(acq_box)
        btn_row = QHBoxLayout()
        self.run_btn = QPushButton("Run"); self.run_btn.setObjectName("runBtn"); self.run_btn.clicked.connect(self.start_acq)
        self.stop_btn = QPushButton("Stop"); self.stop_btn.setObjectName("stopBtn"); self.stop_btn.clicked.connect(self.stop_acq)
        btn_row.addWidget(self.run_btn); btn_row.addWidget(self.stop_btn); acq_lay.addLayout(btn_row)
        tb_row = QHBoxLayout(); tb_row.addWidget(QLabel("Timebase:"))
        self.tb_cb = QComboBox()
        self.tb_cb.addItems(["1 us/div", "2 us/div", "10 us/div", "20 us/div", "50 us/div", "100 us/div", "200 us/div", "1 ms/div", "2 ms/div", "5 ms/div", "10 ms/div", "20 ms/div", "50 ms/div", "100 ms/div"])
        self.tb_cb.setCurrentText("1 ms/div"); self.tb_cb.currentTextChanged.connect(self.push_settings)
        tb_row.addWidget(self.tb_cb); acq_lay.addLayout(tb_row)
        buf_row = QHBoxLayout(); buf_row.addWidget(QLabel("Ring Buffer:"))
        self.buf_cb = QComboBox()
        self.buf_cb.addItems(["100k (Live Frame)", "1M (10x Disk/RAM)", "5M (50x Disk/RAM)"])
        self.buf_cb.setCurrentText("1M (10x Disk/RAM)")
        self.buf_clr_btn = QPushButton("Clear")
        self.buf_cb.currentTextChanged.connect(self._reset_ring_buffer)
        self.buf_clr_btn.clicked.connect(self._reset_ring_buffer)
        buf_row.addWidget(self.buf_cb); buf_row.addWidget(self.buf_clr_btn)
        acq_lay.addLayout(buf_row)
        self.save_btn = QPushButton("Save Screenshot (.png)"); self.save_btn.clicked.connect(self.save_png)
        acq_lay.addWidget(self.save_btn); right.addWidget(acq_box)
        trig_box = QGroupBox("Trigger"); trig_lay = QVBoxLayout(trig_box)
        for lbl_txt, attr, items in [
            ("Mode:", "mode_cb", ["No Trigger (Free-Run)", "Auto", "Normal", "Single"]),
            ("Source:", "src_cb", ["CH1", "CH2", "CH3", "CH4"]),
            ("Edge:", "edge_cb", ["Rising (r)", "Falling (f)", "Either (e)"]),
        ]:
            r = QHBoxLayout(); r.addWidget(QLabel(lbl_txt))
            cb = QComboBox(); cb.addItems(items); cb.currentIndexChanged.connect(self.push_settings)
            setattr(self, attr, cb); r.addWidget(cb); trig_lay.addLayout(r)

        lvl_row = QHBoxLayout(); lvl_row.addWidget(QLabel("Level:"))
        self.lvl_spin = QDoubleSpinBox(); self.lvl_spin.setRange(-500.0, 500.0)
        self.lvl_spin.setSingleStep(0.2); self.lvl_spin.setValue(1.0)
        self.lvl_spin.valueChanged.connect(self.on_level_spin)
        lvl_row.addWidget(self.lvl_spin); trig_lay.addLayout(lvl_row); right.addWidget(trig_box)

        tools_box = QGroupBox("Analysis & Math"); tools_lay = QVBoxLayout(tools_box)
        self.rulers_chk = QCheckBox("Show Dual Rulers (ΔV / Δt / Hz)")
        self.rulers_chk.stateChanged.connect(self.on_toggle_rulers); tools_lay.addWidget(self.rulers_chk)
        self.math_cb = QComboBox()
        self.math_cb.addItems(["Off", "CH1 - CH2 (Diff)", "CH1 + CH2 (Sum)", "CH1 * CH2 (Power W)", "Invert CH2 (-CH2)", "CH1 Duty Cycle %", "CH1 vs REF (Auto-Verify)"])
        tools_lay.addWidget(self.math_cb)
        chk_row = QHBoxLayout()
        self.lp_chk = QCheckBox("Low-Pass Filter")
        self.bus_cb = QComboBox()
        self.bus_cb.addItems(["Bus: Off", "CAN (500k/250k/125k)", "LIN (19.2k/10.4k/9.6k)", "UART (8N1 Auto)"])
        self.bus_cb.setStyleSheet("color: #00E676; font-weight: bold;")
        chk_row.addWidget(self.lp_chk)
        chk_row.addWidget(self.bus_cb)
        tools_lay.addLayout(chk_row)
        ref_row = QHBoxLayout()
        self.save_ref_btn = QPushButton("Save Ref (.npz)"); self.save_ref_btn.clicked.connect(self.save_ref_dialog)
        self.load_ref_btn = QPushButton("Load Ref (.npz)"); self.load_ref_btn.clicked.connect(self.load_ref_dialog)
        self.clr_ref_btn = QPushButton("Clear Ref"); self.clr_ref_btn.clicked.connect(self.view.clear_reference)
        ref_row.addWidget(self.save_ref_btn); ref_row.addWidget(self.load_ref_btn); self.meas_menu_btn = QPushButton("Measure & View...")
        self.meas_menu_btn.setStyleSheet("background: #21262D; color: #58A6FF; font-weight: bold;")
        self.meas_menu_btn.clicked.connect(self.open_measure_popup)
        ref_row.addWidget(self.clr_ref_btn)
        tools_lay.addWidget(self.meas_menu_btn)
        tools_lay.addLayout(ref_row)
        right.addWidget(tools_box)

        ch_box = QGroupBox("Channels & Probes"); ch_lay = QVBoxLayout(ch_box)
        self.ch_en, self.ch_vdiv, self.ch_coup, self.ch_probe = [], [], [], []
        for i in range(4):
            name = f"CH{i + 1}"; row = QHBoxLayout()
            cb = QCheckBox(name); cb.setChecked(i == 0)
            cb.setStyleSheet(f"color: {CH_COLORS[name]}; font-weight: bold;")
            cb.stateChanged.connect(self.push_settings)
            vd = QComboBox()
            vd.addItems(["5mV", "10mV", "20mV", "50mV", "100mV", "200mV", "500mV", "1V", "2V", "5V", "10V"])
            vd.setCurrentText("1V" if i == 0 else "5V")
            vd.currentTextChanged.connect(self.push_settings)
            cp = QComboBox(); cp.addItems(["DC", "AC", "GND"]); cp.currentTextChanged.connect(self.push_settings)
            pr = QComboBox(); pr.addItems(list(PROBE_SCALES.keys())); pr.setCurrentText("x10 (10:1)")
            row.addWidget(cb); row.addWidget(vd); row.addWidget(cp); row.addWidget(pr)
            ch_lay.addLayout(row)
            self.ch_en.append(cb); self.ch_vdiv.append(vd); self.ch_coup.append(cp); self.ch_probe.append(pr)
        right.addWidget(ch_box)

        self.status_lbl = QLabel("Status: Idle"); self.status_lbl.setStyleSheet("color: #8B949E; padding: 4px;")
        right.addWidget(self.status_lbl); right.addStretch(1)
        root.addLayout(right, stretch=2)
        self.apply_preset(self.preset_cb.currentText())

    def active_worker(self):
        return self.usb_worker if self.hw_cb.currentIndex() == 0 else self.sim_worker

    def on_hw_changed(self):
        was = self.usb_worker.isRunning() or self.sim_worker.isRunning()
        self.stop_acq(); self.usb_worker.wait(1000); self.sim_worker.wait(1000)
        if was: self.start_acq()

    def apply_preset(self, preset_name):
        p = GUIDED_PRESETS.get(preset_name)
        if not p: return
        for i in range(4):
            self.ch_en[i].setChecked(p["enabled"][i])
            self.ch_vdiv[i].setCurrentText(p["vdiv"][i])
            self.ch_coup[i].setCurrentText(p["coupling"][i])
            self.ch_probe[i].setCurrentText(p["probes"][i])
        self.src_cb.setCurrentText(p["triggersource"])
        self.edge_cb.setCurrentIndex({"r": 0, "f": 1, "e": 2}.get(p["triggerslope"], 0))
        self.lvl_spin.setValue(p["triggerlevel"])
        self.math_cb.setCurrentText("CH1 - CH2 (Diff)" if p["math_diff"] else "Off")
        self.guide_label.setText(f"Guide ({preset_name}): {p['notes']}")
        self.push_settings()

    def push_settings(self):
        p = GUIDED_PRESETS.get(self.preset_cb.currentText(), {})
        cfg = {
            "sim_signal": p.get("sim_signal", "cal"),
            "vdiv": [w.currentText() for w in self.ch_vdiv],
            "coupling": [w.currentText() for w in self.ch_coup],
            "enabled": [w.isChecked() for w in self.ch_en],
            "triggersource": self.src_cb.currentText(),
            "triggerslope": ["r", "f", "e"][self.edge_cb.currentIndex()],
            "triggerlevel": self.lvl_spin.value(),
            "device_mode": self.mode_cb.currentText(), "timebase": self.tb_cb.currentText().replace("/div", "").replace(" ", ""),
        }
        self.usb_worker.update_settings(cfg); self.sim_worker.update_settings(cfg)

    def on_toggle_rulers(self, state):
        vis = bool(state); self.view.set_rulers_visible(vis)
        if not vis: self.ruler_label.setText("Rulers: Off")

    def on_rulers_moved(self, dv, dt, hz):
        self.ruler_label.setText(f"Rulers: ΔV = {dv:.3f}   |   Δt = {dt*1000:.3f} ms   |   Freq (1/Δt) = {hz:.1f} Hz")

    def on_level_spin(self, val):
        self.view.set_trigger_level(val); self.push_settings()

    def on_trigger_line_dragged(self, val):
        self.lvl_spin.blockSignals(True); self.lvl_spin.setValue(round(val, 2)); self.lvl_spin.blockSignals(False)
        self.push_settings()

    def start_acq(self):
        self.push_settings(); w = self.active_worker()
        if not w.isRunning(): w.start()

    def stop_acq(self):
        self.usb_worker.stop(); self.sim_worker.stop(); self.status_lbl.setText("Status: Stopping...")


    def _reset_ring_buffer(self):
        self._ring_buf = {}
        self._ring_fill = {}
        self._ring_dir = tempfile.mkdtemp(prefix="scope_ring_")

    def _append_to_ring(self, traces):
        mode_txt = self.buf_cb.currentText() if hasattr(self, "buf_cb") else "100k"
        if mode_txt.startswith("100k"):
            return traces
        cap = 5_000_000 if mode_txt.startswith("5M") else 1_000_000
        if not getattr(self, "_ring_dir", None):
            self._reset_ring_buffer()
        stitched = {}
        for ch, arr in traces.items():
            arr32 = np.asarray(arr, dtype=np.float32)
            n_new = len(arr32)
            if ch not in self._ring_buf:
                mm_path = os.path.join(self._ring_dir, f"{ch}.dat")
                self._ring_buf[ch] = np.memmap(mm_path, dtype=np.float32, mode="w+", shape=(cap,))
            cur_fill = self._ring_fill.get(ch, 0)
            mm = self._ring_buf[ch]
            if n_new >= cap:
                mm[:] = arr32[-cap:]
                cur_fill = cap
            elif cur_fill + n_new <= cap:
                mm[cur_fill : cur_fill + n_new] = arr32
                cur_fill += n_new
            else:
                shift = (cur_fill + n_new) - cap
                mm[: cap - shift] = mm[shift:cur_fill]
                mm[cap - n_new : cap] = arr32
                cur_fill = cap
            self._ring_fill[ch] = cur_fill
            stitched[ch] = mm[:cur_fill]
        return stitched

    def on_frame(self, traces, rate, from_pan=False):
        if not from_pan:
            traces = self._append_to_ring(traces)
        enabled = [w.isChecked() for w in self.ch_en]
        mults = [PROBE_SCALES[w.currentText()] for w in self.ch_probe]
        stats = self.view.update_traces(traces, rate, enabled, mults,
            math_mode=self.math_cb.currentText(), lowpass=self.lp_chk.isChecked(), timebase_us=float(self.tb_cb.currentText().split()[0]) * (1000.0 if "ms" in self.tb_cb.currentText() else 1.0))
        parts = []
        for ch, val in stats.items():
            if isinstance(val, dict):
                f_txt = f"{val['freq']:.1f} Hz" if val['freq'] else "--- Hz"
                parts.append(f"{ch}: Match {val['duty']:.1f}% | ErrRMS {val['vrms']:.2f} | MaxDev {val['vpp']:.2f}" if "verdict" in val else f"{ch}: {val['vpp']:.2f} Vpp | RMS {val['vrms']:.2f} | Duty {val['duty']:.1f}% | {f_txt}")
            else:
                freq, vpp = val
                parts.append(f"{ch}: {vpp:.2f} pp | {f'{freq:.1f} Hz' if freq else '--- Hz'}")
        pan_pct = (self.pan_slider.value() / 1000.0) if hasattr(self, "pan_slider") else 0.0
        tb_us = float(self.tb_cb.currentText().split()[0]) * (1000.0 if "ms" in self.tb_cb.currentText() else 1.0)
        bus_sel = self.bus_cb.currentText() if hasattr(self, "bus_cb") else "Bus: Off"
        proto = "Off" if bus_sel.startswith("Bus:") else bus_sel.split()[0]
        bus_items = self.view.decode_and_show_bus(traces, rate, enabled, mults, timebase_us=tb_us, pan_pct=pan_pct, proto=proto)
        if proto == "CAN":
            if bus_items:
                summary = "  ||  ".join([f"{fr['baud']//1000}k 0x{fr['id']:03X} [{fr['dlc']}] {' '.join(f'{b:02X}' for b in fr['data'])} ({'CRC OK' if fr['crc_ok'] else 'CRC ERR'})" for fr in bus_items[:3]])
                self.can_lbl.setText(f"CAN ({len(bus_items)} frames): {summary}")
            else:
                self.can_lbl.setText("CAN: Scanning for SOF / 500k-250k-125k frames on CH1-CH2...")
        elif proto == "LIN":
            if bus_items:
                summary = "  ||  ".join([f"{fr['baud']}bps ID:0x{fr['id']:02X} {' '.join(f'{b:02X}' for b in fr['data'])} ({'CS OK' if fr['cs_ok'] else 'CS ERR'})" for fr in bus_items[:3]])
                self.can_lbl.setText(f"LIN ({len(bus_items)} frames): {summary}")
            else:
                self.can_lbl.setText("LIN: Scanning for 13-bit Break + 0x55 Sync on CH1...")
        elif proto == "UART":
            if bus_items:
                ascii_str = "".join(it["ascii"] for it in bus_items[:32])
                hex_str = " ".join(f"{it['val']:02X}" for it in bus_items[:12])
                self.can_lbl.setText(f"UART ({bus_items[0]['baud']} 8N1, {len(bus_items)}B): '{ascii_str}' [{hex_str}]")
            else:
                self.can_lbl.setText("UART: Scanning for 8N1 start/stop bytes on CH1...")
        else:
            self.can_lbl.setText("Serial Bus Decoder: Off (select CAN, LIN, or UART under Analysis & Math)")
        self.readout_label.setText("   ||   ".join(parts) if parts else "No active channels")

    def on_status(self, msg): self.status_lbl.setText(f"Status: {msg}")
    def on_error(self, msg): self.status_lbl.setText(f"Error: {msg}")


    def save_ref_dialog(self):
        ref_dir = os.path.expanduser("~/micsig2004-driver-gemini/references")
        os.makedirs(ref_dir, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(self, "Save Known-Good Reference", os.path.join(ref_dir, f"ref_{int(time.time())}.npz"), "Waveform Reference (*.npz)")
        if path:
            if not path.endswith(".npz"): path += ".npz"
            meta = {
                "title": os.path.splitext(os.path.basename(path))[0],
                "notes": f"Captured at {self.tb_cb.currentText()}, CH1 {self.ch_vdiv[0].currentText()} {self.ch_coup[0].currentText()} ({self.ch_probe[0].currentText()})",
                "timebase": self.tb_cb.currentText(),
                "vdiv": self.ch_vdiv[0].currentText(),
                "coupling": self.ch_coup[0].currentText(),
                "probe": self.ch_probe[0].currentText(),
                "triggerlevel": f"{self.trig_lvl.value():.3f}",
            }
            ok = self.view.save_reference_npz(path, meta=meta)
            self.status_lbl.setText(f"Ref Saved: {os.path.basename(path)}" if ok else "Status: No CH1 Data")

    def load_ref_dialog(self):
        ref_dir = os.path.expanduser("~/micsig2004-driver-gemini/references")
        os.makedirs(ref_dir, exist_ok=True)
        path, _ = QFileDialog.getOpenFileName(self, "Load Known-Good Reference", ref_dir, "Waveform Reference (*.npz)")
        if path:
            self._apply_reference_file(path, auto_setup=True)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            for u in event.mimeData().urls():
                if u.toLocalFile().lower().endswith(".npz"):
                    event.acceptProposedAction()
                    return
        event.ignore()

    def dropEvent(self, event):
        for u in event.mimeData().urls():
            fp = u.toLocalFile()
            if fp.lower().endswith(".npz") and os.path.isfile(fp):
                self._apply_reference_file(fp, auto_setup=True)
                event.acceptProposedAction()
                return

    def _apply_reference_file(self, path, auto_setup=True):
        meta = self.view.load_reference_npz(path)
        if not meta:
            self.status_lbl.setText("Status: Invalid Reference File")
            return
        if auto_setup:
            tb_target = meta.get("timebase")
            if not tb_target or self.tb_cb.findText(tb_target) < 0:
                span_us = (meta.get("_span_s", 0.0) / 10.0) * 1e6
                tb_opts = [
                    (10.0, "10 us/div"), (20.0, "20 us/div"), (50.0, "50 us/div"),
                    (100.0, "100 us/div"), (200.0, "200 us/div"), (1000.0, "1 ms/div"),
                    (2000.0, "2 ms/div"), (5000.0, "5 ms/div"), (10000.0, "10 ms/div"), (20000.0, "20 ms/div")
                ]
                tb_target = min(tb_opts, key=lambda x: abs(x[0] - span_us))[1] if span_us > 0 else "1 ms/div"
            idx_tb = self.tb_cb.findText(tb_target)
            if idx_tb >= 0:
                self.tb_cb.setCurrentIndex(idx_tb)

            vdiv_target = meta.get("vdiv")
            if not vdiv_target or self.ch_vdiv[0].findText(vdiv_target) < 0:
                vmax = meta.get("_vmax", 1.0)
                vdiv_target = "1V" if vmax <= 3.8 else ("2V" if vmax <= 7.8 else "5V")
            idx_v = self.ch_vdiv[0].findText(vdiv_target)
            if idx_v >= 0:
                self.ch_vdiv[0].setCurrentIndex(idx_v)

            if "coupling" in meta and self.ch_coup[0].findText(meta["coupling"]) >= 0:
                self.ch_coup[0].setCurrentText(meta["coupling"])
            if "probe" in meta and self.ch_probe[0].findText(meta["probe"]) >= 0:
                self.ch_probe[0].setCurrentText(meta["probe"])
            if "triggerlevel" in meta:
                try:
                    self.trig_lvl.setValue(float(meta["triggerlevel"]))
                except ValueError:
                    pass

            self.ch_en[0].setChecked(True)
            if hasattr(self, "pan_slider"):
                self.pan_slider.setValue(0)
            if self.math_cb.findText("CH1 vs REF (Auto-Verify)") >= 0:
                self.math_cb.setCurrentText("CH1 vs REF (Auto-Verify)")
            self.push_settings()
            if getattr(self, "_last_traces", None):
                self.on_frame(self._last_traces, self._last_rate, from_pan=True)

        title = meta.get("title", os.path.basename(path))
        notes = meta.get("notes", "Loaded known-good reference.")
        self.status_lbl.setText(f"Auto-Setup Ref: {title} ({self.tb_cb.currentText()}, {self.ch_vdiv[0].currentText()})")
        self.guide_label.setText(f"Reference ({title}): {notes}")

    def open_measure_popup(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Measurements & View Options")
        dlg.setStyleSheet("background: #161B22; color: #E6EDF3;")
        lay = QVBoxLayout(dlg)

        lay.addWidget(QLabel("<b>Select Active HUD Measurements:</b>"))
        grid = QGridLayout()
        all_items = [
            "Period", "Freq.", "RiseTime", "FallTime", "Delay", "+Duty", "-Duty", "+Width", "-Width", "BurstW.", "ROV", "FOV",
            "Phase", "PK-PK", "Amp.", "High", "Low", "Max", "Min", "RMS", "CRMS", "Mean", "CMean"
        ]
        chks = {}
        cur = set(getattr(self.view, "enabled_metrics", []))
        for idx, name in enumerate(all_items):
            cb = QCheckBox(name)
            cb.setChecked(name in cur)
            grid.addWidget(cb, idx // 6, idx % 6)
            chks[name] = cb
        lay.addLayout(grid)

        lay.addWidget(QLabel("<b>View Toggles:</b>"))
        v_row = QHBoxLayout()
        grid_chk = QCheckBox("Show Grid Lines")
        grid_chk.setChecked(True)
        grid_chk.toggled.connect(lambda on: self.view.showGrid(x=on, y=on, alpha=0.25))
        v_row.addWidget(grid_chk)
        lay.addLayout(v_row)

        btn_row = QHBoxLayout()
        all_btn = QPushButton("Select All")
        none_btn = QPushButton("Clear All (Hide HUD)")
        def_btn = QPushButton("Automotive Default")
        close_btn = QPushButton("Apply & Close")
        close_btn.setStyleSheet("background: #238636; color: white; font-weight: bold;")

        all_btn.clicked.connect(lambda: [c.setChecked(True) for c in chks.values()])
        none_btn.clicked.connect(lambda: [c.setChecked(False) for c in chks.values()])
        def _set_def():
            defs = {"Mean", "High", "Low", "PK-PK", "RMS", "+Duty", "Freq.", "Period"}
            for k, c in chks.items():
                c.setChecked(k in defs)
        def_btn.clicked.connect(_set_def)

        def _apply():
            self.view.enabled_metrics = [k for k in all_items if chks[k].isChecked()]
            if getattr(self, "_last_traces", None):
                self.on_frame(self._last_traces, self._last_rate, from_pan=True)
            dlg.accept()

        close_btn.clicked.connect(_apply)
        btn_row.addWidget(all_btn); btn_row.addWidget(none_btn); btn_row.addWidget(def_btn); btn_row.addWidget(close_btn)
        lay.addLayout(btn_row)
        dlg.exec()

    def save_png(self):
        path = os.path.join(os.path.expanduser("~/micsig2004-driver-gemini/captures"), f"scope_{int(time.time())}.png")
        self.grab().save(path); self.status_lbl.setText(f"Saved: {os.path.basename(path)}")

    def closeEvent(self, event):
        self.stop_acq(); self.usb_worker.wait(1500); self.sim_worker.wait(1500); event.accept()

if __name__ == "__main__":
    app = QApplication(sys.argv)
    win = OscilloscopeWindow(); win.show(); sys.exit(app.exec())
