"""Probe scales and a compatibility view of the guided-test catalog.

New tests belong in ``tests_catalog/*.json``. ``GUIDED_PRESETS`` is built from
that catalog so older imports keep working.
"""

from guided_tests import TestRegistry
from reference_math import PROBE_SCALES


def load_guided_presets(registry=None):
    registry = registry or TestRegistry(include_user=False)
    presets = {}
    for test in registry.tests:
        presets[test.title] = {
            "sim_signal": test.sim_signal,
            "enabled": [ch.enabled for ch in test.channels],
            "vdiv": [ch.vdiv for ch in test.channels],
            "coupling": [ch.coupling for ch in test.channels],
            "probes": [ch.probe for ch in test.channels],
            "triggersource": test.trigger.source,
            "triggerslope": test.trigger.slope,
            "triggerlevel": test.trigger.level,
            "math_diff": test.math.startswith("CH1 - CH2"),
            "notes": test.guide.waveform_notes or test.guide.purpose,
        }
    return presets


GUIDED_PRESETS = load_guided_presets()
