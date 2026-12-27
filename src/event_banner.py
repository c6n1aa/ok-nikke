import cv2

from src.resolution import REF_HEIGHT, REF_WIDTH, screen_scale

ROW_WIDTH_AT_REF = 749
SUBJECT = (0.60, 0.00, 0.95, 0.70)  # 末行可能仅露出上方 70%，左下角还有日期浮层。
SEARCH_BOX = 'box_event_banner_area'
FALLBACK_SCALES = (0.97, 0.98, 0.99, 1.01, 1.02, 1.03)


def row_width(screen_width, screen_height, ref_width=REF_WIDTH, ref_height=REF_HEIGHT):
    return ROW_WIDTH_AT_REF * screen_scale(screen_width, screen_height, ref_width, ref_height)


def build_row_template(banner, row_width_px, scale=1.0):
    if banner is None or getattr(banner, 'size', 0) == 0 or banner.ndim != 3:
        raise ValueError('event banner image is empty or not a BGR image')
    height, width = banner.shape[:2]
    target_w = max(8, int(round(row_width_px * scale)))
    target_h = max(8, int(round(target_w * height / width)))
    factor = target_w / width
    interpolation = cv2.INTER_AREA if factor < 1 else cv2.INTER_LINEAR
    resized = cv2.resize(banner, (target_w, target_h), interpolation=interpolation)
    x1, y1, x2, y2 = SUBJECT
    return resized[int(target_h * y1):int(target_h * y2), int(target_w * x1):int(target_w * x2)]
