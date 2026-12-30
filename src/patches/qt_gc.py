import gc

from PySide6.QtCore import QTimer


def _collect_if_due():
    young, middle, old = gc.get_count()
    first, second, third = gc.get_threshold()
    if first and young > first:
        generation = 2 if old > third else 1 if middle > second else 0
        gc.collect(generation)


def apply():
    from ok import App

    original_exec = App.exec

    def exec_with_gui_gc(self):
        if not gc.isenabled() or not gc.get_threshold()[0]:
            return original_exec(self)
        # 自动循环回收可能在 WGC 等后台线程释放属于 Qt 主线程的对象。
        timer = QTimer()
        timer.timeout.connect(_collect_if_due)
        timer.start(1000)
        gc.disable()
        try:
            return original_exec(self)
        finally:
            timer.stop()
            gc.enable()

    App.exec = exec_with_gui_gc
