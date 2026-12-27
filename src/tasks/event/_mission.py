import re

import cv2
import numpy as np
from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException

from src.tasks.event._const import (
    _MISSION_CLAIM_MAX_CLICKS,
    _MISSION_CLAIM_SETTLE,
    _MISSION_CLAIM_SETTLE_TIMEOUT,
    _MISSION_DAILY_SUBTITLE_BOX,
    _MISSION_ICON_BOX,
    _MISSION_READY_TIMEOUT,
    _MISSION_SUBTITLE_BOX,
    _MISSION_SUBTITLE_TEXT,
    _MISSION_TAB_SWITCH_TIMEOUT,
    _MISSION_TABS,
)


class EventMissionMixin:
    def _flow_mission(self):
        self._nav_to_event_main()
        entry = self._entry_box("任务")
        if entry is None:
            raise WaitFailedException("未找到任务入口")
        self.click_box(entry, after_sleep=2)
        if not self.wait_until(self._mission_popup_ready,
                               time_out=_MISSION_READY_TIMEOUT, settle_time=1.5):
            self._event_pending = True
            self.log_warning("任务弹窗未在预期时间内出现，跳过领取")
            return
        self._claim_mission_pages()
        if self.close_popup_by_blank(lambda: self.is_screen("event_main"), time_out=5):
            self.log_info("已关闭任务弹窗，回到活动菜单页")
        else:
            self._event_pending = True
            self.log_warning("点击空白未能关闭任务弹窗")

    def _mission_popup_ready(self):
        if self._mission_tabs() is not None:
            return True
        return self._find_mission_subtitle() is not None

    def _other_claim_all_panel_present(self):
        return self._mission_popup_ready()

    def _mission_tabs(self):
        region = self._optional_box(_MISSION_ICON_BOX)
        if region is None:
            return None
        tabs = {}
        for role, feature, pattern in _MISSION_TABS:
            box = self._mission_tab_box(region, feature, pattern)
            if box is None:
                return None
            tabs[role] = box
        return tabs

    def _mission_tab_box(self, region, feature, pattern):
        hits = self.find_feature(feature, box=region)
        if hits:
            return hits[0]
        texts = self.ocr(box=region, match=[pattern])
        return texts[0] if texts else None

    def _mission_subtitle_text(self):
        box = self._optional_box(_MISSION_DAILY_SUBTITLE_BOX)
        if box is None:
            return None
        texts = self.ocr(box=box)
        return "".join(text.name for text in texts) if texts else None

    def _mission_switched_text(self, previous):
        text = self._mission_subtitle_text()
        if text is not None and text != previous:
            return text
        return None

    def _switch_mission_tab(self, tab_box, previous):
        self.click_box(tab_box, after_sleep=1)
        current = self.wait_until(lambda: self._mission_switched_text(previous),
                                  time_out=_MISSION_TAB_SWITCH_TIMEOUT, settle_time=0)
        if not current:
            return None
        self.log_info(f"任务弹窗栏目已切换：{previous} → {current}")
        return current

    def _claim_mission_pages(self):
        tabs = self._mission_tabs()
        if tabs is None:
            self._claim_mission_rewards()
            return
        state = self._mission_subtitle_text()
        if state is None:
            self._event_pending = True
            self.log_warning("未识别到任务弹窗副标题，仅领取当前栏目")
            self._claim_mission_rewards()
            return
        state = self._switch_mission_tab(tabs["challenge"], state)
        if state is None:
            self._event_pending = True
            self.log_warning("任务弹窗未切换到「成就」栏目，仅领取当前栏目")
            self._claim_mission_rewards()
            return
        self._claim_mission_rewards("challenge")
        if self._switch_mission_tab(tabs["daily"], state) is None:
            self._event_pending = True
            self.log_warning("任务弹窗未切换回「每日任务」栏目，结束领取")
            return
        self._claim_mission_rewards("daily")

    def _find_mission_subtitle(self):
        box = self._optional_box(_MISSION_SUBTITLE_BOX)
        if box is None:
            self.log_warning(f"缺少区域特征: {_MISSION_SUBTITLE_BOX}")
            return None
        boxes = self.ocr(box=box, match=[_MISSION_SUBTITLE_TEXT])
        return boxes[0] if boxes else None

    @staticmethod
    def _dim_claim_button(button, *, challenge=False):
        gray = cv2.cvtColor(button, cv2.COLOR_BGR2GRAY)
        low, background, high = map(float, np.percentile(gray, (2, 50, 98)))
        dark = background - low
        return background < 125 and high - background > max(45, dark if challenge else dark * 1.5)

    def _mission_badge(self, role):
        region = self._optional_box(_MISSION_ICON_BOX)
        if region is None:
            return None
        if role in ("daily", "challenge"):
            width = region.width // 2
            x = region.x if role == "daily" else region.x + width
            region = Box(x, region.y, width, region.height, name=f"mission_{role}_badge")
        return self.find_red_dot(region, use_color_fallback=False,
                                 template_path="assets/template/common/badge.png") is not None

    def _mission_snapshot(self):
        panel = self._list_area_frame(self.box_of_screen(0.36, 0.35, 0.64, 0.81))
        return cv2.resize(panel, (64, 48), interpolation=cv2.INTER_AREA) if panel is not None else None

    def _mission_feedback(self, button, role=None):
        crop = self._list_area_frame(button)
        if crop is None:
            return "unknown", None
        cleared = self.ocr(x=0.4, y=0.42, to_x=0.6, to_y=0.64,
                           match=re.compile(r"^(?:CLEARED|已完成所有任[务務]|已全部[领領]取|全部领取完毕)[!！。]?$", re.I))
        if role == "challenge":
            cleared = [hit for hit in cleared if not hit.name.upper().startswith("CLEARED")]
        if cleared:
            return "inactive", None
        if role == "challenge":
            snapshot = self._mission_snapshot()
            if snapshot is not None and self._dim_claim_button(crop, challenge=True) and self._achievement_rows_clear():
                return "inactive", snapshot
            return "active", snapshot
        if self._dim_claim_button(crop) and not self._mission_badge(role):
            return "inactive", None
        return "active", self._mission_snapshot()

    def _achievement_rows_clear(self):
        if self._mission_badge("challenge") is not False:
            return False
        rows = self.ocr(x=0.36, y=0.34, to_x=0.64, to_y=0.84)
        if any(re.search(r"[领領]取|CLAIM|受け取", row.name, re.I) for row in rows
               if not re.fullmatch(r"全部[领領]取", row.name.strip())):
            return False
        goals = {row.name for row in rows if row.confidence >= 0.85 and re.search(r"通[关關]|完成|达成|達成", row.name)}
        return len(goals) >= 2

    def _achievement_settled(self, snapshot):
        if self._region_changed(snapshot, self._mission_snapshot()):
            return None
        if self._achievement_rows_clear() and self._find_claim_all() is not None:
            return "settled"
        return None

    def _wait_mission_claim(self):
        rewarded = False

        def close_overlay():
            nonlocal rewarded
            if self._close_claim_overlay(time_out=1):
                rewarded = True

        self.wait_until(self._claim_all_claimable, time_out=_MISSION_CLAIM_SETTLE_TIMEOUT,
                        settle_time=_MISSION_CLAIM_SETTLE, pre_action=close_overlay, raise_if_not_found=False)
        return rewarded

    def _claim_mission_rewards(self, role=""):
        label = {"challenge": "活动成就奖励", "daily": "活动每日任务奖励"}.get(role, "活动任务奖励")
        previous = None
        unchanged = 0
        rewards = 0
        last_reward = False

        def verify():
            current = self._find_claim_all()
            if current is None:
                return None
            state, panel = self._mission_feedback(self._claim_button_box(current), role)
            if state == "inactive" and snapshot is not None and self._region_changed(snapshot, panel):
                return None
            return state

        for attempt in range(_MISSION_CLAIM_MAX_CLICKS + 1):
            claim = self._find_claim_all()
            if claim is None:
                self.log_warning("未识别到任务弹窗「全部领取」，停止领取")
                break
            button = self._claim_button_box(claim)
            if not self.is_feature_enabled(button):
                self._report_result(label, "已完成" if rewards else "无需执行")
                return
            state, snapshot = self._mission_feedback(button, role)
            if state == "inactive":
                state = self._wait_outcome(verify, time_out=5, stable=0.6, interval=0.3)
                if state == "inactive":
                    self._report_result(label, "已完成" if rewards else "无需执行")
                    return
                if state != "active":
                    break
                claim = self._find_claim_all()
                if claim is not None:
                    state, snapshot = self._mission_feedback(self._claim_button_box(claim), role)
            if state != "active" or claim is None:
                break
            same = previous is not None and snapshot is not None and not self._region_changed(previous, snapshot)
            unchanged = unchanged + 1 if same and not last_reward else 0
            if role == "challenge" and same and rewards and (rewards >= 2 or unchanged):
                if self._achievement_settled(snapshot):
                    settled = self._wait_outcome(lambda image=snapshot: self._achievement_settled(image),
                                                 time_out=3, stable=0.6, interval=0.3)
                    if settled:
                        self._report_result(label, "已完成")
                        return
                    break
            if unchanged >= 2:
                self.log_warning("连续两次领取后任务面板无变化，停止重复点击")
                break
            if attempt == _MISSION_CLAIM_MAX_CLICKS:
                self.log_warning(f"任务奖励领取点击达到上限 {_MISSION_CLAIM_MAX_CLICKS}，停止领取")
                break
            previous = snapshot
            self.click_box(claim, after_sleep=1)
            self.log_info(f"已点击{label}「全部领取」")
            last_reward = self._wait_mission_claim()
            rewards += int(last_reward)

        self._event_pending = True
        self.save_failure_screenshot(label)
        self._report_result(label, "未完成")
