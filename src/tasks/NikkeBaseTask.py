from ok import BaseTask

from src.screens import SCREENS
from src.tasks.base._battle import BattleMixin
from src.tasks.base._done_state import DoneStateMixin
from src.tasks.base._exceptions import (
    InterruptedByDialogException,
)
from src.tasks.base._foreground import ForegroundMixin
from src.tasks.base._navigation import NavigationMixin
from src.tasks.base._popups import PopupsMixin
from src.tasks.base._screen import ScreenMixin
from src.tasks.base._vision import VisionMixin


class NikkeBaseTask(NavigationMixin, BattleMixin, PopupsMixin, ScreenMixin,
                    VisionMixin, ForegroundMixin, DoneStateMixin, BaseTask):
    config: dict

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Config.verify_config 会移除 default_config 未声明的完成记录。
        self.default_config[self._execution_states_key] = {}
        self._scaled_template_cache = {}
        self.screens = {}
        for _name, _spec in SCREENS.items():
            self.register_screen(_name, **_spec)
        self._screen_cache = {}


__all__ = ["NikkeBaseTask", "InterruptedByDialogException"]
