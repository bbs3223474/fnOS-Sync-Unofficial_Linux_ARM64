#!/usr/bin/env python3
"""飞牛同步校验服务（fnOS 应用内运行）。

为桌面客户端提供远端文件的 MD5 校验值，避免在“首次建立基线”时只能按大小猜测。
仅依赖 Python 标准库，使用 SQLite 缓存，按 mtime/size 增量计算。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import hmac
import json
import os
import signal
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

VERSION = "1.0.6"
CHUNK = 1024 * 1024


def log(message: str) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S") + " " + message, flush=True)


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(CHUNK)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


class Cache:
    def __init__(self, data_dir: Path):
        self.path = data_dir / "hashes.db"
        data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS files("
            "root TEXT, rel TEXT, size INTEGER, mtime_ns INTEGER, md5 TEXT, updated INTEGER,"
            "PRIMARY KEY(root, rel))"
        )
        self._conn.execute("CREATE INDEX IF NOT EXISTS idx_root ON files(root)")
        self._conn.commit()

    def get(self, root: str, rel: str, size: int, mtime_ns: int):
        with self._lock:
            row = self._conn.execute(
                "SELECT md5 FROM files WHERE root=? AND rel=? AND size=? AND mtime_ns=?",
                (root, rel, size, mtime_ns),
            ).fetchone()
        return row[0] if row else None

    def put(self, root: str, rel: str, size: int, mtime_ns: int, md5: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO files(root,rel,size,mtime_ns,md5,updated) VALUES(?,?,?,?,?,?) "
                "ON CONFLICT(root,rel) DO UPDATE SET size=excluded.size, mtime_ns=excluded.mtime_ns,"
                " md5=excluded.md5, updated=excluded.updated",
                (root, rel, size, mtime_ns, md5, int(time.time())),
            )
            self._conn.commit()

    def list_root(self, root: str):
        with self._lock:
            return self._conn.execute(
                "SELECT rel,size,mtime_ns,md5,updated FROM files WHERE root=? ORDER BY rel", (root,)
            ).fetchall()

    def prune(self, root: str, seen: set) -> int:
        removed = 0
        with self._lock:
            rows = self._conn.execute("SELECT rel FROM files WHERE root=?", (root,)).fetchall()
            for (rel,) in rows:
                if rel not in seen:
                    self._conn.execute("DELETE FROM files WHERE root=? AND rel=?", (root, rel))
                    removed += 1
            self._conn.commit()
        return removed

    def stats(self) -> dict:
        with self._lock:
            c = self._conn.execute("SELECT COUNT(*), COALESCE(SUM(size),0) FROM files").fetchone()
        return {"files": c[0], "bytes": c[1]}


class Scanner(threading.Thread):
    """后台扫描授权目录，增量计算 MD5。"""

    def __init__(self, cache: Cache, roots, interval: int, throttle: float):
        super().__init__(name="scanner", daemon=True)
        self.cache = cache
        self.roots = roots
        self.interval = max(30, int(interval))
        self.throttle = max(0.0, float(throttle))
        self.state = {
            root: {"scanning": False, "done": 0, "total": 0, "last_scan": 0, "error": "", "files": 0}
            for root in roots
        }
        self._stop = threading.Event()
        self._rescan = threading.Event()

    def trigger(self) -> None:
        self._rescan.set()

    def stop(self) -> None:
        self._stop.set()

    def run(self) -> None:
        """不常驻扫描：仅在收到客户端 rescan 请求时扫描一次，避免唤醒硬盘。"""
        while not self._stop.is_set():
            if not self._rescan.wait(timeout=1.0):
                continue
            self._rescan.clear()
            for root in self.roots:
                if self._stop.is_set():
                    break
                self.scan(root)

    def scan(self, root: str) -> None:
        base = Path(root)
        state = self.state.setdefault(
            root, {"scanning": False, "done": 0, "total": 0, "last_scan": 0, "error": "", "files": 0}
        )
        if not base.is_dir():
            state.update({"error": "目录不存在或无权访问", "scanning": False})
            return
        state.update({"scanning": True, "done": 0, "total": 0, "error": ""})
        seen = set()
        count = 0
        try:
            for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
                dirnames.sort()
                for name in sorted(filenames):
                    if self._stop.is_set():
                        return
                    path = Path(dirpath) / name
                    rel = path.relative_to(base).as_posix()
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    if not path.is_file():
                        continue
                    seen.add(rel)
                    count += 1
                    state["total"] = count
                    cached = self.cache.get(root, rel, stat.st_size, stat.st_mtime_ns)
                    if cached:
                        state["done"] = count
                        continue
                    try:
                        digest = md5_file(path)
                        self.cache.put(root, rel, stat.st_size, stat.st_mtime_ns, digest)
                    except OSError as exc:
                        log("hash failed %s: %s" % (path, exc))
                    state["done"] = count
                    if self.throttle:
                        time.sleep(self.throttle)
            removed = self.cache.prune(root, seen)
            state.update({"scanning": False, "last_scan": int(time.time()), "files": count})
            log("scan done root=%s files=%d removed=%d" % (root, count, removed))
        except Exception as exc:  # noqa: BLE001
            state.update({"scanning": False, "error": str(exc)})
            log("scan error root=%s: %s" % (root, exc))


class Handler(BaseHTTPRequestHandler):
    server_version = "syncchecksum/" + VERSION

    def log_message(self, fmt, *args) -> None:  # 精简访问日志
        return

    def _json(self, status: int, payload: dict, compress: bool = True) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if compress and len(body) > 65536 and "gzip" in (self.headers.get("Accept-Encoding") or ""):
            body = gzip.compress(body, 5)
            headers["Content-Encoding"] = "gzip"
        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth(self) -> bool:
        token = self.server.token
        supplied = self.headers.get("X-Auth-Token") or ""
        if not supplied:
            auth = self.headers.get("Authorization") or ""
            if auth.lower().startswith("bearer "):
                supplied = auth[7:].strip()
        if token and supplied and hmac.compare_digest(supplied, token):
            return True
        self._json(401, {"error": "invalid token"}, compress=False)
        return False

    def _allowed(self, root: str) -> bool:
        try:
            candidate = Path(root).resolve()
        except OSError:
            return False
        for allowed in self.server.roots:
            try:
                base = Path(allowed).resolve()
            except OSError:
                continue
            if candidate == base:
                return True
            try:
                candidate.relative_to(base)
                return True
            except ValueError:
                continue
        return False

    def do_GET(self) -> None:  # noqa: N802
        if not self._auth():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/v1/ping":
            self._json(200, {
                "app": "syncchecksum",
                "version": VERSION,
                "roots": self.server.roots,
                "scan": self.server.scanner.state,
                "cache": self.server.cache.stats(),
                "now": int(time.time()),
            }, compress=False)
            return
        if parsed.path == "/v1/manifest":
            root = (parse_qs(parsed.query).get("root") or [""])[0]
            if not root or not self._allowed(root):
                self._json(403, {"error": "root not authorized", "root": root}, compress=False)
                return
            root = str(Path(root).resolve())
            rows = self.server.cache.list_root(root)
            files = [
                {"p": rel, "s": size, "m": mtime_ns, "md5": md5}
                for (rel, size, mtime_ns, md5, _updated) in rows
            ]
            self._json(200, {
                "root": root,
                "version": VERSION,
                "generated_at": int(time.time()),
                "scan": self.server.scanner.state.get(root, {}),
                "files": files,
            })
            return
        self._json(404, {"error": "not found"}, compress=False)

    def do_POST(self) -> None:  # noqa: N802
        if not self._auth():
            return
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1024 * 1024:
            self._json(413, {"error": "body too large"}, compress=False)
            return
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json(400, {"error": "invalid json"}, compress=False)
            return
        if parsed.path == "/v1/rescan":
            self.server.scanner.trigger()
            self._json(200, {"ok": True}, compress=False)
            return
        self._json(404, {"error": "not found"}, compress=False)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--data", required=True)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--roots", default="")
    parser.add_argument("--interval", type=int, default=600)
    parser.add_argument("--throttle", type=float, default=0.0)
    args = parser.parse_args()

    config_path = Path(args.config)
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log("cannot read config: %s" % exc)
        return 1
    token = str(config.get("token") or "").strip()
    if len(token) < 8:
        log("token missing or too short")
        return 1
    try:
        configured_port = int(config.get("port") or 0)
    except (TypeError, ValueError):
        configured_port = 0
    port = int(args.port or configured_port or 5123)
    if not (1024 <= port <= 65535):
        log("invalid port: %s (expected 1024-65535)" % port)
        return 1
    roots = [p for p in str(args.roots or "").split(":") if p]
    if not roots:
        roots = [str(p) for p in (config.get("roots") or []) if p]
    roots = [str(Path(p).resolve()) for p in roots if Path(p).exists()]
    if not roots:
        log("no authorized roots; grant a directory in app settings")
    for root in roots:
        log("authorized root: %s" % root)

    cache = Cache(Path(args.data))
    scanner = Scanner(cache, roots, args.interval, args.throttle)
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    server.daemon_threads = True
    server.token = token
    server.roots = roots
    server.cache = cache
    server.scanner = scanner
    scanner.start()

    def stop(_signum, _frame):
        log("signal received, stopping")
        scanner.stop()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log("listening on 0.0.0.0:%d, roots=%s" % (port, roots))
    try:
        server.serve_forever()
    finally:
        scanner.stop()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
