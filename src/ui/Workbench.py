import re
import time
from datetime import datetime

from ok import og
from ok.core.events import communicate
from ok.ui.qt.common.design_system import DesignToken
from PySide6.QtCore import QObject, QSignalBlocker, Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QGridLayout, QSizePolicy
from qfluentwidgets import (
    CaptionLabel,
    CardWidget,
    FluentIcon,
    HorizontalSeparator,
    InfoBadge,
    InfoBarIcon,
    InfoLevel,
    ProgressBar,
    PushButton,
    StrongBodyLabel,
    TransparentPushButton,
    TransparentToolButton,
    setFont,
)

from src.patches.basic_options import AUTO_DAILY_KEY, LAUNCHER_PATH_KEY
from src.patches.start_controller import MIN_GAME_WINDOW_SIZE
from src.ui.common import (
    TASK_ICONS,
    AdaptiveLayout,
    Panel,
    RunButtons,
    caption,
    column,
    line,
    show_daily,
    stack_layout,
    symbol,
)
from src.ui.i18n import tr
from src.ui.task_state import RAID_TYPES, raid_window, task_state

_CAPTURE_NAMES = {
    "WGC": "WGC  ·  推荐",
    "BitBlt_RenderFull": "BitBlt RenderFull  ·  兼容",
    "BitBlt": "BitBlt  ·  旧版",
}


def resolution_note(resolution):
    match = re.search(r"(\d+)\s*[×xX*]\s*(\d+)", resolution)
    if not match:
        return "运行任务时自动检查窗口尺寸"
    width, height = map(int, match.groups())
    if width < MIN_GAME_WINDOW_SIZE[0] or height < MIN_GAME_WINDOW_SIZE[1]:
        return "运行时尝试调整至 1600 × 900"
    if abs(width * 9 - height * 16) > 16:
        return "建议使用 16:9 窗口"
    return "16:9 · 分辨率符合要求"


class DailyProgress(Panel):
    def __init__(self, state):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.state = state
        header = line()
        header.addWidget(symbol(FluentIcon.CALENDAR))
        self.title = StrongBodyLabel()
        self.title.setWordWrap(True)
        header.addWidget(self.title, 1)
        self.count = CaptionLabel()
        header.addWidget(self.count)
        self.body.addLayout(header)
        self.progress = ProgressBar()
        self.progress.setFixedHeight(6)
        self.body.addWidget(self.progress)
        self.grid = QGridLayout()
        self.grid.setSpacing(6)
        self.body.addLayout(self.grid)
        self.items = {}
        self.icons = {}
        self.order = None
        for key in state.tasks:
            chip = PushButton(TASK_ICONS[key], tr(key), self)
            chip.setAccessibleName(f"{tr(key)} · {tr('日常设置')}")
            chip.clicked.connect(lambda _, name=key: show_daily(name))
            self.items[key] = chip
        self.detail = caption()
        self.body.addWidget(self.detail)
        self.body.addStretch(1)
        self.body.addWidget(HorizontalSeparator())
        actions = line()
        plan = TransparentPushButton(FluentIcon.CALENDAR, tr("日常设置"))
        plan.clicked.connect(lambda: show_daily())
        tasks = PushButton(FluentIcon.BOOK_SHELF, tr("查看任务"))
        tasks.clicked.connect(lambda: communicate.tab.emit("onetime"))
        actions.addWidget(plan)
        actions.addStretch(1)
        actions.addWidget(tasks)
        self.body.addLayout(actions)
        state.changed.connect(self.refresh)
        self.refresh()

    def refresh(self):
        state = self.state
        keys = state.members
        statuses = {key: state.status(key) for key in keys}
        done = sum(value == "已完成" for value in statuses.values())
        self.count.setText(tr("{done} / {total} 组完成", done=done, total=len(keys)) if keys else "")
        self.progress.setRange(0, max(1, len(keys)))
        self.progress.setValue(done)
        self.progress.setVisible(bool(keys))
        self.reflow()
        for key, status in statuses.items():
            button = self.items[key]
            icon = {"已完成": InfoBarIcon.SUCCESS, "运行中": FluentIcon.PLAY, "失焦暂停": FluentIcon.PAUSE,
                    "手动暂停": FluentIcon.PAUSE}.get(status, TASK_ICONS[key])
            if self.icons.get(key, TASK_ICONS[key]) != icon:
                button.setIcon(icon)
                self.icons[key] = icon
            label = f"{tr(key)} · {tr(status)}"
            button.setToolTip(f"{label}\n{state.summary(key)}")
            button.setAccessibleName(f"{label} · {tr('日常设置')}")
        running = state.current or state.last_task or state.starting
        self.title.setText(state.title if running else tr("今日日常进度"))
        if state.current or state.issues or state.outcome == "执行失败":
            detail = state.detail
        else:
            detail = "  ·  ".join(filter(None, (state.closeout, state.cost())))
        self.detail.setText(detail)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.reflow()

    def reflow(self):
        width = self.width() - 2 * DesignToken.CARD_PADDING
        cell = max((chip.sizeHint().width() for chip in self.items.values()), default=100)
        columns = max(1, (width + self.grid.spacing()) // (cell + self.grid.spacing()))
        keys = self.state.members
        if self.order == (columns, keys):
            return
        self.order = columns, keys
        for key, button in self.items.items():
            self.grid.removeWidget(button)
            button.setVisible(key in keys)
        for i, key in enumerate(keys):
            self.grid.addWidget(self.items[key], *divmod(i, columns))


class CalendarTitle(StrongBodyLabel):
    def set_title(self, text):
        self.setToolTip(text)
        self.elide()

    def elide(self):
        self.setText(self.fontMetrics().elidedText(self.toolTip(), Qt.ElideRight, self.contentsRect().width()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.elide()


class CalendarPanel(Panel):
    def __init__(self, state):
        super().__init__()
        self.state = state
        heading = line()
        heading.addWidget(symbol(FluentIcon.FLAG))
        heading.addWidget(StrongBodyLabel(tr("活动与限时挑战")), 1)
        self.updated = CaptionLabel()
        heading.addWidget(self.updated)
        self.body.addLayout(heading)
        self.rows = []
        for key in ["活动", "活动"] + ["Raid"] * len(RAID_TYPES):
            row = CardWidget()
            layout = line(row, 6)
            layout.setContentsMargins(12, 7, 6, 7)
            text = column(spacing=2)
            title = CalendarTitle()
            title.setTextFormat(Qt.PlainText)
            title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            hint = caption()
            text.addWidget(title)
            text.addWidget(hint)
            layout.addLayout(text, 1)
            status = CaptionLabel()
            layout.addWidget(status)
            go = TransparentToolButton(FluentIcon.CHEVRON_RIGHT)
            go.clicked.connect(lambda _, name=key: show_daily(name))
            row.clicked.connect(lambda name=key: show_daily(name))
            layout.addWidget(go)
            self.body.addWidget(row)
            self.rows.append((row, title, hint, status, go))
        self.body.addStretch(1)
        state.changed.connect(self.refresh)
        self.refresh()

    def show_item(self, index, title, description, status):
        row, heading, hint, tag, button = self.rows[index]
        row.show()
        heading.set_title(title)
        hint.setText(description)
        tag.setText(status)
        button.setToolTip(f"{title} · {tr('任务设置')}")
        button.setAccessibleName(button.toolTip())

    def refresh(self):
        snapshot = self.state.snapshot
        fresh = snapshot and snapshot.is_fresh()
        if fresh:
            updated = datetime.fromtimestamp(snapshot.fetched_at).strftime("%H:%M")
            self.updated.setText(tr("{time} 更新", time=updated))
        else:
            self.updated.setText(tr("本地日历已过期" if snapshot else "暂无本地日历"))
        events = snapshot.pick_events(2, started_only=True) if fresh else ()
        self.rows[1][0].setVisible(len(events) > 1)
        member = self.state.members
        event = self.state.tasks["活动"]
        hint = tr("已加入日常" if "活动" in member else "未加入日常")
        if event.config["扫荡"]:
            hint += " · " + tr("扫荡 {stage}", stage=event.config["扫荡关卡"])
        if not events:
            self.show_item(0, tr("限时活动"), hint, tr("未开放" if fresh else "日历未知"))
        for i, item in enumerate(events):
            remaining = max(0, item.end_time - time.time())
            if not item.end_time:
                status = tr("开放中")
            elif remaining < 3600:
                status = tr("剩余 {count} 分钟", count=int(remaining // 60))
            elif remaining < 86400:
                status = tr("剩余 {count} 小时", count=int(remaining // 3600))
            else:
                status = tr("{time} 结束", time=datetime.fromtimestamp(item.end_time).strftime("%m-%d %H:%M"))
            self.show_item(i, item.display_name, hint, status)
        for i, key in enumerate(RAID_TYPES, 2):
            enabled = self.state.tasks["Raid"].config[key]
            label = ("已加入日常" if "Raid" in member else "仅单独运行") if enabled else "任务已关闭"
            self.show_item(i, tr(key), tr(label), tr(raid_window(snapshot, key)))


class Workbench(QObject):
    def __init__(self, tab):
        super().__init__(tab)
        self.tab = tab
        self.state = task_state()
        self.card = tab.start_card
        self.compact = None
        self.build_header()
        self.build_selectors()
        self.middle = line()
        self.progress = DailyProgress(self.state)
        self.calendar = CalendarPanel(self.state)
        self.middle.addWidget(self.progress, 1)
        self.middle.addWidget(self.calendar, 1)
        tab.vBoxLayout.insertLayout(2, self.middle)
        self.build_diagnostics()
        tab.vBoxLayout.addStretch(1)
        self.resize_handler = AdaptiveLayout(tab, self.reflow)
        self.state.changed.connect(self.refresh)

    def build_header(self):
        card = self.card
        card.status_bar.hide()
        card.status_bar.rotateTimer.stop()
        card.iconLabel.setIcon(FluentIcon.CONNECT)
        card.vBoxLayout.removeWidget(card.titleLabel)
        card.titleLabel.hide()
        identity = line(spacing=8)
        self.name = StrongBodyLabel(tr("NIKKE 电脑版"))
        setFont(self.name, 16, QFont.DemiBold)
        self.badge = InfoBadge(tr("未连接"))
        identity.addWidget(self.name)
        identity.addWidget(self.badge)
        identity.addStretch(1)
        card.vBoxLayout.insertLayout(0, identity)
        card.start_button.clicked.disconnect(card.clicked)
        layout = card.hBoxLayout
        index = layout.indexOf(card.start_button)
        layout.removeWidget(card.start_button)
        self.actions = RunButtons(self.state, primary=card.start_button)
        layout.insertWidget(index, self.actions)
        card.setFixedHeight(DesignToken.ROW_MIN_HEIGHT + DesignToken.CARD_PADDING)
        card.contentLabel.show()
        card.capture_button.setToolTip(tr("截图"))
        card.refresh_button.setToolTip(tr("刷新游戏窗口"))
        card.capture_button.setAccessibleName(card.capture_button.toolTip())
        card.refresh_button.setAccessibleName(card.refresh_button.toolTip())

    def build_selectors(self):
        tab = self.tab
        tab.selector_widget.setMinimumHeight(0)
        tab.selector_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tab.vBoxLayout.setStretch(1, 0)
        self.selectors = tab.selector_widget.layout()
        for index, (panel, widget, title, rows) in enumerate((
            (tab.device_container, tab.device_list, "游戏窗口", 1),
            (tab.capture_container, tab.capture_list, "截图方式", 3),
            (tab.interaction_container, tab.interaction_list, "交互方式", 1),
        )):
            self.selectors.setStretch(index, 1)
            panel.titleLabel.setText(tr(title))
            panel.topLayout.setContentsMargins(10, 8, 10, 8)
            panel.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            panel.card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            widget.setAccessibleName(tr(title))
            widget.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            widget.setMinimumWidth(0)
            widget.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            widget.setFixedHeight(max(widget.sizeHintForRow(0), 36) * rows + 6)
        self.resolution = caption()
        device = tab.device_container.widget.layout()
        device.addWidget(self.resolution)
        self.launcher = TransparentPushButton(FluentIcon.SETTING, tr("启动与连接"))
        self.launcher.setToolTip(tr("前往启动与连接设置"))
        self.launcher.clicked.connect(lambda: communicate.global_config.emit(self.launcher_key))
        device.addWidget(self.launcher, 0, Qt.AlignLeft)
        tab.interaction_container.topLayout.setDirection(self.selectors.Direction.TopToBottom)
        tab.interaction_container.topLayout.setSpacing(6)
        tab.interaction_container.topLayout.addWidget(caption(tr("失焦时自动暂停，切回游戏后继续。")))
        self.hotkey = caption()
        tab.interaction_container.topLayout.addWidget(self.hotkey)

    def build_diagnostics(self):
        tab = self.tab
        debug_card = tab.vBoxLayout.itemAt(tab.vBoxLayout.count() - 1).widget()
        debug_card.titleLabel.setText(tr("排障与日志"))
        debug_card.topLayout.setContentsMargins(10, 10, 10, 10)
        buttons = tab.debug_layout
        while buttons.count():
            buttons.takeAt(0)
        self.tools = QGridLayout()
        self.tools.setSpacing(8)
        buttons.addLayout(self.tools)
        buttons.addStretch(1)
        self.tool_buttons = [tab.open_logs_button, tab.export_log_button, tab.open_log_folder_button,
                             tab.open_screenshot_folder_button, tab.open_install_folder_button, tab.ocr_button]
        if not tab.overlay_switch.isHidden():
            self.tool_buttons.append(tab.overlay_switch)
        self.tool_columns = 0

    def reflow(self, width):
        compact = width < 740
        if self.compact != compact:
            self.compact = compact
            stack_layout(self.selectors, compact)
            stack_layout(self.middle, compact)
            for button, title, icon in ((self.card.capture_button, "截图", FluentIcon.ZOOM),
                                        (self.card.refresh_button, "刷新", FluentIcon.SYNC)):
                button.setText(tr(title))
                button.setIcon(QIcon() if compact else icon)
                button.setFixedWidth(button.fontMetrics().horizontalAdvance(button.text()) + (28 if compact else 52))
            self.card.iconLabel.setVisible(not compact)
            self.name.setVisible(not compact)
            self.card.hBoxLayout.itemAt(1).spacerItem().changeSize(0 if compact else 16, 0)
            self.refresh()
        max_width = max(button.sizeHint().width() for button in self.tool_buttons)
        available = width - 2 * (DesignToken.PAGE_MARGIN + DesignToken.ROW_HORIZONTAL_PADDING)
        columns = max(1, available // (max_width + self.tools.spacing()))
        if self.tool_columns != columns:
            self.tool_columns = columns
            for i, button in enumerate(self.tool_buttons):
                self.tools.addWidget(button, *divmod(i, columns))

    def refresh(self):
        state = self.state
        device = og.device_manager.get_preferred_device() or {}
        resolution = str(device.get("resolution") or "")
        method = og.device_manager.get_preferred_capture() or ""
        basic = state.executor.basic_options
        self.badge.setText(tr(state.connection_label))
        self.badge.setLevel(InfoLevel.SUCCESS if state.ready else InfoLevel.ATTENTION)
        if state.connected:
            note = resolution_note(resolution)
            detail = "  ·  ".join(filter(None, (resolution, method)))
        else:
            note = "等待游戏窗口" if basic.get(LAUNCHER_PATH_KEY) else "可手动打开游戏或设置启动器"
            detail = tr("已配置启动器" if basic.get(LAUNCHER_PATH_KEY) else "尚未设置启动器")
        self.card.contentLabel.setText(resolution if resolution and state.connected and self.compact else detail)
        self.card.contentLabel.setToolTip(detail)
        self.resolution.setText(tr(note))
        self.launcher_key = AUTO_DAILY_KEY if basic.get(LAUNCHER_PATH_KEY) else LAUNCHER_PATH_KEY
        if self.launcher_key == LAUNCHER_PATH_KEY:
            launcher = tr("选择启动器")
        else:
            launcher = tr("新连接后自动日常" if basic.get(AUTO_DAILY_KEY) else "新连接后手动选任务")
        self.launcher.setText(f"{launcher}  →")
        self.launcher.setAccessibleName(f"{self.launcher.toolTip()} · {launcher}")
        self.tab.ocr_button.setEnabled(not state.executor.paused)
        self.tab.ocr_button.setToolTip(tr("启动执行器后可使用 OCR" if state.executor.paused else "识别游戏画面并记录结果"))
        hotkey = basic.get("Start/Stop")
        if hotkey and hotkey != "None":
            action = "启动执行器" if state.executor.paused else "暂停执行器"
            if state.current and state.executor.paused:
                action = "恢复执行器"
            self.hotkey.setText(f"{hotkey}   ·   {tr(action)}")
        else:
            self.hotkey.setText(tr("全局快捷键已关闭"))
        self.tab.selector_widget.setEnabled(not state.blocked and not state.busy)
        self.format_lists()

    def format_lists(self):
        tab = self.tab
        methods = og.device_manager.windows_capture_config.get("capture_method", [])
        with QSignalBlocker(tab.capture_list):
            for i in range(min(tab.capture_list.count(), len(methods))):
                item = tab.capture_list.item(i)
                method = methods[i]
                if method in _CAPTURE_NAMES:
                    item.setText(tr(_CAPTURE_NAMES[method]))
        with QSignalBlocker(tab.device_list):
            for i in range(tab.device_list.count()):
                item = tab.device_list.item(i)
                data = item.data(Qt.UserRole) or {}
                if data.get("device") == "windows":
                    label = data.get("nick") or "NIKKE"
                    size = data.get("resolution") if data.get("connected") else ""
                    item.setText("   ·   ".join(filter(None, (label, size))))
        with QSignalBlocker(tab.interaction_list):
            if tab.interaction_list.count() == 1 and og.device_manager.config.get("interaction") == "SyntheticTouch":
                tab.interaction_list.item(0).setText(tr("前台触控  ·  SyntheticTouch"))
