import gc
import json
import unittest
import weakref
from copy import deepcopy
from pathlib import Path
from unittest.mock import mock_open, patch

import cv2
import numpy as np
from ok.feature.Feature import Feature
from ok.feature.FeatureSet import FeatureSet

from src.config import config
from src.patches import template_memory

_COCO = Path(__file__).resolve().parents[1] / "assets" / "coco_annotations.json"


class TestTemplateMemoryPatch(unittest.TestCase):
    def test_only_duplicate_paths_with_equal_dimensions_share_an_id(self):
        data = {
            "images": [
                {"id": i, "file_name": path, "width": w, "height": 90}
                for i, path, w in [(1, "a.png", 160), (2, "a.png", 160),
                                   (3, "a.png", 120), (4, "b.png", 160)]
            ],
            "annotations": [{"image_id": i} for i in [2, 3, 1, 4]],
        }
        original = deepcopy(data)
        template_memory._group_annotations(data)
        self.assertEqual([1, 3, 1, 4], [a["image_id"] for a in data["annotations"]])
        self.assertEqual(original["images"], data["images"])
        from ok.feature.FeatureSet import load_json

        with patch("builtins.open", mock_open(read_data=json.dumps(original))):
            self.assertEqual(original, load_json("external/coco_annotations.json"))

    def test_white_region_retains_only_a_pixel(self):
        original = np.full((45, 80, 3), 255, dtype=np.uint8)
        old = weakref.ref(original)
        feature = Feature(original)
        config["template_matching"]["feature_processor"]("box_full", feature)
        np.testing.assert_array_equal(original, feature.mat)
        pixel = feature.mat.base
        if not isinstance(pixel, np.ndarray):
            self.fail("定位框应引用单独复制的像素")
        self.assertEqual(3, pixel.nbytes)
        self.assertEqual((45, 80), cv2.cvtColor(feature.mat, cv2.COLOR_BGR2GRAY).shape)
        del original
        self.assertIsNone(old())

    def test_nonwhite_and_visual_features_are_unchanged(self):
        for name, value in [("icon", 255), ("box_measured", 254)]:
            original = np.full((4, 9, 3), 255, dtype=np.uint8)
            original[-1, -1, 2] = value
            feature = Feature(original)
            template_memory.compact_region(name, feature)
            self.assertIs(feature.mat, original)

    def test_load_one_atlas_per_resolution_and_release_source_images(self):
        data = json.loads(_COCO.read_text(encoding="utf8"))
        image_paths = {image["id"]: image["file_name"] for image in data["images"]}
        names = {category["id"]: category["name"] for category in data["categories"]}
        by_file = {}
        for ann in data["annotations"]:
            by_file.setdefault(image_paths[ann["image_id"]], {})[ann["image_id"]] = names[ann["category_id"]]
        group = max(by_file.values(), key=len)
        self.assertGreater(len(group), 1)
        features = FeatureSet(False, str(_COCO), 0, 0, feature_processor=template_memory.compact_region)
        refs = []
        read = cv2.imread

        def track(path):
            image = read(path)
            refs.append(weakref.ref(image))
            return image

        with patch.object(cv2, "imread", side_effect=track):
            for count, w in enumerate((1600, 1920, 2560, 1600), start=1):
                features.check_size(np.empty((w * 9 // 16, w), dtype=np.uint8))
                for name in group.values():
                    self.assertTrue(features.feature_exists(name))
                self.assertEqual(count, len(refs))
                gc.collect()
                self.assertIsNone(refs[-1]())
