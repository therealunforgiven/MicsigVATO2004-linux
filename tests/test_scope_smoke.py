"""Headless PyQt smoke test for the oscilloscope window."""

import inspect
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from PyQt6.QtCore import QSettings, Qt
from PyQt6.QtWidgets import QApplication

import main as main_mod  # noqa: E402
import waveform_view as waveform_mod  # noqa: E402
from driver_api import SOURCE_MICSIG, SOURCE_SIM  # noqa: E402
from main import OscilloscopeWindow  # noqa: E402
from reference_math import PROBE_SCALES  # noqa: E402
from waveform_view import CH_COLORS  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class SourceRegressionTests(unittest.TestCase):
    def test_waveform_view_no_longer_shadows_itself(self):
        src = inspect.getsource(waveform_mod)
        self.assertEqual(src.count("def load_reference_npz"), 1)
        self.assertEqual(src.count("def _update_hud"), 1)
        self.assertNotIn("math_diff", src)
        self.assertNotIn("/ 10.0", src)
        self.assertNotIn("/ 10)", src)

    def test_main_wires_numpy_drops_and_trigger_spin(self):
        src = inspect.getsource(main_mod)
        self.assertIn("import numpy as np", src)
        self.assertIn("setAcceptDrops(True)", src)
        self.assertNotIn("self.trig_lvl", src)
        self.assertIn("STM32Worker", src)
        self.assertIn("GraphingMeterView", src)


class ScopeSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _window(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        user = os.path.join(tmp.name, "my_tests")
        win = OscilloscopeWindow(settings=settings, user_test_dir=user)
        self.addCleanup(win.close)
        win.show()
        self._app.processEvents()
        return win

    def test_all_four_channels_default_to_5v_div(self):
        win = self._window()
        self.assertEqual(
            [box.currentText() for box in win.ch_vdiv[:4]],
            ["5V", "5V", "5V", "5V"],
        )
        win.ch_vdiv[0].setCurrentText("1V")
        again = self._window()
        self.assertEqual(again.ch_vdiv[0].currentText(), "5V")
        self.assertEqual(
            [box.currentText() for box in again.ch_vdiv[:4]],
            ["5V", "5V", "5V", "5V"],
        )

    def test_all_four_channels_default_to_x1_probe(self):
        win = self._window()
        self.assertEqual(
            [box.currentText() for box in win.ch_probe[:4]],
            ["x1 (1:1)", "x1 (1:1)", "x1 (1:1)", "x1 (1:1)"],
        )

    def test_launch_defaults_to_live_usb_and_keeps_simulator(self):
        win = self._window()
        self.assertEqual(win.hw_cb.currentText(), SOURCE_MICSIG)
        self.assertIs(win.active_worker(), win.usb_worker)
        sources = [win.hw_cb.itemText(i) for i in range(win.hw_cb.count())]
        self.assertIn(SOURCE_SIM, sources)
        checked = [act.text() for act in win._src_group.actions() if act.isChecked()]
        self.assertEqual(checked, [SOURCE_MICSIG])
        win.hw_cb.setCurrentText(SOURCE_SIM)
        self._app.processEvents()
        self.assertEqual(win.hw_cb.currentText(), SOURCE_SIM)
        self.assertIs(win.active_worker(), win.sim_worker)

    def test_window_frames_tests_references_and_workspace(self):
        win = self._window()
        self.assertTrue(win.acceptDrops())
        self.assertTrue(hasattr(win, "lvl_spin"))
        self.assertFalse(hasattr(win, "trig_lvl"))
        titles = [act.text().replace("&", "") for act in win.menuBar().actions()]
        for name in ("File", "Edit", "View", "Tests", "Math & Decoders", "Tools", "Help"):
            self.assertIn(name.replace("&", ""), titles)
        for dock in win._docks.values():
            self.assertFalse(dock.isVisible(), dock.windowTitle())

        # Default simulator frame, then every guided test.
        traces, rate = win.sim_worker._generate_frame()
        stats = win.on_frame(traces, rate)
        self.assertIn("CH1", stats)

        expectations = {
            "cal-square-1khz": lambda s: 1.6 < s["CH1"]["vpp"] < 3.0 and 900 < (s["CH1"]["freq"] or 0) < 1100,
            "crank-cam-60-2": lambda s: s["CH1"]["vpp"] > 4.0,
            "fuel-injector-voltage-current": lambda s: 40.0 < s["CH1"]["vpp"] < 120.0,
            "can-high-500kbps": lambda s: s["CH1"]["vpp"] > 0.5 and "MATH" in s,
            "lin-bus-19k2": lambda s: s["CH1"]["vpp"] > 5.0,
            "alternator-diode-ripple": lambda s: s["CH1"]["vpp"] > 0.4,
            "hvac-compressor-pwm": lambda s: s["CH1"]["vpp"] > 15.0,
        }
        for test in win.registry.tests:
            win.apply_guided_test(test)
            self._app.processEvents()
            frame, rate = win.sim_worker._generate_frame()
            stats = win.on_frame(frame, rate)
            self._app.processEvents()
            self.assertIn("CH1", stats, test.id)
            if test.id in expectations:
                self.assertTrue(expectations[test.id](stats), f"{test.id} stats {stats.get('CH1')}")
            if test.decoder == "CAN":
                self.assertGreater(win.decoder_table.rowCount(), 0)
                blob = " ".join(
                    win.decoder_table.item(row, 2).text() for row in range(win.decoder_table.rowCount())
                )
                self.assertIn("0x123", blob)
            if test.decoder == "LIN":
                self.assertGreater(win.decoder_table.rowCount(), 0)
                blob = " ".join(
                    win.decoder_table.item(row, 2).text() for row in range(win.decoder_table.rowCount())
                )
                self.assertIn("0x14", blob)
            if test.reference:
                self.assertIsNotNone(win.view._ref_data)
            self.assertIn(test.title, win.guide.toPlainText())
            if test.id == "cal-square-1khz":
                self.assertEqual(win.badge_word.text(), "PASS")

        # Measurement picker is honored by the HUD (the shadowed HUD ignored it).
        win._set_metric_checks(["PK-PK"])
        html = win.view.hud_text.textItem.toHtml()
        self.assertIn("PK-PK", html)
        self.assertNotIn("CMean", html)

        # 1X probe must not be divided by 10: crank was already checked above.
        win.apply_guided_test(win.registry.get("crank-cam-60-2"))
        self.assertEqual(PROBE_SCALES[win.ch_probe[0].currentText()], 1.0)

        # Reference load + auto-setup for the high-voltage COP capture.
        cop = os.path.join(ROOT, "references", "auto_cop_ignition_primary_known_good.npz")
        meta = win._apply_reference_file(cop, auto_setup=True)
        self.assertIsNotNone(meta)
        self.assertEqual(meta.get("title"), "Known-Good COP Ignition Primary")
        self.assertEqual(win.ch_vdiv[0].currentText(), "5V")
        self.assertEqual(win.ch_probe[0].currentText(), "x10 (10:1)")
        self.assertEqual(win._math_mode, "CH1 vs REF (Auto-Verify)")
        loaded = win.view.load_reference_npz(cop)
        self.assertTrue(hasattr(loaded, "get"))
        self.assertGreater(loaded.get("_vmax", 0), 100)

        # Ring buffer uses numpy, pan scrubs, panels toggle, workspace resets.
        win.buf_cb.setCurrentText("1M (10x Disk/RAM)")
        frame, rate = win.sim_worker._generate_frame()
        win.on_frame(frame, rate)
        win.on_frame(frame, rate)
        win.pan_slider.setValue(0)
        self._app.processEvents()
        win.buf_cb.setCurrentText("100k (Live Frame)")

        for dock in win._docks.values():
            dock.setVisible(True)
            self._app.processEvents()
            dock.setVisible(False)
        win.act_rulers.setChecked(True)
        win.act_rulers.setChecked(False)
        win.act_grid.setChecked(False)
        win.act_grid.setChecked(True)
        win.act_pan.setChecked(False)
        self.assertFalse(win.pan_bar.isVisible())
        win.act_pan.setChecked(True)
        win.hw_cb.setCurrentText("Custom STM32 USB CDC")
        self.assertIs(win.active_worker(), win.stm_worker)
        win.hw_cb.setCurrentText("Live USB VTO2004")
        self.assertIs(win.active_worker(), win.usb_worker)
        win.hw_cb.setCurrentText("Simulator")
        self.assertIs(win.active_worker(), win.sim_worker)

        win._copy_plot()
        win._copy_data()
        win.new_session()
        win.apply_default_workspace()
        self._app.processEvents()
        for dock in win._docks.values():
            self.assertFalse(dock.isVisible(), dock.windowTitle())
        self.assertTrue(win.pan_bar.isVisible())
        self.assertFalse(win.view.t1_line.isVisible())

    def test_toolbar_channel_buttons_stay_synced(self):
        win = self._window()
        self.assertEqual([btn.text() for btn in win.ch_tb], ["CH1", "CH2", "CH3", "CH4"])
        # Default: CH1 on, the others off. Active buttons are filled with the trace color.
        self.assertTrue(win.ch_tb[0].isChecked())
        self.assertTrue(win.ch_en[0].isChecked())
        self.assertTrue(all(not win.ch_tb[i].isChecked() for i in range(1, 4)))
        for i, name in enumerate(("CH1", "CH2", "CH3", "CH4")):
            sheet = win.ch_tb[i].styleSheet()
            self.assertIn(CH_COLORS[name], sheet)
            if win.ch_tb[i].isChecked():
                self.assertIn(f"background: {CH_COLORS[name]}", sheet)
            else:
                self.assertIn("background: #0D1117", sheet)

        win.ch_tb[1].click()
        self._app.processEvents()
        self.assertTrue(win.ch_tb[1].isChecked())
        self.assertTrue(win.ch_en[1].isChecked())
        self.assertIn(f"background: {CH_COLORS['CH2']}", win.ch_tb[1].styleSheet())

        win.ch_en[1].click()
        self._app.processEvents()
        self.assertFalse(win.ch_tb[1].isChecked())
        self.assertFalse(win.ch_en[1].isChecked())

        win.ch_tb[2].click()
        win.ch_tb[3].click()
        self.assertTrue(win.ch_en[2].isChecked())
        self.assertTrue(win.ch_en[3].isChecked())
        win.ch_en[2].setChecked(False)
        win.ch_en[3].setChecked(False)
        self.assertFalse(win.ch_tb[2].isChecked())
        self.assertFalse(win.ch_tb[3].isChecked())

        crank = win.registry.get("crank-cam-60-2")
        win.apply_guided_test(crank)
        for index, ch in enumerate(crank.channels):
            self.assertEqual(win.ch_en[index].isChecked(), ch.enabled)
            self.assertEqual(win.ch_tb[index].isChecked(), ch.enabled)
        self.assertTrue(all(btn.isChecked() for btn in win.ch_tb))

        cal = win.registry.get("cal-square-1khz")
        win.apply_guided_test(cal)
        self.assertTrue(win.ch_tb[0].isChecked() and win.ch_en[0].isChecked())
        self.assertTrue(all(not win.ch_tb[i].isChecked() and not win.ch_en[i].isChecked() for i in range(1, 4)))

        can = win.registry.get("can-high-500kbps")
        win.apply_guided_test(can)
        self.assertEqual(
            [btn.isChecked() for btn in win.ch_tb],
            [ch.enabled for ch in can.channels],
        )

        win.ch_tb[0].click()
        self.assertFalse(win.ch_en[0].isChecked())
        cop = os.path.join(ROOT, "references", "auto_cop_ignition_primary_known_good.npz")
        win._apply_reference_file(cop, auto_setup=True)
        self.assertTrue(win.ch_en[0].isChecked())
        self.assertTrue(win.ch_tb[0].isChecked())
        self.assertIn(f"background: {CH_COLORS['CH1']}", win.ch_tb[0].styleSheet())


if __name__ == "__main__":
    unittest.main()
