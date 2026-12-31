"""Core-drawn panels for the first two plugins. Plugins only return data."""

from __future__ import annotations

from PyQt6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)


class ArduinoVerifierDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Arduino Bench Verifier")
        self.resize(460, 280)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.profile = QComboBox()
        self.profile.addItem("D6 1 kHz 5 V square", "d6_square")
        self.profile.addItem("D4 GM 58X crank ~966.67 Hz", "d4_58x")
        self.channel = QComboBox()
        self.channel.addItems(["CH1", "CH2", "CH3", "CH4"])
        form.addRow("Bench signal", self.profile)
        form.addRow("Channel", self.channel)
        lay.addLayout(form)
        self.verdict = QLabel("Run the verifier on the current capture.")
        self.verdict.setWordWrap(True)
        self.detail = QLabel("")
        self.detail.setWordWrap(True)
        lay.addWidget(self.verdict)
        lay.addWidget(self.detail)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def show_result(self, result):
        verdict = str(result.get("verdict") or "unknown").upper()
        color = {"PASS": "#3FB950", "FAIL": "#FF5252"}.get(verdict, "#E3B341")
        self.verdict.setText(f"<b style='color:{color}'>{verdict}</b> — {result.get('reason') or ''}")
        lines = []
        for item in result.get("measurements") or []:
            value = item.get("value")
            shown = "n/a" if value is None else f"{float(value):.4g} {item.get('unit') or ''}"
            lines.append(f"{item.get('name')}: {shown}")
        for message in result.get("messages") or []:
            lines.append(str(message))
        self.detail.setText("<br>".join(lines))


class CanBusDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("CAN Bus")
        self.resize(640, 460)
        lay = QVBoxLayout(self)
        self.summary = QLabel("Classic CAN 2.0A/B. CAN-FD is future work.")
        self.summary.setWordWrap(True)
        lay.addWidget(self.summary)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Time", "ID", "DLC", "Data", "CRC", "Baud"])
        lay.addWidget(self.table, stretch=1)
        self.measure = QLabel("")
        self.measure.setWordWrap(True)
        lay.addWidget(self.measure)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def show_result(self, result):
        frames = result.get("frames") or []
        errors = result.get("errors") or []
        baud = result.get("baud")
        mask = result.get("mask") or {}
        self.summary.setText(
            f"Baud {baud or 'n/a'} · frames {len(frames)} · errors {len(errors)} · "
            f"mask {mask.get('verdict', 'n/a')} · CAN-FD future"
        )
        self.table.setRowCount(len(frames))
        for row, frame in enumerate(frames):
            ident = f"0x{frame['id']:08X}" if frame.get("extended") else f"0x{frame['id']:03X}"
            data = " ".join(f"{byte:02X}" for byte in frame.get("data") or [])
            values = (
                f"{frame.get('t_start', 0):.6f}",
                ident,
                str(frame.get("dlc")),
                data,
                "OK" if frame.get("crc_ok") else "CRC",
                str(frame.get("baud") or ""),
            )
            for col, text in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(text))
        lines = []
        for item in result.get("measurements") or []:
            value = item.get("value")
            shown = "n/a" if value is None else f"{float(value):.4g} {item.get('unit') or ''}"
            lines.append(f"{item.get('name')}: {shown}")
        if errors:
            lines.append("Errors: " + ", ".join(err.get("kind", "?") for err in errors))
        self.measure.setText("<br>".join(lines))
