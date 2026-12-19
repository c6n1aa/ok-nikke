import os  # 路径拼接模块，拼装 assets/template/ 下代码模板的路径。
import re  # 正则模块，资金不足提示的 OCR 部分匹配使用。

import cv2  # OpenCV 模块，废铁商店图标模板读取与缩放使用。
import numpy as np  # 数值计算模块，SOLD OUT 横幅带的像素统计使用。
from ok.feature.Box import Box  # 框类型，构造网格每格的匹配区域。
from ok.task.exceptions import WaitFailedException  # 框架等待失败异常，子流程断言失败时抛出由 try_step 捕获。

from src.tasks.NikkeBaseTask import NikkeBaseTask  # 项目基类，所有任务统一继承它。

# 商店购买确认后的「资金不足」toast OCR 匹配模式：OCR 文本常带尾随句号（如「资金不足。」），
# 框架对普通字符串走全等、re.Pattern 走 re.search 部分匹配，必须用编译模式（同 ArkTask._SEASON_END_PATTERN）。
# 文案属游戏画面渲染文本：i18n 恢复后由 fix_match_regex 经 ok.po 在运行期翻译为对应游戏语言。
_NO_CURRENCY_PATTERN = re.compile(r"资金不足", re.IGNORECASE)

# 竞技场代码模板（第一列 1-3 格随机出现，用模板匹配识别），名称 -> 模板路径。
_CODE_TEMPLATES = {
    "燃烧代码": os.path.join("assets", "template", "shop", "arena shop", "fire_code.png"),  # 燃烧代码模板，源自 2560x1440 截图。
    "风压代码": os.path.join("assets", "template", "shop", "arena shop", "wind_code.png"),  # 风压代码模板，源自 2560x1440 截图。
    "铁甲代码": os.path.join("assets", "template", "shop", "arena shop", "iron_code.png"),  # 铁甲代码模板，源自 2560x1440 截图。
    "电击代码": os.path.join("assets", "template", "shop", "arena shop", "electric_code.png"),  # 电击代码模板，源自 2560x1440 截图。
    "水冷代码": os.path.join("assets", "template", "shop", "arena shop", "water_code.png"),  # 水冷代码模板，源自 2560x1440 截图。
}

# 竞技场第一列固定格位（列号从 1 开始），商品名 -> 列号。
_ARENA_FIXED_SLOT = {
    "代码手册选择宝箱": 4,  # 第一列第 4 格。
    "简介个性化礼包": 5,  # 第一列第 5 格。
    "公司武器熔炉": 6,  # 第一列第 6 格。
}

# 废铁骨架优先购买列候选商品名（下拉选项源；运行时按图标模板定位，列号已废弃）。
_RECYCLING_BONE_SLOT = [
    "优秀团队合作宝箱",  # 骨架：优秀团队合作宝箱。
    "保养工具箱II",  # 骨架：保养工具箱II。
    "企业精选武装",  # 骨架：企业精选武装。
]

# 破碎核心货币购买列候选商品名（下拉选项源；运行时按图标模板定位，格位已废弃）。
# 末尾两项为活动限定商品，仅活动期间出现。
_BROKEN_CORE_SLOT = [
    "珠宝",  # 核心：珠宝。
    "指挥官自由使用卷",  # 核心：指挥官自由使用卷。
    "极乐净土VIP餐券",  # 核心：极乐净土VIP餐券。
    "米西利斯VIP卡",  # 核心：米西利斯VIP卡。
    "泰特拉VIP护理券",  # 核心：泰特拉VIP护理券。
    "朝圣者补给套组交换券",  # 核心：朝圣者补给套组交换券。
    "反常年券",  # 核心：反常年券。
    "信用点盒",  # 核心：信用点盒。
    "战斗数据辑盒",  # 核心：战斗数据辑盒。
    "芯尘盒",  # 核心：芯尘盒。
    "信用点",  # 核心：信用点。
    "成长套组：1H（活动限定）",  # 核心：成长套组-活动限定（仅活动期间出现）。
    "简介个性化礼包（活动限定）",  # 核心：简介个性化礼包-活动限定（仅活动期间出现）。
]


class ShopTask(NikkeBaseTask):  # 商店自动兑换任务，继承项目基类。

    done_keys = {  # 完成状态：普通/竞技场商店（日常刷新），废铁商店（周常刷新）。
        "shop_general": "day",  # 普通商店日常完成状态。
        "shop_arena": "day",  # 竞技场商店日常完成状态。
        "shop_recycling": "week",  # 废铁商店周常完成状态。
    }

    def is_completed(self):  # 覆盖父类：只统计用户开启的子商店，开启的均已完成才算完成。
        checks = []  # 收集各开启子商店的完成状态。
        if self.config.get("普通商店"):  # 开启普通商店才纳入判断。
            checks.append(self.is_done("shop_general", "day"))  # 普通商店日常完成状态。
        if self.config.get("竞技场商店"):  # 开启竞技场商店才纳入判断。
            checks.append(self.is_done("shop_arena", "day"))  # 竞技场商店日常完成状态。
        if self.config.get("废铁商店"):  # 开启废铁商店才纳入判断。
            checks.append(self.is_done("shop_recycling", "week"))  # 废铁商店周常完成状态。
        return bool(checks) and all(checks)  # 至少开启一个且开启的全部完成才算完成。

    # 统一网格参数（源 2560x1440，运行时按当前分辨率等比缩放），取自联盟商店标定。
    GRID_ORIGIN = (155, 711)  # 第一格左上角 x, y（像素）。
    GRID_DX = 216  # 水平格子间距（像素）。
    GRID_CARD_W = 204  # 卡片宽度（像素）。
    GRID_CARD_H = 327  # 卡片高度（像素）。
    GRID_ROW_Y = (711, 1056)  # 每行左上角 y（像素），第一行 711、第二行 1056。
    SOLD_OUT_Y_RATIO = (0.36, 0.55)  # SOLD OUT 横幅带在卡片纵向的占比范围。
    SOLD_OUT_DARK_THR = 0.7  # 横幅带深色像素占比阈值。
    SOLD_OUT_STD_THR = 30.0  # 横幅带亮度标准差阈值。

    def __init__(self, *args, **kwargs):  # 初始化任务元数据与配置。
        super().__init__(*args, **kwargs)  # 必须先调用父类初始化。
        self._recycling_template_cache = {}  # 废铁图标模板缩放缓存（路径+缩放比 -> 缩放后矩阵）。
        self._purchase_pending = False
        self.name = "商店"  # 任务显示名称。
        self.description = "自动购买普通/竞技场/废铁商店商品。"  # 任务说明。
        self.default_config.update({  # 子任务专属设置，独立持久化到 configs/。
            "普通商店": True,  # 是否执行普通商店（每日免费刷新）。
            "竞技场商店": False,  # 是否执行竞技场商店（每日刷新），默认关闭。
            "优先购买列": [""],  # 竞技场商店优先购买的商品列表。
            "废铁商店": False,  # 是否执行废铁商店（每周刷新、商品固定），默认关闭。
            "废铁骨架优先购买列": [""],  # 废铁商店骨架优先购买的商品列表。
            "破碎核心货币购买列": ["珠宝"],  # 废铁商店货币购买的商品列表。
        })
        self.config_description.update({  # 每个配置项的帮助文本。
            "普通商店": "是否购买普通商店（每日免费刷新）。",
            "竞技场商店": "是否购买竞技场商店。",
            "优先购买列": "竞技场商店要购买的商品，按配置顺序购买。",
            "废铁商店": "是否购买废铁商店。",
            "废铁骨架优先购买列": "废铁商店要用骨头购买的商品，按配置顺序购买。",
            "破碎核心货币购买列": "废铁商店要用核心购买的商品，按配置顺序购买。",
        })
        self.config_type.update({  # 配置类型与显隐控制。
            "竞技场商店": {  # 布尔开关，启用时才展开竞技场配置。
                "sub_configs": {  # 开关联动子配置显隐。
                    True: ["优先购买列"],  # 启用时显示优先购买列。
                    False: [],  # 关闭时收起配置。
                },
            },
            "优先购买列": {  # 列表配置，从固定选项中添加并排序。
                "type": "drop_down",  # 下拉选项列表类型。
                "options_available": list(_CODE_TEMPLATES) + list(_ARENA_FIXED_SLOT),  # 5 个代码 + 3 个固定商品。
            },
            "废铁商店": {  # 布尔开关，启用时才展开废铁配置。
                "sub_configs": {  # 开关联动子配置显隐。
                    True: ["废铁骨架优先购买列", "破碎核心货币购买列"],  # 启用时显示两个购买列。
                    False: [],  # 关闭时收起配置。
                },
            },
            "废铁骨架优先购买列": {  # 列表配置，从固定选项中添加并排序。
                "type": "drop_down",  # 下拉选项列表类型。
                "options_available": list(_RECYCLING_BONE_SLOT),  # 3 个骨架商品。
            },
            "破碎核心货币购买列": {  # 列表配置，从固定选项中添加并排序。
                "type": "drop_down",  # 下拉选项列表类型。
                "options_available": list(_BROKEN_CORE_SLOT),  # 11 个货币商品。
            },
        })

    # ---- 网格工具 ----

    def _grid_scale(self):  # 计算源 2560x1440 到当前游戏分辨率的等比缩放比例。
        return min(self.width / 2560, self.height / 1440)  # 取宽高缩放的较小值，避免超出画面。

    def _cell_box(self, row, col):  # 返回 (row, col) 格缩放后的 Box，row/col 从 1 开始。
        s = self._grid_scale()  # 当前缩放比例。
        x = int((self.GRID_ORIGIN[0] + (col - 1) * self.GRID_DX) * s)  # 格子左上角 x。
        y = int(self.GRID_ROW_Y[row - 1] * s)  # 格子左上角 y。
        w = int(self.GRID_CARD_W * s)  # 格子宽度。
        h = int(self.GRID_CARD_H * s)  # 格子高度。
        return Box(x, y, w, h, name=f"cell_{row}_{col}")  # 构造并返回格子区域框。

    def _cell_center(self, row, col):  # 返回 (row, col) 格中心坐标。
        box = self._cell_box(row, col)  # 获取格子区域框。
        return box.x + box.width // 2, box.y + box.height // 2  # 返回中心点坐标。

    def _is_sold_out(self, box):  # 检测给定卡片 Box 是否 SOLD OUT：横幅带深色占比>阈值 且 亮度标准差<阈值；box 可来自网格或模板反推。
        frame = self.frame  # 当前帧（BGR），每次访问取最新帧。
        if frame is None:  # 无可用帧时视为非售罄。
            return False  # 返回非售罄。
        if box.x + box.width > frame.shape[1] or box.y + box.height > frame.shape[0]:  # 越界检查。
            return False  # 越界视为非售罄。
        y0 = int(box.y + box.height * self.SOLD_OUT_Y_RATIO[0])  # 横幅带上沿 y。
        y1 = int(box.y + box.height * self.SOLD_OUT_Y_RATIO[1])  # 横幅带下沿 y。
        region = frame[y0:y1, box.x:box.x + box.width].astype(np.float32)  # 裁剪横幅带区域并转浮点。
        b_ch, g_ch, r_ch = region[:, :, 0], region[:, :, 1], region[:, :, 2]  # 拆分 BGR 三通道。
        lum = 0.299 * r_ch + 0.587 * g_ch + 0.114 * b_ch  # 按标准系数计算亮度（等价于 RGB 顺序）。
        dark = float((lum < 100).mean())  # 深色像素（亮度<100）占比。
        std = float(lum.std())  # 亮度标准差。
        return dark > self.SOLD_OUT_DARK_THR and std < self.SOLD_OUT_STD_THR  # 同时满足两个条件判定为售罄。

    # ---- 购买流程 ----

    def _hit_no_currency(self):  # 检测购买确认后的「资金不足」toast：OCR 区域取 coco 标注的 box_shop_no_currency（已按分辨率缩放）。
        try:  # 区域特征可能缺失（如无可用帧）。
            return bool(self.ocr(box="box_shop_no_currency", match=_NO_CURRENCY_PATTERN))  # 区域内有命中即视为资金不足。
        except ValueError:  # 特征缺失。
            return False  # 视为未命中。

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

    def _buy_cell(self, confirm_feature, row=None, col=None, box=None):  # 点击格子并完成购买确认，返回 True 成功 / False 资金不足。
        if box is not None:  # 布局无关商品（废铁扫描反推的任意卡片框）。
            cx, cy = box.x + box.width // 2, box.y + box.height // 2  # 卡片中心坐标。
        else:  # 固定网格商品（普通/竞技场），按行列取格子中心。
            cx, cy = self._cell_center(row, col)  # 计算格子中心坐标。
        self.click(cx, cy, after_sleep=1)  # 点击格子弹出购买确认框并等待界面刷新。
        # 先独立确认「购买弹窗已出现」：以确认按钮在其标注区域内出现作为唯一判据（事件驱动，命中即返回）。
        # 这一步只判定不点击——确认框高度会浮动，故限定在 box_shop_buy_confirm 内识别，避免误点/漏点；
        # 弹窗未出现时与既有语义一致（抛等待失败，由 try_step 捕获恢复），暂不改调用方的失败语义。
        confirm_box = self.wait_feature(confirm_feature, box=self.get_box_by_name("box_shop_buy_confirm"),
                                        time_out=5, raise_if_not_found=False)  # 等待确认按钮出现 = 弹窗已渲染。
        if confirm_box is None:  # 弹窗始终未出现（点击落空/商品被抢等）。
            raise WaitFailedException("购买弹窗未出现")  # 保持既有失败语义，交由 try_step 恢复。
        # 弹窗已渲染，「是否有 MAX 按钮」是单帧事实，不必再盲等：直接查一次，命中才点。
        # 普通/竞技场弹窗无反应该特征（模板源自废铁弹窗），查不到即跳过，保持「可缺省」语义。
        max_box = self.find_one("shop_buy_max", box=self.get_box_by_name("box_shop_buy_max"))  # 单帧查询，不轮询。
        if max_box is not None:  # 存在 MAX 按钮才点击，置数量为上限。
            self.click_box(max_box, after_sleep=0.5)  # 点最大购买。
        self._purchase_pending = True
        self.click_box(confirm_box, after_sleep=0.1)
        cell = box if box is not None else self._cell_box(row, col)
        result = self._wait_outcome(lambda: self._purchase_result(cell), time_out=5, interval=0.1,
                                    stable=0.35, immediate=("insufficient", "reward"))
        if result is None:
            raise WaitFailedException("购买结果待核实，停止当前商店购买")
        if result == "insufficient":
            self._purchase_pending = False
            self.log_warning("资金不足，停止当前商店购买。")  # 记录资金不足。
            # 关闭购买道具弹窗才算结束：在 box_shop_buy_close 区域内找到 shop_buy_close 关闭按钮并点击。
            self.wait_click_feature("shop_buy_close", box=self.get_box_by_name("box_shop_buy_close"), time_out=3, raise_if_not_found=True, after_sleep=1)
            return False  # 返回失败，调用方据此停止当前商店。
        if result == "reward" and not self.dismiss_all_popups(time_out=3, wait_for_popup=True):
            raise WaitFailedException("购买奖励遮罩未确认关闭")
        self._purchase_pending = False
        self.next_frame()  # 刷新一帧，确保后续读取的是购买后的最新画面。
        return True  # 返回购买成功。

    # ---- 三家商店购买逻辑 ----

    def _do_general_shop(self):  # 普通商店：第一格未售罄则购买；购买/售罄后还有免费刷新机会则刷新再买，否则跳过。
        if not self._is_sold_out(self._cell_box(1, 1)):  # 第一格商品未售罄。
            if not self._buy_cell("shop_buy_confirm", row=1, col=1):
                return  # 购买第一列第 1 格商品。
        # 免费刷新机会用基类 is_feature_enabled 在 box_shop_general_free 区域做色彩判态：彩色高亮=有免费刷新，灰白=无。
        try:  # coco 特征可能缺失（含无帧瞬态，get_box_by_name 统一抛 ValueError）。
            free_box = self.get_box_by_name("box_shop_general_free")  # 免费刷新标志标注区域（已按当前分辨率缩放）。
        except ValueError:  # 区域缺失时转等待失败异常。
            raise WaitFailedException("box_shop_general_free 特征缺失") from None  # 由 try_step 捕获恢复，与 _assert_shop_title 同款兜底。
        if not self.wait_until(lambda: self.is_feature_enabled(free_box), time_out=5, raise_if_not_found=False):  # 等待区域变为高亮彩色；超时说明无免费刷新（time_out 兼容进店过场动画）。
            self.log_info("普通商店无免费刷新机会，跳过。")  # 记录跳过原因。
            return  # 无免费刷新机会直接结束。
        self.click_box("box_shop_general_refresh", after_sleep=1)  # 有免费刷新机会，点击免费刷新按钮。
        if self.wait_feature("general_shop_refresh_free", time_out=5, raise_if_not_found=False) is not None:  # 判断刷新确认弹窗是否零消耗。
            self.wait_click_feature("general_shop_refresh_confirm", time_out=5, raise_if_not_found=True, after_sleep=2)  # 确认刷新，多等一拍等货物刷新动画播完。
            self.next_frame()  # 刷新一帧，确保读取刷新后的画面。
            if not self._is_sold_out(self._cell_box(1, 1)):  # 刷新后第 1 格可购买（非售罄）则再买一次。
                self._buy_cell("shop_buy_confirm", row=1, col=1)  # 购买刷新后的第一列第 1 格。
        else:  # 刷新弹窗非零消耗（需花费货币）。
            self.wait_click_feature("general_shop_refresh_cancel", time_out=5, raise_if_not_found=True, after_sleep=1)  # 取消刷新（无免费机会）。

    def _do_arena_shop(self):  # 竞技场商店：代码模板匹配前 3 格 + 固定列 4/5/6。
        for item in self.config.get("优先购买列", []):  # 按用户配置的优先顺序遍历。
            if item in _CODE_TEMPLATES:  # 代码类商品，需在前 3 格模板匹配。
                template_path = _CODE_TEMPLATES[item]  # 取对应模板路径。
                for col in range(1, 4):  # 依次扫描第一列第 1-3 格。
                    if self._is_sold_out(self._cell_box(1, col)):  # 已售罄则跳过该格（含本商品刚在前面格位买完留下的 SOLD OUT）。
                        continue  # 检查下一格。
                    if self.find_scaled_template(item, template_path, box=self._cell_box(1, col)) is not None:  # 在该格区域命中模板。
                        if not self._buy_cell("shop_buy_confirm", row=1, col=col):  # 购买，货币不足则停止。
                            return  # 货币不足，结束竞技场购买。
                        # 同一代码可能在多个格位重复出现（如 fire_code 同时出现在 2、3 格），不跳出循环继续扫描，
                        # 把重复出现的每一份都买掉；已购格位会因 SOLD OUT 被上面检测跳过。
            else:  # 固定列位商品（代码手册/简介礼包/公司武器熔炉）。
                col = _ARENA_FIXED_SLOT.get(item)  # 取固定列号。
                if col is None:  # 未知商品名则跳过。
                    continue  # 处理下一个配置项。
                if not self._is_sold_out(self._cell_box(1, col)):  # 该格未售罄才购买。
                    if not self._buy_cell("shop_buy_confirm", row=1, col=col):  # 购买，货币不足则停止。
                        return  # 货币不足，结束竞技场购买。

    # ---- 废铁商店：布局无关身份扫描（兼容活动重排与下滑）----

    # 搜索区取 coco 标注 box_shop_item_area（源 2560x1440，运行时由 FeatureSet 缩放到当前分辨率）。
    _RECYCLING_CARD_W = 206  # 卡片宽（源，Canny 标定中位数）。
    _RECYCLING_CARD_H = 316  # 卡片高（源，Canny 标定中位数）。
    _RECYCLING_SCROLLS = 2  # 买完当前页后固定下滑次数（覆盖三行含活动复制版）。

    # 废铁商品图标模板：商品名 -> (模板路径, 图标在卡内偏移 x 比例, 图标在卡内偏移 y 比例)。
    # 偏移为模板匹配点（图标左上角）相对卡片左上角的比例；首商品已校正 0.294/0.242，
    # 其余商品需按各自模板标定（未标定前统一用首商品值，卡片框会有偏差，需实测校正）。
    # 各模板 PNG 需从 2560x1440 截图裁切，放到 assets/template/ 下；缺失时该商品被优雅跳过。
    _RECYCLING_ICON_TEMPLATES = {
        "优秀团队合作宝箱": ("assets/template/shop/recycling shop/teamwork.png", 0.296, 0.253),  # 骨架：优秀团队合作宝箱。
        "保养工具箱II": ("assets/template/shop/recycling shop/toolbox2.png", 0.306, 0.272),  # 骨架：保养工具箱II。
        "企业精选武装": ("assets/template/shop/recycling shop/gear.png", 0.282, 0.244),  # 骨架：企业精选武装。
        "珠宝": ("assets/template/shop/recycling shop/jewel.png", 0.284, 0.232),  # 核心：珠宝（中位数兜底）。
        "指挥官自由使用卷": ("assets/template/shop/recycling shop/commander_ticket.png", 0.284, 0.232),  # 核心：指挥官自由使用卷（中位数兜底）。
        "极乐净土VIP餐券": ("assets/template/shop/recycling shop/elysion_vip.png", 0.282, 0.228),  # 核心：极乐净土VIP餐券。
        "米西利斯VIP卡": ("assets/template/shop/recycling shop/missilis_vip.png", 0.272, 0.237),  # 核心：米西利斯VIP卡。
        "泰特拉VIP护理券": ("assets/template/shop/recycling shop/tetra_vip.png", 0.272, 0.228),  # 核心：泰特拉VIP护理券。
        "朝圣者补给套组交换券": ("assets/template/shop/recycling shop/pilgrim_ticket.png", 0.282, 0.231),  # 核心：朝圣者补给套组交换券。
        "反常年券": ("assets/template/shop/recycling shop/anomaly_ticket.png", 0.286, 0.233),  # 核心：反常年券。
        "信用点盒": ("assets/template/shop/recycling shop/credit_case.png", 0.277, 0.231),  # 核心：信用点盒（图标命中反推卡框已实测标定，跨格 find_all 自然命中多张）。
        "战斗数据辑盒": ("assets/template/shop/recycling shop/battle_data.png", 0.277, 0.231),  # 核心：战斗数据辑盒（图标命中反推卡框已实测标定，跨格）。
        "芯尘盒": ("assets/template/shop/recycling shop/core_dust.png", 0.277, 0.231),  # 核心：芯尘盒（图标命中反推卡框已实测标定，跨格）。
        "信用点": ("assets/template/shop/recycling shop/credit.png", 0.284, 0.232),  # 核心：信用点（中位数兜底）。
        "成长套组：1H（活动限定）": ("assets/template/shop/recycling shop/growth_set.png", 0.301, 0.231),  # 核心：成长套组-活动限定商品。
        "简介个性化礼包（活动限定）": ("assets/template/shop/recycling shop/custom_pack.png", 0.296, 0.231),  # 核心：简介个性化礼包-活动限定商品。
    }

    def _find_all_scaled_template(self, feature_name, template_path, box, threshold=0.8,
                                  ref_width=2560, ref_height=1440):  # 多命中模板匹配：缩放模板后返回搜索区内全部命中框。
        scale = min(self.width / ref_width, self.height / ref_height)  # 等比例缩放，取小者避免超出。
        if scale <= 0:  # 分辨率无效（测试环境无窗口/帧）时无法缩放，返回空。
            return []
        cache_key = (os.path.abspath(template_path), round(scale, 6))  # 按 路径+缩放比 缓存缩放后模板。
        template = self._recycling_template_cache.get(cache_key)
        if template is None:
            template = cv2.imread(template_path)  # 读取小图模板。
            if template is None:  # 模板缺失则跳过该商品，不报错中断。
                self.log_warning(f"废铁图标模板缺失，跳过：{template_path}")  # 记录缺失模板。
                return []
            if scale != 1:
                interp = cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR  # 缩小用 AREA，放大用 LINEAR。
                template = cv2.resize(template, (0, 0), fx=scale, fy=scale, interpolation=interp)
            self._recycling_template_cache[cache_key] = template
        return self.find_feature(template=template, threshold=threshold, box=box, limit=0)  # limit=0 返回全部命中（含活动复制版）。

    def _recycling_card_box_from_hit(self, hit, off_x, off_y):  # 从图标模板命中点反推整张卡片框（布局无关）。
        s = self._grid_scale()  # 当前缩放比例。
        cw = int(self._RECYCLING_CARD_W * s)  # 卡片宽。
        ch = int(self._RECYCLING_CARD_H * s)  # 卡片高。
        x = int(hit.x - off_x * cw)  # 卡片左上角 x = 命中点 x - 图标在卡内偏移。
        y = int(hit.y - off_y * ch)  # 卡片左上角 y。
        return Box(x, y, cw, ch, name=hit.name)  # 返回卡片框。

    def _box_overlap(self, a, b):  # 判断两框是否显著重叠（用于废铁目标去重）。
        ix = max(0, min(a.x + a.width, b.x + b.width) - max(a.x, b.x))  # 重叠宽。
        iy = max(0, min(a.y + a.height, b.y + b.height) - max(a.y, b.y))  # 重叠高。
        inter = ix * iy  # 重叠面积。
        area = a.width * a.height  # 单卡面积。
        return area > 0 and inter / area > 0.5  # 重叠超一半视为同一张卡。

    def _recycling_scroll_down(self, search):  # 在废铁商店列表区下滑一步，露出下方行；search 为 box_shop_item_area 缩放框。
        x = int(search.x + search.width // 2)  # 搜索区水平中点。
        y1 = int(search.y + search.height * 0.8)  # 起点（偏下）。
        y2 = int(search.y + search.height * 0.25)  # 终点（偏上），上滑露出下方内容。
        self.swipe(x, y1, x, y2, duration=0.4, after_sleep=1.0)  # 手势下滑，after_sleep 等动画停稳。

    def _do_recycling_shop(self):  # 废铁商店：布局无关身份扫描，买完当前页 + 固定下滑两次。
        search = self.get_box_by_name("box_shop_item_area")  # 取 coco 标注的废铁商品区（已按当前分辨率缩放）。
        bone_items = [i for i in self.config.get("废铁骨架优先购买列", []) if i]  # 骨架商品列表（去空）。
        core_items = [i for i in self.config.get("破碎核心货币购买列", []) if i]  # 核心商品列表（去空）。
        all_items = bone_items + core_items  # 合并两轮扫描的商品名。
        bone_done = False  # 骨架货币是否耗尽（耗尽则跳过后续骨架商品）。
        core_done = False  # 核心货币是否耗尽。
        for scroll in range(self._RECYCLING_SCROLLS + 1):  # 当前页 + 固定下滑两次，共 3 个屏状态。
            # 阶段 1：先全屏扫描收集本屏所有购买目标（先扫后买，避开点第一张弹窗遮第二张）。
            targets = []  # 本屏待购买 (卡片框, 是否骨架) 列表。
            for item in all_items:
                if item not in self._RECYCLING_ICON_TEMPLATES:  # 未配置模板的商品跳过（不应发生）。
                    continue
                tpl_path, off_x, off_y = self._RECYCLING_ICON_TEMPLATES[item]  # 取模板路径与卡内偏移。
                hits = self._find_all_scaled_template(item, tpl_path, box=search, threshold=0.8)  # 多命中（含活动复制版）。
                for hit in hits:
                    card = self._recycling_card_box_from_hit(hit, off_x, off_y)  # 反推卡片框。
                    if card.y < search.y:  # 被裁半截首行（顶裁规则）跳过。
                        continue
                    is_bone = item in bone_items  # 标记该目标归属的货币。
                    targets.append((card, is_bone))
            # 去重：合并重叠卡片框（同一张卡可能被模板命中多点）。
            deduped = []  # 去重后目标列表。
            for card, is_bone in targets:
                if any(self._box_overlap(card, c) for c, _ in deduped):  # 与已有框重叠则跳过。
                    continue
                deduped.append((card, is_bone))
            # 阶段 2：逐个购买，每张先判 SOLD OUT。
            for card, is_bone in deduped:
                if is_bone and bone_done:  # 骨架货币已耗尽则跳过骨架商品。
                    continue
                if not is_bone and core_done:  # 核心货币已耗尽则跳过核心商品。
                    continue
                if self._is_sold_out(card):  # 暗带兜底判定售罄。
                    continue
                if not self._buy_cell("shop_buy_confirm", box=card):  # 点最大购买+确认，货币不足返回 False。
                    if is_bone:  # 骨架货币耗尽。
                        bone_done = True
                    else:  # 核心货币耗尽。
                        core_done = True
                    continue  # 该货币商品跳过，继续扫另一货币商品。
                # 购买成功（遮罩弹窗已在 _buy_cell 内清理）。
            if scroll < self._RECYCLING_SCROLLS:  # 非最后一屏则下滑。
                self._recycling_scroll_down(search)  # 手势下滑一步露出下方行。

    # ---- 入口 / 切换 / 退出 ----

    def _assert_shop_title(self, keyword):  # 在 shop_title 区域 OCR 确认当前商店名称。
        try:  # coco 特征可能缺失。
            title_box = self.get_box_by_name("box_shop_title")  # 获取商店标题标注区域（已按当前分辨率缩放）。
        except ValueError:  # 特征缺失时抛等待失败异常。
            raise WaitFailedException("box_shop_title 特征缺失") from None  # 由 try_step 捕获恢复；原 ValueError 只是取框细节，不保留上下文。
        if self.wait_ocr(box=title_box, match=re.compile(keyword, re.IGNORECASE), time_out=10,
                         raise_if_not_found=False) is None:  # OCR 未匹配到关键词。
            raise WaitFailedException(f"未确认进入商店：{keyword}")  # 抛异常由 try_step 捕获恢复。

    def _enter_general_shop(self):  # 从大厅进入普通商店。
        self.transition("shop", click_feature="shop", time_out=10, wait_confirm=10, after_sleep=2)  # 点击大厅商店入口，按已注册的 shop 界面确认进入（过场吞点击时原地补点）。
        self._assert_shop_title("普通商店")  # 页面级确认之外再校验激活标签页是普通商店。

    def _switch_to_arena(self):  # 从普通商店切换到竞技场商店。
        self.wait_click_feature("shop_arena", time_out=10, raise_if_not_found=True, after_sleep=2)  # 点击竞技场商店标签。
        self._assert_shop_title("竞技场商店")  # OCR 确认已进入竞技场商店。

    def _switch_to_recycling(self):  # 从普通商店切换到废铁商店。
        self.wait_click_feature("shop_recyling", time_out=10, raise_if_not_found=True, after_sleep=2)  # 点击废铁商店标签。
        self._assert_shop_title("废铁商店")  # OCR 确认已进入废铁商店。

    # ---- 合并子流程（re-entrant，由 try_step 包裹）----

    def _has_pending_shops(self):  # 是否存在开启且未完成的商店。
        return any(  # 任一开启且未完成即返回 True。
            self.config.get(name) and not self.is_done(key, period)  # 开关开启且本周期未完成。
            for name, key, period in (  # 三家商店的 (配置键, 完成状态键, 周期)。
                ("普通商店", "shop_general", "day"),  # 普通商店每日刷新。
                ("竞技场商店", "shop_arena", "day"),  # 竞技场商店每日刷新。
                ("废铁商店", "shop_recycling", "week"),  # 废铁商店每周刷新。
            )
        )

    def _combined_shop_step(self):  # 合并子流程：一次进店，按 普通→竞技场→废铁 顺序连续处理开启的商店后统一退出。
        if getattr(self, "_purchase_pending", False):
            self._exit_to_lobby()
            return
        self._enter_general_shop()  # 进入普通商店。
        if self.config.get("普通商店") and not self.is_done("shop_general", "day"):  # 普通商店开启且本日未完成。
            try:  # 单家失败不中断整体流程。
                self._do_general_shop()  # 执行普通商店购买。
                self.mark_done("shop_general", "day")  # 成功才标记本日已完成。
            except WaitFailedException as e:  # 普通商店购买失败。
                if self._purchase_pending:
                    self._report_result("普通商店", "待核实")
                    raise
                self.log_warning(f"普通商店失败，跳过：{e}")  # 记录失败并继续后续商店。
        if self.config.get("竞技场商店") and not self.is_done("shop_arena", "day"):  # 竞技场商店开启且本日未完成。
            try:  # 单家失败不中断整体流程。
                self._switch_to_arena()  # 切换到竞技场商店。
                self._do_arena_shop()  # 执行竞技场购买。
                self.mark_done("shop_arena", "day")  # 成功才标记本日已完成。
            except WaitFailedException as e:  # 竞技场购买失败。
                if self._purchase_pending:
                    self._report_result("竞技场商店", "待核实")
                    raise
                self.log_warning(f"竞技场商店失败，跳过：{e}")  # 记录失败并继续后续商店。
        if self.config.get("废铁商店") and not self.is_done("shop_recycling", "week"):  # 废铁商店开启且本周未完成。
            try:  # 单家失败不中断整体流程。
                self._switch_to_recycling()  # 切换到废铁商店。
                self._do_recycling_shop()  # 执行废铁购买。
                self.mark_done("shop_recycling", "week")  # 成功才标记本周已完成。
            except WaitFailedException as e:  # 废铁购买失败。
                if self._purchase_pending:
                    self._report_result("废铁商店", "待核实")
                    raise
                self.log_warning(f"废铁商店失败，跳过：{e}")  # 记录失败并继续后续商店。
        self._exit_to_lobby()  # 统一退出回大厅。

    # ---- run 入口 ----

    def run(self):  # 任务执行入口，一次进店连续处理开启的商店。
        self.log_info("商店任务开始。")  # 记录任务开始。
        if not self.ensure_screen("lobby", raise_on_fail=False):  # 启动后就位游戏大厅（幂等闸门：含冷启动引导与弹窗清理），失败则中止。
            self.log_error("未能进入游戏大厅，中止商店任务。")  # 记录失败原因。
            return  # 结束本次执行。
        if not self._has_pending_shops():  # 没有开启且未完成的商店。
            self.log_info("开启的商店均已完成，跳过。")  # 记录跳过。
            return  # 结束本次执行。
        self._purchase_pending = False
        success = self.try_step(self._combined_shop_step, name="商店", raise_on_fail=False)  # 合并子流程：进店→连续切换→统一退出，失败不中断。
        if not self._purchase_pending:
            self._report_result("商店", "已完成" if success and not self._has_pending_shops() else "执行失败")  # 记录任务完成。
