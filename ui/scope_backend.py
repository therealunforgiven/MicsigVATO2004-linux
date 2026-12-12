import os, subprocess, tempfile, threading, time, zipfile, numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

# sigrok-cli applies an unscoped --config list to the -g channel group.
# Device keys (timebase, device_mode, triggersource, triggerslope,
# triggerlevel) are not valid on CH1–CH4, so they must stay on their own
# --config list. Per-channel keys use channel_group=CHx:vdiv=…:coupling=…
# which current sigrok-cli scopes independently of -g.


def _parse_rate(text):
    value = str(text).strip()
    for suffix, scale in (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3), ("Hz", 1.0)):
        if value.endswith(suffix):
            number = value[: -len(suffix)].strip()
            return float(number or "0") * scale
    return float(value)


class ScopeWorker(QThread):
    frame_ready = pyqtSignal(dict, float)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self, driver="micsig-vto2004"):
        super().__init__()
        self.driver = driver
        self.running = False
        self._proc = None
        self._lock = threading.Lock()
        self.settings = {
            "vdiv": ["1V", "5V", "5V", "5V"], "coupling": ["DC", "DC", "DC", "DC"],
            "enabled": [True, False, False, False], "triggersource": "CH1",
            "triggerslope": "r", "triggerlevel": 1.0, "device_mode": "Auto",
        }
        self._env = os.environ.copy()
        repo_prefix = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "prefix"))
        fallback_prefix = os.path.expanduser("~/micsig2004-driver-gemini/prefix")
        prefix = repo_prefix if os.path.isdir(repo_prefix) else fallback_prefix
        bin_dir = os.path.join(prefix, "bin")
        lib_dir = os.path.join(prefix, "lib")
        self._env["PATH"] = bin_dir + os.pathsep + self._env.get("PATH", "")
        if os.name != "nt":
            ld = self._env.get("LD_LIBRARY_PATH", "")
            self._env["LD_LIBRARY_PATH"] = lib_dir + (f":{ld}" if ld else "")
        cli_name = "sigrok-cli.exe" if os.name == "nt" else "sigrok-cli"
        bundled_cli = os.path.join(bin_dir, cli_name)
        self._cli_bin = bundled_cli if os.path.isfile(bundled_cli) else cli_name

    def update_settings(self, s):
        self.settings.update(s)

    def _enabled_channels(self):
        enabled = self.settings.get("enabled", [True, False, False, False])
        return [f"CH{idx + 1}" for idx in range(4) if idx < len(enabled) and enabled[idx]]

    def _build_cmd(self, out_sr):
        mode = self.settings.get("device_mode", "Auto")
        vdivs = self.settings.get("vdiv", ["1V", "5V", "5V", "5V"])
        coups = self.settings.get("coupling", ["DC", "DC", "DC", "DC"])
        channels = self._enabled_channels()
        cmd = [self._cli_bin, "-d", self.driver]
        if channels:
            cmd += ["-C", ",".join(channels)]

        device_opts = []
        tb = self.settings.get("timebase")
        if tb:
            device_opts.append(f"timebase={tb}")
        if mode in ("Normal", "Single"):
            level = float(self.settings.get("triggerlevel", 0.0))
            device_opts += [
                f"triggersource={self.settings.get('triggersource', 'CH1')}",
                f"triggerslope={self.settings.get('triggerslope', 'r')}",
                f"triggerlevel={level:.3f}",
                f"device_mode={mode}",
            ]
        if device_opts:
            cmd += ["--config", ":".join(device_opts)]

        enabled = self.settings.get("enabled", [True, False, False, False])
        for idx in range(4):
            if idx >= len(enabled) or not enabled[idx]:
                continue
            vdiv = vdivs[idx] if idx < len(vdivs) else "1V"
            coup = coups[idx] if idx < len(coups) else "DC"
            cmd += ["--config", f"channel_group=CH{idx + 1}:vdiv={vdiv}:coupling={coup}"]

        n_fr = "1" if mode == "Single" else "8"
        return cmd + ["--frames", n_fr, "-o", out_sr]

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

    def _drain(self, pipe, chunks):
        try:
            chunks.append(pipe.read() if pipe is not None else "")
        except Exception:
            chunks.append("")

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

    def _backoff(self, ms):
        left = int(ms)
        while left > 0 and self.running:
            step = 50 if left > 50 else left
            self.msleep(step)
            left -= step

    def _capture(self, out_sr):
        """Run one sigrok-cli capture.

        Returns ``(rc, stdout, stderr, timed_out)``, or ``None`` when ``stop()``
        wins before the child is adopted. Pipe readers keep the child from
        blocking on a full stdout/stderr buffer so ``terminate()`` can reap it.
        """
        proc = subprocess.Popen(
            self._build_cmd(out_sr),
            env=self._env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        with self._lock:
            if not self.running:
                abandon = True
            else:
                self._proc = proc
                abandon = False
        out_chunks, err_chunks = [], []
        readers = [
            threading.Thread(target=self._drain, args=(proc.stdout, out_chunks), daemon=True),
            threading.Thread(target=self._drain, args=(proc.stderr, err_chunks), daemon=True),
        ]
        for reader in readers:
            reader.start()
        timed_out = False
        try:
            if abandon:
                self._finish_proc(proc)
                return None
            deadline = time.monotonic() + 15.0
            while proc.poll() is None and self.running:
                if time.monotonic() >= deadline:
                    timed_out = True
                    break
                self.msleep(50)
            if proc.poll() is None:
                self._finish_proc(proc)
            for reader in readers:
                reader.join(timeout=2)
            return proc.returncode, "".join(out_chunks), "".join(err_chunks), timed_out
        finally:
            for reader in readers:
                reader.join(timeout=2)
            for pipe in (proc.stdout, proc.stderr, proc.stdin):
                if pipe is not None:
                    try:
                        pipe.close()
                    except Exception:
                        pass
            with self._lock:
                if self._proc is proc:
                    self._proc = None

    def run(self):
        if not self.running:
            self.status_changed.emit("Stopped")
            return
        self.status_changed.emit("Running (Live USB)")
        with tempfile.TemporaryDirectory() as tmp:
            out_sr = os.path.join(tmp, "live.sr")
            while self.running:
                if os.path.exists(out_sr):
                    os.remove(out_sr)
                try:
                    captured = self._capture(out_sr)
                    if not self.running or captured is None:
                        break
                    rc, stdout, stderr, timed_out = captured
                    if timed_out:
                        self.status_changed.emit("Armed (Waiting for trigger...)")
                        continue
                    if rc == 0 and os.path.exists(out_sr):
                        frames, rate = self._parse_sr(out_sr)
                        for idx_f, traces in enumerate(frames):
                            if not self.running:
                                break
                            self.frame_ready.emit(traces, rate)
                            if idx_f + 1 < len(frames):
                                self.msleep(55)
                            if self.settings.get("device_mode") == "Single":
                                self.running = False
                                self.status_changed.emit("Triggered (Single)")
                                break
                    else:
                        err = (stderr or stdout or "").strip()
                        self.status_changed.emit(
                            "Armed (Waiting...)" if "Waiting" in err else (err.splitlines()[-1][:65] if err else "Busy")
                        )
                        self._backoff(400)
                except subprocess.TimeoutExpired:
                    self.status_changed.emit("Armed (Waiting for trigger...)")
                except Exception as exc:
                    self.error_occurred.emit(str(exc))
                    break
        self.status_changed.emit("Stopped")

    def stop(self):
        """End the capture loop and terminate the active sigrok-cli, if any.

        The GUI thread calls this. It must not wait out a USB session: the
        worker polls the child and reaps it.
        """
        self.running = False
        with self._lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
