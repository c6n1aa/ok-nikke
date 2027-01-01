import os
import re
import time

from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException


def _boxes_overlap(a: Box, b: Box) -> bool:
    return (a.x < b.x + b.width and b.x < a.x + a.width
            and a.y < b.y + b.height and b.y < a.y + a.height)


class PopupsMixin:
    _NOTICE_BELL_TEMPLATES = (
        os.path.join('assets', 'template', 'common', 'notice_bell1.png'),
        os.path.join('assets', 'template', 'common', 'notice_bell2.png'),
    )
    _COMMON_CLOSE_TEMPLATE = os.path.join('assets', 'template', 'common', 'common_close.png')
    _NOTICE_BELL_THRESHOLD = 0.9
    _PANEL_CLOSE_FEATURES = (
        "mailbox_close",
        "friend_close",
        "mission_page_close",
        "outpost_defense_close",
        "outpost_bf_building_close",
        "command_center_close",
        "bulletin_board_windows_close",
        "simulation_close",
        "simulation_overclock_update_close",
        "stage_detail_close",
        "shop_buy_close",
        "box_shop_buy_close",
        "box_wipe_out_close",
        "event_minigame_pause_close",
        "event_minigame_mission_close",
    )
    _MODAL_BLANK_CLOSE_X = 0.78
    _MODAL_BLANK_CLOSE_Y = 0.50
    _MODAL_BLANK_CLOSE_ATTEMPTS = 2
    _DAILY_LOGIN_CLAIM_ALL_TEXT = re.compile("全部领取", re.IGNORECASE)
    _DAILY_LOGIN_CLAIM_PAD = (0.2, 0.36)
    _SERVER_SELECT_TEXT = re.compile("选择", re.IGNORECASE)

    _MASK_CLAIM_PATTERN = re.compile("点击领取奖励", re.IGNORECASE)
    _MASK_ANYWHERE_PATTERN = re.compile("点击任意处", re.IGNORECASE)
    _CLICK_TO_PROCEED_PATTERN = re.compile("点击进行", re.IGNORECASE)
    _REWARD_OVERLAY_PATTERNS = (_MASK_CLAIM_PATTERN, _MASK_ANYWHERE_PATTERN, _CLICK_TO_PROCEED_PATTERN)

    def _close_modal_by_click(self, click, verify, attempts=None, time_out=3):
        attempts = self._MODAL_BLANK_CLOSE_ATTEMPTS if attempts is None else attempts
        for _ in range(attempts):
            click()
            if self.wait_until(verify, time_out=time_out, raise_if_not_found=False):
                return True
        return False

    def close_popup_by_blank(self, verify, x=None, y=None, attempts=None, time_out=3, raise_on_fail=False):
        x = self._MODAL_BLANK_CLOSE_X if x is None else x
        y = self._MODAL_BLANK_CLOSE_Y if y is None else y
        closed = self._close_modal_by_click(
            lambda: self.click_relative(x, y, after_sleep=1), verify, attempts, time_out)
        if not closed and raise_on_fail:
            raise WaitFailedException("点击空白未能关闭模态弹窗")
        return closed

    def _confirm_server_select(self):
        try:
            box = self.get_box_by_name("box_server_select")
        except ValueError:
            return False
        matches = self.ocr(box=box, match=[self._SERVER_SELECT_TEXT])
        if not matches:
            return False
        confirm = self.find_one("server_select_confirm")
        if confirm is None:
            return False
        self.click_box(confirm, after_sleep=1)
        self.log_info("已确认服务器选择。")
        return True

    def _matched_panel_close(self, box) -> bool:
        for name in self._PANEL_CLOSE_FEATURES:
            try:
                panel = self.get_box_by_name(name)
            except ValueError:
                continue
            if panel is None or not _boxes_overlap(box, panel):
                continue
            try:
                if self.find_one(name) is not None:
                    return True
            except ValueError:
                continue
        return False

    def _close_notice_popup(self):
        bell = None
        for template_path in self._NOTICE_BELL_TEMPLATES:
            bell = self.find_scaled_template(
                "notice_bell", template_path,
                threshold=self._NOTICE_BELL_THRESHOLD,
                box=self.box_of_screen(0.258, 0.05, 0.75, 0.5),
            )
            if bell is not None:
                break
        if bell is None:
            return False
        close_region = Box(
            bell.x + bell.width,
            max(0, bell.y - bell.height),
            self.width - (bell.x + bell.width),
            bell.height * 3,
            name="notice_close_region",
        )
        close = self.find_scaled_template(
            "common_close", self._COMMON_CLOSE_TEMPLATE, box=close_region,
        )
        if close is None:
            return False
        if self._matched_panel_close(close):
            self.log_warning("关闭按钮与我方面板自身的关闭按钮重合，跳过公告清理。")
            return False
        self.click_box(close, after_sleep=1)
        self.log_info("已关闭公告/活动弹窗。")
        return True

    def _close_rupee_flash_sale_popup(self):
        confirm = self.find_one("rupee_flash_sale_close_confirm")
        if confirm is not None:
            self.click_box(confirm, after_sleep=1)
            self.log_info("已关闭卢比限时特卖弹窗。")
            return True
        banner = self.find_one("rupee_flash_sale")
        if banner is not None:
            self.click_box(banner, after_sleep=1)
            self.log_info("已点击卢比限时特卖入口。")
            return True
        return False

    def _close_bonus_gacha_popup(self):
        def gone():
            return self.find_one("bonus_gacha_popup") is None

        if gone():
            return False
        button = self.get_box_by_name("box_bonus_gacha_button")

        def state():
            if gone():
                return None
            return "draw" if self.is_feature_enabled(button, colorfulness_thresh=0.25) else "close"

        action = self._wait_outcome(state, time_out=3, stable=0.5)
        if action == "close":
            return self.close_popup_by_blank(gone, raise_on_fail=True)
        if action != "draw":
            return False
        self.click_box(button, after_sleep=1)
        if not self.close_overlay(keywords=self._REWARD_OVERLAY_PATTERNS, time_out=10):
            raise WaitFailedException("扭蛋奖励遮罩未关闭")
        self.log_info("已领取扭蛋奖励。")
        return True

    def _find_daily_login_claim_all(self):
        boxes = self.ocr(box=self.box_of_screen(1 / 3, 0.85, 0.7, 1.0),
                         match=[self._DAILY_LOGIN_CLAIM_ALL_TEXT])
        return boxes[0] if boxes else None

    def _daily_login_button_box(self, text_box):
        pad_w = text_box.width * self._DAILY_LOGIN_CLAIM_PAD[0]
        pad_h = text_box.height * self._DAILY_LOGIN_CLAIM_PAD[1]
        return Box(text_box.x - pad_w, text_box.y - pad_h,
                   text_box.width + pad_w * 2, text_box.height + pad_h * 2,
                   name="daily_login_claim_button")

    def _other_claim_all_panel_present(self):
        """任务可覆盖此方法，排除同样显示「全部领取」的面板，见 EventMissionMixin。"""
        return False

    def _close_daily_login_popup(self):
        if self.find_one("mission_page") is not None:
            return False
        claim = self._find_daily_login_claim_all()
        if claim is None:
            return False
        if self._other_claim_all_panel_present():
            return False
        if self.is_feature_enabled(self._daily_login_button_box(claim), colorfulness_thresh=0.6):
            self.click_box(claim, after_sleep=1)
            self.log_info("已点击登录奖励全部领取。")
            self.close_overlay(keywords=self._REWARD_OVERLAY_PATTERNS, time_out=5)
            return True

        def verify():
            return self._find_daily_login_claim_all() is None

        back = self._find_back_button()
        if back is not None:
            if self._close_modal_by_click(lambda: self.click_box(back, after_sleep=1), verify):
                self.log_info("已点击返回键关闭登录奖励界面。")
                return True
            self.log_warning("点击返回键未能关闭登录奖励界面。")
            return False
        if not self.close_popup_by_blank(verify):
            self.log_warning("点击空白未能关闭登录奖励弹窗。")
            return False
        self.log_info("已关闭登录奖励弹窗。")
        return True

    def close_overlay(self, keywords=None, time_out=5, after_sleep=1, max_clicks=3,
                      require_click=True):
        if keywords is None:
            keywords = (self._MASK_CLAIM_PATTERN,)
        start = time.time()
        clicked = False
        clicks = 0
        verify = False
        while verify or time.time() - start < time_out:
            expired = verify and time.time() - start >= time_out
            verify = False
            boxes = self.ocr(x=1 / 3, y=0.6, to_x=2 / 3, to_y=1, match=list(keywords))
            if boxes:
                if expired:
                    self.log_warning("遮罩点击后仍在，等待超时")
                    return False
                if clicks >= max_clicks:
                    self.log_warning(f"遮罩点击 {max_clicks} 次仍存在，停止。")
                    return False
                self.click_box(boxes[0], after_sleep=after_sleep)
                self.log_info(f"点击遮罩按钮: {keywords}")
                clicked = True
                clicks += 1
                self.next_frame()
                verify = True
                continue
            if clicked:
                self.log_info("遮罩已全部关闭。")
                return True
            self.sleep(1)
        if not clicked:
            if require_click:
                raise WaitFailedException(f"未找到遮罩按钮 {keywords}，未能关闭弹窗。")
            self.log_info("未出现遮罩，跳过。")
        return clicked

    def _close_battle_sync_error(self, after_sleep):
        self.next_frame()
        if not self._battle_sync_error_visible():
            return False
        hits = self.ocr(x=0.44, y=0.59, to_x=0.56, to_y=0.66, match=re.compile(r"^[确確]\s*[认認]$"))
        if len(hits) != 1 or hits[0].confidence < 0.85:
            self.log_warning("战斗同步失败通知的确认按钮未识别，保留弹窗")
            return False
        self.click_box(hits[0], after_sleep=after_sleep)
        self.log_info("已点击战斗同步失败通知的确认按钮")
        return True

    def _try_close_one_popup(self, after_sleep=1):
        if self._battle_sync_error_visible():
            return self._close_battle_sync_error(after_sleep)
        try:
            if self._confirm_server_select():
                return True
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"服务器选择确认失败: {e}")
        if self._close_rupee_flash_sale_popup():
            return True
        if self._close_notice_popup():
            return True
        try:
            boxes = self.ocr(x=1 / 3, y=0.6, to_x=2 / 3, to_y=1, match=list(self._REWARD_OVERLAY_PATTERNS))
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"遮罩 OCR 失败: {e}")
            return False
        if boxes:
            self.click_box(boxes[0], after_sleep=after_sleep)
            self.log_info("点击遮罩按钮关闭弹窗。")
            return True
        if self._close_bonus_gacha_popup():
            return True
        try:
            if self._close_daily_login_popup():
                return True
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"登录奖励弹窗清理失败: {e}")
            return False
        return False

    def dismiss_all_popups(self, clear_condition=None, time_out=10, after_sleep=1, max_passes=6,
                           wait_for_popup=True):
        """领取后默认等待延迟弹窗，入口清理时可传 wait_for_popup=False。"""
        start = time.time()
        passes = 0
        closed_any = False
        verify = False
        while verify or time.time() - start < time_out:
            expired = verify and time.time() - start >= time_out
            verify = False
            passes += 1
            if passes > max_passes:
                self.log_warning(f"清理弹窗达到轮次上限（{max_passes}），停止。")
                return False
            if self._try_close_one_popup(after_sleep=after_sleep):
                closed_any = True
                try:
                    self.next_frame()
                    if expired:
                        break
                    verify = True
                except TaskDisabledException:
                    raise
                except Exception:
                    pass
                continue
            if clear_condition is not None and clear_condition():
                return True
            if expired:
                return clear_condition is None
            if clear_condition is not None:
                self.sleep(1)
                continue
            if closed_any:
                return True
            if not wait_for_popup:
                return True
            self.sleep(1)
        if closed_any:
            self.log_warning(f"清理弹窗超时（{time_out}秒）。")
            return False
        self.log_info("未发现弹窗，无需清理。")
        return True
