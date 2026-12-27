import re

import cv2
from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException

from src import (
    event_stage,
    ocr_scale,
    resolution,
)
from src.tasks.event._const import (
    _STAGE_ENTER_TIMEOUT,
    _STAGE_LIST_BOX,
    _STAGE_MODE_BOX,
    _STAGE_SCAN_MAX_SCROLLS,
    _STAGE_SWIPE_START_RATIO,
    _STORY_BATTLE_TIMEOUT,
    _STORY_DIALOG_WAIT,
    _STORY_FIELD_CHANGED_FEATURE,
    _STORY_POLL_INTERVAL,
    _STORY_SKIP_MAX,
    _SWEEP_BATTLE_TIMEOUT,
    _SWEEP_CLOSE_FEATURE,
    _SWEEP_MAX_FEATURE,
    _SWEEP_PAGE_FEATURE,
    _SWEEP_START_BOX,
    _SWIPE_END_RATIO,
)


class EventStageMixin:
    def _stage_list_box(self):
        box = self._optional_box(_STAGE_LIST_BOX)
        if box is None:
            self.log_warning(f"缺少区域特征: {_STAGE_LIST_BOX}")
            return None
        return event_stage.list_strip(box, self.height)

    def _ocr_region(self, box):
        frame = self.frame
        if frame is None:
            return []
        upscale = ocr_scale.upscale(box, self._stage_scale())
        x, y = int(box.x), int(box.y)
        crop = frame[y:y + int(box.height), x:x + int(box.width)]
        if upscale > 1.0:
            crop = cv2.resize(crop, None, fx=upscale, fy=upscale, interpolation=cv2.INTER_CUBIC)
        return [event_stage.to_block(item, box, upscale)
                for item in self.ocr(frame=crop) if item.name]

    def _stage_scale(self):
        return resolution.screen_scale(self.width, self.height)

    def _stage_rows(self, list_box=None):
        box = list_box if list_box is not None else self._stage_list_box()
        if box is None:
            return []
        scale = self._stage_scale()
        self.log_debug(f"关卡列表区 {box}，分辨率缩放比 {scale:.3f}")
        rows, notes = event_stage.read_rows(self._ocr_region, box, self.height, scale)
        for note in notes:
            self.log_info(note)
        self.log_info(f"关卡页解析：{len(rows)} 个可选关卡 {[row.stage_id for row in rows]}")
        self.log_debug(f"关卡页行明细：{[(row.stage_id, row.source, row.box) for row in rows]}")
        return rows

    def _row_box(self, row):
        x1, y1, x2, y2 = row.box
        return Box(x1, y1, x2 - x1, y2 - y1, name=f"event_stage_{row.stage_id or 'unknown'}")

    def _detail_page_open(self):
        try:
            return self.find_one(_SWEEP_CLOSE_FEATURE) is not None
        except ValueError:
            return False

    def _in_stage_flow(self):
        return self.is_screen("conversation") or self._in_battle_page()

    def _stage_landing(self, time_out=_STAGE_ENTER_TIMEOUT):
        def classify():
            if self._detail_page_open():
                return "detail"
            if self._in_stage_flow():
                return "flow"
            if self.is_screen("event_stage_page"):
                return "list"
            return None

        return self.wait_until(classify, time_out=time_out, settle_time=0,
                               pre_action=lambda: self.dismiss_all_popups(wait_for_popup=False, time_out=1),
                               post_action=self._story_poll_throttle,
                               raise_if_not_found=False)

    def _return_landing(self):
        if self.is_screen("conversation"):
            return "story"
        if self._in_battle_page():
            return "battle"
        if self.feature_exists(_STORY_FIELD_CHANGED_FEATURE) and self.find_one(_STORY_FIELD_CHANGED_FEATURE) is not None:
            return "field"
        if self._detail_page_open():
            return None
        if self.is_screen("event_stage_page"):
            if self._unlock_notice() is not None:
                return "unlock"
            if not self.ocr(x=0.33, y=0.6, to_x=0.67, to_y=1,
                            match=[self._MASK_CLAIM_PATTERN, self._MASK_ANYWHERE_PATTERN,
                                   self._CLICK_TO_PROCEED_PATTERN]):
                return "list"
        elif self._probe_event_main():
            return "area"
        return None

    def _after_story_result(self):
        landing = self._wait_outcome(self._return_landing, time_out=_STORY_DIALOG_WAIT, stable=0.6,
                                     immediate=("story", "battle", "field"), interval=_STORY_POLL_INTERVAL)
        if landing == "story":
            self._skip_story_if_present()
            landing = self._wait_outcome(self._return_landing, time_out=5, stable=0.6,
                                         immediate=("field", "battle"), interval=_STORY_POLL_INTERVAL)
        if landing == "unlock":
            self._prepare_stage_list()
            return "list"
        if landing in ("list", "area", "battle"):
            return landing
        if landing is None:
            self.dismiss_all_popups(wait_for_popup=False, time_out=5)
        return "area" if self._field_changed_stop() else "list"

    def _skip_story_if_present(self, time_out=_STORY_DIALOG_WAIT):
        if not self.wait_until(lambda: self.is_screen("conversation") or self._in_battle_page(),
                               time_out=time_out, settle_time=0,
                               post_action=self._story_poll_throttle):
            self.log_debug("尚未识别到剧情或战斗，继续判断落点")
            return False
        if not self.is_screen("conversation"):
            return False
        for _ in range(_STORY_SKIP_MAX):
            if not self.is_screen("conversation"):
                break
            self.wait_click_feature("conversation_skip", box=self._optional_box("box_conversation_icon"),
                                    raise_if_not_found=True, after_sleep=2)
        self.dismiss_all_popups(wait_for_popup=False, time_out=5)
        self.log_info("已跳过剧情对话")
        return True

    def _story_poll_throttle(self):
        self.sleep(_STORY_POLL_INTERVAL)

    def _stage_layout(self):
        box = self._optional_box(_STAGE_MODE_BOX)
        area = self._list_area_frame(box) if box else None
        if area is None:
            return None
        return cv2.resize(area, (48, 16), interpolation=cv2.INTER_AREA)

    def _unlock_notice(self):
        """返回继续按钮，False 表示仅识别到解锁提示，None 表示未见提示。"""
        words = self.ocr(x=0.3, y=0.28, to_x=0.7, to_y=0.94)
        text = "".join(w.name for w in words).replace(" ", "")
        if not re.search(r"难度开启|難度開啟|(?:HARD|困难|困難|难度|難度).*(?:解锁|解鎖|開放|开放|开启|開啟)|UNLOCK|難易度.*解放", text, re.I):
            return None
        return next((w for w in words if re.search(r"点击继续|點擊繼續|tap.*continue|タップ.*続", w.name, re.I)), False)

    def _prepare_stage_list(self):
        notice = self._unlock_notice()
        if notice is False:
            notice = self.wait_until(self._unlock_notice, time_out=5, settle_time=0,
                                     post_action=self._story_poll_throttle, raise_if_not_found=False)
            if not notice and self._unlock_notice() is not None:
                raise WaitFailedException("解锁提示仍在，未确认继续按钮")
        if notice:
            self.click_box(notice, after_sleep=1)

            def ready():
                if self.is_screen("event_stage_page") and self._unlock_notice() is None:
                    return "ready"
                return None

            if not self._wait_outcome(ready, time_out=10, stable=1, interval=0.3):
                raise WaitFailedException("解锁提示未消失或关卡列表未稳定")
        return self._stage_layout()

    @staticmethod
    def _stage_direction(rows, stage_id):
        numbers = [row.stage_id for row in rows if row.source == event_stage.SOURCE_NUMBER and row.stage_id]
        if len(numbers) < 2 or stage_id not in event_stage.ALLOWED_IDS:
            return None
        if any(n not in event_stage.ALLOWED_IDS or n.split("-")[0] != stage_id.split("-")[0] for n in numbers):
            return None
        ids = [int(n.split("-")[1]) for n in numbers]
        if any(not 0 < b - a <= 2 for a, b in zip(ids, ids[1:], strict=False)):
            return None
        target = int(stage_id.split("-")[1])
        if ids[0] < target < ids[-1]:
            return "gap"
        return "down" if target > ids[-1] else "up"

    def _search_stage_gap(self, box, rows, stage_id, layout):
        band = event_stage.target_gap_band(rows, stage_id, box)
        if band is not None:
            row = event_stage.find_gap_number(self._ocr_region(band), stage_id, band)
            if row is not None:
                self.log_debug(f"窄带补扫定位到关卡 {stage_id}")
                return row

        rows = self._stage_rows(box)
        row = event_stage.find_stage(rows, stage_id)
        if row is not None or self._stage_direction(rows, stage_id) != "gap":
            return row
        band = event_stage.target_gap_band(rows, stage_id, box)
        if band is None:
            return None
        swipe = self._swipe_list_down if band.y + band.height / 2 <= box.y + box.height / 2 else self._swipe_list_up
        start = (_STAGE_SWIPE_START_RATIO + _SWIPE_END_RATIO) / 2
        if not self._scroll_area(swipe, box, start, 1):
            return None
        if layout is not None and self._region_changed(layout, self._stage_layout()):
            self._prepare_stage_list()
            return None
        row = event_stage.find_stage(self._stage_rows(box), stage_id)
        if row is not None and row.source == event_stage.SOURCE_NUMBER:
            self.log_debug(f"短滑后定位到关卡 {stage_id}")
            return row
        return None

    def _directed_stage(self, box, rows, stage_id, direction):
        layout = self._stage_layout()
        for _ in range(_STAGE_SCAN_MAX_SCROLLS):
            if direction == "gap":
                self.next_frame()
            elif direction == "down":
                if not self._scroll_list_down(1, box, _STAGE_SWIPE_START_RATIO):
                    break
            elif not self._scroll_area(self._swipe_list_down, box, _STAGE_SWIPE_START_RATIO, 1):
                break
            if layout is not None and self._region_changed(layout, self._stage_layout()):
                self._prepare_stage_list()
                break
            if direction == "gap":
                return self._search_stage_gap(box, rows, stage_id, layout)
            rows = self._stage_rows(box)
            row = event_stage.find_stage(rows, stage_id)
            if row is not None:
                return row
            observed = self._stage_direction(rows, stage_id)
            if observed == "gap":
                direction = observed
            elif observed != direction:
                self.next_frame()
                return event_stage.find_stage(self._stage_rows(box), stage_id)
        return None

    def _locate_stage_row(self, stage_id):
        box = self._stage_list_box()
        if box is None:
            return None
        rows = self._stage_rows(box)
        row = event_stage.find_stage(rows, stage_id)
        if row is not None:
            self.log_debug(f"当前屏定位到关卡 {stage_id}（行框 {row.box}）")
            return row
        direction = self._stage_direction(rows, stage_id)
        if direction:
            self.log_debug(f"扫荡目标 {stage_id} 查找方向 {direction}")
            row = self._directed_stage(box, rows, stage_id, direction)
            if row is not None:
                return row
        elif sum(r.source == event_stage.SOURCE_NUMBER for r in rows) >= 2:
            self.next_frame()
            row = event_stage.find_stage(self._stage_rows(box), stage_id)
            if row is not None:
                return row
        self.log_debug(f"扫荡目标 {stage_id} 回退完整搜索")
        self._scroll_list_to_top(box, _STAGE_SWIPE_START_RATIO)
        for index in range(_STAGE_SCAN_MAX_SCROLLS):
            row = event_stage.find_stage(self._stage_rows(box), stage_id)
            if row is not None:
                self.log_debug(f"第 {index + 1} 屏定位到关卡 {stage_id}（行框 {row.box}）")
                return row
            if index + 1 == _STAGE_SCAN_MAX_SCROLLS or not self._scroll_list_down(1, box, _STAGE_SWIPE_START_RATIO):
                break
        self.log_debug(f"逐屏查找未定位到关卡 {stage_id}")
        return None

    def _close_stage_detail(self, to_screen="event_stage_page"):
        self.wait_click_feature(_SWEEP_CLOSE_FEATURE, raise_if_not_found=True, after_sleep=1)
        self.assert_screen(to_screen, time_out=15)

    def _quick_landing(self):
        if self.find_one(_SWEEP_PAGE_FEATURE) is not None:
            return "count"
        if self._in_battle_page():
            return "battle"
        if self._victory_settle_still_visible() or self.find_one("battle_finish_failed") is not None:
            return "result"
        return None

    def _wait_quick_landing(self):
        return self._wait_outcome(self._quick_landing, time_out=10, stable=0.3, immediate=("result", "battle"))

    def _run_quick_battle(self, quick_box, label="快速战斗"):
        self.click_box(quick_box, after_sleep=1)
        landing = self._wait_quick_landing()
        if landing is None:
            raise WaitFailedException("未识别到快速战斗次数框、战斗或结算")
        if landing == "count":
            max_btn = self.find_one(_SWEEP_MAX_FEATURE)
            if max_btn is not None:
                self.click_box(max_btn, after_sleep=1)
            self.click_box(_SWEEP_START_BOX, after_sleep=1)
        timeout = _STORY_BATTLE_TIMEOUT if landing == "battle" else _SWEEP_BATTLE_TIMEOUT
        result, confirm_box = self.wait_battle_finish(time_out=timeout, first_check_delay=0 if landing == "result" else 1)
        if confirm_box is None:
            raise WaitFailedException("未识别到快速战斗结算画面")
        self.log_info(f"{label}结束（{result}）")
        self.click_box(confirm_box, after_sleep=2)
        return result
