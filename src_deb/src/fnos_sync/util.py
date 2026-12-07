"""通用工具：路径、日志、哈希、通配符匹配、限速与原子写入。

仅使用 Python 标准库，保证在麒麟 V10 / UOS 20 自带的 Python 3.7+ 上可直接运行，
不依赖 pip 安装的任何第三方包。
"""

from __future__ import annotations

import copy
import fnmatch
import hashlib
import logging
import logging.handlers
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

APP_ID = "fnos-sync-unofficial"
APP_NAME = "飞牛同步（非官方）"
APP_VERSION = "1.1.3"
USER_AGENT = "fnos-sync-unofficial/%s (Linux; ARM64; Kylin/UOS)" % APP_VERSION

#: 写入临时文件时使用的前缀，同步时会自动忽略
TEMP_PREFIX = ".fnos-sync-unofficial-tmp-"

#: 默认过滤规则（与官方客户端的默认排除项保持一致的思路）
DEFAULT_EXCLUDES: Tuple[str, ...] = (
    ".git/",
    ".svn/",
    ".hg/",
    ".DS_Store",
    "Thumbs.db",
    "desktop.ini",
    "@eaDir/",
    "#recycle/",
    ".Trash*/",
    ".fnos-sync-unofficial-tmp-*",
    "*.swp",
    "*.swo",
    "*~",
    "~$*",
    ".~lock.*",
)


# --------------------------------------------------------------------------
# 目录与常量
# --------------------------------------------------------------------------
def app_paths() -> Dict[str, Path]:
    """按 XDG 规范返回配置、数据、缓存、日志目录（自动创建、权限 0700）。"""
    home = Path.home()
    env = os.environ.get
    config_dir = Path(env("XDG_CONFIG_HOME") or home / ".config") / APP_ID
    data_dir = Path(env("XDG_DATA_HOME") or home / ".local" / "share") / APP_ID
    cache_dir = Path(env("XDG_CACHE_HOME") or home / ".cache") / APP_ID
    paths = {
        "config": config_dir,
        "data": data_dir,
        "cache": cache_dir,
        "log": data_dir / "logs",
        "versions": data_dir / "versions",
        "runtime": data_dir / "run",
        "tmp": cache_dir / "tmp",
    }
    for key in ("config", "data", "log", "versions", "runtime", "tmp"):
        ensure_dir(paths[key])
    return paths


def config_file() -> Path:
    return app_paths()["config"] / "config.json"


def state_file() -> Path:
    return app_paths()["data"] / "state.db"


def log_file() -> Path:
    return app_paths()["log"] / "fnos-sync-unofficial.log"


def socket_path() -> Path:
    return app_paths()["runtime"] / "daemon.sock"


def ensure_dir(path: Path, mode: int = 0o700) -> Path:
    path = Path(path)
    if not path.exists():
        path.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(path), mode)
        except OSError:
            pass
    return path


# --------------------------------------------------------------------------
# 展示与格式化
# --------------------------------------------------------------------------
def human_size(num: float) -> str:
    """把字节数格式化为易读字符串。"""
    num = float(num or 0)
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    idx = 0
    while num >= 1024 and idx < len(units) - 1:
        num /= 1024.0
        idx += 1
    if idx == 0:
        return "%d B" % int(num)
    return ("%.1f" if num < 100 else "%.0f") % num + " " + units[idx]


def human_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "%d 秒" % seconds
    if seconds < 3600:
        return "%d 分 %d 秒" % (seconds // 60, seconds % 60)
    return "%d 小时 %d 分" % (seconds // 3600, (seconds % 3600) // 60)


def format_ts(ts: Optional[float], fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    if not ts:
        return "-"
    return time.strftime(fmt, time.localtime(ts))


def now() -> float:
    return time.time()


def now_ms() -> int:
    return int(time.time() * 1000)


# --------------------------------------------------------------------------
# 哈希与文件操作
# --------------------------------------------------------------------------
def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """计算文件 SHA-256；读失败时抛出 OSError，由调用方决定是否降级。"""
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def md5_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """计算文件 MD5（与校验服务、官方客户端的 MD5 对应）。"""
    digest = hashlib.md5()
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk_size)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def atomic_write_bytes(path: Path, data: bytes, mode: int = 0o600) -> None:
    """同目录临时文件 + 原子替换，避免断电或并发写入产生半截文件。"""
    path = Path(path)
    ensure_dir(path.parent, 0o700)
    fd, tmp = tempfile.mkstemp(prefix=".%s.tmp-" % path.name, dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, str(path))
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def atomic_write_text(path: Path, text: str, mode: int = 0o600) -> None:
    atomic_write_bytes(path, text.encode("utf-8"), mode=mode)


def ensure_private_dir(path: Path) -> Path:
    return ensure_dir(path, 0o700)


def is_within(child: Path, parent: Path) -> bool:
    """判断 child 是否位于 parent 之内（含自身），避免 ../ 越界。"""
    try:
        child = Path(child).resolve()
        parent = Path(parent).resolve()
    except OSError:
        return False
    if child == parent:
        return True
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def safe_local_path(root: Path, rel: str) -> Path:
    """把同步相对路径安全地拼接到本地根目录，拒绝越界路径。"""
    rel = normalize_rel(rel)
    if rel in ("", "."):
        return Path(root)
    if rel.startswith("../") or rel == ".." or "/../" in rel:
        raise ValueError("非法的相对路径: %r" % rel)
    target = Path(root) / Path(*rel.split("/"))
    if not is_within(target, root):
        raise ValueError("路径越界: %r" % rel)
    return target


def normalize_rel(path: str) -> str:
    """统一成 POSIX 风格、无前导斜杠的相对路径。"""
    p = str(path or "").replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    p = p.strip("/")
    p = re.sub(r"/{2,}", "/", p)
    return p


def normalize_remote(path: str) -> str:
    """规整 NAS 端路径，始终以 / 开头且不以 / 结尾（根路径除外）。"""
    p = str(path or "").replace("\\", "/").strip()
    p = re.sub(r"/{2,}", "/", p)
    if not p.startswith("/"):
        p = "/" + p
    if len(p) > 1:
        p = p.rstrip("/") or "/"
    return p


def join_remote(base: str, rel: str) -> str:
    base = normalize_remote(base)
    rel = normalize_rel(rel)
    if not rel:
        return base.rstrip("/") or "/"
    return (base.rstrip("/") + "/" + rel)


def parent_remote(path: str) -> str:
    p = normalize_remote(path)
    if p == "/":
        return "/"
    return p.rsplit("/", 1)[0] or "/"


def remove_tree(path: Path) -> None:
    shutil.rmtree(str(path), ignore_errors=True)


# --------------------------------------------------------------------------
# 通配符匹配
# --------------------------------------------------------------------------
_REGEX_CACHE: Dict[str, "re.Pattern[str]"] = {}
_CACHE_LOCK = threading.Lock()


def _glob_to_regex(pattern: str) -> "re.Pattern[str]":
    cached = _REGEX_CACHE.get(pattern)
    if cached is not None:
        return cached
    p = pattern.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if p.endswith("/"):
        p = p.rstrip("/") + "/**"
    out: List[str] = []
    i = 0
    length = len(p)
    while i < length:
        ch = p[i]
        if ch == "*":
            if p[i : i + 2] == "**":
                if p[i : i + 3] == "**/":
                    out.append("(?:.*/)?")
                    i += 3
                    continue
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
            i += 1
            continue
        if ch == "?":
            out.append("[^/]")
            i += 1
            continue
        if ch == "[":
            end = p.find("]", i)
            if end == -1:
                out.append(re.escape(ch))
                i += 1
                continue
            body = p[i + 1 : end]
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append("[" + body + "]")
            i = end + 1
            continue
        out.append(re.escape(ch))
        i += 1
    compiled = re.compile("^" + "".join(out) + "$")
    with _CACHE_LOCK:
        _REGEX_CACHE[pattern] = compiled
    return compiled


def match_pattern(rel_path: str, pattern: str) -> bool:
    """匹配单个规则。

    - 不含 ``/`` 的规则（如 ``node_modules``、``*.log``）匹配任意层级的名称；
    - 含 ``/`` 的规则按完整相对路径匹配，支持 ``**`` / ``*`` / ``?`` / ``[a-z]``；
    - 以 ``/`` 结尾的规则（如 ``.git/``）表示「该目录及其全部内容」。
    """
    rel_path = normalize_rel(rel_path)
    raw = (pattern or "").strip()
    if not raw:
        return False
    raw = raw.replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    directory_rule = raw.endswith("/")
    if directory_rule:
        base = raw.rstrip("/")
        if not base:
            return False
        if "/" in base:
            if _glob_to_regex(base).match(rel_path) or _glob_to_regex(base + "/**").match(rel_path):
                return True
            return False
        return any(segment == base or fnmatch.fnmatchcase(segment, base) for segment in rel_path.split("/"))
    if "/" not in raw:
        name = rel_path.rsplit("/", 1)[-1]
        if fnmatch.fnmatchcase(name, raw):
            return True
        for segment in rel_path.split("/")[:-1]:
            if fnmatch.fnmatchcase(segment, raw):
                return True
        return False
    return bool(_glob_to_regex(raw).match(rel_path))


def match_any(rel_path: str, patterns: Iterable[str]) -> bool:
    for pattern in patterns or ():
        if match_pattern(rel_path, pattern):
            return True
    return False


# --------------------------------------------------------------------------
# 限速与流复制
# --------------------------------------------------------------------------
class TokenBucket:
    """线程安全的令牌桶，用于上下行限速（rate 为 0 表示不限速）。"""

    def __init__(self, rate_bytes_per_sec: int = 0, capacity: Optional[int] = None):
        self.rate = max(0, int(rate_bytes_per_sec or 0))
        self.capacity = int(capacity or max(self.rate, 64 * 1024))
        self._tokens = float(self.capacity)
        self._last = time.monotonic()
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.rate > 0

    def acquire(self, amount: int) -> None:
        if self.rate <= 0 or amount <= 0:
            return
        with self._lock:
            need = float(amount)
            while True:
                current = time.monotonic()
                elapsed = current - self._last
                self._last = current
                self._tokens = min(float(self.capacity), self._tokens + elapsed * self.rate)
                if self._tokens >= need:
                    self._tokens -= need
                    return
                wait = (need - self._tokens) / float(self.rate)
                time.sleep(min(max(wait, 0.001), 1.0))
                # 循环重新计算，避免 sleep 期间速率变化


ProgressFn = Callable[[int, int], None]


def copy_stream(
    src,
    dst,
    *,
    bucket: Optional[TokenBucket] = None,
    progress: Optional[ProgressFn] = None,
    cancel: Optional[threading.Event] = None,
    chunk_size: int = 256 * 1024,
    total_hint: int = 0,
) -> Tuple[int, str]:
    """在文件对象之间复制数据，返回 (字节数, SHA-256)。

    progress(done, total) 每块回调一次；cancel 被置位时抛出 InterruptedError。
    """
    digest = hashlib.sha256()
    done = 0
    total = int(total_hint or 0)
    while True:
        if cancel is not None and cancel.is_set():
            raise InterruptedError("同步已取消")
        block = src.read(chunk_size)
        if not block:
            break
        if bucket is not None and bucket.enabled:
            bucket.acquire(len(block))
        dst.write(block)
        digest.update(block)
        done += len(block)
        if progress is not None:
            progress(done, total)
    return done, digest.hexdigest()


def fsync_dir(path: Path) -> None:
    """尽力把目录项刷盘（Windows 上忽略）。"""
    if os.name == "nt":
        return
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def set_mtime(path: Path, ts: float) -> None:
    """设置文件访问/修改时间（失败时静默，例如只读介质）。"""
    if not ts:
        return
    try:
        os.utime(str(path), (ts, ts))
    except OSError:
        pass


def file_mtime_ns(path: Path) -> int:
    try:
        return int(os.stat(str(path)).st_mtime_ns)
    except OSError:
        return 0


# --------------------------------------------------------------------------
# 日志
# --------------------------------------------------------------------------
_LOG_CONFIGURED = False
_LOG_PATH: Optional[Path] = None


def setup_logging(level: str = "INFO", path: Optional[Path] = None, console: bool = False) -> logging.Logger:
    """配置滚动日志（单文件 2MB × 3 份）。

    重复调用不会叠加 handler；若目标路径变化（例如测试隔离环境），
    会关闭旧 handler 并重新指向新文件。
    """
    global _LOG_CONFIGURED, _LOG_PATH
    logger = logging.getLogger("fnos_sync")
    logger.setLevel(getattr(logging, str(level or "INFO").upper(), logging.INFO))
    target = Path(path) if path else log_file()
    if _LOG_CONFIGURED and _LOG_PATH == target:
        return logger
    for handler in list(logger.handlers):
        try:
            logger.removeHandler(handler)
            handler.close()
        except Exception:
            pass
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s [%(threadName)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    try:
        ensure_dir(target.parent)
        handler = logging.handlers.RotatingFileHandler(
            str(target), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(fmt)
        logger.addHandler(handler)
    except OSError:
        pass
    if console or os.environ.get("FNOS_SYNC_LOG_CONSOLE") == "1":
        stream = logging.StreamHandler()
        stream.setFormatter(fmt)
        logger.addHandler(stream)
    logger.propagate = False
    _LOG_CONFIGURED = True
    _LOG_PATH = target
    return logger


def get_logger(name: str = "fnos_sync") -> logging.Logger:
    return logging.getLogger(name)


def tail_log(path: Optional[Path] = None, lines: int = 100) -> List[str]:
    target = Path(path) if path else log_file()
    if not target.exists():
        return []
    lines = max(1, int(lines))
    try:
        with open(str(target), "r", encoding="utf-8", errors="replace") as fh:
            data = fh.readlines()
        return [line.rstrip("\n") for line in data[-lines:]]
    except OSError:
        return []


# --------------------------------------------------------------------------
# 并发辅助
# --------------------------------------------------------------------------
def chunked(seq: Sequence, size: int) -> Iterable[Sequence]:
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def deep_merge(base: dict, patch: dict) -> dict:
    """递归合并字典，返回新对象（用于配置升级）。"""
    result = copy.deepcopy(base)
    for key, value in (patch or {}).items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def which(cmd: str) -> Optional[str]:
    return shutil.which(cmd)


def total_size_of(paths: Iterable[Path]) -> int:
    total = 0
    for path in paths:
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return total
