"""无桌面副作用的回归测试。配置和系统状态均与真实用户隔离。"""
import copy
import json
import os
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QMimeData, QRect, QPoint, Qt, QEvent
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMessageBox
from app import config as cm, displays, main, winapi, windows
from app.editor import EditorDialog
from app.widgets import MIME_APP


def sample():
    cfg = cm.Config([
        cm.Zone("A", [cm.AppItem("A", "one/editor.exe")]),
        cm.Zone("B", [cm.AppItem("B", "two/editor.exe")]),
        cm.Zone("C"),
    ])
    cfg.bar.hotkey_search = False
    return cfg


class ConfigTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name) / "config.json"
        self.backup = self.path.with_suffix(".json.bak")

    def test_no_rotation_on_identical_save(self):
        cfg = sample()
        cm.save(cfg, self.path)
        cm.save(cfg, self.path)
        self.assertFalse(self.backup.exists())
        previous = self.path.read_bytes()
        cfg.zones[1].name = "changed"
        cm.save(cfg, self.path)
        self.assertEqual(self.backup.read_bytes(), previous)

    def test_corrupt_does_not_replace_good_backup(self):
        good = sample()
        cm.save(good, self.backup)
        for bad in (b'{"zones":', b"\xff", b'{"zones":123}', b'{"zones":[{"name":"A","apps":5}]}'):
            with self.subTest(data=bad):
                self.path.write_bytes(bad)
                with self.assertRaises(RuntimeError):
                    cm.load(self.path)
                cm.save(sample(), self.path)
                self.assertEqual(cm.load(self.backup), good)
                self.assertEqual((self.path.parent / "config.json.invalid").read_bytes(), bad)

    def test_failed_backup_does_not_truncate_original(self):
        first, prior = sample(), sample()
        cm.save(first, self.path)
        cm.save(prior, self.backup)
        with patch.object(os, "replace", side_effect=OSError("unavailable")):
            with self.assertRaises(OSError):
                cm.save(sample(), self.path)
        self.assertEqual(cm.load(self.path), first)
        self.assertEqual(cm.load(self.backup), prior)
        self.assertFalse(list(self.path.parent.glob("*.tmp")))

    def test_bad_numeric_values_do_not_break_startup(self):
        defaults = cm.BarOptions()
        for k in ("icon_size", "height", "gap", "opacity", "radius", "hide_delay_ms",
                  "screen", "magnify_scale", "magnify_spread", "minimize_ms"):
            for value in (None, "bad", [], 1e309):
                with self.subTest(field=k, value=value):
                    self.assertEqual(getattr(cm.BarOptions.from_dict({k: value}), k), getattr(defaults, k))
        flags = cm.BarOptions.from_dict({"edge_lock": "false", "hide_taskbar": "true"})
        self.assertFalse(flags.docked or flags.hide_taskbar)

    def test_recover_backup_without_any_startup_write(self):
        good = sample()
        cm.save(good, self.backup)
        before = self.backup.read_bytes()
        self.path.write_bytes(b"broken")
        with patch.object(QMessageBox, "warning") as warn:
            cfg = main.Controller._load_or_seed(SimpleNamespace(path=str(self.path)))
            warn.assert_called_once()
        self.assertEqual(cfg, good)
        self.assertEqual(self.path.read_bytes(), b"broken")
        self.assertEqual(self.backup.read_bytes(), before)

    def test_invalid_without_backup_uses_memory(self):
        self.path.write_bytes(b"bad")
        with patch.object(QMessageBox, "warning"), patch.object(main.importer, "seed_config", return_value=sample()):
            cfg = main.Controller._load_or_seed(SimpleNamespace(path=str(self.path)))
        self.assertTrue(cfg.zones)
        self.assertEqual(self.path.read_bytes(), b"bad")
        self.assertFalse(self.backup.exists())


def screen(x, y, w, h, dpr):
    return SimpleNamespace(geometry=lambda: QRect(x, y, w, h), devicePixelRatio=lambda: dpr)


class DisplayTests(unittest.TestCase):
    def test_mixed_scale_and_negative_origin(self):
        secondary = screen(-2560, -180, 2048, 1152, 1.25)
        primary = screen(0, 0, 1280, 720, 1.5)
        self.assertEqual(displays.native_bounds(secondary), (-2560, -180, 0, 1260))
        for rect, expected, target in [
            ((-2310, -55, 1250, 750), QRect(-2360, -80, 1000, 600), secondary),
            ((300, 150, 1200, 900), QRect(200, 100, 800, 600), primary),
            ((-50, 0, 800, 300), QRect(0, 0, 500, 200), primary),
        ]:
            monitor, logical = displays.locate(rect, [primary, secondary])
            self.assertIs(monitor, target)
            self.assertEqual(logical, expected)
        self.assertIsNone(displays.locate((-32000, -32000, 160, 24), [primary, secondary])[0])

    def test_appbar_uses_physical_coordinates_and_respects_reserved_inset(self):
        bounds = (-2560, -180, 0, 1260)
        def shell(message, pointer):
            rc = pointer._obj.rc
            if message == winapi.ABM_QUERYPOS:
                self.assertEqual((rc.left, rc.top, rc.right, rc.bottom), bounds)
                rc.bottom -= 50
            return 1
        with patch.object(winapi.shell32, "SHAppBarMessage", shell):
            self.assertEqual(winapi.appbar_reserve(1, "bottom", 80, bounds), (-2560, 1130, 2560, 80))
            self.assertEqual(winapi.appbar_reserve(1, "top", 80, bounds), (-2560, -180, 2560, 80))
            self.assertEqual(winapi.appbar_reserve(1, "right", 80, bounds), (-80, -180, 80, 1390))
            self.assertEqual(winapi.appbar_reserve(1, "left", 80, bounds), (-2560, -180, 80, 1390))

    def test_auto_hide_only_touches_its_own_flag(self):
        states = []
        def shell(message, pointer):
            if message == winapi.ABM_GETSTATE:
                return states[-1] if states else 0x82
            states.append(pointer._obj.lParam)
            return 1
        with patch.object(winapi.shell32, "SHAppBarMessage", shell):
            winapi.taskbar_autohide(True)
            winapi.taskbar_autohide(False)
        self.assertEqual(states, [0x83, 0x82])


class DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        path = Path(scope.enter_context(tempfile.TemporaryDirectory())) / "config.json"
        self.path = path
        scope.enter_context(patch.object(cm, "CONFIG_PATH", str(path)))
        self.state = False
        self.writes = []
        def set_state(value):
            self.state = value
            self.writes.append(value)
        scope.enter_context(patch.object(winapi, "taskbar_autohide_state", lambda: self.state))
        scope.enter_context(patch.object(winapi, "taskbar_autohide", set_state))
        scope.enter_context(patch.object(winapi, "appbar_register", return_value=False))
        scope.enter_context(patch.object(QSystemTrayIcon, "show"))
        scope.enter_context(patch.object(QSystemTrayIcon, "showMessage"))
        self.install = scope.enter_context(patch.object(winapi, "set_minimize_hook", return_value=35))
        self.uninstall = scope.enter_context(patch.object(winapi, "clear_minimize_hook"))
        self.windows = scope.enter_context(patch.object(windows, "list_windows", return_value=[]))
        self.lookup = scope.enter_context(patch.object(windows, "window_info"))
        self.normal = scope.enter_context(patch.object(windows, "normal_rect", return_value=None))
        cm.save(sample(), path)
        self.ctrl = main.Controller(self.app)
        scope.callback(self.ctrl.deleteLater)
        scope.callback(self.ctrl._cleanup)
        self.app.processEvents()
        self.bar = self.ctrl.bar

    def test_floating_no_writes_and_preserve_existing_auto_hide(self):
        self.assertFalse(self.path.with_suffix(".json.bak").exists())
        self.state = True
        self.bar.set_edge_lock(True)
        self.bar.set_edge_lock(False)
        self.ctrl._cleanup()
        self.assertEqual(self.writes, [])
        self.assertTrue(self.state)

    def test_single_write_then_restore_on_exit(self):
        self.bar.set_edge_lock(True)
        self.assertTrue(self.ctrl._tray_actions[1].isEnabled())
        self.assertTrue(self.ctrl._tray_actions[1].isChecked())
        self.assertEqual(self.writes, [True])
        self.ctrl._cleanup()
        self.ctrl._cleanup()
        self.assertEqual(self.writes, [True, False])

    def test_external_state_change_is_respected(self):
        self.bar.set_edge_lock(True)
        self.state = False
        self.ctrl._cleanup()
        self.assertEqual(self.writes, [True])

    def test_preview_cancel_and_save(self):
        original = self.ctrl.cfg
        snapshot = self.path.read_bytes()
        edited = copy.deepcopy(original)
        edited.bar.edge_lock = True
        edited.bar.minimize_anim = True
        self.ctrl.apply_config(edited, persist=False, preview=True)
        self.assertIs(self.ctrl.cfg, original)
        self.assertFalse(self.bar._docked())
        self.ctrl.apply_config(original, persist=False)
        self.assertFalse(self.install.called)
        self.assertEqual(self.writes, [])
        self.assertEqual(self.path.read_bytes(), snapshot)
        self.ctrl.apply_config(edited)
        self.assertEqual(self.writes, [True])
        self.assertTrue(cm.load(self.path).bar.hide_taskbar)
        self.assertTrue(self.ctrl._minimize_hook)
        self.ctrl._tray_actions[1].setChecked(False)
        self.assertEqual(self.writes, [True, False])

    def test_drag_gesture_uses_system_threshold_once_and_suppresses_click(self):
        button = self.bar._blocks[0].buttons[0]
        fired = []
        button.clicked.disconnect()
        button.clicked.connect(lambda: fired.append(True))
        start = QPoint(4, 12)
        def move(distance):
            end = start + QPoint(distance, 0)
            event = QMouseEvent(QEvent.MouseMove, end, button.mapToGlobal(end),
                                Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
            button.mouseMoveEvent(event)
        threshold = self.app.startDragDistance()
        with patch("app.widgets.QDrag") as drag:
            QTest.mousePress(button, Qt.LeftButton, pos=start)
            move(threshold - 1)
            drag.assert_not_called()
            move(threshold)
            move(threshold + 2)
            drag.return_value.exec.assert_called_once_with(Qt.MoveAction)
            QTest.mouseRelease(button, Qt.LeftButton, pos=start)
            self.assertEqual(fired, [])
            QTest.mouseClick(button, Qt.LeftButton, pos=start)
            self.assertEqual(fired, [True])

    def test_same_filename_drag(self):
        src, dst = self.ctrl.cfg.zones[1:]
        data = QMimeData()
        data.setData(MIME_APP, self.bar._blocks[1].buttons[0].drag_data)
        self.ctrl.on_drop(dst.id, data)
        self.assertFalse(src.apps)
        self.assertEqual([a.name for z in cm.load(self.path).zones for a in z.apps], ["A", "B"])
        self.assertEqual(dst.apps[0].path, "two/editor.exe")
        self.assertEqual(self.ctrl.cfg.zones[0].apps[0].path, "one/editor.exe")

    def test_invalid_drag_and_same_path_profiles(self):
        src, dst = self.ctrl.cfg.zones[1:]
        item = src.apps[0]
        src.apps.append(cm.AppItem("profile", item.path, "--profile=2"))
        move = self.ctrl._move_by_path
        self.assertFalse(move(dst, item.path, src.id))
        self.assertFalse(move(dst, item.path, "invalid", 1))
        self.assertFalse(move(dst, item.path, src.id, 9))
        self.assertFalse(move(dst, "other/editor.exe", src.id, 1))
        self.assertTrue(move(dst, item.path, src.id, 1))
        self.assertEqual(dst.apps[0].args, "--profile=2")
        self.assertEqual(src.apps, [item])

    @staticmethod
    def window(minimized=False, x=50):
        rect = (-32000, -32000, 160, 24) if minimized else (x, 20, 400, 320)
        return windows.WindowInfo(303, "Demo", 7, "one/editor.exe", minimized, rect)

    def poll(self, window):
        self.windows.return_value = [window]
        self.ctrl.refresh_windows()

    def test_fallback_cache_updates_after_move(self):
        self.install.return_value = 0
        self.ctrl._on_minimize_anim_changed(True)
        self.assertEqual(self.ctrl._win_timer.interval(), main.POLL_FAST_MS)
        self.poll(self.window())
        self.poll(self.window(x=155))
        self.poll(self.window(True))
        anim, = self.bar._min_anims
        self.assertEqual(anim["src"], QRect(155, 20, 400, 320))
        self.assertEqual(anim["dst"], self.bar._button_rect_in_global(self.bar._blocks[0].buttons[0]))

    def test_hook_and_poll_no_duplicate_when_collapsed(self):
        self.ctrl._on_minimize_anim_changed(True)
        self.bar.set_auto_hide(True)
        self.poll(self.window())
        self.lookup.return_value = self.window(True)
        self.install.call_args.args[0](303)
        self.app.processEvents()
        self.assertEqual(len(self.bar._min_anims), 1)
        self.poll(self.window(True))
        anim, = self.bar._min_anims
        self.assertEqual(anim["dst"].center(), self.bar._tab.frameGeometry().center())
        self.assertFalse(self.bar.isVisible())
        self.ctrl._on_minimize_anim_changed(False)
        self.assertFalse(self.bar._min_timer.isActive())
        self.assertFalse(self.bar._min_anims)
        self.uninstall.assert_called_once()

    def test_restore_position_before_first_poll(self):
        self.ctrl._on_minimize_anim_changed(True)
        self.lookup.return_value = self.window(True)
        self.normal.return_value = (20, 50, 500, 430)
        self.ctrl._on_system_minimize(303)
        anim, = self.bar._min_anims
        self.assertEqual(anim["src"], QRect(20, 50, 500, 430))

    def test_repeated_minimization_after_restore(self):
        self.ctrl._on_minimize_anim_changed(True)
        for _ in range(2):
            self.poll(self.window())
            self.poll(self.window(True))
        self.assertEqual(len(self.bar._min_anims), 2)

    def test_skip_invalid_source(self):
        self.ctrl._on_minimize_anim_changed(True)
        self.lookup.return_value = self.window(True)
        self.ctrl._on_system_minimize(303)
        self.assertFalse(self.bar._min_anims)

    def test_running_state_updates_without_rebuilding_buttons(self):
        self.poll(self.window())
        button = self.bar._blocks[0].buttons[0]
        self.poll(self.window(True))
        self.assertIs(button, self.bar._blocks[0].buttons[0])
        self.assertTrue(button.windows[0].minimized)
        other = windows.WindowInfo(405, "New", 9, "one/editor.exe", False, (40, 40, 400, 320))
        self.windows.return_value = [self.window(True), other]
        self.ctrl.refresh_windows()
        self.assertIs(button, self.bar._blocks[0].buttons[0])
        self.assertEqual(button.badge, 2)
        self.assertEqual(button.previous_badge, 1)

    def test_failed_editor_write_does_not_commit_or_change_settings(self):
        before = self.path.read_bytes()
        cfg = copy.deepcopy(self.ctrl.cfg)
        cfg.bar.minimize_anim = True
        with patch.object(cm, "save", side_effect=OSError("busy")), patch.object(QMessageBox, "warning"):
            self.assertFalse(self.ctrl._save_editor(cfg))
        self.assertEqual(before, self.path.read_bytes())
        self.assertFalse(self.ctrl.cfg.bar.minimize_anim)

    def test_appearance_dialog_preview(self):
        dlg = EditorDialog(self.ctrl.cfg, self.ctrl.icons, self.ctrl.theme, self.bar,
                           on_preview=lambda cfg: self.ctrl.apply_config(cfg, False, True))
        self.addCleanup(dlg.deleteLater)
        dlg.preview_minimize.connect(lambda: self.ctrl._preview_minimize(dlg))
        dlg.minimize_check.setChecked(True)
        dlg.min_ms_spin.setValue(360)
        dlg.preview_button.click()
        anim, = self.bar._min_anims
        self.assertEqual(anim["duration"], .36)
        self.assertFalse(self.ctrl.cfg.bar.minimize_anim)
        self.assertFalse(cm.load(self.path).bar.minimize_anim)
        self.assertFalse(self.install.called)


if __name__ == "__main__":
    unittest.main()
