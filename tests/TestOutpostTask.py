import itertools
import os
import shutil
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from ok import og
from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src.screens import _keyword
from src.tasks.OutpostTask import (
    _ADVISE_MAX_SWITCH,
    _ADVISE_QUICK_MAX_RETRY,
    _BF_LIST_OPEN_MAX_ATTEMPTS,
    _SINGLE_OPTION_CLICK_X,
    OutpostTask,
    _normalize_answer_text,
    _normalize_character_name,
)
from tests.support.asserts import assert_called_once_semantic
from tests.support.offline import config

_TEST_CONFIG_DIR = os.path.join('dev_tools', 'test_configs')


def _isolate_task_config(task, name):
    os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
    task.config.config_file = os.path.join(_TEST_CONFIG_DIR, f'{name}.json')
    task.config.reset_to_default()
    task.config['_execution_states'] = {}


def _named_box(name):
    return Box(0, 0, 10, 10, confidence=1, name=name)


def _text_box(text):
    return Box(0, 0, 10, 10, confidence=1, name=text)


class _DebugOffTestCase(TaskTestCase):
    def setUp(self):
        patcher = patch.object(self.task, '_in_debug', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)


class TestOutpostTaskMeta(_DebugOffTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def test_config_defaults(self):
        self.assertEqual("前哨基地", self.task.name)
        self.assertEqual("执行派遣/咨询/突发剧情任务", self.task.description)
        self.assertTrue(self.task.default_config["派遣"])
        self.assertTrue(self.task.default_config["咨询"])
        self.assertFalse(self.task.default_config["突发剧情"])
        self.assertTrue(self.task.default_config["只咨询星标"])
        self.assertFalse(self.task.default_config["补齐咨询日志"])
        self.assertFalse(self.task.default_config["快速咨询"])
        self.assertEqual({"bulletin_board": "day", "advise": "day", "brief_encounter": "week"},
                         OutpostTask.done_keys)
        sub = self.task.config_type["咨询"]["sub_configs"]
        self.assertEqual(["只咨询星标", "补齐咨询日志", "快速咨询"], sub[True])
        self.assertEqual([], sub[False])
        self.assertIn("派遣", self.task.config_description)
        self.assertIn("突发剧情", self.task.config_description)
        self.assertIn("只咨询星标", self.task.config_description)
        self.assertIn("补齐咨询日志", self.task.config_description)
        self.assertIn("快速咨询", self.task.config_description)

    def test_is_completed_only_counts_enabled(self):
        _isolate_task_config(self.task, 'OutpostTask')
        self.task.config["派遣"] = True
        self.task.config["咨询"] = True
        self.task.config["突发剧情"] = True
        self.task.clear_done_all()
        self.assertFalse(self.task.is_completed())
        self.task.mark_done("bulletin_board", "day")
        self.assertFalse(self.task.is_completed())
        self.task.mark_done("advise", "day")
        self.assertFalse(self.task.is_completed())
        self.task.mark_done("brief_encounter", "week")
        self.assertTrue(self.task.is_completed())
        self.task.config["突发剧情"] = False
        self.assertTrue(self.task.is_completed())
        self.task.config["咨询"] = False
        self.assertTrue(self.task.is_completed())
        self.task.config["派遣"] = False
        self.assertFalse(self.task.is_completed())

    def test_screens_registered(self):
        self.assertEqual(["command_center"], self.task.screens["outpost"]["features"])
        self.assertEqual([_keyword("前哨基地")], self.task.screens["outpost"]["keywords"])
        self.assertEqual("box_sub_pages_title", self.task.screens["outpost"]["ocr_box"])
        self.assertEqual([_keyword("指挥中心")], self.task.screens["command_center"]["keywords"])
        self.assertEqual("box_sub_pages_title", self.task.screens["command_center"]["ocr_box"])
        self.assertEqual(["advise_page_icon"], self.task.screens["advise"]["features"])
        self.assertEqual([_keyword("咨询")], self.task.screens["advise"]["keywords"])
        self.assertEqual(["advise_detail_page", "advise_gift"], self.task.screens["advise_nikke"]["features"])
        self.assertEqual(["conversation_cancel", "conversation_log", "conversation_skip"],
                         self.task.screens["conversation"]["any_features"])
        self.assertEqual("box_conversation_icon", self.task.screens["conversation"]["feature_box"])

    def test_normalize_helpers(self):
        self.assertEqual("d", _normalize_character_name("D。"))
        self.assertEqual("rapiredhood", _normalize_character_name("Rapi: Red Hood"))
        self.assertEqual("eh", _normalize_character_name("E.H."))
        self.assertEqual("", _normalize_character_name("!!!"))
        self.assertEqual("", _normalize_character_name(None))
        self.assertEqual("好的交给我吧", _normalize_answer_text("好的，交给我吧！"))
        self.assertEqual("", _normalize_answer_text(None))

    def test_advise_locale_mapping(self):
        for raw, expected in [("zh_CN", "zh_CN"), ("zh_TW", "zh_TW"), ("zh_HK", "zh_TW"),
                              ("en_US", "en"), ("ja_JP", "ja"), ("ko_KR", "")]:
            with patch.object(self.task.executor, "locale", raw):
                self.assertEqual(expected, self.task._advise_locale(), raw)

    def test_query_advise_rows_from_real_db(self):
        with patch.object(self.task, "_advise_locale", return_value="zh_CN"):
            rows = self.task._query_advise_rows("D")
        self.assertTrue(rows)
        self.assertEqual(3, len(rows[0]))
        with patch.object(self.task, "_advise_locale", return_value="zh_CN"):
            self.assertEqual(rows, self.task._query_advise_rows("D。"))
        with patch.object(self.task, "_advise_locale", return_value="zh_CN"):
            self.assertTrue(self.task._query_advise_rows("拉毗:小红帽"))
        with patch.object(self.task, "_advise_locale", return_value=""):
            self.assertEqual([], self.task._query_advise_rows("D"))
        with patch.object(self.task, "_advise_locale", return_value="zh_CN"):
            self.assertEqual([], self.task._query_advise_rows(""))
        with patch.object(self.task, "_advise_locale", return_value="en"):
            self.assertTrue(self.task._query_advise_rows("E.H."))
        with patch.object(self.task, "_advise_locale", return_value="en"):
            guilty_rows = self.task._query_advise_rows("Guilty")
        with patch.object(self.task, "_advise_locale", return_value="en"):
            self.assertNotEqual(guilty_rows, self.task._query_advise_rows("Guilty: Mighty Bunny"))

    def _make_temp_advise_db(self, names):
        temp_dir = tempfile.mkdtemp(prefix='advise#%20-')
        self.addCleanup(shutil.rmtree, temp_dir, ignore_errors=True)
        db_path = os.path.join(temp_dir, 'advise.db')
        con = sqlite3.connect(db_path)
        try:
            con.execute("CREATE TABLE advise (locale TEXT, character_name TEXT, prompt TEXT, good TEXT, bad TEXT)")
            for name in names:
                con.execute("INSERT INTO advise VALUES (?, ?, ?, ?, ?)", ("en", name, "提问", "好", "坏"))
            con.commit()
        finally:
            con.close()
        return db_path

    def test_query_advise_rows_ambiguous_name_returns_empty(self):
        db_path = self._make_temp_advise_db(["E.H.", "EH"])
        with patch("src.tasks.OutpostTask._ADVISE_DB_PATH", db_path), \
                patch.object(self.task, "_advise_locale", return_value="en"), \
                patch.object(self.task, "log_warning") as warn_mock:
            self.assertEqual([], self.task._query_advise_rows("E.H."))
        warn_mock.assert_called_once()
        self.assertIn("命中多个角色", warn_mock.call_args.args[0])

    def test_query_advise_rows_matches_by_normalized_key(self):
        db_path = self._make_temp_advise_db(["E.H."])
        with patch("src.tasks.OutpostTask._ADVISE_DB_PATH", db_path), \
                patch.object(self.task, "_advise_locale", return_value="en"), \
                patch.object(self.task, "log_warning") as warn_mock:
            self.assertEqual([("提问", "好", "坏")], self.task._query_advise_rows("e.h。"))
        warn_mock.assert_not_called()

    def test_advise_count_recheck_and_history(self):
        for raw, second, previous, spent, expected in [
                ("咨询", "9/10", None, False, 9), ("0/10", "910", 10, True, 9),
                ("910", "910", None, True, None), ("9/10", "9/10", 6, True, None),
                ("0/10", "0/10", 1, False, None), ("11/10", "12/10", None, False, None)]:
            with self.subTest(raw=raw, second=second), \
                    patch.object(self.task, "_optional_box", return_value=_named_box("count")), \
                    patch.object(self.task, "next_frame") as refresh, \
                    patch.object(self.task, "ocr", side_effect=[[_text_box(raw)], [_text_box(second)]]):
                self.assertEqual(expected, self.task._read_advise_count(previous, spent))
                refresh.assert_called_once_with()

    def test_read_advise_count(self):
        self.enterContext(patch.object(self.task, "next_frame"))
        for raw, expected in [("0/10", 0), ("O/10", 0), ("0/O", 0),
                              ("0/0", 0),
                              ("10/10", 10),
                              ("咨询 5/10", 5),
                              ("咨询次数 8/0", 8),
                              ("咨询次数 4/O", 4)]:
            with patch.object(self.task, "get_box_by_name", return_value=_named_box("box_advise_count")), \
                    patch.object(self.task, "ocr", return_value=[_text_box(raw)]):
                self.assertEqual(expected, self.task._read_advise_count(), raw)
        with patch.object(self.task, "get_box_by_name", return_value=_named_box("box_advise_count")), \
                patch.object(self.task, "ocr", return_value=[_text_box("咨询次数")]):
            self.assertIsNone(self.task._read_advise_count())
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            self.assertIsNone(self.task._read_advise_count())


class TestOutpostTaskRun(_DebugOffTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'OutpostTask')
        self.task.config["派遣"] = True
        self.task.config["咨询"] = True
        self.task.config["突发剧情"] = True
        self.task.clear_done_all()

    def test_skip_when_all_disabled(self):
        self.task.config["派遣"] = False
        self.task.config["咨询"] = False
        self.task.config["突发剧情"] = False
        with patch.object(self.task, "try_step",
                          side_effect=AssertionError("全部关闭时不应进入前哨基地")):
            self.task.run()

    def test_skip_when_all_done(self):
        self.task.mark_done("bulletin_board", "day")
        self.task.mark_done("advise", "day")
        self.task.mark_done("brief_encounter", "week")
        with patch.object(self.task, "try_step",
                          side_effect=AssertionError("全部完成时不应进入前哨基地")):
            self.task.run()

    def test_abort_when_outpost_entry_fails(self):
        with patch.object(self.task, "try_step", return_value=False), \
                patch.object(self.task, "_do_dispatch",
                             side_effect=AssertionError("未进入前哨基地不应执行子流程")):
            self.task.run()

    def test_runs_subflows_in_order(self):
        order = []
        with patch.object(self.task, "try_step", return_value=True), \
                patch.object(self.task, "_do_dispatch",
                             side_effect=lambda: order.append("dispatch")), \
                patch.object(self.task, "_do_advise",
                             side_effect=lambda: order.append("advise")), \
                patch.object(self.task, "_do_brief_encounter",
                             side_effect=lambda: order.append("brief_encounter")), \
                patch.object(self.task, "_exit_to_lobby"):
            self.task.run()
        self.assertEqual(["dispatch", "brief_encounter", "advise"], order)


class TestOutpostTaskDispatch(_DebugOffTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'OutpostTask')
        self.task.config["派遣"] = True
        self.task.config["咨询"] = False
        self.task.clear_done_all()

    def test_dispatch_claim_all_is_not_login_reward(self):
        with patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_find_daily_login_claim_all", return_value=_text_box("全部领取")), \
                patch.object(self.task, "ocr", return_value=[_text_box("派遣公告栏")]) as ocr, \
                patch.object(self.task, "is_feature_enabled") as enabled, \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "sleep"):
            self.assertFalse(self.task._close_daily_login_popup())
        self.assertEqual("box_bulletin_board_title", ocr.call_args.kwargs["box"])
        enabled.assert_not_called()
        click.assert_not_called()

    def _run_flow(self, enabled_side_effect, *, titles=None):
        with patch.object(self.task, "_nav_to_outpost") as nav_mock, \
                patch.object(self.task, "wait_click_feature") as click_mock, \
                patch.object(self.task, "wait_ocr", side_effect=titles,
                             return_value=[_text_box("派遣公告栏")]) as ocr_mock, \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", side_effect=enabled_side_effect), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "assert_screen") as assert_mock, \
                patch.object(self.task, "sleep"):
            self.task._dispatch_flow()
        return nav_mock, click_mock, ocr_mock, click_box_mock, dismiss_mock, assert_mock

    def test_flow_claim_then_send(self):
        nav_mock, click_mock, ocr_mock, click_box_mock, dismiss_mock, assert_mock = \
            self._run_flow([True, False, True, False])
        clicked_boxes = [c.args[0].name for c in click_box_mock.call_args_list]
        self.assertEqual(["box_bulletin_board_claim_feature", "box_bulletin_board_send_all_feature"],
                         clicked_boxes)
        clicked_features = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["bulletin_board", "bulletin_board_send_all_confirm", "bulletin_board_windows_close"],
                         clicked_features)
        dismiss_mock.assert_called_once()
        nav_mock.assert_called_once()
        assert_called_once_semantic(assert_mock, "outpost")
        self.assertEqual("box_bulletin_board_title", ocr_mock.call_args.kwargs["box"].name)

    def test_dispatch_rejects_board_lost_after_claim(self):
        with self.assertRaises(WaitFailedException):
            self._run_flow([True, False], titles=[[_text_box("派遣公告栏")], WaitFailedException()])

    def test_dispatch_rejects_unfinished_actions(self):
        for states in ([True, True], [False, True, True]):
            with self.subTest(states=states), self.assertRaises(WaitFailedException):
                self._run_flow(states)

    def test_flow_no_claim_no_send(self):
        nav_mock, click_mock, _, click_box_mock, dismiss_mock, assert_mock = \
            self._run_flow([False, False])
        click_box_mock.assert_not_called()
        clicked_features = [c.args[0] for c in click_mock.call_args_list]
        self.assertEqual(["bulletin_board", "bulletin_board_windows_close"],
                         clicked_features)
        dismiss_mock.assert_not_called()
        nav_mock.assert_called_once()
        assert_called_once_semantic(assert_mock, "outpost")

    def test_flow_claim_only(self):
        nav_mock, click_mock, _, click_box_mock, dismiss_mock, _ = \
            self._run_flow([True, False, False])
        self.assertEqual(["box_bulletin_board_claim_feature"],
                         [c.args[0].name for c in click_box_mock.call_args_list])
        self.assertEqual(["bulletin_board", "bulletin_board_windows_close"],
                         [c.args[0] for c in click_mock.call_args_list])
        dismiss_mock.assert_called_once()
        nav_mock.assert_called_once()

    def test_do_dispatch_marks_done(self):
        with patch.object(self.task, "_nav_to_outpost"), \
                patch.object(self.task, "wait_click_feature"), \
                patch.object(self.task, "wait_ocr", return_value=[_text_box("派遣公告栏")]), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", side_effect=[False, False]), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "sleep"):
            self.task._do_dispatch()
        self.assertTrue(self.task.is_done("bulletin_board", "day"))

    def test_do_dispatch_failure_not_marked_done(self):
        with patch.object(self.task, "try_step", return_value=False) as try_mock:
            self.task._do_dispatch()
        try_mock.assert_called_once()
        self.assertFalse(self.task.is_done("bulletin_board", "day"))

    def test_do_dispatch_skips_when_done(self):
        self.task.mark_done("bulletin_board", "day")
        with patch.object(self.task, "_dispatch_flow",
                          side_effect=AssertionError("已完成不应再执行流程")):
            self.task._do_dispatch()

    def test_do_dispatch_skips_when_disabled(self):
        self.task.config["派遣"] = False
        with patch.object(self.task, "_dispatch_flow",
                          side_effect=AssertionError("未开启不应执行流程")):
            self.task._do_dispatch()


class TestOutpostTaskAdvise(_DebugOffTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'OutpostTask')
        self.task.config["派遣"] = False
        self.task.config["咨询"] = True
        self.task.config["只咨询星标"] = False
        self.task.config["补齐咨询日志"] = False
        self.task.clear_done_all()

    def test_do_advise_marks_done(self):
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", side_effect=[False]), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "_exit_advise_to_lobby"), \
                patch.object(self.task, "sleep"):
            self.task._do_advise()
        self.assertTrue(self.task.is_done("advise", "day"))

    def test_do_advise_failure_not_marked_done(self):
        with patch.object(self.task, "try_step", return_value=False):
            self.task._do_advise()
        self.assertFalse(self.task.is_done("advise", "day"))

    def test_do_advise_skips_when_done_or_disabled(self):
        self.task.mark_done("advise", "day")
        with patch.object(self.task, "_advise_flow",
                          side_effect=AssertionError("已完成不应再执行流程")):
            self.task._do_advise()
        self.task.clear_done("advise")
        self.task.config["咨询"] = False
        with patch.object(self.task, "_advise_flow",
                          side_effect=AssertionError("未开启不应执行流程")):
            self.task._do_advise()

    def test_flow_count_unavailable_ends(self):
        with patch.object(self.task, "_enter_advise") as enter_mock, \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", side_effect=[False]), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "find_one",
                             side_effect=AssertionError("无次数不应继续识别")), \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        enter_mock.assert_called_once()
        click_box_mock.assert_not_called()
        exit_mock.assert_called_once()

    def test_flow_star_not_starred_ends(self):
        self.task.config["只咨询星标"] = True
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, False]), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "find_one",
                             side_effect=AssertionError("未星标不应继续识别好感度")), \
                patch.object(self.task, "_read_advise_name", return_value="拉毗"), \
                patch.object(self.task, "_advise_once",
                             side_effect=AssertionError("未星标不应咨询")), \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        exit_mock.assert_called_once()

    def test_flow_full_round_advises_then_count_zero_ends(self):
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, True]), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_read_advise_name", return_value="拉毗"), \
                patch.object(self.task, "_advise_once") as advise_once_mock, \
                patch.object(self.task, "_read_advise_count", return_value=0), \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        advise_once_mock.assert_called_once()
        self.assertEqual("拉毗", advise_once_mock.call_args.args[0])
        self.assertEqual("box_advise_feature", advise_once_mock.call_args.args[1].name)
        exit_mock.assert_called_once()

    def test_flow_quick_advise_used_when_enabled(self):
        self.task.config["快速咨询"] = True
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled",
                             side_effect=lambda box: box.name in ("box_advise_count_feature",
                                                                  "box_advise_quick_feature")), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_read_advise_name", return_value="拉毗"), \
                patch.object(self.task, "_advise_quick") as quick_mock, \
                patch.object(self.task, "_advise_once",
                             side_effect=AssertionError("快速咨询可用时不应走谈话流程")), \
                patch.object(self.task, "_read_advise_count", return_value=0), \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        self.assertEqual("box_advise_quick_feature", quick_mock.call_args.args[0].name)
        exit_mock.assert_called_once()

    def test_flow_quick_falls_back_to_normal_when_unavailable(self):
        self.task.config["快速咨询"] = True
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled",
                             side_effect=lambda box: box.name in ("box_advise_count_feature",
                                                                  "box_advise_feature")), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_read_advise_name", return_value="拉毗"), \
                patch.object(self.task, "_advise_quick",
                             side_effect=AssertionError("快速咨询不可用不应点击")), \
                patch.object(self.task, "_advise_once") as advise_once_mock, \
                patch.object(self.task, "_read_advise_count", return_value=0), \
                patch.object(self.task, "_exit_advise_to_lobby"), \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        self.assertEqual("拉毗", advise_once_mock.call_args.args[0])
        self.assertEqual("box_advise_feature", advise_once_mock.call_args.args[1].name)

    def test_flow_quick_ignored_when_config_disabled(self):
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box"), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_read_advise_name", return_value="拉毗"), \
                patch.object(self.task, "_advise_quick",
                             side_effect=AssertionError("开关关闭不应点击快速咨询")), \
                patch.object(self.task, "_advise_once") as advise_once_mock, \
                patch.object(self.task, "_read_advise_count", return_value=0), \
                patch.object(self.task, "_exit_advise_to_lobby"), \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        advise_once_mock.assert_called_once()

    def test_flow_quick_unavailable_switches_next_char(self):
        self.task.config["快速咨询"] = True
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled",
                             side_effect=lambda box: box.name == "box_advise_count_feature"), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_read_advise_name", side_effect=["A", "B"]), \
                patch.object(self.task, "_advise_quick") as quick_mock, \
                patch.object(self.task, "_advise_once") as advise_once_mock, \
                patch.object(self.task, "_read_advise_count", side_effect=[4, 0]), \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        quick_mock.assert_not_called()
        advise_once_mock.assert_not_called()
        self.assertEqual(["box_advise_nikke", "advise_next"],
                         [c.args[0].name for c in click_box_mock.call_args_list])
        exit_mock.assert_called_once()

    def test_flow_skipped_char_with_count_zero_ends(self):
        bond_box = _named_box("advise_bond_max")
        self.task.config["补齐咨询日志"] = True
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "find_one", return_value=bond_box), \
                patch.object(self.task, "_read_advise_name", return_value="A"), \
                patch.object(self.task, "_read_advise_count", return_value=0), \
                patch.object(self.task, "_advise_once") as advise_once_mock, \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        advise_once_mock.assert_not_called()
        self.assertEqual([c.args[0].name for c in click_box_mock.call_args_list],
                         ["box_advise_nikke"])
        exit_mock.assert_called_once()

    def test_flow_unreadable_count_with_disabled_button_ends(self):
        counter = itertools.count()
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled",
                             side_effect=lambda box: box.name == "box_advise_count_feature"), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_read_advise_name", side_effect=lambda: f"角色{next(counter)}"), \
                patch.object(self.task, "_read_advise_count", return_value=None), \
                patch.object(self.task, "_advise_once") as advise_once_mock, \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        advise_once_mock.assert_not_called()
        next_clicks = [c for c in click_box_mock.call_args_list if c.args[0].name == "advise_next"]
        self.assertEqual(2, len(next_clicks))
        exit_mock.assert_called_once()

    def test_flow_bond_max_progress_skips_without_advise(self):
        self.task.config["补齐咨询日志"] = True
        bond_box = _named_box("advise_bond_max")
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "find_one", side_effect=[bond_box, None]), \
                patch.object(self.task, "_read_advise_name", side_effect=["A", "B"]), \
                patch.object(self.task, "_advise_once") as advise_once_mock, \
                patch.object(self.task, "_read_advise_count", side_effect=[4, 0]), \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        advise_once_mock.assert_called_once()
        self.assertEqual("B", advise_once_mock.call_args.args[0])
        self.assertEqual(["advise_next"],
                         [c.args[0].name for c in click_box_mock.call_args_list
                          if c.args[0].name == "advise_next"])
        exit_mock.assert_called_once()

    def test_flow_switch_retry_cleans_popups_then_ends(self):
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "wait_screen", return_value=True) as wait_screen_mock, \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, True]), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_read_advise_name", return_value="拉毗"), \
                patch.object(self.task, "_advise_once"), \
                patch.object(self.task, "_read_advise_count", return_value=4), \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._advise_flow()
        next_clicks = [c for c in click_box_mock.call_args_list if c.args[0].name == "advise_next"]
        self.assertEqual(5, len(next_clicks))
        self.assertEqual(5, dismiss_mock.call_count)
        for call in dismiss_mock.call_args_list:
            self.assertFalse(call.kwargs["wait_for_popup"])
        self.assertEqual(10, wait_screen_mock.call_count)
        for call in wait_screen_mock.call_args_list:
            self.assertEqual(("advise_nikke",), call.args)
        exit_mock.assert_called_once()

    def test_switch_advise_nikke_rechecks_after_popup_dismiss(self):
        with patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_screen", side_effect=[False, True]), \
                patch.object(self.task, "_read_advise_name", return_value="白雪公主"), \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.assertTrue(self.task._switch_advise_nikke("拉毗"))
        click_mock.assert_called_once()
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)

    def test_enter_advise_navigates_and_confirms(self):
        with patch.object(self.task, "_nav_to_outpost") as nav_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "transition") as transition_mock, \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "assert_screen") as assert_mock:
            self.task._enter_advise()
        nav_mock.assert_called_once()
        self.assertEqual("command_center", click_feature_mock.call_args.args[0])
        assert_called_once_semantic(
            transition_mock, "command_center", click_feature="command_center_enter")
        self.assertEqual("box_command_center_advise_enter", click_box_mock.call_args.args[0].name)
        assert_called_once_semantic(assert_mock, "advise")

    def test_exit_advise_to_lobby_delegates(self):
        with patch.object(self.task, "_exit_to_lobby") as exit_mock:
            self.task._exit_advise_to_lobby()
        exit_mock.assert_called_once_with()

    def test_flow_switch_cap_force_ends(self):
        counter = itertools.count()
        with patch.object(self.task, "_enter_advise"), \
                patch.object(self.task, "assert_screen"), \
                patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "is_feature_enabled", side_effect=lambda box: True), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "_read_advise_name",
                             side_effect=lambda: f"角色{next(counter)}"), \
                patch.object(self.task, "_advise_once"), \
                patch.object(self.task, "_read_advise_count", return_value=4), \
                patch.object(self.task, "_exit_advise_to_lobby") as exit_mock, \
                patch.object(self.task, "sleep"):
            self.task._do_advise()
        next_clicks = [c for c in click_box_mock.call_args_list if c.args[0].name == "advise_next"]
        self.assertEqual(31, len(next_clicks))
        exit_mock.assert_called_once()
        self.assertFalse(self.task.is_done("advise", "day"))

    def test_switch_cap_constant(self):
        self.assertEqual(30, _ADVISE_MAX_SWITCH)


class TestOutpostTaskAdviseQuick(_DebugOffTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'OutpostTask')

    def test_returns_when_region_becomes_unavailable(self):
        quick_box = _named_box("box_advise_quick_feature")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.task._advise_quick(quick_box)
        assert_called_once_semantic(click_mock, quick_box)
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)

    def test_keeps_clicking_until_region_unavailable(self):
        quick_box = _named_box("box_advise_quick_feature")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, True, False]), \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock:
            self.task._advise_quick(quick_box)
        self.assertEqual(3, click_mock.call_count)
        self.assertEqual(3, dismiss_mock.call_count)
        for call in dismiss_mock.call_args_list:
            self.assertFalse(call.kwargs["wait_for_popup"])

    def test_gives_up_after_retry_cap(self):
        quick_box = _named_box("box_advise_quick_feature")
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "dismiss_all_popups"), \
                patch.object(self.task, "log_warning") as warn_mock:
            self.task._advise_quick(quick_box)
        self.assertEqual(_ADVISE_QUICK_MAX_RETRY, click_mock.call_count)
        warn_mock.assert_called_once()


class TestOutpostTaskAdviseOnce(_DebugOffTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'OutpostTask')

    def test_advise_once_sequence(self):
        advise_box = _named_box("box_advise_feature")
        rows = [("提问", "好答案", "坏答案")]
        with patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "_query_advise_rows", return_value=rows) as query_mock, \
                patch.object(self.task, "assert_screen") as assert_mock, \
                patch.object(self.task, "_answer_conversation") as answer_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "sleep"):
            self.task._advise_once("拉毗", advise_box)
        assert_called_once_semantic(click_mock, advise_box)
        clicked_features = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["advise_confirm", "conversation_skip"], clicked_features)
        skip_call = click_feature_mock.call_args_list[-1]
        self.assertEqual("box_conversation_icon", skip_call.kwargs["box"].name)
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)
        query_mock.assert_called_once_with("拉毗")
        self.assertEqual([("conversation",), ("advise_nikke",)],
                         [c.args for c in assert_mock.call_args_list])
        answer_mock.assert_called_once_with(rows)

    def _answer_with(self, find_one_side_effect, ocr_boxes, rows, time_side_effect=None):
        with patch.object(self.task, "get_box_by_name",
                          side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "find_one", side_effect=find_one_side_effect), \
                patch.object(self.task, "click_relative") as relative_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "ocr", return_value=ocr_boxes), \
                patch.object(self.task, "sleep"), \
                patch("src.tasks.OutpostTask.time") as time_mock:
            time_mock.time.side_effect = time_side_effect if time_side_effect is not None \
                else itertools.count(step=0.1)
            self.task._answer_conversation(rows)
        return relative_mock, click_mock

    def test_answer_clicks_heart_when_visible(self):
        option1 = _named_box("advise_option1")
        option2 = _named_box("advise_option2")
        heart = _named_box("advise_option_heart")
        relative_mock, click_mock = self._answer_with(
            [None, None, option1, option2, heart], [], [])
        assert_called_once_semantic(relative_mock, 0.7, 0.85)
        assert_called_once_semantic(click_mock, heart)

    def test_answer_matches_good_answer_precisely(self):
        option1 = _named_box("advise_option1")
        option2 = _named_box("advise_option2")
        text_good = _text_box("好的，交给我吧！")
        text_bad = _text_box("还是算了吧")
        rows = [("提问", "好的交给我吧", "还是算了吧")]
        _, click_mock = self._answer_with(
            [None, None, option1, option2, None], [text_good, text_bad], rows)
        assert_called_once_semantic(click_mock, text_good)

    def test_answer_excludes_bad_answer(self):
        option1 = _named_box("advise_option1")
        option2 = _named_box("advise_option2")
        text_other = _text_box("好的，交给我吧！")
        text_bad = _text_box("还是算了吧")
        rows = [("提问", "完全不同的回答", "还是算了吧")]
        _, click_mock = self._answer_with(
            [None, None, option1, option2, None], [text_other, text_bad], rows)
        assert_called_once_semantic(click_mock, text_other)

    def test_answer_random_when_no_rows(self):
        option1 = _named_box("advise_option1")
        option2 = _named_box("advise_option2")
        text_a = _text_box("答案甲")
        text_b = _text_box("答案乙")
        _, click_mock = self._answer_with(
            [None, None, option1, option2, None], [text_a, text_b], [])
        self.assertEqual(1, click_mock.call_count)
        self.assertIn(click_mock.call_args.args[0], [text_a, text_b])

    def test_answer_random_option_box_when_ocr_empty(self):
        option1 = _named_box("advise_option1")
        option2 = _named_box("advise_option2")
        _, click_mock = self._answer_with(
            [option1, option2, None], [], [("提问", "好", "坏")])
        self.assertEqual(1, click_mock.call_count)
        self.assertIn(click_mock.call_args.args[0], [option1, option2])

    def test_answer_clicks_single_option_to_advance(self):
        option1 = Box(938, 1067, 23, 22, confidence=1, name="advise_option1")
        option2 = Box(938, 1043, 23, 22, confidence=1, name="advise_option2")
        with patch.object(self.task, "get_box_by_name",
                          side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "find_one",
                             side_effect=[option1, None, option1, None, option1, option2, None]), \
                patch.object(self.task, "click_relative") as relative_mock, \
                patch.object(self.task, "click_box") as click_mock, \
                patch.object(self.task, "ocr", return_value=[]), \
                patch.object(self.task, "sleep") as sleep_mock, \
                patch("src.tasks.OutpostTask.time") as time_mock:
            time_mock.time.side_effect = [100, 100, 101.5, 102]
            self.task._answer_conversation([])
        relative_mock.assert_not_called()
        sleep_mock.assert_called_once_with(0.5)
        self.assertEqual(2, click_mock.call_count)
        first = click_mock.call_args_list[0]
        self.assertIs(first.args[0], option1)
        self.assertEqual(_SINGLE_OPTION_CLICK_X, first.kwargs["relative_x"])

    def test_answer_clicks_persistent_single_option_gradually(self):
        option1 = _named_box("advise_option1")
        option2 = _named_box("advise_option2")
        relative_mock, click_mock = self._answer_with(
            [option1, None, option1, None, option1, None, option1, option2, None], [], [("提问", "好", "坏")],
            time_side_effect=[100, 100.5, 101.0, 101.5, 102.0])
        relative_mock.assert_not_called()
        self.assertEqual(2, click_mock.call_count)
        first = click_mock.call_args_list[0]
        self.assertIs(first.args[0], option1)
        self.assertEqual(_SINGLE_OPTION_CLICK_X, first.kwargs["relative_x"])

    def test_answer_waits_confirm_window_before_single_click(self):
        option1 = _named_box("advise_option1")
        option2 = _named_box("advise_option2")
        relative_mock, click_mock = self._answer_with(
            [option1, None, option1, option2, None], [], [("提问", "好", "坏")],
            time_side_effect=[100, 100, 100.2, 100.2])
        relative_mock.assert_not_called()
        click_mock.assert_called_once()


class TestOutpostTaskBriefEncounter(_DebugOffTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'OutpostTask')
        self.task.config["突发剧情"] = True
        self.task.clear_done_all()

    def _run_flow(self, ocr_boxes_per_call, enabled_side_effect):
        with patch.object(self.task, "_nav_to_outpost"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "ocr", side_effect=ocr_boxes_per_call), \
                patch.object(self.task, "is_feature_enabled",
                             side_effect=enabled_side_effect) as enabled_mock, \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "wait_click_feature") as click_feature_mock, \
                patch.object(self.task, "wait_until",
                             return_value=_named_box("command_center_close")), \
                patch.object(self.task, "assert_screen") as assert_mock, \
                patch.object(self.task, "dismiss_all_popups") as dismiss_mock, \
                patch.object(self.task, "sleep"):
            self.task._do_brief_encounter()
        return enabled_mock, click_box_mock, click_feature_mock, assert_mock, dismiss_mock

    def test_count_zero_ends_and_marks_done(self):
        enabled_mock, click_box_mock, click_feature_mock, _, dismiss_mock = self._run_flow(
            [[_text_box("0/5")]], AssertionError("0/5 已用尽不应再判列表状态"))
        enabled_mock.assert_not_called()
        click_box_mock.assert_not_called()
        click_feature_mock.assert_not_called()
        dismiss_mock.assert_not_called()
        self.assertTrue(self.task.is_done("brief_encounter", "week"))

    def test_card1_empty_ends_and_marks_done(self):
        enabled_mock, click_box_mock, click_feature_mock, _, dismiss_mock = self._run_flow(
            [[_text_box("5/5")], []], [True])
        enabled_mock.assert_called_once()
        click_box_mock.assert_not_called()
        click_feature_mock.assert_not_called()
        dismiss_mock.assert_not_called()
        self.assertTrue(self.task.is_done("brief_encounter", "week"))

    def test_opens_list_by_click_when_grey(self):
        enabled_mock, click_box_mock, _, _, _ = self._run_flow(
            [[_text_box("5/5")], []], [False, True])
        self.assertEqual(2, enabled_mock.call_count)
        self.assertEqual(["box_outpost_bf_list"],
                         [c.args[0].name for c in click_box_mock.call_args_list])
        self.assertTrue(self.task.is_done("brief_encounter", "week"))

    def test_clears_all_then_count_zero(self):
        ocr_seq = [[_text_box("5/5")], [_text_box("休息不像休息")],
                   [_text_box("1/5")], [_text_box("凶猛的兔子士兵")],
                   [_text_box("0/5")]]
        _, click_box_mock, click_feature_mock, assert_mock, dismiss_mock = \
            self._run_flow(ocr_seq, [True, True])
        clicked = [c.args[0].name for c in click_box_mock.call_args_list]
        self.assertEqual(["box_outpost_bf_card1", "box_outpost_bf_entry", "command_center_close"] * 2,
                         clicked)
        clicked_features = [c.args[0] for c in click_feature_mock.call_args_list]
        self.assertEqual(["outpost_bf_confirm", "conversation_skip"] * 2,
                         clicked_features)
        skip_call = click_feature_mock.call_args_list[1]
        self.assertEqual("box_conversation_icon", skip_call.kwargs["box"].name)
        self.assertEqual([("conversation",)] * 2,
                         [c.args for c in assert_mock.call_args_list])
        self.assertEqual(2, dismiss_mock.call_count)
        for call in dismiss_mock.call_args_list:
            self.assertTrue(call.kwargs.get("wait_for_popup", True))
        self.assertTrue(self.task.is_done("brief_encounter", "week"))

    def test_list_open_failure_raises(self):
        with patch.object(self.task, "_nav_to_outpost"), \
                patch.object(self.task, "get_box_by_name", side_effect=lambda name: _named_box(name)), \
                patch.object(self.task, "ocr", return_value=[_text_box("5/5")]), \
                patch.object(self.task, "is_feature_enabled", return_value=False), \
                patch.object(self.task, "click_box") as click_box_mock, \
                patch.object(self.task, "sleep"):
            with self.assertRaises(WaitFailedException):
                self.task._brief_encounter_flow()
        clicks = [c.args[0].name for c in click_box_mock.call_args_list]
        self.assertEqual(["box_outpost_bf_list"] * _BF_LIST_OPEN_MAX_ATTEMPTS,
                         clicks)

    def test_do_brief_encounter_failure_not_marked_done(self):
        with patch.object(self.task, "try_step", return_value=False):
            self.task._do_brief_encounter()
        self.assertFalse(self.task.is_done("brief_encounter", "week"))

    def test_do_brief_encounter_skips_when_done_or_disabled(self):
        self.task.mark_done("brief_encounter", "week")
        with patch.object(self.task, "_brief_encounter_flow",
                          side_effect=AssertionError("已完成不应再执行流程")):
            self.task._do_brief_encounter()
        self.task.clear_done("brief_encounter")
        self.task.config["突发剧情"] = False
        with patch.object(self.task, "_brief_encounter_flow",
                          side_effect=AssertionError("未开启不应执行流程")):
            self.task._do_brief_encounter()


class TestOutpostDailyIntegration(_DebugOffTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def _build_daily(self):
        from ok.test import ok

        from src.tasks.DailyTask import DailyTask
        daily = DailyTask(og.executor, None)
        daily.after_init(executor=ok.task_executor, scene=ok.task_executor.scene)  # pyright: ignore[reportOptionalMemberAccess]
        _isolate_task_config(daily, 'DailyTask')
        return daily

    def test_daily_dispatches_outpost_by_switch(self):
        daily = self._build_daily()
        self.assertTrue(daily.default_config["前哨基地"])
        with patch.object(daily, "ensure_screen", return_value=True), \
                patch.object(daily, "run_task_by_class") as run_mock, \
                patch.object(daily, "_daily_end_flow"):
            daily.config["收获"] = False
            daily.config["前哨基地"] = True
            daily.run()
            self.assertIn(OutpostTask, [c.args[0] for c in run_mock.call_args_list])
            run_mock.reset_mock()
            daily.config["前哨基地"] = False
            daily.run()
            self.assertNotIn(OutpostTask, [c.args[0] for c in run_mock.call_args_list])


if __name__ == '__main__':
    unittest.main()
