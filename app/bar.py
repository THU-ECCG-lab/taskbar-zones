"""悬浮分区栏。

位置配置位于 config.json 的 bar 段。

* `edge`      —— 贴合屏幕的哪条边：bottom / top / left / right；
* `edge_lock` —— 是否用 AppBar 锁住这条边（最大化窗口不会压住它），
                 可选把系统任务栏设为自动隐藏，从而在位置上接管任务栏；
* `align`     —— 沿目标边对齐，侧边栏将 left / right 显示为靠上 / 靠下。

系统任务栏的状态由 Controller 统一管理。
"""

from __future__ import annotations

import ctypes.wintypes as wt
import math
import time

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QPainter
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from .i18n import tr
from . import displays, winapi, glass, theme as theme_mod
from .minitab import MiniTab
from .preview import WindowShelf
from .config import Config
from .genie import GenieOverlay
from .effects import effect, motion_for_window
from .panels import DynamicMenu
from .motion import FrameClock, Motion, clamp, rate, spring
from .surfaces import Island, MorphTip, layout_parts
from .widgets import (
    MIME_ZONE,
    IconButton,
    RunningBlock,
    Separator,
    ZoneBlock,
    ZoneLabel,
    app_match_key,
)

WM_APPBAR_CALLBACK = 0x0400 + 81  # WM_USER + 81
ABN_POSCHANGED = 1

# 贴边方向 -> 单位向量（屏幕坐标：x 向右、y 向下）
EDGE_NORMALS = {
    "bottom": (0.0, 1.0),
    "top": (0.0, -1.0),
    "left": (-1.0, 0.0),
    "right": (1.0, 0.0),
}


class ZoneBar(QWidget):
    editRequested = Signal(str)                 # "" = 打开编辑器；否则定位到该分区
    lookRequested = Signal()                    # 直接打开「外观」页
    reloadRequested = Signal()
    quitRequested = Signal()
    autoHideChanged = Signal(bool)
    edgeChanged = Signal(str)                   # 贴合边变化 bottom/top/left/right
    edgeLockChanged = Signal(bool)              # 占边锁变化
    hideTaskbarChanged = Signal(bool)
    minimizeAnimChanged = Signal(bool)          # 窗口缩入动效开关变化

    appActivated = Signal(object)               # AppItem
    appContextRequested = Signal(object, QPoint)
    windowActivated = Signal(object)            # exe key
    windowContextRequested = Signal(object, QPoint)
    zoneAddRequested = Signal(str)
    dropOnZone = Signal(str, object, int)
    toggleZone = Signal(str)
    wheelStep = Signal(str, int)
    switchProfile = Signal(int)
    settingsTab = Signal(int)
    desktopEvent = Signal(int, object)

    MARGIN_LR = 12
    MARGIN_TOP = 4
    MARGIN_BOTTOM = 6
    LABEL_HEIGHT = 14
    ROW_SPACING = 6         # 折行后两行之间的间隙（标签就在行首，太挤会黏在一起）

    def __init__(self, config: Config, icons, theme: dict, screen=None) -> None:
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus,
        )
        self.config = config
        self.icons = icons
        self.theme = dict(theme)
        self._skin_fx = Motion(self, "theme", palette=1.)
        self._light_fx = Motion(self, "glass")
        self._before = self._after = None
        self._focus_zone = ""
        self._avoiding = False
        self._return_to = "bar"
        self.shell_message = 0
        self.mode_hotkeys = set()
        self._launches = {}
        self._alerts = {}
        self._foreground = 0
        self._pending_running = None
        self._activity = FrameClock(self)
        self._activity.timeout.connect(self._step_activity)
        self._screen_hint = screen    # 指定显示在哪块屏；None = 主屏

        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        # 纵向容器：内容超宽时拆成多行，行内再横向排
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(self.MARGIN_LR, self.MARGIN_TOP, self.MARGIN_LR, self.MARGIN_BOTTOM)
        self._lay.setSpacing(self.ROW_SPACING)
        self._lay.setAlignment(Qt.AlignCenter)
        self._rows: list[QHBoxLayout] = []

        self._blocks: list[ZoneBlock] = []
        self._running_block: RunningBlock | None = None
        self._running_sep: Separator | None = None
        self._running: dict[str, list] = {}
        self._pinned_keys: set[str] = set()
        self._menu_open = False
        self._suppress_hide = False
        self._dragging = False
        self._zone_origins = {}
        self._zone_fx = Motion(self, "displace")
        self._appbar_registered = False
        self._appbar_sig = None
        self._appbar_busy = False
        self._dock_geometry = None
        self._dock_timer = QTimer(self)
        self._dock_timer.setSingleShot(True)
        self._dock_timer.timeout.connect(self.reposition)
        self._natural_height = 0

        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._maybe_collapse)

        self.backdrop = glass.Backdrop()
        self.destroyed.connect(self.backdrop.deleteLater)
        self._tab = MiniTab(self)
        self.destroyed.connect(self._tab.deleteLater)
        self._tab.zoneRequested.connect(self.show_zone)
        self._tab.set_edge(self._edge())
        self._tab.expandRequested.connect(self.show_bar)
        self.tip = MorphTip(self)
        self.preview = WindowShelf(self)
        self.island = Island(self)

        self._zoom_timer = FrameClock(self)
        self._zoom_timer.timeout.connect(self._step_zoom)
        self._last_zoom = 0.0
        self._min_timer = FrameClock(self)
        self._min_timer.timeout.connect(self._step_minimize)
        self._min_anims: list[dict] = []
        self.pipeline = None

        self.rebuild()

    # ------------------------------------------------------------------ #
    # 边缘与占边
    # ------------------------------------------------------------------ #
    def _edge(self) -> str:
        edge = (self.config.bar.edge or "bottom").lower()
        return edge if edge in EDGE_NORMALS else "bottom"

    def _docked(self) -> bool:
        return bool(self.config.bar.docked)

    def _horizontal(self) -> bool:
        """上下边横排，左右边优先使用窄栏。"""
        return self._edge() in ("top", "bottom")

    def _reserve(self) -> tuple[str, int]:
        """AppBar 要占的 (边, 厚度)。

        贴上下边：占一条横向带子，厚度 = 内容高度；
        贴左右边：占一条竖向带子，厚度 = 内容宽度（不是铺满屏高后的高度）。
        """
        if self._horizontal():
            return self._edge(), max(1, self._natural_height or self.height())
        natural = max(1, min(self._desired_width(), max(200, self._screen_geometry().width() - 8)))
        return self._edge(), natural

    # ------------------------------------------------------------------ #
    # 放大（dock 效果）
    # ------------------------------------------------------------------ #
    def _max_scale(self) -> float:
        opts = self.config.bar
        zoom = effect("zoom", opts)
        return min(2., 1. + (opts.magnify_scale - 1.) * zoom.intensity) if opts.magnify and zoom.enabled else 1.

    def _slot_height(self) -> int:
        """一格里给图标的最大高度（含上下留白）。放大多少，格子就预留多少。"""
        return IconButton.box_size(self.config.bar.icon_size, self._max_scale())

    def _icon_buttons(self) -> list:
        buttons = [b for block in self._blocks for b in block.buttons.values()]
        if self._running_block is not None:
            buttons += list(self._running_block.findChildren(IconButton))
        return buttons

    def _update_magnify(self, global_pos) -> None:
        light = effect("glass", self.config.bar)
        if self.config.bar.skin in ("fluent", "liquid") and light.enabled:
            pos = self.mapFromGlobal(global_pos)
            if self._light_fx["power"] < .01:
                self._light_fx.values.update(x=pos.x(), y=pos.y())
            self._light_fx.to("x", pos.x(), 116)
            self._light_fx.to("y", pos.y(), 116)
            self._light_fx.to("power", light.intensity, 135)
        if self._max_scale() <= 1.:
            return
        opts = self.config.bar
        spread = max(0, int(opts.magnify_spread))
        span = spread + 1.0
        local = self.mapFromGlobal(global_pos)
        x = local.x()
        started = False
        for button in self._icon_buttons():
            center = button.mapTo(self, QPoint(button.width() // 2, 0)).x()
            cell = max(1.0, float(button.width()))
            bounds = button.mapTo(self, QPoint())
            u = abs(x - center) / cell if bounds.y() <= local.y() <= bounds.y()+button.height() else span + 1
            if not button.isVisibleTo(self):
                u = span + 1
            if u <= span:
                # 余弦衰减：正下方最大，左右按邻距平滑衰减
                t = 0.5 * (1.0 + math.cos(math.pi * u / span))
                button.zoom_target = 1.0 + (self._max_scale() - 1.0) * t
            else:
                button.zoom_target = 1.0
            started = True
        if started and not self._zoom_timer.isActive():
            self._last_zoom = time.perf_counter()
            self._zoom_timer.begin(rate(self._screen()))

    def _reset_magnify(self) -> None:
        self._light_fx.to("power", 0., 165)
        any_changed = False
        for button in self._icon_buttons():
            if button.zoom_target != 1.0:
                any_changed = True
            button.zoom_target = 1.0
        if any_changed and not self._zoom_timer.isActive():
            self._last_zoom = time.perf_counter()
            self._zoom_timer.begin(rate(self._screen()))

    def _step_zoom(self) -> None:
        busy = False
        now = time.perf_counter()
        dt = clamp(now - self._last_zoom, .001, .1)
        self._last_zoom = now
        for button in self._icon_buttons():
            if button.step_zoom(dt):
                busy = True
        self._sync_label_alpha()
        if busy:
            self._zoom_timer.again()

    # -- 浮层标签 ----------------------------------------------------------
    def _zone_labels(self) -> list:
        labels = [block.label for block in self._blocks]
        if self._running_block is not None:
            labels.append(self._running_block.label)
        return labels

    def _sync_label_alpha(self) -> None:
        """放大到一定程度就把分区标签淡掉：图标「长高」时会经过标签那一行。

        按「每个分区自己的最大缩放」算，鼠标只影响附近那几块标签，
        其他分区的名字照常显示，不会整条栏一起闪。
        """
        if not getattr(self, "_label_overlay", False):
            return
        span = self._max_scale() - 1.0
        if span <= 0.001:
            return
        for block in self._blocks:
            peak = max((b.zoom for b in block.buttons.values()), default=1.0)
            block.label.set_dim(1.0 if peak <= 1.001 else max(0.0, min(1.0, 1.0 - (peak - 1.0) / span)))
        if self._running_block is not None:
            peak = max((b.zoom for b in self._icon_buttons() if self._running_block.isAncestorOf(b)), default=1.0)
            self._running_block.label.set_dim(1.0 if peak <= 1.001 else max(0.0, min(1.0, 1.0 - (peak - 1.0) / span)))

    def _place_labels(self) -> None:
        """重建/改尺寸后让浮层标签重新居中并按块宽裁一下。"""
        if not getattr(self, "_label_overlay", False):
            return
        for block in self._blocks:
            block._place_label()
        if self._running_block is not None:
            self._running_block._place_label()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._place_labels()
        self.sync_backdrop()

    def eventFilter(self, obj, event) -> bool:
        """按钮自己吃掉鼠标事件，父窗口收不到移动，只能靠过滤器转过来。

        开了 WA_Hover 的控件，悬停走的是 HoverMove 而不是 MouseMove，两个都要接。
        """
        etype = event.type()
        if etype == QEvent.ToolTip and obj.toolTip():
            if self.preview.isVisible() or (isinstance(obj, IconButton) and len(obj.windows) > 1
                                              and self.config.bar.preview_windows):
                return True
            self.tip.present(obj)
            return True
        if etype == QEvent.Enter and isinstance(obj, IconButton):
            self.preview.schedule(obj)
            for block in self._blocks + ([self._running_block] if self._running_block else []):
                block.focus_icon(obj if block.isAncestorOf(obj) else None)
            if self.tip.isVisible():
                self.tip.present(obj)
        elif etype in (QEvent.MouseButtonPress, QEvent.ContextMenu, QEvent.DragEnter):
            self.tip.clear()
            self.preview.dismiss()
        if etype in (QEvent.MouseMove, QEvent.HoverMove):
            if isinstance(obj, ZoneLabel):
                self._reset_magnify()
            else:
                self._update_magnify(event.globalPosition().toPoint())
        elif etype == QEvent.Leave:
            if isinstance(obj, IconButton):
                self.preview.leave_button(obj)
                for block in self._blocks + ([self._running_block] if self._running_block else []):
                    if block.hot is obj:
                        block.focus_icon(None)
            if self.tip.isVisible():
                self.tip.timeout.start(65)
        return super().eventFilter(obj, event)

    def mouseMoveEvent(self, event) -> None:
        self._update_magnify(event.globalPosition().toPoint())
        super().mouseMoveEvent(event)

    # ------------------------------------------------------------------ #
    # 构建
    # ------------------------------------------------------------------ #
    def _clear_rows(self) -> None:
        while self._lay.count():
            item = self._lay.takeAt(0)
            row = item.layout()
            if row is not None:
                while row.count():
                    child = row.takeAt(0)
                    widget = child.widget()
                    if widget is not None:
                        widget.setParent(None)
                        widget.deleteLater()
                row.deleteLater()
        self._rows = []

    def drag_started(self):
        self._dragging = True
        self.preview.dismiss()
        self._hide_timer.stop()
        self.tip.clear()
        self._reset_magnify()

    def drag_finished(self):
        self._dragging = False
        self.clear_zone_gap()
        for block in self._blocks:
            if block.insertion >= 0:
                block.clear_slot(True)
        if self._pending_running is not None:
            pending, self._pending_running = self._pending_running, None
            self.set_running(pending)
        if self.config.bar.auto_hide and not self._suppress_hide and not self._docked():
            self._hide_timer.start(self.config.bar.hide_delay_ms)

    def preview_zone_gap(self, target, after, mime):
        key = bytes(mime.data(MIME_ZONE)).decode("utf-8", "replace")
        if not self._zone_origins:
            self._zone_origins = {b: b.x() for b in self._blocks}
        dest = self._blocks.index(target) + int(after)
        for i, b in enumerate(self._blocks):
            offset = (-8 if i < dest else 8) if b.y() == target.y() and b.zone.id != key else 0
            self._zone_fx.to(b.zone.id, offset, 160, spring)
        self.motion_frame()

    def clear_zone_gap(self):
        self._zone_fx.reset()
        self._zone_fx.values.clear()
        for block, x in self._zone_origins.items():
            block.move(x, block.y())
        self._zone_origins.clear()

    def old_layout(self, kind):
        if (not self.isVisible() or QGuiApplication.platformName() == "offscreen" or
                not effect(kind, self.config.bar).enabled):
            return None
        self.clear_zone_gap()
        for block in self._blocks:
            block.clear_slot(True)
        return layout_parts(self)

    def rearrange(self, previous, kind):
        self._focus_zone = ""
        self.rebuild()
        self._lay.activate()
        self.island.rearrange(previous, kind)

    def _grid_limit(self, slot, block_height, group_count):
        """单个分区也可折行。侧边优先用能容纳全部图标的最窄栏。"""
        opts = self.config.bar
        gap = opts.icon_gap
        width = self._available_width() - 2 * self.MARGIN_LR
        columns = max(1, (width - 6 + gap) // (slot + gap))
        if not self._horizontal():
            counts = [max(1, len(z.apps)) if (self._focus_zone == z.id if self._focus_zone
                      else not z.collapsed) else 0 for z in self.config.zones]
            if group_count:
                counts.append(min(group_count, 6))
            limit = self._work_area().height() - self.MARGIN_TOP - self.MARGIN_BOTTOM - 24
            for cols in range(1, columns+1):
                overhead = self.ROW_SPACING * max(0, len(counts)-1)
                total = overhead + sum(30 if not n else block_height +
                                       ((n-1)//cols) * (slot + min(6, gap)) for n in counts)
                if total <= limit:
                    columns = cols
                    break
            width = min(width, max(112, columns * (slot + gap) - gap + 6))
        self._block_width = width
        self._columns = columns

    def _plan_rows(self, widgets: list, width_hint: dict) -> list[list]:
        """按可用宽度把控件贪心装行；装不下就换行，避免图标被裁掉。"""
        if not widgets:
            return [[]]
        avail = min(self._block_width, self._available_width() - self.MARGIN_LR*2)
        rows: list[list] = [[]]
        used = 0
        for widget in widgets:
            w = width_hint.get(id(widget), max(widget.minimumWidth(), widget.sizeHint().width()))
            if isinstance(widget, Separator):
                w = widget.width()
            if rows[-1] and used + w > avail:
                if isinstance(rows[-1][-1], Separator):
                    rows[-1][-1].setFixedWidth(0)
                rows.append([])
                used = 0
            if not rows[-1] and isinstance(widget, Separator):
                widget.setFixedWidth(0)
                w = 0
            rows[-1].append(widget)
            used += w
        return rows

    def rebuild(self) -> None:
        self.preview.dismiss()
        self.tip.clear()
        self.island.finish()
        timer = getattr(self, "_zoom_timer", None)
        if timer is not None and timer.isActive():
            timer.stop()   # 旧按钮马上要被删掉，别让动画再去碰它们
        self.clear_zone_gap()
        self._clear_rows()
        self._blocks = []
        self._running_block = None
        self._running_sep = None

        opts = self.config.bar
        icon_size = opts.icon_size
        show_labels = opts.show_labels
        max_scale = self._max_scale()
        slot = self._slot_height()

        # 放大时格子顶部本来就为「向上长高」预留了一块空隙；标签直接浮在这块空隙里，
        # 不再单独占一行，否则标签和图标之间会空出一大截。放大时标签淡出，互不遮挡。
        dead_space = slot - icon_size - IconButton.BOTTOM
        label_overlay = bool(show_labels and opts.magnify and dead_space >= self.LABEL_HEIGHT)
        block_height = slot if label_overlay else (self.LABEL_HEIGHT if show_labels else 0) + slot
        self._label_overlay = label_overlay

        self._pinned_keys = {
            app_match_key(app.path) for zone in self.config.zones for app in zone.apps
        }

        groups = self._running_groups()
        self._grid_limit(slot, block_height, len(groups))
        items: list = []
        for index, zone in enumerate(self.config.zones):
            if index:
                spacing = self.config.zones[index-1].spacing
                items.append(Separator(self.theme, block_height, width=spacing if spacing >= 0 else opts.zone_gap,
                                       line=not opts.zone_capsules))
            block = ZoneBlock(
                zone, self.icons, self.theme, icon_size, show_labels, self, max_scale,
                opts.label_style, label_overlay,
            )
            block.appClicked.connect(self.appActivated.emit)
            block.appContext.connect(self.appContextRequested.emit)
            block.addRequested.connect(self.zoneAddRequested.emit)
            block.dropped.connect(self.dropOnZone.emit)
            block.label.toggle.connect(self.toggleZone.emit)
            items.append(block)
            self._blocks.append(block)

        if groups:
            gap = self.config.zones[-1].spacing if self.config.zones else -1
            self._running_sep = Separator(self.theme, block_height, width=gap if gap >= 0 else opts.zone_gap,
                                          line=not opts.zone_capsules)
            items.append(self._running_sep)
            self._running_block = RunningBlock(
                opts.running_zone, self.icons, self.theme, icon_size, show_labels, groups, self,
                max_scale, label_overlay,
            )
            self._running_block.appClicked.connect(self.windowActivated.emit)
            self._running_block.windowContext.connect(self.windowContextRequested.emit)
            items.append(self._running_block)

        # 新建的控件先可见化，才量得到真实宽度（hidden 项会被布局忽略）
        for widget in items:
            widget.setVisible(True)
        self._lay.activate()

        rows = self._plan_rows(items, {})
        for row_items in rows:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            row.setAlignment(Qt.AlignCenter)
            for widget in row_items:
                row.addWidget(widget)
            self._lay.addLayout(row)
            self._rows.append(row)

        row_count = max(1, len(self._rows))
        height = (
            self.MARGIN_TOP
            + sum(max([block_height] + [w.sizeHint().height() for w in items]) for items in rows)
            + self.ROW_SPACING * (row_count - 1)
            + self.MARGIN_BOTTOM
        )
        self._natural_height = max(height, opts.height or 0)
        if self._docked() and not self._horizontal():
            # 贴左右边：竖直方向铺满整块屏高，图标组垂直居中（靠布局的 AlignCenter）
            geo = self._screen_geometry()
            self.setFixedHeight(max(self._natural_height, geo.height()))
        else:
            self.setFixedHeight(self._natural_height)
        self._place_labels()

        # 放大效果要知道鼠标在哪个图标上；按钮会吃掉鼠标事件，只能挂过滤器
        for block in self._blocks + ([self._running_block] if self._running_block else []):
            block.installEventFilter(self)
            for child in block.findChildren(QWidget):
                if child.toolTip() and not isinstance(child, IconButton):
                    child.installEventFilter(self)
        for button in self._icon_buttons():
            button.installEventFilter(self)
            button.wheelStep.connect(self.wheelStep.emit)

        self._tab.set_edge(self._edge())
        self.setWindowOpacity(opts.opacity)
        self.reposition()
        self.apply_running_state()
        self.update()

    def _running_groups(self) -> list:
        """把正在运行但没被固定的窗口按 exe 分组，喂给「运行中」分区。"""
        if not self.config.bar.show_running or not self.config.bar.running_zone:
            return []
        groups: dict[str, list] = {}
        for key, windows in self._running.items():
            if key in self._pinned_keys or not windows:
                continue
            groups[key] = windows

        result = []
        for key, windows in groups.items():
            first = windows[0]
            result.append(_WindowGroup(key=key, exe_path=first.exe, windows=windows))
        return result

    def apply_config(self, config: Config, theme: dict) -> None:
        self.config = config
        self._focus_zone = ""
        self.transition_theme(theme)
        if not config.bar.minimize_anim or not config.bar.motion_enabled:
            self.stop_minimize()
        self._tab._theme = self.theme
        self._tab.set_edge(self._edge())
        self._tab.update()
        self.sync_backdrop()
        self.rebuild()
        self.apply_dock()
        if not self._menu_open and not self._suppress_hide:
            self.apply_visibility()
        elif self._docked() or not self.config.bar.auto_hide:
            self.show_bar()

    def set_running(self, windows: list) -> None:
        """由主程序定时喂进来：当前所有可见窗口。"""
        if self._dragging:
            # QDrag.exec 自带事件循环。拖放结束前不替换它持有的源控件。
            self._pending_running = list(windows)
            return
        grouped: dict[str, list] = {}
        for window in windows:
            grouped.setdefault(window.key, []).append(window)

        before = [group.key for group in self._running_groups()[:6]]
        self._running = grouped
        after = [group.key for group in self._running_groups()[:6]]
        if set(before) != set(after):
            self._rebuild_running_only()
            if self._running_block and self.isVisible():
                for button in self._running_block.findChildren(IconButton):
                    if button.key not in before:
                        button.fx.to("appear", 1., 240, spring, start=.45, kind="appear")
        else:
            self.apply_running_state()

    def apply_running_state(self) -> None:
        show = self.config.bar.show_running
        for block in self._blocks:
            block.update_running(self._running, show)
        if self._running_block:
            self._running_block.update_running(self._running)
        self.set_foreground(self._foreground)
        if self.preview.isVisible():
            self.preview.resync(self._running.get(self.preview.key, []))
        for key, (_, prior) in list(self._launches.items()):
            if any(w.hwnd not in prior for w in self._running.get(key, [])):
                self._launches.pop(key, None)
        self._step_activity()

    def set_foreground(self, hwnd):
        self._foreground = hwnd
        for b in self._icon_buttons():
            b.set_foreground(hwnd)
            if b.foreground:
                self._alerts.pop(b.key, None)

    def launch_bounce(self, key):
        if effect("launch", self.config.bar).enabled:
            self._launches[key] = (time.monotonic(), {w.hwnd for w in self._running.get(key, [])})
            self._step_activity()

    def signal_attention(self, key):
        self._alerts[key] = time.monotonic()
        self._step_activity()

    def _step_activity(self):
        now = time.monotonic()
        launch, alert = effect("launch", self.config.bar), effect("attention", self.config.bar)
        self._launches = {key: entry for key, entry in self._launches.items()
                          if launch.enabled and now - entry[0] < 4.}
        self._alerts = {key: t for key, t in self._alerts.items() if now - t < 10. and key in self._running}
        for b in self._icon_buttons():
            lift = pulse = 0.
            if b.key in self._launches:
                phase = ((now - self._launches[b.key][0]) * launch.speed / .62) % 1
                wave = max(0., math.sin(min(1., phase * 1.31) * math.pi))
                lift = min(9., b._icon_size * .25) * launch.intensity * wave ** (1.65 + .8*launch.spring)
            if b.key in self._alerts and not b.foreground:
                t = (now - self._alerts[b.key]) * alert.speed
                pulse = .35 + .64 * alert.intensity * (.5 - .5 * math.cos(4.6 * t)) ** (.6 + .4*alert.spring)
            if (lift, pulse) != (b.lift, b.attention):
                b.lift, b.attention = lift, pulse
                b.update()
        if (self._launches or self._alerts) and self.isVisible():
            hz = min(120, rate(self._screen())) if self._launches else (45 if alert.enabled else 2)
            self._activity.begin(hz)
        else:
            self._activity.stop()

    def _rebuild_running_only(self) -> None:
        """「运行中」分区有增删时重建。

        折行之后行数可能变化（多一块可能就挤到第二行），增量插入容易和行分配打架，
        所以这里直接整体重建——重建本身只有几十毫秒，比状态错乱划算。
        """
        self.rebuild()

    # ------------------------------------------------------------------ #
    # 窗口缩小动效
    # ------------------------------------------------------------------ #
    def _button_rect_in_global(self, button) -> QRect:
        size = round(self.config.bar.icon_size * button.zoom)
        top = button.mapToGlobal(QPoint((button.width() - size) // 2,
                                        button.height() - IconButton.BOTTOM - size))
        return QRect(top.x(), top.y(), size, size)

    def _minimize_target(self, key: str):
        button = next((b for b in self._icon_buttons() if key and b.key == key), None)
        if self.isVisible() and self.config.bar.minimize_target and button:
            if button.isVisibleTo(self):
                return self._button_rect_in_global(button)
            block = next((b for b in self._blocks if b.isAncestorOf(button)), None)
            if block:
                radius = 12
                center = block.mapToGlobal(block.rect().center())
                return QRect(center.x()-radius, center.y()-radius, 2*radius, 2*radius)
        anchor = self if self.isVisible() else self._tab
        size = min(anchor.height(), self.config.bar.icon_size)
        target = QRect(0, 0, size, size)
        target.moveCenter(anchor.frameGeometry().center())
        return target

    def animate_minimize(self, key, src_rect, source_screen=None, hwnd=0, pid=0,
                         *, reverse=False, done=None) -> bool:
        source_screen = source_screen or self._screen()
        if (not motion_for_window(self.config.bar, reverse) or src_rect.isEmpty() or source_screen is None
                or not (self.isVisible() or self._tab.isVisible())
                or not source_screen.geometry().intersects(src_rect)):
            return False
        # 限制同时活动的预览数。同一窗口在动效途中被点击时从当前位置反向。
        initial = 0.
        for old in self._min_anims[:]:
            prev = old["overlay"]
            if hwnd and (prev.hwnd, prev.pid) == (hwnd, pid):
                if prev.reverse and reverse:
                    return True
                if prev.reverse != reverse:
                    initial = 1. - prev.t if reverse else prev.t
                    self._finish_minimize(old, False)
        if len(self._min_anims) >= 2:
            self._finish_minimize(self._min_anims[0])
        target = self._minimize_target(key)
        relay = self.pipeline.relay if self.pipeline and self.config.bar.renderer == "auto" else None
        overlay = GenieOverlay(src_rect, target, self._edge(), self.theme, source_screen, self._screen(),
                               hwnd, pid, relay=relay, options=self.config.bar, reverse=reverse)
        duration = overlay.fx.ms(self.config.bar.minimize_ms) / 1000.
        if initial:
            overlay.progress(initial)
        self._min_anims.append({
            "overlay": overlay, "src": QRect(src_rect), "dst": target, "done": done,
            "duration": duration, "start": time.perf_counter() - duration * initial,
        })
        if not self._min_timer.isActive():
            self._min_timer.begin(overlay.hz)
        return True

    def _finish_minimize(self, anim, complete=True):
        self._min_anims.remove(anim)
        anim["overlay"].dispose()
        if complete and anim.get("done"):
            anim["done"]()

    def _step_minimize(self) -> None:
        for anim in self._min_anims[:]:
            t = (time.perf_counter() - anim["start"]) / anim["duration"]
            if t < 1:
                anim["overlay"].progress(t)
            else:
                self._finish_minimize(anim)
        if self._min_anims:
            self._min_timer.period = 1 / max(a["overlay"].hz for a in self._min_anims)
            self._min_timer.again()

    def stop_minimize(self):
        self._min_timer.stop()
        for anim in self._min_anims[:]:
            self._finish_minimize(anim)

    def closeEvent(self, event):
        self._pending_running = None
        self._activity.stop()
        self.preview.dismiss()
        self.stop_minimize()
        self._zoom_timer.stop()
        self.tip.clear()
        self.island.finish()
        self._hide_timer.stop()
        self._dock_timer.stop()
        self.release_appbar()
        self._tab.close()
        self._light_fx.reset()
        self._skin_fx.reset()
        self.backdrop.close()
        super().closeEvent(event)

    # ------------------------------------------------------------------ #
    # 绘制
    # ------------------------------------------------------------------ #
    def _radius(self) -> float:
        """圆角：配置 0 = 自动，按栏高比例算，矮栏不显方、高栏不显扁。"""
        configured = max(0, int(self.config.bar.radius))
        auto = self.height() * 0.28
        if configured <= 0:
            return auto
        return min(float(configured), self.height() / 2.0)

    def transition_theme(self, target):
        if self.theme == target and not self._skin_fx.tracks:
            return
        self._before, self._after = dict(self.theme), dict(target)
        self.theme.update(name=target["name"], skin=target.get("skin", "fluent"))
        self._skin_fx.to("palette", 1., 245, start=0.)
        self.motion_frame()
        self.sync_backdrop()

    def motion_frame(self):
        for block, x in self._zone_origins.items():
            block.move(round(x + self._zone_fx[block.zone.id]), block.y())
        if self._after is not None:
            t = clamp(self._skin_fx["palette"])
            self.theme.update(theme_mod.mix(self._before, self._after, t) if t < 1 else self._after)
            if t >= 1:
                self._before = self._after = None
            self._tab.update()
            for widget in self.findChildren(QWidget):
                if widget.isVisible():
                    widget.update()
        self.update()

    def sync_backdrop(self):
        if hasattr(self, "island"):
            self.backdrop.sync(self)

    def moveEvent(self, event):
        super().moveEvent(event)
        self.sync_backdrop()

    def showEvent(self, event):
        super().showEvent(event)
        self.sync_backdrop()

    def hideEvent(self, event):
        if hasattr(self, "preview"):
            self.preview.dismiss()
        if hasattr(self, "backdrop"):
            self.backdrop.hide()
        super().hideEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        rect = QRectF(self.rect()).adjusted(.5, .5, -.5, -.5)
        fx = self._light_fx
        glass.shell(p, rect, 0. if self._docked() else self._radius(), self.theme,
                    light=QPoint(round(fx["x"]), round(fx["y"])), power=fx["power"],
                    material=self.backdrop.isVisible())
        p.end()

    # ------------------------------------------------------------------ #
    # 位置
    # ------------------------------------------------------------------ #
    def _screen_geometry(self):
        screen = self._screen()
        return screen.geometry() if screen is not None else self.geometry()

    def _work_area(self):
        screen = self._screen()
        return screen.availableGeometry() if screen is not None else self.geometry()

    def _screen(self):
        """优先用指定屏幕；找不到就回退主屏。"""
        if self._screen_hint is not None:
            screens = QGuiApplication.screens()
            if 0 <= self._screen_hint < len(screens):
                return screens[self._screen_hint]
        return QGuiApplication.primaryScreen()

    def _available_width(self) -> int:
        area = self._work_area()
        return max(160, area.width() - 26)

    def _desired_width(self) -> int:
        """按布局真实需要算宽度。

        注意不能直接读 self.sizeHint()：一旦调用过 setFixedWidth，sizeHint 会被钳住，
        之后新增分区就再也长不开了（会互相叠在一起）。

        另外不能只信 totalSizeHint()：Qt 的布局会把 hidden 子项整个排除在尺寸之外。
        删掉一个程序后重建时，新控件要等下一轮事件循环才真正显示，那一刻量出来
        只剩左右边距（24px），窗口就被 setFixedWidth 裁成一根细条——所有图标都没了。
        所以下面逐项累加一遍做兜底，两个值取大。
        """
        margins = self._lay.contentsMargins()
        widest = 0
        for row in self._rows:
            row.activate()
            hint = row.totalSizeHint().width()
            manual = 0
            counted = 0
            for index in range(row.count()):
                widget = row.itemAt(index).widget()
                if widget is None:
                    continue
                if counted:
                    manual += max(0, row.spacing())
                width = max(widget.sizeHint().width(), widget.minimumWidth())
                manual += max(0, min(width, widget.maximumWidth()))
                counted += 1
            widest = max(widest, hint, manual)
        return widest + margins.left() + margins.right()

    def _floating_rect(self, area, width: int) -> tuple[int, int]:
        """悬浮模式下按 edge + align 算出窗口左上角。"""
        edge = self._edge()
        gap = self.config.bar.gap
        align = (self.config.bar.align or "center").lower()
        if edge == "top":
            y = area.y() + gap
        elif edge == "left":
            x = area.x() + gap
        elif edge == "right":
            x = area.right() - width - gap
        else:
            y = area.y() + area.height() - self.height() - gap

        if edge in ("top", "bottom"):
            if align == "left":
                x = area.x() + 12
            elif align == "right":
                x = area.right() - width - 12
            else:
                x = area.x() + (area.width() - width) // 2
        else:
            if align in ("top", "left"):
                y = area.y() + 12
            elif align in ("bottom", "right"):
                y = area.y() + area.height() - self.height() - 12
            else:
                y = area.y() + (area.height() - self.height()) // 2
        x = max(area.left(), min(x, area.right() - width + 1))
        y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        return x, y

    def reposition(self) -> None:
        if self._docked():
            self._reposition_docked()
            return

        area = self._work_area()
        width = min(self._desired_width(), self._available_width())
        self.setFixedWidth(width)
        x, y = self._floating_rect(area, width)
        self.move(x, y)
        self._place_tab(area)

    def _place_tab(self, area) -> None:
        """小标签贴在栏收起的那条边上。"""
        edge = self._edge()
        gap = self.config.bar.gap
        align = (self.config.bar.align or "center").lower()
        if edge == "top":
            tx = area.x() + (area.width() - self._tab.width()) // 2
            ty = area.y() + max(0, gap - 2)
        elif edge == "left":
            tx = area.x() + max(0, gap - 2)
            ty = area.y() + (area.height() - self._tab.height()) // 2
        elif edge == "right":
            tx = area.right() - self._tab.width() - max(0, gap - 2)
            ty = area.y() + (area.height() - self._tab.height()) // 2
        else:
            if align == "left":
                tx = area.x() + 12
            elif align == "right":
                tx = area.right() - self._tab.width() - 12
            else:
                tx = area.x() + (area.width() - self._tab.width()) // 2
            ty = area.y() + area.height() - self._tab.height() - max(0, gap - 2)
        if align in ("left", "right"):
            if edge in ("left", "right"):
                ty = (area.top() + 12 if align == "left" else area.bottom() - self._tab.height() - 11)
            else:
                tx = (area.left() + 12 if align == "left" else area.right() - self._tab.width() - 11)
        self._tab.move(int(tx), int(ty))

    def _reposition_docked(self) -> None:
        if self._appbar_busy:
            return
        self._appbar_busy = True
        try:
            screen = self._screen()
            if screen is None:
                return
            edge, extent = self._reserve()
            bounds = displays.native_bounds(screen)
            thickness = round(extent * displays.scale(screen))
            signature = (edge, bounds, thickness)
            if signature != self._appbar_sig:
                self.release_appbar()
                self._appbar_sig = signature
            hwnd = int(self.winId())
            if not self._appbar_registered:
                self._appbar_registered = winapi.appbar_register(hwnd, WM_APPBAR_CALLBACK)
            if self._appbar_registered:
                native = winapi.appbar_reserve(hwnd, edge, thickness, bounds)
                result = displays.logical_rect(native, screen)
                if not result.isEmpty() and screen.geometry().intersects(result):
                    self._dock_geometry = result
                    self._restore_docked_window()
                    return
            self._dock_geometry = None
            self._place_docked_fallback(screen.geometry())
        finally:
            self._appbar_busy = False

    def _place_docked_fallback(self, geo) -> None:
        """AppBar 没占上时的兜底：贴着目标边，横向/纵向铺满那块屏。"""
        edge = self._edge()
        if edge in ("top", "bottom"):
            self.setFixedWidth(geo.width())
            y = geo.y() if edge == "top" else geo.y() + geo.height() - self.height()
            self.move(geo.x(), y)
        else:
            # 左右边：竖直方向铺满整块屏高，栏宽保持自然宽度
            self.setFixedWidth(min(self._desired_width(), geo.width()))
            self.setFixedHeight(geo.height())
            x = geo.x() if edge == "left" else geo.x() + geo.width() - self.width()
            self.move(x, geo.y())

    def _restore_docked_window(self) -> None:
        rect = self._dock_geometry
        if self._docked() and rect is not None and self.geometry() != rect:
            self.setFixedSize(rect.size())
            self.move(rect.topLeft())

    def apply_dock(self):
        if not self._docked():
            self.release_appbar()
        self.reposition()

    def release_appbar(self):
        self._dock_timer.stop()
        self._dock_geometry = None
        self._appbar_sig = None
        if self._appbar_registered:
            self._appbar_registered = False
            winapi.appbar_remove(int(self.winId()))

    def nativeEvent(self, event_type, message):
        try:
            msg = wt.MSG.from_address(int(message))
            if self.shell_message and msg.message == self.shell_message:
                self.desktopEvent.emit(int(msg.wParam), int(msg.lParam))
            if msg.message == WM_APPBAR_CALLBACK:
                if msg.wParam == ABN_POSCHANGED and self._appbar_registered and not self._appbar_busy:
                    self._dock_timer.start(60)
                return True, 0
            # 占边锁定时，系统在窗口显示/改尺寸后会发 WM_WINDOWPOSCHANGING；
            # 不拦的话，它会按 AppBar 申请到的矩形把窗口拽回原点（top/left 边看不出来，
            # 但 right/bottom 边会「跑偏」到左上，看起来像没贴边）。
            if self._appbar_registered and not self._appbar_busy and msg.message == 0x0046:  # WM_WINDOWPOSCHANGING
                from PySide6.QtCore import QTimer

                QTimer.singleShot(0, self._restore_docked_window)
        except Exception:
            pass
        return super().nativeEvent(event_type, message)

    # ------------------------------------------------------------------ #
    # 显示 / 收起
    # ------------------------------------------------------------------ #
    def avoid(self, active):
        if self._avoiding == active:
            return
        self._avoiding = active
        if active:
            self._return_to = "bar" if self.isVisible() else "tab" if self._tab.isVisible() else "hidden"
            self._hide_timer.stop()
            self.tip.clear()
            self.island.finish()
            for anim in self._min_anims[:]:
                self._finish_minimize(anim, complete=False)
            self._tab.hide()
            self.hide()
        elif self._return_to == "bar" or self._docked():
            self.show_bar(zone_id=self._focus_zone)
            if self.config.bar.auto_hide and not self._docked():
                self._hide_timer.start(self.config.bar.hide_delay_ms)
        elif self._return_to == "tab":
            self.hide_bar()

    def show_zone(self, zone_id):
        if self.config.find_zone(zone_id):
            self.show_bar(zone_id=zone_id)

    def show_bar(self, manual=False, *, zone_id="") -> None:
        if self._avoiding:
            self._return_to = "bar"
            return
        if self._focus_zone != zone_id:
            self._focus_zone = zone_id
            self.rebuild()
        opening = not self.isVisible() and self._tab.isVisible()
        self._hide_timer.stop()
        self.reposition()
        self.show()
        self.raise_()
        self._tab.hide()
        self._step_activity()
        if opening:
            self.island.play(True, manual)
            if self.config.bar.auto_hide and not self._suppress_hide:
                self._hide_timer.start(max(300, self.config.bar.hide_delay_ms))

    def hide_bar(self, keep_tab: bool = True, manual=False) -> None:
        if self._docked():
            keep_tab = False
        if self._avoiding:
            self._return_to = "tab" if keep_tab else "hidden"
            return
        closing = self.isVisible() and keep_tab
        self.tip.clear()
        self._hide_timer.stop()
        if not keep_tab:
            self.island.finish()
            self._tab.hide()
        self.hide()
        if keep_tab:
            self.reposition()
            self._tab.show()
            self._tab.raise_()
            if closing:
                self.island.play(False, manual)

    def set_auto_hide(self, enabled: bool) -> None:
        self.config.bar.auto_hide = enabled
        self.autoHideChanged.emit(enabled)
        if enabled:
            self.hide_bar()
        else:
            self.show_bar()

    def set_dock(self, mode: str) -> None:
        """兼容旧接口：'bottom' = 锁住底边，'floating' = 悬浮。"""
        self.set_edge_lock(mode == "bottom")

    def set_edge(self, edge: str) -> None:
        if edge not in EDGE_NORMALS:
            edge = "bottom"
        self.edgeChanged.emit(edge)
        self.show_bar()

    def set_edge_lock(self, enabled: bool) -> None:
        self.edgeLockChanged.emit(bool(enabled))

    def apply_visibility(self) -> None:
        if self.config.bar.auto_hide and not self._docked():
            self.hide_bar()
        else:
            self.show_bar()

    # ------------------------------------------------------------------ #
    # 自动隐藏
    # ------------------------------------------------------------------ #
    def _maybe_collapse(self) -> None:
        if self._menu_open or self._suppress_hide or self._dragging or self.preview.isVisible():
            return
        if self._docked():
            return
        if self.config.bar.auto_hide and not self.underMouse():
            self.hide_bar()

    def enterEvent(self, event) -> None:
        self._hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self.tip.dismiss()
        self._reset_magnify()
        if self.config.bar.auto_hide and not self._docked():
            self._hide_timer.start(max(200, self.config.bar.hide_delay_ms))
        super().leaveEvent(event)

    def suspend_hide(self, suspended: bool) -> None:
        """弹窗/菜单打开时别把栏收起来。"""
        self._suppress_hide = suspended
        if suspended:
            self._hide_timer.stop()
        elif self.isVisible() and self.config.bar.auto_hide and not self._docked():
            self._hide_timer.start(max(200, self.config.bar.hide_delay_ms))

    # ------------------------------------------------------------------ #
    # 右键菜单
    # ------------------------------------------------------------------ #
    def add_profile_menu(self, menu):
        submenu = menu.addMenu(tr("工作模式"))
        for i, profile in enumerate(self.config.layouts()):
            hint = f"    Ctrl+Alt+{i+1}" if i in self.mode_hotkeys else ""
            action = submenu.addAction(profile.name.replace("&", "&&") + hint)
            action.setCheckable(True)
            action.setChecked(i == self.config.active_index)
            action.triggered.connect(lambda _checked=False, idx=i: self.switchProfile.emit(idx))
        submenu.addSeparator()
        submenu.addAction(tr("管理模式与备份…"), lambda: self.settingsTab.emit(3))
        return submenu

    def contextMenuEvent(self, event) -> None:
        menu = DynamicMenu(self)
        menu.setStyleSheet(_menu_qss(self.theme))
        menu.addAction(tr("编辑分区…"), lambda: self.editRequested.emit(""))
        menu.addAction(tr("外观设置…"), lambda: self.lookRequested.emit())
        menu.addAction(tr("动效设置…"), lambda: self.settingsTab.emit(2))
        self.add_profile_menu(menu)
        zones = menu.addMenu(tr("展开或折叠分区"))
        for zone in self.config.zones:
            action = zones.addAction(zone.name)
            action.setCheckable(True)
            action.setChecked(not zone.collapsed)
            action.triggered.connect(lambda _checked=False, zid=zone.id: self.toggleZone.emit(zid))
        menu.addAction(tr("重新加载配置"), self.reloadRequested.emit)
        menu.addSeparator()

        edge_menu = menu.addMenu(tr("贴合屏幕边缘"))
        current_edge = self._edge()
        for value, label in (("bottom", tr("底边")), ("top", tr("顶边")), ("left", tr("左边缘")), ("right", tr("右边缘"))):
            action = edge_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(value == current_edge)
            action.triggered.connect(lambda _c=False, v=value: self.set_edge(v))

        docked = self._docked()
        lock_action = menu.addAction(tr("锁定边缘并自动隐藏系统任务栏"))
        lock_action.setCheckable(True)
        lock_action.setChecked(docked)
        lock_action.toggled.connect(self.set_edge_lock)

        hide_action = menu.addAction(tr("隐藏系统任务栏（自动隐藏）"))
        hide_action.setCheckable(True)
        hide_action.setChecked(self.config.bar.hide_taskbar)
        hide_action.setEnabled(docked)
        hide_action.toggled.connect(self.hideTaskbarChanged.emit)

        auto = menu.addAction(tr("自动收起（鼠标离开后缩为小标签）"))
        auto.setCheckable(True)
        auto.setChecked(self.config.bar.auto_hide)
        auto.setEnabled(not docked)
        auto.toggled.connect(self.set_auto_hide)

        menu.addSeparator()
        anim = menu.addAction(tr("窗口缩入分区栏动效"))
        anim.setCheckable(True)
        anim.setChecked(self.config.bar.minimize_anim)
        anim.toggled.connect(self._set_minimize_anim)

        menu.addSeparator()
        menu.addAction(tr("退出分区栏"), self.quitRequested.emit)

        self._menu_open = True
        self._hide_timer.stop()
        try:
            menu.exec(event.globalPos())
        finally:
            menu.deleteLater()
            self._menu_open = False
            if self.config.bar.auto_hide and not self._docked():
                self._hide_timer.start(max(200, self.config.bar.hide_delay_ms))

    def _set_minimize_anim(self, enabled: bool) -> None:
        self.config.bar.minimize_anim = bool(enabled)
        self.minimizeAnimChanged.emit(bool(enabled))


class _WindowGroup:
    __slots__ = ("key", "exe_path", "windows")

    def __init__(self, key: str, exe_path: str, windows: list) -> None:
        self.key = key
        self.exe_path = exe_path
        self.windows = windows


def _menu_qss(theme: dict) -> str:
    return f"""
    QMenu {{
        background: {theme['soft']};
        color: {theme['fg']};
        border: 1px solid {theme['border']};
        border-radius: 10px;
        padding: 6px;
        font-family: "{theme['font']}";
        font-size: 12px;
    }}
    QMenu::item {{
        padding: 7px 22px 7px 14px;
        border-radius: 6px;
    }}
    QMenu::item:selected {{
        background: {theme['hover']};
    }}
    QMenu::item:disabled {{
        color: {theme['muted']};
    }}
    QMenu::separator {{
        height: 1px;
        background: {theme['sep']};
        margin: 5px 8px;
    }}
    QMenu::indicator {{
        width: 14px;
        height: 14px;
    }}
    """
