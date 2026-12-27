import cv2

from src import event_banner
from src.tasks.event._const import (
    _SCROLL_AFTER_SLEEP,
    _SCROLL_SWIPE_DURATION,
    _SCROLL_TOP_MAX_SWIPES,
    _SCROLL_UNCHANGED_RATIO,
    _SWIPE_END_RATIO,
    _SWIPE_START_RATIO,
)


class EventCommonMixin:
    def _optional_box(self, box_name):
        try:
            return self.get_box_by_name(box_name)
        except ValueError:
            return None

    def _list_area_box(self):
        return self._optional_box(event_banner.SEARCH_BOX)

    def _list_area_frame(self, box):
        frame = self.frame
        if frame is None:
            return None
        x1, y1 = max(box.x, 0), max(box.y, 0)
        x2, y2 = min(box.x + box.width, frame.shape[1]), min(box.y + box.height, frame.shape[0])
        if x2 <= x1 or y2 <= y1:
            return None
        return frame[y1:y2, x1:x2]

    def _region_changed(self, before, after):
        if before is None or after is None or before.shape != after.shape:
            return True
        diff = cv2.absdiff(before, after)
        return float((diff > 10).sum()) / diff.size > _SCROLL_UNCHANGED_RATIO

    def _swipe_list_up(self, box, start_ratio=_SWIPE_START_RATIO):
        x = box.x + box.width // 2
        self.swipe(x, box.y + box.height * start_ratio, x, box.y + box.height * _SWIPE_END_RATIO,
                   duration=_SCROLL_SWIPE_DURATION, after_sleep=_SCROLL_AFTER_SLEEP)

    def _swipe_list_down(self, box, start_ratio=_SWIPE_START_RATIO):
        x = box.x + box.width // 2
        self.swipe(x, box.y + box.height * _SWIPE_END_RATIO, x, box.y + box.height * start_ratio,
                   duration=_SCROLL_SWIPE_DURATION, after_sleep=_SCROLL_AFTER_SLEEP)

    def _scroll_area(self, swipe, box, start_ratio, max_steps):
        before = self._list_area_frame(box)
        for count in range(max_steps):
            swipe(box, start_ratio)
            after = self._list_area_frame(box)
            if not self._region_changed(before, after):
                return count
            before = after
        return max_steps

    def _scroll_list_to_top(self, box=None, start_ratio=_SWIPE_START_RATIO):
        box = self._list_area_box() if box is None else box
        if box is None:
            return
        self._scroll_area(self._swipe_list_down, box, start_ratio, _SCROLL_TOP_MAX_SWIPES)

    def _scroll_list_down(self, steps, box=None, start_ratio=_SWIPE_START_RATIO):
        if steps <= 0:
            return True
        box = self._list_area_box() if box is None else box
        if box is None:
            return False
        return self._scroll_area(self._swipe_list_up, box, start_ratio, steps) >= steps
