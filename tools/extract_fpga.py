#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""
extract_fpga.py -- get the FPGA bitstream files out of YOUR OWN copy of the
official Micsig VTO / VATO Android app
=======================================================================
When the official app connects to a Micsig VTO2004 / VATO2004, it uploads an
FPGA bitstream to the scope. Those bitstream files belong to Micsig, so this
project does not distribute them. Instead, this script copies them out of the
official APK that you downloaded yourself from Micsig:

    https://www.micsig.com/appsMNk.html

It only reads the APK and writes copies to a local folder. It does not change
the APK, does not talk to the scope, and does not send anything anywhere.

Usage:
    python3 extract_fpga.py /path/to/your-official-app.apk
    python3 extract_fpga.py /path/to/your-official-app.apk -o ./fpga-extracted

Extracts (if present in the APK):
    res/raw/fpga_top*.bin
    res/raw/xingka_*.bin
"""

import argparse
import fnmatch
import hashlib
import os
import sys
import zipfile

PATTERNS = ("res/raw/fpga_top*.bin", "res/raw/xingka_*.bin")
XILINX_SYNC = bytes.fromhex("aa995566")


def wanted(name):
    return any(fnmatch.fnmatchcase(name, p) for p in PATTERNS)


def main():
    ap = argparse.ArgumentParser(
        description="Extract FPGA bitstream files from your own copy of the official Micsig VTO/VATO APK.")
    ap.add_argument("apk", help="path to the official APK you downloaded from Micsig")
    ap.add_argument("-o", "--output", default="fpga-extracted",
                    help="local folder to write the files to (default: ./fpga-extracted)")
    ap.add_argument("-f", "--force", action="store_true",
                    help="overwrite files that already exist in the output folder")
    args = ap.parse_args()

    if not os.path.isfile(args.apk):
        print(f"File not found: {args.apk}")
        return 1

    try:
        zf = zipfile.ZipFile(args.apk)
    except zipfile.BadZipFile:
        print(f"Not a valid APK/zip file: {args.apk}")
        return 1

    with zf:
        names = sorted(n for n in zf.namelist() if wanted(n))
        if not names:
            print("No res/raw/fpga_top*.bin or res/raw/xingka_*.bin files found in this APK.")
            print("Is this the official Micsig VTO or VATO app?")
            return 2

        os.makedirs(args.output, exist_ok=True)
        print(f"APK: {args.apk}")
        print(f"Output folder: {os.path.abspath(args.output)}\n")

        written = 0
        for name in names:
            out = os.path.join(args.output, os.path.basename(name))
            if os.path.exists(out) and not args.force:
                print(f"  skip (already exists, use -f to overwrite): {out}")
                continue
            data = zf.read(name)
            with open(out, "wb") as f:
                f.write(data)
            written += 1
            sync = data.find(XILINX_SYNC)
            sync_note = f"Xilinx sync word at offset {sync}" if sync >= 0 else "no Xilinx sync word found"
            sha = hashlib.sha256(data).hexdigest()
            print(f"  {os.path.basename(name):28s} {len(data):>10,d} bytes  {sync_note}")
            print(f"  {'':28s} sha256 {sha}")

    print(f"\nDone: {written} file(s) written.")
    print("These files belong to Micsig. Keep them for your own use; do not add them to the repository.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
