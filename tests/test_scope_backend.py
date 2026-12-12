# SPDX-License-Identifier: GPL-3.0-or-later
"""sigrok-cli command line and live .sr parsing for the USB scope worker."""

import inspect
import os
import struct
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from main import OscilloscopeWindow  # noqa: E402
from scope_backend import ScopeWorker, _parse_rate  # noqa: E402


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


def _configs(cmd):
    values = []
    for idx, arg in enumerate(cmd):
        if arg == "--config" and idx + 1 < len(cmd):
            values.append(cmd[idx + 1])
    return values


class RateAndSessionTests(unittest.TestCase):
    def test_samplerate_units(self):
        self.assertEqual(_parse_rate("50 MHz"), 50_000_000.0)
        self.assertEqual(_parse_rate("50MHz"), 50_000_000.0)
        self.assertEqual(_parse_rate("2 kHz"), 2_000.0)
        self.assertEqual(_parse_rate("125 Hz"), 125.0)
        self.assertEqual(_parse_rate("50000000"), 50_000_000.0)

    def test_parse_sr_frames_and_rate(self):
        _app()
        worker = ScopeWorker()
        samples = [0.0, 1.5, -2.25]
        payload = struct.pack("<%df" % len(samples), *samples)
        second = struct.pack("<2f", 3.0, 4.0)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "live.sr")
            with zipfile.ZipFile(path, "w") as zf:
                zf.writestr("version", b"2")
                zf.writestr(
                    "metadata",
                    "[device 1]\nsamplerate=50 MHz\ntotal analog=1\nanalog1=CH1\n",
                )
                zf.writestr("analog-1-1-1", payload)
                zf.writestr("analog-1-1-2", second)
            frames, rate = worker._parse_sr(path)
        self.assertEqual(rate, 50_000_000.0)
        self.assertEqual(len(frames), 2)
        self.assertEqual(list(frames[0]), ["CH1"])
        self.assertEqual(frames[0]["CH1"].dtype, "<f4")
        for got, want in zip(frames[0]["CH1"].tolist(), samples):
            self.assertAlmostEqual(got, want, places=5)
        self.assertAlmostEqual(float(frames[1]["CH1"][0]), 3.0, places=5)
        self.assertAlmostEqual(float(frames[1]["CH1"][1]), 4.0, places=5)


class BuildCommandTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _worker(self, **settings):
        worker = ScopeWorker()
        if settings:
            worker.update_settings(settings)
        return worker

    def test_ch1_live_keeps_timebase_off_the_channel_group(self):
        worker = self._worker(
            vdiv=["1V", "5V", "5V", "5V"],
            coupling=["DC", "DC", "DC", "DC"],
            enabled=[True, False, False, False],
            device_mode="Auto",
            timebase="1ms",
        )
        cmd = worker._build_cmd("/tmp/ch1_live.sr")
        self.assertEqual(cmd[0], worker._cli_bin)
        self.assertEqual(cmd[1:3], ["-d", "micsig-vto2004"])
        self.assertIn("-C", cmd)
        self.assertEqual(cmd[cmd.index("-C") + 1], "CH1")
        self.assertNotIn("-g", cmd)
        configs = _configs(cmd)
        self.assertIn("timebase=1ms", configs)
        self.assertIn("channel_group=CH1:vdiv=1V:coupling=DC", configs)
        self.assertTrue(all("vdiv=" not in item or item.startswith("channel_group=") for item in configs))
        self.assertNotIn("triggersource=", ":".join(configs))
        self.assertEqual(cmd[cmd.index("--frames") + 1], "8")
        self.assertEqual(cmd[-2:], ["-o", "/tmp/ch1_live.sr"])

    def test_normal_trigger_and_several_channels(self):
        worker = self._worker(
            vdiv=["1V", "2V", "5V", "10V"],
            coupling=["DC", "AC", "GND", "DC"],
            enabled=[True, True, False, True],
            triggersource="CH2",
            triggerslope="f",
            triggerlevel=1.5,
            device_mode="Normal",
            timebase="200us",
        )
        cmd = worker._build_cmd("out.sr")
        self.assertEqual(cmd[cmd.index("-C") + 1], "CH1,CH2,CH4")
        configs = _configs(cmd)
        self.assertIn(
            "timebase=200us:triggersource=CH2:triggerslope=f:triggerlevel=1.500:device_mode=Normal",
            configs,
        )
        self.assertIn("channel_group=CH1:vdiv=1V:coupling=DC", configs)
        self.assertIn("channel_group=CH2:vdiv=2V:coupling=AC", configs)
        self.assertIn("channel_group=CH4:vdiv=10V:coupling=DC", configs)
        self.assertFalse(any(item.startswith("channel_group=CH3:") for item in configs))
        joined = " ".join(configs)
        self.assertNotIn("timebase=200us:channel_group", joined)
        self.assertNotIn("vdiv=1V:timebase", joined)

    def test_single_is_one_frame_and_free_run_skips_trigger_keys(self):
        worker = self._worker(device_mode="Single", timebase="1ms", triggerlevel=0.2)
        cmd = worker._build_cmd("out.sr")
        self.assertEqual(cmd[cmd.index("--frames") + 1], "1")
        device = _configs(cmd)[0]
        self.assertIn("device_mode=Single", device)
        self.assertIn("triggerlevel=0.200", device)

        worker.update_settings({"device_mode": "No Trigger (Free-Run)"})
        configs = _configs(worker._build_cmd("out.sr"))
        self.assertEqual(configs[0], "timebase=1ms")
        self.assertNotIn("device_mode=", configs[0])
        self.assertEqual(worker._build_cmd("out.sr")[worker._build_cmd("out.sr").index("--frames") + 1], "8")

    def test_windows_cli_lookup_is_unchanged(self):
        src = inspect.getsource(ScopeWorker.__init__)
        self.assertIn('os.path.join(os.path.dirname(__file__), "..", "prefix")', src)
        self.assertIn("os.pathsep", src)
        self.assertIn('os.name != "nt"', src)
        self.assertIn('"sigrok-cli.exe" if os.name == "nt" else "sigrok-cli"', src)


class StopCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()

    def _script(self, body):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "sigrok-cli")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env python3\n")
            fh.write(textwrap.dedent(body))
        os.chmod(path, 0o755)
        return path

    def test_stop_terminates_the_child_without_waiting_it_out(self):
        worker = ScopeWorker()
        proc = subprocess.Popen(["sleep", "30"])
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        worker._proc = proc
        worker.running = True
        started = time.monotonic()
        worker.stop()
        proc.wait(timeout=2)
        self.assertLess(time.monotonic() - started, 2.0)
        self.assertIsNotNone(proc.poll())
        self.assertFalse(worker.running)

    def test_run_retries_with_backoff_and_stop_ends_it(self):
        log = tempfile.NamedTemporaryFile(prefix="sigrok-fail-", delete=False)
        log.close()
        self.addCleanup(lambda: os.path.exists(log.name) and os.remove(log.name))
        script = self._script(
            """
            import os, sys, time
            with open(os.environ["FAKE_CLI_LOG"], "a", encoding="utf-8") as fh:
                fh.write(f"{time.monotonic():.6f}\\n")
            sys.stderr.write("Failed to set device option 'timebase': not applicable.\\n")
            sys.exit(1)
            """
        )
        worker = ScopeWorker()
        worker._cli_bin = script
        worker._env["FAKE_CLI_LOG"] = log.name
        worker.update_settings({"timebase": "1ms"})
        worker.running = True
        worker.start()
        time.sleep(1.0)
        worker.stop()
        self.assertTrue(worker.wait(2000))
        self.assertFalse(worker.isRunning())
        with open(log.name, encoding="utf-8") as fh:
            stamps = [float(line) for line in fh if line.strip()]
        self.assertGreaterEqual(len(stamps), 2)
        self.assertLessEqual(len(stamps), 5)
        self.assertGreaterEqual(stamps[1] - stamps[0], 0.25)

    def test_source_switch_does_not_wait_out_sigrok(self):
        log = tempfile.NamedTemporaryFile(prefix="sigrok-sleep-", delete=False)
        log.close()
        self.addCleanup(lambda: os.path.exists(log.name) and os.remove(log.name))
        script = self._script(
            """
            import os, time
            with open(os.environ["FAKE_CLI_LOG"], "a", encoding="utf-8") as fh:
                fh.write("start\\n")
            time.sleep(30)
            """
        )
        settings_dir = tempfile.TemporaryDirectory()
        self.addCleanup(settings_dir.cleanup)
        from PyQt6.QtCore import QSettings

        settings = QSettings(
            os.path.join(settings_dir.name, "scope.ini"), QSettings.Format.IniFormat
        )
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(settings_dir.name, "tests"))
        self.addCleanup(win.close)
        win.usb_worker._cli_bin = script
        win.usb_worker._env["FAKE_CLI_LOG"] = log.name
        win.show()
        self._app.processEvents()
        win.hw_cb.setCurrentText("Live USB VTO2004")
        self._app.processEvents()
        win.start_acq()
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not os.path.exists(log.name):
            self._app.processEvents()
            time.sleep(0.02)
        started = time.monotonic()
        while time.monotonic() - started < 3:
            self._app.processEvents()
            if os.path.getsize(log.name):
                break
            time.sleep(0.02)
        else:
            self.fail("fake sigrok-cli never started")
        switched = time.monotonic()
        win.hw_cb.setCurrentText("Simulator")
        self._app.processEvents()
        self.assertLess(time.monotonic() - switched, 2.0)
        self.assertFalse(win.usb_worker.isRunning())
        self.assertTrue(win.sim_worker.isRunning())
        self.assertIs(win.active_worker(), win.sim_worker)
        win.stop_acq()
        self.assertTrue(win.sim_worker.wait(2000))


if __name__ == "__main__":
    unittest.main()
