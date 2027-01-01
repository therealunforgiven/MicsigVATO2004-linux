# Micsig VTO2004 / VATO2004 Driver & Car Computer Electric Diagnostic Oscilloscope Suite

Open-source `libsigrok` driver (`micsig-vto2004`) paired with a **PyQt6 + PyQtGraph** 4-channel automotive and HVAC diagnostic oscilloscope interface for Linux.

## What you won't find in other scope software

These are display and comparison tools in this suite. They do not change the hardware capture.

* **Split View.** One capture, two time-locked panes: a wide cam/crank overview and a zoomed detail of the same spot. A dropped known-good reference is drawn on both panes.

![Split View with a known-good reference on the overview and detail panes](docs/split_compare_reference.png)

* **Per-channel timebases with an UNLOCKED TIME stamp.** Uncheck **All**, pick channels, and give them their own ms/div window from the shared buffer. The stamp stays up while channel times are independent, so phase is not read by accident. Click **All** to lock them again.

![Unlocked per-channel timebases with the UNLOCKED TIME stamp](docs/unlocked_time_stamp.png)

* **Waveform Comparison.** Drop a saved `.csv`, `.npz`, or `.json` known-good waveform. The file’s settings can be applied, and a math channel scores voltage or timing error against the live trace. There is no separate CCE-WAVE file format in this repository; those three file types are the saved-waveform formats.

* **Saved layouts.** **Save Layout** / **Load Layout** store channel offsets, units, view mode, and per-channel ms/div as JSON under `presets/views/`. A saved capture can also carry that view layout, so dropping the file restores the view it was saved in. Ready-made layouts include **Cam/crank correlation compare** and **Ignition timing compare**.

* **Custom toolbar.** The default bar shows Split, Unlocked, Compare, and Save/Load Layout. The pencil **Edit** button, **View → Customize Toolbar…**, or a right-click on the toolbar opens an editor to show, hide, and reorder items. The layout is saved on this computer only. **Reset to default** restores the factory bar.

![Default toolbar with Split, Unlocked, Compare, Save/Load Layout, and Edit](docs/toolbar_default_features.png)

![Customize Toolbar editor](docs/toolbar_customize_editor.png)

* **Dual-monitor channel views.** Put CH1–CH2 on one screen and CH3–CH4 on the other, or use 1+3. Drag a channel’s offset triangle up or down to move the waveform. Keep holding and drag sideways past the window edge to send that channel to the other window, or back to the main window. The switch arms only after the edge threshold, a faint ghost shows the target, release drops it, and **Esc** cancels. Right-click **Move to other monitor** / **Bring back** still works.

![Triangle drag past the window edge with a faint drop preview](docs/dual_triangle_drag_preview.png)

Each window shows its own ms/div label. A **Time-linked** badge turns into **Unlocked** when the windows no longer share one timebase, and the detached window stamps **UNLOCKED TIME** whenever its timebase differs from the main window. The trigger marker and T1/T2 time cursors stay on the same capture times in every window, with the same Δt readout.

![Linked T1/T2 cursors and the trigger marker across two windows](docs/dual_linked_cursors.png)

* **Pop-out settings panel.** **Channels & Probes** and the other right-side panels can stay docked, as today, or move into their own resizable window so the waveform keeps the full width. Use **Pop Out** on the panel header, **View → Settings panel in separate window**, or the toolbar **Panel** button. **F2** shows or hides that window and returns focus to the scope. **Keep on top** floats a smaller panel over a corner while the trace keeps updating. **Dock**, or closing the window, puts the panel back on the right. The choice and window position are saved on this computer. If that monitor is gone, the window opens on the main screen.

![Channels and Probes docked on the right, covering part of the waveform](docs/settings_panel_docked.png)

![Channels and Probes popped out so the waveform keeps the full width](docs/settings_panel_popped.png)

* **Hantek 1008C 8-channel beta.** The Hantek path adds CH5–CH8, stacked or split bank views, and a detachable CH5–CH8 window for a second monitor. The Micsig 4-channel path is unchanged.

![Hantek 1008C simulator in the CH1–4 / CH5–8 split layout](docs/hantek_eight_channel_split.png)

## Plugins

Local plugins live in `plugins/`. **Plugins → Manage Plugins…** lists each one with a one-line description and an Enable toggle. Most plugins read the capture only. The Hantek plugin is the device input. Plugins are not loaded from the network.

* **Arduino Bench Verifier.** Checks a capture against the Nano bench signals: 1 kHz 5 V square on D6, and GM 58X crank near 966.67 Hz on D4.
* **CAN Bus.** Classic CAN 2.0A/B decode, level measurements, CAN-H − CAN-L math, and a bit mask. CAN-FD is future work.
* **Battery, Starting & Charging.** Guided test with an intake form, key-on capture, crank capture, and charging check. Thresholds are in `docs/battery-test-thresholds.md`.
* **Hantek 1008C.** Beta device plugin for the live Hantek input and the Hantek simulator. Choose it under **Tools → Input Source → Plugins**. A saved Hantek input still opens this plugin.

These plugins have been tested on synthetic waveforms only. Real Arduino bench captures, real-vehicle CAN, and a real battery test on Kenny's Jeep still need hardware testing.

## Keyboard Shortcuts
* **Space** stops live capture and freezes the current frame. Space again resumes. Space does nothing while you are typing in a text or number box.
* While stopped, **Up** zooms the time axis in and **Down** zooms out, centered on the view or the cursor.
* While stopped, **Left** and **Right** pan backward and forward through the captured record.
* **Shift** with an arrow uses a fine step.
* Quick taps speed up the zoom or pan. Slow, separated taps stay one normal step. Holding a key repeats and speeds up the same way.
* Change the quick-tap window, step sizes, and acceleration in **Tools → Preferences**. The values are saved on this computer.

## Quick Install (Ubuntu / Debian)
```bash
git clone https://github.com/therealunforgiven/MicsigVATO2004-linux.git ~/MicsigVATO2004-linux
cd ~/MicsigVATO2004-linux
./install.sh
```
*(After running `./install.sh`, extract `fpga_top.bin` from your Micsig APK using `tools/extract_fpga.py` and copy it to `~/.local/share/sigrok-firmware/micsig-vto2004-fpga-top.bin`.)*

## Windows package
GitHub Actions builds `CarComputerScope-win64.zip`. Unzip it and double-click `Launch_CarComputerScope.bat`. Optional: run `Create_Desktop_Shortcut.bat` to add Desktop and Start Menu shortcuts with the gold-and-navy scope icon. Simulator and **Hantek 1008C (Sim)** work with no extra install. Live USB needs Zadig WinUSB:
* Micsig VTO2004 / VATO2004: `04B4:1004`, plus `firmware\micsig-vto2004-fpga-top.bin` extracted from your APK
* Hantek 1008C: `0783:5725` (`pyusb` + bundled `libusb-1.0.dll`)

See `WINDOWS_QUICKSTART.txt` in the zip.

## Coming soon
Ready-to-Go Install is a planned Linux install option in our PocketBoot USB tool. It is a clean Linux install with this scope software already set up, for people who like a clean install and for anyone who has trouble getting the software installed. It is coming soon.

## What's new
* Every channel starts at 5 V/div.
* The bottom measurement bar matches the top readout.
* A missing frequency shows `---` instead of NaN.
* Shared axes are labeled in volts.
* Peak-to-peak ignores short glitches, so a clean logic signal stays with High minus Low. Max and Min still show the raw extremes.
* After Stop, the arrow keys zoom and pan the frozen capture.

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
  * `view_layer.py` / `presets/views/`: Display-only split view and per-channel ms/div windows sliced from the shared raw capture. Hardware timebase, USB capture, and the `(t, V)` buffer stay unchanged.
* **`tests/` & `scripts/`**: Offline unit tests (`make test`) and automated `libsigrok` build script (`scripts/build-libsigrok.sh`).

## Hantek 1008C (8-Channel Automotive Scope — Beta)
This suite now includes an open-source **Beta** Hantek 1008C plugin, an 8-channel automotive simulator (`Hantek 1008C (Sim)`), and dual-monitor / detachable PyQt6 windows. Pick Hantek from **Tools → Input Source → Plugins**, or from the **Plugins** button beside Input. A saved Hantek input still opens that plugin. The core input list keeps the live VTO2004, the STM32 stream, and the Simulator. The Micsig VTO2004 4-channel path is unchanged.

List plugins or start on the Hantek plugin:
```bash
python3 ui/main.py --list-plugins
python3 ui/main.py --source hantek-1008c
```

Linux udev rule:
```
ACTION=="add", SUBSYSTEM=="usb", ATTRS{idVendor}=="0783", ATTR{idProduct}=="5725", MODE="0666"
```
A copy lives in `contrib/60-hantek-1008c.rules`. Live USB also needs `python3-usb` (`pyusb`). Tests and non-USB installs import the driver without requiring the package. On Windows, install WinUSB for `0783:5725` with Zadig; the portable package already ships `pyusb` and `libusb-1.0.dll`.

Honest hardware limits, up front:
* 8 analog channels, 12-bit samples, DC coupling only
* 2.4 MSa/s aggregate; about 300 kS/s per channel when all 8 channels are on
* roughly 100 kHz analog bandwidth
* 4K samples total (500 samples per channel at 8 channels)

Hantek 1008C owners: please try this Beta branch and open a GitHub Issue with your board revision, a capture, and what you saw. Warm **Stop** keeps the USB session and the `F3` keep-alive running; **Run** resumes without a full re-init.

## Share Clean Known-Good Waveforms
This software is free and open source. If you are using it on a Micsig, a Hantek 1008C, or another scope, the most useful thing you can send back is a few clean, known-good waveforms — crank, cam, injectors, ignition, CAN/LIN, sensors, and similar shop captures. Those files grow a shared reference library that helps every mechanic compare a live trace against a healthy one.

Please leave customer personal information and full VINs out of public submissions. Year / make / model / engine, the scope and probe setup, the signal on each channel, and the operating condition (idle, crank, KOEO, and so on) are enough. Use **[Share a clean known-good waveform](.github/ISSUE_TEMPLATE/waveform-submission.md)** so a submission takes about 30 seconds: attach the saved waveform file and a screenshot.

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
