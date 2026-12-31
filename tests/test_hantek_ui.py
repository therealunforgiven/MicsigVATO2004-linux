"""Headless Qt checks for 8-channel layouts and detachable plot windows."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "ui"))

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from driver_api import SOURCE_HANTEK_SIM, SOURCE_MICSIG, SOURCE_SIM  # noqa: E402
from hantek1008c.simulator import generate_automotive_frame  # noqa: E402
from main import OscilloscopeWindow  # noqa: E402
from multi_view import LAYOUT_SPLIT, LAYOUT_STACKED  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class HantekUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _window(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my_tests"))
        self.addCleanup(win.close)
        win.show()
        self._app.processEvents()
        return win

    def test_micsig_stays_four_channel_and_hantek_sim_opens_eight(self):
        win = self._window()
        self.assertEqual([btn.text() for btn in win.ch_tb], ["CH1", "CH2", "CH3", "CH4"])
        self.assertEqual(win.hw_cb.currentText(), SOURCE_MICSIG)
        self.assertIn(SOURCE_SIM, [win.hw_cb.itemText(i) for i in range(win.hw_cb.count())])
        win.hw_cb.setCurrentText(SOURCE_MICSIG)
        self._app.processEvents()
        self.assertEqual([btn.text() for btn in win.ch_tb], ["CH1", "CH2", "CH3", "CH4"])
        self.assertFalse(win._ch_tb_all[4].isVisible())

        win.hw_cb.setCurrentText(SOURCE_HANTEK_SIM)
        self._app.processEvents()
        self.assertEqual([btn.text() for btn in win.ch_tb], [f"CH{i}" for i in range(1, 9)])
        self.assertTrue(all(btn.isVisible() for btn in win.ch_tb))
        traces, rate = generate_automotive_frame(noise=0.0)
        stats = win.on_frame(traces, rate)
        self.assertIn("CH8", stats)
        self.assertIn("CH1", stats)

        win._set_layout_mode(LAYOUT_STACKED)
        self._app.processEvents()
        self.assertTrue(win.stacked_view.isVisible())
        self.assertFalse(win.view.isVisible())
        win._set_layout_mode(LAYOUT_SPLIT)
        self._app.processEvents()
        self.assertTrue(win.split_view.isVisible())

        pop = win._pop_out_high_channels()
        self._app.processEvents()
        self.assertTrue(pop.isVisible())
        win.on_frame(traces, rate)
        self._app.processEvents()
        win._close_popout()
        self._app.processEvents()
        self.assertIsNone(win._popout)

        win._apply_monitor_preset("Dual: CH1–4 | CH5–8")
        self._app.processEvents()
        self.assertIsNotNone(win._popout)
        win._apply_monitor_preset("Single Screen")
        self._app.processEvents()
        self.assertIsNone(win._popout)

        win.hw_cb.setCurrentText(SOURCE_SIM)
        self._app.processEvents()
        self.assertEqual([btn.text() for btn in win.ch_tb], ["CH1", "CH2", "CH3", "CH4"])
        self.assertTrue(win.view.isVisible())

    def test_eight_channel_controls_stay_in_ch1_to_ch8_order(self):
        win = self._window()
        expected = [f"CH{i}" for i in range(1, 9)]
        win.hw_cb.setCurrentText(SOURCE_HANTEK_SIM)
        self._app.processEvents()

        toolbar = []
        for act in win.toolbar.actions():
            widget = win.toolbar.widgetForAction(act)
            if (
                widget is not None
                and hasattr(widget, "text")
                and str(widget.objectName()).startswith("chBtn")
                and str(widget.text()).startswith("CH")
            ):
                if act.isVisible():
                    toolbar.append(widget.text())
        self.assertEqual(toolbar, expected)
        self.assertEqual([btn.text() for btn in win.ch_tb], expected)
        self.assertEqual([box.text() for box in win.ch_en], expected)
        self.assertEqual([win.src_cb.itemText(i) for i in range(win.src_cb.count())], expected)

        stacked = []
        layout = win.stacked_view.layout()
        for index in range(layout.count()):
            plot = layout.itemAt(index).widget()
            stacked.append(plot.getAxis("left").labelText)
        self.assertEqual(stacked, expected)
        self.assertEqual([curve.name() for curve in win.split_view.low.listDataItems()], expected[:4])
        self.assertEqual([curve.name() for curve in win.split_view.high.listDataItems()], expected[4:])

        traces, rate = generate_automotive_frame(noise=0.0)
        # Feed channels out of order; the status strip and HUD must still read CH1..CH8.
        shuffled = {name: traces[name] for name in reversed(expected)}
        stats = win.on_frame(shuffled, rate)
        readout_order = [part.split(":")[0] for part in win._format_readout(stats).split("   ||   ")]
        self.assertEqual(readout_order, expected)
        html = win.view.hud_text.textItem.toHtml()
        positions = [html.find(f">{name}<") if f">{name}<" in html else html.find(name) for name in expected]
        self.assertTrue(all(pos >= 0 for pos in positions), html)
        self.assertEqual(positions, sorted(positions))

    def test_hantek_sim_keeps_trigger_off_hires_and_popout_in_sync(self):
        win = self._window()
        win.hw_cb.setCurrentText(SOURCE_HANTEK_SIM)
        self._app.processEvents()
        self.assertEqual(win.mode_cb.currentText(), "Off")
        self.assertFalse(win.view.trig_line.isVisible())
        traces, rate = generate_automotive_frame(noise=0.0)
        win.on_frame(traces, rate)
        pop = win._pop_out_high_channels()
        self._app.processEvents()
        win.act_hires.setChecked(True)
        self._app.processEvents()
        self.assertTrue(win.view._hires_display)
        drawn, _y = pop.curves["CH5"].getData()
        self.assertIsNotNone(drawn)
        self.assertGreater(len(drawn), 0)
        win.mode_cb.setCurrentText("Auto")
        self._app.processEvents()
        self.assertTrue(win.view.trig_line.isVisible())
        win._close_popout()


if __name__ == "__main__":
    unittest.main()
