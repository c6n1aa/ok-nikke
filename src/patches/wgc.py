import ctypes

import numpy as np


def _read_mapped_frame(self, mapinfo):
    width, height = self.last_size.Width, self.last_size.Height
    pitch = mapinfo.RowPitch
    if not mapinfo.pData or width <= 0 or height <= 0 or pitch < width * 4:
        raise ValueError("Invalid WGC frame mapping")

    # ctypes 指针经 np.ctypeslib.as_array 转换会留下循环引用。Unmap 前必须复制像素。
    buffer = (ctypes.c_ubyte * (pitch * height)).from_address(mapinfo.pData)
    return np.ndarray((height, width, 4), dtype=np.uint8, buffer=buffer, strides=(pitch, 4, 1)).copy()


def apply():
    from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod

    WindowsGraphicsCaptureMethod.read_mapped_frame = _read_mapped_frame
