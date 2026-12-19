"""Safety properties of public packs. All test values are constructed locally."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import run
from tools import release_audit as audit


class ReleaseAudit(unittest.TestCase):
    def test_only_explicit_inputs_and_no_local_state(self):
        self.assertTrue(audit.REQUIRED.isdisjoint(audit.PORTABLE))
        self.assertTrue(audit.SHARED.issubset(audit.SOURCE & audit.PORTABLE))
        for name in audit.SOURCE | audit.PORTABLE:
            self.assertFalse(name.startswith(("logs/", "dist/", ".test-output/", "venv/", ".git/")))
            self.assertFalse(Path(name).name.startswith("config.json"))
            self.assertNotIn(Path(name).suffix, {".log", ".bak", ".env", ".key", ".vbs", ".lnk"})
        self.assertIn("config.example.en-US.json", audit.SOURCE)

    def test_screenshots_are_reviewed_and_localized(self):
        root = Path(__file__).resolve().parents[1]
        for locale, guide in (("zh-CN", "README.zh-CN.md"), ("en-US", "README.md")):
            text = (root / guide).read_text(encoding="utf8")
            prefix = f"docs/screenshots/{locale}/"
            paths = {p for p in audit.SCREENSHOTS if p.startswith(prefix)}
            self.assertTrue(paths)
            self.assertEqual(text.count("docs/screenshots/"), len(paths))
            for path in paths:
                self.assertIn(path, text)
                self.assertIn(path, audit.SHARED)
                self.assertEqual(audit.sha256((root / path).read_bytes()).hexdigest(), audit.SCREENSHOTS[path])

    def test_replacing_a_reviewed_screenshot_blocks_packaging(self):
        name = next(iter(audit.SCREENSHOTS))
        with tempfile.TemporaryDirectory() as tmp, patch.object(audit, "SOURCE", {name}):
            root = Path(tmp)
            (root / name).parent.mkdir(parents=True)
            (root / name).write_bytes(b"unreviewed")
            archive = root / "test.zip"
            audit.make_zip(archive, root, audit.SOURCE)
            with self.assertRaisesRegex(ValueError, "Unreviewed screenshot"):
                audit.validate(archive, set())

    def test_names_cannot_escape_or_alias_inputs(self):
        for name in ("../saved", "/outside", "app/../../outside", "app//config", r"app\config",
                     "file:stream", "app/./alias", "app/one.", "app/two ", ""):
            with self.subTest(name=name), self.assertRaises(ValueError):
                audit.safe_relative(name)

    def test_detects_credentials_and_contact_data_without_printing_it(self):
        markers = audit.local_markers("synthetic-build-root")
        fake = [
            b"ghp_" + b"a" * 31,
            b"sk-" + b"proj-" + b"b" * 28,
            b"AKIA" + b"Z" * 16,
            b"-----BEGIN " + b"PRIVATE KEY-----\n" + b"x" * 48,
            b"account" + b"@" + b"example.invalid",
            b"password=" + b"'synthetic-only'",
            b"https://" + b"test:example" + b"@host.invalid",
            b"D:" + b"/Users/" + b"sample/folder",
            b"synthetic-build-root" + b"/foo",
            "SYNTHETIC-BUILD-ROOT".encode("utf-16-le"),
        ]
        for value in fake:
            with self.assertRaises(ValueError) as exc:
                audit.scan(value, "fixture", markers, text=True)
            self.assertIn("fixture", str(exc.exception))
            self.assertNotIn("synthetic-only", str(exc.exception))
        audit.scan(b"check@2x.png", "fixture", markers, text=True)
        moved = audit.local_markers("Example" + r"\old-folder")
        for val in ("example/old-folder", r"example\\old-folder"):
            with self.assertRaises(ValueError):
                audit.scan(val.encode("utf-16-le"), "fixture", moved, dependency=True)

    def test_wide_credentials_are_detected_without_merging_adjacent_resources(self):
        table = "\0".join(["sk-SK", "sl-SI", "sv-SE", "th-TH", "uk-UA", "vi-VN"])
        audit.scan(table.encode("utf-16-le"), "language table", set())
        city = ("Novosibir" + "sk-" + "daylighttime" * 3).encode("utf-16-le")
        audit.scan(city, "zone names", set(), dependency=True)
        value = ("sk-" + "z" * 26).encode("utf-16-le")
        for offset in (b"", b"x"):
            with self.assertRaises(ValueError):
                audit.scan(offset + value + b"\0\0", "fixture", set())
            with self.assertRaises(ValueError):
                audit.scan(offset + value + b"\0\0", "fixture", set(), dependency=True)

    def test_archives_are_normalized_and_no_extra_files_are_copied(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            archive = root / "example.zip"
            (root / "config.json").write_bytes(b"test only")
            (root / "guide.txt").write_bytes(b"hello")
            with patch.object(audit, "SOURCE", {"guide.txt"}):
                audit.make_zip(archive, root, audit.SOURCE)
                audit.validate(archive, set())
                with ZipFile(archive) as z:
                    self.assertEqual(z.namelist(), ["example/guide.txt"])
                    self.assertEqual(z.infolist()[0].date_time, audit.STAMP)
                with ZipFile(archive, "a") as z:
                    z.comment = b"mock revision"
                with self.assertRaises(ValueError):
                    audit.validate(archive, set())
                with ZipFile(archive, "a") as z:
                    z.comment = b""
                    z.writestr("example/config.json", b"test only")
                with self.assertRaises(ValueError):
                    audit.validate(archive, set())

    def test_crash_log_omits_exception_payload_and_filenames(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(run, "ROOT", temp):
            try:
                raise ValueError("SENSITIVE_VALUE " + temp)
            except ValueError as error:
                run._log_crash(error)
            data = (Path(temp) / "logs/error.log").read_text(encoding="utf8")
            self.assertIn("ValueError", data)
            self.assertNotIn("SENSITIVE_VALUE", data)
            self.assertNotIn(temp, data)
            self.assertNotIn(__file__, data)
