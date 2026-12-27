from ok import Logger

logger = Logger.get_logger(__name__)

EXPIRE_NOTIFY_ENABLED_KEY = '活动结束提醒'

_EXPIRE_NOTIFY_DESCRIPTION = '启动时刷新日历，在应用内提醒 24 小时内结束的活动。'


def _patch_notification_tab():
    import ok.util.GlobalConfig as _global_config_module
    keep_keys = {_global_config_module.SYSTEM_NOTIFICATION_ENABLED}

    original = _global_config_module.create_notification_options

    def _create_notification_options():
        options = original()
        options.show_at_tab = False
        if options.config_type is None:
            options.config_type = {}
        for key in options.default_config:
            if key not in keep_keys:
                options.config_type.setdefault(key, {})['hidden'] = True
        options.default_config[EXPIRE_NOTIFY_ENABLED_KEY] = True
        options.config_description[EXPIRE_NOTIFY_ENABLED_KEY] = _EXPIRE_NOTIFY_DESCRIPTION
        options.description = '任务结束/出错的通知渠道与「活动即将结束」启动提醒开关'
        return options

    _global_config_module.create_notification_options = _create_notification_options
    logger.info('patched create_notification_options to merge notification into settings tab')


def apply():
    _patch_notification_tab()
