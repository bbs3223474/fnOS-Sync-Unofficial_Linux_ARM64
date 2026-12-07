#!/usr/bin/env python3
"""真机单向模式验收：

A. 仅下载：指向真实照片叶子目录（1 个 211 KB 文件），只下载这一个文件；
B. 仅上传：本地删除后 NAS 保留；
C. 仅下载：NAS 删除后本地保留。
所有测试目录在结束后清理。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
RUN_ROOT = PROJECT / "build" / "real_probe"
ENV_ROOT = RUN_ROOT / "env_oneway"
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
LEAF = BASE + "/2026年工作照片/20260727无会标"

stamp = time.strftime("%Y%m%d-%H%M%S")
result = {"steps": [], "ok": True}


def step(name, ok, detail=None):
    result["steps"].append({"step": name, "ok": bool(ok), "detail": detail})
    result["ok"] = result["ok"] and bool(ok)
    print(("[OK] " if ok else "[FAIL] ") + name)


def main() -> int:
    config = cfg.AppConfig(path=ENV_ROOT / "config" / "config.json")
    config.server.url = URL
    config.server.username = USER
    config.server.set_password(PASSWORD)
    config.server.verify_tls = False
    config.server.timeout = 30
    config.general.notify = False
    config.save()
    store = StateStore(ENV_ROOT / "state.db")
    engine = SyncEngine(config, store, logger=util.setup_logging("INFO", ENV_ROOT / "sync.log"))
    client = WebDAVClient(URL, USER, PASSWORD, verify_tls=False, timeout=30)

    dl_local = RUN_ROOT / ("oneway_dl_" + stamp)
    up_local = RUN_ROOT / ("oneway_up_" + stamp)
    up_remote = BASE + "/_fnos_sync_oneway_up_" + stamp
    dl_remote = BASE + "/_fnos_sync_oneway_dl_" + stamp

    try:
        # ---------- A. 真实照片叶子目录：仅下载单个文件 ----------
        info = client.stat(LEAF)
        entries = client.list_dir(LEAF) if info else []
        target_bytes = sum(x.size for x in entries if not x.is_dir)
        task_a = cfg.Task.from_dict({
            "name": "真机仅下载", "local_path": str(dl_local), "remote_path": LEAF,
            "mode": cfg.MODE_DOWNLOAD, "interval": 3600,
        })
        config.add_task(task_a)
        config.save()
        first = engine.sync_task(task_a)
        downloaded = list(dl_local.rglob("*")) if dl_local.exists() else []
        files = [p for p in downloaded if p.is_file()]
        header_ok = bool(files) and files[0].read_bytes()[:2] == b"\xff\xd8"
        step("仅下载：真实照片目录仅取 1 个文件", first.downloaded == 1 and len(files) == 1 and first.bytes_down == target_bytes,
             {"downloaded": first.downloaded, "bytes_down": first.bytes_down,
              "expected_bytes": target_bytes, "file": files[0].name if files else None,
              "jpeg_header": header_ok, "status": first.status})
        second = engine.sync_task(task_a)
        step("仅下载：二次同步零传输", second.downloaded == 0 and second.uploaded == 0,
             {"downloaded": second.downloaded, "uploaded": second.uploaded})
        remote_after = client.stat(LEAF)
        step("仅下载：未修改远端目录", remote_after is not None and remote_after.mtime == info.mtime,
             {"mtime_before": info.mtime if info else None,
              "mtime_after": remote_after.mtime if remote_after else None})

        # ---------- B. 仅上传：本地删除不删 NAS ----------
        up_local.mkdir(parents=True, exist_ok=True)
        (up_local / "a.txt").write_text("A", encoding="utf-8")
        (up_local / "b.txt").write_text("B", encoding="utf-8")
        task_b = cfg.Task.from_dict({
            "name": "真机仅上传", "local_path": str(up_local), "remote_path": up_remote,
            "mode": cfg.MODE_UPLOAD, "interval": 3600,
        })
        config.add_task(task_b)
        config.save()
        b1 = engine.sync_task(task_b)
        step("仅上传：初次上传", b1.uploaded == 2 and client.stat(up_remote + "/a.txt") is not None,
             {"uploaded": b1.uploaded, "status": b1.status, "errors": b1.errors[:2]})
        (up_local / "a.txt").unlink()
        b2 = engine.sync_task(task_b)
        step("仅上传：本地删除后 NAS 保留", client.stat(up_remote + "/a.txt") is not None and b2.deleted_remote == 0,
             {"remote_still_there": client.stat(up_remote + "/a.txt") is not None,
              "deleted_remote": b2.deleted_remote})
        client.delete(up_remote + "/b.txt")
        b3 = engine.sync_task(task_b)
        step("仅上传：NAS 删除后本地保留", (up_local / "b.txt").exists(),
             {"local_b_exists": (up_local / "b.txt").exists(), "deleted_local": b3.deleted_local})

        # ---------- C. 仅下载：NAS 删除不删本地 ----------
        client.makedirs(dl_remote)
        tmp = RUN_ROOT / "seed.txt"
        tmp.write_text("seed", encoding="utf-8")
        client.put_file(tmp, dl_remote + "/x.txt")
        client.put_file(tmp, dl_remote + "/y.txt")
        task_c = cfg.Task.from_dict({
            "name": "真机仅下载删除", "local_path": str(RUN_ROOT / ("oneway_dl2_" + stamp)),
            "remote_path": dl_remote, "mode": cfg.MODE_DOWNLOAD, "interval": 3600,
        })
        config.add_task(task_c)
        config.save()
        c1 = engine.sync_task(task_c)
        client.delete(dl_remote + "/x.txt")
        c2 = engine.sync_task(task_c)
        local_x = Path(task_c.local_path) / "x.txt"
        step("仅下载：NAS 删除后本地保留", c1.downloaded == 2 and local_x.exists() and c2.deleted_local == 0,
             {"downloaded": c1.downloaded, "local_kept": local_x.exists(), "deleted_local": c2.deleted_local})
    except Exception as exc:
        result["ok"] = False
        result["error"] = "%s: %s" % (type(exc).__name__, exc)
        print("[ERROR] %s" % result["error"])
    finally:
        for remote in (up_remote, dl_remote):
            try:
                for item in client.list_dir(remote):
                    client.delete(item.path)
                client.delete(remote)
            except WebDAVError:
                pass
        client.close()
        store.close()
        for path in (dl_local, up_local, RUN_ROOT / ("oneway_dl2_" + stamp)):
            shutil.rmtree(str(path), ignore_errors=True)
        result["cleanup"] = True

    result["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    out = RUN_ROOT / "oneway_test.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print("结果：%s" % out)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
