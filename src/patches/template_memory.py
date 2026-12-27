import os
from importlib import import_module

_COCO = os.path.normcase(os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "..", "assets", "coco_annotations.json")))


def _group_annotations(data):
    first_id = {}
    ids = {}
    for image in data["images"]:
        key = (image["file_name"], image.get("width"), image.get("height"))
        ids[image["id"]] = first_id.setdefault(key, image["id"])
    for annotation in data["annotations"]:
        annotation["image_id"] = ids[annotation["image_id"]]


def compact_region(name, feature):
    if not name.startswith("box_"):
        return
    import numpy as np

    image = feature.mat
    if image.dtype == np.uint8 and image.size and image.min() == 255:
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
