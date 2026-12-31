# CAN Bus

Classic CAN 2.0A and 2.0B decoder and measurements.

- Reads CAN-H and CAN-L, or a single channel
- Auto-detects 125, 250, 500 kbit/s and 1 Mbit/s
- Overlays SOF, ID, DLC, data, CRC, ACK, and EOF
- Frame table plus stuff, CRC, and form error flags
- Rulers: bit time, recessive and dominant levels, differential voltage, rise and fall time
- Math preset: CAN-H minus CAN-L
- Mask test around a good bit, with violations marked

**CAN-FD is future work.** This plugin does not decode CAN-FD.

## Tested

- Synthetic CAN-H / CAN-L frames at the four classic bit rates
- Single-channel CAN-H decode
- Mask pass on a clean bit and mask fail on a distorted bit

## Not tested

- A real vehicle CAN bus
- A live Micsig or VTO2004 CAN capture
- CAN-FD
