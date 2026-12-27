import re
import threading

from ok.ui.qt.about.UpdateCard import ChangeLogView
from ok.ui.qt.common.design_system import DesignToken
from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QWidget
from qfluentwidgets import HorizontalSeparator, StrongBodyLabel

from src import update_config
from src.ui.common import column
from src.ui.i18n import tr


def _wrap_long_tokens(text):
    return re.sub(r'([!-~]{24})(?=[!-~])', r'\1' + '\u200b', text)


class ReleaseNotes(QWidget):
    loaded = Signal(object, str)

    def __init__(self, version, locale, update_card, change=None, change_title=''):
        super().__init__()
        self.locale = locale
        self.update_card = update_card
        self._target = None
        self._cache = {}
        self._pending = set()
        self._delay = QTimer(self)
        self._delay.setSingleShot(True)
        self._delay.timeout.connect(self._load_target)
        self.loaded.connect(self._received)

        layout = column(self, DesignToken.ROW_VERTICAL_PADDING)
        self.target_title = StrongBodyLabel()
        self.target_notes = ChangeLogView()
        self.separator = HorizontalSeparator()
        for widget in (self.target_title, self.target_notes, self.separator):
            layout.addWidget(widget)
            widget.hide()

        if change:
            self.tag = change.to_version
            title = change_title
            text = change.content
        else:
            dev = not version or version == 'dev'
            self.tag = update_config.latest_local_release() if dev else version
            title = tr('最近发布 {version}' if dev else '当前版本 {version}', version=self.tag)
            text = update_config.read_release_notes(self.tag, locale=locale)
        if self.tag:
            layout.addWidget(StrongBodyLabel(title))
        self.current_notes = ChangeLogView(_wrap_long_tokens(text) if text else tr('此版本暂无更新日志。'))
        layout.addWidget(self.current_notes)
        if update_card is not None:
            update_card.notes_target_changed.connect(self.show_target)

    def show_target(self, tag):
        show = bool(tag and tag != self.tag)
        key = (tag, update_config.resolve_git_url(self.update_card.config)) if show else None
        if key == self._target and (key in self._cache or key in self._pending or self._delay.isActive()):
            return
        self._delay.stop()
        self._target = key
        for widget in (self.target_title, self.target_notes, self.separator):
            widget.setVisible(show)
        if not key:
            return
        self.target_title.setText(tr('目标版本 {version}', version=tag))
        if key not in self._cache:
            local = update_config.read_release_notes(tag, locale=self.locale)
            if local:
                self._cache[key] = _wrap_long_tokens(local)
        self.target_notes.setPlainText(self._cache.get(key) or tr('正在读取更新日志…'))
        self._schedule()

    def showEvent(self, event):
        super().showEvent(event)
        self._schedule()

    def _schedule(self):
        if self.isVisible() and self._target and self._target not in self._cache and self._target not in self._pending:
            self._delay.start(180)

    def _load_target(self):
        key = self._target
        if not self.isVisible() or not key or key in self._pending or key in self._cache:
            return
        tag, git_url = key
        self._pending.add(key)

        def run():
            text = update_config.fetch_release_notes(tag, git_url, self.locale)
            try:
                self.loaded.emit(key, text)
            except RuntimeError:
                pass  # 主窗口可能已在网络请求期间关闭。

        threading.Thread(target=run, daemon=True, name='ok-nikke-release-notes').start()

    def _received(self, key, text):
        self._pending.discard(key)
        if text:
            self._cache[key] = _wrap_long_tokens(text)
        if key == self._target:
            self.target_notes.setPlainText(self._cache.get(key) or tr('暂时无法获取该版本的更新日志。'))
