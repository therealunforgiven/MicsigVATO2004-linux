import glob
import os
import struct
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal
try:
    import serial
except ImportError:
    serial = None

VDIV_MAP = {"1V": 0, "2V": 1, "5V": 2}
COUP_MAP = {"DC": 0, "AC": 1, "GND": 2}
TB_RATE_MAP = {
    "10us": 50_000_000, "20us": 25_000_000, "50us": 10_000_000,
    "100us": 5_000_000, "200us": 5_000_000, "1ms": 2_000_000,
    "2ms": 1_000_000, "5ms": 500_000, "10ms": 250_000, "20ms": 100_000,
}

class STM32Worker(QThread):
    frame_ready = pyqtSignal(dict, float)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self, port=None, baud=921600):
        super().__init__()
        self.port, self.baud, self.running, self._dirty = port, baud, False, True
        self._quit = False
        self.settings = {
            "vdiv": ["5V", "5V", "5V", "5V"], "coupling": ["DC", "DC", "DC", "DC"],
            "enabled": [True, False, False, False], "device_mode": "Off", "timebase": "1ms",
        }

    def update_settings(self, s):
        self.settings.update(s); self._dirty = True

    def _find_port(self):
        if self.port: return self.port
        if os.name == "nt":
            if serial is None:
                return None
            try:
                from serial.tools import list_ports
            except ImportError:
                return None
            ports = list(list_ports.comports())
            preferred = []
            others = []
            for info in ports:
                text = " ".join(
                    str(part) for part in (info.device, info.description, info.hwid) if part
                ).lower()
                if "acm" in text or "usb" in text or "cdc" in text or "stm" in text:
                    preferred.append(info.device)
                else:
                    others.append(info.device)
            ordered = preferred or others
            return ordered[0] if ordered else None
        cands = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
        return cands[0] if cands else None

    def _pack_cmd(self, code):
        en = self.settings.get("enabled", [True, False, False, False])
        mask = sum((1 << i) for i, f in enumerate(en) if f) or 0x01
        vdivs = [VDIV_MAP.get(v, VDIV_MAP["5V"]) for v in self.settings.get("vdiv", ["5V"] * 4)]
        coups = [COUP_MAP.get(c, 0) for c in self.settings.get("coupling", ["DC"] * 4)]
        rate = TB_RATE_MAP.get(self.settings.get("timebase", "1ms"), 2_000_000)
        return struct.pack("<BBBB4B4BI", 0xAA, 0x55, code, mask, *vdivs, *coups, rate)

    def _read_exact(self, ser, n):
        buf = bytearray()
        while len(buf) < n and self.running:
            chunk = ser.read(n - len(buf))
            if not chunk: return None
            buf.extend(chunk)
        return bytes(buf) if len(buf) == n else None

    def run(self):
        self._quit = False
        while not self._quit:
            if not self.running:
                self.msleep(15)
                continue
            self._run_connected()

    def _run_connected(self):
        port = self._find_port()
        while self.running and (serial is None or not port):
            waiting = (
                "STM32: Waiting for a USB CDC COM port (install pyserial)"
                if os.name == "nt"
                else "STM32: Waiting for /dev/ttyACM* (install python3-serial)"
            )
            self.status_changed.emit(waiting)
            self.msleep(400); port = self._find_port()
        if not self.running:
            self.status_changed.emit("Stopped"); return
        try:
            with serial.Serial(port, self.baud, timeout=0.5) as ser:
                self.status_changed.emit(f"STM32 Connected ({port})")
                while self.running:
                    if self._dirty:
                        ser.write(self._pack_cmd(0x03 if self.settings.get("device_mode") == "Single" else 0x01))
                        self._dirty = False
                    sync = bytearray()
                    while self.running and len(sync) < 4:
                        b = ser.read(1)
                        if not b: break
                        sync.extend(b)
                        if sync != b"SCOP"[:len(sync)]: sync = bytearray(b if b == b"S" else b"")
                    if len(sync) < 4: continue
                    hdr = self._read_exact(ser, 28)
                    if not hdr: continue
                    ch_mask, adc_bits, flags, rate, n_samp, uv0, uv1, uv2, uv3 = struct.unpack("<BBHII4I", hdr)
                    chs = [i for i in range(4) if (ch_mask >> i) & 1]
                    if not chs or n_samp == 0 or n_samp > 250000: continue
                    payload = self._read_exact(ser, n_samp * len(chs) * 2 + 2)
                    if not payload: continue
                    raw = np.frombuffer(payload[:-2], dtype="<u2").reshape(n_samp, len(chs))
                    mid, uvs = float(1 << (adc_bits - 1)), [uv0, uv1, uv2, uv3]
                    # Volts at the BNC. The UI multiplies by the probe factor.
                    traces = {
                        f"CH{c+1}": (
                            (raw[:, i].astype(np.float64) - mid)
                            * ((uvs[c] * 1e-6) if uvs[c] > 0 else (10.0 / mid))
                        ).astype(np.float32)
                        for i, c in enumerate(chs)
                    }
                    self.frame_ready.emit(traces, float(rate))
                    if self.settings.get("device_mode") == "Single":
                        self.running = False; self.status_changed.emit("STM32 Triggered (Single)"); break
                ser.write(self._pack_cmd(0x02))
        except Exception as exc:
            self.error_occurred.emit(f"STM32 USB Error: {exc}")
        self.status_changed.emit("Stopped")

    def stop(self):
        self.running = False

    def shutdown(self):
        self._quit = True
        self.running = False
