import os
import threading
import time
from dataclasses import dataclass

import cv2
import ok.ui.qt.StartController as start_controller_module
import win32con
import win32gui
from ok import Logger, og
from ok.device.capture_methods.bitblt_utils import capture_by_bitblt, clean_up_bitblt
from ok.ui.qt.Communicate import communicate
from ok.util.process import execute, is_admin
from ok.util.window import find_hwnd, get_window_bounds, resize_window, show_title_bar

from src.patches.basic_options import AUTO_DAILY_KEY, LAUNCHER_PATH_KEY
from src.ui.i18n import tr

logger = Logger.get_logger(__name__)

LAUNCHER_BUTTON_TEXT = '启动'
LAUNCHER_BUTTON_REGION = (0.05, 0.83, 0.30, 0.93)

MIN_GAME_WINDOW_SIZE = (1600, 900)


class _ConnectionCancelled(Exception):
    pass


@dataclass(slots=True)
class _Connection:
    auto_daily: bool
    launcher_hwnd: int = 0


class _CaptureContext:
    def __init__(self):
        self.last_hwnd = 0
        self.last_width = 0
        self.last_height = 0
        self.window_dc = None
        self.dc_object = None
        self.compatible_dc = None
        self.bitmap = None


class NikkeStartController(start_controller_module.StartController):
    LAUNCHER_START_TIMEOUT = 60
    LAUNCHER_BUTTON_SEARCH_TIMEOUT = 60
    LAUNCHER_POLL_INTERVAL = 1.0
    LAUNCHER_CLICK_MAX_ATTEMPTS = 3
    LAUNCHER_CLICK_VERIFY_TIMEOUT = 5
    LAUNCHER_SETTLE_SECONDS = 1
    LAUNCHER_STABLE_SECONDS = 1
    LAUNCHER_SIZE_TOLERANCE = 10
    _connecting: _Connection | None = None
    _pending_connection: _Connection | None = None
    _last_game = None
    _cancel_event: threading.Event | None = None
    stage_text = "正在连接游戏"

    def cancel_connection(self):
        if event := self._cancel_event:
            event.set()
            self.stage_text = "正在取消连接"

    def _check_cancelled(self):
        if self._cancel_event and self._cancel_event.is_set():
            raise _ConnectionCancelled

    @staticmethod
    def _has_task(executor):
        return executor.current_task is not None or any(task.enabled for task in executor.onetime_tasks)

    def _do_start(self, task=None, exit_after=False):
        executor = og.executor
        if (task is not None and not isinstance(task, int) and task is not executor.current_task
                and executor.paused and executor.exclusive_owner is None and self._has_task(executor)):
            if exit_after:
                task.exit_after_task = True
            self._mark_task_enabled(task)
            return True
        if task is None and self.start_exe and executor.exclusive_owner is None:
            if not executor.paused:
                return True
            if not self._has_task(executor):
                task = self._auto_daily_task()
                self._connecting = _Connection(auto_daily=task is not None)

        started = False
        self.stage_text = "正在检测游戏窗口"
        self._cancel_event = threading.Event()
        try:
            started = super()._do_start(task, exit_after)
            if started:
                self._last_game = self._current_game()
            return started
        finally:
            self._cancel_event = None
            if not started:
                self._pending_connection = None
            self._connecting = None

    def _auto_daily_task(self):
        if not og.executor.basic_options.get(AUTO_DAILY_KEY, False):
            return None
        game = self._current_game()
        if game is not None and game == self._last_game:
            return None
        from src.tasks.DailyTask import DailyTask
        return og.executor.get_task_by_class(DailyTask)

    @staticmethod
    def _current_game():
        window = getattr(og.device_manager, 'hwnd_window', None)
        game = getattr(window, '_nikke_game', None)
        return getattr(game, 'process', None) or game

    @property
    def _connect_only(self):
        return self._connecting is not None and not self._connecting.auto_daily

    def start_device(self, initial_refresh_done=False):
        try:
            self._check_cancelled()
            return self._connect_device(initial_refresh_done)
        except _ConnectionCancelled:
            communicate.starting_emulator.emit(True, None, 0)
            return False

    def _connect_device(self, initial_refresh_done):
        device = og.device_manager.get_preferred_device()
        logger.info(f'start_device: {device}')
        if device and not device['connected'] and device['device'] == 'windows' and not is_admin():
            communicate.starting_emulator.emit(True,
                                               tr('PC版本需要管理员权限，请以管理员身份重新启动本程序!'), 0)
            communicate.restart_admin.emit()
            return False
        if device and not device['connected']:
            if device['device'] != 'windows':
                return super().start_device(initial_refresh_done=initial_refresh_done)
            if self._game_process_running():
                logger.info('game main process already running, skip launcher')
            else:
                launcher_path = self._get_launcher_path()
                if not launcher_path:
                    communicate.starting_emulator.emit(True,
                                                       tr('未配置启动器路径，可在设置的「启动与连接」中选择，或手动打开游戏。'), 0)
                    return False
                if not self._start_device_via_launcher(device, launcher_path):
                    return False
        self.stage_text = "正在等待游戏窗口就绪"
        self._check_cancelled()
        if not self._wait_until_device_ready(refresh_first=not initial_refresh_done):
            return False
        self._check_cancelled()
        self.stage_text = "正在连接游戏"
        if not self._connect_only:
            self._ensure_min_game_window_size()
            self._check_cancelled()
            self._bring_game_window_to_front()
        self._check_cancelled()
        self._cancel_event = None
        if self._connecting is not None:
            # executor_paused(False) 会排队到 Qt 主线程，可能晚于 _do_start 返回。
            self._pending_connection = self._connecting
        communicate.starting_emulator.emit(True, None, 0)
        return True

    def check_resolution(self):
        return None

    def check_device_error(self):
        self._check_cancelled()
        # 最小化时客户区为零，须在框架 find_hwnd 按尺寸过滤前还原窗口。
        self._restore_game_window()
        if self._connect_only:
            window = getattr(og.device_manager.capture_method, 'hwnd_window', None)
            if window and window.hwnd and not window.pos_valid:
                self._center_without_activation(window)
                if not window.pos_valid:
                    return self.tr("Window is minimized or out of screen, and don't use full-screen exclusive mode!")
        return super().check_device_error()

    @staticmethod
    def _center_without_activation(window):
        width, height = window.window_width, window.window_height
        if width <= 0 or height <= 0 or not window.monitors_bounds:
            return
        left, top, right, bottom = window.monitors_bounds[0]
        flags = win32con.SWP_NOSIZE | win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE
        try:
            win32gui.SetWindowPos(window.hwnd, 0, (left + right - width) // 2, (top + bottom - height) // 2,
                                  0, 0, flags)
            window.do_update_window_size()
        except win32gui.error as e:
            logger.warning(f'center game window failed: {e}')

    def _restore_game_window(self):
        try:
            device = og.device_manager.get_preferred_device()
            if not device or device.get('device') != 'windows':
                return False
            hwnd = self._game_window_hwnd()
            if not hwnd or not win32gui.IsIconic(hwnd):
                return False
            from src.patches.runtime import interaction_requires_foreground
            activate = not self._connect_only and interaction_requires_foreground()
            command = win32con.SW_RESTORE if activate else win32con.SW_SHOWNOACTIVATE
            win32gui.ShowWindow(hwnd, command)
            hwnd_window = getattr(og.device_manager, 'hwnd_window', None)
            if hwnd_window is not None:
                hwnd_window.do_update_window_size()
            logger.info(f'restored minimized game window {hwnd} with command {command}')
            og.device_manager.do_refresh(True)
            return True
        except Exception as e:
            logger.warning(f'restore minimized game window failed: {e}')
            return False

    def _game_window_hwnd(self):
        hwnd_window = getattr(og.device_manager, 'hwnd_window', None)
        hwnd = getattr(hwnd_window, 'hwnd', 0) if hwnd_window is not None else 0
        if hwnd and win32gui.IsWindow(hwnd):
            return hwnd
        from ok.util.window import compare_path_safe, find_all_visible_windows
        exe_names = self._game_exe_names()
        best_hwnd = 0
        best_area = 0
        for candidate, _title, exe_name, exe_full_path in find_all_visible_windows():
            if not any(compare_path_safe(exe_name, name) or compare_path_safe(name, exe_full_path)
                       for name in exe_names):
                continue
            left, top, right, bottom = win32gui.GetWindowRect(candidate)
            area = max(0, right - left) * max(0, bottom - top)
            if area > best_area:
                best_hwnd, best_area = candidate, area
        return best_hwnd

    def _ensure_min_game_window_size(self):
        try:
            capture_method = getattr(og.device_manager, 'capture_method', None)
            hwnd_window = getattr(capture_method, 'hwnd_window', None)
            if hwnd_window is None or not hwnd_window.hwnd:
                logger.warning('game window not attached, skip resize')
                return
            target_width, target_height = MIN_GAME_WINDOW_SIZE
            if hwnd_window.width >= target_width and hwnd_window.height >= target_height:
                logger.info(
                    f'game window {hwnd_window.width}x{hwnd_window.height} already >= {target_width}x{target_height}, skip resize')
                return
            show_title_bar(hwnd_window.hwnd)
            _, _, window_width, window_height, client_width, client_height, _ = get_window_bounds(hwnd_window.hwnd)
            title_height = max(0, window_height - client_height)
            border = max(0, window_width - client_width)
            resize_window(hwnd_window.hwnd, target_width + border, target_height + title_height)
            hwnd_window.do_update_window_size()
            logger.info(
                f'game window resized to {target_width}x{target_height}, now {hwnd_window.width}x{hwnd_window.height}')
        except Exception as e:
            logger.error('ensure min game window size error', e)

    def _bring_game_window_to_front(self):
        from src.patches.runtime import interaction_requires_foreground
        if not interaction_requires_foreground():
            logger.info('interaction supports background click, skip bring game window to front')
            return False
        try:
            hwnd_window = getattr(og.device_manager, 'hwnd_window', None)
            if hwnd_window is None or not getattr(hwnd_window, 'hwnd', 0):
                logger.warning('game window not attached, skip bring to front')
                return False
            if not hwnd_window.bring_to_front():
                logger.warning('hwnd_window.bring_to_front returned False')
                return False
            return True
        except Exception as e:
            logger.warning(f'bring game window to front failed: {e}')
            return False

    def _start_device_via_launcher(self, device, launcher_path):
        self.stage_text = "正在打开启动器"
        exe = self._resolve_launcher_exe(launcher_path)
        if not exe:
            communicate.starting_emulator.emit(True, tr('启动器路径无效，可在设置的「启动与连接」中重新选择。'), 0)
            return False
        self._check_cancelled()
        if not execute(exe, start_method=self.start_method):
            communicate.starting_emulator.emit(True, tr('启动器启动失败，请手动启动游戏!'), 0)
            return False
        if not self._click_launcher_button(os.path.basename(exe)):
            return False
        return True

    def _get_launcher_path(self):
        basic = og.global_config.get_config('Basic Options')
        return str(basic.get(LAUNCHER_PATH_KEY) or '').strip()

    def _launcher_button_text(self):
        return LAUNCHER_BUTTON_TEXT

    def _launcher_button_region(self):
        return LAUNCHER_BUTTON_REGION

    def _resolve_launcher_exe(self, path):
        if not path:
            return None
        if path.lower().endswith('.lnk'):
            try:
                import win32com.client
                shell = win32com.client.Dispatch('WScript.Shell')
                shortcut = shell.CreateShortCut(path)
                target = (shortcut.TargetPath or '').strip()
                if target and os.path.exists(target):
                    logger.info(f'resolved .lnk {path} -> {target}')
                    return target
                logger.error(f'.lnk target not found: {target} from {path}')
                return None
            except Exception as e:
                logger.error(f'resolve .lnk error {path}', e)
                return None
        if os.path.exists(path):
            return path
        logger.error(f'launcher path not exists {path}')
        return None

    def _game_exe_names(self):
        names = self.config.get('windows', {}).get('exe') or ['nikke.exe']
        if isinstance(names, str):
            names = [names]
        return [n for n in names if n]

    def _game_window_found(self):
        try:
            _, hwnd, _, _, _, _, _, _ = find_hwnd(None, self._game_exe_names(), 1, 1)
            return hwnd is not None and hwnd > 0
        except Exception as e:
            logger.error('find game hwnd error', e)
            return False

    def _game_process_running(self):
        exe_names = [n.lower() for n in self._game_exe_names()]
        try:
            import psutil
            for proc in psutil.process_iter(['name']):
                try:
                    name = (proc.info.get('name') or '').lower()
                except (psutil.AccessDenied, psutil.NoSuchProcess):
                    continue
                if name in exe_names:
                    return True
        except Exception as e:
            logger.error('check game process error', e)
            return False
        return False

    def _wait_until_launcher_window(self, exe_name):
        self.stage_text = "正在等待启动器窗口"
        if exe_name.lower() in [n.lower() for n in self._game_exe_names()]:
            logger.info(f'launcher exe {exe_name} is a game exe, skip launcher interaction')
            return 0
        deadline = time.monotonic() + self.LAUNCHER_START_TIMEOUT
        while not self.exit_event.is_set():
            self._check_cancelled()
            if self._game_window_found():
                return 0
            try:
                _, hwnd, full_path, _, _, _, _, _ = find_hwnd(None, [exe_name], 1, 1)
            except Exception as e:
                logger.error('find launcher hwnd error', e)
                hwnd = 0
            if hwnd and hwnd > 0:
                logger.info(f'launcher window found hwnd={hwnd} {full_path}')
                return hwnd
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            communicate.starting_emulator.emit(False, None, int(remaining))
            time.sleep(self.LAUNCHER_POLL_INTERVAL)
        return None

    @staticmethod
    def _size_diff(a, b):
        return max(abs(a[0] - b[0]), abs(a[1] - b[1]))

    def _wait_until_launcher_stable(self, launcher_hwnd):
        self.stage_text = "正在等待启动器加载"
        deadline = time.monotonic() + self.LAUNCHER_START_TIMEOUT
        first_seen = time.monotonic()
        stable_size = None
        stable_since = None
        while not self.exit_event.is_set():
            self._check_cancelled()
            if not win32gui.IsWindow(launcher_hwnd):
                logger.error('launcher window disappeared while waiting to stabilize')
                return False
            self._bring_window_forward(launcher_hwnd)
            rect = win32gui.GetWindowRect(launcher_hwnd)
            size = (rect[2] - rect[0], rect[3] - rect[1])
            now = time.monotonic()
            if size[0] <= 0 or size[1] <= 0:
                stable_size = None
                stable_since = None
            elif stable_size is None or self._size_diff(size, stable_size) > self.LAUNCHER_SIZE_TOLERANCE:
                stable_size = size
                stable_since = now
            elif stable_since is not None and now - stable_since >= self.LAUNCHER_STABLE_SECONDS and now - first_seen >= self.LAUNCHER_SETTLE_SECONDS:
                logger.info(f'launcher window stable {size[0]}x{size[1]}, start ocr')
                return True
            if now > deadline:
                logger.error(f'launcher window not stable within {self.LAUNCHER_START_TIMEOUT}s')
                return False
            communicate.starting_emulator.emit(False, None, int(deadline - now))
            time.sleep(self.LAUNCHER_POLL_INTERVAL)
        return False

    def _click_launcher_button(self, exe_name):
        launcher_hwnd = self._wait_until_launcher_window(exe_name)
        if launcher_hwnd == 0:
            return True
        if launcher_hwnd is None:
            communicate.starting_emulator.emit(True, tr('启动器窗口未找到，请手动启动游戏!'), 0)
            return False
        if not self._wait_until_launcher_stable(launcher_hwnd):
            communicate.starting_emulator.emit(True, tr('启动器界面未加载完成，请手动启动游戏!'), 0)
            return False
        button_text = self._launcher_button_text()
        region = self._launcher_button_region()
        context = _CaptureContext()
        deadline = time.monotonic() + self.LAUNCHER_BUTTON_SEARCH_TIMEOUT
        missing_count = 0
        click_count = 0
        try:
            while not self.exit_event.is_set():
                self._check_cancelled()
                self.stage_text = "正在识别启动按钮"
                if self._game_window_found():
                    return True
                if not win32gui.IsWindow(launcher_hwnd):
                    _, new_hwnd, _, _, _, _, _, _ = find_hwnd(None, [exe_name], 1, 1)
                    if new_hwnd and new_hwnd > 0 and new_hwnd != launcher_hwnd:
                        logger.info(f'launcher window reacquired hwnd={new_hwnd}')
                        launcher_hwnd = new_hwnd
                    else:
                        missing_count += 1
                        if missing_count % 5 == 1:
                            logger.info('launcher window not found, waiting for game window')
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            communicate.starting_emulator.emit(True, tr('启动器已关闭但游戏未启动，请手动启动游戏!'), 0)
                            return False
                        communicate.starting_emulator.emit(False, None, int(remaining))
                        time.sleep(self.LAUNCHER_POLL_INTERVAL)
                        continue
                missing_count = 0
                self._bring_window_forward(launcher_hwnd)
                if click_count < self.LAUNCHER_CLICK_MAX_ATTEMPTS:
                    center = self._capture_and_find_button(context, launcher_hwnd, button_text, region)
                    self._check_cancelled()
                    if center is not None:
                        click_count += 1
                        if not self._click_screen_point(launcher_hwnd, *center):
                            return False
                        if self._launcher_click_effective(launcher_hwnd, context, button_text, region):
                            return True
                        logger.info(
                            f'launcher start button click #{click_count} not effective, re-locate and retry')
                        continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if click_count:
                        communicate.starting_emulator.emit(True, tr('已多次点击启动按钮但游戏未启动，请手动启动游戏!'), 0)
                    else:
                        communicate.starting_emulator.emit(True, tr('启动按钮未找到，请检查是否已经登录以及网络环境'), 0)
                    return False
                communicate.starting_emulator.emit(False, None, int(remaining))
                time.sleep(self.LAUNCHER_POLL_INTERVAL)
        finally:
            clean_up_bitblt(context)
        return False

    def _launcher_click_effective(self, launcher_hwnd, context, button_text, region):
        self.stage_text = "正在等待游戏启动"
        deadline = time.monotonic() + self.LAUNCHER_CLICK_VERIFY_TIMEOUT
        while not self.exit_event.is_set():
            self._check_cancelled()
            if self._game_window_found() or self._game_process_running():
                return True
            if not win32gui.IsWindow(launcher_hwnd):
                return True
            if self._capture_and_find_button(context, launcher_hwnd, button_text, region) is None:
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(self.LAUNCHER_POLL_INTERVAL)
        return True

    def _capture_and_find_button(self, context, launcher_hwnd, button_text, region):
        if not win32gui.IsWindow(launcher_hwnd):
            return None
        try:
            _, _, _, _, client_w, client_h, _ = get_window_bounds(launcher_hwnd)
        except Exception as e:
            logger.error('get launcher window bounds error', e)
            return None
        if not client_w or not client_h:
            return None
        frame = capture_by_bitblt(context, launcher_hwnd, client_w, client_h, 0, 0, True)
        if frame is None:
            return None
        center = self._find_button_center(frame, button_text, region)
        if center is None:
            return None
        rect = win32gui.GetWindowRect(launcher_hwnd)
        return rect[0] + center[0], rect[1] + center[1]

    def _find_button_center(self, frame, button_text, region):
        height, width = frame.shape[:2]
        if region is not None:
            x1 = max(0, int(region[0] * width))
            y1 = max(0, int(region[1] * height))
            x2 = min(width, int(region[2] * width))
            y2 = min(height, int(region[3] * height))
            if x2 > x1 and y2 > y1:
                crop = frame[y1:y2, x1:x2]
                center = self._find_button_in_image(crop, button_text, x1, y1)
                if center is not None:
                    return center
        return self._find_button_in_image(frame, button_text, 0, 0)

    def _find_button_in_image(self, image, button_text, offset_x, offset_y):
        result = self._ocr_frame(image)
        if not result or result[0] is None:
            return None
        best = None
        best_area = 0
        try:
            for i in range(len(result[0])):
                pos = result[0][i][0]
                text = str(result[0][i][1][0])
                if button_text and button_text.lower() not in text.lower():
                    continue
                xs = [p[0] for p in pos]
                ys = [p[1] for p in pos]
                bx = min(xs)
                by = min(ys)
                bw = max(xs) - bx
                bh = max(ys) - by
                area = bw * bh
                if area > best_area:
                    best = (bx + bw / 2, by + bh / 2)
                    best_area = area
        except Exception as e:
            logger.error('parse ocr result error', e)
            return None
        if best is None:
            return None
        return best[0] + offset_x, best[1] + offset_y

    def _ocr_frame(self, frame):
        try:
            if frame is not None and frame.ndim == 3 and frame.shape[2] == 4:
                frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
            return og.executor.ocr_lib('default').ocr(frame)
        except Exception as e:
            logger.error('launcher ocr error', e)
            return None

    def _bring_window_forward(self, hwnd):
        try:
            if not win32gui.IsWindow(hwnd):
                return
            if self._connecting is not None:
                self._connecting.launcher_hwnd = hwnd
            if win32gui.IsIconic(hwnd):
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
            win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except Exception as e:
            logger.warning(f'bring launcher window forward failed: {e}')

    def _click_screen_point(self, launcher_hwnd, screen_x, screen_y):
        self._check_cancelled()
        self._bring_window_forward(launcher_hwnd)
        time.sleep(0.15)
        self._check_cancelled()
        try:
            from pynput import mouse as pynput_mouse
            controller = pynput_mouse.Controller()
            controller.position = (int(screen_x), int(screen_y))
            time.sleep(0.05)
            self._check_cancelled()
            controller.click(pynput_mouse.Button.left)
            logger.info(f'launcher start button clicked at {int(screen_x)},{int(screen_y)}')
            return True
        except _ConnectionCancelled:
            raise
        except Exception as e:
            logger.error('click launcher start button error', e)
            communicate.starting_emulator.emit(True, tr('模拟点击启动器失败: {error}', error=e), 0)
            return False


def _patch_connection_notice():
    from ok.ui.qt.MainWindow import MainWindow

    original = MainWindow.executor_paused

    def executor_paused(self, paused):
        controller = self.app.start_controller
        connection = getattr(controller, '_pending_connection', None)
        if paused or connection is None:
            if self.executor.current_task is None:
                original(self, paused)
            return
        controller._pending_connection = None
        if self.executor.paused or not self.executor.connected():
            return
        self.show_notification(tr('游戏已连接'), tray=True, show_tab='onetime')
        if connection.auto_daily or controller._has_task(self.executor) or self.isMinimized():
            return
        window = self.executor.device_manager.hwnd_window
        try:
            foreground = win32gui.GetForegroundWindow()
            if window and foreground and foreground in (window.hwnd, window.top_hwnd, connection.launcher_hwnd):
                self.bring_to_front()
        except win32gui.error as e:
            logger.warning(f'get foreground window failed: {e}')

    MainWindow.executor_paused = executor_paused


def _patch_connection_dialog():
    import ok.ui.qt.MainWindow as window_module
    from ok.ui.qt.common.design_system import DesignToken
    from ok.ui.qt.widget.StartLoadingDialog import StartLoadingDialog
    from PySide6.QtCore import Qt
    from qfluentwidgets import FluentStyleSheet, PushButton

    class ConnectionDialog(StartLoadingDialog):
        def __init__(self, seconds_left, parent):
            super().__init__(seconds_left, parent)
            FluentStyleSheet.DIALOG.apply(self.widget)
            self.cancel_button = PushButton(tr("取消连接"))
            self.cancel_button.clicked.connect(self.cancel_connection)
            layout = self.widget.layout()
            if layout is not None:
                extra_gap = max(0, DesignToken.SECTION_SPACING - layout.spacing())
                layout.insertSpacing(layout.count() - 1, extra_gap)
                layout.insertWidget(layout.count() - 1, self.cancel_button)

        def cancel_connection(self):
            og.app.start_controller.cancel_connection()
            self.cancel_button.setEnabled(False)
            self.set_seconds_left(self.seconds_left)

        def set_seconds_left(self, seconds_left):
            self.seconds_left = seconds_left
            stage = og.app.start_controller.stage_text
            suffix = "   ·   " + tr("{count} 秒", count=seconds_left) if seconds_left > 0 else ""
            self.loading_label.setText(tr(stage) + suffix)

        def restart_countdown(self, seconds_left):
            super().restart_countdown(seconds_left)
            if hasattr(self, "cancel_button"):
                event = og.app.start_controller._cancel_event
                self.cancel_button.setEnabled(event is not None and not event.is_set())

        def keyPressEvent(self, event):
            if event.key() == Qt.Key_Escape:
                self.cancel_connection()
            else:
                super().keyPressEvent(event)

    window_module.StartLoadingDialog = ConnectionDialog


def apply():
    start_controller_module.StartController = NikkeStartController
    _patch_connection_notice()
    _patch_connection_dialog()
