# Arduino Bench Verifier

Checks a scope capture against Kenny's Arduino Nano bench generator.

Known signals used here:

- **D6:** 1 kHz, 5 V square wave, about 50% duty
- **D4:** GM 58X crank pattern, tooth rate about 966.67 Hz (58 teeth per rev at 1000 rpm)

The repo also has `tools/bench_ecu_sim/bench_ecu_sim.ino`, which is a different 60-2 style crank sketch on pin 2. This plugin follows the D6 / D4 Nano options named for Plugin #1.

The plugin does not talk to the Nano. It only measures the capture. A Vpp near 0.5 V when 5 V is expected is reported as a likely x1 / x10 probe mistake.

## Tested

- Synthetic 1 kHz 5 V square: pass
- Same square at 0.5 V: fail, with a probe-scale hint
- Synthetic 58X-like pulse train near 966.67 Hz: pass

## Not tested

- A live Arduino Nano on D4 or D6
- A real Micsig or VTO2004 capture of those pins
