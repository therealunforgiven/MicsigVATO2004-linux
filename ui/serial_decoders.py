import numpy as np

def build_lin_frame_bits(lin_id, data_bytes, enhanced_cs=True):
    # Break: 13 dominant bits (0) + 1 recessive delimiter (1)
    bits = [0] * 13 + [1]
    def _uart_byte(val):
        b = [0]  # Start bit (0)
        for i in range(8):
            b.append((val >> i) & 1)
        b.append(1)  # Stop bit (1)
        return b

    # Sync byte 0x55
    bits += _uart_byte(0x55)
    # Protected ID (PID)
    id6 = lin_id & 0x3F
    p0 = ((id6 >> 0) ^ (id6 >> 1) ^ (id6 >> 2) ^ (id6 >> 4)) & 1
    p1 = (~((id6 >> 1) ^ (id6 >> 3) ^ (id6 >> 4) ^ (id6 >> 5))) & 1
    pid = id6 | (p0 << 6) | (p1 << 7)
    bits += _uart_byte(pid)

    cs_sum = pid if enhanced_cs else 0
    for d in data_bytes[:8]:
        bits += _uart_byte(d & 0xFF)
        cs_sum += (d & 0xFF)
        if cs_sum >= 256:
            cs_sum = (cs_sum & 0xFF) + 1
    checksum = (~cs_sum) & 0xFF
    bits += _uart_byte(checksum)
    bits += [1] * 8  # Inter-frame idle
    return bits

def _sample_uart_byte(high, start_idx, bit_samples):
    n = len(high)
    if start_idx + int(round(9.5 * bit_samples)) >= n:
        return None
    # Verify start bit is low (0) and stop bit is high (1)
    if high[start_idx + int(round(0.5 * bit_samples))] != 0:
        return None
    if high[start_idx + int(round(9.5 * bit_samples))] != 1:
        return None
    val = 0
    for i in range(8):
        bit = int(high[start_idx + int(round((1.5 + i) * bit_samples))])
        val |= (bit << i)
    return val

def decode_lin_trace(t, y, baud=None):
    if len(y) < 128 or len(t) < 2:
        return []
    dt = float(t[1] - t[0])
    if dt <= 0:
        return []
    vmin, vmax = float(np.percentile(y, 5)), float(np.percentile(y, 95))
    if (vmax - vmin) < 2.0:
        return []
    thresh = 0.5 * (vmax + vmin)
    high = (y > thresh).astype(np.uint8)
    n = len(high)

    frames = []
    idx = 1
    while idx < n - 100:
        # Look for falling edge into dominant LIN Break
        if high[idx - 1] == 1 and high[idx] == 0:
            # Find rising edge at end of Break
            rise_arr = np.where(high[idx:] == 1)[0]
            if len(rise_arr) == 0:
                break
            brk_len = int(rise_arr[0])
            brk_t = brk_len * dt
            # Break is 11-16 bits at 9600..19200 bps (~570 us to 1.7 ms)
            if 480e-6 <= brk_t <= 2.2e-3:
                sync_start_search = idx + brk_len
                fall_arr = np.where(high[sync_start_search:] == 0)[0]
                if len(fall_arr) > 0:
                    sync_start = sync_start_search + int(fall_arr[0])
                    # Measure bit period from Sync 0x55 (Start=0, b0=1, b1=0, b2=1, b3=0, b4=1, b5=0, b6=1, b7=0, Stop=1 -> 9 edges spanning 9 bits)
                    edges = np.where(np.diff(high[sync_start:min(n, sync_start + int(2.5e-3 / dt))]) != 0)[0]
                    if len(edges) >= 8:
                        bit_samples = float(edges[7]) / 8.0
                        baud_est = 1.0 / (bit_samples * dt)
                        if baud:
                            baud = int(baud)
                        else:
                            baud = min([19200, 10400, 9600], key=lambda b: abs(b - baud_est))
                        bit_samples = (1.0 / baud) / dt
                        sync_val = _sample_uart_byte(high, sync_start, bit_samples)
                        if sync_val == 0x55:
                            # Read PID and subsequent bytes
                            bytes_read = []
                            cur = sync_start + int(round(10.0 * bit_samples))
                            while cur + int(round(9.5 * bit_samples)) < n and len(bytes_read) < 10:
                                f_next = np.where(high[cur:min(n, cur + int(round(4.0 * bit_samples)))] == 0)[0]
                                if len(f_next) == 0:
                                    break
                                b_start = cur + int(f_next[0])
                                b_val = _sample_uart_byte(high, b_start, bit_samples)
                                if b_val is None:
                                    break
                                bytes_read.append((b_start, b_val))
                                cur = b_start + int(round(10.0 * bit_samples))
                            if len(bytes_read) >= 3:
                                pid = bytes_read[0][1]
                                lin_id = pid & 0x3F
                                data = [b[1] for b in bytes_read[1:-1]]
                                rx_cs = bytes_read[-1][1]
                                # Check both Enhanced (includes PID) and Classic checksum
                                s_enh = pid
                                s_cls = 0
                                for d in data:
                                    s_enh = (s_enh + d) if (s_enh + d) < 256 else ((s_enh + d) & 0xFF) + 1
                                    s_cls = (s_cls + d) if (s_cls + d) < 256 else ((s_cls + d) & 0xFF) + 1
                                cs_ok = (rx_cs == ((~s_enh) & 0xFF)) or (rx_cs == ((~s_cls) & 0xFF))
                                end_i = min(n - 1, cur)
                                frames.append({
                                    "t_start": float(t[idx]),
                                    "t_end": float(t[end_i]),
                                    "baud": baud,
                                    "id": lin_id,
                                    "pid": pid,
                                    "data": data,
                                    "cs_ok": cs_ok,
                                })
                                idx = end_i + 1
                                continue
        idx += 1
    return frames

def decode_uart_trace(t, y, baud=None):
    if len(y) < 64 or len(t) < 2:
        return []
    dt = float(t[1] - t[0])
    if dt <= 0:
        return []
    vmin, vmax = float(np.percentile(y, 5)), float(np.percentile(y, 95))
    if (vmax - vmin) < 1.0:
        return []
    thresh = 0.5 * (vmax + vmin)
    high = (y > thresh).astype(np.uint8)
    edges = np.where(np.diff(high) != 0)[0]
    if len(edges) < 4:
        return []
    runs = np.diff(edges) * dt
    valid_runs = runs[(runs >= 6e-6) & (runs <= 120e-6)]
    if len(valid_runs) == 0:
        return []
    bit_t_est = float(np.percentile(valid_runs, 15))
    bauds = [115200, 57600, 38400, 19200, 9600]
    if baud:
        baud = int(baud)
    else:
        baud = min(bauds, key=lambda b: abs((1.0 / b) - bit_t_est))
    bit_samples = (1.0 / baud) / dt

    bytes_out = []
    idx = 1
    n = len(high)
    while idx + int(round(9.5 * bit_samples)) < n:
        if high[idx - 1] == 1 and high[idx] == 0:
            val = _sample_uart_byte(high, idx, bit_samples)
            if val is not None:
                ch = chr(val) if 32 <= val <= 126 else "."
                bytes_out.append({
                    "t_start": float(t[idx]),
                    "baud": baud,
                    "val": val,
                    "ascii": ch,
                })
                idx += int(round(9.5 * bit_samples))
                continue
        idx += 1
    return bytes_out
