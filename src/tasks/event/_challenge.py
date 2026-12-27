import random

from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException

from src.tasks.event._const import (
    _BATTLE_AFTER_SLEEP,
    _CHALLENGE_CLICK_ATTEMPTS,
    _CHALLENGE_CLICK_X_OFFSET,
    _CHALLENGE_LIST_BOX,
    _CHALLENGE_PAGE_SETTLE,
    _CHALLENGE_STAGE_FEATURE,
    _SD_ARRIVE_TIMEOUT,
    _STAGE_DETAIL_BATTLE_BOX,
    _STAGE_ENTER_TIMEOUT,
    _STORY_BATTLE_TIMEOUT,
    _SWEEP_CLOSE_FEATURE,
    _SWEEP_QUICK_BOX,
)


class EventChallengeMixin:
    def _flow_challenge(self):
        self._nav_to_event_main()
        entry = self._entry_box("挑战")
        if entry is None:
            raise WaitFailedException("未找到挑战入口")
        try:
            self.transition("event_challenge_page", box=entry, wait_confirm=_SD_ARRIVE_TIMEOUT,
                            time_out=_SD_ARRIVE_TIMEOUT * 2, after_sleep=2)
        except WaitFailedException:
            if not self.is_screen("event_main"):
                raise
            self.log_info("挑战入口点击无效（仍在活动菜单页，可能为锁定/未开放入口），跳过挑战")
            return
        self._wait_challenge_nodes()
        stage = self._find_available_challenge_stage()
        if stage is None:
            self._ensure_event_menu()
            return
        for attempt in range(1, _CHALLENGE_CLICK_ATTEMPTS + 1):
            self.click_box(self._challenge_click_box(stage), after_sleep=2)
            if self.wait_feature(_SWEEP_CLOSE_FEATURE, time_out=_STAGE_ENTER_TIMEOUT, raise_if_not_found=False):
                break
            if attempt < _CHALLENGE_CLICK_ATTEMPTS:
                self.log_info(f"第 {attempt} 次点击挑战关卡未进入详情页"
                              f"（仍在挑战页={self.is_screen('event_challenge_page')}），重试")
        else:
            self._event_pending = True
            self.log_warning(f"点击挑战关卡 {_CHALLENGE_CLICK_ATTEMPTS} 次均未进入详情页，结束挑战")
            self._ensure_event_menu()
            return
        quick_box = self._optional_box(_SWEEP_QUICK_BOX)
        if quick_box is not None and self.is_feature_enabled(quick_box):
            if self._run_quick_battle(quick_box, label="挑战") == "failed":
                self._event_pending = True
        else:
            battle_box = self._optional_box(_STAGE_DETAIL_BATTLE_BOX)
            if battle_box is not None and self.is_feature_enabled(battle_box):
                self.click_box(battle_box, after_sleep=2)
                self._skip_story_if_present()
                result, confirm_box = self.wait_battle_finish(time_out=_STORY_BATTLE_TIMEOUT)
                if result is None:
                    raise WaitFailedException("等待挑战关卡战斗结束超时")
                if result == "failed":
                    self._event_pending = True
                self.log_info(f"挑战战斗结束（{result}）")
                self.click_box(confirm_box, after_sleep=_BATTLE_AFTER_SLEEP)
            else:
                self.log_info("挑战快速战斗与普通战斗均不可用（今日已挑战/次数已用完），结束挑战")
        if self._detail_page_open():
            self._close_stage_detail(to_screen="event_challenge_page")
        self._ensure_event_menu()

    def _find_available_challenge_stage(self):
        list_box = self._optional_box(_CHALLENGE_LIST_BOX)
        if list_box is None:
            self.log_warning(f"缺少区域特征 {_CHALLENGE_LIST_BOX}，无法定位挑战关卡")
            return None
        try:
            stages = self.find_feature(_CHALLENGE_STAGE_FEATURE, box=list_box, limit=0, use_gray_scale=True)
        except ValueError:
            self.log_warning(f"缺少特征 {_CHALLENGE_STAGE_FEATURE}，无法定位挑战关卡")
            return None
        self.log_debug(f"挑战关卡标记命中 {len(stages)} 个：{[(s.x, s.y) for s in stages]}")
        for stage in sorted(stages, key=lambda item: item.y, reverse=True):
            if self.is_feature_enabled(stage):
                self.log_info(f"挑战选中可用关卡标记 {stage}")
                return stage
        self.log_info("挑战列表全部关卡标记均为灰白禁用态（今日次数已用完）")
        return None

    def _challenge_click_box(self, stage):
        low = int(self.width * _CHALLENGE_CLICK_X_OFFSET[0])
        high = int(self.width * _CHALLENGE_CLICK_X_OFFSET[1])
        offset = random.randint(low, high) if high > low else low
        box = Box(stage.x - offset, stage.y, stage.width, stage.height,
                  confidence=stage.confidence, name=stage.name)
        self.log_debug(f"挑战关卡点击框左移 {offset}px：{stage} -> {box}")
        return box

    def _wait_challenge_nodes(self, time_out=_SD_ARRIVE_TIMEOUT):
        list_box = self._optional_box(_CHALLENGE_LIST_BOX)
        if list_box is None:
            return
        try:
            ready = self.wait_until(lambda: bool(self.find_feature(_CHALLENGE_STAGE_FEATURE, box=list_box, limit=0,
                                                                    use_gray_scale=True)),
                                    time_out=time_out, settle_time=_CHALLENGE_PAGE_SETTLE)
        except ValueError:
            ready = False
        if not ready:
            self.log_warning("挑战关卡节点未在预期窗口内渲染完成")
