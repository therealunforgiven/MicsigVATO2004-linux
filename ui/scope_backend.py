import os, subprocess, tempfile, zipfile, numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

class ScopeWorker(QThread):
    frame_ready = pyqtSignal(dict, float)
    status_changed = pyqtSignal(str)
    error_occurred = pyqtSignal(str)

    def __init__(self, driver="micsig-vto2004"):
        super().__init__()
        self.driver = driver
        self.running = False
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

    def _build_cmd(self, out_sr):
        mode = self.settings.get("device_mode", "Auto")
        vdivs = self.settings.get("vdiv", ["1V", "5V", "5V", "5V"])
        coups = self.settings.get("coupling", ["DC", "DC", "DC", "DC"])
        enabled = self.settings.get("enabled", [True, False, False, False])
        cmd = [self._cli_bin, "-d", self.driver]
        tb = self.settings.get("timebase")
        if tb:
            cmd += ["--config", f"timebase={tb}"]
        if mode in ("Normal", "Single"):
            cmd += [
                "--config", f"triggersource={self.settings['triggersource']}",
                "--config", f"triggerslope={self.settings['triggerslope']}",
                "--config", f"triggerlevel={self.settings['triggerlevel']:.3f}",
                "--config", f"device_mode={mode}",
            ]
        for idx in range(4):
            if enabled[idx]:
                cmd += ["-g", f"CH{idx + 1}", "--config", f"vdiv={vdivs[idx]}", "--config", f"coupling={coups[idx]}"]
        n_fr = "1" if mode == "Single" else "8"
        return cmd + ["--frames", n_fr, "-o", out_sr]

    def _parse_sr(self, path):
        traces, rate = {}, 50_000_000.0
        with zipfile.ZipFile(path, "r") as zf:
            meta = zf.read("metadata").decode("utf-8", errors="ignore")
            ch_map = {}
            for line in meta.splitlines():
                if line.startswith("samplerate="):
                    v = line.split("=", 1)[1].strip()
                    rate = float(v[:-3]) * 1e6 if v.endswith("MHz") else float(v[:-3]) * 1e3 if v.endswith("kHz") else float(v[:-2])
                elif line.startswith("analog") and "=" in line:
                    k, v = line.split("=", 1)
                    if k[6:].isdigit():
                        ch_map[int(k[6:])] = v.strip()
            frames = []
            for f_num in range(1, 16):
                tr = {}
                for idx, name in ch_map.items():
                    fn = f"analog-1-{idx}-{f_num}"
                    if fn in zf.namelist():
                        tr[name] = np.frombuffer(zf.read(fn), dtype="<f4")
                if tr:
                    frames.append(tr)
                else:
                    break
        return frames, rate

    def run(self):
        self.running = True
        self.status_changed.emit("Running (Live USB)")
        with tempfile.TemporaryDirectory() as tmp:
            out_sr = os.path.join(tmp, "live.sr")
            while self.running:
                if os.path.exists(out_sr):
                    os.remove(out_sr)
                try:
                    proc = subprocess.run(self._build_cmd(out_sr), env=self._env, capture_output=True, text=True, timeout=15)
                    if not self.running:
                        break
                    if proc.returncode == 0 and os.path.exists(out_sr):
                        frames, rate = self._parse_sr(out_sr)
                        for idx_f, traces in enumerate(frames):
                            if not self.running:
                                break
                            self.frame_ready.emit(traces, rate)
                            if idx_f + 1 < len(frames):
                                self.msleep(55)
                            if self.settings["device_mode"] == "Single":
                                self.running = False
                                self.status_changed.emit("Triggered (Single)")
                                break
                    else:
                        err = (proc.stderr or proc.stdout).strip()
                        self.status_changed.emit("Armed (Waiting...)" if "Waiting" in err else (err.splitlines()[-1][:65] if err else "Busy"))
                except subprocess.TimeoutExpired:
                    self.status_changed.emit("Armed (Waiting for trigger...)")
                except Exception as exc:
                    self.error_occurred.emit(str(exc))
                    break
        self.status_changed.emit("Stopped")

    def stop(self):
        self.running = False
