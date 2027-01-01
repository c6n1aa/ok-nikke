import gettext
import importlib
import json
import os
import threading
import unittest
import zipfile
from contextlib import chdir
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import og
from ok.core.events import communicate
from ok.ui.qt.about.AboutTab import AboutTab
from ok.ui.qt.about.ProjectCard import ProjectCard
from ok.ui.qt.common.config import Language, Theme, cfg
from ok.ui.qt.settings.SettingTab import SettingTab
from ok.ui.qt.start.StartTab import StartTab
from ok.ui.qt.tasks.OneTimeTaskTab import OneTimeTaskTab
from ok.ui.qt.widget.Card import Card
from ok.util import GlobalConfig as global_config
from ok.util.config import Config
from PySide6.QtCore import QEvent, QLocale, QObject, QPoint, QRect, QSignalBlocker, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

from src import event_calendar, update_config
from src.config import config
from src.game_time import GAME_TZ
from src.patches import about_update
from src.patches.basic_options import AUTO_DAILY_KEY, LAUNCHER_PATH_KEY
from src.patches.main_window import restore_geometry
from src.patches.runtime import _FOCUS_GUARD
from src.ui.config_changes import editable_keys
from src.ui.DailyTab import DailyTab
from src.ui.Diagnostics import export_archive
from src.ui.records import RecordsDialog, clear_records, current_records
from src.ui.task_state import interception_mode, start_description


class TestGuiWorkbench(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.enterClassContext(patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"))
        cls.qt = QApplication.instance() or QApplication([])
        root = Path.cwd()
        (root / "dev_tools").mkdir(exist_ok=True)
        cls.enterClassContext(chdir(cls.enterClassContext(TemporaryDirectory(dir=root / "dev_tools"))))
        cls.enterClassContext(patch.object(Config, "config_folder", "config"))
        cls.save_impl = staticmethod(Config.save_file)
        cls.saved = cls.enterClassContext(patch.object(Config, "save_file", autospec=True))
        cls.enterClassContext(patch.object(event_calendar, "load_snapshot", return_value=None))
        cls.enterClassContext(patch.object(event_calendar, "refresh", side_effect=AssertionError))
        cls.enterClassContext(patch.object(update_config, "fetch_release_notes", return_value=""))
        cls.enterClassContext(patch("ok.ui.qt.start.StartCard.Handler"))
        app = SimpleNamespace(tr=str, title="ok-nikke", version="dev", overlay_state=lambda: {"boxes": False},
                              start_controller=Mock(starting=False))
        manager = Mock()
        cls.device = {"device": "windows", "nick": "NIKKE", "address": "", "connected": True,
                      "resolution": "1920x1080", "imei": "offline"}
        manager.get_devices.return_value = [cls.device]
        manager.get_preferred_device.return_value = cls.device
        manager.get_preferred_capture.return_value = "WGC"
        manager.windows_capture_config = config["windows"]
        manager.config = {"preferred": "offline", "interaction": "SyntheticTouch", "capture": "WGC"}
        settings = global_config.GlobalConfig([])
        ex = cls.executor = SimpleNamespace(
            scene=None, debug=False, current_task=None, paused=True, global_config=settings, onetime_tasks=[],
            trigger_tasks=[], onetime_task_queue=[], exclusive_owner=None, device_manager=manager,
            exit_event=threading.Event(), connected=lambda: True, can_capture=lambda: True,
            active_trigger_task_count=lambda: 0, stop_current_task=Mock(), start=Mock(), pause=Mock(),
            is_executor_thread=lambda: False, remove_onetime_task=Mock(), _wake_executor=Mock(),
        )
        ex.get_task_by_class = lambda typ: next((t for t in ex.onetime_tasks if isinstance(t, typ)), None)
        host = cls.host = QWidget()
        host.stackedWidget = QStackedWidget(host)
        host.switchTo = host.stackedWidget.setCurrentWidget
        options = cls.options = {**config, "gui_icon": str(root / config["gui_icon"])}
        cls.enterClassContext(patch.multiple(
            og, app=app, config=options, global_config=settings, executor=ex, device_manager=manager,
            main_window=host, ok=SimpleNamespace(exit_event=ex.exit_event),
            task_manager=SimpleNamespace(imported_scripts={}, has_custom=False),
        ))
        ex.basic_options = global_config.register_basic_options(settings)
        global_config.register_notification_options(settings)
        for module, name in config["onetime_tasks"]:
            task = getattr(importlib.import_module(module), name)(ex, app)
            task.load_config()
            task._now_game = lambda: datetime(2026, 12, 27, 17, tzinfo=GAME_TZ)
            ex.onetime_tasks.append(task)
        cls.home = host.start_tab = StartTab(options, ex.exit_event)
        cls.daily = DailyTab()
        cls.tasks = host.onetime_tab = OneTimeTaskTab()
        cls.settings = host.setting_tab = SettingTab()
        cls.about = host.about_tab = AboutTab(options, exit_event=ex.exit_event)
        cls.pages = (cls.home, cls.tasks, cls.daily, cls.settings, cls.about)
        for page in cls.pages:
            host.stackedWidget.addWidget(page)
        cls.state = cls.daily.state
        cls.addClassCleanup(cls.state.dispose)
        cls.addClassCleanup(host.close)

    @property
    def editor(self):
        editor = self.daily.editor
        assert editor is not None
        return editor

    def setUp(self):
        self.device["connected"] = True
        self.executor.current_task = None
        self.executor.onetime_task_queue.clear()
        self.executor.paused = False
        self.executor.stop_current_task.reset_mock()
        og.app.start_controller.start.reset_mock()
        configs = [self.settings.preferences.basic, self.settings.preferences.notification]
        for task in self.executor.onetime_tasks:
            configs.append(task.config)
            task._enabled = task._paused = False
            task.info.clear()
        for conf in configs:
            conf.update(deepcopy(conf.default))
        self.state.last_task = self.state._running = self.state._stopping = None
        self.state.outcome = ""
        self.state.issues = ()
        self.state.info = {}
        self.state.daily.last_issues = ()
        self.state.snapshot = None
        self.state.sync()
        self.daily.select_task("收获")
        self.editor.sync_values()
        self.saved.reset_mock()

    def show(self, page, width=1063, height=750):
        self.host.setFixedSize(width, height)
        self.host.stackedWidget.setFixedSize(width, height)
        self.host.switchTo(page)
        self.host.show()
        for _ in range(3):
            self.qt.processEvents()
            self.qt.sendPostedEvents(None, QEvent.DeferredDelete)

    def test_connection_dialog_has_opaque_panel_and_translated_cancel_button(self):
        from ok.ui.qt.MainWindow import StartLoadingDialog

        self.show(self.home, 900, 600)
        controller = Mock(stage_text="正在连接游戏", starting=True)
        translations = {"取消连接": "Cancel connection"}
        self.enterContext(patch.object(og.app, "tr", lambda text: translations.get(text, text)))
        self.enterContext(patch.object(og.app, "start_controller", controller))
        dialog = StartLoadingDialog(-1, self.host)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.hide)
        dialog.show()
        self.qt.processEvents()

        panel = dialog.widget.grab().toImage()
        self.assertEqual(255, panel.pixelColor(panel.width() // 2, 4).alpha())
        button = dialog.cancel_button
        label = dialog.loading_label
        self.assertEqual("Cancel connection", button.text())
        self.assertEqual(12, button.x() - label.x() - label.width())
        layout = dialog.widget.layout()
        assert layout is not None
        self.assertEqual(layout.count() - 2, layout.indexOf(button))
        button.click()
        controller.cancel_connection.assert_called_once_with()
        self.assertFalse(button.isEnabled())

    def test_switching_daily_groups_never_shows_a_top_level_window(self):
        class WindowObserver(QObject):
            def eventFilter(self, obj, event):
                if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
                    shown.append((type(obj).__name__, obj.windowTitle()))
                return False

        self.show(self.daily)
        shown = []
        observer = WindowObserver()
        self.qt.installEventFilter(observer)
        try:
            for key, button in self.daily.selectors.items():
                button.click()
                self.assertEqual(self.editor.key, key)
                self.assertEqual(self.editor.reset.isHidden(), not self.editor.keys)
            self.show(self.daily, 550, 402)
            for index, key in enumerate(self.state.tasks):
                self.daily.combo.setCurrentIndex(index)
                self.assertEqual(self.editor.key, key)
            self.qt.processEvents()
        finally:
            self.qt.removeEventFilter(observer)
        self.assertEqual([], shown)
        self.saved.assert_not_called()

    def test_replaced_editor_stops_listening_before_deferred_delete(self):
        previous = self.editor
        self.daily.select_task("商店")
        previous.status.setText("old")
        previous.run_button.setText("old")
        self.editor.task._enabled = True
        self.state.changed.emit()
        self.assertEqual("old", previous.status.text())
        self.assertEqual("old", previous.run_button.text())
        self.assertEqual("排队中", self.editor.status.text())
        self.assertEqual("取消排队", self.editor.run_button.text())
        self.saved.assert_not_called()

    def test_daily_origin_survives_tray_but_not_page_navigation(self):
        self.show(self.home)
        self.home.workbench.progress.items["商店"].click()
        self.assertIs(self.daily.origin, self.home)
        self.host.hide()
        self.show(self.daily)
        self.assertTrue(self.daily.back.isVisible())
        self.assertIs(self.daily.origin, self.home)
        self.show(self.tasks)
        self.show(self.daily)
        self.assertIsNone(self.daily.origin)
        self.assertTrue(self.daily.back.isHidden())

    def test_solo_status_is_independent_of_daily_membership(self):
        key = "商店"
        self.state.daily.config.update({key: False})
        self.daily.select_task(key)
        task = self.editor.task
        with patch.object(task, "is_completed", return_value=True):
            for status in ("已完成", "排队中", "运行中"):
                task._enabled = status != "已完成"
                self.executor.current_task = task if status == "运行中" else None
                self.state.sync()
                self.assertEqual(status, self.daily.selectors[key].status.text())
                self.assertEqual(status, self.editor.status.text())
                self.assertFalse(self.daily.memberships[key].isChecked())
                self.assertNotIn(key, self.state.members)
        self.saved.assert_not_called()

    def test_translate_labels_and_templates_without_changing_keys(self):
        labels = {"待执行": "[status]", "拦截战": "[mode]", "当前使用队伍 {team}": "[{team}]",
                  "已加入 {count} / {total} 组": "[{total}/{count}]", "单独运行": "[run]"}
        with patch.object(og.app, "tr", side_effect=lambda text: labels.get(text, text)):
            self.daily.select_task("方舟")
            self.state.changed.emit()
            self.assertEqual("拦截战", self.editor.tabs.currentRouteKey())
            self.assertEqual("待执行", self.state.status("方舟"))
            self.assertEqual("[status]", self.editor.status.text())
            self.assertEqual("[run]", self.editor.run_button.text())
            self.assertEqual("[1]", self.editor.rows["BOSS选择"].contentLabel.text())
            self.assertEqual(f"[9/{len(self.state.members)}]", self.daily.total.text())
        self.saved.assert_not_called()

    def test_daily_sidebar_aligns_labels_and_separates_the_switches(self):
        self.show(self.daily)
        sidebar = self.daily.sidebar
        title_edges = set()
        switch_centers = set()
        for key, button in self.daily.selectors.items():
            for label in (button.title, button.status):
                self.assertTrue(label.alignment() & Qt.AlignLeft)
                title_edges.add(label.mapTo(sidebar, QPoint()).x())
                self.assertIs(sidebar.childAt(label.mapTo(sidebar, label.rect().center())), button)
            switch = self.daily.memberships[key].indicator
            center = switch.mapTo(sidebar, switch.rect().center())
            switch_centers.add(center.x())
            self.assertLess(button.geometry().right(), switch.mapTo(sidebar, QPoint()).x())
            self.assertLessEqual(abs(center.y() - button.geometry().center().y()), 1)
        self.assertEqual(1, len(title_edges))
        self.assertEqual(1, len(switch_centers))
        self.daily.selectors["商店"].click()
        self.daily.selectors["商店"].click()
        self.saved.assert_not_called()
        self.daily.memberships["招募"].indicator.click()
        self.assertEqual("商店", self.editor.key)
        self.assertEqual(["商店"], [k for k, b in self.daily.selectors.items() if b.isChecked()])
        self.assertTrue(self.state.daily.config["招募"])
        self.saved.assert_called_once_with(self.state.daily.config)

    def test_shared_editor_no_duplicate_or_missing_fields(self):
        counts = {}
        for key, row in self.tasks.board.rows.items():
            self.show(self.tasks)
            row.edit.click()
            self.assertIs(self.host.stackedWidget.currentWidget(), self.daily)
            editor = self.editor
            self.assertEqual(editor.key, key)
            fields = set(editor.rows)
            if key == "方舟":
                fields.update(("拦截战", "异常拦截战"))
            self.assertEqual(fields, set(editor.keys))
            counts[key] = len(fields)
            self.daily.back.click()
            self.assertIs(self.host.stackedWidget.currentWidget(), self.tasks)
        self.assertEqual(list(counts.values()), [3, 1, 0, 6, 3, 6, 18, 3, 7])
        self.assertEqual(len(self.daily.memberships), 9)
        self.assertFalse(self.tasks.card_widgets)
        self.saved.assert_not_called()

    def test_mode_conflict_never_rewrites_legacy_config_on_open(self):
        conf = self.state.tasks["方舟"].config
        conf.update({"异常拦截战": True, "拦截战": True, "异常拦截队伍配置": True, "克拉肯": "5"})
        self.daily.select_task("方舟")
        editor = self.editor
        self.assertEqual("冲突", interception_mode(conf))
        self.assertTrue(editor.teams.isHidden())
        self.saved.assert_not_called()
        editor.mode.options["特殊"].click()
        self.assertEqual("特殊", interception_mode(conf))
        self.saved.assert_called_once_with(conf)
        editor.mode.options["异常"].click()
        self.assertEqual("异常", interception_mode(conf))
        self.assertFalse(editor.teams.isHidden())
        self.assertEqual(editor.rows["克拉肯"].combo_box.currentText(), "5")
        editor.rows["异常拦截队伍配置"].switch_button.setChecked(False)
        self.assertTrue(editor.teams.isHidden())
        self.assertEqual("5", conf["克拉肯"])
        editor.mode.options["不执行"].click()
        self.assertEqual("不执行", interception_mode(conf))

    def test_team_columns_follow_editor_width_and_reuse_selections(self):
        config = self.state.tasks["方舟"].config
        config.update({"异常拦截战": True, "拦截战": False, "异常拦截队伍配置": True, "克拉肯": "5"})
        self.daily.select_task("方舟")
        editor = self.editor
        combo = editor.rows["克拉肯"].combo_box
        for width, columns in ((1063, 5), (850, 3), (765, 2), (1063, 5)):
            with self.subTest(width=width):
                self.show(self.daily, width)
                positions = [editor.rows[key].pos() for key in editor.bosses]
                self.assertEqual(columns, len({point.x() for point in positions}))
                self.assertEqual(5, len({(p.x(), p.y()) for p in positions}))
                self.assertIs(combo, editor.rows["克拉肯"].combo_box)
                self.assertEqual("5", combo.currentText())
                self.assertEqual(0, self.daily.horizontalScrollBar().maximum())
        self.saved.assert_not_called()

    def test_shop_full_lists_wrap_after_edit_resize_and_reopen(self):
        task = self.state.tasks["商店"]
        task.config.update({"竞技场商店": True, "废铁商店": True})
        self.daily.select_task("商店")
        keys = ("优先购买列", "废铁骨架优先购买列", "破碎核心货币购买列")
        for key in keys:
            row = self.editor.rows[key]
            row.list_modified(list(row.options_available))
        self.saved.reset_mock()
        for width in (1063, 765, 550, 1063):
            with self.subTest(width=width):
                if width == 550:
                    self.daily.select_task("招募")
                    self.daily.select_task("商店")
                self.show(self.daily, width, 500)
                self.assertEqual(0, self.daily.horizontalScrollBar().maximum())
                for key in keys:
                    row = self.editor.rows[key]
                    label = row.list_text
                    self.assertTrue(label.isVisible())
                    self.assertEqual(row.options_available, task.config[key])
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                    self.assertLess(label.geometry().right(), row.switch_button.x())
                    if width < 800:
                        self.assertLess(row.contentLabel.geometry().bottom(), label.y())
        self.saved.assert_not_called()

    def test_limits_and_old_values_are_safe_on_display(self):
        config = self.state.tasks["歼灭"].config
        key = "使用珠宝歼灭次数"
        config.update({key: 55})
        self.state.sync()
        self.daily.select_task("歼灭")
        editor = self.editor
        editor.sync_values()
        spin = editor.rows[key].spin_box
        self.assertEqual((0, 10), (spin.minimum(), spin.maximum()))
        self.assertFalse(spin.text())
        spin.editingFinished.emit()
        self.assertIn("55", editor.hint.text())
        self.assertIn("本组将跳过", self.tasks.board.rows["歼灭"].summary.text())
        self.assertNotIn("上限 55", self.state.cost())
        self.assertEqual(55, config[key])
        self.saved.assert_not_called()
        spin.lineEdit().setText("10")
        spin.interpretText()
        spin.editingFinished.emit()
        self.assertEqual(10, config[key])
        self.saved.assert_called_once_with(config)
        spin.setValue(0)
        spin.setValue(10)
        spin.stepUp()
        self.assertEqual(10, config[key])
        self.assertIn("10 次", self.state.cost())

    def test_legacy_list_cancel_and_selective_group_reset(self):
        task = self.state.tasks["商店"]
        task.config.update({"优先购买列": [""], "竞技场商店": True, "废铁商店": True,
                            "_execution_states": {"shop_recycling": task._now_game().isoformat()}})
        self.daily.select_task("商店")
        editor = self.editor
        self.assertEqual([8, 3, 13], [len(editor.rows[k].options_available)
                                     for k in ("优先购买列", "废铁骨架优先购买列", "破碎核心货币购买列")])
        row = editor.rows["优先购买列"]
        row.list_modified([""])
        self.saved.assert_not_called()
        self.assertEqual([""], task.config["优先购买列"])
        selected = row.options_available[1::-1]
        row.list_modified(selected)
        editor.rows["竞技场商店"].switch_button.setChecked(False)
        self.assertTrue(row.isHidden())
        self.assertEqual(selected, task.config["优先购买列"])
        with patch("src.ui.TaskEditor.confirm_reset", side_effect=[False, True]):
            editor.reset_group()
            self.assertEqual(selected, task.config["优先购买列"])
            editor.reset_group()
        self.assertEqual([], task.config["优先购买列"])
        self.assertTrue(self.state.daily.config["商店"])
        self.assertTrue(task.is_done("shop_recycling", "week"))

    def test_existing_json_survives_browsing_edit_and_reset(self):
        task = self.state.tasks["活动"]
        values = deepcopy(task.default_config)
        values.update({"商店": True, "剧情": True, "扫荡关卡": "1-07",
                       "_execution_states": {"event_A_checkin": task._now_game().isoformat()}})
        path = Path("ActivityTest.json")
        path.write_text(json.dumps(values, ensure_ascii=False), encoding="utf-8")
        initial_bytes = path.read_bytes()
        with patch.object(Config, "save_file", self.save_impl), \
                patch.object(task, "config", Config("ActivityTest", task.default_config, folder=".")):
            self.daily.select_task("活动")
            self.show(self.daily)
            self.assertEqual(initial_bytes, path.read_bytes())
            self.editor.rows["扫荡关卡"].combo_box.setCurrentIndex(1)
            reloaded = Config("ActivityTest", task.default_config, folder=".")
            self.assertEqual(values | {"扫荡关卡": "1-09"}, dict(reloaded))
            with patch("src.ui.TaskEditor.confirm_reset", return_value=True):
                self.editor.reset_group()
            reloaded = Config("ActivityTest", task.default_config, folder=".")
            self.assertEqual(values["_execution_states"], reloaded["_execution_states"])
            self.assertTrue(reloaded["商店"])
            self.assertFalse(reloaded["剧情"])
            self.assertEqual(task.default_config["扫荡关卡"], reloaded["扫荡关卡"])

    def test_localized_task_controls_keep_original_config_values(self):
        from src.patches.config_controls import ModifyListDialog
        from src.ui.i18n import task_label

        directory = Path(__file__).resolve().parents[1] / "i18n"
        ark = self.state.tasks["方舟"]
        shop = self.state.tasks["商店"]
        for locale in ("zh_TW", "en_US", "ja_JP"):
            catalog = gettext.translation("ok", directory, languages=[locale])
            translate = catalog.gettext
            with self.subTest(locale=locale), patch.object(og.app, "tr", translate):
                for task in self.executor.onetime_tasks:
                    labels = [task.name, task.description, *editable_keys(task), *task.config_description.values()]
                    for spec in task.config_type.values():
                        options = spec.get("options_available", spec.get("options", []))
                        labels.extend(options)
                        self.assertEqual(len(options), len(set(map(translate, options))))
                    for label in labels:
                        if any("\u4e00" <= c <= "\u9fff" for c in label):
                            self.assertIn(label, catalog._catalog)
                self.assertEqual(translate("活动 {event} 小游戏").format(event="A {1}"),
                                 task_label("活动 A {1} 小游戏"))
                ark.config.update({"BOSS选择": "克拉肯", "异常拦截队伍配置": True})
                self.daily.select_task("方舟")
                combo = self.editor.rows["BOSS选择"].combo_box
                self.assertEqual(translate("克拉肯"), combo.text())
                combo.setCurrentIndex(1)
                self.assertEqual("镜像容器", ark.config["BOSS选择"])
                self.assertIn(translate("镜像容器"), self.state.summary("方舟"))
                with patch("src.ui.TaskEditor.confirm_reset", return_value=True):
                    self.editor.reset_group()
                self.assertEqual("克拉肯", ark.config["BOSS选择"])
                self.assertEqual(translate("克拉肯"), combo.text())

                shop.config.update({"废铁商店": True, "破碎核心货币购买列": ["珠宝"]})
                self.daily.select_task("商店")
                row = self.editor.rows["破碎核心货币购买列"]

                def add_item(dialog):
                    dialog.add_available_item("芯尘盒")
                    dialog.confirm()

                with patch.object(ModifyListDialog, "exec", add_item):
                    row.clicked()
                self.assertEqual(["珠宝", "芯尘盒"], shop.config[row.key])
                self.assertEqual(f'{translate("珠宝")} → {translate("芯尘盒")}', row.list_text.text())

    def test_localized_notices_preserve_dynamic_names_and_details(self):
        from src.globals import expire_message
        from src.ui.i18n import task_info_text
        from src.ui.UpdateCard import update_error
        from src.win_input import SyntheticTouch, SyntheticTouchError

        directory = Path(__file__).resolve().parents[1] / "i18n"
        catalog = gettext.translation("ok", directory, languages=["en_US"])
        with patch.object(og.app, "tr", catalog.gettext):
            events = [SimpleNamespace(display_name=name) for name in ("A {1}", "B")]
            self.assertEqual("Events ending within 24 hours: A {1}, B", expire_message(events))
            self.assertEqual("Minigame · A {1} · Incomplete", task_info_text("活动 A {1} 小游戏 · 未完成"))
            self.assertEqual("Could not download v1.2.3 · Network unreachable",
                             update_error("下载 v1.2.3 失败：网络不可达"))
            self.assertIn("git.exe", update_error("便携包缺少 git.exe，请手动下载完整包"))
            self.assertEqual("custom {error}", update_error("custom {error}"))
            touch = SyntheticTouch(Mock(), SimpleNamespace(hwnd=0))
            with self.assertRaisesRegex(SyntheticTouchError, "Touch input stopped"):
                touch.mouse_down(10, 20)

    def test_japanese_task_names_fit_the_daily_sidebar(self):
        directory = Path(__file__).resolve().parents[1] / "i18n"
        catalog = gettext.translation("ok", directory, languages=["ja_JP"])
        with patch.object(og.app, "tr", catalog.gettext):
            page = DailyTab()
            self.host.stackedWidget.addWidget(page)
            self.addCleanup(page.deleteLater)
            self.addCleanup(self.host.stackedWidget.removeWidget, page)
            self.show(page, 1063, 750)
            self.assertTrue(page.sidebar.isVisible())
            for selector in page.selectors.values():
                self.assertGreaterEqual(selector.title.width(), selector.title.sizeHint().width())
            self.show(page, 760, 550)
            self.assertTrue(page.compact.isVisible())
            self.assertEqual(0, page.horizontalScrollBar().maximum())
            self.host.switchTo(self.daily)

    def test_legacy_shop_order_is_preserved_in_the_native_dialog(self):
        from src.patches.config_controls import ModifyListDialog

        task = self.state.tasks["商店"]
        options = task.config_type["优先购买列"]["options_available"]
        original = options[0:2] + [""]
        task.config.update({"竞技场商店": True, "优先购买列": original})
        self.daily.select_task("商店")
        row = self.editor.rows["优先购买列"]
        with patch.object(ModifyListDialog, "exec", ModifyListDialog.cancel):
            row.clicked()
        self.saved.assert_not_called()
        self.assertEqual(original, task.config["优先购买列"])

        def reorder(dialog):
            dialog.list_widget.setCurrentRow(1)
            dialog.move_up()
            dialog.add_available_item(options[2])
            dialog.confirm()

        with patch.object(ModifyListDialog, "exec", reorder):
            row.clicked()
        self.assertEqual([options[1], options[0], options[2]], task.config["优先购买列"])
        self.saved.assert_called_once_with(task.config)

    def test_membership_is_independent_of_paid_action_and_solo_run(self):
        self.daily.select_task("招募")
        self.editor.rows["折扣普通招募"].switch_button.setChecked(True)
        self.assertNotIn("150", self.state.cost())
        self.assertIn("150", self.tasks.board.rows["招募"].summary.text())
        self.daily.memberships["招募"].setChecked(True)
        self.assertIn("150", self.state.cost())
        self.daily.switch.setChecked(False)
        self.assertNotIn("150", self.state.cost())
        self.editor.run_button.click()
        og.app.start_controller.start.assert_called_once_with(self.state.tasks["招募"])
        self.state.daily.config.update(dict.fromkeys(self.state.tasks, False))
        self.state.sync()
        self.assertEqual("仅领取任务奖励", self.tasks.board.hero.buttons.primary.text())

    def test_empty_records_focus_and_escape_stay_in_dialog(self):
        self.show(self.tasks)
        self.tasks.board.records.setFocus()
        for group in (None, "收获"):
            with self.subTest(group=group):
                dialog = RecordsDialog(self.host, self.state, group)
                self.addCleanup(dialog.deleteLater)
                dialog.show()
                try:
                    self.qt.processEvents()
                    self.assertFalse(dialog.boxes)
                    self.assertIs(dialog.cancelButton, self.host.focusWidget())
                    for key in (Qt.Key_Tab, Qt.Key_Backtab):
                        QTest.keyClick(dialog.cancelButton, key)
                        self.assertIs(dialog.cancelButton, self.host.focusWidget())
                    with patch.object(dialog, "reject") as cancel:
                        QTest.keyClick(dialog.cancelButton, Qt.Key_Escape)
                        cancel.assert_called_once_with()
                finally:
                    dialog.hide()
        self.saved.assert_not_called()

    def test_current_records_group_by_period_and_event(self):
        for key in ("付费商店", "商店"):
            task = self.state.tasks[key]
            for field, period in task.done_keys.items():
                task.mark_done(field, period)
        event = self.state.tasks["活动"]
        for key in ("event_A", "event_A_checkin", "event_B_shop"):
            event.mark_done(key)
        rows = list(current_records(self.state))
        self.assertEqual(2, len([r for r in rows if r.group == "活动"]))
        dialog = RecordsDialog(self.host, self.state, None)
        dialog.select("day")
        clear_records(self.state, dialog.selected())
        self.assertEqual(["week", "month", "week"], [r.period for r in current_records(self.state)])
        self.assertFalse(event.config["_execution_states"])
        dialog.deleteLater()

    def test_standalone_tasks_notify_once_on_completion(self):
        for task in self.state.tasks.values():
            with self.subTest(task=task.name), patch.object(task, "notification") as notify:
                communicate.task_done.emit(task)
                self.state.sync()
                notify.assert_called_once_with(f"{task.name} · 已结束", tray=True, error=False)

    def test_standalone_notification_reports_issues_and_errors(self):
        task = self.state.tasks["前哨基地"]
        task.info.update({"派遣": "执行失败", "咨询": "未完成", "突发剧情": "已跳过"})
        with patch.object(task, "notification") as notify:
            communicate.task_done.emit(task)
            notify.assert_called_once_with("前哨基地 · 已结束 · 部分项目未完成\n派遣（执行失败）、咨询（未完成）",
                                           tray=True, error=False)
            notify.reset_mock()
            task.info.clear()
            task.info["Error"] = "未进入前哨基地"
            communicate.task_done.emit(task)
            notify.assert_called_once_with("前哨基地 · 执行失败", tray=True, error=True)

    def test_daily_subtask_and_stop_do_not_send_completion_notifications(self):
        daily = self.state.daily
        task = self.state.tasks["商店"]
        with patch.object(task, "notification") as notify, patch.object(daily, "notification") as daily_notify, \
                patch.object(task, "run") as run:
            daily.run_task_by_class(type(task))
            run.assert_called_once_with()
            communicate.task_done.emit(daily)
            daily_notify.assert_not_called()
            notify.assert_not_called()
            self.state._stopping = task
            communicate.task_done.emit(task)
            notify.assert_not_called()

    def test_pending_interception_uses_daily_summary_and_progress(self):
        daily = self.state.daily
        ark = self.state.tasks["方舟"]
        ark.config.update({"拦截战": False, "异常拦截战": True, "只进行快速战斗": True})
        with patch.object(daily, "ensure_screen", return_value=True), \
                patch.object(daily, "_run_daily", side_effect=ark._do_interception), \
                patch.object(ark, "_do_interception_flow", return_value=False), \
                patch.object(ark, "log_info") as ark_log, patch.object(daily, "log_info") as daily_log:
            daily.run()
        self.assertFalse(any(c.kwargs.get("notify") for c in ark_log.call_args_list))
        notices = [c.args[0] for c in daily_log.call_args_list if c.kwargs.get("notify")]
        self.assertEqual(["日常已结束，拦截战（未完成）。"], notices)
        communicate.task_done.emit(daily)
        progress = self.home.workbench.progress
        self.assertIn("未完成", progress.title.text())
        self.assertEqual("拦截战", progress.detail.text())

    def test_passive_ending_is_cleared_by_next_run(self):
        task = self.state.daily
        task.info["模拟室"] = "未完成"
        task.last_issues = ("模拟室",)
        communicate.task_done.emit(task)
        self.assertIn("未完成", self.state.title)
        self.assertIn("模拟室", self.home.workbench.progress.detail.text())
        self.assertTrue(self.tasks.close_info_button.isHidden())
        self.assertTrue(self.tasks.board.hero.buttons.primary.isEnabled())
        self.tasks.board.hero.buttons.primary.click()
        og.app.start_controller.start.assert_called_once_with(task)
        task._enabled = True
        self.executor.current_task = task
        self.state.sync()
        self.assertFalse(self.state.issues)
        self.assertEqual("运行中", self.state.run_status)
        self.assertFalse(self.editor.content.isEnabled())

    def test_stop_and_execution_errors_are_distinct_without_confirmation(self):
        task = self.state.tasks["方舟"]
        for result, expected in (("stop", "已停止"), ("exception", "执行失败"), ("error", "执行失败")):
            task.info.clear()
            self.executor.current_task = task
            task._enabled = True
            self.state.sync()
            if result == "stop":
                self.state.stop()
            task.info["Error"] = "任务中断"
            task._enabled = False
            self.executor.current_task = None
            if result == "error":
                communicate.task_done.emit(task)
            else:
                communicate.task.emit(None)
            self.assertEqual(expected, self.state.outcome)
            if expected == "执行失败":
                self.assertIn("任务中断", self.state.detail)
            self.assertTrue(self.tasks.board.hero.buttons.primary.isEnabled())

    def test_pause_and_queue_do_not_replace_the_running_task(self):
        task = self.state.daily
        self.executor.current_task = task
        task._enabled = True
        task.info["当前步骤"] = "方舟"
        self.state.sync()
        self.assertEqual("运行中", self.state.status("方舟"))
        self.tasks.board.hero.buttons.primary.click()
        self.assertEqual("手动暂停", self.state.run_status)
        self.assertEqual("手动暂停", self.state.status("方舟"))
        self.home.workbench.actions.primary.click()
        self.assertFalse(task.paused)
        self.executor.paused = True
        with patch.object(_FOCUS_GUARD, "paused_for", return_value=True):
            self.state.sync()
            self.assertFalse(self.home.workbench.actions.primary.isEnabled())
            self.assertEqual("失焦暂停", self.state.run_status)
            self.home.workbench.actions.stop.click()
            self.executor.stop_current_task.assert_called_once()
        solo = self.state.tasks["招募"]
        solo._enabled = True
        self.executor.onetime_task_queue.append(solo)
        self.state.sync()
        self.assertIn("招募", self.tasks.board.hero.cost.text())
        self.tasks.board.rows["招募"].action.click()
        self.assertFalse(solo.enabled)
        self.assertTrue(task.enabled)

    def test_settings_activation_and_hidden_values(self):
        prefs = self.settings.preferences
        self.assertNotIn("Discord Webhook", prefs.rows)
        hidden = {"Use DirectML": "No", "Trigger Interval": 753, "Enable MCP Server": True}
        self.assertTrue(hidden.keys().isdisjoint(prefs.rows))
        self.assertFalse(prefs.advanced_keys)
        self.assertFalse(hasattr(prefs, "advanced_button"))
        prefs.basic.update(hidden)
        self.assertEqual(2, len(prefs.notify_keys))
        prefs.notification.update({"Discord Webhook": "keep"})
        for launch in (False, True):
            for daily in (False, True):
                prefs.rows["Auto Start Game When App Starts"].switch_button.setChecked(launch)
                prefs.rows[AUTO_DAILY_KEY].switch_button.setChecked(daily)
                text = start_description(prefs.basic)
                self.assertEqual(launch, "尝试连接" in text)
                self.assertEqual(daily, "运行一次日常" in text)
        with patch("src.ui.Preferences.confirm_reset", return_value=True), \
                patch("src.ui.Preferences.setTheme"), patch("src.ui.Preferences.cfg.set"):
            prefs.reset_defaults()
        self.assertFalse(prefs.basic[AUTO_DAILY_KEY])
        self.assertEqual("keep", prefs.notification["Discord Webhook"])
        self.assertEqual(hidden, {key: prefs.basic[key] for key in hidden})

    def test_release_and_debug_options_do_not_share_hidden_flags(self):
        advanced = {"Enable MCP Server", "Use DirectML", "Trigger Interval"}
        for debug in (True, False, True):
            with patch.dict(og.config, debug=debug):
                schema = global_config.create_basic_options()
                self.assertTrue(advanced.issubset(schema.default_config))
                self.assertEqual(advanced if debug else set(), advanced.intersection(editable_keys(schema)))

    def test_expanded_debug_settings_fit_at_minimum_window_width(self):
        settings = self.executor.global_config
        with patch.dict(og.config, debug=True):
            debug = global_config.create_basic_options()
        options = [(key, conf, debug if key == "Basic Options" else schema)
                   for key, conf, schema in settings.get_all_visible_configs()]
        with (patch.object(settings, "get_all_visible_configs", return_value=options),
              patch.object(og.ok, "_mcp_server", None, create=True)):
            tab = SettingTab()
        self.host.stackedWidget.addWidget(tab)
        self.addCleanup(tab.deleteLater)
        self.addCleanup(self.host.stackedWidget.removeWidget, tab)
        prefs = tab.preferences
        prefs.advanced_button.click()
        self.show(tab, 763, 551)
        self.assertEqual(0, tab.horizontalScrollBar().maximum())
        self.assertEqual(prefs.columns.Direction.LeftToRight, prefs.columns.direction())
        for key in ("Enable MCP Server", "Use DirectML", "Trigger Interval"):
            label = prefs.rows[key].contentLabel
            self.assertTrue(label.isVisible())
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        self.saved.assert_not_called()

    def test_reset_appearance_saves_theme_and_avoids_unnecessary_repaints(self):
        from qfluentwidgets.common import style_sheet

        self.show(self.settings)
        button_group = self.settings.themeCard.buttonGroup
        buttons = {b.property(cfg.themeMode.name): b for b in button_group.buttons()}
        combo = self.settings.languageCard.comboBox
        self.assertTrue(all(b.isVisible() for b in buttons.values()))
        self.assertTrue(combo.isVisible())
        path = Path.cwd() / "ui_config.json"
        theme, language = cfg.themeMode.value, cfg.language.value
        with (patch.object(cfg, "file", path), QSignalBlocker(cfg),
              patch("qfluentwidgets.common.config.darkdetect.theme", return_value="Light"),
              patch.object(style_sheet, "updateStyleSheet") as repaint,
              patch("src.ui.Preferences.confirm_reset", return_value=True)):
            try:
                cfg.set(cfg.language, Language.AUTO, save=False)
                cfg.set(cfg.themeMode, Theme.AUTO, save=False)
                for mode in (Theme.DARK, Theme.LIGHT):
                    buttons[mode].click()
                    self.assertEqual(mode, cfg.themeMode.value)
                    repaint.reset_mock()
                    self.settings.preferences.reset_defaults()
                    repaint.assert_called_once()
                    self.assertTrue(buttons[Theme.AUTO].isChecked())
                    data = json.loads(path.read_text(encoding="utf-8"))
                    self.assertEqual("Auto", data["QFluentWidgets"]["ThemeMode"])
                combo.setCurrentText(self.settings.languageCard.optionToText[Language.JAPANESE])
                self.assertEqual(Language.JAPANESE, cfg.language.value)
                repaint.reset_mock()
                self.settings.preferences.reset_defaults()
                repaint.assert_not_called()
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual("Auto", data["MainWindow"]["Language"])
            finally:
                cfg.set(cfg.language, language, save=False)
                cfg.set(cfg.themeMode, theme, save=False)

    def test_workbench_shortcut_focus_matches_launcher_configuration(self):
        prefs = self.settings.preferences
        indicator = prefs.rows[AUTO_DAILY_KEY].switch_button.indicator

        def open_settings(key):
            self.host.switchTo(self.settings)
            self.settings.goto_config(key)

        communicate.global_config.connect(open_settings)
        self.addCleanup(communicate.global_config.disconnect, open_settings)
        for path, expected in (("C:/NIKKE/Launcher.lnk", indicator), ("", prefs.path)):
            with self.subTest(path=path):
                prefs.basic.update({LAUNCHER_PATH_KEY: path})
                prefs.load_path()
                self.device["connected"] = False
                self.show(self.home, 760, 450)
                self.home.workbench.refresh()
                before = dict(prefs.basic)
                self.home.workbench.launcher.click()
                self.qt.processEvents()
                self.assertIs(self.settings, self.host.stackedWidget.currentWidget())
                self.assertIs(expected, self.host.focusWidget())
                self.assertTrue(self.settings.viewport().rect().contains(
                    expected.mapTo(self.settings.viewport(), expected.rect().center())))
                self.assertEqual(before, dict(prefs.basic))
        self.saved.assert_not_called()

    def test_invalid_launcher_path_keeps_old_value(self):
        prefs = self.settings.preferences
        old = str(Path("previous.exe").resolve())
        prefs.basic.update({LAUNCHER_PATH_KEY: old})
        prefs.load_path()
        prefs.path.setText("missing.exe")
        prefs.apply_path()
        self.assertEqual(old, prefs.basic[LAUNCHER_PATH_KEY])
        with patch.object(Path, "is_file", return_value=True):
            prefs.path.setText('"C:/NIKKE/Launcher.lnk"')
            prefs.apply_path()
        self.assertEqual("C:/NIKKE/Launcher.lnk", prefs.basic[LAUNCHER_PATH_KEY])
        prefs.clear_path()
        self.assertEqual("", prefs.basic[LAUNCHER_PATH_KEY])

    def test_browse_rejects_wrong_suffix_and_cancel_keeps_last_path(self):
        prefs = self.settings.preferences
        row = prefs.rows[LAUNCHER_PATH_KEY]
        prefs.basic.update({LAUNCHER_PATH_KEY: "previous.exe"})
        prefs.load_path()
        with patch.object(row, "_initial_directory", return_value="."), \
                patch.object(Path, "is_file", return_value=True), \
                patch("PySide6.QtWidgets.QFileDialog.getOpenFileName",
                      side_effect=[("invalid.txt", ""), ("", ""), ("C:/Game/Nikke.LNK", "")]):
            row.browse_button.click()
            self.assertIn("保留原路径", row.contentLabel.text())
            row.browse_button.click()
            self.assertEqual("previous.exe", prefs.basic[LAUNCHER_PATH_KEY])
            self.saved.assert_not_called()
            row.browse_button.click()
        self.assertEqual("C:/Game/Nikke.LNK", prefs.basic[LAUNCHER_PATH_KEY])
        self.saved.assert_called_once_with(prefs.basic)

    def test_ocr_remains_available_when_executor_is_ready(self):
        self.show(self.home)
        button = self.home.ocr_button
        self.assertTrue(button.isVisible())
        self.assertTrue(button.isEnabled())
        self.executor.paused = True
        self.state.sync()
        self.assertTrue(button.isVisible())
        self.assertFalse(button.isEnabled())
        self.assertIn("启动执行器", button.toolTip())

    def test_raid_rush_calendar_and_record(self):
        raid = self.state.tasks["Raid"]
        raid.config.update({"协同作战": False, "个人突袭": False, "突击狂潮": True})
        now = 1798720000
        self.state.snapshot = event_calendar.CalendarSnapshot(
            fetched_at=now, events=(), status={"version_event": [
                {"type": "RaidRush", "start_time": "1798686000", "end_time": "1801079999"},
            ]})
        calendar = self.home.workbench.calendar
        with patch.object(event_calendar.time, "time", return_value=now):
            calendar.refresh()
            self.assertEqual("待执行", self.state.status("Raid"))
            self.assertEqual("突击狂潮", self.state.summary("Raid"))
            _, heading, _, status, _ = calendar.rows[-1]
            self.assertEqual("突击狂潮", heading.toolTip())
            self.assertEqual("开放中", status.text())
        raid.mark_done("raid_rush")
        self.assertEqual(["突击狂潮"], [r.label for r in current_records(self.state, "Raid")])
        self.assertEqual("已完成", self.state.status("Raid"))

    def test_calendar_elides_on_resize_without_refreshing_events(self):
        self.show(self.home)
        calendar = self.home.workbench.calendar
        title = "很长的活动名称" * 10
        heading = calendar.rows[0][1]
        heading.set_title(title)
        with patch.object(calendar, "refresh") as refresh:
            original = heading.text()
            self.show(self.home, 765)
            self.assertLess(len(heading.text()), len(original))
            self.assertEqual(title, heading.toolTip())
            self.show(self.home)
            self.assertEqual(original, heading.text())
            refresh.assert_not_called()

    def test_disconnected_connect_only_and_daily_are_distinct(self):
        self.executor.paused = True
        self.device["connected"] = False
        self.state.sync()
        self.home.workbench.actions.primary.click()
        og.app.start_controller.start.assert_called_once_with()
        self.executor.paused = False
        self.device["connected"] = True
        self.state.sync()
        self.home.workbench.actions.primary.click()
        og.app.start_controller.start.assert_called_with(self.state.daily)
        self.assertEqual("日历未知", self.state.status("活动"))

    def test_resuming_queue_after_disconnect_never_inserts_an_extra_daily(self):
        queued = self.state.tasks["方舟"]
        queued._enabled = True
        self.executor.onetime_task_queue.append(queued)
        self.executor.paused = True
        self.device["connected"] = False
        self.state.sync()
        self.assertEqual("继续队列", self.home.workbench.actions.primary.text())
        self.home.workbench.actions.primary.click()
        og.app.start_controller.start.assert_called_once_with()
        self.assertEqual([queued], self.executor.onetime_task_queue)
        self.assertFalse(self.state.daily.enabled)

    def test_daily_can_be_queued_or_removed_while_a_solo_task_is_active(self):
        self.executor.current_task = self.state.tasks["方舟"]
        self.executor.current_task._enabled = True
        self.state.sync()
        button = self.tasks.board.daily_queue
        self.assertFalse(button.isHidden())
        button.click()
        og.app.start_controller.start.assert_called_once_with(self.state.daily)
        self.state.daily._enabled = True
        self.state.sync()
        button.click()
        self.assertFalse(self.state.daily.enabled)
        self.assertTrue(self.executor.current_task.enabled)

    def test_task_reload_rebinds_the_open_editor(self):
        key = "前哨基地"
        self.daily.select_task(key)
        original = self.state.tasks[key]
        position = self.executor.onetime_tasks.index(original)
        replacement = type(original)(self.executor, og.app)
        replacement.load_config()
        self.executor.onetime_tasks[position] = replacement
        self.state.reload()
        self.assertIs(self.editor.task, replacement)
        self.editor.rows["派遣"].switch_button.setChecked(False)
        self.assertTrue(original.config["派遣"])
        self.assertFalse(replacement.config["派遣"])

    def create_about(self, version="v1.0.0", locale="zh_CN", change=None, *, updates=True):
        root = Path(self.enterContext(TemporaryDirectory(dir=Path.cwd())))
        folder = root / "changelog"
        folder.mkdir()
        (folder / "v1.0.0.md").write_text("### 更新日志\n- 当前说明。\n### Release Notes\n- Installed.", encoding="utf-8")
        (folder / "v0.9.0.md").write_text("#### 修复\n- 历史说明。\n", encoding="utf-8")
        self.enterContext(patch.object(update_config, "package_root", return_value=str(root)))
        self.enterContext(patch.object(about_update, "pending_version_change", return_value=change))
        self.enterContext(patch.object(og.app, "locale", QLocale(locale), create=True))
        tab = AboutTab({**self.options, "version": version}, None if updates else SimpleNamespace())
        self.host.stackedWidget.addWidget(tab)
        self.addCleanup(tab.deleteLater)
        self.addCleanup(self.host.stackedWidget.removeWidget, tab)
        return tab

    def test_about_always_has_one_changelog_before_disclaimer(self):
        for version, updates, expected in (("v1.0.0", True, "• 当前说明。"), ("dev", False, "• 当前说明。"),
                                           ("v2.0.0", True, "此版本暂无更新日志。")):
            with self.subTest(version=version):
                tab = self.create_about(version, updates=updates)
                self.show(tab, 765, 551)
                cards = sorted(tab.findChildren(Card), key=tab.vBoxLayout.indexOf)
                titles = [card.titleLabel.text() for card in cards]
                self.assertEqual(1, titles.count("更新日志"))
                self.assertEqual(titles.index("更新日志") + 1, titles.index(tab.tr("Disclaimer")))
                self.assertTrue(tab.changelog.current_notes.isVisible())
                self.assertEqual(expected, tab.changelog.current_notes.toPlainText())
                self.assertFalse(tab.changelog.target_notes.isVisible())
                self.assertEqual(0, tab.horizontalScrollBar().maximum())
                if updates:
                    assert tab.update_card is not None
                    self.assertFalse(hasattr(tab.update_card, "notes_button"))
                    self.assertTrue(tab.update_card.release_button.isVisible())
        self.saved.assert_not_called()

    def test_about_faq_uses_effective_language_and_preserves_download_link(self):
        from ok.ui.qt.about.LinksBar import LinksBar

        for locale in ("zh_CN", "zh_TW", "en_US", "ja_JP"):
            with self.subTest(locale=locale), patch.object(QDesktopServices, "openUrl") as opened:
                tab = self.create_about(locale=locale)
                bar = tab.version_card.findChild(LinksBar)
                assert bar is not None
                bar.open_url("faq")
                doc = "docs/getting-started.md" if locale.startswith("zh") else "docs/en/getting-started.md"
                self.assertTrue(opened.call_args.args[0].path().endswith("/" + doc))
                self.assertEqual(self.options["links"]["default"]["download"], bar.get_url("download"))

    def test_about_startup_change_uses_same_card_in_effective_language(self):
        from qfluentwidgets import StrongBodyLabel

        for action, previous in (("update", "v0.9.0"), ("downgrade", "v1.1.0")):
            change = {"action": action, "from_version": previous, "to_version": "v1.0.0"}
            tab = self.create_about(locale="en_US", change=change)
            self.show(tab)
            self.assertEqual("• Installed.", tab.changelog.current_notes.toPlainText())
            labels = [label.text() for label in tab.findChildren(StrongBodyLabel)]
            self.assertEqual(1, sum(previous in line and "v1.0.0" in line for line in labels))
            self.assertEqual(1, labels.count("更新日志"))

    def test_dev_build_previews_versions_without_offering_update(self):
        tab = self.create_about("dev")
        self.show(tab)
        card = tab.update_card
        assert card is not None
        self.assertEqual("开发版本", tab.version_card.contentLabel.text())
        self.assertIn("便携包", card.current_label.text())
        badge = Mock()
        card.update_available_changed.connect(badge)
        with (patch("src.ui.UpdateCard.communicate") as events,
              patch("src.ui.UpdateCard.MessageBox") as confirm,
              patch.object(update_config, "start_update") as start):
            card._apply_tags((["v1.0.0", "v0.9.0"], ""))
            badge.assert_called_once_with(False)
            events.notification.emit.assert_not_called()
            self.assertTrue(card.check_button.isEnabled())
            self.assertTrue(card.release_button.isVisible())
            self.assertTrue(card.version_combo.isVisible())
            self.assertFalse(card.update_button.isEnabled())
            self.assertNotIn("发现新版本", card.status_label.text())
            card.version_combo.setCurrentIndex(1)
            self.state.changed.emit()
            self.assertIn("历史说明", tab.changelog.target_notes.text())
            self.assertFalse(card.update_button.isEnabled())
            self.assertTrue(card.notes_label.isHidden())
            card.update_to_selected_version()
            confirm.assert_not_called()
            start.assert_not_called()
        self.saved.assert_not_called()

    def test_about_offline_target_selection_keeps_current_notes(self):
        tab = self.create_about()
        self.show(tab, 550, 402)
        card, notes = tab.update_card, tab.changelog
        assert card is not None
        with patch.object(QDesktopServices, "openUrl") as browser:
            card._apply_tags((["v1.0.0", "v0.9.0"], ""))
            self.assertTrue(notes.target_notes.isHidden())
            card.version_combo.textActivated.emit("v0.9.0")
            self.qt.processEvents()
            self.assertEqual("【修复】\n• 历史说明。", notes.target_notes.text())
            self.assertEqual("• 当前说明。", notes.current_notes.text())
            self.assertFalse(notes._delay.isActive())
            self.assertEqual(0, tab.horizontalScrollBar().maximum())
            card._apply_tags(([], "offline"))
            self.assertTrue(notes.target_notes.isHidden())
            self.assertTrue(notes.current_notes.isVisible())
            browser.assert_not_called()
        self.saved.assert_not_called()

    def test_about_delayed_target_preview_ignores_stale_replies(self):
        tab = self.create_about()
        self.show(self.home)
        card, notes = tab.update_card, tab.changelog
        assert card is not None
        browser = self.enterContext(patch.object(QDesktopServices, "openUrl"))
        with patch("src.ui.UpdateCard.communicate"):
            card._apply_tags((["v1.2.0", "v1.1.0", "v1.0.0", "v0.9.0"], ""))
        self.assertFalse(notes._delay.isActive())
        self.show(tab, 765, 551)
        self.assertTrue(notes._delay.isActive())

        def delayed_request():
            with patch("src.ui.ReleaseNotes.threading.Thread") as worker:
                notes._delay.stop()
                notes._load_target()
                worker.return_value.start.assert_called_once_with()
                return worker.call_args.kwargs["target"]

        first = delayed_request()
        card.version_combo.setCurrentIndex(1)
        second = delayed_request()
        long_text = "The shop now wraps long lists to fit the window. " * 32
        with patch.object(update_config, "fetch_release_notes", side_effect=[long_text, "过期说明。"]):
            second()
            first()
        for _ in range(8):
            self.qt.processEvents()
        self.assertEqual(long_text, notes.target_notes.text())
        self.assertIn("v1.1.0", notes.target_title.text())
        self.assertGreaterEqual(notes.target_notes.height(), notes.target_notes.heightForWidth(notes.target_notes.width()))
        card.version_combo.setCurrentIndex(0)
        self.assertEqual("过期说明。", notes.target_notes.text())
        self.assertFalse(notes._delay.isActive())
        with patch.object(update_config, "save", return_value=True):
            card.channel_combo.setCurrentIndex(1 if card.config["channel"] != "github" else 2)
        self.assertTrue(notes.target_notes.isHidden())
        self.assertEqual("• 当前说明。", notes.current_notes.text())
        browser.assert_not_called()

    def test_about_target_failure_is_recoverable_and_does_not_block_the_update(self):
        tab = self.create_about()
        self.show(tab, 765, 551)
        card, notes = tab.update_card, tab.changelog
        assert card is not None
        with patch("src.ui.UpdateCard.communicate"):
            card._apply_tags((["v1.2.0", "v1.0.0"], ""))
        self.assertIn("v1.2.0", notes.target_title.text())
        self.assertTrue(notes.target_notes.isVisible())
        old_source = update_config.resolve_git_url(card.config)
        other_index = 2 if old_source == update_config.resolve_git_url({"channel": "github"}) else 1
        with (patch("src.ui.ReleaseNotes.threading.Thread") as worker,
              patch.object(update_config, "fetch_release_notes", side_effect=["", "新来源 " + "a" * 240]) as get):
            notes._delay.stop()
            notes._load_target()
            worker.call_args.kwargs["target"]()
            self.assertIn("无法获取", notes.target_notes.text())
            self.assertTrue(card.update_button.isEnabled())
            with patch.object(update_config, "save", return_value=True):
                card.channel_combo.setCurrentIndex(other_index)
            card._apply_tags((["v1.2.0"], ""))
            notes._delay.stop()
            notes._load_target()
            worker.call_args.kwargs["target"]()
            self.assertEqual(2, get.call_count)
            self.assertNotEqual(old_source, get.call_args.args[1])
        for _ in range(8):
            self.qt.processEvents()
        self.assertEqual("新来源 " + "a" * 240, notes.target_notes.text().replace("\u200b", ""))
        self.assertEqual(0, tab.horizontalScrollBar().maximum())
        self.assertEqual("• 当前说明。", notes.current_notes.text())

    def test_narrow_pages_fit_and_running_controls_stay_visible(self):
        assert self.about.update_card is not None
        self.about.update_card._apply_tags((["v1.0.0", "v0.9.0"], ""))
        self.assertFalse(self.about.update_card.release_button.isHidden())
        self.executor.current_task = self.state.daily
        self.state.daily._enabled = True
        self.state.sync()
        self.daily.select_task("方舟")
        for width, height in ((1063, 750), (760, 550), (550, 402)):
            for page in self.pages:
                with self.subTest(page=type(page).__name__, width=width):
                    self.show(page, width, height)
                    self.assertEqual(0, page.horizontalScrollBar().maximum())
                    if page == self.about:
                        for card in page.group.findChildren(ProjectCard):
                            title = card.titleLabel
                            self.assertGreaterEqual(title.height(), title.heightForWidth(title.width()))
                    if page == self.tasks:
                        stop = self.tasks.board.hero.buttons.stop
                        self.assertTrue(stop.isVisible())
                        self.assertLess(stop.mapTo(page.viewport(), stop.rect().bottomRight()).y(), height)
        self.assertFalse(self.daily.compact.isHidden())
        self.assertTrue(self.daily.sidebar.isHidden())

    def test_small_window_focus_pause_preserves_return_and_stop(self):
        self.executor.current_task = self.state.daily
        self.state.daily._enabled = True
        self.executor.paused = True
        with patch.object(_FOCUS_GUARD, "paused_for", return_value=True):
            self.show(self.home, 550, 402)
            self.home.workbench.progress.items["方舟"].click()
            self.show(self.daily, 550, 402)
            self.assertEqual(0, self.daily.horizontalScrollBar().maximum())
            self.assertEqual("返回工作台", self.daily.back.accessibleName())
            self.assertTrue(self.daily.actions.stop.isVisible())
            self.assertFalse(self.daily.actions.primary.isEnabled())
            self.daily.back.click()
            self.assertIs(self.home, self.host.stackedWidget.currentWidget())
            self.assertEqual(0, self.home.horizontalScrollBar().maximum())


class TestDesktopHelpers(unittest.TestCase):
    def test_small_saved_geometry_fits_current_available_screen(self):
        sizes = config["gui"]["window_size"]
        default = sizes["width"], sizes["height"]
        minimum = sizes["min_width"], sizes["min_height"]
        saved = {"window_width": 600, "window_height": 450, "window_x": 710, "window_y": 250}
        normal = QRect(0, 0, 1366, 720)
        small = QRect(0, 0, 800, 490)
        self.assertEqual(QRect(466, 120, 900, 600), restore_geometry(saved, default, minimum, [normal]))
        self.assertEqual(small, restore_geometry(saved, default, minimum, [small]))
        self.assertEqual(600, saved["window_width"])

    def test_monitor_coordinates_and_disconnection(self):
        saved = {"window_width": 1000, "window_height": 700, "window_x": -1300, "window_y": 0}
        screens = [QRect(0, 0, 1920, 1080), QRect(-1600, 0, 1600, 900)]
        self.assertEqual(QRect(-1300, 0, 1000, 700), restore_geometry(saved, (1200, 800), (600, 450), screens))
        self.assertEqual(QRect(360, 140, 1200, 800), restore_geometry(saved, (1200, 800), (600, 450), screens[:1]))

    def test_archive_omits_screenshots_and_configs_by_default(self):
        Path("dev_tools").mkdir(exist_ok=True)
        with TemporaryDirectory(dir="dev_tools") as folder:
            root = Path(folder).resolve()
            for name in ("logs", "screenshots", "configs"):
                (root / name).mkdir()
                (root / name / "sample.txt").write_text(name)
            for include in (False, True):
                destination = root / f"test-{include}.zip"
                export_archive(root, destination, include)
                with zipfile.ZipFile(destination) as archive:
                    self.assertIn("logs/sample.txt", archive.namelist())
                    self.assertEqual(include, "screenshots/sample.txt" in archive.namelist())
                    self.assertNotIn("configs/sample.txt", archive.namelist())
