"""系统任务栏的临时接管凭据。只恢复同一桌面会话中程序实际申请的自动隐藏。"""
from __future__ import annotations

import ctypes as c
import ctypes.wintypes as wt
import json
import os
import subprocess
import sys
import uuid

from . import config, winapi

_kernel = c.WinDLL("kernel32", use_last_error=True)
_user = c.WinDLL("user32", use_last_error=True)
_kernel.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
_kernel.OpenProcess.restype = wt.HANDLE
_kernel.GetProcessTimes.argtypes = [wt.HANDLE] + [c.c_void_p] * 4
_kernel.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
_kernel.WaitForSingleObject.restype = wt.DWORD
_kernel.CloseHandle.argtypes = [wt.HANDLE]
_user.GetShellWindow.restype = wt.HWND
_user.GetWindowThreadProcessId.argtypes = [wt.HWND, c.POINTER(wt.DWORD)]


def birth(pid):
    """0 表示 PID 已失效，None 表示无权确认，其他为进程创建时刻。"""
    handle = _kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return 0 if c.get_last_error() == 87 else None
    try:
        times = [c.c_uint64() for _ in range(4)]
        if _kernel.GetProcessTimes(handle, *(c.byref(t) for t in times)):
            # WaitForSingleObject 返回后，持有的进程句柄仍可能让旧 PID 可查询。
            # 此时退出时间有效，不能将其误判为仍然存活。
            return 0 if times[1].value else times[0].value
        return None
    finally:
        _kernel.CloseHandle(handle)


def shell_session():
    pid = wt.DWORD()
    if not _user.GetWindowThreadProcessId(_user.GetShellWindow(), c.byref(pid)):
        return None
    created = birth(pid.value)
    return f"{pid.value}@{created}" if created else None


class Recovery:
    def __init__(self, config_path):
        self.path = os.fspath(config_path) + ".taskbar-owner"
        self.token = ""
        self.worker = None

    def read(self):
        try:
            with open(self.path, "rb") as f:
                doc = json.loads(f.read(2049))
            if (isinstance(doc, dict) and doc.get("schema") == 1 and doc.get("initial") is False
                    and doc.get("requested") is True and isinstance(doc.get("token"), str)
                    and len(doc["token"]) == 32 and isinstance(doc.get("shell"), str)
                    and type(doc.get("pid")) is int and 0 < doc["pid"] <= 0xffffffff
                    and type(doc.get("created")) is int and doc["created"] > 0):
                return doc
        except (OSError, TypeError, ValueError, RecursionError):
            pass
        return None

    def _remove(self, token):
        doc = self.read()
        if doc and doc["token"] == token:
            try:
                os.unlink(self.path)
            except OSError:
                pass

    def recover(self, expected=None):
        doc = self.read()
        if not doc or (expected and doc["token"] != expected):
            return False
        stamp = birth(doc["pid"])
        if stamp is None or stamp == doc["created"]:
            return False
        session = shell_session()
        if not session:
            return False
        changed = False
        if session == doc["shell"] and winapi.taskbar_autohide_state() and self.read() == doc:
            winapi.taskbar_autohide(False)
            if winapi.taskbar_autohide_state():
                return False
            changed = True
        self._remove(doc["token"])
        return changed

    def arm(self):
        session, created = shell_session(), birth(os.getpid())
        if not session or not created or self.read():
            return False
        token = uuid.uuid4().hex
        doc = dict(schema=1, token=token, pid=os.getpid(), created=created, shell=session,
                   initial=False, requested=True)
        try:
            config._atomic_write(self.path, json.dumps(doc).encode("ascii"))
        except OSError:
            return False
        self.token = token
        cmd = [sys.executable]
        if not getattr(sys, "frozen", False):
            cmd.append(os.path.join(config.APP_ROOT, "run.py"))
        cmd.extend(("--taskbar-guard", token))
        try:
            self.worker = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError:
            # 守护进程不可用时仍保留下一次正常启动时的检查。
            self.worker = None
        return True

    def disarm(self):
        if self.token:
            self._remove(self.token)
            self.token = ""

    def watch(self, token):
        doc = self.read()
        if not doc or doc["token"] != token:
            return
        if birth(doc["pid"]) != doc["created"]:
            self.recover(token)
            return
        handle = _kernel.OpenProcess(0x00100000, False, doc["pid"])  # SYNCHRONIZE
        if not handle:
            self.recover(token)
            return
        try:
            # 每秒仅检查是否仍持有凭据，不轮询其他程序或修改系统选项。
            while self.read() == doc:
                result = _kernel.WaitForSingleObject(handle, 1000)
                if result == 0:
                    self.recover(token)
                    return
                if result != 258:  # WAIT_TIMEOUT
                    return
        finally:
            _kernel.CloseHandle(handle)
