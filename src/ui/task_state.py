from __future__ import annotations

import time

from ok import og
from ok.core.events import communicate
from PySide6.QtCore import QObject, QTimer, Signal

from src import event_calendar
from src.patches.basic_options import AUTO_DAILY_KEY, LAUNCHER_PATH_KEY
from src.patches.runtime import _FOCUS_GUARD
from src.tasks.DailyTask import DailyTask
from src.tasks.RaidTask import RAID_MODES
from src.ui.i18n import task_info_text, task_label, tr


def task_summary(key, c):
    def joined(items):
        return tr("、").join(filter(None, items))

    if key == "歼灭":
        n = c["使用珠宝歼灭次数"]
        if not 0 <= n <= 10:
            return tr("歼灭次数 {count} 超出范围，本组将跳过", count=n)
        return tr("珠宝歼灭每日上限 {count} 次（含手动）", count=n) if n else tr("仅免费歼灭")
    if key == "付费商店":
        return tr("免费礼包 · STEP UP、每日、每周、每月")
    if key == "商店":
        def count(*names):
            return sum(bool(item) for name in names for item in c[name])

        arena = count("优先购买列")
        recycling = count("废铁骨架优先购买列", "破碎核心货币购买列")
        return joined([c["普通商店"] and tr("普通"), c["竞技场商店"] and tr("竞技场（{count} 种）", count=arena),
                       c["废铁商店"] and tr("废铁（{count} 种）", count=recycling)])
    if key == "方舟":
        mode = interception_mode(c)
        boss = c["BOSS选择"]
        team = c.get(boss, "1") if c["异常拦截队伍配置"] else "1"
        intercept = {"异常": tr("{boss} · {team} 队", boss=tr(boss), team=team),
                     "特殊": tr("特殊拦截战"), "冲突": tr("拦截战已跳过")}.get(mode)
        arena = any(c[k] for k in ("新人竞技场", "特殊竞技场", "冠军竞技场"))
        return joined([c["企业塔"] and tr("企业塔撤退" if c["关闭自动爬塔"] else "企业塔"),
                       c["模拟室"] and tr("模拟室"), intercept, arena and tr("竞技场"), c["收取排名奖励"] and tr("排名奖励")])
    if key == "前哨基地":
        advise = ("快速咨询" if c["快速咨询"] else "咨询") + ("（星标）" if c["只咨询星标"] else "")
        return joined([c["派遣"] and tr("派遣"), c["咨询"] and tr(advise), c["突发剧情"] and tr("突发剧情")])
    if key == "活动":
        return joined([c["签到"] and tr("签到"), c["剧情"] and tr("剧情"),
                       c["扫荡"] and tr("扫荡 {stage}", stage=c["扫荡关卡"]),
                       c["挑战"] and tr("挑战"), c["任务"] and tr("活动任务"), c["小游戏"] and tr("小游戏")])
    if key == "招募":
        return joined([c["活动免费招募"] and tr("活动免费"), c["友情点招募"] and tr("友情点"),
                       c["折扣普通招募"] and tr("折扣招募 150 钻")])
    if key == "收获":
        return joined([c["收获友情点"] and tr("友情点"), c["收取邮箱"] and tr("邮箱"), c["PASS"] and tr("PASS")])
    return joined(tr(k) for k in RAID_TYPES if c.get(k))


def interception_mode(config):
    if config["异常拦截战"]:
        return "冲突" if config["拦截战"] else "异常"
    return "特殊" if config["拦截战"] else "不执行"


RAID_TYPES = {label: event_type for label, (_, event_type) in RAID_MODES.items()}


def raid_window(snapshot, key):
    if not snapshot or not snapshot.is_fresh():
        return "日历未知"
    return {
        event_calendar.WindowState.OPEN: "开放中",
        event_calendar.WindowState.LATER_TODAY: "稍后开放",
        event_calendar.WindowState.CLOSED: "未开放",
        event_calendar.WindowState.UNKNOWN: "日历未知",
    }[snapshot.window_state(RAID_TYPES[key])]


def start_description(basic):
    launch = basic.get("Auto Start Game When App Starts")
    first = "打开应用后尝试连接游戏" if launch else "打开应用后等待手动连接"
    then = "首次连接新进程时运行一次日常" if basic.get(AUTO_DAILY_KEY) else "连接成功后手动选任务"
    return tr("{launch}，{connected}。", launch=tr(first), connected=tr(then))


def task_state() -> TaskState:
    executor = og.executor
    state = getattr(executor, "nikke_ui", None)
    if not isinstance(state, TaskState):
        state = executor.nikke_ui = TaskState(executor)
    return state


class TaskState(QObject):
    changed = Signal()
    tasks_reloaded = Signal()

    def __init__(self, executor):
        super().__init__()
        self.executor = executor
        self.reload()
        self.last_task = None
        self.outcome = ""
        self.issues = ()
        self.info = {}
        self._running = None
        self._stopping = None
        self._was_starting = False
        self._calendar_at = 0
        self.snapshot = None
        self._events = [
            (communicate.task, self.sync),
            (communicate.task_done, self.finished),
            (communicate.executor_paused, self.sync),
            (communicate.executor_exclusive, self.sync),
            (communicate.starting_emulator, self.sync),
            (communicate.adb_devices, self.sync),
            (communicate.task_list_updated, self.reload),
        ]
        for event, callback in self._events:
            event.connect(callback)
        self.tick = QTimer(self)
        self.tick.setInterval(1000)
        self.tick.timeout.connect(self.poll)
        self.tick.start()
        self.sync()

    def dispose(self):
        self.tick.stop()
        for event, callback in self._events:
            event.disconnect(callback)

    def reload(self):
        get = self.executor.get_task_by_class
        self.daily = get(DailyTask)
        self.tasks = {key: task for cls, key in DailyTask.SUB_TASKS if (task := get(cls)) is not None}
        self.tasks_reloaded.emit()
        self.changed.emit()

    @property
    def current(self):
        return self.executor.current_task

    @property
    def busy(self):
        return self.current is not None or any(t.enabled for t in self.executor.onetime_tasks)

    @property
    def starting(self):
        return getattr(og.app.start_controller, "starting", False) is True

    @property
    def blocked(self):
        return self.starting or self.executor.exclusive_owner is not None

    @property
    def can_run_primary(self):
        if self.blocked:
            return False
        if self.current:
            return self.run_status != "失焦暂停"
        return not self.busy or self.executor.paused

    @property
    def queue(self):
        return [t for t in list(getattr(self.executor, "onetime_task_queue", ()))
                if t.enabled and t is not self.current]

    @property
    def connected(self):
        device = og.device_manager.get_preferred_device()
        return bool(device and device.get("connected"))

    @property
    def ready(self):
        return self.connected and (self.current is not None or not self.executor.paused)

    @property
    def connection_label(self):
        if self.starting:
            return "正在连接"
        if not self.connected:
            return "未连接"
        return "已连接" if self.ready else "已检测到游戏"

    @property
    def members(self):
        return [k for k in self.tasks if self.daily and self.daily.config.get(k)]

    @property
    def closeout(self):
        if not self.members:
            return tr("仅领取任务奖励")
        if "收获" in self.members and self.tasks["收获"].config.get("PASS"):
            return tr("收尾领取任务奖励，再收取 PASS")
        return tr("收尾领取任务奖励")

    def cost(self, keys=None):
        keys = self.members if keys is None else keys
        values = []
        if "歼灭" in keys and self.tasks["歼灭"].config["使用珠宝歼灭次数"]:
            values.append(self.summary("歼灭"))
        if "招募" in keys and self.tasks["招募"].config["折扣普通招募"]:
            values.append(tr("折扣普通招募 150 钻"))
        return " · ".join(values)

    def summary(self, key):
        return task_summary(key, self.tasks[key].config) or tr("无启用项")

    def status(self, key):
        task = self.tasks[key]
        if task is self.current:
            return self.run_status
        if self.current and self.current is self.daily:
            step = self.current.info.get("当前步骤")
            if step == key or (key == "收获" and step == "PASS"):
                return self.run_status
        if task.enabled:
            return "排队中"
        if not task_summary(key, task.config):
            return "无启用项"
        if key == "方舟" and interception_mode(task.config) == "冲突":
            return "拦截战已跳过"
        if key == "活动":
            if not self.snapshot or not self.snapshot.is_fresh():
                return "日历未知"
            events = self.snapshot.pick_events(2, started_only=True)
            if not events:
                return "未开放"
            return "已完成" if not self.executor.debug and task._all_live_events_done(events) else "待执行"
        if task.is_completed():
            return "已完成"
        if key == "Raid":
            windows = [raid_window(self.snapshot, k) for k in RAID_TYPES if task.config[k]]
            if "开放中" not in windows:
                return next((w for w in windows if w != "未开放"), "未开放")
        return "待执行"

    @property
    def run_status(self):
        task = self.current
        if not task:
            return self.outcome
        if task.paused:
            return "手动暂停"
        if self.executor.paused:
            return "失焦暂停" if _FOCUS_GUARD.paused_for(task) else "手动暂停"
        return "运行中"

    @property
    def title(self):
        if self.current:
            return f"{tr(self.current.name)} · {tr(self.run_status)}"
        if self.starting:
            return tr("正在连接游戏")
        if self.last_task:
            return f"{tr(self.last_task.name)} · {tr(self.outcome)}"
        return tr("日常任务")

    @property
    def detail(self):
        if self.current:
            if self.run_status == "失焦暂停":
                return tr("切回游戏窗口后自动继续")
            if self.run_status == "手动暂停":
                return tr("已手动暂停")
            info = self.current.info
            if step := info.get("当前步骤"):
                return tr(step)
            return task_info_text(str(info["Log"])) if "Log" in info else tr("正在准备任务")
        if self.issues:
            return tr("、").join(task_label(name) for name in self.issues)
        if self.outcome == "执行失败":
            return tr(str(self.info.get("Error") or self.info.get(og.app.tr("Error")) or ""))
        count = tr("已加入 {count} / {total} 组", count=len(self.members), total=len(self.tasks))
        return f"{count} · {self.closeout}"

    def poll(self):
        if self.busy or self._running or self.starting or self._was_starting or time.monotonic() - self._calendar_at >= 15:
            self.sync()

    def sync(self, *_):
        self._was_starting = self.starting
        now = time.monotonic()
        if not self._calendar_at or now - self._calendar_at >= 15:
            self.snapshot = event_calendar.load_snapshot()
            self._calendar_at = now
        task = self.current
        if task and task.enabled:
            if self._running is not task:
                self._stopping = None
            self._running = task
            self.last_task = None
            self.issues = ()
            self.info = {}
            self.outcome = ""
        elif not task and self._running:
            self._record(self._running, done=False)
        self.changed.emit()

    def finished(self, task):
        self._record(task, done=True)
        if task in self.tasks.values() and self.outcome != "已停止":
            message = f"{task_label(task.name)} · {tr(self.outcome)}"
            if self.issues:
                message += "\n" + tr("、").join(
                    tr("{label}（{status}）", label=task_label(key), status=tr(self.info[key]))
                    for key in self.issues
                )
            task.notification(message, tray=True, error=self.outcome == "执行失败")
        self._calendar_at = 0
        self.sync()

    def _record(self, task, *, done):
        self._running = None
        self.last_task = task
        self.info = dict(task.info)
        error = self.info.get("Error") or self.info.get(og.app.tr("Error"))
        self.issues = (tuple(task.last_issues) if done and task is self.daily and hasattr(task, "last_issues")
                       else tuple(k for k, v in self.info.items() if v in ("未完成", "执行失败")))
        if self._stopping is task or (not done and not error):
            self.issues = ()
            self.outcome = "已停止"
        elif error and (not done or not self.issues):
            self.outcome = "执行失败"
        elif self.issues:
            self.outcome = "已结束 · 部分项目未完成"
        else:
            self.outcome = "已结束"
        self._stopping = None

    def run(self, task):
        if self.blocked or task is None:
            return
        if task is self.current:
            if task.paused:
                _FOCUS_GUARD.resume(task)
            elif self.executor.paused:
                if not _FOCUS_GUARD.paused_for(task):
                    og.app.start_controller.start()
            else:
                task.pause()
        elif task.enabled:
            task.disable()
        else:
            og.app.start_controller.start(task)
        self.sync()

    def run_primary(self, connect=False):
        if not self.can_run_primary:
            return
        if self.current:
            self.run(self.current)
        elif self.busy or (connect and not self.ready):
            if not self.executor.paused:
                self.executor.pause()
            og.app.start_controller.start()
            self.sync()
        else:
            self.run(self.daily)

    def stop(self):
        if self.current and not self.blocked:
            self._stopping = self.current
            self.executor.stop_current_task()
            self.sync()

    def action(self, connect=False):
        if self.current:
            return {"手动暂停": "继续", "失焦暂停": "等待游戏前台"}.get(self.run_status, "暂停")
        if not self.starting and self.busy and self.executor.paused:
            return "继续队列"
        if self.starting or self.busy:
            return "正在启动"
        if connect and not self.ready:
            if not self.connected and self.executor.basic_options.get(LAUNCHER_PATH_KEY):
                return "启动并连接"
            return "连接游戏"
        return "开始日常" if self.members else "仅领取任务奖励"
