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
from src.ui.i18n import task_label, tr


class DailyTask(NikkeBaseTask):
    DAILY_SETTINGS_BUTTON_KEY = "点击前往日常任务设置"
    SUB_TASKS = (
        (HarvestTask, "收获"),
        (OutpostDefenseTask, "歼灭"),
        (CashShopTask, "付费商店"),
        (ShopTask, "商店"),
        (RecruitTask, "招募"),
        (OutpostTask, "前哨基地"),
        (ArkTask, "方舟"),
        (RaidTask, "Raid"),
        (EventTask, "活动"),
    )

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
                self._report_result(label, "未完成")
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
            self._report_result(label, "未完成")
        return None

    def run(self):
        self.last_issues = ()
        self.log_info("日常开始。")
        if not self.ensure_screen("lobby", raise_on_fail=False):
            self.last_issues = ("进入大厅",)
            self.log_error("未能进入游戏大厅，中止日常任务。")
            return
        try:
            with self._collect_issues() as issues:
                self._run_daily()
        finally:
            self.info.pop("当前步骤", None)
        self.last_issues = tuple(issues)
        if issues:
            detail = tr("、").join(tr("{label}（{status}）", label=task_label(label), status=tr(status))
                                 for label, status in issues.items())
            self.log_info(tr("日常已结束，{detail}。", detail=detail), notify=True)
        else:
            self.log_info(tr("日常完成。"), notify=True)

    def _run_daily(self):
        if self.config.get("收获"):
            self.info_set("当前步骤", "收获")
            harvest = self.get_task_by_class(HarvestTask)
            if harvest is not None:
                harvest.run_harvest()
        for task_class, key in self.SUB_TASKS[1:]:
            if self.config.get(key):
                self.info_set("当前步骤", key)
                self.run_task_by_class(task_class)
        if self.config.get("方舟"):
            ark = self.get_task_by_class(ArkTask)
            if ark is not None:
                message = ark.failed_towers_message()
                if message:
                    self.log_info(message, notify=True)
        self.info_set("当前步骤", "领取任务奖励")
        if not self.try_step(self._daily_end_flow, name="日常收尾", raise_on_fail=False):
            self.log_warning("日常收尾流程失败，已跳过。")
        if self.config.get("收获"):
            harvest = self.get_task_by_class(HarvestTask)
            if harvest is not None:
                self.info_set("当前步骤", "PASS")
                harvest.run_pass()
