import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, call, patch

from ok.task.TaskExecutor import TaskExecutor

from src.patches import ocr_threads


class TestOcrMemory(unittest.TestCase):
    def setUp(self):
        self.runtime = Mock()
        self.create_session = self.runtime.InferenceSession
        self.enterContext(patch.dict(sys.modules, onnxruntime=self.runtime))
        self.enterContext(patch.object(ocr_threads, "_patched", False))

    def test_shared_allocator_for_cached_and_new_sessions(self):
        ocr_threads._patch_inference_session()
        ocr_threads._patch_inference_session()
        supplied = Mock()
        providers = ["CPUExecutionProvider"]
        self.runtime.InferenceSession("det.onnx", sess_options=supplied, providers=providers)
        self.runtime.InferenceSession("rec.optimized.onnx", providers=providers)

        self.runtime.create_and_register_allocator.assert_called_once_with(
            self.runtime.OrtMemoryInfo.return_value, self.runtime.OrtArenaCfg.return_value)
        self.create_session.assert_has_calls([
            call("det.onnx", sess_options=supplied, providers=providers),
            call("rec.optimized.onnx", sess_options=self.runtime.SessionOptions.return_value, providers=providers),
        ])
        for options in (supplied, self.runtime.SessionOptions.return_value):
            self.assertEqual(4, options.intra_op_num_threads)
            self.assertEqual(1, options.inter_op_num_threads)
            options.add_session_config_entry.assert_any_call("session.intra_op.allow_spinning", "0")
            options.add_session_config_entry.assert_any_call("session.use_env_allocators", "1")

    def test_registration_failure_keeps_independent_sessions(self):
        self.runtime.create_and_register_allocator.side_effect = RuntimeError("already registered")
        ocr_threads._patch_inference_session()
        options = Mock()
        self.runtime.InferenceSession("det.onnx", sess_options=options)
        self.create_session.assert_called_once()
        options.add_session_config_entry.assert_called_once_with("session.intra_op.allow_spinning", "0")

    def test_prewarm_and_concurrent_first_use_share_one_engine_after_retry(self):
        executor = TaskExecutor.__new__(TaskExecutor)
        executor._ocr_lib_lock = threading.Lock()
        executor._ocr_lib = {}
        executor.config = {"ocr": {"default": {"lib": "onnxocr"}}}
        engine = object()
        create = Mock(side_effect=[RuntimeError("init"), engine])
        with patch.object(TaskExecutor, "_create_ocr_lib", create):
            ocr_threads.apply()
            with self.assertRaises(RuntimeError):
                executor.ocr_lib()
            self.assertFalse(executor._ocr_lib)
            executor.init_default_ocr()
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(executor.ocr_lib, ["default"] * 8))
            executor._ocr_init_thread.join(timeout=2)
            self.assertFalse(executor._ocr_init_thread.is_alive())
        self.assertEqual(2, create.call_count)
        self.assertTrue(all(result is engine for result in results))
        self.runtime.create_and_register_allocator.assert_called_once()
