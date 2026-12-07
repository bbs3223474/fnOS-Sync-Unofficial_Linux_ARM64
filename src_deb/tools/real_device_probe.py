#!/usr/bin/env python3
"""真机 WebDAV 探测（只读，不下载文件内容）。

凭据通过环境变量传入：FNOS_URL / FNOS_USER / FNOS_PASSWORD。

    python tools/real_device_probe.py --list / --out build/real_probe/root.json
    python tools/real_device_probe.py --find 历年会议照片 --depth 3 --max-dirs 300

输出为 UTF-8 JSON，便于在终端编码不一致时用编辑器查看。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))

from fnos_sync.webdav import WebDAVClient, WebDAVError  # noqa: E402


def entry_dict(item) -> dict:
    return {
        "path": item.path,
        "name": item.name,
        "is_dir": item.is_dir,
        "size": item.size,
        "mtime": item.mtime,
        "etag": item.etag,
    }


def list_dir(client: WebDAVClient, path: str) -> list:
    return [entry_dict(x) for x in client.list_dir(path)]


def find(client: WebDAVClient, query: str, depth: int, max_dirs: int) -> dict:
    """广度优先按名称搜索目录/文件，只做 PROPFIND，不下载。"""
    matches = []
    visited = 0
    queue = [("/", 0)]
    tree = []
    while queue and visited < max_dirs:
        current, level = queue.pop(0)
        visited += 1
        try:
            children = client.list_dir(current)
        except WebDAVError as exc:
            tree.append({"path": current, "error": str(exc)})
            continue
        for item in children:
            record = entry_dict(item)
            record["depth"] = level + 1
            tree.append(record)
            if query.lower() in item.name.lower() or query in item.path:
                matches.append(record)
            if item.is_dir and level + 1 < depth:
                queue.append((item.path, level + 1))
    return {"query": query, "matches": matches, "visited_dirs": visited, "entries": tree}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=os.environ.get("FNOS_URL", ""))
    parser.add_argument("--user", default=os.environ.get("FNOS_USER", ""))
    parser.add_argument("--password", default=os.environ.get("FNOS_PASSWORD", ""))
    parser.add_argument("--list", dest="list_path", default=None, help="列出一级目录")
    parser.add_argument("--find", default=None, help="按名称递归查找")
    parser.add_argument("--depth", type=int, default=3)
    parser.add_argument("--max-dirs", type=int, default=300)
    parser.add_argument("--out", default=None, help="JSON 输出路径")
    args = parser.parse_args()

    if not args.url or not args.user:
        print("缺少 --url / --user 或 FNOS_URL / FNOS_USER", file=sys.stderr)
        return 2

    client = WebDAVClient(args.url, args.user, args.password, verify_tls=False, timeout=30)
    result = {"url": args.url, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        try:
            result["options"] = client.options()
        except WebDAVError as exc:
            result["options_error"] = str(exc)
        root = client.stat("/")
        result["root"] = entry_dict(root) if root else None
        result["quota"] = client.quota()
        if args.find:
            result["search"] = find(client, args.find, args.depth, args.max_dirs)
        else:
            path = args.list_path or "/"
            result["path"] = path
            result["entries"] = list_dir(client, path)
        payload = json.dumps(result, ensure_ascii=False, indent=2)
        if args.out:
            target = Path(args.out)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(payload, encoding="utf-8")
            print("已写入 %s" % target)
        else:
            print(payload)
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
