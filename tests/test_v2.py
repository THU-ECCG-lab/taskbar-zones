"""工作模式、分区布局和动效的确定性回归。所有测试使用临时配置或模拟的桌面状态。"""
import copy
import json
import os
from contextlib import ExitStack
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QPoint, QRect, Qt, QMimeData, QEvent
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from app import config as cm, displays, effects, profiles, recovery, winapi, windows, main, theme, window_frame
from app.controls import NumberStepper
from app.editor import AppEditDialog, EditorDialog
from app.genie import Funnel
from app.icons import encode_icon, decode_icon, IconProvider
from app.motion import FrameBudget
from app.surfaces import island_phase
from app.widgets import MIME_APP, MIME_ZONE


def sample():
    cfg = cm.Config([
        cm.Zone("工作", [cm.AppItem("Zotero", "test/zotero.exe"),
                         cm.AppItem("Obsidian", "test/notes.exe", "--notes"),
                         cm.AppItem("编辑器", "test/code.exe")]),
        cm.Zone("日常", [cm.AppItem("Chrome", "test/chrome.exe")], "#8273dc"),
        cm.Zone("系统", [], "#128871"),
    ])
    cfg.bar.hotkey_search = False
    cfg.bar.minimize_ms = 220
    return cfg


class Geometry(unittest.TestCase):
    def test_smooth_floating_model_stays_continuous_and_meets_mouth(self):
        for edge, dest in (("bottom", QRect(1267, 1394, 26, 26)), ("top", QRect(200, -100, 32, 32)),
                           ("left", QRect(-200, 320, 30, 30)), ("right", QRect(2670, 240, 26, 26))):
            f = Funnel(QRect(0, 0, 2560, 1392), dest, edge)
            shapes = [f.shape(i/200) for i in range(201)]
            for a, b in zip(shapes, shapes[1:]):
                self.assertLessEqual(a[5], b[5])
                self.assertGreaterEqual(a[6], b[6])
                self.assertGreaterEqual(a[4], a[5])
                self.assertGreaterEqual(b[7], a[7])
            self.assertEqual(shapes[-1][4], shapes[-1][5])
            self.assertTrue(any(r[4] != round(r[4]) for r in shapes))

    def test_fallback_density_reduces_peak_stair_and_has_no_empty_bands(self):
        f = Funnel(QRect(0, 0, 2560, 1392), QRect(1267, 1394, 26, 26), "bottom")
        bands = f.frame(.46, (2560, 1392), 106)
        self.assertLess(max(abs(b[1][0]-a[1][0]) for a, b in zip(bands, bands[1:])), 13)
        for step in range(100):
            for src, dst in f.frame(step / 100, (2560, 1392), 192):
                for r in (src, dst):
                    self.assertGreater(min(r[2]-r[0], r[3]-r[1]), 0)

    def test_fold_only_reveals_content_near_end_and_reverses_exactly(self):
        self.assertEqual(island_phase(1-55/220)[3], 0.)
        self.assertEqual(island_phase(1.)[3], 0.)
        self.assertEqual(island_phase(0.)[3], 1.)
        values = [island_phase(i/100) for i in range(101)]
        self.assertEqual(values, [island_phase((100-i)/100) for i in range(101)][::-1])
        self.assertTrue(all(a[0] <= b[0] and a[1] <= b[1] and a[3] >= b[3]
                            for a, b in zip(values, values[1:])))

    def test_budget_reduces_load_and_recovers(self):
        budget = FrameBudget(180.)
        normal = budget.limit
        for i in range(12):
            budget.observe(i*.018, .011, accepted=False)
        self.assertLess(budget.limit, normal)
        self.assertLess(budget.hz, 180.)
        for i in range(90):
            budget.observe(.216+i*.0055, .00025)
        self.assertEqual((normal, 180.), (budget.limit, budget.hz))
        manual = FrameBudget(180., False)
        for i in range(20):
            manual.observe(i*.05, .04, False)
        self.assertEqual(manual.hz, 180)

    def test_physical_display_survives_reorder_and_disconnect(self):
        def display(serial):
            return SimpleNamespace(serialNumber=lambda: serial, manufacturer=lambda: "Example", model=lambda: "Q")
        a, b = display("12345"), display("23456")
        opts = cm.BarOptions(screen=1)
        displays.remember(opts, [a, b])
        key = opts.screen_uid
        self.assertNotIn("23456", key)
        self.assertIsNone(displays.selection(opts, [a]))
        self.assertEqual(displays.selection(opts, [b, a]), 0)
        self.assertEqual(opts.screen_uid, key)
        cfg = cm.Config(bar=opts)
        with patch.object(main.QGuiApplication, "screens", return_value=[a]):
            self.assertEqual(main.Controller._targets_for(cfg), [None])
        with patch.object(main.QGuiApplication, "screens", return_value=[b, a]):
            self.assertEqual(main.Controller._targets_for(cfg), [0])

    def test_fullscreen_is_per_monitor_and_requires_full_height(self):
        screen = SimpleNamespace(geometry=lambda: QRect(-1920, -120, 1536, 864), devicePixelRatio=lambda: 1.25)
        self.assertTrue(displays.covered(screen, (-1920, -120, 1920, 1080)))
        self.assertFalse(displays.covered(screen, (-1920, -120, 1920, 1032)))
        self.assertFalse(displays.covered(screen, (0, 0, 2560, 1440)))

    def test_thumbnail_protection_after_registration_and_idempotent_release(self):
        def registered(canvas, hwnd, handle):
            handle._obj.value = 32
            return 0

        def size(handle, target):
            target._obj.cx, target._obj.cy = 900, 500
            return 0

        with patch.object(window_frame, "allowed", side_effect=[True, True, False]), \
                patch.object(window_frame, "_register", registered), patch.object(window_frame, "_size", size), \
                patch.object(window_frame, "_update", return_value=0) as paint, \
                patch.object(window_frame, "_unregister") as release:
            thumb = window_frame.Thumbnail(3, 44, 8)
            self.assertTrue(thumb.place((1, 2, 101, 82)))
            self.assertFalse(thumb.place((2, 2, 101, 82)))
            thumb.close()
            release.assert_called_once_with(32)
            paint.assert_called_once()


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        s = ExitStack()
        self.addCleanup(s.close)
        self.path = Path(s.enter_context(tempfile.TemporaryDirectory())) / "config.json"
        self.guard = recovery.Recovery(self.path)
        self.state = self.dead = False
        self.session = "test-session"
        self.writes = []
        s.enter_context(patch.object(recovery, "birth", lambda pid: 0 if self.dead else 23452))
        s.enter_context(patch.object(recovery, "shell_session", lambda: self.session))
        self.worker = s.enter_context(patch.object(recovery.subprocess, "Popen"))
        s.enter_context(patch.object(winapi, "taskbar_autohide_state", lambda: self.state))

        def record(value):
            self.writes.append(value)
            self.state = value

        s.enter_context(patch.object(winapi, "taskbar_autohide", record))

    def test_crash_only_restores_once(self):
        owner = winapi.TaskbarAutoHide(self.guard)
        owner.sync(True)
        self.worker.assert_called_once()
        self.assertTrue(self.guard.read())
        self.assertFalse(self.guard.recover())
        self.dead = True
        self.assertFalse(self.guard.recover("wrong"))
        self.assertTrue(self.guard.recover())
        self.assertFalse(self.guard.recover())
        self.assertEqual(self.writes, [True, False])

    def test_normal_exit_removes_marker(self):
        owner = winapi.TaskbarAutoHide(self.guard)
        owner.sync(True)
        owner.sync(True)
        owner.sync(False)
        owner.sync(False)
        self.assertIsNone(self.guard.read())
        self.assertEqual(self.writes, [True, False])

    def test_user_has_control(self):
        self.state = True
        owner = winapi.TaskbarAutoHide(self.guard)
        owner.sync(True)
        owner.sync(False)
        self.worker.assert_not_called()
        self.assertEqual(self.writes, [])
        self.state = False
        owner.sync(True)
        self.state = False
        owner.observe()
        self.state = True
        owner.sync(False)
        self.assertTrue(self.state)
        self.assertEqual(self.writes, [True])

    def test_other_session_never_restored(self):
        owner = winapi.TaskbarAutoHide(self.guard)
        owner.sync(True)
        self.dead = True
        self.session = "new"
        winapi.TaskbarAutoHide(recovery.Recovery(self.path))
        self.assertEqual(self.writes, [True])
        self.assertIsNone(self.guard.read())

    def test_corrupt_record_or_unwritable_directory(self):
        Path(self.guard.path).write_bytes(b"invalid")
        owner = winapi.TaskbarAutoHide(self.guard)
        with patch.object(cm, "_atomic_write", side_effect=OSError):
            owner.sync(True)
        self.assertTrue(owner.failed)
        self.assertEqual(self.writes, [])
        self.worker.assert_not_called()


class Configuration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_version_one_keep_every_app_and_restore_own_options(self):
        data = {"version": 1, "zones": [{"name": "老分区", "id": "z1", "color": "#123456",
                                       "apps": [{"name": "工作", "path": "test.exe", "args": "-p B"}]}],
                "bar": {"auto_hide": True, "minimize_ms": 220, "screen": 1, "minimize_anim": False}}
        cfg = cm._decode(json.dumps(data).encode())
        self.assertEqual(cfg.version, 2)
        self.assertEqual(cfg.zones[0].apps[0].args, "-p B")
        self.assertEqual(cfg.bar.minimize_ms, 220)
        self.assertEqual(cfg.bar.skin, "fluent")
        self.assertFalse(cfg.bar.minimize_anim)
        self.assertEqual(cfg.bar.tab_style, "dots")
        self.assertEqual(cfg, cm._decode(json.dumps(cfg.to_dict()).encode()))

    def test_bounds_and_future_schema(self):
        raw = {"skin": "alien", "motion_mode": [], "effects": {
            "genie": {"speed": -4, "intensity": 500, "spring": 1e8, "enabled": False}, "unknown": {}}}
        opts = cm.BarOptions.from_dict(raw)
        self.assertEqual(opts.effects, {"genie": {"speed": 50, "spring": 100, "intensity": 150, "enabled": False}})
        self.assertEqual((opts.skin, opts.motion_mode), ("fluent", "lively"))
        with self.assertRaises(ValueError):
            cm._decode(b'{"version":99,"zones":[]}')

    def test_mode_templates_are_independent_never_add_unmatched_apps(self):
        cfg = sample()
        profiles.initialize(cfg, [cm.AppItem("股票行情", "test/quotes.exe")])
        self.assertEqual([m.name for m in cfg.layouts()], ["我的分区", "科研", "股票", "编程", "日常"])
        paths = {a.path for z in cfg.zones for a in z.apps} | {"test/quotes.exe"}
        for profile in cfg.profiles:
            self.assertTrue(all(a.path in paths for z in profile.zones for a in z.apps))
        self.assertTrue(cfg.switch(1))
        self.assertEqual(cfg.zones[0].apps[0].name, "Zotero")
        cfg.zones[0].apps[0].name = "Changed"
        cfg.zones[1].collapsed = True
        cfg.zones[1].spacing = 30
        cfg.zones[1].glyph = "book"
        self.assertTrue(cfg.switch(0))
        self.assertEqual(cfg.zones[0].apps[0].name, "Zotero")
        cfg.switch(1)
        self.assertTrue(cfg.zones[1].collapsed)
        self.assertEqual(cfg, cm._decode(json.dumps(cfg.to_dict()).encode()))
        self.assertFalse(cfg.switch(99))

    def test_embedded_icons_roundtrip_and_no_active_file_overwrite(self):
        with tempfile.TemporaryDirectory() as td:
            live, export = str(Path(td)/"active.json"), str(Path(td)/"backup.json")
            cfg = sample()
            image = QImage(720, 360, QImage.Format_ARGB32)
            image.fill(0xff3179ed)
            source = str(Path(td)/"input.png")
            self.assertTrue(image.save(source))
            item = cfg.zones[0].apps[0]
            item.icon = encode_icon(source)
            self.assertEqual(decode_icon(item.icon).size().width(), 256)
            self.assertEqual(decode_icon(item.icon).pixelColor(1, 1).alpha(), 0)
            self.assertIsNone(decode_icon("invalid"))
            profiles.initialize(cfg)
            cm.save(cfg, live)
            with patch.object(cm, "CONFIG_PATH", live):
                with self.assertRaises(ValueError):
                    cm.export_config(cfg, live)
                cm.export_config(cfg, export)
            Path(source).unlink()
            self.assertEqual(cm.import_config(export), cfg)
            pix = IconProvider().pixmap("ignored", 40, 1.5, custom=item.icon, zoom=2.)
            self.assertEqual(pix.width(), 120)
            self.assertEqual(pix.toImage().pixelColor(60, 60).name(), "#3179ed")
            data = cfg.to_dict()
            data["zones"][0]["apps"][0]["icon"] = "broken"
            Path(export).write_text(json.dumps(data))
            with self.assertRaises(ValueError):
                cm.import_config(export)

    def test_theme_variants(self):
        self.assertEqual(len(cm.SKINS), 4)
        self.assertEqual(theme.get_theme("light", "oled")["bg"], "#000000")
        for skin in cm.SKINS:
            before = theme.get_theme("dark", skin)
            after = theme.get_theme("light", skin)
            self.assertEqual(theme.mix(before, after, 1.)["fg"].lower(), after["fg"].lower())


class Interactions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.path = Path(stack.enter_context(tempfile.TemporaryDirectory()))/"config.json"
        cm.save(sample(), self.path)
        stack.enter_context(patch.object(cm, "CONFIG_PATH", str(self.path)))
        stack.enter_context(patch.object(QSystemTrayIcon, "show"))
        stack.enter_context(patch.object(QSystemTrayIcon, "showMessage"))
        stack.enter_context(patch.object(winapi, "appbar_register", side_effect=AssertionError))
        stack.enter_context(patch.object(winapi, "taskbar_autohide", side_effect=AssertionError))
        stack.enter_context(patch.object(winapi, "set_minimize_hook", return_value=7))
        stack.enter_context(patch.object(winapi, "clear_minimize_hook"))
        self.current = stack.enter_context(patch.object(windows, "list_windows", return_value=[]))
        self.ctrl = main.Controller(self.app, desktop=False)
        stack.callback(self.ctrl.deleteLater)
        stack.callback(self.ctrl._cleanup)
        self.bar = self.ctrl.bar
        self.app.processEvents()

    def group(self):
        group = [windows.WindowInfo(i, "测试 "+str(i), 33, "test/zotero.exe", False,
                                    (20, 30, 400, 320)) for i in (1, 2, 3)]
        self.current.return_value = group
        self.ctrl.refresh_windows()
        return group

    def editor(self):
        dlg = EditorDialog(self.ctrl.cfg, self.ctrl.icons, self.ctrl.theme, on_save=self.ctrl._save_editor)
        self.addCleanup(dlg.deleteLater)
        dlg.show()
        self.app.processEvents()
        return dlg

    def test_drag_moves_in_both_directions_and_persists(self):
        z, dst = self.ctrl.cfg.zones[:2]
        data = QMimeData()
        data.setData(MIME_APP, self.bar._blocks[0].buttons[0].drag_data)
        self.ctrl.on_drop(z.id, data, 3)
        self.assertEqual([a.name for a in z.apps], ["Obsidian", "编辑器", "Zotero"])
        data.setData(MIME_APP, self.bar._blocks[0].buttons[2].drag_data)
        self.ctrl.on_drop(z.id, data, 0)
        self.assertEqual([a.name for a in z.apps], ["Zotero", "Obsidian", "编辑器"])
        data.setData(MIME_APP, self.bar._blocks[0].buttons[1].drag_data)
        self.ctrl.on_drop(dst.id, data, 0)
        self.assertEqual(cm.load(self.path).zones[1].apps[0].args, "--notes")

    def test_whole_zone_order_and_shift_lock(self):
        a, b, c = self.ctrl.cfg.zones
        data = QMimeData()
        data.setData(MIME_ZONE, a.id.encode())
        initial = self.path.read_bytes()
        with patch.object(main, "locked", return_value=True):
            self.ctrl.on_drop(b.id, data, 1)
            self.ctrl.toggle_zone(a.id)
        self.assertEqual(initial, self.path.read_bytes())
        self.ctrl.on_drop(c.id, data, 1)
        self.assertEqual(self.ctrl.cfg.zones, [b, c, a])
        self.ctrl.on_drop(b.id, data, 0)
        self.assertEqual(cm.load(self.path).zones, [a, b, c])

    def test_live_insertion_releases_and_real_label_toggle(self):
        block = self.bar._blocks[0]
        before = [b.x() for b in block.buttons.values()]
        block.preview_slot(3, 0)
        QTest.qWait(220)
        self.assertLess(block.buttons[1].x(), before[1])
        self.assertTrue(block.buttons[0].drag_ghost)
        block.clear_slot(True)
        self.assertEqual(before, [b.x() for b in block.buttons.values()])
        self.assertFalse(block.buttons[0].drag_ghost)
        original = self.bar.width()
        QTest.mouseClick(block.label, Qt.LeftButton, Qt.ShiftModifier)
        self.assertFalse(self.ctrl.cfg.zones[0].collapsed)
        QTest.mouseClick(block.label, Qt.LeftButton)
        self.app.processEvents()
        self.assertTrue(cm.load(self.path).zones[0].collapsed)
        self.assertLess(self.bar.width(), original)
        self.assertTrue(self.bar._blocks[0].label.isVisible())
        self.assertFalse(self.bar._blocks[0].buttons[0].isVisible())

    def test_dot_focus_is_temporary_and_all_four_edges_work(self):
        for edge in cm.EDGES:
            self.ctrl.cfg.bar.edge = edge
            self.bar._tab.set_edge(edge)
            self.bar.hide_bar()
            tab = self.bar._tab
            self.assertTrue(tab.isVisible())
            QTest.mouseClick(tab, Qt.LeftButton, pos=tab.rect().center())
            self.assertEqual([b.compact for b in self.bar._blocks], [True, False, True])
            self.assertFalse(any(z.collapsed for z in self.ctrl.cfg.zones))
            self.bar.hide_bar()
            self.bar.show_bar()
            self.assertFalse(any(b.compact for b in self.bar._blocks))

    def test_tray_and_hotkey_profile_switch_restore_active_mode(self):
        self.ctrl._fill_profiles_menu()
        self.assertEqual(len(self.ctrl._profiles_menu.actions()), 5)
        self.ctrl._profiles_menu.actions()[2].trigger()
        self.assertEqual(cm.load(self.path).active_name, "股票")
        with patch.object(main.search, "unbind_modes"):
            self.ctrl._mode_hotkeys = {0, 1}
            self.ctrl._on_hotkey(main.search.MODE_HOTKEY)
            self.ctrl._mode_hotkeys.clear()
        self.assertEqual(self.ctrl.cfg.active_name, "我的分区")
        self.assertEqual(self.ctrl.cfg.zones[0].apps[0].name, "Zotero")

    def test_bad_save_cannot_switch_layout(self):
        with patch.object(cm, "save", side_effect=OSError), patch.object(QMessageBox, "warning") as message:
            self.ctrl.switch_profile(2)
        message.assert_called_once()
        self.assertEqual(self.ctrl.cfg.active_index, 0)

    def test_new_window_cancels_bounce_and_foreground_cancels_flash(self):
        button = self.bar._blocks[0].buttons[0]
        key = button.key
        self.bar.launch_bounce(key)
        self.assertIn(key, self.bar._launches)
        self.group()
        self.assertNotIn(key, self.bar._launches)
        self.ctrl._shell_event(0x8006, 1)
        self.assertIn(key, self.bar._alerts)
        self.assertGreater(button.attention, 0)
        self.bar.set_foreground(2)
        self.bar._step_activity()
        self.assertTrue(button.foreground)
        self.assertNotIn(key, self.bar._alerts)
        self.assertEqual(button.attention, 0.)
        self.assertFalse(self.bar._activity.isActive())

    def test_preview_click_close_only_one_pid_and_release(self):
        group = self.group()
        shelf = self.bar.preview
        shelf.present(self.bar._blocks[0].buttons[0], group)
        QTest.qWait(270)
        with patch.object(windows, "close_window") as close, patch.object(windows, "belongs_to", return_value=True):
            QTest.mouseClick(shelf, Qt.LeftButton, pos=shelf.boxes[1][1].center().toPoint())
            close.assert_called_once_with(2)
            self.ctrl._close_one(2, 99)
            close.assert_called_once_with(2)
        with patch.object(self.ctrl, "_choose_window") as choose:
            QTest.mouseClick(shelf, Qt.LeftButton, pos=shelf.boxes[0][0].center().toPoint())
            choose.assert_called_once_with(group[0])
        self.assertFalse(shelf.thumbs or shelf.isVisible() or shelf.delay.isActive())

    def test_wheel_order_is_stable_despite_z_order_changes(self):
        group = self.group()
        self.ctrl._foreground = 1
        with patch.object(self.ctrl, "_choose_window") as choose:
            self.ctrl.cycle_window("zotero", 1)
            self.ctrl._windows_by_key["zotero"] = list(reversed(group))
            self.ctrl.cycle_window("zotero", 1)
            self.ctrl.cycle_window("zotero", -1)
        self.assertEqual([call.args[0].hwnd for call in choose.call_args_list], [2, 3, 2])

    def test_minimize_restore_timing_and_cancellation(self):
        cfg = self.ctrl.cfg
        cfg.bar.minimize_anim = True
        cfg.bar.motion_mode = "custom"
        cfg.bar.effects = {"genie": {"speed": 200}, "restore": {"speed": 50}}
        self.ctrl.apply_config(cfg)
        bar = self.ctrl.bar
        rect = QRect(40, 90, 340, 200)
        self.assertTrue(bar.animate_minimize("test", rect, hwnd=19, pid=2))
        self.assertAlmostEqual(bar._min_anims[0]["duration"], .11)
        QTest.qWait(56)
        shrink = bar._min_anims[0]["overlay"]
        done = []
        bar.animate_minimize("test", rect, hwnd=19, pid=2, reverse=True, done=lambda: done.append(True))
        self.assertTrue(shrink.disposed)
        self.assertAlmostEqual(bar._min_anims[0]["duration"], .44)
        self.assertAlmostEqual(bar._min_anims[0]["overlay"].t, shrink.t)
        bar.stop_minimize()
        bar.stop_minimize()
        self.assertEqual(done, [True])

    def test_avoid_restores_collapsed_state(self):
        self.bar.hide_bar()
        self.bar.avoid(True)
        self.assertFalse(self.bar._tab.isVisible() or self.bar.isVisible())
        self.bar.avoid(False)
        self.assertTrue(self.bar._tab.isVisible() and not self.bar.isVisible())

    def test_all_effects_configurable_in_editor(self):
        dlg = self.editor()
        self.assertEqual(dlg.tabs.count(), 5)
        dlg.tabs.setCurrentIndex(2)
        dlg.motion_mode_combo.setCurrentIndex(dlg.motion_mode_combo.findData("custom"))
        dlg.minimize_check.setChecked(True)
        for i, key in enumerate(effects.EFFECTS):
            dlg.fx_choice.setCurrentIndex(i)
            dlg.fx_toggle.setChecked(False)
            dlg.fx_sliders["speed"].setValue(156)
            dlg.fx_sliders["intensity"].setValue(62)
            dlg.fx_sliders["spring"].setValue(17)
            self.assertFalse(effects.effect(key, dlg.cfg.bar).enabled)
            dlg.fx_toggle.setChecked(True)
            actual = effects.effect(key, dlg.cfg.bar)
            self.assertEqual((actual.speed, actual.spring, actual.intensity), (1.56, .17, .62))
        self.assertEqual(len(dlg.cfg.bar.effects), len(effects.EFFECTS))
        self.assertEqual(cm._decode(json.dumps(dlg.cfg.to_dict()).encode()), dlg.cfg)
        dlg.motion_enabled_check.setChecked(False)
        self.assertFalse(any(effects.effect(k, dlg.cfg.bar).enabled for k in effects.EFFECTS))
        self.assertFalse(dlg.preview_button.isEnabled())
        self.assertTrue(self.ctrl.cfg.bar.motion_enabled)
        dlg.reject()

    def test_master_off_stops_clocks_but_keeps_clicks_and_preview(self):
        cfg = self.ctrl.cfg
        cfg.bar.minimize_anim = True
        cfg.bar.motion_enabled = False
        self.ctrl.apply_config(cfg)
        button = self.bar._blocks[0].buttons[0]
        self.bar._update_magnify(button.mapToGlobal(button.rect().center()))
        button.fx.to("press", 1.)
        self.assertFalse(self.ctrl._minimize_hook or self.bar._zoom_timer.isActive() or button.fx.tracks)
        self.assertEqual(button.fx["press"], 1.)
        self.assertFalse(self.bar.animate_minimize("t", QRect(2, 2, 200, 200)))
        self.bar.preview.present(button, self.group())
        self.assertTrue(self.bar.preview.isVisible())
        self.assertFalse(self.bar.preview.fx.tracks)
        self.assertTrue(all(alpha == 1. for _, _, alpha in self.bar.preview.boxes))
        spin = NumberStepper(theme.LIGHT)
        self.addCleanup(spin.deleteLater)
        spin.show()
        spin.stepUp()
        self.assertFalse(spin.roll.isVisible())

    def test_editor_hotplug_preserves_offline_identity(self):
        self.ctrl.cfg.bar.screen, self.ctrl.cfg.bar.screen_uid = 5, "temporarily-gone"
        dlg = self.editor()
        self.assertEqual(dlg.screen_combo.currentData(), -2)
        dlg.icon_slider.setValue(36)
        self.assertEqual(dlg.cfg.bar.screen_uid, "temporarily-gone")
        dlg.screen_combo.setCurrentIndex(0)
        self.assertEqual((dlg.cfg.bar.screen, dlg.cfg.bar.screen_uid), (-1, ""))
        dlg.reject()

    def test_editor_controls_write_to_draft_and_cancel(self):
        before = self.path.read_bytes()
        dlg = self.editor()
        dlg.zone_gap.setValue(18)
        dlg.zone_collapsed.setChecked(True)
        dlg.zone_glyph.setCurrentIndex(dlg.zone_glyph.findData("code"))
        self.assertEqual((dlg.cfg.zones[0].spacing, dlg.cfg.zones[0].glyph, dlg.cfg.zones[0].collapsed),
                         (18, "code", True))
        dlg.tabs.setCurrentIndex(1)
        dlg.skin_pickers["liquid"].click()
        dlg.theme_combo.setCurrentIndex(dlg.theme_combo.findData("dark"))
        dlg.icon_gap_slider.setValue(13)
        dlg.label_style_combo.setCurrentIndex(dlg.label_style_combo.findData("hover"))
        self.assertEqual(dlg.cfg.bar.skin, "liquid")
        self.assertEqual(dlg.cfg.bar.theme, "dark")
        self.assertEqual(dlg.cfg.bar.icon_gap, 13)
        dlg.mode_list.setCurrentRow(3)
        self.assertEqual(dlg.cfg.active_name, "编程")
        dlg.reject()
        self.assertEqual(self.path.read_bytes(), before)

    def test_backup_is_staged_before_save(self):
        before = self.path.read_bytes()
        cfg = sample()
        cfg.active_name = "测试模式"
        cfg.bar.skin = "oled"
        path = self.path.parent/"good.json"
        cm.export_config(cfg, path)
        dlg = self.editor()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            dlg._load_backup(str(path))
        self.assertEqual(dlg.cfg.active_name, "测试模式")
        self.assertEqual(self.path.read_bytes(), before)
        dlg.save_button.click()
        QTest.qWait(120)
        self.assertEqual(cm.load(self.path).bar.skin, "oled")
        self.assertEqual(Path(str(self.path)+".bak").read_bytes(), before)
        QTest.qWait(360)

    def test_custom_icon_kept_when_editing_arguments(self):
        chosen = cm.AppItem("demo", "test/demo.exe", icon=encode_icon(str(Path(__file__).resolve().parents[1]/"app.ico")))
        dlg = AppEditDialog(chosen)
        self.addCleanup(dlg.deleteLater)
        dlg.args_edit.setText("/example")
        self.assertEqual(dlg.result_app().icon, chosen.icon)
        dlg._clear_icon()
        self.assertEqual(dlg.result_app().icon, "")

    def test_grid_rows_target_the_right_item_without_clipping(self):
        cfg = self.ctrl.cfg
        cfg.zones = [cm.Zone("很长的分区名称" * 18, [cm.AppItem(str(i), f"test/a{i}.exe")
                                                    for i in range(11)])]
        cfg.bar.magnify = False
        with patch.object(self.bar, "_available_width", return_value=210):
            self.ctrl.apply_config(cfg, persist=False)
            self.app.processEvents()
            bar = self.ctrl.bar
            block = bar._blocks[0]
            self.assertLessEqual(bar.width(), 210)
            self.assertEqual(block.columns, 4)
            for i, btn in block.buttons.items():
                r = QRect(btn.mapTo(bar, QPoint()), btn.size())
                self.assertTrue(bar.rect().contains(r), (r, bar.rect()))
                n = btn.mapTo(block, btn.rect().center())
                self.assertEqual(block._slot(n.x(), n.y()), i)
                self.assertEqual(block._slot(n.x()+4, n.y()), i+1)
            positions = [b.pos() for b in block.buttons.values()]
            block.preview_slot(7, 2)
            QTest.qWait(235)
            self.assertEqual(block.buttons[4].pos(), positions[3])
            block.clear_slot(True)
            self.assertEqual(positions, [b.pos() for b in block.buttons.values()])

    def test_qt_drag_enter_move_shift_release_and_actual_drop(self):
        from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
        source, target = self.bar._blocks[:2]
        zone_id = target.zone.id
        mime = QMimeData()
        mime.setData(MIME_APP, source.buttons[1].drag_data)
        point = target.buttons[0].mapTo(target, QPoint(3, 13))
        def send(kind, modifiers):
            event = kind(point.toPointF(), Qt.MoveAction, mime, Qt.LeftButton, modifiers)
            QApplication.sendEvent(target, event)
            return event.isAccepted()
        self.assertTrue(send(QDragEnterEvent, Qt.ShiftModifier))
        self.assertEqual(target.insertion, -1)
        self.assertTrue(send(QDragMoveEvent, Qt.NoModifier))
        self.assertEqual(target.insertion, 0)
        self.assertFalse(send(QDragMoveEvent, Qt.ShiftModifier))
        self.assertEqual(target.insertion, -1)
        self.assertFalse(send(QDropEvent, Qt.ShiftModifier))
        self.assertEqual(len(self.ctrl.cfg.find_zone(zone_id).apps), 1)
        self.assertTrue(send(QDragEnterEvent, Qt.NoModifier))
        self.assertTrue(send(QDropEvent, Qt.NoModifier))
        self.assertEqual([a.name for a in cm.load(self.path).find_zone(zone_id).apps],
                         ["Obsidian", "Chrome"])

    def test_side_dock_uses_narrow_columns(self):
        cfg = self.ctrl.cfg
        cfg.zones[0].apps += [cm.AppItem(str(i), f"test/{i}.exe") for i in range(12)]
        for edge in ("left", "right"):
            cfg.bar.edge = edge
            self.ctrl.apply_config(cfg, persist=False)
            self.app.processEvents()
            self.assertLess(self.bar.width(), self.bar._screen_geometry().width() // 2)
            self.assertTrue(self.bar._work_area().contains(self.bar.frameGeometry()))
            for btn in self.bar._icon_buttons():
                self.assertTrue(self.bar.rect().contains(QRect(btn.mapTo(self.bar, QPoint()), btn.size())))

    def test_hiding_badges_preserves_preview_and_wheel(self):
        self.ctrl.cfg.bar.show_running = False
        self.group()
        btn = self.bar._blocks[0].buttons[0]
        self.assertFalse(btn.show_status)
        self.assertEqual(len(btn.windows), 3)
        self.bar.preview.schedule(btn)
        self.assertTrue(self.bar.preview.delay.isActive())

    def test_only_last_pending_restore_can_take_focus(self):
        group = self.group()
        self.ctrl.cfg.bar.minimize_anim = True
        with patch.object(windows.user32, "IsIconic", return_value=1), \
                patch.object(windows, "belongs_to", return_value=True), patch.object(windows, "focus") as focus:
            for item in (group[0], group[1], group[1], group[-1]):
                self.assertTrue(self.ctrl._choose_window(item))
                self.assertEqual(len(self.bar._min_anims), 1)
            focus.assert_not_called()
            self.bar.stop_minimize()
            focus.assert_called_once_with(3, 33)

    def test_restore_off_mid_effect_completes_without_stale_overlay(self):
        cfg = self.ctrl.cfg
        cfg.bar.minimize_anim = True
        cfg.bar.motion_mode = "custom"
        cfg.bar.effects = {"restore": {"enabled": True}}
        self.ctrl.apply_config(cfg)
        self.assertTrue(self.bar.animate_minimize("test", QRect(40, 90, 340, 200),
                                                  hwnd=19, pid=2, reverse=True))
        cfg.bar.effects["restore"]["enabled"] = False
        self.ctrl._sync_minimize_hook()
        self.assertFalse(self.bar._min_anims)
        self.assertTrue(self.ctrl._minimize_hook)

    def test_auto_hide_off_shows_bar_and_updates_menu(self):
        cfg = self.ctrl.cfg
        cfg.bar.auto_hide = True
        self.ctrl.apply_config(cfg, persist=False)
        self.assertTrue(self.bar._tab.isVisible())
        cfg.bar.theme = "dark"
        cfg.bar.auto_hide = False
        self.ctrl.apply_config(cfg, persist=False)
        self.assertTrue(self.bar.isVisible())
        self.assertFalse(self.bar._tab.isVisible())
        self.assertEqual(self.ctrl._tray_menu.styleSheet(), main._menu_qss(self.ctrl.theme))

    def test_migration_saves_once_and_leaves_backup_intact(self):
        original = self.path.read_bytes()
        cfg = cm.load(self.path)
        cfg.bar.screen = 0
        self.ctrl.desktop = self.ctrl._discover = True
        self.addCleanup(setattr, self.ctrl, "desktop", False)
        with patch.object(profiles, "discover", return_value=[]), \
                patch.object(displays, "identity", return_value="stable-id"):
            self.ctrl._initialize_config(cfg, startup=True)
        self.ctrl.desktop = False
        self.assertEqual(cm.load(self.path).bar.screen_uid, "stable-id")
        self.assertEqual(Path(str(self.path)+".bak").read_bytes(), original)
        self.assertEqual(len(cm.load(self.path).layouts()), 5)

    def test_unrelated_hotkeys_pass_through(self):
        import ctypes
        from ctypes import wintypes as wt
        msg = wt.MSG()
        msg.message = main.search.WM_HOTKEY
        msg.wParam = 102
        with patch.object(self.ctrl._hotkey_filter, "_callback") as callback:
            self.assertFalse(self.ctrl._hotkey_filter.nativeEventFilter(None, ctypes.addressof(msg)))
            callback.assert_not_called()
            msg.wParam = main.search.MODE_HOTKEY + 3
            self.assertTrue(self.ctrl._hotkey_filter.nativeEventFilter(None, ctypes.addressof(msg)))
            callback.assert_called_once_with(msg.wParam)

    def test_side_preview_stays_local_and_pages(self):
        group = self.group()
        for edge in ("left", "right"):
            self.ctrl.cfg.bar.edge = edge
            self.ctrl.apply_config(self.ctrl.cfg, persist=False)
            self.app.processEvents()
            shelf = self.bar.preview
            shelf.present(self.bar._blocks[0].buttons[0], group*3)
            self.assertGreater(shelf.pages, 1)
            self.assertFalse(self.bar.frameGeometry().intersects(shelf.frameGeometry()))
            self.assertTrue(self.bar._work_area().contains(shelf.frameGeometry()))
            QTest.mouseClick(shelf, Qt.LeftButton, pos=QPoint(shelf.width()-25, shelf.height()-10))
            self.assertEqual(shelf.page, 1)
            shelf.dismiss()

    def test_queued_window_does_not_replace_drag_source_until_drop(self):
        initial = self.bar._blocks[0].buttons[0]
        self.bar.drag_started()
        new = windows.WindowInfo(2001, "测试", 400, "test/other.exe", False, (20, 30, 400, 320))
        self.bar.set_running([new])
        self.assertIs(initial, self.bar._blocks[0].buttons[0])
        self.assertIsNone(self.bar._running_block)
        self.ctrl.switch_profile(1)
        self.assertEqual(self.ctrl.cfg.active_index, 0)
        self.bar.drag_finished()
        self.assertIsNotNone(self.bar._running_block)

    def test_valid_settings_preview_replaces_its_own_previous_animation(self):
        dlg = EditorDialog(self.ctrl.cfg, self.ctrl.icons, self.ctrl.theme, self.bar,
                           on_preview=lambda cfg: self.ctrl.apply_config(cfg, False, True))
        self.addCleanup(dlg.deleteLater)
        dlg.preview_minimize.connect(lambda: self.ctrl._preview_minimize(dlg))
        dlg.minimize_check.setChecked(True)
        for ms in (460, 340, 220):
            dlg.min_ms_spin.setValue(ms)
            dlg.preview_button.click()
            self.assertEqual(len(self.bar._min_anims), 1)
            self.assertAlmostEqual(self.bar._min_anims[0]["duration"], ms / 1000.)
        self.assertFalse(cm.load(self.path).bar.minimize_anim)

    def test_unique_default_mode_name_and_rename(self):
        from app.preferences import QInputDialog
        dlg = self.editor()
        with patch.object(QInputDialog, "getText", side_effect=lambda *args, **kw: (kw["text"], True)):
            self.assertEqual(dlg._mode_name("新建", "科研"), "科研 2")
            self.assertEqual(dlg._mode_name("重命名", dlg.cfg.active_name, rename=True), "")


class Discovery(unittest.TestCase):
    def test_desktop_links_known_app_slots_and_exclusions(self):
        from app import importer
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as s:
            root = Path(tmp)
            start = root / "programs"
            start.mkdir()
            (start/"启动").mkdir()
            (start/"启动"/"Word.lnk").touch()
            (start/"Windows PowerShell 5.1.lnk").touch()
            (start/"Origin 2024 示例数据.lnk").touch()
            (start/"修复或卸载Origin 2024.lnk").touch()
            (root/"股票行情.lnk").touch()
            (root/"证券交易终端.lnk").touch()
            (root/"Docker Desktop.lnk").touch()
            (root/"Docker Desktop.exe").touch()
            (root/"项目资料").mkdir()
            (root/"项目资料"/"Zotero.lnk").touch()
            s.enter_context(patch.object(importer, "list_pinned", return_value=[]))
            s.enter_context(patch.object(importer, "START_MENU_DIRS", [str(start)]))
            s.enter_context(patch.object(winapi, "local_desktops", return_value=[str(root)]))
            s.enter_context(patch.object(profiles, "_installed_apps", return_value=[
                cm.AppItem("终端", r"shell:AppsFolder\Microsoft.WindowsTerminal_example!App")]))
            apps = profiles.discover()
            self.assertEqual({a.name for a in apps}, {"股票行情", "证券交易终端",
                                                     "Docker Desktop", "Windows PowerShell 5.1", "终端"})
            self.assertEqual(len(apps), 5)
            self.assertEqual(main.app_match_key(apps[-1].path), "windowsterminal")

    def test_unregistered_package_names_are_skipped(self):
        with patch.dict(os.environ, {"LOCALAPPDATA": "fake"}), \
                patch.object(os, "listdir", return_value=["OpenAI.Codex_test", "another_example"]), \
                patch.object(winapi, "packaged_item", return_value=None) as check:
            self.assertEqual(list(profiles._installed_apps()), [])
            check.assert_called_once_with(r"shell:AppsFolder\OpenAI.Codex_test!App")

    def test_reject_non_object_settings_and_duplicate_name(self):
        raw = sample().to_dict()
        raw["bar"] = []
        with self.assertRaises(ValueError):
            cm._decode(json.dumps(raw).encode())
        raw["bar"] = {}
        raw["profiles"] = [dict(name="我的分区", zones=raw["zones"])]
        raw["active_name"] = " "
        with self.assertRaises(ValueError):
            cm._decode(json.dumps(raw).encode())
