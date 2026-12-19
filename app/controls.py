"""设置页使用标准 Qt 控件的交互与可访问性，只替换绘制和过渡。"""
from __future__ import annotations

from math import sin, pi

from PySide6.QtCore import Qt, QRectF, QPointF, QPoint
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QLabel, QPushButton, QSlider, QSpinBox, QStyle,
    QStyleOptionButton, QStyleOptionSlider, QTabBar, QWidget,
)

from .i18n import tr
from .motion import Motion, clamp, spring
from .panels import Reveal

BLUE = "#2F6FED"


class PillTabs(QTabBar):
    def __init__(self, theme):
        super().__init__()
        self.theme = theme
        self.fx = Motion(self, "tab")
        self._target = None
        self.currentChanged.connect(self._select)
        self.setExpanding(False)
        self.setDrawBase(False)
        self.setCursor(Qt.PointingHandCursor)

    def _edges(self, index):
        rect = self.tabRect(index).adjusted(2, 2, -4, -2)
        return rect.x(), rect.x() + rect.width()

    def _select(self, index):
        if index < 0 or not self.isVisible() or self._target is None:
            self._target = None
            self.fx.reset()
            return
        left, right = self._target = self._edges(index)
        forward = left > self.fx["l"]
        self.fx.to("l", left, 245 if forward else 155, spring)
        self.fx.to("r", right, 155 if forward else 245, spring)

    def showEvent(self, event):
        # Qt 可能先滚动到预选项，再把标签栏扩展到最终宽度。
        self._target = None
        self.fx.reset()
        super().showEvent(event)

    def paintEvent(self, event):
        current = self.currentIndex()
        if current >= 0:
            # 首帧和重新排版都以当前标签实际边界为准。正常切换时目标相同，保留动画。
            edges = self._edges(current)
            if self._target != edges:
                self._target = edges
                self.fx.reset(l=edges[0], r=edges[1])
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.theme["hover"]))
        p.drawRoundedRect(QRectF(self.rect()), 11, 11)
        if current >= 0:
            p.setBrush(QColor(self.theme["soft"]))
            p.setPen(QPen(QColor(BLUE if self.hasFocus() else self.theme["border"]), 1))
            p.drawRoundedRect(QRectF(self.fx["l"], 2, self.fx["r"]-self.fx["l"], self.height()-4), 9, 9)
        for index in range(self.count()):
            selected = current == index
            font = self.font()
            font.setBold(selected)
            p.setFont(font)
            p.setPen(QColor(self.theme["fg" if selected else "muted"]))
            p.drawText(self.tabRect(index).adjusted(2, 0, -4, 0), Qt.AlignCenter, self.tabText(index))


class Toggle(QCheckBox):
    def __init__(self, text):
        super().__init__(text)
        self.fx = Motion(self, "toggle")
        self.toggled.connect(self._change)
        self.setCursor(Qt.PointingHandCursor)

    def _change(self, checked):
        self.fx.to("value", float(checked), 210, spring)
        self.fx.to("kick", 1., 200, lambda t: t, start=0.)

    def showEvent(self, event):
        self.fx.reset(value=float(self.isChecked()), kick=0.)
        super().showEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        o = QStyleOptionButton()
        self.initStyleOption(o)
        indicator = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, o, self)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setOpacity(1. if self.isEnabled() else .48)
        p.setPen(Qt.NoPen)
        r = QRectF(indicator).adjusted(1, 1, -1, -1)
        p.setBrush(QColor("#939EAE"))
        p.drawRoundedRect(r, r.height()/2, r.height()/2)
        u = clamp(self.fx["value"])
        c = QColor(BLUE)
        c.setAlphaF(u)
        p.setBrush(c)
        p.drawRoundedRect(r, r.height()/2, r.height()/2)
        d = r.height()-4
        stretch = min(6 * sin(pi*self.fx["kick"]), max(0, r.width()-r.height()))
        x = r.left()+2 + (r.width()-r.height()-stretch)*u
        p.setBrush(QColor("#FFFFFF"))
        p.drawRoundedRect(QRectF(x, r.top()+2, d+stretch, d), d/2, d/2)


class JellySlider(QSlider):
    def __init__(self, orientation):
        super().__init__(orientation)
        self.setMinimumHeight(28)
        self.fx = Motion(self, "slider")
        self.sliderPressed.connect(self._lift)
        self.sliderReleased.connect(self._drop)
        self.valueChanged.connect(self._move)
        self._bubble = None
        self.label = None

    def _move(self, value):
        self.fx.to("pos", float(value), 95, spring)
        self.fx.to("stretch", 0., 140, start=min(1., .22 + abs(value-self.fx["pos"])*.14))

    def _lift(self):
        if self._bubble is None:
            self._bubble = QLabel(self.parentWidget())
            self._bubble.setAlignment(Qt.AlignCenter)
            self._bubble.setAttribute(Qt.WA_TransparentForMouseEvents)
            self._bubble.setStyleSheet("color:white;background:#2F6FED;border-radius:9px;font-size:11px;")
        self._bubble.raise_()
        self._bubble.show()
        self.fx.to("lift", 1., 165, spring)

    def _drop(self):
        self.fx.to("lift", 0., 115)

    def showEvent(self, event):
        super().showEvent(event)
        self.fx.reset(pos=float(self.value()), lift=0., stretch=0.)

    def hideEvent(self, event):
        if self._bubble:
            self._bubble.hide()
        super().hideEvent(event)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(.48)
        opt = QStyleOptionSlider()
        self.initStyleOption(opt)
        handle = self.style().subControlRect(QStyle.CC_Slider, opt, QStyle.SC_SliderHandle, self)
        pad = max(8., handle.width()/2)
        span = self.width() - 2 * pad
        u = clamp((self.fx["pos"] - self.minimum()) / max(1, self.maximum()-self.minimum()))
        x, y = pad + u*span, self.height()/2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(142, 157, 183, 70))
        p.drawRoundedRect(QRectF(pad, y-2, span, 4), 2, 2)
        p.setBrush(QColor(BLUE))
        p.drawRoundedRect(QRectF(pad, y-2, x-pad, 4), 2, 2)
        lift = self.fx["lift"]
        d = 6.5 + lift + (1. if self.hasFocus() else 0.)
        width = d + 3*self.fx["stretch"]
        p.setPen(QPen(QColor(BLUE), 2))
        p.setBrush(QColor("white"))
        p.drawEllipse(QPointF(clamp(x, width+1, self.width()-width-1), y), width, d)
        p.end()
        if self._bubble:
            if lift > .02 and self.isVisible():
                self._bubble.show()
                self._bubble.setText(self.label.text() if self.label else str(self.value()))
                center = self.mapToParent(QPoint(round(x), 0))
                y = max(1, center.y() - round(16 * lift))
                self._bubble.setGeometry(center.x()-24, y, 48, 19)
            else:
                self._bubble.hide()


class RollText(QWidget):
    def paintEvent(self, event):
        p = QPainter(self)
        box = self.parentWidget()
        p.fillRect(self.rect(), QColor(box.theme["soft"]))
        p.setPen(QColor(box.theme["fg"]))
        p.setFont(box.lineEdit().font())
        delta = self.height() * box.direction
        t = box.fx["change"]
        for value, offset in ((box.old_text, -t), (box.text(), 1-t)):
            p.drawText(self.rect().adjusted(2, 0, 0, 0).translated(0, round(offset * delta)),
                       Qt.AlignLeft | Qt.AlignVCenter, value)


class NumberStepper(QSpinBox):
    def __init__(self, theme):
        super().__init__()
        self.theme = theme
        self.fx = Motion(self, "stepper")
        self.roll = RollText(self)
        self.roll.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.roll.hide()

    def stepBy(self, steps):
        self.old_text = self.text()
        self.direction = 1 if steps > 0 else -1
        super().stepBy(steps)
        if self.text() != self.old_text and self.isVisible():
            self.roll.setGeometry(self.lineEdit().geometry())
            self.roll.show()
            self.roll.raise_()
            self.fx.to("change", 1., 158, start=0.)
            self.motion_frame()

    def motion_frame(self):
        if self.fx.tracks:
            self.roll.update()
        else:
            self.roll.hide()


class SpringCombo(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(self.palette().text().color(), 1.45, Qt.SolidLine, Qt.RoundCap))
        p.translate(self.width()-13, self.height()/2)
        p.drawLine(QPointF(-3, -1.5), QPointF(0, 1.5))
        p.drawLine(QPointF(0, 1.5), QPointF(3, -1.5))

    def showPopup(self):
        super().showPopup()
        popup = self.view().window()
        if popup != self.window() and popup.isVisible():
            if not hasattr(popup, "_tbz_reveal"):
                popup._tbz_reveal = Reveal(popup, "combo")
            self.reveal = popup._tbz_reveal
            self.reveal.open()


class SaveButton(QPushButton):
    def __init__(self):
        super().__init__(tr("保存"))
        self.setObjectName("primary")
        self.setDefault(True)
        self.setMinimumWidth(80)
        self.state = "idle"
        self.fx = Motion(self, "save")

    def set_state(self, state):
        self.state = state
        if state == "done":
            self.fx.to("check", 1., 220, start=0.)
        if state == "busy":
            self.fx.to("spin", 1., 750, lambda t:t, start=0.)
        self.update()

    def paintEvent(self, event):
        if self.state == "idle":
            return super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(BLUE if self.state == "busy" else "#16845E"))
        p.drawRoundedRect(QRectF(self.rect()), 8, 8)
        p.setPen(QPen(QColor("white"), 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        y = self.height()/2
        if self.state == "busy":
            p.drawArc(QRectF(self.width()/2-7, y-7, 14, 14), int(-5760*self.fx["spin"]), 4080)
        else:
            t = self.fx["check"]
            path = QPainterPath(QPointF(11, y))
            path.lineTo(11+4*min(1., 3*t), y+4*min(1., 3*t))
            if t > 1/3:
                path.lineTo(15+9*(1.5*t-.5), y+4-10*(1.5*t-.5))
            p.drawPath(path)
            p.drawText(self.rect().adjusted(18, 0, 0, 0), Qt.AlignCenter, tr("已保存"))
