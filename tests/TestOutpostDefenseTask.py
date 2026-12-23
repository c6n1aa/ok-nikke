import os
import unittest
from unittest.mock import patch

from ok.test.TaskTestCase import TaskTestCase

from src.tasks.OutpostDefenseTask import OutpostDefenseTask
from tests.support.offline import config


@unittest.skipUnless(os.path.exists("ok_templates/jianmie_01.png"), "未检出歼灭截图")
class TestOutpostDefenseFrames(TaskTestCase):
    task_class = OutpostDefenseTask
    task: OutpostDefenseTask
    config = config

    def test_free_and_paid_frames(self):
        with patch.object(self.task, "click_box", side_effect=AssertionError("只读识别")):
            for image, kind, count in [("01", "free", "11"), ("02", None, None), ("03", "gem", "8")]:
                with self.subTest(image=image):
                    self.set_image(f"ok_templates/jianmie_{image}.png")
                    self.assertEqual(kind, self.task._wipe_kind())
                    self.assertEqual(count, self.task._wipe_count())

    def test_missing_gem_template_cannot_make_paid_button_free(self):
        self.set_image("ok_templates/jianmie_03.png")
        with patch.object(self.task, "find_one", return_value=None):
            self.assertIsNone(self.task._wipe_kind())
