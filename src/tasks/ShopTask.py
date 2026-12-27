import os
import re

import cv2
import numpy as np
from ok.feature.Box import Box
from ok.task.exceptions import WaitFailedException

from src.tasks.NikkeBaseTask import NikkeBaseTask

_NO_CURRENCY_PATTERN = re.compile(r"资金不足", re.IGNORECASE)

_CODE_TEMPLATES = {
    "燃烧代码": os.path.join("assets", "template", "shop", "arena shop", "fire_code.png"),
    "风压代码": os.path.join("assets", "template", "shop", "arena shop", "wind_code.png"),
    "铁甲代码": os.path.join("assets", "template", "shop", "arena shop", "iron_code.png"),
    "电击代码": os.path.join("assets", "template", "shop", "arena shop", "electric_code.png"),
    "水冷代码": os.path.join("assets", "template", "shop", "arena shop", "water_code.png"),
}

_ARENA_FIXED_SLOT = {
    "代码手册选择宝箱": 4,
    "简介个性化礼包": 5,
    "公司武器熔炉": 6,
}

_RECYCLING_BONE_SLOT = [
    "优秀团队合作宝箱",
    "保养工具箱II",
    "企业精选武装",
]

_BROKEN_CORE_SLOT = [
    "珠宝",
    "指挥官自由使用卷",
    "极乐净土VIP餐券",
    "米西利斯VIP卡",
    "泰特拉VIP护理券",
    "朝圣者补给套组交换券",
    "反常年券",
    "信用点盒",
    "战斗数据辑盒",
    "芯尘盒",
    "信用点",
    "成长套组：1H（活动限定）",
    "简介个性化礼包（活动限定）",
]


class ShopTask(NikkeBaseTask):
    done_keys = {
        "shop_general": "day",
        "shop_arena": "day",
        "shop_recycling": "week",
    }

    def is_completed(self):
        checks = []
        if self.config.get("普通商店"):
            checks.append(self.is_done("shop_general", "day"))
        if self.config.get("竞技场商店"):
            checks.append(self.is_done("shop_arena", "day"))
        if self.config.get("废铁商店"):
            checks.append(self.is_done("shop_recycling", "week"))
        return bool(checks) and all(checks)

    GRID_ORIGIN = (155, 711)
    GRID_DX = 216
    GRID_CARD_W = 204
    GRID_CARD_H = 327
    GRID_ROW_Y = (711, 1056)
    SOLD_OUT_Y_RATIO = (0.36, 0.55)
    SOLD_OUT_DARK_THR = 0.7
    SOLD_OUT_STD_THR = 30.0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._recycling_template_cache = {}
        self._purchase_pending = False
        self.name = "商店"
        self.description = "自动购买普通/竞技场/废铁商店商品。"
        self.default_config.update({
            "普通商店": True,
            "竞技场商店": False,
            "优先购买列": [""],
            "废铁商店": False,
            "废铁骨架优先购买列": [""],
            "破碎核心货币购买列": ["珠宝"],
        })
        self.config_description.update({
            "普通商店": "是否购买普通商店（每日免费刷新）。",
            "竞技场商店": "是否购买竞技场商店。",
            "优先购买列": "竞技场商店要购买的商品，按配置顺序购买。",
            "废铁商店": "是否购买废铁商店。",
            "废铁骨架优先购买列": "废铁商店要用骨头购买的商品，按配置顺序购买。",
            "破碎核心货币购买列": "废铁商店要用核心购买的商品，按配置顺序购买。",
        })
        self.config_type.update({
            "竞技场商店": {
                "sub_configs": {
                    True: ["优先购买列"],
                    False: [],
                },
            },
            "优先购买列": {
                "type": "drop_down",
                "options_available": list(_CODE_TEMPLATES) + list(_ARENA_FIXED_SLOT),
            },
            "废铁商店": {
                "sub_configs": {
                    True: ["废铁骨架优先购买列", "破碎核心货币购买列"],
                    False: [],
                },
            },
            "废铁骨架优先购买列": {
                "type": "drop_down",
                "options_available": list(_RECYCLING_BONE_SLOT),
            },
            "破碎核心货币购买列": {
                "type": "drop_down",
                "options_available": list(_BROKEN_CORE_SLOT),
            },
        })

    def _grid_scale(self):
        return min(self.width / 2560, self.height / 1440)

    def _cell_box(self, row, col):
        s = self._grid_scale()
        x = int((self.GRID_ORIGIN[0] + (col - 1) * self.GRID_DX) * s)
        y = int(self.GRID_ROW_Y[row - 1] * s)
        w = int(self.GRID_CARD_W * s)
        h = int(self.GRID_CARD_H * s)
        return Box(x, y, w, h, name=f"cell_{row}_{col}")

    def _cell_center(self, row, col):
        box = self._cell_box(row, col)
        return box.x + box.width // 2, box.y + box.height // 2

    def _is_sold_out(self, box):
        frame = self.frame
        if frame is None:
            return False
        if box.x + box.width > frame.shape[1] or box.y + box.height > frame.shape[0]:
            return False
        y0 = int(box.y + box.height * self.SOLD_OUT_Y_RATIO[0])
        y1 = int(box.y + box.height * self.SOLD_OUT_Y_RATIO[1])
        region = frame[y0:y1, box.x:box.x + box.width].astype(np.float32)
        b_ch, g_ch, r_ch = region[:, :, 0], region[:, :, 1], region[:, :, 2]
        lum = 0.299 * r_ch + 0.587 * g_ch + 0.114 * b_ch
        dark = float((lum < 100).mean())
        std = float(lum.std())
        return dark > self.SOLD_OUT_DARK_THR and std < self.SOLD_OUT_STD_THR

    def _hit_no_currency(self):
        try:
            return bool(self.ocr(box="box_shop_no_currency", match=_NO_CURRENCY_PATTERN))
        except ValueError:
            return False

    def _purchase_result(self, cell):
        if self._hit_no_currency():
            return "insufficient"
        if self.find_one("shop_buy_confirm", box=self.get_box_by_name("box_shop_buy_confirm")) is not None:
            return None
        if self.ocr(x=1 / 3, y=0.6, to_x=2 / 3, to_y=1,
                    match=[self._MASK_CLAIM_PATTERN, self._MASK_ANYWHERE_PATTERN, self._CLICK_TO_PROCEED_PATTERN]):
            return "reward"
        if self._is_sold_out(cell) and self.is_screen("shop"):
            return "sold"
        return None

    def _buy_cell(self, confirm_feature, row=None, col=None, box=None):
        if box is not None:
            cx, cy = box.x + box.width // 2, box.y + box.height // 2
        else:
            cx, cy = self._cell_center(row, col)
        self.click(cx, cy, after_sleep=1)
        confirm_box = self.wait_feature(confirm_feature, box=self.get_box_by_name("box_shop_buy_confirm"),
                                        time_out=5, raise_if_not_found=False)
        if confirm_box is None:
            raise WaitFailedException("购买弹窗未出现")
        max_box = self.find_one("shop_buy_max", box=self.get_box_by_name("box_shop_buy_max"))
        if max_box is not None:
            self.click_box(max_box, after_sleep=0.5)
        # 确认点击可能已扣款，try_step 重入时不得重复提交。
        self._purchase_pending = True
        self.click_box(confirm_box, after_sleep=0.1)
        cell = box if box is not None else self._cell_box(row, col)
        result = self._wait_outcome(lambda: self._purchase_result(cell), time_out=5, interval=0.1,
                                    stable=0.35, immediate=("insufficient", "reward"))
        if result is None:
            raise WaitFailedException("购买结果待核实，停止当前商店购买")
        if result == "insufficient":
            self._purchase_pending = False
            self.log_warning("资金不足，停止当前商店购买。")
            self.wait_click_feature("shop_buy_close", box=self.get_box_by_name("box_shop_buy_close"), time_out=3, raise_if_not_found=True, after_sleep=1)
            return False
        if result == "reward" and not self.dismiss_all_popups(time_out=3, wait_for_popup=True):
            raise WaitFailedException("购买奖励遮罩未确认关闭")
        self._purchase_pending = False
        self.next_frame()
        return True

    def _do_general_shop(self):
        if not self._is_sold_out(self._cell_box(1, 1)):
            if not self._buy_cell("shop_buy_confirm", row=1, col=1):
                return
        try:
            free_box = self.get_box_by_name("box_shop_general_free")
        except ValueError:
            raise WaitFailedException("box_shop_general_free 特征缺失") from None
        if not self.wait_until(lambda: self.is_feature_enabled(free_box), time_out=5, raise_if_not_found=False):
            self.log_info("普通商店无免费刷新机会，跳过。")
            return
        self.click_box("box_shop_general_refresh", after_sleep=1)
        if self.wait_feature("general_shop_refresh_free", time_out=5, raise_if_not_found=False) is not None:
            self.wait_click_feature("general_shop_refresh_confirm", time_out=5, raise_if_not_found=True, after_sleep=2)
            self.next_frame()
            if not self._is_sold_out(self._cell_box(1, 1)):
                self._buy_cell("shop_buy_confirm", row=1, col=1)
        else:
            self.wait_click_feature("general_shop_refresh_cancel", time_out=5, raise_if_not_found=True, after_sleep=1)

    def _do_arena_shop(self):
        for item in self.config.get("优先购买列", []):
            if item in _CODE_TEMPLATES:
                template_path = _CODE_TEMPLATES[item]
                for col in range(1, 4):
                    if self._is_sold_out(self._cell_box(1, col)):
                        continue
                    if self.find_scaled_template(item, template_path, box=self._cell_box(1, col)) is not None:
                        if not self._buy_cell("shop_buy_confirm", row=1, col=col):
                            return
            else:
                col = _ARENA_FIXED_SLOT.get(item)
                if col is None:
                    continue
                if not self._is_sold_out(self._cell_box(1, col)):
                    if not self._buy_cell("shop_buy_confirm", row=1, col=col):
                        return

    _RECYCLING_CARD_W = 206
    _RECYCLING_CARD_H = 316
    _RECYCLING_SCROLLS = 2

    _RECYCLING_ICON_TEMPLATES = {
        "优秀团队合作宝箱": ("assets/template/shop/recycling shop/teamwork.png", 0.296, 0.253),
        "保养工具箱II": ("assets/template/shop/recycling shop/toolbox2.png", 0.306, 0.272),
        "企业精选武装": ("assets/template/shop/recycling shop/gear.png", 0.282, 0.244),
        "珠宝": ("assets/template/shop/recycling shop/jewel.png", 0.284, 0.232),
        "指挥官自由使用卷": ("assets/template/shop/recycling shop/commander_ticket.png", 0.284, 0.232),
        "极乐净土VIP餐券": ("assets/template/shop/recycling shop/elysion_vip.png", 0.282, 0.228),
        "米西利斯VIP卡": ("assets/template/shop/recycling shop/missilis_vip.png", 0.272, 0.237),
        "泰特拉VIP护理券": ("assets/template/shop/recycling shop/tetra_vip.png", 0.272, 0.228),
        "朝圣者补给套组交换券": ("assets/template/shop/recycling shop/pilgrim_ticket.png", 0.282, 0.231),
        "反常年券": ("assets/template/shop/recycling shop/anomaly_ticket.png", 0.286, 0.233),
        "信用点盒": ("assets/template/shop/recycling shop/credit_case.png", 0.277, 0.231),
        "战斗数据辑盒": ("assets/template/shop/recycling shop/battle_data.png", 0.277, 0.231),
        "芯尘盒": ("assets/template/shop/recycling shop/core_dust.png", 0.277, 0.231),
        "信用点": ("assets/template/shop/recycling shop/credit.png", 0.284, 0.232),
        "成长套组：1H（活动限定）": ("assets/template/shop/recycling shop/growth_set.png", 0.301, 0.231),
        "简介个性化礼包（活动限定）": ("assets/template/shop/recycling shop/custom_pack.png", 0.296, 0.231),
    }

    def _find_all_scaled_template(self, feature_name, template_path, box, threshold=0.8,
                                  ref_width=2560, ref_height=1440):
        scale = min(self.width / ref_width, self.height / ref_height)
        if scale <= 0:
            return []
        cache_key = (os.path.abspath(template_path), round(scale, 6))
        template = self._recycling_template_cache.get(cache_key)
        if template is None:
            template = cv2.imread(template_path)
            if template is None:
                self.log_warning(f"废铁图标模板缺失，跳过：{template_path}")
                return []
            if scale != 1:
                interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR
                template = cv2.resize(template, (0, 0), fx=scale, fy=scale, interpolation=interp)
            self._recycling_template_cache[cache_key] = template
        return self.find_feature(template=template, threshold=threshold, box=box, limit=0)

    def _recycling_card_box_from_hit(self, hit, off_x, off_y):
        s = self._grid_scale()
        cw = int(self._RECYCLING_CARD_W * s)
        ch = int(self._RECYCLING_CARD_H * s)
        x = int(hit.x - off_x * cw)
        y = int(hit.y - off_y * ch)
        return Box(x, y, cw, ch, name=hit.name)

    def _box_overlap(self, a, b):
        ix = max(0, min(a.x + a.width, b.x + b.width) - max(a.x, b.x))
        iy = max(0, min(a.y + a.height, b.y + b.height) - max(a.y, b.y))
        inter = ix * iy
        area = a.width * a.height
        return area > 0 and inter / area > 0.5

    def _recycling_scroll_down(self, search):
        x = int(search.x + search.width // 2)
        y1 = int(search.y + search.height * 0.8)
        y2 = int(search.y + search.height * 0.25)
        self.swipe(x, y1, x, y2, duration=0.4, after_sleep=1.0)

    def _do_recycling_shop(self):
        def configured(key):
            return [i for i in dict.fromkeys(self.config.get(key, [])) if i in self._RECYCLING_ICON_TEMPLATES]

        bone_items = configured("废铁骨架优先购买列")
        core_items = [i for i in configured("破碎核心货币购买列") if i not in bone_items]
        if not bone_items and not core_items:
            return
        search = self.get_box_by_name("box_shop_item_area")
        bone_done = not bone_items
        core_done = not core_items
        for scroll in range(self._RECYCLING_SCROLLS + 1):
            targets = []
            for item in bone_items + ([] if core_done else core_items):
                tpl_path, off_x, off_y = self._RECYCLING_ICON_TEMPLATES[item]
                hits = self._find_all_scaled_template(item, tpl_path, box=search, threshold=0.8)
                for hit in hits:
                    card = self._recycling_card_box_from_hit(hit, off_x, off_y)
                    if card.y < search.y:
                        continue
                    is_bone = item in bone_items
                    targets.append((card, is_bone))
            deduped = []
            for card, is_bone in targets:
                if any(self._box_overlap(card, c) for c, _ in deduped):
                    continue
                deduped.append((card, is_bone))
            for card, is_bone in deduped:
                if is_bone and bone_done:
                    continue
                if not is_bone and core_done:
                    continue
                if self._is_sold_out(card):
                    continue
                if not self._buy_cell("shop_buy_confirm", box=card):
                    if is_bone:
                        bone_done = True
                    else:
                        core_done = True
                    if bone_done and core_done:
                        return
            if scroll < self._RECYCLING_SCROLLS:
                self._recycling_scroll_down(search)

    def _assert_shop_title(self, keyword):
        try:
            title_box = self.get_box_by_name("box_shop_title")
        except ValueError:
            raise WaitFailedException("box_shop_title 特征缺失") from None
        if self.wait_ocr(box=title_box, match=re.compile(keyword, re.IGNORECASE), time_out=10,
                         raise_if_not_found=False) is None:
            raise WaitFailedException(f"未确认进入商店：{keyword}")

    def _enter_general_shop(self):
        self.transition("shop", click_feature="shop", time_out=10, wait_confirm=10, after_sleep=2)
        self._assert_shop_title("普通商店")

    def _switch_to_arena(self):
        self.wait_click_feature("shop_arena", time_out=10, raise_if_not_found=True, after_sleep=2)
        self._assert_shop_title("竞技场商店")

    def _switch_to_recycling(self):
        self.wait_click_feature("shop_recyling", time_out=10, raise_if_not_found=True, after_sleep=2)
        self._assert_shop_title("废铁商店")

    def _pending_shops(self):
        return {
            name: (key, period, switch, buy)
            for name, key, period, switch, buy in (
                ("普通商店", "shop_general", "day", None, self._do_general_shop),
                ("竞技场商店", "shop_arena", "day", self._switch_to_arena, self._do_arena_shop),
                ("废铁商店", "shop_recycling", "week", self._switch_to_recycling, self._do_recycling_shop),
            )
            if self.config.get(name) and not self.is_done(key, period)
        }

    def _combined_shop_step(self, pending):
        if self._purchase_pending or not pending:
            self._exit_to_lobby()
            return
        self._enter_general_shop()
        for name, (key, period, switch, buy) in list(pending.items()):
            try:
                if switch is not None:
                    switch()
                buy()
            except WaitFailedException as exc:
                if self._purchase_pending:
                    self._report_result(name, "待核实")
                    raise
                self.log_warning(f"{name}失败，跳过：{exc}")
                continue
            del pending[name]
            self.mark_done(key, period)
        self._exit_to_lobby()

    def run(self):
        self.log_info("商店任务开始。")
        pending = self._pending_shops()
        if not pending:
            self.log_info("商店无待办，跳过。")
            if not self.is_screen("lobby"):
                self.ensure_screen("lobby", raise_on_fail=False)
            return
        if not self.ensure_screen("lobby", raise_on_fail=False):
            self._report_result("商店", "执行失败")
            self.log_error("未能进入游戏大厅，中止商店任务。")
            return
        self._purchase_pending = False
        success = self.try_step(lambda: self._combined_shop_step(pending), name="商店", raise_on_fail=False)
        if not self._purchase_pending:
            self._report_result("商店", "已完成" if success and not pending else "执行失败")
