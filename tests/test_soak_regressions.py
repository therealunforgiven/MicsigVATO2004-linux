"""Regressions from the live VTO2004 soak: paint budget, zoom metrics, scaling, readouts."""

import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from main import OscilloscopeWindow  # noqa: E402
from viewport import MIN_ZOOM_SAMPLES  # noqa: E402
from waveform_view import DISPLAY_POINT_LIMIT  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class SoakRegressionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _window(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "tests"))
        self.addCleanup(win.close)
        win.resize(1280, 800)
        win.show()
        self._app.processEvents()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        for i in range(3):
            win.ch_en[i].setChecked(True)
            win.ch_probe[i].setCurrentText("x1 (1:1)")
        return win

    def test_short_zoom_window_still_has_vpp(self):
        win = self._window()
        metrics = win.view._calc_metrics(np.array([1.0, 1.2]), 1_000_000.0)
        self.assertIn("vpp", metrics)
        self.assertAlmostEqual(metrics["vpp"], 0.2)
        text = win._format_readout({"CH1": metrics})
        self.assertIn("CH1:", text)
        self.assertNotIn("KeyError", text)

    def test_max_zoom_keeps_a_measurable_window(self):
        win = self._window()
        win.tb_cb.setCurrentText("100 us/div")
        rate = 500_000.0
        y = np.linspace(-1.0, 1.0, 400)
        win.on_frame({"CH1": y, "CH2": y, "CH3": y}, rate)
        win.view.set_zoom_factor(win.view.time_viewport.max_zoom_factor())
        stats = win.on_frame({"CH1": y, "CH2": y, "CH3": y}, rate, from_pan=True)
        self.assertGreaterEqual(len(win.view._raw_windows["CH1"]), min(MIN_ZOOM_SAMPLES, len(y)))
        self.assertIn("vpp", stats["CH1"])
        win._format_readout(stats)

    def test_frequency_rejects_noise_spikes_and_keeps_1khz(self):
        win = self._window()
        rate = 1_000_000.0
        t = np.arange(20_000) / rate
        square = np.where(np.sin(2 * np.pi * 1000.0 * t) >= 0.0, 2.5, -2.5)
        freq = win.view._estimate_freq(square, rate)
        self.assertIsNotNone(freq)
        self.assertLess(abs(freq - 1000.0), 30.0)
        noisy = square.copy()
        noisy[::2] += 0.4
        noisy_freq = win.view._estimate_freq(noisy, rate)
        self.assertIsNotNone(noisy_freq)
        self.assertLess(noisy_freq, 5000.0)

    def test_hud_and_status_share_one_vpp(self):
        win = self._window()
        rate = 1_000_000.0
        t = np.arange(8000) / rate
        y = 2.0 * np.sin(2 * np.pi * 1000.0 * t)
        stats = win.on_frame({"CH1": y}, rate)
        vpp = stats["CH1"]["vpp"]
        self.assertAlmostEqual(win._measure_snapshot["CH1"]["vpp"], vpp)
        self.assertIn(stats["CH1"]["PK-PK"], win.view.hud_text.toPlainText())
        self.assertIn(f"{stats['CH1']['vpp']:.2f}"[:3], win._readout.replace(" ", ""))
        # Status text is formatted from the same snapshot the HUD used.
        self.assertEqual(win._readout, win._format_readout(win._measure_snapshot))

    def test_stale_capture_generation_is_dropped(self):
        win = self._window()
        win._capture_gen = 4
        kept = np.array([0.0, 1.0, 0.0, 1.0], dtype=np.float32)
        win.on_frame({"CH1": kept}, 1_000_000.0)
        before = np.array(win._last_traces["CH1"], copy=True)

        class _Worker:
            def pop_frame_meta(self):
                return {"gen": 3, "vdiv": ["5V"]}

        win.sender = lambda: _Worker()
        win._queue_live_frame({"CH1": np.array([9.0, 9.0, 9.0, 9.0])}, 1_000_000.0)
        self._app.processEvents()
        np.testing.assert_array_equal(win._last_traces["CH1"], before)

    def test_live_sized_redisplay_and_paint_stay_interactive(self):
        win = self._window()
        win.tb_cb.setCurrentText("1 ms/div")
        rate = 50_000_000.0
        n = 200_000
        t = np.arange(n) / rate
        traces = {
            "CH1": (2.5 + 2.0 * np.sin(2 * np.pi * 1000.0 * t)).astype(np.float32),
            "CH2": (2.5 * np.sign(np.sin(2 * np.pi * 1000.0 * t))).astype(np.float32),
            "CH3": (2.5 * np.sign(np.sin(2 * np.pi * 1000.0 * t))).astype(np.float32),
        }
        win.on_frame(traces, rate)
        self._app.processEvents()
        for name in ("CH1", "CH2", "CH3"):
            drawn = win.view.curves[name].getData()[0]
            self.assertIsNotNone(drawn)
            self.assertLessEqual(len(drawn), DISPLAY_POINT_LIMIT + 4)
        t0 = time.perf_counter()
        win._redisplay()
        win.view.repaint()
        self._app.processEvents()
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.45, f"redisplay+paint took {elapsed:.3f}s")

    def test_short_frame_is_not_centered_on_a_wide_timebase(self):
        win = self._window()
        win.tb_cb.setCurrentText("50 ms/div")
        rate = 500_000.0
        # 100 ms of samples on a 500 ms timebase.
        y = np.linspace(-1.0, 1.0, 50_000)
        win.on_frame({"CH1": y}, rate)
        drawn_t = win.view.curves["CH1"].getData()[0]
        self.assertIsNotNone(drawn_t)
        self.assertLess(float(drawn_t[0]), 0.01)
        self.assertLess(float(drawn_t[-1]), 0.12)
        x0, x1 = win.view.viewRange()[0]
        # The Timebase box still owns the axis. A short frame is not centered
        # and does not shrink the 500 ms span.
        self.assertAlmostEqual(x1 - x0, 0.5, delta=0.02)

    def test_flat_channel_reports_no_frequency(self):
        win = self._window()
        y = np.full(4000, 1.02) + np.random.default_rng(2).normal(0.0, 0.01, 4000)
        metrics = win.view._calc_metrics(y, 1_000_000.0)
        self.assertIsNone(metrics["freq"])
        self.assertEqual(metrics["Freq."], "---")

    def test_trigger_label_keeps_its_value(self):
        win = self._window()
        win.view.set_trigger_visible(True)
        win.view.set_trigger_level(1.0)
        text = win.view.trig_line.label.toPlainText()
        self.assertIn("1", text)
        self.assertNotEqual(text.strip(), "TRIG V")
        self.assertNotEqual(text.strip(), "TRIG")

    def test_hud_overlay_stays_inside_the_plot(self):
        win = self._window()
        win.view.enabled_metrics = ["Mean", "High", "Low", "PK-PK", "RMS", "+Duty", "Freq.", "Period"]
        y = np.sin(np.linspace(0, 40, 4000))
        win.on_frame({"CH1": y, "CH2": y, "CH3": y}, 1_000_000.0)
        overlay = win.view.hud_overlay
        self.assertTrue(overlay.isVisible())
        self.assertLessEqual(overlay.x() + overlay.width(), win.view.width() + 2)

    def test_live_frames_survive_init_probe_and_off_trigger_level(self):
        import textwrap
        win = self._window()
        payload_script = textwrap.dedent(
            """
            import sys, time
            sys.path.insert(0, %r)
            import numpy as np
            from vto_stream import encode_vto_frame
            frame = encode_vto_frame(
                [("CH1", np.linspace(-1.0, 1.0, 64).astype("<f4"))],
                1_000_000,
            )
            while True:
                sys.stdout.buffer.write(frame)
                sys.stdout.buffer.flush()
                time.sleep(0.03)
            """
            % os.path.join(os.path.dirname(__file__), "..", "ui")
        )
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        script = os.path.join(tmp.name, "fake_cli.py")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env python3\n")
            fh.write(payload_script)
        os.chmod(script, 0o755)
        win.hw_cb.setCurrentText("Live USB VTO2004")
        win.usb_worker._cli_bin = script
        win.mode_cb.setCurrentText("Off")
        win.start_acq()
        self.addCleanup(win.usb_worker.stop)
        self.addCleanup(lambda: win.usb_worker.wait(2000))

        def wait_frame(previous, timeout=2.0):
            deadline = time.perf_counter() + timeout
            while time.perf_counter() < deadline:
                self._app.processEvents()
                traces = win._last_traces or {}
                stamp = None if "CH1" not in traces else id(traces["CH1"])
                if stamp is not None and stamp != previous:
                    return stamp
                time.sleep(0.02)
            return None

        first = wait_frame(None)
        self.assertIsNotNone(first, "init and start_acq dropped every live frame")
        self.assertEqual(win.usb_worker.applied_gen, win._capture_gen)

        win.ch_probe[0].setCurrentText("x10 (10:1)")
        after_probe = wait_frame(first)
        self.assertIsNotNone(after_probe, "probe change dropped live frames")

        win.lvl_spin.setValue(win.lvl_spin.value() + 0.2)
        after_level = wait_frame(after_probe)
        self.assertIsNotNone(after_level, "Off-mode trigger level change dropped live frames")
        deadline = time.perf_counter() + 1.5
        while time.perf_counter() < deadline and win.usb_worker.applied_gen != win._capture_gen:
            self._app.processEvents()
            time.sleep(0.02)
        self.assertEqual(win.usb_worker.applied_gen, win._capture_gen)
        win.stop_acq()

    def test_driver_scales_with_the_programmed_range(self):
        path = os.path.join(
            os.path.dirname(__file__), "..", "src", "hardware", "micsig-vto2004", "protocol.c"
        )
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn("vdiv_volts(devc->prog[ch].vdiv_idx)", src)
        self.assertIn("Dropping a frame captured before the new settings were applied.", src)
        self.assertNotIn("vdiv = vdiv_volts(devc->want[ch].vdiv_idx);\n\t\t{\n\t\t\tfor (i = 0; i < n; i++)", src)


if __name__ == "__main__":
    unittest.main()
