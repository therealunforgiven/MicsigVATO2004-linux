"""Load and save display-layout JSON presets under ``presets/views/``."""

from __future__ import annotations

import json
import os
import re

from guided_tests import repo_root, user_config_dir
from view_layer import MODE_LINKED, VIEW_MODES, ViewLayout


def views_dir(root=None):
    return os.path.join(root or repo_root(), "presets", "views")


def user_views_dir():
    return os.path.join(user_config_dir(), "views")


def _slug(text):
    raw = re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")
    return raw or "layout"


def preset_path(name, directory=None):
    folder = directory or views_dir()
    return os.path.join(folder, f"{_slug(name)}.json")


def _read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"View preset {path} must be a JSON object")
    return data


def load_view_preset(path):
    """Load one layout file. Returns a ``ViewLayout``."""
    data = _read_json(path)
    layout = ViewLayout.from_dict(data)
    if not layout.name or layout.name == "Layout":
        layout.name = os.path.splitext(os.path.basename(path))[0]
    return layout


def save_view_preset(path, layout):
    """Write a layout JSON file. Creates the folder when needed."""
    folder = os.path.dirname(os.path.abspath(path))
    if folder:
        os.makedirs(folder, exist_ok=True)
    payload = layout.to_dict() if isinstance(layout, ViewLayout) else ViewLayout.from_dict(layout).to_dict()
    if payload.get("mode") not in VIEW_MODES:
        payload["mode"] = MODE_LINKED
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(tmp, path)
    return path


def list_view_presets(directories=None):
    """Return ``[(name, path, layout), ...]`` from the given folders."""
    folders = list(directories) if directories is not None else [views_dir(), user_views_dir()]
    found = []
    seen = set()
    for folder in folders:
        if not folder or not os.path.isdir(folder):
            continue
        for filename in sorted(os.listdir(folder)):
            if not filename.endswith(".json"):
                continue
            path = os.path.join(folder, filename)
            try:
                layout = load_view_preset(path)
            except (OSError, ValueError, json.JSONDecodeError, TypeError):
                continue
            key = os.path.abspath(path)
            if key in seen:
                continue
            seen.add(key)
            found.append((layout.name, path, layout))
    return found


def save_user_layout(layout, directory=None):
    """Save a user layout into ``presets/views/`` when that folder is writable.

    Falls back to the per-user config folder. Never talks to the network.
    """
    layout = layout if isinstance(layout, ViewLayout) else ViewLayout.from_dict(layout)
    preferred = directory or views_dir()
    try:
        os.makedirs(preferred, exist_ok=True)
        probe = os.path.join(preferred, ".write_test")
        with open(probe, "w", encoding="utf-8") as handle:
            handle.write("ok")
        os.remove(probe)
        target_dir = preferred
    except OSError:
        target_dir = user_views_dir()
        os.makedirs(target_dir, exist_ok=True)
    path = preset_path(layout.name, target_dir)
    save_view_preset(path, layout)
    return path
