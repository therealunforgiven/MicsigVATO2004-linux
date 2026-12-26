#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the scope calibration EEPROM and print offset / gain tables.

Read-only. Uses vendor control IN 0xB5, wIndex 0x56B0. Never sends a
control OUT, never writes the EEPROM, and never sends the unlock command.

Factory calibration is address 0x1000 and user calibration is 0x2000,
each 4096 bytes (four 1024-byte reads). If a block is missing or does
not match the known layout, the script says so and exits 0.

Offline: point --hexdump or --bin at a dump captured elsewhere.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vto_eeprom import CAL_BYTES, parse_cal, load_hexdump

VID, PID = 0x04B4, 0x1004
REQ_EEPROM = 0xB5
WINDEX = 0x56B0
FACTORY = 0x1000
USER = 0x2000


def log(*parts):
    print(*parts, flush=True)


def read_block(dev, addr):
    """Four control-IN reads. Returns bytes, or None if the device refuses."""
    blob = bytearray()
    for chunk in range(4):
        try:
            part = dev.ctrl_transfer(0xC0, REQ_EEPROM, addr + chunk * 1024,
                                     WINDEX, 1024, timeout=3000)
        except Exception as exc:
            log("control IN 0xB5 at 0x%04x failed: %s" % (addr, exc))
            return None
        if len(part) != 1024:
            log("short EEPROM read at 0x%04x (%d bytes)" %
                (addr + chunk * 1024, len(part)))
            return None
        blob += bytes(part)
    return bytes(blob)


def print_block(name, parsed):
    if not parsed:
        log("%s: unreadable or not a calibration block. "
            "The driver keeps the verified 1 V / 2 V / 5 V defaults." % name)
        return
    log("%s: %d bytes, aux 0x%04x" % (name, parsed["length"], parsed["aux"]))
    header = "  range     zero        coef         gain      R164"
    for ch, rows in enumerate(parsed["channels"]):
        log("CH%d" % (ch + 1))
        log(header)
        for row in rows:
            log("  %-8s %10.3f %12.6f %10.6f  0x%04x" % (
                row["range"], row["zero"], row["coef"], row["gain"],
                row["r164"]))


def from_file(path, kind):
    if kind == "hex":
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            return load_hexdump(fh.read())
    with open(path, "rb") as fh:
        data = fh.read(CAL_BYTES)
    if len(data) < CAL_BYTES:
        data = data + bytes(CAL_BYTES - len(data))
    return data


def from_device():
    import usb.core
    import usb.util
    from usb_support import get_libusb_backend

    find_kwargs = {"idVendor": VID, "idProduct": PID}
    backend = get_libusb_backend()
    if backend is not None:
        find_kwargs["backend"] = backend
    dev = usb.core.find(**find_kwargs)
    if dev is None:
        log("scope 04b4:1004 not found")
        return None, None
    try:
        if dev.is_kernel_driver_active(0):
            log("kernel driver is active on interface 0; not detaching")
    except Exception:
        pass
    try:
        cfg = dev.get_active_configuration()
    except Exception:
        cfg = None
    if cfg is None:
        dev.set_configuration()
    usb.util.claim_interface(dev, 0)
    try:
        return read_block(dev, FACTORY), read_block(dev, USER)
    finally:
        try:
            usb.util.release_interface(dev, 0)
        except Exception:
            pass


def main(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hexdump", help="parse an offset: hex text dump")
    parser.add_argument("--bin", help="parse a raw 4096-byte block")
    args = parser.parse_args(argv)
    if args.hexdump or args.bin:
        blob = from_file(args.hexdump or args.bin,
                          "hex" if args.hexdump else "bin")
        print_block("file", parse_cal(blob))
        return 0
    factory, user = from_device()
    if factory is None and user is None:
        log("No calibration read. Verified defaults still apply.")
        return 0
    print_block("factory 0x1000", parse_cal(factory) if factory else None)
    print_block("user 0x2000", parse_cal(user) if user else None)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
