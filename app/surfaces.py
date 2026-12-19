"""只画本应用控件的过渡层，永远不接管桌面焦点或点击。"""
from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from .motion import Motion, clamp, spring
from .effects import effect
from . import glass


class Surface(QWidget):
    def __init__(self, bar):
        super().__init__(bar, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
                         | Qt.WindowDoesNotAcceptFocus | Qt.WindowTransparentForInput)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.bar = bar
        self.fx = Motion(self, "tooltip")


class MorphTip(Surface):
    """悬停提示跨图标连续滑动，先行的一边先到。"""
    def __init__(self, bar):
        super().__init__(bar)
        self.lines = []
        self.timeout = QTimer(self, singleShot=True)
        self.timeout.timeout.connect(self.dismiss)

    def present(self, widget):
        if not widget.toolTip() or not widget.isVisible():
            return
        self.timeout.stop()
        fm = QFontMetrics(self.font())
        self.lines = [fm.elidedText(s, Qt.ElideRight, 410) for s in widget.toolTip().splitlines()[:7]]
        w = 24 + max((fm.horizontalAdvance(s) for s in self.lines), default=0)
        h = 14 + len(self.lines) * fm.height()
        screen = self.bar._screen().availableGeometry()
        button = QRect(widget.mapToGlobal(QPoint()), widget.size())
        bar = self.bar.frameGeometry()
        x = int(clamp(button.center().x() - w/2, screen.left()+3, screen.right()-w-3))
        y = bar.top() - h - 8
        if y < screen.top():
            y = bar.bottom() + 8
        if not self.isVisible():
            self.fx.reset(left=x+6, right=x+w-6, top=y+3, height=h, alpha=0.)
        rightwards = x + w/2 >= (self.fx["left"] + self.fx["right"])/2
        self.fx.to("left", x, 215 if rightwards else 145, spring)
        self.fx.to("right", x+w, 145 if rightwards else 215, spring)
        self.fx.to("top", y, 165)
        self.fx.to("height", h, 165)
        self.fx.to("alpha", 1., 120)
        self.motion_frame()
        self.show()
        self.raise_()
        self.timeout.start(5200)

    def dismiss(self):
        self.timeout.stop()
        if self.isVisible():
            self.fx.to("alpha", 0., 95)
            if not self.fx.tracks:
                self.hide()

    def clear(self):
        self.timeout.stop()
        self.fx.reset(alpha=0.)
        self.hide()

    def motion_frame(self):
        if self.fx["alpha"] <= .001 and "alpha" not in self.fx.tracks:
            self.hide()
            return
        self.setGeometry(round(self.fx["left"]), round(self.fx["top"]),
                         max(15, round(self.fx["right"] - self.fx["left"])), round(self.fx["height"]))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self.bar.theme
        p.setOpacity(self.fx["alpha"])
        p.setPen(QPen(QColor(t["border"])))
        p.setBrush(QColor(t["soft"]))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 10, 10)
        p.setClipRect(self.rect().adjusted(6, 4, -6, -4))
        step = p.fontMetrics().height()
        for i, line in enumerate(self.lines):
            p.setPen(QColor(t["muted" if i else "fg"]))
            p.drawText(QRect(0, 7 + step*i, self.width(), step), Qt.AlignCenter, line)


def smooth(t):
    t = clamp(t)
    return t * t * (3. - 2. * t)


def interpolate(a, b, t, h=None):
    h = t if h is None else h
    return QRectF(a.x() + (b.x()-a.x())*t, a.y() + (b.y()-a.y())*h,
                  a.width() + (b.width()-a.width())*t, a.height() + (b.height()-a.height())*h)


def island_phase(opened, elasticity=1.):
    """开合共用几何进度。回落只影响末端几像素，反向时不依赖上一帧速度。"""
    t = clamp(opened)
    w = smooth(t)
    h = smooth((t - .055) / .945)
    pulse = math.sin(math.pi * clamp(min(t, 1-t) / .16)) ** 2 * elasticity
    return w, h, pulse, 1 - smooth((t - .035) / .20)


@dataclass
class Part:
    rect: QRectF
    zone: str
    image: QPixmap | None = None
    color: str = ""
    compact: bool = False

    def draw(self, p, rect, opacity, bar):
        if opacity <= .002 or rect.isEmpty():
            return
        p.setOpacity(clamp(opacity))
        if self.image is None:
            glass.zone_plate(p, rect, self.color, bar.config.bar, self.compact)
        else:
            p.drawPixmap(rect, self.image, QRectF(self.image.rect()))


def _local_rect(widget, bar):
    return QRectF(widget.mapTo(bar, QPoint()), widget.size())


def _texture(widget):
    # 只渲染本程序的单个图标或标签，保留角标、运行状态和透明通道。
    # 不抓取背景，不对整栏做位图缩放。
    scale = max(1.5, widget.devicePixelRatioF())
    pm = QPixmap(round(widget.width() * scale), round(widget.height() * scale))
    pm.setDevicePixelRatio(scale)
    pm.fill(Qt.transparent)
    widget.render(pm, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
    return pm


def layout_parts(bar):
    from .widgets import AddButton, IconButton
    parts = {}
    blocks = bar._blocks + ([bar._running_block] if bar._running_block else [])
    for block in blocks:
        z = getattr(block, "zone", None)
        zid, color = (z.id, z.color) if z else ("@running", bar.theme["muted"])
        compact = getattr(block, "compact", False)
        parts["zone", zid] = Part(_local_rect(block, bar), zid, color=color, compact=compact)
        label = block.label
        if label.isVisibleTo(bar):
            parts["label", zid] = Part(_local_rect(label, bar), zid, _texture(label))
        if compact:
            continue
        for item in block.findChildren(QWidget):
            if isinstance(item, (IconButton, AddButton)) and item.isVisibleTo(bar):
                key = getattr(item, "item_id", "") or getattr(item, "key", "+")
                parts["item", zid, key] = Part(_local_rect(item, bar), zid, _texture(item))
    return QRectF(bar.frameGeometry()), parts


class Island(Surface):
    """同一个轮廓负责整栏收展、分区折叠和布局补位。"""
    def __init__(self, bar):
        super().__init__(bar)
        self.target = None
        self.parts = self.previous = {}
        self.mode = ""
        self.manual = False

    def finish(self):
        self.fx.reset()
        self.hide()
        if self.target is not None:
            self.target.setWindowOpacity(self.bar.config.bar.opacity if self.target is self.bar else 1.)
            self.bar.sync_backdrop()
        self.target = None
        self.parts = self.previous = {}
        self.mode = ""

    def _start(self):
        if not self.fx.tracks:
            self.finish()
            return
        self.target.setWindowOpacity(.005)
        self.bar.backdrop.hide()
        self.show()
        self.raise_()

    def _bounds(self, a, b):
        bounds = a.united(b).adjusted(-12., -7., 12., 7.).toAlignedRect()
        self.setGeometry(bounds)
        return -QPointF(bounds.topLeft())

    def play(self, expand, manual=False):
        bar, tab = self.bar, self.bar._tab
        kind = "sidebar" if manual else "island"
        self.settings = effect(kind, bar.config.bar)
        if bar._docked() or QApplication.platformName() == "offscreen" or not self.settings.enabled:
            self.finish()
            return
        start = self.fx["opened"] if self.mode == "fold" and self.isVisible() else (0. if expand else 1.)
        self.finish()
        big, self.parts = layout_parts(bar)
        tiny = QRectF(tab.frameGeometry())
        if big.isEmpty() or tiny.isEmpty():
            self.finish()
            return
        self.mode = "fold"
        self.manual = manual
        if manual:
            tiny = QRectF(tiny.center() - QPointF(5., 5.), tiny.center() + QPointF(5., 5.))
        delta = self._bounds(big, tiny)
        self.target = bar if expand else tab
        self.big = big.translated(delta)
        self.tab_rect = tiny.translated(delta)
        self.tiny = tab.shell_rect(self.tab_rect)
        end = 1. if expand else 0.
        self.fx.reset(opened=start)
        self.fx.to("opened", end, max(65, (245 if expand else 220) * abs(start - end)),
                   lambda t: t, kind=kind)
        self._start()

    def rearrange(self, previous, kind="zone"):
        if not previous or not self.bar.isVisible() or not effect(kind, self.bar.config.bar).enabled:
            return
        self.finish()
        self.settings = effect(kind, self.bar.config.bar)
        self.mode = "move"
        self.target = self.bar
        before, self.previous = previous
        after, self.parts = layout_parts(self.bar)
        delta = self._bounds(before, after)
        self.big, self.tiny = after.translated(delta), before.translated(delta)
        self.fx.reset(opened=0.)
        self.fx.to("opened", 1., 235, spring, kind=kind)
        self._start()

    def motion_frame(self):
        if not self.fx.tracks:
            self.finish()
        else:
            self.update()

    def _move(self, p):
        t = self.fx["opened"]
        a, b = self.tiny, self.big
        frame = interpolate(a, b, t)
        opacity = self.bar.config.bar.opacity
        p.setOpacity(opacity)
        path = glass.shell(p, frame.adjusted(.5, .5, -.5, -.5),
                           0 if self.bar._docked() else self.bar._radius(), self.bar.theme)
        p.setClipPath(path)
        for key in dict.fromkeys((*self.previous, *self.parts)):
            old, new = self.previous.get(key), self.parts.get(key)
            if old and new:
                rect = interpolate(old.rect.translated(a.topLeft()), new.rect.translated(b.topLeft()), t)
                new.draw(p, rect, opacity, self.bar)
            else:
                part = old or new
                other = (self.parts if old else self.previous).get(("zone", part.zone))
                source = a if old else b
                dest = b if old else a
                start = part.rect.translated(source.topLeft())
                anchor = other.rect.center() + dest.topLeft() if other else dest.center()
                small = QRectF(anchor - QPointF(4, 4), anchor + QPointF(4, 4))
                u = clamp(t if old else 1 - t)
                part.draw(p, interpolate(start, small, u), opacity * (1 - smooth(u / .85)), self.bar)

    def _fold(self, p):
        bar, tab = self.bar, self.bar._tab
        t = clamp(self.fx["opened"])
        w, h, pulse, dots = island_phase(t, self.settings.spring)
        full = self.big.adjusted(.5, .5, -.5, -.5)
        frame = interpolate(self.tiny, full, w, h)
        # 尾端轻微回落，限制成像素量，超宽屏上也不会大幅回跳。
        settle = pulse * self.settings.intensity * (1. if t > .5 else -1.)
        frame.adjust(-2.2 * settle, -.62 * settle, 2.2 * settle, .62 * settle)
        r = min(frame.height() / 2, frame.width() / 2)
        radius = min(r, r + (bar._radius() - r) * h)
        alpha = 1 + (bar.config.bar.opacity - 1) * w
        p.setOpacity(alpha * (smooth(t/.24) if self.manual else 1.))
        palette = bar.theme
        if tab.style_key == "line" and not self.manual:
            palette = dict(palette)
            line = glass.tint(palette["fg"], .54)
            for k in ("bg", "soft", "border"):
                a, b = line, QColor(palette[k])
                palette[k] = QColor(*(round(x + (y-x)*(1-dots)) for x, y in zip(a.getRgb()[:3], b.getRgb()[:3]))).name()
            p.setOpacity(alpha * (1 - .46 * dots))
        path = glass.shell(p, frame, radius, palette)
        p.setClipPath(path)
        if dots > .001 and not self.manual:
            p.setOpacity(dots)
            tab.paint_content(p, QRectF(self.tab_rect))
        for key, part in self.parts.items():
            rect = part.rect
            u = rect.center().x() / self.big.width()
            v = rect.center().y() / self.big.height()
            outward = abs(2*u - 1)
            if key[0] == "item":
                fading = smooth((t - .33 - .19 * outward) / .45)
            else:
                fading = smooth((t - .55) / .42)
            if fading <= .001:
                continue
            scale = .48 + .52 * smooth((t - .30) / .69)
            ratio = min(frame.width()/self.big.width(), frame.height()/self.big.height())
            scale = min(scale, ratio ** .7)
            size = rect.size() * scale
            dest = QRectF(QPointF(), size)
            dest.moveCenter(QPointF(frame.x() + u*frame.width(), frame.y() + v*frame.height()))
            part.draw(p, dest, alpha * fading, bar)

    def paintEvent(self, event):
        if not self.mode:
            return
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        try:
            (self._move if self.mode == "move" else self._fold)(p)
        finally:
            p.end()
