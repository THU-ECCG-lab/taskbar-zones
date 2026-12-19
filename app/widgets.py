"""分区栏用到的自绘控件。

统一在这里自绘，是为了让「分区标签 / 分隔线 / 运行状态 / 拖拽落点」看起来是一套东西，
而不是把样式散落到各处的 stylesheet 里。
"""

from __future__ import annotations

import json
import math

from PySide6.QtCore import QByteArray, QMimeData, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QDrag,
    QFont,
    QFontMetrics,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QGridLayout, QVBoxLayout, QWidget

from .i18n import tr
from .config import Zone
from . import glass, glyphs
from .icons import screen_dpr
from .motion import Motion, clamp, spring
from .effects import effect

# 拖拽用的自定义 MIME
MIME_WINDOW = "application/x-tbz-window"   # 拖一个正在运行的窗口
MIME_ZONE = "application/x-tbz-zone"
MIME_APP = "application/x-tbz-app"         # 拖一个已固定的图标（改归属）


def locked(event=None):
    mods = event.modifiers() if event is not None else QApplication.keyboardModifiers()
    return bool(mods & Qt.ShiftModifier)


class MagneticButton(QWidget):
    """移动绘制内容，保留鼠标点击区域和拖动阈值。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.fx = Motion(self, appear=1., roll=1.)
        self.setMouseTracking(True)

    def mouseMoveEvent(self, event):
        point = (event.position() - QRectF(self.rect()).center()) * effect("magnet").intensity
        self.fx.to("x", clamp(point.x() * .16, -3., 3.), 100)
        self.fx.to("y", clamp(point.y() * .10, -1.8, 1.8), 100)
        super().mouseMoveEvent(event)

    def enterEvent(self, event):
        self.fx.to("hover", 1., 120)
        super().enterEvent(event)

    def leaveEvent(self, event):
        for key in ("x", "y", "hover", "press"):
            self.fx.to(key, 0., 190, spring)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.fx.to("press", 1., 70)
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self.fx.to("press", 0., 220, spring)
        super().mouseReleaseEvent(event)


class IconButton(MagneticButton):
    """一个方形图标按钮：悬停高亮、运行指示、多窗口角标、可拖拽。

    放大（dock 效果）的做法：格子按「最大倍数」预留空间，图标贴底绘制、
    由 `zoom` 决定实际大小，于是放大是向上「长高」，运行条和格子边界都不动。
    """

    clicked = Signal()
    contextRequested = Signal(QPoint)
    wheelStep = Signal(str, int)

    PAD = 10          # 格子比图标多出来的余量（越小越紧凑）
    BOTTOM = 7        # 图标底部留白（给运行指示让位）

    def __init__(
        self,
        pix: QPixmap,
        theme: dict,
        icon_size: int,
        color: str,
        tooltip: str = "",
        parent=None,
        max_scale: float = 1.0,
    ) -> None:
        super().__init__(parent)
        self._pix = pix
        self._theme = theme
        self._color = color
        self._icon_size = icon_size
        self._hover = False
        self._pressed = False
        self._drag_started = False
        self._press_pos: QPoint | None = None

        self.max_scale = max(1.0, float(max_scale))
        self._zoom = 1.0
        self._velocity = 0.
        self.previous_badge = 0
        self.foreground = False
        self.attention = self.lift = 0.
        self.tiles = False
        self._wheel = 0
        self.zoom_target = 1.0

        self.show_status = True
        self.windows: list = []   # 关联的运行窗口
        self.badge = 0            # >1 时显示数量
        self.drag_mime = ""
        self.drag_data = b""
        self.key = ""             # 归属的 exe key，动画/高亮时用

        box = self.box_size(icon_size, self.max_scale)
        self.setFixedSize(box, box)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        # 不按键也要收到 MouseMove，父窗口才能算出「鼠标离哪个图标最近」
        self.setMouseTracking(True)
        self.setToolTip(tooltip)

    @staticmethod
    def box_size(icon_size: int, max_scale: float) -> int:
        return int(round(icon_size * max(1.0, max_scale))) + IconButton.PAD

    # -- 缩放动画 ----------------------------------------------------------
    def step_zoom(self, dt=1 / 60) -> bool:
        # 阻尼弹簧的解析解。鼠标快速扫过时保留速度，高刷屏与普通屏响应时间相同。
        x = self._zoom - self.zoom_target
        if not x and not self._velocity:
            return False
        zoom = effect("zoom")
        dt *= zoom.speed
        w, damping = max(.01, 26. * zoom.spring), 24.
        v = self._velocity
        c, s = math.cos(w * dt), math.sin(w * dt)
        decay = math.exp(-damping * dt)
        offset = decay * (x * c + (v + damping * x) * s / w)
        self._velocity = decay * (v * c - (damping * v + (w*w + damping*damping) * x) * s / w)
        active = abs(offset) > .001 or abs(self._velocity) > .04
        if not active:
            offset = self._velocity = 0.
        self._zoom = clamp(self.zoom_target + offset, .97, self.max_scale + .035)
        self.update()
        return active

    def reset_zoom(self) -> None:
        self._velocity = 0.
        self.zoom_target = 1.0
        if self._zoom != 1.0:
            self._zoom = 1.0
            self.update()

    @property
    def zoom(self) -> float:
        return self._zoom

    # -- 状态 --------------------------------------------------------------
    @property
    def running(self) -> bool:
        return bool(self.windows)

    def set_running(self, windows: list, tooltip: str | None = None) -> None:
        old = [(w.hwnd, w.minimized) for w in self.windows]
        self.windows = list(windows)
        if tooltip is not None and self.toolTip() != tooltip:
            self.setToolTip(tooltip)
        count = len(windows)
        active = any(not w.minimized for w in windows)
        if old != [(w.hwnd, w.minimized) for w in windows]:
            self.previous_badge, self.badge = self.badge, count
            level = 1. if active else .55 if count else 0.
            if self.isVisible():
                self.fx.to("level", level, 200, spring, kind="running")
                if self.previous_badge != count:
                    self.fx.to("roll", 1., 240, start=0., kind="counter")
            else:
                self.fx.reset(level=level, roll=1.)
            self.update()

    def set_foreground(self, hwnd):
        active = any(not w.minimized and w.hwnd == hwnd for w in self.windows)
        if self.foreground != active:
            self.foreground = active
            self.fx.to("active", float(active), 135, kind="running")
            self.update()

    def wheelEvent(self, event):
        if len(self.windows) < 2 or not self.key:
            return super().wheelEvent(event)
        delta = event.angleDelta().y() or event.angleDelta().x()
        if self._wheel * delta < 0:
            self._wheel = 0
        self._wheel += delta
        if abs(self._wheel) >= 120:
            direction = 1 if self._wheel < 0 else -1
            self._wheel = 0
            self.wheelStep.emit(self.key, direction)
        event.accept()

    def _paint_count(self, painter, cx, top, drawn):
        current, old = self.badge, self.previous_badge
        progress = clamp(self.fx["roll"])
        if current <= 1 and (old <= 1 or progress >= 1):
            return
        font = QFont(self._theme["font"])
        font.setPixelSize(10)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        before, after = (str(n) if n > 1 else "" for n in (old, current))
        digits = max(len(after), len(before))
        unit = painter.fontMetrics().horizontalAdvance("0")
        width = max(13, (len(before) + (len(after) - len(before)) * progress) * unit + 6)
        pill = QRectF(cx + drawn / 2 - width + 2, top, width, 13)
        painter.save()
        painter.setOpacity(progress if not before else 1. - progress if not after else 1.)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(self._color))
        painter.drawRoundedRect(pill, 6.5, 6.5)
        painter.setClipRect(pill)
        painter.setPen(QColor("#FFFFFF"))
        for i, (a, b) in enumerate(zip(before.rjust(digits)[::-1], after.rjust(digits)[::-1])):
            cell = QRectF(pill.right() - 3 - (i + 1)*unit, top, unit, 13)
            if a == b or progress >= 1:
                painter.drawText(cell, Qt.AlignCenter, b)
            else:
                t = clamp(progress * 1.22 - .2 * i / max(1, digits - 1))
                delta = 13 if current > old else -13
                painter.drawText(cell.translated(0, -delta*t), Qt.AlignCenter, a)
                painter.drawText(cell.translated(0, delta*(1-t)), Qt.AlignCenter, b)
        painter.restore()

    # -- 绘制 --------------------------------------------------------------
    def paintEvent(self, _event) -> None:
        if getattr(self, "drag_ghost", False):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.SmoothPixmapTransform, True)

        magnet = effect("magnet").intensity
        drawn = self._icon_size * self._zoom * (1. - .13 * self.fx["press"] * magnet) * self.fx["appear"]
        cx = self.width() / 2 + self.fx["x"] + self.fx["wheel"]
        bottom = self.height() - self.BOTTOM + self.fx["y"] - self.lift
        drawn = min(drawn, max(8., bottom - 1.))
        top = bottom - drawn

        if self.fx["hover"] > .001 or self._pressed:
            # 柔和光晕：比硬边圆角方块更像 dock，边缘融进背景
            base = QColor(self._theme["pressed"] if self._pressed else self._theme["hover"])
            solid = QColor(base)
            solid.setAlphaF(min(1.0, base.alphaF() * clamp(self.fx["hover"])))
            edge = QColor(base)
            edge.setAlphaF(0.0)

            center = QPointF(cx, top + drawn / 2)
            radius = drawn * 0.82
            glow = QRadialGradient(center, radius)
            glow.setColorAt(0.0, solid)
            glow.setColorAt(0.62, solid)
            glow.setColorAt(1.0, edge)
            painter.setPen(Qt.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(center, radius, radius)

        if self.tiles:
            outer = QRectF(cx - drawn/2, top, drawn, drawn)
            painter.setPen(QPen(glass.tint(self._theme["border"], .8), .8))
            painter.setBrush(glass.tint(self._theme["soft"], .90))
            painter.drawRoundedRect(outer, drawn * .25, drawn * .25)
            top += drawn * .10
            drawn *= .8
        if self._pix and not self._pix.isNull():
            painter.drawPixmap(
                QRectF(cx - drawn / 2, top, drawn, drawn),
                self._pix,
                QRectF(self._pix.rect()),
            )

        # 前台亮色长线，后台短线，全部最小化为空心短环。
        level = clamp(self.fx["level"])
        if self.show_status and (level > .01 or self.attention):
            active = clamp(self.fx["active"])
            hollow = self.running and all(w.minimized for w in self.windows)
            bar_w = self._icon_size * (.36*level + .34*active + .15*self.attention)
            bar_w = max(5. if hollow else 1., bar_w)
            bar = QRectF((self.width() - bar_w) / 2, self.height() - 6.5, bar_w, 2.8)
            color = QColor("#ff9a28" if self.attention else self._color)
            color.setAlphaF(clamp(.61*level + .42*active + self.attention + (.34 if hollow else 0)))
            if self.attention:
                painter.setPen(Qt.NoPen)
                painter.setBrush(glass.tint(color, .30 * self.attention))
                painter.drawRoundedRect(bar.adjusted(-3, -2, 3, 2), 3.4, 3.4)
            painter.setPen(QPen(color, 1.15) if hollow else Qt.NoPen)
            painter.setBrush(Qt.NoBrush if hollow else color)
            painter.drawRoundedRect(bar, 1.4, 1.4)
        if abs(self.fx["wheel"]) > .25:
            delta = self.fx["wheel"]
            painter.setPen(QPen(glass.tint(self._color, min(1., abs(delta)/4)), 1.7))
            x, y = (self.width()-5 if delta > 0 else 5), self.height()/2
            end = x + (3 if delta > 0 else -3)
            painter.drawLine(QPointF(x, y-3), QPointF(end, y))
            painter.drawLine(QPointF(x, y+3), QPointF(end, y))

        if self.show_status:
            self._paint_count(painter, cx, top, drawn)

    # -- 交互 --------------------------------------------------------------
    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.LeftButton:
            self._pressed = True
            self._drag_started = False
            self._press_pos = event.position().toPoint()
            self.update()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if (
            self.drag_mime
            and not self._drag_started
            and self._press_pos is not None
            and event.buttons() & Qt.LeftButton
            and (event.position().toPoint() - self._press_pos).manhattanLength() >= QApplication.startDragDistance()
        ):
            if locked(event):
                self._drag_started, self._press_pos, self._pressed = True, None, False
                self.update()
            else:
                self._start_drag()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        was_pressed = self._pressed
        self._press_pos = None
        self._pressed = False
        self.update()
        if (
            was_pressed
            and not self._drag_started
            and event.button() == Qt.LeftButton
            and self.rect().contains(event.position().toPoint())
        ):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event) -> None:
        self.contextRequested.emit(event.globalPos())

    def _start_drag(self) -> None:
        self._drag_started = True
        self._press_pos = None
        self._pressed = False
        self.update()

        self.fx.to("press", 0., 130)
        drag = QDrag(self)
        mime = QMimeData()
        mime.setData(self.drag_mime, QByteArray(self.drag_data))
        drag.setMimeData(mime)
        if not self._pix.isNull():
            side = self._icon_size + 16
            ratio = self.devicePixelRatioF()
            chip = QPixmap(round(side * ratio), round(side * ratio))
            chip.setDevicePixelRatio(ratio)
            chip.fill(Qt.transparent)
            p = QPainter(chip)
            p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            p.translate(side / 2, side / 2)
            p.rotate(-7 * effect("drop").intensity)
            p.setBrush(QColor(self._theme["soft"]))
            p.setPen(QPen(QColor(self._color), 1.4))
            size = self._icon_size
            p.drawRoundedRect(QRectF(-size/2-4, -size/2-4, size+8, size+8), 9, 9)
            p.drawPixmap(QRectF(-size/2, -size/2, size, size), self._pix, QRectF(self._pix.rect()))
            p.end()
            drag.setPixmap(chip)
            drag.setHotSpot(QPoint(side//2, side//2))
        owner = self.window()
        if hasattr(owner, "drag_started"):
            owner.drag_started()
        try:
            drag.exec(Qt.MoveAction)
        finally:
            if hasattr(owner, "drag_finished"):
                owner.drag_finished()


class AddButton(MagneticButton):
    """空分区里的「＋」占位，点一下打开编辑器。"""

    clicked = Signal()

    def __init__(self, theme: dict, icon_size: int, parent=None, max_scale: float = 1.0) -> None:
        super().__init__(parent)
        self._theme = theme
        self._hover = False
        box = IconButton.box_size(icon_size, max_scale)
        self.setFixedSize(box, box)
        self.setCursor(Qt.PointingHandCursor)
        self.setAttribute(Qt.WA_Hover, True)
        self.setToolTip(tr("添加应用到该分区"))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        inset = 3 - self.fx["hover"] + 2 * self.fx["press"]
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        painter.translate(self.fx["x"] * .55, self.fx["y"] * .55)
        pen = QPen(QColor(self._theme["muted"]))
        pen.setWidthF(1.2)
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, 10, 10)

        font = QFont(self._theme["font"])
        font.setPixelSize(max(14, int(rect.height() * 0.45)))
        painter.setFont(font)
        painter.setPen(QColor(self._theme["muted"]))
        painter.translate(self.fx["x"] * .65, self.fx["y"] * .65)
        painter.drawText(rect, Qt.AlignCenter, "＋")

    def enterEvent(self, event) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)


class Separator(QWidget):
    """分区间的一条细线，比纯 QFrame 更可控（可留上下留白）。"""

    def __init__(self, theme: dict, height: int, parent=None, width=13, line=True) -> None:
        super().__init__(parent)
        self._theme = theme
        self.line = line
        self.setFixedWidth(width)
        self.setFixedHeight(height)

    def paintEvent(self, _event) -> None:
        if not self.line:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        x = self.width() / 2
        # 两端淡出的渐变线：分区边界更自然，不像硬切换
        grad = QLinearGradient(0, 4, 0, self.height() - 4)
        line = QColor(self._theme["sep"])
        fade = QColor(self._theme["sep"])
        fade.setAlphaF(0.0)
        grad.setColorAt(0.0, fade)
        grad.setColorAt(0.28, line)
        grad.setColorAt(0.72, line)
        grad.setColorAt(1.0, fade)

        pen = QPen(grad, 1)
        painter.setPen(pen)
        painter.drawLine(int(x), 4, int(x), self.height() - 4)


class ZoneLabel(QWidget):
    """分区标题。

    dot 模式只画一个色点（省横向空间，鼠标悬停看名字）；
    text 模式画「● 名称」。

    `set_dim()` 用来做淡出：放大时图标会「长高」到标签的位置，标签跟着变淡，
    既不会互相压住，也不需要在标签下面再留一行空隙。
    """

    toggle = Signal(str)

    def __init__(self, name: str, color: str, theme: dict, show_text: bool = True,
                 dot_only: bool = False, parent=None, *, zone=None, style="text", compact=False) -> None:
        super().__init__(parent)
        self._name = name
        self.zone = zone
        self.style = style
        self.compact = compact
        self._hovered = False
        self._press = None
        self._theme = theme
        if zone:
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip(tr("{0}  ·  点击{1}，拖动排序", name, tr("展开") if compact else tr("折叠")))
            self.setAccessibleName(tr("{0} 分区", name))
            self.setMouseTracking(True)
        self._color = QColor(color)
        self._dot_only = dot_only
        self._alpha = 1.0
        self._font = QFont(theme["font"])
        self._font.setPixelSize(11)
        self._font.setWeight(QFont.Weight.DemiBold)

        self.setFixedHeight(30 if compact else 14)
        self.setVisible(show_text or compact)
        self._measure()

    def _measure(self) -> None:
        metrics = QFontMetrics(self._font)
        if self.compact:
            width = min(110, 18 + metrics.horizontalAdvance(self._name))
        elif self._dot_only or self.style == "icon":
            width = 11 if self._dot_only else 22
        else:
            width = 10 + metrics.horizontalAdvance(self._name)
        self._natural = max(9, width)
        self.setFixedWidth(self._natural)

    def fit_width(self, limit: int) -> None:
        """浮层模式下标签不能超出自己的分区块，宁可省略号也别压到隔壁。

        刚建出来的时候布局还没跑，父控件宽度可能还是 0——这时按自然宽走，
        否则标签会被永久裁成 9px（只剩一个点和省略号）。
        """
        limit = int(limit)
        if limit < 9:
            limit = self._natural
        width = max(9, min(self._natural, limit))
        if width != self.width():
            self.setFixedWidth(width)

    def mousePressEvent(self, event):
        if self.zone and event.button() == Qt.LeftButton and not locked(event):
            self._press = event.position().toPoint()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._press is not None and event.buttons() & Qt.LeftButton and
                (event.position().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance()):
            self._press = None
            if locked(event):
                return
            bar = self.window()
            pix = self.parentWidget().grab()
            drag, mime = QDrag(self), QMimeData()
            mime.setData(MIME_ZONE, QByteArray(self.zone.id.encode("utf-8")))
            drag.setMimeData(mime)
            drag.setPixmap(pix)
            drag.setHotSpot(QPoint(self.parentWidget().width() // 2, self.height() // 2))
            bar.drag_started()
            try:
                drag.exec(Qt.MoveAction)
            finally:
                bar.drag_finished()
            return
        event.accept()

    def mouseReleaseEvent(self, event):
        clicked = self._press is not None and event.button() == Qt.LeftButton and not locked(event)
        self._press = None
        if clicked and self.rect().contains(event.position().toPoint()):
            self.toggle.emit(self.zone.id)
            return
        super().mouseReleaseEvent(event)

    def set_dim(self, alpha: float) -> None:
        alpha = max(0.0, min(1.0, float(alpha)))
        if alpha == self._alpha or (0 < alpha < 1 and abs(alpha - self._alpha) < .008):
            return
        self._alpha = alpha
        self.update()

    def paintEvent(self, _event) -> None:
        if self._alpha <= .02 and not self.compact and not self.underMouse():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        alpha = 1. if self.underMouse() or self.compact else self._alpha
        painter.translate(0, -2.0 * (1.0 - alpha))
        centre_y = self.height() / 2
        radius = 2.6

        color = QColor(self._color)
        color.setAlphaF(alpha)
        if not self.compact and (self.style == "icon" or (self.style == "hover" and not self.parentWidget().underMouse())):
            if self.style == "icon":
                kind = self.zone.glyph if self.zone else "stack"
                glyphs.draw(painter, glyphs.guess(self._name) if kind == "auto" else kind,
                            QRectF((self.width()-14)/2, 0, 14, 14), color)
            else:
                painter.setPen(Qt.NoPen)
                painter.setBrush(color)
                painter.drawEllipse(QPointF(self.width()/2, centre_y), radius, radius)
            return

        painter.setPen(Qt.NoPen)
        painter.setBrush(color)
        if self._dot_only and not self.compact:
            painter.drawEllipse(QPointF(self.width() / 2, centre_y), radius, radius)
            return

        painter.drawEllipse(QPointF(7 if self.compact else 3.5, centre_y), radius, radius)
        painter.setFont(self._font)
        painter.setPen(glass.tint(self._theme["fg" if self.compact else "muted"], alpha))
        metrics = QFontMetrics(self._font)
        offset = 13 if self.compact else 9
        text_rect = QRectF(offset, 0, self.width() - offset, self.height())
        text = metrics.elidedText(self._name, Qt.ElideRight, int(text_rect.width()))
        painter.drawText(text_rect, Qt.AlignLeft | Qt.AlignVCenter, text)


class DockSurface(QWidget):
    """滑动底色的两端分别追随鼠标，进出按钮时消除跳变。"""
    def __init__(self, parent):
        super().__init__(parent)
        self.fx = Motion(self, "rubber")
        self.hot = None
        self.options = getattr(getattr(parent, "config", None), "bar", None)
        self.compact = False

    def enterEvent(self, event):
        self.label.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.label.update()
        super().leaveEvent(event)

    def icon_grid(self, host):
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        gap = self.options.icon_gap if self.options else 0
        grid.setHorizontalSpacing(gap)
        grid.setVerticalSpacing(min(gap, 6))
        grid.setAlignment(Qt.AlignCenter)
        self.columns = max(1, getattr(self.parentWidget(), "_columns", 10000))
        self.label.fit_width(getattr(self.parentWidget(), "_block_width", 10000) - 6)
        return grid

    def focus_icon(self, button):
        if self.hot is button:
            return
        self.hot = button
        if button is None:
            self.fx.to("light", 0., 140)
            return
        left = button.mapTo(self, QPoint(0, 0)).x() + 2
        right = left + button.width() - 4
        if self.fx["light"] < .02:
            self.fx.values.update(left=left+5, right=right-5)
        rightwards = left >= self.fx["left"]
        self.fx.to("left", left, 210 if rightwards else 130, spring)
        self.fx.to("right", right, 130 if rightwards else 210, spring)
        self.fx.to("light", 1., 95)

    def paintEvent(self, event):
        if self.options:
            painter = QPainter(self)
            glass.zone_plate(painter, self.rect(), self.zone.color if hasattr(self, "zone") else self._theme["muted"],
                             self.options, self.compact)
            painter.end()
        if self.fx["light"] <= .01 or not self.hot or self.compact:
            return
        item = self.hot
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(clamp(.8 * self.fx["light"] * effect("rubber").intensity))
        p.setBrush(QColor(self._theme["hover"]))
        p.setPen(Qt.NoPen)
        r = QRectF(self.fx["left"], item.mapTo(self, QPoint(0, 0)).y() + 1,
                   max(8, self.fx["right"] - self.fx["left"]), item.height()-2)
        p.drawRoundedRect(r, 11, 11)
        p.end()


class ZoneBlock(DockSurface):
    """一个分区包含标题和自动换行的图标网格，整个分区都能接收拖放。"""

    appClicked = Signal(object)             # AppItem
    appContext = Signal(object, QPoint)     # AppItem, global pos
    addRequested = Signal(str)              # zone id
    dropped = Signal(str, object, int)      # zone id, QMimeData, insertion slot

    def __init__(
        self,
        zone: Zone,
        icons,
        theme: dict,
        icon_size: int,
        show_labels: bool,
        parent=None,
        max_scale: float = 1.0,
        label_style: str = "text",
        label_overlay: bool = False,
    ) -> None:
        super().__init__(parent)
        self.zone = zone
        focus = getattr(parent, "_focus_zone", "")
        self.compact = (focus != zone.id) if focus else zone.collapsed
        self._bar = parent
        self.insertion = -1
        self._original = {}
        self._theme = theme
        self._icons = icons
        self._icon_size = icon_size
        self._max_scale = max(1.0, float(max_scale))
        self._dot_label = label_style == "dot"
        self._label_overlay = bool(label_overlay and not self.compact)
        self._highlight = False
        self.buttons: dict[int, IconButton] = {}

        if self._dot_label:
            # 只剩一个色点，名字靠悬停提示补回来
            self.setToolTip(zone.name)

        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAcceptDrops(True)
        self.setMouseTracking(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(3, 0, 3, 0)
        outer.setSpacing(0)

        self.label = ZoneLabel(zone.name, zone.color, theme, show_labels, self._dot_label, self,
                               zone=zone, style=label_style, compact=self.compact)
        if not self._label_overlay:
            outer.addWidget(self.label, 0, Qt.AlignCenter)

        row_host = QWidget(self)
        row_host.setAttribute(Qt.WA_TranslucentBackground, True)
        row = self.icon_grid(row_host)
        outer.addWidget(row_host)
        self.row_host = row_host
        row_host.setVisible(not self.compact)
        self._row = row

        dpr = screen_dpr(parent._screen() if hasattr(parent, "_screen") else None)
        for index, app in enumerate(zone.apps):
            pix = icons.pixmap(app.path, icon_size, dpr, zone.color, custom=app.icon, zoom=self._max_scale)
            button = IconButton(pix, theme, icon_size, zone.color, app.name, row_host, self._max_scale)
            button.clicked.connect(lambda a=app: self.appClicked.emit(a))
            button.contextRequested.connect(lambda pos, a=app: self.appContext.emit(a, pos))
            button.key = app_match_key(app.path)
            button.item_id = (app.path, app.args, app.name)
            button.tiles = bool(self.options and self.options.icon_tiles)
            button.drag_mime = MIME_APP
            button.drag_data = json.dumps(
                {"path": app.path, "zone": zone.id, "index": index}, ensure_ascii=False
            ).encode("utf-8")
            row.addWidget(button, *divmod(index, self.columns))
            self.buttons[index] = button

        if not zone.apps:
            add = AddButton(theme, icon_size, row_host, self._max_scale)
            add.clicked.connect(lambda: self.addRequested.emit(self.zone.id))
            row.addWidget(add, 0, 0)

        if self._label_overlay:
            self.label.raise_()

    # -- 浮层标签定位 ------------------------------------------------------
    def _place_label(self) -> None:
        if not self._label_overlay or not self.label.isVisible():
            return
        self.label.fit_width(self.width() - 2)
        self.label.move((self.width() - self.label.width()) // 2, 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_label()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._place_label()

    # -- 运行状态 ----------------------------------------------------------
    def update_running(self, running: dict[str, list], show: bool) -> None:
        """running: exe key -> 窗口列表"""
        for index, app in enumerate(self.zone.apps):
            button = self.buttons.get(index)
            if not button:
                continue
            key = button.key
            button.show_status = show
            windows = running.get(key, [])
            tooltip = app.name
            if windows:
                tooltip = tr("{0}（{1} 个窗口）", app.name, len(windows)) if len(windows) > 1 else f"{app.name}\n{windows[0].title}"
            button.set_running(windows, tooltip)

    # -- 拖放 --------------------------------------------------------------
    def _slot(self, x, y=0):
        if self.compact or not self.buttons:
            return len(self.buttons)
        # 以未让位前的网格命中，防止指针静止时插入位置来回跳动。
        local_y = y - self.row_host.y()
        start = 0
        for i in range(self.columns, len(self.buttons), self.columns):
            top = self._original.get(i, self.buttons[i].pos()).y()
            if local_y < top - self._row.verticalSpacing()/2:
                break
            start = i
        stop = min(start + self.columns, len(self.buttons))
        for i in range(start, stop):
            b = self.buttons[i]
            origin = self._original.get(i, b.pos())
            if x < origin.x() + self.row_host.x() + b.width()/2:
                return i
        return stop

    def preview_slot(self, slot, source=-1):
        if slot == self.insertion:
            return
        self.insertion = slot
        if self.compact:
            self.update()
            return
        if not self._original:
            self._original = {i: b.pos() for i, b in self.buttons.items()}
        for i, button in self.buttons.items():
            delta = QPoint()
            if slot >= 0:
                if source < 0:
                    if i // self.columns == min(slot, len(self.buttons)-1) // self.columns:
                        delta.setX((-1 if i < slot else 1) * min(10, round(button.width() * .2)))
                elif source < slot and source < i < slot:
                    delta = self._original[i-1] - self._original[i]
                elif slot <= i < source:
                    delta = self._original[i+1] - self._original[i]
            self.fx.to("gap" + str(i), delta.x(), 178, spring, kind="displace")
            self.fx.to("gapY" + str(i), delta.y(), 178, spring, kind="displace")
            button.drag_ghost = (i == source and slot >= 0)
            button.update()
        self.motion_frame()

    def clear_slot(self, immediate=False):
        self._highlight = False
        self.insertion = -1
        for i, origin in self._original.items():
            button = self.buttons[i]
            for key in ("gap" + str(i), "gapY" + str(i)):
                if immediate:
                    self.fx.tracks.pop(key, None)
                    self.fx.values[key] = 0.
                else:
                    self.fx.to(key, 0., 148, spring, kind="displace")
            if immediate:
                button.move(origin)
            button.drag_ghost = False
            button.update()
        if immediate:
            self._original.clear()
        self.fx.to("drop", 0., 140, kind="drop")
        self.motion_frame()

    def motion_frame(self):
        for i, origin in self._original.items():
            delta = QPoint(round(self.fx["gap" + str(i)]), round(self.fx["gapY" + str(i)]))
            self.buttons[i].move(origin + delta)
        if self.insertion < 0 and not any(k.startswith("gap") for k in self.fx.tracks):
            self._original.clear()
        self.update()

    def dragEnterEvent(self, event) -> None:
        if not _acceptable(event.mimeData()):
            event.ignore()
            return
        # 接收进入事件才能在拖动过程中响应 Shift 的松开。
        event.acceptProposedAction()
        if not locked(event):
            self.dragMoveEvent(event)

    def dragMoveEvent(self, event):
        mime = event.mimeData()
        if locked(event) or not _acceptable(mime):
            self.clear_slot(True)
            self._bar.clear_zone_gap()
            event.ignore()
            return
        event.acceptProposedAction()
        if mime.hasFormat(MIME_ZONE):
            self._bar.preview_zone_gap(self, event.position().x() > self.width()/2, mime)
            return
        if not self._highlight:
            self._highlight = True
            self.fx.to("drop", 1., 220, spring, kind="drop")
            self.fx.to("dash", 1., 440, start=0., kind="drop")
        index = next((i for i, b in self.buttons.items() if b is event.source()), -1)
        self.preview_slot(self._slot(event.position().x(), event.position().y()), index)

    def dragLeaveEvent(self, event) -> None:
        self.clear_slot()
        self._bar.clear_zone_gap()
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        mime = event.mimeData()
        slot = self._slot(event.position().x(), event.position().y())
        if mime.hasFormat(MIME_ZONE):
            slot = int(event.position().x() > self.width()/2)
        self.clear_slot(True)
        self._bar.clear_zone_gap()
        if _acceptable(mime) and not locked(event):
            event.acceptProposedAction()
            self.dropped.emit(self.zone.id, mime, slot)
        else:
            event.ignore()

    def paintEvent(self, _event) -> None:
        super().paintEvent(_event)
        if self.insertion >= 0 and not self.compact:
            top, bottom, x = 9, self.height() - 7, 3
            if self.buttons:
                i = min(self.insertion, len(self.buttons)-1)
                button = self.buttons[i]
                corner = self._original.get(i, button.pos()) + self.row_host.pos()
                x = corner.x() + (button.width() if self.insertion > i else -1)
                top, bottom = corner.y() + 7, corner.y() + button.height() - 6
            marker = QPainter(self)
            marker.setRenderHint(QPainter.Antialiasing)
            marker.setPen(QPen(QColor(self.zone.color), 2., Qt.SolidLine, Qt.RoundCap))
            marker.drawLine(QPointF(x, top), QPointF(x, bottom))
            marker.end()
        if self.fx["drop"] <= .01 and self.fx["pulse"] <= .01:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        power = max(self.fx["drop"], self.fx["pulse"])
        inset = max(.8, 4. - power * 3)
        rect = QRectF(self.rect()).adjusted(inset, inset, -inset, -inset)
        fill = QColor(self.zone.color)
        painter.setOpacity(clamp(power))
        fill.setAlpha(43)
        painter.setBrush(fill)
        pen = QPen(QColor(self.zone.color))
        pen.setWidthF(1.4)
        if self._highlight:
            pen.setStyle(Qt.DashLine)
            pen.setDashOffset(12 * self.fx["dash"])
        painter.setPen(pen)
        painter.drawRoundedRect(rect, 9, 9)


class RunningBlock(DockSurface):
    """「运行中」分区：展示没有被固定到任何分区的窗口。"""

    appClicked = Signal(object)             # key
    windowContext = Signal(object, QPoint)  # key, global pos

    def __init__(
        self,
        title: str,
        icons,
        theme: dict,
        icon_size: int,
        show_labels: bool,
        groups: list,
        parent=None,
        max_scale: float = 1.0,
        label_overlay: bool = False,
    ):
        super().__init__(parent)
        self._theme = theme
        self._label_overlay = bool(label_overlay)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setMouseTracking(True)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(3, 0, 3, 0)
        outer.setSpacing(0)

        style = self.options.label_style if self.options else "text"
        self.label = ZoneLabel(title, theme["muted"], theme, show_labels, style == "dot", self, style=style)
        if self._label_overlay:
            self.label.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        else:
            outer.addWidget(self.label, 0, Qt.AlignCenter)

        row_host = QWidget(self)
        row_host.setAttribute(Qt.WA_TranslucentBackground, True)
        row = self.icon_grid(row_host)
        outer.addWidget(row_host)

        dpr = screen_dpr(parent._screen() if hasattr(parent, "_screen") else None)
        for index, group in enumerate(groups[:6]):
            pix = icons.pixmap(group.exe_path or group.key, icon_size, dpr, "#7C8698", zoom=max_scale)
            button = IconButton(pix, theme, icon_size, theme["muted"], "", row_host, max_scale)
            button.tiles = bool(self.options and self.options.icon_tiles)
            button.set_running(group.windows, self.tooltip(group.windows))
            button.key = group.key
            button.clicked.connect(lambda k=group.key: self.appClicked.emit(k))
            button.contextRequested.connect(lambda pos, k=group.key: self.windowContext.emit(k, pos))
            button.drag_mime = MIME_WINDOW
            button.drag_data = json.dumps(
                {"key": group.key, "path": group.exe_path, "title": group.windows[0].title},
                ensure_ascii=False,
            ).encode("utf-8")
            row.addWidget(button, *divmod(index, self.columns))

        if self._label_overlay:
            self.label.raise_()

    # -- 浮层标签定位 ------------------------------------------------------
    @staticmethod
    def tooltip(windows):
        if len(windows) == 1:
            return windows[0].title
        return tr("{0} 个窗口\n", len(windows)) + "\n".join(w.title for w in windows[:6])

    def update_running(self, groups):
        for button in self.findChildren(IconButton):
            windows = groups.get(button.key, [])
            button.set_running(windows, self.tooltip(windows))

    def _place_label(self) -> None:
        if not self._label_overlay or not self.label.isVisible():
            return
        self.label.fit_width(self.width() - 2)
        self.label.move((self.width() - self.label.width()) // 2, 0)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_label()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._place_label()


def app_match_key(path: str) -> str:
    """固定项的「可执行文件键」：.lnk 先解析到目标 exe，再取文件名。"""
    from . import winapi
    from .windows import exe_key

    expanded = path
    uri = path.casefold()
    if uri.startswith("shell:appsfolder\\microsoft.windowsterminal_"):
        return "windowsterminal"
    if uri.startswith("shell:appsfolder\\openai.codex_"):
        return "chatgpt" if (winapi.packaged_item(path) or "").casefold() == "chatgpt" else "codex"
    if path.lower().endswith(".lnk"):
        target = winapi.resolve_shortcut(path)
        if target:
            expanded = target
    return exe_key(expanded)


def _acceptable(mime) -> bool:
    if mime is None:
        return False
    return mime.hasFormat(MIME_ZONE) or mime.hasFormat(MIME_WINDOW) or mime.hasFormat(MIME_APP) or mime.hasUrls()
