"""直接打开设置、重新排版与干净安装的回归测试。仅操作合成窗口和临时文件。"""
import copy
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from app import config, effects, importer, main, profiles, theme, winapi, windows
from app.controls import PillTabs
from app.editor import EditorDialog
from app.icons import IconProvider
from app.widgets import app_match_key


class SettingsStartup(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.path = Path(self.stack.enter_context(tempfile.TemporaryDirectory())) / "config.json"
        for obj, name, value in ((config, "CONFIG_PATH", str(self.path)), (effects, "_active", None)):
            self.stack.enter_context(patch.object(obj, name, value))
        for obj, name in ((profiles, "discover"), (importer, "list_pinned"), (winapi, "appbar_register"),
                          (winapi, "taskbar_autohide"), (winapi, "shell_open")):
            self.stack.enter_context(patch.object(obj, name, side_effect=AssertionError(name)))

    def dialog(self, cfg=None):
        cfg = cfg or config.Config([config.Zone("文档")])
        effects.use(cfg.bar)
        dlg = EditorDialog(cfg, IconProvider(), theme.LIGHT)
        self.stack.callback(dlg.deleteLater)
        self.stack.callback(dlg.reject)
        return dlg

    @staticmethod
    def offsets(bar):
        r = bar.tabRect(bar.currentIndex())
        return bar.fx["l"] - (r.left() + 2), bar.fx["r"] - (r.right() - 3)

    def test_direct_open_first_frame_for_every_tab(self):
        original = PillTabs.paintEvent
        for i in (1, 2, 3, 4, 0):
            frames = []

            def record(bar, event):
                original(bar, event)
                if not frames:
                    frames.append((bar.currentIndex(), self.offsets(bar), bool(bar.fx.tracks)))

            with self.subTest(tab=i), patch.object(PillTabs, "paintEvent", record):
                dlg = self.dialog()
                dlg.tabs.setCurrentIndex(i)
                dlg.show()
                self.app.processEvents()
                self.assertEqual(frames, [(i, (0, 0), False)])
                dlg.reject()

    def test_click_interruption_relayout_and_reopen(self):
        dlg = self.dialog()
        dlg.show()
        self.app.processEvents()
        b = dlg.tabs.tabBar()
        QTest.mouseClick(b, Qt.LeftButton, pos=b.tabRect(3).center())
        self.assertEqual(b.currentIndex(), 3)
        self.assertTrue(b.fx.tracks)
        QTest.qWait(55)
        self.assertGreater(b.fx["l"], 2)
        QTest.mouseClick(b, Qt.LeftButton, pos=b.tabRect(1).center())
        self.assertTrue(b.fx.tracks)
        QTest.qWait(300)
        self.assertEqual((b.currentIndex(), self.offsets(b)), (1, (0, 0)))
        self.assertFalse(b.fx.tracks)
        dlg.tabs.setCurrentIndex(2)
        dlg.tabs.setTabText(0, "程序")
        dlg.resize(844, 540)
        self.app.processEvents()
        b.repaint()
        self.assertEqual(self.offsets(b), (0, 0))
        self.assertFalse(b.fx.tracks)
        dlg.tabs.setCurrentIndex(3)
        dlg.hide()
        dlg.tabs.setCurrentIndex(4)
        dlg.show()
        self.app.processEvents()
        self.assertEqual(self.offsets(b), (0, 0))
        self.assertFalse(b.fx.tracks)

    def test_keyboard_with_motion_off(self):
        cfg = config.Config([config.Zone("工具")])
        cfg.bar.motion_enabled = False
        dlg = self.dialog(cfg)
        dlg.tabs.setCurrentIndex(2)
        dlg.show()
        self.app.processEvents()
        b = dlg.tabs.tabBar()
        QTest.keyClick(b, Qt.Key_Right)
        self.app.processEvents()
        self.assertEqual((b.currentIndex(), self.offsets(b)), (3, (0, 0)))
        self.assertFalse(b.fx.tracks)

    def controller(self):
        self.stack.enter_context(patch.object(QSystemTrayIcon, "show"))
        self.stack.enter_context(patch.object(windows, "list_windows", return_value=[]))
        ctrl = main.Controller(self.app, desktop=False, discover=True)
        self.stack.callback(ctrl.deleteLater)
        self.stack.callback(ctrl._cleanup)
        self.app.processEvents()
        return ctrl

    def test_fresh_start_has_only_builtin_entries_and_stable_geometry(self):
        ctrl = self.controller()
        cfg = ctrl.cfg
        self.assertTrue(cfg.profiles_seeded)
        self.assertEqual(config.load(self.path), importer.seed_config())
        self.assertEqual([p.name for p in cfg.layouts()], ["默认布局", "科研", "股票", "编程", "日常"])
        self.assertEqual([z.name for z in cfg.zones], ["常用", "工具", "系统"])
        self.assertEqual([len(z.apps) for z in cfg.zones], [2, 2, 2])
        self.assertEqual((cfg.bar.screen, cfg.bar.screen_uid, cfg.bar.edge, cfg.bar.align),
                         (-1, "", "bottom", "center"))
        self.assertFalse(cfg.bar.edge_lock or cfg.bar.auto_hide or cfg.bar.hide_taskbar)
        self.assertTrue(cfg.bar.show_running and not cfg.bar.running_zone)
        self.assertEqual([app_match_key(a.path) for z in cfg.zones for a in z.apps],
                         ["explorer", "notepad", "calc", "snippingtool", "systemsettings", "taskmgr"])
        bar = ctrl.bar
        visible = [windows.WindowInfo(18, "临时", 20, "test/unpinned.exe", False)]
        bar.set_running(visible)
        self.assertIsNone(bar._running_block)
        self.assertEqual(len(bar._icon_buttons()), 6)
        dlg = self.dialog(cfg)
        dlg.running_zone_check.setChecked(True)
        self.assertEqual(dlg.cfg.bar.running_zone, "运行中")
        ctrl.apply_config(dlg.cfg, persist=False)
        bar.set_running(visible)
        self.assertIsNotNone(bar._running_block)
        self.assertEqual(config.load(self.path), importer.seed_config())

    def test_existing_layout_and_preferences_are_not_rewritten(self):
        cfg = importer.seed_config()
        cfg.active_name = "独立布局"
        cfg.zones = [config.Zone("阅读", [config.AppItem("入口", "sample://work")])]
        cfg.bar.running_zone = "活动窗口"
        cfg.bar.minimize_ms = 220
        cfg.bar.auto_hide = True
        config.save(cfg, self.path)
        old = self.path.read_bytes()
        ctrl = self.controller()
        self.assertEqual(ctrl.cfg, cfg)
        dlg = self.dialog(ctrl.cfg)
        self.assertTrue(dlg.running_zone_check.isChecked())
        dlg.running_zone_check.setChecked(False)
        self.assertEqual(dlg.cfg.bar.running_zone, "")
        dlg.running_zone_check.setChecked(True)
        self.assertEqual(dlg.cfg.bar.running_zone, "活动窗口")
        dlg.reject()
        self.assertEqual(self.path.read_bytes(), old)
        self.assertFalse(Path(str(self.path)+".bak").exists())

    def test_reset_affects_only_current_mode_draft(self):
        cfg = importer.seed_config()
        cfg.switch(2)
        cfg.bar.icon_size = 39
        original = copy.deepcopy(cfg)
        dlg = self.dialog(cfg)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            dlg._reset_default()
        self.assertEqual(dlg.cfg, original)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            dlg._reset_default()
        self.assertEqual(dlg.cfg.zones, importer.default_zones())
        self.assertEqual((dlg.cfg.bar, dlg.cfg.profiles, dlg.cfg.active_name),
                         (original.bar, original.profiles, original.active_name))
        dlg.cfg.zones[0].apps[0].name = "临时"
        self.assertEqual(importer.default_zones()[0].apps[0].name, "文件资源管理器")
        dlg.reject()
        self.assertEqual(original, cfg)
        self.assertFalse(self.path.exists())

    def test_manual_import_stays_opt_in(self):
        cfg = importer.seed_config()
        with patch.object(importer, "list_pinned", return_value=[config.AppItem("应用", "sample://sample")]):
            self.assertEqual(importer.merge_import(cfg), 1)
            self.assertEqual(importer.merge_import(cfg), 0)
        self.assertTrue(cfg.has_path("sample://sample"))
        self.assertFalse(importer.seed_config().has_path("sample://sample"))
