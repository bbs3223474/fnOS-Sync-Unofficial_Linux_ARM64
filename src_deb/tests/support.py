"""测试公共设施：环境隔离、临时目录、模拟 NAS。"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SRC = PROJECT_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

#: 测试临时目录放在工程内，避免受系统临时目录权限/沙箱限制
TMP_ROOT = Path(os.environ.get("FNOS_TEST_TMP") or (PROJECT_ROOT / "build" / "test-tmp"))
TMP_ROOT.mkdir(parents=True, exist_ok=True)


def _make_tempdir() -> Path:
    """创建唯一临时目录。

    注意：不使用 ``tempfile.mkdtemp``——它在 Windows 上以 0o700 模式建目录，
    会触发某些安全代理的限制导致子目录无法创建；这里用默认模式建目录。
    """
    for _ in range(200):
        candidate = TMP_ROOT / ("fnos-sync-test-" + uuid.uuid4().hex[:10])
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            continue
    raise RuntimeError("无法创建测试临时目录")


from fnos_sync import config as cfg  # noqa: E402
from fnos_sync.store import StateStore  # noqa: E402
from fnos_sync.engine import SyncEngine  # noqa: E402
from fnos_sync.webdav import WebDAVClient  # noqa: E402

from mock_webdav import MockDAVServer  # noqa: E402


class IsolatedEnvironment:
    """把 XDG 目录指向临时目录，避免污染真实用户环境。"""

    def __init__(self):
        self.tempdir = None
        self._saved = {}

    def __enter__(self) -> Path:
        self.tempdir = _make_tempdir()
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
            self._saved[key] = os.environ.get(key)
            os.environ[key] = str(self.tempdir / key.lower())
        for key in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME"):
            Path(os.environ[key]).mkdir(parents=True, exist_ok=True)
        return self.tempdir

    def __exit__(self, *exc) -> None:
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(str(self.tempdir), ignore_errors=True)


class SyncFixture:
    """一套完整的「本地目录 + 模拟 NAS + 配置 + 状态库」。"""

    def __init__(self, username: str = "demo", password: str = "secret"):
        self.username = username
        self.password = password
        self.env = IsolatedEnvironment()
        self.root = None
        self.local = None
        self.remote = None
        self.server = None
        self.config = None
        self.store = None

    def start(self) -> "SyncFixture":
        self.root = self.env.__enter__()
        self.local = self.root / "local"
        self.remote = self.root / "remote"
        self.local.mkdir(parents=True, exist_ok=True)
        self.remote.mkdir(parents=True, exist_ok=True)
        self.server = MockDAVServer(self.remote, self.username, self.password).start()
        self.config = cfg.AppConfig(path=self.root / "config.json")
        self.config.server.url = self.server.url
        self.config.server.username = self.username
        self.config.server.set_password(self.password)
        self.store = StateStore(self.root / "state.db")
        return self

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()
        if self.store is not None:
            self.store.close()
        if self.env is not None:
            self.env.__exit__(None, None, None)

    def __enter__(self) -> "SyncFixture":
        return self.start()

    def __exit__(self, *exc) -> None:
        self.stop()

    # ---------------------------------------------------------------- 工厂
    def make_task(self, **overrides) -> cfg.Task:
        data = {
            "name": overrides.pop("name", "测试任务"),
            "local_path": str(self.local),
            "remote_path": overrides.pop("remote_path", "/"),
            "mode": cfg.MODE_TWO_WAY,
            "conflict": cfg.CONFLICT_NEWER,
            "interval": 60,
        }
        data.update(overrides)
        task = cfg.Task.from_dict(data)
        self.config.add_task(task)
        return task

    def engine(self, **kwargs) -> SyncEngine:
        return SyncEngine(self.config, self.store, **kwargs)

    def sync(self, task: cfg.Task, **kwargs):
        dry_run = bool(kwargs.pop("dry_run", False))
        return self.engine(**kwargs).sync_task(task, dry_run=dry_run)

    def client(self) -> WebDAVClient:
        return WebDAVClient(self.server.url, self.username, self.password)

    # ---------------------------------------------------------------- 文件工具
    def write_local(self, rel: str, content: bytes | str, mtime: float | None = None) -> Path:
        path = self.local / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        path.write_bytes(data)
        if mtime:
            os.utime(str(path), (mtime, mtime))
        return path

    def write_remote(self, rel: str, content: bytes | str, mtime: float | None = None) -> Path:
        path = self.remote / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        path.write_bytes(data)
        if mtime:
            os.utime(str(path), (mtime, mtime))
        return path

    def read_local(self, rel: str) -> bytes:
        return (self.local / rel).read_bytes()

    def read_remote(self, rel: str) -> bytes:
        return (self.remote / rel).read_bytes()

    def remote_exists(self, rel: str) -> bool:
        return (self.remote / rel).exists()

    def local_exists(self, rel: str) -> bool:
        return (self.local / rel).exists()


class SyncTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = SyncFixture().start()

    def tearDown(self) -> None:
        self.fx.stop()
