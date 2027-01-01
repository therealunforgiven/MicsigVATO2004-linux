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

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "ui"))

from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from main import OscilloscopeWindow  # noqa: E402
from scope_backend import (  # noqa: E402
    NO_USB_SCOPE_STATUS,
    OPEN_USB_SCOPE_STATUS,
    RESTART_DEBOUNCE_S,
    ScopeWorker,
    _parse_rate,
    calibration_log_path,
    live_usb_exit_status,
    range_log_path,
    save_calibration_lines,
    save_range_lines,
)
from vto_stream import VtoFrameParser, encode_vto_frame, split_config  # noqa: E402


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
    def test_missing_usb_scope_status_is_explicit(self):
        self.assertEqual(live_usb_exit_status("No devices found."), NO_USB_SCOPE_STATUS)
        self.assertIn("Simulator", NO_USB_SCOPE_STATUS)
        self.assertEqual(live_usb_exit_status("Failed to open device."), OPEN_USB_SCOPE_STATUS)
        self.assertEqual(live_usb_exit_status("Waiting for trigger"), "Armed (Waiting...)")
        self.assertEqual(live_usb_exit_status(""), "Busy")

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

    def test_fresh_worker_defaults_ch1_to_5v(self):
        worker = self._worker()
        configs = _configs(worker._build_cmd())
        self.assertIn("channel_group=CH1:vdiv=5V:coupling=DC", configs)
        self.assertNotIn("channel_group=CH1:vdiv=1V:coupling=DC", configs)

    def test_ch1_live_keeps_timebase_off_the_channel_group(self):
        worker = self._worker(
            vdiv=["1V", "5V", "5V", "5V"],
            coupling=["DC", "DC", "DC", "DC"],
            enabled=[True, False, False, False],
            device_mode="Auto",
            timebase="1ms",
        )
        cmd = worker._build_cmd()
        self.assertEqual(cmd[0], sys.executable)
        self.assertEqual(cmd[1], "-u")
        self.assertTrue(cmd[2].endswith("vto_stream.py"))
        self.assertEqual(cmd[3:5], ["-d", "micsig-vto2004"])
        self.assertIn("-C", cmd)
        self.assertEqual(cmd[cmd.index("-C") + 1], "CH1")
        self.assertNotIn("-g", cmd)
        configs = _configs(cmd)
        self.assertIn("timebase=1ms", configs)
        self.assertIn("channel_group=CH1:vdiv=1V:coupling=DC", configs)
        self.assertTrue(all("vdiv=" not in item or item.startswith("channel_group=") for item in configs))
        self.assertNotIn("triggersource=", ":".join(configs))
        self.assertIn("--continuous", cmd)
        self.assertNotIn("--frames", cmd)
        self.assertNotIn("-o", cmd)
        worker._cli_bin = "/tmp/sigrok-cli"
        overridden = worker._build_cmd()
        self.assertEqual(overridden[0], "/tmp/sigrok-cli")
        self.assertIn("--continuous", overridden)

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
        cmd = worker._build_cmd()
        self.assertEqual(cmd[cmd.index("-C") + 1], "CH1,CH2,CH4")
        self.assertIn("--continuous", cmd)
        self.assertNotIn("-o", cmd)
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
        cmd = worker._build_cmd()
        self.assertEqual(cmd[cmd.index("--frames") + 1], "1")
        self.assertNotIn("--continuous", cmd)
        self.assertNotIn("-o", cmd)
        device = _configs(cmd)[0]
        self.assertIn("device_mode=Single", device)
        self.assertIn("triggerlevel=0.200", device)

    def test_trigger_level_is_sent_as_bnc_volts(self):
        worker = self._worker(
            device_mode="Normal",
            triggersource="CH1",
            triggerlevel=15.0,
            probe=[10.0, 1.0, 1.0, 1.0],
            timebase="1ms",
        )
        device = _configs(worker._build_cmd())[0]
        self.assertIn("triggerlevel=1.500", device)

        worker.update_settings({"device_mode": "Off"})
        free = worker._build_cmd()
        configs = _configs(free)
        self.assertEqual(configs[0], "timebase=1ms")
        self.assertNotIn("device_mode=", configs[0])
        self.assertIn("--continuous", free)
        self.assertNotIn("--frames", free)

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

    def test_missing_device_reports_clear_live_usb_status(self):
        script = self._script(
            """
            import sys
            sys.stderr.write("No devices found.\\n")
            sys.exit(1)
            """
        )
        worker = ScopeWorker()
        worker._cli_bin = script
        statuses = []
        _connect(worker.status_changed, statuses.append)
        worker.running = True
        worker.start()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and NO_USB_SCOPE_STATUS not in statuses:
            time.sleep(0.02)
        time.sleep(0.6)
        worker.stop()
        self.assertTrue(worker.wait(2000))
        self.assertIn(NO_USB_SCOPE_STATUS, statuses)
        after = statuses[statuses.index(NO_USB_SCOPE_STATUS) + 1:]
        self.assertNotIn("Running (Live USB)", after)

    def test_running_status_waits_for_the_first_live_frame(self):
        payload = encode_vto_frame(
            [("CH1", np.array([0.0, 1.0, 0.0, 1.0], dtype="<f4"))],
            1_000_000,
        )
        script = self._script(
            """
            import sys, time
            time.sleep(0.3)
            sys.stdout.buffer.write(%r)
            sys.stdout.buffer.flush()
            time.sleep(2)
            """
            % payload
        )
        worker = ScopeWorker()
        worker._cli_bin = script
        worker.update_settings({"device_mode": "Auto", "timebase": "1ms"})
        statuses = []
        frames = []
        _connect(worker.status_changed, statuses.append)
        _connect(worker.frame_ready, lambda traces, rate: frames.append(rate))
        worker.running = True
        worker.start()
        self.addCleanup(lambda: worker.isRunning() and (worker.stop(), worker.wait(2000)))
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and "Running (Live USB)" not in statuses:
            time.sleep(0.02)
        worker.stop()
        self.assertTrue(worker.wait(2000))
        self.assertTrue(frames)
        self.assertIn("Running (Live USB)", statuses)
        self.assertNotIn(NO_USB_SCOPE_STATUS, statuses)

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
        win._shutdown_workers()
        self.assertTrue(win.sim_worker.wait(2000))


def _connect(signal, sink):
    signal.connect(sink, Qt.ConnectionType.DirectConnection)


class FrameStreamTests(unittest.TestCase):
    def test_exact_float32_demux_across_chunk_boundaries(self):
        ch1 = np.array([0.012345679, -2.5, 1.0e-7, 10.125], dtype="<f4")
        ch2 = np.array([3.25, -0.0001234567], dtype="<f4")
        ch4 = np.array([8.0], dtype="<f4")
        first = encode_vto_frame([("CH1", ch1), ("CH2", ch2)], 50_000_000)
        second = encode_vto_frame([("CH1", ch1[:2]), ("CH4", ch4)], 12_500_000)
        blob = b"\xff\x00" + first + second
        parser = VtoFrameParser()
        got = []
        for offset in range(0, len(blob), 3):
            got.extend(parser.feed(blob[offset:offset + 3]))
        self.assertEqual(len(got), 2)
        traces, rate = got[0]
        self.assertEqual(rate, 50_000_000.0)
        self.assertEqual(list(traces), ["CH1", "CH2"])
        self.assertEqual(traces["CH1"].tobytes(), ch1.tobytes())
        self.assertEqual(traces["CH2"].tobytes(), ch2.tobytes())
        self.assertEqual(traces["CH1"].dtype, np.dtype("<f4"))
        traces, rate = got[1]
        self.assertEqual(rate, 12_500_000.0)
        self.assertEqual(list(traces), ["CH1", "CH4"])
        self.assertEqual(len(traces["CH1"]), 2)
        self.assertEqual(traces["CH1"].tobytes(), ch1[:2].tobytes())
        self.assertEqual(traces["CH4"].tobytes(), ch4.tobytes())
        self.assertNotEqual(traces["CH1"].tobytes(), ch2.tobytes())

    def test_partial_frame_is_not_emitted_until_complete(self):
        payload = encode_vto_frame(
            [("CH1", np.array([1.0, 2.0, 3.0], dtype="<f4"))], 1000
        )
        parser = VtoFrameParser()
        self.assertEqual(parser.feed(payload[:-5]), [])
        frames = parser.feed(payload[-5:])
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0][0]["CH1"].tolist(), [1.0, 2.0, 3.0])

    def test_config_splitter_keeps_channel_group_apart_from_device_keys(self):
        group, pairs = split_config("channel_group=CH2:vdiv=2V:coupling=AC")
        self.assertEqual(group, "CH2")
        self.assertEqual(pairs, [("vdiv", "2V"), ("coupling", "AC")])
        group, pairs = split_config(
            "timebase=200us:triggersource=CH2:triggerslope=f:triggerlevel=1.500:device_mode=Normal"
        )
        self.assertIsNone(group)
        self.assertEqual(pairs[0], ("timebase", "200us"))
        self.assertEqual(pairs[-1], ("device_mode", "Normal"))


class LiveStreamBehaviorTests(unittest.TestCase):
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

    def _wait_thread(self, worker, timeout=2.0):
        self.assertTrue(worker.wait(int(timeout * 1000)))
        self.assertFalse(worker.isRunning())

    def test_single_emits_one_frame_then_triggered(self):
        payload = encode_vto_frame(
            [("CH1", np.array([1.5, -1.25], dtype="<f4")), ("CH2", np.array([0.25], dtype="<f4"))],
            50_000_000,
        )
        script = self._script(
            """
            import sys
            sys.stdout.buffer.write(%r)
            sys.stdout.buffer.flush()
            """
            % payload
        )
        worker = ScopeWorker()
        worker._cli_bin = script
        worker.update_settings({"device_mode": "Single", "timebase": "1ms", "triggerlevel": 0.5})
        frames = []
        statuses = []
        _connect(worker.frame_ready, lambda traces, rate: frames.append((traces, rate)))
        _connect(worker.status_changed, statuses.append)
        worker.running = True
        worker.start()
        self._wait_thread(worker)
        self.assertEqual(len(frames), 1)
        traces, rate = frames[0]
        self.assertEqual(rate, 50_000_000.0)
        self.assertEqual(list(traces), ["CH1", "CH2"])
        self.assertEqual(traces["CH1"].tolist(), [1.5, -1.25])
        self.assertAlmostEqual(float(traces["CH2"][0]), 0.25, places=5)
        self.assertIn("Triggered (Single)", statuses)
        self.assertEqual(statuses[-1], "Triggered (Single)")
        self.assertNotIn("--continuous", worker._build_cmd())

    def test_settings_change_restarts_once_after_debounce(self):
        log = tempfile.NamedTemporaryFile(prefix="sigrok-restart-", delete=False)
        log.close()
        self.addCleanup(lambda: os.path.exists(log.name) and os.remove(log.name))
        script = self._script(
            """
            import os, sys, time
            with open(os.environ["FAKE_CLI_LOG"], "a", encoding="utf-8") as fh:
                fh.write("%.6f %s\\n" % (time.monotonic(), " ".join(sys.argv[1:])))
            while True:
                time.sleep(0.05)
            """
        )
        worker = ScopeWorker()
        worker._cli_bin = script
        worker._env["FAKE_CLI_LOG"] = log.name
        worker.update_settings({"device_mode": "Auto", "timebase": "1ms"})
        worker.running = True
        worker.start()
        self.addCleanup(lambda: worker.isRunning() and (worker.stop(), worker.wait(2000)))

        def lines():
            with open(log.name, encoding="utf-8") as fh:
                return [line.strip() for line in fh if line.strip()]

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and len(lines()) < 1:
            time.sleep(0.02)
        self.assertEqual(len(lines()), 1, lines())
        self.assertIn("timebase=1ms", lines()[0])
        self.assertIn("--continuous", lines()[0])

        worker.update_settings({"timebase": "2ms"})
        time.sleep(0.04)
        worker.update_settings({"timebase": "5ms"})
        time.sleep(0.04)
        changed = time.monotonic()
        worker.update_settings({"timebase": "10ms"})
        time.sleep(0.08)
        self.assertEqual(len(lines()), 1, lines())

        deadline = time.monotonic() + 1.2
        while time.monotonic() < deadline and len(lines()) < 2:
            time.sleep(0.02)
        got = lines()
        self.assertEqual(len(got), 2, got)
        stamp = float(got[1].split()[0])
        self.assertGreaterEqual(stamp - changed, RESTART_DEBOUNCE_S - 0.05)
        self.assertLess(stamp - changed, 0.8)
        self.assertIn("timebase=10ms", got[1])
        self.assertNotIn("timebase=2ms", got[1])
        self.assertNotIn("timebase=5ms", got[1])
        worker.stop()
        self._wait_thread(worker)

    def test_frame_is_emitted_while_the_process_stays_open(self):
        payload = encode_vto_frame(
            [("CH1", np.array([1.0, 2.0], dtype="<f4"))], 1000
        )
        script = self._script(
            """
            import sys, time
            sys.stdout.buffer.write(%r)
            sys.stdout.buffer.flush()
            while True:
                time.sleep(0.05)
            """
            % payload
        )
        worker = ScopeWorker()
        worker._cli_bin = script
        worker.update_settings({"device_mode": "Auto", "timebase": "1ms"})
        frames = []
        _connect(worker.frame_ready, lambda traces, rate: frames.append((traces, rate)))
        worker.running = True
        worker.start()
        self.addCleanup(lambda: worker.isRunning() and (worker.stop(), worker.wait(2000)))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not frames:
            time.sleep(0.02)
        self.assertTrue(frames, "frame was held until the child exited")
        self.assertTrue(worker.isRunning())
        self.assertIsNotNone(worker._proc)
        self.assertIsNone(worker._proc.poll())
        self.assertEqual(frames[0][0]["CH1"].tolist(), [1.0, 2.0])
        self.assertEqual(frames[0][1], 1000.0)
        worker.stop()
        self._wait_thread(worker)

    def test_pause_resume_keeps_the_same_child_and_drops_stale_frames(self):
        payload = encode_vto_frame([("CH1", np.array([0.5, -0.5], dtype="<f4"))], 1000)
        log = tempfile.NamedTemporaryFile(prefix="sigrok-pause-", delete=False)
        log.close()
        self.addCleanup(lambda: os.path.exists(log.name) and os.remove(log.name))
        script = self._script(
            """
            import os, sys, time
            with open(os.environ["FAKE_CLI_LOG"], "a", encoding="utf-8") as fh:
                fh.write("start\\n")
                fh.flush()
            payload = %r
            state = {"paused": False, "quit": False}
            import threading
            def watch():
                for raw in sys.stdin:
                    cmd = raw.strip()
                    if cmd == "pause":
                        state["paused"] = True
                    elif cmd == "resume":
                        state["paused"] = False
                    elif cmd == "quit":
                        state["quit"] = True
                        break
            threading.Thread(target=watch, daemon=True).start()
            while not state["quit"]:
                if not state["paused"]:
                    sys.stdout.buffer.write(payload)
                    sys.stdout.buffer.flush()
                time.sleep(0.03)
            """
            % payload
        )
        worker = ScopeWorker()
        worker._cli_bin = script
        worker._env["FAKE_CLI_LOG"] = log.name
        worker.update_settings({"device_mode": "Off", "timebase": "1ms"})
        frames = []
        _connect(worker.frame_ready, lambda traces, rate: frames.append(traces))
        worker.running = True
        worker.start()
        self.addCleanup(lambda: worker.isRunning() and (worker.stop(), worker.wait(2000)))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not frames:
            time.sleep(0.02)
        self.assertTrue(frames)
        worker.pause()
        time.sleep(0.15)
        paused_count = len(frames)
        time.sleep(0.15)
        self.assertEqual(len(frames), paused_count, "frames leaked after pause")
        self.assertTrue(worker.isRunning())
        self.assertIsNotNone(worker._proc)
        self.assertIsNone(worker._proc.poll())
        t0 = time.monotonic()
        worker.resume()
        deadline = time.monotonic() + 1.0
        while time.monotonic() < deadline and len(frames) <= paused_count:
            time.sleep(0.01)
        self.assertGreater(len(frames), paused_count)
        self.assertLess(time.monotonic() - t0, 0.5)
        with open(log.name, encoding="utf-8") as fh:
            starts = [line for line in fh if line.strip()]
        self.assertEqual(starts, ["start\n"])
        worker.stop()
        self._wait_thread(worker)

    def test_waiting_for_trigger_does_not_reopen_the_stream(self):
        log = tempfile.NamedTemporaryFile(prefix="sigrok-wait-", delete=False)
        log.close()
        self.addCleanup(lambda: os.path.exists(log.name) and os.remove(log.name))
        script = self._script(
            """
            import os, sys, time
            with open(os.environ["FAKE_CLI_LOG"], "a", encoding="utf-8") as fh:
                fh.write("start\\n")
            sys.stderr.write("Waiting for a trigger.\\n")
            sys.stderr.flush()
            while True:
                time.sleep(0.05)
            """
        )
        worker = ScopeWorker()
        worker._cli_bin = script
        worker._env["FAKE_CLI_LOG"] = log.name
        worker.update_settings({"device_mode": "Normal", "timebase": "1ms"})
        statuses = []
        _connect(worker.status_changed, statuses.append)
        worker.running = True
        worker.start()
        self.addCleanup(lambda: worker.isRunning() and (worker.stop(), worker.wait(2000)))
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and "Armed (Waiting for trigger...)" not in statuses:
            time.sleep(0.02)
        self.assertIn("Armed (Waiting for trigger...)", statuses)
        time.sleep(0.45)
        with open(log.name, encoding="utf-8") as fh:
            starts = [line for line in fh if line.strip()]
        self.assertEqual(starts, ["start\n"])
        stopped = time.monotonic()
        worker.stop()
        self._wait_thread(worker)
        self.assertLess(time.monotonic() - stopped, 2.0)
        self.assertEqual(statuses[-1], "Stopped")

    def test_calibration_lines_are_saved(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "calibration.log")
        text = (
            "sr: Cal R164 CH1 range 4 code 0x7bb4.\n"
            "sr: noise that should not be saved\n"
            "sr: Cal merged CH1 range 4 code 0x7bb4.\n"
            "sr: Calibration in use: factory.\n"
        )
        saved = save_calibration_lines(text, path)
        self.assertEqual(saved, path)
        with open(path, encoding="utf-8") as fh:
            body = fh.read()
        self.assertIn("Cal R164 CH1 range 4 code 0x7bb4.", body)
        self.assertIn("Cal merged CH1 range 4 code 0x7bb4.", body)
        self.assertIn("Calibration in use: factory.", body)
        self.assertNotIn("noise that should not be saved", body)
        self.assertTrue(calibration_log_path().endswith(os.path.join("micsig-scope", "calibration.log")))
        self.assertIsNone(save_calibration_lines(text, path))
        range_path = os.path.join(tmp.name, "range.log")
        range_text = (
            "sr: CH2 slot 1 scale range 5 V want 5 V depth 50000 probe 1 "
            "raw counts min -80 max 90, header ADC min 10 max 200 (bytes 1/2), "
            "R241 0x1 0x2 0x3.\n"
            "sr: unrelated\n"
        )
        self.assertEqual(save_range_lines(range_text, range_path), range_path)
        with open(range_path, encoding="utf-8") as fh:
            saved_range = fh.read()
        self.assertIn("scale range 5 V want 5 V", saved_range)
        self.assertIn("raw counts min -80 max 90", saved_range)
        self.assertNotIn("unrelated", saved_range)
        self.assertTrue(range_log_path().endswith(os.path.join("micsig-scope", "range.log")))
        with open(range_path, "w", encoding="utf-8") as fh:
            fh.write("old\n" * 80000)
        self.assertGreater(os.path.getsize(range_path), 256 * 1024)
        save_range_lines(range_text, range_path)
        self.assertLessEqual(os.path.getsize(range_path), 256 * 1024)
        with open(range_path, encoding="utf-8") as fh:
            trimmed = fh.read()
        self.assertIn("raw counts min -80 max 90", trimmed)

    def test_live_apply_keeps_the_child_and_advances_generation(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        log = os.path.join(tmp.name, "cfg.log")
        script = os.path.join(tmp.name, "vto_stream.py")
        payload = encode_vto_frame(
            [("CH1", np.linspace(-0.2, 0.2, 64).astype("<f4"))],
            1_000_000,
        )
        with open(script, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(
                """
                import sys, threading, time
                frame = %r
                log = %r
                stop = False

                def reader():
                    global stop
                    for raw in sys.stdin:
                        line = raw.strip()
                        if line.startswith("cfg "):
                            with open(log, "a", encoding="utf-8") as out:
                                out.write(line + "\\n")
                            sys.stderr.write("Live settings applied.\\n")
                            sys.stderr.flush()
                        elif line in ("quit", "pause"):
                            if line == "quit":
                                stop = True
                                break

                threading.Thread(target=reader, daemon=True).start()
                while not stop:
                    sys.stdout.buffer.write(frame)
                    sys.stdout.buffer.flush()
                    time.sleep(0.03)
                """
                % (payload, log)
            ))
        worker = ScopeWorker()
        worker._cli_bin = script
        worker._live_apply_ok = True
        worker.calibration_log = os.path.join(tmp.name, "calibration.log")
        worker.update_settings({
            "device_mode": "Auto",
            "timebase": "1ms",
            "enabled": [True, False, False, False],
            "capture_gen": 1,
        })
        frames = []
        _connect(worker.frame_ready, lambda traces, rate: frames.append(rate))
        worker.running = True
        worker.start()
        self.addCleanup(lambda: worker.isRunning() and (worker.stop(), worker.wait(2000)))

        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and not frames:
            time.sleep(0.02)
        self.assertTrue(frames, "live-apply child produced no frames")
        with worker._lock:
            proc = worker._proc
        self.assertIsNotNone(proc)
        pid = proc.pid

        worker.update_settings({"timebase": "2ms", "capture_gen": 2})
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and worker.applied_gen != 2:
            time.sleep(0.02)
        self.assertEqual(worker.applied_gen, 2)
        with open(log, encoding="utf-8") as fh:
            cfg_lines = [line.strip() for line in fh if line.strip()]
        self.assertTrue(any(line.startswith("cfg ") for line in cfg_lines), cfg_lines)
        with worker._lock:
            proc = worker._proc
        self.assertIsNotNone(proc)
        self.assertEqual(proc.pid, pid)
        self.assertIsNone(proc.poll())
        before = len(frames)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and len(frames) <= before:
            time.sleep(0.02)
        self.assertGreater(len(frames), before)
        worker.stop()
        self._wait_thread(worker)


if __name__ == "__main__":
    unittest.main()
