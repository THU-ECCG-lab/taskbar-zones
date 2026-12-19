"""首次运行使用内置布局。只有手动导入时才把任务栏固定项合入当前分区。"""

from __future__ import annotations

import os

from .i18n import tr
from .config import AppItem, BarOptions, Config, Zone, ZONE_COLORS

ZONE_ORDER = [tr("办公"), tr("开发"), tr("娱乐"), tr("系统"), tr("其他")]

# 关键字 -> 分区。顺序有意义：先匹配到的赢。
RULES: list[tuple[str, tuple[str, ...]]] = [
    (
        tr("办公"),
        (
            "word", "excel", "powerpoint", "outlook", "onenote", "visio", "publisher",
            "office", "wps", "acrobat", "foxit", "福昕", "pdf", "notion", "zotero",
            "endnote", "xmind", "思维导图", "石墨", "typora", "obsidian",
            "腾讯会议", "钉钉", "企业微信", "飞书", "slack", "teams", "zoom",
            "微信", "wechat", "foxmail", "邮件", "印象笔记", "滴答清单",
        ),
    ),
    (
        tr("开发"),
        (
            "code", "cursor", "visual studio", "devenv", "pycharm", "idea", "webstorm",
            "goland", "clion", "rider", "android studio", "sublime", "notepad++",
            "git", "github", "docker", "postman", "apifox", "hbuilder", "unity",
            "xshell", "mobaxterm", "putty", "termius", "terminal", "powershell",
            "wsl", "ubuntu", "cmd", "navicat", "dbeaver", "redis", "jupyter",
            "anaconda", "python", "rstudio", "matlab", "origin", "spss", "aspen",
            "autocad", "solidworks", "vmware", "virtualbox", "tailscale", "wnwb",
        ),
    ),
    (
        tr("娱乐"),
        (
            "steam", "epic", "origin", "battle.net", "wegame", "riot", "league",
            "game", "游戏", "bilibili", "哔哩", "iqiyi", "爱奇艺", "腾讯视频",
            "优酷", "网易云音乐", "qq音乐", "spotify", "music", "potplayer",
            "vlc", "mpv", "obs", "抖音", "discord", "kodi", "calibre",
        ),
    ),
    (
        tr("系统"),
        (
            "explorer", "文件资源", "设置", "settings", "control", "控制面板",
            "task manager", "任务管理", "everything", "bandizip", "winrar", "7-zip",
            "截图", "snip", "notepad", "记事本", "calc", "计算器", "paint", "画图",
            "powershell", "cmd", "磁盘", "注册表", "安全", "huorong", "火绒",
            "clash", "verge", "vpn", "代理", "todesk", "向日葵", "远程", "输入法",
        ),
    ),
]


def classify(name: str) -> str:
    low = (name or "").lower()
    for zone, keywords in RULES:
        for kw in keywords:
            if kw in low:
                return zone
    return tr("其他")


def pinned_dir() -> str:
    appdata = os.environ.get("APPDATA", "")
    return os.path.join(appdata, "Microsoft", "Internet Explorer", "Quick Launch", "User Pinned", "TaskBar")


def list_pinned() -> list[AppItem]:
    """读取 Windows 任务栏固定项的 .lnk（只读，不动系统文件）。"""
    folder = pinned_dir()
    items: list[AppItem] = []
    if not os.path.isdir(folder):
        return items
    for entry in sorted(os.listdir(folder)):
        if not entry.lower().endswith((".lnk", ".url")):
            continue
        path = os.path.join(folder, entry)
        name = os.path.splitext(entry)[0]
        items.append(AppItem(name=name, path=path))
    return items


def group_into_zones(apps: list[AppItem]) -> list[Zone]:
    buckets: dict[str, list[AppItem]] = {name: [] for name in ZONE_ORDER}
    for app in apps:
        buckets.setdefault(classify(app.name), []).append(app)

    zones: list[Zone] = []
    for index, name in enumerate(ZONE_ORDER):
        items = buckets.get(name) or []
        if not items:
            continue
        zones.append(Zone(name=name, color=ZONE_COLORS[index % len(ZONE_COLORS)], apps=items))
    return zones


# --------------------------------------------------------------------------- #
# 供旧配置升级时匹配已有工作模式使用，不参与默认布局。
START_MENU_DIRS = [
    os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
    os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"),
]


# 只保留 Windows 自带的入口，环境变量留到显示图标或启动时解析。
# 每次新建对象，重置草稿和编辑某个模式不会污染下一次新建的布局。
def default_zones() -> list[Zone]:
    return [
        Zone(tr("常用"), [AppItem(tr("文件资源管理器"), r"%SystemRoot%\explorer.exe"),
                    AppItem(tr("记事本"), r"%SystemRoot%\System32\notepad.exe")],
             id="common", color=ZONE_COLORS[0], glyph="folder"),
        Zone(tr("工具"), [AppItem(tr("计算器"), r"%SystemRoot%\System32\calc.exe"),
                    AppItem(tr("截图工具"), "ms-screenclip:")],
             id="tools", color=ZONE_COLORS[1], glyph="grid"),
        Zone(tr("系统"), [AppItem(tr("设置"), "ms-settings:"),
                    AppItem(tr("任务管理器"), r"%SystemRoot%\System32\Taskmgr.exe")],
             id="system", color=ZONE_COLORS[3], glyph="stack"),
    ]


def seed_config() -> Config:
    """独立于开发机和安装机的固定项、桌面、屏幕编号及用户路径。"""
    from . import profiles

    opts = BarOptions(minimize_anim=True, minimize_ms=320, running_zone="")
    cfg = Config(zones=default_zones(), bar=opts, active_name=tr("默认布局"))
    # 附加工作模式也只用内置入口，明确完成初始化，以免控制器再扫描本机。
    profiles.initialize(cfg)
    # 内置模板的标识也固定，便于和随包提供的默认配置逐项核验。
    for i, mode in enumerate(cfg.profiles, 1):
        for j, zone in enumerate(mode.zones, 1):
            zone.id = f"preset-{i}-{j}"
    return cfg


def merge_import(cfg: Config) -> int:
    """把任务栏固定项合并进现有配置（已存在的不重复添加），返回新增数量。"""
    added = 0
    for app in list_pinned():
        if cfg.has_app(app.path):
            continue
        zone_name = classify(app.name)
        target = next((z for z in cfg.zones if z.name == zone_name), None)
        if target is None:
            target = Zone(
                name=zone_name,
                color=ZONE_COLORS[len(cfg.zones) % len(ZONE_COLORS)],
            )
            cfg.zones.append(target)
        target.apps.append(app)
        added += 1
    return added
