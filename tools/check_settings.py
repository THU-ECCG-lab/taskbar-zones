"""Native settings acceptance with temporary config, synthetic items and no system changes."""
from __future__ import annotations

from contextlib import ExitStack
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QSystemTrayIcon
from PySide6.QtTest import QTest

from app import config as cm, effects, winapi, windows
from app.controls import PillTabs
from app.editor import EditorDialog
from app.main import Controller


def modal(ctrl, test, tab=0):
    errors = []
    first = []
    paint = PillTabs.paintEvent

    def capture(widget, event):
        paint(widget, event)
        if not first:
            first.append(position(widget))

    def position(widget):
        r = widget.tabRect(tab)
        return (widget.currentIndex(), widget.fx["l"] - (r.left() + 2),
                widget.fx["r"] - (r.right() - 3), bool(widget.fx.tracks))

    def interact():
        dlg = ctrl.app.activeModalWidget()
        try:
            assert isinstance(dlg, EditorDialog)
            QTest.qWait(170)
            assert first == [(tab, 0, 0, False)], (tab, first)
            assert position(dlg.tabs.tabBar()) == first[0]
            assert dlg.tabs.currentIndex() == tab
            test(dlg)
        except BaseException as exc:
            errors.append(exc)
            if isinstance(dlg, QDialog):
                dlg.done(0)
            else:
                ctrl.app.closeAllWindows()

    QTimer.singleShot(25, interact)
    with patch.object(PillTabs, "paintEvent", capture):
        ctrl.open_editor(tab=tab)
    if errors:
        raise errors[0]
    QTest.qWait(450)


def main():
    winapi.init_dpi_awareness()
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    with ExitStack() as stack:
        path = Path(stack.enter_context(tempfile.TemporaryDirectory()))/"config.json"
        cfg = cm.Config([cm.Zone("工作", [cm.AppItem("测试入口", "sample://testing")]), cm.Zone("日常")])
        cfg.bar.auto_hide = True
        cfg.bar.hotkey_search = False
        cfg.bar.minimize_anim = False
        cfg.bar.screen = int(sys.argv[1]) if len(sys.argv)>1 else 0
        assert 0 <= cfg.bar.screen < len(app.screens())
        cm.save(cfg, path)
        original = path.read_bytes()
        stack.enter_context(patch.object(cm, "CONFIG_PATH", str(path)))
        stack.enter_context(patch.object(QSystemTrayIcon, "show"))
        stack.enter_context(patch.object(winapi, "taskbar_autohide", side_effect=AssertionError))
        stack.enter_context(patch.object(winapi, "appbar_register", side_effect=AssertionError))
        stack.enter_context(patch.object(windows, "list_windows", return_value=[]))
        stack.enter_context(patch.object(windows, "window_info", return_value=None))
        stack.enter_context(patch.object(winapi, "set_minimize_hook", return_value=1))
        stack.enter_context(patch.object(winapi, "clear_minimize_hook"))
        ctrl = Controller(app, desktop=False)
        stack.callback(ctrl._cleanup)
        QTest.qWait(160)
        assert ctrl.bar._tab.isVisible()

        for page in (1, 2, 3, 4):
            modal(ctrl, lambda dlg: dlg.reject(), tab=page)
        assert path.read_bytes() == original

        def preview_cancel(dlg):
            area = dlg.screen().availableGeometry()
            print("Screen", cfg.bar.screen, "scale", dlg.devicePixelRatioF(),
                  "dialog", dlg.frameGeometry().getRect(), "work area", area.getRect(), flush=True)
            assert dlg.screen() == app.screens()[cfg.bar.screen]
            assert area.adjusted(-2, -2, 2, 2).contains(dlg.frameGeometry())
            assert dlg.tabs.count() == 5 and ctrl.bar.isVisible()
            for page in range(5):
                dlg.tabs.setCurrentIndex(page)
                QTest.qWait(100)
                view = dlg.tabs.currentWidget()
                assert view.horizontalScrollBar().maximum() == 0, (page, view.width())
                assert dlg.rect().contains(dlg.save_button.mapTo(dlg, dlg.save_button.rect().bottomRight()))
            dlg.tabs.setCurrentIndex(1)
            for key, button in dlg.skin_pickers.items():
                button.click()
                QTest.qWait(380)
                assert ctrl.bar.config.bar.skin == key and ctrl.bar.theme["skin"] == key
            dlg.tabs.setCurrentIndex(2)
            dlg.minimize_check.setChecked(True)
            dlg.min_ms_spin.setValue(440)
            dlg.preview_button.click()
            QTest.qWait(250)
            assert ctrl.bar._min_anims and not ctrl._minimize_hook
            overlay = ctrl.bar._min_anims[-1]["overlay"]
            assert overlay.hwnd == int(dlg.winId()) and overlay.pid == os.getpid()
            assert overlay.gpu_frames and overlay.live, (overlay.fault, ctrl.pipeline.fault)
            assert path.read_bytes() == original
            dlg.reject()

        modal(ctrl, preview_cancel)
        print("Direct open, first paint and stable position: all five tabs aligned", flush=True)
        assert not ctrl.pipeline.relay and not ctrl.pipeline.enabled and not ctrl.bar._min_anims
        assert path.read_bytes() == original and ctrl.bar.theme["skin"] == "fluent"
        print("All skins, layout, GPU draft preview and cancel OK", flush=True)

        def change_save(dlg):
            dlg.tabs.setCurrentIndex(1)
            dlg.skin_pickers["liquid"].click()
            dlg.tab_style_combo.setCurrentIndex(dlg.tab_style_combo.findData("pill"))
            dlg.tabs.setCurrentIndex(2)
            dlg.minimize_check.setChecked(True)
            dlg.min_ms_spin.setValue(220)
            dlg.motion_mode_combo.setCurrentIndex(dlg.motion_mode_combo.findData("custom"))
            dlg.fx_choice.setCurrentIndex(dlg.fx_choice.findData("restore"))
            dlg.fx_toggle.setChecked(False)
            dlg.tabs.setCurrentIndex(4)
            dlg.auto_hide_check.setChecked(False)
            QTest.qWait(160)
            assert not ctrl._minimize_hook and path.read_bytes() == original
            QTest.mouseClick(dlg.save_button, Qt.LeftButton, pos=dlg.save_button.rect().center())
            QTest.qWait(440)
            assert not dlg.isVisible()

        modal(ctrl, change_save)
        after = cm.load(path)
        assert after.bar.skin == "liquid" and after.bar.tab_style == "pill"
        assert after.bar.minimize_ms == 220 and effects.motion_for_window(after.bar)
        assert not effects.motion_for_window(after.bar, True)
        assert ctrl._minimize_hook and ctrl.bar.isVisible() and ctrl.pipeline.relay
        assert Path(str(path)+".bak").read_bytes() == original
        print("PASS. Saved only to a temporary directory, settings and backup verified.")


if __name__ == "__main__":
    main()
