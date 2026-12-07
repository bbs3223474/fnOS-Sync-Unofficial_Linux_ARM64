"""飞牛同步校验服务客户端。

服务由 fnOS 应用 ``fnos-sync-agent`` 提供，返回远端文件的 MD5 清单。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Optional, Tuple


class AgentError(Exception):
    pass


class AgentClient:
    def __init__(self, url: str, token: str, timeout: int = 120):
        self.url = (url or "").rstrip("/")
        self.token = token or ""
        self.timeout = max(10, int(timeout))
        if not self.url:
            raise AgentError("未配置校验服务地址")

    def _request(self, path: str) -> Dict:
        request = urllib.request.Request(
            self.url + path,
            headers={
                "X-Auth-Token": self.token,
                "Accept": "application/json",
                "Accept-Encoding": "identity",
                "User-Agent": "fnos-sync-agent-client/1.0",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:300].decode("utf-8", "replace")
            raise AgentError("校验服务返回 %s：%s" % (exc.code, detail))
        except (urllib.error.URLError, OSError) as exc:
            raise AgentError("无法连接校验服务：%s" % exc)
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError as exc:
            raise AgentError("校验服务返回格式错误：%s" % exc)

    def ping(self) -> Dict:
        return self._request("/v1/ping")

    def rescan(self) -> Dict:
        """请求 NAS 端扫描一次授权目录（不常驻扫描，避免唤醒硬盘）。"""
        request = urllib.request.Request(
            self.url + "/v1/rescan",
            data=b"{}",
            headers={
                "X-Auth-Token": self.token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise AgentError("无法请求校验服务扫描：%s" % exc)

    def manifest(self, root: str) -> Tuple[Dict[str, str], Dict]:
        """返回 ({相对路径: md5}, 服务端状态)。未索引完成的条目不会出现。"""
        query = urllib.parse.urlencode({"root": root})
        data = self._request("/v1/manifest?" + query)
        files = data.get("files") or []
        hashes = {str(item.get("p")): str(item.get("md5")) for item in files if item.get("md5")}
        meta = {
            "root": data.get("root"),
            "generated_at": data.get("generated_at"),
            "scan": data.get("scan") or {},
            "count": len(hashes),
        }
        return hashes, meta
