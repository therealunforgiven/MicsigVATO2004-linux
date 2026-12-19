# SPDX-License-Identifier: GPL-3.0-or-later
"""Locate libusb for pyusb, including the Windows package layout."""

import os


def libusb_candidates():
    here = os.path.dirname(os.path.abspath(__file__))
    roots = [
        os.path.abspath(os.path.join(here, "..", "prefix", "bin")),
        os.path.abspath(os.path.join(here, "..", "prefix", "lib")),
        os.path.abspath(os.path.join(here, "..")),
    ]
    names = ("libusb-1.0.dll", "libusb-1.0.so.0", "libusb-1.0.so", "libusb-1.0.dylib")
    found = []
    for root in roots:
        for name in names:
            path = os.path.join(root, name)
            if os.path.isfile(path):
                found.append(path)
    return found


def prepare_libusb_search_path():
    """Make bundled libusb visible to pyusb on Windows."""
    if os.name != "nt":
        return
    for directory in (
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "prefix", "bin")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "..")),
    ):
        if not os.path.isdir(directory):
            continue
        os.environ["PATH"] = directory + os.pathsep + os.environ.get("PATH", "")
        if hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(directory)
            except (OSError, ValueError):
                pass


def get_libusb_backend():
    """Return a pyusb libusb1 backend, or None to use the default search."""
    prepare_libusb_search_path()
    try:
        import usb.backend.libusb1
    except ImportError:
        return None

    candidates = libusb_candidates()

    def find_library(_name):
        for path in candidates:
            if os.path.isfile(path):
                return path
        return None

    if os.name == "nt" and candidates:
        return usb.backend.libusb1.get_backend(find_library=find_library)
    return usb.backend.libusb1.get_backend()
