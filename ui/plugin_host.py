"""Minimal local plugin host.

The core owns hardware, capture, and drawing. Plugins read a capture and
return results. They are loaded only from the local plugins/ folder.
"""

from __future__ import annotations

import importlib.util
import json
import os
import traceback
from dataclasses import dataclass, field

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None

CORE_API = "0.1"
REQUIRED_PLUGIN = ("id", "name", "version", "author", "license", "type", "entry", "core_api")
REQUIRED_PERMS = ("hardware_control", "save_files", "network")
PLUGIN_TYPES = (
    "decoder",
    "measurement",
    "guided_test",
    "lead_profile",
    "panel",
    "export",
    "device",
)


def repo_plugins_dir():
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugins")


def enabled_key(plugin_id):
    return f"plugin_enabled/{plugin_id}"


@dataclass
class PluginManifest:
    id: str
    name: str
    version: str
    author: str
    license: str
    type: str
    description: str
    entry: str
    core_api: str
    folder: str
    channels_min: int = 1
    hardware_control: bool = False
    save_files: bool = False
    network: bool = False
    toolbar_label: str = ""
    device_sources: tuple = ()
    raw: dict = field(default_factory=dict)


@dataclass
class PluginRecord:
    manifest: PluginManifest
    enabled: bool = False
    error: str = ""
    instance: object = None


def _as_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes")


def parse_manifest(path):
    if tomllib is None:
        raise RuntimeError("Python 3.11+ is required to read plugin.toml")
    with open(path, "rb") as handle:
        data = tomllib.load(handle)
    plugin = data.get("plugin") or {}
    requires = data.get("requires") or {}
    permissions = data.get("permissions") or {}
    ui = data.get("ui") or {}
    missing = [key for key in REQUIRED_PLUGIN if not str(plugin.get(key) or "").strip()]
    missing += [f"permissions.{key}" for key in REQUIRED_PERMS if key not in permissions]
    if "channels_min" not in requires:
        missing.append("requires.channels_min")
    if missing:
        raise ValueError("manifest missing: " + ", ".join(missing))
    folder = os.path.dirname(path)
    plugin_id = str(plugin["id"]).strip()
    if plugin_id != os.path.basename(folder):
        raise ValueError("plugin id must match the folder name")
    if str(plugin["type"]) not in PLUGIN_TYPES:
        raise ValueError(f"unknown plugin type {plugin['type']}")
    if _as_bool(permissions.get("network")):
        raise ValueError("network permission is not allowed")
    wants_hardware = _as_bool(permissions.get("hardware_control"))
    plugin_type = str(plugin["type"])
    if wants_hardware and plugin_type != "device":
        raise ValueError("hardware_control is only allowed for a device plugin")
    api = str(plugin["core_api"])
    if "0.1" not in api:
        raise ValueError(f"core_api {api} does not include {CORE_API}")
    device = data.get("device") or {}
    sources = device.get("sources") or []
    if isinstance(sources, str):
        sources = [sources]
    device_sources = tuple(str(item).strip() for item in sources if str(item).strip())
    if plugin_type == "device" and not device_sources:
        raise ValueError("device plugin needs device.sources")
    return PluginManifest(
        id=plugin_id,
        name=str(plugin["name"]),
        version=str(plugin["version"]),
        author=str(plugin["author"]),
        license=str(plugin["license"]),
        type=str(plugin["type"]),
        description=str(plugin.get("description") or ""),
        entry=str(plugin["entry"]),
        core_api=api,
        folder=folder,
        channels_min=int(requires.get("channels_min") or 1),
        hardware_control=wants_hardware,
        save_files=_as_bool(permissions.get("save_files")),
        network=False,
        toolbar_label=str(ui.get("toolbar") or plugin["name"]),
        device_sources=device_sources,
        raw=data,
    )


def discover_plugins(root=None):
    root = root or repo_plugins_dir()
    found = []
    if not os.path.isdir(root):
        return found
    for name in sorted(os.listdir(root)):
        folder = os.path.join(root, name)
        manifest_path = os.path.join(folder, "plugin.toml")
        if not os.path.isfile(manifest_path):
            continue
        try:
            found.append(PluginRecord(manifest=parse_manifest(manifest_path)))
        except Exception as exc:
            dummy = PluginManifest(
                id=name,
                name=name,
                version="0",
                author="",
                license="",
                type="panel",
                description=str(exc),
                entry="",
                core_api="",
                folder=folder,
            )
            found.append(PluginRecord(manifest=dummy, error=str(exc)))
    return found


def load_plugin(record):
    if record.error:
        return record
    manifest = record.manifest
    module_name, _, class_name = manifest.entry.partition(":")
    if not module_name or not class_name:
        record.error = "entry must look like plugin.py:Plugin"
        return record
    path = os.path.join(manifest.folder, module_name)
    try:
        spec = importlib.util.spec_from_file_location(f"plugin_{manifest.id}", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        cls = getattr(module, class_name)
        record.instance = cls(manifest.raw)
        record.error = ""
    except Exception as exc:
        record.instance = None
        record.error = f"{exc}"
    return record


def capture_from_traces(traces, sample_rate, probes=None, source="scope"):
    probes = probes or {}
    channels = []
    for index, name in enumerate(sorted((traces or {}).keys())):
        samples = traces[name]
        channels.append({
            "index": index,
            "name": name,
            "samples": samples,
            "unit": "V",
            "kind": "voltage",
            "probe_ratio": float(probes.get(name, 1.0) or 1.0),
        })
    rate = float(sample_rate or 0.0)
    return {
        "sample_rate_hz": rate,
        "sample_interval_s": (1.0 / rate) if rate > 0 else 0.0,
        "trigger_index": None,
        "channels": channels,
        "source": source,
    }


class PluginHost:
    """Finds local plugins, remembers enable flags, and runs them safely."""

    def __init__(self, settings=None, root=None):
        self.settings = settings
        self.root = root or repo_plugins_dir()
        self.records = []
        self.reload()

    def reload(self):
        self.records = discover_plugins(self.root)
        for record in self.records:
            record.enabled = self._is_enabled(record.manifest.id)
            if record.enabled and not record.error:
                load_plugin(record)
        return self.records

    def _is_enabled(self, plugin_id):
        record = None
        for item in self.records:
            if item.manifest.id == plugin_id:
                record = item
                break
        # A device plugin stays available unless the user turns it off.
        # Existing Hantek users should still find the scope without a setup step.
        default = bool(record and record.manifest.type == "device")
        if self.settings is None:
            return default
        if not self.settings.contains(enabled_key(plugin_id)):
            return default
        value = self.settings.value(enabled_key(plugin_id), default)
        return value in (True, "true", "1", 1)

    def set_enabled(self, plugin_id, enabled):
        if self.settings is not None:
            self.settings.setValue(enabled_key(plugin_id), bool(enabled))
            self.settings.sync()
        for record in self.records:
            if record.manifest.id == plugin_id:
                record.enabled = bool(enabled)
                if record.enabled and record.instance is None and not record.error:
                    load_plugin(record)
                return record
        return None

    def enabled_records(self):
        return [record for record in self.records if record.enabled and not record.error]

    def get(self, plugin_id):
        for record in self.records:
            if record.manifest.id == plugin_id:
                return record
        return None

    def process(self, plugin_id, capture, options=None):
        record = self.get(plugin_id)
        if record is None:
            return {"verdict": "unknown", "messages": ["Plugin is not installed."], "error": "missing"}
        if record.error:
            return {"verdict": "unknown", "messages": [record.error], "error": record.error}
        if not record.enabled:
            return {"verdict": "unknown", "messages": ["Plugin is turned off."], "error": "disabled"}
        if record.instance is None:
            load_plugin(record)
        if record.instance is None:
            return {"verdict": "unknown", "messages": [record.error or "Plugin failed to load."], "error": record.error}
        try:
            result = record.instance.process(capture, options or {})
            if not isinstance(result, dict):
                raise TypeError("plugin must return a result dictionary")
            result.setdefault("measurements", [])
            result.setdefault("annotations", [])
            result.setdefault("messages", [])
            result.setdefault("verdict", "unknown")
            return result
        except Exception as exc:
            record.error = f"disabled (error): {exc}"
            record.enabled = False
            if self.settings is not None:
                self.settings.setValue(enabled_key(plugin_id), False)
            return {
                "verdict": "unknown",
                "messages": [record.error],
                "error": record.error,
                "traceback": traceback.format_exc(),
            }


def result_json(result):
    """JSON-safe copy of a plugin result for tests."""
    return json.loads(json.dumps(result, default=str))
