import os
import subprocess
import sys

import pywintypes
import win32con
import winerror
from ok import Logger
from ok.ui.qt.util.app import show_info_bar
from PySide6.QtCore import QCoreApplication, QRect, Qt
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QSystemTrayIcon
from qfluentwidgets import FluentIcon, MessageBox
from win32comext.shell import shell, shellcon

from src.ui.i18n import tr

logger = Logger.get_logger(__name__)


def _restart_admin(self):
    prompt = tr("PC版本需要管理员权限，请以管理员身份重新启动本程序!")
    dialog = MessageBox(QCoreApplication.translate("app", "Alert"), prompt, self.window())
    if not dialog.exec():
        return
    try:
        shell.ShellExecuteEx(
            fMask=shellcon.SEE_MASK_FLAG_DDEWAIT | shellcon.SEE_MASK_FLAG_NO_UI,
            hwnd=int(self.winId()), lpVerb="runas", lpFile=sys.executable,
            lpParameters=subprocess.list2cmdline(sys.argv), lpDirectory=os.getcwd(), nShow=win32con.SW_HIDE,
        )
    except pywintypes.error as error:
        if error.winerror == winerror.ERROR_CANCELLED:
            logger.info("Administrator restart cancelled")
            return
        logger.error(f"Administrator restart failed: {error}")
        show_info_bar(self.window(), f"{prompt}\n{error.strerror} ({error.winerror})", error=True)
        return
    logger.info("Elevated process launched, closing current instance")
    self.app.quit()


def restore_geometry(saved, default_size, minimum, screens):
    usable = [screen for screen in screens if screen.isValid()]
    if not usable:
        return QRect()
    screen = usable[0]
    target = QRect(saved["window_x"], saved["window_y"], saved["window_width"], saved["window_height"])
    if target.isValid():
        def area(rect):
            overlap = target.intersected(rect)
            return overlap.width() * overlap.height() if overlap.isValid() else 0

        screen = max(usable, key=area)
        if not area(screen):
            target = QRect()
    width, height = (target.width(), target.height()) if target.isValid() else default_size
    width = min(screen.width(), max(minimum[0], width))
    height = min(screen.height(), max(minimum[1], height))
    if not target.isValid():
        return QRect(screen.x() + (screen.width() - width) // 2, screen.y() + (screen.height() - height) // 2,
                     width, height)
    x = max(screen.left(), min(target.x(), screen.right() - width + 1))
    y = max(screen.top(), min(target.y(), screen.bottom() - height + 1))
    return QRect(x, y, width, height)


def _add_tray_actions(window):
    menu = window.tray.contextMenu()
    before = menu.actions()[0]
    state = window.start_tab.workbench.state

    def add(title, callback):
        action = QAction(tr(title), menu)
        action.triggered.connect(callback)
        menu.insertAction(before, action)
        return action

    add("显示主窗口", window.bring_to_front)
    primary = add("开始日常", lambda: state.run_primary(connect=True))
    stop = add("停止任务", state.stop)
    add("查看日志", window.start_tab.open_logs)
    menu.insertSeparator(before)

    def refresh():
        primary.setText(tr(state.action(connect=True)))
        primary.setEnabled(state.can_run_primary)
        stop.setVisible(state.current is not None)
        stop.setEnabled(not state.blocked)

    menu.aboutToShow.connect(refresh)
    window.destroyed.connect(state.dispose)


def apply():
    from ok.ui.qt.MainWindow import MainWindow

    original_init = MainWindow.__init__
    original_add = MainWindow.addSubInterface
    original_tray = MainWindow.on_tray_icon_activated

    def init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        if hasattr(self.start_tab, "workbench"):
            _add_tray_actions(self)

    def add_sub_interface(self, interface, icon, text, *args, **kwargs):
        if interface is getattr(self, "start_tab", None):
            icon, text = FluentIcon.HOME, tr("工作台")
        return original_add(self, interface, icon, text, *args, **kwargs)

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.bring_to_front()
        else:
            original_tray(self, reason)

    def set_window_size(self, width, height, min_width, min_height):
        areas = [screen.availableGeometry() for screen in QGuiApplication.screens()]
        rect = restore_geometry(self.ok_config, (width, height), (min_width, min_height), areas)
        self.navigationInterface.setMinimumExpandWidth(min_width)
        if rect.isValid():
            self.setMinimumSize(min(min_width, rect.width()), min(min_height, rect.height()))
            self.setGeometry(rect)
        else:
            self.setMinimumSize(min_width, min_height)
        if self.ok_config["window_maximized"]:
            self.setWindowState(Qt.WindowMaximized)
        if self.width() < min_width:
            self.update_navigation_width()
        else:
            self.apply_navigation_state()

    MainWindow.__init__ = init
    MainWindow.restart_admin = _restart_admin
    MainWindow.addSubInterface = add_sub_interface
    MainWindow.on_tray_icon_activated = tray_activated
    MainWindow.set_window_size = set_window_size
