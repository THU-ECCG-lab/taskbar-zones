"""正在运行的窗口：枚举、激活、关闭、取所属程序。

只依赖 user32 / kernel32 / dwmapi，不注入、不 Hook。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

user32.GetForegroundWindow.restype = wt.HWND
user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetClientRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
user32.ClientToScreen.argtypes = [wt.HWND, ctypes.POINTER(wt.POINT)]
user32.GetWindowTextLengthW.argtypes = [wt.HWND]
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.IsWindowVisible.argtypes = [wt.HWND]
user32.IsWindowVisible.restype = wt.BOOL
user32.IsIconic.argtypes = [wt.HWND]
user32.IsIconic.restype = wt.BOOL
user32.GetWindowLongW.argtypes = [wt.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = ctypes.c_long
user32.GetWindow.argtypes = [wt.HWND, wt.UINT]
user32.GetWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.BringWindowToTop.argtypes = [wt.HWND]
user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
user32.IsWindow.argtypes = [wt.HWND]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]

kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.OpenProcess.restype = wt.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [wt.HANDLE, wt.DWORD, wt.LPWSTR, ctypes.POINTER(wt.DWORD)]
kernel32.CloseHandle.argtypes = [wt.HANDLE]

user32.GetWindowRect.argtypes = [wt.HWND, ctypes.c_void_p]
user32.GetWindowRect.restype = wt.BOOL


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _PLACEMENT(ctypes.Structure):
    _fields_ = [
        ("length", wt.UINT), ("flags", wt.UINT), ("showCmd", wt.UINT),
        ("minPosition", wt.POINT), ("maxPosition", wt.POINT), ("normalPosition", _RECT),
    ]


def normal_rect(hwnd):
    """首轮轮询前窗口已经最小化时，用系统记录的还原位置估计起点。"""
    placement = _PLACEMENT()
    placement.length = ctypes.sizeof(placement)
    if user32.GetWindowPlacement(wt.HWND(hwnd), ctypes.byref(placement)):
        rect = placement.normalPosition
        return rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
    return None


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """窗口在屏幕坐标里的 (left, top, width, height)；拿不到返回全 0。"""
    rect = _RECT()
    if not user32.GetWindowRect(wt.HWND(hwnd), ctypes.byref(rect)):
        return (0, 0, 0, 0)
    return (rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
GW_OWNER = 4
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WM_CLOSE = 0x0010
SW_RESTORE = 9
SW_MINIMIZE = 6


class WindowInfo:
    __slots__ = ("hwnd", "title", "pid", "exe", "minimized", "rect")

    def __init__(
        self, hwnd: int, title: str, pid: int, exe: str, minimized: bool,
        rect: tuple[int, int, int, int] = (0, 0, 0, 0),
    ) -> None:
        self.hwnd = hwnd
        self.title = title
        self.pid = pid
        self.exe = exe
        self.minimized = minimized
        self.rect = rect  # 屏幕坐标 (left, top, width, height)，缩入动效的起点

    @property
    def key(self) -> str:
        """按可执行文件名归组，同一个程序的多开窗口归到一起。"""
        return exe_key(self.exe)

    def same_as(self, other: "WindowInfo") -> bool:
        return (
            self.hwnd == other.hwnd
            and self.title == other.title
            and self.minimized == other.minimized
        )

    def __repr__(self) -> str:  # 调试用
        return f"<Window {self.title!r} {self.exe} min={self.minimized}>"


def exe_key(path: str) -> str:
    """把 exe / lnk 路径归一到「名字」级别，用于匹配固定项与运行窗口。"""
    if not path:
        return ""
    cleaned = os.path.expandvars(path.strip().strip('"')).rstrip("\\/")
    base = os.path.basename(cleaned)
    stem = os.path.splitext(base)[0] if base.lower().endswith((".lnk", ".exe", ".url")) else base
    name = stem.lower()
    if name == "calculatorapp" and "\\microsoft.windowscalculator_" in cleaned.casefold():
        return "calc"
    return {"ms-settings:": "systemsettings", "ms-screenclip:": "snippingtool"}.get(name, name)


def process_exe(pid: int) -> str:
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wt.DWORD(1024)
        buf = ctypes.create_unicode_buffer(size.value)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(handle)


def _is_cloaked(hwnd: int) -> bool:
    value = wt.DWORD(0)
    try:
        hr = dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd), ctypes.c_uint(DWMWA_CLOAKED), ctypes.byref(value), ctypes.sizeof(value)
        )
        return hr == 0 and value.value != 0
    except Exception:
        return False


def _should_skip(hwnd: int, own_pid: int) -> bool:
    if not user32.IsWindowVisible(hwnd):
        return True
    if user32.GetWindowTextLengthW(hwnd) == 0:
        return True
    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if ex_style & WS_EX_TOOLWINDOW and not (ex_style & WS_EX_APPWINDOW):
        return True
    owner = user32.GetWindow(hwnd, GW_OWNER)
    if owner and not (ex_style & WS_EX_APPWINDOW):
        return True
    if _is_cloaked(hwnd):
        return True
    pid = wt.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if pid.value == own_pid:
        return True
    return False


def window_info(hwnd: int) -> "WindowInfo | None":
    """单个窗口的信息（给缩小动效取缩小前的位置用）。"""
    try:
        hwnd = int(hwnd)
        if not user32.IsWindow(wt.HWND(hwnd)) or not user32.IsWindowVisible(wt.HWND(hwnd)):
            return None
        if _should_skip(hwnd, 0):
            return None
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 2)
        user32.GetWindowTextW(hwnd, buf, length + 2)
        title = buf.value.strip()
        if not title:
            return None
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = process_exe(pid.value)
        return WindowInfo(
            hwnd=hwnd,
            title=title,
            pid=int(pid.value),
            exe=exe,
            minimized=bool(user32.IsIconic(hwnd)),
            rect=window_rect(hwnd),
        )
    except Exception:
        return None


def list_windows(own_pids: set[int] | None = None) -> list[WindowInfo]:
    """枚举「Alt+Tab 里会出现」的窗口，按最近激活顺序无法拿到，这里按枚举顺序。"""
    own_pids = set(own_pids or ()) | {os.getpid()}
    result: list[WindowInfo] = []
    seen: set[int] = set()

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _enum(hwnd, _lparam):
        if hwnd in seen:
            return True
        seen.add(hwnd)
        if _should_skip(hwnd, 0):
            return True
        pid = wt.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in own_pids:
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 2)
        user32.GetWindowTextW(hwnd, buf, length + 2)
        title = buf.value.strip()
        if not title:
            return True
        result.append(
            WindowInfo(
                hwnd=int(hwnd),
                title=title,
                pid=int(pid.value),
                exe=process_exe(pid.value),
                minimized=bool(user32.IsIconic(hwnd)),
                rect=window_rect(int(hwnd)),
            )
        )
        return True

    user32.EnumWindows(_enum, 0)
    return result


def _force_foreground(hwnd: int) -> None:
    """Windows 限制后台程序抢焦点，先 AttachThreadInput 再 SetForegroundWindow。"""
    foreground = user32.GetForegroundWindow()
    if foreground == hwnd:
        return
    current_tid = kernel32.GetCurrentThreadId()
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)
    fg_tid = user32.GetWindowThreadProcessId(foreground, None) if foreground else 0
    attached: list[int] = []
    try:
        for tid in (target_tid, fg_tid):
            if tid and tid != current_tid and user32.AttachThreadInput(current_tid, tid, True):
                attached.append(tid)
        user32.BringWindowToTop(wt.HWND(hwnd))
        user32.SetForegroundWindow(wt.HWND(hwnd))
    finally:
        for tid in attached:
            user32.AttachThreadInput(current_tid, tid, False)


def belongs_to(hwnd, pid):
    actual = wt.DWORD()
    return bool(pid and user32.GetWindowThreadProcessId(hwnd, ctypes.byref(actual)) and actual.value == pid)


def focus(hwnd: int, pid: int) -> bool:
    """选择预览卡片或滚轮切换时，已激活的窗口保持在前台。"""
    if not belongs_to(hwnd, pid):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    _force_foreground(hwnd)
    return True


def activate(hwnd: int) -> bool:
    """点击窗口图标的行为：最小化则还原，已在前台则最小化，否则切到前台。"""
    if not user32.IsWindow(wt.HWND(hwnd)):
        return False
    if user32.IsIconic(wt.HWND(hwnd)):
        user32.ShowWindow(wt.HWND(hwnd), SW_RESTORE)
        _force_foreground(hwnd)
        return True
    if user32.GetForegroundWindow() == hwnd:
        user32.ShowWindow(wt.HWND(hwnd), SW_MINIMIZE)
        return True
    _force_foreground(hwnd)
    return True


def close_window(hwnd: int) -> None:
    if user32.IsWindow(wt.HWND(hwnd)):
        user32.PostMessageW(wt.HWND(hwnd), WM_CLOSE, 0, 0)


def fullscreen_client(hwnd):
    """只比较客户区和显示器的物理边界。普通最大化的标题栏、任务栏不计为全屏。"""
    pid = wt.DWORD()
    if (not hwnd or not user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            or pid.value == os.getpid() or user32.IsIconic(hwnd)
            or not user32.IsWindowVisible(hwnd) or _is_cloaked(hwnd)):
        return None
    cls = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, cls, len(cls))
    if cls.value in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "#32768"):
        return None
    if user32.GetWindowLongW(hwnd, -16) & 0x00C00000 == 0x00C00000:  # WS_CAPTION
        return None
    client, origin = wt.RECT(), wt.POINT()
    if (not user32.GetClientRect(hwnd, ctypes.byref(client)) or
            not user32.ClientToScreen(hwnd, ctypes.byref(origin))):
        return None
    return origin.x, origin.y, client.right - client.left, client.bottom - client.top
