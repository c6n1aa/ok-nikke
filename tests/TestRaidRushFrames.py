import os
import unittest
from unittest.mock import patch

from ok.test.TaskTestCase import TaskTestCase

from src.tasks.RaidTask import RaidTask
from tests.support.offline import config


class TestRaidRushFrames(TaskTestCase):
    task_class = RaidTask
    task: RaidTask
    config = config

    @unittest.skipUnless(all(os.path.isfile(f"ok_templates/{name}.png") for name in
                             ("dating_04", "raid_rush", "raid_rush_check_in", "raid_rush_check_in_01")),
                         "未检出突击狂潮截图")
    def test_raid_rush_screens_and_claim_states(self):
        for suffix, enabled in (("", True), ("_01", False)):
            pages = {"raid_rush": "raid_rush", "raid_rush_checkin": f"raid_rush_check_in{suffix}",
                     "全部领取": "raid_rush_check_in_01", "common_home": "dating_04"}
            actions = []

            def click(box, *args, actions=actions, pages=pages, **kwargs):
                actions.append(box.name)
                self.set_image(f"ok_templates/{pages[box.name]}.png")
                if box.name == "raid_rush_checkin":
                    self.assertTrue(self.task._other_claim_all_panel_present())
                    self.assertFalse(self.task.is_screen("raid_rush_page"))

            with self.subTest(enabled=enabled), patch.object(self.task, "sleep"), \
                    patch.object(self.task, "dismiss_all_popups"), \
                    patch.object(self.task, "_recover_to_lobby", return_value=True), \
                    patch.object(self.task, "wait_until_lobby_after_start", return_value=True), \
                    patch.object(self.task, "save_failure_screenshot"), \
                    patch.object(self.task, "wait_until", side_effect=lambda fn, **kw: fn()), \
                    patch.object(self.task, "click_box", side_effect=click), \
                    patch.object(self.task, "close_overlay", return_value=True) as overlay:
                self.set_image("ok_templates/dating_04.png")
                self.assertTrue(self.task.is_screen("lobby"))
                self.task._do_raid_rush_flow(require_entry=True)
                expected = ["raid_rush", "raid_rush_checkin"]
                if enabled:
                    expected.append("全部领取")
                self.assertEqual(actions, [*expected, "common_home"])
                self.assertEqual(int(enabled), overlay.call_count)
                self.assertTrue(self.task.is_screen("lobby"))
