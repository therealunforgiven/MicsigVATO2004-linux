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
        self.assertEqual(win.hw_cb.currentText(), SOURCE_SIM)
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


if __name__ == "__main__":
    unittest.main()
