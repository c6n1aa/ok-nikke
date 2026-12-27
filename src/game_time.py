"""活动日历和 DoneStateMixin 共用同一游戏日边界。"""

from __future__ import annotations

import datetime
import time

GAME_TZ = datetime.timezone(datetime.timedelta(hours=9))
DAY_RESET_HOUR = 5


def day_reset_time(now=None):
    moment = datetime.datetime.fromtimestamp(time.time() if now is None else now, GAME_TZ)
    reset = moment.replace(hour=DAY_RESET_HOUR, minute=0, second=0, microsecond=0)
    if moment < reset:
        reset -= datetime.timedelta(days=1)
    return int(reset.timestamp())
