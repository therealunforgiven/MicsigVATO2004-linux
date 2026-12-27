"""Compact zoom overview / range bar for the shared time viewport."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget


class ZoomOverviewBar(QWidget):
    """Shows the full time span and the current zoom window.

    Drag the highlighted window to pan. Drag an edge to resize the zoom.
    """

    window_changed = pyqtSignal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(18)
        self.setMaximumHeight(22)
        self.setToolTip(
            "Pan overview of the full capture. Drag the window to pan. "
            "Use the Zoom slider to magnify: left is 1.0x, right is max zoom."
        )
        self._frac0 = 0.0
        self._frac1 = 1.0
        self._drag = None
        self._press_x = 0
        self._press_frac = (0.0, 1.0)

    def set_fractions(self, frac0, frac1):
        self._frac0 = min(max(float(frac0), 0.0), 1.0)
        self._frac1 = min(max(float(frac1), self._frac0 + 0.002), 1.0)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(1, 2, -1, -2)
        painter.fillRect(rect, QColor("#0D1117"))
        painter.setPen(QPen(QColor("#30363D"), 1))
        painter.drawRect(rect)
        x0 = rect.left() + int(self._frac0 * rect.width())
        x1 = rect.left() + int(self._frac1 * rect.width())
        painter.fillRect(x0, rect.top(), max(4, x1 - x0), rect.height(), QColor("#1F6FEB"))
        painter.setPen(QPen(QColor("#58A6FF"), 1))
        painter.drawRect(x0, rect.top(), max(4, x1 - x0), rect.height())

    def _frac_at(self, x):
        width = max(1, self.width() - 2)
        return min(max((float(x) - 1.0) / width, 0.0), 1.0)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton:
            return
        frac = self._frac_at(event.position().x())
        edge = 0.03
        if abs(frac - self._frac0) <= edge:
            self._drag = "left"
        elif abs(frac - self._frac1) <= edge:
            self._drag = "right"
        elif self._frac0 <= frac <= self._frac1:
            self._drag = "pan"
        else:
            self._drag = "pan"
            width = self._frac1 - self._frac0
            self._frac0 = min(max(frac - 0.5 * width, 0.0), 1.0 - width)
            self._frac1 = self._frac0 + width
            self.window_changed.emit(self._frac0, self._frac1)
        self._press_x = event.position().x()
        self._press_frac = (self._frac0, self._frac1)
        self.update()

    def mouseMoveEvent(self, event):
        if not self._drag:
            return
        frac = self._frac_at(event.position().x())
        f0, f1 = self._press_frac
        if self._drag == "left":
            self._frac0 = min(max(frac, 0.0), f1 - 0.01)
            self._frac1 = f1
        elif self._drag == "right":
            self._frac1 = max(min(frac, 1.0), f0 + 0.01)
            self._frac0 = f0
        else:
            width = f1 - f0
            delta = self._frac_at(event.position().x()) - self._frac_at(self._press_x)
            start = min(max(f0 + delta, 0.0), 1.0 - width)
            self._frac0 = start
            self._frac1 = start + width
        self.window_changed.emit(self._frac0, self._frac1)
        self.update()

    def mouseReleaseEvent(self, _event):
        self._drag = None

    def mouseDoubleClickEvent(self, _event):
        self._frac0, self._frac1 = 0.0, 1.0
        self.window_changed.emit(0.0, 1.0)
        self.update()
