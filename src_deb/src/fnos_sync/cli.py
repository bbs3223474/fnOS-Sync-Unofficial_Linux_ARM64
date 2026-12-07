"""命令行入口：``fnos-sync-unofficial``。

命令一览::

    fnos-sync-unofficial daemon [--foreground]      启动/停止后台服务
    fnos-sync-unofficial gui                        打开图形界面
    fnos-sync-unofficial status                     查看运行状态
    fnos-sync-unofficial task list|add|remove|...    管理同步任务
    fnos-sync-unofficial sync [任务] [--dry-run]     立即执行一次同步
    fnos-sync-unofficial config show|server|general  服务器与通用设置
    fnos-sync-unofficial discover                   扫描局域网内的 fnOS 设备
    fnos-sync-unofficial conflicts list|resolve     冲突记录
    fnos-sync-unofficial history / logs / doctor    历史、日志与自检
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from . import __version__, client as ipc, config as cfg, desktop, discover, schedule as sync_schedule, util
from .engine import SyncEngine
from .store import StateStore


# --------------------------------------------------------------------------
# 输出辅助
# --------------------------------------------------------------------------
def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(text))


def _pad(text: str, width: int) -> str:
    return str(text) + " " * max(0, width - _width(str(text)))


def _table(headers: Sequence[str], rows: Sequence[Sequence[Any]]) -> str:
    columns = len(headers)
    widths = [_width(h) for h in headers]
    for row in rows:
        for index in range(columns):
            widths[index] = max(widths[index], _width(row[index] if index < len(row) else ""))
    lines = ["  ".join(_pad(h, widths[i]) for i, h in enumerate(headers))]
    lines.append("  ".join("-" * widths[i] for i in range(columns)))
    for row in rows:
        lines.append("  ".join(_pad(row[i] if i < len(row) else "", widths[i]) for i in range(columns)))
    return "\n".join(lines)


def _dump_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, default=str))


def _human_bytes(num: int) -> str:
    return util.human_size(num)


def _fail(message: str, code: int = 1) -> int:
    print("错误：%s" % message, file=sys.stderr)
    return code


def _load_config(args) -> cfg.AppConfig:
    path = Path(args.config) if getattr(args, "config", None) else None
    return cfg.AppConfig.load(path)


def _store() -> StateStore:
    return StateStore()


# --------------------------------------------------------------------------
# 命令实现
# --------------------------------------------------------------------------
def cmd_daemon(args) -> int:
    from .daemon import run_daemon

    if args.stop:
        try:
            ipc.DaemonClient().call("shutdown")
            print("已请求后台服务退出")
            return 0
        except (ipc.DaemonNotRunning, RuntimeError) as exc:
            return _fail("后台服务未运行：%s" % exc)
    if args.foreground:
        return run_daemon(Path(args.config) if args.config else None, foreground=True)
    if ipc.is_running():
        print("后台服务已在运行（PID 见状态输出）")
        return 0
    ok = ipc.spawn_daemon()
    if not ok:
        return _fail("后台服务启动失败，请执行 fnos-sync-unofficial daemon --foreground 查看日志")
    status = ipc.get_status() or {}
    print("后台服务已启动，PID=%s" % status.get("pid", "?"))
    return 0


def cmd_gui(args) -> int:
    try:
        from .gui import run_gui
    except Exception as exc:  # pragma: no cover - 仅在缺依赖时触发
        return _fail("图形界面不可用：%s" % exc)
    return run_gui(minimized=getattr(args, "minimized", False), config_path=args.config)


def _task_rows(tasks: List[Dict[str, Any]]) -> List[List[Any]]:
    rows = []
    for task in tasks:
        state = "同步中" if task.get("running") else ("正常" if task.get("last_result") == "ok" else (task.get("last_result") or "未运行"))
        if task.get("paused"):
            state = "已暂停"
        if not task.get("enabled"):
            state = "已停用"
        rows.append(
            [
                task.get("name", ""),
                task.get("mode_label", ""),
                task.get("local_path", ""),
                task.get("remote_path", ""),
                "%d 秒" % int(task.get("interval") or 0),
                state,
                util.format_ts(task.get("last_run")),
            ]
        )
    return rows


def cmd_status(args) -> int:
    status = ipc.get_status()
    if status is None:
        config = _load_config(args)
        store = _store()
        tasks = []
        for task in config.tasks:
            state = store.state_get(task.id)
            tasks.append(
                {
                    "name": task.name,
                    "local_path": task.local_path,
                    "remote_path": task.remote_path,
                    "mode_label": task.mode_label,
                    "enabled": task.enabled,
                    "paused": task.paused,
                    "interval": task.interval,
                    "running": False,
                    "last_run": state.get("last_run", 0),
                    "last_result": state.get("last_result", ""),
                }
            )
        payload = {
            "daemon": "stopped",
            "server": {"url": config.server.url, "username": config.server.username},
            "tasks": tasks,
            "conflicts": store.conflict_count(),
        }
        if args.json:
            _dump_json(payload)
            return 0
        print("后台服务：未运行（执行 fnos-sync-unofficial daemon 启动）")
        print("NAS 地址：%s" % (config.server.url or "未配置"))
        print("账号：%s" % (config.server.username or "未配置"))
        if tasks:
            print()
            print(_table(["任务", "模式", "本地目录", "WebDAV 路径", "间隔", "结果", "上次运行"], _task_rows(tasks)))
        print("\n未处理冲突：%d" % payload["conflicts"])
        return 0

    if args.json:
        _dump_json(status)
        return 0
    print("飞牛同步 %s    后台服务：%s（PID %s，已运行 %s）" % (
        status.get("version"),
        "已暂停" if status.get("paused") else "运行中",
        status.get("pid"),
        util.human_duration(status.get("uptime", 0)),
    ))
    server = status.get("server", {})
    probe = server.get("status") or {}
    if probe.get("ok"):
        print("NAS：%s    连接正常（%s，%.0f ms）" % (
            server.get("url"), probe.get("server") or "WebDAV", float(probe.get("elapsed") or 0) * 1000))
    else:
        print("NAS：%s    %s" % (server.get("url") or "未配置", probe.get("error") or "尚未测试"))
    tasks = status.get("tasks") or []
    if tasks:
        print()
        print(_table(["任务", "模式", "本地目录", "WebDAV 路径", "间隔", "状态", "上次运行"], _task_rows(tasks)))
        for task in tasks:
            if task.get("last_error"):
                print("  ! %s：%s" % (task.get("name"), task.get("last_error")))
    print("\n未处理冲突：%d    历史记录：%d 条" % (
        status.get("conflicts", 0), (status.get("stats") or {}).get("history", 0)))
    return 0


def cmd_task(args) -> int:
    action = args.action
    if action == "list":
        status = ipc.get_status()
        if status is not None:
            tasks = status.get("tasks") or []
        else:
            config = _load_config(args)
            store = _store()
            tasks = []
            for task in config.tasks:
                state = store.state_get(task.id)
                tasks.append(
                    {
                        "id": task.id,
                        "name": task.name,
                        "mode_label": task.mode_label,
                        "local_path": task.local_path,
                        "remote_path": task.remote_path,
                        "interval": task.interval,
                        "enabled": task.enabled,
                        "paused": task.paused,
                        "running": False,
                        "last_run": state.get("last_run", 0),
                        "last_result": state.get("last_result", ""),
                    }
                )
        if args.json:
            _dump_json(tasks)
            return 0
        if not tasks:
            print("暂无同步任务，执行 fnos-sync-unofficial task add --help 创建")
            return 0
        print(_table(["任务", "模式", "本地目录", "WebDAV 路径", "间隔", "状态", "上次运行"], _task_rows(tasks)))
        return 0

    if action == "add":
        task = _task_from_args(args)
        errors = task.validate()
        if errors:
            return _fail("；".join(errors))
        if not Path(task.local_path).exists():
            print("提示：本地目录尚不存在，将在首次同步时按需创建（仅下载模式）", file=sys.stderr)
        with _ipc_or_none() as api:
            if api is not None:
                result = api.call("task.add", task=task.to_dict())
                _dump_json(result["task"]) if args.json else print("已创建任务「%s」（%s）" % (task.name, task.id))
                return 0
        config = _load_config(args)
        config.add_task(task)
        config.save()
        if args.json:
            _dump_json(task.to_dict())
        else:
            print("已创建任务「%s」（%s），后台服务启动后生效" % (task.name, task.id))
        return 0

    if action in ("remove", "rm"):
        with _ipc_or_none() as api:
            if api is not None:
                api.call("task.remove", id=args.id)
                print("已删除任务「%s」" % args.id)
                return 0
        config = _load_config(args)
        if not config.remove_task(args.id):
            return _fail("任务不存在：%s" % args.id)
        config.save()
        print("已删除任务「%s」" % args.id)
        return 0

    if action in ("enable", "disable"):
        enabled = action == "enable"
        with _ipc_or_none() as api:
            if api is not None:
                tasks = api.call("task.list")
                target = next((t for t in tasks if t["id"] == args.id or t["name"] == args.id), None)
                if target is None:
                    return _fail("任务不存在：%s" % args.id)
                target["enabled"] = enabled
                api.call("task.update", task=target)
                print("已%s任务「%s」" % ("启用" if enabled else 停用, target["name"]))
                return 0
        config = _load_config(args)
        task = config.get_task(args.id)
        if task is None:
            return _fail("任务不存在：%s" % args.id)
        task.enabled = enabled
        config.save()
        print("已%s任务「%s」" % ("启用" if enabled else "停用", task.name))
        return 0

    if action in ("pause", "resume"):
        paused = action == "pause"
        with _ipc_or_none() as api:
            if api is not None:
                api.call("task.pause" if paused else "task.resume", id=args.id)
                print("已%s任务「%s」的自动同步" % ("暂停" if paused else "恢复", args.id))
                return 0
        config = _load_config(args)
        task = config.get_task(args.id)
        if task is None:
            return _fail("任务不存在：%s" % args.id)
        task.paused = paused
        config.save()
        print("已%s任务「%s」的自动同步" % ("暂停" if paused else "恢复", task.name))
        return 0

    if action in ("run", "sync"):
        with _ipc_or_none() as api:
            if api is not None:
                result = api.call("task.run", id=args.id)
                print("已提交同步：%s" % "、".join(result.get("launched") or []))
                return 0
        return _run_once(args, task_id=args.id)

    if action == "cancel":
        with _ipc_or_none() as api:
            if api is None:
                return _fail("后台服务未运行")
            api.call("task.cancel", id=args.id)
        print("已请求取消任务「%s」" % args.id)
        return 0

    if action == "reset":
        with _ipc_or_none() as api:
            if api is not None:
                api.call("task.clear_state", id=args.id)
                print("已清除任务「%s」的同步基线，下次同步将重新比对" % args.id)
                return 0
        store = _store()
        store.baseline_clear(args.id)
        store.close()
        print("已清除任务「%s」的同步基线，下次同步将重新比对" % args.id)
        return 0

    if action == "show":
        config = _load_config(args)
        task = config.get_task(args.id)
        if task is None:
            return _fail("任务不存在：%s" % args.id)
        _dump_json({**task.to_dict(), "mode_label": task.mode_label, "conflict_label": task.conflict_label})
        return 0

    return _fail("未知操作：%s" % action)


def _task_from_args(args) -> cfg.Task:
    task = cfg.Task.from_dict(
        {
            "name": args.name or (Path(args.local).name if args.local else ""),
            "local_path": os.path.abspath(os.path.expanduser(args.local or "")),
            "remote_path": args.remote or "/",
            "mode": args.mode,
            "conflict": args.conflict,
            "interval": args.interval,
            "excludes": list(args.exclude or []),
            "exclude_hidden": bool(getattr(args, "exclude_hidden", False)),
            "min_size": int(getattr(args, "min_size", 0) or 0) * 1024 * 1024,
            "max_size": int(getattr(args, "max_size", 0) or 0) * 1024 * 1024,
            "agent_root": getattr(args, "agent_root", "") or "",
            "schedule": sync_schedule.normalize(getattr(args, "schedule", None) or []),
            "delete_propagation": not args.no_delete_propagation,
            "bandwidth_kbps": args.bandwidth or 0,
            "upload_bps": getattr(args, "upload_bps", None) or (args.bandwidth or 0) * 1024,
            "download_bps": getattr(args, "download_bps", None) or (args.bandwidth or 0) * 1024,
            "keep_versions": not args.no_versions,
            "enabled": not args.disabled,
        }
    )
    return task


class _IPC:
    """上下文管理器：可用则给客户端，不可用给 None。"""

    def __init__(self) -> None:
        self.client: Optional[ipc.DaemonClient] = None

    def __enter__(self) -> Optional[ipc.DaemonClient]:
        if ipc.is_running():
            self.client = ipc.DaemonClient()
            try:
                self.client.call("ping")
                return self.client
            except (ipc.DaemonNotRunning, RuntimeError):
                self.client.close()
                self.client = None
        return None

    def __exit__(self, *exc: Any) -> None:
        if self.client is not None:
            self.client.close()


def _ipc_or_none() -> _IPC:
    return _IPC()


def _run_once(args, task_id: str = "") -> int:
    config = _load_config(args)
    if not config.is_configured:
        return _fail("尚未配置 NAS 地址或用户名，请先执行 fnos-sync-unofficial config server")
    if task_id in ("", "all", "*"):
        targets = list(config.tasks)
    else:
        found = config.get_task(task_id)
        targets = [found] if found is not None else []
    targets = [t for t in targets if t is not None]
    if not targets:
        return _fail("没有可执行的任务")
    store = _store()
    failed = 0
    for task in targets:
        print("开始同步「%s」(%s) ..." % (task.name, task.mode_label))
        engine = SyncEngine(config, store, logger=util.setup_logging("INFO"))
        result = engine.sync_task(task, dry_run=args.dry_run)
        print("  %s：%s" % ("预演" if args.dry_run else "结果", result.message))
        if result.errors:
            failed += 1
            for message in result.errors[:10]:
                print("  - %s" % message)
        if not args.dry_run:
            store.state_set(
                task.id,
                last_run=int(time.time()),
                last_result=result.status,
                last_error=(result.errors[0] if result.errors else ""),
                next_run=int(time.time()) + max(5, task.interval),
                files=result.uploaded + result.downloaded,
                bytes=result.bytes_up + result.bytes_down,
                duration=round(result.duration, 3),
                detail=result.to_dict(),
            )
            store.schedule_reset(task.id)
    return 0 if failed == 0 else 1


def cmd_sync(args) -> int:
    return _run_once(args, task_id=args.task or "")


def cmd_config(args) -> int:
    config = _load_config(args)
    if args.action == "show":
        payload = {
            "server": config.server.redacted(),
            "general": config.general.to_dict(),
            "tasks": [t.to_dict() for t in config.tasks],
            "path": str(config.path or util.config_file()),
        }
        if args.json:
            _dump_json(payload)
            return 0
        print("配置文件：%s" % payload["path"])
        print("NAS 地址：%s" % (config.server.url or "未配置"))
        print("用户名：%s" % (config.server.username or "未配置"))
        print("密码：%s" % ("已保存" if config.server.password else "未设置"))
        print("证书校验：%s" % ("开启" if config.server.verify_tls else "关闭"))
        print("超时：%d 秒   根路径：%s" % (config.server.timeout, config.server.root))
        print("校验服务：%s（令牌：%s）" % (
            config.server.agent_url or "未配置",
            "已保存" if config.server.agent_token else "未设置"))
        print("通知：%s   开机自启：%s   并发：%d" % (
            "开" if config.general.notify else "关",
            "开" if desktop.autostart_enabled() else "关",
            config.general.concurrency))
        print("任务数：%d" % len(config.tasks))
        return 0

    if args.action == "server":
        url = args.url if args.url is not None else config.server.url
        username = args.username if args.username is not None else config.server.username
        password = None
        if args.password_stdin:
            password = sys.stdin.readline().rstrip("\n")
        elif args.password is not None:
            password = args.password
        config.server.url = (url or "").strip().rstrip("/")
        config.server.username = (username or "").strip()
        if password is not None:
            config.server.set_password(password)
        if args.verify_tls is not None:
            config.server.verify_tls = args.verify_tls
        if args.timeout:
            config.server.timeout = int(args.timeout)
        if args.root:
            config.server.root = util.normalize_remote(args.root)
        if args.agent_url is not None:
            config.server.agent_url = args.agent_url.strip().rstrip("/")
        agent_token = None
        if getattr(args, "agent_token_stdin", False):
            agent_token = sys.stdin.readline().rstrip("\n")
        elif getattr(args, "agent_token", None) is not None:
            agent_token = args.agent_token
        if agent_token:
            config.server.set_agent_token(agent_token)
        config.save()
        print("已保存 NAS 设置：%s（用户 %s）" % (config.server.url or "未配置", config.server.username or "-"))
        if args.test:
            engine = SyncEngine(config, _store(), logger=util.setup_logging("INFO"))
            probe = engine.test_server()
            if probe.get("ok"):
                print("连接测试成功：%s，耗时 %.0f ms" % (probe.get("server") or "WebDAV", float(probe.get("elapsed") or 0) * 1000))
                quota = probe.get("quota") or {}
                if quota.get("total"):
                    print("空间：已用 %s / 总共 %s" % (_human_bytes(quota.get("used", 0)), _human_bytes(quota.get("total", 0))))
                return 0
            return _fail("连接测试失败：%s" % probe.get("error"))
        return 0

    if args.action == "general":
        changes: Dict[str, Any] = {}
        for field in ("notify", "autostart", "start_minimized", "realtime"):
            value = getattr(args, field, None)
            if value is not None:
                changes[field] = value
        if args.log_level:
            changes["log_level"] = args.log_level
        if args.concurrency:
            changes["concurrency"] = args.concurrency
        if args.max_versions is not None:
            changes["max_versions"] = args.max_versions
        if args.version_days is not None:
            changes["version_days"] = args.version_days
        if getattr(args, "local_check_interval", None):
            changes["local_check_interval"] = args.local_check_interval
        merged = cfg.General.from_dict({**config.general.to_dict(), **changes})
        config.general = merged
        config.save()
        desktop.set_autostart(merged.autostart)
        _dump_json(merged.to_dict()) if args.json else print("通用设置已更新")
        return 0
    return _fail("未知操作：%s" % args.action)


def cmd_discover(args) -> int:
    print("正在扫描 %s.* 网段（端口 %s）..." % (args.subnet or discover.guess_subnet(), args.port))
    ports = [args.port] if args.port else list(discover.DEFAULT_PORTS)
    devices = discover.discover(args.subnet, ports)
    if args.json:
        _dump_json(devices)
        return 0
    if not devices:
        print("未发现可用的 WebDAV 设备。请确认 NAS 已开启 WebDAV，且与本机在同一网段。")
        return 1
    print(_table(["地址", "状态", "DAV", "服务器"], [
        [d["url"], str(d["status"]), d.get("dav") or "-", d.get("server") or "-"] for d in devices
    ]))
    print("\n提示：执行 fnos-sync-unofficial config server --url <地址> --username <账号> 即可连接。")
    return 0


def cmd_conflicts(args) -> int:
    store = _store()
    if args.action == "list":
        rows = store.conflict_list(status=args.status, limit=args.limit)
        if args.json:
            _dump_json(rows)
            return 0
        if not rows:
            print("没有%s冲突记录" % ("未处理的" if args.status == "open" else ""))
            return 0
        print(_table(["ID", "时间", "任务", "路径", "状态", "说明"], [
            [r["id"], util.format_ts(r["ts"]), r["task_id"], r["path"], r["status"], r["note"]]
            for r in rows
        ]))
        return 0
    if args.action == "resolve":
        with _ipc_or_none() as api:
            if api is None:
                return _fail("解析冲突需要后台服务运行，请先执行 fnos-sync-unofficial daemon")
            result = api.call("conflicts.resolve", id=args.id, action=args.keep or "ack")
            print("已处理冲突 %s：%s" % (args.id, result.get("note") or "已标记"))
            return 0
    return _fail("未知操作：%s" % args.action)


def cmd_history(args) -> int:
    store = _store()
    rows = store.history_list(limit=args.limit, task_id=args.task)
    if args.json:
        _dump_json(rows)
        return 0
    if not rows:
        print("暂无同步历史")
        return 0
    print(_table(["时间", "操作", "路径", "大小", "结果"], [
        [util.format_ts(r["ts"]), r["op"], r["path"], _human_bytes(r["size"]), r["result"]]
        for r in rows
    ]))
    return 0


def cmd_logs(args) -> int:
    if args.follow:
        path = util.log_file()
        if not path.exists():
            print("日志文件尚未生成：%s" % path)
            return 1
        with open(str(path), "r", encoding="utf-8", errors="replace") as fh:
            fh.seek(0, os.SEEK_END)
            try:
                while True:
                    line = fh.readline()
                    if line:
                        sys.stdout.write(line)
                        sys.stdout.flush()
                    else:
                        time.sleep(0.5)
            except KeyboardInterrupt:
                return 0
    lines = util.tail_log(lines=args.lines)
    if not lines:
        print("暂无日志")
        return 0
    print("\n".join(lines))
    return 0


def cmd_doctor(args) -> int:
    print("飞牛同步 %s 自检" % __version__)
    print("  系统：%s" % " ".join([sys.platform, os.uname().release if hasattr(os, "uname") else ""]))
    print("  Python：%s（%s）" % (sys.version.split()[0], sys.executable))
    print("  配置：%s" % util.config_file())
    print("  数据：%s" % util.state_file())
    print("  日志：%s" % util.log_file())
    print("  GUI：PyQt5=%s，Tk=%s" % (_module_available("PyQt5"), _module_available("tkinter")))
    print("  后台服务：%s" % ("运行中" if ipc.is_running() else "未运行"))
    config = _load_config(args)
    print("  NAS 配置：%s（%s）" % (config.server.url or "未配置", config.server.username or "-"))
    print("  任务数：%d" % len(config.tasks))
    errors = config.validate()
    if errors:
        print("  配置问题：")
        for error in errors:
            print("    - %s" % error)
    if config.is_configured and not args.no_network:
        engine = SyncEngine(config, _store(), logger=util.setup_logging("INFO"))
        probe = engine.test_server()
        print("  连接测试：%s" % ("成功" if probe.get("ok") else "失败：%s" % probe.get("error")))
        if probe.get("ok"):
            print("  根目录可写：%s" % ("是" if probe.get("root_writable") else "否"))
    return 0 if not errors else 1


def _module_available(name: str) -> str:
    try:
        __import__(name)
        return "可用"
    except Exception:
        return "缺失"


# --------------------------------------------------------------------------
# 参数解析
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fnos-sync-unofficial",
        description="飞牛同步 Linux 客户端（银河麒麟 / 统信 UOS，ARM64）",
    )
    parser.add_argument("--version", action="version", version="fnos-sync-unofficial %s" % __version__)
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出，便于脚本处理")
    parser.add_argument("--config", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command")

    p_daemon = sub.add_parser("daemon", help="启动/停止后台服务")
    p_daemon.add_argument("--foreground", "-f", action="store_true", help="前台运行（调试用）")
    p_daemon.add_argument("--stop", action="store_true", help="停止正在运行的后台服务")
    p_daemon.set_defaults(func=cmd_daemon)

    p_gui = sub.add_parser("gui", help="打开图形界面")
    p_gui.add_argument("--minimized", action="store_true", help="启动后最小化到托盘")
    p_gui.set_defaults(func=cmd_gui)

    p_status = sub.add_parser("status", help="查看运行状态")
    p_status.set_defaults(func=cmd_status)

    p_task = sub.add_parser("task", help="管理同步任务")
    task_sub = p_task.add_subparsers(dest="action")

    p_list = task_sub.add_parser("list", help="列出任务")
    p_list.set_defaults(func=cmd_task)

    p_add = task_sub.add_parser("add", help="新建任务")
    p_add.add_argument("--name", help="任务名称")
    p_add.add_argument("--local", required=True, help="本地文件夹")
    p_add.add_argument("--remote", default="/", help="WebDAV 路径，例如 /我的文件/同步")
    p_add.add_argument("--mode", choices=list(cfg.MODES), default=cfg.MODE_TWO_WAY, help="同步模式")
    p_add.add_argument("--conflict", choices=list(cfg.CONFLICTS), default=cfg.CONFLICT_NEWER, help="冲突策略")
    p_add.add_argument("--interval", type=int, default=60, help="同步间隔（秒）")
    p_add.add_argument("--exclude", action="append", help="过滤规则，可重复，如 --exclude node_modules")
    p_add.add_argument("--exclude-hidden", action="store_true", help="排除以 . 开头的隐藏文件与文件夹")
    p_add.add_argument("--min-size", type=int, default=0, help="仅同步不小于该大小的文件（MB）")
    p_add.add_argument("--max-size", type=int, default=0, help="仅同步不大于该大小的文件（MB）")
    p_add.add_argument("--agent-root", default="", help="校验服务对应的 NAS 本地路径，如 /vol1/1002/图片")
    p_add.add_argument("--schedule", action="append", help="调度规则 空闲:间隔（分钟），可重复，如 5:60")
    p_add.add_argument("--bandwidth", type=int, default=0, help="上传和下载共用的限速（KB/s，0 表示不限）")
    p_add.add_argument("--upload-bps", type=int, default=0, help="单独设置上传限速（字节/秒，0 表示不限）")
    p_add.add_argument("--download-bps", type=int, default=0, help="单独设置下载限速（字节/秒，0 表示不限）")
    p_add.add_argument("--no-delete-propagation", action="store_true", help="不把删除操作同步到另一侧")
    p_add.add_argument("--no-versions", action="store_true", help="不保留本地历史版本")
    p_add.add_argument("--disabled", action="store_true", help="创建后暂不启用")
    p_add.set_defaults(func=cmd_task)

    p_remove = task_sub.add_parser("remove", help="删除任务")
    p_remove.add_argument("id", help="任务 ID 或名称")
    p_remove.set_defaults(func=cmd_task)

    for action, text in (
        ("enable", "启用任务"),
        ("disable", "停用任务"),
        ("pause", "暂停任务的自动同步"),
        ("resume", "恢复任务的自动同步"),
        ("cancel", "取消正在执行的任务"),
    ):
        p_action = task_sub.add_parser(action, help=text)
        p_action.add_argument("id", help="任务 ID 或名称")
        p_action.set_defaults(func=cmd_task)

    p_reset = task_sub.add_parser("reset", help="清除同步基线（下次重新比对，不删除文件）")
    p_reset.add_argument("id", help="任务 ID 或名称")
    p_reset.set_defaults(func=cmd_task)

    p_run = task_sub.add_parser("run", help="立即同步指定任务")
    p_run.add_argument("id", nargs="?", default="all", help="任务 ID 或名称，缺省为全部")
    p_run.add_argument("--dry-run", action="store_true")
    p_run.set_defaults(func=cmd_task)

    p_show = task_sub.add_parser("show", help="查看任务详情")
    p_show.add_argument("id")
    p_show.set_defaults(func=cmd_task)

    p_sync = sub.add_parser("sync", help="立即执行一次同步（不依赖后台服务）")
    p_sync.add_argument("task", nargs="?", help="任务 ID 或名称，缺省为全部")
    p_sync.add_argument("--dry-run", action="store_true", help="只显示将要执行的操作")
    p_sync.set_defaults(func=cmd_sync)

    p_config = sub.add_parser("config", help="服务器与通用设置")
    config_sub = p_config.add_subparsers(dest="action")
    p_show_cfg = config_sub.add_parser("show", help="显示当前配置")
    p_show_cfg.set_defaults(func=cmd_config)
    p_server = config_sub.add_parser("server", help="设置 NAS 地址与账号")
    p_server.add_argument("--url", help="例如 http://192.168.1.10:5005")
    p_server.add_argument("--username", help="fnOS 用户名")
    p_server.add_argument("--password", help="密码（不推荐，会留在 shell 历史里）")
    p_server.add_argument("--password-stdin", action="store_true", help="从标准输入读取密码")
    p_server.add_argument("--verify-tls", dest="verify_tls", action="store_true", default=None, help="校验 HTTPS 证书")
    p_server.add_argument("--no-verify-tls", dest="verify_tls", action="store_false", help="跳过 HTTPS 证书校验")
    p_server.add_argument("--timeout", type=int, help="超时秒数")
    p_server.add_argument("--root", help="WebDAV 根路径，默认 /")
    p_server.add_argument("--agent-url", help="校验服务地址，如 http://192.168.1.10:5123")
    p_server.add_argument("--agent-token", help="校验服务令牌（不推荐留在历史）")
    p_server.add_argument("--agent-token-stdin", action="store_true", help="从标准输入读取校验令牌")
    p_server.add_argument("--no-test", dest="test", action="store_false", help="保存后不做连接测试")
    p_server.set_defaults(func=cmd_config)
    p_general = config_sub.add_parser("general", help="通用选项")
    p_general.add_argument("--notify", dest="notify", action="store_true", default=None)
    p_general.add_argument("--no-notify", dest="notify", action="store_false")
    p_general.add_argument("--autostart", dest="autostart", action="store_true", default=None)
    p_general.add_argument("--no-autostart", dest="autostart", action="store_false")
    p_general.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    p_general.add_argument("--concurrency", type=int)
    p_general.add_argument("--max-versions", type=int)
    p_general.add_argument("--version-days", type=int)
    p_general.add_argument("--local-check-interval", type=int, help="本地变更检测间隔（秒）")
    p_general.set_defaults(func=cmd_config)

    p_discover = sub.add_parser("discover", help="扫描局域网中的 fnOS 设备")
    p_discover.add_argument("--subnet", help="网段前缀，例如 192.168.1")
    p_discover.add_argument("--port", type=int, help="只扫描指定端口")
    p_discover.set_defaults(func=cmd_discover)

    p_conflicts = sub.add_parser("conflicts", help="查看/处理冲突记录")
    conflict_sub = p_conflicts.add_subparsers(dest="action")
    p_clist = conflict_sub.add_parser("list", help="列出冲突")
    p_clist.add_argument("--status", default="open", choices=["open", "resolved", "all"])
    p_clist.add_argument("--limit", type=int, default=100)
    p_clist.set_defaults(func=cmd_conflicts)
    p_cresolve = conflict_sub.add_parser("resolve", help="处理冲突")
    p_cresolve.add_argument("id", type=int)
    p_cresolve.add_argument("--keep", choices=["local", "remote", "ack"], default="ack", help="保留哪一侧的版本")
    p_cresolve.set_defaults(func=cmd_conflicts)

    p_history = sub.add_parser("history", help="查看同步历史")
    p_history.add_argument("--limit", type=int, default=30)
    p_history.add_argument("--task")
    p_history.set_defaults(func=cmd_history)

    p_logs = sub.add_parser("logs", help="查看日志")
    p_logs.add_argument("-n", "--lines", type=int, default=120)
    p_logs.add_argument("-f", "--follow", action="store_true")
    p_logs.set_defaults(func=cmd_logs)

    p_doctor = sub.add_parser("doctor", help="环境与连接自检")
    p_doctor.add_argument("--no-network", action="store_true")
    p_doctor.set_defaults(func=cmd_doctor)

    return parser


def _normalize_argv(argv: Sequence[str]) -> List[str]:
    """允许 ``--json`` / ``--config`` 出现在子命令之后。"""
    prefix: List[str] = []
    rest: List[str] = []
    index = 0
    items = list(argv)
    while index < len(items):
        item = items[index]
        if item == "--json":
            prefix.append(item)
            index += 1
            continue
        if item == "--config" and index + 1 < len(items):
            prefix.extend([item, items[index + 1]])
            index += 2
            continue
        if item.startswith("--config="):
            prefix.append(item)
            index += 1
            continue
        rest.append(item)
        index += 1
    return prefix + rest


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    raw = list(argv) if argv is not None else sys.argv[1:]
    args = parser.parse_args(_normalize_argv(raw))
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    try:
        util.setup_logging("INFO")
        return int(args.func(args) or 0)
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        return 130
    except (ipc.DaemonNotRunning, RuntimeError, cfg.ConfigError) as exc:
        return _fail(str(exc))
    except BrokenPipeError:
        return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
