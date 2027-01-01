"""Battery, starting, and charging analysis from voltage and current traces."""

from __future__ import annotations

import numpy as np

DEFAULT_SETUP = {
    "battery_type": "Flooded",
    "rated_cca": 600.0,
    "cca_unit": "SAE",
    "temp_c": 25.0,
    "system_v": 12.0,
    "clamp_a": 600.0,
    "cylinders": 4,
    "customer": "",
    "vehicle": "",
    "branding": True,
}

# Lead-acid resting voltage to state of charge, 12 V, near 25 C.
SOC_CURVES = {
    "Flooded": ((12.66, 100), (12.45, 75), (12.24, 50), (12.06, 25), (11.89, 0)),
    "AGM": ((12.80, 100), (12.60, 75), (12.40, 50), (12.20, 25), (12.00, 0)),
    "EFB": ((12.70, 100), (12.50, 75), (12.30, 50), (12.10, 25), (11.95, 0)),
    "Gel": ((12.85, 100), (12.65, 75), (12.35, 50), (12.15, 25), (12.00, 0)),
    "Lithium": ((13.30, 100), (13.10, 75), (12.90, 50), (12.80, 25), (12.50, 0)),
}


def _arr(phase, key):
    return np.asarray((phase or {}).get(key, []), dtype=np.float64).reshape(-1)


def _scale(system_v):
    return 2.0 if float(system_v) >= 20 else 1.0


def compensate_voltage(voltage, temp_c, battery_type, system_v):
    coeff = 0.002 if battery_type == "Lithium" else 0.006
    return float(voltage) + coeff * (25.0 - float(temp_c)) * _scale(system_v)


def state_of_charge(voltage_12, battery_type):
    curve = SOC_CURVES.get(battery_type) or SOC_CURVES["Flooded"]
    if voltage_12 >= curve[0][0]:
        return 100.0
    if voltage_12 <= curve[-1][0]:
        return 0.0
    for (v_hi, s_hi), (v_lo, s_lo) in zip(curve, curve[1:]):
        if v_lo <= voltage_12 <= v_hi:
            frac = (voltage_12 - v_lo) / max(v_hi - v_lo, 1e-9)
            return float(s_lo + frac * (s_hi - s_lo))
    return 0.0


def _status_rank(status):
    return {"pass": 0, "warn": 1, "fail": 2, "info": 0}.get(status, 1)


def _worst(statuses):
    worst = "pass"
    for status in statuses:
        if _status_rank(status) > _status_rank(worst):
            worst = status
    return worst


def analyze_rest(phase, setup):
    v = _arr(phase, "v")
    if len(v) < 4:
        return None
    return float(np.median(v))


def analyze_crank(phase, setup):
    v = _arr(phase, "v")
    i = _arr(phase, "i")
    t = _arr(phase, "t")
    rate = float((phase or {}).get("rate") or 0.0)
    if len(v) < 8 or len(i) < 8:
        return None
    n = min(len(v), len(i), len(t) if len(t) else len(v))
    v, i = v[:n], i[:n]
    if len(t) < n:
        t = np.arange(n) / max(rate, 1.0)
    else:
        t = t[:n]
    abs_i = np.abs(i)
    peak_idx = int(np.argmax(abs_i))
    peak_a = float(abs_i[peak_idx])
    thresh = max(0.25 * peak_a, 20.0)
    cranking = abs_i >= thresh
    if not np.any(cranking):
        return None
    idx = np.flatnonzero(cranking)
    start, stop = int(idx[0]), int(idx[-1])
    lowest_idx = start + int(np.argmin(v[start:stop + 1]))
    lowest_v = float(v[lowest_idx])
    avg_a = float(np.mean(abs_i[start:stop + 1]))
    crank_time = float(t[stop] - t[start])
    # Resistance from the unloaded sample just before current leaves rest,
    # to the first inrush peak. Using the threshold crossing is too late:
    # voltage has already sagged by then.
    quiet = np.flatnonzero(abs_i[: max(peak_idx, 1)] < max(0.08 * peak_a, 5.0))
    pre = int(quiet[-1]) if len(quiet) else max(start - 1, 0)
    step_i = max(float(abs_i[peak_idx] - abs_i[pre]), 1.0)
    step_v = float(v[pre] - v[peak_idx])
    resistance = abs(step_v) / step_i
    rpm = None
    balance = None
    humps = _ripple_humps(abs_i[start:stop + 1], rate)
    cylinders = int(setup.get("cylinders") or 0)
    if humps is not None and cylinders >= 2 and crank_time > 0.2:
        hump_count, heights = humps
        rpm = (hump_count / crank_time) * 60.0 * 2.0 / cylinders
        if len(heights) >= cylinders:
            balance = float(100.0 * np.min(heights) / max(np.max(heights), 1e-6))
    return {
        "lowest_v": lowest_v,
        "lowest_idx": lowest_idx,
        "peak_a": peak_a,
        "peak_idx": peak_idx,
        "avg_a": avg_a,
        "crank_time": crank_time,
        "resistance": resistance,
        "rpm": rpm,
        "balance": balance,
        "start": start,
        "stop": stop,
    }


def _ripple_humps(current, rate):
    if rate <= 0 or len(current) < 16:
        return None
    y = np.asarray(current, dtype=np.float64)
    if float(np.std(y)) < 2.0:
        return None
    # Local maxima of the cranking current are the compression humps.
    peaks = np.flatnonzero((y[1:-1] > y[:-2]) & (y[1:-1] >= y[2:])) + 1
    if len(peaks) < 3:
        return None
    heights = [float(y[p]) for p in peaks]
    return len(peaks), heights


def analyze_charge(phase):
    v = _arr(phase, "v")
    i = _arr(phase, "i")
    if len(v) < 8:
        return None
    mean_v = float(np.mean(v))
    ripple = float(np.max(v) - np.min(v))
    mean_i = float(np.mean(np.abs(i))) if len(i) else 0.0
    return {"voltage": mean_v, "ripple_v": ripple, "current": mean_i}


def _row(section, parameter, value, comment, status):
    return {
        "section": section,
        "parameter": parameter,
        "value": value,
        "comment": comment,
        "status": status,
    }


def build_rows(setup, rest_v, crank, charge):
    system_v = float(setup.get("system_v") or 12.0)
    scale = _scale(system_v)
    btype = str(setup.get("battery_type") or "Flooded")
    rated = float(setup.get("rated_cca") or 0.0)
    temp_c = float(setup.get("temp_c") or 25.0)
    rows = []

    v_comp = None if rest_v is None else compensate_voltage(rest_v, temp_c, btype, system_v)
    soc = None if v_comp is None else state_of_charge(v_comp / scale, btype)
    if rest_v is None:
        rows.append(_row("Battery", "Initial voltage", "—", "No key-on capture yet.", "warn"))
        rows.append(_row("Battery", "State of charge", "—", "Needs a resting voltage.", "warn"))
    else:
        if soc >= 75:
            soc_status, soc_note = "pass", "Charge is high enough for a crank test."
        elif soc >= 40:
            soc_status, soc_note = "warn", "Battery is good but needs charging."
        else:
            soc_status, soc_note = "fail", "Battery is discharged. Charge it before judging CCA."
        rows.append(_row("Battery", "Initial voltage", f"{rest_v:.2f} V", "Key-on voltage, engine off, after surface charge is pulled.", "pass" if rest_v >= 12.2 * scale else "warn"))
        rows.append(_row("Battery", "State of charge", f"{soc:.0f} %", soc_note, soc_status))

    if crank is None:
        for name in ("Lowest voltage", "Voltage drop", "Maximum current", "Internal resistance", "Capacity / CCA", "Condition"):
            rows.append(_row("Battery", name, "—", "Needs a crank capture.", "warn"))
        rows.append(_row("Starter Motor", "Status", "—", "Needs a crank capture.", "warn"))
        rows.append(_row("Starter Motor", "Resistance", "—", "Needs a crank capture.", "warn"))
    else:
        low = crank["lowest_v"]
        drop = (rest_v - low) if rest_v is not None else None
        if low >= 9.6 * scale:
            low_status, low_note = "pass", "Cranking voltage stayed in the normal range."
        elif low >= 9.0 * scale:
            low_status, low_note = "warn", "Cranking voltage is low."
        else:
            low_status, low_note = "fail", "Cranking voltage fell too far."
        rows.append(_row("Battery", "Lowest voltage", f"{low:.2f} V", low_note, low_status))
        rows.append(_row(
            "Battery", "Voltage drop",
            "—" if drop is None else f"{drop:.2f} V",
            "Resting voltage minus lowest cranking voltage.",
            "pass" if drop is not None and drop < 3.2 * scale else "warn",
        ))
        rows.append(_row("Battery", "Maximum current", f"{crank['peak_a']:.0f} A", "Peak inrush at the start of crank.", "info"))
        r_mohm = crank["resistance"] * 1000.0
        healthy_r = 6.0 * (600.0 / max(rated, 1.0))
        if r_mohm <= healthy_r * 1.5:
            r_status, r_note = "pass", "Internal resistance looks normal for the rated CCA."
        elif r_mohm <= healthy_r * 2.5:
            r_status, r_note = "warn", "Internal resistance is higher than expected."
        else:
            r_status, r_note = "fail", "High internal resistance. The battery is weak."
        rows.append(_row("Battery", "Internal resistance", f"{r_mohm:.1f} mΩ", r_note, r_status))
        v_for_cca = v_comp if v_comp is not None else (rest_v or 12.6 * scale)
        avail = max(v_for_cca - 7.2 * scale, 0.1) / max(crank["resistance"], 1e-4)
        # Temperature: cold batteries deliver less. Simple linear derate below 25 C.
        if temp_c < 25 and btype != "Lithium":
            avail *= max(0.55, 1.0 - 0.01 * (25.0 - temp_c))
        pct = 100.0 * avail / rated if rated > 0 else 0.0
        if pct >= 80:
            cca_status = "pass"
        elif pct >= 60:
            cca_status = "warn"
        else:
            cca_status = "fail"
        unit = setup.get("cca_unit") or "SAE"
        rows.append(_row(
            "Battery", "Capacity / CCA",
            f"{avail:.0f} A",
            f"Capacity is {pct:.0f}% of rated {rated:.0f} {unit}. Estimate only, not a 30-second CCA bench test.",
            cca_status,
        ))
        condition = _worst([soc_status if rest_v is not None else "warn", low_status, r_status, cca_status])
        if rest_v is not None and soc is not None and soc < 40:
            condition = "fail"
            cond_note = "Battery is discharged."
        elif condition == "pass" and rest_v is not None and soc is not None and soc < 75:
            condition = "warn"
            cond_note = "Battery is good but needs charging."
        elif condition == "pass":
            cond_note = "Battery is good."
        elif r_status == "fail" or cca_status == "fail":
            cond_note = "Battery is weak."
        else:
            cond_note = "Battery needs attention."
        rows.append(_row("Battery", "Condition", condition.upper(), cond_note, condition))

        # Starter: high average draw relative to rated CCA.
        draw_limit = 0.45 * max(rated, 1.0) * scale
        if crank["avg_a"] > draw_limit:
            st_status, st_note = "fail", "Starter current is high. Possible dragging starter."
        else:
            st_status, st_note = "pass", "Starter draw looks normal."
        rows.append(_row("Starter Motor", "Status", st_status.upper(), st_note, st_status))
        # Starter circuit resistance from crank sag beyond battery IR is not separately known;
        # report the measured cranking resistance split note.
        rows.append(_row(
            "Starter Motor", "Resistance",
            f"{(drop / max(crank['avg_a'], 1.0)) * 1000.0:.1f} mΩ" if drop else "—",
            "Cranking voltage drop divided by average cranking current. Includes battery and cables.",
            "pass" if drop and (drop / max(crank["avg_a"], 1.0)) < 0.020 * scale else "warn",
        ))
        if crank.get("rpm"):
            rows.append(_row("Starter Motor", "Cranking RPM", f"{crank['rpm']:.0f} rpm", "Estimated from current ripple.", "info"))
        if crank.get("balance") is not None:
            bal = crank["balance"]
            rows.append(_row(
                "Starter Motor", "Relative compression",
                f"{bal:.0f} %",
                "Bonus estimate from ripple hump heights. Not a compression gauge.",
                "info",
            ))
        rows.append(_row("Starter Motor", "Cranking time", f"{crank['crank_time']:.2f} s", "Time current stayed above the crank threshold.", "info"))
        rows.append(_row("Starter Motor", "Average current", f"{crank['avg_a']:.0f} A", "Mean current while cranking.", "info"))

    if charge is None:
        for name in ("Status", "Voltage", "Ripple", "Current"):
            rows.append(_row("Charging Circuit", name, "—", "Needs a running capture.", "warn"))
    else:
        cv = charge["voltage"]
        ripple_mv = charge["ripple_v"] * 1000.0
        if 13.5 * scale <= cv <= 14.8 * scale:
            v_status, v_note = "pass", "Charging voltage is in the normal range."
        elif cv < 13.2 * scale:
            v_status, v_note = "fail", "Undercharging. Charging voltage is low."
        elif cv > 15.2 * scale:
            v_status, v_note = "fail", "Overcharging. Charging voltage is high."
        else:
            v_status, v_note = "warn", "Charging voltage is outside the usual idle range."
        if ripple_mv <= 100 * scale:
            rp_status, rp_note = "pass", "Ripple is normal."
        elif ripple_mv <= 300 * scale:
            rp_status, rp_note = "warn", f"Ripple is elevated: {ripple_mv:.0f} mV."
        else:
            rp_status, rp_note = "fail", f"Possible bad alternator diode: ripple {ripple_mv:.0f} mV."
        ch_status = _worst([v_status, rp_status])
        if ch_status == "pass":
            ch_note = "Charging circuit looks good."
        elif rp_status == "fail":
            ch_note = rp_note
        else:
            ch_note = v_note
        rows.append(_row("Charging Circuit", "Status", ch_status.upper(), ch_note, ch_status))
        rows.append(_row("Charging Circuit", "Voltage", f"{cv:.2f} V", v_note, v_status))
        rows.append(_row("Charging Circuit", "Ripple", f"{ripple_mv:.0f} mV", rp_note, rp_status))
        rows.append(_row("Charging Circuit", "Current", f"{charge['current']:.1f} A", "Average charging current.", "info"))
    return rows


def overall_verdict(rows):
    statuses = [row["status"] for row in rows if row["status"] in ("pass", "warn", "fail")]
    if not statuses:
        return "unknown"
    return _worst(statuses)


def report_html(setup, rows, verdict):
    brand = "Car Computer Electric LLC" if setup.get("branding", True) else ""
    lines = [
        "<html><head><meta charset='utf-8'><title>Battery Test</title>",
        "<style>body{font-family:sans-serif} td,th{border:1px solid #ccc;padding:4px 8px} .pass{color:green} .warn{color:#a60} .fail{color:#b00}</style>",
        "</head><body>",
        f"<h1>{brand}</h1>" if brand else "",
        "<h2>Battery, Starting &amp; Charging</h2>",
        f"<p>Customer: {setup.get('customer') or '—'} &nbsp; Vehicle: {setup.get('vehicle') or '—'}</p>",
        f"<p>Overall: <b>{verdict.upper()}</b></p>",
        "<table><tr><th>Section</th><th>Parameter</th><th>Value</th><th>Comment</th><th>Status</th></tr>",
    ]
    for row in rows:
        lines.append(
            f"<tr><td>{row['section']}</td><td>{row['parameter']}</td><td>{row['value']}</td>"
            f"<td>{row['comment']}</td><td class='{row['status']}'>{row['status']}</td></tr>"
        )
    lines.append("</table><p>Synthetic or live scope traces only. Not a certified CCA bench test.</p></body></html>")
    return "\n".join(lines)


def report_csv(setup, rows, verdict):
    out = ["section,parameter,value,comment,status"]
    out.append(f"Report,Overall,{verdict},,")
    out.append(f"Report,Customer,{setup.get('customer') or ''},,")
    out.append(f"Report,Vehicle,{setup.get('vehicle') or ''},,")
    for row in rows:
        def q(text):
            return '"' + str(text).replace('"', "'") + '"'
        out.append(",".join(q(row[k]) for k in ("section", "parameter", "value", "comment", "status")))
    return "\n".join(out) + "\n"


class Plugin:
    def __init__(self, manifest):
        self.manifest = manifest or {}

    def process(self, capture, options=None):
        options = options or {}
        setup = dict(DEFAULT_SETUP)
        setup.update(options.get("setup") or {})
        phases = options.get("phases") or {}
        # Pico sequence uses the key-on capture as the initial voltage.
        key_phase = phases.get("key_on") or phases.get("rest")
        rest_v = analyze_rest(key_phase, setup)
        crank = analyze_crank(phases.get("crank"), setup)
        charge = analyze_charge(phases.get("charge"))
        key_draw = None
        if key_phase is not None:
            current = _arr(key_phase, "i")
            if len(current):
                key_draw = float(np.mean(np.abs(current)))
        rows = build_rows(setup, rest_v, crank, charge)
        if key_draw is not None:
            rows.insert(2, _row(
                "Battery", "Key-on current", f"{key_draw:.1f} A",
                "Ignition-on draw with the engine off.",
                "pass" if key_draw < 40 else "warn",
            ))
        verdict = overall_verdict(rows)
        markers = {}
        if crank is not None:
            markers = {
                "lowest_v_index": crank["lowest_idx"],
                "peak_i_index": crank["peak_idx"],
            }
        return {
            "verdict": verdict,
            "rows": rows,
            "setup": setup,
            "markers": markers,
            "messages": [row["comment"] for row in rows if row["parameter"] in ("Condition", "Status")],
            "measurements": [
                {"name": row["parameter"], "value": row["value"], "unit": "", "comment": row["comment"]}
                for row in rows
            ],
            "annotations": [],
            "report_html": report_html(setup, rows, verdict),
            "report_csv": report_csv(setup, rows, verdict),
        }
