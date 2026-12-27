import psutil
import win32process
from ok import Logger

from src.ui.i18n import tr

logger = Logger.get_logger(__name__)


def _patch_openvino_telemetry():
    try:
        from openvino_telemetry.backend import backend_ga, backend_ga4  # pyright: ignore[reportMissingImports]
    except ImportError:
        return

    try:
        def _noop_send(request_data):
            pass

        backend_ga4._send_func = _noop_send

        def _ga_send_noop(self, message):
            pass

        backend_ga.GABackend.send = _ga_send_noop
        logger.info('openvino telemetry disabled to avoid network hang on exit')
    except Exception as e:
        logger.warning(f'disable openvino telemetry failed: {e}')


class _FocusGuard:
    def __init__(self):
        self._paused_task = None
        self._was_paused = False

    def paused_for(self, task):
        return task is not None and self._paused_task is task and not self._was_paused

    def resume(self, task):
        if self._paused_task is task:
            # 游戏仍在后台时，先把手动暂停交给焦点守卫。task.unpause() 会立即启动执行器。
            task.executor.pause()
            task._paused = False
            self._was_paused = False
            if self._paused_task is task:
                return
        if task.enabled:
            task.unpause()

    def on_visible(self, visible):
        try:
            from ok import og
            from ok.task.task import TriggerTask
            executor = og.executor
            task = executor.current_task
            window = executor.device_manager.hwnd_window
            game = getattr(window, '_nikke_game', None)
            if game and game.exited(window.hwnd):
                self.release(None)
                return
            if task is None or isinstance(task, TriggerTask) or not interaction_requires_foreground():
                self.release(task)
                return
            if not visible:
                if self._paused_task is not task:
                    self._was_paused = executor.paused or getattr(task, "paused", False) is True
                    self._paused_task = task
                    if self._was_paused:
                        return
                    executor.pause()
                    logger.info(f'游戏窗口失去焦点，任务已暂停: {getattr(task, "name", task)}')
                    from ok.ui.qt.Communicate import communicate
                    communicate.notification.emit(tr('游戏窗口失去焦点，任务已暂停，切回游戏窗口后自动继续。'),
                                                  None, False, True, None, None, None)
            else:
                if self._paused_task is task:
                    self._paused_task = None
                    if not self._was_paused and getattr(task, "paused", False) is not True:
                        executor.reset_scene(check_enabled=False)
                        executor.start()
                        logger.info('游戏窗口回到前台，任务恢复执行。')
        except Exception as e:
            logger.warning(f'focus guard on_visible failed: {e}')

    def release(self, task):
        paused_task, was_paused = self._paused_task, self._was_paused
        self._paused_task = None
        self._was_paused = False
        if paused_task is None or was_paused or paused_task is not task:
            return
        try:
            from ok import og
            executor = og.executor
            if not executor.paused:
                return
            executor.reset_scene(check_enabled=False)
            executor.start()
            logger.info('失焦暂停已解除，任务继续执行。')
        except Exception as e:
            logger.warning(f'focus guard release failed: {e}')


_FOCUS_GUARD = _FocusGuard()
_FOCUS_GUARD_REGISTERED = False


def _ensure_focus_guard_registered():
    global _FOCUS_GUARD_REGISTERED
    if _FOCUS_GUARD_REGISTERED:
        return
    try:
        from ok import og
        hwnd_window = getattr(og.executor.device_manager, 'hwnd_window', None)
        if hwnd_window is None:
            return
        monitors = getattr(hwnd_window, 'visible_monitors', None)
        if monitors is None or _FOCUS_GUARD in monitors:
            return
        monitors.append(_FOCUS_GUARD)
        _FOCUS_GUARD_REGISTERED = True
        logger.info('focus guard registered to hwnd_window.visible_monitors')
    except Exception as e:
        logger.warning(f'register focus guard failed: {e}')


def _patch_executor_focus_guard():
    from ok.task.task import TriggerTask
    from ok.task.TaskExecutor import TaskExecutor

    original_next_frame = TaskExecutor.next_frame

    def next_frame(self, time_out=6):
        try:
            if self.current_task is not None and not isinstance(self.current_task, TriggerTask):
                _ensure_focus_guard_registered()
        except Exception:
            pass
        return original_next_frame(self, time_out=time_out)

    TaskExecutor.next_frame = next_frame
    logger.info('patched TaskExecutor.next_frame to pause on game window unfocus')


class _GameProcess:
    def __init__(self, hwnd):
        self.hwnd = hwnd
        try:
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            self.process = psutil.Process(pid) if pid else None
        except (win32process.error, psutil.Error):
            self.process = None

    def exited(self, hwnd):
        if self.process is not None:
            try:
                return not self.process.is_running()
            except psutil.NoSuchProcess:
                return True
            except psutil.AccessDenied:
                pass
        return not hwnd


def _disconnect_game(window, previous):
    from ok.core.events import communicate

    manager = window.device_manager
    device = manager.get_preferred_device()
    if getattr(manager, 'hwnd_window', None) is not window or (device and device.get('device') != 'windows'):
        return
    _FOCUS_GUARD.release(None)
    if not window.hwnd or window.hwnd == previous:
        window.hwnd = window.top_hwnd = 0
        window.hwnds = []
        window.exists = window.visible = window.pos_valid = False
        if device and device.get('connected'):
            device['connected'] = False
            communicate.adb_devices.emit(True)
            communicate.window.emit(False, 0, 0, 0, 0, 0, 0, window.scaling)
    executor = manager.executor
    if executor is not None:
        executor.pause()
        task = executor.current_task
        if task is not None and task in executor.onetime_tasks and task.enabled:
            # stop_current_task() 会通过 task.unpause() 重新启动执行器。
            task._paused = False
            task.disable()
    if not window.hwnd and manager.capture_method is not None:
        manager.capture_method.close()
    logger.info('游戏主进程已退出，已断开连接。')


def _check_game_exit(window):
    if window.app_exit_event.is_set():
        return
    game = getattr(window, '_nikke_game', None)
    if game and game.exited(window.hwnd):
        if window._nikke_game is not game:
            return
        window._nikke_game = None
        _disconnect_game(window, game.hwnd)
    if window.hwnd and window.exists and (game is None or window.hwnd != game.hwnd):
        window._nikke_game = _GameProcess(window.hwnd)


def _patch_game_exit():
    from ok.device.capture_methods.hwnd_window import HwndWindow

    original_update = HwndWindow.do_update_window_size

    def do_update_window_size(self):
        original_update(self)
        try:
            _check_game_exit(self)
        except Exception as e:
            logger.warning(f'check game exit failed: {e}')

    HwndWindow.do_update_window_size = do_update_window_size


def interaction_requires_foreground(interaction=None):
    try:
        if interaction is None:
            from ok import og
            interaction = getattr(og.device_manager, 'interaction', None)
            if interaction is None:
                interaction = getattr(og.device_manager, 'win_interaction_class', None)
        if interaction is None:
            return True
        interaction_type = interaction if isinstance(interaction, type) else type(interaction)
        from src.win_input import SyntheticTouch
        if issubclass(interaction_type, SyntheticTouch):
            return True
        from ok.device.interaction_methods import (
            ForegroundPostMessageInteraction,
            GenshinInteraction,
            PostMessageInteraction,
            PyDirectInteraction,
            PynputInteraction,
        )
        if issubclass(interaction_type, (PynputInteraction, PyDirectInteraction, ForegroundPostMessageInteraction)):
            return True
        if issubclass(interaction_type, (PostMessageInteraction, GenshinInteraction)):
            return False
        return True
    except Exception as e:
        logger.warning(f'resolve interaction mode failed: {e}')
        return True


def _patch_device_set_interaction():
    # 暂停时执行器不再取帧，切换为后台交互后等不到 on_visible 回调。
    from ok.device.DeviceManager import DeviceManager

    original_set_interaction = DeviceManager.set_interaction

    def set_interaction(self, interaction):
        result = original_set_interaction(self, interaction)
        try:
            if not interaction_requires_foreground(getattr(self, 'win_interaction_class', None)):
                from ok import og
                executor = getattr(og, 'executor', None)
                if executor is not None:
                    _FOCUS_GUARD.release(executor.current_task)
        except Exception as e:
            logger.warning(f'release focus pause after interaction change failed: {e}')
        return result

    DeviceManager.set_interaction = set_interaction
    logger.info('patched DeviceManager.set_interaction to release focus pause on interaction change')


_OCR_INIT_JOIN_TIMEOUT = 120


def _join_ocr_init_thread(executor=None):
    if executor is None:
        from ok import og
        executor = getattr(og, 'executor', None)
    if executor is None:
        return
    thread = getattr(executor, "_ocr_init_thread", None)
    if thread is None or not thread.is_alive():
        return
    logger.info("waiting for DefaultOCRInit thread before shutdown")
    thread.join(_OCR_INIT_JOIN_TIMEOUT)
    if thread.is_alive():
        logger.warning(f"DefaultOCRInit still running after {_OCR_INIT_JOIN_TIMEOUT}s; "
                       "interpreter shutdown may hang on the import lock")


def _patch_executor_ocr_init_join():
    from ok.task.TaskExecutor import TaskExecutor

    original_destroy = TaskExecutor.destroy

    def destroy_with_ocr_join(self):
        original_destroy(self)
        _join_ocr_init_thread(self)

    TaskExecutor.destroy = destroy_with_ocr_join
    logger.info("patched TaskExecutor.destroy to join DefaultOCRInit thread")


def _patch_shutdown_ocr_init_join():
    # TaskExecutor.destroy 在工作线程执行，主线程退出前也要等待 DefaultOCRInit 释放导入锁。
    import atexit
    import threading

    atexit.register(_join_ocr_init_thread)
    if hasattr(threading, "_register_atexit"):
        threading._register_atexit(_join_ocr_init_thread)
    logger.info("patched process shutdown to join DefaultOCRInit thread")


def apply():
    _patch_openvino_telemetry()
    _patch_executor_focus_guard()
    _patch_game_exit()
    _patch_device_set_interaction()
    _patch_executor_ocr_init_join()
    _patch_shutdown_ocr_init_join()
