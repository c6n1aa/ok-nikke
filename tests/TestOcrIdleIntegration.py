import threading
from unittest.mock import PropertyMock, patch

import cv2
from ok.test.TaskTestCase import TaskTestCase

from src.patches import ocr_idle
from src.tasks.ArkTask import ArkTask
from tests.support.offline import config


class TestOcrIdleIntegration(TaskTestCase):
    task_class = ArkTask
    task: ArkTask
    config = config

    def test_executor_reclaims_between_real_reads_without_reloading_either_model(self):
        frame = cv2.imread('tests/images/arena_season_end.png')
        self.assertIsNotNone(frame)
        executor = self.task.executor
        engine = executor.ocr_lib()
        detector = engine.text_detector.session
        recognizer = engine.text_recognizer.session
        started = threading.Event()
        resume = threading.Event()
        calls = []
        prepare = ocr_idle._prepare_shrink

        def observe(*args):
            shrink = prepare(*args)
            if shrink is None:
                return None

            def measured():
                started.set()
                if not resume.wait(5):
                    raise TimeoutError('未收到下一次识别请求')
                shrink()
                calls.append(threading.current_thread())

            return measured

        def submit_read():
            return executor.submit(self.task._hit_season_end_banner, name='fixed banner').future

        with (
            patch.object(type(executor), 'frame', new_callable=PropertyMock, return_value=frame),
            patch.object(self.task, 'sleep', side_effect=AssertionError),
            patch.object(executor, '_create_ocr_lib', side_effect=AssertionError),
        ):
            try:
                with (
                    patch.object(ocr_idle, '_IDLE_SECONDS', 0),
                    patch.object(ocr_idle, '_prepare_shrink', side_effect=observe),
                ):
                    self.assertTrue(submit_read().result(timeout=15))
                    self.assertTrue(started.wait(5), '执行器未在空闲时收缩 OCR 内存池')
                    next_read = submit_read()
                    self.assertFalse(next_read.done())
            finally:
                resume.set()
            self.assertTrue(next_read.result(timeout=15))
            self.assertEqual([executor.thread], calls)
        self.assertIs(engine, executor.ocr_lib())
        self.assertIs(detector, engine.text_detector.session)
        self.assertIs(recognizer, engine.text_recognizer.session)
