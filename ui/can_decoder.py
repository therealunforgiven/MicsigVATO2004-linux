import numpy as np

def _crc15_can(bits):
    crc = 0
    for b in bits:
        nxt = ((crc >> 14) & 1) ^ int(b)
        crc = ((crc << 1) & 0x7FFF)
        if nxt:
            crc ^= 0x4599
    return crc

def build_can_frame_bits(arb_id, payload_bytes):
    dlc = len(payload_bytes) & 0x0F
    raw = [0]  # SOF (dominant = 0)
    for i in range(10, -1, -1):
        raw.append((arb_id >> i) & 1)
    raw += [0, 0, 0]  # RTR=0, IDE=0, r0=0
    for i in range(3, -1, -1):
        raw.append((dlc >> i) & 1)
    for byte in payload_bytes[:8]:
        for i in range(7, -1, -1):
            raw.append((byte >> i) & 1)
    crc = _crc15_can(raw)
    for i in range(14, -1, -1):
        raw.append((crc >> i) & 1)
    # Apply CAN bit-stuffing through end of CRC
    stuffed = []
    run_val, run_len = None, 0
    for b in raw:
        stuffed.append(b)
        if b == run_val:
            run_len += 1
            if run_len == 5:
                stuffed.append(1 - b)
                run_val, run_len = 1 - b, 1
        else:
            run_val, run_len = b, 1
    # CRC delim (1), ACK slot (0 dominant), ACK delim (1), 7x EOF (1)
    stuffed += [1, 0, 1] + [1] * 7
    return stuffed

def decode_can_trace(t, y, is_diff=True, baud=None):
    if len(y) < 64 or len(t) < 2:
        return []
    dt = float(t[1] - t[0])
    if dt <= 0:
        return []
    thresh = 0.90 if is_diff else 3.00
    dom = (y > thresh).astype(np.uint8)
    edges = np.where(np.diff(dom) != 0)[0]
    if len(edges) < 6:
        return []
    runs = np.diff(edges) * dt
    valid_runs = runs[(runs >= 1.5e-6) & (runs <= 12e-6)]
    if len(valid_runs) == 0:
        return []
    bit_t_est = float(np.percentile(valid_runs, 15))
    # Snap to standard automotive baud rates (500k, 250k, 125k) unless forced.
    candidates = [(500_000, 2.0e-6), (250_000, 4.0e-6), (125_000, 8.0e-6)]
    if baud:
        baud = int(baud)
        bit_t = 1.0 / float(baud)
    else:
        baud, bit_t = min(candidates, key=lambda c: abs(c[1] - bit_t_est))
        if abs(bit_t - bit_t_est) > 0.45 * bit_t:
            return []

    frames = []
    idx = 0
    n = len(dom)
    while idx < n - 45:
        # Look for idle recessive (dom==0) -> SOF dominant (dom==1)
        if dom[idx] == 1 and (idx == 0 or dom[idx - 1] == 0):
            start_t = float(t[idx])
            # SOF is dominant (logic 0) and is part of the destuffed frame.
            # The sampler below starts at the next bit, so SOF has to be stored
            # up front. Leaving it out shifts the ID, DLC, and CRC by one bit.
            raw_bits = [0]
            run_val, run_len = 0, 1
            b_idx = 1
            ok_frame = False
            while b_idx < 160:
                s_pos = idx + int(round((b_idx + 0.5) * (bit_t / dt)))
                if s_pos >= n:
                    break
                bit = 0 if dom[s_pos] == 1 else 1
                if run_len == 5:
                    # Stuff bit must be opposite of run_val
                    if bit == run_val:
                        break
                    run_val, run_len = bit, 1
                    b_idx += 1
                    continue
                raw_bits.append(bit)
                if bit == run_val:
                    run_len += 1
                else:
                    run_val, run_len = bit, 1
                if len(raw_bits) >= 19:
                    dlc = (raw_bits[15] << 3) | (raw_bits[16] << 2) | (raw_bits[17] << 1) | raw_bits[18]
                    if dlc <= 8:
                        total_needed = 19 + dlc * 8 + 15
                        if len(raw_bits) == total_needed:
                            ok_frame = True
                            break
                    else:
                        break
                b_idx += 1
            if ok_frame:
                arb_id = 0
                for b in raw_bits[1:12]:
                    arb_id = (arb_id << 1) | b
                dlc = (raw_bits[15] << 3) | (raw_bits[16] << 2) | (raw_bits[17] << 1) | raw_bits[18]
                data_bytes = []
                for byte_i in range(dlc):
                    val = 0
                    off = 19 + byte_i * 8
                    for bit_i in range(8):
                        val = (val << 1) | raw_bits[off + bit_i]
                    data_bytes.append(val)
                rx_crc = 0
                crc_off = 19 + dlc * 8
                for bit_i in range(15):
                    rx_crc = (rx_crc << 1) | raw_bits[crc_off + bit_i]
                calc_crc = _crc15_can(raw_bits[:crc_off])
                end_pos = min(n - 1, idx + int(round((b_idx + 10) * (bit_t / dt))))
                frames.append({
                    "t_start": start_t,
                    "t_end": float(t[end_pos]),
                    "baud": baud,
                    "id": arb_id,
                    "dlc": dlc,
                    "data": data_bytes,
                    "crc_ok": (rx_crc == calc_crc),
                })
                idx = end_pos + 1
                continue
        idx += 1
    return frames
