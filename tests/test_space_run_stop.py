"""Space toggles Run/Stop without stealing keys from text and number fields."""

import os
import sys
import tempfile
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "ui"))

from PyQt6.QtCore import QSettings, Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from main import OscilloscopeWindow  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class SpaceRunStopTests(unittest.TestCase):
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
        win.activateWindow()
        win.raise_()
        self._app.processEvents()
        return win

    def _wait_for_frame(self, win, timeout=2.0):
        deadline = time.perf_counter() + timeout
        while time.perf_counter() < deadline and win.view._last_ch1[0] is None:
            self._app.processEvents()
        self.assertIsNotNone(win.view._last_ch1[0])

    def test_space_shortcut_is_listed_on_run_stop_and_in_help(self):
        win = self._window()
        self.assertIn("Space", win.run_btn.toolTip())
        self.assertIn("Space", win.stop_btn.toolTip())
        help_menu = None
        for action in win.menuBar().actions():
            if action.text() == "Help":
                help_menu = action.menu()
        self.assertIsNotNone(help_menu)
        labels = [action.text() for action in help_menu.actions()]
        self.assertIn("Keyboard Shortcuts", labels)

    def test_space_freezes_simulator_and_keeps_zoom_pan_and_measurements(self):
        win = self._window()
        win.hw_cb.setCurrentText("Simulator")
        win.buf_cb.setCurrentText("1M")
        win.start_acq()
        self._wait_for_frame(win)
        # Give the ring a little history so pan has somewhere to go.
        deadline = time.perf_counter() + 0.4
        while time.perf_counter() < deadline:
            self._app.processEvents()
        frozen = win.view._last_ch1[1].copy()
        QTest.keyClick(win, Qt.Key.Key_Space)
        self._app.processEvents()
        self.assertFalse(win.sim_worker.running)
        self.assertIsNotNone(win.view._last_ch1[1])

        win.zoom_slider.setValue(600)
        self._app.processEvents()
        self.assertTrue(win.view.time_viewport.is_zoomed())
        win.box_zoom_btn.setChecked(True)
        self.assertTrue(win.view._box_zoom)
        win.box_zoom_btn.setChecked(False)
        win.pan_slider.setValue(200)
        self._app.processEvents()
        self.assertFalse(win._pan_follow)
        win.reset_zoom_btn.click()
        self._app.processEvents()
        self.assertFalse(win.view.time_viewport.is_zoomed())
        stats = win.on_frame(win._last_traces, win._last_rate, from_pan=True)
        self.assertIn("CH1", stats)
        self.assertGreater(stats["CH1"]["vpp"], 0.0)
        self.assertEqual(len(frozen), len(win.view._last_ch1[1]))

        win.view._last_ch1 = (None, None)
        QTest.keyClick(win, Qt.Key.Key_Space)
        self._wait_for_frame(win)
        self.assertTrue(win.sim_worker.running)
        win.stop_acq()

    def test_space_does_not_toggle_while_typing_in_math_or_vdiv(self):
        win = self._window()
        win.hw_cb.setCurrentText("Simulator")
        win.start_acq()
        self._wait_for_frame(win)
        win.math_scale.setFocus()
        self._app.processEvents()
        QTest.keyClick(win.math_scale, Qt.Key.Key_Space)
        self._app.processEvents()
        self.assertTrue(win.sim_worker.running)
        win.ch_label[0].setFocus()
        self._app.processEvents()
        QTest.keyClick(win.ch_label[0], Qt.Key.Key_Space)
        self._app.processEvents()
        self.assertTrue(win.sim_worker.running)
        win.ch_vdiv[0].setFocus()
        self._app.processEvents()
        QTest.keyClick(win.ch_vdiv[0], Qt.Key.Key_Space)
        self._app.processEvents()
        self.assertTrue(win.sim_worker.running)
        win.stop_acq()


if __name__ == "__main__":
    unittest.main()
