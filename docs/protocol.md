# Micsig VTO2004 / VATO2004 USB protocol notes

Status: **early reverse engineering. Parts confirmed on a first real USB capture (VTO2004 hardware, VATO app 1.00.006); see [section 13](#13-hardware-capture-results-session-1).** Marks: ✅ confirmed on hardware, ✏️ corrected, ❓ still unconfirmed.
Date: December 2026.

These notes describe how the official Android app talks to the scope over USB, written
in our own words from studying the app and from public web pages. No app code, app files
or FPGA bitstreams are included here. Where a detail is a guess, it says so
(see [Confidence levels](#10-confidence-levels)).

---

## 1. The official apps

Micsig's support page (<https://www.micsig.com/appsMNk.html>) offers two apps:

| App | Version | Size |
|---|---|---|
| VTO APK (Android 7 or above) | 1.0.130 | about 53 MB |
| VATO APK (Android 7 or above) | 1.00.006 | about 51 MB |

Both apps use the **same USB code**. The VATO app adds support for a hardware variant it
calls "xingka", which has extra FPGA bitstream files and a slightly smaller data frame.

## 2. USB device and endpoints

- USB ID: **`04b4:1004`** (Cypress EZ-USB FX2LP; this is the FX2LP's default "bulk device" ID).
- The app uses **interface 0** and picks **bulk** endpoints by number:

| Endpoint | Address | Direction | Use |
|---|---|---|---|
| EP2 | `0x02` | OUT (host → scope) | All commands, and the FPGA bitstream upload |
| EP4 | `0x84` | IN (scope → host) | Status: device info, version, temperature, battery, keyboard/MCU messages |
| EP6 | `0x86` | IN (scope → host) | Data stream (large frames, see [section 8](#8-data-frame-layout-ep6-in)) |

The app sends in 512-byte pieces. For the FPGA upload it sends the first 512 bytes, then
pieces of up to 16,384 bytes.

✅ Descriptors from a real unit: one interface (class 0xFF), endpoints 0x02 OUT, 0x84 IN, 0x86 IN and an unused 0x88 IN, all bulk, 512-byte packets; bus powered, 100 mA. Strings: "Cypress" / "EZ-USB".

## 3. Firmware and the FPGA bitstream

- **The FX2 microcontroller's own firmware is not uploaded by the host.** There are no FX2
  firmware files in the apps, and the app never sends the Cypress firmware-download control
  request. The FX2 boots its firmware from its own EEPROM and keeps the `04b4:1004` ID.
  The app only reads a version from it.
- **The FPGA bitstream is uploaded by the app when it connects.** The bitstream files live
  in the APK's `res/raw/` folder:

| App | File | Size (bytes) |
|---|---|---|
| VTO | `fpga_top.bin` | 1,489,100 |
| VTO | `fpga_top7.bin` | 1,602,788 |
| VATO | `fpga_top.bin` | 1,489,376 |
| VATO | `fpga_top7.bin` | 1,602,788 |
| VATO | `fpga_top_default.bin` | 1,489,100 ✏️ (not identical to `fpga_top.bin`) |
| VATO | `fpga_top7_default.bin` | 1,602,788 |
| VATO | `xingka_fpga_top.bin` | 1,489,100 |
| VATO | `xingka_fpga_top6.bin`, `...7`, `...22`, `...23` | 1,624,780 / 1,622,580 / 1,626,076 / 1,619,572 |

  These are Xilinx bitstreams (they contain the Xilinx sync word). **They belong to Micsig
  and are not distributed in this repository.** Use [`tools/extract_fpga.py`](../tools/extract_fpga.py)
  with your own copy of the APK to get them locally.

- **Which file is used:** it depends on a version read from the scope. If the low byte of
  the FX2 version is 6 or more (the app treats this as the newer "LS08D1500" ADC), the app
  picks a `fpga_top<fpgaCode>` file. `fpgaCode` comes from system info stored in the scope
  and defaults to 6. Below version 6 it uses `fpga_top`.

- **Bit reversal:** before sending, the app reverses the bit order inside every byte of the
  bitstream (bit 0 becomes bit 7, bit 1 becomes bit 6, and so on).

### FPGA upload sequence (on connect)

1. Read status: vendor **control IN**, `bmRequestType 0xC0`, `bRequest 0xB3`, 64 bytes.
   The version is bytes 4–5 (big-endian). On the first pass the app forces an upload.
2. If status byte 3 is not 2 (FPGA not configured):
   - vendor **control OUT**, `bmRequestType 0x40`, `bRequest 0xB2`, with the bitstream
     length split across `wValue` (low 16 bits) and `wIndex` (high 16 bits);
   - **bulk OUT on EP2**: the bit-reversed bitstream;
   - wait 20 ms.
3. If byte 3 is 2 but byte 2 is not 2: vendor control OUT `0x40` / `0xB4` ("switch FIFO"),
   wait 100 ms.
4. When bytes 2 and 3 are both 2: switch FIFO if needed, send a keyboard/MCU command
   (type `0x03033307`), and start reading EP4 and EP6.

Open: whether the FPGA stays configured after the app closes, and whether the scope must be
re-plugged after an upload.

### Vendor control requests

| bmRequestType | bRequest | wValue | wIndex | Use |
|---|---|---|---|---|
| `0xC0` (IN) | `0xB3` (179) | 0 | 0 | 64-byte status / FX2 version |
| `0x40` (OUT) | `0xB2` (178) | length low 16 bits | length high 16 bits | announce FPGA bitstream length |
| `0x40` (OUT) | `0xB4` (180) | 0 | 0 | switch FIFO |
| `0x40` / `0xC0` | `0xB5` (181) | EEPROM address | `0x56B0` | write / read EEPROM in 1,024-byte chunks: system info at 0, factory calibration at 4,096, user calibration at 8,192 |

## 4. Command format (host → scope, bulk EP2)

Every command starts with a 24-byte header, then the payload. All multi-byte fields are
**little-endian**.

```
Offset  Size  Field
0       16    signature  73 43 49 4d 7a 7a 67 69 41 47 50 46 6d 6d 6f 63   (ASCII "sCIMzzgiAGPFmmoc")
16      4     command type (uint32)
20      4     payload length in bytes (uint32)
24      n     payload
```

### Command types

| Type | Meaning | Payload |
|---|---|---|
| `0x02022201` | FPGA register write (reads use the read flag in the packet) | FPGA register packet (below) |
| `0x02022202` | FPGA status request | none |
| `0x03033301` | ADC register write (older ADC) | address, value high, value low, 0 |
| `0x03033302` | ADC register write (LS08D1500 ADC) | id, address, value high, value low |
| `0x03033305` | Clock generator register | 3 bytes big-endian, 0 |
| `0x03033307` | Keyboard / MCU (VATO: also MCU power) | MCU packet starting with `0xAA` |
| `0x03033308` | MCU power on/off, battery, charge (VTO) | MCU packet starting with `0xAA` |
| `0x03033309` | Front-end shift register (volts/div, coupling, channel on/off) | 4 bytes, one byte per channel |
| `0x0303330B` | Unlock (sends a device ID, "dna") | 8 bytes |

### FPGA register packet (payload of type `0x02022201`, little-endian)

```
Offset  Size  Field
0       4     word0 = 0x8180 | (addr << 16)   for a write
              word0 = 0x2421 | (addr << 16)   for a read
4       4     word1 = data length in 32-bit words
8       n     data (32-bit words)
```

Example, a **Run** command (register 240, 4 data bytes), whole EP2 packet:

```
73 43 49 4d 7a 7a 67 69 41 47 50 46 6d 6d 6f 63 | 01 22 02 02 | 0c 00 00 00 | 80 81 f0 00 | 01 00 00 00 | <4 data bytes>
└──────────── signature ────────────┘  └─ type ─┘   └─ len ─┘   └ reg 240 ─┘   └ 1 word ┘
```

## 5. FPGA register map

Register names are descriptive labels, not necessarily the vendor's names.

| Address | Name | Notes |
|---|---|---|
| 0 | SAMPLE_MODE | auto/scroll/slow flags, sample mode, channel-valid bits 27–30, GND-coupling and invert bits |
| 1 | TIME_SCALE | constant exists; no write found yet |
| 2 | SAMPLE_COUNT | number of samples |
| 3 | MEMORY_DEPTH | memory depth |
| 4 | PRE_SAMP | pre/post trigger |
| 7 | NUM_CY12 | clock divider = max clock / sample rate (timebase) |
| 8 | NUM_CY34 | |
| 9 | CY_BUCONG | |
| 10 | SCROLL_ROW | |
| 11 | SERIAL_DEC_DEPTH | |
| 12 | CH_Y_PLACE | vertical position |
| 16 | SLOW_SCALE_SET | |
| 21 | AD_ZERO | |
| 22 / 23 | CH_Y_PLACE_BC | |
| 48 | TRIG_MODE | |
| 50 / 51 | TRIG_VAL_L / H | |
| 52 | TRIG_AUTO_TRIG_TIME | |
| 53 | TRIG_HOLDOFF | holdoff |
| 54 | TRIG_COUPLE | DC / AC / HF / LF / noise |
| 55–58 | TRIG_LEVEL1–4 | 15-bit level + sign bit per half-word |
| 64–77 | BUS_* | CAN / LIN decode |
| 88–128 | DISP_* | display placement |
| 96 | DIS_MODE | |
| 97 | CH_DISPLAY | channel draw order |
| 144 | INTRPT | |
| 160 / 161 | WRITE_AD1 / 2 | |
| 163 | INTERFACE_TEST | |
| 164 / 165 | CH_OFFSET_DA12 / 34 | offset DAC |
| 208–225 | STATUS_* | status readback |
| 240 | COMMAND | run / stop / single etc. (below) |
| 241 | DOT_MATRIX | |
| 242 | GET_DATA | |
| 243 | INTERP_COEF | interpolation coefficients |
| 244 | AD_COEF | |
| 245 | COUP_COEF | coupling filter coefficients |
| 247 | TUNNEL | |
| 248 | FORCE_TRIGGER | |
| 249 | GRAY_LEVEL | |

### Register 240: COMMAND

One 32-bit word:

| Bits | Field |
|---|---|
| 0–7 | parameter |
| 8–15 | command |
| 16–30 | rolling counter (goes up with each command) |
| 31 | counter valid (set to 1) |

| Action | Parameter | Command |
|---|---|---|
| Run | 1 | `0x11` |
| Stop | 0 | `0x11` |
| Single | 2 | `0x11` |
| Refresh display registers | 0 | `0x33` |
| Update registers | 0 | `0x55` |
| Device command | i / 2 | `0x22` |

## 6. Volts/div, coupling, channel on/off: front-end shift register

Sent as command type `0x03033309`: one 32-bit value with **one byte per channel**.

- Older ADC (FX2 version < 6): byte 0 = CH1, byte 1 = CH2, byte 2 = CH3, byte 3 = CH4.
- LS08D1500 ADC (version ≥ 6) and VATO "xingka": reversed, byte 3 = CH1 … byte 0 = CH4.

Bits in each channel byte:

- **`0x20`**: DC coupling. Set for DC; cleared for AC and GND.
- **`0x02`**: channel off (not sampled).

The other bits are the attenuator/gain setting for volts/div. Volts/div scale IDs:

| ID | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| V/div | 0.5 mV | 1 mV | 2 mV | 5 mV | 10 mV | 20 mV | 50 mV | 100 mV | 200 mV | 500 mV | 1 V | 2 V | 5 V | 10 V |

On the older ADC (FX2 `0x0105`, the unit this driver supports) each channel byte is:

`relay_bits | DC (0x20) | off (0x02) | gain_bits`

The idle value always has **both** relay bits set (`0xC0`). The relay-selected byte
below is the single group bit ORed with the gain bits; that is what the app pulses.
ADC register `0x2A` (42) is one nibble per channel, CH1 in the low nibble.

| V/div | Group | Gain | Relay pulse | Idle byte, DC, on | ADC `0x2A` nibble |
|---|---|---|---|---|---|
| 5 mV | low `0x40` | `0x00` | `0x40` | `0xE0` | 5 |
| 10 mV | low | `0x00` | `0x40` | `0xE0` | 3 |
| 20 mV | low | `0x00` | `0x40` | `0xE0` | 1 |
| 50 mV | low | `0x08` | `0x48` | `0xE8` | 1 |
| 100 mV | low | `0x0C` | `0x4C` | `0xEC` | 3 |
| 200 mV | low | `0x0C` | `0x4C` | `0xEC` | 1 |
| 500 mV | high `0x80` | `0x00` | `0x80` | `0xE0` | 3 |
| 1 V | high | `0x00` | `0x80` | `0xE0` | 1 |
| 2 V | high | `0x04` | `0x84` | `0xE4` | 1 |
| 5 V | high | `0x0C` | `0x8C` | `0xEC` | 3 |
| 10 V | high | `0x0C` | `0x8C` | `0xEC` | 3 |

1 V, 2 V and 5 V are the steps checked on hardware (`0xE0` / `0xE4` / `0xEC`, ADC
nibble 1 / 1 / 3). The datasheet starts at 5 mV/div, so 0.5–2 mV stay out of the
driver list. Sub-5 mV shift bytes in the old app table are the low-group `0x40`
pulse with gain `0x00`.

10 V/div on FX2 `0x0105` does **not** use ADC nibble 1. That nibble is the low
nibble of the LS08D1500 shift byte `0x81`, and it is the wrong value for this
older ADC. 10 V has the same gain bits as 5 V (`0x0C`, idle byte `0xEC`). The
only captured high-group partner for those bits is nibble 3 (`0x3333` when the
other channels are also nibble 3). Writing nibble 1 with that high-group gain
wedged the FPGA on the live unit: `sigrok-cli -c vdiv=10v` returned no frames,
and every later capture, including plain 1 V/div, received a single settle
frame and then timed out until the USB cable was unplugged. The shift byte
itself is the same `0xEC` already proven at 5 V, and there is no relay pulse
(10 V and 5 V are both the high group). The driver therefore sends nibble 3.
The analogue gain of that encoding matches 5 V/div, so a 10 V/div trace is
about twice as tall as a true 10 V range until a capture shows a safe nibble
that is actually 10 V.

LS08D1500 (FX2 low byte ≥ 6), byte as sent by that app, not used by this driver:

| V/div | 0.5–2 mV | 5–10 mV | 20 mV | 50 mV | 100 mV | 200 mV | 500 mV | 1 V | 2 V | 5 V | 10 V |
|---|---|---|---|---|---|---|---|---|---|---|---|
| Byte | `0x00` | `0x5C` | `0x58` | `0x54` | `0x50` | `0x41` | `0x9C` | `0x98` | `0x94` | `0x90` | `0x81` |

200 mV is `0x41` and 10 V is `0x81`. They are not the same byte as 100 mV (`0x50`)
and 5 V (`0x90`).

When a channel moves between the low group (5–200 mV) and the high group
(500 mV–10 V), the app sends the relay-only bits (`0x40` or `0x80`), waits about
2.4 ms, then sends the idle byte with both relay bits set (`0xC0` plus gain,
coupling and enable). A change that stays inside one group does not pulse. The
1 V → 2 V → 5 V capture is entirely inside the high group, which is why those
steps sent no pulse. The mask the app checks is `0xC0C0C0C0` on the older ADC
and `0xD1D1D1D1` on LS08D1500. After the shift register it updates ADC register
`0x2A`.

## 7. Timebase / sample rate

- Time/div IDs, in seconds: 0 = 1000, 1 = 500, 2 = 200, 3 = 100, 4 = 50, 5 = 20, 6 = 10,
  7 = 5, 8 = 2, 9 = 1, 10 = 0.5 … 18 = 1 ms … 27 = 1 µs … 34 = 5 ns, 35 = 2 ns, then 1 ns.
- In 4-channel mode the acquisition clock at register 7 = {1, 1} is 250 MSa/s per
  channel. The app's divider is `R7 = 2.5e9 * (time/div) / depth`. It matches the
  six hardware steps at 500k depth: R7 = 1, 5, 10, 25, 50, 100 for 200 µs through
  20 ms/div.
- The driver also programs:

| Time/div | Depth | R7 | Acquisition | Delivered at 500k if `wave_len = depth/5` |
|---|---|---|---|---|
| 1 µs | 2.5k | 1 | 250 MSa/s | (uses the frame's `wave_len`) |
| 2 µs | 5k | 1 | 250 MSa/s | |
| 10 µs | 25k | 1 | 250 MSa/s | |
| 20 µs | 50k | 1 | 250 MSa/s | |
| 50 µs | 25k | 5 | 50 MSa/s | |
| 100 µs | 50k | 5 | 50 MSa/s | |
| 200 µs | 500k | 1 | 250 MSa/s | 50 MSa/s |
| 1 ms | 500k | 5 | 50 MSa/s | 10 MSa/s |
| 2 ms | 500k | 10 | 25 MSa/s | 5 MSa/s |
| 5 ms | 500k | 25 | 10 MSa/s | 2 MSa/s |
| 10 ms | 500k | 50 | 5 MSa/s | 1 MSa/s |
| 20 ms | 500k | 100 | 2.5 MSa/s | 500 kSa/s |
| 50 ms | 500k | 250 | 1 MSa/s | 200 kSa/s |
| 100 ms | 500k | 500 | 500 kSa/s | 100 kSa/s |

  Faster than 200 µs/div cannot keep depth 500k, because R7 would drop below 1.
  Those steps keep R7 = 1 and shorten the depth so the memory record is still
  10 divisions. 50 µs and 100 µs have no listed depth that gives R7 = 1 (that
  would be 125k and 250k). The deepest listed depth with an integer R7 is
  25k / R7 = 5 and 50k / R7 = 5. The EP6 frame stays 2,012,160 bytes either
  way. A short `wave_len` only changes how many samples at the start of each
  slot are valid; the driver will not read past it. At 500k the captured
  frames decimate to `depth/5`. The sigrok rate is `acquisition × wave_len / depth`,
  and it is never reported above the acquisition clock.

The 465-command init replay leaves depth 500k and R7 = {1, 1}. It never writes
register 1 (`TIME_SCALE`). Every depth block in that replay is register 3, then
register 10 = 0, register 4 = {depth/2, depth/2, 0}, register 16 = 0, register 7,
register 11. On the live `0x0105` unit the short depths (2.5k, 5k, 25k, 50k)
did not take effect: the FPGA still returned `wave_len = 100000`. The driver
had been writing R7 first and then skipping it whenever the divider was already
1, so the new R3 never committed. The commit order is now R3, R10, R4, R16,
R11, and R7 last, including when the divider value does not change. Register 11
stays 50000 at 500k and depth/20 otherwise. If a frame is still longer than
`depth/5`, `vto_delivered_hz()` caps the reported rate at the acquisition clock
(`250 MHz / R7`). That is what stopped 20 µs / 10 µs / 1 µs from being reported
as 500 MHz, 1 GHz and 10 GHz.

## 8. Data frame layout (EP6 IN)

Frame size: **2,012,160 bytes** (VATO "xingka" variant: 1,979,392).

```
Offset       Size        Contents
0            1,024       header area (first 64 bytes = sync header)
1,024        1,126,400   rendered screen bitmap (if the bitmap-valid flag is set)
1,127,424    65,536      serial decode area (2 × 32,768)
1,192,960    819,200     waveform area: 4 slots × 204,800 bytes, 16-bit samples
```

The sizes add up: 2,012,160 − (1,024 + 1,126,400 + 65,536) = 819,200 = 4 × 204,800.

**Sync header** (first 64 bytes, little-endian 16-bit words):

| Word | Meaning |
|---|---|
| 0 | sync counter; the frame is valid if it matches the app's rolling command counter |
| 1 | flags: bit 0 bitmap valid, bit 1 wave valid, bit 2 serial valid, bit 3 serial text, bit 6 trigger, bit 7 sample, bit 8 roll, bit 10 slow scale, bit 12 only-wave, bit 13 last, bit 15 zoom |
| 1, bits 9–11 | channel count (0 → 2, 2 → 4, otherwise 1) |
| 2–3 | waveform length (32-bit) |
| 4 | roll column |
| 6+ | per-channel min/max (low byte = min − 128, high byte = max − 128) |
| 10–11 | serial lengths × 8 |

Waveform samples are 16-bit, with a vertical position offset applied by the app.
**Volts-per-count scaling is not known yet.** It probably depends on volts/div, fine scale
and the calibration coefficients stored in EEPROM.

**EP4 status packets** start with the bytes `41 47 50 46` ("AGPF"). They carry device info,
temperature, keyboard and battery messages (MCU messages starting with `0xAA`).
Temperature: `(((word >> 4) & 0xFFF) × 503.975 / 4096) − 273.15`.

## 9. Where the protocol lives

The USB protocol is handled in the app's Java code. The app's native libraries do math
(FFT, sample conversion), drawing, a SCPI command parser for remote control of the app's
UI, and CRC16. None of them talk to USB. (The Micsig SCPI manual covers the networked
tablet scopes, not the VTO/VATO USB scopes.)

## 10. Confidence levels

| Topic | Confidence |
|---|---|
| USB IDs, endpoints EP2 OUT / EP4 IN / EP6 IN | High (from app code; descriptors not dumped from a device) |
| No FX2 firmware upload; FPGA bitstream uploaded by the app | High |
| Command header signature, type and length fields | High |
| Command type numbers | High |
| FPGA register packet header | High (endianness as written by the app) |
| Run / stop / single (register 240, command `0x11`) | High |
| Shift-register bits for volts/div and coupling | Medium |
| Timebase registers | Low–medium |
| Frame layout and sizes | Medium–high (the sizes add up) |
| Sample scaling to volts | Low |

## 11. Open questions (for the USB captures)

1. Endpoint descriptors on the real device (`lsusb -v -d 04b4:1004`).
2. Exact bytes of the `0xB3` status reply (version, FPGA-configured flags), and whether the
   FPGA bitstream is uploaded on every connect.
3. Timebase: which registers change per step, and the divider values.
4. Volts/div and coupling: confirm the shift-register bits, and which ADC type a given unit
   has (from the version byte).
5. Sample format: signed or unsigned 16-bit, how channels are interleaved, scaling to
   volts, and the calibration data in EEPROM.
6. Whether every frame contains the bitmap, or there is a raw-wave-only mode (flag bit 12).
7. Differences between VTO2004 and VATO2004 hardware ("xingka" variant).

## 12. Related community work

No public reverse-engineering, driver or protocol documentation for the VTO2004/VATO2004
was found (December 2026).

- sigrok supported hardware: <http://sigrok.org/wiki/Supported_hardware> (no Micsig listed)
- HScope lists "Micsig VTO2004" as planned (Android only): <https://www.martinloren.com/hscope/>
- GothAck/oscope: reverse-engineered remote control of Micsig networked tablet scopes
  (a different product): <https://github.com/GothAck/oscope>

For comparison: sigrok's Hantek 6022BE driver uses the same Cypress FX2 family and bulk
endpoints, but the host uploads FX2 firmware. Here the FX2 keeps its own firmware, and the
host uploads a ~1.5 MB FPGA bitstream through it instead.

## 13. Hardware capture results (session 1)

One usbmon capture of the official app (VATO 1.00.006) driving a unit whose EEPROM system info says
"VTO2004", FX2 version 0x0105 (older ADC, not "xingka"). Limitation: the capture holds no IN payloads
(usbmon could not copy IOMMU-merged scatter-gather buffers), so EP4/EP6 contents are still unconfirmed.

- ✅ FPGA upload: `C0/B3` status, then `40/B2` with wValue = length low, wIndex = length high
  (1,489,376 → 0xB9E0 / 0x0016), then the **bit-reversed** `fpga_top.bin` on EP2 (512 bytes, then
  16,384-byte pieces), then `C0/B3`, `40/B4`, `C0/B3`, then a 0x03033307 command. Uploaded on first
  connect even though status byte 3 was already 2 (the app forces the first upload).
- ✏️ The B3 reply is **32 bytes** (64 requested): `20 b3 <b2> <b3> <ver hi> <ver lo> 06 00 …`.
  Byte 2 goes 0 → 1 after upload → 2 after B4; byte 3 stays 2.
- ✅ EEPROM reads `C0/B5`, wIndex 0x56B0, 1,024 bytes: system info at 0, user calibration at
  0x2000–0x2FFF. Factory calibration (0x1000) was not read in this session.
- ✅ Command header, type and length fields; FPGA write packet `0x8180 | addr<<16`; commands longer
  than 512 bytes split across 512-byte transfers. No register reads were sent.
- ✅ Register 240 commands 0x11 (run 1 / stop 0 / single 2), 0x22 (wait n×2 ms), 0x33, 0x55, 0x77; rolling counter in bits 16–30.
- ✅ Clock init 201, 5,239,200, 32,002; older-ADC writes 0x03033301; MCU power-on, battery and charge polls via 0x03033307 (VATO), about every 3.8 s.
- ✅ Shift register byte 0 = CH1 on the older ADC. ✏️ Volts/div sequence: `v & 0xC0C0C0C0` (relay pulse), 2.4 ms, then `v | 0xC0C0C0C0`; the idle register value always has both relay bits set. Coupling-only changes send `v` as is. 0x02 = channel not sampled, 0x20 = DC.
- ✅ Register 3 = memory depth in samples, register 4 = pre/post samples, register 7 = 1000 MHz / sample rate (second word scaled for 1 or 2 channels), register 9 = divider-active flags. Changing the timebase changes only register 7 (plus display registers); changing memory depth changes registers 3, 4 and 7.
- ✅ Register 48 trigger: w1 bits 0–3 type (0 edge, 1 pulse width, 4 bus), bit 4 bus, 12–14 source, 15 normal/auto, 20+ parameter (edge slope, pulse condition); w0 bits 0–3 polarity. In Normal mode with no signal, no frames are sent.
- ✅ Register 54 trigger coupling (1 = DC, 0x10 = noise reject seen). Register 0 bits 21–24 set for GND coupling; bit 3 set at slow timebases.
- ✅ EP6 frame = **2,012,160 bytes**, read as 30 × 65,536 + 1 × 46,080; about 57 ms per frame, about 7.7 frames/s.
- ✅ EP4 reads always complete with 256 bytes.
- ❓ Frame header, sample format and scaling; EP4 status contents; register 244 (AD_COEF) role; registers 98/99/112/128; the 0x0303330B unlock.

## 14. Hardware capture results (session 2, with screen recordings)

Second usbmon capture of the same unit, this time with screen recordings of the app, so on-screen
actions could be matched to commands. Same limitation: EP6 and EP4 payloads were **not** captured
(IOMMU), so sample format is still unknown.

- ✅ FPGA bitstream re-uploaded when the app reconnected after a Waydroid restart (same sequence and
  same bit-reversed `fpga_top.bin` as session 1). After two cable replugs the app sent nothing at all,
  so whether the FPGA survives a replug is still ❓.
- ✅ Register 240: 0x11/0 = Stop, 0x11/1 = Run, 0x11/2 = Single (after Single the button shows "Wait").
- ✅ Memory depth: the on-screen depth readout equals register 3 (1k, 2.5k, 5k, 10k, 25k, 50k, 100k).
  ✏️ Depth changes touched registers 3, 4 (depth/2) and 11 (depth/20); register 7 did not change.
- ✅ EP6 frame size 2,012,160 bytes (232 frames, sizes only).
- ✏️ The app ran in an automotive layout with current-probe ranges (A) on CH1 and a probe-ratio label
  (50X / 5X / 1X / 20X). Vertical-scale steps changed the CH1 shift-register gain bits (0x04/0x08/0x0C)
  and ADC gain 43; the exact range-to-bit table is not pinned down.
- ❓ Register 244 coefficient sets (bandwidth limit?), probe ratio on the wire, registers 98/99/112/128,
  the 0x0303330B unlock (sent once, with no video running), sample format.

## 15. Hardware capture results (direct PyUSB read of EP6/EP4)

Frames read straight from the scope with PyUSB (FPGA upload + replay of the app's start-up, no usbmon).
8 frames, 4 status packets, no errors. Decoder: `tools/decode_frame.py`.

- ✅ Frame layout (2,012,160 bytes): 1024-byte header (one 64-byte block ×16) | 1,126,400-byte bitmap
  = 1024×550 RGB565 FPGA-rendered traces | 2×32,768 serial-decode area | 4×204,800 waveform slots.
- ✅ Waveform samples: **int16 little-endian**, `wave_len` per slot, slot k = k-th sampled channel
  (2-channel mode: CH1, CH2 in slots 0, 1). Units are display pixels from the channel zero line, positive up
  (checked against the bitmap trace: r = −0.9998). Volts = sample × (V/div ÷ pixels per division).
- ✅ Header word 0 = R240 rolling counter (bits 16–30); word 1 flags (bitmap/wave/serial valid, trigger,
  sample, roll, slow-scale, channel count in bits 9/11); words 2–3 wave length (= R3 depth); words 6–9
  per-channel ADC min/max bytes (−128 offset); word 16 frame counter (+2 per frame).
- ✅ About 10 frames/s at depth 1k.
- ❓ Header words 14, 18–31; the meaning of the per-channel ADC min/max; EP4 status fields; verifying the
  waveform on a real signal (the 1 µs window at 1 GSa/s showed the 1 kHz calibration output as flat).

### 15a. Follow-up runs (slower timebase, fresh start-up capture)

- ✏️ Header words 2–3 (`wave_len`) stayed 1000 with R3 = 20,000 / R7 = 500/200, so they are the number of **display
  points**, not memory depth. The match with depth 1000 in the first run was a coincidence.
- ✅ R3/R4/R7/R9/R11 can be patched on their own on top of the start-up replay (`tools/make_slow_steps.py`). The CH2
  noise statistics changed accordingly (period-5 interleave pattern at 1 GSa/s, smooth at 2 MSa/s).
- ✅ Header word 16 frame counter counts 2…112, then wraps to 0.
- ✅ A fresh VATO start-up capture (session 3) is **command-for-command identical** to the session-2 start-up
  (`tools/build_steps.py`, `tools/diff_steps.py`). The app only runs while the Waydroid UI is shown (the container otherwise freezes).
- ❓ With that exact start-up replayed, CH1 (probe on the 1 kHz cal output) reads a constant −2 and raw ADC 60/60
  in 60 frames, while the app shows a square wave. Volts conversion is unverified. Something outside the replayed
  OUT commands (EP4/MCU interaction, host-side processing, or the app's own frames) is still missing.

## 16. First decoded waveform (sessions 5–6, CH1 1 V/div, 200 µs/div)

![CH1 cal square wave](ch1-1v-squarewave.png)

- ✅ CH1 slot 0 holds the 1 kHz calibration square wave: half-period 25,000 samples, wave_len 100,000 over
  2 ms (20 ns/sample). Header flags 0x08c7 (4-channel mode), wave_len = R3 depth ÷ 5 at 500k.
- ✅ **Volts = sample × V/div × probe ratio ÷ 55** (55 px per division, `ScopeBase.getVerticalPerGridPixels`).
  The same signal gives the same volts at 5 V/div and 1 V/div (0.18 / 0.22 V p-p, within one step). The bitmap trace
  matches the samples (r = −0.995).
- ✅ CH1 V/div = SHIFT byte 0 bits 0x0C (0x0C = 5 V, 0x04 = 2 V, 0x00 = 1 V); ADC reg 0x2A 0x3333 (5 V) → 0x3331 (2 V, 1 V);
  R164 word 1 high half = CH1 offset DAC (0x68a1 / 0x769a / 0x7b34); R12 word 0 follows. Live V/div changes send no relay pulse.
- ✅ Volts vs the old automotive (current-clamp) setup: R0 bits 21–22 (CH1/CH2 ground/AC) cleared, SHIFT `ecececec`, R243
  table not sent, R244 = `00001111`. The grounded CH1 caused the flat trace in the earlier replays.
- ✅ Probe ratio is not sent to the scope (host-side scaling).
- ✅ 4-channel mode: R7 = 1/1 means 250 MSa/s per channel (1 GSa/s shared).
- ❓ Measured 0.22 V p-p with the app at 1X. Likely a ×10 probe switch (→ 2.2 V); not confirmed.
- Tools: `tools/live_cmds.py` (list EP2 commands with times), `tools/append_live.py` (startup + live change → replay file).
- ✏️ Correction to §15a: wave_len is the number of samples the FPGA put in the frame (decimated record), not a fixed
  1000 display points. It was 1000 in the 1k/20k replays and 100,000 at 500k depth here.

### Note: stock probe is fixed x10

The probe that comes with the scope (Micsig P130A) is a fixed 10:1 passive probe with no x1/x10 switch (https://www.micsig.com/PassiveProbe/43.html). The probe ratio is never sent to the scope; the host applies it in software. A driver should default every channel to x10. With that, the session 5/6 calibration capture (0.22 V p-p raw at 1X) is about 2.2 V p-p, which is right for the cal output.

## 17. What the driver sends

The libsigrok driver and `tools/vto2sr.py` replay `tools/init_steps_1v.json`
(the section 16 startup, including the CH1 5 V → 2 V → 1 V writes) and then
only the follow-ups below. They do not write the EEPROM and do not send
`0x0303330B`.

- Shift-register bytes for 5 mV/div through 10 V/div on the older ADC. The
  idle byte is `0xC0 | gain | DC | off`. Crossing the low group (5–200 mV) and
  the high group (500 mV–10 V) sends the relay-only byte (`0x40` or `0x80`),
  waits 3 ms, then sends the idle byte. 1 V / 2 V / 5 V stay inside the high
  group, so those steps are still a single write of `0xE0` / `0xE4` / `0xEC`.
- ADC register `0x2A`, one nibble per channel, from the table in section 6.
  The captured all-5 V word `0x3333` and the CH1 1 V / 2 V word `0x3331` are
  unchanged. 10 V/div also sends nibble 3 (see section 6); nibble 1 wedged
  the FPGA. CH1 R164 and R12 are written as a pair. The three captured R12
  words are kept for 1 V / 2 V / 5 V. Other ranges build R12's high half from
  the EEPROM gain relative to the 1 V capture (`0x0917` at gain ≈ 2.26835)
  and keep that capture's CH1 low half `0x91CC`. A DAC code outside
  `0x4000..0xC000` is not written, and neither register is written unless
  both halves of the pair exist. Writing R164 alone, with R12 left at the
  1 V word, is what shifted the 200 mV trace to about −7 V while the
  peak-to-peak voltage stayed near the real 2.9 V: the pixel span did grow
  with the attenuator (about 16 counts at 1 V to about 77 counts at 200 mV,
  probe ×10), and `sample × V/div × probe / 55` was already the right scale.
- Depth: register 3, then 10 (0), 4 `{depth/2, depth/2, 0}`, 16 (0), 11, and
  register 7 last. Register 11 is 50000 at 500k and depth/20 otherwise.
  Register 1 is not written. The reported rate cannot exceed `250 MHz / R7`.
- Run / stop / single on register 240. Trigger source, slope and auto/normal
  use the register 48 fields in section 13; the recorded word is the default.
  Which value is auto, and which source number is CH1, still needs a check
  ([OPEN-QUESTIONS.md](OPEN-QUESTIONS.md)).
- Stream sample rate reported to sigrok is `acquisition × wave_len / depth`,
  capped at the acquisition clock when `wave_len` exceeds `depth/5`
  (50 MHz at the default 500k / 100000-sample frame). Volts use section 16.
  Time/div from 1 µs to 100 ms follows section 7: register 7 is written
  after the depth registers, including when the divider stays 1.

## 16. Verified Live USB Streaming Depth Limit
- ✅ **Maximum live USB streaming depth (`500,000` bytes / `100,000` samples/ch):** Benchmarked pushing `R3 = 1,000,000` (`R11 = 50,000`) on `0x0105` hardware; the FPGA's fixed `2,012,160`-byte EP6 frame layout (`4 × 204,800` waveform slots) caps live USB streaming at `500,000` bytes (`100,000` samples per channel across all 4 channels). Larger `buffersize` values above `500,000` are rejected by the streaming pipeline and should remain capped at `500,000` in `api.c`.

## 18. Calibration EEPROM (read-only)

Factory calibration is vendor control **IN** `0xB5`, wValue `0x1000`, wIndex
`0x56B0`, 4096 bytes. User calibration is the same read at `0x2000`. On the
captured `0x0105` unit the two blocks match. The driver never sends control
OUT `0xB5`.

The first uint16 is CRC-16/MODBUS over the other 4094 bytes. Then a uint16
length `0x1000`, a reserved uint16, channel count `4`, tag `0x55`, and an aux
uint16 (`0x12E0` on this unit). Float32 tables follow, little-endian, four
channels by the 14 scale IDs in section 6 (0.5 mV through 10 V):

| Offset | Table |
|---|---|
| `0x00A` | `coef[4][14]`, offset-DAC coefficient |
| `0x0EA` | `gain[4][14]`, R12 gain factor (about 2.2 on this unit) |
| `0x21A` | `zero[20][14]`, offset-DAC zero. Rows 0–3 are CH1–CH4; later rows repeat them |

A centre-screen offset DAC code is `round(zero + coef * 250)`. 250 is the
vendor vertical-position code at mid-screen. For this unit's CH1 that is:

| V/div | zero | coef | R164 |
|---|---|---|---|
| 1 V | 32696.256 | −4.625416 | `0x7b34` |
| 2 V | 32691.502 | −9.317744 | `0x769a` |
| 5 V | 32622.498 | −23.351734 | `0x68a1` |

Those three codes are the ones already measured on the wire. If the CRC, the
length, the channel count or the tag does not match, or a float is out of
range, the driver ignores the block and keeps those three codes. `tools/dump_eeprom.py`
prints the same tables and does not write.

Factory is the baseline. User replaces a cell only when that cell's coef is
not the filler value repeated across the block (eight or more cells sharing
one coef). A CRC-valid user image whose other ranges are still the placeholder
coef therefore does not wipe the factory 200 mV / 500 mV / 50 mV / 10 V codes.
A user cell with its own coef does replace factory. Driver index 0 is EEPROM
scale 3 (5 mV); 200 mV is scale 8, 500 mV is scale 9, 50 mV is scale 6 and
10 V is scale 13.
