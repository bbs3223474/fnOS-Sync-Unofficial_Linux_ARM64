"""精简但完整的 WebDAV 客户端。

飞牛 fnOS 在「设置 → 文件共享协议 → WebDAV」中提供标准 WebDAV 服务
（默认 HTTP 5005 / HTTPS 5006），本客户端即通过该协议与 NAS 通信，
因此 **不需要在 NAS 端安装任何额外组件**。

实现特点：
- 仅依赖标准库 ``http.client`` / ``xml.etree``；
- 支持 Basic 与 Digest 认证、TLS 自签证书、连接复用；
- PUT 采用「临时文件 + MOVE」两阶段提交，避免他人看到半截文件；
- GET 流式写入本地临时文件后原子替换，中断不会破坏原文件；
- PUT/GET 均支持限速、进度回调与取消。
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import os
import platform
import re
import ssl
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote, unquote, urlparse

from . import util

DAV_NS = "DAV:"
PROPFIND_BODY = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<d:propfind xmlns:d="DAV:">\n'
    "  <d:prop>\n"
    "    <d:displayname/>\n"
    "    <d:resourcetype/>\n"
    "    <d:getcontentlength/>\n"
    "    <d:getlastmodified/>\n"
    "    <d:getetag/>\n"
    "    <d:getcontenttype/>\n"
    "  </d:prop>\n"
    "</d:propfind>"
).encode("utf-8")

QUOTA_PROPFIND_BODY = (
    '<?xml version="1.0" encoding="utf-8"?>\n'
    '<d:propfind xmlns:d="DAV:">\n'
    "  <d:prop>\n"
    "    <d:quota-available-bytes/>\n"
    "    <d:quota-used-bytes/>\n"
    "  </d:prop>\n"
    "</d:propfind>"
).encode("utf-8")

_STATUS_RE = re.compile(r"HTTP/\d\.\d\s+(\d{3})")


class WebDAVError(Exception):
    """统一的 WebDAV 异常，``kind`` 便于界面给出可操作提示。"""

    KINDS = {
        400: "bad-request",
        401: "auth",
        403: "forbidden",
        404: "notfound",
        405: "not-allowed",
        409: "conflict",
        412: "precondition",
        423: "locked",
        424: "failed-dependency",
        507: "quota",
    }

    def __init__(self, message: str, status: int = 0, path: str = "", body: str = "", kind: str = ""):
        super().__init__(message)
        self.message = message
        self.status = status
        self.path = path
        self.body = body or ""
        self.kind = kind or self.KINDS.get(status, "http" if status else "network")

    def __str__(self) -> str:  # pragma: no cover - 仅展示
        if self.status:
            return "%s（HTTP %d，%s）" % (self.message, self.status, self.path)
        return self.message

    @property
    def retryable(self) -> bool:
        return self.status in (0, 408, 429, 500, 502, 503, 504)


@dataclass
class Resource:
    path: str
    is_dir: bool = False
    size: int = 0
    mtime: float = 0.0
    etag: str = ""
    content_type: str = ""
    display_name: str = ""

    @property
    def name(self) -> str:
        return self.display_name or self.path.rstrip("/").rsplit("/", 1)[-1]


@dataclass
class TransferStats:
    bytes: int = 0
    elapsed: float = 0.0

    @property
    def speed(self) -> float:
        return self.bytes / self.elapsed if self.elapsed > 0 else 0.0


ProgressFn = Callable[[int, int], None]


class _ReaderWithProgress:
    """包装文件对象，边读边限速、汇报进度。"""

    def __init__(
        self,
        handle,
        total: int,
        bucket: Optional[util.TokenBucket] = None,
        progress: Optional[ProgressFn] = None,
        cancel: Optional[threading.Event] = None,
        chunk: int = 256 * 1024,
    ):
        self._handle = handle
        self._total = int(total or 0)
        self._bucket = bucket
        self._progress = progress
        self._cancel = cancel
        self._chunk = chunk
        self.done = 0

    def read(self, size: int = -1) -> bytes:
        if self._cancel is not None and self._cancel.is_set():
            raise InterruptedError("传输已取消")
        if size is None or size < 0:
            size = self._chunk
        block = self._handle.read(size)
        if block:
            if self._bucket is not None and self._bucket.enabled:
                self._bucket.acquire(len(block))
            self.done += len(block)
            if self._progress is not None:
                try:
                    self._progress(self.done, self._total)
                except Exception:  # 进度回调不应影响传输
                    pass
        return block


class _WriterWithProgress:
    """下载侧的写包装：限速、进度、取消。"""

    def __init__(
        self,
        handle,
        total: int,
        bucket: Optional[util.TokenBucket] = None,
        progress: Optional[ProgressFn] = None,
        cancel: Optional[threading.Event] = None,
    ):
        self._handle = handle
        self._total = int(total or 0)
        self._bucket = bucket
        self._progress = progress
        self._cancel = cancel
        self.done = 0

    def write(self, block: bytes) -> int:
        if self._cancel is not None and self._cancel.is_set():
            raise InterruptedError("传输已取消")
        if self._bucket is not None and self._bucket.enabled:
            self._bucket.acquire(len(block))
        written = self._handle.write(block)
        self.done += len(block)
        if self._progress is not None:
            try:
                self._progress(self.done, self._total)
            except Exception:
                pass
        return written


class WebDAVClient:
    """面向 fnOS WebDAV 的同步客户端。"""

    def __init__(
        self,
        url: str,
        username: str = "",
        password: str = "",
        *,
        verify_tls: bool = True,
        timeout: int = 30,
        root: str = "/",
        user_agent: str = util.USER_AGENT,
    ):
        url = (url or "").strip().rstrip("/")
        if not url:
            raise WebDAVError("未配置 NAS 地址")
        if "://" not in url:
            url = "http://" + url
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise WebDAVError("仅支持 http:// 或 https:// 地址")
        if not parsed.hostname:
            raise WebDAVError("NAS 地址缺少主机名")
        self.original_url = url
        self.scheme = parsed.scheme
        self.host = parsed.hostname
        self.port = parsed.port or (443 if parsed.scheme == "https" else 80)
        self.base_path = parsed.path.rstrip("/")
        self.username = username or ""
        self.password = password or ""
        self.verify_tls = bool(verify_tls)
        self.timeout = max(5, int(timeout or 30))
        self.root = util.normalize_remote(root or "/")
        self.user_agent = user_agent
        self._ssl_context: Optional[ssl.SSLContext] = None
        self._local = threading.local()
        self._digest_state: Dict[str, str] = {}
        self._digest_tried = False
        self._dirs_ready: set = set()
        self._dirs_lock = threading.Lock()

    # ---------------------------------------------------------------- 基础
    def __repr__(self) -> str:  # pragma: no cover
        return "WebDAVClient(%s)" % self.original_url

    def _context(self) -> ssl.SSLContext:
        if self._ssl_context is None:
            if self.verify_tls:
                self._ssl_context = ssl.create_default_context()
            else:
                self._ssl_context = ssl._create_unverified_context()
        return self._ssl_context

    def _get_conn(self) -> http.client.HTTPConnection:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            return conn
        if self.scheme == "https":
            conn = http.client.HTTPSConnection(
                self.host, self.port, timeout=self.timeout, context=self._context()
            )
        else:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=self.timeout)
        self._local.conn = conn
        return conn

    def _drop_conn(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        self._local.conn = None

    def _target(self, path: str) -> str:
        path = util.normalize_remote(path)
        encoded = "/".join(quote(segment, safe="~!$&'()*+,;=:@-._") for segment in path.split("/"))
        base = "/".join(quote(seg, safe="~!$&'()*+,;=:@-._") for seg in self.base_path.split("/"))
        target = base + encoded
        return target or "/"

    def _href_to_path(self, href: str) -> str:
        href = (href or "").strip()
        if href.startswith("http://") or href.startswith("https://"):
            parsed = urlparse(href)
            raw = parsed.path
        else:
            raw = href
        raw = unquote(raw, encoding="utf-8", errors="replace")
        if self.base_path and raw.startswith(self.base_path):
            raw = raw[len(self.base_path) :]
        raw = re.sub(r"/{2,}", "/", "/" + raw.lstrip("/"))
        if len(raw) > 1 and raw.endswith("/"):
            raw = raw.rstrip("/")
        return raw or "/"

    def _auth_header(self, method: str, target: str) -> Dict[str, str]:
        if self._digest_state:
            return {"Authorization": self._digest(method, target)}
        if self.username:
            token = base64.b64encode(("%s:%s" % (self.username, self.password)).encode("utf-8")).decode("ascii")
            return {"Authorization": "Basic " + token}
        return {}

    def _digest(self, method: str, target: str) -> str:
        st = self._digest_state
        realm = st.get("realm", "")
        nonce = st.get("nonce", "")
        algorithm = st.get("algorithm", "MD5")
        qop = st.get("qop", "")
        opaque = st.get("opaque", "")

        def md5(text: str) -> str:
            return hashlib.md5(text.encode("utf-8")).hexdigest()

        ha1 = md5("%s:%s:%s" % (self.username, realm, self.password))
        if algorithm.upper() == "MD5-SESS":
            ha1 = md5("%s:%s:%s" % (ha1, nonce, "00000001"))
        ha2 = md5("%s:%s" % (method, target))
        if qop:
            response = md5("%s:%s:%s:%s:%s:%s" % (ha1, nonce, "00000001", "0a4f113b", "auth", ha2))
        else:
            response = md5("%s:%s:%s" % (ha1, nonce, ha2))
        parts = [
            'username="%s"' % self.username,
            'realm="%s"' % realm,
            'nonce="%s"' % nonce,
            'uri="%s"' % target,
            'response="%s"' % response,
            "algorithm=%s" % algorithm,
        ]
        if qop:
            parts.extend(["qop=auth", "nc=00000001", 'cnonce="0a4f113b"'])
        if opaque:
            parts.append('opaque="%s"' % opaque)
        return "Digest " + ", ".join(parts)

    def _parse_digest_challenge(self, header: str) -> None:
        if not header or not header.lower().startswith("digest "):
            return
        body = header[len("Digest ") :]
        for key, value in re.findall(r'(\w+)=("([^"]*)"|[^,]*)', body):
            name = key.lower()
            raw = value.strip()
            if raw.startswith('"') and raw.endswith('"'):
                raw = raw[1:-1]
            self._digest_state[name] = raw

    # ---------------------------------------------------------------- 请求
    def request(
        self,
        method: str,
        path: str,
        *,
        body: Optional[bytes] = None,
        stream_from=None,
        length: Optional[int] = None,
        headers: Optional[Dict[str, str]] = None,
        ok: Iterable[int] = (200, 201, 204, 207),
        stream_to=None,
        allow_status: Iterable[int] = (),
        retry: bool = True,
    ) -> Tuple[int, Dict[str, str], bytes]:
        target = self._target(path)
        # 上传流一旦开始发送就无法安全重放，重试交给上层（重新打开文件）
        attempts = 2 if (retry and stream_from is None) else 1
        host_header = ("[%s]" % self.host) if ":" in self.host else self.host
        if self.port not in (80, 443):
            host_header = "%s:%d" % (host_header, self.port)
        last_error: Optional[Exception] = None
        for attempt in range(attempts):
            conn = self._get_conn()
            request_headers = {
                "Host": host_header,
                "User-Agent": self.user_agent,
                "Accept": "*/*",
                "Connection": "keep-alive",
            }
            request_headers.update(self._auth_header(method, target))
            if headers:
                request_headers.update(headers)
            payload = body
            if stream_from is not None:
                if length is None:
                    raise WebDAVError("上传时缺少 Content-Length")
                request_headers["Content-Length"] = str(int(length))
                payload = stream_from
            elif body is not None:
                request_headers["Content-Length"] = str(len(body))
            try:
                conn.request(method, target, body=payload, headers=request_headers)
                response = conn.getresponse()
                status = response.status
                response_headers = {k.lower(): v for k, v in response.getheaders()}
                if stream_to is not None and status in tuple(ok) + tuple(allow_status):
                    while True:
                        block = response.read(256 * 1024)
                        if not block:
                            break
                        stream_to.write(block)
                    data = b""
                else:
                    data = response.read()
                if status == 401 and not self._digest_state and self.username:
                    self._parse_digest_challenge(response_headers.get("www-authenticate", ""))
                    if self._digest_state and not self._digest_tried:
                        self._digest_tried = True
                        self._drop_conn()
                        continue
                if status not in tuple(ok) and status not in tuple(allow_status):
                    message = self._extract_error(data, status)
                    raise WebDAVError(message, status=status, path=path, body=data[:2048].decode("utf-8", "replace"))
                return status, response_headers, data
            except WebDAVError:
                raise
            except InterruptedError:
                self._drop_conn()
                raise
            except (http.client.HTTPException, OSError) as exc:
                last_error = exc
                self._drop_conn()
                if attempt + 1 < attempts:
                    time.sleep(0.5)
                    continue
                raise WebDAVError("无法连接 NAS：%s" % exc, status=0, path=path, kind="network")
        raise WebDAVError("请求失败：%s" % last_error, status=0, path=path, kind="network")

    @staticmethod
    def _extract_error(data: bytes, status: int) -> str:
        text = (data or b"")[:2048].decode("utf-8", "replace")
        match = re.search(r"<[^>]*message[^>]*>([^<]+)<", text, re.IGNORECASE)
        if match:
            return match.group(1).strip()
        mapping = {
            401: "认证失败，请检查用户名与密码",
            403: "没有权限访问该路径",
            404: "路径不存在",
            405: "服务器不允许该操作",
            409: "父目录不存在",
            423: "文件被锁定",
            507: "NAS 存储空间不足",
        }
        return mapping.get(status, "服务器返回错误")

    # ---------------------------------------------------------------- 属性
    @staticmethod
    def _parse_propfind(data: bytes, base_path_getter) -> List[Resource]:
        resources: List[Resource] = []
        if not data:
            return resources
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise WebDAVError("服务器返回的 XML 无法解析：%s" % exc, kind="protocol")
        for node in root.findall("{%s}response" % DAV_NS):
            href_node = node.find("{%s}href" % DAV_NS)
            if href_node is None or not href_node.text:
                continue
            path = base_path_getter(href_node.text)
            props: Dict[str, str] = {}
            is_dir = False
            for propstat in node.findall("{%s}propstat" % DAV_NS):
                status_node = propstat.find("{%s}status" % DAV_NS)
                status_text = (status_node.text if status_node is not None else "") or ""
                match = _STATUS_RE.search(status_text)
                if match and match.group(1) != "200":
                    continue
                prop = propstat.find("{%s}prop" % DAV_NS)
                if prop is None:
                    continue
                for child in prop:
                    name = child.tag.split("}")[-1].lower()
                    if name == "resourcetype":
                        is_dir = child.find("{%s}collection" % DAV_NS) is not None
                        continue
                    props[name] = (child.text or "").strip()
            mtime = 0.0
            if props.get("getlastmodified"):
                try:
                    mtime = parsedate_to_datetime(props["getlastmodified"]).timestamp()
                except (TypeError, ValueError, IndexError):
                    mtime = 0.0
            try:
                size = int(props.get("getcontentlength") or 0)
            except ValueError:
                size = 0
            resources.append(
                Resource(
                    path=path,
                    is_dir=is_dir,
                    size=0 if is_dir else size,
                    mtime=mtime,
                    etag=(props.get("getetag") or "").strip('"'),
                    content_type=props.get("getcontenttype", ""),
                    display_name=props.get("displayname", ""),
                )
            )
        return resources

    def stat(self, path: str) -> Optional[Resource]:
        status, _, data = self.request(
            "PROPFIND",
            path,
            body=PROPFIND_BODY,
            headers={"Depth": "0", "Content-Type": 'application/xml; charset="utf-8"'},
            ok=(207,),
            allow_status=(404,),
        )
        if status == 404:
            return None
        resources = self._parse_propfind(data, self._href_to_path)
        for item in resources:
            if item.path.rstrip("/") == util.normalize_remote(path).rstrip("/"):
                return item
        return resources[0] if resources else None

    def exists(self, path: str) -> bool:
        return self.stat(path) is not None

    def list_dir(self, path: str) -> List[Resource]:
        status, _, data = self.request(
            "PROPFIND",
            path,
            body=PROPFIND_BODY,
            headers={"Depth": "1", "Content-Type": 'application/xml; charset="utf-8"'},
            ok=(207,),
            allow_status=(404,),
        )
        if status == 404:
            raise WebDAVError("路径不存在", status=404, path=path)
        self_path = util.normalize_remote(path).rstrip("/") or "/"
        result = []
        for item in self._parse_propfind(data, self._href_to_path):
            if (item.path.rstrip("/") or "/") == self_path:
                continue
            result.append(item)
        return result

    def walk(self, path: str) -> List[Resource]:
        """递归列出目录下的全部条目（深度优先，逐层 PROPFIND）。"""
        collected: List[Resource] = []
        queue = [util.normalize_remote(path)]
        guard = 0
        while queue:
            current = queue.pop(0)
            guard += 1
            if guard > 200000:
                raise WebDAVError("远程目录层级过深，已中止", kind="protocol")
            try:
                children = self.list_dir(current)
            except WebDAVError as exc:
                if exc.status == 404:
                    continue
                raise
            for item in children:
                collected.append(item)
                if item.is_dir:
                    queue.append(item.path)
        return collected

    # ---------------------------------------------------------------- 修改
    def mkcol(self, path: str) -> None:
        self.request("MKCOL", path, ok=(201, 200), allow_status=(405,))

    def makedirs(self, path: str) -> None:
        path = util.normalize_remote(path)
        if path == "/":
            return
        with self._dirs_lock:
            if path in self._dirs_ready:
                return
        segments = [seg for seg in path.split("/") if seg]
        current = ""
        for segment in segments:
            current += "/" + segment
            try:
                self.mkcol(current)
            except WebDAVError as exc:
                if exc.status in (405, 301):
                    continue
                raise
            with self._dirs_lock:
                self._dirs_ready.add(current)
        with self._dirs_lock:
            self._dirs_ready.add(path)

    def delete(self, path: str) -> None:
        self.request("DELETE", path, ok=(200, 204), allow_status=(404,))

    def move(self, src: str, dst: str, overwrite: bool = True) -> None:
        self.request(
            "MOVE",
            src,
            headers={"Destination": self._absolute_url(dst), "Overwrite": "T" if overwrite else "F"},
            ok=(201, 204, 200),
        )

    def _absolute_url(self, path: str) -> str:
        host = ("[%s]" % self.host) if ":" in self.host else self.host
        port = "" if self.port in (80, 443) else ":%d" % self.port
        return "%s://%s%s%s" % (self.scheme, host, port, self._target(path))

    def copy(self, src: str, dst: str) -> None:
        self.request(
            "COPY",
            src,
            headers={"Destination": self._absolute_url(dst), "Overwrite": "T"},
            ok=(201, 204, 200),
        )

    def put_file(
        self,
        local_path: Path,
        remote_path: str,
        *,
        progress: Optional[ProgressFn] = None,
        bucket: Optional[util.TokenBucket] = None,
        cancel: Optional[threading.Event] = None,
        atomic: bool = True,
    ) -> Tuple[int, str]:
        """上传单个文件，返回 (字节数, 新 ETag)。

        atomic=True 时先写 ``.fnos-sync-tmp-*`` 再 MOVE 覆盖目标，
        保证 NAS 端任何时刻看到的都是完整文件；若服务器不支持 MOVE
        覆盖则自动退回直接 PUT。
        """
        local_path = Path(local_path)
        size = local_path.stat().st_size
        remote_path = util.normalize_remote(remote_path)
        token = uuid.uuid4().hex[:12]
        temp_remote = remote_path + util.TEMP_PREFIX + token
        etag = ""
        written = 0
        moved = False
        try:
            target_dir = util.parent_remote(remote_path)
            if target_dir not in ("/", ""):
                self.makedirs(target_dir)
            with open(str(local_path), "rb") as handle:
                reader = _ReaderWithProgress(handle, size, bucket, progress, cancel)
                status, headers, _ = self.request(
                    "PUT",
                    temp_remote if atomic else remote_path,
                    stream_from=reader,
                    length=size,
                    headers={"Content-Type": "application/octet-stream"},
                    ok=(200, 201, 204),
                )
                etag = (headers.get("etag") or "").strip('"')
                written = size
            if atomic:
                try:
                    self.move(temp_remote, remote_path, overwrite=True)
                    moved = True
                except WebDAVError as exc:
                    if exc.status in (403, 405, 409, 501):
                        # 服务器不允许 MOVE 覆盖：改为直接上传（可能短暂可见半截文件）
                        self.delete(temp_remote)
                        moved = True
                        with open(str(local_path), "rb") as handle:
                            reader = _ReaderWithProgress(handle, size, bucket, progress, cancel)
                            status, headers, _ = self.request(
                                "PUT",
                                remote_path,
                                stream_from=reader,
                                length=size,
                                headers={"Content-Type": "application/octet-stream"},
                                ok=(200, 201, 204),
                            )
                            etag = (headers.get("etag") or "").strip('"')
                    else:
                        raise
            if not etag:
                info = self.stat(remote_path)
                etag = info.etag if info else ""
            return written, etag
        finally:
            if atomic and not moved:
                try:
                    self.delete(temp_remote)
                except Exception:
                    pass

    def get_file(
        self,
        remote_path: str,
        local_path: Path,
        *,
        progress: Optional[ProgressFn] = None,
        bucket: Optional[util.TokenBucket] = None,
        cancel: Optional[threading.Event] = None,
        total_hint: int = 0,
    ) -> Tuple[int, str, float]:
        """下载文件到本地（临时文件 + 原子替换），返回 (字节数, ETag, mtime)。"""
        local_path = Path(local_path)
        util.ensure_dir(local_path.parent)
        temp_local = local_path.parent / (util.TEMP_PREFIX + uuid.uuid4().hex[:10] + "-" + local_path.name)
        try:
            with open(str(temp_local), "wb") as handle:
                writer = _WriterWithProgress(handle, total_hint, bucket, progress, cancel)
                _, headers, _ = self.request("GET", remote_path, ok=(200,), stream_to=writer)
                handle.flush()
                os.fsync(handle.fileno())
            size = int(headers.get("content-length") or 0) or temp_local.stat().st_size
            mtime = 0.0
            if headers.get("last-modified"):
                try:
                    mtime = parsedate_to_datetime(headers["last-modified"]).timestamp()
                except (TypeError, ValueError):
                    mtime = 0.0
            os.replace(str(temp_local), str(local_path))
            if mtime:
                util.set_mtime(local_path, mtime)
            etag = (headers.get("etag") or "").strip('"')
            return size, etag, mtime
        finally:
            if temp_local.exists():
                try:
                    temp_local.unlink()
                except OSError:
                    pass

    def quota(self) -> Dict[str, int]:
        try:
            status, _, data = self.request(
                "PROPFIND",
                "/",
                body=QUOTA_PROPFIND_BODY,
                headers={"Depth": "0", "Content-Type": 'application/xml; charset="utf-8"'},
                ok=(207,),
                allow_status=(404, 403),
            )
        except WebDAVError:
            return {}
        if status != 207:
            return {}
        total = available = used = 0
        try:
            root = ET.fromstring(data)
        except ET.ParseError:
            return {}
        for tag, name in (
            ("quota-available-bytes", "available"),
            ("quota-used-bytes", "used"),
        ):
            node = root.find(".//{%s}%s" % (DAV_NS, tag))
            if node is not None and (node.text or "").strip().isdigit():
                if name == "available":
                    available = int(node.text.strip())
                else:
                    used = int(node.text.strip())
        if available or used:
            total = available + used
        return {"total": total, "used": used, "available": available}

    # ---------------------------------------------------------------- 诊断
    def options(self, path: str = "/") -> Dict[str, str]:
        status, headers, _ = self.request("OPTIONS", path, ok=(200, 204), allow_status=(401, 403, 404))
        return {
            "status": str(status),
            "dav": headers.get("dav", ""),
            "server": headers.get("server", ""),
            "allow": headers.get("allow", ""),
        }

    def test(self) -> Dict[str, object]:
        started = time.time()
        info: Dict[str, object] = {
            "ok": False,
            "url": self.original_url,
            "username": self.username,
            "elapsed": 0.0,
        }
        try:
            meta = self.options()
            info.update(meta)
            root = self.stat(self.root)
            if root is None:
                info["error"] = "根路径不存在：%s" % self.root
                info["elapsed"] = round(time.time() - started, 3)
                return info
            info["root"] = root.path
            info["root_writable"] = self._probe_writable()
            info["quota"] = self.quota()
            info["ok"] = True
        except WebDAVError as exc:
            info["error"] = str(exc)
            info["status"] = exc.status
            info["kind"] = exc.kind
        info["elapsed"] = round(time.time() - started, 3)
        return info

    def _probe_writable(self) -> bool:
        probe = util.join_remote(self.root, ".fnos-sync-write-test-%s" % uuid.uuid4().hex[:8])
        try:
            self.request(
                "PUT",
                probe,
                body=b"fnos-sync",
                headers={"Content-Type": "text/plain"},
                ok=(200, 201, 204),
            )
            self.delete(probe)
            return True
        except WebDAVError:
            return False

    def close(self) -> None:
        self._drop_conn()
