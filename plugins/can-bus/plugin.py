"""Classic CAN 2.0A/B decoder, measurements, and bit mask. CAN-FD is future."""

from __future__ import annotations

import os
import sys

import numpy as np

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from generator import CAN_BAUDS, crc15  # noqa: E402

FIELD_COLORS = {
    "SOF": "#FF6D00",
    "ID": "#58A6FF",
    "DLC": "#D2A8FF",
    "DATA": "#3FB950",
    "CRC": "#E3B341",
    "ACK": "#F778BA",
    "EOF": "#8B949E",
}


def _channel(capture, name):
    for item in capture.get("channels") or []:
        if item.get("name") == name:
            return np.asarray(item.get("samples"), dtype=np.float64).reshape(-1)
    return None


def _pick_waves(capture, options):
    h_name = options.get("can_h") or "CH1"
    l_name = options.get("can_l") or "CH2"
    can_h = _channel(capture, h_name)
    can_l = _channel(capture, l_name)
    if can_h is None:
        channels = capture.get("channels") or []
        if not channels:
            return None, None, None
        can_h = np.asarray(channels[0].get("samples"), dtype=np.float64).reshape(-1)
        can_l = None
    if can_l is not None and len(can_l) != len(can_h):
        n = min(len(can_h), len(can_l))
        can_h, can_l = can_h[:n], can_l[:n]
    diff = can_h - can_l if can_l is not None else can_h
    return can_h, can_l, diff


def _logic(diff, single):
    if single:
        thresh = 2.9
        return (diff > thresh).astype(np.uint8)
    return (diff > 0.9).astype(np.uint8)


def detect_baud(dom, dt):
    edges = np.flatnonzero(np.diff(dom) != 0)
    if len(edges) < 4:
        return None, None
    runs = np.diff(edges) * dt
    valid = runs[(runs >= 0.7e-6) & (runs <= 12e-6)]
    if len(valid) == 0:
        return None, None
    est = float(np.percentile(valid, 15))
    best = min(CAN_BAUDS, key=lambda baud: abs((1.0 / baud) - est))
    bit_t = 1.0 / float(best)
    if abs(bit_t - est) > 0.40 * bit_t:
        return None, None
    return int(best), bit_t


def _sample_bit(dom, idx, bit_i, bit_t, dt):
    pos = idx + int(round((bit_i + 0.5) * (bit_t / dt)))
    if pos < 0 or pos >= len(dom):
        return None, pos
    return (0 if dom[pos] else 1), pos


def decode_frames(t, diff, baud=None):
    y = np.asarray(diff, dtype=np.float64).reshape(-1)
    t = np.asarray(t, dtype=np.float64).reshape(-1)
    if len(y) < 64 or len(t) < 2:
        return [], None, []
    dt = float(t[1] - t[0])
    single = float(np.nanmax(y) - np.nanmin(y)) > 0.8 and float(np.nanmedian(y)) > 1.8
    # Differential idle sits near 0 V; single-wire CAN-H idle sits near 2.5 V.
    if float(np.nanmedian(np.abs(y))) < 1.2:
        single = False
    dom = _logic(y, single)
    if baud:
        baud = int(baud)
        bit_t = 1.0 / float(baud)
    else:
        baud, bit_t = detect_baud(dom, dt)
        if baud is None:
            return [], None, ["Could not detect a classic CAN bit rate."]
    frames = []
    errors = []
    idx = 0
    n = len(dom)
    while idx < n - 20:
        if not (dom[idx] == 1 and (idx == 0 or dom[idx - 1] == 0)):
            idx += 1
            continue
        start = idx
        raw = [0]
        run_val, run_len = 0, 1
        bit_i = 1
        stuff_error = False
        form_error = False
        while bit_i < 180:
            bit, pos = _sample_bit(dom, start, bit_i, bit_t, dt)
            if bit is None:
                break
            if run_len == 5:
                if bit == run_val:
                    stuff_error = True
                    break
                run_val, run_len = bit, 1
                bit_i += 1
                continue
            raw.append(bit)
            if bit == run_val:
                run_len += 1
            else:
                run_val, run_len = bit, 1
            bit_i += 1
            if len(raw) >= 14:
                ide = raw[13]
                header = 19 if ide == 0 else 39
                if len(raw) >= header:
                    dlc_off = header - 4
                    dlc = (raw[dlc_off] << 3) | (raw[dlc_off + 1] << 2) | (raw[dlc_off + 2] << 1) | raw[dlc_off + 3]
                    if dlc > 8:
                        form_error = True
                        break
                    need = header + dlc * 8 + 15
                    if len(raw) >= need:
                        break
        if stuff_error or form_error or len(raw) < 19:
            # Ignore tail noise after a good frame; record a real fault only
            # when this start looked like a frame and then broke.
            if (stuff_error or form_error) and not frames:
                kind = "stuff" if stuff_error else "form"
                errors.append({"kind": kind, "sample": int(start), "t": float(t[start])})
            idx = start + 1
            continue
        ide = raw[13]
        if ide == 0:
            arb = 0
            for bit in raw[1:12]:
                arb = (arb << 1) | bit
            dlc_off = 15
            ext = False
        else:
            if len(raw) < 39:
                idx = start + 1
                continue
            arb = 0
            for bit in raw[1:12] + raw[14:32]:
                arb = (arb << 1) | bit
            dlc_off = 35
            ext = True
        if dlc_off + 3 >= len(raw):
            idx = start + 1
            continue
        dlc = (raw[dlc_off] << 3) | (raw[dlc_off + 1] << 2) | (raw[dlc_off + 2] << 1) | raw[dlc_off + 3]
        data = []
        data_off = dlc_off + 4
        if dlc > 8 or data_off + dlc * 8 + 15 > len(raw):
            idx = start + 1
            continue
        for byte_i in range(min(dlc, 8)):
            val = 0
            for bit_i in range(8):
                val = (val << 1) | raw[data_off + byte_i * 8 + bit_i]
            data.append(val)
        crc_off = data_off + min(dlc, 8) * 8
        if crc_off + 15 > len(raw):
            idx = start + 1
            continue
        rx_crc = 0
        for bit in raw[crc_off:crc_off + 15]:
            rx_crc = (rx_crc << 1) | bit
        calc = crc15(raw[:crc_off])
        crc_ok = rx_crc == calc
        if not crc_ok:
            errors.append({"kind": "crc", "sample": int(start), "t": float(t[start])})
            idx = start + 1
            continue
        end_bit = bit_i + 10
        end = min(n - 1, start + int(round(end_bit * (bit_t / dt))))
        frames.append({
            "t_start": float(t[start]),
            "t_end": float(t[end]),
            "start": int(start),
            "end": int(end),
            "baud": baud,
            "id": arb,
            "extended": ext,
            "dlc": dlc,
            "data": data,
            "crc_ok": crc_ok,
            "ide": int(ide),
        })
        idx = end + 1
    return frames, baud, errors


def measure_can(can_h, can_l, sample_rate):
    h = np.asarray(can_h, dtype=np.float64).reshape(-1)
    if can_l is None:
        l = np.full_like(h, 2.5)
        diff = h
    else:
        l = np.asarray(can_l, dtype=np.float64).reshape(-1)
        n = min(len(h), len(l))
        h, l = h[:n], l[:n]
        diff = h - l
    rec_h = float(np.median(h[np.abs(h - 2.5) < 0.35])) if np.any(np.abs(h - 2.5) < 0.35) else float(np.median(h))
    dom_h = float(np.percentile(h, 90))
    rec_l = float(np.median(l[np.abs(l - 2.5) < 0.35])) if np.any(np.abs(l - 2.5) < 0.35) else float(np.median(l))
    dom_l = float(np.percentile(l, 10))
    diff_dom = float(np.percentile(diff, 90) if can_l is not None else np.percentile(h, 90) - 2.5)
    # Rise/fall on CAN-H around mid level.
    mid = 3.0
    rise = None
    fall = None
    if sample_rate > 0 and len(h) > 4:
        above = h >= mid
        rise_idx = np.flatnonzero(~above[:-1] & above[1:])
        fall_idx = np.flatnonzero(above[:-1] & ~above[1:])
        dt = 1.0 / float(sample_rate)
        if len(rise_idx):
            rise = _edge_time(h, int(rise_idx[0]), 2.6, 3.4, dt)
        if len(fall_idx):
            fall = _edge_time(h, int(fall_idx[0]), 3.4, 2.6, dt)
    return {
        "recessive_h": rec_h,
        "dominant_h": dom_h,
        "recessive_l": rec_l,
        "dominant_l": dom_l,
        "diff_v": diff_dom,
        "rise_s": rise,
        "fall_s": fall,
    }


def _edge_time(y, start, v0, v1, dt):
    lo, hi = (v0, v1) if v1 > v0 else (v1, v0)
    i0 = start
    while i0 > 0 and ((y[i0] > lo) if v1 > v0 else (y[i0] < hi)):
        i0 -= 1
    i1 = start
    while i1 < len(y) - 1 and ((y[i1] < hi) if v1 > v0 else (y[i1] > lo)):
        i1 += 1
    return max(i1 - i0, 1) * dt


def annotations_for_frames(frames, sample_rate):
    marks = []
    for frame in frames:
        start = int(frame["start"])
        end = int(frame["end"])
        span = max(end - start, 1)
        # Coarse field marks across the frame span.
        parts = (
            ("SOF", 0.00, 0.04),
            ("ID", 0.04, 0.28),
            ("DLC", 0.28, 0.36),
            ("DATA", 0.36, 0.70),
            ("CRC", 0.70, 0.84),
            ("ACK", 0.84, 0.90),
            ("EOF", 0.90, 1.00),
        )
        ident = f"0x{frame['id']:08X}" if frame.get("extended") else f"0x{frame['id']:03X}"
        for name, a, b in parts:
            label = name
            if name == "ID":
                label = f"ID {ident}"
            elif name == "DLC":
                label = f"DLC {frame['dlc']}"
            elif name == "DATA":
                label = "DATA " + " ".join(f"{byte:02X}" for byte in frame.get("data") or [])
            marks.append({
                "label": label,
                "field": name,
                "start": start + int(a * span),
                "end": start + int(b * span),
                "color": FIELD_COLORS[name],
            })
    return marks


def mask_test(diff, sample_rate, baud, threshold=0.35):
    y = np.asarray(diff, dtype=np.float64).reshape(-1)
    if baud is None or sample_rate <= 0 or len(y) < 16:
        return {"verdict": "unknown", "violations": [], "mask": None}
    bit_n = max(int(round(sample_rate / float(baud))), 4)
    # Build a good-bit eye from the first clean dominant pulse.
    dom = y > (0.9 if float(np.median(np.abs(y))) < 1.2 else 2.9)
    edges = np.flatnonzero(np.diff(dom.astype(np.int8)) == 1)
    if len(edges) == 0:
        return {"verdict": "unknown", "violations": [], "mask": None}
    start = int(edges[0])
    end = min(len(y), start + bit_n)
    good = y[start:end]
    if len(good) < bit_n:
        good = np.pad(good, (0, bit_n - len(good)), mode="edge")
    hi = good + threshold
    lo = good - threshold
    violations = []
    # Slide the mask across later dominant bits of similar width.
    for edge in edges[1:8]:
        seg = y[edge:edge + bit_n]
        if len(seg) < bit_n:
            break
        bad = np.flatnonzero((seg > hi) | (seg < lo))
        for rel in bad:
            violations.append(int(edge + rel))
    return {
        "verdict": "fail" if violations else "pass",
        "violations": violations,
        "mask": {"high": hi.tolist(), "low": lo.tolist(), "start": start, "bit_samples": bit_n},
    }


class Plugin:
    def __init__(self, manifest):
        self.manifest = manifest or {}

    def process(self, capture, options=None):
        options = options or {}
        rate = float(capture.get("sample_rate_hz") or 0.0)
        can_h, can_l, diff = _pick_waves(capture, options)
        if diff is None or rate <= 0:
            return {
                "verdict": "unknown",
                "messages": ["Need at least one CAN channel."],
                "measurements": [],
                "annotations": [],
                "frames": [],
                "errors": [],
            }
        t = np.arange(len(diff), dtype=np.float64) / rate
        frames, baud, errors = decode_frames(t, diff, baud=options.get("baud"))
        measures = measure_can(can_h, can_l, rate)
        mask = mask_test(diff, rate, baud or options.get("baud") or 500_000)
        measurements = [
            {"name": "Bit time", "value": None if not baud else 1.0 / float(baud), "unit": "s"},
            {"name": "CAN-H recessive", "value": measures["recessive_h"], "unit": "V"},
            {"name": "CAN-H dominant", "value": measures["dominant_h"], "unit": "V"},
            {"name": "CAN-L recessive", "value": measures["recessive_l"], "unit": "V"},
            {"name": "CAN-L dominant", "value": measures["dominant_l"], "unit": "V"},
            {"name": "Differential", "value": measures["diff_v"], "unit": "V"},
            {"name": "Rise time", "value": measures["rise_s"], "unit": "s"},
            {"name": "Fall time", "value": measures["fall_s"], "unit": "s"},
        ]
        messages = ["CAN-FD is future work. This plugin decodes classic CAN 2.0A/B only."]
        if not frames:
            messages.append("No classic CAN frame decoded.")
        verdict = "pass" if frames and all(frame["crc_ok"] for frame in frames) and not errors else (
            "fail" if errors or (frames and not all(frame["crc_ok"] for frame in frames)) else "unknown"
        )
        return {
            "verdict": verdict,
            "messages": messages,
            "measurements": measurements,
            "annotations": annotations_for_frames(frames, rate),
            "frames": frames,
            "errors": errors,
            "baud": baud,
            "mask": mask,
            "math_preset": {"name": "CAN-H − CAN-L", "op": "diff", "source_a": options.get("can_h") or "CH1", "source_b": options.get("can_l") or "CH2"},
            "can_fd": "future",
        }
