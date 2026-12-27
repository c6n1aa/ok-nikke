import os
import unittest
from unittest.mock import call, patch

from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.CashShopTask import CashShopTask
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


class TestCashShopTask(_DebugOffTestCase):
    task_class = CashShopTask
    task: CashShopTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'CashShopTask')
        self.task.clear_done_all()
        self.task._pack_issues.clear()
        self.task._submitted_packs.clear()

    def test_config_defaults(self):
        self.assertEqual("付费商店", self.task.name)
        self.assertEqual("自动领取付费商店中STEP UP/每日/每周/每月的免费礼包。", self.task.description)
        self.assertEqual({"_execution_states"}, set(self.task.default_config.keys()))

    def test_registers_cash_shop_screen(self):
        self.assertEqual("box_sub_pages_title", self.task.screens["cash_shop"]["ocr_box"])

    def test_registers_cash_shop_page_screens(self):
        self.assertEqual(["cash_shop_limited_time_package"],
                         self.task.screens["cash_shop_limited_time_page"]["features"])
        self.assertEqual(["cash_shop_ordinary_package"],
                         self.task.screens["cash_shop_ordinary_page"]["features"])
        self.assertEqual(["cash_shop_limited_time_package"],
                         self.task.screens["cash_shop_ordinary_page"]["absent"])

    def test_enter_cash_shop_transitions_to_screen(self):
        with patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True) as wait_mock:
            self.task._enter_cash_shop()
        assert_called_once_semantic(click_mock, "cash_shop", raise_if_not_found=True)
        assert_called_once_semantic(wait_mock, "cash_shop")

    def test_done_keys(self):
        self.assertEqual(
            {
                "cash_shop_stepup": "day",
                "cash_shop_daily": "day",
                "cash_shop_weekly": "week",
                "cash_shop_monthly": "month",
            },
            self.task.done_keys,
        )

    def test_skip_when_all_done(self):
        self.task.mark_done("cash_shop_stepup", "day")
        self.task.mark_done("cash_shop_daily", "day")
        self.task.mark_done("cash_shop_weekly", "week")
        self.task.mark_done("cash_shop_monthly", "month")
        with self.task._collect_issues() as issues, patch.object(self.task, "is_screen", side_effect=[True, False]), \
                patch.object(self.task, "ensure_screen", return_value=False) as lobby, \
                patch.object(self.task, "_combined_step", side_effect=AssertionError("不应执行领取流程")):
            self.task.run()
            lobby.assert_not_called()
            self.task.run()
            lobby.assert_called_once_with("lobby", raise_on_fail=False)
        self.assertEqual({}, issues)
        self.assertTrue(self.task.is_completed())

    def test_runs_combined_step_when_not_done(self):
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_combined_step") as combined_mock:
            self.task.run()
        combined_mock.assert_called_once()

    def test_abort_when_lobby_not_found(self):
        with self.task._collect_issues() as issues, patch.object(self.task, "ensure_screen", return_value=False), \
                patch.object(self.task, "_combined_step", side_effect=AssertionError("不应执行领取流程")):
            self.task.run()
        self.assertEqual({"付费商店": "执行失败"}, issues)
        self.assertFalse(self.task.is_done("cash_shop_stepup", "day"))

    def _mock_shop_navigation(self):
        self.enterContext(patch.object(self.task, "ensure_screen", return_value=True))
        self.enterContext(patch.object(self.task, "_enter_cash_shop"))
        self.enterContext(patch.object(self.task, "_dismiss_spending_limit"))
        self.enterContext(patch.object(self.task, "current_screen", return_value="cash_shop"))
        self.enterContext(patch.object(self.task, "save_failure_screenshot"))
        self.recover = self.enterContext(patch.object(self.task, "_recover_to_lobby", return_value=True))
        self.enterContext(patch.object(self.task, "sleep"))
        return self.enterContext(patch.object(self.task, "_exit_to_lobby"))

    def test_both_pack_failures_are_reported_only_for_current_run(self):
        exit_shop = self._mock_shop_navigation()
        with patch.object(self.task, "_do_stepup_pack", side_effect=[WaitFailedException(), None]), \
                patch.object(self.task, "_do_ordinary_packs", side_effect=[WaitFailedException(), None]), \
                patch.object(self.task, "log_info") as log:
            with self.task._collect_issues() as issues:
                self.task.run()
            self.assertEqual({"STEP UP 免费礼包": "执行失败", "普通免费礼包": "执行失败"}, issues)
            self.assertNotIn(call("付费商店任务完成。"), log.call_args_list)
            exit_shop.assert_called_once()
            with self.task._collect_issues() as issues:
                self.task.run()
            self.assertEqual({}, issues)
            log.assert_called_with("付费商店任务完成。")

    def test_retry_success_discards_earlier_pack_failures(self):
        exit_shop = self._mock_shop_navigation()
        exit_shop.side_effect = [WaitFailedException(), None]
        with patch.object(self.task, "_do_stepup_pack", side_effect=[WaitFailedException(), None]), \
                patch.object(self.task, "_do_ordinary_packs", side_effect=[WaitFailedException(), None]), \
                self.task._collect_issues() as issues:
            self.task.run()
        self.assertEqual(2, exit_shop.call_count)
        self.assertEqual({}, issues)

    def test_only_stepup_pending_does_not_report_completed_ordinary_packs(self):
        self._mock_shop_navigation()
        for _, key, period in self.task._ORDINARY_TABS:
            self.task.mark_done(key, period)
        with patch.object(self.task, "_do_stepup_pack"), \
                patch.object(self.task, "_do_ordinary_packs") as ordinary, \
                self.task._collect_issues() as issues:
            self.task.run()
        self.assertEqual({}, issues)
        ordinary.assert_not_called()

    def test_entry_retry_exhaustion_is_reported_once(self):
        self._mock_shop_navigation()
        with patch.object(self.task, "_enter_cash_shop", side_effect=WaitFailedException()), \
                patch.object(self.task, "_report_result") as report, patch.object(self.task, "log_info") as log:
            self.task.run()
        report.assert_called_once_with("付费商店", "执行失败")
        self.assertNotIn(call("付费商店任务完成。"), log.call_args_list)

    def test_missing_tab_and_unclear_claims_keep_separate_results(self):
        self._mock_shop_navigation()
        with patch.object(self.task, "_switch_nav"), patch.object(self.task, "get_box_by_name", side_effect=_fake_box), \
                patch.object(self.task, "wait_click_ocr", side_effect=[_fake_box("STEP UP"), None,
                                                                    _fake_box("每周")]) as tabs, \
                patch.object(self.task, "_stepup_state", return_value=("free", _fake_box("免费"))), \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()), \
                patch.object(self.task, "wait_feature", side_effect=[None, _fake_box("sold")]), \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "dismiss_all_popups", return_value=False) as dismiss, \
                self.task._collect_issues() as issues:
            self.task.run()
        self.assertEqual(2, click.call_count)
        self.recover.assert_called_once_with()
        self.assertEqual(3, tabs.call_count)
        self.assertEqual([call(time_out=10), call(time_out=10)], dismiss.call_args_list)
        self.assertEqual({"STEP UP 免费礼包": "未完成", "每日免费礼包": "执行失败", "每周免费礼包": "未完成"}, issues)
        self.assertFalse(self.task.is_done("cash_shop_stepup", "day"))
        self.assertFalse(self.task.is_done("cash_shop_daily", "day"))
        self.assertFalse(self.task.is_done("cash_shop_weekly", "week"))
        self.assertFalse(self.task.is_done("cash_shop_monthly", "month"))

    def test_interrupted_claim_reports_uncertain_unless_stopped(self):
        exit_shop = self._mock_shop_navigation()
        self.task.mark_done("cash_shop_stepup", "day")
        with patch.object(self.task, "_switch_nav"), patch.object(self.task, "get_box_by_name", side_effect=_fake_box), \
                patch.object(self.task, "wait_click_ocr", return_value=_fake_box("每日")), \
                patch.object(self.task, "wait_feature", return_value=None), patch.object(self.task, "click_box"), \
                patch.object(self.task, "dismiss_all_popups",
                             side_effect=[WaitFailedException(), TaskDisabledException()]) as dismiss:
            with self.task._collect_issues() as issues:
                self.task.run()
            self.assertEqual({"每日免费礼包": "未完成"}, issues)
            self.assertFalse(self.task.is_done("cash_shop_daily", "day"))
            with self.task._collect_issues() as issues, self.assertRaises(TaskDisabledException):
                self.task.run()
            self.assertEqual({}, issues)
        self.assertEqual([call(time_out=10), call(time_out=10)], dismiss.call_args_list)
        exit_shop.assert_called_once()

    def test_stepup_pack_buys_when_free_found(self):
        free = _fake_box("免费")
        with patch.object(self.task, "_switch_nav") as nav_mock, \
                patch.object(self.task, "get_box_by_name",
                             side_effect=lambda name: _fake_box(name, 100, 100, 50, 50)) as box_mock, \
                patch.object(self.task, "wait_click_ocr", return_value=_fake_box("STEP UP")) as tab_mock, \
                patch.object(self.task, "_stepup_state", side_effect=[("free", free), ("sold", None)]) as state, \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups", return_value=True) as mask_mock:
            self.task._do_stepup_pack()
        nav_mock.assert_called_once_with("cash_shop_limited_time_page", "cash_shop_nav_limited_time_package")
        self.assertEqual(1, tab_mock.call_count)
        self.assertRegex("STEPUP礼包", tab_mock.call_args.kwargs["match"])
        self.assertRegex("STEP UP礼包", tab_mock.call_args.kwargs["match"])
        self.assertEqual(2, state.call_count)
        click_mock.assert_called_once_with(free, after_sleep=1)
        mask_mock.assert_called_once_with(time_out=10)
        box_mock.assert_any_call("box_cash_shop_stepup_free")
        self.assertTrue(self.task.is_done("cash_shop_stepup", "day"))

    def test_stepup_unknown_state_skips_buy_and_reports_incomplete(self):
        with patch.object(self.task, "_switch_nav"), \
                patch.object(self.task, "get_box_by_name",
                             side_effect=lambda name: _fake_box(name, 100, 100, 50, 50)), \
                patch.object(self.task, "wait_click_ocr", return_value=_fake_box("STEP UP")), \
                patch.object(self.task, "_stepup_state", return_value=(None, None)), \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()), \
                patch.object(self.task, "click_box", side_effect=AssertionError("不应点击")), \
                patch.object(self.task, "dismiss_all_popups") as dismiss:
            self.task._do_stepup_pack()
        dismiss.assert_not_called()
        self.assertFalse(self.task.is_done("cash_shop_stepup", "day"))
        self.assertEqual({"STEP UP 免费礼包": "未完成"}, self.task._pack_issues)

    def test_stepup_already_sold_skips_click(self):
        with patch.object(self.task, "_switch_nav"), patch.object(self.task, "get_box_by_name", side_effect=_fake_box), \
                patch.object(self.task, "wait_click_ocr"), patch.object(self.task, "_wait_outcome", return_value="sold"), \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "dismiss_all_popups") as dismiss:
            self.task._do_stepup_pack()
        click.assert_not_called()
        dismiss.assert_not_called()
        self.assertTrue(self.task.is_done("cash_shop_stepup", "day"))

    def test_stepup_paid_tier_skips_without_click_or_daily_issue(self):
        self._mock_shop_navigation()
        with (patch.object(self.task, "_switch_nav"), patch.object(self.task, "get_box_by_name", side_effect=_fake_box),
              patch.object(self.task, "wait_click_ocr"), patch.object(self.task, "_do_ordinary_packs") as ordinary,
              patch.object(self.task, "_stepup_state", return_value=("￥800.00", None)),
              patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()),
              patch.object(self.task, "click_box") as click, patch.object(self.task, "log_info") as log,
              self.task._collect_issues() as issues):
            self.task.run()
        click.assert_not_called()
        ordinary.assert_called_once_with()
        log.assert_any_call("STEP UP 当前为付费档（￥800.00），无需领取，跳过。")
        self.assertTrue(self.task.is_done("cash_shop_stepup"))
        self.assertEqual({}, issues)

    def test_stepup_paid_tier_is_not_confirmation_after_click(self):
        free = _fake_box("免费")
        with (patch.object(self.task, "_switch_nav"), patch.object(self.task, "get_box_by_name", side_effect=_fake_box),
              patch.object(self.task, "wait_click_ocr"), patch.object(self.task, "click_box") as click,
              patch.object(self.task, "dismiss_all_popups", return_value=True),
              patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()),
              patch.object(self.task, "_stepup_state", side_effect=[("free", free), ("￥800.00", None)])):
            self.task._do_stepup_pack()
        click.assert_called_once_with(free, after_sleep=1)
        self.assertFalse(self.task.is_done("cash_shop_stepup"))
        self.assertEqual({"STEP UP 免费礼包": "未完成"}, self.task._pack_issues)

    def test_stepup_transient_free_state_does_not_trigger_a_click(self):
        observations = [("free", _fake_box("免费")), (None, None), ("sold", None), ("sold", None)]

        def poll(check, **kwargs):
            for _ in observations:
                result = check()
                if result:
                    return result
            return None

        with patch.object(self.task, "_switch_nav"), patch.object(self.task, "get_box_by_name", side_effect=_fake_box), \
                patch.object(self.task, "wait_click_ocr"), patch.object(self.task, "wait_until", side_effect=poll), \
                patch.object(self.task, "_stepup_state", side_effect=observations) as probe, \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "sleep"), \
                patch.object(self.task, "dismiss_all_popups") as dismiss, patch("src.tasks.base._screen.time") as clock:
            clock.monotonic.side_effect = [0, 0.1, 0.3, 0.6, 1.1, 1.2]
            self.task._do_stepup_pack()
        self.assertEqual(4, probe.call_count)
        click.assert_not_called()
        dismiss.assert_not_called()
        self.assertTrue(self.task.is_done("cash_shop_stepup", "day"))

    def test_stepup_requires_consistent_price_count_and_sold_marker(self):
        tab_bar = _fake_box("bar", 7, 367, 1150, 81)
        price = _fake_box("price", 1490, 756, 223, 84)
        free = _fake_box("免费", 1588, 790, 60, 30)
        paid = Box(1530, 769, 120, 30, confidence=0.94, name="￥800.00")
        next_count = _fake_box("1/1", 1620, 825, 30, 14)
        unclear = Box(1530, 769, 120, 30, confidence=0.89, name="￥800.00")
        remaining = _fake_box("剩余1/1", 1570, 689, 78, 23)
        sold = _fake_box("剩余0/1", 1570, 689, 78, 23)
        with patch.object(self.task, "_ref_scale", return_value=1), \
                patch.object(self.task, "is_screen", return_value=True) as screen, \
                patch.object(self.task, "ocr", return_value=[_fake_box("STEPUP礼包")]), \
                patch.object(self.task, "is_feature_enabled", return_value=True) as enabled, \
                patch.object(self.task, "_ocr_region_upscaled") as ocr, patch.object(self.task, "find_one") as find:
            for texts, marker, expected in [
                ([remaining, free], None, ("free", free)),
                ([sold, free], _fake_box("SOLD OUT"), ("sold", None)),
                ([remaining, paid], None, ("￥800.00", None)),
                ([remaining, paid, next_count], None, ("￥800.00", None)),
                ([remaining, free, next_count], None, (None, None)),
                ([remaining, unclear], None, (None, None)),
                ([remaining, _fake_box("800", 1530, 769, 120, 30)], None, (None, None)),
                ([remaining, paid], _fake_box("SOLD OUT"), (None, None)),
                ([sold, paid], _fake_box("SOLD OUT"), (None, None)),
                ([paid], None, (None, None)),
                ([remaining, paid, free], None, (None, None)),
                ([free], None, (None, None)),
                ([remaining, sold, free], None, (None, None)),
                ([remaining, free], _fake_box("SOLD OUT"), (None, None)),
                ([sold, free], None, (None, None)),
            ]:
                with self.subTest(texts=texts, marker=marker):
                    ocr.return_value = texts
                    find.return_value = marker
                    self.assertEqual(expected, self.task._stepup_state(tab_bar, price))
            self.assertEqual((1490, 636, 223, 204), self._coords(ocr.call_args.args[0]))
            self.assertEqual("cash_shop_free_package_sold_out", find.call_args.args[0])
            self.assertEqual((1200, 690, 227, 129), self._coords(find.call_args.kwargs["box"]))
            ocr.return_value = [remaining, free]
            find.return_value = None
            enabled.side_effect = [True, False]
            self.assertEqual((None, None), self.task._stepup_state(tab_bar, price))
            enabled.side_effect = None
            ocr.reset_mock()
            enabled.return_value = False
            self.assertEqual((None, None), self.task._stepup_state(tab_bar, price))
            enabled.return_value = True
            screen.return_value = False
            self.assertEqual((None, None), self.task._stepup_state(tab_bar, price))
            ocr.assert_not_called()

    @staticmethod
    def _coords(box):
        return box.x, box.y, box.width, box.height

    def test_unverified_claims_not_submitted_again_on_reentry(self):
        exit_shop = self._mock_shop_navigation()
        exit_shop.side_effect = [WaitFailedException(), None]
        self.task.mark_done("cash_shop_weekly", "week")
        self.task.mark_done("cash_shop_monthly", "month")
        with patch.object(self.task, "_switch_nav"), patch.object(self.task, "get_box_by_name", side_effect=_fake_box), \
                patch.object(self.task, "wait_click_ocr", return_value=_fake_box("tab")), \
                patch.object(self.task, "_stepup_state", return_value=("free", _fake_box("免费"))), \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()), \
                patch.object(self.task, "wait_feature", return_value=None) as sold, \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "dismiss_all_popups", return_value=True) as dismiss, \
                self.task._collect_issues() as issues:
            self.task.run()
        self.recover.assert_called_once_with()
        exit_shop.assert_called_once()
        self.assertEqual(2, sold.call_count)
        self.assertEqual(["免费", "cash_shop_free_package_sold_out"], [c.args[0].name for c in click.call_args_list])
        self.assertEqual([call(time_out=10), call(time_out=10)], dismiss.call_args_list)
        self.assertEqual({"STEP UP 免费礼包": "未完成", "每日免费礼包": "未完成"}, issues)
        self.assertFalse(self.task.is_done("cash_shop_daily", "day"))
        self.assertFalse(self.task.is_done("cash_shop_stepup", "day"))

    def test_switch_nav_skips_click_when_already_on_page(self):
        with patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "wait_click_feature", side_effect=AssertionError("已在目标页不应点击")), \
                patch.object(self.task, "assert_screen", side_effect=AssertionError("已在目标页不应断言")):
            self.task._switch_nav("cash_shop_limited_time_page", "cash_shop_nav_limited_time_package")

    def test_switch_nav_clicks_then_asserts_target_page(self):
        nav_box = _fake_box("box_cash_shop_nav_bar", 100, 200, 300, 40)
        with patch.object(self.task, "is_screen", return_value=False), \
                patch.object(self.task, "get_box_by_name", return_value=nav_box) as box_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "assert_screen") as assert_mock:
            self.task._switch_nav("cash_shop_limited_time_page", "cash_shop_nav_limited_time_package")
        box_mock.assert_called_once_with("box_cash_shop_nav_bar")
        assert_called_once_semantic(click_mock, "cash_shop_nav_limited_time_package", box=nav_box,
                                    raise_if_not_found=True)
        assert_called_once_semantic(assert_mock, "cash_shop_limited_time_page")

    def test_ordinary_packs_skip_done_tabs(self):
        self.task.mark_done("cash_shop_daily", "day")
        with patch.object(self.task, "_switch_nav"), \
                patch.object(self.task, "wait_feature", side_effect=[None, _fake_box("sold")] * 2), \
                patch.object(self.task, "is_screen", return_value=True) as screen, \
                patch.object(self.task, "ocr", side_effect=AssertionError("普通礼包售罄复核只检查模板与页面")), \
                patch.object(self.task, "get_box_by_name",
                             side_effect=lambda name: _fake_box(name, 100, 100, 50, 50)), \
                patch.object(self.task, "wait_click_ocr",
                             return_value=_fake_box("tab")) as tab_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as mask_mock:
            self.task._do_ordinary_packs()
        self.assertEqual(2, tab_mock.call_count)
        self.assertEqual(2, click_mock.call_count)
        self.assertEqual(["每周", "每月"], [c.kwargs["match"].pattern for c in tab_mock.call_args_list])
        self.assertEqual([call("cash_shop_ordinary_page")] * 2, screen.call_args_list)
        self.assertEqual([call(time_out=10), call(time_out=10)], mask_mock.call_args_list)
        self.assertTrue(self.task.is_done("cash_shop_daily", "day"))
        self.assertTrue(self.task.is_done("cash_shop_weekly", "week"))
        self.assertTrue(self.task.is_done("cash_shop_monthly", "month"))

    def test_ordinary_claim_requires_sold_marker_on_ordinary_page(self):
        self.task.mark_done("cash_shop_weekly", "week")
        self.task.mark_done("cash_shop_monthly", "month")
        with patch.object(self.task, "_switch_nav"), patch.object(self.task, "get_box_by_name", side_effect=_fake_box), \
                patch.object(self.task, "wait_click_ocr", return_value=_fake_box("每日")), \
                patch.object(self.task, "wait_feature", side_effect=[None, _fake_box("sold")]), \
                patch.object(self.task, "is_screen", return_value=False) as screen, \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "dismiss_all_popups", return_value=True) as dismiss:
            self.task._do_ordinary_packs()
        click.assert_called_once()
        dismiss.assert_called_once_with(time_out=10)
        screen.assert_called_once_with("cash_shop_ordinary_page")
        self.assertFalse(self.task.is_done("cash_shop_daily", "day"))
        self.assertEqual({"每日免费礼包": "未完成"}, self.task._pack_issues)

    def test_ordinary_pack_sold_out_skips_buy(self):
        with patch.object(self.task, "_switch_nav"), \
                patch.object(self.task, "wait_feature",
                             side_effect=lambda feature, *a, **kw: _fake_box(feature)
                             if feature == "cash_shop_free_package_sold_out" else _fake_box("page")), \
                patch.object(self.task, "get_box_by_name",
                             side_effect=lambda name: _fake_box(name, 100, 100, 50, 50)), \
                patch.object(self.task, "wait_click_ocr",
                             return_value=_fake_box("tab")), \
                patch.object(self.task, "click_box", side_effect=AssertionError("售罄不应点击购买")), \
                patch.object(self.task, "dismiss_all_popups", side_effect=AssertionError("售罄不应处理遮罩")):
            self.task._do_ordinary_packs()
        self.assertTrue(self.task.is_done("cash_shop_daily", "day"))
        self.assertTrue(self.task.is_done("cash_shop_weekly", "week"))
        self.assertTrue(self.task.is_done("cash_shop_monthly", "month"))

    def test_combined_step_enters_and_exits(self):
        with patch.object(self.task, "_enter_cash_shop") as enter_mock, \
                patch.object(self.task, "_dismiss_spending_limit") as limit_mock, \
                patch.object(self.task, "_do_stepup_pack") as setup_mock, \
                patch.object(self.task, "_do_ordinary_packs") as ordinary_mock, \
                patch.object(self.task, "_exit_to_lobby") as exit_mock:
            self.task._combined_step()
        enter_mock.assert_called_once()
        limit_mock.assert_called_once()
        setup_mock.assert_called_once()
        ordinary_mock.assert_called_once()
        exit_mock.assert_called_once()

    def test_stepup_failure_warning_carries_current_screen(self):
        with patch.object(self.task, "_enter_cash_shop"), \
                patch.object(self.task, "_dismiss_spending_limit"), \
                patch.object(self.task, "_do_stepup_pack", side_effect=WaitFailedException()), \
                patch.object(self.task, "_do_ordinary_packs"), \
                patch.object(self.task, "_exit_to_lobby"), \
                patch.object(self.task, "current_screen", return_value="cash_shop") as screen_mock, \
                patch.object(self.task, "log_warning") as warn_mock:
            self.task._combined_step()
        screen_mock.assert_called_once()
        self.assertIn("cash_shop", warn_mock.call_args_list[0][0][0])

    def test_dismiss_spending_limit_clicks_option3_then_confirm(self):
        option3 = _fake_box("box_cashshop_limit_option3", 1248, 900, 50, 49)
        confirm = _fake_box("cashshop_spending_limit_confirm", 1314, 1084, 41, 39)
        with patch.object(self.task, "get_box_by_name", return_value=option3), \
                patch.object(self.task, "wait_feature", return_value=confirm) as feature_mock, \
                patch.object(self.task, "click_box") as click_mock:
            self.task._dismiss_spending_limit()
        assert_called_once_semantic(feature_mock, "cashshop_spending_limit_confirm")
        self.assertEqual([option3, confirm], [click.args[0] for click in click_mock.call_args_list])

    def test_dismiss_spending_limit_skips_when_not_shown(self):
        with patch.object(self.task, "wait_feature", return_value=None) as feature_mock, \
                patch.object(self.task, "click_box", side_effect=AssertionError("未弹出弹窗不应点击")):
            self.task._dismiss_spending_limit()
        assert_called_once_semantic(feature_mock, "cashshop_spending_limit_confirm")


if __name__ == '__main__':
    unittest.main()
