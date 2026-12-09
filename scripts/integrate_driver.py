#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Copy the Micsig driver into a libsigrok tree and register it.

Usage: integrate_driver.py /path/to/libsigrok [/path/to/this/repo]
"""

import os
import shutil
import sys

CONFIG_ANCHOR = "SR_DRIVER([Microchip PICkit2], [microchip-pickit2], [libusb])\n"
CONFIG_LINE = "SR_DRIVER([Micsig VTO2004/VATO2004], [micsig-vto2004], [libusb])\n"

MAKE_ANCHOR = "if HW_MIC_985XX\n"
MAKE_BLOCK = """if HW_MICSIG_VTO2004
src_libdrivers_la_SOURCES += \\
	src/hardware/micsig-vto2004/protocol.h \\
	src/hardware/micsig-vto2004/protocol.c \\
	src/hardware/micsig-vto2004/api.c \\
	src/hardware/micsig-vto2004/frame.c
endif
"""


def main(argv):
    if len(argv) < 2:
        print(__doc__.strip())
        return 2
    libsigrok = os.path.abspath(argv[1])
    repo = os.path.abspath(argv[2] if len(argv) > 2 else
                           os.path.join(os.path.dirname(__file__), ".."))
    src = os.path.join(repo, "src", "hardware", "micsig-vto2004")
    dest = os.path.join(libsigrok, "src", "hardware", "micsig-vto2004")
    if not os.path.isdir(src):
        sys.stderr.write("driver directory not found: %s\n" % src)
        return 1
    if os.path.isdir(dest):
        shutil.rmtree(dest)
    shutil.copytree(src, dest)

    configure = os.path.join(libsigrok, "configure.ac")
    text = open(configure, encoding="utf-8").read()
    if "micsig-vto2004" not in text:
        if CONFIG_ANCHOR not in text:
            sys.stderr.write("configure.ac anchor not found; libsigrok layout changed.\n")
            return 1
        text = text.replace(CONFIG_ANCHOR, CONFIG_ANCHOR + CONFIG_LINE, 1)
        open(configure, "w", encoding="utf-8").write(text)

    makefile = os.path.join(libsigrok, "Makefile.am")
    text = open(makefile, encoding="utf-8").read()
    if "micsig-vto2004/api.c" not in text:
        if MAKE_ANCHOR not in text:
            sys.stderr.write("Makefile.am anchor not found; libsigrok layout changed.\n")
            return 1
        text = text.replace(MAKE_ANCHOR, MAKE_BLOCK + MAKE_ANCHOR, 1)
        open(makefile, "w", encoding="utf-8").write(text)

    print("integrated micsig-vto2004 into", libsigrok)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
