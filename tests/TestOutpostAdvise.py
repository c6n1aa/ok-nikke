import unittest
from unittest.mock import patch

from ok.feature.Box import Box
from ok.test.TaskTestCase import TaskTestCase

from src.tasks.OutpostTask import OutpostTask, _normalize_character_name
from tests.support.offline import config


class TestOutpostAdviseName(TaskTestCase):
    task_class = OutpostTask
    task: OutpostTask

    config = config

    def test_split_name_uses_variant_answers_in_reading_order(self):
        region = Box(792, 742, 447, 47)
        for base, suffix in (("尼恩", "透视之眼"), ("米尔克", "花漾兔女郎"), ("阿尔卡娜", "命运伴侣")):
            full = f"{base}：{suffix}"
            words = [Box(800, 747, 110, 37, name=base + "："), Box(912, 745, 165, 37, name=suffix)]
            with self.subTest(name=full), patch.object(self.task, "_box_or_fail", return_value=region), \
                    patch.object(self.task, "ocr", return_value=words) as ocr, \
                    patch.object(self.task, "_advise_locale", return_value="zh_CN"):
                name = self.task._read_advise_name()
                ocr.assert_called_once_with(box=region)
                self.assertEqual(full, name)
                rows = self.task._query_advise_rows(name)
                self.assertTrue(rows)
                self.assertEqual(self.task._query_advise_rows(full), rows)
                self.assertNotEqual(self.task._query_advise_rows(base), rows)

    def test_name_handles_reordered_fragments_and_separate_punctuation(self):
        words = [Box(160, 6, 65, 36, name=" Bunny "), Box(100, 7, 55, 35, name="Mighty"),
                 Box(87, 8, 10, 32, name=":"), Box(5, 9, 80, 34, name="Guilty")]
        with patch.object(self.task, "_box_or_fail", return_value=Box(0, 0, 300, 50)), \
                patch.object(self.task, "ocr", return_value=words), \
                patch.object(self.task, "_advise_locale", return_value="en"):
            name = self.task._read_advise_name()
            expected = self.task._query_advise_rows("Guilty: Mighty Bunny")
            self.assertTrue(expected)
            self.assertEqual(expected, self.task._query_advise_rows(name))

    def test_missing_name_is_empty(self):
        for texts in ([], None):
            with self.subTest(texts=texts), patch.object(self.task, "_box_or_fail", return_value=Box(0, 0, 300, 50)), \
                    patch.object(self.task, "ocr", return_value=texts):
                self.assertEqual("", self.task._read_advise_name())

    def test_incomplete_variant_never_falls_back_to_base(self):
        with patch.object(self.task, "_advise_locale", return_value="zh_CN"):
            self.assertTrue(self.task._query_advise_rows("尼恩"))
            for raw in ("尼恩：", "尼恩: ", "尼恩：…", "：尼恩"):
                with self.subTest(raw=raw):
                    self.assertEqual([], self.task._query_advise_rows(raw))

    def test_switch_requires_a_new_complete_identity(self):
        with patch.object(self.task, "wait_screen", return_value=True), \
                patch.object(self.task, "_read_advise_name", side_effect=["尼恩：", "尼恩: 透视之眼", "尼恩"]):
            self.assertIsNone(self.task._switched_advise_name("尼恩：透视之眼"))
            self.assertIsNone(self.task._switched_advise_name("尼恩：透视之眼"))
            self.assertEqual("尼恩", self.task._switched_advise_name("尼恩：透视之眼"))

    def test_read_name_and_query_from_real_screenshot(self):
        self.set_image('tests/images/advise.png')
        name = self.task._read_advise_name()
        self.assertTrue(name.strip())
        with patch.object(self.task, "_advise_locale", return_value="zh_CN"):
            self.assertTrue(self.task._query_advise_rows(name))

    def test_read_sp_name_full_from_real_screenshot(self):
        self.set_image('tests/images/advise-yh.png')
        name = self.task._read_advise_name()
        self.assertEqual("银华战术升级", _normalize_character_name(name))
        with patch.object(self.task, "_advise_locale", return_value="zh_CN"):
            rows = self.task._query_advise_rows(name)
            base_rows = self.task._query_advise_rows("银华")
        self.assertTrue(rows)
        self.assertNotEqual(base_rows, rows)


if __name__ == '__main__':
    unittest.main()
