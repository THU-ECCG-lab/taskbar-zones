"""同组窗口的实时 DWM 卡片。只持有当前页的缩略图句柄。"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QApplication, QWidget

from .i18n import tr
from . import glass, window_frame
from .effects import effect
from .motion import Motion, clamp, ease, tuned, spring


class WindowShelf(QWidget):
    picked = Signal(object, object)
    closeOne = Signal(object, object)
    wheelStep = Signal(str, int)
    GAP, HEADER, THUMB = 8, 32, 118

    def __init__(self, bar):
        super().__init__(bar, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint |
                         Qt.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self.bar = bar
        self.delay = QTimer(self, singleShot=True)
        self.delay.timeout.connect(self._open)
        self.out = QTimer(self, singleShot=True)
        self.out.timeout.connect(self._dismiss_if_outside)
        self.fx = Motion(self, "preview", reveal=1., direction=0.)
        self.button = None
        self.key = ""
        self.group = []
        self.thumbs = []
        self.boxes = []
        self.page = self.pages = self.capacity = 0
        self.hover = None
        self.selected = None
        self._press = None
        self._wheel = 0
        self._above = True
        self.rail = 0
        self._card_width = 210

    def schedule(self, button):
        if not self.bar.config.bar.preview_windows or len(button.windows) < 2:
            self.dismiss()
            return
        self.out.stop()
        if self.button is button and self.isVisible():
            return
        visible = self.isVisible()
        self.dismiss()
        self.button, self.key = button, button.key
        self.delay.start(95 if visible else self.bar.config.bar.preview_delay_ms)

    def leave_button(self, button):
        if button is self.button:
            self.delay.stop()
            if self.isVisible():
                self.out.start(220)

    def _dismiss_if_outside(self):
        if self.underMouse() or (self.button and self.button.underMouse()):
            return
        self.dismiss()

    def _open(self):
        if self.button and self.bar.isVisible() and self.button.underMouse() and not self.bar._dragging:
            self.present(self.button, self.button.windows)

    def present(self, button, group, page=0):
        if not group or not self.bar.isVisible():
            self.dismiss()
            return
        self._release()
        self.bar.tip.clear()
        self.bar._hide_timer.stop()
        self.delay.stop()
        self.out.stop()
        self.hover = self._press = None
        self.button, self.key, self.group = button, button.key, list(group)
        area = self.bar._screen().availableGeometry()
        edge = self.bar._edge()
        side = edge in ("left", "right")
        bar = self.bar.frameGeometry()
        available = area.width() - 24
        if side:
            available = (area.right() - bar.right() if edge == "left" else bar.left() - area.left()) - 10
        available = max(144, min(available, area.width() - 8))
        self._card_width = min(224, max(124, (available-3*self.GAP)//2))
        self.capacity = max(1, (available-self.GAP)//(self._card_width+self.GAP))
        self.pages = math.ceil(len(group)/self.capacity)
        self.page = int(clamp(page, 0, self.pages-1))
        self.visible_group = self.group[self.page*self.capacity:(self.page+1)*self.capacity]
        self.rail = 28 if self.pages > 1 else 0
        width = (self._card_width+self.GAP)*len(self.visible_group) + self.GAP
        height = self.HEADER + self.THUMB + 24 + self.rail
        anchor = button.mapToGlobal(button.rect().center())
        x = int(clamp(anchor.x() - width/2, area.left()+4, area.right()-width-3))
        y = bar.top() - height - 2
        self._above = y >= area.top()
        if not self._above:
            y = bar.bottom() + 3
        if side:
            x = bar.right()+3 if edge == "left" else bar.left()-width-2
            x = int(clamp(x, area.left()+2, area.right()-width-1))
            y = anchor.y()-height//2
        self.setGeometry(x, int(clamp(y, area.top()+2, area.bottom()-height-1)), width, height)
        self.show()
        self.raise_()
        native = QApplication.platformName() == "windows"
        for window in self.visible_group:
            thumb = window_frame.Thumbnail(int(self.winId()), window.hwnd, window.pid) if native else None
            self.thumbs.append(thumb)
        self.fx.reset(reveal=0., direction=0.)
        self.fx.to("reveal", 1., 175 + min(5, len(self.visible_group)-1)*22, lambda t: t, start=0.)
        self.motion_frame()

    def review_sources(self):
        """静止期间也撤销已被保护、退出或换过进程的预览。"""
        changed = False
        for thumb in self.thumbs:
            if thumb and thumb.handle and not window_frame.allowed(thumb.hwnd, thumb.pid):
                thumb.close()
                changed = True
        if changed:
            self.update()

    def resync(self, group):
        if not self.isVisible():
            return
        if not group:
            self.dismiss()
            return
        old = [(w.hwnd, w.pid) for w in self.group]
        updated = {(w.hwnd, w.pid): w for w in group}
        if set(old) != set(updated):
            self.present(self.button, group, self.page)
        else:
            self.group = [updated[k] for k in old]
            self.visible_group = self.group[self.page*self.capacity:(self.page+1)*self.capacity]
            self.motion_frame()

    def _release(self):
        for thumb in self.thumbs:
            if thumb:
                thumb.close()
        self.thumbs.clear()
        self.boxes.clear()

    def dismiss(self):
        self.delay.stop()
        self.out.stop()
        self.fx.reset()
        self._release()
        self.rail = 0
        self.group = self.visible_group = []
        self.key, self.button = "", None
        self.hover = self._press = self.selected = None
        self._wheel = 0
        if self.isVisible():
            self.hide()
            if self.bar.isVisible() and self.bar.config.bar.auto_hide and not self.bar._suppress_hide:
                self.bar._hide_timer.start(self.bar.config.bar.hide_delay_ms)

    def closeEvent(self, event):
        self.dismiss()
        super().closeEvent(event)

    def enterEvent(self, event):
        self.out.stop()
        self.bar._hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover = None
        self.out.start(210)
        self.update()
        super().leaveEvent(event)

    def _hit(self, pos):
        if self.rail and pos.y() >= self.height()-self.rail-3:
            return ("page", -1 if pos.x() < self.width()/2 else 1)
        for i, (box, close, alpha) in enumerate(self.boxes):
            if alpha > .3 and box.contains(pos):
                return ("close" if close.contains(pos) else "switch", i)
        return None

    def mouseMoveEvent(self, event):
        hot = self._hit(event.position())
        if self.hover != hot:
            self.hover = hot
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        self._press = self._hit(event.position()) if event.button() == Qt.LeftButton else None
        event.accept()

    def mouseReleaseEvent(self, event):
        hit = self._hit(event.position())
        if not hit or hit != self._press or event.button() != Qt.LeftButton:
            self._press = None
            return
        self._press = None
        kind, i = hit
        if kind == "page":
            self.present(self.button, self.group, (self.page+i) % self.pages)
            return
        w = self.visible_group[i]
        if kind == "close":
            self.closeOne.emit(w.hwnd, w.pid)
        else:
            self.dismiss()
            self.picked.emit(w.hwnd, w.pid)

    def wheelEvent(self, event):
        delta = event.angleDelta().y() or event.angleDelta().x()
        if self._wheel*delta < 0:
            self._wheel = 0
        self._wheel += delta
        if abs(self._wheel) >= 120:
            self.wheelStep.emit(self.key, 1 if self._wheel < 0 else -1)
            self._wheel = 0
        event.accept()

    def select(self, hwnd, direction):
        self.selected = hwnd
        for i, window in enumerate(self.group):
            if window.hwnd == hwnd and i//self.capacity != self.page:
                self.present(self.button, self.group, i//self.capacity)
                break
        self.fx.to("direction", 0., 190, spring, start=8. * direction * effect("wheel").intensity, kind="wheel")
        self.update()

    def motion_frame(self):
        if not self.isVisible():
            return
        self.boxes = []
        ratio = self.devicePixelRatioF()
        total = min(5, max(0, len(self.thumbs)-1))
        settings = effect("preview", self.bar.config.bar)
        slide = tuned(spring, settings)
        for i, thumb in enumerate(self.thumbs):
            t = clamp(self.fx["reveal"] * (1 + total * .125) - min(5, i)*.125)
            alpha = ease(t)
            offset = (1 - slide(t)) * (16 if self._above else -16) * settings.intensity
            x = self.GAP + (self._card_width+self.GAP) * i
            edge = self.bar._edge()
            dx = -offset if edge == "left" else offset if edge == "right" else 0.
            box = QRectF(x + dx, 6 if edge in ("left", "right") else 6 + offset,
                         self._card_width, self.HEADER+self.THUMB+10)
            close = QRectF(box.right()-27, box.top()+4, 23, 23)
            self.boxes.append((box, close, alpha))
            if thumb and thumb.handle:
                w, h = thumb.size
                factor = min((box.width()-18)/w, self.THUMB/h)
                cx, cy = box.center().x(), box.top()+self.HEADER+self.THUMB/2
                dest = (cx-w*factor/2, cy-h*factor/2, cx+w*factor/2, cy+h*factor/2)
                thumb.place(tuple(round(x*ratio) for x in dest), round(alpha*255))
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        theme = self.bar.theme
        font = QFont(theme["font"])
        font.setPixelSize(12)
        p.setFont(font)
        for i, (box, close, alpha) in enumerate(self.boxes):
            win = self.visible_group[i]
            p.setOpacity(alpha)
            glass.shell(p, box, 13, theme, solid=True)
            selected = self.selected == win.hwnd or (not self.selected and self.bar._foreground == win.hwnd)
            if selected or self.hover in (("switch", i), ("close", i)):
                p.setBrush(Qt.NoBrush)
                p.setPen(QPen(QColor("#508dff") if selected else QColor(theme["muted"]), 1.5))
                p.drawRoundedRect(box, 13, 13)
            title = QRectF(box.left()+11, box.top(), box.width()-42, self.HEADER)
            if selected:
                title.translate(self.fx["direction"], 0)
            p.setPen(QColor(theme["fg"]))
            p.drawText(title, Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(win.title, Qt.ElideRight, int(title.width())))
            hot = self.hover == ("close", i)
            if hot:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor("#d84949"))
                p.drawRoundedRect(close, 6, 6)
            p.setPen(QPen(QColor("#ffffff" if hot else theme["muted"]), 1.3))
            mid = close.center()
            for sign in (-1, 1):
                p.drawLine(mid-QPointF(4, 4*sign), mid+QPointF(4, 4*sign))
            if not self.thumbs[i] or not self.thumbs[i].handle:
                p.setPen(QColor(theme["muted"]))
                p.drawText(box, Qt.AlignCenter, tr("无法预览  ·  点击切换"))
        if self.rail:
            p.setOpacity(1.)
            p.setPen(QColor(theme["fg"]))
            p.drawText(QRect(0, self.height()-self.rail, self.width(), self.rail), Qt.AlignCenter,
                       tr("‹   上一页     {0} / {1}     下一页   ›", self.page + 1, self.pages))
        p.end()
