import re  # 正则模块，用于 OCR 文字的部分匹配。
from typing import Literal

from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException  # 框架等待失败异常，子流程断言失败时抛出由 try_step 捕获。

from src.tasks.NikkeBaseTask import NikkeBaseTask  # 项目基类，所有任务统一继承它。


class CashShopTask(NikkeBaseTask):  # 付费商店免费礼包领取任务，继承项目基类。

    _STEPUP_TAB = re.compile(r"STEP\s*UP", re.IGNORECASE)
    _STEPUP_LABEL = "STEP UP 免费礼包"

    done_keys = {  # 完成状态：STEP UP/每日免费礼包（日常刷新），每周（周常刷新），每月（月度刷新）。
        "cash_shop_stepup": "day",  # STEP UP 免费礼包日常完成状态。
        "cash_shop_daily": "day",  # 每日免费礼包日常完成状态。
        "cash_shop_weekly": "week",  # 每周免费礼包周常完成状态。
        "cash_shop_monthly": "month",  # 每月免费礼包月度完成状态。
    }

    # 普通礼包页签的 (OCR关键词, 完成状态键, 周期)，按 每日→每周→每月 顺序遍历。
    _ORDINARY_TABS = (  # 三个免费礼包页签的处理顺序。
        ("每日", "cash_shop_daily", "day"),  # 每日免费礼包。
        ("每周", "cash_shop_weekly", "week"),  # 每周免费礼包。
        ("每月", "cash_shop_monthly", "month"),  # 每月免费礼包。
    )

    def __init__(self, *args, **kwargs):  # 初始化任务元数据与配置。
        super().__init__(*args, **kwargs)  # 必须先调用父类初始化。
        self.name = "付费商店"  # 任务显示名称。
        self.description = "自动领取付费商店中STEP UP/每日/每周/每月的免费礼包。"  # 任务说明。
        self._pack_issues: dict[str, Literal["执行失败", "待核实"]] = {}
        self._submitted_packs: set[str] = set()

    def _enter_cash_shop(self):  # 从大厅进入付费商店。
        self.transition("cash_shop", click_feature="cash_shop", time_out=10, wait_confirm=10, after_sleep=1)  # 点击大厅付费商店入口并确认已进入。

    def _dismiss_spending_limit(self):  # 消费限制弹窗：首次进店会弹出年龄选择，选「20岁以上（无限制）」后确认关闭。
        confirm = self.wait_feature("cashshop_spending_limit_confirm", time_out=3, raise_if_not_found=False)  # 等待弹窗的确认按钮特征出现。
        if confirm is None:  # 未弹出则跳过。
            return  # 结束弹窗处理。
        self.click_box(self.get_box_by_name("box_cashshop_limit_option3"), after_sleep=1)  # 选中「20岁以上」选项。
        self.click_box(confirm, after_sleep=1)  # 点击确认按钮提交并关闭弹窗。

    def _switch_nav(self, screen_name, feature_name):  # 幂等切换左侧导航到目标礼包页。
        if self.is_screen(screen_name):  # 已在目标页：页签处于高亮态、模板匹配不到，直接跳过点击。
            self.log_info(f"已在{screen_name}，跳过导航点击。")  # 记录跳过原因。
            return  # 结束切换。
        nav_box = self.get_box_by_name("box_cash_shop_nav_bar")  # 获取导航栏标注区域。
        self.wait_click_feature(feature_name, box=nav_box, time_out=10, raise_if_not_found=True, after_sleep=1)  # 在导航栏内查找并点击目标导航项。
        self.assert_screen(screen_name, time_out=10)  # 断言已进入目标页，超时抛带界面上下文的异常。

    def _click_free_pack(self, label, box, verify):
        self._submitted_packs.add(label)
        self._pack_issues[label] = "待核实"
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
        """同一帧核对选中页签、第一行余量、免费价格和售罄标签。"""
        if not self.is_screen("cash_shop_limited_time_page") or not self._active_tab(tab_bar, self._STEPUP_TAB):
            return None, None
        scale = self._ref_scale()
        if scale <= 0:
            return None, None
        # 2560×1440 的原始标注帧中，余量在价格上方，售罄标记在同一卡片中央。
        above = round(120 * scale)
        region = Box(price.x, price.y - above, price.width, price.height + above)
        texts = self._ocr_region_upscaled(region)
        amounts = [t for t in texts if t.y + t.height / 2 >= price.y]
        if len(amounts) != 1 or amounts[0].confidence < 0.9:
            return None, None
        target = amounts[0]
        if not re.fullmatch(r"免费|免費|無料|Free", target.name, re.IGNORECASE):
            return None, None
        counts = "".join(t.name for t in texts if t.y + t.height / 2 < price.y and t.confidence >= 0.9)
        remaining = re.findall(r"(\d+)\s*/\s*(\d+)", counts)
        marker = Box(price.x - 290 * scale, price.y - 66 * scale, 227 * scale, 129 * scale)
        sold = self.find_one("cash_shop_free_package_sold_out", box=marker) is not None
        if remaining == [("0", "1")] and sold:
            return "sold", None
        if remaining == [("1", "1")] and not sold and self.is_feature_enabled(target, colorfulness_thresh=0.3):
            return "free", target
        return None, None

    def _do_stepup_pack(self):  # STEP UP 免费礼包：限时礼包页 → STEP UP 页签 → 免费按钮。
        self._switch_nav("cash_shop_limited_time_page", "cash_shop_nav_limited_time_package")  # 切到限时礼包页（已在则跳过点击）。
        tab_bar = self.get_box_by_name("box_cash_shop_tab_bars")  # 获取页签栏标注区域。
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
        else:
            self._pack_issues[self._STEPUP_LABEL] = "待核实"
            self.log_warning("未确认 STEP UP 免费礼包状态，跳过。")
            return
        self.mark_done("cash_shop_stepup", "day")  # 标记 STEP UP 本日已完成。

    def _ordinary_sold(self):
        return (self.wait_feature("cash_shop_free_package_sold_out", time_out=5, raise_if_not_found=False) is not None
                and self.is_screen("cash_shop_ordinary_page"))

    def _do_ordinary_packs(self):  # 每日/每周/每月免费礼包：普通礼包页 → 逐页签领取。
        self._switch_nav("cash_shop_ordinary_page", "cash_shop_nav_ordinary_package")  # 切到普通礼包页（已在则跳过点击）。
        tab_bar = self.get_box_by_name("box_cash_shop_tab_bars")  # 获取页签栏标注区域。
        for keyword, done_key, period in self._ORDINARY_TABS:  # 依次处理每日/每周/每月页签。
            label = f"{keyword}免费礼包"
            if label in self._submitted_packs or self.is_done(done_key, period):
                continue
            pattern = re.compile(keyword, re.IGNORECASE)
            tab = self.wait_click_ocr(box=tab_bar, match=pattern, time_out=10, raise_if_not_found=False, after_sleep=1)
            if tab is None:  # 当前页签不存在。
                self._pack_issues.setdefault(label, "执行失败")
                self.log_warning(f"未找到{keyword}页签，跳过。")  # 记录跳过原因。
                continue  # 处理下一个页签。
            sold_out = self.wait_feature("cash_shop_free_package_sold_out", time_out=5, raise_if_not_found=False)  # 判断免费礼包是否售罄。
            if sold_out is None:  # 未售罄，可购买。
                buy_box = self.get_box_by_name("cash_shop_free_package_sold_out")  # 获取售罄标签标注区域作为购买按钮位置。
                try:
                    if not self._click_free_pack(label, buy_box, self._ordinary_sold):
                        return  # 未确认落点时不能在同一位置继续领取。
                except WaitFailedException as exc:
                    self.log_warning(f"{label}领取待核实（当前界面 {self.current_screen()}）：{exc}")
                    return
            else:  # 已售罄。
                self._pack_issues.pop(label, None)
                self.log_info(f"{keyword}免费礼包已售罄，跳过。")  # 记录跳过原因。
            self.mark_done(done_key, period)  # 标记当前页签本周期已完成。

    # ---- 合并子流程（re-entrant，由 try_step 包裹）----

    def _has_pending_packs(self):  # 是否存在本周期尚未领取的免费礼包。
        return any(  # 任一礼包未完成即返回 True。
            not self.is_done(key, period)  # 该礼包本周期未完成。
            for key, period in self.done_keys.items()  # 遍历全部完成状态项。
        )

    def _combined_step(self):  # 合并子流程：一次进店→清消费限制弹窗→STEP UP→普通礼包→统一退出。
        stepup = self._STEPUP_LABEL not in self._submitted_packs and not self.is_done("cash_shop_stepup", "day")
        ordinary = any(f"{tab}免费礼包" not in self._submitted_packs and not self.is_done(key, period)
                       for tab, key, period in self._ORDINARY_TABS)
        if not stepup and not ordinary:
            return  # 恢复时已在大厅，所有礼包都已提交或完成。
        self._enter_cash_shop()  # 进入付费商店。
        self._dismiss_spending_limit()  # 关掉进店时可能弹出的消费限制弹窗，否则后续点击被遮罩吞掉。
        # 重入时重新检查未执行的项目，保留已点击但结果未核实的记录。
        self._pack_issues = {k: v for k, v in self._pack_issues.items() if k in self._submitted_packs}
        if stepup:
            try:  # 单流程失败不中断整体。
                self._do_stepup_pack()  # 领取 STEP UP 免费礼包。
            except WaitFailedException as e:  # STEP UP 领取失败。
                if self._STEPUP_LABEL in self._submitted_packs:
                    raise  # 交由外层恢复，避免在遮罩上切页。
                self._pack_issues.setdefault(self._STEPUP_LABEL, "执行失败")
                self.log_warning(f"STEP UP 免费礼包领取失败，跳过（当前界面 {self.current_screen()}）：{e}")  # 记录失败现场并继续后续礼包。
        if ordinary:
            try:
                self._do_ordinary_packs()
            except WaitFailedException as e:
                self._pack_issues["普通免费礼包"] = "执行失败"
                self.log_warning(f"每日/每周/每月免费礼包领取失败，跳过（当前界面 {self.current_screen()}）：{e}")
        self._exit_to_lobby()  # 统一退出回大厅。

    # ---- run 入口 ----

    def run(self):  # 任务执行入口，一次进店连续领取全部免费礼包。
        self._pack_issues.clear()
        self._submitted_packs.clear()
        self.log_info("付费商店任务开始。")  # 记录任务开始。
        if not self.ensure_screen("lobby", raise_on_fail=False):  # 启动后就位游戏大厅（幂等闸门：含冷启动引导与弹窗清理），失败则中止。
            if self._has_pending_packs():
                self._report_result("付费商店", "执行失败")
                self.log_error("未能进入游戏大厅，中止付费商店任务。")
            return  # 结束本次执行。
        if not self._has_pending_packs():  # 全部免费礼包本周期已完成。
            self.log_info("付费商店免费礼包均已完成，跳过。")  # 记录跳过。
            return  # 结束本次执行。
        success = self.try_step(self._combined_step, name="付费商店", raise_on_fail=False)
        for label, result in self._pack_issues.items():
            self._report_result(label, result)
        if success and not self._pack_issues:
            self.log_info("付费商店任务完成。")
