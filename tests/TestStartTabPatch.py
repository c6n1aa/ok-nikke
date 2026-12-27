import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ok import og
from ok.ui.qt.start.StartTab import StartTab

from src.patches import start_tab as start_tab_patch


class _FakeSwitch:
    def __init__(self):
        self.visible = True

    def setVisible(self, visible):
        self.visible = visible


class TestStartTabOverlaySwitch(unittest.TestCase):
    def setUp(self):
        self.saved_init = StartTab.__init__

    def tearDown(self):
        StartTab.__init__ = self.saved_init

    def _build_tab(self, debug, overlay_enabled, has_switch=True, overlay_state_error=False):
        fake_init = MagicMock()
        if has_switch:
            fake_init.side_effect = lambda self, config, exit_event: setattr(self, 'overlay_switch', _FakeSwitch())
        StartTab.__init__ = fake_init
        start_tab_patch.apply()
        if overlay_state_error:
            overlay_state = MagicMock(side_effect=RuntimeError('boom'))
        else:
            def overlay_state():
                return {'boxes': overlay_enabled}
        app = SimpleNamespace(overlay_state=overlay_state, set_overlay_setting=MagicMock(return_value={'boxes': False}))
        with patch.object(og, 'app', app):
            tab = StartTab.__new__(StartTab)
            tab.__init__({'debug': debug}, MagicMock())
        return tab, app, fake_init

    def test_release_hides_overlay_switch_but_still_builds_card(self):
        tab, _, fake_init = self._build_tab(debug=False, overlay_enabled=False)
        self.assertFalse(tab.overlay_switch.visible)
        fake_init.assert_called_once()

    def test_release_disables_persisted_overlay(self):
        _, app, _ = self._build_tab(debug=False, overlay_enabled=True)
        app.set_overlay_setting.assert_called_once_with('boxes', False)

    def test_release_keeps_persisted_overlay_untouched_when_already_off(self):
        _, app, _ = self._build_tab(debug=False, overlay_enabled=False)
        app.set_overlay_setting.assert_not_called()

    def test_debug_keeps_overlay_switch(self):
        tab, app, _ = self._build_tab(debug=True, overlay_enabled=True)
        self.assertTrue(tab.overlay_switch.visible)
        app.set_overlay_setting.assert_not_called()

    def test_missing_switch_does_not_raise(self):
        _, app, _ = self._build_tab(debug=False, overlay_enabled=True, has_switch=False)
        app.set_overlay_setting.assert_called_once_with('boxes', False)

    def test_overlay_config_error_is_swallowed(self):
        tab, app, _ = self._build_tab(debug=False, overlay_enabled=True, overlay_state_error=True)
        self.assertFalse(tab.overlay_switch.visible)
        app.set_overlay_setting.assert_not_called()


if __name__ == '__main__':
    unittest.main()
