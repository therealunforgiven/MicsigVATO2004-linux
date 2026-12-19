# SPDX-License-Identifier: GPL-3.0-or-later
"""Read-only parser for the VTO2004 factory/user calibration EEPROM.

The block is 4096 bytes at vendor-request address 0x1000 (factory) or
0x2000 (user). Control transfers that read it are IN, request 0xB5,
wIndex 0x56B0. This module never builds a write.

Layout, confirmed against a 0x0105 dump whose CH1 1 V / 2 V / 5 V
centre-screen offset DACs are 0x7b34 / 0x769a / 0x68a1:

  0x000  uint16  CRC-16/MODBUS of bytes [2, 4096)
  0x002  uint16  length 0x1000
  0x004  uint16  reserved
  0x006  uint8   channel count (4)
  0x007  uint8   tag 0x55
  0x008  uint16  aux
  0x00A  float32 coef[4][14]
  0x0EA  float32 gain[4][14]   R12 gain factor
  0x21A  float32 zero[20][14]  rows 0..3 are CH1..CH4

Scale order is 0.5 mV, 1 mV, 2 mV, 5 mV, 10 mV, 20 mV, 50 mV, 100 mV,
200 mV, 500 mV, 1 V, 2 V, 5 V, 10 V. The centre-screen R164 code is
round(zero + coef * 250).
"""

import struct

CAL_BYTES = 4096
CHANNELS = 4
RANGES = 14
YPOS_CENTER = 250
COEF_OFF = 0x0A
GAIN_OFF = 0x0EA
ZERO_OFF = 0x21A
RANGE_NAMES = (
    "0.5 mV", "1 mV", "2 mV", "5 mV", "10 mV", "20 mV", "50 mV",
    "100 mV", "200 mV", "500 mV", "1 V", "2 V", "5 V", "10 V",
)


def crc16_modbus(buf):
    crc = 0xFFFF
    for byte in buf:
        crc ^= byte
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xA001
            else:
                crc >>= 1
            crc &= 0xFFFF
    return crc


def _f32(buf, off):
    return struct.unpack_from("<f", buf, off)[0]


def r164_code(zero, coef, position=YPOS_CENTER):
    return int(round(zero + coef * position)) & 0xFFFF


# Historical init-replay words. Live writes pack n = round(gain * 256)
# and m = round(-250 * 256 / gain) instead of scaling these constants.
R12_CAPTURED = {
    "1 V": 0x091791CC,
    "2 V": 0x090B913B,
    "5 V": 0x09079125,
}


def ch1_r12_word(range_name, gain=None):
    """Live CH1 R12 word from EEPROM gain, or the captured centre word.

    n = round(gain * 256) sits in bits 18-28. m = round(-250 * 256 / gain)
    sits in bits 0-17. When gain is omitted, the three init-replay words
    for 1 V, 2 V and 5 V are returned.
    """
    if gain is None:
        return R12_CAPTURED.get(range_name)
    gain = float(gain)
    if gain < 0.5 or gain > 8.0:
        return None
    n = int(round(gain * 256.0))
    m = int(round(-250.0 * 256.0 / gain))
    return ((n & 0x7FF) << 18) | (m & 0x3FFFF)


def _coef_near(a, b):
    return abs(a - b) < 0.02


def _zero_near(a, b):
    return abs(a - b) < 1.0


def merge_cal(factory, user):
    """Prefer per-range user coefs. A repeated filler coef keeps factory.

    factory and user are parse_cal() results, or None. Returns a new dict
    or None when both are missing. The active source is "factory" when no
    user cell actually changes a value.
    """
    if not factory and not user:
        return None
    if factory and not user:
        return factory
    if user and not factory:
        return user
    counts = {}
    for rows in user["channels"]:
        for row in rows:
            key = round(row["coef"], 2)
            counts[key] = counts.get(key, 0) + 1
    mode = max(counts, key=counts.get)
    mode_n = counts[mode]
    channels = []
    changed = False
    for ch in range(CHANNELS):
        rows = []
        for rng in range(RANGES):
            u = user["channels"][ch][rng]
            f = factory["channels"][ch][rng]
            filler = mode_n >= 8 and _coef_near(u["coef"], mode)
            if filler and (not _coef_near(f["coef"], mode) or
                           not _zero_near(f["zero"], u["zero"])):
                rows.append(dict(f))
                continue
            if (not _coef_near(u["coef"], f["coef"]) or
                    not _zero_near(u["zero"], f["zero"]) or
                    abs(u["gain"] - f["gain"]) >= 0.001):
                changed = True
            rows.append(dict(u))
        channels.append(rows)
    out = dict(factory)
    out["channels"] = channels
    out["source"] = "user" if changed else factory.get("source", "factory")
    return out


def parse_cal(buf):
    """Return a dict, or None when the block is absent or not this layout."""
    if buf is None or len(buf) < CAL_BYTES:
        return None
    blob = bytes(buf[:CAL_BYTES])
    crc = struct.unpack_from("<H", blob, 0)[0]
    if crc16_modbus(blob[2:]) != crc:
        return None
    length, reserved = struct.unpack_from("<HH", blob, 2)
    if length != CAL_BYTES or blob[6] != CHANNELS or blob[7] != 0x55:
        return None
    channels = []
    for ch in range(CHANNELS):
        rows = []
        for rng in range(RANGES):
            idx = ch * RANGES + rng
            zero = _f32(blob, ZERO_OFF + idx * 4)
            coef = _f32(blob, COEF_OFF + idx * 4)
            gain = _f32(blob, GAIN_OFF + idx * 4)
            if not (20000.0 <= zero <= 45000.0 and 0.5 <= gain <= 8.0 and
                    abs(coef) <= 500.0):
                return None
            rows.append({
                "range": RANGE_NAMES[rng],
                "zero": zero,
                "coef": coef,
                "gain": gain,
                "r164": r164_code(zero, coef),
            })
        channels.append(rows)
    return {
        "length": length,
        "reserved": reserved,
        "aux": struct.unpack_from("<H", blob, 8)[0],
        "channels": channels,
    }


def load_hexdump(text):
    """Accept 'offset: hh hh ...' lines, as printed by a control-IN dump."""
    out = bytearray(CAL_BYTES)
    for line in text.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        off_s, rest = line.split(":", 1)
        off = int(off_s, 16)
        raw = bytes(int(part, 16) for part in rest.split())
        out[off:off + len(raw)] = raw
    return bytes(out)
