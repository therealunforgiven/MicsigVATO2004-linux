# SPDX-License-Identifier: GPL-3.0-or-later
"""Sigrok session writer tests. The zip is what PulseView opens."""

import os
import struct
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from vto_frame import build_frame, header, channels, sample_to_volts  # noqa: E402
from vto_srzip import samplerate_string, write_session  # noqa: E402
from vto2sr import frames_to_volts  # noqa: E402


class SessionTests(unittest.TestCase):
    def test_samplerate_text(self):
        self.assertEqual(samplerate_string(50_000_000), "50 MHz")
        self.assertEqual(samplerate_string(2000), "2 kHz")
        self.assertEqual(samplerate_string(125), "125")

    def test_zip_layout_and_samples(self):
        columns = [
            [0.0, 1.5, -2.25],
            [10.0, 10.0, 10.0],
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "out.sr")
            write_session(path, columns, 50_000_000, ["CH1", "CH2"])
            with zipfile.ZipFile(path) as zf:
                names = set(zf.namelist())
                self.assertIn("version", names)
                self.assertIn("metadata", names)
                self.assertIn("analog-1-1-1", names)
                self.assertIn("analog-1-2-1", names)
                self.assertEqual(zf.read("version"), b"2")
                meta = zf.read("metadata").decode("utf-8")
                self.assertIn("samplerate=50 MHz", meta)
                self.assertIn("total analog=2", meta)
                self.assertIn("analog1=CH1", meta)
                self.assertIn("analog2=CH2", meta)
                self.assertNotIn("capturefile", meta)
                raw = zf.read("analog-1-1-1")
                vals = struct.unpack("<3f", raw)
                self.assertEqual(len(vals), 3)
                for got, want in zip(vals, columns[0]):
                    self.assertAlmostEqual(got, want, places=5)

    def test_frames_become_probe_scaled_volts(self):
        # 12 counts at 1 V/div, probe x10 -> 120/55 volts. Second channel is
        # at 5 V/div, matching the recorded init (CH1 1 V, others 5 V).
        samples = [[12, -12], [55, 0], [0, 0], [0, 0]]
        frame = build_frame(samples, flags=0x08C7)
        names, columns, rate = frames_to_volts(
            [frame, frame], [1.0, 5.0, 5.0, 5.0], probe=10.0)
        self.assertEqual(names, ["CH1", "CH2", "CH3", "CH4"])
        self.assertEqual(rate, 250_000_000 * 2 // 500_000)
        self.assertEqual(len(columns[0]), 4)  # two frames concatenated
        self.assertAlmostEqual(columns[0][0], sample_to_volts(12, 1.0, 10.0))
        self.assertAlmostEqual(columns[1][0], sample_to_volts(55, 5.0, 10.0))
        info = header(frame)
        self.assertEqual(channels(frame, info)[0][0], 12)

    def test_rejects_uneven_channels(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.sr")
            with self.assertRaises(ValueError):
                write_session(path, [[1.0, 2.0], [3.0]], 1000)


if __name__ == "__main__":
    unittest.main()
