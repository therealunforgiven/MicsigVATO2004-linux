"""Pop-out settings panels, F2 toggle, and saved window placement."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from PyQt6.QtCore import QRect, QSettings
from PyQt6.QtWidgets import QApplication

from main import OscilloscopeWindow
from panel_popout import (
    SETTINGS_PANEL,
    TOGGLE_SHORTCUT,
    panel_key,
    rect_on_connected_screen,
)
from toolbar_customize import DEFAULT_ORDER, ITEM_LABELS


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class PanelPlacementTests(unittest.TestCase):
    def test_saved_rect_falls_back_when_monitor_is_gone(self):
        main = QRect(0, 0, 1280, 800)
        gone = QRect(2000, 40, 360, 520)
        placed = rect_on_connected_screen(gone, [main], main)
        self.assertTrue(main.intersects(placed))
        kept = rect_on_connected_screen(QRect(80, 60, 360, 520), [main], main)
        self.assertEqual(kept, QRect(80, 60, 360, 520))

    def test_toolbar_lists_settings_panel_and_f2_is_the_shortcut(self):
        self.assertIn("settings_panel", DEFAULT_ORDER)
        self.assertEqual(ITEM_LABELS["settings_panel"], "Settings panel window")
        self.assertEqual(TOGGLE_SHORTCUT, "F2")


class PanelPopoutUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _window(self, settings=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        if settings is None:
            settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        self.addCleanup(win.close)
        win.show()
        self._app.processEvents()
        win._tmp = tmp
        win._settings = settings
        return win

    def test_default_panel_stays_docked(self):
        win = self._window()
        dock = win._docks[SETTINGS_PANEL]
        dock.show()
        self._app.processEvents()
        self.assertFalse(dock.isFloating() and SETTINGS_PANEL in win._popped_panels)
        self.assertNotIn(SETTINGS_PANEL, win._popped_panels)
        self.assertTrue(dock.isVisible())
        self.assertIn(TOGGLE_SHORTCUT, win.settings_panel_btn.toolTip())
        self.assertIn(TOGGLE_SHORTCUT, win.act_settings_toggle.text())

    def test_pop_out_gives_waveform_the_dock_width_back(self):
        win = self._window()
        dock = win._docks[SETTINGS_PANEL]
        dock.show()
        self._app.processEvents()
        docked_width = win.view.width()
        win._pop_out_panel(SETTINGS_PANEL)
        self._app.processEvents()
        self.assertIn(SETTINGS_PANEL, win._popped_panels)
        self.assertFalse(dock.isVisible())
        self.assertTrue(win._popped_panels[SETTINGS_PANEL].isVisible())
        self.assertGreaterEqual(win.centralWidget().width(), docked_width)
        probe = win.ch_probe[0]
        self.assertTrue(probe.isVisible())
        win._popped_panels[SETTINGS_PANEL].dock_btn.click()
        self._app.processEvents()
        self.assertNotIn(SETTINGS_PANEL, win._popped_panels)
        self.assertTrue(dock.isVisible())
        self.assertIs(win.ch_probe[0], probe)

    def test_f2_hides_popped_panel_and_show_again(self):
        win = self._window()
        win._toggle_settings_panel_window()
        self._app.processEvents()
        panel = win._popped_panels[SETTINGS_PANEL]
        self.assertTrue(panel.isVisible())
        win._toggle_settings_panel_window()
        self._app.processEvents()
        self.assertFalse(panel.isVisible())
        self.assertIn(SETTINGS_PANEL, win._popped_panels)
        self.assertFalse(win._docks[SETTINGS_PANEL].isVisible())
        win._toggle_settings_panel_window()
        self._app.processEvents()
        self.assertTrue(panel.isVisible())

    def test_keep_on_top_and_other_right_panel_pop_out(self):
        win = self._window()
        win._pop_out_panel("Trigger")
        self._app.processEvents()
        panel = win._popped_panels["Trigger"]
        panel.keep_on_top.setChecked(True)
        self._app.processEvents()
        self.assertTrue(panel.keep_on_top.isChecked())
        self.assertTrue(win.lvl_spin.isVisible())
        panel.close()
        self._app.processEvents()
        self.assertNotIn("Trigger", win._popped_panels)
        self.assertTrue(win._docks["Trigger"].isVisible())

    def test_popped_choice_is_remembered(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "scope.ini")
        settings = QSettings(path, QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        win.show()
        self._app.processEvents()
        win._pop_out_panel(SETTINGS_PANEL)
        win._popped_panels[SETTINGS_PANEL].setGeometry(QRect(90, 70, 400, 500))
        win._save_layout()
        win.close()
        again = QSettings(path, QSettings.Format.IniFormat)
        restored = OscilloscopeWindow(settings=again, user_test_dir=os.path.join(tmp.name, "my2"))
        self.addCleanup(restored.close)
        restored.show()
        self._app.processEvents()
        self.assertIn(SETTINGS_PANEL, restored._popped_panels)
        self.assertTrue(again.value(panel_key(SETTINGS_PANEL, "panel_popped")) in (True, "true", "1", 1))


if __name__ == "__main__":
    unittest.main()
