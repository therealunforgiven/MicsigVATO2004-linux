"""Local-only launch counter and occasional Quick Tips.

Nothing here is sent off the machine. Tips stay hidden on the first launches
and stop entirely when the user turns them off.
"""

from __future__ import annotations

import random

LAUNCH_COUNT_KEY = "launch_count"
TIPS_DISABLED_KEY = "tips_disabled"
TIPS_MIN_LAUNCHES = 3

QUICK_TIPS = (
    "Uncheck All next to Timebase, then check CH1–CH4 to set ms/div on just those channels. Click All to lock them together again.",
    "Drag a color-coded zero marker on the left gutter, or Alt-drag a trace, to move a channel up or down. Measurements stay on the real samples.",
    "Click Box Zoom, or Shift-drag on the plot, to zoom a time window. Reset Zoom restores the full capture.",
)


def _as_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def read_launch_count(settings):
    return max(0, _as_int(settings.value(LAUNCH_COUNT_KEY, 0), 0))


def tips_disabled(settings):
    return _as_bool(settings.value(TIPS_DISABLED_KEY, False))


def record_launch(settings):
    """Increment the local launch count and return the new value."""
    count = read_launch_count(settings) + 1
    settings.setValue(LAUNCH_COUNT_KEY, count)
    settings.sync()
    return count


def set_tips_disabled(settings, disabled=True):
    settings.setValue(TIPS_DISABLED_KEY, bool(disabled))
    settings.sync()
    return bool(disabled)


def should_show_tip(launch_count, disabled=False, minimum=TIPS_MIN_LAUNCHES):
    """Never on the first launches. One tip after the app has been opened a few times."""
    if disabled:
        return False
    return int(launch_count) >= int(minimum)


def pick_tip(rng=None, tips=None):
    choices = tuple(tips or QUICK_TIPS)
    if not choices:
        return ""
    picker = rng.choice if rng is not None else random.choice
    return str(picker(choices))


def tip_for_launch(settings, rng=None):
    """Record this launch and maybe return one short tip."""
    count = record_launch(settings)
    if not should_show_tip(count, disabled=tips_disabled(settings)):
        return None
    return pick_tip(rng=rng)
