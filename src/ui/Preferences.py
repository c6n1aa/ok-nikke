from pathlib import Path

from ok import og
from ok.ui.qt.common.config import Language, Theme, cfg
from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.tasks.LabelAndWidget import LabelAndWidget
from ok.util.GlobalConfig import SYSTEM_NOTIFICATION_ENABLED
from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    HorizontalSeparator,
    LineEdit,
    StrongBodyLabel,
    SubtitleLabel,
    TransparentPushButton,
    TransparentToolButton,
    setTheme,
    themeColor,
)

from src.patches.basic_options import AUTO_DAILY_KEY, LAUNCHER_PATH_KEY, MCP_SERVER_KEY
from src.patches.config_controls import make_row, prepare_row, sync_row
from src.ui.common import TWO_COLUMN_MIN_WIDTH, AdaptiveLayout, Panel, caption, column, line, stack_layout, symbol
from src.ui.config_changes import changes, confirm_reset, editable_keys, reset_lines, save_values
from src.ui.i18n import tr
from src.ui.task_state import start_description, task_state

_AUTO = "Auto Start Game When App Starts"
_TRAY = "Minimize Window to System Tray when Closing"
_EXIT = "Exit App when Game Exits"
_HOTKEY = "Start/Stop"


def settings_panel(icon, title):
    panel = Panel()
    panel.body.setContentsMargins(0, 0, 0, 4)
    panel.body.setSpacing(0)
    heading = line()
    p = DesignToken.ROW_HORIZONTAL_PADDING
    heading.setContentsMargins(p, 10, p, 10)
    heading.addWidget(symbol(icon))
    heading.addWidget(StrongBodyLabel(title), 1)
    panel.body.addLayout(heading)
    panel.body.addWidget(HorizontalSeparator())
    return panel


class Preferences(QObject):
    def __init__(self, tab, basic, notification):
        super().__init__(tab)
        self.tab = tab
        self.state = task_state()
        self.basic, basic_schema = basic
        self.notification, notify_schema = notification
        self.basic_keys = editable_keys(basic_schema)
        self.notify_keys = editable_keys(notify_schema)
        self.rows = {k: make_row(basic_schema, self.basic, k, self.changed) for k in self.basic_keys}
        self.rows.update({k: make_row(notify_schema, self.notification, k, self.changed) for k in self.notify_keys})
        tab.vBoxLayout.removeWidget(tab.basic_group)
        tab.basic_group.hide()
        header = tab.addLayout(line())
        header.addWidget(SubtitleLabel(tr("软件设置")))
        self.count = CaptionLabel()
        header.addWidget(self.count)
        header.addStretch(1)
        self.reset = TransparentPushButton(FluentIcon.SYNC, tr("恢复软件默认设置"))
        self.reset.clicked.connect(self.reset_defaults)
        header.addWidget(self.reset)
        self.build_startup()
        self.columns = tab.addLayout(line())
        left = column()
        right = column()
        self.columns.addLayout(left, 1)
        self.columns.addLayout(right, 1)
        window = settings_panel(FluentIcon.APPLICATION, tr("窗口与快捷键"))
        left.addWidget(window)
        for key in (_TRAY, _EXIT, _HOTKEY):
            window.body.addWidget(self.rows[key])
        self.rows[_HOTKEY].title.setText(tr("全局快捷键"))
        self.rows[_HOTKEY].combo_box.setFixedWidth(112)
        self.build_appearance(left)
        notify = settings_panel(FluentIcon.RINGER, tr("通知"))
        right.addWidget(notify)
        self.rows[SYSTEM_NOTIFICATION_ENABLED].contentLabel.setText(tr("在系统托盘显示任务结束或出错提醒。"))
        for key in self.notify_keys:
            notify.body.addWidget(self.rows[key])
        self.build_advanced(right)
        self.build_links(right)
        left.addStretch(1)
        right.addStretch(1)
        self.resize_handler = AdaptiveLayout(tab, self.reflow)
        cfg.themeMode.valueChanged.connect(self.refresh)
        cfg.language.valueChanged.connect(self.refresh)
        self.state.changed.connect(self.refresh)
        self.refresh()

    def build_startup(self):
        panel = settings_panel(FluentIcon.CONNECT, tr("启动与连接"))
        self.tab.add_widget(panel)
        row = self.rows[LAUNCHER_PATH_KEY]
        panel.body.addWidget(row)
        controls = row.layout.itemAt(2).layout()
        row.value_label.hide()
        self.path = LineEdit()
        self.path.setPlaceholderText(tr("选择或粘贴 .exe 或 .lnk 路径"))
        self.path.setAccessibleName(row.title.text())
        self.path.setText(self.basic[LAUNCHER_PATH_KEY])
        self.path.setCursorPosition(0)
        self.path.textEdited.connect(self.path_edited)
        self.path.returnPressed.connect(self.apply_path)
        controls.insertWidget(0, self.path, 1)
        self.apply = TransparentPushButton(tr("应用路径"))
        self.apply.clicked.connect(self.apply_path)
        controls.addWidget(self.apply)
        self.clear = TransparentToolButton(FluentIcon.DELETE)
        self.clear.setToolTip(tr("清除启动器路径"))
        self.clear.setAccessibleName(self.clear.toolTip())
        self.clear.clicked.connect(self.clear_path)
        controls.addWidget(self.clear)
        row.layout.setStretch(2, 2)
        row.path_selected.connect(self.select_path)
        self.load_path()
        self.start_options = line()
        for key in (_AUTO, AUTO_DAILY_KEY):
            self.start_options.addWidget(self.rows[key], 1)
        self.daily_row = self.rows[AUTO_DAILY_KEY]
        self.daily_row.installEventFilter(self)
        self.daily_row.switch_button.indicator.installEventFilter(self)
        panel.body.addLayout(self.start_options)
        self.start_hint = caption()
        self.start_hint.setContentsMargins(DesignToken.ROW_HORIZONTAL_PADDING, 4, DesignToken.ROW_HORIZONTAL_PADDING, 8)
        panel.body.addWidget(self.start_hint)

    def build_appearance(self, layout):
        panel = settings_panel(FluentIcon.BRUSH, tr("外观与语言"))
        layout.addWidget(panel)
        theme = prepare_row(LabelAndWidget("应用主题"))
        self.theme_options = line(spacing=DesignToken.ROW_VERTICAL_PADDING)
        theme.add_layout(self.theme_options, 0)
        for button in self.tab.themeCard.buttonGroup.buttons():
            self.theme_options.addWidget(button, 0, Qt.AlignLeft)
        panel.body.addWidget(theme)
        theme.ensurePolished()
        self.theme_width = theme.layout.sizeHint().width()
        language = prepare_row(LabelAndWidget("语言", "应用重启后生效"))
        combo = self.tab.languageCard.comboBox
        combo.setAccessibleName(language.title.text())
        choice_width = max(combo.fontMetrics().horizontalAdvance(text) for text in self.tab.languageCard.optionToText.values())
        combo.setFixedWidth(max(DesignToken.CONTROL_WIDTH, choice_width + 48))
        language.add_widget(combo, 0)
        panel.body.addWidget(language)

    def build_advanced(self, layout):
        self.advanced_keys = [k for k in self.basic_keys if k not in
                              (LAUNCHER_PATH_KEY, _AUTO, AUTO_DAILY_KEY, _TRAY, _EXIT, _HOTKEY)]
        if not self.advanced_keys:
            return
        panel = Panel()
        panel.body.setContentsMargins(4, 4, 4, 4)
        panel.body.setSpacing(0)
        self.advanced_button = TransparentPushButton(FluentIcon.CHEVRON_RIGHT, tr("高级 · 框架选项"))
        panel.body.addWidget(self.advanced_button, 0, Qt.AlignLeft)
        self.advanced = QWidget()
        fields = column(self.advanced, 0)
        for key in self.advanced_keys:
            fields.addWidget(self.rows[key])
        self.advanced.hide()
        panel.body.addWidget(self.advanced)
        self.advanced_button.clicked.connect(self.toggle_advanced)
        layout.addWidget(panel)

    def toggle_advanced(self):
        opening = self.advanced.isHidden()
        self.advanced.setVisible(opening)
        self.advanced_button.setIcon(FluentIcon.CHEVRON_DOWN_MED if opening else FluentIcon.CHEVRON_RIGHT)

    def build_links(self, layout):
        links = settings_panel(FluentIcon.MORE, tr("其他设置"))
        self.capture = prepare_row(LabelAndWidget("截图方式", "WGC"))
        home = TransparentPushButton(FluentIcon.HOME, tr("前往工作台"))
        home.clicked.connect(lambda: og.main_window.switchTo(og.main_window.start_tab))
        self.capture.add_widget(home, 0)
        links.body.addWidget(self.capture)
        update = prepare_row(LabelAndWidget("更新源与镜像"))
        about = TransparentPushButton(FluentIcon.INFO, tr("前往关于"))
        about.clicked.connect(lambda: og.main_window.switchTo(og.main_window.about_tab))
        update.add_widget(about, 0)
        links.body.addWidget(update)
        layout.addWidget(links)

    def reflow(self, width):
        available = width - 2 * DesignToken.PAGE_MARGIN
        stacked = width < TWO_COLUMN_MIN_WIDTH
        stack_layout(self.columns, stacked)
        stack_layout(self.start_options, stacked)
        if not stacked:
            available = (available - self.columns.spacing()) // 2
        stack_layout(self.theme_options, available < self.theme_width)
        stack_layout(self.rows[LAUNCHER_PATH_KEY].layout, width < 710)

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.FocusIn, QEvent.FocusOut):
            self.daily_row.update()
        elif event.type() == QEvent.Paint and obj is self.daily_row and obj.switch_button.indicator.hasFocus():
            with QPainter(obj) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setPen(Qt.NoPen)
                painter.setBrush(themeColor())
                painter.setOpacity(0.10)
                painter.drawRoundedRect(obj.rect().adjusted(2, 2, -2, -2), 5, 5)
                painter.setOpacity(1)
                painter.drawRoundedRect(2, (obj.height() - 20) // 2, 3, 20, 1.5, 1.5)
        return False

    def locate(self, key):
        row = self.rows.get(key)
        if row is None:
            return False
        if key in self.advanced_keys and self.advanced.isHidden():
            self.toggle_advanced()

        def focus_row():
            if not self.tab.isVisible():
                return
            self.tab.ensureWidgetVisible(row)
            if key == LAUNCHER_PATH_KEY:
                self.path.setFocus()
            elif key == AUTO_DAILY_KEY:
                row.switch_button.indicator.setFocus(Qt.TabFocusReason)

        QTimer.singleShot(0, self.tab, focus_row)
        return True

    def load_path(self):
        self.path.setText(self.basic[LAUNCHER_PATH_KEY])
        self.path.setCursorPosition(0)
        self.path_edited()

    def select_path(self, value):
        self.path.setText(value)
        self.apply_path()

    def path_edited(self):
        value = self.path.text().strip().strip('"')
        saved = value == self.basic[LAUNCHER_PATH_KEY]
        valid = False
        if not value:
            note = "点击清除按钮可移除已保存的路径。" if not saved else "未设置，可手动打开游戏。"
        elif Path(value).suffix.lower() not in (".exe", ".lnk"):
            note = "请选择 .exe 或 .lnk 文件。"
        elif not Path(value).is_file():
            note = "找不到文件，仍可手动打开游戏。"
        else:
            valid = True
            note = "已设置启动器。" if saved else "按回车应用此路径。"
        note = tr(note)
        if value and not saved and not valid and self.basic[LAUNCHER_PATH_KEY]:
            note += tr("已保留原路径。")
        self.apply.setVisible(not saved and bool(value))
        self.apply.setEnabled(valid)
        self.clear.setEnabled(bool(value or self.basic[LAUNCHER_PATH_KEY]))
        self.path.setToolTip(value)
        self.rows[LAUNCHER_PATH_KEY].contentLabel.setText(note)
        return valid

    def apply_path(self):
        if self.path_edited():
            self.basic[LAUNCHER_PATH_KEY] = self.path.text().strip().strip('"')
            self.load_path()
            self.changed()

    def clear_path(self):
        self.basic[LAUNCHER_PATH_KEY] = ""
        self.load_path()
        self.changed()

    def changed(self):
        self.state.sync()

    def app_changes(self):
        basic = changes(self.basic, [k for k in self.basic_keys if k != MCP_SERVER_KEY])
        notify = changes(self.notification, self.notify_keys)
        appearance = []
        if cfg.get(cfg.themeMode) != Theme.AUTO:
            appearance.append(f"{tr('应用主题')}    {self.tab.themeCard.choiceLabel.text()}  →  {tr('跟随系统')}")
        if cfg.get(cfg.language) != Language.AUTO:
            appearance.append(f"{tr('语言')}    {self.tab.languageCard.comboBox.currentText()}  →  {tr('跟随系统')}")
        return basic, notify, appearance

    def reset_defaults(self):
        basic, notify, appearance = self.app_changes()
        titles = {key: row.title.text() for key, row in self.rows.items()}
        lines = reset_lines(self.basic, basic, titles) + reset_lines(self.notification, notify, titles) + appearance
        if not lines or not confirm_reset(self.tab, tr("恢复软件默认设置"), lines,
                                          tr("保留任务、完成记录、截图方式及更新源。语言在重启后生效。")):
            return
        if self.state.busy or self.state.blocked:
            return
        save_values(self.basic, basic)
        save_values(self.notification, notify)
        for key in basic | notify:
            sync_row(self.rows[key])
        if cfg.get(cfg.themeMode) != Theme.AUTO:
            setTheme(Theme.AUTO, save=True)
        if cfg.get(cfg.language) != Language.AUTO:
            cfg.set(cfg.language, Language.AUTO)
        self.load_path()
        self.changed()

    def refresh(self):
        changed = sum(map(len, self.app_changes()))
        self.count.setText(tr("已调整 {count} 项", count=changed) if changed else "")
        self.reset.setEnabled(bool(changed) and not self.state.busy and not self.state.blocked)
        self.capture.contentLabel.setText(og.device_manager.get_preferred_capture() or tr("自动"))
        hint = start_description(self.basic)
        if self.basic[AUTO_DAILY_KEY] and self.state.cost():
            hint += "   " + self.state.cost()
        self.start_hint.setText(hint)
        enabled = self.basic[_HOTKEY] != "None"
        self.rows[_HOTKEY].contentLabel.setText(tr("启动、暂停或恢复执行器。" if enabled else "已关闭全局快捷键。"))
