from __future__ import annotations

import os
import re
import threading

from ok import og
from ok.core.events import communicate
from ok.ui.qt.common.design_system import DesignToken, control_width
from ok.util.logger import Logger
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    FluentIcon,
    IndeterminateProgressRing,
    MessageBox,
    PrimaryPushButton,
    PushButton,
)

from src import update_config
from src.ui.i18n import tr

logger = Logger.get_logger(__name__)

GRACEFUL_EXIT_MS = 3000


def update_error(message):
    if message == f'未找到 {update_config.UPDATE_SCRIPT}':
        return tr('未找到 {file}', file=update_config.UPDATE_SCRIPT)
    if message.startswith('退出码 '):
        return tr('退出码 {code}', code=message.removeprefix('退出码 '))
    if message.startswith('便携包缺少 ') and message.endswith('，请手动下载完整包'):
        name = message.removeprefix('便携包缺少 ').removesuffix('，请手动下载完整包')
        return tr('便携包缺少 {name}，请手动下载完整包', name=name)
    if match := re.fullmatch(r'旧进程 (\d+) 在 (\d+) 秒内没有退出', message):
        return tr('旧进程 {pid} 在 {seconds} 秒内没有退出', pid=match[1], seconds=match[2])
    if match := re.fullmatch(r'下载 (\S+) 失败：(.*)', message, re.DOTALL):
        return tr('下载 {version} 失败：{reason}', version=match[1], reason=tr(match[2]))
    if match := re.fullmatch(r'Git 获取版本列表失败 \((-?\d+)\): (.*)', message, re.DOTALL):
        return tr('Git 获取版本列表失败 ({code}): {reason}', code=match[1], reason=tr(match[2]))
    if message.startswith('切换代码失败：'):
        return tr('切换代码失败：{reason}', reason=message.removeprefix('切换代码失败：'))
    return tr(message)


class NikkeUpdateCard(QWidget):
    """AboutTab 调用 check_for_updates，MainWindow 订阅 check_started 和 update_available_changed。"""

    update_available_changed = Signal(bool)
    notes_target_changed = Signal(str)
    check_started = Signal()
    _tags_loaded = Signal(object)
    _update_started = Signal(str, str)
    NOTIFY_TRAY_BALLOON = False

    def __init__(self, current_version, pyappify_module=None, parent=None, exit_event=None,
                 download_url=None):
        super().__init__(parent)
        self.current_version = str(current_version or '')
        self.development = update_config.is_development_build(self.current_version)
        self.exit_event = exit_event
        self.download_url = download_url
        self.tags = []
        self._busy = False
        self._notified_version = None
        self.config = update_config.load()

        self.channel_combo = ComboBox(self)
        self.pip_combo = ComboBox(self)
        self.version_combo = ComboBox(self)
        channels = [tr(label) for _, label in update_config.CHANNEL_OPTIONS]
        mirrors = [tr(label) for _, label in update_config.PIP_INDEX_OPTIONS]
        metrics = self.channel_combo.fontMetrics()
        width = control_width(max(metrics.horizontalAdvance(label) for label in channels + mirrors) + 50)
        for combo in (self.channel_combo, self.pip_combo, self.version_combo):
            combo.setFixedWidth(width)
        self.channel_combo.addItems(channels)
        self.channel_combo.setCurrentIndex(update_config.CHANNEL_VALUES.index(self.config['channel']))
        self.channel_combo.currentIndexChanged.connect(self._channel_changed)

        self.pip_combo.addItems(mirrors)
        pip_value = self.config['pip_index']
        pip_index = update_config.PIP_INDEX_VALUES.index(pip_value) if pip_value in update_config.PIP_INDEX_VALUES else 0
        self.pip_combo.setCurrentIndex(pip_index)
        self.pip_combo.currentIndexChanged.connect(self._pip_changed)

        self.version_combo.currentIndexChanged.connect(self._selection_changed)
        self.version_combo.textActivated.connect(self.notes_target_changed)

        self.check_button = PushButton(FluentIcon.SYNC, tr('检查更新'), self)
        self.check_button.clicked.connect(self.check_for_updates)
        self.update_button = PrimaryPushButton(FluentIcon.UPDATE, tr('更新'), self)
        self.update_button.clicked.connect(self.update_to_selected_version)
        self.update_button.setEnabled(False)
        self.release_button = PushButton(FluentIcon.DOWNLOAD, tr('手动下载'), self)
        self.release_button.clicked.connect(self._open_download_url)
        self.release_button.setVisible(bool(self.download_url))

        current = (tr('检测到开发环境，请在独立便携包中更新') if self.development
                   else tr('当前版本 {version}', version=self.current_version))
        self.current_label = BodyLabel(current, self)
        self.current_label.setWordWrap(True)
        self.status_label = BodyLabel(tr('点击「检查更新」获取可用版本'), self)
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.notes_label = BodyLabel('', self)
        self.notes_label.setWordWrap(True)
        self.notes_label.setTextFormat(Qt.TextFormat.PlainText)
        self.notes_label.setVisible(False)
        failure = update_config.read_update_failure()
        if failure:
            self.status_label.setText(tr(
                '上次更新到 {target} 失败：{reason}（详见 logs/update.log；可重新点「检查更新」再试）',
                target=failure["target"] or tr("目标版本"), reason=update_error(failure["reason"])))

        options = QGridLayout()
        options.setHorizontalSpacing(DesignToken.ROW_SPACING)
        options.setVerticalSpacing(DesignToken.SECTION_SPACING)
        options.setColumnStretch(0, 1)
        self.version_label = BodyLabel(tr('目标版本'), self)
        for index, (label, combo) in enumerate((
            (BodyLabel(tr('应用更新源'), self), self.channel_combo),
            (BodyLabel(tr('Pip 镜像源'), self), self.pip_combo),
            (self.version_label, self.version_combo),
        )):
            combo.setAccessibleName(label.text())
            options.addWidget(label, index, 0)
            options.addWidget(combo, index, 1)

        self.progress = IndeterminateProgressRing(self, start=False)
        self.progress.setFixedSize(20, 20)
        self.progress.hide()
        status = QHBoxLayout()
        status.addWidget(self.progress)
        status.addWidget(self.status_label, 1)
        actions = QHBoxLayout()
        actions.setSpacing(8)
        actions.addStretch(1)
        actions.addWidget(self.release_button)
        actions.addWidget(self.check_button)
        actions.addWidget(self.update_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(DesignToken.SECTION_SPACING)
        layout.addWidget(self.current_label)
        layout.addLayout(options)
        layout.addLayout(status)
        layout.addWidget(self.notes_label)
        layout.addLayout(actions)

        self._tags_loaded.connect(self._apply_tags)
        self._update_started.connect(self._on_update_started)
        self.state = getattr(og.executor, "nikke_ui", None)
        if self.state is not None:
            self.state.changed.connect(self._refresh_action)
        self._set_version_controls_visible(False)
        logger.info(f'nikke update card ready, current_version={self.current_version!r}, '
                    f'channel={self.config["channel"]!r}')

    def check_for_updates(self):
        if self._busy:
            return
        self.check_started.emit()
        self._set_busy(True)
        self._set_status(tr('正在检查更新…'))
        url = update_config.resolve_git_url(self.config)
        logger.info(f'check updates from {url or "未配置"}')

        def run():
            try:
                tags, error = update_config.list_remote_tags()
            except Exception as exc:
                tags, error = [], str(exc) or type(exc).__name__
            self._tags_loaded.emit((tags, error))

        threading.Thread(target=run, daemon=True, name='ok-nikke-update-check').start()

    def update_to_selected_version(self):
        if self.development or self._busy or self.version_combo.currentIndex() < 0 or self._tasks_active():
            return
        target = self.version_combo.currentText()
        if not target:
            return
        direction = update_config.compare(target, self.current_version)
        message = tr('将把 ok-nikke 从 {current} 切换到 {target}。\n\n'
                     '{action}过程会联网拉取代码，必要时重装依赖；完成后应用会自动重启。'
                     '\n期间请不要关闭电源或手动结束进程。',
                     current=self.current_version or tr('未知'), target=target, action=tr('更新' if direction > 0 else '降级'))
        confirm = MessageBox(tr('确认更新' if direction > 0 else '确认降级'), message, self.window())
        if not confirm.exec() or self._tasks_active():
            return
        self._set_busy(True)
        self._set_status(tr('正在检查便携包目录…'))

        def run():
            try:
                update_config.start_update(target, wait_pid=os.getpid())
            except Exception as error:
                self._update_started.emit(target, str(error) or type(error).__name__)
                return
            self._update_started.emit(target, '')

        threading.Thread(target=run, daemon=True, name='ok-nikke-update-start').start()

    def _on_update_started(self, target, error):
        if error:
            logger.error(f'start update failed: {error}')
            self._set_busy(False)
            self._selection_changed()
            self._set_status(tr('启动更新失败：{error}', error=update_error(error)))
            return
        logger.info(f'update to {target} started, quitting app')
        action = '更新' if update_config.compare(target, self.current_version) > 0 else '降级'
        self._set_status(tr('正在{action}到 {target}，应用即将自动重启…', action=tr(action), target=target))
        communicate.quit.emit()
        QTimer.singleShot(GRACEFUL_EXIT_MS, lambda: os._exit(0))

    def _clear_versions(self):
        self.tags = []
        self.version_combo.clear()
        self._set_version_controls_visible(False)
        self.update_button.setEnabled(False)
        self._set_notes('')
        self.notes_target_changed.emit('')
        self.update_available_changed.emit(False)

    def _apply_tags(self, result):
        tags, error = result
        self._set_busy(False)
        if error:
            self._clear_versions()
            self._set_status(tr('检查更新失败：{error}', error=update_error(error)))
            return
        self.tags = update_config.selectable_versions(tags, self.current_version)
        if not self.tags:
            self._clear_versions()
            self._set_status(tr('未获取到任何正式版本'))
            return
        self.version_combo.blockSignals(True)
        self.version_combo.clear()
        self.version_combo.addItems(self.tags)
        self.version_combo.blockSignals(False)
        self._set_version_controls_visible(True)
        if self.development:
            self.update_available_changed.emit(False)
            self.version_combo.setCurrentIndex(0)
            self._set_status(tr('最近发布 {version}', version=self.tags[0]))
            self._selection_changed(0)
            return
        newest_newer = update_config.newest_stable_update(tags, self.current_version)
        self.update_available_changed.emit(newest_newer is not None)
        if newest_newer is not None and newest_newer != self._notified_version:
            self._notified_version = newest_newer
            communicate.notification.emit(
                tr('发现新版本 {version}，可在「关于 → 应用更新」一键升级。', version=newest_newer),
                tr('ok-nikke 更新'), False, self.NOTIFY_TRAY_BALLOON, None, None, None)
        if newest_newer is not None:
            index = self.tags.index(newest_newer) if newest_newer in self.tags else 0
            self.version_combo.setCurrentIndex(index)
            self._set_status(tr('发现新版本 {version}', version=newest_newer))
        else:
            self.version_combo.setCurrentIndex(0)
            prerelease_newer = update_config.newest_prerelease_update(tags, self.current_version)
            if prerelease_newer:
                self._set_status(tr('已是最新正式版；预发布 {version} 不参与提示，需要请到 Release 页手动下载',
                                    version=prerelease_newer))
            else:
                self._set_status(tr('已是最新版本'))
        self._selection_changed()
        self.notes_target_changed.emit(newest_newer or '')

    def _selection_changed(self, _index=None):
        target = self.version_combo.currentText()
        if not target:
            self.update_button.setEnabled(False)
            self._set_notes('')
            return
        self._refresh_action()
        if _index is not None:
            self.notes_target_changed.emit(target)
        if self.development:
            self._set_notes('')
            return
        direction = update_config.compare(target, self.current_version)
        action = tr({1: '更新', -1: '降级'}.get(direction, '当前版本'))
        self.update_button.setText(action)
        if direction == 0:
            self._set_notes(tr('当前已是 {target}。', target=target))
        else:
            self._set_notes(tr('{action}后将重启应用    {current} → {target}',
                               action=action, current=self.current_version or tr('未知'), target=target))

    def _tasks_active(self):
        return self.state is not None and (self.state.busy or self.state.blocked)

    def _refresh_action(self):
        if self.development:
            self.update_button.setEnabled(False)
            self.update_button.setToolTip(self.current_label.text())
            return
        target = self.version_combo.currentText()
        running = self._tasks_active()
        changed = bool(target and update_config.compare(target, self.current_version))
        self.update_button.setEnabled(changed and not self._busy and not running)
        self.update_button.setToolTip(tr('任务结束后可切换版本') if running else '')

    def _channel_changed(self, index):
        if self._save_option('channel', index, update_config.CHANNEL_VALUES, self.channel_combo):
            self._clear_versions()
            self._set_status(tr('应用更新源已切换为「{channel}」，请重新检查更新',
                                channel=tr(update_config.channel_label(self.config["channel"]))))

    def _pip_changed(self, index):
        if self._save_option('pip_index', index, update_config.PIP_INDEX_VALUES, self.pip_combo):
            self._set_status(tr('Pip 镜像源已切换为「{index}」，下次更新重装依赖时生效',
                                index=tr(update_config.pip_index_label(self.config["pip_index"]))))

    def _save_option(self, key, index, values, combo):
        if not 0 <= index < len(values):
            return False
        previous = self.config[key]
        updated = {**self.config, key: values[index]}
        if update_config.save(updated):
            self.config = updated
            return True
        blocked = combo.blockSignals(True)
        try:
            combo.setCurrentIndex(values.index(previous) if previous in values else 0)
        finally:
            combo.blockSignals(blocked)
        self._set_status(tr('更新源配置写入失败（configs/update.json）'))
        return False

    def _open_download_url(self):
        if self.download_url:
            QDesktopServices.openUrl(QUrl(self.download_url))

    def _set_version_controls_visible(self, visible):
        self.version_combo.setVisible(visible)
        self.version_label.setVisible(visible)
        self.update_button.setVisible(visible)

    def _set_busy(self, busy):
        self._busy = busy
        self.check_button.setEnabled(not busy)
        self.channel_combo.setEnabled(not busy)
        self.pip_combo.setEnabled(not busy)
        self.version_combo.setEnabled(not busy)
        self.progress.setVisible(busy)
        if busy:
            self.progress.start()
            self.update_button.setEnabled(False)
        else:
            self.progress.stop()

    def _set_status(self, message: str):
        self.status_label.setText(message)

    def _set_notes(self, text: str):
        self.notes_label.setText(text)
        self.notes_label.setVisible(bool(text))
