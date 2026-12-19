"""用干净的提交构建源码包、Windows x64 便携版与校验文件。"""
from __future__ import annotations

import hashlib
import os
from importlib.metadata import distribution
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import __version__
from tools.release_audit import (LOCALES, PORTABLE, SHARED, SOURCE, inspect_exe, local_markers,
                                 make_zip, require, runtime_hashes, validate)



def windows_version(label):
    """保留发行名称的显示精度，只为 Windows 数字资源补足四段。"""
    parts = tuple(int(part) for part in label.split("."))
    if not 2 <= len(parts) <= 4 or any(not 0 <= part <= 65535 for part in parts):
        raise ValueError(f"Invalid Windows version: {label}")
    return parts + (0,) * (4 - len(parts))


def verify_examples(src):
    """Compare both public examples to settings produced by the isolated source tree."""
    check = """
import json
from pathlib import Path
import sys
from app import i18n
i18n.LANGUAGE = sys.argv[1]
from app.importer import seed_config
cfg = seed_config()
expected = (json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2) + '\\n').encode('utf8')
if expected != Path(sys.argv[2]).read_bytes():
    raise ValueError('Default layout differs from the bundled example')
"""
    require((src / "language.txt").read_bytes() == b"zh-CN\n", "Unexpected default marker")
    for language, path in LOCALES.items():
        subprocess.run([sys.executable, "-B", "-X", "utf8", "-c", check, language, path],
                       cwd=src, check=True)


def build(tmp):
    name = "TaskbarZones"
    tag = f"{name}-{__version__}"
    out = ROOT / "dist" / f"{__version__}-public"
    if out.exists():
        raise FileExistsError(f"Release already exists: {out}")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        raise RuntimeError("Commit reviewed changes first.")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    markers = local_markers(ROOT, ROOT.parent, Path.home(), tmp, head, os.environ.get("APPDATA", ""),
                            os.environ.get("LOCALAPPDATA", ""), os.environ.get("COMPUTERNAME", ""))
    source = tmp / f"{tag}-source.zip"
    staging = tmp / "snapshot.zip"
    subprocess.run(["git", "archive", "--format=zip", "-o", str(staging), head], cwd=ROOT, check=True)
    src = tmp / "src"
    src.mkdir()
    with zipfile.ZipFile(staging) as snapshot:
        contents = {p.filename for p in snapshot.infolist() if not p.is_dir()}
        require(contents == SOURCE, "Review source allowlist before packaging")
        for entry in sorted(SOURCE):
            target = src / entry
            target.parent.mkdir(exist_ok=True, parents=True)
            target.write_bytes(snapshot.read(entry))
    verify_examples(src)
    make_zip(source, src, SOURCE)
    validate(source, markers)
    info = tmp / "version.txt"
    version = windows_version(__version__)
    info.write_text(
        f"""VSVersionInfo(ffi=FixedFileInfo(filevers={version}, prodvers={version}, fileType=1),
        kids=[StringFileInfo([StringTable('040904B0', [
        StringStruct('ProductName', '{name}'), StringStruct('FileDescription', 'TaskbarZones'),
        StringStruct('FileVersion', '{__version__}'), StringStruct('ProductVersion', '{__version__}'),
        StringStruct('OriginalFilename', 'TaskbarZones.exe')])]),
        VarFileInfo([VarStruct('Translation', [1033, 1200])])])""", encoding="utf8")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--name", name, "--windowed", "--onedir",
                    "--icon", str(src / "app.ico"), "--version-file", str(info), "--noupx",
                    "--distpath", str(tmp / "output"), "--workpath", str(tmp / "work"),
                    "--specpath", str(tmp / "spec"), "--log-level", "WARN", str(src / "run.py")],
                   cwd=src, check=True, env={**os.environ, "SOURCE_DATE_EPOCH": "315532800",
                                             "PYTHONHASHSEED": "0", "PYTHONDONTWRITEBYTECODE": "1"})
    folder = tmp / "output" / name
    runtime = runtime_hashes(tmp / "work" / name / "Analysis-00.toc", folder / "_internal")
    print(f"Verified {len(runtime)} runtime inputs byte for byte.", flush=True)
    inspect_exe(folder / "TaskbarZones.exe", markers)
    for f in SHARED:
        (folder / f).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src / f, folder / f)
    licenses = folder / "licenses"
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", licenses / "Python.txt")
    pyi = distribution("pyinstaller")
    copyright_file = next(f for f in pyi.files if str(f).endswith("licenses/COPYING.txt"))
    shutil.copyfile(pyi.locate_file(copyright_file), licenses / "PyInstaller.txt")
    archives = []
    for language, example in LOCALES.items():
        portable = tmp / f"{tag}-{language}-windows-x64.zip"
        (folder / "language.txt").write_bytes((language + "\n").encode("ascii"))
        shutil.copyfile(src / example, folder / "config.example.json")
        expected = PORTABLE | set(runtime)
        require(expected == {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file()},
                "Unexpected portable input")
        make_zip(portable, folder, expected)
        validate(portable, markers, runtime)
        archives.append(portable)
    # Publish to a fresh local folder only after every file passes the checks.
    finished = tmp / "verified"
    finished.mkdir()
    lines = []
    for path in [*archives, source]:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        shutil.copyfile(path, finished / path.name)
        lines.append(f"{digest}  {path.name}")
    (finished / "SHA256SUMS.txt").write_text("\n".join(lines)+"\n", encoding="ascii")
    out.parent.mkdir(exist_ok=True)
    finished.rename(out)
    print(out, *lines, sep="\n")


if __name__ == "__main__":
    if sys.platform != "win32" or platform.machine().upper() != "AMD64" or sys.maxsize <= 2**32:
        raise SystemExit("Build with Windows x64 Python.")
    build_root = ROOT / ".test-output"
    build_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=build_root) as work:
        build(Path(work))
