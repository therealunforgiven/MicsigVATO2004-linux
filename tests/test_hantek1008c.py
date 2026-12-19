"""Hantek 1008C decode, protocol math, calibration, warm Stop/Run, and simulator."""

import os
import sys
import tempfile
import time
import unittest

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "ui"))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from hantek1008c.calibration import HantekCalibration  # noqa: E402
from hantek1008c.decode import (  # noqa: E402
    CorruptCapture,
    align_trigger,
    apply_deskew,
    decode_banks,
    deinterleave,
    reject_if_glitch,
    unpack_u16_words,
)
from hantek1008c.device import Hantek1008CDevice  # noqa: E402
from hantek1008c.protocol import (  # noqa: E402
    INIT_SEQUENCE,
    family_rate,
    packets_for_size,
    physical_width,
    samples_per_channel,
)
from hantek1008c.simulator import HantekSimWorker, generate_automotive_frame  # noqa: E402
from hantek1008c.usb_link import MemoryLink  # noqa: E402
from hantek1008c.worker import Hantek1008CWorker  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


def _pack_words(words):
    return np.asarray(words, dtype="<u2").tobytes()


def _interleave(channel_values, enabled):
    flags = list(enabled)
    active = [i for i, on in enumerate(flags) if on]
    width = physical_width(len(active) or 1)
    n = min(len(channel_values[i]) for i in active)
    lanes = []
    for sample in range(n):
        row = []
        for lane in range(width):
            if lane < len(active):
                row.append(int(channel_values[active[lane]][sample]) & 0x0FFF)
            else:
                row.append(0)
        lanes.extend(row)
    raw = _pack_words(lanes)
    mid = len(raw) // 2
    if mid % 2:
        mid -= 1
    return raw[:mid], raw[mid:]


class FakeHantek:
    def __init__(self, enabled=None, glitch=False):
        self.enabled = list(enabled or [True] * 8)
        self.glitch = glitch
        self.commands = []
        self.status_ready_after = 1
        self._polls = 0
        self._bank = 2
        self._offset = 0
        self._banks = self._build_banks()

    def handle(self, payload, size):
        cmd = bytes(payload)
        self.commands.append(cmd)
        opcode = cmd[0] if cmd else 0
        if opcode == 0xC6:
            self._bank = cmd[1] if len(cmd) > 1 else 2
            self._offset = 0
            return (4000).to_bytes(2, "big")
        if opcode == 0xA6:
            raw = self._banks.get(self._bank, b"")
            packet = raw[self._offset:self._offset + 64]
            self._offset += 64
            return packet
        if opcode == 0xA5:
            self._polls += 1
            status = 2 if self._polls >= self.status_ready_after else 0
            return bytes([0xA5, status])
        if opcode in (0xB5, 0xB6, 0xF7, 0xF8):
            return bytes(64)
        if opcode == 0xFA:
            return bytes(56)
        if opcode == 0xE5:
            return bytes.fromhex("d606")
        return cmd[:1] + bytes(max(0, size - 1))

    def _build_banks(self):
        words = []
        for i in range(4000):
            value = 2048 + (i % 17)
            if self.glitch and i == 3:
                value = 5000
            words.append(value)
        raw = _pack_words(words)
        return {2: raw[:4000], 3: raw[4000:]}


class ProtocolMathTests(unittest.TestCase):
    def test_physical_width_and_family_rates(self):
        self.assertEqual(physical_width(1), 1)
        self.assertEqual(physical_width(2), 2)
        self.assertEqual(physical_width(3), 4)
        self.assertEqual(physical_width(4), 4)
        self.assertEqual(physical_width(5), 6)
        self.assertEqual(physical_width(6), 6)
        self.assertEqual(physical_width(7), 8)
        self.assertEqual(physical_width(8), 8)
        self.assertEqual(family_rate(1), 2_400_000.0)
        self.assertEqual(family_rate(2), 1_200_000.0)
        self.assertEqual(family_rate(3), 600_000.0)
        self.assertEqual(family_rate(4), 600_000.0)
        self.assertEqual(family_rate(6), 400_000.0)
        self.assertEqual(family_rate(8), 300_000.0)
        self.assertEqual(samples_per_channel(8), 500)
        self.assertEqual(packets_for_size(4000), 63)

    def test_init_sequence_matches_public_opcodes(self):
        self.assertEqual(INIT_SEQUENCE[0], bytes([0xB0]))
        self.assertEqual(INIT_SEQUENCE[1], bytes([0xF3]))
        self.assertEqual(INIT_SEQUENCE[-1], bytes.fromhex("AC 01 F4 00 09 C5 00 09 C5"))


class DecodeTests(unittest.TestCase):
    def _round_trip(self, count):
        enabled = [i < count for i in range(8)]
        n = samples_per_channel(count)
        channels = []
        for ch in range(8):
            channels.append(np.arange(n) + 100 * (ch + 1))
        bank_a, bank_b = _interleave(channels, enabled)
        words = unpack_u16_words(bank_a + bank_b)
        traces, width, _flags = deinterleave(words, enabled)
        self.assertEqual(width, physical_width(count))
        self.assertEqual(len(traces), count)
        for ch in range(count):
            name = f"CH{ch + 1}"
            self.assertEqual(len(traces[name]), n)
            np.testing.assert_array_equal(traces[name], channels[ch][:n] & 0x0FFF)

    def test_unpack_1_2_4_6_8_channels(self):
        for count in (1, 2, 4, 6, 8):
            self._round_trip(count)

    def test_odd_three_channels_use_width_four(self):
        self._round_trip(3)
        self.assertEqual(physical_width(3), 4)

    def test_glitch_words_are_rejected(self):
        words = np.array([2048, 2049, 5000, 2050], dtype=np.uint16)
        with self.assertRaises(CorruptCapture):
            reject_if_glitch(words)
        enabled = [True] + [False] * 7
        raw = _pack_words([2048, 5000, 2049, 2050])
        with self.assertRaises(CorruptCapture):
            decode_banks(raw, b"", enabled, [3] * 8, align=False, deskew=False)

    def test_software_trigger_alignment(self):
        n = 80
        y = np.zeros(n)
        y[30:] = 5.0
        traces = {"CH1": y.copy(), "CH2": y.copy() + 0.2}
        aligned, shift = align_trigger(traces, "CH1", "r", 2.5)
        self.assertNotEqual(shift, 0)
        crossing = int(np.where(aligned["CH1"] >= 2.5)[0][0])
        self.assertLessEqual(abs(crossing - (n // 5)), 2)

    def test_channel_deskew_shifts_later_channels_earlier(self):
        rate = 300_000.0
        n = 64
        t = np.arange(n)
        traces = {
            "CH1": t.astype(np.float64),
            "CH2": (t - (rate / 2_400_000.0)).astype(np.float64),
        }
        out = apply_deskew(traces, rate, enabled=True)
        # CH2 is sampled later; deskew should move its ramp toward CH1.
        self.assertLess(abs(float(out["CH2"][10]) - float(out["CH1"][10])), 0.2)


class CalibrationTests(unittest.TestCase):
    def test_zero_gain_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "cal.json")
            cal = HantekCalibration(path=path, serial="unit-a")
            cal.set_channel(0, 3, zero=2010.5, gain=1.02)
            cal.save()
            loaded = HantekCalibration(path=path, serial="unit-a")
            zero, gain = loaded.lookup(0, 3)
            self.assertAlmostEqual(zero, 2010.5)
            self.assertAlmostEqual(gain, 1.02)
            stored = loaded.zero_from_counts({"CH1": [2000, 2002, 2004]}, [3] * 8)
            self.assertAlmostEqual(stored["CH1"], 2002.0)
            again = HantekCalibration(path=path, serial="unit-a")
            zero, _gain = again.lookup(0, 3)
            self.assertAlmostEqual(zero, 2002.0)


class DeviceAndWorkerTests(unittest.TestCase):
    def test_capture_reads_ceil_packets_and_sends_keepalive(self):
        fake = FakeHantek()
        link = MemoryLink(fake.handle)
        device = Hantek1008CDevice(link=link, sleeper=lambda _s: None)
        device.open()
        device.initialize()
        settings = {
            "enabled": [True] * 8,
            "vdiv": ["5V"] * 8,
            "timebase": "1ms",
            "triggersource": "CH1",
            "triggerslope": "r",
            "triggerlevel": 0.0,
            "device_mode": "Auto",
            "deskew": False,
        }
        captured = device.capture_frame(settings, force_after_s=0.0)
        self.assertIsNotNone(captured)
        traces, rate = captured
        self.assertEqual(set(traces), {f"CH{i}" for i in range(1, 9)})
        self.assertEqual(len(traces["CH1"]), 500)
        self.assertGreater(rate, 0)
        opcodes = [cmd[0] for cmd in link.writes]
        self.assertIn(0xF3, opcodes)
        self.assertIn(0xA4, opcodes)
        self.assertIn(0xC0, opcodes)
        self.assertEqual(opcodes.count(0xA6), 63 * 2)
        device.close()
        self.assertTrue(link.closed)

    def test_warm_stop_keeps_usb_and_f3_then_run_resumes(self):
        _app()
        fake = FakeHantek()
        fake.status_ready_after = 1
        link = MemoryLink(fake.handle)
        worker = Hantek1008CWorker(link=link)
        frames = []
        worker.frame_ready.connect(lambda traces, rate: frames.append((traces, rate)))
        worker.running = True
        worker.start()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not frames:
            _app().processEvents()
            time.sleep(0.02)
        self.assertTrue(frames, "live worker published no frames")
        worker.pause()
        time.sleep(0.15)
        _app().processEvents()
        paused_at = len(frames)
        writes_at_pause = len(link.writes)
        time.sleep(1.0)
        _app().processEvents()
        self.assertEqual(len(frames), paused_at)
        self.assertTrue(link.opened)
        self.assertFalse(link.closed)
        later = link.writes[writes_at_pause:]
        self.assertTrue(any(cmd[:1] == b"\xf3" for cmd in later), later[:8])
        worker.resume()
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and len(frames) <= paused_at:
            _app().processEvents()
            time.sleep(0.02)
        self.assertGreater(len(frames), paused_at)
        worker.shutdown()
        worker.wait(1500)
        self.assertTrue(link.closed)


class SimulatorTests(unittest.TestCase):
    def test_eight_channel_automotive_frame(self):
        traces, rate = generate_automotive_frame(phase=0.0, noise=0.0)
        self.assertEqual(rate, 300_000.0)
        self.assertEqual(set(traces), {f"CH{i}" for i in range(1, 9)})
        for name, series in traces.items():
            self.assertEqual(len(series), 500, name)
        self.assertGreater(float(np.max(traces["CH1"]) - np.min(traces["CH1"])), 2.0)
        self.assertGreater(float(np.max(traces["CH2"])), 4.0)
        self.assertGreater(float(np.max(traces["CH3"])), 10.0)
        self.assertGreater(float(np.max(traces["CH7"])), 5.0)

    def test_simulator_worker_publishes_eight_channels(self):
        _app()
        worker = HantekSimWorker()
        frames = []
        worker.frame_ready.connect(lambda traces, rate: frames.append(traces))
        worker.running = True
        worker.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not frames:
            _app().processEvents()
            time.sleep(0.02)
        worker.shutdown()
        worker.wait(1000)
        self.assertTrue(frames)
        self.assertEqual(set(frames[0]), {f"CH{i}" for i in range(1, 9)})


if __name__ == "__main__":
    unittest.main()
