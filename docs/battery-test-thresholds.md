# Battery, starting, and charging thresholds

These defaults are shop rules of thumb for a guided scope test. They are not a certified CCA bench test and they are not a substitute for the battery maker's procedure. Kenny can change them in the plugin options later. Real-car checks are still to be done.

## Why these numbers

**Key-on voltage and state of charge.** The Pico-style sequence turns the ignition on with the engine off for a few seconds. That pulls surface charge and shows key-on current. A flooded 12 V battery near 12.6–12.7 V is treated as full. About 12.4 V is roughly three-quarters, 12.2 V about half, and 12.0 V about a quarter. AGM and EFB sit a little higher when full, so their full mark is 12.8 V. Gel is treated like AGM. Lithium (LiFePO4-style 12 V) is flatter: about 13.3 V full and 12.8 V near half. The estimate is temperature compensated by 0.006 V per °C away from 25 °C for lead-acid types, because a cold battery reads lower for the same charge. Lithium uses 0.002 V per °C.

**Cranking voltage.** SAE-style thinking for a 12 V battery is that a healthy pack should stay above about 9.6 V while cranking at room temperature. Below 9.0 V is a fail. 24 V systems use double those voltage limits.

**Charging voltage.** A 12 V alternator that is working usually sits about 13.5–14.8 V at idle after the surface charge settles. Below 13.2 V is undercharging. Above 15.2 V is overcharging. 24 V systems use double.

**Alternator ripple.** AC ripple on the charging voltage is a diode check. Under 100 mV peak-to-peak is normal. 100–300 mV is a warning. Above 300 mV, and especially around 600 mV, points to a possible bad diode or stator problem.

**Internal resistance.** At the start of crank, resistance is estimated as the voltage drop divided by the current step. A rough healthy resistance is about 6 milliohms for a 600 A battery, scaled by rated CCA. Above 1.5 times that is a warning. Above 2.5 times is a fail. This is an estimate from one crank, not a conductance tester reading.

**Available CCA estimate.** From the same resistance, the plugin estimates how much current the battery could push before falling to 7.2 V (12 V) or 14.4 V (24 V). That number is compared with the rated CCA the user entered. It is not a 30-second SAE cold-crank test. EN and DIN ratings are stored as entered; the comparison is approximate when the standard is not SAE.

**Starter draw.** Average cranking current well above about 0.45 × rated CCA on a 12 V starter is treated as a high-draw warning, because a dragging starter can look like a weak battery.

**Cranking RPM and relative compression.** If the current ripple is clear enough, hump spacing gives an RPM estimate when the cylinder count is known. Hump height differences are a relative compression hint only.

## Verdict comments

The report uses plain comments such as "Battery is good but needs charging" or "Possible bad alternator diode: ripple 600 mV".
