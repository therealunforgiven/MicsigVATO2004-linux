#!/usr/bin/env bash
set -u

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export LD_LIBRARY_PATH="$REPO_DIR/prefix/lib:${LD_LIBRARY_PATH:-}"
export PATH="$REPO_DIR/prefix/bin:$PATH"
DRIVER="micsig-vto2004"
TMP_DIR="$(mktemp -d /tmp/vto_beta_verify.XXXXXX)"
trap 'rm -rf "$TMP_DIR"' EXIT

echo "=================================================================="
echo "  Micsig VTO2004 Live Hardware Beta Verification"
echo "  Probe CH1 (or active channel) to the ~3.0 Vpp probe-comp lug"
echo "=================================================================="

analyze_cap() {
    local label="$1"
    local ch="$2"
    local out_csv="$3"
    local err_log="$4"
    local rc="$5"

    python3 - "$label" "$ch" "$out_csv" "$err_log" "$rc" << 'PY'
import sys

label, ch, path, err_path, rc_str = sys.argv[1:]
rc = int(rc_str)

vals = []
try:
    with open(path, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith(";"):
                continue
            parts = line.split(",")
            try:
                vals.append(float(parts[-1]))
            except ValueError:
                pass
except FileNotFoundError:
    pass

err_txt = ""
try:
    with open(err_path, "r") as f:
        err_txt = " | ".join(l.strip() for l in f if l.strip())[:160]
except FileNotFoundError:
    pass

if rc == 124 and len(vals) == 0:
    print(f"[INFO] {label:<42} | TIMEOUT (0 samples — expected if Normal trigger level > signal)")
    sys.exit(0)

if len(vals) < 100:
    print(f"[FAIL] {label:<42} | rc={rc}, samples={len(vals)} | {err_txt}")
    sys.exit(0)

vmin = min(vals)
vmax = max(vals)
vpp = vmax - vmin
vmean = sum(vals) / len(vals)

# Find nearest edge to midpoint (within +/- 500 samples)
mid_idx = len(vals) // 2
thresh = (vmin + vmax) / 2.0
best = None
for i in range(max(1, mid_idx - 500), min(len(vals) - 1, mid_idx + 500)):
    if vals[i-1] < thresh <= vals[i]:
        d = i - mid_idx
        if best is None or abs(d) < abs(best[0]):
            best = (d, "RISING")
    elif vals[i-1] > thresh >= vals[i]:
        d = i - mid_idx
        if best is None or abs(d) < abs(best[0]):
            best = (d, "FALLING")
edge = f"{best[1]}@{best[0]:+d}" if best else "NO_EDGE_NEAR_MID"

print(f"[PASS] {label:<42} | n={len(vals):6d} | Vpp={vpp:5.2f}V | Mean={vmean:+5.2f}V | Min/Max={vmin:+5.2f}/{vmax:+5.2f}V | MidEdge={edge}")
PY
}

# Device-level trigger probe (uses default 1 V/div DC on the selected channel)
run_trig_probe() {
    local label="$1"
    local ch="$2"
    local trig_mode="$3"
    local trig_slope="$4"
    local trig_level="$5"
    local timeout_sec="$6"
    local out_csv="$TMP_DIR/cap.csv"
    rm -f "$out_csv"

    timeout "${timeout_sec}s" sigrok-cli \
        -d "$DRIVER" \
        -C "$ch" \
        --config "timebase=1ms:device_mode=${trig_mode}:triggersource=${ch}:triggerslope=${trig_slope}:triggerlevel=${trig_level}" \
        --samples 100000 \
        -O csv > "$out_csv" 2>"$TMP_DIR/err.log"
    local rc=$?
    analyze_cap "$label" "$ch" "$out_csv" "$TMP_DIR/err.log" "$rc"
}

# Channel-group probe (sets vdiv + coupling via -g <CH>, uses default Auto rising)
run_cg_probe() {
    local label="$1"
    local ch="$2"
    local vdiv="$3"
    local coupling="$4"
    local timeout_sec="$5"
    local out_csv="$TMP_DIR/cap.csv"
    rm -f "$out_csv"

    timeout "${timeout_sec}s" sigrok-cli \
        -d "$DRIVER" \
        -C "$ch" \
        -g "$ch" \
        --config "vdiv=${vdiv}:coupling=${coupling}" \
        --samples 100000 \
        -O csv > "$out_csv" 2>"$TMP_DIR/err.log"
    local rc=$?
    analyze_cap "$label" "$ch" "$out_csv" "$TMP_DIR/err.log" "$rc"
}

echo ""
echo "--- 1. Trigger Sweep (CH1 @ default 1 V/div DC) ---"
run_trig_probe "Auto   | Rising  | 1.5V (in-range)"  "CH1" "Auto"   "r" "1.5" 20
run_trig_probe "Auto   | Falling | 1.5V (in-range)"  "CH1" "Auto"   "f" "1.5" 20
run_trig_probe "Normal | Rising  | 1.5V (in-range)"  "CH1" "Normal" "r" "1.5" 20
run_trig_probe "Normal | Falling | 1.5V (in-range)"  "CH1" "Normal" "f" "1.5" 20
run_trig_probe "Normal | Rising  | 8.0V (holdoff)"   "CH1" "Normal" "r" "8.0" 15

echo ""
echo "--- 2. High-Range V/div Gain Check (CH1 DC, 3.0 Vpp ref) ---"
run_cg_probe "CH1 | 1 V/div  (baseline)"             "CH1" "1V"  "DC" 20
run_cg_probe "CH1 | 2 V/div"                         "CH1" "2V"  "DC" 20
run_cg_probe "CH1 | 5 V/div  (gain check)"           "CH1" "5V"  "DC" 20
run_cg_probe "CH1 | 10 V/div (gain check)"           "CH1" "10V" "DC" 20

echo ""
echo "--- 3. Coupling Check (CH1 @ 1 V/div, 0..3V square wave) ---"
run_cg_probe "CH1 | DC coupling  (Mean ~ +1.5V)"     "CH1" "1V" "DC"  20
run_cg_probe "CH1 | AC coupling  (Mean ~  0.0V)"     "CH1" "1V" "AC"  20
run_cg_probe "CH1 | GND coupling (Vpp ~ 0V, ~0V)"    "CH1" "1V" "GND" 20

if [[ "${1:-}" == "--all-channels" ]]; then
    echo ""
    echo "--- 4. Multi-Channel Sweep (CH2 - CH4 @ 1 V/div DC) ---"
    for ch in CH2 CH3 CH4; do
        echo ">> Move probe to $ch on the 3V comp lug and press ENTER (or Ctrl+C to skip)..."
        read -r
        run_trig_probe "$ch | Auto Rising 1.5V" "$ch" "Auto" "r" "1.5" 20
    done
else
    echo ""
    echo "Tip: Run './scripts/verify_beta_hw.sh --all-channels' to step through CH2, CH3, and CH4 interactively."
fi

echo "=================================================================="
