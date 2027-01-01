"""Arrow keys zoom and pan only after capture is stopped."""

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


class NavKeyUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def test_arrows_zoom_and_pan_a_stopped_simulator_capture(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        self.addCleanup(win.close)
        win.show()
        win.activateWindow()
        self._app.processEvents()
        win.hw_cb.setCurrentText("Simulator")
        win.start_acq()
        deadline = time.perf_counter() + 2.0
        while time.perf_counter() < deadline and win.view._last_ch1[0] is None:
            self._app.processEvents()
        self.assertIsNotNone(win.view._last_ch1[0])
        win.stop_acq()
        self._app.processEvents()

        QTest.keyClick(win, Qt.Key.Key_Up)
        self._app.processEvents()
        self.assertTrue(win.view.time_viewport.is_zoomed())
        zoomed = win.view.time_viewport.zoom_factor()
        QTest.keyClick(win, Qt.Key.Key_Down)
        self._app.processEvents()
        self.assertLess(win.view.time_viewport.zoom_factor(), zoomed)

        win.view.set_zoom_factor(4.0)
        self._app.processEvents()
        before = win.view.time_viewport.t0
        QTest.keyClick(win, Qt.Key.Key_Right)
        self._app.processEvents()
        self.assertGreater(win.view.time_viewport.t0, before)

        win.math_scale.setFocus()
        self._app.processEvents()
        span = win.view.time_viewport.span
        QTest.keyClick(win.math_scale, Qt.Key.Key_Up)
        self._app.processEvents()
        self.assertAlmostEqual(win.view.time_viewport.span, span)


if __name__ == "__main__":
    unittest.main()
