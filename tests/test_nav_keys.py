"""Tap timing and acceleration for stopped-capture arrow keys."""

import os
import sys
import unittest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "ui"))

from nav_keys import TapAccelerator, load_nav_settings, zoom_multiplier  # noqa: E402


class NavKeyTimingTests(unittest.TestCase):
    def test_slow_taps_stay_one_normal_step(self):
        taps = TapAccelerator(quick_tap_ms=300, accel_factor=1.5, accel_max=8)
        self.assertEqual(taps.multiplier("zoom_in", 0), 1.0)
        self.assertEqual(taps.multiplier("zoom_in", 800), 1.0)
        self.assertEqual(taps.multiplier("zoom_in", 1600), 1.0)

    def test_quick_double_tap_accelerates_and_further_taps_go_faster(self):
        taps = TapAccelerator(quick_tap_ms=300, accel_factor=2.0, accel_max=8)
        self.assertEqual(taps.multiplier("pan_right", 0), 1.0)
        self.assertEqual(taps.multiplier("pan_right", 120), 2.0)
        self.assertEqual(taps.multiplier("pan_right", 220), 4.0)
        self.assertEqual(taps.multiplier("pan_right", 300), 8.0)
        self.assertEqual(taps.multiplier("pan_right", 380), 8.0)

    def test_changing_direction_resets_acceleration(self):
        taps = TapAccelerator(quick_tap_ms=300, accel_factor=2.0, accel_max=8)
        taps.multiplier("zoom_in", 0)
        self.assertEqual(taps.multiplier("zoom_in", 100), 2.0)
        self.assertEqual(taps.multiplier("zoom_out", 180), 1.0)
        self.assertEqual(taps.multiplier("zoom_out", 250), 2.0)

    def test_hold_repeats_use_the_same_acceleration(self):
        taps = TapAccelerator(quick_tap_ms=350, accel_factor=1.5, accel_max=4)
        speeds = [taps.multiplier("pan_left", t) for t in (0, 40, 80, 120, 160, 200)]
        self.assertEqual(speeds[0], 1.0)
        self.assertGreater(speeds[1], speeds[0])
        self.assertGreater(speeds[3], speeds[1])
        self.assertLessEqual(max(speeds), 4.0)
        self.assertEqual(speeds[-1], 4.0)

    def test_zoom_step_and_fine_step_scale_with_acceleration(self):
        self.assertAlmostEqual(zoom_multiplier(True, 1.25, 1.0), 1.0 / 1.25)
        self.assertAlmostEqual(zoom_multiplier(False, 1.25, 1.0), 1.25)
        self.assertAlmostEqual(zoom_multiplier(True, 1.05, 1.0), 1.0 / 1.05)
        self.assertLess(zoom_multiplier(True, 1.25, 2.0), zoom_multiplier(True, 1.25, 1.0))

    def test_defaults_load_when_settings_are_missing(self):
        values = load_nav_settings(None)
        self.assertEqual(values["quick_tap_ms"], 350)
        self.assertEqual(values["zoom_step"], 1.25)
        self.assertLess(values["zoom_fine_step"], values["zoom_step"])
        self.assertLess(values["pan_fine_step"], values["pan_step"])


if __name__ == "__main__":
    unittest.main()
