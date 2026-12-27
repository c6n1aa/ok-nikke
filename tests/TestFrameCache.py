import unittest
import weakref
from unittest.mock import PropertyMock, patch

import numpy as np
from ok.feature.Box import Box
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.HarvestTask import HarvestTask
from tests.support.offline import config


def _fake_box(name):
    return Box(100, 100, 50, 50, confidence=1, name=name)


class TestFrameCache(TaskTestCase):
    task_class = HarvestTask
    task: HarvestTask

    config = config

    def setUp(self):
        self.set_image('tests/images/main.png')
        self.task.screens = {}
        self.task._screen_cache.clear()

    def test_feature_matched_once_per_frame(self):
        self.task.register_screen("lobby", features=["ark", "lobby"])
        with patch.object(self.task, "find_one", side_effect=lambda name: _fake_box(name)) as find_mock:
            self.task.current_screen()
            self.assertTrue(self.task.is_screen("lobby"))
            self.assertTrue(self.task.is_screen("lobby"))
        self.assertEqual(2, find_mock.call_count)

    def test_next_frame_invalidates_feature_cache(self):
        self.task.register_screen("lobby", features=["ark"])
        with patch.object(self.task, "find_one", side_effect=lambda name: _fake_box(name)) as find_mock:
            self.assertTrue(self.task.is_screen("lobby"))
            self.assertEqual(1, find_mock.call_count)
            self.set_image('tests/images/main.png')
            self.assertTrue(self.task.is_screen("lobby"))
        self.assertEqual(2, find_mock.call_count)

    def test_feature_miss_is_cached_too(self):
        self.task.register_screen("空页", features=["不存在特征甲"])
        with patch.object(self.task, "find_one", return_value=None) as find_mock, \
                patch.object(self.task, "log_warning"):
            self.assertFalse(self.task.is_screen("空页"))
            self.assertFalse(self.task.is_screen("空页"))
        self.assertEqual(1, find_mock.call_count)

    def test_implicit_frame_change_releases_other_keys_and_recomputes_misses(self):
        frame = np.zeros((4, 4, 3), dtype=np.uint8)
        old = weakref.ref(frame)
        hit = _fake_box("ark")
        with patch.object(type(self.task), "frame", new_callable=PropertyMock, side_effect=lambda: frame), \
                patch.object(self.task, "find_one", side_effect=[None, hit]) as find_mock, \
                patch.object(self.task, "ocr", side_effect=[[], [hit]]) as ocr_mock:
            self.assertIsNone(self.task._find_feature_cached("ark"))
            self.assertEqual([], self.task._region_ocr_cached("title", None))
            frame = frame.copy()
            self.task._cache_put("other", None)
            self.assertIsNone(old())
            self.assertIs(hit, self.task._find_feature_cached("ark"))
            self.assertIs(hit, self.task._find_feature_cached("ark"))
            self.assertEqual([hit], self.task._region_ocr_cached("title", None))
            self.assertEqual([hit], self.task._region_ocr_cached("title", None))
        self.assertEqual(2, find_mock.call_count)
        self.assertEqual(2, ocr_mock.call_count)

    def test_cache_read_after_implicit_change_invalidates_all_keys(self):
        frame = np.zeros((4, 4, 3), dtype=np.uint8)
        with patch.object(type(self.task), "frame", new_callable=PropertyMock, side_effect=lambda: frame):
            self.task._cache_put("one", 1)
            self.task._cache_put("two", 2)
            frame = frame.copy()
            self.task._cache_get("one")
            self.assertFalse(self.task._screen_cache)

    def test_explicit_frame_change_releases_old_frame(self):
        frame = np.zeros((4, 4, 3), dtype=np.uint8)
        old = weakref.ref(frame)
        with patch.object(type(self.task), "frame", new_callable=PropertyMock, side_effect=lambda: frame):
            self.task._cache_put("one", 1)
        frame = None
        self.set_image('tests/images/main.png')
        self.assertIsNone(old())
        self.assertFalse(self.task._screen_cache)

    def test_idle_cache_does_not_hold_a_released_frame(self):
        frame = np.zeros((4, 4, 3), dtype=np.uint8)
        old = weakref.ref(frame)
        with patch.object(type(self.task), "frame", new_callable=PropertyMock, side_effect=lambda: frame):
            self.task._cache_put("one", 1)
            frame = None
            self.assertIsNone(old())
            self.task._cache_put("two", 2)
            self.assertFalse(self.task._screen_cache)

    def test_ocr_region_shared_across_keyword_sets(self):
        self.task.register_screen("页面甲", keywords=["甲关键词"], ocr_box="box_sub_pages_title")
        self.task.register_screen("页面乙", keywords=["乙关键词"], ocr_box="box_sub_pages_title")
        title_box = _fake_box("box_sub_pages_title")
        with patch.object(self.task, "get_box_by_name", return_value=title_box), \
                patch.object(self.task, "ocr", side_effect=lambda *a, **k: [_fake_box("甲关键词")]) as ocr_mock:
            self.assertTrue(self.task.is_screen("页面甲"))
            self.assertFalse(self.task.is_screen("页面乙"))
        self.assertEqual(1, ocr_mock.call_count)

    def test_ocr_result_cached_until_new_frame(self):
        self.task.register_screen("cash_shop", keywords=["付费商店"], ocr_box="box_sub_pages_title")
        with patch.object(self.task, "get_box_by_name", return_value=_fake_box("t")), \
                patch.object(self.task, "ocr", return_value=[_fake_box("付费商店")]) as ocr_mock:
            self.assertTrue(self.task.is_screen("cash_shop"))
            self.assertTrue(self.task.is_screen("cash_shop"))
            self.set_image('tests/images/main.png')
            self.assertTrue(self.task.is_screen("cash_shop"))
        self.assertEqual(2, ocr_mock.call_count)

    def test_fullscreen_degradation_not_merged(self):
        self.task.register_screen("页A", keywords=["关键词A"], ocr_box="缺失区域特征")
        self.task.register_screen("页B", keywords=["关键词B"], ocr_box="缺失区域特征")
        with patch.object(self.task, "get_box_by_name", side_effect=ValueError("missing")), \
                patch.object(self.task, "ocr", return_value=[]) as ocr_mock:
            self.assertFalse(self.task.is_screen("页A"))
            self.assertFalse(self.task.is_screen("页B"))
        self.assertEqual(2, ocr_mock.call_count)
        for call in ocr_mock.call_args_list:
            self.assertNotIn("box", call.kwargs)

    def test_region_ocr_upscales_and_maps_back_below_reference_resolution(self):
        region = Box(100, 200, 50, 50, confidence=1, name="box_sub_pages_title")
        found = Box(20, 40, 10, 20, confidence=0.9, name="命中词")
        with patch.object(type(self.task), "width", new_callable=PropertyMock, return_value=1600), \
                patch.object(type(self.task), "height", new_callable=PropertyMock, return_value=900), \
                patch.object(self.task, "ocr", return_value=[found]) as ocr_mock:
            boxes = self.task._region_ocr_cached(("box", 100, 200, 50, 50), region)
        self.assertEqual((100, 100, 3), ocr_mock.call_args.kwargs["frame"].shape)
        self.assertEqual((110, 220, 5, 10, "命中词"),
                         (boxes[0].x, boxes[0].y, boxes[0].width, boxes[0].height, boxes[0].name))

    def test_region_ocr_keeps_native_size_at_reference_resolution(self):
        region = Box(100, 200, 50, 50, confidence=1, name="box_sub_pages_title")
        with patch.object(type(self.task), "width", new_callable=PropertyMock, return_value=2560), \
                patch.object(type(self.task), "height", new_callable=PropertyMock, return_value=1440), \
                patch.object(self.task, "ocr", return_value=[]) as ocr_mock:
            self.assertEqual([], self.task._region_ocr_cached(("box", 100, 200, 50, 50), region))
        self.assertEqual((50, 50, 3), ocr_mock.call_args.kwargs["frame"].shape)

    def test_relative_coordinate_list_region(self):
        self.task.register_screen("坐标页", keywords=["命中词"], ocr_box=[0.1, 0.1, 0.5, 0.5])
        with patch.object(self.task, "ocr", side_effect=lambda *a, **k: [_fake_box("命中词")]) as ocr_mock:
            self.assertTrue(self.task.is_screen("坐标页"))
            self.assertTrue(self.task.is_screen("坐标页"))
        self.assertEqual(1, ocr_mock.call_count)
        self.assertEqual((0.1, 0.1, 0.5, 0.5), ocr_mock.call_args.args)


if __name__ == '__main__':
    unittest.main()
