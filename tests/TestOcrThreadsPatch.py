import sys
import unittest
from unittest.mock import Mock, patch

from ok.task.TaskExecutor import TaskExecutor

from src.patches import ocr_threads


class TestOcrThreadsPatch(unittest.TestCase):
    def test_telemetry_disabled_before_ocr_initialization(self):
        runtime = Mock()

        def create_ocr(_executor, name):
            runtime.disable_telemetry_events.assert_called_once_with()
            return runtime.InferenceSession(name)

        with (
            patch.dict(sys.modules, onnxruntime=runtime),
            patch.object(ocr_threads, '_patched', False),
            patch.object(TaskExecutor, '_create_ocr_lib', create_ocr),
        ):
            ocr_threads.apply()
            executor = TaskExecutor.__new__(TaskExecutor)
            executor._create_ocr_lib('default')
            executor._create_ocr_lib('second')
            runtime.disable_telemetry_events.assert_called_once_with()
