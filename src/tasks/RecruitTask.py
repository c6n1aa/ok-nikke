import re
import time

from ok.task.exceptions import WaitFailedException

from src.tasks.NikkeBaseTask import NikkeBaseTask

_CONFIRM_PATTERN = re.compile(r"确认", re.IGNORECASE)

_MAX_RECRUIT_PAGES = 6

_FREE_RECRUIT_PATTERN = re.compile("免费", re.IGNORECASE)

_MAX_FREE_RECRUIT_TIMES = 5


class RecruitTask(NikkeBaseTask):
    done_keys = {"recruit": "day"}
    _free_recruit_count = 0

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "招募"
        self.description = "活动免费招募/友情点招募/普通招募"
        self.default_config.update({
            "活动免费招募": True,
            "友情点招募": True,
            "折扣普通招募": False,
        })
        self.config_description.update({
            "活动免费招募": "使用每日1次的活动免费招募",
            "友情点招募": "使用10友情点进行招募",
            "折扣普通招募": "使用150钻进行每日折扣招募",
        })

    def _enabled_steps(self):
        steps = {
            "友情点招募": self._do_social_point_recruit,
            "折扣普通招募": self._do_ordinary_recruit,
            "活动免费招募": self._do_free_recruit,
        }
        return {key: action for key, action in steps.items() if self.config.get(key)}

    def is_completed(self):
        return bool(self._enabled_steps()) and self.is_done("recruit")

    def run(self):
        self.log_info("招募任务开始。")
        self._pending_recruit = ""
        self._free_recruit_count = 0
        steps = self._enabled_steps()
        if not steps or self.is_done("recruit"):
            self.log_info("今日招募已完成，跳过。" if steps else "招募无启用项目，跳过。")
            if not self.is_screen("lobby"):
                self.ensure_screen("lobby", raise_on_fail=False)
            return
        if not self.ensure_screen("lobby", raise_on_fail=False):
            self._report_result("招募", "执行失败")
            self.log_error("未能进入游戏大厅，中止招募任务。")
            return
        success = self.try_step(lambda: self._do_recruit(steps), name="招募", raise_on_fail=False)
        if self._pending_recruit:
            self.log_warning(f"{self._pending_recruit}已尝试提交，结果未确认，本轮已停止招募。")
            self._report_result("招募", "未完成")
            return
        if not success:
            self.log_warning("招募流程多次失败，跳过。")
            return
        self.mark_done("recruit", "day")
        self.log_info("招募任务完成。")

    def _do_recruit(self, steps):
        if self._pending_recruit or not steps:
            return
        self.transition("recruit_page", click_feature="gacha", wait_confirm=10, after_sleep=1)
        for label, action in list(steps.items()):
            if self.config.get(label):
                action()
            del steps[label]
        self.wait_click_feature("lobby", time_out=10, raise_if_not_found=True, after_sleep=1)
        if not self.wait_for_lobby(time_out=10, raise_if_not_found=False):
            raise WaitFailedException("招募后未能返回大厅")

    def _do_free_recruit(self):
        for index in range(self._free_recruit_count + 1, _MAX_FREE_RECRUIT_TIMES + 1):
            target = self._find_free_recruit_entry()
            if target is None:
                self.log_info("未找到活动免费招募入口，结束活动免费招募。")
                return
            self.log_info(f"活动免费招募第 {index}/{_MAX_FREE_RECRUIT_TIMES} 次。")
            self._submit_recruit("活动免费招募", target, after_sleep=3)
            self._free_recruit_count = index
        self.log_info(f"活动免费招募已达上限 {_MAX_FREE_RECRUIT_TIMES} 次，结束。")

    def _find_free_recruit_entry(self):
        try:
            text_box = self.get_box_by_name("box_free_recruit_text")
        except ValueError:
            raise WaitFailedException("box_free_recruit_text 特征缺失") from None
        if text_box is None:
            raise WaitFailedException("box_free_recruit_text 区域无效")
        for page in range(1, _MAX_RECRUIT_PAGES + 1):
            if self.wait_ocr(box=text_box, match=_FREE_RECRUIT_PATTERN, time_out=3, raise_if_not_found=False):
                return text_box
            if page == _MAX_RECRUIT_PAGES or not self.wait_click_feature(
                    "recruit_next_page", time_out=3, raise_if_not_found=False, after_sleep=3):
                break
        self.log_warning("翻遍招募页签未找到活动免费招募入口")
        return None

    def _find_recruit_entry(self, feature_name):
        for page in range(1, _MAX_RECRUIT_PAGES + 1):
            found = self.find_one(feature_name)
            if found is not None:
                return found
            if page == _MAX_RECRUIT_PAGES or not self.wait_click_feature(
                    "recruit_next_page", time_out=3, raise_if_not_found=False, after_sleep=3):
                break
        self.log_warning(f"翻遍招募页签未找到入口：{feature_name}")
        return None

    def _do_social_point_recruit(self):
        target = self._find_recruit_entry("recruit_social_point_single")
        if target is None:
            raise WaitFailedException("未找到友情点招募入口")
        self._submit_recruit("友情点招募", target, after_sleep=3)

    def _do_ordinary_recruit(self):
        target = self._find_recruit_entry("recruit_ordinary_150")
        if target is None:
            raise WaitFailedException("未找到折扣普通招募入口")
        self.click_box(target, after_sleep=3)
        confirm = self.wait_feature("recruit_ordinary_confirm", time_out=10, raise_if_not_found=True)
        if not confirm:
            raise WaitFailedException("未找到折扣普通招募确认按钮")
        self._submit_recruit("折扣普通招募", confirm, after_sleep=1)

    def _submit_recruit(self, label, target, after_sleep):
        # 点击可能已生效，保留待确认状态以阻止 try_step 重复招募。
        self._pending_recruit = label
        self.click_box(target, after_sleep=after_sleep)
        self.wait_click_feature("recruit_skip", time_out=15, raise_if_not_found=True, after_sleep=1)
        self._click_recruit_result()
        self._pending_recruit = ""

    def _click_recruit_result(self, time_out=15, interval=0.5):
        try:
            result_box = self.get_box_by_name("box_recruit_result")
        except ValueError:
            raise WaitFailedException("box_recruit_result 特征缺失") from None
        if result_box is None:
            raise WaitFailedException("box_recruit_result 区域无效")
        deadline = time.time() + time_out
        retried = False
        while time.time() < deadline:
            self.next_frame()
            matches = self.ocr(box=result_box, match=_CONFIRM_PATTERN)
            if matches:
                self.click_box(matches[0], after_sleep=1)
                return
            self.sleep(interval)
            if not retried:
                self.log_warning("招募结果区域未识别到「确认」，点击结果区后重试。")
                self.click_box(result_box, after_sleep=interval)
                self.next_frame()
                retried = True
        raise WaitFailedException("招募结果「确认」按钮等待超时")
