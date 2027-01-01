"""Hantek moves to a plugin, and the input menu keeps a local Plugins list."""

import os
import subprocess
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "ui"))

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from driver_api import SOURCE_HANTEK, SOURCE_HANTEK_SIM, SOURCE_MICSIG, SOURCE_SIM  # noqa: E402
from main import SOURCES, OscilloscopeWindow  # noqa: E402
from plugin_host import PluginHost, parse_manifest  # noqa: E402
from plugin_sources import ordered_plugins  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class HantekPluginMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _window(self, settings=None):
        tmp = None
        if settings is None:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tempfile.gettempdir(), "hantek-plugin-tests"))
        self.addCleanup(win.close)
        win.show()
        self._app.processEvents()
        return win

    def test_core_input_list_keeps_simulator_and_vto_without_hantek(self):
        self.assertEqual(SOURCES, (SOURCE_MICSIG, "Custom STM32 USB CDC", SOURCE_SIM))
        win = self._window()
        items = [win.hw_cb.itemText(i) for i in range(win.hw_cb.count())]
        self.assertEqual(items, list(SOURCES))
        self.assertNotIn(SOURCE_HANTEK, items)
        self.assertNotIn(SOURCE_HANTEK_SIM, items)
        names = [act.text() for act in win._src_menu.actions() if act.text()]
        self.assertEqual(names[:3], list(SOURCES))
        plugins = win._src_plugins_menu
        plugin_names = [act.text() for act in plugins.actions()]
        self.assertEqual(plugin_names[0], "Arduino Bench Verifier")
        self.assertEqual(plugin_names[1], "Hantek 1008C")

    def test_saved_hantek_source_routes_to_the_plugin(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        settings.setValue("input_source", SOURCE_HANTEK_SIM)
        settings.sync()
        win = self._window(settings)
        self.assertEqual(win.hw_cb.currentText(), SOURCE_HANTEK_SIM)
        self.assertTrue(win.plugin_host.get("hantek-1008c").enabled)
        self.assertEqual([btn.text() for btn in win.ch_tb], [f"CH{i}" for i in range(1, 9)])

    def test_plugin_order_pins_arduino_and_hantek_then_local_use(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "p.ini"), QSettings.Format.IniFormat)
        host = PluginHost(settings=settings)
        settings.setValue("plugin_uses/can-bus", 4)
        settings.setValue("plugin_uses/battery-starting-charging", 1)
        ordered = [record.manifest.id for record in ordered_plugins(host.records, settings)]
        self.assertEqual(ordered[:2], ["arduino-bench-verifier", "hantek-1008c"])
        self.assertEqual(ordered[2], "can-bus")
        manifest = parse_manifest(os.path.join(ROOT, "plugins", "hantek-1008c", "plugin.toml"))
        self.assertEqual(manifest.type, "device")
        self.assertTrue(manifest.hardware_control)
        self.assertIn(SOURCE_HANTEK, manifest.device_sources)

    def test_cli_lists_plugins_and_accepts_the_hantek_source(self):
        env = os.environ.copy()
        env["QT_QPA_PLATFORM"] = "offscreen"
        listed = subprocess.run(
            [sys.executable, os.path.join(ROOT, "ui", "main.py"), "--list-plugins"],
            check=True,
            capture_output=True,
            text=True,
            cwd=ROOT,
            env=env,
        )
        self.assertIn("hantek-1008c", listed.stdout)
        self.assertIn("arduino-bench-verifier", listed.stdout)
        self.assertNotIn("http", listed.stdout.lower())
        win = self._window()
        self.assertTrue(win.select_input_source("hantek-1008c"))
        self.assertEqual(win.hw_cb.currentText(), SOURCE_HANTEK)


if __name__ == "__main__":
    unittest.main()
