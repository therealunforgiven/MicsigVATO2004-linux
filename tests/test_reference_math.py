"""Reference .npz loading, probe scale, and auto-verify math."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np

from reference_math import (  # noqa: E402
    apply_probe,
    choose_display_vdiv,
    compare_waveforms,
    load_reference_arrays,
    suggest_hardware_scale,
    suggest_timebase,
)

ROOT = os.path.join(os.path.dirname(__file__), "..")
REFS = os.path.join(ROOT, "references")


class DisplayScaleTests(unittest.TestCase):
    def test_two_volt_square_lands_on_500_mv(self):
        for pp in (2.2, 2.29):
            self.assertEqual(choose_display_vdiv(pp), 0.5)
            fill = pp / (8.0 * 0.5)
            self.assertGreaterEqual(fill, 0.50)
            self.assertLessEqual(fill, 0.75)

    def test_no_signal_does_not_pick_a_scale(self):
        self.assertIsNone(choose_display_vdiv(0.0))
        self.assertIsNone(choose_display_vdiv(float("nan")))


class ProbeScaleTests(unittest.TestCase):
    def test_1x_is_unity_and_10x_is_ten(self):
        samples = np.array([1.0, -2.0, 3.5])
        self.assertTrue(np.allclose(apply_probe(samples, 1.0), samples))
        self.assertTrue(np.allclose(apply_probe(samples, 10.0), samples * 10.0))
        # The old probe_mult/10 path turned a 1X probe into 0.1x.
        self.assertFalse(np.allclose(apply_probe(samples, 1.0), samples / 10.0))


class ReferenceFileTests(unittest.TestCase):
    def test_every_library_file_loads_with_metadata(self):
        files = [name for name in os.listdir(REFS) if name.endswith(".npz")]
        self.assertGreaterEqual(len(files), 6)
        for name in files:
            loaded = load_reference_arrays(os.path.join(REFS, name))
            self.assertIsNotNone(loaded, name)
            _t, y, meta = loaded
            self.assertGreater(len(y), 16)
            self.assertTrue(meta.get("title"))
            self.assertIn("notes", meta)
            self.assertGreater(meta.get("_span_s", 0.0), 0.0)
            self.assertGreaterEqual(meta.get("_vmax", 0.0), 0.0)

    def test_high_voltage_and_bus_auto_setup(self):
        expected = {
            "auto_cop_ignition_primary_known_good.npz": ("5V", "x10 (10:1)"),
            "auto_fuel_injector_14v_known_good.npz": ("1V", "x10 (10:1)"),
            "auto_can_high_500kbps_known_good.npz": ("1V", "x1 (1:1)"),
            "auto_crank_60_2_known_good.npz": ("2V", "x1 (1:1)"),
            "auto_alternator_ripple_known_good.npz": ("2V", "x1 (1:1)"),
            "hvac_compressor_inrush_known_good.npz": ("1V", "60A Clamp (10mV/A)"),
        }
        for name, scale in expected.items():
            _t, _y, meta = load_reference_arrays(os.path.join(REFS, name))
            got = suggest_hardware_scale(meta["_ymin"], meta["_ymax"], f"{meta.get('notes', '')} {meta.get('title', '')}")
            self.assertEqual(got, scale, name)
        cop = load_reference_arrays(os.path.join(REFS, "auto_cop_ignition_primary_known_good.npz"))
        self.assertEqual(suggest_timebase(cop[2]["_span_s"]), "1 ms/div")
        can = load_reference_arrays(os.path.join(REFS, "auto_can_high_500kbps_known_good.npz"))
        self.assertEqual(suggest_timebase(can[2]["_span_s"]), "20 us/div")


class CompareTests(unittest.TestCase):
    def test_identical_and_shifted_match_and_noise_does_not(self):
        rate = 100_000.0
        t = np.arange(2000) / rate
        y = np.sin(2 * np.pi * 1000.0 * t)
        same = compare_waveforms(t, y, t, y)
        self.assertIsNotNone(same)
        self.assertGreater(same["match_pct"], 99.0)
        self.assertLess(same["rms_err"], 1e-6)

        shifted = np.roll(y, 25)
        moved = compare_waveforms(t, y, t, shifted)
        self.assertGreater(moved["match_pct"], 90.0)

        noise = compare_waveforms(t, y, t, np.random.default_rng(0).normal(0, 1, len(y)))
        self.assertLess(noise["match_pct"], 88.0)

    def test_reference_compared_to_itself(self):
        path = os.path.join(REFS, "auto_fuel_injector_14v_known_good.npz")
        t, y, _meta = load_reference_arrays(path)
        result = compare_waveforms(t, y, t, y)
        self.assertGreater(result["match_pct"], 99.0)

    def test_short_inputs_return_none(self):
        self.assertIsNone(compare_waveforms([0, 1], [0, 1], [0, 1], [0, 1]))


if __name__ == "__main__":
    unittest.main()
