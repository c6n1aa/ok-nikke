"""ONNX OCR 检测器只缩小超限图像，EventStageMixin 和 VisionMixin 在裁剪后统一预放大。"""

TILE_LIMIT = 960
UPSCALE_MAX = 2.0


def upscale(box, scale=1.0):
    if scale >= 1.0:
        return 1.0
    longest = max(int(box.width), int(box.height), 1)
    return min(UPSCALE_MAX, max(1.0, TILE_LIMIT / longest))
