"""Modular scope-backend contract.

Hardware drivers talk to a device and deliver normalized frames. The Qt
application owns the UI, measurements, protocol decoders, and multi-monitor
rendering. Future backends (for example HS402) should follow the same split:

* Driver side: USB or serial I/O, keep-alive, configuration, decode to volts.
* App side: channel enable, layouts, rulers, math, and drawing.

A normalized frame is ``({ "CH1": ndarray volts at the BNC, ... }, sample_rate_hz)``.
The UI applies probe factors on top of those BNC samples.
"""

from __future__ import annotations

CHANNEL_NAMES_4 = ("CH1", "CH2", "CH3", "CH4")
CHANNEL_NAMES_8 = ("CH1", "CH2", "CH3", "CH4", "CH5", "CH6", "CH7", "CH8")

SOURCE_MICSIG = "Live USB VTO2004"
SOURCE_HANTEK = "Hantek 1008C (USB)"
SOURCE_HANTEK_SIM = "Hantek 1008C (Sim)"
SOURCE_STM32 = "Custom STM32 USB CDC"
SOURCE_SIM = "Simulator"

HANTEK_SOURCES = (SOURCE_HANTEK, SOURCE_HANTEK_SIM)


def is_hantek_source(name):
    text = str(name or "")
    return text.startswith("Hantek 1008C")


def channel_count_for_source(name):
    return 8 if is_hantek_source(name) else 4


def channel_names(count):
    count = 8 if int(count) >= 8 else 4
    return CHANNEL_NAMES_8[:count]
