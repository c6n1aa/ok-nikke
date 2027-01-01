import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import cv2
import numpy as np
from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException

from src.tasks.NikkeBaseTask import NikkeBaseTask


class OutpostDefenseTask(NikkeBaseTask):
    done_keys = {"outpost_defense": "day"}
    _WIPE_ENTRY_X_VARIANCE = 0.015
    _WIPE_FREE_LABEL = re.compile(r"进行歼灭|進行殲滅|Wipe\s*Out|一括掃討|無料|免费|免費|Free", re.I)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "歼灭"
        self.description = "防御前哨基地进行收菜，可选使用珠宝追加次数。"
        self.default_config.update({
            "使用珠宝歼灭次数": 0,
        })
        self.config_type["使用珠宝歼灭次数"] = {"min": 0, "max": 10}
        self.config_description.update({
            "使用珠宝歼灭次数": "每个游戏日使用珠宝歼灭的总上限（含手动），0 表示仅免费。清除完成状态不重置额度。",
        })

    def _click_outpost_defense(self, time_out=10):
        start = time.time()
        while time.time() - start < time_out:
            try:
                box = self.get_box_by_name("outpost_defense")
                if box is not None:
                    self.click_box(box, after_sleep=1)
                    return True
            except WaitFailedException:
                pass
            self.sleep(1)
        raise WaitFailedException("未能进入前哨基地歼灭页。")

    def run(self):
        if self.is_done("outpost_defense", "day"):
            self.log_info("今天已歼灭过，跳过。")
            return
        times = self.config.get("使用珠宝歼灭次数", 0)
        if times < 0 or times > 10:
            self.log_error(f"歼灭次数 {times} 超出 0-10 范围。")
            return
        self.ensure_screen("lobby")
        self._wipe_uncertain = False
        if not self.try_step(self._do_outpost_defense, name="歼灭", raise_on_fail=False):
            self.log_warning("歼灭流程失败，跳过。")
            return
        if self._wipe_uncertain:
            self._report_result("珠宝歼灭", "未完成")
            return
        self.mark_done("outpost_defense", "day")
        self.log_info("歼灭完成。")

    def _do_outpost_defense(self):
        self._click_outpost_defense(time_out=10)
        times = self.config.get("使用珠宝歼灭次数", 0)
        if times == 0:
            self._wipe_out_free()
        else:
            for _ in range(times):
                if self._wipe_uncertain or not self._wipe_out_with_gem():
                    break
        self.wait_click_feature("outpost_defense_claim", time_out=10, raise_if_not_found=True, after_sleep=1)
        if not self.dismiss_all_popups(time_out=5):
            raise WaitFailedException("歼灭奖励弹窗未确认关闭")

    @staticmethod
    def _visible_wipe_entry(area):
        # 二级弹窗下的背景盾牌仍能通过归一化模板匹配。
        return area if area.size and np.median(area) >= 140 else np.zeros_like(area)

    def _wait_wipe_entry(self):
        return self.wait_feature("outpost_defense_wipe_out", horizontal_variance=self._WIPE_ENTRY_X_VARIANCE,
                                 frame_processor=self._visible_wipe_entry, time_out=10, raise_if_not_found=True)

    def _wipe_out_free(self):
        self._open_wipe_out_dialog()
        self.click_box("box_wipe_out_close", raise_if_not_found=True, after_sleep=1)
        self._wait_wipe_entry()

    def _gem_day(self):
        return self._period_start("day", self._now_game()).date().isoformat()

    def _gem_budget(self, remaining, reserve=False, day=None):
        """同一游戏日内，只有剩余次数减少才能解除待确认状态，避免重复消耗珠宝。"""
        day = day or self._gem_day()
        if not 0 <= remaining <= 10 or day != self._gem_day():
            return "pending"
        path = Path(self.config.config_file).with_name("outpost_gem_budget.sqlite3")
        with closing(sqlite3.connect(path, timeout=2)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS budget (day TEXT PRIMARY KEY, used INTEGER NOT NULL, pending INTEGER)")
            row = db.execute("SELECT used, pending FROM budget WHERE day=?", (day,)).fetchone()
            used, pending = row or (0, None)
            if pending is not None and remaining >= pending:
                return "pending"
            used = max(used + int(pending is not None), 10 - remaining)
            allowed = used < self.config.get("使用珠宝歼灭次数", 0)
            pending = remaining if reserve and allowed else None
            db.execute("INSERT OR REPLACE INTO budget VALUES (?, ?, ?)", (day, used, pending))
            return "allowed" if allowed else "limit"

    def _wipe_count(self):
        box = self.get_box_by_name("wipe_out_count")
        frame = self.frame
        if frame is None:
            return None
        pad = box.width // 2
        strip = frame[box.y:box.y + box.height, max(0, box.x - pad):box.x + box.width + pad]
        if not strip.size:
            return None
        dark = cv2.threshold(cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY), 140, 255, cv2.THRESH_BINARY_INV)[1]
        contours, _ = cv2.findContours(dark, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        badges = [x for x, _, w, h in map(cv2.boundingRect, contours)
                  if 0.85 * box.width <= w <= 1.1 * box.width and h >= 0.9 * box.height]
        if len(badges) != 1:
            return None
        left = badges[0]
        crop = strip[:, left:left + box.width]
        gray = cv2.cvtColor(cv2.resize(crop, (184, 152), interpolation=cv2.INTER_CUBIC), cv2.COLOR_BGR2GRAY)
        gray = gray[15:-15, 24:-24]
        if int(gray.max()) < 160:
            return None
        mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
        x, y, w, h = cv2.boundingRect(mask)
        if not 55 <= h <= 110 or not 8 <= w <= 85:
            return None
        if 38 <= w <= 49:
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            bars = [cv2.boundingRect(c) for c in contours]
            if len(bars) == 2 and all(8 <= width <= 23 and height >= h * 0.85 for _, _, width, height in bars):
                return "11"
            if len(bars) == 1 and self._has_joined_ones(mask[y:y + h, x:x + w]):
                return "11"
        digits = cv2.resize(gray[y:y + h, x:x + w], (int(w * 1.6), h), interpolation=cv2.INTER_CUBIC)
        gap = 10 if w >= 40 else 7
        padded = cv2.copyMakeBorder(digits, 15, 15, gap, gap, cv2.BORDER_CONSTANT, value=int(gray[0, 0]))
        strip = cv2.cvtColor(np.tile(padded, (1, 3)), cv2.COLOR_GRAY2BGR)
        return self._parse_wipe_count(self.ocr(frame=strip), w)

    @staticmethod
    def _has_joined_ones(mask):
        # 缩放后两个 1 的顶部可能粘连，保留底部以排除闭合的 0。
        lower = mask[mask.shape[0] // 5:]
        contours, _ = cv2.findContours(lower, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if len(contours) != 2:
            return False
        left, right = sorted(cv2.boundingRect(c) for c in contours)
        if abs(left[2] - right[2]) > 2 or left[0] + left[2] >= right[0]:
            return False
        return all(
            8 <= width <= 16 and height >= lower.shape[0] * 0.98
            and cv2.countNonZero(lower[:, x:x + width]) >= lower.shape[0] * width * 0.8
            for x, _, width, height in (left, right)
        )

    @staticmethod
    def _parse_wipe_count(texts, width):
        value = re.sub(r"\s+", "", "".join(item.name for item in texts))
        match = re.fullmatch(r"(10|[0-9])\1\1", value)
        if match and all(t.confidence >= 0.9 for t in texts) and (width >= 40) == (match[1] == "10"):
            return match[1]
        return None

    def _remaining(self):
        value = self._wait_outcome(self._wipe_count, time_out=5, stable=0.4)
        return int(value) if value is not None else None

    def _wipe_out_with_gem(self):
        state = self._open_wipe_out_dialog()
        more = state == "gem" and self._submit_gem()
        self.click_box("box_wipe_out_close", raise_if_not_found=True, after_sleep=1)
        return more

    def _submit_gem(self):
        try:
            day = self._gem_day()
            remaining = self._remaining()
            if remaining is None or remaining > 10:
                self._wipe_uncertain = True
                self.log_warning("未确认珠宝歼灭剩余次数，本轮未提交付费操作")
                self.save_failure_screenshot("珠宝歼灭提交前次数")
                return False
            gem = self._wipe_action()
            if gem is None or gem.name != "wipe_out_with_gem":
                raise WaitFailedException("提交前未确认珠宝歼灭按钮")
            status = self._gem_budget(remaining, reserve=True, day=day)
            if status != "allowed":
                self._wipe_uncertain = status == "pending"
                self.log_info("珠宝歼灭已达当日上限。" if status == "limit" else "上次珠宝歼灭结果不明，本轮已跳过。")
                return False
            self._wipe_uncertain = True
            self.click_box(gem, after_sleep=1)
            confirm = self.wait_feature("wipe_out_confirm", time_out=10, raise_if_not_found=True)
            if day != self._gem_day():
                raise WaitFailedException("游戏日已切换，取消确认")
            self.click_box(confirm, after_sleep=1)
            if not self.dismiss_all_popups(time_out=10):
                return False
            after = self._remaining()
            if after != remaining - 1:
                self.log_warning(f"珠宝歼灭剩余次数未核实，操作前 {remaining}，操作后 {after}")
                self.save_failure_screenshot("珠宝歼灭提交后次数")
                return False
            status = self._gem_budget(after, day=day)
            self._wipe_uncertain = status == "pending"
            return status == "allowed"
        except (OSError, sqlite3.Error) as exc:
            self._wipe_uncertain = True
            self.log_warning(f"无法核实珠宝额度，停止追加：{exc}")
            raise WaitFailedException("珠宝额度读写失败") from exc

    def _wipe_kind(self):
        action = self._wipe_action()
        if action is None:
            return None
        return {"wipe_out_with_gem": "gem", "wipe_out": "free"}.get(action.name)

    @staticmethod
    def _wipe_gem_region(button):
        return Box(button.x + button.width / 16, button.y, button.width * 3 / 16, button.height,
                   name="wipe_gem_region")

    def _wipe_action(self):
        if self.find_one("wipe_out_confirm") is not None:
            return None
        box = self.get_box_by_name("wipe_out")
        frame = self.frame
        if frame is None or not self.is_feature_enabled(box, colorfulness_thresh=0.5):
            return None
        region = self._wipe_gem_region(box)
        gem = self.find_one("wipe_out_with_gem", box=region)
        if gem is None:
            gem = self.find_scaled_template(
                "wipe_out_with_gem", "assets/template/common/wipe_out_gem.png",
                ref_width=1964, ref_height=1105, box=region,
            )
        if gem is not None:
            return gem
        price = frame[box.y + box.height // 4:box.y + 3 * box.height // 4,
                      box.x + box.width // 10:box.x + box.width // 3]
        if not price.size or price.std(axis=(0, 1)).max() > 15:
            return None
        if self._wipe_count() != "11":
            return None
        if any(self._WIPE_FREE_LABEL.search(item.name) for item in self._ocr_region_upscaled(box)):
            return box
        return None

    def _open_wipe_out_dialog(self):
        self.click_box(self._wait_wipe_entry(), raise_if_not_found=True, after_sleep=1)
        state = self._wait_outcome(self._wipe_kind, time_out=5, stable=0.4)
        if state == "free":
            self.click_box("wipe_out", raise_if_not_found=True, after_sleep=1)
            if not self.dismiss_all_popups(time_out=5):
                raise WaitFailedException("免费歼灭奖励弹窗未确认关闭")
            state = self._wait_outcome(self._wipe_kind, time_out=5, stable=0.4)
        if state is None and self._remaining() == 0:
            return "empty"
        if state != "gem":
            raise WaitFailedException("无法确认歼灭弹窗状态")
        return state

    def validate_config(self, key, value):
        if key == "使用珠宝歼灭次数":
            if not isinstance(value, int) or value < 0 or value > 10:
                return "使用珠宝歼灭次数必须在 0 到 10 之间。"
        return None
