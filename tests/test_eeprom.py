# SPDX-License-Identifier: GPL-3.0-or-later
"""Calibration EEPROM parser. No hardware and no personal dump."""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from vto_eeprom import (  # noqa: E402
    CAL_BYTES, crc16_modbus, parse_cal, r164_code,
)


def _put(buf, off, raw):
    buf[off:off + len(raw)] = raw


def build_block():
    """Same CH1 1 V / 2 V / 5 V cells as the captured 0x0105 block."""
    buf = bytearray(CAL_BYTES)
    struct.pack_into("<H", buf, 2, CAL_BYTES)
    buf[6] = 4
    buf[7] = 0x55
    struct.pack_into("<H", buf, 8, 0x12E0)
    for ch in range(4):
        for rng in range(14):
            idx = ch * 14 + rng
            _put(buf, 0x0A + idx * 4, struct.pack("<f", -1.0))
            _put(buf, 0x0EA + idx * 4, struct.pack("<f", 2.25))
            _put(buf, 0x21A + idx * 4, struct.pack("<f", 32768.0))
    cells = {
        10: (bytes.fromhex("690394c0"), bytes.fromhex("b82c1140"),
             bytes.fromhex("8370ff46")),
        11: (bytes.fromhex("7b1515c1"), bytes.fromhex("42721040"),
             bytes.fromhex("0167ff46")),
        12: (bytes.fromhex("5ad0bac1"), bytes.fromhex("a5521040"),
             bytes.fromhex("ffdcfe46")),
    }
    for rng, (coef, gain, zero) in cells.items():
        _put(buf, 0x0A + rng * 4, coef)
        _put(buf, 0x0EA + rng * 4, gain)
        _put(buf, 0x21A + rng * 4, zero)
    struct.pack_into("<H", buf, 0, crc16_modbus(buf[2:]))
    return bytes(buf)


class EepromTests(unittest.TestCase):
    def test_captured_ch1_codes(self):
        parsed = parse_cal(build_block())
        self.assertIsNotNone(parsed)
        ch1 = parsed["channels"][0]
        self.assertEqual(ch1[10]["r164"], 0x7B34)
        self.assertEqual(ch1[11]["r164"], 0x769A)
        self.assertEqual(ch1[12]["r164"], 0x68A1)
        self.assertAlmostEqual(ch1[10]["gain"], 2.2683544158935547, places=5)
        self.assertEqual(ch1[10]["range"], "1 V")
        self.assertEqual(ch1[3]["range"], "5 mV")
        # Centre position is part of the code, not a stored DAC word.
        self.assertEqual(r164_code(ch1[10]["zero"], ch1[10]["coef"]), 0x7B34)

    def test_rejects_a_bad_crc_and_a_short_buffer(self):
        blob = bytearray(build_block())
        blob[0x32] ^= 0xFF
        self.assertIsNone(parse_cal(blob))
        self.assertIsNone(parse_cal(b"\x00" * 100))
        self.assertIsNone(parse_cal(b"\x00" * CAL_BYTES))


if __name__ == "__main__":
    unittest.main()
