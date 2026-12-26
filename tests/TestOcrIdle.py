import sys
import threading
import unittest
import weakref
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
from ok import og
from ok.task.exceptions import TaskDisabledException
from ok.task.TaskExecutor import TaskExecutor

from src.patches import ocr_idle, ocr_threads


class TestOcrIdle(unittest.TestCase):
    def setUp(self):
        self.clock = Mock(return_value=100.0)
        self.enterContext(patch.object(ocr_idle, 'time', SimpleNamespace(perf_counter=self.clock)))
        self.enterContext(patch.object(TaskExecutor, 'next_trigger_delay', TaskExecutor.next_trigger_delay))
        self.controller = SimpleNamespace(starting=False)
        self.enterContext(patch.object(og, 'app', SimpleNamespace(start_controller=self.controller)))
        self.runtime = Mock()
        self.enterContext(patch.dict(sys.modules, onnxruntime=self.runtime))
        self.enterContext(patch.object(ocr_threads, '_patched', False))
        self.det, self.rec = Mock(), Mock()
        for session in (self.det, self.rec):
            session.get_providers.return_value = ['CPUExecutionProvider']
            session.get_session_options.return_value.enable_cpu_mem_arena = True
        self.input = SimpleNamespace(name='images', type='tensor(float)', shape=['N', 3, 'H', 'W'])
        self.det.get_inputs.return_value = [self.input]
        self.runtime.InferenceSession.side_effect = [self.det, self.rec]
        ocr_threads._patch_inference_session()
        ocr_idle.apply()
        self.detector = self.runtime.InferenceSession('det.onnx')
        self.recognizer = self.runtime.InferenceSession('rec.onnx')
        self.engine = SimpleNamespace(
            text_detector=SimpleNamespace(session=self.detector),
            text_recognizer=SimpleNamespace(session=self.recognizer),
        )
        with patch.object(TaskExecutor, 'load_tr'):
            self.ex = TaskExecutor(SimpleNamespace(interaction=None), exit_event=threading.Event(),
                                   global_config=Mock(), config={})
        self.ex.thread = threading.current_thread()
        self.ex.paused = False
        self.ex._ocr_lib['default'] = self.engine

    def idle(self, now, delay=1.0):
        self.clock.return_value = now
        return self.ex.next_trigger_delay(delay)

    def use_ocr(self):
        self.recognizer.run(None, {'test': 1})

    def test_no_ocr_no_maintenance_and_never_load_a_missing_engine(self):
        self.idle(0)
        self.idle(60)
        self.use_ocr()
        self.ex._ocr_lib.clear()
        with patch.object(self.ex, 'ocr_lib', side_effect=AssertionError) as load:
            self.idle(120)
            self.idle(180)
            load.assert_not_called()
        self.det.run.assert_not_called()

    def test_activity_tracking_does_not_keep_inputs_or_outputs_alive(self):
        run = self.detector._nikke_arena.track(lambda _, feed: feed['images'].copy())
        frame = np.ones((1, 3, 32, 32), dtype=np.float32)
        output = run(None, {'images': frame})
        refs = weakref.ref(frame), weakref.ref(output)
        del frame, output
        self.assertTrue(all(ref() is None for ref in refs))
        self.idle(0)
        self.idle(60)
        self.det.run.assert_called_once()

    def test_exact_idle_deadline_once_per_use_and_model_kept(self):
        self.use_ocr()
        self.assertEqual(60, self.idle(100, 100))
        self.assertEqual(0.25, self.idle(159.75))
        self.det.run.assert_not_called()
        self.assertEqual(1, self.idle(160))
        self.idle(220)
        self.idle(3600)
        self.det.run.assert_called_once()
        outputs, feed, options = self.det.run.call_args.args
        self.assertIsNone(outputs)
        self.assertEqual(['images'], list(feed))
        np.testing.assert_array_equal(feed['images'], np.zeros((1, 3, 32, 32), dtype=np.float32), strict=True)
        self.assertIs(options, self.runtime.RunOptions.return_value)
        options.add_run_config_entry.assert_called_once_with('memory.enable_memory_arena_shrinkage', 'cpu:0')
        self.assertIs(self.engine, self.ex.ocr_lib())
        self.assertIs(self.detector, self.engine.text_detector.session)
        self.assertIs(self.recognizer, self.engine.text_recognizer.session)
        self.detector.run(None, {'test': 2})
        self.idle(3700)
        self.idle(3760)
        self.assertEqual(3, self.det.run.call_count)

    def test_external_inference_and_short_queued_work_restart_the_deadline(self):
        self.use_ocr()
        self.idle(0)
        self.use_ocr()
        self.idle(60)
        task = SimpleNamespace(enabled=True, running=False, name='next')
        self.ex.onetime_tasks.append(task)
        self.ex.enqueue_onetime_task(task)
        self.assertIs(self.ex.next_task()[0], task)
        task.enabled = False
        self.idle(120)
        job = self.ex.submit(lambda: 42, name='debug')
        self.ex._run_job(self.ex._pop_job())
        self.assertEqual(42, job.future.result(timeout=1))
        self.idle(180)
        self.idle(239)
        self.det.run.assert_not_called()
        self.idle(240)
        self.det.run.assert_called_once()

    def test_busy_or_suspended_executor_requires_a_new_idle_interval(self):
        task = SimpleNamespace(enabled=True, running=False, trigger_interval=0)
        for obj, attr, value in (
            (self.ex, 'current_task', task), (self.ex, 'current_job', object()),
            (self.ex, 'paused', True), (self.ex, '_exclusive_owner', 'owner'),
            (self.ex, 'onetime_task_queue', [task]), (self.ex, '_job_queue', [object()]),
            (self.ex, 'onetime_tasks', [task]), (self.ex, 'trigger_tasks', [task]),
            (self.controller, 'starting', True), (self.ex, '_destroyed', True),
            (self.ex, 'thread', None),
        ):
            with self.subTest(attr=attr):
                self.det.run.reset_mock()
                self.use_ocr()
                self.idle(0)
                with patch.object(obj, attr, value):
                    self.idle(60)
                self.idle(61)
                self.idle(120)
                self.det.run.assert_not_called()
                self.idle(121)
                self.det.run.assert_called_once()

    def test_pause_resume_and_shutdown_do_not_run_a_stale_reclaim(self):
        self.use_ocr()
        self.idle(0)
        self.ex.pause()
        self.ex.start()
        self.idle(60)
        busy = threading.Lock()
        with patch.object(self.ex, '_ocr_lib_lock', busy), busy:
            self.idle(120)
        self.idle(121)
        self.ex.stop()
        self.idle(181)
        self.det.run.assert_not_called()

    def test_new_job_arriving_during_preparation_wins(self):
        self.use_ocr()
        self.idle(0)

        def queue_job():
            self.ex.submit(lambda: None, name='new work')
            return [self.input]

        with patch.object(self.det, 'get_inputs', side_effect=queue_job):
            self.idle(60)
        self.ex._run_job(self.ex._pop_job())
        self.idle(65)
        self.idle(124)
        self.det.run.assert_not_called()
        self.idle(125)
        self.det.run.assert_called_once()

    def test_executor_waits_for_last_task_including_stop_and_error_paths(self):
        for error in (None, TaskDisabledException(), RuntimeError('task error')):
            with self.subTest(error=error):
                self.ex.exit_event.clear()
                self.det.run.reset_mock()
                self.clock.return_value = 0
                first = self._task('first')
                last = self._task('last')
                self.ex.onetime_tasks = [first, last]

                def end_group(last=last, error=error):
                    self.clock.return_value = 500
                    last.enabled = False
                    if error:
                        raise error

                first.run.side_effect = self.use_ocr
                last.run.side_effect = end_group
                times = iter((559, 560, None))

                def wait(_delay, _version, times=times):
                    now = next(times)
                    if now is None:
                        self.ex.stop()
                    else:
                        self.det.run.assert_not_called()
                        self.clock.return_value = now

                with (
                    patch('ok.task.TaskExecutor.prevent_sleeping'),
                    patch('ok.task.TaskExecutor.communicate'),
                    patch('ok.task.TaskExecutor.logger'),
                    patch.object(self.ex, 'next_frame', return_value=None),
                    patch.object(self.ex, '_wait_for_activity', side_effect=wait),
                    patch.object(self.ex, 'destroy'),
                ):
                    self.ex.execute()
                first.run.assert_called_once()
                last.run.assert_called_once()
                self.det.run.assert_called_once()

    @staticmethod
    def _task(name):
        task = Mock(name=name, enabled=True, running=False, exit_after_task=False, config={})
        task.disable.side_effect = lambda: setattr(task, 'enabled', False)
        return task

    def test_in_flight_recognition_is_never_trimmed_or_waited_on(self):
        entered = threading.Event()
        finish = threading.Event()

        def reading(*args):
            entered.set()
            self.assertTrue(finish.wait(5))
            return 'recognized'

        self.use_ocr()
        self.idle(0)
        self.rec.run.side_effect = reading
        with ThreadPoolExecutor(max_workers=1) as pool:
            reading_job = pool.submit(self.recognizer.run, None, {})
            try:
                self.assertTrue(entered.wait(5))
                self.idle(60)
                self.det.run.assert_not_called()
            finally:
                finish.set()
            self.assertEqual('recognized', reading_job.result(timeout=5))
        self.idle(70)
        self.idle(129)
        self.det.run.assert_not_called()
        self.idle(130)
        self.det.run.assert_called_once()

    def test_incompatible_backend_or_input_is_skipped(self):
        for obj, attr, value in (
            (self.recognizer, '_nikke_arena', None),
            (self.det, 'get_providers', Mock(return_value=['DmlExecutionProvider'])),
            (self.rec.get_session_options.return_value, 'enable_cpu_mem_arena', False),
            (self.det, 'get_inputs', Mock(return_value=[])),
            (self.det, 'get_inputs', Mock(return_value=[self.input, self.input])),
            (self.input, 'type', 'tensor(float16)'), (self.input, 'shape', [1, 3, 192, 192]),
            (self.input, 'shape', [1, 1, 32, 32]),
        ):
            with self.subTest(attr=attr), patch.object(obj, attr, value):
                self.use_ocr()
                self.idle(0)
                self.idle(60)
                self.det.run.assert_not_called()
        self.runtime.RunOptions.assert_not_called()

    def test_error_isolated_and_no_retry_until_next_real_inference(self):
        self.use_ocr()
        self.idle(0)
        self.det.run.side_effect = RuntimeError('unsupported shrink')
        with patch.object(ocr_idle.logger, 'warning') as warning:
            self.assertEqual(0.5, self.idle(60, 0.5))
            self.idle(120)
            self.idle(180)
            warning.assert_called_once()
        self.det.run.assert_called_once()
        self.det.run.side_effect = None
        self.rec.run.side_effect = RuntimeError('real OCR error')
        with self.assertRaisesRegex(RuntimeError, 'real OCR error'):
            self.use_ocr()
        self.idle(200)
        self.idle(260)
        self.assertEqual(2, self.det.run.call_count)
