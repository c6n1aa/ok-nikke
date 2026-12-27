import unittest
from unittest.mock import patch

from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.DailyTask import DailyTask
from tests.support.offline import config


class TestServerSelect(TaskTestCase):
    task_class = DailyTask
    task: DailyTask

    config = config

    def setUp(self):
        self.task.screens = {}
        self._set_image('tests/images/lobby.png')

    def _set_image(self, path):
        from ok.test import ok
        ok.device_manager.capture_method.set_images([path])  # pyright: ignore[reportOptionalMemberAccess]
        self.task.next_frame()

    def _box(self, x=100, y=200, w=30, h=30, name='box'):
        return Box(x, y, w, h, name=name)

    def test_clicks_confirm_when_select_text_found(self):
        region = self._box(name='box_server_select')
        text = self._box(name='选择')
        confirm = self._box(name='server_select_confirm')
        clicked = []
        with patch.object(self.task, 'get_box_by_name', return_value=region) as box_mock, \
                patch.object(self.task, 'ocr', return_value=[text]) as ocr_mock, \
                patch.object(self.task, 'find_one', return_value=confirm) as find_mock, \
                patch.object(self.task, 'click_box', side_effect=lambda box, **_k: clicked.append(box)), \
                patch.object(self.task, 'log_info'), \
                patch.object(self.task, 'sleep'):
            result = self.task._confirm_server_select()
        self.assertTrue(result)
        self.assertEqual([confirm], clicked)
        box_mock.assert_called_once_with('box_server_select')
        find_mock.assert_called_once_with('server_select_confirm')
        match = ocr_mock.call_args.kwargs['match']
        self.assertTrue(any(pattern.search('选择') for pattern in match))

    def test_no_action_when_select_text_missing(self):
        with patch.object(self.task, 'get_box_by_name', return_value=self._box(name='box_server_select')), \
                patch.object(self.task, 'ocr', return_value=[]), \
                patch.object(self.task, 'find_one') as find_mock, \
                patch.object(self.task, 'click_box') as click_mock:
            result = self.task._confirm_server_select()
        self.assertFalse(result)
        find_mock.assert_not_called()
        click_mock.assert_not_called()

    def test_returns_false_when_region_feature_missing(self):
        with patch.object(self.task, 'get_box_by_name', side_effect=ValueError('missing')), \
                patch.object(self.task, 'ocr') as ocr_mock:
            self.assertFalse(self.task._confirm_server_select())
        ocr_mock.assert_not_called()

    def test_defers_click_when_confirm_not_found(self):
        with patch.object(self.task, 'get_box_by_name', return_value=self._box(name='box_server_select')), \
                patch.object(self.task, 'ocr', return_value=[self._box(name='选择')]), \
                patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, 'click_box', side_effect=AssertionError('按钮未识别不应点击')):
            self.assertFalse(self.task._confirm_server_select())

    def test_try_close_one_popup_handles_server_select_first(self):
        with patch.object(self.task, '_confirm_server_select', return_value=True) as select_mock, \
                patch.object(self.task, '_close_rupee_flash_sale_popup') as sale_mock, \
                patch.object(self.task, '_close_notice_popup') as notice_mock:
            self.assertTrue(self.task._try_close_one_popup())
        select_mock.assert_called_once()
        sale_mock.assert_not_called()
        notice_mock.assert_not_called()

    def test_try_close_one_popup_swallows_ocr_error(self):
        with patch.object(self.task, '_confirm_server_select', side_effect=RuntimeError('ocr fail')), \
                patch.object(self.task, '_close_rupee_flash_sale_popup', return_value=False), \
                patch.object(self.task, '_close_notice_popup', return_value=False), \
                patch.object(self.task, 'ocr', return_value=[]), \
                patch.object(self.task, '_close_daily_login_popup', return_value=False), \
                patch.object(self.task, 'log_warning') as warn_mock:
            self.assertFalse(self.task._try_close_one_popup())
        warn_mock.assert_called_once()

    def test_try_close_one_popup_propagates_task_disabled(self):
        with patch.object(self.task, '_confirm_server_select', side_effect=TaskDisabledException()), \
                patch.object(self.task, 'log_warning'):
            with self.assertRaises(TaskDisabledException):
                self.task._try_close_one_popup()


if __name__ == '__main__':
    unittest.main()
