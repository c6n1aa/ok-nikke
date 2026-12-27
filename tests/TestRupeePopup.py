import re
import unittest
from unittest.mock import patch

from ok.test.TaskTestCase import TaskTestCase

from src.tasks.DailyTask import DailyTask
from tests.support.offline import config


class TestRupeeFlashSalePopup(TaskTestCase):
    task_class = DailyTask
    task: DailyTask

    config = config

    def setUp(self):
        self.task.screens = {}
        self.task.register_screen("lobby", features=["ark"])

    def _box(self, x=100, y=200, w=30, h=30, name='box'):
        from ok.feature.Box import Box
        return Box(x, y, w, h, name=name)

    def test_banner_clicked_when_flash_sale_detected(self):
        banner = self._box(name='rupee_flash_sale')

        def fake_find_one(name):
            return banner if name == 'rupee_flash_sale' else None

        clicked = []

        def fake_click_box(box, **_kwargs):
            clicked.append(box)

        with patch.object(self.task, 'find_one', side_effect=fake_find_one), \
                patch.object(self.task, 'click_box', side_effect=fake_click_box):
            self.assertTrue(self.task._close_rupee_flash_sale_popup())
        self.assertEqual([banner], clicked)

    def test_confirm_clicked_when_popup_open(self):
        confirm = self._box(name='rupee_flash_sale_close_confirm')

        def fake_find_one(name):
            return confirm if name == 'rupee_flash_sale_close_confirm' else None

        clicked = []

        def fake_click_box(box, **_kwargs):
            clicked.append(box)

        with patch.object(self.task, 'find_one', side_effect=fake_find_one), \
                patch.object(self.task, 'click_box', side_effect=fake_click_box):
            self.assertTrue(self.task._close_rupee_flash_sale_popup())
        self.assertEqual([confirm], clicked)

    def test_confirm_takes_priority_over_banner(self):
        confirm = self._box(x=500, name='rupee_flash_sale_close_confirm')
        banner = self._box(x=100, name='rupee_flash_sale')

        def fake_find_one(name):
            return confirm if name == 'rupee_flash_sale_close_confirm' else banner

        clicked = []

        def fake_click_box(box, **_kwargs):
            clicked.append(box)

        with patch.object(self.task, 'find_one', side_effect=fake_find_one), \
                patch.object(self.task, 'click_box', side_effect=fake_click_box):
            self.assertTrue(self.task._close_rupee_flash_sale_popup())
        self.assertEqual([confirm], clicked)

    def test_no_action_when_no_rupee_popup(self):
        with patch.object(self.task, 'find_one', return_value=None):
            self.assertFalse(self.task._close_rupee_flash_sale_popup())

    def test_try_close_one_popup_uses_click_anywhere_keyword(self):
        mask = self._box(name='mask')

        with patch.object(self.task, '_battle_sync_error_visible', return_value=False), \
                patch.object(self.task, '_confirm_server_select', return_value=False), \
                patch.object(self.task, '_close_rupee_flash_sale_popup', return_value=False), \
                patch.object(self.task, '_close_notice_popup', return_value=False), \
                patch.object(self.task, 'ocr', return_value=[mask]) as ocr_mock, \
                patch.object(self.task, 'click_box') as click_mock, \
                patch.object(self.task, 'sleep'):
            self.assertTrue(self.task._try_close_one_popup())
        click_mock.assert_called_once_with(mask, after_sleep=1)
        match = ocr_mock.call_args.kwargs['match']
        self.assertTrue(all(isinstance(p, re.Pattern) for p in match))
        self.assertTrue(any(p.search("点击领取奖励") for p in match))
        self.assertTrue(any(p.search("点击任意处") for p in match))


if __name__ == '__main__':
    unittest.main()
