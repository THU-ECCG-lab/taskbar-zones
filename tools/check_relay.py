"""快速切换自建纯色窗口，核验中转首帧来源、单占用与释放。不会读取桌面或个人窗口。"""
from __future__ import annotations

import ctypes as c
import os
from pathlib import Path
import sys
import time
from contextlib import ExitStack

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QWidget
from PySide6.QtTest import QTest

from app import winapi
from app.d3d import BGRA8, P, U, ref
from app.gpu_genie import Relay


class Probe:
    def __init__(self, gpu):
        self.gpu, self.color = gpu, None

    def copy(self, texture, w, h):
        # 只将专用纯色测试纹理正中央的一个像素传回 CPU。
        x, y = w//2, h//2
        desc = (U*11)(1, 1, 1, 1, BGRA8, 1, 0, 3, 0, 0x20000, 0)
        with self.gpu.device.get(5, (P, P), ref(desc), None) as small:
            ctx = self.gpu.context
            box = (U*6)(x, y, 0, x+1, y+1, 1)
            ctx.call(46, (P, U, U, U, U, P, U, P), small.ptr, 0, 0, 0, 0,
                     texture.ptr, 0, ref(box), result=None)
            result = (P*2)()
            ctx.invoke(14, (P, U, U, U, P), small.ptr, 0, 1, 0, ref(result))
            try:
                b, g, r, a = c.string_at(result[0], 4)
                self.color = (r, g, b, a)
            finally:
                ctx.call(15, (P, U), small.ptr, 0, result=None)


def main():
    winapi.init_dpi_awareness()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    colors = ("#224ee5", "#dc8938", "#06996c")
    forms = []
    with ExitStack() as s:
        for i, color in enumerate(colors):
            w = QWidget()
            w.setWindowTitle(f"TaskbarZones Relay Fixture {i+1}")
            w.setStyleSheet(f"background-color: {color};")
            w.setAttribute(Qt.WA_ShowWithoutActivating)
            w.setGeometry(175+i*130, 155+i*90, 290+i*175, 240+i*40)
            w.show()
            forms.append(w)
            s.callback(w.close)
        QTest.qWait(360)
        for w in forms:
            w.showMinimized()
        relay = Relay(1024, 740, -8200, -8600)
        s.callback(relay.close)
        QTest.qWait(400)
        times = []
        for index in range(18):
            i = index % len(colors)
            source = int(forms[i].winId())
            start = time.perf_counter()
            preview = relay.begin(source, os.getpid())
            assert preview, index
            sink = Probe(relay.gpu)
            assert not relay.begin(int(forms[i-1].winId()), os.getpid())
            while time.perf_counter() - start < .18:
                if relay.receive(preview, sink):
                    break
                QTest.qWait(1)
            times.append(round(1000 * (time.perf_counter() - start), 2))
            relay.release(preview)
            assert not relay.preview and not preview.handle
            expected = QColor(colors[i]).getRgb()
            assert sink.color and max(abs(a-b) for a, b in zip(sink.color, expected)) <= 2, (
                index, sink.color, expected)
            assert relay.begin(int(forms[i-1].winId()), os.getpid()) is None
            QTest.qWait(62 + (index % 5) * 17)
        print("Correct sources", len(times), "of", len(times), "ms", times)
        relay.close()
        assert not relay.hwnd and not relay.capture and not relay.gpu
    print("PASS. Only RGB fixture centers sampled, no image files created.")


if __name__ == "__main__":
    main()
