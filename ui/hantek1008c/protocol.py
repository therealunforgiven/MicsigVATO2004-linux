"""Hantek 1008C USB command packing.

Public protocol facts used here: VID:PID 0783:5725, bulk IN 0x81, bulk OUT 0x02,
64-byte packets, one command then one reply, F3 keep-alive, and the documented
init / capture opcodes. This module only builds payloads; it does not open USB.
"""

from __future__ import annotations

VID = 0x0783
PID = 0x5725
EP_IN = 0x81
EP_OUT = 0x02
PACKET = 64
KEEPALIVE_S = 0.8
HARDWARE_TIMEOUT_S = 7.0
GAIN_SETTLE_S = 0.213
AUTO_FORCE_S = 0.050
ADC_MAX = 4095
ADC_ZERO = 2048
TOTAL_SAMPLES = 4000
AGGREGATE_RATE = 2_400_000.0
DESKEW_HZ = 2_400_000.0

# A2 hardware ranges. Nominal volts per ADC count on a ±full-scale span.
RANGE_NARROW = 0x01
RANGE_MEDIUM = 0x02
RANGE_WIDE = 0x03
RANGE_VOLTS_PER_COUNT = {
    RANGE_NARROW: 0.0002,
    RANGE_MEDIUM: 0.00125,
    RANGE_WIDE: 0.01,
}
RANGE_FULL_SCALE = {
    RANGE_NARROW: 0.5,
    RANGE_MEDIUM: 2.5,
    RANGE_WIDE: 20.0,
}

# Fastest per-channel rates for physical widths 1 / 2 / 4 / 6 / 8.
WIDTH_RATES = {
    1: 2_400_000.0,
    2: 1_200_000.0,
    4: 600_000.0,
    6: 400_000.0,
    8: 300_000.0,
}

INIT_SEQUENCE = (
    bytes([0xB0]),
    bytes([0xF3]),
    bytes.fromhex("B9 01 BF 04 00 00"),
    bytes.fromhex("B7 00"),
    bytes.fromhex("BB 08 00"),
    bytes([0xB5]),
    bytes([0xB6]),
    bytes([0xE5]),
    bytes([0xF7]),
    bytes([0xF8]),
    bytes([0xFA]),
    bytes([0xF5]),
    bytes.fromhex("A0 08"),
    bytes.fromhex("AA 01 01 01 01 01 01 01 01"),
    bytes.fromhex("A3 11"),
    bytes.fromhex("C1 00 00"),
    bytes.fromhex("A7 00 00"),
    bytes.fromhex("AC 01 F4 00 09 C5 00 09 C5"),
)

# Commands whose reply is a raw payload rather than an echo of the opcode.
RAW_REPLY = {0xB5, 0xB6, 0xE5, 0xF7, 0xF8, 0xFA, 0xC6, 0xA6}


def physical_width(enabled_count):
    """Pad an odd enabled count greater than 1 onto 1 / 2 / 4 / 6 / 8 lanes."""
    n = int(enabled_count)
    if n <= 1:
        return 1
    if n <= 2:
        return 2
    if n <= 4:
        return 4
    if n <= 6:
        return 6
    return 8


def samples_per_channel(enabled_count):
    return TOTAL_SAMPLES // physical_width(enabled_count)


def max_rate_for_width(width):
    return float(WIDTH_RATES.get(int(width), WIDTH_RATES[8]))


def a3_id_for_ns_per_div(ns_per_div):
    """Map a 1-2-5 ns/div step onto the A3 timebase index."""
    ns = max(1, int(ns_per_div))
    # Snap to the nearest 1-2-5 step so the hardware accepts the index.
    exp = 0
    value = float(ns)
    while value >= 10.0 and exp < 8:
        value /= 10.0
        exp += 1
    if value < 1.5:
        digit, mant = 0, 1
    elif value < 3.5:
        digit, mant = 1, 2
    else:
        digit, mant = 2, 5
    snapped = mant * (10 ** exp)
    # Rebuild the index from the snapped value.
    exp = 0
    mant = snapped
    while mant >= 10:
        mant //= 10
        exp += 1
    digit = {1: 0, 2: 1, 5: 2}.get(mant, 0)
    return min(25, digit + exp * 3), snapped


def timebase_to_a3(timebase_label):
    text = str(timebase_label or "1ms").strip().lower().replace("/div", "").replace(" ", "")
    scale = 1e6  # default 1 ms -> ns
    if text.endswith("us"):
        scale = 1e3
        text = text[:-2]
    elif text.endswith("ms"):
        scale = 1e6
        text = text[:-2]
    elif text.endswith("ns"):
        scale = 1.0
        text = text[:-2]
    elif text.endswith("s"):
        scale = 1e9
        text = text[:-1]
    try:
        value = float(text or "1")
    except ValueError:
        value = 1.0
        scale = 1e6
    ns = value * scale
    return a3_id_for_ns_per_div(ns)


def family_rate(enabled_count):
    """Fastest per-channel rate for the padded physical width."""
    return max_rate_for_width(physical_width(enabled_count))


def rate_for_timebase(timebase_label, width, samples=None):
    """Per-channel rate that fills about ten divisions, capped by the family max."""
    _a3, ns = timebase_to_a3(timebase_label)
    span_s = max(ns * 10.0 * 1e-9, 1e-12)
    n = int(samples) if samples else (TOTAL_SAMPLES // max(int(width), 1))
    needed = n / span_s
    fastest = max_rate_for_width(width)
    return float(min(fastest, max(needed, fastest / 1000.0)))


def rate_for_a3(a3_id, width):
    """Per-channel sample rate for an A3 index and physical lane width."""
    idx = max(0, min(25, int(a3_id)))
    digit = (1, 2, 5)[idx % 3]
    ns = digit * (10 ** (idx // 3))
    # Convert ns/div back into a timebase label the rate helper understands.
    if ns < 1000:
        label = f"{ns}ns"
    elif ns < 1_000_000:
        label = f"{ns / 1000.0:g}us"
    else:
        label = f"{ns / 1_000_000.0:g}ms"
    return rate_for_timebase(label, width)


def choose_a3_for_timebase(timebase_label, width):
    a3_id, ns = timebase_to_a3(timebase_label)
    rate = rate_for_timebase(timebase_label, width)
    return a3_id, ns, rate


def ac_payload(samples_per_ch, rate_hz):
    """Position / window bytes. Defaults match the public 8-channel init window."""
    count = max(1, int(samples_per_ch))
    # The trailing 24-bit fields track the programmed rate family.
    timing = max(1, int(round(2_500_000.0 / max(float(rate_hz), 1.0) * 500.0)))
    timing = min(timing, 0xFFFFFF)
    return (
        count.to_bytes(2, "big")
        + timing.to_bytes(3, "big")
        + timing.to_bytes(3, "big")
    )


def default_ac_payload():
    return bytes.fromhex("01 F4 00 09 C5 00 09 C5")


def channel_enable_payloads(enabled):
    flags = [bool(x) for x in list(enabled)[:8]]
    while len(flags) < 8:
        flags.append(False)
    if not any(flags):
        flags[0] = True
    count = sum(1 for flag in flags if flag)
    mask = bytes(0x01 if flag else 0x00 for flag in flags)
    return bytes([0xA0, count]), bytes([0xAA]) + mask, flags, count


def range_for_vdiv(vdiv_label):
    text = str(vdiv_label or "1V").strip()
    table = {
        "5mV": RANGE_NARROW, "10mV": RANGE_NARROW, "20mV": RANGE_NARROW, "50mV": RANGE_NARROW,
        "100mV": RANGE_MEDIUM, "200mV": RANGE_MEDIUM, "500mV": RANGE_MEDIUM,
        "1V": RANGE_WIDE, "2V": RANGE_WIDE, "5V": RANGE_WIDE, "10V": RANGE_WIDE,
    }
    return table.get(text, RANGE_WIDE)


def a2_payload(ranges):
    values = [int(v) if int(v) in RANGE_VOLTS_PER_COUNT else RANGE_WIDE for v in list(ranges)[:8]]
    while len(values) < 8:
        values.append(RANGE_WIDE)
    return bytes([0xA2] + values), values


def c1_payload(source, slope):
    text = str(source or "CH1")
    index = 0
    if text.startswith("CH") and text[2:].isdigit():
        index = max(0, min(7, int(text[2:]) - 1))
    slope_id = 1 if str(slope).lower().startswith("f") else 0
    return bytes([0xC1, index, slope_id]), index, slope_id


def volts_to_trigger_code(volts, range_id, zero=ADC_ZERO, gain=1.0):
    vpc = RANGE_VOLTS_PER_COUNT.get(int(range_id), 0.01) * max(float(gain), 1e-9)
    code = int(round(float(zero) + float(volts) / vpc))
    return max(0, min(ADC_MAX, code))


def ab_payload(code):
    value = max(0, min(ADC_MAX, int(code)))
    return bytes([0xAB]) + value.to_bytes(2, "big")


def parse_c6_length(reply):
    data = bytes(reply or b"")
    if len(data) >= 3 and data[0] == 0xC6:
        data = data[1:]
    if len(data) < 2:
        return 0
    return int.from_bytes(data[:2], "big")


def parse_a5_status(reply):
    data = bytes(reply or b"")
    if not data:
        return -1
    if data[0] == 0xA5 and len(data) > 1:
        return int(data[1])
    return int(data[0])


def packets_for_size(size):
    size = max(0, int(size))
    if size == 0:
        return 0
    return (size + PACKET - 1) // PACKET
