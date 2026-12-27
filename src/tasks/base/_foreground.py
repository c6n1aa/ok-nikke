import time


class ForegroundMixin:
    def bring_game_to_front(self):
        from src.patches.runtime import interaction_requires_foreground
        if not interaction_requires_foreground():
            self.log_info("当前交互方式支持后台点击，跳过窗口置前。")
            return True
        try:
            hwnd = self.executor.device_manager.hwnd_window
            if hwnd is not None and hwnd.hwnd:
                if hwnd.bring_to_front():
                    return True
                self.log_warning("bring_to_front returned False")
        except Exception as e:
            self.log_warning(f"bring_to_front failed: {e}")
        return self._force_foreground()

    def _force_foreground(self):
        try:
            import win32api
            import win32con
            import win32gui
            import win32process
            hwnd_obj = self.executor.device_manager.hwnd_window
            if hwnd_obj is None or not hwnd_obj.hwnd:
                self.log_warning("force_foreground: no hwnd")
                return False
            hwnd = hwnd_obj.hwnd
            game_thread, _ = win32process.GetWindowThreadProcessId(hwnd)
            cur_thread = win32api.GetCurrentThreadId()
            attached = False
            if game_thread != cur_thread:
                try:
                    win32process.AttachThreadInput(cur_thread, game_thread, True)
                    attached = True
                except Exception:
                    attached = False
            try:
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.BringWindowToTop(hwnd)
                win32gui.SetForegroundWindow(hwnd)
            finally:
                if attached:
                    win32process.AttachThreadInput(cur_thread, game_thread, False)
            time.sleep(0.1)
            ok = win32gui.GetForegroundWindow() == hwnd
            self.log_info(f"force_foreground {'ok' if ok else 'failed'}")
            return ok
        except Exception as e:
            self.log_warning(f"force_foreground failed: {e}")
            return False
