"""View-slicing math and JSON layout preset load/save."""

import json
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from view_layer import (  # noqa: E402
    MODE_LINKED,
    MODE_LINKED_SPLIT,
    MODE_UNLOCKED,
    ViewLayout,
    apply_timebase_to_channels,
    capture_span_seconds,
    compare_needs_unlocked_stamp,
    detail_window,
    find_trigger_time,
    format_cursor_delta,
    linked_layout,
    ms_per_div_from_label,
    slice_samples,
    snap_channels_together,
    span_seconds,
    timebases_differ,
    window_for_span,
    window_timebase_label,
    windows_are_time_linked,
)
from view_presets import (  # noqa: E402
    list_view_presets,
    load_view_preset,
    save_view_preset,
    views_dir,
)
from quick_tips import (  # noqa: E402
    QUICK_TIPS,
    pick_tip,
    record_launch,
    set_tips_disabled,
    should_show_tip,
    tip_for_launch,
)


class _MemSettings:
    def __init__(self):
        self._data = {}

    def value(self, key, default=None):
        return self._data.get(key, default)

    def setValue(self, key, value):
        self._data[key] = value

    def sync(self):
        return None


class ViewSliceMathTests(unittest.TestCase):
    def test_span_is_ten_divisions(self):
        self.assertAlmostEqual(span_seconds(1.0), 0.010)
        self.assertAlmostEqual(span_seconds(20.0), 0.200)
        self.assertAlmostEqual(ms_per_div_from_label("100 us/div"), 0.1)
        self.assertAlmostEqual(ms_per_div_from_label("20 ms/div"), 20.0)

    def test_slice_does_not_mutate_raw_samples(self):
        rate = 1000.0
        y = np.linspace(-1.0, 1.0, 201)
        raw = y.copy()
        t, sl, start, stop = slice_samples(y, rate, span_seconds(20.0), pan_frac=1.0)
        np.testing.assert_array_equal(y, raw)
        self.assertGreater(len(sl), 10)
        self.assertEqual(stop - start, len(sl))
        self.assertAlmostEqual(float(t[-1] - t[0]), (len(sl) - 1) / rate, places=9)
        # 20 ms/div is 200 ms, but the capture is only 200 ms of 1 kHz? 201 samples = 0.2 s
        self.assertLessEqual(float(t[-1]), capture_span_seconds(len(y), rate) + 1e-12)

    def test_one_ms_window_is_shorter_than_twenty_ms_overview(self):
        rate = 50_000.0
        n = 10_000  # 0.2 s
        y = np.arange(n, dtype=np.float64)
        _t20, sl20, a0, a1 = slice_samples(y, rate, span_seconds(20.0), pan_frac=1.0)
        _t1, sl1, b0, b1 = slice_samples(y, rate, span_seconds(1.0), pan_frac=1.0)
        self.assertGreater(len(sl20), len(sl1) * 10)
        self.assertEqual(a1, n)
        self.assertEqual(b1, n)
        self.assertGreater(b0, a0)
        np.testing.assert_array_equal(sl1, y[b0:b1])
        np.testing.assert_array_equal(y, np.arange(n, dtype=np.float64))

    def test_pan_moves_the_window_without_changing_span(self):
        rate = 1000.0
        y = np.arange(500, dtype=np.float64)
        live = window_for_span(len(y), rate, 0.050, pan_frac=1.0)
        old = window_for_span(len(y), rate, 0.050, pan_frac=0.0)
        self.assertEqual(live[1] - live[0], old[1] - old[0])
        self.assertEqual(live[1], len(y))
        self.assertEqual(old[0], 0)

    def test_detail_window_stays_inside_overview_and_time_locked(self):
        t0, t1 = detail_window(0.0, 0.200, 0.010, center=0.110)
        self.assertAlmostEqual(t1 - t0, 0.010, places=9)
        self.assertGreaterEqual(t0, 0.0)
        self.assertLessEqual(t1, 0.200)
        self.assertAlmostEqual(0.5 * (t0 + t1), 0.110, places=9)
        edge0, edge1 = detail_window(0.0, 0.200, 0.010, center=0.0)
        self.assertAlmostEqual(edge0, 0.0)
        self.assertAlmostEqual(edge1, 0.010)

    def test_trigger_time_and_window_link_math(self):
        rate = 1000.0
        y = np.array([-1.0, -0.5, 0.0, 0.5, 1.0, 0.2], dtype=np.float64)
        t = find_trigger_time(y, rate, 0.0, "r", which="first")
        self.assertIsNotNone(t)
        self.assertAlmostEqual(t, 0.002, places=9)
        t_last = find_trigger_time(y, rate, 0.0, "r", which="last")
        self.assertIsNotNone(t_last)
        self.assertGreaterEqual(t_last, t)
        self.assertIsNone(find_trigger_time(y, rate, 5.0, "r"))
        self.assertEqual(window_timebase_label({"CH1": 1.0, "CH2": 1.0}, ["CH1", "CH2"]), "1 ms/div")
        self.assertTrue(windows_are_time_linked([1.0, 1.0], [1.0, 1.0]))
        self.assertFalse(windows_are_time_linked([1.0], [2.0]))
        self.assertFalse(windows_are_time_linked([1.0], [1.0], unlocked=True))
        self.assertEqual(format_cursor_delta(0.001, 0.0035), "Δt 2.500 ms")

    def test_per_channel_timebase_apply_and_snap(self):
        names = ["CH1", "CH2", "CH3", "CH4"]
        ms = snap_channels_together({}, 20.0, names)
        self.assertFalse(timebases_differ(ms))
        ms = apply_timebase_to_channels(ms, ["CH3"], 1.0, names)
        self.assertTrue(timebases_differ(ms))
        self.assertEqual(ms["CH3"], 1.0)
        self.assertEqual(ms["CH1"], 20.0)
        ms = apply_timebase_to_channels(ms, ["CH1", "CH2"], 5.0, names)
        self.assertEqual(ms["CH1"], 5.0)
        self.assertEqual(ms["CH2"], 5.0)
        self.assertEqual(ms["CH4"], 20.0)
        ms = snap_channels_together(ms, 20.0, names)
        self.assertFalse(timebases_differ(ms))
        self.assertEqual(set(ms.values()), {20.0})
        mixed_tb = {"CH1": 20.0, "CH2": 1.0}
        self.assertFalse(compare_needs_unlocked_stamp("CH1", "Ref A", mixed_tb))
        self.assertTrue(compare_needs_unlocked_stamp("CH1", "CH2", mixed_tb))
        mixed = {"CH1": 20.0, "CH2": 20.0, "CH5": 1.0}
        self.assertTrue(timebases_differ(mixed))
        self.assertFalse(timebases_differ(mixed, enabled={"CH1": True, "CH2": True}))


class ViewPresetTests(unittest.TestCase):
    def test_builtin_presets_load(self):
        folder = views_dir()
        self.assertTrue(os.path.isdir(folder), folder)
        presets = {name: layout for name, _path, layout in list_view_presets([folder])}
        self.assertIn("Linked default", presets)
        self.assertEqual(presets["Linked default"].mode, MODE_LINKED)
        split = presets["Cam/crank overview + detail"]
        self.assertEqual(split.mode, MODE_LINKED_SPLIT)
        self.assertAlmostEqual(split.overview_ms_per_div, 20.0)
        self.assertAlmostEqual(split.detail_ms_per_div, 1.0)
        unlocked = presets["Injector vs crank unlocked"]
        self.assertEqual(unlocked.mode, MODE_UNLOCKED)
        self.assertAlmostEqual(unlocked.channel("CH1").ms_per_div, 20.0)
        self.assertAlmostEqual(unlocked.channel("CH2").ms_per_div, 1.0)
        cam = presets["Cam/crank correlation compare"]
        self.assertEqual(cam.mode, MODE_LINKED_SPLIT)
        ign = presets["Ignition timing compare"]
        self.assertEqual(ign.mode, MODE_LINKED_SPLIT)
        self.assertAlmostEqual(ign.detail_ms_per_div, 0.2)

    def test_round_trip_save_and_load(self):
        layout = linked_layout("5 ms/div", count=4)
        layout.name = "Shop crank"
        layout.mode = MODE_UNLOCKED
        layout.channels["CH2"].ms_per_div = 1.0
        layout.channels["CH2"].offset = 1.25
        layout.channels["CH2"].unit = "A"
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "shop-crank.json")
            save_view_preset(path, layout)
            loaded = load_view_preset(path)
            self.assertEqual(loaded.name, "Shop crank")
            self.assertEqual(loaded.mode, MODE_UNLOCKED)
            self.assertAlmostEqual(loaded.channel("CH1").ms_per_div, 5.0)
            self.assertAlmostEqual(loaded.channel("CH2").ms_per_div, 1.0)
            self.assertAlmostEqual(loaded.channel("CH2").offset, 1.25)
            self.assertEqual(loaded.channel("CH2").unit, "A")
            with open(path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            self.assertEqual(raw["mode"], MODE_UNLOCKED)

    def test_from_dict_rejects_unknown_mode_as_linked(self):
        layout = ViewLayout.from_dict({"name": "x", "mode": "nope", "overview_ms_per_div": 2})
        self.assertEqual(layout.mode, MODE_LINKED)


class QuickTipRuleTests(unittest.TestCase):
    def test_never_on_first_launches_then_one_tip(self):
        settings = _MemSettings()
        self.assertIsNone(tip_for_launch(settings))
        self.assertIsNone(tip_for_launch(settings))
        tip = tip_for_launch(settings)
        self.assertIsNotNone(tip)
        self.assertIn(tip, QUICK_TIPS)
        self.assertTrue(should_show_tip(3))
        self.assertFalse(should_show_tip(2))
        self.assertFalse(should_show_tip(1))

    def test_dont_show_again_stops_tips(self):
        settings = _MemSettings()
        record_launch(settings)
        record_launch(settings)
        set_tips_disabled(settings, True)
        self.assertIsNone(tip_for_launch(settings))
        self.assertFalse(should_show_tip(9, disabled=True))

    def test_pick_tip_stays_in_the_short_list(self):
        class _Rng:
            def choice(self, items):
                return items[1]

        self.assertEqual(pick_tip(rng=_Rng()), QUICK_TIPS[1])
        self.assertEqual(len(QUICK_TIPS), 3)


if __name__ == "__main__":
    unittest.main()
