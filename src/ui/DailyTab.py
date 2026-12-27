from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.widget.CustomTab import CustomTab
from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QButtonGroup, QGridLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    ComboBox,
    FluentIcon,
    IndicatorPosition,
    StrongBodyLabel,
    SubtitleLabel,
    SwitchButton,
    TransparentPushButton,
    VerticalSeparator,
    themeColor,
)

from src.tasks.DailyTask import DailyTask
from src.ui.common import (
    TASK_ICONS,
    TWO_COLUMN_MIN_WIDTH,
    AdaptiveLayout,
    Panel,
    RunButtons,
    caption,
    column,
    line,
    symbol,
)
from src.ui.i18n import tr
from src.ui.records import manage_records
from src.ui.task_state import task_state
from src.ui.TaskEditor import TaskEditor


def membership_switch(name):
    switch = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
    switch.setOnText("")
    switch.setOffText("")
    switch.label.hide()
    switch.hBox.setContentsMargins(0, 0, 0, 0)
    switch.setAccessibleName(" · ".join(filter(None, (tr(name), tr("加入日常")))))
    switch.indicator.setAccessibleName(switch.accessibleName())
    switch.setToolTip(switch.accessibleName())
    return switch


class TaskSelector(TransparentPushButton):
    def __init__(self, icon, name):
        super().__init__()
        self.setCheckable(True)
        self.setAccessibleName(name)
        self.setMinimumHeight(DesignToken.SUBCONFIG_MIN_HEIGHT)
        layout = line(self, DesignToken.ROW_VERTICAL_PADDING)
        layout.setContentsMargins(DesignToken.ROW_VERTICAL_PADDING, 4, 4, 4)
        glyph = symbol(icon)
        layout.addWidget(glyph)
        labels = column(spacing=1)
        labels.setAlignment(Qt.AlignVCenter)
        self.title = StrongBodyLabel(name)
        self.status = CaptionLabel()
        self.status.setWordWrap(True)
        for label in (self.title, self.status):
            label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
            labels.addWidget(label)
        glyph.setAttribute(Qt.WA_TransparentForMouseEvents)
        layout.addLayout(labels, 1)
        self.setMinimumWidth(layout.sizeHint().width())

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.isChecked():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(themeColor())
        painter.setOpacity(0.10)
        painter.drawRoundedRect(self.rect(), 5, 5)
        painter.setOpacity(1)
        painter.drawRoundedRect(0, (self.height() - 20) // 2, 3, 20, 1.5, 1.5)


class DailyTab(CustomTab):
    SUB_TASKS = DailyTask.SUB_TASKS

    def __init__(self):
        super().__init__()
        self.icon = FluentIcon.CALENDAR
        self.state = task_state()
        self.editor = None
        self.origin = None
        if self.state.daily is None or not self.state.tasks:
            self.add_widget(caption(tr("日常任务不可用")))
            return
        header = self.addLayout(line())
        header.addWidget(SubtitleLabel(tr(self.name)))
        self.total = CaptionLabel()
        header.addWidget(self.total)
        header.addStretch(1)
        self.back = TransparentPushButton(FluentIcon.RETURN, tr("返回"))
        self.back.clicked.connect(self.go_back)
        self.back.hide()
        header.addWidget(self.back)
        self.actions = RunButtons(self.state)
        header.addWidget(self.actions)
        summary = self.addLayout(line())
        self.detail = caption()
        summary.addWidget(self.detail, 1)
        self.records = TransparentPushButton(FluentIcon.HISTORY, tr("管理全部完成记录"))
        self.records.clicked.connect(lambda: manage_records(self, self.state))
        summary.addWidget(self.records)
        self.build_compact_selector()
        self.columns = self.addLayout(line())
        self.vBoxLayout.setAlignment(Qt.AlignmentFlag(0))
        self.vBoxLayout.addStretch(1)
        self.build_sidebar()
        self.select_task(next(iter(self.state.tasks)))
        self.resize_handler = AdaptiveLayout(self, self.reflow)
        self.state.changed.connect(self.refresh)
        self.state.tasks_reloaded.connect(self.reload_editor)
        self.refresh()

    @property
    def name(self):
        return "日常设置"

    def build_sidebar(self):
        self.sidebar = Panel()
        self.sidebar.body.setContentsMargins(8, 12, 8, 12)
        self.columns.addWidget(self.sidebar, 0, Qt.AlignTop)
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        self.sidebar.body.addLayout(grid)
        tasks = CaptionLabel(tr("选择任务"))
        tasks.setContentsMargins(DesignToken.ROW_VERTICAL_PADDING, 0, 0, 0)
        grid.addWidget(tasks, 0, 0)
        grid.addWidget(VerticalSeparator(), 0, 1, len(self.state.tasks) + 1, 1)
        membership = CaptionLabel(tr("加入日常"))
        membership.setContentsMargins(4, 0, 4, 0)
        grid.addWidget(membership, 0, 2, Qt.AlignCenter)
        group = QButtonGroup(self.sidebar)
        self.selectors = {}
        self.memberships = {}
        for index, key in enumerate(self.state.tasks, 1):
            button = TaskSelector(TASK_ICONS[key], tr(key))
            group.addButton(button)
            button.clicked.connect(lambda _, name=key: self.select_task(name))
            self.selectors[key] = button
            grid.addWidget(button, index, 0)
            switch = membership_switch(key)
            switch.checkedChanged.connect(lambda checked, name=key: self.set_member(name, checked))
            self.memberships[key] = switch
            grid.addWidget(switch, index, 2, Qt.AlignCenter)
        self.sidebar.ensurePolished()
        base_width = DesignToken.CONTROL_WIDTH + 32
        sidebar_width = max(base_width, self.sidebar.minimumSizeHint().width())
        self.sidebar.setFixedWidth(sidebar_width)
        self.sidebar_threshold = TWO_COLUMN_MIN_WIDTH + sidebar_width - base_width

    def build_compact_selector(self):
        self.compact = QWidget()
        layout = line(self.compact)
        self.combo = ComboBox()
        self.combo.setAccessibleName(tr("选择任务"))
        self.combo.addItems([tr(k) for k in self.state.tasks])
        self.combo.currentIndexChanged.connect(self.select_index)
        layout.addWidget(self.combo, 1)
        layout.addWidget(CaptionLabel(tr("加入日常")))
        self.switch = membership_switch("")
        self.switch.checkedChanged.connect(self.set_selected_member)
        layout.addWidget(self.switch)
        self.add_widget(self.compact)

    def reflow(self, width):
        compact = width < self.sidebar_threshold
        self.sidebar.setVisible(not compact)
        self.compact.setVisible(compact)
        self.update_header(width)

    def update_header(self, width):
        self.total.setVisible(width >= 640 or self.origin is None or not self.state.current)
        if self.origin is not None:
            text = tr("返回工作台" if self.origin is self.window().start_tab else "返回任务")
            self.back.setText(tr("返回") if width < 640 else text)
            self.back.setAccessibleName(text)
            self.back.setToolTip(text)

    def set_selected_member(self, checked):
        if self.editor:
            self.set_member(self.editor.key, checked)

    def set_member(self, key, checked):
        if not self.plan_locked():
            self.state.daily.config[key] = checked
        self.state.sync()

    def plan_locked(self):
        return self.state.blocked or self.state.daily.enabled or self.state.current is self.state.daily

    def select_index(self, index):
        if index >= 0:
            self.select_task(list(self.state.tasks)[index])

    def reload_editor(self):
        if self.editor:
            self.select_task(self.editor.key)
            self.editor.sync_values()

    def select_task(self, key=None, origin=None):
        if origin is not None and origin is not self:
            self.origin = origin
            self.back.show()
        if key in self.state.tasks and (not self.editor or self.editor.task is not self.state.tasks[key]):
            if self.editor:
                self.editor.dispose()
                self.columns.removeWidget(self.editor)
                self.editor.hide()
                self.editor.deleteLater()
            self.editor = TaskEditor(self.state, key)
            self.columns.addWidget(self.editor, 1, Qt.AlignTop)
        self.refresh()
        self.verticalScrollBar().setValue(0)

    def go_back(self):
        if self.origin is not None:
            self.window().switchTo(self.origin)

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.isHidden() and self.origin is not None:
            self.origin = None
            self.back.hide()

    def refresh(self):
        if self.editor is None:
            return
        members = self.state.members
        key = self.editor.key
        self.update_header(self.viewport().width())
        self.total.setText(tr("已加入 {count} / {total} 组", count=len(members), total=len(self.state.tasks)))
        detail = [self.state.closeout, self.state.cost()]
        if self.state.current:
            detail = [self.state.title, self.state.detail]
        self.detail.setText("   ·   ".join(filter(None, detail)))
        self.records.setEnabled(not self.state.busy and not self.state.blocked)
        locked = self.plan_locked()
        self.selectors[key].setChecked(True)
        for name, switch in self.memberships.items():
            status = tr(self.state.status(name))
            self.selectors[name].status.setText(status)
            self.selectors[name].setAccessibleDescription(status)
            switch.setEnabled(not locked)
            with QSignalBlocker(switch):
                switch.setChecked(name in members)
        with QSignalBlocker(self.combo):
            self.combo.setCurrentIndex(list(self.state.tasks).index(key))
        self.switch.setAccessibleName(self.memberships[key].accessibleName())
        self.switch.indicator.setAccessibleName(self.switch.accessibleName())
        self.switch.setToolTip(self.switch.accessibleName())
        self.switch.setEnabled(not locked)
        with QSignalBlocker(self.switch):
            self.switch.setChecked(key in members)

    def showEvent(self, event):
        super().showEvent(event)
        if self.editor:
            self.editor.sync_values()
            self.state.sync()
