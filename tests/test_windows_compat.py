"""Windows launch, USB backend, and path helpers. Safe to run on Linux."""

import inspect
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "ui"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from guided_tests import USER_TEST_DIR, user_config_dir  # noqa: E402
from hantek1008c.calibration import default_cal_path  # noqa: E402
from hantek1008c import usb_link  # noqa: E402
from stm32_backend import STM32Worker  # noqa: E402
import usb_support  # noqa: E402
import vto_stream  # noqa: E402


class WindowsPathTests(unittest.TestCase):
    def test_linux_user_dirs_stay_under_home_config(self):
        if os.name == "nt":
            self.skipTest("Linux path check")
        self.assertTrue(user_config_dir().endswith(os.path.join(".config", "micsig-scope")))
        self.assertTrue(USER_TEST_DIR.endswith(os.path.join(".config", "micsig-scope", "my_tests")))
        self.assertTrue(default_cal_path().endswith(os.path.join(".config", "micsig-scope", "hantek1008c-cal.json")))

    def test_windows_user_dirs_use_appdata(self):
        import guided_tests
        import hantek1008c.calibration as calibration

        with mock.patch.object(guided_tests.os, "name", "nt"), mock.patch.object(
            calibration.os, "name", "nt"
        ), mock.patch.dict(os.environ, {"APPDATA": r"C:\Users\scope\AppData\Roaming"}):
            self.assertEqual(
                guided_tests.user_config_dir(),
                os.path.join(r"C:\Users\scope\AppData\Roaming", "micsig-scope"),
            )
            self.assertEqual(
                calibration.default_cal_path(),
                os.path.join(r"C:\Users\scope\AppData\Roaming", "micsig-scope", "hantek1008c-cal.json"),
            )


class WindowsUsbAndLaunchTests(unittest.TestCase):
    def test_usb_support_looks_beside_prefix_bin(self):
        src = inspect.getsource(usb_support.libusb_candidates)
        self.assertIn("prefix", src)
        self.assertIn("libusb-1.0.dll", src)

    def test_hantek_usb_link_uses_libusb_backend_helper(self):
        src = inspect.getsource(usb_link)
        self.assertIn("get_libusb_backend", src)
        self.assertIn("0783:5725", src)
        self.assertIn("Zadig", src)
        self.assertIn("WinUSB", src)

    def test_vto_stream_windows_dll_names(self):
        src = inspect.getsource(vto_stream._load_libs)
        self.assertIn("libsigrok-4.dll", src)
        self.assertIn("libglib-2.0-0.dll", src)
        self.assertIn("SIGROK_FIRMWARE_DIR", src)

    def test_stm32_windows_port_lookup_uses_pyserial(self):
        src = inspect.getsource(STM32Worker._find_port)
        self.assertIn("list_ports", src)
        self.assertIn("/dev/ttyACM*", src)

    def test_windows_launcher_and_quickstart_exist(self):
        bat = os.path.join(ROOT, "packaging", "windows", "Launch_CarComputerScope.bat")
        txt = os.path.join(ROOT, "packaging", "windows", "WINDOWS_QUICKSTART.txt")
        shortcut = os.path.join(ROOT, "packaging", "windows", "Create_Desktop_Shortcut.bat")
        shortcut_ps1 = os.path.join(ROOT, "packaging", "windows", "Create_Desktop_Shortcut.ps1")
        self.assertTrue(os.path.isfile(bat))
        self.assertTrue(os.path.isfile(txt))
        self.assertTrue(os.path.isfile(shortcut))
        self.assertTrue(os.path.isfile(shortcut_ps1))
        with open(bat, encoding="utf-8") as handle:
            launcher = handle.read()
        with open(txt, encoding="utf-8") as handle:
            notes = handle.read()
        with open(shortcut, encoding="utf-8") as handle:
            shortcut_bat = handle.read()
        with open(shortcut_ps1, encoding="utf-8") as handle:
            shortcut_ps = handle.read()
        self.assertIn(r"python\python.exe", launcher)
        self.assertIn("SIGROK_FIRMWARE_DIR", launcher)
        self.assertIn("04B4:1004", notes)
        self.assertIn("0783:5725", notes)
        self.assertIn("Zadig", notes)
        self.assertIn("WinUSB", notes)
        self.assertIn("Hantek 1008C (Sim)", notes)
        self.assertIn("Create_Desktop_Shortcut.bat", notes)
        self.assertIn("car-computer-scope.ico", notes)
        self.assertIn("car-computer-scope.ico", shortcut_bat)
        self.assertIn("IconLocation", shortcut_ps)
        self.assertIn("Car Computer Scope.lnk", shortcut_ps)


if __name__ == "__main__":
    unittest.main()
