"""Windows 11 原生亚克力衬底和共享的浮点外轮廓绘制。"""
from __future__ import annotations

import ctypes as c
import sys

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QRadialGradient
from PySide6.QtWidgets import QApplication, QWidget

from . import displays
from .motion import clamp

_USER = c.WinDLL("user32")
_DWM = c.WinDLL("dwmapi")
_P = c.c_void_p
_I = c.c_int
_USER.SetWindowPos.argtypes = [_P, _P, _I, _I, _I, _I, c.c_uint]
_DWM.DwmSetWindowAttribute.argtypes = [_P, c.c_uint, _P, c.c_uint]


def tint(color, alpha):
    v = QColor(color)
    v.setAlphaF(clamp(alpha))
    return v


def _attr(hwnd, key, value):
    arg = _I(value)
    return _DWM.DwmSetWindowAttribute(hwnd, key, c.byref(arg), 4) == 0


class Backdrop(QWidget):
    """系统圆角固定为 8 DIP。独立的衬底只填充自绘圆角内部，永不接收输入。"""
    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput
                         | Qt.NoDropShadowWindowHint)
        self.setObjectName("TaskbarZonesBackdrop")
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.applied = None
        self.ok = False
        self._position = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0, 1))
        p.end()

    def sync(self, bar):
        opts = bar.config.bar
        use = (opts.blur and opts.skin in ("fluent", "liquid") and opts.opacity >= .55 and
               bar.isVisible() and not bar.island.isVisible() and not getattr(bar, "_avoiding", False)
               and QApplication.platformName() == "windows" and sys.getwindowsversion().build >= 22621)
        if not use:
            if self.isVisible():
                self.hide()
            self._position = None
            return False
        hwnd = int(self.winId())
        key = hwnd, bar.theme["name"], bar._docked()
        if self.applied != key:
            self.applied = key
            _attr(hwnd, 20, int(key[1] == "dark"))  # DWMWA_USE_IMMERSIVE_DARK_MODE
            _attr(hwnd, 33, 1 if key[2] else 2)     # DWMWA_WINDOW_CORNER_PREFERENCE
            _attr(hwnd, 34, -2)                     # DWMWA_COLOR_NONE
            self.ok = _attr(hwnd, 38, 3)            # DWMSBT_TRANSIENTWINDOW
        if not self.ok:
            self.hide()
            return False
        bounds = bar.frameGeometry()
        if not bar._docked():
            inset = max(0, int((bar._radius() - 8) * .293 + 1.1))
            bounds = bounds.adjusted(inset, inset, -inset, -inset)
        signature = int(bar.winId()), bounds.getRect(), displays.scale(bar._screen())
        if not self.isVisible() or self._position != signature:
            self._position = signature
            self.setGeometry(bounds)
            if not self.isVisible():
                self.show()
            # 保持在实际可点击的栏后面。禁止激活和向上提升所有者窗口。
            if not _USER.SetWindowPos(hwnd, signature[0], 0, 0, 0, 0, 0x0013 | 0x0200):
                self.hide()
                return False
        return True


def shell(p, rect, radius, theme, *, light=None, power=0., solid=False, tab=False, material=False):
    """外轮廓只画一次。圆角和高光随几何变化，边缘使用抗锯齿覆盖。"""
    rect = QRectF(rect)
    radius = clamp(radius, 0, min(rect.width(), rect.height()) * .5)
    skin = theme.get("skin", "fluent")
    dark = theme["name"] == "dark"
    glass = skin in ("fluent", "liquid")
    liquid = skin == "liquid"
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    if glass:
        base = (.59 if liquid else .77) if material else (.86 if liquid else .94)
        if solid:
            base = 1.
        gradient = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        gradient.setColorAt(0, tint(theme["soft"], min(1., base + .055)))
        gradient.setColorAt(.46, tint(theme["bg"], base))
        gradient.setColorAt(1, tint(theme["bg"], min(1., base + .045)))
        p.fillPath(path, gradient)
    else:
        p.fillPath(path, QColor(theme["bg"]))
    if skin != "minimal":
        border = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        border.setColorAt(0, tint("#ffffff", .24 if dark else .96) if glass else QColor(theme["border"]))
        border.setColorAt(1, tint(theme["border"], .91))
        p.setPen(QPen(border, 1.))
        p.setBrush(Qt.NoBrush)
        p.drawPath(path)
    if glass and light is not None and power > .001:
        p.setClipPath(path)
        pt = QPointF(light.x(), rect.top() if light.y() < rect.center().y() else rect.bottom())
        g = QRadialGradient(pt, (138 if liquid else 95) * min(1.3, rect.height()/37))
        g.setColorAt(0, tint("#f5fcff", min(1., power * (.29 if liquid else .125))))
        g.setColorAt(.72, tint("#b2e7ff", .035 * power))
        g.setColorAt(1, tint("#b2e7ff", 0))
        p.fillPath(path, g)
        g.setColorAt(0, tint("#ffffff", min(1., .94 * power)))
        g.setColorAt(.65, tint("#c1edff", .10 * power))
        p.setPen(QPen(g, 2.8 if liquid else 1.7))
        p.drawPath(path)
    p.restore()
    return path


def zone_plate(p, rect, color, options, compact=False):
    rect = QRectF(rect).adjusted(0, .5, 0, -.5)
    if compact and rect.height() > 32:
        rect.adjust(0, (rect.height()-32) / 2, 0, -(rect.height()-32) / 2)
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    if compact or options.zone_capsules:
        radius = min(13. if not compact else 16., rect.height()/2, rect.width()/2)
        p.setBrush(tint(color, (.035 if options.skin != "minimal" else .022) + options.zone_tint / 130))
        if compact:
            p.setPen(QPen(tint(color, .36), 1.))
            rect.adjust(.5, .5, -.5, -.5)
        p.drawRoundedRect(rect, radius, radius)
    if options.zone_underline and not compact:
        p.setPen(Qt.NoPen)
        p.setBrush(tint(color, .64))
        w = min(34, rect.width() * .30)
        p.drawRoundedRect(QRectF(rect.center().x() - w/2, rect.bottom() - 1.6, w, 1.6), .8, .8)
    p.restore()
