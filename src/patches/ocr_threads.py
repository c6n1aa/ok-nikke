from ok import Logger

from src.patches.ocr_idle import IdleArena

logger = Logger.get_logger(__name__)

_INTRA_OP_THREADS = 4
_INTER_OP_THREADS = 1
_ALLOW_SPINNING = '0'

_patched = False


def _register_cpu_arena(runtime):
    try:
        info = runtime.OrtMemoryInfo('Cpu', runtime.OrtAllocatorType.ORT_ARENA_ALLOCATOR,
                                     0, runtime.OrtMemType.DEFAULT)
        runtime.create_and_register_allocator(info, runtime.OrtArenaCfg({}))
    except Exception as exc:
        logger.warning(f'cannot register shared ONNX CPU allocator: {exc}')
        return False
    return True


def _patch_inference_session():
    global _patched
    if _patched:
        return
    import onnxruntime

    onnxruntime.disable_telemetry_events()
    shared_arena = _register_cpu_arena(onnxruntime)
    arena = IdleArena() if shared_arena else None
    original_inference_session = onnxruntime.InferenceSession

    class CappedInferenceSession:
        _nikke_arena = arena

        def __init__(self, path_or_bytes, sess_options=None, providers=None, **kwargs):
            options = sess_options if sess_options is not None else onnxruntime.SessionOptions()
            options.intra_op_num_threads = _INTRA_OP_THREADS
            options.inter_op_num_threads = _INTER_OP_THREADS
            options.add_session_config_entry('session.intra_op.allow_spinning', _ALLOW_SPINNING)
            if shared_arena:
                options.add_session_config_entry('session.use_env_allocators', '1')
            self._session = original_inference_session(
                path_or_bytes, sess_options=options, providers=providers, **kwargs)
            if arena is not None:
                self.run = arena.track(self._session.run)

        def __getattr__(self, name):
            return getattr(self._session, name)

    onnxruntime.InferenceSession = CappedInferenceSession
    _patched = True
    logger.info(f'capped onnxruntime sessions: intra_op={_INTRA_OP_THREADS} threads, '
                f'inter_op={_INTER_OP_THREADS}, spinning={_ALLOW_SPINNING}')


def apply():
    from ok.task.TaskExecutor import TaskExecutor

    original_create_ocr_lib = TaskExecutor._create_ocr_lib

    def create_ocr_lib(self, name):
        _patch_inference_session()
        return original_create_ocr_lib(self, name)

    TaskExecutor._create_ocr_lib = create_ocr_lib
    logger.info('patched TaskExecutor._create_ocr_lib to cap onnxruntime OCR threads')
