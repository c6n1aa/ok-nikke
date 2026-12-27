def apply():
    from ok import og
    from ok.ui.qt.settings.GlobalConfigCard import GlobalConfigCard
    from ok.ui.qt.settings.SettingTab import SettingTab
    from ok.util.GlobalConfig import APP_LAUNCHER_OPTION_NAME, NOTIFICATION_OPTION_NAME
    from PySide6.QtCore import Qt

    original_add = SettingTab.add_global_config
    original_goto = SettingTab.goto_config

    def add_global_config(self):
        from src.ui.Preferences import Preferences

        configs = {name: (config, option)
                   for name, config, option in og.executor.global_config.get_all_visible_configs()
                   if not getattr(option, "show_at_tab", False)}
        if "Basic Options" not in configs or NOTIFICATION_OPTION_NAME not in configs:
            original_add(self)
            return
        basic = configs.pop("Basic Options")
        notification = configs.pop(NOTIFICATION_OPTION_NAME)
        self.preferences = Preferences(self, basic, notification)
        for name in sorted(configs, key=lambda n: n != APP_LAUNCHER_OPTION_NAME):
            card = GlobalConfigCard(*configs[name])
            self.add_widget(card)
            self.config_groups.append(card)
        self.vBoxLayout.setAlignment(Qt.AlignmentFlag(0))
        self.vBoxLayout.addStretch(1)

    def goto_config(self, key):
        if hasattr(self, "preferences") and self.preferences.locate(key):
            return
        original_goto(self, key)

    SettingTab.add_global_config = add_global_config
    SettingTab.goto_config = goto_config
