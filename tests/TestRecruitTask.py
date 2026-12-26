import os
import unittest
from unittest.mock import call, patch

from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src.screens import _keyword
from src.tasks.RecruitTask import RecruitTask
from tests.support.offline import config

_TEST_CONFIG_DIR = os.path.join('dev_tools', 'test_configs')


def _isolate_task_config(task, name):
    """把任务配置重定向到 dev_tools/test_configs 下的临时文件并复位为任务默认值：既不污染真实 configs/，也不读它的值。"""
    os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
    task.config.config_file = os.path.join(_TEST_CONFIG_DIR, f'{name}.json')
    task.config.reset_to_default()  # 复位为任务默认值：用例只设自己关心的开关，不读开发者本地配置。
    task.config['_execution_states'] = {}


def _execute_step(step_fn, **kw):
    """try_step 桩：直通执行步骤并返回 True（真实 try_step 成功即返回 True，忽略步骤返回值）。"""
    step_fn()
    return True


class _DebugOffTestCase(TaskTestCase):
    """基类：测试环境强制 debug=True，本基类将其屏蔽，以便验证正常的已完成/记录逻辑。"""

    def setUp(self):
        patcher = patch.object(self.task, '_in_debug', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)


class TestRecruitTask(_DebugOffTestCase):
    task_class = RecruitTask
    task: RecruitTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'RecruitTask')
        # 配置写穿透到共享临时文件：其他测试留下的开关/完成状态会泄漏进来，必须显式钉死。
        self.task.config["活动免费招募"] = self.task.default_config["活动免费招募"]
        self.task.config["友情点招募"] = self.task.default_config["友情点招募"]
        self.task.config["折扣普通招募"] = self.task.default_config["折扣普通招募"]
        self.task.clear_done_all()
        self.set_image('tests/images/main.png')  # 提供真实帧，保证 get_box_by_name 可解析标注区域。

    def test_config_defaults(self):
        self.assertEqual("招募", self.task.name)
        self.assertEqual("活动免费招募/友情点招募/普通招募", self.task.description)
        self.assertNotIn("招募", self.task.default_config)  # 总开关由日常编排的「招募」键承担，任务自身不重复。
        self.assertTrue(self.task.default_config["活动免费招募"])
        self.assertTrue(self.task.default_config["友情点招募"])
        self.assertFalse(self.task.default_config["折扣普通招募"])
        self.assertNotIn("招募", self.task.config_type)  # 无主开关即无 sub_configs 联动。
        self.assertEqual({"recruit": "day"}, RecruitTask.done_keys)

    def test_run_skips_when_already_done(self):
        self.task.mark_done("recruit", "day")  # 标记本周期已完成。
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "transition", side_effect=AssertionError("已完成时不应进入招募界面")):
            self.task.run()
        self.assertTrue(self.task.is_done("recruit", "day"))

    def test_run_aborts_when_lobby_not_reachable(self):
        with self.task._collect_issues() as issues, patch.object(self.task, "ensure_screen", return_value=False), \
                patch.object(self.task, "transition", side_effect=AssertionError("未就位大厅时不应进入招募界面")):
            self.task.run()
        self.assertEqual({"招募": "执行失败"}, issues)
        self.assertFalse(self.task.is_done("recruit", "day"))

    def test_run_skips_when_flow_fails(self):
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "try_step", return_value=False), \
                patch.object(self.task, "_do_recruit", side_effect=AssertionError("try_step 返回 False 时不应执行流程")):
            self.task.run()
        self.assertFalse(self.task.is_done("recruit", "day"))

    def _stub_retry_flow(self, *, social=True, discount=False):
        self.task.config["活动免费招募"] = False
        self.task.config["友情点招募"] = social
        self.task.config["折扣普通招募"] = discount
        for name in ("sleep", "save_failure_screenshot", "transition", "wait_click_feature", "log_error"):
            self.enterContext(patch.object(self.task, name))
        self.enterContext(patch.object(self.task, "ensure_screen", return_value=True))
        self.recover = self.enterContext(patch.object(self.task, "_recover_to_lobby", return_value=True))
        self.lobby = self.enterContext(patch.object(self.task, "wait_for_lobby", return_value=True))
        self.entry = self.enterContext(patch.object(self.task, "_find_recruit_entry", return_value="入口"))
        self.confirm = self.enterContext(patch.object(self.task, "wait_feature", return_value="确认消费"))
        self.click = self.enterContext(patch.object(self.task, "click_box"))
        self.result = self.enterContext(patch.object(self.task, "_click_recruit_result"))

    def test_confirmed_recruits_not_repeated_after_lobby_failure(self):
        self._stub_retry_flow(discount=True)
        self.lobby.side_effect = [False, True]
        with self.task._collect_issues() as issues:
            self.task.run()
        self.assertEqual([call("入口", after_sleep=3), call("入口", after_sleep=3),
                          call("确认消费", after_sleep=1)], self.click.call_args_list)
        self.assertEqual(2, self.result.call_count)
        self.lobby.assert_called_once_with(time_out=10, raise_if_not_found=False)
        self.recover.assert_called_once_with()
        self.assertTrue(self.task.is_done("recruit"))
        self.assertFalse(issues)

    def test_social_timeout_blocks_resubmission_and_discount(self):
        self._stub_retry_flow(discount=True)
        self.result.side_effect = WaitFailedException("未核实")
        with self.task._collect_issues() as issues:
            self.task.run()
        self.click.assert_called_once_with("入口", after_sleep=3)
        self.confirm.assert_not_called()
        self.assertEqual({"招募": "待核实"}, issues)
        self.assertFalse(self.task.is_done("recruit"))
        self.lobby.assert_not_called()

    def test_unknown_discount_click_stops_even_when_recovery_fails(self):
        self._stub_retry_flow(social=False, discount=True)
        self.click.side_effect = [None, WaitFailedException("已发送，结果未知")]
        self.recover.return_value = False
        with self.task._collect_issues() as issues:
            self.task.run()
        self.confirm.assert_called_once_with("recruit_ordinary_confirm", time_out=10, raise_if_not_found=True)
        self.assertEqual(2, self.click.call_count)
        self.assertEqual({"招募": "待核实"}, issues)
        self.assertFalse(self.task.is_done("recruit"))
        self.lobby.assert_not_called()

    def test_missing_discount_confirmation_can_retry_without_repeating_social(self):
        self._stub_retry_flow(discount=True)
        self.confirm.side_effect = [WaitFailedException("尚未提交"), "确认消费"]
        self.task.run()
        self.assertEqual([call("recruit_social_point_single"), call("recruit_ordinary_150"),
                          call("recruit_ordinary_150")], self.entry.call_args_list)
        self.assertEqual(1, self.click.call_args_list.count(call("确认消费", after_sleep=1)))
        self.lobby.assert_called_once_with(time_out=10, raise_if_not_found=False)
        self.assertTrue(self.task.is_done("recruit"))

    def test_stop_during_submission_propagates_without_recovery(self):
        self._stub_retry_flow()
        self.click.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            self.task.run()
        self.recover.assert_not_called()
        self.lobby.assert_not_called()
        self.assertFalse(self.task.is_done("recruit"))

    def test_free_recruit_limit_shared_across_recovery(self):
        self._stub_retry_flow(social=False)
        self.task.config["活动免费招募"] = True
        entries = ["免费"] * 4 + [WaitFailedException("换页失败")] + ["免费"] * 5
        with patch.object(self.task, "_find_free_recruit_entry", side_effect=entries) as find:
            self.task.run()
        self.assertEqual(6, find.call_count)
        self.assertEqual([call("免费", after_sleep=3)] * 5, self.click.call_args_list)
        self.recover.assert_called_once_with()
        self.lobby.assert_called_once_with(time_out=10, raise_if_not_found=False)
        self.assertTrue(self.task.is_done("recruit"))

    def test_no_recruit_issue_when_all_disabled_and_entry_unavailable(self):
        self._stub_retry_flow(social=False)
        with self.task._collect_issues() as issues, \
                patch.object(self.task, "transition", side_effect=WaitFailedException("未打开入口")):
            self.task.run()
        self.assertFalse(issues)
        self.click.assert_not_called()
        self.lobby.assert_not_called()

    def test_unconfirmed_recruit_is_not_persisted_across_runs(self):
        self._stub_retry_flow()
        self.result.side_effect = [WaitFailedException("未核实"), None]
        with self.task._collect_issues() as first:
            self.task.run()
        self.assertEqual({"招募": "待核实"}, first)
        with self.task._collect_issues() as second:
            self.task.run()
        self.assertFalse(second)
        self.assertEqual(2, self.click.call_count)
        self.lobby.assert_called_once_with(time_out=10, raise_if_not_found=False)
        self.assertTrue(self.task.is_done("recruit"))

    def test_full_success_flow(self):
        # 友情点招募成功路径：进界面→点单抽→跳过动画→点确定→返回大厅。
        self.task.config["活动免费招募"] = False
        entry = Box(500, 500, 50, 30, confidence=1, name="recruit_social_point_single")
        confirm = Box(1000, 900, 60, 30, confidence=1, name="确定")
        result_box = Box(200, 700, 500, 200, confidence=1, name="box_recruit_result")

        def fake_find_one(name, *args, **kwargs):
            return entry if name == "recruit_social_point_single" else None

        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "try_step", side_effect=_execute_step), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "wait_for_lobby", return_value=True), \
                patch.object(self.task, "find_one", side_effect=fake_find_one), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "get_box_by_name", return_value=result_box), \
                patch.object(self.task, "ocr", return_value=[confirm]), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "sleep"):
            self.task.run()
        self.assertTrue(self.task.is_done("recruit", "day"))
        clicked_features = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["gacha", "recruit_skip", "lobby"], clicked_features)  # 进入→跳过动画→返回大厅。
        clicked_boxes = [c.args[0] for c in click_box_mock.call_args_list]
        self.assertIs(entry, clicked_boxes[0])  # 点击友情点单抽入口。
        self.assertIs(confirm, clicked_boxes[1])  # 点击结果确定按钮。

    def test_disabled_recruit_skips_navigation_without_blocking_later_run(self):
        for key in ("活动免费招募", "友情点招募", "折扣普通招募"):
            self.task.config[key] = False
        with self.task._collect_issues() as issues, patch.object(self.task, "ensure_screen", return_value=True) as lobby, \
                patch.object(self.task, "is_screen", return_value=True) as screen, \
                patch.object(self.task, "transition") as enter, \
                patch.object(self.task, "_do_free_recruit") as free, \
                patch.object(self.task, "_submit_recruit", side_effect=AssertionError("不能提交其他招募")), \
                patch.object(self.task, "wait_click_feature"), patch.object(self.task, "wait_for_lobby", return_value=True):
            self.task.run()
            enter.assert_not_called()
            lobby.assert_not_called()
            self.assertFalse(self.task.is_done("recruit"))
            self.assertFalse(self.task.is_completed())
            screen.return_value = False
            self.task.run()
            lobby.assert_called_once_with("lobby", raise_on_fail=False)
            self.task.config["活动免费招募"] = True
            self.task.run()
            self.assertTrue(self.task.is_completed())
            self.task.config["活动免费招募"] = False
            self.assertFalse(self.task.is_completed())
            self.task.config["活动免费招募"] = True
            self.task.run()
            free.assert_called_once_with()
            enter.assert_called_once()
        self.assertFalse(issues)

    def test_ordinary_recruit_clicks_confirm(self):
        # 折扣普通招募：首屏未找到入口→翻页→点入口→点确认→跳过动画→点确定。
        self.task.config["活动免费招募"] = False
        self.task.config["友情点招募"] = False
        self.task.config["折扣普通招募"] = True
        entry = Box(500, 500, 50, 30, confidence=1, name="recruit_ordinary_150")
        confirm = Box(1000, 900, 60, 30, confidence=1, name="确定")
        result_box = Box(200, 700, 500, 200, confidence=1, name="box_recruit_result")
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "try_step", side_effect=_execute_step), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "wait_for_lobby", return_value=True), \
                patch.object(self.task, "find_one", side_effect=[None, entry]), \
                patch.object(self.task, "wait_feature", return_value="确认消费") as wait_confirm, \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "get_box_by_name", return_value=result_box), \
                patch.object(self.task, "ocr", return_value=[confirm]), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "sleep"):
            self.task.run()
        clicked_features = [c.args[0] for c in click_mock.call_args_list]
        self.assertIn("recruit_next_page", clicked_features)  # 首屏未找到时翻页。
        wait_confirm.assert_called_once_with("recruit_ordinary_confirm", time_out=10, raise_if_not_found=True)
        self.assertEqual(call("确认消费", after_sleep=1), click_box_mock.call_args_list[1])
        self.assertIn("recruit_skip", clicked_features)
        self.assertIn("lobby", clicked_features)
        self.assertIs(entry, click_box_mock.call_args_list[0].args[0])  # 入口框来自翻页后的匹配结果。
        self.assertTrue(self.task.is_done("recruit", "day"))

    def test_free_recruit_clicks_free_area(self):
        # 活动免费招募：识别到免费入口→点击该区域→跳过动画→点确定；没有下一个入口即结束。
        self.task.config["友情点招募"] = False
        self.task.config["折扣普通招募"] = False
        free_box = Box(896, 1173, 243, 63, confidence=1, name="box_free_recruit_text")
        confirm = Box(1000, 900, 60, 30, confidence=1, name="确定")
        result_box = Box(200, 700, 500, 200, confidence=1, name="box_recruit_result")
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "try_step", side_effect=_execute_step), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "wait_for_lobby", return_value=True), \
                patch.object(self.task, "_find_free_recruit_entry", side_effect=[free_box, None]), \
                patch.object(self.task, "get_box_by_name", return_value=result_box), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "ocr", return_value=[confirm]), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "sleep"):
            self.task.run()
        clicked_features = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["gacha", "recruit_skip", "lobby"], clicked_features)  # 进入→跳过动画→返回大厅。
        clicked_boxes = [c.args[0] for c in click_box_mock.call_args_list]
        self.assertEqual(2, len(clicked_boxes))
        self.assertIs(free_box, clicked_boxes[0])  # 点击免费文字区域进入招募。
        self.assertIs(confirm, clicked_boxes[1])  # 点击结果确定按钮。
        self.assertTrue(self.task.is_done("recruit", "day"))

    def test_find_free_recruit_entry_uses_region_ocr(self):
        # 免费入口判定：只在免费文字区域内 OCR「免费」，当前页未命中才翻页。
        free_box = Box(896, 1173, 243, 63, confidence=1, name="box_free_recruit_text")
        free_text = Box(1000, 1190, 60, 30, confidence=1, name="免费")
        with patch.object(self.task, "get_box_by_name", return_value=free_box), \
                patch.object(self.task, "wait_ocr", side_effect=[[], [free_text]]) as wait_ocr_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock:
            self.assertIs(free_box, self.task._find_free_recruit_entry())
        self.assertIs(free_box, wait_ocr_mock.call_args.kwargs["box"])  # 识别限定在免费文字区域。
        self.assertEqual(["recruit_next_page"], [c.args[0] for c in click_mock.call_args_list])  # 首屏未命中翻页一次。

    def test_free_recruit_loops_until_no_entry(self):
        # 存在多个免费入口：逐个领取，遇到没有免费入口的页签即结束。
        free_boxes = [Box(896, 1173, 243, 63, confidence=1), Box(896, 900, 243, 63, confidence=1)]
        confirm = Box(1000, 900, 60, 30, confidence=1, name="确定")
        result_box = Box(200, 700, 500, 200, confidence=1, name="box_recruit_result")
        with patch.object(self.task, "_free_recruit_count", 0), \
                patch.object(self.task, "_find_free_recruit_entry", side_effect=[*free_boxes, None]), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "get_box_by_name", return_value=result_box), \
                patch.object(self.task, "ocr", return_value=[confirm]), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "sleep"):
            self.task._do_free_recruit()
        self.assertEqual(["recruit_skip", "recruit_skip"], [c.args[0] for c in click_mock.call_args_list])
        clicked = [c.args[0] for c in click_box_mock.call_args_list]
        self.assertEqual(4, len(clicked))
        self.assertIs(free_boxes[0], clicked[0])  # 第一个免费入口。
        self.assertIs(confirm, clicked[1])
        self.assertIs(free_boxes[1], clicked[2])  # 第二个免费入口。
        self.assertIs(confirm, clicked[3])

    def test_free_recruit_stops_at_max_times(self):
        # 免费入口一直存在（如识别到已用完的入口）：最多领取 5 次即停止。
        free_box = Box(896, 1173, 243, 63, confidence=1)
        confirm = Box(1000, 900, 60, 30, confidence=1, name="确定")
        result_box = Box(200, 700, 500, 200, confidence=1, name="box_recruit_result")
        with patch.object(self.task, "_free_recruit_count", 0), \
                patch.object(self.task, "_find_free_recruit_entry", return_value=free_box) as find_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "get_box_by_name", return_value=result_box), \
                patch.object(self.task, "ocr", return_value=[confirm]), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "sleep"):
            self.task._do_free_recruit()
        self.assertEqual(5, find_mock.call_count)  # 达上限后不再查找下一个入口。
        self.assertEqual(["recruit_skip"] * 5, [c.args[0] for c in click_mock.call_args_list])

    def test_free_recruit_skips_when_free_text_absent(self):
        # 各页签免费文字区域都识别不到「免费」：翻页找完后跳过该子招募，流程仍标记完成。
        self.task.config["友情点招募"] = False
        self.task.config["折扣普通招募"] = False
        free_box = Box(896, 1173, 243, 63, confidence=1, name="box_free_recruit_text")
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "try_step", side_effect=_execute_step), \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "wait_for_lobby", return_value=True), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "get_box_by_name", return_value=free_box), \
                patch.object(self.task, "wait_ocr", return_value=[]), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "sleep"):
            self.task.run()
        clicked_features = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual("recruit_next_page", clicked_features[1])  # 首屏未识别到免费即翻页。
        self.assertNotIn("recruit_skip", clicked_features)  # 未找到入口不进入招募动画。
        self.assertFalse(click_box_mock.called)  # 未识别到免费不点击任何区域。
        self.assertTrue(self.task.is_done("recruit", "day"))

    def test_find_free_recruit_entry_raises_when_box_missing(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            with self.assertRaises(WaitFailedException):
                self.task._find_free_recruit_entry()

    def test_both_searches_check_six_pages_with_at_most_five_flips(self):
        target = Box(100, 100, 30, 10, name="免费")
        for free in (True, False):
            for hit in (1, 6, None):
                checks = hit or 6
                results = [None] * (checks - 1) + [target if hit else None]
                with self.subTest(free=free, hit=hit), \
                        patch.object(self.task, "get_box_by_name", return_value=target), \
                        patch.object(self.task, "wait_ocr" if free else "find_one", side_effect=results) as probe, \
                        patch.object(self.task, "wait_click_feature", side_effect=[True] * (checks - 1)) as flip:
                    found = self.task._find_free_recruit_entry() if free else self.task._find_recruit_entry("social")
                self.assertIs(target if hit else None, found)
                self.assertEqual(checks, probe.call_count)
                self.assertEqual(["recruit_next_page"] * (checks - 1), [c.args[0] for c in flip.call_args_list])

    def test_find_entry_stops_when_next_page_missing(self):
        # 翻到最后一页（无下一页按钮）仍找不到入口：结束查找并返回 None。
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "wait_click_feature", return_value=False), \
                patch.object(self.task, "sleep"):
            self.assertIsNone(self.task._find_recruit_entry("recruit_social_point_single"))

    def test_social_point_recruit_raises_when_entry_missing(self):
        with patch.object(self.task, "_find_recruit_entry", return_value=None):
            with self.assertRaises(WaitFailedException):
                self.task._do_social_point_recruit()

    def test_click_recruit_result_retries_after_result_click(self):
        # 出金/new 时结果区识别不到「确定」：点击结果区一次后再识别（补充知识3）。
        confirm = Box(1000, 900, 60, 30, confidence=1, name="确定")
        result_box = Box(200, 700, 500, 200, confidence=1, name="box_recruit_result")
        with patch.object(self.task, "get_box_by_name", return_value=result_box), \
                patch.object(self.task, "ocr", side_effect=[[], [confirm]]), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"):
            self.task._click_recruit_result()
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual([result_box, confirm], clicked)  # 先点击结果区重试，再点击确定按钮。

    def test_click_recruit_result_raises_when_box_missing(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            with self.assertRaises(WaitFailedException):
                self.task._click_recruit_result()

    def test_click_recruit_result_raises_on_timeout(self):
        # 结果区始终识别不到「确定」：超时抛等待失败，由 try_step 恢复。
        result_box = Box(200, 700, 500, 200, confidence=1, name="box_recruit_result")
        with patch.object(self.task, "get_box_by_name", return_value=result_box), \
                patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "sleep"), \
                patch.object(self.task, "next_frame"):
            with self.assertRaises(WaitFailedException):
                self.task._click_recruit_result(time_out=0.01)

    def test_recruit_screen_registered(self):
        self.assertIn("recruit_page", self.task.screens)  # 招募界面已注册。
        self.assertEqual([_keyword("招募队员")], self.task.screens["recruit_page"]["keywords"])  # OCR 关键词判定。
        self.assertEqual("box_sub_pages_title", self.task.screens["recruit_page"]["ocr_box"])  # 限定标题区域。


if __name__ == '__main__':
    unittest.main()
