"""Trigger marker and linked T1/T2 time cursors on a plot widget.

Times are capture times, the same axis ``slice_samples`` uses. Dragging a
cursor reports the new time so every window can follow.
"""

from __future__ import annotations

import pyqtgraph as pg
from PyQt6.QtCore import Qt

TRIG_PEN = pg.mkPen("#FF6D00", width=1.4, style=Qt.PenStyle.DashLine)
CURSOR_PEN = pg.mkPen("#40C4FF", width=1.2, style=Qt.PenStyle.DotLine)


class PlotTimeMarks:
    """One trigger line and two time cursors on a single plot."""

    def __init__(self, plot, on_cursor=None, on_place=None):
        self.plot = plot
        self._on_cursor = on_cursor
        self._on_place = on_place
        self._syncing = False
        self.trig = pg.InfiniteLine(
            pos=0.0,
            angle=90,
            movable=False,
            pen=TRIG_PEN,
            label="TRIG",
            labelOpts={"color": "#FF6D00", "position": 0.92},
        )
        self.t1 = pg.InfiniteLine(
            pos=0.0,
            angle=90,
            movable=True,
            pen=CURSOR_PEN,
            label="T1",
            labelOpts={"color": "#40C4FF", "position": 0.08},
        )
        self.t2 = pg.InfiniteLine(
            pos=0.0,
            angle=90,
            movable=True,
            pen=CURSOR_PEN,
            label="T2",
            labelOpts={"color": "#40C4FF", "position": 0.18},
        )
        for item in (self.trig, self.t1, self.t2):
            item.setZValue(20)
            item.setVisible(False)
            plot.addItem(item)
        self.t1.sigPositionChanged.connect(lambda *_: self._emit_cursor("t1"))
        self.t2.sigPositionChanged.connect(lambda *_: self._emit_cursor("t2"))
        scene = plot.scene()
        if scene is not None:
            scene.sigMouseClicked.connect(self._on_click)

    def trigger_time(self):
        return float(self.trig.value())

    def cursor_times(self):
        return float(self.t1.value()), float(self.t2.value())

    def set_trigger(self, t, visible):
        show = bool(visible) and t is not None
        self.trig.setVisible(show)
        if t is None:
            return
        self._syncing = True
        try:
            self.trig.setValue(float(t))
        finally:
            self._syncing = False

    def set_cursors(self, t1, t2, visible):
        show = bool(visible) and t1 is not None and t2 is not None
        self.t1.setVisible(show)
        self.t2.setVisible(show)
        if t1 is None or t2 is None:
            return
        self._syncing = True
        try:
            self.t1.setValue(float(t1))
            self.t2.setValue(float(t2))
        finally:
            self._syncing = False

    def _emit_cursor(self, which):
        if self._syncing or self._on_cursor is None:
            return
        if which == "t1" and not self.t1.isVisible():
            return
        if which == "t2" and not self.t2.isVisible():
            return
        self._on_cursor(which, float(self.t1.value()), float(self.t2.value()))

    def _on_click(self, event):
        if self._on_place is None or not self.t1.isVisible():
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        pos = event.scenePos()
        if not self.plot.sceneBoundingRect().contains(pos):
            return
        mouse = self.plot.getViewBox().mapSceneToView(pos)
        t = float(mouse.x())
        t1, t2 = self.cursor_times()
        which = "t1" if abs(t - t1) <= abs(t - t2) else "t2"
        if which == "t1":
            t1 = t
        else:
            t2 = t
        self.set_cursors(t1, t2, True)
        self._on_place(which, t1, t2)


def marks_for(plot, on_cursor=None, on_place=None):
    """Return the overlay already attached to ``plot``, or create one."""
    existing = getattr(plot, "_time_marks", None)
    if existing is not None:
        if on_cursor is not None:
            existing._on_cursor = on_cursor
        if on_place is not None:
            existing._on_place = on_place
        return existing
    marks = PlotTimeMarks(plot, on_cursor=on_cursor, on_place=on_place)
    plot._time_marks = marks
    return marks
