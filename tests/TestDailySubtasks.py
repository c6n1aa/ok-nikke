import datetime
import os
import tempfile
import unittest
from unittest.mock import PropertyMock, call, patch

import numpy as np
from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src.game_time import GAME_TZ
from src.tasks.HarvestTask import HarvestTask
from src.tasks.OutpostDefenseTask import OutpostDefenseTask
from tests.support.asserts import assert_called_once_semantic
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


def _fake_box(name, x=1, y=1, w=10, h=10):
    return Box(x, y, w, h, name=name)


class TestHarvestTask(_DebugOffTestCase):
    task_class = HarvestTask
    task: HarvestTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'HarvestTask')
        self.task.clear_done_all()
        self.task.config["PASS"] = True

    def test_config_defaults(self):
        self.assertEqual("收获", self.task.name)
        self.assertEqual("收取友情点、邮箱与PASS奖励。", self.task.description)
        self.assertTrue(self.task.default_config["收获友情点"])
        self.assertTrue(self.task.default_config["收取邮箱"])
        self.assertTrue(self.task.default_config["PASS"])
        self.assertIn("PASS", self.task.config_description)
        self.assertEqual({"harvest": "day", "pass": "day"}, self.task.done_keys)

    def test_run_runs_harvest_then_pass(self):
        calls = []
        with patch.object(self.task, "run_harvest", side_effect=lambda: calls.append("harvest")), \
                patch.object(self.task, "run_pass", side_effect=lambda: calls.append("pass")):
            self.task.run()
        self.assertEqual(["harvest", "pass"], calls)

    def test_skip_when_already_done(self):
        self.task.mark_done("harvest", "day")
        with patch.object(self.task, "_collect_friend", side_effect=AssertionError("不应执行友情点流程")):
            with patch.object(self.task, "_collect_mailbox", side_effect=AssertionError("不应执行邮箱流程")):
                self.task.run_harvest()
        self.assertTrue(self.task.is_done("harvest", "day"))

    def test_runs_sub_flows_when_not_done(self):
        with patch.object(self.task, "ensure_screen"), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "_collect_friend") as friend_mock, \
                patch.object(self.task, "_collect_mailbox") as mailbox_mock:
            self.task.run_harvest()
        friend_mock.assert_called_once()
        mailbox_mock.assert_called_once()
        self.assertTrue(self.task.is_done("harvest", "day"))

    def test_abort_when_lobby_not_found(self):
        self.task.config["收获友情点"] = True
        self.task.config["收取邮箱"] = True
        with patch.object(self.task, "ensure_screen", side_effect=WaitFailedException("lobby not found")), \
                patch.object(self.task, "_collect_friend", side_effect=AssertionError("不应执行友情点流程")), \
                patch.object(self.task, "_collect_mailbox", side_effect=AssertionError("不应执行邮箱流程")):
            with self.assertRaises(WaitFailedException):
                self.task.run_harvest()
        self.assertFalse(self.task.is_done("harvest", "day"))

    def test_friend_flow_failure_recovered_and_skipped(self):
        with patch.object(self.task, "ensure_screen"), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "_recover_to_lobby", return_value=True), \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "sleep"), \
                patch.object(self.task, "_collect_friend",
                             side_effect=WaitFailedException("弹窗未完全关闭")) as friend_mock, \
                patch.object(self.task, "_collect_mailbox") as mailbox_mock:
            self.task.run_harvest()
        self.assertGreaterEqual(friend_mock.call_count, 1)
        mailbox_mock.assert_called_once()
        self.assertFalse(self.task.is_done("harvest", "day"))

    def test_debug_mode_skips_done_state(self):
        with patch.object(self.task, '_in_debug', return_value=True):
            self.task.mark_done("harvest", "day")
            self.assertFalse(self.task.is_done("harvest", "day"))
            self.task.mark_done("pass", "day")
            self.assertFalse(self.task.is_done("pass", "day"))

    def _collect_mailbox_flow(self, panel_still_open):
        claim_box = _fake_box("box_mailbox_claim_feature", 100, 200, 50, 40)
        panel_box = _fake_box("mailbox_close", 300, 40, 25, 24) if panel_still_open else None
        with patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "get_box_by_name", return_value=claim_box), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "wait_until", return_value=True), \
                patch.object(self.task, "find_one", return_value=panel_box):
            self.task._collect_mailbox()
        assert_called_once_semantic(dismiss_mock)
        features = [call.args[0] for call in click_feature_mock.call_args_list]
        claim_clicks = [call for call in click_mock.call_args_list if call.args[0] is claim_box]
        return features, len(claim_clicks)

    def test_collect_mailbox_closes_panel_when_still_open(self):
        features, claim_clicks = self._collect_mailbox_flow(panel_still_open=True)
        self.assertEqual(["mailbox", "mailbox_close"], features)
        self.assertEqual(1, claim_clicks)

    def test_collect_mailbox_succeeds_when_panel_already_closed(self):
        features, claim_clicks = self._collect_mailbox_flow(panel_still_open=False)
        self.assertEqual(["mailbox"], features)
        self.assertEqual(1, claim_clicks)

    def test_collect_friend_searches_entry_in_right_panel(self):
        panel = _fake_box("box_lobby_right_side_panel", 2240, 150, 320, 680)
        gift_box = _fake_box("box_friend_gift_feature", 100, 200, 50, 40)
        with patch.object(self.task, "_lobby_right_panel", return_value=panel), \
                patch.object(self.task, "get_box_by_name", return_value=gift_box), \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "wait_until", return_value=False):
            self.task._collect_friend()
        entry_call = click_feature_mock.call_args_list[0]
        self.assertEqual("friend", entry_call.args[0])
        self.assertEqual(panel, entry_call.kwargs["box"])
        self.assertEqual(["friend", "friend_close"], [c.args[0] for c in click_feature_mock.call_args_list])

    def test_run_pass_skips_when_already_done(self):
        self.task.mark_done("pass", "day")
        with patch.object(self.task, "ensure_screen", side_effect=AssertionError("已完成不应就位大厅")), \
                patch.object(self.task, "_combined_step", side_effect=AssertionError("已完成不应执行领取流程")):
            self.task.run_pass()
        self.assertTrue(self.task.is_done("pass", "day"))

    def test_run_pass_aborts_when_lobby_not_found(self):
        with self.task._collect_issues() as issues, patch.object(self.task, "ensure_screen", return_value=False), \
                patch.object(self.task, "_combined_step", side_effect=AssertionError("不应执行领取流程")):
            self.task.run_pass()
        self.assertEqual({"PASS": "执行失败"}, issues)
        self.assertFalse(self.task.is_done("pass", "day"))

    def test_run_pass_runs_combined_step_and_marks_done(self):
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "try_step") as try_mock:
            self.task.run_pass()
        try_mock.assert_called_once_with(self.task._combined_step, name="PASS", raise_on_fail=False)
        self.assertTrue(self.task.is_done("pass", "day"))

    def test_disabled_groups_remain_available_after_enabling_on_same_day(self):
        for key in ("收获友情点", "收取邮箱", "PASS"):
            self.task.config[key] = False
        with patch.object(self.task, "ensure_screen", return_value=True) as lobby, \
                patch.object(self.task, "_collect_friend") as friend, \
                patch.object(self.task, "_collect_mailbox") as mailbox, \
                patch.object(self.task, "_combined_step") as claim:
            self.task.run()
            lobby.assert_not_called()
            self.assertFalse(self.task.is_completed())
            self.assertFalse(self.task.is_done("harvest"))
            self.assertFalse(self.task.is_done("pass"))
            self.task.config["PASS"] = True
            self.task.run()
            claim.assert_called_once_with()
            self.assertTrue(self.task.is_completed())
            self.assertFalse(self.task.is_done("harvest"))
            self.task.config["收取邮箱"] = True
            self.assertFalse(self.task.is_completed())
            self.task.run()
            self.task.run()
            self.assertTrue(self.task.is_completed())
            self.task.config["PASS"] = False
            self.task.config["收取邮箱"] = False
            self.assertFalse(self.task.is_completed())
            self.task.config["收取邮箱"] = True
            self.assertTrue(self.task.is_completed())
            self.task.run()
            friend.assert_not_called()
            mailbox.assert_called_once_with()
            claim.assert_called_once_with()

    def test_combined_step_skips_claim_when_modal_not_opened(self):
        with patch.object(self.task, "_pass_multi", return_value=True), \
                patch.object(self.task, "_open_pass_modal", return_value=(False, 0)), \
                patch.object(self.task, "_claim_pass_modal", side_effect=AssertionError("未打开模态窗不应领取")):
            self.task._combined_step()

    def test_combined_step_opens_then_claims(self):
        with patch.object(self.task, "_pass_multi", return_value=False), \
                patch.object(self.task, "_open_pass_modal", return_value=(True, 0)) as open_mock, \
                patch.object(self.task, "_claim_pass_modal") as claim_mock:
            self.task._combined_step()
        claim_mock.assert_called_once()
        open_mock.assert_called_once_with(0, False)

    def test_combined_step_claims_every_pass_with_red_dot(self):
        results = [(True, 0), (True, 1), (False, 2)]
        with patch.object(self.task, "_pass_multi", return_value=True), \
                patch.object(self.task, "_open_pass_modal", side_effect=results) as open_mock, \
                patch.object(self.task, "_claim_pass_modal") as claim_mock, \
                patch.object(self.task, "_swipe_pass_page") as swipe_mock:
            self.task._combined_step()
        self.assertEqual(2, claim_mock.call_count)
        self.assertEqual(2, swipe_mock.call_count)
        self.assertEqual([(0, True), (1, True), (2, True)],
                         [c.args for c in open_mock.call_args_list])

    def test_combined_step_single_pass_claims_once_without_swiping(self):
        with patch.object(self.task, "_pass_multi", return_value=False), \
                patch.object(self.task, "_open_pass_modal", return_value=(True, 0)), \
                patch.object(self.task, "_claim_pass_modal") as claim_mock, \
                patch.object(self.task, "_swipe_pass_page", side_effect=AssertionError("单个PASS不应翻页")):
            self.task._combined_step()
        claim_mock.assert_called_once()

    def test_combined_step_stops_when_swipe_limit_reached(self):
        limit = self.task._PASS_SWIPE_LIMIT
        with patch.object(self.task, "_pass_multi", return_value=True), \
                patch.object(self.task, "_open_pass_modal", return_value=(True, limit)) as open_mock, \
                patch.object(self.task, "_claim_pass_modal") as claim_mock, \
                patch.object(self.task, "_swipe_pass_page", side_effect=AssertionError("次数用尽不应再翻页")):
            self.task._combined_step()
        claim_mock.assert_called_once()
        open_mock.assert_called_once()

    def test_combined_step_raises_when_modal_not_closed(self):
        with patch.object(self.task, "_pass_multi", return_value=True), \
                patch.object(self.task, "_open_pass_modal", return_value=(True, 0)), \
                patch.object(self.task, "_claim_pass_modal", return_value=False), \
                patch.object(self.task, "_swipe_pass_page", side_effect=AssertionError("模态窗未关闭不应翻页")):
            with self.assertRaises(WaitFailedException):
                self.task._combined_step()

    def test_pass_multi_detects_switch_or_selector(self):
        panel = _fake_box("box_lobby_right_side_panel", 2240, 150, 320, 680)
        with patch.object(self.task, "_lobby_right_panel", return_value=panel), \
                patch.object(self.task, "find_one",
                             side_effect=lambda name, **kw: _fake_box(name) if name == "pass_selector" else None) as find_mock:
            self.assertTrue(self.task._pass_multi())
        self.assertEqual(panel, find_mock.call_args.kwargs["box"])
        with patch.object(self.task, "_lobby_right_panel", return_value=panel), \
                patch.object(self.task, "find_one", return_value=None):
            self.assertFalse(self.task._pass_multi())

    def test_open_pass_modal_single_pass_with_red_dot(self):
        with patch.object(self.task, "find_red_dot", return_value=_fake_box("dot")) as dot_mock, \
                patch.object(self.task, "get_box_by_name",
                             side_effect=lambda name: _fake_box(name, 200, 300, 50, 60)), \
                patch.object(self.task, "click") as click_mock, \
                patch.object(self.task, "wait_ocr", return_value=[_fake_box("奖励")]) as ocr_wait_mock:
            opened, swipes = self.task._open_pass_modal(0, False)
        self.assertTrue(opened)
        self.assertEqual(0, swipes)
        dot_mock.assert_called_once_with("box_pass_badge", template_path=self.task._RED_DOT_TEMPLATE,
                                          use_color_fallback=False)
        assert_called_once_semantic(click_mock, 225, 54)
        kwargs = ocr_wait_mock.call_args.kwargs
        self.assertEqual(list(self.task._PASS_TAB_PATTERNS), kwargs["match"])
        self.assertFalse(kwargs["raise_if_not_found"])
        self.assertEqual("pass_tab_area", kwargs["box"].name)

    def test_pass_click_point_scales_offset_by_resolution(self):
        area = _fake_box("box_pass_area", 200, 300, 50, 60)
        dot = _fake_box("dot")
        with patch.object(HarvestTask, "width", new_callable=PropertyMock, return_value=1920), \
                patch.object(HarvestTask, "height", new_callable=PropertyMock, return_value=1080), \
                patch.object(self.task, "get_box_by_name", return_value=area):
            self.assertEqual((225, 42), self.task._pass_click_point(dot))

    def test_open_pass_modal_raises_when_tab_text_missing(self):
        with patch.object(self.task, "find_red_dot", return_value=_fake_box("dot")), \
                patch.object(self.task, "get_box_by_name",
                             side_effect=lambda name: _fake_box(name, 200, 300, 50, 60)), \
                patch.object(self.task, "click"), \
                patch.object(self.task, "wait_ocr", return_value=None):
            with self.assertRaises(WaitFailedException):
                self.task._open_pass_modal(0, False)

    def test_pass_panel_opened_uses_tab_text(self):
        with patch.object(self.task, "ocr", return_value=[_fake_box("任务")]) as ocr_mock:
            self.assertTrue(self.task._pass_panel_opened())
        self.assertEqual(list(self.task._PASS_TAB_PATTERNS), ocr_mock.call_args.kwargs["match"])
        self.assertEqual("pass_tab_area", ocr_mock.call_args.kwargs["box"].name)
        with patch.object(self.task, "ocr", return_value=[]):
            self.assertFalse(self.task._pass_panel_opened())

    def test_open_pass_modal_single_pass_without_red_dot_skips(self):
        with patch.object(self.task, "find_red_dot", return_value=None), \
                patch.object(self.task, "click", side_effect=AssertionError("无红点不应点击横幅")), \
                patch.object(self.task, "_swipe_pass_page", side_effect=AssertionError("单个PASS不应翻页")):
            opened, swipes = self.task._open_pass_modal(0, False)
        self.assertFalse(opened)
        self.assertEqual(0, swipes)

    def test_open_pass_modal_multi_flips_until_red_dot(self):
        self.enterContext(patch.object(self.task, "_pass_banner", return_value=None))
        icon = _fake_box("pass_switch", 30, 100, 30, 24)
        with patch.object(self.task, "find_red_dot",
                          side_effect=[None, None, _fake_box("dot")]) as dot_mock, \
                patch.object(self.task, "get_box_by_name",
                             side_effect=lambda name: _fake_box(name, 100, 100, 20, 20)), \
                patch.object(self.task, "_find_pass_icon", return_value=icon), \
                patch.object(self.task, "mouse_down"), \
                patch.object(self.task, "sleep"), \
                patch.object(self.task, "move") as move_mock, \
                patch.object(self.task, "mouse_up"), \
                patch.object(self.task, "click") as click_mock, \
                patch.object(self.task, "wait_ocr", return_value=[_fake_box("奖励")]):
            opened, swipes = self.task._open_pass_modal(0, True)
        self.assertTrue(opened)
        self.assertEqual(2, swipes)
        self.assertEqual(2 * self.task._PASS_FLICK_STEPS, move_mock.call_count)
        self.assertEqual(3, dot_mock.call_count)
        assert_called_once_semantic(click_mock, 110, 54)

    def test_pass_rotation_or_stuck(self):
        a = np.full((8, 8, 3), 20, np.uint8)
        b = np.full_like(a, 150)
        for frames, pending in [([a, b, a], False), ([a, a, a], True)]:
            self.task._pass_pending = False
            with patch.object(self.task, "_pass_banner", side_effect=frames), \
                    patch.object(self.task, "find_red_dot", return_value=None), \
                    patch.object(self.task, "_swipe_pass_page") as swipe:
                self.assertEqual((False, 2), self.task._open_pass_modal(0, True))
            self.assertEqual(2, swipe.call_count)
            self.assertEqual(pending, self.task._pass_pending)

    def test_open_pass_modal_multi_caps_at_limit(self):
        self.enterContext(patch.object(self.task, "_pass_banner", return_value=None))
        icon = _fake_box("pass_switch", 30, 100, 30, 24)
        with patch.object(self.task, "find_red_dot", return_value=None), \
                patch.object(self.task, "get_box_by_name",
                             side_effect=lambda name: _fake_box(name, 100, 100, 20, 20)), \
                patch.object(self.task, "_find_pass_icon", return_value=icon), \
                patch.object(self.task, "mouse_down"), \
                patch.object(self.task, "sleep"), \
                patch.object(self.task, "move") as move_mock, \
                patch.object(self.task, "mouse_up"), \
                patch.object(self.task, "click", side_effect=AssertionError("超过上限不应打开模态窗")):
            opened, swipes = self.task._open_pass_modal(0, True)
        self.assertFalse(opened)
        self.assertEqual(self.task._PASS_SWIPE_LIMIT, swipes)
        self.assertEqual(self.task._PASS_SWIPE_LIMIT * self.task._PASS_FLICK_STEPS, move_mock.call_count)

    def test_swipe_pass_page_slides_left_from_icon_center(self):
        area = _fake_box("box_pass_area", 20, 60, 40, 20)
        icon = _fake_box("pass_switch", 30, 100, 30, 24)
        with patch.object(self.task, "get_box_by_name", return_value=area), \
                patch.object(self.task, "_find_pass_icon", return_value=icon), \
                patch.object(HarvestTask, "width", new_callable=PropertyMock, return_value=200), \
                patch.object(self.task, "mouse_down") as down_mock, \
                patch.object(self.task, "sleep") as sleep_mock, \
                patch.object(self.task, "move") as move_mock, \
                patch.object(self.task, "mouse_up") as up_mock:
            self.task._swipe_pass_page()
        down_mock.assert_called_once_with(40, 112)
        self.assertEqual(1 + self.task._PASS_FLICK_STEPS, sleep_mock.call_count)
        self.assertEqual(self.task._PASS_FLICK_STEPS, move_mock.call_count)
        self.assertEqual((100, 112), move_mock.call_args_list[-1].args)
        self.assertEqual(40, move_mock.call_args_list[0].args[0])
        up_mock.assert_called_once()

    def test_swipe_pass_page_releases_on_task_stop(self):
        with (
            patch.object(self.task, "get_box_by_name", return_value=_fake_box("box_pass_area", 20, 60, 40, 20)),
            patch.object(self.task, "_find_pass_icon", return_value=_fake_box("pass_switch", 30, 100, 30, 24)),
            patch.object(HarvestTask, "width", new_callable=PropertyMock, return_value=200),
            patch.object(self.task, "mouse_down") as down,
            patch.object(self.task, "move") as move,
            patch.object(self.task, "sleep", side_effect=[TaskDisabledException]) as sleep,
            patch.object(self.task, "mouse_up") as up,
        ):
            with self.assertRaises(TaskDisabledException):
                self.task._swipe_pass_page()
        down.assert_called_once_with(40, 112)
        move.assert_called_once_with(40, 112)
        sleep.assert_called_once_with(self.task._PASS_FLICK_STEP_SLEEP)
        up.assert_called_once_with()

    def test_swipe_pass_page_raises_without_switch_icon(self):
        with patch.object(self.task, "_find_pass_icon", return_value=None), \
                patch.object(self.task, "mouse_down", side_effect=AssertionError("无图标不应开始拖拽")):
            with self.assertRaises(WaitFailedException):
                self.task._swipe_pass_page()

    def test_claim_pass_modal_claims_both_pages_and_closes(self):
        claim_box = _fake_box("box_pass_reward_claim_feature", 100, 200, 50, 40)
        with patch.object(self.task, "get_box_by_name", return_value=claim_box), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_feature", return_value=None), \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "_close_pass_modal") as close_mock:
            claimed = self.task._claim_pass_modal()
        self.assertTrue(claimed)
        tab_calls = [c.args[0] for c in click_mock.call_args_list if isinstance(c.args[0], str)]
        self.assertEqual(["box_pass_mission_page", "box_pass_reward_page"], tab_calls)
        self.assertEqual(2, len([c for c in click_mock.call_args_list if c.args[0] is claim_box]))
        assert_called_once_semantic(dismiss_mock)
        close_mock.assert_called_once()

    def test_claim_pass_modal_handles_rank_up(self):
        claim_box = _fake_box("box_pass_reward_claim_feature", 100, 200, 50, 40)
        with patch.object(self.task, "get_box_by_name", return_value=claim_box), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_feature", return_value=_fake_box("pass_rank_up")), \
                patch.object(self.task, "wait_until"), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "_close_pass_modal"):
            self.task._claim_pass_modal()
        box_calls = [c for c in click_mock.call_args_list if not isinstance(c.args[0], str)]
        self.assertEqual(3, len(box_calls))

    def test_claim_pass_modal_reward_not_available_still_closes(self):
        claim_box = _fake_box("box_pass_reward_claim_feature", 100, 200, 50, 40)
        with patch.object(self.task, "get_box_by_name", return_value=claim_box), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_feature", return_value=None), \
                patch.object(self.task, "dismiss_all_popups", side_effect=AssertionError("未领取奖励不应处理遮罩")), \
                patch.object(self.task, "_close_pass_modal") as close_mock:
            self.task._claim_pass_modal()
        self.assertEqual(["box_pass_mission_page", "box_pass_reward_page"],
                         [c.args[0] for c in click_mock.call_args_list])
        close_mock.assert_called_once()

    def test_claim_pass_modal_reports_close_failure(self):
        claim_box = _fake_box("box_pass_reward_claim_feature", 100, 200, 50, 40)
        with patch.object(self.task, "get_box_by_name", return_value=claim_box), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "wait_feature", return_value=None), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "_close_pass_modal", return_value=False) as close_mock:
            claimed = self.task._claim_pass_modal()
        self.assertFalse(claimed)
        close_mock.assert_called_once()

    def test_close_pass_modal_clicks_blank_and_verifies(self):
        with patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "close_popup_by_blank", return_value=True) as blank_mock:
            closed = self.task._close_pass_modal()
        self.assertTrue(closed)
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)
        blank_mock.assert_called_once()
        verify = blank_mock.call_args.args[0]
        with patch.object(self.task, "_pass_panel_opened", return_value=False) as panel_mock:
            self.assertTrue(verify())
        panel_mock.assert_called_once()
        with patch.object(self.task, "_pass_panel_opened", return_value=True):
            self.assertFalse(verify())

    def test_close_pass_modal_returns_false_when_modal_stays(self):
        with patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "close_popup_by_blank", return_value=False):
            closed = self.task._close_pass_modal()
        self.assertFalse(closed)


class TestOutpostDefenseTask(_DebugOffTestCase):
    task_class = OutpostDefenseTask
    task: OutpostDefenseTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'OutpostDefenseTask')
        self.task.clear_done("outpost_defense")

    def _isolated_budget(self, limit=1):
        folder = self.enterContext(tempfile.TemporaryDirectory(dir=_TEST_CONFIG_DIR))
        self.enterContext(patch.object(self.task.config, "config_file", os.path.join(folder, "test.json")))
        self.task.config["使用珠宝歼灭次数"] = limit
        self.task._wipe_uncertain = False

    def test_pending_gem_survives_interrupted_confirmation_and_clear(self):
        self._isolated_budget()
        with patch.object(self.task, "_remaining", return_value=10), \
                patch.object(self.task, "_wipe_action", return_value=_fake_box("wipe_out_with_gem")), \
                patch.object(self.task, "wait_feature", return_value=_fake_box("confirm")), \
                patch.object(self.task, "click_box", side_effect=[None, WaitFailedException("断线")]) as click:
            with self.assertRaises(WaitFailedException):
                self.task._submit_gem()
            self.task.clear_done_all()
            self.task._wipe_uncertain = False
            with patch.object(self.task, "_in_debug", return_value=True):
                self.assertFalse(self.task._submit_gem())
                self.assertTrue(self.task._wipe_uncertain)
                self.assertEqual("limit", self.task._gem_budget(9))
            self.assertEqual(["wipe_out_with_gem", "confirm"], [c.args[0].name for c in click.call_args_list])

    def test_confirmed_gem_claim_failure_does_not_repeat_payment(self):
        self._isolated_budget()
        with patch.object(self.task, "ensure_screen"), patch.object(self.task, "sleep"), \
                patch.object(self.task, "_recover_to_lobby", return_value=True), \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "_click_outpost_defense"), \
                patch.object(self.task, "_open_wipe_out_dialog", return_value="gem"), \
                patch.object(self.task, "_remaining", side_effect=[10, 9, 10]), \
                patch.object(self.task, "_wipe_action", return_value=_fake_box("wipe_out_with_gem")), \
                patch.object(self.task, "wait_click_feature", side_effect=[WaitFailedException("领奖"), True]), \
                patch.object(self.task, "wait_feature", return_value=_fake_box("confirm")), \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "dismiss_all_popups", return_value=True) as dismiss:
            self.task.run()
        self.assertEqual(1, sum(getattr(c.args[0], "name", "") == "confirm" for c in click.call_args_list))
        dismiss.assert_any_call(time_out=10)
        dismiss.assert_any_call(time_out=5)
        self.assertTrue(self.task.is_done("outpost_defense"))

    def test_budget_uses_game_day_and_includes_manual_spend(self):
        self._isolated_budget(2)
        before = datetime.datetime(2026, 1, 2, 4, 59, tzinfo=GAME_TZ)
        with patch.object(self.task, "_now_game", return_value=before):
            self.assertEqual("limit", self.task._gem_budget(8))
            self.assertEqual("limit", self.task._gem_budget(10))
        with patch.object(self.task, "_now_game", return_value=before + datetime.timedelta(minutes=1)):
            self.assertEqual("allowed", self.task._gem_budget(10, reserve=True))
            self.assertEqual("pending", self.task._gem_budget(10))
            self.assertEqual("allowed", self.task._gem_budget(9))

    def test_gem_count_with_internal_spaces_and_split_boxes(self):
        parse = self.task._parse_wipe_count
        self.assertEqual("10", parse([_fake_box("10 10 10")], 56))
        self.assertEqual("10", parse([_fake_box("10"), _fake_box("10　10")], 56))
        self.assertEqual("9", parse([_fake_box("9 9 9")], 30))
        for text, width in [("10 10 1", 56), ("10 10 10", 30), ("9 9 8", 30), ("1O 10 10", 56), ("999", 56)]:
            self.assertIsNone(parse([_fake_box(text)], width))
        self.assertIsNone(parse([Box(0, 0, 1, 1, name="10 10 10", confidence=0.89)], 56))

    def _joined_wipe_count(self):
        frame = np.full((28, 34, 3), 64, dtype=np.uint8)
        frame[6, 11:19] = 230
        frame[6:21, 13:15] = 230
        frame[6:21, 17:19] = 230
        self.enterContext(patch.object(OutpostDefenseTask, "frame", new_callable=PropertyMock, return_value=frame))
        box = _fake_box("wipe_out_count", 0, 0, 34, 28)
        self.enterContext(patch.object(self.task, "get_box_by_name", return_value=box))
        return frame

    def test_joined_eleven_at_1080p(self):
        self._joined_wipe_count()
        with patch.object(self.task, "ocr", return_value=[]) as ocr:
            self.assertEqual("11", self.task._wipe_count())
        ocr.assert_not_called()

    def test_wipe_count_follows_shifted_badge_and_rejects_ambiguous_badges(self):
        badge = self._joined_wipe_count().copy()
        frame = np.full((28, 68, 3), 245, dtype=np.uint8)
        frame[:, 27:61] = badge
        with patch.object(OutpostDefenseTask, "frame", new_callable=PropertyMock, return_value=frame), \
                patch.object(self.task, "get_box_by_name", return_value=_fake_box("wipe_out_count", 17, 0, 34, 28)), \
                patch.object(self.task, "ocr", return_value=[]):
            self.assertEqual("11", self.task._wipe_count())
            frame[:, :30] = 64
            frame[:, 30:32] = 245
            self.assertIsNone(self.task._wipe_count())

    def test_wipe_entry_ignores_darkened_background(self):
        icon = np.full((31, 28, 3), 245, dtype=np.uint8)
        icon[5:18, 8:20] = (245, 150, 20)
        np.testing.assert_array_equal(self.task._visible_wipe_entry(icon), icon)
        self.assertFalse(self.task._visible_wipe_entry(icon // 3).any())

    def test_joined_eleven_with_bright_border_at_900p(self):
        frame = np.full((24, 29, 3), 64, dtype=np.uint8)
        frame[:, -3:] = 235
        frame[5:7, 9:16] = 230
        frame[5:18, 11:13] = 230
        frame[5:18, 14:16] = 230
        box = _fake_box("wipe_out_count", 0, 0, 29, 24)
        with patch.object(OutpostDefenseTask, "frame", new_callable=PropertyMock, return_value=frame), \
                patch.object(self.task, "get_box_by_name", return_value=box), \
                patch.object(self.task, "ocr", return_value=[]):
            self.assertEqual("11", self.task._wipe_count())

    def test_joined_count_rejects_ambiguous_strokes(self):
        frame = self._joined_wipe_count()
        original = frame.copy()
        with patch.object(self.task, "ocr", return_value=[]):
            for name, region, value in [
                ("solid", np.s_[6:21, 15:17], 230),
                ("loop", np.s_[19:21, 15:17], 230),
                ("short", np.s_[13:21, 17:19], 64),
                ("uneven", np.s_[6:21, 16:17], 230),
            ]:
                with self.subTest(name=name):
                    frame[:] = original
                    frame[region] = value
                    self.assertIsNone(self.task._wipe_count())

    def test_joined_ten_still_uses_ocr(self):
        frame = self._joined_wipe_count()
        frame[6:21, 20:22] = 230
        frame[6:8, 17:22] = frame[19:21, 17:22] = 230
        with patch.object(self.task, "ocr", return_value=[_fake_box("10 10 10")]):
            self.assertEqual("10", self.task._wipe_count())

    def test_eleven_cannot_override_visible_price_when_gem_template_is_missing(self):
        button = np.full((32, 160, 3), (230, 145, 10), dtype=np.uint8)
        with patch.object(OutpostDefenseTask, "frame", new_callable=PropertyMock, return_value=button), \
                patch.object(self.task, "get_box_by_name", return_value=_fake_box("wipe_out", 0, 0, 160, 32)), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "find_scaled_template", return_value=None), \
                patch.object(self.task, "_wipe_count", return_value="11"), \
                patch.object(self.task, "_ocr_region_upscaled", return_value=[_fake_box("进行歼灭")]):
            self.assertEqual("free", self.task._wipe_kind())
            button[10:22, 24:36] = 255
            self.assertIsNone(self.task._wipe_kind())

    def test_free_only_never_submits_paid_wipe(self):
        entry = _fake_box("outpost_defense_wipe_out")
        for states, expected in [
            (["free", "gem"], ["wipe_out", "box_wipe_out_close"]),
            (["gem"], ["box_wipe_out_close"]),
            ([None, None], []),
        ]:
            with self.subTest(states=states), \
                    patch.object(self.task, "_wait_outcome", side_effect=states), \
                    patch.object(self.task, "wait_feature", return_value=entry) as wait, \
                    patch.object(self.task, "dismiss_all_popups", return_value=True), \
                    patch.object(self.task, "click_box") as click, \
                    patch.object(self.task, "_submit_gem") as submit:
                if expected:
                    self.task._wipe_out_free()
                else:
                    with self.assertRaises(WaitFailedException):
                        self.task._wipe_out_free()
                probe = call("outpost_defense_wipe_out", horizontal_variance=0.015,
                             frame_processor=self.task._visible_wipe_entry, time_out=10, raise_if_not_found=True)
                self.assertEqual([probe] * (2 if expected else 1), wait.call_args_list)
                calls = [call(name, raise_if_not_found=True, after_sleep=1) for name in [entry, *expected]]
                self.assertEqual(calls, click.call_args_list)
                submit.assert_not_called()

    def test_unverified_gem_debit_blocks_another_submission(self):
        self._isolated_budget(2)
        gem = _fake_box("wipe_out_with_gem", 954, 827, 30, 39)
        confirm = _fake_box("confirm")
        with patch.object(self.task, "_remaining", side_effect=[10, None, 10]), \
                patch.object(self.task, "_wipe_action", return_value=gem), \
                patch.object(self.task, "wait_feature", return_value=confirm), \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "dismiss_all_popups", return_value=True) as dismiss, \
                patch.object(self.task, "save_failure_screenshot") as shot:
            self.assertFalse(self.task._submit_gem())
            self.assertTrue(self.task._wipe_uncertain)
            self.task._wipe_uncertain = False
            self.assertFalse(self.task._submit_gem())
            self.assertTrue(self.task._wipe_uncertain)
        self.assertEqual([call(gem, after_sleep=1), call(confirm, after_sleep=1)], click.call_args_list)
        dismiss.assert_called_once_with(time_out=10)
        shot.assert_called_once_with("珠宝歼灭提交后次数")

    def test_unknown_gem_count_never_submits(self):
        self._isolated_budget()
        with patch.object(self.task, "_remaining", return_value=None), \
                patch.object(self.task, "save_failure_screenshot") as shot, \
                patch.object(self.task, "click_box") as click:
            self.assertFalse(self.task._submit_gem())
        click.assert_not_called()
        shot.assert_called_once_with("珠宝歼灭提交前次数")
        self.assertTrue(self.task._wipe_uncertain)

    def test_changed_button_cannot_reserve_or_submit_gems(self):
        self._isolated_budget()
        for action in (None, _fake_box("wipe_out")):
            with self.subTest(action=action), patch.object(self.task, "_remaining", return_value=10), \
                    patch.object(self.task, "_wipe_action", return_value=action), \
                    patch.object(self.task, "_gem_budget") as budget, patch.object(self.task, "click_box") as click:
                with self.assertRaises(WaitFailedException):
                    self.task._submit_gem()
                budget.assert_not_called()
                click.assert_not_called()

    def test_config_default(self):
        self.assertEqual(0, self.task.default_config["使用珠宝歼灭次数"])

    def test_validate_config_range(self):
        self.assertIsNone(self.task.validate_config("使用珠宝歼灭次数", 0))
        self.assertIsNone(self.task.validate_config("使用珠宝歼灭次数", 10))
        self.assertIsNotNone(self.task.validate_config("使用珠宝歼灭次数", -1))
        self.assertIsNotNone(self.task.validate_config("使用珠宝歼灭次数", 11))

    def test_skip_when_already_done(self):
        self.task.mark_done("outpost_defense", "day")
        with patch.object(self.task, "_wipe_out_free", side_effect=AssertionError("不应执行免费歼灭")):
            with patch.object(self.task, "_wipe_out_with_gem", side_effect=AssertionError("不应执行珠宝歼灭")):
                self.task.run()
        self.assertTrue(self.task.is_done("outpost_defense", "day"))

    def test_free_wipe_out_when_zero_times(self):
        self.task.config["使用珠宝歼灭次数"] = 0
        with patch.object(self.task, "ensure_screen"), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "_click_outpost_defense"), \
                patch.object(self.task, "_wipe_out_free") as free_mock, \
                patch.object(self.task, "_wipe_out_with_gem") as gem_mock, \
                patch.object(self.task, "wait_click_feature"):
            self.task.run()
        free_mock.assert_called_once()
        gem_mock.assert_not_called()
        self.assertTrue(self.task.is_done("outpost_defense", "day"))

    def test_gem_wipe_out_loop_when_times_set(self):
        self.task.config["使用珠宝歼灭次数"] = 3
        with patch.object(self.task, "ensure_screen"), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "_click_outpost_defense"), \
                patch.object(self.task, "_wipe_out_free") as free_mock, \
                patch.object(self.task, "_wipe_out_with_gem") as gem_mock, \
                patch.object(self.task, "wait_click_feature"):
            self.task.run()
        free_mock.assert_not_called()
        self.assertEqual(3, gem_mock.call_count)
        self.assertTrue(self.task.is_done("outpost_defense", "day"))

    def test_abort_when_lobby_not_found(self):
        with patch.object(self.task, "ensure_screen", side_effect=WaitFailedException("lobby not found")), \
                patch.object(self.task, "_wipe_out_free", side_effect=AssertionError("不应执行免费歼灭")), \
                patch.object(self.task, "_wipe_out_with_gem", side_effect=AssertionError("不应执行珠宝歼灭")):
            with self.assertRaises(WaitFailedException):
                self.task.run()
        self.assertFalse(self.task.is_done("outpost_defense", "day"))

    def test_debug_mode_skips_done_state(self):
        with patch.object(self.task, '_in_debug', return_value=True):
            self.task.mark_done("outpost_defense", "day")
            self.assertFalse(self.task.is_done("outpost_defense", "day"))

    def test_click_entry_clicks_annotated_region_center(self):
        fake_box = Box(623, 1122, 90, 26, confidence=1, name='outpost_defense')
        with patch.object(self.task, 'get_box_by_name', return_value=fake_box) as get_mock, \
                patch.object(self.task, 'click_box') as click_mock:
            result = self.task._click_outpost_defense(time_out=3)
        self.assertTrue(result)
        get_mock.assert_called_once_with('outpost_defense')
        self.assertEqual(1, click_mock.call_count)
        clicked = click_mock.call_args_list[0][0][0]
        self.assertEqual('outpost_defense', clicked.name)
        cx = clicked.x + clicked.width / 2
        cy = clicked.y + clicked.height / 2
        self.assertAlmostEqual(cx, 668, delta=15)
        self.assertAlmostEqual(cy, 1135, delta=15)

    def test_click_entry_raises_when_region_missing(self):
        with patch('src.tasks.OutpostDefenseTask.time') as clock, \
                patch.object(self.task, 'get_box_by_name', return_value=None) as lookup, \
                patch.object(self.task, 'sleep') as sleep:
            clock.time.side_effect = [0, 0, 1]
            with self.assertRaises(WaitFailedException):
                self.task._click_outpost_defense(time_out=1)
        lookup.assert_called_once_with('outpost_defense')
        sleep.assert_called_once_with(1)


if __name__ == '__main__':
    unittest.main()
