"""Plugins manager: list local plugins, one-line descriptions, enable toggles."""

from __future__ import annotations

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)


class PluginManagerDialog(QDialog):
    plugin_toggled = pyqtSignal(str, bool)

    def __init__(self, records, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Plugins")
        self.resize(520, 420)
        root = QVBoxLayout(self)
        note = QLabel(
            "Plugins stay on this computer. Most of them read the capture. "
            "Hantek 1008C is a device plugin and can talk to that scope. "
            "Turn a plugin on to use it from the Plugins menu. Toolbar buttons stay off until you add them in Customize Toolbar."
        )
        note.setWordWrap(True)
        root.addWidget(note)
        host = QWidget()
        lay = QVBoxLayout(host)
        self.checks = {}
        for record in records:
            box = QWidget()
            row = QVBoxLayout(box)
            row.setContentsMargins(4, 6, 4, 6)
            title = record.manifest.name
            if record.manifest.author:
                title += f"  ·  {record.manifest.author}"
            head = QHBoxLayout()
            name = QLabel(title)
            name.setStyleSheet("color: #E6EDF3; font-weight: bold;")
            check = QCheckBox("Enable")
            check.setChecked(bool(record.enabled) and not record.error)
            check.setEnabled(not record.error)
            check.setStyleSheet("QCheckBox { color: #E6EDF3; spacing: 8px; }")
            head.addWidget(name, stretch=1)
            head.addWidget(check)
            desc = record.error or record.manifest.description or "No description."
            detail = QLabel(desc)
            detail.setWordWrap(True)
            detail.setStyleSheet("color: #8B949E;")
            row.addLayout(head)
            row.addWidget(detail)
            lay.addWidget(box)
            plugin_id = record.manifest.id
            self.checks[plugin_id] = check
            check.toggled.connect(lambda on, pid=plugin_id: self.plugin_toggled.emit(pid, bool(on)))
        lay.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(host)
        root.addWidget(scroll, stretch=1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        root.addWidget(buttons)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
