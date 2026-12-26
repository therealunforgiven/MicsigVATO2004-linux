"""Dragging the trigger line down through negative volts and back up.

Live frames re-centre the view on every frame, and the line used to be
unclamped. Dragging past the bottom of the screen left the level (for example
-311 mV at 50 mV/div) where the mouse could not reach it, and view jitter
mid-drag made the line miss the mouse.
"""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np
from PyQt6.QtCore import QPoint, QPointF, QSettings, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from main import OscilloscopeWindow  # noqa: E402


class TriggerDragTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = QApplication.instance() or QApplication([])
        cls._app.setStyle("Fusion")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        self.win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        self.addCleanup(self.win.close)
        self.win.show()
        self.win.resize(1360, 820)
        self.win.buf_cb.setCurrentText("100k (Live Frame)")
        self.win.ch_probe[0].setCurrentText("x1 (1:1)")
        self.rng = np.random.default_rng(1)
        self.view = self.win.view
        self.vb = self.view.getViewBox()
        self.frame()
        self.win.screen_vdiv_cb.setCurrentText("50 mV/div")
        self._app.processEvents()
        # Trigger defaults to Off since main hid the line for free-run,
        # so switch to Auto to make the trigger line visible and draggable.
        self.win.mode_cb.setCurrentText("Auto")
        self.win.lvl_spin.setValue(0.0)
        self._app.processEvents()

    def frame(self):
        """A small square wave whose DC offset jitters, so the view re-centres."""
        t = np.arange(4000)
        y = 0.02 * np.sign(np.sin(t / 100.0)) + self.rng.normal(0, 0.004, t.size) + self.rng.normal(0, 0.02)
        self.win.on_frame({"CH1": y}, 100000.0)
        self._app.processEvents()

    def y_range(self):
        lo, hi = self.vb.viewRange()[1]
        return min(lo, hi), max(lo, hi)

    def pixel(self, volts):
        x = sum(self.vb.viewRange()[0]) / 2.0
        return self.view.mapFromScene(self.vb.mapViewToScene(QPointF(x, volts)))

    def drag_to(self, volts, steps=12, beyond_px=0):
        """Press on the line and drag to a voltage (optionally beyond it) with live frames."""
        vp = self.view.viewport()
        start = self.pixel(float(self.view.trig_line.value()))
        QTest.mousePress(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
        end_y = self.pixel(volts).y() + beyond_px
        pt = start
        for i in range(1, steps + 1):
            pt = QPoint(start.x(), int(start.y() + (end_y - start.y()) * i / steps))
            QTest.mouseMove(vp, pt)
            self._app.processEvents()
            self.frame()
        QTest.mouseRelease(vp, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pt)
        self._app.processEvents()

    def assert_on_screen_and_in_sync(self):
        lo, hi = self.y_range()
        line = float(self.view.trig_line.value())
        self.assertGreaterEqual(line, lo - 1e-9)
        self.assertLessEqual(line, hi + 1e-9)
        self.assertAlmostEqual(self.win.lvl_spin.value(), self.view._trig_level, delta=0.0006)
        self.assertEqual(self.view.trig_line.label.toPlainText().split(" (")[0].startswith("TRIG"), True)

    def test_drag_down_through_zero_then_back_up(self):
        for target in (-0.05, -0.12, 0.08, -0.15, 0.0, 0.1):
            self.drag_to(target)
            self.assert_on_screen_and_in_sync()
            self.assertAlmostEqual(self.view._trig_level, target, delta=0.012, msg=f"target {target}")

    def test_dragging_below_the_screen_clamps_to_the_edge_and_can_come_back(self):
        # Pull far past the bottom edge, like going to -300 mV at 50 mV/div.
        self.drag_to(-0.15, beyond_px=400)
        lo, hi = self.y_range()
        self.assert_on_screen_and_in_sync()
        self.assertLessEqual(self.view._trig_level, lo + 0.02)
        # The handle is still on screen, so it can be dragged straight back up.
        self.drag_to(0.1)
        self.assert_on_screen_and_in_sync()
        self.assertAlmostEqual(self.view._trig_level, 0.1, delta=0.012)
        # And all the way over the top, then down to a negative level again.
        self.drag_to(0.1, beyond_px=-400)
        self.assert_on_screen_and_in_sync()
        self.assertGreater(self.view._trig_level, 0.1)
        self.drag_to(-0.08)
        self.assertAlmostEqual(self.view._trig_level, -0.08, delta=0.012)

    def test_level_box_value_off_screen_waits_at_the_edge(self):
        self.win.lvl_spin.setValue(-0.3)
        self._app.processEvents()
        self.frame()
        lo, hi = self.y_range()
        self.assertAlmostEqual(self.view._trig_level, -0.3, places=6)
        self.assertAlmostEqual(self.win.lvl_spin.value(), -0.3, places=6)
        pinned = float(self.view.trig_line.value())
        self.assertGreaterEqual(pinned, lo)
        self.assertLess(pinned, lo + 0.05 * (hi - lo))
        self.assertIn("-300 mV", self.view.trig_line.label.toPlainText())
        self.assertIn("below screen", self.view.trig_line.label.toPlainText())
        self.drag_to(0.0)
        self.assertAlmostEqual(self.view._trig_level, 0.0, delta=0.012)


if __name__ == "__main__":
    unittest.main()
