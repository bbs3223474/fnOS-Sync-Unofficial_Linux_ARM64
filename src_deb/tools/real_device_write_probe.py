#!/usr/bin/env python3
"""真机写入能力探测：MKCOL / PUT / GET / MOVE / DELETE。

只创建一个临时目录和几十字节的测试文件，结束后全部删除，不触碰既有照片。
结果写入 JSON（UTF-8）。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fnos_sync.webdav import WebDAVClient, WebDAVError  # noqa: E402


def main() -> int:
    url = os.environ.get("FNOS_URL", "")
    user = os.environ.get("FNOS_USER", "")
    password = os.environ.get("FNOS_PASSWORD", "")
    base = os.environ.get("FNOS_BASE", "/团队文件-历年会议照片")
    out = Path(os.environ.get("FNOS_OUT", str(PROJECT / "build" / "real_probe" / "write_probe.json")))
    stamp = time.strftime("%Y%m%d-%H%M%S")
    probe_dir = "%s/_fnos_sync_probe_%s" % (base.rstrip("/"), stamp)
    result = {"url": url, "base": base, "probe_dir": probe_dir, "steps": []}

    def record(step: str, ok: bool, detail: object = "") -> None:
        result["steps"].append({"step": step, "ok": ok, "detail": detail})

    client = WebDAVClient(url, user, password, verify_tls=False, timeout=30)
    created_dir = False
    try:
        try:
            client.mkcol(probe_dir)
            created_dir = True
            record("MKCOL", True, probe_dir)
        except WebDAVError as exc:
            record("MKCOL", False, {"status": exc.status, "error": str(exc)})

        if created_dir:
            remote_file = probe_dir + "/hello.txt"
            local = out.parent / "probe_hello.txt"
            local.parent.mkdir(parents=True, exist_ok=True)
            local.write_bytes("你好 fnOS WebDAV".encode("utf-8"))
            try:
                size, etag = client.put_file(local, remote_file)
                record("PUT", True, {"bytes": size, "etag": etag})
            except WebDAVError as exc:
                record("PUT", False, {"status": exc.status, "error": str(exc)})

            try:
                info = client.stat(remote_file)
                record("PROPFIND file", info is not None, {"size": info.size if info else None})
            except WebDAVError as exc:
                record("PROPFIND file", False, str(exc))

            try:
                downloaded = out.parent / "probe_hello_down.txt"
                client.get_file(remote_file, downloaded)
                same = downloaded.read_bytes() == local.read_bytes()
                record("GET", same, {"same_content": same, "size": downloaded.stat().st_size})
            except (WebDAVError, OSError) as exc:
                record("GET", False, str(exc))

            try:
                client.move(remote_file, probe_dir + "/moved.txt")
                record("MOVE", client.exists(probe_dir + "/moved.txt"), "moved.txt")
            except WebDAVError as exc:
                record("MOVE", False, {"status": exc.status, "error": str(exc)})
    finally:
        if created_dir:
            try:
                client.delete(probe_dir)
                record("DELETE cleanup", True, probe_dir)
            except WebDAVError as exc:
                record("DELETE cleanup", False, {"status": exc.status, "error": str(exc)})
        client.close()

    result["ok"] = all(step["ok"] for step in result["steps"]) and bool(result["steps"])
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("已写入 %s" % out)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
