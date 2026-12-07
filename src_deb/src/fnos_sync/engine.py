"""同步引擎：扫描、三方比对、计划生成与执行。

核心思路与主流同步工具一致——「基线 + 两端现状」三方比对：

    baseline（上次成功同步的指纹）  vs  本地现状  vs  NAS 现状

据此判断「哪一端发生了变化」，避免把未改动的大文件反复传输，
并在删除/修改冲突时给出可预期的处理策略。基线只在传输成功后写入，
因此进程中断、断网、断电都不会造成「以为已同步」的假象。
"""

from __future__ import annotations

import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from . import config as cfg
from . import util
from .agent import AgentClient, AgentError
from .store import Baseline, StateStore
from .webdav import Resource, WebDAVClient, WebDAVError

MAX_ERRORS_KEPT = 50
MTIME_TOLERANCE = 2.0  # 秒，跨文件系统的时间精度差异

OP_MKDIR_LOCAL = "mkdir_local"
OP_MKDIR_REMOTE = "mkdir_remote"
OP_UPLOAD = "upload"
OP_DOWNLOAD = "download"
OP_DELETE_LOCAL = "delete_local"
OP_DELETE_REMOTE = "delete_remote"

OP_LABELS = {
    OP_MKDIR_LOCAL: "创建本地目录",
    OP_MKDIR_REMOTE: "创建 NAS 目录",
    OP_UPLOAD: "上传",
    OP_DOWNLOAD: "下载",
    OP_DELETE_LOCAL: "删除本地",
    OP_DELETE_REMOTE: "删除 NAS",
}


@dataclass
class LocalEntry:
    kind: str  # file / dir
    size: int = 0
    mtime_ns: int = 0

    @property
    def mtime(self) -> float:
        return self.mtime_ns / 1e9


@dataclass
class SyncOp:
    kind: str
    rel: str
    size: int = 0
    is_dir: bool = False
    note: str = ""
    target_rel: str = ""
    conflict: bool = False

    @property
    def label(self) -> str:
        return OP_LABELS.get(self.kind, self.kind)


@dataclass
class SyncResult:
    task_id: str = ""
    task_name: str = ""
    status: str = "ok"  # ok / partial / error / canceled / dry-run
    started: float = 0.0
    finished: float = 0.0
    uploaded: int = 0
    downloaded: int = 0
    deleted_local: int = 0
    deleted_remote: int = 0
    conflicts: int = 0
    moved: int = 0
    skipped: int = 0
    bytes_up: int = 0
    bytes_down: int = 0
    errors: List[str] = field(default_factory=list)
    message: str = ""
    planned: Dict[str, int] = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return max(0.0, (self.finished or time.time()) - self.started)

    @property
    def changed(self) -> int:
        return self.uploaded + self.downloaded + self.deleted_local + self.deleted_remote + self.moved

    def to_dict(self) -> Dict[str, object]:
        return {
            "task_id": self.task_id,
            "task_name": self.task_name,
            "status": self.status,
            "started": self.started,
            "finished": self.finished,
            "duration": round(self.duration, 2),
            "uploaded": self.uploaded,
            "downloaded": self.downloaded,
            "deleted_local": self.deleted_local,
            "deleted_remote": self.deleted_remote,
            "conflicts": self.conflicts,
            "moved": self.moved,
            "skipped": self.skipped,
            "bytes_up": self.bytes_up,
            "bytes_down": self.bytes_down,
            "errors": self.errors,
            "message": self.message,
            "planned": self.planned,
        }


class TaskCancelled(Exception):
    pass


class SyncEngine:
    """单个配置/状态库上的同步执行器（每个线程使用独立实例）。"""

    def __init__(
        self,
        config: cfg.AppConfig,
        store: StateStore,
        *,
        logger=None,
        progress: Optional[Callable[[Dict[str, object]], None]] = None,
        cancel: Optional[threading.Event] = None,
    ):
        self.config = config
        self.store = store
        self.log = logger or util.get_logger()
        self._progress = progress
        self.cancel = cancel or threading.Event()
        self._last_emit = 0.0
        self._client: Optional[WebDAVClient] = None
        self._task: Optional[cfg.Task] = None
        self._done_bytes = 0
        self._total_bytes = 0
        # 被过滤规则/大小限制/隐藏文件规则排除的条目：不参与比对，
        # 更不能被当作「已删除」而传播删除。
        self._skipped_paths: set = set()
        self._skipped_dirs: set = set()
        # 首次建立基线时，因大小相同而直接采纳、未传输的文件数
        self._adopted_skipped = 0
        # 校验服务返回的远端 MD5（相对路径 -> md5）
        self._exact_hashes: Dict[str, str] = {}
        self._exact_checked = 0
        self._exact_same = 0

    # ------------------------------------------------------------------ 客户端
    def make_client(self) -> WebDAVClient:
        server = self.config.server
        return WebDAVClient(
            server.url,
            server.username,
            server.get_password(),
            verify_tls=server.verify_tls,
            timeout=server.timeout,
            root=server.root,
        )

    def test_server(self) -> Dict[str, object]:
        client = self.make_client()
        try:
            return client.test()
        finally:
            client.close()

    # ------------------------------------------------------------------ 进度
    def _emit(self, **payload: object) -> None:
        if self._progress is None:
            return
        current = time.monotonic()
        force = bool(payload.pop("force", False))
        if not force and current - self._last_emit < 0.15:
            return
        self._last_emit = current
        data: Dict[str, object] = {
            "task_id": getattr(self._task, "id", ""),
            "task_name": getattr(self._task, "name", ""),
            "done_bytes": self._done_bytes,
            "total_bytes": self._total_bytes,
        }
        data.update(payload)
        try:
            self._progress(data)
        except Exception:
            pass

    def _check_cancel(self) -> None:
        if self.cancel.is_set():
            raise TaskCancelled()

    # ------------------------------------------------------------------ 主流程
    def sync_task(self, task: cfg.Task, dry_run: bool = False) -> SyncResult:
        result = SyncResult(task_id=task.id, task_name=task.name, started=time.time())
        self._task = task
        self._done_bytes = 0
        self._total_bytes = 0
        self._skipped_paths = set()
        self._skipped_dirs = set()
        self._adopted_skipped = 0
        self._exact_hashes = {}
        self._exact_checked = 0
        self._exact_same = 0
        local_root = Path(task.local_path)
        client: Optional[WebDAVClient] = None
        try:
            self._emit(phase="scan", message="正在扫描本地文件", force=True)
            if not local_root.exists():
                if task.mode == cfg.MODE_DOWNLOAD:
                    util.ensure_dir(local_root)
                else:
                    raise RuntimeError("本地文件夹不存在：%s" % local_root)
            if not local_root.is_dir():
                raise RuntimeError("本地路径不是文件夹：%s" % local_root)

            client = self.make_client()
            self._client = client
            self._emit(phase="scan", message="正在连接 NAS")
            remote_root = util.join_remote(self.config.server.root, task.remote_path)
            root_info = client.stat(remote_root)
            if root_info is None:
                if task.mode == cfg.MODE_DOWNLOAD:
                    raise RuntimeError("WebDAV 路径不存在：%s" % remote_root)
                client.makedirs(remote_root)
            elif not root_info.is_dir:
                raise RuntimeError("WebDAV 路径不是文件夹：%s" % remote_root)

            self._check_cancel()
            self._emit(phase="scan", message="正在读取 NAS 文件列表")
            local_manifest = self.scan_local(task)
            remote_manifest = self.scan_remote(client, remote_root)
            baseline = self.store.baseline_load(task.id)
            # 只有存在“两端都有、尚无基线、大小相同”的候选时才查询校验服务，
            # 避免每次同步都读取 NAS 哈希库/唤醒硬盘。
            needs_exact = any(
                rel in remote_manifest
                and rel not in baseline
                and entry.kind == "file"
                and not remote_manifest[rel].is_dir
                and entry.size == remote_manifest[rel].size
                for rel, entry in local_manifest.items()
            )
            move_candidates = (
                any(rel not in local_manifest for rel in baseline if baseline[rel].kind != "dir")
                and any(rel not in baseline for rel, ent in local_manifest.items() if ent.kind == "file")
            ) or (
                any(rel not in remote_manifest for rel in baseline if baseline[rel].kind != "dir")
                and any(rel not in baseline for rel, ent in remote_manifest.items() if not ent.is_dir)
            )
            if needs_exact or move_candidates:
                self._load_exact_hashes(task)

            moved = self._detect_moves(
                task, client, local_manifest, remote_manifest, baseline,
                remote_root=remote_root, apply=not dry_run,
            )
            result.moved = moved
            ops, adopt = self.plan(task, local_manifest, remote_manifest, baseline)
            result.planned = {
                "upload": sum(1 for op in ops if op.kind == OP_UPLOAD),
                "download": sum(1 for op in ops if op.kind == OP_DOWNLOAD),
                "delete_local": sum(1 for op in ops if op.kind == OP_DELETE_LOCAL),
                "delete_remote": sum(1 for op in ops if op.kind == OP_DELETE_REMOTE),
                "move": moved,
            }
            result.skipped = self._adopted_skipped
            total_files = sum(1 for op in ops if op.kind in (OP_UPLOAD, OP_DOWNLOAD))
            self._total_bytes = sum(op.size for op in ops if op.kind in (OP_UPLOAD, OP_DOWNLOAD))
            self._emit(
                phase="plan",
                total_files=total_files,
                done_files=0,
                message="待处理 %d 个文件" % total_files,
                force=True,
            )

            if dry_run:
                result.status = "dry-run"
                result.message = (
                    "预演：上传 %(upload)d，下载 %(download)d，删除本地 %(delete_local)d，删除 NAS %(delete_remote)d，复用移动 %(move)d"
                    % result.planned
                )
                if result.skipped:
                    result.message += "；跳过 %d 个已存在文件" % result.skipped
                if self._exact_checked:
                    result.message += "（MD5 精确校验 %d 个）" % self._exact_checked
                result.finished = time.time()
                return result

            upserts = [item for item in adopt if item.kind != "deleted"]
            forgets = [item.path for item in adopt if item.kind == "deleted"]
            if upserts:
                self.store.baseline_upsert(task.id, upserts)
            if forgets:
                self.store.baseline_delete(task.id, forgets)

            self.execute(task, client, ops, result)
            result.status = "partial" if result.errors else "ok"
            if result.status == "ok":
                if result.changed:
                    result.message = "同步完成：上传 %d、下载 %d、删除 %d、重命名/移动 %d" % (
                        result.uploaded,
                        result.downloaded,
                        result.deleted_local + result.deleted_remote,
                        result.moved,
                    )
                    if result.skipped:
                        result.message += "，跳过 %d 个已存在文件" % result.skipped
                elif result.skipped:
                    result.message = "已建立基线，跳过 %d 个已存在的相同文件" % result.skipped
                else:
                    result.message = "已是最新，无需同步"
            else:
                result.message = "部分文件同步失败（%d 个错误）" % len(result.errors)
            if self._exact_checked:
                result.message += "（MD5 精确校验 %d 个文件）" % self._exact_checked
        except TaskCancelled:
            result.status = "canceled"
            result.message = "已取消"
        except (WebDAVError, RuntimeError, OSError) as exc:
            result.status = "error"
            result.message = str(exc)
            result.errors.append(str(exc))
            self.log.error("任务 %s 失败：%s", task.name, exc)
        except Exception as exc:  # pragma: no cover - 防御性
            result.status = "error"
            result.message = "未预期的错误：%s" % exc
            result.errors.append(result.message)
            self.log.exception("任务 %s 异常", task.name)
        finally:
            result.finished = time.time()
            if client is not None:
                client.close()
            self._client = None
            self._task = None
            self._done_bytes = self._total_bytes = 0
        return result

    # ------------------------------------------------------------------ 扫描
    def scan_local(self, task: cfg.Task) -> Dict[str, LocalEntry]:
        root = Path(task.local_path)
        excludes = task.all_excludes()
        manifest: Dict[str, LocalEntry] = {}

        def walk(directory: Path, prefix: str, depth: int) -> None:
            self._check_cancel()
            if depth > 64:
                return
            try:
                entries = list(os.scandir(str(directory)))
            except OSError as exc:
                self.log.warning("无法读取目录 %s：%s", directory, exc)
                return
            for entry in entries:
                name = entry.name
                rel = (prefix + "/" + name) if prefix else name
                if name.startswith(util.TEMP_PREFIX):
                    continue
                if util.match_any(rel, excludes):
                    self._mark_skipped(rel, entry.is_dir(follow_symlinks=False))
                    continue
                if task.exclude_hidden and name.startswith("."):
                    self._mark_skipped(rel, entry.is_dir(follow_symlinks=False))
                    continue
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        manifest[rel] = LocalEntry(kind="dir", mtime_ns=entry.stat(follow_symlinks=False).st_mtime_ns)
                        walk(Path(entry.path), rel, depth + 1)
                    elif entry.is_file(follow_symlinks=False):
                        stat = entry.stat(follow_symlinks=False)
                        if task.min_size and stat.st_size < task.min_size:
                            self._mark_skipped(rel, False)
                            continue
                        if task.max_size and stat.st_size > task.max_size:
                            self._mark_skipped(rel, False)
                            continue
                        manifest[rel] = LocalEntry(kind="file", size=stat.st_size, mtime_ns=stat.st_mtime_ns)
                except OSError as exc:
                    self.log.warning("无法读取 %s：%s", entry.path, exc)
                    continue

        walk(root, "", 0)
        return manifest

    def scan_remote(self, client: WebDAVClient, remote_root: str) -> Dict[str, Resource]:
        manifest: Dict[str, Resource] = {}
        prefix_len = len(remote_root.rstrip("/"))
        excludes = self._task.all_excludes() if self._task else []
        queue = [remote_root]
        guard = 0
        while queue:
            self._check_cancel()
            current = queue.pop(0)
            guard += 1
            if guard > 50000:
                raise RuntimeError("NAS 目录数量过多，已中止（请缩小同步范围）")
            try:
                children = client.list_dir(current)
            except WebDAVError as exc:
                if exc.status == 404:
                    continue
                raise
            for item in children:
                path = item.path.rstrip("/")
                if path == remote_root.rstrip("/"):
                    continue
                rel = path[prefix_len:].lstrip("/")
                if not rel:
                    continue
                if util.match_any(rel, excludes):
                    self._mark_skipped(rel, item.is_dir)
                    continue
                if self._task is not None and self._task.exclude_hidden and item.name.startswith("."):
                    self._mark_skipped(rel, item.is_dir)
                    continue
                if item.path.rsplit("/", 1)[-1].startswith(util.TEMP_PREFIX):
                    continue
                if not item.is_dir and self._task is not None:
                    if self._task.min_size and item.size < self._task.min_size:
                        self._mark_skipped(rel, False)
                        continue
                    if self._task.max_size and item.size > self._task.max_size:
                        self._mark_skipped(rel, False)
                        continue
                manifest[rel] = item
                if item.is_dir:
                    queue.append(path)
        return manifest

    def _mark_skipped(self, rel: str, is_dir: bool) -> None:
        if is_dir:
            self._skipped_dirs.add(rel)
        else:
            self._skipped_paths.add(rel)

    def _is_skipped(self, rel: str) -> bool:
        if rel in self._skipped_paths or rel in self._skipped_dirs:
            return True
        for directory in self._skipped_dirs:
            if rel.startswith(directory + "/"):
                return True
        return False

    # ------------------------------------------------------------------ 校验服务
    def _load_exact_hashes(self, task: cfg.Task) -> None:
        """仅在需要首次精确比对时查询校验服务（避免频繁唤醒 NAS 硬盘）。"""
        self._exact_hashes = {}
        server = self.config.server
        if not task.agent_root or not server.agent_url:
            return
        try:
            client = AgentClient(
                server.agent_url,
                server.get_agent_token(),
                timeout=max(60, int(server.timeout) * 4),
            )
            hashes, meta = client.manifest(task.agent_root)
            if not hashes:
                client.rescan()
                self.log.info("校验服务尚无索引，已请求扫描一次；本次先按大小比对")
                return
        except AgentError as exc:
            self.log.warning("校验服务不可用，回退到大小判断：%s", exc)
            return
        self._exact_hashes = hashes
        scan = meta.get("scan") or {}
        self.log.info("校验服务已加载 %d 个远端哈希（扫描中=%s）", len(hashes), scan.get("scanning"))
        self._emit(
            phase="verify",
            message="已加载 %d 个远端校验值" % len(hashes),
            force=True,
        )

    def _local_md5(self, task: cfg.Task, rel: str, entry: LocalEntry) -> str:
        cached = self.store.local_hash_get(task.id, rel, entry.size, entry.mtime_ns)
        if cached:
            return cached
        path = util.safe_local_path(Path(task.local_path), rel)
        try:
            digest = util.md5_file(path)
        except OSError as exc:
            self.log.warning("计算本地 MD5 失败 %s：%s", rel, exc)
            return ""
        self.store.local_hash_set(task.id, rel, entry.size, entry.mtime_ns, digest)
        return digest

    # ------------------------------------------------------------ 重命名/移动
    def _detect_moves(
        self,
        task: cfg.Task,
        client: WebDAVClient,
        local: Dict[str, LocalEntry],
        remote: Dict[str, Resource],
        baseline: Dict[str, Baseline],
        *,
        remote_root: str,
        apply: bool,
    ) -> int:
        """用 MD5 识别改名/移动，优先用 WebDAV MOVE 或本地 rename。

        只处理内容完全一致、且另一侧原路径自上次同步后未被修改的情况；
        无法确认 MD5 时不做猜测，退回普通删除+传输。
        """
        if not self._exact_hashes:
            return 0
        moved = 0

        # 本地改名/移动：本地 A 消失、B 新增；NAS 的 A 仍未变。
        candidates: Dict[tuple, list] = {}
        for rel, base in baseline.items():
            if base.kind == "dir" or rel in local or rel not in remote:
                continue
            entry = remote[rel]
            if entry.is_dir or self._remote_changed(entry, base):
                continue
            digest = self._exact_hashes.get(rel)
            if digest:
                candidates.setdefault((entry.size, digest), []).append(rel)

        for rel in sorted(local):
            entry = local[rel]
            if rel in baseline or rel in remote or entry.kind != "file":
                continue
            digest = self._local_md5(task, rel, entry)
            bucket = candidates.get((entry.size, digest))
            if not bucket:
                continue
            old = bucket.pop(0)
            source = util.join_remote(remote_root, old)
            target = util.join_remote(remote_root, rel)
            try:
                if apply:
                    # 目标可能位于新建目录中，WebDAV MOVE 要求父集合已存在
                    parent = target.rsplit("/", 1)[0]
                    if parent:
                        client.makedirs(parent)
                    client.move(source, target, overwrite=False)
                    moved_entry = remote.pop(old)
                    moved_entry.path = target
                    moved_entry.display_name = rel.rsplit("/", 1)[-1]
                    remote[rel] = moved_entry
                else:
                    remote.pop(old, None)
                    remote[rel] = Resource(path=target, size=entry.size, mtime=entry.mtime)
                moved += 1
                self.log.info("复用重命名：NAS %s → %s", old, rel)
            except WebDAVError as exc:
                self.log.warning("NAS 重命名失败，改为普通传输：%s", exc)

        # NAS 改名/移动：NAS 的 A 消失、B 新增；本地 A 仍未变。
        local_candidates = []
        for rel, base in baseline.items():
            if base.kind == "dir" or rel in remote or rel not in local:
                continue
            entry = local[rel]
            if entry.kind != "file" or self._local_changed(entry, base):
                continue
            local_candidates.append(rel)

        for rel in sorted(remote):
            entry = remote[rel]
            if rel in baseline or rel in local or entry.is_dir:
                continue
            digest = self._exact_hashes.get(rel)
            if not digest:
                continue
            matched = ""
            for old in list(local_candidates):
                old_entry = local.get(old)
                if old_entry is None or old_entry.size != entry.size:
                    continue
                if self._local_md5(task, old, old_entry) == digest:
                    matched = old
                    break
            if not matched:
                continue
            source = util.safe_local_path(Path(task.local_path), matched)
            target = util.safe_local_path(Path(task.local_path), rel)
            try:
                if apply:
                    util.ensure_dir(target.parent)
                    os.replace(str(source), str(target))
                    stat = target.stat()
                    local.pop(matched, None)
                    local[rel] = LocalEntry(kind="file", size=stat.st_size, mtime_ns=stat.st_mtime_ns)
                else:
                    local.pop(matched, None)
                    local[rel] = LocalEntry(kind="file", size=entry.size, mtime_ns=int(entry.mtime * 1e9))
                local_candidates.remove(matched)
                moved += 1
                self.log.info("复用重命名：本地 %s → %s", matched, rel)
            except OSError as exc:
                self.log.warning("本地重命名失败，改为普通传输：%s", exc)

        return moved

    # ------------------------------------------------------------------ 计划
    def plan(
        self,
        task: cfg.Task,
        local: Dict[str, LocalEntry],
        remote: Dict[str, Resource],
        baseline: Dict[str, Baseline],
    ) -> Tuple[List[SyncOp], List[Baseline]]:
        ops: List[SyncOp] = []
        adopt: List[Baseline] = []
        now = int(time.time())
        for rel in sorted(set(local) | set(remote) | set(baseline)):
            self._check_cancel()
            if self._is_skipped(rel):
                continue
            l_entry = local.get(rel)
            r_entry = remote.get(rel)
            base = baseline.get(rel)

            # 被「忽略删除」标记的孤立条目：只有两端重新出现才恢复跟踪
            if base is not None and base.kind == "orphan":
                if l_entry is None or r_entry is None:
                    continue
                base = None

            if l_entry is None and r_entry is None:
                if base is not None:
                    adopt.append(Baseline(path=rel, kind="deleted", updated=now))
                continue

            kind_l = l_entry.kind if l_entry else None
            kind_r = "dir" if (r_entry and r_entry.is_dir) else ("file" if r_entry else None)

            if l_entry is not None and r_entry is not None and kind_l != kind_r:
                self._plan_type_conflict(task, rel, l_entry, r_entry, ops)
                continue

            # ---------- 目录：只同步存在性 ----------
            if kind_l == "dir" and kind_r == "dir":
                if base is None:
                    adopt.append(self._baseline(rel, l_entry, r_entry))
                continue
            if kind_l == "dir" and r_entry is None:
                self._plan_only_local(task, rel, l_entry, base, ops, adopt, changed=False)
                continue
            if kind_r == "dir" and l_entry is None:
                self._plan_only_remote(task, rel, r_entry, base, ops, adopt, changed=False)
                continue

            # ---------- 普通文件 ----------
            l_changed = self._local_changed(l_entry, base)
            r_changed = self._remote_changed(r_entry, base)

            if l_entry is not None and r_entry is not None:
                if base is None:
                    remote_md5 = self._exact_hashes.get(rel)
                    if remote_md5 and l_entry.size == r_entry.size:
                        self._emit(phase="verify", message="正在校验 %s" % rel, force=True)
                        local_md5 = self._local_md5(task, rel, l_entry)
                        self._exact_checked += 1
                        if local_md5 and local_md5 == remote_md5:
                            adopt.append(self._baseline(rel, l_entry, r_entry))
                            self._exact_same += 1
                        else:
                            self._plan_conflict(task, rel, l_entry, r_entry, ops)
                        continue
                    if self._looks_same(l_entry, r_entry):
                        adopt.append(self._baseline(rel, l_entry, r_entry))
                        if abs(l_entry.mtime - r_entry.mtime) > MTIME_TOLERANCE:
                            self._adopted_skipped += 1
                            self.log.debug("大小相同，按已同步处理（不传输）：%s", rel)
                    else:
                        self._plan_conflict(task, rel, l_entry, r_entry, ops)
                elif not l_changed and not r_changed:
                    continue
                elif l_changed and not r_changed:
                    self._plan_local_wins(task, rel, l_entry, r_entry, ops)
                elif r_changed and not l_changed:
                    self._plan_remote_wins(task, rel, l_entry, r_entry, ops)
                else:
                    self._plan_conflict(task, rel, l_entry, r_entry, ops)
                continue

            if l_entry is not None:
                self._plan_only_local(task, rel, l_entry, base, ops, adopt, changed=l_changed)
                continue
            if r_entry is not None:
                self._plan_only_remote(task, rel, r_entry, base, ops, adopt, changed=r_changed)
                continue
        return ops, adopt

    def _baseline(
        self,
        rel: str,
        l_entry: Optional[LocalEntry],
        r_entry: Optional[Resource],
    ) -> Baseline:
        return Baseline(
            path=rel,
            kind=(l_entry.kind if l_entry else ("dir" if r_entry and r_entry.is_dir else "file")),
            l_size=l_entry.size if l_entry else 0,
            l_mtime=l_entry.mtime_ns if l_entry else 0,
            r_etag=(r_entry.etag if r_entry else ""),
            r_size=(r_entry.size if r_entry else 0),
            r_mtime=int(r_entry.mtime) if r_entry else 0,
            updated=int(time.time()),
        )

    @staticmethod
    def _looks_same(l_entry: LocalEntry, r_entry: Resource) -> bool:
        """判断两端是否为同一文件（仅用于首次建立基线）。

        服务端不提供内容哈希，若按 mtime 判断，用户从旧硬盘/其他电脑拷贝过来的
        相同文件会因为 mtime 不同而全部重传。因此这里采用「大小相同即视为相同」
        的策略：宁可漏传一次同大小的不同内容，也不整目录重复下载。
        之后的变化由基线中的 ETag / mtime 精确跟踪。
        """
        return l_entry.size == r_entry.size

    @staticmethod
    def _local_changed(l_entry: Optional[LocalEntry], base: Optional[Baseline]) -> bool:
        if base is None:
            return l_entry is not None
        if l_entry is None:
            return True
        if base.kind == "file" and l_entry.kind != "file":
            return True
        if l_entry.kind == "file":
            if l_entry.size != base.l_size:
                return True
            return l_entry.mtime_ns != base.l_mtime
        return False

    @staticmethod
    def _remote_changed(r_entry: Optional[Resource], base: Optional[Baseline]) -> bool:
        if base is None:
            return r_entry is not None
        if r_entry is None:
            return True
        if base.kind == "file" and r_entry.is_dir:
            return True
        if r_entry.is_dir:
            return False
        if base.r_etag and r_entry.etag:
            return base.r_etag != r_entry.etag
        if r_entry.etag and not base.r_etag:
            return True
        return r_entry.size != base.r_size

    # ------------------------------------------------------------------ 计划细节
    def _plan_local_wins(
        self, task: cfg.Task, rel: str, l_entry: LocalEntry, r_entry: Resource, ops: List[SyncOp]
    ) -> None:
        if task.mode == cfg.MODE_DOWNLOAD:
            ops.append(SyncOp(OP_DOWNLOAD, rel, size=r_entry.size, note="仅下载模式：以 NAS 覆盖本地"))
        else:
            ops.append(SyncOp(OP_UPLOAD, rel, size=l_entry.size))

    def _plan_remote_wins(
        self, task: cfg.Task, rel: str, l_entry: LocalEntry, r_entry: Resource, ops: List[SyncOp]
    ) -> None:
        if task.mode == cfg.MODE_UPLOAD:
            ops.append(SyncOp(OP_UPLOAD, rel, size=l_entry.size, note="仅上传模式：以本地覆盖 NAS"))
        else:
            ops.append(SyncOp(OP_DOWNLOAD, rel, size=r_entry.size))

    def _plan_conflict(
        self, task: cfg.Task, rel: str, l_entry: LocalEntry, r_entry: Resource, ops: List[SyncOp]
    ) -> None:
        policy = task.conflict
        if policy == cfg.CONFLICT_NEWER:
            policy = cfg.CONFLICT_REMOTE if r_entry.mtime > (l_entry.mtime + MTIME_TOLERANCE) else cfg.CONFLICT_LOCAL
        if task.mode == cfg.MODE_DOWNLOAD:
            policy = cfg.CONFLICT_REMOTE
        elif task.mode == cfg.MODE_UPLOAD:
            policy = cfg.CONFLICT_LOCAL

        if policy == cfg.CONFLICT_LOCAL:
            ops.append(
                SyncOp(OP_UPLOAD, rel, size=l_entry.size, conflict=True, note="冲突：保留本地版本并写入 NAS")
            )
        elif policy == cfg.CONFLICT_REMOTE:
            ops.append(
                SyncOp(OP_DOWNLOAD, rel, size=r_entry.size, conflict=True, note="冲突：保留 NAS 版本并覆盖本地")
            )
        else:  # 两侧都保留
            stamp = time.strftime("%Y%m%d-%H%M%S")
            stem, dot, suffix = rel.rpartition(".")
            if dot and "/" not in suffix and len(suffix) <= 12:
                target = "%s (NAS 冲突副本 %s).%s" % (stem, stamp, suffix)
            else:
                target = "%s (NAS 冲突副本 %s)" % (rel, stamp)
            ops.append(
                SyncOp(
                    OP_DOWNLOAD,
                    rel,
                    size=r_entry.size,
                    conflict=True,
                    note="冲突：NAS 版本另存为本地副本",
                    target_rel=target,
                )
            )
            ops.append(
                SyncOp(OP_UPLOAD, rel, size=l_entry.size, note="冲突：本地版本写回 NAS")
            )

    def _plan_only_local(
        self,
        task: cfg.Task,
        rel: str,
        entry: LocalEntry,
        base: Optional[Baseline],
        ops: List[SyncOp],
        adopt: List[Baseline],
        *,
        changed: bool,
    ) -> None:
        """本地存在、NAS 端缺失。"""
        is_dir = entry.kind == "dir"
        now = int(time.time())
        if base is None:
            if task.mode == cfg.MODE_DOWNLOAD:
                return  # 仅下载模式：忽略本地新增，不删除也不上传
            ops.append(
                SyncOp(
                    OP_MKDIR_REMOTE if is_dir else OP_UPLOAD,
                    rel,
                    size=entry.size,
                    is_dir=is_dir,
                    note="本地新增",
                )
            )
            return
        if task.mode == cfg.MODE_UPLOAD:
            ops.append(
                SyncOp(
                    OP_MKDIR_REMOTE if is_dir else OP_UPLOAD,
                    rel,
                    size=entry.size,
                    is_dir=is_dir,
                    note="NAS 端缺失，按本地恢复",
                )
            )
            return
        if task.mode == cfg.MODE_DOWNLOAD:
            if task.delete_propagation:
                ops.append(SyncOp(OP_DELETE_LOCAL, rel, is_dir=is_dir, note="仅下载模式：NAS 端已删除"))
            else:
                adopt.append(Baseline(path=rel, kind="orphan", updated=now))
            return
        # 双向
        if changed:
            if task.conflict == cfg.CONFLICT_REMOTE:
                ops.append(SyncOp(OP_DELETE_LOCAL, rel, is_dir=is_dir, note="冲突：NAS 端已删除，按 NAS 为准"))
            else:
                ops.append(
                    SyncOp(
                        OP_MKDIR_REMOTE if is_dir else OP_UPLOAD,
                        rel,
                        size=entry.size,
                        is_dir=is_dir,
                        conflict=True,
                        note="冲突：NAS 端已删除，按本地恢复",
                    )
                )
            return
        if task.delete_propagation:
            ops.append(SyncOp(OP_DELETE_LOCAL, rel, is_dir=is_dir, note="NAS 端的删除操作同步到本地"))
        else:
            adopt.append(Baseline(path=rel, kind="orphan", updated=now))

    def _plan_only_remote(
        self,
        task: cfg.Task,
        rel: str,
        entry: Resource,
        base: Optional[Baseline],
        ops: List[SyncOp],
        adopt: List[Baseline],
        *,
        changed: bool,
    ) -> None:
        """NAS 端存在、本地缺失。"""
        is_dir = entry.is_dir
        now = int(time.time())
        if base is None:
            if task.mode == cfg.MODE_UPLOAD:
                return  # 仅上传模式：忽略 NAS 端新增
            ops.append(
                SyncOp(
                    OP_MKDIR_LOCAL if is_dir else OP_DOWNLOAD,
                    rel,
                    size=entry.size,
                    is_dir=is_dir,
                    note="NAS 端新增",
                )
            )
            return
        if task.mode == cfg.MODE_DOWNLOAD:
            ops.append(
                SyncOp(
                    OP_MKDIR_LOCAL if is_dir else OP_DOWNLOAD,
                    rel,
                    size=entry.size,
                    is_dir=is_dir,
                    note="NAS 端已恢复",
                )
            )
            return
        if task.mode == cfg.MODE_UPLOAD:
            if task.delete_propagation:
                ops.append(SyncOp(OP_DELETE_REMOTE, rel, is_dir=is_dir, note="本地删除同步到 NAS"))
            else:
                adopt.append(Baseline(path=rel, kind="orphan", updated=now))
            return
        if changed:
            if task.conflict == cfg.CONFLICT_LOCAL:
                ops.append(SyncOp(OP_DELETE_REMOTE, rel, is_dir=is_dir, note="冲突：本地已删除，按本地为准"))
            else:
                ops.append(
                    SyncOp(
                        OP_MKDIR_LOCAL if is_dir else OP_DOWNLOAD,
                        rel,
                        size=entry.size,
                        is_dir=is_dir,
                        conflict=True,
                        note="冲突：本地已删除，按 NAS 恢复",
                    )
                )
            return
        if task.delete_propagation:
            ops.append(SyncOp(OP_DELETE_REMOTE, rel, is_dir=is_dir, note="本地的删除操作同步到 NAS"))
        else:
            adopt.append(Baseline(path=rel, kind="orphan", updated=now))

    def _plan_type_conflict(
        self, task: cfg.Task, rel: str, l_entry: LocalEntry, r_entry: Resource, ops: List[SyncOp]
    ) -> None:
        if task.conflict == cfg.CONFLICT_REMOTE and task.mode != cfg.MODE_UPLOAD:
            ops.append(
                SyncOp(OP_DELETE_LOCAL, rel, is_dir=(l_entry.kind == "dir"), note="类型冲突：以 NAS 为准")
            )
            ops.append(
                SyncOp(
                    OP_MKDIR_LOCAL if r_entry.is_dir else OP_DOWNLOAD,
                    rel,
                    is_dir=r_entry.is_dir,
                    size=r_entry.size,
                    conflict=True,
                    note="类型冲突：以 NAS 为准",
                )
            )
        else:
            ops.append(
                SyncOp(OP_DELETE_REMOTE, rel, is_dir=r_entry.is_dir, note="类型冲突：以本地为准")
            )
            if l_entry.kind == "dir":
                ops.append(SyncOp(OP_MKDIR_REMOTE, rel, is_dir=True))
            else:
                ops.append(
                    SyncOp(OP_UPLOAD, rel, size=l_entry.size, conflict=True, note="类型冲突：以本地为准")
                )

    # ------------------------------------------------------------------ 执行
    def execute(self, task: cfg.Task, client: WebDAVClient, ops: List[SyncOp], result: SyncResult) -> None:
        bucket_down = util.TokenBucket(task.download_bps)
        bucket_up = util.TokenBucket(task.upload_bps)
        root = Path(task.local_path)
        remote_root = util.join_remote(self.config.server.root, task.remote_path)

        mkdirs = [op for op in ops if op.kind in (OP_MKDIR_LOCAL, OP_MKDIR_REMOTE)]
        mkdirs.sort(key=lambda op: op.rel.count("/"))
        transfers = [op for op in ops if op.kind in (OP_UPLOAD, OP_DOWNLOAD)]
        deletes = [op for op in ops if op.kind in (OP_DELETE_LOCAL, OP_DELETE_REMOTE)]
        deletes.sort(key=lambda op: op.rel.count("/"), reverse=True)

        done_files = 0
        total_files = len(transfers)

        for op in mkdirs:
            self._check_cancel()
            try:
                if op.kind == OP_MKDIR_LOCAL:
                    util.ensure_dir(util.safe_local_path(root, op.rel))
                else:
                    client.makedirs(util.join_remote(remote_root, op.rel))
            except (OSError, WebDAVError) as exc:
                self._record_error(task, result, op, exc)

        for op in transfers:
            self._check_cancel()
            done_files += 1
            self._emit(
                phase="transfer",
                path=op.rel,
                done_files=done_files,
                total_files=total_files,
                op=op.kind,
            )
            try:
                if op.kind == OP_UPLOAD:
                    self._do_upload(task, client, root, remote_root, op, result, bucket_up)
                else:
                    self._do_download(task, client, root, remote_root, op, result, bucket_down)
                self.store.history_add(task.id, op.kind, op.rel, size=op.size, result="ok", message=op.note)
                if op.conflict:
                    self._record_conflict(task, op, result)
            except TaskCancelled:
                raise
            except (WebDAVError, OSError) as exc:
                if isinstance(exc, WebDAVError) and exc.status == 401:
                    raise
                self._record_error(task, result, op, exc)

        for op in deletes:
            self._check_cancel()
            try:
                if op.kind == OP_DELETE_LOCAL:
                    self._do_delete_local(task, root, op, result)
                else:
                    self._do_delete_remote(task, client, remote_root, op, result)
                if op.conflict:
                    self._record_conflict(task, op, result)
            except TaskCancelled:
                raise
            except (WebDAVError, OSError) as exc:
                self._record_error(task, result, op, exc)

        self._emit(phase="done", done_files=total_files, total_files=total_files, force=True)

    def _record_conflict(self, task: cfg.Task, op: SyncOp, result: SyncResult) -> None:
        result.conflicts += 1
        self.store.conflict_add(task.id, op.rel, kind="modify", note=op.note, status="resolved")

    def _record_error(self, task: cfg.Task, result: SyncResult, op: SyncOp, exc: Exception) -> None:
        message = "%s %s 失败：%s" % (op.label, op.rel, exc)
        self.log.error(message)
        if len(result.errors) < MAX_ERRORS_KEPT:
            result.errors.append(message)
        self.store.history_add(task.id, op.kind, op.rel, size=op.size, result="error", message=str(exc))

    # ------------------------------------------------------------------ 单文件操作
    def _do_upload(
        self,
        task: cfg.Task,
        client: WebDAVClient,
        root: Path,
        remote_root: str,
        op: SyncOp,
        result: SyncResult,
        bucket: util.TokenBucket,
    ) -> None:
        local_path = util.safe_local_path(root, op.rel)
        if not local_path.exists():
            return
        remote_path = util.join_remote(remote_root, op.rel)
        written = 0
        etag = ""
        last_error: Optional[Exception] = None
        for attempt in range(3):
            try:
                written, etag = client.put_file(
                    local_path,
                    remote_path,
                    progress=self._progress_cb(op, "upload"),
                    bucket=bucket,
                    cancel=self.cancel,
                )
                last_error = None
                break
            except InterruptedError:
                raise TaskCancelled()
            except (WebDAVError, OSError) as exc:
                last_error = exc
                if isinstance(exc, WebDAVError) and not exc.retryable:
                    break
                time.sleep(0.5 * (attempt + 1))
        if last_error is not None:
            raise last_error
        stat = local_path.stat()
        remote_mtime = int(stat.st_mtime)
        if not etag:
            info = client.stat(remote_path)
            if info is not None:
                etag = info.etag
                remote_mtime = int(info.mtime or stat.st_mtime)
        self.store.baseline_upsert(
            task.id,
            [
                Baseline(
                    path=op.rel,
                    kind="file",
                    l_size=stat.st_size,
                    l_mtime=stat.st_mtime_ns,
                    r_etag=etag,
                    r_size=written,
                    r_mtime=remote_mtime,
                    updated=int(time.time()),
                )
            ],
        )
        result.uploaded += 1
        result.bytes_up += written
        self._done_bytes += written

    def _do_download(
        self,
        task: cfg.Task,
        client: WebDAVClient,
        root: Path,
        remote_root: str,
        op: SyncOp,
        result: SyncResult,
        bucket: util.TokenBucket,
    ) -> None:
        remote_path = util.join_remote(remote_root, op.rel)
        target_rel = op.target_rel or op.rel
        local_path = util.safe_local_path(root, target_rel)
        util.ensure_dir(local_path.parent)
        if op.target_rel and local_path.exists():
            target_rel = self._free_conflict_name(root, target_rel)
            local_path = util.safe_local_path(root, target_rel)
        if op.is_dir:
            util.ensure_dir(local_path)
            result.downloaded += 1
            return
        if local_path.exists() and not op.target_rel:
            self._backup_local(task, op.rel)
        size = 0
        etag = ""
        mtime = 0.0
        last_error: Optional[Exception] = None
        for attempt in range(3):
            try:
                size, etag, mtime = client.get_file(
                    remote_path,
                    local_path,
                    progress=self._progress_cb(op, "download"),
                    bucket=bucket,
                    cancel=self.cancel,
                    total_hint=op.size,
                )
                last_error = None
                break
            except InterruptedError:
                raise TaskCancelled()
            except (WebDAVError, OSError) as exc:
                last_error = exc
                if isinstance(exc, WebDAVError) and not exc.retryable:
                    break
                time.sleep(0.5 * (attempt + 1))
        if last_error is not None:
            raise last_error
        stat = local_path.stat()
        if not etag:
            info = client.stat(remote_path)
            if info is not None:
                etag = info.etag
                mtime = info.mtime or mtime
        if not op.target_rel:
            self.store.baseline_upsert(
                task.id,
                [
                    Baseline(
                        path=op.rel,
                        kind="file",
                        l_size=stat.st_size,
                        l_mtime=stat.st_mtime_ns,
                        r_etag=etag,
                        r_size=size,
                        r_mtime=int(mtime or time.time()),
                        updated=int(time.time()),
                    )
                ],
            )
        result.downloaded += 1
        result.bytes_down += size
        self._done_bytes += size

    def _do_delete_local(self, task: cfg.Task, root: Path, op: SyncOp, result: SyncResult) -> None:
        target = util.safe_local_path(root, op.rel)
        if target.exists() or target.is_symlink():
            if op.is_dir or target.is_dir():
                self._backup_tree(task, op.rel)
                shutil.rmtree(str(target))
            else:
                self._backup_local(task, op.rel)
                target.unlink()
        self.store.baseline_delete(task.id, [op.rel])
        result.deleted_local += 1
        self.store.history_add(task.id, OP_DELETE_LOCAL, op.rel, result="ok", message=op.note)

    def _do_delete_remote(
        self, task: cfg.Task, client: WebDAVClient, remote_root: str, op: SyncOp, result: SyncResult
    ) -> None:
        remote_path = util.join_remote(remote_root, op.rel)
        try:
            client.delete(remote_path)
        except WebDAVError as exc:
            if exc.status != 404:
                raise
        self.store.baseline_delete(task.id, [op.rel])
        result.deleted_remote += 1
        self.store.history_add(task.id, OP_DELETE_REMOTE, op.rel, result="ok", message=op.note)

    # ------------------------------------------------------------------ 版本与冲突副本
    def _versions_root(self) -> Path:
        return util.app_paths()["versions"]

    def _backup_local(self, task: cfg.Task, rel: str) -> None:
        if not task.keep_versions:
            return
        source = util.safe_local_path(Path(task.local_path), rel)
        if not source.is_file():
            return
        try:
            if source.stat().st_size > 512 * 1024 * 1024:
                return
        except OSError:
            return
        target_dir = self._versions_root() / task.id / Path(*rel.split("/"))
        util.ensure_dir(target_dir)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = target_dir / ("%s_%s" % (stamp, source.name))
        counter = 1
        while target.exists():
            target = target_dir / ("%s_%d_%s" % (stamp, counter, source.name))
            counter += 1
        try:
            shutil.copy2(str(source), str(target))
            self._prune_versions(task, Path(*rel.split("/")))
        except OSError as exc:
            self.log.warning("备份本地文件失败 %s：%s", rel, exc)

    def _backup_tree(self, task: cfg.Task, rel: str) -> None:
        if not task.keep_versions:
            return
        source = util.safe_local_path(Path(task.local_path), rel)
        if not source.is_dir():
            return
        target = self._versions_root() / task.id / Path(*rel.split("/"))
        util.ensure_dir(target.parent)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        target = target.parent / ("%s_%s" % (stamp, target.name))
        try:
            shutil.copytree(str(source), str(target), symlinks=True)
        except OSError as exc:
            self.log.warning("备份目录失败 %s：%s", rel, exc)

    def _prune_versions(self, task: cfg.Task, rel_dir: Path) -> None:
        max_versions = max(0, int(self.config.general.max_versions))
        days = max(0, int(self.config.general.version_days))
        directory = self._versions_root() / task.id / rel_dir
        if not directory.is_dir():
            return
        files = sorted(
            (p for p in directory.iterdir() if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        cutoff = time.time() - days * 86400 if days else 0
        for index, path in enumerate(files):
            try:
                too_many = max_versions and index >= max_versions
                too_old = cutoff and path.stat().st_mtime < cutoff
                if too_many or too_old:
                    path.unlink()
            except OSError:
                pass

    def _free_conflict_name(self, root: Path, rel: str) -> str:
        candidate = rel
        counter = 1
        while util.safe_local_path(root, candidate).exists():
            stem, dot, suffix = rel.rpartition(".")
            if dot and len(suffix) <= 12:
                candidate = "%s (%d).%s" % (stem, counter, suffix)
            else:
                candidate = "%s (%d)" % (rel, counter)
            counter += 1
            if counter > 100:
                break
        return candidate

    def _progress_cb(self, op: SyncOp, phase: str):
        def callback(done: int, total: int) -> None:
            self._emit(
                phase="transfer",
                op=phase,
                path=op.rel,
                file_done=done,
                file_total=total,
                done_bytes=self._done_bytes + done,
                total_bytes=max(self._total_bytes, self._done_bytes + done),
            )

        return callback
