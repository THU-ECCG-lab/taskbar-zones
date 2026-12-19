"""多窗口、反向曲面、卡片和布局的真实 HWND 验收。隔离系统写入、单实例和全局快捷键。"""
from __future__ import annotations

import json
import os
from contextlib import ExitStack
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QObject, QTimer, Signal, Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from app import config as cm, displays, windows, winapi
from app.main import Controller
from tools.check_minimize import Fixture


class Commands(QObject):
    incoming = Signal(str)


def fixture(app):
    forms, messages = [], Commands()
    for i in range(3):
        win = Fixture()
        win.setWindowTitle(f"TaskbarZones Fixture {i+1}")
        win.setAttribute(Qt.WA_ShowWithoutActivating)
        win.resize(480, 310)
        win.move(120 + 184*i, 95 + 45*i)
        win.show()
        forms.append(win)

    def command(value):
        if value == "quit":
            app.quit()
        elif value == "full":
            forms[1].showFullScreen()
        elif value == "normal":
            forms[1].showNormal()
        elif value == "max":
            forms[1].showMaximized()
        elif value == "small":
            forms[0].showMinimized()

    def receive():
        for line in sys.stdin:
            messages.incoming.emit(line.strip())
            if line.strip() == "quit":
                break

    messages.incoming.connect(command, Qt.QueuedConnection)
    print(json.dumps([os.getpid(), [int(w.winId()) for w in forms]]), flush=True)
    threading.Thread(target=receive, daemon=True).start()
    QTimer.singleShot(22000, app.quit)
    app.exec()


def exercise(app, stack, ids, command):
    tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
    path = str(tmp/"config.json")
    cfg = cm.Config([cm.Zone("开发", [cm.AppItem("测试", "fixture://python.exe"),
                                    cm.AppItem("笔记", "fixture://editor.exe")]),
                     cm.Zone("资料", [cm.AppItem("数据", "fixture://data.exe")], "#24ab77"),
                     cm.Zone("更多", [], "#ac79ef")])
    cfg.bar.minimize_anim = True
    cfg.bar.minimize_ms = 220
    cfg.bar.hotkey_search = False
    cfg.bar.preview_delay_ms = 180
    cm.save(cfg, path)
    info = windows.window_info
    stack.enter_context(patch.object(cm, "CONFIG_PATH", path))
    stack.enter_context(patch.object(QSystemTrayIcon, "show"))
    stack.enter_context(patch.object(winapi, "taskbar_autohide", side_effect=AssertionError))
    stack.enter_context(patch.object(winapi, "appbar_register", side_effect=AssertionError))
    stack.enter_context(patch.object(windows, "window_info", lambda h: info(h) if h in ids else None))
    stack.enter_context(patch.object(windows, "list_windows", lambda: [w for h in ids if (w := info(h))]))
    ctrl = Controller(app, desktop=False)
    stack.callback(ctrl._cleanup)
    bar = ctrl.bar
    QTest.qWait(550)
    assert bar.isVisible()
    print("Native display IDs", len({displays.identity(s) for s in app.screens()}),
          "screens", [(s.geometry().getRect(), s.devicePixelRatio()) for s in app.screens()],
          "glass", bar.backdrop.ok, bar.backdrop.isVisible(), flush=True)
    assert len(ctrl._last_windows) == 3
    button = bar._blocks[0].buttons[0]
    assert len(button.windows) == 3, (button.key, list(ctrl._windows_by_key))
    shelf = bar.preview
    shelf.present(button, button.windows)
    QTest.qWait(330)
    assert len(shelf.thumbs) >= 2 and all(t.handle for t in shelf.thumbs)
    assert shelf.boxes and shelf.geometry().intersected(bar._screen().availableGeometry()) == shelf.geometry()
    print("DWM page", len(shelf.boxes), [t.size for t in shelf.thumbs], flush=True)
    old = list(shelf.thumbs)
    # 只关闭第三个自建窗口。点击关闭键和点击卡片是两条独立路径。
    if shelf.capacity < 3:
        shelf.present(button, button.windows, 1)
        QTest.qWait(350)
    i = [w.hwnd for w in shelf.visible_group].index(ids[2])
    QTest.mouseClick(shelf, Qt.LeftButton, pos=shelf.boxes[i][1].center().toPoint())
    QTest.qWait(480)
    ctrl.refresh_windows()
    assert set(ctrl._last_windows) == set(ids[:2]), list(ctrl._last_windows)
    assert len(shelf.thumbs) == 2 and not any(t.handle for t in old)
    ctrl._foreground = ids[0]
    ctrl.cycle_window(button.key, 1)
    assert ctrl._wheel_state[button.key][2] == ids[1] and shelf.selected == ids[1]
    QTest.qWait(180)
    ctrl.cycle_window(button.key, -1)
    assert ctrl._wheel_state[button.key][2] == ids[0] and shelf.selected == ids[0]
    QTest.qWait(180)
    QTest.mouseClick(shelf, Qt.LeftButton, pos=shelf.boxes[0][0].center().toPoint())
    assert not shelf.isVisible() and not shelf.thumbs
    print("Single close, wheel direction, card selection and teardown OK", flush=True)
    command("small")
    QTest.qWait(480)
    ctrl.refresh_windows()
    assert ctrl._last_windows[ids[0]].minimized
    ctrl._pick_one(ids[0], info(ids[0]).pid)
    assert bar._min_anims
    overlay = bar._min_anims[-1]["overlay"]
    assert overlay.reverse
    QTest.qWait(365)
    print("Reverse", overlay.submitted, overlay.gpu_frames, overlay.fault, flush=True)
    assert not info(ids[0]).minimized and overlay.disposed and not overlay.gpu and not overlay.ticket
    if "--require-gpu" in sys.argv:
        assert overlay.gpu_frames
    # 测量真实客户区。前台句柄只指向自建的第二个测试窗。
    with patch.object(windows.user32, "GetForegroundWindow", return_value=ids[1]):
        ctrl.desktop = True
        command("max")
        QTest.qWait(480)
        ctrl._desktop_tick()
        assert not bar._avoiding and bar.isVisible()
        command("full")
        QTest.qWait(430)
        ctrl._desktop_tick()
        assert bar._avoiding and not any(w.isVisible() for w in (bar, bar._tab, bar.backdrop, shelf))
        command("normal")
        QTest.qWait(360)
        ctrl._desktop_tick()
        assert bar.isVisible() and not bar._avoiding
        ctrl.desktop = False
    print("Normal maximization stays visible, full screen clears bar and backdrop, normal restores", flush=True)
    old_width = bar.width()
    QTest.mouseClick(bar._blocks[0].label, Qt.LeftButton)
    QTest.qWait(300)
    assert bar._blocks[0].compact and bar.width() < old_width
    assert not bar._blocks[0].buttons[0].isVisible()
    assert bar._blocks[0].label.isVisible()
    QTest.mouseClick(bar._blocks[0].label, Qt.LeftButton)
    QTest.qWait(290)
    assert bar.width() == old_width
    for style in cm.TABS:
        ctrl.cfg.bar.tab_style = style
        bar._tab.set_edge(bar._edge())
        bar.hide_bar()
        QTest.qWait(270)
        assert bar._tab.isVisible()
        if style == "dots":
            chosen = bar._tab.rect().center()
            QTest.mouseClick(bar._tab, Qt.LeftButton, pos=chosen)
            QTest.qWait(300)
            assert [b.compact for b in bar._blocks] == [True, False, True]
            assert not any(z.collapsed for z in ctrl.cfg.zones)
            bar.hide_bar()
            QTest.qWait(280)
        bar.show_bar()
        QTest.qWait(290)
        assert not bar._focus_zone and not any(b.compact for b in bar._blocks)
    print("Zone collapse, reflow, dots, island, line and temporary zone focus OK", flush=True)
    ctrl.switch_profile(1)
    QTest.qWait(325)
    assert ctrl.cfg.active_name == "科研"
    ctrl.switch_profile(0)
    QTest.qWait(300)
    assert len(ctrl.cfg.zones) == 3
    print("Mode switching and persisted layouts OK", flush=True)


def main():
    winapi.init_dpi_awareness()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    if "--fixture" in sys.argv:
        return fixture(app)
    before = winapi.taskbar_autohide_state()
    with ExitStack() as stack:
        child = subprocess.Popen([sys.executable, __file__, "--fixture"], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, text=True, creationflags=subprocess.CREATE_NO_WINDOW)

        def command(name):
            child.stdin.write(name + "\n")
            child.stdin.flush()

        def cleanup():
            if child.poll() is None:
                command("quit")
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    child.wait(timeout=3)
            child.stdout.close()
            child.stdin.close()

        stack.callback(cleanup)
        pid, ids = json.loads(child.stdout.readline())
        assert all(windows.belongs_to(h, pid) for h in ids)
        exercise(app, stack, ids, command)
    assert before == winapi.taskbar_autohide_state()
    print("PASS. Fixture only, taskbar unchanged.")


if __name__ == "__main__":
    main()
