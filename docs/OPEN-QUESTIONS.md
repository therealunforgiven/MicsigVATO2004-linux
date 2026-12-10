# Open protocol questions

These are the points the driver has to guess, or refuses to touch, until
someone checks them on a scope. The December 2026 captures are written up
in [protocol.md](protocol.md). Nothing here was re-tested while this driver
was written: there was no scope attached.

## The driver does not do these

- It never sends a vendor **control OUT** with request `0xB5`. That is an
  EEPROM write. Control **IN** `0xB5` (the read the app does at connect) is
  used, and the bytes are only logged.
- It never sends command type `0x0303330B` (the unlock / "dna" command).
- It does not ship `fpga_top.bin`. You extract that from your own APK.
- FX2 version low-byte 6 or higher (the LS08D1500 ADC, and the VATO
  "xingka" frames) is refused. The only init sequence we have is from
  version `0x0105`.

## Needs a hardware check

1. **Auto vs normal.** Register 48 word 1 bit 15 is described as
   normal/auto, but not which value is which. The recorded word has the
   bit clear, and that session produced frames. The driver calls bit 15 = 0
   "Auto" and bit 15 = 1 "Normal". With the probe unplugged, Auto should
   still deliver frames and Normal should deliver none. If that is
   backwards, the bit polarity is inverted.

2. **Trigger source.** Word 1 bits 12–14 are 3 in the recording. The driver
   maps 0..3 to CH1..CH4, so the default source is reported as CH4. If the
   app was actually triggering on CH1, that map is wrong.

3. **Trigger slope.** The notes call register 48 word 0 bits 0–3 "polarity"
   and word 1 bits 20+ the edge-slope parameter. The recording has both at
   0. The driver puts rising/falling in word 0 bits 0–3 (0 = `r`, 1 = `f`)
   and leaves bits 20+ alone. Which edge that actually selects is unknown.

4. **Trigger level.** Register 55 in the recording is
   `00000000 00000000 00000000 2be52de5 00000000` and did not change when
   CH1 V/div changed. The notes say levels are a 15-bit magnitude plus a
   sign bit per half-word, but not the scale or which half-word moves when
   the on-screen level moves. The driver keeps that recorded value unless
   you set `triggerlevel`. If you do, it writes an **untested** pixel code
   (`volts / (V/div * probe) * 55`) into the low half of word
   `source`. Confirm or correct that before trusting it.

5. **Register 11 versus depth.** Screen-matched depth changes wrote
   R11 = depth/20. The 500k capture has R11 = 50000, which is depth/10.
   The driver uses 50000 at 500k and depth/20 for the other listed depths
   (1k, 2.5k, 5k, 10k, 25k, 50k, 100k). The live short-depth failure was the
   commit order (R7 has to be rewritten after R3/R10/R4/R16/R11), not this
   ratio. Register 1 is still not written.

6. **Samples per frame.** `wave_len = depth/5` (100000 samples at 500k) is
   confirmed for that one capture. At depth 1k and 20k, `wave_len` stayed
   1000. The driver always uses the `wave_len` in the frame header and sets
   the sigrok sample rate to `250e6 * wave_len / depth`. At the default
   500k depth that is 50 MHz. The acquisition clock (register 7 = {1, 1})
   is 250 MSa/s per channel; the frame is decimated.

7. **CH2–CH4 vertical scale.** The 1 V / 2 V / 5 V shift-register bits were
   observed on CH1 only. The Dec 2026 capture confirms the CH1 bytes from
   10 mV through 2 V, and the driver sends that table on every channel.
   It pulses relay-only bytes when a channel crosses the low and high
   groups, inside the R240 `0x220c` / `0x220a` / `0x220c` bracket. ADC
   `0x2A` follows the table, including nibble 1 at 10 V (the 200 mV
   mirror). CH1's centre-screen R164 code is `round(zero + coef * 250)`.
   The same 1 V / 2 V cells at position 165 are the capture's `0x7cbd` /
   `0x79b2`. R12 is not rewritten on a V/div change. R241 is written for
   the eight captured steps. CH2–CH4 offset lanes stay at the init-replay
   value. 5 mV, 5 V and 10 V still need a live R241 check, and 10 V needs
   a frame check now that nibble 1 is bracketed.

8. **AC coupling versus ground.** `0x20` in the shift byte is set for DC
   and clear for AC and GND. Register 0 bits 21–24 are set only for GND
   (bit 21 = CH1 … bit 24 = CH4). Section 16 calls bits 21–22
   "ground/AC", so AC might also need those bits. DC (the recorded state)
   clears them.

9. **Other sample rates.** The driver programs register 7 from
   `R7 = 2.5e9 * (time/div) / depth` for 1 µs/div through 100 ms/div.
   200 µs–20 ms at 500k depth are the steps checked on hardware. Faster
   steps shorten the depth so R7 stays an integer; 50 ms and 100 ms use
   R7 = 250 and 500 at 500k. Register 1 is still never written, on purpose:
   the init replay has no R1 write, and the live bug was R7 not being
   rewritten after the shorter depth. Register 7 = {500, 200} from a
   different startup is not what these steps send. A frame longer than
   `depth/5` cannot report a sample rate above `250 MHz / R7`.

10. **Frame sync.** Header word 0 is described as the register 240 counter.
    The driver logs a mismatch and still uses a frame whose waveform-valid
    flag is set. If frames are dropped or look like noise, compare that log
    line with the counter of the Run command.

11. **Does the FPGA survive unplug, and does every connect need the
    upload?** The app uploads on each fresh connect even when status byte 3
    is already 2. This driver always uploads. Whether a second open without
    unplugging should skip the upload is unknown.

12. **EP4.** Status reads are 256 bytes and start with `AGPF` in the app.
    The driver discards them so the endpoint does not stall. The fields
    (temperature, battery, keys) are not decoded.

13. **Per-unit calibration.** A valid factory or user EEPROM block replaces
    the CH1 offset DAC for every offered V/div (`round(zero + coef * 250)`).
    The Dec 2026 app does not write R12 when V/div changes, and scaling R12
    from the EEPROM gain railed 500 mV and 10 V, so the driver leaves R12 at
    the init replay. The gain floats are still parsed. R241 words are known
    for 10 mV through 2 V only. CH2–CH4 offset DACs are parsed and not rewritten.

14. **Header words 14 and 18–31**, register 244's coefficient sets, and the
    xingka frame size (1,979,392 bytes) are still undescribed.
