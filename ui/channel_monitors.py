"""4-channel dual-monitor assignment, panes, and a detachable plot window.

The second window draws the same live capture already in memory. It does
not open the scope or start another USB session.
"""

from __future__ import annotations

import os

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import QMimeData, Qt, pyqtSignal
from PyQt6.QtGui import QDrag, QGuiApplication
from PyQt6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from app_icon import apply_window_icon
from channel_layout import apply_display_offset
from time_overlay import marks_for
from view_layer import (
    MODE_LINKED_SPLIT,
    MODE_UNLOCKED,
    format_cursor_delta,
    format_ms_per_div,
    slice_samples,
    span_seconds,
    timebases_differ,
    window_timebase_label,
    window_timebase_values,
    windows_are_time_linked,
)
from view_widgets import LinkedSplitView, UnlockedLaneView, _draw_xy
from waveform_view import CH_COLORS, ChannelZeroHandle

TIME_LINKED = "Time-linked"
TIME_UNLOCKED = "Unlocked"
LINKED_STYLE = (
    "background: #1F6F3A; color: #D8F5E1; font-weight: bold; padding: 3px 8px; border-radius: 4px;"
)
UNLOCKED_STYLE = (
    "background: #9E6A03; color: #FFF8C5; font-weight: bold; padding: 3px 8px; border-radius: 4px;"
)

PRESET_ALL_ONE = "all-on-one"
PRESET_2_2_SIDE = "2+2-side"
PRESET_2_2_STACK = "2+2-stacked"
PRESET_1_3 = "1+3"
MONITOR_PRESETS = (PRESET_ALL_ONE, PRESET_2_2_SIDE, PRESET_2_2_STACK, PRESET_1_3)

PRESET_LABELS = {
    PRESET_ALL_ONE: "All on one",
    PRESET_2_2_SIDE: "2+2 side by side",
    PRESET_2_2_STACK: "2+2 stacked",
    PRESET_1_3: "1+3",
}

MIME_CHANNEL = "application/x-micsig-channel"
SIMULATE_ENV = "MICSIG_SIMULATE_SECOND_SCREEN"


def screen_count():
    app = QGuiApplication.instance()
    if app is None:
        return 1
    return max(1, len(app.screens()))


def second_monitor_available(simulate=None):
    if simulate is None:
        simulate = os.environ.get(SIMULATE_ENV, "").strip() in ("1", "true", "yes")
    return bool(simulate) or screen_count() >= 2


def default_monitors(count=4):
    return {f"CH{i}": 0 for i in range(1, int(count) + 1)}


def monitors_for_preset(preset, count=4):
    count = 8 if int(count) >= 8 else 4
    monitors = default_monitors(count)
    if preset == PRESET_2_2_SIDE or preset == PRESET_2_2_STACK:
        for i in range(1, count + 1):
            monitors[f"CH{i}"] = 0 if i <= (count // 2) else 1
    elif preset == PRESET_1_3:
        monitors["CH1"] = 0
        for i in range(2, count + 1):
            monitors[f"CH{i}"] = 1
    return monitors


def normalize_monitors(raw, count=4):
    count = 8 if int(count) >= 8 else 4
    out = default_monitors(count)
    if isinstance(raw, dict):
        for name, value in raw.items():
            key = str(name)
            if key in out:
                out[key] = 1 if int(value or 0) else 0
    return out


def fallback_monitors(monitors, second_available):
    monitors = dict(monitors or {})
    if second_available:
        return monitors
    return {name: 0 for name in monitors}


def channels_on_monitor(monitors, monitor, enabled=None, count=4):
    names = []
    for i in range(1, int(count) + 1):
        name = f"CH{i}"
        if int((monitors or {}).get(name, 0)) != int(monitor):
            continue
        if enabled is not None:
            idx = i - 1
            if idx < len(enabled) and not enabled[idx]:
                continue
        names.append(name)
    return names


def place_on_second_screen(window, simulate=False):
    """Move ``window`` onto the second screen when one exists."""
    app = QGuiApplication.instance()
    if app is None:
        return False
    screens = app.screens()
    if len(screens) >= 2:
        geo = screens[1].availableGeometry()
        window.setGeometry(geo.adjusted(40, 40, -40, -40))
        return True
    if simulate:
        geo = window.geometry()
        window.move(geo.x() + 80, geo.y() + 60)
        return True
    return False


class ChannelPane(QWidget):
    """One channel plot that can be dragged to the other window."""

    move_requested = pyqtSignal(str)
    bring_back_requested = pyqtSignal(str)
    cursor_moved = pyqtSignal(str, float, float)
    offset_changed = pyqtSignal(str, float)
    handle_drag = pyqtSignal(str, str)

    def __init__(self, name, detached=False, parent=None):
        super().__init__(parent)
        self.channel_name = str(name)
        self.detached = bool(detached)
        self._press = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        self.header = QLabel(self.channel_name)
        color = CH_COLORS.get(self.channel_name, "#E6EDF3")
        self.header.setStyleSheet(f"color: {color}; font-weight: bold; padding: 2px 4px;")
        self.header.setToolTip("Drag this channel to the other monitor, or right-click.")
        lay.addWidget(self.header)
        self.plot = pg.PlotWidget()
        self.plot.setBackground("#121417")
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setMenuEnabled(False)
        self.plot.getViewBox().setMouseEnabled(x=False, y=False)
        self.curve = self.plot.plot([], [], pen=pg.mkPen(color=color, width=1.35))
        self.marks = marks_for(
            self.plot,
            on_cursor=self._on_cursor,
            on_place=self._on_cursor,
        )
        self._offset = 0.0
        self._last_draw = None
        self.handle = ChannelZeroHandle(self.channel_name, color)
        self.handle.set_drag_hook(self._on_handle_drag_hook)
        self.handle.sigPositionChanged.connect(self._on_handle_moved)
        self.handle.sigPositionChangeFinished.connect(self._on_handle_moved)
        self.plot.addItem(self.handle)
        lay.addWidget(self.plot, stretch=1)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.header.installEventFilter(self)
        self.header.setToolTip("Right-click to move this channel, or drag the triangle handle.")
        self.setAcceptDrops(False)

    def _on_cursor(self, which, t1, t2):
        self.cursor_moved.emit(str(which), float(t1), float(t2))

    def set_stamp(self, ms_per_div, unlocked=False):
        text = f"{self.channel_name}   {format_ms_per_div(ms_per_div)}"
        if unlocked:
            text += "   UNLOCKED TIME"
        self.header.setText(text)

    def set_time_marks(self, trigger_t, trigger_on, t1, t2, cursors_on):
        self.marks.set_trigger(trigger_t, trigger_on)
        self.marks.set_cursors(t1, t2, cursors_on)

    def trigger_time(self):
        if not self.marks.trig.isVisible():
            return None
        return self.marks.trigger_time()

    def cursor_times(self):
        if not self.marks.t1.isVisible():
            return None
        return self.marks.cursor_times()

    def _handle_x(self):
        xr = self.plot.viewRange()[0]
        return float(min(xr[0], xr[1]))

    def set_offset(self, offset):
        self._offset = float(offset)
        self._sync_handle()

    def _sync_handle(self):
        self.handle.blockSignals(True)
        self.handle.setPos(self._handle_x(), float(self._offset))
        self.handle.blockSignals(False)
        self.handle.setVisible(True)

    def _on_handle_drag_hook(self, phase, name):
        self.handle_drag.emit(str(phase), str(name))

    def _on_handle_moved(self, *_args):
        y = float(self.handle.pos().y())
        self._offset = y
        if abs(float(self.handle.pos().x()) - self._handle_x()) > 1e-12:
            self.handle.blockSignals(True)
            self.handle.setPos(self._handle_x(), y)
            self.handle.blockSignals(False)
        if self._last_draw is not None:
            raw, rate, ms, pan, _old = self._last_draw
            self.draw(raw, rate, ms, pan_frac=pan, offset=y)
        self.offset_changed.emit(self.channel_name, y)

    def draw(self, y, sample_rate, ms_per_div, pan_frac=1.0, offset=0.0):
        y = np.asarray(y, dtype=np.float64).reshape(-1)
        self._last_draw = (y, sample_rate, ms_per_div, pan_frac, offset)
        self._offset = float(offset)
        t, sl, _a, _b = slice_samples(y, sample_rate, span_seconds(ms_per_div), pan_frac=pan_frac)
        sl = apply_display_offset(sl, offset)
        td, yd = _draw_xy(t, sl)
        self.curve.setData(td, yd)
        if len(t):
            self.plot.setXRange(float(t[0]), float(t[-1]), padding=0)
        if len(sl):
            lo, hi = float(np.min(sl)), float(np.max(sl))
            pad = 0.1 * max(hi - lo, 0.1)
            self.plot.setYRange(lo - pad, hi + pad, padding=0)
        self._sync_handle()
        return (float(t[0]), float(t[-1])) if len(t) else None

    def eventFilter(self, obj, event):
        if obj is self.header:
            if event.type() == event.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._press = event.position()
            elif event.type() == event.Type.MouseMove and self._press is not None:
                if (event.position() - self._press).manhattanLength() >= 8:
                    self._start_drag()
                    self._press = None
            elif event.type() == event.Type.MouseButtonRelease:
                self._press = None
        return super().eventFilter(obj, event)

    def _start_drag(self):
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(MIME_CHANNEL, self.channel_name.encode("utf-8"))
        mime.setText(self.channel_name)
        drag.setMimeData(mime)
        drag.exec(Qt.DropAction.MoveAction)

    def _menu(self, pos):
        menu = QMenu(self)
        if self.detached:
            act = menu.addAction("Bring back")
            act.triggered.connect(lambda: self.bring_back_requested.emit(self.channel_name))
        else:
            act = menu.addAction("Move to other monitor")
            act.triggered.connect(lambda: self.move_requested.emit(self.channel_name))
        menu.exec(self.mapToGlobal(pos))


class ChannelBoard(QWidget):
    """Side-by-side or stacked channel panes for one monitor."""

    channel_dropped = pyqtSignal(str)
    move_requested = pyqtSignal(str)
    bring_back_requested = pyqtSignal(str)
    cursor_moved = pyqtSignal(str, float, float)
    offset_changed = pyqtSignal(str, float)
    handle_drag = pyqtSignal(str, str)

    def __init__(self, detached=False, parent=None):
        super().__init__(parent)
        self.detached = bool(detached)
        self.arrange = "stacked"
        self.panes = {}
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(3)
        self.setAcceptDrops(True)

    def set_arrange(self, arrange):
        self.arrange = "side" if str(arrange) == "side" else "stacked"
        self._rebuild(list(self.panes))

    def set_channels(self, names):
        names = [str(n) for n in names]
        for name in list(self.panes):
            if name not in names:
                pane = self.panes.pop(name)
                pane.setParent(None)
                pane.deleteLater()
        for name in names:
            if name not in self.panes:
                pane = ChannelPane(name, detached=self.detached, parent=self)
                pane.move_requested.connect(self.move_requested.emit)
                pane.bring_back_requested.connect(self.bring_back_requested.emit)
                pane.cursor_moved.connect(self.cursor_moved.emit)
                pane.offset_changed.connect(self.offset_changed.emit)
                pane.handle_drag.connect(self.handle_drag.emit)
                self.panes[name] = pane
        self._rebuild(names)

    def set_time_marks(self, trigger_t, trigger_on, t1, t2, cursors_on):
        for pane in self.panes.values():
            pane.set_time_marks(trigger_t, trigger_on, t1, t2, cursors_on)

    def trigger_times(self):
        times = []
        for pane in self.panes.values():
            t = pane.trigger_time()
            if t is not None:
                times.append(t)
        return times

    def cursor_times(self):
        for pane in self.panes.values():
            times = pane.cursor_times()
            if times is not None:
                return times
        return None

    def _rebuild(self, names):
        while self._layout.count():
            item = self._layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(self)
        if self.arrange == "side" and names:
            row_host = QWidget(self)
            row = QHBoxLayout(row_host)
            row.setContentsMargins(0, 0, 0, 0)
            for name in names:
                row.addWidget(self.panes[name])
            self._layout.addWidget(row_host)
        else:
            for name in names:
                self._layout.addWidget(self.panes[name])

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME_CHANNEL) or event.mimeData().hasText():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event):
        raw = bytes(event.mimeData().data(MIME_CHANNEL)).decode("utf-8") if event.mimeData().hasFormat(MIME_CHANNEL) else event.mimeData().text()
        name = str(raw or "").strip()
        if name.startswith("CH"):
            self.channel_dropped.emit(name)
            event.acceptProposedAction()
        else:
            event.ignore()


class DetachedScopeWindow(QMainWindow):
    """Second window for channels moved off the main scope. Same capture, no USB."""

    channel_dropped = pyqtSignal(str)
    bring_back_requested = pyqtSignal(str)
    closed = pyqtSignal()
    cursor_moved = pyqtSignal(str, float, float)
    offset_changed = pyqtSignal(str, float)
    handle_drag = pyqtSignal(str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Car Computer Scope — second monitor")
        apply_window_icon(self)
        self.resize(900, 560)
        self.setAcceptDrops(True)
        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(4, 4, 4, 4)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        self.timebase_label = QLabel("1 ms/div")
        self.timebase_label.setObjectName("detachedTimebaseLabel")
        self.timebase_label.setStyleSheet("color: #E6EDF3; font-weight: bold; padding: 3px 8px;")
        self.link_badge = QLabel(TIME_LINKED)
        self.link_badge.setObjectName("detachedTimeLinkBadge")
        self.link_badge.setStyleSheet(LINKED_STYLE)
        self.delta_label = QLabel("")
        self.delta_label.setObjectName("detachedDeltaLabel")
        self.delta_label.setStyleSheet("color: #40C4FF; font-weight: bold; padding: 3px 8px;")
        self.badge = QLabel("UNLOCKED TIME")
        self.badge.setStyleSheet(UNLOCKED_STYLE)
        self.badge.hide()
        header.addWidget(self.timebase_label)
        header.addWidget(self.link_badge)
        header.addWidget(self.delta_label)
        header.addWidget(self.badge)
        header.addStretch(1)
        lay.addLayout(header)
        self.board = ChannelBoard(detached=True)
        self.split = LinkedSplitView()
        self.unlocked = UnlockedLaneView()
        self.split.hide()
        self.unlocked.hide()
        lay.addWidget(self.board, stretch=1)
        lay.addWidget(self.split, stretch=1)
        lay.addWidget(self.unlocked, stretch=1)
        self.board.channel_dropped.connect(self.channel_dropped.emit)
        self.board.bring_back_requested.connect(self.bring_back_requested.emit)
        self.board.cursor_moved.connect(self.cursor_moved.emit)
        self.split.cursor_moved.connect(self.cursor_moved.emit)
        self.unlocked.cursor_moved.connect(self.cursor_moved.emit)
        self.board.offset_changed.connect(self.offset_changed.emit)
        self.board.handle_drag.connect(self.handle_drag.emit)
        self.drop_preview = None
        self._closed = False
        self._time_linked = True

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MIME_CHANNEL) or event.mimeData().hasText():
            event.acceptProposedAction()

    def dropEvent(self, event):
        raw = bytes(event.mimeData().data(MIME_CHANNEL)).decode("utf-8") if event.mimeData().hasFormat(MIME_CHANNEL) else event.mimeData().text()
        name = str(raw or "").strip()
        if name.startswith("CH"):
            self.channel_dropped.emit(name)
            event.acceptProposedAction()

    def show_mode(self, mode, channels, arrange="stacked"):
        split = mode == MODE_LINKED_SPLIT
        unlocked = mode == MODE_UNLOCKED
        self.split.setVisible(split)
        self.unlocked.setVisible(unlocked)
        self.board.setVisible(not split and not unlocked)
        if not split and not unlocked:
            self.board.set_arrange(arrange)
            self.board.set_channels(channels)

    def draw(
        self,
        traces,
        enabled,
        sample_rate,
        channels,
        channel_ms,
        mode,
        overview_ms,
        detail_ms,
        detail_center_frac,
        pan_frac,
        offsets,
        probe_mults,
        refs,
        arrange="stacked",
        main_channel_ms=None,
        main_channels=None,
        trigger_t=None,
        trigger_on=False,
        cursor_t1=None,
        cursor_t2=None,
        cursors_on=False,
        unlocked_mode=False,
    ):
        if self._closed or not self.isVisible() or self.isMinimized():
            return False
        traces = traces or {}
        filtered = {name: traces[name] for name in channels if name in traces}
        flags = []
        for i in range(8):
            name = f"CH{i + 1}"
            on = name in channels and i < len(enabled) and enabled[i]
            flags.append(on)
        own_ms = {name: channel_ms.get(name, 1.0) for name in channels}
        main_names = list(main_channels or [])
        main_ms = window_timebase_values(main_channel_ms or channel_ms, main_names)
        det_ms = window_timebase_values(channel_ms, channels)
        linked = windows_are_time_linked(main_ms, det_ms, unlocked=bool(unlocked_mode) or mode == MODE_UNLOCKED)
        differs_from_main = (not linked) or timebases_differ(own_ms)
        unlocked = bool(differs_from_main and channels)
        self._time_linked = bool(linked and channels)
        self.timebase_label.setText(window_timebase_label(channel_ms, channels))
        self.link_badge.setText(TIME_LINKED if self._time_linked else TIME_UNLOCKED)
        self.link_badge.setStyleSheet(LINKED_STYLE if self._time_linked else UNLOCKED_STYLE)
        self.badge.setVisible(bool(unlocked))
        if cursors_on and cursor_t1 is not None and cursor_t2 is not None:
            self.delta_label.setText(format_cursor_delta(cursor_t1, cursor_t2))
        else:
            self.delta_label.setText("")
        self.show_mode(mode, channels, arrange=arrange)
        if mode == MODE_LINKED_SPLIT:
            self.split.draw_traces(
                filtered, flags, sample_rate,
                overview_ms=overview_ms,
                detail_ms=detail_ms,
                detail_center_frac=detail_center_frac,
                pan_frac=pan_frac,
                offsets=offsets,
                probe_mults=probe_mults,
                refs=refs,
            )
        elif mode == MODE_UNLOCKED:
            self.unlocked.draw_traces(
                filtered, flags, sample_rate,
                channel_ms=channel_ms,
                pan_frac=pan_frac,
                offsets=offsets,
                probe_mults=probe_mults,
                refs=refs,
                unlocked_stamp=True,
            )
        else:
            self.board.set_channels(channels)
            for name in channels:
                pane = self.board.panes.get(name)
                if pane is None or name not in traces:
                    continue
                idx = int(name[2:]) - 1
                probe = 1.0
                if probe_mults is not None and idx < len(probe_mults):
                    probe = float(probe_mults[idx])
                y = np.asarray(traces[name], dtype=np.float64) * probe
                ms = float(channel_ms.get(name, 1.0) or 1.0)
                pane.set_stamp(ms, unlocked=unlocked)
                pane.draw(y, sample_rate, ms, pan_frac=pan_frac, offset=float((offsets or {}).get(name, 0.0) or 0.0))
        self.set_time_marks(trigger_t, trigger_on, cursor_t1, cursor_t2, cursors_on)
        return True

    def set_time_marks(self, trigger_t, trigger_on, t1, t2, cursors_on):
        self.board.set_time_marks(trigger_t, trigger_on, t1, t2, cursors_on)
        self.split.set_time_marks(trigger_t, trigger_on, t1, t2, cursors_on)
        self.unlocked.set_time_marks(trigger_t, trigger_on, t1, t2, cursors_on)

    def trigger_times(self):
        times = list(self.board.trigger_times())
        times.extend(self.split.trigger_times())
        times.extend(self.unlocked.trigger_times())
        return times

    def cursor_times(self):
        for source in (self.board, self.split, self.unlocked):
            times = source.cursor_times()
            if times is not None:
                return times
        return None

    def closeEvent(self, event):
        self._closed = True
        self.closed.emit()
        super().closeEvent(event)
