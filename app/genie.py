"""缩入分区栏。沿靠近分区栏的一边收口，再让其余画面沿曲线滑入。"""
from __future__ import annotations

import time
from functools import lru_cache

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from . import displays, window_frame
from .motion import FrameBudget, rate
from .effects import effect


@lru_cache(maxsize=1)
def _inverse_density():
    # 段密度 ∝ 1 + 3 * smoothstep 的导数，弯曲最陡处条带更窄。
    values = []
    for i in range(2049):
        left, right = 0., 1.
        for _ in range(16):
            mid = (left + right) * .5
            if mid * .25 + .75 * _smooth(mid) < i / 2048:
                left = mid
            else:
                right = mid
        values.append((left + right) * .5)
    return tuple(values)


def _smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def _native(rect, screen):
    origin = screen.geometry().topLeft()
    ratio = displays.scale(screen)
    return QRect(origin + (rect.topLeft() - origin) * ratio, rect.size() * ratio)


class Funnel:
    """用一个轴描述下、上、右、左四种方向，所有坐标均以物理像素为单位。"""

    def __init__(self, src: QRect, dst: QRect, edge: str):
        dx = dst.center().x() - src.center().x()
        dy = dst.center().y() - src.center().y()
        self.horizontal = edge in ("left", "right")
        # 远端显示器上的目标优先按屏幕之间的主要位移方向收口。
        if abs(dx) > src.width() and abs(dx) > 1.4 * abs(dy):
            self.horizontal = True
        elif abs(dy) > src.height() and abs(dy) > 1.4 * abs(dx):
            self.horizontal = False
        if self.horizontal:
            self.sign = 1 if dx >= 0 else -1
            self.length, self.width = src.width(), src.height()
            start, self.left = src.x(), src.y()
            target, self.center = dst.center().x(), dst.center().y()
        else:
            self.sign = 1 if dy >= 0 else -1
            self.length, self.width = src.height(), src.width()
            start, self.left = src.y(), src.x()
            target, self.center = dst.center().y(), dst.center().x()
        self.origin = start if self.sign > 0 else start + self.length
        self.distance = max(1, (target - self.origin) * self.sign)
        self.mouth = max(2, min(dst.width(), dst.height()) * 0.44)
        self.count = max(48, (self.length + 3) // 4)

    def shape(self, t, intensity=1., elasticity=1., pinch_after=0.):
        # 统一的连续几何，着色器和 DWM 兼容路径共享四个方向的模型。
        delay = max(.045, .12 * elasticity)
        reach = _smooth(t / .46)
        flow = _smooth((t - delay) / (1 - delay))
        lead = self.length + (self.distance - self.length) * reach
        trail = min(lead, self.distance * flow)
        # 在连续纹理就绪前只推进纵向位移，第一段画面保持完整，避免起步时的粗锯齿。
        width = .44 + (1 - intensity) * .13
        pinch = _smooth((t - pinch_after) / (width * (1 - pinch_after)))
        return (self.origin, self.sign, self.left, self.width, lead, trail,
                1 - _smooth((t - .46) / .54), pinch, self.center, self.mouth, int(self.horizontal))

    def frame(self, t, texture, limit, shape=None):
        shape = shape or self.shape(t)
        leading, trailing = round(shape[4]), round(shape[5])
        extent = leading - trailing
        if extent <= 0 or t >= 1.0:
            return []
        tw, th = texture
        length = tw if self.horizontal else th
        remaining = max(1, round(length * shape[6]))
        count = min(remaining, limit, extent)
        pinch = shape[7]
        # 从后沿到前沿对曲线长度重新采样，贴近出口时平缓过渡回均匀分布。
        z0 = trailing / leading
        base = .25 * z0 + .75 * _smooth(z0)
        inv = _inverse_density() if pinch > 0.01 and count < min(remaining, extent) else None
        dst_prev = src_prev = 0
        strips = []
        midpoint = self.left + self.width * .5
        a = self.origin + self.sign * trailing
        u = 0 if self.sign > 0 else length
        for i in range(1, count + 1):
            # 相邻带共享边界，反向时同步反转采样顺序，保持文字朝向。
            p = i / count
            if inv and i != count:
                k = inv[round((base + (1 - base) * p) * 2048)]
                p += pinch * ((k - z0) / (1 - z0) - p)
            dst_prev = min(extent - count + i, max(dst_prev + 1, round(extent * p)))
            src_prev = min(remaining - count + i, max(src_prev + 1, round(remaining * p)))
            b = self.origin + self.sign * (trailing + dst_prev)
            v = src_prev
            if self.sign < 0:
                v = length - v
            z = ((a + b) * 0.5 - self.origin) * self.sign / leading
            bend = pinch * z * z * (3 - 2 * z)
            width = self.width + (self.mouth - self.width) * bend
            middle = midpoint + (self.center - midpoint) * bend
            lo, hi = round(middle - width * .5), round(middle + width * .5)
            if self.sign > 0:
                start, end, first, last = a, b, u, v
            else:
                start, end, first, last = b, a, v, u
            if self.horizontal:
                strips.append(((first, 0, last, th), (start, lo, end, hi)))
            else:
                strips.append(((0, first, tw, last), (lo, start, hi, end)))
            a, u = b, v
        return strips


class PreviewPipeline:
    """控制器共享一套显卡设备。关闭动效、切换屏幕或退出时释放。"""
    def __init__(self):
        self.relay = None
        self.fault = ""
        self.enabled = False

    def set_enabled(self, enabled):
        self.enabled = enabled
        if not enabled:
            self.close()
            self.fault = ""

    def warm(self):
        if (not self.enabled or self.relay or self.fault or
                QGuiApplication.platformName() != "windows"):
            return
        _inverse_density()
        rects = [displays.native_bounds(s) for s in QGuiApplication.screens()]
        if not rects:
            return
        w = min(2880, max(r - x for x, y, r, b in rects))
        h = min(1800, max(b - y for x, y, r, b in rects))
        try:
            from .gpu_genie import Relay
            self.relay = Relay(w, h, min(r[0] for r in rects), min(r[1] for r in rects))
        except Exception as exc:
            self.fault = str(exc)

    def close(self):
        if self.relay:
            self.relay.close()
            self.relay = None


class GenieOverlay(QWidget):
    """整窗变形。首帧先显示原生预览，显卡就绪后无缝接管。"""
    def __init__(self, src, dst, edge, theme, source_screen, target_screen, hwnd=0, pid=0,
                 *, relay=None, options=None, reverse=False):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.theme = theme
        self.hwnd, self.pid = hwnd, pid
        self.relay = relay
        self.ticket = self.gpu = self.slices = None
        self.strips = []
        self.reverse = reverse
        self.fx = effect("restore" if reverse else "genie", options)
        self.opacity = 255
        self.disposed = False
        self.submitted = self.misses = self.gpu_frames = 0
        self.last_shape = None
        self.fault = ""
        self.ready_ms = None
        self.pinch_after = 0.
        self.budget = FrameBudget(rate(source_screen, target_screen), getattr(options, "adaptive", True))
        self._native = QGuiApplication.platformName() == "windows"
        source = _native(src, source_screen)
        target = _native(dst, target_screen)
        self.bounds = source.united(target).adjusted(-1, -1, 1, 1)
        # 最大化窗口有一圈不可见的可调整大小边框。跨入低刷新率邻屏会让
        # 合成器以慢屏节奏显示整层，故仅裁掉同屏且非常窄的系统边框。
        if source_screen == target_screen:
            x, y, r, b = displays.native_bounds(source_screen)
            display = QRect(x, y, r - x, b - y)
            pad = round(13 * displays.scale(source_screen))
            if display.adjusted(-pad, -pad, pad, pad).contains(self.bounds):
                self.bounds = self.bounds.intersected(display)
        self.setGeometry(displays.logical_rect(self.bounds.getRect(), source_screen))
        origin = self.bounds.topLeft()
        source.translate(-origin)
        target.translate(-origin)
        self.funnel = Funnel(source, target, edge)
        self.offset = (0, 0)
        self.capacity = min(self.budget.limit, self.funnel.count)
        self.started = time.perf_counter()
        self.show()
        if self._native:
            window_frame.position_overlay(int(self.winId()), self.bounds)
        self.raise_()
        if self._native and hwnd and window_frame.allowed(hwnd, pid):
            if relay and self.bounds.width() * self.bounds.height() <= 14_000_000:
                try:
                    self.ticket = relay.begin(hwnd, pid)
                    if self.ticket:
                        from .gpu_genie import Target
                        self.gpu = Target(relay.gpu, int(self.winId()), self.bounds.width(), self.bounds.height())
                except Exception as exc:
                    self._drop_gpu(exc)
            self._compat((min(48, self.capacity) if reverse else 1) if self.ticket else self.capacity)
            if self.slices.handles:
                width, height = self.slices.size
                dw, dh = source.width() - width, source.height() - height
                if 0 <= dw <= 48 and 0 <= dh <= 48:
                    x, y = dw // 2, max(0, dh - dw // 2)
                    self.offset = self.slices.offset = x, y
                    self.funnel = Funnel(QRect(source.x()+x, source.y()+y, width, height), target, edge)
        self.progress(0.)

    @property
    def hz(self):
        return self.budget.hz

    @property
    def live(self):
        return bool((self.gpu and self.gpu.visible) or (self.slices and self.slices.handles))

    def _compat(self, capacity):
        if self.slices:
            self.slices.close()
        self.slices = window_frame.WindowSlices(int(self.winId()), self.hwnd, self.pid, capacity)
        self.slices.offset = self.offset

    def _drop_gpu(self, exc=None):
        if exc:
            self.fault = str(exc)
        if self.ticket:
            self.relay.release(self.ticket)
            self.ticket = None
        if self.gpu:
            self.gpu.close()
            self.gpu = None

    def progress(self, t):
        if self.disposed:
            return
        started = time.perf_counter()
        self.t = 1. - t if self.reverse else t
        self.opacity = round(255 * (1 - _smooth((self.t - .88) / .12)))
        accepted = True
        if (self.live or self.ticket) and not window_frame.allowed(self.hwnd, self.pid):
            self._drop_gpu()
            self.slices.close()
        if self.ticket:
            try:
                if self.relay.receive(self.ticket, self.gpu):
                    self.relay.release(self.ticket)
                    self.ticket = None
                    self.ready_ms = (time.perf_counter() - self.started) * 1000
                elif started - self.started > .068 or t > .38:
                    raise OSError("relay timeout")
                elif not self.reverse:
                    self.pinch_after = t
            except Exception as exc:
                self._drop_gpu(exc)
                self._compat(self.capacity)
        shape = self.funnel.shape(self.t, self.fx.intensity, self.fx.spring, self.pinch_after)
        if self.gpu and not self.ticket:
            try:
                accepted = self.gpu.render(shape, self.opacity / 255.)
                if accepted:
                    self.gpu_frames += 1
                    if self.slices.handles:
                        self.slices.close()
                        self.strips = []
                        self.update()
            except Exception as exc:
                self._drop_gpu(exc)
                self._compat(self.capacity)
        if not self.gpu or not self.gpu.visible:
            texture = self.slices.size if self.live else (self.bounds.width(), self.bounds.height())
            limit = min(len(self.slices.handles), self.budget.limit) if self.live else 96
            self.strips = self.funnel.frame(self.t, texture, limit, shape)
            if not self.live or not self.slices.render(self.strips, self.opacity):
                self.update()
        if accepted:
            self.submitted += 1
            self.last_shape = shape
        else:
            self.misses += 1
        self.budget.observe(started, time.perf_counter() - started, accepted)

    def paintEvent(self, event):
        if self.live or not self.strips:
            return
        # 受保护或合成器不可用时只画浮点轮廓，绝不截取桌面。
        origin, sign, left, width, lead, trail, _, pinch, center, mouth, horizontal = (
            self.funnel.shape(self.t, self.fx.intensity, self.fx.spring, self.pinch_after))
        path = QPainterPath()
        for side in (-1, 1):
            for i in range(73):
                a = trail + (lead - trail) * ((i if side < 0 else 72 - i) / 72)
                k = pinch * _smooth(a / max(lead, .001))
                u = origin + sign * a
                v = (left + (1 + side) * width * .5) * (1 - k) + (center + side * mouth * .5) * k
                (path.moveTo if not i and side < 0 else path.lineTo)(*((u, v) if horizontal else (v, u)))
        path.closeSubpath()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(self.width() / self.bounds.width(), self.height() / self.bounds.height())
        painter.setOpacity(self.opacity / 255)
        fill = QColor(self.theme["soft"])
        fill.setAlpha(166)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(self.theme["muted"]), 1.3))
        painter.drawPath(path)
        painter.end()

    def dispose(self):
        if self.disposed:
            return
        self.disposed = True
        self.hide()
        self._drop_gpu()
        if self.slices:
            self.slices.close()
        self.deleteLater()
