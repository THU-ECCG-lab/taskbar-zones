"""命令行安装 / 卸载开机自启。

用法：
    python tools\\startup.py install
    python tools\\startup.py remove
    python tools\\startup.py status
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import startup  # noqa: E402


def main() -> int:
    action = (sys.argv[1] if len(sys.argv) > 1 else "status").lower()
    if action == "install":
        path = startup.enable()
        print(f"已设置开机自启：{path}")
        return 0
    if action in ("remove", "uninstall", "disable"):
        startup.disable()
        print("已取消开机自启。")
        return 0
    print(f"当前状态：{'已启用' if startup.is_enabled() else '未启用'}")
    print(f"自启脚本：{startup.startup_vbs_path()}")
    print(f"启动命令：{startup.run_bat_path()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
