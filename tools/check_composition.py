"""Observe a gradient through this process's own DirectComposition overlay.

Reads one pixel of an application-owned synthetic surface. Does not inspect the
desktop. Capture timestamps are compositor observations, not physical scan-outs.
"""
from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app import config, d3d, genie, theme, winapi
from app.bar import ZoneBar
from app.icons import IconProvider
from tools.check_relay import Probe


class Gradient(QWidget):
    def paintEvent(self, _event):
        p = QPainter(self)
        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0., QColor("#202284"))
        gradient.setColorAt(1., QColor("#fc2284"))
        p.fillRect(self.rect(), gradient)
        p.end()


def exercise(stack, screen, idx, pipeline, win, duration):
    opts = config.BarOptions(minimize_anim=True, minimize_ms=duration, blur=False, hotkey_search=False)
    cfg = config.Config([config.Zone("测试")], bar=opts)
    bar = ZoneBar(cfg, IconProvider(), theme.LIGHT, idx)
    stack.callback(bar.close)
    bar.pipeline = pipeline
    bar.hide_bar()
    win.move(screen.availableGeometry().center() - win.rect().center())
    win.showNormal()
    QTest.qWait(375)
    start = win.frameGeometry()
    win.showMinimized()
    QTest.qWait(320)
    gpu = pipeline.relay.gpu
    assert bar.animate_minimize("", start, screen, int(win.winId()), os.getpid())
    overlay = bar._min_anims[-1]["overlay"]
    capture = d3d.Capture(gpu, int(overlay.winId()))
    probe = Probe(gpu)
    data = []
    try:
        while not overlay.disposed:
            texture = capture.poll()
            if texture:
                try:
                    probe.copy(texture, *capture.size)
                    data.append((capture.stamp, probe.color))
                finally:
                    texture.close()
                    capture.release_frame()
            QTest.qWait(1)
    finally:
        capture.close()
    intervals = [(b[0]-a[0]) / 10000 for a, b in zip(data, data[1:])]
    reds = [r for _, (r, g, b, a) in data if abs(g-34) <= 3 and abs(b-132) <= 3 and a > 250]
    cleared = any(c[-1] < 4 for _, c in data[len(data)//2:])
    med = statistics.median(intervals) if intervals else None
    print(f"{screen.refreshRate():.2f} Hz, {duration} ms, submitted {overlay.submitted}, "
          f"GPU {overlay.gpu_frames}, observed {len(data)}, median {med} ms, "
          f"distinct reds {len(set(reds))}, cleared {cleared}, missed {overlay.misses}", flush=True)
    assert overlay.gpu_frames and not overlay.fault, overlay.fault
    assert len(reds) > 2 and max(reds) - min(reds) > 35 and cleared
    assert not bar._min_anims and not bar._min_timer.isActive()
    bar.close()


def main():
    winapi.init_dpi_awareness()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    with ExitStack() as stack:
        pipeline = genie.PreviewPipeline()
        stack.callback(pipeline.close)
        pipeline.set_enabled(True)
        pipeline.warm()
        assert pipeline.relay, pipeline.fault
        win = Gradient()
        stack.callback(win.close)
        win.setWindowTitle("TaskbarZones Composition Fixture")
        win.setAttribute(Qt.WA_ShowWithoutActivating)
        win.resize(812, 520)
        for index, screen in enumerate(app.screens()):
            for duration in (600, 220):
                with ExitStack() as local:
                    exercise(local, screen, index, pipeline, win, duration)
    print("PASS. Only a synthetic window's center pixel sampled. No images written.")


if __name__ == "__main__":
    main()
