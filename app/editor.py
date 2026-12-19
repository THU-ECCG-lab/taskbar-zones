"""分区编辑器：增删分区、改名、换色、调整软件归属。

所有修改都作用在配置副本上，点「保存」才写回 config.json，
点「取消」就什么都不改。
"""

from __future__ import annotations

import copy
import os

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QColorDialog,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .i18n import tr
from .config import AppItem, Config, Zone, ZONE_COLORS, GLYPHS
from . import importer, effects, theme as palettes
from .preferences import SettingsPages, combo
from .icons import screen_dpr, encode_icon, decode_icon
from .controls import NumberStepper, PillTabs, SaveButton, Toggle
from .panels import MotionList


class AppEditDialog(QDialog):
    """单个应用的名称 / 路径 / 参数。"""

    def __init__(self, app: AppItem, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("编辑应用"))
        self.setMinimumWidth(520)
        self._app = app
        self._icon = app.icon

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(9)

        self.name_edit = QLineEdit(app.name)
        self.path_edit = QLineEdit(app.path)
        self.args_edit = QLineEdit(app.args)

        browse = QPushButton(tr("浏览…"))
        browse.clicked.connect(self._browse)
        path_row = QHBoxLayout()
        path_row.addWidget(self.path_edit, 1)
        path_row.addWidget(browse)

        for label, widget in ((tr("显示名称"), self.name_edit), (tr("程序 / 快捷方式"), path_row), (tr("启动参数（可选）"), self.args_edit)):
            layout.addWidget(QLabel(label))
            if isinstance(widget, QHBoxLayout):
                layout.addLayout(widget)
            else:
                layout.addWidget(widget)

        hint = QLabel(tr("支持 .exe / .lnk / .url / .bat / 文件夹，也支持 shell: 与 ms-settings: 之类协议。"))
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #7A8291; font-size: 11px;")
        layout.addWidget(hint)

        icon_row = QHBoxLayout()
        self.icon_sample = QLabel()
        self.icon_sample.setFixedSize(44, 44)
        self.icon_sample.setAlignment(Qt.AlignCenter)
        self._show_icon()
        choose_icon = QPushButton(tr("选择自定义图标…"))
        choose_icon.clicked.connect(self._choose_icon)
        clear_icon = QPushButton(tr("恢复程序图标"))
        clear_icon.clicked.connect(self._clear_icon)
        icon_row.addWidget(self.icon_sample)
        icon_row.addWidget(choose_icon)
        icon_row.addWidget(clear_icon)
        icon_row.addStretch()
        layout.addLayout(icon_row)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton(tr("取消"))
        cancel.clicked.connect(self.reject)
        ok = QPushButton(tr("确定"))
        ok.setDefault(True)
        ok.clicked.connect(self._accept)
        buttons.addWidget(cancel)
        buttons.addWidget(ok)
        layout.addSpacing(4)
        layout.addLayout(buttons)

    def _show_icon(self):
        image = decode_icon(self._icon)
        if image is not None:
            pix = QPixmap.fromImage(image)
            self.icon_sample.setPixmap(pix.scaled(38, 38, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        else:
            self.icon_sample.setText(tr("默认"))

    def _choose_icon(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("选择程序图标"), os.path.expanduser("~"),
                                              tr("图标 (*.png *.ico *.jpg *.jpeg *.bmp *.webp)"))
        if path:
            try:
                self._icon = encode_icon(path)
                self._show_icon()
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, tr("无法更换图标"), str(exc))

    def _clear_icon(self):
        self._icon = ""
        self._show_icon()

    def _browse(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr("选择程序"),
            os.environ.get("ProgramFiles", "C:\\Program Files"),
            tr("程序 (*.exe *.lnk *.bat *.cmd *.url);;所有文件 (*.*)"),
        )
        if path:
            self.path_edit.setText(os.path.normpath(path))
            if not self.name_edit.text().strip():
                self.name_edit.setText(os.path.splitext(os.path.basename(path))[0])

    def _accept(self) -> None:
        if not self.path_edit.text().strip():
            QMessageBox.warning(self, tr("缺少路径"), tr("请填写程序路径。"))
            return
        self.accept()

    def result_app(self) -> AppItem:
        name = self.name_edit.text().strip() or os.path.splitext(os.path.basename(self.path_edit.text()))[0]
        return AppItem(name=name, path=self.path_edit.text().strip(), args=self.args_edit.text().strip(), icon=self._icon)


class EditorDialog(SettingsPages, QDialog):
    preview_minimize = Signal()

    def __init__(self, config: Config, icons, theme: dict, parent=None, on_preview=None, on_save=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("分区栏设置"))
        self.setMinimumSize(640, 388)
        screen = parent._screen() if hasattr(parent, "_screen") else self.screen()
        area = (screen or QGuiApplication.primaryScreen()).availableGeometry()
        self.resize(min(962, area.width()-40), min(695, area.height()-70))
        self.move(area.center() - self.rect().center())
        self.icons = icons
        self.theme = dict(theme)
        self.cfg: Config = copy.deepcopy(config)
        self._current_zone_id: str | None = None
        self._on_preview = on_preview
        self._on_save = on_save
        self._save_timer = QTimer(self, singleShot=True)
        self._save_timer.timeout.connect(self._finish_save)

        # 拖滑块时不要每一格都重建整条栏，攒 70ms 再刷新一次
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.timeout.connect(self._emit_preview)

        self._build_ui()
        self._apply_style()
        self._refresh_zones(select=0)
        self._sync_look_widgets()

    # ------------------------------------------------------------------ #
    @staticmethod
    def _flex_page(page):
        # 小工作区只滚动页内内容，保存和取消始终在固定页脚。
        view = QScrollArea()
        view.setWidgetResizable(True)
        view.setFrameShape(QFrame.NoFrame)
        page.setMinimumSize(768, 375)
        page.setObjectName("lookBody")
        view.setWidget(page)
        return view

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 14)
        root.setSpacing(12)

        head = QHBoxLayout()
        title = QLabel(tr("分区栏设置"))
        title.setObjectName("title")
        self.active_label = QLabel()
        self.active_label.setTextFormat(Qt.PlainText)
        self.active_label.setObjectName("subtitle")
        head.addWidget(title)
        head.addStretch()
        head.addWidget(self.active_label)
        root.addLayout(head)

        self.tabs = QTabWidget()
        self.tabs.setTabBar(PillTabs(self.theme))
        root.addWidget(self.tabs, 1)

        zones_page = QWidget()
        body = QHBoxLayout(zones_page)
        body.setContentsMargins(0, 10, 0, 0)
        body.setSpacing(14)
        self.tabs.addTab(self._flex_page(zones_page), tr("分区与程序"))

        # ---- 左：分区 ----
        left = QFrame()
        left.setObjectName("panel")
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(12, 12, 12, 12)
        left_lay.setSpacing(8)
        left_lay.addWidget(self._section_label(tr("分区")))

        self.zone_list = MotionList()
        self.zone_list.setIconSize(QSize(14, 14))
        self.zone_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.zone_list.currentItemChanged.connect(self._on_zone_changed)
        self.zone_list.itemDoubleClicked.connect(lambda _i: self._rename_zone())
        left_lay.addWidget(self.zone_list, 1)
        self.zone_glyph = combo(GLYPHS)
        self.zone_glyph.currentIndexChanged.connect(self._zone_details)
        self.zone_gap = NumberStepper(self.theme)
        self.zone_gap.setRange(-1, 48)
        self.zone_gap.setSpecialValueText(tr("全局"))
        self.zone_gap.setSuffix(" px")
        self.zone_gap.valueChanged.connect(self._zone_details)
        self.zone_collapsed = Toggle(tr("折叠这个分区"))
        self.zone_collapsed.toggled.connect(self._zone_details)
        zone_meta = QGridLayout()
        zone_meta.addWidget(QLabel(tr("分区图标")), 0, 0)
        zone_meta.addWidget(self.zone_glyph, 0, 1)
        zone_meta.addWidget(QLabel(tr("分区后间距")), 1, 0)
        zone_meta.addWidget(self.zone_gap, 1, 1)
        zone_meta.addWidget(self.zone_collapsed, 2, 0, 1, 2)
        left_lay.addLayout(zone_meta)

        left_btns = QHBoxLayout()
        left_btns.setSpacing(6)
        for text, slot in ((tr("新建"), self._add_zone), (tr("重命名"), self._rename_zone), (tr("颜色"), self._pick_color)):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            left_btns.addWidget(btn)
        left_lay.addLayout(left_btns)

        order_btns = QHBoxLayout()
        order_btns.setSpacing(6)
        for text, slot in ((tr("↑ 上移"), lambda: self._move_zone(-1)), (tr("↓ 下移"), lambda: self._move_zone(1))):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            order_btns.addWidget(btn)
        remove = QPushButton(tr("删除分区"))
        remove.setObjectName("danger")
        remove.clicked.connect(self._remove_zone)
        order_btns.addWidget(remove)
        left_lay.addLayout(order_btns)
        body.addWidget(left, 4)

        # ---- 右：应用 ----
        right = QFrame()
        right.setObjectName("panel")
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(12, 12, 12, 12)
        right_lay.setSpacing(8)

        head = QHBoxLayout()
        self.apps_title = self._section_label(tr("分区中的应用"))
        head.addWidget(self.apps_title)
        head.addStretch(1)
        right_lay.addLayout(head)

        self.app_list = MotionList()
        self.app_list.setIconSize(QSize(28, 28))
        self.app_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.app_list.itemDoubleClicked.connect(lambda _i: self._edit_app())
        right_lay.addWidget(self.app_list, 1)
        hint = QLabel(tr("双击编辑应用或更换图标。栏上可直接拖动应用和分区标签，按住 Shift 暂时锁定。"))
        hint.setObjectName("subtitle")
        hint.setWordWrap(True)
        right_lay.addWidget(hint)

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        for text, slot in ((tr("添加程序…"), self._add_app), (tr("编辑…"), self._edit_app), (tr("移动到分区…"), self._move_app_to_zone)):
            btn = QPushButton(text)
            btn.clicked.connect(slot)
            row1.addWidget(btn)
        right_lay.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        for text, slot in (("↑", lambda: self._move_app(-1)), ("↓", lambda: self._move_app(1))):
            btn = QPushButton(text)
            btn.setFixedWidth(44)
            btn.clicked.connect(slot)
            row2.addWidget(btn)
        row2.addStretch(1)
        remove_app = QPushButton(tr("从分区移除"))
        remove_app.setObjectName("danger")
        remove_app.clicked.connect(self._remove_app)
        row2.addWidget(remove_app)
        right_lay.addLayout(row2)
        body.addWidget(right, 6)

        self.tabs.addTab(self._build_look_page(), tr("外观"))
        self.tabs.addTab(self._build_motion_page(), tr("动效"))
        self.tabs.addTab(self._flex_page(self._build_modes_page()), tr("工作模式与备份"))
        self.tabs.addTab(self._build_system_page(), tr("系统"))
        self.tabs.currentChanged.connect(lambda idx: self._refresh_modes() if idx == 3 else None)

        # ---- 底部 ----
        footer = QHBoxLayout()
        footer.setSpacing(8)
        import_btn = QPushButton(tr("从任务栏导入"))
        import_btn.clicked.connect(self._import_from_taskbar)
        reset_btn = QPushButton(tr("重置当前分区"))
        reset_btn.clicked.connect(self._reset_default)
        footer.addWidget(import_btn)
        footer.addWidget(reset_btn)
        footer.addStretch(1)

        cancel = QPushButton(tr("取消"))
        cancel.clicked.connect(self.reject)
        self.save_button = SaveButton()
        self.save_button.clicked.connect(self._save)
        self._lock_on_save = [self.tabs, cancel, import_btn, reset_btn]
        footer.addWidget(cancel)
        footer.addWidget(self.save_button)
        root.addLayout(footer)

    # ------------------------------------------------------------------ #
    # 外观页
    # ------------------------------------------------------------------ #
    def _emit_preview(self) -> None:
        target = palettes.get_theme(self.cfg.bar.theme, self.cfg.bar.skin)
        if self.theme != target:
            self.theme.update(target)
            self._apply_style()
        if self._on_preview is not None:
            self._on_preview(copy.deepcopy(self.cfg))

    def _section_label(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setObjectName("section")
        return label

    # ------------------------------------------------------------------ #
    def _apply_style(self) -> None:
        t = self.theme
        self.setStyleSheet(
            f"""
            QScrollArea, QWidget#lookBody {{ background: transparent; }}
            QLabel#groupHead {{ font-size: 13px; font-weight: 600; }}
            QDialog {{ background: {t['bg']}; }}
            QLabel {{ color: {t['fg']}; font-family: "{t['font']}"; font-size: 12px; }}
            QLabel#title {{ font-size: 17px; font-weight: 600; }}
            QLabel#subtitle {{ color: {t['muted']}; font-size: 11px; }}
            QLabel#section {{ color: {t['muted']}; font-size: 11px; font-weight: 600; }}
            QFrame#panel {{
                background: {t['soft']};
                border: 1px solid {t['border']};
                border-radius: 12px;
            }}
            QListWidget {{
                background: transparent;
                color: {t['fg']};
                border: 1px solid {t['border']};
                border-radius: 8px;
                padding: 4px;
                font-family: "{t['font']}";
                font-size: 12px;
            }}
            QListWidget::item {{ padding: 6px 4px; border-radius: 6px; }}
            QListWidget::item:selected {{ background: {t['hover']}; color: {t['fg']}; }}
            QPushButton {{
                background: {t['hover']};
                color: {t['fg']};
                border: 1px solid {t['border']};
                border-radius: 7px;
                padding: 6px 12px;
                font-family: "{t['font']}";
                font-size: 12px;
            }}
            QPushButton:hover {{ background: {t['pressed']}; }}
            QPushButton:disabled {{ color: {t['muted']}; }}
            QPushButton#primary {{
                background: #2F6FED; color: #FFFFFF; border: 1px solid #2F6FED;
                font-weight: 600;
            }}
            QPushButton#primary:hover {{ background: #3B7CF7; }}
            QPushButton#danger {{ color: #E0574A; }}
            QLineEdit {{
                background: {t['soft']};
                color: {t['fg']};
                border: 1px solid {t['border']};
                border-radius: 7px;
                padding: 6px 8px;
                font-family: "{t['font']}";
            }}
            QScrollBar:vertical {{ width: 10px; background: transparent; }}
            QScrollBar::handle:vertical {{ background: {t['border']}; border-radius: 5px; min-height: 24px; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
            QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}

            QTabWidget::pane {{
                border: 1px solid {t['border']};
                border-radius: 10px;
                background: transparent;
                top: -1px;
            }}
            QTabBar::tab {{
                background: transparent;
                color: {t['muted']};
                border: 1px solid transparent;
                border-bottom: none;
                border-top-left-radius: 8px;
                border-top-right-radius: 8px;
                padding: 7px 18px;
                margin-right: 4px;
                font-family: "{t['font']}";
                font-size: 12px;
            }}
            QTabBar::tab:selected {{
                background: {t['soft']};
                color: {t['fg']};
                border-color: {t['border']};
                font-weight: 600;
            }}
            QTabBar::tab:hover {{ color: {t['fg']}; }}

            QLabel#value {{ color: {t['muted']}; font-size: 11px; }}

            QSlider::groove:horizontal {{
                height: 4px;
                background: {t['border']};
                border-radius: 2px;
            }}
            QSlider::sub-page:horizontal {{
                height: 4px;
                background: #2F6FED;
                border-radius: 2px;
            }}
            QSlider::handle:horizontal {{
                width: 14px;
                height: 14px;
                margin: -6px 0;
                border-radius: 7px;
                background: #FFFFFF;
                border: 1px solid {t['border']};
            }}
            QSlider::handle:horizontal:hover {{ border-color: #2F6FED; }}
            QSlider::sub-page:horizontal:disabled {{ background: {t['border']}; }}

            QCheckBox {{ color: {t['fg']}; font-size: 12px; spacing: 8px; }}
            QCheckBox::indicator {{
                width: 35px; height: 21px; border: none;
                background: transparent; image: none;
            }}
            QSpinBox {{
                background: {t['soft']};
                color: {t['fg']};
                border: 1px solid {t['border']};
                border-radius: 7px;
                padding: 4px 8px;
                font-family: "{t['font']}";
                font-size: 12px;
            }}
            QSpinBox:disabled {{ color: {t['muted']}; }}
            QComboBox {{
                background: {t['soft']};
                color: {t['fg']};
                border: 1px solid {t['border']};
                border-radius: 7px;
                padding: 4px 8px;
                min-width: 170px;
                font-family: "{t['font']}";
                font-size: 12px;
            }}
            QComboBox:disabled {{ color: {t['muted']}; }}
            QComboBox::drop-down {{ border: none; width: 23px; }}
            QComboBox::down-arrow {{ image: none; width: 0px; height: 0px; }}
            QComboBox QAbstractItemView {{
                background: {t['soft']};
                color: {t['fg']};
                border: 1px solid {t['border']};
                outline: none;
                selection-background-color: {t['hover']};
            }}
            """
        )

    # ------------------------------------------------------------------ #
    # 分区列表
    # ------------------------------------------------------------------ #
    def _zone_swatch(self, color: str) -> QIcon:
        pix = QPixmap(14, 14)
        pix.fill(Qt.transparent)
        from PySide6.QtGui import QPainter

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(1, 1, 12, 12, 4, 4)
        painter.end()
        return QIcon(pix)

    def _refresh_zones(self, select: int | None = None, zone_id: str | None = None) -> None:
        self.zone_list.blockSignals(True)
        self.zone_list.clear()
        for zone in self.cfg.zones:
            item = QListWidgetItem(self._zone_swatch(zone.color), f"{zone.name}   ({len(zone.apps)})")
            item.setData(Qt.UserRole, zone.id)
            self.zone_list.addItem(item)
        self.zone_list.blockSignals(False)

        target_row = 0
        if zone_id:
            for row in range(self.zone_list.count()):
                if self.zone_list.item(row).data(Qt.UserRole) == zone_id:
                    target_row = row
                    break
        elif select is not None and self.zone_list.count():
            target_row = max(0, min(select, self.zone_list.count() - 1))

        if self.zone_list.count():
            self.zone_list.setCurrentRow(target_row)
        self.zone_list.reveal_rows()
        self._on_zone_changed()

    def select_zone(self, zone_id: str) -> None:
        for row in range(self.zone_list.count()):
            if self.zone_list.item(row).data(Qt.UserRole) == zone_id:
                self.zone_list.setCurrentRow(row)
                break

    def _current_zone(self) -> Zone | None:
        item = self.zone_list.currentItem()
        if not item:
            return None
        return self.cfg.find_zone(item.data(Qt.UserRole))

    def _on_zone_changed(self, *_args) -> None:
        zone = self._current_zone()
        self._current_zone_id = zone.id if zone else None
        for w in (self.zone_glyph, self.zone_gap, self.zone_collapsed):
            w.setEnabled(zone is not None)
            w.blockSignals(True)
        if zone:
            self._set_control(self.zone_glyph, zone.glyph)
            self._set_control(self.zone_gap, zone.spacing)
            self._set_control(self.zone_collapsed, zone.collapsed)
        for w in (self.zone_glyph, self.zone_gap, self.zone_collapsed):
            w.blockSignals(False)
        self._refresh_apps()
        self._update_summary()

    def _zone_details(self, *_args):
        zone = self._current_zone()
        if zone:
            zone.glyph = self.zone_glyph.currentData()
            zone.spacing = self.zone_gap.value()
            zone.collapsed = self.zone_collapsed.isChecked()
            self._preview_timer.start(70)

    def _refresh_apps(self) -> None:
        zone = self._current_zone()
        self.app_list.clear()
        if not zone:
            self.apps_title.setText(tr("分区中的应用"))
            return
        title = zone.name if len(zone.name) <= 18 else zone.name[:17] + "…"
        self.apps_title.setText(tr("「{0}」中的应用", title))
        self.apps_title.setToolTip(zone.name)
        dpr = screen_dpr(self.screen())
        for app in zone.apps:
            icon = QIcon(self.icons.pixmap(app.path, 24, dpr, zone.color, custom=app.icon))
            item = QListWidgetItem(icon, app.name)
            item.setToolTip(app.path)
            item.setData(Qt.UserRole, app.path)
            self.app_list.addItem(item)
        self.app_list.reveal_rows()

    # -- 分区操作 ----------------------------------------------------------
    def _add_zone(self) -> None:
        name, ok = QInputDialog.getText(self, tr("新建分区"), tr("分区名称："))
        if not ok or not name.strip():
            return
        color = ZONE_COLORS[len(self.cfg.zones) % len(ZONE_COLORS)]
        zone = Zone(name=name.strip(), color=color)
        self.cfg.zones.append(zone)
        self._refresh_zones(zone_id=zone.id)

    def _rename_zone(self) -> None:
        zone = self._current_zone()
        if not zone:
            return
        name, ok = QInputDialog.getText(self, tr("重命名分区"), tr("分区名称："), text=zone.name)
        if ok and name.strip():
            zone.name = name.strip()
            self._refresh_zones(zone_id=zone.id)

    def _pick_color(self) -> None:
        zone = self._current_zone()
        if not zone:
            return
        color = QColorDialog.getColor(QColor(zone.color), self, tr("选择分区颜色"))
        if color.isValid():
            zone.color = color.name()
            self._refresh_zones(zone_id=zone.id)

    def _move_zone(self, delta: int) -> None:
        zone = self._current_zone()
        if not zone:
            return
        index = self.cfg.zones.index(zone)
        target = index + delta
        if 0 <= target < len(self.cfg.zones):
            self.cfg.zones[index], self.cfg.zones[target] = self.cfg.zones[target], self.cfg.zones[index]
            self._refresh_zones(zone_id=zone.id)

    def _remove_zone(self) -> None:
        zone = self._current_zone()
        if not zone:
            return
        if len(self.cfg.zones) <= 1:
            QMessageBox.information(self, tr("保留一个分区"), tr("请先添加另一个分区，或在工作模式页删除整套模式。"))
            return
        answer = QMessageBox.question(
            self,
            tr("删除分区"),
            tr("删除分区「{0}」？其中的 {1} 个程序会一并移除（系统里的程序本身不受影响）。", zone.name, len(zone.apps)),
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.cfg.zones.remove(zone)
            self._refresh_zones(select=0)

    # -- 应用操作 ----------------------------------------------------------
    def _add_app(self) -> None:
        zone = self._current_zone()
        if not zone:
            QMessageBox.information(self, tr("先建分区"), tr("请先在左侧新建或选择一个分区。"))
            return
        dialog = AppEditDialog(AppItem(name="", path=""), self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            app = dialog.result_app()
            zone.apps.append(app)
            self._refresh_zones(zone_id=zone.id)

    def _edit_app(self) -> None:
        zone = self._current_zone()
        item = self.app_list.currentItem()
        if not zone or not item:
            return
        index = self.app_list.row(item)
        dialog = AppEditDialog(zone.apps[index], self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            zone.apps[index] = dialog.result_app()
            self._refresh_zones(zone_id=zone.id)
            self.app_list.setCurrentRow(index)

    def _remove_app(self) -> None:
        zone = self._current_zone()
        item = self.app_list.currentItem()
        if not zone or not item:
            return
        index = self.app_list.row(item)
        zone.apps.pop(index)
        self._refresh_zones(zone_id=zone.id)

    def _move_app(self, delta: int) -> None:
        zone = self._current_zone()
        item = self.app_list.currentItem()
        if not zone or not item:
            return
        index = self.app_list.row(item)
        target = index + delta
        if 0 <= target < len(zone.apps):
            zone.apps[index], zone.apps[target] = zone.apps[target], zone.apps[index]
            self._refresh_zones(zone_id=zone.id)
            self.app_list.setCurrentRow(target)

    def _move_app_to_zone(self) -> None:
        zone = self._current_zone()
        item = self.app_list.currentItem()
        if not zone or not item:
            return
        names = [z.name for z in self.cfg.zones if z.id != zone.id]
        if not names:
            QMessageBox.information(self, tr("只有一个分区"), tr("先新建一个分区，才能把程序移过去。"))
            return
        name, ok = QInputDialog.getItem(self, tr("移动到分区"), tr("目标分区："), names, 0, False)
        if not ok:
            return
        target_zone = next(z for z in self.cfg.zones if z.name == name and z.id != zone.id)
        index = self.app_list.row(item)
        target_zone.apps.append(zone.apps.pop(index))
        self._refresh_zones(zone_id=zone.id)

    # -- 批量 --------------------------------------------------------------
    def _import_from_taskbar(self) -> None:
        added = importer.merge_import(self.cfg)
        self._refresh_zones(select=0)
        QMessageBox.information(self, tr("导入完成"), tr("从任务栏固定项新增 {0} 个程序（已存在的不会重复添加）。", added))

    def _reset_default(self) -> None:
        answer = QMessageBox.question(
            self, tr("重置当前分区"), tr("用内置的「常用、工具、系统」替换当前模式的分区和程序？\n"
                                 "其他模式和偏好保持不变，点击「保存」后生效。"),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.StandardButton.Yes:
            self.cfg.zones = importer.default_zones()
            self._refresh_zones(select=0)

    def _save(self) -> None:
        if self.save_button.state != "idle":
            return
        if not self.cfg.zones:
            QMessageBox.warning(self, tr("没有分区"), tr("至少保留一个分区。"))
            return
        if not self._on_save:
            self.accept()
            return
        self._preview_timer.stop()
        for widget in self._lock_on_save:
            widget.setEnabled(False)
        self.save_button.set_state("busy")
        self._save_timer.start(20)

    def _finish_save(self):
        if self.save_button.state == "done":
            self.accept()
            return
        if self._on_save(self.cfg):
            self.save_button.set_state("done")
            self._save_timer.start(effects.effect("save", self.cfg.bar).ms(330))
        else:
            self.save_button.set_state("idle")
            for widget in self._lock_on_save:
                widget.setEnabled(True)
            self._refresh_look_values()

    def reject(self):
        if self.save_button.state == "idle":
            super().reject()

    def result_config(self) -> Config:
        return self.cfg
