# SPDX-License-Identifier: GPL-3.0-or-later
"""Load and check a recorded Micsig init-step list.

The list is the JSON written by tools/build_steps.py. Bulk steps are the
raw EP2 bytes. This module refuses an EEPROM write and the unlock command.
"""

import json
import struct

SIG = b"sCIMzzgiAGPFmmoc"
UNLOCK = 0x0303330B
EEPROM_REQ = 0xB5


def load_steps(path):
    with open(path, "r", encoding="utf-8") as fh:
        steps = json.load(fh)
    if not isinstance(steps, list) or not steps:
        raise ValueError("init steps must be a non-empty list")
    return steps


def iter_commands(buf):
    """Yield (type, payload) for each command in one EP2 transfer."""
    if len(buf) < 24 or buf[:16] != SIG:
        raise ValueError("bulk transfer does not start with the command signature")
    o = 0
    while o + 24 <= len(buf):
        typ, ln = struct.unpack_from("<II", buf, o + 16)
        if o + 24 + ln > len(buf):
            raise ValueError("truncated command at offset %d" % o)
        if typ == UNLOCK:
            raise ValueError("unlock command 0x0303330B is in the sequence")
        yield typ, buf[o + 24:o + 24 + ln]
        o += 24 + ln
    if o != len(buf):
        raise ValueError("trailing bytes after the last command")


def validate_steps(steps):
    """Raise ValueError if the sequence is unsafe or malformed."""
    n_bulk = 0
    for step in steps:
        if not step or step[0] not in ("ctrl", "fpga", "bulk"):
            raise ValueError("unknown step %r" % (step[:1] if step else step))
        kind = step[0]
        if kind == "ctrl":
            bm, req = step[2], step[3]
            if req == EEPROM_REQ and (bm & 0x80) == 0:
                raise ValueError("EEPROM write (control OUT 0xB5)")
        elif kind == "bulk":
            data = bytes.fromhex(step[2])
            list(iter_commands(data))
            n_bulk += 1
    if n_bulk == 0:
        raise ValueError("no bulk commands")
    return n_bulk


def bulk_transfers(steps):
    """Yield (delay_seconds, raw_bytes) for each bulk step, after validation."""
    validate_steps(steps)
    for step in steps:
        if step[0] != "bulk":
            continue
        yield float(step[1]), bytes.fromhex(step[2])
