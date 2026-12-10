"""The live trace must stay on the timebase grid across many frames.

Auto-range used to follow the ring buffer's absolute timestamps and the HUD
anchor, so the calibration square zoomed out of the window and vanished.
"""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from main import OscilloscopeWindow  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class ViewStabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _window(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        self.addCleanup(win.close)
        win.show()
        win.resize(1360, 820)
        self._app.processEvents()
        return win

    def _assert_trace_on_screen(self, win, timebase_s, frame_no):
        self.assertIn("CH1", win.view._export, f"frame {frame_no} drew no CH1")
        t, y = win.view._export["CH1"]
        self.assertGreater(len(t), 16, f"frame {frame_no} trace collapsed")
        x_range, y_range = win.view.viewRange()
        x_span = x_range[1] - x_range[0]
        y_span = y_range[1] - y_range[0]
        self.assertGreater(x_span, 0.0)
        self.assertGreater(y_span, 0.0)
        # Ten divisions, not an ever-widening auto-range.
        self.assertAlmostEqual(x_span, timebase_s, delta=timebase_s * 0.05, msg=f"frame {frame_no} x span {x_span}")
        self.assertGreaterEqual(float(t.min()), x_range[0] - timebase_s * 0.02)
        self.assertLessEqual(float(t.max()), x_range[1] + timebase_s * 0.02)
        self.assertGreaterEqual(float(y.min()), y_range[0] - y_span * 0.02)
        self.assertLessEqual(float(y.max()), y_range[1] + y_span * 0.02)
        # The waveform has to occupy the screen, not a sliver that has walked off.
        data_span = float(t.max() - t.min())
        self.assertGreater(data_span / x_span, 0.5, f"frame {frame_no} trace shrank to {data_span} of {x_span}")
        return x_span, y_span

    def test_calibration_square_stays_on_scale_for_many_frames(self):
        win = self._window()
        win.buf_cb.setCurrentText("1M (10x Disk/RAM)")
        win.apply_guided_test(win.registry.get("cal-square-1khz"))
        self.assertEqual(win.tb_cb.currentText(), "1 ms/div")
        spans = {}
        y_spans = {}
        for frame in range(1, 61):
            traces, rate = win.sim_worker._generate_frame()
            win.on_frame(traces, rate)
            self._app.processEvents()
            if frame in (1, 5, 10, 50, 60):
                spans[frame], y_spans[frame] = self._assert_trace_on_screen(win, 0.010, frame)
        # The grid must not creep as the ring buffer grows.
        self.assertAlmostEqual(spans[60], spans[5], delta=spans[5] * 0.02)
        self.assertAlmostEqual(y_spans[60], y_spans[5], delta=y_spans[5] * 0.02)
        # 1 V/div and a 10X probe is 10 V/div, eight divisions.
        self.assertAlmostEqual(y_spans[60], 80.0, delta=1.0)

    def test_auto_scale_fits_calibration_square(self):
        win = self._window()
        win.auto_scale()
        self._app.processEvents()
        self.assertIn("no waveform", win._status.lower())
        self.assertEqual(win.screen_vdiv_cb.currentText(), "Auto")
        self.assertIsNone(win._screen_vdiv)

        win.apply_guided_test(win.registry.get("cal-square-1khz"))
        self.assertEqual(win.ch_vdiv[0].currentText(), "1V")
        self.assertEqual(win.ch_probe[0].currentText(), "x10 (10:1)")
        traces, rate = win.sim_worker._generate_frame()
        win.on_frame(traces, rate)
        self._app.processEvents()
        _x0, y0 = win.view.viewRange()
        self.assertAlmostEqual(y0[1] - y0[0], 80.0, delta=1.0)

        win.auto_scale_btn.click()
        self._app.processEvents()
        self.assertEqual(win.ch_vdiv[0].currentText(), "1V")
        self.assertEqual(win.screen_vdiv_cb.currentText(), "500 mV/div")
        self.assertEqual(win._screen_vdiv, 0.5)
        _xr, yr = win.view.viewRange()
        y_span = yr[1] - yr[0]
        self.assertAlmostEqual(y_span, 4.0, delta=0.05)
        _t, y = win.view._export["CH1"]
        pp = float(y.max() - y.min())
        self.assertGreaterEqual(float(y.min()), yr[0] - 1e-6)
        self.assertLessEqual(float(y.max()), yr[1] + 1e-6)
        self.assertGreaterEqual(pp / y_span, 0.50)
        self.assertLessEqual(pp / y_span, 0.75)

        for _frame in range(15):
            traces, rate = win.sim_worker._generate_frame()
            win.on_frame(traces, rate)
        self._app.processEvents()
        _xr2, yr2 = win.view.viewRange()
        self.assertAlmostEqual(yr2[1] - yr2[0], y_span, delta=0.05)
        self.assertAlmostEqual(_xr2[1] - _xr2[0], 0.010, delta=0.001)
        _t2, y2 = win.view._export["CH1"]
        self.assertGreater(len(_t2), 16)
        self.assertGreaterEqual(float(y2.min()), yr2[0] - 1e-6)
        self.assertLessEqual(float(y2.max()), yr2[1] + 1e-6)

    def test_toolbar_vertical_scale_does_not_change_hardware(self):
        win = self._window()
        win.apply_guided_test(win.registry.get("cal-square-1khz"))
        traces, rate = win.sim_worker._generate_frame()
        win.on_frame(traces, rate)
        win.screen_vdiv_cb.setCurrentText("1 V/div")
        self._app.processEvents()
        self.assertEqual(win.ch_vdiv[0].currentText(), "1V")
        self.assertEqual(win._screen_vdiv, 1.0)
        _xr, yr = win.view.viewRange()
        self.assertAlmostEqual(yr[1] - yr[0], 8.0, delta=0.05)
        win.screen_vdiv_cb.setCurrentText("Auto")
        self._app.processEvents()
        self.assertIsNone(win._screen_vdiv)
        self.assertEqual(win.ch_vdiv[0].currentText(), "1V")
        _xr, yr = win.view.viewRange()
        self.assertAlmostEqual(yr[1] - yr[0], 80.0, delta=1.0)

    def test_crank_and_100k_buffer_also_hold_the_grid(self):
        win = self._window()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        win.apply_guided_test(win.registry.get("crank-cam-60-2"))
        self.assertEqual(win.tb_cb.currentText(), "5 ms/div")
        for frame in range(1, 21):
            traces, rate = win.sim_worker._generate_frame()
            win.on_frame(traces, rate)
            self._app.processEvents()
            if frame in (1, 10, 20):
                self._assert_trace_on_screen(win, 0.050, frame)


if __name__ == "__main__":
    unittest.main()
