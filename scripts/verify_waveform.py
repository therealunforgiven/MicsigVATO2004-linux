#!/usr/bin/env python3
import sys
import numpy as np

def verify(path):
    data = np.load(path, allow_pickle=False)
    if "t" not in data or "y" not in data:
        print(f"FAIL: {path} missing 't' or 'y' arrays.")
        return False
    t, y = data["t"], data["y"]
    if len(t) < 64 or len(t) != len(y):
        print(f"FAIL: {path} invalid array lengths ({len(t)} vs {len(y)}).")
        return False
    if not (np.all(np.isfinite(t)) and np.all(np.isfinite(y))):
        print(f"FAIL: {path} contains NaN or Inf values.")
        return False
    span_ms = (float(t[-1]) - float(t[0])) * 1000.0
    vpp = float(np.percentile(y, 95) - np.percentile(y, 5))
    title = str(data["title"]) if "title" in data else "(no title)"
    print(f"PASS: {path}")
    print(f"  Title   : {title}")
    print(f"  Samples : {len(y)} | Window: {span_ms:.2f} ms | Vpp: {vpp:.2f}")
    return True

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python3 scripts/verify_waveform.py <file.npz>")
        sys.exit(1)
    ok = all(verify(p) for p in sys.argv[1:])
    sys.exit(0 if ok else 1)
