"""Toolbar timebase checks, split/unlocked views, and layout save/load."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from driver_api import SOURCE_HANTEK_SIM, SOURCE_SIM
from main import OscilloscopeWindow
from view_layer import MODE_LINKED, MODE_LINKED_SPLIT, MODE_UNLOCKED
from view_presets import views_dir


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class ViewUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    @staticmethod
    def _close_window(win):
        try:
            win.close()
        except RuntimeError:
            pass

    def _window(self, settings=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        if settings is None:
            settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        self.addCleanup(self._close_window, win)
        win.show()
        self._app.processEvents()
        win._tmp = tmp
        return win

    def _sim_frame(self, win, signal="crank_cam"):
        win.hw_cb.setCurrentText(SOURCE_SIM)
        self._app.processEvents()
        win.sim_worker.update_settings({"sim_signal": signal})
        frame, rate = win.sim_worker._generate_frame()
        win.on_frame(frame, rate)
        self._app.processEvents()
        return frame, rate

    def test_all_is_default_and_timebase_still_moves_every_channel(self):
        win = self._window()
        self.assertTrue(win.tb_all.isChecked())
        self.assertTrue(all(box.isChecked() for box in win.tb_ch[:4]))
        self.assertFalse(win.tb_unlocked.isVisible())
        self.assertEqual(win._view_mode, MODE_LINKED)
        win.tb_cb.setCurrentText("2 ms/div")
        self._app.processEvents()
        self.assertEqual(win.tb_cb.currentText(), "2 ms/div")
        self.assertTrue(win._tb_all_locked)
        self.assertEqual(set(win._channel_ms[name] for name in ("CH1", "CH2", "CH3", "CH4")), {2.0})

    def test_subset_timebase_unlocks_only_checked_channels(self):
        win = self._window()
        win.tb_cb.setCurrentText("20 ms/div")
        self._app.processEvents()
        win.tb_ch[2].click()
        self._app.processEvents()
        self.assertFalse(win.tb_all.isChecked())
        self.assertTrue(win.tb_ch[2].isChecked())
        self.assertFalse(win.tb_ch[0].isChecked())
        win.tb_cb.setCurrentText("1 ms/div")
        self._app.processEvents()
        self.assertAlmostEqual(win._channel_ms["CH3"], 1.0)
        self.assertAlmostEqual(win._channel_ms["CH1"], 20.0)
        self.assertTrue(win.tb_unlocked.isVisible())
        self.assertIn("CH3:", win.tb_badges[2].text())
        self.assertEqual(win._view_mode, MODE_UNLOCKED)
        self._sim_frame(win)
        self.assertTrue(win.unlocked_view.isVisible())
        self.assertIn("UNLOCKED TIME", win.unlocked_view.badge.text())
        win.tb_all.click()
        self._app.processEvents()
        self.assertTrue(win.tb_all.isChecked())
        self.assertEqual(win._view_mode, MODE_LINKED)
        self.assertFalse(win.tb_unlocked.isVisible())
        self.assertEqual(
            set(win._channel_ms[name] for name in ("CH1", "CH2", "CH3", "CH4")),
            {win._channel_ms["CH1"]},
        )

    def test_split_and_unlocked_presets_apply(self):
        win = self._window()
        self._sim_frame(win, "crank_cam")
        split = os.path.join(views_dir(), "cam_crank_split.json")
        win._apply_view_preset_path(split)
        self._app.processEvents()
        self.assertEqual(win._view_mode, MODE_LINKED_SPLIT)
        self.assertTrue(win.linked_split_view.isVisible())
        self.assertTrue(win.tb_all.isChecked())
        self.assertFalse(win.tb_unlocked.isVisible())
        self.assertAlmostEqual(win._overview_ms, 20.0)
        self.assertAlmostEqual(win._detail_ms, 1.0)
        overview = win.linked_split_view.overview.viewRange()[0]
        detail = win.linked_split_view.detail.viewRange()[0]
        self.assertGreater(overview[1] - overview[0], (detail[1] - detail[0]) * 5)

        unlocked = os.path.join(views_dir(), "injector_unlocked.json")
        win._apply_view_preset_path(unlocked)
        self._app.processEvents()
        self.assertEqual(win._view_mode, MODE_UNLOCKED)
        self.assertTrue(win.unlocked_view.isVisible())
        self.assertAlmostEqual(win._channel_ms["CH2"], 1.0)
        self.assertAlmostEqual(win.view.layout.offset("CH1"), 0.0)

    def test_save_and_reload_layout_round_trip(self):
        win = self._window()
        win.view.set_channel_offset("CH1", 1.5)
        win._channel_ms["CH2"] = 2.0
        win._overview_ms = 10.0
        win._detail_ms = 1.0
        win._set_view_mode(MODE_LINKED_SPLIT)
        layout = win._current_view_layout("Bench split")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bench-split.json")
            from view_presets import save_view_preset, load_view_preset

            save_view_preset(path, layout)
            win.view.set_channel_offset("CH1", 0.0)
            win._apply_view_layout(load_view_preset(path))
            self._app.processEvents()
            self.assertEqual(win._view_mode, MODE_LINKED_SPLIT)
            self.assertAlmostEqual(win.view.layout.offset("CH1"), 1.5)
            self.assertAlmostEqual(win._channel_ms["CH2"], 2.0)

    def test_hantek_timebase_checks_scale_to_eight_channels(self):
        win = self._window()
        self.assertFalse(win.tb_ch[4].isVisible())
        win.select_input_source(SOURCE_HANTEK_SIM)
        self._app.processEvents()
        self.assertTrue(all(box.isVisible() for box in win.tb_ch))
        self.assertEqual([box.text() for box in win.tb_ch], [f"CH{i}" for i in range(1, 9)])
        win.tb_ch[6].click()
        self._app.processEvents()
        self.assertTrue(win.tb_ch[6].isChecked())
        self.assertFalse(win.tb_all.isChecked())

    def test_toolbar_shows_standout_features_and_edit(self):
        win = self._window()
        self.assertTrue(win.split_btn.isVisible())
        self.assertTrue(win.unlocked_btn.isVisible())
        self.assertTrue(win.compare_btn.isVisible())
        self.assertTrue(win.save_layout_btn.isVisible())
        self.assertTrue(win.load_layout_btn.isVisible())
        self.assertTrue(win.edit_toolbar_btn.isVisible())
        self.assertTrue(win.tb_all.isVisible())
        self.assertTrue(all(box.isVisible() for box in win.tb_ch[:4]))
        win.split_btn.click()
        self._app.processEvents()
        self.assertEqual(win._view_mode, MODE_LINKED_SPLIT)
        win.split_btn.click()
        self._app.processEvents()
        self.assertEqual(win._view_mode, MODE_LINKED)

    def test_customize_toolbar_hides_reorders_and_resets(self):
        from toolbar_customize import (
            CustomizeToolbarDialog,
            default_layout,
            load_toolbar_layout,
            save_toolbar_layout,
        )

        win = self._window()
        layout = default_layout()
        layout["hidden"] = ["autoscale"]
        layout["order"] = ["split"] + [key for key in layout["order"] if key != "split"]
        save_toolbar_layout(win._qs, layout)
        win._apply_toolbar_layout(load_toolbar_layout(win._qs))
        self._app.processEvents()
        self.assertFalse(win.auto_scale_btn.isVisible())
        self.assertTrue(win.split_btn.isVisible())
        dialog = CustomizeToolbarDialog(load_toolbar_layout(win._qs), win)
        dialog._reset()
        restored = dialog.result_layout()
        self.assertEqual(restored["hidden"], ["settings_panel", "plugin_arduino", "plugin_can", "plugin_battery"])
        self.assertEqual(restored["order"][0], "brand")
        dialog.close()
        win._reset_toolbar_layout()
        self._app.processEvents()
        self.assertTrue(win.auto_scale_btn.isVisible())

    def test_drop_restores_view_layout_and_split_draws_reference(self):
        from reference_math import write_waveform_npz

        win = self._window()
        self._sim_frame(win, "crank_cam")
        win._apply_view_preset_path(os.path.join(views_dir(), "cam_crank_correlation_compare.json"))
        self._app.processEvents()
        settings = win._capture_settings()
        self.assertEqual(settings["view_layout"]["mode"], MODE_LINKED_SPLIT)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "known.npz")
            traces = {"CH1": np.sin(np.linspace(0, 12, 2000)), "CH2": np.zeros(2000)}
            self.assertTrue(write_waveform_npz(path, traces, 50_000.0, settings))
            win._set_view_mode(MODE_LINKED)
            win._load_dropped_waveforms([path])
            self._app.processEvents()
            self.assertEqual(win._view_mode, MODE_LINKED_SPLIT)
            self.assertEqual(win._compare_preset, "Aligned Voltage Error")
            self.assertIsNotNone(win.view._refs.get("A"))
            _t, y = win.linked_split_view.overview_refs["A"].getData()
            self.assertIsNotNone(y)
            self.assertGreater(len(y), 5)
            _t, y = win.linked_split_view.detail_refs["A"].getData()
            self.assertGreater(len(y), 5)

    def test_tips_stay_hidden_on_first_launch(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = self._window(settings=settings)
        self.assertFalse(win.tips_bar.isVisible())
        win.close()
        win2 = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my2"))
        win2.show()
        self._app.processEvents()
        self.assertFalse(win2.tips_bar.isVisible())
        win2.close()
        win3 = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my3"))
        win3.show()
        self._app.processEvents()
        self.assertTrue(win3.tips_bar.isVisible())
        self.assertTrue(win3.tips_label.text())
        win3.tips_never_btn.click()
        self._app.processEvents()
        self.assertFalse(win3.tips_bar.isVisible())
        win3.close()
        win4 = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my4"))
        self.addCleanup(self._close_window, win4)
        win4.show()
        self._app.processEvents()
        self.assertFalse(win4.tips_bar.isVisible())


if __name__ == "__main__":
    unittest.main()
