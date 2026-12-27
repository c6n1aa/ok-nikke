import time

from src.tasks.NikkeBaseTask import NikkeBaseTask


class DebugTask(NikkeBaseTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "调试"
        self.description = "实机调试：在开发工具 tab 中按需调用各调试方法。"

    def run(self):
        self.log_info("调试任务请使用开发工具 tab，在 Debug Task Function 中选 DebugTask 后调用具体方法。")

    def debug_current_screen(self):
        self.next_frame()
        current = self.current_screen()
        details = []
        for name, spec in self.screens.items():
            try:
                hit = self._screen_match(spec)
            except Exception as e:
                hit = f'err:{e}'
            details.append(f'{name}={"✓" if hit is True else "✗" if hit is False else hit}')
        result = f'当前页面: {current or "未知/未注册"}\n'
        result += '界面检测: ' + ' '.join(details)
        self.log_info(f'debug_current_screen: {result}')
        return result

    def debug_resolution(self):
        self.next_frame()
        frame = self.frame
        if frame is None:
            return '无可用画面帧'
        height, width = frame.shape[:2]
        result = f'游戏分辨率: {width}x{height}'
        self.log_info(f'debug_resolution: {result}')
        return result

    def debug_screenshot(self):
        self.next_frame()
        try:
            self.screenshot(name='debug/manual')
        except Exception as e:
            return f'截图失败: {e}'
        result = '已保存截图到 screenshots/debug/'
        self.log_info(f'debug_screenshot: {result}')
        return result

    def debug_close_popups(self):
        self.next_frame()
        closed = self.dismiss_all_popups(wait_for_popup=False, time_out=5)
        result = f'弹窗清理: {"已关闭弹窗" if closed else "无弹窗或无需关闭"}'
        self.log_info(f'debug_close_popups: {result}')
        return result

    def debug_close_notice(self):
        self.next_frame()
        closed = self._close_notice_popup()
        result = f'公告弹窗: {"已关闭" if closed else "未检测到"}'
        self.log_info(f'debug_close_notice: {result}')
        return result

    def debug_check_popup(self):
        self.next_frame()
        try:
            bell = None
            for template_path in self._NOTICE_BELL_TEMPLATES:
                bell = self.find_scaled_template("notice_bell", template_path, threshold=0.75)
                if bell is not None:
                    break
            mask = self.ocr(x=1 / 3, y=0.6, to_x=2 / 3, to_y=1, match=[self._MASK_CLAIM_PATTERN])
        except Exception as e:
            return f'检测异常: {e}'
        parts = []
        parts.append(f'公告横幅: {"有" if bell else "无"}')
        parts.append(f'领取遮罩: {"有" if mask else "无"}')
        result = ' '.join(parts)
        self.log_info(f'debug_check_popup: {result}')
        return result

    def debug_recover_lobby(self):
        self.next_frame()
        ok = self._recover_to_lobby(time_out=20)
        result = f'恢复回大厅: {"成功" if ok else "失败"}'
        self.log_info(f'debug_recover_lobby: {result}')
        return result

    def debug_wait_lobby(self):
        ok = self.wait_for_lobby(time_out=15, raise_if_not_found=False)
        result = f'大厅等待: {"已在大厅" if ok else "超时未进入大厅"}'
        self.log_info(f'debug_wait_lobby: {result}')
        return result

    def debug_find_feature(self):
        self.next_frame()
        feature_set = self.executor.feature_set
        if feature_set is None:
            return '特征集未加载'
        try:
            feature_set.process_data()
        except Exception as e:
            return f'特征集加载失败: {e}'
        names = sorted(n for n in feature_set.feature_dict if not n.startswith('box_'))
        found = []
        failed = []
        start = time.time()
        for name in names:
            try:
                if self.find_one(name) is not None:
                    found.append(name)
            except Exception as e:
                failed.append(f'{name}({e})')
        elapsed = time.time() - start
        result = f'扫描特征({len(names)}) 耗时{elapsed:.1f}s'
        result += f'\n命中({len(found)}): {", ".join(found) if found else "无"}'
        if failed:
            result += f'\n异常({len(failed)}): {", ".join(failed)}'
        self.log_info(f'debug_find_feature: {result}')
        return result
