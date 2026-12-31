"""Pico-style battery, starting, and charging screen.

The plugin does the math. This dialog draws the graph, the results table,
the numbered prompts, and the settings row.
"""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

DOT = {"pass": "#3FB950", "warn": "#E3B341", "fail": "#FF5252", "info": "#8B949E"}

PROMPTS = {
    "intake": "1. Enter the battery details.",
    "key_on": "2. Turn the ignition ON (engine off) for a few seconds.",
    "armed": "3. Crank the engine now.",
    "charge": "4. Let the engine run at idle. Optional: turn on headlights, blower, or rear defrost.",
    "done": "5. Test finished. Review the report, then Save if you want a copy.",
}


class BatteryIntakeDialog(QDialog):
    """First screen: battery type, CCA, standard, temperature, system voltage."""

    def __init__(self, setup, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Battery Test Setup")
        self.resize(420, 280)
        lay = QVBoxLayout(self)
        note = QLabel(
            "Hook up Channel A across the battery posts. Put the current clamp on the "
            "battery cable with the arrow pointing toward the starter for cranking current. "
            "Zero the clamp before the test."
        )
        note.setWordWrap(True)
        lay.addWidget(note)
        form = QFormLayout()
        self.type_cb = QComboBox()
        self.type_cb.addItems(["Flooded", "AGM", "EFB", "Gel", "Lithium"])
        self.type_cb.setCurrentText(str(setup.get("battery_type") or "Flooded"))
        self.cca = QDoubleSpinBox()
        self.cca.setRange(50, 3000)
        self.cca.setDecimals(0)
        self.cca.setValue(float(setup.get("rated_cca") or 600))
        self.unit = QComboBox()
        self.unit.addItems(["SAE", "EN", "DIN"])
        self.unit.setCurrentText(str(setup.get("cca_unit") or "SAE"))
        self.temp = QDoubleSpinBox()
        self.temp.setRange(-40, 80)
        self.temp.setSuffix(" °C")
        self.temp.setValue(float(setup.get("temp_c") or 25))
        self.volts = QComboBox()
        self.volts.addItems(["12 V", "24 V"])
        self.volts.setCurrentText("24 V" if float(setup.get("system_v") or 12) >= 20 else "12 V")
        self.clamp = QComboBox()
        self.clamp.addItems(["20 A", "60 A", "200 A", "600 A", "1000 A"])
        clamp_a = int(float(setup.get("clamp_a") or 600))
        self.clamp.setCurrentText(f"{clamp_a} A" if f"{clamp_a} A" in ["20 A", "60 A", "200 A", "600 A", "1000 A"] else "600 A")
        form.addRow("Battery type", self.type_cb)
        form.addRow("Rated CCA", self.cca)
        form.addRow("CCA standard", self.unit)
        form.addRow("Temperature", self.temp)
        form.addRow("System voltage", self.volts)
        form.addRow("Current clamp", self.clamp)
        lay.addLayout(form)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def values(self):
        return {
            "battery_type": self.type_cb.currentText(),
            "rated_cca": float(self.cca.value()),
            "cca_unit": self.unit.currentText(),
            "temp_c": float(self.temp.value()),
            "system_v": 24.0 if self.volts.currentText().startswith("24") else 12.0,
            "clamp_a": float(self.clamp.currentText().split()[0]),
        }


class BatteryTestDialog(QDialog):
    def __init__(self, plugin, settings, capture_fn=None, parent=None):
        super().__init__(parent)
        self.plugin = plugin
        self.settings = settings
        self.capture_fn = capture_fn
        self.phases = {}
        self.result = None
        self.step = "key_on"
        self.setWindowTitle("Battery, Starting & Charging")
        self.resize(1180, 760)
        self.setup = self._load_setup()

        root = QHBoxLayout(self)
        self.sidebar = QListWidget()
        self.sidebar.setFixedWidth(180)
        self.sidebar.addItem("Battery Test")
        self.sidebar.addItem("Relative Compression")
        self.sidebar.item(1).setFlags(self.sidebar.item(1).flags() & ~Qt.ItemFlag.ItemIsEnabled)
        self.sidebar.setCurrentRow(0)
        root.addWidget(self.sidebar)

        right = QVBoxLayout()
        headers = QHBoxLayout()
        self.header_a = QLabel("Channel A (Battery Voltage)")
        self.header_b = QLabel("Channel B (Battery Current)")
        self.header_a.setStyleSheet("color: #58A6FF; font-weight: bold;")
        self.header_b.setStyleSheet("color: #F0883E; font-weight: bold;")
        headers.addWidget(self.header_a)
        headers.addStretch(1)
        headers.addWidget(self.header_b)
        right.addLayout(headers)

        self.plot = pg.PlotWidget()
        self.plot.setBackground("#0D1117")
        self.plot.showGrid(x=True, y=True, alpha=0.25)
        self.plot.setLabel("bottom", "Time", units="s")
        self.plot.setLabel("left", "Channel A", units="V", color="#58A6FF")
        self.plot.showAxis("right")
        self.plot.setLabel("right", "Channel B", units="A", color="#F0883E")
        self.current_view = pg.ViewBox()
        self.plot.scene().addItem(self.current_view)
        self.plot.getAxis("right").linkToView(self.current_view)
        self.current_view.setXLink(self.plot)
        self.curve_v = self.plot.plot([], [], pen=pg.mkPen("#58A6FF", width=1.6), name="Channel A voltage")
        self.curve_i = pg.PlotCurveItem([], [], pen=pg.mkPen("#F0883E", width=1.6))
        self.current_view.addItem(self.curve_i)
        self.plot.getViewBox().sigResized.connect(self._sync_current_view)
        self.plot.setMinimumHeight(240)
        right.addWidget(self.plot, stretch=3)

        self.prompt = QLabel(PROMPTS["key_on"])
        self.prompt.setWordWrap(True)
        self.prompt.setMinimumHeight(36)
        self.prompt.setStyleSheet(
            "font-size: 15px; font-weight: bold; color: #1F2328; background: #FFF4CC; padding: 6px;"
        )
        right.addWidget(self.prompt)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["", "Parameter", "Value", "Comment"])
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setVisible(False)
        right.addWidget(self.table, stretch=2)

        settings_row = QHBoxLayout()
        self.voltage_cb = QComboBox()
        self.voltage_cb.addItems(["12 V", "24 V"])
        self.type_cb = QComboBox()
        self.type_cb.addItems(["Flooded", "AGM", "EFB", "Gel", "Lithium"])
        self.temp_spin = QDoubleSpinBox()
        self.temp_spin.setRange(-40, 80)
        self.temp_spin.setSuffix(" °C")
        self.cca_spin = QDoubleSpinBox()
        self.cca_spin.setRange(50, 3000)
        self.cca_spin.setDecimals(0)
        self.unit_cb = QComboBox()
        self.unit_cb.addItems(["SAE", "EN", "DIN"])
        self.clamp_cb = QComboBox()
        self.clamp_cb.addItems(["20 A", "60 A", "200 A", "600 A", "1000 A"])
        for label, widget in (
            ("Voltage", self.voltage_cb),
            ("Type", self.type_cb),
            ("Temperature", self.temp_spin),
            ("CCA", self.cca_spin),
            ("CCA Unit", self.unit_cb),
            ("Clamp", self.clamp_cb),
        ):
            settings_row.addWidget(QLabel(label))
            settings_row.addWidget(widget)
        self.record_btn = QPushButton("Record key-on")
        self.start_btn = QPushButton("Start")
        self.analyze_btn = QPushButton("Analyze")
        self.save_btn = QPushButton("Save")
        self.start_btn.setEnabled(False)
        settings_row.addWidget(self.record_btn)
        settings_row.addWidget(self.start_btn)
        settings_row.addWidget(self.analyze_btn)
        settings_row.addWidget(self.save_btn)
        right.addLayout(settings_row)

        customer = QHBoxLayout()
        self.customer = QLineEdit()
        self.customer.setPlaceholderText("Customer")
        self.vehicle = QLineEdit()
        self.vehicle.setPlaceholderText("Vehicle")
        customer.addWidget(self.customer)
        customer.addWidget(self.vehicle)
        right.addLayout(customer)
        root.addLayout(right, stretch=1)

        self._apply_setup_to_row()
        self.record_btn.clicked.connect(self.record_key_on)
        self.start_btn.clicked.connect(self.arm_crank)
        self.analyze_btn.clicked.connect(self.analyze)
        self.save_btn.clicked.connect(self.save_report)
        for widget in (self.voltage_cb, self.type_cb, self.unit_cb, self.clamp_cb):
            widget.currentIndexChanged.connect(self._row_changed)
        self.temp_spin.valueChanged.connect(self._row_changed)
        self.cca_spin.valueChanged.connect(self._row_changed)

    def _load_setup(self):
        setup = {
            "battery_type": "Flooded",
            "rated_cca": 600.0,
            "cca_unit": "SAE",
            "temp_c": 25.0,
            "system_v": 12.0,
            "clamp_a": 600.0,
            "branding": True,
        }
        if self.settings is None:
            return setup
        setup["battery_type"] = str(self.settings.value("battery_setup/type", setup["battery_type"]))
        setup["rated_cca"] = float(self.settings.value("battery_setup/cca", setup["rated_cca"]))
        setup["cca_unit"] = str(self.settings.value("battery_setup/unit", setup["cca_unit"]))
        setup["temp_c"] = float(self.settings.value("battery_setup/temp", setup["temp_c"]))
        setup["system_v"] = float(self.settings.value("battery_setup/volts", setup["system_v"]))
        setup["clamp_a"] = float(self.settings.value("battery_setup/clamp", setup["clamp_a"]))
        return setup

    def _save_setup(self):
        if self.settings is None:
            return
        self.settings.setValue("battery_setup/type", self.setup["battery_type"])
        self.settings.setValue("battery_setup/cca", self.setup["rated_cca"])
        self.settings.setValue("battery_setup/unit", self.setup["cca_unit"])
        self.settings.setValue("battery_setup/temp", self.setup["temp_c"])
        self.settings.setValue("battery_setup/volts", self.setup["system_v"])
        self.settings.setValue("battery_setup/clamp", self.setup["clamp_a"])
        self.settings.sync()

    def _apply_setup_to_row(self):
        widgets = (self.type_cb, self.cca_spin, self.unit_cb, self.temp_spin, self.voltage_cb, self.clamp_cb)
        for widget in widgets:
            widget.blockSignals(True)
        self.type_cb.setCurrentText(self.setup["battery_type"])
        self.cca_spin.setValue(float(self.setup["rated_cca"]))
        self.unit_cb.setCurrentText(self.setup["cca_unit"])
        self.temp_spin.setValue(float(self.setup["temp_c"]))
        self.voltage_cb.setCurrentText("24 V" if float(self.setup["system_v"]) >= 20 else "12 V")
        clamp = f"{int(float(self.setup.get('clamp_a') or 600))} A"
        if self.clamp_cb.findText(clamp) >= 0:
            self.clamp_cb.setCurrentText(clamp)
        for widget in widgets:
            widget.blockSignals(False)

    def _row_changed(self, *_args):
        self.setup["battery_type"] = self.type_cb.currentText()
        self.setup["rated_cca"] = float(self.cca_spin.value())
        self.setup["cca_unit"] = self.unit_cb.currentText()
        self.setup["temp_c"] = float(self.temp_spin.value())
        self.setup["system_v"] = 24.0 if self.voltage_cb.currentText().startswith("24") else 12.0
        self.setup["clamp_a"] = float(self.clamp_cb.currentText().split()[0])
        self._save_setup()

    def run_intake(self):
        dialog = BatteryIntakeDialog(self.setup, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return False
        self.setup.update(dialog.values())
        self._apply_setup_to_row()
        self._save_setup()
        self.step = "key_on"
        self.prompt.setText(PROMPTS["key_on"])
        return True

    def _live_phase(self):
        if self.capture_fn is None:
            return None
        traces, rate = self.capture_fn()
        if not traces or "CH1" not in traces or "CH2" not in traces or not rate:
            return None
        v = np.asarray(traces["CH1"], dtype=np.float64)
        i = np.asarray(traces["CH2"], dtype=np.float64)
        n = min(len(v), len(i))
        t = np.arange(n) / float(rate)
        return {"t": t, "v": v[:n], "i": i[:n], "rate": float(rate)}

    def set_phase(self, name, phase):
        self.phases[name] = phase
        self._draw_phases()

    def record_key_on(self):
        phase = self._live_phase()
        if phase is None and "key_on" not in self.phases:
            self.prompt.setText("2. No live capture yet. Connect the scope, or Analyze a loaded test capture.")
            return
        if phase is not None:
            self.set_phase("key_on", phase)
        self.start_btn.setEnabled(True)
        self.prompt.setText("2. Key-on recorded. Press Start when you are ready to crank.")

    def arm_crank(self):
        self.step = "armed"
        self.prompt.setText(PROMPTS["armed"])
        phase = self._live_phase()
        if phase is not None:
            self.set_phase("crank", phase)
            self.prompt.setText(PROMPTS["charge"])
            self.step = "charge"

    def analyze(self):
        self.setup["customer"] = self.customer.text()
        self.setup["vehicle"] = self.vehicle.text()
        self._row_changed()
        if "charge" not in self.phases:
            live = self._live_phase()
            if live is not None and self.step == "charge":
                self.set_phase("charge", live)
        self.result = self.plugin.process({}, {"setup": self.setup, "phases": self.phases})
        self._fill_table(self.result.get("rows") or [])
        self._draw_phases()
        self.step = "done"
        self.prompt.setText(PROMPTS["done"] + f"  Overall: {str(self.result.get('verdict')).upper()}")
        return self.result

    def _fill_table(self, rows):
        self.table.setRowCount(len(rows))
        last_section = None
        for r, row in enumerate(rows):
            section = row.get("section") or ""
            label = row.get("parameter") or ""
            if section != last_section:
                label = f"{section} — {label}"
                last_section = section
            dot = QTableWidgetItem("●")
            dot.setForeground(QColor(DOT.get(row.get("status"), "#8B949E")))
            self.table.setItem(r, 0, dot)
            self.table.setItem(r, 1, QTableWidgetItem(label))
            self.table.setItem(r, 2, QTableWidgetItem(str(row.get("value") or "")))
            self.table.setItem(r, 3, QTableWidgetItem(str(row.get("comment") or "")))
        self.table.resizeColumnsToContents()

    def _sync_current_view(self):
        self.current_view.setGeometry(self.plot.getViewBox().sceneBoundingRect())
        self.current_view.linkedViewChanged(self.plot.getViewBox(), self.current_view.XAxis)

    def _draw_phases(self):
        chunks_t, chunks_v, chunks_i = [], [], []
        offset = 0.0
        for name in ("key_on", "rest", "crank", "charge"):
            phase = self.phases.get(name)
            if not phase:
                continue
            t = np.asarray(phase["t"], dtype=np.float64)
            if len(t) == 0:
                continue
            chunks_t.append(t - t[0] + offset)
            chunks_v.append(np.asarray(phase["v"], dtype=np.float64))
            chunks_i.append(np.asarray(phase["i"], dtype=np.float64))
            offset = float(chunks_t[-1][-1]) + 0.05
        if not chunks_t:
            return
        t = np.concatenate(chunks_t)
        v = np.concatenate(chunks_v)
        i = np.concatenate(chunks_i)
        n = min(len(t), len(v), len(i))
        self.curve_v.setData(t[:n], v[:n])
        self.curve_i.setData(t[:n], i[:n])
        self.plot.enableAutoRange()
        self.current_view.enableAutoRange()
        self._sync_current_view()
        markers = (self.result or {}).get("markers") or {}
        # Markers are indices inside the crank phase; the stitched plot is enough for the report.

    def save_report(self):
        if not self.result:
            self.analyze()
        if not self.result:
            return
        path, _filt = QFileDialog.getSaveFileName(self, "Save battery report", "battery-test.html", "HTML (*.html);;CSV (*.csv)")
        if not path:
            return
        text = self.result.get("report_csv") if path.lower().endswith(".csv") else self.result.get("report_html")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text or "")
