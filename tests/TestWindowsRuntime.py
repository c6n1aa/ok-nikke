import sys
import unittest
from copy import deepcopy
from threading import Event
from unittest.mock import Mock, patch

from src.config import config
from src.win_input import SyntheticTouch


class TestWindowsRuntime(unittest.TestCase):
    def test_windows_refresh_does_not_need_adb(self):
        with patch.dict(sys.modules, {"adbutils": None}):
            from ok.device.DeviceManager import DeviceManager

            window = ("NIKKE", 18, "", 0, 0, 1920, 1080, [])
            with (
                patch("ok.device.DeviceManager.Config", side_effect=lambda _, values: values),
                patch("ok.device.DeviceManager.Handler"),
                patch("ok.device.DeviceManager.HwndWindow"),
                patch("ok.device.DeviceManager.find_hwnd", return_value=window),
                patch("ok.device.DeviceManager.communicate"),
                patch.object(DeviceManager, "ensure_hwnd"),
                patch.object(DeviceManager, "use_windows_capture") as select_capture,
            ):
                manager = DeviceManager(deepcopy(config), exit_event=Event())
                self.assertIsNone(manager.adb_capture_config)
                self.assertIs(manager.win_interaction_class, SyntheticTouch)
                manager.config["preferred"] = "pc_18"
                manager.interaction = Mock(spec=SyntheticTouch)
                manager.capture_method = Mock()
                manager.capture_method.connected.return_value = True
                manager.do_refresh()
                select_capture.assert_called_once()
                preferred = manager.get_preferred_device()
                if preferred is None:
                    self.fail("没有找到 Windows 设备")
                self.assertEqual("windows", preferred["device"])
                self.assertIs(manager.interaction.capture, manager.capture_method)
                self.assertIsNone(manager._adb)
