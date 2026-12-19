"""Hantek 1008C device session: init, delta config, capture, keep-alive."""

from __future__ import annotations

import time

from hantek1008c.calibration import HantekCalibration
from hantek1008c.decode import CorruptCapture, decode_banks, unpack_u16_words
from hantek1008c.protocol import (
    AUTO_FORCE_S,
    GAIN_SETTLE_S,
    INIT_SEQUENCE,
    KEEPALIVE_S,
    PACKET,
    RANGE_WIDE,
    a2_payload,
    ab_payload,
    ac_payload,
    c1_payload,
    channel_enable_payloads,
    choose_a3_for_timebase,
    default_ac_payload,
    packets_for_size,
    parse_a5_status,
    parse_c6_length,
    physical_width,
    range_for_vdiv,
    samples_per_channel,
    volts_to_trigger_code,
)
from hantek1008c.usb_link import PyUsbLink, UsbUnavailable


class Hantek1008CDevice:
    def __init__(self, link=None, calibration=None, clock=None, sleeper=None):
        self.link = link
        self.calibration = calibration
        self.clock = clock or time.monotonic
        self.sleeper = sleeper or time.sleep
        self.opened = False
        self.initialized = False
        self.last_keepalive = 0.0
        self._applied = {}
        self._ranges = [RANGE_WIDE] * 8
        self._enabled = [True] * 8
        self.serial = "default"

    def open(self):
        if self.link is None:
            self.link = PyUsbLink()
        self.link.open()
        self.opened = True
        self.serial = self.link.serial() if hasattr(self.link, "serial") else "default"
        if self.calibration is None:
            self.calibration = HantekCalibration(serial=self.serial)
        else:
            self.calibration.serial = self.serial
            self.calibration.load()
        return self

    def close(self):
        if self.link is not None:
            try:
                self.link.close()
            except Exception:
                pass
        self.opened = False
        self.initialized = False
        self._applied = {}

    def _xfer(self, payload, read_size=PACKET):
        self.link.write(payload)
        reply = self.link.read(read_size)
        self.last_keepalive = self.clock()
        return reply

    def keepalive(self, force=False):
        now = self.clock()
        if not force and (now - self.last_keepalive) < KEEPALIVE_S:
            return False
        self._xfer(bytes([0xF3]))
        return True

    def initialize(self):
        for payload in INIT_SEQUENCE:
            self._xfer(payload)
            if payload[:1] == bytes([0xB0]):
                self.sleeper(0.05)
        self.initialized = True
        self._applied = {
            "enable": bytes.fromhex("A0 08 AA 01 01 01 01 01 01 01 01"),
            "a3": bytes.fromhex("A3 11"),
            "c1": bytes.fromhex("C1 00 00"),
            "ab": None,
            "ac": default_ac_payload(),
            "a2": None,
        }
        self.last_keepalive = self.clock()

    def apply_settings(self, settings):
        settings = settings or {}
        enabled = list(settings.get("enabled") or [True] * 8)
        while len(enabled) < 8:
            enabled.append(False)
        a0, aa, flags, count = channel_enable_payloads(enabled)
        enable_sig = a0 + aa
        if self._applied.get("enable") != enable_sig:
            self._xfer(a0)
            self._xfer(aa)
            self._applied["enable"] = enable_sig
        self._enabled = flags

        vdivs = list(settings.get("vdiv") or ["5V"] * 8)
        ranges = [range_for_vdiv(vdivs[i] if i < len(vdivs) else "5V") for i in range(8)]
        a2, ranges = a2_payload(ranges)
        if self._applied.get("a2") != a2:
            self._xfer(a2)
            self.sleeper(GAIN_SETTLE_S)
            self._applied["a2"] = a2
        self._ranges = ranges

        width = physical_width(count)
        a3_id, _ns, rate = choose_a3_for_timebase(settings.get("timebase", "1ms"), width)
        a3 = bytes([0xA3, a3_id])
        if self._applied.get("a3") != a3:
            self._xfer(a3)
            self._applied["a3"] = a3

        c1, src_index, _slope = c1_payload(settings.get("triggersource", "CH1"), settings.get("triggerslope", "r"))
        if self._applied.get("c1") != c1:
            self._xfer(c1)
            self._applied["c1"] = c1

        zero, gain = (2048.0, 1.0)
        if self.calibration is not None:
            zero, gain = self.calibration.lookup(src_index, ranges[src_index])
        code = volts_to_trigger_code(settings.get("triggerlevel", 0.0), ranges[src_index], zero=zero, gain=gain)
        ab = ab_payload(code)
        if self._applied.get("ab") != ab:
            self._xfer(ab)
            self._applied["ab"] = ab

        ac = ac_payload(samples_per_channel(count), rate)
        if count == 8 and abs(rate - 300_000.0) < 1.0:
            ac = default_ac_payload()
        ac_cmd = bytes([0xAC]) + ac
        if self._applied.get("ac") != ac:
            self._xfer(ac_cmd)
            self._applied["ac"] = ac
        return rate, flags, ranges

    def _read_bank(self, bank):
        reply = self._xfer(bytes([0xC6, bank]))
        size = parse_c6_length(reply)
        chunks = bytearray()
        for _ in range(packets_for_size(size)):
            chunks.extend(self._xfer(bytes([0xA6, bank]), read_size=PACKET)[:PACKET])
        return bytes(chunks[:size])

    def capture_frame(self, settings, force_after_s=AUTO_FORCE_S):
        settings = settings or {}
        rate, flags, ranges = self.apply_settings(settings)
        self.keepalive()
        self._xfer(bytes([0xA4, 0x01]))
        self._xfer(bytes([0xC0]))
        mode = str(settings.get("device_mode") or "Auto")
        started = self.clock()
        forced = False
        ready = False
        for _ in range(80):
            status = parse_a5_status(self._xfer(bytes([0xA5, 0x5A])))
            if status == 2:
                ready = True
                break
            if (not forced) and mode in ("Off", "Auto", "No Trigger (Free-Run)") and (self.clock() - started) >= force_after_s:
                self._xfer(bytes([0xC2]))
                forced = True
            self.sleeper(0.005)
        if not ready:
            return None
        bank_a = self._read_bank(0x02)
        bank_b = self._read_bank(0x03)
        try:
            traces, _width = decode_banks(
                bank_a, bank_b, flags, ranges,
                calibration=self.calibration,
                sample_rate=rate,
                trigger_source=settings.get("triggersource", "CH1"),
                trigger_slope=settings.get("triggerslope", "r"),
                trigger_level=float(settings.get("triggerlevel", 0.0)),
                deskew=bool(settings.get("deskew", True)),
                align=True,
            )
        except CorruptCapture:
            return None
        return traces, rate

    def capture_raw_counts(self, settings):
        """Grounded capture used by Zero Calibrate. Returns ADC counts, not volts."""
        result = self.capture_frame(settings)
        if result is None:
            return None
        # Re-read is unnecessary: convert the last banks by capturing again without volt scale.
        rate, flags, ranges = self.apply_settings(settings)
        self._xfer(bytes([0xA4, 0x01]))
        self._xfer(bytes([0xC0]))
        self._xfer(bytes([0xC2]))
        for _ in range(40):
            if parse_a5_status(self._xfer(bytes([0xA5, 0x5A]))) == 2:
                break
            self.sleeper(0.005)
        bank_a = self._read_bank(0x02)
        bank_b = self._read_bank(0x03)
        words = unpack_u16_words(bank_a + bank_b)
        from hantek1008c.decode import deinterleave, reject_if_glitch
        reject_if_glitch(words)
        counts, _width, _flags = deinterleave(words, flags)
        return counts, ranges, rate


def open_device(link=None, calibration=None):
    device = Hantek1008CDevice(link=link, calibration=calibration)
    device.open()
    device.initialize()
    return device
