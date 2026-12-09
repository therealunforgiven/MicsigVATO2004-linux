#!/usr/bin/env bash
# Build upstream libsigrok with the Micsig VTO2004 driver, then sigrok-cli,
# and open a synthetic session file with that sigrok-cli.
#
#   PREFIX=$HOME/.local scripts/build-libsigrok.sh
#
# The libsigrok commit is pinned. Override it with LIBSIGROK_COMMIT.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PIN="${LIBSIGROK_COMMIT:-0bc2487778e660f4d3116729b6f4aee2b1996bb0}"
PREFIX="${PREFIX:-$HOME/.local}"
WORK="${WORK:-/tmp/micsig-libsigrok-build}"
SRC="$WORK/libsigrok"
CLI="$WORK/sigrok-cli"
JOBS="$(nproc 2>/dev/null || echo 2)"

mkdir -p "$WORK"
if [ ! -d "$SRC/.git" ] || [ "$(git -C "$SRC" rev-parse HEAD)" != "$PIN" ]; then
	rm -rf "$SRC"
	git clone --depth 1 https://github.com/sigrokproject/libsigrok.git "$SRC"
	if [ "$(git -C "$SRC" rev-parse HEAD)" != "$PIN" ]; then
		git -C "$SRC" fetch --depth 1 origin "$PIN"
		git -C "$SRC" checkout --detach "$PIN"
	fi
fi

python3 "$ROOT/scripts/integrate_driver.py" "$SRC" "$ROOT"

cd "$SRC"
./autogen.sh
./configure \
	--prefix="$PREFIX" \
	--disable-all-drivers \
	--enable-micsig-vto2004 \
	--disable-bindings \
	--disable-python \
	--disable-ruby \
	--disable-java \
	--disable-cxx
make -j"$JOBS"
make install

# A tiny session, then sigrok-cli must describe it. This checks the .sr writer
# against the same libsigrok PulseView uses.
python3 - << PY
import os, sys
sys.path.insert(0, os.path.join("$ROOT", "tools"))
from vto_srzip import write_session
write_session("$WORK/synthetic.sr", [[0.0, 1.0, -1.0, 0.5]], 50000000, ["CH1"])
print("wrote $WORK/synthetic.sr")
PY

if [ ! -d "$CLI/.git" ]; then
	git clone --depth 1 https://github.com/sigrokproject/sigrok-cli.git "$CLI"
fi
PC="$(find "$PREFIX" -name libsigrok.pc | head -n 1)"
if [ -z "$PC" ]; then
	echo "libsigrok.pc was not installed under $PREFIX" >&2
	exit 1
fi
export PKG_CONFIG_PATH="$(dirname "$PC")${PKG_CONFIG_PATH:+:$PKG_CONFIG_PATH}"
LIBDIR="$(pkg-config --variable=libdir libsigrok)"
export LD_LIBRARY_PATH="$LIBDIR${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"

cd "$CLI"
if [ ! -f Makefile ] || [ ! -x sigrok-cli ]; then
	./autogen.sh
	./configure --prefix="$PREFIX"
	make -j"$JOBS"
	make install
fi

echo "---- sigrok-cli driver list (micsig-vto2004 should appear) ----"
"$PREFIX/bin/sigrok-cli" --list-supported | grep -n micsig || {
	echo "driver was not registered" >&2
	exit 1
}

echo "---- synthetic session ----"
"$PREFIX/bin/sigrok-cli" -i "$WORK/synthetic.sr" --show
echo "libsigrok build OK ($PIN), prefix $PREFIX"
