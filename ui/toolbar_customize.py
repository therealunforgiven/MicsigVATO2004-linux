"""Local toolbar layout: default order, save/load, and the customize dialog."""

from __future__ import annotations

import json

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

ORDER_KEY = "toolbar_main_order"
HIDDEN_KEY = "toolbar_main_hidden"
TIMEBASE_ROW_KEY = "toolbar_timebase_visible"
MONITOR_CTRL_KEY = "toolbar_monitor_visible"

# Default main-toolbar order. Standout features sit near Run / Stop.
DEFAULT_ORDER = (
    "brand",
    "run",
    "stop",
    "split",
    "unlocked",
    "compare",
    "save_layout",
    "load_layout",
    "channels",
    "trigger",
    "autoscale",
    "vdiv",
    "load_ref",
    "clear_ref",
    "compare_mode",
    "settings_panel",
    "plugin_arduino",
    "plugin_can",
    "plugin_battery",
)

ITEM_LABELS = {
    "brand": "Brand",
    "run": "Run",
    "stop": "Stop",
    "split": "Split View",
    "unlocked": "Unlocked / per-channel timebase",
    "compare": "Waveform Comparison",
    "save_layout": "Save Layout",
    "load_layout": "Load Layout",
    "channels": "Channel buttons",
    "trigger": "Trigger",
    "autoscale": "Auto-Scale",
    "vdiv": "V/div",
    "load_ref": "Load reference",
    "clear_ref": "Clear reference",
    "compare_mode": "Compare mode",
    "settings_panel": "Settings panel window",
    "plugin_arduino": "Arduino Bench Verifier",
    "plugin_can": "CAN Bus plugin",
    "plugin_battery": "Battery Test",
}

# These stay available; the Edit button itself is never listed.
ALWAYS_AVAILABLE = frozenset(DEFAULT_ORDER)


def default_layout():
    return {
        "order": list(DEFAULT_ORDER),
        "hidden": ["settings_panel", "plugin_arduino", "plugin_can", "plugin_battery"],
        "timebase_row": True,
        "monitor_control": True,
    }


def _as_list(value):
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value]
    text = str(value or "").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return [part.strip() for part in text.split(",") if part.strip()]
    if isinstance(data, list):
        return [str(item) for item in data]
    return []


def normalize_layout(order=None, hidden=None, timebase_row=True, monitor_control=True):
    seen = []
    for item in list(order or []) + list(DEFAULT_ORDER):
        key = str(item)
        if key in ALWAYS_AVAILABLE and key not in seen:
            seen.append(key)
    hidden_set = []
    for item in hidden or []:
        key = str(item)
        if key in ALWAYS_AVAILABLE and key not in hidden_set:
            hidden_set.append(key)
    return {
        "order": seen,
        "hidden": hidden_set,
        "timebase_row": bool(timebase_row),
        "monitor_control": bool(monitor_control),
    }


def load_toolbar_layout(settings):
    raw_order = settings.value(ORDER_KEY, "")
    raw_hidden = settings.value(HIDDEN_KEY, "")
    timebase = settings.value(TIMEBASE_ROW_KEY, True)
    if timebase in (False, "false", "0", 0):
        timebase_row = False
    else:
        timebase_row = True
    if not raw_order and not raw_hidden:
        layout = default_layout()
        layout["timebase_row"] = timebase_row
        return layout
    monitor = settings.value(MONITOR_CTRL_KEY, True)
    monitor_control = monitor not in (False, "false", "0", 0)
    return normalize_layout(_as_list(raw_order), _as_list(raw_hidden), timebase_row, monitor_control)


def save_toolbar_layout(settings, layout):
    clean = normalize_layout(
        layout.get("order"),
        layout.get("hidden"),
        layout.get("timebase_row", True),
        layout.get("monitor_control", True),
    )
    settings.setValue(ORDER_KEY, json.dumps(clean["order"]))
    settings.setValue(HIDDEN_KEY, json.dumps(clean["hidden"]))
    settings.setValue(TIMEBASE_ROW_KEY, bool(clean["timebase_row"]))
    settings.setValue(MONITOR_CTRL_KEY, bool(clean["monitor_control"]))
    settings.sync()
    return clean


def reset_toolbar_layout(settings):
    settings.remove(ORDER_KEY)
    settings.remove(HIDDEN_KEY)
    settings.remove(TIMEBASE_ROW_KEY)
    settings.remove(MONITOR_CTRL_KEY)
    settings.sync()
    return default_layout()


class CustomizeToolbarDialog(QDialog):
    """Show, hide, and reorder main-toolbar items. Saved locally only."""

    def __init__(self, layout, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Customize Toolbar")
        self.setModal(True)
        self.resize(420, 520)
        self._layout = normalize_layout(
            layout.get("order"),
            layout.get("hidden"),
            layout.get("timebase_row", True),
            layout.get("monitor_control", True),
        )
        root = QVBoxLayout(self)
        root.addWidget(QLabel("Show, hide, and drag to reorder toolbar items."))
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        root.addWidget(self.list, stretch=1)
        move_row = QHBoxLayout()
        self.up_btn = QPushButton("Up")
        self.down_btn = QPushButton("Down")
        self.up_btn.clicked.connect(self._move_up)
        self.down_btn.clicked.connect(self._move_down)
        move_row.addWidget(self.up_btn)
        move_row.addWidget(self.down_btn)
        move_row.addStretch(1)
        root.addLayout(move_row)
        self.timebase_cb = QCheckBox("Show Timebase row (All + channel checks)")
        self.timebase_cb.setChecked(bool(self._layout["timebase_row"]))
        self.timebase_cb.setToolTip("The All and CH1–CH4 / CH8 checks sit on this row by Timebase.")
        root.addWidget(self.timebase_cb)
        self.monitor_cb = QCheckBox("Show Monitors control (2+2, 1+3, all-on-one)")
        self.monitor_cb.setChecked(bool(self._layout.get("monitor_control", True)))
        root.addWidget(self.monitor_cb)
        reset_btn = QPushButton("Reset to default")
        reset_btn.clicked.connect(self._reset)
        root.addWidget(reset_btn)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)
        self._fill(self._layout)

    def _fill(self, layout):
        self.list.clear()
        hidden = set(layout.get("hidden") or [])
        for key in layout.get("order") or DEFAULT_ORDER:
            item = QListWidgetItem(ITEM_LABELS.get(key, key))
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(
                item.flags()
                | Qt.ItemFlag.ItemIsUserCheckable
                | Qt.ItemFlag.ItemIsDragEnabled
                | Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
            )
            item.setCheckState(
                Qt.CheckState.Unchecked if key in hidden else Qt.CheckState.Checked
            )
            self.list.addItem(item)
        self.timebase_cb.setChecked(bool(layout.get("timebase_row", True)))
        if hasattr(self, "monitor_cb"):
            self.monitor_cb.setChecked(bool(layout.get("monitor_control", True)))

    def _move_up(self):
        row = self.list.currentRow()
        if row <= 0:
            return
        item = self.list.takeItem(row)
        self.list.insertItem(row - 1, item)
        self.list.setCurrentRow(row - 1)

    def _move_down(self):
        row = self.list.currentRow()
        if row < 0 or row >= self.list.count() - 1:
            return
        item = self.list.takeItem(row)
        self.list.insertItem(row + 1, item)
        self.list.setCurrentRow(row + 1)

    def _reset(self):
        self._fill(default_layout())

    def result_layout(self):
        order = []
        hidden = []
        for index in range(self.list.count()):
            item = self.list.item(index)
            key = str(item.data(Qt.ItemDataRole.UserRole))
            order.append(key)
            if item.checkState() != Qt.CheckState.Checked:
                hidden.append(key)
        return normalize_layout(
            order, hidden, self.timebase_cb.isChecked(), self.monitor_cb.isChecked()
        )
