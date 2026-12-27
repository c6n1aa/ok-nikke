"""移植自 https://github.com/MaaXYZ/MaaFramework/blob/main/source/MaaWin32ControlUnit/Input/AnchoredTouchInput.cpp

Copyright (c) MaaXYZ。上游以 LGPL-3.0 授权，本文件随项目按 GPL-3.0 分发，见 LICENSE 与 NOTICE。
2026-09-18 移植为 Python，移除上游窗口借用逻辑。锚点先占用主指针，避免操作点被提升为鼠标事件。
"""

import ctypes
import random
import threading
import time
from collections import deque
from ctypes import wintypes
from dataclasses import dataclass, field

import win32con
import win32gui
from ok.device.interaction_methods.base import BaseInteraction
from ok.util.logger import Logger

from src.ui.i18n import tr

logger = Logger.get_logger(__name__)

PT_TOUCH = 2
POINTER_FEEDBACK_NONE = 3

POINTER_FLAG_INRANGE = 0x00000002
POINTER_FLAG_INCONTACT = 0x00000004
POINTER_FLAG_CONFIDENCE = 0x00000400
POINTER_FLAG_DOWN = 0x00010000
POINTER_FLAG_UPDATE = 0x00020000
POINTER_FLAG_UP = 0x00040000

FLAG_DOWN = POINTER_FLAG_DOWN | POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT | POINTER_FLAG_CONFIDENCE
FLAG_UPDATE = POINTER_FLAG_UPDATE | POINTER_FLAG_INRANGE | POINTER_FLAG_INCONTACT | POINTER_FLAG_CONFIDENCE
FLAG_UP = POINTER_FLAG_UP

TOUCH_FLAG_NONE = 0x00000000
TOUCH_MASK = 0x00000001 | 0x00000002 | 0x00000004  # CONTACTAREA | ORIENTATION | PRESSURE

ANCHOR_SIZE = 4
ANCHOR_MARGIN = 8
ANCHOR_ALPHA = 1  # 透明度为零会让锚点窗口失去命中。

ANCHOR_POINTER_ID = 1
CONTACT_POINTER_ID = 2

HOLD_KEEPALIVE_SECONDS = 0.1  # 系统可能回收长时间未更新的接触点。
HOLD_TIMEOUT_SECONDS = 5
WORKER_TIMEOUT_SECONDS = 3

WS_POPUP = 0x80000000
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000
LWA_ALPHA = 0x00000002
SW_SHOWNOACTIVATE = 4
COLOR_WINDOW = 5

WM_NCHITTEST = 0x0084
WM_MOUSEACTIVATE = 0x0021
WM_POINTERACTIVATE = 0x024B
_POINTER_MSGS = {
    0x0246,  # WM_POINTERDOWN
    0x0247,  # WM_POINTERUP
    0x0245,  # WM_POINTERUPDATE
    0x0249,  # WM_POINTERENTER
    0x024A,  # WM_POINTERLEAVE
    0x024C,  # WM_POINTERCAPTURECHANGED
    0x0242,  # WM_NCPOINTERDOWN
    0x0241,  # WM_NCPOINTERUPDATE
    0x0243,  # WM_NCPOINTERUP
    0x024D,  # WM_TOUCHHITTESTING
}
HTCLIENT = 1
MA_NOACTIVATE = 3
PA_NOACTIVATE = 3

PM_REMOVE = 0x0001

SM_CXSCREEN = 0
SM_CYSCREEN = 1
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77

DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _POINTER_INFO(ctypes.Structure):
    _fields_ = [
        ("pointerType", wintypes.UINT),
        ("pointerId", wintypes.UINT),
        ("frameId", wintypes.UINT),
        ("pointerFlags", wintypes.UINT),
        ("sourceDevice", wintypes.HANDLE),
        ("hwndTarget", wintypes.HWND),
        ("ptPixelLocation", _POINT),
        ("ptHimetricLocation", _POINT),
        ("ptPixelLocationRaw", _POINT),
        ("ptHimetricLocationRaw", _POINT),
        ("dwTime", wintypes.DWORD),
        ("historyCount", wintypes.UINT),
        ("InputData", ctypes.c_int32),
        ("dwKeyStates", wintypes.DWORD),
        ("PerformanceCount", ctypes.c_uint64),
        ("ButtonChangeType", ctypes.c_int32),
    ]


class _POINTER_TOUCH_INFO(ctypes.Structure):
    _fields_ = [
        ("pointerInfo", _POINTER_INFO),
        ("touchFlags", wintypes.UINT),
        ("touchMask", wintypes.UINT),
        ("rcContact", _RECT),
        ("rcContactRaw", _RECT),
        ("orientation", wintypes.UINT),
        ("pressure", wintypes.UINT),
    ]


class _POINTER_TYPE_INFO(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.UINT),
        ("touchInfo", _POINTER_TOUCH_INFO),
    ]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("message", wintypes.UINT),
        ("wParam", wintypes.WPARAM),
        ("lParam", wintypes.LPARAM),
        ("time", wintypes.DWORD),
        ("pt", _POINT),
        ("lPrivate", wintypes.DWORD),
    ]


_WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                              ctypes.c_size_t, ctypes.c_ssize_t)


class _WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", _WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


_user32 = ctypes.WinDLL('user32', use_last_error=True)
_kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)

_user32.DefWindowProcW.restype = ctypes.c_ssize_t
_user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t]

_user32.RegisterClassExW.restype = wintypes.ATOM
_user32.RegisterClassExW.argtypes = [ctypes.POINTER(_WNDCLASSEXW)]

_user32.CreateWindowExW.restype = wintypes.HWND
_user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]

_user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
_user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, wintypes.BYTE, wintypes.DWORD]

_user32.ShowWindow.restype = wintypes.BOOL
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]

_user32.DestroyWindow.restype = wintypes.BOOL
_user32.DestroyWindow.argtypes = [wintypes.HWND]

_user32.UnregisterClassW.restype = wintypes.BOOL
_user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]

_user32.PeekMessageW.restype = wintypes.BOOL
_user32.PeekMessageW.argtypes = [ctypes.POINTER(_MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]

_user32.TranslateMessage.restype = wintypes.BOOL
_user32.TranslateMessage.argtypes = [ctypes.POINTER(_MSG)]

_user32.DispatchMessageW.restype = ctypes.c_ssize_t
_user32.DispatchMessageW.argtypes = [ctypes.POINTER(_MSG)]

_user32.GetSystemMetrics.restype = ctypes.c_int
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]

_kernel32.GetModuleHandleW.restype = wintypes.HMODULE
_kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]


def _bind_touch_apis():
    try:
        _user32.CreateSyntheticPointerDevice.restype = wintypes.HANDLE
        _user32.CreateSyntheticPointerDevice.argtypes = [wintypes.UINT, wintypes.ULONG, wintypes.UINT]
        _user32.InjectSyntheticPointerInput.restype = wintypes.BOOL
        _user32.InjectSyntheticPointerInput.argtypes = [
            wintypes.HANDLE, ctypes.POINTER(_POINTER_TYPE_INFO), wintypes.UINT,
        ]
        _user32.DestroySyntheticPointerDevice.restype = None
        _user32.DestroySyntheticPointerDevice.argtypes = [wintypes.HANDLE]
        _user32.SetThreadDpiAwarenessContext.restype = wintypes.HANDLE
        _user32.SetThreadDpiAwarenessContext.argtypes = [wintypes.HANDLE]
    except AttributeError as exc:
        raise SyntheticTouchError(tr("合成触控需要 Windows 10 1809 或更高版本")) from exc


@_WNDPROC
def _anchor_wnd_proc(hwnd, msg, wparam, lparam):
    if msg in _POINTER_MSGS:
        return 0
    if msg == WM_NCHITTEST:
        return HTCLIENT
    if msg == WM_MOUSEACTIVATE:
        return MA_NOACTIVATE
    if msg == WM_POINTERACTIVATE:
        return PA_NOACTIVATE
    return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)


def _pump_messages():
    msg = _MSG()
    while _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
        _user32.TranslateMessage(ctypes.byref(msg))
        _user32.DispatchMessageW(ctypes.byref(msg))


def _to_inject_coord(x, y):
    """ptPixelLocation 相对虚拟屏幕原点，WindowFromPoint 和 ScreenToClient 使用屏幕绝对坐标。"""
    return x - _user32.GetSystemMetrics(SM_XVIRTUALSCREEN), y - _user32.GetSystemMetrics(SM_YVIRTUALSCREEN)


def _to_screen_coord(x, y):
    return x + _user32.GetSystemMetrics(SM_XVIRTUALSCREEN), y + _user32.GetSystemMetrics(SM_YVIRTUALSCREEN)


def _bring_to_front(hwnd):
    if not hwnd:
        return
    try:
        if win32gui.GetForegroundWindow() == hwnd:
            return
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
        win32gui.BringWindowToTop(hwnd)
        win32gui.SetForegroundWindow(hwnd)
        time.sleep(0.05)
        if win32gui.GetForegroundWindow() != hwnd:
            win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                                  win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
            win32gui.SetWindowPos(hwnd, win32con.HWND_NOTOPMOST, 0, 0, 0, 0,
                                  win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
            time.sleep(0.05)
    except Exception as e:
        logger.warning(f'bring to front failed: {e}')


class SyntheticTouchError(RuntimeError):
    """输入失败或结果不明。框架忽略交互方法的返回值，必须让异常传到任务层。"""


@dataclass(slots=True, eq=False)
class _Command:
    action: str
    x: int = 0
    y: int = 0
    hwnd: int = 0
    press: "_Command | None" = None
    deadline: float = float("inf")
    error: str | None = None
    done: threading.Event = field(default_factory=threading.Event)


class SyntheticTouch(BaseInteraction):
    CLICK_JITTER = 3

    def __init__(self, capture, hwnd_window):
        super().__init__(capture)
        self.hwnd_window = hwnd_window
        self._condition = threading.Condition()
        self._queue: deque[_Command] = deque()
        self._worker = None
        self._ready = False
        self._closed = False
        self._failure = None
        # 过期的抬起命令不得释放下一次手势。
        self._gesture = threading.local()
        self._device = None
        self._anchor_hwnd = None
        self._class_name = None
        self._anchor_inject_pos = (0, 0)
        self._press: _Command | None = None
        self._anchor_down = False
        self._contact_pos = (0, 0)

    def should_capture(self):
        return True

    def click(self, x=-1, y=-1, move_back=False, name=None, down_time=0.05, move=True, key="left"):
        if key != "left":
            logger.warning(f'SyntheticTouch only supports left click, got key={key}')
            return
        if x == -1 or y == -1:
            logger.warning('SyntheticTouch requires explicit coordinates, ignored click without position')
            return
        jx = x + random.randint(-self.CLICK_JITTER, self.CLICK_JITTER)
        jy = y + random.randint(-self.CLICK_JITTER, self.CLICK_JITTER)
        if not self.mouse_down(jx, jy, name=name):
            return
        try:
            time.sleep(max(down_time, 0.05) + random.uniform(0, 0.02))
        finally:
            self.mouse_up()

    def swipe(self, from_x, from_y, to_x, to_y, duration, settle_time=0):
        if not self.mouse_down(from_x, from_y):
            return
        try:
            steps = max(1, int(duration / 100))
            for i in range(1, steps + 1):
                x = round(from_x + (to_x - from_x) * i / steps)
                y = round(from_y + (to_y - from_y) * i / steps)
                self.move(x, y)
                time.sleep(0.01)
        finally:
            self.mouse_up()
        if settle_time > 0:
            time.sleep(settle_time)

    def scroll(self, x, y, scroll_amount):
        if scroll_amount == 0:
            return
        direction = 1 if scroll_amount > 0 else -1
        distance = 200
        self.swipe(x, y, x, y + direction * distance, duration=300)

    def move(self, x, y):
        press = getattr(self._gesture, "press", None)
        if press is None or x == -1 or y == -1:
            return
        cmd = _Command("move", *self._to_screen_inject(x, y), press=press)
        try:
            self._submit(cmd)
        except SyntheticTouchError:
            self._gesture.press = None
            raise

    def mouse_down(self, x=-1, y=-1, name=None, key="left"):
        if key != "left":
            logger.warning(f'SyntheticTouch only supports left button, got key={key}')
            return False
        if x == -1 or y == -1:
            logger.warning('SyntheticTouch requires explicit coordinates, ignored mouse_down without position')
            return False
        hwnd = getattr(self.hwnd_window, "hwnd", 0)
        if not hwnd or win32gui.GetForegroundWindow() != hwnd:
            raise SyntheticTouchError(tr("游戏窗口不可用或不在前台，已停止触控"))
        self._ensure_worker()
        cmd = _Command("down", *self._to_screen_inject(x, y), hwnd=hwnd)
        self._submit(cmd)
        self._gesture.press = cmd
        return True

    def mouse_up(self, key="left"):
        press = getattr(self._gesture, "press", None)
        if key != "left" or press is None:
            return
        self._gesture.press = None
        self._submit(_Command("up", press=press))

    def send_key(self, key, down_time=0.02):
        logger.warning(f'SyntheticTouch does not support keyboard, ignored key={key}')

    def send_key_down(self, key):
        logger.warning(f'SyntheticTouch does not support keyboard, ignored key={key}')

    def send_key_up(self, key):
        logger.warning(f'SyntheticTouch does not support keyboard, ignored key={key}')

    def input_text(self, text):
        logger.warning('SyntheticTouch does not support keyboard, ignored input_text')

    def back(self):
        logger.warning('SyntheticTouch does not support keyboard, ignored back')

    def on_run(self):
        if not self._closed and self.hwnd_window and getattr(self.hwnd_window, 'hwnd', 0):
            _bring_to_front(self.hwnd_window.hwnd)

    def on_destroy(self):
        with self._condition:
            self._closed = True
            self._abort_locked(tr("触控设备已关闭"))
            worker = self._worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2)
            if worker.is_alive():
                logger.warning("触控线程仍在退出，已禁止后续输入")

    def _to_screen_inject(self, x, y):
        abs_x, abs_y = self.capture.get_abs_cords(x, y) if x != -1 and y != -1 else (0, 0)
        return _to_inject_coord(int(round(abs_x)), int(round(abs_y)))

    def _abort_locked(self, reason):
        self._failure = self._failure or reason
        self._ready = False
        while self._queue:
            cmd = self._queue.popleft()
            cmd.error = self._failure
            cmd.done.set()
        self._condition.notify_all()

    def _submit(self, cmd):
        with self._condition:
            if not self._ready or self._worker is None or not self._worker.is_alive():
                raise SyntheticTouchError(self._failure or tr("触控线程不可用"))
            cmd.deadline = time.monotonic() + WORKER_TIMEOUT_SECONDS
            self._queue.append(cmd)
            self._condition.notify_all()
        try:
            if not cmd.done.wait(timeout=WORKER_TIMEOUT_SECONDS):
                with self._condition:
                    if not cmd.done.is_set():
                        self._abort_locked(tr("触控 {action} 超时，已取消后续输入", action=cmd.action))
        except BaseException:
            with self._condition:
                self._abort_locked(tr("触控请求被中断"))
            raise
        if cmd.error:
            raise SyntheticTouchError(cmd.error)

    def _ensure_worker(self):
        with self._condition:
            if self._closed:
                raise SyntheticTouchError(tr("触控设备已关闭"))
            if self._worker is None or not self._worker.is_alive():
                self._ready = False
                self._failure = None
                worker = threading.Thread(target=self._worker_main, name="synthetic-touch", daemon=True)
                try:
                    worker.start()
                except RuntimeError as exc:
                    raise SyntheticTouchError(tr("无法启动触控线程: {error}", error=exc)) from exc
                self._worker = worker
            worker = self._worker
            if not self._condition.wait_for(
                lambda: self._ready or self._failure is not None or self._worker is not worker,
                timeout=WORKER_TIMEOUT_SECONDS,
            ):
                self._abort_locked(tr("触控设备初始化超时"))
            if not self._ready or self._worker is not worker:
                raise SyntheticTouchError(self._failure or tr("触控线程已更换"))

    def _worker_main(self):
        failure = None
        try:
            self._setup_device()
            with self._condition:
                if self._failure:
                    return
                self._ready = True
                self._condition.notify_all()
            self._process_commands()
        except Exception as exc:
            failure = tr("合成触控失败: {error}", error=exc)
            logger.error(failure)
        finally:
            with self._condition:
                self._abort_locked(failure or tr("触控线程已停止"))
            try:
                self._release_hold()
            except Exception as exc:
                logger.warning(f"触控释放失败: {exc}")
            finally:
                self._teardown_device()

    def _process_commands(self):
        last_command = time.monotonic()
        while True:
            _pump_messages()
            with self._condition:
                self._condition.wait_for(
                    lambda: bool(self._queue) or self._failure is not None,
                    timeout=HOLD_KEEPALIVE_SECONDS,
                )
                if self._failure:
                    return
                cmd = self._queue[0] if self._queue else None
            if cmd is None:
                if self._press is not None:
                    if time.monotonic() - last_command >= HOLD_TIMEOUT_SECONDS:
                        self._release_hold()
                    else:
                        self._inject_hold_update()
                continue

            # 等待方需要获取锁才能超时或取消，Win32 调用期间命令仍留在队首。
            self._check_pending(cmd)
            self._execute(cmd)
            with self._condition:
                if self._failure:
                    return
                self._check_pending(cmd)
                if cmd.action in ("down", "move") and not cmd.error:
                    last_command = time.monotonic()
                self._queue.popleft()
                cmd.done.set()

    def _check_pending(self, cmd):
        if self._failure:
            raise SyntheticTouchError(self._failure)
        if time.monotonic() >= cmd.deadline:
            raise SyntheticTouchError(tr("触控 {action} 已过期", action=cmd.action))

    def _setup_device(self):
        _bind_touch_apis()
        if not _user32.SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2):
            raise SyntheticTouchError(tr("无法确认触控线程的 DPI 坐标系"))
        ox, oy = self._choose_anchor_origin()
        class_name = f"PySyntheticTouch_{id(self)}"
        wc = _WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(_WNDCLASSEXW)
        wc.lpfnWndProc = _anchor_wnd_proc
        wc.hInstance = _kernel32.GetModuleHandleW(None)
        wc.hbrBackground = COLOR_WINDOW + 1
        wc.lpszClassName = class_name
        if _user32.RegisterClassExW(ctypes.byref(wc)) == 0:
            raise RuntimeError(f'RegisterClassExW failed: {ctypes.get_last_error()}')
        self._class_name = class_name

        self._anchor_hwnd = _user32.CreateWindowExW(
            WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_LAYERED,
            self._class_name, "", WS_POPUP,
            ox, oy, ANCHOR_SIZE, ANCHOR_SIZE,
            None, None, wc.hInstance, None)
        if not self._anchor_hwnd:
            raise RuntimeError(f'CreateWindowExW failed: {ctypes.get_last_error()}')

        if not _user32.SetLayeredWindowAttributes(self._anchor_hwnd, 0, ANCHOR_ALPHA, LWA_ALPHA):
            raise RuntimeError(f'SetLayeredWindowAttributes failed: {ctypes.get_last_error()}')
        _user32.ShowWindow(self._anchor_hwnd, SW_SHOWNOACTIVATE)
        self._anchor_inject_pos = _to_inject_coord(ox + ANCHOR_SIZE // 2, oy + ANCHOR_SIZE // 2)
        _pump_messages()

        self._device = _user32.CreateSyntheticPointerDevice(PT_TOUCH, 2, POINTER_FEEDBACK_NONE)
        if not self._device:
            raise RuntimeError(f'CreateSyntheticPointerDevice failed: {ctypes.get_last_error()}')
        logger.info(f'SyntheticTouch ready, anchor at {self._anchor_inject_pos}')

    def _teardown_device(self):
        device, self._device = self._device, None
        hwnd, self._anchor_hwnd = self._anchor_hwnd, None
        name, self._class_name = self._class_name, None
        try:
            if device:
                _user32.DestroySyntheticPointerDevice(device)
        finally:
            try:
                if hwnd and not _user32.DestroyWindow(hwnd):
                    logger.warning(f'DestroyWindow failed: {ctypes.get_last_error()}')
            finally:
                if name and not _user32.UnregisterClassW(name, _kernel32.GetModuleHandleW(None)):
                    logger.warning(f'UnregisterClassW failed: {ctypes.get_last_error()}')

    def _choose_anchor_origin(self):
        width = _user32.GetSystemMetrics(SM_CXSCREEN)
        height = _user32.GetSystemMetrics(SM_CYSCREEN)
        candidates = [
            (ANCHOR_MARGIN, ANCHOR_MARGIN),
            (width - ANCHOR_SIZE - ANCHOR_MARGIN, ANCHOR_MARGIN),
            (ANCHOR_MARGIN, height - ANCHOR_SIZE - ANCHOR_MARGIN),
            (width - ANCHOR_SIZE - ANCHOR_MARGIN, height - ANCHOR_SIZE - ANCHOR_MARGIN),
        ]
        hwnd = self.hwnd_window.hwnd if self.hwnd_window else 0
        if hwnd:
            try:
                wr = win32gui.GetWindowRect(hwnd)
            except Exception:
                wr = None
            if wr:
                for cx, cy in candidates:
                    if not (cx < wr[2] and cx + ANCHOR_SIZE > wr[0] and cy < wr[3] and cy + ANCHOR_SIZE > wr[1]):
                        return cx, cy
        return candidates[0]

    def _make_touch_info(self, pid, x, y, flags):
        info = _POINTER_TYPE_INFO()
        info.type = PT_TOUCH
        ti = info.touchInfo
        ti.pointerInfo.pointerType = PT_TOUCH
        ti.pointerInfo.pointerId = pid
        ti.pointerInfo.pointerFlags = flags
        ti.pointerInfo.ptPixelLocation = _POINT(x, y)
        ti.touchFlags = TOUCH_FLAG_NONE
        ti.touchMask = TOUCH_MASK
        ti.rcContact = _RECT(x - 2, y - 2, x + 2, y + 2)
        ti.rcContactRaw = ti.rcContact
        ti.orientation = 90
        ti.pressure = 32000
        return info

    def _inject_frame(self, touches):
        arr = (_POINTER_TYPE_INFO * len(touches))(*touches)
        if not _user32.InjectSyntheticPointerInput(self._device, arr, len(touches)):
            raise SyntheticTouchError(f'InjectSyntheticPointerInput failed: {ctypes.get_last_error()}')

    def _send_contact(self, press, x, y, flags):
        self._inject_frame([
            self._make_touch_info(ANCHOR_POINTER_ID, *self._anchor_inject_pos, FLAG_UPDATE),
            self._make_touch_info(CONTACT_POINTER_ID, x, y, flags),
        ])
        # 系统已接受此帧，先记录释放所需状态，再处理可能失败的窗口消息。
        self._press = press
        self._contact_pos = (x, y)
        _pump_messages()

    def _check_target(self, hwnd, x, y):
        if (not hwnd or hwnd != getattr(self.hwnd_window, "hwnd", 0)
                or not win32gui.IsWindow(hwnd) or not win32gui.IsWindowVisible(hwnd)
                or win32gui.IsIconic(hwnd) or win32gui.GetForegroundWindow() != hwnd):
            raise SyntheticTouchError(tr("游戏窗口已切换或不在前台"))
        point = _to_screen_coord(x, y)
        hit = win32gui.WindowFromPoint(point)
        if not hit or (hit != hwnd and not win32gui.IsChild(hwnd, hit)):
            raise SyntheticTouchError(tr("触控位置被其他窗口遮挡"))
        cx, cy = win32gui.ScreenToClient(hwnd, point)
        left, top, right, bottom = win32gui.GetClientRect(hwnd)
        if not (left <= cx < right and top <= cy < bottom):
            raise SyntheticTouchError(tr("触控位置超出游戏客户区"))

    def _execute(self, cmd):
        ax, ay = self._anchor_inject_pos
        if cmd.action == "down":
            if self._press is not None:
                self._release_hold()
            self._check_target(cmd.hwnd, cmd.x, cmd.y)
            if not self._anchor_hwnd or win32gui.WindowFromPoint(_to_screen_coord(ax, ay)) != self._anchor_hwnd:
                raise SyntheticTouchError(tr("触控锚点窗口不可用或被遮挡"))
            self._check_pending(cmd)
            self._inject_frame([self._make_touch_info(ANCHOR_POINTER_ID, ax, ay, FLAG_DOWN)])
            self._anchor_down = True
            _pump_messages()
            self._check_target(cmd.hwnd, cmd.x, cmd.y)
            self._check_pending(cmd)
            self._send_contact(cmd, cmd.x, cmd.y, FLAG_DOWN)
        elif self._press is None or cmd.press is not self._press:
            cmd.error = tr("触控手势已结束")
        elif cmd.action == "move":
            self._check_target(self._press.hwnd, cmd.x, cmd.y)
            self._check_pending(cmd)
            self._send_contact(self._press, cmd.x, cmd.y, FLAG_UPDATE)
        elif cmd.action == "up":
            self._release_hold()

    def _release_hold(self):
        try:
            if self._press is not None:
                self._press = None
                self._inject_frame([self._make_touch_info(CONTACT_POINTER_ID, *self._contact_pos, FLAG_UP)])
                _pump_messages()
        finally:
            if self._anchor_down:
                self._anchor_down = False
                self._inject_frame([self._make_touch_info(ANCHOR_POINTER_ID, *self._anchor_inject_pos, FLAG_UP)])
                _pump_messages()

    def _inject_hold_update(self):
        if self._press is None:
            return
        self._check_target(self._press.hwnd, *self._contact_pos)
        if self._failure:
            return
        self._send_contact(self._press, *self._contact_pos, FLAG_UPDATE)
