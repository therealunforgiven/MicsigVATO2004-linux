# Battery, Starting & Charging

Guided test modeled on a shop battery / starter / alternator scope check.

1. Enter battery type, rated CCA and standard, temperature, 12 V or 24 V, and the current-clamp range.
2. Channel A is battery voltage at the posts. Channel B is the current clamp. Zero the clamp before cranking. The arrow on the clamp follows conventional current out of the positive post toward the starter while cranking.
3. Turn the ignition ON (engine off) for a few seconds. The plugin records key-on voltage and current.
4. Press Start. The prompt says to crank the engine now. Crank start and end are detected from the current rise.
5. Engine running: charging voltage, ripple, and current. Optional loads: headlights, blower, rear defrost.

The plugin reads only the voltage and current traces. It does not talk to the scope hardware or the network. The core saves the HTML and CSV report.

Thresholds are in `docs/battery-test-thresholds.md`.

## Tested

Synthetic healthy, weak, discharged, high starter draw, bad diode ripple, and undercharge captures.

## Not tested

- A real vehicle, including Kenny's Jeep
- A live current clamp on the Micsig or VTO2004
- Whether every clamp range and timebase can sample cranking ripple fast enough
