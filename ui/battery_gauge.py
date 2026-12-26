# SPDX-License-Identifier: GPL-3.0-or-later
"""Border-blended battery gauge and low-battery warning state."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

BATTERY_NONE = 110
LOW_PCT = 30
MID_PCT = 50
WARNING_PCT = 25
CRITICAL_PCT = 10
LOCKED_NOTICE_LIMIT = 3
GAUGE_HEIGHT = 28

COLOR_HEALTHY = QColor("#3FB950")
COLOR_MID = QColor("#D29922")
COLOR_LOW = QColor("#F85149")
COLOR_CHARGE = QColor("#39D0D8")
COLOR_TRACK = QColor("#0D1117")
COLOR_TRACK_EDGE = QColor("#8B949E")
COLOR_RECESS = QColor("#161B22")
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


def battery_label(level, charging=False):
    pct = int(level)
    if charging:
        return f"⚡ BAT {pct}%"
    return f"BAT {pct}%"


def _pct_or_none(level):
    if level is None:
        return None
    try:
        return int(level)
    except (TypeError, ValueError):
        return None


def battery_needs_charge_warning(level, charging, present):
    """True when a live reading is at or below the 25% warning stage."""
    pct = _pct_or_none(level)
    return bool(present) and not charging and pct is not None and 0 <= pct <= WARNING_PCT


def battery_blocks_run(level, charging, present):
    """True when a live reading is at or below the 10% hard-stop stage."""
    pct = _pct_or_none(level)
    return bool(present) and not charging and pct is not None and 0 <= pct <= CRITICAL_PCT


def warning_text(level):
    pct = int(level)
    return (
        f"The scope battery is at {pct}%. Please charge it soon so a capture "
        "does not run the pack down."
    )


def critical_warning_text(level):
    pct = int(level)
    return (
        f"The scope battery is at {pct}%. Capture was stopped to protect the "
        "battery. Run is locked for battery protection until the scope is "
        "plugged in or charging, or the battery is back above "
        f"{CRITICAL_PCT}%. This is not a software lockup. You can dismiss this "
        "popup; Run stays locked. This safety lockout cannot be turned off. "
        "Please charge to at least 50% and come back."
    )


def run_locked_notice_text(level):
    pct = int(level)
    return (
        f"Run is still locked for battery protection. The scope battery is at "
        f"{pct}%. This is not a software lockup. Plug in the charger or charge "
        f"above {CRITICAL_PCT}% to resume. You can dismiss this notice; Run "
        "stays locked, and this safety lockout cannot be turned off."
    )


def run_locked_status_text():
    return (
        f"Run locked (battery <= {CRITICAL_PCT}% — plug in to resume)"
    )


class BatteryWarningState:
    """Show a threshold dialog once per discharge dip, never on every poll."""

    def __init__(self, threshold=WARNING_PCT):
        self.threshold = int(threshold)
        self._armed = True
        self._visible = False

    def reset(self):
        self._armed = True
        self._visible = False

    def dismiss(self):
        self._visible = False
        self._armed = False

    def disarm(self):
        """Keep this stage quiet for the rest of the current dip."""
        self._visible = False
        self._armed = False

    def update(self, level, charging, present):
        pct = _pct_or_none(level)
        if not present or charging or pct is None or pct > self.threshold:
            if charging or (present and pct is not None and pct > self.threshold):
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
    """Recessed battery capsule and BAT label along the window's top border."""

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
        height = max(1, self.height())
        color = COLOR_CHARGE if self._charging else battery_color(self._level)
        low = self._level <= LOW_PCT and not self._charging
        glow = 90
        if low:
            glow = 80 + int(70 * abs(12 - self._pulse) / 12.0)
        edge = QColor(color)
        edge.setAlpha(glow)
        painter.fillRect(0, 0, width, 2, edge)
        painter.fillRect(0, 0, 2, height, edge)
        painter.fillRect(width - 2, 0, 2, height, edge)

        label = battery_label(self._level, self._charging)
        font = QFont(self.font())
        font.setPixelSize(12)
        font.setBold(True)
        painter.setFont(font)
        label_w = painter.fontMetrics().horizontalAdvance(label) + 8
        body_w = 54.0
        nub_w = 3.0
        body_h = 12.0
        cluster_w = body_w + nub_w + 8.0 + label_w
        cluster_x = max(8.0, float(width) - cluster_w - 10.0)
        cluster_y = 7.0

        recess = QRectF(cluster_x - 6.0, 3.0, cluster_w + 10.0, 22.0)
        painter.setPen(QPen(QColor("#30363D"), 1.0))
        painter.setBrush(COLOR_RECESS)
        painter.drawRoundedRect(recess, 3.0, 3.0)

        body = QRectF(cluster_x, cluster_y, body_w, body_h)
        painter.setPen(QPen(COLOR_TRACK_EDGE, 1.2))
        painter.setBrush(COLOR_TRACK)
        painter.drawRoundedRect(body, 2.0, 2.0)
        nub = QRectF(body.right() + 1.0, cluster_y + 3.0, nub_w, 6.0)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(COLOR_TRACK_EDGE)
        painter.drawRoundedRect(nub, 1.0, 1.0)

        inset = body.adjusted(2.0, 2.0, -2.0, -2.0)
        fill_w = inset.width() * (self._level / 100.0)
        if fill_w > 0.6:
            fill = QRectF(inset.x(), inset.y(), fill_w, inset.height())
            painter.setBrush(color)
            painter.drawRoundedRect(fill, 1.2, 1.2)

        painter.setPen(color)
        painter.drawText(
            QRectF(nub.right() + 8.0, 4.0, label_w, 20.0),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            label,
        )
        painter.end()
