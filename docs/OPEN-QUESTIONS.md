# Open protocol questions

These are the points the driver has to guess, or refuses to touch, until
someone checks them on a scope. The December 2026 captures are written up
in [protocol.md](protocol.md). Register 48 and the R55 hysteresis pair were
checked on Kenny's VTO2004 on 11 Dec 2026
([protocol.md](protocol.md) section 20). The list below is what is still open.

## The driver does not do these

- It never sends a vendor **control OUT** with request `0xB5`. That is an
  EEPROM write. Control **IN** `0xB5` (the read the app does at connect) is
  used, and the bytes are only logged.
- It never sends command type `0x0303330B` (the unlock / "dna" command).
- It does not ship `fpga_top.bin`. You extract that from your own APK.
- FX2 version low-byte 6 or higher (the LS08D1500 ADC, and the VATO
  "xingka" frames) is refused. The only init sequence we have is from
  version `0x0105`.

## Checked on 11 Dec 2026

Official-app Bursts 8 and 9 (`04b4:1004`, FX2 `0x0105`, CH1 Auto rising)
and a live test on the same unit (CH1, about 3 Vpp square, 1 V/div).

1. **Auto vs normal.** R48 word 1 bit 15 = 0 delivered 100k-sample frames.
   Bit 15 = 1 held off and timed out. The driver keeps 0 = Auto, 1 = Normal.

2. **Trigger source.** Those bursts wrote
   `0000f000 00000000 00000000 00000000`. Bits 12–14 were 0 while the app
   triggered on CH1, so source 0 is CH1. The driver default is CH1.

3. **Trigger slope.** `triggerslope=f` written into word 0 bits 0–3 still
   landed on a rising edge near center. Word 0 stays `0x0000f000`. The
   edge is word 1 bits 20–21: 0 rising, 1 falling, 2 either.

4. **R55 hysteresis.** Those bursts wrote
   `3e024002 3e024002 3e024002 3e024002 00000000`. Session 1's
   `2be52de5` is the same shape: the high half-word is the low half-word
   minus `0x0200` (`0x4002` / `0x3e02` and `0x2de5` / `0x2be5`). The
   driver packs that pair on the source channel and does not replace word
   3 with `0x80e580e5`. Leaving the high half at 0 opened a band down to
   `0x0000`, which is why Normal at 1.5 V never re-armed.

`triggerlevel` is probe-tip volts. The channel probe defaults to 1, so
`triggerlevel=1.5` at 1 V/div is 1.5 divisions (1.5 V at the BNC). Zero
pixels is still code `0x5b4b`. The captured upper threshold `0x4002` is
that session's level at 1 V/div and is the idle R55 word, not a new zero.
The scale write-up is [protocol.md](protocol.md) section 20. A
volts-versus-code sweep is the part that is still open.

## Needs a hardware check

1. **Register 11 versus depth.** Screen-matched depth changes wrote
   R11 = depth/20. The 500k capture has R11 = 50000, which is depth/10.
   The driver uses 50000 at 500k and depth/20 for the other listed depths
   (1k, 2.5k, 5k, 10k, 25k, 50k, 100k). The live short-depth failure was the
   commit order (R7 has to be rewritten after R3/R10/R4/R16/R11), not this
   ratio. Register 1 is still not written.

2. **Samples per frame.** `wave_len = depth/5` (100000 samples at 500k) is
   confirmed for that one capture. At depth 1k and 20k, `wave_len` stayed
   1000. The driver always uses the `wave_len` in the frame header and sets
   the sigrok sample rate to `250e6 * wave_len / depth`. At the default
   500k depth that is 50 MHz. The acquisition clock (register 7 = {1, 1})
   is 250 MSa/s per channel; the frame is decimated.

3. **CH2–CH4 vertical scale.** The 1 V / 2 V / 5 V shift-register bits were
   observed on CH1 only. The Dec 2026 capture confirms the CH1 bytes from
   10 mV through 2 V, and the driver sends that table on every channel.
   It pulses relay-only bytes when a channel crosses the low and high
   groups, inside the R240 `0x220c` / `0x220a` / `0x220c` bracket. ADC
   `0x2A` follows the table, including nibble 1 at 10 V (the 200 mV
   mirror). CH1's centre-screen R164 code is `round(zero + coef * 250)`.
   The same 1 V / 2 V cells at position 165 are the capture's `0x7cbd` /
   `0x79b2`. R12 is not rewritten on a V/div change. R241 is written for
   every channel: the eight captured steps, with 5 mV reusing 10 mV and
   5 V / 10 V reusing 2 V. CH2–CH4 offset lanes stay at the init-replay
   value. 5 V and 10 V still need a live R241 check, and 10 V needs
   a frame check now that nibble 1 is bracketed.

4. **AC coupling versus ground.** `0x20` in the shift byte is set for DC
   and clear for AC and GND. Register 0 bits 21–24 are set only for GND
   (bit 21 = CH1 … bit 24 = CH4). Section 16 calls bits 21–22
   "ground/AC", so AC might also need those bits. DC (the recorded state)
   clears them.

5. **Other sample rates.** The driver programs register 7 from
   `R7 = 2.5e9 * (time/div) / depth` for 1 µs/div through 100 ms/div.
   200 µs–20 ms at 500k depth are the steps checked on hardware. Faster
   steps shorten the depth so R7 stays an integer; 50 ms and 100 ms use
   R7 = 250 and 500 at 500k. Register 1 is still never written, on purpose:
   the init replay has no R1 write, and the live bug was R7 not being
   rewritten after the shorter depth. Register 7 = {500, 200} from a
   different startup is not what these steps send. A frame longer than
   `depth/5` cannot report a sample rate above `250 MHz / R7`.

6. **Frame sync.** Header word 0 is described as the register 240 counter.
    The driver logs a mismatch and still uses a frame whose waveform-valid
    flag is set. If frames are dropped or look like noise, compare that log
    line with the counter of the Run command.

7. **Does the FPGA survive a cable unplug?** A process exit without
    unplugging does **not** clear it. On 11 Dec 2026 a warm reopen still
    reported B3 `2/2` (`20 b3 02 02 01 05 …`) and the bitstream was skipped.
    The replay must not run until EP6 has been stopped and drained; that
    failure and the fix are [protocol.md](protocol.md) section 21. The app
    uploads again on each connect even when byte 3 is already 2. Whether a
    cable unplug also leaves the FPGA configured is still open.

8. **EP4.** Status reads are 256 bytes and start with `AGPF`. The driver
    now parses MCU battery and charge replies from those packets (see
    protocol.md). Temperature and key fields are still unused. The exact
    charge byte while the official charger is plugged in still needs a
    live check on hardware.

9. **Per-unit calibration.** A valid factory or user EEPROM block replaces
    the CH1 offset DAC for every offered V/div (`round(zero + coef * 250)`).
    The Dec 2026 app does not write R12 when V/div changes, and scaling R12
    from the EEPROM gain railed 500 mV and 10 V, so the V/div path does not
    rescale R12. The init replay leaves CH1 R12 bits 15:8 at `0x91`, and the
    `fb6119a` capture mapped CH1 ADC bytes 0..255 to waveform counts -541..+36.
    The `a4fba34` capture showed that increasing that byte raises the
    waveform counts. The driver rewrites it to `0xff` so ADC byte 128 lands
    near count 0. A bare R164 write does not move CH1.
    The gain floats are still parsed. R241 words are known
    for 10 mV through 2 V only. CH2–CH4 offset DACs are parsed and not rewritten.

10. **Header words 14 and 18–31**, register 244's coefficient sets, and the
    xingka frame size (1,979,392 bytes) are still undescribed.
