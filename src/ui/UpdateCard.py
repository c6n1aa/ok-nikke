"""ok-nikke 自己的「关于 → 应用更新」卡片。

替换框架基于 pyappify 启动器的 UpdateCard（无 launcher 时它只会报「不支持」）。
对外接口保持与框架卡片一致，这样 MainWindow 的「启动 30 秒自动检查 + 导航徽标」逻辑
无需改动即可复用：`update_available_changed` / `check_started` / `check_for_updates()`。

所有 git/pip 逻辑都在根目录 update.py 里（唯一实现），本文件只负责界面与线程调度。
"""

from __future__ import annotations

import os
import threading

from ok.core.events import communicate
from ok.ui.qt.common.design_system import DesignToken, control_width
from ok.util.logger import Logger
from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, ComboBox, FluentIcon, MessageBox, PrimaryPushButton, PushButton

from src import update_config

logger = Logger.get_logger(__name__)

# 更新期间留给应用优雅退出的时间；超时则硬退（update.py 会等本进程真正消失）
GRACEFUL_EXIT_MS = 3000


class NikkeUpdateCard(QWidget):
    """版本选择 + 应用更新源/依赖镜像源切换 + 执行更新。"""

    update_available_changed = Signal(bool)
    check_started = Signal()
    _tags_loaded = Signal(object)
    _update_started = Signal(str, str)
    # 发现新版本时的通知范围：只弹窗口内 InfoBar（配「关于」页红点），不发系统托盘气泡
    # （框架的 MainWindow.show_notification 由 tray 参数决定是否调 notify_system()）
    NOTIFY_TRAY_BALLOON = False

    def __init__(self, current_version, pyappify_module=None, parent=None, exit_event=None,
                 download_url=None):
        super().__init__(parent)
        self.current_version = str(current_version or '')
        self.exit_event = exit_event
        self.download_url = download_url
        self.tags = []
        self._busy = False
        self._notified_version = None  # 已弹过通知的版本，避免自动检查与手动检查重复提示
        self.config = update_config.load()

        self.channel_combo = ComboBox(self)
        self.channel_combo.addItems([label for _, label in update_config.CHANNEL_OPTIONS])
        self.channel_combo.setFixedWidth(control_width())
        self.channel_combo.setCurrentIndex(update_config.CHANNEL_VALUES.index(self.config['channel']))
        self.channel_combo.currentIndexChanged.connect(self._channel_changed)

        self.pip_combo = ComboBox(self)
        self.pip_combo.addItems([label for _, label in update_config.PIP_INDEX_OPTIONS])
        self.pip_combo.setFixedWidth(control_width())
        pip_value = self.config['pip_index']
        pip_index = update_config.PIP_INDEX_VALUES.index(pip_value) if pip_value in update_config.PIP_INDEX_VALUES else 0
        self.pip_combo.setCurrentIndex(pip_index)
        self.pip_combo.currentIndexChanged.connect(self._pip_changed)

        self.version_combo = ComboBox(self)
        self.version_combo.setFixedWidth(control_width())
        self.version_combo.currentIndexChanged.connect(self._selection_changed)

        self.check_button = PushButton(FluentIcon.SYNC, '检查更新', self)
        self.check_button.clicked.connect(self.check_for_updates)
        self.update_button = PrimaryPushButton(FluentIcon.UPDATE, '更新', self)
        self.update_button.clicked.connect(self.update_to_selected_version)
        self.update_button.setEnabled(False)
        self.release_button = PushButton(FluentIcon.DOWNLOAD, '手动下载', self)
        self.release_button.clicked.connect(self._open_download_url)
        self.release_button.setVisible(bool(self.download_url))

        self.current_label = BodyLabel(f'当前版本 {self.current_version or "未知"}', self)
        self.status_label = BodyLabel('点击「检查更新」获取可用版本', self)
        self.status_label.setWordWrap(True)
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.notes_label = BodyLabel('', self)
        self.notes_label.setWordWrap(True)
        self.notes_label.setTextFormat(Qt.TextFormat.PlainText)
        self.notes_label.setVisible(False)
        # 上次更新失败过（update.py 落盘的记录）：直接显示原因，别让用户「还是旧版本但不知道为什么」
        failure = update_config.read_update_failure()
        if failure:
            self.status_label.setText(
                f'上次更新到 {failure["target"] or "目标版本"} 失败：{failure["reason"]}'
                f'（详见 logs/update.log；可重新点「检查更新」再试）')

        source_row = QHBoxLayout()
        source_row.setSpacing(DesignToken.ROW_SPACING)
        source_row.addWidget(BodyLabel('应用更新源', self))
        source_row.addWidget(self.channel_combo)
        source_row.addWidget(BodyLabel('Pip 镜像源', self))
        source_row.addWidget(self.pip_combo)
        source_row.addStretch(1)

        version_row = QHBoxLayout()
        version_row.setSpacing(DesignToken.ROW_SPACING)
        version_row.addWidget(BodyLabel('版本', self))
        version_row.addWidget(self.version_combo)
        version_row.addWidget(self.status_label, 1)
        version_row.addWidget(self.release_button)
        version_row.addWidget(self.check_button)
        version_row.addWidget(self.update_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(DesignToken.SECTION_SPACING)
        layout.addWidget(self.current_label)
        layout.addLayout(source_row)
        layout.addLayout(version_row)
        layout.addWidget(self.notes_label)

        self._tags_loaded.connect(self._apply_tags)
        self._update_started.connect(self._on_update_started)
        self._set_version_controls_visible(False)
        logger.info(f'nikke update card ready, current_version={self.current_version!r}, '
                    f'channel={self.config["channel"]!r}')

    # ------------------------------------------------------------ 对外接口（框架依赖）

    def check_for_updates(self):
        if self._busy:
            return
        self.check_started.emit()
        self._set_busy(True)
        self._set_status('正在检查更新…')
        url = update_config.resolve_git_url(self.config)
        logger.info(f'check updates from {url or "未配置"}')

        def run():
            tags, error = update_config.list_remote_tags()
            self._tags_loaded.emit((tags, error))

        threading.Thread(target=run, daemon=True, name='ok-nikke-update-check').start()

    def update_to_selected_version(self):
        if self._busy or self.version_combo.currentIndex() < 0:
            return
        target = self.version_combo.currentText()
        if not target:
            return
        direction = update_config.compare(target, self.current_version)
        action = '更新' if direction > 0 else '降级'
        confirm = MessageBox('确认' + action,
                             f'将把 ok-nikke 从 {self.current_version or "未知"} 切换到 {target}。\n\n'
                             f'{action}过程会联网拉取代码，必要时重装依赖；完成后应用会自动重启。'
                             f'\n期间请不要关闭电源或手动结束进程。',
                             self.window())
        if not confirm.exec():
            return
        self._set_busy(True)
        self._set_status('正在检查便携包目录…')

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
            self._set_status(f'启动更新失败：{error}')
            return
        logger.info(f'update to {target} started, quitting app')
        action = '更新' if update_config.compare(target, self.current_version) > 0 else '降级'
        self._set_status(f'正在{action}到 {target}，应用即将自动重启…')
        # 先请求优雅退出（保存配置/收尾线程），超时再硬退；update.py 会等本进程真正退出
        communicate.quit.emit()
        QTimer.singleShot(GRACEFUL_EXIT_MS, lambda: os._exit(0))

    # ------------------------------------------------------------ 内部

    def _clear_versions(self):
        self.tags = []
        self.version_combo.clear()
        self._set_version_controls_visible(False)
        self.update_button.setEnabled(False)
        self._set_notes('')
        self.update_available_changed.emit(False)

    def _apply_tags(self, result):
        tags, error = result
        self._set_busy(False)
        if error:
            self._clear_versions()
            self._set_status(f'检查更新失败：{error}')
            return
        # 只把正式版纳入可更新列表：预发布（v0.2.0-beta.1）不亮徽标、不进版本下拉，
        # 需要试的用户到 Release 页手动下载；这样「发布语义」与「更新语义」才对得上。
        # 下拉只列最近 MAX_VERSION_OPTIONS 个正式版（去掉当前版本），避免 tag 多了过长。
        self.tags = update_config.selectable_versions(tags, self.current_version)
        if not self.tags:
            self._clear_versions()
            self._set_status('未获取到任何正式版本')
            return
        self.version_combo.blockSignals(True)
        self.version_combo.clear()
        self.version_combo.addItems(self.tags)
        self.version_combo.blockSignals(False)
        newest_newer = update_config.newest_stable_update(tags, self.current_version)
        self.update_available_changed.emit(newest_newer is not None)
        # 发现新版本时主动通知（框架的 communicate.notification → 窗口内 InfoBar），只提示一次；
        # 「关于」页的红点徽标是常驻提示，托盘气泡按 NOTIFY_TRAY_BALLOON 关闭。
        if newest_newer is not None and newest_newer != self._notified_version:
            self._notified_version = newest_newer
            communicate.notification.emit(
                f'发现新版本 {newest_newer}，可在「关于 → 应用更新」一键升级。',
                'ok-nikke 更新', False, self.NOTIFY_TRAY_BALLOON, None, None, None)
        self._set_version_controls_visible(True)
        if newest_newer is not None:
            index = self.tags.index(newest_newer) if newest_newer in self.tags else 0
            self.version_combo.setCurrentIndex(index)
            self._set_status(f'发现新版本 {newest_newer}')
        else:
            self.version_combo.setCurrentIndex(0)
            prerelease_newer = update_config.newest_prerelease_update(tags, self.current_version)
            if prerelease_newer:
                self._set_status(f'已是最新正式版；预发布 {prerelease_newer} 不参与提示，'
                                 f'需要请到 Release 页手动下载')
            else:
                self._set_status('已是最新版本')
        self._selection_changed()

    def _selection_changed(self, _index=None):
        target = self.version_combo.currentText()
        if not target:
            self.update_button.setEnabled(False)
            self._set_notes('')
            return
        direction = update_config.compare(target, self.current_version)
        self.update_button.setText({1: '更新', -1: '降级'}.get(direction, '当前版本'))
        self.update_button.setEnabled(direction != 0 and not self._busy)
        if direction == 0:
            self._set_notes(f'当前已是 {target}。')
        else:
            action = '更新' if direction > 0 else '降级'
            self._set_notes(f'{action}后：{self.current_version or "未知"} → {target}'
                            f'（会重启应用；更新日志见 Release 页面）')

    def _channel_changed(self, index):
        if self._save_option('channel', index, update_config.CHANNEL_VALUES, self.channel_combo):
            self._clear_versions()
            self._set_status(f'应用更新源已切换为「{update_config.channel_label(self.config["channel"])}」，'
                             f'请重新检查更新')

    def _pip_changed(self, index):
        if self._save_option('pip_index', index, update_config.PIP_INDEX_VALUES, self.pip_combo):
            self._set_status(f'Pip 镜像源已切换为「{update_config.pip_index_label(self.config["pip_index"])}」，'
                             f'下次更新重装依赖时生效')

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
        self._set_status('更新源配置写入失败（configs/update.json）')
        return False

    def _open_download_url(self):
        if self.download_url:
            QDesktopServices.openUrl(QUrl(self.download_url))

    def _set_version_controls_visible(self, visible):
        self.version_combo.setVisible(visible)

    def _set_busy(self, busy):
        self._busy = busy
        self.check_button.setEnabled(not busy)
        self.channel_combo.setEnabled(not busy)
        self.pip_combo.setEnabled(not busy)
        self.version_combo.setEnabled(not busy)
        if busy:
            self.update_button.setEnabled(False)

    def _set_status(self, message: str):
        self.status_label.setText(message)

    def _set_notes(self, text: str):
        self.notes_label.setText(text)
        self.notes_label.setVisible(bool(text))
