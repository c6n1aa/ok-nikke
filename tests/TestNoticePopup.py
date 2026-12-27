# pyright: reportOptionalMemberAccess=false
import unittest
from unittest.mock import patch

from ok.test.TaskTestCase import TaskTestCase

from src.tasks.DailyTask import DailyTask
from tests.support.offline import config


class TestNoticePopupDetection(TaskTestCase):
    task_class = DailyTask
    task: DailyTask

    config = config

    def setUp(self):
        self.task.screens = {}
        self.task.register_screen("lobby", features=["ark"])
        self.image = None

    def _set_image(self, path):
        from ok.test import ok
        ok.device_manager.capture_method.set_images([path])
        self.task.next_frame()

    def _close(self):
        with patch.object(self.task, 'sleep'):
            return self.task._close_notice_popup()

    def _find_any_bell(self):
        for template_path in self.task._NOTICE_BELL_TEMPLATES:
            bell = self.task.find_scaled_template(
                'notice_bell', template_path,
                threshold=self.task._NOTICE_BELL_THRESHOLD,
                box=self.task.box_of_screen(0.258, 0.05, 0.75, 0.5),
            )
            if bell is not None:
                return bell
        return None

    def test_gonggao_01_closes_popup(self):
        self._set_image('tests/images/gonggao_01.png')
        self.assertTrue(self._close())

    def test_huodong_01_closes_popup(self):
        self._set_image('tests/images/huodong_01.png')
        self.assertTrue(self._close())

    def test_huodong_02_closes_popup(self):
        self._set_image('tests/images/huodong_02.png')
        self.assertTrue(self._close())

    def test_try_close_one_popup_closes_notice(self):
        self._set_image('tests/images/gonggao_01.png')
        with patch.object(self.task, 'ocr') as ocr_mock, \
                patch.object(self.task, 'sleep'), \
                patch.object(self.task, 'click_box'):
            self.assertTrue(self.task._try_close_one_popup())
        for _args, kwargs in ocr_mock.call_args_list:
            self.assertNotIn('x', kwargs)

    def test_click_position_within_bell_extended_region(self):
        from ok.feature.Box import Box
        self._set_image('tests/images/gonggao_01.png')
        bell = self._find_any_bell()
        self.assertIsNotNone(bell)
        region = Box(
            bell.x + bell.width,
            max(0, bell.y - bell.height),
            self.task.width - (bell.x + bell.width),
            bell.height * 3,
            name='notice_close_region',
        )
        clicked = []

        def fake_click_box(box, **_kwargs):
            clicked.append(box)

        with patch.object(self.task, 'click_box', side_effect=fake_click_box):
            self.assertTrue(self._close())
        self.assertEqual(1, len(clicked))
        close_box = clicked[0]
        self.assertGreaterEqual(close_box.x, region.x)
        self.assertLessEqual(close_box.x, region.x + region.width)
        self.assertGreaterEqual(close_box.y, region.y)
        self.assertLessEqual(close_box.y + close_box.height, region.y + region.height)

    def test_bell_threshold_keeps_margin_over_non_notice_frames(self):
        self.assertGreaterEqual(self.task._NOTICE_BELL_THRESHOLD, 0.9)

    def test_lobby_screenshot_has_no_notice_popup(self):
        from ok.feature.Box import Box

        self._set_image('tests/images/lobby.png')
        clicked: list[Box] = []

        def fake_click_box(box, **_kwargs):
            clicked.append(box)

        with patch.object(self.task, 'click_box', side_effect=fake_click_box):
            self.assertFalse(self._close())
        self.assertEqual([], clicked)

    def test_skips_close_button_of_open_panel(self):
        from ok.feature.Box import Box

        self._set_image('tests/images/lobby.png')
        panel_close = Box(1579, 179, 32, 31, name='mailbox_close')
        bell = Box(660, 120, 33, 41, name='notice_bell')
        close = Box(1583, 183, 20, 21, name='common_close')

        def fake_find_scaled(_feature_name, template_path, **_kwargs):
            return bell if 'bell' in template_path else close

        clicked: list[Box] = []

        def fake_click_box(box, **_kwargs):
            clicked.append(box)

        with patch.object(self.task, 'find_scaled_template', side_effect=fake_find_scaled), \
                patch.object(self.task, 'get_box_by_name', return_value=panel_close), \
                patch.object(self.task, 'find_one', return_value=panel_close), \
                patch.object(self.task, 'click_box', side_effect=fake_click_box):
            self.assertFalse(self._close())
        self.assertEqual([], clicked)


if __name__ == '__main__':
    unittest.main()
