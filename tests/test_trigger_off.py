"""Trigger Off must stay responsive during live capture."""

import os
import sys
import tempfile
import textwrap
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

import numpy as np
from PyQt6.QtCore import QSettings, QTimer
from PyQt6.QtWidgets import QApplication

from main import OscilloscopeWindow  # noqa: E402
from vto_stream import encode_vto_frame  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


class TriggerOffLiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _window(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my"))
        self.addCleanup(win.close)
        win.show()
        self._app.processEvents()
        return win, tmp.name

    def _pump(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self._app.processEvents()
            time.sleep(0.01)

    def test_off_and_auto_share_the_free_run_command(self):
        win, _tmp = self._window()
        win.mode_cb.setCurrentText("Off")
        self._app.processEvents()
        off = " ".join(win.usb_worker._build_args())
        win.mode_cb.setCurrentText("Auto")
        self._app.processEvents()
        auto = " ".join(win.usb_worker._build_args())
        self.assertNotIn("device_mode=", off)
        self.assertNotIn("device_mode=", auto)
        win.mode_cb.setCurrentText("Off")
        self._app.processEvents()
        off_sig = win.usb_worker._command_signature()
        win.mode_cb.setCurrentText("Auto")
        self._app.processEvents()
        self.assertEqual(win.usb_worker._command_signature(), off_sig)
        win.mode_cb.setCurrentText("Normal")
        self._app.processEvents()
        self.assertIn("device_mode=Normal", " ".join(win.usb_worker._build_args()))
        win.mode_cb.setCurrentText("Off")
        self._app.processEvents()
        self.assertNotIn("device_mode=", " ".join(win.usb_worker._build_args()))
        self.assertFalse(win.view.trig_line.isVisible())

    def test_rapid_off_switching_during_simulator_keeps_gui_alive(self):
        win, _tmp = self._window()
        win.hw_cb.setCurrentText("Simulator")
        win.start_acq()
        self._pump(0.2)
        ticks = {"n": 0}
        timer = QTimer()
        timer.timeout.connect(lambda: ticks.__setitem__("n", ticks["n"] + 1))
        timer.start(20)
        started = time.monotonic()
        for mode in ("Auto", "Off", "Normal", "Off", "Auto", "Off", "Normal", "Off"):
            t0 = time.monotonic()
            win.mode_cb.setCurrentText(mode)
            self.assertLess(time.monotonic() - t0, 0.25, mode)
            self._app.processEvents()
        self._pump(0.25)
        self.assertGreaterEqual(ticks["n"], 4)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertEqual(win.mode_cb.currentText(), "Off")
        self.assertFalse(win.view.trig_line.isVisible())
        self.assertTrue(win.sim_worker.isRunning())
        stop_at = time.monotonic()
        win.stop_acq()
        self._app.processEvents()
        self.assertLess(time.monotonic() - stop_at, 0.25)
        timer.stop()

    def test_leaving_normal_for_off_does_not_block_gui_on_usb_restart(self):
        win, tmp = self._window()
        payload = encode_vto_frame(
            [("CH1", np.array([0.2, -0.2, 0.1, -0.1], dtype="<f4"))], 1000
        )
        script = os.path.join(tmp, "fake_cli.py")
        log = os.path.join(tmp, "starts.log")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import sys, time, threading
                payload = {payload!r}
                log = {log!r}
                with open(log, "a", encoding="utf-8") as fh:
                    fh.write(" ".join(sys.argv[1:]) + "\\n")
                state = {{"quit": False}}
                def watch():
                    for raw in sys.stdin:
                        if raw.strip() == "quit":
                            state["quit"] = True
                            break
                threading.Thread(target=watch, daemon=True).start()
                waiting = any("device_mode=Normal" in arg for arg in sys.argv)
                if waiting:
                    sys.stderr.write("Waiting for a trigger.\\n")
                    sys.stderr.flush()
                while not state["quit"]:
                    if not waiting:
                        sys.stdout.buffer.write(payload)
                        sys.stdout.buffer.flush()
                    time.sleep(0.03)
            """))
        win.usb_worker._cli_bin = script
        win.hw_cb.setCurrentText("Live USB VTO2004")
        self._app.processEvents()
        win.start_acq()
        self._pump(0.35)

        ticks = {"n": 0}
        timer = QTimer()
        timer.timeout.connect(lambda: ticks.__setitem__("n", ticks["n"] + 1))
        timer.start(20)

        win.mode_cb.setCurrentText("Normal")
        self._pump(0.45)
        self.assertTrue(win.view.trig_line.isVisible())

        switched = time.monotonic()
        win.mode_cb.setCurrentText("Off")
        self.assertLess(time.monotonic() - switched, 0.25)
        self._pump(0.7)
        self.assertGreaterEqual(ticks["n"], 5)
        self.assertFalse(win.view.trig_line.isVisible())
        self.assertEqual(win.usb_worker.settings.get("device_mode"), "Off")
        self.assertTrue(win.usb_worker.isRunning())
        self.assertNotIn("device_mode=Normal", " ".join(win.usb_worker._build_args()))

        # Off -> Auto is still free-run on the wire, and the GUI stays alive.
        win.mode_cb.setCurrentText("Auto")
        self._pump(0.2)
        win.mode_cb.setCurrentText("Off")
        self._pump(0.2)
        self.assertFalse(win.view.trig_line.isVisible())

        stop_at = time.monotonic()
        win.stop_acq()
        self._pump(0.2)
        self.assertLess(time.monotonic() - stop_at, 0.5)
        timer.stop()
        win._shutdown_workers()
        self.assertTrue(win.usb_worker.wait(2000))


if __name__ == "__main__":
    unittest.main()
