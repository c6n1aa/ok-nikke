import ast
import json
import unittest
from collections import Counter
from pathlib import Path

from src.screens import INTERRUPTS, SCREENS

_ROOT = Path(__file__).resolve().parents[1]
_ASSETS = _ROOT / "assets"
_REQUIRED = {"find_one", "find_feature", "wait_feature", "wait_click_feature", "get_box_by_name", "click_box"}
_OPTIONAL = {"feature_exists", "_optional_box"}
_SCREEN_METHODS = {"ensure_screen", "transition", "is_screen", "wait_screen", "assert_screen", "_back_through_screens"}


def _task_references(source):
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        func = node.func
        if not isinstance(func.value, ast.Name) or func.value.id != "self":
            continue
        if func.attr in _REQUIRED or func.attr in _OPTIONAL:
            if not node.args:
                continue
            arg = node.args[0]
            literal = arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None
            yield node.lineno, func.attr, literal
        elif func.attr in ("transition", "ensure_screen"):
            for kw in node.keywords:
                if kw.arg == "click_feature" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                    yield node.lineno, f"{func.attr}.click_feature", kw.value.value


def _screen_references(source):
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        func = node.func
        if not isinstance(func.value, ast.Name) or func.value.id != "self":
            continue
        if func.attr not in _SCREEN_METHODS:
            continue
        args = node.args if func.attr == "_back_through_screens" else node.args[:1]
        for arg in args:
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                yield node.lineno, func.attr, arg.value


def _missing_references(source, names, notices):
    missing = []
    for line, method, name in _task_references(source):
        if name is None:
            notices[f"{method} 动态参数"] += 1
        elif method in _OPTIONAL:
            if name not in names:
                notices[f"缺少可选特征 {name}"] += 1
        elif name not in names:
            missing.append(f"{line} {method}({name!r})")
    return missing


class TestScreenRegistryIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.coco = json.loads((_ASSETS / "coco_annotations.json").read_text(encoding="utf-8"))
        cls.names = {category["name"] for category in cls.coco["categories"]}

    def _check_annotations(self, coco):
        for group in ("images", "categories", "annotations"):
            ids = [item["id"] for item in coco[group]]
            self.assertTrue(ids, f"{group} 为空")
            self.assertEqual(len(set(ids)), len(ids), f"{group} 有重复 ID")
        images = {image["id"]: image["file_name"] for image in coco["images"]}
        for filename in set(images.values()):
            self.assertTrue((_ASSETS / filename).is_file(), f"缺少图集文件 {filename}")
        categories = {cat["id"]: cat["name"] for cat in coco["categories"]}
        used = set()
        for annotation in coco["annotations"]:
            self.assertIn(annotation["image_id"], images, f"标注 {annotation['id']} 缺少关联图集")
            self.assertIn(annotation["category_id"], categories, f"标注 {annotation['id']} 缺少类别")
            used.add(annotation["category_id"])
        missing = [name for key, name in categories.items() if key not in used]
        self.assertFalse(missing, f"类别缺少标注 {missing}")

    def test_annotation_links_and_files(self):
        self._check_annotations(self.coco)

    def test_interruption_references(self):
        self.assertFalse(set(INTERRUPTS["screens"]) - SCREENS.keys())
        self.assertFalse(set(INTERRUPTS["features"]) - self.names)

    def test_task_literals_exist_in_coco(self):
        notices = Counter()
        missing = []
        for path in sorted((_ROOT / "src/tasks").rglob("*.py")):
            if path.name in {"DebugTask.py", "MyOneTimeTask.py", "MyTriggerTask.py"}:
                continue
            source = path.read_text(encoding="utf-8-sig")
            for message in _missing_references(source, self.names, notices):
                missing.append(f"{path.relative_to(_ROOT)}:{message}")
        if notices:
            print("需人工核对的引用", dict(notices))
        self.assertFalse(missing, "\n".join(missing))

    def test_missing_literal_blocks_but_dynamic_and_optional_only_notify(self):
        source = "self.find_one('lost')\nself.click_box(target)\nself._optional_box('extra')\nself.wait_feature('ok')"
        notices = Counter()
        self.assertEqual(["1 find_one('lost')"], _missing_references(source, {"ok"}, notices))
        self.assertEqual(2, notices.total())

    def test_broken_annotation_is_rejected(self):
        broken = {**self.coco, "annotations": [{**self.coco["annotations"][0], "image_id": -1}]}
        with self.assertRaisesRegex(AssertionError, "缺少关联图集"):
            self._check_annotations(broken)

    def test_registry_references_exist_in_coco(self):
        references = {}
        for name, spec in SCREENS.items():
            refs = (set(spec.get("features") or []) | set(spec.get("any_features") or [])
                    | set(spec.get("absent") or []))
            for key in ("ocr_box", "feature_box"):
                box = spec.get(key)
                if isinstance(box, str):
                    refs.add(box)
            if refs:
                references[name] = refs
        self.assertTrue(references, "SCREENS 里没有任何特征引用，校验形同虚设")

        coco_names = self.names
        missing = {name: sorted(refs - coco_names) for name, refs in references.items()
                   if refs - coco_names}
        if missing:
            lines = ["注册表引用了 coco 中不存在的特征:"]
            for name, absent in missing.items():
                lines.append(f"  {name}: {', '.join(absent)}")
            self.fail("\n".join(lines))

    def test_no_empty_spec(self):
        empty = [name for name, spec in SCREENS.items()
                 if not spec.get("features") and not spec.get("keywords")
                 and not spec.get("any_features")]
        self.assertEqual([], empty, f"以下界面没有任何判定条件: {empty}")

    def test_no_region_names_in_feature_lists(self):
        offenders = {}
        for name, spec in SCREENS.items():
            regions = sorted(ref for key in ("features", "any_features", "absent")
                             for ref in (spec.get(key) or []) if ref.startswith("box_"))
            if regions:
                offenders[name] = regions
        self.assertEqual({}, offenders, f"以下界面把 coco 区域（box_ 前缀）当特征用了: {offenders}")

    def test_task_screen_literals_exist_in_registry(self):
        missing = []
        for path in sorted((_ROOT / "src/tasks").rglob("*.py")):
            source = path.read_text(encoding="utf-8-sig")
            for line, method, screen in _screen_references(source):
                if screen not in SCREENS:
                    missing.append(f"{path.relative_to(_ROOT)}:{line} {method}({screen!r})")
        self.assertEqual([], missing, "任务引用了未注册的界面:\n" + "\n".join(missing))

    def test_template_asset_literals_exist(self):
        missing = []
        for path in sorted((_ROOT / "src").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if (isinstance(node, ast.Constant) and isinstance(node.value, str)
                        and node.value.startswith("assets/template/")):
                    if not (_ROOT / node.value).is_file():
                        missing.append(f"{path.relative_to(_ROOT)}:{node.lineno} {node.value!r}")
        self.assertEqual([], missing, "引用了不存在的小模板文件:\n" + "\n".join(missing))


if __name__ == '__main__':
    unittest.main()
