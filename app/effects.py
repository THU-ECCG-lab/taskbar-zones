"""统一的动效词表和参数。所有数值保存成整数百分比，切换预设保留自定义值。"""
from __future__ import annotations

from .i18n import tr
from dataclasses import dataclass
from functools import lru_cache

MODES = {"minimal": tr("极简"), "smooth": tr("流畅"), "lively": tr("灵动"), "custom": tr("自定义")}
EFFECTS = {
    "genie": tr("整窗缩入"), "restore": tr("反向展开"), "island": tr("自动收展"), "sidebar": tr("手动收展"),
    "zone": tr("折叠分区"), "displace": tr("拖拽让位"), "drop": tr("拖放反馈"), "launch": tr("启动弹跳"),
    "preview": tr("窗口预览"), "attention": tr("提醒呼吸"), "wheel": tr("滚轮切换"), "glass": tr("玻璃高光"),
    "theme": tr("主题过渡"), "zoom": tr("悬停放大"), "rubber": tr("跟随高亮"), "magnet": tr("磁吸按压"),
    "tooltip": tr("悬停提示"), "counter": tr("窗口计数"), "running": tr("运行状态"), "appear": tr("图标入场"),
    "menu": tr("右键菜单"), "search": tr("搜索面板"), "list": tr("列表与选中"), "tab": tr("标签切换"),
    "slider": tr("滑块"), "toggle": tr("开关"), "stepper": tr("数字调节"), "dropdown": tr("下拉菜单"), "save": tr("保存反馈"),
}
LIMITS = {"speed": (50, 200), "spring": (0, 160), "intensity": (20, 150)}
_MINIMAL = frozenset(("running", "magnet", "toggle", "save", "drop", "tab"))
_active = None


def sanitize(raw):
    """只接受已知项目和有界参数，忽略未知字段。"""
    result = {}
    for key, params in (raw.items() if isinstance(raw, dict) else ()):
        if key not in EFFECTS or not isinstance(params, dict):
            continue
        entry = {"enabled": params.get("enabled") is not False}
        for field, (low, high) in LIMITS.items():
            value = params.get(field, 100)
            entry[field] = min(high, max(low, value)) if type(value) is int else 100
        result[key] = entry
    return result


@dataclass(frozen=True)
class Effect:
    enabled: bool = True
    speed: float = 1.
    spring: float = 1.
    intensity: float = 1.

    def ms(self, base):
        return max(1, round(base / self.speed)) if self.enabled else 0


def use(options):
    global _active
    _active = options


@lru_cache(maxsize=256)
def _resolve(on, key, mode, enabled, speed, elasticity, intensity):
    if not on:
        return Effect(False, 1., 0., 0.)
    if mode == "minimal":
        return Effect(key in _MINIMAL, 1.55, 0., .32 if key in _MINIMAL else 0.)
    if mode == "smooth":
        return Effect(True, 1.22, .32, .74)
    if mode == "custom":
        return Effect(enabled, speed / 100., elasticity / 100., intensity / 100. if enabled else 0.)
    return Effect()


def effect(key, options=None):
    opts = options if options is not None else _active
    if opts is None:
        return Effect()
    data = opts.effects.get(key, {})
    return _resolve(opts.motion_enabled, key, opts.motion_mode, data.get("enabled", True),
                    data.get("speed", 100), data.get("spring", 100), data.get("intensity", 100))


def motion_for_window(opts, reverse=False):
    return opts.minimize_anim and effect("restore" if reverse else "genie", opts).enabled
