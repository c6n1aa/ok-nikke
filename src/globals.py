from __future__ import annotations

import sys
import threading
import traceback

from ok import Logger, og
from PySide6.QtCore import QObject

from src import event_calendar
from src.ui.i18n import tr

logger = Logger.get_logger(__name__)

EXPIRE_TITLE = 'ok-nikke'
EXPIRE_NOTIFY_DELAY_MS = 2000


def _is_test_runner():
    return 'ok.test' in sys.modules


def expire_message(expiring):
    names = tr('、').join(event.display_name for event in expiring)
    if len(expiring) > 1:
        return tr('以下活动即将结束（24小时内）：{names}', names=names)
    return tr('活动「{names}」即将结束（24小时内）', names=names)


class ExpiringEventNotifier(QObject):
    def __init__(self, exit_event=None):
        super().__init__()
        self._exit_event = exit_event or threading.Event()
        self._pending = None

    def notify_expiring(self, events, now=None):
        if not expire_notify_enabled():
            return
        expiring = event_calendar.expiring_events(events, now=now)
        if not expiring:
            return
        if self._exit_event.is_set():
            return
        self._emit_info(expire_message(expiring))

    def _emit_info(self, message):
        from ok.ui.qt.Communicate import communicate

        main_window = getattr(og, 'main_window', None)
        if main_window is not None:
            self._pending = None
            communicate.notification.emit(message, EXPIRE_TITLE, False, False, None, None, None)
            return
        if self._pending is None:
            logger.debug('主窗口未就绪，暂存即将结束活动提示')
        self._pending = message

    def on_show_main_window(self, main_window):
        pending, self._pending = self._pending, None
        if pending is None or self._exit_event.is_set():
            return
        if getattr(og, 'handler', None) is None:
            self._emit_info(pending)
            return
        og.handler.post(lambda: self._emit_info(pending), delay=EXPIRE_NOTIFY_DELAY_MS / 1000.0)


def _refresh_event_calendar(exit_event, notifier=None):
    try:
        snapshot = event_calendar.load_snapshot()
        if snapshot is not None and snapshot.is_fresh():
            return
        if exit_event is not None and exit_event.is_set():
            return
        snapshot = event_calendar.refresh()
        if snapshot.fetched_at:
            logger.info(f'活动日历刷新完成：{len(snapshot.events)} 个剧情活动')
            notifier = notifier or _default_notifier()
            if notifier is not None:
                notifier.notify_expiring(snapshot.events)
        else:
            logger.info('活动日历刷新失败（接口不可达），使用保底图/缓存')
    except Exception:
        logger.debug(f'event calendar refresh failed: {traceback.format_exc()}')


def _default_notifier():
    try:
        return getattr(getattr(og, 'my_app', None), 'notifier', None)
    except Exception:
        return None


def expire_notify_enabled():
    try:
        from ok.util.GlobalConfig import NOTIFICATION_OPTION_NAME

        from src.patches.notification_tab import EXPIRE_NOTIFY_ENABLED_KEY
        return bool(og.global_config.get_config(NOTIFICATION_OPTION_NAME).get(EXPIRE_NOTIFY_ENABLED_KEY, True))
    except Exception:
        return True


def _start_event_refresh(exit_event):
    if _is_test_runner():
        return
    threading.Thread(target=_refresh_event_calendar, args=(exit_event, None),
                     daemon=True, name='ok-nikke-event-refresh').start()


class Globals(QObject):
    def __init__(self, exit_event):
        super().__init__()
        self.notifier = ExpiringEventNotifier(exit_event)
        _start_event_refresh(exit_event)

    def on_show_main_window(self, main_window):
        self.notifier.on_show_main_window(main_window)
