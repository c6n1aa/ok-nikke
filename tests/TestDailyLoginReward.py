# pyright: reportOptionalMemberAccess=false
import unittest
from unittest.mock import patch

from ok.test.TaskTestCase import TaskTestCase

from src.tasks.DailyTask import DailyTask
from tests.support.offline import config


class TestDailyLoginRewardPopup(TaskTestCase):
    task_class = DailyTask
    task: DailyTask

    config = config

    CLAIM_TEXT_BOX = (1456, 1333, 103, 33)
    CLAIM_BUTTON_BOX = (1373, 1317, 274, 63)
    CLOSE_CENTER = (1611, 137)

    def setUp(self):
        self.task.screens = {}
        self.task.register_screen("lobby", features=["ark"])
        self._set_image('tests/images/lobby.png')

    def _set_image(self, path):
        from ok.test import ok
        ok.device_manager.capture_method.set_images([path])
        self.task.next_frame()

    def _box(self, x=100, y=200, w=30, h=30, name='box'):
        from ok.feature.Box import Box
        return Box(x, y, w, h, name=name)

    def _run_close(self, claim_text=None, enabled=True, blank_close=True, back=None, back_close=True):
        info = {}
        clicked = []

        def fake_ocr(box=None, **_kwargs):
            info['ocr_box'] = box
            return [claim_text] if claim_text is not None else []

        def fake_enabled(box, **_kwargs):
            info['expanded'] = box
            return enabled

        def fake_wait(condition, **_kwargs):
            info['verify'] = condition
            info['verify_now'] = condition()
            return back_close

        with patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, 'ocr', side_effect=fake_ocr), \
                patch.object(self.task, 'is_feature_enabled', side_effect=fake_enabled), \
                patch.object(self.task, 'click_box', side_effect=lambda box, **_k: clicked.append(box)), \
                patch.object(self.task, 'close_popup_by_blank',
                             return_value=blank_close) as blank_mock, \
                patch.object(self.task, '_find_back_button', return_value=back) as back_mock, \
                patch.object(self.task, 'wait_until', side_effect=fake_wait), \
                patch.object(self.task, 'close_overlay'), \
                patch.object(self.task, 'sleep'):
            result = self.task._close_daily_login_popup()
        info['back_mock'] = back_mock
        return result, clicked, blank_mock, info

    def test_claim_all_clicked_when_button_colorful(self):
        text = self._box(name='全部领取')
        result, clicked, blank_mock, _ = self._run_close(claim_text=text, enabled=True)
        self.assertTrue(result)
        self.assertEqual([text], clicked)
        blank_mock.assert_not_called()

    def test_blank_close_when_button_gray_out(self):
        text = self._box(name='全部领取')
        result, clicked, blank_mock, _ = self._run_close(claim_text=text, enabled=False)
        self.assertTrue(result)
        self.assertEqual([], clicked)
        blank_mock.assert_called_once()
        verify = blank_mock.call_args.args[0]
        self.assertTrue(callable(verify))
        self.assertTrue(verify())

    def test_daily_login_dim_gold_returns_instead_of_claiming_again(self):
        claim = self._box(1157, 959, 66, 24, "すべて")
        back = self._box(name="common_back")
        for colorfulness, expected in ((0.739, claim), (0.484, back)):
            with self.subTest(colorfulness=colorfulness), \
                    patch.object(self.task, "find_one", return_value=None), \
                    patch.object(self.task, "_find_daily_login_claim_all", return_value=claim), \
                    patch.object(self.task, "_find_back_button", return_value=back), \
                    patch("src.tasks.base._vision.calculate_colorfulness", return_value=colorfulness), \
                    patch.object(self.task, "click_box") as click, \
                    patch.object(self.task, "wait_until", return_value=True), \
                    patch.object(self.task, "close_overlay") as overlay:
                self.assertTrue(self.task._close_daily_login_popup())
                click.assert_called_once_with(expected, after_sleep=1)
                self.assertEqual(expected is claim, overlay.called)

    def test_returns_false_when_blank_close_fails(self):
        text = self._box(name='全部领取')
        result, clicked, _, _ = self._run_close(claim_text=text, enabled=False, blank_close=False)
        self.assertFalse(result)
        self.assertEqual([], clicked)

    def test_back_button_closes_full_page_reward(self):
        text = self._box(name='全部领取')
        back = self._box(name='common_back')
        result, clicked, blank_mock, info = self._run_close(claim_text=text, enabled=False, back=back)
        self.assertTrue(result)
        self.assertEqual([back], clicked)
        blank_mock.assert_not_called()
        self.assertFalse(info['verify_now'])

    def test_back_button_failure_returns_false(self):
        text = self._box(name='全部领取')
        back = self._box(name='common_back')
        result, clicked, blank_mock, _ = self._run_close(
            claim_text=text, enabled=False, back=back, back_close=False)
        self.assertFalse(result)
        self.assertEqual([back] * self.task._MODAL_BLANK_CLOSE_ATTEMPTS, clicked)
        blank_mock.assert_not_called()

    def test_back_button_not_consulted_without_claim_text(self):
        result, _, _, info = self._run_close(claim_text=None)
        self.assertFalse(result)
        info['back_mock'].assert_not_called()

    def test_no_action_when_claim_text_missing(self):
        result, clicked, blank_mock, _ = self._run_close(claim_text=None)
        self.assertFalse(result)
        self.assertEqual([], clicked)
        blank_mock.assert_not_called()

    def test_skip_claim_when_mission_page_present(self):
        text = self._box(name='全部领取')
        clicked = []
        mission = self._box(name='mission_page')
        with patch.object(self.task, 'find_one', return_value=mission), \
                patch.object(self.task, 'ocr', return_value=[text]), \
                patch.object(self.task, 'click_box', side_effect=lambda box, **_k: clicked.append(box)), \
                patch.object(self.task, 'close_popup_by_blank') as blank_mock, \
                patch.object(self.task, 'sleep'):
            result = self.task._close_daily_login_popup()
        self.assertFalse(result)
        self.assertEqual([], clicked)
        blank_mock.assert_not_called()

    def test_skip_claim_when_other_claim_all_panel_present(self):
        text = self._box(name='全部领取')
        clicked = []
        with patch.object(self.task, '_other_claim_all_panel_present', return_value=True), \
                patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, 'ocr', return_value=[text]), \
                patch.object(self.task, 'click_box', side_effect=lambda box, **_k: clicked.append(box)), \
                patch.object(self.task, 'close_popup_by_blank') as blank_mock, \
                patch.object(self.task, 'sleep'):
            result = self.task._close_daily_login_popup()
        self.assertFalse(result)
        self.assertEqual([], clicked)
        blank_mock.assert_not_called()

    def test_claim_all_dismisses_reward_mask(self):
        text = self._box(name='全部领取')
        clicked = []
        with patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, '_find_daily_login_claim_all', return_value=text), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, 'click_box', side_effect=lambda box, **_k: clicked.append(box)), \
                patch.object(self.task, 'close_popup_by_blank'), \
                patch.object(self.task, 'close_overlay') as overlay_mock, \
                patch.object(self.task, 'sleep'):
            result = self.task._close_daily_login_popup()
        self.assertTrue(result)
        self.assertEqual([text], clicked)
        overlay_mock.assert_called_once()
        kwargs = overlay_mock.call_args.kwargs
        self.assertNotIn("require_click", kwargs)
        self.assertEqual(5, kwargs["time_out"])
        patterns = kwargs["keywords"]
        self.assertTrue(any(p.search("点击领取奖励") for p in patterns))
        self.assertTrue(any(p.search("点击任意处") for p in patterns))

    def test_ocr_region_covers_claim_text(self):
        _, _, _, info = self._run_close(claim_text=self._box(name='全部领取'))
        box = info.get('ocr_box')
        self.assertIsNotNone(box)
        tx, ty, tw, th = self.CLAIM_TEXT_BOX
        self.assertLessEqual(box.x, tx)
        self.assertGreaterEqual(box.x + box.width, tx + tw)
        self.assertLessEqual(box.y, ty)
        self.assertGreaterEqual(box.y + box.height, ty + th)

    def test_expanded_box_stays_inside_button(self):
        tx, ty, tw, th = self.CLAIM_TEXT_BOX
        _, _, _, info = self._run_close(claim_text=self._box(x=tx, y=ty, w=tw, h=th, name='全部领取'))
        expanded = info.get('expanded')
        self.assertIsNotNone(expanded)
        self.assertNotEqual((tx, ty, tw, th),
                            (expanded.x, expanded.y, expanded.width, expanded.height))
        bx, by, bw, bh = self.CLAIM_BUTTON_BOX
        self.assertGreaterEqual(expanded.x, bx)
        self.assertLessEqual(expanded.x + expanded.width, bx + bw)
        self.assertGreaterEqual(expanded.y, by)
        self.assertLessEqual(expanded.y + expanded.height, by + bh)

    def test_blank_point_outside_panel(self):
        px = int(self.task._MODAL_BLANK_CLOSE_X * 2560)
        py = int(self.task._MODAL_BLANK_CLOSE_Y * 1440)
        self.assertGreater(px, self.CLOSE_CENTER[0] + 200)
        bx, by, bw, bh = self.CLAIM_BUTTON_BOX
        self.assertFalse(bx <= px <= bx + bw and by <= py <= by + bh)
        self.assertTrue(0 < py < 1440)

    def test_try_close_one_popup_prefers_mask_over_panel(self):
        mask = self._box(name='mask')
        clicked = []
        with patch.object(self.task, '_confirm_server_select', return_value=False), \
                patch.object(self.task, '_close_rupee_flash_sale_popup', return_value=False), \
                patch.object(self.task, '_close_notice_popup', return_value=False), \
                patch.object(self.task, 'ocr', return_value=[mask]) as ocr_mock, \
                patch.object(self.task, 'click_box', side_effect=lambda box, **_k: clicked.append(box)), \
                patch.object(self.task, 'close_popup_by_blank') as blank_mock, \
                patch.object(self.task, 'sleep'):
            self.assertTrue(self.task._try_close_one_popup())
        self.assertEqual([mask], clicked)
        self.assertEqual(1, ocr_mock.call_count)
        blank_mock.assert_not_called()

    def test_try_close_one_popup_falls_back_to_panel(self):
        text = self._box(name='全部领取')
        clicked = []
        with patch.object(self.task, '_confirm_server_select', return_value=False), \
                patch.object(self.task, '_close_rupee_flash_sale_popup', return_value=False), \
                patch.object(self.task, '_close_notice_popup', return_value=False), \
                patch.object(self.task, 'ocr', side_effect=[[], [text]]), \
                patch.object(self.task, 'find_one', return_value=None), \
                patch.object(self.task, 'is_feature_enabled', return_value=True), \
                patch.object(self.task, 'click_box', side_effect=lambda box, **_k: clicked.append(box)), \
                patch.object(self.task, 'close_popup_by_blank'), \
                patch.object(self.task, 'close_overlay'), \
                patch.object(self.task, 'sleep'):
            self.assertTrue(self.task._try_close_one_popup())
        self.assertEqual([text], clicked)


if __name__ == '__main__':
    unittest.main()
