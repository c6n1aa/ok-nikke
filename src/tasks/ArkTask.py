import re
import time
from dataclasses import dataclass, field

import cv2
from ok import og
from ok.task.exceptions import (
    TaskDisabledException,
    WaitFailedException,
)

from src import event_calendar
from src.event_calendar import WindowState
from src.tasks.NikkeBaseTask import NikkeBaseTask
from src.ui.i18n import tr

_TOWER_NAMES = {
    1: "极乐净土",
    2: "米西利斯",
    3: "泰特拉",
    4: "朝圣者/超标准",
}

_OPEN_PATTERN = re.compile(r"OPEN", re.IGNORECASE)
_ROOKIE_ARENA_CP_RATIO = 0.846
_ROOKIE_ARENA_MAX_REFRESH = 10

_CHAMPION_BAR_HUE_RED = (0, 26)
_CHAMPION_BAR_HUE_BLUE = (95, 135)

_CARENA_CHEER_TYPE_PREFIX = "ArenaChampionBetting"
_CARENA_CHEER_ENTRIES = (
    ("carena_promotion", "box_carena_promotion_enter"),
    ("carena_champion", "box_carena_champion_enter"),
)
_CARENA_CHEER_CHAMPION_ROUNDS = ("8", "4", "2")
_CARENA_CHEER_BUTTON_TEXT_BOX = (0.42, 0.84, 0.58, 0.94)
_CARENA_RESULT_PROMPT_BOX = (1 / 3, 0.6, 2 / 3, 0.84)

_ANOMALY_BOSSES = ["克拉肯", "镜像容器", "茵迪维利亚", "过激派", "死神"]
_ANOMALY_TEAM_OPTIONS = ["1", "2", "3", "4", "5"]
_ANOMALY_BOSS_MAX_SWITCH = 10
_ANOMALY_NEXT_HEXAGON = (0.593, 0.405)
_ANOMALY_TEAM_MAX_ACTIVATE = 5

_SEASON_END_PATTERN = re.compile(r"赛季已结束", re.IGNORECASE)
_SEASON_END_BANNER_BOX = (0.36, 0.43, 0.64, 0.57)

_ROOKIE_CP_ENCOUNTER_PAIRS = (
    ("box_rookie_arena_o1_cp", "box_rookie_arena_o1_free_encounter"),
    ("box_rookie_arena_o2_cp", "box_rookie_arena_o2_free_encounter"),
    ("box_rookie_arena_o3_cp", "box_rookie_arena_o3_free_encounter"),
)


@dataclass(frozen=True)
class _RookieOpponent:
    slot: int
    player: int | None = None
    opponent: int | None = None

    @property
    def encounter(self):
        return _ROOKIE_CP_ENCOUNTER_PAIRS[self.slot - 1][1]


@dataclass
class _RookieRun:
    defeated_cp: set[int] = field(default_factory=set)
    refresh_reason: str = ""
    refreshes: int = 0
    pending: bool = False


class ArkTask(NikkeBaseTask):
    done_keys = {"tribe_tower": "day", "simulation": "day", "interception": "day", "rookie_arena": "day",
                 "special_arena": "day", "ranking_reward": "day", "champion_arena": "day"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "方舟"
        self.description = "执行企业塔/模拟室/拦截战/竞技场相关任务"
        self.failed_towers = []
        self.default_config.update({
            "企业塔": True,
            "关闭自动爬塔": False,
            "模拟室": True,
            "拦截战": False,
            "异常拦截战": True,
            "只进行快速战斗": True,
            "BOSS选择": "克拉肯",
            "异常拦截队伍配置": False,
            "克拉肯": "1",
            "镜像容器": "2",
            "茵迪维利亚": "3",
            "过激派": "4",
            "死神": "5",
            "新人竞技场": True,
            "对手选择策略": True,
            "特殊竞技场": True,
            "冠军竞技场": True,
            "收取排名奖励": True,
        })
        self.config_description.update({
            "企业塔": "是否执行企业塔(无限之塔)子流程",
            "关闭自动爬塔": "进入战斗后自动撤退，适合只完成日常任务而不需要爬塔的指挥官",
            "模拟室": "使用立即完成-快速模拟，通关模拟室流程",
            "拦截战": "进行特殊拦截战(与异常拦截战互斥，不可同时开启)",
            "异常拦截战": "使用快速战斗进行异常个体拦截战扫荡(与拦截战互斥，不可同时开启)",
            "只进行快速战斗": "开启后<b>只进行每周快速战斗</b>，不可进行快速战斗时跳过拦截战任务流程"
                         "(建议每周手动打一次，后续使用快速战斗进行扫荡)<br/>关闭后<b>当快速战斗不可用时</b>，将进行<b>普通自动战斗</b>",
            "BOSS选择": "选择异常个体",
            "异常拦截队伍配置": "异常个体对应队伍选择，关闭则固定使用队伍1",
            "克拉肯": "异常个体「克拉肯」使用的队伍",
            "镜像容器": "异常个体「镜像容器」使用的队伍",
            "茵迪维利亚": "异常个体「茵迪维利亚」使用的队伍",
            "过激派": "异常个体「过激派」使用的队伍",
            "死神": "异常个体「死神」使用的队伍",
            "新人竞技场": "使用每天5次的免费战斗(启用此功能请先配置好队伍)",
            "对手选择策略": "优先选择稳定战力压制的对手(<b>己方战力 * 0.846 > 对手战力</b>)；关闭则固定选择最下面的对手",
            "特殊竞技场": "收取特殊竞技场累计奖励",
            "冠军竞技场": "冠军竞技场自动应援",
            "收取排名奖励": "进入排名界面领取排名奖励",
        })
        self.config_type.update({
            "企业塔": {
                "sub_configs": {
                    True: ["关闭自动爬塔"],
                    False: [],
                },
            },
            "异常拦截战": {
                "sub_configs": {
                    True: ["只进行快速战斗", "BOSS选择", "异常拦截队伍配置"],
                    False: [],
                },
            },
            "异常拦截队伍配置": {
                "sub_configs": {
                    True: list(_ANOMALY_BOSSES),
                    False: [],
                },
            },
            "BOSS选择": {
                "type": "drop_down",
                "options": list(_ANOMALY_BOSSES),
            },
            **{boss: {
                "type": "drop_down",
                "options": list(_ANOMALY_TEAM_OPTIONS),
            } for boss in _ANOMALY_BOSSES},
            "新人竞技场": {
                "sub_configs": {
                    True: ["对手选择策略"],
                    False: [],
                },
            },
        })

    def _enabled_completion(self) -> list[bool]:
        options = (("企业塔", "tribe_tower"), ("模拟室", "simulation"), ("新人竞技场", "rookie_arena"),
                   ("特殊竞技场", "special_arena"), ("冠军竞技场", "champion_arena"), ("收取排名奖励", "ranking_reward"))
        checks = [self.is_done(key, self.done_keys[key]) for option, key in options if self.config.get(option)]
        if bool(self.config.get("拦截战")) != bool(self.config.get("异常拦截战")):
            checks.append(self.is_done("interception", self.done_keys["interception"]))
        return checks

    def is_completed(self) -> bool:
        checks = self._enabled_completion()
        return bool(checks) and all(checks)

    def run(self):
        self.log_info("方舟任务开始")
        self.failed_towers = []
        if self.config.get("拦截战") and self.config.get("异常拦截战"):
            self.log_warning("拦截战与异常拦截战不可同时开启，跳过拦截战子流程")
        checks = self._enabled_completion()
        if not checks or all(checks):
            self.log_info("方舟已启用的项目均已完成，跳过" if checks else "方舟无可执行项目，跳过")
            if not self.is_screen("lobby"):
                self.ensure_screen("lobby", raise_on_fail=False)
            return
        if (checks.count(False) == 1 and self.config.get("冠军竞技场") and not self.is_done("champion_arena")
                and self._skip_closed_cheer()):
            if not self.is_screen("lobby"):
                self.ensure_screen("lobby", raise_on_fail=False)
            return
        if not self.try_step(self._nav_to_ark, name="进入方舟", raise_on_fail=False):
            self.log_error("未能进入方舟界面，中止方舟任务")
            return
        self._do_tribe_tower()
        self._do_simulation()
        self._do_interception()
        self._do_rookie_arena()
        self._do_special_arena()
        self._do_champion_arena_cheer()
        self._do_ranking_reward()
        self._exit_to_lobby()

    def _nav_to_ark(self):
        self.ensure_screen("ark", click_feature="ark", wait_confirm=10, after_sleep=1)

    def _do_tribe_tower(self):
        if not self.config.get("企业塔"):
            self.log_info("企业塔未开启，跳过")
            return
        if self.is_done("tribe_tower", "day"):
            self.log_info("今日企业塔已完成，跳过")
            return
        success = self.try_step(
            lambda: self._do_tribe_tower_flow(),
            name="企业塔",
            raise_on_fail=False,
        )
        if not success:
            self.log_warning("企业塔流程多次失败，跳过")
            return
        self.mark_done("tribe_tower", "day")
        if not self._under_daily():
            self.notify_failed_towers()
        self.log_info("企业塔任务完成")

    def _do_simulation(self):
        if not self.config.get("模拟室"):
            self.log_info("模拟室未开启，跳过")
            return
        if self.is_done("simulation", "day"):
            self.log_info("今日模拟室已完成，跳过")
            return
        success = self.try_step(
            lambda: self._do_simulation_flow(),
            name="模拟室",
            raise_on_fail=False,
        )
        if not success:
            self.log_warning("模拟室流程多次失败，跳过")
            return
        self.mark_done("simulation", "day")
        self.log_info("模拟室任务完成")

    def _do_simulation_flow(self):
        self._nav_to_ark()
        self.transition("simulation_room", click=self._enter_simulation_room, wait_confirm=10, time_out=30)
        red_dot = self.find_red_dot("box_simulation_badge")
        if red_dot is None:
            self._exit_simulation_to_ark()
            return
        self.click_box(red_dot, after_sleep=1)
        if self.find_one("simulation_level5") is None:
            self.wait_click_feature("simulation_level5", raise_if_not_found=True, after_sleep=1)
        self.click_box("box_simulation_region_selector", raise_if_not_found=True, after_sleep=1)
        switch_box = self.get_box_by_name("box_simulation_quick_complete")
        if switch_box is not None and not self.is_feature_enabled(switch_box):
            self.click_box(switch_box, after_sleep=1)
        quick_battle = self.find_one("simulation_quick_battle")
        if quick_battle is None:
            self._exit_simulation_to_ark()
            return
        self.click_box(quick_battle, after_sleep=1)
        self.wait_click_feature("simulation_quick_battle_finishi", box="box_sim_quick_battle_finishi", raise_if_not_found=True, after_sleep=1)
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)
        self._exit_simulation_to_ark()

    def _exit_simulation_to_ark(self):
        self.assert_screen("simulation_room", time_out=10)
        self._back_through_screens("ark")

    def _enter_simulation_room(self):
        entry = self.find_one("ark_simulation_room")
        if entry is not None:
            self.click_box(entry, after_sleep=2)
        self._close_simulation_overclock_popup()

    def _close_simulation_overclock_popup(self):
        close = self.find_one("simulation_overclock_update_close")
        if close is None:
            return False
        self.click_box(close, after_sleep=1)
        self.log_info("已关闭模拟室超频更新弹窗")
        return True

    def _do_interception(self):
        common = self.config.get("拦截战")
        anomaly = self.config.get("异常拦截战")
        if common and anomaly:
            return
        if not common and not anomaly:
            self.log_info("拦截战未开启，跳过")
            return
        if self.is_done("interception", "day"):
            self.log_info("今日拦截战已完成，跳过")
            return
        completed = False

        def attempt():
            nonlocal completed
            completed = self._do_interception_flow()

        if not self.try_step(attempt, name="拦截战", raise_on_fail=False):
            self.log_warning("拦截战流程多次失败，跳过")
            return
        if not completed:
            self._report_result("拦截战", "未完成")
            self.log_info("异常拦截战暂时无法快速战斗，请先手动挑战一次，再重新运行方舟任务。")
            return
        self._resolve_issue("拦截战")
        self.mark_done("interception", "day")
        self.log_info("拦截战任务完成")

    def _do_interception_flow(self) -> bool:
        self._nav_to_ark()
        self.wait_click_feature("ark_interception", raise_if_not_found=True, after_sleep=2)
        if not self.wait_until(
                lambda: self.is_screen("interception_page") or self.is_screen("anomaly_interception_page"),
                time_out=15, settle_time=2):
            raise WaitFailedException("点击拦截战入口后未进入拦截战界面或异常个体拦截战界面")
        if self.config.get("拦截战"):
            self._do_common_interception()
            return True
        return self._do_anomaly_interception()

    def _do_common_interception(self):
        if not self.is_screen("interception_page"):
            self.assert_screen("anomaly_interception_page")
            self.transition("interception_page", click_feature="common_interception_disable", wait_confirm=10, after_sleep=1)
        self.transition("common_interception_page", box="box_common_interception_entry", wait_confirm=10, after_sleep=1)
        while True:
            quick = self.get_box_by_name("box_common_interception_quick_battle_feature")
            if quick is not None and self.is_feature_enabled(quick):
                self.click_box(quick, after_sleep=2)
                self._wait_interception_battle("common_interception_page")
                continue
            start = self.get_box_by_name("box_common_interception_start_battle_feature")
            if start is None or not self.is_feature_enabled(start):
                self.log_info("通用拦截战快速战斗与普通战斗均不可用，结束")
                break
            self.click_box(start, after_sleep=10)
            self._wait_interception_battle("common_interception_page")
        self._back_through_screens("interception_page", "ark")

    def _do_anomaly_interception(self) -> bool:
        if not self.is_screen("anomaly_interception_page"):
            self.assert_screen("interception_page")
            self.transition("anomaly_interception_page", click_feature="anomaly_interception_disable", wait_confirm=10, after_sleep=1)
        enter = self.get_box_by_name("box_anomaly_interception_battle_enter")
        if enter is None or not self.wait_until(lambda: self.is_feature_enabled(enter), time_out=8, settle_time=1.5):
            self.log_info("异常个体拦截战不可进入（未解锁或次数用尽），结束")
            self._back_through_screens("ark")
            return True
        self._match_anomaly_boss()
        self.transition("anomaly_interception_team_select_page", box="box_anomaly_interception_battle_enter", wait_confirm=10, after_sleep=1)
        quick_only = self.config.get("只进行快速战斗")
        quick_done = False
        while True:
            quick = self.get_box_by_name("box_anomaly_interception_quick_battle_feature")
            if quick is not None and self.is_feature_enabled(quick):
                self._select_anomaly_team_if_configured()
                self.click_box(quick, after_sleep=2)
                self.wait_feature("custom_quick_battle_page", vertical_variance=0.03, time_out=10, raise_if_not_found=True)
                max_btn = self.find_one("custom_quick_battle_max", vertical_variance=0.03, threshold=0.75)
                if max_btn is not None:
                    self.click_box(max_btn, after_sleep=1)
                self.click_box("box_custom_quick_battle_start", after_sleep=1)
                self._wait_interception_battle("anomaly_interception_team_select_page")
                quick_done = True
                continue
            if quick_only:
                break
            start = self.get_box_by_name("box_anomaly_interception_start_battle_feature")
            if start is None or not self.is_feature_enabled(start):
                self.log_info("异常个体拦截战普通战斗不可用，结束")
                break
            self._select_anomaly_team_if_configured()
            self.click_box(start, after_sleep=10)
            self._wait_interception_battle("anomaly_interception_team_select_page")
        self._back_through_screens("anomaly_interception_page", "ark")
        return not quick_only or quick_done

    def _match_anomaly_boss(self):
        boss = self.config.get("BOSS选择")
        pattern = re.compile(re.escape(boss), re.IGNORECASE)
        if self._anomaly_boss_matches(pattern):
            return
        for _ in range(_ANOMALY_BOSS_MAX_SWITCH):
            self.assert_screen("anomaly_interception_page")
            self.click_relative(*_ANOMALY_NEXT_HEXAGON, hcenter=True, after_sleep=1)
            if self._anomaly_boss_matches(pattern):
                return
        raise WaitFailedException(f"切换异常个体达到上限，未匹配到 BOSS：{boss}")

    def _anomaly_boss_matches(self, pattern):
        object_box = self.get_box_by_name("box_anomaly_interception_object")
        return object_box is not None and bool(self.ocr(box=object_box, match=pattern))

    def _select_anomaly_team_if_configured(self):
        if not self.config.get("异常拦截队伍配置"):
            return
        team = self.config.get(self.config.get("BOSS选择"))
        team_name = f"box_anomaly_interception_team{team}"
        team_box = self.get_box_by_name(team_name)
        if team_box is None:
            raise WaitFailedException(f"缺少区域特征: {team_name}")
        for _ in range(_ANOMALY_TEAM_MAX_ACTIVATE):
            if self.is_feature_enabled(team_box):
                return
            self.click_box(team_box, after_sleep=1)
        raise WaitFailedException(f"队伍{team}激活失败: {team_name}")

    def _wait_interception_battle(self, return_screen):
        result, confirm_box = self.wait_battle_finish(time_out=240)
        if result is None:
            raise WaitFailedException("等待拦截战战斗结束超时")
        if result == "failed":
            self.log_warning("拦截战战斗失败")
        self.click_box(confirm_box, after_sleep=2)
        self.assert_screen(return_screen, time_out=15)

    def _do_tribe_tower_flow(self):
        self._nav_to_ark()
        self._enter_tribe_tower()
        abandoned = False
        for index in range(1, 5):
            if index > 1:
                self.assert_screen("tribe_tower")
            handled = self._try_tower(index)
            if handled and self.config.get("关闭自动爬塔"):
                abandoned = True
                break
        if not abandoned:
            if not self.wait_click_feature("common_back", raise_if_not_found=False, after_sleep=1):
                self.log_warning("返回方舟界面失败，后续任务会自动恢复")

    def _tower_is_open(self, box_key):
        try:
            box = self.get_box_by_name(box_key)
        except ValueError:
            return False
        if box is None:
            return False
        return bool(self.ocr(box=box, match=_OPEN_PATTERN))

    def _try_tower(self, index):
        box_key = f"box_tribe_tower{index}"
        if not self._tower_is_open(box_key):
            self.log_info(f"{index}号塔未开放，跳过")
            return False
        self._enter_tower(box_key)
        self.wait_feature("tribe_tower_stage", raise_if_not_found=True)
        self.click_box("box_tower_enter", raise_if_not_found=True, after_sleep=1)
        battle_box = self.get_box_by_name("box_stage_detail_battle")
        if battle_box is None or not self.is_feature_enabled(battle_box):
            self.log_info(f"{index}号塔通关次数用尽，跳过")
            self.wait_click_feature("stage_detail_close", raise_if_not_found=True, after_sleep=1)
            self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)
            return False
        if self.config.get("关闭自动爬塔"):
            self._abandon_battle(battle_box)
        else:
            self._climb_battle(index, battle_box)
        return True

    def _enter_tribe_tower(self):
        self.transition("tribe_tower", click_feature="ark_tribe_tower", wait_confirm=10, after_sleep=1)

    def _enter_tower(self, box_key):
        try:
            box = self.get_box_by_name(box_key)
        except ValueError:
            box = None
        if box is None:
            raise WaitFailedException(f"缺少区域特征: {box_key}")
        cx = box.x + box.width // 2
        cy = box.y + box.height + int(0.1 * self.height)
        self.click(cx, cy, after_sleep=3)

    def _climb_battle(self, index, battle_btn):
        self.click_box(battle_btn, after_sleep=10)
        while True:
            result, confirm_box = self.wait_battle_finish(time_out=240)
            if result == "success":
                try:
                    next_stage = self.get_box_by_name("box_battle_finish_next_stage")
                except ValueError:
                    next_stage = None
                if next_stage is not None and self.is_feature_enabled(next_stage):
                    self.click_box(next_stage, after_sleep=10)
                    continue
                self.click_box(confirm_box, after_sleep=10)
                break
            if result == "failed":
                self.failed_towers.append(index)
                self.click_box(confirm_box, after_sleep=1)
                break
            raise WaitFailedException("等待企业塔战斗结束超时")
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)
        self.wait_feature("tribe_tower_stage", raise_if_not_found=True)
        self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)

    def _abandon_battle(self, battle_btn):
        self.click_box(battle_btn, after_sleep=10)
        pause = self.wait_feature("battle_pause", time_out=15, raise_if_not_found=True)
        self.click_box(pause, after_sleep=1)
        escape = self.wait_feature("battle_escape", raise_if_not_found=True)
        self.click_box(escape, after_sleep=1)
        failed_back = self.wait_feature("battle_finish_failed_back", time_out=15, raise_if_not_found=True)
        self.click_box(failed_back, after_sleep=1)
        self.wait_feature("tribe_tower_stage", raise_if_not_found=True)
        self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)
        self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)

    def _do_rookie_arena(self):
        if not self.config.get("新人竞技场"):
            self.log_info("新人竞技场未开启，跳过")
            return
        if self.is_done("rookie_arena", "day"):
            self.log_info("今日新人竞技场已完成，跳过")
            return
        run = _RookieRun()
        success = self.try_step(
            lambda: self._do_rookie_arena_flow(run),
            name="新人竞技场",
            raise_on_fail=False,
        )
        if not success:
            self.log_warning("新人竞技场流程多次失败，跳过")
            return
        if run.pending:
            self._report_result("新人竞技场", "未完成")
            return
        self.mark_done("rookie_arena", "day")
        self.log_info("新人竞技场任务完成")

    def _do_special_arena(self):
        if not self.config.get("特殊竞技场"):
            self.log_info("特殊竞技场未开启，跳过")
            return
        if self.is_done("special_arena", "day"):
            self.log_info("今日特殊竞技场已完成，跳过")
            return
        success = self.try_step(
            lambda: self._do_special_arena_flow(),
            name="特殊竞技场",
            raise_on_fail=False,
        )
        if not success:
            self.log_warning("特殊竞技场流程多次失败，跳过")
            return
        self.mark_done("special_arena", "day")
        self.log_info("特殊竞技场任务完成")

    def _nav_to_arena(self):
        self._nav_to_ark()
        self.transition("arena", click_feature="ark_pvp", wait_confirm=10, after_sleep=3)

    def _do_rookie_arena_flow(self, run: _RookieRun):
        self._nav_to_arena()
        hit = self._click_entry_race_closed("rookie_arena", "rookie_arena")
        if hit == "closed":
            self.log_info("新人竞技场赛季已结束，本周期视为已完成")
            self._back_through_screens("ark")
            return
        if hit is None:
            raise WaitFailedException("新人竞技场入口点击后既未进入也未提示赛季结束")
        while not run.pending and self._rookie_free_available():
            if run.refresh_reason:
                if run.refreshes >= _ROOKIE_ARENA_MAX_REFRESH:
                    self.log_warning(f"新人竞技场刷新达到 {run.refreshes} 次，仍未找到可确认的对手")
                    run.pending = True
                    break
                run.refreshes += 1
                self.log_info(f"新人竞技场{run.refresh_reason}，刷新对手（第 {run.refreshes} 次）")
                if not self._rookie_refresh_opponents():
                    self.log_warning("未确认新人竞技场列表已更新，停止挑战")
                    run.pending = True
                    break
                run.refresh_reason = ""
            target = self._rookie_arena_pick_opponent(run.defeated_cp)
            if target is None:
                self.log_warning("新人竞技场战力未能稳定识别，停止挑战")
                run.pending = True
                break
            if target == "no_match":
                run.refresh_reason = "未找到可确认的对手"
                continue
            if not self.is_feature_enabled(self._rookie_free_box(target.encounter)):
                self.log_warning(f"未确认 {target.slot} 号对手可免费挑战，停止挑战")
                run.pending = True
                break
            self._rookie_arena_fight(target, run)
        self._back_through_screens("arena", "ark")

    def _rookie_free_box(self, feature):
        try:
            encounter = self.get_box_by_name(feature)
        except ValueError:
            encounter = None
        if encounter is None:
            raise WaitFailedException(f"新人竞技场免费挑战区域缺失 {feature}")
        return encounter

    def _rookie_free_available(self):
        encounter = self._rookie_free_box(_ROOKIE_CP_ENCOUNTER_PAIRS[0][1])
        if self.wait_until(lambda: self.is_feature_enabled(encounter), time_out=5, settle_time=1):
            return True
        self.log_info("新人竞技场无剩余免费挑战")
        return False

    def _rookie_roster(self):
        frame = self.frame
        if frame is None:
            return None
        rows = []
        for y in (727, 928, 1129):
            box = self.box_of_screen_scaled(2560, 1440, 926, y, 1452, y + 111, hcenter=True)
            crop = frame[box.y:box.y + box.height, box.x:box.x + box.width]
            if not crop.size or crop.std() < 12:
                return None
            rows.append(cv2.resize(crop, (96, 20), interpolation=cv2.INTER_AREA))
        return rows

    def _rookie_refresh_opponents(self):
        before = self._rookie_roster()
        if before is None:
            return False
        self.wait_click_feature("rookie_arena_refresh", raise_if_not_found=True, after_sleep=0.5)
        previous = None

        def updated():
            nonlocal previous
            current = self._rookie_roster() if self.is_screen("rookie_arena") else None
            if current is None:
                previous = None
                return None
            changed = [cv2.absdiff(a, b).mean() > 6 for a, b in zip(before, current, strict=True)]
            ready = any(changed) if self.config.get("对手选择策略") else changed[-1]
            stable = previous is not None and all(cv2.absdiff(a, b).mean() < 3
                                                   for a, b in zip(previous, current, strict=True))
            previous = current if ready else None
            return "updated" if ready and stable else None

        return self._wait_outcome(updated, time_out=10, interval=0.3, stable=0.25) == "updated"

    def _rookie_arena_pick_opponent(self, defeated_cp: set[int]):
        """no_match 表示需要刷新对手，None 表示读数不可靠。"""
        if not self.config.get("对手选择策略"):
            return _RookieOpponent(3)

        previous_partial = last_partial = None

        def candidate():
            nonlocal previous_partial, last_partial
            previous_partial, last_partial = last_partial, None
            player = self._rookie_arena_read_cp("box_rookie_arena_player_cp")
            if player is None:
                return None
            opponents = []
            for slot, (cp_name, _) in enumerate(_ROOKIE_CP_ENCOUNTER_PAIRS, 1):
                opponent = self._rookie_arena_read_cp(cp_name)
                opponents.append(opponent)
                if opponent is not None and opponent not in defeated_cp and player * _ROOKIE_ARENA_CP_RATIO > opponent:
                    return _RookieOpponent(slot, player, opponent)
            if None not in opponents:
                return "no_match"
            if any(opponents):
                last_partial = (player, *opponents)
            return None

        result = self._wait_outcome(candidate, time_out=5, interval=0.25, stable=0.25)
        if result is None and last_partial is not None and previous_partial == last_partial:
            self.log_info(f"新人竞技场部分战力未确认，己方及三名对手读数 {last_partial}")
            return "no_match"
        return result

    def _rookie_arena_read_cp(self, feature_name):
        try:
            box = self.get_box_by_name(feature_name)
        except ValueError:
            return None
        return self._rookie_cp_value(box, 2.5)

    def _rookie_cp_value(self, box, zoom):
        if box is None:
            return None
        texts = self.ocr(box=box, frame_processor=lambda image: cv2.resize(
            image, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC))
        if not texts or len(texts) != 1:
            return None
        if texts[0].confidence < 0.90:
            self.log_debug(f"新人竞技场 {box.name} 战力置信度 {texts[0].confidence:.6f} 低于 0.90，忽略该读数")
            return None
        text = (texts[0].name or "").strip()
        return int(text) if re.fullmatch(r"[1-9][0-9]{0,8}", text) else None

    def _rookie_modal_cp(self):
        if self.find_one("rookie_arena_battle_modal") is None:
            return None
        opponent_box = self.box_of_screen_scaled(2560, 1440, 999, 584, 1179, 633, hcenter=True)
        player_box = self.box_of_screen_scaled(2560, 1440, 1422, 728, 1613, 778, hcenter=True)
        player = self._rookie_cp_value(player_box, 2)
        opponent = self._rookie_cp_value(opponent_box, 2)
        return (player, opponent) if player is not None and opponent is not None else None

    def _rookie_arena_fight(self, target: _RookieOpponent, run: _RookieRun):
        self.log_info(f"新人竞技场选择 {target.slot} 号对手")
        self.click_box(target.encounter, after_sleep=1)
        self.wait_feature("rookie_arena_battle_modal", raise_if_not_found=True)
        if target.player is not None:
            pair = self._wait_outcome(self._rookie_modal_cp, time_out=5, interval=0.25, stable=0.25)
            if pair != (target.player, target.opponent):
                self.log_warning(f"新人竞技场 {target.slot} 号战力复核未通过，列表（己方、对手）{target.player, target.opponent}，弹窗 {pair}")
                run.refresh_reason = "战力复核未通过"
                if self.find_one("rookie_arena_battle_modal") is not None:
                    close = self.box_of_screen_scaled(2560, 1440, 1578, 194, 1612, 228, hcenter=True)
                    self.click_box(close, after_sleep=0.5)
                self.wait_until(lambda: self.find_one("rookie_arena_battle_modal") is None and
                                self.is_screen("rookie_arena"), time_out=8, raise_if_not_found=True)
                return
            self.log_info(f"新人竞技场战力复核通过，己方 {target.player}，对手 {target.opponent}")
        try:
            quick_toggle = self.get_box_by_name("box_rookie_arena_quick_battle_feature")
        except ValueError:
            quick_toggle = None
        if quick_toggle is not None and not self.is_feature_enabled(quick_toggle):
            self.click_box(quick_toggle, after_sleep=1)
        self.click_box("box_rookie_arena_quick_battle", raise_if_not_found=True, after_sleep=0)
        result, confirm_box = self.wait_battle_finish(time_out=240, first_check_delay=2)
        if result is None:
            raise WaitFailedException("等待新人竞技场战斗结束超时")
        run.refreshes = 0
        if result == "failed":
            run.refresh_reason = "战斗失败"
            if target.opponent is not None:
                run.defeated_cp.add(target.opponent)
            self.log_warning(f"新人竞技场挑战 {target.slot} 号对手失败，有免费次数时刷新列表")
        self.click_box(confirm_box, after_sleep=3)
        self.assert_screen("rookie_arena", time_out=15)

    def _hit_season_end_banner(self):
        x, y, to_x, to_y = _SEASON_END_BANNER_BOX
        return bool(self.ocr(x=x, y=y, to_x=to_x, to_y=to_y, match=_SEASON_END_PATTERN))

    def _click_entry_race_closed(self, entry_feature, to_screen, time_out=12, reclick_at=5, screen_ready=2):
        self.wait_click_feature(entry_feature, raise_if_not_found=True, after_sleep=0)
        start = time.time()
        re_clicked = [False]
        ready_at = [start + screen_ready]

        def _race():
            if self._hit_season_end_banner():
                return "closed"
            if time.time() >= ready_at[0] and self.is_screen(to_screen):
                return True
            return None

        def _reclick_if_stalled():
            if not re_clicked[0] and time.time() - start > reclick_at:
                self.wait_click_feature(entry_feature, raise_if_not_found=True, after_sleep=0)
                ready_at[0] = time.time() + screen_ready
                re_clicked[0] = True

        # 赛季结束横幅短暂出现，wait_until 的默认稳定等待可能漏掉它。
        return self.wait_until(_race, time_out=time_out, pre_action=_reclick_if_stalled, settle_time=0)

    def _do_ranking_reward(self):
        if not self.config.get("收取排名奖励"):
            self.log_info("收取排名奖励未开启，跳过")
            return
        if self.is_done("ranking_reward", "day"):
            self.log_info("今日排名奖励已完成，跳过")
            return
        success = self.try_step(
            lambda: self._do_ranking_reward_flow(),
            name="收取排名奖励",
            raise_on_fail=False,
        )
        if not success:
            self.log_warning("收取排名奖励流程多次失败，跳过")
            return
        self.mark_done("ranking_reward", "day")
        self.log_info("收取排名奖励任务完成")

    def _do_ranking_reward_flow(self):
        self._nav_to_ark()
        red_dot = self.find_red_dot("box_ark_ranking_badge")
        if red_dot is None:
            return
        self.transition("ark_ranking", click_feature="ark_ranking", wait_confirm=10, after_sleep=1)
        try:
            reward_box = self.get_box_by_name("box_ark_ranking_reward_feature")
        except ValueError:
            reward_box = None
        if reward_box is None or not self.is_feature_enabled(reward_box):
            self._back_through_screens("ark")
            return
        self.click_box(reward_box, after_sleep=2)
        self.dismiss_all_popups(time_out=10)
        self._back_through_screens("ark")

    def _do_special_arena_flow(self):
        self._nav_to_arena()
        hit = self._click_entry_race_closed("special_arena", "special_arena")
        if hit == "closed":
            self.log_info("特殊竞技场赛季已结束，本周期视为已完成")
            self._back_through_screens("ark")
            return
        if hit is None:
            raise WaitFailedException("特殊竞技场入口点击后既未进入也未提示赛季结束")
        self.click_box("box_special_arena_reward", raise_if_not_found=True, after_sleep=2)
        self.wait_click_feature("special_arena_reward_claim", raise_if_not_found=True, after_sleep=2)
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)
        self._back_through_screens("arena", "ark")

    def _do_champion_arena_cheer(self):
        if not self.config.get("冠军竞技场"):
            self.log_info("冠军竞技场未开启，跳过")
            return
        if self.is_done("champion_arena", "day"):
            self.log_info("今日冠军竞技场应援已完成，跳过")
            return
        if self._skip_closed_cheer():
            return
        self._cheer_pending = False

        def attempt():
            if not self._cheer_pending:
                self._do_champion_arena_cheer_flow()

        success = self.try_step(attempt, name="冠军竞技场应援", raise_on_fail=False)
        if self._cheer_pending:
            self._report_result("冠军竞技场应援", "未完成")
            return
        if not success:
            self.log_warning("冠军竞技场应援流程多次失败，跳过")
            return
        self.mark_done("champion_arena", "day")
        self.log_info("冠军竞技场应援任务完成")

    @staticmethod
    def _cheer_window():
        snapshot = event_calendar.load_snapshot()
        now = time.time()
        if snapshot is None or not snapshot.is_current_game_day(now):
            return WindowState.UNKNOWN
        return snapshot.window_state(_CARENA_CHEER_TYPE_PREFIX, prefix=True, now=now)

    def _skip_closed_cheer(self):
        state = self._cheer_window()
        if state == WindowState.LATER_TODAY:
            self.log_info("本游戏日稍后还有冠军应援，本次跳过。")
            return True
        if state == WindowState.CLOSED:
            self.log_info("本游戏日已无冠军应援时段。")
            self.mark_done("champion_arena", "day")
            return True
        return False

    def _do_champion_arena_cheer_flow(self):
        self._nav_to_arena()
        self.transition("carena_home", click_feature="champion_arena", wait_confirm=10, after_sleep=1)
        self._enter_carena_cheer_page()
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)
        self.click_box("box_carena_cheer_button", raise_if_not_found=True, after_sleep=1)
        if not self.wait_until(self._cheer_dialog_open, time_out=10):
            raise WaitFailedException("点击应援按钮后未出现应援弹窗")
        if self._cheer_side_selected():
            self.log_info("应援弹窗显示已选择，本窗口已应援，跳过")
            self._close_cheer_dialog()
            self._back_through_screens("carena_home", "arena", "ark")
            return
        self.wait_click_feature(self._cheer_target_feature(), raise_if_not_found=True, after_sleep=1)
        self._cheer_pending = True
        self.click_box("box_carena_cheer_detail_confirm", raise_if_not_found=True, after_sleep=2)
        if not self.wait_until(self._cheer_submitted, time_out=5, settle_time=0.5, raise_if_not_found=False):
            raise WaitFailedException("应援提交后未确认弹窗关闭")
        self._back_through_screens("carena_home", "arena", "ark")
        self._cheer_pending = False

    def _cheer_submitted(self):
        return not self._cheer_dialog_open() and any(self.is_screen(screen) for screen, _ in _CARENA_CHEER_ENTRIES)

    def _enter_carena_cheer_page(self):
        for screen, box in self._carena_cheer_entry_order():
            self._open_carena_cheer_page(screen, box)
            if self._cheer_button_present():
                return
            self.log_info(f"{screen} 界面没有应援按钮，返回冠军竞技场主界面换下一个入口")
            self._back_through_screens("carena_home")
        raise WaitFailedException("冠军竞技场两个入口界面都没有应援按钮")

    def _open_carena_cheer_page(self, screen, box):
        self.click_box(box, after_sleep=1)
        if not self.wait_until(lambda: self.is_screen(screen) or self._carena_result_overlay_control() is not None,
                               time_out=10):
            self.click_box(box, after_sleep=1)
        ready = self.wait_until(
            lambda: self.is_screen(screen) and self._carena_result_overlay_control() is None,
            time_out=20,
            pre_action=self._dismiss_carena_result_overlay_once,
            settle_time=1,
        )
        if not ready:
            raise WaitFailedException(f"进入 {screen} 界面超时 (current: {self.current_screen()})")

    def _carena_cheer_entry_order(self):
        entries = list(_CARENA_CHEER_ENTRIES)
        if self._carena_cheer_round() in _CARENA_CHEER_CHAMPION_ROUNDS:
            entries.reverse()
        return entries

    def _carena_cheer_round(self):
        snapshot = event_calendar.load_snapshot()
        if snapshot is None or not snapshot.is_current_game_day():
            return None
        event_type = snapshot.status_window_type(_CARENA_CHEER_TYPE_PREFIX)
        if not event_type:
            return None
        return event_type[len(_CARENA_CHEER_TYPE_PREFIX):]

    def _cheer_side_selected(self):
        left = self.find_one("carena_cheer_detail_p1") is not None
        right = self.find_one("carena_cheer_detail_p2") is not None
        if not left and not right:
            raise WaitFailedException("应援弹窗两侧状态均未识别")
        return left != right

    def _close_cheer_dialog(self):
        self.close_popup_by_blank(lambda: not self._cheer_dialog_open(), raise_on_fail=False)

    def _recover_to_lobby(self, time_out=30):
        if self._cheer_dialog_open():
            self._close_cheer_dialog()
        try:
            self._close_simulation_overclock_popup()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"关闭模拟室超频更新弹窗失败: {e}")
        return super()._recover_to_lobby(time_out=time_out)

    def _cheer_dialog_open(self):
        return (self.find_one("carena_cheer_detail_p1") is not None
                or self.find_one("carena_cheer_detail_p2") is not None)

    def _cheer_button_present(self, time_out=5):
        def _present():
            if not self.ocr(box=self.box_of_screen(*_CARENA_CHEER_BUTTON_TEXT_BOX), match="应援"):
                return False
            try:
                button = self.get_box_by_name("box_carena_cheer_button")
            except ValueError:
                return False
            return button is not None and self.is_feature_enabled(button)

        return bool(self.wait_until(_present, time_out=time_out))

    def _carena_result_overlay_control(self):
        try:
            prompts = self.ocr(box=self.box_of_screen(*_CARENA_RESULT_PROMPT_BOX),
                               match=[self._MASK_CLAIM_PATTERN, self._MASK_ANYWHERE_PATTERN,
                                      self._CLICK_TO_PROCEED_PATTERN])
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"应援结果遮罩识别失败: {e}")
            return None
        return prompts[0] if prompts else None

    def _dismiss_carena_result_overlay_once(self):
        control = self._carena_result_overlay_control()
        if control is None:
            return False
        self.click_box(control, after_sleep=1)
        self.log_info("点击上一轮应援结果遮罩继续")
        return True

    def _cheer_target_feature(self):
        try:
            ratio_box = self.get_box_by_name("box_carena_cheer_ratio")
        except ValueError:
            ratio_box = None
        if ratio_box is None:
            raise WaitFailedException("缺少区域特征: box_carena_cheer_ratio")
        red_dominant = self._champion_bar_red_dominant(ratio_box)
        self.log_info(f"应援现状{'红橙' if red_dominant else '蓝'}段占优，应援{'左' if red_dominant else '右'}侧选手")
        return "carena_cheer_detail_p1" if red_dominant else "carena_cheer_detail_p2"

    def _under_daily(self):
        executor = getattr(og, "executor", None)
        return executor is not None and executor.current_task is not None and executor.current_task is not self

    def failed_towers_message(self):
        if not self.failed_towers:
            return None
        unique = []
        for i in self.failed_towers:
            if i not in unique:
                unique.append(i)
        names = tr("、").join(tr(_TOWER_NAMES[i]) if i in _TOWER_NAMES else tr("{number}号塔", number=i)
                             for i in unique)
        return tr("今日企业塔战斗失败：{names}，请手动处理", names=names)

    def notify_failed_towers(self):
        message = self.failed_towers_message()
        if message:
            self.log_info(message, notify=True)

    def _champion_bar_red_dominant(self, box, red_hue=None, blue_hue=None,
                                   sat_floor=50, value_floor=40) -> bool:
        frame = self.frame
        if frame is None:
            return False
        x1, y1 = max(box.x, 0), max(box.y, 0)
        x2, y2 = min(box.x + box.width, frame.shape[1]), min(box.y + box.height, frame.shape[0])
        if x2 <= x1 or y2 <= y1:
            return False
        roi = frame[y1:y2, x1:x2, :3]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        red_hue = red_hue if red_hue is not None else _CHAMPION_BAR_HUE_RED
        blue_hue = blue_hue if blue_hue is not None else _CHAMPION_BAR_HUE_BLUE
        red = cv2.inRange(hsv, (red_hue[0], sat_floor, value_floor), (red_hue[1], 255, 255))
        blue = cv2.inRange(hsv, (blue_hue[0], sat_floor, value_floor), (blue_hue[1], 255, 255))
        red_ratio = cv2.countNonZero(red) / red.size
        blue_ratio = cv2.countNonZero(blue) / blue.size
        return red_ratio > blue_ratio
