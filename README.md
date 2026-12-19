# Micsig VTO2004 / VATO2004 Driver & Car & Computer Diagnostic Oscilloscope Suite

Open-source `libsigrok` driver (`micsig-vto2004`) paired with a **PyQt6 + PyQtGraph** 4-channel automotive and HVAC diagnostic oscilloscope interface for Linux.

## Quick Install (Ubuntu / Debian)
```bash
git clone https://github.com/therealunforgiven/MicsigVATO2004-linux.git ~/micsig2004-driver-gemini
cd ~/micsig2004-driver-gemini
./install.sh
```
*(After running `./install.sh`, extract `fpga_top.bin` from your Micsig APK using `tools/extract_fpga.py` and copy it to `~/.local/share/sigrok-firmware/micsig-vto2004-fpga-top.bin`.)*

## Repository Architecture
* **`src/hardware/micsig-vto2004/`**: C driver for `libsigrok`:
  * `api.c`: Channel groups (`CH1`–`CH4`), V/div (`5 mV`–`10 V`), coupling (`DC`, `AC`, `GND`), timebases (`1 µs/div`–`100 ms/div`), and trigger edges (`r`, `f`, `e`).
  * `protocol.c` / `protocol.h`: FX2 USB control, smart `B3` FPGA-already-configured fast-open, warm-reopen Stop and EP6 drain before the init replay, `R7` hardware clock dividers, `R55` trigger words (hysteresis pair, high half = code − `0x200`), a 3-frame settling drop only when the front end or record length changes, and EP4 battery/charge polling.
  * `frame.c` / `frame.h`: Packet framing, `vto_trigger_regs()` (slope in R48 word 1 bits 20–21), and `vto_r55_level_code()` / `vto_r55_level_word()`.
* **`ui/`**: PyQt6 Diagnostic Oscilloscope Suite:
  * `main.py`: Main control deck, live acquisition controls, drag-and-drop waveform import (settings plus Ref A / Ref B), and `.npz` reference manager.
  * `scope_backend.py`: `sigrok-cli` hardware adapter (designed for easy swap to custom STM32 hardware).
  * `simulator.py` & `presets.py`: 8 built-in automotive & HVAC test waveforms and guided presets.
  * `waveform_view.py`: High-speed `pyqtgraph` grid with anti-aliased peak-detect traces, dual ΔV/Δt/Hz rulers, 720° crank phase markers, reference trace overlays, optional display-only Hi-Res averaging, low-pass noise filter, and auto math for voltage error (A−B, |A−B|, aligned) and timing error (Δt, edge skew, tolerance band).
* **`tests/` & `scripts/`**: Offline unit tests (`make test`) and automated `libsigrok` build script (`scripts/build-libsigrok.sh`).

## Local Directory Note
* **`~/micsig-driver-test/`** (local baseline capture directory) remains completely untouched.

## Contributing & Help Wanted
Contributions, testing, and pull requests are welcome! Areas where community help is especially appreciated:
* **Additional Hardware Support:** Captures and register verification for the newer `0x0106` (`LS08D1500` ADC) hardware revision.
* **Extended Vertical & Timebase Ranges:** The `0x0105` driver now offers `5 mV`–`10 V/div` and `1 µs`–`100 ms/div`. Hardware confirmation of the new steps, and the scroll/roll registers (`R0` / `R10` / `R16`), is still welcome.
* **UI & Protocol Decoders:** Adding CAN/LIN/UART protocol decoding, deeper sample-buffer panning, and automated measurement badges to the PyQt6 suite.

## Submit Known-Good Waveforms (Community Library)
We are building a verified library of known-good **Automotive & HVAC** reference captures in `references/`.
1. **Capture:** Probe a known-good system and click **Save Ref (.npz)** in the scope UI.
2. **Verify:** Run `python3 scripts/verify_waveform.py your_capture.npz` to check file integrity.
3. **Submit for Review:** Open a **[Submit Known-Good Waveform (.npz)](https://github.com)** issue (zip your `.npz` file to attach it) or open a Pull Request. Every submission is reviewed before being added to `references/`.

## About This Project & Custom Oscilloscope Build
I built this driver and diagnostic oscilloscope suite to help Micsig VTO2004/VATO2004 users on Linux—and as a hands-on learning platform while I design and build **my own custom 4-channel automotive & HVAC diagnostic oscilloscope** from the ground up.

### Want to Collaborate on the Hardware / PCB Design?
If you have experience with **STM32 high-speed ADC/USB firmware, analog front-end attenuation/protection, or KiCad PCB layout** and would like to help or share ideas on the custom scope design, please open an issue or reach out!

| Top View (4-Ch Front End & BNC Row) | Angled 3D View | Bottom Routing & Isolation |

| :---: | :---: | :---: |
| ![Top 3D Render](hardware_preview/pcb_3d_top.png) | ![Angled 3D Render](hardware_preview/pcb_3d_angled.png) | ![Bottom 3D Render](hardware_preview/pcb_3d_bottom.png) |

## Future Scope: Custom 4-Channel STM32 Oscilloscope Integration
This diagnostic suite is architected with modular input backends so it doubles as the host software for my custom 4-channel automotive & HVAC oscilloscope hardware (shown in the 3D PCB renders above):

* **Host USB Adapter (`ui/stm32_backend.py`):** Select **Custom STM32 Scope (USB CDC)** in the UI `Input` dropdown to stream raw 12/16-bit interleaved ADC frames over `/dev/ttyACM*` straight into all existing diagnostic tools (CAN decoder, `.npz` reference auto-verify, 100k buffer pan, dual rulers, 720° crank markers, and math channels).
* **Firmware Protocol Header (`fw/stm32_scope_protocol.h`):** Packed C structs (`stm32_scope_cmd_t` 16-byte host command packets for `vdiv`/`coupling`/sample-rate control and `stm32_scope_hdr_t` `"SCOP"` frame headers) ready for STM32CubeIDE / HAL USB CDC integration.
* **Planned Hardware Milestones:**
  * Companion STM32 DMA ADC + `CDC_Receive_FS` firmware reference implementation (`fw/`).
  * Hardware-assisted trigger threshold DAC & external trigger input support.
  * Integrated isolated CAN/LIN transceiver readout alongside analog channels.
