import os
import unittest
from unittest.mock import MagicMock, call, patch

from ok.feature.Box import Box
from ok.task.exceptions import (
    TaskDisabledException,
    WaitFailedException,
)
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.base._navigation import NavigationMixin
from src.tasks.CashShopTask import CashShopTask
from src.tasks.DailyTask import DailyTask
from src.tasks.HarvestTask import HarvestTask
from tests.support.asserts import assert_called_once_semantic
from tests.support.offline import config

_TEST_CONFIG_DIR = os.path.join('dev_tools', 'test_configs')


def _stub_wait_until(rounds=2):
    def stub(condition, **kwargs):
        pre_action = kwargs.get("pre_action")
        for _ in range(rounds):
            if pre_action is not None:
                pre_action()
            if condition():
                return True
        return False

    return stub


def _isolate_task_config(task, name):
    os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
    task.config.config_file = os.path.join(_TEST_CONFIG_DIR, f'{name}.json')
    task.config.reset_to_default()
    task.config['_execution_states'] = {}


_SUB_FLOW_KEYS = ("收获", "歼灭", "前哨基地", "商店", "付费商店", "招募", "方舟", "Raid", "活动")


class TestDailyTask(TaskTestCase):
    task_class = DailyTask
    task: DailyTask

    config = config

    def setUp(self):
        self.set_image("tests/images/main.png")
        _isolate_task_config(self.task, 'DailyTask')
        for key in _SUB_FLOW_KEYS:
            self.task.config[key] = False

    def test_end_flow_runs_after_all_subtasks(self):
        calls = []
        ark = MagicMock()
        ark.failed_towers_message.return_value = None
        harvest = MagicMock()
        harvest.run_harvest.side_effect = lambda: calls.append("harvest")
        harvest.run_pass.side_effect = lambda: calls.append("pass")
        for key in _SUB_FLOW_KEYS:
            self.task.config[key] = True
        with patch.object(self.task, "ensure_screen"), \
                patch.object(self.task, "run_task_by_class", side_effect=lambda cls: calls.append(cls.__name__)), \
                patch.object(self.task, "get_task_by_class",
                             side_effect=lambda cls: harvest if cls is HarvestTask else ark), \
                patch.object(self.task, "_daily_end_flow", side_effect=lambda: calls.append("end_flow")) as end_mock:
            self.task.run()
        end_mock.assert_called_once()
        self.assertEqual([
            "harvest", "OutpostDefenseTask", "CashShopTask", "ShopTask", "RecruitTask",
            "OutpostTask", "ArkTask", "RaidTask", "EventTask", "end_flow", "pass",
        ], calls)

    def test_stop_in_daily_does_not_run_remaining_tasks_or_claim_pass(self):
        for key in _SUB_FLOW_KEYS:
            self.task.config[key] = True
        harvest = MagicMock()
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "get_task_by_class", return_value=harvest), \
                patch.object(self.task, "run_task_by_class", side_effect=[None, TaskDisabledException()]) as run, \
                patch.object(self.task, "_daily_end_flow") as end:
            with self.assertRaises(TaskDisabledException):
                self.task.run()
        self.assertEqual(["OutpostDefenseTask", "CashShopTask"], [c.args[0].__name__ for c in run.call_args_list])
        harvest.run_harvest.assert_called_once_with()
        harvest.run_pass.assert_not_called()
        end.assert_not_called()

    def test_run_executes_end_flow_when_all_subtasks_disabled(self):
        fake_box = Box(0, 0, 10, 10, name="box_mission_claim")
        with patch.object(self.task, "ensure_screen"), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "wait_until", side_effect=_stub_wait_until(rounds=1)), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "find_red_dot", return_value=None):
            self.task.run()
        self.assertEqual(2, click_mock.call_count)

    def test_end_flow_navigation_edges(self):
        fake_box = Box(0, 0, 10, 10, name="box_mission_claim")
        with patch.object(self.task, "ensure_screen") as ensure_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_feature") as wait_mock, \
                patch.object(self.task, "wait_until", side_effect=_stub_wait_until(rounds=1)), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "is_feature_enabled", return_value=False) as enabled_mock, \
                patch.object(self.task, "find_red_dot", return_value=None) as dot_mock:
            self.task._daily_end_flow()
        ensure_mock.assert_called_once_with("lobby")
        self.assertEqual(["mission", "mission_page_close"],
                         [c.args[0] for c in click_mock.call_args_list])
        self.assertEqual([True, True],
                         [c.kwargs["raise_if_not_found"] for c in click_mock.call_args_list])
        self.assertEqual(["mission_page", "mission_page"],
                         [c.args[0] for c in wait_mock.call_args_list])
        self.assertEqual([False, False],
                         [c.kwargs["raise_if_not_found"] for c in wait_mock.call_args_list])
        self.assertEqual(1, enabled_mock.call_count)
        self.assertEqual(
            [call("box_mission_weekly_badge", template_path='assets/template/common/badge.png'),
             call("box_mission_msq_badge", template_path='assets/template/common/badge.png'),
             call("box_mission_achievement_badge", template_path='assets/template/common/badge.png')],
            dot_mock.call_args_list)

    def test_claim_current_tab_clicks_until_not_ready(self):
        fake_box = Box(0, 0, 10, 10, name="box_mission_claim")
        with patch.object(self.task, "is_feature_enabled", side_effect=[True, True, False, False]), \
                patch.object(self.task, "wait_until", side_effect=_stub_wait_until()), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.task._claim_current_tab(fake_box)
        self.assertEqual(2, click_mock.call_count)
        self.assertEqual(4, dismiss_mock.call_count)

    def test_claim_current_tab_keeps_claiming_when_overlay_dims_button(self):
        fake_box = Box(0, 0, 10, 10, name="box_mission_claim")
        with patch.object(self.task, "is_feature_enabled", side_effect=[False, True, False, False]), \
                patch.object(self.task, "wait_until", side_effect=_stub_wait_until()), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.task._claim_current_tab(fake_box)
        self.assertEqual(1, click_mock.call_count)
        self.assertEqual(4, dismiss_mock.call_count)

    def test_claim_current_tab_caps_at_max_clicks(self):
        fake_box = Box(0, 0, 10, 10, name="box_mission_claim")
        with patch.object(self.task, "wait_until", return_value=True), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "log_warning") as warn_mock:
            self.task._claim_current_tab(fake_box)
        self.assertEqual(self.task._CLAIM_MAX_CLICKS, click_mock.call_count)
        warn_mock.assert_called_once()

    def test_claim_limit_distinguishes_last_reward_from_unconfirmed_claim(self):
        cap = self.task._CLAIM_MAX_CLICKS
        for still_ready in (False, True):
            with self.subTest(still_ready=still_ready), patch.object(self.task, 'ensure_screen', return_value=True), \
                    patch.object(self.task, '_daily_end_flow', side_effect=self.task._claim_box_missions), \
                    patch.object(self.task, 'get_box_by_name', return_value=Box(0, 0, 10, 10)), \
                    patch.object(self.task, '_claim_ready', side_effect=[True] * cap + [still_ready]), \
                    patch.object(self.task, 'find_red_dot', side_effect=[None] * 3), \
                    patch.object(self.task, 'click_box') as click, patch.object(self.task, 'log_info') as log:
                self.task.run()
                self.assertEqual(cap, click.call_count)
                msg = '日常结束，请检查 每日任务奖励（待核实）。' if still_ready else '日常完成。'
                log.assert_called_with(msg, notify=True)

    def test_unconfirmed_tab_remains_in_summary_until_that_tab_is_verified(self):
        box = Box(0, 0, 10, 10)
        with self.task._collect_issues() as issues, \
                patch.object(self.task, "get_box_by_name", return_value=box), \
                patch.object(self.task, "find_red_dot", side_effect=[box, box, None, box, None, None]), \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "wait_ocr", side_effect=[None, box, box]), \
                patch.object(self.task, "dismiss_all_popups") as dismiss, \
                patch.object(self.task, "_claim_ready", side_effect=[False] * 4):
            self.task._report_result("咨询", "待核实")
            self.task._claim_box_missions()
            self.assertEqual(issues, {"咨询": "待核实", "每周任务奖励": "待核实"})
            self.task._claim_box_missions()
            self.assertEqual(issues, {"咨询": "待核实"})
        self.assertEqual(3, click.call_count)
        self.assertEqual([call(wait_for_popup=False, time_out=5)] * 2, dismiss.call_args_list)

    def test_switch_to_tab_clicks_red_dot_and_verifies_subtitle(self):
        fake_box = Box(0, 0, 10, 10, name="box_mission_subtitle")
        dot = Box(100, 200, 20, 20, name="red_dot_color")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "find_red_dot", side_effect=[dot, None, None]) as dot_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_ocr") as ocr_mock:
            switched = self.task._switch_to_tab_with_red_dot(set())
        self.assertTrue(switched)
        assert_called_once_semantic(click_mock, dot)
        ocr_mock.assert_called_once()
        kwargs = ocr_mock.call_args.kwargs
        self.assertIsNotNone(kwargs["match"].search("Weekly Mission"))
        self.assertEqual(fake_box, kwargs["box"])
        self.assertFalse(kwargs["raise_if_not_found"])
        self.assertEqual('assets/template/common/badge.png', dot_mock.call_args.kwargs['template_path'])

    def test_switch_to_tab_skips_when_subtitle_not_confirmed(self):
        fake_box = Box(0, 0, 10, 10, name="box_mission_subtitle")
        dot = Box(100, 200, 20, 20, name="red_dot_color")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "find_red_dot", side_effect=[dot, None, None]), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_ocr", return_value=None):
            switched = self.task._switch_to_tab_with_red_dot(set())
        self.assertFalse(switched)
        self.assertEqual(1, click_mock.call_count)

    def test_claim_box_missions_terminates_when_red_dot_persists(self):
        fake_box = Box(0, 0, 10, 10, name="box")
        dot = Box(100, 200, 20, 20, name="red_dot_color")
        with patch.object(self.task, "get_box_by_name", return_value=fake_box), \
                patch.object(self.task, "_claim_current_tab") as claim_mock, \
                patch.object(self.task, "find_red_dot", side_effect=[dot] * 3), \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_ocr"):
            self.task._claim_box_missions()
        self.assertEqual([call(wait_for_popup=False, time_out=5)] * 3, dismiss_mock.call_args_list)
        self.assertEqual(4, claim_mock.call_count)
        self.assertEqual(3, click_mock.call_count)

    def test_wait_mission_popup_clears_overlay_then_confirms(self):
        fake_box = Box(950, 115, 108, 21, confidence=1, name="mission_page")
        with patch.object(self.task, "wait_feature", side_effect=[None, fake_box]) as wait_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.task._wait_mission_popup(time_out=5, attempts=2)
        self.assertEqual(2, wait_mock.call_count)
        self.assertEqual([False, False],
                         [c.kwargs["raise_if_not_found"] for c in wait_mock.call_args_list])
        dismiss_mock.assert_called_once()

    def test_wait_mission_popup_raises_with_context(self):
        with patch.object(self.task, "wait_feature", return_value=None), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "current_screen", return_value="mission_page"), \
                patch.object(self.task, "log_warning") as warn_mock:
            with self.assertRaises(WaitFailedException) as ctx:
                self.task._wait_mission_popup(time_out=5, attempts=2)
        self.assertEqual("任务弹窗未出现", str(ctx.exception))
        self.assertIn("mission_page", warn_mock.call_args.args[0])

    def test_close_mission_popup_tolerates_failure_for_recovery(self):
        with patch.object(self.task, "wait_click_feature", return_value=False) as click_mock, \
                patch.object(self.task, "log_warning") as warn_mock:
            closed = self.task._close_mission_popup(time_out=5, raise_on_fail=False)
        self.assertFalse(closed)
        self.assertFalse(click_mock.call_args.kwargs["raise_if_not_found"])
        warn_mock.assert_called_once()

    def test_recover_to_lobby_closes_mission_popup_first(self):
        order = []
        with patch.object(self.task, "next_frame"), \
                patch.object(self.task, "dismiss_all_popups",
                             side_effect=lambda **kwargs: order.append("dismiss")), \
                patch.object(self.task, "find_one",
                             return_value=Box(950, 115, 108, 21, confidence=1, name="mission_page")), \
                patch.object(self.task, "_close_mission_popup",
                             side_effect=lambda **kwargs: order.append("close") or True), \
                patch.object(NavigationMixin, "_recover_to_lobby",
                             side_effect=lambda **kwargs: order.append("base") or True):
            self.assertTrue(self.task._recover_to_lobby())
        self.assertEqual(["dismiss", "close", "base"], order)

    def test_recover_to_lobby_gives_up_when_popup_not_closed(self):
        with patch.object(self.task, "next_frame"), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "find_one",
                             return_value=Box(950, 115, 108, 21, confidence=1, name="mission_page")), \
                patch.object(self.task, "_close_mission_popup", return_value=False), \
                patch.object(self.task, "log_warning") as warn_mock, \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True) as base_mock:
            self.assertFalse(self.task._recover_to_lobby())
        base_mock.assert_not_called()
        warn_mock.assert_called_once()

    def test_recover_to_lobby_skips_close_without_popup(self):
        with patch.object(self.task, "next_frame"), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_close_mission_popup") as close_mock, \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True) as base_mock:
            self.assertTrue(self.task._recover_to_lobby())
        close_mock.assert_not_called()
        base_mock.assert_called_once()

    def test_recover_to_lobby_tolerates_cleanup_error(self):
        with patch.object(self.task, "next_frame"), \
                patch.object(self.task, "dismiss_all_popups", side_effect=FileNotFoundError("template not found")), \
                patch.object(self.task, "log_warning") as warn_mock, \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True) as base_mock:
            self.assertTrue(self.task._recover_to_lobby())
        base_mock.assert_called_once()
        warn_mock.assert_called_once()

    def test_recover_to_lobby_propagates_task_disabled(self):
        with patch.object(self.task, "next_frame", side_effect=TaskDisabledException()), \
                patch.object(NavigationMixin, "_recover_to_lobby", return_value=True) as base_mock:
            with self.assertRaises(TaskDisabledException):
                self.task._recover_to_lobby()
        base_mock.assert_not_called()

    def test_run_notifies_user_when_finished(self):
        with patch.object(self.task, "ensure_screen"), \
                patch.object(self.task, "_daily_end_flow"), \
                patch.object(self.task, "log_info") as log_mock:
            self.task.run()
        self.assertIn(call("日常完成。", notify=True), log_mock.call_args_list)

    def test_cash_shop_failures_reach_final_notification(self):
        self.task.config['付费商店'] = True
        shop = CashShopTask(self.task.executor, None)
        with patch.object(self.task, 'get_task_by_class', return_value=shop), \
                patch.object(self.task, 'ensure_screen', return_value=True), \
                patch.object(self.task, '_daily_end_flow') as finish, \
                patch.object(self.task, 'log_info') as log, \
                patch.object(shop, 'ensure_screen', return_value=True), \
                patch.object(shop, 'is_done', return_value=False), \
                patch.object(shop, '_enter_cash_shop'), patch.object(shop, '_dismiss_spending_limit'), \
                patch.object(shop, '_do_stepup_pack', side_effect=WaitFailedException('step up')), \
                patch.object(shop, '_do_ordinary_packs', side_effect=WaitFailedException('ordinary')), \
                patch.object(shop, 'current_screen', return_value='cash_shop'), \
                patch.object(shop, '_exit_to_lobby'), patch.object(shop, 'sleep'):
            self.task.run()
        finish.assert_called_once_with()
        notices = [c.args[0] for c in log.call_args_list if c.kwargs.get('notify')]
        self.assertEqual(1, len(notices))
        self.assertIn('STEP UP 免费礼包（执行失败）', notices[0])
        self.assertIn('普通免费礼包（执行失败）', notices[0])

    def test_daily_pending_notification_is_scoped_to_one_run(self):
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_daily_end_flow", side_effect=lambda: self.task._report_result("咨询", "待核实")), \
                patch.object(self.task, "log_info") as log:
            self.task.run()
            log.assert_called_with("日常结束，请检查 咨询（待核实）。", notify=True)
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_daily_end_flow"), patch.object(self.task, "log_info") as log:
            self.task.run()
            log.assert_called_with("日常完成。", notify=True)

    def test_end_flow_failure_does_not_break_daily(self):
        with patch.object(self.task, "ensure_screen"), \
                patch.object(self.task, "_daily_end_flow",
                             side_effect=WaitFailedException("弹窗关闭失败")) as flow_mock, \
                patch.object(self.task, "_recover_to_lobby", return_value=True), \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "sleep"):
            self.task.run()
        self.assertEqual(3, flow_mock.call_count)


if __name__ == '__main__':
    unittest.main()
