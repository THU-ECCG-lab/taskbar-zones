"""工作模式只整理已知入口，不安装、登录或启动任何程序。"""
from __future__ import annotations

import os
from copy import deepcopy

from .i18n import tr
from .config import Profile, Zone, ZONE_COLORS, path_key

PRESETS = {
    tr("科研"): {
        tr("文献阅读"): ("zotero", "endnote", "文献", "reader", "acrobat", "pdf", "福昕", "foxit"),
        tr("笔记写作"): ("obsidian", "notion", "word", "wps", "写作", "笔记", "powerpoint", "typora", "记事本", "notepad"),
        tr("实验数据"): ("origin", "matlab", "python", "excel", "实验", "数据", "jupyter", "rstudio", "计算器", "calculator", "calc.exe"),
        tr("图表资料"): ("illustrator", "photoshop", "绘图", "截图工具", "snipping tool", "explorer", "文件", "浏览器", "chrome", "edge"),
    },
    tr("股票"): {
        tr("行情"): ("行情", "股票", "金融", "markets", "stocks", "quotes", "tradingview"),
        tr("交易记录"): ("交易", "证券", "委托", "excel", "记录", "记事本", "notepad", "trade", "broker", "计算器", "calculator", "calc.exe"),
        tr("复盘"): ("复盘", "obsidian", "日记", "notion", "截图工具", "snipping tool", "笔记", "浏览器", "chrome", "edge"),
    },
    tr("编程"): {
        tr("开发"): ("codex", "chatgpt", "code", "cursor", "visual studio", "pycharm", "idea", "开发", "编辑"),
        tr("环境"): ("docker", "wsl", "ubuntu", "git", "容器", "postman", "python", "vmware", "任务管理器", "task manager"),
        tr("终端"): ("terminal", "powershell", "pwsh", "cmd", "终端", "命令", "putty"),
        tr("文档"): ("obsidian", "notepad", "explorer", "文件", "文档", "浏览器", "chrome", "edge"),
    },
    tr("日常"): {
        tr("通讯"): ("微信", "wechat", "weixin", "钉钉", "飞书", "qq.exe", "teams", "slack", "社交"),
        tr("浏览器"): ("edge", "chrome", "firefox", "浏览器", "opera", "brave"),
        tr("影音"): ("网易云", "音乐", "music", "spotify", "potplayer", "爱奇艺", "视频", "哔哩", "vlc"),
        tr("文件管理"): ("explorer", "文件", "everything", "资源管理", "bandizip", "7-zip", "磁盘"),
    },
}


def template(name, candidates):
    rules = PRESETS[name]
    zones = [Zone(label, color=ZONE_COLORS[i % len(ZONE_COLORS)]) for i, label in enumerate(rules)]
    used = set()
    for item in candidates:
        key = path_key(item.path), item.args
        if key in used:
            continue
        text = (item.name + " " + os.path.basename(item.path)).casefold()
        for zone, words in zip(zones, rules.values()):
            if any(w in text for w in words):
                zone.apps.append(deepcopy(item))
                used.add(key)
                break
    return Profile(name, zones)


def initialize(cfg, pinned=()):
    if cfg.profiles_seeded or cfg.profiles:
        return
    items = [a for z in cfg.zones for a in z.apps]
    known = {a.name.casefold() for a in items}
    for app in pinned:
        if app.name.casefold() not in known:
            items.append(app)
            known.add(app.name.casefold())
    for name in PRESETS:
        if name != cfg.active_name:
            cfg.profiles.append(template(name, items))
    cfg.profiles_seeded = True


def _installed_apps():
    """只解析常用程序的主入口，排除同包的辅助进程。"""
    from .config import AppItem
    from . import winapi

    root = os.environ.get("LOCALAPPDATA")
    if not root:
        return
    folder = os.path.join(root, "Microsoft", "WindowsApps")
    try:
        entries = sorted(os.listdir(folder))
    except OSError:
        return
    for name in entries:
        if not name.casefold().startswith(("openai.codex_", "microsoft.windowsterminal_")):
            continue
        uri = "shell:AppsFolder\\" + name + "!App"
        title = winapi.packaged_item(uri)
        if title and title.casefold() in ("codex", "chatgpt", "windows terminal", "终端", "terminal"):
            yield AppItem(title, uri)


def discover():
    """只识别固定项、开始菜单、桌面顶层应用快捷方式和指定的商店应用。"""
    import re
    from . import importer, winapi
    from .config import AppItem

    matched = re.compile(r"(?:Zotero|Obsidian|Origin(?:Pro)?(?:\s*20\d\d\w?)?|Word|Excel|PowerPoint|"
                         r"股票行情|证券交易终端|金融终端|TradingView|"
                         r"Codex|ChatGPT|Visual Studio Code|Docker Desktop|"
                         r"Windows Terminal|Windows PowerShell(?: \d+(?:\.\d+)?)?|Git Bash|"
                         r"微信|WeChat|Google Chrome|Microsoft Edge|Firefox|网易云音乐|QQ音乐|"
                         r"文件资源管理器|File Explorer|Everything|Adobe Acrobat(?: Reader)?)", re.I)
    try:
        pinned = importer.list_pinned()
    except OSError:
        pinned = []
    known = {a.name.casefold() for a in pinned}

    def shortcuts(folder, files):
        for file in sorted(files):
            name, ext = os.path.splitext(file)
            if ext.casefold() == ".lnk" and name.casefold() not in known and matched.fullmatch(name):
                pinned.append(AppItem(name, os.path.join(folder, file)))
                known.add(name.casefold())

    for base in importer.START_MENU_DIRS:
        for folder, dirs, files in os.walk(base):
            dirs[:] = sorted(d for d in dirs if d.casefold() not in ("startup", "启动"))
            shortcuts(folder, files)
    for folder in winapi.local_desktops():
        try:
            with os.scandir(folder) as entries:
                shortcuts(folder, (e.name for e in entries if e.name.lower().endswith(".lnk") and e.is_file()))
        except OSError:
            continue
    for app in _installed_apps():
        if app.name.casefold() not in known:
            pinned.append(app)
            known.add(app.name.casefold())
    return pinned
