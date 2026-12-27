from copy import deepcopy

from ok.ui.qt.common.design_system import DesignToken
from ok.ui.qt.widget.Tab import Tab
from qfluentwidgets import MessageBoxBase, SubtitleLabel

from src.patches.basic_options import LAUNCHER_PATH_KEY
from src.ui.common import caption
from src.ui.i18n import tr


def editable_keys(schema):
    types = schema.config_type or {}
    return [key for key in schema.default_config
            if not key.startswith("_") and not types.get(key, {}).get("hidden")]


def changes(config, keys):
    result = {}
    for key in keys:
        default = config.get_default(key)
        value = config.get(key)
        if default == [] and value == [""]:
            continue
        if default != value:
            result[key] = default
    return result


def save_values(config, values):
    changed = {k: v for k, v in values.items() if v != config.get(k)}
    if changed and all(config.validate(k, v) for k, v in changed.items()):
        config.update(deepcopy(changed))
        config.save_file()


def display_value(key, value):
    if key == LAUNCHER_PATH_KEY:
        return tr("已设置" if value else "未设置")
    if isinstance(value, bool):
        return tr("开" if value else "关")
    if isinstance(value, list):
        return " → ".join(tr(item) for item in value if item) or tr("未选择商品")
    return tr(str(value))


def confirm_reset(parent, title, lines, description):
    window = parent.window()
    dialog = MessageBoxBase(window)
    dialog.widget.setMinimumWidth(min(560, window.width() - 2 * DesignToken.PAGE_MARGIN))
    dialog.viewLayout.addWidget(SubtitleLabel(title))
    content = Tab()
    for text in lines:
        content.add_widget(caption(text))
    content.setFixedHeight(min(max(96, window.height() - 300), 340, 46 * len(lines) + 44))
    dialog.viewLayout.addWidget(content)
    dialog.viewLayout.addWidget(caption(description))
    dialog.yesButton.setText(tr("恢复默认设置"))
    dialog.cancelButton.setText(tr("取消"))
    result = dialog.exec()
    dialog.deleteLater()
    return result


def reset_lines(config, values, names):
    return [f"{names.get(key) or tr(key)}    {display_value(key, config[key])}  →  {display_value(key, default)}"
            for key, default in values.items()]
