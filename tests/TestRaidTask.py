import datetime
import os
import time
import unittest
from unittest.mock import PropertyMock, call, patch

import numpy as np
from ok import og
from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src import event_calendar, game_time
from src.tasks.ArkTask import ArkTask
from src.tasks.RaidTask import RaidTask, _format_local_time
from tests.support.asserts import assert_any_call_semantic, assert_called_once_semantic
from tests.support.offline import config

_TEST_CONFIG_DIR = os.path.join('dev_tools', 'test_configs')

def _isolate_task_config(task, name):
    os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
    task.config.config_file = os.path.join(_TEST_CONFIG_DIR, f'{name}.json')
    task.config.reset_to_default()
    task.config['_execution_states'] = {}

def _fake_box(name, x=10, y=10, w=20, h=20):
    return Box(x, y, w, h, confidence=1, name=name)

class _DebugOffTestCase(TaskTestCase):
    def setUp(self):
        patcher = patch.object(self.task, '_in_debug', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        calendar_patcher = patch.object(event_calendar, 'load_snapshot', return_value=None)
        calendar_patcher.start()
        self.addCleanup(calendar_patcher.stop)

class TestRaidTaskConfig(_DebugOffTestCase):
    task_class = RaidTask
    task: RaidTask
    config = config
    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'RaidTask')
        self.task.clear_done_all()
        self.task.config["协同作战"] = True
        self.task.config["个人突袭"] = True
    def test_done_keys(self):
        self.assertEqual({"coop": "day", "solo_raid": "day", "raid_rush": "day"}, RaidTask.done_keys)
    def test_name_and_description(self):
        self.assertEqual("Raid", self.task.name)
        self.assertEqual("执行限时挑战（协同作战/个人突袭/突击狂潮签到）任务", self.task.description)
    def test_default_config(self):
        self.assertTrue(self.task.default_config["协同作战"])
        self.assertTrue(self.task.default_config["个人突袭"])
        self.assertTrue(self.task.default_config["突击狂潮"])
        self.assertIn("签到", self.task.config_description["突击狂潮"])
        self.assertIn("协同作战", self.task.config_description)
        self.assertIn("个人突袭", self.task.config_description)
    def test_screens_registered(self):
        self.assertIn("coop_page", self.task.screens)
        self.assertIn("coop_nikke_select_page", self.task.screens)
        self.assertEqual(["coop_page"], self.task.screens["coop_page"]["features"])
        self.assertEqual(["coop_nikke_select_page"], self.task.screens["coop_nikke_select_page"]["features"])
        self.assertIn("solo_raid_page", self.task.screens)
        self.assertIn("solo_raid_battle_team_select_page", self.task.screens)
        self.assertEqual(["solo_raid_page"], self.task.screens["solo_raid_page"]["features"])
        self.assertEqual(["solo_raid_battle_team_select_page"], self.task.screens["solo_raid_battle_team_select_page"]["features"])

class TestRaidTaskSkip(_DebugOffTestCase):
    task_class = RaidTask
    task: RaidTask
    config = config
    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'RaidTask')
        self.task.clear_done_all()
    def test_skip_when_coop_disabled(self):
        self.task.config["协同作战"] = False
        self.task.config["个人突袭"] = False
        with patch.object(self.task, "_do_coop_flow", side_effect=AssertionError("不应执行协同作战")):
            self.task._do_coop()
        self.assertFalse(self.task.is_done("coop", "day"))
    def test_skip_when_already_done(self):
        self.task.config["协同作战"] = True
        self.task.mark_done("coop", "day")
        with patch.object(self.task, "_do_coop_flow", side_effect=AssertionError("不应执行已完成流程")):
            self.task._do_coop()
        self.assertTrue(self.task.is_done("coop", "day"))
    def test_skip_solo_when_disabled(self):
        self.task.config["个人突袭"] = False
        with patch.object(self.task, "_do_solo_raid_flow", side_effect=AssertionError("不应执行个人突袭")):
            self.task._do_solo_raid()
        self.assertFalse(self.task.is_done("solo_raid", "day"))
    def test_skip_solo_when_already_done(self):
        self.task.config["个人突袭"] = True
        self.task.mark_done("solo_raid", "day")
        with patch.object(self.task, "_do_solo_raid_flow", side_effect=AssertionError("不应执行已完成流程")):
            self.task._do_solo_raid()
        self.assertTrue(self.task.is_done("solo_raid", "day"))

class TestRaidTaskCalendarGate(_DebugOffTestCase):
    task_class = RaidTask
    task: RaidTask
    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'RaidTask')
        self.task.clear_done_all()
        self.task.config["协同作战"] = True
        self.task.config["个人突袭"] = True

    @staticmethod
    def _item(event_type, start, end):
        return {'type': event_type, 'name': event_type, 'start_time': str(start), 'end_time': str(end)}

    @staticmethod
    def _gate(status, fetched_at=None):
        snapshot = event_calendar.CalendarSnapshot(
            fetched_at=int(time.time()) if fetched_at is None else fetched_at, events=(), status=status)
        return (patch.object(event_calendar, 'load_snapshot', return_value=snapshot),
                patch.object(event_calendar, 'refresh', side_effect=AssertionError('前置判断不应刷新缓存')))

    def test_log_time_uses_local_timezone(self):
        self.assertTrue(_format_local_time(0).endswith(datetime.datetime.now().astimezone().strftime('%z')))

    def test_lobby_failure_only_reported_for_pending_raid_not_known_closed(self):
        now = int(time.time())
        closed = self._item('CooperationEvent', now - 7200, now - 3600)
        opened = self._item('SoloRaid', now - 3600, now + 3600)
        for case, events, fetched_at, solo_enabled, solo_done, expected in (
            ("已结束或无条目", [closed], now, True, False, {}),
            ("仅未启用项开放", [closed, opened], now, False, False, {}),
            ("仅已完成项开放", [closed, opened], now, True, True, {}),
            ("有待执行项开放", [closed, opened], now, True, False, {"Raid": "执行失败"}),
            ("缓存已失效", [closed], 1, True, False, {"Raid": "执行失败"}),
        ):
            self.task.config["个人突袭"] = solo_enabled
            self.task.clear_done_all()
            if solo_done:
                self.task.mark_done("solo_raid")
            load, refresh = self._gate({'raid': events}, fetched_at=fetched_at)
            with self.subTest(case=case), load, refresh, self.task._collect_issues() as issues, \
                    patch.object(self.task, "ensure_screen", return_value=False) as lobby, \
                    patch.object(self.task, "_do_coop") as coop, \
                    patch.object(self.task, "_do_solo_raid") as solo, \
                    patch.object(self.task, "mark_done") as mark:
                self.task.run()
                self.assertEqual(expected, issues)
                lobby.assert_called_once_with("lobby", raise_on_fail=False)
                coop.assert_not_called()
                solo.assert_not_called()
                mark.assert_not_called()

    def test_coop_skipped_when_calendar_ended(self):
        now = int(time.time())
        load, refresh = self._gate({'raid': [self._item('CooperationEvent', now - 7200, now - 3600)]})
        with load, refresh, patch.object(self.task, '_do_coop_flow', side_effect=AssertionError('已结束不应进游戏')):
            self.task._do_coop()
        self.assertTrue(self.task.is_done('coop', 'day'))

    def test_later_today_remains_pending_then_runs_only_once(self):
        day = datetime.datetime(2026, 12, 26, 10, tzinfo=game_time.GAME_TZ)
        noon = int(day.timestamp()) + 3 * 3600
        end = noon + 5 * 3600
        status = {'raid': [self._item(kind, noon, end) for kind in ('CooperationEvent', 'SoloRaid')],
                  'version_event': [self._item('RaidRush', noon, end)]}
        with patch.object(self.task, 'ensure_screen', return_value=True), \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, '_do_coop_flow') as coop, \
                patch.object(self.task, '_do_solo_raid_flow') as solo, \
                patch.object(self.task, '_do_raid_rush_flow') as rush, \
                self.task._collect_issues() as issues:
            for hours, completed in ((0, False), (4, True), (6, True)):
                current = day + datetime.timedelta(hours=hours)
                load, refresh = self._gate(status, fetched_at=int(current.timestamp()))
                with self.subTest(hours=hours), load, refresh, \
                        patch.object(time, 'time', return_value=current.timestamp()), \
                        patch.object(self.task, '_now_game', return_value=current):
                    self.task.run()
                    self.assertEqual([completed] * 3, self.task._enabled_completion())
                    self.assertEqual(completed, self.task.is_completed())
                    self.assertEqual(coop.call_count, int(completed))
                    self.assertEqual(solo.call_count, int(completed))
                    self.assertEqual(rush.call_count, int(completed))
            rush.assert_called_once_with(require_entry=True)
        self.assertEqual(issues, {})

    def test_lobby_unavailable_before_opening_does_not_report_failure(self):
        now = int(datetime.datetime(2026, 12, 26, 9, tzinfo=game_time.GAME_TZ).timestamp())
        load, refresh = self._gate({'raid': [self._item('SoloRaid', now + 3600, now + 7200)]}, fetched_at=now)
        with load, refresh, patch.object(time, 'time', return_value=now), \
                patch.object(self.task, 'ensure_screen', return_value=False), self.task._collect_issues() as issues:
            self.task.run()
        self.assertFalse(issues)
        self.assertFalse(self.task.is_done('solo_raid'))

    def test_missing_entry_during_open_window_never_marks_done(self):
        now = int(time.time())
        events = [self._item(kind, now - 60, now + 7200) for kind in ('CooperationEvent', 'SoloRaid')]
        status = {'raid': events, 'version_event': [self._item('RaidRush', now - 60, now + 7200)]}
        snapshot = event_calendar.CalendarSnapshot(fetched_at=now, events=(), status=status)
        for during_navigation in (snapshot, None):
            def enter(_name, entry, snapshot_at_entry=during_navigation, **kwargs):
                with patch.object(event_calendar, 'load_snapshot', return_value=snapshot_at_entry):
                    return bool(entry())

            load, refresh = self._gate(status, fetched_at=now)
            with self.subTest(expired=during_navigation is None), load, refresh, \
                    patch.object(self.task, 'ensure_screen', side_effect=enter), \
                    patch.object(self.task, '_get_panel_box'), \
                    patch.object(self.task, '_find_panel_entry', return_value=None), \
                    patch.object(self.task, '_handle_solo_raid_result_page', return_value=False), \
                    patch.object(self.task, '_recover_to_lobby', return_value=False), \
                    patch.object(self.task, 'save_failure_screenshot'), patch.object(self.task, 'sleep'), \
                    self.task._collect_issues() as issues:
                self.task._do_coop()
                self.task._do_solo_raid()
                self.task._do_raid_rush()
                self.assertEqual(issues, {"协同作战": "执行失败", "个人突袭": "执行失败", "突击狂潮": "执行失败"})
                self.assertEqual(self.task._enabled_completion(), [False] * 3)

    def test_raid_rush_closed_skips_entry(self):
        now = int(time.time())
        load, refresh = self._gate({'version_event': [self._item('RaidRush', now - 3600, now - 60)]})
        with load, refresh, patch.object(self.task, '_do_raid_rush_flow') as flow:
            self.task._do_raid_rush()
        flow.assert_not_called()
        self.assertTrue(self.task.is_done('raid_rush'))

    def test_coop_runs_when_calendar_open(self):
        now = int(time.time())
        load, refresh = self._gate({'raid': [self._item('CooperationEvent', now - 3600, now + 3600)]})
        with load, refresh, \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_do_coop_flow') as flow:
            self.task._do_coop()
        flow.assert_called_once()
        self.assertTrue(self.task.is_done('coop', 'day'))

    def test_coop_falls_back_when_snapshot_stale(self):
        now = int(time.time())
        load, refresh = self._gate({'raid': [self._item('CooperationEvent', now - 7200, now - 3600)]}, fetched_at=1)
        with load, refresh, \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_do_coop_flow') as flow:
            self.task._do_coop()
        flow.assert_called_once()

    def test_coop_falls_back_without_snapshot(self):
        with patch.object(event_calendar, 'load_snapshot', return_value=None), \
                patch.object(event_calendar, 'refresh', side_effect=AssertionError('前置判断不应刷新缓存')), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_do_coop_flow') as flow:
            self.task._do_coop()
        flow.assert_called_once()

    def test_coop_skipped_when_entry_missing(self):
        now = int(time.time())
        load, refresh = self._gate({'raid': [self._item('SoloRaid', now - 3600, now + 3600)]})
        with load, refresh, patch.object(self.task, '_do_coop_flow', side_effect=AssertionError('已下架不应进游戏')):
            self.task._do_coop()
        self.assertTrue(self.task.is_done('coop', 'day'))

    def test_solo_raid_skipped_when_calendar_ended(self):
        now = int(time.time())
        load, refresh = self._gate({'raid': [self._item('SoloRaid', now - 7200, now - 3600)]})
        with load, refresh, patch.object(self.task, '_do_solo_raid_flow', side_effect=AssertionError('已结束不应进游戏')):
            self.task._do_solo_raid()
        self.assertTrue(self.task.is_done('solo_raid', 'day'))

    def test_solo_raid_skipped_when_entry_missing(self):
        now = int(time.time())
        load, refresh = self._gate({'raid': [self._item('CooperationEvent', now - 3600, now + 3600)]})
        with load, refresh, patch.object(self.task, '_do_solo_raid_flow', side_effect=AssertionError('已下架不应进游戏')):
            self.task._do_solo_raid()
        self.assertTrue(self.task.is_done('solo_raid', 'day'))

    def test_solo_raid_runs_when_calendar_open(self):
        now = int(time.time())
        load, refresh = self._gate({'raid': [self._item('SoloRaid', now - 3600, now + 3600)]})
        with load, refresh, \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_do_solo_raid_flow') as flow:
            self.task._do_solo_raid()
        flow.assert_called_once()
        self.assertTrue(self.task.is_done('solo_raid', 'day'))


class TestRaidTaskRun(_DebugOffTestCase):
    task_class = RaidTask
    task: RaidTask
    config = config
    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'RaidTask')
        self.task.clear_done_all()
        self.task.config["协同作战"] = True
        self.task.config["个人突袭"] = True
        self.task.config["突击狂潮"] = False

    def test_completion_follows_enabled_modes_and_day_boundary(self):
        before = datetime.datetime(2026, 12, 20, 4, 59, tzinfo=game_time.GAME_TZ)
        with patch.object(self.task, "_now_game", return_value=before) as now:
            self.task.config["个人突袭"] = False
            self.task.mark_done("coop")
            self.assertTrue(self.task.is_completed())
            self.task.config["个人突袭"] = True
            self.assertFalse(self.task.is_completed())
            self.task.config["协同作战"] = False
            self.task.mark_done("solo_raid")
            self.assertTrue(self.task.is_completed())
            with patch.object(self.task, "_in_debug", return_value=True):
                self.assertFalse(self.task.is_completed())
            now.return_value = before + datetime.timedelta(minutes=1)
            self.assertFalse(self.task.is_completed())
            self.task.mark_done("solo_raid")
            self.assertTrue(self.task.is_completed())
            self.task.clear_done_all()
            self.assertFalse(self.task.is_completed())

    def test_no_pending_raid_skips_navigation_on_lobby_and_does_not_report_failure(self):
        self.task.config["个人突袭"] = False
        self.task.mark_done("coop")
        for enabled in (False, True):
            self.task.config["协同作战"] = enabled
            self.assertEqual(enabled, self.task.is_completed())
            for on_lobby in (False, True):
                with self.subTest(enabled=enabled, on_lobby=on_lobby), self.task._collect_issues() as issues, \
                        patch.object(self.task, "is_screen", return_value=on_lobby), \
                        patch.object(self.task, "ensure_screen", return_value=False) as ensure, \
                        patch.object(self.task, "_do_coop") as coop, \
                        patch.object(self.task, "_do_solo_raid") as solo:
                    self.task.run()
                    if on_lobby:
                        ensure.assert_not_called()
                    else:
                        ensure.assert_called_once_with("lobby", raise_on_fail=False)
                    self.assertEqual({}, issues)
                    coop.assert_not_called()
                    solo.assert_not_called()

    def test_abort_when_lobby_not_found(self):
        with self.task._collect_issues() as issues, patch.object(self.task, "ensure_screen", return_value=False), \
                patch.object(self.task, "_do_coop_flow", side_effect=AssertionError("不应执行")):
            self.task.run()
        self.assertEqual({"Raid": "执行失败"}, issues)
        self.assertFalse(self.task.is_done("coop", "day"))
        self.assertFalse(self.task.is_done("solo_raid", "day"))
    def test_runs_both_subflows_and_marks_done(self):
        with patch.object(self.task, "ensure_screen", return_value=True), patch.object(self.task, "try_step", side_effect=lambda fn, **kw: fn() or True), patch.object(self.task, "_do_coop_flow") as coop_mock, patch.object(self.task, "_do_solo_raid_flow") as solo_mock:
            self.task.run()
        coop_mock.assert_called_once()
        solo_mock.assert_called_once()
        self.assertTrue(self.task.is_done("coop", "day"))
        self.assertTrue(self.task.is_done("solo_raid", "day"))
    def test_failure_not_marked_done(self):
        with patch.object(self.task, "ensure_screen", return_value=True), patch.object(self.task, "try_step", side_effect=[False, False]):
            self.task.run()
        self.assertFalse(self.task.is_done("coop", "day"))
        self.assertFalse(self.task.is_done("solo_raid", "day"))
    def test_run_executes_in_order(self):
        self.task.config["突击狂潮"] = True
        order = []
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_do_coop_flow", side_effect=lambda **kw: order.append("coop")), \
                patch.object(self.task, "_do_solo_raid_flow", side_effect=lambda **kw: order.append("solo")), \
                patch.object(self.task, "_do_raid_rush_flow", side_effect=lambda **kw: order.append("rush")) as rush:
            self.task.run()
        self.assertEqual(["coop", "solo", "rush"], order)
        rush.assert_called_once_with(require_entry=False)

    def test_stop_during_coop_color_check_skips_ocr_and_later_actions(self):
        stopped = TaskDisabledException()
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", return_value=_fake_box("box_coop_feature")), \
                patch.object(self.task, "is_feature_enabled", side_effect=stopped), \
                patch.object(self.task, "ocr", return_value=[_fake_box("0/3")]) as ocr, \
                patch.object(self.task, "_try_return_to_lobby") as home, \
                patch.object(self.task, "_do_solo_raid") as solo, \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "mark_done") as mark:
            with self.assertRaises(TaskDisabledException) as ctx:
                self.task.run()
        self.assertIs(ctx.exception, stopped)
        for action in (ocr, home, solo, click, mark):
            action.assert_not_called()

    def test_stop_during_solo_result_check_keeps_earlier_coop_completion(self):
        stopped = TaskDisabledException()
        self.task.mark_done("coop", "day")
        with patch.object(self.task, "ensure_screen", side_effect=[True, WaitFailedException("未进入个人突袭")]), \
                patch.object(self.task, "next_frame", side_effect=stopped), \
                patch.object(self.task, "find_one", return_value=_fake_box("solo_raid_result")) as find, \
                patch.object(self.task, "click_relative") as click, \
                patch.object(self.task, "_try_return_to_lobby") as home, \
                patch.object(self.task, "_recover_to_lobby") as recover, \
                patch.object(self.task, "mark_done") as mark:
            with self.assertRaises(TaskDisabledException) as ctx:
                self.task.run()
        self.assertIs(ctx.exception, stopped)
        for action in (find, click, home, recover, mark):
            action.assert_not_called()
        self.assertTrue(self.task.is_done("coop", "day"))
        self.assertFalse(self.task.is_done("solo_raid", "day"))

    def test_coop_detection_and_home_errors_keep_ocr_fallback(self):
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "get_box_by_name", side_effect=_fake_box), \
                patch.object(self.task, "is_feature_enabled", side_effect=ValueError("无法判色")), \
                patch.object(self.task, "ocr", return_value=[_fake_box("0/3")]) as ocr, \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "wait_for_lobby", side_effect=ValueError("无帧")) as lobby, \
                patch.object(self.task, "click_box") as click:
            self.task._do_coop()
        ocr.assert_called_once()
        lobby.assert_called_once_with(time_out=10, raise_if_not_found=False)
        click.assert_not_called()
        self.assertTrue(self.task.is_done("coop", "day"))

def _ws_ensure_then_confirm():
    state = {"n": 0}

    def fake(name, **kw):
        state["n"] += 1
        return state["n"] > 2

    return fake


class TestRaidTaskCoopFlow(_DebugOffTestCase):
    task_class = RaidTask
    task: RaidTask
    config = config
    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'RaidTask')
        self.task.clear_done("coop")
        self.task.config["协同作战"] = True
    def test_coop_entry_not_found_marks_done(self):
        panel = _fake_box("box_lobby_left_side_panel", 0, 0, 100, 100)
        with patch.object(self.task, "is_screen", return_value=False), patch.object(self.task, "wait_screen", side_effect=[False, False]), patch.object(self.task, "current_screen", return_value=None), patch.object(self.task, "wait_until_lobby_after_start", return_value=True), patch.object(self.task, "dismiss_all_popups"), patch.object(self.task, "get_box_by_name", return_value=panel), patch.object(self.task, "find_one", return_value=None) as find_mock, patch.object(self.task, "click_box", side_effect=AssertionError("未找到入口不应点击")):
            self.task._do_coop_flow()
        coop_calls = [c for c in find_mock.call_args_list if c.args and c.args[0] == "coop"]
        self.assertEqual(1, len(coop_calls))
        self.assertTrue(coop_calls[0].kwargs.get("use_gray_scale"))
    def test_coop_count_finished_skips_battle(self):
        panel = _fake_box("box_lobby_left_side_panel", 0, 0, 100, 100)
        coop_box = _fake_box("coop", 5, 5, 10, 10)
        count_box = _fake_box("box_coop_count", 20, 20, 30, 10)
        ocr_03 = _fake_box("0/3", 21, 21, 5, 5)
        with patch.object(self.task, "is_screen", return_value=False), patch.object(self.task, "wait_until_lobby_after_start", return_value=True), patch.object(self.task, "dismiss_all_popups"), patch.object(self.task, "get_box_by_name", side_effect=lambda n: {"box_lobby_left_side_panel": panel, "box_coop_count": count_box}.get(n, _fake_box(n))), patch.object(self.task, "_recover_to_lobby", return_value=True), patch.object(self.task, "find_one", side_effect=lambda name, **kw: coop_box if name=="coop" else _fake_box(name) if name=="common_home" else None), patch.object(self.task, "click_box") as click_mock, patch.object(self.task, "wait_screen", side_effect=_ws_ensure_then_confirm()), patch.object(self.task, "ocr", return_value=[ocr_03]), patch.object(self.task, "wait_feature", side_effect=AssertionError("次数已用尽不应进入匹配")), patch.object(self.task, "wait_for_lobby", return_value=True) as lobby_mock:
            self.task._do_coop_flow()
        self.assertEqual(1, sum(1 for c in click_mock.call_args_list if c.args[0]==coop_box))
        assert_called_once_semantic(lobby_mock, raise_if_not_found=False)
    def test_coop_is_finished_detection(self):
        count_box = _fake_box("box_coop_count", 0, 0, 50, 20)
        with patch.object(self.task, "get_box_by_name", return_value=count_box), patch.object(self.task, "ocr", return_value=[_fake_box("1/3"), _fake_box("0/3")]):
            self.assertTrue(self.task._is_coop_finished())
        with patch.object(self.task, "get_box_by_name", return_value=count_box), patch.object(self.task, "ocr", return_value=[_fake_box("1/3"), _fake_box("2/3")]):
            self.assertFalse(self.task._is_coop_finished())
        with patch.object(self.task, "get_box_by_name", return_value=count_box), patch.object(self.task, "ocr", return_value=[]):
            self.assertFalse(self.task._is_coop_finished())
    def test_coop_full_loop_one_battle(self):
        panel = _fake_box("box_lobby_left_side_panel", 0, 0, 100, 100)
        coop_box = _fake_box("coop", 5, 5, 10, 10)
        count_box = _fake_box("box_coop_count", 20, 20, 30, 10)
        home_box = _fake_box("common_home", 0, 0, 5, 5)
        esc_box = _fake_box("box_battle_finish_text", 100, 100, 20, 10)
        ocr_seq = [[_fake_box("剩余次数 1/3")], [_fake_box("0/3")]]
        with patch.object(self.task, "is_screen", return_value=False), patch.object(self.task, "wait_until_lobby_after_start", return_value=True), patch.object(self.task, "dismiss_all_popups"), patch.object(self.task, "get_box_by_name", side_effect=lambda n: {"box_lobby_left_side_panel": panel, "box_coop_count": count_box}.get(n, _fake_box(n))), patch.object(self.task, "_recover_to_lobby", return_value=True), patch.object(self.task, "find_one", side_effect=lambda name, **kw: {"coop": coop_box, "common_home": home_box}.get(name)), patch.object(self.task, "click_box") as click_mock, patch.object(self.task, "wait_screen", side_effect=_ws_ensure_then_confirm()), patch.object(self.task, "ocr", side_effect=ocr_seq), patch.object(self.task, "wait_feature") as wait_mock, patch.object(self.task, "wait_click_feature") as wait_click_mock, patch.object(self.task, "_wait_coop_select_page") as select_mock, patch.object(self.task, "sleep"), patch.object(self.task, "wait_battle_finish", return_value=("success", esc_box)), patch.object(self.task, "wait_for_lobby") as lobby_mock:
            self.task._do_coop_flow()
        assert_any_call_semantic(wait_mock, "coop_match_page", raise_if_not_found=True)
        assert_any_call_semantic(wait_click_mock, "coop_accpet", raise_if_not_found=True)
        select_mock.assert_called_once()
        esc_clicked = any(c.args[0]==esc_box for c in click_mock.call_args_list)
        self.assertTrue(esc_clicked)
        lobby_mock.assert_called_once()
    def test_missing_coop_settlement_stops_after_one_submit(self):
        with self.task._collect_issues() as issues, patch.object(self.task, "sleep"), \
                patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_is_coop_finished", return_value=False), \
                patch.object(self.task, "get_box_by_name", return_value=_fake_box("count")), \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "wait_click_feature"), patch.object(self.task, "_wait_coop_select_page"), \
                patch.object(self.task, "wait_battle_finish", side_effect=[(None, None)]), \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "_recover_to_lobby", return_value=True) as recover:
            self.task._do_coop()
        recover.assert_called_once()
        self.assertEqual(1, sum(call.args[0] == "box_coop_ready" for call in click.call_args_list))
        self.assertFalse(self.task.is_done("coop"))
        self.assertEqual({"协同作战": "未完成"}, issues)

    def test_coop_stops_if_count_never_reaches_zero(self):
        with self.task._collect_issues() as issues, patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_is_coop_finished", side_effect=[False] * 4), \
                patch.object(self.task, "get_box_by_name", return_value=_fake_box("count")), \
                patch.object(self.task, "click_box"), patch.object(self.task, "wait_feature"), \
                patch.object(self.task, "wait_click_feature"), patch.object(self.task, "_wait_coop_select_page"), \
                patch.object(self.task, "wait_battle_finish", side_effect=[("success", _fake_box("end"))] * 3) as battle, \
                patch.object(self.task, "assert_screen"), patch.object(self.task, "_try_return_to_lobby"):
            self.task._do_coop()
        self.assertEqual(3, battle.call_count)
        self.assertFalse(self.task.is_done("coop"))
        self.assertEqual({"协同作战": "未完成"}, issues)

    def test_coop_battle_timeout_raises(self):
        panel = _fake_box("box_lobby_left_side_panel", 0, 0, 100, 100)
        coop_box = _fake_box("coop", 5, 5, 10, 10)
        count_box = _fake_box("box_coop_count", 20, 20, 30, 10)
        with patch.object(self.task, "is_screen", return_value=False), patch.object(self.task, "wait_until_lobby_after_start", return_value=True), patch.object(self.task, "dismiss_all_popups"), patch.object(self.task, "get_box_by_name", side_effect=lambda n: {"box_lobby_left_side_panel": panel, "box_coop_count": count_box}.get(n, _fake_box(n))), patch.object(self.task, "_recover_to_lobby", return_value=True), patch.object(self.task, "find_one", return_value=coop_box), patch.object(self.task, "click_box"), patch.object(self.task, "wait_screen", side_effect=_ws_ensure_then_confirm()), patch.object(self.task, "ocr", return_value=[_fake_box("1/3")]), patch.object(self.task, "wait_feature", return_value=_fake_box("coop_match_page")), patch.object(self.task, "wait_click_feature", return_value=_fake_box("coop_accpet")), patch.object(self.task, "_wait_coop_select_page"), patch.object(self.task, "sleep"), patch.object(self.task, "wait_battle_finish", return_value=(None, None)):
            with self.assertRaises(WaitFailedException):
                self.task._do_coop_flow()
    def test_wait_coop_select_page_reaccepts_after_requeue(self):
        accept_box = _fake_box("coop_accpet", 30, 30, 10, 10)
        accept_seq = [accept_box, None, accept_box, None]
        screen_seq = [False, False, False, False, True]
        calls = {"n": 0}

        def fake_wait_until(condition, time_out=0, pre_action=None, **kwargs):
            while calls["n"] < len(screen_seq):
                if pre_action is not None:
                    pre_action()
                hit = condition()
                calls["n"] += 1
                if hit:
                    return True
            return False

        with patch.object(self.task, "wait_until", side_effect=fake_wait_until), patch.object(self.task, "is_screen", side_effect=screen_seq), patch.object(self.task, "find_one", side_effect=accept_seq) as find_mock, patch.object(self.task, "click_box") as click_mock:
            self.task._wait_coop_select_page()
        self.assertEqual(4, find_mock.call_count)
        click_mock.assert_called_once()
        self.assertEqual(accept_box, click_mock.call_args.args[0])
    def test_wait_coop_select_page_timeout_raises(self):
        with patch.object(self.task, "wait_until", return_value=False), patch.object(self.task, "current_screen", return_value="coop_page"):
            with self.assertRaises(WaitFailedException):
                self.task._wait_coop_select_page()
    def test_get_panel_box_missing_raises(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            with self.assertRaises(WaitFailedException):
                self.task._get_panel_box()

class TestRaidTaskSolo(_DebugOffTestCase):
    task_class = RaidTask
    task: RaidTask
    config = config
    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'RaidTask')
        self.task.clear_done("solo_raid")
        self.task.config["个人突袭"] = True

    _PANEL = _fake_box("box_lobby_left_side_panel", 0, 0, 100, 100)

    def test_solo_entry_not_found_marks_done(self):
        with patch.object(self.task, "is_screen", return_value=False), patch.object(self.task, "wait_until_lobby_after_start", return_value=True), patch.object(self.task, "dismiss_all_popups"), patch.object(self.task, "_get_panel_box", return_value=self._PANEL), patch.object(self.task, "wait_screen", side_effect=[False, False]), patch.object(self.task, "current_screen", return_value=None), patch.object(self.task, "find_one", return_value=None), patch.object(self.task, "click_box", side_effect=AssertionError("未找到入口不应点击")) as click_mock:
            self.task._do_solo_raid()
        click_mock.assert_not_called()
        self.assertTrue(self.task.is_done("solo_raid", "day"))
    def test_solo_no_available_option_marks_done_without_battle(self):
        with patch.object(self.task, "is_screen", return_value=False), patch.object(self.task, "wait_until_lobby_after_start", return_value=True), patch.object(self.task, "dismiss_all_popups"), patch.object(self.task, "_get_panel_box", return_value=self._PANEL), patch.object(self.task, "wait_screen", return_value=True), patch.object(self.task, "find_one", side_effect=lambda name, **kw: {"solo_raid": _fake_box(name), "common_home": _fake_box(name)}.get(name)), patch.object(self.task, "click_box") as click_mock, patch.object(self.task, "wait_for_lobby"), patch.object(self.task, "_wait_solo_raid_option", return_value="empty"):
            self.task._do_solo_raid()
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertNotIn("box_solo_raid_quick_battle_feature", clicked)
        self.assertNotIn("box_solo_raid_battle_feature", clicked)
        self.assertTrue(self.task.is_done("solo_raid", "day"))
    def test_solo_challenge_mode_marks_done_without_battle(self):
        cm_box = _fake_box("solo_raid_challenge_mode", 30, 30, 10, 10)
        home_box = _fake_box("common_home", 0, 0, 5, 5)
        with patch.object(self.task, "is_screen", side_effect=lambda n: n == "solo_raid_page"), patch.object(self.task, "wait_screen", return_value=True), patch.object(self.task, "find_one", side_effect=lambda name, **kw: {"solo_raid_challenge_mode": cm_box, "common_home": home_box}.get(name)), patch.object(self.task, "click_box") as click_mock, patch.object(self.task, "wait_for_lobby"), patch.object(self.task, "_is_solo_raid_option_enabled", side_effect=AssertionError("挑战模式不应进入出战判定")):
            self.task._do_solo_raid()
        clicked = [c.args[0] for c in click_mock.call_args_list]
        self.assertIn(home_box, clicked)
        self.assertTrue(self.task.is_done("solo_raid", "day"))
    def test_solo_result_page_marks_done_without_battle(self):
        entry_box = _fake_box("solo_raid", 5, 5, 10, 10)
        result_box = _fake_box("solo_raid_result", 30, 30, 10, 10)
        with patch.object(self.task, "is_screen", return_value=False), patch.object(self.task, "wait_screen", side_effect=[False] * 5), patch.object(self.task, "current_screen", return_value=None), patch.object(self.task, "wait_until_lobby_after_start", return_value=True), patch.object(self.task, "dismiss_all_popups"), patch.object(self.task, "_get_panel_box", return_value=self._PANEL), patch.object(self.task, "find_one", side_effect=lambda name, **kw: {"solo_raid": entry_box, "solo_raid_result": result_box}.get(name)), patch.object(self.task, "click_box") as click_mock, patch.object(self.task, "next_frame"), patch.object(self.task, "click_relative") as rel_mock, patch.object(self.task, "wait_for_lobby"), patch.object(self.task, "save_failure_screenshot"), patch.object(self.task, "_is_solo_raid_option_enabled", side_effect=AssertionError("结果页不应进入出战判定")):
            self.task._do_solo_raid()
        assert_called_once_semantic(rel_mock, 0.7, 0.85)
        self.assertEqual(1, sum(1 for c in click_mock.call_args_list), "禁用补点后入口只点一次，避免点掉已弹出的结果页")
        self.assertTrue(self.task.is_done("solo_raid", "day"))
    def test_solo_quick_battle_branch(self):
        raid_box = _fake_box("solo_raid", 5, 5, 10, 10)
        max_btn = _fake_box("custom_quick_battle_max", 30, 30, 10, 10)
        home_box = _fake_box("common_home", 0, 0, 5, 5)
        esc_box = _fake_box("box_battle_finish_text", 100, 100, 20, 10)
        find_map = {"solo_raid": raid_box, "custom_quick_battle_max": max_btn, "common_home": home_box}
        clicks = []
        with patch.object(self.task, "is_screen", return_value=False), patch.object(self.task, "wait_until_lobby_after_start", return_value=True), patch.object(self.task, "dismiss_all_popups"), patch.object(self.task, "_get_panel_box", return_value=self._PANEL), patch.object(self.task, "_recover_to_lobby", return_value=True), patch.object(self.task, "wait_screen", side_effect=_ws_ensure_then_confirm()), patch.object(self.task, "wait_feature", return_value=_fake_box("page")), patch.object(self.task, "sleep"), patch.object(self.task, "next_frame"), patch.object(self.task, "click_box", side_effect=lambda box, **kw: clicks.append(box)), patch.object(self.task, "wait_for_lobby"), patch.object(self.task, "find_one", side_effect=lambda name, **kw: find_map.get(name)), patch.object(self.task, "_wait_solo_raid_option", return_value="quick"), patch.object(self.task, "wait_battle_finish", return_value=("success", esc_box)):
            self.task._do_solo_raid()
        names = [b if isinstance(b, str) else b.name for b in clicks]
        self.assertEqual(["solo_raid", "box_solo_raid_quick_battle_feature", "custom_quick_battle_max", "box_custom_quick_battle_start", "box_battle_finish_text", "common_home"], names)
        self.assertNotIn("box_solo_raid_battle_feature", names)
        self.assertTrue(self.task.is_done("solo_raid", "day"))
    def test_solo_quick_battle_result_missing_raises(self):
        with patch.object(self.task, "is_screen", return_value=True), patch.object(self.task, "wait_screen", return_value=True), patch.object(self.task, "wait_feature", return_value=_fake_box("page")), patch.object(self.task, "find_one", return_value=None), patch.object(self.task, "click_box"), patch.object(self.task, "sleep"), patch.object(self.task, "next_frame"), patch.object(self.task, "_wait_solo_raid_option", return_value="quick"), patch.object(self.task, "wait_battle_finish", return_value=(None, None)):
            with self.assertRaises(WaitFailedException):
                self.task._do_solo_raid_flow()
        self.assertFalse(self.task.is_done("solo_raid", "day"))
    def test_solo_normal_battle_then_exhausted_marks_done(self):
        confirm_box = _fake_box("solo_raid_battle_confirm", 40, 40, 10, 10)
        finish_confirm = _fake_box("solo_raid_battle_finish_confirm", 50, 50, 10, 10)
        home_box = _fake_box("common_home", 0, 0, 5, 5)
        esc_box = _fake_box("box_battle_finish_text", 100, 100, 20, 10)
        wait_clicks = []
        with patch.object(self.task, "is_screen", side_effect=lambda n: n == "solo_raid_page"), patch.object(self.task, "wait_screen", return_value=True), patch.object(self.task, "click_box"), patch.object(self.task, "wait_for_lobby"), patch.object(self.task, "find_one", side_effect=lambda name, **kw: home_box if name == "common_home" else None), patch.object(self.task, "wait_click_feature", side_effect=lambda name, **kw: wait_clicks.append(name) or (confirm_box if name == "solo_raid_battle_confirm" else finish_confirm)), patch.object(self.task, "wait_feature", return_value=_fake_box("solo_raid_battle_finish")), patch.object(self.task, "wait_battle_finish", return_value=("success", esc_box)) as battle_mock, patch.object(self.task, "_wait_solo_raid_option", side_effect=["battle", "empty"]):
            self.task._do_solo_raid()
        battle_mock.assert_called_once()
        self.assertEqual(["solo_raid_battle_confirm", "solo_raid_battle_finish_confirm"], wait_clicks)
        self.assertTrue(self.task.is_done("solo_raid", "day"))
    def test_solo_battle_timeout_raises_and_not_marked(self):
        with patch.object(self.task, "is_screen", return_value=True), patch.object(self.task, "wait_screen", return_value=True), patch.object(self.task, "find_one", return_value=None), patch.object(self.task, "click_box"), patch.object(self.task, "wait_click_feature", return_value=_fake_box("confirm")), patch.object(self.task, "_wait_solo_raid_option", return_value="battle"), patch.object(self.task, "wait_battle_finish", return_value=(None, None)):
            with self.assertRaises(WaitFailedException):
                self.task._do_solo_raid_flow()
        self.assertFalse(self.task.is_done("solo_raid", "day"))
    def test_solo_invalid_pixels_cannot_enable_or_exhaust_a_button(self):
        frame = np.zeros((24, 40, 3), dtype=np.uint8)
        for image, box in ((None, _fake_box("button")), (frame, None), (frame, _fake_box("button", -1, 1)),
                           (frame, _fake_box("button", 30, 1)), (frame, _fake_box("button", 1, 22))):
            with self.subTest(box=box), patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=image), \
                    patch.object(self.task, "get_box_by_name", return_value=box), \
                    patch.object(self.task, "is_feature_enabled", side_effect=AssertionError("无效区域不应判色")):
                self.assertIsNone(self.task._is_solo_raid_option_enabled("button"))

    def test_solo_selection_waits_for_stable_valid_page_and_prefers_quick(self):
        quick = _fake_box("quick", 0, 0, 20, 20)
        battle = _fake_box("battle", 20, 0, 20, 20)
        clock = [0.0]
        frame = np.zeros((20, 40, 3), dtype=np.uint8)

        def poll(check, **kwargs):
            for _ in range(21):
                if result := check():
                    return result
                kwargs['post_action']()
            return None

        def tick(interval):
            clock[0] += interval

        def box(name):
            return quick if 'quick' in name else battle

        def enabled(region):
            return clock[0] >= light_at and (region is battle or allow_quick)

        for light_at, allow_quick, expected, delay in (
                (0, True, "quick", 0.5), (0, False, "battle", 0.5),
                (1.75, True, "quick", 2.25), (10, False, "empty", 2.5)):
            clock[0] = 0.0
            with self.subTest(expected=expected, light_at=light_at, allow_quick=allow_quick), \
                    patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=frame), \
                    patch.object(time, "monotonic", side_effect=lambda: clock[0]), \
                    patch.object(self.task, "is_screen", return_value=True), \
                    patch.object(self.task, "wait_until", side_effect=poll), \
                    patch.object(self.task, "sleep", side_effect=tick), \
                    patch.object(self.task, "get_box_by_name", side_effect=box), \
                    patch.object(self.task, "is_feature_enabled", side_effect=enabled):
                self.assertEqual(expected, self.task._wait_solo_raid_option())
            self.assertEqual(delay, clock[0])

    def test_late_challenge_mode_cancels_ready_battle(self):
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_wait_solo_raid_option", return_value="battle"), \
                patch.object(self.task, "find_one", side_effect=[None, _fake_box("solo_raid_challenge_mode")]), \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "_try_return_to_lobby") as home:
            self.task._do_solo_raid()
        click.assert_not_called()
        home.assert_called_once()
        self.assertTrue(self.task.is_done("solo_raid"))

    def test_missing_quick_result_after_submit_does_not_retry(self):
        with self.task._collect_issues() as issues, patch.object(self.task, "sleep"), \
                patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_wait_solo_raid_option", return_value="quick") as option, \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "wait_feature"), patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "wait_battle_finish", side_effect=[(None, None)]), \
                patch.object(self.task, "save_failure_screenshot"), \
                patch.object(self.task, "_recover_to_lobby", return_value=True) as recover:
            self.task._do_solo_raid()
        recover.assert_called_once()
        option.assert_called_once()
        self.assertEqual(["box_solo_raid_quick_battle_feature", "box_custom_quick_battle_start"],
                         [item.args[0] for item in click.call_args_list])
        self.assertFalse(self.task.is_done("solo_raid"))
        self.assertEqual({"个人突袭": "未完成"}, issues)

    def test_stop_during_solo_poll_propagates_without_actions(self):
        with patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "is_screen", side_effect=TaskDisabledException()), \
                patch.object(self.task, "wait_until", side_effect=lambda check, **kw: check()), \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "_try_return_to_lobby") as home:
            with self.assertRaises(TaskDisabledException):
                self.task._do_solo_raid()
        click.assert_not_called()
        home.assert_not_called()
        self.assertFalse(self.task.is_done("solo_raid"))

    def test_solo_unknown_or_stalled_does_not_submit_again_or_write_completion(self):
        for options, expected in (([None], 0), (["battle"] * 6, 5)):
            with self.subTest(options=options), self.task._collect_issues() as issues, \
                    patch.object(self.task, "ensure_screen", return_value=True), \
                    patch.object(self.task, "_handle_solo_raid_challenge_mode", return_value=False), \
                    patch.object(self.task, "_wait_solo_raid_option", side_effect=options), \
                    patch.object(self.task, "_do_solo_raid_battle") as fight, \
                    patch.object(self.task, "_do_solo_raid_quick_battle") as quick, \
                    patch.object(self.task, "_try_return_to_lobby"):
                self.task._do_solo_raid()
                self.assertFalse(self.task.is_done("solo_raid"))
                self.assertEqual(issues, {"个人突袭": "未完成"})
                self.assertEqual(fight.call_count, expected)
                quick.assert_not_called()

    def test_solo_option_unknown_when_region_missing(self):
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")):
            self.assertIsNone(self.task._is_solo_raid_option_enabled("box_solo_raid_battle_feature"))
    def test_solo_failure_not_marked(self):
        with patch.object(self.task, "try_step", return_value=False):
            self.task._do_solo_raid()
        self.assertFalse(self.task.is_done("solo_raid", "day"))

class TestRaidRush(_DebugOffTestCase):
    task_class = RaidTask
    task: RaidTask
    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'RaidTask')
        self.task.config["协同作战"] = False
        self.task.config["个人突袭"] = False

    def test_claim_or_skip_then_return_home(self):
        panel = _fake_box("box_lobby_left_side_panel")
        claim = _fake_box("全部领取")

        def enter(name, entry, **kwargs):
            self.assertEqual("raid_rush_page", name)
            return entry() is not None

        for enabled in (True, False):
            self.task.clear_done_all()
            with self.subTest(enabled=enabled), patch.object(self.task, "ensure_screen", side_effect=enter), \
                    patch.object(self.task, "_get_panel_box", return_value=panel), \
                    patch.object(self.task, "find_one", return_value=_fake_box("raid_rush")) as find, \
                    patch.object(self.task, "transition") as transition, \
                    patch.object(self.task, "wait_until", side_effect=lambda fn, **kwargs: fn()), \
                    patch.object(self.task, "_find_claim_all", return_value=claim), \
                    patch.object(self.task, "is_feature_enabled", return_value=enabled), \
                    patch.object(self.task, "click_box") as click, \
                    patch.object(self.task, "close_overlay", return_value=True) as overlay:
                self.task._do_raid_rush()
                self.task._do_raid_rush()
                find.assert_called_once_with("raid_rush", box=panel, use_gray_scale=True)
                self.assertEqual(transition.call_args_list, [
                    call("raid_rush_checkin_page", click_feature="raid_rush_checkin", wait_confirm=10, retry_click=0),
                    call("lobby", click_feature="common_home", wait_confirm=10, retry_click=0),
                ])
                if enabled:
                    click.assert_called_once_with(claim, after_sleep=1)
                    overlay.assert_called_once()
                else:
                    click.assert_not_called()
                    overlay.assert_not_called()
                self.assertTrue(self.task.is_completed())

    def test_unconfirmed_claim_or_home_does_not_mark_done(self):
        claim = _fake_box("全部领取")
        for case, button, overlay, home in (
            ("未识别按钮", None, False, True),
            ("领取未生效", claim, False, True),
            ("未回大厅", claim, True, WaitFailedException("大厅超时")),
        ):
            with self.subTest(case=case), patch.object(self.task, "ensure_screen", return_value=True), \
                    patch.object(self.task, "transition", side_effect=[True, home]), \
                    patch.object(self.task, "wait_until", return_value=button), \
                    patch.object(self.task, "_find_claim_all", return_value=button), \
                    patch.object(self.task, "is_feature_enabled", return_value=True), \
                    patch.object(self.task, "click_box") as click, \
                    patch.object(self.task, "close_overlay", return_value=overlay), \
                    patch.object(self.task, "save_failure_screenshot"), patch.object(self.task, "sleep"), \
                    patch.object(self.task, "_recover_to_lobby", return_value=False) as recover:
                self.task._do_raid_rush()
                recover.assert_called_once()
                self.assertFalse(self.task.is_done("raid_rush"))
                self.assertEqual(click.call_count, int(button is not None))


class TestDailyTaskRaidIntegration(_DebugOffTestCase):
    task_class = RaidTask
    task: RaidTask

    config = config

    def test_stop_during_coop_return_aborts_daily_without_notification(self):
        from src.tasks.DailyTask import DailyTask

        daily = DailyTask(og.executor, None)
        stopped = TaskDisabledException()
        with patch.object(daily, "config", {"Raid": True}), \
                patch.object(daily, "ensure_screen", return_value=True), \
                patch.object(daily, "run_task_by_class", side_effect=lambda cls: self.task.run()) as run, \
                patch.object(daily, "_daily_end_flow") as finish, \
                patch.object(daily, "log_info") as log, \
                patch.object(self.task, "config", {"协同作战": True, "个人突袭": True}), \
                patch.object(self.task, "ensure_screen", return_value=True), \
                patch.object(self.task, "_is_coop_finished", return_value=True), \
                patch.object(self.task, "find_one", return_value=None), \
                patch.object(self.task, "wait_for_lobby", side_effect=stopped) as lobby, \
                patch.object(self.task, "_do_solo_raid") as solo, \
                patch.object(self.task, "_recover_to_lobby") as recover, \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "mark_done") as mark:
            with self.assertRaises(TaskDisabledException) as ctx:
                daily.run()
        self.assertIs(ctx.exception, stopped)
        run.assert_called_once_with(RaidTask)
        lobby.assert_called_once_with(time_out=10, raise_if_not_found=False)
        for action in (finish, solo, recover, click, mark):
            action.assert_not_called()
        self.assertFalse(any(c.kwargs.get("notify") for c in log.call_args_list))

    def test_daily_runs_raid_subtask(self):
        from ok.test import ok

        from src.tasks.DailyTask import DailyTask
        daily = DailyTask(og.executor, None)
        daily.after_init(executor=ok.task_executor, scene=ok.task_executor.scene)  # pyright: ignore[reportOptionalMemberAccess]
        _isolate_task_config(daily, 'DailyTask')
        daily.config["收获"] = False
        daily.config["歼灭"] = False
        daily.config["前哨基地"] = False
        daily.config["商店"] = False
        daily.config["付费商店"] = False
        daily.config["招募"] = False
        daily.config["方舟"] = True
        daily.config["Raid"] = True
        raid_ran = []

        with patch.object(daily, "ensure_screen", return_value=True), \
                patch.object(daily, "run_task_by_class") as run_mock, \
                patch.object(daily, "_daily_end_flow"):
            run_mock.side_effect = lambda cls: raid_ran.append(cls.__name__) if cls is RaidTask else None
            daily.run()
        run_calls = [c.args[0] for c in run_mock.call_args_list]
        self.assertEqual([ArkTask, RaidTask], run_calls)
        self.assertIn("RaidTask", raid_ran)

if __name__ == '__main__':
    unittest.main()
