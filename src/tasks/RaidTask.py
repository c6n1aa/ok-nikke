import datetime
import time

from ok.task.exceptions import TaskDisabledException, WaitFailedException

from src import event_calendar
from src.event_calendar import WindowState
from src.tasks.event._claim import EventClaimMixin
from src.tasks.NikkeBaseTask import NikkeBaseTask

_SOLO_RAID_RESULT_BLANK_X = 0.7
_SOLO_RAID_RESULT_BLANK_Y = 0.85

RAID_MODES = {
    "协同作战": ("coop", "CooperationEvent"),
    "个人突袭": ("solo_raid", "SoloRaid"),
    "突击狂潮": ("raid_rush", "RaidRush"),
}


def _format_local_time(unix_seconds):
    return datetime.datetime.fromtimestamp(unix_seconds, datetime.UTC).astimezone().strftime('%m-%d %H:%M %z')


class RaidTask(EventClaimMixin, NikkeBaseTask):
    done_keys = {key: "day" for key, _ in RAID_MODES.values()}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._raid_rounds = 0
        self._raid_pending = False
        self.name = "Raid"
        self.description = "执行限时挑战（协同作战/个人突袭/突击狂潮签到）任务"
        self.default_config.update({
            "协同作战": True,
            "个人突袭": True,
            "突击狂潮": True,
        })
        self.config_description.update({
            "协同作战": "自动匹配协同作战-普通难度",
            "个人突袭": "自动执行个人突袭任务",
            "突击狂潮": "自动领取突击狂潮（Raid Rush）签到奖励",
        })

    @staticmethod
    def _raid_window(event_type):
        snapshot = event_calendar.load_snapshot()
        now = time.time()
        if snapshot is None or not snapshot.is_fresh(now=now):
            return WindowState.UNKNOWN
        return snapshot.window_state(event_type, now=now)

    def _run_raid(self, label, flow):
        key, event_type = RAID_MODES[label]
        if not self.config.get(label) or self.is_done(key):
            return
        state = self._raid_window(event_type)
        if state == WindowState.LATER_TODAY:
            self.log_info(f"{label}将在本游戏日稍后开放，本次跳过。")
            return
        if state == WindowState.CLOSED:
            self.log_info(f"{label}本游戏日已无开放时段，跳过。")
        else:
            if state == WindowState.OPEN:
                self.log_info(f"{label}当前处于开放期（本地时间 {_format_local_time(time.time())}）。")
            self._raid_rounds = 0
            self._raid_pending = False

            def attempt():
                # 结算未确认时，try_step 恢复后不得再次出战。
                if not self._raid_pending:
                    flow(require_entry=state == WindowState.OPEN)

            success = self.try_step(attempt, name=label, raise_on_fail=False)
            if self._raid_pending:
                self._report_result(label, "未完成")
                return
            if not success:
                return
            self.log_info(f"{label}任务完成。")
        self.mark_done(key, "day")

    def _get_panel_box(self):
        try:
            box = self.get_box_by_name("box_lobby_left_side_panel")
        except ValueError:
            box = None
        if box is None:
            raise WaitFailedException("缺少区域特征: box_lobby_left_side_panel")
        return box

    def _find_panel_entry(self, name, panel):
        return self.find_one(name, box=panel, use_gray_scale=True)

    def _try_return_to_lobby(self):
        try:
            home = self.find_one("common_home")
            if home is not None:
                self.click_box(home, after_sleep=1)
            self.wait_for_lobby(time_out=10, raise_if_not_found=False)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"返回大厅失败: {e}")

    def _is_coop_finished(self):
        try:
            feature_box = self.get_box_by_name("box_coop_feature")
        except ValueError:
            feature_box = None
        if feature_box is not None:
            try:
                if not self.is_feature_enabled(feature_box):
                    return True
            except TaskDisabledException:
                raise
            except SystemExit:
                pass
            except Exception:
                pass
        try:
            count_box = self.get_box_by_name("box_coop_count")
        except ValueError:
            return False
        if count_box is None:
            return False
        ocr_boxes = self.ocr(box=count_box)
        if not ocr_boxes:
            return False
        last_text = (ocr_boxes[-1].name or "").strip()
        if "0/3" in last_text:
            return True
        for b in ocr_boxes:
            if "0/3" in (b.name or ""):
                return True
        return False

    def _wait_coop_select_page(self, time_out=120):
        rearmed = [False]
        polls = [0]

        def accept_again():
            polls[0] += 1
            if polls[0] == 1:
                return
            accept = self.find_one("coop_accpet")
            if accept is None:
                rearmed[0] = True
                return
            if not rearmed[0]:
                return
            rearmed[0] = False
            self.log_info("队友未确认导致重新排队，再次匹配成功，点击接受。")
            self.click_box(accept, after_sleep=1)

        if not self.wait_until(lambda: self.is_screen("coop_nikke_select_page"), time_out=time_out,
                               pre_action=accept_again, settle_time=0):
            current = self.current_screen()
            self.log_warning(f"等待协同作战选择界面超时（{time_out} 秒），当前界面: {current}")
            raise WaitFailedException(f"not on screen: coop_nikke_select_page (current: {current})")

    def _do_coop_flow(self, *, require_entry=False):
        def find_coop_entry():
            return self._find_panel_entry("coop", self._get_panel_box())

        if not self.ensure_screen("coop_page", entry=find_coop_entry, wait_confirm=10, after_sleep=1):
            if require_entry:
                raise WaitFailedException("协同作战开放期内未找到入口")
            return
        while True:
            if self._is_coop_finished():
                self.log_info("协同作战次数已用尽（0/3），结束。")
                break
            if self._raid_rounds >= 3:
                self._raid_pending = True
                self.log_warning("协同作战已结算三场，剩余次数未确认。")
                break
            try:
                count_box = self.get_box_by_name("box_coop_count")
            except ValueError:
                raise WaitFailedException("缺少区域特征: box_coop_count") from None
            self.click_box(count_box, after_sleep=1)
            self.wait_feature("coop_match_page", time_out=10, raise_if_not_found=True)
            self.click_box("box_coop_normal", after_sleep=1)
            self.click_box("box_coop_confirm", after_sleep=1)
            self.wait_click_feature("coop_accpet", time_out=60, raise_if_not_found=True, after_sleep=1)
            self._wait_coop_select_page()
            self._raid_pending = True
            self.click_box("box_coop_ready", after_sleep=10)
            result, confirm_box = self.wait_battle_finish(time_out=240)
            if result is None:
                raise WaitFailedException("等待协同作战战斗结束超时")
            if confirm_box is not None:
                self.click_box(confirm_box, after_sleep=1)
            else:
                self.click_box("box_battle_finish_text", after_sleep=1)
            self.assert_screen("coop_page")
            self._raid_pending = False
            self._raid_rounds += 1
        self._try_return_to_lobby()

    def _do_coop(self):
        self._run_raid("协同作战", self._do_coop_flow)

    def _is_solo_raid_option_enabled(self, box_name):
        try:
            box = self.get_box_by_name(box_name)
        except ValueError:
            return None
        frame = self.frame
        if frame is None or box is None:
            return None
        height, width = frame.shape[:2]
        if not (0 <= box.x < box.x + box.width <= width and 0 <= box.y < box.y + box.height <= height):
            return None
        return self.is_feature_enabled(box)

    def _wait_solo_raid_option(self):
        start = time.monotonic()

        def probe():
            if not self.is_screen("solo_raid_page"):
                return None
            quick = self._is_solo_raid_option_enabled("box_solo_raid_quick_battle_feature")
            if quick is None:
                return None
            if quick:
                return "quick"
            battle = self._is_solo_raid_option_enabled("box_solo_raid_battle_feature")
            if battle:
                return "battle"
            if battle is not None and time.monotonic() - start >= 2:
                return "empty"
            return None

        return self._wait_outcome(probe, time_out=5, interval=0.25, stable=0.5)

    def _do_solo_raid_battle(self):
        self.click_box("box_solo_raid_battle_feature", after_sleep=1)
        self.transition("solo_raid_battle_team_select_page", click_feature="solo_raid_battle_confirm", time_out=10, wait_confirm=10, after_sleep=1)
        self._raid_pending = True
        self.click_box("box_solo_raid_battle_start", after_sleep=1)
        result, confirm_box = self.wait_battle_finish(time_out=240)
        if result is None:
            raise WaitFailedException("等待个人突袭战斗结束超时")
        if confirm_box is not None:
            self.click_box(confirm_box, after_sleep=1)
        else:
            self.click_box("box_battle_finish_text", after_sleep=1)
        self.wait_feature("solo_raid_battle_finish", time_out=15, raise_if_not_found=True)
        self.transition("solo_raid_page", click_feature="solo_raid_battle_finish_confirm", time_out=10, wait_confirm=10, after_sleep=1)

    def _do_solo_raid_quick_battle(self):
        self.click_box("box_solo_raid_quick_battle_feature", after_sleep=1)
        self.wait_feature("custom_quick_battle_page", time_out=10, raise_if_not_found=True)
        max_btn = self.find_one("custom_quick_battle_max")
        if max_btn is not None:
            self.click_box(max_btn, after_sleep=1)
        self._raid_pending = True
        self.click_box("box_custom_quick_battle_start", after_sleep=1)
        result, confirm_box = self.wait_battle_finish(time_out=10)
        if confirm_box is None:
            raise WaitFailedException("未识别到个人突袭快速战斗结算画面")
        self.log_info(f"个人突袭快速战斗结束: {result}")
        self.click_box(confirm_box, after_sleep=1)

    def _handle_solo_raid_challenge_mode(self):
        if self.find_one("solo_raid_challenge_mode") is None:
            return False
        self.log_info("个人突袭处于挑战模式，视为已完成，返回大厅。")
        self._try_return_to_lobby()
        return True

    def _handle_solo_raid_result_page(self):
        try:
            self.next_frame()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"结果页识别前刷新帧失败: {e}")
        if self.find_one("solo_raid_result") is None:
            return False
        self.log_info("识别到个人突袭结果页，视为已完成，点击空白关闭。")
        self.click_relative(_SOLO_RAID_RESULT_BLANK_X, _SOLO_RAID_RESULT_BLANK_Y, after_sleep=1)
        self._try_return_to_lobby()
        return True

    def _do_solo_raid_flow(self, *, require_entry=False):
        def find_solo_entry():
            return self._find_panel_entry("solo_raid", self._get_panel_box())

        try:
            if not self.ensure_screen("solo_raid_page", entry=find_solo_entry, wait_confirm=10, after_sleep=1,
                                      retry_click=0):
                if require_entry:
                    raise WaitFailedException("个人突袭开放期内未找到入口")
                return
        except WaitFailedException:
            if self._handle_solo_raid_result_page():
                return
            raise
        if self._handle_solo_raid_challenge_mode():
            return
        while True:
            option = self._wait_solo_raid_option()
            if option in ("quick", "battle") and self._handle_solo_raid_challenge_mode():
                return
            if option == "empty":
                self.log_info("个人突袭无可用出战方式，结束。")
                break
            if option is None or self._raid_rounds >= 5:
                self._raid_pending = True
                self.log_warning("个人突袭出战状态未确认或已达轮次上限，停止本轮。")
                break
            if option == "quick":
                self._do_solo_raid_quick_battle()
                self._raid_pending = False
                break
            self._do_solo_raid_battle()
            self._raid_pending = False
            self._raid_rounds += 1

        self._try_return_to_lobby()

    def _do_solo_raid(self):
        self._run_raid("个人突袭", self._do_solo_raid_flow)

    def _other_claim_all_panel_present(self):
        return self.is_screen("raid_rush_checkin_page")

    def _do_raid_rush_flow(self, *, require_entry=False):
        def find_rush_entry():
            return self._find_panel_entry("raid_rush", self._get_panel_box())

        if not self.ensure_screen("raid_rush_page", entry=find_rush_entry, wait_confirm=10, retry_click=0):
            if require_entry:
                raise WaitFailedException("突击狂潮开放期内未找到入口")
            return
        self.transition("raid_rush_checkin_page", click_feature="raid_rush_checkin", wait_confirm=10, retry_click=0)
        if not self._claim_checkin_rewards(colorfulness_thresh=0.4):
            raise WaitFailedException("未能确认突击狂潮签到奖励领取状态")
        self.transition("lobby", click_feature="common_home", wait_confirm=10, retry_click=0)

    def _do_raid_rush(self):
        self._run_raid("突击狂潮", self._do_raid_rush_flow)

    def _enabled_completion(self) -> list[bool]:
        return [self.is_done(key, self.done_keys[key]) for label, (key, _) in RAID_MODES.items()
                if self.config.get(label)]

    def is_completed(self) -> bool:
        checks = self._enabled_completion()
        return bool(checks) and all(checks)

    def run(self):
        self.log_info("讨伐任务开始。")
        checks = self._enabled_completion()
        if not checks or all(checks):
            self.log_info("讨伐已启用的项目均已完成，跳过。" if checks else "讨伐无可执行项目，跳过。")
            if not self.is_screen("lobby"):
                self.ensure_screen("lobby", raise_on_fail=False)
            return
        if not self.ensure_screen("lobby", raise_on_fail=False):
            if any(self.config.get(label) and not self.is_done(key, self.done_keys[key])
                   and self._raid_window(event_type) in (WindowState.OPEN, WindowState.UNKNOWN)
                   for label, (key, event_type) in RAID_MODES.items()):
                self._report_result("Raid", "执行失败")
                self.log_error("未能进入游戏大厅，中止讨伐任务。")
            return
        self._do_coop()
        self._do_solo_raid()
        self._do_raid_rush()
        self.log_info("讨伐任务结束。")
