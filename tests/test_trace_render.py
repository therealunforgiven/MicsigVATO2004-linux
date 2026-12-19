"""Live trace drawing: peak-detect, stroke, and display-only Hi-Res."""

import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np
from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import QApplication

from main import OscilloscopeWindow  # noqa: E402
from waveform_view import (  # noqa: E402
    CHANNEL_PEN_WIDTH,
    DISPLAY_POINT_LIMIT,
    WaveformView,
    _downsample,
    _peak_indices,
    _subsample_for_verify,
    hires_bin_average,
    hires_boxcar,
)


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class PeakDetectTests(unittest.TestCase):
    def test_peak_keeps_a_one_sample_spike_that_stride_skips(self):
        y = np.zeros(20000, dtype=np.float64)
        spike_at = 4203  # 4203 % 5 == 3, so y[::5] never lands on it
        y[spike_at] = 9.5
        y[9107] = -8.25
        stride, step = _subsample_for_verify(y)
        self.assertEqual(step, 5)
        self.assertLess(float(np.max(stride)), 1.0)
        self.assertGreater(float(np.min(stride)), -1.0)

        idx = _peak_indices(y, bins=1000)
        drawn = y[idx]
        self.assertIn(spike_at, idx)
        self.assertAlmostEqual(float(np.max(drawn)), 9.5)
        self.assertAlmostEqual(float(np.min(drawn)), -8.25)
        self.assertTrue(np.all(np.diff(idx) >= 0))
        self.assertLessEqual(len(idx), DISPLAY_POINT_LIMIT + 2)

    def test_peak_preserves_window_extrema(self):
        rng = np.random.default_rng(7)
        y = rng.normal(0.0, 1.0, 50000)
        y[123] = 12.0
        y[40001] = -11.0
        idx = _peak_indices(y, bins=800)
        drawn = y[idx]
        self.assertAlmostEqual(float(np.max(drawn)), float(np.max(y)))
        self.assertAlmostEqual(float(np.min(drawn)), float(np.min(y)))

    def test_short_trace_is_not_thinned(self):
        y = np.linspace(-1.0, 1.0, 400)
        idx = _peak_indices(y, bins=1000)
        np.testing.assert_array_equal(idx, np.arange(400))

    def test_downsample_helper_keeps_time_and_spike(self):
        t = np.arange(12000, dtype=np.float64) * 1e-6
        y = np.sin(2 * np.pi * t * 1000.0)
        y[7777] = 4.0
        td, yd = _downsample(t, y, limit=2000)
        self.assertEqual(len(td), len(yd))
        self.assertAlmostEqual(float(np.max(yd)), 4.0)
        self.assertGreaterEqual(float(td[0]), float(t[0]))
        self.assertLessEqual(float(td[-1]), float(t[-1]))

    def test_peak_indices_are_cheap_on_a_live_frame(self):
        y = np.random.default_rng(1).normal(0.0, 1.0, 100_000)
        y[50_000] = 6.0
        start = time.perf_counter()
        idx = _peak_indices(y, bins=1200)
        elapsed = time.perf_counter() - start
        self.assertIn(50_000, idx)
        self.assertLess(elapsed, 0.025, f"peak detect took {elapsed:.4f}s")


class HiResHelperTests(unittest.TestCase):
    def test_boxcar_quiets_noise_without_changing_length(self):
        rng = np.random.default_rng(2)
        raw = rng.normal(0.0, 1.0, 4000)
        smooth = hires_boxcar(raw, width=5)
        self.assertEqual(len(smooth), len(raw))
        self.assertLess(float(np.std(smooth)), float(np.std(raw)) * 0.7)

    def test_boxcar_is_a_noop_on_short_or_disabled_windows(self):
        y = np.array([1.0, 2.0, 3.0])
        np.testing.assert_array_equal(hires_boxcar(y, width=5), y)
        np.testing.assert_array_equal(hires_boxcar(np.arange(20.0), width=1), np.arange(20.0))


class TraceRenderWindowTests(unittest.TestCase):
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

    def test_channel_pen_is_cosmetic_antialiased_and_slightly_finer(self):
        view = WaveformView()
        self.addCleanup(view.close)
        curve = view.curves["CH1"]
        pen = curve.opts["pen"]
        self.assertTrue(curve.opts.get("antialias"))
        self.assertTrue(curve.opts.get("clipToView"))
        self.assertTrue(pen.isCosmetic())
        self.assertAlmostEqual(pen.widthF(), CHANNEL_PEN_WIDTH)
        self.assertLess(CHANNEL_PEN_WIDTH, 1.6)
        self.assertEqual(pen.capStyle(), Qt.PenCapStyle.RoundCap)
        self.assertEqual(pen.joinStyle(), Qt.PenJoinStyle.RoundJoin)
        self.assertFalse(view._hires_display)

    def test_view_menu_hires_defaults_off_and_is_labeled(self):
        win = self._window()
        self.assertTrue(hasattr(win, "act_hires"))
        self.assertEqual(win.act_hires.text().replace("&", ""), "Hi-Res Display")
        self.assertTrue(win.act_hires.isCheckable())
        self.assertFalse(win.act_hires.isChecked())
        self.assertIn("raw samples", win.act_hires.toolTip())
        view_menu = None
        for action in win.menuBar().actions():
            if action.text().replace("&", "") == "View":
                view_menu = action.menu()
        self.assertIsNotNone(view_menu)
        labels = [act.text().replace("&", "") for act in view_menu.actions()]
        self.assertIn("Hi-Res Display", labels)

    def test_hires_toggle_does_not_change_measurements_or_verify_series(self):
        win = self._window()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        rng = np.random.default_rng(4)
        n = 20000
        rate = 2_000_000.0
        t = np.arange(n) / rate
        y = 1.5 * np.sin(2 * np.pi * 800.0 * t) + rng.normal(0.0, 0.08, n)
        y[4203] = 7.0
        stats_raw = win.on_frame({"CH1": y}, rate)
        self._app.processEvents()
        raw_metrics = dict(stats_raw["CH1"])
        verify_t, verify_y = win.view._last_ch1
        drawn_raw = np.asarray(win.view._export["CH1"][1], dtype=np.float64)
        self.assertAlmostEqual(float(np.max(drawn_raw)), 7.0)

        win.act_hires.setChecked(True)
        self._app.processEvents()
        stats_hires = win.on_frame({"CH1": y}, rate)
        self._app.processEvents()
        for key in ("vpp", "vrms", "vmean", "duty", "freq", "vmin", "vmax"):
            self.assertEqual(stats_hires["CH1"][key], raw_metrics[key], key)
        np.testing.assert_array_equal(win.view._last_ch1[0], verify_t)
        np.testing.assert_array_equal(win.view._last_ch1[1], verify_y)
        drawn_hires = np.asarray(win.view._export["CH1"][1], dtype=np.float64)
        # Hi-Res is display-only, so the drawn spike is averaged down.
        self.assertLess(float(np.max(drawn_hires)), 7.0)
        self.assertGreater(float(np.max(drawn_hires)), 1.5)

        win.act_hires.setChecked(False)
        stats_back = win.on_frame({"CH1": y}, rate)
        self.assertEqual(stats_back["CH1"]["vpp"], raw_metrics["vpp"])
        self.assertAlmostEqual(float(np.max(win.view._export["CH1"][1])), 7.0)

    def test_hires_on_live_sized_arrays_stays_bounded_and_fast(self):
        win = self._window()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        win.tb_cb.setCurrentText("1 ms/div")
        for n, rate in ((250_000, 25_000_000.0), (1_000_000, 50_000_000.0)):
            rng = np.random.default_rng(n)
            y = rng.normal(0.0, 0.2, n)
            y[-32] = 6.0
            bins = win.view._display_bins()
            start = time.perf_counter()
            idx, means = hires_bin_average(y, bins)
            helper_s = time.perf_counter() - start
            self.assertLessEqual(len(idx), bins + 1, n)
            self.assertEqual(len(idx), len(means))
            self.assertLess(helper_s, 0.050, f"hires bin average {n} took {helper_s:.4f}s")

            win.act_hires.setChecked(True)
            start = time.perf_counter()
            t, drawn = win.view._display_series(y, 1.0 / rate, 0.010)
            series_s = time.perf_counter() - start
            self.assertLessEqual(len(drawn), DISPLAY_POINT_LIMIT + 4, n)
            self.assertLessEqual(len(drawn), win.view._display_bins() + 2, n)
            self.assertEqual(len(t), len(drawn))
            self.assertLess(series_s, 0.050, f"hires display series {n} took {series_s:.4f}s")

            stats = win.on_frame({"CH1": y}, rate)
            self._app.processEvents()
            curve = win.view.curves["CH1"].getData()[1]
            self.assertIsNotNone(curve)
            self.assertLessEqual(len(curve), DISPLAY_POINT_LIMIT + 4, n)
            self.assertLessEqual(len(curve), win.view._display_bins() + 2, n)
            # Measurements stay on the raw window, including the spike.
            self.assertGreaterEqual(stats["CH1"]["vmax"], 5.9)

            for state in (True, False, True, False):
                t0 = time.perf_counter()
                win.act_hires.setChecked(state)
                toggle_s = time.perf_counter() - t0
                self._app.processEvents()
                drawn_now = win.view.curves["CH1"].getData()[1]
                # The toggle itself only rebuilds the cached draw series.
                self.assertLess(toggle_s, 0.050, f"hires toggle {state} took {toggle_s:.4f}s")
                self.assertLessEqual(len(drawn_now), DISPLAY_POINT_LIMIT + 4)
                self.assertEqual(win.view._hires_display, state)
                if state:
                    self.assertLessEqual(len(drawn_now), win.view._display_bins() + 2)
            self.assertAlmostEqual(stats["CH1"]["vpp"], float(np.max(y) - np.min(y)), places=5)

    def test_default_trigger_mode_is_off_and_trig_line_follows_mode(self):
        win = self._window()
        self.assertEqual(win.mode_cb.currentText(), "Off")
        self.assertEqual(
            [win.mode_cb.itemText(i) for i in range(win.mode_cb.count())],
            ["Off", "Auto", "Normal", "Single"],
        )
        self.assertFalse(win.view.trig_line.isVisible())
        self.assertEqual(win.usb_worker.settings.get("device_mode"), "Off")
        free = win.usb_worker._build_args()
        joined = " ".join(free)
        self.assertIn("--continuous", free)
        self.assertNotIn("device_mode=", joined)
        self.assertNotIn("triggersource=", joined)

        win.mode_cb.setCurrentText("Auto")
        self._app.processEvents()
        self.assertTrue(win.view.trig_line.isVisible())
        win.mode_cb.setCurrentText("Normal")
        self._app.processEvents()
        self.assertTrue(win.view.trig_line.isVisible())
        self.assertIn("device_mode=Normal", " ".join(win.usb_worker._build_args()))
        win.mode_cb.setCurrentText("Single")
        self._app.processEvents()
        self.assertTrue(win.view.trig_line.isVisible())
        win.mode_cb.setCurrentText("Off")
        self._app.processEvents()
        self.assertFalse(win.view.trig_line.isVisible())
        self.assertEqual(win.usb_worker.settings.get("device_mode"), "Off")
        self.assertNotIn("device_mode=", " ".join(win.usb_worker._build_args()))

    def test_live_frame_flood_keeps_stop_responsive_with_trigger_off_and_hires(self):
        win = self._window()
        self.assertEqual(win.mode_cb.currentText(), "Off")
        win.buf_cb.setCurrentText("100k (Live Frame)")
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        drawn = {"n": 0}
        original = win.on_frame

        def counted(traces, rate, from_pan=False):
            drawn["n"] += 1
            return original(traces, rate, from_pan)

        win.on_frame = counted
        rate = 10_000_000.0
        y = np.random.default_rng(8).normal(0.0, 0.2, 80_000).astype(np.float32)
        traces = {"CH1": y, "CH2": y, "CH3": y, "CH4": y}
        for _ in range(30):
            win.usb_worker.frame_ready.emit(traces, rate)
        win.act_hires.setChecked(True)
        win.act_hires.setChecked(False)
        win.act_hires.setChecked(True)

        stopped = {"ok": False}

        def click_stop():
            win.stop_btn.click()
            stopped["ok"] = win._status.startswith("Stopping")

        from PyQt6.QtCore import QTimer
        QTimer.singleShot(0, click_stop)
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline and not stopped["ok"]:
            self._app.processEvents()
        self.assertTrue(stopped["ok"], win._status)
        self.assertLess(drawn["n"], 30, f"live frames were not coalesced: {drawn['n']}")
        self.assertGreaterEqual(drawn["n"], 1)
        self.assertFalse(win.usb_worker.isRunning())
        # A bad display transform must not block a later Stop.
        win._queue_live_frame(traces, rate)
        win.on_frame = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("display boom"))
        self._app.processEvents()
        win.stop_btn.click()
        self.assertTrue(win._status.startswith("Stopping"), win._status)

    def test_simulator_run_stop_with_trigger_off(self):
        win = self._window()
        win.hw_cb.setCurrentText("Simulator")
        self.assertEqual(win.mode_cb.currentText(), "Off")
        win.start_acq()
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline and win.view._last_ch1[0] is None:
            self._app.processEvents()
        self.assertIsNotNone(win.view._last_ch1[0])
        win.stop_btn.click()
        self.assertTrue(win._status.startswith("Stopping"), win._status)
        self.assertFalse(win.sim_worker.running)
        # Immediate Run must resume without waiting for a thread teardown.
        win.view._last_ch1 = (None, None)
        t0 = time.perf_counter()
        win.run_btn.click()
        deadline = time.perf_counter() + 1.0
        while time.perf_counter() < deadline and win.view._last_ch1[0] is None:
            self._app.processEvents()
        self.assertIsNotNone(win.view._last_ch1[0])
        self.assertLess(time.perf_counter() - t0, 0.5)
        self.assertTrue(win.sim_worker.running)
        win._shutdown_workers()
        win._wait_workers(1500)
        self.assertFalse(win.sim_worker.isRunning())

    def test_stop_then_immediate_run_resumes_simulator(self):
        win = self._window()
        win.hw_cb.setCurrentText("Simulator")
        win.start_acq()
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline and not win.sim_worker.running:
            self._app.processEvents()
        win.stop_btn.click()
        t0 = time.perf_counter()
        win.run_btn.click()
        self.assertTrue(win.sim_worker.running)
        win.view._last_ch1 = (None, None)
        deadline = time.perf_counter() + 1.0
        while time.perf_counter() < deadline and win.view._last_ch1[0] is None:
            self._app.processEvents()
        self.assertIsNotNone(win.view._last_ch1[0])
        self.assertLess(time.perf_counter() - t0, 0.5)
        win._shutdown_workers()
        win._wait_workers(1500)

    def test_saved_reference_still_uses_the_verify_series(self):
        win = self._window()
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        y = np.linspace(-1.0, 1.0, 8000)
        win.on_frame({"CH1": y}, 1_000_000.0)
        path = os.path.join(tempfile.mkdtemp(), "ref.npz")
        self.assertTrue(win.view.save_reference_npz(path))
        saved = np.load(path)
        _t, expected = win.view._last_ch1
        np.testing.assert_allclose(saved["y"], expected)


if __name__ == "__main__":
    unittest.main()
