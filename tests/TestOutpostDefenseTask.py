import os
import tempfile
import unittest
from unittest.mock import patch

import cv2
import numpy as np
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.OutpostDefenseTask import OutpostDefenseTask
from tests.support.offline import config


class TestOutpostDefenseFrames(TaskTestCase):
    task_class = OutpostDefenseTask
    task: OutpostDefenseTask
    config = config

    @unittest.skipUnless(os.path.exists("ok_templates/jianmie_01.png"), "未检出歼灭截图")
    def test_free_and_paid_frames(self):
        with patch.object(self.task, "click_box", side_effect=AssertionError("只读识别")):
            for image, kind, count in [("01", "free", "11"), ("02", None, None), ("03", "gem", "8")]:
                with self.subTest(image=image):
                    self.set_image(f"ok_templates/jianmie_{image}.png")
                    self.assertEqual(kind, self.task._wipe_kind())
                    self.assertEqual(count, self.task._wipe_count())

    @unittest.skipUnless(os.path.exists("ok_templates/jianmie_03.png"), "未检出歼灭截图")
    def test_missing_gem_template_cannot_make_paid_button_free(self):
        self.set_image("ok_templates/jianmie_03.png")
        with patch.object(self.task, "find_one", return_value=None):
            self.assertIsNone(self.task._wipe_kind())

    def test_shifted_gem_only_matches_inside_enabled_price_area(self):
        icon = np.asarray(cv2.imread("assets/template/common/wipe_out_gem.png"))
        with tempfile.TemporaryDirectory(dir="dev_tools") as folder, \
                patch.object(self.task, "click_box", side_effect=AssertionError("只读识别")):
            path = os.path.join(folder, "wipe.png")
            for x, enabled in [(954, True), (954, False), (1080, True)]:
                frame = np.zeros((1105, 1964, 3), dtype=np.uint8)
                frame[817:875, 914:1232] = (230, 145, 10) if enabled else (128, 128, 128)
                frame[827:866, x:x + 30] = icon
                for size in [(1964, 1105), *self.config["supported_resolution"]["resize_to"]]:
                    with self.subTest(x=x, enabled=enabled, size=size):
                        cv2.imwrite(path, cv2.resize(frame, size, interpolation=cv2.INTER_AREA))
                        self.set_image(path)
                        hit = self.task._wipe_action()
                        if not enabled or x != 954:
                            self.assertIsNone(hit)
                            continue
                        if hit is None:
                            self.fail("未命中右移的珠宝图标")
                        self.assertEqual("wipe_out_with_gem", hit.name)
                        self.assertAlmostEqual(969 * size[0] / 1964, hit.center()[0], delta=1)
                        self.assertAlmostEqual(846.5 * size[1] / 1105, hit.center()[1], delta=1)
