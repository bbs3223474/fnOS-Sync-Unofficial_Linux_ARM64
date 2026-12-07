"""守护进程 IPC 客户端（CLI 与图形界面共用）。"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

from . import util


class DaemonNotRunning(Exception):
    pass


class DaemonClient:
    """与 ``fnos-sync daemon`` 通信；不可用时抛出 DaemonNotRunning。"""

    def __init__(self, timeout: float = 15.0):
        self.timeout = timeout
        self._sock: Optional[socket.socket] = None
        self._reader = None
        self._counter = 0

    # ---------------------------------------------------------------- 连接
    def _connect(self) -> socket.socket:
        if self._sock is not None:
            return self._sock
        sock_path = util.socket_path()
        if sock_path.exists() and hasattr(socket, "AF_UNIX"):
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(self.timeout)
            try:
                sock.connect(str(sock_path))
                self._sock = sock
                return sock
            except OSError:
                sock.close()
        port_file = util.app_paths()["runtime"] / "daemon.port"
        if port_file.exists():
            try:
                port = int(port_file.read_text(encoding="utf-8").strip())
                sock = socket.create_connection(("127.0.0.1", port), timeout=self.timeout)
                sock.settimeout(self.timeout)
                self._sock = sock
                return sock
            except (OSError, ValueError):
                pass
        raise DaemonNotRunning("后台服务未运行")

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._reader = None

    def __enter__(self) -> "DaemonClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ---------------------------------------------------------------- 调用
    def call(self, cmd: str, **params: Any) -> Any:
        for attempt in range(2):
            sock = self._connect()
            self._counter += 1
            request_id = self._counter
            payload = json.dumps({"id": request_id, "cmd": cmd, "params": params}, ensure_ascii=False)
            try:
                sock.sendall((payload + "\n").encode("utf-8"))
                reader = sock.makefile("rb")
                line = reader.readline()
                if not line:
                    raise DaemonNotRunning("后台服务已断开")
                response = json.loads(line.decode("utf-8"))
            except (OSError, ValueError) as exc:
                self.close()
                if attempt == 0:
                    time.sleep(0.3)
                    continue
                raise DaemonNotRunning("与后台服务通信失败：%s" % exc)
            if not response.get("ok"):
                raise RuntimeError(response.get("error") or "未知错误")
            return response.get("result")
        raise DaemonNotRunning("与后台服务通信失败")

    def ping(self) -> bool:
        try:
            return bool(self.call("ping").get("pong"))
        except (DaemonNotRunning, RuntimeError):
            return False


def is_running() -> bool:
    path = util.app_paths()["runtime"] / "daemon.state"
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if data.get("state") != "running":
        return False
    try:
        os.kill(int(data.get("pid") or 0), 0)
        return True
    except (OSError, ValueError):
        return False


def _spawn_command() -> list:
    exe = shutil.which("fnos-sync")
    if exe:
        return [exe, "daemon", "--foreground"]
    package_parent = Path(__file__).resolve().parent.parent
    env = dict(os.environ)
    env["PYTHONPATH"] = str(package_parent) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    return [sys.executable, "-m", "fnos_sync.cli", "daemon", "--foreground"]


def spawn_daemon(wait: float = 8.0) -> bool:
    """在后台拉起守护进程，并等待其可连接。"""
    if is_running():
        return True
    command = _spawn_command()
    env = dict(os.environ)
    package_parent = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = package_parent + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        subprocess.Popen(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
            cwd=str(Path.home()),
        )
    except OSError:
        return False
    deadline = time.time() + wait
    while time.time() < deadline:
        if DaemonClient(timeout=1.0).ping():
            return True
        time.sleep(0.25)
    return False


def get_status() -> Optional[Dict[str, Any]]:
    try:
        return DaemonClient(timeout=5).call("status")
    except (DaemonNotRunning, RuntimeError):
        return None
