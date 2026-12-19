"""USB transport for the Hantek 1008C. pyusb is optional."""

from __future__ import annotations

from hantek1008c.protocol import EP_IN, EP_OUT, PACKET, PID, VID

try:
    import usb.core
    import usb.util
except ImportError:  # tests and non-USB installs must still import the driver
    usb = None


class UsbUnavailable(RuntimeError):
    pass


class PyUsbLink:
    def __init__(self, timeout_ms=1000):
        if usb is None:
            raise UsbUnavailable("pyusb is not installed (python3-usb)")
        self.timeout_ms = int(timeout_ms)
        self.dev = None

    def open(self):
        dev = usb.core.find(idVendor=VID, idProduct=PID)
        if dev is None:
            raise UsbUnavailable("Hantek 1008C (0783:5725) was not found")
        try:
            if dev.is_kernel_driver_active(0):
                dev.detach_kernel_driver(0)
        except (NotImplementedError, usb.core.USBError, AttributeError):
            pass
        dev.set_configuration()
        usb.util.claim_interface(dev, 0)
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
