# SPDX-License-Identifier: GPL-3.0-or-later
"""Plot measurements and PNG output. No scope and no window."""

import os
import sys
import tempfile
import unittest

os.environ.setdefault("MPLBACKEND", "Agg")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))

try:
    import numpy as np
except ImportError:  # pragma: no cover - CI installs numpy
    np = None

from vto_frame import build_frame  # noqa: E402
from vto_plot import (  # noqa: E402
    draw, fmt_title, load_raw, load_sr, measure, median_smooth, parse_rate,
    trim_traces,
)
from vto_srzip import write_session  # noqa: E402


def square(n, period, high=1.1, low=-1.1, noise=0.0, seed=1):
    rng = np.random.default_rng(seed)
    phase = np.arange(n) % period
    y = np.where(phase < period // 2, high, low).astype(np.float64)
    if noise:
        y = y + rng.normal(0, noise, size=n)
    return y


@unittest.skipUnless(np is not None, "numpy is required for plot tests")
class MeasureTests(unittest.TestCase):
    def test_square_frequency_and_vpp(self):
        # 50 MSa/s, period 2000 samples -> 25 kHz. Noise is smaller than the step.
        sample_hz = 50_000_000
        raw = square(8000, 2000, noise=0.08)
        smooth = median_smooth(raw, 21)
        freq, vpp = measure(smooth, sample_hz)
        self.assertAlmostEqual(freq, 25_000, delta=250)
        self.assertAlmostEqual(vpp, 2.2, delta=0.15)
        # Two cycles starting high: only one rising edge, two falling edges.
        long = square(100000, 50000, high=0.11, low=-0.11, noise=0.01)
        freq, vpp = measure(median_smooth(long, 201), 50_000_000)
        self.assertAlmostEqual(freq, 1000, delta=20)
        self.assertAlmostEqual(vpp, 0.22, delta=0.02)
        # The median sits on the rails, not on the raw spikes.
        self.assertLess(np.max(np.abs(smooth)) , np.max(np.abs(raw)) + 0.02)
        self.assertGreater(np.max(np.abs(raw)), 1.1)

    def test_flat_trace_has_no_frequency(self):
        freq, vpp = measure(np.zeros(100), 1_000_000)
        self.assertIsNone(freq)
        self.assertAlmostEqual(vpp, 0.0)

    def test_title_text(self):
        self.assertIn("1.000 kHz", fmt_title("CH1", 1000, 0.218))
        self.assertIn("0.218 V p-p", fmt_title("CH1", 1000, 0.218))
        self.assertNotIn("kHz", fmt_title("CH2", None, 0.04))

    def test_rate_parser(self):
        self.assertEqual(parse_rate("50 MHz"), 50_000_000)
        self.assertEqual(parse_rate("2 kHz"), 2000)


@unittest.skipUnless(np is not None, "numpy is required for plot tests")
class FileTests(unittest.TestCase):
    def test_sr_roundtrip_and_png(self):
        import matplotlib
        matplotlib.use("Agg")
        sample_hz = 50_000_000
        wave = square(4000, 2000, high=1.0, low=-1.0, noise=0.02)
        with tempfile.TemporaryDirectory() as tmp:
            sr = os.path.join(tmp, "cap.sr")
            png = os.path.join(tmp, "cap.png")
            write_session(sr, [wave, wave * 0.2], sample_hz, ["CH1", "CH2"])
            traces, rate = load_sr(sr)
            self.assertEqual(rate, sample_hz)
            self.assertEqual([name for name, _ in traces], ["CH1", "CH2"])
            self.assertEqual(len(traces[0][1]), 4000)
            self.assertAlmostEqual(float(traces[0][1][0]), float(wave[0]), places=5)
            fig = draw(trim_traces(traces, 4000), rate, out_path=png, median=11)
            self.assertIsNotNone(fig)
            import matplotlib.pyplot as plt
            plt.close(fig)
            with open(png, "rb") as fh:
                self.assertEqual(fh.read(8), b"\x89PNG\r\n\x1a\n")

    def test_raw_frame_png(self):
        import matplotlib
        matplotlib.use("Agg")
        # 12 counts peak to peak at 1 V/div, probe x10 -> 120/55 volts.
        period = 40
        counts = [6 if (i % period) < period // 2 else -6 for i in range(200)]
        buf = build_frame([counts])
        with tempfile.TemporaryDirectory() as tmp:
            frame = os.path.join(tmp, "frame_00.bin")
            png = os.path.join(tmp, "frame.png")
            with open(frame, "wb") as fh:
                fh.write(buf)
            traces, rate = load_raw(frame, [1.0, 5, 5, 5], probe=10, sample_hz=50_000_000)
            self.assertEqual(rate, 50_000_000)
            self.assertAlmostEqual(float(traces[0][1][0]), 6 * 1.0 * 10 / 55)
            fig = draw(traces, rate, out_path=png, median=5)
            import matplotlib.pyplot as plt
            plt.close(fig)
            self.assertTrue(os.path.getsize(png) > 1000)


if __name__ == "__main__":
    unittest.main()
