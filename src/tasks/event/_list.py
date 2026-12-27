from ok.task.exceptions import WaitFailedException

from src import event_calendar
from src.tasks.event._const import _EVENT_ICON, _MAX_CARDS, event_done_key, event_identity


class EventListMixin:
    def _process_event_list(self):
        events = self._todo_events()
        if not events:
            self.log_info("无待处理剧情活动（日历无数据或今日均已完成），结束列表处理")
            return
        processed = set()
        unmatched = {event.key for event in events}
        for _ in range(len(events) + 1):
            matched = self._scan_list(events, processed, unmatched)
            if not unmatched:
                break
            if not matched:
                break
        for key in unmatched:
            self.log_warning(f"活动 {key} 在列表页未匹配到卡片，可能未上架、已下架或本地活动图已过期")
            self._report_result(f"活动 {key}", "待核实")
        self._exit_to_lobby()

    def _scan_list(self, events, processed, unmatched):
        self._enter_event_list()
        self._scroll_list_to_top()
        for screen in range(_MAX_CARDS):
            for event in events:
                if event.key in processed:
                    continue
                row = self._find_event_row(event)
                if row is None:
                    self.log_debug(f"列表第 {screen + 1} 屏未匹配到活动 {event.display_name}")
                    continue
                self.log_info(f"列表第 {screen + 1} 屏定位到活动 {event.display_name} 卡片 {row}")
                self._handle_event_card(event, row)
                processed.add(event.key)
                unmatched.discard(event.key)
                return True
            if not self._scroll_list_down(1):
                self.log_info(f"列表已滚动到底（本遍共扫描 {screen + 1} 屏）")
                return False
        self.log_info(f"列表扫描达到上限 {_MAX_CARDS} 屏，退出遍历")
        return False

    def _handle_event_card(self, event, row):
        identity = event_identity(event.key)
        self._current_event = event
        self._event_identity = identity
        self._identity_authoritative = True
        self._event_pending = False
        try:
            entered = self._enter_and_probe(row)
        finally:
            self._current_event = None
            self._event_identity = None
            self._identity_authoritative = False
        label = f"活动 {identity}"
        if not entered or self._event_pending:
            self._report_result(label, "待核实")
        else:
            self.mark_done(event_done_key(identity), "day")
            self._resolve_issue(label)
            self._report_result(label, "已完成")
        if not self._recover_to_lobby():
            raise WaitFailedException("活动处理结束未回到大厅")

    def _enter_event_list(self):
        if self.is_screen("event_list_page"):
            return
        entry = self.wait_until(lambda: self._find_lobby_right_entry(_EVENT_ICON), time_out=10,
                                raise_if_not_found=False)
        if entry is None:
            raise WaitFailedException("未找到大厅活动入口")
        self.transition("event_list_page", box=entry, wait_confirm=10, after_sleep=5)

    def _pending_events(self, refresh=True):
        events, _ = self._events_with_snapshot(refresh)
        return events

    def _events_with_snapshot(self, refresh):
        snapshot = event_calendar.load_snapshot()
        if refresh and (snapshot is None or not snapshot.is_fresh()):
            snapshot = event_calendar.refresh()
        events = snapshot.pick_events(2, started_only=True) if snapshot is not None else []
        return events, snapshot

    def _find_event_row(self, event):
        path = event_calendar.local_banner_path(event.key, event.url)
        if path is None:
            self.log_warning(f"活动「{event.display_name}」无本地活动图，无法定位")
            return None
        return self.find_event_row(event.display_name, path)

    def _enter_event(self, row_box):
        self.click_box(row_box, after_sleep=10)
        entered = self.wait_until(
            lambda: self.is_screen("event_main"),
            time_out=12,
            pre_action=lambda: self.dismiss_all_popups(wait_for_popup=False, time_out=2),
        )
        if not entered:
            self.log_info("未进入活动（抽卡/登录奖励等非活动条目）")
            return False
        self.log_info("已进入活动主页，等待菜单栏就绪")
        self._wait_menu_ready()
        return True

    def _enter_and_probe(self, row_box):
        if self._enter_event(row_box):
            self._run_event_subflows()
            return True
        self._recover_to_lobby()
        return False

    def _locate_event_row(self, event):
        self._scroll_list_to_top()
        for _ in range(_MAX_CARDS):
            row = self._find_event_row(event)
            if row is not None:
                return row
            if not self._scroll_list_down(1):
                break
        return None
