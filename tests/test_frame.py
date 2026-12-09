# SPDX-License-Identifier: GPL-3.0-or-later
"""Frame decoder tests. No hardware and no bitstream."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from vto_frame import (  # noqa: E402
    FRAME_SIZE, PX_PER_DIV, WAVE_OFF, build_frame, channel_count, channels,
    flags_for_channels, header, sample_to_volts,
)


class FrameTests(unittest.TestCase):
    def test_layout_constants(self):
        self.assertEqual(FRAME_SIZE, 2012160)
        self.assertEqual(WAVE_OFF, 1192960)
        self.assertEqual(PX_PER_DIV, 55)
        self.assertEqual(1024 + 1126400 + 65536 + 4 * 204800, FRAME_SIZE)

    def test_channel_count_matches_captured_flags(self):
        # Session 6 header flags 0x08c7 were 4-channel mode.
        self.assertEqual(channel_count(0x08C7), 4)
        self.assertEqual(channel_count(flags_for_channels(4)), 4)
        self.assertEqual(channel_count(flags_for_channels(2)), 2)
        self.assertEqual(channel_count(flags_for_channels(1)), 1)

    def test_square_wave_scaling(self):
        # 55 pixels is one division. Probe x10 is the stock P130A.
        self.assertAlmostEqual(sample_to_volts(55, 1.0, 10.0), 10.0)
        self.assertAlmostEqual(sample_to_volts(55, 1.0, 1.0), 1.0)
        self.assertAlmostEqual(sample_to_volts(-110, 2.0, 10.0), -40.0)
        self.assertAlmostEqual(sample_to_volts(12, 1.0, 1.0), 12 / 55)
        # The captured cal square was about 12 counts peak to peak at 1 V/div,
        # 0.22 V at x1, about 2.2 V with the x10 probe.
        self.assertAlmostEqual(sample_to_volts(12, 1.0, 10.0), 120 / 55)
        self.assertAlmostEqual(sample_to_volts(0, 5.0, 10.0), 0.0)

    def test_round_trip_samples(self):
        samples = [
            [55, -55, 0, 12],
            [1, 2, 3, 4],
            [-1, -2, -3, -4],
            [1000, -1000, 7, 8],
        ]
        buf = build_frame(samples, sync=0x4E, frame_counter=16,
                          flags=0x08C7)
        self.assertEqual(len(buf), FRAME_SIZE)
        info = header(buf)
        self.assertEqual(info["sync"], 0x4E)
        self.assertTrue(info["wave_valid"])
        self.assertTrue(info["bitmap_valid"])
        self.assertEqual(info["n_ch"], 4)
        self.assertEqual(info["wave_len"], 4)
        self.assertEqual(info["frame_counter"], 16)
        self.assertEqual(channels(buf, info), samples)

    def test_short_buffer_rejected(self):
        with self.assertRaises(ValueError):
            channels(b"\x00" * 100)

    def test_wave_len_too_large(self):
        buf = bytearray(FRAME_SIZE)
        # wave_len lives in header words 2 and 3 (offset 4), little-endian.
        buf[4:8] = (200000).to_bytes(4, "little")
        info = header(bytes(buf))
        with self.assertRaises(ValueError):
            channels(bytes(buf), info)


if __name__ == "__main__":
    unittest.main()
