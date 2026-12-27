"""素材标定与坐标换算见 docs/screen-and-recovery.md 的「素材分辨率基准」。"""

REF_WIDTH = 2560
REF_HEIGHT = 1440


def screen_scale(screen_width, screen_height, ref_width=REF_WIDTH, ref_height=REF_HEIGHT):
    if not screen_width or not screen_height:
        return 0.0
    return min(screen_width / ref_width, screen_height / ref_height)
