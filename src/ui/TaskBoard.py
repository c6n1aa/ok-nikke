from ok import og
from ok.ui.qt.common.design_system import DesignToken, configure_row
from ok.ui.qt.widget.UpdateConfigWidgetItem import value_to_string
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    InfoBarIcon,
    SimpleCardWidget,
    StrongBodyLabel,
    SubtitleLabel,
    TransparentPushButton,
    TransparentToolButton,
)

from src.ui.common import TASK_ICONS, RunPanel, TaskButton, caption, column, line, show_daily, symbol
from src.ui.i18n import task_info_text, task_label, tr
from src.ui.records import manage_records
from src.ui.task_state import task_state


class TaskRow(SimpleCardWidget):
    def __init__(self, state, key):
        super().__init__()
        self.key = key
        self.state = state
        layout = line(self)
        configure_row(self, layout)
        layout.setSpacing(DesignToken.ROW_VERTICAL_PADDING)
        layout.addWidget(symbol(TASK_ICONS[key]))
        name = StrongBodyLabel(tr(key))
        name.setMinimumWidth(max(name.fontMetrics().horizontalAdvance(tr(k)) for k in state.tasks) + 8)
        layout.addWidget(name)
        self.summary = caption()
        layout.addWidget(self.summary, 1)
        self.done = symbol(InfoBarIcon.SUCCESS, 14)
        layout.addWidget(self.done)
        self.status = CaptionLabel()
        self.member = CaptionLabel()
        layout.addWidget(self.status)
        layout.addWidget(self.member)
        self.edit = TransparentToolButton(FluentIcon.INFO if key == "付费商店" else FluentIcon.SETTING)
        description = tr("查看领取状态") if key == "付费商店" else tr("任务设置")
        self.edit.setToolTip(f"{name.text()} · {description}")
        self.edit.setAccessibleName(self.edit.toolTip())
        self.edit.clicked.connect(lambda: show_daily(key))
        layout.addWidget(self.edit)
        self.action = TaskButton(state, key)
        layout.addWidget(self.action)
        self.refresh()
        state.changed.connect(self.refresh)

    def dispose(self):
        self.state.changed.disconnect(self.refresh)
        self.action.dispose()

    def refresh(self):
        self.summary.setText(self.state.summary(self.key))
        self.summary.setToolTip(tr(self.state.tasks[self.key].description))
        status = self.state.status(self.key)
        self.status.setText(tr(status))
        self.done.setVisible(status == "已完成")
        member = self.key in self.state.members
        self.member.setText(tr("已加入日常") if member else tr("未加入日常"))
        self.member.setEnabled(member)


class TaskBoard(QWidget):
    def __init__(self, tab):
        super().__init__(tab.view)
        self.tab = tab
        self.state = task_state()
        self.hero = RunPanel(self.state)
        tab.vBoxLayout.insertWidget(0, self.hero)
        tab.vBoxLayout.insertWidget(2, self)
        tab.close_info_button.hide()
        tab.timer.stop()
        self.body = column(self, DesignToken.PAGE_SPACING // 2)
        header = line()
        header.addWidget(StrongBodyLabel(tr("单项任务")))
        header.addStretch(1)
        self.daily_queue = TransparentPushButton(FluentIcon.CALENDAR, tr("日常加入队列"))
        self.daily_queue.clicked.connect(lambda: self.state.run(self.state.daily))
        header.addWidget(self.daily_queue)
        self.records = TransparentPushButton(FluentIcon.HISTORY, tr("完成记录"))
        self.records.clicked.connect(lambda: manage_records(self, self.state))
        header.addWidget(self.records)
        self.body.addLayout(header)
        title = line()
        title.addWidget(SubtitleLabel(tr("任务")))
        title.addStretch(1)
        title.addWidget(symbol(FluentIcon.CONNECT))
        self.connection = CaptionLabel()
        title.addWidget(self.connection)
        tab.vBoxLayout.insertLayout(0, title)
        self.rows = {}
        self.reload()
        self.state.changed.connect(self.refresh)
        self.refresh()

    def reload(self):
        for key, row in list(self.rows.items()):
            if key not in self.state.tasks:
                row.dispose()
                self.body.removeWidget(row)
                row.deleteLater()
                del self.rows[key]
        for i, key in enumerate(self.state.tasks):
            if key not in self.rows:
                self.rows[key] = TaskRow(self.state, key)
                self.body.insertWidget(i + 1, self.rows[key])

    def refresh(self):
        device = og.device_manager.get_preferred_device() or {}
        resolution = device.get("resolution") if self.state.connected else ""
        self.connection.setText(" · ".join(filter(None, (tr(self.state.connection_label), resolution))))
        other_task = self.state.current is not None and self.state.current is not self.state.daily
        self.daily_queue.setVisible(other_task)
        self.daily_queue.setEnabled(not self.state.blocked)
        self.daily_queue.setText(tr("取消日常排队" if self.state.daily.enabled else "日常加入队列"))
        self.records.setEnabled(not self.state.busy and not self.state.blocked)
        self.update_info()

    def update_info(self):
        tab = self.tab
        current = self.state.current
        task = current or self.state.last_task
        info = dict(current.info) if current else self.state.info
        if not task or not info:
            tab.task_info_container.hide()
            return
        elapsed = tab.time_elapsed(task.start_time) if current else ""
        tab.task_info_container.titleLabel.setText("  ".join(filter(None, (
            tr(task.name), tr("执行信息"), elapsed))))
        table = tab.task_info_table
        table.setRowCount(len(info))
        for row, (key, value) in enumerate(info.items()):
            for col, text in enumerate((task_label(str(key)), task_info_text(str(value_to_string(value))))):
                item = table.item(row, col)
                if not item:
                    item = tab.uneditable_item()
                    table.setItem(row, col, item)
                item.setText(text)
                item.setTextAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        visible_rows = min(4, len(info))
        height = table.horizontalHeader().sizeHint().height() + sum(table.rowHeight(i) for i in range(visible_rows))
        table.setFixedHeight(height + 2 * table.frameWidth() + 4)
        tab.task_info_container.show()
