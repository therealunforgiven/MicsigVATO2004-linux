#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX_DIR="$REPO_DIR/prefix"

echo "=== 1. Installing system build & PyQt6 dependencies ==="
sudo apt update
sudo apt install -y build-essential autoconf automake libtool pkg-config \
  libglib2.0-dev libusb-1.0-0-dev libzip-dev libserialport-dev \
  python3-pyqt6 python3-pyqtgraph python3-numpy python3-serial python3-usb

echo "=== 2. Building patched libsigrok (micsig-vto2004) ==="
PREFIX="$PREFIX_DIR" bash "$REPO_DIR/scripts/build-libsigrok.sh"

echo "=== 3. Installing udev USB rules ==="
sudo cp "$REPO_DIR/contrib/60-micsig-vto2004.rules" /etc/udev/rules.d/
sudo cp "$REPO_DIR/contrib/60-hantek-1008c.rules" /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
sudo usermod -aG plugdev "$USER" || true

echo "=== 4. Creating Desktop & App Menu Launcher ==="
ICON_PNG="$REPO_DIR/ui/assets/car-computer-scope.png"
ICON_THEME_DIR="$HOME/.local/share/icons/hicolor/512x512/apps"
mkdir -p "$HOME/Desktop" "$HOME/.local/share/applications" "$HOME/.local/share/sigrok-firmware" "$ICON_THEME_DIR"
if [ -f "$ICON_PNG" ]; then
  cp "$ICON_PNG" "$ICON_THEME_DIR/car-computer-scope.png"
fi
cat << DESK > "$HOME/Desktop/CarComputerScope.desktop"
[Desktop Entry]
Version=1.0
Type=Application
Name=Car & Computer Scope
Comment=4-Channel Automotive & HVAC Diagnostic Oscilloscope (Micsig VTO2004 + Simulator)
Exec=$REPO_DIR/launch_scope.sh
Icon=$ICON_PNG
Terminal=false
Categories=Development;Electronics;Engineering;
StartupWMClass=CarComputerScope
StartupNotify=true
DESK
chmod +x "$HOME/Desktop/CarComputerScope.desktop" "$REPO_DIR/launch_scope.sh"
cp "$HOME/Desktop/CarComputerScope.desktop" "$HOME/.local/share/applications/CarComputerScope.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

echo ""
echo "=== Installation Complete! ==="
echo "Note: Place your extracted FPGA bitstream at:"
echo "  ~/.local/share/sigrok-firmware/micsig-vto2004-fpga-top.bin"
echo "Then unplug/replug your scope and launch 'Car & Computer Scope' from your Desktop!"
