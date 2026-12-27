import os

import cv2
from ok.feature.Box import Box
from ok.feature.FeatureSet import scale_box
from ok.task.exceptions import WaitFailedException
from ok.util.color import calculate_colorfulness

from src import (
    event_banner,
    ocr_scale,
    resolution,
)


class VisionMixin:
    _LOBBY_RIGHT_PANEL = "box_lobby_right_side_panel"

    def _lobby_right_panel(self):
        try:
            box = self.get_box_by_name(self._LOBBY_RIGHT_PANEL)
        except ValueError:
            box = None
        if box is None:
            raise WaitFailedException(f"缺少区域特征: {self._LOBBY_RIGHT_PANEL}")
        return box

    def _find_lobby_right_entry(self, name, use_gray_scale=False):
        return self.find_one(name, box=self._lobby_right_panel(), use_gray_scale=use_gray_scale)

    def _ref_scale(self, ref_width=resolution.REF_WIDTH, ref_height=resolution.REF_HEIGHT):
        return resolution.screen_scale(self.width, self.height, ref_width, ref_height)

    def _ocr_region_upscaled(self, box):
        frame = self.frame
        if frame is None:
            return []
        upscale = ocr_scale.upscale(box, self._ref_scale())
        x, y = int(box.x), int(box.y)
        crop = frame[y:y + int(box.height), x:x + int(box.width)]
        if upscale > 1.0:
            crop = cv2.resize(crop, None, fx=upscale, fy=upscale, interpolation=cv2.INTER_CUBIC)
        found = []
        for item in self.ocr(frame=crop):
            mapped = Box(item.x, item.y, item.width, item.height, confidence=item.confidence, name=item.name)
            scale_box(mapped, upscale)
            mapped.x += x
            mapped.y += y
            found.append(mapped)
        return found

    def find_scaled_template(self, feature_name: str, template_path: str, ref_width: int = 2560,
                             ref_height: int = 1440, **kwargs):
        """ref_width 和 ref_height 指裁剪模板时的原图尺寸，其余匹配参数传给 find_one。"""
        scale = self._ref_scale(ref_width, ref_height)
        if scale <= 0:
            return None
        cache_key = (os.path.abspath(template_path), round(scale, 6))
        template = self._scaled_template_cache.get(cache_key)
        if template is None:
            template = cv2.imread(template_path)
            if template is None:
                raise FileNotFoundError(f'template not found: {template_path}')
            if scale != 1:
                interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
                template = cv2.resize(template, (0, 0), fx=scale, fy=scale, interpolation=interp)
            self._scaled_template_cache[cache_key] = template
        return self.find_one(feature_name, template=template, **kwargs)

    def find_event_row(self, feature_name: str, banner, box=None, threshold: float = 0.8, limit: int = 1):
        """命中框只覆盖 event_banner.SUBJECT 裁出的局部图案。"""
        if resolution.screen_scale(self.width, self.height) <= 0:
            return None
        image = cv2.imread(banner) if isinstance(banner, str) else banner
        if image is None:
            raise FileNotFoundError(f'event banner not found: {banner}')
        if isinstance(box, str):
            box = self.get_box_by_name(box)
        elif box is None:
            box = self.get_box_by_name(event_banner.SEARCH_BOX)
        row_width = event_banner.row_width(self.width, self.height)
        template = event_banner.build_row_template(image, row_width)
        reuse_score = limit == 1 and threshold >= 0.001
        best = self.find_one(feature_name, template=template, box=box,
                             threshold=0.001 if reuse_score else threshold, limit=limit)
        if best is not None and (not reuse_score or best.confidence >= threshold):
            return best
        for scale in event_banner.FALLBACK_SCALES:
            scaled = event_banner.build_row_template(image, row_width, scale)
            found = self.find_one(feature_name, template=scaled, box=box, threshold=threshold, limit=limit)
            if found is not None:
                return found
        if not reuse_score:
            best = self.find_one(feature_name, template=template, box=box, threshold=0.001, limit=1)
        if best is not None:
            self.log_debug(f"活动 {feature_name} 未达阈值 {threshold}：最高匹配分 {best.confidence:.3f} @ {best}")
        return None

    def find_red_dot(self, box, template_path=None, threshold=0.6, min_blob_area=8,
                     ref_width=2560, ref_height=1440, use_color_fallback=True) -> Box | None:
        box = self.get_box_by_name(box)
        if box is None:
            raise ValueError("find_red_dot 必须传入有效的 box 区域")
        if template_path is not None:
            found = self.find_scaled_template(
                "red_dot", template_path,
                ref_width=ref_width, ref_height=ref_height,
                box=box, threshold=threshold,
            )
            if found is not None:
                return found
        if not use_color_fallback:
            return None
        frame = self.frame
        if frame is None:
            return None
        x1, y1 = max(box.x, 0), max(box.y, 0)
        x2, y2 = min(box.x + box.width, frame.shape[1]), min(box.y + box.height, frame.shape[0])
        if x2 <= x1 or y2 <= y1:
            return None
        roi = frame[y1:y2, x1:x2]
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
        m1 = cv2.inRange(hsv, (0, 40, 40), (12, 255, 255))
        m2 = cv2.inRange(hsv, (165, 40, 40), (180, 255, 255))
        mask = cv2.bitwise_or(m1, m2)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(contours, key=cv2.contourArea, reverse=True):
            if cv2.contourArea(c) >= min_blob_area:
                cx, cy, cw, ch = cv2.boundingRect(c)
                return Box(x1 + cx, y1 + cy, cw, ch, name="red_dot_color")
        return None

    def is_feature_enabled(self, box: Box, colorfulness_thresh: float = 0.1, after_sleep: float = 0) -> bool:
        """无帧或裁剪区域为空时也返回 True，涉及消耗的操作需另行确认。"""
        frame = self.frame
        if frame is None:
            if after_sleep > 0:
                self.sleep(after_sleep)
            return True
        x1, y1 = max(box.x, 0), max(box.y, 0)
        x2, y2 = min(box.x + box.width, frame.shape[1]), min(box.y + box.height, frame.shape[0])
        if x2 <= x1 or y2 <= y1:
            if after_sleep > 0:
                self.sleep(after_sleep)
            return True
        roi = frame[y1:y2, x1:x2]
        colorfulness = calculate_colorfulness(roi)
        result = colorfulness > colorfulness_thresh
        if after_sleep > 0:
            self.sleep(after_sleep)
        return result
