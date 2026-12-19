"""Unpack, clean, align, and deskew Hantek 1008C capture banks."""

from __future__ import annotations

import numpy as np

from hantek1008c.protocol import (
    ADC_MAX,
    DESKEW_HZ,
    RANGE_VOLTS_PER_COUNT,
    RANGE_WIDE,
    physical_width,
    samples_per_channel,
)


class CorruptCapture(ValueError):
    """Raised when a bank contains a transport word outside the 12-bit ADC."""


def unpack_u16_words(payload):
    data = bytes(payload or b"")
    if len(data) < 2:
        return np.zeros(0, dtype=np.uint16)
    if len(data) % 2:
        data = data[:-1]
    return np.frombuffer(data, dtype="<u2").copy()


def reject_if_glitch(words):
    arr = np.asarray(words, dtype=np.uint16).reshape(-1)
    if arr.size and int(np.max(arr)) > ADC_MAX:
        raise CorruptCapture("capture contains out-of-range (>4095) glitch words")
    return arr


def deinterleave(words, enabled):
    """Split interleaved ADC words onto the enabled channels.

    Lanes follow enabled channels in ascending order. Odd counts greater than
    one occupy a padded physical width; the extra lane is discarded.
    """
    flags = [bool(x) for x in list(enabled)[:8]]
    while len(flags) < 8:
        flags.append(False)
    active = [idx for idx, on in enumerate(flags) if on]
    if not active:
        active = [0]
        flags[0] = True
    width = physical_width(len(active))
    arr = np.asarray(words, dtype=np.uint16).reshape(-1)
    usable = (len(arr) // width) * width
    arr = arr[:usable]
    lanes = arr.reshape(-1, width) if usable else np.zeros((0, width), dtype=np.uint16)
    traces = {}
    for lane, ch in enumerate(active):
        traces[f"CH{ch + 1}"] = (lanes[:, lane] & 0x0FFF).astype(np.int32)
    return traces, width, flags


def counts_to_volts(counts, range_id, zero=2048.0, gain=1.0):
    vpc = RANGE_VOLTS_PER_COUNT.get(int(range_id), RANGE_VOLTS_PER_COUNT[RANGE_WIDE])
    scaled = (np.asarray(counts, dtype=np.float64) - float(zero)) * vpc * float(gain)
    return scaled


def align_trigger(traces, source, slope, level):
    """Roll every channel so the trigger edge sits at the same index.

    The 1008C hardware trigger can land a few samples off the analog crossing.
    Re-aligning on the captured edge removes that 1.7–5 sample jitter.
    """
    name = source if source in traces else next(iter(traces), None)
    if name is None:
        return traces, 0
    y = np.asarray(traces[name], dtype=np.float64)
    if y.size < 8:
        return traces, 0
    level = float(level)
    rising = str(slope).lower()[:1] != "f"
    if rising:
        hits = np.where((y[:-1] < level) & (y[1:] >= level))[0]
    else:
        hits = np.where((y[:-1] > level) & (y[1:] <= level))[0]
    if hits.size == 0:
        return traces, 0
    # Prefer a crossing near the middle of the record.
    target = y.size // 5
    chosen = int(hits[np.argmin(np.abs(hits - target))])
    shift = chosen - target
    if shift == 0:
        return traces, 0
    aligned = {key: np.roll(np.asarray(val), -shift) for key, val in traces.items()}
    return aligned, shift


def apply_deskew(traces, sample_rate, enabled=True):
    """Compensate sequential-ADC delay of k / 2.4 MHz on channel index k."""
    if not enabled:
        return traces
    rate = float(sample_rate) if sample_rate else 0.0
    if rate <= 0:
        return traces
    out = {}
    for name, values in traces.items():
        y = np.asarray(values, dtype=np.float64)
        if not str(name).startswith("CH") or y.size < 2:
            out[name] = y
            continue
        index = int(str(name)[2:]) - 1
        delay_s = index / DESKEW_HZ
        shift = delay_s * rate
        if abs(shift) < 1e-9:
            out[name] = y
            continue
        x = np.arange(y.size, dtype=np.float64)
        # Channel k is sampled later; shift it earlier so edges line up with CH1.
        out[name] = np.interp(x + shift, x, y, left=y[0], right=y[-1])
    return out


def decode_banks(bank_a, bank_b, enabled, ranges, calibration=None, sample_rate=300_000.0,
                 trigger_source="CH1", trigger_slope="r", trigger_level=0.0,
                 deskew=True, align=True):
    payload = bytes(bank_a or b"") + bytes(bank_b or b"")
    words = unpack_u16_words(payload)
    reject_if_glitch(words)
    counts, width, flags = deinterleave(words, enabled)
    cal = calibration
    volts = {}
    range_list = list(ranges) if ranges is not None else [RANGE_WIDE] * 8
    while len(range_list) < 8:
        range_list.append(RANGE_WIDE)
    for name, raw in counts.items():
        index = int(name[2:]) - 1
        zero, gain = 2048.0, 1.0
        if cal is not None:
            zero, gain = cal.lookup(index, range_list[index])
        volts[name] = counts_to_volts(raw, range_list[index], zero=zero, gain=gain)
    if align:
        volts, _shift = align_trigger(volts, trigger_source, trigger_slope, trigger_level)
    if deskew:
        volts = apply_deskew(volts, sample_rate, enabled=True)
    expected = samples_per_channel(sum(1 for flag in flags if flag) or 1)
    for name, series in list(volts.items()):
        if len(series) > expected:
            volts[name] = series[:expected]
    return volts, width
