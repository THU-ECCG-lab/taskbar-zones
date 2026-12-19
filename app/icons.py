"""应用图标：高分辨率提取 + 内存缓存 + 字母兜底。

性能上只关心「重建分区栏时别卡」：同一个路径只提取一次。
"""

from __future__ import annotations

import base64
import os
from collections import OrderedDict

from PySide6.QtCore import QFileInfo, QRectF, Qt, QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QColor, QFont, QGuiApplication, QIcon, QImage, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import QFileIconProvider

from .i18n import tr
from .theme import FONT
from . import winapi
from .config import MAX_ICON

# 系统协议本身没有可提取的文件图标。优先使用已注册的应用图标，再试系统文件。
_PROTOCOL_ICONS = {
    "ms-settings:": (r"shell:AppsFolder\windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel",
                     r"%SystemRoot%\ImmersiveControlPanel\SystemSettings.exe", tr("设")),
    "ms-screenclip:": (r"shell:AppsFolder\Microsoft.ScreenSketch_8wekyb3d8bbwe!App",
                       r"%SystemRoot%\System32\SnippingTool.exe", tr("截")),
}

MAX_CACHE = 160   # 150% 缩放时每个图标还有 2 份（逻辑/物理）尺寸，别无限堆


def screen_dpr(screen=None) -> float:
    """目标屏的缩放比，用来提取足够清晰的图标位图。"""
    screen = screen or QGuiApplication.primaryScreen()
    return float(screen.devicePixelRatio()) if screen else 1.0


def encode_icon(path):
    """只嵌入解码后重新缩放的本地图像，导入端无需访问原图路径。"""
    if os.path.getsize(path) > 16 * 1024 * 1024:
        raise ValueError(tr("请选择小于 16 MB 的图像"))
    reader = QImageReader(path)
    reader.setAutoTransform(True)
    if bytes(reader.format()).lower() not in (b"png", b"ico", b"bmp", b"jpeg", b"jpg", b"webp"):
        raise ValueError(tr("请选择 PNG、ICO、JPEG、WebP 或 BMP 图像"))
    size = reader.size()
    if size.isEmpty() or max(size.width(), size.height()) > 8192:
        raise ValueError(tr("图像尺寸无效或超过 8192 像素"))
    if bytes(reader.format()).lower() == b"ico":
        img = QIcon(path).pixmap(256, 256).toImage()
    else:
        reader.setScaledSize(size.scaled(256, 256, Qt.KeepAspectRatio))
        img = reader.read()
    if img.isNull():
        raise ValueError(tr("无法读取图像"))
    if img.width() != img.height():
        square = QImage(256, 256, QImage.Format_ARGB32_Premultiplied)
        square.fill(Qt.transparent)
        p = QPainter(square)
        p.drawImage((256-img.width())//2, (256-img.height())//2, img)
        p.end()
        img = square
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.WriteOnly)
    if not img.save(buf, "PNG"):
        raise ValueError(tr("无法转换图标"))
    buf.close()
    encoded = bytes(data.toBase64()).decode("ascii")
    if len(encoded) > MAX_ICON:
        raise ValueError(tr("图标数据过大"))
    return encoded


def decode_icon(data):
    if not data or len(data) > MAX_ICON:
        return None
    try:
        raw = base64.b64decode(data, validate=True)
        if not raw.startswith(b"\x89PNG\r\n\x1a\n") or raw[12:16] != b"IHDR":
            return None
        if not all(0 < int.from_bytes(raw[i:i+4], "big") <= 256 for i in (16, 20)):
            return None
        image = QImage.fromData(raw, "PNG")
        return image if not image.isNull() else None
    except (ValueError, TypeError, OverflowError):
        return None


class IconProvider:
    def __init__(self) -> None:
        # LRU：改图标尺寸会生成新的 key，不设上限的话长时间运行会越吃越多显存
        self._cache: OrderedDict[tuple, QPixmap] = OrderedDict()
        self._fallback = QFileIconProvider()

    # ------------------------------------------------------------------ #
    def pixmap(self, path: str, logical_size: int, dpr: float = 2.0, color: str = "#4C8DFF",
               *, custom="", zoom=1.) -> QPixmap:
        px = min(512, max(16, int(round(logical_size * dpr * zoom))))
        key = (os.path.normcase(path), logical_size, px, color, custom)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return cached

        image = decode_icon(custom)
        if image is not None:
            pix = QPixmap.fromImage(image.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            pix.setDevicePixelRatio(px / logical_size)
        else:
            pix = self._load(path, px, logical_size, color)
        self._cache[key] = pix
        while len(self._cache) > MAX_CACHE:
            self._cache.popitem(last=False)
        return pix

    def cache_size(self) -> int:
        return len(self._cache)

    def letter_tile(self, text: str, logical_size: int, dpr: float, color: str) -> QPixmap:
        px = max(16, int(round(logical_size * dpr)))
        pix = QPixmap(px, px)
        pix.setDevicePixelRatio(dpr)
        pix.fill(Qt.transparent)

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)
        base = QColor(color)
        fill = QColor(base)
        fill.setAlpha(38)
        painter.setBrush(fill)
        painter.setPen(Qt.NoPen)
        radius = logical_size * 0.28
        painter.drawRoundedRect(QRectF(0, 0, logical_size, logical_size), radius, radius)

        letter = (text or "?").strip()[:1].upper()
        font = QFont(FONT)
        font.setPixelSize(int(logical_size * 0.52))
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(color))
        painter.drawText(QRectF(0, 0, logical_size, logical_size), Qt.AlignCenter, letter)
        painter.end()
        return pix

    # ------------------------------------------------------------------ #
    def _load(self, path: str, px: int, logical_size: int, color: str) -> QPixmap:
        expanded = os.path.expandvars(path)
        # 快捷方式的图标带小箭头，优先按目标程序取图标
        source = expanded
        if expanded.lower().endswith(".lnk") and os.path.exists(expanded):
            target = winapi.resolve_shortcut(expanded)
            if target:
                target = os.path.expandvars(target)
                if os.path.exists(target):
                    source = target

        protocol = _PROTOCOL_ICONS.get(source.casefold())
        if protocol:
            source = protocol[0]
        image = winapi.packaged_item(source, 256) if source.lower().startswith("shell:appsfolder") else None
        if protocol and image is None:
            source = os.path.expandvars(protocol[1])
        if image is None and source and os.path.exists(source):
            image = winapi.extract_large_icon(source, 256)
            if image is None or image.isNull():
                image = None

        if image is None and expanded and os.path.exists(expanded):
            qicon = self._fallback.icon(QFileInfo(expanded))
            if not qicon.isNull():
                pix = qicon.pixmap(px, px)
                if not pix.isNull():
                    if pix.width() != px or pix.height() != px:
                        pix = pix.scaled(px, px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                    pix.setDevicePixelRatio(px / logical_size)
                    return pix

        if image is None:
            name = protocol[2] if protocol else os.path.splitext(os.path.basename(expanded.rstrip("\\/")))[0] or "?"
            return self.letter_tile(name, logical_size, px / logical_size, color)

        scaled = image.scaled(
            px,
            px,
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        result = QPixmap.fromImage(scaled)
        result.setDevicePixelRatio(px / logical_size)
        return result

    def icon_for(self, app_path: str, name: str, logical_size: int, dpr: float, color: str) -> QIcon:
        return QIcon(self.pixmap(app_path, logical_size, dpr, color))
