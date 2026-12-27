import unittest

from ok.test.TaskTestCase import TaskTestCase

from src.tasks.DebugTask import DebugTask
from tests.support.offline import config


class _FakeFeatureSet:
    def __init__(self, names):
        self.feature_dict = {name: object() for name in names}

    def process_data(self, feature_name=None):
        pass

    def empty(self):
        return not self.feature_dict


class TestDebugFindFeature(TaskTestCase):
    task_class = DebugTask
    task: DebugTask
    config = config

    def setUp(self):
        self.task.next_frame = lambda: None
        logs = []
        self.task.log_info = lambda msg: logs.append(msg)
        self.logs = logs

    def _install(self, names, hits=(), errors=None):
        errors = errors or {}
        self.task.executor.feature_set = _FakeFeatureSet(names)

        def fake_find_one(name, *args, **kwargs):
            if name in errors:
                raise ValueError(errors[name])
            return object() if name in hits else None

        self.task.find_one = fake_find_one

    def test_scans_all_features_and_reports_hits(self):
        self._install(['ark', 'lobby', 'tribe_tower_mark'], hits={'ark', 'lobby'})
        result = self.task.debug_find_feature()
        self.assertIn('扫描特征(3)', result)
        self.assertIn('命中(2): ark, lobby', result)
        self.assertNotIn('异常', result)

    def test_excludes_box_region_entries(self):
        self._install(['ark', 'box_sub_pages_title'], hits={'ark', 'box_sub_pages_title'})
        result = self.task.debug_find_feature()
        self.assertIn('扫描特征(1)', result)
        self.assertIn('命中(1): ark', result)
        self.assertNotIn('box_', result)

    def test_reports_per_feature_errors_instead_of_silence(self):
        self._install(['ark', 'lobby'], hits={'ark'}, errors={'lobby': 'not in featureDict'})
        result = self.task.debug_find_feature()
        self.assertIn('扫描特征(2)', result)
        self.assertIn('命中(1): ark', result)
        self.assertIn('异常(1): lobby(not in featureDict)', result)

    def test_empty_feature_set_reports_zero(self):
        self._install([])
        result = self.task.debug_find_feature()
        self.assertIn('扫描特征(0)', result)
        self.assertIn('命中(0): 无', result)


if __name__ == '__main__':
    unittest.main()
