import os
import subprocess
import sys
import threading
import time
import zipfile

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

_TOOLS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "tools"))
if _TOOLS not in sys.path:
    sys.path.insert(0, _TOOLS)

from vto_ep4 import parse_driver_line  # noqa: E402
from vto_stream import VtoFrameParser

# sigrok-cli applies an unscoped --config list to the -g channel group.
# Device keys (timebase, device_mode, triggersource, triggerslope,
# triggerlevel) are not valid on CH1–CH4, so they must stay on their own
# --config list. Per-channel keys use channel_group=CHx:vdiv=…:coupling=…
# which the streamer scopes independently of -g.
#
# Auto and Normal keep one vto_stream.py process (one USB open) and emit
# each VTOF frame as it arrives. A hardware change restarts that process
# only after the new command has been stable for RESTART_DEBOUNCE_S.

RESTART_DEBOUNCE_S = 0.20

_CAL_LOG_MARKERS = (
    "Cal R164 ",
    "Cal merged ",
    "Calibration in use:",
    "Factory calibration",
    "User calibration",
)
_CAL_LOG_LIMIT = 256 * 1024
_LAST_CAL_SIGNATURE = None


def range_log_path():
    """Sibling of the calibration log, with raw counts after each V/div change."""
    return os.path.join(os.path.dirname(calibration_log_path()), "range.log")


def calibration_log_path():
    """File the UI writes driver calibration lines to after a hardware run."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "micsig-scope", "calibration.log")
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state, "micsig-scope", "calibration.log")


def save_calibration_lines(text, path=None):
    """Append calibration stderr lines. Returns the path written, or None."""
    if not text:
        return None
    kept = [
        line.rstrip()
        for line in str(text).splitlines()
        if any(marker in line for marker in _CAL_LOG_MARKERS)
    ]
    if not kept:
        return None
    global _LAST_CAL_SIGNATURE
    signature = tuple(kept)
    if signature == _LAST_CAL_SIGNATURE:
        return None
    _LAST_CAL_SIGNATURE = signature
    path = path or calibration_log_path()
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    block = "".join("%s %s\n" % (stamp, line) for line in kept)
    try:
        previous = ""
        if os.path.isfile(path) and os.path.getsize(path) > _CAL_LOG_LIMIT:
            with open(path, encoding="utf-8", errors="replace") as fh:
                previous = fh.read()[-(_CAL_LOG_LIMIT // 2):]
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(previous)
                if previous and not previous.endswith("\n"):
                    fh.write("\n")
                fh.write(block)
        else:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(block)
    except OSError:
        return None
    return path


def save_range_lines(text, path=None):
    """Append raw-count lines that name the scale range and the requested range."""
    if not text:
        return None
    kept = [
        line.rstrip()
        for line in str(text).splitlines()
        if ("raw counts" in line and "scale range" in line)
        or "do not match the" in line
        or "level step inside the frame" in line
    ]
    if not kept:
        return None
    path = path or range_log_path()
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    block = "".join("%s %s\n" % (stamp, line) for line in kept)
    try:
        previous = ""
        if os.path.isfile(path) and os.path.getsize(path) > _CAL_LOG_LIMIT:
            with open(path, encoding="utf-8", errors="replace") as fh:
                previous = fh.read()[-(_CAL_LOG_LIMIT // 2):]
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(previous)
                if previous and not previous.endswith("\n"):
                    fh.write("\n")
                fh.write(block)
        else:
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(block)
    except OSError:
        return None
    return path


NO_USB_SCOPE_STATUS = "No USB scope found. Connect the VTO2004 or switch to Simulator."
OPEN_USB_SCOPE_STATUS = "Could not open the USB scope. Reconnect it or switch to Simulator."


def live_usb_exit_status(err):
    """Turn a streamer exit into a status the panel can show.

    A missing scope used to surface as the raw ``No devices found.`` line.
    Keep the wording explicit so Live USB can stay selected while Simulator
    remains one click away.
    """
    text = str(err or "").strip()
    if "No devices found" in text:
        return NO_USB_SCOPE_STATUS
    if "Failed to open device" in text:
        return OPEN_USB_SCOPE_STATUS
    if "Waiting" in text:
        return "Armed (Waiting...)"
    if not text:
        return "Busy"
    return text.splitlines()[-1][:65]


def _parse_rate(text):
    value = str(text).strip()
    for suffix, scale in (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3), ("Hz", 1.0)):
        if value.endswith(suffix):
            number = value[: -len(suffix)].strip()
            return float(number or "0") * scale
    return float(value)


class _Capture:
    def __init__(self, proc):
        self.proc = proc
        self.parser = VtoFrameParser()
        self.stdout_buf = bytearray()
        self.stderr_chunks = []
        self.stderr_tail = ""
        self.lock = threading.Lock()
        self.readers = []


class ScopeWorker(QThread):
    frame_ready = pyqtSignal(dict, float)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)
    battery_changed = pyqtSignal(dict)

    def __init__(self, driver="micsig-vto2004"):
        super().__init__()
        self.driver = driver
        self.running = False
        self._quit = False
        self._paused = False
        self._active_sig = None
        self._proc = None
        self._stderr_hold = ""
        self._cal_hold = ""
        self.calibration_log = calibration_log_path()
        self.range_log = range_log_path()
        self._lock = threading.Lock()
        self._settings_lock = threading.Lock()
        self._meta_lock = threading.Lock()
        self._frame_meta = []
        self.settings_gen = 0
        self.applied_gen = 0
        self._awaiting_apply = False
        self._live_running_shown = False
        self._apply_deadline = 0.0
        self._live_apply_ok = None
        self._user_stop = False
        self.settings = {
            "vdiv": ["5V", "5V", "5V", "5V"], "coupling": ["DC", "DC", "DC", "DC"],
            "enabled": [True, False, False, False], "triggersource": "CH1",
            "triggerslope": "r", "triggerlevel": 1.0, "device_mode": "Off",
        }
        self._env = os.environ.copy()
        repo_prefix = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "prefix"))
        fallback_prefix = os.path.expanduser("~/MicsigVATO2004-linux/prefix")
        prefix = repo_prefix if os.path.isdir(repo_prefix) else fallback_prefix
        bin_dir = os.path.join(prefix, "bin")
        lib_dir = os.path.join(prefix, "lib")
        self._env["PATH"] = bin_dir + os.pathsep + self._env.get("PATH", "")
        if os.name != "nt":
            ld = self._env.get("LD_LIBRARY_PATH", "")
            self._env["LD_LIBRARY_PATH"] = lib_dir + (f":{ld}" if ld else "")
        else:
            self._env["PATH"] = lib_dir + os.pathsep + self._env["PATH"]
        cli_name = "sigrok-cli.exe" if os.name == "nt" else "sigrok-cli"
        bundled_cli = os.path.join(bin_dir, cli_name)
        self._sigrok_bin = bundled_cli if os.path.isfile(bundled_cli) else cli_name
        self._cli_bin = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vto_stream.py")
        firmware_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "firmware"))
        if os.name == "nt" and os.path.isdir(firmware_dir):
            self._env.setdefault("SIGROK_FIRMWARE_DIR", firmware_dir)

    def update_settings(self, s):
        with self._settings_lock:
            self.settings.update(s)
            if "capture_gen" in s:
                self.settings_gen = int(s["capture_gen"])

    def _sync_applied_gen(self):
        """Advance the frame tag once the running capture matches current settings."""
        if getattr(self, "_awaiting_apply", False):
            return
        self.applied_gen = int(self.settings_gen)

    def _capture_meta(self):
        settings = self._settings_view()
        return {
            "gen": int(self.applied_gen),
            "vdiv": list(settings.get("vdiv") or []),
            "timebase": settings.get("timebase"),
        }

    def pop_frame_meta(self):
        with self._meta_lock:
            if not self._frame_meta:
                return None
            return self._frame_meta.pop(0)

    def _live_config_specs(self, settings=None):
        """Config lists that can be applied without closing the USB session."""
        args = self._build_args(settings)
        specs = []
        i = 0
        while i < len(args):
            if args[i] == "--config" and i + 1 < len(args):
                specs.append(args[i + 1])
                i += 2
                continue
            i += 1
        mode = (settings or self._settings_view()).get("device_mode", "Off")
        if mode in ("Off", "Auto"):
            specs.append("device_mode=Auto")
        return specs

    def _restart_signature(self, settings=None):
        """Channel enable and Single vs continuous still need a new process."""
        settings = self._settings_view() if settings is None else settings
        mode = settings.get("device_mode", "Off")
        enabled = tuple(bool(v) for v in settings.get("enabled", []))
        return (enabled, mode == "Single")

    def _driver_supports_live_apply(self):
        """Old prefix libraries store a live config and never reprogram the scope."""
        if self._live_apply_ok is not None:
            return self._live_apply_ok
        roots = []
        ld = self._env.get("LD_LIBRARY_PATH", "")
        roots.extend(part for part in ld.split(os.pathsep) if part)
        found = False
        for root in roots:
            if not os.path.isdir(root):
                continue
            for dirpath, _dirs, files in os.walk(root):
                for name in files:
                    if "sigrok" not in name and "micsig" not in name:
                        continue
                    path = os.path.join(dirpath, name)
                    try:
                        with open(path, "rb") as fh:
                            blob = fh.read()
                    except OSError:
                        continue
                    if b"micsig-vto2004 live-apply" in blob:
                        found = True
                        break
                if found:
                    break
            if found:
                break
        self._live_apply_ok = found
        return found

    def _apply_live_settings(self, cap):
        if cap is None or not str(self._cli_bin).endswith("vto_stream.py"):
            return False
        if not self._driver_supports_live_apply():
            return False
        self._drop_buffered_frames(cap)
        for spec in self._live_config_specs():
            if not self._send_child(cap, "cfg " + spec):
                return False
        # The child only stores the request. Frames stay on the previous
        # generation until the driver reports that the hardware change landed.
        self._awaiting_apply = True
        self._apply_deadline = time.monotonic() + self._apply_timeout_s()
        return True

    def _apply_timeout_s(self):
        """Wait long enough for the next frame on a slow timebase.

        A 50 ms/div frame is about 0.5 s, and a live change also drops the
        settle frames. A fixed 2.5 s deadline restarted capture while the
        scope was still applying the change.
        """
        settings = self._settings_view()
        label = str(settings.get("timebase") or "")
        period = 0.05
        digits = "".join(ch for ch in label if ch.isdigit() or ch == ".")
        try:
            value = float(digits) if digits else 1.0
        except ValueError:
            value = 1.0
        if "ms" in label:
            period = value * 10.0 / 1000.0
        elif "us" in label or label.endswith("us") or "u" in label:
            period = value * 10.0 / 1_000_000.0
        # Frame period is about one screen. Allow several frames plus USB open.
        # Soak 4 timebase changes stored the live config, then timed out
        # before the driver could apply it on the next frame. A restarted
        # capture needs several seconds before that frame arrives.
        return max(8.0, period * 8.0 + 1.5) + 0.25

    def _note_live_apply(self, text):
        if not text:
            return None
        if "live config failed" in text:
            return "failed"
        if "Live settings applied." in text:
            return "applied"
        return None

    def _settings_view(self):
        with self._settings_lock:
            view = dict(self.settings)
            for key in ("vdiv", "coupling", "enabled"):
                if key in view and isinstance(view[key], (list, tuple)):
                    view[key] = list(view[key])
            return view

    def _enabled_channels(self, settings):
        enabled = settings.get("enabled", [True, False, False, False])
        return [f"CH{idx + 1}" for idx in range(4) if idx < len(enabled) and enabled[idx]]

    def _build_args(self, settings=None):
        settings = self._settings_view() if settings is None else settings
        mode = settings.get("device_mode", "Off")
        vdivs = settings.get("vdiv", ["5V", "5V", "5V", "5V"])
        coups = settings.get("coupling", ["DC", "DC", "DC", "DC"])
        enabled = settings.get("enabled", [True, False, False, False])
        channels = self._enabled_channels(settings)
        args = ["-d", self.driver]
        if channels:
            args += ["-C", ",".join(channels)]

        device_opts = []
        tb = settings.get("timebase")
        if tb:
            device_opts.append(f"timebase={tb}")
        if mode in ("Normal", "Single"):
            level = float(settings.get("triggerlevel", 0.0))
            # The driver now emits BNC volts (probe factor 1). The level
            # spin is in display units, so convert with the source probe.
            source = str(settings.get("triggersource", "CH1"))
            probes = settings.get("probe", [1.0, 1.0, 1.0, 1.0])
            try:
                src_idx = int(source.replace("CH", "")) - 1
            except ValueError:
                src_idx = 0
            factor = 1.0
            if isinstance(probes, (list, tuple)) and 0 <= src_idx < len(probes):
                factor = float(probes[src_idx]) or 1.0
            device_opts += [
                f"triggersource={source}",
                f"triggerslope={settings.get('triggerslope', 'r')}",
                f"triggerlevel={level / factor:.3f}",
                f"device_mode={mode}",
            ]
        if device_opts:
            args += ["--config", ":".join(device_opts)]

        for idx in range(4):
            if idx >= len(enabled) or not enabled[idx]:
                continue
            vdiv = vdivs[idx] if idx < len(vdivs) else "5V"
            coup = coups[idx] if idx < len(coups) else "DC"
            args += ["--config", f"channel_group=CH{idx + 1}:vdiv={vdiv}:coupling={coup}"]

        if mode == "Single":
            args += ["--frames", "1"]
        else:
            args += ["--continuous"]
        return args

    def _spawn_argv(self, args):
        program = self._cli_bin
        if str(program).lower().endswith(".py"):
            return [sys.executable, "-u", program, *args]
        return [program, *args]

    def _build_cmd(self):
        return self._spawn_argv(self._build_args())

    def _command_signature(self):
        return tuple(self._build_args())

    def _parse_sr(self, path):
        traces, rate = {}, 50_000_000.0
        with zipfile.ZipFile(path, "r") as zf:
            meta = zf.read("metadata").decode("utf-8", errors="ignore")
            ch_map = {}
            for line in meta.splitlines():
                line = line.strip()
                if line.startswith("samplerate="):
                    rate = _parse_rate(line.split("=", 1)[1])
                elif line.startswith("analog") and "=" in line:
                    k, v = line.split("=", 1)
                    k = k.strip()
                    if len(k) > 6 and k[6:].isdigit():
                        ch_map[int(k[6:])] = v.strip()
            frames = []
            names = set(zf.namelist())
            for f_num in range(1, 16):
                tr = {}
                for idx, name in ch_map.items():
                    fn = f"analog-1-{idx}-{f_num}"
                    if fn in names:
                        tr[name] = np.array(np.frombuffer(zf.read(fn), dtype="<f4"), copy=True)
                if tr:
                    frames.append(tr)
                else:
                    break
        return frames, rate

    def _read_stdout(self, cap):
        # read() waits until its byte count is full. A frame must be parsed
        # as soon as the child flushes it, so take whatever one raw read returns.
        try:
            while True:
                stream = cap.proc.stdout
                chunk = stream.read1(256 * 1024) if stream is not None else b""
                if not chunk:
                    break
                with cap.lock:
                    cap.stdout_buf.extend(chunk)
        except Exception:
            pass

    def _read_stderr(self, cap):
        try:
            while True:
                stream = cap.proc.stderr
                chunk = stream.read1(4096) if stream is not None else b""
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="replace")
                with cap.lock:
                    cap.stderr_chunks.append(text)
                    cap.stderr_tail = (cap.stderr_tail + text)[-4000:]
        except Exception:
            pass

    def _pull_stderr(self, cap):
        with cap.lock:
            text = "".join(cap.stderr_chunks)
            cap.stderr_chunks.clear()
            tail = cap.stderr_tail
        return text, tail

    def _take_stdout(self, cap):
        with cap.lock:
            if not cap.stdout_buf:
                return b""
            data = bytes(cap.stdout_buf)
            cap.stdout_buf.clear()
        return data

    def _close_pipes(self, proc):
        for pipe in (proc.stdout, proc.stderr, proc.stdin):
            if pipe is not None:
                try:
                    pipe.close()
                except Exception:
                    pass

    def _finish_proc(self, proc):
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
        except OSError:
            return
        try:
            proc.wait(timeout=0.4)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            proc.kill()
        except OSError:
            return
        try:
            proc.wait(timeout=0.4)
        except subprocess.TimeoutExpired:
            pass

    def _close_capture(self, cap):
        if cap is None:
            return
        # Ask the streamer to leave sr_session_run before SIGTERM. Trigger Off
        # after Normal/Single restarts this child; a blocking USB wait must not
        # pin the worker, and the GUI thread never joins this close.
        self._send_child(cap, "quit")
        self._finish_proc(cap.proc)
        # Close pipes before join so a reader blocked in read() can exit.
        self._close_pipes(cap.proc)
        for reader in cap.readers:
            reader.join(timeout=0.4)
        with self._lock:
            if self._proc is cap.proc:
                self._proc = None

    def _backoff(self, ms):
        left = int(ms)
        while left > 0 and self.running:
            step = 50 if left > 50 else left
            self.msleep(step)
            left -= step

    def _open_capture(self, args):
        popen_kwargs = {
            "env": self._env,
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.Popen(
            self._spawn_argv(list(args)),
            **popen_kwargs,
        )
        with self._lock:
            if not self.running:
                abandon = True
            else:
                self._proc = proc
                abandon = False
        if abandon:
            self._finish_proc(proc)
            self._close_pipes(proc)
            return None
        cap = _Capture(proc)
        cap.single = "--frames" in args
        cap.readers = [
            threading.Thread(target=self._read_stdout, args=(cap,), daemon=True),
            threading.Thread(target=self._read_stderr, args=(cap,), daemon=True),
        ]
        for reader in cap.readers:
            reader.start()
        return cap

    def _send_child(self, cap, command):
        if cap is None or cap.proc is None or cap.proc.stdin is None:
            return False
        if cap.proc.poll() is not None:
            return False
        try:
            cap.proc.stdin.write((command + "\n").encode("ascii"))
            cap.proc.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def _drop_buffered_frames(self, cap):
        if cap is None:
            return
        with cap.lock:
            cap.stdout_buf.clear()
        cap.parser = VtoFrameParser()

    def _emit_frames(self, cap):
        """Push complete frames. Return 'single', 'data', or None."""
        data = self._take_stdout(cap)
        if not data:
            return None
        if not self.running or self._paused:
            return None
        emitted = None
        for traces, rate in cap.parser.feed(data):
            if not traces:
                continue
            if not self.running or self._paused:
                return emitted
            with self._meta_lock:
                meta = self._capture_meta()
                meta["rate"] = float(rate)
                self._frame_meta.append(meta)
            self.frame_ready.emit(traces, float(rate))
            emitted = "data"
            if cap.single:
                return "single"
        return emitted

    def _note_waiting(self, text, waiting):
        if text and "Waiting" in text and not waiting:
            self.status_changed.emit("Armed (Waiting for trigger...)")
            return True
        return waiting

    def _note_calibration(self, text):
        if not text:
            return
        self._cal_hold += text
        lines = self._cal_hold.split("\n")
        self._cal_hold = lines[-1]
        chunk = "\n".join(lines[:-1])
        saved = save_calibration_lines(chunk, self.calibration_log)
        if saved:
            self.calibration_log = saved
        save_range_lines(chunk, getattr(self, "range_log", None))

    def _note_battery(self, text):
        if not text:
            return
        self._stderr_hold += text
        lines = self._stderr_hold.split("\n")
        self._stderr_hold = lines[-1]
        latest = None
        for line in lines[:-1]:
            parsed = parse_driver_line(line)
            if parsed:
                latest = parsed
        if latest:
            self.battery_changed.emit(latest)

    def _report_exit(self, cap):
        fresh, tail = self._pull_stderr(cap)
        if fresh:
            self._note_calibration(fresh)
        if self._cal_hold:
            self._note_calibration("\n")
        lines = [
            line for line in tail.splitlines()
            if line.strip() and "VTO battery " not in line and "VTO charge byte=" not in line
        ]
        err = "\n".join(lines).strip()
        rc = cap.proc.returncode
        if rc == 0 and not err:
            return
        self.status_changed.emit(live_usb_exit_status(err))

    def run(self):
        self._user_stop = False
        self._quit = False
        single_triggered = False
        cap = None
        active = None
        pending_sig = None
        pending_since = None
        waiting = False
        try:
            while not self._quit:
                if not self.running:
                    if cap is not None and not self._paused:
                        if self._send_child(cap, "pause"):
                            self._drop_buffered_frames(cap)
                            self._paused = True
                            self.status_changed.emit("Stopped")
                        else:
                            self._close_capture(cap)
                            cap = None
                            self._paused = False
                            self.status_changed.emit("Stopped")
                    self.msleep(15)
                    continue
                if self._paused:
                    signature = self._command_signature()
                    if cap is None or cap.proc.poll() is not None or signature != active:
                        if cap is not None:
                            self._close_capture(cap)
                            cap = None
                        self._paused = False
                    elif self._send_child(cap, "resume"):
                        self._paused = False
                        self._drop_buffered_frames(cap)
                        self.status_changed.emit("Running (Live USB)")
                    else:
                        self._close_capture(cap)
                        cap = None
                        self._paused = False
                    continue
                if cap is None:
                    # Do not claim the scope is running before it opens.
                    # A missing device reports "No USB scope found", and
                    # that line has to stay until a frame actually arrives.
                    active = self._command_signature()
                    self._active_sig = active
                    self._active_restart = self._restart_signature()
                    self._awaiting_apply = False
                    self.applied_gen = int(self.settings_gen)
                    self._live_running_shown = False
                    try:
                        cap = self._open_capture(active)
                    except Exception as exc:
                        self.error_occurred.emit(str(exc))
                        break
                    if cap is None:
                        break
                    pending_sig = None
                    pending_since = None
                    waiting = False
                    continue

                kind = self._emit_frames(cap)
                if kind == "single":
                    single_triggered = True
                    self.running = False
                    break
                if kind == "data":
                    waiting = False
                    # The first real frame is what makes the capture live.
                    # Do not announce Running before a frame arrives, and
                    # do not leave an older status on screen after it does.
                    if not self._live_running_shown:
                        self._live_running_shown = True
                        self.status_changed.emit("Running (Live USB)")
                fresh, _tail = self._pull_stderr(cap)
                if fresh:
                    self._note_battery(fresh)
                    self._note_calibration(fresh)
                    if "Waiting" in fresh:
                        waiting = self._note_waiting(fresh, waiting)
                    note = self._note_live_apply(fresh)
                    if note == "failed":
                        self._awaiting_apply = False
                        self._close_capture(cap)
                        cap = None
                        continue
                    if note == "applied":
                        self._awaiting_apply = False
                        self.applied_gen = int(self.settings_gen)
                if self._awaiting_apply and time.monotonic() >= self._apply_deadline:
                    # One more stderr read: the confirmation can arrive in
                    # the same slice that crosses the deadline.
                    late, _tail = self._pull_stderr(cap)
                    if late and self._note_live_apply(late) == "applied":
                        self._awaiting_apply = False
                        self.applied_gen = int(self.settings_gen)
                        continue
                    # The loaded driver never applied the live change.
                    self._awaiting_apply = False
                    self._close_capture(cap)
                    cap = None
                    continue

                signature = self._command_signature()
                if signature != active:
                    if pending_sig != signature:
                        pending_sig = signature
                        pending_since = time.monotonic()
                    elif time.monotonic() - pending_since >= RESTART_DEBOUNCE_S:
                        # V/div, timebase, and trigger stay on the open USB
                        # session. Closing it for every click left the old
                        # frame on screen for 10 s while the next open lost
                        # the race with the following click.
                        same_channels = (
                            self._restart_signature() == getattr(self, "_active_restart", None)
                        )
                        # Entering or leaving Single still restarts: the child
                        # is opened with --frames 1 or --continuous. A V/div
                        # change while Single is already armed can stay on
                        # the open session.
                        if same_channels and self._apply_live_settings(cap):
                            active = signature
                            self._active_sig = active
                            pending_sig = None
                            pending_since = None
                            continue
                        self._close_capture(cap)
                        cap = None
                        continue
                else:
                    pending_sig = None
                    pending_since = None
                    self._sync_applied_gen()

                if cap.proc.poll() is not None:
                    for reader in cap.readers:
                        reader.join(timeout=2)
                    if self._emit_frames(cap) == "single":
                        single_triggered = True
                        self.running = False
                        self._close_capture(cap)
                        cap = None
                        continue
                    if not self.running:
                        continue
                    self._report_exit(cap)
                    self._close_capture(cap)
                    cap = None
                    self._backoff(400)
                    continue
                self.msleep(20)
        except Exception as exc:
            self.error_occurred.emit(str(exc))
        finally:
            if cap is not None:
                self._send_child(cap, "quit")
                self._close_capture(cap)
            self.battery_changed.emit(
                {"level": -1, "charge": -1, "charging": False, "present": False}
            )
            if single_triggered and not self._user_stop:
                self.status_changed.emit("Triggered (Single)")
            else:
                self.status_changed.emit("Stopped")

    def pause(self):
        """Stop streaming but keep the worker and USB child alive for a fast Run."""
        self._user_stop = True
        self.running = False

    def resume(self):
        self._user_stop = False
        self.running = True

    def shutdown(self):
        self.stop()

    def stop(self):
        """End the capture loop and terminate the active stream, if any.

        The GUI thread calls this. It must not wait out a USB session: the
        worker polls the child and reaps it.
        """
        self._user_stop = True
        self._quit = True
        self.running = False
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.write(b"quit\n")
                    proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                pass
            try:
                proc.terminate()
            except OSError:
                pass
