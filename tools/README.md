# Tools

## extract_fpga.py

Copies the FPGA bitstream files (`res/raw/fpga_top*.bin`, `res/raw/xingka_*.bin`) out of
**your own copy** of the official Micsig VTO or VATO Android app into a local folder.

The bitstream belongs to Micsig, so it is **not** included in this repository. Download the
official app yourself from Micsig's support page (<https://www.micsig.com/appsMNk.html>)
and point the script at it:

```
python3 tools/extract_fpga.py /path/to/your-official-app.apk -o fpga-extracted
```

For each file it prints the size, whether the Xilinx sync word was found, and a SHA-256 so
you can compare files. It never changes the APK, never talks to the scope, and never sends
anything anywhere. Keep the extracted files for your own use and do not commit them
(`.gitignore` ignores `*.bin`).

The C driver looks for that file under the sigrok firmware directory, named
`micsig-vto2004-fpga-top.bin`. See the repository README.

## vto2sr.py

Captures N EP6 frames by replaying `init_steps_1v.json` and writes a sigrok
`.sr` session (float32 volts) that PulseView opens. The bitstream is read
from your APK or from a `.bin` you extracted. It does not write the EEPROM
and does not send the unlock command.

```
python3 tools/vto2sr.py /path/to/vato.apk tools/init_steps_1v.json -n 4 -o cal.sr
```

Default scale is CH1 1 V/div, CH2–CH4 5 V/div, probe x10, which is what that
init file programs. `--vdiv` and `--probe` only change the volts math.

## vto_plot.py

Draws a capture the way the decoded square-wave figure looks: white (or
`--dark`) background, light grid, faint raw samples, a median line in a
separate soft colour per channel, and frequency plus V p-p in the title.

```
python3 tools/vto_plot.py cal.sr -o cal.png
python3 tools/vto_plot.py /tmp/frames -o frame.png
python3 tools/vto_plot.py --live /path/to/vato.apk tools/init_steps_1v.json -o live.png
```

Needs `python3-numpy` and `python3-matplotlib`. Raw frames are scaled with
`--vdiv` and `--probe` (defaults `1,5,5,5` and `10`). A `.sr` file is
already in volts.

## vto_capture.py / decode_frame.py

`vto_capture.py` is the same USB replay, saving raw `frame_XX.bin` files.
`decode_frame.py` prints the header and per-slot sample range of one frame.

## dump_eeprom.py

Reads the factory (`0x1000`) and user (`0x2000`) calibration EEPROM with
control **IN** `0xB5` and prints each channel's offset zero, coefficient,
R12 gain factor, and the centre-screen R164 code. It never sends a control
OUT. `--hexdump` and `--bin` parse a dump offline. A block that fails the
CRC or the layout check is reported and skipped; the driver then keeps the
verified 1 V / 2 V / 5 V defaults.

```
python3 tools/dump_eeprom.py
python3 tools/dump_eeprom.py --hexdump factory.txt
```

## init_steps_1v.json

Recorded vendor-app EP2 commands for the 1 V/div, 200 µs/div startup.
`gen_init_blob.py` turns it into the C array the libsigrok driver replays.
`python3 tools/gen_init_blob.py --check` fails if the two drift.
