import re

from ok import og
from ok.task.exceptions import (
    TaskDisabledException,
    WaitFailedException,
)

from src.tasks.ArkTask import ArkTask
from src.tasks.CashShopTask import CashShopTask
from src.tasks.EventTask import EventTask
from src.tasks.HarvestTask import HarvestTask
from src.tasks.NikkeBaseTask import NikkeBaseTask
from src.tasks.OutpostDefenseTask import OutpostDefenseTask
from src.tasks.OutpostTask import OutpostTask
from src.tasks.RaidTask import RaidTask
from src.tasks.RecruitTask import RecruitTask
from src.tasks.ShopTask import ShopTask


class DailyTask(NikkeBaseTask):
    DAILY_SETTINGS_BUTTON_KEY = "点击前往日常任务设置"
    _MISSION_TABS = (
        (re.compile(r"WEEKLY\s*MISSION", re.IGNORECASE), "box_mission_weekly_badge", "每周任务奖励"),
        (re.compile(r"MAIN\s*MISSION", re.IGNORECASE), "box_mission_msq_badge", "主线任务奖励"),
        (re.compile(r"CHALLENGE", re.IGNORECASE), "box_mission_achievement_badge", "成就奖励"),
    )
    _CLAIM_MAX_CLICKS = 20
    _RED_DOT_TEMPLATE = 'assets/template/common/badge.png'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "日常"
        self.description = "按日常任务设置进行自动化操作。"
        self.default_config.update({
            "收获": True,
            "歼灭": True,
            "付费商店": True,
            "商店": True,
            "招募": False,
            "前哨基地": True,
            "方舟": True,
            "Raid": True,
            "活动": False,
        })
        self.config_description.update({
            "收获": "是否执行收获（友情点、邮箱、PASS）。",
            "歼灭": "是否执行前哨基地歼灭。",
            "付费商店": "是否执行付费商店免费礼包领取（STEP UP/每日/每周/每月）。",
            "商店": "是否执行商店购买（普通/竞技场/废铁）。",
            "招募": "是否执行招募（活动免费/友情点/折扣普通招募）。",
            "前哨基地": "是否执行前哨基地（派遣/咨询）。",
            "方舟": "是否执行方舟（企业塔/模拟室/拦截战/竞技场）。",
            "Raid": "是否执行限时挑战活动（协同作战/个人突袭）。",
            "活动": "是否执行限时活动（签到/剧情/挑战/任务）。",
        })
        self.config_type.update({
            self.DAILY_SETTINGS_BUTTON_KEY: {
                "type": "button",
                "text": "前往日常设置",
                "callback": self.open_daily_settings,
            },
        })

    def open_daily_settings(self):
        from src.ui.DailyTab import DailyTab
        mw = getattr(og, 'main_window', None)
        if mw is None:
            return
        for index in range(mw.stackedWidget.count()):
            tab = mw.stackedWidget.widget(index)
            if isinstance(tab, DailyTab):
                mw.switchTo(tab)
                return

    def _daily_end_flow(self):
        self.ensure_screen("lobby")
        self.wait_click_feature("mission", time_out=10, raise_if_not_found=True, after_sleep=1)
        self._wait_mission_popup(time_out=10)
        self._claim_box_missions()
        self._wait_mission_popup(time_out=5, attempts=2)
        self._close_mission_popup()

    def _wait_mission_popup(self, time_out=10, attempts=1):
        for attempt in range(attempts):
            if self.wait_feature("mission_page", time_out=time_out, raise_if_not_found=False):
                return
            if attempt + 1 < attempts:
                self.dismiss_all_popups(wait_for_popup=False, time_out=time_out)
        self.log_warning(f"任务弹窗未出现（当前界面：{self.current_screen()}）")
        raise WaitFailedException("任务弹窗未出现")

    def _close_mission_popup(self, time_out=10, raise_on_fail=True):
        if self.wait_click_feature("mission_page_close", time_out=time_out,
                                   raise_if_not_found=raise_on_fail, after_sleep=1):
            return True
        self.log_warning("未能关闭任务弹窗。")
        return False

    def _recover_to_lobby(self, time_out=30):
        try:
            self.next_frame()
            self.dismiss_all_popups(wait_for_popup=False, time_out=10)
            if self.find_one("mission_page") is not None:
                if not self._close_mission_popup(time_out=5, raise_on_fail=False):
                    self.log_warning("任务弹窗未能关闭，放弃恢复。")
                    return False
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"recover mission popup failed: {e}")
        return super()._recover_to_lobby(time_out=time_out)

    def _claim_box_missions(self):
        claim_box = self.get_box_by_name("box_mission_claim")
        self._claim_current_tab(claim_box)
        visited = set()
        while label := self._switch_to_tab_with_red_dot(visited):
            self.dismiss_all_popups(wait_for_popup=False, time_out=5)
            self._claim_current_tab(claim_box, label)

    def _claim_current_tab(self, claim_box, label="每日任务奖励"):
        for clicks in range(self._CLAIM_MAX_CLICKS + 1):
            if not self._claim_ready(claim_box):
                self._resolve_issue(label)
                return
            if clicks == self._CLAIM_MAX_CLICKS:
                self.log_warning(f"{label}点击达到上限，仍显示可领。")
                self._report_result(label, "待核实")
                return
            self.click_box(claim_box, after_sleep=1)

    def _claim_ready(self, claim_box, time_out=5, settle_time=1.5):
        return bool(self.wait_until(
            lambda: self.is_feature_enabled(claim_box),
            time_out=time_out,
            settle_time=settle_time,
            pre_action=lambda: self.dismiss_all_popups(wait_for_popup=False, time_out=1),
            raise_if_not_found=False))

    def _switch_to_tab_with_red_dot(self, visited):
        for keyword, badge, label in self._MISSION_TABS:
            if badge in visited:
                continue
            red_dot = self.find_red_dot(badge, template_path=self._RED_DOT_TEMPLATE)
            if red_dot is None:
                continue
            self.click_box(red_dot, after_sleep=1)
            visited.add(badge)
            subtitle = self.get_box_by_name("box_mission_subtitle")
            if self.wait_ocr(match=keyword, box=subtitle, time_out=5, raise_if_not_found=False):
                return label
            self.log_warning(f"切换到{label}后副标题未确认，跳过该页。")
            self._report_result(label, "待核实")
        return None

    def run(self):  # 父任务执行入口，按顺序编排子流程。
        self.log_info("日常开始。")
        if not self.ensure_screen("lobby", raise_on_fail=False):
            self.log_error("未能进入游戏大厅，中止日常任务。")
            return
        with self._collect_issues() as issues:
            self._run_daily()
        if issues:
            detail = "、".join(f"{label}（{status}）" for label, status in issues.items())
            self.log_info(f"日常结束，请检查 {detail}。", notify=True)
        else:
            self.log_info("日常完成。", notify=True)

    def _run_daily(self):
        if self.config.get("收获"):  # 只有开关开启时才执行收获。
            harvest = self.get_task_by_class(HarvestTask)  # 获取收获子任务实例。
            if harvest is not None:  # 子任务已注册。
                harvest.run_harvest()  # 运行收获流程；PASS 流程排在收尾之后单独运行。
        if self.config.get("歼灭"):  # 只有开关开启时才执行歼灭。
            self.run_task_by_class(OutpostDefenseTask)  # 运行歼灭子任务，子任务读取自己的配置。
        if self.config.get("付费商店"):  # 只有开关开启时才执行付费商店。
            self.run_task_by_class(CashShopTask)  # 运行付费商店子任务，子任务读取自己的配置。
        if self.config.get("商店"):  # 只有开关开启时才执行商店。
            self.run_task_by_class(ShopTask)  # 运行商店子任务，子任务读取自己的配置。
        if self.config.get("招募"):  # 只有开关开启时才执行招募。
            self.run_task_by_class(RecruitTask)  # 运行招募子任务，子任务读取自己的配置。
        if self.config.get("前哨基地"):  # 只有开关开启时才执行前哨基地。
            self.run_task_by_class(OutpostTask)  # 运行前哨基地子任务（派遣/咨询），子任务读取自己的配置。
        if self.config.get("方舟"):  # 只有开关开启时才执行方舟。
            self.run_task_by_class(ArkTask)  # 运行方舟子任务，子任务读取自己的配置。
        if self.config.get("Raid"):  # 只有开关开启时才执行讨伐。
            self.run_task_by_class(RaidTask)  # 运行讨伐子任务，子任务读取自己的配置。
        if self.config.get("活动"):  # 只有开关开启时才执行活动。
            self.run_task_by_class(EventTask)  # 运行活动子任务，子任务读取自己的配置。
        # 后续新增子流程时，在此追加相同的开关判断和 run_task_by_class 调用即可。
        if self.config.get("方舟"):  # 只有开启方舟子流程才需要检查失败塔提醒。
            ark = self.get_task_by_class(ArkTask)  # 获取方舟子任务实例。
            if ark is not None:  # 子任务已注册。
                message = ark.failed_towers_message()  # 读取本次运行的战斗失败塔记录。
                if message:  # 存在战斗失败的塔。
                    self.log_info(message, notify=True)  # 在所有日常子任务执行完成后统一提醒。
        if not self.try_step(self._daily_end_flow, name="日常收尾", raise_on_fail=False):  # 收尾流程失败不回滚已完成的子任务，恢复重试耗尽后记录并跳过。
            self.log_warning("日常收尾流程失败，已跳过。")  # 记录收尾结果，便于排查。
        if self.config.get("收获"):  # PASS 流程在收获子任务内，只有开关开启时才执行。
            harvest = self.get_task_by_class(HarvestTask)  # 获取收获子任务实例。
            if harvest is not None:  # 子任务已注册。
                harvest.run_pass()  # 运行 PASS 流程，须排在收尾之后。
