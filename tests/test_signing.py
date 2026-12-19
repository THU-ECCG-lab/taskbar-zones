"""The only signable input is the identical first-party executable in both verified kits."""
from hashlib import sha256
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from app import __version__
from tools import prepare_signing as signing
from tools.release_audit import LOCALES, SOURCE, SHARED

ROOT = Path(__file__).resolve().parents[1]
FLOW = ".github/workflows/windows-release.yml"


class SigningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "dist" / f"{__version__}-public"
        self.folder.mkdir(parents=True)
        self.manifest = self.folder / "SHA256SUMS.txt"

    def kits(self, *, change_one=False, extra=None):
        stem = f"TaskbarZones-{__version__}"
        source = self.folder / f"{stem}-source.zip"
        with ZipFile(source, "w") as z:
            z.writestr("source.txt", b"example")
        archives = [source]
        for i, locale in enumerate(LOCALES):
            path = self.folder / f"{stem}-{locale}-windows-x64.zip"
            with ZipFile(path, "w") as z:
                z.writestr(f"{path.stem}/TaskbarZones.exe", b"MZchanged" if i and change_one else b"MZfirst")
                z.writestr(f"{path.stem}/_internal/library.dll", b"third party")
                if extra:
                    z.writestr(f"{path.stem}/{extra}", b"unexpected")
            archives.append(path)
        self.manifest.write_text("".join(f"{sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
                                         for p in archives), encoding="ascii")
        return archives

    def test_candidate_is_exactly_one_exe_and_cannot_overwrite(self):
        self.kits()
        with patch.object(signing, "validate_pe") as validate, patch("builtins.print"):
            candidate = signing.prepare(self.root)
            validate.assert_called_once_with(b"MZfirst", __version__)
            self.assertEqual(candidate.read_bytes(), b"MZfirst")
            self.assertEqual(list(candidate.parent.iterdir()), [candidate])
            with self.assertRaises(FileExistsError):
                signing.prepare(self.root)

    def test_different_edition_executables_are_rejected(self):
        self.kits(change_one=True)
        with self.assertRaisesRegex(ValueError, "different language builds"):
            signing.checked_executable(self.folder, __version__)

    def test_unexpected_executable_is_rejected(self):
        self.kits(extra="_internal/another.EXE")
        with self.assertRaisesRegex(ValueError, "Unexpected executable"):
            signing.checked_executable(self.folder, __version__)

    def test_bad_missing_and_duplicate_manifest_entries_are_rejected(self):
        self.kits()
        text = self.manifest.read_text(encoding="ascii")
        for invalid in (text.splitlines()[0], text + text, text.replace("source.zip", "../escape.zip")):
            self.manifest.write_text(invalid, encoding="ascii")
            with self.assertRaises(ValueError):
                signing.checked_executable(self.folder, __version__)

    def test_corruption_and_unverified_metadata_stop_staging(self):
        archives = self.kits()
        archives[1].write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "digest mismatch"):
            signing.prepare(self.root)
        self.kits()
        with patch.object(signing, "validate_pe", side_effect=ValueError("Version mismatch")):
            with self.assertRaisesRegex(ValueError, "Version mismatch"):
                signing.prepare(self.root)
        self.assertFalse((self.root / ".test-output").exists())

    def test_signpath_scope_matches_single_file(self):
        ns = "{http://signpath.io/artifact-configuration/v1}"
        config = ET.parse(ROOT / "tools/signpath-artifact.xml").getroot()
        self.assertEqual(config.tag, ns + "artifact-configuration")
        params, archive = config
        self.assertEqual(params[0].attrib, {"name": "version", "required": "true"})
        self.assertEqual(archive.tag, ns + "zip-file")
        entry, = archive
        self.assertEqual(entry.tag, ns + "pe-file")
        self.assertEqual(entry.attrib, {"path": "TaskbarZones.exe", "product-name": "TaskbarZones",
                                       "original-filename": "TaskbarZones.exe",
                                       "file-version": "${version}", "product-version": "${version}"})
        directive, = entry
        self.assertEqual(directive.tag, ns + "authenticode-sign")
        self.assertEqual(directive.get("hash-algorithm"), "sha256")

    def test_policy_and_manual_workflow_are_in_the_reviewed_source(self):
        self.assertIn("CODE_SIGNING.md", SHARED)
        for guide in ("README.md", "README.zh-CN.md"):
            self.assertIn("Code signing policy](CODE_SIGNING.md)", (ROOT / guide).read_text(encoding="utf8"))
        self.assertIn(FLOW, SOURCE)
        self.assertNotIn(FLOW, SHARED)
        flow = (ROOT / FLOW).read_text(encoding="utf8")
        self.assertIn("workflow_dispatch:", flow)
        self.assertIn("default: false", flow)
        self.assertIn("SIGNPATH_FOUNDATION_ENABLED", flow)
        self.assertNotIn("contents: write", flow)
        self.assertNotIn("self-hosted", flow)
        self.assertNotIn("secrets.", flow.split("\n  sign:\n")[0])
        actions = re.findall(r"uses: (\S+)", flow)
        self.assertTrue(actions)
        for action in actions:
            self.assertRegex(action, r"^[\w/-]+@[0-9a-f]{40}$")
