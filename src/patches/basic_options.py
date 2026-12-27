import os

import ok.util.GlobalConfig as _global_config_module
from ok import Logger

logger = Logger.get_logger(__name__)

LAUNCHER_PATH_KEY = '启动器路径'
AUTO_DAILY_KEY = '启动游戏后自动启动日常'
TRIGGER_INTERVAL_KEY = 'Trigger Interval'
TRIGGER_INTERVAL_MS = 100
MCP_SERVER_KEY = getattr(_global_config_module, 'ENABLE_MCP_SERVER', 'Enable MCP Server')

_BASIC_OPTIONS_HIDDEN_KEYS = [
    'Mute Game while in Background',
    'Auto Resize Game Window',
    _global_config_module.KILL_LAUNCHER_AFTER_START,
    'Launch with DX11',
]

_basic_options_extra_default = {
    LAUNCHER_PATH_KEY: '',
    AUTO_DAILY_KEY: False,
}
_basic_options_extra_type = {
    LAUNCHER_PATH_KEY: {
        'type': 'file_selector',
        'selector_type': 'file',
        'dialog_title': '选择 NIKKE 启动器文件',
        'filter': 'NIKKE 启动器 (*.exe *.lnk);;所有文件 (*)',
        'initial_directory': 'desktop',
    },
}
_basic_options_extra_description = {
    LAUNCHER_PATH_KEY: '可选择启动器或其快捷方式，也可以手动打开游戏。',
    'Auto Start Game When App Starts': '游戏已打开时直接尝试连接。',
    'Minimize Window to System Tray when Closing': '关闭主窗口后继续在后台运行。',
    'Exit App when Game Exits': '检测到游戏退出后关闭 ok-nikke。',
    AUTO_DAILY_KEY: '连接游戏后按“日常设置”自动执行一次。手动启动其他任务时不触发。',
    TRIGGER_INTERVAL_KEY: '单位为毫秒。当前没有注册后台触发任务。',
    'Use DirectML': '当前 OCR 使用 CPU，此选项不会切换 OCR 后端。',
}


def _order_start_options(conf_dict):
    keys = (LAUNCHER_PATH_KEY, 'Auto Start Game When App Starts', AUTO_DAILY_KEY)
    return {key: conf_dict[key] for key in keys if key in conf_dict} | conf_dict


def _get_desktop_path():
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)
        if buf.value and os.path.isdir(buf.value):
            return buf.value
    except Exception as e:
        logger.error('get desktop path error', e)
    return None


def _patch_file_selector_initial_directory():
    from ok.ui.qt.tasks.LabelAndFileSelector import LabelAndFileSelector

    original = LabelAndFileSelector._initial_directory

    def _initial_directory(self, current_value):
        initial = self.config_type.get('initial_directory')
        if initial == 'desktop':
            desktop = _get_desktop_path()
            if desktop:
                return desktop
        return original(self, current_value)

    LabelAndFileSelector._initial_directory = _initial_directory


def _is_debug_build():
    from ok import og

    return bool((getattr(og, 'config', None) or {}).get('debug', False))


def _patch_create_basic_options():
    original = _global_config_module.create_basic_options

    def _create_basic_options(enable_blur=False):
        options = original(enable_blur=enable_blur)
        options.default_config[TRIGGER_INTERVAL_KEY] = TRIGGER_INTERVAL_MS
        options.config_type = dict(options.config_type or {})
        hidden = list(_BASIC_OPTIONS_HIDDEN_KEYS)
        if not _is_debug_build():
            hidden.extend((MCP_SERVER_KEY, 'Use DirectML', TRIGGER_INTERVAL_KEY))
        for key in hidden:
            options.config_type[key] = {**options.config_type.get(key, {}), 'hidden': True}
        for key, value in _basic_options_extra_default.items():
            options.default_config.setdefault(key, value)
        options.config_description.update(_basic_options_extra_description)
        options.config_type.update(_basic_options_extra_type)
        options.default_config = _order_start_options(options.default_config)
        return options

    _global_config_module.create_basic_options = _create_basic_options


def apply():
    _patch_create_basic_options()
    _patch_file_selector_initial_directory()
