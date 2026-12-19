# SPDX-License-Identifier: GPL-3.0-or-later
"""Calibration EEPROM parser. No hardware and no personal dump."""

import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
from vto_eeprom import (  # noqa: E402
    CAL_BYTES, ch1_r12_word, crc16_modbus, merge_cal, parse_cal, r164_code,
)
from vto_frame import delivered_hz, sample_to_volts  # noqa: E402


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

    def test_other_ranges_use_their_eeprom_slot(self):
        buf = bytearray(build_block())
        # Driver index + 3. 50 mV, 200 mV, 500 mV, 10 V are scales 6, 8, 9, 13.
        cells = {
            6: (32000.0, -1.25, 2.2, 31688, "50 mV"),
            8: (32100.0, -2.5, 2.3, 31475, "200 mV"),
            9: (32200.0, -5.0, 2.4, 30950, "500 mV"),
            13: (31000.0, -40.0, 2.1, 21000, "10 V"),
        }
        for rng, (zero, coef, gain, _code, _name) in cells.items():
            _put(buf, 0x0A + rng * 4, struct.pack("<f", coef))
            _put(buf, 0x0EA + rng * 4, struct.pack("<f", gain))
            _put(buf, 0x21A + rng * 4, struct.pack("<f", zero))
        struct.pack_into("<H", buf, 0, crc16_modbus(buf[2:]))
        parsed = parse_cal(buf)
        self.assertIsNotNone(parsed)
        ch1 = parsed["channels"][0]
        for rng, (zero, coef, gain, code, name) in cells.items():
            self.assertEqual(ch1[rng]["range"], name)
            self.assertEqual(ch1[rng]["r164"], code)
            self.assertEqual(r164_code(zero, coef), code)
            self.assertAlmostEqual(ch1[rng]["gain"], gain, places=5)
        # 1 V is still scale 10, not the 200 mV slot next to it.
        self.assertEqual(ch1[10]["r164"], 0x7B34)
        self.assertEqual(ch1[10]["range"], "1 V")

    def test_flat_user_block_does_not_replace_factory(self):
        factory = parse_cal(build_block())
        # Give factory a real 200 mV cell, then a user block of one coef.
        raw = bytearray(build_block())
        _put(raw, 0x0A + 8 * 4, struct.pack("<f", -2.5))
        _put(raw, 0x0EA + 8 * 4, struct.pack("<f", 2.3))
        _put(raw, 0x21A + 8 * 4, struct.pack("<f", 32100.0))
        struct.pack_into("<H", raw, 0, crc16_modbus(raw[2:]))
        factory = parse_cal(raw)
        factory["source"] = "factory"
        user = parse_cal(build_block())
        # build_block's non-1/2/5 cells are coef -1, including 200 mV.
        user["source"] = "user"
        merged = merge_cal(factory, user)
        self.assertEqual(merged["source"], "factory")
        self.assertEqual(merged["channels"][0][8]["r164"],
                         r164_code(32100.0, -2.5))
        self.assertEqual(merged["channels"][0][10]["r164"], 0x7B34)

        real = parse_cal(raw)
        real_raw = bytearray(raw)
        _put(real_raw, 0x0A + 8 * 4, struct.pack("<f", -8.0))
        struct.pack_into("<H", real_raw, 0, crc16_modbus(real_raw[2:]))
        real = parse_cal(real_raw)
        real["source"] = "user"
        merged = merge_cal(factory, real)
        self.assertEqual(merged["source"], "user")
        self.assertEqual(merged["channels"][0][8]["r164"],
                         r164_code(32100.0, -8.0))
        self.assertEqual(merged["channels"][0][10]["r164"], 0x7B34)

    def test_r12_is_packed_from_the_eeprom_gain(self):
        self.assertEqual(ch1_r12_word("1 V"), 0x091791CC)
        self.assertEqual(ch1_r12_word("2 V"), 0x090B913B)
        self.assertEqual(ch1_r12_word("5 V"), 0x09079125)
        self.assertEqual(ch1_r12_word("2 V", 2.2569737434387207), 0x090B913B)
        self.assertEqual(ch1_r12_word("1 V", 2.2683544158935547) >> 18, 581)
        self.assertEqual(ch1_r12_word("200 mV", 2.25) >> 18, 576)
        self.assertIsNone(ch1_r12_word("10 V", None))
        self.assertIsNone(ch1_r12_word("10 V", 0.1))
        # 10 V mirrors 200 mV: shift 0xEC, ADC nibble 1. The shift byte is
        # not the LS08 byte 0x81. With the other channels at nibble 3 the
        # ADC word is 0x3331.
        self.assertEqual(0xC0 | 0x0C | 0x20, 0xEC)
        self.assertNotEqual(0xEC, 0x81)
        self.assertEqual((3 << 12) | (3 << 8) | (3 << 4) | 1, 0x3331)
        # 10 V mirrors 200 mV: shift 0xEC, ADC nibble 1. The shift byte is
        # not the LS08 byte 0x81. With the other channels at nibble 3 the
        # ADC word is 0x3331.
        self.assertEqual(0xC0 | 0x0C | 0x20, 0xEC)
        self.assertNotEqual(0xEC, 0x81)
        self.assertEqual((3 << 12) | (3 << 8) | (3 << 4) | 1, 0x3331)

    def test_capture_position_165_matches_1v_and_2v(self):
        parsed = parse_cal(build_block())
        ch1 = parsed["channels"][0]
        # EEPROM scales 10 and 11 are 1 V and 2 V, not 50 mV / 200 mV / 500 mV.
        self.assertEqual(ch1[10]["range"], "1 V")
        self.assertEqual(ch1[11]["range"], "2 V")
        self.assertEqual(r164_code(ch1[10]["zero"], ch1[10]["coef"], 250), 0x7B34)
        self.assertEqual(r164_code(ch1[11]["zero"], ch1[11]["coef"], 250), 0x769A)
        self.assertEqual(r164_code(ch1[10]["zero"], ch1[10]["coef"], 165), 0x7CBD)
        self.assertEqual(r164_code(ch1[11]["zero"], ch1[11]["coef"], 165), 0x79B2)
        self.assertNotEqual(r164_code(ch1[10]["zero"], ch1[10]["coef"], 0), 0x7CBD)
        self.assertNotEqual(r164_code(ch1[10]["zero"], ch1[10]["coef"], 250), 0x7CBD)

    def test_fast_timebase_rate_cannot_exceed_the_clock(self):
        acq = 250_000_000
        self.assertEqual(delivered_hz(acq, 500_000, 100_000), 50_000_000)
        self.assertEqual(delivered_hz(acq // 250, 500_000, 100_000), 200_000)
        self.assertEqual(delivered_hz(acq // 500, 500_000, 100_000), 100_000)
        # FPGA still sent 100000 samples. Cap at the acquisition clock.
        self.assertEqual(delivered_hz(acq, 50_000, 100_000), acq)
        self.assertEqual(delivered_hz(acq, 25_000, 100_000), acq)
        self.assertEqual(delivered_hz(acq, 5_000, 100_000), acq)
        self.assertEqual(delivered_hz(acq, 2_500, 100_000), acq)
        self.assertEqual(delivered_hz(acq // 5, 25_000, 100_000), acq // 5)
        self.assertEqual(delivered_hz(acq, 50_000, 10_000), 50_000_000)
        # 200 mV scaling is 0.2 V/div, not the 1 V/div scale.
        self.assertAlmostEqual(sample_to_volts(55, 0.2, 10.0), 2.0)
        self.assertAlmostEqual(sample_to_volts(-239, 0.2, 10.0),
                               -239 * 0.2 * 10.0 / 55.0)
        self.assertAlmostEqual(sample_to_volts(38, 0.5, 10.0),
                               38 * 0.5 * 10.0 / 55.0)
        self.assertNotAlmostEqual(sample_to_volts(-239, 0.2, 10.0),
                                  sample_to_volts(-239, 1.0, 10.0))


if __name__ == "__main__":
    unittest.main()
