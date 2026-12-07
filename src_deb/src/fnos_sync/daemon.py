"""后台守护进程：调度同步任务，并通过本地套接字向 GUI/CLI 提供服务。

设计要点：
- 单实例：通过 ``run/daemon.lock`` 文件锁避免重复启动；
- 调度：每秒检查一次到期任务，丢进固定大小线程池，同一任务不会并发执行；
- 热加载：配置文件变更后自动重新读取，界面改完设置无需重启；
- IPC：Unix Socket 上的「一行一个 JSON」协议，权限 0600，仅本用户可连。
"""

from __future__ import annotations

import json
import hashlib
import os
import socket
import socketserver
import threading
import time
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, Optional

from . import __version__, config as cfg, desktop, schedule as sync_schedule, util
from .engine import SyncEngine, SyncResult
from .store import StateStore


class DaemonError(Exception):
    pass


class _Handler(socketserver.StreamRequestHandler):
    """每个连接一行 JSON 请求、一行 JSON 响应（支持长连接多次调用）。"""

    def handle(self) -> None:
        daemon: "SyncDaemon" = self.server.daemon  # type: ignore[attr-defined]
        while True:
            line = self.rfile.readline()
            if not line:
                return
            line = line.strip()
            if not line:
                continue
            request_id = None
            try:
                payload = json.loads(line.decode("utf-8"))
                request_id = payload.get("id")
                cmd = str(payload.get("cmd") or "")
                params = payload.get("params") or {}
                result = daemon.dispatch(cmd, params)
                response = {"id": request_id, "ok": True, "result": result}
            except Exception as exc:  # noqa: BLE001 - 协议层统一兜底
                daemon.log.warning("IPC 命令失败：%s", exc)
                response = {"id": request_id, "ok": False, "error": str(exc)}
            try:
                self.wfile.write((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()
            except OSError:
                return


try:  # Windows 上部分 Python 构建没有 UnixStreamServer
    class _ThreadingUnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):  # type: ignore[misc]
        daemon_threads = True
        allow_reuse_address = True
except (AttributeError, TypeError):  # pragma: no cover
    _ThreadingUnixServer = None  # type: ignore[assignment]


class _ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


class SyncDaemon:
    def __init__(self, config_path: Optional[Path] = None, *, logger=None):
        self.config_path = Path(config_path) if config_path else util.config_file()
        self.config = cfg.AppConfig.load(self.config_path)
        self.log = logger or util.setup_logging(self.config.general.log_level)
        self.store = StateStore()
        self.started_at = time.time()
        self.paused = False
        self._lock = threading.RLock()
        self._progress: Dict[str, Dict[str, Any]] = {}
        self._futures: Dict[str, Future] = {}
        self._cancel_events: Dict[str, threading.Event] = {}
        self.server_status: Dict[str, Any] = {}
        self._server: Optional[socketserver.BaseServer] = None
        self._stop = threading.Event()
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, min(8, self.config.general.concurrency)),
            thread_name_prefix="sync",
        )
        self._config_mtime = self._stat_mtime()
        self._lock_handle = None
        self._port_file = util.app_paths()["runtime"] / "daemon.port"
        self._scheduler_thread: Optional[threading.Thread] = None
        self._probe_lock = threading.Lock()
        self._last_probe = 0.0
        self._local_sig: Dict[str, str] = {}
        self._local_checked: Dict[str, float] = {}

    # ------------------------------------------------------------------ 生命周期
    def _stat_mtime(self) -> float:
        try:
            return self.config_path.stat().st_mtime
        except OSError:
            return 0.0

    def acquire_single_instance(self) -> bool:
        lock_path = util.app_paths()["runtime"] / "daemon.lock"
        util.ensure_private_dir(lock_path.parent)
        handle = open(str(lock_path), "w+")
        try:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except ImportError:  # 非 POSIX 平台（仅开发调试用）
            pass
        except OSError:
            handle.close()
            return False
        handle.seek(0)
        handle.truncate()
        handle.write(str(os.getpid()))
        handle.flush()
        self._lock_handle = handle
        return True

    def start(self) -> None:
        if not self.acquire_single_instance():
            raise DaemonError("已有飞牛同步进程在运行")
        self._start_server()
        self._scheduler_thread = threading.Thread(target=self._scheduler_loop, name="scheduler", daemon=True)
        self._scheduler_thread.start()
        self.log.info("飞牛同步守护进程启动，PID=%s，版本 %s", os.getpid(), __version__)
        self._write_state("running")
        self._probe_server_async()
        try:
            while not self._stop.is_set():
                self._stop.wait(0.5)
        finally:
            self.shutdown()

    def stop(self) -> None:
        self._stop.set()

    def shutdown(self) -> None:
        self.log.info("飞牛同步守护进程退出")
        self._stop.set()
        with self._lock:
            for event in self._cancel_events.values():
                event.set()
        self._executor.shutdown(wait=False)
        if self._server is not None:
            try:
                self._server.shutdown()
                self._server.server_close()
            except Exception:
                pass
            self._server = None
        try:
            if util.socket_path().exists():
                util.socket_path().unlink()
        except OSError:
            pass
        try:
            if self._port_file.exists():
                self._port_file.unlink()
        except OSError:
            pass
        try:
            self.store.close()
        except Exception:
            pass
        self._write_state("stopped")
        if self._lock_handle is not None:
            try:
                self._lock_handle.close()
            except OSError:
                pass

    def _write_state(self, value: str) -> None:
        try:
            util.atomic_write_text(
                util.app_paths()["runtime"] / "daemon.state",
                json.dumps({"state": value, "pid": os.getpid(), "ts": int(time.time())}),
                mode=0o600,
            )
        except OSError:
            pass

    # ------------------------------------------------------------------ IPC 服务
    def _start_server(self) -> None:
        sock_path = util.socket_path()
        try:
            if sock_path.exists():
                sock_path.unlink()
        except OSError:
            pass
        if hasattr(socket, "AF_UNIX") and _ThreadingUnixServer is not None:
            try:
                server = _ThreadingUnixServer(str(sock_path), _Handler)
                try:
                    os.chmod(str(sock_path), 0o600)
                except OSError:
                    pass
                self._server = server
                self._server.daemon = self  # type: ignore[attr-defined]
                threading.Thread(target=server.serve_forever, name="ipc", daemon=True).start()
                return
            except OSError as exc:
                self.log.warning("Unix Socket 不可用，回退到 TCP：%s", exc)
        server = _ThreadingTCPServer(("127.0.0.1", 0), _Handler)
        self._server = server
        self._server.daemon = self  # type: ignore[attr-defined]
        port = server.server_address[1]
        util.atomic_write_text(self._port_file, str(port), mode=0o600)
        threading.Thread(target=server.serve_forever, name="ipc", daemon=True).start()

    # ------------------------------------------------------------------ 调度
    def _scheduler_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception:  # pragma: no cover - 调度器不应崩溃
                self.log.exception("调度循环异常")
            self._stop.wait(1.0)

    def _tick(self) -> None:
        self._maybe_reload_config()
        if self.config.server.configured and time.time() - self._last_probe > 120:
            self._probe_server_async()
        if self.paused:
            return
        now = time.time()
        states = self.store.state_all()
        for task in list(self.config.tasks):
            if not task.enabled or task.paused:
                continue
            if not self._server_ready(task):
                continue
            with self._lock:
                future = self._futures.get(task.id)
                if future is not None and not future.done():
                    continue
            state = states.get(task.id, {})
            interval = max(5, int(self.config.general.local_check_interval))
            if now - self._local_checked.get(task.id, 0) < interval:
                continue
            self._local_checked[task.id] = now
            signature = self._local_signature(task)
            previous = self._local_sig.get(task.id)
            self._local_sig[task.id] = signature
            local_changed = previous is not None and signature != previous
            if local_changed:
                self.log.info("检测到任务「%s」本地有变化，立即同步并重新计时", task.name)
                self.store.schedule_reset(task.id, int(now))
                self.launch(task, manual=False)
                continue

            last_activity, auto_synced = self.store.schedule_get(task.id)
            if not last_activity:
                # 首次观察：开始计时；从未运行过的任务先跑一次初始同步
                self.store.schedule_reset(task.id, int(now))
                if not state.get("last_run"):
                    self.launch(task, manual=False)
                continue
            _rule, expected = sync_schedule.expected_count(task.schedule, now - last_activity)
            if expected > auto_synced:
                if self.launch(task, manual=False):
                    self.store.schedule_set_auto(task.id, expected)
                    self.log.info("任务「%s」空闲调度触发（第 %d 次自动检查）", task.name, expected)

    def _server_ready(self, task: cfg.Task) -> bool:
        return self.config.server.configured and bool(self.config.server.username)

    def _local_signature(self, task: cfg.Task) -> str:
        """只扫描本地元数据（相对路径/大小/mtime），不访问 NAS。"""
        root = Path(task.local_path)
        excludes = task.all_excludes()
        digest = hashlib.sha1()
        if not root.is_dir():
            return ""
        stack = [("", root)]
        while stack:
            prefix, directory = stack.pop()
            try:
                entries = list(os.scandir(str(directory)))
            except OSError:
                continue
            for entry in entries:
                name = entry.name
                rel = (prefix + "/" + name) if prefix else name
                if name.startswith(util.TEMP_PREFIX) or util.match_any(rel, excludes):
                    continue
                try:
                    if entry.is_symlink():
                        continue
                    stat = entry.stat(follow_symlinks=False)
                    digest.update(("%s\0%d\0%d\n" % (rel, stat.st_size, stat.st_mtime_ns)).encode("utf-8", "replace"))
                    if entry.is_dir(follow_symlinks=False):
                        stack.append((rel, Path(entry.path)))
                except OSError:
                    continue
        return digest.hexdigest()

    def _maybe_reload_config(self) -> None:
        mtime = self._stat_mtime()
        if mtime <= self._config_mtime:
            return
        try:
            fresh = cfg.AppConfig.load(self.config_path)
        except cfg.ConfigError as exc:
            self.log.warning("配置无法加载，继续使用旧配置：%s", exc)
            return
        with self._lock:
            self.config = fresh
            self._config_mtime = mtime
        self.log.info("检测到配置变更，已热加载（%d 个任务）", len(fresh.tasks))

    def launch(self, task: cfg.Task, manual: bool = True) -> bool:
        with self._lock:
            existing = self._futures.get(task.id)
            if existing is not None and not existing.done():
                if manual:
                    self._progress[task.id] = {"phase": "queued", "message": "已排队"}
                return False
            cancel = threading.Event()
            self._cancel_events[task.id] = cancel
            self._progress[task.id] = {"phase": "starting", "message": "准备同步"}
            future = self._executor.submit(self._run_task, task, cancel)
            self._futures[task.id] = future
            return True

    def _run_task(self, task: cfg.Task, cancel: threading.Event) -> SyncResult:
        snapshot = self.config.clone()
        engine = SyncEngine(
            snapshot,
            self.store,
            logger=self.log,
            progress=lambda payload: self._on_progress(task.id, payload),
            cancel=cancel,
        )
        self.log.info("开始同步任务「%s」(%s)", task.name, task.mode_label)
        result = engine.sync_task(task)
        now = int(time.time())
        next_run = 0
        self.store.state_set(
            task.id,
            last_run=now,
            last_result=result.status,
            last_error=(result.errors[0] if result.errors else ""),
            next_run=next_run,
            files=result.uploaded + result.downloaded,
            bytes=result.bytes_up + result.bytes_down,
            duration=round(result.duration, 3),
            detail=result.to_dict(),
        )
        with self._lock:
            self._progress[task.id] = {
                "phase": "idle" if result.status in ("ok", "partial") else result.status,
                "done": result.uploaded + result.downloaded,
                "message": result.message,
            }
        self.log.info(
            "任务「%s」结束：%s（上传 %d，下载 %d，冲突 %d）",
            task.name,
            result.message,
            result.uploaded,
            result.downloaded,
            result.conflicts,
        )
        if self.config.general.notify and (result.changed or result.errors):
            if result.errors:
                desktop.notify("飞牛同步：%s 同步失败" % task.name, result.errors[0][:200])
            else:
                desktop.notify("%s 同步完成" % task.name, result.message)
        return result

    def _on_progress(self, task_id: str, payload: Dict[str, Any]) -> None:
        with self._lock:
            self._progress[task_id] = dict(payload)

    # ------------------------------------------------------------------ 状态
    def status(self) -> Dict[str, Any]:
        states = self.store.state_all()
        with self._lock:
            progress = {key: dict(value) for key, value in self._progress.items()}
            running = {
                task_id: not future.done() for task_id, future in self._futures.items()
            }
        tasks = []
        for task in self.config.tasks:
            state = states.get(task.id, {})
            last_activity, auto_synced = self.store.schedule_get(task.id)
            next_due = sync_schedule.next_due_at(task.schedule, last_activity, auto_synced, time.time())
            tasks.append(
                {
                    "id": task.id,
                    "name": task.name,
                    "local_path": task.local_path,
                    "remote_path": task.remote_path,
                    "mode": task.mode,
                    "mode_label": task.mode_label,
                    "conflict": task.conflict,
                    "conflict_label": task.conflict_label,
                    "enabled": task.enabled,
                    "paused": task.paused,
                    "interval": task.interval,
                    "schedule": [dict(item) for item in task.schedule],
                    "last_activity": last_activity,
                    "auto_synced": auto_synced,
                    "next_due": int(next_due or 0),
                    "delete_propagation": task.delete_propagation,
                    "excludes": task.excludes,
                    "exclude_hidden": task.exclude_hidden,
                    "min_size": task.min_size,
                    "max_size": task.max_size,
                    "agent_root": task.agent_root,
                    "keep_versions": task.keep_versions,
                    "bandwidth_kbps": task.bandwidth_kbps,
                    "upload_bps": task.upload_bps,
                    "download_bps": task.download_bps,
                    "running": bool(running.get(task.id)),
                    "progress": progress.get(task.id, {}),
                    "last_run": state.get("last_run", 0),
                    "last_result": state.get("last_result", ""),
                    "last_error": state.get("last_error", ""),
                    "next_run": state.get("next_run", 0),
                    "files": state.get("files", 0),
                    "bytes": state.get("bytes", 0),
                    "duration": state.get("duration", 0),
                    "detail": state.get("detail", {}),
                }
            )
        return {
            "version": __version__,
            "pid": os.getpid(),
            "started_at": self.started_at,
            "uptime": int(time.time() - self.started_at),
            "paused": self.paused,
            "daemon": "running",
            "server": {
                "url": self.config.server.url,
                "username": self.config.server.username,
                "configured": self.config.server.configured,
                "status": self.server_status,
            },
            "tasks": tasks,
            "conflicts": self.store.conflict_count(),
            "stats": self.store.stats(),
            "general": self.config.general.to_dict(),
            "socket": str(util.socket_path()),
        }

    # ------------------------------------------------------------------ 命令分发
    def dispatch(self, cmd: str, params: Dict[str, Any]) -> Any:
        handler = getattr(self, "_cmd_" + cmd.replace(".", "_"), None)
        if handler is None:
            raise DaemonError("未知命令：%s" % cmd)
        return handler(**(params or {}))

    def _cmd_ping(self, **_: Any) -> Dict[str, Any]:
        return {"pong": True, "version": __version__, "pid": os.getpid()}

    def _cmd_status(self, **_: Any) -> Dict[str, Any]:
        return self.status()

    def _cmd_task_list(self, **_: Any) -> Any:
        return self.status()["tasks"]

    def _task_from_params(self, data: Dict[str, Any]) -> cfg.Task:
        task = cfg.Task.from_dict(data)
        errors = task.validate()
        if errors:
            raise DaemonError("；".join(errors))
        return task

    def _cmd_task_add(self, task: Optional[Dict[str, Any]] = None, test: bool = True, **_: Any) -> Dict[str, Any]:
        new_task = self._task_from_params(task or {})
        with self._lock:
            existing = self.config.get_task(new_task.id)
            if existing is not None:
                raise DaemonError("任务已存在：%s" % new_task.name)
            self.config.add_task(new_task)
            self.config.save()
        return {"task": new_task.to_dict()}

    def _cmd_task_update(self, task: Optional[Dict[str, Any]] = None, **_: Any) -> Dict[str, Any]:
        updated = self._task_from_params(task or {})
        with self._lock:
            if self.config.get_task(updated.id) is None:
                raise DaemonError("任务不存在：%s" % updated.id)
            self.config.update_task(updated)
            self.config.save()
        return {"task": updated.to_dict()}

    def _cmd_task_remove(self, id: str = "", forget: bool = True, **_: Any) -> Dict[str, Any]:
        with self._lock:
            removed = self.config.remove_task(id)
            if not removed:
                raise DaemonError("任务不存在：%s" % id)
            self.config.save()
        if forget:
            self.store.forget_task(id)
        return {"removed": True}

    def _cmd_task_run(self, id: str = "", **_: Any) -> Dict[str, Any]:
        with self._lock:
            targets = list(self.config.tasks) if id in ("", "all", "*") else [self.config.get_task(id)]
        launched = []
        for task in [t for t in targets if t is not None]:
            if self.launch(task, manual=True):
                self.store.schedule_reset(task.id)
                launched.append(task.id)
        if not launched:
            raise DaemonError("没有可执行的任务（可能正在同步中）")
        return {"launched": launched}

    def _cmd_task_cancel(self, id: str = "", **_: Any) -> Dict[str, Any]:
        with self._lock:
            event = self._cancel_events.get(id)
            if event is None:
                raise DaemonError("任务未在运行：%s" % id)
            event.set()
        return {"cancelled": id}

    def _cmd_task_pause(self, id: str = "", **_: Any) -> Dict[str, Any]:
        with self._lock:
            task = self.config.get_task(id)
            if task is None:
                raise DaemonError("任务不存在：%s" % id)
            task.paused = True
            self.config.save()
        self.store.state_set(task.id, next_run=0)
        self.log.info("任务「%s」已暂停自动同步", task.name)
        return {"id": task.id, "paused": True}

    def _cmd_task_resume(self, id: str = "", **_: Any) -> Dict[str, Any]:
        with self._lock:
            task = self.config.get_task(id)
            if task is None:
                raise DaemonError("任务不存在：%s" % id)
            task.paused = False
            self.config.save()
        self.store.state_set(task.id, next_run=0)
        self.log.info("任务「%s」已恢复自动同步", task.name)
        return {"id": task.id, "paused": False}

    def _cmd_task_test(self, task: Optional[Dict[str, Any]] = None, **_: Any) -> Dict[str, Any]:
        probe = self._task_from_params(task or {})
        engine = SyncEngine(self.config, self.store, logger=self.log)
        return engine.sync_task(probe, dry_run=True).to_dict()

    def _cmd_task_clear_state(self, id: str = "", **_: Any) -> Dict[str, Any]:
        self.store.baseline_clear(id)
        self.store.schedule_reset(id)
        return {"cleared": id}

    def _cmd_pause(self, **_: Any) -> Dict[str, Any]:
        self.paused = True
        return {"paused": True}

    def _cmd_resume(self, **_: Any) -> Dict[str, Any]:
        self.paused = False
        return {"paused": False}

    def _cmd_config_get(self, **_: Any) -> Dict[str, Any]:
        return {
            "server": self.config.server.redacted(),
            "general": self.config.general.to_dict(),
            "version": __version__,
        }

    def _cmd_config_set_server(
        self,
        url: str = "",
        username: str = "",
        password: Optional[str] = None,
        verify_tls: Optional[bool] = None,
        timeout: Optional[int] = None,
        root: Optional[str] = None,
        agent_url: Optional[str] = None,
        agent_token: Optional[str] = None,
        test: bool = True,
        **_: Any,
    ) -> Dict[str, Any]:
        with self._lock:
            server = self.config.server
            if url:
                server.url = url.strip().rstrip("/")
            if username:
                server.username = username.strip()
            if password is not None:
                server.set_password(password)
            if verify_tls is not None:
                server.verify_tls = bool(verify_tls)
            if timeout is not None:
                server.timeout = int(timeout)
            if root is not None:
                server.root = util.normalize_remote(root)
            if agent_url is not None:
                server.agent_url = agent_url.strip().rstrip("/")
            if agent_token is not None:
                server.set_agent_token(agent_token)
            self.config.save()
        result: Dict[str, Any] = {"server": self.config.server.redacted()}
        if test:
            probe = self.test_server()
            self.server_status = probe
            result["test"] = probe
        return result

    def _cmd_config_set_general(self, general: Optional[Dict[str, Any]] = None, **_: Any) -> Dict[str, Any]:
        with self._lock:
            merged = cfg.General.from_dict({**self.config.general.to_dict(), **(general or {})})
            self.config.general = merged
            self.config.save()
            desktop.set_autostart(merged.autostart)
        return {"general": merged.to_dict()}

    def test_server(self) -> Dict[str, Any]:
        try:
            engine = SyncEngine(self.config, self.store, logger=self.log)
            probe = engine.test_server()
        except Exception as exc:  # noqa: BLE001
            probe = {"ok": False, "error": str(exc), "url": self.config.server.url}
        self.server_status = probe
        self._last_probe = time.time()
        return probe

    def _probe_server_async(self) -> None:
        """后台探测 NAS 连接，避免阻塞启动或状态查询。"""
        if not self.config.server.configured:
            return
        if not self._probe_lock.acquire(False):
            return
        self._last_probe = time.time()

        def run() -> None:
            try:
                self.test_server()
            finally:
                self._probe_lock.release()

        threading.Thread(target=run, name="probe", daemon=True).start()

    def _cmd_server_test(self, **_: Any) -> Dict[str, Any]:
        return self.test_server()

    def _cmd_conflicts_list(self, status: str = "open", limit: int = 200, **_: Any) -> Any:
        return self.store.conflict_list(status=status, limit=limit)

    def _cmd_conflicts_resolve(self, id: int = 0, action: str = "ack", **_: Any) -> Dict[str, Any]:
        conflict = self.store.conflict_get(int(id))
        if conflict is None:
            raise DaemonError("冲突记录不存在：%s" % id)
        note = ""
        if action in ("local", "remote") and conflict.get("status") == "open":
            task = self.config.get_task(conflict["task_id"])
            if task is None:
                raise DaemonError("关联任务已删除")
            note = self._apply_conflict_choice(task, conflict, action)
        self.store.conflict_resolve(int(id), "resolved", note)
        return {"resolved": True, "note": note}

    def _apply_conflict_choice(self, task: cfg.Task, conflict: Dict[str, Any], action: str) -> str:
        local_path = Path(conflict.get("local_path") or "")
        remote_path = conflict.get("remote_path") or ""
        if not local_path.exists() or not remote_path:
            return "已标记处理（文件已不存在）"
        try:
            client = SyncEngine(self.config, self.store, logger=self.log).make_client()
            try:
                remote_root = util.join_remote(self.config.server.root, task.remote_path)
                rel = conflict["path"]
                if action == "local":
                    client.put_file(local_path, util.join_remote(remote_root, rel))
                    return "已用本地版本覆盖 NAS"
                client.get_file(remote_path, local_path, total_hint=0)
                return "已用 NAS 版本覆盖本地（旧版本已备份）"
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001
            raise DaemonError("应用选择失败：%s" % exc)

    def _cmd_history_list(self, limit: int = 100, task_id: Optional[str] = None, **_: Any) -> Any:
        return self.store.history_list(limit=int(limit), task_id=task_id)

    def _cmd_log_tail(self, lines: int = 120, **_: Any) -> Any:
        return util.tail_log(lines=int(lines))

    def _cmd_shutdown(self, **_: Any) -> Dict[str, Any]:
        threading.Thread(target=self.stop, name="shutdown", daemon=True).start()
        return {"stopping": True}


def run_daemon(config_path: Optional[Path] = None, foreground: bool = True) -> int:
    """启动守护进程（阻塞）。"""
    util.setup_logging("INFO", console=foreground)
    daemon = SyncDaemon(config_path)
    try:
        daemon.start()
    except DaemonError as exc:
        print("启动失败：%s" % exc, file=__import__("sys").stderr)
        return 1
    except KeyboardInterrupt:
        daemon.stop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(run_daemon())
