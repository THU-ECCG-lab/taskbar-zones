"""菜单、搜索和下拉列表的展开与逐行出现。保留原生焦点和键盘操作。"""
from __future__ import annotations

from time import perf_counter

from PySide6.QtCore import QEvent, QRectF
from PySide6.QtGui import QCursor, QPainterPath, QRegion
from PySide6.QtWidgets import QApplication, QMenu, QListWidget, QStyledItemDelegate

from .motion import FrameClock, Motion, clamp, ease, rate, spring, tuned
from .effects import effect


class Reveal(FrameClock):
    """只裁剪实际窗口，展开过程中项目坐标、尺寸和焦点不变。"""
    def __init__(self, panel, kind):
        super().__init__(panel)
        self.kind = kind
        panel.installEventFilter(self)
        self.timeout.connect(self.step)

    def open(self):
        panel = self.parent()
        self.options = effect({"palette": "search", "combo": "dropdown"}.get(self.kind, "menu"))
        if QApplication.platformName() == "offscreen" or not self.options.enabled:
            panel.clearMask()
            return
        origin = panel.mapFromGlobal(QCursor.pos())
        self.from_right = origin.x() > panel.width() / 2
        self.from_bottom = origin.y() > panel.height() / 2
        self.start_time = perf_counter()
        self.begin(rate(panel.screen()))
        self.draw(0.)

    def eventFilter(self, obj, event):
        if self.isActive() and event.type() in (QEvent.Hide, QEvent.MouseButtonPress, QEvent.KeyPress):
            self.stop()
            obj.clearMask()
        return False

    def step(self):
        elapsed = (perf_counter() - self.start_time) / (self.options.ms(190) / 1000)
        if elapsed >= 1 or not self.parent().isVisible():
            self.parent().clearMask()
            return
        self.draw(elapsed)
        self.again()

    def draw(self, t):
        panel = self.parent()
        w, h = panel.width(), panel.height()
        bounce = tuned(spring, self.options)
        t = clamp(1 - (1 - t) * min(1., self.options.intensity))
        t = tuned(ease, self.options)(t) if self.options.spring != 1 else t
        if self.kind == "palette":
            width = w * (.42 + .58 * ease(min(1., t * 1.4)))
            height = min(h, 40 + (h-40) * bounce(t))
            x, y = (w-width)/2, 0
        else:
            width = w if self.kind == "combo" else w * (.23 + .77 * ease(min(1., t * 1.65)))
            height = h * (.12 + .88 * (clamp(bounce(t)) if self.kind == "combo" else ease(t)))
            x, y = (w-width if self.from_right else 0), (h-height if self.from_bottom else 0)
        path = QPainterPath()
        path.addRoundedRect(QRectF(x, y, width, height), 9, 9)
        panel.setMask(QRegion(path.toFillPolygon().toPolygon()))


class DynamicMenu(QMenu):
    def __init__(self, *args):
        super().__init__(*args)
        self.reveal = Reveal(self, "menu")

    def showEvent(self, event):
        super().showEvent(event)
        self.reveal.open()

    def addMenu(self, title):
        if not isinstance(title, str):
            return super().addMenu(title)
        child = DynamicMenu(title, self)
        super().addMenu(child)
        return child


class RowDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        view = self.parent()
        t = clamp(view.fx["rows"]*1.45 - .085*min(5, index.row()))
        painter.save()
        painter.setOpacity(.15 + .85 * ease(t))
        painter.translate(0, round(7 * (1 - spring(t))))
        if view.currentIndex() == index:
            painter.translate(round(3 * (1 - view.fx["select"])), 0)
        super().paint(painter, option, index)
        painter.restore()


class MotionList(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.fx = Motion(self, "list", rows=1., select=1.)
        self.setItemDelegate(RowDelegate(self))
        self.currentRowChanged.connect(self._select)

    def _select(self, row):
        if row >= 0 and self.isVisible():
            self.fx.to("select", 1., 145, spring, start=0.)

    def reveal_rows(self):
        if self.isVisible() and self.count():
            self.fx.to("rows", 1., 215, lambda t: t, start=0.)

    def showEvent(self, event):
        super().showEvent(event)
        self.reveal_rows()

    def motion_frame(self):
        self.viewport().update()
