PROBE_SCALES = {
    "x1 (1:1)": 1.0,
    "x10 (10:1)": 10.0,
    "20A Clamp (100mV/A)": 10.0,
    "60A Clamp (10mV/A)": 100.0,
    "600A Clamp (1mV/A)": 1000.0,
    "Pressure (100 PSI/V)": 100.0,
}

GUIDED_PRESETS = {
    "Calibration Square (1 kHz)": {
        "sim_signal": "cal", "enabled": [True, False, False, False],
        "vdiv": ["1V", "5V", "5V", "5V"], "coupling": ["DC", "DC", "DC", "DC"],
        "probes": ["x10 (10:1)"] * 4, "triggersource": "CH1", "triggerslope": "r",
        "triggerlevel": 1.0, "math_diff": False,
        "notes": "1 kHz square wave (~2.2 Vpp). Verify probe compensation and trigger lock.",
    },
    "Crank + Cam Correlation (60-2)": {
        "sim_signal": "crank_cam", "enabled": [True, True, True, True],
        "vdiv": ["5V", "2V", "2V", "2V"], "coupling": ["AC", "DC", "DC", "DC"],
        "probes": ["x1 (1:1)"] * 4, "triggersource": "CH1", "triggerslope": "r",
        "triggerlevel": 2.0, "math_diff": False,
        "notes": "Use Time Rulers across missing-tooth gap to verify cam/crank timing.",
    },
    "Fuel Injector (Voltage + 20A Clamp)": {
        "sim_signal": "injector", "enabled": [True, True, False, False],
        "vdiv": ["5V", "2V", "5V", "5V"], "coupling": ["DC", "DC", "DC", "DC"],
        "probes": ["x10 (10:1)", "20A Clamp (100mV/A)", "x1 (1:1)", "x1 (1:1)"],
        "triggersource": "CH1", "triggerslope": "f", "triggerlevel": 6.0, "math_diff": False,
        "notes": "CH1: 12V drop + ~65V pintle kick. CH2: current ramp & pintle hump.",
    },
    "COP Secondary Ignition": {
        "sim_signal": "ignition", "enabled": [True, True, False, False],
        "vdiv": ["5V", "2V", "5V", "5V"], "coupling": ["DC", "DC", "DC", "DC"],
        "probes": ["x10 (10:1)", "20A Clamp (100mV/A)", "x1 (1:1)", "x1 (1:1)"],
        "triggersource": "CH1", "triggerslope": "r", "triggerlevel": 4.0, "math_diff": False,
        "notes": "Check firing kV spike, spark burn time (~1.5 ms), and coil ring-out.",
    },
    "High-Speed CAN Bus (500 kbps)": {
        "sim_signal": "can_bus", "enabled": [True, True, False, False],
        "vdiv": ["1V", "1V", "5V", "5V"], "coupling": ["DC", "DC", "DC", "DC"],
        "probes": ["x1 (1:1)"] * 4, "triggersource": "CH1", "triggerslope": "r",
        "triggerlevel": 3.0, "math_diff": True,
        "notes": "CAN-H & CAN-L. Math CH1-CH2 shows clean 2V differential bits.",
    },
    "Relative Compression (600A Cranking)": {
        "sim_signal": "rel_comp", "enabled": [True, True, False, False],
        "vdiv": ["1V", "2V", "5V", "5V"], "coupling": ["AC", "DC", "DC", "DC"],
        "probes": ["600A Clamp (1mV/A)", "x1 (1:1)", "x1 (1:1)", "x1 (1:1)"],
        "triggersource": "CH2", "triggerslope": "r", "triggerlevel": 2.0, "math_diff": False,
        "notes": "Starter current peaks show cylinder compression; notice Cylinder #3 drop.",
    },
    "Alternator Diode Ripple": {
        "sim_signal": "alt_ripple", "enabled": [True, False, False, False],
        "vdiv": ["1V", "5V", "5V", "5V"], "coupling": ["AC", "DC", "DC", "DC"],
        "probes": ["x1 (1:1)"] * 4, "triggersource": "CH1", "triggerslope": "r",
        "triggerlevel": 0.2, "math_diff": False,
        "notes": "AC-coupled B+ output. Deep drop indicates a failed rectifier diode.",
    },
    "HVAC Compressor & PWM Blower": {
        "sim_signal": "hvac", "enabled": [True, True, True, False],
        "vdiv": ["2V", "5V", "2V", "5V"], "coupling": ["DC", "AC", "DC", "DC"],
        "probes": ["60A Clamp (10mV/A)", "x10 (10:1)", "x1 (1:1)", "x1 (1:1)"],
        "triggersource": "CH1", "triggerslope": "r", "triggerlevel": 12.0, "math_diff": False,
        "notes": "CH1: compressor inrush & running amps; CH2: 24VAC coil; CH3: PWM blower.",
    },
}
