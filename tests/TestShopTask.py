import os
import unittest
from unittest.mock import patch

from ok.feature.Box import Box
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.ShopTask import ShopTask
from tests.support.asserts import assert_called_once_semantic
from tests.support.offline import config

_TEST_CONFIG_DIR = os.path.join('dev_tools', 'test_configs')


def _isolate_task_config(task, name):
    """把任务配置重定向到 dev_tools/test_configs 下的临时文件并复位为任务默认值：既不污染真实 configs/，也不读它的值。"""
    os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
    task.config.config_file = os.path.join(_TEST_CONFIG_DIR, f'{name}.json')
    task.config.reset_to_default()  # 复位为任务默认值：用例只设自己关心的开关，不读开发者本地配置。
    task.config['_execution_states'] = {}


class TestShopTask(TaskTestCase):
    task_class = ShopTask

    task: ShopTask

    config = config

    def setUp(self):
        _isolate_task_config(self.task, 'ShopTask')
        self.task.clear_done_all()
        self.set_image('tests/images/main.png')  # 提供真实帧，保证 get_box_by_name 可解析标注区域。

    def _patch_common(self, enabled):
        """公共桩：wait_until 直通求值一次，is_feature_enabled 固定返回 enabled。"""
        return patch.object(self.task, "wait_until", side_effect=lambda cond, **kw: cond()), \
            patch.object(self.task, "is_feature_enabled", return_value=enabled)

    def test_config_defaults(self):
        self.assertEqual("商店", self.task.name)
        self.assertTrue(self.task.default_config["普通商店"])
        self.assertFalse(self.task.default_config["竞技场商店"])
        self.assertFalse(self.task.default_config["废铁商店"])

    def test_completed_shops_only_restore_lobby_if_needed(self):
        with self.task._collect_issues() as issues, patch.object(self.task, "is_done", return_value=True), \
                patch.object(self.task, "is_screen", side_effect=[True, False]), \
                patch.object(self.task, "ensure_screen", return_value=False) as lobby, \
                patch.object(self.task, "_enter_general_shop") as enter:
            self.task.run()
            lobby.assert_not_called()
            self.task.run()
        lobby.assert_called_once_with("lobby", raise_on_fail=False)
        enter.assert_not_called()
        self.assertEqual({}, issues)

    def test_lobby_failure_reported_to_daily(self):
        with self.task._collect_issues() as issues, \
                patch.object(self.task, "ensure_screen", return_value=False) as lobby, \
                patch.object(self.task, "_enter_general_shop") as enter:
            self.task.run()
        lobby.assert_called_once_with("lobby", raise_on_fail=False)
        enter.assert_not_called()
        self.assertEqual({"商店": "执行失败"}, issues)

    def test_general_shop_skips_when_free_disabled(self):
        # box_shop_general_free 区域灰白（无免费刷新机会）：不点刷新按钮、不购买。
        wait_patch, enabled_patch = self._patch_common(enabled=False)
        with patch.object(self.task, "_is_sold_out", return_value=True), \
                wait_patch, enabled_patch, \
                patch.object(self.task, "_buy_cell") as buy_mock, \
                patch.object(self.task, "click_box") as click_mock:
            self.task._do_general_shop()
        click_mock.assert_not_called()
        buy_mock.assert_not_called()

    def test_general_shop_confirms_free_refresh_and_buys_again(self):
        # 区域高亮（有免费刷新）：点免费刷新 -> 弹窗零消耗 -> 确认并再买一次。
        wait_patch, enabled_patch = self._patch_common(enabled=True)
        sold_out_sequence = [False, False]  # 首格初始未售罄 + 刷新后仍未售罄。
        with patch.object(self.task, "_is_sold_out", side_effect=sold_out_sequence), \
                wait_patch, enabled_patch, \
                patch.object(self.task, "_buy_cell", return_value=True) as buy_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_feature", return_value=Box(0, 0, 1, 1)), \
                patch.object(self.task, "wait_click_feature") as wait_click_mock:
            self.task._do_general_shop()
        assert_called_once_semantic(click_mock, "box_shop_general_refresh")
        assert_called_once_semantic(wait_click_mock, "general_shop_refresh_confirm",
                                    raise_if_not_found=True)
        self.assertEqual(2, buy_mock.call_count)  # 刷新前后各买一次。

    def test_general_shop_cancels_paid_refresh_dialog(self):
        # 弹窗非零消耗（免费机会实际不可用）：取消刷新、不再购买。
        wait_patch, enabled_patch = self._patch_common(enabled=True)
        with patch.object(self.task, "_is_sold_out", return_value=True), \
                wait_patch, enabled_patch, \
                patch.object(self.task, "_buy_cell") as buy_mock, \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "wait_feature", return_value=None), \
                patch.object(self.task, "wait_click_feature") as wait_click_mock:
            self.task._do_general_shop()
        assert_called_once_semantic(wait_click_mock, "general_shop_refresh_cancel",
                                    raise_if_not_found=True)
        buy_mock.assert_not_called()

    def test_general_shop_raises_wait_failed_when_box_missing(self):
        # 标注区域缺失：ValueError 转为 WaitFailedException，供 try_step 捕获恢复。
        from ok.task.exceptions import WaitFailedException
        with patch.object(self.task, "get_box_by_name",
                          side_effect=ValueError("No box found for category box_shop_general_free")):
            with self.assertRaises(WaitFailedException):
                self.task._do_general_shop()

    def test_enter_general_shop_transitions_then_asserts_tab(self):
        # 迁移到 transition 原语：点击入口后由原语等待确认进入商店界面，再校验激活标签页是普通商店。
        with patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_screen", return_value=True) as wait_mock, \
                patch.object(self.task, "_assert_shop_title") as title_mock:
            self.task._enter_general_shop()
        assert_called_once_semantic(click_mock, "shop", raise_if_not_found=True)  # transition 转发点击；after_sleep 与源码一致。
        self.assertEqual(("shop",), wait_mock.call_args.args)  # transition 内部确认已注册的 shop 界面。
        confirm_timeout = wait_mock.call_args.kwargs["time_out"]  # transition 按总预算剩余收紧确认等待（NikkeBaseTask.transition）。
        self.assertGreaterEqual(confirm_timeout, 1)  # 剩余预算下限 1 秒。
        self.assertLessEqual(confirm_timeout, 10)  # 不超过 wait_confirm 与总预算。
        title_mock.assert_called_once_with("普通商店")

    def _patch_dialog_present(self, present=True, max_box=None):
        """构造弹窗门（wait_feature）与 MAX 单帧查（find_one）的桩，以及点击桩。

        返回 (wait_feature_patch, find_one_patch, click_box_patch)。三者都用
        patch.object 生成，调用方须在 with 内以 as 绑定才能读 call_args。
        """
        wait_patch = patch.object(self.task, "wait_feature",
                                  return_value=Box(0, 0, 1, 1) if present else None)
        find_patch = patch.object(self.task, "find_one", return_value=max_box)
        click_patch = patch.object(self.task, "click_box")
        return wait_patch, find_patch, click_patch

    def test_shop_status_does_not_depend_on_debug_persistence(self):
        self.task.config["竞技场商店"] = True
        with patch.object(self.task, "_in_debug", return_value=True), \
                patch.object(self.task, "ensure_screen", return_value=True) as lobby, \
                patch.object(self.task, "_enter_general_shop"), patch.object(self.task, "_exit_to_lobby"), \
                patch.object(self.task, "_do_general_shop") as general, patch.object(self.task, "_switch_to_arena"), \
                patch.object(self.task, "_do_arena_shop") as arena, patch.object(self.task, "_report_result") as report:
            self.task.run()
            lobby.assert_called_once_with("lobby", raise_on_fail=False)
            report.assert_called_once_with("商店", "已完成")
            self.assertFalse(self.task.is_done("shop_general"))
            from ok.task.exceptions import WaitFailedException
            arena.side_effect = WaitFailedException("未进入竞技场商店")
            self.task.run()
            report.assert_called_with("商店", "执行失败")
            self.assertEqual(2, general.call_count)

    def test_debug_recovery_never_repeats_completed_purchase(self):
        from ok.task.exceptions import WaitFailedException
        with patch.object(self.task, "_in_debug", return_value=True), \
                patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_enter_general_shop"), patch.object(self.task, "_do_general_shop") as buy, \
                patch.object(self.task, "_exit_to_lobby", side_effect=[WaitFailedException("断线"), None]), \
                patch.object(self.task, "_recover_to_lobby", return_value=True), patch.object(self.task, "sleep"), \
                patch.object(self.task, "save_failure_screenshot"), patch.object(self.task, "_report_result") as report:
            self.task.run()
        buy.assert_called_once()
        report.assert_called_once_with("商店", "已完成")

    def test_purchase_result_requires_positive_evidence(self):
        with patch.object(self.task, "_hit_no_currency", return_value=False), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "ocr", side_effect=[[], [], [object()]]), \
                patch.object(self.task, "_is_sold_out", return_value=True), \
                patch.object(self.task, "is_screen", side_effect=[False, True]):
            self.assertIsNone(self.task._purchase_result(None))
            self.assertEqual("sold", self.task._purchase_result(None))
            self.assertEqual("reward", self.task._purchase_result(None))

    def test_unconfirmed_purchase_prevents_retry(self):
        from ok.task.exceptions import WaitFailedException
        wait, find, click = self._patch_dialog_present()
        with patch.object(self.task, "click"), wait, find, click as confirm, \
                patch.object(self.task, "_wait_outcome", return_value=None), \
                patch.object(self.task, "_exit_to_lobby"), patch.object(self.task, "_enter_general_shop") as enter:
            with self.assertRaises(WaitFailedException):
                self.task._buy_cell("shop_buy_confirm", row=1, col=1)
            self.task._combined_shop_step(self.task._pending_shops())
        confirm.assert_called_once()
        enter.assert_not_called()

    def test_buy_cell_waits_for_dialog_before_acting(self):
        self.enterContext(patch.object(self.task, "_wait_outcome", return_value="reward"))
        # 拆分核心：先独立等待「弹窗已出现」（wait_feature 事件驱动），再查 MAX、再点确认。
        wait_patch, find_patch, click_patch = self._patch_dialog_present()
        with patch.object(self.task, "click"), \
                wait_patch as wait_mock, find_patch, click_patch as click_mock, \
                patch.object(self.task, "wait_click_feature") as wait_click_mock, \
                patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "next_frame"):
            self.assertTrue(self.task._buy_cell("shop_buy_confirm", row=1, col=1))
        # wait_feature 限定在确认区域、只判定不点击；MAX 不在其中轮询。
        self.assertEqual("shop_buy_confirm", wait_mock.call_args.args[0])
        self.assertEqual(self.task.get_box_by_name("box_shop_buy_confirm"),
                         wait_mock.call_args.kwargs["box"])
        self.assertFalse(wait_mock.call_args.kwargs["raise_if_not_found"])  # 门自身不抛错，失败分支自行处理。
        wait_click_mock.assert_not_called()  # MAX/确认不再走 wait_click_feature 盲等。
        # 无 MAX 时只点一次确认（存在性由单帧 find_one 判，不再盲等 3 秒）。
        self.assertEqual(1, click_mock.call_count)
        self.assertIs(click_mock.call_args.args[0], wait_mock.return_value)

    def test_buy_cell_raises_when_dialog_never_appears(self):
        # 弹窗始终未出现：保持既有失败语义（抛等待失败由 try_step 恢复），不误判为购买成功。
        from ok.task.exceptions import WaitFailedException
        wait_patch, find_patch, click_patch = self._patch_dialog_present(present=False)
        with patch.object(self.task, "click"), wait_patch, find_patch, click_patch as click_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            with self.assertRaises(WaitFailedException):
                self.task._buy_cell("shop_buy_confirm", row=1, col=1)
        click_mock.assert_not_called()  # 弹窗未出现则不点任何按钮。
        dismiss_mock.assert_not_called()  # 也不做购买成功的收尾清理。

    def test_buy_cell_clicks_max_without_waiting_when_present(self):
        self.enterContext(patch.object(self.task, "_wait_outcome", return_value="reward"))
        # 弹窗已渲染后，MAX 存在性由单帧 find_one 判定：命中则点击，且不再用带超时的等特征。
        max_box = Box(10, 10, 20, 20, name="shop_buy_max")
        wait_patch, find_patch, click_patch = self._patch_dialog_present(max_box=max_box)
        with patch.object(self.task, "click"), \
                wait_patch, find_patch as find_mock, click_patch as click_mock, \
                patch.object(self.task, "wait_click_feature") as wait_click_mock, \
                patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "next_frame"):
            self.assertTrue(self.task._buy_cell("shop_buy_confirm", row=1, col=1))
        self.assertEqual("shop_buy_max", find_mock.call_args.args[0])  # 单帧查 MAX。
        self.assertEqual(self.task.get_box_by_name("box_shop_buy_max"),
                         find_mock.call_args.kwargs["box"])  # 限定标注区域。
        wait_click_mock.assert_not_called()  # 关键：MAX 不再盲等 3 秒。
        self.assertEqual(2, click_mock.call_count)  # MAX + 确认各点一次。
        self.assertIs(click_mock.call_args_list[0].args[0], max_box)  # 先点 MAX。

    def test_buy_cell_detects_no_currency_toast_without_settle(self):
        # 资金不足 toast 是亚秒级瞬态信号：赛跑必须传 settle_time=0 首帧命中即返回（同赛季横幅教训）。
        wait_patch, find_patch, click_patch = self._patch_dialog_present()
        with patch.object(self.task, "click"), wait_patch, find_patch, click_patch, \
                patch.object(self.task, "wait_click_feature") as close_mock, \
                patch.object(self.task, "ocr", return_value=[object()]) as ocr_mock, \
                patch.object(self.task, "wait_until", side_effect=self._eval_once) as wait_mock:
            self.assertFalse(self.task._buy_cell("shop_buy_confirm", row=1, col=1))  # 命中资金不足返回 False。
        from src.tasks.ShopTask import _NO_CURRENCY_PATTERN  # 引用匹配模式防止改名漂移。
        self.assertEqual("资金不足", _NO_CURRENCY_PATTERN.pattern)  # 实际游戏文案（模板图集核实，非「货币不足」）。
        self.assertEqual(_NO_CURRENCY_PATTERN, ocr_mock.call_args.kwargs["match"])  # 编译模式部分匹配。
        self.assertEqual("box_shop_no_currency", ocr_mock.call_args.kwargs["box"])  # OCR 区域取 coco 标注区域。
        self.assertEqual(0, wait_mock.call_args_list[0].kwargs["settle_time"])  # 资金不足赛跑禁用 settle，防「命中却不返回」漏检。
        close_call = close_mock.call_args_list[-1]  # 仅关闭弹窗走 wait_click_feature。
        self.assertEqual("shop_buy_close", close_call.args[0])  # 关闭购买弹窗才算结束。
        self.assertEqual(self.task.get_box_by_name("box_shop_buy_close"), close_call.kwargs["box"])  # 关闭按钮限定在标注区域。
        self.assertEqual(3, close_call.kwargs["time_out"])  # 关闭按钮等待超时。

    def _replay_recycling(self, bones, cores, offers, results):
        self.task.config["废铁骨架优先购买列"] = bones
        self.task.config["破碎核心货币购买列"] = cores
        search = Box(0, 0, 500, 500)
        with (
            patch.object(self.task, "get_box_by_name", return_value=search),
            patch.object(self.task, "_recycling_scroll_down") as scroll,
            patch.object(self.task, "_find_all_scaled_template",
                         side_effect=lambda item, *a, **kw: offers.get((scroll.call_count, item), [])) as match,
            patch.object(self.task, "_recycling_card_box_from_hit", side_effect=lambda hit, *a: hit),
            patch.object(self.task, "_is_sold_out", return_value=False),
            patch.object(self.task, "_buy_cell", side_effect=results) as buy,
        ):
            self.task._do_recycling_shop()
        return scroll.call_count, match.call_count, [c.kwargs["box"] for c in buy.call_args_list]

    def test_recycling_stops_when_no_currency_remains(self):
        bone, core = "优秀团队合作宝箱", "珠宝"
        a, b = Box(10, 10, 100, 120), Box(200, 10, 100, 120)
        offers = {(0, bone): [a], (0, core): [b, b]}
        self.assertEqual((0, 0, []), self._replay_recycling([""], [], offers, []))
        self.assertEqual((0, 1, [b]), self._replay_recycling([], [core, core], offers, [False]))
        self.assertEqual((0, 2, [a, b]), self._replay_recycling([bone], [core], offers, [False, False]))

    def test_recycling_other_currency_can_reach_final_page(self):
        bone, core = "优秀团队合作宝箱", "珠宝"
        a, b = Box(10, 10, 100, 120), Box(200, 10, 100, 120)
        offers = {(0, core): [b], (2, bone): [a]}
        self.assertEqual((2, 4, [b, a]), self._replay_recycling([bone], [core], offers, [False, True]))

        # 同格重叠命中不能在骨架耗尽后改按核心商品购买。
        offers = {(0, bone): [a], (2, bone): [a], (2, core): [a, b, b]}
        self.assertEqual((2, 6, [a, b]), self._replay_recycling([bone], [core], offers, [False, True]))

    def test_buy_cell_returns_true_when_no_currency_absent(self):
        self.enterContext(patch.object(self.task, "_wait_outcome", return_value="reward"))
        # 未弹资金不足提示：清遮罩弹窗后按购买成功收尾。
        wait_patch, find_patch, click_patch = self._patch_dialog_present()
        with patch.object(self.task, "click"), wait_patch, find_patch, click_patch, \
                patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "next_frame"):
            self.assertTrue(self.task._buy_cell("shop_buy_confirm", row=1, col=1))

    @staticmethod
    def _eval_once(cond, **kwargs):
        """直通求值一次的 wait_until 桩：立即返回条件结果，不轮询。"""
        return cond()


if __name__ == '__main__':
    unittest.main()
