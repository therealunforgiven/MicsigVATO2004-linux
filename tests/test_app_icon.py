"""Application icon assets and PyQt window-icon wiring."""

import os
import struct
import sys
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "ui"))

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtGui import QImage  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from app_icon import (  # noqa: E402
    APP_USER_MODEL_ID,
    DESKTOP_FILE_NAME,
    apply_app_icon,
    apply_window_icon,
    apply_windows_app_id,
    icon_ico_path,
    icon_png_path,
    load_app_icon,
)
from main import OscilloscopeWindow  # noqa: E402

PNG_PATH = icon_png_path()
ICO_PATH = icon_ico_path()
EXPECTED_ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)


def _app():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


def _ico_sizes(path):
    with open(path, "rb") as handle:
        data = handle.read()
    reserved, icon_type, count = struct.unpack_from("<HHH", data, 0)
    if reserved != 0 or icon_type != 1 or count < 1:
        raise AssertionError(f"invalid ICO header in {path}")
    sizes = []
    offset = 6
    for _ in range(count):
        width, height, _colors, _res, _planes, bitcount, nbytes, image_off = struct.unpack_from(
            "<BBBBHHII", data, offset
        )
        width = 256 if width == 0 else width
        height = 256 if height == 0 else height
        if bitcount not in (0, 32):
            raise AssertionError(f"ICO frame {width}x{height} is not 32-bit")
        if nbytes <= 0 or image_off + nbytes > len(data):
            raise AssertionError(f"ICO frame {width}x{height} is truncated")
        sizes.append((width, height))
        offset += 16
    return sizes


class AppIconAssetTests(unittest.TestCase):
    def test_png_is_512_rgba_with_cce_mark(self):
        self.assertTrue(os.path.isfile(PNG_PATH), PNG_PATH)
        self.assertGreater(os.path.getsize(PNG_PATH), 1024)
        image = QImage(PNG_PATH)
        self.assertFalse(image.isNull())
        self.assertEqual((image.width(), image.height()), (512, 512))
        converted = image.convertToFormat(QImage.Format.Format_ARGB32)
        corner = converted.pixelColor(8, 8)
        self.assertGreater(corner.alpha(), 200)
        self.assertGreater(corner.blue() + corner.green(), corner.red() + 80)
        # White car / lightning mark sits near the middle of the cyan field.
        found_white = False
        for x in range(180, 340, 4):
            color = converted.pixelColor(x, 256)
            if color.alpha() > 200 and color.red() > 220 and color.green() > 220 and color.blue() > 220:
                found_white = True
                break
        self.assertTrue(found_white, "expected the white CCE car mark near the icon center")
        logo = os.path.join(ROOT, "ui", "assets", "cce-logo-transparent.png")
        mark = os.path.join(ROOT, "ui", "assets", "cce-icon-light.png")
        self.assertTrue(os.path.isfile(logo), logo)
        self.assertTrue(os.path.isfile(mark), mark)

    def test_ico_contains_expected_resolutions(self):
        self.assertTrue(os.path.isfile(ICO_PATH), ICO_PATH)
        self.assertGreater(os.path.getsize(ICO_PATH), 1024)
        sizes = _ico_sizes(ICO_PATH)
        self.assertEqual(sorted({w for w, h in sizes}), list(EXPECTED_ICO_SIZES))
        for width, height in sizes:
            self.assertEqual(width, height)
        image = QImage(ICO_PATH)
        self.assertFalse(image.isNull())
        self.assertGreaterEqual(image.width(), 16)
        self.assertTrue(image.hasAlphaChannel() or image.width() >= 16)


class AppIconWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._app = _app()
        apply_app_icon(cls._app)

    def test_windows_app_id_helper_is_safe_off_windows(self):
        self.assertEqual(APP_USER_MODEL_ID, "CarComputerElectric.CarComputerScope")
        if sys.platform != "win32":
            self.assertFalse(apply_windows_app_id())
        else:
            self.assertTrue(apply_windows_app_id())

    def test_helper_loads_icon_and_sets_application_icon(self):
        icon = load_app_icon()
        self.assertFalse(icon.isNull())
        apply_app_icon(self._app)
        self.assertFalse(self._app.windowIcon().isNull())
        self.assertEqual(self._app.desktopFileName(), DESKTOP_FILE_NAME)

    def test_main_and_popout_windows_wear_the_icon(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = QSettings(os.path.join(tmp.name, "scope.ini"), QSettings.Format.IniFormat)
        win = OscilloscopeWindow(settings=settings, user_test_dir=os.path.join(tmp.name, "my_tests"))
        self.addCleanup(win.close)
        win.show()
        self._app.processEvents()
        self.assertFalse(win.windowIcon().isNull())
        apply_window_icon(win)
        self.assertFalse(win.windowIcon().isNull())

        win.hw_cb.setCurrentText("Hantek 1008C (Sim)")
        self._app.processEvents()
        pop = win._pop_out_high_channels()
        self._app.processEvents()
        self.assertTrue(pop.isVisible())
        self.assertFalse(pop.windowIcon().isNull())
        win._close_popout()
        self._app.processEvents()

    def test_linux_desktop_entry_points_at_png_icon(self):
        desktop = os.path.join(ROOT, "packaging", "linux", "CarComputerScope.desktop")
        install = os.path.join(ROOT, "install.sh")
        self.assertTrue(os.path.isfile(desktop))
        with open(desktop, encoding="utf-8") as handle:
            entry = handle.read()
        with open(install, encoding="utf-8") as handle:
            installer = handle.read()
        self.assertIn("Icon=car-computer-scope", entry)
        self.assertIn("StartupWMClass=CarComputerScope", entry)
        self.assertIn("ui/assets/car-computer-scope.png", installer)
        self.assertNotIn("ui/scope_icon.svg", installer)
        self.assertIn("StartupWMClass=CarComputerScope", installer)


if __name__ == "__main__":
    unittest.main()
