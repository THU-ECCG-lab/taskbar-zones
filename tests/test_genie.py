"""整窗缩入的坐标、方向、曲线和临时 DWM 资源。无需访问用户窗口。"""
import unittest
from unittest.mock import patch, call

from PySide6.QtCore import QRect

from app.genie import Funnel
from app import window_frame as dwm


class FunnelTests(unittest.TestCase):
    src = QRect(500, 400, 810, 490)
    texture = (810, 490)
    destinations = {
        "bottom": QRect(1100, 1020, 32, 32), "top": QRect(660, 20, 32, 32),
        "right": QRect(1500, 510, 32, 32), "left": QRect(10, 730, 32, 32),
    }

    def test_full_window_first_frame_and_no_mirroring(self):
        for edge, dest in self.destinations.items():
            with self.subTest(edge=edge):
                f = Funnel(self.src, dest, edge)
                self.assertEqual(f.horizontal, edge in ("left", "right"))
                axis = 0 if f.horizontal else 1
                full = sorted(f.frame(0, self.texture, f.count))
                self.assertGreater(len(full), 1)
                self.assertEqual(full[0][0][:2], (0, 0))
                self.assertEqual(full[-1][0][2:], self.texture)
                for (l, t, r, b), rect in full:
                    self.assertEqual(rect, (l + 500, t + 400, r + 500, b + 400))
                for time in (0.2, 0.46, 0.73, 0.94):
                    bands = sorted(f.frame(time, self.texture, f.count))
                    self.assertTrue(bands)
                    for (a, x), (b, y) in zip(bands, bands[1:]):
                        self.assertEqual(a[axis + 2], b[axis])
                        self.assertEqual(x[axis + 2], y[axis])
                        self.assertLess(x[axis], x[axis + 2])
                self.assertFalse(f.frame(1, self.texture, f.count))

    def test_near_edge_reaches_target_before_far_edge(self):
        for edge, dest in self.destinations.items():
            with self.subTest(edge=edge):
                f = Funnel(self.src, dest, edge)
                axis = 0 if f.horizontal else 1
                side = 1 - axis
                for time in (0.46, 0.72, 0.9):
                    bands = f.frame(time, self.texture, f.count)
                    tail, neck = bands[0][1], bands[-1][1]
                    self.assertEqual(neck[axis + (2 if f.sign > 0 else 0)],
                                     dest.center().toTuple()[axis])
                    self.assertAlmostEqual((neck[side + 2] + neck[side]) / 2,
                                           dest.center().toTuple()[side], delta=1)
                    self.assertLess(neck[side + 2] - neck[side], tail[side + 2] - tail[side])
                self.assertLess(len(f.frame(0.92, self.texture, f.count)), f.count)

    def test_distant_display_and_limited_compositor_capacity(self):
        f = Funnel(self.src, QRect(-1920, 960, 30, 30), "bottom")
        self.assertTrue(f.horizontal)
        self.assertEqual(f.sign, -1)
        self.assertEqual(len(f.frame(0.5, self.texture, 25)), 25)
        self.assertEqual(f.frame(0.6, self.texture, 25)[-1][1][0], f.origin - f.distance)


class WindowSlicesTests(unittest.TestCase):
    def test_protected_or_recycled_handle_is_not_used(self):
        def identify(hwnd, owner):
            owner._obj.value = 91
            return 1

        def protected(hwnd, affinity):
            affinity._obj.value = 17
            return 1

        with patch.object(dwm._user, "GetWindowThreadProcessId", identify), \
             patch.object(dwm._user, "GetWindowDisplayAffinity", protected), \
             patch.object(dwm, "_register") as register:
            self.assertFalse(dwm.allowed(100, 37))
            self.assertFalse(dwm.WindowSlices(200, 100, 91, 32).handles)
            register.assert_not_called()

    def test_partial_registration_or_lost_window_releases_each_handle_once(self):
        def size(handle, output):
            output._obj.cx, output._obj.cy = 812, 522
            return 0

        for capacity in (3, 20):
            with self.subTest(capacity=capacity):
                handles = iter(range(1, capacity + 1))

                def register(canvas, hwnd, handle):
                    handle._obj.value = next(handles, None)
                    return 0 if handle._obj.value else -1

                with patch.object(dwm, "allowed", return_value=True), \
                     patch.object(dwm, "_size", size), patch.object(dwm, "_register", register), \
                     patch.object(dwm, "_update", return_value=-1), patch.object(dwm, "_unregister") as release:
                    preview = dwm.WindowSlices(100, 200, 91, 64)
                    if capacity == 20:
                        self.assertEqual(len(preview.handles), capacity)
                        self.assertFalse(preview.render([((0, 0, 800, 3), (1, 1, 801, 4))], 255))
                    self.assertFalse(preview.handles)
                    preview.close()
                    self.assertEqual(release.call_args_list, [call(i + 1) for i in range(capacity)])
