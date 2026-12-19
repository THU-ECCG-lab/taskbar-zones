"""Public strings, default layouts, checklist parity and English first frames."""
import ast
import json
import os
from pathlib import Path
import re
from string import Formatter
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))

from app import i18n
from app.english import STRINGS


def exercise_english():
    """Fresh process. No personal configuration, tray, hooks, startup or desktop changes."""
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    i18n.LANGUAGE = "en-US"
    from PySide6.QtWidgets import (QApplication, QComboBox, QLabel, QAbstractButton, QScrollArea)
    from app import config, effects, importer, theme
    from app.editor import EditorDialog
    from app.icons import IconProvider
    qapp = QApplication([])
    i18n.install_qt(qapp)
    qapp.setQuitOnLastWindowClosed(False)
    assert i18n.tr("「{0}」中的应用", "名称 {0}") == "Apps in 名称 {0}"
    assert importer.classify("Word") == "Office"
    assert len(effects.EFFECTS) == 29
    cfg = importer.seed_config()
    assert cfg.to_dict() == json.loads((ROOT / "config.example.en-US.json").read_bytes())
    assert [p.name for p in cfg.layouts()] == ["Default", "Research", "Stocks", "Coding", "Everyday"]
    assert [z.name for z in cfg.zones] == ["Favorites", "Tools", "System"]
    assert not re.search(r"[\u3400-\u9fff]", json.dumps(cfg.to_dict(), ensure_ascii=False))
    original = json.loads((ROOT / "config.example.json").read_bytes())
    existing = config.Config.from_dict(original)
    assert existing.active_name == original["active_name"]
    assert existing.zones[0].name == original["zones"][0]["name"]
    assert cfg.bar == existing.bar
    for localized, baseline in zip(cfg.layouts(), existing.layouts(), strict=True):
        for zone, previous in zip(localized.zones, baseline.zones, strict=True):
            assert (zone.id, zone.color, zone.glyph) == (previous.id, previous.color, previous.glyph)
            assert [a.path for a in zone.apps] == [a.path for a in previous.apps]
            assert all(not a.args and not a.icon for a in zone.apps)
    tabs = ["Zones and apps", "Appearance", "Motion", "Workspaces and backups", "System"]
    effects.use(cfg.bar)
    with tempfile.TemporaryDirectory() as temp:
        config.CONFIG_PATH = str(Path(temp) / "config.json")
        for k in range(5):
            d = EditorDialog(cfg, IconProvider(), theme.LIGHT if k % 2 else theme.DARK)
            d.resize(962 if k % 2 else 844, 540)
            d.tabs.setCurrentIndex(k)
            d.show()
            qapp.processEvents()
            b = d.tabs.tabBar()
            assert [b.tabText(i) for i in range(b.count())] == tabs
            assert (b.fx["l"], b.fx["r"]) == b._edges(k) and not b.fx.tracks
            for cls in (QLabel, QAbstractButton, QComboBox):
                for w in d.findChildren(cls):
                    labels = ([w.itemText(i) for i in range(w.count())] if cls is QComboBox else [w.text()])
                    for label in [*labels, w.toolTip(), w.accessibleName()]:
                        assert not re.search(r"[\u3400-\u9fff]", label), label
            page = d.tabs.currentWidget()
            if isinstance(page, QScrollArea):
                assert page.horizontalScrollBar().maximum() == 0
            assert d.fx_choice.count() == 29
            assert d.genie_hint.text().startswith("Minimize 320 ms")
            d.reject()
            d.deleteLater()
            qapp.processEvents()
        assert not Path(config.CONFIG_PATH).exists()


class Localization(unittest.TestCase):
    def test_language_file_is_local_and_has_two_allowed_values(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(i18n.read_language(root), "zh-CN")
            for data, expected in ((b"zh-CN", "zh-CN"), (b"en-US\r\n", "en-US"),
                                   (b"\xef\xbb\xbfen-US", "en-US"), (b"\xff", "zh-CN"),
                                   (b"en-US" + b" " * 90, "zh-CN"), (b"../../other", "zh-CN")):
                (root / "language.txt").write_bytes(data)
                self.assertEqual(i18n.read_language(root), expected)

    def test_catalog_covers_all_translated_calls_and_preserves_formats(self):
        keys = set()
        fields = lambda s: sorted((name, spec, conv) for _, name, spec, conv in Formatter().parse(s)
                                  if name is not None)
        for file in (ROOT / "app").glob("*.py"):
            for node in ast.walk(ast.parse(file.read_text(encoding="utf8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "tr":
                    self.assertIsInstance(node.args[0], ast.Constant)
                    keys.add(node.args[0].value)
        self.assertEqual(keys, set(STRINGS))
        for source, translation in STRINGS.items():
            self.assertTrue(translation.strip())
            self.assertNotRegex(translation, r"[\u3400-\u9fff]")
            self.assertEqual(fields(source), fields(translation))

    def test_checklists_share_ids_references_and_settings(self):
        def load(name):
            html = (ROOT / "docs" / name).read_text(encoding="utf8")
            data = json.loads(html.split("const groups=")[1].split(";\nconst colors=")[0])
            return html, [r for _, blocks in data for r in blocks]
        _, chinese = load("操作与动效清单.html")
        html, english = load("Interactions.html")
        self.assertNotRegex(html, r"[\u3400-\u9fff]")
        self.assertEqual(len(english), 64)
        self.assertEqual(sum(r[4] == "Animated" for r in english), 51)
        for zh, en in zip(chinese, english, strict=True):
            self.assertTrue(all(en[:5]))
            self.assertEqual((en[0], en[5]), (zh[0], zh[5]))
            self.assertEqual(en[4], {"动效": "Animated", "系统": "System", "即时": "Instant"}[zh[4]])
            self.assertEqual(en[6], " · ".join(STRINGS[t] for t in zh[6].split(" · ") if t))

    def test_english_process(self):
        result = subprocess.run([sys.executable, "-X", "utf8", __file__, "--en-ui"], cwd=ROOT,
                                capture_output=True, encoding="utf8", timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr[-1800:])


if __name__ == "__main__":
    if sys.argv[1:] == ["--en-ui"]:
        exercise_english()
    else:
        unittest.main()
