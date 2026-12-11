# SPDX-License-Identifier: GPL-3.0-or-later
"""The recorded init sequence must stay free of EEPROM writes and the unlock."""

import os
import struct
import subprocess
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "tools"))
from vto_steps import UNLOCK, bulk_transfers, iter_commands, load_steps, validate_steps  # noqa: E402

STEPS = os.path.join(ROOT, "tools", "init_steps_1v.json")


class StepTests(unittest.TestCase):
    def test_recorded_sequence_is_safe(self):
        steps = load_steps(STEPS)
        n_bulk = validate_steps(steps)
        self.assertGreater(n_bulk, 100)
        kinds = {s[0] for s in steps}
        self.assertEqual(kinds, {"ctrl", "fpga", "bulk"})
        # Control transfers are reads plus the documented FPGA setup.
        for step in steps:
            if step[0] != "ctrl":
                continue
            bm, req = step[2], step[3]
            self.assertIn(bm, (0x40, 0xC0))
            self.assertIn(req, (0xB2, 0xB3, 0xB4, 0xB5))
            if req == 0xB5:
                self.assertTrue(bm & 0x80, "EEPROM access must be a read")

    def test_no_unlock_and_known_run_command(self):
        steps = load_steps(STEPS)
        saw_run = False
        last_r240 = None
        for _dt, blob in bulk_transfers(steps):
            o = 0
            while o + 24 <= len(blob):
                typ, ln = struct.unpack_from("<II", blob, o + 16)
                self.assertNotEqual(typ, UNLOCK)
                payload = blob[o + 24:o + 24 + ln]
                if typ == 0x02022201 and len(payload) >= 12:
                    w0, nwords = struct.unpack_from("<II", payload, 0)
                    if (w0 >> 16) == 240 and nwords >= 1:
                        last_r240 = struct.unpack_from("<I", payload, 8)[0]
                        command = (last_r240 >> 8) & 0xFF
                        param = last_r240 & 0xFF
                        if command == 0x11 and param == 1:
                            saw_run = True
                o += 24 + ln
        self.assertTrue(saw_run)
        # Last recorded R240 is an "update registers" (0x55), counter 0x4e.
        self.assertEqual(last_r240, 0x804E5500)

    def test_replay_leaves_run_armed_on_ch4(self):
        """The 465 commands never Stop, and they leave R48 on CH4.

        A warm reopen has to Stop before replaying this, then write the
        driver's CH1 R48/R55. The first R240 counter is 3, so the
        warm-open Stop uses counter 2.
        """
        steps = load_steps(STEPS)
        first_counter = None
        last_r48 = None
        last_r55 = None
        last_r48_at = None
        last_run_at = None
        saw_stop = False
        n = 0
        for _dt, blob in bulk_transfers(steps):
            for typ, payload in iter_commands(blob):
                n += 1
                if typ != 0x02022201 or len(payload) < 12:
                    continue
                w0, nwords = struct.unpack_from("<II", payload, 0)
                addr = w0 >> 16
                if nwords < 1 or len(payload) < 8 + 4 * nwords:
                    continue
                words = struct.unpack_from("<" + "I" * nwords, payload, 8)
                if addr == 240:
                    counter = (words[0] >> 16) & 0x7FFF
                    command = (words[0] >> 8) & 0xFF
                    param = words[0] & 0xFF
                    if first_counter is None:
                        first_counter = counter
                    if command == 0x11 and param == 0:
                        saw_stop = True
                    if command == 0x11 and param == 1:
                        last_run_at = n
                elif addr == 48:
                    last_r48 = words[:4]
                    last_r48_at = n
                elif addr == 55:
                    last_r55 = words[:5]
        self.assertEqual(first_counter, 3)
        self.assertFalse(saw_stop)
        self.assertIsNotNone(last_run_at)
        self.assertLess(last_r48_at, last_run_at)
        self.assertEqual(last_r48, (0xF000, 0x3000, 0, 0))
        self.assertEqual(last_r55, (0, 0, 0, 0x2BE52DE5, 0))

    def test_generated_blob_matches_json(self):
        script = os.path.join(ROOT, "tools", "gen_init_blob.py")
        proc = subprocess.run([sys.executable, script, "--check"],
                              cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
