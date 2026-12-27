import time

from ok import Logger

logger = Logger.get_logger(__name__)

START_PERCENT = 20
PERCENT_PER_TAB = 12
MAX_PERCENT = 95

_TAB_STAGE_TEXTS = {
    'StartTab': '正在加载工作台…',
    'TriggerTaskTab': '正在加载触发器…',
    'OneTimeTaskTab': '正在加载任务列表…',
    'ScheduleTaskTab': '正在加载定时任务…',
    'DailyTab': '正在加载日常设置…',
    'SettingTab': '正在加载设置…',
    'GlobalConfigTab': '正在加载设置…',
    'AboutTab': '正在加载关于页面…',
}
_DEFAULT_STAGE_TEXT = '正在加载界面…'
_START_STAGE_TEXT = '正在启动，请稍候…'


class StartupSplashFlow:
    def __init__(self, splash_factory=None):
        self.splash_factory = splash_factory or _create_splash
        self.splash = None
        self.tabs_started = 0
        self.started_at = None

    def start(self):
        if self.splash is not None:
            return
        try:
            splash = self.splash_factory()
        except Exception as e:
            logger.error('create startup splash error', e)
            return
        self.splash = splash
        self.started_at = time.monotonic()
        splash.show_centered()
        splash.set_stage(_START_STAGE_TEXT, START_PERCENT)

    def tab_started(self, tab):
        if self.splash is None:
            return
        self.tabs_started += 1
        text = _TAB_STAGE_TEXTS.get(type(tab).__name__, _DEFAULT_STAGE_TEXT)
        self.splash.set_stage(text, min(MAX_PERCENT, START_PERCENT + PERCENT_PER_TAB * self.tabs_started))

    def finish(self):
        splash, self.splash = self.splash, None
        self.tabs_started = 0
        if splash is None:
            return
        elapsed = time.monotonic() - self.started_at if self.started_at else 0
        self.started_at = None
        try:
            splash.finish()
        except Exception as e:
            logger.error('finish startup splash error', e)
        logger.info(f'startup splash closed after {elapsed:.1f}s')


def _create_splash():
    from ok import og

    from src.ui.StartupSplash import StartupSplash

    return StartupSplash(og.app.title, og.app.icon, og.app.version)


_flow = StartupSplashFlow()
_tab_hook_installed = False


def _install_tab_hook():
    global _tab_hook_installed
    if _tab_hook_installed:
        return
    from ok.ui.qt.widget.Tab import Tab

    original_init = Tab.__init__

    def _init(self, *args, **kwargs):
        _flow.tab_started(self)
        original_init(self, *args, **kwargs)

    Tab.__init__ = _init
    _tab_hook_installed = True
    logger.info('patched Tab.__init__ to advance the startup splash')


def _patch_do_show_main():
    import ok as ok_module

    original = ok_module.App.do_show_main

    def _do_show_main(self):
        _install_tab_hook()
        _flow.start()
        try:
            original(self)
        finally:
            _flow.finish()

    ok_module.App.do_show_main = _do_show_main
    logger.info('patched App.do_show_main to show a startup splash while the main window is built')


def apply():
    _patch_do_show_main()
