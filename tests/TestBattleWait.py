import unittest
from unittest.mock import PropertyMock, patch

import numpy as np
from ok.feature.Box import Box
from ok.test.TaskTestCase import TaskTestCase

import src.tasks.base._battle as battle_module
import src.tasks.NikkeBaseTask as nbt
from src.screens import SCREENS
from src.tasks.HarvestTask import HarvestTask
from tests.support.offline import config


class TestBattleWait(TaskTestCase):
    task_class = HarvestTask
    task: HarvestTask

    config = config

    def setUp(self):
        self.set_image('tests/images/main.png')
        self.task.screens = {}

    def test_quick_delay_then_regular_interval_rechecks_uncertain_finish(self):
        box = Box(1, 1, 10, 10, name="finish")
        with patch.object(self.task, "sleep") as sleep, patch.object(self.task, "next_frame"), \
                patch.object(self.task, "_battle_finish_text_box", return_value=box), \
                patch.object(self.task, "_esc_visible", side_effect=[True, False, True, True]), \
                patch.object(self.task, "find_one", return_value=None):
            self.assertEqual(("success", box), self.task.wait_battle_finish(first_check_delay=2))
        self.assertEqual([2, 2, 3, 2], [c.args[0] for c in sleep.call_args_list])

    def test_stability_restarts_after_change_and_focus_pause(self):
        clock = [0.0]
        states = iter(["disabled", "enabled", "enabled", "enabled", "enabled"])
        def poll(condition, **kwargs):
            for t in [0.0, 0.4, 0.6, 12, 12.6]:
                clock[0] = t
                if value := condition():
                    return value
                kwargs["post_action"]()
            return None

        with patch("src.tasks.base._screen.time") as timer, patch.object(self.task, "sleep") as sleep, \
                patch.object(self.task, "wait_until", side_effect=poll):
            timer.monotonic.side_effect = lambda: clock[0]
            result = self.task._wait_outcome(lambda: next(states), time_out=20, stable=0.5)
        self.assertEqual("enabled", result)
        self.assertEqual(4, sleep.call_count)

    def test_popup_rechecks_after_click_consumes_timeout(self):
        with patch("src.tasks.base._popups.time") as timer, patch.object(self.task, "next_frame") as frame, \
                patch.object(self.task, "_try_close_one_popup", side_effect=[True, False]) as close, \
                patch.object(self.task, "sleep"):
            timer.time.side_effect = [0, 0, 1.5]
            self.assertTrue(self.task.dismiss_all_popups(time_out=1))
        frame.assert_called_once_with()
        self.assertEqual(2, close.call_count)

    def test_success_returns_text_box_without_click(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        esc_ocr = Box(1200, 1250, 60, 30, confidence=0.9, name="ESC")
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", return_value=text_box) as box_mock, \
                patch.object(self.task, "_region_ocr_cached", return_value=[esc_ocr]) as ocr_mock, \
                patch.object(self.task, "find_one", return_value=None) as find_mock, \
                patch.object(self.task, "click_box", side_effect=AssertionError("检测阶段不应点击")):
            result, box = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)
        self.assertIs(text_box, box)
        self.assertEqual(3, box_mock.call_count)
        self.assertEqual(2, ocr_mock.call_count)
        self.assertEqual(0, find_mock.call_count)

    def test_success_on_later_iteration(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", return_value=text_box), \
                patch.object(self.task, "_esc_visible", side_effect=[False, True, True]) as esc_mock, \
                patch.object(self.task, "_in_battle_page", return_value=False), \
                patch.object(self.task, "find_one",
                             side_effect=[None, None, None]) as find_mock:
            result, box = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)
        self.assertIs(text_box, box)
        self.assertEqual(3, esc_mock.call_count)
        self.assertEqual(3, find_mock.call_count)

    def test_statistics_fallback_returns_text_box(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        statistics_box = Box(2210, 1339, 34, 38, confidence=0.85, name="battle_finish_statistics")
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", return_value=text_box), \
                patch.object(self.task, "_region_ocr_cached", return_value=[]) as ocr_mock, \
                patch.object(self.task, "find_one",
                             side_effect=[statistics_box, statistics_box]) as find_mock:
            result, box = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)
        self.assertIs(text_box, box)
        self.assertEqual(2, find_mock.call_count)
        self.assertEqual(2, ocr_mock.call_count)

    def test_failed_returns_outcome_and_back_box_without_click(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        failed_box = Box(300, 300, 70, 70, confidence=1, name="battle_finish_failed")
        failed_back_box = Box(400, 400, 80, 80, confidence=1, name="battle_finish_failed_back")
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", return_value=text_box), \
                patch.object(self.task, "_region_ocr_cached", return_value=[]), \
                patch.object(self.task, "_in_battle_page", return_value=False), \
                patch.object(self.task, "find_one",
                             side_effect=[None, None, None, None,
                                          failed_box, failed_back_box,
                                          failed_box, failed_back_box]) as find_mock, \
                patch.object(self.task, "click_box", side_effect=AssertionError("检测阶段不应点击")):
            result, box = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("failed", result)
        self.assertIs(failed_back_box, box)
        self.assertEqual(8, find_mock.call_count)

    def test_timeout_returns_none_and_saves_screenshot(self):
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "save_failure_screenshot") as shot_mock:
            result, box = self.task.wait_battle_finish(time_out=0)
        self.assertIsNone(result)
        self.assertIsNone(box)
        shot_mock.assert_called_once_with("wait_battle_finish")

    def test_interrupt_dialog_raises_fast(self):
        interrupt_box = Box(500, 300, 200, 80, confidence=1, name="disconnect_mark")

        def fake_next_frame():
            self.task._screen_cache.clear()
            return
        with patch.object(battle_module, "INTERRUPTS", {"screens": [], "features": ["disconnect_mark"]}), \
                patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame", side_effect=fake_next_frame), \
                patch.object(self.task, "get_box_by_name", side_effect=ValueError), \
                patch.object(self.task, "_in_battle_page", return_value=False), \
                patch.object(self.task, "find_one",
                             side_effect=[None, None, None, None, interrupt_box]), \
                patch.object(self.task, "save_failure_screenshot") as shot_mock:
            with self.assertRaises(nbt.InterruptedByDialogException):
                self.task.wait_battle_finish(time_out=240)
        shot_mock.assert_called_once_with("interrupt")

    def test_sync_error_interrupts_before_finish_and_only_recovery_clicks(self):
        self.task.screens["battle_sync_error"] = SCREENS["battle_sync_error"]
        body = Box(1006, 527, 160, 18, name="战斗资讯同步失败。")
        confirm = Box(1089, 759, 43, 20, name="确认", confidence=1)
        frame = np.full((1228, 2183, 3), 255, np.uint8)
        with patch.object(type(self.task), "frame", new_callable=PropertyMock, return_value=frame), \
                patch.object(self.task, "sleep") as sleep, patch.object(self.task, "next_frame"), \
                patch.object(self.task, "_region_ocr_cached", return_value=[body]), \
                patch.object(self.task, "save_failure_screenshot") as shot, \
                patch.object(self.task, "ocr", return_value=[confirm]), patch.object(self.task, "click_box") as click:
            with self.assertRaisesRegex(nbt.InterruptedByDialogException, "同步失败"):
                self.task.wait_battle_finish()
            sleep.assert_called_once_with(3)
            shot.assert_called_once_with("interrupt")
            click.assert_not_called()
            self.assertTrue(self.task._try_close_one_popup())
            click.assert_called_once_with(confirm, after_sleep=1)

    def test_sync_error_requires_new_frame_and_confident_confirm(self):
        with patch.object(self.task, "_battle_sync_error_visible", side_effect=[False, True, True]), \
                patch.object(self.task, "next_frame") as refresh, patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "ocr", side_effect=[[], [Box(1, 2, 3, 4, confidence=0.7, name="确认")]]):
            for _ in range(3):
                self.assertFalse(self.task._close_battle_sync_error(1))
        self.assertEqual(3, refresh.call_count)
        click.assert_not_called()

    def test_normal_finish_skips_interrupt_templates(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        esc_ocr = Box(1200, 1250, 60, 30, confidence=0.9, name="ESC")
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", return_value=text_box), \
                patch.object(self.task, "_region_ocr_cached", return_value=[esc_ocr]), \
                patch.object(self.task, "find_one", return_value=None) as find_mock:
            result, box = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)
        self.assertEqual(0, find_mock.call_count)

    def test_auto_buttons_enabled_once_on_battle_page(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        pause_box = Box(2494, 20, 56, 54, confidence=1, name="battle_pause")
        aim_box = Box(13, 21, 54, 53, confidence=1, name="box_battle_auto_aim")
        burst_box = Box(82, 21, 104, 53, confidence=1, name="box_battle_auto_burst")
        boxes = {"box_battle_finish_text": text_box, "box_battle_auto_aim": aim_box,
                 "box_battle_auto_burst": burst_box}
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda n: boxes.get(n, text_box)), \
                patch.object(self.task, "_esc_visible", side_effect=[False, False, True, True]), \
                patch.object(self.task, "find_one",
                             side_effect=[None, None, None, pause_box,
                                          None, None, None, pause_box]) as find_mock, \
                patch.object(self.task, "is_feature_enabled",
                             side_effect=[False, True, False, True]) as enabled_mock, \
                patch.object(self.task, "click_box") as click_mock:
            result, _ = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)
        self.assertEqual(["box_battle_auto_aim", "box_battle_auto_burst"],
                         [c.args[0].name for c in click_mock.call_args_list])
        self.assertEqual(4, enabled_mock.call_count)
        pause_calls = [c for c in find_mock.call_args_list if c.args[0] == "battle_pause"]
        self.assertEqual(1, len(pause_calls))

    def test_auto_buttons_already_enabled_not_clicked(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        pause_box = Box(2494, 20, 56, 54, confidence=1, name="battle_pause")
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", return_value=text_box), \
                patch.object(self.task, "_esc_visible", side_effect=[False, True, True]), \
                patch.object(self.task, "find_one", side_effect=[None, None, None, pause_box]), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box", side_effect=AssertionError("已开启不应点击")):
            result, _ = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)

    def test_auto_buttons_not_enabled_without_battle_page(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        esc_ocr = Box(1200, 1250, 60, 30, confidence=0.9, name="ESC")
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", return_value=text_box), \
                patch.object(self.task, "_region_ocr_cached", return_value=[esc_ocr]), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_enable_battle_auto_once") as auto_mock:
            result, _ = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)
        auto_mock.assert_not_called()

    def test_auto_enable_region_missing_is_skipped(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        pause_box = Box(2494, 20, 56, 54, confidence=1, name="battle_pause")

        def get_box(name):
            if name.startswith("box_battle_auto_"):
                raise ValueError(f"No box found for category {name}")
            return text_box

        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", side_effect=get_box), \
                patch.object(self.task, "_esc_visible", side_effect=[False, True, True]), \
                patch.object(self.task, "find_one", side_effect=[None, None, None, pause_box]), \
                patch.object(self.task, "click_box", side_effect=AssertionError("区域缺失时不应点击")):
            result, _ = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)

    def test_auto_enable_click_failure_is_swallowed(self):
        text_box = Box(1097, 1197, 376, 216, confidence=1, name="box_battle_finish_text")
        pause_box = Box(2494, 20, 56, 54, confidence=1, name="battle_pause")
        with patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "get_box_by_name", return_value=text_box), \
                patch.object(self.task, "_esc_visible", side_effect=[False, True, True]), \
                patch.object(self.task, "find_one", side_effect=[None, None, None, pause_box]), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "click_box", side_effect=Exception("click failed")):
            result, _ = self.task.wait_battle_finish(time_out=30)
        self.assertEqual("success", result)

    def test_try_step_catches_interrupt_and_recovers(self):
        calls = []

        def step():
            calls.append(1)
            if len(calls) == 1:
                raise nbt.InterruptedByDialogException("long wait interrupted by dialog")
            return True

        with patch.object(self.task, "_recover_to_lobby", return_value=True) as recover_mock, \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "sleep"):
            self.assertTrue(self.task.try_step(step, name="中断恢复"))
        self.assertEqual(2, len(calls))
        recover_mock.assert_called_once()

    def test_real_tower_victory_screenshot_detected(self):
        self.set_image('tests/images/battle_finish_tower.png')
        with patch.object(self.task, "sleep"):
            result, box = self.task.wait_battle_finish(time_out=30, check_interval=1)
        self.assertEqual("success", result)
        self.assertIsNotNone(box)

    def test_real_statistics_box_victory_detected(self):
        self.set_image('tests/images/battle_finish_statistics.png')
        with patch.object(self.task, "sleep"), patch.object(self.task, "_esc_visible", return_value=False):
            result, box = self.task.wait_battle_finish(time_out=30, check_interval=1)
        self.assertEqual("success", result)
        self.assertIsNotNone(box)


if __name__ == '__main__':
    unittest.main()
