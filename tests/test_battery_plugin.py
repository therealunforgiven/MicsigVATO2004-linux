"""Synthetic battery, starting, and charging plugin checks."""

import importlib.util
import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "ui"))

from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from battery_test_dialog import BatteryIntakeDialog, BatteryTestDialog


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


plugin_mod = _load("battery_plugin", os.path.join(ROOT, "plugins", "battery-starting-charging", "plugin.py"))
generator = _load("battery_generator", os.path.join(ROOT, "plugins", "battery-starting-charging", "generator.py"))


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


def _row(result, section, parameter):
    for row in result["rows"]:
        if row["section"] == section and row["parameter"] == parameter:
            return row
    raise AssertionError(f"missing {section} {parameter}")


class BatteryAnalysisTests(unittest.TestCase):
    def _run(self, name):
        plugin = plugin_mod.Plugin({})
        return plugin.process({}, {
            "setup": {"rated_cca": 600, "temp_c": 25, "system_v": 12, "battery_type": "Flooded", "cca_unit": "SAE"},
            "phases": generator.scenario(name),
        })

    def test_healthy_battery_passes(self):
        result = self._run("healthy")
        self.assertEqual(_row(result, "Battery", "Condition")["status"], "pass")
        self.assertIn("good", _row(result, "Battery", "Condition")["comment"].lower())
        self.assertEqual(_row(result, "Charging Circuit", "Status")["status"], "pass")
        self.assertIn("report_html", result)
        self.assertIn("Capacity is", _row(result, "Battery", "Capacity / CCA")["comment"])

    def test_weak_battery_fails_resistance(self):
        result = self._run("weak")
        self.assertEqual(_row(result, "Battery", "Internal resistance")["status"], "fail")
        self.assertEqual(result["verdict"], "fail")

    def test_discharged_battery(self):
        result = self._run("discharged")
        self.assertEqual(_row(result, "Battery", "State of charge")["status"], "fail")
        self.assertIn("discharged", _row(result, "Battery", "Condition")["comment"].lower())

    def test_bad_starter_high_draw(self):
        result = self._run("bad_starter")
        self.assertEqual(_row(result, "Starter Motor", "Status")["status"], "fail")
        self.assertIn("high", _row(result, "Starter Motor", "Status")["comment"].lower())

    def test_bad_diode_ripple(self):
        result = self._run("bad_diode")
        row = _row(result, "Charging Circuit", "Ripple")
        self.assertEqual(row["status"], "fail")
        self.assertIn("600", row["comment"])

    def test_undercharging(self):
        result = self._run("undercharge")
        self.assertEqual(_row(result, "Charging Circuit", "Voltage")["status"], "fail")
        self.assertIn("Undercharging", _row(result, "Charging Circuit", "Status")["comment"])

    def test_crank_start_and_end_come_from_current(self):
        crank = plugin_mod.analyze_crank(generator.scenario("healthy")["crank"], {"cylinders": 4})
        self.assertGreater(crank["stop"], crank["start"])
        self.assertGreater(crank["peak_a"], 100)
        self.assertGreater(crank["crank_time"], 0.5)


class BatteryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def test_intake_fills_settings_and_last_values_are_remembered(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "b.ini"), QSettings.Format.IniFormat)
        plugin = plugin_mod.Plugin({})
        dialog = BatteryTestDialog(plugin, settings)
        self.addCleanup(dialog.close)
        intake = BatteryIntakeDialog(dialog.setup, dialog)
        intake.type_cb.setCurrentText("AGM")
        intake.cca.setValue(720)
        intake.unit.setCurrentText("EN")
        intake.temp.setValue(10)
        intake.volts.setCurrentText("24 V")
        dialog.setup.update(intake.values())
        dialog._apply_setup_to_row()
        dialog._save_setup()
        self.assertEqual(dialog.type_cb.currentText(), "AGM")
        self.assertEqual(dialog.unit_cb.currentText(), "EN")
        again = BatteryTestDialog(plugin, settings)
        self.addCleanup(again.close)
        self.assertEqual(again.setup["battery_type"], "AGM")
        self.assertEqual(again.setup["cca_unit"], "EN")
        self.assertAlmostEqual(again.setup["rated_cca"], 720)
        self.assertAlmostEqual(again.setup["system_v"], 24)

    def test_numbered_prompts_follow_pico_crank_sequence(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "b.ini"), QSettings.Format.IniFormat)
        dialog = BatteryTestDialog(plugin_mod.Plugin({}), settings)
        self.addCleanup(dialog.close)
        phases = generator.scenario("healthy")
        dialog.set_phase("key_on", phases["key_on"])
        dialog.record_key_on()
        self.assertTrue(dialog.start_btn.isEnabled())
        dialog.set_phase("crank", phases["crank"])
        dialog.arm_crank()
        self.assertIn("Crank the engine now", dialog.prompt.text())
        dialog.set_phase("charge", phases["charge"])
        result = dialog.analyze()
        self.assertEqual(result["verdict"], "pass")
        self.assertGreater(dialog.table.rowCount(), 8)
        self.assertIn("Channel A", dialog.header_a.text())
        self.assertIn("Channel B", dialog.header_b.text())


if __name__ == "__main__":
    unittest.main()
