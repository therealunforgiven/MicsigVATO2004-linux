#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Capture N frames from a Micsig VTO2004 / VATO2004 and write a sigrok .sr file.

The .sr file opens in PulseView and sigrok-cli. Install the Ubuntu pulseview
package; you do not need the C driver for this path.

The init sequence tools/init_steps_1v.json leaves the scope at:
  CH1 1 V/div, CH2-CH4 5 V/div, DC, depth 500000,
  acquisition clock 250 MSa/s (register 7 = 1, 1).
At that depth the frame holds depth/5 samples, so the stream is 50 MSa/s.
The stock P130A probe is fixed 10:1, which is the default scale factor.

Usage:
    python3 tools/vto2sr.py ~/Downloads/vato.apk tools/init_steps_1v.json -o cal.sr
    python3 tools/vto2sr.py ~/micsig-fpga/fpga_top.bin tools/init_steps_1v.json -n 4 -o cal.sr

Then:
    pulseview cal.sr
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from vto_frame import header, channels, sample_to_volts, delivered_hz  # noqa: E402
from vto_srzip import write_session  # noqa: E402

ACQ_HZ = 250_000_000
DEPTH = 500_000


def parse_vdivs(text):
    parts = [p.strip() for p in text.split(",") if p.strip()]
    if len(parts) == 1:
        parts = parts * 4
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("need one V/div or four comma-separated values")
    try:
        return [float(p) for p in parts]
    except ValueError as exc:
        raise argparse.ArgumentTypeError("V/div values must be numbers") from exc


def delivered_rate(wave_len, depth, acq_hz):
    if not wave_len or not depth:
        raise ValueError("cannot compute a sample rate")
    return delivered_hz(acq_hz, depth, wave_len)


def frames_to_volts(frames, vdivs, probe):
    """Concatenate enabled slots across frames. Returns (names, columns, rate)."""
    columns = None
    names = None
    rate = None
    for index, buf in enumerate(frames):
        info = header(buf)
        if not info["wave_valid"] or info["wave_len"] <= 0:
            raise RuntimeError("frame %d has no waveform (flags 0x%04x)" %
                               (index, info["flags"]))
        slots = channels(buf, info)
        this_rate = delivered_rate(info["wave_len"], DEPTH, ACQ_HZ)
        if rate is None:
            rate = this_rate
        elif this_rate != rate:
            raise RuntimeError("frame %d sample rate %d differs from %d" %
                               (index, this_rate, rate))
        if columns is None:
            names = ["CH%d" % (i + 1) for i in range(len(slots))]
            columns = [[] for _ in slots]
        if len(slots) != len(columns):
            raise RuntimeError("frame %d has %d channels, earlier frames have %d" %
                               (index, len(slots), len(columns)))
        for slot_i, samples in enumerate(slots):
            vdiv = vdivs[slot_i] if slot_i < len(vdivs) else vdivs[-1]
            columns[slot_i].extend(sample_to_volts(s, vdiv, probe) for s in samples)
    return names, columns, rate


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bitstream", help="your VATO/VTO APK, or an extracted fpga_top.bin")
    ap.add_argument("steps", help="recorded init JSON (tools/init_steps_1v.json)")
    ap.add_argument("-o", "--output", default="vto.sr", help="output .sr file")
    ap.add_argument("-n", "--frames", type=int, default=4, help="number of EP6 frames")
    ap.add_argument("--probe", type=float, default=10.0,
                    help="probe factor applied in software (default 10, the P130A)")
    ap.add_argument("--vdiv", type=parse_vdivs, default=parse_vdivs("1,5,5,5"),
                    help="V/div for CH1,CH2,CH3,CH4 (default 1,5,5,5, matching the init)")
    ap.add_argument("--samplerate", type=int, default=0,
                    help="override the stream sample rate in Hz (0 = compute it)")
    args = ap.parse_args(argv)
    if args.frames < 1:
        ap.error("frames must be at least 1")
    if args.probe <= 0:
        ap.error("probe factor must be positive")

    from vto_usb import capture_frames
    frames = capture_frames(args.bitstream, args.steps, args.frames)
    names, columns, rate = frames_to_volts(frames, args.vdiv, args.probe)
    if args.samplerate:
        rate = args.samplerate
    write_session(args.output, columns, rate, names)
    print("wrote %s (%d frames, %d samples/channel, %d Hz, probe x%g, vdiv %s)" %
          (args.output, len(frames), len(columns[0]), rate, args.probe,
           ",".join(str(v) for v in args.vdiv)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
