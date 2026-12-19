"""Qt worker for a live Hantek 1008C. Warm Stop keeps USB and F3 running."""

from __future__ import annotations

import threading
import time

from PyQt6.QtCore import QThread, pyqtSignal

from hantek1008c.device import Hantek1008CDevice
from hantek1008c.usb_link import UsbUnavailable


class Hantek1008CWorker(QThread):
    frame_ready = pyqtSignal(dict, float)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self, link=None, calibration=None):
        super().__init__()
        self.running = False
        self.paused = False
        self._shutdown = False
        self._link = link
        self._calibration = calibration
        self._settings_lock = threading.Lock()
        self.settings = {
            "vdiv": ["5V"] * 8,
            "coupling": ["DC"] * 8,
            "enabled": [True] * 8,
            "triggersource": "CH1",
            "triggerslope": "r",
            "triggerlevel": 1.0,
            "device_mode": "Auto",
            "timebase": "1ms",
            "deskew": True,
        }
        self.device = None
        self._calibrate_request = False

    def update_settings(self, settings):
        with self._settings_lock:
            self.settings.update(settings or {})

    def _settings_view(self):
        with self._settings_lock:
            view = dict(self.settings)
            for key in ("vdiv", "coupling", "enabled"):
                if key in view and isinstance(view[key], (list, tuple)):
                    view[key] = list(view[key])
            return view

    def request_zero_calibrate(self):
        self._calibrate_request = True

    def run(self):
        self._shutdown = False
        if not self.running and not self.paused:
            self.status_changed.emit("Stopped")
            return
        try:
            self.device = Hantek1008CDevice(link=self._link, calibration=self._calibration)
            self.device.open()
            self.device.initialize()
            self.status_changed.emit("Hantek 1008C Running")
        except UsbUnavailable as exc:
            self.error_occurred.emit(str(exc))
            self.status_changed.emit("Hantek 1008C not found")
            self.running = False
            return
        except Exception as exc:
            self.error_occurred.emit(str(exc))
            self.status_changed.emit("Hantek USB error")
            self.running = False
            return

        try:
            while not self._shutdown:
                if self.device is not None:
                    self.device.keepalive()
                if self._calibrate_request and self.device is not None:
                    self._run_zero_calibrate()
                    self._calibrate_request = False
                if self.paused or not self.running:
                    self.msleep(50)
                    continue
                settings = self._settings_view()
                try:
                    captured = self.device.capture_frame(settings)
                except Exception as exc:
                    self.error_occurred.emit(str(exc))
                    self.msleep(200)
                    continue
                if captured is None:
                    self.status_changed.emit("Armed (Waiting for trigger...)")
                    continue
                traces, rate = captured
                if not self.paused and self.running:
                    self.frame_ready.emit(traces, float(rate))
                    self.status_changed.emit("Hantek 1008C Running")
                if settings.get("device_mode") == "Single":
                    self.paused = True
                    self.running = False
                    self.status_changed.emit("Triggered (Single)")
        finally:
            if self.device is not None:
                self.device.close()
                self.device = None
            self.status_changed.emit("Stopped")

    def _run_zero_calibrate(self):
        try:
            raw = self.device.capture_raw_counts(self._settings_view())
        except Exception as exc:
            self.error_occurred.emit(f"Zero calibrate failed: {exc}")
            return
        if not raw:
            self.status_changed.emit("Zero calibrate: no capture")
            return
        counts, ranges, _rate = raw
        stored = self.device.calibration.zero_from_counts(counts, ranges)
        self.status_changed.emit(
            "Zero calibrate stored for " + ", ".join(f"{k}={v:.1f}" for k, v in stored.items())
        )

    def pause(self):
        """Warm Stop: keep USB open and the F3 keep-alive running."""
        self.paused = True
        self.running = False

    def resume(self):
        self.paused = False
        self.running = True

    def stop(self):
        """Default Stop from the toolbar is a warm pause while the thread lives."""
        self.pause()

    def shutdown(self):
        self._shutdown = True
        self.running = False
        self.paused = False
        if self.device is not None:
            try:
                self.device.close()
            except Exception:
                pass
