"""Immutable raw capture buffers for zoom, math, and measurements.

Hardware and reference captures keep copy-on-write ``(t, V)`` arrays so
display transforms (zoom, pan, vertical offset, peak-detect drawing) never
write back into the calibrated samples.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

CONFIDENCE_TAGS = ("A", "B", "C", "D", "S")
# Lower rank is weaker evidence. Math results inherit the weakest input.
CONFIDENCE_RANK = {"A": 5, "B": 4, "C": 3, "D": 2, "S": 1}

ORIGIN_HARDWARE = "hardware"
ORIGIN_SIMULATED = "simulated"
ORIGIN_IMAGE = "image_derived"


def freeze_array(values, dtype=np.float64):
    """Return a private copy that cannot be written in place.

    An array that is already a read-only 1-D buffer of ``dtype`` is reused.
    Redisplay of a 1M-sample ring used to copy every channel again on the
    GUI thread.
    """
    arr = np.asarray(values)
    if (
        isinstance(values, np.ndarray)
        and arr.dtype == np.dtype(dtype)
        and arr.ndim == 1
        and not arr.flags.writeable
    ):
        return arr
    arr = np.array(values, dtype=dtype, copy=True).reshape(-1)
    arr.setflags(write=False)
    return arr


def writable_copy(values, dtype=np.float64):
    """A mutable working copy. Callers must not write this back to the raw buffer."""
    return np.array(values, dtype=dtype, copy=True).reshape(-1)


def time_axis(count, sample_rate, t0=0.0):
    count = int(count)
    if count <= 0:
        return freeze_array([])
    dt = 1.0 / float(sample_rate) if sample_rate and sample_rate > 0 else 0.0
    return freeze_array(float(t0) + np.arange(count, dtype=np.float64) * dt)


def weaker_confidence(*tags):
    """Return the weakest ``A/B/C/D/S`` tag. Unknown tags count as ``B``."""
    chosen = "A"
    chosen_rank = CONFIDENCE_RANK["A"]
    saw = False
    for tag in tags:
        key = str(tag or "B").strip().upper()[:1]
        if key not in CONFIDENCE_RANK:
            key = "B"
        rank = CONFIDENCE_RANK[key]
        if not saw or rank < chosen_rank:
            chosen, chosen_rank, saw = key, rank, True
    return chosen if saw else "B"


def default_confidence(origin=None, verified=False):
    origin = str(origin or ORIGIN_HARDWARE).strip().lower()
    if origin in ("simulated", "synthetic", "simulator"):
        return "S"
    if origin in ("image", "image_derived", "digitized"):
        return "C" if verified else "D"
    return "A" if verified else "B"


@dataclass(frozen=True)
class RawChannel:
    """One immutable channel capture."""

    name: str
    t: np.ndarray
    v: np.ndarray
    unit: str = "V"
    sample_rate: float = 0.0
    confidence: str = "B"
    origin: str = ORIGIN_HARDWARE
    enabled: bool = True
    meta: dict = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "t", freeze_array(self.t))
        object.__setattr__(self, "v", freeze_array(self.v))
        n = min(len(self.t), len(self.v))
        if n != len(self.t) or n != len(self.v):
            object.__setattr__(self, "t", freeze_array(self.t[:n]))
            object.__setattr__(self, "v", freeze_array(self.v[:n]))
        tag = str(self.confidence or "B").strip().upper()[:1]
        if tag not in CONFIDENCE_RANK:
            tag = "B"
        object.__setattr__(self, "confidence", tag)
        object.__setattr__(self, "unit", str(self.unit or "V"))
        object.__setattr__(self, "meta", dict(self.meta or {}))

    @property
    def n(self):
        return int(min(len(self.t), len(self.v)))

    def slice_time(self, t0, t1):
        """Inclusive time slice. Returns a new RawChannel; ``self`` is unchanged."""
        if self.n == 0:
            return self
        lo, hi = (float(t0), float(t1)) if float(t0) <= float(t1) else (float(t1), float(t0))
        mask = (self.t >= lo) & (self.t <= hi)
        if not np.any(mask):
            # Keep the nearest sample so a very tight zoom still has a point.
            mid = 0.5 * (lo + hi)
            idx = int(np.argmin(np.abs(self.t - mid)))
            mask = np.zeros(self.n, dtype=bool)
            mask[idx] = True
        return RawChannel(
            name=self.name,
            t=self.t[mask],
            v=self.v[mask],
            unit=self.unit,
            sample_rate=self.sample_rate,
            confidence=self.confidence,
            origin=self.origin,
            enabled=self.enabled,
            meta=self.meta,
        )

    def slice_index(self, start, stop):
        start = max(0, int(start))
        stop = min(self.n, int(stop))
        if stop < start:
            start, stop = stop, start
        return RawChannel(
            name=self.name,
            t=self.t[start:stop],
            v=self.v[start:stop],
            unit=self.unit,
            sample_rate=self.sample_rate,
            confidence=self.confidence,
            origin=self.origin,
            enabled=self.enabled,
            meta=self.meta,
        )


def channel_from_samples(
    name,
    samples,
    sample_rate,
    *,
    t=None,
    unit="V",
    confidence="B",
    origin=ORIGIN_HARDWARE,
    enabled=True,
    meta=None,
    t0=0.0,
):
    v = freeze_array(samples)
    if t is None:
        t_arr = time_axis(len(v), sample_rate, t0=t0)
    else:
        t_arr = freeze_array(t)
    return RawChannel(
        name=str(name),
        t=t_arr,
        v=v,
        unit=unit,
        sample_rate=float(sample_rate or 0.0),
        confidence=confidence,
        origin=origin,
        enabled=bool(enabled),
        meta=meta or {},
    )


def freeze_trace_map(traces):
    """Copy every channel array so later display work cannot mutate capture RAM."""
    frozen = {}
    for name, values in (traces or {}).items():
        frozen[name] = freeze_array(values)
    return frozen


def slice_by_time(t, y, t0, t1):
    """Slice paired arrays to ``[t0, t1]`` without mutating the inputs."""
    t = np.asarray(t, dtype=np.float64).reshape(-1)
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = min(len(t), len(y))
    t, y = t[:n], y[:n]
    if n == 0:
        return t, y
    lo, hi = (float(t0), float(t1)) if float(t0) <= float(t1) else (float(t1), float(t0))
    mask = (t >= lo) & (t <= hi)
    if not np.any(mask):
        mid = 0.5 * (lo + hi)
        idx = int(np.argmin(np.abs(t - mid)))
        return t[idx:idx + 1], y[idx:idx + 1]
    return t[mask], y[mask]


def index_window_for_times(n, dt, span, t0, t1):
    """Map a display-time window onto sample indices of a centered trace.

    Display time is ``i * dt``, matching ``WaveformView._display_time``.
    A short capture is not centered on a wider timebase.
    """
    n = int(n)
    if n <= 0:
        return 0, 0
    dt = float(dt) if dt else 0.0
    data_span = float(max(0, n - 1)) * dt
    pad = 0.0
    lo, hi = (float(t0), float(t1)) if float(t0) <= float(t1) else (float(t1), float(t0))
    if dt <= 0:
        return 0, n
    start = int(np.floor((lo - pad) / dt + 1e-12))
    stop = int(np.ceil((hi - pad) / dt - 1e-12)) + 1
    start = max(0, min(n, start))
    stop = max(start, min(n, stop))
    if stop <= start:
        mid = int(np.clip(round((0.5 * (lo + hi) - pad) / dt), 0, n - 1))
        return mid, mid + 1
    return start, stop
