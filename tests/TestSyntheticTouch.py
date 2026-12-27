import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import src.win_input as win_input  # noqa: E402
from src.win_input import SyntheticTouch, SyntheticTouchError, _Command  # noqa: E402


def _metrics(side_effect):
    return mock.patch.object(win_input._user32, 'GetSystemMetrics', side_effect=side_effect)


class TestCoordinateConversion(unittest.TestCase):
    def test_to_inject_coord_subtracts_virtual_origin(self):
        metrics = {win_input.SM_XVIRTUALSCREEN: -1440, win_input.SM_YVIRTUALSCREEN: -480}
        with _metrics(lambda i: metrics.get(i, 0)):
            self.assertEqual(win_input._to_inject_coord(100, 200), (1540, 680))

    def test_to_inject_coord_single_monitor_unchanged(self):
        with _metrics(lambda i: 0):
            self.assertEqual(win_input._to_inject_coord(100, 200), (100, 200))

    def test_to_screen_inject_uses_abs_cords(self):
        at = SyntheticTouch(capture=mock.Mock(), hwnd_window=mock.Mock())
        at.capture.get_abs_cords.return_value = (300, 400)
        metrics = {win_input.SM_XVIRTUALSCREEN: -1440, win_input.SM_YVIRTUALSCREEN: -480}
        with _metrics(lambda i: metrics.get(i, 0)):
            self.assertEqual(at._to_screen_inject(10, 20), (1740, 880))


class TestKeyboardNoop(unittest.TestCase):
    def setUp(self):
        self.at = SyntheticTouch(capture=mock.Mock(), hwnd_window=mock.Mock())

    def test_keyboard_methods_do_not_raise(self):
        with mock.patch.object(win_input.logger, 'warning') as warn_mock:
            self.at.send_key('esc')
            self.at.send_key_down('esc')
            self.at.send_key_up('esc')
            self.at.input_text('abc')
            self.at.back()
        self.assertEqual(5, warn_mock.call_count)

    def test_mouse_down_without_position_is_ignored(self):
        self.assertFalse(self.at.mouse_down(-1, -1))
        self.assertIsNone(self.at._press)
        self.assertFalse(self.at.mouse_down(10, -1))


class TestClickJitter(unittest.TestCase):
    def test_click_applies_jitter_to_coordinates(self):
        at = SyntheticTouch(capture=mock.Mock(), hwnd_window=mock.Mock())
        at.mouse_down = mock.Mock(return_value=True)
        at.mouse_up = mock.Mock()
        with mock.patch('src.win_input.time.sleep'):
            with mock.patch('src.win_input.random.randint', return_value=2):
                at.click(100, 200)
        at.mouse_down.assert_called_once_with(102, 202, name=None)
        at.mouse_up.assert_called_once()

    def test_click_without_position_is_ignored(self):
        at = SyntheticTouch(capture=mock.Mock(), hwnd_window=mock.Mock())
        at.mouse_down = mock.Mock()
        at.click(-1, -1)
        at.mouse_down.assert_not_called()


class TestSwipeDuration(unittest.TestCase):
    def test_swipe_duration_is_milliseconds(self):
        at = SyntheticTouch(capture=mock.Mock(), hwnd_window=mock.Mock())
        at.mouse_down = mock.Mock(return_value=True)
        at.mouse_up = mock.Mock()
        at.move = mock.Mock()
        calls = mock.Mock()
        for method in ("mouse_down", "move", "mouse_up"):
            calls.attach_mock(getattr(at, method), method)
        with mock.patch.object(win_input.time, "sleep", calls.sleep):
            at.swipe(100, 0, 0, 400, duration=400, settle_time=0.2)
        self.assertEqual(calls.mock_calls, [
            mock.call.mouse_down(100, 0),
            mock.call.move(75, 100), mock.call.sleep(0.01),
            mock.call.move(50, 200), mock.call.sleep(0.01),
            mock.call.move(25, 300), mock.call.sleep(0.01),
            mock.call.move(0, 400), mock.call.sleep(0.01),
            mock.call.mouse_up(), mock.call.sleep(0.2),
        ])

    def test_move_failure_releases_once_without_settling(self):
        at = SyntheticTouch(mock.Mock(), mock.Mock())
        with (
            mock.patch.object(at, "mouse_down", return_value=True),
            mock.patch.object(at, "move", side_effect=InterruptedError),
            mock.patch.object(at, "mouse_up") as up,
            mock.patch.object(win_input.time, "sleep") as sleep,
        ):
            with self.assertRaises(InterruptedError):
                at.swipe(10, 20, 30, 40, duration=400, settle_time=1)
        up.assert_called_once_with()
        sleep.assert_not_called()


class TestClickDownTime(unittest.TestCase):
    def test_click_down_time_has_small_random(self):
        at = SyntheticTouch(capture=mock.Mock(), hwnd_window=mock.Mock())
        at.mouse_down = mock.Mock(return_value=True)
        at.mouse_up = mock.Mock()
        with mock.patch('src.win_input.time.sleep') as sleep_mock:
            with mock.patch('src.win_input.random.uniform', return_value=0.01):
                at.click(100, 200, down_time=0.05)
        sleep_mock.assert_called_once()
        self.assertAlmostEqual(sleep_mock.call_args.args[0], 0.06)

    def test_interrupted_click_releases_once(self):
        at = SyntheticTouch(mock.Mock(), mock.Mock())
        with (
            mock.patch.object(at, "mouse_down", return_value=True),
            mock.patch.object(at, "mouse_up") as up,
            mock.patch.object(win_input.random, "randint", return_value=0),
            mock.patch.object(win_input.random, "uniform", return_value=0),
            mock.patch.object(win_input.time, "sleep", side_effect=InterruptedError),
        ):
            with self.assertRaises(InterruptedError):
                at.click(100, 200)
        up.assert_called_once_with()

    def test_rejected_down_does_not_move_sleep_or_release(self):
        at = SyntheticTouch(mock.Mock(), mock.Mock())
        with (
            mock.patch.object(at, "mouse_down", return_value=False),
            mock.patch.object(at, "mouse_up") as up,
            mock.patch.object(at, "move") as move,
            mock.patch.object(win_input.random, "randint", return_value=0),
            mock.patch.object(win_input.time, "sleep") as sleep,
        ):
            at.click(100, 200)
            at.swipe(10, 20, 50, 60, 400)
        up.assert_not_called()
        move.assert_not_called()
        sleep.assert_not_called()


class TestScroll(unittest.TestCase):
    def _at(self):
        at = SyntheticTouch(capture=mock.Mock(), hwnd_window=mock.Mock())
        at.swipe = mock.Mock()
        return at

    def test_scroll_up_drags_down_with_ms_duration(self):
        at = self._at()
        at.scroll(100, 200, 1)
        at.swipe.assert_called_once_with(100, 200, 100, 400, duration=300)

    def test_scroll_down_drags_up(self):
        at = self._at()
        at.scroll(100, 200, -1)
        at.swipe.assert_called_once_with(100, 200, 100, 0, duration=300)

    def test_scroll_zero_amount_is_noop(self):
        at = self._at()
        at.scroll(100, 200, 0)
        at.swipe.assert_not_called()


class _TouchCase(unittest.TestCase):
    def setUp(self):
        self.gui = self.enterContext(mock.patch.object(win_input, "win32gui"))
        self.user = self.enterContext(mock.patch.object(win_input, "_user32"))
        self.kernel = self.enterContext(mock.patch.object(win_input, "_kernel32"))
        self.clock = self.enterContext(mock.patch.object(win_input, "time"))
        self.enterContext(mock.patch.object(win_input, "logger"))
        self.enterContext(mock.patch.object(win_input, "HOLD_KEEPALIVE_SECONDS", 60))
        random = self.enterContext(mock.patch.object(win_input, "random"))
        random.randint.return_value = 0
        random.uniform.return_value = 0
        self.clock.monotonic.return_value = 1
        self.kernel.GetModuleHandleW.return_value = 7
        self.user.PeekMessageW.return_value = False
        self.user.GetSystemMetrics.side_effect = lambda i: {0: 1920, 1: 1080}.get(i, 0)
        self.user.CreateWindowExW.return_value = 42
        self.user.CreateSyntheticPointerDevice.return_value = 88
        self.inject = self.user.InjectSyntheticPointerInput
        self.inject.return_value = True
        self.gui.GetWindowRect.return_value = (0, 0, 1920, 1080)
        self.gui.GetClientRect.return_value = (0, 0, 1920, 1080)
        self.gui.ScreenToClient.side_effect = lambda hwnd, point: point
        self.gui.IsWindow.return_value = True
        self.gui.IsWindowVisible.return_value = True
        self.gui.IsIconic.return_value = False
        self.gui.GetForegroundWindow.return_value = 100
        self.gui.WindowFromPoint.return_value = 100
        self.gui.WindowFromPoint.side_effect = lambda p: 42 if p == (10, 10) else self.gui.WindowFromPoint.return_value
        self.gui.IsChild.return_value = False
        self.at = SyntheticTouch(mock.Mock(), SimpleNamespace(hwnd=100))
        self.at.capture.get_abs_cords.side_effect = lambda x, y: (x, y)
        self.addCleanup(self.at.on_destroy)

    def frames(self):
        return [[(p.touchInfo.pointerInfo.pointerId, p.touchInfo.pointerInfo.pointerFlags)
                 for p in call.args[1]] for call in self.inject.call_args_list]

    def wait_for_exit(self):
        worker = self.at._worker
        if worker is None:
            self.fail("未启动触控线程")
        worker.join(timeout=2)
        self.assertFalse(worker.is_alive())


_ANCHOR_DOWN = [(win_input.ANCHOR_POINTER_ID, win_input.FLAG_DOWN)]
_CONTACT_DOWN = [(win_input.ANCHOR_POINTER_ID, win_input.FLAG_UPDATE),
                 (win_input.CONTACT_POINTER_ID, win_input.FLAG_DOWN)]
_MOVE = [(win_input.ANCHOR_POINTER_ID, win_input.FLAG_UPDATE),
         (win_input.CONTACT_POINTER_ID, win_input.FLAG_UPDATE)]
_CONTACT_UP = [(win_input.CONTACT_POINTER_ID, win_input.FLAG_UP)]
_ANCHOR_UP = [(win_input.ANCHOR_POINTER_ID, win_input.FLAG_UP)]
_TAP = [_ANCHOR_DOWN, _CONTACT_DOWN, _CONTACT_UP, _ANCHOR_UP]


class TestTouchStateMachine(_TouchCase):
    def test_click_and_swipe_preserve_frame_order_and_share_one_worker(self):
        self.at.click(100, 200)
        worker = self.at._worker
        self.assertEqual(self.frames(), _TAP)
        self.at.swipe(100, 200, 160, 220, duration=200)
        self.assertIs(self.at._worker, worker)
        self.assertEqual(self.frames(), _TAP + [_ANCHOR_DOWN, _CONTACT_DOWN, _MOVE, _MOVE, _CONTACT_UP, _ANCHOR_UP])
        self.assertIsNone(self.at._press)
        self.assertFalse(self.at._anchor_down)
        self.user.CreateSyntheticPointerDevice.assert_called_once()

    def test_move_and_up_use_last_confirmed_contact_position(self):
        self.assertTrue(self.at.mouse_down(100, 200))
        self.assertEqual(self.at._contact_pos, (100, 200))
        self.at.move(150.3, 249.8)
        self.assertEqual(self.at._contact_pos, (150, 250))
        self.at.mouse_up()
        self.assertEqual(self.frames(), [_ANCHOR_DOWN, _CONTACT_DOWN, _MOVE, _CONTACT_UP, _ANCHOR_UP])
        for call, index in [(self.inject.call_args_list[2], 1), (self.inject.call_args_list[3], 0)]:
            point = call.args[1][index].touchInfo.pointerInfo.ptPixelLocation
            self.assertEqual((point.x, point.y), (150, 250))

    def test_second_down_releases_first_and_stale_up_cannot_release_second(self):
        self.at.mouse_down(100, 200)
        first = self.at._press
        self.at.mouse_down(110, 210)
        self.assertEqual(self.frames(), _TAP + [_ANCHOR_DOWN, _CONTACT_DOWN])
        with self.assertRaises(SyntheticTouchError):
            self.at._submit(_Command("up", press=first))
        self.assertEqual(self.at._contact_pos, (110, 210))
        self.at.mouse_up()
        self.at.mouse_up()
        self.assertEqual(self.frames(), _TAP * 2)

    def test_move_without_position_or_active_press_is_ignored(self):
        self.at.move(100, 200)
        self.at.mouse_up()
        self.assertIsNone(self.at._worker)
        self.at.mouse_down(100, 200)
        self.at.move(-1, -1)
        self.at.mouse_up()
        self.assertEqual(self.frames(), _TAP)

    def test_destroy_releases_before_teardown_and_rejects_future_commands(self):
        self.at.mouse_down(100, 200)
        self.at.on_destroy()
        self.at.on_destroy()
        self.assertEqual(self.frames(), _TAP)
        self.assertIsNone(self.at._press)
        self.wait_for_exit()
        self.user.DestroySyntheticPointerDevice.assert_called_once_with(88)
        self.user.DestroyWindow.assert_called_once_with(42)
        self.user.UnregisterClassW.assert_called_once()
        with self.assertRaises(SyntheticTouchError):
            self.at.mouse_down(100, 200)
        self.user.CreateSyntheticPointerDevice.assert_called_once()

    def test_destroy_without_hold_only_stops_worker(self):
        self.at.on_destroy()
        self.assertTrue(self.at._closed)
        self.assertIsNone(self.at._worker)
        self.inject.assert_not_called()


class TestTargetSafety(_TouchCase):
    def test_missing_handle_does_not_start_worker(self):
        self.at.hwnd_window.hwnd = 0
        with self.assertRaises(SyntheticTouchError):
            self.at.mouse_down(10, 20)
        self.assertIsNone(self.at._worker)
        self.inject.assert_not_called()

    def test_foreground_refused_does_not_inject_or_steal_focus_during_click(self):
        self.gui.GetForegroundWindow.return_value = 999
        self.gui.SetForegroundWindow.side_effect = OSError("denied")
        self.at.on_run()
        self.gui.SetForegroundWindow.assert_called_once_with(100)
        with self.assertRaises(SyntheticTouchError):
            self.at.click(10, 20)
        self.gui.SetForegroundWindow.assert_called_once_with(100)
        self.inject.assert_not_called()

    def test_occluded_or_invalid_window_rejects_new_input(self):
        for method, value in (("IsWindow", False), ("IsWindowVisible", False), ("IsIconic", True),
                              ("WindowFromPoint", 999), ("WindowFromPoint", 0)):
            with self.subTest(method=method, value=value), mock.patch.object(self.gui, method, return_value=value):
                with self.assertRaises(SyntheticTouchError):
                    self.at._execute(_Command("down", 100, 200, hwnd=100))
        self.inject.assert_not_called()

    def test_title_bar_or_out_of_bounds_is_not_a_client_click(self):
        for point in [(10, -2), (-2, 20), (1920, 100), (10, 1080)]:
            with self.subTest(point=point), self.assertRaises(SyntheticTouchError):
                self.at._execute(_Command("down", *point, hwnd=100))
        self.inject.assert_not_called()

    def test_covered_anchor_rejects_the_whole_gesture(self):
        self.gui.WindowFromPoint.side_effect = lambda p: 999 if p == (10, 10) else 100
        with self.assertRaisesRegex(SyntheticTouchError, "锚点"):
            self.at.click(100, 200)
        self.inject.assert_not_called()

    def test_child_window_and_negative_monitor_use_absolute_hit_test(self):
        self.user.GetSystemMetrics.side_effect = lambda i: {0: 1920, 1: 1080, 76: -1440, 77: -480}.get(i, 0)
        self.gui.GetWindowRect.return_value = (-1440, -480, 0, 330)
        self.gui.GetClientRect.return_value = (0, 0, 1440, 810)
        self.at.capture.get_abs_cords.side_effect = lambda x, y: (x - 1440, y - 480)
        self.gui.ScreenToClient.side_effect = lambda hwnd, point: (point[0] + 1440, point[1] + 480)
        self.gui.WindowFromPoint.return_value = 101
        self.gui.IsChild.return_value = True
        self.at.click(120, 240)
        self.gui.WindowFromPoint.assert_called_with((-1320, -240))
        self.gui.IsChild.assert_called_with(100, 101)
        point = self.inject.call_args_list[1].args[1][1].touchInfo.pointerInfo.ptPixelLocation
        self.assertEqual((point.x, point.y), (120, 240))
        self.assertEqual(self.frames(), _TAP)

    def test_focus_loss_after_anchor_only_releases_anchor(self):
        def switch_away(*args):
            self.gui.GetForegroundWindow.return_value = 999
            return True

        self.inject.side_effect = switch_away
        with self.assertRaises(SyntheticTouchError):
            self.at.click(100, 200)
        self.at.on_destroy()
        self.assertEqual(self.frames(), [_ANCHOR_DOWN, _ANCHOR_UP])

    def test_handle_change_during_drag_aborts_and_releases(self):
        self.at.mouse_down(10, 20)
        self.at.hwnd_window.hwnd = 999
        self.gui.GetForegroundWindow.return_value = 999
        self.gui.WindowFromPoint.return_value = 999
        with self.assertRaises(SyntheticTouchError):
            self.at.move(20, 30)
        self.at.mouse_up()
        self.at.on_destroy()
        self.assertEqual(self.frames(), _TAP)


class TestInputFailures(_TouchCase):
    def test_failed_anchor_stops_framework_click_without_false_success(self):
        from ok.task import task

        self.inject.return_value = False
        executor = mock.Mock(interaction=self.at)
        with mock.patch.object(task, "communicate"), mock.patch.object(task, "Logger"):
            operation = task.ExecutorOperation(executor, mock.Mock())
            with self.assertRaisesRegex(SyntheticTouchError, "InjectSyntheticPointerInput"):
                operation.click(100, 200)
        self.wait_for_exit()
        executor.reset_scene.assert_not_called()
        self.clock.sleep.assert_not_called()
        self.assertEqual(self.frames(), [_ANCHOR_DOWN])
        self.assertIsNone(self.at._press)

    def test_failed_contact_down_releases_only_anchor_and_can_restart(self):
        self.inject.side_effect = [True, False, True]
        with self.assertRaises(SyntheticTouchError):
            self.at.mouse_down(100, 200)
        self.wait_for_exit()
        self.assertEqual(self.frames(), [_ANCHOR_DOWN, _CONTACT_DOWN, _ANCHOR_UP])
        self.assertIsNone(self.at._press)
        self.assertFalse(self.at._anchor_down)
        self.inject.reset_mock(side_effect=True)
        self.at.click(120, 230)
        self.assertEqual(self.frames(), _TAP)

    def test_message_pump_failure_after_contact_still_releases_both(self):
        def raise_after_contact():
            if self.inject.call_count == 2:
                raise RuntimeError("pump failed")

        with mock.patch.object(win_input, "_pump_messages", side_effect=raise_after_contact):
            with self.assertRaisesRegex(SyntheticTouchError, "pump failed"):
                self.at.mouse_down(10, 20)
            self.wait_for_exit()
        self.assertEqual(self.frames(), _TAP)

    def test_failed_move_releases_at_previous_point_and_stops_swipe(self):
        self.inject.side_effect = [True, True, False, True, True]
        with self.assertRaisesRegex(SyntheticTouchError, "InjectSyntheticPointerInput"):
            self.at.swipe(100, 200, 300, 400, duration=400, settle_time=1)
        self.wait_for_exit()
        self.clock.sleep.assert_not_called()
        self.assertEqual(self.frames(), [_ANCHOR_DOWN, _CONTACT_DOWN, _MOVE, _CONTACT_UP, _ANCHOR_UP])
        point = self.inject.call_args_list[3].args[1][0].touchInfo.pointerInfo.ptPixelLocation
        self.assertEqual((point.x, point.y), (100, 200))

    def test_failed_contact_up_still_releases_anchor_once(self):
        self.inject.side_effect = [True, True, False, True]
        with self.assertRaises(SyntheticTouchError):
            self.at.click(100, 200)
        self.wait_for_exit()
        self.assertEqual(self.frames(), _TAP)
        self.assertIsNone(self.at._press)
        self.assertFalse(self.at._anchor_down)
        self.user.DestroySyntheticPointerDevice.assert_called_once_with(88)

    def test_failed_anchor_up_is_reported_without_replay(self):
        self.inject.side_effect = [True, True, True, False]
        with self.assertRaises(SyntheticTouchError):
            self.at.click(100, 200)
        self.wait_for_exit()
        self.assertEqual(self.frames(), _TAP)
        self.assertFalse(self.at._anchor_down)


class TestWorkerLifecycle(_TouchCase):
    def test_failed_thread_start_does_not_leave_an_unjoinable_thread(self):
        with mock.patch.object(threading.Thread, "start", side_effect=RuntimeError("start failed")):
            with self.assertRaisesRegex(SyntheticTouchError, "start failed"):
                self.at.mouse_down(10, 20)
        self.assertIsNone(self.at._worker)
        self.inject.assert_not_called()
        self.at.click(30, 40)
        self.assertEqual(self.frames(), _TAP)

    def test_init_failure_releases_only_owned_resources(self):
        cases = [
            ("SetThreadDpiAwarenessContext", 0, 0),
            ("RegisterClassExW", 0, 0),
            ("CreateWindowExW", 0, 1),
            ("SetLayeredWindowAttributes", 1, 1),
            ("CreateSyntheticPointerDevice", 1, 1),
        ]
        for method, windows, classes in cases:
            with self.subTest(method=method), mock.patch.object(self.user, method, return_value=0):
                self.user.reset_mock()
                with self.assertRaises(SyntheticTouchError):
                    self.at.mouse_down(10, 20)
                self.wait_for_exit()
                self.assertEqual(self.user.DestroyWindow.call_count, windows)
                self.assertEqual(self.user.UnregisterClassW.call_count, classes)
                self.user.DestroySyntheticPointerDevice.assert_not_called()
                self.inject.assert_not_called()
                self.assertIsNone(self.at._class_name)
                self.assertIsNone(self.at._anchor_hwnd)
                self.assertFalse(self.at._ready)

    def test_missing_apis_fail_before_allocating_window(self):
        del self.user.CreateSyntheticPointerDevice
        with self.assertRaisesRegex(SyntheticTouchError, "1809"):
            self.at.mouse_down(10, 20)
        self.wait_for_exit()
        self.user.RegisterClassExW.assert_not_called()

    def test_slow_start_does_not_spawn_a_second_worker(self):
        with (
            mock.patch.object(win_input.threading, "Thread") as thread,
            mock.patch.object(self.at._condition, "wait_for", return_value=False),
        ):
            thread.return_value.is_alive.return_value = True
            for _ in range(2):
                with self.assertRaisesRegex(SyntheticTouchError, "初始化超时"):
                    self.at.mouse_down(10, 20)
            thread.assert_called_once()
            thread.return_value.start.assert_called_once_with()
        self.at._worker_main()
        self.assertFalse(self.at._ready)
        self.inject.assert_not_called()
        self.user.DestroySyntheticPointerDevice.assert_called_once_with(88)

    def test_submit_reports_dead_worker(self):
        self.at._ready = True
        self.at._worker = mock.Mock()
        self.at._worker.is_alive.return_value = False
        with self.assertRaises(SyntheticTouchError):
            self.at._submit(_Command("down", 10, 20, hwnd=100))
        self.assertFalse(self.at._queue)

    def test_worker_crash_fails_current_and_pending_without_replay(self):
        current = _Command("down", 10, 20, hwnd=100)
        queued = _Command("down", 30, 40, hwnd=100)
        self.at._queue.extend([current, queued])
        with mock.patch.object(self.at, "_execute", side_effect=RuntimeError("interrupted")) as execute:
            self.at._worker_main()
        execute.assert_called_once_with(current)
        for cmd in (current, queued):
            self.assertTrue(cmd.done.is_set())
            self.assertIn("interrupted", cmd.error or "")
        self.assertFalse(self.at._queue)
        self.at.click(50, 60)
        self.assertEqual(self.frames(), _TAP)
        self.assertEqual(self.at._contact_pos, (50, 60))

    def test_expired_command_not_executed_even_if_caller_has_not_woken(self):
        cmd = _Command("down", 100, 200, hwnd=100, deadline=0.5)
        self.at._queue.append(cmd)
        self.at._worker_main()
        self.assertTrue(cmd.done.is_set())
        self.assertIn("过期", cmd.error or "")
        self.inject.assert_not_called()

    def test_pending_timeout_clears_queue_and_stops_late_worker(self):
        self.at._ready = True
        self.at._worker = mock.Mock()
        self.at._worker.is_alive.return_value = True
        cmd = _Command("down", 10, 20, hwnd=100)
        with mock.patch.object(cmd.done, "wait", return_value=False) as wait:
            with self.assertRaisesRegex(SyntheticTouchError, "超时"):
                self.at._submit(cmd)
        wait.assert_called_once_with(timeout=3)
        self.assertFalse(self.at._queue)
        self.assertFalse(self.at._ready)
        self.at._worker_main()
        self.inject.assert_not_called()

    def test_late_result_is_not_success_even_if_waiting_thread_has_not_run(self):
        def slow_contact(device, frame, count):
            if count == 2:
                self.clock.monotonic.return_value += win_input.WORKER_TIMEOUT_SECONDS + 1
            return True

        self.inject.side_effect = slow_contact
        with self.assertRaisesRegex(SyntheticTouchError, "过期"):
            self.at.mouse_down(10, 20)
        self.wait_for_exit()
        self.assertEqual(self.frames(), _TAP)

    def test_close_during_first_frame_cancels_queue_and_only_releases_anchor(self):
        current = _Command("down", 100, 200, hwnd=100)
        queued = _Command("down", 300, 400, hwnd=100)
        self.at._queue.extend([current, queued])

        def close_on_first_frame(*args):
            if self.inject.call_count == 1:
                self.at.on_destroy()
            return True

        self.inject.side_effect = close_on_first_frame
        self.at._worker_main()
        for cmd in (current, queued):
            self.assertTrue(cmd.done.is_set())
            self.assertIn("关闭", cmd.error or "")
        self.assertEqual(self.frames(), [_ANCHOR_DOWN, _ANCHOR_UP])
        self.assertFalse(self.at._queue)

    def test_timeout_during_native_call_releases_late_contact_without_replay(self):
        entered, resume = threading.Event(), threading.Event()
        cmd = _Command("down", 10, 20, hwnd=100)

        def inject(device, frame, count):
            if count == 2:
                entered.set()
                return resume.wait(timeout=2)
            return True

        def timeout_after_contact_started(timeout):
            self.assertTrue(entered.wait(timeout=2))
            return False

        self.inject.side_effect = inject
        self.at._ensure_worker()
        try:
            with mock.patch.object(cmd.done, "wait", side_effect=timeout_after_contact_started):
                with self.assertRaisesRegex(SyntheticTouchError, "超时"):
                    self.at._submit(cmd)
            with self.assertRaises(SyntheticTouchError):
                self.at.mouse_down(30, 40)
        finally:
            resume.set()
        self.wait_for_exit()
        self.assertEqual(self.frames(), _TAP)
        self.assertFalse(self.at._queue)
        self.assertIsNone(self.at._press)


class TestIdleRelease(_TouchCase):
    def run_idle_cycle(self, elapsed, *, release=False, lose_focus=False):
        down = _Command("down", 100, 200, hwnd=100)
        self.at._queue.append(down)
        if release:
            self.at._queue.append(_Command("up", press=down))
        idle = iter([True, False])
        before_shutdown = []

        def wait_for(predicate, timeout):
            if predicate():
                return True
            if next(idle):
                self.clock.monotonic.return_value += elapsed
                if lose_focus:
                    self.gui.GetForegroundWindow.return_value = 999
                return False
            before_shutdown.extend(self.frames())
            self.at.on_destroy()
            return True

        with mock.patch.object(self.at._condition, "wait_for", side_effect=wait_for):
            self.at._worker_main()
        self.assertTrue(down.done.is_set())
        self.assertIsNone(down.error)
        return before_shutdown

    def test_hold_is_updated_only_until_release(self):
        self.assertEqual(self.run_idle_cycle(0.1), [_ANCHOR_DOWN, _CONTACT_DOWN, _MOVE])
        self.assertEqual(self.frames(), [_ANCHOR_DOWN, _CONTACT_DOWN, _MOVE, _CONTACT_UP, _ANCHOR_UP])

    def test_up_without_caller_resuming_never_sends_a_hold_update(self):
        self.assertEqual(self.run_idle_cycle(1, release=True), _TAP)
        self.assertEqual(self.frames(), _TAP)

    def test_idle_timeout_releases_both_once(self):
        self.assertEqual(self.run_idle_cycle(6), _TAP)
        self.assertEqual(self.frames(), _TAP)
        self.assertIsNone(self.at._press)

    def test_lost_focus_during_hold_releases_instead_of_updating(self):
        self.run_idle_cycle(0.1, lose_focus=True)
        self.assertEqual(self.frames(), _TAP)
        self.assertIn("前台", self.at._failure or "")


class TestAnchorOrigin(unittest.TestCase):
    def _at(self, hwnd=12345):
        at = SyntheticTouch(capture=mock.Mock(), hwnd_window=mock.Mock())
        at.hwnd_window.hwnd = hwnd
        return at

    def test_window_covers_full_screen_uses_first_corner(self):
        at = self._at()
        with _metrics(lambda i: {0: 2560, 1: 1440}.get(i, 0)):
            with mock.patch.object(win_input.win32gui, 'GetWindowRect', return_value=(0, 0, 2560, 1440)):
                self.assertEqual(at._choose_anchor_origin(), (win_input.ANCHOR_MARGIN, win_input.ANCHOR_MARGIN))

    def test_avoids_window_at_top_left(self):
        at = self._at()
        with _metrics(lambda i: {0: 2560, 1: 1440}.get(i, 0)):
            with mock.patch.object(win_input.win32gui, 'GetWindowRect', return_value=(0, 0, 1280, 720)):
                self.assertEqual(at._choose_anchor_origin(),
                                 (2560 - win_input.ANCHOR_SIZE - win_input.ANCHOR_MARGIN, win_input.ANCHOR_MARGIN))


if __name__ == '__main__':
    unittest.main()
