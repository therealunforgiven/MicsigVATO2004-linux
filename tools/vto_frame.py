# SPDX-License-Identifier: GPL-3.0-or-later
"""Decode one Micsig VTO/VATO EP6 frame.

Layout confirmed on hardware (docs/protocol.md sections 8 and 15-16):

  0         1024      header (first 64 bytes used; the block is repeated)
  1024      1126400   1024x550 RGB565 bitmap
  1127424   65536     serial-decode area
  1192960   819200    4 x 204800-byte int16 LE waveform slots

Volts = sample * V/div * probe / 55. Samples are screen pixels, positive up.
"""

import struct

FRAME_SIZE = 2012160
HDR = 1024
BITMAP = 1126400
SERIAL = 65536
SLOT = 204800
WAVE_OFF = HDR + BITMAP + SERIAL
MAX_SAMPLES = SLOT // 2
PX_PER_DIV = 55
CHANNELS = 4


def channel_count(flags):
    """Match decode_frame.py. flags 0x08c7 is 4 channels."""
    chsel = ((flags >> 9) & 1) | ((flags >> 10) & 2)
    return {0: 2, 2: 4}.get(chsel, 1)


def header(buf):
    if len(buf) < 64:
        raise ValueError("buffer shorter than the 64-byte header")
    w = struct.unpack_from("<32H", buf, 0)
    flags = w[1]
    return {
        "sync": w[0],
        "flags": flags,
        "bitmap_valid": bool(flags & 1),
        "wave_valid": bool(flags & 2),
        "serial_valid": bool(flags & 4),
        "serial_txt_valid": bool(flags & 8),
        "trigger": bool(flags & 0x40),
        "sample": bool(flags & 0x80),
        "roll": bool(flags & 0x100),
        "slow_scale": bool(flags & 0x400),
        "only_wave": bool(flags & 0x1000),
        "zoom": bool(flags & 0x8000),
        "n_ch": channel_count(flags),
        "wave_len": w[2] | (w[3] << 16),
        "roll_col": w[4],
        "ch_minmax": [((w[6 + i] & 0xFF) - 128, (w[6 + i] >> 8) - 128)
                      for i in range(4)],
        "frame_counter": w[16],
    }


def channels(buf, h=None):
    h = h or header(buf)
    n = h["wave_len"]
    if n < 0 or n > MAX_SAMPLES:
        raise ValueError("wave_len %s is outside 0..%d" % (n, MAX_SAMPLES))
    if len(buf) < WAVE_OFF + h["n_ch"] * SLOT:
        raise ValueError("frame is shorter than the waveform area")
    out = []
    for k in range(h["n_ch"]):
        o = WAVE_OFF + k * SLOT
        out.append(list(struct.unpack_from("<%dh" % n, buf, o)))
    return out


def sample_to_volts(sample, vdiv, probe, px_per_div=PX_PER_DIV):
    return sample * float(vdiv) * float(probe) / float(px_per_div)


def delivered_hz(acq_hz, depth, wave_len):
    """Samples/s reported for one frame.

    A committed depth decimates to depth/5 samples. If the FPGA ignored a
    shorter depth and left wave_len longer than that, the rate is capped at
    the acquisition clock. 1 µs at depth 2500 with wave_len 100000 used to
    report 10 GHz.
    """
    if not acq_hz or not depth or not wave_len:
        return 0
    expect = depth // 5
    if not expect or wave_len > expect:
        if wave_len >= depth:
            return acq_hz
        rate = acq_hz * wave_len // depth
        return acq_hz if rate > acq_hz else rate
    return acq_hz * wave_len // depth


def flags_for_channels(n_ch, wave_valid=True, bitmap_valid=False):
    flags = 0
    if bitmap_valid:
        flags |= 1
    if wave_valid:
        flags |= 2
    if n_ch == 4:
        flags |= 1 << 11
    elif n_ch == 1:
        flags |= 1 << 9
    elif n_ch != 2:
        raise ValueError("n_ch must be 1, 2 or 4")
    return flags


def build_frame(samples, sync=1, frame_counter=0, flags=None):
    """Build a FRAME_SIZE buffer. samples is a list of int16 lists, one per slot."""
    if not samples:
        raise ValueError("need at least one channel")
    n = len(samples[0])
    if any(len(ch) != n for ch in samples):
        raise ValueError("channels have different lengths")
    if n > MAX_SAMPLES:
        raise ValueError("too many samples")
    if flags is None:
        flags = flags_for_channels(len(samples))
    buf = bytearray(FRAME_SIZE)
    struct.pack_into("<H", buf, 0, sync & 0xFFFF)
    struct.pack_into("<H", buf, 2, flags & 0xFFFF)
    struct.pack_into("<I", buf, 4, n)
    struct.pack_into("<H", buf, 32, frame_counter & 0xFFFF)
    for slot, ch in enumerate(samples):
        o = WAVE_OFF + slot * SLOT
        struct.pack_into("<%dh" % n, buf, o, *ch)
    return bytes(buf)
