"""Hantek 1008C device plugin. The core asks this plugin for the input sources."""

from __future__ import annotations


class Plugin:
    def __init__(self, manifest):
        self.manifest = manifest or {}
        device = self.manifest.get("device") or {}
        sources = device.get("sources") or ["Hantek 1008C (USB)", "Hantek 1008C (Sim)"]
        self._sources = tuple(str(item) for item in sources)

    def sources(self):
        return self._sources

    def process(self, capture, options=None):
        return {
            "verdict": "unknown",
            "measurements": [],
            "annotations": [],
            "messages": ["Hantek 1008C is an input source. Choose it under Tools → Input Source → Plugins."],
        }
