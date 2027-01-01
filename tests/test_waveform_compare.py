"""Waveform file settings, resampling, and time/voltage error math."""

import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np

from reference_math import (  # noqa: E402
    compare_pair,
    format_compare_summary,
    infer_settings,
    load_waveform_file,
    suggest_hardware_scale,
    suggest_timebase,
    write_waveform_csv,
    write_waveform_json,
    write_waveform_npz,
)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _settings():
    return {
        "sample_rate": 250_000.0,
        "timebase": "1 ms/div",
        "trigger_mode": "Normal",
        "trigger_source": "CH2",
        "trigger_level": 1.25,
        "trigger_slope": "f",
        "title": "Injector",
        "notes": "known good",
        "customer": "Ada",
        "vehicle": "Van",
        "vin": "ABC123",
        "units": "bnc",
        "channels": [
            {
                "name": "CH1", "enabled": True, "vdiv": "2V", "coupling": "DC",
                "probe": "x10 (10:1)", "label": "inj", "probe_factor": 10.0,
            },
            {
                "name": "CH2", "enabled": False, "vdiv": "5V", "coupling": "AC",
                "probe": "x1 (1:1)", "label": "cam", "probe_factor": 1.0,
            },
        ],
    }


def _traces(n=64):
    t = np.arange(n) / 250_000.0
    return {
        "CH1": np.sin(2 * np.pi * 1000.0 * t) + 0.2,
        "CH2": np.cos(2 * np.pi * 500.0 * t),
    }


class SettingsRoundTripTests(unittest.TestCase):
    def _assert_settings(self, loaded):
        settings = loaded.settings
        self.assertAlmostEqual(loaded.sample_rate, 250_000.0, delta=1.0)
        self.assertEqual(settings["timebase"], "1 ms/div")
        self.assertEqual(settings["trigger_mode"], "Normal")
        self.assertEqual(settings["trigger_source"], "CH2")
        self.assertAlmostEqual(float(settings["trigger_level"]), 1.25, places=4)
        self.assertEqual(settings["trigger_slope"], "f")
        self.assertEqual(settings["title"], "Injector")
        self.assertEqual(settings["notes"], "known good")
        self.assertEqual(settings["customer"], "Ada")
        self.assertEqual(settings["vehicle"], "Van")
        self.assertEqual(settings["vin"], "ABC123")
        ch1 = settings["channels"][0]
        ch2 = settings["channels"][1]
        self.assertEqual(ch1["vdiv"], "2V")
        self.assertEqual(ch1["coupling"], "DC")
        self.assertEqual(ch1["probe"], "x10 (10:1)")
        self.assertEqual(ch1["label"], "inj")
        self.assertTrue(ch1["enabled"])
        self.assertEqual(ch2["vdiv"], "5V")
        self.assertEqual(ch2["coupling"], "AC")
        self.assertEqual(ch2["probe"], "x1 (1:1)")
        self.assertEqual(ch2["label"], "cam")
        self.assertFalse(ch2["enabled"])
        self.assertFalse(loaded.inferred)
        self.assertTrue(loaded.explicit_probe)
        shown = loaded.display_y()
        self.assertAlmostEqual(float(shown[0]), float(_traces()["CH1"][0]) * 10.0, places=4)

    def test_view_layout_round_trips_in_csv_npz_and_json(self):
        traces = _traces()
        settings = _settings()
        settings["view_layout"] = {
            "name": "Cam/crank correlation compare",
            "mode": "linked_split",
            "overview_ms_per_div": 20.0,
            "detail_ms_per_div": 1.0,
            "channels": {"CH1": {"ms_per_div": 20.0, "offset": 0.0, "unit": "V", "enabled": True}},
        }
        with tempfile.TemporaryDirectory() as folder:
            for writer, name in (
                (write_waveform_csv, "cap.csv"),
                (write_waveform_npz, "cap.npz"),
                (write_waveform_json, "cap.json"),
            ):
                path = os.path.join(folder, name)
                self.assertTrue(writer(path, traces, settings["sample_rate"], settings), name)
                loaded = load_waveform_file(path)
                self.assertIsNotNone(loaded, name)
                layout = (loaded.settings or {}).get("view_layout")
                self.assertIsInstance(layout, dict, name)
                self.assertEqual(layout.get("mode"), "linked_split", name)
                self.assertAlmostEqual(float(layout.get("detail_ms_per_div")), 1.0)

    def test_csv_npz_and_json_round_trip(self):
        traces = _traces()
        settings = _settings()
        with tempfile.TemporaryDirectory() as folder:
            for writer, name in (
                (write_waveform_csv, "cap.csv"),
                (write_waveform_npz, "cap.npz"),
                (write_waveform_json, "cap.json"),
            ):
                path = os.path.join(folder, name)
                self.assertTrue(writer(path, traces, settings["sample_rate"], settings), name)
                loaded = load_waveform_file(path)
                self.assertIsNotNone(loaded, name)
                self.assertEqual(loaded.units, "bnc", name)
                self._assert_settings(loaded)
                self.assertAlmostEqual(float(loaded.channels["CH1"][3]), float(traces["CH1"][3]), places=4)
                self.assertAlmostEqual(float(loaded.channels["CH2"][4]), float(traces["CH2"][4]), places=4)

    def test_plain_csv_infers_timebase_and_does_not_crash(self):
        rate = 1000.0
        n = 30
        times = np.arange(n) / rate
        volts = np.where((times * 50.0) % 1.0 < 0.5, 5.0, 0.0)
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "plain.csv")
            with open(path, "w", encoding="utf-8") as handle:
                for t, v in zip(times, volts):
                    handle.write(f"{t:.6f},{v:.3f}\n")
            loaded = load_waveform_file(path)
        self.assertIsNotNone(loaded)
        self.assertTrue(loaded.inferred)
        self.assertEqual(loaded.units, "display")
        span = float(loaded.t[-1] - loaded.t[0])
        self.assertEqual(loaded.settings["timebase"], suggest_timebase(span))
        self.assertAlmostEqual(loaded.sample_rate, rate, delta=5.0)
        vdiv, probe = suggest_hardware_scale(float(np.min(volts)), float(np.max(volts)))
        self.assertEqual(loaded.settings["channels"][0]["vdiv"], vdiv)
        self.assertEqual(loaded.settings["channels"][0]["probe"], probe)
        self.assertTrue(np.allclose(loaded.display_y(), volts))
        # No metadata at all still produces a usable scale guess.
        guessed = infer_settings(loaded.t, loaded.display_y())
        self.assertIn(guessed["timebase"], {item for item in (
            "1 us/div", "2 us/div", "10 us/div", "20 us/div", "50 us/div",
            "100 us/div", "200 us/div", "1 ms/div", "2 ms/div", "5 ms/div",
            "10 ms/div", "20 ms/div", "50 ms/div", "100 ms/div",
        )})

    def test_missing_file_returns_none(self):
        self.assertIsNone(load_waveform_file("/tmp/does-not-exist-micsig.csv"))
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "notes.csv")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("# just a comment\nnot,numbers,here\n")
            self.assertIsNone(load_waveform_file(path))


class CompareMathTests(unittest.TestCase):
    def test_resample_and_raw_difference(self):
        ta = np.arange(0.0, 0.02, 1.0 / 50_000.0)
        tb = np.arange(0.0, 0.02, 1.0 / 20_000.0)
        ya = np.sin(2 * np.pi * 400.0 * ta)
        yb = np.sin(2 * np.pi * 400.0 * tb) + 0.3
        result = compare_pair(ta, ya, tb, yb, preset="Raw Diff (A-B)")
        self.assertIsNotNone(result)
        self.assertGreater(len(result["display"]), 100)
        self.assertAlmostEqual(result["delta_vmean"], -0.3, delta=0.02)
        self.assertAlmostEqual(result["rms_v"], 0.3, delta=0.02)
        self.assertLess(abs(result["shift_s"]), 50e-6)

    def test_absolute_error_and_aligned_voltage_fault(self):
        rate = 100_000.0
        t = np.arange(4000) / rate
        b = np.exp(-0.5 * ((t - 0.015) / 0.0015) ** 2) * 5.0
        late_n = 80
        a = np.zeros_like(b)
        a[late_n:] = 0.8 * b[:-late_n]
        raw = compare_pair(t, a, t, b, preset="Raw Diff (A-B)")
        aligned = compare_pair(t, a, t, b, preset="Aligned Voltage Error")
        absolute = compare_pair(t, a, t, b, preset="Abs Error |A-B|")
        self.assertGreater(raw["raw_peak_abs_v"], 1.5)
        self.assertAlmostEqual(aligned["shift_s"], late_n / rate, delta=30e-6)
        self.assertEqual(aligned["shift_direction"], "A late")
        self.assertLess(aligned["aligned_peak_abs_v"], 1.3)
        self.assertGreater(aligned["aligned_peak_abs_v"], 0.7)
        self.assertGreater(aligned["match_pct"], 80.0)
        self.assertLess(aligned["delta_vpp"], -0.5)
        self.assertLess(aligned["delta_vmean"], 0.0)
        self.assertGreaterEqual(float(np.min(absolute["display"])), -1e-9)
        self.assertAlmostEqual(absolute["peak_abs_v"], raw["peak_abs_v"], delta=0.05)
        early = np.zeros_like(b)
        early[:-40] = b[40:]
        early_result = compare_pair(t, early, t, b, preset="Aligned Voltage Error")
        self.assertLess(early_result["shift_s"], 0.0)
        self.assertEqual(early_result["shift_direction"], "A early")
        self.assertAlmostEqual(early_result["shift_s"], -40 / rate, delta=30e-6)

    def test_timing_edges_frequency_and_tolerance(self):
        rate = 100_000.0
        t = np.arange(5000) / rate
        period = 0.002
        b = np.where((np.arange(len(t)) % 200) < 100, 5.0, 0.0)
        delay_n = 20
        a = np.zeros_like(b)
        a[delay_n:] = b[:-delay_n]
        timing = compare_pair(t, a, t, b, preset="Timing / Edge Error")
        self.assertAlmostEqual(timing["shift_s"], delay_n / rate, delta=20e-6)
        self.assertIsNotNone(timing["phase_deg"])
        self.assertLess(abs(timing["phase_deg"]), 90.0)
        self.assertAlmostEqual(timing["delta_freq"] or 0.0, 0.0, delta=15.0)
        self.assertLess(timing["aligned_rms_v"], 0.05)
        self.assertGreater(timing["edge_count"], 4)
        self.assertIsNotNone(timing["max_edge_skew_s"])
        self.assertAlmostEqual(timing["max_edge_skew_s"], delay_n / rate, delta=40e-6)
        self.assertLess(timing["edge_jitter_s"], 80e-6)
        # One edge stretched later on top of the global delay.
        a_stretch = a.copy()
        spike = b.copy()
        spike[1000:1030] = 8.0
        envelope = compare_pair(
            t, spike, t, b, preset="Envelope / Tolerance Check",
            tolerance_v=0.5, tolerance_pct=10.0,
        )
        self.assertGreaterEqual(envelope["excursion_count"], 1)
        self.assertGreater(envelope["excursion_time_s"], 0.0)
        self.assertAlmostEqual(envelope["tolerance_v"], 0.5, places=6)
        self.assertGreater(envelope["aligned_peak_abs_v"], 2.0)
        percent = compare_pair(t, spike, t, b, preset="Envelope / Tolerance Check", tolerance_v=0.0, tolerance_pct=10.0)
        self.assertAlmostEqual(percent["tolerance_v"], 0.5, delta=0.05)
        text = format_compare_summary(timing)
        self.assertIn("Δt", text)
        self.assertIn("Time", text)
        self.assertIn("edge", text.lower())

    def test_short_inputs_return_none(self):
        self.assertIsNone(compare_pair([0, 1], [0, 1], [0, 1], [0, 1]))

    def test_periodic_square_aligns_to_nearest_cycle(self):
        """A small phase offset must not lock onto another cycle.

        A longer record makes a peak one period away slightly taller than the
        true lag. That shift slices the overlap on an edge and reports a
        full-scale error at t = 0, and the raw edge window then misses most
        edges.
        """
        cases = (
            dict(rate=50_000.0, dur=0.05, freq=1006.7, delay=50e-6),
            dict(rate=50_000.0, dur=0.04, freq=1000.0, delay=-80e-6),
            dict(rate=100_000.0, dur=0.01, freq=1000.0, delay=350e-6),
            dict(rate=100_000.0, dur=0.02, freq=1000.0, delay=80e-6),
        )
        high = 2.27
        for case in cases:
            rate = case["rate"]
            freq = case["freq"]
            delay = case["delay"]
            t = np.arange(0.0, case["dur"], 1.0 / rate)
            phase_a = np.mod((t - delay) * freq, 1.0)
            phase_b = np.mod(t * freq, 1.0)
            a = np.where(phase_a < 0.5, high, 0.0)
            b = np.where(phase_b < 0.5, high, 0.0)
            result = compare_pair(t, a, t, b, preset="Aligned Voltage Error")
            self.assertIsNotNone(result, case)
            self.assertLessEqual(abs(result["shift_s"]), (0.5 / freq) + 1e-9, case)
            self.assertAlmostEqual(
                result["shift_s"], delay, delta=(3.0 / rate) + 1e-9, msg=str(case),
            )
            self.assertLess(result["aligned_peak_abs_v"], 0.15 * high, case)
            self.assertGreater(result["match_pct"], 97.0, case)
            shown_t = np.asarray(result["t"], dtype=np.float64)
            shown = np.abs(np.asarray(result["display"], dtype=np.float64))
            self.assertEqual(len(shown_t), len(shown), case)
            at_boundary = (shown_t <= shown_t[0] + 2e-4) | (shown_t >= shown_t[-1] - 2e-4)
            self.assertGreater(int(np.count_nonzero(at_boundary)), 0, case)
            self.assertLess(float(np.max(shown[at_boundary])), 0.15 * high, case)
            self.assertGreaterEqual(result["edge_count"], 8, case)
            self.assertLessEqual(
                result["unmatched_edges"],
                max(4, result["edge_count"] // 5),
                case,
            )


class ScopeDropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtCore import QPointF, Qt
        from PyQt6.QtGui import QDropEvent
        from PyQt6.QtWidgets import QApplication

        cls._Qt = Qt
        cls._QPointF = QPointF
        cls._QDropEvent = QDropEvent
        cls._app = QApplication.instance() or QApplication([])
        cls._app.setStyle("Fusion")

    def _window(self):
        from PyQt6.QtCore import QSettings

        from main import OscilloscopeWindow

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        settings = QSettings(os.path.join(folder.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(folder.name, "my"))
        self.addCleanup(win.close)
        win.show()
        self._app.processEvents()
        return win, folder.name

    def test_drop_applies_settings_and_compare_without_blocking(self):
        from PyQt6.QtCore import QEvent, QMimeData, QUrl

        win, folder = self._window()
        path = os.path.join(folder, "known.csv")
        n = 2000
        rate = 100_000.0
        traces = {"CH1": np.sin(2 * np.pi * 1000.0 * np.arange(n) / rate)}
        settings = _settings()
        settings["sample_rate"] = rate
        settings["timebase"] = "2 ms/div"
        self.assertTrue(write_waveform_csv(path, traces, rate, settings))
        self.assertTrue(win.apply_settings_cb.isChecked())
        started = time.monotonic()
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path)])

        class _Event:
            def __init__(self, etype, data):
                self._type = etype
                self._data = data
                self.accepted = False

            def type(self):
                return self._type

            def mimeData(self):
                return self._data

            def acceptProposedAction(self):
                self.accepted = True

        drag = _Event(QEvent.Type.DragEnter, mime)
        self.assertTrue(win.eventFilter(win.view, drag))
        self.assertTrue(drag.accepted)
        drop = _Event(QEvent.Type.Drop, mime)
        self.assertTrue(win.eventFilter(win.view, drop))
        self._app.processEvents()
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.0)
        self.assertEqual(win.tb_cb.currentText(), "2 ms/div")
        self.assertEqual(win.ch_vdiv[0].currentText(), "2V")
        self.assertEqual(win.ch_coup[0].currentText(), "DC")
        self.assertEqual(win.ch_probe[0].currentText(), "x10 (10:1)")
        self.assertEqual(win.ch_label[0].text(), "inj")
        self.assertEqual(win.src_cb.currentText(), "CH2")
        self.assertEqual(win.edge_cb.currentIndex(), 1)
        self.assertAlmostEqual(win.lvl_spin.value(), 1.25, places=3)
        self.assertEqual(win.mode_cb.currentText(), "Normal")
        self.assertEqual(win.usb_worker.settings["timebase"], "2ms")
        self.assertEqual(win.usb_worker.settings["triggerslope"], "f")
        self.assertEqual(win._compare_preset, "Aligned Voltage Error")
        self.assertEqual(win.compare_source_a.currentText(), "CH1")
        self.assertEqual(win.compare_source_b.currentText(), "Ref A")
        self.assertIsNotNone(win.view._refs.get("A"))
        rx, ry = win.view.curves["REFA"].getData()
        self.assertGreater(len(ry), 10)
        self.assertIn("inj", win.ch_label[0].text())
        # File samples are BNC; the view multiplies the reference by the saved 10X probe.
        # Feed the same BNC samples so on-screen CH1 uses that probe too.
        win.on_frame({"CH1": traces["CH1"], "CH2": np.zeros(n)}, rate)
        self._app.processEvents()
        result = win.view._compare_result
        self.assertIsNotNone(result)
        self.assertGreater(result["match_pct"], 90.0)
        self.assertIn("Δt", win.compare_summary.text())
        self.assertIn(win._compare_preset, win.compare_summary.text())
        win._set_compare_preset("Timing / Edge Error")
        self._app.processEvents()
        self.assertEqual(win._compare_preset, "Timing / Edge Error")
        self.assertEqual(win._math_mode, "Off")
        self.assertIn("Time", win.compare_summary.text())
        tx, ty = win.view.curves["MATH"].getData()
        self.assertGreater(len(ty), 10)

    def test_two_files_ref_pair_and_apply_can_be_disabled(self):
        win, folder = self._window()
        rate = 50_000.0
        t = np.arange(2500) / rate
        a = np.sin(2 * np.pi * 200.0 * (t - 0.0003))
        b = np.sin(2 * np.pi * 200.0 * t)
        path_a = os.path.join(folder, "a.csv")
        path_b = os.path.join(folder, "b.csv")
        with open(path_a, "w", encoding="utf-8") as handle:
            handle.write("# timebase: 5 ms/div\n# units: display\n")
            for ts, value in zip(t, a):
                handle.write(f"{ts:.9g},{value:.6g}\n")
        with open(path_b, "w", encoding="utf-8") as handle:
            for ts, value in zip(t, b):
                handle.write(f"{ts:.9g},{value:.6g}\n")
        win.apply_settings_cb.setChecked(False)
        win._set_timebase("1 ms/div")
        win.dropEvent(self._make_drop([path_a, path_b]))
        self._app.processEvents()
        self.assertEqual(win.tb_cb.currentText(), "1 ms/div")
        self.assertEqual(win.compare_source_a.currentText(), "Ref A")
        self.assertEqual(win.compare_source_b.currentText(), "Ref B")
        self.assertIsNotNone(win.view._refs.get("A"))
        self.assertIsNotNone(win.view._refs.get("B"))
        result = win.view._compare_result
        self.assertIsNotNone(result)
        self.assertAlmostEqual(result["shift_s"], 0.0003, delta=40e-6)
        self.assertEqual(result["shift_direction"], "A late")
        self.assertGreater(result["match_pct"], 90.0)
        win._set_compare_preset("Abs Error |A-B|")
        self.assertGreaterEqual(float(np.nanmin(win.view._compare_result["display"])), -1e-8)
        win._clear_reference()
        self.assertIsNone(win.view._refs.get("A"))
        _xa, ya = win.view.curves["REFA"].getData()
        self.assertTrue(ya is None or len(ya) == 0)

    def _y_span(self, win):
        _xr, yr = win.view.viewRange()
        return float(yr[0]), float(yr[1]), float(yr[1] - yr[0])

    def _assert_vertical_fit(self, win):
        y0, y1, span = self._y_span(win)
        self.assertEqual(win.screen_vdiv_cb.currentText(), "Auto")
        self.assertIsNone(win._screen_vdiv)
        self.assertGreater(y0, -15.0)
        self.assertLess(y1, 15.0)
        self.assertLess(span, 16.0)
        pieces = []
        for key in ("CH1", "REFA", "MATH"):
            _x, y = win.view.curves[key].getData()
            if y is None or len(y) == 0:
                continue
            finite = np.asarray(y, dtype=np.float64)
            finite = finite[np.isfinite(finite)]
            if len(finite) == 0:
                continue
            self.assertGreaterEqual(float(np.min(finite)), y0 - 1e-3, key)
            self.assertLessEqual(float(np.max(finite)), y1 + 1e-3, key)
            pieces.append(finite)
        self.assertGreaterEqual(len(pieces), 1)
        joined = np.concatenate(pieces)
        pp = float(np.max(joined) - np.min(joined))
        self.assertGreater(pp, 1.5)
        self.assertGreater(pp / span, 0.45)
        self.assertLessEqual(pp / span, 0.82)

    def test_drop_fits_low_voltage_square_on_auto_scale(self):
        """A ~2.3 V square dropped onto the default 5 V/div Auto grid must fill the plot."""
        win, folder = self._window()
        traces, rate = win.sim_worker._generate_frame()
        win.on_frame(traces, rate)
        self._app.processEvents()
        y0, y1, span = self._y_span(win)
        self.assertEqual(win.screen_vdiv_cb.currentText(), "Auto")
        self.assertEqual(win.ch_probe[0].currentText(), "x1 (1:1)")
        self.assertEqual(win.ch_vdiv[0].currentText(), "5V")
        self.assertAlmostEqual(span, 40.0, delta=0.5)
        self.assertLess(y0, -15.0)
        self.assertGreater(y1, 15.0)

        # Metadata keeps the wide 1 V/div × 10X front end. The plot still has to fit.
        path = os.path.join(folder, "square.npz")
        t = np.arange(int(0.02 * rate)) / rate
        bnc = np.where(np.mod(t * 1000.0, 1.0) < 0.5, 0.227, 0.0)
        settings = _settings()
        settings["sample_rate"] = float(rate)
        settings["timebase"] = "1 ms/div"
        settings["units"] = "bnc"
        settings["channels"] = [{
            "name": "CH1", "enabled": True, "vdiv": "1V", "coupling": "DC",
            "probe": "x10 (10:1)", "label": "sq", "probe_factor": 10.0,
        }]
        self.assertTrue(write_waveform_npz(path, {"CH1": bnc}, rate, settings))
        win.dropEvent(self._make_drop([path]))
        self._app.processEvents()
        self.assertEqual(win.ch_vdiv[0].currentText(), "1V")
        self.assertEqual(win.ch_probe[0].currentText(), "x10 (10:1)")
        _x, ref_y = win.view.curves["REFA"].getData()
        self.assertGreater(float(np.max(ref_y) - np.min(ref_y)), 2.0)
        self._assert_vertical_fit(win)

        # Plain CSV has no V/div. Inference must not leave a mismatched Auto grid.
        win2, folder2 = self._window()
        traces, rate = win2.sim_worker._generate_frame()
        win2.on_frame(traces, rate)
        self._app.processEvents()
        _y0, _y1, wide = self._y_span(win2)
        self.assertAlmostEqual(wide, 40.0, delta=0.5)
        csv_path = os.path.join(folder2, "plain.csv")
        tt = np.arange(0.0, 0.02, 1.0 / 100_000.0)
        volts = np.where(np.mod(tt * 1000.0, 1.0) < 0.5, 2.30, 0.0)
        with open(csv_path, "w", encoding="utf-8") as handle:
            for ts, value in zip(tt, volts):
                handle.write(f"{ts:.9g},{value:.6g}\n")
        win2.dropEvent(self._make_drop([csv_path]))
        self._app.processEvents()
        self.assertEqual(win2.ch_probe[0].currentText(), "x1 (1:1)")
        self._assert_vertical_fit(win2)

    def test_known_good_npz_drop_infers_scale(self):
        win, _folder = self._window()
        path = os.path.join(ROOT, "references", "auto_cop_ignition_primary_known_good.npz")
        win.dropEvent(self._make_drop([path]))
        self._app.processEvents()
        self.assertEqual(win.ch_vdiv[0].currentText(), "5V")
        self.assertEqual(win.ch_probe[0].currentText(), "x10 (10:1)")
        self.assertEqual(win.tb_cb.currentText(), "1 ms/div")
        self.assertEqual(win._compare_preset, "Aligned Voltage Error")
        self.assertTrue(win._docks["Reference / Auto-Verify"].isVisible())

    def test_apply_while_simulator_runs_returns_immediately(self):
        win, _folder = self._window()
        win.hw_cb.setCurrentText("Simulator")
        win.start_acq()
        self._app.processEvents()
        started = time.monotonic()
        win.apply_file_settings({
            "timebase": "10 ms/div",
            "trigger_mode": "Auto",
            "trigger_source": "CH1",
            "trigger_slope": "r",
            "trigger_level": 0.5,
            "channels": [{
                "name": "CH1", "enabled": True, "vdiv": "1V",
                "coupling": "DC", "probe": "x10 (10:1)", "label": "cal",
            }],
        })
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.4)
        self.assertEqual(win.tb_cb.currentText(), "10 ms/div")
        self.assertEqual(win.sim_worker.settings["timebase"], "10ms")
        self.assertTrue(win.sim_worker.isRunning())
        win.stop_acq()
        self.assertFalse(win.sim_worker.running)
        win._shutdown_workers()
        win._wait_workers(1000)
        self.assertFalse(win.sim_worker.isRunning())

    def _make_drop(self, paths):
        from PyQt6.QtCore import QMimeData, QUrl

        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(path) for path in paths])
        event = self._QDropEvent(
            self._QPointF(8, 8),
            self._Qt.DropAction.CopyAction,
            mime,
            self._Qt.MouseButton.LeftButton,
            self._Qt.KeyboardModifier.NoModifier,
        )
        # QDropEvent does not keep the Python mime object alive.
        event._mime = mime
        return event


if __name__ == "__main__":
    unittest.main()
