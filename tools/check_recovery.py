"""模拟任务栏，使用真实的 Windows 进程句柄验证进程突然消失和正常退出。"""
from pathlib import Path
from unittest.mock import patch
import tempfile
import subprocess
import sys
import os
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import recovery, winapi


def wait_for(path, timeout=12):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        if path.exists():
            return
        time.sleep(.04)
    raise TimeoutError(path.name)


def record(directory):
    # 唯一写入位置是本次 TemporaryDirectory。始终屏蔽真实的 Shell 设置函数。
    changes = directory / "fake-state.txt"
    winapi.taskbar_autohide_state = lambda: changes.exists() and changes.read_text().endswith("1")
    def set_state(on):
        with changes.open("a") as f:
            f.write("1" if on else "0")
    winapi.taskbar_autohide = set_state
    recovery.shell_session = lambda: "TEST_ONLY"
    return recovery.Recovery(directory/"config.json")


def owner(directory, mode):
    real_popen = subprocess.Popen
    guard = record(directory)

    def spawn(cmd, **kwargs):
        assert cmd[-2] == "--taskbar-guard"
        return real_popen([sys.executable, __file__, "--fixture-guard", str(directory), cmd[-1]], **kwargs)

    with patch.object(recovery.subprocess, "Popen", spawn):
        taskbar = winapi.TaskbarAutoHide(guard)
        taskbar.sync(True)
        wait_for(directory/"waiting")
        assert taskbar._changed
        if mode == "clean":
            taskbar.sync(False)
            return
        if mode == "override":
            winapi.taskbar_autohide(False)
            taskbar.observe()
            winapi.taskbar_autohide(True)
        os._exit(42)  # 仅结束自建的模拟进程，刻意跳过析构与 finally。


def guard_fixture(directory, token):
    guard = record(directory)
    (directory/"waiting").touch()
    guard.watch(token)
    (directory/"exited").touch()


def main():
    if len(sys.argv) == 4 and sys.argv[1] == "--fixture-owner":
        return owner(Path(sys.argv[2]), sys.argv[3])
    if len(sys.argv) == 4 and sys.argv[1] == "--fixture-guard":
        return guard_fixture(Path(sys.argv[2]), sys.argv[3])
    for mode, expected in (("crash", "10"), ("clean", "10"), ("override", "101")):
        with tempfile.TemporaryDirectory() as td:
            finished = subprocess.run([sys.executable, __file__, "--fixture-owner", td, mode], timeout=16,
                                      creationflags=subprocess.CREATE_NO_WINDOW)
            assert finished.returncode == (0 if mode == "clean" else 42), finished.returncode
            wait_for(Path(td)/"exited")
            actual = (Path(td)/"fake-state.txt").read_text()
            assert actual == expected, (mode, actual, expected)
            assert not (Path(td)/"config.json.taskbar-owner").exists()
        print(mode, "PASS")
    print("Real process wait and release passed. System settings mocked throughout.")


if __name__ == "__main__":
    main()
