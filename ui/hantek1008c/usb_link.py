"""USB transport for the Hantek 1008C. pyusb is optional."""

from __future__ import annotations

import os
import sys

from hantek1008c.protocol import EP_IN, EP_OUT, PACKET, PID, VID

try:
    import usb.core
    import usb.util
except ImportError:  # tests and non-USB installs must still import the driver
    usb = None


def _usb_backend():
    """Load libusb from the Windows package prefix when pyusb cannot find it."""
    tools = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "tools"))
    if tools not in sys.path:
        sys.path.insert(0, tools)
    try:
        from usb_support import get_libusb_backend
    except ImportError:
        return None
    try:
        return get_libusb_backend()
    except Exception:
        return None


class UsbUnavailable(RuntimeError):
    pass


class PyUsbLink:
    def __init__(self, timeout_ms=1000):
        if usb is None:
            raise UsbUnavailable("pyusb is not installed (python3-usb / pip install pyusb)")
        self.timeout_ms = int(timeout_ms)
        self.dev = None

    def open(self):
        kwargs = {"idVendor": VID, "idProduct": PID}
        backend = _usb_backend()
        if backend is not None:
            kwargs["backend"] = backend
        try:
            dev = usb.core.find(**kwargs)
        except Exception as exc:
            raise UsbUnavailable(
                "Could not open libusb for the Hantek 1008C. On Windows, keep "
                "prefix\\bin\\libusb-1.0.dll beside the launcher and install WinUSB with Zadig. "
                f"({exc})"
            ) from exc
        if dev is None:
            hint = (
                " On Windows, run Zadig, select the Hantek 1008C (0783:5725), and replace the driver with WinUSB."
                if os.name == "nt"
                else ""
            )
            raise UsbUnavailable("Hantek 1008C (0783:5725) was not found." + hint)
        try:
            if dev.is_kernel_driver_active(0):
                dev.detach_kernel_driver(0)
        except (NotImplementedError, usb.core.USBError, AttributeError):
            pass
        try:
            dev.set_configuration()
            usb.util.claim_interface(dev, 0)
        except Exception as exc:
            hint = (
                " On Windows, install the WinUSB driver with Zadig for USB ID 0783:5725."
                if os.name == "nt"
                else ""
            )
            raise UsbUnavailable(f"Failed to claim the Hantek 1008C USB interface.{hint} ({exc})") from exc
        self.dev = dev
        return self

    def close(self):
        dev = self.dev
        self.dev = None
        if dev is None:
            return
        try:
            usb.util.release_interface(dev, 0)
        except Exception:
            pass
        try:
            usb.util.dispose_resources(dev)
        except Exception:
            pass

    def write(self, payload):
        if self.dev is None:
            raise UsbUnavailable("USB link is closed")
        data = bytes(payload)
        self.dev.write(EP_OUT, data, timeout=self.timeout_ms)

    def read(self, size=PACKET):
        if self.dev is None:
            raise UsbUnavailable("USB link is closed")
        raw = self.dev.read(EP_IN, int(size), timeout=self.timeout_ms)
        return bytes(raw)

    def serial(self):
        if self.dev is None:
            return "default"
        try:
            return str(usb.util.get_string(self.dev, self.dev.iSerialNumber) or "default")
        except Exception:
            return "default"


class MemoryLink:
    """In-process stand-in used by unit tests. Records every OUT packet."""

    def __init__(self, handler):
        self.handler = handler
        self.writes = []
        self.opened = False
        self.closed = False

    def open(self):
        self.opened = True
        self.closed = False
        return self

    def close(self):
        self.closed = True
        self.opened = False

    def write(self, payload):
        self.writes.append(bytes(payload))

    def read(self, size=PACKET):
        if not self.writes:
            return bytes(size)
        reply = self.handler(self.writes[-1], int(size))
        data = bytes(reply or b"")
        if len(data) < size:
            data = data + bytes(size - len(data))
        return data[:size]

    def serial(self):
        return "test-unit"
