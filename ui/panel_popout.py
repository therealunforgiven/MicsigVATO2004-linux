"""Optional pop-out windows for right-side settings docks.

Default stays docked. A popped panel is a normal resizable window so the
waveform keeps the full width. Closing or docking puts the same widgets back.
"""

from __future__ import annotations

from PyQt6.QtCore import QRect, Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app_icon import apply_window_icon

SETTINGS_PANEL = "Channels & Probes"
RIGHT_SIDE_PANELS = (
    "Controls",
    "Channels & Probes",
    "Trigger",
    "Measurements",
    "Reference / Auto-Verify",
)

POPPED_KEY = "panel_popped"
GEOM_KEY = "panel_geometry"
HIDDEN_KEY = "panel_hidden"
ONTOP_KEY = "panel_on_top"
TOGGLE_SHORTCUT = "F2"


def panel_key(name, suffix):
    return f"{suffix}/{name}"


def rect_on_connected_screen(rect, screens, fallback=None):
    """Keep ``rect`` when it still lands on a connected screen.

    ``screens`` is a sequence of QRect available geometries. If the saved
    rectangle misses every screen, return a rectangle on ``fallback`` or
    the first screen.
    """
    screens = [QRect(item) for item in (screens or []) if item is not None]
    rect = QRect(rect) if rect is not None else QRect()
    if rect.width() < 80:
        rect.setWidth(360)
    if rect.height() < 80:
        rect.setHeight(520)
    for screen in screens:
        if screen.intersects(rect):
            return rect
    host = QRect(fallback) if fallback is not None else (screens[0] if screens else QRect(40, 40, 1280, 800))
    width = min(max(rect.width(), 280), max(host.width() - 40, 280))
    height = min(max(rect.height(), 240), max(host.height() - 40, 240))
    return QRect(host.x() + 40, host.y() + 40, width, height)


def connected_screen_rects():
    app = QGuiApplication.instance()
    if app is None:
        return [QRect(0, 0, 1280, 800)]
    rects = [screen.availableGeometry() for screen in app.screens()]
    return rects or [QRect(0, 0, 1280, 800)]


def primary_screen_rect():
    app = QGuiApplication.instance()
    if app is None or app.primaryScreen() is None:
        return QRect(0, 0, 1280, 800)
    return app.primaryScreen().availableGeometry()


class DockTitleBar(QWidget):
    """Dock header with a small Pop Out button."""

    pop_out_requested = pyqtSignal()
    close_requested = pyqtSignal()

    def __init__(self, title, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 2, 4, 2)
        lay.setSpacing(6)
        self.title = QLabel(str(title))
        self.title.setStyleSheet("color: #E6EDF3; font-weight: bold;")
        self.pop_btn = QPushButton("Pop Out")
        self.pop_btn.setObjectName("panelPopOutBtn")
        self.pop_btn.setToolTip("Move this panel into its own window so the waveform keeps the full width.")
        self.pop_btn.setMaximumWidth(72)
        self.close_btn = QPushButton("×")
        self.close_btn.setMaximumWidth(24)
        self.close_btn.setToolTip("Hide this panel")
        lay.addWidget(self.title, stretch=1)
        lay.addWidget(self.pop_btn)
        lay.addWidget(self.close_btn)
        self.pop_btn.clicked.connect(self.pop_out_requested.emit)
        self.close_btn.clicked.connect(self.close_requested.emit)


class PoppedPanelWindow(QMainWindow):
    """Normal resizable window that holds one settings panel."""

    dock_requested = pyqtSignal(str)
    keep_on_top_changed = pyqtSignal(str, bool)

    def __init__(self, panel_name, parent=None):
        super().__init__(parent)
        self.panel_name = str(panel_name)
        self.setWindowTitle(f"{self.panel_name} — Car Computer Scope")
        apply_window_icon(self)
        self.resize(380, 560)
        self.setStyleSheet(
            "QMainWindow, QWidget { background: #0D1117; color: #E6EDF3; }"
            "QCheckBox, QLabel { color: #E6EDF3; }"
            "QPushButton { background: #21262D; color: #E6EDF3; border: 1px solid #30363D; padding: 3px 8px; }"
        )
        self._docking = False
        # A normal top-level window so Alt+Tab can move between scope and panel.
        self.setWindowFlag(Qt.WindowType.Window, True)
        central = QWidget()
        self.setCentralWidget(central)
        lay = QVBoxLayout(central)
        lay.setContentsMargins(6, 6, 6, 6)
        header = QHBoxLayout()
        self.caption = QLabel(self.panel_name)
        self.caption.setStyleSheet("color: #E6EDF3; font-weight: bold;")
        self.keep_on_top = QCheckBox("Keep on top")
        self.keep_on_top.setObjectName("panelKeepOnTop")
        self.keep_on_top.setToolTip(
            "Float this panel over a corner of the scope. The waveform keeps updating."
        )
        self.dock_btn = QPushButton("Dock")
        self.dock_btn.setObjectName("panelDockBtn")
        self.dock_btn.setToolTip("Put this panel back on the right side of the scope.")
        header.addWidget(self.caption, stretch=1)
        header.addWidget(self.keep_on_top)
        header.addWidget(self.dock_btn)
        lay.addLayout(header)
        self._body = QVBoxLayout()
        self._body.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(self._body, stretch=1)
        self.dock_btn.clicked.connect(self._request_dock)
        self.keep_on_top.toggled.connect(self._on_keep_on_top)

    def set_keep_on_top(self, on):
        self.keep_on_top.blockSignals(True)
        self.keep_on_top.setChecked(bool(on))
        self.keep_on_top.blockSignals(False)
        self._apply_keep_on_top(bool(on))

    def _on_keep_on_top(self, on):
        self._apply_keep_on_top(bool(on))
        self.keep_on_top_changed.emit(self.panel_name, bool(on))

    def _apply_keep_on_top(self, on):
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(on))
        if visible:
            self.show()
            self.raise_()

    def set_panel_widget(self, widget):
        while self._body.count():
            item = self._body.takeAt(0)
            held = item.widget()
            if held is not None:
                held.setParent(None)
        if widget is not None:
            self._body.addWidget(widget)
            widget.show()

    def take_panel_widget(self):
        if self._body.count() == 0:
            return None
        item = self._body.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
        return widget

    def _request_dock(self):
        self._docking = True
        self.dock_requested.emit(self.panel_name)

    def closeEvent(self, event):
        if not self._docking:
            self.dock_requested.emit(self.panel_name)
        super().closeEvent(event)
