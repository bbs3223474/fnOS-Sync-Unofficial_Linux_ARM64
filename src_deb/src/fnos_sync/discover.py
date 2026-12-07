"""局域网设备发现。

飞牛 fnOS 的 WebDAV 服务默认监听 5005（HTTP）/ 5006（HTTPS）。
这里对同网段做一次轻量并发探测：先建立 TCP 连接，再发一个 ``OPTIONS``
请求，凡返回 ``DAV`` 头或 207/401 的主机即认为可作同步目标。
"""

from __future__ import annotations

import concurrent.futures
import http.client
import socket
import subprocess
import time
from typing import Dict, Iterable, List, Optional

from . import util

DEFAULT_PORTS = (5005, 5006)


def local_ip() -> str:
    """获取本机在局域网中的 IPv4 地址。"""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("223.5.5.5", 80))
            return sock.getsockname()[0]
        finally:
            sock.close()
    except OSError:
        pass
    try:
        output = subprocess.run(
            ["hostname", "-I"], capture_output=True, text=True, timeout=3, check=False
        ).stdout
        for token in output.split():
            if token.count(".") == 3 and not token.startswith("127."):
                return token
    except (OSError, subprocess.SubprocessError):
        pass
    return "127.0.0.1"


def guess_subnet(ip: Optional[str] = None) -> str:
    ip = ip or local_ip()
    parts = ip.split(".")
    if len(parts) != 4:
        return "192.168.1"
    return ".".join(parts[:3])


def probe(host: str, port: int, timeout: float = 0.6) -> Optional[Dict[str, object]]:
    started = time.time()
    conn = None
    try:
        if port == 5006:
            import ssl

            context = ssl._create_unverified_context()
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=context)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.request("OPTIONS", "/", headers={"User-Agent": util.USER_AGENT, "Connection": "close"})
        response = conn.getresponse()
        response.read()
        headers = {k.lower(): v for k, v in response.getheaders()}
        dav = headers.get("dav", "")
        server = headers.get("server", "")
        if response.status in (200, 207, 401, 403) and (
            dav or "webdav" in server.lower() or response.status == 207
        ):
            scheme = "https" if port == 5006 else "http"
            return {
                "url": "%s://%s:%d" % (scheme, host, port),
                "host": host,
                "port": port,
                "status": response.status,
                "dav": dav,
                "server": server,
                "elapsed": round(time.time() - started, 3),
                "needs_auth": response.status == 401,
            }
    except (OSError, http.client.HTTPException):
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return None


def discover(
    subnet: Optional[str] = None,
    ports: Iterable[int] = DEFAULT_PORTS,
    *,
    workers: int = 64,
    timeout: float = 0.6,
    progress=None,
) -> List[Dict[str, object]]:
    """扫描 /24 网段，返回发现的 WebDAV 设备（按地址排序）。"""
    prefix = subnet or guess_subnet()
    prefix = prefix.rstrip(".")
    hosts = ["%s.%d" % (prefix, index) for index in range(1, 255)]
    found: List[Dict[str, object]] = []
    total = len(hosts) * len(tuple(ports))
    done = 0

    def task(host: str, port: int) -> Optional[Dict[str, object]]:
        return probe(host, port, timeout=timeout)

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(4, workers)) as pool:
        futures = [pool.submit(task, host, port) for host in hosts for port in ports]
        for future in concurrent.futures.as_completed(futures):
            done += 1
            if progress is not None and done % 16 == 0:
                try:
                    progress(done, total)
                except Exception:
                    pass
            try:
                item = future.result()
            except Exception:
                item = None
            if item:
                found.append(item)
    found.sort(key=lambda item: (str(item["host"]), int(item["port"])))  # type: ignore[arg-type]
    return found
