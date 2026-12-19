"""配置模型与读写。

设计原则：
* config.json 是唯一数据源，人类可读、可直接手改；
* 读写做容错，坏字段忽略而不是崩溃；
* 保存用「临时文件 + 原子替换」，避免写一半断电把配置写坏。
"""

from __future__ import annotations

import json
import os
import sys
import math
import re
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass, field

from .i18n import tr
from . import effects

APP_ROOT = (os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_PATH = os.path.join(APP_ROOT, "config.json")

ZONE_COLORS = [
    "#4C8DFF",  # 蓝
    "#22C55E",  # 绿
    "#F59E0B",  # 琥珀
    "#A855F7",  # 紫
    "#EF4444",  # 红
    "#14B8A6",  # 青
    "#EC4899",  # 粉
]

SKINS = {"fluent": "Fluent Glass", "liquid": "Liquid Glass", "minimal": "Minimal", "oled": "OLED Dark"}
TABS = {"dots": tr("彩色分区点"), "pill": tr("灵动胶囊"), "line": tr("极简横条")}
LABELS = {"text": tr("色点和名称"), "dot": tr("仅色点"), "icon": tr("分区图标"), "hover": tr("悬停显示名称")}
GLYPHS = {"auto": tr("自动"), "stack": tr("分区"), "book": tr("书本"), "code": tr("代码"), "chart": tr("行情"),
          "folder": tr("文件夹"), "play": tr("播放"), "grid": tr("应用"), "star": tr("星标"), "chat": tr("消息")}
MAX_BYTES = 32 * 1024 * 1024
MAX_ICON = 400_000

EDGES = ("bottom", "top", "left", "right")


def path_key(path: str) -> str:
    """拖动和编辑针对具体条目，不能用进程组名找源条目。"""
    expanded = os.path.expandvars(path.strip().strip('"'))
    return os.path.normcase(os.path.normpath(expanded)) if expanded else ""


def _number(data, key, default, low, high):
    try:
        value = type(default)(data.get(key, default))
        if not math.isfinite(value):
            return default
        return max(low, min(high, value))
    except (TypeError, ValueError, OverflowError):
        return default


def _flag(data, key, default):
    value = data.get(key, default)
    return bool(value) if isinstance(value, (bool, int)) and value in (0, 1) else default


def app_key(path: str) -> str:
    """用于判重的稳定键：忽略目录、忽略 .lnk/.url 扩展名。"""
    cleaned = os.path.expandvars((path or "").strip().strip('"')).rstrip("\\/")
    base = os.path.basename(cleaned)
    stem = os.path.splitext(base)[0] if base.lower().endswith((".lnk", ".url")) else base
    return os.path.normcase(stem or cleaned)


@dataclass
class AppItem:
    name: str
    path: str
    args: str = ""
    icon: str = ""  # 已归一化、小尺寸的 PNG，内嵌于配置

    def to_dict(self) -> dict:
        data = {"name": self.name, "path": self.path}
        if self.args:
            data["args"] = self.args
        if self.icon:
            data["icon"] = self.icon
        return data

    @staticmethod
    def from_dict(data: dict) -> "AppItem | None":
        if not isinstance(data, dict):
            return None
        path = str(data.get("path", "")).strip()
        if not path:
            return None
        name = str(data.get("name") or os.path.splitext(os.path.basename(path))[0]).strip()
        icon = data.get("icon", "")
        return AppItem(name=name, path=path, args=str(data.get("args", "") or ""),
                       icon=icon if isinstance(icon, str) and len(icon) <= MAX_ICON else "")


@dataclass
class Zone:
    name: str
    apps: list[AppItem] = field(default_factory=list)
    color: str = ZONE_COLORS[0]
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    collapsed: bool = False
    glyph: str = "auto"
    spacing: int = -1   # 该分区之后的间距，-1 跟随全局

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "color": self.color,
            "collapsed": self.collapsed, "glyph": self.glyph, "spacing": self.spacing,
            "apps": [a.to_dict() for a in self.apps],
        }

    @staticmethod
    def from_dict(data: dict, index: int = 0) -> "Zone | None":
        if not isinstance(data, dict):
            return None
        name = str(data.get("name", "")).strip()
        if not name:
            return None
        apps: list[AppItem] = []
        for raw in data.get("apps", []) or []:
            app = AppItem.from_dict(raw)
            if app:
                apps.append(app)
        color = str(data.get("color") or "")
        return Zone(
            name=name,
            apps=apps,
            color=color if re.fullmatch(r"#[\da-fA-F]{6}", color) else ZONE_COLORS[index % len(ZONE_COLORS)],
            collapsed=_flag(data, "collapsed", False),
            glyph=data.get("glyph") if str(data.get("glyph")) in GLYPHS else "auto",
            spacing=_number(data, "spacing", -1, -1, 48),
            id=str(data.get("id") or uuid.uuid4().hex[:8]),
        )


@dataclass
class BarOptions:
    height: int = 0            # 0 = 由内容自动计算
    icon_size: int = 30
    gap: int = 8               # 与任务栏的间距
    radius: int = 18
    opacity: float = 0.97
    show_labels: bool = True
    auto_hide: bool = False
    hide_delay_ms: int = 800
    theme: str = "system"
    align: str = "center"      # center / left / right
    dock: str = "floating"     # floating = 悬浮 / bottom = 用 AppBar 占住屏幕的一条边
    edge: str = "bottom"       # 贴合哪条边：bottom / top / left / right
    edge_lock: bool = False    # True = 用 AppBar 锁住这条边（最大化窗口不会压住它）
    hide_taskbar: bool = False  # dock 模式下把系统任务栏设为自动隐藏
    show_running: bool = True   # 图标上显示「正在运行」状态
    running_zone: str = tr("运行中")  # 未固定但仍开着的窗口归到这里，留空则不显示
    magnify: bool = True        # 鼠标靠近时图标放大（dock 效果）
    magnify_scale: float = 1.5  # 最大放大倍数
    magnify_spread: int = 2     # 光晕波及左右几个图标
    label_style: str = "text"   # text = 色点 + 名称（默认）/ dot = 只画色点（省空间）
    screen: int = -1            # -1 = 主屏；>=0 = 第 n 块屏（多显示器时用）
    all_screens: bool = False   # True = 每块屏幕各显示一条
    hotkey_search: bool = True  # Ctrl+Alt+Space 唤出搜索框
    minimize_anim: bool = False  # 窗口缩小时播一段「缩进分区栏」的动画
    minimize_target: bool = True  # 动画尽量缩到分区栏上对应的图标；False = 缩到栏的中部
    minimize_ms: int = 260      # 缩入动画时长（毫秒）

    skin: str = "fluent"
    blur: bool = True
    zone_capsules: bool = True
    zone_underline: bool = True
    zone_tint: int = 6
    zone_gap: int = 6
    icon_gap: int = 3
    icon_tiles: bool = False
    tab_style: str = "dots"
    screen_uid: str = ""
    avoid_fullscreen: bool = True
    preview_windows: bool = True
    preview_delay_ms: int = 400
    hotkey_modes: bool = False
    adaptive: bool = True
    renderer: str = "auto"
    motion_enabled: bool = True
    motion_mode: str = "lively"
    effects: dict = field(default_factory=dict)

    # -- 辅助 ---------------------------------------------------------------
    @property
    def docked(self) -> bool:
        """是否在「占住屏幕边缘」模式（新字段 edge_lock；兼容旧的 dock == 'bottom'）。"""
        return bool(self.edge_lock) or self.dock == "bottom"

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(data: dict) -> "BarOptions":
        opts = BarOptions()
        if not isinstance(data, dict):
            return opts
        for key, lo, hi in (
            ("height", 0, 4096), ("icon_size", 18, 64), ("gap", 0, 80),
            ("radius", 0, 40), ("opacity", 0.4, 1.0), ("hide_delay_ms", 200, 5000),
            ("magnify_scale", 1.0, 2.0), ("magnify_spread", 0, 4),
            ("screen", -1, 1024), ("minimize_ms", 120, 600),
            ("zone_tint", 0, 24), ("zone_gap", 0, 48), ("icon_gap", 0, 32),
            ("preview_delay_ms", 150, 1500),
        ):
            setattr(opts, key, _number(data, key, getattr(opts, key), lo, hi))
        for key in (
            "show_labels", "auto_hide", "hide_taskbar", "show_running", "magnify",
            "all_screens", "hotkey_search", "minimize_anim", "minimize_target",
            "blur", "zone_capsules", "zone_underline", "icon_tiles", "avoid_fullscreen",
            "preview_windows", "hotkey_modes", "adaptive", "motion_enabled",
        ):
            setattr(opts, key, _flag(data, key, getattr(opts, key)))
        for key, choices in (("theme", ("light", "dark", "system")), ("align", ("center", "left", "right")),
                             ("skin", SKINS), ("label_style", LABELS), ("tab_style", TABS),
                             ("motion_mode", effects.MODES), ("renderer", ("auto", "dwm"))):
            value = data.get(key)
            if isinstance(value, str) and value in choices:
                setattr(opts, key, value)
        opts.effects = effects.sanitize(data.get("effects"))
        opts.screen_uid = str(data.get("screen_uid") or "")[:1024] if opts.screen >= 0 else ""
        edge = data.get("edge")
        opts.edge = edge if edge in EDGES else "bottom"
        opts.edge_lock = _flag(data, "edge_lock", data.get("dock") == "bottom")
        opts.hide_taskbar = opts.hide_taskbar and opts.edge_lock
        opts.running_zone = str(data.get("running_zone", opts.running_zone) or "")
        return opts


def _zones(items):
    result, seen = [], set()
    for i, raw in enumerate(items if isinstance(items, list) else []):
        zone = Zone.from_dict(raw, i)
        if not zone:
            continue
        if zone.id in seen:
            zone.id = uuid.uuid4().hex[:8]
        seen.add(zone.id)
        result.append(zone)
    return result


@dataclass
class Profile:
    name: str
    zones: list[Zone]

    def to_dict(self):
        return {"name": self.name, "zones": [z.to_dict() for z in self.zones]}


@dataclass
class Config:
    zones: list[Zone] = field(default_factory=list)
    bar: BarOptions = field(default_factory=BarOptions)
    version: int = 2
    active_name: str = tr("我的分区")
    active_index: int = 0
    profiles: list[Profile] = field(default_factory=list)
    profiles_seeded: bool = False

    def layouts(self):
        items = list(self.profiles)
        items.insert(self.active_index, Profile(self.active_name, self.zones))
        return items

    def switch(self, index):
        items = self.layouts()
        if index == self.active_index or not 0 <= index < len(items):
            return False
        selected = items.pop(index)
        self.profiles, self.active_index = items, index
        self.active_name, self.zones = selected.name, selected.zones
        return True

    def delete_current(self):
        if not self.profiles:
            return False
        self.active_index = min(self.active_index, len(self.profiles) - 1)
        selected = self.profiles.pop(self.active_index)
        self.active_name, self.zones = selected.name, selected.zones
        self.profiles_seeded = True
        return True

    # -- 查询 ---------------------------------------------------------------
    def find_zone(self, zone_id: str) -> Zone | None:
        for zone in self.zones:
            if zone.id == zone_id:
                return zone
        return None

    def has_path(self, path: str) -> bool:
        target = path_key(path)
        return any(path_key(a.path) == target for z in self.zones for a in z.apps)

    def has_app(self, path: str) -> bool:
        """同一个程序可能同时存在「开始菜单快捷方式」和「任务栏固定快捷方式」，

        路径不同但指向同一个程序，这里按文件名去重，避免重复添加。
        """
        want_path = app_key(path)
        return any(app_key(a.path) == want_path for z in self.zones for a in z.apps)

    # -- 序列化 -------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "version": self.version,
            "_comment": tr("分区栏配置：zones 里每个分区一张卡片，apps 顺序即显示顺序。"),
            "bar": self.bar.to_dict(),
            "zones": [z.to_dict() for z in self.zones],
            "active_name": self.active_name, "active_index": self.active_index,
            "profiles": [p.to_dict() for p in self.profiles], "profiles_seeded": self.profiles_seeded,
        }

    @staticmethod
    def from_dict(data: dict) -> "Config":
        cfg = Config()
        if not isinstance(data, dict):
            return cfg
        cfg.bar = BarOptions.from_dict(data.get("bar", {}))
        cfg.zones = _zones(data.get("zones"))
        cfg.active_name = str(data.get("active_name") or "").strip() or tr("我的分区")
        profiles = data.get("profiles")
        if isinstance(profiles, list):
            for profile in profiles:
                if isinstance(profile, dict) and profile.get("name"):
                    cfg.profiles.append(Profile(str(profile["name"]).strip(), _zones(profile.get("zones"))))
        cfg.active_index = _number(data, "active_index", 0, 0, len(cfg.profiles))
        cfg.profiles_seeded = _flag(data, "profiles_seeded", bool(cfg.profiles))
        return cfg


def _validate_zones(data):
    if not isinstance(data, dict) or not isinstance(data.get("zones"), list):
        raise ValueError(tr("需要 zones 分区列表"))
    for zone in data["zones"]:
        if not isinstance(zone, dict) or not str(zone.get("name") or "").strip():
            raise ValueError(tr("分区缺少名称"))
        apps = zone.get("apps", [])
        if not isinstance(apps, list) or any(
            not isinstance(a, dict) or not isinstance(a.get("path"), str) or not a["path"].strip()
            for a in apps
        ):
            raise ValueError(tr("应用列表或路径无效"))
        for app in apps:
            icon = app.get("icon", "")
            if not isinstance(icon, str) or len(icon) > MAX_ICON:
                raise ValueError(tr("自定义图标格式错误或过大"))
            if "\0" in app["path"]:
                raise ValueError(tr("程序路径含有无效字符"))


def _decode(raw: bytes) -> Config:
    if len(raw) > MAX_BYTES:
        raise ValueError(tr("配置文件大于 32 MB"))
    data = json.loads(raw.decode("utf-8-sig"))
    _validate_zones(data)
    if "bar" in data and not isinstance(data["bar"], dict):
        raise ValueError(tr("分区栏设置格式不正确"))
    if type(data.get("version")) is int and data["version"] > 2:
        raise ValueError(tr("此配置由更新版本创建，请先更新程序"))
    profiles = data.get("profiles", [])
    if not isinstance(profiles, list):
        raise ValueError(tr("工作模式格式不正确"))
    names = {str(data.get("active_name") or "").strip().casefold() or tr("我的分区").casefold()}
    for profile in profiles:
        _validate_zones(profile)
        name = str(profile.get("name") or "").strip().casefold()
        if not name or name in names or not profile["zones"]:
            raise ValueError(tr("工作模式缺少分区、名称为空或名称重复"))
        names.add(name)
    return Config.from_dict(data)


def load(path: str = CONFIG_PATH) -> Config:
    try:
        with open(path, "rb") as fp:
            return _decode(fp.read(MAX_BYTES + 1))
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError, TypeError, RecursionError) as exc:
        raise RuntimeError(tr("配置文件解析失败：{0}\n{1}", path, exc)) from exc


def _atomic_write(path: str, content: bytes) -> None:
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "wb") as fp:
            fp.write(content)
            fp.flush()
            os.fsync(fp.fileno())
        for attempt in range(6):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 5:
                    raise
                time.sleep(0.05 * (attempt + 1))
    finally:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass


def save(cfg: Config, path: str = CONFIG_PATH) -> None:
    """只让有效配置进入备份。主文件损坏时另存原文，绝不冲掉可恢复的版本。"""
    path = os.fspath(path)
    payload = (json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    try:
        _decode(payload)
    except (ValueError, TypeError, RecursionError) as exc:
        raise OSError(tr("无法保存无效配置：{0}", exc)) from exc
    try:
        with open(path, "rb") as fp:
            old = fp.read()
    except FileNotFoundError:
        old = None
    if old == payload:
        return
    if old is not None:
        try:
            previous = _decode(old)
            suffix = ".bak" if previous.zones else ".invalid"
        except (ValueError, TypeError, RecursionError):
            suffix = ".invalid"
        _atomic_write(path + suffix, old)
    _atomic_write(path, payload)


def import_config(path):
    """在隔离副本中做完整校验。保存前不替换当前配置，也不启动任何程序。"""
    from .icons import decode_icon
    with open(path, "rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    cfg = _decode(raw)
    if not cfg.zones:
        raise ValueError(tr("至少需要一个分区"))
    for layout in cfg.layouts():
        for zone in layout.zones:
            for app in zone.apps:
                if app.icon and decode_icon(app.icon) is None:
                    raise ValueError(tr("内置图标不能读取，请检查备份文件"))
    return cfg


def export_config(cfg, path):
    """避免使用导出功能覆盖生效中的配置及恢复凭据。"""
    destination, live = map(lambda p: os.path.normcase(os.path.realpath(p)), (path, CONFIG_PATH))
    if destination == live or destination.startswith(live + "."):
        raise ValueError(tr("请另存为备份文件，避免覆盖正在使用的配置"))
    if not destination.endswith(".json"):
        raise ValueError(tr("备份文件需使用 .json 扩展名"))
    if not cfg.zones:
        raise ValueError(tr("请先保留至少一个分区"))
    raw = (json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2) + "\n").encode("utf8")
    _decode(raw)
    _atomic_write(path, raw)
