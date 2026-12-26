# pyright: reportOptionalMemberAccess=false, reportOptionalSubscript=false
# 仅本测试文件：mock 出来的 find_one/load_snapshot 返回值已知非空，直接取属性；src/ 仍由这两条规则把关。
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
    """把任务配置重定向到 dev_tools/test_configs 下的临时文件并复位为任务默认值：既不污染真实 configs/，也不读它的值。"""
    os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
    task.config.config_file = os.path.join(_TEST_CONFIG_DIR, f'{name}.json')
    task.config.reset_to_default()  # 复位为任务默认值：用例只设自己关心的开关，不读开发者本地配置。
    task.config['_execution_states'] = {}


class _DebugOffTestCase(TaskTestCase):
    """基类：测试环境强制 debug=True，本基类将其屏蔽，以便验证正常的已完成/记录逻辑。"""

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
        self.task.config["模拟室"] = False  # 默认关闭模拟室子流程，企业塔相关测试不受其干扰。
        self.task.config["拦截战"] = False  # 默认关闭拦截战子流程，企业塔相关测试不受其干扰。
        self.task.config["异常拦截战"] = False  # 默认关闭异常拦截战子流程，企业塔相关测试不受其干扰。
        self.task.config["新人竞技场"] = False  # 默认关闭新人竞技场子流程，企业塔相关测试不受其干扰。
        self.task.config["特殊竞技场"] = False  # 默认关闭特殊竞技场子流程，企业塔相关测试不受其干扰。
        self.task.config["收取排名奖励"] = False  # 默认关闭收取排名奖励子流程，企业塔相关测试不受其干扰。
        self.task.config["冠军竞技场"] = False  # 默认关闭冠军竞技场应援子流程，企业塔相关测试不受其干扰。
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        self.task.failed_towers = []
        exit_patcher = patch.object(self.task, "_exit_to_lobby")  # 拦截主流程收尾返回大厅步骤，避免测试触碰真实窗口。
        self.exit_patcher = exit_patcher  # 本体分支测试通过 stop() 还原真实方法调用。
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
        self.assertTrue(self.task.default_config["企业塔"])  # 企业塔子流程默认开启。
        self.assertIn("企业塔", self.task.config_description)  # 企业塔配置有中文帮助文本。
        sub = self.task.config_type["企业塔"]["sub_configs"]  # 开关联动子配置显隐。
        self.assertEqual(["关闭自动爬塔"], sub[True])  # 启用时显示爬塔模式开关。
        self.assertEqual([], sub[False])  # 关闭时收起配置。
        self.assertFalse(self.task.default_config["关闭自动爬塔"])
        self.assertIn("关闭自动爬塔", self.task.config_description)
        self.assertTrue(self.task.default_config["模拟室"])  # 模拟室子流程默认开启。
        self.assertIn("模拟室", self.task.config_description)  # 模拟室配置有中文帮助文本。
        self.assertFalse(self.task.default_config["拦截战"])  # 拦截战子流程默认关闭（与异常拦截战互斥）。
        self.assertTrue(self.task.default_config["异常拦截战"])  # 异常拦截战子流程默认开启。
        self.assertTrue(self.task.default_config["只进行快速战斗"])  # 只进行快速战斗默认开启。
        self.assertEqual("克拉肯", self.task.default_config["BOSS选择"])  # BOSS选择默认克拉肯。
        self.assertFalse(self.task.default_config["异常拦截队伍配置"])  # 异常拦截队伍配置默认关闭。
        self.assertIn("拦截战", self.task.config_description)  # 拦截战配置有中文帮助文本。
        anomaly_sub = self.task.config_type["异常拦截战"]["sub_configs"]  # 开关联动子配置显隐。
        self.assertEqual(["只进行快速战斗", "BOSS选择", "异常拦截队伍配置"], anomaly_sub[True])  # 启用时展开三项。
        self.assertEqual([], anomaly_sub[False])  # 关闭时收起配置。
        self.assertEqual({"tribe_tower": "day", "simulation": "day", "interception": "day", "rookie_arena": "day",
                          "special_arena": "day", "ranking_reward": "day",
                          "champion_arena": "day"}, ArkTask.done_keys)  # 拦截战与冠军竞技场应援完成状态随日常刷新。
        self.assertTrue(self.task.default_config["新人竞技场"])  # 新人竞技场子流程默认开启。
        self.assertTrue(self.task.default_config["对手选择策略"])  # 对手选择策略默认开启。
        self.assertTrue(self.task.default_config["特殊竞技场"])  # 特殊竞技场子流程默认开启。
        self.assertTrue(self.task.default_config["收取排名奖励"])  # 收取排名奖励子流程默认开启。
        self.assertTrue(self.task.default_config["冠军竞技场"])  # 冠军竞技场应援子流程默认开启。
        self.assertEqual(["新人竞技场", "对手选择策略", "特殊竞技场", "冠军竞技场", "收取排名奖励"],
                         list(self.task.default_config)[-5:])  # 配置项顺序即 UI 顺序：三个竞技场相邻，排名奖励排最后。
        self.assertIn("新人竞技场", self.task.config_description)  # 新人竞技场配置有中文帮助文本。
        self.assertIn("对手选择策略", self.task.config_description)  # 对手选择策略配置有中文帮助文本。
        self.assertIn("特殊竞技场", self.task.config_description)  # 特殊竞技场配置有中文帮助文本。
        self.assertIn("收取排名奖励", self.task.config_description)  # 收取排名奖励配置有中文帮助文本。
        self.assertIn("冠军竞技场", self.task.config_description)  # 冠军竞技场配置有中文帮助文本。
        rookie_sub = self.task.config_type["新人竞技场"]["sub_configs"]  # 开关联动对手选择策略显隐。
        self.assertEqual(["对手选择策略"], rookie_sub[True])  # 启用时显示对手选择策略开关。
        self.assertEqual([], rookie_sub[False])  # 关闭时收起配置。
        self.assertEqual("方舟", self.task.name)

    def test_skip_tribe_tower_when_disabled(self):
        self.task.config["企业塔"] = False  # 用户未启用企业塔。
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
        self.exit_mock.assert_not_called()  # 未进入方舟直接中止，不执行返回大厅收尾。

    def test_run_returns_to_lobby_at_end(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_tribe_tower"), \
                patch.object(self.task, "_do_simulation"), \
                patch.object(self.task, "_do_rookie_arena"), \
                patch.object(self.task, "_do_special_arena"), \
                patch.object(self.task, "_do_ranking_reward"):
            self.task.run()
        self.exit_mock.assert_called_once()  # 全部子流程结束后统一返回大厅收尾。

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
        frame = np.zeros((100, 100, 3), dtype=np.uint8)  # 蓝色背景帧（B 通道高）。
        frame[:, :, 0] = 255  # 设定 B=255 使像素呈蓝色（高饱和）。
        box = Box(10, 10, 50, 50, confidence=1, name="btn")  # 构造检测区域。
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=frame):  # mock 当前帧。
            self.assertTrue(self.task.is_feature_enabled(box))  # 彩色区域判定可用。

    def test_is_feature_enabled_false_when_gray(self):
        frame = np.full((100, 100, 3), 128, dtype=np.uint8)  # 灰白帧（RGB 接近、低饱和）。
        box = Box(10, 10, 50, 50, confidence=1, name="btn")  # 构造检测区域。
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=frame):  # mock 当前帧。
            self.assertFalse(self.task.is_feature_enabled(box))  # 灰白区域判定禁用。

    def test_is_feature_enabled_true_when_no_frame(self):
        box = Box(10, 10, 50, 50, confidence=1, name="btn")  # 构造检测区域。
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=None):  # mock 无帧。
            self.assertTrue(self.task.is_feature_enabled(box))  # 无帧时保守判定可用。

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
        self.assertEqual([("tribe_tower",)], [c.args for c in wait_mock.call_args_list])  # transition 内部确认目标界面。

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
        self.assertEqual(["battle_btn", "box_battle_finish_text"], clicked)  # 下一关灰白禁用视为已到最高层。
        assert_called_once_semantic(back_mock, "common_back", raise_if_not_found=True)  # 返回后不再固定等待，由流程在下一塔前断言无限之塔界面。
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
        self.assertEqual(["battle_btn", "box_battle_finish_text"], clicked)  # 区域特征缺失按无下一关处理。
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
        self.assertEqual(3, assert_mock.call_count)  # 塔 2-4 开始前必须先识别到无限之塔界面。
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
        assert_mock.assert_called_once_with("tribe_tower")  # 仅第 2 塔前做一次界面识别门控。
        back_mock.assert_not_called()

    def test_flow_normal_mode_processes_all_towers(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_enter_tribe_tower"), \
                patch.object(self.task, "assert_screen") as assert_mock, \
                patch.object(self.task, "_try_tower", return_value=True) as try_mock, \
                patch.object(self.task, "wait_click_feature") as back_mock:
            self.task._do_tribe_tower_flow()
        self.assertEqual(4, try_mock.call_count)
        self.assertEqual(3, assert_mock.call_count)  # 打完一塔返回后先识别到无限之塔界面再判断下一塔。
        back_mock.assert_called_once()

    def test_exit_to_lobby_clicks_home_and_waits(self):
        self.exit_patcher.stop()  # 还原真实 _exit_to_lobby 以验证其本体逻辑。
        home = Box(10, 10, 20, 20, confidence=1, name="common_home")  # 命中的大厅按钮框。
        with patch.object(self.task, "find_one", return_value=home), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_for_lobby", return_value=True) as lobby_mock:
            self.task._exit_to_lobby()
        assert_called_once_semantic(click_mock, home)  # 命中按钮即点击返回大厅。
        assert_called_once_semantic(lobby_mock, raise_if_not_found=False)  # 点击后等待确认回到大厅。
        dismiss_mock.assert_not_called()  # 首轮即确认回大厅，不触发清理重试。

    def test_exit_to_lobby_no_home_skips_click_and_still_waits(self):
        self.exit_patcher.stop()  # 还原真实 _exit_to_lobby 以验证其本体逻辑。
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_for_lobby", return_value=True) as lobby_mock:
            self.task._exit_to_lobby()
        click_mock.assert_not_called()  # 未命中按钮（如已被失败恢复带回大厅）跳过点击。
        assert_called_once_semantic(lobby_mock, raise_if_not_found=False)  # 仍等待确认回到大厅。
        dismiss_mock.assert_not_called()  # 首轮即确认回大厅，不触发清理重试。

    def test_exit_to_lobby_home_region_fallback(self):
        self.exit_patcher.stop()  # 还原真实 _exit_to_lobby 以验证其本体逻辑。
        home = Box(10, 10, 20, 20, confidence=1, name="common_home")  # 兜底命中的大厅按钮框。
        with patch.object(self.task, "find_one", side_effect=[None, home]) as find_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "wait_for_lobby", return_value=True):
            self.task._exit_to_lobby()
        self.assertEqual(2, find_mock.call_count)  # 咨询等界面按钮坐标偏移：精确匹配失败后左下角区域兜底。
        self.assertIn("box", find_mock.call_args_list[1].kwargs)  # 兜底调用限定左下角区域。
        assert_called_once_semantic(click_mock, home)  # 兜底命中后正常点击返回大厅。

    def test_exit_to_lobby_retries_after_swallowed_click(self):
        # 遮罩吞点击场景：首轮确认失败 → 清理遮罩弹窗 → 补点一轮后确认回大厅。
        self.exit_patcher.stop()  # 还原真实 _exit_to_lobby 以验证其本体逻辑。
        home = Box(10, 10, 20, 20, confidence=1, name="common_home")  # 命中的大厅按钮框。
        with patch.object(self.task, "find_one", return_value=home), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_for_lobby", side_effect=[False, True]) as lobby_mock:
            self.task._exit_to_lobby()
        self.assertEqual(2, click_mock.call_count)  # 首轮被吞，补点一轮。
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)  # 两轮之间清理一次遮罩。
        self.assertEqual(2, lobby_mock.call_count)  # 每轮点击后都等待确认。
        for lobby_call in lobby_mock.call_args_list:
            self.assertFalse(lobby_call.kwargs["raise_if_not_found"])  # 每轮等待只观察不抛错，交由重试逻辑决定。

    def test_exit_to_lobby_gives_up_silently_after_retry(self):
        # 两轮均未确认回大厅：静默返回，交由上层失败恢复兜底（不抛异常）。
        self.exit_patcher.stop()  # 还原真实 _exit_to_lobby 以验证其本体逻辑。
        home = Box(10, 10, 20, 20, confidence=1, name="common_home")  # 命中的大厅按钮框。
        with patch.object(self.task, "find_one", return_value=home), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_for_lobby", return_value=False):
            self.task._exit_to_lobby()
        self.assertEqual(2, click_mock.call_count)  # 两轮各点一次。
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)  # 仅两轮之间清理一次。


class TestArkTaskSimulation(_DebugOffTestCase):
    """模拟室子流程测试：覆盖成功/跳过/失败/已完成跳过等主要分支。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        # 配置写穿透到共享临时文件：其他测试类留下的 企业塔/关闭自动爬塔 关闭态会泄漏进来
        # （典型症状：企业塔分支静默跳过导致 try_step side_effect 错位、顺序断言失败），必须显式钉死三个键。
        self.task.config["企业塔"] = self.task.default_config["企业塔"]
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = True  # 模拟室子流程测试统一开启。
        self.task.config["拦截战"] = False  # 关闭拦截战子流程，保证测试顺序隔离。
        self.task.config["异常拦截战"] = False  # 关闭异常拦截战子流程，保证测试顺序隔离。
        self.task.config["新人竞技场"] = False  # 关闭新人竞技场子流程，保证测试顺序隔离。
        self.task.config["特殊竞技场"] = False  # 关闭特殊竞技场子流程，保证测试顺序隔离。
        self.task.config["收取排名奖励"] = False  # 关闭收取排名奖励子流程，保证测试顺序隔离。
        self.task.config["冠军竞技场"] = False  # 关闭冠军竞技场应援子流程，保证测试顺序隔离。
        self.task.clear_done("simulation")
        self.task.clear_done("tribe_tower")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        exit_patcher = patch.object(self.task, "_exit_to_lobby")  # 拦截主流程收尾返回大厅步骤，避免测试触碰真实窗口。
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def _patch_common(self):
        """返回公共补丁栈：已确保在方舟界面、企业塔流程置空。"""
        stack = ExitStack()  # 统一管理补丁生命周期。
        stack.enter_context(patch.object(self.task, "_nav_to_ark"))
        stack.enter_context(patch.object(self.task, "_do_tribe_tower_flow"))
        return stack

    def test_skip_when_disabled(self):
        self.task.config["模拟室"] = False  # 用户未启用模拟室。
        with patch.object(self.task, "_do_simulation_flow", side_effect=AssertionError("不应执行模拟室流程")), \
                patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_tribe_tower_flow"):
            self.task.run()
        self.assertFalse(self.task.is_done("simulation", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("simulation", "day")  # 标记本周期已完成。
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
        order = []  # 记录子流程执行顺序。
        with self._patch_common(), \
                patch.object(self.task, "_do_tribe_tower_flow", side_effect=lambda: order.append("tower")), \
                patch.object(self.task, "_do_simulation_flow", side_effect=lambda: order.append("simulation")):
            self.task.run()
        self.assertEqual(["tower", "simulation"], order)

    def test_flow_no_red_dot_closes(self):
        seen = []  # 记录流程识别过的特征名。

        def find_one_only_entry_and_popup(name, *args, **kwargs):
            seen.append(name)  # 记录识别请求。
            return  # 入口与弹窗都未命中。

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
        self.assertEqual(["common_back"], clicked)  # 入口未命中不点击，直接返回方舟。

    def test_flow_dismisses_overclock_update_then_continues(self):
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 徽标红点。
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")  # 已选中 Lv.5。
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")  # 开关纯坐标区域（已激活）。
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")  # 快速战斗按钮。
        entry = Box(705, 434, 153, 144, confidence=1, name="ark_simulation_room")  # 方舟上的模拟室入口。
        update_close = Box(1563, 548, 30, 29, confidence=1, name="simulation_overclock_update_close")  # 超频更新弹窗关闭按钮命中。
        find_map = {"ark_simulation_room": entry, "simulation_overclock_update_close": update_close,
                    "simulation_level5": level5, "simulation_quick_battle": quick}  # 按特征名返回识别结果。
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
        self.assertEqual([entry, update_close], clicked_box[:2])  # 先点入口、再关更新弹窗，最后才点红点。
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["simulation_quick_battle_finishi", "common_back"], clicked)  # 关闭弹窗后走正常快速模拟流程。

    def test_flow_entry_budget_allows_retry_round(self):
        """transition 总预算须大于 wait_confirm：等于默认 10 秒时首轮就吃满预算，补点轮永不执行。"""
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "transition") as transition_mock, \
                patch.object(self.task, "find_red_dot", return_value=None), \
                patch.object(self.task, "_exit_simulation_to_ark"):
            self.task._do_simulation_flow()
        kwargs = transition_mock.call_args.kwargs
        self.assertEqual(self.task._enter_simulation_room, kwargs["click"])  # 入口动作即弹窗清理所在。
        self.assertGreater(kwargs["time_out"], kwargs["wait_confirm"])  # 预算须留出补点轮（入口动作约 3 秒）。

    def test_enter_simulation_room_closes_popup_before_confirm(self):
        """入口动作顺序：点入口 → 关掉遮挡室徽的超频更新公告（弹窗清理必须早于界面确认）。"""
        order = []  # 记录动作顺序。
        entry = Box(705, 434, 153, 144, confidence=1, name="ark_simulation_room")  # 模拟室入口命中框。
        with patch.object(self.task, "find_one", return_value=entry), \
                patch.object(self.task, "click_box", side_effect=lambda *a, **k: order.append("click")), \
                patch.object(self.task, "_close_simulation_overclock_popup",
                             side_effect=lambda: order.append("close") or True):
            self.task._enter_simulation_room()
        self.assertEqual(["click", "close"], order)  # 先点入口再关弹窗；随后由 transition 确认界面。

    def test_enter_simulation_room_skips_click_when_entry_absent(self):
        """补点轮入口已不可见：不再点击，但仍补关一次弹窗（容忍弹窗弹出动画未渲染完）。"""
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "click_box", side_effect=AssertionError("入口不可见不应点击")), \
                patch.object(self.task, "_close_simulation_overclock_popup") as close_mock:
            self.task._enter_simulation_room()
        close_mock.assert_called_once()  # 弹窗照常补关。

    def test_close_simulation_overclock_popup_clicks_close_button(self):
        """弹窗命中时点击右上角关闭按钮并返回 True。"""
        close = Box(1563, 548, 30, 29, confidence=1, name="simulation_overclock_update_close")  # 关闭按钮命中框。
        with patch.object(self.task, "find_one", return_value=close), \
                patch.object(self.task, "click_box") as click_mock:
            self.assertTrue(self.task._close_simulation_overclock_popup())  # 应返回已处理。
        self.assertEqual([close], [c.args[0] for c in click_mock.call_args_list])  # 恰好点击一次关闭按钮。

    def test_close_simulation_overclock_popup_noop_without_popup(self):
        """当前帧无该弹窗时返回 False 且不点击。"""
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "click_box", side_effect=AssertionError("无弹窗不应点击")):
            self.assertFalse(self.task._close_simulation_overclock_popup())  # 应返回未处理。

    def test_recover_to_lobby_closes_simulation_popup_first(self):
        """失败恢复：模拟室超频更新弹窗是模态框，会吞掉主页点击，恢复前先关掉。"""
        order = []  # 记录动作顺序。
        with patch.object(self.task, "_cheer_dialog_open", return_value=False), \
                patch.object(self.task, "_close_simulation_overclock_popup",
                             side_effect=lambda: order.append("close")), \
                patch.object(NavigationMixin, "_recover_to_lobby",
                             side_effect=lambda **kwargs: order.append("base") or True):
            self.assertTrue(self.task._recover_to_lobby())
        self.assertEqual(["close", "base"], order)  # 先关弹窗，再走基类恢复协议。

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
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 徽标红点。
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")  # 已选中 Lv.5。
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")  # 开关纯坐标区域（已激活）。
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")  # 快速战斗按钮。
        find_map = {"simulation_level5": level5,
                    "simulation_quick_battle": quick}  # 按特征名返回识别结果。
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
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 徽标红点。
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")  # 开关纯坐标区域。
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")  # 快速战斗按钮。
        find_map = {"simulation_level5": None,
                    "simulation_quick_battle": quick}  # Lv.5 未选、开关为灰白未激活态。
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
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 徽标红点。
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")  # 已选中 Lv.5。
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")  # 开关纯坐标区域（已激活）。
        find_map = {"simulation_level5": level5,
                    "simulation_quick_battle": None}  # 无快速战斗按钮。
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
        """开关为灰白未激活态（colorfulness 低于阈值）时应被点击激活。"""
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 徽标红点。
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")  # 已选中 Lv.5。
        switch_box = Box(1192, 1115, 79, 41, confidence=1, name="box_simulation_quick_complete")  # 开关纯坐标区域。
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")  # 快速战斗按钮。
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
        enabled_mock.assert_called_once_with(switch_box)  # 判态入参应为开关区域。
        self.assertEqual([red_dot, "box_simulation_region_selector", switch_box, quick],
                         [c.args[0] for c in click_box_mock.call_args_list])  # 未激活开关应被点击。

    def test_flow_switch_box_missing_skips_toggle(self):
        """开关区域缺失（coco 特征异常）时不应点击，直接继续快速模拟。"""
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 徽标红点。
        level5 = Box(1511, 406, 74, 84, confidence=1, name="simulation_level5")  # 已选中 Lv.5。
        quick = Box(1380, 1208, 49, 47, confidence=1, name="simulation_quick_battle")  # 快速战斗按钮。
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
                         [c.args[0] for c in click_box_mock.call_args_list])  # 跳过开关直接快速模拟。

    def test_simulation_screen_registered(self):
        self.assertIn("simulation_room", self.task.screens)  # 模拟室界面已注册。
        self.assertEqual(["simulation_mark"], self.task.screens["simulation_room"]["features"],
                         "判据只有室徽：超频更新弹窗由入口流程在判定前关掉")

    def test_simulation_screen_matched_by_mark(self):
        """正常帧：室徽命中即判定为模拟室。"""
        def find_feature(name, *args, **kwargs):
            return Box(1172, 680, 96, 93, confidence=1,
                       name=name) if name == "simulation_mark" else None  # 仅室徽命中。

        with patch.object(self.task, "_find_feature_cached", side_effect=find_feature):
            self.assertTrue(self.task.is_screen("simulation_room"))

    def test_simulation_screen_not_matched_without_evidence(self):
        """室徽未命中（如仍在方舟界面、或弹窗还没关掉）时不得判定为模拟室。"""
        with patch.object(self.task, "_find_feature_cached", return_value=None):
            self.assertFalse(self.task.is_screen("simulation_room"))


class TestDailyTaskArkIntegration(_DebugOffTestCase):
    """验证日常编排：方舟子流程记录失败塔后，日常在全部子任务完成后统一提醒。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    def test_daily_runs_ark_and_notifies_after_all(self):
        from ok.test import ok

        from src.tasks.DailyTask import DailyTask
        daily = DailyTask(og.executor, None)
        daily.after_init(executor=ok.task_executor, scene=ok.task_executor.scene)
        _isolate_task_config(daily, 'DailyTask')
        daily.config["收获"] = False  # 收获流程不在 run_task_by_class 上，关闭以隔离真实抓帧。
        daily.config["方舟"] = True
        ark = self.task
        ark.failed_towers = []

        def fake_run_task_by_class(cls):
            if cls is ArkTask:
                ark.failed_towers = [1, 4]

        with patch.object(daily, "ensure_screen", return_value=True), \
                patch.object(daily, "run_task_by_class", side_effect=fake_run_task_by_class), \
                patch.object(daily, "get_task_by_class", return_value=ark), \
                patch.object(daily, "_daily_end_flow"), \
                patch.object(daily, "log_info") as log_mock:  # 收尾流程会真实抓帧/置前窗口，必须拦截（不碰真实环境）。
            daily.run()
        notify_calls = [c for c in log_mock.call_args_list if c.kwargs.get("notify")]  # 全部带托盘通知的收尾日志。
        self.assertEqual(2, len(notify_calls))  # 失败塔提醒 + 日常完成通知各一条。
        self.assertIn("极乐净土", notify_calls[0].args[0])  # 第一条是方舟失败塔的统一提醒。
        self.assertIn("朝圣者", notify_calls[0].args[0])
        self.assertEqual("日常完成。", notify_calls[1].args[0])  # 第二条是日常完成通知。


class TestEnsureLobby(_DebugOffTestCase):
    """ensure_screen("lobby") 的零点击尾段：任务开头就位大厅（含冷启动引导）的回归。"""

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
        """快路径：已在大厅直接返回，不触发任何分流。"""
        with patch.object(self.task, "wait_screen", return_value=True):
            self.assertTrue(self.task.ensure_screen("lobby", raise_on_fail=False))
        self.lobby_mock.assert_not_called()
        self.transition_mock.assert_not_called()

    def test_zero_click_tail_confirms_after_cold_start(self):
        """零点击尾段：冷启动引导后就位成功 → 返回 True，且不发生任何导航点击。"""
        with patch.object(self.task, "wait_screen", side_effect=[False, False, True]):
            self.assertTrue(self.task.ensure_screen("lobby", raise_on_fail=False))
        self.lobby_mock.assert_called_once()
        self.transition_mock.assert_not_called()

    def test_tail_confirm_failure_returns_false_when_asked(self):
        """尾段确认失败且 raise_on_fail=False → 返回 False（任务开头优雅中止）。"""
        with patch.object(self.task, "wait_screen", return_value=False):
            self.assertFalse(self.task.ensure_screen("lobby", raise_on_fail=False))
        self.transition_mock.assert_not_called()

    def test_tail_confirm_failure_raises_by_default(self):
        """尾段确认失败默认抛 WaitFailedException（供 try_step 恢复）。"""
        with patch.object(self.task, "wait_screen", return_value=False):
            with self.assertRaises(WaitFailedException):
                self.task.ensure_screen("lobby")


class TestNavToArk(_DebugOffTestCase):
    """_nav_to_ark 分支回归：实机事故（2026-08-25 02:19 日志）——企业塔收尾返回方舟的过场动画期间
    单帧 is_screen("ark") 与 common_back/common_home 检测均未命中（动画中按钮尚未出现），被误判为冷启动，
    卡在 wait_until_lobby_after_start 空等大厅 60 秒以上（游戏实际已停在方舟页）。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')

    def _patch_common(self, wait_screen_side_effect, find_one_box=None, current_screen=None,
                      recover=True, on_login=False):
        """统一 mock 导航各判定/动作原语：wait_screen 用 side_effect 序列驱动流程分支；
        on_login=True 时正向命中 login_page 锚点（其余界面名一律未命中）。"""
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
        """过场动画：首次轮询即命中方舟 → 不清弹窗、不导航，直接返回。

        单帧判定尚未命中目标页且未确认大厅时不短路，仍走 wait_screen 轮询容忍滑入动画。
        """
        with patch.object(self.task, "wait_screen", return_value=True) as wait_mock, \
                patch.object(self.task, "is_screen", return_value=False) as screen_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "transition") as transition_mock:
            self.task._nav_to_ark()
        self.assertEqual([call("ark"), call("lobby")], screen_mock.call_args_list)  # 先探目标页，未命中再探大厅。
        assert_called_once_semantic(wait_mock, "ark")  # 轮询目标页未被跳过。
        dismiss_mock.assert_not_called()
        transition_mock.assert_not_called()

    def test_animation_tolerance_ark_hit_after_popup_dismiss(self):
        """首次未命中 → 清弹窗后第二次轮询命中 → 直接返回，不触发恢复/冷启动分支。"""
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common([False, True])
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_not_called()
        lobby_mock.assert_not_called()
        transition_mock.assert_not_called()

    def test_in_app_screen_without_back_home_is_not_cold_start(self):
        """回归本体：无 back/home 按钮但命中其它已注册应用内界面 → 走 _recover_to_lobby，绝不进冷启动等大厅。"""
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common(
            [False, False], find_one_box=None, current_screen="simulation_room")
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_called_once()
        lobby_mock.assert_not_called()
        assert_called_once_semantic(transition_mock, "ark", click_feature="ark")

    def test_true_cold_start_goes_to_lobby_wait(self):
        """真冷启动（无按钮且无任何已注册界面命中）才进入 wait_until_lobby_after_start。"""
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common(
            [False, False], find_one_box=None, current_screen=None)
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_not_called()
        lobby_mock.assert_called_once()
        assert_called_once_semantic(transition_mock, "ark", click_feature="ark")

    def test_login_page_anchor_skips_recovery(self):
        """登录页正向锚点：命中 login_page 即明确冷启动入口，即使有按钮证据也跳过恢复，
        直接进入大厅引导流程。"""
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common(
            [False, False], find_one_box=Box(0, 0, 10, 10), current_screen="login_page",
            on_login=True)
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_not_called()
        lobby_mock.assert_called_once()
        assert_called_once_semantic(transition_mock, "ark", click_feature="ark")

    def test_cold_start_lobby_wait_failure_raises(self):
        """冷启动等大厅失败 → 抛 WaitFailedException 交给 try_step 恢复重试。"""
        stack, recover_mock, lobby_mock, _ = self._patch_common(
            [False, False], find_one_box=None, current_screen=None)
        lobby_mock.return_value = False
        with stack:
            with self.assertRaises(WaitFailedException):
                self.task._nav_to_ark()

    def test_back_or_home_button_takes_recover_path(self):
        """存在返回/主页按钮 → 恢复回大厅路径（既有行为保持），不进冷启动分支。"""
        stack, recover_mock, lobby_mock, transition_mock = self._patch_common(
            [False, False], find_one_box=Box(0, 0, 10, 10), current_screen=None)
        with stack:
            self.task._nav_to_ark()
        recover_mock.assert_called_once()
        lobby_mock.assert_not_called()
        transition_mock.assert_called_once()


class TestArkTaskRookieArena(_DebugOffTestCase):
    """新人竞技场子流程测试：覆盖成功/跳过/失败/已完成跳过及对手选择策略各分支。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False  # 关闭企业塔子流程，隔离新人竞技场测试。
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False  # 关闭模拟室子流程，隔离新人竞技场测试。
        self.task.config["拦截战"] = False  # 关闭拦截战子流程，隔离新人竞技场测试。
        self.task.config["异常拦截战"] = False  # 关闭异常拦截战子流程，隔离新人竞技场测试。
        self.task.config["新人竞技场"] = True  # 新人竞技场子流程测试统一开启。
        self.task.config["对手选择策略"] = self.task.default_config["对手选择策略"]
        self.task.config["特殊竞技场"] = False  # 关闭特殊竞技场子流程，隔离新人竞技场测试。
        self.task.config["收取排名奖励"] = False  # 关闭收取排名奖励子流程，隔离新人竞技场测试。
        self.task.config["冠军竞技场"] = False  # 关闭冠军竞技场应援子流程，隔离新人竞技场测试。
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        self.task.failed_towers = []
        exit_patcher = patch.object(self.task, "_exit_to_lobby")  # 拦截主流程收尾返回大厅步骤，避免测试触碰真实窗口。
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_disabled(self):
        self.task.config["新人竞技场"] = False  # 用户未启用新人竞技场。
        with patch.object(self.task, "_do_rookie_arena_flow", side_effect=AssertionError("不应执行新人竞技场流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("rookie_arena", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("rookie_arena", "day")  # 标记本周期已完成。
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
        return Box(1800, 600, 120, 40, confidence=1, name="box_rookie_arena_o1_free_encounter")  # 1号对手免费挑战区域框（纯坐标区域）。

    def _flow_patches(self, encounter_side_effect, enabled_side_effect, battle_result):
        """构造 _do_rookie_arena_flow 的公共补丁栈：导航/战斗全部 mock，按 side_effect 驱动分支。"""
        toggle = Box(700, 1150, 80, 40, confidence=1, name="box_rookie_arena_quick_battle_feature")  # 快速战斗开关区域。
        settle = Box(1280, 1200, 100, 50, confidence=1, name="box_battle_finish_text")  # 结算确认按钮框。
        encounters = iter(encounter_side_effect)  # 每次循环取下一个 1 号对手区域结果。

        def get_box(name, *args, **kwargs):  # 按名分发：1 号对手区域按序列返回，其余（快速战斗开关）恒返回开关区域。
            if name == "box_rookie_arena_o1_free_encounter":
                return next(encounters)
            return toggle

        def fake_wait_until(condition, time_out=0, pre_action=None, post_action=None, settle_time=-1, raise_if_not_found=False):
            if settle_time == 0:  # 入口赛跑：首帧短路。
                return True
            return condition()  # 免费挑战动画容忍：按 is_feature_enabled 实测结果返回。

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
        """策略关闭：固定挑战最下面对手；开关为灰白态先激活再进入战斗；胜利后第二轮免费次数用尽收尾。"""
        self.task.config["对手选择策略"] = False  # 固定选择最下面的对手。
        encounter = self._common_encounter()
        stack, wait_mock, enabled_mock, click_feature_mock, click_box_mock, toggle, settle = \
            self._flow_patches([encounter, encounter], [True, True, False, False], "success")
        with stack:
            self.task._do_rookie_arena_flow(_RookieRun())
        self.assertEqual(0, wait_mock.call_args_list[0].kwargs["settle_time"])  # 入口赛跑首帧短路。
        self.assertEqual([1, 1], [c.kwargs["settle_time"] for c in wait_mock.call_args_list[1:]])  # 每轮免费挑战判断走动画容忍。
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["rookie_arena", "common_back", "common_back"], clicked)  # 入口→模板特征点击仅剩两次返回。
        self.assertEqual(["box_rookie_arena_o3_free_encounter", toggle, "box_rookie_arena_quick_battle", settle],
                         [c.args[0] for c in click_box_mock.call_args_list])  # 点3号对手→激活开关→进入战斗→点结算确认。
        self.assertEqual(4, enabled_mock.call_count)  # 首行免费、目标行免费、快速战斗开关、第二轮免费。

    def test_flow_toggle_enabled_skips_activation(self):
        """快速战斗开关已是激活态时不重复点击。"""
        self.task.config["对手选择策略"] = False
        encounter = self._common_encounter()
        stack, _, _, _, click_box_mock, _, settle = \
            self._flow_patches([encounter, encounter], [True, True, True, False], "success")
        with stack:
            self.task._do_rookie_arena_flow(_RookieRun())
        self.assertEqual(["box_rookie_arena_o3_free_encounter", "box_rookie_arena_quick_battle", settle],
                         [c.args[0] for c in click_box_mock.call_args_list])  # 开关已激活则点对手后直接进入战斗。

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
        """免费次数已用尽：不挑战，直接逐级返回方舟。"""
        stack, race_mock, enabled_mock, click_feature_mock, click_box_mock, _, _ = \
            self._flow_patches([self._common_encounter()], [False], "success")
        with stack:
            self.task._do_rookie_arena_flow(_RookieRun())
        self.assertEqual(1, enabled_mock.call_count)
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["rookie_arena", "common_back", "common_back"], clicked)  # 入口 + 两次返回点击。
        click_box_mock.assert_not_called()  # 未发生任何战斗点击。

    def test_flow_marks_complete_when_season_closed(self):
        """休赛期分支：点击新人竞技场入口后仅出现赛季结束横幅→视为已完成收尾，不进入挑战。"""
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value="closed") as race_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "get_box_by_name", side_effect=AssertionError("休赛期不应读取对手区域")), \
                patch.object(self.task, "assert_screen", return_value=True) as assert_mock:
            self.task._do_rookie_arena_flow(_RookieRun())  # 不应抛异常，正常收尾。
        race_mock.assert_called_once()  # 赛跑命中了休赛期横幅。
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["rookie_arena", "common_back"], clicked)  # 仅点入口与返回，不进入挑战。
        self.assertEqual(["ark"], [c.args[0] for c in assert_mock.call_args_list])  # 只断言回到方舟。

    def test_flow_raises_when_neither_entered_nor_closed(self):
        """异常分支：点击后既未进入目标界面也未出现横幅→抛 WaitFailedException 交由 try_step 恢复。"""
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value=None), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "assert_screen"):
            with self.assertRaises(WaitFailedException):
                self.task._do_rookie_arena_flow(_RookieRun())  # 真实导航异常走恢复协议。

    def test_flow_battle_timeout_raises_for_retry(self):
        """战斗等待超时抛 WaitFailedException，交由 try_step 恢复重试。"""
        encounter = self._common_encounter()
        self.task.config["对手选择策略"] = False
        stack, _, _, _, _, _, _ = self._flow_patches([encounter], [True, True, True], None)
        with stack:
            with self.assertRaises(WaitFailedException):
                self.task._do_rookie_arena_flow(_RookieRun())

    def _cp_boxes(self, name):
        """get_box_by_name side_effect：按特征名返回带名字的占位框。"""
        return Box(0, 0, 10, 10, confidence=1, name=name)

    def _ocr_texts(self, *args, **kwargs):
        """ocr side_effect：己方战力读 100000，对手战力按 box 名尾段映射到 _opponent_values。"""
        box = kwargs.get("box")
        name = getattr(box, "name", "") or ""
        if "player" in name:
            return [Box(0, 0, 10, 10, confidence=1, name="100000")]
        tail = name.split("_")[-2] if name.endswith("_cp") else ""  # box_rookie_arena_o1_cp -> "o1"。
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
        # 0.899 在框架日志中显示为 0.90，模拟 15 帧中仅第 10 帧读数过线。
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
        self.assertEqual({"新人竞技场": "待核实"}, issues)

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
    """特殊竞技场子流程测试：覆盖成功/跳过/失败/已完成跳过等主要分支。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False  # 关闭企业塔子流程，隔离特殊竞技场测试。
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False  # 关闭模拟室子流程，隔离特殊竞技场测试。
        self.task.config["拦截战"] = False  # 关闭拦截战子流程，隔离特殊竞技场测试。
        self.task.config["异常拦截战"] = False  # 关闭异常拦截战子流程，隔离特殊竞技场测试。
        self.task.config["新人竞技场"] = False  # 关闭新人竞技场子流程，隔离特殊竞技场测试。
        self.task.config["对手选择策略"] = self.task.default_config["对手选择策略"]
        self.task.config["特殊竞技场"] = True  # 特殊竞技场子流程测试统一开启。
        self.task.config["收取排名奖励"] = False  # 关闭收取排名奖励子流程，隔离特殊竞技场测试。
        self.task.config["冠军竞技场"] = False  # 关闭冠军竞技场应援子流程，隔离特殊竞技场测试。
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        self.task.failed_towers = []
        exit_patcher = patch.object(self.task, "_exit_to_lobby")  # 拦截主流程收尾返回大厅步骤，避免测试触碰真实窗口。
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_disabled(self):
        self.task.config["特殊竞技场"] = False  # 用户未启用特殊竞技场。
        with patch.object(self.task, "_do_special_arena_flow", side_effect=AssertionError("不应执行特殊竞技场流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("special_arena", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("special_arena", "day")  # 标记本周期已完成。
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
        """成功分支：点击入口→赛跑确认进入特殊竞技场→点累计奖励区域→点领取→清弹窗→依次返回竞技场与方舟。"""
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value=True) as race_mock, \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "assert_screen", return_value=True) as assert_mock:
            self.task._do_special_arena_flow()
        race_mock.assert_called_once()  # 以赛跑确认进入目标界面（替代 transition）。
        self.assertEqual(["box_special_arena_reward"], [c.args[0] for c in click_box_mock.call_args_list])  # 点击累计奖励区域。
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["special_arena", "special_arena_reward_claim", "common_back", "common_back"], clicked)  # 入口→领取→逐级返回。
        dismiss_mock.assert_called_once()  # 领取后清理一次遮罩弹窗。
        self.assertEqual(["arena", "ark"], [c.args[0] for c in assert_mock.call_args_list])  # 依次断言回到竞技场与方舟界面。

    def test_flow_marks_complete_when_season_closed(self):
        """休赛期分支：点击入口后仅出现「赛季已结束」横幅→视为已完成收尾，不领取奖励。"""
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value="closed") as race_mock, \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "assert_screen", return_value=True) as assert_mock:
            self.task._do_special_arena_flow()  # 不应抛异常，正常收尾。
        race_mock.assert_called_once()  # 赛跑命中了休赛期横幅。
        clicked = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["special_arena", "common_back"], clicked)  # 仅点入口与返回，不点领取。
        click_box_mock.assert_not_called()  # 不点击累计奖励区域。
        dismiss_mock.assert_not_called()  # 不清理奖励弹窗。
        self.assertEqual(["ark"], [c.args[0] for c in assert_mock.call_args_list])  # 只断言回到方舟界面。

    def test_flow_raises_when_neither_entered_nor_closed(self):
        """异常分支：点击后既未进入目标界面也未出现横幅→抛 WaitFailedException 交由 try_step 恢复。"""
        with patch.object(self.task, "_nav_to_arena"), \
                patch.object(self.task, "wait_until", return_value=None), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "assert_screen"):
            with self.assertRaises(WaitFailedException):
                self.task._do_special_arena_flow()  # 真实导航异常走恢复协议。

    def test_hit_season_end_banner_matches_keyword(self):
        """横幅检测：OCR 命中赛季结束关键词返回 True、未命中返回 False，并锁定关键词与 OCR 区域。"""
        from src.tasks.ArkTask import _SEASON_END_BANNER_BOX, _SEASON_END_PATTERN  # 引用模式与区域，防止改名漂移。
        self.assertEqual("赛季已结束", _SEASON_END_PATTERN.pattern)  # 当前中文文案。
        self.assertEqual((0.36, 0.43, 0.64, 0.57), _SEASON_END_BANNER_BOX)  # 区域锁定为实机帧实测值。
        x, y, to_x, to_y = _SEASON_END_BANNER_BOX
        with patch.object(self.task, "ocr", return_value=[object()]) as ocr_mock:
            self.assertTrue(self.task._hit_season_end_banner())  # OCR 有命中即休赛期。
        call = ocr_mock.call_args_list[0].kwargs
        self.assertEqual(_SEASON_END_PATTERN, call["match"])  # 编译模式（部分匹配）。
        self.assertEqual((x, y, to_x, to_y), (call["x"], call["y"], call["to_x"], call["to_y"]))  # OCR 区域四边。
        with patch.object(self.task, "ocr", return_value=[]):
            self.assertFalse(self.task._hit_season_end_banner())  # OCR 无命中返回 False。

    def test_season_end_pattern_tolerates_trailing_punctuation(self):
        """框架过滤语义回归：OCR 文本带尾随句号（如「赛季已结束。」）时编译模式必须命中。"""
        from ok.feature.Box import Box, find_boxes_by_name  # 框架 ocr(match=...) 实际使用的过滤器。

        from src.tasks.ArkTask import _SEASON_END_PATTERN
        boxes = [Box(0, 0, 100, 20, confidence=1, name="赛季已结束。")]
        self.assertEqual(1, len(find_boxes_by_name(boxes, _SEASON_END_PATTERN)))  # 部分匹配容忍尾随标点。
        self.assertEqual([], find_boxes_by_name(boxes, ["赛季已结束"]))  # 普通字符串是全等比较，禁止回退成关键词列表。

    def test_race_primitive_clicks_entry_then_races(self):
        """赛跑原语：先点入口；横幅命中优先于目标界面（真实判定循环驱动，验证瞬态信号优先）。"""
        clock = [0.0]  # 可控时钟：用例显式推进，避免依赖真实时间。
        with patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "_hit_season_end_banner", side_effect=[False, True]), \
                patch.object(self.task, "is_screen", side_effect=[False]) as screen_mock:
            captured = {}

            def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):  # 手动驱动判定循环最多两轮。
                captured["pre_action"] = pre_action  # 捕获补点钩子。
                captured["settle_time"] = kwargs.get("settle_time")  # 瞬态信号必须禁用 settle。
                clock[0] = 6.0  # 推进到动画闸门（2 秒）之后，本轮才可能判目标界面。
                for _ in range(2):
                    result = condition()
                    if result is not None:
                        return result
                return None

            with patch.object(self.task, "wait_until", side_effect=fake_wait_until), \
                    patch("src.tasks.ArkTask.time.time", side_effect=lambda: clock[0]):
                result = self.task._click_entry_race_closed("special_arena", "special_arena")
        self.assertEqual(1, click_mock.call_count)  # 仅首次点击入口。
        self.assertEqual("special_arena", click_mock.call_args_list[0].args[0])  # 点击的是入口特征。
        self.assertEqual(0, click_mock.call_args_list[0].kwargs["after_sleep"])  # 点击后立即赛跑，不睡过横幅可见窗口。
        self.assertEqual("closed", result)  # 第二轮横幅命中胜出。
        self.assertEqual(0, captured["settle_time"])  # 首帧命中即短路，防止 settle 窗口内横幅淡出导致漏判。
        self.assertEqual(1, screen_mock.call_count)  # 横幅未命中时才判目标界面。

    def test_race_primitive_waits_animation_before_screen_verdict(self):
        """赛跑原语：进入动画窗口内不接受「已进入目标界面」（否则下游按未渲染按钮误判没次数直接退出）。"""
        clock = [0.0]  # 可控时钟：用例显式推进。
        with patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "_hit_season_end_banner", return_value=False), \
                patch.object(self.task, "is_screen", return_value=True) as screen_mock:
            captured = {}

            def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):
                captured["condition"] = condition  # 判定循环由本用例手动驱动。
                captured["pre_action"] = pre_action
                return

            with patch.object(self.task, "wait_until", side_effect=fake_wait_until), \
                    patch("src.tasks.ArkTask.time.time", side_effect=lambda: clock[0]):
                self.task._click_entry_race_closed("special_arena", "special_arena")
                race = captured["condition"]
                clock[0] = 1.0  # 点击后 1 秒：动画闸门（2 秒）未到。
                self.assertIsNone(race())  # 不判目标界面，继续轮询。
                self.assertEqual(0, screen_mock.call_count)  # 动画窗口内不碰界面判定。
                clock[0] = 3.0  # 点击后 3 秒：闸门已过。
                self.assertTrue(race())  # 此时才接受「已进入目标界面」。
        self.assertEqual(1, screen_mock.call_count)  # 闸门过后只判一次。

    def test_race_primitive_reclicks_once_when_stalled(self):
        """赛跑原语：超过 reclick_at 秒无信号时补点入口一次，且只补一次、补点后同样不睡。"""
        time_calls = []  # 记录每次 time.time() 调用序号，映射到模拟时刻。

        def fake_time():
            t = (0.0, 6.0, 12.0, 30.0)[min(len(time_calls), 3)]  # 前三次按剧本排列，之后恒为 30。
            time_calls.append(t)
            return t

        with patch.object(self.task, "wait_click_feature") as click_mock:
            captured = {}

            def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):
                captured["pre_action"] = pre_action  # 补点钩子由本用例手动驱动。
                return

            with patch.object(self.task, "wait_until", side_effect=fake_wait_until), \
                    patch("src.tasks.ArkTask.time.time", side_effect=fake_time):
                self.task._click_entry_race_closed("special_arena", "special_arena")
            pre = captured["pre_action"]
            pre()  # start=0，当前 6 秒：超过 reclick_at 阈值 → 补点一次。
            pre()  # 再次调用：已补点，不再重复。
        self.assertEqual(2, click_mock.call_count)  # 首次点击 + 一次补点。
        self.assertEqual("special_arena", click_mock.call_args_list[1].args[0])  # 补点仍是入口特征。
        self.assertEqual(0, click_mock.call_args_list[1].kwargs["after_sleep"])  # 补点后立即恢复轮询，覆盖第二次横幅。


class TestArkTaskSeasonEndBannerRealFrame(_DebugOffTestCase):
    """实机帧回归：休赛期横幅文字区域必须在真实帧上被 OCR 命中（区域标定漂移即失败）。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    FRAME = 'tests/images/arena_season_end.png'  # 1966x1104 实机帧：休赛期竞技场主页，白色横幅在画面中部。

    def test_banner_hit_on_real_frame(self):
        """真实 OCR（非 mock）：在实机帧上跑标定区域，命中「赛季已结束。」才算区域正确。"""
        frame = cv2.imread(self.FRAME)
        self.assertIsNotNone(frame)  # 帧必须存在，否则后面的 OCR 断言失去意义。
        with patch.object(type(self.task.executor), "frame", new_callable=PropertyMock, return_value=frame):
            self.assertTrue(self.task._hit_season_end_banner())  # 标定区域必须命中横幅首行关键词。


class TestArkTaskRankingReward(_DebugOffTestCase):
    """收取排名奖励子流程测试：覆盖成功/跳过/失败/红点缺失/奖励不可用等主要分支。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False  # 关闭企业塔子流程，隔离排名奖励测试。
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False  # 关闭模拟室子流程，隔离排名奖励测试。
        self.task.config["拦截战"] = False  # 关闭拦截战子流程，隔离排名奖励测试。
        self.task.config["异常拦截战"] = False  # 关闭异常拦截战子流程，隔离排名奖励测试。
        self.task.config["新人竞技场"] = False  # 关闭新人竞技场子流程，隔离排名奖励测试。
        self.task.config["特殊竞技场"] = False  # 关闭特殊竞技场子流程，隔离排名奖励测试。
        self.task.config["收取排名奖励"] = True  # 排名奖励子流程测试统一开启。
        self.task.config["冠军竞技场"] = False  # 关闭冠军竞技场应援子流程，隔离排名奖励测试。
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        exit_patcher = patch.object(self.task, "_exit_to_lobby")  # 拦截主流程收尾返回大厅步骤，避免测试触碰真实窗口。
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_disabled(self):
        self.task.config["收取排名奖励"] = False  # 用户未启用收取排名奖励。
        with patch.object(self.task, "_do_ranking_reward_flow", side_effect=AssertionError("不应执行收取排名奖励流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("ranking_reward", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("ranking_reward", "day")  # 标记本周期已完成。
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
        """无红点分支：不点击任何入口，直接在方舟界面收尾（由调用方标记完成）。"""
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "find_red_dot", return_value=None) as red_dot_mock, \
                patch.object(self.task, "transition", side_effect=AssertionError("无红点时不应进入排名界面")), \
                patch.object(self.task, "click_box", side_effect=AssertionError("无红点时不应点击")):
            self.task._do_ranking_reward_flow()
        red_dot_mock.assert_called_once_with("box_ark_ranking_badge")  # 红点判定区域入参锁定。

    def test_flow_reward_unavailable_backs_out_without_claim(self):
        """奖励不可用分支：进入排名界面后判态为灰白，不领取，返回方舟。"""
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 排名徽标红点。
        reward_box = Box(1800, 600, 120, 40, confidence=1, name="box_ark_ranking_reward_feature")  # 奖励判定区域。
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
        assert_called_once_semantic(transition_mock, "ark_ranking", click_feature="ark_ranking")  # 点击排名入口并确认进入排名界面。
        enabled_mock.assert_called_once_with(reward_box)  # 判态入参应为奖励区域。
        assert_called_once_semantic(click_mock, "common_back", raise_if_not_found=True)  # 仅一次返回点击。
        assert_mock.assert_called_once_with("ark")  # 断言回到方舟界面（基类原语默认超时 10 秒）。

    def test_flow_reward_region_missing_treated_unavailable(self):
        """奖励区域特征缺失（coco 异常）时按不可用处理，直接返回方舟。"""
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 排名徽标红点。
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
        """成功分支：进入排名界面→判态可用→点击奖励区域→清弹窗→返回方舟。"""
        red_dot = Box(1387, 804, 36, 45, confidence=1, name="red_dot")  # 排名徽标红点。
        reward_box = Box(1800, 600, 120, 40, confidence=1, name="box_ark_ranking_reward_feature")  # 奖励判定区域。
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
        assert_called_once_semantic(click_box_mock, reward_box)  # 点击可领取的奖励区域。
        dismiss_mock.assert_called_once()  # 领取后必出奖励遮罩，等待并清理（默认 wait_for_popup=True）。
        assert_called_once_semantic(click_mock, "common_back", raise_if_not_found=True)  # 返回方舟。
        assert_mock.assert_called_once_with("ark")  # 断言已回到方舟界面（基类原语默认超时 10 秒）。

    def test_ranking_screen_registered(self):
        self.assertIn("ark_ranking", self.task.screens)  # 排名界面已注册。
        self.assertEqual(["ark_ranking_page"], self.task.screens["ark_ranking"]["features"])  # 以页面特征判定。


class TestArkTaskInterception(_DebugOffTestCase):
    """拦截战子流程测试：覆盖跳过/互斥/成功/失败/已完成跳过及通用与异常个体各分支。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False  # 关闭企业塔子流程，隔离拦截战测试。
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False  # 关闭模拟室子流程，隔离拦截战测试。
        self.task.config["新人竞技场"] = False  # 关闭新人竞技场子流程，隔离拦截战测试。
        self.task.config["对手选择策略"] = self.task.default_config["对手选择策略"]
        self.task.config["特殊竞技场"] = False  # 关闭特殊竞技场子流程，隔离拦截战测试。
        self.task.config["收取排名奖励"] = False  # 关闭收取排名奖励子流程，隔离拦截战测试。
        self.task.config["冠军竞技场"] = False  # 关闭冠军竞技场应援子流程，隔离拦截战测试。
        self.task.config["拦截战"] = False  # 拦截战子流程测试默认关闭。
        self.task.config["异常拦截战"] = False  # 异常拦截战子流程测试默认关闭。
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        exit_patcher = patch.object(self.task, "_exit_to_lobby")  # 拦截主流程收尾返回大厅步骤，避免测试触碰真实窗口。
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_both_disabled(self):
        """通用与异常拦截战均未开启：整段跳过且不标记完成。"""
        with patch.object(self.task, "_do_interception_flow", side_effect=AssertionError("均关闭时不应执行流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("interception", "day"))

    def test_skip_when_both_enabled_mutual_exclusion(self):
        """两种拦截战同时开启（互斥配置）：整段跳过且不标记完成。"""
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
        self.task.mark_done("interception", "day")  # 标记本周期已完成。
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
        self.assertEqual(2, wait_mock.call_args_list[0].kwargs["settle_time"])  # 页面特征需稳定命中，防动画早期单帧命中即分流。

    def test_flow_dispatches_to_anomaly(self):
        self.task.config["异常拦截战"] = True
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "wait_until", return_value=True) as wait_mock, \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_do_anomaly_interception") as anomaly_mock:
            self.task._do_interception_flow()
        anomaly_mock.assert_called_once()
        self.assertEqual(2, wait_mock.call_args_list[0].kwargs["settle_time"])  # 页面特征需稳定命中，防动画早期单帧命中即分流。

    def test_common_flow_finishes_when_both_battles_unavailable(self):
        """通用拦截战：首轮快速战斗可用→点击并战斗→次轮两种战斗均不可用→返回方舟。"""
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
        self.assertEqual([quick, quick, start], [c.args[0] for c in enabled_mock.call_args_list])  # 判态区域依次为快速/快速/普通。
        assert_called_once_semantic(click_mock, quick)  # 仅快速战斗被点击一次。
        battle_mock.assert_called_once_with("common_interception_page")  # 战斗等待回到通用拦截战界面。
        back_mock.assert_called_once_with("interception_page", "ark")  # 逐级返回方舟。

    def test_common_flow_switches_tab_when_on_anomaly(self):
        """入口停在异常个体标签页：先切换到通用拦截战标签再进入。"""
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
        assert_mock.assert_called_once_with("anomaly_interception_page")  # 先确认停在异常个体标签。
        self.assertEqual("common_interception_disable", transition_mock.call_args_list[0].kwargs["click_feature"])  # 切换标签。

    def test_anomaly_flow_unavailable_returns_to_ark(self):
        """异常个体不可进入（未解锁/次数用尽）：动画容忍轮询内持续禁用→不匹配 BOSS、不进队伍选择，直接返回方舟。"""
        self.task.config["异常拦截战"] = True
        enter = Box(3, 3, 10, 10, confidence=1, name="box_anomaly_interception_battle_enter")
        with patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", return_value=enter), \
                patch.object(self.task, "wait_until", return_value=False) as wait_mock, \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "_back_through_screens") as back_mock, \
                patch.object(self.task, "_match_anomaly_boss", side_effect=AssertionError("不可进入时不应匹配BOSS")), \
                patch.object(self.task, "transition", side_effect=AssertionError("不可进入时不应进入队伍选择")):
            self.task._do_anomaly_interception()
            entry_available = wait_mock.call_args_list[0].args[0]()  # 判定函数当前应判禁用（入口不可用）。
        wait_mock.assert_called_once()  # 动画容忍轮询判定入口可用性。
        self.assertEqual(8, wait_mock.call_args_list[0].kwargs["time_out"])  # 动画容忍窗口锁定。
        self.assertEqual(1.5, wait_mock.call_args_list[0].kwargs["settle_time"])  # 稳定时长锁定。
        self.assertFalse(entry_available)  # 判定函数当前返回禁用（入口不可用）。
        back_mock.assert_called_once_with("ark")  # 从异常个体标签页直接返回方舟。

    def test_anomaly_flow_quick_then_quick_only_ends(self):
        """异常个体：入口动画容忍判为可用→首轮快速战斗拉满次数并开始→次轮不可快速且只进行快速战斗→结束返回方舟（不点普通战斗）。"""
        self.task.config["异常拦截战"] = True
        self.task.config["只进行快速战斗"] = True
        enter = Box(3, 3, 10, 10, confidence=1, name="box_anomaly_interception_battle_enter")
        quick = Box(4, 4, 10, 10, confidence=1, name="box_anomaly_interception_quick_battle_feature")
        max_btn = Box(5, 5, 10, 10, confidence=1, name="custom_quick_battle_max")
        with patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=[enter, quick, quick]), \
                patch.object(self.task, "wait_until", return_value=True) as wait_mock, \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, False]), \
                patch.object(self.task, "_match_anomaly_boss"), \
                patch.object(self.task, "transition"), \
                patch.object(self.task, "_select_anomaly_team_if_configured") as team_mock, \
                patch.object(self.task, "wait_feature") as page_mock, \
                patch.object(self.task, "find_one", return_value=max_btn) as find_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "_wait_interception_battle") as battle_mock, \
                patch.object(self.task, "_back_through_screens") as back_mock:
            self.task._do_anomaly_interception()
        wait_mock.assert_called_once()  # 入口动画容忍轮询判为可用后进入流程。
        team_mock.assert_called_once()  # 快速战斗前只选一次队伍。
        assert_called_once_semantic(page_mock, "custom_quick_battle_page", raise_if_not_found=True, vertical_variance=0.03)  # 等待次数选择弹窗。
        assert_called_once_semantic(find_mock, "custom_quick_battle_max", vertical_variance=0.03, threshold=0.75)  # 识别拉满次数按钮。
        self.assertEqual([quick, max_btn, "box_custom_quick_battle_start"],
                         [c.args[0] for c in click_mock.call_args_list])  # 快速战斗→拉满→开始。
        battle_mock.assert_called_once_with("anomaly_interception_team_select_page")  # 战斗等待回到队伍选择界面。
        back_mock.assert_called_once_with("anomaly_interception_page", "ark")  # 逐级返回方舟。

    def test_anomaly_flow_quick_battle_without_max_still_starts(self):
        """异常个体：次数弹窗未识别到 MAX 时按默认次数直接开始快速战斗。"""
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
                         [c.args[0] for c in click_mock.call_args_list])  # 未识别到 MAX 时只点快速战斗与开始。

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
        assert_called_once_semantic(click_mock, team_box)  # 队伍未激活点击一次后激活。

    def test_match_anomaly_boss_noop_when_already_matching(self):
        self.task.config["BOSS选择"] = "克拉肯"
        object_box = Box(6, 6, 10, 10, confidence=1, name="box_anomaly_interception_object")
        with patch.object(self.task, "get_box_by_name", return_value=object_box), \
                patch.object(self.task, "ocr", return_value=True) as ocr_mock, \
                patch.object(self.task, "wait_click_feature", side_effect=AssertionError("已匹配时不应切换")):
            self.task._match_anomaly_boss()
        ocr_mock.assert_called_once()  # 仅识别一次当前 BOSS。

    def test_match_anomaly_boss_switches_then_matches(self):
        self.task.config["BOSS选择"] = "死神"
        object_box = Box(6, 6, 10, 10, confidence=1, name="box_anomaly_interception_object")
        with patch.object(self.task, "get_box_by_name", return_value=object_box), \
                patch.object(self.task, "ocr", side_effect=[False, True]) as ocr_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock:
            self.task._match_anomaly_boss()
        self.assertEqual(2, ocr_mock.call_count)  # 首检未命中→切换后再检命中。
        assert_called_once_semantic(click_mock, "anomaly_interception_object_selector", raise_if_not_found=True)

    def test_wait_interception_battle_confirm_and_return(self):
        confirm = Box(7, 7, 10, 10, confidence=1, name="confirm")
        with patch.object(self.task, "wait_battle_finish", return_value=("success", confirm)), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "assert_screen") as assert_mock:
            self.task._wait_interception_battle("common_interception_page")
        assert_called_once_semantic(click_mock, confirm)  # 点击结算确认按钮。
        assert_called_once_semantic(assert_mock, "common_interception_page")  # 断言回到战斗前界面。

    def test_wait_interception_battle_timeout_raises(self):
        with patch.object(self.task, "wait_battle_finish", return_value=(None, None)), \
                patch.object(self.task, "click_box", side_effect=AssertionError("超时不应点击")):
            with self.assertRaises(WaitFailedException):
                self.task._wait_interception_battle("common_interception_page")

    def test_interception_screens_registered(self):
        self.assertIn("interception_page", self.task.screens)  # 通用拦截战标签页已注册。
        self.assertEqual(["common_interception_active"], self.task.screens["interception_page"]["features"])  # active 特征消歧。
        self.assertIn("anomaly_interception_page", self.task.screens)  # 异常个体拦截战标签页已注册。
        self.assertIn("common_interception_page", self.task.screens)  # 通用拦截战关卡页已注册。
        self.assertIn("anomaly_interception_team_select_page", self.task.screens)  # 异常个体队伍选择页已注册。


class TestArkTaskChampionArena(_DebugOffTestCase):
    """冠军竞技场应援子流程测试：覆盖跳过/已完成/成功/失败/应援期闸门/占比选择/结果遮罩/弹窗缺失等分支。"""

    task_class = ArkTask
    task: ArkTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'ArkTask')
        self.task.config["企业塔"] = False  # 关闭企业塔子流程，隔离冠军竞技场应援测试。
        self.task.config["关闭自动爬塔"] = self.task.default_config["关闭自动爬塔"]
        self.task.config["模拟室"] = False  # 关闭模拟室子流程，隔离冠军竞技场应援测试。
        self.task.config["拦截战"] = False  # 关闭拦截战子流程，隔离冠军竞技场应援测试。
        self.task.config["异常拦截战"] = False  # 关闭异常拦截战子流程，隔离冠军竞技场应援测试。
        self.task.config["新人竞技场"] = False  # 关闭新人竞技场子流程，隔离冠军竞技场应援测试。
        self.task.config["特殊竞技场"] = False  # 关闭特殊竞技场子流程，隔离冠军竞技场应援测试。
        self.task.config["收取排名奖励"] = False  # 关闭收取排名奖励子流程，隔离冠军竞技场应援测试。
        self.task.config["冠军竞技场"] = True  # 冠军竞技场应援子流程测试统一开启。
        self.task.clear_done("tribe_tower")
        self.task.clear_done("simulation")
        self.task.clear_done("interception")
        self.task.clear_done("rookie_arena")
        self.task.clear_done("special_arena")
        self.task.clear_done("ranking_reward")
        self.task.clear_done("champion_arena")
        self.task.failed_towers = []
        exit_patcher = patch.object(self.task, "_exit_to_lobby")  # 拦截主流程收尾返回大厅步骤，避免测试触碰真实窗口。
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)

    def test_skip_when_disabled(self):
        self.task.config["冠军竞技场"] = False  # 用户未启用冠军竞技场应援。
        with patch.object(self.task, "_do_champion_arena_cheer_flow", side_effect=AssertionError("不应执行应援流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertFalse(self.task.is_done("champion_arena", "day"))

    def test_skip_when_already_done(self):
        self.task.mark_done("champion_arena", "day")  # 标记本周期已完成。
        with patch.object(self.task, "_do_champion_arena_cheer_flow", side_effect=AssertionError("不应执行应援流程")), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_nav_to_ark"):
            self.task.run()
        self.assertTrue(self.task.is_done("champion_arena", "day"))

    def test_success_marks_done(self):
        with patch.object(self.task, "_nav_to_ark"), \
                patch.object(self.task, "_do_champion_arena_cheer_flow") as flow_mock:
            self.task.run()
        flow_mock.assert_called_once()
        self.assertTrue(self.task.is_done("champion_arena", "day"))

    def test_failure_not_marked_done(self):
        with patch.object(self.task, "try_step", side_effect=[True, False]):
            self.task.run()
        self.assertFalse(self.task.is_done("champion_arena", "day"))

    def test_closed_by_calendar_when_snapshot_unavailable(self):
        """快照不可用（无缓存/不新鲜）：交回实机判定，不因日历跳过。"""
        for snapshot in (None, event_calendar.CalendarSnapshot(fetched_at=0, events=(), status={})):
            with patch.object(event_calendar, "load_snapshot", return_value=snapshot):
                self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.UNKNOWN)

    def test_closed_by_calendar_when_no_betting_entry(self):
        """新鲜缓存里没有应援条目：官方已下架/赛季结束，视为不在应援期。"""
        snapshot = event_calendar.CalendarSnapshot(fetched_at=int(time.time()), events=(), status={'arena': [
            {'type': 'ArenaChampionSeason', 'start_time': '100', 'end_time': '200'},
            {'type': 'ArenaChampionBattle64', 'start_time': '100', 'end_time': '200'}]})  # 只有赛季总窗口与对战段。
        with patch.object(event_calendar, "load_snapshot", return_value=snapshot):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.CLOSED)

    def test_closed_by_calendar_matches_any_betting_window(self):
        """6 段应援窗口按前缀一次取全：落在任一段内执行，段外跳过。"""
        now = int(time.time())
        snapshot = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': str(now - 200), 'end_time': str(now - 100)},
            {'type': 'ArenaChampionBetting32', 'start_time': str(now - 10), 'end_time': str(now + 100)}]})
        with patch.object(event_calendar, "load_snapshot", return_value=snapshot):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.OPEN)  # 处于第二段应援窗口内。
        outside = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': str(now - 200), 'end_time': str(now - 100)}]})
        with patch.object(event_calendar, "load_snapshot", return_value=outside):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.CLOSED)  # 两段之间的对战间隙。

    def test_closed_by_calendar_uses_stale_same_day_snapshot(self):
        """30 分钟 TTL 已过但仍是当日快照：固定应援日程依然有效，不在窗口内必须跳过。"""
        now = int(time.time())
        outside = event_calendar.CalendarSnapshot(fetched_at=now - 3600, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting16', 'start_time': str(now - 7200), 'end_time': str(now - 3600)}]})
        with patch.object(event_calendar, 'day_reset_time', return_value=now - 86400), \
                patch.object(event_calendar, "load_snapshot", return_value=outside):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.CLOSED)  # 当日过期快照 + 窗口已结束 → 跳过。
        inside = event_calendar.CalendarSnapshot(fetched_at=now - 3600, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting8', 'start_time': str(now - 10), 'end_time': str(now + 100)}]})
        with patch.object(event_calendar, 'day_reset_time', return_value=now - 86400), \
                patch.object(event_calendar, "load_snapshot", return_value=inside):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.OPEN)  # 当日过期快照 + 在窗口内 → 执行。

    def test_closed_by_calendar_falls_back_on_previous_day_snapshot(self):
        """跨过每日刷新的隔日快照不再可信，交回实机判定。"""
        now = int(time.time())
        snapshot = event_calendar.CalendarSnapshot(fetched_at=now - 86400, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting8', 'start_time': str(now - 10), 'end_time': str(now + 100)}]})
        with patch.object(event_calendar, 'day_reset_time', return_value=now - 3600), \
                patch.object(event_calendar, "load_snapshot", return_value=snapshot):
            self.assertEqual(self.task._cheer_window(), event_calendar.WindowState.UNKNOWN)  # 无当日快照：按实机状态判断。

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
        """构造应援流程的公共补丁栈与 mock（返回上下文管理器与关键 mock 字典）。"""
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
        stack.enter_context(patch.object(self.task, "_cheer_side_selected", return_value=False))  # 默认未应援过（两侧按钮都未选择）。
        stack.enter_context(patch.object(self.task, "_nav_to_arena"))
        stack.enter_context(patch.object(self.task, "_cheer_button_present", return_value=True))  # 默认入口界面有应援按钮。
        stack.enter_context(patch.object(event_calendar, "load_snapshot", return_value=None))  # 段号未知，入口按默认顺序。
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
        self.assertEqual({"冠军竞技场应援": "待核实"}, issues)

    def test_flow_cheers_red_dominant_side(self):
        """成功分支：应援现状红橙段占优 → 选左侧选手 → 确认应援 → 逐级返回方舟。"""
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        with stack:
            self.task._do_champion_arena_cheer_flow()
        assert_any_call_semantic(mocks['transition'], "carena_home", click_feature="champion_arena")  # 竞技场→冠军竞技场主界面。
        assert_any_call_semantic(mocks['open_page'], "carena_promotion", "box_carena_promotion_enter")  # 主界面→晋级赛界面（含结果遮罩清理）。
        self.assertEqual(["box_carena_cheer_button", "box_carena_cheer_detail_confirm"],
                         [c.args[0] for c in mocks['click_box'].call_args_list])  # 开弹窗→提交应援。
        assert_called_once_semantic(mocks['dismiss'], wait_for_popup=False)  # 进晋级赛界面后先清上一轮应援的奖励遮罩（无遮罩立即返回）。
        assert_any_call_semantic(mocks['wait_click_feature'], "carena_cheer_detail_p1", raise_if_not_found=True)  # 选红橙段对应的左侧选手。
        self.assertEqual(["carena_home", "arena", "ark"],
                         [c.args[0] for c in mocks['assert_screen'].call_args_list])  # 晋级赛→主界面→竞技场→方舟逐级返回。
        mocks['bar'].assert_called_once()  # 占比条判态入参为标注区域。

    def test_flow_cheers_blue_dominant_side(self):
        """成功分支：蓝段占优 → 选右侧选手。"""
        stack, mocks = self._cheer_flow_mocks(red_dominant=False)
        with stack:
            self.task._do_champion_arena_cheer_flow()
        assert_any_call_semantic(mocks['wait_click_feature'], "carena_cheer_detail_p2", raise_if_not_found=True)  # 选蓝段对应的右侧选手。

    def test_cheer_round_from_calendar(self):
        """段号取自活动日历当前应援段；缓存不可用或不在任何窗口内返回 None（入口按默认顺序试）。"""
        now = int(time.time())
        active = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting64', 'start_time': str(now - 200), 'end_time': str(now - 100)},
            {'type': 'ArenaChampionBetting8', 'start_time': str(now - 10), 'end_time': str(now + 100)}]})
        with patch.object(event_calendar, "load_snapshot", return_value=active):
            self.assertEqual("8", self.task._carena_cheer_round())  # 当前落在 8 强应援段。
        stale_same_day = event_calendar.CalendarSnapshot(fetched_at=now - 3600, events=(), status=active.status)  # TTL 已过但仍是当日快照。
        with patch.object(event_calendar, 'day_reset_time', return_value=now - 86400), \
                patch.object(event_calendar, "load_snapshot", return_value=stale_same_day):
            self.assertEqual("8", self.task._carena_cheer_round())  # 当日过期快照仍可确定段号。
        stale = event_calendar.CalendarSnapshot(fetched_at=0, events=(), status=active.status)  # 已过新鲜期。
        with patch.object(event_calendar, "load_snapshot", return_value=stale):
            self.assertIsNone(self.task._carena_cheer_round())  # 缓存不可用：段号未知。
        gap = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status={'arena': [
            {'type': 'ArenaChampionBetting8', 'start_time': str(now - 200), 'end_time': str(now - 100)}]})
        with patch.object(event_calendar, "load_snapshot", return_value=gap):
            self.assertIsNone(self.task._carena_cheer_round())  # 两段之间的对战间隙。
        with patch.object(event_calendar, "load_snapshot", return_value=None):
            self.assertIsNone(self.task._carena_cheer_round())  # 无缓存。

    def test_carena_cheer_entry_order_follows_round(self):
        """入口顺序：8/4/2 强冠军争霸赛卡片优先，其余段号与段号未知时晋级赛卡片优先。"""
        for round_ in ("8", "4", "2"):
            with patch.object(self.task, "_carena_cheer_round", return_value=round_):
                self.assertEqual(["carena_champion", "carena_promotion"],
                                 [screen for screen, _ in self.task._carena_cheer_entry_order()])
        for round_ in ("64", "32", "16", None):
            with patch.object(self.task, "_carena_cheer_round", return_value=round_):
                self.assertEqual(["carena_promotion", "carena_champion"],
                                 [screen for screen, _ in self.task._carena_cheer_entry_order()])

    def test_flow_enters_champion_card_on_final_rounds(self):
        """8/4/2 强应援段：点冠军争霸赛卡片进入应援界面，不再试晋级赛卡片。"""
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        with stack:
            stack.enter_context(patch.object(self.task, "_carena_cheer_round", return_value="2"))
            self.task._do_champion_arena_cheer_flow()
        assert_any_call_semantic(mocks['open_page'], "carena_champion", "box_carena_champion_enter")  # 走冠军争霸赛卡片。
        self.assertNotIn("carena_promotion", [c.args[0] for c in mocks['open_page'].call_args_list])  # 不试晋级赛卡片。
        self.assertEqual(["box_carena_cheer_button", "box_carena_cheer_detail_confirm"],
                         [c.args[0] for c in mocks['click_box'].call_args_list])  # 应援按钮与确认按钮位置一致。
        self.assertEqual(["carena_home", "arena", "ark"],
                         [c.args[0] for c in mocks['assert_screen'].call_args_list])  # 收尾仍按三层逐级返回方舟。

    def test_flow_switches_entry_when_no_cheer_button(self):
        """入口界面没有应援按钮：退回主界面换另一个入口，进入有按钮的界面后照常应援。"""
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        with stack:
            stack.enter_context(patch.object(self.task, "_cheer_button_present", side_effect=[False, True]))
            self.task._do_champion_arena_cheer_flow()
        self.assertEqual(["carena_promotion", "carena_champion"],
                         [c.args[0] for c in mocks['open_page'].call_args_list])  # 先晋级赛后冠军争霸赛。
        self.assertEqual("carena_home", mocks['assert_screen'].call_args_list[0].args[0])  # 无按钮时先退回主界面。
        self.assertEqual(["box_carena_cheer_button", "box_carena_cheer_detail_confirm"],
                         [c.args[0] for c in mocks['click_box'].call_args_list])  # 换到有按钮的界面后照常应援。

    def test_flow_raises_when_no_entry_has_cheer_button(self):
        """两个入口界面都没有应援按钮：抛 WaitFailedException 交 try_step 恢复，不点应援按钮。"""
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        with stack:
            stack.enter_context(patch.object(self.task, "_cheer_button_present", return_value=False))
            with self.assertRaises(WaitFailedException):
                self.task._do_champion_arena_cheer_flow()
        mocks['click_box'].assert_not_called()  # 未点应援按钮。
        self.assertEqual(["carena_home", "carena_home"],
                         [c.args[0] for c in mocks['assert_screen'].call_args_list])  # 两次尝试后各退回主界面。

    def test_cheer_button_present_uses_ocr_in_button_area(self):
        """应援按钮判据：底部区域 OCR「应援」文字且按钮区域高亮可用才视为有按钮。"""
        text_box = Box(1200, 1250, 200, 80, confidence=1, name="cheer_text")
        button_box = Box(1158, 1269, 49, 45, confidence=1, name="box_carena_cheer_button")
        with patch.object(self.task, "box_of_screen", return_value=text_box) as box_mock, \
                patch.object(self.task, "wait_until", side_effect=lambda condition, **kwargs: condition()) as wait_mock, \
                patch.object(self.task, "ocr", return_value=[text_box]) as ocr_mock, \
                patch.object(self.task, "get_box_by_name", return_value=button_box) as button_mock, \
                patch.object(self.task, "is_feature_enabled", return_value=True) as enabled_mock:
            self.assertTrue(self.task._cheer_button_present())  # 命中「应援」文字且按钮可用。
        self.assertEqual([((0.42, 0.84, 0.58, 0.94),)], box_mock.call_args_list)  # 区域固定在页面底部中央。
        ocr_mock.assert_called_once_with(box=text_box, match="应援")  # 只搜按钮文字。
        button_mock.assert_called_once_with("box_carena_cheer_button")  # 用按钮区域判可用态。
        enabled_mock.assert_called_once_with(button_box)  # 高亮彩色才算可点。
        self.assertEqual(5, wait_mock.call_args.kwargs['time_out'])  # 等过场动画的容忍时间。
        with patch.object(self.task, "box_of_screen", return_value=text_box), \
                patch.object(self.task, "wait_until", side_effect=lambda condition, **kwargs: condition()), \
                patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "get_box_by_name") as missing_mock:
            self.assertFalse(self.task._cheer_button_present())  # 没有该文字即视为没有按钮。
            missing_mock.assert_not_called()  # 无文字时不再判按钮可用态。

    def test_cheer_button_present_rejects_disabled_button(self):
        """非应援期页面仍有灰色「应援」文字：按钮区域为灰白禁用态时不算可点。"""
        text_box = Box(1200, 1250, 200, 80, confidence=1, name="cheer_text")
        button_box = Box(1158, 1269, 49, 45, confidence=1, name="box_carena_cheer_button")
        with patch.object(self.task, "box_of_screen", return_value=text_box), \
                patch.object(self.task, "wait_until", side_effect=lambda condition, **kwargs: condition()), \
                patch.object(self.task, "ocr", return_value=[text_box]), \
                patch.object(self.task, "get_box_by_name", return_value=button_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False):
            self.assertFalse(self.task._cheer_button_present())  # 灰白禁用态不点击。

    def test_carena_result_overlay_control_uses_prompt(self):
        """结果遮罩判据：在下半屏中央 OCR 翻页提示，命中即有遮罩，否则无遮罩。"""
        prompt_box = Box(900, 900, 200, 30, confidence=1, name="点击进行下一步")
        with patch.object(self.task, "box_of_screen", return_value=Box(0, 0, 100, 100, name="region")) as box_mock, \
                patch.object(self.task, "ocr", side_effect=[[prompt_box], []]) as ocr_mock:
            self.assertIs(prompt_box, self.task._carena_result_overlay_control())  # 命中翻页提示。
            self.assertIsNone(self.task._carena_result_overlay_control())  # 无提示即无遮罩。
        self.assertEqual([((1 / 3, 0.6, 2 / 3, 0.84),), ((1 / 3, 0.6, 2 / 3, 0.84),)],
                         box_mock.call_args_list)  # 区域固定在屏幕中下部，且避开底部应援按钮区。
        prompt_patterns = ocr_mock.call_args_list[0].kwargs["match"]  # 翻页提示的匹配模式列表。
        self.assertIn(self.task._CLICK_TO_PROCEED_PATTERN, prompt_patterns)  # 覆盖「点击进行下一步」。

    def test_dismiss_carena_result_overlay_clicks_control_once(self):
        """遮罩清理：当前页有推进控件时只点一次；无遮罩时不点击。"""
        control = Box(900, 900, 200, 30, confidence=1, name="点击进行下一步")
        with patch.object(self.task, "_carena_result_overlay_control", side_effect=[control, None]), \
                patch.object(self.task, "click_box") as click_mock:
            self.assertTrue(self.task._dismiss_carena_result_overlay_once())  # 有遮罩：点一页。
            self.assertFalse(self.task._dismiss_carena_result_overlay_once())  # 无遮罩：不点。
        click_mock.assert_called_once_with(control, after_sleep=1)  # 每次只推进一页。

    def test_open_carena_page_waits_for_overlay_free_screen(self):
        """入场等待：先点卡片，再在轮询里清结果遮罩，标题可见且遮罩消失才算进入。"""
        entry = "box_carena_promotion_enter"
        waits = []  # 记录两轮 wait_until 的判定条件与清遮罩钩子。

        def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):
            waits.append((condition, pre_action))
            return True

        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_until", side_effect=fake_wait_until), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_carena_result_overlay_control", return_value=None):
            self.task._open_carena_cheer_page("carena_promotion", entry)
            self.assertTrue(waits[1][0]())  # 标题可见且无遮罩：判为已进入。
            self.assertEqual("_dismiss_carena_result_overlay_once", waits[1][1].__name__)  # 轮询期间清遮罩。
        self.assertEqual(2, len(waits))  # 首信号等待 + 就绪等待。
        click_mock.assert_called_once_with(entry, after_sleep=1)  # 只点一次入口卡片。

    def test_open_carena_page_raises_when_overlay_never_clears(self):
        """入场超时：结果遮罩一直清不掉时抛 WaitFailedException 交 try_step 恢复。"""
        overlay = Box(900, 900, 200, 30, confidence=1, name="点击进行下一步")
        with patch.object(self.task, "click_box"), \
                patch.object(self.task, "wait_until", side_effect=[True, False]), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "current_screen", return_value=None), \
                patch.object(self.task, "_carena_result_overlay_control", return_value=overlay):
            with self.assertRaises(WaitFailedException):
                self.task._open_carena_cheer_page("carena_promotion", "box_carena_promotion_enter")  # 就绪等待超时。

    def test_flow_raises_when_dialog_missing(self):
        """异常分支：点击应援按钮后弹窗未出现 → 抛 WaitFailedException 交由 try_step 恢复，不提交应援。"""
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        mocks['wait_until'].return_value = False  # 弹窗始终未出现。
        with stack:
            with self.assertRaises(WaitFailedException):
                self.task._do_champion_arena_cheer_flow()
        mocks['wait_click_feature'].assert_not_called()  # 未选边。
        self.assertEqual(["box_carena_cheer_button"], [c.args[0] for c in mocks['click_box'].call_args_list])  # 未点确认。

    def test_cheer_dialog_open_any_side_button(self):
        """弹窗判据：左右两个选择按钮任一命中即视为已弹出（弹窗不注册界面）。"""
        with patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: Box(1, 1, 2, 2, name=name)
                if name == "carena_cheer_detail_p2" else None):
            self.assertTrue(self.task._cheer_dialog_open())  # 仅右侧按钮命中。
        with patch.object(self.task, "find_one", return_value=None):
            self.assertFalse(self.task._cheer_dialog_open())  # 两侧均未命中。

    def test_flow_skips_when_side_already_selected(self):
        """已应援分支：某一侧已是「已选择」→ 不选边不点应援，关掉弹窗后仍逐级返回方舟。"""
        stack, mocks = self._cheer_flow_mocks(red_dominant=True)
        close_mock = stack.enter_context(patch.object(self.task, "_close_cheer_dialog"))
        with stack:
            stack.enter_context(patch.object(self.task, "_cheer_side_selected", return_value=True))
            self.task._do_champion_arena_cheer_flow()
        self.assertEqual(["common_back", "common_back", "common_back"],
                         [c.args[0] for c in mocks['wait_click_feature'].call_args_list])  # 只逐级返回三层，不点「选择」按钮。
        mocks['dismiss'].assert_called_once()  # 进晋级赛界面后照样先清奖励遮罩。
        self.assertEqual(["box_carena_cheer_button"], [c.args[0] for c in mocks['click_box'].call_args_list])  # 不点应援确认。
        close_mock.assert_called_once()  # 关掉弹窗。
        self.assertEqual(["carena_home", "arena", "ark"],
                         [c.args[0] for c in mocks['assert_screen'].call_args_list])  # 仍按三层逐级返回方舟收尾。

    def test_cheer_side_selected_by_missing_template(self):
        """已选择判据：某一侧模板缺失即该侧已选择；两侧都在则未应援过。"""
        def find_one(name, *args, **kwargs):  # 该侧「选择」按钮命中。
            return Box(1, 1, 2, 2, name=name)

        with patch.object(self.task, "find_one", side_effect=find_one):
            self.assertFalse(self.task._cheer_side_selected())  # 两侧都是未选择样式。
        with patch.object(self.task, "find_one", side_effect=lambda name, *a, **k: None
                if name == "carena_cheer_detail_p1" else Box(1, 1, 2, 2, name=name)):
            self.assertTrue(self.task._cheer_side_selected())  # 左侧已选择（模板换样式后失配）。

    def test_recover_to_lobby_closes_cheer_dialog_first(self):
        """失败恢复：应援弹窗开着时先关弹窗（否则模态框吞掉主页点击，重试直接放弃）。"""
        with patch.object(self.task, "_cheer_dialog_open", return_value=True), \
                patch.object(self.task, "_close_cheer_dialog") as close_mock, \
                patch.object(self.task, "_close_simulation_overclock_popup", return_value=False), \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True) as base_mock:
            self.assertTrue(self.task._recover_to_lobby())
        close_mock.assert_called_once()  # 先关弹窗。
        base_mock.assert_called_once()  # 再走基类恢复协议。
        with patch.object(self.task, "_cheer_dialog_open", return_value=False), \
                patch.object(self.task, "_close_cheer_dialog") as close_mock, \
                patch.object(self.task, "_close_simulation_overclock_popup", return_value=False), \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True):
            self.task._recover_to_lobby()
        close_mock.assert_not_called()  # 弹窗没开时不额外点击。

    def test_cheer_target_feature_raises_when_ratio_missing(self):
        """占比条区域特征缺失（coco 异常）→ 抛 WaitFailedException 由 try_step 恢复，不盲选。"""
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            with self.assertRaises(WaitFailedException):
                self.task._cheer_target_feature()

    def test_champion_bar_red_dominant_by_hue(self):
        """占比条判态：红橙段像素多于蓝段返回 True，反之 False，无帧时保守返回 False。"""
        red_major = np.zeros((40, 100, 3), dtype=np.uint8)  # 高 40、宽 100 的条体帧。
        red_major[:, :60] = (0, 0, 255)  # 左侧 60 列红橙（BGR）。
        red_major[:, 60:] = (255, 0, 0)  # 右侧 40 列蓝（BGR）。
        blue_major = np.zeros((40, 100, 3), dtype=np.uint8)  # 蓝段占优的条体帧。
        blue_major[:, :30] = (0, 0, 255)  # 左侧 30 列红橙。
        blue_major[:, 30:] = (255, 0, 0)  # 右侧 70 列蓝。
        box = Box(0, 0, 100, 40, confidence=1, name="box_carena_cheer_ratio")
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=red_major):
            self.assertTrue(self.task._champion_bar_red_dominant(box))  # 红橙段占优。
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=blue_major):
            self.assertFalse(self.task._champion_bar_red_dominant(box))  # 蓝段占优。
        with patch.object(ArkTask, "frame", new_callable=PropertyMock, return_value=None):
            self.assertFalse(self.task._champion_bar_red_dominant(box))  # 无帧保守按蓝段占优。

    def test_champion_arena_screens_registered(self):
        self.assertIn("carena_home", self.task.screens)  # 冠军竞技场主界面已注册。
        self.assertEqual("box_sub_pages_title", self.task.screens["carena_home"]["ocr_box"])  # 标题区 OCR。
        self.assertTrue(any(p.search("冠军竞技场") for p in self.task.screens["carena_home"]["keywords"]))  # 关键词匹配主界面标题。
        self.assertIn("carena_promotion", self.task.screens)  # 晋级赛界面已注册。
        self.assertEqual("box_sub_pages_title", self.task.screens["carena_promotion"]["ocr_box"])
        self.assertTrue(any(p.search("晋级赛") for p in self.task.screens["carena_promotion"]["keywords"]))  # 关键词匹配晋级赛标题。
        self.assertIn("carena_champion", self.task.screens)  # 冠军争霸赛界面已注册。
        self.assertEqual("box_sub_pages_title", self.task.screens["carena_champion"]["ocr_box"])
        self.assertTrue(any(p.search("冠军争霸赛") for p in self.task.screens["carena_champion"]["keywords"]))  # 关键词匹配冠军争霸赛标题。


if __name__ == '__main__':
    unittest.main()
