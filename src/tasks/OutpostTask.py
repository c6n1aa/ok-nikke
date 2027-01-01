import os
import random
import re
import sqlite3
import time
from pathlib import Path

import cv2
from ok.task.exceptions import WaitFailedException

from src.tasks.NikkeBaseTask import NikkeBaseTask

_DISPATCH_BOARD_TITLE_PATTERN = re.compile("派遣公告栏", re.IGNORECASE)
_ADVISE_COUNT_PATTERN = re.compile(r"([0-9Oo]+)\s*/\s*1?[0Oo]")
_CONVERSATION_MAX_WAIT = 120
_SINGLE_OPTION_CONFIRM = 1.0
_SINGLE_OPTION_CLICK_X = 10
_ADVISE_NEXT_MAX_RETRY = 5
_ADVISE_QUICK_MAX_RETRY = 5
_ADVISE_MAX_SWITCH = 30
_ADVISE_COUNT_UNREADABLE_MAX = 3
_CONVERSATION_BLANK_X = 0.7
_CONVERSATION_BLANK_Y = 0.85

_BF_COUNT_ZERO_PATTERN = re.compile(r"[0Oo]\s*/\s*5")
_BF_COUNT_PATTERN = re.compile(r"[0-9Oo]+\s*/\s*5")
_BF_LIST_OPEN_MAX_ATTEMPTS = 3

_ADVISE_DB_PATH = os.path.join("assets", "db", "advise.db")


def _normalize_answer_text(text):
    return re.sub(r"[\W_]+", "", text or "")


def _normalize_character_name(name):
    parts = [_normalize_answer_text(part) for part in re.split(r"[:：]", name or "")]
    return "".join(parts).casefold() if all(parts) else ""


class OutpostTask(NikkeBaseTask):
    done_keys = {"bulletin_board": "day", "advise": "day",
                 "brief_encounter": "week"}

    def is_completed(self):
        checks = []
        if self.config.get("派遣"):
            checks.append(self.is_done("bulletin_board", "day"))
        if self.config.get("咨询"):
            checks.append(self.is_done("advise", "day"))
        if self.config.get("突发剧情"):
            checks.append(self.is_done("brief_encounter", "week"))
        return bool(checks) and all(checks)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "前哨基地"
        self.description = "执行派遣/咨询/突发剧情任务"
        self.default_config.update({
            "派遣": True,
            "咨询": True,
            "突发剧情": False,
            "只咨询星标": True,
            "补齐咨询日志": False,
            "快速咨询": False,
        })
        self.config_description.update({
            "派遣": "每日派遣与领取",
            "咨询": "执行每日咨询",
            "突发剧情": "清理突发剧情",
            "只咨询星标": "只对星标的妮姬进行咨询",
            "补齐咨询日志": "角色好感度满时，仍对咨询日志图鉴未满的角色进行咨询",
            "快速咨询": "使用快速咨询代替谈话咨询",
        })
        self.config_type.update({
            "咨询": {
                "sub_configs": {
                    True: ["只咨询星标", "补齐咨询日志", "快速咨询"],
                    False: [],
                },
            },
        })

    def _optional_box(self, name):
        try:
            return self.get_box_by_name(name)
        except ValueError:
            return None

    def _box_or_fail(self, name):
        box = self._optional_box(name)
        if box is None:
            raise WaitFailedException(f"缺少区域特征: {name}")
        return box

    def run(self):
        self.log_info("前哨基地任务开始")
        if not self.config.get("派遣") and not self.config.get("咨询") \
                and not self.config.get("突发剧情"):
            self.log_info("派遣/咨询/突发剧情均未开启，跳过")
            return
        if self.is_completed():
            self.log_info("开启的子流程均已完成，跳过")
            return
        if not self.try_step(self._nav_to_outpost, name="进入前哨基地", raise_on_fail=False):
            self.log_error("未能进入前哨基地界面，中止前哨基地任务")
            return
        self._do_dispatch()
        self._do_brief_encounter()
        self._do_advise()
        self._exit_to_lobby()
        self.log_info("前哨基地任务完成")

    def _nav_to_outpost(self):
        self.ensure_screen("outpost", click_feature="outpost", wait_confirm=10, after_sleep=1)

    def _do_dispatch(self):
        if not self.config.get("派遣"):
            self.log_info("派遣未开启，跳过")
            return
        if self.is_done("bulletin_board", "day"):
            self.log_info("今日派遣已完成，跳过")
            return
        if not self.try_step(self._dispatch_flow, name="派遣", raise_on_fail=False):
            self.log_warning("派遣流程多次失败，跳过")
            return
        self.mark_done("bulletin_board", "day")
        self.log_info("派遣任务完成")

    def _other_claim_all_panel_present(self):
        return bool(self.ocr(box="box_bulletin_board_title", match=_DISPATCH_BOARD_TITLE_PATTERN))

    def _dispatch_flow(self):
        self._nav_to_outpost()
        self.wait_click_feature("bulletin_board", raise_if_not_found=True, after_sleep=1)
        title_box = self._box_or_fail("box_bulletin_board_title")
        self.wait_ocr(box=title_box, match=_DISPATCH_BOARD_TITLE_PATTERN, time_out=10,
                      raise_if_not_found=True)
        claim_box = self._box_or_fail("box_bulletin_board_claim_feature")
        if self.is_feature_enabled(claim_box):
            self.click_box(claim_box, after_sleep=1)
            if not self.dismiss_all_popups(time_out=10):
                raise WaitFailedException("派遣奖励弹窗未关闭")
            self.wait_ocr(box=title_box, match=_DISPATCH_BOARD_TITLE_PATTERN, time_out=5,
                          raise_if_not_found=True)
            if self.is_feature_enabled(claim_box):
                raise WaitFailedException("派遣奖励仍可领取")
        send_box = self._box_or_fail("box_bulletin_board_send_all_feature")
        if self.is_feature_enabled(send_box):
            self.click_box(send_box, after_sleep=1)
            self.wait_click_feature("bulletin_board_send_all_confirm", raise_if_not_found=True,
                                    after_sleep=1)
            self.wait_ocr(box=title_box, match=_DISPATCH_BOARD_TITLE_PATTERN, time_out=5,
                          raise_if_not_found=True)
            if self.is_feature_enabled(send_box):
                raise WaitFailedException("确认后仍可全部派遣")
        self.wait_click_feature("bulletin_board_windows_close", raise_if_not_found=True,
                                after_sleep=1)
        self.assert_screen("outpost", time_out=10)

    def _do_advise(self):
        if not self.config.get("咨询"):
            self.log_info("咨询未开启，跳过")
            return
        if self.is_done("advise", "day"):
            self.log_info("今日咨询已完成，跳过")
            return
        self._advise_pending = False
        if not self.try_step(self._advise_flow, name="咨询", raise_on_fail=False):
            self.log_warning("咨询流程多次失败，跳过")
            return
        if self._advise_pending:
            self._report_result("咨询", "未完成")
            return
        self.mark_done("advise", "day")
        self.log_info("咨询任务完成")

    def _enter_advise(self):
        self._nav_to_outpost()
        self.wait_click_feature("command_center", raise_if_not_found=True, after_sleep=1)
        self.transition("command_center", click_feature="command_center_enter", wait_confirm=10,
                        after_sleep=1)
        self.click_box(self._box_or_fail("box_command_center_advise_enter"), after_sleep=1)
        self.assert_screen("advise", time_out=10)

    def _exit_advise_to_lobby(self):
        self._exit_to_lobby()

    def _advise_flow(self):
        self._enter_advise()
        count_box = self._optional_box("box_advise_count_feature")
        if count_box is None:
            self._advise_pending = True
            self._exit_advise_to_lobby()
            return
        if not self.is_feature_enabled(count_box):
            self.log_info("无剩余咨询次数，咨询流程结束")
            self._exit_advise_to_lobby()
            return
        self.click_box(self._box_or_fail("box_advise_nikke"), after_sleep=1)
        switches = 0
        unreadable = 0
        previous = None
        self.assert_screen("advise_nikke", time_out=10)
        self.sleep(1)
        name = self._read_advise_name()
        while True:
            if self.config.get("只咨询星标"):
                star_box = self._optional_box("box_advise_nikke_star")
                if star_box is None or not self.is_feature_enabled(star_box):
                    self.log_info("当前角色未星标，咨询流程结束")
                    self._exit_advise_to_lobby()
                    return
            skip = False
            if self.find_one("advise_bond_max") is not None:
                if self.config.get("补齐咨询日志"):
                    progress_box = self._optional_box("box_advise_collection_progress")
                    if progress_box is not None and self.is_feature_enabled(progress_box):
                        skip = True
            quick_box = self._optional_box("box_advise_quick_feature") if self.config.get("快速咨询") else None
            quick = quick_box is not None and self.is_feature_enabled(quick_box)
            advise_box = self._optional_box("box_advise_feature")
            consultable = advise_box is not None and self.is_feature_enabled(advise_box)
            if not skip:
                if quick:
                    self._advise_quick(quick_box)
                elif consultable:
                    self._advise_once(name, advise_box)
            spent = not skip and (quick or consultable)
            count = self._read_advise_count(previous, spent=spent)
            if count is not None or spent:
                previous = count
            if count == 0:
                self.log_info("咨询次数已用尽，咨询流程结束")
                self._exit_advise_to_lobby()
                return
            if count is None and not (consultable or quick):
                unreadable += 1
                if unreadable >= _ADVISE_COUNT_UNREADABLE_MAX:
                    self._advise_pending = True
                    self.log_warning("咨询次数连续无法识别且入口不可用，停止咨询")
                    self._exit_advise_to_lobby()
                    return
            else:
                unreadable = 0
            switched = self._switch_advise_nikke(name)
            if not switched:
                self._advise_pending = True
                self.log_warning("无法切换到下一个咨询角色，咨询流程结束")
                self._exit_advise_to_lobby()
                return
            name = switched
            switches += 1
            if switches > _ADVISE_MAX_SWITCH:
                self._advise_pending = True
                self.log_warning(f"切换角色超过 {_ADVISE_MAX_SWITCH} 次，强行结束咨询流程")
                self._exit_advise_to_lobby()
                return

    def _read_advise_name(self):
        box = self._box_or_fail("box_advise_nikke_name")
        texts = sorted(self.ocr(box=box) or [], key=lambda item: item.x)
        return "".join(item.name.strip() for item in texts if item.name)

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
        key = _normalize_character_name(current)
        return current if key and key != _normalize_character_name(name) else None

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

    def _advise_quick(self, quick_box):
        for _ in range(_ADVISE_QUICK_MAX_RETRY):
            self.click_box(quick_box, after_sleep=1)
            self.dismiss_all_popups(wait_for_popup=False, time_out=5)
            if not self.is_feature_enabled(quick_box):
                return
        self.log_warning(f"快速咨询区域连续 {_ADVISE_QUICK_MAX_RETRY} 次点击后仍可用，切换下一个角色")

    def _advise_once(self, name, advise_box):
        self.click_box(advise_box, after_sleep=1)
        self.wait_click_feature("advise_confirm", raise_if_not_found=True, after_sleep=1)
        rows = self._query_advise_rows(name)
        self.assert_screen("conversation", time_out=10)
        self._answer_conversation(rows)
        self.wait_click_feature("conversation_skip", box=self._box_or_fail("box_conversation_icon"),
                                raise_if_not_found=True, after_sleep=1)
        self.dismiss_all_popups(wait_for_popup=False, time_out=5)
        self.assert_screen("advise_nikke", time_out=15)

    def _answer_conversation(self, rows):
        mark_box = self._box_or_fail("box_advise_option_mark")
        deadline = time.time() + _CONVERSATION_MAX_WAIT
        single_since = None
        while True:
            option1 = self.find_one("advise_option1", box=mark_box)
            option2 = self.find_one("advise_option2", box=mark_box)
            now = time.time()
            if option1 is not None and option2 is not None:
                break
            single = option1 if (option1 is not None and option2 is None) else (
                option2 if (option2 is not None and option1 is None) else None)
            if single is not None and single_since is not None \
                    and now - single_since >= _SINGLE_OPTION_CONFIRM:
                self.click_box(single, relative_x=_SINGLE_OPTION_CLICK_X,
                               after_sleep=1)
                single_since = None
                continue
            if single is None:
                single_since = None
            elif single_since is None:
                single_since = now
            if now > deadline:
                raise WaitFailedException("等待咨询回答选项框超时")
            if single is None:
                self.click_relative(_CONVERSATION_BLANK_X, _CONVERSATION_BLANK_Y,
                                    after_sleep=0.5)
            else:
                self.sleep(0.5)
        heart = self.find_one("advise_option_heart", box=mark_box)
        if heart is not None:
            self.click_box(heart, after_sleep=1)
            return
        self._click_matched_answer(rows, option1, option2)

    def _click_matched_answer(self, rows, option1, option2):
        answer_box = self._box_or_fail("box_advise_option")
        texts = self.ocr(box=answer_box)
        candidates = {}
        for item in texts:
            key = _normalize_answer_text(item.name)
            if key and key not in candidates:
                candidates[key] = item
        if candidates:
            choice = self._match_good_answer(rows, candidates)
        else:
            choice = random.choice([option1, option2])
        self.click_box(choice, after_sleep=1)

    @staticmethod
    def _match_good_answer(rows, candidates):
        if rows:
            bad_set = {_normalize_answer_text(bad) for _, _, bad in rows}
            good_set = {_normalize_answer_text(good) for _, good, _ in rows}
            for _, good, bad in rows:
                good_key = _normalize_answer_text(good)
                bad_key = _normalize_answer_text(bad)
                if good_key in candidates and bad_key in candidates:
                    return candidates[good_key]
            for key in candidates:
                if key in bad_set:
                    others = [item for k, item in candidates.items() if k != key]
                    if len(others) == 1:
                        return others[0]
            for key, box in candidates.items():
                if key in good_set:
                    return box
        return random.choice(list(candidates.values()))

    def _do_brief_encounter(self):
        if not self.config.get("突发剧情"):
            self.log_info("突发剧情未开启，跳过")
            return
        if self.is_done("brief_encounter", "week"):
            self.log_info("本周突发剧情已完成，跳过")
            return
        if not self.try_step(self._brief_encounter_flow, name="突发剧情",
                             raise_on_fail=False):
            self.log_warning("突发剧情流程多次失败，跳过")
            return
        self.mark_done("brief_encounter", "week")
        self.log_info("突发剧情任务完成")

    def _brief_encounter_flow(self):
        self._nav_to_outpost()
        while True:
            if self._bf_count_zero():
                self.log_info("本周突发剧情次数已用尽，突发剧情流程结束")
                return
            self._ensure_bf_list_open()
            if not self._bf_card1_has_text():
                self.log_info("无可触发的突发剧情，突发剧情流程结束")
                return
            self._clear_one_bf()

    def _bf_count_zero(self):
        box = self._optional_box("box_outpost_bf_count")
        if box is None:
            return False
        texts = self.ocr(box=box, frame_processor=lambda image: cv2.resize(
            image, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC))
        joined = " ".join((item.name or "") for item in texts)
        if not _BF_COUNT_PATTERN.search(joined):
            self.log_warning(f"突发剧情次数区域未识别到计数文本：raw='{joined}'")
        return bool(_BF_COUNT_ZERO_PATTERN.search(joined))

    def _ensure_bf_list_open(self):
        box = self._box_or_fail("box_outpost_bf_list")
        for _ in range(_BF_LIST_OPEN_MAX_ATTEMPTS):
            if self.is_feature_enabled(box):
                return
            self.click_box(box, after_sleep=1)
        raise WaitFailedException("突发剧情列表未能展开")

    def _bf_card1_has_text(self):
        box = self._box_or_fail("box_outpost_bf_card1")
        return any((item.name or "").strip() for item in self.ocr(box=box))

    def _clear_one_bf(self):
        self.click_box(self._box_or_fail("box_outpost_bf_card1"), after_sleep=1)
        self._wait_bf_close_button()
        self.click_box(self._box_or_fail("box_outpost_bf_entry"), after_sleep=1)
        self.wait_click_feature("outpost_bf_confirm", raise_if_not_found=True,
                                after_sleep=1)
        self.assert_screen("conversation", time_out=10)
        self.wait_click_feature("conversation_skip", box=self._box_or_fail("box_conversation_icon"),
                                raise_if_not_found=True, after_sleep=3)
        self.dismiss_all_popups(time_out=5)
        self.click_box(self._wait_bf_close_button(), after_sleep=1)

    def _wait_bf_close_button(self):
        return self.wait_until(
            lambda: self.find_one("command_center_close") or self.find_one("outpost_bf_building_close"),
            time_out=10, raise_if_not_found=True)

    def _query_advise_rows(self, name):
        locale = self._advise_locale()
        key = _normalize_character_name(name)
        if not locale or not key:
            return []
        if not os.path.exists(_ADVISE_DB_PATH):
            self.log_warning(f"咨询数据库不存在: {_ADVISE_DB_PATH}")
            return []
        try:
            db_uri = Path(_ADVISE_DB_PATH).absolute().as_uri()
            con = sqlite3.connect(f"{db_uri}?mode=ro", uri=True)
            try:
                names = [r[0] for r in con.execute(
                    "SELECT DISTINCT character_name FROM advise WHERE locale = ?",
                    (locale,))]
                matched = [n for n in names if _normalize_character_name(n) == key]
                if len(matched) != 1:
                    if len(matched) > 1:
                        self.log_warning(f"咨询角色名 {name!r} 命中多个角色 {matched}，已跳过")
                    return []
                rows = con.execute(
                    "SELECT prompt, good, bad FROM advise WHERE locale = ? AND character_name = ?",
                    (locale, matched[0])).fetchall()
                self.log_debug(f"咨询角色名 {name!r} 命中 {matched[0]!r}，{len(rows)} 条")
                return rows
            finally:
                con.close()
        except sqlite3.Error as e:
            self.log_warning(f"咨询数据库查询失败: {e}")
            return []

    def _advise_locale(self):
        locale = getattr(self.executor, "locale", None)
        name = locale.name() if locale is not None and hasattr(locale, "name") else str(locale or "")
        name = name.replace("-", "_")
        if name.startswith("zh"):
            return "zh_TW" if name.startswith(("zh_TW", "zh_HK", "zh_MO")) else "zh_CN"
        if name.startswith("en"):
            return "en"
        if name.startswith("ja"):
            return "ja"
        return ""
