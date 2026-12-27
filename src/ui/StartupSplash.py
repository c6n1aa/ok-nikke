from __future__ import annotations

from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.widget.BaseWindow import BaseWindow
from ok.util.logger import Logger
from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QVBoxLayout
from qfluentwidgets import BodyLabel, CaptionLabel, ProgressBar, SubtitleLabel

from src.ui.i18n import tr

logger = Logger.get_logger(__name__)

SPLASH_SIZE = (420, 150)
ICON_SIZE = 40


class StartupSplash(BaseWindow):
    def __init__(self, title, icon=None, version=None):
        super().__init__()
        self.titleBar.hide()
        self.setResizeEnabled(False)
        # setWindowFlags 会重建窗口句柄，须在其后调用 updateFrameless 重新绑定窗口效果。
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.updateFrameless()
        self.setWindowTitle(str(title))
        self._apply_size()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(DesignToken.CARD_PADDING, DesignToken.CARD_PADDING,
                                  DesignToken.CARD_PADDING, DesignToken.CARD_PADDING)
        layout.setSpacing(DesignToken.PAGE_SPACING)

        head = QHBoxLayout()
        head.setSpacing(DesignToken.PAGE_SPACING)
        icon_label = QLabel(self)
        icon_label.setFixedSize(ICON_SIZE, ICON_SIZE)
        if icon is not None:
            icon_label.setPixmap(icon.pixmap(ICON_SIZE, ICON_SIZE))
        head.addWidget(icon_label)
        head.addWidget(SubtitleLabel(str(title), self))
        head.addStretch(1)
        if version:
            head.addWidget(CaptionLabel(str(version), self))
        layout.addLayout(head)
        layout.addStretch(1)

        self.stage_label = BodyLabel('', self)
        layout.addWidget(self.stage_label)
        self.progress_bar = ProgressBar(self, useAni=False)
        self.progress_bar.setValue(0)
        layout.addWidget(self.progress_bar)

    def show_centered(self):
        self._apply_size()
        self._center_on_screen()
        self.show()
        self.raise_()
        self._flush()
        self._apply_size()
        self._center_on_screen()
        self._flush()

    def _apply_size(self):
        self.setFixedSize(*SPLASH_SIZE)
        self.resize(*SPLASH_SIZE)

    def _center_on_screen(self):
        screen = QApplication.primaryScreen()
        if screen is not None:
            self.move(screen.availableGeometry().center() - self.rect().center())

    def set_stage(self, text, percent):
        self.stage_label.setText(tr(text))
        self.progress_bar.setValue(int(percent))
        self._flush()

    def finish(self):
        self.close()
        self._flush()

    @staticmethod
    def _flush():
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
