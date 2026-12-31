"""Dual-monitor channel assignment, fallback, and layout presets."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["MICSIG_SIMULATE_SECOND_SCREEN"] = "1"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np
from PyQt6.QtCore import QSettings
from PyQt6.QtWidgets import QApplication

from PyQt6.QtCore import QPoint

from channel_drag import EDGE_THRESHOLD_PX, pointer_past_window_edge
from channel_monitors import (
    PRESET_1_3,
    PRESET_2_2_STACK,
    PRESET_ALL_ONE,
    fallback_monitors,
    monitors_for_preset,
)
from driver_api import SOURCE_SIM
from main import OscilloscopeWindow
from view_layer import MODE_LINKED_SPLIT, MODE_UNLOCKED, ViewLayout
from view_presets import load_view_preset, views_dir


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class MonitorMathTests(unittest.TestCase):
    def test_presets_and_fallback(self):
        stacked = monitors_for_preset(PRESET_2_2_STACK, 4)
        self.assertEqual(stacked, {"CH1": 0, "CH2": 0, "CH3": 1, "CH4": 1})
        one_three = monitors_for_preset(PRESET_1_3, 4)
        self.assertEqual(one_three["CH1"], 0)
        self.assertEqual(one_three["CH4"], 1)
        fallen = fallback_monitors(stacked, False)
        self.assertEqual(set(fallen.values()), {0})
        self.assertEqual(monitors_for_preset(PRESET_ALL_ONE, 4)["CH3"], 0)

    def test_edge_threshold_ignores_small_sideways_travel(self):
        class _Win:
            def frameGeometry(self):
                from PyQt6.QtCore import QRect
                return QRect(100, 80, 400, 300)

        win = _Win()
        inside = QPoint(120, 160)
        just_out = QPoint(100 - 10, 160)
        past = QPoint(100 - EDGE_THRESHOLD_PX - 2, 160)
        self.assertFalse(pointer_past_window_edge(win, inside))
        self.assertFalse(pointer_past_window_edge(win, just_out))
        self.assertTrue(pointer_past_window_edge(win, past))

    def test_layout_json_keeps_monitor_map(self):
        layout = ViewLayout.from_dict({
            "name": "shop",
            "mode": "linked",
            "monitor_layout": "2+2-stacked",
            "channel_monitors": {"CH1": 0, "CH2": 0, "CH3": 1, "CH4": 1},
        })
        raw = layout.to_dict()
        self.assertEqual(raw["channel_monitors"]["CH3"], 1)
        again = ViewLayout.from_dict(raw)
        self.assertEqual(again.monitor_layout, "2+2-stacked")
        self.assertEqual(again.channel_monitors["CH4"], 1)


class MonitorUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _window(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        self.addCleanup(win.close)
        win._simulate_second_screen = True
        win.show()
        self._app.processEvents()
        return win

    def _frame(self, win):
        win.hw_cb.setCurrentText(SOURCE_SIM)
        self._app.processEvents()
        for i in range(4):
            win._set_channel_enabled(i, True)
        win._sim_signal = "crank_cam"
        win.push_settings()
        frame, rate = win.sim_worker._generate_frame()
        win.on_frame(frame, rate)
        self._app.processEvents()
        return frame, rate

    def test_two_plus_two_opens_second_window_on_same_capture(self):
        win = self._window()
        frame, rate = self._frame(win)
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        self._app.processEvents()
        self.assertTrue(win._dual_monitor_active())
        self.assertIsNotNone(win._channel_window)
        self.assertTrue(win._channel_window.isVisible())
        self.assertEqual(win._channel_monitors["CH3"], 1)
        self.assertTrue(win.main_channel_board.isVisible())
        self.assertIn("CH1", win.main_channel_board.panes)
        self.assertNotIn("CH3", win.main_channel_board.panes)
        # Same in-memory capture, no second worker.
        np.testing.assert_allclose(win._last_traces["CH3"], frame["CH3"])
        win._bring_channel_back("CH3")
        win._bring_channel_back("CH4")
        self._app.processEvents()
        self.assertFalse(win._dual_monitor_active())

    def test_fallback_without_second_screen(self):
        win = self._window()
        win._simulate_second_screen = False
        win._apply_monitor_channel_preset(PRESET_1_3)
        self._app.processEvents()
        self.assertFalse(win._dual_monitor_active())
        self.assertIsNone(win._channel_window)
        self.assertIn("Second monitor not connected", win._status)

    def test_split_and_unlocked_draw_on_second_window(self):
        win = self._window()
        self._frame(win)
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        win._set_view_mode(MODE_LINKED_SPLIT)
        self._app.processEvents()
        self.assertTrue(win._channel_window.split.isVisible())
        win._channel_ms["CH3"] = 1.0
        win._channel_ms["CH4"] = 2.0
        win._set_view_mode(MODE_UNLOCKED)
        self._app.processEvents()
        self.assertTrue(win._channel_window.unlocked.isVisible())
        self.assertTrue(win._channel_window.badge.isVisible())

    def test_detached_window_shows_timebase_and_link_state(self):
        win = self._window()
        self._frame(win)
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        self._app.processEvents()
        detached = win._channel_window
        self.assertIn("ms/div", detached.timebase_label.text())
        self.assertEqual(detached.link_badge.text(), "Time-linked")
        self.assertEqual(win.main_link_badge.text(), "Time-linked")
        self.assertFalse(detached.badge.isVisible())
        win.tb_ch[2].click()
        win.tb_ch[3].click()
        self._app.processEvents()
        win.tb_cb.setCurrentText("2 ms/div")
        self._app.processEvents()
        win._paint_secondary_views()
        self._app.processEvents()
        self.assertEqual(detached.link_badge.text(), "Unlocked")
        self.assertEqual(win.main_link_badge.text(), "Unlocked")
        self.assertTrue(detached.badge.isVisible())
        self.assertIn("UNLOCKED TIME", detached.badge.text())
        self.assertIn("2 ms/div", detached.timebase_label.text())

    def test_trigger_marker_matches_across_windows(self):
        win = self._window()
        self._frame(win)
        win.mode_cb.setCurrentText("Auto")
        win.lvl_spin.setValue(1.0)
        win.src_cb.setCurrentText("CH1")
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        win._paint_secondary_views()
        self._app.processEvents()
        self.assertIsNotNone(win._trigger_time)
        main_times = win.main_channel_board.trigger_times()
        det_times = win._channel_window.trigger_times()
        self.assertTrue(main_times)
        self.assertTrue(det_times)
        for t in main_times + det_times:
            self.assertAlmostEqual(t, win._trigger_time, places=9)

    def test_time_cursors_link_across_windows(self):
        win = self._window()
        self._frame(win)
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        win.act_rulers.setChecked(True)
        self._app.processEvents()
        win._paint_secondary_views()
        self._app.processEvents()
        main_pane = win.main_channel_board.panes["CH1"]
        det_pane = win._channel_window.board.panes["CH3"]
        self.assertTrue(main_pane.marks.t1.isVisible())
        self.assertTrue(det_pane.marks.t1.isVisible())
        main_pane.marks.t1.setValue(0.012)
        main_pane.marks.t2.setValue(0.018)
        self._app.processEvents()
        self.assertAlmostEqual(win._cursor_t1, 0.012, places=9)
        self.assertAlmostEqual(win._cursor_t2, 0.018, places=9)
        self.assertAlmostEqual(det_pane.marks.t1.value(), 0.012, places=9)
        self.assertAlmostEqual(det_pane.marks.t2.value(), 0.018, places=9)
        self.assertEqual(win.main_delta_label.text(), win._channel_window.delta_label.text())
        self.assertEqual(win.main_delta_label.text(), "Δt 6.000 ms")
        det_pane.marks.t1.setValue(0.020)
        self._app.processEvents()
        self.assertAlmostEqual(main_pane.marks.t1.value(), 0.020, places=9)
        self.assertEqual(win.main_delta_label.text(), "Δt 2.000 ms")
        self.assertEqual(win._channel_window.delta_label.text(), "Δt 2.000 ms")

    def test_triangle_offset_still_moves_waveform(self):
        win = self._window()
        self._frame(win)
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        self._app.processEvents()
        pane = win.main_channel_board.panes["CH1"]
        self.assertTrue(pane.handle.isVisible())
        pane.handle.setPos(pane.handle.pos().x(), 1.25)
        self._app.processEvents()
        self.assertAlmostEqual(win.view.layout.offset("CH1"), 1.25, places=6)
        self.assertAlmostEqual(pane._offset, 1.25, places=6)

    def test_triangle_drag_past_edge_moves_channel_on_release(self):
        win = self._window()
        self._frame(win)
        self._app.processEvents()
        geo = win.frameGeometry()
        win._begin_handle_drag("CH1", 0)
        inside = QPoint(geo.center().x(), geo.center().y())
        win._update_handle_drag(inside)
        self.assertFalse(win._handle_drag["armed"])
        self.assertEqual(win._channel_monitors["CH1"], 0)
        past = QPoint(geo.right() + EDGE_THRESHOLD_PX + 8, geo.center().y())
        win._update_handle_drag(past)
        self.assertTrue(win._handle_drag["armed"])
        self.assertTrue(win._drag_ghost.isVisible())
        win._finish_handle_drag()
        self._app.processEvents()
        self.assertEqual(win._channel_monitors["CH1"], 1)
        self.assertTrue(win._dual_monitor_active())
        self.assertIsNotNone(win._channel_window)
        self.assertIn("CH1", win._channel_window.board.panes)

    def test_triangle_drag_short_of_threshold_does_not_switch(self):
        win = self._window()
        self._frame(win)
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        self._app.processEvents()
        geo = win.frameGeometry()
        win._begin_handle_drag("CH2", 0)
        win._update_handle_drag(QPoint(geo.right() + 8, geo.center().y()))
        self.assertFalse(win._handle_drag["armed"])
        win._finish_handle_drag()
        self._app.processEvents()
        self.assertEqual(win._channel_monitors["CH2"], 0)

    def test_escape_cancels_triangle_window_drag(self):
        win = self._window()
        self._frame(win)
        win.view.set_channel_offset("CH1", 0.4)
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        self._app.processEvents()
        geo = win.frameGeometry()
        win._begin_handle_drag("CH1", 0)
        win.view.set_channel_offset("CH1", 1.1)
        win._update_handle_drag(QPoint(geo.right() + EDGE_THRESHOLD_PX + 8, geo.center().y()))
        self.assertTrue(win._handle_drag["armed"])
        win._cancel_handle_drag()
        win._finish_handle_drag()
        self._app.processEvents()
        self.assertEqual(win._channel_monitors["CH1"], 0)
        self.assertAlmostEqual(win.view.layout.offset("CH1"), 0.4, places=6)
        self.assertFalse(win._drag_ghost.isVisible())

    def test_triangle_drag_brings_channel_back(self):
        win = self._window()
        self._frame(win)
        win._apply_monitor_channel_preset(PRESET_2_2_STACK)
        self._app.processEvents()
        geo = win._channel_window.frameGeometry()
        win._begin_handle_drag("CH3", 1)
        win._update_handle_drag(QPoint(geo.left() - EDGE_THRESHOLD_PX - 8, geo.center().y()))
        self.assertTrue(win._handle_drag["armed"])
        win._finish_handle_drag()
        self._app.processEvents()
        self.assertEqual(win._channel_monitors["CH3"], 0)
        self.assertIn("CH3", win.main_channel_board.panes)

    def test_saved_preset_restores_monitor_map(self):
        win = self._window()
        path = os.path.join(views_dir(), "dual_2_2_stacked.json")
        layout = load_view_preset(path)
        win._apply_view_layout(layout)
        self._app.processEvents()
        self.assertEqual(win._channel_monitors["CH1"], 0)
        self.assertEqual(win._channel_monitors["CH4"], 1)
        self.assertEqual(win.monitor_cb.currentData(), PRESET_2_2_STACK)


if __name__ == "__main__":
    unittest.main()
