from ok import og
from ok.ui.qt.common.design_system import DesignToken, configure_card_layout
from ok.ui.qt.common.OKIcon import OKIcon
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    CaptionLabel,
    FluentIcon,
    IconWidget,
    PrimaryPushButton,
    PushButton,
    SimpleCardWidget,
    SubtitleLabel,
)

from src.ui.i18n import tr

TWO_COLUMN_MIN_WIDTH = 760

TASK_ICONS = {
    "收获": FluentIcon.MAIL,
    "歼灭": FluentIcon.ROTATE,
    "付费商店": FluentIcon.TAG,
    "商店": FluentIcon.SHOPPING_CART,
    "招募": FluentIcon.PEOPLE,
    "前哨基地": FluentIcon.HOME,
    "方舟": FluentIcon.GAME,
    "Raid": FluentIcon.FLAG,
    "活动": FluentIcon.CALENDAR,
}


def show_daily(key=None):
    from src.ui.DailyTab import DailyTab

    window = og.main_window
    stack = window.stackedWidget
    for i in range(stack.count()):
        page = stack.widget(i)
        if isinstance(page, DailyTab):
            page.select_task(key, origin=stack.currentWidget())
            window.switchTo(page)
            return


def line(parent=None, spacing=DesignToken.SECTION_SPACING):
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def column(parent=None, spacing=DesignToken.SECTION_SPACING):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def center_wrapped_text(layout):
    # 直接在布局上设置 AlignVCenter 会限制换行后的高度。
    layout.setAlignment(Qt.AlignmentFlag(0))
    layout.insertStretch(0, 1)
    layout.addStretch(1)


def caption(text=""):
    label = CaptionLabel(text)
    label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
    label.setWordWrap(True)
    label.setTextFormat(Qt.PlainText)
    return label


def symbol(icon, size=DesignToken.ROW_SPACING):
    widget = IconWidget(icon)
    widget.setFixedSize(size, size)
    return widget


class Panel(SimpleCardWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.body = column(self)
        configure_card_layout(self.body)


class AdaptiveLayout(QObject):
    def __init__(self, page, apply):
        super().__init__(page)
        self.apply = apply
        page.viewport().installEventFilter(self)
        apply(page.viewport().width())

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self.apply(event.size().width())
        return False


def stack_layout(layout, stacked):
    layout.setDirection(QBoxLayout.TopToBottom if stacked else QBoxLayout.LeftToRight)


class RunButtons(QWidget):
    def __init__(self, state, *, primary=None):
        super().__init__()
        self.state = state
        self.connect_first = primary is not None
        buttons = line(self, 8)
        self.stop = PushButton(OKIcon.STOP, tr("停止"))
        self.stop.clicked.connect(state.stop)
        buttons.addWidget(self.stop)
        self.primary = primary if primary is not None else PrimaryPushButton()
        self._icon = None
        self.primary.clicked.connect(self.start)
        buttons.addWidget(self.primary)
        self.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        state.changed.connect(self.refresh)
        self.refresh()

    def start(self):
        self.state.run_primary(connect=self.connect_first)

    def refresh(self):
        state = self.state
        self.stop.setVisible(state.current is not None)
        self.stop.setEnabled(not state.blocked)
        self.primary.setText(tr(state.action(self.connect_first)))
        paused = state.run_status == "失焦暂停"
        icon = FluentIcon.PAUSE if state.run_status == "运行中" else FluentIcon.PLAY
        if icon != self._icon:
            self.primary.setIcon(icon)
            self._icon = icon
        self.primary.setEnabled(state.can_run_primary)
        self.primary.setToolTip(tr("切回游戏窗口后自动继续") if paused else "")


class TaskButton(PushButton):
    def __init__(self, state, key):
        super().__init__()
        self.state = state
        self.key = key
        self.clicked.connect(self.run)
        state.changed.connect(self.refresh)
        self.refresh()

    def dispose(self):
        self.state.changed.disconnect(self.refresh)

    def run(self):
        self.state.run(self.state.tasks[self.key])

    def refresh(self):
        task = self.state.tasks[self.key]
        current = task is self.state.current
        if current:
            text = self.state.action()
        elif task.enabled:
            text = "取消排队"
        else:
            text = "加入队列" if self.state.busy else "单独运行"
        self.setText(tr(text))
        self.setAccessibleName(f"{tr(self.key)} · {self.text()}")
        self.setEnabled(not self.state.blocked and not (current and self.state.run_status == "失焦暂停"))


class RunPanel(Panel):
    def __init__(self, state):
        super().__init__()
        self.state = state
        self.header = line()
        self.body.addLayout(self.header)
        text = QVBoxLayout()
        text.setSpacing(4)
        self.title = SubtitleLabel()
        self.title.setWordWrap(True)
        self.detail = caption()
        text.addWidget(self.title)
        text.addWidget(self.detail)
        self.header.addLayout(text, 1)
        self.actions = line(spacing=8)
        self.header.addLayout(self.actions)
        self.actions.addStretch(1)
        self.settings = PushButton(FluentIcon.CALENDAR, tr("日常设置"))
        self.settings.clicked.connect(lambda: show_daily())
        self.actions.addWidget(self.settings)
        self.buttons = RunButtons(state)
        self.actions.addWidget(self.buttons)
        self.cost = caption()
        self.body.addWidget(self.cost)
        state.changed.connect(self.refresh)
        self.refresh()

    def resizeEvent(self, event):
        stack_layout(self.header, event.size().width() < 620)
        super().resizeEvent(event)

    def refresh(self):
        self.title.setText(self.state.title)
        self.detail.setText(self.state.detail)
        queue = " → ".join(tr(t.name) for t in self.state.queue)
        if queue:
            text = tr("排队中") + "  " + queue
        else:
            text = self.state.cost() if not self.state.current and not self.state.issues else ""
        self.cost.setText(text)
        self.cost.setVisible(bool(text))
