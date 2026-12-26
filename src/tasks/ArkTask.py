import re  # 正则模块，用于 OCR 关键词的部分匹配。
import time  # 时间模块，用于竞技场入口赛跑的补点计时。
from dataclasses import dataclass, field  # 新人竞技场单轮候选与本次运行状态。

import cv2  # OpenCV，战力数字区域 OCR 前的放大预处理。
from ok import og  # 全局单例，读取当前执行任务以判断是否由日常编排。
from ok.task.exceptions import (  # 任务停止中断与界面断言/战斗超时的等待失败异常。
    TaskDisabledException,
    WaitFailedException,
)

from src import event_calendar  # 只读本地活动日历缓存，用于冠军竞技场应援期的前置判断。
from src.event_calendar import WindowState
from src.tasks.NikkeBaseTask import NikkeBaseTask  # 项目基类，所有任务统一继承它。

# 塔号 -> 企业名，用于战斗失败时提醒用户。
_TOWER_NAMES = {
    1: "极乐净土",  # 1号塔。
    2: "米西利斯",  # 2号塔。
    3: "泰特拉",  # 3号塔。
    4: "朝圣者/超标准",  # 4号塔。
}

# 塔卡 OPEN 关键词：OCR 忽略大小写匹配英文 OPEN。
_OPEN_PATTERN = re.compile(r"OPEN", re.IGNORECASE)
# 新人竞技场稳定战力压制比例：己方战力 * 0.846 > 对手战力才视为可稳定压制。
_ROOKIE_ARENA_CP_RATIO = 0.846

# 新人竞技场每次选人的刷新上限。
_ROOKIE_ARENA_MAX_REFRESH = 10

# 冠军竞技场战力对比条两段颜色的色相带（OpenCV HSV，H 0~180）：左段红橙渐变、右段纯蓝。
# 两段形状相同、亮度饱和度相近，差异只在色相，灰度/模板匹配都分不开，只能按色相区分。
_CHAMPION_BAR_HUE_RED = (0, 26)  # 红橙段色相带（覆盖红到橙的渐变）。
_CHAMPION_BAR_HUE_BLUE = (95, 135)  # 蓝段色相带（蓝到靛蓝）。

# 冠军竞技场应援段的 type 前缀：应援按 64强→决赛 分 6 段（ArenaChampionBetting64/32/16/8/4/2）。
_CARENA_CHEER_TYPE_PREFIX = "ArenaChampionBetting"

# 冠军竞技场应援界面入口卡片：(界面名, 入口区域特征)，顺序即段号顺序。
_CARENA_CHEER_ENTRIES = (
    ("carena_promotion", "box_carena_promotion_enter"),  # 晋级赛卡片：64/32/16 强应援段。
    ("carena_champion", "box_carena_champion_enter"),  # 冠军争霸赛卡片：8/4/2 强应援段。
)

# 走冠军争霸赛卡片的应援段号（type 去掉前缀后的部分，如 ArenaChampionBetting8 → "8"）。
_CARENA_CHEER_CHAMPION_ROUNDS = ("8", "4", "2")

# 应援按钮文字搜索区域（相对坐标，页面底部中央）：只框住按钮与上方倒计时，只有当前应援段的界面才有它。
_CARENA_CHEER_BUTTON_TEXT_BOX = (0.42, 0.84, 0.58, 0.94)

# 上一轮应援结果遮罩（CHEER RESULT）的翻页提示区域（相对坐标，屏幕中下部）：
# 遮罩为多页奖励展示，每页底部中央都有「点击进行下一步」，点完才会露出下面的应援界面。
# 下界取 0.84，避开底部应援按钮区域（0.84~0.94），避免按钮周边文案被误判成遮罩提示。
_CARENA_RESULT_PROMPT_BOX = (1 / 3, 0.6, 2 / 3, 0.84)

# 异常个体拦截战可选 BOSS 列表：即「BOSS选择」下拉选项，也是队伍配置的子配置键。
_ANOMALY_BOSSES = ["克拉肯", "镜像容器", "茵迪维利亚", "过激派", "死神"]

# 异常个体队伍序号下拉选项（存储为字符串，与 UI 下拉显示的键一致）。
_ANOMALY_TEAM_OPTIONS = ["1", "2", "3", "4", "5"]

# 切换异常个体 BOSS 的最大次数：BOSS 共 5 个，10 次足以覆盖一轮循环并容忍 OCR 抖动，
# 用尽仍未匹配说明界面状态异常，抛 WaitFailedException 由 try_step 恢复，避免死循环。
_ANOMALY_BOSS_MAX_SWITCH = 10

# 异常个体队伍激活确认的最大补点次数：连续点满仍判态未激活判定为选择失败。
_ANOMALY_TEAM_MAX_ACTIVATE = 5

# 竞技场「赛季已结束」横幅匹配模式：OCR 结果常带句号等尾随标点（如「赛季已结束。」），
# 框架对 re.Pattern 走 re.search 部分匹配、对普通字符串走全等比较，必须用编译模式而非关键词列表。
_SEASON_END_PATTERN = re.compile(r"赛季已结束", re.IGNORECASE)

# 横幅文字区域（相对坐标，实测 1966x1104 实机帧）：文字块 x 0.444~0.549 / y 0.459~0.537，四周留约 0.03 余量。
# 只框文字块：区域越小单次 OCR 越快，逐帧赛跑时越不容易漏掉只可见约 2 秒的横幅。
_SEASON_END_BANNER_BOX = (0.36, 0.43, 0.64, 0.57)

# 新人竞技场（战力标注区域， 免费挑战区域）对，自上而下对应 1-3 号对手。
_ROOKIE_CP_ENCOUNTER_PAIRS = (
    ("box_rookie_arena_o1_cp", "box_rookie_arena_o1_free_encounter"),  # 1号对手。
    ("box_rookie_arena_o2_cp", "box_rookie_arena_o2_free_encounter"),  # 2号对手。
    ("box_rookie_arena_o3_cp", "box_rookie_arena_o3_free_encounter"),  # 3号对手。
)


@dataclass(frozen=True)
class _RookieOpponent:
    slot: int  # 对手在列表中的位置，从 1 开始。
    player: int | None = None  # 策略关闭时不读取双方战力。
    opponent: int | None = None

    @property
    def encounter(self):
        return _ROOKIE_CP_ENCOUNTER_PAIRS[self.slot - 1][1]


@dataclass
class _RookieRun:
    """仅本次新人竞技场使用，导航恢复后保留败北记录和刷新次数。"""

    defeated_cp: set[int] = field(default_factory=set)
    refresh_reason: str = ""
    refreshes: int = 0
    pending: bool = False


class ArkTask(NikkeBaseTask):  # 方舟任务：执行企业塔/模拟室/拦截战/竞技场等子流程。

    done_keys = {"tribe_tower": "day", "simulation": "day", "interception": "day", "rookie_arena": "day",
                 "special_arena": "day", "ranking_reward": "day", "champion_arena": "day"}  # 完成状态：企业塔/模拟室/拦截战/新人竞技场/特殊竞技场/排名奖励/冠军竞技场应援（日常刷新）。

    def __init__(self, *args, **kwargs):  # 初始化任务元数据与配置。
        super().__init__(*args, **kwargs)  # 必须先调用父类初始化。
        self.name = "方舟"  # 任务显示名称。
        self.description = "执行企业塔/模拟室/拦截战/竞技场相关任务"  # 任务说明。
        self.failed_towers = []  # 本次运行中战斗失败的塔号记录，供日常编排统一提醒。
        self.default_config.update({  # 子任务专属设置，独立持久化到 configs/。
            "企业塔": True,  # 是否执行企业塔子流程。
            "关闭自动爬塔": False,  # 进入战斗后自动撤退，默认正常爬塔。
            "模拟室": True,  # 使用立即完成-快速模拟，通关模拟室流程。
            "拦截战": False,  # 进行特殊拦截战（与异常拦截战互斥，不可同时开启）。
            "异常拦截战": True,  # 使用快速战斗进行异常个体拦截战扫荡（与拦截战互斥，不可同时开启）。
            "只进行快速战斗": True,  # 异常个体拦截战只进行每周快速战斗。
            "BOSS选择": "克拉肯",  # 异常个体拦截战的目标 BOSS。
            "异常拦截队伍配置": False,  # 按 BOSS 选择对应队伍，关闭则固定使用队伍1。
            "克拉肯": "1",  # 克拉肯使用的队伍序号。
            "镜像容器": "2",  # 镜像容器使用的队伍序号。
            "茵迪维利亚": "3",  # 茵迪维利亚使用的队伍序号。
            "过激派": "4",  # 过激派使用的队伍序号。
            "死神": "5",  # 死神使用的队伍序号。
            "新人竞技场": True,  # 使用每天5次的免费战斗（启用此功能请先配置好队伍）。
            "对手选择策略": True,  # 优先选择稳定战力压制的对手；关闭则固定选择最下面的对手。
            "特殊竞技场": True,  # 收取特殊竞技场累计奖励。
            "冠军竞技场": True,  # 冠军竞技场应援期自动应援（不在应援期时跳过）。
            "收取排名奖励": True,  # 进入排名界面领取排名奖励。
        })
        self.config_description.update({  # 每个配置项的帮助文本。
            "企业塔": "是否执行企业塔(无限之塔)子流程",
            "关闭自动爬塔": "进入战斗后自动撤退，适合只完成日常任务而不需要爬塔的指挥官",
            "模拟室": "使用立即完成-快速模拟，通关模拟室流程",
            "拦截战": "进行特殊拦截战(与异常拦截战互斥，不可同时开启)",
            "异常拦截战": "使用快速战斗进行异常个体拦截战扫荡(与拦截战互斥，不可同时开启)",
            "只进行快速战斗": "开启后<b>只进行每周快速战斗</b>，不可进行快速战斗时跳过拦截战任务流程"
                         "(建议每周手动打一次，后续使用快速战斗进行扫荡)<br/>关闭后<b>当快速战斗不可用时</b>，将进行<b>普通自动战斗</b>",
            "BOSS选择": "选择异常个体",
            "异常拦截队伍配置": "异常个体对应队伍选择，关闭则固定使用队伍1",
            "克拉肯": "异常个体「克拉肯」使用的队伍",
            "镜像容器": "异常个体「镜像容器」使用的队伍",
            "茵迪维利亚": "异常个体「茵迪维利亚」使用的队伍",
            "过激派": "异常个体「过激派」使用的队伍",
            "死神": "异常个体「死神」使用的队伍",
            "新人竞技场": "使用每天5次的免费战斗(启用此功能请先配置好队伍)",
            "对手选择策略": "优先选择稳定战力压制的对手(<b>己方战力 * 0.846 > 对手战力</b>)；关闭则固定选择最下面的对手",
            "特殊竞技场": "收取特殊竞技场累计奖励",
            "冠军竞技场": "冠军竞技场自动应援",
            "收取排名奖励": "进入排名界面领取排名奖励",
        })
        self.config_type.update({  # 配置类型与显隐控制：布尔开关联动子配置显隐（参考 ShopTask）。
            "企业塔": {  # 布尔开关，启用时才展开企业塔配置。
                "sub_configs": {  # 开关联动子配置显隐。
                    True: ["关闭自动爬塔"],  # 启用时显示爬塔模式开关。
                    False: [],  # 关闭时收起配置。
                },
            },
            "异常拦截战": {  # 布尔开关，启用时才展开异常个体拦截战配置。
                "sub_configs": {  # 开关联动子配置显隐。
                    True: ["只进行快速战斗", "BOSS选择", "异常拦截队伍配置"],  # 启用时显示战斗方式、BOSS 与队伍配置。
                    False: [],  # 关闭时收起配置。
                },
            },
            "异常拦截队伍配置": {  # 布尔开关，启用时才展开各 BOSS 的队伍序号配置。
                "sub_configs": {  # 开关联动子配置显隐。
                    True: list(_ANOMALY_BOSSES),  # 启用时显示各 BOSS 的队伍序号。
                    False: [],  # 关闭时收起配置（固定使用队伍1）。
                },
            },
            "BOSS选择": {  # 目标异常个体下拉单选。
                "type": "drop_down",  # 下拉选项类型。
                "options": list(_ANOMALY_BOSSES),  # 5 个可选异常个体。
            },
            **{boss: {  # 各 BOSS 的队伍序号下拉单选。
                "type": "drop_down",  # 下拉选项类型。
                "options": list(_ANOMALY_TEAM_OPTIONS),  # 队伍序号 1-5。
            } for boss in _ANOMALY_BOSSES},
            "新人竞技场": {  # 布尔开关，启用时才展开对手选择策略配置。
                "sub_configs": {  # 开关联动子配置显隐。
                    True: ["对手选择策略"],  # 启用时显示对手选择策略开关。
                    False: [],  # 关闭时收起配置。
                },
            },
        })

    def _enabled_completion(self) -> list[bool]:
        options = (("企业塔", "tribe_tower"), ("模拟室", "simulation"), ("新人竞技场", "rookie_arena"),
                   ("特殊竞技场", "special_arena"), ("冠军竞技场", "champion_arena"), ("收取排名奖励", "ranking_reward"))
        checks = [self.is_done(key, self.done_keys[key]) for option, key in options if self.config.get(option)]
        if bool(self.config.get("拦截战")) != bool(self.config.get("异常拦截战")):
            checks.append(self.is_done("interception", self.done_keys["interception"]))
        return checks

    def is_completed(self) -> bool:
        checks = self._enabled_completion()
        return bool(checks) and all(checks)

    def run(self):  # 任务执行入口：先统一进入方舟，依次执行各子流程，最后返回大厅。
        self.log_info("方舟任务开始")  # 记录任务开始。
        self.failed_towers = []  # 重置本次运行的失败塔记录，避免残留上次数据。
        if self.config.get("拦截战") and self.config.get("异常拦截战"):
            self.log_warning("拦截战与异常拦截战不可同时开启，跳过拦截战子流程")
        checks = self._enabled_completion()
        if not checks or all(checks):
            self.log_info("方舟已启用的项目均已完成，跳过" if checks else "方舟无可执行项目，跳过")
            if not self.is_screen("lobby"):
                self.ensure_screen("lobby", raise_on_fail=False)
            return
        if (checks.count(False) == 1 and self.config.get("冠军竞技场") and not self.is_done("champion_arena")
                and self._skip_closed_cheer()):
            if not self.is_screen("lobby"):
                self.ensure_screen("lobby", raise_on_fail=False)
            return
        if not self.try_step(self._nav_to_ark, name="进入方舟", raise_on_fail=False):  # 统一入口：确认进入方舟界面，失败则中止整个任务。
            self.log_error("未能进入方舟界面，中止方舟任务")  # 记录中止原因。
            return  # 结束任务。
        self._do_tribe_tower()  # 执行企业塔子流程。
        self._do_simulation()  # 执行模拟室子流程。
        self._do_interception()  # 执行拦截战子流程。
        self._do_rookie_arena()  # 执行新人竞技场子流程。
        self._do_special_arena()  # 执行特殊竞技场子流程。
        self._do_champion_arena_cheer()  # 执行冠军竞技场应援子流程。
        self._do_ranking_reward()  # 执行收取排名奖励子流程。
        self._exit_to_lobby()  # 各子流程收尾均回到方舟界面，此处统一返回大厅收尾（基类幂等实现）。

    def _nav_to_ark(self):  # 导航到方舟界面（幂等入口闸门，供子流程开头与统一入口复用）。
        self.ensure_screen("ark", click_feature="ark", wait_confirm=10, after_sleep=1)  # 过场动画容忍、弹窗清理与恢复/冷启动分流均在 ensure_screen 内。

    def _do_tribe_tower(self):  # 企业塔子流程：方舟→无限之塔→逐塔挑战→返回方舟。
        if not self.config.get("企业塔"):  # 用户未启用企业塔子流程。
            self.log_info("企业塔未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("tribe_tower", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日企业塔已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        success = self.try_step(  # 企业塔整体流程以方舟为起点，用恢复协议包裹。
            lambda: self._do_tribe_tower_flow(),  # 执行企业塔流程。
            name="企业塔",  # 步骤名用于日志与失败截图。
            raise_on_fail=False,  # 多次失败后跳过而非抛异常。
        )
        if not success:  # 流程多次失败。
            self.log_warning("企业塔流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        self.mark_done("tribe_tower", "day")  # 记录本周期已完成。
        if not self._under_daily():  # 非日常编排时由本任务直接提醒。
            self.notify_failed_towers()  # 提醒战斗失败的塔。
        self.log_info("企业塔任务完成")  # 记录子流程完成。

    def _do_simulation(self):  # 模拟室子流程：方舟→模拟室→红点判断→快速模拟→返回方舟。
        if not self.config.get("模拟室"):  # 用户未启用模拟室子流程。
            self.log_info("模拟室未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("simulation", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日模拟室已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        success = self.try_step(  # 模拟室整体流程以方舟为起点，用恢复协议包裹。
            lambda: self._do_simulation_flow(),  # 执行模拟室流程。
            name="模拟室",  # 步骤名用于日志与失败截图。
            raise_on_fail=False,  # 多次失败后跳过而非抛异常。
        )
        if not success:  # 流程多次失败。
            self.log_warning("模拟室流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        self.mark_done("simulation", "day")  # 记录本周期已完成。
        self.log_info("模拟室任务完成")  # 记录子流程完成。

    def _do_simulation_flow(self):  # 模拟室整体流程：确保在方舟→模拟室→红点判断→快速模拟→关闭返回方舟。
        self._nav_to_ark()  # 确保处于方舟界面（正常已就位；失败恢复回大厅后由此重新进入）。
        # time_out 是 transition 的总预算：入口动作约 3 秒 + 确认 10 秒，用默认的 10 秒会被首轮吃满、补点轮永不执行。
        self.transition("simulation_room", click=self._enter_simulation_room, wait_confirm=10, time_out=30)  # 点入口（含遮挡弹窗清理）并确认已进入模拟室界面。
        red_dot = self.find_red_dot("box_simulation_badge")  # 在模拟室徽标区域检测通知红点。
        if red_dot is None:  # 无红点说明今日模拟室已完成或不可挑战。
            self._exit_simulation_to_ark()  # 确认在模拟室界面后点击返回按钮回方舟。
            return  # 结束本流程（由调用方统一标记完成）。
        self.click_box(red_dot, after_sleep=1)  # 点击带红点的徽标进入关卡选择。
        if self.find_one("simulation_level5") is None:  # 当前未选中最高难度 Lv.5。
            self.wait_click_feature("simulation_level5", raise_if_not_found=True, after_sleep=1)  # 选择 Lv.5 难度。
        self.click_box("box_simulation_region_selector", raise_if_not_found=True, after_sleep=1)  # 点击地区选择器确认地区。
        switch_box = self.get_box_by_name("box_simulation_quick_complete")  # 开关两态几何位置不变，用纯坐标区域定位，不依赖模板匹配（规避布局横移导致的匹配脱靶）。
        if switch_box is not None and not self.is_feature_enabled(switch_box):  # 色彩丰富度判态：灰白为未激活。
            self.click_box(switch_box, after_sleep=1)  # 点击开关激活立即完成；已激活（彩色）直接继续快速模拟。
        quick_battle = self.find_one("simulation_quick_battle")  # 识别快速战斗按钮。
        if quick_battle is None:  # 无快速战斗按钮（今日已完成或不可快速完成）。
            self._exit_simulation_to_ark()  # 确认在模拟室界面后点击返回按钮回方舟。
            return  # 结束本流程（由调用方统一标记完成）。
        self.click_box(quick_battle, after_sleep=1)  # 点击快速战斗立即完成本场模拟。
        self.wait_click_feature("simulation_quick_battle_finishi", box="box_sim_quick_battle_finishi", raise_if_not_found=True, after_sleep=1)  # 限定在完成按钮区域内匹配并点击快速模拟结算的完成按钮。
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)  # 清理结算后可能弹出的奖励/公告弹窗。
        self._exit_simulation_to_ark()  # 快速战斗结束后确认回到模拟室界面，再返回方舟收尾。

    def _exit_simulation_to_ark(self):  # 退出模拟室返回方舟：simulation_close 只能关闭战斗确认弹窗，无法退出模拟室，必须走 common_back。
        self.assert_screen("simulation_room", time_out=10)  # 确认当前处于模拟室界面。
        self._back_through_screens("ark")  # 点击返回按钮并断言已回到方舟界面，模拟室子流程到此才算结束。

    def _enter_simulation_room(self):  # transition 的入口动作：点模拟室入口 → 关掉遮挡室徽的超频更新公告。
        # 弹窗盖住室徽，清理必须排在界面确认之前（排在确认之后就只会先超时，实机 2026-10-06 整段跳过）；
        # 入口按当前帧判定：补点轮入口已不可见，既不点击也不等待（wait_click_feature 的 time_out=0 会回落到 10 秒）。
        entry = self.find_one("ark_simulation_room")  # 当前帧的模拟室入口。
        if entry is not None:  # 入口可见才点击。
            self.click_box(entry, after_sleep=2)  # 点击入口并等待模拟室加载。
        self._close_simulation_overclock_popup()  # 关掉遮挡室徽的弹窗，随后由 transition 确认界面。

    def _close_simulation_overclock_popup(self):  # 关闭模拟室超频更新公告弹窗（BIOS UPDATE），返回是否已处理。
        # 取关闭按钮而非标题文字模板 simulation_overclock_update：细笔画文字在非基准分辨率下实测仅 0.52（阈值 0.8）。
        close = self.find_one("simulation_overclock_update_close")  # 弹窗右上角关闭按钮。
        if close is None:  # 当前帧无该弹窗。
            return False  # 返回未处理。
        self.click_box(close, after_sleep=1)  # 点击关闭按钮关闭弹窗。
        self.log_info("已关闭模拟室超频更新弹窗")  # 记录关闭动作。
        return True  # 返回已处理。

    def _do_interception(self):  # 拦截战子流程：通用拦截战与异常个体拦截战互斥二选一。
        common = self.config.get("拦截战")  # 通用拦截战开关。
        anomaly = self.config.get("异常拦截战")  # 异常个体拦截战开关。
        if common and anomaly:  # 两种拦截战共用入口与周期状态，不可并行，视为配置错误。
            return  # 不执行任何拦截战。
        if not common and not anomaly:  # 两者都未开启。
            self.log_info("拦截战未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("interception", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日拦截战已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        success = self.try_step(  # 拦截战整体流程以方舟为起点，用恢复协议包裹。
            lambda: self._do_interception_flow(),  # 执行拦截战流程。
            name="拦截战",  # 步骤名用于日志与失败截图。
            raise_on_fail=False,  # 多次失败后跳过而非抛异常。
        )
        if not success:  # 流程多次失败。
            self.log_warning("拦截战流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        self.mark_done("interception", "day")  # 记录本周期已完成。
        self.log_info("拦截战任务完成")  # 记录子流程完成。

    def _do_interception_flow(self):  # 拦截战整体流程：方舟→拦截战入口→按配置分流到通用/异常个体标签页→返回方舟。
        self._nav_to_ark()  # 确保处于方舟界面（正常已就位；失败恢复回大厅后由此重新进入）。
        self.wait_click_feature("ark_interception", raise_if_not_found=True, after_sleep=2)  # 点击拦截战入口。
        # 入口停留的上次标签页不确定：active/disable 特征成对消歧，等两个标签页判定其一命中。
        if not self.wait_until(  # 轮询判定已进入拦截战相关界面（任一标签页）。
                lambda: self.is_screen("interception_page") or self.is_screen("anomaly_interception_page"),
                time_out=15, settle_time=2):  # 界面加载与过场动画容忍窗口；settle 要求页面特征稳定命中，避免动画早期单帧命中即分流。
            raise WaitFailedException("点击拦截战入口后未进入拦截战界面或异常个体拦截战界面")  # 抛异常由 try_step 恢复。
        if self.config.get("拦截战"):  # 启用通用拦截战。
            self._do_common_interception()  # 执行通用拦截战流程。
        else:  # 启用异常个体拦截战。
            self._do_anomaly_interception()  # 执行异常个体拦截战流程。

    def _do_common_interception(self):  # 通用拦截战：确保通用标签页→进入拦截战→快速/普通战斗循环→返回方舟。
        if not self.is_screen("interception_page"):  # 当前不在通用标签页（落在异常个体标签页）。
            self.assert_screen("anomaly_interception_page")  # 确认处于异常个体标签页。
            self.transition("interception_page", click_feature="common_interception_disable", wait_confirm=10, after_sleep=1)  # 点通用拦截战标签切换界面。
        self.transition("common_interception_page", box="box_common_interception_entry", wait_confirm=10, after_sleep=1)  # 点通用拦截战入口并确认进入。
        while True:  # 战斗循环：快速战斗与普通战斗均不可用时结束。
            quick = self.get_box_by_name("box_common_interception_quick_battle_feature")  # 快速战斗可用性判定区域。
            if quick is not None and self.is_feature_enabled(quick):  # 快速战斗可用。
                self.click_box(quick, after_sleep=2)  # 点击快速战斗并等待结算。
                self._wait_interception_battle("common_interception_page")  # 战斗等待并确认回到本页。
                continue  # 结算后仍有次数，进入下一轮判定。
            start = self.get_box_by_name("box_common_interception_start_battle_feature")  # 普通战斗可用性判定区域。
            if start is None or not self.is_feature_enabled(start):  # 两者均不可用。
                self.log_info("通用拦截战快速战斗与普通战斗均不可用，结束")  # 记录结束原因。
                break  # 次数用尽，结束战斗循环。
            self.click_box(start, after_sleep=10)  # 点击普通战斗并等待加载。
            self._wait_interception_battle("common_interception_page")  # 战斗等待并确认回到本页。
        self._back_through_screens("interception_page", "ark")  # 逐级返回方舟界面。

    def _do_anomaly_interception(self):  # 异常个体拦截战：匹配 BOSS→（队伍选择）快速/普通战斗循环→返回方舟。
        if not self.is_screen("anomaly_interception_page"):  # 当前不在异常个体标签页（落在通用标签页）。
            self.assert_screen("interception_page")  # 确认处于通用标签页。
            self.transition("anomaly_interception_page", click_feature="anomaly_interception_disable", wait_confirm=10, after_sleep=1)  # 点异常个体拦截战标签切换界面。
        enter = self.get_box_by_name("box_anomaly_interception_battle_enter")  # 战斗入口可用性判定区域。
        # 动画容忍：点击入口后界面仍可能处于过场动画，入口按钮未渲染完成时色彩判态会误判为禁用，
        # 轮询等待其变为可用（彩色）；动画窗口内持续禁用才视为真的不可进入（未解锁或次数用尽）。
        if enter is None or not self.wait_until(lambda: self.is_feature_enabled(enter), time_out=8, settle_time=1.5):
            self.log_info("异常个体拦截战不可进入（未解锁或次数用尽），结束")  # 记录结束原因。
            self._back_through_screens("ark")  # 从异常个体标签页直接返回方舟。
            return  # 由调用方统一标记完成。
        self._match_anomaly_boss()  # 切换异常个体到配置的 BOSS。
        self.transition("anomaly_interception_team_select_page", box="box_anomaly_interception_battle_enter", wait_confirm=10, after_sleep=1)  # 点战斗入口并确认进入队伍选择界面。
        while True:  # 战斗循环：快速战斗与普通战斗均不可用时结束。
            quick = self.get_box_by_name("box_anomaly_interception_quick_battle_feature")  # 快速战斗可用性判定区域。
            if quick is not None and self.is_feature_enabled(quick):  # 快速战斗可用。
                self._select_anomaly_team_if_configured()  # 按配置选择队伍。
                self.click_box(quick, after_sleep=2)  # 点击每周快速战斗，弹出次数选择弹窗。
                # 异常个体拦截战的次数弹窗比通用快速战斗弹窗高 60px：顶部图标上移、MAX 下移约 30px，
                # 默认纵向搜索范围仅 ±0.2% 屏高，扩大范围以兼容两种布局。
                self.wait_feature("custom_quick_battle_page", vertical_variance=0.03, time_out=10, raise_if_not_found=True)  # 等待次数选择弹窗出现。
                max_btn = self.find_one("custom_quick_battle_max", vertical_variance=0.03, threshold=0.75)  # 识别「MAX」按钮。
                if max_btn is not None:  # 识别到「MAX」按钮。
                    self.click_box(max_btn, after_sleep=1)  # 点击「MAX」选择全部剩余次数。
                self.click_box("box_custom_quick_battle_start", after_sleep=1)  # 点击「进行战斗」开始扫荡。
                self._wait_interception_battle("anomaly_interception_team_select_page")  # 战斗等待并确认回到本页。
                continue  # 结算后仍有次数，进入下一轮判定。
            if self.config.get("只进行快速战斗"):  # 快速战斗不可用且只进行快速战斗。
                self.log_info("快速战斗不可用且只进行快速战斗已开启，结束异常个体拦截战")  # 记录结束原因。
                break  # 结束战斗循环。
            start = self.get_box_by_name("box_anomaly_interception_start_battle_feature")  # 普通战斗可用性判定区域。
            if start is None or not self.is_feature_enabled(start):  # 普通战斗也不可用。
                self.log_info("异常个体拦截战普通战斗不可用，结束")  # 记录结束原因。
                break  # 次数用尽，结束战斗循环。
            self._select_anomaly_team_if_configured()  # 按配置选择队伍。
            self.click_box(start, after_sleep=10)  # 点击普通自动战斗并等待加载。
            self._wait_interception_battle("anomaly_interception_team_select_page")  # 战斗等待并确认回到本页。
        self._back_through_screens("anomaly_interception_page", "ark")  # 逐级返回方舟界面。

    def _match_anomaly_boss(self):  # 切换异常个体直到与配置的 BOSS选择 一致（OCR 部分匹配兼容标点噪声）。
        boss = self.config.get("BOSS选择")  # 目标异常个体名。
        pattern = re.compile(re.escape(boss), re.IGNORECASE)  # 编译为正则以触发框架的部分匹配（普通字符串走全等）。
        if self._anomaly_boss_matches(pattern):  # 当前已选中目标 BOSS。
            return  # 无需切换。
        for _ in range(_ANOMALY_BOSS_MAX_SWITCH):  # 有限次切换，避免 OCR 抖动导致死循环。
            self.wait_click_feature("anomaly_interception_object_selector", raise_if_not_found=True, after_sleep=1)  # 点击异常个体选择器切换。
            if self._anomaly_boss_matches(pattern):  # 切换后命中目标 BOSS。
                return  # 匹配完成。
        raise WaitFailedException(f"切换异常个体达到上限，未匹配到 BOSS：{boss}")  # 抛异常由 try_step 恢复。

    def _anomaly_boss_matches(self, pattern):  # OCR 判定当前异常个体是否为配置目标。
        object_box = self.get_box_by_name("box_anomaly_interception_object")  # 当前异常个体名标注区域。
        return object_box is not None and bool(self.ocr(box=object_box, match=pattern))  # 区域内 OCR 部分匹配目标名。

    def _select_anomaly_team_if_configured(self):  # 按配置选择队伍：关闭队伍配置时固定使用队伍1（不点击）。
        if not self.config.get("异常拦截队伍配置"):  # 已关闭队伍配置。
            return  # 固定使用队伍1。
        team = self.config.get(self.config.get("BOSS选择"))  # 以 BOSS 名为键读取队伍序号（1-5）。
        team_name = f"box_anomaly_interception_team{team}"  # 组合对应队伍区域特征名。
        team_box = self.get_box_by_name(team_name)  # 获取队伍区域。
        if team_box is None:  # 区域缺失。
            raise WaitFailedException(f"缺少区域特征: {team_name}")  # 抛异常由 try_step 恢复。
        for _ in range(_ANOMALY_TEAM_MAX_ACTIVATE):  # 判态未激活则补点，最多补点 5 次。
            if self.is_feature_enabled(team_box):  # 队伍已激活为当前选择。
                return  # 选择完成。
            self.click_box(team_box, after_sleep=1)  # 点击该队伍并等待其激活。
        raise WaitFailedException(f"队伍{team}激活失败: {team_name}")  # 抛异常由 try_step 恢复。

    def _wait_interception_battle(self, return_screen):  # 拦截战战斗等待：节流等待战斗结束并点击结算按钮返回目标界面。
        result, confirm_box = self.wait_battle_finish(time_out=240)  # 节流等待战斗结束，只检测不点击。
        if result is None:  # 等待战斗结束超时。
            raise WaitFailedException("等待拦截战战斗结束超时")  # 抛异常由 try_step 恢复。
        if result == "failed":  # 战斗失败。
            self.log_warning("拦截战战斗失败")  # 记录失败（次数已消耗，循环会在下一轮判定按钮状态）。
        self.click_box(confirm_box, after_sleep=2)  # 点击结算确认/失败返回按钮。
        self.assert_screen(return_screen, time_out=15)  # 确认回到战斗前界面，供下一轮循环判定。

    def _do_tribe_tower_flow(self):  # 企业塔整体流程：确保在方舟→无限之塔→逐塔挑战→返回方舟。
        self._nav_to_ark()  # 确保处于方舟界面（正常已就位；失败恢复回大厅后由此重新进入）。
        self._enter_tribe_tower()  # 从方舟进入无限之塔界面（首塔入口已断言本界面）。
        abandoned = False  # 自动撤退模式是否已处理并返回方舟。
        for index in range(1, 5):  # 依次处理 1-4 号塔。
            if index > 1:  # 非首塔：上一塔返回后必须先重新识别到无限之塔界面（结算动画可能未收尾），再判断下一塔是否开放。
                self.assert_screen("tribe_tower")  # 轮询等待界面特征命中；超时抛 WaitFailedException 由 try_step 恢复重跑。
            handled = self._try_tower(index)  # 处理单号塔，返回是否进入过塔。
            if handled and self.config.get("关闭自动爬塔"):  # 自动撤退模式下进入一次即结束流程。
                abandoned = True  # 标记已结束。
                break  # 停止循环。
        if not abandoned:  # 正常模式走完所有塔后统一返回方舟。
            if not self.wait_click_feature("common_back", raise_if_not_found=False, after_sleep=1):  # 点击返回方舟界面。
                self.log_warning("返回方舟界面失败，后续任务会自动恢复")  # 记录未返回，依赖后续任务的失败恢复。

    def _tower_is_open(self, box_key):  # 在塔卡区域 OCR 识别 OPEN 关键词，判断该塔是否开放。
        try:  # 区域特征可能缺失。
            box = self.get_box_by_name(box_key)  # 获取塔卡 OPEN 标注区域（已按当前分辨率缩放）。
        except ValueError:  # 特征缺失。
            return False  # 视为未开放。
        if box is None:  # 区域无效。
            return False  # 视为未开放。
        return bool(self.ocr(box=box, match=_OPEN_PATTERN))  # 区域内 OCR 命中 OPEN 才算开放。

    def _try_tower(self, index):  # 处理单号塔：OPEN 判断→进入→战斗按钮可用性→战斗，返回是否进入过塔。
        box_key = f"box_tribe_tower{index}"  # 塔卡 OPEN 标注区域特征名。
        if not self._tower_is_open(box_key):  # 该塔未开放。
            self.log_info(f"{index}号塔未开放，跳过")  # 记录跳过。
            return False  # 未进入塔。
        self._enter_tower(box_key)  # 点击塔卡进入该塔。
        self.wait_feature("tribe_tower_stage", raise_if_not_found=True)  # 等待进入塔关卡界面。
        self.click_box("box_tower_enter", raise_if_not_found=True, after_sleep=1)  # box_ 前缀特征为纯坐标区域无模板，直接按坐标点击进入关卡。
        battle_box = self.get_box_by_name("box_stage_detail_battle")  # 获取战斗按钮区域（box_ 前缀特征为纯坐标区域，无模板）。
        if battle_box is None or not self.is_feature_enabled(battle_box):  # 区域缺失或按钮为灰白禁用态说明次数用尽。
            self.log_info(f"{index}号塔通关次数用尽，跳过")  # 记录跳过。
            self.wait_click_feature("stage_detail_close", raise_if_not_found=True, after_sleep=1)  # 点击关卡详情关闭按钮。
            self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)  # 返回无限之塔界面。
            return False  # 未进入战斗。
        if self.config.get("关闭自动爬塔"):  # 关闭自动爬塔模式。
            self._abandon_battle(battle_box)  # 进入战斗后自动撤退，结束后已返回方舟界面。
        else:  # 正常爬塔模式。
            self._climb_battle(index, battle_box)  # 正常战斗并处理结算，结束后返回无限之塔界面。
        return True  # 已进入过塔。

    def _enter_tribe_tower(self):  # 从方舟进入无限之塔界面（调用时已确保处于方舟界面）。
        self.transition("tribe_tower", click_feature="ark_tribe_tower", wait_confirm=10, after_sleep=1)  # 点击企业塔入口并确认已进入无限之塔界面。

    def _enter_tower(self, box_key):  # 点击塔卡进入该塔。
        try:  # 区域特征可能缺失。
            box = self.get_box_by_name(box_key)  # 获取塔卡 OPEN 标注区域。
        except ValueError:  # 特征缺失。
            box = None  # 置空以便统一处理。
        if box is None:  # 区域无效。
            raise WaitFailedException(f"缺少区域特征: {box_key}")  # 抛异常由 try_step 恢复。
        cx = box.x + box.width // 2  # 点击 x 取 OPEN 区域水平中心。
        cy = box.y + box.height + int(0.1 * self.height)  # 点击 y 取区域底边下移 0.1 倍屏幕高度（塔卡中部）。
        self.click(cx, cy, after_sleep=3)  # 点击塔卡进入该塔。

    def _climb_battle(self, index, battle_btn):  # 正常爬塔：进入战斗、连续挑战下一关直到无下一关，最后返回无限之塔界面。
        self.click_box(battle_btn, after_sleep=10)  # 点击开始战斗按钮进入战斗。
        while True:  # 爬塔循环：每场战斗结束后按结算界面按钮决定继续挑战还是收尾。
            result, confirm_box = self.wait_battle_finish(time_out=240)  # 节流等待战斗结束，只检测不点击。
            if result == "success":  # 战斗胜利。
                try:  # 区域特征可能尚未标注进 coco。
                    next_stage = self.get_box_by_name("box_battle_finish_next_stage")  # 结算界面「下一关」按钮区域（纯坐标区域，无模板）。
                except ValueError:  # 特征缺失按无下一关处理。
                    next_stage = None  # 置空走收尾分支。
                if next_stage is not None and self.is_feature_enabled(next_stage):  # 区域存在且为高亮彩色可用态；灰白禁用态说明已到顶层不可挑战。
                    self.click_box(next_stage, after_sleep=10)  # 点击继续挑战下一关并等待下一场战斗加载。
                    continue  # 重新进入等待战斗结束的循环。
                self.click_box(confirm_box, after_sleep=10)  # 下一关不可用说明已到当前最高层，点击结算确认按钮返回塔关卡界面（wait_battle_finish 已等结算稳定后返回坐标）。
                break  # 结束爬塔循环。
            if result == "failed":  # 战斗失败。
                self.failed_towers.append(index)  # 记录本次失败的塔号，供结束时提醒用户。
                self.click_box(confirm_box, after_sleep=1)  # 点击失败返回按钮。
                break  # 结束爬塔循环。
            # 等待战斗结束超时。
            raise WaitFailedException("等待企业塔战斗结束超时")  # 抛异常由 try_step 恢复重试。
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)  # 清理结算后可能弹出的奖励/公告弹窗。
        self.wait_feature("tribe_tower_stage", raise_if_not_found=True)  # 等待回到塔关卡界面。
        self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)  # 点击返回无限之塔界面（下一塔开始前由流程断言该界面）。

    def _abandon_battle(self, battle_btn):  # 关闭自动爬塔模式：进入战斗后暂停撤退，消耗一次次数后返回方舟。
        self.click_box(battle_btn, after_sleep=10)  # 点击开始战斗并等待战斗加载约 10 秒。
        pause = self.wait_feature("battle_pause", time_out=15, raise_if_not_found=True)  # 识别战斗暂停按钮。
        self.click_box(pause, after_sleep=1)  # 点击暂停按钮。
        escape = self.wait_feature("battle_escape", raise_if_not_found=True)  # 识别撤退按钮。
        self.click_box(escape, after_sleep=1)  # 点击撤退放弃本场战斗。
        failed_back = self.wait_feature("battle_finish_failed_back", time_out=15, raise_if_not_found=True)  # 识别失败结算返回按钮。
        self.click_box(failed_back, after_sleep=1)  # 点击返回。
        self.wait_feature("tribe_tower_stage", raise_if_not_found=True)  # 等待回到塔关卡界面。
        self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)  # 点击返回无限之塔界面。
        self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)  # 点击返回方舟界面。

    def _do_rookie_arena(self):  # 新人竞技场子流程：竞技场→新人竞技场→免费挑战→返回方舟。
        if not self.config.get("新人竞技场"):  # 用户未启用新人竞技场子流程。
            self.log_info("新人竞技场未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("rookie_arena", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日新人竞技场已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        run = _RookieRun()
        success = self.try_step(  # 新人竞技场整体流程以方舟为起点，用恢复协议包裹。
            lambda: self._do_rookie_arena_flow(run),  # 执行新人竞技场流程。
            name="新人竞技场",  # 步骤名用于日志与失败截图。
            raise_on_fail=False,  # 多次失败后跳过而非抛异常。
        )
        if not success:  # 流程多次失败。
            self.log_warning("新人竞技场流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        if run.pending:
            self._report_result("新人竞技场", "待核实")
            return
        self.mark_done("rookie_arena", "day")  # 记录本周期已完成。
        self.log_info("新人竞技场任务完成")  # 记录子流程完成。

    def _do_special_arena(self):  # 特殊竞技场子流程：竞技场→特殊竞技场→领取累计奖励→返回方舟。
        if not self.config.get("特殊竞技场"):  # 用户未启用特殊竞技场子流程。
            self.log_info("特殊竞技场未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("special_arena", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日特殊竞技场已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        success = self.try_step(  # 特殊竞技场整体流程以方舟为起点，用恢复协议包裹。
            lambda: self._do_special_arena_flow(),  # 执行特殊竞技场流程。
            name="特殊竞技场",  # 步骤名用于日志与失败截图。
            raise_on_fail=False,  # 多次失败后跳过而非抛异常。
        )
        if not success:  # 流程多次失败。
            self.log_warning("特殊竞技场流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        self.mark_done("special_arena", "day")  # 记录本周期已完成。
        self.log_info("特殊竞技场任务完成")  # 记录子流程完成。

    def _nav_to_arena(self):  # 导航到竞技场界面：先就位方舟，再点击竞技场入口（供竞技场子流程复用）。
        self._nav_to_ark()  # 确保处于方舟界面（过场动画容忍与恢复/冷启动分流均在 ensure_screen 内）。
        self.transition("arena", click_feature="ark_pvp", wait_confirm=10, after_sleep=3)  # 点击竞技场入口并确认已进入竞技场界面。

    def _do_rookie_arena_flow(self, run: _RookieRun):  # 新人竞技场整体流程：竞技场→新人竞技场→循环免费挑战→逐级返回方舟。
        self._nav_to_arena()  # 确保处于竞技场界面（正常已就位；失败恢复回大厅后由此重新进入）。
        hit = self._click_entry_race_closed("rookie_arena", "rookie_arena")  # 点击新人竞技场入口并赛跑确认（目标界面 vs 赛季结束横幅）。
        if hit == "closed":  # 休赛期：入口在画面但已关闭，点击只弹出赛季结束横幅。
            self.log_info("新人竞技场赛季已结束，本周期视为已完成")  # 记录休赛期收尾。
            self._back_through_screens("ark")  # 未进入子页面，从竞技场界面一次返回方舟。
            return  # 正常返回，由调用方标记本周期已完成。
        if hit is None:  # 既未进入目标界面也未出现横幅：视为真实导航异常。
            raise WaitFailedException("新人竞技场入口点击后既未进入也未提示赛季结束")  # 抛异常由 try_step 恢复重试。
        while not run.pending and self._rookie_free_available():
            if run.refresh_reason:
                if run.refreshes >= _ROOKIE_ARENA_MAX_REFRESH:
                    self.log_warning(f"新人竞技场刷新达到 {run.refreshes} 次，仍未找到可确认的对手")
                    run.pending = True
                    break
                run.refreshes += 1
                self.log_info(f"新人竞技场{run.refresh_reason}，刷新对手（第 {run.refreshes} 次）")
                if not self._rookie_refresh_opponents():
                    self.log_warning("未确认新人竞技场列表已更新，停止挑战")
                    run.pending = True
                    break
                run.refresh_reason = ""
            target = self._rookie_arena_pick_opponent(run.defeated_cp)
            if target is None:
                self.log_warning("新人竞技场战力未能稳定识别，停止挑战")
                run.pending = True
                break
            if target == "no_match":
                run.refresh_reason = "未找到可确认的对手"
                continue
            if not self.is_feature_enabled(self._rookie_free_box(target.encounter)):
                self.log_warning(f"未确认 {target.slot} 号对手可免费挑战，停止挑战")
                run.pending = True
                break
            self._rookie_arena_fight(target, run)
        self._back_through_screens("arena", "ark")

    def _rookie_free_box(self, feature):
        try:
            encounter = self.get_box_by_name(feature)
        except ValueError:
            encounter = None
        if encounter is None:
            raise WaitFailedException(f"新人竞技场免费挑战区域缺失 {feature}")
        return encounter

    def _rookie_free_available(self):
        encounter = self._rookie_free_box(_ROOKIE_CP_ENCOUNTER_PAIRS[0][1])
        if self.wait_until(lambda: self.is_feature_enabled(encounter), time_out=5, settle_time=1):
            return True
        self.log_info("新人竞技场无剩余免费挑战")
        return False

    def _rookie_roster(self):
        """比较对手头像、昵称和编队，避开右侧免费按钮与积分变化。"""
        frame = self.frame
        if frame is None:
            return None
        rows = []
        for y in (727, 928, 1129):
            box = self.box_of_screen_scaled(2560, 1440, 926, y, 1452, y + 111, hcenter=True)
            crop = frame[box.y:box.y + box.height, box.x:box.x + box.width]
            if not crop.size or crop.std() < 12:
                return None
            rows.append(cv2.resize(crop, (96, 20), interpolation=cv2.INTER_AREA))
        return rows

    def _rookie_refresh_opponents(self):
        before = self._rookie_roster()
        if before is None:
            return False
        self.wait_click_feature("rookie_arena_refresh", raise_if_not_found=True, after_sleep=0.5)
        previous = None

        def updated():
            nonlocal previous
            current = self._rookie_roster() if self.is_screen("rookie_arena") else None
            if current is None:
                previous = None
                return None
            # 稳定的新列表才可选人，固定第三位时必须确认第三行也变了。
            changed = [cv2.absdiff(a, b).mean() > 6 for a, b in zip(before, current, strict=True)]
            ready = any(changed) if self.config.get("对手选择策略") else changed[-1]
            stable = previous is not None and all(cv2.absdiff(a, b).mean() < 3
                                                   for a, b in zip(previous, current, strict=True))
            previous = current if ready else None
            return "updated" if ready and stable else None

        return self._wait_outcome(updated, time_out=10, interval=0.3, stable=0.25) == "updated"

    def _rookie_arena_pick_opponent(self, defeated_cp: set[int]):
        """连续新帧确认同一候选。no_match 表示需刷新，None 表示读数不可靠。"""
        if not self.config.get("对手选择策略"):
            return _RookieOpponent(3)

        previous_partial = last_partial = None

        def candidate():
            nonlocal previous_partial, last_partial
            previous_partial, last_partial = last_partial, None
            player = self._rookie_arena_read_cp("box_rookie_arena_player_cp")
            if player is None:
                return None
            opponents = []
            for slot, (cp_name, _) in enumerate(_ROOKIE_CP_ENCOUNTER_PAIRS, 1):
                opponent = self._rookie_arena_read_cp(cp_name)
                opponents.append(opponent)
                if opponent is not None and opponent not in defeated_cp and player * _ROOKIE_ARENA_CP_RATIO > opponent:
                    return _RookieOpponent(slot, player, opponent)
            if None not in opponents:
                return "no_match"
            if any(opponents):
                last_partial = (player, *opponents)
            return None

        result = self._wait_outcome(candidate, time_out=5, interval=0.25, stable=0.25)
        # 保留完整识别窗口。超时后，末两帧一致的部分读数只允许刷新列表。
        if result is None and last_partial is not None and previous_partial == last_partial:
            self.log_info(f"新人竞技场部分战力未确认，己方及三名对手读数 {last_partial}")
            return "no_match"
        return result

    def _rookie_arena_read_cp(self, feature_name):
        try:
            box = self.get_box_by_name(feature_name)
        except ValueError:
            return None
        return self._rookie_cp_value(box, 2.5)

    def _rookie_cp_value(self, box, zoom):
        if box is None:
            return None
        texts = self.ocr(box=box, frame_processor=lambda image: cv2.resize(
            image, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC))
        # 拆框、混入字符和低置信度均不能用于战力比较。
        if not texts or len(texts) != 1:
            return None
        if texts[0].confidence < 0.90:
            self.log_debug(f"新人竞技场 {box.name} 战力置信度 {texts[0].confidence:.6f} 低于 0.90，忽略该读数")
            return None
        text = (texts[0].name or "").strip()
        return int(text) if re.fullmatch(r"[1-9][0-9]{0,8}", text) else None

    def _rookie_modal_cp(self):
        if self.find_one("rookie_arena_battle_modal") is None:
            return None
        # 对战弹窗上方左侧为对手，下方右侧为本次出战编队。
        opponent_box = self.box_of_screen_scaled(2560, 1440, 999, 584, 1179, 633, hcenter=True)
        player_box = self.box_of_screen_scaled(2560, 1440, 1422, 728, 1613, 778, hcenter=True)
        player = self._rookie_cp_value(player_box, 2)
        opponent = self._rookie_cp_value(opponent_box, 2)
        return (player, opponent) if player is not None and opponent is not None else None

    def _rookie_arena_fight(self, target: _RookieOpponent, run: _RookieRun):
        self.log_info(f"新人竞技场选择 {target.slot} 号对手")
        self.click_box(target.encounter, after_sleep=1)
        self.wait_feature("rookie_arena_battle_modal", raise_if_not_found=True)
        if target.player is not None:
            pair = self._wait_outcome(self._rookie_modal_cp, time_out=5, interval=0.25, stable=0.25)
            if pair != (target.player, target.opponent):
                self.log_warning(f"新人竞技场 {target.slot} 号战力复核未通过，列表（己方、对手）{target.player, target.opponent}，弹窗 {pair}")
                run.refresh_reason = "战力复核未通过"
                if self.find_one("rookie_arena_battle_modal") is not None:
                    close = self.box_of_screen_scaled(2560, 1440, 1578, 194, 1612, 228, hcenter=True)
                    self.click_box(close, after_sleep=0.5)
                self.wait_until(lambda: self.find_one("rookie_arena_battle_modal") is None and
                                self.is_screen("rookie_arena"), time_out=8, raise_if_not_found=True)
                return
            self.log_info(f"新人竞技场战力复核通过，己方 {target.player}，对手 {target.opponent}")
        try:  # 快速战斗开关区域特征可能缺失。
            quick_toggle = self.get_box_by_name("box_rookie_arena_quick_battle_feature")  # 获取快速战斗开关标注区域（纯坐标区域）。
        except ValueError:  # 特征缺失。
            quick_toggle = None  # 置空做兜底处理。
        if quick_toggle is not None and not self.is_feature_enabled(quick_toggle):  # 开关为灰白未激活态时先点击激活快速战斗。
            self.click_box(quick_toggle, after_sleep=1)  # 点击开关激活快速战斗。
        self.click_box("box_rookie_arena_quick_battle", raise_if_not_found=True, after_sleep=0)  # 快速战斗由结算等待控制首次检测。
        result, confirm_box = self.wait_battle_finish(time_out=240, first_check_delay=2)  # 节流等待战斗结束，只检测不点击。
        if result is None:  # 等待战斗结束超时。
            raise WaitFailedException("等待新人竞技场战斗结束超时")  # 抛异常由 try_step 恢复重试。
        run.refreshes = 0
        if result == "failed":
            run.refresh_reason = "战斗失败"
            if target.opponent is not None:
                run.defeated_cp.add(target.opponent)
            self.log_warning(f"新人竞技场挑战 {target.slot} 号对手失败，有免费次数时刷新列表")
        self.click_box(confirm_box, after_sleep=3)
        self.assert_screen("rookie_arena", time_out=15)  # 确认回到新人竞技场界面，供下一轮循环判定。

    def _hit_season_end_banner(self):  # 检测竞技场「赛季已结束」横幅：全宽横带、文字居中，点击后立即出现、约 2 秒内淡出。
        x, y, to_x, to_y = _SEASON_END_BANNER_BOX  # 实测横幅文字区域（相对坐标）。
        return bool(self.ocr(x=x, y=y, to_x=to_x, to_y=to_y, match=_SEASON_END_PATTERN))  # OCR 只取文字块，部分匹配命中即休赛期。

    def _click_entry_race_closed(self, entry_feature, to_screen, time_out=12, reclick_at=5, screen_ready=2):
        """点击入口并赛跑确认：目标界面或「赛季已结束」横幅任一首帧命中即短路。

        竞技场系休赛期入口边：入口在画面但已关闭时，点击只弹出赛季结束横幅——实测点击后立即
        出现、约 2 秒内淡出（实机帧：点击后 1.08 秒仍可见、2.01 秒已消失），故点击后必须立刻
        逐帧赛跑（settle_time=0 首帧命中即返回），不能先睡固定时长：首帧落在窗口外后，补点同样
        会带着睡眠落在第二次窗口外，整轮只能空等到超时。
        「已进入目标界面」不能跟着首帧返回：进入动画未走完时下游会按未渲染的按钮判成「没有
        次数」直接退出，故该判定额外挂 screen_ready 秒的非阻塞闸门（等待期间横幅照常逐帧赛跑，
        不睡）。命中横幅是休赛期的常规状态，由调用方按「视为已完成」收尾。

        Args:
            entry_feature: 入口 coco 特征名（走 wait_click_feature）。
            to_screen: 目标界面名（须已注册，is_screen 判定）。
            time_out: 赛跑总预算（秒），等于原「睡 2 秒 + 赛跑 10 秒」，目标界面的轮询窗口不变。
            reclick_at: 该秒数后仍无信号则原地补点一次（对应 transition 的吞点击容错）。
            screen_ready: 点击后至少等这么久才接受「已进入目标界面」（秒），容忍进入动画。

        Returns:
            True: 已进入目标界面。
            "closed": 命中赛季结束横幅（休赛期，入口在但无法进入）。
            None: time_out 内两者皆未命中（真实导航异常，调用方抛 WaitFailedException）。
        """
        self.wait_click_feature(entry_feature, raise_if_not_found=True, after_sleep=0)  # 点击入口后立即进入赛跑，不睡过横幅可见窗口。
        start = time.time()  # 赛跑计时起点。
        re_clicked = [False]  # 补点标记（闭包写入，只补一次）。
        ready_at = [start + screen_ready]  # 目标界面最早可被接受的时刻（进入动画容忍）。

        def _race():  # 每轮判定：横幅优先（瞬态信号），其次目标界面。
            if self._hit_season_end_banner():  # 赛季结束横幅出现（休赛期）。
                return "closed"  # 休赛期收尾信号。
            if time.time() >= ready_at[0] and self.is_screen(to_screen):  # 动画窗口过后才接受目标界面。
                return True  # 正常进入信号。
            return None  # 均未命中，继续轮询。

        def _reclick_if_stalled():  # 前半段无任何信号则原地补点一次。
            if not re_clicked[0] and time.time() - start > reclick_at:  # 超过阈值仍无信号。
                self.wait_click_feature(entry_feature, raise_if_not_found=True, after_sleep=0)  # 补点一次并立即恢复轮询。
                ready_at[0] = time.time() + screen_ready  # 补点后重新计动画容忍，与首点同等待遇。
                re_clicked[0] = True  # 只补一次，避免连点横幅期间误操作。

        # 横幅实测只可见约 2 秒；框架默认 settle 要求结果持续 1 秒以上才返回，
        # 瞬态信号可能直到淡出都不满足，必须 settle_time=0 首帧命中即短路。
        return self.wait_until(_race, time_out=time_out, pre_action=_reclick_if_stalled, settle_time=0)

    def _do_ranking_reward(self):  # 排名奖励子流程：方舟→排名→领取排名奖励→返回方舟。
        if not self.config.get("收取排名奖励"):  # 用户未启用收取排名奖励子流程。
            self.log_info("收取排名奖励未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("ranking_reward", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日排名奖励已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        success = self.try_step(  # 排名奖励整体流程以方舟为起点，用恢复协议包裹。
            lambda: self._do_ranking_reward_flow(),  # 执行收取排名奖励流程。
            name="收取排名奖励",  # 步骤名用于日志与失败截图。
            raise_on_fail=False,  # 多次失败后跳过而非抛异常。
        )
        if not success:  # 流程多次失败。
            self.log_warning("收取排名奖励流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        self.mark_done("ranking_reward", "day")  # 记录本周期已完成。
        self.log_info("收取排名奖励任务完成")  # 记录子流程完成。

    def _do_ranking_reward_flow(self):  # 排名奖励整体流程：确保在方舟→红点判断→进入排名→奖励可用性判断→领取→返回方舟。
        self._nav_to_ark()  # 确保处于方舟界面（正常已就位；失败恢复回大厅后由此重新进入）。
        red_dot = self.find_red_dot("box_ark_ranking_badge")  # 在排名入口徽标区域检测通知红点。
        if red_dot is None:  # 无红点说明没有可领取的排名奖励，此时仍处于方舟界面。
            return  # 结束本流程（由调用方统一标记完成）。
        self.transition("ark_ranking", click_feature="ark_ranking", wait_confirm=10, after_sleep=1)  # 点击排名入口并确认已进入排名界面。
        try:  # 奖励区域特征可能缺失。
            reward_box = self.get_box_by_name("box_ark_ranking_reward_feature")  # 获取奖励可领取判定区域（box_ 前缀纯坐标区域）。
        except ValueError:  # 特征缺失。
            reward_box = None  # 视为不可用。
        if reward_box is None or not self.is_feature_enabled(reward_box):  # 区域缺失或灰白禁用态说明无可领取奖励。
            self._back_through_screens("ark")  # 返回方舟界面。
            return  # 结束本流程（由调用方统一标记完成）。
        self.click_box(reward_box, after_sleep=2)  # 点击可领取的排名奖励区域。
        self.dismiss_all_popups(time_out=10)  # 领取后必然弹出奖励遮罩弹窗，等待其出现并全部清理。
        self._back_through_screens("ark")  # 返回方舟收尾。

    def _do_special_arena_flow(self):  # 特殊竞技场整体流程：竞技场→特殊竞技场→领取累计奖励→逐级返回方舟。
        self._nav_to_arena()  # 确保处于竞技场界面（正常已就位；失败恢复回大厅后由此重新进入）。
        hit = self._click_entry_race_closed("special_arena", "special_arena")  # 点击特殊竞技场入口并赛跑确认。
        if hit == "closed":  # 休赛期：入口在画面但已关闭，点击只弹出赛季结束横幅。
            self.log_info("特殊竞技场赛季已结束，本周期视为已完成")  # 记录休赛期收尾。
            self._back_through_screens("ark")  # 未进入子页面，从竞技场界面一次返回方舟。
            return  # 正常返回，由调用方标记本周期已完成。
        if hit is None:  # 既未进入目标界面也未出现横幅：视为真实导航异常。
            raise WaitFailedException("特殊竞技场入口点击后既未进入也未提示赛季结束")  # 抛异常由 try_step 恢复重试。
        self.click_box("box_special_arena_reward", raise_if_not_found=True, after_sleep=2)  # 点击累计奖励区域打开奖励弹窗（box_ 前缀特征为纯坐标区域）。
        self.wait_click_feature("special_arena_reward_claim", raise_if_not_found=True, after_sleep=2)  # 点击领取按钮收取累计奖励。
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)  # 清理领取后弹出的奖励遮罩弹窗。
        self._back_through_screens("arena", "ark")  # 逐级返回到方舟界面。

    def _do_champion_arena_cheer(self):  # 冠军竞技场应援子流程：仅在应援期执行，为占比更高的一方应援一次。
        if not self.config.get("冠军竞技场"):  # 用户未启用冠军竞技场子流程。
            self.log_info("冠军竞技场未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("champion_arena", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日冠军竞技场应援已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self._skip_closed_cheer():
            return
        self._cheer_pending = False

        def attempt():
            if not self._cheer_pending:
                self._do_champion_arena_cheer_flow()

        success = self.try_step(attempt, name="冠军竞技场应援", raise_on_fail=False)
        if self._cheer_pending:
            self._report_result("冠军竞技场应援", "待核实")
            return
        if not success:  # 流程多次失败。
            self.log_warning("冠军竞技场应援流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        self.mark_done("champion_arena", "day")  # 记录本周期已完成。
        self.log_info("冠军竞技场应援任务完成")  # 记录子流程完成。

    @staticmethod
    def _cheer_window():
        snapshot = event_calendar.load_snapshot()
        now = time.time()
        if snapshot is None or not snapshot.is_current_game_day(now):
            return WindowState.UNKNOWN
        return snapshot.window_state(_CARENA_CHEER_TYPE_PREFIX, prefix=True, now=now)

    def _skip_closed_cheer(self):
        state = self._cheer_window()
        if state == WindowState.LATER_TODAY:
            self.log_info("本游戏日稍后还有冠军应援，本次跳过。")
            return True
        if state == WindowState.CLOSED:
            self.log_info("本游戏日已无冠军应援时段。")
            self.mark_done("champion_arena", "day")
            return True
        return False

    def _do_champion_arena_cheer_flow(self):
        self._nav_to_arena()  # 确保处于竞技场界面（正常已就位；失败恢复回大厅后由此重新进入）。
        self.transition("carena_home", click_feature="champion_arena", wait_confirm=10, after_sleep=1)  # 点冠军竞技场入口并确认进入主界面。
        self._enter_carena_cheer_page()  # 按当前应援段进入对应应援界面（含上一轮应援结果遮罩清理）。
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)  # 兜底清理进入后才弹出的奖励/公告遮罩，避免吞掉应援按钮点击。
        self.click_box("box_carena_cheer_button", raise_if_not_found=True, after_sleep=1)  # 点底部应援按钮打开弹窗（box_ 前缀为纯坐标区域，按坐标点击）。
        if not self.wait_until(self._cheer_dialog_open, time_out=10):  # 弹窗不注册界面，用弹窗内选择按钮确认已弹出。
            raise WaitFailedException("点击应援按钮后未出现应援弹窗")  # 抛异常由 try_step 恢复重试。
        if self._cheer_side_selected():  # 某一侧已是「已选择」：本窗口已应援过。
            self.log_info("应援弹窗显示已选择，本窗口已应援，跳过")  # 记录跳过原因（同一窗口内重复应援不处理）。
            self._close_cheer_dialog()  # 关掉弹窗，否则后续返回会被模态框挡住。
            self._back_through_screens("carena_home", "arena", "ark")  # 仍按原路径逐级返回方舟。
            return  # 由调用方标记本周期已完成。
        self.wait_click_feature(self._cheer_target_feature(), raise_if_not_found=True, after_sleep=1)  # 点占比更大一方的选择按钮。
        self._cheer_pending = True
        self.click_box("box_carena_cheer_detail_confirm", raise_if_not_found=True, after_sleep=2)
        if not self.wait_until(self._cheer_submitted, time_out=5, settle_time=0.5, raise_if_not_found=False):
            raise WaitFailedException("应援提交后未确认弹窗关闭")
        self._back_through_screens("carena_home", "arena", "ark")
        self._cheer_pending = False

    def _cheer_submitted(self):
        return not self._cheer_dialog_open() and any(self.is_screen(screen) for screen, _ in _CARENA_CHEER_ENTRIES)

    def _enter_carena_cheer_page(self):  # 进入应援界面：按当前应援段选入口卡片，界面没有应援按钮则退回主界面换另一个入口。
        for screen, box in self._carena_cheer_entry_order():  # 依次尝试两个入口卡片。
            self._open_carena_cheer_page(screen, box)  # 点卡片进入，途中清掉上一轮应援结果遮罩。
            if self._cheer_button_present():  # 界面底部有应援按钮，说明这就是当前应援段所在的界面。
                return  # 入口正确。
            self.log_info(f"{screen} 界面没有应援按钮，返回冠军竞技场主界面换下一个入口")  # 记录入口与当前段不符。
            self._back_through_screens("carena_home")  # 退回主界面，下一轮从主界面重新点另一个卡片。
        raise WaitFailedException("冠军竞技场两个入口界面都没有应援按钮")  # 抛异常由 try_step 恢复重试。

    def _open_carena_cheer_page(self, screen, box):  # 点入口卡片进入应援界面，并清掉盖住标题与应援按钮的上一轮应援结果遮罩。
        """点击入口卡片并确认进入应援界面。

        上一轮应援结果遮罩（CHEER RESULT）是整屏多页展示，页面加载后会盖住标题
        「晋级赛/冠军争霸赛」与底部应援按钮；必须在确认界面之前逐页点掉，否则
        界面标题确认与应援按钮判据都会超时。
        """
        self.click_box(box, after_sleep=1)  # 点卡片入口并等待页面加载。
        # 先等首个信号（界面标题或结果遮罩）：点击被过场动画吞掉时补点一次，避免盲等满超时。
        if not self.wait_until(lambda: self.is_screen(screen) or self._carena_result_overlay_control() is not None,
                               time_out=10):
            self.click_box(box, after_sleep=1)  # 补点入口卡片。
        # 结果遮罩可能有多页：每轮先点掉当前页，标题必须在遮罩不再出现时连续可见 1 秒才算进入界面。
        ready = self.wait_until(
            lambda: self.is_screen(screen) and self._carena_result_overlay_control() is None,
            time_out=20,
            pre_action=self._dismiss_carena_result_overlay_once,
            settle_time=1,
        )
        if not ready:  # 超时仍未进入目标界面。
            raise WaitFailedException(f"进入 {screen} 界面超时 (current: {self.current_screen()})")  # 抛异常由 try_step 恢复重试。

    def _carena_cheer_entry_order(self):  # 入口尝试顺序：当前应援段所在的卡片优先；段号未知时晋级赛优先。
        entries = list(_CARENA_CHEER_ENTRIES)  # 默认晋级赛→冠军争霸赛。
        if self._carena_cheer_round() in _CARENA_CHEER_CHAMPION_ROUNDS:  # 8/4/2 强在冠军争霸赛卡片应援。
            entries.reverse()  # 冠军争霸赛优先。
        return entries  # 返回按优先级排列的入口。

    def _carena_cheer_round(self):  # 活动日历里当前应援段的段号（ArenaChampionBetting32 → "32"）；无当日快照或不在窗口内返回 None。
        snapshot = event_calendar.load_snapshot()  # 只读 cache/event_banner/calendar.json。
        if snapshot is None or not snapshot.is_current_game_day():  # 无缓存，或快照跨过了官方时区 05:00 刷新（不是当日快照）。
            return None  # 段号未知，入口按默认顺序试。
        event_type = snapshot.status_window_type(_CARENA_CHEER_TYPE_PREFIX)  # 当前时刻所在应援段的 type。
        if not event_type:  # 不在任何应援窗口（正常到不了这里，闸门已拦）。
            return None  # 段号未知。
        return event_type[len(_CARENA_CHEER_TYPE_PREFIX):]  # 去掉前缀即段号。

    def _cheer_side_selected(self):
        left = self.find_one("carena_cheer_detail_p1") is not None
        right = self.find_one("carena_cheer_detail_p2") is not None
        if not left and not right:
            raise WaitFailedException("应援弹窗两侧状态均未识别")
        return left != right

    def _close_cheer_dialog(self):  # 关闭应援弹窗：点弹窗外的遮罩空白（模态弹窗通用关闭方式，对皮肤免疫）。
        self.close_popup_by_blank(lambda: not self._cheer_dialog_open(), raise_on_fail=False)  # 未确认关闭也不抛错，交由上层恢复兜底。

    def _recover_to_lobby(self, time_out=30):  # 失败恢复追加动作：会吞掉基类 common_home 点击的模态弹窗先关掉。
        if self._cheer_dialog_open():  # 仅应援弹窗开着时才处理，其它子流程失败不受影响。
            self._close_cheer_dialog()  # 关掉后恢复协议才能点到主页按钮。
        try:  # 弹窗清理异常不中断恢复。
            self._close_simulation_overclock_popup()  # 模拟室超频更新公告同样是模态框，会吞掉主页点击。
        except TaskDisabledException:
            raise
        except Exception as e:  # 特征缺失等异常。
            self.log_warning(f"关闭模拟室超频更新弹窗失败: {e}")  # 记录失败原因。
        return super()._recover_to_lobby(time_out=time_out)  # 交给基类恢复协议。

    def _cheer_dialog_open(self):  # 应援弹窗是否已弹出：弹窗内左右两个「选择」按钮任一命中即可（弹窗不注册界面）。
        return (self.find_one("carena_cheer_detail_p1") is not None
                or self.find_one("carena_cheer_detail_p2") is not None)  # 任一命中即已弹出。

    def _cheer_button_present(self, time_out=5):  # 当前应援界面上是否有可点的应援按钮：底部按钮文字命中且按钮为高亮可用态。
        """判断当前页面是否有可点的应援按钮：灰白禁用态的「应援」按钮不算（非应援期页面仍会显示该按钮文字）。"""

        def _present():  # 单帧判定：文字在 + 按钮区域高亮。
            if not self.ocr(box=self.box_of_screen(*_CARENA_CHEER_BUTTON_TEXT_BOX), match="应援"):
                return False  # 没有按钮文字。
            try:  # 按钮区域特征可能缺失。
                button = self.get_box_by_name("box_carena_cheer_button")
            except ValueError:  # 特征缺失。
                return False  # 无法判断可用态，按无按钮处理。
            # 实机帧标定：按钮图标区启用态色彩丰富度约 0.33、灰白禁用态约 0.03，默认阈值 0.1 可稳定区分。
            return button is not None and self.is_feature_enabled(button)  # 灰白禁用态不算可点。

        return bool(self.wait_until(_present, time_out=time_out))  # 命中即视为按钮在，只有当前应援段的界面才有。

    def _carena_result_overlay_control(self):  # 上一轮应援结果遮罩当前页的翻页控件，无遮罩返回 None。
        """返回应援结果遮罩当前页的翻页提示：底部中央的「点击进行下一步」等奖励遮罩文字。"""
        try:  # 无帧/OCR 异常按当前帧无遮罩处理，交下一轮轮询重试。
            prompts = self.ocr(box=self.box_of_screen(*_CARENA_RESULT_PROMPT_BOX),
                               match=[self._MASK_CLAIM_PATTERN, self._MASK_ANYWHERE_PATTERN,
                                      self._CLICK_TO_PROCEED_PATTERN])  # 底部「点击进行下一步」等翻页提示。
        except TaskDisabledException:  # 任务被用户停止，必须让中断异常继续向上传播。
            raise
        except Exception as e:  # 无可用帧等读取异常。
            self.log_warning(f"应援结果遮罩识别失败: {e}")  # 记录失败原因。
            return None  # 本帧视为无遮罩。
        return prompts[0] if prompts else None  # 有翻页提示返回首个命中框。

    def _dismiss_carena_result_overlay_once(self):  # 点掉一页上一轮应援结果遮罩，返回是否点击过。
        control = self._carena_result_overlay_control()  # 当前页可点的推进控件。
        if control is None:  # 当前帧没有应援结果遮罩。
            return False  # 未点击。
        self.click_box(control, after_sleep=1)  # 点翻页，等待下一页/应援界面加载。
        self.log_info("点击上一轮应援结果遮罩继续")  # 记录关闭动作。
        return True  # 已点击一页。

    def _cheer_target_feature(self):  # 按「应援现状」占比条决定应援哪一方：返回占比更大一方的选择按钮特征名。
        try:  # 区域特征可能缺失。
            ratio_box = self.get_box_by_name("box_carena_cheer_ratio")  # 获取双色占比条区域（只框条体，不含上方数值文字）。
        except ValueError:  # 特征缺失。
            ratio_box = None  # 置空统一处理。
        if ratio_box is None:  # 区域无效。
            raise WaitFailedException("缺少区域特征: box_carena_cheer_ratio")  # 抛异常由 try_step 恢复。
        red_dominant = self._champion_bar_red_dominant(ratio_box)  # 红橙段在左对应左侧选手，蓝段在右对应右侧选手。
        self.log_info(f"应援现状{'红橙' if red_dominant else '蓝'}段占优，应援{'左' if red_dominant else '右'}侧选手")  # 记录选择依据。
        return "carena_cheer_detail_p1" if red_dominant else "carena_cheer_detail_p2"  # 返回占比更大一方的选择按钮。

    def _under_daily(self):  # 判断当前是否由日常任务编排执行（日常里统一在全部子任务完成后提醒）。
        executor = getattr(og, "executor", None)  # 读取全局执行器。
        return executor is not None and executor.current_task is not None and executor.current_task is not self  # 当前执行者是其他编排任务时返回 True。

    def failed_towers_message(self):  # 构造战斗失败塔的提醒文本，无失败记录返回 None。
        if not self.failed_towers:  # 无失败记录。
            return None  # 无需提醒。
        unique = []  # 去重后的失败塔号列表。
        for i in self.failed_towers:  # 遍历记录（失败重试可能重复记录）。
            if i not in unique:  # 未记录过才加入。
                unique.append(i)  # 加入去重列表。
        names = "、".join(_TOWER_NAMES.get(i, f"{i}号塔") for i in unique)  # 拼接失败塔的企业名。
        return f"今日企业塔战斗失败：{names}，请手动处理"  # 返回提醒文本。

    def notify_failed_towers(self):  # 系统通知提醒战斗失败的塔（供单独运行与日常编排共用）。
        message = self.failed_towers_message()  # 构造提醒文本。
        if message:  # 有失败记录才提醒。
            self.log_info(message, notify=True)  # 发送系统通知。

    def _champion_bar_red_dominant(self, box, red_hue=None, blue_hue=None,
                                   sat_floor=50, value_floor=40) -> bool:
        """比较 box 内红橙段与蓝段的像素占比，返回红橙段占比是否更大。

        双色条两段形状相同、亮度饱和度相近，差异只在色相，灰度/模板匹配分不开，
        故按 HSV 色相带分别统计像素占比再比大小；box 只框条体本身（不含上方的
        数值文字，文字会污染占比）。无帧/区域越界等无效情况保守返回 False。

        Args:
            box: 条体所在区域（coco 特征框或 Box）。
            red_hue / blue_hue: 两段色相带（OpenCV H，0~180），缺省用模块常量。
            sat_floor / value_floor: 饱和度与亮度下限，滤掉白色文字与暗色背景。
        """
        frame = self.frame  # 取当前帧用于颜色统计。
        if frame is None:  # 无帧（如单测 mock）无法比较。
            return False  # 保守返回蓝段占优。
        x1, y1 = max(box.x, 0), max(box.y, 0)  # 裁剪 box 左上角到帧范围内。
        x2, y2 = min(box.x + box.width, frame.shape[1]), min(box.y + box.height, frame.shape[0])  # 裁剪右下角。
        if x2 <= x1 or y2 <= y1:  # 区域越界无效。
            return False  # 保守返回蓝段占优。
        roi = frame[y1:y2, x1:x2, :3]  # 取 box 区域子图（丢弃可能的 alpha 通道）。
        hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)  # 转 HSV，按色相分开两段。
        red_hue = red_hue if red_hue is not None else _CHAMPION_BAR_HUE_RED  # 缺省红橙段色相带。
        blue_hue = blue_hue if blue_hue is not None else _CHAMPION_BAR_HUE_BLUE  # 缺省蓝段色相带。
        red = cv2.inRange(hsv, (red_hue[0], sat_floor, value_floor), (red_hue[1], 255, 255))  # 红橙段掩码。
        blue = cv2.inRange(hsv, (blue_hue[0], sat_floor, value_floor), (blue_hue[1], 255, 255))  # 蓝段掩码。
        red_ratio = cv2.countNonZero(red) / red.size  # 红橙段像素占比（0~1）。
        blue_ratio = cv2.countNonZero(blue) / blue.size  # 蓝段像素占比（0~1）。
        return red_ratio > blue_ratio  # 红橙段占比更大即返回 True。
