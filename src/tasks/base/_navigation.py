import re
import time
from collections.abc import Callable
from typing import Any

from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException, WaitFailedException

from src.screens import (
    LOGIN_PAGE_PATTERN,
)


class NavigationMixin:
    _BACK_TEXT = re.compile("返回")

    def wait_for_lobby(self, time_out=120, raise_if_not_found=True):
        self.bring_game_to_front()
        return self.wait_feature("ark", time_out=time_out, raise_if_not_found=raise_if_not_found)

    def _find_home_button(self):
        home = self.find_one("common_home")
        if home is not None:
            return home
        return self.find_one("common_home",
                             box=self.box_of_screen(0, 0.8, 0.25, 1))

    def _find_back_button(self):
        back = self.find_one("common_back")
        if back is not None:
            return back
        bottom_left = self.box_of_screen(0, 0.8, 0.25, 1)
        back = self.find_one("common_back", box=bottom_left)
        if back is not None:
            return back
        texts = self.ocr(box=bottom_left, match=self._BACK_TEXT)
        return texts[0] if texts else None

    def _exit_to_lobby(self):
        for attempt in range(2):
            home = self._find_home_button()
            if home is not None:
                self.click_box(home, after_sleep=1)
            if self.wait_for_lobby(time_out=10, raise_if_not_found=False):
                return
            if attempt == 0:
                self.log_warning("返回大厅未确认，清理弹窗后重试")
                self.dismiss_all_popups(wait_for_popup=False, time_out=5)
        self.log_warning("返回大厅两轮仍未确认，交由上层恢复兜底")

    def _click_enter_game(self):
        try:
            enter_box = self.get_box_by_name("box_enter_game")
        except ValueError:
            return False
        if enter_box is None:
            return False
        matches = self.ocr(box=enter_box, match=LOGIN_PAGE_PATTERN)
        if not matches:
            return False
        self.click_box(matches[0], after_sleep=1)
        self.log_info("已点击 TOUCH TO CONTINUE 进入游戏。")
        return True

    def wait_until_lobby_after_start(self, time_out=180):
        if self.is_screen("lobby"):
            self.log_info("已在大厅，跳过游戏启动流程。")
            return True
        self.log_info("游戏尚未进入大厅，开始等待加载完成。")
        deadline = time.time() + time_out
        while time.time() < deadline:
            self.next_frame()
            if self.is_screen("lobby"):
                self.sleep(1)
                self.dismiss_all_popups(clear_condition=lambda: self.is_screen("lobby"), time_out=10)
                self.log_info("已进入游戏大厅。")
                return True
            self.dismiss_all_popups(wait_for_popup=False, time_out=10)
            self._click_enter_game()
            self.sleep(1)
        self.save_failure_screenshot("wait_until_lobby_after_start")
        self.log_warning(f"等待进入游戏大厅超时（{time_out}秒）。")
        return False

    def _back_through_screens(self, *screens: str) -> None:
        for screen in screens:
            self.wait_click_feature("common_back", raise_if_not_found=True, after_sleep=1)
            self.assert_screen(screen)

    def transition(self, to_screen: str, click_feature: str | None = None,
                   box: Box | str | None = None, click: Callable[[], Any] | None = None,
                   time_out: float = 10, wait_confirm: float = 3, retry_click: int = 2,
                   after_sleep: float = 1) -> bool:
        """入口查找、点击和到达确认共用 time_out，未确认时可能重复点击。"""
        if click is None and click_feature is None and box is None:
            raise ValueError("transition 需要提供 click_feature/box/click 之一")

        deadline = time.monotonic() + time_out
        fixed_delay = max(0, after_sleep) if click is None else 0
        for attempt in range(1 + max(0, retry_click)):
            click_budget = deadline - time.monotonic() - fixed_delay
            if click_budget <= 0 or wait_confirm <= 0:
                break
            if click is not None:
                click()
            elif click_feature is not None:
                self.wait_click_feature(click_feature, time_out=click_budget,
                                        raise_if_not_found=True, after_sleep=after_sleep)
            else:
                self.click_box(box, after_sleep=after_sleep)

            confirm_budget = min(wait_confirm, deadline - time.monotonic())
            if confirm_budget <= 0:
                break
            if self.wait_screen(to_screen, time_out=confirm_budget):
                return True
            self.log_info(f"transition: {to_screen} 未确认（第 {attempt + 1} 次尝试）。")
        self.save_failure_screenshot(to_screen)
        current = self.current_screen()
        self.log_warning(f"界面转换失败: 目标 {to_screen}，当前 {current}")
        raise WaitFailedException(f"transition to {to_screen} failed (current: {current})")

    def ensure_screen(self, name: str, wait_enter: float = 5,
                      entry: Callable[[], Box | str | None] | None = None,
                      raise_on_fail: bool = True, **transition_kwargs: Any) -> bool:
        """仅在大厅解析 entry，解析结果为 None 时返回 False，由任务决定是否跳过。"""
        on_lobby = name != "lobby" and not self.is_screen(name) and self.is_screen("lobby")
        if not on_lobby and self.wait_screen(name, time_out=wait_enter):
            return True
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)
        if not on_lobby and self.wait_screen(name, time_out=wait_enter):
            return True
        if self.is_screen("login_page"):
            in_app = False
        elif self.find_one("common_back") is not None or self.find_one("common_home") is not None:
            in_app = True
        else:
            current = self.current_screen()
            in_app = current is not None and current != "login_page"
        if in_app:
            if not self._recover_to_lobby():
                if raise_on_fail:
                    raise WaitFailedException("未能回到游戏大厅")
                return False
        elif not self.wait_until_lobby_after_start():
            if raise_on_fail:
                raise WaitFailedException("未能进入游戏大厅")
            return False
        self.dismiss_all_popups(wait_for_popup=False, time_out=10)
        if entry is not None:
            resolved = entry()
            if resolved is None:
                return False
            if isinstance(resolved, str):
                transition_kwargs["click_feature"] = resolved
            else:
                transition_kwargs["box"] = resolved
        if not any(k in transition_kwargs for k in ("click_feature", "box", "click")):
            if not self.wait_screen(name, time_out=5):
                self.save_failure_screenshot(name)
                if raise_on_fail:
                    raise WaitFailedException(f"ensure_screen {name} 尾部确认失败 (current: {self.current_screen()})")
                return False
            return True
        try:
            self.transition(name, **transition_kwargs)
        except WaitFailedException:
            if raise_on_fail:
                raise
            return False
        return True

    def _recover_to_lobby(self, time_out=30) -> bool:
        try:
            self.next_frame()
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"recover next_frame failed: {e}")
        try:
            self.dismiss_all_popups(wait_for_popup=False, time_out=10)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"recover dismiss_all_popups failed: {e}")
        if self.is_screen("lobby"):
            return True
        try:
            if self.feature_exists("common_home"):
                home = self._find_home_button()
                if home is not None:
                    self.click_box(home, after_sleep=1)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"recover common_home failed: {e}")
        return self.wait_for_lobby(time_out=time_out, raise_if_not_found=False)

    def try_step(self, step_fn: Callable[[], Any], name: str | None = None, retries: int = 2,
                 recover: bool = True, raise_on_fail: bool = True) -> bool:
        """仅包一层可从大厅重入的子流程。只捕获 WaitFailedException，忽略 step_fn 的返回值。"""
        tag = name or getattr(step_fn, "__name__", "step")
        started = time.monotonic()
        for attempt in range(1, retries + 2):
            try:
                step_fn()
                self.log_debug(f"{tag} 耗时 {time.monotonic() - started:.2f}s，尝试 {attempt} 次")
                return True
            except WaitFailedException as e:
                self.save_failure_screenshot(tag)
                detail = str(e) or f"当前界面: {self.current_screen()}"
                self.log_warning(f"步骤 {tag} 第 {attempt}/{retries + 1} 次失败: {detail}")
                if recover and not self._recover_to_lobby():
                    self.log_warning(f"步骤 {tag} 恢复回大厅失败，放弃重试。")
                    break
                if attempt > retries:
                    break
                self.sleep(1)
        self._report_result(tag, "执行失败")
        if raise_on_fail:
            raise WaitFailedException(f"步骤 {tag} 多次失败后放弃")
        self.log_warning(f"步骤 {tag} 失败，已跳过。")
        return False

    def save_failure_screenshot(self, tag: str):
        try:
            self.screenshot(name=f"failure/{tag}")
        except TaskDisabledException:
            raise
        except Exception as e:
            self.log_warning(f"save_failure_screenshot failed: {e}")
