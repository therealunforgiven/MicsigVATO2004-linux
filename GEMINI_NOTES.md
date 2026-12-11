# Gemini Work Log (`gemini-work` off `main` @ `dc7f5f8`)

## Branch & Safety Status
- **Base `main` commit:** `dc7f5f8` (frozen; never committed to or force-pushed)
- **Active working branch:** `gemini-work`
- **Untouched reference directory:** `~/micsig-driver-test/`

---

## Commit 1: `7073145` — Calibrate `5 V/div` and `10 V/div` vertical gain scaling
- **Date:** 2026-12-11
- **Files modified:**
  - `src/hardware/micsig-vto2004/frame.h`
  - `src/hardware/micsig-vto2004/frame.c`
  - `src/hardware/micsig-vto2004/protocol.c`
  - `tests/test_frame.c`
- **Scaling math changed (`old -> new`) & rationale:**
  - `5 V/div` (`VTO_VDIV_5`) and `10 V/div` (`VTO_VDIV_10`) were absent from the Dec 2026 `R241` capture (`vto_r241_ch1()`), so the FPGA retains the `1 V/div` `R241` digital gain (`w1 = 4`) while `vto_sample_to_volts()` multiplies by `5.0` or `10.0`.
  - On a `3.00 Vpp` probe-comp square wave (`2.91 Vpp` at `1 V/div`, `3.27 Vpp` at `2 V/div`), unscaled `5 V/div` read `8.18 Vpp` (`9` ADC counts × `50 / 55`) and unscaled `10 V/div` read `9.09 Vpp` (`5` ADC counts × `100 / 55`).
  - Added `vto_vdiv_scale(int vdiv_idx)` in `frame.h` / `frame.c` and applied it in `protocol.c` (`handle_frame()`):
    - `VTO_VDIV_5`: `1.0` -> `4.0 / 11.0` (`0.363636`, bringing `8.18 Vpp` -> `2.98 Vpp`)
    - `VTO_VDIV_10`: `1.0` -> `1.0 / 3.0` (`0.333333`, bringing `9.09 Vpp` -> `3.03 Vpp`)
    - All other ranges (`5 mV` through `2 V`): `1.0` (unchanged)
- **Build & verification commands run:**
  ```bash
  make test
  PREFIX="$HOME/micsig2004-driver-gemini/prefix" bash scripts/build-libsigrok.sh
  bash scripts/verify_beta_hw.sh
  ```
- **Raw live verification output (`verify_beta_hw.sh` Section 2 & 3):**
  ```text
  --- 2. High-Range V/div Gain Check (CH1 DC, 3.0 Vpp ref) ---
  [PASS] CH1 | 1 V/div  (baseline)                  | n=100000 | Vpp= 3.27V | Mean=+1.19V | Min/Max=-0.55/+2.73V | MidEdge=NO_EDGE_NEAR_MID
  [PASS] CH1 | 2 V/div                              | n=100000 | Vpp= 3.27V | Mean=+1.37V | Min/Max=-0.36/+2.91V | MidEdge=NO_EDGE_NEAR_MID
  [PASS] CH1 | 5 V/div  (gain check)                | n=100000 | Vpp= 2.98V | Mean=+1.25V | Min/Max=-0.33/+2.64V | MidEdge=NO_EDGE_NEAR_MID
  [PASS] CH1 | 10 V/div (gain check)                | n=100000 | Vpp= 3.03V | Mean=+0.88V | Min/Max=-0.61/+2.42V | MidEdge=RISING@+0

  --- 3. Coupling Check (CH1 @ 1 V/div, 0..3V square wave) ---
  [PASS] CH1 | DC coupling  (Mean ~ +1.5V)          | n=100000 | Vpp= 3.27V | Mean=+1.22V | Min/Max=-0.55/+2.73V | MidEdge=NO_EDGE_NEAR_MID
  [PASS] CH1 | AC coupling  (Mean ~  0.0V)          | n=100000 | Vpp= 2.91V | Mean=+0.83V | Min/Max=-0.55/+2.36V | MidEdge=NO_EDGE_NEAR_MID
  [PASS] CH1 | GND coupling (Vpp ~ 0V, ~0V)         | n=100000 | Vpp= 0.00V | Mean=-0.18V | Min/Max=-0.18/-0.18V | MidEdge=NO_EDGE_NEAR_MID
  ```

---

## Commit 2: `1740f9f` — Add Windows MSYS2 CI build workflow and cross-platform `sigrok-cli` lookup
- **Date:** 2026-12-11
- **Files modified / created:**
  - `.github/workflows/build-windows.yml` (created)
  - `ui/scope_backend.py` (modified)
- **Summary of changes:**
  - Updated `ui/scope_backend.py` (`ScopeWorker.__init__` and `_build_cmd`) to check `../prefix` relative to `ui/` first (falling back to `~/micsig2004-driver-gemini/prefix`), use `os.pathsep`, and resolve `sigrok-cli.exe` on `os.name == "nt"`.
  - Created `.github/workflows/build-windows.yml` using `msys2/setup-msys2@v2` (`MINGW64`), `permissions: contents: write`, pinned `libsigrok` commit `0bc2487778e660f4d3116729b6f4aee2b1996bb0`, `scripts/integrate_driver.py`, `sigrok-cli.exe`, `ldd` runtime DLL bundling, `Launch_CarComputerScope.bat` (`python "%ROOT%ui\main.py"`), and `softprops/action-gh-release@v2` on `v*` tags.
- **Verification:** `make test` passed all Python and C unit tests; verified full `https://github.com/sigrokproject/libsigrok.git` and `https://github.com/sigrokproject/sigrok-cli.git` URLs in workflow.

---

## Open Questions & Findings for Grok Bot Audit
1. **`Normal` trigger mode (`R48` word 1 bit 15 = `1`) & `Single` (`R240 0x11` param `2`):**
   - Live sweeps across `triggerlevel` from `-35 V` to `+15 V` (and `R55` codes `0x3fd741d7`, `0x3e024002`, `0x4b8b4d8b`, `0x670b690b`) confirmed that while `Auto` mode (`R48` bit 15 = `0`) streams cleanly and triggers on edges (`RISING@+0` / `RISING@+2` around `R55` `0x4002`), setting `R48` word 1 bit 15 = `1` (`Normal`) or `R240 0x11` param `2` (`Single`) holds off with 0 frames delivered on `0x0105`.
   - Inspected `/home/kenny/vto2004_trig_capture.pcap`: all `R48` writes in that capture were `0x0000f000 0x00000000` (`Auto`). A dedicated Waydroid USB capture toggling `Normal` and `Single` in the official app is needed to see what additional register/bit (e.g., `R48` word 0, `R98`, or `R240` subcommand) the official app sends when arming `Normal` / `Single`.
2. **Captured `R241` words for `5 V/div` and `10 V/div`:**
   - Software trim (`vto_vdiv_scale`) currently brings `5 V/div` (`2.98 Vpp`) and `10 V/div` (`3.03 Vpp`) into agreement with the `3.00 Vpp` probe-comp reference. If `5 V/div` and `10 V/div` are later captured from the official app in Waydroid, their native `R241` words can be added to `vto_r241_ch1()` and `vto_vdiv_scale()` reset to `1.0`.
3. **Interactive `CH2–CH4` check (`bash scripts/verify_beta_hw.sh --all-channels`):**
   - Ready to run interactively by moving the probe across BNC `CH2`, `CH3`, and `CH4`.

---

## Commit 4: Fix EP6 waveform slot indexing (`slot = ch`) for multi-channel captures
- **Date:** 2026-12-11
- **Files modified:**
  - `src/hardware/micsig-vto2004/protocol.c`
- **Root cause & fix (`old -> new`):**
  - In `handle_frame()`, `vto_frame_read_sample()` previously passed a compacted `slot` counter (`0, 1, ...` over enabled channels only) instead of the physical channel index `ch` (`0..3`).
  - Whenever `CH1` was disabled (`-C CH2`, `-C CH3`, or `-C CH4`), the driver read `Slot 0` (`CH1` data) instead of `Slot 1..3`.
  - Changed `vto_frame_read_sample(..., slot, ...)` -> `vto_frame_read_sample(..., ch, ...)`.
- **Live verification (`-C CH4 -g CH4 --config "vdiv=1V:coupling=DC"` on 3.0 Vpp comp lug):**
  - `CH4 @ 1V/div: n=20000, Vpp=9.09V, Mean=-14.31V, Min/Max=-16.55/-7.45V` (confirmed live `Slot 3` waveform capture on `CH4`; note that `CH2–CH4` still retain their `init_blob.inc` `5 V/div` `R164` offset DAC codes `0x8187`/`0x8e71`/`0x8448` and `R241` digital gain since `vto_r164_pack()` and `vto_r241_ch1()` currently program CH1 only — logged as a follow-up item for multi-channel `R164`/`R241` support).
