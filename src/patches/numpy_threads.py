"""在 NumPy 首次加载时限制 OpenBLAS 的默认线程池。"""

import os
import sys
from importlib import import_module

_THREAD_SETTINGS = ("OPENBLAS_NUM_THREADS", "OPENBLAS_DEFAULT_NUM_THREADS", "GOTO_NUM_THREADS", "OMP_NUM_THREADS")


def apply():
    if "numpy" in sys.modules or any(key in os.environ for key in _THREAD_SETTINGS):
        return

    # 仅在应用启动时设置，避免游戏和启动器子进程继承。
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    try:
        import_module("numpy")
    finally:
        del os.environ["OPENBLAS_NUM_THREADS"]
