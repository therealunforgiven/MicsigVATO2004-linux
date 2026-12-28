"""Simulated automotive and HVAC waveforms, including real CAN, LIN, and UART frames."""

from __future__ import annotations

import time

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

from can_decoder import build_can_frame_bits
from serial_decoders import build_lin_frame_bits


def _uart_bits(text):
    bits = []
    for ch in text:
        bits.append(0)
        value = ord(ch) & 0xFF
        for bit in range(8):
            bits.append((value >> bit) & 1)
        bits.append(1)
    return bits


def render_can(arb_id=0x123, payload=(0x11, 0x22, 0x33), baud=500_000, samples_per_bit=20, noise=0.0, rng=None):
    """CAN-H / CAN-L pair in volts at the BNC (1X probe sees the bus directly)."""
    bits = [1] * 12 + build_can_frame_bits(int(arb_id), list(payload)) + [1] * 24
    spb = int(samples_per_bit)
    n = len(bits) * spb
    can_h = np.empty(n, dtype=np.float64)
    can_l = np.empty(n, dtype=np.float64)
    for index, bit in enumerate(bits):
        sl = slice(index * spb, (index + 1) * spb)
        if bit == 0:
            can_h[sl] = 3.55
            can_l[sl] = 1.45
        else:
            can_h[sl] = 2.50
            can_l[sl] = 2.50
    if noise and rng is not None:
        can_h = can_h + rng.normal(0.0, noise, n)
        can_l = can_l + rng.normal(0.0, noise, n)
    return can_h, can_l, float(baud) * spb


def render_lin(lin_id=0x14, payload=(0xA5, 0x5A), baud=19200, samples_per_bit=16, noise=0.0, rng=None):
    """Single-wire LIN bus. Recessive is high (~12 V), dominant is low."""
    bits = [1] * 10 + build_lin_frame_bits(int(lin_id) & 0x3F, list(payload), enhanced_cs=True)
    spb = int(samples_per_bit)
    n = len(bits) * spb
    y = np.empty(n, dtype=np.float64)
    for index, bit in enumerate(bits):
        y[index * spb:(index + 1) * spb] = 12.0 if bit else 0.85
    if noise and rng is not None:
        y = y + rng.normal(0.0, noise, n)
    return y, float(baud) * spb


def render_uart(text="OBD", baud=9600, samples_per_bit=16, noise=0.0, rng=None):
    """8N1 UART idle-high waveform, volts at the BNC."""
    bits = [1] * 16 + _uart_bits(text) + [1] * 12
    spb = int(samples_per_bit)
    n = len(bits) * spb
    y = np.empty(n, dtype=np.float64)
    for index, bit in enumerate(bits):
        y[index * spb:(index + 1) * spb] = 5.0 if bit else 0.05
    if noise and rng is not None:
        y = y + rng.normal(0.0, noise, n)
    return y, float(baud) * spb


class SimulatorWorker(QThread):
    frame_ready = pyqtSignal(dict, float)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.running = False
        self._quit = False
        self.settings = {
            "sim_signal": "cal", "device_mode": "Auto",
            "triggersource": "CH1", "triggerslope": "r",
            "triggerlevel": 1.0, "buffersize": "100000",
        }
        self._phase = 0.0

    def update_settings(self, new_settings):
        self.settings.update(new_settings)

    def _generate_frame(self):
        """Return BNC volts. The UI applies the probe factor on top of these samples."""
        sig = self.settings.get("sim_signal", "cal")
        rng = np.random.default_rng()
        jitter = 0.0 if self.settings.get("device_mode") in ("Normal", "Single") else rng.uniform(0, 0.25)
        self._phase += jitter

        if sig == "crank_cam":
            n = 4000
            rate = 50_000.0
            t = np.arange(n) / rate
            pos = (t * 1200.0 + self._phase) % 60.0
            crank = np.where(pos >= 58.0, 0.3 * np.sin(2 * np.pi * pos), 6.0 * np.sin(2 * np.pi * pos))
            crank = crank + rng.normal(0, 0.15, n)
            cyc = (t * 10.0 + self._phase / 120.0) % 1.0
            cam_in = np.where(((cyc > 0.10) & (cyc < 0.28)) | ((cyc > 0.60) & (cyc < 0.78)), 5.0, 0.2)
            cam_ex = np.where(((cyc > 0.22) & (cyc < 0.40)) | ((cyc > 0.72) & (cyc < 0.90)), 5.0, 0.2)
            sync = np.where((cyc > 0.02) & (cyc < 0.05), 4.5, 0.0)
            z = np.zeros(n)
            return {"CH1": crank, "CH2": cam_in, "CH3": cam_ex, "CH4": sync}, rate

        if sig == "injector":
            # x10 voltage probe and 100 mV/A clamp, so BNC volts are tip/10 and amps/10.
            n = 4000
            rate = 200_000.0
            t = np.arange(n) / rate
            ph = ((t + self._phase * 0.002) % 0.016) / 0.016
            v_inj = np.full(n, 1.38)
            i_inj = np.zeros(n)
            on = (ph >= 0.15) & (ph < 0.38)
            v_inj[on] = 0.06
            rel = (ph[on] - 0.15) / 0.23
            i_inj[on] = 0.14 * (1.0 - np.exp(-rel * 4.5)) - 0.014 * np.exp(-((rel - 0.32) / 0.06) ** 2)
            kick = (ph >= 0.38) & (ph < 0.42)
            v_inj[kick] = 1.38 + 5.2 * np.exp(-((ph[kick] - 0.38) / 0.04) * 5.0)
            z = np.zeros(n)
            return {
                "CH1": v_inj + rng.normal(0, 0.015, n),
                "CH2": i_inj + rng.normal(0, 0.0015, n),
                "CH3": z,
                "CH4": z,
            }, rate

        if sig == "ignition":
            n = 4000
            rate = 500_000.0
            t = np.arange(n) / rate
            ph = ((t + self._phase * 0.001) % 0.006) / 0.006
            sec = np.zeros(n)
            pri = np.zeros(n)
            dwell = (ph >= 0.15) & (ph < 0.45)
            pri[dwell] = 0.85 * (1.0 - np.exp(-((ph[dwell] - 0.15) / 0.30) * 3.0))
            sec[dwell] = -0.12
            spark = (ph >= 0.45) & (ph < 0.465)
            sec[spark] = 1.45 * np.exp(-((ph[spark] - 0.45) / 0.005))
            burn = (ph >= 0.465) & (ph < 0.68)
            sec[burn] = 0.24 - 0.08 * ((ph[burn] - 0.465) / 0.215)
            ring = (ph >= 0.68) & (ph < 0.82)
            rrel = (ph[ring] - 0.68) / 0.14
            sec[ring] = 0.18 * np.exp(-rrel * 4.0) * np.cos(2 * np.pi * 6.0 * rrel)
            z = np.zeros(n)
            return {"CH1": sec + rng.normal(0, 0.012, n), "CH2": pri, "CH3": z, "CH4": z}, rate

        if sig == "can_bus":
            can_h, can_l, rate = render_can(0x123, (0x11, 0x22, 0x33), noise=0.03, rng=rng)
            z = np.zeros(len(can_h))
            return {"CH1": can_h, "CH2": can_l, "CH3": z, "CH4": z}, rate

        if sig == "lin_bus":
            lin, rate = render_lin(0x14, (0xA5, 0x5A), noise=0.04, rng=rng)
            z = np.zeros(len(lin))
            return {"CH1": lin, "CH2": z, "CH3": z, "CH4": z}, rate

        if sig == "uart":
            uart, rate = render_uart("OBD2", baud=9600, noise=0.02, rng=rng)
            z = np.zeros(len(uart))
            return {"CH1": uart, "CH2": z, "CH3": z, "CH4": z}, rate

        if sig == "rel_comp":
            # 1 mV/A clamp: the array is already BNC volts. UI scale 1000 turns it into amps.
            n = 4000
            rate = 10_000.0
            t = np.arange(n) / rate
            theta = 2 * np.pi * (t * 14.0 + self._phase * 0.1)
            lobe = np.floor(theta / np.pi).astype(int) % 4
            amp = np.where(lobe == 2, 21.0, 48.0)
            ch1_v = (165.0 + amp * np.abs(np.sin(theta))) * 0.001 + rng.normal(0, 0.003, n)
            sync = np.where((lobe == 0) & ((theta % np.pi) < 0.25), 4.5, 0.0)
            z = np.zeros(n)
            return {"CH1": ch1_v, "CH2": sync, "CH3": z, "CH4": z}, rate

        if sig == "alt_ripple":
            n = 4000
            rate = 100_000.0
            t = np.arange(n) / rate
            ph = (t * 1800.0 + self._phase) % 3.0
            rip = np.where(ph > 2.0, -0.85 * np.sin(np.pi * (ph - 2.0)), 0.25 * np.sin(2 * np.pi * ph))
            rip = rip + rng.normal(0, 0.02, n)
            z = np.zeros(n)
            return {"CH1": rip, "CH2": z, "CH3": z, "CH4": z}, rate

        if sig == "hvac":
            # CH1 is clamp volts (10 mV/A). CH2 is 24 VAC through a 10X probe (BNC = tip/10).
            n = 4000
            rate = 20_000.0
            t = np.arange(n) / rate
            inrush = 1.0 + 2.4 * np.exp(-t / 0.035)
            ch1_v = (14.5 * inrush * np.sin(2 * np.pi * 60.0 * t)) * 0.01 + rng.normal(0, 0.004, n)
            ch2_v = 3.4 * np.sin(2 * np.pi * 60.0 * t + 0.4)
            pwm = np.where(((t * 400.0) % 1.0) < 0.65, 4.8, 0.1)
            z = np.zeros(n)
            return {"CH1": ch1_v, "CH2": ch2_v, "CH3": pwm, "CH4": z}, rate

        n = 4000
        rate = 500_000.0
        t = np.arange(n) / rate
        # 2.2 Vpp square as seen through a 10X probe: 0.22 V at the BNC.
        sq = np.where(((t * 1000.0 + self._phase) % 1.0) < 0.5, 0.220, 0.002)
        sq = sq + rng.normal(0, 0.0015, n)
        z = np.zeros(n)
        return {"CH1": sq, "CH2": z, "CH3": z, "CH4": z}, rate

    def run(self):
        # A shutdown that arrives before this thread enters run() must stick.
        # Clearing _quit here used to drop that request and leave the thread alive.
        while not self._quit:
            if not self.running:
                self.msleep(15)
                continue
            self.status_changed.emit("Simulator Running")
            while self.running and not self._quit:
                traces, rate = self._generate_frame()
                self.frame_ready.emit(traces, rate)
                if self.settings.get("device_mode") == "Single":
                    self.running = False
                    self.status_changed.emit("Simulator Triggered (Single)")
                    break
                time.sleep(0.06)
            if not self.running and not self._quit:
                self.status_changed.emit("Stopped")

    def stop(self):
        """Pause frame generation. The thread stays up so Run can resume at once."""
        self.running = False

    def shutdown(self):
        self._quit = True
        self.running = False
