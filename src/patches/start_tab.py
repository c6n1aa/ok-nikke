from ok import Logger

logger = Logger.get_logger(__name__)


def _disable_overlay_boxes():
    try:
        from ok import og
        if og.app.overlay_state().get('boxes'):
            og.app.set_overlay_setting('boxes', False)
            logger.info('release build: disabled persisted overlay boxes setting')
    except Exception as e:
        logger.error('disable overlay boxes error', e)


def _patch_start_tab_hide_overlay_switch():
    from ok.ui.qt.start.StartCard import StartCard
    from ok.ui.qt.start.StartTab import StartTab

    original_init = StartTab.__init__
    original_status = StartCard.update_status
    original_capture = StartTab.update_capture
    original_window_list = StartTab.update_window_list

    def _init(self, config, exit_event):
        original_init(self, config, exit_event)
        if not config.get('debug'):
            overlay_switch = getattr(self, 'overlay_switch', None)
            if overlay_switch is not None:
                overlay_switch.setVisible(False)
            _disable_overlay_boxes()
        if 'selector_widget' in vars(self):
            from src.ui.Workbench import Workbench
            self.workbench = Workbench(self)
            self.start_card.workbench = self.workbench

    def update_status(self):
        if "workbench" in vars(self):
            self.workbench.state.sync()
        else:
            original_status(self)

    def update_capture(self, finished):
        original_capture(self, finished)
        if hasattr(self, "workbench"):
            self.workbench.refresh()
            self.workbench.reflow(self.viewport().width())

    def update_window_list(self):
        original_window_list(self)
        if hasattr(self, "workbench"):
            self.workbench.format_lists()

    def export_logs(self):
        from src.ui.Diagnostics import ExportDialog
        dialog = ExportDialog(self.window())
        dialog.exec()
        dialog.deleteLater()

    StartTab.__init__ = _init
    StartTab.update_capture = update_capture
    StartTab.update_window_list = update_window_list
    StartTab.export_logs = export_logs
    StartCard.update_status = update_status
    logger.info('patched StartTab to keep the Debug card and hide the overlay switch outside debug mode')


def apply():
    _patch_start_tab_hide_overlay_switch()
