# SPDX-License-Identifier: GPL-3.0-or-later
"""EP4 battery decoder, real captures, and UI warning thresholds."""

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "ui"))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from battery_gauge import (  # noqa: E402
    CRITICAL_PCT,
    LOCKED_NOTICE_LIMIT,
    LOW_PCT,
    WARNING_PCT,
    BatteryBorderGauge,
    BatteryWarningState,
    battery_band,
    battery_blocks_run,
    battery_label,
    battery_needs_charge_warning,
    critical_warning_text,
    run_locked_notice_text,
    run_locked_status_text,
    warning_text,
)
from PyQt6.QtWidgets import QMessageBox  # noqa: E402
from main import OscilloscopeWindow  # noqa: E402
from PyQt6.QtCore import QSettings  # noqa: E402
import tempfile  # noqa: E402
from vto_ep4 import (  # noqa: E402
    BATTERY_NONE,
    BATTERY_POLL,
    CHARGE_POLL,
    apply_ep4_packet,
    battery_charging,
    battery_level_from_pair,
    decode_capture,
    empty_battery,
    mcu_checksum_ok,
    mcu_is_poweroff,
    parse_driver_line,
)

FIXTURES = os.path.join(ROOT, "tests", "fixtures", "ep4")


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


def _agpf(payload, vto=False):
    pkt = bytearray(256)
    pkt[0:4] = b"AGPF"
    if vto:
        pkt[128:132] = len(payload).to_bytes(4, "little")
        pkt[132:132 + len(payload)] = payload
    else:
        pkt[64:68] = len(payload).to_bytes(4, "little")
        pkt[68:68 + len(payload)] = payload
    return bytes(pkt)


def _sum(frame):
    body = bytearray(frame)
    body[-1] = sum(body[:-1]) & 0xFF
    return bytes(body)


class CaptureDecodeTests(unittest.TestCase):
    def _decode(self, name):
        path = os.path.join(FIXTURES, name)
        with open(path, "rb") as fh:
            return decode_capture(fh.read())

    def test_poll_bytes_and_poweroff_guard(self):
        self.assertEqual(CHARGE_POLL, bytes.fromhex("aa03011dcb"))
        self.assertEqual(BATTERY_POLL, bytes.fromhex("aa0451aa2cd5"))
        self.assertTrue(mcu_checksum_ok(CHARGE_POLL))
        self.assertTrue(mcu_checksum_ok(BATTERY_POLL))
        self.assertTrue(mcu_is_poweroff(bytes.fromhex("aa03011bc9")))
        self.assertFalse(mcu_is_poweroff(CHARGE_POLL))

    def test_probe_66(self):
        state, history = self._decode("probe.bin")
        self.assertEqual(state["level"], 66)
        self.assertEqual(state["charge"], 0)
        self.assertFalse(state["charging"])
        self.assertTrue(state["present"])
        self.assertTrue(history)

    def test_probe2_65(self):
        state, _history = self._decode("probe2.bin")
        self.assertEqual(state["level"], 65)
        self.assertEqual(state["charge"], 0)
        self.assertFalse(state["charging"])

    def test_probe1v_61(self):
        state, _history = self._decode("probe1v.bin")
        self.assertEqual(state["level"], 61)
        self.assertEqual(state["charge"], 0)

    def test_probe1v_b_61_then_60(self):
        state, history = self._decode("probe1v_b.bin")
        levels = [item["level"] for item in history if item["have_level"]]
        self.assertIn(61, levels)
        self.assertEqual(state["level"], 60)
        self.assertEqual(state["charge"], 0)
        self.assertFalse(state["charging"])

    def test_early_bad_checksum_is_ignored(self):
        path = os.path.join(FIXTURES, "probe.bin")
        with open(path, "rb") as fh:
            blob = fh.read()
        # Second record holds AA 03 02 1A C6, whose sum is not C6.
        pkt = blob[12 + 12 + 256 : 12 + 12 + 256 + 256]
        self.assertEqual(pkt[68:73], bytes.fromhex("aa03021ac6"))
        self.assertFalse(mcu_checksum_ok(pkt[68:73]))
        updated, state = apply_ep4_packet(pkt, empty_battery())
        self.assertFalse(updated)
        self.assertFalse(state["have_charge"])


class EdgeCaseDecodeTests(unittest.TestCase):
    def test_charging_states(self):
        self.assertFalse(battery_charging(0))
        self.assertTrue(battery_charging(1))
        self.assertTrue(battery_charging(2))
        self.assertFalse(battery_charging(3))
        payload = _sum(bytes.fromhex("aa03020100")) + _sum(bytes.fromhex("aa04522a2800"))
        updated, state = apply_ep4_packet(_agpf(payload), empty_battery())
        self.assertTrue(updated)
        self.assertEqual(state["level"], 42)
        self.assertEqual(state["charge"], 1)
        self.assertTrue(state["charging"])

        payload = _sum(bytes.fromhex("aa03020300")) + _sum(bytes.fromhex("aa04522a2800"))
        _updated, state = apply_ep4_packet(_agpf(payload), empty_battery())
        self.assertEqual(state["charge"], 3)
        self.assertFalse(state["charging"])

    def test_no_battery_ffff(self):
        self.assertEqual(battery_level_from_pair(0xFF, 0xFF), BATTERY_NONE)
        self.assertEqual(battery_level_from_pair(110, 4), BATTERY_NONE)
        payload = _sum(bytes.fromhex("aa03020000")) + _sum(bytes.fromhex("aa0452ffff00"))
        _updated, state = apply_ep4_packet(_agpf(payload), empty_battery())
        self.assertEqual(state["level"], 110)
        self.assertFalse(state["present"])

    def test_bad_checksum_does_not_update(self):
        payload = bytes.fromhex("aa03020000") + bytes.fromhex("aa04522a28ff")
        updated, state = apply_ep4_packet(_agpf(payload), empty_battery())
        self.assertFalse(updated)
        self.assertFalse(state["have_level"])

    def test_vto_offset_fallback(self):
        payload = _sum(bytes.fromhex("aa03020000")) + _sum(bytes.fromhex("aa0452373700"))
        updated, state = apply_ep4_packet(_agpf(payload, vto=True), empty_battery())
        self.assertTrue(updated)
        self.assertEqual(state["level"], 55)
        self.assertTrue(state["present"])

    def test_driver_line_parser(self):
        parsed = parse_driver_line(
            "sr: micsig-vto2004: VTO battery level=66 charge=0 charging=0 present=1"
        )
        self.assertEqual(parsed["level"], 66)
        self.assertTrue(parsed["present"])
        hidden = parse_driver_line("VTO battery level=110 charge=0 charging=0 present=0")
        self.assertFalse(hidden["present"])
        self.assertIsNone(parse_driver_line("Waiting for a trigger."))


class UiWarningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def test_label_names_the_battery(self):
        self.assertEqual(battery_label(38), "BAT 38%")
        self.assertEqual(battery_label(38, charging=True), "⚡ BAT 38%")

    def test_color_bands_and_hide(self):
        self.assertEqual(LOW_PCT, 30)
        self.assertEqual(WARNING_PCT, 25)
        self.assertEqual(CRITICAL_PCT, 10)
        self.assertEqual(battery_band(None), "hidden")
        self.assertEqual(battery_band(110), "hidden")
        self.assertEqual(battery_band(66), "healthy")
        self.assertEqual(battery_band(51), "healthy")
        self.assertEqual(battery_band(50), "mid")
        self.assertEqual(battery_band(31), "mid")
        self.assertEqual(battery_band(30), "low")
        self.assertEqual(battery_band(25), "low")
        self.assertEqual(battery_band(10), "low")

    def test_gauge_hides_until_valid_and_on_no_battery(self):
        gauge = BatteryBorderGauge()
        self.addCleanup(gauge.close)
        self.assertFalse(gauge.isVisible())
        gauge.set_reading(66, False, True)
        self.assertTrue(gauge.isVisible())
        gauge.set_reading(110, False, False)
        self.assertFalse(gauge.isVisible())
        gauge.set_reading(None, False, False)
        self.assertFalse(gauge.isVisible())

    def test_low_band_pulses_at_thirty_percent(self):
        gauge = BatteryBorderGauge()
        self.addCleanup(gauge.close)
        gauge.set_reading(31, False, True)
        self.assertFalse(gauge._timer.isActive())
        gauge.set_reading(30, False, True)
        self.assertTrue(gauge._timer.isActive())
        gauge.set_reading(30, True, True)
        self.assertFalse(gauge._timer.isActive())

    def test_warning_stage_is_throttled(self):
        warn = BatteryWarningState(WARNING_PCT)
        self.assertFalse(warn.update(26, False, True))
        self.assertTrue(warn.update(25, False, True))
        self.assertTrue(warn.visible)
        self.assertFalse(warn.update(24, False, True))
        warn.dismiss()
        self.assertFalse(warn.visible)
        self.assertFalse(warn.update(23, False, True))
        self.assertFalse(warn.update(40, False, True))
        self.assertTrue(warn.update(25, False, True))
        self.assertFalse(warn.update(24, True, True))
        text = warning_text(25)
        self.assertIn("25%", text)
        self.assertIn("charge it soon", text)
        self.assertTrue(battery_needs_charge_warning(25, False, True))
        self.assertFalse(battery_needs_charge_warning(26, False, True))
        self.assertFalse(battery_needs_charge_warning(25, True, True))

    def test_critical_warning_is_throttled(self):
        warn = BatteryWarningState(CRITICAL_PCT)
        self.assertFalse(warn.update(11, False, True))
        self.assertTrue(warn.update(10, False, True))
        self.assertTrue(warn.visible)
        self.assertFalse(warn.update(9, False, True))
        warn.dismiss()
        self.assertFalse(warn.visible)
        self.assertFalse(warn.update(8, False, True))
        self.assertFalse(warn.update(40, False, True))
        self.assertTrue(warn.update(10, False, True))
        self.assertFalse(warn.update(9, True, True))
        text = critical_warning_text(9)
        self.assertIn("9%", text)
        self.assertIn("Capture was stopped to protect the battery", text)
        self.assertIn("Run is locked for battery protection", text)
        self.assertIn("not a software lockup", text)
        self.assertIn("You can dismiss this popup; Run stays locked", text)
        self.assertIn("cannot be turned off", text)
        self.assertIn("charge to at least 50%", text)
        self.assertIn("come back", text)
        notice = run_locked_notice_text(8)
        self.assertIn("Run is still locked for battery protection", notice)
        self.assertIn("not a software lockup", notice)
        self.assertIn("cannot be turned off", notice)
        self.assertEqual(
            run_locked_status_text(),
            "Run locked (battery <= 10% — plug in to resume)",
        )
        self.assertEqual(LOCKED_NOTICE_LIMIT, 3)
        self.assertTrue(battery_blocks_run(10, False, True))
        self.assertFalse(battery_blocks_run(11, False, True))
        self.assertFalse(battery_blocks_run(10, True, True))

    def _live_window(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my_tests"))
        self.addCleanup(win.close)
        win.show()
        win.hw_cb.setCurrentText("Live USB VTO2004")
        self._app.processEvents()
        return win

    def test_window_shows_border_gauge_for_live_usb_reading(self):
        win = self._live_window()
        self.assertFalse(win.battery_gauge.isVisible())
        win.on_battery({"level": 66, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertTrue(win.battery_gauge.isVisible())
        win.on_battery({"level": 110, "charge": 0, "charging": False, "present": False})
        self._app.processEvents()
        self.assertFalse(win.battery_gauge.isVisible())

    def test_window_warns_at_twenty_five_without_stopping(self):
        win = self._live_window()
        win.usb_worker.running = True
        win.on_battery({"level": 26, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertIsNone(win._battery_dlg)
        self.assertTrue(win.usb_worker.running)
        win.on_battery({"level": 25, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertEqual(win._battery_dlg_stage, "warning")
        self.assertIn("25%", win._battery_dlg.text())
        self.assertTrue(win.usb_worker.running)
        self.assertFalse(win._battery_run_lockout())
        win.on_battery({"level": 24, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertEqual(win._battery_dlg_stage, "warning")
        self.assertTrue(win.usb_worker.running)
        win.on_battery({"level": 24, "charge": 1, "charging": True, "present": True})
        self._app.processEvents()
        self.assertIsNone(win._battery_dlg)
        self.assertTrue(win.usb_worker.running)

    def test_window_stops_capture_at_ten_percent(self):
        win = self._live_window()
        win.usb_worker.running = True
        win.on_battery({"level": 25, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertEqual(win._battery_dlg_stage, "warning")
        win.on_battery({"level": 10, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertFalse(win.usb_worker.running)
        self.assertTrue(win.battery_gauge.isVisible())
        self.assertEqual(win._battery_dlg_stage, "critical")
        self.assertIn("Capture was stopped to protect the battery", win._battery_dlg.text())
        self.assertIn("Run is locked for battery protection", win._battery_dlg.text())
        self.assertIn("not a software lockup", win._battery_dlg.text())
        self.assertIsNone(win._battery_dlg.checkBox())
        self.assertEqual(
            win._battery_dlg.standardButtons(),
            QMessageBox.StandardButton.Ok,
        )
        self.assertIn(run_locked_status_text(), win.status_lbl.text())
        self.assertTrue(win._battery_run_lockout())
        win.on_battery({"level": 9, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertFalse(win.usb_worker.running)
        self.assertEqual(win._battery_dlg_stage, "critical")
        win.on_battery({"level": 9, "charge": 1, "charging": True, "present": True})
        self._app.processEvents()
        self.assertIsNone(win._battery_dlg)
        self.assertFalse(win._battery_run_lockout())
        win.usb_worker.running = True
        win.on_battery({"level": 11, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertTrue(win.usb_worker.running)
        self.assertFalse(win._battery_run_lockout())

    def test_window_jump_to_critical_skips_warning_dialog(self):
        win = self._live_window()
        win.usb_worker.running = True
        win.on_battery({"level": 8, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertFalse(win.usb_worker.running)
        self.assertEqual(win._battery_dlg_stage, "critical")
        self.assertIn("8%", win._battery_dlg.text())
        self.assertFalse(win._battery_warn.visible)

    def _arm_paused_usb(self, win):
        win.usb_worker.isRunning = lambda: True
        win.usb_worker.resume = lambda: setattr(win.usb_worker, "running", True)
        win.usb_worker.pause = lambda: setattr(win.usb_worker, "running", False)

    def test_blocked_run_shows_lock_notice_and_keeps_status(self):
        win = self._live_window()
        self._arm_paused_usb(win)
        win.usb_worker.running = True
        win.on_battery({"level": 10, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertEqual(win._battery_dlg_stage, "critical")
        win._battery_dlg.close()
        self._app.processEvents()
        self.assertTrue(win._battery_run_lockout())
        self.assertIn(run_locked_status_text(), win.status_lbl.text())

        for attempt in range(1, LOCKED_NOTICE_LIMIT + 1):
            win.start_acq()
            self._app.processEvents()
            self.assertEqual(win._battery_dlg_stage, "locked")
            self.assertIn("Run is still locked for battery protection", win._battery_dlg.text())
            self.assertIsNone(win._battery_dlg.checkBox())
            self.assertEqual(win._battery_lock_notices, attempt)
            win._battery_dlg.close()
            self._app.processEvents()
            win.on_battery({"level": 9, "charge": 0, "charging": False, "present": True})
            self._app.processEvents()
            self.assertFalse(win.usb_worker.running)
            self.assertTrue(win._battery_run_lockout())
            self.assertIn(run_locked_status_text(), win.status_lbl.text())

        win.start_acq()
        self._app.processEvents()
        self.assertEqual(win._battery_lock_notices, LOCKED_NOTICE_LIMIT)
        self.assertFalse(win._battery_dlg is not None and win._battery_dlg.isVisible())
        win.on_battery({"level": 9, "charge": 0, "charging": False, "present": True})
        self._app.processEvents()
        self.assertFalse(win.usb_worker.running)
        self.assertIn(run_locked_status_text(), win.status_lbl.text())

        win.on_status("Stopped")
        self.assertIn(run_locked_status_text(), win.status_lbl.text())
        win.on_battery({"level": 9, "charge": 1, "charging": True, "present": True})
        self._app.processEvents()
        self.assertFalse(win._battery_run_lockout())
        self.assertNotIn(run_locked_status_text(), win.status_lbl.text())
        self.assertEqual(win._battery_lock_notices, 0)


if __name__ == "__main__":
    unittest.main()
