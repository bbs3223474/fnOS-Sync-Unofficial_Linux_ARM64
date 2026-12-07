#!/usr/bin/env python3
"""离屏渲染界面截图，用于开发自检与文档配图（不随安装包发布）。

用法::

    QT_QPA_PLATFORM=offscreen python3 tools/ui_preview.py
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "build" / "pylibs"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication, QTabWidget  # noqa: E402

from fnos_sync.gui.qt_app import MainWindow, SettingsDialog, STYLE, TaskDialog, make_app_icon  # noqa: E402

OUT = PROJECT / "docs" / "images"
OUT.mkdir(parents=True, exist_ok=True)

NOW = time.time()


def sample_status():
    return {
        "version": "1.0.0",
        "pid": 4321,
        "started_at": NOW - 7200,
        "uptime": 7200,
        "paused": False,
        "daemon": "running",
        "conflicts": 1,
        "stats": {"baseline": 1284, "history": 328, "conflicts": 1, "size_bytes": 2 * 1024 * 1024},
        "server": {
            "url": "http://192.168.1.10:5005",
            "username": "alice",
            "configured": True,
            "status": {"ok": True, "server": "fnOS WebDAV", "elapsed": 0.018,
                       "quota": {"total": 4 * 1024**4, "used": 1024**4, "available": 3 * 1024**4}},
        },
        "general": {"notify": True, "autostart": True},
        "tasks": [
            {
                "id": "t1", "name": "工作文档", "mode": "two-way", "mode_label": "双向同步",
                "conflict": "newer", "conflict_label": "保留较新的文件",
                "local_path": "/home/alice/Documents", "remote_path": "/我的文件/工作",
                "enabled": True, "interval": 30, "running": True,
                "progress": {"phase": "transfer", "path": "季度汇报/2026Q4 预算.xlsx",
                             "done_files": 3, "total_files": 12,
                             "done_bytes": 48 * 1024 * 1024, "total_bytes": 128 * 1024 * 1024},
                "last_run": NOW - 180, "last_result": "ok", "last_error": "",
                "next_run": NOW + 20, "files": 9, "bytes": 96 * 1024 * 1024, "duration": 4.2,
                "excludes": ["*.tmp", "项目缓存/"], "exclude_hidden": False, "min_size": 0, "max_size": 0,
                "keep_versions": True, "bandwidth_kbps": 0,
                "delete_propagation": True,
            },
            {
                "id": "t2", "name": "照片备份", "mode": "upload", "mode_label": "仅上传",
                "conflict": "local", "conflict_label": "以本地文件为准",
                "local_path": "/home/alice/Pictures", "remote_path": "/照片/手机备份",
                "enabled": True, "interval": 300, "running": False, "progress": {},
                "last_run": NOW - 3600, "last_result": "ok", "last_error": "",
                "next_run": NOW + 120, "files": 210, "bytes": 3 * 1024**3, "duration": 62.0,
                "excludes": [], "exclude_hidden": True, "min_size": 0, "max_size": 0,
                "keep_versions": False, "bandwidth_kbps": 2048,
                "delete_propagation": False,
            },
            {
                "id": "t3", "name": "项目素材", "mode": "download", "mode_label": "仅下载",
                "conflict": "remote", "conflict_label": "以 NAS 文件为准",
                "local_path": "/home/alice/Projects/assets", "remote_path": "/团队共享/设计素材",
                "enabled": False, "interval": 60, "running": False, "progress": {},
                "last_run": NOW - 86400, "last_result": "error",
                "last_error": "认证失败，请检查用户名与密码（HTTP 401，/团队共享/设计素材）",
                "next_run": 0, "files": 0, "bytes": 0, "duration": 0.3,
                "excludes": ["*.psd"], "exclude_hidden": False, "min_size": 0, "max_size": 200 * 1024 * 1024,
                "keep_versions": True, "bandwidth_kbps": 0,
                "delete_propagation": False,
            },
        ],
    }


class FakeApi:
    def __init__(self):
        self.status = sample_status()

    def call(self, command, **params):
        if command == "status":
            return self.status
        if command == "history.list":
            return [
                {"ts": NOW - 60, "op": "upload", "path": "季度汇报/2026Q4 预算.xlsx", "size": 2400000, "result": "ok", "message": ""},
                {"ts": NOW - 90, "op": "download", "path": "会议纪要/周会.md", "size": 8400, "result": "ok", "message": ""},
                {"ts": NOW - 180, "op": "delete_remote", "path": "临时/旧版方案.docx", "size": 32000, "result": "ok", "message": ""},
                {"ts": NOW - 400, "op": "upload", "path": "季度汇报/图表/收入趋势.png", "size": 512000, "result": "ok", "message": ""},
                {"ts": NOW - 900, "op": "upload", "path": "合同/2026 服务协议.pdf", "size": 1800000, "result": "error", "message": "NAS 存储空间不足"},
            ]
        if command == "conflicts.list":
            return [
                {"id": 3, "ts": NOW - 240, "path": "季度汇报/2026Q4 预算.xlsx",
                 "note": "两侧均已修改，NAS 版本已另存为本地副本", "status": "open"},
            ]
        if command == "log.tail":
            return [
                "2026-12-07 15:58:02 INFO    [sync_0] 开始同步任务「工作文档」(双向同步)",
                "2026-12-07 15:58:03 INFO    [sync_0] 上传 季度汇报/2026Q4 预算.xlsx (2.3 MB)",
                "2026-12-07 15:58:04 WARNING [sync_0] 检测到冲突：合同/2026 服务协议.pdf，按「保留较新的文件」处理",
                "2026-12-07 15:58:05 INFO    [sync_0] 任务「工作文档」结束：同步完成：上传 3、下载 1、删除 0",
                "2026-12-07 16:00:00 INFO    [scheduler] 触发任务「照片备份」",
                "2026-12-07 16:00:02 INFO    [sync_1] 上传 照片/手机备份/IMG_20261207_153012.jpg (4.1 MB)",
            ]
        if command == "config.get":
            return {
                "server": {"url": "http://192.168.1.10:5005", "username": "alice",
                           "has_password": True, "verify_tls": True, "timeout": 30, "root": "/"},
                "general": {"notify": True, "autostart": True, "start_minimized": True,
                            "max_versions": 5, "version_days": 30, "concurrency": 2, "log_level": "INFO"},
            }
        return {}


def save(widget, name: str, width: int = 0, height: int = 0) -> None:
    if width and height:
        widget.resize(width, height)
    widget.show()
    app = QApplication.instance()
    for _ in range(5):
        app.processEvents()
        time.sleep(0.05)
    path = OUT / name
    widget.grab().save(str(path))
    print("saved", path)
    widget.hide()


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setStyleSheet(STYLE)
    app.setWindowIcon(make_app_icon())

    api = FakeApi()
    window = MainWindow(api, daemon_ok=True)
    window.selected_id = "t1"
    window.refresh()
    window.tabs.setCurrentIndex(0)
    window._load_history()
    save(window, "ui-main.png", 1120, 760)

    window2 = MainWindow(api, daemon_ok=True)
    window2.selected_id = "t3"
    window2.refresh()
    window2.tabs.setCurrentIndex(1)
    window2._load_conflicts()
    save(window2, "ui-conflicts.png", 1120, 760)

    dialog = TaskDialog(
        {
            "name": "设计素材",
            "local_path": "/home/alice/Projects/assets",
            "remote_path": "/团队共享/设计素材",
            "mode": "two-way",
            "conflict": "newer",
            "interval": 60,
            "excludes": ["*.psd", "临时/"],
            "delete_propagation": True,
        }
    )
    save(dialog, "ui-task-dialog.png")

    dialog2 = TaskDialog(
        {
            "name": "设计素材",
            "local_path": "/home/alice/Projects/assets",
            "remote_path": "/团队共享/设计素材",
            "mode": "two-way",
            "upload_bps": 2 * 1024 * 1024,
            "download_bps": 500000,
        }
    )
    tabs = dialog2.findChild(QTabWidget)
    if tabs is not None:
        tabs.setCurrentIndex(1)
    save(dialog2, "ui-task-sync.png")

    settings = SettingsDialog(api)
    save(settings, "ui-settings.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
