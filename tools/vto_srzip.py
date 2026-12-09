# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a sigrok session (.sr) that PulseView and sigrok-cli can open.

The file is a zip archive in libsigrok's version-2 layout: a one-byte
"version" member, a "metadata" key file, and one float32 little-endian
chunk per analog channel named analog-1-<n>-1.
"""

import struct
import zipfile


def samplerate_string(hz):
    hz = int(hz)
    if hz <= 0:
        raise ValueError("samplerate must be positive")
    if hz % 1000000 == 0:
        return "%d MHz" % (hz // 1000000)
    if hz % 1000 == 0:
        return "%d kHz" % (hz // 1000)
    return str(hz)


def write_session(path, channels, samplerate, names=None):
    """channels: list of sequences of volts (floats). One file per channel."""
    if not channels:
        raise ValueError("no channels")
    n = len(channels[0])
    if any(len(ch) != n for ch in channels):
        raise ValueError("channels have different lengths")
    if names is None:
        names = ["CH%d" % (i + 1) for i in range(len(channels))]
    if len(names) != len(channels):
        raise ValueError("name count does not match channel count")

    meta = []
    meta.append("[global]")
    meta.append("sigrok version=vto2sr")
    meta.append("")
    meta.append("[device 1]")
    meta.append("samplerate=%s" % samplerate_string(samplerate))
    meta.append("total analog=%d" % len(channels))
    for i, name in enumerate(names, start=1):
        meta.append("analog%d=%s" % (i, name))
    meta.append("")
    text = "\n".join(meta)

    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("version", b"2")
        zf.writestr("metadata", text)
        for i, samples in enumerate(channels, start=1):
            payload = struct.pack("<%df" % len(samples), *[float(s) for s in samples])
            zf.writestr("analog-1-%d-1" % i, payload)
    return path
