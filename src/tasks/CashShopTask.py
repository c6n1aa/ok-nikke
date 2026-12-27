import re
from typing import Literal

from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException

from src.tasks.NikkeBaseTask import NikkeBaseTask


class CashShopTask(NikkeBaseTask):
    _STEPUP_TAB = re.compile(r"STEP\s*UP", re.IGNORECASE)
    _STEPUP_LABEL = "STEP UP 免费礼包"
    _STEPUP_PRICE = re.compile(r"(?:[￥¥$]|NT\$)\s*(?:[1-9]\d*(?:\.\d{2})?|0\.(?!00)\d{2})")

    done_keys = {
        "cash_shop_stepup": "day",
        "cash_shop_daily": "day",
        "cash_shop_weekly": "week",
        "cash_shop_monthly": "month",
    }

    _ORDINARY_TABS = (
        ("每日", "cash_shop_daily", "day"),
        ("每周", "cash_shop_weekly", "week"),
        ("每月", "cash_shop_monthly", "month"),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "付费商店"
        self.description = "自动领取付费商店中STEP UP/每日/每周/每月的免费礼包。"
        self._pack_issues: dict[str, Literal["执行失败", "未完成"]] = {}
        self._submitted_packs: set[str] = set()

    def _enter_cash_shop(self):
        self.transition("cash_shop", click_feature="cash_shop", time_out=10, wait_confirm=10, after_sleep=1)

    def _dismiss_spending_limit(self):
        confirm = self.wait_feature("cashshop_spending_limit_confirm", time_out=3, raise_if_not_found=False)
        if confirm is None:
            return
        self.click_box(self.get_box_by_name("box_cashshop_limit_option3"), after_sleep=1)
        self.click_box(confirm, after_sleep=1)

    def _switch_nav(self, screen_name, feature_name):
        if self.is_screen(screen_name):
            self.log_info(f"已在{screen_name}，跳过导航点击。")
            return
        nav_box = self.get_box_by_name("box_cash_shop_nav_bar")
        self.wait_click_feature(feature_name, box=nav_box, time_out=10, raise_if_not_found=True, after_sleep=1)
        self.assert_screen(screen_name, time_out=10)

    def _click_free_pack(self, label, box, verify):
        self._submitted_packs.add(label)
        self._pack_issues[label] = "未完成"
        self.click_box(box, after_sleep=1)
        if not self.dismiss_all_popups(time_out=10):
            raise WaitFailedException(f"{label}领取后未能确认弹窗关闭")
        if not verify():
            self.log_warning(f"{label}领取后未确认售罄。")
            return False
        self._pack_issues.pop(label)
        self.log_info(f"已领取{label}。")
        return True

    def _active_tab(self, tab_bar, pattern):
        matches = self.ocr(box=tab_bar, match=pattern)
        return len(matches) == 1 and self.is_feature_enabled(matches[0], colorfulness_thresh=0.6)

    def _stepup_state(self, tab_bar, price):
        if not self.is_screen("cash_shop_limited_time_page") or not self._active_tab(tab_bar, self._STEPUP_TAB):
            return None, None
        scale = self._ref_scale()
        if scale <= 0:
            return None, None
        above = round(120 * scale)
        region = Box(price.x, price.y - above, price.width, price.height + above)
        texts = self._ocr_region_upscaled(region)
        amounts = [t for t in texts if t.y + t.height / 2 >= price.y]
        free = len(amounts) == 1 and re.fullmatch(r"免费|免費|無料|Free", amounts[0].name, re.IGNORECASE)
        if not free:
            # 付费档上移后，框底可能露出下一档的次数。免费档仍检查完整区域。
            amounts = [t for t in amounts if t.y + t.height / 2 < price.y + price.height * 0.8]
        if len(amounts) != 1 or amounts[0].confidence < 0.9:
            return None, None
        target = amounts[0]
        if not free and not self._STEPUP_PRICE.fullmatch(target.name):
            return None, None
        counts = "".join(t.name for t in texts if t.y + t.height / 2 < price.y and t.confidence >= 0.9)
        remaining = re.findall(r"(\d+)\s*/\s*(\d+)", counts)
        marker = Box(price.x - 290 * scale, price.y - 66 * scale, 227 * scale, 129 * scale)
        sold = self.find_one("cash_shop_free_package_sold_out", box=marker) is not None
        if not free:
            return (target.name, None) if remaining == [("1", "1")] and not sold else (None, None)
        if remaining == [("0", "1")] and sold:
            return "sold", None
        if remaining == [("1", "1")] and not sold and self.is_feature_enabled(target, colorfulness_thresh=0.3):
            return "free", target
        return None, None

    def _do_stepup_pack(self):
        self._switch_nav("cash_shop_limited_time_page", "cash_shop_nav_limited_time_package")
        tab_bar = self.get_box_by_name("box_cash_shop_tab_bars")
        self.wait_click_ocr(box=tab_bar, match=self._STEPUP_TAB, time_out=10, raise_if_not_found=True, after_sleep=1)
        price = self.get_box_by_name("box_cash_shop_stepup_free")
        target = None

        def probe():
            nonlocal target
            state, target = self._stepup_state(tab_bar, price)
            return state

        def verify():
            return self._wait_outcome(lambda: "sold" if probe() == "sold" else None, time_out=5, stable=0.4)

        state = self._wait_outcome(probe, time_out=3, stable=0.4)
        if state == "free" and target is not None:
            if not self._click_free_pack(self._STEPUP_LABEL, target, verify):
                return
        elif state == "sold":
            self.log_info("STEP UP 免费礼包已售罄，跳过。")
        elif state and self._STEPUP_PRICE.fullmatch(state):
            self.log_info(f"STEP UP 当前为付费档（{state}），无需领取，跳过。")
        else:
            self._pack_issues[self._STEPUP_LABEL] = "未完成"
            self.log_warning("未确认 STEP UP 免费礼包状态，跳过。")
            return
        self.mark_done("cash_shop_stepup", "day")

    def _ordinary_sold(self):
        return (self.wait_feature("cash_shop_free_package_sold_out", time_out=5, raise_if_not_found=False) is not None
                and self.is_screen("cash_shop_ordinary_page"))

    def _do_ordinary_packs(self):
        self._switch_nav("cash_shop_ordinary_page", "cash_shop_nav_ordinary_package")
        tab_bar = self.get_box_by_name("box_cash_shop_tab_bars")
        for keyword, done_key, period in self._ORDINARY_TABS:
            label = f"{keyword}免费礼包"
            if label in self._submitted_packs or self.is_done(done_key, period):
                continue
            pattern = re.compile(keyword, re.IGNORECASE)
            tab = self.wait_click_ocr(box=tab_bar, match=pattern, time_out=10, raise_if_not_found=False, after_sleep=1)
            if tab is None:
                self._pack_issues.setdefault(label, "执行失败")
                self.log_warning(f"未找到{keyword}页签，跳过。")
                continue
            sold_out = self.wait_feature("cash_shop_free_package_sold_out", time_out=5, raise_if_not_found=False)
            if sold_out is None:
                buy_box = self.get_box_by_name("cash_shop_free_package_sold_out")
                try:
                    if not self._click_free_pack(label, buy_box, self._ordinary_sold):
                        return
                except WaitFailedException as exc:
                    self.log_warning(f"{label}领取结果未返回（当前界面 {self.current_screen()}）：{exc}")
                    return
            else:
                self._pack_issues.pop(label, None)
                self.log_info(f"{keyword}免费礼包已售罄，跳过。")
            self.mark_done(done_key, period)

    def _has_pending_packs(self):
        return any(
            not self.is_done(key, period)
            for key, period in self.done_keys.items()
        )

    def _combined_step(self):
        stepup = self._STEPUP_LABEL not in self._submitted_packs and not self.is_done("cash_shop_stepup", "day")
        ordinary = any(f"{tab}免费礼包" not in self._submitted_packs and not self.is_done(key, period)
                       for tab, key, period in self._ORDINARY_TABS)
        if not stepup and not ordinary:
            return
        self._enter_cash_shop()
        self._dismiss_spending_limit()
        self._pack_issues = {k: v for k, v in self._pack_issues.items() if k in self._submitted_packs}
        if stepup:
            try:
                self._do_stepup_pack()
            except WaitFailedException as e:
                if self._STEPUP_LABEL in self._submitted_packs:
                    raise
                self._pack_issues.setdefault(self._STEPUP_LABEL, "执行失败")
                self.log_warning(f"STEP UP 免费礼包领取失败，跳过（当前界面 {self.current_screen()}）：{e}")
        if ordinary:
            try:
                self._do_ordinary_packs()
            except WaitFailedException as e:
                self._pack_issues["普通免费礼包"] = "执行失败"
                self.log_warning(f"每日/每周/每月免费礼包领取失败，跳过（当前界面 {self.current_screen()}）：{e}")
        self._exit_to_lobby()

    def run(self):
        self._pack_issues.clear()
        self._submitted_packs.clear()
        self.log_info("付费商店任务开始。")
        if not self._has_pending_packs():
            self.log_info("付费商店免费礼包均已完成，跳过。")
            if not self.is_screen("lobby"):
                self.ensure_screen("lobby", raise_on_fail=False)
            return
        if not self.ensure_screen("lobby", raise_on_fail=False):
            self._report_result("付费商店", "执行失败")
            self.log_error("未能进入游戏大厅，中止付费商店任务。")
            return
        success = self.try_step(self._combined_step, name="付费商店", raise_on_fail=False)
        for label, result in self._pack_issues.items():
            self._report_result(label, result)
        if success and not self._pack_issues:
            self.log_info("付费商店任务完成。")
