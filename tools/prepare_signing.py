"""Stage only the shared, unsigned first-party PE from a freshly audited Windows build."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import re
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import __version__
from tools.build_release import windows_version
from tools.release_audit import LOCALES, require

EXE = "TaskbarZones.exe"


def checked_executable(folder: Path, version: str) -> bytes:
    prefix = f"TaskbarZones-{version}"
    packages = [f"{prefix}-{locale}-windows-x64.zip" for locale in LOCALES]
    expected = {*packages, f"{prefix}-source.zip"}
    digests = {}
    for row in (folder / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        digest, sep, name = row.partition("  ")
        require(sep and re.fullmatch(r"[0-9a-f]{64}", digest) and name in expected
                and name not in digests, "Unexpected or duplicate release digest")
        digests[name] = digest
    require(set(digests) == expected, "Missing release digest")
    shared = None
    for name in sorted(expected):
        path = folder / name
        require(path.is_file() and not path.is_symlink()
                and sha256(path.read_bytes()).hexdigest() == digests[name], "Release digest mismatch")
        if name not in packages:
            continue
        with ZipFile(path) as z:
            target = f"{path.stem}/{EXE}"
            require([f for f in z.namelist() if f.lower().endswith(".exe")] == [target],
                    "Unexpected executable or duplicate entry")
            payload = z.read(target)
        require(payload.startswith(b"MZ") and (shared is None or payload == shared),
                "Invalid executable or different language builds")
        shared = payload
    require(shared is not None, "No candidate")
    return shared


def validate_pe(payload: bytes, version: str) -> None:
    import pefile  # Installed by the locked Windows build, not needed to run the app.
    with pefile.PE(data=payload, fast_load=True) as pe:
        directory = pefile.DIRECTORY_ENTRY
        pe.parse_data_directories(directories=[directory["IMAGE_DIRECTORY_ENTRY_RESOURCE"]])
        require(pe.FILE_HEADER.Machine == pefile.MACHINE_TYPE["IMAGE_FILE_MACHINE_AMD64"]
                and not pe.is_dll() and pe.OPTIONAL_HEADER.Subsystem == 2, "Expected a Windows x64 GUI executable")
        cert = pe.OPTIONAL_HEADER.DATA_DIRECTORY[directory["IMAGE_DIRECTORY_ENTRY_SECURITY"]]
        require(not cert.Size and not cert.VirtualAddress, "Candidate already has a certificate")
        tables = [table.entries for group in pe.FileInfo for item in group
                  if item.Key == b"StringFileInfo" for table in item.StringTable]
        expected = {b"ProductName": b"TaskbarZones", b"OriginalFilename": EXE.encode("ascii"),
                    b"FileVersion": version.encode("ascii"), b"ProductVersion": version.encode("ascii")}
        require(len(tables) == 1 and all(tables[0].get(k) == v for k, v in expected.items()),
                "Unexpected Windows version strings")
        a, b, c, d = windows_version(version)
        parts = ((a << 16) | b, (c << 16) | d)
        info, = pe.VS_FIXEDFILEINFO
        require((info.ProductVersionMS, info.ProductVersionLS) == parts
                and (info.FileVersionMS, info.FileVersionLS) == parts, "Unexpected Windows numeric version")


def prepare(root: Path = ROOT, version: str = __version__) -> Path:
    windows_version(version)
    payload = checked_executable(root / "dist" / f"{version}-public", version)
    validate_pe(payload, version)
    output = root / ".test-output" / "unsigned"
    output.mkdir(parents=True, exist_ok=False)
    target = output / EXE
    with target.open("xb") as stream:
        stream.write(payload)
    print(f"{EXE} {version} / Windows x64 / unsigned / identical in both languages")
    print(f"SHA-256 {sha256(payload).hexdigest()}")
    return target


if __name__ == "__main__":
    prepare()
