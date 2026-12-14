"""活动列表页处理：大厅 → 活动列表 → 逐屏下滚 → 用官方活动图 banner 匹配定位待处理活动。

进入活动主页后的子流程执行在 EventEntryMixin（_run_event_subflows），本模块只管「找到并进去」。
"""

from ok.task.exceptions import WaitFailedException  # 活动处理结束未回大厅等流程断言抛出的等待失败异常。

from src import event_calendar  # 本地日历快照与活动图（纯本地读取，快照过期才联网刷新）。
from src.tasks.event._const import _EVENT_ICON, _MAX_CARDS, event_done_key, event_identity


class EventListMixin:
    """活动列表页的遍历与进入。

    按日历的待处理活动逐个用 banner 匹配定位卡片行，进入并确认是活动后交给子流程；
    列表从顶部逐屏下滚遍历，每屏都先扫描再决定是否继续下滚（到底那一屏同样要扫）；
    卡片定位到即视为本日已处理，未匹配到的也落盘（未上架口径）。
    """

    def _process_event_list(self):  # 活动列表处理主循环：大厅→列表页→逐屏下滚→banner 定位待处理活动并进入处理，最后返回大厅。
        events = self._todo_events()  # 待处理活动：在架活动里本日尚未完成身份键的那些。
        if not events:  # 无日历数据或本日已全部处理完时不必进列表页。
            self.log_info("无待处理剧情活动（日历无数据或今日均已完成），结束列表处理")  # 记录结束原因。
            return  # 结束列表处理（由 run 统一收尾）。
        processed = set()  # 本运行内已处理的活动 key（双活动去重，不落持久状态）。
        unmatched = {event.key for event in events}  # 本运行尚未匹配到卡片的活动（遍历结束仍在 = 列表里没有）。
        # 每定位到一个活动就要进活动页、处理完再回大厅，列表页因此要重进重扫：
        # 轮次上限 = 待处理活动数 + 1（多出的一轮用来确认剩下的卡片不在列表里）。
        for _ in range(len(events) + 1):
            matched = self._scan_list(events, processed, unmatched)  # 自上而下扫一遍，最多处理一个活动。
            if not unmatched:  # 全部待处理活动均已定位处理，无需再往下滚动找卡片。
                break  # 提前结束遍历。
            if not matched:  # 这一遍扫到列表底部仍没有任何命中：卡片不在列表里（未上架/已下架/保底包过期）。
                break  # 退出遍历。
        for key in unmatched:  # 全部位置扫完仍未匹配到卡片：活动未上架/已下架，或保底包已过期。
            self.log_warning(f"活动 {key} 在列表页未匹配到卡片（未上架/已下架，或保底包已过期），本日不再重试")  # 记录便于排查。
            # 未匹配也按「本日已处理」落盘：否则此后每次运行都会为了这张不存在的卡片把列表重新扫一遍。
            self.mark_done(event_done_key(event_identity(key)), "day")  # 记录该活动本日已完成（未上架/已下架口径）。
        self._exit_to_lobby()  # 收尾返回大厅（run 里还会再幂等确认一次）。

    def _scan_list(self, events, processed, unmatched):  # 从列表顶部逐屏下滚扫描，命中并处理一个活动后返回 True（整遍无命中返回 False）。
        """逐屏扫描活动列表，遇到第一个命中的卡片就进入处理。

        顺序是「先扫当前屏，再决定要不要下滚」：下滚失败（到底）时那一屏已经扫过，
        不会漏掉停在列表最底部才能看到的卡片——旧实现把「滚不满目标步数」当成定位失败直接退出，
        列表到底那一屏从未被扫描过。
        """
        self._enter_event_list()  # 从大厅进入活动列表页（已在列表页时幂等跳过）。
        self._scroll_list_to_top()  # 归一到顶部再逐屏下滚（进入列表页时可能停在任意滚动位置）。
        for screen in range(_MAX_CARDS):  # 带上限防死循环。
            for event in events:  # 扫描当前屏的待处理活动（find_event_row 按 banner 匹配，未命中 = 该屏无此卡片）。
                if event.key in processed:  # 已处理过则跳过。
                    continue  # 下一个活动。
                row = self._find_event_row(event)  # banner 匹配定位该活动所在行。
                if row is None:  # 当前屏没有该活动。
                    self.log_debug(f"列表第 {screen + 1} 屏未匹配到活动 {event.display_name}")  # 逐屏留痕，便于排查到底扫了几屏。
                    continue  # 下一个活动。
                self.log_info(f"列表第 {screen + 1} 屏定位到活动 {event.display_name} 卡片 {row}")  # 记录命中的屏位与行框。
                self._handle_event_card(event, row)  # 进入并执行子流程，结束后已回大厅。
                processed.add(event.key)  # 记录已处理。
                unmatched.discard(event.key)  # 已定位到卡片，不再算未匹配。
                return True  # 已处理一个活动：调用方按剩余待处理活动决定是否重进列表再扫。
            if not self._scroll_list_down(1):  # 下滚一屏；到底返回 False。
                self.log_info(f"列表已滚动到底（本遍共扫描 {screen + 1} 屏）")  # 记录到底与扫描屏数。
                return False  # 最后一屏已扫完，本遍结束。
        self.log_info(f"列表扫描达到上限 {_MAX_CARDS} 屏，退出遍历")  # 记录扫描上限。
        return False  # 到达扫描上限仍未命中。

    def _handle_event_card(self, event, row):  # 进入命中的卡片并执行子流程，结束后回大厅（调用方随后重进列表继续扫）。
        identity = event_identity(event.key)  # 列表路径拿到日历 key：身份权威，允许读写身份键。
        self._current_event = event  # 记录当前活动，供子流程失败恢复回大厅后重入时 banner 定位。
        self._event_identity = identity  # 子流程按它落身份化完成状态。
        self._identity_authoritative = True  # 权威身份：允许落盘。
        try:  # 子流程可能抛异常（由 try_step 恢复），上下文必须复位。
            self._enter_and_probe(row)  # 点击进入并确认是活动，命中则执行子流程。
        finally:  # 无论子流程成败都复位共享上下文。
            self._current_event = None  # 处理结束清除上下文，避免下次重入定位到错误活动。
            self._event_identity = None  # 同步清除身份，避免后续流程误用别的活动的身份。
            self._identity_authoritative = False  # 身份权限同步复位。
        # 卡片定位到即视为本日已处理（含命中卡片但未确认进入活动的误命中）：与旧版聚合键的落盘口径一致，
        # 避免下一次运行为了同一个活动再扫一遍列表。
        self.mark_done(event_done_key(identity), "day")  # 记录该活动本日已完成。
        self.log_info(f"活动 {identity} 本日完成状态已记录")  # 记录落盘键，便于排查串台。
        if not self._recover_to_lobby():  # 活动页返回键直接回大厅，此处确认已回大厅。
            raise WaitFailedException("活动处理结束未回到大厅")  # 抛异常由 try_step 恢复。

    def _enter_event_list(self):  # 大厅 -> 活动列表页（大厅右侧「活动」图标入口）。
        if self.is_screen("event_list_page"):  # 已在列表页（连续扫描重进列表时）则跳过：event_icon 是大厅图标，列表页上不存在，再点必超时。
            return  # 幂等：不重复点入口。
        # 活动入口的 y 随大厅活动横幅行数漂移（多一行横幅下移约 67px），按右列区域搜索定位后再点，不按标注锚点匹配。
        entry = self.wait_until(lambda: self._find_lobby_right_entry(_EVENT_ICON), time_out=10,
                                raise_if_not_found=False)  # 等入口在右列区域内出现（过场动画/旧帧容忍）。
        if entry is None:  # 入口始终没出现（大厅未就位或被弹窗遮挡）。
            raise WaitFailedException("未找到大厅活动入口")  # 抛异常交由 try_step 恢复回大厅重试。
        self.transition("event_list_page", box=entry, wait_confirm=10, after_sleep=5)  # 点击入口并确认进入列表页。

    def _pending_events(self, refresh=True):  # 待处理剧情活动快照：本地读快照；快照缺失/过期时按 refresh 决定是否联网刷新。
        snapshot = event_calendar.load_snapshot()  # 应用启动已在后台静默刷新，纯本地读。
        if refresh and (snapshot is None or not snapshot.is_fresh()):  # 无快照或已过新鲜期（30 分钟 / 跨过官方时区 05:00 刷新），且允许联网。
            snapshot = event_calendar.refresh()  # 刷新（内部含保底包兜底，不抛异常）。
        if snapshot is None:  # 不联网且没有本地快照（首次运行且离线）。
            return []  # 无本地数据即无待处理活动。
        return list(snapshot.pick_events(2))  # 按 start_time 倒序取最新 2 个未过期剧情活动（end_time=0 视为未知保留）。

    def _find_event_row(self, event):  # 用官方活动图在列表内 banner 匹配定位该活动所在行，返回行 Box 或 None。
        path = event_calendar.local_banner_path(event.key, event.url)  # 本地活动图路径（cache -> 保底包，纯本地）。
        if path is None:  # 无本地活动图（断网且不在保底包）。
            self.log_warning(f"活动「{event.display_name}」无本地活动图，无法定位")  # 记录跳过原因。
            return None  # 视为该活动当前不可定位。
        return self.find_event_row(event.display_name, path)  # 在 box_event_banner_area 内匹配该活动行。

    def _enter_event(self, row_box):  # 点击卡片进入活动主页并等菜单就绪；返回是否确认为活动（超时判非活动条目）。
        self.click_box(row_box, after_sleep=10)  # 点击卡片（10 秒覆盖过场动画与菜单稳定）。
        # 入场动画容忍 + 遮罩清理：特殊活动页面可能有入场动画或「点击任意处/跳过」遮罩，
        # 轮询期间每轮顺手清理遮罩（dismiss_all_popups 无遮罩立即返回），超时前不得判「非活动」。
        entered = self.wait_until(  # 轮询判定已进入活动主页（每轮取新帧）。
            lambda: self.is_screen("event_main"),  # event_main 判定（剩余时间关键词 OCR）。
            time_out=12,  # 动画容忍窗口 8~12s。
            pre_action=lambda: self.dismiss_all_popups(wait_for_popup=False, time_out=2),  # 期间清理入场遮罩。
        )
        if not entered:  # 超时未确认到活动主页 = 抽卡/登录奖励等非活动条目。
            self.log_info("未进入活动（抽卡/登录奖励等非活动条目）")  # 记录未确认原因。
            return False  # 由调用方决定退回大厅或抛异常。
        self.log_info("已进入活动主页，等待菜单栏就绪")  # 记录进入确认与后续等待。
        self._wait_menu_ready()  # 等菜单栏渲染并停稳再探测（标题先于菜单出现，过早探测会误判子流程全跳过）。
        return True  # 已确认为活动主页。

    def _enter_and_probe(self, row_box):  # 进入活动并执行子流程（列表处理路径）；返回是否确认为活动。
        if self._enter_event(row_box):  # 确认为活动主页（含菜单就绪等待）。
            self._run_event_subflows()  # 进入后按 _ENTRIES 探测各功能入口并执行。
            return True  # 已确认为活动并处理完子流程。
        self._recover_to_lobby()  # 退回大厅（活动页返回键直接回大厅，此处用恢复协议兜底）。
        return False  # 抽卡/登录奖励等非活动条目。

    def _locate_event_row(self, event):  # 在活动列表页内自上而下滚动定位指定活动的卡片行，返回行 Box；未找到返回 None。
        self._scroll_list_to_top()  # 归一到顶部再逐屏下滚（进入列表页时可能停在任意滚动位置）。
        for _ in range(_MAX_CARDS):  # 带上限防死循环。
            row = self._find_event_row(event)  # banner 匹配定位该活动所在行。
            if row is not None:  # 当前屏命中该活动。
                return row  # 返回可点击的行 Box。
            if not self._scroll_list_down(1):  # 下滚一屏；到底返回 False（到底那一屏已扫过）。
                break  # 到底仍未命中。
        return None  # 遍历上限内未找到。
