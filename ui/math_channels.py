"""Phase 1 electrical math channels with strict input contracts.

Each operation declares required sources, units, and alignment rules.
Raw channel arrays are never mutated. Confidence tags travel with the result.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from capture_buffer import (
    RawChannel,
    freeze_array,
    weaker_confidence,
    writable_copy,
)

OP_DIFF = "diff"
OP_SUM = "sum"
OP_INVERT = "invert"
OP_POWER = "power"
OP_SCALE = "scale"

MATH_OPS = (OP_DIFF, OP_SUM, OP_INVERT, OP_POWER, OP_SCALE)

OP_LABELS = {
    OP_DIFF: "CHx − CHy",
    OP_SUM: "CHx + CHy",
    OP_INVERT: "−CHx",
    OP_POWER: "CHx × CHy",
    OP_SCALE: "a·CHx + b",
}

# Legacy menu labels kept so guided tests and the Math menu keep working.
LEGACY_MODE_TO_SPEC = {
    "CH1 - CH2 (Diff)": {"op": OP_DIFF, "source_a": "CH1", "source_b": "CH2"},
    "CH1 + CH2 (Sum)": {"op": OP_SUM, "source_a": "CH1", "source_b": "CH2"},
    "CH1 * CH2 (Power W)": {"op": OP_POWER, "source_a": "CH1", "source_b": "CH2"},
    "Invert CH2 (-CH2)": {"op": OP_INVERT, "source_a": "CH2", "source_b": ""},
}


class MathContractError(ValueError):
    """Raised when a math channel cannot run on the given inputs."""


@dataclass
class MathChannelSpec:
    """Declared contract for one math trace."""

    op: str = OP_DIFF
    source_a: str = "CH1"
    source_b: str = "CH2"
    scale: float = 1.0
    offset: float = 0.0
    unit: str = ""
    enabled: bool = True
    display_scale: float = 1.0
    display_offset: float = 0.0
    color: str = "#E040FB"
    name: str = "MATH"

    def required_sources(self):
        if self.op in (OP_INVERT, OP_SCALE):
            return (self.source_a,)
        return (self.source_a, self.source_b)

    def label(self):
        a = self.source_a or "CHx"
        b = self.source_b or "CHy"
        if self.op == OP_DIFF:
            return f"{a} − {b}"
        if self.op == OP_SUM:
            return f"{a} + {b}"
        if self.op == OP_INVERT:
            return f"−{a}"
        if self.op == OP_POWER:
            return f"{a} × {b}"
        if self.op == OP_SCALE:
            unit = self.unit or "V"
            return f"{self.scale:g}·{a} + {self.offset:g} {unit}"
        return "MATH"


@dataclass
class MathResult:
    t: np.ndarray
    v: np.ndarray
    unit: str
    confidence: str
    origin: str
    label: str
    warnings: list = field(default_factory=list)
    error: str = ""
    ok: bool = True

    def __post_init__(self):
        self.t = freeze_array(self.t)
        self.v = freeze_array(self.v)


def spec_from_legacy_mode(mode):
    payload = LEGACY_MODE_TO_SPEC.get(str(mode or ""))
    if not payload:
        return None
    spec = MathChannelSpec(**payload)
    if spec.op == OP_POWER:
        spec.unit = "W"
    return spec


def _as_channel(source, name):
    if source is None:
        raise MathContractError(f"{name} is missing")
    if isinstance(source, RawChannel):
        if not source.enabled:
            raise MathContractError(f"{name} is disabled")
        if source.n < 2:
            raise MathContractError(f"{name} has fewer than 2 samples")
        return source
    raise MathContractError(f"{name} is not a raw channel")


def _align(a, b):
    warnings = []
    if a.sample_rate > 0 and b.sample_rate > 0:
        rel = abs(a.sample_rate - b.sample_rate) / max(a.sample_rate, b.sample_rate)
        if rel > 1e-6:
            raise MathContractError(
                f"sample rates differ ({a.sample_rate:g} vs {b.sample_rate:g} Hz)"
            )
    n = min(a.n, b.n)
    if n < 2:
        raise MathContractError("need at least 2 overlapping samples")
    if a.n != b.n:
        warnings.append(f"truncated to {n} overlapping samples")
    t = freeze_array(a.t[:n])
    return t, writable_copy(a.v[:n]), writable_copy(b.v[:n]), warnings


def _result_unit(spec, a, b=None):
    if spec.unit:
        return spec.unit
    if spec.op == OP_POWER:
        units = {str(a.unit or "V"), str((b.unit if b is not None else "A") or "A")}
        if units <= {"V", "A", "V/A"} or "A" in units:
            return "W"
        return "W"
    if spec.op == OP_SCALE:
        return spec.unit or a.unit or "V"
    if b is None:
        return a.unit or "V"
    if (a.unit or "V") == (b.unit or "V"):
        return a.unit or "V"
    return a.unit or "V"


def evaluate_math(spec, sources):
    """Compute one math channel from immutable source captures.

    ``sources`` maps channel names to ``RawChannel``. Inputs are never written.
    """
    spec = spec or MathChannelSpec(enabled=False)
    if not spec.enabled or spec.op not in MATH_OPS:
        return MathResult(
            t=[], v=[], unit="", confidence="B", origin="derived",
            label="MATH", error="Math channel is off", ok=False,
        )
    try:
        needed = spec.required_sources()
        loaded = []
        for name in needed:
            loaded.append(_as_channel((sources or {}).get(name), name))
        a = loaded[0]
        b = loaded[1] if len(loaded) > 1 else None
        warnings = []
        if b is None:
            t = freeze_array(a.t)
            ya = writable_copy(a.v)
            yb = None
        else:
            t, ya, yb, warnings = _align(a, b)
        if spec.op == OP_DIFF:
            y = ya - yb
        elif spec.op == OP_SUM:
            y = ya + yb
        elif spec.op == OP_INVERT:
            y = -ya
        elif spec.op == OP_POWER:
            y = ya * yb
        elif spec.op == OP_SCALE:
            y = float(spec.scale) * ya + float(spec.offset)
        else:
            raise MathContractError(f"unknown math op {spec.op}")
        tags = [a.confidence] + ([b.confidence] if b is not None else [])
        origins = [a.origin] + ([b.origin] if b is not None else [])
        origin = "derived"
        if all(item == "simulated" for item in origins):
            origin = "simulated"
        return MathResult(
            t=t,
            v=y,
            unit=_result_unit(spec, a, b),
            confidence=weaker_confidence(*tags),
            origin=origin,
            label=spec.label(),
            warnings=warnings,
            ok=True,
        )
    except MathContractError as exc:
        return MathResult(
            t=[], v=[], unit=spec.unit or "", confidence="B", origin="derived",
            label=spec.label(), error=str(exc), ok=False,
        )


def sources_from_windows(windows, *, units=None, confidences=None, origins=None, enabled=None, sample_rate=0.0):
    """Build RawChannel sources from ``{name: (t, y)}`` display/window banks."""
    units = units or {}
    confidences = confidences or {}
    origins = origins or {}
    enabled = enabled or {}
    out = {}
    for name, pair in (windows or {}).items():
        if pair is None:
            continue
        t, y = pair
        out[name] = RawChannel(
            name=name,
            t=t,
            v=y,
            unit=units.get(name, "V"),
            sample_rate=sample_rate,
            confidence=confidences.get(name, "B"),
            origin=origins.get(name, "hardware"),
            enabled=enabled.get(name, True),
        )
    return out
