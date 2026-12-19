"""程序入口：单实例、托盘、配置热加载、运行窗口同步、右键菜单。

运行： python run.py   （或 python -m app.main）
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import time

from PySide6.QtCore import QFileSystemWatcher, QObject, QPoint, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QSystemTrayIcon

from .i18n import install_qt, tr
from . import __version__
from . import config as config_mod
from . import displays, importer, startup as startup_mod, theme as theme_mod, winapi, windows
from .bar import ZoneBar, _menu_qss
from .editor import EditorDialog
from .icons import IconProvider
from .panels import DynamicMenu
from .motion import spring
from . import effects, profiles, search
from .genie import PreviewPipeline
from .recovery import Recovery
from .search import HotkeyFilter, SearchDialog, register_search_hotkey, unregister_search_hotkey
from .widgets import MIME_APP, MIME_WINDOW, MIME_ZONE, app_match_key, locked

SERVER_NAME = "TaskbarZones.Bar.v1"
SUPPORTED_SUFFIX = (".exe", ".lnk", ".url", ".bat", ".cmd")
POLL_NORMAL_MS = 1500
POLL_FAST_MS = 400


class Controller(QObject):
    minimizeStarted = Signal(object)

    def __init__(self, app: QApplication, *, desktop=True, discover=False) -> None:
        super().__init__()
        self.app = app
        self.path = config_mod.CONFIG_PATH
        self._primary_config = False
        self._fresh_start = False
        self._boot_mtime = self._mtime()
        self.cfg = self._load_or_seed()
        self.desktop = desktop and app.platformName() == "windows"
        self._editing = self._pending_displays = False
        self._mode_hotkeys = set()
        self._mode_count = 0
        self._wheel_state = {}
        self._foreground = self._fullscreen = 0
        self.shell = winapi.ShellEvents()
        self._watch_state = QTimer(self)
        self._watch_state.setInterval(300)
        self._watch_state.timeout.connect(self._desktop_tick)
        self._shell_refresh = QTimer(self, singleShot=True)
        self._shell_refresh.timeout.connect(self.refresh_windows)
        self._discover = discover
        self._initialize_config(self.cfg, startup=True)
        effects.use(self.cfg.bar)
        self.pipeline = PreviewPipeline()
        self._last_rects = {}
        self.theme = theme_mod.get_theme(self.cfg.bar.theme, self.cfg.bar.skin)
        self.icons = IconProvider()
        self._windows_by_key: dict[str, list] = {}
        self._win_sig: tuple = ()
        self._minimize_hook = 0
        self._last_windows = {}
        self._minimize_started = {}
        self.minimizeStarted.connect(self._on_system_minimize, Qt.QueuedConnection)
        self._taskbar = winapi.TaskbarAutoHide(Recovery(self.path) if self.desktop else None)
        self._closed = False

        # 多屏：一条栏对应一块屏幕；bars[0] 是主栏（菜单、编辑器都挂在它上面）
        self.bars: list[ZoneBar] = []
        self._screen_targets: list = []
        self._build_bars()

        self._apply_tooltip_style()
        self.app.styleHints().colorSchemeChanged.connect(self._color_scheme_changed)

        self._build_tray()
        self._watch_config()
        self._display_timer = QTimer(self)
        self._display_timer.setSingleShot(True)
        self._display_timer.timeout.connect(self._rebuild_displays)
        for signal in (app.screenAdded, app.screenRemoved, app.primaryScreenChanged):
            signal.connect(self._schedule_displays)
        for screen in app.screens():
            self._watch_screen(screen)
        app.screenAdded.connect(self._watch_screen)

        # 搜索热键
        self._search: SearchDialog | None = None
        self._hotkey_ok = False
        self._hotkey_filter = HotkeyFilter(self._on_hotkey)
        app.installNativeEventFilter(self._hotkey_filter)
        self._sync_hotkey()

        # 运行窗口轮询：平时 1.5s 一次，刚启动/刚切换后临时加密到 0.4s
        self._win_timer = QTimer(self)
        self._win_timer.setInterval(POLL_NORMAL_MS)
        self._win_timer.timeout.connect(self.refresh_windows)
        self._win_timer.start()
        self._poll_restore = QTimer(self)
        self._poll_restore.setSingleShot(True)
        self._poll_restore.timeout.connect(lambda: self._win_timer.setInterval(self._normal_interval))

        self.app.aboutToQuit.connect(self._cleanup)
        self._sync_minimize_hook()
        self._sync_taskbar()
        QTimer.singleShot(0, self.refresh_windows)
        if self.desktop:
            self._watch_state.start()
            self._desktop_tick()

    def _initialize_config(self, cfg, *, startup=False):
        seed = not cfg.profiles_seeded and not cfg.profiles
        uid = cfg.bar.screen_uid
        if seed:
            profiles.initialize(cfg, profiles.discover() if self._discover else ())
        displays.remember(cfg.bar, self.app.screens())
        # 仅在正式启动且主文件未被外部改动时迁移一次。损坏文件/备份留给用户确认。
        if (startup and (self._fresh_start or (self._primary_config and self.desktop and self._discover
                and (seed or uid != cfg.bar.screen_uid))) and self._mtime() == self._boot_mtime):
            try:
                config_mod.save(cfg, self.path)
            except OSError as exc:
                QMessageBox.warning(None, tr("配置暂未写入"), str(exc))

    def _rebuild_displays(self):
        if self._closed:
            return
        if self._editing or self.app.activeModalWidget() or any(b._dragging for b in self.bars):
            self._pending_displays = True
            return
        self._pending_displays = False
        for bar in self.bars:
            bar.stop_minimize()
        self.pipeline.close()
        self.pipeline.fault = ""
        self._build_bars()
        self._sync_minimize_hook()
        self._desktop_tick()

    def _desktop_tick(self):
        if not self.desktop or self._closed:
            return
        self._taskbar.observe()
        foreground = int(windows.user32.GetForegroundWindow() or 0)
        changed = foreground != self._foreground
        self._foreground = foreground
        frame = windows.fullscreen_client(foreground) if self.cfg.bar.avoid_fullscreen else None
        for bar in self.bars:
            if changed or foreground != bar._foreground:
                bar.set_foreground(foreground)
            screen = bar._screen()
            covered = displays.covered(screen, frame)
            previous = getattr(bar, "_cover_hwnd", 0)
            # 用户在另一屏操作时，原屏仍然全屏播放就继续避让。
            if (not covered and previous and previous != foreground and self.cfg.bar.avoid_fullscreen
                    and displays.covered(screen, windows.fullscreen_client(previous))):
                active, _ = displays.locate(windows.window_rect(foreground), self.app.screens())
                if active is not screen:
                    covered = True
                else:
                    previous = 0
            bar._cover_hwnd = (foreground if displays.covered(screen, frame) else previous) if covered else 0
            bar.avoid(covered)
            if bar.preview.isVisible():
                bar.preview.review_sources()
        if (self._pending_displays and not self._editing and not self.app.activeModalWidget()
                and not any(b._dragging for b in self.bars)):
            self._pending_displays = False
            self._schedule_displays()

    def _shell_event(self, code, hwnd):
        if self._closed or not hwnd:
            return
        if code == 0x8006:  # HSHELL_FLASH
            window = self._last_windows.get(hwnd)
            if window:
                for bar in self.bars:
                    bar.signal_attention(window.key)
        if code in (4, 0x8004, 16):
            self._desktop_tick()
        if code in (1, 2, 4, 0x8004) and not self._shell_refresh.isActive():
            self._shell_refresh.start(65)

    def _color_scheme_changed(self, *_args):
        if self._closed or self.cfg.bar.theme != "system":
            return
        self.theme = theme_mod.get_theme("system", self.cfg.bar.skin)
        for bar in self.bars:
            opts = bar.config.bar
            if opts.theme == "system":
                bar.transition_theme(theme_mod.get_theme(opts.theme, opts.skin))
        self._apply_tooltip_style()
        self.tray.contextMenu().setStyleSheet(_menu_qss(self.theme))

    def _watch_screen(self, screen):
        screen.geometryChanged.connect(self._schedule_displays)
        screen.logicalDotsPerInchChanged.connect(self._schedule_displays)

    def _schedule_displays(self, *_args):
        if not self._closed:
            self._display_timer.start(200)

    # -- 窗口缩小事件 ------------------------------------------------------
    def _uninstall_minimize_hook(self) -> None:
        if self._minimize_hook:
            winapi.clear_minimize_hook()
            self._minimize_hook = 0
        self._minimize_started.clear()

    def _sync_minimize_hook(self) -> None:
        opts = self.cfg.bar
        minimize = effects.motion_for_window(opts)
        pipeline_on = opts.renderer == "auto" and (minimize or effects.motion_for_window(opts, True))
        for bar in self.bars:
            for anim in bar._min_anims[:]:
                overlay = anim["overlay"]
                if not effects.motion_for_window(opts, overlay.reverse) or (
                        not pipeline_on and overlay.gpu is not None):
                    bar._finish_minimize(anim)
        self.pipeline.set_enabled(pipeline_on)
        if pipeline_on:
            QTimer.singleShot(0, self.pipeline.warm)
        if not minimize:
            self._uninstall_minimize_hook()
        elif not self._minimize_hook:
            try:
                self._minimize_hook = winapi.set_minimize_hook(self.minimizeStarted.emit)
            except OSError:
                self._minimize_hook = 0
        self._normal_interval = (POLL_FAST_MS if minimize
                                 and not self._minimize_hook else POLL_NORMAL_MS)
        if not self._poll_restore.isActive():
            self._win_timer.setInterval(self._normal_interval)

    def _on_system_minimize(self, hwnd: int) -> None:
        if self._closed or not effects.motion_for_window(self.cfg.bar):
            return
        info = windows.window_info(hwnd)
        if info is None:
            return
        self._start_minimize(info)
        self._kick_poll()

    def _start_minimize(self, window) -> None:
        """事件优先，轮询兜底。两条路径共享去重记录和上次可见的位置。"""
        previous = self._last_windows.get(window.hwnd)
        recent = self._minimize_started.get(window.hwnd)
        now = time.monotonic()
        if recent and recent[0] == window.pid and now - recent[1] < 1.5:
            return
        rect = window.rect
        screens = QGuiApplication.screens()
        if window.minimized or displays.locate(rect, screens)[0] is None:
            if previous and previous.pid == window.pid and not previous.minimized:
                rect = previous.rect
            else:
                rect = windows.normal_rect(window.hwnd) or rect
        if self._play_minimize(window, rect):
            self._last_rects[window.hwnd] = window.pid, rect
            self._minimize_started[window.hwnd] = (window.pid, now)

    # ------------------------------------------------------------------ #
    # 多屏
    # ------------------------------------------------------------------ #
    @staticmethod
    def _targets_for(cfg: config_mod.Config, cfg_bar=None) -> list:
        """返回要建栏的屏幕序号列表；None 表示「主屏」。

        cfg_bar 可单独传入，方便判断「新配置会不会改目标屏」。
        """
        bar = cfg_bar if cfg_bar is not None else cfg.bar
        screens = QGuiApplication.screens()
        if not screens:
            return [None]
        if bar.all_screens:
            return list(range(len(screens))) if len(screens) > 1 else [None]
        return [displays.selection(bar, screens)]

    def _build_bars(self) -> None:
        if getattr(self, "_search", None) is not None:
            self._search.close()
            self._search = None
        self.shell.close()
        self._screen_targets = self._targets_for(self.cfg)
        for bar in self.bars:
            bar.release_appbar()
            bar.close()
            bar.deleteLater()
        self.bars = []
        for target in self._screen_targets:
            bar = ZoneBar(self.cfg, self.icons, self.theme, target)
            bar.pipeline = self.pipeline
            bar.mode_hotkeys = self._mode_hotkeys
            self._wire_bar(bar)
            self.bars.append(bar)
        self.bar = self.bars[0]
        if self.desktop:
            self.shell.bind(int(self.bar.winId()))
            self.bar.shell_message = self.shell.message
            self.bar.desktopEvent.connect(self._shell_event, Qt.QueuedConnection)
        for bar in self.bars:
            bar.apply_dock()
            bar.apply_visibility()
        if self._windows_by_key:
            for bar in self.bars:
                bar.set_running([w for group in self._windows_by_key.values() for w in group])

    # ------------------------------------------------------------------ #
    # 配置
    # ------------------------------------------------------------------ #
    def _load_or_seed(self) -> config_mod.Config:
        exists = os.path.exists(self.path)
        backup = self.path + ".bak"
        for file in (self.path, backup):
            if not os.path.exists(file):
                continue
            try:
                cfg = config_mod.load(file)
            except RuntimeError:
                continue
            if cfg.zones:
                self._primary_config = file == self.path
                if file == backup:
                    QMessageBox.warning(None, tr("配置恢复"), tr("已从备份读取分区。原文件保持不变，保存后才写回。"))
                return cfg
        cfg = importer.seed_config()
        if exists or os.path.exists(backup):
            QMessageBox.warning(None, tr("配置读取失败"), tr("暂时使用默认分区。原文件和备份保持不变。"))
        else:
            self._fresh_start = True
        return cfg

    def _persist(self) -> None:
        try:
            config_mod.save(self.cfg, self.path)
        except OSError as exc:
            QMessageBox.warning(None, tr("保存失败"), str(exc))
        self._last_mtime = self._mtime()

    def _prepare_config(self, cfg):
        if cfg.bar.docked and not self.cfg.bar.docked:
            cfg.bar.hide_taskbar = True
            cfg.bar.auto_hide = False
        elif not cfg.bar.docked:
            cfg.bar.hide_taskbar = False

    def _save_editor(self, cfg):
        if cfg.bar.docked:
            cfg.bar.auto_hide = False
        else:
            cfg.bar.hide_taskbar = False
        self._initialize_config(cfg)
        try:
            config_mod.save(cfg, self.path)
        except OSError as exc:
            QMessageBox.warning(None, tr("保存失败"), str(exc))
            return False
        self._last_mtime = self._mtime()
        return True

    def apply_config(self, cfg: config_mod.Config, persist: bool = True, preview: bool = False) -> None:
        if preview:
            # 编辑中的副本只改变显示；锁边、系统任务栏、热键和钩子要等保存。
            visual = copy.deepcopy(cfg)
            for name in ("edge_lock", "dock", "hide_taskbar", "screen", "screen_uid", "all_screens"):
                setattr(visual.bar, name, getattr(self.cfg.bar, name))
            if self.cfg.bar.docked:
                visual.bar.edge = self.cfg.bar.edge
            effects.use(visual.bar)
            for bar in self.bars:
                bar.apply_config(visual, theme_mod.get_theme(visual.bar.theme, visual.bar.skin))
            return
        if persist:
            self._prepare_config(cfg)
        elif not cfg.bar.docked:
            cfg.bar.hide_taskbar = False
        self._initialize_config(cfg)
        self.cfg = cfg
        effects.use(cfg.bar)
        self._sync_taskbar()
        self.theme = theme_mod.get_theme(cfg.bar.theme, cfg.bar.skin)
        self._sync_tray()
        if persist:
            self._persist()
        targets = self._targets_for(cfg)
        if targets != self._screen_targets:
            # 换屏 / 改为每屏一条：窗口数量变了，整体重建
            self._build_bars()
        else:
            for bar in self.bars:
                bar.apply_config(cfg, self.theme)
        self._apply_tooltip_style()
        self._sync_hotkey()
        self._sync_minimize_hook()
        self.refresh_windows()
        self._desktop_tick()

    def _mtime(self) -> float:
        try:
            return os.path.getmtime(self.path)
        except OSError:
            return 0.0

    def _watch_config(self) -> None:
        self._last_mtime = self._mtime()
        self._watcher = QFileSystemWatcher(self)
        for watch in (os.path.dirname(self.path), self.path):
            if os.path.exists(watch):
                self._watcher.addPath(watch)
        self._watcher.fileChanged.connect(lambda _p: self._reload_timer.start(200))
        self._watcher.directoryChanged.connect(lambda _p: self._reload_timer.start(200))

        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.timeout.connect(self._reload_from_disk)

    def _reload_from_disk(self, force=False) -> None:
        """外部（手改 / 另一处保存）改了 config.json 时自动生效。"""
        if self._closed:
            return
        # 原子替换会使旧文件的监听失效，重新绑定后才能继续接收原地写入。
        if os.path.exists(self.path) and os.path.normcase(self.path) not in {
            os.path.normcase(path) for path in self._watcher.files()
        }:
            self._watcher.addPath(self.path)
        if not force and abs(self._mtime() - self._last_mtime) < 0.001:
            return
        self._last_mtime = self._mtime()
        if not os.path.exists(self.path):
            return
        try:
            cfg = config_mod.load(self.path)
        except RuntimeError:
            return
        if cfg.zones:
            self.apply_config(cfg, persist=False)
            self.tray.showMessage(tr("分区栏"), tr("配置已重新载入"), QSystemTrayIcon.MessageIcon.Information, 1500)

    # ------------------------------------------------------------------ #
    # 运行窗口
    # ------------------------------------------------------------------ #
    def refresh_windows(self) -> None:
        if self._closed:
            return
        try:
            current = windows.list_windows()
        except Exception:
            return
        # 即使标题、最小化状态没有变化，用户也可能拖动了窗口或更换了屏幕。
        self._last_rects = {w.hwnd: (w.pid, w.rect) if not w.minimized else self._last_rects.get(w.hwnd)
                            for w in current}
        if effects.motion_for_window(self.cfg.bar):
            for window in current:
                prev = self._last_windows.get(window.hwnd)
                if prev and prev.pid == window.pid and window.minimized and not prev.minimized:
                    self._start_minimize(window)
                elif prev and prev.minimized and not window.minimized:
                    self._minimize_started.pop(window.hwnd, None)
            live = {w.hwnd for w in current}
            for hwnd in self._minimize_started.keys() - live:
                self._minimize_started.pop(hwnd)
        self._last_windows = {w.hwnd: w for w in current}
        # 窗口集合没变就整段跳过：每次轮询都重建 tooltip、重绘图标是白烧 CPU
        signature = tuple(sorted((w.hwnd, w.pid, w.title, w.minimized, w.key) for w in current))
        if signature == self._win_sig:
            return
        self._win_sig = signature

        grouped: dict[str, list] = {}
        for window in current:
            grouped.setdefault(window.key, []).append(window)
        self._windows_by_key = grouped
        for key in self._wheel_state.keys() - grouped.keys():
            self._wheel_state.pop(key, None)
        for bar in self.bars:
            bar.set_running(current)

    def _play_minimize(self, window, rect_override=None, *, reverse=False, done=None) -> bool:
        source = rect_override or window.rect
        screen, _ = displays.locate(source, QGuiApplication.screens())
        if screen is None or not self.bars:
            return False
        # 窗口横跨两屏时，按交叠面积选择目标栏，但从完整窗口的原始位置开始。
        rect = displays.logical_rect(source, screen)
        bar = next((b for b in self.bars if b._screen() == screen), self.bars[0])
        return bar.animate_minimize(window.key, rect, screen, window.hwnd, window.pid, reverse=reverse, done=done)

    def _kick_poll(self) -> None:
        """刚启动 / 刚切换窗口时，短时间提高轮询频率，界面反应快一点。"""
        if self._win_timer.interval() != POLL_FAST_MS:
            self._win_timer.setInterval(POLL_FAST_MS)
        self._poll_restore.start(POLL_FAST_MS * 8)

    def _windows_of(self, app_item) -> list:
        return self._windows_by_key.get(app_match_key(app_item.path), [])

    # ------------------------------------------------------------------ #
    # 事件连接
    # ------------------------------------------------------------------ #
    def _wire_bar(self, bar: ZoneBar) -> None:
        bar.editRequested.connect(self.open_editor)
        bar.reloadRequested.connect(lambda: self._reload_from_disk(force=True))
        bar.quitRequested.connect(self.quit)
        bar.autoHideChanged.connect(self._on_auto_hide_changed)
        bar.edgeChanged.connect(self._on_edge_changed)
        bar.edgeLockChanged.connect(self._on_edge_lock_changed)
        bar.hideTaskbarChanged.connect(self._apply_hidden_taskbar)
        bar.minimizeAnimChanged.connect(self._on_minimize_anim_changed)
        bar.appActivated.connect(self.launch_or_activate)
        bar.appContextRequested.connect(self.show_app_menu)
        bar.windowActivated.connect(self.activate_window_by_key)
        bar.windowContextRequested.connect(self.show_window_menu)
        bar.zoneAddRequested.connect(self.open_editor)
        bar.dropOnZone.connect(self.on_drop)
        bar.toggleZone.connect(self.toggle_zone)
        bar.switchProfile.connect(self.switch_profile)
        bar.settingsTab.connect(lambda tab: self.open_editor("", tab))
        bar.wheelStep.connect(self.cycle_window)
        bar.preview.wheelStep.connect(self.cycle_window)
        bar.preview.closeOne.connect(self._close_one)
        bar.preview.picked.connect(self._pick_one)
        bar.lookRequested.connect(lambda: self.open_editor("", 1))

    def _on_auto_hide_changed(self, enabled: bool) -> None:
        self.cfg.bar.auto_hide = enabled
        self._persist()
        for bar in self.bars:
            bar.config.bar.auto_hide = enabled
            bar.apply_visibility()

    def _on_edge_lock_changed(self, enabled: bool) -> None:
        if self.cfg.bar.docked == bool(enabled):
            return
        cfg = copy.deepcopy(self.cfg)
        cfg.bar.dock = "floating"
        cfg.bar.edge_lock = bool(enabled)
        self.apply_config(cfg)
        for bar in self.bars:
            bar.apply_visibility()

    def _on_edge_changed(self, edge: str) -> None:
        self.cfg.bar.edge = edge
        self.apply_config(self.cfg)
        for bar in self.bars:
            bar.apply_visibility()

    def _on_minimize_anim_changed(self, enabled: bool) -> None:
        self.cfg.bar.minimize_anim = bool(enabled)
        self._persist()
        for bar in self.bars:
            bar.config.bar.minimize_anim = bool(enabled)
            if not enabled:
                bar.stop_minimize()
        self._sync_minimize_hook()
        self._sync_tray()

    def _sync_taskbar(self):
        self._taskbar.sync(self.cfg.bar.docked and self.cfg.bar.hide_taskbar)
        if self._taskbar.failed:
            self.tray.showMessage(tr("系统任务栏"), tr("未能安全更改自动隐藏状态，请检查目录写入权限或系统设置。"))

    def _apply_hidden_taskbar(self, enabled: bool, persist: bool = True) -> None:
        self.cfg.bar.hide_taskbar = bool(enabled) and self.cfg.bar.docked
        self._sync_taskbar()
        self._sync_tray()
        if persist:
            self._persist()

    def _apply_tooltip_style(self) -> None:
        t = self.theme
        self.app.setStyleSheet(
            f"""
            QToolTip {{
                background: {t['soft']};
                color: {t['fg']};
                border: 1px solid {t['border']};
                padding: 4px 9px;
                border-radius: 6px;
                font-family: "{t['font']}";
                font-size: 12px;
            }}
            """
        )

    # ------------------------------------------------------------------ #
    # 启动 / 切换
    # ------------------------------------------------------------------ #
    def launch(self, app_item) -> None:
        if winapi.shell_open(app_item.path, app_item.args) or winapi.spawn_detached(app_item.path, app_item.args):
            key = app_match_key(app_item.path)
            for bar in self.bars:
                bar.launch_bounce(key)
            self._kick_poll()
            return
        QMessageBox.warning(None, tr("无法启动"), tr("打不开：\n{0}\n\n文件可能已被移动或删除。", app_item.path))

    def launch_or_activate(self, app_item) -> None:
        """点图标贴近任务栏行为：已经在运行就切过去，否则启动。"""
        running = self._windows_of(app_item)
        if running and self._choose_window(running[0], toggle=True):
            self._kick_poll()
            self.refresh_windows()
            return
        self.launch(app_item)
        self._kick_poll()
        QTimer.singleShot(1200, self.refresh_windows)

    def activate_window_by_key(self, key: str) -> None:
        running = self._windows_by_key.get(key) or []
        if running and self._choose_window(running[0], toggle=True):
            self._kick_poll()
            self.refresh_windows()

    def _zone_of(self, app_item) -> config_mod.Zone | None:
        for zone in self.cfg.zones:
            if any(a is app_item for a in zone.apps):
                return zone
        return None

    # ------------------------------------------------------------------ #
    # 右键菜单
    # ------------------------------------------------------------------ #
    def show_app_menu(self, app_item, pos: QPoint) -> None:
        self.bar.suspend_hide(True)
        menu = DynamicMenu(self.bar)
        menu.setStyleSheet(_menu_qss(self.theme))
        menu.addAction(app_item.name).setEnabled(False)
        menu.addSeparator()

        running = self._windows_of(app_item)
        if running:
            switch = menu.addMenu(tr("切换到窗口（{0}）", len(running)))
            for window in running[:10]:
                switch.addAction(_elide(window.title), lambda h=window.hwnd: self._activate_hwnd(h))
            menu.addAction(tr("启动新窗口"), lambda: self._launch_new(app_item))
        else:
            menu.addAction(tr("打开"), lambda: self.launch(app_item))

        if not app_item.path.casefold().startswith(("shell:appsfolder", "ms-settings:", "ms-screenclip:")):
            menu.addAction(tr("以管理员身份运行"), lambda: self._launch_admin(app_item))
            menu.addAction(tr("打开文件所在位置"), lambda: self._reveal(app_item))
        menu.addSeparator()

        zone = self._zone_of(app_item)
        move_menu = menu.addMenu(tr("移动到分区"))
        for target in self.cfg.zones:
            action = move_menu.addAction(target.name)
            action.setCheckable(True)
            action.setChecked(bool(zone and target.id == zone.id))
            action.triggered.connect(lambda _c=False, t=target: self._move_app(app_item, t))

        menu.addAction(tr("从该分区移除"), lambda: self._remove_app(app_item))
        menu.addSeparator()
        menu.addAction(tr("编辑分区…"), lambda: self.open_editor(""))
        try:
            menu.exec(pos)
        finally:
            menu.deleteLater()
            self.bar.suspend_hide(False)

    def show_window_menu(self, key: str, pos: QPoint) -> None:
        """「运行中」里的窗口聚合体：切换 / 固定到分区 / 关闭。"""
        running = self._windows_by_key.get(key) or []
        if not running:
            return
        self.bar.suspend_hide(True)
        menu = DynamicMenu(self.bar)
        menu.setStyleSheet(_menu_qss(self.theme))

        header = menu.addAction(tr("{0} 个窗口", len(running)))
        header.setEnabled(False)
        menu.addSeparator()
        for window in running[:10]:
            menu.addAction(_elide(window.title), lambda h=window.hwnd: self._activate_hwnd(h))
        menu.addSeparator()

        pin_menu = menu.addMenu(tr("固定到分区（拖过去也可以）"))
        for zone in self.cfg.zones:
            pin_menu.addAction(zone.name, lambda z=zone: self.pin_windows(key, z.id))

        menu.addAction(tr("关闭窗口"), lambda: self._close_windows(key))
        try:
            menu.exec(pos)
        finally:
            menu.deleteLater()
            self.bar.suspend_hide(False)

    def cycle_window(self, key, direction):
        group = self._windows_by_key.get(key, [])
        if len(group) < 2:
            return
        # 固定一轮滚动的次序，前台切换会改变系统的窗口枚举顺序。
        live = {w.hwnd: w for w in group}
        now = time.monotonic()
        stamp, order, selected = self._wheel_state.get(key, (0., [], None))
        if now - stamp > 1.25 or set(order) != set(live):
            order = list(live)
            selected = self._foreground if self._foreground in live else order[0]
        idx = (order.index(selected) + (1 if direction > 0 else -1)) % len(order)
        chosen = order[idx]
        self._wheel_state[key] = now, order, chosen
        for bar in self.bars:
            if bar.preview.isVisible() and bar.preview.key == key:
                bar.preview.select(chosen, direction)
            for button in bar._icon_buttons():
                if button.key == key:
                    button.fx.to("wheel", 0., 230, spring, start=6. * direction * effects.effect("wheel").intensity,
                                 kind="wheel")
        self._choose_window(live[chosen])
        self._kick_poll()

    def _choose_window(self, window, toggle=False):
        hwnd, pid = window.hwnd, window.pid
        if not windows.belongs_to(hwnd, pid):
            return False
        # 快滚或连点时只兑现最后一次展开请求，避免过时的回调再次夺走焦点。
        for bar in self.bars:
            for anim in bar._min_anims[:]:
                overlay = anim["overlay"]
                if overlay.reverse and (overlay.hwnd, overlay.pid) != (hwnd, pid):
                    bar._finish_minimize(anim, complete=False)
        if windows.user32.IsIconic(hwnd) and effects.motion_for_window(self.cfg.bar, True):
            saved = self._last_rects.get(hwnd)
            rect = saved[1] if saved and saved[0] == pid else windows.normal_rect(hwnd)

            def finish():
                if not self._closed and windows.belongs_to(hwnd, pid) and windows.user32.IsIconic(hwnd):
                    windows.focus(hwnd, pid)
                    self._minimize_started.pop(hwnd, None)
                    self._kick_poll()
                    QTimer.singleShot(0, self.refresh_windows)

            if rect and self._play_minimize(window, rect, reverse=True, done=finish):
                return True
        return windows.activate(hwnd) if toggle else windows.focus(hwnd, pid)

    def _pick_one(self, hwnd, pid):
        info = self._last_windows.get(hwnd)
        if info and info.pid == pid:
            self._choose_window(info)
            self._kick_poll()

    def _close_one(self, hwnd, pid):
        info = self._last_windows.get(hwnd)
        if info and info.pid == pid and windows.belongs_to(hwnd, pid):
            windows.close_window(hwnd)
            self._shell_refresh.start(150)

    def _activate_hwnd(self, hwnd: int) -> None:
        window = self._last_windows.get(hwnd)
        if window:
            self._choose_window(window)
        self.refresh_windows()

    def _close_windows(self, key: str) -> None:
        for window in self._windows_by_key.get(key, []):
            if windows.belongs_to(window.hwnd, window.pid):
                windows.close_window(window.hwnd)
        QTimer.singleShot(600, self.refresh_windows)

    def _launch_new(self, app_item) -> None:
        self.launch(app_item)
        QTimer.singleShot(1200, self.refresh_windows)

    def _launch_admin(self, app_item) -> None:
        if not winapi.shell_open(app_item.path, app_item.args, admin=True):
            QMessageBox.warning(None, tr("无法启动"), tr("以管理员身份启动被取消或失败。"))
            return
        for bar in self.bars:
            bar.launch_bounce(app_match_key(app_item.path))
        self._kick_poll()

    def _reveal(self, app_item) -> None:
        path = os.path.expandvars(app_item.path)
        if os.path.isfile(path):
            try:
                subprocess.Popen([os.path.join(os.environ["SystemRoot"], "explorer.exe"),
                                  "/select,", os.path.abspath(path)])
            except (OSError, ValueError, KeyError):
                QMessageBox.warning(None, tr("无法打开文件位置"), tr("请检查资源管理器及文件路径。"))
        elif os.path.isdir(path):
            os.startfile(path)  # noqa: S606

    def _move_app(self, app_item, target: config_mod.Zone) -> None:
        source = self._zone_of(app_item)
        if not source or source.id == target.id:
            return
        index = next((i for i, a in enumerate(source.apps) if a is app_item), None)
        if index is None:
            return
        target.apps.append(source.apps.pop(index))
        self.apply_config(self.cfg)

    def _remove_app(self, app_item) -> None:
        zone = self._zone_of(app_item)
        if not zone:
            return
        zone.apps = [a for a in zone.apps if a is not app_item]
        self.apply_config(self.cfg)

    # ------------------------------------------------------------------ #
    # 拖放：把正在运行的窗口 / 文件拖到某个分区 = 固定进去
    # ------------------------------------------------------------------ #
    def _layout_before(self, kind):
        return [(bar, bar.old_layout(kind)) for bar in self.bars]

    def _layout_after(self, before, kind):
        self._persist()
        for bar, parts in before:
            bar.rearrange(parts, kind)

    def toggle_zone(self, zone_id):
        zone = self.cfg.find_zone(zone_id)
        if not zone or locked():
            return
        before = self._layout_before("zone")
        focused = next((bar._focus_zone for bar in self.bars if bar._focus_zone and bar.isVisible()), "")
        zone.collapsed = (zone.id == focused) if focused else not zone.collapsed
        self._layout_after(before, "zone")

    def on_drop(self, zone_id: str, mime, slot=-1) -> None:
        zone = self.cfg.find_zone(zone_id)
        if zone is None or locked():
            return
        before = self._layout_before("displace")
        changed = False
        if mime.hasFormat(MIME_ZONE):
            source = self.cfg.find_zone(bytes(mime.data(MIME_ZONE)).decode("utf8", "replace"))
            if not source or source is zone:
                return
            items = self.cfg.zones
            old, pos = items.index(source), items.index(zone) + int(slot > 0)
            pos -= int(old < pos)
            if pos != old:
                items.insert(pos, items.pop(old))
                self._layout_after(before, "displace")
            return

        slot = len(zone.apps) if slot < 0 else min(slot, len(zone.apps))
        placed = slot
        if mime.hasFormat(MIME_WINDOW):
            data = _json(mime.data(MIME_WINDOW))
            path = data.get("path") or ""
            if isinstance(path, str) and path:
                changed = self._pin(zone, path, data.get("key") or os.path.basename(path), slot)
        elif mime.hasFormat(MIME_APP):
            data = _json(mime.data(MIME_APP))
            idx = data.get("index")
            changed = self._move_by_path(zone, data.get("path"), data.get("zone"), idx, slot)
            if data.get("zone") == zone.id and type(idx) is int and idx < slot:
                placed -= 1
        elif mime.hasUrls():
            for url in mime.urls():
                local = url.toLocalFile()
                if local and local.lower().endswith(SUPPORTED_SUFFIX):
                    if self._pin(zone, local, os.path.splitext(os.path.basename(local))[0], slot):
                        changed = True
                        slot += 1
        if changed:
            self._layout_after(before, "displace")
            for bar in self.bars:
                block = next((b for b in bar._blocks if b.zone.id == zone.id), None)
                if block:
                    block.fx.to("pulse", 0., 480, start=1., kind="drop")
                    if placed in block.buttons:
                        block.buttons[placed].fx.to("appear", 1., 280, spring, start=.38, kind="appear")

    def _pin(self, zone, path: str, name: str, slot=None) -> bool:
        if not isinstance(path, str) or not path.strip():
            return False
        key = config_mod.path_key(path)
        if any(config_mod.path_key(app.path) == key for app in zone.apps):
            return False
        zone.apps.insert(len(zone.apps) if slot is None else slot, config_mod.AppItem(name=str(name or key), path=path))
        return True

    def _move_by_path(self, zone, path, source_id, index=None, slot=None) -> bool:
        source = self.cfg.find_zone(source_id)
        if not source or not isinstance(path, str) or not path:
            return False
        key = config_mod.path_key(path)
        matches = [i for i, item in enumerate(source.apps) if config_mod.path_key(item.path) == key]
        if index is None and len(matches) == 1:
            index = matches[0]
        if type(index) is not int or index not in matches:
            return False
        item = source.apps[index]
        if source is zone and slot is None:
            return False
        slot = len(zone.apps) if slot is None else min(len(zone.apps), max(0, slot))
        if source is zone:
            slot -= int(index < slot)
            if index == slot:
                return False
        elif any(config_mod.path_key(a.path) == key and a.args == item.args for a in zone.apps):
            return False
        zone.apps.insert(slot, source.apps.pop(index))
        return True

    def pin_windows(self, key: str, zone_id: str) -> None:
        zone = self.cfg.find_zone(zone_id)
        running = self._windows_by_key.get(key) or []
        if zone is None or not running:
            return
        path = running[0].exe or key
        if self._pin(zone, path, key):
            self.apply_config(self.cfg)

    # ------------------------------------------------------------------ #
    # 编辑器
    # ------------------------------------------------------------------ #
    def open_editor(self, zone_id: str = "", tab: int = 0) -> None:
        if self._editing:
            return
        self._editing = True
        for bar in self.bars:
            bar.suspend_hide(True)
            bar.preview.dismiss()
            bar.show_bar()
        original = copy.deepcopy(self.cfg)

        def preview(cfg) -> None:
            # 只改屏幕上的样子，不落盘；点「保存」才写文件
            self.apply_config(cfg, persist=False, preview=True)

        try:
            dialog = EditorDialog(self.cfg, self.icons, self.theme, self.bar, on_preview=preview,
                                  on_save=self._save_editor)
            dialog.preview_minimize.connect(lambda: self._preview_minimize(dialog))
            if zone_id:
                dialog.select_zone(zone_id)
            if tab:
                dialog.tabs.setCurrentIndex(tab)
            result = dialog.exec()
            dialog._preview_timer.stop()
            if result == QDialog.DialogCode.Accepted:
                self.apply_config(dialog.result_config(), persist=False)
            else:
                self.apply_config(original, persist=False)
            dialog.deleteLater()
        finally:
            self._editing = False
            for bar in self.bars:
                bar.suspend_hide(False)

    # ------------------------------------------------------------------ #
    # 搜索（全局热键）
    # ------------------------------------------------------------------ #
    def _preview_minimize(self, dialog):
        if self._closed or not effects.motion_for_window(dialog.cfg.bar):
            return
        if dialog.cfg.bar.renderer == "auto" and not self.pipeline.enabled:
            self.pipeline.set_enabled(True)
            self.pipeline.warm()
            if self.pipeline.relay:
                QTimer.singleShot(120, dialog, lambda: dialog.isVisible() and self._preview_minimize(dialog))
                return
        bar = next((b for b in self.bars if b._screen() == dialog.screen()), self.bar)
        for anim in bar._min_anims[:]:
            if anim["overlay"].hwnd == int(dialog.winId()):
                bar._finish_minimize(anim, complete=False)
        buttons = bar._icon_buttons()
        bar.animate_minimize(buttons[0].key if buttons else "", dialog.frameGeometry(),
                             dialog.screen(), int(dialog.winId()), os.getpid())

    def switch_profile(self, index):
        if self._editing or index == self.cfg.active_index or self._closed or any(b._dragging for b in self.bars):
            return
        if not 0 <= index < len(self.cfg.layouts()):
            return
        before = self._layout_before("zone")
        old = self.cfg.active_index
        self.cfg.switch(index)
        try:
            config_mod.save(self.cfg, self.path)
        except OSError as exc:
            self.cfg.switch(old)
            QMessageBox.warning(None, tr("工作模式未切换"), str(exc))
            return
        self._last_mtime = self._mtime()
        self._sync_tray()
        if self._search and self._search.isVisible():
            self._search.load(self.cfg.zones, self.theme)
        for bar, parts in before:
            bar.rearrange(parts, "zone")
            if bar._tab.isVisible():
                bar._tab.update()

    def _sync_hotkey(self) -> None:
        count = min(9, len(self.cfg.profiles) + 1) if self.cfg.bar.hotkey_modes and self.desktop else 0
        if count != self._mode_count:
            search.unbind_modes(self._mode_hotkeys)
            self._mode_hotkeys = search.bind_modes(count)
            self._mode_count = count
            for bar in self.bars:
                bar.mode_hotkeys = self._mode_hotkeys
            if len(self._mode_hotkeys) != count:
                unavailable = tr("、").join(str(i+1) for i in range(count) if i not in self._mode_hotkeys)
                self.tray.showMessage(tr("工作模式快捷键冲突"), "Ctrl+Alt+" + unavailable + tr(" 不可用，请使用右键菜单。"))
        want = bool(self.cfg.bar.hotkey_search) and self.desktop
        if want and not self._hotkey_ok:
            self._hotkey_ok = register_search_hotkey()
            if not self._hotkey_ok:
                self.tray.showMessage(tr("搜索快捷键不可用"), tr("请使用分区栏或托盘菜单中的搜索。"))
        elif not want and self._hotkey_ok:
            unregister_search_hotkey()
            self._hotkey_ok = False

    def _on_hotkey(self, hotkey_id: int) -> None:
        if self._editing or self._closed or any(b._dragging for b in self.bars):
            return
        if hotkey_id == search.HOTKEY_ID and self._hotkey_ok:
            self.open_search()
        elif hotkey_id - search.MODE_HOTKEY in self._mode_hotkeys:
            self.switch_profile(hotkey_id - search.MODE_HOTKEY)

    def open_search(self) -> None:
        if self._search is None:
            self._search = SearchDialog(self.theme, self.icons, self.bar)
        if self._search.isVisible():
            self._search.edit.setFocus()
            return
        self._search.load(self.cfg.zones, self.theme)
        for bar in self.bars:
            bar.suspend_hide(True)
        try:
            self._search.open_at_center()
            accepted = self._search.exec() == QDialog.DialogCode.Accepted
        finally:
            for bar in self.bars:
                bar.suspend_hide(False)
        if accepted:
            app_item = self._search.picked()
            if app_item is not None:
                self.launch_or_activate(app_item)

    # ------------------------------------------------------------------ #
    # 托盘
    # ------------------------------------------------------------------ #
    def _build_tray(self) -> None:
        self.tray = QSystemTrayIcon(self._tray_icon(), self.app)
        self.tray.setToolTip(tr("TaskbarZones {0} · 任务栏分区", __version__))
        menu = DynamicMenu()
        menu.setStyleSheet(_menu_qss(self.theme))
        menu.addAction(tr("显示 / 隐藏分区栏"), self._toggle_bar)
        menu.addAction(tr("搜索并启动…  (Ctrl+Alt+Space)"), self.open_search)
        menu.addAction(tr("编辑分区…"), lambda: self.open_editor(""))
        menu.addAction(tr("外观设置…"), lambda: self.open_editor("", 1))
        menu.addAction(tr("动效设置…"), lambda: self.open_editor("", 2))
        self._profiles_menu = menu.addMenu(tr("工作模式"))
        self._profiles_menu.aboutToShow.connect(self._fill_profiles_menu)
        menu.addAction(tr("工作模式与备份…"), lambda: self.open_editor("", 3))
        menu.addAction(tr("重新载入配置"), lambda: self._reload_from_disk(force=True))
        menu.addSeparator()

        dock = menu.addAction(tr("锁定屏幕边缘并自动隐藏系统任务栏"))
        dock.setCheckable(True)
        dock.setChecked(self.cfg.bar.docked)
        dock.toggled.connect(lambda on: self.bar.set_edge_lock(on))

        hide_tb = menu.addAction(tr("隐藏系统任务栏"))
        hide_tb.setCheckable(True)
        hide_tb.setChecked(self.cfg.bar.hide_taskbar)
        hide_tb.toggled.connect(self._apply_hidden_taskbar)
        hide_tb.setEnabled(self.cfg.bar.docked)
        anim = menu.addAction(tr("窗口缩入分区栏动效"))
        anim.setCheckable(True)
        anim.setChecked(self.cfg.bar.minimize_anim)
        anim.toggled.connect(self._on_minimize_anim_changed)
        self._tray_actions = (dock, hide_tb, anim)
        self._tray_menu = menu

        startup_action = menu.addAction(tr("开机自动启动"))
        startup_action.setCheckable(True)
        startup_action.setChecked(startup_mod.is_enabled())
        startup_action.toggled.connect(self._on_startup_toggled)

        menu.addSeparator()
        menu.addAction(tr("退出"), self.quit)
        self.tray.setContextMenu(menu)
        self._sync_tray()
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()

    def _fill_profiles_menu(self):
        menu = self._profiles_menu
        menu.clear()
        for idx, profile in enumerate(self.cfg.layouts()):
            hint = f"    Ctrl+Alt+{idx+1}" if idx in self._mode_hotkeys else ""
            action = menu.addAction(profile.name.replace("&", "&&") + hint)
            action.setCheckable(True)
            action.setChecked(idx == self.cfg.active_index)
            action.triggered.connect(lambda _checked=False, i=idx: self.switch_profile(i))

    def _sync_tray(self):
        self.tray.setToolTip(f"TaskbarZones {__version__} · {self.cfg.active_name}")
        self.tray.setIcon(self._tray_icon())
        self._tray_menu.setStyleSheet(_menu_qss(self.theme))
        values = (self.cfg.bar.docked, self.cfg.bar.hide_taskbar, self.cfg.bar.minimize_anim)
        for item, value in zip(self._tray_actions, values):
            old = item.blockSignals(True)
            item.setChecked(value)
            item.blockSignals(old)
        self._tray_actions[1].setEnabled(self.cfg.bar.docked)

    def _tray_icon(self) -> QIcon:
        pix = QPixmap(32, 32)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        colors = [z.color for z in self.cfg.zones][:4] or ["#4C8DFF"]
        cells = [(1, 1), (17, 1), (1, 17), (17, 17)]
        for index, (x, y) in enumerate(cells):
            painter.setBrush(QColor(colors[index % len(colors)]))
            painter.drawRoundedRect(QRectF(x, y, 14, 14), 4, 4)
        painter.end()
        return QIcon(pix)

    def _on_startup_toggled(self, enabled: bool) -> None:
        try:
            if enabled:
                startup_mod.enable()
            else:
                startup_mod.disable()
        except OSError as exc:
            QMessageBox.warning(None, tr("开机自启"), tr("设置失败：{0}", exc))

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self._toggle_bar()

    def _toggle_bar(self) -> None:
        visible = any(bar.isVisible() for bar in self.bars)
        for bar in self.bars:
            if visible:
                bar.hide_bar(manual=True)
            else:
                bar.show_bar(manual=True)

    def quit(self) -> None:
        self._cleanup()
        self.app.quit()

    def _cleanup(self):
        if self._closed:
            return
        self._closed = True
        try:
            self.app.styleHints().colorSchemeChanged.disconnect(self._color_scheme_changed)
            self._reload_timer.stop()
            self._win_timer.stop()
            self._poll_restore.stop()
            self._display_timer.stop()
            self._watch_state.stop()
            self._shell_refresh.stop()
            self.shell.close()
            search.unbind_modes(self._mode_hotkeys)
            self._uninstall_minimize_hook()
            if self._hotkey_ok:
                unregister_search_hotkey()
            self.app.removeNativeEventFilter(self._hotkey_filter)
            for bar in self.bars:
                bar.release_appbar()
                bar.close()
            self.tray.hide()
            self.pipeline.set_enabled(False)
            effects.use(None)
        finally:
            self._taskbar.sync(False)


def _elide(text: str, limit: int = 42) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _json(data) -> dict:
    try:
        payload = json.loads(bytes(data).decode("utf-8"))
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def _acquire_single_instance() -> bool:
    """返回 False 表示已有实例在跑（并通知它显示出来）。"""
    from PySide6.QtNetwork import QLocalServer, QLocalSocket

    probe = QLocalSocket()
    probe.connectToServer(SERVER_NAME)
    if probe.waitForConnected(200):
        probe.write(b"show")
        probe.flush()
        probe.waitForBytesWritten(200)
        probe.disconnectFromServer()
        return False

    QLocalServer.removeServer(SERVER_NAME)
    server = QLocalServer()
    server.listen(SERVER_NAME)

    def on_new_connection() -> None:
        conn = server.nextPendingConnection()
        if conn is None:
            return
        conn.readyRead.connect(lambda: _show_existing(conn))
        conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(on_new_connection)
    globals()["_SERVER"] = server  # 防止被 GC
    return True


def _show_existing(conn) -> None:
    conn.readAll()
    controller = globals().get("_CONTROLLER")
    if controller is not None:
        for bar in controller.bars:
            bar.show_bar()


def main() -> int:
    winapi.init_dpi_awareness()
    app = QApplication(sys.argv)
    install_qt(app)
    app.setApplicationName("TaskbarZones")
    app.setApplicationVersion(__version__)
    app.setQuitOnLastWindowClosed(False)

    if not _acquire_single_instance():
        return 0

    controller = Controller(app, discover=True)
    globals()["_CONTROLLER"] = controller
    try:
        return app.exec()
    finally:
        controller._cleanup()


if __name__ == "__main__":
    sys.exit(main())
