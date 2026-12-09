import os

m_p = os.path.expanduser("~/micsig2004-driver-gemini/ui/main.py")
m = open(m_p).read()

m = m.replace("QDoubleSpinBox, QGroupBox,", "QDoubleSpinBox, QFileDialog, QGroupBox,")

if "self.tb_cb.currentTextChanged.connect(self.push_settings)" not in m:
    m = m.replace("tb_row.addWidget(self.tb_cb);", "self.tb_cb.currentTextChanged.connect(self.push_settings)\n        tb_row.addWidget(self.tb_cb);")

if "save_ref_btn" not in m:
    ref_ui = '''        ref_row = QHBoxLayout()
        self.save_ref_btn = QPushButton("Save Ref (.npz)"); self.save_ref_btn.clicked.connect(self.save_ref_dialog)
        self.load_ref_btn = QPushButton("Load Ref (.npz)"); self.load_ref_btn.clicked.connect(self.load_ref_dialog)
        self.clr_ref_btn = QPushButton("Clear Ref"); self.clr_ref_btn.clicked.connect(self.view.clear_reference)
        ref_row.addWidget(self.save_ref_btn); ref_row.addWidget(self.load_ref_btn); ref_row.addWidget(self.clr_ref_btn)
        tools_lay.addLayout(ref_row)
        right.addWidget(tools_box)'''
    m = m.replace("        right.addWidget(tools_box)", ref_ui, 1)

ref_methods = '''
    def save_ref_dialog(self):
        ref_dir = os.path.expanduser("~/micsig2004-driver-gemini/references")
        os.makedirs(ref_dir, exist_ok=True)
        path, _ = QFileDialog.getSaveFileName(self, "Save Known-Good Reference", os.path.join(ref_dir, f"ref_{int(time.time())}.npz"), "Waveform Reference (*.npz)")
        if path:
            if not path.endswith(".npz"): path += ".npz"
            ok = self.view.save_reference_npz(path)
            self.status_lbl.setText(f"Ref Saved: {os.path.basename(path)}" if ok else "Status: No CH1 Data")

    def load_ref_dialog(self):
        ref_dir = os.path.expanduser("~/micsig2004-driver-gemini/references")
        os.makedirs(ref_dir, exist_ok=True)
        path, _ = QFileDialog.getOpenFileName(self, "Load Known-Good Reference", ref_dir, "Waveform Reference (*.npz)")
        if path:
            ok = self.view.load_reference_npz(path)
            self.status_lbl.setText(f"Ref Loaded: {os.path.basename(path)}" if ok else "Status: Invalid Reference")
'''

if "def save_ref_dialog" not in m:
    m = m.replace("    def save_png(self):", ref_methods + "\n    def save_png(self):")

open(m_p, "w").write(m)
print("Step 2 done: Live Timebase + Save/Load .npz wired!")
