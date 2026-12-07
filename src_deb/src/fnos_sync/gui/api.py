"""后台服务调用封装（带断线重连）。"""

from __future__ import annotations

from typing import Any

from .. import client as ipc


class ApiError(Exception):
    pass


class Api:
    def __init__(self) -> None:
        self._client = None

    def call(self, command: str, **params: Any) -> Any:
        last_error: Exception = ipc.DaemonNotRunning("后台服务未运行")
        for attempt in range(2):
            try:
                if self._client is None:
                    self._client = ipc.DaemonClient(timeout=20)
                return self._client.call(command, **params)
            except ipc.DaemonNotRunning as exc:
                last_error = exc
                self._client = None
                if attempt == 0:
                    ipc.spawn_daemon(wait=6)
                continue
            except RuntimeError as exc:
                last_error = exc
                break
        raise ApiError(str(last_error))

    def status(self) -> dict:
        return self.call("status")

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
