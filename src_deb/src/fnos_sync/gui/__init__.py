"""图形界面入口。

优先使用 PyQt5（银河麒麟 / 统信 UOS 默认软件源均提供 python3-pyqt5），
若运行环境缺少 Qt 绑定，则自动退回 Tk 界面，保证「装了就能打开」。
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from .. import client as ipc


def _start_daemon() -> bool:
    try:
        if ipc.is_running():
            return True
        return ipc.spawn_daemon()
    except Exception:
        return False


def run_gui(minimized: bool = False, config_path: Optional[str] = None) -> int:
    daemon_ok = _start_daemon()
    try:
        import PyQt5  # noqa: F401
        from PyQt5 import QtWidgets  # noqa: F401

        from .qt_app import run_qt

        return run_qt(minimized=minimized, config_path=config_path, daemon_ok=daemon_ok)
    except Exception as exc:  # Qt 缺失或无法初始化（如无显示服务器）
        if str(exc):
            print("Qt 界面不可用（%s），使用 Tk 备用界面。" % exc, file=sys.stderr)
    try:
        from .tk_app import run_tk

        return run_tk(minimized=minimized, config_path=config_path, daemon_ok=daemon_ok)
    except Exception as exc:
        print("无法启动图形界面：%s" % exc, file=sys.stderr)
        print("可改用命令行：fnos-sync-unofficial status / fnos-sync-unofficial task list / fnos-sync-unofficial sync", file=sys.stderr)
        return 1
