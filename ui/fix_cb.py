import os
p = os.path.expanduser("~/micsig2004-driver-gemini/ui/main.py")
lines = open(p).readlines()
out = []
for line in lines:
    if "self.math_chk = QCheckBox" in line:
        out.append('        self.math_cb = QComboBox()\n')
        out.append('        self.math_cb.addItems(["Off", "CH1 - CH2 (Diff)", "CH1 + CH2 (Sum)", "CH1 * CH2 (Power W)", "Invert CH2 (-CH2)", "CH1 Duty Cycle %"])\n')
        out.append('        tools_lay.addWidget(self.math_cb)\n')
    elif "self.math_chk." in line:
        continue
    else:
        out.append(line)
open(p, "w").writelines(out)
print("Fixed math_cb!")
