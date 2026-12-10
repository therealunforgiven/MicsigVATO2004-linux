"""Guided-test catalog loading and validation."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from guided_tests import (  # noqa: E402
    CATEGORIES,
    GuidedTest,
    TestRegistry,
    guide_html,
)
from presets import GUIDED_PRESETS, PROBE_SCALES  # noqa: E402


class CatalogTests(unittest.TestCase):
    def test_catalog_loads_clean(self):
        reg = TestRegistry(include_user=False)
        self.assertEqual(reg.errors, [])
        ids = {test.id for test in reg.tests}
        self.assertGreaterEqual(len(reg.tests), 9)
        for required in (
            "cal-square-1khz",
            "alternator-diode-ripple",
            "cop-secondary-ignition",
            "crank-cam-60-2",
            "fuel-injector-voltage-current",
            "can-high-500kbps",
            "lin-bus-19k2",
            "relative-compression-600a",
            "hvac-compressor-pwm",
        ):
            self.assertIn(required, ids)
        lin = reg.get("lin-bus-19k2")
        self.assertEqual(lin.sim_signal, "lin_bus")
        self.assertEqual(lin.decoder, "LIN")
        self.assertEqual(lin.decoder_baud, 19200)
        self.assertEqual(lin.category, "Communications")
        for test in reg.tests:
            self.assertEqual(len(test.channels), 4)
            self.assertIn(test.category, CATEGORIES)
            if test.reference:
                self.assertTrue(os.path.isfile(reg.resolve_reference(test)))

    def test_legacy_preset_names_survive(self):
        for title in (
            "Calibration Square (1 kHz)",
            "Crank + Cam Correlation (60-2)",
            "Fuel Injector (Voltage + 20A Clamp)",
            "COP Secondary Ignition",
            "High-Speed CAN Bus (500 kbps)",
            "Relative Compression (600A Cranking)",
            "Alternator Diode Ripple",
            "HVAC Compressor & PWM Blower",
            "LIN Bus (19.2 kbps)",
        ):
            self.assertIn(title, GUIDED_PRESETS)
        self.assertEqual(PROBE_SCALES["x1 (1:1)"], 1.0)
        self.assertEqual(PROBE_SCALES["x10 (10:1)"], 10.0)
        self.assertTrue(GUIDED_PRESETS["High-Speed CAN Bus (500 kbps)"]["math_diff"])
        self.assertEqual(GUIDED_PRESETS["LIN Bus (19.2 kbps)"]["sim_signal"], "lin_bus")

    def test_search_and_guide(self):
        reg = TestRegistry(include_user=False)
        hits = reg.search("lin checksum")
        self.assertTrue(any(test.id == "lin-bus-19k2" for test in hits))
        html = guide_html(reg.get("cal-square-1khz"))
        self.assertIn("Calibration Square", html)
        self.assertIn("10X", html)
        self.assertIn("Pass / fail", html)

    def test_rejects_bad_files_and_round_trips_user_tests(self):
        with tempfile.TemporaryDirectory() as catalog, tempfile.TemporaryDirectory() as user:
            with open(os.path.join(catalog, "bad.json"), "w", encoding="utf-8") as handle:
                handle.write("{not json")
            with open(os.path.join(catalog, "short.json"), "w", encoding="utf-8") as handle:
                json.dump({"id": "x", "category": "Calibration", "title": "X"}, handle)
            reg = TestRegistry(catalog_dir=catalog, user_dir=user, include_user=True)
            self.assertEqual(reg.tests, [])
            self.assertGreaterEqual(len(reg.errors), 2)

            good = TestRegistry(include_user=False).get("cal-square-1khz")
            saved = GuidedTest.from_dict(good.to_dict())
            saved.id = "my-cal"
            saved.category = "My Tests"
            saved.title = "My Cal"
            path = reg.save_user_test(saved)
            self.assertTrue(os.path.isfile(path))
            again = TestRegistry(catalog_dir=catalog, user_dir=user, include_user=True)
            # The bad catalog files are still errors, but the user test loaded.
            self.assertIsNotNone(again.get("my-cal"))
            self.assertEqual(again.get("my-cal").title, "My Cal")
            self.assertEqual([test.id for test in again.by_category()["My Tests"]], ["my-cal"])


if __name__ == "__main__":
    unittest.main()
