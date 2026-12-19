"""收起状态既是展开手柄，也是分区直达入口。"""
from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .i18n import tr
from . import glass, glyphs
from .motion import Motion, clamp


class MiniTab(QWidget):
    expandRequested = Signal()
    zoneRequested = Signal(str)

    def __init__(self, bar):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus)
        self.bar = bar
        self._theme = bar.theme
        self._hover = False
        self._edge = "bottom"
        self.hot = -1
        self.fx = Motion(self, "island")
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._expand)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName(tr("展开分区栏"))
        self.set_edge(bar._edge())

    @property
    def zones(self):
        return self.bar.config.zones

    @property
    def style_key(self):
        return self.bar.config.bar.tab_style

    def set_edge(self, edge):
        self._edge = edge
        self.vertical = edge in ("left", "right")
        size = {"dots": (max(58, 20 * len(self.zones) + 16), 23),
                "pill": (64, 25), "line": (66, 14)}[self.style_key]
        geo = self.bar._screen().availableGeometry()
        width = min(size[0], max(60, (geo.height() if self.vertical else geo.width()) - 28))
        self.setFixedSize(*((size[1], width) if self.vertical else (width, size[1])))
        self.hot = -1
        self.update()

    def _dots(self, rect):
        n = max(1, len(self.zones))
        step = min(20., (rect.width() - 14) / n)
        x0 = rect.center().x() - n * step / 2
        return x0, step

    def _index(self, pos):
        if self.style_key != "dots" or not self.zones:
            return -1
        value = pos.y() if self.vertical else pos.x()
        rect = QRectF(self.rect())
        x0, step = self._dots(rect.transposed() if self.vertical else rect)
        idx = int((value - x0) // step)
        return idx if 0 <= idx < len(self.zones) else -1

    def shell_rect(self, rect):
        r = QRectF(rect)
        if self.style_key == "line":
            if self.vertical:
                return r.adjusted(4.5, 6, -4.5, -6)
            return r.adjusted(6, 4.5, -6, -4.5)
        return r.adjusted(.5, .5, -.5, -.5)

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.shell_rect(self.rect())
        if self.style_key == "line":
            p.setPen(Qt.NoPen)
            p.setBrush(glass.tint(self._theme["fg"], .54 + .28 * clamp(self.fx["hover"])))
            p.drawRoundedRect(r, 2.5, 2.5)
        else:
            glass.shell(p, r, min(r.width(), r.height()) / 2, self._theme)
            self.paint_content(p, QRectF(self.rect()))
        p.end()

    def paint_content(self, p, rect):
        if self.style_key == "line":
            return
        p.save()
        p.translate(rect.center())
        if self.vertical:
            p.rotate(90)
            rect = rect.transposed()
        rect.moveCenter(QPointF())
        p.setPen(Qt.NoPen)
        if self.style_key == "dots" and self.zones:
            start, step = self._dots(rect)
            for i, zone in enumerate(self.zones):
                hot = i == self.hot and self._hover
                radius = min(step * .31, 3.55 + (1.45 * self.fx["hover"] if hot else 0))
                center = QPointF(start + step * (i + .5), 0.)
                p.setBrush(QColor(zone.color) if not zone.collapsed or hot else Qt.NoBrush)
                p.setPen(QPen(QColor(zone.color), 1.35) if zone.collapsed else Qt.NoPen)
                p.drawEllipse(center, radius, radius)
        else:
            for side in (-1, 1):
                p.setBrush(glass.tint(self._theme["muted"], .45))
                p.drawRoundedRect(QRectF(side * 18 - 3., -1, 6, 2), 1, 1)
            if self.vertical:
                p.rotate(-90)
            zone = self.zones[0] if self.zones else None
            glyph = glyphs.guess(zone.name) if zone and zone.glyph == "auto" else (zone.glyph if zone else "stack")
            glyphs.draw(p, glyph, QRectF(-8, -8, 16, 16), zone.color if zone else self._theme["fg"])
        p.restore()

    def enterEvent(self, event):
        self._hover = True
        self.fx.to("hover", 1., 140)
        self.hot = self._index(event.position())
        self.timer.start(470 if self.style_key == "dots" else 65)
        self.update()
        super().enterEvent(event)

    def mouseMoveEvent(self, event):
        idx = self._index(event.position())
        if idx != self.hot:
            self.hot = idx
            self.timer.start(470)
            self.update()
        super().mouseMoveEvent(event)

    def _expand(self):
        if self._hover and self.isVisible():
            self.expandRequested.emit()

    def leaveEvent(self, event):
        self.timer.stop()
        self._hover = False
        self.hot = -1
        self.fx.to("hover", 0., 125)
        self.update()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.timer.stop()
        self._hover = False
        self.hot = -1
        self.fx.reset(hover=0.)
        super().hideEvent(event)

    def mousePressEvent(self, event):
        self.timer.stop()
        event.accept()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton and self.rect().contains(event.position().toPoint()):
            idx = self._index(event.position())
            if idx >= 0:
                self.zoneRequested.emit(self.zones[idx].id)
            else:
                self.expandRequested.emit()
        super().mouseReleaseEvent(event)
