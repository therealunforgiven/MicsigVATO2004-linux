import os

p = os.path.expanduser("~/micsig2004-driver-gemini/ui/waveform_view.py")
txt = open(p).read()
txt = txt.replace("math_diff=False, lowpass=False", "math_mode='Off', lowpass=False")

old_block = '''        if math_diff and "CH1" in scaled and "CH2" in scaled:
            n = min(len(scaled["CH1"]), len(scaled["CH2"]))
            ym = scaled["CH1"][:n] - scaled["CH2"][:n]
            step = max(1, n // 4000)
            ym_vis = ym[::step]
            tm = np.arange(len(ym_vis)) * (dt * step)
            self.curves["MATH"].setData(tm, ym_vis)
            stats["MATH (CH1-CH2)"] = (self._estimate_freq(ym, sample_rate), float(np.percentile(ym, 90) - np.percentile(ym, 10)))
        else:
            self.curves["MATH"].setData([], [])'''

new_block = '''        ym, m_lbl = None, ""
        if "CH1" in scaled and "CH2" in scaled:
            n = min(len(scaled["CH1"]), len(scaled["CH2"]))
            c1, c2 = scaled["CH1"][:n], scaled["CH2"][:n]
            if math_mode == "CH1 - CH2 (Diff)": ym, m_lbl = c1 - c2, "MATH (CH1-CH2)"
            elif math_mode == "CH1 + CH2 (Sum)": ym, m_lbl = c1 + c2, "MATH (CH1+CH2)"
            elif math_mode == "CH1 * CH2 (Power W)": ym, m_lbl = c1 * c2, "MATH (Watts)"
        if math_mode == "Invert CH2 (-CH2)" and "CH2" in scaled:
            ym, m_lbl = -scaled["CH2"], "MATH (-CH2)"
        if ym is not None and len(ym) > 0:
            step = max(1, len(ym) // 4000)
            self.curves["MATH"].setData(np.arange(len(ym[::step])) * (dt * step), ym[::step])
            stats[m_lbl] = (self._estimate_freq(ym, sample_rate), float(np.percentile(ym, 90) - np.percentile(ym, 10)))
        else:
            self.curves["MATH"].setData([], [])
        if math_mode == "CH1 Duty Cycle %" and "CH1" in scaled and len(scaled["CH1"]) > 16:
            y1 = scaled["CH1"]
            mid = 0.5 * (float(np.percentile(y1, 90)) + float(np.percentile(y1, 10)))
            stats[f"CH1 Duty: {100.0 * float(np.mean(y1 > mid)):.1f}%"] = (self._estimate_freq(y1, sample_rate), float(np.percentile(y1, 90) - np.percentile(y1, 10)))'''

open(p, "w").write(txt.replace(old_block, new_block))
print("Step 1A done!")
