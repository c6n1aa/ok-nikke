import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import cv2
import numpy as np
from ok.task.exceptions import WaitFailedException

from src.tasks.NikkeBaseTask import NikkeBaseTask  # 导入项目基类，所有任务统一继承它。


class OutpostDefenseTask(NikkeBaseTask):  # 定义歼灭子任务类。

    done_keys = {"outpost_defense": "day"}  # 完成状态：歼灭（日常刷新）。

    def __init__(self, *args, **kwargs):  # 初始化任务元数据与配置。
        super().__init__(*args, **kwargs)  # 必须先调用父类初始化。
        self.name = "歼灭"  # 任务显示名称。
        self.description = "防御前哨基地进行收菜，可选使用珠宝追加次数。"  # 任务说明。
        self.default_config.update({  # 子任务专属设置，独立持久化到 configs/。
            "使用珠宝歼灭次数": 0,  # 使用珠宝进行歼灭的次数。
        })
        self.config_description.update({  # 每个配置项的帮助文本。
            "使用珠宝歼灭次数": "每个游戏日使用珠宝歼灭的总上限（含手动），0 表示仅免费。清除完成状态不重置额度。",
        })

    def _click_outpost_defense(self, time_out=10):
        """进入防御前哨基地页：按 outpost_defense 标注区域中心直接点击入口，不依赖模板匹配/OCR。"""
        start = time.time()  # 记录开始时间，用于超时控制。
        while time.time() - start < time_out:  # 循环直到超时或成功点击。
            try:
                box = self.get_box_by_name("outpost_defense")  # 读取标注区域框（已按当前分辨率缩放）。
                if box is not None:  # 区域框存在则直接点击其中心。
                    self.click_box(box, after_sleep=1)  # 点击歼灭入口并等待界面响应。
                    return True  # 点击成功返回。
            except WaitFailedException:  # 画面暂不可用等情况时忽略并重试。
                pass
            self.sleep(1)  # 等待一帧后重试。
        raise WaitFailedException("未能进入前哨基地歼灭页。")  # 超时仍失败则抛出异常。

    def run(self):  # 子任务执行入口。
        if self.is_done("outpost_defense", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今天已歼灭过，跳过。")  # 记录跳过原因。
            return  # 结束本次执行。
        times = self.config.get("使用珠宝歼灭次数", 0)  # 读取使用珠宝的歼灭次数。
        if times < 0 or times > 10:  # 校验次数是否在合法范围。
            self.log_error(f"歼灭次数 {times} 超出 0-10 范围。")  # 记录非法配置。
            return  # 结束本次执行。
        self.ensure_screen("lobby")  # 先就位游戏大厅（含冷启动引导与弹窗清理），避免游戏仍在加载/登录页就按大厅坐标点击；失败抛 WaitFailedException。
        self._wipe_uncertain = False
        if not self.try_step(self._do_outpost_defense, name="歼灭", raise_on_fail=False):  # 从大厅出发完成整个歼灭子流程，失败恢复回大厅重试。
            self.log_warning("歼灭流程失败，跳过。")  # 记录失败并跳过，不中断整个日常。
            return  # 失败时不标记已完成，留待下次重试。
        if self._wipe_uncertain:
            self._report_result("珠宝歼灭", "待核实")
            return
        self.mark_done("outpost_defense", "day")  # 记录本周期已完成。
        self.log_info("歼灭完成。")  # 记录子流程完成。

    def _do_outpost_defense(self):  # 歼灭入口子流程：从大厅进入、歼灭并领取奖励，由 try_step 整体包裹。
        self._click_outpost_defense(time_out=10)  # 按标注区域中心点击进入前哨基地歼灭页。
        times = self.config.get("使用珠宝歼灭次数", 0)  # 读取使用珠宝的歼灭次数。
        if times == 0:  # 次数为0时执行免费歼灭。
            self._wipe_out_free()  # 免费歼灭一次。
        else:  # 次数大于0时执行珠宝歼灭循环。
            for _ in range(times):  # 按配置次数循环。
                if self._wipe_uncertain or not self._wipe_out_with_gem():
                    break
        self.wait_click_feature("outpost_defense_claim", time_out=10, raise_if_not_found=True, after_sleep=1)  # 点击领取歼灭奖励，弹窗未关会抛异常被 try_step 捕获。
        if not self.dismiss_all_popups(time_out=5):
            raise WaitFailedException("歼灭奖励弹窗未确认关闭")

    def _wipe_out_free(self):  # 免费歼灭子流程。
        self._open_wipe_out_dialog()  # 打开歼灭确认框，免费次数仍在时顺带点掉这次免费歼灭。
        self.click_box("box_wipe_out_close", raise_if_not_found=True, after_sleep=1)  # 点击关闭按钮。
        self.wait_feature("outpost_defense_wipe_out", time_out=10, raise_if_not_found=True)  # 等待回到歼灭页。

    def _gem_day(self):
        return self._period_start("day", self._now_game()).date().isoformat()

    def _gem_budget(self, remaining, reserve=False, day=None):
        """按游戏日原子预占一次额度。待确认时只有游戏次数减少才能解除。"""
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
        crop = frame[box.y:box.y + box.height, box.x:box.x + box.width]
        if not crop.size:
            return None
        gray = cv2.cvtColor(cv2.resize(crop, (184, 152), interpolation=cv2.INTER_CUBIC), cv2.COLOR_BGR2GRAY)
        gray = gray[15:-15, 12:-12]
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
        # 窄体单个数字横向拉宽并重复三次，三份识别结果必须一致。
        digits = cv2.resize(gray[y:y + h, x:x + w], (int(w * 1.6), h), interpolation=cv2.INTER_CUBIC)
        padded = cv2.copyMakeBorder(digits, 15, 15, 7, 7, cv2.BORDER_CONSTANT, value=int(gray[0, 0]))
        strip = cv2.cvtColor(np.tile(padded, (1, 3)), cv2.COLOR_GRAY2BGR)
        return self._parse_wipe_count(self.ocr(frame=strip), w)

    @staticmethod
    def _parse_wipe_count(texts, width):
        # 同一框内也可能读出「10 10 10」，只合并空白，保留其它字符供校验。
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
            status = self._gem_budget(remaining, reserve=True, day=day)
            if status != "allowed":
                self._wipe_uncertain = status == "pending"
                self.log_info("珠宝歼灭已达当日上限。" if status == "limit" else "上次珠宝歼灭待核实。")
                return False
            self._wipe_uncertain = True
            self.wait_click_feature("wipe_out_with_gem", time_out=10, raise_if_not_found=True, after_sleep=1)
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
        if self.find_one("wipe_out_confirm") is not None:
            return None
        if self.find_one("wipe_out_with_gem") is not None:
            return "gem"
        box = self.get_box_by_name("wipe_out")
        frame = self.frame
        if frame is None:
            return None
        # 免费按钮左侧为纯色，付费按钮在该区域显示珠宝和价格。
        price = frame[box.y + box.height // 4:box.y + 3 * box.height // 4,
                      box.x + box.width // 10:box.x + box.width // 3]
        if not price.size or price.std(axis=(0, 1)).max() > 15 or not self.is_feature_enabled(box):
            return None
        if self._wipe_count() != "11":
            return None
        if self.ocr(box=box, match=re.compile(r"进行歼灭|進行殲滅|Wipe\s*Out|一括掃討|無料|免费|免費|Free", re.I)):
            return "free"
        return None

    def _open_wipe_out_dialog(self):
        self.wait_click_feature("outpost_defense_wipe_out", time_out=10, raise_if_not_found=True, after_sleep=1)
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

    def validate_config(self, key, value):  # 配置校验入口。
        if key == "使用珠宝歼灭次数":  # 只校验歼灭次数。
            if not isinstance(value, int) or value < 0 or value > 10:  # 次数必须是0-10的整数。
                return "使用珠宝歼灭次数必须在 0 到 10 之间。"  # 返回非法提示。
        return None  # 未命中校验规则：返回 None 表示通过。
