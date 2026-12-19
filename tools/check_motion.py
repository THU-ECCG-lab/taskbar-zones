"""使用随包默认布局检查交互和原生弹窗。不会读写个人分区或注册热键。"""
from __future__ import annotations

import os
from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
if "--offscreen" in sys.argv:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app import config, theme, winapi
from app.bar import ZoneBar, _menu_qss
from app.editor import EditorDialog
from app.icons import IconProvider
from app.panels import DynamicMenu
from app.search import SearchDialog


def sample(name, widget):
    if "--frames" in sys.argv:
        out = ROOT / ".test-output"
        out.mkdir(exist_ok=True)
        variant = "dark-" if "--dark" in sys.argv else ""
        assert widget.grab().save(str(out / f"motion-{variant}{name}.png"))


def main():
    winapi.init_dpi_awareness()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    native = app.platformName() == "windows"
    cfg = config.load(str(ROOT / "config.example.json"))
    initial_size = cfg.bar.icon_size
    cfg.bar.edge_lock = cfg.bar.hide_taskbar = cfg.bar.hotkey_search = False
    cfg.bar.screen = 0
    cfg.bar.magnify = True
    cfg.bar.minimize_anim = True
    cfg.bar.minimize_ms = 320
    palette = theme.DARK if "--dark" in sys.argv else theme.LIGHT
    icons = IconProvider()
    bar = ZoneBar(cfg, icons, palette)
    bar.show_bar()
    QTest.qWait(75)
    btn = bar._icon_buttons()[0]
    for b in bar._icon_buttons()[:2]:
        bar._blocks[0].focus_icon(b)
        bar._update_magnify(b.mapToGlobal(b.rect().center()))
        b.fx.to("hover", 1.)
        QTest.qWait(80)
    assert bar._icon_buttons()[1].zoom > 1.
    btn.set_running([SimpleNamespace(hwnd=n, minimized=False) for n in range(3)])
    bar.tip.present(btn)
    QTest.qWait(110)
    assert bar.tip.isVisible()
    sample("dock", bar)
    bar.tip.present(bar._icon_buttons()[1])
    QTest.qWait(95)
    sample("tip", bar.tip)
    bar.tip.clear()
    bar._reset_magnify()
    bar.hide_bar()
    QTest.qWait(64)
    if native:
        assert bar.island.isVisible()
        sample("island", bar.island)
    bar.show_bar()
    QTest.qWait(310)
    assert not bar.island.isVisible() and bar.isVisible() and bar.windowOpacity() > .85
    assert not bar._tab.isVisible()
    bar.hide_bar(manual=True)
    QTest.qWait(275)
    assert bar._tab.isVisible() and bar._tab.windowOpacity() > .85
    bar.show_bar(manual=True)
    QTest.qWait(275)
    print("Dock, magnetic feedback, roller, tooltip, island and manual reveal OK", flush=True)
    menu = DynamicMenu(bar)
    menu.setStyleSheet(_menu_qss(palette))
    menu.addAction("窗口与分区")
    assert isinstance(menu.addMenu("选项"), DynamicMenu)
    menu.popup(QPoint(120, 100))
    QTest.qWait(35)
    if native:
        assert menu.reveal.isActive()
    QTest.qWait(235)
    assert menu.mask().isEmpty()
    menu.close()
    search = SearchDialog(palette, icons, bar)
    search.load(cfg.zones)
    search.open_at_center()
    QTest.qWait(270)
    expected = [a for zone in cfg.zones for a in zone.apps]
    assert [search.list.item(i).text() for i in range(search.list.count())] == [a.name for a in expected]
    search.edit.setText("记事本")
    QTest.qWait(70)
    assert search.list.count() == 1 and search.list.item(0).text() == "记事本"
    search.edit.clear()
    # 增加一个临时条目，覆盖多于六个搜索结果时的滚动列表。
    search.load([*cfg.zones, config.Zone("测试", [config.AppItem("备用", "sample://extra")])])
    assert search.list.count() == len(expected) + 1 > 6
    QTest.keyClick(search.edit, Qt.Key_Down)
    assert search.list.currentRow() == 1
    QTest.qWait(260)
    sample("search", search)
    QTest.keyClick(search.edit, Qt.Key_Escape)
    assert search.picked() is None and not search.isVisible()
    print("Menus, palette filtering and keyboard controls OK", flush=True)
    writes = []
    dlg = EditorDialog(cfg, icons, palette, bar, on_save=lambda value: writes.append(value) or True)
    dlg.resize(930, 712)
    dlg.show()
    QTest.qWait(240)
    sample("settings", dlg)
    dlg.tabs.setCurrentIndex(1)
    QTest.qWait(280)
    sample("appearance", dlg)
    dlg.tabs.setCurrentIndex(4)
    QTest.qWait(45)
    dlg.edge_combo.showPopup()
    QTest.qWait(85)
    if native:
        assert dlg.edge_combo.reveal.isActive()
    dlg.edge_combo.hidePopup()
    dlg.tabs.setCurrentIndex(1)
    QTest.qWait(65)
    dlg.icon_slider.setSliderDown(True)
    dlg.icon_slider.setValue(39)
    dlg.spread_spin.stepUp()
    dlg.labels_check.click()
    QTest.qWait(75)
    assert dlg.icon_slider._bubble.isVisible() and dlg.spread_spin.roll.isVisible()
    sample("slider", dlg)
    dlg.icon_slider.setSliderDown(False)
    QTest.qWait(275)
    assert not dlg.icon_slider._bubble.isVisible() and not dlg.spread_spin.roll.isVisible()
    assert dlg.cfg.bar.icon_size == 39 and not dlg.cfg.bar.show_labels
    assert cfg.bar.icon_size == initial_size and cfg.bar.show_labels
    dlg.save_button.click()
    QTest.qWait(230)
    sample("saved", dlg.save_button)
    assert len(writes) == 1 and dlg.save_button.state == "done"
    QTest.qWait(195)
    assert not dlg.isVisible() and dlg.result() == 1
    print("Tabs, dropdown, slider, stepper, switch and save feedback OK", flush=True)
    bar.close()
    app.processEvents()


if __name__ == "__main__":
    main()
