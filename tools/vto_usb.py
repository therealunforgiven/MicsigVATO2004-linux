# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay a recorded Micsig init sequence and read EP6 frames.

This is the capture path that ran on hardware, factored so vto_capture.py
and vto2sr.py share it.

Safety rules, same as the original script:
- Only replays the recorded steps, in order.
- The FPGA bitstream comes from your own APK or from a file you extracted.
  It is bit-reversed here and is never written into this repository.
- Never writes the EEPROM (control OUT 0xB5).
- Never sends the unlock command 0x0303330B.
- Stops on the first USB error or an unexpected status reply.
"""

import hashlib
import threading
import time
import zipfile

from vto_steps import EEPROM_REQ, UNLOCK, load_steps, validate_steps

VID, PID = 0x04B4, 0x1004
FRAME = 2012160
PIECES = [65536] * 30 + [46080]
# Size of res/raw/fpga_top.bin in the VATO 1.00.006 APK that was captured.
CAPTURED_FPGA_LEN = 1489376
KNOWN_FPGA_LENS = {
    1489100, 1489376, 1602788,
    1624780, 1622580, 1626076, 1619572,
}


def log(*parts):
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


def bit_reverse(data):
    table = bytes(int(f"{b:08b}"[::-1], 2) for b in range(256))
    return data.translate(table)


def load_bitstream(path):
    """Return the raw (not yet bit-reversed) bitstream from an APK or a .bin."""
    if path.lower().endswith(".apk"):
        with zipfile.ZipFile(path) as zf:
            data = zf.read("res/raw/fpga_top.bin")
    else:
        with open(path, "rb") as fh:
            data = fh.read()
    if len(data) not in KNOWN_FPGA_LENS:
        raise ValueError(
            "bitstream length %d is not one of the documented sizes" % len(data))
    if len(data) != CAPTURED_FPGA_LEN:
        log("warning: bitstream is", len(data),
            "bytes; the captured init used", CAPTURED_FPGA_LEN)
    return data


# Frames that finish while the init replay is still running were acquired
# with the scope's power-on settings (CH1 5 V/div): the V/div, coupling and
# depth commands are at the end of the recording. Those frames are dropped,
# plus SETTLE_FRAMES more after the last command, which may straddle it.
SETTLE_FRAMES = 1


def capture_frames(bitstream_path, steps_path, nframes, progress=log,
                   on_frame=None, stop_event=None, settle_frames=SETTLE_FRAMES):
    """Upload the FPGA, replay steps, and return a list of EP6 frame bytes.

    nframes <= 0 keeps reading until stop_event is set. on_frame(buf, index)
    is called from the reader thread after each complete frame; it must return
    quickly. Raises RuntimeError on a device or protocol error. Imports pyusb
    only when capture is actually attempted.
    """
    import usb.core
    import usb.util
    from usb_support import get_libusb_backend

    steps = load_steps(steps_path)
    validate_steps(steps)
    fpga = load_bitstream(bitstream_path)
    fpga_wire = bit_reverse(fpga)
    progress("bitstream ok, sha256(wire) =",
             hashlib.sha256(fpga_wire).hexdigest()[:16])

    find_kwargs = {"idVendor": VID, "idProduct": PID}
    backend = get_libusb_backend()
    if backend is not None:
        find_kwargs["backend"] = backend
    dev = usb.core.find(**find_kwargs)
    if dev is None:
        raise RuntimeError("scope 04b4:1004 not found")
    progress("scope at bus %s addr %s" % (dev.bus, dev.address))
    try:
        if dev.is_kernel_driver_active(0):
            raise RuntimeError(
                "kernel driver is active on interface 0. Unplug and replug "
                "the scope, or install the udev rule and unbind the driver.")
    except (NotImplementedError, usb.core.USBError):
        pass
    try:
        cfg = dev.get_active_configuration()
    except usb.core.USBError:
        cfg = None
    if cfg is None:
        dev.set_configuration()
    usb.util.claim_interface(dev, 0)

    frames = []
    errors = []
    stop_flag = threading.Event()
    readers_started = False
    b3_count = 0
    replay_done = threading.Event()
    dropped = [0, 0]  # [during replay, settle after replay]

    def still_reading():
        if stop_flag.is_set():
            return False
        if stop_event is not None and stop_event.is_set():
            return False
        if nframes is None or nframes <= 0:
            return True
        return len(frames) < nframes

    def ep6_reader():
        try:
            while still_reading():
                buf = bytearray()
                for piece in PIECES:
                    while True:
                        try:
                            chunk = dev.read(0x86, piece, timeout=1000)
                            break
                        except usb.core.USBTimeoutError:
                            if stop_flag.is_set():
                                return
                    buf += chunk
                    if len(chunk) != piece:
                        progress("EP6 short read %d of %d (frame so far %d)" %
                                 (len(chunk), piece, len(buf)))
                if len(buf) != FRAME:
                    errors.append("frame length %d" % len(buf))
                    stop_flag.set()
                    return
                if not replay_done.is_set():
                    dropped[0] += 1
                    progress("frame during init replay dropped (%d bytes)" % len(buf))
                    continue
                if dropped[1] < settle_frames:
                    dropped[1] += 1
                    progress("settle frame dropped (%d bytes)" % len(buf))
                    continue
                frames.append(bytes(buf))
                progress("frame %d %d bytes" % (len(frames), len(buf)))
                if on_frame is not None:
                    on_frame(frames[-1], len(frames))
        except Exception as exc:
            errors.append("EP6: %r" % exc)
            stop_flag.set()

    try:
        for st in steps:
            kind, dt = st[0], st[1]
            if dt > 0:
                time.sleep(min(float(dt), 0.5))
            if errors:
                raise RuntimeError(errors[0])
            if kind == "ctrl":
                bm, req, wv, wi, wl = st[2:7]
                if req == EEPROM_REQ and (bm & 0x80) == 0:
                    raise RuntimeError("refusing EEPROM write")
                if bm & 0x80:
                    data = bytes(dev.ctrl_transfer(bm, req, wv, wi, wl, timeout=3000))
                    if req == 0xB3:
                        b3_count += 1
                        progress("B3 status:", data[:8].hex())
                        if len(data) < 6 or data[1] != 0xB3:
                            raise RuntimeError("unexpected B3 reply")
                        expected = {1: None, 2: (1, 2), 3: (2, 2)}.get(b3_count)
                        if expected and (data[2], data[3]) != expected:
                            raise RuntimeError(
                                "B3 bytes 2/3 = %s/%s, expected %s" %
                                (data[2], data[3], expected))
                else:
                    if req == 0xB2 and (wv | (wi << 16)) != len(fpga_wire):
                        raise RuntimeError("B2 length does not match the bitstream")
                    dev.ctrl_transfer(bm, req, wv, wi, None, timeout=3000)
            elif kind == "fpga":
                progress("uploading FPGA bitstream")
                dev.write(0x02, fpga_wire[:512], timeout=5000)
                off = 512
                while off < len(fpga_wire):
                    dev.write(0x02, fpga_wire[off:off + 16384], timeout=5000)
                    off += 16384
                progress("upload done")
            elif kind == "bulk":
                data = bytes.fromhex(st[2])
                if len(data) >= 20 and data[16:20] == bytes.fromhex("0b333303"):
                    raise RuntimeError("refusing unlock command")
                dev.write(0x02, data, timeout=3000)
                if not readers_started:
                    threading.Thread(target=ep6_reader, daemon=True).start()
                    readers_started = True
        replay_done.set()
        progress("init replay done; waiting for frames")
        if nframes is None or nframes <= 0:
            while still_reading() and not errors:
                time.sleep(0.2)
        else:
            deadline = time.time() + 20
            while len(frames) < nframes and time.time() < deadline and not errors:
                if stop_event is not None and stop_event.is_set():
                    break
                time.sleep(0.2)
        if errors:
            raise RuntimeError(errors[0])
        if nframes and nframes > 0 and len(frames) < nframes and not (
                stop_event is not None and stop_event.is_set()):
            raise RuntimeError("got %d of %d frames" % (len(frames), nframes))
    finally:
        stop_flag.set()
        time.sleep(0.3)
        try:
            usb.util.release_interface(dev, 0)
        except Exception:
            pass
        usb.util.dispose_resources(dev)
    return frames
