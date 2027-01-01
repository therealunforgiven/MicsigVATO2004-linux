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

    def test_peak_to_peak_ignores_spikes_and_matches_high_minus_low(self):
        win = self._window()
        rate = 1_000_000.0
        n = 100000
        t = np.arange(n) / rate
        y = np.where(np.mod(t * 1000.0, 1.0) < 0.5, 5.0, 0.0)
        y[1000:1040] = 9.73
        y[2000:2020] = -0.4
        metrics = win.view._calc_metrics(y, rate, volts_per_div=5.0)
        self.assertEqual(metrics["High"], "5.00 V")
        self.assertEqual(metrics["Low"], "0 mV")
        self.assertEqual(metrics["PK-PK"], "5.00 V")
        self.assertAlmostEqual(metrics["vpp"], 5.0, delta=0.05)
        self.assertGreater(metrics["vmax"], 9.0)
        self.assertLess(metrics["vmin"], -0.2)

    def test_peak_detect_keeps_crank_tooth_height_when_zoomed_out(self):
        win = self._window()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        win.tb_cb.setCurrentText("10 ms/div")
        rate = 1_000_000.0
        n = 100000
        t = np.arange(n) / rate
        period = 1.0 / (800.0 / 60.0 * 58.0)
        y = np.where(np.mod(t, period) < 0.40 * period, 5.0, 0.0)
        stats = win.on_frame({"CH1": y}, rate)
        self._app.processEvents()
        drawn = np.asarray(win.view._export["CH1"][1], dtype=np.float64)
        self.assertGreater(float(np.max(drawn)), 4.9)
        self.assertAlmostEqual(stats["CH1"]["vpp"], 5.0, delta=0.05)
        self.assertEqual(stats["CH1"]["PK-PK"], stats["CH1"]["High"])

    def test_nan_frequency_prints_dashes(self):
        win = self._window()
        text = win._format_readout({
            "CH3": {"vpp": 4.9, "vrms": 3.4, "duty": 50.0, "freq": float("nan"), "PK-PK": "4.90 V"},
        })
        self.assertIn("CH3: 4.90 Vpp", text)
        self.assertIn("---", text)
        self.assertNotIn("nan", text.lower())
        self.assertNotIn("NaN", text)

    def test_four_channel_status_matches_hud_vpp(self):
        win = self._window()
        win.buf_cb.setCurrentText("100k (Live Frame)")
        for i in range(4):
            win.ch_en[i].setChecked(True)
            win.ch_vdiv[i].setCurrentText("5V")
        rate = 10_000_000.0
        n = 100000
        t = np.arange(n) / rate
        traces = {}
        for i, name in enumerate(("CH1", "CH2", "CH3", "CH4")):
            traces[name] = np.where(np.mod(t * 1000.0 + 0.05 * i, 1.0) < 0.5, 4.90, 0.02)
        stats = win.on_frame(traces, rate)
        hud = win.view.hud_overlay.text()
        for name in ("CH1", "CH2", "CH3", "CH4"):
            self.assertAlmostEqual(stats[name]["vpp"], 4.88, delta=0.02)
            self.assertIn(stats[name]["PK-PK"], hud)
            self.assertIn(f"{name}: {stats[name]['PK-PK']}pp", win._readout)
        left = win.view.getAxis("left").labelString()
        right = win.view.getAxis("right").labelString()
        self.assertIn("Volts", left)
        self.assertIn("Volts", right)
        self.assertNotIn("CH1", left)
        self.assertNotIn("CH2", right)

    def test_flat_channel_reports_no_frequency(self):
        win = self._window()
        y = np.full(4000, 1.02) + np.random.default_rng(2).normal(0.0, 0.01, 4000)
        metrics = win.view._calc_metrics(y, 1_000_000.0, volts_per_div=1.0)
        self.assertIsNone(metrics["freq"])
        self.assertEqual(metrics["Freq."], "---")

    def test_small_signals_at_low_vdiv_keep_frequency(self):
        win = self._window()
        rate = 1_000_000.0
        t = np.arange(20_000) / rate
        rng = np.random.default_rng(4)
        cal = np.where(((t * 1000.0) % 1.0) < 0.5, 0.220, 0.002)
        cal = cal + rng.normal(0.0, 0.0015, len(t))
        square_100 = np.where(np.sin(2 * np.pi * 1000.0 * t) >= 0.0, 0.10, 0.0)
        sine_100 = 0.05 * np.sin(2 * np.pi * 1000.0 * t)
        square_300 = np.where(np.sin(2 * np.pi * 1000.0 * t) >= 0.0, 0.30, 0.0)
        cases = (
            ("cal", cal, 1.0),
            ("cal low range", cal, 0.2),
            ("100 mV square", square_100, 0.1),
            ("100 mV square at 1 V", square_100, 1.0),
            ("100 mV sine", sine_100, 0.1),
            ("100 mV sine at 1 V", sine_100, 1.0),
            ("300 mV square", square_300, 0.2),
            ("300 mV square at 1 V", square_300, 1.0),
        )
        for name, wave, vdiv in cases:
            metrics = win.view._calc_metrics(wave, rate, volts_per_div=vdiv)
            self.assertIsNotNone(metrics["freq"], name)
            self.assertLess(abs(metrics["freq"] - 1000.0), 40.0, name)

        win.ch_vdiv[0].setCurrentText("1V")
        win.ch_probe[0].setCurrentText("x1 (1:1)")
        win.tb_cb.setCurrentText("1 ms/div")
        stats = win.on_frame({"CH1": cal}, rate)
        self.assertIsNotNone(stats["CH1"]["freq"])
        self.assertLess(abs(stats["CH1"]["freq"] - 1000.0), 40.0)

    def test_low_duty_pulses_keep_frequency(self):
        win = self._window()
        rate = 1_000_000.0
        n = 20_000
        injector = np.where((np.arange(n) % 1000) < 100, 5.0, 0.0)
        crank = np.where((np.arange(n) % 800) < 60, 4.0, 0.2)
        for name, wave, hz, vdiv in (
            ("injector 10%", injector, 1000.0, 1.0),
            ("injector 10% at 5 V", injector, 1000.0, 5.0),
            ("crank tooth", crank, 1250.0, 5.0),
        ):
            metrics = win.view._calc_metrics(wave, rate, volts_per_div=vdiv)
            self.assertIsNotNone(metrics["freq"], name)
            self.assertLess(abs(metrics["freq"] - hz), 40.0, name)

    def test_soak_noise_still_reports_no_frequency(self):
        win = self._window()
        rng = np.random.default_rng(7)
        for vdiv in (1.0, 2.0, 5.0):
            for amp in (0.20, 0.40, 0.65):
                noise = rng.normal(0.0, 1.0, 8000)
                noise = noise - float(np.min(noise))
                span = float(np.max(noise) - np.min(noise)) or 1.0
                noise = noise / span * amp
                metrics = win.view._calc_metrics(noise, 1_000_000.0, volts_per_div=vdiv)
                self.assertIsNone(metrics["freq"], f"{amp:.2f} V noise at {vdiv:.0f} V/div")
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
        self.assertIn("Dropping an in-flight frame after a depth change.", src)
        self.assertIn("vto_keep_wave_len", src)
        self.assertIn("scale range", src)
        self.assertIn("range_log_pending", src)
        self.assertIn("arm_next_frame(sdi)", src)
        self.assertIn("do not match the", src)
        self.assertIn("level step inside the frame", src)
        self.assertIn("vdiv_volts(devc->prog[ch].vdiv_idx)", src)
        self.assertIn("do not touch R12", src)
        self.assertNotIn("CH1 R12 centered", src)
        self.assertNotIn("info.wave_len == 100000u && expect != 100000u", src)
        self.assertNotIn("vdiv = vdiv_volts(devc->want[ch].vdiv_idx);\n\t\t{\n\t\t\tfor (i = 0; i < n; i++)", src)

    def test_stale_timebase_rate_is_dropped(self):
        win = self._window()
        win.hw_cb.setCurrentText("Live USB VTO2004")
        win.tb_cb.setCurrentText("1 ms/div")
        win._capture_gen = 2
        kept = np.linspace(-1.0, 1.0, 64).astype(np.float32)
        win.on_frame({"CH1": kept}, 10_000_000.0)
        before = np.array(win._last_traces["CH1"], copy=True)

        class _Worker:
            def pop_frame_meta(self):
                return {"gen": 2, "rate": 50_000_000.0}

        win.sender = lambda: _Worker()
        win._queue_live_frame({"CH1": np.full(100000, 9.0, dtype=np.float32)}, 50_000_000.0)
        self._app.processEvents()
        np.testing.assert_array_equal(win._last_traces["CH1"], before)

    def test_timebase_change_sets_the_axis_immediately(self):
        win = self._window()
        win.tb_cb.setCurrentText("2 ms/div")
        self._app.processEvents()
        x0, x1 = win.view.viewRange()[0]
        self.assertAlmostEqual(x1 - x0, 0.02, delta=0.002)
        win.tb_cb.setCurrentText("1 ms/div")
        self._app.processEvents()
        x0, x1 = win.view.viewRange()[0]
        self.assertAlmostEqual(x1 - x0, 0.01, delta=0.002)

    def test_100us_rate_keeps_a_1khz_square_near_1khz(self):
        from reference_math import live_rate_for_timebase
        win = self._window()
        rate = live_rate_for_timebase("100 us/div")
        self.assertEqual(rate, 10_000_000.0)
        n = 100_000
        t = np.arange(n) / rate
        square = np.where(np.sin(2 * np.pi * 1000.0 * t) >= 0.0, 2.5, -1.5)
        metrics = win.view._calc_metrics(square, rate, volts_per_div=5.0)
        self.assertIsNotNone(metrics["freq"])
        self.assertLess(abs(metrics["freq"] - 1000.0), 20.0)
        # The soak label of 50 MS/s is what turned that square into 5 kHz.
        wrong = win.view._calc_metrics(square, 50_000_000.0, volts_per_div=5.0)
        self.assertGreater(wrong["freq"], 4000.0)

    def test_slow_timebase_pulses_and_squares_keep_frequency(self):
        win = self._window()
        rates = (100_000.0, 200_000.0, 500_000.0, 1_000_000.0)
        freqs = (20.0, 50.0, 100.0, 200.0, 500.0, 1000.0, 2000.0, 5000.0, 10000.0, 20000.0)
        duties = (0.02, 0.05, 0.10, 0.25, 0.50)
        checked = 0
        for rate in rates:
            for freq in freqs:
                for duty in duties:
                    width = duty * rate / freq
                    period = rate / freq
                    if width < 2.0 or period < 8.0 or freq > rate / 8.0:
                        continue
                    n = int(max(rate * 0.02, period * 6.0))
                    t = np.arange(n) / rate
                    for amp in (0.10, 0.22, 0.50, 4.0):
                        wave = np.where((t * freq) % 1.0 < duty, amp, 0.0)
                        name = f"{duty:.0%} {freq:.0f} Hz {amp:.2f} V at {rate:.0f} Sa/s"
                        metrics = win.view._calc_metrics(wave, rate, volts_per_div=1.0)
                        self.assertIsNotNone(metrics["freq"], name)
                        self.assertLess(abs(metrics["freq"] - freq), freq * 0.04, name)
                        checked += 1
        self.assertGreater(checked, 40)

    def test_injector_pulses_keep_frequency(self):
        win = self._window()
        for rate, freq, width_s in (
            (100_000.0, 10.0, 0.002),
            (100_000.0, 20.0, 0.0025),
            (200_000.0, 50.0, 0.003),
            (1_000_000.0, 20.0, 0.002),
        ):
            n = int(rate / freq * 6)
            t = np.arange(n) / rate
            wave = np.where((t * freq) % 1.0 < (width_s * freq), 12.0, 0.0)
            metrics = win.view._calc_metrics(wave, rate, volts_per_div=5.0)
            self.assertIsNotNone(metrics["freq"], f"injector {freq} Hz")
            self.assertLess(abs(metrics["freq"] - freq), freq * 0.04)

    def test_save_keeps_capture_scale_and_uses_trigger_only_when_controls_match(self):
        win = self._window()
        win.tb_cb.setCurrentText("2 ms/div")
        win.ch_vdiv[0].setCurrentText("2V")
        rate = 5_000_000.0
        y = np.linspace(-1.0, 1.0, 200).astype(np.float32)
        win.on_frame({"CH1": y}, rate)
        captured_mode = win.mode_cb.currentText()
        captured_level = float(win.lvl_spin.value())
        win.mode_cb.setCurrentText("Normal")
        win.lvl_spin.setValue(1.25)
        saved = win._capture_settings()
        self.assertEqual(saved["trigger_mode"], captured_mode)
        self.assertAlmostEqual(saved["trigger_level"], captured_level)
        win._acquisition_running = lambda: False
        win.tb_cb.setCurrentText("100 us/div")
        win.ch_vdiv[0].setCurrentText("500mV")
        saved = win._capture_settings()
        self.assertEqual(saved["timebase"], "2 ms/div")
        self.assertEqual(saved["channels"][0]["vdiv"], "2V")
        self.assertEqual(saved["sample_rate"], rate)

    def test_short_spikes_do_not_report_ch1_frequency(self):
        win = self._window()
        rate = 1_000_000.0
        chatter = np.full(100_000, -0.07)
        chatter[100::22] = 0.345
        metrics = win.view._calc_metrics(chatter, rate, volts_per_div=1.0)
        self.assertIsNone(metrics["freq"])
        train = np.full(100_000, -0.07)
        for i in range(100, len(train) - 100, 22):
            train[i:i + 5] = 0.345
        metrics = win.view._calc_metrics(train, rate, volts_per_div=1.0)
        self.assertIsNone(metrics["freq"])
        self.assertEqual(metrics["Freq."], "---")

    def test_pending_timebase_keeps_the_capture_axis_and_save_label(self):
        win = self._window()
        win.tb_cb.setCurrentText("2 ms/div")
        rate = 5_000_000.0
        y = np.linspace(-1.0, 1.0, 1000).astype(np.float32)
        win.on_frame({"CH1": y, "CH2": y, "CH3": y, "CH4": y}, rate)
        win._acquisition_running = lambda: True
        win.tb_cb.setCurrentText("100 us/div")
        self._app.processEvents()
        x0, x1 = win.view.viewRange()[0]
        self.assertAlmostEqual(x1 - x0, 0.02, delta=0.003)
        self.assertIn("Waiting for a capture at 100 us/div", win._status)
        self.assertIn("2 ms/div", win._status)
        saved = win._capture_settings()
        self.assertEqual(saved["timebase"], "2 ms/div")
        self.assertEqual(saved["sample_rate"], rate)

    def test_flat_rail_duty_is_blank_and_injector_duty_stays(self):
        win = self._window()
        rng = np.random.default_rng(2)
        flat = np.full(20000, 5.0) + rng.normal(0.0, 0.08, 20000)
        metrics = win.view._calc_metrics(flat, 2_000_000.0, volts_per_div=5.0)
        self.assertEqual(metrics["+Duty"], "---")
        self.assertIsNone(metrics["freq"])
        rate = 100_000.0
        freq = 10.0
        width = 0.002
        n = int(rate / freq * 6)
        t = np.arange(n) / rate
        injector = np.where((t * freq) % 1.0 < (width * freq), 12.0, 0.0)
        pulse = win.view._calc_metrics(injector, rate, volts_per_div=5.0)
        self.assertIsNotNone(pulse["freq"])
        self.assertNotEqual(pulse["+Duty"], "---")
        self.assertLess(abs(pulse["duty"] - 2.0), 0.4)

    def test_crank_frequency_survives_one_spike(self):
        win = self._window()
        rate = 2_000_000.0
        n = 100_000
        t = np.arange(n) / rate
        wave = np.where((t * 199.4) % 1.0 < 0.5, 0.69, -0.05)
        clean = win.view._calc_metrics(wave, rate, volts_per_div=1.0)
        self.assertIsNotNone(clean["freq"])
        spiked = wave.copy()
        spiked[12345] = -2.1
        metrics = win.view._calc_metrics(spiked, rate, volts_per_div=1.0)
        self.assertIsNotNone(metrics["freq"])
        self.assertLess(abs(metrics["freq"] - 199.4), 4.0)

    def test_ruler_panel_places_edges_and_degree_marks(self):
        win = self._window()
        rate = 2_000_000.0
        n = 100_000
        t = np.arange(n) / rate
        wave = np.where((t * 200.0) % 1.0 < 0.5, 5.0, 0.0).astype(np.float32)
        win.tb_cb.setCurrentText("5 ms/div")
        win.on_frame({"CH1": wave, "CH2": wave, "CH3": wave, "CH4": wave}, rate)
        win.act_rulers.setChecked(True)
        self.assertTrue(win.ruler_bar.isVisible())
        self.assertEqual(win.ruler_edges.value(), 4)
        win.ruler_channel.setCurrentText("CH1")
        win.ruler_edges.setValue(4)
        win._place_rulers()
        t1 = float(win.view.t1_line.value())
        t2 = float(win.view.t2_line.value())
        self.assertGreater(t2, t1)
        # Four rising edges of a 200 Hz square are 15 ms apart.
        self.assertLess(abs((t2 - t1) - 0.015), 0.001)
        win.ruler_mode.setCurrentIndex(win.ruler_mode.findData("720"))
        self.assertGreaterEqual(len(win.view._degree_items), 8)
        labels = [item.label.format for item in win.view._degree_items]
        self.assertTrue(any("720" in str(text) for text in labels))
        win.view.t2_line.setValue(t2 + 0.001)
        self.assertTrue(win.view.t2_line.movable)

    def test_ruler_placement_uses_zoomed_and_panned_edge_times(self):
        win = self._window()
        rate = 2_000_000.0
        n = 100_000
        t = np.arange(n) / rate
        wave = np.where((t * 200.0) % 1.0 < 0.5, 5.0, 0.0).astype(np.float32)
        win.tb_cb.setCurrentText("5 ms/div")
        win.on_frame({"CH1": wave}, rate)
        win.zoom_slider.setValue(400)
        win.view.set_zoom_fractions(0.20, 0.70)
        win._redisplay()
        self.assertTrue(win.view.time_viewport.is_zoomed())
        times = np.asarray(win.view._channel_times["CH1"], dtype=np.float64)
        y = np.asarray(win.view._channel_windows["CH1"], dtype=np.float64)
        self.assertGreater(float(times[0]), 0.0)
        win.act_rulers.setChecked(True)
        self.assertTrue(win.view.place_rulers_on_edges("CH1", 4, rising=True))
        lo, hi = win.view._robust_rails(y)
        mid = 0.5 * (lo + hi)
        hyst = max(0.05 * (hi - lo), 0.02)
        low = y < (mid - hyst)
        high = y > (mid + hyst)
        decisive = np.flatnonzero(low | high)
        state_high = high[decisive]
        crossings = decisive[1:][state_high[1:] & ~state_high[:-1]]
        self.assertGreaterEqual(len(crossings), 4)
        self.assertAlmostEqual(float(win.view.t1_line.value()), float(times[int(crossings[0])]), places=6)
        self.assertAlmostEqual(float(win.view.t2_line.value()), float(times[int(crossings[3])]), places=6)
        # Index times would start at zero and miss the zoomed window.
        self.assertGreater(float(win.view.t1_line.value()), float(crossings[0]) / rate + 0.001)

    def _ruler_window(self):
        win = self._window()
        rate = 2_000_000.0
        n = 100_000
        t = np.arange(n) / rate
        wave = np.where((t * 200.0) % 1.0 < 0.5, 5.0, 0.0).astype(np.float32)
        win.tb_cb.setCurrentText("5 ms/div")
        win.on_frame({"CH1": wave}, rate)
        win.act_rulers.setChecked(True)
        win.view.t1_line.setValue(0.010)
        win.view.t2_line.setValue(0.025)
        return win

    def test_rulers_stay_pinned_when_stay_with_zoom_is_off(self):
        win = self._ruler_window()
        self.assertFalse(win.ruler_stay_zoom.isChecked())
        win.view.set_zoom_fractions(0.40, 0.70)
        win._redisplay()
        self.assertAlmostEqual(float(win.view.t1_line.value()), 0.010, places=6)
        self.assertAlmostEqual(float(win.view.t2_line.value()), 0.025, places=6)

    def test_stay_with_zoom_moves_rulers_and_updates_readouts(self):
        win = self._ruler_window()
        win.ruler_mode.setCurrentIndex(win.ruler_mode.findData("720"))
        win.ruler_stay_zoom.setChecked(True)
        t0 = float(win.view.time_viewport.t0)
        span = float(win.view.time_viewport.span)
        f1 = (float(win.view.t1_line.value()) - t0) / span
        f2 = (float(win.view.t2_line.value()) - t0) / span
        win.view.set_zoom_fractions(0.20, 0.50)
        win._redisplay()
        new_t0 = float(win.view.time_viewport.t0)
        new_span = float(win.view.time_viewport.span)
        self.assertAlmostEqual(float(win.view.t1_line.value()), new_t0 + f1 * new_span, places=6)
        self.assertAlmostEqual(float(win.view.t2_line.value()), new_t0 + f2 * new_span, places=6)
        dt = abs(float(win.view.t2_line.value()) - float(win.view.t1_line.value()))
        self.assertIn(f"{dt * 1000:.3f} ms", win._rulers)
        self.assertIn("720°", win._rulers)
        marks = [float(item.value()) for item in win.view._degree_items]
        self.assertTrue(marks)
        self.assertGreaterEqual(min(marks), min(win.view.t1_line.value(), win.view.t2_line.value()) - 1e-9)
        self.assertLessEqual(max(marks), max(win.view.t1_line.value(), win.view.t2_line.value()) + 1e-9)
        win.view.set_zoom_fractions(0.45, 0.75)
        win._redisplay()
        moved_t0 = float(win.view.time_viewport.t0)
        moved_span = float(win.view.time_viewport.span)
        self.assertAlmostEqual(float(win.view.t1_line.value()), moved_t0 + f1 * moved_span, places=6)
        self.assertAlmostEqual(float(win.view.t2_line.value()), moved_t0 + f2 * moved_span, places=6)

    def test_stay_with_zoom_brings_offscreen_rulers_into_view(self):
        win = self._ruler_window()
        win.view.set_zoom_fractions(0.60, 0.90)
        win._redisplay()
        t0 = float(win.view.time_viewport.t0)
        t1 = float(win.view.time_viewport.t1)
        self.assertLess(float(win.view.t2_line.value()), t0)
        win.ruler_stay_zoom.setChecked(True)
        self.assertGreaterEqual(float(win.view.t1_line.value()), t0)
        self.assertLessEqual(float(win.view.t1_line.value()), t1)
        self.assertGreaterEqual(float(win.view.t2_line.value()), t0)
        self.assertLessEqual(float(win.view.t2_line.value()), t1)

    def test_stay_with_zoom_keeps_drag_and_place_then_pins_when_turned_off(self):
        win = self._ruler_window()
        win.ruler_stay_zoom.setChecked(True)
        win.view.set_zoom_fractions(0.10, 0.60)
        win._redisplay()
        win.view.t1_line.setValue(float(win.view.time_viewport.t0) + 0.004)
        win.view.t2_line.setValue(float(win.view.time_viewport.t0) + 0.012)
        t0 = float(win.view.time_viewport.t0)
        span = float(win.view.time_viewport.span)
        f1 = (float(win.view.t1_line.value()) - t0) / span
        f2 = (float(win.view.t2_line.value()) - t0) / span
        win.view.set_zoom_fractions(0.30, 0.80)
        win._redisplay()
        new_t0 = float(win.view.time_viewport.t0)
        new_span = float(win.view.time_viewport.span)
        self.assertAlmostEqual(float(win.view.t1_line.value()), new_t0 + f1 * new_span, places=6)
        self.assertAlmostEqual(float(win.view.t2_line.value()), new_t0 + f2 * new_span, places=6)
        win.ruler_channel.setCurrentText("CH1")
        win.ruler_edges.setValue(4)
        win._place_rulers()
        placed_t1 = float(win.view.t1_line.value())
        placed_t2 = float(win.view.t2_line.value())
        self.assertGreaterEqual(placed_t1, float(win.view.time_viewport.t0) - 1e-9)
        self.assertLessEqual(placed_t2, float(win.view.time_viewport.t1) + 1e-9)
        win.view.set_zoom_fractions(0.15, 0.65)
        win._redisplay()
        self.assertNotAlmostEqual(float(win.view.t1_line.value()), placed_t1, places=5)
        win.ruler_stay_zoom.setChecked(False)
        pinned_t1 = float(win.view.t1_line.value())
        pinned_t2 = float(win.view.t2_line.value())
        win.view.set_zoom_fractions(0.50, 0.90)
        win._redisplay()
        self.assertAlmostEqual(float(win.view.t1_line.value()), pinned_t1, places=6)
        self.assertAlmostEqual(float(win.view.t2_line.value()), pinned_t2, places=6)

    def test_launcher_rebuilds_with_bash(self):
        path = os.path.join(os.path.dirname(__file__), "..", "launch_scope.sh")
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        self.assertIn('bash "$ROOT/scripts/build-libsigrok.sh"', src)
        self.assertIn('-f "$ROOT/scripts/build-libsigrok.sh"', src)
        self.assertNotIn('-x "$ROOT/scripts/build-libsigrok.sh"', src)


if __name__ == "__main__":
    unittest.main()
