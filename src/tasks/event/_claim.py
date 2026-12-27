from ok.feature.Box import Box

from src.tasks.event._const import _CLAIM_ALL_PAD, _CLAIM_ALL_SCAN_BOX, _CLAIM_ALL_TEXT


class EventClaimMixin:
    def _find_claim_all(self):
        boxes = self.ocr(box=self.box_of_screen(*_CLAIM_ALL_SCAN_BOX),
                         match=[_CLAIM_ALL_TEXT])
        return boxes[0] if boxes else None

    def _claim_button_box(self, text_box):
        pad_w = text_box.width * _CLAIM_ALL_PAD[0]
        pad_h = text_box.height * _CLAIM_ALL_PAD[1]
        return Box(text_box.x - pad_w, text_box.y - pad_h,
                   text_box.width + pad_w * 2, text_box.height + pad_h * 2,
                   name="claim_all_button")

    def _close_claim_overlay(self, time_out=5):
        return self.close_overlay(
            keywords=(self._MASK_CLAIM_PATTERN, self._MASK_ANYWHERE_PATTERN, self._CLICK_TO_PROCEED_PATTERN),
            time_out=time_out, require_click=False,
        )

    def _claim_all_claimable(self):
        claim = self._find_claim_all()
        return claim is not None and self.is_feature_enabled(self._claim_button_box(claim))
