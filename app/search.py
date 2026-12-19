"""全局搜索：Ctrl+Alt+Space 唤出一个小输入框，输入即过滤，回车启动。

为什么不用 Qt 自己的快捷键：分区栏窗口不是常驻焦点，全局热键必须走
RegisterHotKey + 原生消息钩子（WM_HOTKEY 只会送到注册它的线程消息队列）。
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, QPoint, QRect, QSize, Qt
from PySide6.QtGui import QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QVBoxLayout,
)

from .i18n import tr
from .icons import screen_dpr
from .panels import MotionList, Reveal

user32 = ctypes.WinDLL("user32", use_last_error=True)

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20

HOTKEY_ID = 0xB210


class HotkeyFilter(QAbstractNativeEventFilter):
    """把 WM_HOTKEY 翻译成一个普通回调。"""

    def __init__(self, callback) -> None:
        super().__init__()
        self._callback = callback

    def nativeEventFilter(self, event_type, message):  # noqa: N802 (Qt 命名)
        try:
            msg = wt.MSG.from_address(int(message))
        except Exception:
            return False
        if msg.message == WM_HOTKEY and (
                msg.wParam == HOTKEY_ID or MODE_HOTKEY <= msg.wParam < MODE_HOTKEY + 9):
            try:
                self._callback(int(msg.wParam))
            except Exception:
                pass
            return True
        return False


def register_search_hotkey() -> bool:
    """注册 Ctrl+Alt+Space；被别的程序占用时返回 False（不报错，只是没热键）。"""
    try:
        return bool(
            user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, VK_SPACE)
        )
    except Exception:
        return False


def unregister_search_hotkey() -> None:
    try:
        user32.UnregisterHotKey(None, HOTKEY_ID)
    except Exception:
        pass


class SearchDialog(QDialog):
    """一个飘在屏幕中间的搜索框，长得像 macOS 的 Spotlight 缩小版。"""

    def __init__(self, theme: dict, icons, parent=None) -> None:
        super().__init__(parent, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self._theme = theme
        self._icons = icons
        self._entries: list[tuple[str, str, object, str]] = []   # (名称, 路径, AppItem, 分区色)
        self._picked = None

        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedWidth(520)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self.card = QFrame(self)
        self.card.setObjectName("card")
        outer.addWidget(self.card)

        lay = QVBoxLayout(self.card)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)

        self.edit = QLineEdit(self.card)
        self.edit.setPlaceholderText(tr("搜索程序…   （回车启动，Esc 关闭）"))
        self.edit.textChanged.connect(self._refresh)
        self.edit.returnPressed.connect(self._accept_current)
        lay.addWidget(self.edit)

        self.list = MotionList(self.card)
        self.reveal = Reveal(self, "palette")
        self.list.setIconSize(QSize(22, 22))
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.itemActivated.connect(lambda _i: self._accept_current())
        self.list.setFixedHeight(150)
        lay.addWidget(self.list)

        self.empty = QLabel(tr("没有匹配的程序"), self.card)
        self.empty.setObjectName("empty")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.hide()
        lay.addWidget(self.empty)

        self._apply_style()

        # 键盘上下移动交给列表，输入框保持焦点
        self.edit.installEventFilter(self)

    # ------------------------------------------------------------------ #
    def _apply_style(self) -> None:
        t = self._theme
        self.setStyleSheet(
            f"""
            QFrame#card {{
                background: {t['bg']};
                border: 1px solid {t['border']};
                border-radius: 14px;
            }}
            QLineEdit {{
                background: transparent;
                border: none;
                color: {t['fg']};
                font-family: "{t['font']}";
                font-size: 15px;
                padding: 4px 2px;
            }}
            QListWidget {{
                background: transparent;
                border: none;
                color: {t['fg']};
                font-family: "{t['font']}";
                font-size: 12px;
                outline: none;
            }}
            QListWidget::item {{ padding: 5px 6px; border-radius: 7px; }}
            QListWidget::item:selected {{ background: {t['hover']}; color: {t['fg']}; }}
            QLabel#empty {{ color: {t['muted']}; font-size: 12px; }}
            QScrollBar:vertical {{ width: 8px; background: transparent; }}
            QScrollBar::handle:vertical {{ background: {t['border']}; border-radius: 4px; min-height: 20px; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
            QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
            """
        )

    # ------------------------------------------------------------------ #
    def load(self, zones, theme: dict | None = None) -> None:
        """每次唤出前重建候选列表：配置可能刚被改过。"""
        if theme is not None:
            self._theme = theme
            self._apply_style()
        self._entries = []
        for zone in zones:
            for app in zone.apps:
                self._entries.append((app.name, app.path, app, zone.color))
        self._picked = None
        self.edit.blockSignals(True)
        self.edit.clear()
        self.edit.blockSignals(False)
        self._refresh("")

    def _refresh(self, text: str) -> None:
        query = (text or "").strip().lower()
        self.list.clear()
        dpr = screen_dpr()
        shown = 0
        for name, path, app, color in self._entries:
            haystack = f"{name} {path}".lower()
            if query and query not in haystack:
                continue
            item = QListWidgetItem(QIcon(self._icons.pixmap(path, 22, dpr, color, custom=app.icon)), name)
            item.setData(Qt.UserRole, app)
            item.setToolTip(path)
            self.list.addItem(item)
            shown += 1
            if shown >= 60:
                break
        if shown:
            self.list.setCurrentRow(0)
        self.list.setVisible(bool(shown))
        self.empty.setVisible(not shown)
        # 高度跟着结果条数走，别留一大片空白
        height = max(30, self.list.sizeHintForRow(0)) if shown else 0
        self.list.setFixedHeight(min(6, shown) * height + (2 if shown else 0))
        self.adjustSize()
        self.list.reveal_rows()

    def showEvent(self, event):
        super().showEvent(event)
        self.reveal.open()

    def _accept_current(self) -> None:
        item = self.list.currentItem()
        if item is None:
            return
        self._picked = item.data(Qt.UserRole)
        self.accept()

    def picked(self):
        return self._picked

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.edit and event.type() == QEvent.KeyPress:
            key = event.key()
            if key in (Qt.Key_Down, Qt.Key_Up):
                row = self.list.currentRow()
                step = 1 if key == Qt.Key_Down else -1
                if self.list.count():
                    self.list.setCurrentRow(max(0, min(self.list.count() - 1, row + step)))
                return True
            if key == Qt.Key_Escape:
                self.reject()
                return True
        return super().eventFilter(obj, event)

    def open_at_center(self) -> None:
        screen = QGuiApplication.screenAt(self.parent().geometry().center()) if self.parent() else None
        screen = screen or QGuiApplication.primaryScreen()
        area = screen.availableGeometry() if screen else QRect(0, 0, 800, 600)
        self.adjustSize()
        x = area.x() + (area.width() - self.width()) // 2
        y = area.y() + int(area.height() * 0.28)
        self.move(QPoint(x, y))
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus(Qt.OtherFocusReason)
        self.edit.selectAll()


MODE_HOTKEY = 0xB220


def bind_modes(count):
    """只在设置中明确开启时申请。单个键冲突不影响其余工作模式。"""
    taken = set()
    for index in range(min(9, count)):
        if user32.RegisterHotKey(None, MODE_HOTKEY + index, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT,
                                 ord("1") + index):
            taken.add(index)
    return taken


def unbind_modes(taken):
    for index in taken:
        user32.UnregisterHotKey(None, MODE_HOTKEY + index)
