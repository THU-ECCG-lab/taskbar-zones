"""帧调度、过渡打断、保存结果和便携版入口。全部使用合成数据。"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QRect
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from app import config, importer, startup, theme
from app.editor import EditorDialog
from app.genie import GenieOverlay
from app.icons import IconProvider
from app.motion import Motion, rate, spring
from app.widgets import IconButton


class MotionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def test_screen_timing_and_cross_display(self):
        def screen(hz):
            return SimpleNamespace(refreshRate=lambda: hz, geometry=lambda: QRect(0, 0, 1920, 1080),
                                   devicePixelRatio=lambda: 1.)
        self.assertEqual(rate(screen(0)), 60)
        self.assertEqual(rate(screen(60), screen(180)), 180)
        self.assertLessEqual(rate(screen(360)), 180)
        overlay = GenieOverlay(QRect(0, 0, 920, 576), QRect(900, 1000, 26, 26),
                               "bottom", theme.LIGHT, screen(60), screen(180))
        self.addCleanup(overlay.dispose)
        self.assertEqual(overlay.hz, 180)
        self.assertFalse(overlay.live)
        overlay.progress(.5)
        self.assertTrue(overlay.strips)

    def test_a_reversed_track_ends_once_and_stops(self):
        w = QWidget()
        self.addCleanup(w.deleteLater)
        fx = Motion(w)
        fx.to("open", 1., 255, spring)
        QTest.qWait(78)
        mid = fx["open"]
        self.assertGreater(mid, .01)
        fx.to("open", 0., 85)
        self.assertEqual(mid, fx["open"])
        self.assertEqual(len(fx.tracks), 1)
        QTest.qWait(155)
        self.assertFalse(fx.isActive())
        self.assertEqual(fx["open"], 0.)

    def test_zoom_at_same_time_is_independent_of_refresh_rate(self):
        results = []
        for hz in (60, 120, 180):
            button = IconButton(None, theme.LIGHT, 24, "#4488ee", max_scale=1.5)
            button.zoom_target = 1.5
            for _ in range(hz // 10):
                button.step_zoom(1 / hz)
            results.append(button.zoom)
            button.deleteLater()
        self.assertAlmostEqual(min(results), max(results), places=5)

    def test_failed_save_can_retry_and_does_not_report_success(self):
        attempts = iter((False, True))
        dlg = EditorDialog(config.Config([config.Zone("Demo")]), IconProvider(), theme.DARK,
                           on_save=lambda cfg: next(attempts))
        self.addCleanup(dlg.deleteLater)
        dlg.show()
        dlg.save_button.click()
        QTest.qWait(110)
        self.assertEqual(dlg.save_button.state, "idle")
        self.assertTrue(dlg.tabs.isEnabled() and dlg.isVisible())
        dlg.save_button.click()
        dlg.save_button.click()
        QTest.qWait(120)
        self.assertEqual(dlg.save_button.state, "done")
        QTest.qWait(330)
        self.assertEqual(dlg.result(), 1)

    def test_first_start_on_empty_desktop_and_existing_opt_out(self):
        with patch.object(importer, "list_pinned", side_effect=AssertionError):
            cfg = importer.seed_config()
        self.assertTrue(cfg.zones and cfg.bar.minimize_anim)
        self.assertEqual(cfg.bar.minimize_ms, 320)
        opts = config.BarOptions.from_dict({"minimize_ms": 440, "minimize_anim": False})
        self.assertFalse(opts.minimize_anim)
        self.assertEqual(opts.minimize_ms, 440)

    def test_portable_startup_points_at_executable(self):
        with patch.object(sys, "frozen", True, create=True):
            self.assertEqual(startup.run_bat_path(), sys.executable)
            self.assertIn(sys.executable, startup._vbs_content())
        self.assertTrue(startup.run_bat_path().endswith("run.bat"))
