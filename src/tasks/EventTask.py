from src import event_calendar
from src.tasks.event._challenge import EventChallengeMixin
from src.tasks.event._checkin import EventCheckinMixin
from src.tasks.event._claim import EventClaimMixin
from src.tasks.event._common import EventCommonMixin
from src.tasks.event._const import (
    _EVENT_KEY_PREFIX,
    _LEGACY_DONE_KEY,
    _STORY_MODES,
    _SWEEP_STAGE_DEFAULT,
    _SWEEP_STAGES,
    event_done_key,
    event_identity,
)
from src.tasks.event._entry import EventEntryMixin
from src.tasks.event._list import EventListMixin
from src.tasks.event._minigame import EventMinigameMixin
from src.tasks.event._mission import EventMissionMixin
from src.tasks.event._stage import EventStageMixin
from src.tasks.event._story import EventStoryMixin
from src.tasks.NikkeBaseTask import NikkeBaseTask


class EventTask(EventEntryMixin, EventListMixin, EventStoryMixin, EventStageMixin,
                EventChallengeMixin, EventMissionMixin, EventMinigameMixin, EventCheckinMixin,
                EventClaimMixin, EventCommonMixin, NikkeBaseTask):
    done_keys = {_LEGACY_DONE_KEY: "day"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "活动"
        self.description = "自动处理限时活动，活动首次开放时需手动进入并配队（剧情(BETA)/扫荡/挑战/任务/签到印章/小游戏）。"
        self._current_event = None
        self._event_identity = None
        self._identity_authoritative = False
        self.default_config.update({
            "签到": True,
            "剧情": False,
            "扫荡": True,
            "扫荡关卡": _SWEEP_STAGE_DEFAULT,
            "挑战": True,
            "任务": True,
            "商店": False,
            "小游戏": True,
            "剧情模式": _STORY_MODES[0],
        })
        self.config_description.update({
            "签到": "收取活动签到印章奖励。",
            "剧情": "自动推进活动剧情关卡（BETA）。",
            "扫荡": "对可重复通关的关卡执行快速战斗扫荡。扫荡与剧情共用门票，流程固定先推图后扫荡。",
            "扫荡关卡": "扫荡目标关卡（1-11/1-09/1-07 为大多数活动都存在的可重复关卡）。",
            "挑战": "执行活动挑战关卡。",
            "任务": "领取活动任务奖励。",
            "商店": "购买活动商店商品（v1 暂不启用）。",
            "小游戏": "游玩活动内置小游戏：点位刷分到达标分数后快速完成结束本局，并领取小游戏任务奖励；当期活动的小游戏未支持时自动跳过。",
            "剧情模式": "剧情关卡难度（v1 仅支持普通）。",
        })
        self.config_type.update({
            "剧情模式": {
                "type": "drop_down",
                "options": list(_STORY_MODES),
                "hidden": True,
            },
            "商店": {
                "hidden": True,
            },
            "扫荡": {
                "sub_configs": {
                    True: ["扫荡关卡"],
                    False: [],
                },
            },
            "扫荡关卡": {
                "type": "drop_down",
                "options": list(_SWEEP_STAGES),
            },
        })

    def run(self):
        self.log_info("活动任务开始")
        no_live_events = False
        if self._probe_event_context():
            self.log_info("已在活动内，就地接管处理")
            if not self.try_step(self._takeover_event, name="活动接管", raise_on_fail=False):
                self.log_warning("活动接管处理多次失败，本周期不标记完成")
                return
            if not self._todo_events():
                self.log_info("接管已覆盖全部待处理活动，直接收尾")
                self._finish_run()
                return
            self.log_info("接管后仍有待处理活动，回大厅按列表继续处理")
        else:
            events, snapshot = self._events_with_snapshot(refresh=False)
            if self._all_live_events_done(events):
                self.log_info("今日活动均已完成，跳过")
                return
            no_live_events = not events and snapshot is not None and snapshot.is_fresh()
        if not self.ensure_screen("lobby", raise_on_fail=False):
            if not no_live_events and any(self.config.get(key) for key in ("签到", "剧情", "扫荡", "挑战", "任务", "小游戏")):
                self._report_result("活动", "执行失败")
            self.log_error("未能进入游戏大厅，中止活动任务")
            return
        if not self.try_step(self._process_event_list, name="活动列表处理", raise_on_fail=False):
            self.log_warning("活动列表处理多次失败，本周期不标记完成")
            return
        self._finish_run()

    def _finish_run(self):
        self._prune_identity_keys()
        self._exit_to_lobby()
        self.log_info("活动任务结束")

    def _live_identities(self, events=None):
        if events is None:
            events = self._pending_events(refresh=False)
        return [event_identity(event.key) for event in events]

    def _all_live_events_done(self, events=None):
        identities = self._live_identities(events)
        return bool(identities) and all(self.is_done(event_done_key(identity), "day") for identity in identities)

    def _todo_events(self):
        return [event for event in self._pending_events()
                if not self.is_done(event_done_key(event_identity(event.key)), "day")]

    def is_completed(self):
        if self._in_debug():
            return False
        return self._all_live_events_done()

    def clear_done_all(self):
        removed = self.clear_done_matching(
            lambda key: key.startswith(_EVENT_KEY_PREFIX) or key == _LEGACY_DONE_KEY)
        self.log_debug(f"已清除 {removed} 条活动完成状态")

    def _prune_identity_keys(self):
        snapshot = event_calendar.load_snapshot()
        if self._in_debug() or snapshot is None or not snapshot.is_fresh():
            return
        identities = set(self._live_identities(snapshot.pick_events(None)))
        if not identities:
            return

        def stale(key):
            if not key.startswith(_EVENT_KEY_PREFIX):
                return key == _LEGACY_DONE_KEY
            if self.is_done(key):
                return False
            rest = key[len(_EVENT_KEY_PREFIX):]
            return not any(rest == identity or rest.startswith(identity + "_") for identity in identities)

        removed = self.clear_done_matching(stale)
        if removed:
            self.log_debug(f"清理已轮换活动的完成状态 {removed} 条")

    def _flow_shop(self):
        self.log_info("商店流程占位：TODO 实机标定商店页判据")
