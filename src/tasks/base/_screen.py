import time
import weakref
from typing import Any

from ok.feature.Box import (
    Box,
    find_boxes_by_name,
)
from ok.task.exceptions import WaitFailedException

_CACHE_MISS = object()


class ScreenMixin:
    """执行器可绕过 next_frame 换帧，缓存还需校验帧对象身份。"""

    def _wait_outcome(self, probe, *, time_out, interval=0.25, stable=0.0, immediate=(), pre_action=None):
        """probe 返回 None 表示未确定，immediate 中的瞬时结果无需等待稳定。"""
        start = time.monotonic()
        previous = last = None
        since = start
        polls = 0

        def check():
            nonlocal previous, since, last, polls
            polls += 1
            value = probe()
            now = time.monotonic()
            if value is None or value != previous or (last is not None and now - last > max(2, interval * 4)):
                since = now
            previous, last = value, now
            if value is not None and (value in immediate or now - since >= stable):
                return value
            return None

        result = self.wait_until(check, time_out=time_out, settle_time=0, pre_action=pre_action,
                                 post_action=lambda: self.sleep(interval), raise_if_not_found=False)
        self.log_debug(f"{getattr(probe, '__name__', '状态')} 等待 {time.monotonic() - start:.2f}s，检测 {polls} 次，结果 {result}")
        return result

    def next_frame(self):
        frame = super().next_frame()
        self._screen_cache.clear()
        return frame

    def _cache_get(self, key) -> Any:
        if not self._screen_cache:
            return _CACHE_MISS
        frame = self.frame
        if frame is None or self._cache_frame() is not frame:
            self._screen_cache.clear()
            return _CACHE_MISS
        return self._screen_cache.get(key, _CACHE_MISS)

    def _cache_put(self, key, value):
        frame = self.frame
        if frame is None:
            self._screen_cache.clear()
            return
        if not self._screen_cache or self._cache_frame() is not frame:
            self._screen_cache.clear()
            self._cache_frame = weakref.ref(frame)
        self._screen_cache[key] = value

    def _find_feature_cached(self, name):
        key = ("feat", name)
        cached = self._cache_get(key)
        if cached is not _CACHE_MISS:
            return cached
        found = self.find_one(name)
        self._cache_put(key, found)
        return found

    @staticmethod
    def _ocr_box_key(box):
        if isinstance(box, Box):
            return ("box", round(box.x, 3), round(box.y, 3), round(box.width, 3), round(box.height, 3))
        return ("box", tuple(round(v, 3) for v in box))

    def _region_ocr_cached(self, box_key, box) -> list[Box]:
        key = ("ocr", box_key)
        cached = self._cache_get(key)
        if cached is not _CACHE_MISS:
            return cached
        if box is None:
            result = self.ocr()
        elif isinstance(box, (list, tuple)):
            result = self.ocr(*box)
        else:
            result = self._ocr_region_upscaled(box)
        self._cache_put(key, result)
        return result

    def register_screen(self, name: str, features=(), keywords=(), ocr_box=None, **extra):
        self.screens[name] = {
            "features": list(features),
            "keywords": list(keywords),
            "ocr_box": ocr_box,
            **extra,
        }

    def _screen_match(self, spec: dict) -> bool:
        features = spec.get("features")
        keywords = spec.get("keywords")
        absent = spec.get("absent") or []
        if features:
            for name in features:
                try:
                    found = self._find_feature_cached(name)
                except ValueError:
                    self.log_warning(f"界面特征缺失: {name}")
                    return False
                if found is None:
                    return False
            if not keywords:
                return self._check_absent(absent)
            if not self._match_ocr_keywords(spec):
                return False
            return self._check_absent(absent)
        if spec.get("any_features"):
            if not self._match_any_features(spec):
                return False
            if not keywords:
                return self._check_absent(absent)
            if not self._match_ocr_keywords(spec):
                return False
            return self._check_absent(absent)
        if keywords:
            if not self._match_ocr_keywords(spec):
                return False
            return self._check_absent(absent)
        self.log_warning(f"界面 {spec} 未配置判定条件")
        return False

    def _match_any_features(self, spec: dict) -> bool:
        raw_box = spec.get("feature_box")
        box = None
        if isinstance(raw_box, str):
            try:
                box = self.get_box_by_name(raw_box)
            except ValueError:
                box = None
        for name in spec.get("any_features") or ():
            try:
                found = self.find_one(name, box=box) if box is not None \
                    else self._find_feature_cached(name)
            except ValueError:
                self.log_warning(f"界面特征缺失: {name}")
                continue
            if found is not None:
                return True
        return False

    def _check_absent(self, absent) -> bool:
        for name in absent:
            try:
                if self._find_feature_cached(name) is not None:
                    return False
            except ValueError:
                self.log_warning(f"界面 absent 特征缺失: {name}")
        return True

    def _match_ocr_keywords(self, spec: dict) -> bool:
        raw_box = spec.get("ocr_box")
        box = None
        box_key = ("full", id(spec))
        if isinstance(raw_box, str):
            try:
                box = self.get_box_by_name(raw_box)
                box_key = self._ocr_box_key(box)
            except ValueError:
                box = None
        elif isinstance(raw_box, (list, tuple)):
            box = raw_box
            box_key = self._ocr_box_key(raw_box)
        elif raw_box is not None:
            box = raw_box
            box_key = self._ocr_box_key(raw_box)
        boxes = self._region_ocr_cached(box_key, box)
        matched = find_boxes_by_name(boxes, self.fix_match_regex(spec["keywords"]))
        return bool(matched)

    def current_screen(self) -> str | None:
        ordered = sorted(self.screens.items(), key=lambda item: -item[1].get("priority", 0))
        for name, spec in ordered:
            if self._screen_match(spec):
                return name
        return None

    def is_screen(self, name: str) -> bool:
        spec = self.screens.get(name)
        if spec is None:
            self.log_warning(f"未注册界面: {name}")
            return False
        return self._screen_match(spec)

    def wait_screen(self, name: str, time_out=10, raise_if_not_found=False):
        spec = self.screens.get(name)
        if spec is None:
            raise ValueError(f"未注册界面: {name}")
        min_frames = max(1, int(spec.get("min_frames", 1)))
        consecutive = {"hits": 0}

        def condition():
            if self._screen_match(spec):
                consecutive["hits"] += 1
            else:
                consecutive["hits"] = 0
            return consecutive["hits"] >= min_frames

        return self.wait_until(condition,
                               time_out=time_out,
                               raise_if_not_found=raise_if_not_found)

    def assert_screen(self, name: str, time_out=10):
        if not self.wait_screen(name, time_out=time_out):
            cur = self.current_screen()
            self.log_warning(f"界面断言失败: 期望 {name}，当前 {cur}")
            raise WaitFailedException(f"not on screen: {name} (current: {cur})")
