"""启动入口（给 run.bat / pythonw 用）。

放在项目根目录是为了让 `app` 能作为包被导入；直接 `python app\\main.py`
会因为是包内的相对导入而报错。
"""

from __future__ import annotations

import os
import sys
from types import TracebackType

ROOT = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
if not getattr(sys, "frozen", False):
    sys.path.insert(0, ROOT)

def main():
    if len(sys.argv) == 3 and sys.argv[1] == "--taskbar-guard":
        from app.config import CONFIG_PATH
        from app.recovery import Recovery
        Recovery(CONFIG_PATH).watch(sys.argv[2])
        return 0
    from app.main import main as start
    return start()


def _diagnostic(error: BaseException) -> str:
    """Only include code locations in this distribution, never exception data or locals."""
    lines = [type(error).__name__ if type(error).__module__ == "builtins" else "ApplicationError"]
    tb: TracebackType | None = error.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        name = frame.f_globals.get("__name__", "")
        if name in ("__main__", "run") or name.startswith("app."):
            lines.append(f"  {name} / {frame.f_code.co_name} / {tb.tb_lineno}")
        tb = tb.tb_next
    return "\n".join(lines) + "\n"


def _log_crash(error: BaseException) -> None:
    try:
        log_dir = os.path.join(ROOT, "logs")
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, "error.log"), "a", encoding="utf-8") as fp:
            fp.write(_diagnostic(error))
    except OSError:
        pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as error:
        _log_crash(error)
        if getattr(sys, 'frozen', False):
            raise SystemExit(1) from None
        raise
