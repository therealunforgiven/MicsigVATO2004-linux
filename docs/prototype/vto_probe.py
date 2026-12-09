#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""
vto_probe.py  --  READ-ONLY USB probe for the Micsig VTO2004 / VATO2004
=====================================================================
*** UNTESTED ***  Written from the decompiled Android app code. It has not
been run against a real scope yet.

What it does (read-only):
  1. Finds the scope (USB 04b4:1004).
  2. Lists its interfaces and endpoints.
  3. Sends ONE vendor control IN request (bmRequestType 0xC0, bRequest 0xB3,
     64 bytes) and prints the reply. In the app this is "readVersion()".

What it does NOT do:
  - No FPGA upload, no bulk writes, no register writes, no EEPROM writes.
  - It does not change the scope in any way.

Close the Micsig app / Waydroid first so nothing else is using the scope.

Install pyusb:   pip3 install --user pyusb
Run:             python3 vto_probe.py
If you get "Access denied":  sudo python3 vto_probe.py
"""

import sys

try:
    import usb.core
    import usb.util
except ImportError:
    print("pyusb is not installed. Run:  pip3 install --user pyusb")
    sys.exit(1)

VID = 0x04B4   # Cypress
PID = 0x1004   # FX2LP default "Bulk Device" ID used by the scope

# From USBCommand.readVersion(): ctrlCommand(192, 179, buf, 64)
REQ_TYPE_VENDOR_IN = 0xC0
REQ_READ_STATUS = 0xB3
STATUS_LEN = 64

XFER_TYPES = {0: "control", 1: "isochronous", 2: "bulk", 3: "interrupt"}


def main():
    dev = usb.core.find(idVendor=VID, idProduct=PID)
    if dev is None:
        print("Scope 04b4:1004 not found. Plug it in, check the POWER LOCK switch, then run:  lsusb")
        return 1

    print(f"Found scope: bus {dev.bus}  device address {dev.address}  "
          f"USB {dev.bcdUSB >> 8}.{dev.bcdUSB & 0xFF}")
    print(f"In Wireshark on usbmon{dev.bus}, filter with:  usb.device_address == {dev.address}")

    for cfg in dev:
        print(f"\nConfiguration {cfg.bConfigurationValue}:")
        for intf in cfg:
            print(f"  Interface {intf.bInterfaceNumber} alt {intf.bAlternateSetting} "
                  f"class 0x{intf.bInterfaceClass:02x}")
            for ep in intf:
                addr = ep.bEndpointAddress
                direction = "IN " if addr & 0x80 else "OUT"
                ttype = XFER_TYPES.get(usb.util.endpoint_type(ep.bmAttributes), "?")
                note = ""
                if (addr & 0x0F) == 2 and direction == "OUT":
                    note = "  <- app sends commands / FPGA bitstream here"
                elif addr == 0x84:
                    note = "  <- app reads status here"
                elif addr == 0x86:
                    note = "  <- app reads data frames here"
                print(f"    Endpoint 0x{addr:02x} {direction} {ttype:11s} "
                      f"max packet {ep.wMaxPacketSize}{note}")

    # Vendor control IN 0xC0 / 0xB3. Read-only.
    try:
        data = dev.ctrl_transfer(REQ_TYPE_VENDOR_IN, REQ_READ_STATUS, 0, 0, STATUS_LEN, timeout=5000)
    except usb.core.USBError as e:
        print(f"\nStatus read failed: {e}")
        print("If it says 'Access denied', run with sudo. If it says 'Resource busy', close the Micsig app.")
        return 2

    b = bytes(data)
    print(f"\nStatus reply ({len(b)} bytes), control IN 0xC0 req 0xB3:")
    for i in range(0, len(b), 16):
        chunk = b[i:i + 16]
        print(f"  {i:04x}: " + " ".join(f"{x:02x}" for x in chunk))

    if len(b) >= 6:
        print(f"\n  byte[1] = 0x{b[1]:02x}  (app expects 0xB3)")
        print(f"  byte[2] = 0x{b[2]:02x}  byte[3] = 0x{b[3]:02x}  (app treats both == 2 as 'FPGA ready')")
        ver = (b[4] << 8) | b[5]
        print(f"  version = 0x{ver:04x}  (low byte {ver & 0xFF}; >= 6 means LS08D1500 ADC / fpga_top7 family)")

    usb.util.dispose_resources(dev)
    return 0


if __name__ == "__main__":
    sys.exit(main())
