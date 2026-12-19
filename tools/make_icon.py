"""生成 app.ico（多尺寸）。

图标画的是分区栏本身：圆角底板上三条不同高度的彩色竖条，
对应「分区」这个概念，16px 下也能认出来。

用法： venv\\Scripts\\python.exe tools\\make_icon.py
输出： 项目根目录 app.ico
"""

from __future__ import annotations

import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QBuffer, QByteArray, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPainterPath  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)
BARS = (
    (0.26, 0.36, "#3B82F6"),  # 蓝
    (0.47, 0.50, "#10B981"),  # 绿
    (0.68, 0.44, "#F59E0B"),  # 橙
)


def _render(size: int) -> QImage:
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)

    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, True)

    # 圆角底板
    plate = QPainterPath()
    inset = max(1.0, size * 0.03)
    plate.addRoundedRect(
        QRectF(inset, inset, size - inset * 2, size - inset * 2),
        size * 0.22,
        size * 0.22,
    )
    painter.fillPath(plate, QColor("#FFFFFF"))
    painter.setPen(QColor("#C9D2DE"))
    painter.drawPath(plate)

    # 三条竖条：底部对齐，高度按比例
    band_w = size * 0.14
    radius = band_w / 2
    bottom = size * 0.76
    for left_ratio, height_ratio, color in BARS:
        left = size * left_ratio
        top = bottom - size * height_ratio
        path = QPainterPath()
        path.addRoundedRect(QRectF(left, top, band_w, bottom - top), radius, radius)
        painter.fillPath(path, QColor(color))

    painter.end()
    return img


def _png_bytes(img: QImage) -> bytes:
    # 注意：QByteArray 必须保持引用，塞临时对象进 QBuffer 会触发崩溃
    store = QByteArray()
    buf = QBuffer(store)
    buf.open(QBuffer.WriteOnly)
    img.save(buf, "PNG")
    buf.close()
    return bytes(store)


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)  # noqa: F841

    payloads = [(s, _png_bytes(_render(s))) for s in SIZES]

    # ICO 容器：头 6 字节 + 每张图 16 字节目录项 + PNG 数据
    header = struct.pack("<HHH", 0, 1, len(payloads))
    entries = b""
    offset = 6 + 16 * len(payloads)
    for size, data in payloads:
        entries += struct.pack(
            "<BBBBHHII",
            0 if size >= 256 else size,   # 宽（256 记 0）
            0 if size >= 256 else size,   # 高
            0,                            # 调色板
            0,                            # 保留
            1,                            # 色彩平面
            32,                           # 位深
            len(data),
            offset,
        )
        offset += len(data)

    out = os.path.join(ROOT, "app.ico")
    with open(out, "wb") as fp:
        fp.write(header + entries + b"".join(d for _, d in payloads))

    print(f"已生成 {out}（{os.path.getsize(out) / 1024:.1f} KB，{len(payloads)} 个尺寸）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
