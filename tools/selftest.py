"""隔离自测。使用临时配置、合成应用、虚拟显示器和模拟的系统接口。

运行 python tools/selftest.py。可选 --shell 在临时目录执行标记脚本。
真实 Windows 最小化事件用 tools/check_minimize.py 单独检查。
"""

from __future__ import annotations

import copy
import json
import os
from contextlib import ExitStack
from unittest.mock import patch
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from PySide6.QtCore import QByteArray  # noqa: E402
from PySide6.QtCore import QMimeData, QPoint, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication, QSystemTrayIcon  # noqa: E402

from app import config as cm, importer, theme as tm, winapi, windows  # noqa: E402
from app.main import Controller  # noqa: E402
from app.widgets import MIME_APP, MIME_WINDOW, IconButton  # noqa: E402

PASS, FAIL = [], []

def simulate_shell(message, address):
    """让真实 appbar_reserve 处理边界，模拟最外层 Shell 调用。"""
    if message == winapi.ABM_GETSTATE:
        return simulate_shell.flags
    if message == winapi.ABM_SETSTATE:
        simulate_shell.flags = address._obj.lParam
    return 1


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASS.append(name)
        line = f"  [PASS] {name}"
    else:
        FAIL.append(f"{name} {detail}".strip())
        line = f"  [FAIL] {name} {detail}"
    print(line)


def pump(app: QApplication, ms: int = 300) -> None:
    end = time.time() + ms / 1000.0
    while time.time() < end:
        app.processEvents()
        time.sleep(0.02)


def wait_for(predicate, timeout: float = 3.0, step: float = 0.05, app=None) -> bool:
    """等待某个条件成立；这期间要持续跑事件循环，否则 QTimer 不会触发。"""
    end = time.time() + timeout
    while time.time() < end:
        if app is not None:
            app.processEvents()
        if predicate():
            return True
        time.sleep(step)
    return False


def main() -> int:
    with ExitStack() as scope:
        temp = scope.enter_context(tempfile.TemporaryDirectory())
        scope.enter_context(patch.object(cm, "CONFIG_PATH", os.path.join(temp, "config.json")))
        scope.enter_context(patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}))
        scope.enter_context(patch.object(QSystemTrayIcon, "show"))
        scope.enter_context(patch.object(QSystemTrayIcon, "showMessage"))
        scope.enter_context(patch.object(winapi.shell32, "SHAppBarMessage", simulate_shell))
        simulate_shell.flags = 0
        scope.enter_context(patch.object(winapi, "set_minimize_hook", return_value=7))
        scope.enter_context(patch.object(winapi, "clear_minimize_hook"))
        mock_window = windows.WindowInfo(101, "Demo", 32, "sample://App0.exe", False, (40, 60, 400, 300))
        scope.enter_context(patch.object(windows, "list_windows", return_value=[mock_window]))
        print("Qt 离屏自测，模拟 AppBar、窗口枚举、系统任务栏和最小化钩子")

        print("\n[1] 配置读写")
        cfg = cm.Config()
        cfg.bar.hotkey_search = False
        cfg.bar.icon_size = 26
        for number, count in enumerate((4, 1, 2, 1)):
            items = [cm.AppItem(f"App{number * 10 + i}", f"sample://App{number * 10 + i}.exe")
                     for i in range(count)]
            cfg.zones.append(cm.Zone(f"分区{number}", items))
        cfg.bar.auto_hide = False
        cm.save(cfg, cm.CONFIG_PATH)
        loaded = cm.load(cm.CONFIG_PATH)
        check("分区数量一致", len(loaded.zones) == len(cfg.zones), f"{len(loaded.zones)} != {len(cfg.zones)}")
        check("程序路径一致", loaded.to_dict()["zones"] == cfg.to_dict()["zones"])

        print("\n[2] 判重与分类")
        check("lnk 判重键相同", cm.app_key(r"C:\a\Word.lnk") == cm.app_key(r"D:\b\Word.lnk"))
        check("分类：Excel -> 办公", importer.classify("Excel") == "办公")
        check("分类：PyCharm -> 开发", importer.classify("PyCharm 2024.1") == "开发")
        check("分类：Steam -> 娱乐", importer.classify("Steam") == "娱乐")

        winapi.init_dpi_awareness()
        app = QApplication(sys.argv)

        print("\n[3] 图标与快捷方式")
        missing = []
        from app.icons import IconProvider

        icons = IconProvider()
        for zone in cfg.zones:
            for item in zone.apps:
                if icons.pixmap(item.path, 30, 2.0, zone.color).isNull():
                    missing.append(item.name)
        check("全部图标可渲染", not missing, f"缺失: {missing}")

        print("\n[4] ShellExecute 启动")
        if "--shell" in sys.argv:
            marker = os.path.join(temp, "launched.txt")
            script = os.path.join(temp, "test.cmd")
            with open(script, "wb") as fp:
                fp.write(b'@echo off\r\n> "%~dp0launched.txt" echo launched\r\n')
            check("shell_open 返回成功", winapi.shell_open(script))
            check("临时脚本确实被执行", wait_for(lambda: os.path.exists(marker), 5.0))
        else:
            print("    跳过真实 ShellExecute。使用 --shell 可单独启用。")

        print("\n[5] 分区栏 / 自动收起 / 热加载")
        ctrl = Controller(app)
        scope.callback(ctrl._cleanup)
        pump(app, 400)
        check("分区栏已显示", ctrl.bar.isVisible())
        block_count = len(ctrl.bar._blocks)
        check("分区块数量与配置一致", block_count == len(ctrl.cfg.zones), f"{block_count} != {len(ctrl.cfg.zones)}")

        ctrl.bar.set_auto_hide(True)
        pump(app, 300)
        check("自动收起后隐藏", not ctrl.bar.isVisible())
        check("收起后出现小标签", ctrl.bar._tab.isVisible())
        ctrl.bar.show_bar()
        pump(app, 200)
        check("展开后恢复显示", ctrl.bar.isVisible())
        check("展开后小标签隐藏", not ctrl.bar._tab.isVisible())
        ctrl.bar.set_auto_hide(False)

        on_disk = cm.load(cm.CONFIG_PATH)
        on_disk.zones.append(cm.Zone(name="测试分区", color="#EF4444"))
        cm.save(on_disk, cm.CONFIG_PATH)
        check("文件改动后自动重载", wait_for(lambda: len(ctrl.bar._blocks) == block_count + 1, 4.0, app=app),
              f"当前 {len(ctrl.bar._blocks)} 块")

        print("\n[6] 跨分区移动并落盘")
        if len(ctrl.cfg.zones) >= 2:
            source, target = ctrl.cfg.zones[0], ctrl.cfg.zones[1]
            if source.apps:
                moved = source.apps[0]
                before = len(target.apps)
                ctrl._move_app(moved, target)
                pump(app, 150)
                check("目标分区增加一个程序", len(target.apps) == before + 1)
                check("移动结果已写入文件",
                      any(a.name == moved.name for a in cm.load(cm.CONFIG_PATH).zones[1].apps))

        print("\n[6b] 移除程序后栏宽不塌")
        if ctrl.cfg.zones and ctrl.cfg.zones[0].apps:
            zone0 = ctrl.cfg.zones[0]
            victim = zone0.apps[0]
            width_before = ctrl.bar.width()
            ctrl._remove_app(victim)
            pump(app, 300)
            need = ctrl.bar._lay.totalSizeHint().width()
            check("移除后没有被裁切", ctrl.bar.width() >= need - 2,
                  f"宽 {ctrl.bar.width()} < 需要 {need}")
            check("移除后宽度确实变小", ctrl.bar.width() < width_before,
                  f"{ctrl.bar.width()} >= {width_before}")

        print("\n[7] 运行窗口")
        live = windows.list_windows()
        check("能接收窗口列表", len(live) >= 1, f"{len(live)} 个")
        check("窗口都有 key", all(w.key for w in live))
        ctrl.refresh_windows()
        pump(app, 300)
        pinned_running = [
            b for block in ctrl.bar._blocks for b in block.buttons.values() if b.running
        ]
        print(f"    固定项里正在运行的有 {len(pinned_running)} 个")
        check("运行状态已同步到图标", isinstance(ctrl.bar._running, dict))

        print("\n[8] 拖放固定 / 移动")
        zone0, zone1 = ctrl.cfg.zones[0], ctrl.cfg.zones[1]
        target_exe = r"C://Windows//System32//notepad.exe"
        before = len(zone0.apps)
        mime = QMimeData()
        mime.setData(MIME_WINDOW, QByteArray(json.dumps({"key": "notepad", "path": target_exe}).encode()))
        ctrl.on_drop(zone0.id, mime)
        pump(app, 200)
        check("拖入运行窗口后新增固定项", len(zone0.apps) == before + 1, f"{len(zone0.apps)} vs {before}")
        check("新增项已落盘", any(a.path == target_exe for a in cm.load(cm.CONFIG_PATH).zones[0].apps))

        url_mime = QMimeData()
        url_mime.setUrls([QUrl.fromLocalFile(r"C://Windows//System32//mspaint.exe")])
        before = len(zone0.apps)
        ctrl.on_drop(zone0.id, url_mime)
        pump(app, 200)
        check("拖入文件也能固定", len(zone0.apps) == before + 1)

        move_mime = QMimeData()
        moved_app = zone0.apps[-1]
        move_mime.setData(MIME_APP, QByteArray(json.dumps({"path": moved_app.path, "zone": zone0.id}).encode()))
        before1 = len(zone1.apps)
        ctrl.on_drop(zone1.id, move_mime)
        pump(app, 200)
        check("拖动固定图标改归属", len(zone1.apps) == before1 + 1)
        check("归属改动已落盘",
              any(a.path == moved_app.path for a in cm.load(cm.CONFIG_PATH).zones[1].apps))

        print("\n[9] 贴底接管（AppBar）")
        ctrl.bar.set_dock("bottom")
        pump(app, 800)
        screen_w = ctrl.bar._screen_geometry().width()
        check("贴底模式铺满屏宽", abs(ctrl.bar.width() - screen_w) <= 2, f"{ctrl.bar.width()} vs {screen_w}")
        check("贴底模式已贴到屏幕底部",
              abs((ctrl.bar.y() + ctrl.bar.height()) - ctrl.bar._screen_geometry().bottom()) <= 2)
        check("系统任务栏已设为自动隐藏", winapi.taskbar_autohide_state())
        ctrl.bar.set_dock("floating")
        pump(app, 800)
        check("退回悬浮后恢复系统任务栏", not winapi.taskbar_autohide_state())

        print("\n[10] 外观：透明度 / 放大")
        look = copy.deepcopy(ctrl.cfg)
        look.bar.opacity = 0.72
        look.bar.magnify = True
        look.bar.magnify_scale = 1.5
        ctrl.bar.apply_config(look, ctrl.theme)
        pump(app, 300)
        check("透明度已套到窗口", abs(ctrl.bar.windowOpacity() - 0.72) < 0.02,
              f"{ctrl.bar.windowOpacity():.3f}")

        buttons = ctrl.bar._icon_buttons()
        check("图标按钮存在", len(buttons) > 0)
        if buttons:
            expect = IconButton.box_size(look.bar.icon_size, 1.5)
            check("格子按放大倍数预留了高度", buttons[0].height() == expect,
                  f"{buttons[0].height()} != {expect}")

            first = buttons[0]
            hover = first.mapToGlobal(QPoint(first.width() // 2, 4))
            ctrl.bar._update_magnify(hover)
            pump(app, 330)
            check("悬停的图标被放大", first.zoom > 1.4, f"zoom={first.zoom:.3f}")
            if len(buttons) > 3:
                check("远处的图标不受影响", buttons[-1].zoom < 1.05,
                      f"zoom={buttons[-1].zoom:.3f}")

            ctrl.bar._reset_magnify()
            pump(app, 330)
            check("移开后全部复原", all(abs(b.zoom - 1.0) < 0.01 for b in buttons))

        ctrl.cfg.bar.auto_hide = False
        baseline = copy.deepcopy(ctrl.cfg)

        print("\n[11] 超宽自动折行")
        bar = ctrl.bar
        single_rows = len(bar._rows)
        single_height = bar.height()
        original_avail = bar._available_width
        try:
            bar._available_width = lambda: 220
            rows = bar._plan_rows(list(bar._blocks), {})
            check("窄宽度会拆成多行", len(rows) > 1, f"{len(rows)} 行")
            bar.rebuild()
            pump(app, 400)
            check("折行后高度随行数增加", bar.height() > single_height + 20,
                  f"{bar.height()} vs {single_height}")
            check("折行后宽度不超可用宽", bar.width() <= 224, f"{bar.width()}")
            check("折行后没有空行", all(row.count() for row in bar._rows))
        finally:
            bar._available_width = original_avail
        bar.rebuild()
        pump(app, 400)
        check("恢复宽度后回到单行", len(bar._rows) == single_rows, f"{len(bar._rows)} 行")
        check("恢复后宽度恢复", bar.width() > 220, f"{bar.width()}")

        print("\n[12] 分区标签样式")
        text_cfg = copy.deepcopy(baseline)
        text_cfg.bar.show_labels = True
        text_cfg.bar.label_style = "text"
        ctrl.apply_config(text_cfg, persist=False)
        pump(app, 300)
        width_text = max((b.label.width() for b in ctrl.bar._blocks), default=0)
        dot_cfg = copy.deepcopy(text_cfg)
        dot_cfg.bar.label_style = "dot"
        ctrl.apply_config(dot_cfg, persist=False)
        pump(app, 300)
        width_dot = max((b.label.width() for b in ctrl.bar._blocks), default=0)
        check("色点标签更省横向空间", width_dot < width_text, f"{width_dot} vs {width_text}")
        check("色点标签宽度固定在 11px", width_dot <= 12, f"{width_dot}")
        if ctrl.cfg.zones:
            check("色点模式仍有分区名提示", ctrl.bar._blocks[0].toolTip() == ctrl.cfg.zones[0].name)

        print("\n[13] 多屏目标与栏数量")
        from PySide6.QtGui import QGuiApplication

        screens = QGuiApplication.screens()
        one = copy.deepcopy(baseline)
        one.bar.all_screens = False
        one.bar.screen = -1
        check("默认只建一条（主屏）", Controller._targets_for(one) == [None])
        one.bar.screen = 0
        check("可指定第 1 块屏幕", Controller._targets_for(one) == [0])
        every = copy.deepcopy(one)
        every.bar.all_screens = True
        expect = list(range(len(screens))) if len(screens) > 1 else [None]
        check("每屏一条的目标列表正确", Controller._targets_for(every) == expect,
              f"{Controller._targets_for(every)}")
        ctrl.apply_config(every, persist=False)
        pump(app, 400)
        check("栏数量与目标屏一致", len(ctrl.bars) == len(expect), f"{len(ctrl.bars)} 条")
        ctrl.apply_config(one, persist=False)
        pump(app, 400)
        check("改回单屏后只剩一条", len(ctrl.bars) == 1, f"{len(ctrl.bars)} 条")
        ctrl.apply_config(baseline, persist=False)
        pump(app, 300)

        print("\n[14] 图标缓存 LRU")
        from app.icons import MAX_CACHE, IconProvider

        provider = IconProvider()
        for i in range(MAX_CACHE + 40):
            provider.pixmap(f"C:\\nonexistent\\app{i}.exe", 24, 1.0, "#4C8DFF")
        check("缓存条数不超过上限", provider.cache_size() <= MAX_CACHE, f"{provider.cache_size()}")

        print("\n[15] 搜索框过滤")
        from app.search import SearchDialog

        dialog = SearchDialog(ctrl.theme, ctrl.icons)
        dialog.load(ctrl.cfg.zones)
        total_apps = sum(len(z.apps) for z in ctrl.cfg.zones)
        check("候选覆盖所有程序", dialog.list.count() == min(total_apps, 60),
              f"{dialog.list.count()} vs {total_apps}")
        if total_apps:
            first_name = ctrl.cfg.zones[0].apps[0].name
            dialog._refresh(first_name[:2])
            check("输入关键字可过滤", 0 < dialog.list.count() <= total_apps)
            dialog._refresh("zzz-绝不可能匹配")
            check("无匹配时结果为空", dialog.list.count() == 0)
        dialog.deleteLater()

        print("\n[16] 轮询短路")
        ctrl._win_sig = ()
        ctrl.refresh_windows()
        first_map = ctrl._windows_by_key
        ctrl.refresh_windows()
        check("窗口未变化时跳过重建", ctrl._windows_by_key is first_map)

        print("\n[17] 分区标签浮层（不另占一行）")
        bar = ctrl.bar
        opts = ctrl.cfg.bar
        if opts.show_labels and opts.magnify:
            check("标签走浮层模式", getattr(bar, "_label_overlay", False))
            slot = bar._slot_height()
            check("分区块高度只算格子", bar._blocks[0].height() == slot,
                  f"{bar._blocks[0].height()} vs {slot}")
            labels = [b.label for b in bar._blocks]
            check("标签可见且未塌成省略号", all(lb.isVisible() and lb.width() > 9 for lb in labels),
                  f"{[lb.width() for lb in labels]}")
            block0 = bar._blocks[0]
            # 图标是贴底画的，按钮控件顶部还有一块「放大预留」的空白
            button0 = next(iter(block0.buttons.values()))
            icon_top = (
                button0.mapTo(block0, QPoint(0, 0)).y()
                + button0.height()
                - IconButton.BOTTOM
                - ctrl.cfg.bar.icon_size
            )
            gap = icon_top - (block0.label.y() + block0.label.height())
            check("标签与图标间距不超过 6px", 0 <= gap <= 6, f"间距 {gap}px")

            if bar._blocks:
                target_block = bar._blocks[0]
                button = next(iter(target_block.buttons.values()))
                bar._update_magnify(button.mapToGlobal(QPoint(button.width() // 2, 4)))
                pump(app, 330)
                check("放大时该分区标签淡出", target_block.label._alpha < 0.35,
                      f"alpha={target_block.label._alpha:.2f}")
                if len(bar._blocks) > 1:
                    far = bar._blocks[-1]
                    check("其他分区标签不受影响", far.label._alpha > 0.95,
                          f"alpha={far.label._alpha:.2f}")
                bar._reset_magnify()
                pump(app, 330)
                check("移开后标签恢复", all(lb._alpha > 0.95 for lb in labels))

        print("\n[18] 副屏贴底不跑偏")
        from PySide6.QtGui import QGuiApplication

        screens = QGuiApplication.screens()
        if len(screens) > 1:
            every = copy.deepcopy(ctrl.cfg)
            every.bar.all_screens = True
            every.bar.dock = "bottom"
            every.bar.auto_hide = False
            ctrl.apply_config(every, persist=False)
            pump(app, 600)
            check("每屏一条", len(ctrl.bars) == len(screens), f"{len(ctrl.bars)} 条")
            offsets = []
            for b in ctrl.bars:
                geo = b._screen().geometry()
                offsets.append(
                    f"{b._screen().name()}: x={b.x()} y={b.y()} w={b.width()} h={b.height()} "
                    f"bottom_delta={(b.y() + b.height()) - (geo.y() + geo.height())}"
                )
            check("副屏栏贴在自己屏的底边", all("bottom_delta=0" in o for o in offsets), "; ".join(offsets))
            check("副屏栏铺满自己屏宽", all(
                abs(b.width() - b._screen().geometry().width()) <= 2 for b in ctrl.bars
            ), "; ".join(offsets))
            ctrl.apply_config(baseline, persist=False)
            pump(app, 400)

        print("\n[19] 贴合屏幕四边（悬浮）")
        base_bar = copy.deepcopy(baseline)
        base_bar.bar.edge_lock = False
        base_bar.bar.dock = "floating"
        base_bar.bar.auto_hide = False
        base_bar.bar.gap = 8
        base_bar.bar.align = "center"
        for edge in ("bottom", "top", "left", "right"):
            edge_cfg = copy.deepcopy(base_bar)
            edge_cfg.bar.edge = edge
            ctrl.apply_config(edge_cfg, persist=False)
            pump(app, 300)
            b = ctrl.bar
            area = b._work_area()
            geo = b._screen_geometry()
            detail = (
                f"edge={edge} geom=({b.x()},{b.y()},{b.width()}x{b.height()}) "
                f"area=({area.x()},{area.y()},{area.width()}x{area.height()})"
            )
            if edge == "bottom":
                ok = abs((b.y() + b.height()) - (area.y() + area.height() - 8)) <= 2
            elif edge == "top":
                ok = abs(b.y() - (area.y() + 8)) <= 2
            elif edge == "left":
                ok = abs(b.x() - (area.x() + 8)) <= 2
            else:
                ok = abs((b.x() + b.width()) - (area.right() - 8)) <= 2
            check(f"悬浮贴{edge}边位置正确", ok, detail)
            if edge in ("left", "right"):
                check(f"贴{edge}边时靠屏幕边缘", geo.contains(b.frameGeometry().center()), detail)
        ctrl.apply_config(baseline, persist=False)
        pump(app, 300)

        print("\n[20] 锁定边缘（AppBar 四边）")
        for edge in ("bottom", "top", "left", "right"):
            lock_cfg = copy.deepcopy(base_bar)
            lock_cfg.bar.edge = edge
            lock_cfg.bar.edge_lock = False
            # 每条边都从「未锁定」开始，这样 apply_config 会走一次「锁定 → 自动隐藏任务栏」
            ctrl.apply_config(lock_cfg, persist=False)
            ctrl._on_edge_lock_changed(True)
            pump(app, 700)
            b = ctrl.bar
            geo = b._screen_geometry()
            detail = f"edge={edge} geom=({b.x()},{b.y()},{b.width()}x{b.height()}) screen={geo.width()}x{geo.height()}"
            if edge == "bottom":
                ok = (abs(b.width() - geo.width()) <= 2
                      and abs((b.y() + b.height()) - geo.bottom()) <= 2)
            elif edge == "top":
                ok = (abs(b.width() - geo.width()) <= 2
                      and abs(b.y() - geo.y()) <= 2)
            elif edge == "left":
                ok = (abs(b.height() - geo.height()) <= 2
                      and abs(b.x() - geo.x()) <= 2)
            else:
                ok = (abs(b.height() - geo.height()) <= 2
                      and abs(b.x() + b.width() - geo.right()) <= 2)
            check(f"锁定{edge}边后占满整条边", ok, detail)
            check(f"锁定{edge}边后系统任务栏自动隐藏", winapi.taskbar_autohide_state(), detail)
            if edge in ("left", "right"):
                expected_x = geo.x() if edge == "left" else geo.x() + geo.width() - b.width()
                check(f"锁定{edge}边后栏靠屏幕边缘", abs(b.x() - expected_x) <= 2,
                      f"x={b.x()} expected={expected_x}")
        lock_cfg = copy.deepcopy(base_bar)
        lock_cfg.bar.edge_lock = False
        ctrl.apply_config(lock_cfg, persist=False)
        pump(app, 500)
        check("解除锁定后恢复系统任务栏", not winapi.taskbar_autohide_state())
        ctrl.apply_config(baseline, persist=False)
        pump(app, 300)

        print("\n[21] 窗口缩小动效开关")
        anim_cfg = copy.deepcopy(baseline)
        anim_cfg.bar.minimize_anim = True
        anim_cfg.bar.minimize_target = True
        anim_cfg.bar.minimize_ms = 200
        ctrl.apply_config(anim_cfg, persist=False)
        pump(app, 300)
        check("打开开关后请求注册 WinEvent 钩子", ctrl._minimize_hook != 0)
        buttons = ctrl.bar._icon_buttons()
        target_key = buttons[0].key if buttons and buttons[0].key else "notepad"
        src = ctrl.bar.frameGeometry().adjusted(-120, -90, -60, -60)
        ctrl.bar.animate_minimize(target_key, src)
        check("触发后存在缩入浮层", len(ctrl.bar._min_anims) >= 1, f"{len(ctrl.bar._min_anims)} 个")
        check("浮层已显示", ctrl.bar._min_anims and ctrl.bar._min_anims[0]["overlay"].isVisible())
        anim_done = wait_for(lambda: not ctrl.bar._min_anims, 3.0, app=app)
        check("动画播完后自动清理浮层", anim_done and not ctrl.bar._min_timer.isActive())

        # 缩向栏中部：找不到目标图标时也要有动画，且窗口切片应随时间收拢
        anim_cfg.bar.minimize_target = False
        ctrl.apply_config(anim_cfg, persist=False)
        pump(app, 200)
        ctrl.bar.animate_minimize("no_such_key_xyz", src)
        started = len(ctrl.bar._min_anims) >= 1
        check("缩向栏中部也能触发动画", started)
        if started:
            anim = ctrl.bar._min_anims[0]
            overlay = anim["overlay"]
            start = overlay.strips
            pump(app, 60)
            check("整窗形变沿曲线推进", bool(start) and overlay.strips != start)
            anim_done2 = wait_for(lambda: not ctrl.bar._min_anims, 3.0, app=app)
            check("缩向中部动画播完后同样清理", anim_done2)
        anim_cfg.bar.minimize_target = True

        # 移出桌面的最小化占位矩形不该触发动效
        ctrl.bar.animate_minimize(target_key, ctrl.bar.frameGeometry().adjusted(-6000, -6000, -5900, -5900))
        check("过远的窗口不触发动画", not ctrl.bar._min_anims)

        anim_cfg.bar.minimize_anim = False
        ctrl.apply_config(anim_cfg, persist=False)
        pump(app, 200)
        check("关掉开关后释放 WinEvent 钩子", ctrl._minimize_hook == 0)
        ctrl.bar.animate_minimize(target_key, src)
        check("关掉开关后不再播动画", not ctrl.bar._min_anims)

        print("\n[22] 新配置项读写与旧配置兼容")
        raw = cm.BarOptions().to_dict()
        for key in ("edge", "edge_lock", "minimize_anim", "minimize_target", "minimize_ms"):
            check(f"to_dict 含 {key}", key in raw, f"缺失 {key}")
        legacy = cm.BarOptions.from_dict({"dock": "bottom"})
        check("旧配置 dock=bottom 仍视为锁边", legacy.docked and legacy.edge == "bottom")
        modern = cm.BarOptions.from_dict({"dock": "floating", "edge": "left", "edge_lock": True,
                                          "minimize_anim": True, "minimize_ms": 9999})
        check("新字段解析正确", modern.edge == "left" and modern.edge_lock
              and modern.minimize_anim and modern.minimize_ms == 600,
              f"{modern.edge} {modern.edge_lock} {modern.minimize_ms}")
        bad = cm.BarOptions.from_dict({"edge": "middle"})
        check("非法 edge 回退 bottom", bad.edge == "bottom", bad.edge)

    print(f"\n结果：{len(PASS)} 通过，{len(FAIL)} 失败")
    for item in FAIL:
        print("  - " + item)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    sys.exit(main())
