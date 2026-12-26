"""按图集加载本项目的模板，避免在不同标注之间重复解码整图。"""

import os
from importlib import import_module

_COCO = os.path.normcase(os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "..", "assets", "coco_annotations.json")))


def _group_annotations(data):
    # ok-script 按 image_id 懒加载。同一张压缩图集上的坐标已处于相同坐标系。
    first_id = {}
    ids = {}
    for image in data["images"]:
        key = (image["file_name"], image.get("width"), image.get("height"))
        ids[image["id"]] = first_id.setdefault(key, image["id"])
    for annotation in data["annotations"]:
        annotation["image_id"] = ids[annotation["image_id"]]


def compact_region(name, feature):
    """使用框架的 feature_processor，只压缩全白的定位框。"""
    if not name.startswith("box_"):
        return
    import numpy as np

    image = feature.mat
    if image.dtype == np.uint8 and image.size and image.min() == 255:
        # 复制一个像素后广播，避免小切片持有整块原始内存。
        feature.mat = np.broadcast_to(image[0, 0].copy(), image.shape)


def apply():
    module = import_module("ok.feature.FeatureSet")
    original = module.load_json

    def load_json(coco_json):
        data = original(coco_json)
        if os.path.normcase(os.path.abspath(coco_json)) == _COCO:
            _group_annotations(data)
        return data

    module.load_json = load_json
