from ok.task.exceptions import WaitFailedException

from src.tasks.event._const import _SD_ARRIVE_TIMEOUT


class EventCheckinMixin:
    def _flow_checkin(self):
        self._nav_to_event_main()
        entry = self._entry_box("签到")
        if entry is None:
            raise WaitFailedException("未找到签到印章入口")
        self.click_box(entry, after_sleep=2)
        if not self.wait_until(lambda: not self.is_screen("event_main"),
                               time_out=_SD_ARRIVE_TIMEOUT, settle_time=0):
            self._checkin_pending = True
            self.log_warning("签到页未在预期时间内切换（仍在活动菜单页），跳过领取")
            self._ensure_event_menu()
            return
        if self.wait_until(lambda: self._find_claim_all() is not None,
                           time_out=_SD_ARRIVE_TIMEOUT, settle_time=1.5):
            claim = self._find_claim_all()
            if self.is_feature_enabled(self._claim_button_box(claim)):
                self.click_box(claim, after_sleep=1)
                self.log_info("已点击签到印章「全部领取」")
                self._close_claim_overlay()
            else:
                self.log_info("签到奖励无可领取（按钮灰白，可能今日已领取）")
        else:
            self._checkin_pending = True
            self.log_warning("签到奖励界面未在预期时间内出现（已切页但未识别到「全部领取」），跳过领取")
        self._ensure_event_menu()
