import re
import unicodedata

from ok.task.exceptions import WaitFailedException

from src import event_stage
from src.tasks.event._const import (
    _BATTLE_AFTER_SLEEP,
    _SD_ARRIVE_TIMEOUT,
    _STAGE_DETAIL_BATTLE_BOX,
    _STAGE_ENTER_TIMEOUT,
    _STORY_BATTLE_TIMEOUT,
    _STORY_FIELD_CHANGED_FEATURE,
    _STORY_FIELD_CHANGED_WAIT,
    _STORY_MAX_BATTLES,
    _STORY_MAX_PUSH_ROUNDS,
    _STORY_MENU_PATTERNS,
    _STORY_MODES,
    _SWEEP_CLOSE_FEATURE,
    _SWEEP_QUICK_BOX,
    _SWEEP_STAGE_DEFAULT,
)

_DETAIL_ID = re.compile(r"(?<!\d)1\s*[-–—]\s*([0-9Il|Oo]{1,2})(?=(?i:EVENT)\b|[^a-zA-Z0-9|]|$)")


class EventStoryMixin:
    def _flow_story(self):
        self._nav_to_event_main()
        mode = self.config.get("剧情模式", _STORY_MODES[0])
        if mode != _STORY_MODES[0]:
            self.log_info(f"剧情模式 {mode} 暂未支持，按页面当前难度继续")
        self._enter_stage_page()
        if self.config.get("剧情"):
            for round_index in range(1, _STORY_MAX_PUSH_ROUNDS + 1):
                if round_index > 1:
                    self.log_info(f"第 {round_index} 轮推图：重新识别菜单页并进入关卡页")
                    self._enter_stage_page()
                if self._push_stages():
                    break
            else:
                self._event_pending = True
                self.log_warning(f"推图达到轮次上限 {_STORY_MAX_PUSH_ROUNDS} 轮，停止推图")
                return
        if self.config.get("扫荡"):
            self._sweep_stage(self.config.get("扫荡关卡", _SWEEP_STAGE_DEFAULT))
        try:
            self._ensure_event_menu()
        except WaitFailedException:
            self._event_pending = True
            self.log_warning("剧情收尾未能退回活动菜单页（可能是往期活动/档案馆页面），按当前页面继续")

    def _enter_stage_page(self):
        entry = self._entry_box("剧情")
        if entry is None:
            raise WaitFailedException("未找到剧情入口")
        if self._is_story_main_entry(entry):
            self._enter_story_sub_page()
            entry = self._entry_box("剧情")
            if entry is None:
                raise WaitFailedException("剧情子页面内未找到剧情入口")
        self.transition("event_stage_page", box=entry, wait_confirm=10, after_sleep=1)

    def _push_stages(self):
        self._prepare_stage_list()
        if not self._open_pushable_stage():
            return True
        for _ in range(_STORY_MAX_BATTLES):
            self._skip_story_if_present()
            if self._field_changed_stop():
                return False
            result, confirm_box = self.wait_battle_finish(time_out=_STORY_BATTLE_TIMEOUT)
            if result is None:
                if self._field_changed_stop():
                    return False
                raise WaitFailedException("等待活动关卡战斗结束超时")
            if result == "failed":
                self._event_pending = True
                self.log_warning("活动关卡战斗失败")
            else:
                next_box = self._optional_box("box_battle_finish_next_stage")
                if next_box is not None and self.is_feature_enabled(next_box):
                    self.log_info("结算界面「下一关」可用，继续推进")
                    self.click_box(next_box, after_sleep=_BATTLE_AFTER_SLEEP)
                    if self._field_changed_stop():
                        return False
                    continue
            self.click_box(confirm_box, after_sleep=_BATTLE_AFTER_SLEEP)
            landing = self._after_story_result()
            if landing == "area":
                return False
            if landing != "battle":
                break
        else:
            self._event_pending = True
            self.log_warning(f"连续战斗达到上限 {_STORY_MAX_BATTLES} 场，停止推图")
        self.assert_screen("event_stage_page", time_out=15)
        return True

    def _field_changed_stop(self, time_out=_STORY_FIELD_CHANGED_WAIT):
        if not self.feature_exists(_STORY_FIELD_CHANGED_FEATURE):
            return self._stop_on_event_area_page()
        hit = self._wait_field_changed_hit(time_out)
        if hit is not None:
            self.log_info("识别到活动地区切换提示，点击返回活动地区页")
            self.click_box(hit, after_sleep=_BATTLE_AFTER_SLEEP)
            return True
        return self._stop_on_event_area_page()

    def _stop_on_event_area_page(self):
        if not self._probe_event_main():
            return False
        self.log_info("已回到活动地区页（关卡流程结束），按换地区收尾，重新进关卡页再推一轮")
        return True

    def _wait_field_changed_hit(self, time_out):
        try:
            hit = self.find_one(_STORY_FIELD_CHANGED_FEATURE)
            if hit is not None or self._in_battle_page():
                return hit
            return self.wait_feature(_STORY_FIELD_CHANGED_FEATURE, time_out=time_out, settle_time=0,
                                     raise_if_not_found=False,
                                     post_action=self._story_poll_throttle)
        except ValueError:
            return None

    def _open_pushable_stage(self):
        box = self._stage_list_box()
        rows = self._stage_rows(box) if box is not None else []
        opened = self._open_first_pushable(rows)
        if opened is None:
            self._prepare_stage_list()
            rows = self._stage_rows()
            opened = self._open_first_pushable(rows)
            if opened is None:
                raise WaitFailedException("难度栏仍在变化，无法确认关卡位置")
        if opened:
            return True
        if not rows:
            self._event_pending = True
            self.log_warning("当前屏未解析出任何关卡行（OCR 漏检或页面未就绪），推图结束")
            return False
        self.log_info("当前屏没有可推的关卡（已全通或未开放），推图结束")
        return False

    def _open_first_pushable(self, rows):
        layout = self._stage_layout()
        for row in reversed(rows):
            if row.stage_id is None:
                continue
            if layout is not None and self._region_changed(layout, self._stage_layout()):
                self.log_debug("难度栏已变化，放弃旧关卡坐标")
                return None
            opened = self._open_row_for_push(row)
            if opened:
                return True
            if opened is None:
                return False
        return False

    def _open_row_for_push(self, row):
        self.click_box(self._row_box(row), after_sleep=2)
        landing = self._stage_landing()
        if landing == "list":
            self.log_info(f"{row.stage_id} 点开后仍停在关卡列表（已通关不可重复挑战或未解锁），试上一行")
            return False
        if landing == "flow":
            self.log_info(f"{row.stage_id} 点开后直接进入关卡流程（剧情/战斗），按当前进度关推进")
            return True
        if landing is None:
            self._event_pending = True
            self.log_warning(f"{row.stage_id} 点开后未识别到关卡流程落点（详情页/剧情/战斗/列表），停止找关卡")
            return None
        battle_box = self._optional_box(_STAGE_DETAIL_BATTLE_BOX)
        if battle_box is None:
            self._event_pending = True
            self.log_warning(f"缺少区域特征 {_STAGE_DETAIL_BATTLE_BOX}，推图结束")
            self._close_stage_detail()
            return None
        if not self.is_feature_enabled(battle_box):
            self.log_info(f"{row.stage_id} 详情页「战斗」为灰白禁用态，试上一行")
            self._close_stage_detail()
            return False
        self.log_info(f"{row.stage_id} 详情页「战斗」可用，点击进入战斗")
        self.click_box(battle_box, after_sleep=2)
        return True

    @staticmethod
    def _detail_ids(texts):
        return {stage for text in texts
                for number in _DETAIL_ID.findall(unicodedata.normalize("NFKC", text))
                for stage in event_stage.stage_id_candidates(f"1-{number}")}

    def _detail_stage_id(self):
        title = self.box_of_screen_scaled(2560, 1440, 874, 758, 1220, 841, hcenter=True)
        ids = self._detail_ids(block.text for block in self._ocr_region(title))
        if not ids:
            words = self.ocr(x=0.32, y=0.5, to_x=0.68, to_y=0.66)
            ids = self._detail_ids(word.name for word in words)
        return ids.pop() if len(ids) == 1 else None

    def _sweep_button(self, quick_box):
        def probe():
            if not self._detail_page_open() or self._list_area_frame(quick_box) is None:
                return None
            if self.is_feature_enabled(quick_box):
                return "enabled"
            if self.ocr(x=0.49, y=0.79, to_x=0.68, to_y=0.91,
                        match=re.compile(r"快速战斗|快速戰鬥|速战速决|QUICK.*BATTLE|クイック戦闘|簡易戦闘", re.I)):
                return "disabled"
            return None

        state = self._wait_outcome(probe, time_out=_STAGE_ENTER_TIMEOUT, stable=1.5)
        if state is None:
            raise WaitFailedException("快速战斗按钮状态不稳定")
        return state == "enabled"

    def _sweep_landing(self):
        if self._detail_page_open():
            return "detail"
        if self.is_screen("event_stage_page"):
            return "list"
        return None

    def _sweep_stage(self, stage_id):
        layout = self._prepare_stage_list()
        row = self._locate_stage_row(stage_id)
        if layout is not None and self._region_changed(layout, self._stage_layout()):
            raise WaitFailedException("难度栏已变化，放弃旧扫荡坐标")
        if row is None:
            self._event_pending = True
            self.log_warning(f"未定位到扫荡目标 {stage_id}，跳过扫荡")
            return
        self.click_box(self._row_box(row), after_sleep=2)
        if not self.wait_feature(_SWEEP_CLOSE_FEATURE, time_out=_STAGE_ENTER_TIMEOUT, raise_if_not_found=False):
            self._event_pending = True
            self.log_info(f"{stage_id} 未进入关卡详情页，跳过扫荡")
            return
        actual = self._detail_stage_id()
        if actual != stage_id or row.source != event_stage.SOURCE_NUMBER:
            actual = self._wait_outcome(self._detail_stage_id, time_out=_STAGE_ENTER_TIMEOUT, stable=0.4)
        if actual != stage_id:
            self._event_pending = True
            self.log_warning(f"扫荡目标 {stage_id} 与详情 {actual or '未知'} 未能核对，停止本次扫荡")
            self.save_failure_screenshot("扫荡关卡核对")
            self._close_stage_detail()
            return
        quick_box = self._optional_box(_SWEEP_QUICK_BOX)
        if quick_box is None:
            self._event_pending = True
            self.log_warning(f"缺少区域特征 {_SWEEP_QUICK_BOX}，跳过扫荡")
            self._close_stage_detail()
            return
        if not self._sweep_button(quick_box):
            self.log_info(f"{stage_id} 快速战斗不可用，结束扫荡")
            self._close_stage_detail()
            return
        result = self._run_quick_battle(quick_box, label=f"扫荡 {stage_id}")
        landing = self._wait_outcome(self._sweep_landing, time_out=15, stable=0.5)
        if landing is None:
            raise WaitFailedException("扫荡结算后未确认详情页或关卡列表")
        if landing == "detail":
            self._close_stage_detail()
        if result != "success":
            self._event_pending = True

    def _story_entry_boxes(self):
        entries = []
        for pattern in _STORY_MENU_PATTERNS:
            box = self._entry_box("剧情", patterns=[pattern])
            if box is not None:
                entries.append(box)
        return entries

    def _enter_story_sub_page(self):
        for entry_box in self._story_entry_boxes():
            if self._entry_locked(entry_box):
                self.log_info(f"{entry_box.name} 亮度判据为锁定态（整行灰暗），跳过并尝试下一个剧情入口")
                continue
            if self._try_enter_story_sub_page(entry_box):
                return
            if not self.is_screen("event_main"):
                self._ensure_event_menu()
        raise WaitFailedException("STORY 入口均不可用（章节未开放或页面结构变化）")

    def _try_enter_story_sub_page(self, entry_box):
        self.click_box(entry_box, after_sleep=2)
        ready = self.wait_until(lambda: self._story_sub_entry_ready(),
                                time_out=_SD_ARRIVE_TIMEOUT, settle_time=1.5)
        if not ready:
            self.log_warning(f"{entry_box.name} 点开后未进入剧情子页面（章节未开放/不可用）")
        return ready

    def _story_sub_entry_ready(self):
        entry = self._entry_box("剧情")
        return entry is not None and not self._is_story_main_entry(entry)
