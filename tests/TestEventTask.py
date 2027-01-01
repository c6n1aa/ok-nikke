# pyright: reportOptionalMemberAccess=false, reportOptionalSubscript=false
import os
import time
import unittest
from dataclasses import replace
from unittest.mock import MagicMock, PropertyMock, call, patch

import numpy as np
from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src import event_banner, event_calendar, event_stage, ocr_scale
from src.tasks.event._const import event_done_key, event_identity
from src.tasks.EventTask import EventTask
from tests.support.asserts import assert_any_call_semantic, assert_called_once_semantic, assert_last_call_semantic
from tests.support.offline import config

_TEST_CONFIG_DIR = os.path.join('dev_tools', 'test_configs')


def _isolate_task_config(task, name):
    os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
    task.config.config_file = os.path.join(_TEST_CONFIG_DIR, f'{name}.json')
    task.config.reset_to_default()
    task.config['_execution_states'] = {}


def _fixed_height(task, height=1440):
    return patch.object(type(task), 'height', new_callable=PropertyMock, return_value=height)


def _fake_event(key, name, url, end_time=0, event_type='StoryEvent'):
    return event_calendar.CalendarEvent(key=key, name=name, category='version_event',
                                        event_type=event_type, start_time=0, end_time=end_time, url=url)


def _snapshot(events):
    return event_calendar.CalendarSnapshot(fetched_at=time.time(), events=tuple(events), status={})


class _DebugOffTestCase(TaskTestCase):
    def setUp(self):
        patcher = patch.object(self.task, '_in_debug', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)


class TestEventTask(_DebugOffTestCase):
    task_class = EventTask
    task: EventTask

    config = config

    def setUp(self):
        super().setUp()
        _isolate_task_config(self.task, 'EventTask')
        self.enterContext(patch.object(self.task, 'save_failure_screenshot'))
        self.task.clear_done('event')
        self.task._event_pending = False
        for key in ('签到', '剧情', '扫荡', '扫荡关卡', '挑战', '任务', '商店', '小游戏', '剧情模式'):
            self.task.config[key] = self.task.default_config[key]
        exit_patcher = patch.object(self.task, '_exit_to_lobby')
        exit_patcher.start()
        self.addCleanup(exit_patcher.stop)
        feature_patcher = patch.object(self.task, 'feature_exists', return_value=False)
        feature_patcher.start()
        self.addCleanup(feature_patcher.stop)

    def _list_nav(self, scroll_down=False):
        return {'_enter_event_list': MagicMock(), '_scroll_list_to_top': MagicMock(),
                '_scroll_list_down': MagicMock(return_value=scroll_down)}

    def test_config_defaults(self):
        from src.tasks.event._const import _LEGACY_DONE_KEY
        self.assertEqual('活动', self.task.name)
        self.assertIn('活动', self.task.description)
        self.assertEqual({_LEGACY_DONE_KEY: 'day'}, EventTask.done_keys)
        self.assertTrue(self.task.default_config['签到'])
        self.assertFalse(self.task.default_config['剧情'])
        self.assertTrue(self.task.default_config['扫荡'])
        self.assertEqual('1-11', self.task.default_config['扫荡关卡'])
        self.assertTrue(self.task.default_config['挑战'])
        self.assertTrue(self.task.default_config['任务'])
        self.assertFalse(self.task.default_config['商店'])
        self.assertTrue(self.task.default_config['小游戏'])
        self.assertEqual('NORMAL', self.task.default_config['剧情模式'])
        for key in ('签到', '剧情', '扫荡', '扫荡关卡', '挑战', '任务', '商店', '小游戏', '剧情模式'):
            self.assertIn(key, self.task.config_description)
        self.assertEqual('drop_down', self.task.config_type['剧情模式']['type'])
        self.assertTrue(self.task.config_type['剧情模式']['hidden'])
        self.assertTrue(self.task.config_type['商店']['hidden'])
        self.assertNotIn('剧情', self.task.config_type)
        self.assertEqual(['NORMAL', 'HARD'], list(self.task.config_type['剧情模式']['options']))
        self.assertEqual(['1-11', '1-09', '1-07'], list(self.task.config_type['扫荡关卡']['options']))
        self.assertEqual('drop_down', self.task.config_type['扫荡关卡']['type'])
        self.assertEqual(['扫荡关卡'], self.task.config_type['扫荡']['sub_configs'][True])
        self.assertEqual([], self.task.config_type['扫荡']['sub_configs'][False])

    def test_screens_registered(self):
        self.assertIn('event_list_page', self.task.screens)
        self.assertIn('event_main', self.task.screens)
        self.assertEqual('box_sub_pages_title', self.task.screens['event_list_page']['ocr_box'])

    def test_skip_when_all_live_events_done(self):
        from src.tasks.event._const import _LEGACY_DONE_KEY
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        self.task.mark_done(event_done_key(event_identity('key1')), 'day')
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([event])), \
                patch.object(event_calendar, 'refresh', side_effect=AssertionError('完成判定不应联网')), \
                patch.object(self.task, '_probe_event_context', return_value=False), \
                patch.object(self.task, 'ensure_screen', side_effect=AssertionError('已完成不应动窗口')), \
                patch.object(self.task, '_process_event_list', side_effect=AssertionError('不应处理列表')):
            self.task.run()
        self.assertTrue(self.task.is_done(event_done_key(event_identity('key1')), 'day'))
        self.assertFalse(self.task.is_done(_LEGACY_DONE_KEY, 'day'))

    def test_run_takeover_wins_over_completed_calendar(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        self.task.mark_done(event_done_key(event_identity('key1')), 'day')
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([event])), \
                patch.object(self.task, '_probe_event_context', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_takeover_event') as takeover_mock, \
                patch.object(self.task, '_todo_events', return_value=[]), \
                patch.object(self.task, 'ensure_screen', side_effect=AssertionError('接管已覆盖则不应回大厅')):
            self.task.run()
        takeover_mock.assert_called_once()

    def test_run_takeover_falls_back_to_list_when_events_pending(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([event])), \
                patch.object(self.task, '_probe_event_context', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_takeover_event') as takeover_mock, \
                patch.object(self.task, '_todo_events', return_value=[event]), \
                patch.object(self.task, 'ensure_screen', return_value=True) as lobby_mock, \
                patch.object(self.task, '_process_event_list') as list_mock:
            self.task.run()
        takeover_mock.assert_called_once()
        lobby_mock.assert_called_once_with('lobby', raise_on_fail=False)
        list_mock.assert_called_once()

    def test_abort_when_lobby_not_found(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with self.task._collect_issues() as issues, \
                patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([event])), \
                patch.object(self.task, '_probe_event_context', return_value=False), \
                patch.object(self.task, 'ensure_screen', return_value=False), \
                patch.object(self.task, '_process_event_list', side_effect=AssertionError('不应处理列表')):
            self.task.run()
        self.assertEqual({'活动': '执行失败'}, issues)
        self.assertFalse(self.task.is_done(event_done_key(event_identity('key1')), 'day'))

    def test_lobby_issue_requires_enabled_work_or_unknown_calendar(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        stale = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={})
        for key in ('签到', '剧情', '扫荡', '挑战', '任务', '小游戏', '商店'):
            self.task.config[key] = False
        for enabled, snapshot, expected in (
            (False, _snapshot([event]), {}),
            (False, None, {}),
            (True, _snapshot([]), {}),
            (True, stale, {'活动': '执行失败'}),
            (True, None, {'活动': '执行失败'}),
            (True, _snapshot([event]), {'活动': '执行失败'}),
        ):
            self.task.config['扫荡'] = enabled
            with self.subTest(enabled=enabled, snapshot=snapshot), self.task._collect_issues() as issues, \
                    patch.object(event_calendar, 'load_snapshot', return_value=snapshot) as load, \
                    patch.object(event_calendar, 'refresh', side_effect=AssertionError('大厅失败不得联网')), \
                    patch.object(self.task, '_probe_event_context', return_value=False), \
                    patch.object(self.task, 'ensure_screen', return_value=False) as lobby, \
                    patch.object(self.task, '_process_event_list') as process, patch.object(self.task, 'log_error'):
                self.task.run()
                load.assert_called_once_with()
                lobby.assert_called_once_with('lobby', raise_on_fail=False)
                process.assert_not_called()
                self.assertEqual(expected, issues)

    def test_run_delegates_list_flow_without_marking(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([event])), \
                patch.object(self.task, 'ensure_screen', return_value=True), \
                patch.object(self.task, '_probe_event_context', return_value=False), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_process_event_list') as list_mock:
            self.task.run()
        list_mock.assert_called_once()
        self.assertFalse(self.task.is_done(event_done_key(event_identity('key1')), 'day'))

    def test_run_not_marked_when_list_flow_fails(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([event])), \
                patch.object(self.task, 'ensure_screen', return_value=True), \
                patch.object(self.task, '_probe_event_context', return_value=False), \
                patch.object(self.task, 'try_step', return_value=False):
            self.task.run()
        self.assertFalse(self.task.is_done(event_done_key(event_identity('key1')), 'day'))

    def test_run_takeover_branch_when_already_in_event(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([event])), \
                patch.object(self.task, 'ensure_screen', side_effect=AssertionError('接管分支不应回大厅')), \
                patch.object(self.task, '_probe_event_context', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_takeover_event') as takeover_mock, \
                patch.object(self.task, '_todo_events', return_value=[]), \
                patch.object(self.task, '_process_event_list', side_effect=AssertionError('接管已覆盖不应遍历列表')):
            self.task.run()
        takeover_mock.assert_called_once()

    def test_event_identity_strips_prefix_and_sanitizes(self):
        self.assertEqual('COINRUSHSHOWDOWN', event_identity('EVENT_BANNER_COINRUSHSHOWDOWN'))
        self.assertEqual('ABC_1_2', event_identity('EVENT_BANNER_ABC-1.2'))
        self.assertEqual('A_B', event_identity('__A..B__'))
        self.assertEqual(event_identity('EVENT_BANNER_X'), event_identity('EVENT_BANNER_X'))

    def test_event_identity_truncates_and_hashes_dirty_key(self):
        from src.tasks.event._const import _EVENT_KEY_MAX
        self.assertEqual(_EVENT_KEY_MAX, len(event_identity('K' * (_EVENT_KEY_MAX + 20))))
        dirty = event_identity('....')
        self.assertEqual(8, len(dirty))
        self.assertEqual(dirty, event_identity('....'))
        self.assertNotEqual(event_identity('....'), event_identity('----'))

    def test_event_done_key_shape(self):
        self.assertEqual('event_ABC', event_done_key('ABC'))
        self.assertEqual('event_ABC_shop', event_done_key('ABC', 'shop'))
        with self.assertRaises(ValueError):
            event_done_key(None)

    def test_todo_events_filters_done_identities(self):
        done_event = _fake_event('done', '活动A', 'https://cdn/a.png')
        todo_event = _fake_event('todo', '活动B', 'https://cdn/b.png')
        self.task.mark_done(event_done_key(event_identity('done')), 'day')
        with patch.object(self.task, '_pending_events', return_value=[done_event, todo_event]):
            remaining = self.task._todo_events()
        self.assertEqual(['todo'], [event.key for event in remaining])

    def test_process_event_list_marks_processed_event_done(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        with patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **self._list_nav()), \
                patch.object(self.task, '_find_event_row', side_effect=[row, None]), \
                patch.object(self.task, '_enter_and_probe', return_value=True) as probe_mock, \
                patch.object(self.task, '_recover_to_lobby', return_value=True):
            self.task._process_event_list()
        probe_mock.assert_called_once_with(row)
        self.assertTrue(self.task.is_done(event_done_key(event_identity('key1')), 'day'))

    def test_recovered_card_clears_only_its_own_pending_issue(self):
        event = _fake_event('EVENT_BANNER_X', '活动X', 'https://cdn/x.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        with self.task._collect_issues() as issues, patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **self._list_nav()), patch.object(self.task, 'sleep'), \
                patch.object(self.task, '_find_event_row', side_effect=[row, row]), \
                patch.object(self.task, '_enter_and_probe', side_effect=[False, True]), \
                patch.object(self.task, '_recover_to_lobby', side_effect=[False, True, True]) as recover, \
                patch.object(self.task, '_report_result', wraps=self.task._report_result) as report:
            self.task._report_result('活动 Y', '未完成')
            self.task._report_result('剧情', '执行失败')
            self.assertTrue(self.task.try_step(self.task._process_event_list, name='活动列表处理', raise_on_fail=False))
        self.assertEqual([call(), call(), call()], recover.call_args_list)
        report.assert_has_calls([call('活动 X', '未完成'), call('活动 X', '已完成')])
        self.assertEqual({'活动 Y': '未完成', '剧情': '执行失败'}, issues)
        self.assertTrue(self.task.is_done(event_done_key('X')))

    def test_process_event_list_keeps_unmatched_event_pending(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **self._list_nav()), \
                patch.object(self.task, '_find_event_row', return_value=None), \
                patch.object(self.task, '_enter_and_probe', side_effect=AssertionError('未匹配不应进入')), \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._process_event_list()
        warn_mock.assert_called_once()
        self.assertIn('key1', warn_mock.call_args.args[0])
        self.assertFalse(self.task.is_done(event_done_key(event_identity('key1')), 'day'))

    def test_process_event_list_skips_done_event_in_same_day(self):
        done_event = _fake_event('done', '活动A', 'https://cdn/a.png')
        todo_event = _fake_event('todo', '活动B', 'https://cdn/b.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        self.task.mark_done(event_done_key(event_identity('done')), 'day')
        with patch.object(self.task, '_pending_events', return_value=[done_event, todo_event]), \
                patch.multiple(self.task, **self._list_nav()), \
                patch.object(self.task, '_find_event_row', side_effect=[row, None]) as find_mock, \
                patch.object(self.task, '_enter_and_probe', return_value=True) as probe_mock, \
                patch.object(self.task, '_recover_to_lobby', return_value=True):
            self.task._process_event_list()
        probe_mock.assert_called_once_with(row)
        self.assertEqual(todo_event, find_mock.call_args.args[0])
        self.assertTrue(self.task.is_done(event_done_key(event_identity('todo')), 'day'))

    def test_process_event_list_exposes_authoritative_identity_to_subflows(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        seen = {}

        def probe(box):
            seen['identity'] = self.task._event_identity
            seen['authoritative'] = self.task._identity_authoritative
            return True

        with patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **self._list_nav()), \
                patch.object(self.task, '_find_event_row', side_effect=[row, None]), \
                patch.object(self.task, '_enter_and_probe', side_effect=probe), \
                patch.object(self.task, '_recover_to_lobby', return_value=True):
            self.task._process_event_list()
        self.assertEqual(event_identity('key1'), seen['identity'])
        self.assertTrue(seen['authoritative'])
        self.assertIsNone(self.task._event_identity)
        self.assertFalse(self.task._identity_authoritative)

    def test_prune_identity_keys_drops_rotated_events(self):
        live = _fake_event('live', '新活动', 'https://cdn/live.png')
        self.task.mark_done(event_done_key(event_identity('live')), 'day')
        self.task.mark_done(event_done_key(event_identity('live'), 'shop'), 'day')
        self.task.config['_execution_states'] = {
            **self.task.config['_execution_states'],
            event_done_key('old'): '2020-01-01T05:00:00+09:00',
            event_done_key('old', 'checkin'): '2020-01-01T05:00:00+09:00',
        }
        self.task.mark_done('event', 'day')
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([live])):
            self.task._prune_identity_keys()
        states = self.task.config['_execution_states']
        self.assertIn(event_done_key(event_identity('live')), states)
        self.assertIn(event_done_key(event_identity('live'), 'shop'), states)
        self.assertNotIn(event_done_key(event_identity('old')), states)
        self.assertNotIn(event_done_key(event_identity('old'), 'checkin'), states)
        self.assertNotIn('event', states)

    def test_prune_identity_keys_noop_without_local_events(self):
        self.task.mark_done(event_done_key(event_identity('old')), 'day')
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([])):
            self.task._prune_identity_keys()
        self.assertIn(event_done_key(event_identity('old')), self.task.config['_execution_states'])

    def test_clear_done_all_clears_identity_key_family(self):
        self.task.mark_done(event_done_key(event_identity('live')), 'day')
        self.task.mark_done(event_done_key(event_identity('live'), 'shop'), 'day')
        self.task.mark_done('event', 'day')
        self.task.clear_done_all()
        states = self.task.config['_execution_states']
        self.assertFalse([key for key in states if key.startswith('event_') or key == 'event'])

    def test_resolve_takeover_identity_uses_form_to_pick_candidate(self):
        big = _fake_event('big', '大活动', 'https://cdn/big.png', event_type='FieldHubEvent')
        small = _fake_event('small', '小活动', 'https://cdn/small.png')
        with patch.object(self.task, '_pending_events', return_value=[big, small]), \
                patch.object(self.task, '_probe_event_form', return_value=(True, False)):
            self.assertEqual(event_identity('big'), self.task._resolve_takeover_identity())
        with patch.object(self.task, '_pending_events', return_value=[big, small]), \
                patch.object(self.task, '_probe_event_form', return_value=(False, True)):
            self.assertEqual(event_identity('small'), self.task._resolve_takeover_identity())
        with patch.object(self.task, '_pending_events', return_value=[big, small]), \
                patch.object(self.task, '_probe_event_form', return_value=(True, True)):
            self.assertIsNone(self.task._resolve_takeover_identity())
        with patch.object(self.task, '_pending_events', return_value=[]):
            self.assertIsNone(self.task._resolve_takeover_identity())

    def test_resolve_takeover_identity_requires_unique_candidate(self):
        first = _fake_event('a', '小活动A', 'https://cdn/a.png')
        second = _fake_event('b', '小活动B', 'https://cdn/b.png')
        with patch.object(self.task, '_pending_events', return_value=[first, second]), \
                patch.object(self.task, '_probe_event_form', return_value=(False, True)):
            self.assertIsNone(self.task._resolve_takeover_identity())

    def test_probe_event_form_uses_signin_and_bonus_entries(self):
        from src.tasks.event._const import _STORY_SUB_PATTERN
        with patch.object(self.task, '_probe_entry', return_value=True) as probe_mock, \
                patch.object(self.task, '_entry_box',
                             return_value=Box(1, 1, 1, 1, confidence=1, name='加成奖励妮姬')) as entry_mock:
            self.assertEqual((True, True), self.task._probe_event_form())
        probe_mock.assert_called_once_with('签到')
        self.assertEqual([_STORY_SUB_PATTERN], entry_mock.call_args.kwargs['patterns'])

    def test_takeover_event_runs_subflows_even_when_identity_already_done(self):
        self.task.mark_done(event_done_key(event_identity('key1')), 'day')
        with patch.object(self.task, '_ensure_event_menu') as menu_mock, \
                patch.object(self.task, '_resolve_takeover_identity', return_value=event_identity('key1')), \
                patch.object(self.task, '_run_event_subflows') as subflows_mock:
            self.task._takeover_event()
        menu_mock.assert_called_once()
        subflows_mock.assert_called_once()
        self.assertIsNone(self.task._event_identity)

    def test_takeover_event_does_not_record_inferred_identity(self):
        with patch.object(self.task, '_ensure_event_menu'), \
                patch.object(self.task, '_resolve_takeover_identity', return_value=event_identity('key1')), \
                patch.object(self.task, '_run_event_subflows') as subflows_mock:
            self.task._takeover_event()
        subflows_mock.assert_called_once()
        self.assertFalse(self.task.is_done(event_done_key(event_identity('key1')), 'day'))
        self.assertIsNone(self.task._event_identity)
        self.assertFalse(self.task._identity_authoritative)

    def test_takeover_event_runs_without_identity(self):
        with patch.object(self.task, '_ensure_event_menu'), \
                patch.object(self.task, '_resolve_takeover_identity', return_value=None), \
                patch.object(self.task, '_run_event_subflows') as subflows_mock:
            self.task._takeover_event()
        subflows_mock.assert_called_once()
        self.assertIsNone(self.task._event_identity)

    def test_takeover_event_tolerates_menu_navigation_failure(self):
        with patch.object(self.task, '_ensure_event_menu', side_effect=WaitFailedException('退不回菜单页')), \
                patch.object(self.task, '_resolve_takeover_identity', return_value=None), \
                patch.object(self.task, '_run_event_subflows') as subflows_mock, \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._takeover_event()
        subflows_mock.assert_called_once()
        warn_mock.assert_called_once()

    def test_probe_event_context_detects_sub_pages(self):
        with patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, 'is_screen', side_effect=lambda name: name == 'event_stage_page'):
            self.assertTrue(self.task._probe_event_context())
        with patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_detail_page_open', return_value=True):
            self.assertTrue(self.task._probe_event_context())
        with patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_detail_page_open', return_value=False):
            self.assertFalse(self.task._probe_event_context())

    def test_ensure_event_menu_returns_from_stage_page(self):
        with patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, '_detail_page_open', return_value=False), \
                patch.object(self.task, 'transition') as transition_mock:
            self.task._ensure_event_menu()
        assert_called_once_semantic(transition_mock, 'event_main', click=self.task._click_back_to_menu)

    def test_click_back_to_menu_uses_base_back_lookup(self):
        back = Box(26, 1342, 37, 35, confidence=1, name='common_back')
        with patch.object(self.task, '_find_back_button', return_value=back) as find_mock, \
                patch.object(self.task, 'click_box') as click_mock:
            self.task._click_back_to_menu()
        find_mock.assert_called_once()
        assert_called_once_semantic(click_mock, back)

    def test_click_back_to_menu_raises_without_button(self):
        with patch.object(self.task, '_find_back_button', return_value=None), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('无按钮不应点击')):
            self.assertRaises(WaitFailedException, self.task._click_back_to_menu)

    def test_ensure_event_menu_closes_detail_page_first(self):
        with patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_close_stage_detail') as close_mock, \
                patch.object(self.task, 'transition') as transition_mock:
            self.task._ensure_event_menu()
        close_mock.assert_called_once()
        transition_mock.assert_called_once()

    def test_ensure_event_menu_noop_when_on_menu(self):
        with patch.object(self.task, '_probe_event_main', return_value=True), \
                patch.object(self.task, '_probe_story_sub_page', return_value=False), \
                patch.object(self.task, 'transition', side_effect=AssertionError('已在菜单页不应导航')):
            self.task._ensure_event_menu()

    def test_ensure_event_menu_returns_twice_from_story_sub_page(self):
        with patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, '_detail_page_open', return_value=False), \
                patch.object(self.task, '_probe_story_sub_page', return_value=True), \
                patch.object(self.task, 'transition') as transition_mock:
            self.task._ensure_event_menu()
        self.assertEqual(2, transition_mock.call_count)
        assert_last_call_semantic(transition_mock, 'event_main', click=self.task._click_back_to_menu)

    def test_ensure_event_menu_leaves_story_sub_page_on_takeover(self):
        with patch.object(self.task, '_probe_event_main', return_value=True), \
                patch.object(self.task, '_detail_page_open', return_value=False), \
                patch.object(self.task, '_probe_story_sub_page', side_effect=[True, False]), \
                patch.object(self.task, 'transition') as transition_mock:
            self.task._ensure_event_menu()
        assert_called_once_semantic(transition_mock, 'event_main', click=self.task._click_back_to_menu)

    def test_probe_menu_entries_stops_at_first_hit(self):
        with patch.object(self.task, '_optional_box', side_effect=lambda name: name), \
                patch.object(self.task, 'ocr', side_effect=[[Box(1, 1, 2, 2, name='挑战')]]) as ocr:
            self.assertTrue(self.task._probe_menu_entries())
        self.assertEqual(1, ocr.call_count)
        self.assertEqual('box_event_menu_band', ocr.call_args.kwargs['box'])
        self.assertEqual(['挑战', '任务', '商店'], [p.pattern for p in ocr.call_args.kwargs['match']])

    def test_menu_probe_scans_each_region_once_and_does_not_reuse_previous_results(self):
        calls = []

        def ocr(box, match):
            calls.append((box, [p.pattern for p in match]))
            return [p for p in match if p.search('商店')] if box == 'box_event_menu_mission' else []

        with patch.object(self.task, '_optional_box', side_effect=lambda name: name), \
                patch.object(self.task, 'ocr', side_effect=ocr):
            self.assertFalse(self.task._probe_menu_entries())
        self.assertEqual([('box_event_menu_band', ['挑战', '任务', '商店']),
                          ('box_event_menu_band_small', ['挑战', '任务', '商店']),
                          ('box_event_menu_mission', ['任务'])], calls)
        with patch.object(self.task, '_optional_box', side_effect=[None, None, 'mission']), \
                patch.object(self.task, 'ocr', side_effect=[['任务']]) as fresh:
            self.assertTrue(self.task._probe_menu_entries())
        self.assertEqual('mission', fresh.call_args.kwargs['box'])
        self.assertEqual(['任务'], [p.pattern for p in fresh.call_args.kwargs['match']])

    def test_probe_story_sub_page_needs_sub_entry_without_menu(self):
        sub_entry = Box(60, 700, 30, 20, confidence=1, name='加成奖励妮姬')
        with patch.object(self.task, '_probe_event_main', return_value=True), \
                patch.object(self.task, '_probe_menu_entries', return_value=False), \
                patch.object(self.task, '_entry_box', return_value=sub_entry):
            self.assertTrue(self.task._probe_story_sub_page())
        with patch.object(self.task, '_probe_event_main', return_value=True), \
                patch.object(self.task, '_probe_menu_entries', return_value=True), \
                patch.object(self.task, '_entry_box', side_effect=AssertionError('菜单在不应探测剧情入口')):
            self.assertFalse(self.task._probe_story_sub_page())
        with patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, '_probe_menu_entries', side_effect=AssertionError('不在主页不应探测菜单')), \
                patch.object(self.task, '_entry_box', side_effect=AssertionError('不在主页不应探测入口')):
            self.assertFalse(self.task._probe_story_sub_page())

    def test_process_event_list_no_events(self):
        with patch.object(self.task, '_pending_events', return_value=[]), \
                patch.object(self.task, '_enter_event_list', side_effect=AssertionError('无活动不应进列表页')):
            self.task._process_event_list()

    def test_process_event_list_warns_when_event_never_matched(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **self._list_nav()), \
                patch.object(self.task, '_find_event_row', return_value=None), \
                patch.object(self.task, '_enter_and_probe', side_effect=AssertionError('未匹配不应进入')), \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._process_event_list()
        warn_mock.assert_called_once()
        self.assertIn('key1', warn_mock.call_args.args[0])

    def test_future_events_do_not_replace_active_or_undated_entries(self):
        now = int(time.time())
        current = replace(_fake_event('current', '当前', ''), start_time=now)
        fallback = _fake_event('unknown', '保底', '')
        events = [replace(current, key='future1', start_time=now + 100),
                  replace(current, key='future2', start_time=now + 200), fallback, current]
        with patch.object(time, 'time', return_value=now), \
                patch.object(event_calendar, 'load_snapshot', return_value=_snapshot(events)), \
                patch.object(event_calendar, 'refresh', side_effect=AssertionError('不应联网')):
            self.assertEqual([current, fallback], self.task._todo_events())
            self.task.mark_done(event_done_key('current'))
            self.task.mark_done(event_done_key('unknown'))
            self.assertTrue(self.task.is_completed())
            self.assertFalse(self.task._todo_events())

    def test_prune_keeps_unselected_windows_and_current_day_progress(self):
        now = int(time.time())
        events = [replace(_fake_event(key, key, ''), start_time=now + offset)
                  for key, offset in [('tomorrow', 86400), ('one', -60), ('two', -120), ('three', -180)]]
        keys = {event_done_key('tomorrow'), event_done_key('three', 'checkin')}
        self.task.config['_execution_states'] = dict.fromkeys(keys, '2020-01-01T05:00:00+09:00')
        self.task.mark_done(event_done_key('temporarily_missing', 'checkin'))
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot(events)):
            self.task._prune_identity_keys()
        self.assertTrue(keys.issubset(self.task.config['_execution_states']))
        self.assertTrue(self.task.is_done(event_done_key('temporarily_missing', 'checkin')))

    def test_pending_events_filters_expired(self):
        import time

        from src import event_calendar
        expired = _fake_event('old', '旧活动', 'https://cdn/old.png', end_time=1)
        unknown = _fake_event('unknown', '未知时间', 'https://cdn/unknown.png', end_time=0)
        now = int(time.time())
        snapshot = event_calendar.CalendarSnapshot(fetched_at=now, events=(expired, unknown), status={})
        with patch.object(event_calendar.time, 'time', return_value=now), \
                patch.object(event_calendar, 'load_snapshot', return_value=snapshot), \
                patch.object(event_calendar, 'refresh', side_effect=AssertionError('新鲜快照不应联网')):
            events = self.task._pending_events()
        self.assertEqual(['unknown'], [event.key for event in events])

    def test_pending_events_refreshes_when_snapshot_stale(self):
        from src import event_calendar
        new = _fake_event('new', '新活动', 'https://cdn/new.png', end_time=0)
        stale = event_calendar.CalendarSnapshot(fetched_at=1, events=(), status={})
        fresh = event_calendar.CalendarSnapshot(fetched_at=int(time.time()), events=(new,), status={})
        with patch.object(event_calendar, 'load_snapshot', return_value=stale), \
                patch.object(event_calendar, 'refresh', return_value=fresh) as refresh_mock:
            events = self.task._pending_events()
        refresh_mock.assert_called_once()
        self.assertEqual(['new'], [event.key for event in events])

    def test_pending_events_refreshes_when_snapshot_missing(self):
        from src import event_calendar
        new = _fake_event('new', '新活动', 'https://cdn/new.png', end_time=0)
        snapshot = event_calendar.CalendarSnapshot(fetched_at=1, events=(new,), status={})
        with patch.object(event_calendar, 'load_snapshot', return_value=None), \
                patch.object(event_calendar, 'refresh', return_value=snapshot) as refresh_mock:
            events = self.task._pending_events()
        refresh_mock.assert_called_once()
        self.assertEqual(['new'], [event.key for event in events])

    def test_process_event_list_matches_and_probes_events(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        with patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **self._list_nav()), \
                patch.object(self.task, '_find_event_row', side_effect=[row, None]), \
                patch.object(self.task, '_enter_and_probe') as probe_mock, \
                patch.object(self.task, '_recover_to_lobby', return_value=True):
            self.task._process_event_list()
        probe_mock.assert_called_once_with(row)

    def test_process_event_list_stops_when_list_hits_bottom(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        nav = self._list_nav()
        with patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **nav), \
                patch.object(self.task, '_find_event_row', return_value=None) as find_mock, \
                patch.object(self.task, '_enter_and_probe', side_effect=AssertionError('未匹配不应进入')):
            self.task._process_event_list()
        find_mock.assert_called_once()
        nav['_scroll_list_down'].assert_called_once_with(1)

    def test_process_event_list_scans_bottom_screen_matched_after_scroll(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        nav = self._list_nav(scroll_down=False)
        nav['_scroll_list_down'].side_effect = [True, False]
        with patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **nav), \
                patch.object(self.task, '_find_event_row', side_effect=[None, row]) as find_mock, \
                patch.object(self.task, '_enter_and_probe', return_value=True) as probe_mock, \
                patch.object(self.task, '_recover_to_lobby', return_value=True):
            self.task._process_event_list()
        self.assertEqual(2, find_mock.call_count)
        probe_mock.assert_called_once_with(row)
        self.assertTrue(self.task.is_done(event_done_key(event_identity('key1')), 'day'))

    def test_enter_and_probe_event_runs_subflows(self):
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', return_value=True), \
                patch.object(self.task, '_wait_menu_ready') as menu_ready_mock, \
                patch.object(self.task, '_run_event_subflows') as subflows_mock:
            self.assertTrue(self.task._enter_and_probe(row))
        assert_called_once_semantic(click_mock, row)
        menu_ready_mock.assert_called_once()
        subflows_mock.assert_called_once()

    def test_enter_and_probe_non_event_card_returns_to_lobby(self):
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', return_value=False), \
                patch.object(self.task, '_recover_to_lobby') as recover_mock, \
                patch.object(self.task, '_run_event_subflows', side_effect=AssertionError('非活动不应执行子流程')):
            self.assertFalse(self.task._enter_and_probe(row))
        recover_mock.assert_called_once()

    def test_enter_event_returns_true_and_waits_menu(self):
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', return_value=True), \
                patch.object(self.task, '_wait_menu_ready') as menu_ready_mock, \
                patch.object(self.task, '_run_event_subflows', side_effect=AssertionError('_enter_event 不应执行子流程')):
            self.assertTrue(self.task._enter_event(row))
        assert_called_once_semantic(click_mock, row)
        menu_ready_mock.assert_called_once()

    def test_enter_event_returns_false_without_confirmation(self):
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', return_value=False), \
                patch.object(self.task, '_wait_menu_ready', side_effect=AssertionError('未确认进入不应等菜单')):
            self.assertFalse(self.task._enter_event(row))

    def test_process_event_list_sets_current_event_context(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        seen = {}

        def probe(box):
            seen['key'] = self.task._current_event.key

        with patch.object(self.task, '_pending_events', return_value=[event]), \
                patch.multiple(self.task, **self._list_nav()), \
                patch.object(self.task, '_find_event_row', side_effect=[row, None]), \
                patch.object(self.task, '_enter_and_probe', side_effect=probe), \
                patch.object(self.task, '_recover_to_lobby', return_value=True):
            self.task._process_event_list()
        self.assertEqual('key1', seen['key'])
        self.assertIsNone(self.task._current_event)

    def test_nav_to_event_main_noop_when_already_on_menu(self):
        with patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, 'ensure_screen', side_effect=AssertionError('已在主页不应导航')), \
                patch.object(self.task, '_ensure_event_menu', side_effect=AssertionError('已在主页不应退回')):
            self.task._nav_to_event_main()

    def test_nav_to_event_main_returns_from_sub_page(self):
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_probe_event_context', return_value=True), \
                patch.object(self.task, '_ensure_event_menu') as menu_mock, \
                patch.object(self.task, 'ensure_screen', side_effect=AssertionError('子页面不应回大厅')):
            self.task._nav_to_event_main()
        menu_mock.assert_called_once()

    def test_nav_to_event_main_reenters_from_lobby(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        self.task._current_event = event
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_probe_event_context', return_value=False), \
                patch.object(self.task, 'ensure_screen') as lobby_mock, \
                patch.object(self.task, '_enter_event_list') as list_mock, \
                patch.object(self.task, '_locate_event_row', return_value=row) as locate_mock, \
                patch.object(self.task, '_enter_event', return_value=True) as enter_mock, \
                patch.object(self.task, '_run_event_subflows', side_effect=AssertionError('重入不应触发子流程')):
            self.task._nav_to_event_main()
        lobby_mock.assert_called_once_with('lobby')
        list_mock.assert_called_once()
        locate_mock.assert_called_once_with(event)
        enter_mock.assert_called_once_with(row)

    def test_nav_to_event_main_raises_without_context(self):
        self.task._current_event = None
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_probe_event_context', return_value=False), \
                patch.object(self.task, 'ensure_screen', side_effect=AssertionError('无上下文不应回大厅')):
            self.assertRaises(WaitFailedException, self.task._nav_to_event_main)

    def test_nav_to_event_main_raises_when_row_not_located(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        self.task._current_event = event
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_probe_event_context', return_value=False), \
                patch.object(self.task, 'ensure_screen'), \
                patch.object(self.task, '_enter_event_list'), \
                patch.object(self.task, '_locate_event_row', return_value=None), \
                patch.object(self.task, '_enter_event', side_effect=AssertionError('未定位不应进入')):
            self.assertRaises(WaitFailedException, self.task._nav_to_event_main)

    def test_nav_to_event_main_raises_when_enter_not_confirmed(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        self.task._current_event = event
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_probe_event_context', return_value=False), \
                patch.object(self.task, 'ensure_screen'), \
                patch.object(self.task, '_enter_event_list'), \
                patch.object(self.task, '_locate_event_row', return_value=Box(1, 1, 2, 2, confidence=1, name='row')), \
                patch.object(self.task, '_enter_event', return_value=False):
            self.assertRaises(WaitFailedException, self.task._nav_to_event_main)

    def test_locate_event_row_scrolls_until_found(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        row = Box(10, 10, 20, 20, confidence=1, name='row')
        with patch.object(self.task, '_scroll_list_to_top') as top_mock, \
                patch.object(self.task, '_scroll_list_down', return_value=True) as down_mock, \
                patch.object(self.task, '_find_event_row', side_effect=[None, row]) as find_mock:
            found = self.task._locate_event_row(event)
        self.assertEqual(row, found)
        top_mock.assert_called_once()
        self.assertEqual(1, down_mock.call_count)
        self.assertEqual(2, find_mock.call_count)

    def test_locate_event_row_returns_none_when_bottom(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with patch.object(self.task, '_scroll_list_to_top'), \
                patch.object(self.task, '_scroll_list_down', return_value=False), \
                patch.object(self.task, '_find_event_row', return_value=None):
            self.assertIsNone(self.task._locate_event_row(event))

    def test_run_event_subflows_small_event_scenario(self):
        self.enterContext(patch.object(self.task, '_probe_menu_entries', return_value=True))
        self.enterContext(patch.object(self.task, '_wait_outcome', side_effect=lambda probe, **kw: probe()))
        self.enterContext(patch.object(self.task, '_entry_locked_skip', return_value=False))
        def probe(label):
            return label in ('剧情', '挑战', '任务')

        with patch.object(self.task, '_probe_entry', side_effect=probe), \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_flow_checkin', side_effect=AssertionError('签到不应执行')) as checkin_mock, \
                patch.object(self.task, '_flow_story') as story_mock, \
                patch.object(self.task, '_flow_challenge') as challenge_mock, \
                patch.object(self.task, '_flow_mission') as mission_mock, \
                patch.object(self.task, '_flow_shop', side_effect=AssertionError('商店不应执行')):
            self.task._run_event_subflows()
        checkin_mock.assert_not_called()
        story_mock.assert_called_once()
        challenge_mock.assert_called_once()
        mission_mock.assert_called_once()

    def test_run_event_subflows_aborts_when_leaving_event_page(self):
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_probe_entry', side_effect=AssertionError('不在活动主页不应探测')) as probe_mock:
            self.task._run_event_subflows()
        probe_mock.assert_not_called()

    def test_failed_story_returns_from_stage_before_challenge(self):
        page = "event_main"
        steps = []

        def step(fn, **kwargs):
            nonlocal page
            steps.append(kwargs["name"])
            if kwargs["name"] == "剧情":
                page = "event_stage_page"
                return False
            self.assertEqual("event_main", page)
            return True

        def transition(screen, **kwargs):
            nonlocal page
            self.assertEqual("event_stage_page", page)
            self.assertEqual(self.task._click_back_to_menu, kwargs["click"])
            page = screen

        with patch.object(self.task, "_do_checkin"), patch.object(self.task, "_do_minigame"), \
                patch.object(self.task, "try_step", side_effect=step), \
                patch.object(self.task, "is_screen", side_effect=lambda screen: screen == page), \
                patch.object(self.task, "_probe_menu_entries", side_effect=lambda: page == "event_main"), \
                patch.object(self.task, "_probe_entry", return_value=True), \
                patch.object(self.task, "_entry_locked_skip", return_value=False), \
                patch.object(self.task, "_detail_page_open", return_value=False), \
                patch.object(self.task, "transition", side_effect=transition) as back, \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()), \
                patch.object(self.task, "_nav_to_event_main") as reenter:
            self.task._run_event_subflows()
        back.assert_called_once()
        reenter.assert_not_called()
        self.assertEqual(["剧情", "挑战", "任务"], steps)
        self.assertTrue(self.task._event_pending)

    def test_failed_story_aborts_if_menu_not_confirmed(self):
        with patch.object(self.task, "_do_checkin"), patch.object(self.task, "try_step", return_value=False), \
                patch.object(self.task, "is_screen", return_value=True), \
                patch.object(self.task, "_probe_entry", return_value=True), \
                patch.object(self.task, "_ensure_event_menu"), \
                patch.object(self.task, "_wait_outcome", return_value=None), \
                patch.object(self.task, "_do_challenge") as challenge:
            self.task._run_event_subflows()
        challenge.assert_not_called()
        self.assertTrue(self.task._event_pending)

    def test_story_lobby_reentry_requires_known_event(self):
        with patch.object(self.task, "_probe_event_context", return_value=False), \
                patch.object(self.task, "_current_event", None), \
                patch.object(self.task, "is_screen", side_effect=lambda screen: screen == "lobby"), \
                patch.object(self.task, "_nav_to_event_main") as nav, \
                patch.object(self.task, "_wait_outcome", return_value="menu"):
            self.assertFalse(self.task._resume_after_story(False))
            nav.assert_not_called()
            self.task._current_event = _fake_event("key1", "活动A", "https://cdn/x.png")
            self.assertTrue(self.task._resume_after_story(False))
            nav.assert_called_once()

    def test_run_event_subflows_large_event_scenario(self):
        self.enterContext(patch.object(self.task, '_probe_menu_entries', return_value=True))
        self.enterContext(patch.object(self.task, '_wait_outcome', side_effect=lambda probe, **kw: probe()))
        self.enterContext(patch.object(self.task, '_entry_locked_skip', return_value=False))
        def probe(label):
            return label in ('签到', '剧情', '挑战', '任务')

        with patch.object(self.task, '_probe_entry', side_effect=probe), \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_flow_checkin') as checkin_mock, \
                patch.object(self.task, '_flow_story') as story_mock, \
                patch.object(self.task, '_flow_challenge') as challenge_mock, \
                patch.object(self.task, '_flow_mission') as mission_mock, \
                patch.object(self.task, '_flow_shop', side_effect=AssertionError('商店默认关闭不应执行')):
            self.task._run_event_subflows()
        self.assertEqual(1, checkin_mock.call_count)
        self.assertEqual(1, story_mock.call_count)
        self.assertEqual(1, challenge_mock.call_count)
        self.assertEqual(1, mission_mock.call_count)

    def test_do_shop_skipped_when_disabled(self):
        self.task.config['商店'] = False
        with patch.object(self.task, '_probe_entry', side_effect=AssertionError('关闭时不应探测')), \
                patch.object(self.task, '_flow_shop', side_effect=AssertionError('关闭时不应执行')):
            self.task._do_shop()

    def test_do_checkin_skipped_when_probe_missing(self):
        self.task.config['签到'] = True
        with patch.object(self.task, '_probe_entry', return_value=False), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('探测不到不应执行')):
            self.task._do_checkin()

    def test_entry_locked_skip_detects_locked_entry(self):
        entry = Box(60, 10, 30, 10, confidence=1, name='挑战')
        with patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, '_entry_locked', return_value=True):
            self.assertTrue(self.task._entry_locked_skip('挑战'))
        with patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, '_entry_locked', return_value=False):
            self.assertFalse(self.task._entry_locked_skip('挑战'))
        with patch.object(self.task, '_entry_box', return_value=None), \
                patch.object(self.task, '_entry_locked', side_effect=AssertionError('定位不到不应判态')):
            self.assertFalse(self.task._entry_locked_skip('挑战'))

    def test_do_checkin_skips_locked_entry(self):
        self.task.config['签到'] = True
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, '_entry_locked_skip', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('锁定入口不应执行')):
            self.task._do_checkin()

    def test_do_challenge_skips_locked_entry(self):
        self.task.config['挑战'] = True
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, '_entry_locked_skip', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('锁定入口不应执行')):
            self.task._do_challenge()

    def test_do_mission_skips_locked_entry(self):
        self.task.config['任务'] = True
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, '_entry_locked_skip', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('锁定入口不应执行')):
            self.task._do_mission()

    def test_do_shop_skips_locked_entry(self):
        self.task.config['商店'] = True
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, '_entry_locked_skip', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('锁定入口不应执行')):
            self.task._do_shop()

    def _authoritative_identity(self, key):
        self.task._event_identity = event_identity(key)
        self.task._identity_authoritative = True

    def test_do_checkin_skips_when_identity_key_done(self):
        self.task.config['签到'] = True
        self._authoritative_identity('key1')
        self.task.mark_done(event_done_key(event_identity('key1'), 'checkin'), 'day')
        with patch.object(self.task, '_probe_entry', side_effect=AssertionError('已完成不应探测')), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('已完成不应执行')):
            self.task._do_checkin()

    def test_do_checkin_marks_identity_key_after_success(self):
        self.enterContext(patch.object(self.task, '_entry_locked_skip', return_value=False))
        self.task.config['签到'] = True
        self._authoritative_identity('key1')
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, 'try_step', return_value=True):
            self.task._do_checkin()
        self.assertTrue(self.task.is_done(event_done_key(event_identity('key1'), 'checkin'), 'day'))

    def test_do_checkin_does_not_mark_when_flow_fails(self):
        self.enterContext(patch.object(self.task, '_entry_locked_skip', return_value=False))
        self.task.config['签到'] = True
        self._authoritative_identity('key1')
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, 'try_step', return_value=False):
            self.task._do_checkin()
        self.assertFalse(self.task.is_done(event_done_key(event_identity('key1'), 'checkin'), 'day'))

    def test_do_shop_skips_when_identity_key_done(self):
        self.task.config['商店'] = True
        self._authoritative_identity('key1')
        self.task.mark_done(event_done_key(event_identity('key1'), 'shop'), 'day')
        with patch.object(self.task, '_probe_entry', side_effect=AssertionError('已完成不应探测')), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('已完成不应执行')):
            self.task._do_shop()

    def test_unsupported_shop_does_not_mark_done(self):
        self.enterContext(patch.object(self.task, '_entry_locked_skip', return_value=False))
        self.task.config['商店'] = True
        self._authoritative_identity('key1')
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, 'try_step', return_value=True):
            self.task._do_shop()
        self.assertFalse(self.task.is_done(event_done_key(event_identity('key1'), 'shop'), 'day'))

    def test_subflow_keys_isolated_per_event(self):
        self._authoritative_identity('a')
        self.task._mark_subflow_done('签到')
        self.assertTrue(self.task._subflow_completed('签到'))
        self.task._event_identity = event_identity('b')
        self.assertFalse(self.task._subflow_completed('签到'))

    def test_subflow_completed_false_without_identity(self):
        self.task.mark_done(event_done_key(event_identity('key1'), 'checkin'), 'day')
        self.task._event_identity = None
        self.assertFalse(self.task._subflow_completed('签到'))

    def test_subflow_mark_skipped_for_inferred_identity(self):
        self.task.config['签到'] = True
        self.task._event_identity = event_identity('key1')
        self.task._identity_authoritative = False
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, '_entry_locked_skip', return_value=False), \
                patch.object(self.task, 'try_step', return_value=True) as step:
            self.task._do_checkin()
        step.assert_called_once()
        self.assertFalse(self.task.is_done(event_done_key(event_identity('key1'), 'checkin'), 'day'))

    def test_subflow_key_none_when_flow_not_identity_scoped(self):
        self._authoritative_identity('key1')
        self.assertIsNone(self.task._subflow_key('挑战'))
        self.assertEqual(event_done_key(event_identity('key1'), 'shop'), self.task._subflow_key('商店'))

    def _claim_all_box(self):
        return Box(1150, 1250, 260, 60, confidence=1, name='全部领取')

    def test_find_claim_all_scans_panel_region(self):
        hit = self._claim_all_box()
        with patch.object(self.task, 'box_of_screen', return_value=Box(0, 0, 10, 10, confidence=1, name='area')), \
                patch.object(self.task, 'ocr', return_value=[hit]) as ocr_mock:
            found = self.task._find_claim_all()
        self.assertEqual(hit, found)
        ocr_mock.assert_called_once()
        from src.tasks.event._const import _CLAIM_ALL_TEXT
        self.assertEqual([_CLAIM_ALL_TEXT], ocr_mock.call_args.kwargs['match'])

    def test_find_claim_all_returns_none_without_hit(self):
        with patch.object(self.task, 'box_of_screen', return_value=Box(0, 0, 10, 10, confidence=1, name='area')), \
                patch.object(self.task, 'ocr', return_value=[]):
            self.assertIsNone(self.task._find_claim_all())

    def test_claim_button_box_pads_text_box(self):
        from src.tasks.event._const import _CLAIM_ALL_PAD
        text = Box(1000, 1200, 200, 50, confidence=1, name='全部领取')
        padded = self.task._claim_button_box(text)
        self.assertLess(padded.x, text.x)
        self.assertLess(padded.y, text.y)
        self.assertGreater(padded.width, text.width)
        self.assertGreater(padded.height, text.height)
        self.assertAlmostEqual(text.width * _CLAIM_ALL_PAD[0], text.x - padded.x)

    def test_flow_checkin_claims_then_returns_to_menu(self):
        entry = Box(60, 10, 30, 10, confidence=1, name='签到印章')
        claim = self._claim_all_box()

        def run_condition(condition, time_out=None, settle_time=0, **kwargs):
            return condition()

        with patch.object(self.task, '_nav_to_event_main') as nav_mock, \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', side_effect=run_condition) as wait_mock, \
                patch.object(self.task, 'is_screen', return_value=False) as screen_mock, \
                patch.object(self.task, '_find_claim_all', return_value=claim), \
                patch.object(self.task, 'is_feature_enabled', return_value=True) as enabled_mock, \
                patch.object(self.task, 'close_overlay') as overlay_mock, \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_checkin()
        nav_mock.assert_called_once()
        self.assertEqual(2, wait_mock.call_count)
        screen_mock.assert_called_once_with('event_main')
        assert_any_call_semantic(click_mock, entry)
        assert_any_call_semantic(click_mock, claim)
        enabled_mock.assert_called_once()
        overlay_mock.assert_called_once()
        back_mock.assert_called_once()

    def test_checkin_without_overlay_requires_disabled_button(self):
        claim = self._claim_all_box()
        for after, expected in ((None, False), (True, False), (False, True)):
            with self.subTest(after=after), patch.object(self.task, 'wait_until', return_value=claim), \
                    patch.object(self.task, '_find_claim_all', return_value=None if after is None else claim), \
                    patch.object(self.task, 'is_feature_enabled', side_effect=[True, after]), \
                    patch.object(self.task, 'click_box') as click, \
                    patch.object(self.task, 'close_overlay', return_value=False):
                self.assertEqual(expected, self.task._claim_checkin_rewards())
                click.assert_called_once_with(claim, after_sleep=1)

    def test_flow_checkin_skips_claim_when_button_disabled(self):
        entry = Box(60, 10, 30, 10, confidence=1, name='签到印章')
        claim = self._claim_all_box()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', side_effect=[True, claim]), \
                patch.object(self.task, 'is_feature_enabled', return_value=False), \
                patch.object(self.task, 'close_overlay', side_effect=AssertionError('无可领不应清遮罩')), \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_checkin()
        self.assertNotIn(claim, [call.args[0] for call in click_mock.call_args_list])
        back_mock.assert_called_once()

    def test_flow_checkin_menu_still_present_returns(self):
        from src.tasks.event._const import _SD_ARRIVE_TIMEOUT
        entry = Box(60, 10, 30, 10, confidence=1, name='签到印章')
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', return_value=False) as wait_mock, \
                patch.object(self.task, 'log_warning') as warn_mock, \
                patch.object(self.task, 'is_feature_enabled', side_effect=AssertionError('未切页不应判态')), \
                patch.object(self.task, 'close_overlay', side_effect=AssertionError('未切页不应清遮罩')), \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_checkin()
        self.assertEqual(_SD_ARRIVE_TIMEOUT, wait_mock.call_args.kwargs['time_out'])
        warn_mock.assert_called_once()
        back_mock.assert_called_once()

    def test_flow_checkin_page_switched_but_claim_not_found(self):
        entry = Box(60, 10, 30, 10, confidence=1, name='签到印章')

        def run_condition(condition, time_out=None, settle_time=0, **kwargs):
            return condition()

        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', side_effect=run_condition) as wait_mock, \
                patch.object(self.task, 'is_screen', return_value=False) as screen_mock, \
                patch.object(self.task, '_find_claim_all', return_value=None), \
                patch.object(self.task, 'log_warning') as warn_mock, \
                patch.object(self.task, 'is_feature_enabled', side_effect=AssertionError('无全部领取不应判态')), \
                patch.object(self.task, 'close_overlay', side_effect=AssertionError('无全部领取不应清遮罩')), \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_checkin()
        self.assertEqual(2, wait_mock.call_count)
        screen_mock.assert_called_once_with('event_main')
        warn_mock.assert_called_once()
        back_mock.assert_called_once()

    def test_flow_checkin_missing_entry_raises(self):
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=None), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('入口缺失不应点击')):
            self.assertRaises(WaitFailedException, self.task._flow_checkin)

    def _mission_entry(self):
        return Box(2418, 248, 141, 142, confidence=1, name='任务')

    def _mission_subtitle(self):
        return Box(942, 314, 221, 64, confidence=1, name='CHALLENGE')

    def _mission_tab(self, x=1035):
        return Box(x, 292, 44, 44, confidence=1, name='event_mission_tab')

    def test_entry_regions_scans_extra_box_before_menu_bands(self):
        extra = Box(2418, 248, 141, 142, confidence=1, name='box_event_menu_mission')
        menu = Box(0, 0, 10, 10, confidence=1, name='menu')
        with patch.object(self.task, '_optional_box', return_value=extra) as box_mock, \
                patch.object(self.task, '_menu_boxes', return_value=[menu]):
            regions = self.task._entry_regions('任务')
        self.assertEqual([(extra, True), (menu, False)], regions)
        box_mock.assert_called_once_with('box_event_menu_mission')

    def test_entry_regions_without_extra_falls_back_to_menu_bands(self):
        menu = Box(0, 0, 10, 10, confidence=1, name='menu')
        with patch.object(self.task, '_optional_box', side_effect=AssertionError('无专属区不应解析')), \
                patch.object(self.task, '_menu_boxes', return_value=[menu]):
            self.assertEqual([(menu, False)], self.task._entry_regions('签到'))

    def test_probe_mission_scans_extra_region(self):
        entry = self._mission_entry()
        with patch.object(self.task, '_optional_box', return_value=entry), \
                patch.object(self.task, '_menu_boxes', return_value=[]), \
                patch.object(self.task, 'ocr', return_value=[entry]) as ocr_mock:
            self.assertTrue(self.task._probe_entry('任务'))
        self.assertEqual(entry, ocr_mock.call_args.kwargs['box'])

    def test_find_mission_subtitle_uses_region_and_keyword(self):
        from src.tasks.event._const import _MISSION_SUBTITLE_BOX, _MISSION_SUBTITLE_TEXT
        hit = self._mission_subtitle()
        region = Box(900, 300, 400, 100, confidence=1, name=_MISSION_SUBTITLE_BOX)
        with patch.object(self.task, '_optional_box', return_value=region) as box_mock, \
                patch.object(self.task, 'ocr', return_value=[hit]) as ocr_mock:
            found = self.task._find_mission_subtitle()
        self.assertEqual(hit, found)
        box_mock.assert_called_once_with(_MISSION_SUBTITLE_BOX)
        self.assertEqual(region, ocr_mock.call_args.kwargs['box'])
        self.assertEqual([_MISSION_SUBTITLE_TEXT], ocr_mock.call_args.kwargs['match'])

    def test_find_mission_subtitle_returns_none_without_region(self):
        with patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, 'ocr', side_effect=AssertionError('区域缺失不应 OCR')):
            self.assertIsNone(self.task._find_mission_subtitle())

    def test_flow_mission_claims_then_closes_by_blank(self):
        entry = self._mission_entry()
        with patch.object(self.task, '_nav_to_event_main') as nav_mock, \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', return_value=True) as wait_mock, \
                patch.object(self.task, '_claim_mission_pages') as pages_mock, \
                patch.object(self.task, 'close_popup_by_blank', return_value=True) as blank_mock:
            self.task._flow_mission()
        nav_mock.assert_called_once()
        assert_any_call_semantic(click_mock, entry)
        from src.tasks.event._const import _MISSION_READY_TIMEOUT
        self.assertEqual(_MISSION_READY_TIMEOUT, wait_mock.call_args.kwargs['time_out'])
        pages_mock.assert_called_once()
        blank_mock.assert_called_once()

    def test_mission_popup_ready_prefers_tabs_then_falls_back_to_subtitle(self):
        tabs = {'daily': self._mission_tab(1035), 'challenge': self._mission_tab(1395)}
        with patch.object(self.task, '_mission_tabs', return_value=tabs), \
                patch.object(self.task, '_find_mission_subtitle', side_effect=AssertionError('有栏目无需认副标题')):
            self.assertTrue(self.task._mission_popup_ready())
        with patch.object(self.task, '_mission_tabs', return_value=None), \
                patch.object(self.task, '_find_mission_subtitle', return_value=self._mission_subtitle()):
            self.assertTrue(self.task._mission_popup_ready())
        with patch.object(self.task, '_mission_tabs', return_value=None), \
                patch.object(self.task, '_find_mission_subtitle', return_value=None):
            self.assertFalse(self.task._mission_popup_ready())

    def test_mission_tabs_locates_both_features_in_region(self):
        from src.tasks.event._const import _MISSION_ICON_BOX
        daily = self._mission_tab(1035)
        challenge = self._mission_tab(1395)
        region = Box(927, 277, 707, 72, confidence=1, name=_MISSION_ICON_BOX)
        with patch.object(self.task, '_optional_box', return_value=region) as box_mock, \
                patch.object(self.task, 'find_feature', side_effect=[[daily], [challenge]]) as feature_mock:
            tabs = self.task._mission_tabs()
        box_mock.assert_called_once_with(_MISSION_ICON_BOX)
        self.assertEqual({'daily': daily, 'challenge': challenge}, tabs)
        self.assertEqual('event_mission_daily', feature_mock.call_args_list[0].args[0])
        self.assertEqual('event_mission_challenge', feature_mock.call_args_list[1].args[0])
        self.assertEqual(region, feature_mock.call_args_list[0].kwargs['box'])

    def test_mission_tabs_falls_back_to_tab_text_when_feature_missing(self):
        daily = self._mission_tab(1035)
        challenge = self._mission_tab(1395)
        region = Box(927, 277, 707, 72, confidence=1, name='box_event_mission_icon')
        with patch.object(self.task, '_optional_box', return_value=region), \
                patch.object(self.task, 'find_feature', return_value=[]), \
                patch.object(self.task, 'ocr', side_effect=[[daily], [challenge]]) as ocr_mock:
            tabs = self.task._mission_tabs()
        self.assertEqual({'daily': daily, 'challenge': challenge}, tabs)
        from src.tasks.event._const import _MISSION_TABS
        self.assertEqual([_MISSION_TABS[0][2]], ocr_mock.call_args_list[0].kwargs['match'])
        self.assertEqual([_MISSION_TABS[1][2]], ocr_mock.call_args_list[1].kwargs['match'])

    def test_mission_tabs_returns_none_without_region(self):
        with patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, 'find_feature', side_effect=AssertionError('区域缺失不应匹配特征')):
            self.assertIsNone(self.task._mission_tabs())

    def test_mission_tabs_returns_none_when_one_tab_missing(self):
        daily = self._mission_tab(1035)
        region = Box(927, 277, 707, 72, confidence=1, name='box_event_mission_icon')
        with patch.object(self.task, '_optional_box', return_value=region), \
                patch.object(self.task, 'find_feature', return_value=[]), \
                patch.object(self.task, 'ocr', side_effect=[[daily], []]):
            self.assertIsNone(self.task._mission_tabs())

    def test_mission_subtitle_text_joins_region_text(self):
        from src.tasks.event._const import _MISSION_DAILY_SUBTITLE_BOX
        region = Box(943, 365, 262, 77, confidence=1, name=_MISSION_DAILY_SUBTITLE_BOX)
        texts = [Box(0, 0, 1, 1, confidence=1, name='DAILY '), Box(0, 0, 1, 1, confidence=1, name='MISSION')]
        with patch.object(self.task, '_optional_box', return_value=region) as box_mock, \
                patch.object(self.task, 'ocr', return_value=texts) as ocr_mock:
            text = self.task._mission_subtitle_text()
        box_mock.assert_called_once_with(_MISSION_DAILY_SUBTITLE_BOX)
        self.assertEqual(region, ocr_mock.call_args.kwargs['box'])
        self.assertEqual('DAILY MISSION', text)

    def test_mission_subtitle_text_returns_none_without_region_or_text(self):
        with patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, 'ocr', side_effect=AssertionError('区域缺失不应 OCR')):
            self.assertIsNone(self.task._mission_subtitle_text())
        with patch.object(self.task, '_optional_box', return_value=Box(0, 0, 1, 1, confidence=1)), \
                patch.object(self.task, 'ocr', return_value=[]):
            self.assertIsNone(self.task._mission_subtitle_text())

    def test_switch_mission_tab_clicks_and_confirms_state_change(self):
        tab = self._mission_tab(1395)

        def run_condition(condition, **kwargs):
            return condition()

        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', side_effect=run_condition), \
                patch.object(self.task, '_mission_subtitle_text', return_value='CHALLENGE') as text_mock:
            state = self.task._switch_mission_tab(tab, 'DAILY MISSION')
        assert_called_once_semantic(click_mock, tab)
        self.assertEqual('CHALLENGE', state)
        text_mock.assert_called_once()

    def test_switch_mission_tab_returns_none_when_state_unchanged(self):
        tab = self._mission_tab(1035)
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', return_value=False), \
                patch.object(self.task, '_mission_subtitle_text', return_value='DAILY MISSION') as text_mock:
            self.assertIsNone(self.task._switch_mission_tab(tab, 'DAILY MISSION'))
        text_mock.assert_not_called()

    def test_claim_mission_pages_switches_challenge_then_daily(self):
        tabs = {'daily': self._mission_tab(1035), 'challenge': self._mission_tab(1395)}
        manager = MagicMock()
        with patch.object(self.task, '_mission_tabs', return_value=tabs) as tabs_mock, \
                patch.object(self.task, '_mission_subtitle_text', return_value='DAILY MISSION') as text_mock, \
                patch.object(self.task, '_switch_mission_tab', side_effect=['CHALLENGE', 'DAILY MISSION']) as switch_mock, \
                patch.object(self.task, '_claim_mission_rewards') as claim_mock:
            manager.attach_mock(switch_mock, 'switch')
            manager.attach_mock(claim_mock, 'claim')
            self.task._claim_mission_pages()
        self.assertEqual([call("challenge"), call("daily")], claim_mock.call_args_list)
        tabs_mock.assert_called_once()
        text_mock.assert_called_once()
        self.assertEqual([call(tabs['challenge'], 'DAILY MISSION'), call(tabs['daily'], 'CHALLENGE')],
                         switch_mock.call_args_list)
        self.assertEqual(['switch', 'claim', 'switch', 'claim'],
                         [mock_call[0] for mock_call in manager.mock_calls])

    def test_claim_mission_pages_claims_single_page_without_tabs(self):
        with patch.object(self.task, '_mission_tabs', return_value=None), \
                patch.object(self.task, '_switch_mission_tab', side_effect=AssertionError('无栏目不应切换')), \
                patch.object(self.task, '_claim_mission_rewards') as claim_mock:
            self.task._claim_mission_pages()
        claim_mock.assert_called_once()

    def test_claim_mission_pages_claims_current_when_subtitle_missing(self):
        tabs = {'daily': self._mission_tab(1035), 'challenge': self._mission_tab(1395)}
        with patch.object(self.task, '_mission_tabs', return_value=tabs), \
                patch.object(self.task, '_mission_subtitle_text', return_value=None), \
                patch.object(self.task, '_switch_mission_tab', side_effect=AssertionError('状态未知不应切换')), \
                patch.object(self.task, '_claim_mission_rewards') as claim_mock, \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._claim_mission_pages()
        claim_mock.assert_called_once()
        warn_mock.assert_called_once()

    def test_claim_mission_pages_claims_current_when_challenge_switch_fails(self):
        tabs = {'daily': self._mission_tab(1035), 'challenge': self._mission_tab(1395)}
        with patch.object(self.task, '_mission_tabs', return_value=tabs), \
                patch.object(self.task, '_mission_subtitle_text', return_value='DAILY MISSION'), \
                patch.object(self.task, '_switch_mission_tab', return_value=None) as switch_mock, \
                patch.object(self.task, '_claim_mission_rewards') as claim_mock, \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._claim_mission_pages()
        switch_mock.assert_called_once_with(tabs['challenge'], 'DAILY MISSION')
        claim_mock.assert_called_once()
        warn_mock.assert_called_once()

    def test_claim_mission_pages_stops_when_switch_back_fails(self):
        tabs = {'daily': self._mission_tab(1035), 'challenge': self._mission_tab(1395)}
        with patch.object(self.task, '_mission_tabs', return_value=tabs), \
                patch.object(self.task, '_mission_subtitle_text', return_value='DAILY MISSION'), \
                patch.object(self.task, '_switch_mission_tab', side_effect=['CHALLENGE', None]), \
                patch.object(self.task, '_claim_mission_rewards') as claim_mock, \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._claim_mission_pages()
        claim_mock.assert_called_once()
        warn_mock.assert_called_once()

    def test_flow_mission_blank_close_verify_checks_menu_screen(self):
        entry = self._mission_entry()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', return_value=True), \
                patch.object(self.task, '_claim_mission_pages'), \
                patch.object(self.task, 'close_popup_by_blank', return_value=True) as blank_mock, \
                patch.object(self.task, 'is_screen', return_value=True) as screen_mock:
            self.task._flow_mission()
            verify = blank_mock.call_args.args[0]
            self.assertTrue(verify())
        screen_mock.assert_called_once_with('event_main')

    def test_flow_mission_popup_not_shown_skips_claim(self):
        entry = self._mission_entry()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', return_value=False), \
                patch.object(self.task, 'log_warning') as warn_mock, \
                patch.object(self.task, '_claim_mission_pages', side_effect=AssertionError('弹窗未开不应领取')), \
                patch.object(self.task, 'close_popup_by_blank', side_effect=AssertionError('弹窗未开不需关闭')):
            self.task._flow_mission()
        warn_mock.assert_called_once()

    def test_flow_mission_missing_entry_raises(self):
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=None), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('入口缺失不应点击')):
            self.assertRaises(WaitFailedException, self.task._flow_mission)

    def test_flow_mission_warns_when_blank_close_fails(self):
        entry = self._mission_entry()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', return_value=True), \
                patch.object(self.task, '_claim_mission_pages'), \
                patch.object(self.task, 'close_popup_by_blank', return_value=False), \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._flow_mission()
        warn_mock.assert_called_once()

    def test_claim_mission_rewards_returns_when_button_disabled(self):
        self.enterContext(patch.object(self.task, '_mission_feedback', return_value=('active', None)))
        claim = self._claim_all_box()
        with patch.object(self.task, '_find_claim_all', return_value=claim), \
                patch.object(self.task, 'is_feature_enabled', return_value=False), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('灰白不应点击')), \
                patch.object(self.task, 'wait_until', side_effect=AssertionError('灰白不应推进领取节奏')):
            self.task._claim_mission_rewards()

    def test_claim_mission_rewards_stops_when_claim_text_missing(self):
        self.enterContext(patch.object(self.task, '_mission_feedback', return_value=('active', None)))
        with patch.object(self.task, '_find_claim_all', return_value=None), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('未识别到按钮不应点击')), \
                patch.object(self.task, 'wait_until', side_effect=AssertionError('未识别到按钮不应推进领取节奏')), \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._claim_mission_rewards()
        warn_mock.assert_called_once()

    def test_claim_mission_rewards_paces_on_second_stage_ready(self):
        self.enterContext(patch.object(self.task, '_mission_feedback', return_value=('active', None)))
        claim = self._claim_all_box()
        with patch.object(self.task, '_find_claim_all', return_value=claim), \
                patch.object(self.task, 'is_feature_enabled', side_effect=[True, False]), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', return_value=True) as wait_mock:
            self.task._claim_mission_rewards()
        self.assertEqual(1, click_mock.call_count)
        wait_mock.assert_called_once()
        args, kwargs = wait_mock.call_args
        self.assertEqual('_claim_all_claimable', args[0].__func__.__name__)
        from src.tasks.event._const import _MISSION_CLAIM_SETTLE, _MISSION_CLAIM_SETTLE_TIMEOUT
        self.assertEqual(_MISSION_CLAIM_SETTLE_TIMEOUT, kwargs['time_out'])
        self.assertEqual(_MISSION_CLAIM_SETTLE, kwargs['settle_time'])
        self.assertFalse(kwargs['raise_if_not_found'])
        self.assertTrue(callable(kwargs['pre_action']))

    def test_claim_mission_rewards_continues_when_second_stage_late(self):
        self.enterContext(patch.object(self.task, '_mission_feedback', return_value=('active', None)))
        claim = self._claim_all_box()
        with patch.object(self.task, '_find_claim_all', return_value=claim), \
                patch.object(self.task, 'is_feature_enabled', side_effect=[True, False]), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', return_value=False) as wait_mock:
            self.task._claim_mission_rewards()
        self.assertEqual(1, click_mock.call_count)
        wait_mock.assert_called_once()

    def test_claim_mission_rewards_hits_click_limit(self):
        self.enterContext(patch.object(self.task, '_mission_feedback', return_value=('active', None)))
        from src.tasks.event._const import _MISSION_CLAIM_MAX_CLICKS
        claim = self._claim_all_box()
        with patch.object(self.task, '_find_claim_all', return_value=claim), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', return_value=True) as wait_mock, \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._claim_mission_rewards()
        self.assertEqual(_MISSION_CLAIM_MAX_CLICKS, click_mock.call_count)
        self.assertEqual(_MISSION_CLAIM_MAX_CLICKS, wait_mock.call_count)
        warn_mock.assert_called_once()

    def test_close_claim_overlay_tolerates_missing_mask(self):
        with patch.object(self.task, 'close_overlay') as overlay_mock:
            self.task._close_claim_overlay()
        kwargs = overlay_mock.call_args.kwargs
        self.assertIs(False, kwargs['require_click'])
        patterns = kwargs['keywords']
        self.assertTrue(any(p.search('点击领取奖励') for p in patterns))

    def test_other_claim_all_panel_present_follows_mission_popup(self):
        with patch.object(self.task, '_mission_popup_ready', return_value=True) as ready_mock:
            self.assertTrue(self.task._other_claim_all_panel_present())
        ready_mock.assert_called_once()
        with patch.object(self.task, '_mission_popup_ready', return_value=False):
            self.assertFalse(self.task._other_claim_all_panel_present())

    def _challenge_entry(self):
        return Box(60, 10, 30, 10, confidence=1, name='挑战')

    def _challenge_stage(self, y=985, x=1600):
        return Box(x, y, 25, 42, confidence=1, name='event_challenge_stage')

    def _challenge_stage_click(self, stage):
        return Box(stage.x - 200, stage.y, stage.width, stage.height, confidence=1, name='event_challenge_stage')

    def _challenge_quick_box(self):
        return Box(1343, 1223, 34, 30, confidence=1, name='box_stage_detail_quick_battle')

    def _challenge_battle_box(self):
        return Box(1344, 1344, 37, 33, confidence=1, name='box_stage_detail_battle')

    def test_flow_challenge_enters_and_returns_to_menu_when_no_stage(self):
        entry = self._challenge_entry()
        with patch.object(self.task, '_nav_to_event_main') as nav_mock, \
                patch.object(self.task, '_entry_box', return_value=entry) as entry_mock, \
                patch.object(self.task, 'transition') as transition_mock, \
                patch.object(self.task, '_wait_challenge_nodes'), \
                patch.object(self.task, '_find_available_challenge_stage', return_value=None), \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_challenge()
        nav_mock.assert_called_once()
        entry_mock.assert_called_once_with('挑战')
        assert_called_once_semantic(transition_mock, 'event_challenge_page', box=entry)
        back_mock.assert_called_once()

    def test_flow_challenge_raises_when_page_not_reached(self):
        entry = self._challenge_entry()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'transition', side_effect=WaitFailedException('进入挑战页失败')), \
                patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_ensure_event_menu', side_effect=AssertionError('未进入不应收尾')):
            self.assertRaises(WaitFailedException, self.task._flow_challenge)

    def test_flow_challenge_skips_inert_entry_without_retry(self):
        entry = self._challenge_entry()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'transition', side_effect=WaitFailedException('点不动')), \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, '_wait_challenge_nodes', side_effect=AssertionError('无效入口不应继续选关')), \
                patch.object(self.task, '_ensure_event_menu', side_effect=AssertionError('已在菜单页无需收尾')):
            self.task._flow_challenge()

    def test_flow_challenge_missing_entry_raises(self):
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=None), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('入口缺失不应点击')):
            self.assertRaises(WaitFailedException, self.task._flow_challenge)

    def test_flow_challenge_quick_battle_available_runs_quick_then_returns(self):
        entry, stage = self._challenge_entry(), self._challenge_stage()
        quick, click = self._challenge_quick_box(), self._challenge_stage_click(stage)
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'transition'), \
                patch.object(self.task, '_wait_challenge_nodes'), \
                patch.object(self.task, '_find_available_challenge_stage', return_value=stage), \
                patch.object(self.task, '_challenge_click_box', return_value=click), \
                patch.object(self.task, 'wait_feature', return_value=True), \
                patch.object(self.task, '_optional_box', return_value=quick), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, '_run_quick_battle') as quick_mock, \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_close_stage_detail') as close_mock, \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_challenge()
        assert_any_call_semantic(click_mock, click)
        quick_mock.assert_called_once()
        self.assertEqual(quick, quick_mock.call_args.args[0])
        close_mock.assert_called_once_with(to_screen='event_challenge_page')
        back_mock.assert_called_once()

    def test_flow_challenge_normal_battle_when_quick_disabled(self):
        entry, stage = self._challenge_entry(), self._challenge_stage()
        quick, battle = self._challenge_quick_box(), self._challenge_battle_box()
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'transition'), \
                patch.object(self.task, '_wait_challenge_nodes'), \
                patch.object(self.task, '_find_available_challenge_stage', return_value=stage), \
                patch.object(self.task, 'wait_feature', return_value=True), \
                patch.object(self.task, '_optional_box', side_effect=lambda name: {'box_stage_detail_quick_battle': quick,
                                                                                    'box_stage_detail_battle': battle}.get(name)), \
                patch.object(self.task, 'is_feature_enabled', side_effect=lambda box: box is battle), \
                patch.object(self.task, '_run_quick_battle', side_effect=AssertionError('快速灰白不应走快速战斗')), \
                patch.object(self.task, '_skip_story_if_present') as skip_mock, \
                patch.object(self.task, 'wait_battle_finish', return_value=('success', confirm)) as battle_wait, \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_close_stage_detail') as close_mock, \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_challenge()
        assert_any_call_semantic(click_mock, battle)
        skip_mock.assert_called_once()
        battle_wait.assert_called_once()
        assert_any_call_semantic(click_mock, confirm)
        close_mock.assert_called_once_with(to_screen='event_challenge_page')
        back_mock.assert_called_once()

    def test_flow_challenge_both_disabled_closes_detail_and_returns(self):
        entry, stage = self._challenge_entry(), self._challenge_stage()
        quick, battle = self._challenge_quick_box(), self._challenge_battle_box()
        click = self._challenge_stage_click(stage)
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'transition'), \
                patch.object(self.task, '_wait_challenge_nodes'), \
                patch.object(self.task, '_find_available_challenge_stage', return_value=stage), \
                patch.object(self.task, '_challenge_click_box', return_value=click), \
                patch.object(self.task, 'wait_feature', return_value=True), \
                patch.object(self.task, '_optional_box', side_effect=lambda name: {'box_stage_detail_quick_battle': quick,
                                                                                    'box_stage_detail_battle': battle}.get(name)), \
                patch.object(self.task, 'is_feature_enabled', return_value=False), \
                patch.object(self.task, '_run_quick_battle', side_effect=AssertionError('都灰白不应走战斗')), \
                patch.object(self.task, 'wait_battle_finish', side_effect=AssertionError('都灰白不应进战斗')), \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_close_stage_detail') as close_mock, \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_challenge()
        assert_any_call_semantic(click_mock, click)
        close_mock.assert_called_once_with(to_screen='event_challenge_page')
        back_mock.assert_called_once()

    def test_flow_challenge_retries_stage_click_then_enters_detail(self):
        from src.tasks.event._const import _CHALLENGE_CLICK_ATTEMPTS
        entry, stage = self._challenge_entry(), self._challenge_stage()
        quick, click = self._challenge_quick_box(), self._challenge_stage_click(stage)
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'transition'), \
                patch.object(self.task, '_wait_challenge_nodes'), \
                patch.object(self.task, '_find_available_challenge_stage', return_value=stage), \
                patch.object(self.task, '_challenge_click_box', return_value=click) as offset_mock, \
                patch.object(self.task, 'is_screen', return_value=True) as screen_mock, \
                patch.object(self.task, 'wait_feature', side_effect=[False, True]) as wait_mock, \
                patch.object(self.task, '_optional_box', return_value=quick), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, '_run_quick_battle') as quick_mock, \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_close_stage_detail'), \
                patch.object(self.task, 'log_warning') as warn_mock, \
                patch.object(self.task, '_ensure_event_menu'):
            self.task._flow_challenge()
        self.assertEqual(_CHALLENGE_CLICK_ATTEMPTS, click_mock.call_count)
        self.assertEqual(_CHALLENGE_CLICK_ATTEMPTS, offset_mock.call_count)
        self.assertEqual(2, wait_mock.call_count)
        screen_mock.assert_any_call('event_challenge_page')
        warn_mock.assert_not_called()
        quick_mock.assert_called_once()

    def test_flow_challenge_stage_click_lands_not_on_detail(self):
        from src.tasks.event._const import _CHALLENGE_CLICK_ATTEMPTS
        entry, stage = self._challenge_entry(), self._challenge_stage()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'transition'), \
                patch.object(self.task, '_wait_challenge_nodes'), \
                patch.object(self.task, '_find_available_challenge_stage', return_value=stage), \
                patch.object(self.task, 'wait_feature', return_value=False) as wait_mock, \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, 'log_warning') as warn_mock, \
                patch.object(self.task, '_run_quick_battle', side_effect=AssertionError('未进详情页不应战斗')), \
                patch.object(self.task, '_detail_page_open', side_effect=AssertionError('未进详情页不应判详情页')), \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_challenge()
        self.assertEqual(_CHALLENGE_CLICK_ATTEMPTS, click_mock.call_count)
        self.assertEqual(_CHALLENGE_CLICK_ATTEMPTS, wait_mock.call_count)
        warn_mock.assert_called_once()
        back_mock.assert_called_once()

    def test_find_available_challenge_stage_picks_bottom_most_enabled(self):
        low = self._challenge_stage(y=985)
        high = self._challenge_stage(y=700)
        list_box = Box(1580, 509, 66, 788, confidence=1, name='box_event_challenge_stage_list')
        with patch.object(self.task, '_optional_box', return_value=list_box), \
                patch.object(self.task, 'find_feature', return_value=[high, low]) as feature_mock, \
                patch.object(self.task, 'is_feature_enabled', side_effect=lambda box: box is high):
            found = self.task._find_available_challenge_stage()
        self.assertEqual(high, found)
        feature_mock.assert_called_once_with('event_challenge_stage', box=list_box, limit=0, use_gray_scale=True)

    def test_find_available_challenge_stage_none_when_all_disabled(self):
        stages = [self._challenge_stage(y=985), self._challenge_stage(y=700)]
        list_box = Box(1580, 509, 66, 788, confidence=1, name='box_event_challenge_stage_list')
        with patch.object(self.task, '_optional_box', return_value=list_box), \
                patch.object(self.task, 'find_feature', return_value=stages), \
                patch.object(self.task, 'is_feature_enabled', return_value=False):
            self.assertIsNone(self.task._find_available_challenge_stage())

    def test_find_available_challenge_stage_none_when_region_missing(self):
        with patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, 'find_feature', side_effect=AssertionError('区域缺失不应匹配')):
            self.assertIsNone(self.task._find_available_challenge_stage())

    def test_find_available_challenge_stage_none_when_feature_missing(self):
        list_box = Box(1580, 509, 66, 788, confidence=1, name='box_event_challenge_stage_list')
        with patch.object(self.task, '_optional_box', return_value=list_box), \
                patch.object(self.task, 'find_feature', side_effect=ValueError('missing')):
            self.assertIsNone(self.task._find_available_challenge_stage())

    def test_challenge_click_box_shifts_left_by_random_offset_in_range(self):
        from src.tasks.event._const import _CHALLENGE_CLICK_X_OFFSET
        stage = self._challenge_stage()
        with patch.object(type(self.task), 'width', new_callable=PropertyMock, return_value=2560), \
                patch('src.tasks.event._challenge.random.randint', return_value=250) as randint_mock:
            click = self.task._challenge_click_box(stage)
        self.assertEqual((int(2560 * _CHALLENGE_CLICK_X_OFFSET[0]), int(2560 * _CHALLENGE_CLICK_X_OFFSET[1])),
                         randint_mock.call_args.args)
        self.assertEqual(Box(stage.x - 250, stage.y, stage.width, stage.height, confidence=1,
                             name='event_challenge_stage'), click)

    def test_challenge_click_box_offset_degrades_when_screen_too_narrow(self):
        stage = self._challenge_stage()
        with patch.object(type(self.task), 'width', new_callable=PropertyMock, return_value=8), \
                patch('src.tasks.event._challenge.random.randint', side_effect=AssertionError('区间退化不应取随机')):
            click = self.task._challenge_click_box(stage)
        self.assertEqual(Box(stage.x, stage.y, stage.width, stage.height, confidence=1,
                             name='event_challenge_stage'), click)

    def test_wait_challenge_nodes_polls_until_rendered(self):
        from src.tasks.event._const import _CHALLENGE_PAGE_SETTLE, _CHALLENGE_STAGE_FEATURE, _SD_ARRIVE_TIMEOUT
        list_box = Box(1580, 509, 66, 788, confidence=1, name='box_event_challenge_stage_list')
        node = self._challenge_stage()

        def run_condition(condition, time_out=None, settle_time=0, **kwargs):
            return condition()

        with patch.object(self.task, '_optional_box', return_value=list_box), \
                patch.object(self.task, 'find_feature', return_value=[node]) as feature_mock, \
                patch.object(self.task, 'wait_until', side_effect=run_condition) as wait_mock, \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._wait_challenge_nodes()
        feature_mock.assert_called_once_with(_CHALLENGE_STAGE_FEATURE, box=list_box, limit=0, use_gray_scale=True)
        self.assertEqual(_SD_ARRIVE_TIMEOUT, wait_mock.call_args.kwargs['time_out'])
        self.assertEqual(_CHALLENGE_PAGE_SETTLE, wait_mock.call_args.kwargs['settle_time'])
        warn_mock.assert_not_called()

    def test_wait_challenge_nodes_skips_without_region(self):
        with patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, 'wait_until', side_effect=AssertionError('区域缺失不应等待')), \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._wait_challenge_nodes()
        warn_mock.assert_not_called()

    def test_wait_challenge_nodes_logs_when_feature_missing(self):
        list_box = Box(1580, 509, 66, 788, confidence=1, name='box_event_challenge_stage_list')

        def run_condition(condition, time_out=None, settle_time=0, **kwargs):
            self.assertRaises(ValueError, condition)
            return False

        with patch.object(self.task, '_optional_box', return_value=list_box), \
                patch.object(self.task, 'find_feature', side_effect=ValueError('missing')), \
                patch.object(self.task, 'wait_until', side_effect=run_condition), \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._wait_challenge_nodes()
        warn_mock.assert_called_once()

    def test_run_quick_battle_pulls_max_and_confirms(self):
        from src.tasks.event._const import _SWEEP_START_BOX
        quick = self._challenge_quick_box()
        max_btn = Box(1424, 991, 75, 44, confidence=1, name='custom_quick_battle_max')
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_wait_quick_landing', return_value='count') as wait_mock, \
                patch.object(self.task, 'find_one', return_value=max_btn), \
                patch.object(self.task, 'wait_battle_finish', return_value=('success', confirm)):
            result = self.task._run_quick_battle(quick, label='挑战')
        self.assertEqual('success', result)
        assert_any_call_semantic(click_mock, quick)
        assert_any_call_semantic(click_mock, max_btn)
        assert_any_call_semantic(click_mock, _SWEEP_START_BOX)
        assert_any_call_semantic(click_mock, confirm)
        wait_mock.assert_called_once_with()

    def test_run_quick_battle_timeout_raises(self):
        quick = self._challenge_quick_box()
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, '_wait_quick_landing', return_value='count'), \
                patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, 'wait_battle_finish', return_value=(None, None)):
            self.assertRaises(WaitFailedException, self.task._run_quick_battle, quick)

    def test_close_stage_detail_asserts_target_screen(self):
        with patch.object(self.task, 'wait_click_feature') as click_mock, \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.task._close_stage_detail(to_screen='event_challenge_page')
        assert_called_once_semantic(click_mock, 'stage_detail_close', raise_if_not_found=True)
        assert_called_once_semantic(assert_mock, 'event_challenge_page')

    def test_probe_event_context_includes_challenge_page(self):
        def fake_is_screen(name):
            return name == 'event_challenge_page'
        with patch.object(self.task, 'is_screen', side_effect=fake_is_screen), \
                patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, '_detail_page_open', return_value=False):
            self.assertTrue(self.task._probe_event_context())

    def test_probe_entry_uses_menu_band_and_keywords(self):
        menu = Box(0, 0, 100, 50, confidence=1, name='menu')
        hit = Box(10, 10, 30, 10, confidence=1, name='签到印章')
        with patch.object(self.task, 'get_box_by_name', return_value=menu), \
                patch.object(self.task, 'ocr', return_value=[hit]):
            self.assertTrue(self.task._probe_entry('签到'))
        with patch.object(self.task, 'get_box_by_name', return_value=menu), \
                patch.object(self.task, 'ocr', return_value=[]):
            self.assertFalse(self.task._probe_entry('签到'))

    def test_probe_entry_missing_region_returns_false(self):
        with patch.object(self.task, 'get_box_by_name', side_effect=ValueError('missing')):
            self.assertFalse(self.task._probe_entry('挑战'))

    def test_probe_entry_scans_multiple_menu_bands(self):
        from src.tasks.event._const import _MENU_BAND_BOXES
        band1, band2 = _MENU_BAND_BOXES[0], _MENU_BAND_BOXES[1]
        box1 = Box(0, 0, 100, 50, confidence=1, name=band1)
        box2 = Box(0, 200, 100, 50, confidence=1, name=band2)
        hit = Box(10, 210, 30, 10, confidence=1, name='挑战')

        def get_box(name):
            return {band1: box1, band2: box2}.get(name)

        def ocr(box, match=None):
            return [hit] if box is box2 else []

        with patch.object(self.task, 'get_box_by_name', side_effect=get_box), \
                patch.object(self.task, 'ocr', side_effect=ocr):
            self.assertTrue(self.task._probe_entry('挑战'))

    def test_wait_menu_ready_returns_when_hit(self):
        menu = Box(0, 0, 100, 50, confidence=1, name='menu')
        hit = Box(10, 10, 30, 10, confidence=1, name='加成')
        with patch.object(self.task, 'wait_until', side_effect=lambda condition, **kwargs: condition()), \
                patch.object(self.task, '_menu_boxes', return_value=[menu]), \
                patch.object(self.task, 'ocr', return_value=[hit]) as ocr_mock:
            self.task._wait_menu_ready()
        self.assertEqual(1, ocr_mock.call_count)
        self.assertIs(menu, ocr_mock.call_args.kwargs['box'])

    def test_wait_menu_ready_continues_on_timeout(self):
        with patch.object(self.task, 'wait_until', return_value=False), \
                patch.object(self.task, '_menu_boxes', return_value=[]), \
                patch.object(self.task, 'ocr', side_effect=AssertionError('超时不应 OCR')):
            self.task._wait_menu_ready()

    def test_region_changed(self):
        a = np.zeros((10, 10, 3), dtype=np.uint8)
        b = np.full((10, 10, 3), 255, dtype=np.uint8)
        self.assertTrue(self.task._region_changed(a, b))
        self.assertFalse(self.task._region_changed(a, a.copy()))
        self.assertTrue(self.task._region_changed(None, b))

    def test_scroll_list_down_stops_at_bottom(self):
        box = Box(0, 0, 100, 200, confidence=1, name='list')
        a = np.zeros((20, 20, 3), dtype=np.uint8)
        with patch.object(self.task, '_list_area_box', return_value=box), \
                patch.object(self.task, '_list_area_frame', side_effect=[a, a, a]), \
                patch.object(self.task, '_swipe_list_up') as swipe_mock:
            self.assertFalse(self.task._scroll_list_down(2))
        swipe_mock.assert_called_once()

    def test_scroll_list_down_completes_steps(self):
        box = Box(0, 0, 100, 200, confidence=1, name='list')
        a = np.zeros((20, 20, 3), dtype=np.uint8)
        b = np.full((20, 20, 3), 255, dtype=np.uint8)
        with patch.object(self.task, '_list_area_box', return_value=box), \
                patch.object(self.task, '_list_area_frame',
                             side_effect=[a, b, a, b]), \
                patch.object(self.task, '_swipe_list_up') as swipe_mock:
            self.assertTrue(self.task._scroll_list_down(3))
        self.assertEqual(3, swipe_mock.call_count)

    def test_scroll_list_down_zero_steps_no_scroll(self):
        with patch.object(self.task, '_list_area_box', side_effect=AssertionError('零步不应取区域')), \
                patch.object(self.task, '_swipe_list_up', side_effect=AssertionError('零步不应滑动')):
            self.assertTrue(self.task._scroll_list_down(0))

    def test_scroll_list_to_top_stops_when_unchanged(self):
        box = Box(0, 0, 100, 200, confidence=1, name='list')
        a = np.zeros((20, 20, 3), dtype=np.uint8)
        with patch.object(self.task, '_list_area_box', return_value=box), \
                patch.object(self.task, '_list_area_frame',
                             side_effect=[a, a, a, a]), \
                patch.object(self.task, '_swipe_list_down') as swipe_mock:
            self.task._scroll_list_to_top()
        swipe_mock.assert_called_once()

    def test_list_area_box_reads_banner_area(self):
        box = Box(950, 342, 729, 867, confidence=1, name='box_event_banner_area')
        with patch.object(self.task, 'get_box_by_name', return_value=box) as get_mock:
            self.assertEqual(box, self.task._list_area_box())
        get_mock.assert_called_once_with(event_banner.SEARCH_BOX)
        with patch.object(self.task, 'get_box_by_name', side_effect=ValueError('missing')):
            self.assertIsNone(self.task._list_area_box())

    def test_enter_event_list_resolves_entry_in_right_panel(self):
        entry = Box(2461, 608, 40, 53, confidence=1, name='event_icon')
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_find_lobby_right_entry', return_value=entry) as find_mock, \
                patch.object(self.task, 'wait_until', side_effect=lambda cond, **kw: cond()), \
                patch.object(self.task, 'transition') as transition_mock:
            self.task._enter_event_list()
        assert_called_once_semantic(find_mock, 'event_icon')
        self.assertIs(entry, transition_mock.call_args.kwargs['box'])

    def test_enter_event_list_raises_when_entry_missing(self):
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_find_lobby_right_entry', return_value=None), \
                patch.object(self.task, 'wait_until', side_effect=lambda cond, **kw: cond()), \
                patch.object(self.task, 'transition', side_effect=AssertionError('入口缺失不应点击')):
            with self.assertRaises(WaitFailedException):
                self.task._enter_event_list()

    def test_enter_event_list_skips_when_already_on_list_page(self):
        with patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, '_find_lobby_right_entry',
                             side_effect=AssertionError('已在列表页不应再找入口')), \
                patch.object(self.task, 'transition', side_effect=AssertionError('已在列表页不应再点入口')):
            self.task._enter_event_list()

    def test_ocr_region_maps_framework_boxes(self):
        frame = np.zeros((960, 960, 3), dtype=np.uint8)
        listed = Box(100, 200, 30, 40, confidence=0.93, name='1-06')
        with patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=frame), \
                patch.object(type(self.task), 'width', new_callable=PropertyMock, return_value=2560), \
                patch.object(type(self.task), 'height', new_callable=PropertyMock, return_value=1440), \
                patch.object(self.task, 'ocr', return_value=[listed]) as ocr_mock:
            blocks = self.task._ocr_region(Box(0, 0, 960, 960, confidence=1, name='list'))
        self.assertEqual(1, len(blocks))
        self.assertEqual('1-06', blocks[0].text)
        self.assertEqual(0.93, blocks[0].score)
        self.assertEqual((100, 200, 130, 240), (blocks[0].x1, blocks[0].y1, blocks[0].x2, blocks[0].y2))
        self.assertEqual((960, 960, 3), ocr_mock.call_args.kwargs['frame'].shape)

    def test_ocr_region_upscales_small_region_and_maps_back(self):
        frame = np.zeros((400, 400, 3), dtype=np.uint8)
        local = Box(20, 40, 10, 20, confidence=0.9, name='1-06')
        with patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=frame), \
                patch.object(type(self.task), 'width', new_callable=PropertyMock, return_value=1600), \
                patch.object(type(self.task), 'height', new_callable=PropertyMock, return_value=900), \
                patch.object(self.task, 'ocr', return_value=[local]) as ocr_mock:
            blocks = self.task._ocr_region(Box(100, 200, 200, 200, confidence=1, name='tile'))
        self.assertEqual(ocr_scale.UPSCALE_MAX, ocr_scale.upscale(Box(100, 200, 200, 200), 0.625))
        self.assertEqual((400, 400, 3), ocr_mock.call_args.kwargs['frame'].shape)
        self.assertEqual((110, 220, 115, 230), (blocks[0].x1, blocks[0].y1, blocks[0].x2, blocks[0].y2))

    def test_ocr_region_drops_empty_text_and_without_frame(self):
        empty = Box(1, 1, 2, 2, confidence=0.9, name='')
        frame = np.zeros((960, 960, 3), dtype=np.uint8)
        with patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=frame), \
                patch.object(type(self.task), 'width', new_callable=PropertyMock, return_value=2560), \
                patch.object(type(self.task), 'height', new_callable=PropertyMock, return_value=1440), \
                patch.object(self.task, 'ocr', return_value=[empty]):
            self.assertEqual([], self.task._ocr_region(Box(0, 0, 960, 960, confidence=1, name='list')))
        with patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=None), \
                patch.object(self.task, 'ocr', side_effect=AssertionError('无帧不应调引擎')):
            self.assertEqual([], self.task._ocr_region(Box(0, 0, 960, 960, confidence=1, name='list')))

    def test_stage_list_box_missing_returns_none(self):
        with patch.object(self.task, 'get_box_by_name', side_effect=ValueError('missing')):
            self.assertIsNone(self.task._stage_list_box())

    def test_stage_list_box_expands_to_full_height(self):
        annotated = Box(950, 342, 729, 867, confidence=1, name='box_event_stage_list')
        with patch.object(self.task, 'get_box_by_name', return_value=annotated), \
                patch.object(type(self.task), 'height', new_callable=PropertyMock, return_value=1440):
            box = self.task._stage_list_box()
        self.assertEqual((950, 0, 729, 1440), (box.x, box.y, box.width, box.height))

    def test_stage_list_box_keeps_annotation_without_height(self):
        annotated = Box(950, 342, 729, 867, confidence=1, name='box_event_stage_list')
        with patch.object(self.task, 'get_box_by_name', return_value=annotated), \
                patch.object(type(self.task), 'height', new_callable=PropertyMock, return_value=0):
            box = self.task._stage_list_box()
        self.assertEqual((950, 342, 729, 867), (box.x, box.y, box.width, box.height))

    def test_stage_rows_parses_list_region(self):
        list_box = Box(950, 342, 729, 867, confidence=1, name='list')
        blocks = [event_stage.Block(text='1-06', score=0.9, x1=1200, y1=400, x2=1260, y2=440),
                  event_stage.Block(text='CLEAR', score=0.9, x1=1200, y1=483, x2=1280, y2=513),
                  event_stage.Block(text='1-07', score=0.9, x1=1200, y1=520, x2=1260, y2=560)]
        with patch.object(self.task, '_stage_list_box', return_value=list_box), \
                patch.object(self.task, '_ocr_region', return_value=blocks) as ocr_mock:
            rows = self.task._stage_rows()
        self.assertEqual(['1-06', '1-07'], [row.stage_id for row in rows])
        self.assertEqual(list_box, ocr_mock.call_args_list[0].args[0])

    def test_stage_rows_returns_empty_without_region(self):
        with patch.object(self.task, '_stage_list_box', return_value=None), \
                patch.object(self.task, 'ocr', side_effect=AssertionError('区域缺失不应 OCR')):
            self.assertEqual([], self.task._stage_rows())

    def test_stage_rows_passes_frame_height_and_scale(self):
        list_box = Box(950, 342, 729, 867, confidence=1, name='list')
        with patch.object(self.task, '_stage_list_box', return_value=list_box), \
                patch.object(type(self.task), 'width', new_callable=PropertyMock, return_value=1920), \
                patch.object(type(self.task), 'height', new_callable=PropertyMock, return_value=1080), \
                patch.object(event_stage, 'read_rows', return_value=([], [])) as read_mock:
            self.task._stage_rows()
        args = read_mock.call_args.args
        self.assertEqual(list_box, args[1])
        self.assertEqual(1080, args[2])
        self.assertAlmostEqual(0.75, args[3])

    def test_stage_rows_logs_strategy_notes(self):
        list_box = Box(950, 342, 729, 867, confidence=1, name='list')
        note = '编号块 0 个且无行锚点，按标定行距均匀切片补扫 7 条'
        with patch.object(self.task, '_stage_list_box', return_value=list_box), \
                patch.object(event_stage, 'read_rows', return_value=([], [note])), \
                patch.object(self.task, 'log_info') as log_mock:
            self.task._stage_rows()
        self.assertIn(note, [call.args[0] for call in log_mock.call_args_list])

    def test_swipe_list_up_uses_list_start_ratio(self):
        from src.tasks.event._const import _SWIPE_START_RATIO
        box = Box(950, 342, 729, 867, confidence=1, name='list')
        with patch.object(self.task, 'swipe') as swipe_mock:
            self.task._swipe_list_up(box)
        x1, y1, x2, y2 = swipe_mock.call_args.args
        self.assertEqual(box.x + box.width // 2, x1)
        self.assertEqual(int(box.y + box.height * _SWIPE_START_RATIO), int(y1))
        self.assertLess(y2, y1)

    def _story_row(self, stage_id='1-05'):
        return event_stage.StageRef(stage_id=stage_id, box=(950, 400, 1679, 520),
                                    source=event_stage.SOURCE_NUMBER)

    def test_entry_box_prefers_keyword_order(self):
        menu = Box(0, 0, 100, 50, confidence=1, name='band')
        hits = [Box(10, 10, 30, 10, confidence=1, name='STORY I'),
                Box(60, 10, 30, 10, confidence=1, name='STORY II')]
        with patch.object(self.task, '_menu_boxes', return_value=[menu]), \
                patch.object(self.task, 'ocr', return_value=hits):
            found = self.task._entry_box('剧情')
        self.assertEqual('STORY II', found.name)

    def test_entry_box_normalizes_roman_numerals(self):
        menu = Box(0, 0, 100, 50, confidence=1, name='band')
        hits = [Box(10, 10, 30, 10, confidence=1, name='STORYI'),
                Box(60, 10, 30, 10, confidence=1, name='STORY\u2161I')]
        with patch.object(self.task, '_menu_boxes', return_value=[menu]), \
                patch.object(self.task, 'ocr', return_value=hits):
            found = self.task._entry_box('剧情')
        self.assertIs(hits[1], found)
        self.assertEqual('STORYIII', found.name)
        self.assertTrue(self.task._is_story_main_entry(found))
        with patch.object(self.task, '_menu_boxes', return_value=[menu]), \
                patch.object(self.task, 'ocr',
                             return_value=[Box(60, 10, 30, 10, confidence=1, name='STORY\u2162')]):
            self.assertEqual('STORYIII', self.task._entry_box('剧情').name)

    def test_entry_box_returns_none_without_menu_band(self):
        with patch.object(self.task, '_menu_boxes', return_value=[]), \
                patch.object(self.task, 'ocr', side_effect=AssertionError('无菜单带不应 OCR')):
            self.assertIsNone(self.task._entry_box('剧情'))

    def test_entry_box_shifts_small_event_story_click_up(self):
        menu = Box(0, 0, 100, 50, confidence=1, name='band')
        hit = Box(60, 700, 30, 20, confidence=1, name='加成奖励妮姬')
        with patch.object(self.task, '_menu_boxes', return_value=[menu]), \
                patch.object(self.task, 'ocr', return_value=[hit]), \
                _fixed_height(self.task, 1000):
            found = self.task._entry_box('剧情')
        self.assertEqual(700 - 80, found.y)
        self.assertEqual((60, 30, 20), (found.x, found.width, found.height))
        self.assertEqual(700, hit.y)

    def test_entry_box_shifts_mission_click_up_for_extra_region(self):
        region = Box(2418, 248, 141, 142, confidence=1, name='box_event_menu_mission')
        hit = Box(2474, 700, 52, 33, confidence=1, name='任务')
        with patch.object(self.task, '_optional_box', return_value=region), \
                patch.object(self.task, '_menu_boxes', return_value=[]), \
                patch.object(self.task, 'ocr', return_value=[hit]), \
                _fixed_height(self.task, 1000):
            found = self.task._entry_box('任务')
        self.assertEqual(700 - 33, found.y)
        self.assertEqual((2474, 52, 33), (found.x, found.width, found.height))
        self.assertEqual(700, hit.y)

    def test_entry_box_keeps_small_event_mission_click_box(self):
        menu = Box(0, 0, 100, 50, confidence=1, name='band')
        hit = Box(60, 700, 30, 20, confidence=1, name='任务')
        with patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, '_menu_boxes', return_value=[menu]), \
                patch.object(self.task, 'ocr', return_value=[hit]) as ocr, \
                _fixed_height(self.task, 1000):
            found = self.task._entry_box('任务')
        ocr.assert_called_once_with(box=menu)
        self.assertIs(hit, found)

    def test_entry_box_keeps_story_entry_click_box(self):
        menu = Box(0, 0, 100, 50, confidence=1, name='band')
        hit = Box(60, 700, 30, 20, confidence=1, name='STORY II')
        with patch.object(self.task, '_menu_boxes', return_value=[menu]), \
                patch.object(self.task, 'ocr', return_value=[hit]), \
                _fixed_height(self.task, 1000):
            found = self.task._entry_box('剧情')
        self.assertEqual(700, found.y)

    def test_flow_story_big_event_enters_sub_page_then_stage_page(self):
        self.task.config['扫荡'] = False
        self.task.config['剧情'] = True
        story = Box(60, 10, 30, 10, confidence=1, name='STORY II')
        sub_entry = Box(60, 700, 30, 20, confidence=1, name='加成奖励妮姬')
        with patch.object(self.task, '_nav_to_event_main') as nav_mock, \
                patch.object(self.task, '_entry_box', side_effect=[story, sub_entry]) as entry_mock, \
                patch.object(self.task, '_enter_story_sub_page') as sub_page_mock, \
                patch.object(self.task, 'transition') as transition_mock, \
                patch.object(self.task, '_push_stages', return_value=True) as push_mock, \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_story()
        nav_mock.assert_called_once()
        sub_page_mock.assert_called_once()
        self.assertEqual(2, entry_mock.call_count)
        self.assertEqual(['event_stage_page'],
                         [call.args[0] for call in transition_mock.call_args_list])
        self.assertEqual(sub_entry, transition_mock.call_args_list[0].kwargs['box'])
        push_mock.assert_called_once_with()
        back_mock.assert_called_once()

    def test_flow_story_small_event_enters_stage_page_directly(self):
        self.task.config['扫荡'] = False
        self.task.config['剧情'] = True
        entry = Box(60, 700, 30, 20, confidence=1, name='加成奖励妮姬')
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry) as entry_mock, \
                patch.object(self.task, '_enter_story_sub_page', side_effect=AssertionError('小活动不应进子页面')), \
                patch.object(self.task, 'transition') as transition_mock, \
                patch.object(self.task, '_push_stages') as push_mock, \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_story()
        entry_mock.assert_called_once()
        self.assertEqual(entry, transition_mock.call_args_list[0].kwargs['box'])
        push_mock.assert_called_once_with()
        back_mock.assert_called_once()

    def test_flow_story_without_pushable_stage_only_returns_to_event_main(self):
        self.task.config['剧情'] = True
        self.task.config['扫荡'] = False
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=Box(60, 700, 30, 20, confidence=1, name='加成奖励妮姬')), \
                patch.object(self.task, 'transition') as transition_mock, \
                patch.object(self.task, '_push_stages', return_value=True) as push_mock, \
                patch.object(self.task, '_ensure_event_menu') as back_mock:
            self.task._flow_story()
        self.assertEqual(['event_stage_page'],
                         [call.args[0] for call in transition_mock.call_args_list])
        push_mock.assert_called_once_with()
        back_mock.assert_called_once()

    def test_flow_story_tolerates_menu_navigation_failure(self):
        self.task.config['剧情'] = True
        self.task.config['扫荡'] = False
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=Box(60, 700, 30, 20, confidence=1, name='加成奖励妮姬')), \
                patch.object(self.task, 'transition'), \
                patch.object(self.task, '_push_stages', return_value=True) as push_mock, \
                patch.object(self.task, '_ensure_event_menu', side_effect=WaitFailedException('退不回菜单页')), \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._flow_story()
        push_mock.assert_called_once_with()
        self.assertTrue(self.task._event_pending)
        self.assertTrue(any('剧情收尾' in call.args[0] for call in warn_mock.call_args_list))

    def test_try_enter_story_sub_page_clicks_and_waits_for_entry(self):
        from src.tasks.event._const import _SD_ARRIVE_TIMEOUT
        story = Box(60, 10, 30, 10, confidence=1, name='STORY II')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_until', return_value=True) as wait_mock:
            ready = self.task._try_enter_story_sub_page(story)
        self.assertTrue(ready)
        assert_called_once_semantic(click_mock, story)
        self.assertEqual(_SD_ARRIVE_TIMEOUT, wait_mock.call_args.kwargs['time_out'])

    def test_try_enter_story_sub_page_returns_false_when_not_ready(self):
        story = Box(60, 10, 30, 10, confidence=1, name='STORY II')
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_until', return_value=False):
            self.assertFalse(self.task._try_enter_story_sub_page(story))

    def test_story_entry_boxes_orders_story_ii_before_story_i(self):
        from src.tasks.event._const import _STORY_MENU_PATTERNS
        story2 = Box(1, 1, 2, 2, confidence=1, name='STORY II')
        story1 = Box(1, 5, 2, 2, confidence=1, name='STORY I')
        asked = []

        def fake_entry_box(label, patterns=None):
            asked.append(patterns[0])
            return story1 if patterns[0] is _STORY_MENU_PATTERNS[1] else story2

        with patch.object(self.task, '_entry_box', side_effect=fake_entry_box):
            boxes = self.task._story_entry_boxes()
        self.assertEqual([story2, story1], boxes)
        self.assertEqual(list(_STORY_MENU_PATTERNS), asked)

    def test_story_entry_boxes_skips_missing_entries(self):
        from src.tasks.event._const import _STORY_MENU_PATTERNS
        story1 = Box(1, 5, 2, 2, confidence=1, name='STORY I')
        with patch.object(self.task, '_entry_box',
                          side_effect=lambda label, patterns=None: (
                              story1 if patterns[0] is _STORY_MENU_PATTERNS[1] else None)):
            self.assertEqual([story1], self.task._story_entry_boxes())

    def test_enter_story_sub_page_falls_back_to_story_i_when_story_ii_locked(self):
        self.enterContext(patch.object(self.task, '_entry_locked', return_value=False))
        story2 = Box(60, 10, 30, 10, confidence=1, name='STORY II')
        story1 = Box(60, 50, 30, 10, confidence=1, name='STORY I')
        with patch.object(self.task, '_story_entry_boxes', return_value=[story2, story1]), \
                patch.object(self.task, '_try_enter_story_sub_page', side_effect=[False, True]) as try_mock, \
                patch.object(self.task, 'is_screen', return_value=True):
            self.task._enter_story_sub_page()
        self.assertEqual([story2, story1], [c.args[0] for c in try_mock.call_args_list])

    def test_enter_story_sub_page_returns_to_menu_before_next_candidate(self):
        self.enterContext(patch.object(self.task, '_entry_locked', return_value=False))
        story2 = Box(60, 10, 30, 10, confidence=1, name='STORY II')
        story1 = Box(60, 50, 30, 10, confidence=1, name='STORY I')
        with patch.object(self.task, '_story_entry_boxes', return_value=[story2, story1]), \
                patch.object(self.task, '_try_enter_story_sub_page', side_effect=[False, True]), \
                patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_ensure_event_menu') as menu_mock:
            self.task._enter_story_sub_page()
        menu_mock.assert_called_once()

    def test_enter_story_sub_page_raises_when_all_entries_unavailable(self):
        self.enterContext(patch.object(self.task, '_entry_locked', return_value=False))
        story2 = Box(60, 10, 30, 10, confidence=1, name='STORY II')
        with patch.object(self.task, '_story_entry_boxes', return_value=[story2]), \
                patch.object(self.task, '_try_enter_story_sub_page', return_value=False), \
                patch.object(self.task, 'is_screen', return_value=True):
            self.assertRaises(WaitFailedException, self.task._enter_story_sub_page)

    def test_enter_story_sub_page_raises_when_no_story_entry(self):
        with patch.object(self.task, '_story_entry_boxes', return_value=[]), \
                patch.object(self.task, '_try_enter_story_sub_page', side_effect=AssertionError('无候选不应尝试')):
            self.assertRaises(WaitFailedException, self.task._enter_story_sub_page)

    @staticmethod
    def _fake_frame(value=30, bright_box=None):
        frame = np.full((1440, 2560, 3), value, dtype='uint8')
        if bright_box is not None:
            x, y, w, h = bright_box
            frame[y:y + h, x:x + w] = 255
        return frame

    def _with_frame(self, frame):
        return patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=frame)

    def test_entry_locked_true_when_row_dim(self):
        with self._with_frame(self._fake_frame(30)):
            self.assertTrue(self.task._entry_locked(Box(900, 100, 100, 30)))

    def test_entry_locked_false_when_row_has_bright_pixels(self):
        frame = self._fake_frame(30, bright_box=(900, 100, 100, 12))
        with self._with_frame(frame):
            self.assertFalse(self.task._entry_locked(Box(900, 100, 100, 30)))

    def test_entry_locked_false_without_frame_or_valid_region(self):
        with self._with_frame(None):
            self.assertFalse(self.task._entry_locked(Box(10, 10, 20, 20)))
        with self._with_frame(self._fake_frame(30)):
            self.assertFalse(self.task._entry_locked(Box(3000, 2000, 50, 50)))

    def test_enter_story_sub_page_skips_locked_entry_by_brightness(self):
        story2 = Box(60, 10, 30, 10, confidence=1, name='STORY II')
        story1 = Box(60, 50, 30, 10, confidence=1, name='STORY I')
        with patch.object(self.task, '_story_entry_boxes', return_value=[story2, story1]), \
                patch.object(self.task, '_entry_locked', side_effect=[True, False]) as locked_mock, \
                patch.object(self.task, '_try_enter_story_sub_page', return_value=True) as try_mock, \
                patch.object(self.task, 'is_screen', return_value=True):
            self.task._enter_story_sub_page()
        self.assertEqual([story2, story1], [c.args[0] for c in locked_mock.call_args_list])
        self.assertEqual([story1], [c.args[0] for c in try_mock.call_args_list])

    def test_enter_story_sub_page_raises_when_all_entries_locked(self):
        story2 = Box(60, 10, 30, 10, confidence=1, name='STORY II')
        story1 = Box(60, 50, 30, 10, confidence=1, name='STORY I')
        with patch.object(self.task, '_story_entry_boxes', return_value=[story2, story1]), \
                patch.object(self.task, '_entry_locked', return_value=True), \
                patch.object(self.task, '_try_enter_story_sub_page', side_effect=AssertionError('锁定入口不应点击')):
            self.assertRaises(WaitFailedException, self.task._enter_story_sub_page)

    @unittest.skipUnless(os.path.exists('ok_templates/event_big_main_01.png'),
                         '缺少实机截图（ok_templates 子模块未检出）')
    def test_entry_locked_on_real_screenshot(self):
        from src.tasks.event._const import _STORY_MENU_PATTERNS
        self.set_image('ok_templates/event_big_main_01.png')
        locked = self.task._entry_box('剧情', patterns=[_STORY_MENU_PATTERNS[0]])
        unlocked = self.task._entry_box('剧情', patterns=[_STORY_MENU_PATTERNS[1]])
        self.assertIsNotNone(locked)
        self.assertIsNotNone(unlocked)
        self.assertTrue(self.task._entry_locked(locked))
        self.assertFalse(self.task._entry_locked(unlocked))

    def test_story_sub_entry_ready_needs_sub_entry(self):
        with patch.object(self.task, '_entry_box', return_value=Box(1, 1, 2, 2, confidence=1, name='STORY II')):
            self.assertFalse(self.task._story_sub_entry_ready())
        with patch.object(self.task, '_entry_box', return_value=Box(1, 1, 2, 2, confidence=1, name='加成奖励妮姬')):
            self.assertTrue(self.task._story_sub_entry_ready())
        with patch.object(self.task, '_entry_box', return_value=None):
            self.assertFalse(self.task._story_sub_entry_ready())

    def test_is_story_main_entry_matches_story_text_only(self):
        for name, expected in (('STORY II', True), ('STORY I', True), ('加成奖励妮姬', False), (None, False)):
            self.assertEqual(expected, self.task._is_story_main_entry(Box(1, 1, 2, 2, confidence=1, name=name)))

    def test_open_pushable_stage_uses_current_screen(self):
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        box = Box(950, 342, 729, 867, confidence=1, name='stage_list')
        rows = [self._story_row('1-04'), self._story_row('1-05')]
        with patch.object(self.task, '_stage_list_box', return_value=box), \
                patch.object(self.task, '_stage_rows', return_value=rows) as stage_rows_mock, \
                patch.object(self.task, '_open_first_pushable', return_value=True) as open_mock, \
                patch.object(self.task, '_scroll_list_to_top', side_effect=AssertionError('推图不应滚动')), \
                patch.object(self.task, '_scroll_list_down', side_effect=AssertionError('推图不应滚动')):
            self.assertTrue(self.task._open_pushable_stage())
        self.assertEqual(box, stage_rows_mock.call_args.args[0])
        self.assertEqual(rows, open_mock.call_args.args[0])

    def test_open_pushable_stage_returns_false_when_no_row_pushable(self):
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        box = Box(950, 342, 729, 867, confidence=1, name='stage_list')
        with patch.object(self.task, '_stage_list_box', return_value=box), \
                patch.object(self.task, '_stage_rows', return_value=[self._story_row('1-04')]), \
                patch.object(self.task, '_open_first_pushable', return_value=False), \
                patch.object(self.task, '_scroll_list_down', side_effect=AssertionError('推图不应滚动')):
            self.assertFalse(self.task._open_pushable_stage())

    def test_open_pushable_stage_warns_when_current_screen_empty(self):
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        box = Box(950, 342, 729, 867, confidence=1, name='stage_list')
        with patch.object(self.task, '_stage_list_box', return_value=box), \
                patch.object(self.task, '_stage_rows', return_value=[]), \
                patch.object(self.task, '_scroll_list_to_top', side_effect=AssertionError('推图不应滚动')), \
                patch.object(self.task, '_scroll_list_down', side_effect=AssertionError('推图不应滚动')), \
                patch.object(self.task, 'log_warning') as warn_mock, \
                patch.object(self.task, 'log_info', side_effect=AssertionError('空结果不应按「已全通」记 info')):
            self.assertFalse(self.task._open_pushable_stage())
        self.assertTrue(any('未解析出任何关卡行' in call.args[0] for call in warn_mock.call_args_list))

    def test_open_pushable_stage_returns_false_without_region(self):
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        with patch.object(self.task, '_stage_list_box', return_value=None), \
                patch.object(self.task, '_stage_rows', side_effect=AssertionError('区域缺失不应解析')):
            self.assertFalse(self.task._open_pushable_stage())

    def test_open_first_pushable_tries_bottom_up(self):
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        rows = [self._story_row('1-04'), self._story_row('1-05'), self._story_row('1-06')]
        with patch.object(self.task, '_open_row_for_push', side_effect=[False, True]) as open_mock:
            self.assertTrue(self.task._open_first_pushable(rows))
        self.assertEqual(['1-06', '1-05'], [call.args[0].stage_id for call in open_mock.call_args_list])

    def test_open_first_pushable_skips_rows_without_id(self):
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        rows = [event_stage.StageRef(stage_id=None, box=(950, 400, 1679, 520), source='number'),
                self._story_row('1-05')]
        with patch.object(self.task, '_open_row_for_push', return_value=True) as open_mock:
            self.assertTrue(self.task._open_first_pushable(rows))
        self.assertEqual(['1-05'], [call.args[0].stage_id for call in open_mock.call_args_list])

    def test_open_first_pushable_returns_false_when_all_rows_fail(self):
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        with patch.object(self.task, '_open_row_for_push', return_value=False):
            self.assertFalse(self.task._open_first_pushable([self._story_row('1-04')]))

    def test_open_first_pushable_stops_when_row_cannot_be_judged(self):
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        rows = [self._story_row('1-04'), self._story_row('1-05')]
        with patch.object(self.task, '_open_row_for_push', return_value=None) as open_mock:
            self.assertFalse(self.task._open_first_pushable(rows))
        open_mock.assert_called_once()

    def test_open_row_for_push_returns_true_when_story_starts(self):
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_stage_landing', return_value='flow'), \
                patch.object(self.task, '_detail_page_open', return_value=False), \
                patch.object(self.task, '_optional_box', side_effect=AssertionError('没有详情页不应判「战斗」')):
            self.assertTrue(self.task._open_row_for_push(self._story_row('1-05')))
        self.assertEqual('event_stage_1-05', click_mock.call_args.args[0].name)

    def test_open_row_for_push_returns_false_when_row_keeps_list(self):
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, '_stage_landing', return_value='list'), \
                patch.object(self.task, '_close_stage_detail', side_effect=AssertionError('没进详情页不应关页')):
            self.assertFalse(self.task._open_row_for_push(self._story_row('1-05')))

    def test_open_row_for_push_closes_detail_page_when_battle_disabled(self):
        battle_box = Box(1340, 1283, 80, 106, confidence=1, name='box_stage_detail_battle')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_stage_landing', return_value='detail'), \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_optional_box', return_value=battle_box) as optional_mock, \
                patch.object(self.task, 'is_feature_enabled', return_value=False) as enabled_mock, \
                patch.object(self.task, '_close_stage_detail') as close_mock:
            self.assertFalse(self.task._open_row_for_push(self._story_row('1-05')))
        self.assertEqual(1, click_mock.call_count)
        optional_mock.assert_called_once_with('box_stage_detail_battle')
        enabled_mock.assert_called_once_with(battle_box)
        close_mock.assert_called_once()

    def test_open_row_for_push_clicks_battle_when_available(self):
        battle_box = Box(1340, 1283, 80, 106, confidence=1, name='box_stage_detail_battle')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_stage_landing', return_value='detail'), \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_optional_box', return_value=battle_box), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, '_close_stage_detail', side_effect=AssertionError('可推不应关页')):
            self.assertTrue(self.task._open_row_for_push(self._story_row('1-05')))
        self.assertEqual(['event_stage_1-05', 'box_stage_detail_battle'],
                         [call.args[0].name for call in click_mock.call_args_list])

    def test_open_row_for_push_missing_battle_region_closes_detail(self):
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, '_stage_landing', return_value='detail'), \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, 'is_feature_enabled', side_effect=AssertionError('区域缺失不应判态')), \
                patch.object(self.task, '_close_stage_detail') as close_mock, \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.assertIsNone(self.task._open_row_for_push(self._story_row('1-05')))
        close_mock.assert_called_once()
        self.assertTrue(any('box_stage_detail_battle' in call.args[0] for call in warn_mock.call_args_list))

    def test_flow_story_missing_entry_raises(self):
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=None), \
                patch.object(self.task, 'transition', side_effect=AssertionError('入口缺失不应进入关卡页')):
            self.assertRaises(WaitFailedException, self.task._flow_story)

    def test_row_box_converts_stage_ref_tuple(self):
        box = self.task._row_box(self._story_row('1-05'))
        self.assertEqual((950, 400, 729, 120), (box.x, box.y, box.width, box.height))
        self.assertEqual('event_stage_1-05', box.name)

    def test_push_stages_chains_until_next_stage_disabled(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        next_box = Box(200, 200, 20, 10, confidence=1, name='next')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_open_pushable_stage', return_value=True), \
                patch.object(self.task, '_skip_story_if_present') as skip_mock, \
                patch.object(self.task, '_field_changed_stop', return_value=False), \
                patch.object(self.task, 'wait_battle_finish',
                             side_effect=[('success', confirm), ('success', confirm)]) as battle_mock, \
                patch.object(self.task, '_optional_box', return_value=next_box), \
                patch.object(self.task, 'is_feature_enabled', side_effect=[True, False]) as enabled_mock, \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.task._push_stages()
        self.assertEqual(2, battle_mock.call_count)
        clicked = [call.args[0] for call in click_mock.call_args_list]
        self.assertEqual(['next', 'confirm'], [box.name for box in clicked])
        self.assertEqual(3, skip_mock.call_count)
        self.assertEqual(2, enabled_mock.call_count)
        assert_called_once_semantic(assert_mock, 'event_stage_page')

    def test_push_stages_stops_on_failed_battle(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        back = Box(300, 300, 20, 10, confidence=1, name='failed_back')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_open_pushable_stage', return_value=True), \
                patch.object(self.task, '_skip_story_if_present'), \
                patch.object(self.task, '_field_changed_stop', return_value=False), \
                patch.object(self.task, 'wait_battle_finish', return_value=('failed', back)), \
                patch.object(self.task, '_optional_box', side_effect=AssertionError('失败不应判下一关')), \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.task._push_stages()
        self.assertEqual('failed_back', click_mock.call_args_list[-1].args[0].name)
        assert_called_once_semantic(assert_mock, 'event_stage_page')

    def test_push_stages_timeout_raises(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, '_open_pushable_stage', return_value=True), \
                patch.object(self.task, '_skip_story_if_present'), \
                patch.object(self.task, '_field_changed_stop', return_value=False), \
                patch.object(self.task, 'wait_battle_finish', return_value=(None, None)), \
                patch.object(self.task, 'assert_screen', side_effect=AssertionError('超时不应继续')):
            self.assertRaises(WaitFailedException, self.task._push_stages)

    def test_push_stages_returns_true_when_no_row_is_pushable(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        with patch.object(self.task, '_open_pushable_stage', return_value=False), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('无可推关卡不应点击')), \
                patch.object(self.task, 'wait_battle_finish', side_effect=AssertionError('未进关卡不应等战斗')), \
                patch.object(self.task, 'assert_screen', side_effect=AssertionError('仍在列表页不应断言')):
            self.assertTrue(self.task._push_stages())

    def test_push_stages_opens_stage_and_chains(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        from src.tasks.event._const import _STAGE_LIST_BOX
        list_box = Box(950, 342, 729, 867, confidence=1, name=_STAGE_LIST_BOX)
        battle_box = Box(1340, 1283, 80, 106, confidence=1, name='box_stage_detail_battle')
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        with patch.object(self.task, '_stage_list_box', return_value=list_box), \
                patch.object(self.task, '_stage_rows', return_value=[self._story_row('1-05')]), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_stage_landing', return_value='detail'), \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_optional_box', side_effect=[battle_box, None]), \
                patch.object(self.task, 'is_feature_enabled', return_value=True) as enabled_mock, \
                patch.object(self.task, '_skip_story_if_present') as skip_mock, \
                patch.object(self.task, '_field_changed_stop', return_value=False), \
                patch.object(self.task, 'wait_battle_finish', return_value=('success', confirm)) as battle_mock, \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.assertTrue(self.task._push_stages())
        clicked = [call.args[0] for call in click_mock.call_args_list]
        self.assertEqual(['event_stage_1-05', 'box_stage_detail_battle', 'confirm'],
                         [box.name for box in clicked])
        enabled_mock.assert_called_once_with(battle_box)
        self.assertEqual(1, battle_mock.call_count)
        self.assertEqual(2, skip_mock.call_count)
        assert_called_once_semantic(assert_mock, 'event_stage_page')

    def test_push_stages_closes_detail_page_and_stops_when_battle_disabled(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        list_box = Box(950, 342, 729, 867, confidence=1, name='list')
        battle_box = Box(1340, 1283, 80, 106, confidence=1, name='box_stage_detail_battle')
        with patch.object(self.task, '_stage_list_box', return_value=list_box), \
                patch.object(self.task, '_stage_rows',
                             return_value=[self._story_row('1-04'), self._story_row('1-05')]), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_stage_landing', return_value='detail'), \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_optional_box', return_value=battle_box), \
                patch.object(self.task, 'is_feature_enabled', return_value=False), \
                patch.object(self.task, '_close_stage_detail') as close_mock, \
                patch.object(self.task, 'wait_battle_finish', side_effect=AssertionError('不可推不应等战斗')), \
                patch.object(self.task, 'assert_screen', side_effect=AssertionError('仍在列表页不应断言')):
            self.assertTrue(self.task._push_stages())
        self.assertEqual(['event_stage_1-05', 'event_stage_1-04'],
                         [call.args[0].name for call in click_mock.call_args_list])
        self.assertEqual(2, close_mock.call_count)

    def test_push_stages_stops_when_battle_region_missing(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        list_box = Box(950, 342, 729, 867, confidence=1, name='list')
        with patch.object(self.task, '_stage_list_box', return_value=list_box), \
                patch.object(self.task, '_stage_rows', return_value=[self._story_row('1-05')]), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_stage_landing', return_value='detail'), \
                patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, '_close_stage_detail') as close_mock, \
                patch.object(self.task, 'log_warning') as warn_mock, \
                patch.object(self.task, 'wait_battle_finish', side_effect=AssertionError('无区域不应等战斗')):
            self.assertTrue(self.task._push_stages())
        self.assertEqual(1, click_mock.call_count)
        close_mock.assert_called_once()
        self.assertTrue(any('box_stage_detail_battle' in call.args[0] for call in warn_mock.call_args_list))

    def test_push_stages_stops_at_battle_cap(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        from src.tasks.event._const import _STORY_MAX_BATTLES
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        next_box = Box(200, 200, 20, 10, confidence=1, name='next')
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, '_open_pushable_stage', return_value=True), \
                patch.object(self.task, '_skip_story_if_present'), \
                patch.object(self.task, '_field_changed_stop', return_value=False), \
                patch.object(self.task, 'wait_battle_finish',
                             return_value=('success', confirm)) as battle_mock, \
                patch.object(self.task, '_optional_box', return_value=next_box), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.task._push_stages()
        self.assertEqual(_STORY_MAX_BATTLES, battle_mock.call_count)
        assert_called_once_semantic(assert_mock, 'event_stage_page')

    def test_field_changed_stop_clicks_button_and_returns_true(self):
        from src.tasks.event._const import _STORY_FIELD_CHANGED_FEATURE
        hit = Box(1200, 700, 200, 60, confidence=1, name=_STORY_FIELD_CHANGED_FEATURE)
        with patch.object(self.task, 'feature_exists', return_value=True), \
                patch.object(self.task, 'find_one', return_value=hit), \
                patch.object(self.task, 'wait_feature', side_effect=AssertionError('帧上已命中不应再等')), \
                patch.object(self.task, 'click_box') as click_mock:
            self.assertTrue(self.task._field_changed_stop())
        click_mock.assert_called_once()
        self.assertEqual(hit, click_mock.call_args.args[0])

    def test_field_changed_stop_detects_event_area_page_without_button(self):
        with patch.object(self.task, 'feature_exists', return_value=True), \
                patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, '_in_battle_page', return_value=True), \
                patch.object(self.task, 'wait_feature', side_effect=AssertionError('战斗中不应等提示')), \
                patch.object(self.task, '_probe_event_main', return_value=True), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('没有按钮不应点击')):
            self.assertTrue(self.task._field_changed_stop())

    def test_field_changed_stop_false_when_still_in_stage_flow(self):
        with patch.object(self.task, 'feature_exists', return_value=True), \
                patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, '_in_battle_page', return_value=True), \
                patch.object(self.task, '_probe_event_main', return_value=False):
            self.assertFalse(self.task._field_changed_stop())

    def test_wait_field_changed_hit_waits_only_outside_battle(self):
        from src.tasks.event._const import _STORY_FIELD_CHANGED_FEATURE, _STORY_FIELD_CHANGED_WAIT
        hit = Box(1200, 700, 200, 60, confidence=1, name=_STORY_FIELD_CHANGED_FEATURE)
        with patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, '_in_battle_page', return_value=False), \
                patch.object(self.task, 'wait_feature', return_value=hit) as wait_mock:
            self.assertEqual(hit, self.task._wait_field_changed_hit(_STORY_FIELD_CHANGED_WAIT))
        self.assertEqual(_STORY_FIELD_CHANGED_FEATURE, wait_mock.call_args.args[0])
        self.assertEqual(_STORY_FIELD_CHANGED_WAIT, wait_mock.call_args.kwargs['time_out'])
        self.assertEqual(0, wait_mock.call_args.kwargs['settle_time'])
        self.assertEqual(self.task._story_poll_throttle, wait_mock.call_args.kwargs['post_action'])
        with patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, '_in_battle_page', return_value=True), \
                patch.object(self.task, 'wait_feature', side_effect=AssertionError('战斗中不应空等')):
            self.assertIsNone(self.task._wait_field_changed_hit(_STORY_FIELD_CHANGED_WAIT))

    def test_field_changed_stop_state_only_when_feature_unannotated(self):
        with patch.object(self.task, 'feature_exists', return_value=False), \
                patch.object(self.task, 'find_one', side_effect=AssertionError('未标注不应匹配')), \
                patch.object(self.task, '_probe_event_main', return_value=True):
            self.assertTrue(self.task._field_changed_stop())
        with patch.object(self.task, 'feature_exists', return_value=False), \
                patch.object(self.task, '_probe_event_main', return_value=False):
            self.assertFalse(self.task._field_changed_stop())

    def test_push_stages_returns_false_when_field_changed(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, '_open_pushable_stage', return_value=True), \
                patch.object(self.task, '_skip_story_if_present'), \
                patch.object(self.task, '_field_changed_stop', return_value=True) as changed_mock, \
                patch.object(self.task, 'wait_battle_finish', side_effect=AssertionError('换地区后不应再等战斗')), \
                patch.object(self.task, 'assert_screen', side_effect=AssertionError('换地区后不在关卡页')):
            self.assertFalse(self.task._push_stages())
        changed_mock.assert_called_once()

    def test_push_stages_returns_false_when_field_changed_right_after_next_stage(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        next_box = Box(200, 200, 20, 10, confidence=1, name='next')
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, '_open_pushable_stage', return_value=True), \
                patch.object(self.task, '_skip_story_if_present'), \
                patch.object(self.task, '_field_changed_stop', side_effect=[False, True]) as changed_mock, \
                patch.object(self.task, 'wait_battle_finish', return_value=('success', confirm)), \
                patch.object(self.task, '_optional_box', return_value=next_box), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, 'assert_screen', side_effect=AssertionError('换地区后不在关卡页')):
            self.assertFalse(self.task._push_stages())
        self.assertEqual(2, changed_mock.call_count)
        self.assertNotIn('confirm', [box.name for box in [call.args[0] for call in click_mock.call_args_list]])

    def test_push_stages_returns_true_on_normal_end(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, '_open_pushable_stage', return_value=True), \
                patch.object(self.task, '_skip_story_if_present'), \
                patch.object(self.task, '_field_changed_stop', return_value=False), \
                patch.object(self.task, 'wait_battle_finish', return_value=('success', confirm)), \
                patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.assertTrue(self.task._push_stages())
        assert_called_once_semantic(assert_mock, 'event_stage_page')

    def test_push_stages_returns_false_when_field_changed_after_battle_timeout(self):
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_wait_outcome', return_value='story'))
        self.enterContext(patch.object(self.task, '_stage_layout', return_value=None))
        with patch.object(self.task, 'click_box'), \
                patch.object(self.task, '_open_pushable_stage', return_value=True), \
                patch.object(self.task, '_skip_story_if_present'), \
                patch.object(self.task, '_field_changed_stop', side_effect=[False, True]), \
                patch.object(self.task, 'wait_battle_finish', return_value=(None, None)), \
                patch.object(self.task, 'assert_screen', side_effect=AssertionError('换地区后不在关卡页')):
            self.assertFalse(self.task._push_stages())

    def test_flow_story_repushes_after_field_changed(self):
        self.task.config['剧情'] = True
        self.task.config['扫荡'] = False
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_ensure_event_menu') as menu, \
                patch.object(self.task, '_enter_stage_page') as enter_mock, \
                patch.object(self.task, '_push_stages', side_effect=[False, True]) as push_mock:
            self.task._flow_story()
        menu.assert_called_once()
        self.assertEqual(2, push_mock.call_count)
        self.assertEqual(2, enter_mock.call_count)

    def test_flow_story_stops_at_push_round_cap(self):
        from src.tasks.event._const import _STORY_MAX_PUSH_ROUNDS
        self.task.config['剧情'] = True
        self.task.config['扫荡'] = False
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=Box(60, 700, 30, 20, confidence=1, name='加成奖励妮姬')), \
                patch.object(self.task, 'transition'), \
                patch.object(self.task, '_push_stages', return_value=False) as push_mock, \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.task._flow_story()
        self.assertEqual(_STORY_MAX_PUSH_ROUNDS, push_mock.call_count)
        self.assertTrue(any('轮次上限' in call.args[0] for call in warn_mock.call_args_list))

    def test_skip_story_clicks_skip_then_clears_popups(self):
        from src.tasks.event._const import _STORY_DIALOG_WAIT
        icon_box = Box(0, 0, 10, 10, confidence=1, name='box_conversation_icon')
        captured = {}

        def fake_wait_until(condition, time_out=0, pre_action=None, post_action=None,
                            settle_time=-1, raise_if_not_found=False):
            captured['time_out'] = time_out
            captured['settle_time'] = settle_time
            return condition()

        with patch.object(self.task, 'wait_until', side_effect=fake_wait_until), \
                patch.object(self.task, 'is_screen', side_effect=[True, True, True, False]) as screen_mock, \
                patch.object(self.task, '_optional_box', return_value=icon_box), \
                patch.object(self.task, 'wait_click_feature') as click_feature_mock, \
                patch.object(self.task, 'dismiss_all_popups') as dismiss_mock:
            self.assertTrue(self.task._skip_story_if_present())
        self.assertEqual('conversation', screen_mock.call_args_list[0].args[0])
        self.assertEqual(_STORY_DIALOG_WAIT, captured['time_out'])
        self.assertEqual(0, captured['settle_time'])
        assert_called_once_semantic(click_feature_mock, 'conversation_skip', box=icon_box,
                                    raise_if_not_found=True)
        assert_called_once_semantic(dismiss_mock, wait_for_popup=False)

    def test_skip_story_returns_false_without_dialog(self):
        with patch.object(self.task, 'wait_until', return_value=False), \
                patch.object(self.task, 'wait_click_feature', side_effect=AssertionError('无剧情不应点跳过')):
            self.assertFalse(self.task._skip_story_if_present())

    def test_skip_story_returns_false_when_battle_started(self):
        with patch.object(self.task, 'wait_until', return_value=True), \
                patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_in_battle_page', return_value=True), \
                patch.object(self.task, 'wait_click_feature', side_effect=AssertionError('无剧情不应点跳过')):
            self.assertFalse(self.task._skip_story_if_present())

    def test_story_poll_throttle_sleeps_interval(self):
        from src.tasks.event._const import _STORY_POLL_INTERVAL
        with patch.object(self.task, 'sleep') as sleep_mock:
            self.task._story_poll_throttle()
        sleep_mock.assert_called_once_with(_STORY_POLL_INTERVAL)

    def test_story_waits_pass_poll_throttle(self):
        with patch.object(self.task, 'wait_until', return_value=False) as wait_mock:
            self.assertFalse(self.task._skip_story_if_present())
        self.assertEqual(self.task._story_poll_throttle, wait_mock.call_args.kwargs['post_action'])
        with patch.object(self.task, 'wait_until', return_value='detail') as wait_mock:
            self.assertEqual('detail', self.task._stage_landing())
        self.assertEqual(self.task._story_poll_throttle, wait_mock.call_args.kwargs['post_action'])

    def test_stage_landing_classifies_detail_flow_list_and_unknown(self):
        cases = [({'detail': True}, 'detail'), ({'flow': True}, 'flow'), ({'list': True}, 'list'), ({}, None)]
        for flags, expected in cases:
            with self.subTest(expected=expected), \
                    patch.object(self.task, '_detail_page_open', return_value=flags.get('detail', False)), \
                    patch.object(self.task, '_in_stage_flow', return_value=flags.get('flow', False)), \
                    patch.object(self.task, 'is_screen', return_value=flags.get('list', False)), \
                    patch.object(self.task, 'wait_until', side_effect=lambda cond, **kwargs: cond()) as wait_mock:
                self.assertEqual(expected, self.task._stage_landing())
            self.assertEqual(self.task._story_poll_throttle, wait_mock.call_args.kwargs['post_action'])
            self.assertTrue(callable(wait_mock.call_args.kwargs['pre_action']))

    def test_stage_landing_checks_detail_before_flow(self):
        with patch.object(self.task, '_detail_page_open', return_value=True), \
                patch.object(self.task, '_in_stage_flow', return_value=True), \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, 'wait_until', side_effect=lambda cond, **kwargs: cond()):
            self.assertEqual('detail', self.task._stage_landing())

    def test_in_stage_flow_covers_conversation_and_battle(self):
        with patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, '_in_battle_page', return_value=False):
            self.assertTrue(self.task._in_stage_flow())
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_in_battle_page', return_value=True):
            self.assertTrue(self.task._in_stage_flow())
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_in_battle_page', return_value=False):
            self.assertFalse(self.task._in_stage_flow())

    def test_do_story_skipped_when_story_and_sweep_off(self):
        self.task.config['剧情'] = False
        self.task.config['扫荡'] = False
        with patch.object(self.task, '_probe_entry', side_effect=AssertionError('都关闭不应探测')), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('都关闭不应执行')):
            self.task._do_story()

    def test_do_story_runs_when_sweep_only(self):
        self.enterContext(patch.object(self.task, '_resume_after_story', return_value=True))
        self.task.config['剧情'] = False
        self.task.config['扫荡'] = True
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_flow_story') as flow_mock:
            self.task._do_story()
        flow_mock.assert_called_once()

    def test_flow_story_pushes_then_sweeps(self):
        calls = []
        self.task.config['剧情'] = True
        self.task.config['扫荡'] = True
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=Box(10, 10, 20, 20, confidence=1, name='加成奖励妮姬')), \
                patch.object(self.task, 'transition'), \
                patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, '_detail_page_open', return_value=False), \
                patch.object(self.task, '_probe_story_sub_page', return_value=False), \
                patch.object(self.task, '_push_stages', side_effect=lambda: calls.append('push') or True), \
                patch.object(self.task, '_sweep_stage', side_effect=lambda stage: calls.append(f'sweep:{stage}')):
            self.task._flow_story()
        self.assertEqual(['push', 'sweep:1-11'], calls)

    def test_flow_story_sweeps_configured_stage_without_push(self):
        self.task.config['剧情'] = False
        self.task.config['扫荡'] = True
        self.task.config['扫荡关卡'] = '1-09'
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=Box(10, 10, 20, 20, confidence=1, name='加成奖励妮姬')), \
                patch.object(self.task, 'transition') as transition_mock, \
                patch.object(self.task, '_probe_event_main', return_value=False), \
                patch.object(self.task, '_detail_page_open', return_value=False), \
                patch.object(self.task, '_probe_story_sub_page', return_value=False), \
                patch.object(self.task, '_push_stages', side_effect=AssertionError('剧情关闭不应推图')), \
                patch.object(self.task, '_sweep_stage') as sweep_mock:
            self.task._flow_story()
        sweep_mock.assert_called_once_with('1-09')
        self.assertEqual(['event_stage_page', 'event_main'],
                         [call.args[0] for call in transition_mock.call_args_list])

    def test_target_search_uses_actual_numbers_in_both_directions_and_gaps(self):
        target = self._story_row("1-11")
        for ids, direction in [((4, 5, 6), "down"), ((12, 13, 14), "up"), ((9, 10, 12), "gap")]:
            rows = [self._story_row(f"1-{n:02d}") for n in ids]
            with self.subTest(ids=ids), patch.object(self.task, "_stage_list_box", return_value=object()), \
                    patch.object(self.task, "_stage_layout", return_value=None), \
                    patch.object(self.task, "_stage_rows", side_effect=[rows, [target]]), \
                    patch.object(self.task, "next_frame") as refresh, \
                    patch.object(self.task, "_scroll_list_down", return_value=True) as down, \
                    patch.object(self.task, "_scroll_area", return_value=1) as up, \
                    patch.object(self.task, "_scroll_list_to_top") as top:
                self.assertIs(target, self.task._locate_stage_row("1-11"))
            self.assertEqual(direction == "up", up.called)
            self.assertEqual(direction == "down", down.called)
            self.assertEqual(direction == "gap", refresh.called)
            top.assert_not_called()

    def test_unreliable_numbers_never_direct_scroll(self):
        first = self._story_row("1-06")
        for other in [event_stage.StageRef("1-07", first.box, event_stage.SOURCE_SEQUENCE),
                      self._story_row("1-05"), self._story_row("1-13")]:
            self.assertIsNone(self.task._stage_direction([first, other], "1-11"))

    def _mock_stage_gap(self, screens, blocks):
        box = Box(810, 0, 622, 1228)
        gap = [event_stage.StageRef("1-10", (1180, 375, 1299, 477), event_stage.SOURCE_NUMBER),
               event_stage.StageRef("1-12", (1182, 731, 1297, 833), event_stage.SOURCE_NUMBER)]
        self.enterContext(patch.object(self.task, "_stage_list_box", return_value=box))
        self.enterContext(patch.object(self.task, "_stage_layout", return_value=None))
        self.enterContext(patch.object(self.task, "_stage_rows", side_effect=[gap, gap, *screens]))
        self.enterContext(patch.object(self.task, "next_frame"))
        self.enterContext(patch.object(self.task, "_ocr_region", side_effect=[blocks]))
        self.enterContext(patch.object(self.task, "click_box", side_effect=AssertionError("搜索不应点击关卡")))
        self.enterContext(patch.object(self.task, "swipe", side_effect=AssertionError("未拦截的滑动")))
        return box

    def test_gap_reads_number_before_repeating_full_ocr_or_scrolling(self):
        box = self._mock_stage_gap([], [event_stage.Block("11", 0.99, 999, 588, 1019, 618)])
        with patch.object(self.task, "_scroll_list_to_top") as top, patch.object(self.task, "_scroll_area") as scroll:
            row = self.task._locate_stage_row("1-11")
        self.assertEqual("1-11", row.stage_id)
        self.assertEqual(1009, (row.box[0] + row.box[2]) / 2)
        self.task._stage_rows.assert_called_once_with(box)
        self.task.next_frame.assert_called_once_with()
        top.assert_not_called()
        scroll.assert_not_called()

    def test_gap_after_directional_scroll_reads_new_screen_without_more_swipes(self):
        box = Box(810, 0, 622, 1228)
        before = [self._story_row("1-07"), self._story_row("1-08")]
        after = [event_stage.StageRef("1-10", (1180, 375, 1299, 477), event_stage.SOURCE_NUMBER),
                 event_stage.StageRef("1-12", (1182, 731, 1297, 833), event_stage.SOURCE_NUMBER)]
        number = event_stage.Block("11", 0.98, 999, 588, 1019, 618)
        with patch.object(self.task, "_stage_list_box", return_value=box), \
                patch.object(self.task, "_stage_layout", return_value=None), \
                patch.object(self.task, "_stage_rows", side_effect=[before, after]), \
                patch.object(self.task, "_ocr_region", side_effect=[[number]]), \
                patch.object(self.task, "next_frame"), \
                patch.object(self.task, "_scroll_list_down", side_effect=[True]) as down, \
                patch.object(self.task, "_scroll_area", side_effect=AssertionError("目标已找到")), \
                patch.object(self.task, "_scroll_list_to_top", side_effect=AssertionError("目标已找到")):
            self.assertEqual("1-11", self.task._locate_stage_row("1-11").stage_id)
        down.assert_called_once()

    def test_gap_short_scroll_uses_new_row_without_full_search(self):
        from src.tasks.event._const import _STAGE_SWIPE_START_RATIO, _SWIPE_END_RATIO

        target = event_stage.StageRef("1-11", (965, 640, 1055, 780), event_stage.SOURCE_NUMBER)
        box = self._mock_stage_gap([[target]], [])
        with patch.object(self.task, "_scroll_list_to_top") as top, \
                patch.object(self.task, "_scroll_area", side_effect=[1]) as scroll:
            self.assertIs(target, self.task._locate_stage_row("1-11"))
        top.assert_not_called()
        scroll.assert_called_once()
        gesture, area, start, steps = scroll.call_args.args
        self.assertEqual(self.task._swipe_list_down, gesture)
        self.assertIs(box, area)
        self.assertLess(_SWIPE_END_RATIO, start)
        self.assertLess(start, _STAGE_SWIPE_START_RATIO)
        self.assertEqual(1, steps)

    def test_gap_stuck_falls_back_once_without_guessing(self):
        self._mock_stage_gap([[]], [event_stage.Block("0", 0.7, 999, 588, 1019, 618)])
        with patch.object(self.task, "_scroll_list_to_top") as top, \
                patch.object(self.task, "_scroll_area", side_effect=[0]) as scroll, \
                patch.object(self.task, "_scroll_list_down", side_effect=[False]) as down:
            self.assertIsNone(self.task._locate_stage_row("1-11"))
        top.assert_called_once()
        scroll.assert_called_once()
        down.assert_called_once()

    def test_gap_near_bottom_moves_up_and_ignores_inferred_row(self):
        box = Box(810, 0, 622, 1228)
        gap = [event_stage.StageRef("1-08", (1110, 605, 1210, 705), event_stage.SOURCE_NUMBER),
               event_stage.StageRef("1-10", (1110, 961, 1210, 1061), event_stage.SOURCE_NUMBER)]
        inferred = event_stage.StageRef("1-09", (1110, 700, 1210, 800), event_stage.SOURCE_SEQUENCE)
        with patch.object(self.task, "_ocr_region", side_effect=[[]]), \
                patch.object(self.task, "_scroll_area", side_effect=[1]) as scroll, \
                patch.object(self.task, "_stage_rows", side_effect=[gap, [inferred]]) as read:
            self.assertIsNone(self.task._search_stage_gap(box, gap, "1-09", None))
        scroll.assert_called_once()
        self.assertEqual(self.task._swipe_list_up, scroll.call_args.args[0])
        self.assertEqual([call(box), call(box)], read.call_args_list)

    def test_gap_scroll_discards_rows_if_mode_changed(self):
        self._mock_stage_gap([[self._story_row("1-11")]], [])
        old = np.zeros((16, 48, 3), np.uint8)
        with patch.object(self.task, "_stage_layout", side_effect=[old, old, old + 255]), \
                patch.object(self.task, "_prepare_stage_list") as prepare, \
                patch.object(self.task, "_scroll_area", side_effect=[1]), \
                patch.object(self.task, "_scroll_list_to_top") as top:
            self.assertEqual("1-11", self.task._locate_stage_row("1-11").stage_id)
        prepare.assert_called_once()
        top.assert_called_once()

    def test_stuck_direction_falls_back_once(self):
        rows = [self._story_row("1-04"), self._story_row("1-05")]
        with patch.object(self.task, "_stage_list_box", return_value=object()), \
                patch.object(self.task, "_stage_layout", return_value=None), \
                patch.object(self.task, "_stage_rows", return_value=rows), \
                patch.object(self.task, "_scroll_list_down", return_value=False) as down, \
                patch.object(self.task, "_scroll_list_to_top") as top:
            self.assertIsNone(self.task._locate_stage_row("1-11"))
        top.assert_called_once()
        self.assertEqual(2, down.call_count)

    def test_unlock_keeps_selected_mode_and_discards_old_rows(self):
        old = self._story_row("1-12")
        new = self._story_row("1-05")
        notice = Box(50, 50, 10, 10, name="点击继续")
        with patch.object(self.task, "_stage_list_box", return_value=object()), \
                patch.object(self.task, "_stage_layout", side_effect=[1, 2, 2, 2, 2]), \
                patch.object(self.task, "_region_changed", side_effect=lambda a, b: a != b), \
                patch.object(self.task, "_stage_rows", side_effect=[[old], [new]]) as read, \
                patch.object(self.task, "_unlock_notice", return_value=notice), \
                patch.object(self.task, "click_box") as click, \
                patch.object(self.task, "_wait_outcome", return_value="ready"), \
                patch.object(self.task, "_open_row_for_push", return_value=True) as opened:
            self.assertTrue(self.task._open_pushable_stage())
        click.assert_called_once_with(notice, after_sleep=1)
        self.assertEqual(2, read.call_count)
        opened.assert_called_once_with(new)

    def test_list_after_results_skips_both_waits(self):
        with patch.object(self.task, "_wait_outcome", return_value="list"), \
                patch.object(self.task, "_skip_story_if_present") as story, \
                patch.object(self.task, "_field_changed_stop") as field:
            self.assertEqual("list", self.task._after_story_result())
        story.assert_not_called()
        field.assert_not_called()

    def test_quick_battle_direct_result_and_normal_battle(self):
        for landing, timeout in [("result", 30), ("battle", 240)]:
            with self.subTest(landing=landing), patch.object(self.task, "click_box") as click, \
                    patch.object(self.task, "_wait_quick_landing", return_value=landing), \
                    patch.object(self.task, "wait_battle_finish", return_value=("success", "confirm")) as battle:
                self.assertEqual("success", self.task._run_quick_battle("quick"))
            self.assertEqual(["quick", "confirm"], [c.args[0] for c in click.call_args_list])
            self.assertEqual(timeout, battle.call_args.kwargs["time_out"])

    def test_sweep_rejects_different_detail_before_click(self):
        with patch.object(self.task, "_prepare_stage_list", return_value=None), \
                patch.object(self.task, "_locate_stage_row", return_value=self._story_row("1-11")), \
                patch.object(self.task, "click_box"), patch.object(self.task, "wait_feature", return_value=True), \
                patch.object(self.task, "_detail_stage_id", return_value="1-09"), \
                patch.object(self.task, "save_failure_screenshot") as screenshot, \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()) as recheck, \
                patch.object(self.task, "_close_stage_detail") as close, \
                patch.object(self.task, "_run_quick_battle") as quick:
            self.task._sweep_stage("1-11")
        self.assertTrue(self.task._event_pending)
        self.assertEqual(0.4, recheck.call_args.kwargs["stable"])
        screenshot.assert_called_once_with("扫荡关卡核对")
        close.assert_called_once()
        quick.assert_not_called()

    def test_detail_id_does_not_truncate_ocr_letters(self):
        for text in ("1-1IEVENT", "1-1lEVENT", "1-I1 EVENT", "1-II EVENT", "1-11", "１－１１ＥＶＥＮＴ"):
            with self.subTest(text=text):
                self.assertEqual({"1-11"}, self.task._detail_ids(["歼灭战", text, "27900", "11"]))
        self.assertEqual({"1-01"}, self.task._detail_ids(["1-01 EVENT"]))
        self.assertEqual({"1-07", "1-09"}, self.task._detail_ids(["1-07", "1-09EVENT"]))
        self.assertFalse(self.task._detail_ids(["1-1INVALID", "1-111", "0/5", "11"]))

    def test_story_sweep_then_challenge_from_daily_ocr(self):
        self.task.config["剧情"] = True
        actions = []
        self.enterContext(patch.multiple(
            self.task, is_screen=lambda name: True, _probe_entry=lambda s: s in ("剧情", "挑战", "任务"),
            _entry_locked_skip=lambda label: False, try_step=lambda fn, **kw: fn() or True,
            _enter_stage_page=MagicMock(), _push_stages=lambda: actions.append("推图") or True,
            _prepare_stage_list=lambda: None, _locate_stage_row=lambda stage: self._story_row("1-11"),
            click_box=MagicMock(), wait_feature=MagicMock(return_value=True), _do_minigame=MagicMock(),
            box_of_screen_scaled=MagicMock(), _ocr_region=lambda box: [],
            _wait_outcome=lambda probe, **kw: probe(), _close_stage_detail=lambda: actions.append("关详情"),
            _ensure_event_menu=lambda: actions.append("菜单"), _flow_challenge=lambda: actions.append("挑战"),
            _flow_mission=lambda: actions.append("任务"), save_failure_screenshot=lambda tag: actions.append("截图")))
        for title, pending in (("1-1IEVENT", False), ("1-09 EVENT", True), ("EVENT", True)):
            self.task._event_pending = False
            actions.clear()
            with self.subTest(title=title), \
                    patch.object(self.task, "ocr", return_value=[Box(1, 2, 3, 4, name=title)]), \
                    patch.object(self.task, "_sweep_button", return_value=False) as button, \
                    patch.object(self.task, "_optional_box", return_value=self._sweep_quick_box()), \
                    patch.object(self.task, "_run_quick_battle") as quick:
                self.task._run_event_subflows()
                self.assertEqual(["推图"] + (["截图"] if pending else []) + ["关详情", "菜单", "挑战", "任务"], actions)
                self.assertEqual(pending, self.task._event_pending)
                self.assertEqual(not pending, button.called)
                quick.assert_not_called()

    def test_sweep_delayed_enable_and_no_ticket_ocr(self):
        clock = [0.0]
        def poll(condition, **kwargs):
            for t in (0.0, 0.6, 1.2, 2.0, 2.9):
                clock[0] = t
                if value := condition():
                    return value
            return None

        with patch("src.tasks.base._screen.time") as timer, patch.object(self.task, "wait_until", side_effect=poll), \
                patch.object(self.task, "_detail_page_open", return_value=True), \
                patch.object(self.task, "_list_area_frame", return_value=np.ones((8, 10, 3), np.uint8)), \
                patch.object(self.task, "ocr", return_value=[Box(1, 1, 2, 2, name="快速战斗")]) as ocr, \
                patch.object(self.task, "is_feature_enabled", side_effect=[False, False, True, True, True]):
            timer.monotonic.side_effect = lambda: clock[0]
            self.assertTrue(self.task._sweep_button(self._sweep_quick_box()))
        for check in ocr.call_args_list:
            self.assertIsNotNone(check.kwargs["match"].search("快速战斗"))
            self.assertIsNone(check.kwargs["match"].search("0/5"))

    @unittest.skipUnless(os.path.exists("ok_templates/event_smol_03.png"), "未检出活动详情截图")
    def test_stage_detail_id_from_fixed_frame(self):
        self.set_image("ok_templates/event_smol_03.png")
        self.assertTrue(self.task._detail_page_open())
        self.assertEqual("1-11", self.task._detail_stage_id())

    def test_quick_landing_single_frame(self):
        for target in ("count", "battle", "result", None):
            with patch.object(self.task, "find_one", return_value=object() if target == "count" else None), \
                    patch.object(self.task, "_in_battle_page", return_value=target == "battle"), \
                    patch.object(self.task, "_victory_settle_still_visible", return_value=target == "result"):
                self.assertEqual(target, self.task._quick_landing())

    def test_unlock_requires_continue_and_ignores_ticket_text(self):
        for count in ("0/5", "5/5", "???", ""):
            notice = Box(100, 80, 20, 20, name="点击继续。")
            words = [Box(1, 2, 3, 4, name=count), Box(1, 2, 3, 4, name="Hard难度开启"), notice]
            with patch.object(self.task, "ocr", return_value=words):
                self.assertIs(notice, self.task._unlock_notice())

    def test_mission_disabled_tinted_button_and_cleared(self):
        button = np.full((80, 200, 3), (20, 65, 90), dtype=np.uint8)
        button[20:60, 60:140] = 245
        self.assertTrue(self.task._dim_claim_button(button))
        button[:] = (0, 210, 240)
        button[20:60, 60:140] = 0
        self.assertFalse(self.task._dim_claim_button(button))
        with patch.object(self.task, "_list_area_frame", return_value=button), \
                patch.object(self.task, "_optional_box", return_value=None), \
                patch.object(self.task, "ocr", return_value=[Box(1, 1, 1, 1, name="CLEARED")]), \
                patch.object(self.task, "_find_claim_all", return_value=self._claim_all_box()), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "_wait_outcome", return_value="inactive"), \
                patch.object(self.task, "click_box") as click:
            self.task._claim_mission_rewards()
        click.assert_not_called()

    def test_mission_delayed_overlay_and_two_claims(self):
        def settle(condition, **kwargs):
            kwargs["pre_action"]()
            return condition()

        with patch.object(self.task, "_mission_feedback", return_value=("active", None)), \
                patch.object(self.task, "_find_claim_all", return_value=self._claim_all_box()), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, True, False]), \
                patch.object(self.task, "_claim_all_claimable", side_effect=[True, False]), \
                patch.object(self.task, "_close_claim_overlay", side_effect=[False, True]) as overlay, \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "wait_until", side_effect=settle), \
                patch.object(self.task, "_report_result") as report:
            self.task._claim_mission_rewards("daily")
        report.assert_called_once_with("活动每日任务奖励", "已完成")
        self.assertEqual(2, click.call_count)
        self.assertEqual([call(time_out=1), call(time_out=1)], overlay.call_args_list)
        self.assertFalse(self.task._event_pending)

    def test_mission_badges_are_scoped_to_active_tab(self):
        region = Box(926, 276, 708, 70)
        dot = Box(1185, 290, 12, 12)
        with patch.object(self.task, "_optional_box", return_value=region), \
                patch.object(self.task, "find_red_dot", side_effect=lambda box, **kw: dot if box.x <= dot.x < box.x + box.width else None):
            self.assertTrue(self.task._mission_badge("daily"))
            self.assertFalse(self.task._mission_badge("challenge"))

    def test_single_cleared_row_does_not_complete_challenge_tab(self):
        button = np.full((80, 200, 3), 200, dtype=np.uint8)
        with patch.object(self.task, "_list_area_frame", return_value=button), \
                patch.object(self.task, "_mission_snapshot", return_value=button), \
                patch.object(self.task, "ocr", return_value=[Box(1, 1, 1, 1, name="CLEARED")]):
            state, _ = self.task._mission_feedback(self._claim_all_box(), "challenge")
        self.assertEqual("active", state)

    @staticmethod
    def _tinted_achievement_button():
        crop = np.full((40, 100, 3), (80, 120, 135), np.uint8)
        crop[:4] = 71
        crop[-4:] = 191
        return crop

    def test_already_settled_achievements_skip_first_click_after_stable_check(self):
        crop = self._tinted_achievement_button()
        frame = np.zeros((48, 64, 3), np.uint8)
        goals = [Box(0, 0, 1, 1, name=s) for s in ("完成36个成就", "1-1 EVENT通关1次", "CLEAR")]

        def verify(probe, **kwargs):
            self.assertEqual(0.6, kwargs["stable"])
            self.assertEqual("inactive", probe())
            return probe()

        with patch.object(self.task, "_find_claim_all", return_value=self._claim_all_box()), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "_list_area_frame", return_value=crop), \
                patch.object(self.task, "_mission_snapshot", return_value=frame), \
                patch.object(self.task, "_mission_badge", return_value=False) as badge, \
                patch.object(self.task, "ocr", side_effect=[[], goals] * 3), \
                patch.object(self.task, "_wait_outcome", side_effect=verify) as wait, \
                patch.object(self.task, "click_box", side_effect=AssertionError("已领完成就不应点击")), \
                patch.object(self.task, "_report_result") as report:
            self.task._claim_mission_rewards("challenge")
        wait.assert_called_once()
        self.assertEqual([call("challenge")] * 3, badge.call_args_list)
        report.assert_called_once_with("活动成就奖励", "无需执行")
        self.assertFalse(self.task._event_pending)

    def test_tinted_achievement_cannot_skip_on_ambiguous_evidence(self):
        crop = self._tinted_achievement_button()
        goals = [Box(0, 0, 1, 1, name=s) for s in ("1-2通关1次", "1-3通关1次")]
        claim = Box(0, 0, 1, 1, name="领取奖励")
        for role, badge, rows in (("challenge", True, goals), ("challenge", None, goals),
                                  ("challenge", False, goals[:1]), ("challenge", False, [*goals, claim]),
                                  ("daily", False, goals)):
            with self.subTest(role=role, badge=badge, rows=rows), \
                    patch.object(self.task, "_list_area_frame", return_value=crop), \
                    patch.object(self.task, "_mission_snapshot", return_value=crop), \
                    patch.object(self.task, "_mission_badge", return_value=badge), \
                    patch.object(self.task, "ocr", side_effect=[[], rows]):
                state, _ = self.task._mission_feedback(self._claim_all_box(), role)
                self.assertEqual("active", state)

    def test_achievement_recheck_does_not_commit_a_changed_panel(self):
        first = np.zeros((48, 64, 3), np.uint8)
        changed = np.full_like(first, 125)
        with patch.object(self.task, "_find_claim_all", return_value=self._claim_all_box()), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "_mission_feedback", side_effect=[("inactive", first), ("inactive", changed)]), \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()), \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "_report_result") as report:
            self.task._claim_mission_rewards("challenge")
        click.assert_not_called()
        report.assert_called_once_with("活动成就奖励", "未完成")
        self.assertTrue(self.task._event_pending)

    def test_achievement_recheck_claims_at_new_position_if_button_lights_up(self):
        old = self._claim_all_box()
        new = Box(1233, 1092, 85, 31, name="全部领取")
        panel = np.zeros((48, 64, 3), np.uint8)
        with patch.object(self.task, "_find_claim_all", side_effect=[old, old, new, new]), \
                patch.object(self.task, "is_feature_enabled", side_effect=[True, False]), \
                patch.object(self.task, "_mission_feedback", side_effect=[
                    ("inactive", panel), ("active", panel), ("active", panel)]), \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()), \
                patch.object(self.task, "_wait_mission_claim", side_effect=[True]), \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "_report_result") as report:
            self.task._claim_mission_rewards("challenge")
        click.assert_called_once_with(new, after_sleep=1)
        report.assert_called_once_with("活动成就奖励", "已完成")
        self.assertFalse(self.task._event_pending)

    def test_challenge_two_rewards_then_stable_completed_rows(self):
        first = np.zeros((48, 64, 3), np.uint8)
        after = np.full_like(first, 125)
        rows = [Box(1, 1, 20, 20, name=name) for name in ("【STORYINormal】1-2 EVENT通关1次",
                                                           "【STORYINormal】1-3 EVENT通关1次", "LEA", "全部领取")]

        def settle(condition, **kwargs):
            kwargs["pre_action"]()
            return True

        with patch.object(self.task, "_mission_feedback", side_effect=[("active", first), ("active", after), ("active", after)]), \
                patch.object(self.task, "_mission_snapshot", return_value=after), \
                patch.object(self.task, "_mission_badge", return_value=False), \
                patch.object(self.task, "ocr", return_value=rows), \
                patch.object(self.task, "_find_claim_all", return_value=self._claim_all_box()), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "_close_claim_overlay", side_effect=[True, True]), \
                patch.object(self.task, "wait_until", side_effect=settle), \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()) as verify, \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "_report_result") as report:
            self.task._claim_mission_rewards("challenge")
        self.assertEqual(2, click.call_count)
        self.assertEqual(0.6, verify.call_args.kwargs["stable"])
        report.assert_called_once_with("活动成就奖励", "已完成")
        self.assertFalse(self.task._event_pending)

    def test_achievement_needs_readable_rows_and_no_remaining_claim(self):
        frame = np.ones((48, 64, 3), np.uint8)
        goals = [Box(1, 1, 2, 3, name=name) for name in ("1-2通关1次", "1-3通关1次")]
        with patch.object(self.task, "_mission_snapshot", return_value=frame), \
                patch.object(self.task, "_mission_badge", side_effect=[True, None, False, False]), \
                patch.object(self.task, "ocr", side_effect=[[], [*goals, Box(1, 2, 3, 4, name="领取奖励")]]):
            for _ in range(4):
                self.assertIsNone(self.task._achievement_settled(frame))

    def test_mission_unchanged_stops_after_two_clicks_and_keeps_pending(self):
        frame = np.zeros((48, 64, 3), np.uint8)
        with patch.object(self.task, "_mission_feedback", return_value=("active", frame)), \
                patch.object(self.task, "is_feature_enabled", return_value=True), \
                patch.object(self.task, "_find_claim_all", return_value=self._claim_all_box()), \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "wait_until", return_value=True):
            self.task._claim_mission_rewards()
        self.assertEqual(2, click.call_count)
        self.assertTrue(self.task._event_pending)

    def test_event_pending_does_not_commit_done(self):
        event = _fake_event("key1", "活动A", "https://cdn/x.png")
        def pending(_):
            self.task._event_pending = True
            return True

        with patch.object(self.task, "_enter_and_probe", side_effect=pending), \
                patch.object(self.task, "_recover_to_lobby", return_value=True):
            self.task._handle_event_card(event, object())
        self.assertFalse(self.task.is_done(event_done_key(event_identity("key1")), "day"))

    def test_locate_stage_row_uses_current_screen_without_scrolling(self):
        box = Box(950, 342, 729, 867, confidence=1, name='stage_list')
        with patch.object(self.task, '_stage_list_box', return_value=box), \
                patch.object(self.task, '_stage_rows', return_value=[self._story_row('1-11')]), \
                patch.object(self.task, '_scroll_list_to_top', side_effect=AssertionError('当前屏命中不应滚动')), \
                patch.object(self.task, '_scroll_list_down', side_effect=AssertionError('当前屏命中不应滚动')):
            row = self.task._locate_stage_row('1-11')
        self.assertEqual('1-11', row.stage_id)

    def test_locate_stage_row_scrolls_when_absent_from_current_screen(self):
        from src.tasks.event._const import _STAGE_SWIPE_START_RATIO
        box = Box(950, 342, 729, 867, confidence=1, name='stage_list')
        screens = [[self._story_row('1-06')], [self._story_row('1-06')], [self._story_row('1-07')]]
        with patch.object(self.task, '_stage_list_box', return_value=box), \
                patch.object(self.task, '_stage_rows', side_effect=screens), \
                patch.object(self.task, '_scroll_list_to_top') as top_mock, \
                patch.object(self.task, '_scroll_list_down', return_value=True) as down_mock:
            row = self.task._locate_stage_row('1-07')
        self.assertEqual('1-07', row.stage_id)
        top_mock.assert_called_once_with(box, _STAGE_SWIPE_START_RATIO)
        down_mock.assert_called_once_with(1, box, _STAGE_SWIPE_START_RATIO)

    def test_locate_stage_row_returns_none_after_full_scan(self):
        box = Box(950, 342, 729, 867, confidence=1, name='stage_list')
        with patch.object(self.task, '_stage_list_box', return_value=box), \
                patch.object(self.task, '_stage_rows', return_value=[self._story_row('1-01')]), \
                patch.object(self.task, '_scroll_list_to_top'), \
                patch.object(self.task, '_scroll_list_down', return_value=False) as down_mock:
            self.assertIsNone(self.task._locate_stage_row('1-11'))
        self.assertEqual(1, down_mock.call_count)

    def test_locate_stage_row_returns_none_without_region(self):
        with patch.object(self.task, '_stage_list_box', return_value=None):
            self.assertIsNone(self.task._locate_stage_row('1-11'))

    def _sweep_quick_box(self):
        return Box(1343, 1223, 34, 30, confidence=1, name='box_stage_detail_quick_battle')

    def _mock_sweep_detail(self):
        self.enterContext(patch.object(self.task, "_wait_outcome",
                                       side_effect=lambda probe, **kw: "detail" if self.task._detail_page_open() else "list"))
        self.enterContext(patch.object(self.task, '_prepare_stage_list', return_value=None))
        self.enterContext(patch.object(self.task, '_detail_stage_id', return_value='1-11'))
        self.enterContext(patch.object(self.task, '_sweep_button', side_effect=lambda box: self.task.is_feature_enabled(box)))
        self.enterContext(patch.object(self.task, '_wait_quick_landing', return_value='count'))

    def test_sweep_stage_selects_max_once_and_closes_detail_after_success(self):
        self._mock_sweep_detail()
        from src.tasks.event._const import _SWEEP_START_BOX
        row = self._story_row('1-11')
        quick_box = self._sweep_quick_box()
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        max_btn = Box(1424, 991, 75, 44, confidence=1, name='custom_quick_battle_max')
        with patch.object(self.task, '_locate_stage_row', return_value=row) as locate_mock, \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_feature') as wait_feature_mock, \
                patch.object(self.task, '_optional_box', return_value=quick_box), \
                patch.object(self.task, 'is_feature_enabled', return_value=True) as enabled_mock, \
                patch.object(self.task, 'find_one', return_value=max_btn), \
                patch.object(self.task, 'wait_battle_finish', return_value=('success', confirm)) as battle_mock, \
                patch.object(self.task, 'wait_click_feature') as close_mock, \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.task._sweep_stage('1-11')
        locate_mock.assert_called_once_with('1-11')
        assert_any_call_semantic(click_mock, quick_box)
        assert_any_call_semantic(click_mock, max_btn)
        assert_any_call_semantic(click_mock, _SWEEP_START_BOX)
        assert_any_call_semantic(click_mock, confirm)
        battle_mock.assert_called_once()
        enabled_mock.assert_called_once_with(quick_box)
        self.assertEqual(['stage_detail_close'],
                         [call.args[0] for call in wait_feature_mock.call_args_list])
        assert_called_once_semantic(close_mock, 'stage_detail_close', raise_if_not_found=True)
        assert_called_once_semantic(assert_mock, 'event_stage_page')
        self.assertFalse(self.task._event_pending)

    def test_sweep_stage_missing_row_skips(self):
        self._mock_sweep_detail()
        with patch.object(self.task, '_locate_stage_row', return_value=None), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('未定位到关卡不应点击')):
            self.task._sweep_stage('1-07')

    def test_sweep_stage_skips_when_detail_page_missing(self):
        self._mock_sweep_detail()
        row = self._story_row('1-11')
        with patch.object(self.task, '_locate_stage_row', return_value=row), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_feature', return_value=False), \
                patch.object(self.task, '_optional_box', side_effect=AssertionError('未进详情页不应判快速战斗')), \
                patch.object(self.task, 'wait_click_feature', side_effect=AssertionError('仍在列表页不应关详情页')):
            self.task._sweep_stage('1-11')
        self.assertEqual('event_stage_1-11', click_mock.call_args.args[0].name)

    def test_sweep_stage_missing_quick_region_skips(self):
        self._mock_sweep_detail()
        row = self._story_row('1-11')
        with patch.object(self.task, '_locate_stage_row', return_value=row), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_feature'), \
                patch.object(self.task, '_optional_box', return_value=None), \
                patch.object(self.task, 'is_feature_enabled', side_effect=AssertionError('区域缺失不应判态')), \
                patch.object(self.task, 'wait_click_feature') as close_mock, \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.task._sweep_stage('1-11')
        self.assertEqual('event_stage_1-11', click_mock.call_args.args[0].name)
        assert_called_once_semantic(close_mock, 'stage_detail_close', raise_if_not_found=True)
        assert_called_once_semantic(assert_mock, 'event_stage_page')

    def test_sweep_stage_stops_after_success_even_if_max_missing(self):
        self._mock_sweep_detail()
        from src.tasks.event._const import _SWEEP_START_BOX
        row = self._story_row('1-11')
        quick_box = self._sweep_quick_box()
        confirm = Box(100, 100, 20, 10, confidence=1, name='confirm')
        close_btn = Box(1199, 544, 34, 34, confidence=1, name='stage_detail_close')

        def find_one(feature, **kwargs):
            return close_btn if feature == 'stage_detail_close' else None

        with patch.object(self.task, '_locate_stage_row', return_value=row), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_feature') as wait_feature_mock, \
                patch.object(self.task, '_optional_box', return_value=quick_box), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, 'find_one', side_effect=find_one), \
                patch.object(self.task, 'wait_battle_finish', return_value=('success', confirm)), \
                patch.object(self.task, 'wait_click_feature') as close_mock, \
                patch.object(self.task, 'assert_screen'):
            self.task._sweep_stage('1-11')
        wait_feature_mock.assert_called_once()
        clicked = [call.args[0] for call in click_mock.call_args_list]
        self.assertIn(_SWEEP_START_BOX, clicked)
        assert_any_call_semantic(click_mock, confirm)
        close_mock.assert_called_once()
        self.assertEqual(1, clicked.count(_SWEEP_START_BOX))
        self.assertFalse(self.task._event_pending)

    def test_sweep_stage_ignores_row_status(self):
        self._mock_sweep_detail()
        row = self._story_row('1-11')
        with patch.object(self.task, '_locate_stage_row', return_value=row), \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'wait_feature'), \
                patch.object(self.task, '_optional_box', return_value=self._sweep_quick_box()), \
                patch.object(self.task, 'is_feature_enabled', return_value=False), \
                patch.object(self.task, 'wait_click_feature') as close_mock, \
                patch.object(self.task, 'assert_screen') as assert_mock:
            self.task._sweep_stage('1-11')
        self.assertEqual('event_stage_1-11', click_mock.call_args.args[0].name)
        assert_called_once_semantic(close_mock, 'stage_detail_close', raise_if_not_found=True)
        assert_called_once_semantic(assert_mock, 'event_stage_page')

    def test_sweep_stage_timeout_raises(self):
        self._mock_sweep_detail()
        row = self._story_row('1-11')
        with patch.object(self.task, '_locate_stage_row', return_value=row), \
                patch.object(self.task, 'click_box'), \
                patch.object(self.task, 'wait_feature'), \
                patch.object(self.task, '_optional_box', return_value=self._sweep_quick_box()), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, 'wait_battle_finish', return_value=(None, None)), \
                patch.object(self.task, 'assert_screen', side_effect=AssertionError('超时不应继续')):
            self.assertRaises(WaitFailedException, self.task._sweep_stage, '1-11')

    def test_sweep_stage_does_not_relocate_after_returning_to_list(self):
        self._mock_sweep_detail()
        row = self._story_row('1-11')
        quick_box = self._sweep_quick_box()
        for result, pending in [('success', False), ('failed', True)]:
            with self.subTest(result=result), \
                    patch.object(self.task, '_locate_stage_row', side_effect=[row]) as locate_mock, \
                    patch.object(self.task, 'click_box') as click_mock, \
                    patch.object(self.task, 'wait_feature', return_value=True), \
                    patch.object(self.task, '_optional_box', return_value=quick_box), \
                    patch.object(self.task, 'is_feature_enabled', return_value=True) as enabled_mock, \
                    patch.object(self.task, '_run_quick_battle', return_value=result) as battle_mock, \
                    patch.object(self.task, '_detail_page_open', return_value=False), \
                    patch.object(self.task, '_close_stage_detail') as close_mock:
                self.task._event_pending = False
                self.task._sweep_stage('1-11')
                locate_mock.assert_called_once_with('1-11')
                click_mock.assert_called_once()
                enabled_mock.assert_called_once_with(quick_box)
                battle_mock.assert_called_once_with(quick_box, label='扫荡 1-11')
                close_mock.assert_not_called()
                self.assertEqual(pending, self.task._event_pending)

    def test_is_completed_scope(self):
        event = _fake_event('key1', '活动A', 'https://cdn/x.png')
        with patch.object(event_calendar, 'load_snapshot', return_value=None):
            self.assertFalse(self.task.is_completed())
        with patch.object(event_calendar, 'load_snapshot', return_value=_snapshot([event])):
            self.assertFalse(self.task.is_completed())
            self.task.mark_done(event_done_key(event_identity('key1')), 'day')
            self.assertTrue(self.task.is_completed())

    def _minigame_entry(self):
        return Box(60, 10, 30, 10, confidence=1, name='小游戏')

    def _minigame_boxes(self):
        return {
            'box_event_minigame_score': Box(1120, 29, 324, 72, confidence=1, name='score'),
            'event_minigame_pause': Box(1596, 42, 46, 43, confidence=1, name='pause'),
            'box_event_minigame_mission_claim': Box(1170, 1250, 35, 33, confidence=1, name='全部领取'),
        }

    def test_do_minigame_skipped_when_disabled(self):
        self.task.config['小游戏'] = False
        with patch.object(self.task, '_probe_entry', side_effect=AssertionError('关闭时不应探测')), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('关闭时不应执行')):
            self.task._do_minigame()

    def test_do_minigame_skipped_when_identity_unknown(self):
        self.task.config['小游戏'] = True
        self.task._event_identity = None
        with patch.object(self.task, '_probe_entry', side_effect=AssertionError('身份未知不应探测')), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('身份未知不应执行')):
            self.task._do_minigame()

    def test_do_minigame_skipped_when_event_not_registered(self):
        self.task.config['小游戏'] = True
        self.task._event_identity = 'SOMEOTHEREVENT'
        with patch.object(self.task, '_probe_entry', side_effect=AssertionError('未接入不应探测')), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('未接入不应执行')):
            self.task._do_minigame()

    def test_do_minigame_skipped_when_probe_missing(self):
        self.task.config['小游戏'] = True
        self.task._event_identity = 'COINRUSHSHOWDOWN'
        with patch.object(self.task, '_probe_entry', return_value=False), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('探测不到不应执行')):
            self.task._do_minigame()

    def test_do_minigame_skips_locked_entry(self):
        self.task.config['小游戏'] = True
        self.task._event_identity = 'COINRUSHSHOWDOWN'
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, '_entry_locked_skip', return_value=True), \
                patch.object(self.task, 'try_step', side_effect=AssertionError('锁定入口不应执行')):
            self.task._do_minigame()

    def test_do_minigame_runs_registered_flow(self):
        self.task.config['小游戏'] = True
        self.task._event_identity = 'COINRUSHSHOWDOWN'
        with patch.object(self.task, '_probe_entry', return_value=True), \
                patch.object(self.task, '_entry_locked_skip', return_value=False), \
                patch.object(self.task, 'try_step', side_effect=lambda fn, **kw: fn() or True), \
                patch.object(self.task, '_flow_minigame') as flow_mock:
            self.task._do_minigame()
        flow_mock.assert_called_once()

    def test_flow_minigame_entry_click_ineffective_stops(self):
        entry = self._minigame_entry()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'transition', side_effect=WaitFailedException('未进入小游戏')), \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, '_start_minigame_run', side_effect=AssertionError('不应开局')):
            self.task._flow_minigame()

    def test_flow_minigame_entry_failed_on_other_screen_raises(self):
        entry = self._minigame_entry()
        with patch.object(self.task, '_nav_to_event_main'), \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'transition', side_effect=WaitFailedException('未进入小游戏')), \
                patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, '_start_minigame_run', side_effect=AssertionError('不应开局')):
            self.assertRaises(WaitFailedException, self.task._flow_minigame)

    def test_flow_minigame_reaches_target_then_quick_finishes_and_claims(self):
        from src.tasks.event import _minigame as minigame

        entry = self._minigame_entry()
        boxes = self._minigame_boxes()
        back = Box(30, 1345, 40, 40, confidence=1, name='返回')
        state = {'screen': 'event_minigame_main'}
        clicks = []
        features = []

        def is_screen(name):
            return name == state['screen']

        def click_box(box, **kwargs):
            clicks.append(box)
            name = box if isinstance(box, str) else box.name
            if name == 'box_event_minigame_enter':
                state['screen'] = 'event_minigame_select'
            elif name == 'event_minigame_start':
                state['screen'] = 'event_minigame_play'
            elif name == 'pause':
                state['screen'] = 'event_minigame_pause_dialog'
            elif name == 'box_event_minigame_quick_finish':
                state['screen'] = 'event_minigame_result'
            elif name == 'box_event_minigame_result_back':
                state['screen'] = 'event_minigame_main'
            elif name == '返回':
                state['screen'] = 'event_minigame_exit_confirm'

        def wait_click_feature(feature, **kwargs):
            features.append(feature)
            if feature == 'event_minigame_mission':
                state['screen'] = 'event_minigame_mission_popup'
            elif feature == 'event_minigame_mission_close':
                state['screen'] = 'event_minigame_main'
            elif feature == 'event_minigame_exit_confirm':
                state['screen'] = 'event_main'

        def wait_until(condition, **kwargs):
            return condition()

        with patch.object(minigame, '_MINIGAME_SCORE_INTERVAL', 0.0), \
                patch.object(self.task, '_nav_to_event_main') as nav_mock, \
                patch.object(self.task, '_entry_box', return_value=entry), \
                patch.object(self.task, 'transition') as transition_mock, \
                patch.object(self.task, 'is_screen', side_effect=is_screen), \
                patch.object(self.task, 'click_box', side_effect=click_box), \
                patch.object(self.task, 'click_relative') as tap_mock, \
                patch.object(self.task, 'next_frame'), \
                patch.object(self.task, '_optional_box', side_effect=lambda name: boxes.get(name)), \
                patch.object(self.task, 'ocr', return_value=[Box(0, 0, 9, 9, confidence=1, name='7,500')]) as ocr_mock, \
                patch.object(self.task, 'wait_until', side_effect=wait_until), \
                patch.object(self.task, 'wait_click_feature', side_effect=wait_click_feature), \
                patch.object(self.task, 'is_box_highlighted', side_effect=[True, False]) as highlighted_mock, \
                patch.object(self.task, '_close_claim_overlay') as overlay_mock, \
                patch.object(self.task, '_find_back_button', return_value=back):
            self.task._flow_minigame()

        nav_mock.assert_called_once()
        assert_called_once_semantic(transition_mock, 'event_minigame_main', box=entry)
        self.assertEqual(['box_event_minigame_enter', 'event_minigame_start', 'pause',
                          'box_event_minigame_quick_finish', 'box_event_minigame_result_back', '全部领取', '返回'],
                         [box if isinstance(box, str) else box.name for box in clicks])
        self.assertEqual(['event_minigame_mission', 'event_minigame_mission_close', 'event_minigame_exit_confirm'],
                         features)
        tap_mock.assert_called_once()
        ocr_mock.assert_called_once()
        self.assertEqual(2, highlighted_mock.call_count)
        self.assertEqual(2, overlay_mock.call_count)

    def test_play_minigame_run_stops_when_leaving_stage(self):
        with patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, 'click_relative', side_effect=AssertionError('已离开关卡不应再点')):
            self.assertFalse(self.task._play_minigame_run())

    def test_play_minigame_run_returns_true_on_target_score(self):
        from src.tasks.event import _minigame as minigame
        with patch.object(minigame, '_MINIGAME_SCORE_INTERVAL', 0.0), \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, 'click_relative') as tap_mock, \
                patch.object(self.task, 'next_frame'), \
                patch.object(self.task, '_minigame_score', return_value=4000):
            self.assertTrue(self.task._play_minigame_run())
        tap_mock.assert_called_once()

    def test_play_minigame_run_returns_true_on_timeout(self):
        from src.tasks.event import _minigame as minigame
        with patch.object(minigame, '_MINIGAME_PLAY_TIMEOUT', 0.0), \
                patch.object(self.task, 'is_screen', return_value=True), \
                patch.object(self.task, 'click_relative', side_effect=AssertionError('超时后不应再点')):
            self.assertTrue(self.task._play_minigame_run())

    def test_minigame_score_parses_thousands_separator(self):
        boxes = self._minigame_boxes()
        with patch.object(self.task, '_optional_box', side_effect=lambda name: boxes.get(name)), \
                patch.object(self.task, 'ocr', return_value=[Box(0, 0, 9, 9, confidence=1, name='7,500')]):
            self.assertEqual(7500, self.task._minigame_score())
        with patch.object(self.task, '_optional_box', side_effect=lambda name: boxes.get(name)), \
                patch.object(self.task, 'ocr', return_value=[Box(0, 0, 9, 9, confidence=1, name='BEAT')]):
            self.assertIsNone(self.task._minigame_score())
        with patch.object(self.task, '_optional_box', return_value=None):
            self.assertIsNone(self.task._minigame_score())

    def test_claim_minigame_mission_rewards_stops_when_popup_closed(self):
        boxes = self._minigame_boxes()
        with patch.object(self.task, '_optional_box', side_effect=lambda name: boxes.get(name)), \
                patch.object(self.task, 'is_screen', return_value=False) as screen_mock, \
                patch.object(self.task, 'is_box_highlighted', side_effect=AssertionError('弹窗不在不应判态')), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('弹窗不在不应点击')):
            self.task._claim_minigame_mission_rewards()
        screen_mock.assert_called_once_with('event_minigame_mission_popup')

    def test_back_to_minigame_main_retries_when_click_swallowed(self):
        checks = []

        def is_screen(name):
            if name != 'event_minigame_main':
                return False
            checks.append(1)
            return len(checks) > 1

        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'is_screen', side_effect=is_screen), \
                patch.object(self.task, 'wait_until', side_effect=lambda condition, **kwargs: condition()):
            self.task._back_to_minigame_main()
        self.assertEqual(2, click_mock.call_count)
        self.assertEqual('box_event_minigame_result_back', click_mock.call_args_list[1].args[0])

    def test_back_to_minigame_main_gives_up_after_attempts(self):
        from src.tasks.event._const import _MINIGAME_BACK_ATTEMPTS
        with patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'is_screen', return_value=False), \
                patch.object(self.task, 'wait_until', side_effect=lambda condition, **kwargs: condition()):
            self.assertRaises(WaitFailedException, self.task._back_to_minigame_main)
        self.assertEqual(_MINIGAME_BACK_ATTEMPTS, click_mock.call_count)

    @unittest.skipUnless(os.path.exists('ok_templates/event_minigame_tcr_07.png'),
                         '缺少实机截图（ok_templates 子模块未检出）')
    def test_minigame_main_screen_on_real_screenshot(self):
        self.set_image('ok_templates/event_minigame_tcr_07.png')
        self.assertTrue(self.task.is_screen('event_minigame_main'))
        self.set_image('ok_templates/event_minigame_tcr_03.png')
        self.assertFalse(self.task.is_screen('event_minigame_main'))
        self.set_image('ok_templates/event_big_main_01.png')
        self.assertFalse(self.task.is_screen('event_minigame_main'))

    def test_is_box_highlighted_splits_yellow_and_brown(self):
        frame = np.zeros((80, 200, 3), dtype=np.uint8)
        frame[:, :100] = (0, 220, 255)
        frame[:, 100:] = (0, 67, 200)
        with patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=frame):
            self.assertTrue(self.task.is_box_highlighted(Box(0, 0, 100, 80)))
            self.assertFalse(self.task.is_box_highlighted(Box(100, 0, 100, 80)))
        with patch.object(type(self.task), 'frame', new_callable=PropertyMock, return_value=None):
            self.assertFalse(self.task.is_box_highlighted(Box(0, 0, 10, 10)))


if __name__ == '__main__':
    unittest.main()
