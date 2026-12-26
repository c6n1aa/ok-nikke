"""任务队列空闲后归还 ONNX Runtime 的 CPU 内存池，保留 OCR 会话。"""

import threading
import time
from functools import partial

from ok import Logger, og

logger = Logger.get_logger(__name__)
_IDLE_SECONDS = 60
_INPUT_SHAPE = (1, 3, 32, 32)


class IdleArena:
    """同一个 CPU 分配器上的会话可并发推理，收缩时独占。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._active = 0
        self._pending = False
        self._deadline = None
        self._wake_version = None

    def track(self, run):
        def tracked_run(*args, **kwargs):
            with self._lock:
                self._active += 1
            try:
                return run(*args, **kwargs)
            finally:
                with self._lock:
                    self._active -= 1
                    self._pending = True
                    self._deadline = None

        return tracked_run

    def on_idle(self, executor, engine, delay):
        with self._lock:
            if not self._pending or self._active:
                return delay
            if not _can_trim(executor):
                self._deadline = None
                return delay

            # 入队、提交调试作业、暂停及恢复都会递增唤醒序号，短任务也要重新计时。
            version = executor._get_wake_version()
            now = time.perf_counter()
            if self._deadline is None or self._wake_version != version:
                self._wake_version = version
                self._deadline = now + _IDLE_SECONDS
            if now < self._deadline:
                return min(delay, self._deadline - now)

            self._pending = False
            self._deadline = None
            shrink = _prepare_shrink(engine, self)
            if shrink is None:
                return delay
            if not _can_trim(executor) or version != executor._get_wake_version():
                self._pending = True
                return delay
            shrink()
            logger.debug('idle OCR CPU arena shrink completed')
            return delay


def _can_trim(executor):
    controller = getattr(og.app, 'start_controller', None)
    return (
        executor.is_executor_thread() and not executor.exit_event.is_set() and not executor._destroyed
        and not executor.paused and executor.exclusive_owner is None
        and executor.current_task is None and executor.current_job is None
        and not executor.onetime_task_queue and not executor._job_queue
        and not any(task.enabled or task.running for task in executor.onetime_tasks)
        and not executor.active_trigger_task_count()
        and not getattr(controller, 'starting', False)
        and not executor._ocr_lib_lock.locked()
    )


def _prepare_shrink(engine, arena):
    detector = engine.text_detector.session
    for session in (detector, engine.text_recognizer.session):
        if (getattr(session, '_nikke_arena', None) is not arena
                or session.get_providers() != ['CPUExecutionProvider']
                or not session.get_session_options().enable_cpu_mem_arena):
            return None
    inputs = detector.get_inputs()
    if len(inputs) != 1:
        return None
    entry = inputs[0]
    if entry.type != 'tensor(float)' or len(entry.shape) != 4 or entry.shape[1] != 3:
        return None
    if any(isinstance(dim, int) and dim != size for dim, size in zip(entry.shape, _INPUT_SHAPE, strict=True)):
        return None

    import numpy as np
    import onnxruntime

    options = onnxruntime.RunOptions()
    options.add_run_config_entry('memory.enable_memory_arena_shrinkage', 'cpu:0')
    # 直接调用原会话，避免维护推理再次标记内存池待回收。
    return partial(detector._session.run, None, {entry.name: np.zeros(_INPUT_SHAPE, dtype=np.float32)}, options)


def apply():
    from ok.task.TaskExecutor import TaskExecutor

    original_delay = TaskExecutor.next_trigger_delay

    def next_trigger_delay(self, default=1.0):
        # 2.0.22 的 execute() 只在没有任务和作业时走到这里。
        delay = original_delay(self, default)
        try:
            engine = self._ocr_lib.get('default')
            detector = getattr(engine, 'text_detector', None)
            arena = getattr(getattr(detector, 'session', None), '_nikke_arena', None)
            if isinstance(arena, IdleArena):
                return arena.on_idle(self, engine, delay)
        except Exception as exc:
            logger.warning(f'skipping idle OCR memory release: {exc}')
        return delay

    TaskExecutor.next_trigger_delay = next_trigger_delay
