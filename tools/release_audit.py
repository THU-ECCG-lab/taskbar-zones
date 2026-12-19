"""Release-only input lists and privacy checks. Never include runtime state."""
from __future__ import annotations

import ast
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

STAMP = (1980, 1, 1, 0, 0, 0)
# Only these reviewed widget renders may ship with the two localized guides.
SCREENSHOTS = {
    "docs/screenshots/en-US/appearance.png": "89476c245b78ad2d0932cac147cf906117fd1666c9661a121c4f5a0ff839eb8a",
    "docs/screenshots/en-US/bar.png": "04f4b6302efc587a2dd9b92f771173ab5c6837d5c872db575c2a3871b0963a22",
    "docs/screenshots/en-US/motion.png": "dd7d59684e115cd6d4a52672ca1502616e8d19ce9870ce2382ab6ced18f2de3e",
    "docs/screenshots/en-US/search.png": "a9fedc723c6cb2d9b286f0e86dcbc8bed9711a82c2a3803a27a10a18ee61621b",
    "docs/screenshots/en-US/workspaces.png": "2c452ec9454294d7a7270e81605d8cb8ac80afbcf8f7a4bd52289e3c2bfd5573",
    "docs/screenshots/en-US/zones.png": "e79a3cda01ea2647f827d11456993d76deb110b93d6a33b7a9275359de1f67f6",
    "docs/screenshots/zh-CN/appearance.png": "bf75d0b70d7f977ee638a334a6fcd6f16c413d871e40b581351a6f911191e5bd",
    "docs/screenshots/zh-CN/bar.png": "26ae5e18c0f4b2d6faef435e00a47e22cb2a8c03f8b7591043e81ee40ae98c6d",
    "docs/screenshots/zh-CN/motion.png": "9a62d863f5c11c55932f7b3278bf1e9a9ce8bf24302db709484409000024f2b4",
    "docs/screenshots/zh-CN/search.png": "5c8593498597153869ff2a971d95bf29c1449a07fc6ecfe94b43efaec18cc68b",
    "docs/screenshots/zh-CN/workspaces.png": "0e461ba812a4d364f79215f8e524ba6ad929de5406a5b9d0a56c6066d958131d",
    "docs/screenshots/zh-CN/zones.png": "bf6c127c0636bf46f642891e1cbf1fe6263d225ce1c0e31d9e67e7d3cda9555d"
}
SHARED = set(SCREENSHOTS) | set("""
LICENSE CODE_SIGNING.md README.md README.zh-CN.md QUICKSTART.txt 使用说明.txt PRIVACY.md PRIVACY.zh-CN.md
CHANGELOG.md SECURITY.md THIRD_PARTY_NOTICES.md RELEASING.md RELEASING.en.md
app.ico docs/操作与动效清单.html docs/Interactions.html licenses/GPL-3.0.txt licenses/LGPL-3.0.txt
""".split())
APP = {f"app/{mod}.py" for mod in """
__init__ bar config controls d3d displays editor effects english genie glass glyphs gpu_genie
i18n icons importer main minitab motion panels preferences preview profiles recovery search startup
surfaces theme widgets winapi window_frame windows
""".split()}
SOURCE = SHARED | APP | set("""
.github/workflows/windows-release.yml .gitattributes .gitignore CONTRIBUTING.md _py.bat app/assets/check.png app/assets/check@2x.png
config.example.json config.example.en-US.json install_startup.bat language.txt run.bat run.py
setup_env.bat uninstall_startup.bat
tests/test_distribution.py tests/test_genie.py tests/test_motion.py tests/test_regressions.py
tests/test_settings_startup.py tests/test_v2.py tests/test_localization.py tests/test_release_audit.py
tools/build_release.py tools/check_composition.py tools/check_curve.py tools/check_desktop.py
tools/check_minimize.py tools/check_motion.py tools/check_recovery.py tools/check_relay.py
tools/check_settings.py tools/check_stability.py tools/make_icon.py tools/make_shortcut.py
tools/release_audit.py tools/selftest.py tools/startup.py
tools/requirements-windows.lock tools/signpath-artifact.xml tools/prepare_signing.py
tests/test_signing.py
""".split())
PORTABLE = SHARED | {"language.txt", "config.example.json", "TaskbarZones.exe",
                     "licenses/Python.txt", "licenses/PyInstaller.txt", "_internal/base_library.zip"}
LOCALES = {"zh-CN": "config.example.json", "en-US": "config.example.en-US.json"}
REQUIRED = {
    "_internal/PySide6/Qt6Widgets.dll", "_internal/PySide6/plugins/platforms/qwindows.dll",
    "_internal/PySide6/plugins/imageformats/qico.dll", "_internal/PySide6/plugins/imageformats/qjpeg.dll",
    "_internal/PySide6/plugins/imageformats/qwebp.dll", "_internal/PySide6/translations/qtbase_zh_CN.qm"
}
# Match plausible complete credentials. Library parsers can contain header strings by themselves.
SECRET = re.compile(
    rb"(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----\s+[a-zA-Z0-9+/=]{30,}|"
    rb"(?:gh[pousr]_|github_pat_|(?<![a-zA-Z0-9])sk-(?:proj-)?|xox[baprs]-)[A-Za-z0-9_-]{20,}|"
    rb"AKIA[A-Z0-9]{16}\b|(?i:https?://[^\s/@:]+:[^\s/@]+@)|"
    rb"(?i:\b(?:password|passwd|access_token|api_key|client_secret)\b[\"']?\s*[:=]\s*[\"'][^\s\"']{6,}[\"']))"
)
PROFILE = re.compile(rb"(?i:(?:[a-z]:[\\/]+users[\\/]+|/(?:home|Users)/)[^\\/\s\x00]+[\\/])")
EMAIL = re.compile(rb"(?i:[\w.+-]+@[\w-]+\.[a-z]{2,})")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe_relative(name):
    p = PurePosixPath(name)
    require(bool(name) and p.as_posix() == name and not p.is_absolute() and ".." not in p.parts
            and not any(c in name for c in ("\\", ":", "\0"))
            and all(not part.endswith((" ", ".")) for part in p.parts), "Unsafe archive name")
    return p


def local_markers(*paths):
    variants = set()
    for path in paths:
        value = str(path)
        if not value or len(value) < 5:
            continue
        for text in (value, value.replace("\\", "/"), value.replace("\\", "\\\\")):
            for enc in ("utf8", "utf-16-le"):
                variants.add(text.encode(enc).lower())
    return variants


WIDE_TEXT = re.compile(rb"(?:[\x09\x0a\x0d\x20-\x7e]\x00){6,}")


def scan(data, name, markers, *, dependency=False, text=False):
    lower = data.lower()
    require(not any(m in lower for m in markers), f"Build-machine reference in {name}")
    # A verified dependency can contain upstream debug paths. Never patch vendor binaries.
    require(not SECRET.search(data), f"Possible credential in {name}")
    if not dependency:
        require(not PROFILE.search(data), f"Home directory in {name}")
    # Keep UTF-16 strings separate. Removing every NUL would join distinct locale names in PE tables.
    if b"\x00" in data:
        for segment in WIDE_TEXT.finditer(data):
            raw = segment.group()[::2]
            require(not SECRET.search(raw), f"Possible credential in {name}")
            if not dependency:
                require(not PROFILE.search(raw), f"Home directory in {name}")
    if text:
        data.decode("utf-8-sig")
        if not name.startswith("licenses/"):
            require(not EMAIL.search(data.replace(b"check@2x.png", b"")), f"Contact address in {name}")
        if name.endswith(".bat"):
            require(data.isascii() and b"\n" not in data.replace(b"\r\n", b""), f"Batch encoding in {name}")


def make_zip(archive, root, files):
    """Repackage from bytes. Do not copy timestamps, Git hashes, paths, ACLs or ZIP comments."""
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
        for name in sorted(files):
            safe_relative(name)
            path = root / name
            require(path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(root.resolve()),
                    f"Missing or external input {name}")
            info = ZipInfo(f"{archive.stem}/{name}", STAMP)
            info.create_system = 0
            info.external_attr = 0x20
            info.compress_type = ZIP_DEFLATED
            z.writestr(info, path.read_bytes())


def runtime_hashes(analysis, internal):
    """Compare every bundled shared library and translation with its recorded build input."""
    records = ast.literal_eval(analysis.read_text(encoding="utf8"))
    inputs = {}
    for group in records:
        if not isinstance(group, list):
            continue
        for row in group:
            if not isinstance(row, tuple) or len(row) != 3:
                continue
            name, src, kind = row
            if kind not in ("BINARY", "EXTENSION", "DATA") or not isinstance(name, str):
                continue
            rel = name.replace("\\", "/")
            if Path(rel).suffix.lower() in {".dll", ".pyd", ".qm"}:
                safe_relative(rel)
                inputs[rel] = Path(src)
    actual = {p.relative_to(internal).as_posix() for p in internal.rglob("*") if p.is_file()}
    require(actual == set(inputs) | {"base_library.zip"}, "Unexpected or missing runtime files")
    output = {}
    for name, source in inputs.items():
        digest = sha256(source.read_bytes()).digest()
        require(digest == sha256((internal / name).read_bytes()).digest(), f"Changed runtime {name}")
        output["_internal/" + name] = digest
    require(REQUIRED.issubset(output), "Incomplete Qt runtime")
    return output


def inspect_exe(exe, markers):
    from PyInstaller.archive.readers import CArchiveReader
    archive = CArchiveReader(str(exe))
    scripts = set()
    modules = set()
    for name in archive.toc:
        if name.endswith(".pyz"):
            library = archive.open_embedded_archive(name)
            for module in library.toc:
                code = library.extract(module, raw=True)
                if code:
                    scan(code, module, markers)
                if module == "app" or module.startswith("app."):
                    modules.add(module)
        else:
            scripts.add(name)
            scan(archive.extract(name), name, markers)
    expected = {"app" if p == "app/__init__.py" else p[:-3].replace("/", ".") for p in APP}
    require(modules == expected and "run" in scripts, "Unexpected embedded application modules")
    print(f"Checked {len(scripts)} entry scripts and {len(library.toc)} compressed modules.", flush=True)


def validate(archive, markers, runtime=None):
    expected = SOURCE if runtime is None else PORTABLE | set(runtime)
    with ZipFile(archive) as z:
        require(not z.comment and len(z.infolist()) == len(expected), "Archive count or comment")
        seen = set()
        for info in z.infolist():
            name = info.filename.removeprefix(archive.stem + "/")
            require(info.filename != name and name in expected and name.casefold() not in seen,
                    "Unexpected or duplicate file")
            seen.add(name.casefold())
            path = safe_relative(name)
            require(not info.extra and not info.comment and info.date_time == STAMP
                    and info.external_attr == 0x20 and info.create_system == 0,
                    f"Unexpected metadata on {name}")
            data = z.read(info)
            if name in SCREENSHOTS:
                require(sha256(data).hexdigest() == SCREENSHOTS[name], f"Unreviewed screenshot {name}")
            if runtime and name in runtime:
                require(sha256(data).digest() == runtime[name], f"Runtime changed in archive {name}")
                scan(data, name, markers, dependency=True)
            elif name == "_internal/base_library.zip":
                with ZipFile(BytesIO(data)) as base:
                    require(not base.comment, "Unexpected library comment")
                    for item in base.infolist():
                        safe_relative(item.filename)
                        require(item.filename.endswith(".pyc") and not item.extra and not item.comment
                                and item.date_time == STAMP, "Unexpected Python library entry")
                        scan(base.read(item), item.filename, markers)
            else:
                scan(data, name, markers, text=path.suffix.lower() not in {".ico", ".png", ".exe"})
    print(f"{archive.name} — {len(expected)} permitted files checked.", flush=True)
