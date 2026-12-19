"""Windows 合成器的临时窗口预览。应用不读取桌面像素、不缓存窗口图像。"""
from __future__ import annotations

import ctypes as ct
import ctypes.wintypes as wt

_dwm = ct.WinDLL("dwmapi")
_user = ct.WinDLL("user32")


class _Properties(ct.Structure):
    _fields_ = [
        ("flags", wt.DWORD), ("destination", wt.RECT), ("source", wt.RECT),
        ("opacity", ct.c_ubyte), ("visible", wt.BOOL), ("client_only", wt.BOOL),
    ]


_register = _dwm.DwmRegisterThumbnail
_register.argtypes = [wt.HWND, wt.HWND, ct.POINTER(wt.HANDLE)]
_size = _dwm.DwmQueryThumbnailSourceSize
_size.argtypes = [wt.HANDLE, ct.POINTER(wt.SIZE)]
_update = _dwm.DwmUpdateThumbnailProperties
_update.argtypes = [wt.HANDLE, ct.POINTER(_Properties)]
_unregister = _dwm.DwmUnregisterThumbnail
_unregister.argtypes = [wt.HANDLE]
_user.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
_user.GetWindowDisplayAffinity.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
_user.GetWindowRect.argtypes = [wt.HWND, ct.POINTER(wt.RECT)]
_user.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT]

# DWM_TNP_RECTDESTINATION | RECTSOURCE | OPACITY | VISIBLE
_RENDER = 1 | 2 | 4 | 8


def position_overlay(hwnd, bounds):
    """DWM 使用物理像素。跨过不同 DPI 屏幕时，不把虚拟桌面的原点再乘以缩放比。"""
    rect = wt.RECT()
    if _user.GetWindowRect(hwnd, ct.byref(rect)) and (
        rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
    ) == bounds.getRect():
        return
    _user.SetWindowPos(hwnd, None, *bounds.getRect(), 0x0004 | 0x0010)  # NOZORDER | NOACTIVATE


def allowed(hwnd, pid):
    owner, affinity = wt.DWORD(), wt.DWORD()
    if not hwnd or not pid or not _user.GetWindowThreadProcessId(hwnd, ct.byref(owner)):
        return False
    if owner.value != pid:
        return False
    return not (_user.GetWindowDisplayAffinity(hwnd, ct.byref(affinity)) and affinity.value)


class Thumbnail:
    """单个实时 DWM 预览。注册、更新、注销都只在 GUI 线程上进行。"""
    def __init__(self, canvas, hwnd, pid):
        self.hwnd, self.pid = hwnd, pid
        self.handle = None
        self.size = (0, 0)
        if not allowed(hwnd, pid):
            return
        h, size = wt.HANDLE(), wt.SIZE()
        if _register(canvas, hwnd, ct.byref(h)) != 0 or not h.value:
            return
        self.handle = h.value
        if _size(self.handle, ct.byref(size)) != 0 or min(size.cx, size.cy) < 8:
            self.close()
            return
        self.size = size.cx, size.cy

    def place(self, destination, opacity=255):
        if not self.handle or not allowed(self.hwnd, self.pid):
            self.close()
            return False
        props = _Properties()
        props.flags, props.visible, props.opacity = 1 | 4 | 8, True, opacity
        props.destination = wt.RECT(*destination)
        if _update(self.handle, ct.byref(props)) != 0:
            self.close()
            return False
        return True

    def close(self):
        if self.handle:
            _unregister(self.handle)
            self.handle = None


class WindowSlices:
    """每个预览只引用原窗口的一条窄带。渲染结束立即注销全部预览。"""

    def __init__(self, canvas, hwnd, pid, count):
        self.handles = []
        self.size = (0, 0)
        self.offset = (0, 0)
        self.shown = 0
        self.properties = _Properties()
        if not allowed(hwnd, pid):
            return
        try:
            for index in range(count):
                handle = wt.HANDLE()
                if _register(canvas, hwnd, ct.byref(handle)) != 0 or not handle.value:
                    break
                self.handles.append(handle.value)
                if index == 0:
                    size = wt.SIZE()
                    if _size(handle.value, ct.byref(size)) != 0 or min(size.cx, size.cy) < 8:
                        break
                    self.size = (size.cx, size.cy)
            if min(self.size) < 8 or len(self.handles) < min(12, count):
                self.close()
        except Exception:
            self.close()
            raise

    def render(self, strips, opacity):
        prop = self.properties
        pointer = ct.byref(prop)
        prop.flags, prop.opacity, prop.visible = _RENDER, opacity, True
        s, d = prop.source, prop.destination
        dx, dy = self.offset
        for handle, ((x, y, r, b), dst) in zip(self.handles, strips):
            s.left, s.top, s.right, s.bottom = x + dx, y + dy, r + dx, b + dy
            d.left, d.top, d.right, d.bottom = dst
            if _update(handle, pointer) != 0:
                self.close()
                return False
        if len(strips) < self.shown:
            prop.flags, prop.visible = 8, False
            for handle in self.handles[len(strips):self.shown]:
                _update(handle, pointer)
        self.shown = len(strips)
        return True

    def close(self):
        for handle in self.handles:
            _unregister(handle)
        self.handles.clear()
        self.shown = 0
