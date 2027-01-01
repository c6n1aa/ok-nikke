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
        if not self._claim_checkin_rewards():
            self._checkin_pending = True
            self.log_warning("未能确认签到奖励领取状态")
        self._ensure_event_menu()
