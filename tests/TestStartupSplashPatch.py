import ast
import os
import unittest
from unittest.mock import MagicMock

import ok as ok_module
from ok.ui.qt.widget.Tab import Tab

from src.patches import startup_splash as splash_patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _FakeSplash:
    def __init__(self, fail_on=None):
        self.calls = []
        self.fail_on = fail_on

    def _record(self, name, *args):
        self.calls.append((name, *args))
        if self.fail_on == name:
            raise RuntimeError(f'{name} boom')

    def show_centered(self):
        self._record('show_centered')

    def set_stage(self, text, percent):
        self._record('set_stage', text, percent)

    def finish(self):
        self._record('finish')

    def stages(self):
        return [call[1:] for call in self.calls if call[0] == 'set_stage']


class _FakeTab:
    """子类名须匹配 startup_splash._TAB_STAGE_TEXTS 的键。"""


class DailyTab(_FakeTab):
    pass


class TestStartupSplashFlow(unittest.TestCase):
    def _flow(self, splash=None, factory=None):
        splash = splash or _FakeSplash()
        flow = splash_patch.StartupSplashFlow(splash_factory=factory or (lambda: splash))
        return flow, splash

    def test_start_shows_splash_with_start_stage(self):
        flow, splash = self._flow()
        flow.start()
        self.assertEqual([('show_centered',), ('set_stage', splash_patch._START_STAGE_TEXT,
                                               splash_patch.START_PERCENT)], splash.calls)

    def test_start_is_idempotent(self):
        created = []

        def factory():
            splash = _FakeSplash()
            created.append(splash)
            return splash

        flow = splash_patch.StartupSplashFlow(splash_factory=factory)
        flow.start()
        flow.start()
        self.assertEqual(1, len(created))

    def test_tabs_advance_progress_with_text(self):
        flow, splash = self._flow()
        flow.start()
        flow.tab_started(DailyTab())
        flow.tab_started(_FakeTab())
        percents = [percent for _, percent in splash.stages()]
        self.assertEqual('正在加载日常设置…', splash.stages()[1][0])
        self.assertEqual('正在加载界面…', splash.stages()[2][0])
        self.assertEqual(sorted(percents), percents)
        self.assertLess(percents[0], percents[-1])

    def test_progress_is_capped(self):
        flow, splash = self._flow()
        flow.start()
        for _ in range(30):
            flow.tab_started(_FakeTab())
        self.assertEqual(splash_patch.MAX_PERCENT, splash.stages()[-1][1])

    def test_tab_started_without_start_is_noop(self):
        flow, splash = self._flow()
        flow.tab_started(DailyTab())
        self.assertEqual([], splash.calls)

    def test_finish_closes_and_resets(self):
        flow, splash = self._flow()
        flow.start()
        flow.finish()
        flow.finish()
        self.assertEqual(1, len([call for call in splash.calls if call[0] == 'finish']))
        flow.start()

    def test_factory_failure_is_swallowed(self):
        def factory():
            raise RuntimeError('boom')

        flow = splash_patch.StartupSplashFlow(splash_factory=factory)
        flow.start()
        flow.tab_started(DailyTab())
        flow.finish()
        self.assertIsNone(flow.splash)

    def test_finish_failure_is_swallowed(self):
        flow, splash = self._flow(splash=_FakeSplash(fail_on='finish'))
        flow.start()
        flow.finish()
        self.assertIsNone(flow.splash)


class TestStartupSplashPatchWiring(unittest.TestCase):
    def setUp(self):
        self.saved_init = Tab.__init__
        self.saved_do_show_main = ok_module.App.do_show_main
        self.saved_hook_flag = splash_patch._tab_hook_installed
        self.saved_flow = splash_patch._flow

    def tearDown(self):
        Tab.__init__ = self.saved_init
        ok_module.App.do_show_main = self.saved_do_show_main
        splash_patch._tab_hook_installed = self.saved_hook_flag
        splash_patch._flow = self.saved_flow

    def test_do_show_main_starts_and_finishes_splash(self):
        order = []
        splash = _FakeSplash()
        splash_patch._flow = splash_patch.StartupSplashFlow(splash_factory=lambda: splash)
        splash_patch._tab_hook_installed = False
        Tab.__init__ = lambda self, *args, **kwargs: order.append('tab')
        ok_module.App.do_show_main = lambda self: order.append('main_window')

        splash_patch.apply()
        ok_module.App.do_show_main(MagicMock())

        self.assertEqual('show_centered', splash.calls[0][0])
        self.assertEqual('finish', splash.calls[-1][0])
        self.assertEqual(['main_window'], order)

    def test_do_show_main_finishes_splash_on_error(self):
        splash = _FakeSplash()
        splash_patch._flow = splash_patch.StartupSplashFlow(splash_factory=lambda: splash)
        splash_patch._tab_hook_installed = False
        Tab.__init__ = lambda self, *args, **kwargs: None

        def boom(self):
            raise RuntimeError('main window boom')

        ok_module.App.do_show_main = boom
        splash_patch.apply()
        with self.assertRaises(RuntimeError):
            ok_module.App.do_show_main(MagicMock())
        self.assertIn('finish', [call[0] for call in splash.calls])

    def test_tab_hook_advances_splash(self):
        advanced = []
        flow = MagicMock()
        flow.tab_started.side_effect = lambda tab: advanced.append(type(tab).__name__)
        splash_patch._flow = flow
        splash_patch._tab_hook_installed = False
        Tab.__init__ = lambda self, *args, **kwargs: None

        splash_patch._install_tab_hook()
        Tab.__init__(DailyTab())

        self.assertEqual(['DailyTab'], advanced)


class TestStartupSplashWindowFlags(unittest.TestCase):
    SOURCE_PATH = os.path.join(ROOT, 'src', 'ui', 'StartupSplash.py')

    def _init_call_nodes(self):
        with open(self.SOURCE_PATH, encoding='utf-8') as f:
            source = f.read()
        init = next(node for node in ast.walk(ast.parse(source))
                    if isinstance(node, ast.FunctionDef) and node.name == '__init__')
        calls = [node for node in ast.walk(init)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and isinstance(node.func.value, ast.Name) and node.func.value.id == 'self']
        return source, sorted(calls, key=lambda node: node.lineno)

    def test_update_frameless_called_after_set_window_flags(self):
        _, calls = self._init_call_nodes()
        names = [node.func.attr for node in calls]
        self.assertIn('setWindowFlags', names)
        self.assertIn('updateFrameless', names, '改 window flags 后必须调用 updateFrameless() 重挂 DWM 效果')
        self.assertLess(names.index('setWindowFlags'), names.index('updateFrameless'),
                        'updateFrameless() 必须在 setWindowFlags() 之后调用，否则效果挂在旧句柄上')

    def test_flags_include_stay_on_top(self):
        source, calls = self._init_call_nodes()
        flags_call = next(node for node in calls if node.func.attr == 'setWindowFlags')
        self.assertIn('WindowStaysOnTopHint', ast.get_source_segment(source, flags_call) or '')

    def test_size_is_applied_after_flags(self):
        _, calls = self._init_call_nodes()
        names = [node.func.attr for node in calls]
        self.assertLess(names.index('setWindowFlags'), names.index('_apply_size'))


if __name__ == '__main__':
    unittest.main()
