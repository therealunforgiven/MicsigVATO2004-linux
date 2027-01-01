"""Synthetic classic CAN waveforms for tests. Not a vehicle capture."""

from __future__ import annotations

import numpy as np

CAN_BAUDS = (125_000, 250_000, 500_000, 1_000_000)


def crc15(bits):
    crc = 0
    for bit in bits:
        nxt = ((crc >> 14) & 1) ^ int(bit)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= 0x4599
    return crc


def stuff_bits(bits):
    stuffed = []
    run_val, run_len = None, 0
    for bit in bits:
        stuffed.append(int(bit))
        if bit == run_val:
            run_len += 1
            if run_len == 5:
                stuffed.append(1 - int(bit))
                run_val, run_len = 1 - int(bit), 1
        else:
            run_val, run_len = int(bit), 1
    return stuffed


def build_frame_bits(arb_id, payload, extended=False):
    payload = list(payload or [])
    dlc = len(payload) & 0x0F
    raw = [0]
    if extended:
        ident = int(arb_id) & 0x1FFFFFFF
        for shift in range(28, 17, -1):
            raw.append((ident >> shift) & 1)
        raw += [1, 1]  # SRR, IDE
        for shift in range(17, -1, -1):
            raw.append((ident >> shift) & 1)
        raw += [0, 0]  # RTR, r1
        raw.append(0)  # r0
    else:
        ident = int(arb_id) & 0x7FF
        for shift in range(10, -1, -1):
            raw.append((ident >> shift) & 1)
        raw += [0, 0, 0]  # RTR, IDE, r0
    for shift in range(3, -1, -1):
        raw.append((dlc >> shift) & 1)
    for byte in payload[:8]:
        for shift in range(7, -1, -1):
            raw.append((int(byte) >> shift) & 1)
    crc = crc15(raw)
    for shift in range(14, -1, -1):
        raw.append((crc >> shift) & 1)
    stuffed = stuff_bits(raw)
    stuffed += [1, 0, 1] + [1] * 7
    return stuffed


def render_can(
    arb_id=0x123,
    payload=(0x11, 0x22, 0x33),
    baud=500_000,
    samples_per_bit=20,
    extended=False,
    noise=0.0,
    rng=None,
    rise_samples=2,
    fault=None,
):
    """Return CAN-H, CAN-L, sample rate. Dominant H=3.5 V, L=1.5 V; recessive 2.5 V."""
    bits = [1] * 12 + build_frame_bits(arb_id, payload, extended=extended) + [1] * 16
    if fault == "stuff":
        # Force six dominant bits in a row after SOF.
        bits = bits[:13] + [0, 0, 0, 0, 0, 0] + bits[13:]
    spb = int(samples_per_bit)
    n = len(bits) * spb
    can_h = np.empty(n, dtype=np.float64)
    can_l = np.empty(n, dtype=np.float64)
    for index, bit in enumerate(bits):
        start = index * spb
        stop = start + spb
        if bit == 0:
            can_h[start:stop] = 3.50
            can_l[start:stop] = 1.50
        else:
            can_h[start:stop] = 2.50
            can_l[start:stop] = 2.50
    rise = max(int(rise_samples), 1)
    for wave in (can_h, can_l):
        src = wave.copy()
        i = 1
        while i < n:
            if src[i] == src[i - 1]:
                i += 1
                continue
            a, b = float(src[i - 1]), float(src[i])
            for k in range(rise):
                pos = i + k
                if pos >= n or src[min(pos, n - 1)] != src[i]:
                    break
                frac = (k + 1) / float(rise + 1)
                wave[pos] = a + (b - a) * frac
            i += rise
    if fault == "crc":
        # Flip a mid-frame sample so the decoded CRC fails.
        mid = n // 2
        can_h[mid:mid + spb] = 2.50
        can_l[mid:mid + spb] = 2.50
    if noise and rng is not None:
        can_h = can_h + rng.normal(0.0, noise, n)
        can_l = can_l + rng.normal(0.0, noise, n)
    return can_h, can_l, float(baud) * spb
