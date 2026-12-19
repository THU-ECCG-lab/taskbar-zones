"""Sanity checks for the assets and version metadata in a release."""
import json
from pathlib import Path
import re
import unittest

from app import __version__, config, effects, importer
from tools.build_release import windows_version

ROOT = Path(__file__).resolve().parents[1]


class Distribution(unittest.TestCase):
    def test_checklist_matches_all_settings_and_scene_counts(self):
        html = (ROOT / "docs" / "操作与动效清单.html").read_text(encoding="utf8")
        self.assertIn(f"<small>v{__version__}</small>", html)
        groups = json.loads(html.split("const groups=")[1].split(";\nconst colors=")[0])
        rows = [row for _, group in groups for row in group]
        ids = [row[0] for row in rows]
        self.assertEqual(len(set(ids)), len(rows))
        self.assertTrue(all(re.fullmatch("[A-Z][0-9]{2}", item) for item in ids))
        titles = set()
        for _id, title, trigger, description, status, ref, tuning in rows:
            self.assertTrue(title and trigger and description)
            self.assertIn(status, ("动效", "即时", "系统"))
            self.assertRegex(ref, "^[a-z-]*$")
            if status == "动效":
                self.assertTrue(tuning, _id)
            if tuning:
                titles.update(tuning.split(" · "))
        self.assertEqual(titles, set(effects.EFFECTS.values()))
        self.assertEqual(len({row[5] for row in rows if row[5]}), 16)
        self.assertIn(f"共 {len(rows)} 个触发场景", html)
        self.assertIn(f"其中 {sum(row[4]=='动效' for row in rows)} 个带过渡", html)
        self.assertIn(f"分别调节 {len(effects.EFFECTS)} 项", html)

    def test_versions_and_local_links(self):
        for name in ("README.md", "README.zh-CN.md", "CHANGELOG.md", "使用说明.txt", "QUICKSTART.txt", "PRIVACY.md", "PRIVACY.zh-CN.md",
                     "RELEASING.md", "RELEASING.en.md"):
            text = (ROOT / name).read_text(encoding="utf-8-sig")
            self.assertRegex(text.splitlines()[0], rf"^(?:# )?TaskbarZones {re.escape(__version__)}(?:\s|$)")
            if name in ("使用说明.txt", "QUICKSTART.txt"):
                code = "zh-CN" if name == "使用说明.txt" else "en-US"
                self.assertIn(f"TaskbarZones-{__version__}-{code}-windows-x64.zip", text)
            for link in re.findall(r"\]\(([^)]+)\)", text):
                if not link.startswith(("http", "#")):
                    self.assertTrue((ROOT / link).is_file(), (name, link))

    def test_windows_version_preserves_two_part_release_labels(self):
        self.assertEqual(windows_version("1.0"), (1, 0, 0, 0))
        self.assertEqual(windows_version("1.2.3"), (1, 2, 3, 0))
        self.assertEqual(windows_version("1.2.3.4"), (1, 2, 3, 4))
        for invalid in ("1", "1.2.3.4.5", "1.65536", "1.-1", "1.x"):
            with self.assertRaises(ValueError):
                windows_version(invalid)

    def test_example_matches_builtin_layout_and_has_no_machine_paths(self):
        path = ROOT / "config.example.json"
        cfg = config.import_config(path)
        raw = json.loads(path.read_text(encoding="utf8"))
        self.assertEqual(raw["version"], cfg.version)
        self.assertEqual(set(raw["bar"]), set(cfg.bar.to_dict()))
        self.assertFalse(cfg.bar.docked or cfg.bar.hide_taskbar or cfg.bar.screen_uid)
        self.assertTrue(cfg.bar.minimize_anim)
        self.assertEqual(raw, importer.seed_config().to_dict())
        allowed = {r"%SystemRoot%\explorer.exe", r"%SystemRoot%\System32\notepad.exe",
                   r"%SystemRoot%\System32\calc.exe", r"%SystemRoot%\System32\Taskmgr.exe",
                   "ms-screenclip:", "ms-settings:"}
        self.assertEqual({a.path for zone in cfg.zones for a in zone.apps}, allowed)
        for layout in cfg.layouts():
            for zone in layout.zones:
                for entry in zone.apps:
                    self.assertIn(entry.path, allowed)
                    self.assertFalse(entry.icon or entry.args)

    def test_batch_encoding_and_endings(self):
        for script in ROOT.glob("*.bat"):
            contents = script.read_bytes()
            self.assertTrue(contents.isascii(), script.name)
            self.assertNotIn(b"\n", contents.replace(b"\r\n", b""), script.name)
