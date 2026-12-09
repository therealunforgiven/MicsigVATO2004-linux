import os

p = os.path.expanduser("~/micsig2004-driver-gemini/ui/main.py")
txt = open(p).read()

old_chk = '''        self.math_chk = QCheckBox("Math Channel: CH1 - CH2 (Diff)")
        self.math_chk.setStyleSheet(f"color: {CH_COLORS['MATH']};")
        tools_lay.addWidget(self.math_chk)'''

new_cb = '''        math_row = QHBoxLayout()
        m_lbl = QLabel("Math:"); m_lbl.setStyleSheet(f"color: {CH_COLORS['MATH']}; font-weight: bold;")
        math_row.addWidget(m_lbl)
        self.math_cb = QComboBox()
        self.math_cb.addItems(["Off", "CH1 - CH2 (Diff)", "CH1 + CH2 (Sum)", "CH1 * CH2 (Power W)", "Invert CH2 (-CH2)", "CH1 Duty Cycle %"])
        math_row.addWidget(self.math_cb); tools_lay.addLayout(math_row)'''

txt = txt.replace(old_chk, new_cb)
txt = txt.replace('self.math_chk.setChecked(p["math_diff"])', 'self.math_cb.setCurrentText("CH1 - CH2 (Diff)" if p["math_diff"] else "Off")')
txt = txt.replace('math_diff=self.math_chk.isChecked()', 'math_mode=self.math_cb.currentText()')
open(p, "w").write(txt)
print("Step 1B done!")
