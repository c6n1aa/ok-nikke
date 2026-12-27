from ok import Logger

logger = Logger.get_logger(__name__)


def _kept_languages():
    from ok.ui.qt.common.config import Language
    return (
        Language.CHINESE_SIMPLIFIED,
        Language.CHINESE_TRADITIONAL,
        Language.ENGLISH,
        Language.JAPANESE,
        Language.AUTO,
    )


def _hidden_languages():
    from ok.ui.qt.common.config import Language
    kept = set(_kept_languages())
    return tuple(language for language in Language if language not in kept)


def supported_locales():
    from ok.ui.qt.common.config import Language
    return {language.value.name() for language in _kept_languages() if language is not Language.AUTO}


def _resolve_auto_language(system_locale):
    from ok.ui.qt.common.config import Language
    from PySide6.QtCore import QLocale
    for language in _kept_languages():
        if language is Language.AUTO:
            continue
        target = language.value
        if target.language() != system_locale.language():
            continue
        if system_locale.language() == QLocale.Chinese and target.script() != system_locale.script():
            continue
        return language
    return Language.ENGLISH


def _effective_language():
    from ok.ui.qt.common.config import Language, cfg
    from PySide6.QtCore import QLocale
    configured = cfg.get(cfg.language)
    if configured == Language.AUTO:
        return _resolve_auto_language(QLocale())
    if configured in _hidden_languages():
        return Language.ENGLISH
    return configured


def _patch_init_app_config():
    from ok.ui.qt.util import app as app_util

    original = app_util.init_app_config

    def _init_app_config():
        from ok.ui.qt.common.config import cfg
        configured = cfg.language.value
        effective = _effective_language()
        if effective == configured:
            return original()
        cfg.language.value = effective
        try:
            return original()
        finally:
            cfg.language.value = configured

    app_util.init_app_config = _init_app_config
    logger.info('patched init_app_config to fall back unsupported/AUTO language to English')


def _patch_setting_tab_language_options():
    from ok.ui.qt.common.config import cfg
    from ok.ui.qt.settings.SettingTab import SettingTab

    original_init = SettingTab.__init__

    def _init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        card = self.languageCard
        combo = card.comboBox
        hidden = _hidden_languages()
        # SettingTab 按位置配对文本与 Language 枚举，须在构造后按 itemData 删除。
        combo.blockSignals(True)
        for index in reversed(range(combo.count())):
            if combo.itemData(index) in hidden:
                combo.removeItem(index)
        combo.blockSignals(False)
        for language in hidden:
            card.optionToText.pop(language, None)
        if cfg.language.value in hidden:
            cfg.language.value = _effective_language()

    SettingTab.__init__ = _init
    logger.info('patched SettingTab to hide unsupported languages from dropdown')


def _patch_update_po_file():
    from ok.core import translation as translation_module
    from ok.util.file import get_path_relative_to_exe

    original = translation_module.update_po_file
    supported = supported_locales()

    def _update_po_file(strings, language_code):
        if language_code not in supported:
            logger.debug(f'skip generating po file for unsupported language {language_code}')
            return get_path_relative_to_exe('i18n')
        return original(strings, language_code)

    translation_module.update_po_file = _update_po_file
    logger.info(f'patched update_po_file to only generate {sorted(supported)}')


def apply():
    _patch_init_app_config()
    _patch_setting_tab_language_options()
    _patch_update_po_file()
