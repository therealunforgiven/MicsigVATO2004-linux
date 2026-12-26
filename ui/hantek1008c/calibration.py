"""Per-unit Hantek 1008C zero / gain calibration stored as local JSON."""

from __future__ import annotations

import json
import os

from hantek1008c.protocol import ADC_ZERO, RANGE_WIDE


def default_cal_path():
    if os.name == "nt":
        root = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "micsig-scope")
    else:
        root = os.path.join(os.path.expanduser("~"), ".config", "micsig-scope")
    return os.path.join(root, "hantek1008c-cal.json")


class HantekCalibration:
    def __init__(self, path=None, serial="default"):
        self.path = path or default_cal_path()
        self.serial = str(serial or "default")
        self._data = {"units": {}}
        self.load()

    def _unit(self):
        units = self._data.setdefault("units", {})
        return units.setdefault(self.serial, {"channels": {}})

    def load(self):
        if not self.path or not os.path.isfile(self.path):
            self._data = {"units": {}}
            return self._data
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
        except (OSError, json.JSONDecodeError):
            loaded = {"units": {}}
        if not isinstance(loaded, dict):
            loaded = {"units": {}}
        loaded.setdefault("units", {})
        self._data = loaded
        return self._data

    def save(self):
        folder = os.path.dirname(self.path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(self._data, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(tmp, self.path)
        return self.path

    def lookup(self, channel, range_id):
        unit = self._unit()
        channels = unit.setdefault("channels", {})
        entry = channels.get(str(int(channel)), {})
        slot = entry.get(str(int(range_id)), {})
        zero = float(slot.get("zero", ADC_ZERO))
        gain = float(slot.get("gain", 1.0))
        return zero, gain

    def set_channel(self, channel, range_id, zero, gain=1.0):
        unit = self._unit()
        channels = unit.setdefault("channels", {})
        entry = channels.setdefault(str(int(channel)), {})
        entry[str(int(range_id))] = {"zero": float(zero), "gain": float(gain)}

    def zero_from_counts(self, traces, ranges):
        """Store the mean grounded ADC count for each captured channel."""
        range_list = list(ranges) if ranges is not None else [RANGE_WIDE] * 8
        while len(range_list) < 8:
            range_list.append(RANGE_WIDE)
        stored = {}
        for name, values in (traces or {}).items():
            if not str(name).startswith("CH"):
                continue
            index = int(str(name)[2:]) - 1
            series = list(values)
            if not series:
                continue
            zero = float(sum(float(v) for v in series) / len(series))
            self.set_channel(index, range_list[index], zero, gain=1.0)
            stored[name] = zero
        self.save()
        return stored
