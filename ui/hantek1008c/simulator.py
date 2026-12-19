"""Synthetic 8-channel automotive waveforms for the Hantek 1008C simulator."""

from __future__ import annotations

import time

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

SIM_RATE = 300_000.0
SIM_SAMPLES = 500  # 4000 total samples / 8 channels


def generate_automotive_frame(phase=0.0, noise=0.01, rng=None):
    """Return BNC volts for CH1–CH8 at the 8-channel family rate."""
    rng = rng or np.random.default_rng()
    n = SIM_SAMPLES
    rate = SIM_RATE
    t = np.arange(n, dtype=np.float64) / rate
    # ~800 rpm crank: 36-1 wheel.
    rev_hz = 800.0 / 60.0
    tooth = 36.0
    angle = (t * rev_hz * tooth + phase) % tooth
    crank = np.where((angle >= 34.0) & (angle < 36.0), 0.25, 0.35 + 4.6 * (np.sin(2 * np.pi * angle) ** 2))
    # Cam: one pulse per two crank revolutions.
    # The 8-channel record is only ~1.7 ms, so park a cam pulse inside that window.
    cam_phase = (t * 400.0 + phase * 0.01) % 1.0
    cam = np.where((cam_phase > 0.12) & (cam_phase < 0.28), 5.0, 0.15)
    injectors = []
    for cyl in range(4):
        start = 0.08 + cyl * 0.22
        local = (t * rev_hz + phase / tooth) % 1.0
        on = (local >= start) & (local < start + 0.08)
        wave = np.full(n, 13.8)
        wave[on] = 0.4
        # Injector current-style flyback spike at turn-off.
        spike = (local >= start + 0.08) & (local < start + 0.095)
        wave[spike] = 13.8 + 18.0 * np.exp(-((local[spike] - (start + 0.08)) / 0.004))
        injectors.append(wave)
    ign_phase = (t * 500.0 + phase * 0.02) % 1.0
    dwell = (ign_phase > 0.10) & (ign_phase < 0.42)
    ignition = np.where(dwell, 1.1 * (1.0 - np.exp(-((ign_phase - 0.10) / 0.08))), 0.05)
    spark = (ign_phase >= 0.42) & (ign_phase < 0.45)
    ignition = ignition.copy()
    ignition[spark] = 8.5
    # CH8: slow O2 switching plus TPS and a little battery ripple.
    o2 = 0.15 + 0.70 * (0.5 + 0.5 * np.sin(2 * np.pi * 1.2 * t + phase * 0.01))
    ripple = 0.04 * np.sin(2 * np.pi * 120.0 * t)
    tps = 0.45 + 0.05 * np.sin(2 * np.pi * 0.4 * t)
    ch8 = o2 + ripple + 0.02 * tps
    traces = {
        "CH1": crank,
        "CH2": cam,
        "CH3": injectors[0],
        "CH4": injectors[1],
        "CH5": injectors[2],
        "CH6": injectors[3],
        "CH7": ignition,
        "CH8": ch8,
    }
    if noise:
        for name, series in traces.items():
            traces[name] = series + rng.normal(0.0, noise, n)
    return traces, rate


class HantekSimWorker(QThread):
    frame_ready = pyqtSignal(dict, float)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.running = False
        self.paused = False
        self._shutdown = False
        self.settings = {
            "enabled": [True] * 8,
            "device_mode": "Auto",
            "triggersource": "CH1",
            "triggerslope": "r",
            "triggerlevel": 1.0,
        }
        self._phase = 0.0

    def update_settings(self, settings):
        self.settings.update(settings or {})

    def run(self):
        self._shutdown = False
        if not self.running and not self.paused:
            self.status_changed.emit("Stopped")
            return
        self.status_changed.emit("Hantek 1008C Simulator Running")
        while not self._shutdown:
            if self.paused or not self.running:
                time.sleep(0.05)
                continue
            traces, rate = generate_automotive_frame(self._phase)
            enabled = list(self.settings.get("enabled") or [True] * 8)
            published = {
                name: series
                for idx, (name, series) in enumerate(traces.items())
                if idx < len(enabled) and enabled[idx]
            }
            if not published:
                published = {"CH1": traces["CH1"]}
            self.frame_ready.emit(published, rate)
            self._phase += 0.35
            if self.settings.get("device_mode") == "Single":
                self.paused = True
                self.running = False
                self.status_changed.emit("Triggered (Single)")
                continue
            time.sleep(0.05)
        self.status_changed.emit("Stopped")

    def pause(self):
        self.paused = True
        self.running = False

    def resume(self):
        self.paused = False
        self.running = True

    def stop(self):
        self.pause()

    def shutdown(self):
        self._shutdown = True
        self.running = False
        self.paused = False
