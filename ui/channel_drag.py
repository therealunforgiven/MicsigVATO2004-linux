"""Offset-triangle drag that can detach a channel onto the other window.

Vertical motion still moves the waveform offset. A window switch arms only
after the pointer crosses the source window edge by ``EDGE_THRESHOLD_PX``.
"""

from __future__ import annotations

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QLabel, QWidget

EDGE_THRESHOLD_PX = 36


def pointer_past_window_edge(window, global_pos, threshold=EDGE_THRESHOLD_PX):
    """True when ``global_pos`` is sideways past ``window`` by ``threshold`` px."""
    if window is None or global_pos is None:
        return False
    geo = window.frameGeometry()
    x = int(global_pos.x())
    pad = max(int(threshold), 0)
    return x < (geo.left() - pad) or x > (geo.right() + pad)


def target_monitor_for_drag(source_monitor):
    return 0 if int(source_monitor) == 1 else 1


class ChannelDragGhost(QWidget):
    """Faint floating preview that follows the pointer after the edge is crossed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowTransparentForInput
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.resize(168, 54)
        self._name = "CH1"
        self._color = QColor("#E6EDF3")
        self._caption = "Drop on other window"
        self.hide()

    def show_for(self, name, color, caption, global_pos):
        self._name = str(name)
        self._color = QColor(color or "#E6EDF3")
        self._caption = str(caption or "Drop on other window")
        self.move(int(global_pos.x()) + 16, int(global_pos.y()) + 16)
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fill = QColor(self._color)
        fill.setAlpha(70)
        border = QColor(self._color)
        border.setAlpha(150)
        painter.setBrush(fill)
        painter.setPen(QPen(border, 1.4, Qt.PenStyle.DashLine))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -2, -2), 6, 6)
        painter.setPen(QColor("#E6EDF3"))
        painter.drawText(self.rect().adjusted(10, 6, -8, -22), Qt.AlignmentFlag.AlignLeft, self._name)
        painter.setPen(QColor("#C9D1D9"))
        painter.drawText(self.rect().adjusted(10, 26, -8, -6), Qt.AlignmentFlag.AlignLeft, self._caption)


class ChannelDropPreview(QLabel):
    """Faint landing preview drawn on the target window."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("channelDropPreview")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "background: rgba(31, 111, 235, 45); color: #E6EDF3; "
            "border: 2px dashed rgba(88, 166, 255, 160); border-radius: 6px; "
            "font-weight: bold; padding: 10px;"
        )
        self.hide()

    def show_for(self, name, caption):
        self.setText(f"{name}\n{caption}")
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect().adjusted(18, 48, -18, -18))
        self.show()
        self.raise_()
