"""Per-channel vertical offsets stay display-only."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication, QToolButton

from channel_layout import (  # noqa: E402
    ChannelLayout,
    apply_display_offset,
    display_from_true,
    format_axis_ticks,
    format_axis_value,
    true_from_display,
    unit_for_probe,
)
from main import OscilloscopeWindow  # noqa: E402
from math_channels import MathChannelSpec, OP_DIFF, evaluate_math  # noqa: E402
from capture_buffer import channel_from_samples  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class ChannelLayoutMathTests(unittest.TestCase):
    def test_offset_mapping_round_trip(self):
        layout = ChannelLayout()
        layout.set_offset("CH1", 2.5)
        self.assertAlmostEqual(display_from_true(1.0, layout.offset("CH1")), 3.5)
        self.assertAlmostEqual(true_from_display(3.5, layout.offset("CH1")), 1.0)
        raw = np.array([-1.0, 0.0, 1.0])
        drawn = apply_display_offset(raw, layout.offset("CH1"))
        np.testing.assert_allclose(drawn, [1.5, 2.5, 3.5])
        np.testing.assert_allclose(raw, [-1.0, 0.0, 1.0])

    def test_side_axis_formats_volts_and_amps(self):
        self.assertEqual(unit_for_probe("x10 (10:1)"), "V")
        self.assertEqual(unit_for_probe("60A Clamp (10mV/A)"), "A")
        self.assertIn("V", format_axis_value(12.0, "V"))
        self.assertIn("A", format_axis_value(4.5, "A"))
        ticks_v = format_axis_ticks([2.0, 3.0, 4.0], offset=2.0, unit="V", spacing=1.0)
        ticks_a = format_axis_ticks([2.0, 3.0, 4.0], offset=2.0, unit="A", spacing=1.0)
        self.assertEqual(ticks_v[0], "0")
        self.assertEqual(ticks_a[1], "1.0")

    def test_reset_clears_one_or_all_offsets(self):
        layout = ChannelLayout()
        layout.set_offset("CH1", 1.0)
        layout.set_offset("CH2", -2.0)
        layout.reset("CH1")
        self.assertEqual(layout.offset("CH1"), 0.0)
        self.assertEqual(layout.offset("CH2"), -2.0)
        layout.reset()
        self.assertEqual(layout.offset("CH2"), 0.0)


class ChannelLayoutUiTests(unittest.TestCase):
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
        self._app.processEvents()
        return win

    def test_measurements_and_math_ignore_display_offset(self):
        win = self._window()
        win.hw_cb.setCurrentText("Simulator")
        frame, rate = win.sim_worker._generate_frame()
        win.on_frame(frame, rate)
        before = win.view._calc_metrics(win.view._raw_windows["CH1"], rate)
        raw_before = np.array(win.view._raw_windows["CH1"], copy=True)
        win.view.set_channel_offset("CH1", 3.0)
        after = win.view._calc_metrics(win.view._raw_windows["CH1"], rate)
        self.assertEqual(before["PK-PK"], after["PK-PK"])
        self.assertEqual(before["Mean"], after["Mean"])
        self.assertEqual(before["RMS"], after["RMS"])
        np.testing.assert_array_equal(win.view._raw_windows["CH1"], raw_before)
        drawn = win.view._export["CH1"][1]
        self.assertAlmostEqual(float(np.median(drawn) - np.median(raw_before)), 3.0, delta=0.2)

        ch1 = channel_from_samples("CH1", raw_before, rate)
        ch2 = channel_from_samples("CH2", raw_before * 0.5, rate)
        math_before = evaluate_math(MathChannelSpec(op=OP_DIFF), {"CH1": ch1, "CH2": ch2})
        win.view.set_channel_offset("CH2", -1.5)
        math_after = evaluate_math(MathChannelSpec(op=OP_DIFF), {"CH1": ch1, "CH2": ch2})
        np.testing.assert_allclose(math_before.v, math_after.v)

        win.reset_layout_btn.click()
        self.assertEqual(win.view.layout.offset("CH1"), 0.0)
        self.assertEqual(win.view.layout.offset("CH2"), 0.0)

    def test_window_title_and_brand_badge(self):
        win = self._window()
        self.assertEqual(win.windowTitle(), "Car Computer Electric — Think Different — Diagnostic Oscilloscope")
        self.assertNotIn("&", win.windowTitle())
        self.assertTrue(hasattr(win, "brand_badge"))
        self.assertTrue(hasattr(win, "reset_zoom_btn"))
        self.assertTrue(hasattr(win, "math_enable"))
        self.assertTrue(win.zoom_bar.isVisible())
        self.assertTrue(win.math_bar.isVisible())
        self.assertEqual(win.zoom_slider.value(), 0)
        self.assertEqual(win.zoom_readout.text(), "1.0x")
        win.zoom_slider.setValue(win.zoom_slider.maximum())
        self._app.processEvents()
        self.assertGreater(win.view.time_viewport.zoom_factor(), 1.0)
        self.assertTrue(win.view.time_viewport.is_zoomed())
        win.zoom_slider.setValue(0)
        self._app.processEvents()
        self.assertAlmostEqual(win.view.time_viewport.zoom_factor(), 1.0, places=6)
        self.assertFalse(win.view.time_viewport.is_zoomed())

    def test_top_axis_ticks_have_room_and_toolbar_keeps_compare(self):
        win = self._window()
        margins = win.view.getPlotItem().layout.getContentsMargins()
        self.assertGreaterEqual(margins[1], 16.0)
        win.view.setYRange(-1.0, 1.0, padding=0)
        self._app.processEvents()
        left = win.view.getAxis("left")
        right = win.view.getAxis("right")
        self.assertGreaterEqual(left.geometry().top(), 16.0)
        self.assertGreaterEqual(right.geometry().top(), 16.0)

        for width in (1366, 1280):
            win.resize(width, 820)
            self._app.processEvents()
            compare = win.compare_preset_tb
            self.assertTrue(compare.isVisible(), f"Compare hidden at {width}px")
            top_left = compare.mapTo(win, compare.rect().topLeft())
            self.assertGreaterEqual(top_left.x(), 0)
            self.assertLessEqual(top_left.x() + compare.width(), win.width())
            overflow = win.toolbar.findChild(QToolButton, "qt_toolbar_ext_button")
            if overflow is not None:
                self.assertFalse(
                    overflow.isVisible(),
                    f"toolbar overflow visible at {width}px",
                )


if __name__ == "__main__":
    unittest.main()
