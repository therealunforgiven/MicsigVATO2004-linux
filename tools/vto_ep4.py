# SPDX-License-Identifier: GPL-3.0-or-later
"""EP4 AGPF status and MCU battery decoder for the Micsig VTO/VATO.

Capture files are records of ``<IQ`` (transfer length, timestamp) followed by
one 256-byte status packet. Live USB reads are the 256-byte packets alone.
"""

from __future__ import annotations

import struct

EP4_BYTES = 256
BATTERY_NONE = 110
CMD_MCU = 0x03033307
CHARGE_POLL = bytes((0xAA, 0x03, 0x01, 0x1D, 0xCB))
BATTERY_POLL = bytes((0xAA, 0x04, 0x51, 0xAA, 0x2C, 0xD5))
POWEROFF_CMD = bytes((0xAA, 0x03, 0x01, 0x1B))
_REC_HDR = struct.Struct("<IQ")


def mcu_sum8(pkt):
    return sum(pkt) & 0xFF


def mcu_checksum_ok(pkt):
    if len(pkt) < 4 or pkt[0] != 0xAA:
        return False
    flen = pkt[1]
    total = 2 + flen
    if flen < 2 or total > len(pkt):
        return False
    return mcu_sum8(pkt[: total - 1]) == pkt[total - 1]


def mcu_is_poweroff(pkt):
    return len(pkt) >= 4 and bytes(pkt[:4]) == POWEROFF_CMD


def battery_charging(charge):
    return int(charge) != 0 and int(charge) != 3


def battery_level_from_pair(a, b):
    a = int(a) & 0xFF
    b = int(b) & 0xFF
    if a == 0xFF and b == 0xFF:
        return BATTERY_NONE
    level = a if a > b else b
    if level > 109:
        return BATTERY_NONE
    return level


def empty_battery():
    return {
        "have_level": False,
        "have_charge": False,
        "level": BATTERY_NONE,
        "charge": 0,
        "charging": False,
        "present": False,
    }


def _refresh(state):
    state["charging"] = bool(state["have_charge"] and battery_charging(state["charge"]))
    state["present"] = bool(state["have_level"] and 0 <= int(state["level"]) <= 100)
    return state


def apply_mcu_payload(payload, state=None):
    """Walk AA MCU frames. Bad checksums are skipped. Returns updated flag."""
    state = empty_battery() if state is None else state
    updated = False
    i = 0
    n = len(payload)
    while i + 2 <= n:
        if payload[i] != 0xAA:
            i += 1
            continue
        flen = payload[i + 1]
        total = 2 + flen
        if flen < 2 or i + total > n:
            break
        frame = payload[i : i + total]
        if mcu_checksum_ok(frame):
            cmd = frame[2]
            if cmd == 0x02 and flen == 3:
                state["charge"] = frame[3]
                state["have_charge"] = True
                _refresh(state)
                updated = True
            elif cmd == 0x52 and flen == 4:
                state["level"] = battery_level_from_pair(frame[3], frame[4])
                state["have_level"] = True
                _refresh(state)
                updated = True
        i += total
    return updated, state


def ep4_payload(packet):
    """Return MCU bytes from one AGPF packet, or b''."""
    if len(packet) < EP4_BYTES or packet[:4] != b"AGPF":
        return b""
    klen = struct.unpack_from("<I", packet, 64)[0]
    off = 68
    if klen == 0:
        klen = struct.unpack_from("<I", packet, 128)[0]
        off = 132
    if klen == 0 or klen > EP4_BYTES - off:
        return b""
    return bytes(packet[off : off + klen])


def apply_ep4_packet(packet, state=None):
    state = empty_battery() if state is None else state
    payload = ep4_payload(packet)
    if not payload:
        return False, state
    return apply_mcu_payload(payload, state)


def iter_capture_packets(blob):
    """Yield 256-byte AGPF packets from a saved capture or a raw packet."""
    if len(blob) == EP4_BYTES and blob[:4] == b"AGPF":
        yield blob
        return
    off = 0
    while off + _REC_HDR.size + EP4_BYTES <= len(blob):
        nbytes, _ts = _REC_HDR.unpack_from(blob, off)
        pkt = blob[off + _REC_HDR.size : off + _REC_HDR.size + EP4_BYTES]
        off += _REC_HDR.size + EP4_BYTES
        if nbytes and len(pkt) == EP4_BYTES:
            yield pkt


def decode_capture(blob):
    """Apply every packet. Returns (state, list of per-packet snapshots)."""
    state = empty_battery()
    history = []
    for pkt in iter_capture_packets(blob):
        updated, state = apply_ep4_packet(pkt, state)
        if updated:
            history.append(dict(state))
    return state, history


def parse_driver_line(text):
    """Parse ``VTO battery level=N charge=C charging=G present=P``."""
    marker = "VTO battery "
    idx = str(text).find(marker)
    if idx < 0:
        return None
    fields = {}
    for part in str(text)[idx + len(marker) :].split():
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        try:
            fields[key] = int(value)
        except ValueError:
            return None
    if "level" not in fields:
        return None
    level = fields.get("level", -1)
    charge = fields.get("charge", -1)
    present = fields.get("present", 1 if 0 <= level <= 100 else 0)
    charging = fields.get("charging")
    if charging is None:
        charging = int(battery_charging(charge) if charge >= 0 else 0)
    return {
        "level": level,
        "charge": charge,
        "charging": bool(charging),
        "present": bool(present) and 0 <= level <= 100,
        "have_level": level >= 0,
        "have_charge": charge >= 0,
    }
