import datetime
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Literal  # 日期时间模块，处理官方时区与周期刷新。

from src.game_time import DAY_RESET_HOUR, GAME_TZ  # 官方时间口径：UTC+9 与每日 05:00 刷新（与活动日历同源）。

_daily_issues: ContextVar[dict[str, str] | None] = ContextVar("daily_issues", default=None)


class DoneStateMixin:
    """完成状态与周期刷新：记录/判定任务子流程在「日/周/月」周期内是否已执行。

    完成状态统一走 `self.config[_execution_states_key]`（default_config 里注册过，
    跨重启保留），按官方时区（UTC+9）刷新规则（日 05:00 / 周二）划分周期；debug 模式不判定也不落盘。
    """

    # NIKKE 刷新规则：日常每天官方时区（UTC+9）05:00（= 北京时间 04:00），周常每周二刷新。
    _day_reset_hour = DAY_RESET_HOUR  # 日常刷新时刻（官方时区，时）
    _week_reset_weekday = 1    # 周常刷新星期（周一=0，周二=1）
    _execution_states_key = "_execution_states"  # 下划线前缀为内部状态，不进 GUI 选项列表

    @contextmanager
    def _collect_issues(self):
        issues = {}
        token = _daily_issues.set(issues)
        try:
            yield issues
        finally:
            _daily_issues.reset(token)

    def _report_result(self, label: str, result: Literal["已完成", "无需执行", "已跳过", "暂未支持", "待核实", "执行失败"]):
        issues = _daily_issues.get()
        if issues is not None and result in ("执行失败", "待核实"):
            issues[label] = result
        self.info_set(label, result)
        self.log_info(f"{label} · {result}")

    def _resolve_issue(self, label: str):
        """仅移除本轮已确认恢复的同名事项。"""
        issues = _daily_issues.get()
        if issues is not None:
            issues.pop(label, None)

    def _now_game(self) -> datetime.datetime:
        """当前官方时区（UTC+9）时间。"""
        return datetime.datetime.now(GAME_TZ)

    def _in_debug(self) -> bool:
        """是否处于 debug 模式（main_debug.py 运行）。"""
        return bool(self.executor.debug)  # debug 模式下返回 True。

    def _period_start(self, period: str, now: datetime.datetime) -> datetime.datetime:
        """计算 now 所属周期的起始时刻（按刷新规则）。period: day/week/month"""
        now = now.astimezone(GAME_TZ)  # 旧记录可能带其它偏移（如 +08:00），统一到官方时区再划周期。
        if period == "day":
            start = now.replace(hour=self._day_reset_hour, minute=0, second=0, microsecond=0)
            if now < start:  # 官方时区 00:00-05:00 属于前一个周期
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

    def is_done(self, key: str, period: str = "day") -> bool:
        """判断 key 在本次周期（day/week/month，按刷新规则）内是否已执行完成。"""
        if self._in_debug():  # debug 模式下不判断已完成，便于反复调试。
            return False  # 跳过完成判断，直接执行。
        states = self.config.get(self._execution_states_key) or {}
        stored = states.get(key)
        if not stored:
            return False
        try:
            stored_dt = datetime.datetime.fromisoformat(stored)
        except (ValueError, TypeError):
            return False
        return self._period_start(period, stored_dt) == self._period_start(period, self._now_game())

    def mark_done(self, key: str, period: str = "day") -> None:
        """记录 key 在本周期已完成（存当前官方时区时间，立即落盘到 configs/）。"""
        if self._in_debug():  # debug 模式下不记录已完成状态。
            return  # 不落盘，避免调试时被误判为已完成。
        states = dict(self.config.get(self._execution_states_key) or {})
        states[key] = self._now_game().isoformat()
        self.config[self._execution_states_key] = states
        self.config.save_file()  # 同键内容更新时 __setitem__ 判定值未变不落盘，需手动保存

    def clear_done(self, key: str) -> None:
        """清除 key 的执行记录，使其在本周期内可重新执行。"""
        states = dict(self.config.get(self._execution_states_key) or {})
        states.pop(key, None)
        self.config[self._execution_states_key] = states
        self.config.save_file()  # 同上，手动保存确保删除立即生效

    def clear_done_matching(self, predicate) -> int:
        """按条件清除完成状态键，返回清除的数量。

        predicate: 完成键 -> 是否清除。只动命中的键，其余保持不变；没有命中时不落盘
        （避免无谓的配置写入）。身份化动态键族（键名运行期才能确定）用它整族清理。
        """
        states = dict(self.config.get(self._execution_states_key) or {})
        matched = [key for key in states if predicate(key)]
        if not matched:
            return 0
        for key in matched:
            states.pop(key, None)
        self.config[self._execution_states_key] = states
        self.config.save_file()  # 同 clear_done：内容变化需手动保存。
        return len(matched)

    def is_completed(self) -> bool:
        """判断任务是否整体已完成：所有完成状态项均已完成。

        UI 据此展示完成图标。无 done_keys 的任务（如纯编排的 DailyTask）
        视为未完成。子类可覆盖以自定义口径（如 ShopTask 只统计开启的子商店）。
        """
        keys = getattr(self, "done_keys", None)  # 子类定义的完成状态映射 {key: period}。
        if not keys:  # 未定义完成状态的任务视为未完成。
            return False  # 返回未完成。
        return all(self.is_done(key, period) for key, period in keys.items())  # 全部完成才算完成。

    def clear_done_all(self) -> None:
        """清除任务所有完成状态记录，使各子流程可重新执行。"""
        for key in getattr(self, "done_keys", {}):  # 遍历所有完成状态键。
            self.clear_done(key)  # 逐个清除完成记录并落盘。
