import os

# 1. Update waveform_view.py to support horizontal timebase windowing
wv_path = os.path.expanduser("~/micsig2004-driver-gemini/ui/waveform_view.py")
wv = open(wv_path).read()

wv = wv.replace(
    "def update_traces(self, traces, sample_rate, enabled_flags, probe_mults, math_mode='Off', lowpass=False):",
    "def update_traces(self, traces, sample_rate, enabled_flags, probe_mults, math_mode='Off', lowpass=False, timebase_us=200.0):"
)

old_slice = '''            step = max(1, len(y) // 4000)
            y_vis = y[::step]
            t = np.arange(len(y_vis)) * (dt * step)'''

new_slice = '''            total_span_s = (timebase_us * 1e-6) * 10.0
            max_pts = max(64, int(total_span_s * sample_rate)) if sample_rate > 0 else len(y)
            y_win = y[:min(len(y), max_pts)]
            step = max(1, len(y_win) // 4000)
            y_vis = y_win[::step]
            t = np.arange(len(y_vis)) * (dt * step)'''

wv = wv.replace(old_slice, new_slice)
open(wv_path, "w").write(wv)

# 2. Update main.py to add Timebase dropdown in Acquisition group
m_path = os.path.expanduser("~/micsig2004-driver-gemini/ui/main.py")
m = open(m_path).read()

old_save = '''        self.save_btn = QPushButton("Save Screenshot (.png)"); self.save_btn.clicked.connect(self.save_png)
        acq_lay.addWidget(self.save_btn); right.addWidget(acq_box)'''

new_tb = '''        tb_row = QHBoxLayout(); tb_row.addWidget(QLabel("Timebase:"))
        self.tb_cb = QComboBox()
        self.tb_cb.addItems(["10 us/div", "20 us/div", "50 us/div", "100 us/div", "200 us/div"])
        self.tb_cb.setCurrentText("200 us/div")
        tb_row.addWidget(self.tb_cb); acq_lay.addLayout(tb_row)
        self.save_btn = QPushButton("Save Screenshot (.png)"); self.save_btn.clicked.connect(self.save_png)
        acq_lay.addWidget(self.save_btn); right.addWidget(acq_box)'''

m = m.replace(old_save, new_tb)
m = m.replace(
    "math_mode=self.math_cb.currentText(), lowpass=self.lp_chk.isChecked())",
    "math_mode=self.math_cb.currentText(), lowpass=self.lp_chk.isChecked(), timebase_us=float(self.tb_cb.currentText().split()[0]))"
)
open(m_path, "w").write(m)
print("Timebase selector added!")
