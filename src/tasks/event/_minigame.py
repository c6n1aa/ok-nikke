import time

import cv2
from ok.task.exceptions import WaitFailedException

from src.tasks.event._const import (
    _MINIGAME_BACK_ATTEMPTS,
    _MINIGAME_CLAIM_MAX_CLICKS,
    _MINIGAME_CLAIM_SETTLE,
    _MINIGAME_DIALOG_TIMEOUT,
    _MINIGAME_ENTER_TIMEOUT,
    _MINIGAME_EXIT_CONFIRM,
    _MINIGAME_EXIT_TIMEOUT,
    _MINIGAME_MAIN_SCREEN,
    _MINIGAME_MISSION_CLAIM_BOX,
    _MINIGAME_MISSION_CLOSE,
    _MINIGAME_MISSION_ENTRY,
    _MINIGAME_MISSION_POPUP_SCREEN,
    _MINIGAME_PAUSE_BOX,
    _MINIGAME_PAUSE_DIALOG_SCREEN,
    _MINIGAME_PLAY_SCREEN,
    _MINIGAME_PLAY_TIMEOUT,
    _MINIGAME_QUICK_FINISH_BOX,
    _MINIGAME_RESULT_BACK_BOX,
    _MINIGAME_RESULT_SCREEN,
    _MINIGAME_RESULT_TIMEOUT,
    _MINIGAME_SCORE_BOX,
    _MINIGAME_SCORE_INTERVAL,
    _MINIGAME_SCORE_PATTERN,
    _MINIGAME_SELECT_SCREEN,
    _MINIGAME_SELECT_START,
    _MINIGAME_START_ENTRY,
    _MINIGAME_START_TIMEOUT,
    _MINIGAME_TAP_INTERVAL,
    _MINIGAME_TAP_POINT,
    _MINIGAME_TARGET_SCORE,
    MINIGAMES,
)


class EventMinigameMixin:
    def _do_minigame(self):
        if not self.config.get("小游戏"):
            self.log_info("小游戏未开启，跳过")
            return
        flow = self._minigame_flow()
        if flow is None:
            return
        if not self._probe_entry("小游戏"):
            self.log_info("未探测到小游戏入口，跳过")
            return
        if self._entry_locked_skip("小游戏"):
            return
        if self.try_step(flow, name="小游戏", raise_on_fail=False):
            self.log_info("小游戏子流程完成")
        else:
            self._event_pending = True
            self.log_warning("小游戏子流程多次失败，跳过")

    def _minigame_flow(self):
        identity = self._event_identity
        if not identity:
            self.log_info("活动身份未知，跳过小游戏")
            return None
        method = MINIGAMES.get(identity)
        if not method:
            self._report_result(f"活动 {identity} 小游戏", "暂未支持")
            return None
        return getattr(self, method)

    def _flow_minigame(self):
        self._nav_to_event_main()
        if not self._enter_minigame():
            return
        self._start_minigame_run()
        if self._play_minigame_run():
            self._quick_finish_minigame_run()
        self._wait_minigame_result()
        self._claim_minigame_missions()
        self._exit_minigame()

    def _enter_minigame(self):
        entry = self._entry_box("小游戏")
        if entry is None:
            raise WaitFailedException("未找到小游戏入口")
        try:
            self.transition(_MINIGAME_MAIN_SCREEN, box=entry, time_out=_MINIGAME_ENTER_TIMEOUT,
                            wait_confirm=_MINIGAME_ENTER_TIMEOUT, after_sleep=2)
        except WaitFailedException:
            if not self.is_screen("event_main"):
                raise
            self.log_info("小游戏入口点击无效（仍在活动菜单页，可能为锁定/未开放入口），跳过小游戏")
            return False
        return True

    def _start_minigame_run(self):
        self.click_box(_MINIGAME_START_ENTRY, after_sleep=2)
        if not self.wait_until(lambda: self.is_screen(_MINIGAME_SELECT_SCREEN) or self.is_screen(_MINIGAME_PLAY_SCREEN),
                               time_out=_MINIGAME_START_TIMEOUT, settle_time=0.5):
            raise WaitFailedException("点 START 后未进入选择妮姬页或关卡")
        if self.is_screen(_MINIGAME_SELECT_SCREEN):
            self.click_box(_MINIGAME_SELECT_START, after_sleep=2)
        if not self.wait_until(lambda: self.is_screen(_MINIGAME_PLAY_SCREEN),
                               time_out=_MINIGAME_START_TIMEOUT, settle_time=0.5):
            raise WaitFailedException("点开始后未进入小游戏关卡")
        self.log_info("小游戏本局已开始")

    def _play_minigame_run(self):
        deadline = time.time() + _MINIGAME_PLAY_TIMEOUT
        next_score_at = time.time() + _MINIGAME_SCORE_INTERVAL
        while time.time() < deadline:
            if not self.is_screen(_MINIGAME_PLAY_SCREEN):
                self.log_info("小游戏本局已自然结束（已离开关卡），按结算页收尾")
                return False
            self.click_relative(*_MINIGAME_TAP_POINT, after_sleep=_MINIGAME_TAP_INTERVAL)
            self.next_frame()
            if time.time() < next_score_at:
                continue
            next_score_at = time.time() + _MINIGAME_SCORE_INTERVAL
            score = self._minigame_score()
            self.log_info(f"小游戏当前分数 {score}（达标线 {_MINIGAME_TARGET_SCORE}）")
            if score is not None and score >= _MINIGAME_TARGET_SCORE:
                return True
        self.log_warning(f"小游戏单局游玩达到上限 {_MINIGAME_PLAY_TIMEOUT} 秒仍未达标，按当前分数快速完成")
        return True

    def _minigame_score(self):
        box = self._optional_box(_MINIGAME_SCORE_BOX)
        if box is None:
            self.log_warning(f"缺少区域特征: {_MINIGAME_SCORE_BOX}")
            return None
        texts = self.ocr(box=box)
        text = "".join(text.name for text in texts if isinstance(text.name, str))
        matched = _MINIGAME_SCORE_PATTERN.search(text)
        return int(matched.group().replace(",", "")) if matched else None

    def _quick_finish_minigame_run(self):
        pause = self._optional_box(_MINIGAME_PAUSE_BOX)
        if pause is None:
            raise WaitFailedException(f"缺少区域特征: {_MINIGAME_PAUSE_BOX}")
        self.click_box(pause, after_sleep=3)
        if not self.wait_until(lambda: self.is_screen(_MINIGAME_PAUSE_DIALOG_SCREEN),
                               time_out=_MINIGAME_DIALOG_TIMEOUT, settle_time=1):
            raise WaitFailedException("小游戏暂停弹窗未在预期时间内出现")
        self.click_box(_MINIGAME_QUICK_FINISH_BOX, after_sleep=1)
        self.log_info("已按快速完成结束本局")

    def _back_to_minigame_main(self):
        for attempt in range(1, _MINIGAME_BACK_ATTEMPTS + 1):
            self.click_box(_MINIGAME_RESULT_BACK_BOX, after_sleep=2)
            if self.wait_until(lambda: self.is_screen(_MINIGAME_MAIN_SCREEN),
                               time_out=_MINIGAME_DIALOG_TIMEOUT, settle_time=0.5):
                return
            if attempt < _MINIGAME_BACK_ATTEMPTS:
                self.log_info(f"第 {attempt} 次点结算页「返回」未回到小游戏主界面（结算动画可能吃掉点击），补点")
        raise WaitFailedException(f"小游戏结算页「返回」连续 {_MINIGAME_BACK_ATTEMPTS} 次未回到主界面")

    def _claim_minigame_missions(self):
        self._back_to_minigame_main()
        self._close_claim_overlay(time_out=2)
        self._wait_click_feature(_MINIGAME_MISSION_ENTRY, "小游戏任务入口")
        if not self.wait_until(lambda: self.is_screen(_MINIGAME_MISSION_POPUP_SCREEN),
                               time_out=_MINIGAME_DIALOG_TIMEOUT, settle_time=1):
            self._event_pending = True
            self.log_warning("小游戏任务弹窗未在预期时间内出现，跳过领取")
            return
        self._claim_minigame_mission_rewards()
        self._wait_click_feature(_MINIGAME_MISSION_CLOSE, "小游戏任务弹窗关闭钮")

    def is_box_highlighted(self, box, hue_low=32, hue_high=80, sat_floor=50, ratio=0.5, after_sleep=0):
        frame = self.frame
        if frame is None:
            if after_sleep > 0:
                self.sleep(after_sleep)
            return False
        x1, y1 = max(box.x, 0), max(box.y, 0)
        x2, y2 = min(box.x + box.width, frame.shape[1]), min(box.y + box.height, frame.shape[0])
        if x2 <= x1 or y2 <= y1:
            if after_sleep > 0:
                self.sleep(after_sleep)
            return False
        roi = frame[y1:y2, x1:x2, :3]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, (round(hue_low / 2), sat_floor, 0), (round(hue_high / 2), 255, 255))
        hit = cv2.countNonZero(mask) / mask.size
        if after_sleep > 0:
            self.sleep(after_sleep)
        return hit >= ratio

    def _claim_minigame_mission_rewards(self):
        for _ in range(_MINIGAME_CLAIM_MAX_CLICKS):
            claim = self._optional_box(_MINIGAME_MISSION_CLAIM_BOX)
            if claim is None:
                self._event_pending = True
                self.log_warning(f"缺少区域特征: {_MINIGAME_MISSION_CLAIM_BOX}，跳过小游戏任务领取")
                return
            if not self.is_screen(_MINIGAME_MISSION_POPUP_SCREEN):
                self.log_info("小游戏任务弹窗已不在，停止领取")
                return
            if not self.is_box_highlighted(claim):
                self.log_info("小游戏任务奖励已无可领取（「全部领取」为暗棕非高亮态）")
                return
            self.click_box(claim, after_sleep=_MINIGAME_CLAIM_SETTLE)
            self.log_info("已点击小游戏任务「全部领取」")
            self._close_claim_overlay(time_out=2)
        self._event_pending = True
        self.log_warning(f"小游戏任务奖励领取点击达到上限 {_MINIGAME_CLAIM_MAX_CLICKS}，停止领取")

    def _exit_minigame(self):
        back = self._find_back_button()
        if back is None:
            raise WaitFailedException("未找到小游戏返回按钮")
        self.click_box(back, after_sleep=1)
        self._wait_click_feature(_MINIGAME_EXIT_CONFIRM, "退出小游戏确认框「确认」")
        if not self.wait_until(lambda: self.is_screen("event_main"),
                               time_out=_MINIGAME_EXIT_TIMEOUT, settle_time=0.5):
            raise WaitFailedException("退出小游戏后未回到活动菜单页")
        self.log_info("已退出小游戏，回到活动菜单页")

    def _wait_minigame_result(self):
        if self.wait_until(lambda: self.is_screen(_MINIGAME_RESULT_SCREEN),
                           time_out=_MINIGAME_RESULT_TIMEOUT, settle_time=1):
            self.log_info("小游戏本局结算页已就位")
            return
        raise WaitFailedException("小游戏本局结束后未出现结算页")

    def _wait_click_feature(self, feature, label, time_out=_MINIGAME_DIALOG_TIMEOUT):
        try:
            self.wait_click_feature(feature, time_out=time_out, raise_if_not_found=True,
                                    settle_time=0.5, after_sleep=1)
        except ValueError:
            raise WaitFailedException(f"缺少特征: {feature}（{label}）") from None
        self.log_info(f"已点击{label}")
