"""配置模型：服务器、同步任务、通用选项。

配置文件默认位于 ``~/.config/fnos-sync/config.json``（权限 0600），
采用「宽容读取 + 版本迁移」策略：未知字段忽略，缺失字段取默认值，
升级版本时不会丢失用户既有任务。
"""

from __future__ import annotations

import copy
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import crypto, desktop, schedule as sync_schedule, util

CONFIG_VERSION = 1

MODE_TWO_WAY = "two-way"
MODE_UPLOAD = "upload"
MODE_DOWNLOAD = "download"
MODES = (MODE_TWO_WAY, MODE_UPLOAD, MODE_DOWNLOAD)
MODE_LABELS = {
    MODE_TWO_WAY: "双向同步",
    MODE_UPLOAD: "仅上传",
    MODE_DOWNLOAD: "仅下载",
}
MODE_HINTS = {
    MODE_TWO_WAY: "本地与 NAS 互为镜像，任一侧的修改、新增、删除都会同步到另一侧。",
    MODE_UPLOAD: "以本地为准，仅把本地的新增与修改上传到 NAS。",
    MODE_DOWNLOAD: "以 NAS 为准，仅把 NAS 的新增与修改下载到本地。",
}

CONFLICT_NEWER = "newer"
CONFLICT_LOCAL = "local"
CONFLICT_REMOTE = "remote"
CONFLICT_BOTH = "both"
CONFLICTS = (CONFLICT_NEWER, CONFLICT_LOCAL, CONFLICT_REMOTE, CONFLICT_BOTH)
CONFLICT_LABELS = {
    CONFLICT_NEWER: "保留较新的文件",
    CONFLICT_LOCAL: "以本地文件为准",
    CONFLICT_REMOTE: "以 NAS 文件为准",
    CONFLICT_BOTH: "两侧都保留（生成冲突副本）",
}

DEFAULT_SERVER_URL = "http://127.0.0.1:5005"


def _default_task_dict() -> Dict[str, Any]:
    return {
        "id": "",
        "name": "",
        "local_path": "",
        "remote_path": "/",
        "mode": MODE_TWO_WAY,
        "conflict": CONFLICT_NEWER,
        "delete_propagation": True,
        "excludes": [],
        "exclude_hidden": False,
        "min_size": 0,
        "max_size": 0,
        "agent_root": "",
        "schedule": sync_schedule.default_rules(),
        "interval": 60,
        "enabled": True,
        "paused": False,
        "bandwidth_kbps": 0,
        "upload_bps": 0,
        "download_bps": 0,
        "keep_versions": True,
        "created_at": 0,
        "updated_at": 0,
    }


def _default_general_dict() -> Dict[str, Any]:
    return {
        "notify": True,
        "autostart": False,
        "start_minimized": True,
        "log_level": "INFO",
        "max_versions": 5,
        "version_days": 30,
        "concurrency": 2,
        "language": "zh_CN",
        "realtime": True,
        "local_check_interval": 15,
    }


def _default_server_dict() -> Dict[str, Any]:
    return {
        "url": "",
        "username": "",
        "password": "",
        "verify_tls": True,
        "timeout": 30,
        "root": "/",
        "agent_url": "",
        "agent_token": "",
    }


@dataclass
class Task:
    id: str = ""
    name: str = ""
    local_path: str = ""
    remote_path: str = "/"
    mode: str = MODE_TWO_WAY
    conflict: str = CONFLICT_NEWER
    delete_propagation: bool = True
    excludes: List[str] = field(default_factory=list)
    exclude_hidden: bool = False
    min_size: int = 0
    max_size: int = 0
    agent_root: str = ""
    schedule: List[Dict[str, Any]] = field(default_factory=sync_schedule.default_rules)
    interval: int = 60
    enabled: bool = True
    paused: bool = False
    bandwidth_kbps: int = 0
    upload_bps: int = 0
    download_bps: int = 0
    keep_versions: bool = True
    created_at: float = 0.0
    updated_at: float = 0.0

    # ---------------------------------------------------------------- 序列化
    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Task":
        raw = dict(data or {})
        # 官方语义：仅上传 / 仅下载模式不传播删除，双向模式默认传播
        if "delete_propagation" not in raw:
            raw["delete_propagation"] = (raw.get("mode") or MODE_TWO_WAY) == MODE_TWO_WAY
        base = _default_task_dict()
        base.update({k: v for k, v in raw.items() if k in base})
        task = cls(**base)
        task.excludes = [str(x) for x in (task.excludes or []) if str(x).strip()]
        task.exclude_hidden = bool(task.exclude_hidden)
        try:
            task.min_size = max(0, int(task.min_size or 0))
            task.max_size = max(0, int(task.max_size or 0))
        except (TypeError, ValueError):
            task.min_size = task.max_size = 0
        task.mode = task.mode if task.mode in MODES else MODE_TWO_WAY
        task.conflict = task.conflict if task.conflict in CONFLICTS else CONFLICT_NEWER
        try:
            task.interval = max(5, int(task.interval))
        except (TypeError, ValueError):
            task.interval = 60
        try:
            task.bandwidth_kbps = max(0, int(task.bandwidth_kbps))
        except (TypeError, ValueError):
            task.bandwidth_kbps = 0
        legacy = task.bandwidth_kbps * 1024
        for field_name in ("upload_bps", "download_bps"):
            try:
                value = int(raw.get(field_name, legacy) or 0)
            except (TypeError, ValueError):
                value = legacy
            setattr(task, field_name, max(0, min(1000000000, value)))
        task.delete_propagation = bool(task.delete_propagation)
        task.keep_versions = bool(task.keep_versions)
        task.enabled = bool(task.enabled)
        task.paused = bool(task.paused)
        task.local_path = os.path.expanduser(str(task.local_path or "")).strip()
        task.remote_path = util.normalize_remote(task.remote_path or "/")
        task.agent_root = str(task.agent_root or "").strip().rstrip("/")
        task.schedule = sync_schedule.normalize(task.schedule)
        if not task.id:
            task.id = uuid.uuid4().hex[:12]
        if not task.name:
            task.name = Path(task.local_path).name or "同步任务"
        return task

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "local_path": self.local_path,
            "remote_path": self.remote_path,
            "mode": self.mode,
            "conflict": self.conflict,
            "delete_propagation": self.delete_propagation,
            "excludes": list(self.excludes),
            "exclude_hidden": self.exclude_hidden,
            "min_size": self.min_size,
            "max_size": self.max_size,
            "agent_root": self.agent_root,
            "schedule": [dict(item) for item in self.schedule],
            "interval": self.interval,
            "enabled": self.enabled,
            "paused": self.paused,
            "bandwidth_kbps": self.bandwidth_kbps,
            "upload_bps": self.upload_bps,
            "download_bps": self.download_bps,
            "keep_versions": self.keep_versions,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    # ---------------------------------------------------------------- 便捷属性
    @property
    def mode_label(self) -> str:
        return MODE_LABELS.get(self.mode, self.mode)

    @property
    def conflict_label(self) -> str:
        return CONFLICT_LABELS.get(self.conflict, self.conflict)

    def all_excludes(self) -> List[str]:
        return list(util.DEFAULT_EXCLUDES) + list(self.excludes)

    def validate(self) -> List[str]:
        errors: List[str] = []
        if not self.name.strip():
            errors.append("任务名称不能为空")
        if not self.local_path:
            errors.append("请选择本地文件夹")
        elif not os.path.isabs(self.local_path):
            errors.append("本地文件夹必须是绝对路径")
        if not self.remote_path.startswith("/"):
            errors.append("NAS 路径必须以 / 开头")
        if self.mode not in MODES:
            errors.append("同步模式无效")
        if self.conflict not in CONFLICTS:
            errors.append("冲突处理策略无效")
        errors.extend(sync_schedule.validate(self.schedule))
        if not (0 <= self.upload_bps <= 1000000000):
            errors.append("上传限速超出范围")
        if not (0 <= self.download_bps <= 1000000000):
            errors.append("下载限速超出范围")
        if self.max_size and self.min_size > self.max_size:
            errors.append("文件大小下限不能大于上限")
        if self.agent_root and not self.agent_root.startswith("/"):
            errors.append("校验服务的 NAS 本地路径必须以 / 开头")
        return errors


@dataclass
class General:
    notify: bool = True
    autostart: bool = False
    start_minimized: bool = True
    log_level: str = "INFO"
    max_versions: int = 5
    version_days: int = 30
    concurrency: int = 2
    language: str = "zh_CN"
    realtime: bool = True
    local_check_interval: int = 15

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "General":
        base = _default_general_dict()
        base.update({k: v for k, v in (data or {}).items() if k in base})
        gen = cls(**base)
        try:
            gen.max_versions = max(0, int(gen.max_versions))
            gen.version_days = max(0, int(gen.version_days))
            gen.concurrency = max(1, min(8, int(gen.concurrency)))
            gen.local_check_interval = max(5, min(3600, int(gen.local_check_interval)))
        except (TypeError, ValueError):
            pass
        if gen.log_level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            gen.log_level = "INFO"
        return gen

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class Server:
    url: str = ""
    username: str = ""
    password: str = ""
    verify_tls: bool = True
    timeout: int = 30
    root: str = "/"
    agent_url: str = ""
    agent_token: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Server":
        base = _default_server_dict()
        base.update({k: v for k, v in (data or {}).items() if k in base})
        server = cls(**base)
        server.url = (server.url or "").strip().rstrip("/")
        server.agent_url = (server.agent_url or "").strip().rstrip("/")
        server.root = util.normalize_remote(server.root or "/")
        try:
            server.timeout = max(5, min(600, int(server.timeout)))
        except (TypeError, ValueError):
            server.timeout = 30
        return server

    def to_dict(self) -> Dict[str, Any]:
        return dict(self.__dict__)

    # ---------------------------------------------------------------- 密码
    def set_password(self, plain: str) -> None:
        self.password = crypto.encrypt(plain or "")

    def get_password(self) -> str:
        return crypto.decrypt(self.password)

    def set_agent_token(self, plain: str) -> None:
        self.agent_token = crypto.encrypt(plain or "")

    def get_agent_token(self) -> str:
        return crypto.decrypt(self.agent_token)

    @property
    def configured(self) -> bool:
        return bool(self.url)

    @property
    def agent_configured(self) -> bool:
        return bool(self.agent_url)

    @property
    def display_url(self) -> str:
        return self.url or "未配置"

    def redacted(self) -> Dict[str, Any]:
        data = self.to_dict()
        data["password"] = "********" if self.password else ""
        data["has_password"] = bool(self.password)
        data["agent_token"] = "********" if self.agent_token else ""
        data["has_agent_token"] = bool(self.agent_token)
        return data


class ConfigError(Exception):
    pass


@dataclass
class AppConfig:
    version: int = CONFIG_VERSION
    server: Server = field(default_factory=Server)
    tasks: List[Task] = field(default_factory=list)
    general: General = field(default_factory=General)
    path: Optional[Path] = None

    # ---------------------------------------------------------------- 读写
    @classmethod
    def load(cls, path: Optional[Path] = None, create: bool = True) -> "AppConfig":
        target = Path(path) if path else util.config_file()
        config = cls(path=target)
        if not target.exists():
            if create:
                config.save()
            return config
        try:
            raw = json.loads(target.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError) as exc:
            raise ConfigError("配置文件无法解析：%s（%s）" % (target, exc))
        if not isinstance(raw, dict):
            raise ConfigError("配置文件格式错误：%s" % target)
        config.version = int(raw.get("version") or CONFIG_VERSION)
        config.server = Server.from_dict(raw.get("server") or {})
        config.general = General.from_dict(raw.get("general") or {})
        config.tasks = [Task.from_dict(item) for item in (raw.get("tasks") or []) if isinstance(item, dict)]
        config._dedupe()
        return config

    def _dedupe(self) -> None:
        seen = set()
        unique: List[Task] = []
        for task in self.tasks:
            if task.id in seen:
                task.id = uuid.uuid4().hex[:12]
            seen.add(task.id)
            unique.append(task)
        self.tasks = unique

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": CONFIG_VERSION,
            "server": self.server.to_dict(),
            "general": self.general.to_dict(),
            "tasks": [task.to_dict() for task in self.tasks],
        }

    def save(self) -> None:
        target = Path(self.path) if self.path else util.config_file()
        payload = json.dumps(self.to_dict(), ensure_ascii=False, indent=2, sort_keys=False)
        util.atomic_write_text(target, payload, mode=0o600)
        self.path = target

    def reload(self) -> "AppConfig":
        fresh = AppConfig.load(self.path)
        self.version = fresh.version
        self.server = fresh.server
        self.tasks = fresh.tasks
        self.general = fresh.general
        return self

    # ---------------------------------------------------------------- 任务操作
    def get_task(self, task_id: str) -> Optional[Task]:
        for task in self.tasks:
            if task.id == task_id or task.name == task_id:
                return task
        return None

    def add_task(self, task: Task) -> Task:
        task.created_at = task.created_at or time.time()
        task.updated_at = time.time()
        if not task.id:
            task.id = uuid.uuid4().hex[:12]
        self.tasks.append(task)
        return task

    def update_task(self, task: Task) -> Task:
        for index, existing in enumerate(self.tasks):
            if existing.id == task.id:
                task.created_at = existing.created_at or time.time()
                task.updated_at = time.time()
                self.tasks[index] = task
                return task
        return self.add_task(task)

    def remove_task(self, task_id: str) -> bool:
        before = len(self.tasks)
        self.tasks = [t for t in self.tasks if t.id != task_id and t.name != task_id]
        return len(self.tasks) != before

    def enabled_tasks(self) -> List[Task]:
        return [t for t in self.tasks if t.enabled]

    # ---------------------------------------------------------------- 状态
    @property
    def is_configured(self) -> bool:
        return self.server.configured and bool(self.server.username)

    def validate(self) -> List[str]:
        errors: List[str] = []
        if not self.server.url:
            errors.append("尚未配置 NAS 地址")
        elif not (self.server.url.startswith("http://") or self.server.url.startswith("https://")):
            errors.append("NAS 地址必须以 http:// 或 https:// 开头")
        if not self.server.username:
            errors.append("尚未填写 NAS 用户名")
        for task in self.tasks:
            errors.extend("[%s] %s" % (task.name, err) for err in task.validate())
        return errors

    def clone(self) -> "AppConfig":
        return AppConfig.from_dict(self.to_dict(), path=self.path)

    @classmethod
    def from_dict(cls, data: Dict[str, Any], path: Optional[Path] = None) -> "AppConfig":
        config = cls(path=path)
        config.version = int(data.get("version") or CONFIG_VERSION)
        config.server = Server.from_dict(data.get("server") or {})
        config.general = General.from_dict(data.get("general") or {})
        config.tasks = [Task.from_dict(item) for item in (data.get("tasks") or [])]
        return config

    def autostart_enabled(self) -> bool:
        return desktop.autostart_enabled()
