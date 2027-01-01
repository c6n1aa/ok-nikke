# pyright: reportOptionalMemberAccess=false
import datetime
import os
import time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import PropertyMock, call, patch

import cv2
import numpy as np
from ok import og
from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src import event_calendar, game_time
from src.tasks.ArkTask import ArkTask, _RookieOpponent, _RookieRun
from src.tasks.base._navigation import NavigationMixin
from tests.support.asserts import assert_any_call_semantic, assert_called_once_semantic
from tests.support.offline import config

_TEST_CONFIG_DIR = os.path.join('dev_tools', 'test_configs')


def _isolate_task_config(task, name):
    os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
    task.config.config_file = os.path.join(_TEST_CONFIG_DIR, f'{name}.json')
    task.config.reset_to_default()
    task.config['_execution_states'] = {}


class _DebugOffTestCase(TaskTestCase):
    def setUp(self):
        patcher = patch.object(self.task, '_in_debug', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)


class TestArkTask(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["企业塔"] = self.task.default_config["企业塔"]
        self.task.config["模拟室"] = False
        self.task.config["拦截战"] = False
        self.task.config["异常拦截战"] = False
        self.task.config["新人竞技场"] = False
        self.task.config["特殊竞技场"] = False
        self.task.config["收取排名奖励"] = False
        self.task.config["冠军竞技场"] = False
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        self.task.failed_towers = []
        exit_patcher = patch.object(self.task, "_exit_to_lobby")
        self.exit_patcher = exit_patcher
        self.exit_mock = exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    @unittest.skipUnless(os.path.exists("ok_templates/xinren_jjc_02.png"), "未检出竞技场实机截图")
    def test_rookie_cp_matches_list_and_modal_on_real_frames(self):
        self.set_image("ok_templates/xinren_jjc_01.png")
        self.task.config["对手选择策略"] = True
        with patch.object(self.task, "sleep"), patch.object(self.task, "click_box") as click:
            self.assertEqual(_RookieOpponent(3, 2278329, 1451722), self.task._rookie_arena_pick_opponent(set()))
            self.assertEqual(3, len(self.task._rookie_roster()))
            self.set_image("ok_templates/xinren_jjc_02.png")
            self.assertEqual((2278329, 1451722), self.task._rookie_modal_cp())
        click.assert_not_called()

    def test_config_defaults(self):
        self.assertTrue(self.task.default_config["企业塔"])
        self.assertIn("企业塔", self.task.config_description)
        sub = self.task.config_type["企业塔"]["sub_configs"]
        self.assertEqual(["关闭自动爬塔"], sub[True])
        self.assertEqual([], sub[False])
        self.assertFalse(self.task.default_config["关闭自动爬塔"])
        self.assertIn("关闭自动爬塔", self.task.config_description)
        self.assertTrue(self.task.default_config["模拟室"])
        self.assertIn("模拟室", self.task.config_description)
        self.assertFalse(self.task.default_config["拦截战"])
        self.assertTrue(self.task.default_config["异常拦截战"])
        self.assertTrue(self.task.default_config["只进行快速战斗"])
        self.assertEqual("克拉肯", self.task.default_config["BOSS选择"])
        self.assertFalse(self.task.default_config["异常拦截队伍配置"])
        self.assertIn("拦截战", self.task.config_description)
        anomaly_sub = self.task.config_type["异常拦截战"]["sub_configs"]
        self.assertEqual(["只进行快速战斗", "BOSS选择", "异常拦截队伍配置"], anomaly_sub[True])
        self.assertEqual([], anomaly_sub[False])
        self.assertEqual({"tribe_tower": "day", "simulation": "day", "interception": "day", "rookie_arena": "day",
                          "special_arena": "day", "ranking_reward": "day",
                          "champion_arena": "day"}, ArkTask.done_keys)
        self.assertTrue(self.task.default_config["新人竞技场"])
        self.assertTrue(self.task.default_config["对手选择策略"])
        self.assertTrue(self.task.default_config["特殊竞技场"])
        self.assertTrue(self.task.default_config["收取排名奖励"])
        self.assertTrue(self.task.default_config["冠军竞技场"])
        self.assertEqual(["新人竞技场", "对手选择策略", "特殊竞技场", "冠军竞技场", "收取排名奖励"],
                         list(self.task.default_config)[-5:])
        self.assertIn("新人竞技场", self.task.config_description)
        self.assertIn("对手选择策略", self.task.config_description)
        self.assertIn("特殊竞技场", self.task.config_description)
        self.assertIn("收取排名奖励", self.task.config_description)
        self.assertIn("冠军竞技场", self.task.config_description)
        rookie_sub = self.task.config_type["新人竞技场"]["sub_configs"]
        self.assertEqual(["对手选择策略"], rookie_sub[True])
        self.assertEqual([], rookie_sub[False])
        self.assertEqual("方舟", self.task.name)

    def test_skip_tribe_tower_when_disabled(self):
        self.task.config["企业塔"] = False
        self.task.failed_towers = [2]
        with patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "ensure_screen") as ensure, \
                patch.object(self.task, "_nav_to_ark") as enter, \
                patch.object(self.task, "_do_tribe_tower_flow", side_effect=AssertionError("不应执行企业塔流程")), \
                patch.object(self.task, "_do_simulation_flow"):
            self.task.run()
        self.assertFalse(self.task.is_completed())
        self.assertEqual([], self.task.failed_towers)
        ensure.assert_not_called()
        enter.assert_not_called()
        self.exit_mock.assert_not_called()
        self.assertFalse(self.task.is_done("tribe_tower", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("tribe_tower", "day")
        self.task.failed_towers = [3]
        with patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "ensure_screen") as ensure, \
                patch.object(self.task, "_nav_to_ark") as enter, \
                patch.object(self.task, "_do_tribe_tower_flow", side_effect=AssertionError("不应执行企业塔流程")):
            self.task.run()
        self.assertTrue(self.task.is_completed())
        self.assertEqual([], self.task.failed_towers)
        ensure.assert_not_called()
        enter.assert_not_called()
        self.exit_mock.assert_not_called()
        self.assertTrue(self.task.is_done("tribe_tower", "day"))

    def test_no_pending_work_off_lobby_uses_lobby_gate_only(self):
        self.task.mark_done("tribe_tower")
        with self.task._collect_issues() as issues, \
                patch.object(self.task, "is_screen", return_value=False), \
                patch.object(self.task, "ensure_screen", return_value=False) as ensure, \
                patch.object(self.task, "_nav_to_ark") as enter:
            self.task.run()
        ensure.assert_called_once_with("lobby", raise_on_fail=False)
        enter.assert_not_called()
        self.exit_mock.assert_not_called()
        self.assertEqual({}, issues)

    def test_completion_rechecks_enabled_keys_debug_and_day_boundary(self):
        before = datetime.datetime(2026, 12, 20, 4, 59, tzinfo=game_time.GAME_TZ)
        with patch.object(self.task, "_now_game", return_value=before) as now:
            self.task.mark_done("tribe_tower")
            self.assertTrue(self.task.is_completed())
            for option in ("模拟室", "新人竞技场", "特殊竞技场", "收取排名奖励", "冠军竞技场"):
                with self.subTest(option=option):
                    self.task.config[option] = True
                    self.assertFalse(self.task.is_completed())
                    self.task.config[option] = False
            with patch.object(self.task, "_in_debug", return_value=True):
                self.assertFalse(self.task.is_completed())
            self.assertTrue(self.task.is_completed())
            now.return_value = before + datetime.timedelta(minutes=1)
            self.assertFalse(self.task.is_completed())
            self.task.mark_done("tribe_tower")
            self.assertTrue(self.task.is_completed())
            self.task.clear_done_all()
            self.assertFalse(self.task.is_completed())

    def test_abort_when_lobby_not_found(self):
        with patch.object(self.task, "_nav_to_ark", side_effect=WaitFailedException("未找到")), \
                patch.object(self.task, "_recover_to_lobby", return_value=True), \
                patch.object(self.task, "save_failure_screenshot") as shot, \
                patch.object(self.task, "sleep") as sleep, \
                patch.object(self.task, "_do_tribe_tower_flow", side_effect=AssertionError("不应执行企业塔流程")):
            self.task.run()
        self.assertEqual(shot.call_args_list, [call("进入方舟")] * 3)
        self.assertEqual(sleep.call_count, 2)
        self.assertFalse(self.task.is_done("tribe_tower", "day"))
        self.exit_mock.assert_not_called()

    def test_run_returns_to_lobby_at_end(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_tribe_tower"), \
                patch.object(self.task, "_do_simulation"), \
                patch.object(self.task, "_do_rookie_arena"), \
                patch.object(self.task, "_do_special_arena"), \
                patch.object(self.task, "_do_ranking_reward"):
            self.task.run()
        self.exit_mock.assert_called_once()

    def test_runs_flow_and_marks_done(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "try_step",
                            side_effect=lambda step_fn, **kw: step_fn()), \
                patch.object(self.task, "_do_tribe_tower_flow", return_value=True) as flow_mock, \
                patch.object(self.task, "_under_daily", return_value=True):
            self.task.run()
        flow_mock.assert_called_once()
        self.assertTrue(self.task.is_done("tribe_tower", "day"))

    def test_flow_failure_not_marked_done(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "try_step", side_effect=[True, False]):
            self.task.run()
        self.assertFalse(self.task.is_done("tribe_tower", "day"))

    def test_standalone_notify_failed_towers(self):
        def fake_flow():
            self.task.failed_towers = [2, 4]
            return True

        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "try_step",
                            side_effect=lambda step_fn, **kw: step_fn()), \
                patch.object(self.task, "_do_tribe_tower_flow", side_effect=fake_flow), \
                patch.object(self.task, "_under_daily", return_value=False), \
                patch.object(self.task, "log_info") as log_mock:
            self.task.run()
        self.assertTrue(self.task.is_done("tribe_tower", "day"))
        notify_calls = [c for c in log_mock.call_args_list if c.kwargs.get("notify")]
        self.assertEqual(1, len(notify_calls))
        self.assertIn("米西利斯", notify_calls[0].args[0])
        self.assertIn("朝圣者", notify_calls[0].args[0])

    def test_under_daily_suppresses_notify(self):
        def fake_flow():
            self.task.failed_towers = [1]
            return True

        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "try_step",
                            side_effect=lambda step_fn, **kw: step_fn()), \
                patch.object(self.task, "_do_tribe_tower_flow", side_effect=fake_flow), \
                patch.object(self.task, "_under_daily", return_value=True), \
                patch.object(self.task, "log_info") as log_mock:
            self.task.run()
        self.assertTrue(self.task.is_done("tribe_tower", "day"))
        notify_calls = [c for c in log_mock.call_args_list if c.kwargs.get("notify")]
        self.assertEqual(0, len(notify_calls))

    def test_notify_message_dedup(self):
        self.task.failed_towers = [2, 2, 4]
        message = self.task.failed_towers_message()
        self.assertIsNotNone(message)
        self.assertEqual(1, message.count("米西利斯"))
        self.assertIn("朝圣者", message)

    def test_notify_message_none_when_no_failures(self):
        self.task.failed_towers = []
        self.assertIsNone(self.task.failed_towers_message())

    def test_notify_failed_towers_skips_when_empty(self):
        with patch.object(self.task, "log_info") as log_mock:
            self.task.notify_failed_towers()
        log_mock.assert_not_called()

    def test_under_daily_when_current_task_is_other(self):
        with patch.object(og, "executor", SimpleNamespace(current_task=object())):
            self.assertTrue(self.task._under_daily())

    def test_under_daily_false_when_current_task_is_self(self):
        with patch.object(og, "executor", SimpleNamespace(current_task=self.task)):
            self.assertFalse(self.task._under_daily())

    def test_under_daily_false_when_no_executor(self):
        with patch.object(og, "executor", None):
            self.assertFalse(self.task._under_daily())

    def test_tower_is_open_true(self):
        fake_box = Box(959, 762, 84, 29, confidence=1, name="box_tribe_tower1")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "ocr", return_value=[fake_box]):
            self.assertTrue(self.task._tower_is_open("box_tribe_tower1"))

    def test_tower_is_open_false_when_no_open(self):
        fake_box = Box(959, 762, 84, 29, confidence=1, name="box_tribe_tower1")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "ocr", return_value=[]):
            self.assertFalse(self.task._tower_is_open("box_tribe_tower1"))

    def test_tower_is_open_false_when_box_missing(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            self.assertFalse(self.task._tower_is_open("box_tribe_tower1"))

    def test_is_feature_enabled_true_when_colored(self):
        frame = np.zeros((100, 100, 3), dtype=np.uint8)
        frame[:, :, 0] = 255
        box = Box(10, 10, 50, 50, confidence=1, name="btn")
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=frame):
            self.assertTrue(self.task.is_feature_enabled(box))

    def test_is_feature_enabled_false_when_gray(self):
        frame = np.full((100, 100, 3), 128, dtype=np.uint8)
        box = Box(10, 10, 50, 50, confidence=1, name="btn")
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=frame):
            self.assertFalse(self.task.is_feature_enabled(box))

    def test_is_feature_enabled_true_when_no_frame(self):
        box = Box(10, 10, 50, 50, confidence=1, name="btn")
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=None):
            self.assertTrue(self.task.is_feature_enabled(box))

    def test_enter_tower_click_position(self):
        fake_box = Box(959, 762, 84, 29, confidence=1, name="box_tribe_tower1")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(ArkTask, "height", new_callable=PropertyMock, return_value=1440), \
                patch.object(self.task, "click") as click_mock:
            self.task._enter_tower("box_tribe_tower1")
        cx, cy = 959 + 42, 762 + 29 + 144
        assert_called_once_semantic(click_mock, cx, cy)

    def test_enter_tower_raises_when_box_missing(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            with self.assertRaises(WaitFailedException):
                self.task._enter_tower("box_tribe_tower1")

    def test_enter_tribe_tower(self):
        with patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True) as wait_mock:
            self.task._enter_tribe_tower()
        self.assertEqual([("ark_tribe_tower",)], [c.args for c in click_mock.call_args_list])
        self.assertEqual([("tribe_tower",)], [c.args for c in wait_mock.call_args_list])

    def test_try_tower_skips_when_not_open(self):
        with patch.object(self.task, "_tower_is_open", return_value=False), \
                patch.object(self.task, "_enter_tower", side_effect=AssertionError("不应进入塔")):
            self.assertFalse(self.task._try_tower(1))

    def test_try_tower_skips_when_battle_disabled(self):
        stage_box = Box(1097, 588, 50, 26, confidence=1, name="tribe_tower_stage")
        battle_box = Box(1340, 1283, 80, 106, confidence=1, name="box_stage_detail_battle")
        with patch.object(self.task, "_tower_is_open", return_value=True), \
                patch.object(self.task, "_enter_tower"), \
                patch.object(self.task, "wait_feature", return_value=stage_box), \
                patch.object(self.task, "get_box_by_name", return_value=battle_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "_climb_battle", side_effect=AssertionError("不应进入战斗")):
            result = self.task._try_tower(1)
        self.assertFalse(result)
        assert_any_call_semantic(click_box_mock, "box_tower_enter", raise_if_not_found=True)
        assert_any_call_semantic(click_mock, "stage_detail_close", raise_if_not_found=True)
        assert_any_call_semantic(click_mock, "common_back", raise_if_not_found=True)

    def test_try_tower_battle_button_missing_returns_to_tower(self):
        stage_box = Box(1097, 588, 50, 26, confidence=1, name="tribe_tower_stage")
        with patch.object(self.task, "_tower_is_open", return_value=True), \
                patch.object(self.task, "_enter_tower"), \
                patch.object(self.task, "wait_feature", return_value=stage_box) as wait_mock, \
                patch.object(self.task, "get_box_by_name", return_value=None), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "_climb_battle", side_effect=AssertionError("不应进入战斗")):
            result = self.task._try_tower(1)
        self.assertFalse(result)
        wait_mock.assert_any_call("tribe_tower_stage", raise_if_not_found=True)
        assert_any_call_semantic(click_box_mock, "box_tower_enter", raise_if_not_found=True)
        assert_any_call_semantic(click_mock, "stage_detail_close", raise_if_not_found=True)
        assert_any_call_semantic(click_mock, "common_back", raise_if_not_found=True)

    def test_try_tower_normal_climb(self):
        battle_box = Box(1340, 1283, 80, 106, confidence=1, name="box_stage_detail_battle")
        stage_box = Box(1097, 588, 50, 26, confidence=1, name="tribe_tower_stage")
        with patch.object(self.task, "_tower_is_open", return_value=True), \
                patch.object(self.task, "_enter_tower"), \
                patch.object(self.task, "wait_feature", return_value=stage_box), \
                patch.object(self.task, "get_box_by_name", return_value=battle_box), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as enter, \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "_climb_battle") as climb_mock:
            result = self.task._try_tower(2)
        self.assertTrue(result)
        assert_called_once_semantic(enter, "box_tower_enter", raise_if_not_found=True)
        climb_mock.assert_called_once_with(2, battle_box)

    def test_try_tower_abandon_mode(self):
        self.task.config["关闭自动爬塔"] = True
        battle_box = Box(1340, 1283, 80, 106, confidence=1, name="box_stage_detail_battle")
        stage_box = Box(1097, 588, 50, 26, confidence=1, name="tribe_tower_stage")
        with patch.object(self.task, "_tower_is_open", return_value=True), \
                patch.object(self.task, "_enter_tower"), \
                patch.object(self.task, "wait_feature", return_value=stage_box), \
                patch.object(self.task, "get_box_by_name", return_value=battle_box), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as enter, \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "_abandon_battle") as abandon_mock, \
                patch.object(self.task, "_climb_battle", side_effect=AssertionError("不应正常爬塔")):
            result = self.task._try_tower(1)
        self.assertTrue(result)
        assert_called_once_semantic(enter, "box_tower_enter", raise_if_not_found=True)
        abandon_mock.assert_called_once_with(battle_box)

    def test_climb_battle_success_with_next_stage(self):
        esc_box = Box(1252, 1268, 55, 34, confidence=1, name="box_battle_finish_text")
        next_box = Box(2300, 1343, 36, 26, confidence=1, name="box_battle_finish_next_stage")
        battle_btn = Box(10, 10, 5, 5, confidence=1, name="battle_btn")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_battle_finish",
                            side_effect=[("success", esc_box), ("success", esc_box)]), \
                patch.object(self.task, "get_box_by_name", return_value=next_box), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, False]), \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "dismiss_all_popups"):
            self.task._climb_battle(1, battle_btn)
        clicked = [c.args[0].name for c in click_mock.call_args_list]
        self.assertEqual(["battle_btn", "box_battle_finish_next_stage", "box_battle_finish_text"], clicked)
        self.assertEqual([], self.task.failed_towers)

    def test_climb_battle_success_click_esc_when_next_stage_disabled(self):
        esc_box = Box(1252, 1268, 55, 34, confidence=1, name="box_battle_finish_text")
        next_box = Box(2300, 1343, 36, 26, confidence=1, name="box_battle_finish_next_stage")
        battle_btn = Box(10, 10, 5, 5, confidence=1, name="battle_btn")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_battle_finish",
                            return_value=("success", esc_box)), \
                patch.object(self.task, "get_box_by_name", return_value=next_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "wait_click_feature") as back_mock, \
                patch.object(self.task, "dismiss_all_popups"):
            self.task._climb_battle(1, battle_btn)
        clicked = [c.args[0].name for c in click_mock.call_args_list]
        self.assertEqual(["battle_btn", "box_battle_finish_text"], clicked)
        assert_called_once_semantic(back_mock, "common_back", raise_if_not_found=True)
        self.assertEqual([], self.task.failed_towers)

    def test_climb_battle_success_click_esc_when_next_stage_box_missing(self):
        esc_box = Box(1252, 1268, 55, 34, confidence=1, name="box_battle_finish_text")
        battle_btn = Box(10, 10, 5, 5, confidence=1, name="battle_btn")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_battle_finish",
                            return_value=("success", esc_box)), \
                patch.object(self.task, "get_box_by_name", side_effect=ValueError("特征缺失")), \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "dismiss_all_popups"):
            self.task._climb_battle(1, battle_btn)
        clicked = [c.args[0].name for c in click_mock.call_args_list]
        self.assertEqual(["battle_btn", "box_battle_finish_text"], clicked)
        self.assertEqual([], self.task.failed_towers)

    def test_climb_battle_failure_records_tower(self):
        back_box = Box(38, 1316, 38, 39, confidence=1, name="battle_finish_failed_back")
        battle_btn = Box(10, 10, 5, 5, confidence=1, name="battle_btn")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_battle_finish",
                            return_value=("failed", back_box)), \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "dismiss_all_popups"):
            self.task._climb_battle(3, battle_btn)
        clicked = [c.args[0].name for c in click_mock.call_args_list]
        self.assertEqual(["battle_btn", "battle_finish_failed_back"], clicked)
        self.assertEqual([3], self.task.failed_towers)

    def test_climb_battle_timeout_raises(self):
        battle_btn = Box(10, 10, 5, 5, confidence=1, name="battle_btn")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_battle_finish", return_value=(None, None)):
            with self.assertRaises(WaitFailedException):
                self.task._climb_battle(1, battle_btn)
        self.assertEqual(["battle_btn"], [c.args[0].name for c in click_mock.call_args_list])

    def test_abandon_battle(self):
        battle_btn = Box(1562, 1341, 24, 36, confidence=1, name="battle_btn")
        pause = Box(2496, 22, 53, 51, confidence=1, name="battle_pause")
        escape = Box(1058, 1308, 31, 37, confidence=1, name="battle_escape")
        failed_back = Box(38, 1316, 38, 39, confidence=1, name="battle_finish_failed_back")
        stage_box = Box(1097, 588, 50, 26, confidence=1, name="tribe_tower_stage")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_feature",
                             side_effect=[pause, escape, failed_back, stage_box]), \
                patch.object(self.task, "wait_click_feature") as back_mock:
            self.task._abandon_battle(battle_btn)
        first_click = click_mock.call_args_list[0]
        self.assertIs(battle_btn, first_click.args[0])
        self.assertEqual(
            ["battle_pause", "battle_escape", "battle_finish_failed_back"],
            [c.args[0].name for c in click_mock.call_args_list[1:]],
        )
        self.assertEqual(2, back_mock.call_count)

    def test_flow_all_towers_skipped_returns_ark(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_enter_tribe_tower"), \
                patch.object(self.task, "assert_screen") as assert_mock, \
                patch.object(self.task, "_try_tower", return_value=False) as try_mock, \
                patch.object(self.task, "wait_click_feature") as back_mock:
            self.task._do_tribe_tower_flow()
        self.assertEqual(4, try_mock.call_count)
        self.assertEqual(3, assert_mock.call_count)
        self.assertEqual([("tribe_tower",), ("tribe_tower",), ("tribe_tower",)],
                         [c.args for c in assert_mock.call_args_list])
        assert_called_once_semantic(back_mock, "common_back", raise_if_not_found=False)

    def test_flow_abandon_mode_ends_after_first_battle(self):
        self.task.config["关闭自动爬塔"] = True
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_enter_tribe_tower"), \
                patch.object(self.task, "assert_screen") as assert_mock, \
                patch.object(self.task, "_try_tower", side_effect=[False, True]) as try_mock, \
                patch.object(self.task, "wait_click_feature") as back_mock:
            self.task._do_tribe_tower_flow()
        self.assertEqual(2, try_mock.call_count)
        assert_mock.assert_called_once_with("tribe_tower")
        back_mock.assert_not_called()

    def test_flow_normal_mode_processes_all_towers(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_enter_tribe_tower"), \
                patch.object(self.task, "assert_screen") as assert_mock, \
                patch.object(self.task, "_try_tower", return_value=True) as try_mock, \
                patch.object(self.task, "wait_click_feature") as back_mock:
            self.task._do_tribe_tower_flow()
        self.assertEqual(4, try_mock.call_count)
        self.assertEqual(3, assert_mock.call_count)
        back_mock.assert_called_once()

    def test_exit_to_lobby_clicks_home_and_waits(self):
        self.exit_patcher.stop()
        home = Box(10, 10, 20, 20, confidence=1, name="common_home")
        with patch.object(self.task, "find_one", return_value=home), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_for_lobby", return_value=True) as lobby_mock:
            self.task._exit_to_lobby()
        assert_called_once_semantic(click_mock, home)
        assert_called_once_semantic(lobby_mock, raise_if_not_found=False)
        dismiss_mock.assert_not_called()

    def test_exit_to_lobby_no_home_skips_click_and_still_waits(self):
        self.exit_patcher.stop()
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_for_lobby", return_value=True) as lobby_mock:
            self.task._exit_to_lobby()
        click_mock.assert_not_called()
        assert_called_once_semantic(lobby_mock, raise_if_not_found=False)
        dismiss_mock.assert_not_called()

    def test_exit_to_lobby_home_region_fallback(self):
        self.exit_patcher.stop()
        home = Box(10, 10, 20, 20, confidence=1, name="common_home")
        with patch.object(self.task, "find_one", side_effect=[None, home]) as find_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "wait_for_lobby", return_value=True):
            self.task._exit_to_lobby()
        self.assertEqual(2, find_mock.call_count)
        self.assertIn("box", find_mock.call_args_list[1].kwargs)
        assert_called_once_semantic(click_mock, home)

    def test_exit_to_lobby_retries_after_swallowed_click(self):
        self.exit_patcher.stop()
        home = Box(10, 10, 20, 20, confidence=1, name="common_home")
        with patch.object(self.task, "find_one", return_value=home), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_for_lobby", side_effect=[False, True]) as lobby_mock:
            self.task._exit_to_lobby()
        self.assertEqual(2, click_mock.call_count)
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)
        self.assertEqual(2, lobby_mock.call_count)
        for lobby_call in lobby_mock.call_args_list:
            self.assertFalse(lobby_call.kwargs["raise_if_not_found"])

    def test_exit_to_lobby_gives_up_silently_after_retry(self):
        self.exit_patcher.stop()
        home = Box(10, 10, 20, 20, confidence=1, name="common_home")
        with patch.object(self.task, "find_one", return_value=home), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_for_lobby", return_value=False):
            self.task._exit_to_lobby()
        self.assertEqual(2, click_mock.call_count)
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)


class TestArkTaskSimulation(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = self.task.default_config["企业塔"]
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = True
        self.task.config["拦截战"] = False
        self.task.config["异常拦截战"] = False
        self.task.config["新人竞技场"] = False
        self.task.config["特殊竞技场"] = False
        self.task.config["收取排名奖励"] = False
        self.task.config["冠军竞技场"] = False
        self.task.clear_done("simulation")
        self.task.clear_done("tribe_tower")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        exit_patcher = patch.object(self.task, "_exit_to_lobby")
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def _patch_common(self):
        stack = ExitStack()
        stack.enter_context(patch.object(self.task, "_nav_to_ark"))
        stack.enter_context(patch.object(self.task, "_do_tribe_tower_flow"))
        return stack

    def test_skip_when_disabled(self):
        self.task.config["模拟室"] = False
        with patch.object(self.task, "_do_simulation_flow", side_effect=AssertionError("不应执行模拟室流程")), \
                patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_tribe_tower_flow"):
            self.task.run()
        self.assertFalse(self.task.is_done("simulation", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("simulation", "day")
        with patch.object(self.task, "_do_simulation_flow", side_effect=AssertionError("不应执行模拟室流程")), \
                patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_tribe_tower_flow"):
            self.task.run()
        self.assertTrue(self.task.is_done("simulation", "day"))

    def test_success_marks_done(self):
        with self._patch_common(), \
                patch.object(self.task, "_do_simulation_flow") as flow_mock:
            self.task.run()
        flow_mock.assert_called_once()
        self.assertTrue(self.task.is_done("simulation", "day"))

    def test_failure_not_marked_done(self):
        with self._patch_common(), \
                patch.object(self.task, "try_step", side_effect=[True, True, False]), \
                patch.object(self.task, "_do_simulation_flow"):
            self.task.run()
        self.assertFalse(self.task.is_done("simulation", "day"))

    def test_run_executes_subflows_in_order(self):
        order = []
        with self._patch_common(), \
                patch.object(self.task, "_do_tribe_tower_flow", side_effect=lambda: order.append("tower")), \
                patch.object(self.task, "_do_simulation_flow", side_effect=lambda: order.append("simulation")):
            self.task.run()
        self.assertEqual(["tower", "simulation"], order)

    def test_flow_no_red_dot_closes(self):
        seen = []

        def find_one_only_entry_and_popup(name, *args, **kwargs):
            seen.append(name)
            return

        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "find_red_dot", return_value=None), \
                patch.object(self.task, "find_one", side_effect=find_one_only_entry_and_popup), \
                patch.object(self.task, "click_box", side_effect=AssertionError("无红点时不应点击")):
            self.task._do_simulation_flow()
        self.assertEqual(["ark_simulation_room", "simulation_overclock_update_close"], seen,
                         "除入口与超频更新弹窗外不应继续识别其他特征")
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["common_back"], clicked)

    def test_flow_dismisses_overclock_update_then_continues(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")
        entry = Box(705, 434, 153, 144, confidence=1, name="ark_simulation_room")
        update_close = Box(1563, 548, 30, 29, confidence=1, name="simulation_overclock_update_close")
        find_map = {"ark_simulation_room": entry, "simulation_overclock_update_close": update_close,
                    "simulation_level5": level5, "simulation_quick_battle": quick}
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: find_map.get(name)), \
                patch.object(self.task, "get_box_by_name", return_value=switch_box), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "dismiss_all_popups"):
            self.task._do_simulation_flow()
        clicked_box = [c.args[0] for c in click_box_mock.call_args_list]
        self.assertEqual([entry, update_close], clicked_box[:2])
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["simulation_quick_battle_finishi", "common_back"], clicked)

    def test_flow_entry_budget_allows_retry_round(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "transition") as transition_mock, \
                patch.object(self.task, "find_red_dot", return_value=None), \
                patch.object(self.task, "_exit_simulation_to_ark"):
            self.task._do_simulation_flow()
        kwargs = transition_mock.call_args.kwargs
        self.assertEqual(self.task._enter_simulation_room, kwargs["click"])
        self.assertGreater(kwargs["time_out"], kwargs["wait_confirm"])

    def test_enter_simulation_room_closes_popup_before_confirm(self):
        order = []
        entry = Box(705, 434, 153, 144, confidence=1, name="ark_simulation_room")
        with patch.object(self.task, "find_one", return_value=entry), \
                patch.object(self.task, "click_box", side_effect=lambda *a, **k: order.append("click")), \
                patch.object(self.task, "_close_simulation_overclock_popup",
                             side_effect=lambda: order.append("close") or True):
            self.task._enter_simulation_room()
        self.assertEqual(["click", "close"], order)

    def test_enter_simulation_room_skips_click_when_entry_absent(self):
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "click_box", side_effect=AssertionError("入口不可见不应点击")), \
                patch.object(self.task, "_close_simulation_overclock_popup") as close_mock:
            self.task._enter_simulation_room()
        close_mock.assert_called_once()

    def test_close_simulation_overclock_popup_clicks_close_button(self):
        close = Box(1563, 548, 30, 29, confidence=1, name="simulation_overclock_update_close")
        with patch.object(self.task, "find_one", return_value=close), \
                patch.object(self.task, "click_box") as click_mock:
            self.assertTrue(self.task._close_simulation_overclock_popup())
        self.assertEqual([close], [c.args[0] for c in click_mock.call_args_list])

    def test_close_simulation_overclock_popup_noop_without_popup(self):
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "click_box", side_effect=AssertionError("无弹窗不应点击")):
            self.assertFalse(self.task._close_simulation_overclock_popup())

    def test_recover_to_lobby_closes_simulation_popup_first(self):
        order = []
        with patch.object(self.task, "_cheer_dialog_open", return_value=False), \
                patch.object(self.task, "_close_simulation_overclock_popup",
                             side_effect=lambda: order.append("close")), \
                patch.object(NavigationMixin, "_recover_to_lobby",
                             side_effect=lambda **kwargs: order.append("base") or True):
            self.assertTrue(self.task._recover_to_lobby())
        self.assertEqual(["close", "base"], order)

    def test_stop_during_simulation_popup_cleanup_aborts_recovery(self):
        stopped = TaskDisabledException()
        with patch.object(self.task, "_do_simulation_flow", side_effect=WaitFailedException("模拟室入口")) as flow, \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "_cheer_dialog_open", return_value=False), \
                patch.object(self.task, "_close_simulation_overclock_popup", side_effect=stopped), \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True) as recover, \
                patch.object(self.task, "sleep") as sleep, \
                patch.object(self.task, "mark_done") as mark:
            with self.assertRaises(TaskDisabledException) as ctx:
                self.task._do_simulation()
        self.assertIs(ctx.exception, stopped)
        flow.assert_called_once_with()
        recover.assert_not_called()
        sleep.assert_not_called()
        mark.assert_not_called()

    def test_simulation_popup_detection_error_still_allows_recovery(self):
        with patch.object(self.task, "_cheer_dialog_open", return_value=False), \
                patch.object(self.task, "_close_simulation_overclock_popup", side_effect=ValueError("缺少特征")), \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True) as recover:
            self.assertTrue(self.task._recover_to_lobby(time_out=8))
        recover.assert_called_once_with(time_out=8)

    def test_flow_full_success_skips_level_and_toggle(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")
        find_map = {"simulation_level5": level5,
                    "simulation_quick_battle": quick}
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: find_map.get(name)), \
                patch.object(self.task, "get_box_by_name", return_value=switch_box), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.task._do_simulation_flow()
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["simulation_quick_battle_finishi", "common_back"], clicked)
        self.assertEqual([red_dot, "box_simulation_region_selector", quick],
                         [c.args[0] for c in click_box_mock.call_args_list])
        dismiss_mock.assert_called_once()

    def test_flow_selects_level5_and_activates_quick_complete(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")
        find_map = {"simulation_level5": None,
                    "simulation_quick_battle": quick}
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: find_map.get(name)), \
                patch.object(self.task, "get_box_by_name", return_value=switch_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "dismiss_all_popups"):
            self.task._do_simulation_flow()
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["simulation_level5", "simulation_quick_battle_finishi",
                          "common_back"], clicked)
        self.assertEqual([red_dot, "box_simulation_region_selector", switch_box, quick],
                         [c.args[0] for c in click_box_mock.call_args_list])

    def test_flow_no_quick_battle_closes(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")
        find_map = {"simulation_level5": level5,
                    "simulation_quick_battle": None}
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: find_map.get(name)), \
                patch.object(self.task, "get_box_by_name", return_value=switch_box), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.task._do_simulation_flow()
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["common_back"], clicked)
        self.assertEqual([red_dot, "box_simulation_region_selector"],
                         [c.args[0] for c in click_box_mock.call_args_list])
        dismiss_mock.assert_not_called()

    def test_flow_switch_disabled_state_gets_clicked(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")
        find_map = {"simulation_level5": level5, "simulation_quick_battle": quick}
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: find_map.get(name)), \
                patch.object(self.task, "get_box_by_name", return_value=switch_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False) as enabled_mock, \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "dismiss_all_popups"):
            self.task._do_simulation_flow()
        enabled_mock.assert_called_once_with(switch_box)
        self.assertEqual([red_dot, "box_simulation_region_selector", switch_box, quick],
                         [c.args[0] for c in click_box_mock.call_args_list])

    def test_flow_switch_box_missing_skips_toggle(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")
        find_map = {"simulation_level5": level5, "simulation_quick_battle": quick}
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: find_map.get(name)), \
                patch.object(self.task, "get_box_by_name", return_value=None), \
                patch.object(self.task, "is_feature_enabled",
                             side_effect=AssertionError("区域缺失时不应做判态")), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "dismiss_all_popups"):
            self.task._do_simulation_flow()
        self.assertEqual([red_dot, "box_simulation_region_selector", quick],
                         [c.args[0] for c in click_box_mock.call_args_list])

    def test_simulation_screen_registered(self):
        self.assertIn("simulation_room", self.task.screens)
        self.assertEqual(["simulation_mark"], self.task.screens["simulation_room"]["features"],
                         "判据只有室徽：超频更新弹窗由入口流程在判定前关掉")

    def test_simulation_screen_matched_by_mark(self):
        def find_feature(name, *args, **kwargs):
            return Box(1172, 680, 96, 93, confidence=1,
                       name=name) if name == "simulation_mark" else None

        with patch.object(self.task, "_find_feature_cached", side_effect=find_feature):
            self.assertTrue(self.task.is_screen("simulation_room"))

    def test_simulation_screen_not_matched_without_evidence(self):
        with patch.object(self.task, "_find_feature_cached", return_value=None):
            self.assertFalse(self.task.is_screen("simulation_room"))


class TestDailyTaskArkIntegration(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def test_daily_includes_failed_towers_in_final_notification(self):
        from ok.test import ok

        from src.tasks.DailyTask import DailyTask
        daily = DailyTask(og.executor, None)
        daily.after_init(executor=ok.task_executor, scene=ok.task_executor.scene)
        _isolate_task_config(daily, 'DailyTask')
        daily.config["收获"] = False
        daily.config["方舟"] = True
        ark = self.task
        ark.failed_towers = []

        def fake_run_task_by_class(cls):
            if cls is ArkTask:
                ark.failed_towers = [1, 4, 1]
                if pending:
                    ark._report_result("拦截战", "未完成")

        for pending in (False, True):
            with self.subTest(pending=pending), \
                    patch.object(daily, "ensure_screen", return_value=True), \
                    patch.object(daily, "run_task_by_class", side_effect=fake_run_task_by_class), \
                    patch.object(daily, "get_task_by_class", return_value=ark), \
                    patch.object(daily, "_daily_end_flow"), \
                    patch.object(daily, "log_info") as log_mock:
                daily.run()
                notices = [c.args[0] for c in log_mock.call_args_list if c.kwargs.get("notify")]
                summary = "日常已结束，拦截战（未完成）。" if pending else "日常完成。"
                self.assertEqual([f"{summary}\n今日企业塔战斗失败：极乐净土、朝圣者/超标准，请手动处理"], notices)
                self.assertEqual(("拦截战",) if pending else (), daily.last_issues)


class TestEnsureLobby(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.stack = ExitStack()
        self.stack.enter_context(patch.object(self.task, "dismiss_all_popups", return_value=True))
        self.stack.enter_context(patch.object(self.task, "find_one", return_value=None))
        self.stack.enter_context(patch.object(self.task, "current_screen", return_value=None))
        self.stack.enter_context(patch.object(self.task, "is_screen", return_value=False))
        self.stack.enter_context(patch.object(self.task, "_recover_to_lobby", return_value=True))
        self.lobby_mock = self.stack.enter_context(
            patch.object(self.task, "wait_until_lobby_after_start", return_value=True))
        self.transition_mock = self.stack.enter_context(patch.object(self.task, "transition"))
        self.shot_mock = self.stack.enter_context(patch.object(self.task, "save_failure_screenshot"))
        self.addCleanup(self.stack.close)

    def test_already_on_lobby_returns_immediately(self):
        with patch.object(self.task, "wait_screen", return_value=True):
            self.assertTrue(self.task.ensure_screen("lobby", raise_on_fail=False))
        self.lobby_mock.assert_not_called()
        self.transition_mock.assert_not_called()

    def test_zero_click_tail_confirms_after_cold_start(self):
        with patch.object(self.task, "wait_screen", side_effect=[False, False, True]):
            self.assertTrue(self.task.ensure_screen("lobby", raise_on_fail=False))
        self.lobby_mock.assert_called_once()
        self.transition_mock.assert_not_called()

    def test_tail_confirm_failure_returns_false_when_asked(self):
        with patch.object(self.task, "wait_screen", return_value=False):
            self.assertFalse(self.task.ensure_screen("lobby", raise_on_fail=False))
        self.transition_mock.assert_not_called()

    def test_tail_confirm_failure_raises_by_default(self):
        with patch.object(self.task, "wait_screen", return_value=False):
            with self.assertRaises(WaitFailedException):
                self.task.ensure_screen("lobby")


class TestNavToArk(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')

    def _patch_common(self, wait_screen_side_effect, find_one_box=None, current_screen=None,
                      recover=True, on_login=False):
        stack = ExitStack()
        stack.enter_context(patch.object(self.task, "wait_screen",
                                         side_effect=wait_screen_side_effect))
        stack.enter_context(patch.object(self.task, "dismiss_all_popups", return_value=True))
        stack.enter_context(patch.object(self.task, "find_one", return_value=find_one_box))
        stack.enter_context(patch.object(self.task, "current_screen",
                                         return_value=current_screen))
        stack.enter_context(patch.object(self.task, "is_screen",
                                         side_effect=lambda name: name == "login_page" and on_login))
        recover_mock = stack.enter_context(patch.object(self.task, "_recover_to_lobby",
                                                        return_value=recover))
        lobby_mock = stack.enter_context(
            patch.object(self.task, "wait_until_lobby_after_start", return_value=True))
        transition_mock = stack.enter_context(patch.object(self.task, "transition"))
        return stack, recover_mock, lobby_mock, transition_mock

    def test_animation_tolerance_ark_hit_after_first_wait(self):
        with patch.object(self.task, "wait_screen", return_value=True) as wait_mock, \
                patch.object(self.task, "is_screen", return_value=False) as screen_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "transition") as transition_mock:
            self.task._nav_to_ark()
        self.assertEqual([call("ark"), call("lobby")], screen_mock.call_args_list)
        assert_called_once_semantic(wait_mock, "ark")
        dismiss_mock.assert_not_called()
        transition_mock.assert_not_called()

    def test_animation_tolerance_ark_hit_after_popup_dismiss(self):
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common([False, True])
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_not_called()
        lobby_mock.assert_not_called()
        transition_mock.assert_not_called()

    def test_in_app_screen_without_back_home_is_not_cold_start(self):
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common(
            [False, False], find_one_box=None, current_screen="simulation_room")
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_called_once()
        lobby_mock.assert_not_called()
        assert_called_once_semantic(transition_mock, "ark", click_feature="ark")

    def test_true_cold_start_goes_to_lobby_wait(self):
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common(
            [False, False], find_one_box=None, current_screen=None)
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_not_called()
        lobby_mock.assert_called_once()
        assert_called_once_semantic(transition_mock, "ark", click_feature="ark")

    def test_login_page_anchor_skips_recovery(self):
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common(
            [False, False], find_one_box=Box(0, 0, 10, 10), current_screen="login_page",
            on_login=True)
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_not_called()
        lobby_mock.assert_called_once()
        assert_called_once_semantic(transition_mock, "ark", click_feature="ark")

    def test_cold_start_lobby_wait_failure_raises(self):
        stack, recover_mock, lobby_mock, _ = self._patch_common(
            [False, False], find_one_box=None, current_screen=None)
        lobby_mock.return_value = False
        with stack:
            with self.assertRaises(WaitFailedException):
                self.task._nav_to_ark()

    def test_back_or_home_button_takes_recover_path(self):
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common(
            [False, False], find_one_box=Box(0, 0, 10, 10), current_screen=None)
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_called_once()
        lobby_mock.assert_not_called()
        transition_mock.assert_called_once()


class TestArkTaskRookieArena(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False
        self.task.config["拦截战"] = False
        self.task.config["异常拦截战"] = False
        self.task.config["新人竞技场"] = True
        self.task.config["对手选择策略"] = self.task.default_config["对手选择策略"]
        self.task.config["特殊竞技场"] = False
        self.task.config["收取排名奖励"] = False
        self.task.config["冠军竞技场"] = False
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        self.task.failed_towers = []
        exit_patcher = patch.object(self.task, "_exit_to_lobby")
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_disabled(self):
        self.task.config["新人竞技场"] = False
        with patch.object(self.task, "_do_rookie_arena_flow", side_effect=AssertionError("不应执行新人竞技场流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("rookie_arena", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("rookie_arena", "day")
        with patch.object(self.task, "_do_rookie_arena_flow", side_effect=AssertionError("不应执行新人竞技场流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertTrue(self.task.is_done("rookie_arena", "day"))

    def test_success_marks_done(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_rookie_arena_flow") as flow_mock:
            self.task.run()
        flow_mock.assert_called_once()
        self.assertTrue(self.task.is_done("rookie_arena", "day"))

    def test_failure_not_marked_done(self):
        with patch.object(self.task, "try_step", side_effect=[True, False]):
            self.task.run()
        self.assertFalse(self.task.is_done("rookie_arena", "day"))

    def _common_encounter(self):
        return Box(1800, 600, 120, 40, confidence=1, name="box_rookie_arena_o1_free_encounter")

    def _flow_patches(self, encounter_side_effect, enabled_side_effect, battle_result):
        toggle = Box(700, 1150, 80, 40, confidence=1, name="box_rookie_arena_quick_battle_feature")
        settle = Box(1280, 1200, 100, 50, confidence=1, name="box_battle_finish_text")
        encounters = iter(encounter_side_effect)

        def get_box(name, *args, **kwargs):
            if name == "box_rookie_arena_o1_free_encounter":
                return next(encounters)
            return toggle

        def fake_wait_until(condition, time_out=0, pre_action=None, post_action=None, settle_time=-1, raise_if_not_found=False):
            if settle_time == 0:
                return True
            return condition()

        stack = ExitStack()
        stack.enter_context(patch.object(self.task, "_nav_to_arena"))
        wait_mock = stack.enter_context(patch.object(self.task, "wait_until", side_effect=fake_wait_until))
        enabled_mock = stack.enter_context(patch.object(self.task, "is_feature_enabled", side_effect=enabled_side_effect))
        click_feature_mock = stack.enter_context(patch.object(self.task, "wait_click_feature"))
        stack.enter_context(patch.object(self.task, "wait_feature", return_value=Box(900, 200, 600, 400, confidence=1, name="rookie_arena_battle_modal")))
        stack.enter_context(patch.object(self.task, "get_box_by_name", side_effect=get_box))
        click_box_mock = stack.enter_context(patch.object(self.task, "click_box"))
        stack.enter_context(patch.object(self.task, "wait_battle_finish", return_value=(battle_result, settle)))
        stack.enter_context(patch.object(self.task, "assert_screen", return_value=True))
        return stack, wait_mock, enabled_mock, click_feature_mock, click_box_mock, toggle, settle

    def test_flow_success_strategy_off(self):
        self.task.config["对手选择策略"] = False
        encounter = self._common_encounter()
        stack, wait_mock, enabled_mock, click_feature_mock, click_box_mock, toggle, settle = \
            self._flow_patches([encounter, encounter], [True, True, False, False], "success")
        with stack:
            self.task._do_rookie_arena_flow(_RookieRun())
        self.assertEqual(0, wait_mock.call_args_list[0].kwargs["settle_time"])
        self.assertEqual([1, 1], [c.kwargs["settle_time"] for c in wait_mock.call_args_list[1:]])
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["rookie_arena", "common_back", "common_back"], clicked)
        self.assertEqual(["box_rookie_arena_o3_free_encounter", toggle, "box_rookie_arena_quick_battle", settle],
                         [c.args[0] for c in click_box_mock.call_args_list])
        self.assertEqual(4, enabled_mock.call_count)

    def test_flow_toggle_enabled_skips_activation(self):
        self.task.config["对手选择策略"] = False
        encounter = self._common_encounter()
        stack, _, _, _, click_box_mock, _, settle = \
            self._flow_patches([encounter, encounter], [True, True, True, False], "success")
        with stack:
            self.task._do_rookie_arena_flow(_RookieRun())
        self.assertEqual(["box_rookie_arena_o3_free_encounter", "box_rookie_arena_quick_battle", settle],
                         [c.args[0] for c in click_box_mock.call_args_list])

    def test_target_free_badge_missing_or_disabled_never_enters_battle(self):
        self._mock_rookie_navigation()
        with patch.object(self.task, "_rookie_free_available", side_effect=[True]), \
                patch.object(self.task, "_rookie_arena_pick_opponent", return_value=_RookieOpponent(2, 100000, 70500)), \
                patch.object(self.task, "get_box_by_name", side_effect=self._cp_boxes), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "_rookie_arena_fight") as fight:
            self.task._do_rookie_arena()
        fight.assert_not_called()
        self.assertFalse(self.task.is_done("rookie_arena", "day"))
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            with self.assertRaises(WaitFailedException):
                self.task._rookie_free_available()

    def test_flow_no_free_encounter_backs_out(self):
        stack, race_mock, enabled_mock, click_feature_mock, click_box_mock, _, _ = \
            self._flow_patches([self._common_encounter()], [False], "success")
        with stack:
            self.task._do_rookie_arena_flow(_RookieRun())
        self.assertEqual(1, enabled_mock.call_count)
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["rookie_arena", "common_back", "common_back"], clicked)
        click_box_mock.assert_not_called()

    def test_flow_marks_complete_when_season_closed(self):
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value="closed") as race_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "get_box_by_name", side_effect=AssertionError("休赛期不应读取对手区域")), \
                patch.object(self.task, "assert_screen", return_value=True) as assert_mock:
            self.task._do_rookie_arena_flow(_RookieRun())
        race_mock.assert_called_once()
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["rookie_arena", "common_back"], clicked)
        self.assertEqual(["ark"], [c.args[0] for c in assert_mock.call_args_list])

    def test_flow_raises_when_neither_entered_nor_closed(self):
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value=None), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "assert_screen"):
            with self.assertRaises(WaitFailedException):
                self.task._do_rookie_arena_flow(_RookieRun())

    def test_flow_battle_timeout_raises_for_retry(self):
        encounter = self._common_encounter()
        self.task.config["对手选择策略"] = False
        stack, _, _, _, _, _, _ = self._flow_patches([encounter], [True, True, True], None)
        with stack:
            with self.assertRaises(WaitFailedException):
                self.task._do_rookie_arena_flow(_RookieRun())

    def _cp_boxes(self, name):
        return Box(0, 0, 10, 10, confidence=1, name=name)

    def _ocr_texts(self, *args, **kwargs):
        box = kwargs.get("box")
        name = getattr(box, "name", "") or ""
        if "player" in name:
            return [Box(0, 0, 10, 10, confidence=1, name="100000")]
        tail = name.split("_")[-2] if name.endswith("_cp") else ""
        return [Box(0, 0, 10, 10, confidence=1, name=str(self._opponent_values.get(tail, 90000)))]

    def _poll(self, rounds=2):
        clock = self.enterContext(patch("src.tasks.base._screen.time"))
        now = [0.0]
        clock.monotonic.side_effect = lambda: now[0]

        def wait(condition, **kwargs):
            for _ in range(rounds):
                now[0] += 0.5
                if value := condition():
                    return value
            return None

        self.enterContext(patch.object(self.task, "wait_until", side_effect=wait))

    def test_pick_opponent_strategy_off(self):
        self.task.config["对手选择策略"] = False
        with patch.object(self.task, "ocr", side_effect=AssertionError("策略关闭时不应 OCR")):
            self.assertEqual(_RookieOpponent(3), self.task._rookie_arena_pick_opponent(set()))

    def test_pick_opponent_picks_first_stable_beatable(self):
        self._poll()
        self._opponent_values = {"o1": 90000, "o2": 80000, "o3": 20000}
        with patch.object(self.task, "get_box_by_name", side_effect=self._cp_boxes), \
                patch.object(self.task, "ocr", side_effect=self._ocr_texts) as ocr:
            self.assertEqual(_RookieOpponent(2, 100000, 80000), self.task._rookie_arena_pick_opponent(set()))
        self.assertEqual(6, ocr.call_count)

    def test_pick_opponent_threshold_strictly_greater(self):
        self._poll()
        self._opponent_values = {"o1": 84600, "o2": 84599, "o3": 999999}
        with patch.object(self.task, "get_box_by_name", side_effect=self._cp_boxes), \
                patch.object(self.task, "ocr", side_effect=self._ocr_texts):
            self.assertEqual(_RookieOpponent(2, 100000, 84599), self.task._rookie_arena_pick_opponent(set()))

    def test_short_read_on_first_frame_does_not_select_stronger_opponent(self):
        self._poll(3)
        with patch.object(self.task, "_rookie_arena_read_cp",
                          side_effect=[100000, 17800, 100000, 178000, 61000, 100000, 178000, 61000]):
            self.assertEqual(_RookieOpponent(2, 100000, 61000), self.task._rookie_arena_pick_opponent(set()))

    def test_defeated_power_is_skipped_even_when_slot_changes(self):
        self._poll()
        with patch.object(self.task, "_rookie_arena_read_cp", side_effect=[100000, 70000, 50000] * 2):
            self.assertEqual(_RookieOpponent(2, 100000, 50000), self.task._rookie_arena_pick_opponent({70000}))

    def test_cp_rejects_ambiguous_or_low_confidence_values(self):
        def text(value, confidence=1):
            return Box(0, 0, 10, 10, confidence=confidence, name=value)

        for boxes in ([], [text("0")], [text("20O01")], [text("20"), text("512")], [text("267435", 0.6)]):
            with self.subTest(boxes=boxes), patch.object(self.task, "ocr", return_value=boxes):
                self.assertIsNone(self.task._rookie_cp_value(self._cp_boxes("cp"), 2.5))

    def test_pick_opponent_player_cp_unreadable_does_not_fallback(self):
        self._poll()
        with patch.object(self.task, "get_box_by_name", side_effect=self._cp_boxes), \
                patch.object(self.task, "ocr", return_value=[]):
            self.assertIsNone(self.task._rookie_arena_pick_opponent(set()))
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            self.assertIsNone(self.task._rookie_arena_pick_opponent(set()))

    def test_weak_ocr_on_one_strong_row_refreshes_then_only_fights_verified_target(self):
        self._mock_rookie_navigation()
        self._poll(15)
        run = _RookieRun()
        actions = []
        readings = iter([0.899] * 9 + [0.95] + [0.899] * 5)

        def read(*, box, **kwargs):
            if "player" in box.name:
                value, score = "2848754", 1.0
            elif "o1_cp" in box.name:
                value, score = "3348064", 1.0
            elif "o2_cp" in box.name:
                value, score = ("2000000", 1.0) if actions else ("3811841", next(readings))
            else:
                value, score = "2587008", 1.0
            return [Box(0, 0, 10, 10, confidence=score, name=value)]

        with patch.object(self.task, "_rookie_free_available", side_effect=[True, True, False]), \
                patch.object(self.task, "get_box_by_name", side_effect=self._cp_boxes), \
                patch.object(self.task, "ocr", side_effect=read), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "_rookie_refresh_opponents", side_effect=lambda: actions.append("刷新") or True), \
                patch.object(self.task, "_rookie_arena_fight", side_effect=lambda target, run: actions.append(target)):
            self.task._do_rookie_arena_flow(run)
        self.assertEqual(["刷新", _RookieOpponent(2, 2848754, 2000000)], actions)
        self.assertFalse(run.pending)

    def test_partial_reads_cannot_select_unverified_opponent_or_refresh_on_blank_list(self):
        self._poll()
        for frame in ([100000, None, None, None], [None]):
            with self.subTest(frame=frame), patch.object(self.task, "_rookie_arena_read_cp", side_effect=frame * 2):
                self.assertIsNone(self.task._rookie_arena_pick_opponent(set()))
        with patch.object(self.task, "_rookie_arena_read_cp", side_effect=[100000, None, 60000] * 2):
            self.assertEqual(_RookieOpponent(2, 100000, 60000), self.task._rookie_arena_pick_opponent(set()))

    def test_unstable_partial_list_does_not_trigger_refresh(self):
        self._poll()
        with patch.object(self.task, "_rookie_arena_read_cp",
                          side_effect=[100000, None, 90000, 98000, 100000, None, 96000, 98000]):
            self.assertIsNone(self.task._rookie_arena_pick_opponent(set()))

    def test_partial_list_waits_for_late_verified_opponent_before_refreshing(self):
        self._poll(4)
        frames = [100000, 90000, None, 98000] * 2 + [100000, 90000, 60000] * 2
        with patch.object(self.task, "_rookie_arena_read_cp", side_effect=frames):
            self.assertEqual(_RookieOpponent(2, 100000, 60000), self.task._rookie_arena_pick_opponent(set()))

    def test_lost_player_reading_invalidates_previous_partial_list(self):
        self._poll(3)
        frames = [100000, 90000, None, 98000] * 2 + [None]
        with patch.object(self.task, "_rookie_arena_read_cp", side_effect=frames):
            self.assertIsNone(self.task._rookie_arena_pick_opponent(set()))

    def test_low_confidence_weak_opponent_cannot_be_challenged(self):
        self._mock_rookie_navigation()
        self._poll()
        self._opponent_values = {"o1": 90000, "o2": 50000, "o3": 96000}

        def read(**kwargs):
            boxes = self._ocr_texts(**kwargs)
            if "o2_cp" in kwargs["box"].name:
                boxes[0].confidence = 0.899
            return boxes

        with patch.object(self.task, "get_box_by_name", side_effect=self._cp_boxes), \
                patch.object(self.task, "ocr", side_effect=read), \
                patch.object(self.task, "_rookie_free_available", side_effect=[True, True]), \
                patch.object(self.task, "_rookie_refresh_opponents", return_value=False) as refresh, \
                patch.object(self.task, "_rookie_arena_fight") as fight, self.task._collect_issues() as issues:
            self.task._do_rookie_arena()
        refresh.assert_called_once_with()
        fight.assert_not_called()
        self.assertFalse(self.task.is_done("rookie_arena"))
        self.assertEqual({"新人竞技场": "未完成"}, issues)

    def _mock_rookie_navigation(self):
        self.enterContext(patch.object(self.task, "_nav_to_arena"))
        self.enterContext(patch.object(self.task, "_click_entry_race_closed", return_value="entered"))
        self.enterContext(patch.object(self.task, "_back_through_screens"))

    def test_refresh_until_limit_leaves_task_pending(self):
        self._mock_rookie_navigation()
        self._poll()
        self._opponent_values = {"o1": 90000, "o2": 90000, "o3": 90000}
        with patch.object(self.task, "get_box_by_name", side_effect=self._cp_boxes), \
                patch.object(self.task, "ocr", side_effect=self._ocr_texts), \
                patch.object(self.task, "_rookie_free_available", side_effect=[True] * 12), \
                patch.object(self.task, "_rookie_arena_fight") as fight, \
                patch.object(self.task, "_rookie_refresh_opponents", return_value=True) as refresh:
            self.task._do_rookie_arena()
        self.assertEqual(10, refresh.call_count)
        fight.assert_not_called()
        self.assertFalse(self.task.is_done("rookie_arena", "day"))

    def test_modal_mismatch_or_missing_aborts_before_start(self):
        for pair in ((100000, 160000), (99000, 60000), None):
            run = _RookieRun()
            with self.subTest(pair=pair), patch.object(self.task, "_wait_outcome", return_value=pair), \
                    patch.object(self.task, "click_box") as click, patch.object(self.task, "find_one"), \
                    patch.object(self.task, "wait_feature"), patch.object(self.task, "wait_until"), \
                    patch.object(self.task, "box_of_screen_scaled", return_value="close"), \
                    patch.object(self.task, "wait_battle_finish") as battle:
                self.task._rookie_arena_fight(_RookieOpponent(2, 100000, 60000), run)
            self.assertEqual(["box_rookie_arena_o2_free_encounter", "close"], [c.args[0] for c in click.call_args_list])
            battle.assert_not_called()
            self.assertTrue(run.refresh_reason)

    def test_failed_fight_refreshes_before_next_choice(self):
        self._mock_rookie_navigation()
        run = _RookieRun()
        actions = []
        def pick(blocked):
            actions.append(("pick", set(blocked)))
            return _RookieOpponent(1, 100000, 60000) if not blocked else _RookieOpponent(2, 100000, 55000)

        with patch.object(self.task, "_rookie_free_available", side_effect=[True, True, False]), \
                patch.object(self.task, "_rookie_arena_pick_opponent", side_effect=pick), \
                patch.object(self.task, "_rookie_refresh_opponents", side_effect=lambda: actions.append("refresh") or True), \
                patch.object(self.task, "_wait_outcome", side_effect=[(100000, 60000), (100000, 55000)]), \
                patch.object(self.task, "get_box_by_name", side_effect=self._cp_boxes), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "wait_feature"), patch.object(self.task, "click_box"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "wait_battle_finish", side_effect=[("failed", "back"), ("success", "ok")]):
            self.task._do_rookie_arena_flow(run)
        self.assertEqual([("pick", set()), "refresh", ("pick", {60000})], actions)
        self.assertFalse(run.pending)

    def test_failed_fight_no_free_or_refresh_stalled(self):
        self.task.config["对手选择策略"] = False
        for free in (False, True):
            run = _RookieRun()
            encounter = self._common_encounter()
            stack, _, _, _, clicks, _, _ = self._flow_patches([encounter] * 2, [True, True, True, free], "failed")
            with self.subTest(free=free), stack, \
                    patch.object(self.task, "_rookie_refresh_opponents", return_value=False) as refresh:
                self.task._do_rookie_arena_flow(run)
            self.assertEqual(int(free), refresh.call_count)
            self.assertEqual(free, run.pending)
            self.assertEqual(1, sum(c.args[0] == "box_rookie_arena_quick_battle" for c in clicks.call_args_list))

    def test_refresh_requires_changed_stable_rows(self):
        a = [np.full((8, 8, 3), 100, np.uint8) for _ in range(3)]
        b = [a[0], a[1], np.full_like(a[2], 200)]
        self._poll(5)
        for frames, expected in [([a] * 6, False), ([a, a, None, b, b, b], True)]:
            with patch.object(self.task, "_rookie_roster", side_effect=frames), \
                    patch.object(self.task, "is_screen", return_value=True), \
                    patch.object(self.task, "wait_click_feature") as refresh:
                self.assertEqual(expected, self.task._rookie_refresh_opponents())
            refresh.assert_called_once_with("rookie_arena_refresh", raise_if_not_found=True, after_sleep=0.5)


class TestArkTaskSpecialArena(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False
        self.task.config["拦截战"] = False
        self.task.config["异常拦截战"] = False
        self.task.config["新人竞技场"] = False
        self.task.config["对手选择策略"] = self.task.default_config["对手选择策略"]
        self.task.config["特殊竞技场"] = True
        self.task.config["收取排名奖励"] = False
        self.task.config["冠军竞技场"] = False
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        self.task.failed_towers = []
        exit_patcher = patch.object(self.task, "_exit_to_lobby")
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_disabled(self):
        self.task.config["特殊竞技场"] = False
        with patch.object(self.task, "_do_special_arena_flow", side_effect=AssertionError("不应执行特殊竞技场流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("special_arena", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("special_arena", "day")
        with patch.object(self.task, "_do_special_arena_flow", side_effect=AssertionError("不应执行特殊竞技场流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertTrue(self.task.is_done("special_arena", "day"))

    def test_success_marks_done(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_special_arena_flow") as flow_mock:
            self.task.run()
        flow_mock.assert_called_once()
        self.assertTrue(self.task.is_done("special_arena", "day"))

    def test_failure_not_marked_done(self):
        with patch.object(self.task, "try_step", side_effect=[True, False]):
            self.task.run()
        self.assertFalse(self.task.is_done("special_arena", "day"))

    def test_flow_claims_reward_and_backs_out(self):
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value=True) as race_mock, \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "assert_screen", return_value=True) as assert_mock:
            self.task._do_special_arena_flow()
        race_mock.assert_called_once()
        self.assertEqual(["box_special_arena_reward"], [c.args[0] for c in click_box_mock.call_args_list])
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["special_arena", "special_arena_reward_claim", "common_back", "common_back"], clicked)
        dismiss_mock.assert_called_once()
        self.assertEqual(["arena", "ark"], [c.args[0] for c in assert_mock.call_args_list])

    def test_flow_marks_complete_when_season_closed(self):
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value="closed") as race_mock, \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "assert_screen", return_value=True) as assert_mock:
            self.task._do_special_arena_flow()
        race_mock.assert_called_once()
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["special_arena", "common_back"], clicked)
        click_box_mock.assert_not_called()
        dismiss_mock.assert_not_called()
        self.assertEqual(["ark"], [c.args[0] for c in assert_mock.call_args_list])

    def test_flow_raises_when_neither_entered_nor_closed(self):
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value=None), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "assert_screen"):
            with self.assertRaises(WaitFailedException):
                self.task._do_special_arena_flow()

    def test_hit_season_end_banner_matches_keyword(self):
        from src.tasks.ArkTask import _SEASON_END_BANNER_BOX, _SEASON_END_PATTERN
        self.assertEqual("赛季已结束", _SEASON_END_PATTERN.pattern)
        self.assertEqual((0.36, 0.43, 0.64, 0.57), _SEASON_END_BANNER_BOX)
        x, y, to_x, to_y = _SEASON_END_BANNER_BOX
        with patch.object(self.task, "ocr", return_value=[object()]) as ocr_mock:
            self.assertTrue(self.task._hit_season_end_banner())
        call = ocr_mock.call_args_list[0].kwargs
        self.assertEqual(_SEASON_END_PATTERN, call["match"])
        self.assertEqual((x, y, to_x, to_y), (call["x"], call["y"], call["to_x"], call["to_y"]))
        with patch.object(self.task, "ocr", return_value=[]):
            self.assertFalse(self.task._hit_season_end_banner())

    def test_season_end_pattern_tolerates_trailing_punctuation(self):
        from ok.feature.Box import Box, find_boxes_by_name

        from src.tasks.ArkTask import _SEASON_END_PATTERN
        boxes = [Box(0, 0, 100, 20, confidence=1, name="赛季已结束。")]
        self.assertEqual(1, len(find_boxes_by_name(boxes, _SEASON_END_PATTERN)))
        self.assertEqual([], find_boxes_by_name(boxes, ["赛季已结束"]))

    def test_race_primitive_clicks_entry_then_races(self):
        clock = [0.0]
        with patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "_hit_season_end_banner", side_effect=[False, True]), \
                patch.object(self.task, "is_screen", side_effect=[False]) as screen_mock:
            captured = {}

            def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):
                captured["pre_action"] = pre_action
                captured["settle_time"] = kwargs.get("settle_time")
                clock[0] = 6.0
                for _ in range(2):
                    result = condition()
                    if result is not None:
                        return result
                return None

            with patch.object(self.task, "wait_until", side_effect=fake_wait_until), \
                    patch("src.tasks.ArkTask.time.time", side_effect=lambda: clock[0]):
                result = self.task._click_entry_race_closed("special_arena", "special_arena")
        self.assertEqual(1, click_mock.call_count)
        self.assertEqual("special_arena", click_mock.call_args_list[0].args[0])
        self.assertEqual(0, click_mock.call_args_list[0].kwargs["after_sleep"])
        self.assertEqual("closed", result)
        self.assertEqual(0, captured["settle_time"])
        self.assertEqual(1, screen_mock.call_count)

    def test_race_primitive_waits_animation_before_screen_verdict(self):
        clock = [0.0]
        with patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "_hit_season_end_banner", return_value=False), \
                patch.object(self.task, "is_screen", return_value=True) as screen_mock:
            captured = {}

            def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):
                captured["condition"] = condition
                captured["pre_action"] = pre_action
                return

            with patch.object(self.task, "wait_until", side_effect=fake_wait_until), \
                    patch("src.tasks.ArkTask.time.time", side_effect=lambda: clock[0]):
                self.task._click_entry_race_closed("special_arena", "special_arena")
                race = captured["condition"]
                clock[0] = 1.0
                self.assertIsNone(race())
                self.assertEqual(0, screen_mock.call_count)
                clock[0] = 3.0
                self.assertTrue(race())
        self.assertEqual(1, screen_mock.call_count)

    def test_race_primitive_reclicks_once_when_stalled(self):
        time_calls = []

        def fake_time():
            t = (0.0, 6.0, 12.0, 30.0)[min(len(time_calls), 3)]
            time_calls.append(t)
            return t

        with patch.object(self.task, "wait_click_feature") as click_mock:
            captured = {}

            def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):
                captured["pre_action"] = pre_action
                return

            with patch.object(self.task, "wait_until", side_effect=fake_wait_until), \
                    patch("src.tasks.ArkTask.time.time", side_effect=fake_time):
                self.task._click_entry_race_closed("special_arena", "special_arena")
            pre = captured["pre_action"]
            pre()
            pre()
        self.assertEqual(2, click_mock.call_count)
        self.assertEqual("special_arena", click_mock.call_args_list[1].args[0])
        self.assertEqual(0, click_mock.call_args_list[1].kwargs["after_sleep"])


class TestArkTaskSeasonEndBannerRealFrame(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    FRAME = 'tests/images/arena_season_end.png'

    def test_banner_hit_on_real_frame(self):
        frame = cv2.imread(self.FRAME)
        self.assertIsNotNone(frame)
        with patch.object(type(self.task.executor), "frame", new_callable=PropertyMock, return_value=frame):
            self.assertTrue(self.task._hit_season_end_banner())


class TestArkTaskRankingReward(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False
        self.task.config["拦截战"] = False
        self.task.config["异常拦截战"] = False
        self.task.config["新人竞技场"] = False
        self.task.config["特殊竞技场"] = False
        self.task.config["收取排名奖励"] = True
        self.task.config["冠军竞技场"] = False
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        exit_patcher = patch.object(self.task, "_exit_to_lobby")
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_disabled(self):
        self.task.config["收取排名奖励"] = False
        with patch.object(self.task, "_do_ranking_reward_flow", side_effect=AssertionError("不应执行收取排名奖励流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("ranking_reward", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("ranking_reward", "day")
        with patch.object(self.task, "_do_ranking_reward_flow", side_effect=AssertionError("不应执行收取排名奖励流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertTrue(self.task.is_done("ranking_reward", "day"))

    def test_success_marks_done(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_ranking_reward_flow") as flow_mock:
            self.task.run()
        flow_mock.assert_called_once()
        self.assertTrue(self.task.is_done("ranking_reward", "day"))

    def test_failure_not_marked_done(self):
        with patch.object(self.task, "try_step", side_effect=[True, False]):
            self.task.run()
        self.assertFalse(self.task.is_done("ranking_reward", "day"))

    def test_flow_no_red_dot_stays_at_ark(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "find_red_dot", return_value=None) as red_dot_mock, \
                patch.object(self.task, "transition", side_effect=AssertionError("无红点时不应进入排名界面")), \
                patch.object(self.task, "click_box", side_effect=AssertionError("无红点时不应点击")):
            self.task._do_ranking_reward_flow()
        red_dot_mock.assert_called_once_with("box_ark_ranking_badge")

    def test_flow_reward_unavailable_backs_out_without_claim(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        reward_box = Box(1800, 600, 120, 40, confidence=1, name="box_ark_ranking_reward_feature")
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "transition") as transition_mock, \
                patch.object(self.task, "get_box_by_name", return_value=reward_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False) as enabled_mock, \
                patch.object(self.task, "click_box", side_effect=AssertionError("不可用时不应点击奖励区域")), \
                patch.object(self.task, "dismiss_all_popups", side_effect=AssertionError("不可用时不应清弹窗")), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "assert_screen", return_value=True) as assert_mock:
            self.task._do_ranking_reward_flow()
        assert_called_once_semantic(transition_mock, "ark_ranking", click_feature="ark_ranking")
        enabled_mock.assert_called_once_with(reward_box)
        assert_called_once_semantic(click_mock, "common_back", raise_if_not_found=True)
        assert_mock.assert_called_once_with("ark")

    def test_flow_reward_region_missing_treated_unavailable(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "transition"), \
                patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")), \
                patch.object(self.task, "is_feature_enabled", side_effect=AssertionError("区域缺失时不应判态")), \
                patch.object(self.task, "click_box", side_effect=AssertionError("区域缺失时不应点击")), \
                patch.object(self.task, "dismiss_all_popups", side_effect=AssertionError("区域缺失时不应清弹窗")), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "assert_screen", return_value=True):
            self.task._do_ranking_reward_flow()

    def test_flow_claims_reward_and_backs_out(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")
        reward_box = Box(1800, 600, 120, 40, confidence=1, name="box_ark_ranking_reward_feature")
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "find_red_dot", return_value=red_dot), \
                patch.object(self.task, "transition"), \
                patch.object(self.task, "get_box_by_name", return_value=reward_box), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "assert_screen", return_value=True) as assert_mock:
            self.task._do_ranking_reward_flow()
        assert_called_once_semantic(click_box_mock, reward_box)
        dismiss_mock.assert_called_once()
        assert_called_once_semantic(click_mock, "common_back", raise_if_not_found=True)
        assert_mock.assert_called_once_with("ark")

    def test_ranking_screen_registered(self):
        self.assertIn("ark_ranking", self.task.screens)
        self.assertEqual(["ark_ranking_page"], self.task.screens["ark_ranking"]["features"])


class TestArkTaskInterception(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False
        self.task.config["新人竞技场"] = False
        self.task.config["对手选择策略"] = self.task.default_config["对手选择策略"]
        self.task.config["特殊竞技场"] = False
        self.task.config["收取排名奖励"] = False
        self.task.config["冠军竞技场"] = False
        self.task.config["拦截战"] = False
        self.task.config["异常拦截战"] = False
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        exit_patcher = patch.object(self.task, "_exit_to_lobby")
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_both_disabled(self):
        with patch.object(self.task, "_do_interception_flow", side_effect=AssertionError("均关闭时不应执行流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("interception", "day"))

    def test_skip_when_both_enabled_mutual_exclusion(self):
        self.task.config["拦截战"] = True
        self.task.config["异常拦截战"] = True
        with patch.object(self.task, "_do_interception_flow", side_effect=AssertionError("互斥时不应执行流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "log_warning") as warning, \
                patch.object(self.task, "_nav_to_ark") as enter:
            self.task.run()
        self.assertFalse(self.task.is_completed())
        warning.assert_called_once()
        self.assertIn("不可同时开启", warning.call_args.args[0])
        enter.assert_not_called()
        self.assertFalse(self.task.is_done("interception", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("interception", "day")
        self.task.config["拦截战"] = True
        with patch.object(self.task, "_do_interception_flow", side_effect=AssertionError("不应执行拦截战流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertTrue(self.task.is_done("interception", "day"))
        self.assertTrue(self.task.is_completed())
        self.task.config["拦截战"] = False
        self.task.config["异常拦截战"] = True
        self.assertTrue(self.task.is_completed())
        self.task.clear_done("interception")
        self.assertFalse(self.task.is_completed())

    def test_success_marks_done(self):
        self.task.config["拦截战"] = True
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_interception_flow") as flow_mock:
            self.task.run()
        flow_mock.assert_called_once()
        self.assertTrue(self.task.is_done("interception", "day"))

    def test_failure_not_marked_done(self):
        self.task.config["拦截战"] = True
        with patch.object(self.task, "try_step", side_effect=[True, False]):
            self.task.run()
        self.assertFalse(self.task.is_done("interception", "day"))

    def test_flow_dispatches_to_common(self):
        self.task.config["拦截战"] = True
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "wait_until", return_value=True) as wait_mock, \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_do_common_interception") as common_mock, \
                patch.object(self.task, "_do_anomaly_interception", side_effect=AssertionError("不应执行异常个体流程")):
            self.task._do_interception_flow()
        common_mock.assert_called_once()
        self.assertEqual(2, wait_mock.call_args_list[0].kwargs["settle_time"])

    def test_flow_dispatches_to_anomaly(self):
        self.task.config["异常拦截战"] = True
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "wait_until", return_value=True) as wait_mock, \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_do_anomaly_interception") as anomaly_mock:
            self.task._do_interception_flow()
        anomaly_mock.assert_called_once()
        self.assertEqual(2, wait_mock.call_args_list[0].kwargs["settle_time"])

    def test_common_flow_finishes_when_both_battles_unavailable(self):
        self.task.config["拦截战"] = True
        quick = Box(1, 1, 10, 10, confidence=1, name="box_common_interception_quick_battle_feature")
        start = Box(2, 2, 10, 10, confidence=1, name="box_common_interception_start_battle_feature")
        with patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "transition"), \
                patch.object(self.task, "get_box_by_name", side_effect=[quick, quick, start]), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, False, False]) as enabled_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "_wait_interception_battle") as battle_mock, \
                patch.object(self.task, "_back_through_screens") as back_mock:
            self.task._do_common_interception()
        self.assertEqual([quick, quick, start], [c.args[0] for c in enabled_mock.call_args_list])
        assert_called_once_semantic(click_mock, quick)
        battle_mock.assert_called_once_with("common_interception_page")
        back_mock.assert_called_once_with("interception_page", "ark")

    def test_common_flow_switches_tab_when_on_anomaly(self):
        self.task.config["拦截战"] = True
        quick = Box(1, 1, 10, 10, confidence=1, name="box_common_interception_quick_battle_feature")
        start = Box(2, 2, 10, 10, confidence=1, name="box_common_interception_start_battle_feature")
        with patch.object(self.task, "is_screen", side_effect=[False, True]), \
                patch.object(self.task, "assert_screen") as assert_mock, \
                patch.object(self.task, "transition") as transition_mock, \
                patch.object(self.task, "get_box_by_name", side_effect=[quick, quick, start]), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, False, False]), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "_wait_interception_battle"), \
                patch.object(self.task, "_back_through_screens"):
            self.task._do_common_interception()
        assert_mock.assert_called_once_with("anomaly_interception_page")
        self.assertEqual("common_interception_disable", transition_mock.call_args_list[0].kwargs["click_feature"])

    def test_anomaly_flow_unavailable_returns_to_ark(self):
        self.task.config["异常拦截战"] = True
        enter = Box(3, 3, 10, 10, confidence=1, name="box_anomaly_interception_battle_enter")
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", return_value=enter), \
                patch.object(self.task, "wait_until", side_effect=[True, False]) as wait_mock, \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "_back_through_screens") as back_mock, \
                patch.object(self.task, "_match_anomaly_boss", side_effect=AssertionError("不可进入时不应匹配BOSS")), \
                patch.object(self.task, "transition", side_effect=AssertionError("不可进入时不应进入队伍选择")):
            self.task._do_interception()
            entry_available = wait_mock.call_args.args[0]()
        self.assertTrue(self.task.is_done("interception", "day"))
        self.assertEqual(8, wait_mock.call_args.kwargs["time_out"])
        self.assertEqual(1.5, wait_mock.call_args.kwargs["settle_time"])
        self.assertFalse(entry_available)
        back_mock.assert_called_once_with("ark")

    def test_anomaly_quick_only_stays_pending_until_rerun_after_manual_battle(self):
        self.task.config["异常拦截战"] = True
        self.task.config["只进行快速战斗"] = True
        enter = Box(3, 3, 10, 10, confidence=1, name="box_anomaly_interception_battle_enter")
        quick = Box(4, 4, 10, 10, confidence=1, name="box_anomaly_interception_quick_battle_feature")
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature") as entry, \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=[enter, quick, enter, quick, quick]), \
                patch.object(self.task, "wait_until", side_effect=[True, True, True, True]), \
                patch.object(self.task, "is_feature_enabled", side_effect=[False, True, False]), \
                patch.object(self.task, "_match_anomaly_boss"), \
                patch.object(self.task, "transition"), \
                patch.object(self.task, "_select_anomaly_team_if_configured"), \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_wait_interception_battle") as battle, \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "_back_through_screens") as back, \
                patch.object(self.task, "log_info") as log, self.task._collect_issues() as issues:
            self.task._do_interception()
            entry.assert_called_once()
            click.assert_not_called()
            back.assert_called_once_with("anomaly_interception_page", "ark")
            self.assertFalse(self.task.is_done("interception", "day"))
            self.assertFalse(self.task.is_completed())
            self.assertEqual({"拦截战": "未完成"}, issues)
            self.assertFalse(any(c.kwargs.get("notify") for c in log.call_args_list))
            self.assertTrue(any("手动挑战一次" in c.args[0] for c in log.call_args_list))

            self.task._do_interception()
        battle.assert_called_once_with("anomaly_interception_team_select_page")
        self.assertTrue(self.task.is_completed())
        self.assertEqual({}, issues)
        self.assertNotIn("拦截战", self.task.info)

    def test_anomaly_flow_quick_then_quick_only_ends(self):
        self.task.config["异常拦截战"] = True
        self.task.config["只进行快速战斗"] = True
        enter = Box(3, 3, 10, 10, confidence=1, name="box_anomaly_interception_battle_enter")
        quick = Box(4, 4, 10, 10, confidence=1, name="box_anomaly_interception_quick_battle_feature")
        max_btn = Box(5, 5, 10, 10, confidence=1, name="custom_quick_battle_max")
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=[enter, quick, quick]), \
                patch.object(self.task, "wait_until", side_effect=[True, True]), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, False]), \
                patch.object(self.task, "_match_anomaly_boss"), \
                patch.object(self.task, "transition"), \
                patch.object(self.task, "_select_anomaly_team_if_configured") as team_mock, \
                patch.object(self.task, "wait_feature") as page_mock, \
                patch.object(self.task, "find_one", return_value=max_btn) as find_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "_wait_interception_battle") as battle_mock, \
                patch.object(self.task, "_back_through_screens") as back_mock, \
                patch.object(self.task, "log_info") as log, self.task._collect_issues() as issues:
            self.task._do_interception()
        self.assertTrue(self.task.is_done("interception", "day"))
        self.assertEqual({}, issues)
        self.assertFalse(any(c.kwargs.get("notify") for c in log.call_args_list))
        team_mock.assert_called_once()
        assert_called_once_semantic(page_mock, "custom_quick_battle_page", raise_if_not_found=True, vertical_variance=0.03)
        assert_called_once_semantic(find_mock, "custom_quick_battle_max", vertical_variance=0.03, threshold=0.75)
        self.assertEqual([quick, max_btn, "box_custom_quick_battle_start"],
                         [c.args[0] for c in click_mock.call_args_list])
        battle_mock.assert_called_once_with("anomaly_interception_team_select_page")
        back_mock.assert_called_once_with("anomaly_interception_page", "ark")

    def test_anomaly_flow_quick_battle_without_max_still_starts(self):
        self.task.config["异常拦截战"] = True
        self.task.config["只进行快速战斗"] = True
        enter = Box(3, 3, 10, 10, confidence=1, name="box_anomaly_interception_battle_enter")
        quick = Box(4, 4, 10, 10, confidence=1, name="box_anomaly_interception_quick_battle_feature")
        with patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=[enter, quick, quick]), \
                patch.object(self.task, "wait_until", return_value=True), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, False]), \
                patch.object(self.task, "_match_anomaly_boss"), \
                patch.object(self.task, "transition"), \
                patch.object(self.task, "_select_anomaly_team_if_configured"), \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "_wait_interception_battle"), \
                patch.object(self.task, "_back_through_screens"):
            self.task._do_anomaly_interception()
        self.assertEqual([quick, "box_custom_quick_battle_start"],
                         [c.args[0] for c in click_mock.call_args_list])

    def test_select_anomaly_team_disabled_uses_team1_noop(self):
        self.task.config["异常拦截队伍配置"] = False
        with patch.object(self.task, "get_box_by_name", side_effect=AssertionError("关闭时不应取队伍区域")), \
                patch.object(self.task, "click_box", side_effect=AssertionError("关闭时不应点击队伍")):
            self.task._select_anomaly_team_if_configured()

    def test_select_anomaly_team_clicks_until_activated(self):
        self.task.config["异常拦截队伍配置"] = True
        self.task.config["BOSS选择"] = "镜像容器"
        self.task.config["镜像容器"] = "3"
        team_box = Box(5, 5, 10, 10, confidence=1, name="box_anomaly_interception_team3")
        with patch.object(self.task, "get_box_by_name", return_value=team_box), \
                patch.object(self.task, "is_feature_enabled", side_effect=[False, True]), \
                patch.object(self.task, "click_box") as click_mock:
            self.task._select_anomaly_team_if_configured()
        assert_called_once_semantic(click_mock, team_box)

    def test_match_anomaly_boss_noop_when_already_matching(self):
        self.task.config["BOSS选择"] = "克拉肯"
        object_box = Box(6, 6, 10, 10, confidence=1, name="box_anomaly_interception_object")
        with patch.object(self.task, "get_box_by_name", return_value=object_box), \
                patch.object(self.task, "ocr", return_value=True) as ocr_mock, \
                patch.object(self.task, "wait_click_feature", side_effect=AssertionError("已匹配时不应切换")):
            self.task._match_anomaly_boss()
        ocr_mock.assert_called_once()

    def test_match_anomaly_boss_switches_then_matches(self):
        self.task.config["BOSS选择"] = "死神"
        object_box = Box(6, 6, 10, 10, confidence=1, name="box_anomaly_interception_object")
        with patch.object(self.task, "get_box_by_name", return_value=object_box), \
                patch.object(self.task, "ocr", side_effect=[False, True]) as ocr_mock, \
                patch.object(self.task, "assert_screen") as check, \
                patch.object(self.task, "click_relative") as click_mock:
            self.task._match_anomaly_boss()
        self.assertEqual(2, ocr_mock.call_count)
        check.assert_called_once_with("anomaly_interception_page")
        click_mock.assert_called_once_with(0.593, 0.405, hcenter=True, after_sleep=1)

    def test_wait_interception_battle_confirm_and_return(self):
        confirm = Box(7, 7, 10, 10, confidence=1, name="confirm")
        with patch.object(self.task, "wait_battle_finish", return_value=("success", confirm)), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "assert_screen") as assert_mock:
            self.task._wait_interception_battle("common_interception_page")
        assert_called_once_semantic(click_mock, confirm)
        assert_called_once_semantic(assert_mock, "common_interception_page")

    def test_wait_interception_battle_timeout_raises(self):
        with patch.object(self.task, "wait_battle_finish", return_value=(None, None)), \
                patch.object(self.task, "click_box", side_effect=AssertionError("超时不应点击")):
            with self.assertRaises(WaitFailedException):
                self.task._wait_interception_battle("common_interception_page")

    def test_interception_screens_registered(self):
        self.assertIn("interception_page", self.task.screens)
        self.assertEqual(["common_interception_active"], self.task.screens["interception_page"]["features"])
        self.assertIn("anomaly_interception_page", self.task.screens)
        self.assertIn("common_interception_page", self.task.screens)
        self.assertIn("anomaly_interception_team_select_page", self.task.screens)


class TestArkTaskChampionArena(_DebugOffTestCase):
    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False
        self.task.config["拦截战"] = False
        self.task.config["异常拦截战"] = False
        self.task.config["新人竞技场"] = False
        self.task.config["特殊竞技场"] = False
        self.task.config["收取排名奖励"] = False
        self.task.config["冠军竞技场"] = True
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        self.task.failed_towers = []
        exit_patcher = patch.object(self.task, "_exit_to_lobby")
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_disabled(self):
        self.task.config["冠军竞技场"] = False
        with patch.object(self.task, "_do_champion_arena_cheer_flow", side_effect=AssertionError("不应执行应援流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("champion_arena", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("champion_arena", "day")
        with patch.object(self.task, "_do_champion_arena_cheer_flow", side_effect=AssertionError("不应执行应援流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertTrue(self.task.is_done("champion_arena", "day"))

    def test_success_marks_done(self):
        with patch.object(self.task, "_cheer_window", return_value=event_calendar.WindowState.OPEN), \
                patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_champion_arena_cheer_flow") as flow_mock:
            self.task.run()
        flow_mock.assert_called_once()
        self.assertTrue(self.task.is_done("champion_arena", "day"))

    def test_failure_not_marked_done(self):
        with patch.object(self.task, "_cheer_window", return_value=event_calendar.WindowState.OPEN), \
                patch.object(self.task, "try_step", side_effect=[True, False]) as step:
            self.task.run()
        self.assertEqual(step.call_count, 2)
        self.assertFalse(self.task.is_done("champion_arena", "day"))

    def test_closed_by_calendar_when_snapshot_unavailable(self):
        for snapshot in (None, event_calendar.CalendarSnapshot(fetched_at=0, events=(), status={})):
            with patch.object(event_calendar, "load_snapshot", return_value=snapshot):
                self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.UNKNOWN)

    def test_closed_by_calendar_when_no_betting_entry(self):
        snapshot = event_calendar.CalendarSnapshot(fetched_at=int(time.time()), events=(), status={'arena': [
            {'type': 'ArenaChampionSeason', 'start_time': '100', 'end_time': '200'},
            {'type': 'ArenaChampionBattle64', 'start_time': '100', 'end_time': '200'}]})
        with patch.object(event_calendar, "load_snapshot", return_value=snapshot):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.CLOSED)

    def test_closed_by_calendar_matches_any_betting_window(self):
        now = int(time.time())
        snapshot = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': str(now - 200), 'end_time': str(now - 100)},
            {'type': 'ArenaChampionBetting32', 'start_time': str(now - 10), 'end_time': str(now + 100)}]})
        with patch.object(event_calendar, "load_snapshot", return_value=snapshot):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.OPEN)
        outside = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': str(now - 200), 'end_time': str(now - 100)}]})
        with patch.object(event_calendar, "load_snapshot", return_value=outside):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.CLOSED)

    def test_closed_by_calendar_uses_stale_same_day_snapshot(self):
        now = int(time.time())
        outside = event_calendar.CalendarSnapshot(fetched_at=now - 3600, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting16', 'start_time': str(now - 7200), 'end_time': str(now - 3600)}]})
        with patch.object(event_calendar, 'day_reset_time', return_value=now - 86400), \
                patch.object(event_calendar, "load_snapshot", return_value=outside):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.CLOSED)
        inside = event_calendar.CalendarSnapshot(fetched_at=now - 3600, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting8', 'start_time': str(now - 10), 'end_time': str(now + 100)}]})
        with patch.object(event_calendar, 'day_reset_time', return_value=now - 86400), \
                patch.object(event_calendar, "load_snapshot", return_value=inside):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.OPEN)

    def test_closed_by_calendar_falls_back_on_previous_day_snapshot(self):
        now = int(time.time())
        snapshot = event_calendar.CalendarSnapshot(fetched_at=now - 86400, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting8', 'start_time': str(now - 10), 'end_time': str(now + 100)}]})
        with patch.object(event_calendar, 'day_reset_time', return_value=now - 3600), \
                patch.object(event_calendar, "load_snapshot", return_value=snapshot):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.UNKNOWN)

    def test_closed_cheer_finishes_without_entering_ark(self):
        with patch.object(self.task, "_cheer_window", return_value=event_calendar.WindowState.CLOSED), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "try_step", side_effect=AssertionError("应援期外不应导航")):
            self.task.run()
        self.assertTrue(self.task.is_completed())

    def test_later_cheer_is_rechecked_after_the_gap_and_not_repeated(self):
        day = datetime.datetime(2026, 12, 26, 9, tzinfo=game_time.GAME_TZ)
        now = int(day.timestamp())
        periods = [{'type': 'ArenaChampionBetting8', 'start_time': now + 7200, 'end_time': now + 18000},
                   {'type': 'ArenaChampionBetting16', 'start_time': now - 7200, 'end_time': now - 3600}]
        snapshot = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': periods})
        with patch.object(event_calendar, "load_snapshot", return_value=snapshot), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark") as nav, \
                patch.object(self.task, "_do_champion_arena_cheer_flow") as flow, \
                self.task._collect_issues() as issues:
            for hours, expected in ((0, False), (3, True), (4, True)):
                instant = day + datetime.timedelta(hours=hours)
                with patch.object(time, "time", return_value=instant.timestamp()), \
                        patch.object(self.task, "_now_game", return_value=instant):
                    self.task.run()
                    self.assertEqual(self.task.is_completed(), expected)
                    self.assertEqual(flow.call_count, int(expected))
                    self.assertEqual(nav.call_count, int(expected))
        self.assertFalse(issues)

    def _cheer_flow_mocks(self, red_dominant):
        stack = ExitStack()
        mocks = {
            'transition': stack.enter_context(patch.object(self.task, "transition")),
            'open_page': stack.enter_context(patch.object(self.task, "_open_carena_cheer_page")),
            'click_box': stack.enter_context(patch.object(self.task, "click_box")),
            'wait_until': stack.enter_context(patch.object(self.task, "wait_until", return_value=True)),
            'wait_click_feature': stack.enter_context(patch.object(self.task, "wait_click_feature")),
            'dismiss': stack.enter_context(patch.object(self.task, "dismiss_all_popups")),
            'assert_screen': stack.enter_context(patch.object(self.task, "assert_screen", return_value=True)),
            'get_box_by_name': stack.enter_context(
                patch.object(self.task, "get_box_by_name",
                             return_value=Box(987, 675, 587, 12, confidence=1, name="box_carena_cheer_ratio"))),
            'bar': stack.enter_context(patch.object(self.task, "_champion_bar_red_dominant", return_value=red_dominant)),
        }
        stack.enter_context(patch.object(self.task, "_cheer_side_selected", return_value=False))
        stack.enter_context(patch.object(self.task, "_nav_to_arena"))
        stack.enter_context(patch.object(self.task, "_cheer_button_present", return_value=True))
        stack.enter_context(patch.object(event_calendar, "load_snapshot", return_value=None))
        return stack, mocks

    def test_cheer_missing_both_choices_is_unknown(self):
        with patch.object(self.task, "find_one", return_value=None), self.assertRaises(WaitFailedException):
            self.task._cheer_side_selected()

    def test_cheer_confirmation_requires_page_and_closed_dialog(self):
        for screen, dialog, expected in (("carena_promotion", False, True), ("carena_champion", False, True),
                                         ("carena_champion", True, False), ("lobby", False, False)):
            with self.subTest(screen=screen, dialog=dialog), \
                    patch.object(self.task, "_cheer_dialog_open", return_value=dialog), \
                    patch.object(self.task, "is_screen", side_effect=lambda target, expected_screen=screen: target == expected_screen):
                self.assertIs(expected, self.task._cheer_submitted())

    def test_cheer_result_unknown_recovers_without_submitting_again(self):
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        mocks["wait_until"].side_effect = [True, False]
        with stack, self.task._collect_issues() as issues, \
                patch.object(self.task, "save_failure_screenshot"), patch.object(self.task, "sleep"), \
                patch.object(self.task, "_recover_to_lobby", return_value=True) as recover:
            self.task._do_champion_arena_cheer()
        self.assertEqual(["box_carena_cheer_button", "box_carena_cheer_detail_confirm"],
                         [c.args[0] for c in mocks["click_box"].call_args_list])
        recover.assert_called_once()
        self.assertFalse(self.task.is_done("champion_arena"))
        self.assertEqual({"冠军竞技场应援": "未完成"}, issues)

    def test_flow_cheers_red_dominant_side(self):
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        with stack:
            self.task._do_champion_arena_cheer_flow()
        assert_any_call_semantic(mocks['transition'], "carena_home", click_feature="champion_arena")
        assert_any_call_semantic(mocks['open_page'], "carena_promotion", "box_carena_promotion_enter")
        self.assertEqual(["box_carena_cheer_button", "box_carena_cheer_detail_confirm"],
                         [c.args[0] for c in mocks['click_box'].call_args_list])
        assert_called_once_semantic(mocks['dismiss'], wait_for_popup=False)
        assert_any_call_semantic(mocks['wait_click_feature'], "carena_cheer_detail_p1", raise_if_not_found=True)
        self.assertEqual(["carena_home", "arena", "ark"],
                         [c.args[0] for c in mocks['assert_screen'].call_args_list])
        mocks['bar'].assert_called_once()

    def test_flow_cheers_blue_dominant_side(self):
        stack, mocks = self._cheer_flow_mocks(red_dominant=False)
        with stack:
            self.task._do_champion_arena_cheer_flow()
        assert_any_call_semantic(mocks['wait_click_feature'], "carena_cheer_detail_p2", raise_if_not_found=True)

    def test_cheer_round_from_calendar(self):
        now = int(time.time())
        active = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': str(now - 200), 'end_time': str(now - 100)},
            {'type': 'ArenaChampionBetting8', 'start_time': str(now - 10), 'end_time': str(now + 100)}]})
        with patch.object(event_calendar, "load_snapshot", return_value=active):
            self.assertEqual("8", self.task._carena_cheer_round())
        stale_same_day = event_calendar.CalendarSnapshot(fetched_at=now - 3600, events=(), status=active.status)
        with patch.object(event_calendar, 'day_reset_time', return_value=now - 86400), \
                patch.object(event_calendar, "load_snapshot", return_value=stale_same_day):
            self.assertEqual("8", self.task._carena_cheer_round())
        stale = event_calendar.CalendarSnapshot(fetched_at=0, events=(), status=active.status)
        with patch.object(event_calendar, "load_snapshot", return_value=stale):
            self.assertIsNone(self.task._carena_cheer_round())
        gap = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting8', 'start_time': str(now - 200), 'end_time': str(now - 100)}]})
        with patch.object(event_calendar, "load_snapshot", return_value=gap):
            self.assertIsNone(self.task._carena_cheer_round())
        with patch.object(event_calendar, "load_snapshot", return_value=None):
            self.assertIsNone(self.task._carena_cheer_round())

    def test_carena_cheer_entry_order_follows_round(self):
        for round_ in ("8", "4", "2"):
            with patch.object(self.task, "_carena_cheer_round", return_value=round_):
                self.assertEqual(["carena_champion", "carena_promotion"],
                                 [screen for screen, _ in self.task._carena_cheer_entry_order()])
        for round_ in ("64", "32", "16", None):
            with patch.object(self.task, "_carena_cheer_round", return_value=round_):
                self.assertEqual(["carena_promotion", "carena_champion"],
                                 [screen for screen, _ in self.task._carena_cheer_entry_order()])

    def test_flow_enters_champion_card_on_final_rounds(self):
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        with stack:
            stack.enter_context(patch.object(self.task, "_carena_cheer_round", return_value="2"))
            self.task._do_champion_arena_cheer_flow()
        assert_any_call_semantic(mocks['open_page'], "carena_champion", "box_carena_champion_enter")
        self.assertNotIn("carena_promotion", [c.args[0] for c in mocks['open_page'].call_args_list])
        self.assertEqual(["box_carena_cheer_button", "box_carena_cheer_detail_confirm"],
                         [c.args[0] for c in mocks['click_box'].call_args_list])
        self.assertEqual(["carena_home", "arena", "ark"],
                         [c.args[0] for c in mocks['assert_screen'].call_args_list])

    def test_flow_switches_entry_when_no_cheer_button(self):
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        with stack:
            stack.enter_context(patch.object(self.task, "_cheer_button_present", side_effect=[False, True]))
            self.task._do_champion_arena_cheer_flow()
        self.assertEqual(["carena_promotion", "carena_champion"],
                         [c.args[0] for c in mocks['open_page'].call_args_list])
        self.assertEqual("carena_home", mocks['assert_screen'].call_args_list[0].args[0])
        self.assertEqual(["box_carena_cheer_button", "box_carena_cheer_detail_confirm"],
                         [c.args[0] for c in mocks['click_box'].call_args_list])

    def test_flow_raises_when_no_entry_has_cheer_button(self):
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        with stack:
            stack.enter_context(patch.object(self.task, "_cheer_button_present", return_value=False))
            with self.assertRaises(WaitFailedException):
                self.task._do_champion_arena_cheer_flow()
        mocks['click_box'].assert_not_called()
        self.assertEqual(["carena_home", "carena_home"],
                         [c.args[0] for c in mocks['assert_screen'].call_args_list])

    def test_cheer_button_present_uses_ocr_in_button_area(self):
        text_box = Box(1200, 1250, 200, 80, confidence=1, name="cheer_text")
        button_box = Box(1158, 1269, 49, 45, confidence=1, name="box_carena_cheer_button")
        with patch.object(self.task, "box_of_screen", return_value=text_box) as box_mock, \
                patch.object(self.task, "wait_until", side_effect=lambda condition, **kwargs: condition()) as wait_mock, \
                patch.object(self.task, "ocr", return_value=[text_box]) as ocr_mock, \
                patch.object(self.task, "get_box_by_name", return_value=button_box) as button_mock, \
                patch.object(self.task, "is_feature_enabled", return_value=True) as enabled_mock:
            self.assertTrue(self.task._cheer_button_present())
        self.assertEqual([((0.42, 0.84, 0.58, 0.94),)], box_mock.call_args_list)
        ocr_mock.assert_called_once_with(box=text_box, match="应援")
        button_mock.assert_called_once_with("box_carena_cheer_button")
        enabled_mock.assert_called_once_with(button_box)
        self.assertEqual(5, wait_mock.call_args.kwargs['time_out'])
        with patch.object(self.task, "box_of_screen", return_value=text_box), \
                patch.object(self.task, "wait_until", side_effect=lambda condition, **kwargs: condition()), \
                patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "get_box_by_name") as missing_mock:
            self.assertFalse(self.task._cheer_button_present())
            missing_mock.assert_not_called()

    def test_cheer_button_present_rejects_disabled_button(self):
        text_box = Box(1200, 1250, 200, 80, confidence=1, name="cheer_text")
        button_box = Box(1158, 1269, 49, 45, confidence=1, name="box_carena_cheer_button")
        with patch.object(self.task, "box_of_screen", return_value=text_box), \
                patch.object(self.task, "wait_until", side_effect=lambda condition, **kwargs: condition()), \
                patch.object(self.task, "ocr", return_value=[text_box]), \
                patch.object(self.task, "get_box_by_name", return_value=button_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False):
            self.assertFalse(self.task._cheer_button_present())

    def test_carena_result_overlay_control_uses_prompt(self):
        prompt_box = Box(900, 900, 200, 30, confidence=1, name="点击进行下一步")
        with patch.object(self.task, "box_of_screen", return_value=Box(0, 0, 100, 100, name="region")) as box_mock, \
                patch.object(self.task, "ocr", side_effect=[[prompt_box], []]) as ocr_mock:
            self.assertIs(prompt_box, self.task._carena_result_overlay_control())
            self.assertIsNone(self.task._carena_result_overlay_control())
        self.assertEqual([((1 / 3, 0.6, 2 / 3, 0.84),), ((1 / 3, 0.6, 2 / 3, 0.84),)],
                         box_mock.call_args_list)
        prompt_patterns = ocr_mock.call_args_list[0].kwargs["match"]
        self.assertIn(self.task._CLICK_TO_PROCEED_PATTERN, prompt_patterns)

    def test_dismiss_carena_result_overlay_clicks_control_once(self):
        control = Box(900, 900, 200, 30, confidence=1, name="点击进行下一步")
        with patch.object(self.task, "_carena_result_overlay_control", side_effect=[control, None]), \
                patch.object(self.task, "click_box") as click_mock:
            self.assertTrue(self.task._dismiss_carena_result_overlay_once())
            self.assertFalse(self.task._dismiss_carena_result_overlay_once())
        click_mock.assert_called_once_with(control, after_sleep=1)

    def test_open_carena_page_waits_for_overlay_free_screen(self):
        entry = "box_carena_promotion_enter"
        waits = []

        def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):
            waits.append((condition, pre_action))
            return True

        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_until", side_effect=fake_wait_until), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_carena_result_overlay_control", return_value=None):
            self.task._open_carena_cheer_page("carena_promotion", entry)
            self.assertTrue(waits[1][0]())
            self.assertEqual("_dismiss_carena_result_overlay_once", waits[1][1].__name__)
        self.assertEqual(2, len(waits))
        click_mock.assert_called_once_with(entry, after_sleep=1)

    def test_open_carena_page_raises_when_overlay_never_clears(self):
        overlay = Box(900, 900, 200, 30, confidence=1, name="点击进行下一步")
        with patch.object(self.task, "click_box"), \
                patch.object(self.task, "wait_until", side_effect=[True, False]), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "current_screen", return_value=None), \
                patch.object(self.task, "_carena_result_overlay_control", return_value=overlay):
            with self.assertRaises(WaitFailedException):
                self.task._open_carena_cheer_page("carena_promotion", "box_carena_promotion_enter")

    def test_flow_raises_when_dialog_missing(self):
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        mocks['wait_until'].return_value = False
        with stack:
            with self.assertRaises(WaitFailedException):
                self.task._do_champion_arena_cheer_flow()
        mocks['wait_click_feature'].assert_not_called()
        self.assertEqual(["box_carena_cheer_button"], [c.args[0] for c in mocks['click_box'].call_args_list])

    def test_cheer_dialog_open_any_side_button(self):
        with patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: Box(1, 1, 2, 2, name=name)
                if name == "carena_cheer_detail_p2" else None):
            self.assertTrue(self.task._cheer_dialog_open())
        with patch.object(self.task, "find_one", return_value=None):
            self.assertFalse(self.task._cheer_dialog_open())

    def test_flow_skips_when_side_already_selected(self):
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        close_mock = stack.enter_context(patch.object(self.task, "_close_cheer_dialog"))
        with stack:
            stack.enter_context(patch.object(self.task, "_cheer_side_selected", return_value=True))
            self.task._do_champion_arena_cheer_flow()
        self.assertEqual(["common_back", "common_back", "common_back"],
                         [c.args[0] for c in mocks['wait_click_feature'].call_args_list])
        mocks['dismiss'].assert_called_once()
        self.assertEqual(["box_carena_cheer_button"], [c.args[0] for c in mocks['click_box'].call_args_list])
        close_mock.assert_called_once()
        self.assertEqual(["carena_home", "arena", "ark"],
                         [c.args[0] for c in mocks['assert_screen'].call_args_list])

    def test_cheer_side_selected_by_missing_template(self):
        def find_one(name, *args, **kwargs):
            return Box(1, 1, 2, 2, name=name)

        with patch.object(self.task, "find_one", side_effect=find_one):
            self.assertFalse(self.task._cheer_side_selected())
        with patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: None
                if name == "carena_cheer_detail_p1" else Box(1, 1, 2, 2, name=name)):
            self.assertTrue(self.task._cheer_side_selected())

    def test_recover_to_lobby_closes_cheer_dialog_first(self):
        with patch.object(self.task, "_cheer_dialog_open", return_value=True), \
                patch.object(self.task, "_close_cheer_dialog") as close_mock, \
                patch.object(self.task, "_close_simulation_overclock_popup", return_value=False), \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True) as base_mock:
            self.assertTrue(self.task._recover_to_lobby())
        close_mock.assert_called_once()
        base_mock.assert_called_once()
        with patch.object(self.task, "_cheer_dialog_open", return_value=False), \
                patch.object(self.task, "_close_cheer_dialog") as close_mock, \
                patch.object(self.task, "_close_simulation_overclock_popup", return_value=False), \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True):
            self.task._recover_to_lobby()
        close_mock.assert_not_called()

    def test_cheer_target_feature_raises_when_ratio_missing(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            with self.assertRaises(WaitFailedException):
                self.task._cheer_target_feature()

    def test_champion_bar_red_dominant_by_hue(self):
        red_major = np.zeros((40, 100, 3), dtype=np.uint8)
        red_major[:, :60] = (0, 0, 255)
        red_major[:, 60:] = (255, 0, 0)
        blue_major = np.zeros((40, 100, 3), dtype=np.uint8)
        blue_major[:, :30] = (0, 0, 255)
        blue_major[:, 30:] = (255, 0, 0)
        box = Box(0, 0, 100, 40, confidence=1, name="box_carena_cheer_ratio")
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=red_major):
            self.assertTrue(self.task._champion_bar_red_dominant(box))
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=blue_major):
            self.assertFalse(self.task._champion_bar_red_dominant(box))
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=None):
            self.assertFalse(self.task._champion_bar_red_dominant(box))

    def test_champion_arena_screens_registered(self):
        self.assertIn("carena_home", self.task.screens)
        self.assertEqual("box_sub_pages_title", self.task.screens["carena_home"]["ocr_box"])
        self.assertTrue(any(p.search("冠军竞技场") for p in self.task.screens["carena_home"]["keywords"]))
        self.assertIn("carena_promotion", self.task.screens)
        self.assertEqual("box_sub_pages_title", self.task.screens["carena_promotion"]["ocr_box"])
        self.assertTrue(any(p.search("晋级赛") for p in self.task.screens["carena_promotion"]["keywords"]))
        self.assertIn("carena_champion", self.task.screens)
        self.assertEqual("box_sub_pages_title", self.task.screens["carena_champion"]["ocr_box"])
        self.assertTrue(any(p.search("冠军争霸赛") for p in self.task.screens["carena_champion"]["keywords"]))


if __name__ == '__main__':
    unittest.main()
