from serial_decoders import build_lin_frame_bits
from can_decoder import build_can_frame_bits
import time
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

class SimulatorWorker(QThread):
    frame_ready = pyqtSignal(dict, float)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.running = False
        self.settings = {
            "sim_signal": "cal", "device_mode": "Auto",
            "triggersource": "CH1", "triggerslope": "r",
            "triggerlevel": 1.0, "buffersize": "100000",
        }
        self._phase = 0.0

    def update_settings(self, new_settings):
        self.settings.update(new_settings)

    def _generate_frame(self):
        sig = self.settings.get("sim_signal", "cal")
        n = 4000
        rng = np.random.default_rng()
        jitter = 0.0 if self.settings.get("device_mode") in ("Normal", "Single") else rng.uniform(0, 0.25)
        self._phase += jitter
        z = np.zeros(n)

        if sig == "crank_cam":
            rate = 50_000.0
            t = np.arange(n) / rate
            pos = (t * 1200.0 + self._phase) % 60.0
            crank = np.where(pos >= 58.0, 0.3 * np.sin(2 * np.pi * pos), 6.0 * np.sin(2 * np.pi * pos)) + rng.normal(0, 0.15, n)
            cyc = (t * 10.0 + self._phase / 120.0) % 1.0
            cam_in = np.where(((cyc > 0.10) & (cyc < 0.28)) | ((cyc > 0.60) & (cyc < 0.78)), 5.0, 0.2)
            cam_ex = np.where(((cyc > 0.22) & (cyc < 0.40)) | ((cyc > 0.72) & (cyc < 0.90)), 5.0, 0.2)
            sync = np.where((cyc > 0.02) & (cyc < 0.05), 4.5, 0.0)
            return {"CH1": crank, "CH2": cam_in, "CH3": cam_ex, "CH4": sync}, rate

        elif sig == "injector":
            rate = 200_000.0
            t = np.arange(n) / rate
            ph = ((t + self._phase * 0.002) % 0.016) / 0.016
            v_inj, i_inj = np.full(n, 13.8), np.zeros(n)
            on = (ph >= 0.15) & (ph < 0.38)
            v_inj[on] = 0.6
            rel = (ph[on] - 0.15) / 0.23
            i_inj[on] = 1.4 * (1.0 - np.exp(-rel * 4.5)) - 0.14 * np.exp(-((rel - 0.32) / 0.06) ** 2)
            kick = (ph >= 0.38) & (ph < 0.42)
            v_inj[kick] = 13.8 + 52.0 * np.exp(-((ph[kick] - 0.38) / 0.04) * 5.0)
            return {"CH1": v_inj + rng.normal(0, 0.15, n), "CH2": i_inj + rng.normal(0, 0.015, n), "CH3": z, "CH4": z}, rate

        elif sig == "ignition":
            rate = 500_000.0
            t = np.arange(n) / rate
            ph = ((t + self._phase * 0.001) % 0.006) / 0.006
            sec, pri = np.zeros(n), np.zeros(n)
            dwell = (ph >= 0.15) & (ph < 0.45)
            pri[dwell] = 8.5 * (1.0 - np.exp(-((ph[dwell] - 0.15) / 0.30) * 3.0))
            sec[dwell] = -1.2
            spark = (ph >= 0.45) & (ph < 0.465)
            sec[spark] = 14.5 * np.exp(-((ph[spark] - 0.45) / 0.005))
            burn = (ph >= 0.465) & (ph < 0.68)
            sec[burn] = 2.4 - 0.8 * ((ph[burn] - 0.465) / 0.215)
            ring = (ph >= 0.68) & (ph < 0.82)
            rrel = (ph[ring] - 0.68) / 0.14
            sec[ring] = 1.8 * np.exp(-rrel * 4.0) * np.cos(2 * np.pi * 6.0 * rrel)
            return {"CH1": sec + rng.normal(0, 0.12, n), "CH2": pri, "CH3": z, "CH4": z}, rate

        elif sig == "can_bus":
            rate = 10_000_000.0
            t = np.arange(n) / rate
            bidx = np.floor(t * 500_000.0).astype(int)
            bits = ((bidx * 1103515245 + 12345) >> 16) & 1
            dom = ((bidx % 80) >= 10) & ((bidx % 80) < 64) & (bits == 0)
            can_h = np.where(dom, 3.55, 2.50) + rng.normal(0, 0.04, n)
            can_l = np.where(dom, 1.45, 2.50) + rng.normal(0, 0.04, n)
            return {"CH1": can_h, "CH2": can_l, "CH3": z, "CH4": z}, rate

        elif sig == "rel_comp":
            rate = 10_000.0
            t = np.arange(n) / rate
            theta = 2 * np.pi * (t * 14.0 + self._phase * 0.1)
            lobe = np.floor(theta / np.pi).astype(int) % 4
            amp = np.where(lobe == 2, 21.0, 48.0)
            ch1_v = (165.0 + amp * np.abs(np.sin(theta))) * 0.001 + rng.normal(0, 0.003, n)
            sync = np.where((lobe == 0) & ((theta % np.pi) < 0.25), 4.5, 0.0)
            return {"CH1": ch1_v, "CH2": sync, "CH3": z, "CH4": z}, rate

        elif sig == "alt_ripple":
            rate = 100_000.0
            t = np.arange(n) / rate
            ph = (t * 1800.0 + self._phase) % 3.0
            rip = np.where(ph > 2.0, -0.85 * np.sin(np.pi * (ph - 2.0)), 0.25 * np.sin(2 * np.pi * ph)) + rng.normal(0, 0.02, n)
            return {"CH1": rip, "CH2": z, "CH3": z, "CH4": z}, rate

        elif sig == "hvac":
            rate = 20_000.0
            t = np.arange(n) / rate
            inrush = 1.0 + 2.4 * np.exp(-t / 0.035)
            ch1_v = (14.5 * inrush * np.sin(2 * np.pi * 60.0 * t)) * 0.01 + rng.normal(0, 0.004, n)
            ch2_v = 3.4 * np.sin(2 * np.pi * 60.0 * t + 0.4)
            pwm = np.where(((t * 400.0) % 1.0) < 0.65, 4.8, 0.1)
            return {"CH1": ch1_v, "CH2": ch2_v, "CH3": pwm, "CH4": z}, rate

        else:
            rate = 500_000.0
            t = np.arange(n) / rate
            sq = np.where(((t * 1000.0 + self._phase) % 1.0) < 0.5, 2.20, 0.02) + rng.normal(0, 0.015, n)
            return {"CH1": sq, "CH2": z, "CH3": z, "CH4": z}, rate

    def run(self):
        self.running = True
        self.status_changed.emit("Simulator Running")
        while self.running:
            traces, rate = self._generate_frame()
            self.frame_ready.emit(traces, rate)
            if self.settings.get("device_mode") == "Single":
                self.running = False
                self.status_changed.emit("Simulator Triggered (Single)")
                break
            time.sleep(0.06)
        if not self.running:
            self.status_changed.emit("Stopped")

    def stop(self):
        self.running = False
