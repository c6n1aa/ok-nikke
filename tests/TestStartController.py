import unittest
from contextlib import ExitStack, contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ok import og
from ok.util import window as ok_window

from src.patches import runtime as runtime_patch
from src.patches import start_controller as start_controller_patch
from src.patches.start_controller import NikkeStartController


class _FakeHwndWindow:
    def __init__(self, hwnd=0x1234, result=True):
        self.hwnd = hwnd
        self.result = result
        self.calls = 0

    def bring_to_front(self):
        self.calls += 1
        return self.result


def _controller():
    return NikkeStartController.__new__(NikkeStartController)


class _FakeExitEvent:
    def is_set(self):
        return False


def _launcher_controller():
    controller = _controller()
    controller.exit_event = _FakeExitEvent()
    return controller


class TestStartControllerForeground(unittest.TestCase):
    def _bring(self, requires_foreground, hwnd_window):
        with patch.object(runtime_patch, 'interaction_requires_foreground', return_value=requires_foreground), \
                patch.object(og, 'device_manager', SimpleNamespace(hwnd_window=hwnd_window)):
            return _controller()._bring_game_window_to_front()

    def test_brings_to_front_when_interaction_requires_foreground(self):
        hwnd = _FakeHwndWindow()
        self.assertTrue(self._bring(True, hwnd))
        self.assertEqual(1, hwnd.calls)

    def test_skips_when_interaction_supports_background(self):
        hwnd = _FakeHwndWindow()
        self.assertFalse(self._bring(False, hwnd))
        self.assertEqual(0, hwnd.calls)

    def test_missing_hwnd_window_returns_false(self):
        self.assertFalse(self._bring(True, None))

    def test_missing_hwnd_handle_returns_false(self):
        hwnd = _FakeHwndWindow(hwnd=0)
        self.assertFalse(self._bring(True, hwnd))
        self.assertEqual(0, hwnd.calls)

    def test_bring_to_front_failure_returns_false(self):
        self.assertFalse(self._bring(True, _FakeHwndWindow(result=False)))

    def test_exception_is_swallowed(self):
        class _Boom:
            hwnd = 0x1

            def bring_to_front(self):
                raise RuntimeError('boom')

        self.assertFalse(self._bring(True, _Boom()))

    def test_non_admin_requests_restart_regardless_of_connection(self):
        for connected in (True, False):
            device = {'connected': connected, 'device': 'windows'}
            controller = _controller()
            with (
                self.subTest(connected=connected),
                patch.object(og, 'device_manager', SimpleNamespace(get_preferred_device=MagicMock(return_value=device))),
                patch.object(start_controller_patch, 'is_admin', return_value=False),
                patch.object(start_controller_patch, 'communicate') as communicate,
                patch.object(controller, '_game_process_running') as running,
                patch.object(controller, '_wait_until_device_ready', return_value=False) as wait_ready,
            ):
                self.assertFalse(controller.start_device())
                communicate.restart_admin.emit.assert_called_once_with()
                running.assert_not_called()
                wait_ready.assert_not_called()

    def test_start_device_brings_to_front_after_resize(self):
        order = []
        device = {'connected': True, 'device': 'windows'}
        controller = _controller()
        communicate = MagicMock()
        with patch.object(og, 'device_manager',
                          SimpleNamespace(get_preferred_device=lambda: device)), \
                patch.object(start_controller_patch, 'is_admin', return_value=True), \
                patch.object(NikkeStartController, '_wait_until_device_ready', lambda self, **kwargs: True), \
                patch.object(NikkeStartController, '_ensure_min_game_window_size',
                             lambda self: order.append('resize')), \
                patch.object(NikkeStartController, '_bring_game_window_to_front',
                             lambda self: order.append('front')), \
                patch.object(start_controller_patch, 'communicate', communicate):
            self.assertTrue(controller.start_device(initial_refresh_done=True))
        self.assertEqual(['resize', 'front'], order)
        communicate.starting_emulator.emit.assert_called_with(True, None, 0)


class TestStartControllerMinimizedWindow(unittest.TestCase):
    @staticmethod
    def _minimized_controller():
        controller = _controller()
        controller.config = {'windows': {'exe': ['nikke.exe']}}
        return controller

    @contextmanager
    def _restore_env(self, hwnd=0x1234, iconic=True, window_alive=True, requires_foreground=True,
                     device_kind='windows', visible_windows=(), rects=None,
                     show_error=None, refresh_error=None):
        hwnd_window = SimpleNamespace(hwnd=hwnd, updates=0)

        def _update_window_size():
            hwnd_window.updates += 1

        hwnd_window.do_update_window_size = _update_window_size
        device_manager = SimpleNamespace(hwnd_window=hwnd_window, refreshes=0,
                                         get_preferred_device=lambda: {'device': device_kind})

        def _do_refresh(current=False):
            if refresh_error:
                raise refresh_error
            device_manager.refreshes += 1

        device_manager.do_refresh = _do_refresh
        shown = []

        def _show_window(window_hwnd, command):
            if show_error:
                raise show_error
            shown.append((window_hwnd, command))

        window_rects = rects or {}

        with ExitStack() as stack:
            stack.enter_context(patch.object(og, 'device_manager', device_manager))
            stack.enter_context(patch.object(runtime_patch, 'interaction_requires_foreground',
                                             return_value=requires_foreground))
            stack.enter_context(patch.object(ok_window, 'find_all_visible_windows',
                                             lambda: list(visible_windows)))
            stack.enter_context(patch.object(start_controller_patch.win32gui, 'IsWindow',
                                             lambda window_hwnd: window_alive))
            stack.enter_context(patch.object(start_controller_patch.win32gui, 'IsIconic',
                                             lambda window_hwnd: iconic))
            stack.enter_context(patch.object(start_controller_patch.win32gui, 'GetWindowRect',
                                             lambda window_hwnd: window_rects.get(window_hwnd, (0, 0, 100, 100))))
            stack.enter_context(patch.object(start_controller_patch.win32gui, 'ShowWindow', _show_window))
            yield shown, hwnd_window, device_manager

    def test_restores_minimized_window_and_resolves_capture_again(self):
        with self._restore_env(requires_foreground=True) as (shown, hwnd_window, device_manager):
            self.assertTrue(self._minimized_controller()._restore_game_window())
        self.assertEqual([(0x1234, start_controller_patch.win32con.SW_RESTORE)], shown)
        self.assertEqual(1, hwnd_window.updates)
        self.assertEqual(1, device_manager.refreshes)

    def test_uses_show_no_activate_for_background_interaction(self):
        with self._restore_env(requires_foreground=False) as (shown, hwnd_window, device_manager):
            self.assertTrue(self._minimized_controller()._restore_game_window())
        self.assertEqual([(0x1234, start_controller_patch.win32con.SW_SHOWNOACTIVATE)], shown)
        self.assertEqual(1, device_manager.refreshes)

    def test_falls_back_to_visible_windows_when_hwnd_untracked(self):
        windows = [(0x2222, 'NIKKE', 'nikke.exe', 'D:\\NIKKE\\game\\nikke.exe')]
        with self._restore_env(hwnd=0, visible_windows=windows) as (shown, _hwnd_window, device_manager):
            self.assertTrue(self._minimized_controller()._restore_game_window())
        self.assertEqual([(0x2222, start_controller_patch.win32con.SW_RESTORE)], shown)
        self.assertEqual(1, device_manager.refreshes)

    def test_fallback_ignores_other_processes(self):
        windows = [(0x3333, 'Steam', 'steam.exe', 'D:\\Steam\\steam.exe')]
        with self._restore_env(hwnd=0, visible_windows=windows) as (shown, _hwnd_window, device_manager):
            self.assertFalse(self._minimized_controller()._restore_game_window())
        self.assertEqual([], shown)
        self.assertEqual(0, device_manager.refreshes)

    def test_fallback_picks_the_largest_game_window(self):
        windows = [(0x4444, 'NIKKE', 'nikke.exe', 'D:\\NIKKE\\game\\nikke.exe'),
                   (0x5555, 'NIKKE Helper', 'nikke.exe', 'D:\\NIKKE\\game\\nikke.exe')]
        rects = {0x4444: (0, 0, 160, 28), 0x5555: (0, 0, 1941, 1092)}
        with self._restore_env(hwnd=0, visible_windows=windows, rects=rects) as (shown, _hwnd_window, _dm):
            self.assertTrue(self._minimized_controller()._restore_game_window())
        self.assertEqual([(0x5555, start_controller_patch.win32con.SW_RESTORE)], shown)

    def test_noop_for_non_windows_device(self):
        windows = [(0x2222, 'NIKKE', 'nikke.exe', 'D:\\NIKKE\\game\\nikke.exe')]
        with self._restore_env(hwnd=0, device_kind='adb', visible_windows=windows) as (shown, _hwnd, _dm):
            self.assertFalse(self._minimized_controller()._restore_game_window())
        self.assertEqual([], shown)

    def test_noop_when_window_not_minimized(self):
        with self._restore_env(iconic=False) as (shown, hwnd_window, device_manager):
            self.assertFalse(self._minimized_controller()._restore_game_window())
        self.assertEqual([], shown)
        self.assertEqual(0, hwnd_window.updates)
        self.assertEqual(0, device_manager.refreshes)

    def test_noop_without_hwnd(self):
        with self._restore_env(hwnd=0) as (shown, hwnd_window, device_manager):
            self.assertFalse(self._minimized_controller()._restore_game_window())
        self.assertEqual([], shown)
        self.assertEqual(0, device_manager.refreshes)

    def test_noop_when_hwnd_invalid(self):
        with self._restore_env(window_alive=False) as (shown, _hwnd_window, device_manager):
            self.assertFalse(self._minimized_controller()._restore_game_window())
        self.assertEqual([], shown)
        self.assertEqual(0, device_manager.refreshes)

    def test_noop_without_hwnd_window(self):
        device_manager = SimpleNamespace(hwnd_window=None, do_refresh=MagicMock(),
                                         get_preferred_device=lambda: {'device': 'windows'})
        with patch.object(og, 'device_manager', device_manager), \
                patch.object(ok_window, 'find_all_visible_windows', list):
            self.assertFalse(self._minimized_controller()._restore_game_window())

    def test_show_window_exception_is_swallowed(self):
        with self._restore_env(show_error=RuntimeError('boom')) as (shown, _hwnd_window, device_manager):
            self.assertFalse(self._minimized_controller()._restore_game_window())
        self.assertEqual([], shown)
        self.assertEqual(0, device_manager.refreshes)

    def test_refresh_exception_is_swallowed(self):
        with self._restore_env(refresh_error=RuntimeError('boom')) as (shown, _hwnd_window, _device_manager):
            self.assertFalse(self._minimized_controller()._restore_game_window())
        self.assertEqual([(0x1234, start_controller_patch.win32con.SW_RESTORE)], shown)

    def test_check_device_error_restores_before_parent_check(self):
        order = []
        controller = _controller()
        with patch.object(NikkeStartController, '_restore_game_window',
                          lambda self: order.append('restore')), \
                patch.object(start_controller_patch.start_controller_module.StartController, 'check_device_error',
                             lambda self: order.append('check') or '窗口最小化或在屏幕外'):
            self.assertEqual('窗口最小化或在屏幕外', controller.check_device_error())
        self.assertEqual(['restore', 'check'], order)


class TestStartControllerLauncherClick(unittest.TestCase):
    @contextmanager
    def _click_env(self, centers, effective, clicked, click_result=True, search_timeout=None):
        communicate = MagicMock()
        centers_iter = iter(centers)
        effective_iter = iter(effective)
        with ExitStack() as stack:
            stack.enter_context(
                patch.object(NikkeStartController, '_wait_until_launcher_window', lambda self, exe: 0x1111))
            stack.enter_context(
                patch.object(NikkeStartController, '_wait_until_launcher_stable', lambda self, hwnd: True))
            stack.enter_context(patch.object(NikkeStartController, '_bring_window_forward', lambda self, hwnd: None))
            stack.enter_context(patch.object(NikkeStartController, '_game_window_found', lambda self: False))
            stack.enter_context(patch.object(NikkeStartController, '_capture_and_find_button',
                                             lambda self, *args: next(centers_iter)))
            stack.enter_context(patch.object(NikkeStartController, '_click_screen_point',
                                             lambda self, hwnd, x, y: clicked.append((x, y)) or click_result))
            stack.enter_context(patch.object(NikkeStartController, '_launcher_click_effective',
                                             lambda self, *args: next(effective_iter)))
            stack.enter_context(patch.object(start_controller_patch.win32gui, 'IsWindow', lambda hwnd: True))
            stack.enter_context(patch.object(start_controller_patch, 'communicate', communicate))
            stack.enter_context(patch.object(start_controller_patch, 'clean_up_bitblt', MagicMock()))
            if search_timeout is not None:
                stack.enter_context(
                    patch.object(NikkeStartController, 'LAUNCHER_BUTTON_SEARCH_TIMEOUT', search_timeout))
            yield communicate

    def test_single_click_when_effective(self):
        clicked = []
        with self._click_env(centers=[(100, 200)], effective=[True], clicked=clicked) as communicate:
            self.assertTrue(_launcher_controller()._click_launcher_button('nikke_launcher.exe'))
        self.assertEqual([(100, 200)], clicked)
        communicate.starting_emulator.emit.assert_not_called()

    def test_relocates_and_clicks_again_when_click_missed(self):
        clicked = []
        with self._click_env(centers=[(100, 200), (140, 205)], effective=[False, True],
                             clicked=clicked) as communicate:
            self.assertTrue(_launcher_controller()._click_launcher_button('nikke_launcher.exe'))
        self.assertEqual([(100, 200), (140, 205)], clicked)
        communicate.starting_emulator.emit.assert_not_called()

    def test_returns_false_when_simulated_click_fails(self):
        clicked = []
        with self._click_env(centers=[(100, 200)], effective=[], clicked=clicked, click_result=False):
            self.assertFalse(_launcher_controller()._click_launcher_button('nikke_launcher.exe'))
        self.assertEqual([(100, 200)], clicked)

    def test_stops_after_max_attempts_and_reports_failure(self):
        max_attempts = NikkeStartController.LAUNCHER_CLICK_MAX_ATTEMPTS
        clicked = []
        with self._click_env(centers=[(100 + i, 200) for i in range(max_attempts)],
                             effective=[False] * max_attempts, clicked=clicked,
                             search_timeout=0) as communicate:
            self.assertFalse(_launcher_controller()._click_launcher_button('nikke_launcher.exe'))
        self.assertEqual(max_attempts, len(clicked))
        communicate.starting_emulator.emit.assert_any_call(True, '已多次点击启动按钮但游戏未启动，请手动启动游戏!', 0)

    def test_reports_missing_button_without_clicking(self):
        clicked = []
        with self._click_env(centers=[None], effective=[], clicked=clicked, search_timeout=0) as communicate:
            self.assertFalse(_launcher_controller()._click_launcher_button('nikke_launcher.exe'))
        self.assertEqual([], clicked)
        communicate.starting_emulator.emit.assert_any_call(True, '启动按钮未找到，请检查是否已经登录以及网络环境', 0)


class TestStartControllerLauncherClickEffective(unittest.TestCase):
    def _effective(self, game_window=False, game_process=False, window_alive=True, center=(10, 20),
                   verify_timeout=None):
        with ExitStack() as stack:
            stack.enter_context(patch.object(NikkeStartController, '_game_window_found',
                                             lambda self: game_window))
            stack.enter_context(patch.object(NikkeStartController, '_game_process_running',
                                             lambda self: game_process))
            stack.enter_context(patch.object(NikkeStartController, '_capture_and_find_button',
                                             lambda self, *args: center))
            stack.enter_context(patch.object(start_controller_patch.win32gui, 'IsWindow',
                                             lambda hwnd: window_alive))
            if verify_timeout is not None:
                stack.enter_context(
                    patch.object(NikkeStartController, 'LAUNCHER_CLICK_VERIFY_TIMEOUT', verify_timeout))
            return _launcher_controller()._launcher_click_effective(0x1111, None, '启动', (0.05, 0.83, 0.30, 0.93))

    def test_game_window_appearing_counts_as_effective(self):
        self.assertTrue(self._effective(game_window=True))

    def test_game_process_starting_counts_as_effective(self):
        self.assertTrue(self._effective(game_process=True))

    def test_launcher_window_closed_counts_as_effective(self):
        self.assertTrue(self._effective(window_alive=False))

    def test_missing_button_counts_as_effective(self):
        self.assertTrue(self._effective(center=None))

    def test_button_still_there_after_timeout_counts_as_not_effective(self):
        self.assertFalse(self._effective(center=(10, 20), verify_timeout=0))


if __name__ == '__main__':
    unittest.main()
