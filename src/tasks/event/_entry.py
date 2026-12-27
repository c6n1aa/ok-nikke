import cv2
from ok.feature.Box import Box, find_boxes_by_name
from ok.task.exceptions import WaitFailedException

from src.tasks.event._const import (
    _BIG_EVENT_TYPE,
    _ENTRIES,
    _ENTRY_CLICK_Y_OFFSET,
    _ENTRY_EXTRA_BOXES,
    _ENTRY_EXTRA_CLICK_Y_OFFSET,
    _ENTRY_LOCK_BRIGHT_RATIO,
    _ENTRY_LOCK_BRIGHT_V,
    _EVENT_FLOW_PERIOD,
    _MENU_BAND_BOXES,
    _MENU_PROBE_ENTRIES,
    _PER_EVENT_FLOWS,
    _SKIPPED_ENTRIES,
    _STORY_MENU_PATTERNS,
    _STORY_SUB_PATTERN,
    _SUBFLOW_METHODS,
    _SUBFLOW_ORDER,
    event_done_key,
    event_identity,
    normalize_roman_numerals,
)


class EventEntryMixin:
    def _probe_event_main(self):
        return self.is_screen("event_main")

    def _probe_event_context(self):
        return (self._probe_event_main() or self.is_screen("event_stage_page")
                or self.is_screen("event_challenge_page") or self._detail_page_open())

    def _probe_menu_entries(self):
        patterns = [p for label in _MENU_PROBE_ENTRIES for p in _ENTRIES[label]]
        for region in self._menu_boxes():
            if self.ocr(box=region, match=patterns.copy()):
                return True
        for label in _MENU_PROBE_ENTRIES:
            for name in _ENTRY_EXTRA_BOXES.get(label, ()):
                region = self._optional_box(name)
                if region is not None and self.ocr(box=region, match=list(_ENTRIES[label])):
                    return True
        return False

    def _probe_story_sub_page(self):
        if not self._probe_event_main() or self._probe_menu_entries():
            return False
        entry = self._entry_box("剧情")
        return entry is not None and not self._is_story_main_entry(entry)

    def _ensure_event_menu(self):
        if self._probe_event_main() and not self._probe_story_sub_page():
            return
        if self._detail_page_open():
            self._close_stage_detail()
        self.transition("event_main", click=self._click_back_to_menu, wait_confirm=10, after_sleep=1)
        if self._probe_story_sub_page():
            self.transition("event_main", click=self._click_back_to_menu, wait_confirm=10, after_sleep=1)

    def _click_back_to_menu(self):
        back = self._find_back_button()
        if back is None:
            raise WaitFailedException("未找到活动子页面返回按钮")
        self.click_box(back, after_sleep=1)

    def _takeover_event(self):
        try:
            self._ensure_event_menu()
        except WaitFailedException:
            self.log_warning("接管时未能退回活动菜单页（可能是往期活动/档案馆页面），按当前页面继续")
        identity = self._resolve_takeover_identity()
        self._event_identity = identity
        self._identity_authoritative = False
        try:
            if identity:
                self.log_info(f"接管身份推断为 {identity}（只读，不落完成状态）")
            else:
                self.log_info("接管路径未能判定活动身份（可能是日历外的往期活动），按身份未知处理")
            self._run_event_subflows()
        finally:
            self._event_identity = None

    def _probe_event_form(self):
        big = self._probe_entry("签到")
        small = self._entry_box("剧情", patterns=[_STORY_SUB_PATTERN]) is not None
        return big, small

    def _resolve_takeover_identity(self):
        events = self._pending_events(refresh=False)
        if not events:
            self.log_debug("无本地活动清单，接管路径不判定活动身份")
            return None
        big, small = self._probe_event_form()
        if big == small:
            self.log_warning("活动形态判不出（签到印章与加成入口同真同假），接管路径不判定活动身份")
            return None
        matched = [event for event in events if (event.event_type == _BIG_EVENT_TYPE) == big]
        if len(matched) != 1:
            self.log_warning(f"活动候选不唯一（形态命中 {len(matched)} 个，日历共 {len(events)} 个），接管路径不判定活动身份")
            return None
        return event_identity(matched[0].key)

    def _subflow_key(self, label):
        slug = _PER_EVENT_FLOWS.get(label)
        if not slug or not self._event_identity:
            return None
        return event_done_key(self._event_identity, slug)

    def _subflow_completed(self, label):
        key = self._subflow_key(label)
        return key is not None and self.is_done(key, _EVENT_FLOW_PERIOD)

    def _mark_subflow_done(self, label):
        key = self._subflow_key(label)
        if key is None:
            return
        if not self._identity_authoritative:
            self.log_debug(f"{label} 完成状态未落盘（活动身份非权威来源）")
            return
        self.mark_done(key, _EVENT_FLOW_PERIOD)
        self.log_info(f"{label} 完成状态已记录：{key}")

    def _menu_boxes(self):
        boxes = []
        for band in _MENU_BAND_BOXES:
            box = self._optional_box(band)
            if box is not None:
                boxes.append(box)
        return boxes

    def _entry_regions(self, label):
        regions = []
        for extra in _ENTRY_EXTRA_BOXES.get(label, ()):
            box = self._optional_box(extra)
            if box is not None:
                regions.append((box, True))
        return regions + [(box, False) for box in self._menu_boxes()]

    def _entry_box(self, label, patterns=None):
        patterns = _ENTRIES.get(label) if patterns is None else patterns
        if not patterns:
            return None
        for region, extra in self._entry_regions(label):
            boxes = self.ocr(box=region)
            for box in boxes:
                box.name = normalize_roman_numerals(box.name)
            for pattern in patterns:
                matched = find_boxes_by_name(boxes, self.fix_match_regex([pattern]))
                if matched:
                    return self._entry_click_box(matched[0], pattern, extra)
        return None

    def _entry_click_box(self, hit, pattern, extra=False):
        offsets = _ENTRY_EXTRA_CLICK_Y_OFFSET if extra else _ENTRY_CLICK_Y_OFFSET
        offset = offsets.get(pattern.pattern, 0)
        if offset <= 0:
            return hit
        return Box(hit.x, hit.y - int(self.height * offset), hit.width, hit.height,
                   confidence=hit.confidence, name=hit.name)

    def _is_story_main_entry(self, entry):
        name = entry.name
        return isinstance(name, str) and any(pattern.search(name) for pattern in _STORY_MENU_PATTERNS)

    def _wait_menu_ready(self, time_out=6):
        patterns = [p for ps in _ENTRIES.values() for p in ps]
        ready = self.wait_until(
            lambda: any(self.ocr(box=box, match=patterns) for box in self._menu_boxes()),
            time_out=time_out,
            pre_action=lambda: self.dismiss_all_popups(wait_for_popup=False, time_out=2),
            settle_time=1.5,
        )
        if not ready:
            self.log_warning("菜单栏未在预期窗口内就绪（可能为无功能菜单的纯剧情活动）")

    def _probe_entry(self, label):
        patterns = _ENTRIES.get(label) or []
        if not patterns:
            return False
        boxes = self._entry_regions(label)
        if not boxes:
            self.log_warning(f"入口区域特征均未标注: {_MENU_BAND_BOXES}")
            return False
        for region, _ in boxes:
            if self.ocr(box=region, match=list(patterns)):
                return True
        return False

    def _entry_locked(self, entry_box):
        frame = self.frame
        if frame is None:
            return False
        x1, y1 = max(int(entry_box.x), 0), max(int(entry_box.y), 0)
        x2 = min(int(entry_box.x + entry_box.width), frame.shape[1])
        y2 = min(int(entry_box.y + entry_box.height), frame.shape[0])
        if x2 <= x1 or y2 <= y1:
            return False
        roi = frame[y1:y2, x1:x2]
        bright = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)[:, :, 2] >= _ENTRY_LOCK_BRIGHT_V
        ratio = float(bright.mean())
        self.log_debug(f"入口 {entry_box.name} 高亮像素占比 {ratio:.3f}（锁定阈值 {_ENTRY_LOCK_BRIGHT_RATIO}）")
        return ratio < _ENTRY_LOCK_BRIGHT_RATIO

    def _entry_locked_skip(self, label):
        entry = self._entry_box(label)
        if entry is None or not self._entry_locked(entry):
            return False
        self.log_info(f"{label}入口为锁定态（文字可读但点击无效），跳过")
        return True

    def _nav_to_event_main(self):
        if self.is_screen("event_main"):
            return
        if self._probe_event_context():
            self._ensure_event_menu()
            return
        event = self._current_event
        if event is None:
            raise WaitFailedException("不在活动内且无当前活动上下文，无法导航到活动主页")
        self.ensure_screen("lobby")
        self._enter_event_list()
        row = self._locate_event_row(event)
        if row is None:
            raise WaitFailedException(f"未能定位活动 {event.key} 的卡片，无法重入活动主页")
        if not self._enter_event(row):
            raise WaitFailedException(f"重入活动 {event.key} 未确认进入活动主页")

    def _run_event_subflows(self):
        for label in _SUBFLOW_ORDER:
            if not self.is_screen("event_main"):
                self._event_pending = True
                self.log_warning(f"执行 {label} 前不在活动主页，中止剩余子流程")
                return
            if getattr(self, _SUBFLOW_METHODS[label])() is False:
                self._event_pending = True
                self.log_warning(f"{label} 后未确认活动菜单，中止剩余子流程")
                return
        for label in _SKIPPED_ENTRIES:
            if self._probe_entry(label):
                self.log_info(f"探测到 {label}，尚未接入，跳过")

    def _do_checkin(self):
        if not self.config.get("签到"):
            self.log_info("签到未开启，跳过")
            return
        if self._subflow_completed("签到"):
            self.log_info("本活动签到印章本周期已完成，跳过")
            return
        if not self._probe_entry("签到"):
            self.log_info("未探测到签到入口（小活动无此功能），跳过")
            return
        if self._entry_locked_skip("签到"):
            return
        self._checkin_pending = False
        if self.try_step(self._flow_checkin, name="签到", raise_on_fail=False) and not self._checkin_pending:
            self._mark_subflow_done("签到")
        else:
            self._event_pending = True
            self.log_warning("未检测到签到结果")

    def _do_story(self):
        if not self.config.get("剧情") and not self.config.get("扫荡"):
            self.log_info("剧情与扫荡均未开启，跳过")
            return None
        if not self._probe_entry("剧情"):
            self.log_info("未探测到剧情入口，跳过")
            return None
        finished = self.try_step(self._flow_story, name="剧情", raise_on_fail=False)
        if not finished:
            self._event_pending = True
            self.log_warning("剧情子流程多次失败，跳过")
        return self._resume_after_story(finished)

    def _resume_after_story(self, finished):
        if not finished or not self._probe_event_main():
            try:
                if self._probe_event_context():
                    self._ensure_event_menu()
                elif self._current_event is not None and self.is_screen("lobby"):
                    self._nav_to_event_main()
                else:
                    return False
            except WaitFailedException as exc:
                self.log_warning(f"剧情后恢复活动菜单失败，{exc}")
                return False

        def menu_ready():
            if self._probe_event_main() and self._probe_menu_entries():
                return "menu"
            return None

        return bool(self._wait_outcome(menu_ready, time_out=6, interval=0.3, stable=0.4))

    def _do_challenge(self):
        if not self.config.get("挑战"):
            self.log_info("挑战未开启，跳过")
            return
        if not self._probe_entry("挑战"):
            self.log_info("未探测到挑战入口，跳过")
            return
        if self._entry_locked_skip("挑战"):
            return
        if not self.try_step(self._flow_challenge, name="挑战", raise_on_fail=False):
            self._event_pending = True
            self.log_warning("挑战子流程多次失败，跳过")

    def _do_mission(self):
        if not self.config.get("任务"):
            self.log_info("任务未开启，跳过")
            return
        if not self._probe_entry("任务"):
            self.log_info("未探测到任务入口，跳过")
            return
        if self._entry_locked_skip("任务"):
            return
        if not self.try_step(self._flow_mission, name="任务", raise_on_fail=False):
            self._event_pending = True
            self.log_warning("任务子流程多次失败，跳过")

    def _do_shop(self):
        if not self.config.get("商店"):
            self.log_info("商店未开启，跳过")
            return
        if self._subflow_completed("商店"):
            self.log_info("本活动商店本周期已完成，跳过")
            return
        if not self._probe_entry("商店"):
            self.log_info("未探测到商店入口，跳过")
            return
        if self._entry_locked_skip("商店"):
            return
        self._report_result("活动商店", "暂未支持")
