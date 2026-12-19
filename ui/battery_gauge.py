# SPDX-License-Identifier: GPL-3.0-or-later
"""Border-blended battery gauge and low-battery warning state."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

BATTERY_NONE = 110
LOW_PCT = 20
MID_PCT = 50
CRITICAL_PCT = 10

COLOR_HEALTHY = QColor("#3FB950")
COLOR_MID = QColor("#D29922")
COLOR_LOW = QColor("#F85149")
COLOR_TRACK = QColor("#0D1117")
COLOR_TRACK_EDGE = QColor("#30363D")
COLOR_TEXT = QColor("#E6EDF3")


def battery_band(level):
    """Return 'hidden', 'healthy', 'mid', or 'low'."""
    if level is None:
        return "hidden"
    try:
        pct = int(level)
    except (TypeError, ValueError):
        return "hidden"
    if pct < 0 or pct > 100:
        return "hidden"
    if pct > MID_PCT:
        return "healthy"
    if pct > LOW_PCT:
        return "mid"
    return "low"


def battery_color(level):
    band = battery_band(level)
    if band == "healthy":
        return COLOR_HEALTHY
    if band == "mid":
        return COLOR_MID
    if band == "low":
        return COLOR_LOW
    return COLOR_TRACK


def critical_warning_text(level):
    pct = int(level)
    return (
        f"The scope battery is at {pct}%. That is way below where the battery "
        "should be. Please charge to at least 50% and come back."
    )


class BatteryWarningState:
    """Show the 10% dialog once per discharge dip, never on every poll."""

    def __init__(self):
        self._armed = True
        self._visible = False

    def reset(self):
        self._armed = True
        self._visible = False

    def dismiss(self):
        self._visible = False
        self._armed = False

    def update(self, level, charging, present):
        if not present or charging or level is None or int(level) > CRITICAL_PCT:
            if charging or (present and level is not None and int(level) > CRITICAL_PCT):
                self._armed = True
            self._visible = False
            return False
        if self._armed:
            self._visible = True
            self._armed = False
            return True
        return False

    @property
    def visible(self):
        return self._visible


class BatteryBorderGauge(QWidget):
    """Thin recessed accent along the window's top inner border."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._level = None
        self._charging = False
        self._present = False
        self._pulse = 0
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def set_reading(self, level, charging=False, present=False):
        self._present = bool(present) and level is not None and 0 <= int(level) <= 100
        self._level = int(level) if self._present else None
        self._charging = bool(charging)
        low = self._present and self._level <= LOW_PCT and not self._charging
        if low:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._pulse = 0
        self.setVisible(self._present)
        self.update()

    def clear(self):
        self.set_reading(None, False, False)

    def _tick(self):
        self._pulse = (self._pulse + 1) % 24
        self.update()

    def paintEvent(self, _event):
        if not self._present or self._level is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        width = max(1, self.width())
        color = battery_color(self._level)
        low = self._level <= LOW_PCT and not self._charging
        if low:
            glow = 70 + int(50 * abs(12 - self._pulse) / 12.0)
            edge = QColor(color)
            edge.setAlpha(glow)
            painter.fillRect(0, 0, width, 2, edge)
            painter.fillRect(0, self.height() - 2, width, 2, edge)
            painter.fillRect(0, 0, 2, self.height(), edge)
            painter.fillRect(width - 2, 0, 2, self.height(), edge)

        track = QRectF(8.0, 3.0, float(width - 16), 3.0)
        painter.setPen(QPen(COLOR_TRACK_EDGE, 1.0))
        painter.setBrush(COLOR_TRACK)
        painter.drawRoundedRect(track, 1.5, 1.5)
        fill_w = track.width() * (self._level / 100.0)
        if fill_w > 0.5:
            fill = QRectF(track.x(), track.y(), fill_w, track.height())
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(fill, 1.5, 1.5)

        label = f"{self._level}%"
        if self._charging:
            label = f"⚡ {label}"
        if low:
            label = f"{label}  LOW"
        font = QFont(self.font())
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(color if not self._charging else COLOR_HEALTHY)
        painter.drawText(
            QRectF(8.0, 6.0, float(width - 16), 16.0),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            label,
        )
        painter.end()
