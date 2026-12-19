"""Windows 的 Qt 屏幕原点保留物理坐标，只有相对原点的距离需要缩放。"""

from PySide6.QtCore import QRect


def scale(screen):
    return float(screen.devicePixelRatio()) if screen else 1.0


def native_bounds(screen):
    geo = screen.geometry()
    factor = scale(screen)
    return (geo.x(), geo.y(), geo.x() + round(geo.width() * factor),
            geo.y() + round(geo.height() * factor))


def logical_rect(rect, screen):
    x, y, w, h = rect
    geo = screen.geometry()
    factor = scale(screen)
    return QRect(geo.x() + round((x - geo.x()) / factor),
                 geo.y() + round((y - geo.y()) / factor),
                 round(w / factor), round(h / factor))


def locate(rect, screens):
    """按物理交叠面积选择显示器。拒绝已经被移出桌面的最小化占位矩形。"""
    source = QRect(*rect)
    best, area = None, 0
    for screen in screens:
        left, top, right, bottom = native_bounds(screen)
        shared = source.intersected(QRect(left, top, right - left, bottom - top))
        size = shared.width() * shared.height()
        if not shared.isEmpty() and size > area:
            best, area = screen, size
    if best is None:
        return None, QRect()
    return best, logical_rect(rect, best).intersected(best.geometry())


def _device(name):
    """EnumDisplayDevices 的接口路径包含显示器设备实例，区别于 DISPLAY1 之类序号。"""
    import ctypes as c
    import ctypes.wintypes as wt

    class Device(c.Structure):
        _fields_ = [("size", wt.DWORD), ("name", wt.WCHAR * 32), ("model", wt.WCHAR * 128),
                    ("flags", wt.DWORD), ("identifier", wt.WCHAR * 128), ("key", wt.WCHAR * 128)]

    enumerate_device = c.WinDLL("user32").EnumDisplayDevicesW
    enumerate_device.argtypes = [wt.LPCWSTR, wt.DWORD, c.POINTER(Device), wt.DWORD]
    info = Device()
    info.size = c.sizeof(info)
    if name and enumerate_device(name, 0, c.byref(info), 1):
        return info.identifier
    return ""


def identity(screen):
    """序列号优先，回退到显示接口。只持久化不可直接展示硬件信息的摘要。"""
    from hashlib import sha256

    def value(key):
        getter = getattr(screen, key, None)
        return (getter() or "").strip().casefold() if getter else ""
    serial = value("serialNumber")
    if serial.strip("0 -") and serial not in ("unknown", "default", "n/a"):
        key = "|".join((value("manufacturer"), value("model"), serial))
    else:
        key = _device(value("name")).casefold() or "|".join(
            (value("manufacturer"), value("model"), value("name")))
    return sha256(key.encode("utf8")).hexdigest()[:32] if key.strip("|") else ""


def remember(opts, screens):
    """第一次载入旧配置时将序号绑定到当前物理屏。缺屏期间始终保留原绑定。"""
    if opts.screen >= 0 and not opts.screen_uid and opts.screen < len(screens):
        opts.screen_uid = identity(screens[opts.screen])


def selection(opts, screens):
    if opts.screen < 0 or not screens:
        return None
    if opts.screen_uid:
        matches = [i for i, screen in enumerate(screens) if identity(screen) == opts.screen_uid]
        return opts.screen if opts.screen in matches else (matches[0] if matches else None)
    return opts.screen if opts.screen < len(screens) else None


def covered(screen, rect, tolerance=2):
    if not screen or not rect:
        return False
    left, top, right, bottom = native_bounds(screen)
    x, y, w, h = rect
    return (x <= left + tolerance and y <= top + tolerance and
            x + w >= right - tolerance and y + h >= bottom - tolerance)
