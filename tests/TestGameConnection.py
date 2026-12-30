import os
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock, current_thread
from types import SimpleNamespace
from unittest.mock import Mock, patch

import ok.util.GlobalConfig as global_config
import pywintypes
import winerror
from ok import OK, og
from ok.core import events, start_controller
from ok.task.task import BaseTask
from ok.task.TaskExecutor import TaskExecutor
from ok.ui.qt.events import QtEventDispatcher
from ok.ui.qt.MainWindow import MainWindow
from ok.ui.qt.settings.GlobalConfigCard import GlobalConfigCard
from ok.ui.qt.start.StartCard import StartCard
from ok.ui.qt.tasks.LabelAndSwitchButton import LabelAndSwitchButton
from ok.ui.qt.tasks.TaskCard import TaskCard
from ok.util.config import Config
from PySide6.QtWidgets import QApplication

from src.config import config
from src.patches import main_window
from src.patches import start_controller as nikke
from src.patches.basic_options import AUTO_DAILY_KEY, LAUNCHER_PATH_KEY
from src.tasks.DailyTask import DailyTask


class TestAdminRestart(unittest.TestCase):
    def setUp(self):
        self.main = Mock()
        self.main.winId.return_value = 123
        self.dialog = self.enterContext(patch.object(main_window, "MessageBox")).return_value
        self.dialog.exec.return_value = True
        self.launch = self.enterContext(patch.object(main_window.shell, "ShellExecuteEx"))
        self.notice = self.enterContext(patch.object(main_window, "show_info_bar"))

    def test_quits_after_elevated_launch_with_quoted_arguments(self):
        self.launch.side_effect = lambda **kwargs: self.main.app.quit.assert_not_called()
        with patch.object(sys, "argv", [r"D:\My Project\main.py", "--name", "a b"]):
            MainWindow.restart_admin(self.main)
        self.launch.assert_called_once()
        args = self.launch.call_args.kwargs
        self.assertEqual(args["lpVerb"], "runas")
        self.assertEqual(args["lpFile"], sys.executable)
        self.assertEqual(args["lpParameters"], r'"D:\My Project\main.py" --name "a b"')
        self.assertEqual(args["lpDirectory"], os.getcwd())
        self.assertTrue(args["fMask"] & main_window.shellcon.SEE_MASK_FLAG_DDEWAIT)
        self.main.app.quit.assert_called_once_with()

    def test_declining_confirmation_skips_elevation(self):
        self.dialog.exec.return_value = False
        MainWindow.restart_admin(self.main)
        self.launch.assert_not_called()
        self.main.app.quit.assert_not_called()

    def test_cancelling_uac_keeps_window_open_without_error(self):
        self.launch.side_effect = pywintypes.error(winerror.ERROR_CANCELLED, "ShellExecuteEx", "cancelled")
        MainWindow.restart_admin(self.main)
        self.launch.assert_called_once()
        self.main.app.quit.assert_not_called()
        self.notice.assert_not_called()

    def test_launch_failure_keeps_window_open_and_reports_error(self):
        self.launch.side_effect = pywintypes.error(winerror.ERROR_ACCESS_DENIED, "ShellExecuteEx", "denied")
        MainWindow.restart_admin(self.main)
        self.main.app.quit.assert_not_called()
        self.notice.assert_called_once_with(
            self.main.window(), "PC版本需要管理员权限，请以管理员身份重新启动本程序!\ndenied (5)", error=True)


class TestGameConnection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.options = {LAUNCHER_PATH_KEY: "nikke_launcher.exe"}
        settings = Mock()
        settings.get_config.return_value = self.options
        self.device = {"device": "windows", "nick": "NIKKE", "connected": True}
        self.window = SimpleNamespace(
            hwnd=123, top_hwnd=123, do_update_window_size=Mock(), _nikke_game=object(),
            pos_valid=True, window_width=1600, window_height=900, monitors_bounds=[(0, 0, 1920, 1080)],
        )
        self.capture = Mock(spec=start_controller.BaseWindowsCaptureMethod, hwnd_window=self.window)
        self.capture.connected.side_effect = lambda: self.device["connected"]
        self.capture.get_frame.return_value = SimpleNamespace(shape=(900, 1600, 3))
        self.manager = SimpleNamespace(
            hwnd_window=self.window, get_preferred_device=lambda: self.device,
            do_refresh=Mock(), capture_method=self.capture, device_connected=self.capture.connected, interaction=None,
        )
        self.exit_event = Event()
        with patch.object(TaskExecutor, "load_tr"), patch.object(start_controller, "Handler"):
            self.executor = TaskExecutor(self.manager, exit_event=self.exit_event, global_config=settings, config={})
            self.controller = start_controller.StartController(config, self.exit_event)
        self.executor.thread = current_thread()
        self.controller.handler.post.side_effect = lambda fn: fn()
        self.other = BaseTask(self.executor, None)
        self.daily = DailyTask(self.executor, None)
        self.executor.onetime_tasks = [self.other, self.daily]
        self.app = SimpleNamespace(start_controller=self.controller, tr=lambda text: text)
        self.main = SimpleNamespace(
            app=self.app, executor=self.executor, tr=self.app.tr, show_notification=Mock(), bring_to_front=Mock(),
            stackedWidget=Mock(), startup_task_tab=Mock(), switchTo=Mock(), isMinimized=lambda: False,
        )
        self.enterContext(patch.multiple(og, executor=self.executor, app=self.app, main_window=self.main,
                                         global_config=settings, device_manager=self.manager))
        self.events = self.enterContext(patch.object(nikke, "communicate"))
        self.enterContext(patch.object(start_controller, "communicate", self.events))
        self.enterContext(patch("ok.task.TaskExecutor.communicate", self.events))
        self.enterContext(patch.object(nikke, "is_admin", return_value=True))
        self.enterContext(patch.object(nikke.time, "sleep", side_effect=AssertionError))
        self.gui = self.enterContext(patch.object(nikke, "win32gui"))
        self.gui.GetForegroundWindow.return_value = 777
        self.gui.IsWindow.return_value = True
        self.gui.IsIconic.return_value = False
        self.front = self.enterContext(patch.object(self.controller, "_bring_game_window_to_front"))
        self.resize = self.enterContext(patch.object(self.controller, "_ensure_min_game_window_size"))
        self.enterContext(patch.object(self.controller, "check_gpu_driver_post_processing"))

    def deliver_start_event(self):
        self.events.executor_paused.emit.assert_called_once_with(False)
        MainWindow.executor_paused(self.main, False)

    def test_connect_only_waits_on_task_page_then_manual_task_takes_focus(self):
        StartCard.clicked()
        self.front.assert_not_called()
        self.resize.assert_not_called()
        self.assertFalse(self.executor.onetime_task_queue)
        self.deliver_start_event()
        self.main.show_notification.assert_called_once_with("游戏已连接", tray=True, show_tab="onetime")
        self.main.bring_to_front.assert_not_called()
        TaskCard.start_clicked(SimpleNamespace(task=self.other, setExpand=Mock()))
        self.front.assert_called_once_with()
        self.resize.assert_called_once_with()
        self.assertEqual([self.other], self.executor.onetime_task_queue)

    def start_app(self):
        self.options["Auto Start Game When App Starts"] = True
        self.app.initialize_overlay = Mock()
        runtime = SimpleNamespace(
            _runtime_start_lock=Lock(), _runtime_started=False, args={}, global_config=og.global_config,
            app=self.app, should_init_task_manager_headless=lambda: False,
        )
        with patch("ok.core.events.communicate", self.events):
            self.assertTrue(OK.start_runtime(runtime))
            self.assertFalse(OK.start_runtime(runtime))

    def test_app_auto_start_uses_same_connection_and_navigates_to_tasks(self):
        self.start_app()
        self.front.assert_not_called()
        self.assertFalse(self.executor.onetime_task_queue)
        self.main.window = Mock()
        self.main.onetime_tab = object()
        self.main.notification_manager = Mock()
        self.main.navigate_tab = lambda tab: MainWindow.navigate_tab(self.main, tab)
        self.main.show_notification = lambda *a, **kw: MainWindow.show_notification(self.main, *a, **kw)
        with patch("ok.ui.qt.util.app.show_info_bar") as show_info:
            self.deliver_start_event()
        self.main.switchTo.assert_called_once_with(self.main.onetime_tab)
        show_info.assert_called_once_with(self.main.window(), "游戏已连接", "", False)
        self.main.notification_manager.notify_system.assert_called_once_with("", "游戏已连接", False, True)

    def test_app_auto_start_with_daily_delivers_one_notice_on_qt_thread(self):
        self.options[AUTO_DAILY_KEY] = True
        self.gui.GetForegroundWindow.return_value = self.window.hwnd
        dispatcher = QtEventDispatcher()
        signal = events.EventSignal("executor_paused")
        signal.connect(lambda paused: MainWindow.executor_paused(self.main, paused))
        self.events.executor_paused = signal
        with patch.object(events, "_dispatcher", dispatcher.dispatch), ThreadPoolExecutor(1) as pool:
            pool.submit(self.start_app).result(timeout=5)
            self.assertEqual([self.daily], self.executor.onetime_task_queue)
            self.main.show_notification.assert_not_called()
            self.qt.processEvents()
        self.main.show_notification.assert_called_once_with("游戏已连接", tray=True, show_tab="onetime")
        self.main.bring_to_front.assert_not_called()

    def test_launcher_returns_to_app_if_game_took_focus(self):
        self.device["connected"] = False
        self.gui.GetForegroundWindow.return_value = self.window.hwnd

        def launch_game(device, path):
            device["connected"] = True
            return True

        with (
            patch.object(self.controller, "_game_process_running", return_value=False),
            patch.object(self.controller, "_start_device_via_launcher", side_effect=launch_game) as launch,
        ):
            self.assertTrue(self.controller.do_start())
        launch.assert_called_once_with(self.device, self.options[LAUNCHER_PATH_KEY])
        self.front.assert_not_called()
        self.deliver_start_event()
        self.main.bring_to_front.assert_called_once_with()
        self.main.show_notification.assert_called_once_with("游戏已连接", tray=True, show_tab="onetime")

    def test_auto_daily_uses_registered_task_once_after_ready(self):
        self.options[AUTO_DAILY_KEY] = True
        self.gui.GetForegroundWindow.return_value = self.window.hwnd
        def capture_frame(**kwargs):
            self.assertFalse(self.daily.enabled)
            return self.capture.get_frame.return_value

        self.capture.get_frame.side_effect = capture_frame
        self.controller.start()
        self.controller.start()
        self.capture.get_frame.assert_called_once()
        self.deliver_start_event()
        self.main.show_notification.assert_called_once_with("游戏已连接", tray=True, show_tab="onetime")
        self.main.bring_to_front.assert_not_called()
        self.assertEqual([self.daily], self.executor.onetime_task_queue)
        self.assertTrue(self.daily.enabled)
        self.assertFalse(self.other.enabled)
        self.front.assert_called_once_with()
        self.manager.do_refresh.assert_called_once_with(True)

    def test_auto_daily_does_not_repeat_on_pause_but_runs_on_new_process(self):
        self.options[AUTO_DAILY_KEY] = True
        self.assertTrue(self.controller.do_start())
        self.deliver_start_event()
        with patch("ok.task.task.communicate", self.events):
            self.daily.disable()
        self.executor.pause()
        self.assertTrue(self.controller.do_start())
        self.assertFalse(self.executor.onetime_task_queue)
        self.executor.pause()
        self.window._nikke_game = object()
        self.assertTrue(self.controller.do_start())
        self.assertEqual([self.daily], self.executor.onetime_task_queue)

    def test_explicit_task_index_zero_wins_over_auto_daily(self):
        self.options[AUTO_DAILY_KEY] = True
        self.assertTrue(self.controller.do_start(0, exit_after=True))
        self.assertEqual([self.other], self.executor.onetime_task_queue)
        self.assertTrue(self.other.exit_after_task)
        self.front.assert_called_once_with()
        self.deliver_start_event()
        self.main.show_notification.assert_called_once_with("Start Success.", tray=False)

    def test_connection_failure_never_enables_daily_or_leaks_notice(self):
        self.options[AUTO_DAILY_KEY] = True
        self.controller.start_timeout = 0
        self.manager.capture_method = None
        self.assertFalse(self.controller.do_start())
        self.assertTrue(self.executor.paused)
        self.assertFalse(self.executor.onetime_task_queue)
        self.events.executor_paused.emit.assert_not_called()
        self.front.assert_not_called()
        self.manager.capture_method = self.capture
        self.assertTrue(self.controller.do_start(self.other))
        self.deliver_start_event()
        self.main.show_notification.assert_called_once_with("Start Success.", tray=False)

    def test_resume_existing_task_does_not_add_daily(self):
        self.options[AUTO_DAILY_KEY] = True
        self.other._enabled = self.other.running = True
        self.executor.current_task = self.other
        self.assertTrue(self.controller.do_start())
        self.assertFalse(self.daily.enabled)
        self.assertFalse(self.executor.onetime_task_queue)
        self.front.assert_called_once_with()

    def test_queue_while_paused_does_not_resume_or_reconnect(self):
        self.executor.paused = True
        self.other._enabled = self.other.running = True
        self.executor.current_task = self.other
        self.assertTrue(self.controller.do_start(self.daily))
        self.assertEqual([self.daily], self.executor.onetime_task_queue)
        self.assertTrue(self.executor.paused)
        self.assertIs(self.other, self.executor.current_task)
        self.manager.do_refresh.assert_not_called()
        self.events.executor_paused.emit.assert_not_called()

    def test_adding_to_paused_queue_after_disconnect_waits_for_resume(self):
        self.options[AUTO_DAILY_KEY] = True
        self.executor.paused = True
        self.device["connected"] = False
        self.other._enabled = True
        self.executor.enqueue_onetime_task(self.other)
        with patch.object(self.controller, "start_device", return_value=False) as connect:
            self.assertTrue(self.controller.do_start(self.daily))
        self.assertIsNone(self.executor.current_task)
        self.assertTrue(self.executor.paused)
        self.assertEqual([self.other, self.daily], self.executor.onetime_task_queue)
        self.manager.do_refresh.assert_not_called()
        connect.assert_not_called()
        self.events.executor_paused.emit.assert_not_called()

    def test_cancel_connection_never_enqueues_daily_and_next_start_works(self):
        self.options[AUTO_DAILY_KEY] = True
        self.manager.do_refresh.side_effect = lambda *_: self.controller.cancel_connection()
        self.assertFalse(self.controller.do_start())
        self.events.starting_emulator.emit.assert_called_with(True, None, 0)
        self.assertFalse(self.exit_event.is_set())
        self.assertFalse(self.executor.onetime_task_queue)
        self.assertFalse(self.daily.enabled)
        self.front.assert_not_called()
        self.manager.do_refresh.side_effect = None
        self.assertTrue(self.controller.do_start())
        self.assertEqual([self.daily], self.executor.onetime_task_queue)

    def test_cancel_after_launcher_recognition_prevents_click(self):
        self.options[LAUNCHER_PATH_KEY] = "launcher.exe"
        self.device["connected"] = False
        self.enterContext(patch.object(self.controller, "_game_process_running", return_value=False))
        self.enterContext(patch.object(self.controller, "_resolve_launcher_exe", return_value="launcher.exe"))
        self.enterContext(patch.object(nikke, "execute", return_value=True))
        self.enterContext(patch.object(self.controller, "_wait_until_launcher_window", return_value=123))
        self.enterContext(patch.object(self.controller, "_wait_until_launcher_stable", return_value=True))
        self.enterContext(patch.object(self.controller, "_game_window_found", return_value=False))
        self.enterContext(patch.object(self.controller, "_bring_window_forward"))
        clean = self.enterContext(patch.object(nikke, "clean_up_bitblt"))
        click = self.enterContext(patch.object(self.controller, "_click_screen_point"))

        def cancel(*_):
            self.controller.cancel_connection()
            return 20, 10

        with patch.object(self.controller, "_capture_and_find_button", side_effect=cancel):
            self.assertFalse(self.controller.do_start(self.daily))
        click.assert_not_called()
        clean.assert_called_once()
        self.assertFalse(self.daily.enabled)
        self.events.starting_emulator.emit.assert_called_with(True, None, 0)

    def test_restore_minimized_game_without_activation_when_connecting(self):
        self.gui.IsIconic.return_value = True
        self.assertTrue(self.controller.do_start())
        self.gui.ShowWindow.assert_called_once_with(self.window.hwnd, nikke.win32con.SW_SHOWNOACTIVATE)
        self.front.assert_not_called()

    def test_offscreen_window_is_centered_without_activation(self):
        self.window.pos_valid = False
        self.window.do_update_window_size.side_effect = lambda: setattr(self.window, "pos_valid", True)
        with patch("ok.util.window.resize_window") as resize:
            self.assertTrue(self.controller.do_start())
        resize.assert_not_called()
        flags = nikke.win32con.SWP_NOACTIVATE | nikke.win32con.SWP_NOZORDER | nikke.win32con.SWP_NOSIZE
        self.gui.SetWindowPos.assert_called_once_with(123, 0, 160, 90, 0, 0, flags)
        self.front.assert_not_called()
        self.capture.get_frame.assert_called_once()

    def test_late_connection_notice_does_not_steal_focus_from_task(self):
        self.gui.GetForegroundWindow.return_value = self.window.hwnd
        self.assertTrue(self.controller.do_start())
        TaskCard.start_clicked(SimpleNamespace(task=self.daily, setExpand=Mock()))
        self.deliver_start_event()
        self.assertEqual([self.daily], self.executor.onetime_task_queue)
        self.main.bring_to_front.assert_not_called()

    def test_disconnected_before_ui_event_skips_success_notice(self):
        self.assertTrue(self.controller.do_start())
        self.device["connected"] = False
        self.deliver_start_event()
        self.main.show_notification.assert_not_called()
        self.main.bring_to_front.assert_not_called()

    def test_basic_options_default_to_manual_task_selection(self):
        options = global_config.create_basic_options()
        self.assertIs(options.default_config[AUTO_DAILY_KEY], False)
        self.assertIn(AUTO_DAILY_KEY, options.config_description)
        self.assertFalse((options.config_type or {}).get(AUTO_DAILY_KEY, {}).get("hidden"))

    def test_switch_migrates_existing_settings_and_persists_selection(self):
        options = global_config.create_basic_options()
        Path("dev_tools").mkdir(exist_ok=True)
        with TemporaryDirectory(dir="dev_tools") as folder:
            Config(options.name, self.options, folder=folder)
            registry = global_config.GlobalConfig([])
            with patch.object(global_config, "Config", side_effect=lambda *a, **kw: Config(*a, folder=folder, **kw)):
                settings = global_config.register_basic_options(registry)
            self.assertIs(settings, registry.get_config(global_config.basic_options))
            card = GlobalConfigCard(settings, registry.config_options[options.name])
            self.addCleanup(card.deleteLater)
            switch = card.config_widget_by_key[AUTO_DAILY_KEY]
            self.assertIsInstance(switch, LabelAndSwitchButton)
            self.assertFalse(switch.switch_button.isChecked())
            switch.switch_button.setChecked(True)
            saved = Config(options.name, options.default_config, folder=folder)
            self.assertIs(saved[AUTO_DAILY_KEY], True)
            self.assertEqual(self.options[LAUNCHER_PATH_KEY], saved[LAUNCHER_PATH_KEY])
            self.assertIs(saved["Auto Start Game When App Starts"], False)
