import os
import numpy as np


def _ref_dir():
    """Write into this checkout's references/, or the default clone path."""
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.abspath(os.path.join(here, ".."))
    marker = os.path.join(repo, "src", "hardware", "micsig-vto2004")
    if os.path.isdir(marker):
        return os.path.join(repo, "references")
    fallback = os.path.expanduser("~/MicsigVATO2004-linux")
    if os.path.isdir(os.path.join(fallback, "src", "hardware", "micsig-vto2004")):
        return os.path.join(fallback, "references")
    return os.path.join(repo, "references")


ref_dir = _ref_dir()
os.makedirs(ref_dir, exist_ok=True)

# 1. Crankshaft 60-2 (20 ms window @ 5 MSa/s -> 100k samples)
rate_crank = 5_000_000.0
t_c = np.arange(100000) / rate_crank
phase = (t_c * 1000.0) % 60.0
tooth = np.where(phase < 58.0, 4.2 * np.sin(2.0 * np.pi * phase), 0.15 * np.sin(2.0 * np.pi * phase))
np.savez_compressed(
    os.path.join(ref_dir, "auto_crank_60_2_known_good.npz"),
    t=t_c[::25], y=tooth[::25],
    title="Known-Good Crank 60-2 (VR Sensor)",
    notes="Healthy ~4.2 Vpk AC sine wave with clean 2-tooth missing sync gap."
)

# 2. Fuel Injector Voltage (10 ms window @ 10 MSa/s -> 100k samples)
rate_inj = 10_000_000.0
t_i = np.arange(100000) / rate_inj
v_inj = np.full_like(t_i, 14.2)
v_inj[(t_i >= 0.0020) & (t_i < 0.0052)] = 0.35
spike = (t_i >= 0.0052) & (t_i < 0.00545)
v_inj[spike] = 14.2 + 44.0 * np.exp(-(t_i[spike] - 0.0052) / 0.00006)
np.savez_compressed(
    os.path.join(ref_dir, "auto_fuel_injector_14v_known_good.npz"),
    t=t_i[::25], y=v_inj[::25],
    title="Known-Good Fuel Injector (14.2V Saturated)",
    notes="3.2 ms ground-switched pulse with ~58 V inductive pintle-closing spike."
)

# 3. COP Ignition Primary (10 ms window @ 10 MSa/s)
v_cop = np.full_like(t_i, 14.2)
dwell = (t_i >= 0.0015) & (t_i < 0.0045)
v_cop[dwell] = 0.6 + 1.2 * ((t_i[dwell] - 0.0015) / 0.0030)
fly = (t_i >= 0.0045) & (t_i < 0.00462)
v_cop[fly] = 315.0 * np.exp(-(t_i[fly] - 0.0045) / 0.00003)
burn = (t_i >= 0.00462) & (t_i < 0.0060)
v_cop[burn] = 48.0 - 12.0 * ((t_i[burn] - 0.00462) / 0.00138)
np.savez_compressed(
    os.path.join(ref_dir, "auto_cop_ignition_primary_known_good.npz"),
    t=t_i[::25], y=v_cop[::25],
    title="Known-Good COP Ignition Primary",
    notes="3.0 ms dwell ramp, ~315 V inductive kick, and clean 1.4 ms spark burn line."
)

# 4. CAN-H 500 kbps (200 us window @ 50 MSa/s -> 10k samples)
t_can = np.arange(10000) / 50_000_000.0
bits = ((np.arange(10000) // 100) * 7 + 3) % 5 < 2
can_h = np.where(bits, 3.55, 2.50)
np.savez_compressed(
    os.path.join(ref_dir, "auto_can_high_500kbps_known_good.npz"),
    t=t_can[::2], y=can_h[::2],
    title="Known-Good CAN-H (500 kbps)",
    notes="2.50 V recessive idle switching cleanly to 3.55 V dominant bits (60 ohm termination)."
)

# 5. Alternator Ripple (10 ms window @ 10 MSa/s)
v_alt = 14.35 + 0.11 * np.abs(np.sin(2.0 * np.pi * 600.0 * t_i))
np.savez_compressed(
    os.path.join(ref_dir, "auto_alternator_ripple_known_good.npz"),
    t=t_i[::25], y=v_alt[::25],
    title="Known-Good Alternator Ripple (14.35V)",
    notes="Uniform 3-phase rectified hum under 0.25 Vpp with no open/shorted stator diodes."
)

# 6. HVAC Compressor Inrush (200 ms window @ 500 kSa/s -> 100k samples)
t_hvac = np.arange(100000) / 500_000.0
env = 1.0 + 3.2 * np.exp(-t_hvac / 0.045)
i_comp = 14.5 * env * np.sin(2.0 * np.pi * 60.0 * t_hvac)
np.savez_compressed(
    os.path.join(ref_dir, "hvac_compressor_inrush_known_good.npz"),
    t=t_hvac[::25], y=i_comp[::25],
    title="Known-Good HVAC Compressor Start Inrush (60 Hz)",
    notes="Smooth LRA start surge decaying within ~120 ms to steady ~14.5 Apk running current."
)

print("Built 6 known-good .npz reference files in:", ref_dir)
