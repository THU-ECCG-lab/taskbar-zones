"""深色 / 浅色主题。

分区栏只用到极少几个颜色，集中在这里，改配色只改本文件。
"""

from __future__ import annotations

from .i18n import LANGUAGE

FONT = "Segoe UI" if LANGUAGE == "en-US" else "Microsoft YaHei UI"

DARK = {
    "name": "dark",
    "bg": "#15171C",
    "bg_alpha": 247,
    "border": "#2C323D",
    "fg": "#E9ECF3",
    "muted": "#8B94A6",
    "hover": "#272E3A",
    "pressed": "#323A48",
    "sep": "#2E3542",
    "soft": "#1C2029",
    "font": FONT,
}

LIGHT = {
    "name": "light",
    "bg": "#F7F8FA",
    "bg_alpha": 250,
    "border": "#DFE4EC",
    "fg": "#1E232E",
    "muted": "#6B7383",
    "hover": "#E8EDF6",
    "pressed": "#DCE3EF",
    "sep": "#E2E7EF",
    "soft": "#FFFFFF",
    "font": FONT,
}


def system_prefers_light() -> bool:
    """读取 Windows 个性化设置里的应用主题（读不到时按浅色处理）。"""
    try:
        import winreg

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        )
        with key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return bool(value)
    except OSError:
        return True


def get_theme(mode: str = "system", skin: str = "fluent") -> dict:
    """mode: system / light / dark"""
    mode = (mode or "system").lower()
    if mode == "system":
        mode = "light" if system_prefers_light() else "dark"
    if skin == "oled":
        mode = "dark"
    palette = dict(LIGHT if mode == "light" else DARK)
    palette["skin"] = skin
    if skin == "liquid":
        palette.update(bg="#e6f0fa", soft="#fbfdff", border="#bbcfe3", hover="#cce4fb") if mode == "light" else palette.update(
            bg="#0e192b", soft="#203148", border="#446180", hover="#2c4261")
    elif skin == "minimal":
        palette.update(bg="#f7f7f6", soft="#fefefe", hover="#eaeae8", border="#e2e2df") if mode == "light" else palette.update(
            bg="#191a1c", soft="#202125", hover="#2c2d30", border="#333438")
    elif skin == "oled":
        palette.update(bg="#000000", soft="#0b0c0e", fg="#c6cbd2", muted="#888e99",
                       hover="#181b21", pressed="#252930", sep="#242629", border="#24272d")
    return palette


def mix(before, after, t):
    from PySide6.QtGui import QColor
    colors = dict(after)
    for k, value in after.items():
        if isinstance(value, str) and value.startswith("#") and k in before:
            a, b = QColor(before[k]), QColor(value)
            colors[k] = QColor(*(round(x + (y - x) * t) for x, y in zip(
                a.getRgb()[:3], b.getRgb()[:3]))).name()
    return colors


def with_alpha(hex_color: str, alpha: int) -> str:
    """#RRGGBB -> rgba(r,g,b,a) 供 QColor 使用。"""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r}, {g}, {b}, {alpha})"
