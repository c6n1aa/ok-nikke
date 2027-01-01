import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import cv2
from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.DailyTask import DailyTask
from tests.support.offline import config


class TestBonusGacha(TaskTestCase):
    task_class = DailyTask
    task: DailyTask
    config = config

    def setUp(self):
        self.enterContext(patch.object(self.task, "sleep"))
        self.enterContext(patch.object(self.task, "_battle_sync_error_visible", return_value=False))
        for name in ("_confirm_server_select", "_close_rupee_flash_sale_popup", "_close_notice_popup",
                     "_close_daily_login_popup"):
            self.enterContext(patch.object(self.task, name, return_value=False))

    def test_draws_alternate_with_reward_then_close_once(self):
        button = Box(1200, 965, 160, 160, name="box_bonus_gacha_button")
        actions = []

        def close_overlay(**kwargs):
            actions.append("reward")
            return True

        with patch.object(self.task, "find_one", side_effect=[button] * 4 + [None]), \
                patch.object(self.task, "get_box_by_name", return_value=button), \
                patch.object(self.task, "_wait_outcome", side_effect=["draw", "draw", "draw", "close"]), \
                patch.object(self.task, "ocr", return_value=[]), patch.object(self.task, "next_frame"), \
                patch.object(self.task, "click_box", side_effect=lambda *a, **kw: actions.append("draw")) as click, \
                patch.object(self.task, "close_overlay", side_effect=close_overlay) as overlay, \
                patch.object(self.task, "close_popup_by_blank", side_effect=lambda *a, **kw: actions.append("close") or True):
            self.assertTrue(self.task.dismiss_all_popups(wait_for_popup=False))
        self.assertEqual(["draw", "reward"] * 3 + ["close"], actions)
        self.assertEqual([call(button, after_sleep=1)] * 3, click.call_args_list)
        self.assertEqual([call(keywords=self.task._REWARD_OVERLAY_PATTERNS, time_out=10)] * 3, overlay.call_args_list)

    def test_unconfirmed_reward_or_stop_prevents_next_draw(self):
        for outcome, error in ((False, WaitFailedException), (WaitFailedException(), WaitFailedException),
                               (TaskDisabledException(), TaskDisabledException)):
            with self.subTest(outcome=outcome), patch.object(self.task, "find_one"), \
                    patch.object(self.task, "get_box_by_name"), patch.object(self.task, "ocr", return_value=[]), \
                    patch.object(self.task, "_wait_outcome", return_value="draw"), \
                    patch.object(self.task, "click_box") as click, \
                    patch.object(self.task, "close_overlay", side_effect=[outcome]), \
                    patch.object(self.task, "close_popup_by_blank") as blank:
                with self.assertRaises(error):
                    self.task.dismiss_all_popups(wait_for_popup=False)
                click.assert_called_once()
                blank.assert_not_called()

    def test_missing_or_unstable_popup_never_clicks(self):
        with patch.object(self.task, "find_one", side_effect=[None, object(), None]), \
                patch.object(self.task, "get_box_by_name"), \
                patch.object(self.task, "_wait_outcome", side_effect=lambda probe, **kw: probe()), \
                patch.object(self.task, "ocr", side_effect=AssertionError("不读取扭蛋次数")), \
                patch.object(self.task, "click_box") as click, patch.object(self.task, "close_popup_by_blank") as blank:
            self.assertFalse(self.task._close_bonus_gacha_popup())
            self.assertFalse(self.task._close_bonus_gacha_popup())
            click.assert_not_called()
            blank.assert_not_called()

    @unittest.skipUnless(all(Path(f"ok_templates/bounus_gacha_{i:02}.png").is_file() for i in (1, 2)),
                         "未检出扭蛋截图")
    def test_start_daily_at_configured_resolutions(self):
        for size in config["supported_resolution"]["resize_to"]:
            with self.subTest(size=size), tempfile.TemporaryDirectory(dir="dev_tools") as folder:
                self._replay_daily_start(size, Path(folder))

    def _replay_daily_start(self, size: tuple[int, int], folder: Path):
        paths = ["ok_templates/bounus_gacha_01.png", "tests/images/overlay.png",
                 "ok_templates/bounus_gacha_02.png", "tests/images/lobby.png"]
        frames = []
        for path in paths:
            target = folder / Path(path).name
            image = cv2.imread(path)
            if image is None:
                self.fail(f"无法读取测试截图 {path}")
            self.assertTrue(cv2.imwrite(str(target), cv2.resize(image, size, interpolation=cv2.INTER_AREA)))
            frames.append(str(target))
        actions = []

        def click(box, **kwargs):
            actions.append(box.name)
            self.set_image(frames[len(actions)])

        def blank(x, y, **kwargs):
            self.assertIsNotNone(self.task.find_one("bonus_gacha_popup"))
            actions.append("blank")
            self.set_image(frames[3])

        def wait(condition, **kwargs):
            if kwargs.get("post_action"):
                self.assertIsNone(condition())
            return condition()

        self.set_image(frames[0])
        self.assertFalse(self.task.is_screen("lobby"))
        with patch.object(self.task, "config", {}), patch.object(self.task, "wait_until", side_effect=wait), \
                patch("src.tasks.base._screen.time") as clock, \
                patch.object(self.task, "click_box", side_effect=click), \
                patch.object(self.task, "click_relative", side_effect=blank) as close, \
                patch.object(self.task, "wait_until_lobby_after_start", return_value=False), \
                patch.object(self.task, "_recover_to_lobby", return_value=False), \
                patch.object(self.task, "_run_daily", side_effect=lambda: actions.append("daily")):
            clock.monotonic.side_effect = [0, 0, 0.6, 0.6, 1, 1, 1.6, 1.6]
            self.task.run()
        self.assertEqual(["box_bonus_gacha_button", "点击领取奖励", "blank", "daily"], actions)
        close.assert_called_once_with(self.task._MODAL_BLANK_CLOSE_X, self.task._MODAL_BLANK_CLOSE_Y, after_sleep=1)
        self.assertTrue(self.task.is_screen("lobby"))
