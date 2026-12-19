"""Repeatedly create and release our own preview, including a protected source.

Only a synthetic window owned by this process is changed. No desktop capture,
system taskbar settings, hotkeys, external windows or personal configuration.
"""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as wt
from contextlib import ExitStack
import gc
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtTest import QTest

from app import config, genie, theme, winapi, window_frame, windows
from app.bar import ZoneBar
from app.icons import IconProvider

_user = c.WinDLL("user32", use_last_error=True)
_kernel = c.WinDLL("kernel32")
_user.SetWindowDisplayAffinity.argtypes = [wt.HWND, wt.DWORD]
_user.GetGuiResources.argtypes = [wt.HANDLE, wt.DWORD]
_kernel.GetCurrentProcess.restype = wt.HANDLE
_kernel.GetProcessHandleCount.argtypes = [wt.HANDLE, c.POINTER(wt.DWORD)]


def resources():
    QTest.qWait(275)
    QApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.collect()
    proc = _kernel.GetCurrentProcess()
    n = wt.DWORD()
    assert _kernel.GetProcessHandleCount(proc, c.byref(n))
    return (_user.GetGuiResources(proc, 0), _user.GetGuiResources(proc, 1),
            n.value, len(QApplication.topLevelWidgets()))


def main():
    winapi.init_dpi_awareness()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    cfg = config.Config([config.Zone("临时", [config.AppItem("样例", "fixture://sample.exe")])])
    cfg.bar.minimize_anim = True
    cfg.bar.minimize_ms = 160
    cfg.bar.hotkey_search = False
    with ExitStack() as stack:
        pipeline = genie.PreviewPipeline()
        stack.callback(pipeline.close)
        pipeline.set_enabled(True)
        pipeline.warm()
        assert pipeline.relay, pipeline.fault
        bar = ZoneBar(cfg, IconProvider(), theme.LIGHT)
        stack.callback(bar.close)
        bar.pipeline = pipeline
        bar.show_bar()
        win = QWidget()
        stack.callback(win.close)
        win.setWindowTitle("TaskbarZones Lifecycle Fixture")
        win.setAttribute(Qt.WA_ShowWithoutActivating)
        win.setStyleSheet("background-color: #0c8777")
        win.setGeometry(125, 170, 480, 310)
        win.show()
        QTest.qWait(360)
        hwnd, pid = int(win.winId()), os.getpid()
        src = win.frameGeometry()
        assert window_frame.allowed(hwnd, pid) and not window_frame.allowed(hwnd, pid+1)

        def play(reverse=False):
            assert bar.animate_minimize("sample", src, win.screen(), hwnd, pid, reverse=reverse)
            return bar._min_anims[-1]["overlay"]

        # The source becomes protected while both an overlay and a card are live.
        item = windows.WindowInfo(hwnd, "测试", pid, "sample.exe", False, src.getRect())
        bar.preview.present(bar._blocks[0].buttons[0], [item])
        QTest.qWait(270)
        thumb = bar.preview.thumbs[0]
        assert thumb.handle
        overlay = play()
        QTest.qWait(45)
        assert overlay.live
        assert _user.SetWindowDisplayAffinity(hwnd, 0x11), c.get_last_error()
        assert not window_frame.allowed(hwnd, pid)
        bar.preview.review_sources()
        assert not thumb.handle
        bar.preview.dismiss()
        overlay.progress(.55)
        assert not overlay.live and not overlay.gpu and not overlay.ticket
        bar.stop_minimize()
        blocked = play()
        assert not blocked.gpu and not blocked.ticket and not blocked.slices and not blocked.live
        bar.stop_minimize()
        assert _user.SetWindowDisplayAffinity(hwnd, 0)
        assert window_frame.allowed(hwnd, pid)
        print("PASS. PID mismatch, protected at start, protection changed mid-animation and mid-preview.", flush=True)
        win.showMinimized()
        QTest.qWait(320)
        samples = []
        count = 48 if "--long" not in sys.argv else 160
        rendered, fallback = 0, 0
        for i in range(count):
            current = play(reverse=bool(i % 2))
            deadline = time.monotonic() + 1.2
            while bar._min_anims and time.monotonic() < deadline:
                QTest.qWait(2)
            assert current.disposed and not bar._min_anims and not bar._min_timer.isActive()
            assert not current.gpu and not current.ticket and not current.slices.handles
            assert not pipeline.relay.preview and not pipeline.relay.capture.current
            if current.gpu_frames:
                rendered += 1
            else:
                fallback += 1
            if i%4 == 3:
                bar.rebuild()
            if i == 7 or i == count//2-1 or i == count-1:
                samples.append(resources())
                print("Completed", i+1, "GDI / USER / handles / widgets", samples[-1], flush=True)
        diffs = tuple(a-b for a, b in zip(samples[-1], samples[0]))
        assert all(d <= limit for d, limit in zip(diffs, (5, 6, 18, 2))), diffs
        assert rendered > count * .8, rendered
        print(f"PASS. GPU {rendered}, fallback {fallback}, change from warm state {diffs}.")
        pipeline.set_enabled(False)
        assert not pipeline.relay


if __name__ == "__main__":
    main()
