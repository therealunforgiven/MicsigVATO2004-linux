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

import numpy as np
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from main import OscilloscopeWindow  # noqa: E402


def _y_tick_strings(view):
    axis = view.getAxis("left")
    y0, y1 = axis.range
    height = max(int(view.height()), 400)
    strings = []
    for spacing, values in axis.tickValues(y0, y1, height):
        strings.extend(axis.tickStrings(values, axis.autoSIPrefixScale * axis.scale, spacing))
    return strings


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

    def test_auto_scale_selects_millivolt_steps(self):
        win = self._window()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        labels = [win.screen_vdiv_cb.itemText(i) for i in range(win.screen_vdiv_cb.count())]
        self.assertEqual(labels[:5], ["Auto", "5 mV/div", "10 mV/div", "20 mV/div", "50 mV/div"])
        rate = 100_000.0
        n = 2000
        cases = (
            (0.030, "5 mV/div", 0.005),
            (0.060, "10 mV/div", 0.01),
            (0.120, "20 mV/div", 0.02),
            (0.300, "50 mV/div", 0.05),
        )
        for peak_to_peak, label, vdiv in cases:
            high = np.full(n, peak_to_peak)
            low = np.zeros(n)
            y = np.where(np.arange(n) % 20 < 10, high, low)
            win.on_frame({"CH1": y}, rate)
            self._app.processEvents()
            win.auto_scale_btn.click()
            self._app.processEvents()
            self.assertEqual(win.ch_vdiv[0].currentText(), "5V", label)
            self.assertEqual(win.screen_vdiv_cb.currentText(), label)
            self.assertEqual(win._screen_vdiv, vdiv)
            self.assertIn(label, win._status)
            _xr, yr = win.view.viewRange()
            y_span = yr[1] - yr[0]
            self.assertAlmostEqual(y_span, 8.0 * vdiv, delta=8.0 * vdiv * 0.02)
            _t, drawn = win.view._export["CH1"]
            pp = float(drawn.max() - drawn.min())
            self.assertGreaterEqual(pp / y_span, 0.50)
            self.assertLessEqual(pp / y_span, 0.75)
            self.assertIn("(mV)", win.view.getAxis("left").labelString())
            self.assertNotIn("mV/A", win.view.getAxis("left").labelString())
            strings = _y_tick_strings(win.view)
            self.assertGreaterEqual(len(set(strings)), 3, strings)
            self.assertFalse(any(text in ("0.00", "-0.00", "0.00 V") for text in strings), strings)
            numbers = sorted(float(text) for text in strings)
            self.assertGreater(numbers[-1] - numbers[0], 10.0)
            self.assertNotIn("0.00", win.view.trig_line.label.toPlainText())

    def test_five_millivolt_grid_stays_readable_on_a_volt_offset(self):
        win = self._window()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        n = 2000
        y = np.where(np.arange(n) % 20 < 10, 12.005, 11.995)
        win.on_frame({"CH1": y}, 100_000.0)
        self._app.processEvents()
        win.screen_vdiv_cb.setCurrentText("5 mV/div")
        self._app.processEvents()
        self.assertEqual(win.ch_vdiv[0].currentText(), "5V")
        self.assertEqual(win._screen_vdiv, 0.005)
        _xr, yr = win.view.viewRange()
        self.assertAlmostEqual(yr[1] - yr[0], 0.040, delta=0.001)
        self.assertNotIn("CH1", win.view.getAxis("left").labelString())
        self.assertIn("(V)", win.view.getAxis("left").labelString())
        strings = _y_tick_strings(win.view)
        self.assertGreaterEqual(len(strings), 3, strings)
        self.assertFalse(any(text in ("0.00", "-0.00", "0.00 V") for text in strings), strings)
        numbers = sorted(float(text) for text in strings)
        self.assertGreater(numbers[-1] - numbers[0], 0.01)
        self.assertTrue(any("." in text and len(text.split(".")[-1]) >= 3 for text in strings), strings)
        self.assertNotIn("0.00", win.view.trig_line.label.toPlainText())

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

    def test_open_channel_spikes_do_not_squash_ch1(self):
        win = self._window()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        win.ch_vdiv[0].setCurrentText("5V")
        win.ch_vdiv[1].setCurrentText("5V")
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        win.ch_probe[1].setCurrentText("x1 (1:1)")
        win._set_channel_enabled(0, True)
        win._set_channel_enabled(1, True)
        n = 4000
        t = np.arange(n)
        ch1 = np.where(t % 40 < 20, 3.45, 0.05)
        ch2 = np.zeros(n)
        ch2[100] = 69.0
        ch2[200] = -63.0
        win.on_frame({"CH1": ch1, "CH2": ch2}, 100_000.0)
        self._app.processEvents()
        _xr, yr = win.view.viewRange()
        y_span = yr[1] - yr[0]
        # 5 V/div, eight divisions. The CH2 spikes must not open a ±70 V grid.
        self.assertLess(y_span, 50.0)
        _t, drawn = win.view._export["CH1"]
        self.assertGreater(float(drawn.max() - drawn.min()), 3.0)
        self.assertGreater((float(drawn.max()) - float(drawn.min())) / y_span, 0.05)

    def test_ring_accepts_900000_then_968000_sample_frames(self):
        """A longer live frame must not broadcast into the previous ring fill.

        Enabling CH3 mid-stream changed the VTO sample count. The 1M ring then
        copied a 900000-sample slice into a 968000-sample destination and the
        status bar showed that broadcast error.
        """
        win = self._window()
        win.buf_cb.setCurrentText("1M (10x Disk/RAM)")
        win.ch_vdiv[0].setCurrentText("1V")
        win.ch_vdiv[2].setCurrentText("5V")
        rate = 50_000_000.0
        first = np.linspace(0.8, 5.22, 900_000, dtype=np.float32)
        win.on_frame({"CH1": first}, rate)
        self._app.processEvents()
        self.assertFalse(str(win._status).startswith("Display error"), win._status)
        self.assertEqual(win._ring_fill.get("CH1"), 900_000)

        win._set_channel_enabled(2, True)
        second_ch1 = np.linspace(0.8, 5.22, 968_000, dtype=np.float32)
        second_ch3 = np.zeros(968_000, dtype=np.float32)
        win.on_frame({"CH1": second_ch1, "CH3": second_ch3}, rate)
        self._app.processEvents()
        self.assertFalse(str(win._status).startswith("Display error"), win._status)
        self.assertEqual(win._ring_fill.get("CH1"), 1_000_000)
        self.assertEqual(win._ring_fill.get("CH3"), 968_000)
        self.assertEqual(len(win._last_traces["CH1"]), 1_000_000)
        self.assertEqual(len(win._last_traces["CH3"]), 968_000)
        # Newest CH1 samples stay at the end of the ring after the wrap.
        self.assertAlmostEqual(float(win._last_traces["CH1"][-1]), float(second_ch1[-1]), places=5)
        self.assertIn("CH1", win.view._export)
        self.assertIn("CH3", win.view._export)

        # The wrap that produced the reported shapes: 932000 already stored,
        # then a 100000-sample frame. Destination 968000, source 900000.
        win._reset_ring_buffer()
        win._append_to_ring({"CH1": np.zeros(932_000, dtype=np.float32)})
        stitched = win._append_to_ring({"CH1": np.ones(100_000, dtype=np.float32)})
        self.assertEqual(len(stitched["CH1"]), 1_000_000)
        self.assertEqual(float(stitched["CH1"][-1]), 1.0)

    def _fill_live_ring(self, win, n=200_000, rate=50_000_000.0):
        win.buf_cb.setCurrentText("1M (10x Disk/RAM)")
        samples = np.linspace(0.0, 5.0, n, dtype=np.float32)
        win.on_frame({"CH1": samples}, rate)
        self._app.processEvents()
        return samples

    def test_live_channel_toggle_resets_the_ring_buffer(self):
        """A channel enabled while running must not sit in a shorter ring.

        CH1 can already hold a full 1M history. If CH3 starts empty, zooming
        out draws CH1 across the grid while CH3 occupies only the newest strip.
        """
        win = self._window()
        win.usb_worker.running = True
        self._fill_live_ring(win)
        self.assertEqual(win._ring_fill.get("CH1"), 200_000)
        frozen = win._last_traces
        win._set_channel_enabled(2, True)
        self._app.processEvents()
        self.assertEqual(win._ring_fill, {})
        self.assertEqual(win._ring_rate, 0.0)
        # The frozen display record is still the previous capture until the
        # next live frame arrives.
        self.assertIs(win._last_traces, frozen)

        win.on_frame({
            "CH1": np.zeros(80_000, dtype=np.float32),
            "CH3": np.ones(80_000, dtype=np.float32),
        }, 50_000_000.0)
        self._app.processEvents()
        self.assertEqual(win._ring_fill.get("CH1"), 80_000)
        self.assertEqual(win._ring_fill.get("CH3"), 80_000)
        win.usb_worker.running = False

    def test_live_timebase_change_resets_the_ring_buffer(self):
        win = self._window()
        win.usb_worker.running = True
        self._fill_live_ring(win)
        self.assertEqual(win._ring_fill.get("CH1"), 200_000)
        win.tb_cb.setCurrentText("2 ms/div")
        self._app.processEvents()
        self.assertEqual(win._ring_fill, {})
        win.usb_worker.running = False

    def test_paused_timebase_change_keeps_the_frozen_capture(self):
        """Changing ms/div on a stopped capture must zoom, not wipe the record."""
        win = self._window()
        win.usb_worker.running = False
        samples = self._fill_live_ring(win, n=120_000)
        before = win._last_traces["CH1"]
        self.assertEqual(len(before), 120_000)
        win.tb_cb.setCurrentText("200 us/div")
        self._app.processEvents()
        self.assertEqual(win._ring_fill.get("CH1"), 120_000)
        self.assertEqual(len(win._last_traces["CH1"]), 120_000)
        self.assertAlmostEqual(float(win._last_traces["CH1"][-1]), float(samples[-1]), places=5)
        # Offline pan still redisplays the frozen record.
        win.pan_slider.setValue(400)
        self._app.processEvents()
        self.assertEqual(len(win._last_traces["CH1"]), 120_000)
        self.assertFalse(str(win._status).startswith("Display error"), win._status)

    def test_sample_rate_change_resets_the_ring_buffer(self):
        win = self._window()
        self._fill_live_ring(win, n=90_000, rate=50_000_000.0)
        self.assertEqual(win._ring_fill.get("CH1"), 90_000)
        self.assertEqual(win._ring_rate, 50_000_000.0)
        win.on_frame({"CH1": np.ones(40_000, dtype=np.float32)}, 25_000_000.0)
        self._app.processEvents()
        # Old-rate samples are discarded; the ring holds only the new frame.
        self.assertEqual(win._ring_fill.get("CH1"), 40_000)
        self.assertEqual(win._ring_rate, 25_000_000.0)
        self.assertEqual(len(win._last_traces["CH1"]), 40_000)

    def test_paused_channel_toggle_keeps_the_frozen_capture(self):
        win = self._window()
        win.usb_worker.running = False
        self._fill_live_ring(win, n=70_000)
        win._set_channel_enabled(2, True)
        self._app.processEvents()
        self.assertEqual(win._ring_fill.get("CH1"), 70_000)
        self.assertEqual(len(win._last_traces["CH1"]), 70_000)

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
