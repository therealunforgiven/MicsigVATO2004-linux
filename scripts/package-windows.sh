#!/usr/bin/env bash
# Assemble the portable Windows zip after libsigrok and sigrok-cli are installed
# into dist/CarComputerScope-win64/prefix.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PKG_DIR="${PKG_DIR:-$ROOT/dist/CarComputerScope-win64}"
PREFIX_BIN="$PKG_DIR/prefix/bin"
MINGW_BIN="${MINGW_BIN:-/ucrt64/bin}"

if [ ! -x "$PREFIX_BIN/sigrok-cli.exe" ] && [ ! -f "$PREFIX_BIN/sigrok-cli.exe" ]; then
	echo "sigrok-cli.exe is missing from $PREFIX_BIN" >&2
	exit 1
fi

copy_mingw_dlls() {
	local changed=1
	local dll base
	mkdir -p "$PREFIX_BIN"
	# Always ship libusb next to the CLI; pyusb and libsigrok both need it.
	if [ -f "$MINGW_BIN/libusb-1.0.dll" ]; then
		cp -u "$MINGW_BIN/libusb-1.0.dll" "$PREFIX_BIN/"
	fi
	while [ "$changed" -eq 1 ]; do
		changed=0
		while IFS= read -r dll; do
			[ -n "$dll" ] || continue
			[ -f "$dll" ] || continue
			base="$(basename "$dll")"
			if [ ! -f "$PREFIX_BIN/$base" ]; then
				cp -u "$dll" "$PREFIX_BIN/"
				changed=1
			fi
		done < <(
			ldd "$PREFIX_BIN/"*.exe "$PREFIX_BIN/"*.dll 2>/dev/null \
				| awk -v prefix="$MINGW_BIN" '
					{
						for (i = 1; i <= NF; i++) {
							if (index($i, prefix) == 1) print $i
						}
					}
				' | sort -u
		)
	done
}

copy_mingw_dlls

cp -r "$ROOT/ui" "$PKG_DIR/"
cp -r "$ROOT/tools" "$PKG_DIR/"
cp -r "$ROOT/references" "$PKG_DIR/"
cp -r "$ROOT/tests_catalog" "$PKG_DIR/"
cp -r "$ROOT/contrib" "$PKG_DIR/"
cp "$ROOT/README.md" "$PKG_DIR/"
cp "$ROOT/packaging/windows/Launch_CarComputerScope.bat" "$PKG_DIR/"
cp "$ROOT/packaging/windows/WINDOWS_QUICKSTART.txt" "$PKG_DIR/"
cp "$ROOT/packaging/windows/Create_Desktop_Shortcut.bat" "$PKG_DIR/"
cp "$ROOT/packaging/windows/Create_Desktop_Shortcut.ps1" "$PKG_DIR/"
cp "$ROOT/ui/assets/car-computer-scope.ico" "$PKG_DIR/"
cp "$ROOT/ui/assets/car-computer-scope.png" "$PKG_DIR/"
mkdir -p "$PKG_DIR/firmware" "$PKG_DIR/prefix/share/sigrok-firmware"

# Drop caches that do not belong in the zip.
find "$PKG_DIR/ui" "$PKG_DIR/tools" -type d -name __pycache__ -prune -exec rm -rf {} +

echo "Windows package tree ready at $PKG_DIR"
