import os  # 路径拼接模块，定位 assets/db/advise.db 咨询数据库。
import random  # 随机模块，答案匹配无法决策时随机二选一。
import re  # 正则模块，OCR 关键词部分匹配与答案文本规范化。
import sqlite3  # SQLite 模块，只读查询咨询答案库。
import time  # 时间模块，对话推进循环的超时控制。
from pathlib import Path  # 构造 SQLite 只读文件 URI。

import cv2  # OpenCV 模块，咨询次数 OCR 前对裁剪图做固定倍率放大。
from ok.task.exceptions import WaitFailedException  # 框架等待失败异常，断言失败时抛出由 try_step 捕获恢复。

from src.tasks.NikkeBaseTask import NikkeBaseTask  # 项目基类，所有任务统一继承它。

# 派遣公告栏窗口标题匹配模式：OCR 部分匹配（框架对 re.Pattern 走 re.search，兼容尾随标点）。
_DISPATCH_BOARD_TITLE_PATTERN = re.compile("派遣公告栏", re.IGNORECASE)
# 咨询剩余次数计数匹配模式：提取 "X/10" 的分子。分子与分母的 0 均容忍 OCR 误识为 O/o，
# 分母 "10" 的前导 1 也容忍被吞掉（实测 OCR 把 "8/10" 读成 "8/0"、把用尽的 "0/10" 读成 "0/0"）。
_ADVISE_COUNT_PATTERN = re.compile(r"([0-9Oo]+)\s*/\s*1?[0Oo]")
# 咨询对话推进的最大等待秒数：超时说明对话未按预期推进到作答时机，抛异常由 try_step 恢复。
_CONVERSATION_MAX_WAIT = 120
# 单个选项框判定为推进选项前需持续在场的秒数：作答双框可能先后渲染，防止把先出现的框误当推进选项点掉。
_SINGLE_OPTION_CONFIRM = 1.0
# 点击单个推进选项时传给 click_box 的框内相对 X（乘角标宽度）：角标贴在框体左缘不可点，
# 取 10 即点角标右侧的框体，且随模板缩放自适应分辨率。
_SINGLE_OPTION_CLICK_X = 10
# 点击 advise_next 后角色名称未变更的最大重试次数：超限视为无法切换，优雅结束咨询流程。
_ADVISE_NEXT_MAX_RETRY = 5
# 快速咨询按钮点击后区域仍可用的最大重试次数：区域一直高亮说明点击未生效，超限交给调用方切换下一个角色。
_ADVISE_QUICK_MAX_RETRY = 5
# 咨询流程切换角色的上限：超过后强行结束，防止异常界面状态下无限循环。
_ADVISE_MAX_SWITCH = 30
# 计数连续读不出且咨询按钮不可用时，停止换人并保留待核实状态。
_ADVISE_COUNT_UNREADABLE_MAX = 3
# 咨询对话点击空白的相对坐标（屏幕右下中部空白区，不与选项框/图标重叠）。
_CONVERSATION_BLANK_X = 0.7
_CONVERSATION_BLANK_Y = 0.85

# 突发剧情剩余次数「0/5」用尽匹配模式：分子的 0 容忍 OCR 误识为 O/o。
_BF_COUNT_ZERO_PATTERN = re.compile(r"[0Oo]\s*/\s*5")
# 突发剧情任意「X/5」计数匹配模式：识别不到计数文本时打印原文便于定位。
_BF_COUNT_PATTERN = re.compile(r"[0-9Oo]+\s*/\s*5")
# 突发剧情列表展开的最大点击次数：点气泡后仍未高亮视为展开失败，抛异常由 try_step 恢复。
_BF_LIST_OPEN_MAX_ATTEMPTS = 3

# 咨询答案库路径（运行时以仓库根/程序目录为工作目录）。
_ADVISE_DB_PATH = os.path.join("assets", "db", "advise.db")


def _normalize_answer_text(text):  # 答案文本规范化：去除全部标点符号与空白，避免 OCR 噪声导致漏匹配。
    return re.sub(r"[\W_]+", "", text or "")  # \W 为非文字字符（含标点/空白），下划线单独去除。


def _normalize_character_name(name):  # 角色名归一键：去全部非文字字符并统一大小写，用于跨标点比对。
    return re.sub(r"[\W_]+", "", (name or "").strip()).casefold()  # 与 _normalize_answer_text 同源，另加大小写归一。


class OutpostTask(NikkeBaseTask):  # 前哨基地任务：执行派遣公告栏、咨询与突发剧情子流程。

    done_keys = {"bulletin_board": "day", "advise": "day",  # 完成状态：派遣/咨询（日常刷新）。
                 "brief_encounter": "week"}  # 突发剧情（每周刷新次数）。

    def is_completed(self):  # 覆盖父类：只统计用户开启的子流程，开启的均已完成才算完成。
        checks = []  # 收集各开启子流程的完成状态。
        if self.config.get("派遣"):  # 开启派遣才纳入判断。
            checks.append(self.is_done("bulletin_board", "day"))  # 派遣日常完成状态。
        if self.config.get("咨询"):  # 开启咨询才纳入判断。
            checks.append(self.is_done("advise", "day"))  # 咨询日常完成状态。
        if self.config.get("突发剧情"):  # 开启突发剧情才纳入判断。
            checks.append(self.is_done("brief_encounter", "week"))  # 突发剧情周常完成状态。
        return bool(checks) and all(checks)  # 至少开启一个且开启的全部完成才算完成。

    def __init__(self, *args, **kwargs):  # 初始化任务元数据与配置。
        super().__init__(*args, **kwargs)  # 必须先调用父类初始化。
        self.name = "前哨基地"  # 任务显示名称。
        self.description = "执行派遣/咨询/突发剧情任务"  # 任务说明。
        self.default_config.update({  # 子任务专属设置，独立持久化到 configs/。
            "派遣": True,  # 每日派遣与领取。
            "咨询": True,  # 执行每日咨询。
            "突发剧情": False,  # 清理突发剧情。
            "只咨询星标": True,  # 只对星标的妮姬进行咨询。
            "补齐咨询日志": False,  # 角色好感度满时，仍对咨询日志图鉴未满的角色进行咨询。
            "快速咨询": False,  # 用快速咨询代替谈话咨询。
        })
        self.config_description.update({  # 每个配置项的帮助文本。
            "派遣": "每日派遣与领取",
            "咨询": "执行每日咨询",
            "突发剧情": "清理突发剧情",
            "只咨询星标": "只对星标的妮姬进行咨询",
            "补齐咨询日志": "角色好感度满时，仍对咨询日志图鉴未满的角色进行咨询",
            "快速咨询": "使用快速咨询代替谈话咨询",
        })
        self.config_type.update({  # 配置类型与显隐控制：布尔开关联动子配置显隐（参考 ShopTask）。
            "咨询": {  # 布尔开关，启用时才展开咨询配置。
                "sub_configs": {  # 开关联动子配置显隐。
                    True: ["只咨询星标", "补齐咨询日志", "快速咨询"],  # 启用时显示三个咨询选项。
                    False: [],  # 关闭时收起配置。
                },
            },
        })

    # ---- 区域工具 ----

    def _optional_box(self, name):  # 获取 box_ 区域特征，缺失时返回 None（用于可缺失的判态区域）。
        try:  # coco 特征可能缺失。
            return self.get_box_by_name(name)  # 按当前分辨率解析区域框。
        except ValueError:  # 特征缺失视为区域不可用。
            return None  # 返回 None。

    def _box_or_fail(self, name):  # 获取 box_ 区域特征，缺失时抛等待失败异常（由 try_step 捕获恢复）。
        box = self._optional_box(name)  # 解析区域框。
        if box is None:  # 特征缺失。
            raise WaitFailedException(f"缺少区域特征: {name}")  # 抛异常由 try_step 捕获恢复。
        return box  # 返回区域框。

    # ---- run 入口 ----

    def run(self):  # 任务执行入口：统一进入前哨基地，依次执行各子流程，最后统一返回大厅。
        self.log_info("前哨基地任务开始")  # 记录任务开始。
        if not self.config.get("派遣") and not self.config.get("咨询") \
                and not self.config.get("突发剧情"):  # 子流程均未开启。
            self.log_info("派遣/咨询/突发剧情均未开启，跳过")  # 记录跳过原因。
            return  # 结束任务，避免无谓拉起游戏窗口。
        if self.is_completed():  # 开启的子流程均已完成。
            self.log_info("开启的子流程均已完成，跳过")  # 记录跳过原因。
            return  # 结束任务，避免无谓拉起游戏窗口。
        if not self.try_step(self._nav_to_outpost, name="进入前哨基地", raise_on_fail=False):  # 统一入口：确认进入前哨基地界面，失败则中止整个任务。
            self.log_error("未能进入前哨基地界面，中止前哨基地任务")  # 记录中止原因。
            return  # 结束任务。
        self._do_dispatch()  # 执行派遣子流程。
        self._do_brief_encounter()  # 执行突发剧情子流程。
        self._do_advise()  # 执行咨询子流程（放在最后，结束后已自行直接返回大厅）。
        self._exit_to_lobby()  # 派遣/突发剧情收尾仍在前哨基地界面，此处统一返回大厅（基类幂等实现，已在大厅则只确认）。
        self.log_info("前哨基地任务完成")  # 记录任务完成。

    def _nav_to_outpost(self):  # 导航到前哨基地界面（幂等入口闸门，供统一入口与各子流程开头复用）。
        self.ensure_screen("outpost", click_feature="outpost", wait_confirm=10, after_sleep=1)  # 过场动画容忍、弹窗清理与恢复/冷启动分流均在 ensure_screen 内。

    # ---- 派遣子流程 ----

    def _do_dispatch(self):  # 派遣子流程编排：开关/完成判断 + 恢复协议包裹。
        if not self.config.get("派遣"):  # 用户未启用派遣子流程。
            self.log_info("派遣未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("bulletin_board", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日派遣已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if not self.try_step(self._dispatch_flow, name="派遣", raise_on_fail=False):  # 以前哨基地为起点，失败恢复回大厅后重新进入。
            self.log_warning("派遣流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        self.mark_done("bulletin_board", "day")  # 记录本周期已完成。
        self.log_info("派遣任务完成")  # 记录子流程完成。

    def _dispatch_flow(self):  # 派遣整体流程：确保在前哨基地→派遣公告栏→领取/全部派遣→关闭→回前哨基地。
        self._nav_to_outpost()  # 确保处于前哨基地界面（正常已就位；失败恢复回大厅后由此重新进入）。
        self.wait_click_feature("bulletin_board", raise_if_not_found=True, after_sleep=1)  # 点派遣公告栏入口。
        title_box = self._box_or_fail("box_bulletin_board_title")  # 公告栏标题区域。
        self.wait_ocr(box=title_box, match=_DISPATCH_BOARD_TITLE_PATTERN, time_out=10,
                      raise_if_not_found=True)  # OCR 标题确认派遣公告栏窗口已打开。
        claim_box = self._optional_box("box_bulletin_board_claim_feature")  # 领取按钮区域（缺失视为不可用）。
        if claim_box is not None and self.is_feature_enabled(claim_box):  # 领取按钮可用（有可领取的派遣奖励）。
            self.click_box(claim_box, after_sleep=1)  # 点击领取。
            self.dismiss_all_popups(time_out=10)  # 清理领取后弹出的奖励遮罩弹窗。
        send_box = self._optional_box("box_bulletin_board_send_all_feature")  # 全部派遣按钮区域（缺失视为不可用）。
        if send_box is not None and self.is_feature_enabled(send_box):  # 全部派遣按钮可用。
            self.click_box(send_box, after_sleep=1)  # 点击全部派遣。
            self.wait_click_feature("bulletin_board_send_all_confirm", raise_if_not_found=True,
                                    after_sleep=1)  # 点击派遣确认弹窗。
        self.wait_click_feature("bulletin_board_windows_close", raise_if_not_found=False,
                                after_sleep=1)  # 关闭公告栏窗口（未领取/未派遣时窗口仍开着，统一关闭）。
        self.assert_screen("outpost", time_out=10)  # 确认已回到前哨基地界面收尾。

    # ---- 咨询子流程 ----

    def _do_advise(self):  # 咨询子流程编排：开关/完成判断 + 恢复协议包裹。
        if not self.config.get("咨询"):  # 用户未启用咨询子流程。
            self.log_info("咨询未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("advise", "day"):  # 本周期内已完成则直接跳过。
            self.log_info("今日咨询已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        self._advise_pending = False
        if not self.try_step(self._advise_flow, name="咨询", raise_on_fail=False):  # 以前哨基地为起点，失败恢复回大厅后重新进入。
            self.log_warning("咨询流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        if self._advise_pending:
            self._report_result("咨询", "待核实")
            return
        self.mark_done("advise", "day")  # 记录本周期已完成。
        self.log_info("咨询任务完成")  # 记录子流程完成。

    def _enter_advise(self):  # 咨询入口：前哨基地→指挥中心→咨询入口，确认到达[咨询]界面。
        self._nav_to_outpost()  # 确保处于前哨基地界面（正常已就位；失败恢复回大厅后由此重新进入）。
        self.wait_click_feature("command_center", raise_if_not_found=True, after_sleep=1)  # 点指挥中心建筑，弹出入场确认。
        self.transition("command_center", click_feature="command_center_enter", wait_confirm=10,
                        after_sleep=1)  # 点入场并确认进入[指挥中心]界面。
        self.click_box(self._box_or_fail("box_command_center_advise_enter"), after_sleep=1)  # 点咨询入口。
        self.assert_screen("advise", time_out=10)  # 等[咨询]界面。

    def _exit_advise_to_lobby(self):  # 咨询出口：从咨询界面（列表/详情页）直接返回大厅，不再逐级退回前哨基地。
        self._exit_to_lobby()  # 基类幂等实现：查主页按钮（含坐标偏移兜底）点击并确认回到大厅。

    def _advise_flow(self):  # 咨询整体流程：进入咨询界面→逐角色咨询→直接返回大厅。
        self._enter_advise()  # 进入[咨询]界面（前哨基地→指挥中心→咨询入口）。
        count_box = self._optional_box("box_advise_count_feature")  # 咨询次数区域。
        if count_box is None:
            self._advise_pending = True
            self._exit_advise_to_lobby()
            return
        if not self.is_feature_enabled(count_box):
            self.log_info("无剩余咨询次数，咨询流程结束")  # 记录结束原因。
            self._exit_advise_to_lobby()  # 返回大厅。
            return  # 由调用方标记完成。
        self.click_box(self._box_or_fail("box_advise_nikke"), after_sleep=1)  # 点第一个可咨询角色打开详情。
        switches = 0  # 切换角色计数，超限强行结束。
        unreadable = 0
        previous = None
        self.assert_screen("advise_nikke", time_out=10)
        self.sleep(1)
        name = self._read_advise_name()
        while True:
            if self.config.get("只咨询星标"):  # 只咨询星标开关开启时先判星标。
                star_box = self._optional_box("box_advise_nikke_star")  # 星标区域（缺失视为未星标）。
                if star_box is None or not self.is_feature_enabled(star_box):  # 当前角色未星标。
                    self.log_info("当前角色未星标，咨询流程结束")  # 记录结束原因。
                    self._exit_advise_to_lobby()  # 返回大厅。
                    return  # 由调用方标记完成。
            skip = False  # 是否跳过当前角色直接切换下一个。
            if self.find_one("advise_bond_max") is not None:  # 好感度已满。
                if self.config.get("补齐咨询日志"):  # 补齐咨询日志开启时按图鉴进度决定去留。
                    progress_box = self._optional_box("box_advise_collection_progress")  # 图鉴进度区域。
                    if progress_box is not None and self.is_feature_enabled(progress_box):  # 日志图鉴已完成。
                        skip = True  # 跳过该角色，直接切换下一个。
            quick_box = self._optional_box("box_advise_quick_feature") if self.config.get("快速咨询") else None  # 快速咨询按钮区域（开关关闭时不判）。
            quick = quick_box is not None and self.is_feature_enabled(quick_box)  # 快速咨询可用（高亮彩色）。
            advise_box = self._optional_box("box_advise_feature")  # 咨询按钮区域（缺失视为不可用）。
            consultable = advise_box is not None and self.is_feature_enabled(advise_box)  # 按钮灰白 = 当前角色不可咨询。
            if not skip:  # 无需跳过才处理当前角色。
                if quick:  # 快速咨询可用：点它，不进入谈话界面。
                    self._advise_quick(quick_box)  # 点后按区域是否仍可用判断该角色是否咨询完。
                elif consultable:  # 快速咨询不可用而普通咨询可用：降级走原流程。
                    self._advise_once(name, advise_box)  # 执行一次咨询：确认弹窗→对话→答题→跳过→回详情。
            spent = not skip and (quick or consultable)
            count = self._read_advise_count(previous, spent=spent)
            if count is not None or spent:
                previous = count
            if count == 0:  # 咨询次数已用尽（0/10）。
                self.log_info("咨询次数已用尽，咨询流程结束")  # 记录结束原因。
                self._exit_advise_to_lobby()  # 返回大厅。
                return  # 由调用方标记完成。
            if count is None and not (consultable or quick):  # 计数读不出且两种咨询入口均不可用：连续多轮即视为次数已用尽。
                unreadable += 1  # 累计连续轮数。
                if unreadable >= _ADVISE_COUNT_UNREADABLE_MAX:  # 超过上限。
                    self._advise_pending = True
                    self.log_warning("咨询次数连续无法识别且入口不可用，停止咨询")  # 记录结束原因。
                    self._exit_advise_to_lobby()  # 返回大厅。
                    return  # 由调用方标记完成。
            else:  # 任一信号恢复即重新计数。
                unreadable = 0
            switched = self._switch_advise_nikke(name)  # 点击下一个切换角色（以名称变更为准）。
            if not switched:  # 重试用尽仍无法切换。
                self._advise_pending = True
                self.log_warning("无法切换到下一个咨询角色，咨询流程结束")  # 记录结束原因。
                self._exit_advise_to_lobby()  # 返回大厅。
                return  # 由调用方标记完成。
            name = switched
            switches += 1  # 切换计数加一。
            if switches > _ADVISE_MAX_SWITCH:  # 超过切换上限，强行结束防止异常界面无限循环。
                self._advise_pending = True
                self.log_warning(f"切换角色超过 {_ADVISE_MAX_SWITCH} 次，强行结束咨询流程")  # 记录强行结束。
                self._exit_advise_to_lobby()  # 返回大厅。
                return  # 由调用方标记完成。

    def _read_advise_name(self):  # OCR 咨询详情页角色名称区域，返回文本（无识别结果返回空串）。
        box = self._box_or_fail("box_advise_nikke_name")  # 详情页名字条区域（区别于列表页点击槽 box_advise_nikke）。
        texts = self.ocr(box=box)  # 区域内 OCR 获取全部文本框。
        return texts[0].name if texts else ""  # 取第一个文本框作为角色名称。

    def _switch_advise_nikke(self, name):
        next_box = self._box_or_fail("advise_next")
        for _ in range(_ADVISE_NEXT_MAX_RETRY):
            self.click_box(next_box, after_sleep=1)
            if current := self._switched_advise_name(name):
                return current
            self.dismiss_all_popups(wait_for_popup=False, time_out=5)
            if current := self._switched_advise_name(name):
                return current
        return None

    def _switched_advise_name(self, name):
        if not self.wait_screen("advise_nikke", time_out=2):
            return None
        current = self._read_advise_name()
        return current if current and current != name else None

    @staticmethod
    def _advise_digits(image):
        digits = image[:, int(image.shape[1] * 0.55):]
        gray = cv2.cvtColor(digits, cv2.COLOR_BGR2GRAY) if digits.ndim == 3 else digits
        large = cv2.resize(gray, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC)
        binary = cv2.threshold(large, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
        return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)

    def _read_advise_count(self, previous=None, spent=False):
        box = self._optional_box("box_advise_count")
        if box is None:
            return None
        allowed = set(range(11)) if previous is None else {previous, max(0, previous - int(spent))}
        for index, processor in enumerate((lambda img: cv2.resize(img, None, fx=3, fy=3,
                                                                 interpolation=cv2.INTER_CUBIC), self._advise_digits)):
            if index:
                self.next_frame()
            joined = " ".join((item.name or "") for item in self.ocr(box=box, frame_processor=processor))
            raw = joined.upper().replace("O", "0")
            values = {int(n) for n in _ADVISE_COUNT_PATTERN.findall(raw) if len(n) <= 2}
            if not values and index and previous is not None and (m := re.fullmatch(r"\s*(\d{1,2})10\s*", raw)):
                values.add(int(m[1]))
            if len(values) == 1 and values <= allowed:
                return values.pop()
        self.log_warning(f"咨询次数无法核实，最近可信次数 {previous}")
        return None

    def _advise_quick(self, quick_box):  # 快速咨询：点击只弹 toast（不作处理），按区域是否仍可用判断该角色是否咨询完。
        for _ in range(_ADVISE_QUICK_MAX_RETRY):  # 有限重试：区域仍可用说明点击未生效，继续点击。
            self.click_box(quick_box, after_sleep=1)  # 点击快速咨询按钮，不进入谈话界面。
            self.dismiss_all_popups(wait_for_popup=False, time_out=5)  # 好感度等级提升遮罩会压屏并吞掉后续点击，先清掉。
            if not self.is_feature_enabled(quick_box):  # 区域灰白 = 该角色已咨询完。
                return  # 交给调用方切换下一个角色。
        self.log_warning(f"快速咨询区域连续 {_ADVISE_QUICK_MAX_RETRY} 次点击后仍可用，切换下一个角色")  # 记录异常并交给调用方切换。

    def _advise_once(self, name, advise_box):  # 执行一次完整咨询：确认弹窗→对话推进→答题→跳过→回详情。
        self.click_box(advise_box, after_sleep=1)  # 点击咨询按钮。
        self.wait_click_feature("advise_confirm", raise_if_not_found=True, after_sleep=1)  # 等咨询确认弹窗并点击。
        rows = self._query_advise_rows(name)  # 按角色名与语言区域查询咨询选项（无结果时答案走随机兜底）。
        self.assert_screen("conversation", time_out=10)  # 等[谈话]界面出现。
        self._answer_conversation(rows)  # 点击空白推进对话，出现选项框后按爱心/答案匹配点击。
        self.wait_click_feature("conversation_skip", box=self._box_or_fail("box_conversation_icon"),
                                raise_if_not_found=True, after_sleep=1)  # 在对话图标区识别并点击跳过，结束剩余对话。
        self.dismiss_all_popups(wait_for_popup=False, time_out=5)  # 好感度等级提升遮罩（点击进行下一步）会压暗详情页特征并吞掉切换点击，回详情页前先清掉。
        self.assert_screen("advise_nikke", time_out=15)  # 确认回到咨询详情界面。

    def _answer_conversation(self, rows):  # 对话推进循环：点空白直到出现正式回答选项框，再按爱心/答案匹配选择。
        mark_box = self._box_or_fail("box_advise_option_mark")  # 选项框标记区域。
        deadline = time.time() + _CONVERSATION_MAX_WAIT  # 对话推进超时时刻。
        single_since = None  # 单个选项框首次出现的时刻，持续超过确认窗口才判定为推进选项。
        while True:  # 两个选项框同时出现才是作答时机；单个选项框持续在场则是推进选项，点掉才能继续。
            option1 = self.find_one("advise_option1", box=mark_box)  # 选项框 1。
            option2 = self.find_one("advise_option2", box=mark_box)  # 选项框 2。
            now = time.time()
            if option1 is not None and option2 is not None:  # 正式回答选项已出现。
                break  # 进入作答。
            single = option1 if (option1 is not None and option2 is None) else (
                option2 if (option2 is not None and option1 is None) else None)  # 恰好一个：推进选项或双框渲染间隙。
            if single is not None and single_since is not None \
                    and now - single_since >= _SINGLE_OPTION_CONFIRM:  # 单框持续在场超确认窗口。
                self.click_box(single, relative_x=_SINGLE_OPTION_CLICK_X,
                               after_sleep=1)  # 点角标右侧的框体推进对话（角标本体不可点）。
                single_since = None  # 点击后重新观测。
                continue
            if single is None:  # 无框清零重新等。
                single_since = None
            elif single_since is None:  # 单框首次出现才记起点，不重复刷新，确认窗口才能累计。
                single_since = now
            if now > deadline:  # 对话迟迟未推进到作答时机。
                raise WaitFailedException("等待咨询回答选项框超时")  # 抛异常由 try_step 恢复。
            if single is None:  # 无选项框时点空白推进对话。
                self.click_relative(_CONVERSATION_BLANK_X, _CONVERSATION_BLANK_Y,
                                    after_sleep=0.5)  # 点击屏幕右下中部空白推进对话。
            else:  # 单框在场未过确认窗口：静候复检，不点空白以免抖动漏检单框。
                self.sleep(0.5)  # 等单框持续在场通过确认窗口后再点框体推进。
        heart = self.find_one("advise_option_heart", box=mark_box)  # 好感爱心标记（直接标在正确选项上）。
        if heart is not None:  # 爱心可见时直接点击爱心所在选项。
            self.click_box(heart, after_sleep=1)  # 点击爱心。
            return  # 作答完成。
        self._click_matched_answer(rows, option1, option2)  # 无爱心时按数据库答案匹配点击。

    def _click_matched_answer(self, rows, option1, option2):  # OCR 两个选项文本并与数据库答案匹配后点击。
        answer_box = self._box_or_fail("box_advise_option")  # 选项文本 OCR 区域。
        texts = self.ocr(box=answer_box)  # OCR 获取选项文本框。
        candidates = {}  # 规范化文本 -> 文本框（去重，保留首个）。
        for item in texts:  # 逐个规范化选项文本。
            key = _normalize_answer_text(item.name)  # 去除标点符号后的文本。
            if key and key not in candidates:  # 空文本或重复文本跳过。
                candidates[key] = item  # 记录候选。
        if candidates:  # OCR 命中选项文本时按三级策略匹配。
            choice = self._match_good_answer(rows, candidates)  # 精准命中→排除→随机。
        else:  # OCR 未读到选项文本。
            choice = random.choice([option1, option2])  # 随机点一个选项框兜底，避免卡死。
        self.click_box(choice, after_sleep=1)  # 点击选中的答案。

    @staticmethod
    def _match_good_answer(rows, candidates):  # 三级答案匹配：同行精准命中 → bad 排除 → 随机兜底。
        if rows:  # 有查询结果才做匹配。
            bad_set = {_normalize_answer_text(bad) for _, _, bad in rows}  # 全部错误答案（规范化）。
            good_set = {_normalize_answer_text(good) for _, good, _ in rows}  # 全部正确答案（规范化）。
            for _, good, bad in rows:  # 逐行精准命中：同行 good/bad 同时出现在两个选项中即锁定该行。
                good_key = _normalize_answer_text(good)  # 规范化正确答案。
                bad_key = _normalize_answer_text(bad)  # 规范化错误答案。
                if good_key in candidates and bad_key in candidates:  # 两个选项恰为该行的正确/错误答案。
                    return candidates[good_key]  # 点击正确答案。
            for key in candidates:  # 排除法：选项命中任一 bad 即选另一个。
                if key in bad_set:  # 该选项是错误答案。
                    others = [item for k, item in candidates.items() if k != key]  # 其余选项。
                    if len(others) == 1:  # 恰剩一个候选。
                        return others[0]  # 点击另一个。
            for key, box in candidates.items():  # 仍未决策时正向命中 good。
                if key in good_set:  # 该选项是正确答案。
                    return box  # 点击正确答案。
        return random.choice(list(candidates.values()))  # 查询无结果/均未命中：随机二选一。

    # ---- 突发剧情子流程 ----

    def _do_brief_encounter(self):  # 突发剧情子流程编排：开关/完成判断 + 恢复协议包裹。
        if not self.config.get("突发剧情"):  # 用户未启用突发剧情子流程。
            self.log_info("突发剧情未开启，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if self.is_done("brief_encounter", "week"):  # 本周期内已完成则直接跳过。
            self.log_info("本周突发剧情已完成，跳过")  # 记录跳过原因。
            return  # 结束本子流程。
        if not self.try_step(self._brief_encounter_flow, name="突发剧情",
                             raise_on_fail=False):  # 以前哨基地为起点，失败恢复回大厅后重新进入。
            self.log_warning("突发剧情流程多次失败，跳过")  # 记录跳过原因。
            return  # 不标记完成，下次可重试。
        self.mark_done("brief_encounter", "week")  # 记录本周期已完成。
        self.log_info("突发剧情任务完成")  # 记录子流程完成。

    def _brief_encounter_flow(self):  # 突发剧情整体流程：确保在前哨基地→展开列表→逐条清理到次数用尽。
        self._nav_to_outpost()  # 确保处于前哨基地界面（正常已就位；失败恢复回大厅后由此重新进入）。
        while True:  # 每轮先复核剩余次数/列表状态，再清理一条，直到 0/5 或无可触发条目。
            if self._bf_count_zero():  # 0/5：本周已无可触发次数。
                self.log_info("本周突发剧情次数已用尽，突发剧情流程结束")  # 记录结束原因。
                return  # 由调用方标记完成。
            self._ensure_bf_list_open()  # 展开突发剧情列表（未展开则点气泡）。
            if not self._bf_card1_has_text():  # 列表区域无文字：无可触发的突发剧情。
                self.log_info("无可触发的突发剧情，突发剧情流程结束")  # 记录结束原因。
                return  # 由调用方标记完成。
            self._clear_one_bf()  # 清理一条突发剧情后留在前哨基地，循环复核。

    def _bf_count_zero(self):  # OCR 突发剧情剩余次数区域，0/5 视为本周已无可触发次数。
        box = self._optional_box("box_outpost_bf_count")  # 次数区域（缺失视为未用尽，交由流程判定兜底）。
        if box is None:  # 区域缺失。
            return False  # 视为未用尽。
        # 计数是细体小字，小图直读易丢字符，3 倍放大后 OCR（与咨询次数区域同一放大规格）。
        texts = self.ocr(box=box, frame_processor=lambda image: cv2.resize(
            image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))  # 区域内放大后 OCR 获取计数文本。
        joined = " ".join((item.name or "") for item in texts)  # 拼接全部识别文本。
        if not _BF_COUNT_PATTERN.search(joined):  # OCR 未识别到任何 X/5 计数（区域错位或未渲染）。
            self.log_warning(f"突发剧情次数区域未识别到计数文本：raw='{joined}'")  # 打印原文以便定位。
        return bool(_BF_COUNT_ZERO_PATTERN.search(joined))  # 命中 0/5 即已用尽。

    def _ensure_bf_list_open(self):  # 确认突发剧情列表已展开：气泡灰色（未展开）则点击，展开后高亮为蓝。
        box = self._box_or_fail("box_outpost_bf_list")  # 气泡入口区域（蓝/灰两态，色彩丰富度区分）。
        for _ in range(_BF_LIST_OPEN_MAX_ATTEMPTS):  # 有限重试：点击后确认高亮态。
            if self.is_feature_enabled(box):  # 蓝色高亮 = 列表已展开。
                return  # 展开成功。
            self.click_box(box, after_sleep=1)  # 灰色未展开：点气泡展开列表。
        raise WaitFailedException("突发剧情列表未能展开")  # 抛异常由 try_step 捕获恢复。

    def _bf_card1_has_text(self):  # OCR 第一行卡片区域是否含文字：无文字即无可触发的突发剧情。
        box = self._box_or_fail("box_outpost_bf_card1")  # 第一行卡片区域。
        return any((item.name or "").strip() for item in self.ocr(box=box))  # 任一文本框非空即有可触发条目。

    def _clear_one_bf(self):  # 清理一条突发剧情：卡片→建筑弹窗→确认→对话跳过→领奖→关闭回前哨基地。
        self.click_box(self._box_or_fail("box_outpost_bf_card1"), after_sleep=1)  # 点第一行卡片弹出去往建筑的窗口。
        self._wait_bf_close_button()  # 等待建筑弹窗就位（关闭按钮按建筑分两种变体，识别其一即弹窗已就位）。
        self.click_box(self._box_or_fail("box_outpost_bf_entry"), after_sleep=1)  # 点弹窗进入按钮。
        self.wait_click_feature("outpost_bf_confirm", raise_if_not_found=True,
                                after_sleep=1)  # 点击确认进入弹窗，进入剧情对话。
        self.assert_screen("conversation", time_out=10)  # 等[谈话]界面。
        self.wait_click_feature("conversation_skip", box=self._box_or_fail("box_conversation_icon"),
                                raise_if_not_found=True, after_sleep=3)  # 在对话图标区识别并点击跳过，结束全部对话。
        self.dismiss_all_popups(time_out=5)  # 清理剧情奖励弹窗。
        self.click_box(self._wait_bf_close_button(), after_sleep=1)  # 点击建筑页关闭按钮，回前哨基地。

    def _wait_bf_close_button(self):  # 等待建筑弹窗/页的关闭按钮（指挥中心与其他建筑两种变体），返回命中框。
        return self.wait_until(  # 条件命中任一关闭按钮即返回其框。
            lambda: self.find_one("command_center_close") or self.find_one("outpost_bf_building_close"),
            time_out=10, raise_if_not_found=True)  # 超时抛 WaitFailedException，由 try_step 捕获恢复。

    # ---- 咨询数据库 ----

    def _query_advise_rows(self, name):  # 按语言区域与角色名称查询咨询答案；失败/无结果返回空列表。
        locale = self._advise_locale()  # 运行时语言映射为库内 locale 代码。
        key = _normalize_character_name(name)  # 角色名归一键（忽略标点与大小写）。
        if not locale or not key:  # 语言不支持或名称为空时无法查询。
            return []  # 答案走随机兜底。
        if not os.path.exists(_ADVISE_DB_PATH):  # 数据库缺失（未随包分发）。
            self.log_warning(f"咨询数据库不存在: {_ADVISE_DB_PATH}")  # 记录缺失。
            return []  # 答案走随机兜底。
        try:  # 数据库异常不中断咨询流程。
            db_uri = Path(_ADVISE_DB_PATH).absolute().as_uri()  # 转义目录名中的 # 和 % 等 URI 保留字符。
            con = sqlite3.connect(f"{db_uri}?mode=ro", uri=True)  # 只读查询咨询库。
            try:
                names = [r[0] for r in con.execute(  # 该语言全部角色名（约 164 行，开销可忽略）。
                    "SELECT DISTINCT character_name FROM advise WHERE locale = ?",
                    (locale,))]  # 只取名字列，不拉正文。
                matched = [n for n in names if _normalize_character_name(n) == key]  # 归一后精确比对。
                if len(matched) != 1:  # 无匹配或歧义都不猜，交由随机兜底。
                    if len(matched) > 1:  # 歧义属数据问题，留痕便于定位。
                        self.log_warning(f"咨询角色名 {name!r} 命中多个角色 {matched}，已跳过")
                    return []  # 答案走随机兜底。
                rows = con.execute(  # 归一后唯一，可安全等值匹配。
                    "SELECT prompt, good, bad FROM advise WHERE locale = ? AND character_name = ?",
                    (locale, matched[0])).fetchall()  # 返回该角色全部咨询条目。
                # 留痕 OCR 原名与命中角色名：OCR 只读到名字前半段时会命中原角色（前缀串角色），
                # 名字本身无法判定，只能靠此日志实机排查。
                self.log_debug(f"咨询角色名 {name!r} 命中 {matched[0]!r}，{len(rows)} 条")
                return rows  # 返回查询结果。
            finally:
                con.close()  # 用完即关，避免占用句柄。
        except sqlite3.Error as e:  # 查询异常。
            self.log_warning(f"咨询数据库查询失败: {e}")  # 记录异常。
            return []  # 答案走随机兜底。

    def _advise_locale(self):  # 运行时语言配置映射为咨询库 locale 代码（en/ja/zh_CN/zh_TW），不支持返回空串。
        locale = getattr(self.executor, "locale", None)  # 读取执行器语言配置。
        name = locale.name() if locale is not None and hasattr(locale, "name") else str(locale or "")  # LocaleName 兼容。
        name = name.replace("-", "_")  # 统一分隔符。
        if name.startswith("zh"):  # 中文区：繁体变体归 zh_TW，其余归 zh_CN。
            return "zh_TW" if name.startswith(("zh_TW", "zh_HK", "zh_MO")) else "zh_CN"  # 返回映射结果。
        if name.startswith("en"):  # 英语变体归 en。
            return "en"  # 返回映射结果。
        if name.startswith("ja"):  # 日语变体归 ja。
            return "ja"  # 返回映射结果。
        return ""  # 其它语言库中无数据，答案走随机兜底。
