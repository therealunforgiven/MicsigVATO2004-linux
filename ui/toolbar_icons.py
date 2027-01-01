"""Small painted icons for the main-toolbar feature buttons."""

from __future__ import annotations

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap


def _pixmap(draw, size=18):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    draw(painter, size)
    painter.end()
    return pix


def _icon(draw):
    icon = QIcon()
    icon.addPixmap(_pixmap(draw, 18))
    icon.addPixmap(_pixmap(draw, 36))
    return icon


def split_icon():
    def draw(p, size):
        p.setPen(QPen(QColor("#58A6FF"), 1.4))
        p.setBrush(QColor("#1F6FEB"))
        m = size * 0.12
        h = (size - 3 * m) / 2.0
        p.drawRoundedRect(QRectF(m, m, size - 2 * m, h), 1.5, 1.5)
        p.setBrush(QColor("#388BFD"))
        p.drawRoundedRect(QRectF(m, m + h + m, size - 2 * m, h), 1.5, 1.5)

    return _icon(draw)


def unlocked_icon():
    def draw(p, size):
        p.setPen(QPen(QColor("#E3B341"), 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        body = QRectF(size * 0.22, size * 0.46, size * 0.56, size * 0.40)
        p.drawRoundedRect(body, 2, 2)
        p.drawArc(QRectF(size * 0.34, size * 0.14, size * 0.40, size * 0.42), 20 * 16, 200 * 16)
        p.setBrush(QColor("#E3B341"))
        p.drawEllipse(QPointF(size * 0.50, size * 0.66), size * 0.07, size * 0.07)

    return _icon(draw)


def compare_icon():
    def draw(p, size):
        p.setPen(QPen(QColor("#FFAB40"), 1.6))
        p.drawLine(QPointF(size * 0.12, size * 0.62), QPointF(size * 0.38, size * 0.28))
        p.drawLine(QPointF(size * 0.38, size * 0.28), QPointF(size * 0.62, size * 0.70))
        p.drawLine(QPointF(size * 0.62, size * 0.70), QPointF(size * 0.88, size * 0.38))
        p.setPen(QPen(QColor("#82B1FF"), 1.6))
        p.drawLine(QPointF(size * 0.12, size * 0.42), QPointF(size * 0.40, size * 0.72))
        p.drawLine(QPointF(size * 0.40, size * 0.72), QPointF(size * 0.66, size * 0.30))
        p.drawLine(QPointF(size * 0.66, size * 0.30), QPointF(size * 0.88, size * 0.58))

    return _icon(draw)


def save_layout_icon():
    def draw(p, size):
        p.setPen(QPen(QColor("#3FB950"), 1.4))
        p.setBrush(QColor("#238636"))
        p.drawRoundedRect(QRectF(size * 0.18, size * 0.14, size * 0.64, size * 0.72), 2, 2)
        p.setBrush(QColor("#0D1117"))
        p.drawRect(QRectF(size * 0.30, size * 0.14, size * 0.40, size * 0.28))
        p.setBrush(QColor("#E6EDF3"))
        p.drawRect(QRectF(size * 0.32, size * 0.52, size * 0.36, size * 0.24))

    return _icon(draw)


def settings_panel_icon():
    def draw(p, size):
        p.setPen(QPen(QColor("#58A6FF"), 1.4))
        p.setBrush(QColor("#1F6FEB"))
        p.drawRoundedRect(QRectF(size * 0.12, size * 0.18, size * 0.50, size * 0.64), 2, 2)
        p.setBrush(QColor("#0D1117"))
        p.drawRoundedRect(QRectF(size * 0.42, size * 0.30, size * 0.44, size * 0.52), 2, 2)
        p.setPen(QPen(QColor("#E6EDF3"), 1.3))
        p.drawLine(QPointF(size * 0.52, size * 0.46), QPointF(size * 0.76, size * 0.46))
        p.drawLine(QPointF(size * 0.52, size * 0.60), QPointF(size * 0.76, size * 0.60))

    return _icon(draw)


def pencil_icon():
    def draw(p, size):
        p.setPen(QPen(QColor("#E6EDF3"), 1.5))
        p.drawLine(QPointF(size * 0.22, size * 0.78), QPointF(size * 0.70, size * 0.30))
        p.drawLine(QPointF(size * 0.70, size * 0.30), QPointF(size * 0.82, size * 0.42))
        p.drawLine(QPointF(size * 0.82, size * 0.42), QPointF(size * 0.34, size * 0.90))
        p.drawLine(QPointF(size * 0.22, size * 0.78), QPointF(size * 0.18, size * 0.88))
        p.drawLine(QPointF(size * 0.18, size * 0.88), QPointF(size * 0.34, size * 0.90))

    return _icon(draw)


def load_layout_icon():
    def draw(p, size):
        p.setPen(QPen(QColor("#58A6FF"), 1.4))
        p.setBrush(QColor("#1F6FEB"))
        p.drawRoundedRect(QRectF(size * 0.14, size * 0.34, size * 0.72, size * 0.50), 2, 2)
        p.setBrush(QColor("#388BFD"))
        p.drawRoundedRect(QRectF(size * 0.14, size * 0.22, size * 0.34, size * 0.18), 1.5, 1.5)

    return _icon(draw)
