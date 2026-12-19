"""Win32 相关的小工具：工作区、Shell 启动、高分辨率图标提取。

这里刻意不依赖 pywin32，全部走 ctypes，保证「复制文件夹就能跑」。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

# 64 位下句柄是 8 字节，必须声明参数类型，否则 ctypes 会按 32 位 int 截断
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.GetObjectW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
gdi32.GetObjectW.restype = ctypes.c_int
user32.DestroyIcon.argtypes = [ctypes.c_void_p]
user32.DestroyIcon.restype = wt.BOOL
user32.GetIconInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.GetIconInfo.restype = wt.BOOL
gdi32.GetDIBits.argtypes = [
    ctypes.c_void_p,
    ctypes.c_void_p,
    wt.UINT,
    wt.UINT,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wt.UINT,
]
gdi32.GetDIBits.restype = ctypes.c_int
user32.GetDC.argtypes = [ctypes.c_void_p]
user32.GetDC.restype = ctypes.c_void_p
user32.ReleaseDC.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.ReleaseDC.restype = ctypes.c_int


# --------------------------------------------------------------------------- #
# DPI / 工作区
# --------------------------------------------------------------------------- #
class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


SPI_GETWORKAREA = 0x0030


def init_dpi_awareness() -> None:
    """必须在创建 QApplication 之前调用，否则坐标会被系统缩放。"""
    try:
        # 让 Qt 和 GetWindowRect 都使用逐屏 DPI。进程已经初始化时保留现有设置。
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except (OSError, AttributeError):
            user32.SetProcessDPIAware()


def work_area() -> tuple[int, int, int, int]:
    """返回主屏工作区 (x, y, w, h)，已排除任务栏。"""
    rect = RECT()
    if not user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return (0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


# --------------------------------------------------------------------------- #
# 启动程序（保留“固定到任务栏”的点击行为：就走 ShellExecute）
# --------------------------------------------------------------------------- #
def shell_open(path: str, args: str = "", cwd: str | None = None, admin: bool = False) -> bool:
    """用系统默认方式打开 exe / lnk / url / 文件夹，等价于双击。"""
    path = os.path.expandvars(path.strip().strip('"'))
    if not path:
        return False
    verb = "runas" if admin else "open"
    workdir = cwd or (os.path.dirname(path) if os.path.isfile(path) else None)
    ret = shell32.ShellExecuteW(None, verb, path, args or None, workdir, 1)
    return int(ret) > 32


def spawn_detached(path: str, args: str = "") -> bool:
    """直接 CreateProcess 式的启动，用于 shell_open 失败时的兜底。"""
    try:
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen([path, *([args] if args else [])], creationflags=flags, cwd=os.path.dirname(path) or None)
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# 图标提取：PrivateExtractIcons 可以拿到 256px 的图标
# --------------------------------------------------------------------------- #
class _ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wt.BOOL),
        ("xHotspot", wt.DWORD),
        ("yHotspot", wt.DWORD),
        ("hbmMask", wt.HBITMAP),
        ("hbmColor", wt.HBITMAP),
    ]


class _BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", ctypes.c_long),
        ("bmWidth", ctypes.c_long),
        ("bmHeight", ctypes.c_long),
        ("bmWidthBytes", ctypes.c_long),
        ("bmPlanes", wt.WORD),
        ("bmBitsPixel", wt.WORD),
        ("bmBits", ctypes.c_void_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


def _hicon_to_argb(hicon: int) -> tuple[bytes, int, int] | None:
    """HICON -> (BGRA buffer, w, h)"""
    info = _ICONINFO()
    if not user32.GetIconInfo(hicon, ctypes.byref(info)):
        return None
    try:
        return _bitmap_to_argb(info.hbmColor)
    finally:
        for hbm in (info.hbmColor, info.hbmMask):
            if hbm:
                gdi32.DeleteObject(ctypes.c_void_p(hbm))


def _bitmap_to_argb(bitmap):
    bmp = _BITMAP()
    if not gdi32.GetObjectW(bitmap, ctypes.sizeof(bmp), ctypes.byref(bmp)):
        return None
    width, height = bmp.bmWidth, bmp.bmHeight
    if min(width, height) <= 0 or max(width, height) > 4096:
        return None

    header = _BITMAPINFOHEADER()
    header.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    header.biWidth = width
    header.biHeight = -height  # 负数 = 自上而下
    header.biPlanes = 1
    header.biBitCount = 32
    header.biCompression = 0  # BI_RGB

    buf = ctypes.create_string_buffer(width * height * 4)
    hdc = user32.GetDC(None)
    try:
        lines = gdi32.GetDIBits(
            hdc,
            bitmap,
            0,
            height,
            ctypes.cast(buf, ctypes.c_void_p),
            ctypes.byref(header),
            0,
        )
    finally:
        user32.ReleaseDC(None, hdc)
    if not lines:
        return None
    return buf.raw, width, height


def extract_large_icon(path: str, size: int = 256):
    """返回 QImage（可能为 None）。必须在 QGuiApplication 创建之后调用。

    PrivateExtractIconsW 只在 user32 里导出（未公开文档但长期稳定），
    好处是可以直接要 256px 的图，而不是 SHGetFileInfo 的 32px。
    """
    from PySide6.QtGui import QImage

    path = os.path.expandvars(path)
    if not os.path.exists(path):
        return None
    hicon = wt.HICON()
    try:
        count = user32.PrivateExtractIconsW(
            ctypes.c_wchar_p(path), 0, size, size, ctypes.byref(hicon), None, 1, 0
        )
    except Exception:
        return None
    if not count or not hicon:
        return None
    try:
        raw = _hicon_to_argb(hicon)
        if not raw:
            return None
        data, w, h = raw
        image = QImage(data, w, h, w * 4, QImage.Format.Format_ARGB32).copy()
        # 部分老图标没有 alpha 通道（全透明），按不透明处理，否则会画不出来
        if _is_fully_transparent(image):
            image = image.convertToFormat(QImage.Format.Format_RGB32)
        return image
    finally:
        user32.DestroyIcon(hicon)


def _is_fully_transparent(image) -> bool:
    """粗略判断 alpha 是否全为 0（这类图标需要补不透明）。"""
    try:
        from PySide6.QtGui import QImage

        small = image.scaled(16, 16).convertToFormat(QImage.Format.Format_ARGB32)
        for y in range(small.height()):
            for x in range(small.width()):
                if (small.pixel(x, y) >> 24) & 0xFF:
                    return False
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- #
# .lnk 解析：快捷方式图标自带小箭头，取真实目标程序的图标才好看
# --------------------------------------------------------------------------- #
ole32 = ctypes.WinDLL("ole32")


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


_CLSID_SHELLLINK = "{00021401-0000-0000-C000-000000000046}"
_IID_ISHELLLINKW = "{000214F9-0000-0000-C000-000000000046}"
_IID_IPERSISTFILE = "{0000010B-0000-0000-C000-000000000046}"

_shortcut_cache: dict[str, str | None] = {}


def _guid(text: str) -> _GUID:
    guid = _GUID()
    ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(guid))
    return guid


def _vtable_call(ptr: int, index: int, restype, *argtypes):
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    address = ctypes.cast(vtable[index], ctypes.c_void_p).value
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(address)


def local_desktops():
    """Windows 实际的个人桌面、公共桌面，包含重定向位置。"""
    paths = []
    for csidl in (0x10, 0x19):
        buf = ctypes.create_unicode_buffer(260)
        if shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0 and buf.value:
            paths.append(buf.value)
    return paths


def packaged_item(path, size=0):
    """读取 AppsFolder 项的显示名称或图标。未注册的标识返回 None。"""
    import re
    if not re.fullmatch(r"shell:AppsFolder\\[\w.\-]+![\w.\-]+", path, re.I):
        return None
    iid = ("{bcc18b79-ba16-442f-80c4-8a59c30c463b}" if size else
           "{43826d1e-e718-42ee-bc55-a1e261c37bfe}")
    item = ctypes.c_void_p()
    initialized = ole32.CoInitialize(None) >= 0
    try:
        hr = shell32.SHCreateItemFromParsingName(ctypes.c_wchar_p(path), None, ctypes.byref(_guid(iid)),
                                                 ctypes.byref(item))
        if hr < 0 or not item:
            return None
        if not size:
            label = ctypes.c_void_p()
            get_name = _vtable_call(item, 5, ctypes.c_long, wt.DWORD, ctypes.c_void_p)
            if get_name(item, 0, ctypes.byref(label)) < 0 or not label:
                return None
            try:
                return ctypes.wstring_at(label)
            finally:
                ole32.CoTaskMemFree(label)
        bitmap = wt.HBITMAP()
        get_image = _vtable_call(item, 3, ctypes.c_long, wt.SIZE, wt.DWORD, ctypes.c_void_p)
        if get_image(item, wt.SIZE(size, size), 4, ctypes.byref(bitmap)) < 0 or not bitmap:
            return None
        try:
            from PySide6.QtGui import QImage
            raw = _bitmap_to_argb(bitmap)
            if raw:
                data, w, h = raw
                return QImage(data, w, h, w*4, QImage.Format_ARGB32_Premultiplied).copy()
        finally:
            gdi32.DeleteObject(bitmap)
    except (AttributeError, OSError):
        return None
    finally:
        if item:
            _vtable_call(item, 2, ctypes.c_ulong)(item)
        if initialized:
            ole32.CoUninitialize()
    return None


def resolve_shortcut(lnk_path: str) -> str | None:
    """返回 .lnk 指向的目标路径；解析失败返回 None。"""
    key = os.path.normcase(lnk_path)
    if key in _shortcut_cache:
        return _shortcut_cache[key]

    result: str | None = None
    initialized = ole32.CoInitialize(None) >= 0
    try:
        shell_link = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(_guid(_CLSID_SHELLLINK)),
            None,
            1,  # CLSCTX_INPROC_SERVER
            ctypes.byref(_guid(_IID_ISHELLLINKW)),
            ctypes.byref(shell_link),
        )
        if hr == 0 and shell_link:
            persist = ctypes.c_void_p()
            query = _vtable_call(shell_link, 0, ctypes.c_long, ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
            hr = query(shell_link, ctypes.byref(_guid(_IID_IPERSISTFILE)), ctypes.byref(persist))
            if hr == 0 and persist:
                load = _vtable_call(persist, 5, ctypes.c_long, ctypes.c_wchar_p, wt.DWORD)
                if load(persist, lnk_path, 0) == 0:  # STGM_READ
                    buf = ctypes.create_unicode_buffer(1024)
                    get_path = _vtable_call(
                        shell_link, 3, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, wt.DWORD
                    )
                    if get_path(shell_link, buf, 1024, None, 0) == 0 and buf.value:
                        result = buf.value
                release = _vtable_call(persist, 2, ctypes.c_ulong)
                release(persist)
            release_link = _vtable_call(shell_link, 2, ctypes.c_ulong)
            release_link(shell_link)
    except Exception:
        result = None
    finally:
        if initialized:
            ole32.CoUninitialize()

    _shortcut_cache[key] = result
    return result


# --------------------------------------------------------------------------- #
# 占位（AppBar）：让自己像系统任务栏一样「吃」掉屏幕底边的工作区
# --------------------------------------------------------------------------- #
class _APPBARDATA(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uCallbackMessage", wt.UINT),
        ("uEdge", wt.UINT),
        ("rc", RECT),
        ("lParam", wt.LPARAM),
    ]


shell32.SHAppBarMessage.argtypes = [wt.DWORD, ctypes.POINTER(_APPBARDATA)]
shell32.SHAppBarMessage.restype = ctypes.c_size_t

ABM_NEW = 0x00000000
ABM_REMOVE = 0x00000001
ABM_QUERYPOS = 0x00000002
ABM_SETPOS = 0x00000003
ABM_GETSTATE = 0x00000004
ABM_SETSTATE = 0x0000000A
ABE_LEFT = 0
ABE_TOP = 1
ABE_RIGHT = 2
ABE_BOTTOM = 3
ABS_AUTOHIDE = 0x00000001
ABS_ALWAYSONTOP = 0x00000002

# 对外名字：edge -> AppBar 边枚举
EDGE_CODES = {
    "left": ABE_LEFT,
    "top": ABE_TOP,
    "right": ABE_RIGHT,
    "bottom": ABE_BOTTOM,
}


def _appbar_data(hwnd: int, callback_msg: int = 0) -> _APPBARDATA:
    data = _APPBARDATA()
    data.cbSize = ctypes.sizeof(_APPBARDATA)
    data.hWnd = wt.HWND(hwnd) if hwnd else None
    data.uCallbackMessage = callback_msg
    return data


def appbar_register(hwnd: int, callback_msg: int) -> bool:
    data = _appbar_data(hwnd, callback_msg)
    return bool(shell32.SHAppBarMessage(ABM_NEW, ctypes.byref(data)))


def appbar_remove(hwnd: int) -> None:
    data = _appbar_data(hwnd)
    shell32.SHAppBarMessage(ABM_REMOVE, ctypes.byref(data))


def appbar_reserve(
    hwnd: int,
    edge: str,
    extent: int,
    bounds: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, int, int]:
    """用虚拟桌面物理坐标协商，保留 Shell 为其他任务栏预留的空间。"""
    if edge not in EDGE_CODES:
        edge = "bottom"
    if bounds is None:
        bounds = (0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))
    data = _appbar_data(hwnd)
    data.uEdge = EDGE_CODES[edge]
    rect = data.rc
    rect.left, rect.top, rect.right, rect.bottom = bounds
    if not shell32.SHAppBarMessage(ABM_QUERYPOS, ctypes.byref(data)):
        return (0, 0, 0, 0)
    if edge == "top":
        rect.bottom = min(rect.bottom, rect.top + extent)
    elif edge == "bottom":
        rect.top = max(rect.top, rect.bottom - extent)
    elif edge == "left":
        rect.right = min(rect.right, rect.left + extent)
    else:
        rect.left = max(rect.left, rect.right - extent)
    if not shell32.SHAppBarMessage(ABM_SETPOS, ctypes.byref(data)):
        return (0, 0, 0, 0)
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)


def appbar_reserve_bottom(
    hwnd: int, height: int, bounds: tuple[int, int, int, int] | None = None
) -> tuple[int, int, int, int]:
    """兼容旧接口：等同于 appbar_reserve(hwnd, 'bottom', height, bounds)。"""
    return appbar_reserve(hwnd, "bottom", height, bounds)


def taskbar_autohide(enabled: bool) -> None:
    """仅修改自动隐藏这一位，其他系统标志按读取结果保留。"""
    data = _appbar_data(0)
    state = shell32.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(data))
    data.lParam = (state | ABS_AUTOHIDE) if enabled else (state & ~ABS_AUTOHIDE)
    shell32.SHAppBarMessage(ABM_SETSTATE, ctypes.byref(data))


def taskbar_autohide_state() -> bool:
    data = _appbar_data(0)
    state = shell32.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(data)) or 0
    return bool(state & ABS_AUTOHIDE)


class TaskbarAutoHide:
    """只在显式接管期间申请自动隐藏，只撤销本实例实际做过的改动。"""

    def __init__(self, recovery=None):
        self._requested = False
        self._changed = False
        self.recovery = recovery
        self.failed = False
        if recovery:
            recovery.recover()

    def _release(self):
        if self.recovery:
            self.recovery.disarm()
        self._changed = False

    def observe(self):
        if self._changed and not taskbar_autohide_state():
            self._release()

    def sync(self, requested: bool) -> None:
        if self._requested == requested and (requested or not self._changed):
            return
        self.failed = False
        if requested:
            if not taskbar_autohide_state():
                if self.recovery and not self.recovery.arm():
                    self.failed = True
                    return
                taskbar_autohide(True)
                self._changed = taskbar_autohide_state()
                if not self._changed:
                    self._release()
                    self.failed = True
        elif self._changed:
            if taskbar_autohide_state():
                taskbar_autohide(False)
            if not taskbar_autohide_state():
                self._release()
            else:
                self.failed = True
        self._requested = requested


# --------------------------------------------------------------------------- #
# WinEvent 钩子：窗口开始最小化时通知我们（比轮询灵敏）
# --------------------------------------------------------------------------- #
EVENT_SYSTEM_MINIMIZESTART = 0x0016
WINEVENT_OUTOFCONTEXT = 0x0000
WINEVENT_SKIPOWNPROCESS = 0x0002
_MINIMIZE_HOOK_CB = ctypes.WINFUNCTYPE(
    None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG, wt.LONG, wt.DWORD, wt.DWORD
)
user32.SetWinEventHook.argtypes = [
    wt.DWORD, wt.DWORD, wt.HMODULE, _MINIMIZE_HOOK_CB, wt.DWORD, wt.DWORD, wt.DWORD
]
user32.SetWinEventHook.restype = wt.HANDLE
user32.UnhookWinEvent.argtypes = [wt.HANDLE]
user32.UnhookWinEvent.restype = wt.BOOL
_hook_cb_ref = None
_hook_handle = None


def set_minimize_hook(on_minimize):
    """回调只排队投递句柄。Qt 在 GUI 线程异步处理，不依赖某个栏的 HWND。"""
    global _hook_cb_ref, _hook_handle
    clear_minimize_hook()

    @_MINIMIZE_HOOK_CB
    def callback(_handle, _event, hwnd, _obj, _child, _thread, _time):
        if hwnd:
            on_minimize(int(hwnd))

    _hook_handle = user32.SetWinEventHook(
        EVENT_SYSTEM_MINIMIZESTART, EVENT_SYSTEM_MINIMIZESTART, None, callback,
        0, 0, WINEVENT_OUTOFCONTEXT | WINEVENT_SKIPOWNPROCESS,
    )
    _hook_cb_ref = callback if _hook_handle else None
    return _hook_handle or 0


def clear_minimize_hook() -> None:
    global _hook_cb_ref, _hook_handle
    if _hook_handle and not user32.UnhookWinEvent(_hook_handle):
        raise ctypes.WinError(ctypes.get_last_error())
    _hook_handle = _hook_cb_ref = None



class ShellEvents:
    """在本应用窗口接收 Shell 创建、前台和闪烁通知。未提供接口时继续使用轮询。"""
    def __init__(self):
        self.hwnd = 0
        self.message = 0

    def bind(self, hwnd):
        self.close()
        try:
            user32.RegisterShellHookWindow.argtypes = [wt.HWND]
            user32.DeregisterShellHookWindow.argtypes = [wt.HWND]
            user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
            self.message = user32.RegisterWindowMessageW("SHELLHOOK")
            if self.message and user32.RegisterShellHookWindow(hwnd):
                self.hwnd = hwnd
        except (AttributeError, OSError):
            self.hwnd = 0

    def close(self):
        if self.hwnd:
            user32.DeregisterShellHookWindow(self.hwnd)
            self.hwnd = 0
