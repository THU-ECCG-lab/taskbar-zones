"""按设备像素比矢量绘制的小图标。"""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF

CHOICES = (
    ("book", ("research", "reading", "study", "科研", "文献", "论文", "学习", "阅读")),
    ("chart", ("trade", "market", "stock", "review", "data", "交易", "行情", "股票", "复盘", "数据")),
    ("code", ("development", "coding", "code", "terminal", "开发", "编程", "代码", "命令", "终端")),
    ("play", ("media", "entertainment", "music", "game", "影音", "娱乐", "音乐", "游戏")),
    ("folder", ("office", "files", "folder", "办公", "文件", "材料")),
    ("chat", ("chat", "messages", "social", "聊天", "社交", "消息", "通讯")),
    ("grid", ("apps", "everyday", "tools", "system", "应用", "日常", "工具", "系统")),
    ("star", ("favorites", "pinned", "收藏", "常用", "置顶")),
)


def guess(name):
    name = name.casefold()
    return next((key for key, words in CHOICES if any(w in name for w in words)), "stack")


def draw(p: QPainter, kind: str, rect: QRectF, color):
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    p.translate(rect.topLeft())
    p.scale(rect.width()/20., rect.height()/20.)
    p.setPen(QPen(QColor(color), 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)

    def line(*pairs):
        p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in pairs]))

    if kind == "book":
        line((10, 5), (4, 3), (2, 3), (2, 15), (5, 15), (10, 17), (15, 15), (18, 15), (18, 3),
             (16, 3), (10, 5), (10, 17))
    elif kind == "code":
        line((6, 5), (1, 10), (6, 15))
        line((14, 5), (19, 10), (14, 15))
        line((12, 2), (8, 18))
    elif kind == "chart":
        line((2, 3), (2, 17), (18, 17))
        line((5, 12), (10, 7), (13, 10), (18, 4))
        line((14, 4), (18, 4), (18, 8))
    elif kind == "folder":
        line((2, 5), (2, 16), (18, 16), (18, 6), (10, 6), (8, 4), (2, 4), (2, 5))
    elif kind == "play":
        p.drawEllipse(QRectF(2, 2, 16, 16))
        line((8, 7), (13, 10), (8, 13), (8, 7))
    elif kind == "grid":
        for x in (2., 11.):
            for y in (2., 11.):
                p.drawRoundedRect(QRectF(x, y, 6., 6.), 1.5, 1.5)
    elif kind == "star":
        line((10, 2), (13, 7), (18, 8), (14, 12), (15, 18), (10, 15), (5, 18),
             (6, 12), (2, 8), (7, 7), (10, 2))
    elif kind == "chat":
        path = QPainterPath()
        path.moveTo(5, 14)
        path.cubicTo(-2, 8, 4, 3, 10, 3)
        path.cubicTo(22, 3, 20, 16, 10, 15)
        path.lineTo(5, 18)
        path.closeSubpath()
        p.drawPath(path)
        line((7, 9), (13, 9))
    else:
        line((2, 6), (10, 2), (18, 6), (10, 10), (2, 6))
        line((2, 10), (10, 14), (18, 10))
        line((2, 14), (10, 18), (18, 14))
    p.restore()
