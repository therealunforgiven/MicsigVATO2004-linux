"""Application icon helpers for the Car Computer Scope UI."""

from __future__ import annotations

import os
import sys

APP_USER_MODEL_ID = "CarComputerElectric.CarComputerScope"
DESKTOP_FILE_NAME = "CarComputerScope"
APP_DISPLAY_NAME = "Car Computer Scope"

_UI_DIR = os.path.dirname(os.path.abspath(__file__))
ASSET_DIR = os.path.join(_UI_DIR, "assets")
ICON_PNG_NAME = "car-computer-scope.png"
ICON_ICO_NAME = "car-computer-scope.ico"
LOGO_PNG_NAME = "cce-logo-transparent.png"
MARK_PNG_NAME = "cce-icon-light.png"
BRAND_NAME = "Car Computer Electric"
BRAND_TAGLINE = "Think Different"


def icon_png_path():
    return os.path.join(ASSET_DIR, ICON_PNG_NAME)


def icon_ico_path():
    return os.path.join(ASSET_DIR, ICON_ICO_NAME)


def logo_png_path():
    return os.path.join(ASSET_DIR, LOGO_PNG_NAME)


def mark_png_path():
    return os.path.join(ASSET_DIR, MARK_PNG_NAME)


def apply_windows_app_id():
    """Give Windows a stable taskbar identity so it uses our icon, not python.exe."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        return True
    except Exception:
        return False


def load_app_icon():
    from PyQt6.QtGui import QIcon

    icon = QIcon()
    ico = icon_ico_path()
    png = icon_png_path()
    if os.path.isfile(ico):
        icon.addFile(ico)
    if os.path.isfile(png):
        icon.addFile(png)
    return icon


def apply_window_icon(window):
    icon = load_app_icon()
    if window is not None and not icon.isNull():
        window.setWindowIcon(icon)
    return icon


def apply_app_icon(app):
    if app is None:
        return load_app_icon()
    try:
        app.setApplicationName(APP_DISPLAY_NAME)
        app.setOrganizationName("CarComputerElectric")
        app.setDesktopFileName(DESKTOP_FILE_NAME)
    except Exception:
        pass
    icon = load_app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    return icon
