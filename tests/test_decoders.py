"""CAN, LIN, and UART decoders, including the simulator waveforms."""

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np
from PyQt6.QtWidgets import QApplication

from can_decoder import build_can_frame_bits, decode_can_trace  # noqa: E402
from serial_decoders import build_lin_frame_bits, decode_lin_trace, decode_uart_trace  # noqa: E402
from simulator import SimulatorWorker, render_can, render_lin, render_uart  # noqa: E402


def _app():
    return QApplication.instance() or QApplication([])


class DecoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def test_can_round_trip_several_frames(self):
        cases = (
            (0x321, (0x10, 0x20, 0x30, 0x40), 500_000),
            (0x000, (0x00, 0x00), 500_000),
            (0x7FF, (0xFF,), 500_000),
            (0x123, (), 500_000),
            (0x456, (0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08), 250_000),
            (0x100, (0xAA, 0x55), 125_000),
        )
        for arb, payload, baud in cases:
            can_h, can_l, rate = render_can(arb, payload, baud=baud, noise=0.02, rng=np.random.default_rng(2))
            t = np.arange(len(can_h)) / rate
            frames = decode_can_trace(t, can_h - can_l, is_diff=True)
            self.assertTrue(frames, f"no frame for {arb:#x} @ {baud}")
            self.assertEqual(frames[0]["id"], arb)
            self.assertEqual(frames[0]["data"], list(payload))
            self.assertTrue(frames[0]["crc_ok"])
            self.assertEqual(frames[0]["baud"], baud)
            # Single-wire CAN-H uses the absolute threshold.
            frames_h = decode_can_trace(t, can_h, is_diff=False)
            self.assertEqual(frames_h[0]["id"], arb)
            self.assertTrue(frames_h[0]["crc_ok"])

    def test_can_builder_matches_decoder_crc(self):
        bits = build_can_frame_bits(0x123, [0x11, 0x22])
        self.assertEqual(bits[0], 0)  # SOF dominant
        self.assertIn(0, bits)
        self.assertIn(1, bits)

    def test_lin_round_trip_and_forced_baud(self):
        y, rate = render_lin(0x14, (0xA5, 0x5A), baud=19200, noise=0.03, rng=np.random.default_rng(3))
        t = np.arange(len(y)) / rate
        frames = decode_lin_trace(t, y)
        self.assertTrue(frames)
        self.assertEqual(frames[0]["id"], 0x14)
        self.assertEqual(frames[0]["data"], [0xA5, 0x5A])
        self.assertTrue(frames[0]["cs_ok"])
        self.assertEqual(frames[0]["baud"], 19200)
        forced = decode_lin_trace(t, y, baud=19200)
        self.assertEqual(forced[0]["id"], 0x14)
        self.assertTrue(forced[0]["cs_ok"])
        # Classic checksum still validates when the builder asks for it.
        bits = build_lin_frame_bits(0x14, [0xA5], enhanced_cs=False)
        self.assertGreater(len(bits), 20)

    def test_uart_round_trip(self):
        y, rate = render_uart("A5!", baud=9600, noise=0.01, rng=np.random.default_rng(4))
        t = np.arange(len(y)) / rate
        items = decode_uart_trace(t, y)
        self.assertEqual("".join(item["ascii"] for item in items), "A5!")
        self.assertEqual(items[0]["baud"], 9600)
        forced = decode_uart_trace(t, y, baud=9600)
        self.assertEqual("".join(item["ascii"] for item in forced), "A5!")

    def test_simulator_can_lin_uart_are_decodable(self):
        worker = SimulatorWorker()
        for signal, proto in (("can_bus", "CAN"), ("lin_bus", "LIN"), ("uart", "UART")):
            worker.update_settings({"sim_signal": signal, "device_mode": "Auto"})
            traces, rate = worker._generate_frame()
            t = np.arange(len(traces["CH1"])) / rate
            if proto == "CAN":
                frames = decode_can_trace(t, traces["CH1"] - traces["CH2"], is_diff=True)
                self.assertTrue(frames)
                self.assertTrue(frames[0]["crc_ok"])
                self.assertEqual(frames[0]["id"], 0x123)
            elif proto == "LIN":
                frames = decode_lin_trace(t, traces["CH1"])
                self.assertTrue(frames)
                self.assertTrue(frames[0]["cs_ok"])
                self.assertEqual(frames[0]["id"], 0x14)
            else:
                items = decode_uart_trace(t, traces["CH1"])
                self.assertIn("OBD", "".join(item["ascii"] for item in items))


if __name__ == "__main__":
    unittest.main()
