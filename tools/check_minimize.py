"""真实最小化回归。仅对测试子进程的窗口操作，禁用系统设置和全局热键。"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEventLoop, QTimer, Qt
from PySide6.QtGui import QPainter, QColor, QFont
from PySide6.QtWidgets import QApplication, QLabel, QSystemTrayIcon
from app import config as cm, winapi, windows
from app.main import Controller


class Fixture(QLabel):
    """带标题、侧栏和色条的合成内容，方便肉眼分辨整窗形变。"""
    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#f4f7fd"))
        p.fillRect(0, 0, 168, self.height(), QColor("#172b52"))
        p.setFont(QFont("Segoe UI", 14, QFont.DemiBold))
        p.setPen(QColor("white"))
        p.drawText(18, 44, "TaskbarZones")
        p.setPen(QColor("#172b52"))
        p.drawText(202, 46, "Genie   /   窗口最小化测试")
        for i, color in enumerate(("#4C8DFF", "#23AC87", "#E89B33", "#9663DD")):
            y = 80 + i * (self.height() - 100) // 4
            p.fillRect(20, y, 100, 9, QColor("#778cae"))
            p.fillRect(202, y, int((self.width() - 250) * (.58 + i * .12)), 30, QColor(color))
            p.fillRect(202, y + 42, int((self.width() - 250) * .44), 8, QColor("#b7c9e3"))
        p.end()


def fixture(app):
    label = Fixture()
    label.setWindowTitle("TaskbarZones Test Window")
    label.setAttribute(Qt.WA_ShowWithoutActivating)
    label.resize(810, 490)
    screen = app.screens()[int(sys.argv[-1])]
    label.move(screen.availableGeometry().center() - label.rect().center())
    label.show()
    if "--maximized" in sys.argv:
        label.showMaximized()
        app.processEvents()
    print(int(label.winId()), flush=True)
    # 留足合成器绘制首帧的时间，避免只对空白标题栏做测试。
    QTimer.singleShot(900, label.showMinimized)
    QTimer.singleShot(1850, app.quit)
    app.exec()


def exercise(ctrl, app, folded, ms, source=0, maximized=False):
    bar = ctrl.bar
    bar.set_auto_hide(folded)
    bar.config.bar.minimize_ms = ms
    app.processEvents()
    seen, events, frames = [], [], []
    overlay = None
    original = windows.window_info
    cmd = [sys.executable, __file__, "--fixture"]
    if maximized:
        cmd.append("--maximized")
    child = subprocess.Popen([*cmd, str(source)], stdout=subprocess.PIPE, text=True,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        hwnd = int(child.stdout.readline())
        if maximized:
            assert windows.window_rect(hwnd)[2] >= app.screens()[source].availableGeometry().width() - 16
        def own_info(h):
            return original(h) if h == hwnd else None
        def enumerate_fixture(*_args, **_kwargs):
            info = own_info(hwnd)
            return [info] if info else []
        def record(h):
            if h == hwnd:
                events.append(h)
        ctrl.minimizeStarted.connect(record)
        with patch.object(windows, "window_info", own_info), patch.object(windows, "list_windows", enumerate_fixture):
            ctrl.refresh_windows()
            t0 = time.monotonic()
            wake = QTimer()
            wake.setInterval(50)
            wake.timeout.connect(lambda: None)
            wake.start()
            while time.monotonic() - t0 < 1.9:
                app.processEvents()
                for anim in bar._min_anims:
                    overlay = anim["overlay"]
                    if anim["start"] not in seen:
                        seen.append(anim["start"])
                        assert overlay.live, "No DWM preview for the test fixture"
                        assert overlay.slices.size[0] >= 800 and overlay.slices.size[1] >= 480
                        screen = app.screens()[source]
                        assert screen.geometry().contains(anim["src"].center())
                        if maximized:
                            work_width = screen.availableGeometry().width()
                            assert anim["src"].width() >= work_width - 16
                            assert overlay.slices.size[0] >= work_width * screen.devicePixelRatio() - 16
                        print("DWM", overlay.slices.size, "strips", len(overlay.slices.handles),
                              "canvas", overlay.bounds.getRect(), flush=True)
                        if folded:
                            assert anim["dst"].center() == bar._tab.frameGeometry().center()
                        else:
                            btn = next(b for b in bar._icon_buttons() if b.key == "python")
                            assert anim["dst"] == bar._button_rect_in_global(btn)
                    if overlay.isVisible() and overlay.windowHandle().isExposed() and overlay.last_shape:
                        assert overlay.live
                        if overlay.ticket and not overlay.reverse:
                            assert len(overlay.slices.handles) == 1 and overlay.last_shape[7] == 0
                        frames.append(overlay.last_shape)
                # 原有的 sleep(5 ms) 会在每次 DWM 更新后额外阻塞 GUI 线程。
                # 让 Qt 在等待下一次检查时分派定时器与绘制事件。
                app.processEvents(QEventLoop.WaitForMoreEvents)
            wake.stop()
            ctrl.minimizeStarted.disconnect(record)
        print(f"source={source} target={app.screens().index(bar._screen())} folded={folded} "
              f"maximized={maximized} duration={ms}ms WinEvent={len(events)} "
              f"animations={len(seen)} distinct submitted shapes={len(set(frames))} "
              f"cleaned={not bar._min_anims and not bar._min_timer.isActive()}", flush=True)
        assert events and len(seen) == 1 and len(set(frames)) >= 3
        assert overlay.disposed and not overlay.slices.handles
        print(f"GPU frames={overlay.gpu_frames}/{overlay.submitted}, misses={overlay.misses}, "
              f"first GPU ms={overlay.ready_ms}, error={overlay.fault or ctrl.pipeline.fault}", flush=True)
        if "--dwm" in sys.argv:
            assert not overlay.gpu_frames and not ctrl.pipeline.relay and not ctrl.pipeline.enabled
        if "--require-gpu" in sys.argv:
            assert overlay.gpu_frames > 1 and not overlay.fault
        assert not overlay.ticket and not overlay.gpu
        def extent(frame):
            return frame[4] - frame[5]
        assert extent(frames[0]) > extent(frames[-1])
        assert not bar._min_anims and not bar._min_timer.isActive()
    finally:
        try:
            child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            child.terminate()
            child.wait(timeout=2)
        child.stdout.close()


def main():
    winapi.init_dpi_awareness()
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    if "--fixture" in sys.argv:
        fixture(app)
        return
    print("screens:", [(s.geometry().getRect(), s.devicePixelRatio()) for s in app.screens()])
    initial = winapi.taskbar_autohide_state()
    with ExitStack() as stack:
        path = os.path.join(stack.enter_context(tempfile.TemporaryDirectory()), "config.json")
        cfg = cm.Config([cm.Zone("测试", [cm.AppItem("示例", "sample://python.exe")])])
        cfg.bar.minimize_anim = True
        cfg.bar.renderer = "dwm" if "--dwm" in sys.argv else "auto"
        cfg.bar.hotkey_search = False
        cm.save(cfg, path)
        stack.enter_context(patch.object(cm, "CONFIG_PATH", path))
        stack.enter_context(patch.object(QSystemTrayIcon, "show"))
        stack.enter_context(patch.object(winapi, "taskbar_autohide", side_effect=AssertionError))
        stack.enter_context(patch.object(winapi, "appbar_register", side_effect=AssertionError))
        stack.enter_context(patch.object(windows, "list_windows", return_value=[]))
        ctrl = Controller(app, desktop=False)
        stack.callback(ctrl._cleanup)
        assert ctrl._minimize_hook
        if "--fast-screen" not in sys.argv:
            exercise(ctrl, app, False, 320)
            exercise(ctrl, app, True, 120)
            exercise(ctrl, app, True, 320, maximized=True)
        if len(app.screens()) > 1:
            cfg.bar.screen = 1
            cfg.bar.auto_hide = True
            ctrl.apply_config(cfg, persist=False)
            exercise(ctrl, app, True, 220, source=1, maximized=True)
            if "--fast-screen" in sys.argv:
                exercise(ctrl, app, True, 220, source=1)
                exercise(ctrl, app, True, 320, source=1, maximized=True)
            else:
                exercise(ctrl, app, True, 320, source=0)
    assert initial == winapi.taskbar_autohide_state()
    print("PASS. Test windows closed. System taskbar unchanged.")


if __name__ == "__main__":
    main()
