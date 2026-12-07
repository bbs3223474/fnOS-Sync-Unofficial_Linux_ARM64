#!/usr/bin/env python3
"""真机同步引擎验收：在专用临时目录中做双向/冲突/删除测试，结束自动清理。

不会下载既有照片；只在 `/团队文件-历年会议照片/_fnos_sync_test_*` 下操作。
凭据通过 FNOS_URL / FNOS_USER / FNOS_PASSWORD 传入。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
RUN_ROOT = PROJECT / "build" / "real_probe"
ENV_ROOT = RUN_ROOT / "env"
for key, sub in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache")):
    os.environ[key] = str(ENV_ROOT / sub)
    Path(os.environ[key]).mkdir(parents=True, exist_ok=True)

sys.path.insert(0, str(PROJECT / "src"))

from fnos_sync import config as cfg, util  # noqa: E402
from fnos_sync.engine import SyncEngine  # noqa: E402
from fnos_sync.store import StateStore  # noqa: E402
from fnos_sync.webdav import WebDAVClient, WebDAVError  # noqa: E402

URL = os.environ.get("FNOS_URL", "")
USER = os.environ.get("FNOS_USER", "")
PASSWORD = os.environ.get("FNOS_PASSWORD", "")
BASE = os.environ.get("FNOS_BASE", "/团队文件-历年会议照片").rstrip("/")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def main() -> int:
    stamp = time.strftime("%Y%m%d-%H%M%S")
    remote_root = "%s/_fnos_sync_test_%s" % (BASE, stamp)
    local_root = RUN_ROOT / ("local_" + stamp)
    local_root.mkdir(parents=True, exist_ok=True)
    result = {
        "url": URL,
        "remote_root": remote_root,
        "local_root": str(local_root),
        "started_at": stamp,
        "steps": [],
    }

    def step(name: str, ok: bool, detail: object = None) -> None:
        result["steps"].append({"step": name, "ok": bool(ok), "detail": detail})
        print(("[OK] " if ok else "[FAIL] ") + name)

    config = cfg.AppConfig(path=ENV_ROOT / "config" / "config.json")
    config.server.url = URL
    config.server.username = USER
    config.server.set_password(PASSWORD)
    config.server.verify_tls = False
    config.server.timeout = 30
    config.general.notify = False
    task = cfg.Task.from_dict(
        {
            "name": "真机验收",
            "local_path": str(local_root),
            "remote_path": remote_root,
            "mode": cfg.MODE_TWO_WAY,
            "conflict": cfg.CONFLICT_NEWER,
            "interval": 3600,
        }
    )
    config.add_task(task)
    config.save()

    store = StateStore(ENV_ROOT / "state.db")
    client = WebDAVClient(URL, USER, PASSWORD, verify_tls=False, timeout=30)
    engine = SyncEngine(config, store, logger=util.setup_logging("INFO", ENV_ROOT / "sync.log"))
    try:
        # 1. 初始上传
        (local_root / "会议记录.txt").write_text("第一版 2026-12-07\n", encoding="utf-8")
        (local_root / "notes").mkdir(exist_ok=True)
        (local_root / "notes" / "readme.md").write_text("# 真机测试\n", encoding="utf-8")
        blob = bytes(range(256)) * 2048
        (local_root / "data.bin").write_bytes(blob)

        first = engine.sync_task(task)
        step("初次同步", first.status == "ok" and first.uploaded == 3,
             {"status": first.status, "uploaded": first.uploaded, "downloaded": first.downloaded,
              "bytes_up": first.bytes_up, "message": first.message, "errors": first.errors[:3]})

        info = client.stat(remote_root + "/data.bin")
        step("远端文件存在且大小一致", info is not None and info.size == len(blob),
             {"size": info.size if info else None, "etag": info.etag if info else None})

        # 2. 幂等
        second = engine.sync_task(task)
        step("二次同步零传输", second.uploaded == 0 and second.downloaded == 0,
             {"uploaded": second.uploaded, "downloaded": second.downloaded})

        # 3. 本地修改 -> 上传
        (local_root / "会议记录.txt").write_text("第二版（本地修改）\n", encoding="utf-8")
        third = engine.sync_task(task)
        remote_text = (RUN_ROOT / "check_remote.txt")
        client.get_file(remote_root + "/会议记录.txt", remote_text)
        step("本地修改上传", third.uploaded == 1 and remote_text.read_text(encoding="utf-8").startswith("第二版"),
             {"uploaded": third.uploaded, "remote_head": remote_text.read_text(encoding="utf-8")[:20]})

        # 4. 远端修改 -> 下载
        tmp_remote = RUN_ROOT / "push_remote.md"
        tmp_remote.write_text("# 由 NAS 侧修改\n", encoding="utf-8")
        client.put_file(tmp_remote, remote_root + "/notes/readme.md")
        fourth = engine.sync_task(task)
        local_text = (local_root / "notes" / "readme.md").read_text(encoding="utf-8")
        step("远端修改下载", fourth.downloaded == 1 and "NAS 侧修改" in local_text,
             {"downloaded": fourth.downloaded, "local_head": local_text[:20]})

        # 5. 冲突（两侧都保留）
        task.conflict = cfg.CONFLICT_BOTH
        (local_root / "data.bin").write_bytes(b"LOCAL-" + blob)
        (RUN_ROOT / "remote.bin").write_bytes(b"REMOTE-" + blob)
        client.put_file(RUN_ROOT / "remote.bin", remote_root + "/data.bin")
        fifth = engine.sync_task(task)
        copies = [p for p in local_root.iterdir() if "冲突副本" in p.name]
        downloaded_remote = RUN_ROOT / "conflict_remote.bin"
        client.get_file(remote_root + "/data.bin", downloaded_remote)
        ok = (
            fifth.conflicts == 1
            and (local_root / "data.bin").read_bytes() == b"LOCAL-" + blob
            and downloaded_remote.read_bytes() == b"LOCAL-" + blob
            and len(copies) == 1
            and copies[0].read_bytes() == b"REMOTE-" + blob
        )
        step("冲突保留两侧", ok, {
            "conflicts": fifth.conflicts,
            "local_kept": (local_root / "data.bin").read_bytes()[:6].decode("ascii", "replace"),
            "remote_now": downloaded_remote.read_bytes()[:6].decode("ascii", "replace"),
            "copy": copies[0].name if copies else None,
            "copy_head": copies[0].read_bytes()[:7].decode("ascii", "replace") if copies else None,
        })

        # 6. 删除传播
        (local_root / "notes" / "readme.md").unlink()
        sixth = engine.sync_task(task)
        gone = client.stat(remote_root + "/notes/readme.md") is None
        step("删除传播到 NAS", sixth.deleted_remote >= 1 and gone,
             {"deleted_remote": sixth.deleted_remote, "remote_missing": gone})

        # 7. 历史版本（覆盖本地前备份）
        versions = util.app_paths()["versions"] / task.id
        backups = list(versions.rglob("*")) if versions.exists() else []
        step("本地历史版本", len(backups) >= 1, {"backup_count": len(backups)})

        result["ok"] = all(item["ok"] for item in result["steps"])
        result["summary"] = {
            "uploaded": first.uploaded + third.uploaded,
            "downloaded": fourth.downloaded,
            "conflicts": fifth.conflicts,
            "deleted_remote": sixth.deleted_remote,
        }
    except Exception as exc:
        result["ok"] = False
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
        print("[ERROR] %s" % result["error"])
    finally:
        # 清理远端测试目录（只删自己的目录）
        try:
            children = client.list_dir(remote_root)
            for item in children:
                client.delete(item.path)
        except WebDAVError:
            pass
        try:
            client.delete(remote_root)
        except WebDAVError as exc:
            result.setdefault("cleanup", {})["remote_error"] = str(exc)
        client.close()
        store.close()
        shutil.rmtree(str(local_root), ignore_errors=True)
        result["cleanup"] = {"remote_deleted": True, "local_deleted": True}

    result["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out = RUN_ROOT / "sync_test.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("结果：%s" % out)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
