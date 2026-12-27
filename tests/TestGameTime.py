import datetime
import os
import unittest
from unittest.mock import patch

from ok.test.TaskTestCase import TaskTestCase

from src import game_time
from src.tasks.HarvestTask import HarvestTask
from tests.support.offline import config

_TEST_CONFIG_DIR = os.path.join('dev_tools', 'test_configs')


class TestDayResetTime(unittest.TestCase):
    _BEIJING_TZ = datetime.timezone(datetime.timedelta(hours=8))

    @staticmethod
    def _game(day, hour, minute=0):
        return int(datetime.datetime(2026, 9, day, hour, minute, tzinfo=game_time.GAME_TZ).timestamp())

    def test_official_timezone_and_reset_hour(self):
        self.assertEqual(datetime.timedelta(hours=9), game_time.GAME_TZ.utcoffset(None))
        self.assertEqual(5, game_time.DAY_RESET_HOUR)

    def test_reset_time_is_today_5am_after_reset(self):
        self.assertEqual(self._game(27, 5), game_time.day_reset_time(self._game(27, 5)))
        self.assertEqual(self._game(27, 5), game_time.day_reset_time(self._game(27, 23, 59)))

    def test_reset_time_is_previous_5am_before_reset(self):
        self.assertEqual(self._game(26, 5), game_time.day_reset_time(self._game(27, 4, 59)))

    def test_reset_hour_is_4am_beijing(self):
        beijing_4am = int(datetime.datetime(2026, 9, 27, 4, 0, tzinfo=self._BEIJING_TZ).timestamp())
        self.assertEqual(beijing_4am, self._game(27, 5))
        self.assertEqual(beijing_4am, game_time.day_reset_time(beijing_4am))


class TestDoneStateBoundary(TaskTestCase):
    task_class = HarvestTask
    task: HarvestTask

    config = config

    def setUp(self):
        os.makedirs(_TEST_CONFIG_DIR, exist_ok=True)
        self.task.config.config_file = os.path.join(_TEST_CONFIG_DIR, 'HarvestTask.json')
        self.task.config.reset_to_default()
        self.task.config['_execution_states'] = {}
        patcher = patch.object(self.task, '_in_debug', return_value=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def _at(day, hour, minute=0):
        return datetime.datetime(2026, 9, day, hour, minute, tzinfo=game_time.GAME_TZ)

    def test_day_period_rolls_over_at_5am_official(self):
        with patch.object(type(self.task), '_now_game', return_value=self._at(27, 4, 59)):
            self.task.mark_done('probe', 'day')
            self.assertTrue(self.task.is_done('probe', 'day'))
        with patch.object(type(self.task), '_now_game', return_value=self._at(27, 5, 0)):
            self.assertFalse(self.task.is_done('probe', 'day'))

    def test_legacy_beijing_offset_record_matches_by_instant(self):
        self.task.config['_execution_states'] = {'probe': '2026-09-27T04:30:00+08:00'}
        with patch.object(type(self.task), '_now_game', return_value=self._at(27, 6, 0)):
            self.assertTrue(self.task.is_done('probe', 'day'))

    def test_week_period_rolls_over_tuesday_5am_official(self):
        with patch.object(type(self.task), '_now_game', return_value=self._at(28, 23, 0)):
            self.task.mark_done('probe', 'week')
            self.assertTrue(self.task.is_done('probe', 'week'))
        with patch.object(type(self.task), '_now_game', return_value=self._at(29, 6, 0)):
            self.assertFalse(self.task.is_done('probe', 'week'))
