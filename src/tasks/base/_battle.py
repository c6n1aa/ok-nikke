import re
import time
from typing import Literal

from ok.feature.Box import Box, find_boxes_by_name
from ok.task.exceptions import TaskDisabledException

from src.screens import INTERRUPTS
from src.tasks.base._exceptions import InterruptedByDialogException


class BattleMixin:
    _BATTLE_FINISH_ESC_PATTERN = re.compile(r"\bESC\b", re.IGNORECASE)
    _BATTLE_AUTO_BOXES = ("box_battle_auto_aim", "box_battle_auto_burst")

    def wait_battle_finish(
        self, time_out: float = 240, check_interval: float = 3, settle_time: float = 2,
        *, first_check_delay: float | None = None,
    ) -> tuple[Literal["success", "failed"] | None, Box | None]:
        """超时返回 (None, None)，结算点击由任务负责。"""
        deadline = time.time() + time_out
        polls = 0
        auto_checked = False
        while time.time() < deadline:
            delay = first_check_delay if not polls and first_check_delay is not None else check_interval
            if delay > 0:
                self.sleep(delay)
            self.next_frame()
            polls += 1
            self.log_debug(f"战斗轮询第 {polls} 次（每 {check_interval} 秒一帧），已耗时 {time.time() - (deadline - time_out):.0f} 秒。")
            interrupt = self._hit_interrupt()
            if interrupt is not None:
                self.save_failure_screenshot("interrupt")
                reason = "战斗资讯同步失败" if interrupt == "battle_sync_error" else "检测到战斗中断弹窗"
                raise InterruptedByDialogException(reason)
            text_box = self._battle_finish_text_box()
            if text_box is not None and self._esc_visible(text_box):
                confirm = self._stabilize_battle_finish_box(text_box, settle_time=settle_time)
                if confirm is None:
                    continue
                self.log_info("检测到战斗胜利结算界面。")
                return "success", confirm
            statistics = self.find_one("battle_finish_statistics", box="box_battle_finish_bottom_right")
            if statistics is not None:
                confirm = self._stabilize_battle_finish_box(text_box if text_box is not None else statistics, settle_time=settle_time)
                if confirm is None:
                    continue
                self.log_info("检测到战斗胜利结算界面（statistics 兜底）。")
                return "success", confirm
            failed = self.find_one("battle_finish_failed")
            failed_back = self.find_one("battle_finish_failed_back")
            if failed is not None and failed_back is not None:
                failed_back = self._stabilize_battle_finish_box(failed_back, failed=True, settle_time=settle_time)
                if failed_back is None:
                    continue
                self.log_info("检测到战斗失败结算界面。")
                return "failed", failed_back
            if not auto_checked and self._in_battle_page():
                auto_checked = True
                self._enable_battle_auto_once()
        self.save_failure_screenshot("wait_battle_finish")
        self.log_warning(f"等待战斗结束超时（{time_out}秒）。")
        return None, None

    def _in_battle_page(self) -> bool:
        try:
            return self.find_one("battle_pause") is not None
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_debug(f"battle_pause 匹配失败，按未进入战斗界面处理: {e}")
            return False

    def _enable_battle_auto_once(self, max_attempts=3, after_sleep=1):
        for name in self._BATTLE_AUTO_BOXES:
            try:
                box = self.get_box_by_name(name)
            except TaskDisabledException:
                raise
            except Exception as e:
                self.log_debug(f"{name} 区域不可用，跳过开启: {e}")
                continue
            if box is None:
                continue
            for attempt in range(max_attempts):
                try:
                    if self.frame is None:
                        self.next_frame()
                    if self.is_feature_enabled(box):
                        break
                    self.log_info(f"点击开启 {name}（第 {attempt + 1} 次）。")
                    self.click_box(box, after_sleep=after_sleep)
                    self.next_frame()
                except TaskDisabledException:
                    raise
                except Exception as e:
                    self.log_warning(f"开启 {name} 失败，跳过: {e}")
                    break

    def _battle_finish_text_box(self):
        try:
            return self.get_box_by_name("box_battle_finish_text")
        except ValueError:
            return None

    def _esc_visible(self, text_box) -> bool:
        boxes = self._region_ocr_cached(self._ocr_box_key(text_box), text_box)
        return bool(find_boxes_by_name(boxes, self.fix_match_regex(self._BATTLE_FINISH_ESC_PATTERN)))

    def _victory_settle_still_visible(self) -> bool:
        text_box = self._battle_finish_text_box()
        if text_box is not None and self._esc_visible(text_box):
            return True
        try:
            return self.find_one("battle_finish_statistics", box="box_battle_finish_bottom_right") is not None
        except ValueError:
            return False

    def _stabilize_battle_finish_box(self, box, failed=False, settle_time=2):
        self.sleep(settle_time)
        self.next_frame()
        if failed:
            if self.find_one("battle_finish_failed") is None:
                return None
            return self.find_one("battle_finish_failed_back")
        if not self._victory_settle_still_visible():
            return None
        text_box = self._battle_finish_text_box()
        return text_box if text_box is not None else box

    def _battle_sync_error_visible(self):
        frame = self.frame
        if frame is None:
            return False
        h, w = frame.shape[:2]
        sample = frame[int(h * 0.36):int(h * 0.39):4, int(w * 0.46):int(w * 0.54):4, :3]
        return bool(sample.size and (sample > 210).mean() > 0.85 and self.is_screen("battle_sync_error"))

    def _hit_interrupt(self):
        for name in INTERRUPTS.get("features", ()):
            try:
                box = self._find_feature_cached(name)
            except ValueError:
                continue
            if box is not None:
                return name
        for screen in INTERRUPTS.get("screens", ()):
            visible = self._battle_sync_error_visible() if screen == "battle_sync_error" else self.is_screen(screen)
            if visible:
                return screen
        return None
