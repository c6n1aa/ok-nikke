import re

import cv2
from ok.task.exceptions import WaitFailedException

from src.tasks.NikkeBaseTask import NikkeBaseTask


class HarvestTask(NikkeBaseTask):
    done_keys = {"harvest": "day", "pass": "day"}

    _RED_DOT_TEMPLATE = 'assets/template/common/badge.png'
    _PASS_ENTRY_FEATURES = ("pass_switch", "pass_selector")
    _PASS_DOT_TO_CENTER = 48
    _PASS_SWIPE_LIMIT = 8
    _PASS_FLICK_STEPS = 20
    _PASS_FLICK_STEP_SLEEP = 0.01
    _PASS_TAB_PATTERNS = (re.compile("奖励", re.IGNORECASE), re.compile("任务", re.IGNORECASE))
    _PASS_TAB_OCR_BOX = (0.25, 0.20, 0.75, 0.44)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "收获"
        self.description = "收取友情点、邮箱与PASS奖励。"
        self.default_config.update({
            "收获友情点": True,
            "收取邮箱": True,
            "PASS": True,
        })
        self.config_description.update({
            "收获友情点": "是否点击好友送礼并收取友情点。",
            "收取邮箱": "是否收取邮箱中的奖励。",
            "PASS": "是否收取PASS（活动/任务通行证）奖励。",
        })

    def run(self):
        self.run_harvest()
        self.run_pass()

    def _harvest_enabled(self):
        return self.config.get("收获友情点") or self.config.get("收取邮箱")

    def is_completed(self):
        checks = []
        if self._harvest_enabled():
            checks.append(self.is_done("harvest"))
        if self.config.get("PASS"):
            checks.append(self.is_done("pass"))
        return bool(checks) and all(checks)

    def run_harvest(self):
        if not self._harvest_enabled():
            return
        if self.is_done("harvest", "day"):
            self.log_info("今天已收获过，跳过。")
            return
        self.ensure_screen("lobby")
        completed = True
        if self.config.get("收获友情点"):
            if not self.try_step(self._collect_friend, name="收获友情点", raise_on_fail=False):
                completed = False
                self.log_warning("友情点收取失败，跳过。")
        if self.config.get("收取邮箱"):
            if not self.try_step(self._collect_mailbox, name="收取邮箱", raise_on_fail=False):
                completed = False
                self.log_warning("邮箱收取失败，跳过。")
        if not completed:
            return
        self.mark_done("harvest", "day")
        self.log_info("收获完成。")

    def run_pass(self):
        if not self.config.get("PASS"):
            self._report_result("PASS", "已跳过")
            return
        if self.is_done("pass", "day"):
            self.log_info("今天已收取PASS，跳过。")
            return
        if not self.ensure_screen("lobby", raise_on_fail=False):
            self._report_result("PASS", "执行失败")
            self.log_error("未能进入游戏大厅，中止PASS收取。")
            return
        self._pass_pending = False
        if not self.try_step(self._combined_step, name="PASS", raise_on_fail=False):
            return
        if self._pass_pending:
            self._report_result("PASS", "待核实")
            return
        self.mark_done("pass", "day")
        self.log_info("PASS 检查结束。")

    def _collect_friend(self):
        self.wait_click_feature("friend", box=self._lobby_right_panel(), time_out=10, raise_if_not_found=True,
                                after_sleep=1)
        self.wait_feature("friend_close", time_out=10, raise_if_not_found=True)
        gift_box = self.get_box_by_name("box_friend_gift_feature")
        if self.wait_until(lambda: self.is_feature_enabled(gift_box), time_out=5, raise_if_not_found=False):
            self.click_box(gift_box, after_sleep=1)
            self.wait_click_feature("friend_modal_confirm", time_out=10, raise_if_not_found=True, after_sleep=1)
            self.wait_until(lambda: not self.is_feature_enabled(gift_box), time_out=10, raise_if_not_found=True)
        self.wait_click_feature("friend_close", time_out=10, raise_if_not_found=True, after_sleep=1)

    def _collect_mailbox(self):
        self.wait_click_feature("mailbox", time_out=10, raise_if_not_found=True, after_sleep=1)
        self.wait_feature("mailbox_close", time_out=10, raise_if_not_found=True)
        claim_box = self.get_box_by_name("box_mailbox_claim_feature")
        if self.wait_until(lambda: self.is_feature_enabled(claim_box), time_out=5, raise_if_not_found=False):
            self.click_box(claim_box, after_sleep=1)
            self.dismiss_all_popups(time_out=10)
            self.wait_until(lambda: not self.is_feature_enabled(claim_box), time_out=10, raise_if_not_found=True)
        if self.find_one("mailbox_close") is not None:
            self.wait_click_feature("mailbox_close", time_out=10, raise_if_not_found=True, after_sleep=1)
        self.wait_until(lambda: self.find_one("mailbox_close") is None, time_out=10,
                        raise_if_not_found=True)

    def _combined_step(self):
        multi = self._pass_multi()
        swipes = 0
        while True:
            opened, swipes = self._open_pass_modal(swipes, multi)
            if not opened:
                break
            if not self._claim_pass_modal():
                raise WaitFailedException("PASS 模态窗未关闭")
            if not multi:
                break
            if swipes >= self._PASS_SWIPE_LIMIT:
                self._pass_pending = True
                self.log_warning(f"PASS 翻页达到上限（{self._PASS_SWIPE_LIMIT}），停止查找。")
                break
            self._swipe_pass_page()
            swipes += 1

    def _find_pass_icon(self):
        for name in self._PASS_ENTRY_FEATURES:
            icon = self._find_lobby_right_entry(name)
            if icon is not None:
                return icon
        return None

    def _pass_multi(self):
        return self._find_pass_icon() is not None

    def _pass_click_offset(self):
        scale = self._ref_scale()
        return round(self._PASS_DOT_TO_CENTER * (scale if scale > 0 else 1.0))

    def _pass_click_point(self, red_dot):
        area = self.get_box_by_name("box_pass_area")
        return area.x + area.width // 2, red_dot.y + red_dot.height // 2 + self._pass_click_offset()

    def _pass_banner(self):
        frame = self.frame
        if frame is None:
            return None
        icon = self._find_pass_icon()
        if icon is None:
            return None
        y = int(icon.y + icon.height / 2)
        h, w = frame.shape[:2]
        crop = frame[max(0, y - h // 40):y + h // 40, int(icon.x + icon.width):int(w * 0.99)]
        if not crop.size or crop.std() < 10:
            return None
        return cv2.resize(crop, (40, 12), interpolation=cv2.INTER_AREA)

    @staticmethod
    def _same_pass(a, b):
        return a is not None and b is not None and cv2.absdiff(a, b).mean() < 8

    def _open_pass_modal(self, swipes, multi):
        red_dot = self.find_red_dot("box_pass_badge", template_path=self._RED_DOT_TEMPLATE, use_color_fallback=False)
        first = last = self._pass_banner() if multi and red_dot is None else None
        stalled = changes = 0
        while red_dot is None and multi and swipes < self._PASS_SWIPE_LIMIT:
            self._swipe_pass_page()
            swipes += 1
            red_dot = self.find_red_dot("box_pass_badge", template_path=self._RED_DOT_TEMPLATE, use_color_fallback=False)
            if red_dot is None:
                current = self._pass_banner()
                if self._same_pass(last, current):
                    stalled += 1
                    if stalled >= 2:
                        self._pass_pending = True
                        self.log_warning("PASS 连续两次未翻动，停止查找。")
                        return False, swipes
                elif current is not None and last is not None:
                    stalled = 0
                    changes += 1
                    if changes >= 2 and self._same_pass(first, current):
                        self._report_result("PASS 已遍历一圈", "无需执行")
                        return False, swipes
                last = current
        if red_dot is None:
            if multi and swipes >= self._PASS_SWIPE_LIMIT:
                self._pass_pending = True
                self.log_warning(f"PASS 翻页达到上限（{self._PASS_SWIPE_LIMIT}），停止查找。")
            else:
                self._report_result("PASS 无可领取奖励", "无需执行")
            return False, swipes
        self.click(*self._pass_click_point(red_dot), after_sleep=1)
        if self.wait_ocr(box=self._pass_tab_box(), match=list(self._PASS_TAB_PATTERNS), time_out=5,
                         raise_if_not_found=False) is None:
            raise WaitFailedException("PASS 模态框未打开")
        return True, swipes

    def _pass_tab_box(self):
        return self.box_of_screen(*self._PASS_TAB_OCR_BOX, name="pass_tab_area")

    def _pass_panel_opened(self):
        return bool(self.ocr(box=self._pass_tab_box(), match=list(self._PASS_TAB_PATTERNS)))

    def _swipe_pass_page(self):  # 点击 PASS 徽章先按住 0.5 秒，再沿 x 轴加速向左滑动（flick 手感），切换当前显示的 PASS。
        icon = self._find_pass_icon()  # 切换图标与横幅同高中心：用它取拖拽的垂直位置。
        if icon is None:  # 图标缺失说明当前不是多 PASS 布局，翻页无意义。
            raise WaitFailedException("未找到 PASS 切换图标，无法翻页")  # 抛异常交由 try_step 恢复回大厅重试。
        area = self.get_box_by_name("box_pass_area")  # 拖拽起点的水平位置仍取 box_pass_area 中心（实测该落点能触发翻页）。
        x1 = area.x + area.width // 2  # 滑动起点：横幅点击区水平中心。
        y = icon.y + icon.height // 2  # 滑动垂直位置：切换图标中心（即横幅中心）。
        x2 = int(self.width * 0.5)  # 滑动终点：向左滑动约半个屏宽完成翻页。
        self.mouse_down(x1, y)  # 在徽章处按下鼠标不松开。
        for i in range(1, self._PASS_FLICK_STEPS + 1):  # 平方加速曲线插值拖动：起始慢、越滑越快，模拟真实翻页 flick 手感（框架 swipe 为匀速线性插值，无法模拟）。
            progress = (i / self._PASS_FLICK_STEPS) ** 3  # 加速进度（ease-in），终点达到最高速度。
            self.move(round(x1 + (x2 - x1) * progress), y)  # 按加速曲线移动鼠标。
            self.sleep(self._PASS_FLICK_STEP_SLEEP)  # 每步 10ms 停顿。
        self.mouse_up()  # 终点以最高速度松开，完成翻页。
        self.sleep(1.8)  # 等待翻页动画停稳，再让上层重新检测红点（避免动画中间帧误判导致连滑）。

    def _claim_pass_modal(self):
        claim_box = self.get_box_by_name("box_pass_reward_claim_feature")
        self.click_box("box_pass_mission_page", after_sleep=1)
        self.next_frame()
        if self.is_feature_enabled(claim_box):
            self.click_box(claim_box, after_sleep=1)
            if self.wait_feature("pass_rank_up", time_out=3, raise_if_not_found=False) is not None:
                self.click_box(claim_box, after_sleep=1)
                self.wait_until(lambda: self.find_one("pass_rank_up") is None, time_out=3,
                                raise_if_not_found=False)
        self.click_box("box_pass_reward_page", after_sleep=1)
        self.next_frame()
        if self.is_feature_enabled(claim_box):
            self.click_box(claim_box, after_sleep=1)
            self.dismiss_all_popups(time_out=5)
        return self._close_pass_modal()

    def _close_pass_modal(self):
        self.dismiss_all_popups(wait_for_popup=False, time_out=5)
        if not self.close_popup_by_blank(lambda: not self._pass_panel_opened()):
            self.log_warning("点击空白未能关闭PASS模态窗，跳过关闭。")
            return False
        self.log_info("已关闭PASS模态窗。")
        return True
