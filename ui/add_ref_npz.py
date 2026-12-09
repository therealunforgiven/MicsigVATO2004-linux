import os

wv_p = os.path.expanduser("~/micsig2004-driver-gemini/ui/waveform_view.py")
wv = open(wv_p).read()

if "REF" not in wv:
    wv = wv.replace('"MATH": "#E040FB",', '"MATH": "#E040FB", "REF": "#8B949E",')
    wv = wv.replace(
        'self.curves = {}',
        'self.curves = {}\n        self.curves["REF"] = self.plot([], [], pen=pg.mkPen(color="#8B949E", width=1.4, style=Qt.PenStyle.DashLine), name="REF")\n        self._last_ch1 = (None, None)'
    )
    wv = wv.replace(
        'self.curves[name].setData(t, y_vis)',
        'self.curves[name].setData(t, y_vis)\n            if name == "CH1": self._last_ch1 = (t, y_vis)'
    )

methods = '''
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
'''

if "save_reference_npz" not in wv:
    wv = wv.replace("    def _emit_rulers(self):", methods + "\n    def _emit_rulers(self):")

open(wv_p, "w").write(wv)
print("Step 1 fixed: .npz reference support added!")
