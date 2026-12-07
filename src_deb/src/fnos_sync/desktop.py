"""桌面集成：开机自启、通知、打开目录。

银河麒麟（UKUI）与统信 UOS（DDE）都遵循 XDG Autostart 规范，
因此这里只写 ``~/.config/autostart/fnos-sync-unofficial.desktop``，无需区分桌面环境。
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from . import util

DESKTOP_NAME = "fnos-sync-unofficial.desktop"

_AUTOSTART_TEMPLATE = """[Desktop Entry]
Type=Application
Name=飞牛同步（非官方）
Name[en_US]=fnOS Sync (Unofficial)
Comment=与飞牛 fnOS NAS 保持文件同步
Comment[en_US]=Keep files in sync with fnOS NAS
Exec=fnos-sync-unofficial-gui --minimized
Icon=fnos-sync-unofficial
Terminal=false
Categories=Network;FileTransfer;Utility;
X-GNOME-Autostart-enabled=true
X-Deepin-Vendor=user-custom
StartupNotify=false
"""


def autostart_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "autostart" / DESKTOP_NAME


def autostart_enabled() -> bool:
    return autostart_file().exists()


def enable_autostart() -> bool:
    try:
        target = autostart_file()
        util.ensure_dir(target.parent, 0o755)
        util.atomic_write_text(target, _AUTOSTART_TEMPLATE, mode=0o644)
        return True
    except OSError:
        return False


def disable_autostart() -> bool:
    try:
        target = autostart_file()
        if target.exists():
            target.unlink()
        return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    return enable_autostart() if enabled else disable_autostart()


def notify(title: str, body: str = "", icon: str = "fnos-sync-unofficial", timeout: int = 5000) -> bool:
    """通过 libnotify 发送桌面通知（不可用时静默返回 False）。"""
    if not shutil.which("notify-send"):
        return False
    try:
        subprocess.run(
            ["notify-send", "-a", "飞牛同步", "-i", icon, "-t", str(int(timeout)), title, body],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def open_path(path: Path) -> bool:
    target = str(path)
    opener = shutil.which("xdg-open") or shutil.which("gio")
    if not opener:
        return False
    try:
        if opener.endswith("gio"):
            subprocess.Popen([opener, "open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen([opener, target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def desktop_environment() -> str:
    """粗略识别桌面环境，便于界面做细节适配。"""
    if os.environ.get("XDG_CURRENT_DESKTOP"):
        return os.environ["XDG_CURRENT_DESKTOP"]
    if os.environ.get("KDE_FULL_SESSION"):
        return "KDE"
    if os.environ.get("GNOME_DESKTOP_SESSION_ID"):
        return "GNOME"
    if os.environ.get("XDG_SESSION_TYPE"):
        return os.environ["XDG_SESSION_TYPE"]
    return "unknown"
