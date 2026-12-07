"""测试用的迷你 WebDAV 服务器（模拟飞牛 fnOS 的 WebDAV 行为）。

支持 OPTIONS / PROPFIND / GET / HEAD / PUT / DELETE / MKCOL / MOVE / COPY，
Basic 认证、ETag、Last-Modified、错误注入，足以覆盖同步引擎的全部路径。
"""

from __future__ import annotations

import email.utils
import hashlib
import os
import shutil
import socketserver
import threading
import uuid
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Dict, Optional, Tuple
from urllib.parse import quote, unquote, urlparse
from xml.sax.saxutils import escape


class MockDAVServer:
    def __init__(self, root: Path, username: str = "", password: str = "", prefix: str = ""):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.username = username
        self.password = password
        self.prefix = prefix.rstrip("/")
        self.requests: list = []
        self.fail_once: Dict[Tuple[str, str], int] = {}
        self.lock = threading.RLock()
        self._httpd = None
        self._thread = None
        self.port = 0

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> "MockDAVServer":
        owner = self

        class Handler(_Handler):
            server_owner = owner

        self._httpd = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        self.port = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="mock-dav", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None

    def __enter__(self) -> "MockDAVServer":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    @property
    def url(self) -> str:
        return "http://127.0.0.1:%d%s" % (self.port, self.prefix)

    # ------------------------------------------------------------------ 路径映射
    def local(self, url_path: str) -> Path:
        raw = unquote(urlparse(url_path).path, encoding="utf-8", errors="replace")
        if self.prefix and raw.startswith(self.prefix):
            raw = raw[len(self.prefix) :]
        raw = "/" + raw.lstrip("/")
        if ".." in raw.split("/"):
            raise ValueError("path traversal")
        target = (self.root / raw.lstrip("/")).resolve()
        if not str(target).startswith(str(self.root.resolve())):
            raise ValueError("path traversal")
        return target

    def etag(self, path: Path) -> str:
        try:
            stat = path.stat()
        except OSError:
            return ""
        if path.is_dir():
            return '"d-%d-%d"' % (int(stat.st_mtime), stat.st_size)
        digest = hashlib.md5()
        with open(str(path), "rb") as fh:
            while True:
                block = fh.read(1024 * 1024)
                if not block:
                    break
                digest.update(block)
        return '"%s"' % digest.hexdigest()


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MockFNOS/1.0"
    server_owner: MockDAVServer

    # ------------------------------------------------------------------ 工具
    @property
    def owner(self) -> MockDAVServer:
        return self.server_owner

    def log_message(self, fmt: str, *args) -> None:  # 静默
        return

    def _record(self, method: str, path: str, status: int) -> None:
        with self.owner.lock:
            self.owner.requests.append((method, path, status))

    def _check_auth(self) -> bool:
        if not self.owner.username:
            return True
        header = self.headers.get("Authorization", "")
        if header.startswith("Basic "):
            import base64

            try:
                raw = base64.b64decode(header[6:]).decode("utf-8")
            except Exception:
                raw = ""
            if raw == "%s:%s" % (self.owner.username, self.owner.password):
                return True
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="fnOS"')
        self.send_header("Content-Length", "0")
        self.end_headers()
        self._record(self.command, self.path, 401)
        return False

    def _fail_if_needed(self) -> bool:
        key = (self.command, unquote(urlparse(self.path).path))
        status = self.owner.fail_once.pop(key, None)
        if status:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()
            self._record(self.command, self.path, status)
            return True
        return False

    def _send(self, status: int, body: bytes = b"", headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)
        self._record(self.command, self.path, status)

    def _href(self, path: Path) -> str:
        rel = path.relative_to(self.owner.root.resolve())
        raw = "/" + str(rel).replace(os.sep, "/")
        if raw == "/.":
            raw = "/"
        if not raw.startswith("/"):
            raw = "/" + raw
        href = self.owner.prefix + quote(raw, safe="/")
        if path.is_dir() and not href.endswith("/"):
            href += "/"
        return href

    def _prop_xml(self, path: Path) -> str:
        is_dir = path.is_dir()
        try:
            stat = path.stat()
        except OSError:
            return ""
        modified = email.utils.formatdate(stat.st_mtime, usegmt=True)
        size = 0 if is_dir else stat.st_size
        rtype = "<d:collection/>" if is_dir else ""
        return (
            "<d:response>"
            "<d:href>%s</d:href>"
            "<d:propstat><d:prop>"
            "<d:displayname>%s</d:displayname>"
            "<d:resourcetype>%s</d:resourcetype>"
            "<d:getcontentlength>%d</d:getcontentlength>"
            "<d:getlastmodified>%s</d:getlastmodified>"
            "<d:getetag>%s</d:getetag>"
            "<d:getcontenttype>%s</d:getcontenttype>"
            "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
            "</d:response>"
            % (
                escape(self._href(path)),
                escape(path.name or "/"),
                rtype,
                size,
                modified,
                escape(self.owner.etag(path)),
                "httpd/unix-directory" if is_dir else "application/octet-stream",
            )
        )

    # ------------------------------------------------------------------ 方法
    def do_OPTIONS(self) -> None:
        if not self._check_auth():
            return
        self._send(
            200,
            headers={
                "DAV": "1,2,3",
                "Allow": "OPTIONS,GET,HEAD,PUT,DELETE,PROPFIND,MKCOL,MOVE,COPY",
                "MS-Author-Via": "DAV",
            },
        )

    def do_PROPFIND(self) -> None:
        if not self._check_auth():
            return
        if self._fail_if_needed():
            return
        try:
            target = self.owner.local(self.path)
        except ValueError:
            self._send(400)
            return
        if not target.exists():
            self._send(404)
            return
        depth = (self.headers.get("Depth") or "1").strip().lower()
        if depth == "infinity":
            self._send(403)
            return
        items = [target]
        if depth != "0" and target.is_dir():
            try:
                items.extend(sorted(target.iterdir(), key=lambda p: p.name))
            except OSError:
                pass
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<d:multistatus xmlns:d="DAV:">%s</d:multistatus>'
            % "".join(self._prop_xml(item) for item in items)
        ).encode("utf-8")
        self._send(207, body, {"Content-Type": 'application/xml; charset="utf-8"'})

    def _file_headers(self, path: Path) -> Dict[str, str]:
        stat = path.stat()
        return {
            "Content-Type": "application/octet-stream",
            "Last-Modified": email.utils.formatdate(stat.st_mtime, usegmt=True),
            "ETag": self.owner.etag(path),
        }

    def do_GET(self) -> None:
        if not self._check_auth():
            return
        if self._fail_if_needed():
            return
        try:
            target = self.owner.local(self.path)
        except ValueError:
            self._send(400)
            return
        if not target.exists() or target.is_dir():
            self._send(404)
            return
        data = target.read_bytes()
        self.send_response(200)
        for key, value in self._file_headers(target).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        self._record("GET", self.path, 200)

    def do_HEAD(self) -> None:
        if not self._check_auth():
            return
        try:
            target = self.owner.local(self.path)
        except ValueError:
            self._send(400)
            return
        if not target.exists():
            self._send(404)
            return
        headers = self._file_headers(target) if target.is_file() else {}
        self._send(200, b"", headers)

    def do_PUT(self) -> None:
        if not self._check_auth():
            return
        if self._fail_if_needed():
            return
        try:
            target = self.owner.local(self.path)
        except ValueError:
            self._send(400)
            return
        if not target.parent.exists():
            self._send(409)
            return
        length = int(self.headers.get("Content-Length") or 0)
        existed = target.exists()
        temp = target.parent / (".put-%s" % uuid.uuid4().hex[:8])
        remaining = length
        try:
            with open(str(temp), "wb") as fh:
                while remaining > 0:
                    block = self.rfile.read(min(262144, remaining))
                    if not block:
                        break
                    fh.write(block)
                    remaining -= len(block)
            os.replace(str(temp), str(target))
        finally:
            if temp.exists():
                try:
                    temp.unlink()
                except OSError:
                    pass
        self._send(204 if existed else 201, b"", {"ETag": self.owner.etag(target)})

    def do_DELETE(self) -> None:
        if not self._check_auth():
            return
        if self._fail_if_needed():
            return
        try:
            target = self.owner.local(self.path)
        except ValueError:
            self._send(400)
            return
        if not target.exists():
            self._send(404)
            return
        if target.is_dir():
            shutil.rmtree(str(target), ignore_errors=True)
        else:
            target.unlink()
        self._send(204)

    def do_MKCOL(self) -> None:
        if not self._check_auth():
            return
        if self._fail_if_needed():
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        try:
            target = self.owner.local(self.path)
        except ValueError:
            self._send(400)
            return
        if target.exists():
            self._send(405)
            return
        if not target.parent.exists():
            self._send(409)
            return
        target.mkdir()
        self._send(201)

    def do_MOVE(self) -> None:
        if not self._check_auth():
            return
        destination = self.headers.get("Destination", "")
        overwrite = (self.headers.get("Overwrite") or "T").upper() == "T"
        try:
            source = self.owner.local(self.path)
            target = self.owner.local(destination)
        except ValueError:
            self._send(400)
            return
        if not source.exists():
            self._send(404)
            return
        if target.exists():
            if not overwrite:
                self._send(412)
                return
            if target.is_dir():
                shutil.rmtree(str(target), ignore_errors=True)
            else:
                target.unlink()
        source.rename(target)
        self._send(201)

    def do_COPY(self) -> None:
        if not self._check_auth():
            return
        try:
            source = self.owner.local(self.path)
            target = self.owner.local(self.headers.get("Destination", ""))
        except ValueError:
            self._send(400)
            return
        if not source.exists():
            self._send(404)
            return
        if source.is_dir():
            shutil.copytree(str(source), str(target), dirs_exist_ok=True)
        else:
            shutil.copy2(str(source), str(target))
        self._send(201)
