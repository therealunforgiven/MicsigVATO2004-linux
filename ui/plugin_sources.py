"""Local plugin order and input-source names. No network and no telemetry."""

from __future__ import annotations

from driver_api import (
    SOURCE_HANTEK,
    SOURCE_HANTEK_SIM,
    SOURCE_MICSIG,
    SOURCE_SIM,
    SOURCE_STM32,
)

CORE_SOURCES = (SOURCE_MICSIG, SOURCE_STM32, SOURCE_SIM)
PINNED_PLUGIN_IDS = ("arduino-bench-verifier", "hantek-1008c")
HANTEK_PLUGIN_ID = "hantek-1008c"

SOURCE_ALIASES = {
    "vto": SOURCE_MICSIG,
    "vto2004": SOURCE_MICSIG,
    "micsig": SOURCE_MICSIG,
    "live usb vto2004": SOURCE_MICSIG,
    "stm32": SOURCE_STM32,
    "custom stm32 usb cdc": SOURCE_STM32,
    "simulator": SOURCE_SIM,
    "sim": SOURCE_SIM,
    "hantek": SOURCE_HANTEK,
    "hantek-1008c": SOURCE_HANTEK,
    "hantek 1008c": SOURCE_HANTEK,
    "hantek 1008c (usb)": SOURCE_HANTEK,
    "hantek-sim": SOURCE_HANTEK_SIM,
    "hantek 1008c (sim)": SOURCE_HANTEK_SIM,
}


def usage_key(plugin_id):
    return f"plugin_uses/{plugin_id}"


def resolve_source_name(text):
    raw = str(text or "").strip()
    if not raw:
        return ""
    alias = SOURCE_ALIASES.get(raw.lower())
    if alias:
        return alias
    return raw


def plugin_use_count(settings, plugin_id):
    if settings is None:
        return 0
    try:
        return int(settings.value(usage_key(plugin_id), 0) or 0)
    except (TypeError, ValueError):
        return 0


def note_plugin_use(settings, plugin_id):
    if settings is None or not plugin_id:
        return 0
    count = plugin_use_count(settings, plugin_id) + 1
    settings.setValue(usage_key(plugin_id), count)
    settings.sync()
    return count


def ordered_plugins(records, settings=None):
    """Arduino and Hantek stay first. The rest follow local use count, then name."""
    usable = [record for record in records if not record.error]
    by_id = {record.manifest.id: record for record in usable}
    ordered = []
    for plugin_id in PINNED_PLUGIN_IDS:
        record = by_id.get(plugin_id)
        if record is not None:
            ordered.append(record)
    rest = [record for record in usable if record.manifest.id not in PINNED_PLUGIN_IDS]
    rest.sort(key=lambda record: (
        -plugin_use_count(settings, record.manifest.id),
        record.manifest.name.lower(),
    ))
    ordered.extend(rest)
    return ordered


def format_plugin_list(records, settings=None):
    lines = ["id\tname\ttype\tenabled"]
    for record in ordered_plugins(records, settings):
        state = "on" if record.enabled else "off"
        lines.append(
            f"{record.manifest.id}\t{record.manifest.name}\t{record.manifest.type}\t{state}"
        )
    for record in records:
        if record.error:
            lines.append(f"{record.manifest.id}\t{record.manifest.name}\terror\t{record.error}")
    return "\n".join(lines)
