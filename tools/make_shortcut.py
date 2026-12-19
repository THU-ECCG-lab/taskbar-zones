"""在桌面生成「分区栏」快捷方式。

按 MS-SHLLINK 规范写出 .lnk 内容，无需注册 COM 组件。
写完会用 SHGetFileInfoW 让 Windows 自己解析一遍，确认它认得这是个有效快捷方式。

用法： venv\\Scripts\\python.exe tools\\make_shortcut.py
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYTHONW = os.path.join(ROOT, "venv", "Scripts", "pythonw.exe")
RUNPY = os.path.join(ROOT, "run.py")
ICON = os.path.join(ROOT, "app.ico")

# Shell Link 头里用到的常量
HAS_LINK_TARGET_ID_LIST = 0x00000001
HAS_LINK_INFO = 0x00000002
HAS_WORKING_DIR = 0x00000010
HAS_ARGUMENTS = 0x00000020
HAS_ICON_LOCATION = 0x00000040

CLSID_SHELL_LINK = bytes(
    (0x01, 0x14, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00,
     0xC0, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x46)
)
DRIVE_FIXED = 3


def _ansi(text: str) -> bytes:
    """.lnk 的非 Unicode 分支用系统 ANSI 码页。"""
    return text.encode("mbcs")


def _string_data(text: str) -> bytes:
    raw = _ansi(text)
    return struct.pack("<H", len(raw)) + raw


def _volume_of(path: str) -> tuple[int, int]:
    """取目标所在盘的 (DriveType, 卷序列号)。

    卷序列号必须是真的：写 0 会让 shell 在解算 LinkInfo 时判为「不是这块盘」，
    然后回退到相对路径——跨盘没有相对路径，最终就报 1155 没有关联程序。
    """
    root = os.path.splitdrive(os.path.abspath(path))[0] + "\\"
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetVolumeInformationW.argtypes = [
        wt.LPCWSTR, wt.LPWSTR, wt.DWORD,
        ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
        ctypes.POINTER(wt.DWORD), wt.LPWSTR, wt.DWORD,
    ]
    serial = wt.DWORD()
    maxlen = wt.DWORD()
    flags = wt.DWORD()
    fsname = ctypes.create_unicode_buffer(64)
    ok = k32.GetVolumeInformationW(
        root, None, 0, ctypes.byref(serial), ctypes.byref(maxlen),
        ctypes.byref(flags), fsname, 64,
    )
    if not ok:
        return DRIVE_FIXED, 0

    drive_type = DRIVE_FIXED
    k32.GetDriveTypeW.argtypes = [wt.LPCWSTR]
    k32.GetDriveTypeW.restype = wt.UINT
    dtype = k32.GetDriveTypeW(root)
    if dtype in (2, 3, 4, 5, 6):   # 可移动/固定/网络/CD/内存盘
        drive_type = {2: 2, 3: 3, 4: 4, 5: 5, 6: 6}[dtype]
    return drive_type, serial.value


def _link_info(local_base_path: str) -> bytes:
    """VolumeIDAndLocalBasePath 分支：真实盘符类型与序列号 + 绝对路径 + 空后缀。"""
    path = _ansi(local_base_path) + b"\x00"
    suffix = b"\x00"

    drive_type, serial = _volume_of(local_base_path)
    volume_id = struct.pack("<IIII", 17, drive_type, serial, 0x10) + b"\x00"  # 空卷标

    header_size = 0x1C
    volume_off = header_size
    local_off = volume_off + len(volume_id)
    suffix_off = local_off + len(path)
    total = suffix_off + len(suffix)

    head = struct.pack(
        "<IIIIIII",
        total,
        header_size,
        0x1,            # VolumeIDAndLocalBasePath
        volume_off,
        local_off,
        0,              # 没有网络相对路径
        suffix_off,
    )
    return head + volume_id + path + suffix


def _target_id_list(path: str) -> bytes:
    """用 SHParseDisplayName 拿到标准 PIDL，作为 LinkTargetIDList。

    没有这一段，ShellExecute 会把 .lnk 当成未知类型，直接报 1155。
    """
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    shell32.SHParseDisplayName.argtypes = [
        wt.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), wt.DWORD,
        ctypes.POINTER(wt.DWORD),
    ]
    shell32.SHParseDisplayName.restype = ctypes.c_long
    shell32.ILGetSize.argtypes = [ctypes.c_void_p]
    shell32.ILGetSize.restype = wt.UINT

    pidl = ctypes.c_void_p()
    attrs = wt.DWORD()
    hr = shell32.SHParseDisplayName(os.path.abspath(path), None, ctypes.byref(pidl), 0, ctypes.byref(attrs))
    if hr != 0 or not pidl:
        raise OSError(f"SHParseDisplayName 失败：0x{hr & 0xFFFFFFFF:08X}")

    size = shell32.ILGetSize(pidl)
    raw = ctypes.string_at(pidl, size)
    ole32.CoTaskMemFree(pidl)
    return struct.pack("<H", len(raw)) + raw


def build_lnk(target: str, arguments: str, working_dir: str, icon: str) -> bytes:
    flags = HAS_LINK_INFO
    if working_dir:
        flags |= HAS_WORKING_DIR
    if arguments:
        flags |= HAS_ARGUMENTS
    if icon:
        flags |= HAS_ICON_LOCATION

    id_list = _target_id_list(target)
    flags |= HAS_LINK_TARGET_ID_LIST

    header = struct.pack("<I", 0x4C) + CLSID_SHELL_LINK
    header += struct.pack("<I", flags)
    header += struct.pack("<I", 0x00000020)      # FILE_ATTRIBUTE_ARCHIVE
    header += struct.pack("<QQQ", 0, 0, 0)       # 三个时间戳
    header += struct.pack("<I", 0)               # FileSize
    header += struct.pack("<i", 0)               # IconIndex
    header += struct.pack("<I", 1)               # SW_SHOWNORMAL
    header += struct.pack("<H", 0)               # HotKey
    header += struct.pack("<H", 0)               # Reserved
    header += struct.pack("<II", 0, 0)           # Reserved2/3

    body = id_list + _link_info(target)
    if working_dir:
        body += _string_data(working_dir)
    if arguments:
        body += _string_data(arguments)
    if icon:
        body += _string_data(icon)
    return header + body


def verify(path: str) -> str:
    """让 shell 解析这个 .lnk：SFGAO_LINK 置位说明它认得。"""
    shlwapi = ctypes.WinDLL("shell32", use_last_error=True)
    SFGAO_LINK = 0x00000004
    SHGFI_ATTRIBUTES = 0x00000800

    class SHFILEINFOW(ctypes.Structure):
        _fields_ = [
            ("hIcon", wt.HICON),
            ("iIcon", ctypes.c_int),
            ("dwAttributes", wt.DWORD),
            ("szDisplayName", wt.WCHAR * 260),
            ("szTypeName", wt.WCHAR * 80),
        ]

    shlwapi.SHGetFileInfoW.argtypes = [
        wt.LPCWSTR, wt.DWORD, ctypes.POINTER(SHFILEINFOW), wt.UINT, wt.UINT
    ]
    shlwapi.SHGetFileInfoW.restype = ctypes.c_void_p

    info = SHFILEINFOW()
    ret = shlwapi.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info), SHGFI_ATTRIBUTES)
    if not ret:
        return "shell 无法解析"
    ok = bool(info.dwAttributes & SFGAO_LINK)
    return f"shell 已识别为快捷方式（属性 0x{info.dwAttributes:08X}）" if ok else \
           f"警告：属性 0x{info.dwAttributes:08X} 不含 SFGAO_LINK"


def main() -> int:
    for need in (PYTHONW, RUNPY, ICON):
        if not os.path.exists(need):
            print(f"缺少文件：{need}")
            return 1

    desktop = os.path.join(os.path.expanduser("~"), "Desktop")
    if not os.path.isdir(desktop):
        print("找不到桌面目录")
        return 1
    link = os.path.join(desktop, "分区栏.lnk")

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx(None, 2)   # STA，SHParseDisplayName 需要
    try:
        data = build_lnk(
            target=PYTHONW,
            arguments=f'"{RUNPY}"',
            working_dir=ROOT,
            icon=ICON,
        )
    finally:
        ole32.CoUninitialize()

    with open(link, "wb") as fp:
        fp.write(data)

    print(f"已生成：{link}（{len(data)} 字节）")
    print(f"  目标：{PYTHONW}")
    print(f"  参数：\"{RUNPY}\"")
    print(f"  工作目录：{ROOT}")
    print(f"  图标：{ICON}")
    print(f"  校验：{verify(link)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
