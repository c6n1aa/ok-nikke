import unittest
from unittest.mock import patch

from ok.task.exceptions import WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.DailyTask import DailyTask
from tests.support.offline import config


class TestPopupBlankClose(TaskTestCase):
    task_class = DailyTask
    task: DailyTask

    config = config

    def _run(self, verify_results, **kwargs):
        clicks = []
        results = list(verify_results)

        def fake_verify():
            return results.pop(0) if results else False

        with patch.object(self.task, 'click_relative',
                          side_effect=lambda x, y, **kw: clicks.append((x, y, kw))), \
                patch.object(self.task, 'wait_until',
                             side_effect=lambda cond, **kw: cond()):
            result = self.task.close_popup_by_blank(fake_verify, **kwargs)
        return result, clicks

    def test_defaults_click_once_and_confirm(self):
        result, clicks = self._run([True])
        self.assertTrue(result)
        self.assertEqual([(self.task._MODAL_BLANK_CLOSE_X, self.task._MODAL_BLANK_CLOSE_Y,
                           {'after_sleep': 1})], clicks)

    def test_retries_until_confirmed(self):
        result, clicks = self._run([False, True])
        self.assertTrue(result)
        self.assertEqual(self.task._MODAL_BLANK_CLOSE_ATTEMPTS, len(clicks))

    def test_returns_false_when_attempts_exhausted(self):
        result, clicks = self._run([False, False, False])
        self.assertFalse(result)
        self.assertEqual(self.task._MODAL_BLANK_CLOSE_ATTEMPTS, len(clicks))

    def test_raise_on_fail(self):
        with self.assertRaises(WaitFailedException):
            self._run([False, False], raise_on_fail=True)

    def test_custom_point_and_attempts(self):
        result, clicks = self._run([False, False, True], x=0.2, y=0.3, attempts=3, time_out=5)
        self.assertTrue(result)
        self.assertEqual(3, len(clicks))
        self.assertEqual((0.2, 0.3, {'after_sleep': 1}), clicks[0])


if __name__ == '__main__':
    unittest.main()
