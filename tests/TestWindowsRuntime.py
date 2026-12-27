import sys
import unittest
from copy import deepcopy
from threading import Event, current_thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psutil
from ok import og
from ok.device.capture_methods import hwnd_window
from ok.device.capture_methods.base import BaseWindowsCaptureMethod
from ok.task.exceptions import TaskDisabledException
from ok.task.task import BaseTask
from ok.task.TaskExecutor import TaskExecutor
from ok.ui.qt.start.StartCard import StartCard

from src.config import config
from src.patches import runtime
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


class TestGameExit(unittest.TestCase):
    def setUp(self):
        self.device = {"device": "windows", "connected": True, "full_path": "nikke.exe"}
        self.manager = SimpleNamespace(config={}, get_preferred_device=lambda: self.device,
                                       capture_method=None, interaction=Mock(spec=SyntheticTouch))
        self.options = {}
        settings = Mock()
        settings.get_config.return_value = Mock(get=self.options.get)
        self.exit_event = Event()
        self.events = self.enterContext(patch.object(hwnd_window, "communicate"))
        self.enterContext(patch.object(hwnd_window, "alert_info"))
        self.enterContext(patch("ok.task.TaskExecutor.communicate", self.events))
        self.enterContext(patch("ok.task.task.communicate", self.events))
        self.enterContext(patch("ok.core.events.communicate", self.events))
        self.enterContext(patch("ok.ui.qt.Communicate.communicate", self.events))
        self.enterContext(patch.object(hwnd_window, "get_monitors_bounds", return_value=[(0, 0, 2560, 1440)]))
        self.bounds = self.enterContext(patch.object(hwnd_window, "get_window_bounds"))
        self.bounds.return_value = (0, 0, 1920, 1080, 1920, 1080, 1)
        self.find = self.enterContext(patch.object(hwnd_window, "find_hwnd"))
        self.gui = self.enterContext(patch.object(hwnd_window, "win32gui"))
        self.foreground = self.enterContext(patch.object(hwnd_window, "is_foreground_window"))
        self.owner = self.enterContext(patch("win32process.GetWindowThreadProcessId", return_value=(1, 42)))
        self.lookup = self.enterContext(patch("psutil.Process"))
        self.process = self.lookup.return_value
        self.process.is_running.return_value = True
        self.attach(18)
        with patch("threading.Thread.start"), patch.object(TaskExecutor, "load_tr"):
            self.window = hwnd_window.HwndWindow(self.exit_event, None, config["windows"]["exe"],
                                                  global_config=settings, device_manager=self.manager)
            self.manager.hwnd_window = self.window
            self.manager.capture_method = BaseWindowsCaptureMethod(self.window)
            self.close_capture = self.enterContext(patch.object(self.manager.capture_method, "close"))
            self.executor = TaskExecutor(self.manager, exit_event=self.exit_event, global_config=settings, config={})
        self.executor.thread = current_thread()
        self.executor.paused = False
        self.enterContext(patch.object(og, "device_manager", self.manager))
        self.enterContext(patch.object(og, "executor", self.executor))
        self.enterContext(patch.object(runtime, "_FOCUS_GUARD", runtime._FocusGuard()))
        self.enterContext(patch.object(runtime, "_FOCUS_GUARD_REGISTERED", False))
        self.window.do_update_window_size()
        self.events.reset_mock()

    def attach(self, hwnd):
        self.find.return_value = ("NIKKE", hwnd, "nikke.exe", 0, 0, 1920, 1080, [])
        self.gui.IsWindow.return_value = True
        self.foreground.return_value = True

    def close_window(self, process_running=False):
        self.find.return_value = (None, 0, None, 0, 0, 0, 0, [])
        self.gui.IsWindow.return_value = False
        self.process.is_running.return_value = process_running
        self.window.do_update_window_size()

    def start_task(self):
        task = BaseTask(self.executor, None)
        task._enabled = task.running = True
        self.executor.onetime_tasks.append(task)
        self.executor.current_task = task
        runtime._ensure_focus_guard_registered()
        return task

    def test_idle_game_exit_returns_to_start_game_once(self):
        self.foreground.return_value = False
        self.window.do_update_window_size()
        self.assertFalse(self.executor.paused)
        self.owner.assert_called_once_with(18)
        self.lookup.assert_called_once_with(42)
        self.close_window()
        self.window.do_update_window_size()
        self.assertFalse(self.device["connected"])
        self.assertFalse(self.executor.connected())
        self.assertTrue(self.executor.paused)
        self.events.executor_paused.emit.assert_called_once_with(True)
        self.close_capture.assert_called_once_with()
        self.events.quit.emit.assert_not_called()
        self.assertFalse(self.exit_event.is_set())
        card = Mock(basic_options={}, tr=lambda text: text)
        StartCard.update_status(card)
        card.start_button.setText.assert_called_once_with("Start Game")

    def test_exit_stops_current_task_and_preserves_queue(self):
        task = self.start_task()
        task._paused = True
        queued = BaseTask(self.executor, None)
        queued._enabled = True
        self.executor.onetime_tasks.append(queued)
        self.executor.enqueue_onetime_task(queued)
        self.close_window()
        self.assertFalse(task.enabled)
        self.assertFalse(task.paused)
        with self.assertRaises(TaskDisabledException):
            self.executor.check_enabled(check_pause=False)
        self.assertTrue(self.executor.paused)
        self.assertTrue(queued.enabled)
        self.assertEqual([queued], self.executor.onetime_task_queue)
        self.events.notification.emit.assert_called_once_with("Game Exited", None, True, True, None, None, None)

    def test_exit_after_focus_pause_does_not_resume_on_relaunch(self):
        task = self.start_task()
        self.foreground.return_value = False
        self.window.do_update_window_size()
        self.assertTrue(self.executor.paused)
        self.close_window()
        self.assertFalse(task.enabled)
        self.lookup.return_value = Mock()
        self.attach(27)
        self.window.do_update_window_size()
        self.assertTrue(self.device["connected"])
        self.assertTrue(self.executor.paused)
        self.events.executor_paused.emit.assert_called_once_with(True)

    def test_refresh_can_clear_handle_before_exit_is_reported(self):
        self.window.hwnd = 0
        self.close_window()
        self.assertFalse(self.window.exists)
        self.assertFalse(self.device["connected"])
        self.events.adb_devices.emit.assert_called_once_with(True)
        self.events.window.emit.assert_called_once_with(False, 0, 0, 0, 0, 0, 0, 1)
        self.assertTrue(self.executor.paused)

    def test_stale_window_cannot_keep_exited_process_connected(self):
        self.process.is_running.return_value = False
        self.window.do_update_window_size()
        self.assertFalse(self.window.hwnd)
        self.assertFalse(self.window.top_hwnd)
        self.assertFalse(self.device["connected"])
        self.assertFalse(self.executor.connected())
        self.assertTrue(self.executor.paused)

    def test_process_access_denied_falls_back_to_window_lifetime(self):
        self.process.is_running.side_effect = psutil.AccessDenied(42)
        self.foreground.return_value = False
        self.window.do_update_window_size()
        self.assertFalse(self.executor.paused)
        self.close_window()
        self.assertTrue(self.executor.paused)
        self.close_capture.assert_called_once_with()

    def test_replacement_process_does_not_inherit_task_between_polls(self):
        task = self.start_task()
        self.foreground.return_value = False
        self.window.do_update_window_size()
        self.process.is_running.return_value = False
        self.lookup.return_value = Mock()
        self.attach(27)
        self.window.do_update_window_size()
        self.assertTrue(self.device["connected"])
        self.assertFalse(task.enabled)
        self.assertTrue(self.executor.paused)
        self.events.executor_paused.emit.assert_called_once_with(True)
        self.close_capture.assert_not_called()

    def test_waits_for_process_exit_if_window_disappears_first(self):
        self.close_window(process_running=True)
        self.assertFalse(self.executor.paused)
        self.process.is_running.return_value = False
        self.window.do_update_window_size()
        self.assertTrue(self.executor.paused)

    def test_switching_focus_resumes_same_task(self):
        task = self.start_task()
        self.foreground.return_value = False
        self.window.do_update_window_size()
        self.assertTrue(self.executor.paused)
        self.foreground.return_value = True
        self.window.do_update_window_size()
        self.assertFalse(self.executor.paused)
        self.assertTrue(task.enabled)
        self.close_capture.assert_not_called()

    def test_manual_pause_survives_focus_change_without_another_notice(self):
        task = self.start_task()
        task._paused = True
        self.foreground.return_value = False
        self.window.do_update_window_size()
        self.assertFalse(runtime._FOCUS_GUARD.paused_for(task))
        self.foreground.return_value = True
        self.window.do_update_window_size()
        self.assertTrue(task.paused)
        self.events.executor_paused.emit.assert_not_called()
        self.events.notification.emit.assert_not_called()

    def test_resume_from_app_waits_for_game_focus(self):
        task = self.start_task()
        task._paused = True
        self.foreground.return_value = False
        self.window.do_update_window_size()
        runtime._FOCUS_GUARD.resume(task)
        self.assertFalse(task.paused)
        self.assertTrue(runtime._FOCUS_GUARD.paused_for(task))
        self.assertTrue(self.executor.paused)
        self.foreground.return_value = True
        self.window.do_update_window_size()
        self.assertFalse(self.executor.paused)
        self.assertFalse(runtime._FOCUS_GUARD.paused_for(task))
        self.events.notification.emit.assert_not_called()

    def test_minimized_window_filtered_out_of_search_keeps_connection(self):
        task = self.start_task()
        self.find.return_value = (None, 0, None, 0, 0, 0, 0, [])
        self.bounds.return_value = (-32000, -32000, 0, 0, 0, 0, 1)
        self.foreground.return_value = False
        self.window.do_update_window_size()
        self.assertTrue(self.executor.paused)
        self.assertTrue(self.device["connected"])
        self.assertTrue(self.executor.connected())
        self.assertTrue(task.enabled)
        self.close_capture.assert_not_called()

    def test_same_process_can_recreate_window_and_resume(self):
        task = self.start_task()
        self.close_window(process_running=True)
        self.attach(27)
        self.window.do_update_window_size()
        self.assertFalse(self.executor.paused)
        self.assertTrue(self.executor.connected())
        self.assertTrue(task.enabled)
        self.close_capture.assert_not_called()

    def test_exit_app_option_still_quits_once(self):
        self.options["Exit App when Game Exits"] = True
        self.close_window()
        self.events.executor_paused.emit.assert_called_once_with(True)
        self.events.quit.emit.assert_called_once_with()

    def test_shutdown_leaves_capture_cleanup_to_device_manager(self):
        self.exit_event.set()
        self.close_window()
        self.close_capture.assert_not_called()
        self.events.executor_paused.emit.assert_not_called()
