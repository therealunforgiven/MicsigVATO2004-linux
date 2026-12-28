"""Shared time viewport zoom, pan, and raw-window slicing."""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from capture_buffer import (  # noqa: E402
    channel_from_samples,
    freeze_array,
    index_window_for_times,
    slice_by_time,
)
from viewport import (  # noqa: E402
    TimeViewport,
    slider_to_zoom_factor,
    zoom_factor_to_slider,
)


class ViewportTests(unittest.TestCase):
    def test_wheel_zoom_keeps_center_and_never_stretches_past_full(self):
        view = TimeViewport.full(0.0, 0.010)
        view.zoom_at(0.005, 0.5)
        self.assertTrue(view.is_zoomed())
        self.assertAlmostEqual(view.span, 0.005, places=9)
        self.assertGreaterEqual(view.t0, 0.0)
        self.assertLessEqual(view.t1, 0.010)
        view.zoom_at(0.005, 4.0)
        self.assertFalse(view.is_zoomed())
        self.assertAlmostEqual(view.t0, 0.0)
        self.assertAlmostEqual(view.t1, 0.010)

    def test_box_and_pan_stay_inside_the_full_span(self):
        view = TimeViewport.full(0.0, 1.0)
        view.box(0.2, 0.4)
        self.assertAlmostEqual(view.t0, 0.2)
        self.assertAlmostEqual(view.t1, 0.4)
        view.pan(0.8)
        self.assertAlmostEqual(view.t1, 1.0)
        self.assertAlmostEqual(view.span, 0.2)
        view.reset()
        self.assertFalse(view.is_zoomed())

    def test_zoom_slice_uses_raw_samples_not_display_pixels(self):
        rate = 1000.0
        y = np.linspace(-1.0, 1.0, 101)
        ch = channel_from_samples("CH1", y, rate)
        t_zoom, y_zoom = slice_by_time(ch.t, ch.v, 0.020, 0.040)
        self.assertGreater(len(y_zoom), 10)
        self.assertAlmostEqual(float(t_zoom[0]), 0.020, places=6)
        self.assertAlmostEqual(float(y_zoom[0]), float(y[20]), places=6)
        # Raw buffer is unchanged.
        np.testing.assert_array_equal(ch.v, freeze_array(y))

    def test_index_window_matches_centered_display_time(self):
        n = 101
        dt = 0.001
        span = 0.2
        start, stop = index_window_for_times(n, dt, span, 0.05, 0.15)
        self.assertGreater(stop - start, 50)
        self.assertGreaterEqual(start, 0)
        self.assertLessEqual(stop, n)

    def test_zoom_slider_left_is_1x_and_right_is_max_zoom(self):
        view = TimeViewport.full(0.0, 1.0)
        max_factor = view.max_zoom_factor()
        self.assertEqual(zoom_factor_to_slider(1.0, max_factor), 0)
        self.assertEqual(slider_to_zoom_factor(0, max_factor), 1.0)
        self.assertAlmostEqual(slider_to_zoom_factor(1000, max_factor), max_factor, places=6)
        self.assertEqual(zoom_factor_to_slider(max_factor, max_factor), 1000)
        mid = slider_to_zoom_factor(500, max_factor)
        self.assertGreater(mid, 1.0)
        self.assertLess(mid, max_factor)
        view.set_zoom_factor(1.0)
        self.assertFalse(view.is_zoomed())
        self.assertAlmostEqual(view.zoom_factor(), 1.0)
        view.set_zoom_factor(mid, center=0.5)
        self.assertTrue(view.is_zoomed())
        self.assertAlmostEqual(view.zoom_factor(), mid, places=6)
        view.set_zoom_factor(max_factor, center=0.5)
        self.assertAlmostEqual(view.span, view.min_span, places=9)

    def test_metrics_window_is_the_zoomed_raw_slice(self):
        y = np.array([0.0, 1.0, 2.0, 3.0, 4.0, 5.0], dtype=np.float64)
        t = np.arange(len(y), dtype=np.float64) * 0.001
        _tz, yz = slice_by_time(t, y, 0.002, 0.004)
        self.assertAlmostEqual(float(np.max(yz) - np.min(yz)), 2.0)
        self.assertAlmostEqual(float(np.mean(y)), 2.5)


if __name__ == "__main__":
    unittest.main()
