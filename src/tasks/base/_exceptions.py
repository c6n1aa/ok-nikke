from ok.task.exceptions import WaitFailedException


class InterruptedByDialogException(WaitFailedException):
    """让 try_step 按导航失败处理长等待中的弹窗中断。"""
