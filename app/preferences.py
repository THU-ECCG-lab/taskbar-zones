"""设置中的外观、动效、系统和工作模式。所有表单只修改编辑器副本。"""
from __future__ import annotations

import copy
import os
from datetime import datetime

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QColor, QFont, QGuiApplication, QPainter, QPen, QLinearGradient
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QMessageBox, QPushButton,
    QScrollArea, QVBoxLayout, QWidget, QFileDialog, QListWidgetItem, QButtonGroup,
)

from .i18n import tr
from . import config, displays, effects, glass, profiles, theme
from .controls import NumberStepper, SpringCombo, Toggle, JellySlider
from .panels import MotionList


def note(text):
    widget = QLabel(text)
    widget.setObjectName("subtitle")
    widget.setWordWrap(True)
    return widget


def combo(items):
    widget = SpringCombo()
    for key, label in items.items():
        widget.addItem(label, key)
    return widget


def panel(name):
    box = QFrame()
    box.setObjectName("panel")
    grid = QGridLayout(box)
    grid.setContentsMargins(16, 14, 16, 15)
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(10)
    grid.setColumnStretch(1, 1)
    label = QLabel(name)
    label.setObjectName("groupHead")
    grid.addWidget(label, 0, 0, 1, 3)
    return box, grid


def scrollable():
    page = QScrollArea()
    page.setWidgetResizable(True)
    page.setFrameShape(QFrame.NoFrame)
    body = QWidget()
    body.setMinimumWidth(768)
    body.setObjectName("lookBody")
    lay = QVBoxLayout(body)
    lay.setContentsMargins(0, 9, 6, 3)
    lay.setSpacing(10)
    page.setWidget(body)
    return page, lay


def add_pair(layout, first, second):
    row = QHBoxLayout()
    row.setSpacing(10)
    row.addWidget(first, 1)
    row.addWidget(second, 1)
    layout.addLayout(row)


class SkinPicker(QPushButton):
    """纯矢量缩略示意，选中和键盘焦点都提供醒目的轮廓。"""
    def __init__(self, key, owner):
        super().__init__(config.SKINS[key])
        self.key = key
        self.owner = owner
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(77)
        self.setAccessibleName(self.text())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = self.owner.theme
        selected = self.isChecked() or self.hasFocus()
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setBrush(QColor(t["hover"] if self.underMouse() or selected else t["bg"]))
        p.setPen(QPen(QColor("#4384f4" if selected else t["border"]), 1.6 if selected else 1))
        p.drawRoundedRect(r, 10, 10)
        dark = self.owner.cfg.bar.theme == "dark" or (
            self.owner.cfg.bar.theme == "system" and t["name"] == "dark")
        palette = theme.get_theme("dark" if dark else "light", self.key)
        pad = QRectF(r.center().x()-54, r.y()+8, 108, 35)
        g = QLinearGradient(pad.topLeft(), pad.bottomRight())
        g.setColorAt(0, QColor("#558dea"))
        g.setColorAt(.52, QColor("#9bbdee"))
        g.setColorAt(1., QColor("#6fb6bb"))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(pad, 7, 7)
        strip = pad.adjusted(10, 7, -10, -7)
        glass.shell(p, strip, 7, palette, material=True, light=strip.center(),
                    power=1 if self.key == "liquid" else 0.)
        p.setPen(Qt.NoPen)
        for i, color in enumerate(("#608efa", "#39ae98", "#e9aa57", "#b478eb")):
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(strip.x()+10+i*19, strip.y()+5, 11, 11), 3, 3)
        p.setPen(QColor(t["fg"]))
        font = QFont(t["font"])
        font.setPixelSize(12)
        font.setBold(self.isChecked())
        p.setFont(font)
        p.drawText(r.adjusted(0, 42, 0, -2), Qt.AlignCenter, self.text())
        p.end()


class SettingsPages:
    def _bind(self, name, widget, attr):
        self._bindings[name] = widget
        setattr(self, attr or name+"_check", widget)
        signal = (widget.toggled if isinstance(widget, Toggle) else widget.currentIndexChanged
                  if isinstance(widget, SpringCombo) else widget.valueChanged)
        signal.connect(self._look_changed)
        return widget

    def _choice(self, grid, row, title, name, options, attr=None):
        w = self._bind(name, combo(options), attr or name+"_combo")
        w.setAccessibleName(title)
        grid.addWidget(QLabel(title), row, 0)
        grid.addWidget(w, row, 1, 1, 2)
        return w

    def _flag(self, grid, row, title, name, attr=None):
        w = self._bind(name, Toggle(title), attr)
        grid.addWidget(w, row, 0, 1, 3)
        return w

    def _step(self, grid, row, title, name, low, high, suffix, step=1, attr=None):
        w = NumberStepper(self.theme)
        w.setRange(low, high)
        w.setSingleStep(step)
        w.setSuffix(suffix)
        w.setAccessibleName(title)
        grid.addWidget(QLabel(title), row, 0)
        grid.addWidget(w, row, 1, Qt.AlignLeft)
        return self._bind(name, w, attr or name+"_spin")

    def _range(self, grid, row, title, name, lo, hi, *, factor=1, unit=" px", attr=None):
        slider = JellySlider(Qt.Horizontal)
        slider.setRange(lo, hi)
        slider.setMinimumWidth(125)
        slider.setAccessibleName(title)
        value = QLabel()
        value.setObjectName("value")
        value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        value.setMinimumWidth(48)
        slider.label = value
        grid.addWidget(QLabel(title), row, 0)
        grid.addWidget(slider, row, 1)
        grid.addWidget(value, row, 2)
        self._ranges[name] = factor, unit, value
        setattr(self, (attr or name)+"_value", value)
        return self._bind(name, slider, (attr or name)+"_slider")

    def _build_look_page(self):
        self._syncing = True
        self._bindings, self._ranges = {}, {}
        page, lay = scrollable()
        self._look_scroll = page
        skin, g = panel(tr("主题"))
        self.skin_group = QButtonGroup(self)
        self.skin_pickers = {}
        row = QHBoxLayout()
        row.setSpacing(9)
        for key in config.SKINS:
            button = SkinPicker(key, self)
            button.clicked.connect(self._look_changed)
            self.skin_group.addButton(button)
            self.skin_pickers[key] = button
            row.addWidget(button, 1)
        g.addLayout(row, 1, 0, 1, 3)
        choice = self._choice(g, 2, tr("配色"), "theme", {"system": tr("跟随系统"), "light": tr("浅色"), "dark": tr("深色")})
        choice.setMaximumWidth(232)
        g.removeWidget(choice)
        sub = QHBoxLayout()
        sub.addWidget(choice)
        sub.addSpacing(14)
        sub.addWidget(self._bind("blur", Toggle(tr("原生背景模糊")), "blur_check"))
        sub.addStretch(1)
        g.addLayout(sub, 2, 1, 1, 2)
        lay.addWidget(skin)
        icons, g = panel(tr("图标与放大"))
        self._range(g, 1, tr("图标大小"), "icon_size", 18, 64, attr="icon")
        self._range(g, 2, tr("图标间距"), "icon_gap", 0, 32)
        self._flag(g, 3, tr("统一圆角图标容器"), "icon_tiles")
        self._flag(g, 4, tr("显示运行状态和窗口数量"), "show_running")
        self._flag(g, 5, tr("显示未固定的运行窗口"), "running_zone")
        self._flag(g, 6, tr("鼠标靠近时放大"), "magnify")
        self._range(g, 7, tr("放大倍数"), "magnify_scale", 100, 200, factor=100, unit="×", attr="scale")
        self._step(g, 8, tr("影响范围"), "magnify_spread", 0, 4, tr(" 个图标"), attr="spread_spin")
        zones, g = panel(tr("分区与标签"))
        self._flag(g, 1, tr("显示分区标签"), "show_labels", "labels_check")
        self._choice(g, 2, tr("标签样式"), "label_style", config.LABELS)
        self._flag(g, 3, tr("独立圆角胶囊"), "zone_capsules")
        self._flag(g, 4, tr("分区底部彩色短线"), "zone_underline")
        self._range(g, 5, tr("背景着色"), "zone_tint", 0, 24, unit="%")
        self._range(g, 6, tr("分区间距"), "zone_gap", 0, 48)
        self._choice(g, 7, tr("收起样式"), "tab_style", config.TABS)
        add_pair(lay, icons, zones)
        body, g = panel(tr("栏体与位置"))
        self._range(g, 1, tr("不透明度"), "opacity", 40, 100, factor=100, unit="%")
        self._range(g, 2, tr("圆角半径"), "radius", 0, 40)
        self._range(g, 3, tr("与屏幕边缘间距"), "gap", 0, 80)
        g.addWidget(note(tr("圆角设为 0 时自动匹配高度。原生模糊不可用时，玻璃主题会使用透明渐变。")), 4, 0, 1, 3)
        lay.addWidget(body)
        lay.addStretch(1)
        return page

    def _build_motion_page(self):
        page, lay = scrollable()
        overall, g = panel(tr("整体风格"))
        self._flag(g, 1, tr("开启动效"), "motion_enabled")
        self._choice(g, 2, tr("动效模式"), "motion_mode", effects.MODES)
        self.mode_help = note("")
        g.addWidget(self.mode_help, 3, 0, 1, 3)
        self._flag(g, 4, tr("根据刷新率与绘制负载自适应"), "adaptive")
        genie, g = panel(tr("窗口缩入与还原"))
        self._flag(g, 1, tr("使用整窗 Genie 动效"), "minimize_anim", "minimize_check")
        self._flag(g, 2, tr("优先对准应用图标"), "minimize_target", "min_target_check")
        self._step(g, 3, tr("基础时长"), "minimize_ms", 120, 600, " ms", 20, "min_ms_spin")
        self.preview_button = QPushButton(tr("预览缩入"))
        self.preview_button.setAutoDefault(False)
        self.preview_button.clicked.connect(self._test_minimize)
        g.addWidget(self.preview_button, 3, 2)
        self._choice(g, 4, tr("绘制方式"), "renderer", {"auto": tr("自动 · GPU 优先"), "dwm": tr("兼容 · DWM 分段")})
        self.genie_hint = note("")
        g.addWidget(self.genie_hint, 5, 0, 1, 3)
        add_pair(lay, overall, genie)

        tune, g = panel(tr("单项动效"))
        self.fx_choice = combo(effects.EFFECTS)
        self.fx_choice.setAccessibleName(tr("选择要调整的动效"))
        self.fx_choice.currentIndexChanged.connect(self._sync_effect)
        self.fx_toggle = Toggle(tr("启用此项"))
        self.fx_toggle.toggled.connect(self._effect_changed)
        self.fx_reset = QPushButton(tr("重置此项"))
        self.fx_reset.clicked.connect(self._reset_effect)
        choose = QHBoxLayout()
        choose.addWidget(self.fx_choice, 1)
        choose.addSpacing(14)
        choose.addWidget(self.fx_toggle)
        choose.addStretch(1)
        choose.addWidget(self.fx_reset)
        g.addLayout(choose, 1, 0, 1, 3)
        self.fx_sliders = {}
        for i, (key, title) in enumerate((("speed", tr("速度")), ("spring", tr("弹性")), ("intensity", tr("强度"))), 2):
            s = JellySlider(Qt.Horizontal)
            s.setRange(*effects.LIMITS[key])
            s.setAccessibleName(title)
            s.label = QLabel()
            s.label.setObjectName("value")
            s.label.setFixedWidth(50)
            s.label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            s.valueChanged.connect(self._effect_changed)
            self.fx_sliders[key] = s
            g.addWidget(QLabel(title), i, 0)
            g.addWidget(s, i, 1)
            g.addWidget(s.label, i, 2)
        self.fx_note = note("")
        g.addWidget(self.fx_note, 5, 0, 1, 3)
        lay.addWidget(tune)
        lay.addWidget(note(tr("系统保护的窗口只显示轮廓。整窗内容只在动效期间使用，不写入配置和磁盘。")))
        lay.addStretch(1)
        return page

    def _build_system_page(self):
        page, lay = scrollable()
        display, g = panel(tr("显示器与停靠"))
        self._choice(g, 1, tr("显示器"), "screen", {-1: tr("主屏 · 跟随系统")})
        self._flag(g, 2, tr("每块屏幕各显示一条分区栏"), "all_screens")
        self._choice(g, 3, tr("贴合位置"), "edge", {"bottom": tr("底边"), "top": tr("顶边"), "left": tr("左侧"), "right": tr("右侧")})
        self._choice(g, 4, tr("对齐方式"), "align", {"center": tr("居中"), "left": tr("靠左"), "right": tr("靠右")})
        self._flag(g, 5, tr("锁定边缘，为分区栏保留空间"), "edge_lock")
        self._flag(g, 6, tr("锁定时让 Windows 任务栏自动隐藏"), "hide_taskbar")
        self.screen_note = note("")
        g.addWidget(self.screen_note, 7, 0, 1, 3)
        layout, g = panel(tr("自动收起与窗口"))
        self._flag(g, 1, tr("全屏播放、演示或游戏时自动避让"), "avoid_fullscreen")
        self._flag(g, 2, tr("指针离开后收起分区栏"), "auto_hide")
        self._step(g, 3, tr("收起延时"), "hide_delay_ms", 200, 5000, " ms", 100)
        self._flag(g, 4, tr("悬停预览同组窗口"), "preview_windows")
        self._step(g, 5, tr("预览延时"), "preview_delay_ms", 150, 1500, " ms", 50)
        self._flag(g, 6, tr("Ctrl + Alt + Space 打开搜索"), "hotkey_search", "hotkey_check")
        self._flag(g, 7, tr("Ctrl + Alt + 1–9 切换工作模式"), "hotkey_modes")
        add_pair(lay, display, layout)
        lay.addWidget(note(tr("保存后应用屏幕、锁定和快捷键设置。显示器暂时断开时使用主屏，重新连接后回到原屏。")))
        lay.addWidget(note(tr("系统任务栏原本已自动隐藏时，分区栏不会接管。只有接管期间才会启动临时恢复进程。")))
        lay.addStretch(1)
        return page

    def _screen_options(self):
        combo_box = self.screen_combo
        combo_box.clear()
        combo_box.addItem(tr("主屏 · 跟随系统"), -1)
        screens = QGuiApplication.screens()
        for i, screen in enumerate(screens):
            x, y, r, b = displays.native_bounds(screen)
            combo_box.addItem(tr("屏幕 {0}    {1} × {2}    {3:.0f} Hz", i + 1, r - x, b - y, screen.refreshRate()), i)
        bar = self.cfg.bar
        index = displays.selection(bar, screens)
        if index is None and bar.screen >= 0:
            combo_box.addItem(tr("原显示器已断开 · 暂用主屏"), -2)
            index = -2
        return index if index is not None else -1

    @staticmethod
    def _set_control(w, value):
        if isinstance(w, Toggle):
            w.setChecked(bool(value))
            w.fx.reset(value=float(value), kick=0.)
        elif isinstance(w, SpringCombo):
            w.setCurrentIndex(max(0, w.findData(value)))
        else:
            w.setValue(int(value))
            if isinstance(w, JellySlider):
                w.fx.reset(pos=float(value), lift=0., stretch=0.)

    def _sync_look_widgets(self):
        self._syncing = True
        bar = self.cfg.bar
        self.skin_pickers[bar.skin].setChecked(True)
        self._running_label = bar.running_zone or tr("运行中")
        for name, w in self._bindings.items():
            old = w.blockSignals(True)
            value = getattr(bar, name)
            if name == "running_zone":
                value = bool(value)
            if name == "screen":
                value = self._screen_options()
            if name == "edge_lock":
                value = bar.docked
            if name in self._ranges:
                value = round(value * self._ranges[name][0])
            self._set_control(w, value)
            w.blockSignals(old)
        self._syncing = False
        self._refresh_look_values()
        self._sync_effect()
        self._refresh_modes()

    def _look_changed(self, *_args):
        if self._syncing:
            return
        bar = self.cfg.bar
        was_mode = (bar.motion_mode, bar.motion_enabled)
        bar.skin = next((k for k, w in self.skin_pickers.items() if w.isChecked()), bar.skin)
        for name, widget in self._bindings.items():
            if isinstance(widget, Toggle):
                value = widget.isChecked()
            elif isinstance(widget, SpringCombo):
                value = widget.currentData()
            else:
                value = widget.value()
                if name in self._ranges and self._ranges[name][0] != 1:
                    value /= self._ranges[name][0]
            if name == "screen":
                if value == -2 or widget is not self.sender():
                    continue
                bar.screen_uid = ""
            if name == "running_zone":
                value = self._running_label if value else ""
            setattr(bar, name, value)
        displays.remember(bar, QGuiApplication.screens())
        bar.dock = "floating"
        if bar.docked:
            bar.auto_hide = False
        else:
            bar.hide_taskbar = False
        if self.sender() is self.edge_lock_check:
            for key in ("auto_hide", "hide_taskbar"):
                w = self._bindings[key]
                w.blockSignals(True)
                self._set_control(w, getattr(bar, key))
                w.blockSignals(False)
        if was_mode != (bar.motion_mode, bar.motion_enabled):
            self._sync_effect()
        self._refresh_look_values()
        self._preview_timer.start(70)

    def _refresh_look_values(self):
        bar = self.cfg.bar
        for name, (factor, unit, label) in self._ranges.items():
            v = self._bindings[name].value()
            label.setText(f"{v/factor:.2f}×" if unit == "×" else f"{v}{unit}")
        for widget in self.skin_pickers.values():
            widget.update()
        self.theme_combo.setEnabled(bar.skin != "oled")
        self.blur_check.setEnabled(bar.skin in ("fluent", "liquid"))
        self.zone_tint_slider.setEnabled(bar.zone_capsules)
        self.label_style_combo.setEnabled(bar.show_labels)
        self.running_zone_check.setEnabled(bar.show_running)
        self.scale_slider.setEnabled(bar.magnify)
        self.spread_spin.setEnabled(bar.magnify)
        self.screen_combo.setEnabled(not bar.all_screens)
        side = bar.edge in ("left", "right")
        self.align_combo.setItemText(1, tr("靠上") if side else tr("靠左"))
        self.align_combo.setItemText(2, tr("靠下") if side else tr("靠右"))
        self.align_combo.setEnabled(not bar.docked)
        self.hide_taskbar_check.setEnabled(bar.docked)
        self.auto_hide_check.setEnabled(not bar.docked)
        self.hide_delay_ms_spin.setEnabled(not bar.docked and bar.auto_hide)
        self.preview_delay_ms_spin.setEnabled(bar.preview_windows)
        self.screen_note.setText(tr("锁定期间退出会归还屏幕空间，自动收起暂停。") if bar.docked
                                 else tr("当前为悬浮模式，不改变系统任务栏。"))
        self.motion_mode_combo.setEnabled(bar.motion_enabled)
        self.mode_help.setText({
            "minimal": tr("保留开关、按压等即时反馈，关闭大幅移动。"),
            "smooth": tr("响应更快，减少回弹和位移。"),
            "lively": tr("完整曲面、弹性放大和灵动胶囊。"),
            "custom": tr("逐项设置开关、速度、弹性与强度。"),
        }[bar.motion_mode] if bar.motion_enabled else tr("已停用动画，点击、排序与窗口预览仍可使用。"))
        self.minimize_check.setEnabled(bar.motion_enabled)
        active = bar.motion_enabled and bar.minimize_anim
        self.min_target_check.setEnabled(active)
        self.min_ms_spin.setEnabled(active)
        self.renderer_combo.setEnabled(active)
        self.preview_button.setEnabled(effects.motion_for_window(bar))
        shrink = effects.effect("genie", bar).ms(bar.minimize_ms) if active else 0
        reverse = effects.effect("restore", bar).ms(bar.minimize_ms) if active else 0
        ms = lambda n: f"{n} ms" if n else tr("关闭")
        self.genie_hint.setText(tr("当前缩入 {0}    ·    点击分区栏还原 {1}", ms(shrink), ms(reverse)))
        if hasattr(self, "fx_choice"):
            self._enable_tuning()

    def _sync_effect(self, *_args):
        if self._syncing:
            return
        self._syncing = True
        key = self.fx_choice.currentData()
        data = self.cfg.bar.effects.get(key, {})
        self._set_control(self.fx_toggle, data.get("enabled", True))
        for name, slider in self.fx_sliders.items():
            self._set_control(slider, data.get(name, 100))
            slider.label.setText(f"{slider.value()}%")
        self._syncing = False
        self._enable_tuning()

    def _enable_tuning(self):
        bar = self.cfg.bar
        editable = bar.motion_mode == "custom" and bar.motion_enabled
        self.fx_toggle.setEnabled(editable)
        self.fx_reset.setEnabled(editable)
        for slider in self.fx_sliders.values():
            slider.setEnabled(editable and self.fx_toggle.isChecked())
        self.fx_note.setText(tr("速度越高，时长越短。弹性和强度控制运动曲线与幅度。") if editable else
                             tr("切换到自定义模式即可编辑单项参数。使用其他模式时仍保留自定义值。"))

    def _effect_changed(self, *_args):
        if self._syncing:
            return
        data = {"enabled": self.fx_toggle.isChecked()}
        for key, slider in self.fx_sliders.items():
            data[key] = slider.value()
            slider.label.setText(f"{slider.value()}%")
        self.cfg.bar.effects[self.fx_choice.currentData()] = data
        self._refresh_look_values()
        self._preview_timer.start(70)

    def _reset_effect(self):
        self.cfg.bar.effects.pop(self.fx_choice.currentData(), None)
        self._sync_effect()
        self._refresh_look_values()
        self._preview_timer.start(70)

    def _test_minimize(self):
        self._preview_timer.stop()
        self._emit_preview()
        self.preview_minimize.emit()

    def _build_modes_page(self):
        page = QWidget()
        body = QHBoxLayout(page)
        body.setContentsMargins(0, 10, 0, 0)
        body.setSpacing(12)
        modes, g = panel(tr("工作模式"))
        self.mode_list = MotionList()
        self.mode_list.currentRowChanged.connect(self._choose_mode)
        g.addWidget(self.mode_list, 1, 0, 1, 3)
        g.setRowStretch(1, 1)
        buttons = QHBoxLayout()
        for name, callback in ((tr("新建"), self._new_mode), (tr("复制"), self._copy_mode),
                               (tr("重命名"), self._rename_mode), (tr("删除"), self._remove_mode)):
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(callback)
            buttons.addWidget(button)
            if name == tr("删除"):
                self.remove_mode = button
                button.setObjectName("danger")
        g.addLayout(buttons, 2, 0, 1, 3)
        g.addWidget(note(tr("选择模式后可在「分区与程序」中编辑。图标、分区和排序独立保存，外观和系统设置共用。")), 3, 0, 1, 3)
        body.addWidget(modes, 5)
        side = QVBoxLayout()
        side.setSpacing(10)
        summary, g = panel(tr("当前模式"))
        self.mode_info = QLabel()
        self.mode_info.setTextFormat(Qt.PlainText)
        self.mode_info.setWordWrap(True)
        g.addWidget(self.mode_info, 1, 0, 1, 3)
        btn = QPushButton(tr("编辑这套分区"))
        btn.clicked.connect(lambda: self.tabs.setCurrentIndex(0))
        g.addWidget(btn, 2, 0, 1, 3)
        side.addWidget(summary)
        data, g = panel(tr("配置与备份"))
        g.addWidget(note(tr("导出全部模式、程序路径、启动参数、自定义图标和偏好。备份可能包含个人信息，请妥善保管。")),
                    1, 0, 1, 3)
        actions = QHBoxLayout()
        self.export_button = QPushButton(tr("导出备份…"))
        self.export_button.clicked.connect(self._export)
        self.import_button = QPushButton(tr("导入配置…"))
        self.import_button.clicked.connect(self._import)
        actions.addWidget(self.export_button)
        actions.addWidget(self.import_button)
        g.addLayout(actions, 2, 0, 1, 3)
        self.restore_button = QPushButton(tr("恢复上一次保存前的配置"))
        self.restore_button.setEnabled(os.path.isfile(config.CONFIG_PATH+".bak"))
        self.restore_button.clicked.connect(lambda: self._load_backup(config.CONFIG_PATH+".bak"))
        g.addWidget(self.restore_button, 3, 0, 1, 3)
        self.backup_tip = note(tr("导入后可先检查分区和程序，点击「保存」再应用。"))
        g.addWidget(self.backup_tip, 4, 0, 1, 3)
        side.addWidget(data)
        side.addStretch(1)
        body.addLayout(side, 6)
        return page

    def _refresh_modes(self):
        self.mode_list.blockSignals(True)
        self.mode_list.clear()
        for i, profile in enumerate(self.cfg.layouts()):
            count = len(profile.zones)
            item = QListWidgetItem(tr("{0}     {1}     ·     {2} 个分区", i + 1, profile.name, count))
            item.setToolTip(profile.name)
            self.mode_list.addItem(item)
        self.mode_list.setCurrentRow(self.cfg.active_index)
        self.mode_list.blockSignals(False)
        self.remove_mode.setEnabled(bool(self.cfg.profiles))
        self._update_summary()

    def _update_summary(self):
        n = sum(len(z.apps) for z in self.cfg.zones)
        label = self.cfg.active_name
        self.active_label.setText(tr("{0}{1}   /   {2} 个分区   ·   {3} 个程序", label[:18], '…' if len(label) > 18 else '', len(self.cfg.zones), n))
        self.mode_info.setText(tr("{0}   ·   {1} 个程序\n", label[:40], n) +
                               "   /   ".join(z.name[:10] for z in self.cfg.zones[:6]) +
                               ("   …" if len(self.cfg.zones) > 6 else ""))

    def _choose_mode(self, index):
        if not 0 <= index < len(self.cfg.layouts()) or index == self.cfg.active_index:
            return
        if not self.cfg.zones:
            QMessageBox.warning(self, tr("无法切换"), tr("当前模式没有分区，请先添加一个分区。"))
            self._refresh_modes()
            return
        if self.cfg.switch(index):
            self._refresh_zones(select=0)
            self._refresh_modes()
            self._preview_timer.start(70)

    def _mode_name(self, title, default="", *, rename=False):
        if not rename:
            names = {p.name.casefold() for p in self.cfg.layouts()}
            base = default[:32]
            default = base
            n = 2
            while default.casefold() in names:
                suffix = f" {n}"
                default = base[:32-len(suffix)] + suffix
                n += 1
        value, ok = QInputDialog.getText(self, title, tr("模式名称"), text=default)
        value = value.strip()
        if not ok or not value or (rename and value == self.cfg.active_name):
            return ""
        if len(value) > 32 or any(p.name.casefold() == value.casefold()
                                  for i, p in enumerate(self.cfg.layouts())
                                  if not rename or i != self.cfg.active_index):
            QMessageBox.warning(self, title, tr("名称需要唯一，最多 32 个字符。"))
            return ""
        return value

    def _new_mode(self):
        kinds = [tr("空白"), *profiles.PRESETS]
        kind, ok = QInputDialog.getItem(self, tr("新建工作模式"), tr("选择模板"), kinds, editable=False)
        if not ok:
            return
        name = self._mode_name(tr("新建工作模式"), tr("新模式") if kind == tr("空白") else kind)
        if name:
            sources = [app for profile in self.cfg.layouts() for zone in profile.zones for app in zone.apps]
            profile = (config.Profile(name, [config.Zone(tr("常用"))]) if kind == tr("空白")
                       else profiles.template(kind, sources))
            profile.name = name
            self.cfg.profiles.append(profile)
            self._choose_mode(len(self.cfg.profiles))

    def _copy_mode(self):
        name = self._mode_name(tr("复制当前模式"), self.cfg.active_name + tr(" 副本"))
        if name:
            self.cfg.profiles.append(config.Profile(name, copy.deepcopy(self.cfg.zones)))
            self._choose_mode(len(self.cfg.profiles))

    def _rename_mode(self):
        name = self._mode_name(tr("重命名工作模式"), self.cfg.active_name, rename=True)
        if name:
            self.cfg.active_name = name
            self._refresh_modes()

    def _remove_mode(self):
        if self.cfg.profiles and QMessageBox.question(
                self, tr("删除工作模式"), tr("删除「{0}」及其分区？应用仍保留在系统中。", self.cfg.active_name)
        ) == QMessageBox.Yes:
            self.cfg.delete_current()
            self._refresh_modes()
            self._refresh_zones(select=0)
            self._preview_timer.start(70)

    def _export(self):
        filename = f"TaskbarZones-{datetime.now():%Y%m%d-%H%M%S}.json"
        path, _ = QFileDialog.getSaveFileName(self, tr("导出备份"), os.path.join(os.path.expanduser("~"), filename),
                                              tr("分区栏配置 (*.json)"))
        if not path:
            return
        try:
            config.export_config(self.cfg, path)
        except (ValueError, OSError, TypeError) as exc:
            QMessageBox.warning(self, tr("导出失败"), str(exc))
            return
        self.backup_tip.setText(tr("已导出 {0}", os.path.basename(path)))

    def _import(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("导入配置"), os.path.expanduser("~"),
                                              tr("分区栏配置 (*.json *.bak)"))
        if path:
            self._load_backup(path)

    def _load_backup(self, path):
        try:
            cfg = config.import_config(path)
        except (OSError, TypeError, ValueError, RecursionError) as exc:
            QMessageBox.warning(self, tr("导入失败"), str(exc))
            return
        count = sum(len(z.apps) for layout in cfg.layouts() for z in layout.zones)
        detail = tr("载入 {0} 套模式和 {1} 个程序入口？将替换当前编辑草稿。", len(cfg.layouts()), count)
        detail += tr("\n仅导入你信任的文件。请在保存前检查程序路径、启动参数和系统设置。")
        if cfg.bar.docked and cfg.bar.hide_taskbar:
            detail += tr("\n这份配置在保存后会锁定屏幕边缘并开启系统任务栏自动隐藏。")
        if QMessageBox.question(self, tr("载入备份"), detail, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) != QMessageBox.Yes:
            return
        self._preview_timer.stop()
        self.cfg = cfg
        self._sync_look_widgets()
        self._refresh_zones(select=0)
        self.backup_tip.setText(tr("已载入草稿。保存后应用，取消可放弃本次导入。"))
        self._preview_timer.start(70)
