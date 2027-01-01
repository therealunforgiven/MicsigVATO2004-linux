"""Local plugin host, Arduino bench verifier, and classic CAN plugin."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "ui"))
sys.path.insert(0, os.path.join(ROOT, "plugins", "can-bus"))
sys.path.insert(0, os.path.join(ROOT, "plugins", "arduino-bench-verifier"))

import numpy as np
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from main import OscilloscopeWindow
from plugin_host import PluginHost, capture_from_traces, parse_manifest, repo_plugins_dir
from plugin_manager import PluginManagerDialog
import importlib.util


def _load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


arduino = _load_module("arduino_plugin", os.path.join(ROOT, "plugins", "arduino-bench-verifier", "plugin.py"))
can_plugin = _load_module("can_plugin", os.path.join(ROOT, "plugins", "can-bus", "plugin.py"))
can_gen = _load_module("can_generator", os.path.join(ROOT, "plugins", "can-bus", "generator.py"))
render_can = can_gen.render_can


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


def square_wave(freq=1000.0, vpp=5.0, duty=0.5, rate=100_000.0, duration=0.02):
    n = int(rate * duration)
    t = np.arange(n) / rate
    phase = np.mod(t * freq, 1.0)
    y = np.where(phase < duty, vpp, 0.0)
    return y, rate


def crank_58x(rpm=1000.0, vpp=5.0, rate=200_000.0, revs=2):
    tooth_hz = 58.0 * rpm / 60.0
    period = 1.0 / tooth_hz
    samples = []
    for _rev in range(revs):
        for tooth in range(60):
            n = max(int(round(period * rate)), 4)
            if tooth >= 58:
                samples.append(np.zeros(n))
            else:
                hi = max(int(n * 0.4), 1)
                samples.append(np.concatenate([np.full(hi, vpp), np.zeros(n - hi)]))
    return np.concatenate(samples), rate


class PluginHostTests(unittest.TestCase):
    def test_manifests_and_default_off(self):
        root = repo_plugins_dir()
        arduino_m = parse_manifest(os.path.join(root, "arduino-bench-verifier", "plugin.toml"))
        can_m = parse_manifest(os.path.join(root, "can-bus", "plugin.toml"))
        self.assertEqual(arduino_m.author, "Kenny")
        self.assertEqual(can_m.author, "Kenny")
        self.assertFalse(arduino_m.network)
        self.assertFalse(can_m.hardware_control)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "p.ini"), QSettings.Format.IniFormat)
        host = PluginHost(settings=settings, root=root)
        self.assertEqual(
            {record.manifest.id for record in host.records},
            {"arduino-bench-verifier", "can-bus", "battery-starting-charging", "hantek-1008c"},
        )
        self.assertTrue(host.get("hantek-1008c").enabled)
        self.assertFalse(any(
            record.enabled for record in host.records if record.manifest.id != "hantek-1008c"
        ))

    def test_broken_plugin_does_not_raise(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "p.ini"), QSettings.Format.IniFormat)
        host = PluginHost(settings=settings, root=repo_plugins_dir())
        host.set_enabled("arduino-bench-verifier", True)
        record = host.get("arduino-bench-verifier")
        record.instance.process = lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom"))
        result = host.process("arduino-bench-verifier", {"channels": [], "sample_rate_hz": 1})
        self.assertIn("boom", result.get("error", ""))
        self.assertFalse(host.get("arduino-bench-verifier").enabled)


class ArduinoVerifierTests(unittest.TestCase):
    def test_square_pass_and_probe_fail(self):
        plugin = arduino.Plugin({})
        y, rate = square_wave()
        capture = capture_from_traces({"CH1": y}, rate)
        good = plugin.process(capture, {"profile": "d6_square", "channel": "CH1"})
        self.assertEqual(good["verdict"], "pass")
        y_bad, rate = square_wave(vpp=0.5)
        bad = plugin.process(capture_from_traces({"CH1": y_bad}, rate), {"profile": "d6_square"})
        self.assertEqual(bad["verdict"], "fail")
        self.assertTrue(any("x1 vs x10" in msg for msg in bad["messages"]))

    def test_58x_pattern_pass(self):
        plugin = arduino.Plugin({})
        y, rate = crank_58x()
        result = plugin.process(capture_from_traces({"CH1": y}, rate), {"profile": "d4_58x"})
        self.assertEqual(result["verdict"], "pass")
        self.assertAlmostEqual(result["measurements"][0]["value"], 966.67, delta=30.0)


class CanPluginTests(unittest.TestCase):
    def test_decode_classic_rates_and_extended(self):
        plugin = can_plugin.Plugin({})
        for baud in (125_000, 250_000, 500_000, 1_000_000):
            can_h, can_l, rate = render_can(0x7E8, (0x02, 0x01, 0x0C), baud=baud, samples_per_bit=24)
            result = plugin.process(capture_from_traces({"CH1": can_h, "CH2": can_l}, rate))
            self.assertEqual(result["baud"], baud)
            self.assertTrue(result["frames"])
            self.assertEqual(result["frames"][0]["id"], 0x7E8)
            self.assertEqual(result["frames"][0]["data"], [0x02, 0x01, 0x0C])
            self.assertTrue(result["frames"][0]["crc_ok"])
            self.assertEqual(result["can_fd"], "future")
        can_h, can_l, rate = render_can(0x1ABCDE, (0xAA, 0x55), baud=500_000, extended=True, samples_per_bit=24)
        result = plugin.process(capture_from_traces({"CH1": can_h, "CH2": can_l}, rate))
        self.assertTrue(result["frames"][0]["extended"])
        self.assertEqual(result["frames"][0]["id"], 0x1ABCDE)
        labels = " ".join(mark["label"] for mark in result["annotations"])
        for field in ("SOF", "ID", "DLC", "DATA", "CRC", "ACK", "EOF"):
            self.assertIn(field, labels)

    def test_mask_pass_and_fail(self):
        can_h, can_l, rate = render_can(0x123, (0x11, 0x22), baud=500_000, samples_per_bit=24)
        diff = can_h - can_l
        good = can_plugin.mask_test(diff, rate, 500_000)
        self.assertEqual(good["verdict"], "pass")
        edges = np.flatnonzero(np.diff((diff > 0.9).astype(np.int8)) == 1)
        bad = diff.copy()
        edge = int(edges[2])
        bad[edge:edge + 24] = 0.2
        failed = can_plugin.mask_test(bad, rate, 500_000, threshold=0.25)
        self.assertEqual(failed["verdict"], "fail")
        self.assertTrue(failed["violations"])

    def test_measurements_and_math_preset(self):
        plugin = can_plugin.Plugin({})
        can_h, can_l, rate = render_can(0x123, (0x11,), baud=500_000, samples_per_bit=24)
        result = plugin.process(capture_from_traces({"CH1": can_h, "CH2": can_l}, rate))
        names = {item["name"] for item in result["measurements"]}
        self.assertIn("Bit time", names)
        self.assertIn("Differential", names)
        self.assertEqual(result["math_preset"]["name"], "CAN-H − CAN-L")
        self.assertGreater(result["measurements"][5]["value"], 1.5)


class PluginUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def test_manager_lists_plugins_and_menu_stays_quiet_until_enabled(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        self.addCleanup(win.close)
        win.show()
        self._app.processEvents()
        self.assertFalse(win.act_plugin_can.isEnabled())
        dialog = PluginManagerDialog(win.plugin_host.records, win)
        self.addCleanup(dialog.close)
        self.assertIn("arduino-bench-verifier", dialog.checks)
        self.assertIn("can-bus", dialog.checks)
        dialog.plugin_toggled.connect(win._on_plugin_toggled)
        dialog.checks["can-bus"].setChecked(True)
        self._app.processEvents()
        self.assertTrue(win.plugin_host.get("can-bus").enabled)
        self.assertTrue(win.act_plugin_can.isEnabled())
        self.assertFalse(win._toolbar_widgets["plugin_arduino"].isVisible())
        self.assertFalse(win._toolbar_widgets["plugin_can"].isVisible())


if __name__ == "__main__":
    unittest.main()
