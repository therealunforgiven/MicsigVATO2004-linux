# SPDX-License-Identifier: GPL-3.0-or-later
"""One-shot libsigrok session that writes exact float32 frames to stdout.

``sigrok-cli -O binary`` only forwards logic packets. ``-O csv`` prints ``%g``
(six significant digits) and ``-O analog`` prints three decimal digits, so
neither keeps the driver's float32 samples. ``sigrok-cli --continuous`` also
stops at once when stdin is ``/dev/null`` (its any-key watch sees EOF).

This process opens the scope once, applies the same ``--config`` lists the
worker used to pass to sigrok-cli, and writes one ``VTOF`` frame per
``SR_DF_FRAME_END``. Auto and Normal keep the USB device open across Stop.
A ``pause`` line on stdin stops the session without closing the scope, and
``resume`` starts a new session on that same open device so Stop → Run does
not replay the multi-second init sequence. ``quit`` or stdin EOF closes it.
Single passes ``--frames 1`` and exits after that frame.
"""

import argparse
import os
import struct
import sys
import threading
import time

import numpy as np

_MAGIC = b"VTOF"
_VERSION = 1
_MAX_CHANNELS = 8
_MAX_SAMPLES = 2_000_000
_MAX_NAME = 32

# Public libsigrok enum values. sr_key_info_name_get is still used for keys
# so a rebuilt library can renumber SR_CONF_* without breaking config set.
SR_T_UINT64 = 10000
SR_T_STRING = 10001
SR_T_BOOL = 10002
SR_T_FLOAT = 10003
SR_T_RATIONAL_PERIOD = 10004
SR_T_RATIONAL_VOLT = 10005
SR_KEY_CONFIG = 0
SR_CONF_SET = 1 << 30
SR_OK = 0


def encode_vto_frame(channels, rate_hz):
    """Pack ``(name, samples)`` pairs into one little-endian VTOF frame.

    Each channel carries its own sample count, so a short channel cannot
    shift the next channel or the next frame.
    """
    buf = bytearray()
    buf += struct.pack("<4sHHQ", _MAGIC, _VERSION, len(channels), int(rate_hz))
    for name, samples in channels:
        raw_name = str(name).encode("ascii")
        if len(raw_name) > _MAX_NAME:
            raise ValueError("channel name too long")
        arr = np.asarray(samples, dtype="<f4")
        if arr.ndim != 1:
            arr = arr.reshape(-1)
        buf += struct.pack("<H", len(raw_name))
        buf += raw_name
        buf += struct.pack("<I", int(arr.size))
        buf += arr.tobytes()
    return bytes(buf)


class VtoFrameParser:
    """Incremental VTOF reader. Incomplete frames stay buffered."""

    def __init__(self):
        self._buf = bytearray()

    def reset(self):
        self._buf.clear()

    def feed(self, data):
        if data:
            self._buf.extend(data)
        frames = []
        while True:
            frame = self._try_one()
            if frame is None:
                break
            if frame is False:
                del self._buf[:1]
                continue
            frames.append(frame)
        return frames

    def _try_one(self):
        buf = self._buf
        if len(buf) < 16:
            return None
        magic, version, n_channels, rate = struct.unpack_from("<4sHHQ", buf, 0)
        if magic != _MAGIC or version != _VERSION or n_channels > _MAX_CHANNELS:
            return False
        offset = 16
        channels = []
        for _ in range(n_channels):
            if len(buf) < offset + 2:
                return None
            (name_len,) = struct.unpack_from("<H", buf, offset)
            if name_len > _MAX_NAME:
                return False
            offset += 2
            if len(buf) < offset + name_len + 4:
                return None
            name = bytes(buf[offset:offset + name_len]).decode("ascii", errors="replace")
            offset += name_len
            (n_samples,) = struct.unpack_from("<I", buf, offset)
            offset += 4
            if n_samples > _MAX_SAMPLES:
                return False
            nbytes = n_samples * 4
            if len(buf) < offset + nbytes:
                return None
            samples = np.frombuffer(
                memoryview(buf)[offset:offset + nbytes], dtype="<f4"
            ).copy()
            offset += nbytes
            channels.append((name, samples))
        del buf[:offset]
        traces = {}
        for name, samples in channels:
            if name in traces:
                traces[name] = np.concatenate((traces[name], samples))
            else:
                traces[name] = samples
        return traces, float(rate)


def split_config(text):
    """Split one sigrok ``--config`` value into a channel group and key pairs.

    ``channel_group=CH1:vdiv=1V:coupling=DC`` selects group ``CH1``. A list
    without ``channel_group`` applies to the device itself. Colons separate
    pairs; the value may contain ``=`` but not ``:``.
    """
    group = None
    pairs = []
    for part in str(text).split(":"):
        if not part:
            continue
        if "=" not in part:
            raise ValueError("config entry %r has no '='" % part)
        key, value = part.split("=", 1)
        if key == "channel_group":
            group = value
        else:
            pairs.append((key, value))
    return group, pairs


def _fail(msg):
    sys.stderr.write(str(msg).rstrip() + "\n")
    sys.stderr.flush()
    raise SystemExit(1)


def _write_all(payload):
    """Write every byte. Return False when the parent has closed the pipe."""
    fd = sys.stdout.fileno()
    view = memoryview(payload)
    while view:
        try:
            written = os.write(fd, view)
        except BrokenPipeError:
            return False
        if written <= 0:
            return False
        view = view[written:]
    return True


def _library_dirs():
    dirs = []
    here = os.path.dirname(os.path.abspath(__file__))
    for root in (
        os.path.abspath(os.path.join(here, "..", "prefix")),
        os.path.expanduser("~/MicsigVATO2004-linux/prefix"),
    ):
        dirs.append(os.path.join(root, "lib"))
        dirs.append(os.path.join(root, "bin"))
    for env_name in ("LD_LIBRARY_PATH", "PATH"):
        for part in os.environ.get(env_name, "").split(os.pathsep):
            if part:
                dirs.append(part)
    return dirs


def _load_library(names):
    import ctypes

    if os.name == "nt" and hasattr(os, "add_dll_directory"):
        for directory in _library_dirs():
            if os.path.isdir(directory):
                try:
                    os.add_dll_directory(directory)
                except (OSError, ValueError):
                    pass
    for directory in _library_dirs():
        for name in names:
            path = os.path.join(directory, name)
            if os.path.isfile(path):
                return ctypes.CDLL(path)
    for name in names:
        try:
            return ctypes.CDLL(name)
        except OSError:
            continue
    return None


def _load_libs():
    if os.name == "nt":
        glib_names = ("libglib-2.0-0.dll", "glib-2.0-0.dll")
        sr_names = ("libsigrok-4.dll", "libsigrok.dll", "libsigrok-0.dll")
        firmware_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "firmware"))
        if os.path.isdir(firmware_dir):
            os.environ.setdefault("SIGROK_FIRMWARE_DIR", firmware_dir)
        for directory in _library_dirs():
            if os.path.isdir(directory):
                os.environ["PATH"] = directory + os.pathsep + os.environ.get("PATH", "")
    else:
        glib_names = ("libglib-2.0.so.0", "libglib-2.0.so")
        sr_names = ("libsigrok.so.4", "libsigrok.so")
    glib = _load_library(glib_names)
    sigrok = _load_library(sr_names)
    if glib is None or sigrok is None:
        _fail(
            "libsigrok not found. Build it with scripts/build-libsigrok.sh "
            "so prefix/lib is on LD_LIBRARY_PATH (or beside sigrok-cli.exe)."
        )
    return glib, sigrok


def _bind(glib, sigrok):
    import ctypes

    c_void_p = ctypes.c_void_p
    c_int = ctypes.c_int
    c_uint32 = ctypes.c_uint32
    c_uint64 = ctypes.c_uint64
    c_double = ctypes.c_double
    c_char_p = ctypes.c_char_p
    c_size_t = ctypes.c_size_t

    class GSList(ctypes.Structure):
        pass

    GSList._fields_ = [("data", c_void_p), ("next", ctypes.POINTER(GSList))]

    def set_fn(lib, name, restype, argtypes):
        fn = getattr(lib, name)
        fn.restype = restype
        fn.argtypes = argtypes
        return fn

    api = {
        "slist": GSList,
        "g_variant_new_string": set_fn(glib, "g_variant_new_string", c_void_p, [c_char_p]),
        "g_variant_new_uint64": set_fn(glib, "g_variant_new_uint64", c_void_p, [c_uint64]),
        "g_variant_new_double": set_fn(glib, "g_variant_new_double", c_void_p, [c_double]),
        "g_variant_new_boolean": set_fn(glib, "g_variant_new_boolean", c_void_p, [c_int]),
        "g_variant_new_tuple": set_fn(
            glib, "g_variant_new_tuple", c_void_p, [ctypes.POINTER(c_void_p), c_size_t]
        ),
        "g_variant_get_uint64": set_fn(glib, "g_variant_get_uint64", c_uint64, [c_void_p]),
        "g_variant_unref": set_fn(glib, "g_variant_unref", None, [c_void_p]),
        "sr_init": set_fn(sigrok, "sr_init", c_int, [ctypes.POINTER(c_void_p)]),
        "sr_exit": set_fn(sigrok, "sr_exit", c_int, [c_void_p]),
        "sr_log_loglevel_set": set_fn(sigrok, "sr_log_loglevel_set", c_int, [c_int]),
        "sr_strerror": set_fn(sigrok, "sr_strerror", c_char_p, [c_int]),
        "sr_driver_list": set_fn(sigrok, "sr_driver_list", ctypes.POINTER(c_void_p), [c_void_p]),
        "sr_driver_init": set_fn(sigrok, "sr_driver_init", c_int, [c_void_p, c_void_p]),
        "sr_driver_scan": set_fn(
            sigrok, "sr_driver_scan", ctypes.POINTER(GSList), [c_void_p, c_void_p]
        ),
        "sr_dev_open": set_fn(sigrok, "sr_dev_open", c_int, [c_void_p]),
        "sr_dev_close": set_fn(sigrok, "sr_dev_close", c_int, [c_void_p]),
        "sr_dev_inst_channels_get": set_fn(
            sigrok, "sr_dev_inst_channels_get", ctypes.POINTER(GSList), [c_void_p]
        ),
        "sr_dev_inst_channel_groups_get": set_fn(
            sigrok, "sr_dev_inst_channel_groups_get", ctypes.POINTER(GSList), [c_void_p]
        ),
        "sr_dev_inst_driver_get": set_fn(sigrok, "sr_dev_inst_driver_get", c_void_p, [c_void_p]),
        "sr_dev_channel_enable": set_fn(sigrok, "sr_dev_channel_enable", c_int, [c_void_p, c_int]),
        "sr_dev_config_capabilities_list": set_fn(
            sigrok, "sr_dev_config_capabilities_list", c_int, [c_void_p, c_void_p, c_int]
        ),
        "sr_key_info_name_get": set_fn(
            sigrok, "sr_key_info_name_get", c_void_p, [c_int, c_char_p]
        ),
        "sr_config_set": set_fn(
            sigrok, "sr_config_set", c_int, [c_void_p, c_void_p, c_uint32, c_void_p]
        ),
        "sr_config_get": set_fn(
            sigrok,
            "sr_config_get",
            c_int,
            [c_void_p, c_void_p, c_void_p, c_uint32, ctypes.POINTER(c_void_p)],
        ),
        "sr_parse_sizestring": set_fn(
            sigrok, "sr_parse_sizestring", c_int, [c_char_p, ctypes.POINTER(c_uint64)]
        ),
        "sr_parse_period": set_fn(
            sigrok,
            "sr_parse_period",
            c_int,
            [c_char_p, ctypes.POINTER(c_uint64), ctypes.POINTER(c_uint64)],
        ),
        "sr_parse_voltage": set_fn(
            sigrok,
            "sr_parse_voltage",
            c_int,
            [c_char_p, ctypes.POINTER(c_uint64), ctypes.POINTER(c_uint64)],
        ),
        "sr_session_new": set_fn(
            sigrok, "sr_session_new", c_int, [c_void_p, ctypes.POINTER(c_void_p)]
        ),
        "sr_session_destroy": set_fn(sigrok, "sr_session_destroy", c_int, [c_void_p]),
        "sr_session_dev_add": set_fn(sigrok, "sr_session_dev_add", c_int, [c_void_p, c_void_p]),
        "sr_session_datafeed_callback_add": set_fn(
            sigrok,
            "sr_session_datafeed_callback_add",
            c_int,
            [c_void_p, ctypes.c_void_p, c_void_p],
        ),
        "sr_session_start": set_fn(sigrok, "sr_session_start", c_int, [c_void_p]),
        "sr_session_run": set_fn(sigrok, "sr_session_run", c_int, [c_void_p]),
        "sr_session_stop": set_fn(sigrok, "sr_session_stop", c_int, [c_void_p]),
        "sr_analog_to_float": set_fn(
            sigrok, "sr_analog_to_float", c_int, [c_void_p, ctypes.POINTER(ctypes.c_float)]
        ),
    }
    api["FEED"] = ctypes.CFUNCTYPE(None, c_void_p, c_void_p, c_void_p)
    api["sr_session_datafeed_callback_add"].argtypes = [c_void_p, api["FEED"], c_void_p]
    return api


def _u32(addr):
    import ctypes

    return ctypes.cast(addr, ctypes.POINTER(ctypes.c_uint32)).contents.value


def _u8(addr):
    import ctypes

    return ctypes.cast(addr, ctypes.POINTER(ctypes.c_uint8)).contents.value


def _i32(addr):
    import ctypes

    return ctypes.cast(addr, ctypes.POINTER(ctypes.c_int)).contents.value


def _ptr(addr, offset=0):
    import ctypes

    return ctypes.cast(addr + offset, ctypes.POINTER(ctypes.c_void_p)).contents.value


def _cstr(addr):
    import ctypes

    if not addr:
        return ""
    raw = ctypes.cast(addr, ctypes.c_char_p).value
    return raw.decode("utf-8", errors="replace") if raw else ""


def _key_info(api, key_name):
    info = api["sr_key_info_name_get"](SR_KEY_CONFIG, key_name.encode("ascii"))
    if not info:
        _fail("Unknown device option '%s'." % key_name)
    return _u32(info), _i32(info + 4)


def _variant_for(api, datatype, value):
    import ctypes

    if datatype == SR_T_UINT64:
        parsed = ctypes.c_uint64()
        if api["sr_parse_sizestring"](value.encode("ascii"), ctypes.byref(parsed)) != SR_OK:
            _fail("Invalid value: '%s'" % value)
        return api["g_variant_new_uint64"](parsed.value)
    if datatype == SR_T_STRING:
        return api["g_variant_new_string"](value.encode("utf-8"))
    if datatype == SR_T_BOOL:
        flag = value.strip().lower() not in ("0", "false", "no", "off")
        return api["g_variant_new_boolean"](1 if flag else 0)
    if datatype == SR_T_FLOAT:
        return api["g_variant_new_double"](float(value))
    if datatype in (SR_T_RATIONAL_PERIOD, SR_T_RATIONAL_VOLT):
        p = ctypes.c_uint64()
        q = ctypes.c_uint64()
        parse = api["sr_parse_period"] if datatype == SR_T_RATIONAL_PERIOD else api["sr_parse_voltage"]
        if parse(value.encode("ascii"), ctypes.byref(p), ctypes.byref(q)) != SR_OK:
            _fail("Invalid value: '%s'" % value)
        children = (ctypes.c_void_p * 2)(
            api["g_variant_new_uint64"](p.value),
            api["g_variant_new_uint64"](q.value),
        )
        return api["g_variant_new_tuple"](children, 2)
    _fail("Unsupported datatype %s for '%s'." % (datatype, value))


def _set_option(api, sdi, group, key_name, value):
    key_id, datatype = _key_info(api, key_name)
    caps = api["sr_dev_config_capabilities_list"](sdi, group, key_id) & 0xFFFFFFFF
    if not (caps & SR_CONF_SET):
        _fail("Failed to set device option '%s': not applicable." % key_name)
    data = _variant_for(api, datatype, value)
    rc = api["sr_config_set"](sdi, group, key_id, data)
    if rc != SR_OK:
        err = api["sr_strerror"](rc)
        detail = err.decode("utf-8", errors="replace") if err else str(rc)
        _fail("Failed to set device option '%s': %s." % (key_name, detail))


def _walk(head):
    node = head
    while node:
        item = node.contents
        yield item.data
        node = item.next


def _find_group(api, sdi, name):
    if not name or name == "global":
        return None
    groups = api["sr_dev_inst_channel_groups_get"](sdi)
    for group in _walk(groups):
        if _cstr(_ptr(group, 0)) == name:
            return group
    _fail("Unknown channel group '%s'." % name)


def _channel_name(channel):
    # struct sr_channel.name is the pointer at byte 24 on LP64 and LLP64.
    return _cstr(_ptr(channel, 24))


def _select_channels(api, sdi, spec):
    if not spec:
        return
    wanted = {item for item in spec.split(",") if item}
    for channel in _walk(api["sr_dev_inst_channels_get"](sdi)):
        name = _channel_name(channel)
        enabled = 1 if name in wanted else 0
        if api["sr_dev_channel_enable"](channel, enabled) != SR_OK:
            _fail("Failed to enable channel %s." % name)


def _read_rate(api, driver, sdi, key_id):
    import ctypes

    data = ctypes.c_void_p()
    rc = api["sr_config_get"](driver, sdi, None, key_id, ctypes.byref(data))
    if rc != SR_OK or not data.value:
        return 0
    rate = int(api["g_variant_get_uint64"](data))
    api["g_variant_unref"](data)
    return rate


def _analog_samples(api, payload, n_samples):
    import ctypes

    data_ptr = _ptr(payload, 0)
    encoding = _ptr(payload, 16)
    if encoding and _u8(encoding) == 4 and _i32(encoding + 8) and not _i32(encoding + 12):
        return ctypes.string_at(data_ptr, n_samples * 4)
    buf = (ctypes.c_float * n_samples)()
    if api["sr_analog_to_float"](payload, buf) != SR_OK:
        return None
    return ctypes.string_at(ctypes.addressof(buf), n_samples * 4)


def _analog_names(payload):
    meaning = _ptr(payload, 24)
    if not meaning:
        return []
    # struct sr_analog_meaning.channels is the GSList pointer at byte 16.
    node = _ptr(meaning, 16)
    names = []
    while node:
        names.append(_channel_name(_ptr(node, 0)))
        node = _ptr(node, 8)
    return names


def run_session(argv):
    import ctypes

    parser = argparse.ArgumentParser(description="Stream VTO frames as raw float32.")
    parser.add_argument("-d", "--driver", default="micsig-vto2004")
    parser.add_argument("-C", "--channels", default="")
    parser.add_argument("--config", action="append", default=[])
    parser.add_argument("--continuous", action="store_true")
    parser.add_argument("--frames", type=int, default=0)
    args = parser.parse_args(argv)
    if args.frames < 0:
        _fail("--frames must be >= 0.")
    if not args.continuous and args.frames <= 0:
        _fail("Pass --continuous or --frames N.")

    if os.name == "nt":
        import msvcrt

        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)

    glib, sigrok = _load_libs()
    api = _bind(glib, sigrok)
    api["sr_log_loglevel_set"](3)

    ctx = ctypes.c_void_p()
    if api["sr_init"](ctypes.byref(ctx)) != SR_OK:
        _fail("sr_init failed.")

    drivers = api["sr_driver_list"](ctx)
    driver = None
    index = 0
    while drivers[index]:
        candidate = drivers[index]
        if _cstr(_ptr(candidate, 0)) == args.driver:
            driver = candidate
            break
        index += 1
    if driver is None:
        _fail("Unknown driver '%s'." % args.driver)
    if api["sr_driver_init"](ctx, driver) != SR_OK:
        _fail("Failed to initialize driver.")
    devices = api["sr_driver_scan"](driver, None)
    if not devices:
        _fail("No devices found.")
    sdi = devices.contents.data
    if api["sr_dev_open"](sdi) != SR_OK:
        _fail("Failed to open device.")

    for spec in args.config:
        try:
            group_name, pairs = split_config(spec)
        except ValueError as exc:
            _fail(str(exc))
        group = _find_group(api, sdi, group_name)
        for key_name, value in pairs:
            _set_option(api, sdi, group, key_name, value)
    _select_channels(api, sdi, args.channels)
    if args.frames > 0:
        _set_option(api, sdi, None, "limit_frames", str(args.frames))

    samplerate_key, _datatype = _key_info(api, "samplerate")
    state = {"rate": 0, "channels": []}
    control = {"paused": False, "quit": False, "session": None}

    def read_meta(payload):
        # struct sr_datafeed_meta.config is a GSList of struct sr_config.
        node = _ptr(payload, 0)
        while node:
            config = _ptr(node, 0)
            if config and _u32(config) == samplerate_key:
                variant = _ptr(config, 8)
                if variant:
                    state["rate"] = int(api["g_variant_get_uint64"](variant))
            node = _ptr(node, 8)

    def on_feed(_sdi, packet, _cb):
        if not packet:
            return
        # type is uint16; mask off the padding bytes that follow it.
        ptype = _u32(packet) & 0xFFFF
        payload = _ptr(packet, 8)
        # SR_DF_META = 10002, FRAME_BEGIN = 10005, FRAME_END = 10006, ANALOG = 10007.
        if ptype == 10002 and payload:
            read_meta(payload)
            return
        if ptype == 10005:
            state["channels"] = []
            return
        if ptype == 10007 and payload:
            n_samples = _u32(payload + 8)
            if n_samples <= 0 or n_samples > _MAX_SAMPLES:
                return
            raw = _analog_samples(api, payload, n_samples)
            if raw is None:
                return
            names = _analog_names(payload) or ["CH?"]
            # The driver sends one channel per analog packet.
            state["channels"].append((names[0], np.frombuffer(raw, dtype="<f4").copy()))
            return
        if ptype == 10006 and state["channels"]:
            if not state["rate"]:
                owner = api["sr_dev_inst_driver_get"](sdi)
                state["rate"] = _read_rate(api, owner, sdi, samplerate_key)
            if control["paused"] or control["quit"]:
                state["channels"] = []
                return
            if not _write_all(encode_vto_frame(state["channels"], state["rate"])):
                session_now = control["session"]
                if session_now:
                    api["sr_session_stop"](session_now)
            state["channels"] = []

    feed_cb = api["FEED"](on_feed)
    # Keep the callback alive for the whole session. ctypes drops it if the
    # only reference is the one handed to C.
    run_session._feed_cb = feed_cb

    def apply_live_config(spec):
        """Apply one ``--config`` list on the open device. Return False on error."""
        try:
            group_name, pairs = split_config(spec)
            group = _find_group(api, sdi, group_name)
            for key_name, value in pairs:
                key_id, datatype = _key_info(api, key_name)
                caps = api["sr_dev_config_capabilities_list"](sdi, group, key_id) & 0xFFFFFFFF
                if not (caps & SR_CONF_SET):
                    raise RuntimeError("option %s is not settable" % key_name)
                data = _variant_for(api, datatype, value)
                rc = api["sr_config_set"](sdi, group, key_id, data)
                if rc != SR_OK:
                    raise RuntimeError("config %s failed" % key_name)
            return True
        except Exception as exc:
            sys.stderr.write("live config failed: %s\n" % exc)
            sys.stderr.flush()
            return False

    def watch_stdin():
        try:
            for raw in sys.stdin:
                text = raw.strip()
                cmd = text.lower()
                if cmd.startswith("cfg "):
                    if apply_live_config(text[4:].strip()):
                        sys.stderr.write("live config stored\n")
                    sys.stderr.flush()
                    continue
                if cmd == "pause":
                    control["paused"] = True
                    session_now = control["session"]
                    if session_now:
                        api["sr_session_stop"](session_now)
                elif cmd == "resume":
                    control["paused"] = False
                elif cmd in ("quit", "exit"):
                    control["quit"] = True
                    control["paused"] = False
                    session_now = control["session"]
                    if session_now:
                        api["sr_session_stop"](session_now)
                    break
        except Exception:
            control["quit"] = True
            session_now = control["session"]
            if session_now:
                api["sr_session_stop"](session_now)

    # The GUI keeps this pipe open for pause/resume. A closed stdin means the
    # parent is gone, so the watcher exits and the process shuts the scope down.
    threading.Thread(target=watch_stdin, daemon=True).start()

    try:
        while not control["quit"]:
            if control["paused"]:
                time.sleep(0.01)
                continue
            session = ctypes.c_void_p()
            if api["sr_session_new"](ctx, ctypes.byref(session)) != SR_OK:
                _fail("Failed to create session.")
            control["session"] = session
            if api["sr_session_dev_add"](session, sdi) != SR_OK:
                _fail("Failed to add device to session.")
            if api["sr_session_datafeed_callback_add"](session, feed_cb, None) != SR_OK:
                _fail("Failed to register datafeed callback.")
            if api["sr_session_start"](session) != SR_OK:
                _fail("Failed to start session.")
            api["sr_session_run"](session)
            control["session"] = None
            api["sr_session_destroy"](session)
            if args.frames > 0:
                break
    finally:
        api["sr_dev_close"](sdi)
        api["sr_exit"](ctx)


def main(argv=None):
    try:
        run_session(sys.argv[1:] if argv is None else argv)
    except SystemExit:
        raise
    except Exception as exc:
        _fail("live stream failed: %s" % exc)


if __name__ == "__main__":
    main()
