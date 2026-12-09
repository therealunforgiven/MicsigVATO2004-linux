#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Save raw EP6 frames from a Micsig VTO2004 / VATO2004.

Usage:
    python3 tools/vto_capture.py firmware.apk tools/init_steps_1v.json OUTDIR [NFRAMES]

firmware.apk is your own copy of the official app, or a .bin you already
extracted with tools/extract_fpga.py. OUTDIR receives frame_XX.bin files.
This does not write a sigrok session; use tools/vto2sr.py for that.
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vto_usb import capture_frames  # noqa: E402


def main(argv):
    if len(argv) < 4:
        print(__doc__.strip())
        return 2
    bitstream, steps, outdir = argv[1], argv[2], argv[3]
    nframes = int(argv[4]) if len(argv) > 4 else 8
    os.makedirs(outdir, exist_ok=True)
    try:
        frames = capture_frames(bitstream, steps, nframes)
    except Exception as exc:
        print("STOPPED:", repr(exc), flush=True)
        return 4
    for i, frame in enumerate(frames):
        path = os.path.join(outdir, "frame_%02d.bin" % i)
        with open(path, "wb") as fh:
            fh.write(frame)
    with open(os.path.join(outdir, "meta.json"), "w", encoding="utf-8") as fh:
        json.dump({"frames": [len(f) for f in frames]}, fh, indent=1)
        fh.write("\n")
    print("saved %d frames in %s" % (len(frames), outdir), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
