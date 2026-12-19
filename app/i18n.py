"""Localize built-in strings only. User-supplied names and paths stay unchanged."""
from __future__ import annotations

from pathlib import Path
import sys

from .english import STRINGS


def read_language(root: Path) -> str:
    """Read the portable edition marker without accessing user settings."""
    try:
        with (root / "language.txt").open("rb") as stream:
            value = stream.read(32).decode("utf-8-sig").strip()
            if value == "en-US" and not stream.read(1):
                return "en-US"
    except (OSError, UnicodeDecodeError):
        pass
    return "zh-CN"


ROOT = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parents[1])
LANGUAGE = read_language(ROOT)


def tr(source: str, *args) -> str:
    message = STRINGS.get(source, source) if LANGUAGE == "en-US" else source
    return message.format(*args) if args else message


def install_qt(app) -> None:
    """Localize Qt's own buttons and non-native dialogs along with the app."""
    from PySide6.QtCore import QLibraryInfo, QLocale, QTranslator

    locale = QLocale(LANGUAGE.replace("-", "_"))
    QLocale.setDefault(locale)
    if LANGUAGE == "zh-CN":
        translator = QTranslator(app)
        directory = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if translator.load("qtbase_zh_CN", directory):
            app.installTranslator(translator)
            app._qt_translator = translator
