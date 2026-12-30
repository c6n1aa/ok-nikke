import datetime
from collections.abc import Callable
from contextlib import contextmanager
from contextvars import ContextVar
from typing import ClassVar, Literal

from src.game_time import DAY_RESET_HOUR, GAME_TZ

Period = Literal["day", "week", "month"]

_daily_issues: ContextVar[dict[str, str] | None] = ContextVar("daily_issues", default=None)


class DoneStateMixin:
    done_keys: ClassVar[dict[str, Period]]
    _day_reset_hour = DAY_RESET_HOUR
    _week_reset_weekday = 1
    _execution_states_key = "_execution_states"

    @contextmanager
    def _collect_issues(self):
        issues = {}
        token = _daily_issues.set(issues)
        try:
            yield issues
        finally:
            _daily_issues.reset(token)

    def _report_result(self, label: str, result: Literal["已完成", "无需执行", "已跳过", "暂未支持", "未完成", "执行失败"]):
        issues = _daily_issues.get()
        if issues is not None and result in ("执行失败", "未完成"):
            issues[label] = result
        self.info_set(label, result)
        self.log_info(f"{label} · {result}")

    def _resolve_issue(self, label: str):
        issues = _daily_issues.get()
        if issues is not None:
            issues.pop(label, None)
        if self.info.get(label) in ("未完成", "执行失败"):
            self.info.pop(label, None)

    def _now_game(self) -> datetime.datetime:
        return datetime.datetime.now(GAME_TZ)

    def _in_debug(self) -> bool:
        return bool(self.executor.debug)

    def _period_start(self, period: Period, now: datetime.datetime) -> datetime.datetime:
        now = now.astimezone(GAME_TZ)
        if period == "day":
            start = now.replace(hour=self._day_reset_hour, minute=0, second=0, microsecond=0)
            if now < start:
                start -= datetime.timedelta(days=1)
            return start
        if period == "week":
            days_since_reset = (now.weekday() - self._week_reset_weekday) % 7
            start = (now - datetime.timedelta(days=days_since_reset)).replace(
                hour=self._day_reset_hour, minute=0, second=0, microsecond=0)
            if now < start:
                start -= datetime.timedelta(days=7)
            return start
        if period == "month":
            return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        return now

    def is_done(self, key: str, period: Period = "day") -> bool:
        if self._in_debug():
            return False
        states = self.config.get(self._execution_states_key) or {}
        stored = states.get(key)
        if not stored:
            return False
        try:
            stored_dt = datetime.datetime.fromisoformat(stored)
        except (ValueError, TypeError):
            return False
        return self._period_start(period, stored_dt) == self._period_start(period, self._now_game())

    def mark_done(self, key: str, period: Period = "day") -> None:
        if self._in_debug():
            return
        states = dict(self.config.get(self._execution_states_key) or {})
        states[key] = self._now_game().isoformat()
        self.config[self._execution_states_key] = states
        self.config.save_file()

    def clear_done(self, key: str) -> None:
        states = dict(self.config.get(self._execution_states_key) or {})
        states.pop(key, None)
        self.config[self._execution_states_key] = states
        self.config.save_file()

    def clear_done_matching(self, predicate: Callable[[str], bool]) -> int:
        states = dict(self.config.get(self._execution_states_key) or {})
        matched = [key for key in states if predicate(key)]
        if not matched:
            return 0
        for key in matched:
            states.pop(key, None)
        self.config[self._execution_states_key] = states
        self.config.save_file()
        return len(matched)

    def is_completed(self) -> bool:
        keys = getattr(self, "done_keys", None)
        if not keys:
            return False
        return all(self.is_done(key, period) for key, period in keys.items())

    def clear_done_all(self) -> None:
        for key in getattr(self, "done_keys", {}):
            self.clear_done(key)
