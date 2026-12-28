"""Phase 1 math channels: contracts, units, confidence, and edge cases."""

import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from capture_buffer import RawChannel, channel_from_samples, freeze_array  # noqa: E402
from math_channels import (  # noqa: E402
    OP_DIFF,
    OP_INVERT,
    OP_POWER,
    OP_SCALE,
    OP_SUM,
    MathChannelSpec,
    evaluate_math,
    spec_from_legacy_mode,
)


def _ch(name, values, unit="V", confidence="B", enabled=True, rate=1_000_000.0):
    return channel_from_samples(
        name, values, rate, unit=unit, confidence=confidence, enabled=enabled,
    )


class MathChannelTests(unittest.TestCase):
    def test_diff_sum_invert_and_power(self):
        a = _ch("CH1", [1.0, 2.0, 3.0, 4.0], confidence="A")
        b = _ch("CH2", [0.5, 0.5, 1.0, 1.5], confidence="B")
        sources = {"CH1": a, "CH2": b}

        diff = evaluate_math(MathChannelSpec(op=OP_DIFF, source_a="CH1", source_b="CH2"), sources)
        self.assertTrue(diff.ok)
        np.testing.assert_allclose(diff.v, [0.5, 1.5, 2.0, 2.5])
        self.assertEqual(diff.unit, "V")
        self.assertEqual(diff.confidence, "B")

        summed = evaluate_math(MathChannelSpec(op=OP_SUM, source_a="CH1", source_b="CH2"), sources)
        np.testing.assert_allclose(summed.v, [1.5, 2.5, 4.0, 5.5])

        inverted = evaluate_math(MathChannelSpec(op=OP_INVERT, source_a="CH2"), sources)
        np.testing.assert_allclose(inverted.v, [-0.5, -0.5, -1.0, -1.5])

        power = evaluate_math(
            MathChannelSpec(op=OP_POWER, source_a="CH1", source_b="CH2", unit="W"),
            {"CH1": a, "CH2": _ch("CH2", [0.5, 0.5, 1.0, 1.5], unit="A", confidence="B")},
        )
        np.testing.assert_allclose(power.v, [0.5, 1.0, 3.0, 6.0])
        self.assertEqual(power.unit, "W")

    def test_scale_offset_uses_configured_unit(self):
        src = _ch("CH1", [0.1, 0.2, 0.3], unit="V", confidence="A")
        result = evaluate_math(
            MathChannelSpec(op=OP_SCALE, source_a="CH1", scale=10.0, offset=1.0, unit="A"),
            {"CH1": src},
        )
        self.assertTrue(result.ok)
        np.testing.assert_allclose(result.v, [2.0, 3.0, 4.0])
        self.assertEqual(result.unit, "A")
        self.assertEqual(result.confidence, "A")

    def test_raw_arrays_are_not_mutated(self):
        raw = freeze_array([1.0, 2.0, 3.0, 4.0])
        a = RawChannel(name="CH1", t=[0, 1, 2, 3], v=raw, confidence="A")
        b = _ch("CH2", [1.0, 1.0, 1.0, 1.0])
        before = np.array(a.v, copy=True)
        evaluate_math(MathChannelSpec(op=OP_DIFF), {"CH1": a, "CH2": b})
        np.testing.assert_array_equal(a.v, before)
        self.assertFalse(a.v.flags.writeable)
        with self.assertRaises(ValueError):
            a.v[0] = 99.0

    def test_disabled_or_missing_source_fails_contract(self):
        a = _ch("CH1", [1.0, 2.0, 3.0])
        disabled = _ch("CH2", [1.0, 2.0, 3.0], enabled=False)
        missing = evaluate_math(MathChannelSpec(op=OP_DIFF, source_a="CH1", source_b="CH2"), {"CH1": a})
        self.assertFalse(missing.ok)
        self.assertIn("missing", missing.error)
        off = evaluate_math(
            MathChannelSpec(op=OP_DIFF, source_a="CH1", source_b="CH2"),
            {"CH1": a, "CH2": disabled},
        )
        self.assertFalse(off.ok)
        self.assertIn("disabled", off.error)

    def test_mismatched_lengths_truncate_with_warning(self):
        a = _ch("CH1", [1.0, 2.0, 3.0, 4.0, 5.0])
        b = _ch("CH2", [1.0, 1.0, 1.0])
        result = evaluate_math(MathChannelSpec(op=OP_SUM), {"CH1": a, "CH2": b})
        self.assertTrue(result.ok)
        self.assertEqual(len(result.v), 3)
        self.assertTrue(result.warnings)
        np.testing.assert_allclose(result.v, [2.0, 3.0, 4.0])

    def test_mismatched_sample_rates_are_rejected(self):
        a = channel_from_samples("CH1", [1.0, 2.0, 3.0], 1_000_000.0)
        b = channel_from_samples("CH2", [1.0, 2.0, 3.0], 500_000.0)
        result = evaluate_math(MathChannelSpec(op=OP_DIFF), {"CH1": a, "CH2": b})
        self.assertFalse(result.ok)
        self.assertIn("sample rates differ", result.error)

    def test_legacy_can_diff_mode_maps_to_ch1_minus_ch2(self):
        spec = spec_from_legacy_mode("CH1 - CH2 (Diff)")
        self.assertEqual(spec.op, OP_DIFF)
        self.assertEqual(spec.source_a, "CH1")
        self.assertEqual(spec.source_b, "CH2")

    def test_simulated_confidence_is_preserved(self):
        a = _ch("CH1", [1.0, 0.0, 1.0], confidence="S")
        b = _ch("CH2", [0.0, 0.0, 0.0], confidence="A")
        result = evaluate_math(MathChannelSpec(op=OP_DIFF), {"CH1": a, "CH2": b})
        self.assertEqual(result.confidence, "S")


if __name__ == "__main__":
    unittest.main()
