"""Display-only view slicing for split panes and per-channel timebases.

Hardware capture, triggering, and the raw ``(t, V)`` buffer stay unchanged.
Every helper returns a window into those samples; it never writes them.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from capture_buffer import index_window_for_times, slice_by_time
from reference_math import TIMEBASE_LABELS, timebase_to_us

MODE_LINKED = "linked"
MODE_LINKED_SPLIT = "linked_split"
MODE_UNLOCKED = "unlocked"
VIEW_MODES = (MODE_LINKED, MODE_LINKED_SPLIT, MODE_UNLOCKED)

DIVISIONS = 10
CHANNEL_NAMES = tuple(f"CH{i}" for i in range(1, 9))


def ms_per_div_from_label(label):
    """Convert a toolbar timebase label into milliseconds per division."""
    return float(timebase_to_us(label)) / 1000.0


def us_from_ms_per_div(ms_per_div):
    return float(ms_per_div) * 1000.0


def span_seconds(ms_per_div, divisions=DIVISIONS):
    """Ten divisions of ``ms_per_div``, in seconds."""
    return max(float(ms_per_div), 1e-12) * 1e-3 * float(divisions)


def nearest_timebase_label(ms_per_div):
    """Pick the listed timebase closest to ``ms_per_div``."""
    target_us = us_from_ms_per_div(ms_per_div)
    best = TIMEBASE_LABELS[0]
    best_err = None
    for label in TIMEBASE_LABELS:
        err = abs(timebase_to_us(label) - target_us)
        if best_err is None or err < best_err:
            best, best_err = label, err
    return best


def format_ms_per_div(ms_per_div):
    """Short badge text such as ``1 ms/div`` or ``100 us/div``."""
    return nearest_timebase_label(ms_per_div)


def capture_span_seconds(n, sample_rate):
    n = int(n)
    rate = float(sample_rate or 0.0)
    if n <= 1 or rate <= 0:
        return 0.0
    return float(n - 1) / rate


def clamp_span(requested_span, available_span):
    requested = max(float(requested_span), 1e-15)
    available = max(float(available_span), 0.0)
    if available <= 0:
        return requested
    return min(requested, available)


def window_for_span(n, sample_rate, span_s, pan_frac=1.0):
    """Index window of ``span_s`` inside an ``n``-sample capture.

    ``pan_frac`` 0.0 is the oldest samples, 1.0 is the newest (live).
    The raw arrays are not touched.
    """
    n = int(n)
    if n <= 0:
        return 0, 0
    rate = float(sample_rate or 0.0)
    dt = 1.0 / rate if rate > 0 else 2e-8
    available = capture_span_seconds(n, rate) if rate > 0 else float(max(0, n - 1)) * dt
    span = clamp_span(span_s, available if available > 0 else span_s)
    max_pts = max(1, int(round(span * rate))) if rate > 0 else n
    max_pts = min(n, max(1, max_pts))
    pan = min(max(float(pan_frac), 0.0), 1.0)
    start = int(round(pan * max(0, n - max_pts)))
    stop = min(n, start + max_pts)
    start = max(0, stop - max_pts)
    return start, stop


def slice_samples(y, sample_rate, span_s, pan_frac=1.0):
    """Return ``(t, y_slice, start, stop)`` for a display window.

    ``y`` is left unchanged. Times are capture times, starting at 0 for the
    first sample of the raw buffer.
    """
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    n = int(len(y))
    start, stop = window_for_span(n, sample_rate, span_s, pan_frac=pan_frac)
    rate = float(sample_rate or 0.0)
    dt = 1.0 / rate if rate > 0 else 2e-8
    sl = y[start:stop]
    t = (np.arange(start, stop, dtype=np.float64) * dt) if stop > start else np.zeros(0)
    return t, sl, start, stop


def slice_time_window(t, y, t0, t1):
    """Inclusive time slice. Inputs stay unchanged."""
    return slice_by_time(t, y, t0, t1)


def detail_window(overview_t0, overview_t1, detail_span, center=None):
    """Place a detail span inside an overview span. Times stay locked."""
    o0 = float(overview_t0)
    o1 = float(overview_t1)
    if o1 < o0:
        o0, o1 = o1, o0
    overview_span = max(o1 - o0, 1e-15)
    span = min(max(float(detail_span), 1e-15), overview_span)
    if center is None:
        center = 0.5 * (o0 + o1)
    center = min(max(float(center), o0), o1)
    t0 = center - 0.5 * span
    t1 = t0 + span
    if t0 < o0:
        t0 = o0
        t1 = o0 + span
    if t1 > o1:
        t1 = o1
        t0 = o1 - span
    return t0, t1


def timebases_differ(channel_ms, enabled=None):
    """True when two or more enabled channels have different ms/div."""
    values = []
    names = list(channel_ms or {})
    for name in names:
        if isinstance(enabled, dict):
            if name not in enabled or not enabled[name]:
                continue
        elif enabled is not None and isinstance(enabled, (list, tuple)):
            idx = CHANNEL_NAMES.index(name) if name in CHANNEL_NAMES else -1
            if idx < 0 or idx >= len(enabled) or not enabled[idx]:
                continue
        values.append(round(float(channel_ms[name]), 9))
    return len(set(values)) > 1


def source_timebase_ms(source, channel_ms, compare_channel="CH1"):
    """Display ms/div for a compare source. Refs follow the live channel they sit on."""
    name = str(source or "")
    channel_ms = channel_ms or {}
    if name.startswith("CH") and name in channel_ms:
        return float(channel_ms[name])
    if name in ("Ref A", "Ref B", "REF"):
        return float(channel_ms.get(compare_channel, 1.0) or 1.0)
    return float(channel_ms.get(name, 1.0) or 1.0)


def compare_needs_unlocked_stamp(source_a, source_b, channel_ms, compare_channel="CH1"):
    """True when the two compared sources are not on the same display timebase."""
    a = source_timebase_ms(source_a, channel_ms, compare_channel)
    b = source_timebase_ms(source_b, channel_ms, compare_channel)
    return abs(a - b) > 1e-9


def unlocked_from_selection(all_checked, selected_names, channel_count=4):
    """All checked keeps channels locked. A subset unlocks the timebase."""
    if all_checked:
        return False
    names = [str(n) for n in (selected_names or [])]
    count = 8 if int(channel_count) >= 8 else 4
    full = [f"CH{i}" for i in range(1, count + 1)]
    if not names:
        return False
    return set(names) != set(full)


@dataclass
class ChannelView:
    name: str
    enabled: bool = True
    offset: float = 0.0
    unit: str = "V"
    ms_per_div: float = 1.0


@dataclass
class ViewLayout:
    """JSON-serializable display layout. Does not describe hardware capture."""

    name: str = "Linked"
    mode: str = MODE_LINKED
    capture_timebase: str = "1 ms/div"
    overview_ms_per_div: float = 1.0
    detail_ms_per_div: float = 1.0
    detail_center_frac: float = 0.5
    channels: dict = field(default_factory=dict)
    monitor_layout: str = "all-on-one"
    monitor_arrange: str = "stacked"
    channel_monitors: dict = field(default_factory=dict)

    def channel(self, name):
        item = self.channels.get(str(name))
        if isinstance(item, ChannelView):
            return item
        if isinstance(item, dict):
            return ChannelView(
                name=str(name),
                enabled=bool(item.get("enabled", True)),
                offset=float(item.get("offset", 0.0) or 0.0),
                unit=str(item.get("unit") or "V"),
                ms_per_div=float(item.get("ms_per_div", self.overview_ms_per_div) or 1.0),
            )
        return ChannelView(name=str(name), ms_per_div=float(self.overview_ms_per_div))

    def channel_ms_map(self, count=4):
        out = {}
        for i in range(1, int(count) + 1):
            name = f"CH{i}"
            out[name] = float(self.channel(name).ms_per_div)
        return out

    def to_dict(self):
        channels = {}
        for name, item in (self.channels or {}).items():
            view = item if isinstance(item, ChannelView) else self.channel(name)
            channels[str(name)] = {
                "enabled": bool(view.enabled),
                "offset": float(view.offset),
                "unit": str(view.unit or "V"),
                "ms_per_div": float(view.ms_per_div),
            }
        mode = self.mode if self.mode in VIEW_MODES else MODE_LINKED
        return {
            "name": str(self.name or "Layout"),
            "mode": mode,
            "capture_timebase": str(self.capture_timebase or "1 ms/div"),
            "overview_ms_per_div": float(self.overview_ms_per_div),
            "detail_ms_per_div": float(self.detail_ms_per_div),
            "detail_center_frac": float(self.detail_center_frac),
            "channels": channels,
            "monitor_layout": str(self.monitor_layout or "all-on-one"),
            "monitor_arrange": str(self.monitor_arrange or "stacked"),
            "channel_monitors": {
                str(name): 1 if int(value or 0) else 0
                for name, value in dict(self.channel_monitors or {}).items()
            },
        }

    @classmethod
    def from_dict(cls, data):
        data = dict(data or {})
        mode = str(data.get("mode") or MODE_LINKED)
        if mode not in VIEW_MODES:
            mode = MODE_LINKED
        overview = float(data.get("overview_ms_per_div") or ms_per_div_from_label(
            data.get("capture_timebase") or "1 ms/div"
        ))
        detail = float(data.get("detail_ms_per_div") or overview)
        layout = cls(
            name=str(data.get("name") or "Layout"),
            mode=mode,
            capture_timebase=str(data.get("capture_timebase") or nearest_timebase_label(overview)),
            overview_ms_per_div=overview,
            detail_ms_per_div=detail,
            detail_center_frac=min(max(float(data.get("detail_center_frac", 0.5) or 0.5), 0.0), 1.0),
            monitor_layout=str(data.get("monitor_layout") or "all-on-one"),
            monitor_arrange=str(data.get("monitor_arrange") or "stacked"),
            channel_monitors=dict(data.get("channel_monitors") or {}),
        )
        raw_channels = data.get("channels") or {}
        if isinstance(raw_channels, list):
            mapped = {}
            for item in raw_channels:
                if isinstance(item, dict) and item.get("name"):
                    mapped[str(item["name"])] = item
            raw_channels = mapped
        for name, item in dict(raw_channels).items():
            if not str(name).startswith("CH"):
                continue
            if isinstance(item, ChannelView):
                layout.channels[str(name)] = item
                continue
            item = dict(item or {})
            layout.channels[str(name)] = ChannelView(
                name=str(name),
                enabled=bool(item.get("enabled", True)),
                offset=float(item.get("offset", 0.0) or 0.0),
                unit=str(item.get("unit") or "V"),
                ms_per_div=float(item.get("ms_per_div", overview) or overview),
            )
        return layout


def linked_layout(timebase_label="1 ms/div", count=4):
    ms = ms_per_div_from_label(timebase_label)
    layout = ViewLayout(
        name="Linked",
        mode=MODE_LINKED,
        capture_timebase=str(timebase_label),
        overview_ms_per_div=ms,
        detail_ms_per_div=ms,
    )
    for i in range(1, int(count) + 1):
        layout.channels[f"CH{i}"] = ChannelView(name=f"CH{i}", ms_per_div=ms)
    return layout


def apply_timebase_to_channels(channel_ms, selected, ms_per_div, all_channels):
    """Set ms/div on ``selected`` channels. ``all_channels`` is the full name list."""
    updated = dict(channel_ms or {})
    names = list(all_channels or [])
    targets = list(selected or names)
    value = float(ms_per_div)
    for name in names:
        updated.setdefault(name, value)
    for name in targets:
        if name in names or str(name).startswith("CH"):
            updated[str(name)] = value
    return updated


def snap_channels_together(channel_ms, ms_per_div, all_channels):
    value = float(ms_per_div)
    return {str(name): value for name in (all_channels or channel_ms or {})}


def index_window_for_view(n, dt, span, t0, t1):
    """Reuse the shared viewport index mapper."""
    return index_window_for_times(n, dt, span, t0, t1)


def find_trigger_time(y, sample_rate, level, slope="r", which="last"):
    """Capture time of a trigger-level crossing. Display only.

    Times match ``slice_samples``: 0 is the first sample of the raw buffer.
    ``which`` is ``last`` (the latest crossing, for a live window) or ``first``.
    Returns ``None`` when the trace never crosses ``level``.
    """
    y = np.asarray(y, dtype=np.float64).reshape(-1)
    rate = float(sample_rate or 0.0)
    if len(y) < 2 or rate <= 0:
        return None
    level = float(level)
    slope = str(slope or "r").lower()[:1]
    prev = y[:-1]
    nxt = y[1:]
    rising = (prev < level) & (nxt >= level)
    falling = (prev > level) & (nxt <= level)
    if slope == "f":
        hits = np.flatnonzero(falling)
    elif slope == "e":
        hits = np.flatnonzero(rising | falling)
    else:
        hits = np.flatnonzero(rising)
    if len(hits) == 0:
        return None
    i = int(hits[-1] if str(which) != "first" else hits[0])
    y0 = float(y[i])
    y1 = float(y[i + 1])
    frac = 0.0 if y1 == y0 else (level - y0) / (y1 - y0)
    frac = min(max(frac, 0.0), 1.0)
    return (float(i) + frac) / rate


def window_timebase_values(channel_ms, names):
    """ms/div values for the named channels on one window."""
    values = []
    for name in names or []:
        values.append(float((channel_ms or {}).get(name, 1.0) or 1.0))
    return values


def window_timebase_label(channel_ms, names):
    """Shared ms/div text for a window, or ``mixed ms/div``."""
    values = window_timebase_values(channel_ms, names)
    if not values:
        return "—"
    rounded = {round(v, 9) for v in values}
    if len(rounded) == 1:
        return format_ms_per_div(values[0])
    return "mixed ms/div"


def windows_are_time_linked(main_ms, detached_ms, unlocked=False):
    """True when both windows share one time axis."""
    if unlocked:
        return False
    main_vals = [round(float(v), 9) for v in (main_ms or [])]
    det_vals = [round(float(v), 9) for v in (detached_ms or [])]
    if not main_vals or not det_vals:
        return not unlocked
    if len(set(main_vals)) != 1 or len(set(det_vals)) != 1:
        return False
    return main_vals[0] == det_vals[0]


def format_cursor_delta(t1, t2):
    """Matching delta-time readout for linked T1/T2 cursors."""
    dt = abs(float(t2) - float(t1))
    return f"Δt {dt * 1000.0:.3f} ms"
