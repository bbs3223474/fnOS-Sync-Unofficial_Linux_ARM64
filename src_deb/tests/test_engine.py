"""同步引擎场景测试（对着模拟 fnOS WebDAV 服务器跑真实 HTTP 传输）。"""

from __future__ import annotations

import os
import time
import unittest
from pathlib import Path

from support import PROJECT_ROOT, SRC, SyncTestCase, SyncFixture  # noqa: F401

from fnos_sync import config as cfg, util
from fnos_sync.engine import SyncEngine


class InitialSyncTests(SyncTestCase):
    def test_initial_same_size_files_are_adopted(self) -> None:
        """首次建立基线时，两端大小相同的已有文件不应重复传输。"""
        payload = b"existing-content-" * 64
        self.fx.write_local("old.txt", payload, mtime=time.time() - 86400)
        self.fx.write_remote("old.txt", payload, mtime=time.time())
        task = self.fx.make_task()
        result = self.fx.sync(task)
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual((result.uploaded, result.downloaded), (0, 0))
        self.assertEqual(result.skipped, 1)
        self.assertIn("跳过", result.message)
        second = self.fx.sync(task)
        self.assertEqual((second.uploaded, second.downloaded), (0, 0))

    def test_agent_exact_md5_detects_different_content(self) -> None:
        """有校验服务时，同大小不同内容不会被当成相同文件。"""
        import hashlib
        import fnos_sync.engine as engine_mod

        local_bytes = b"A" * 1000
        remote_bytes = b"B" * 1000
        self.fx.write_local("same.bin", local_bytes, mtime=time.time() - 86400)
        self.fx.write_remote("same.bin", remote_bytes, mtime=time.time())
        self.fx.config.server.agent_url = "http://agent.invalid:5123"
        self.fx.config.server.set_agent_token("token")
        task = self.fx.make_task(agent_root="/vol1/test")
        expected = hashlib.md5(remote_bytes).hexdigest()

        class FakeAgent:
            def __init__(self, *args, **kwargs):
                pass

            def manifest(self, root):
                return {"same.bin": expected}, {"scan": {"scanning": False}}

        original = engine_mod.AgentClient
        engine_mod.AgentClient = FakeAgent
        try:
            result = self.fx.sync(task)
        finally:
            engine_mod.AgentClient = original
        self.assertEqual(result.downloaded, 1, result.message)
        self.assertEqual(self.fx.read_local("same.bin"), remote_bytes)
        self.assertIn("MD5", result.message)

    def test_initial_upload_tree(self) -> None:
        self.fx.write_local("a.txt", "hello")
        self.fx.write_local("sub/b.bin", b"\x00\x01" * 500)
        (self.fx.local / "emptydir").mkdir()
        task = self.fx.make_task()
        result = self.fx.sync(task)
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual(result.uploaded, 2)
        self.assertEqual(self.fx.read_remote("a.txt"), b"hello")
        self.assertEqual(self.fx.read_remote("sub/b.bin"), b"\x00\x01" * 500)
        self.assertTrue((self.fx.remote / "emptydir").is_dir())

    def test_second_run_is_noop(self) -> None:
        self.fx.write_local("a.txt", "hello")
        self.fx.write_local("sub/b.txt", "world")
        task = self.fx.make_task()
        self.fx.sync(task)
        result = self.fx.sync(task)
        self.assertEqual(result.status, "ok")
        self.assertEqual((result.uploaded, result.downloaded), (0, 0))

    def test_empty_file(self) -> None:
        self.fx.write_local("empty.dat", b"")
        task = self.fx.make_task()
        result = self.fx.sync(task)
        self.assertEqual(result.uploaded, 1)
        self.assertTrue(self.fx.remote_exists("empty.dat"))
        self.assertEqual(self.fx.read_remote("empty.dat"), b"")

    def test_nested_remote_root_created(self) -> None:
        self.fx.write_local("x.txt", "x")
        task = self.fx.make_task(remote_path="/deep/nested/dir")
        result = self.fx.sync(task)
        self.assertEqual(result.status, "ok", result.message)
        self.assertTrue((self.fx.remote / "deep" / "nested" / "dir" / "x.txt").exists())
        self.assertTrue((self.fx.remote / "deep").is_dir())


class ChangeDetectionTests(SyncTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fx.write_local("a.txt", "v1")
        self.task = self.fx.make_task()
        self.fx.sync(self.task)

    def test_local_modify_uploads(self) -> None:
        self.fx.write_local("a.txt", "v2-local")
        result = self.fx.sync(self.task)
        self.assertEqual(result.uploaded, 1)
        self.assertEqual(self.fx.read_remote("a.txt"), b"v2-local")

    def test_remote_modify_downloads(self) -> None:
        self.fx.write_remote("a.txt", "v2-remote")
        result = self.fx.sync(self.task)
        self.assertEqual(result.downloaded, 1)
        self.assertEqual(self.fx.read_local("a.txt"), b"v2-remote")

    def test_remote_new_file_downloaded(self) -> None:
        self.fx.write_remote("new.txt", "from nas")
        result = self.fx.sync(self.task)
        self.assertEqual(result.downloaded, 1)
        self.assertEqual(self.fx.read_local("new.txt"), b"from nas")

    def test_dry_run_does_not_touch_remote(self) -> None:
        self.fx.write_local("b.txt", "b")
        result = self.fx.sync(self.task, dry_run=True)
        self.assertEqual(result.status, "dry-run")
        self.assertEqual(result.planned.get("upload"), 1)
        self.assertFalse(self.fx.remote_exists("b.txt"))


class ConflictTests(SyncTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fx.write_local("a.txt", "base")
        self.task = self.fx.make_task()
        self.fx.sync(self.task)

    def test_newer_remote_wins(self) -> None:
        now = time.time()
        self.fx.write_local("a.txt", "local-edit", mtime=now - 60)
        self.fx.write_remote("a.txt", "remote-edit", mtime=now + 120)
        result = self.fx.sync(self.task)
        self.assertEqual(result.conflicts, 1)
        self.assertEqual(self.fx.read_local("a.txt"), b"remote-edit")

    def test_newer_local_wins(self) -> None:
        now = time.time()
        self.fx.write_local("a.txt", "local-edit", mtime=now + 120)
        self.fx.write_remote("a.txt", "remote-edit", mtime=now - 60)
        result = self.fx.sync(self.task)
        self.assertEqual(result.conflicts, 1)
        self.assertEqual(self.fx.read_remote("a.txt"), b"local-edit")

    def test_keep_both_creates_conflict_copy(self) -> None:
        now = time.time()
        self.fx.write_local("a.txt", "local-edit", mtime=now + 10)
        self.fx.write_remote("a.txt", "remote-edit", mtime=now + 20)
        self.task.conflict = cfg.CONFLICT_BOTH
        self.fx.config.save()
        result = self.fx.sync(self.task)
        self.assertEqual(result.conflicts, 1)
        self.assertEqual(self.fx.read_local("a.txt"), b"local-edit")
        self.assertEqual(self.fx.read_remote("a.txt"), b"local-edit")
        copies = [p for p in self.fx.local.iterdir() if "冲突副本" in p.name]
        self.assertEqual(len(copies), 1, [p.name for p in self.fx.local.iterdir()])
        self.assertEqual(copies[0].read_bytes(), b"remote-edit")

    def test_conflict_recorded_in_store(self) -> None:
        now = time.time()
        self.fx.write_local("a.txt", "local-edit", mtime=now + 10)
        self.fx.write_remote("a.txt", "remote-edit", mtime=now + 20)
        self.fx.sync(self.task)
        records = self.fx.store.conflict_list(status="all")
        self.assertGreaterEqual(len(records), 1)
        self.assertEqual(records[0]["path"], "a.txt")


class DeleteTests(SyncTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.fx.write_local("a.txt", "a")
        self.fx.write_local("dir/b.txt", "b")
        self.task = self.fx.make_task()
        self.fx.sync(self.task)

    def test_local_delete_propagates(self) -> None:
        (self.fx.local / "a.txt").unlink()
        result = self.fx.sync(self.task)
        self.assertEqual(result.deleted_remote, 1)
        self.assertFalse(self.fx.remote_exists("a.txt"))

    def test_remote_delete_propagates(self) -> None:
        (self.fx.remote / "a.txt").unlink()
        result = self.fx.sync(self.task)
        self.assertEqual(result.deleted_local, 1)
        self.assertFalse(self.fx.local_exists("a.txt"))

    def test_directory_delete(self) -> None:
        import shutil

        shutil.rmtree(str(self.fx.local / "dir"))
        result = self.fx.sync(self.task)
        self.assertEqual(result.status, "ok", result.message)
        self.assertFalse((self.fx.remote / "docs" / "dir").exists())

    def test_no_delete_propagation_keeps_file(self) -> None:
        self.task.delete_propagation = False
        (self.fx.local / "a.txt").unlink()
        first = self.fx.sync(self.task)
        second = self.fx.sync(self.task)
        self.assertTrue(self.fx.remote_exists("a.txt"))
        self.assertFalse(self.fx.local_exists("a.txt"))
        self.assertEqual(first.deleted_remote, 0)
        self.assertEqual(second.deleted_remote, 0)


class ModeTests(SyncTestCase):
    def test_upload_mode_ignores_remote_only_and_keeps_local_authority(self) -> None:
        self.fx.write_remote("nas-only.txt", "nas")
        self.fx.write_local("mine.txt", "mine")
        task = self.fx.make_task(mode=cfg.MODE_UPLOAD)
        result = self.fx.sync(task)
        self.assertEqual(result.status, "ok")
        self.assertFalse(self.fx.local_exists("nas-only.txt"))
        self.assertTrue(self.fx.remote_exists("mine.txt"))
        self.fx.write_local("mine.txt", "mine-v2")
        self.fx.sync(task)
        self.assertEqual(self.fx.read_remote("mine.txt"), b"mine-v2")

    def test_upload_mode_overwrites_remote_edits(self) -> None:
        self.fx.write_local("a.txt", "local")
        task = self.fx.make_task(mode=cfg.MODE_UPLOAD)
        self.fx.sync(task)
        self.fx.write_remote("a.txt", "nas-edit", mtime=time.time() + 30)
        self.fx.sync(task)
        self.assertEqual(self.fx.read_remote("a.txt"), b"local")

    def test_download_mode(self) -> None:
        self.fx.write_remote("r.txt", "remote")
        self.fx.write_local("extra.txt", "extra")
        task = self.fx.make_task(mode=cfg.MODE_DOWNLOAD)
        result = self.fx.sync(task)
        self.assertEqual(result.downloaded, 1)
        self.assertEqual(self.fx.read_local("r.txt"), b"remote")
        self.assertFalse(self.fx.remote_exists("extra.txt"))

    def test_download_mode_restores_local_edits(self) -> None:
        self.fx.write_remote("r.txt", "remote")
        task = self.fx.make_task(mode=cfg.MODE_DOWNLOAD)
        self.fx.sync(task)
        self.fx.write_local("r.txt", "local-tamper")
        self.fx.sync(task)
        self.assertEqual(self.fx.read_local("r.txt"), b"remote")

    def test_download_mode_keeps_local_when_remote_deleted(self) -> None:
        """官方语义：仅下载模式下 NAS 删除文件，电脑端文件保留。"""
        self.fx.write_remote("r.txt", "remote")
        task = self.fx.make_task(mode=cfg.MODE_DOWNLOAD)
        self.fx.sync(task)
        (self.fx.remote / "r.txt").unlink()
        first = self.fx.sync(task)
        second = self.fx.sync(task)
        self.assertTrue(self.fx.local_exists("r.txt"))
        self.assertEqual(first.deleted_local, 0)
        self.assertEqual(second.deleted_local, 0)

    def test_upload_mode_keeps_nas_when_local_deleted(self) -> None:
        """官方语义：仅上传模式下电脑端删除文件，NAS 文件保留。"""
        self.fx.write_local("a.txt", "a")
        task = self.fx.make_task(mode=cfg.MODE_UPLOAD)
        self.fx.sync(task)
        (self.fx.local / "a.txt").unlink()
        self.fx.sync(task)
        self.fx.sync(task)
        self.assertTrue(self.fx.remote_exists("a.txt"))


class FilterTests(SyncTestCase):
    def test_default_and_custom_excludes(self) -> None:
        self.fx.write_local("keep.txt", "k")
        self.fx.write_local("node_modules/pkg/index.js", "x")
        self.fx.write_local(".git/config", "x")
        self.fx.write_local("debug.log", "x")
        self.fx.write_local("sub/cache.tmp", "x")
        task = self.fx.make_task(excludes=["*.log", "node_modules", "*.tmp"])
        result = self.fx.sync(task)
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual(result.uploaded, 1)
        self.assertTrue(self.fx.remote_exists("keep.txt"))
        self.assertFalse(self.fx.remote_exists("node_modules"))
        self.assertFalse(self.fx.remote_exists(".git"))
        self.assertFalse(self.fx.remote_exists("debug.log"))
        self.assertFalse(self.fx.remote_exists("sub/cache.tmp"))

    def test_size_and_hidden_filters(self) -> None:
        self.fx.write_local("small.bin", b"x" * 10)
        self.fx.write_local("big.bin", b"x" * (2 * 1024 * 1024))
        self.fx.write_local("normal.txt", b"n" * 4096)
        self.fx.write_local(".hidden.txt", "h")
        task = self.fx.make_task(
            exclude_hidden=True,
            min_size=1024,
            max_size=1024 * 1024,
        )
        result = self.fx.sync(task)
        self.assertEqual(result.status, "ok", result.message)
        self.assertTrue(self.fx.remote_exists("normal.txt"))
        self.assertFalse(self.fx.remote_exists("small.bin"))
        self.assertFalse(self.fx.remote_exists("big.bin"))
        self.assertFalse(self.fx.remote_exists(".hidden.txt"))

    def test_new_filter_does_not_delete_tracked_remote_files(self) -> None:
        self.fx.write_local("keep.txt", "k")
        self.fx.write_local("debug.log", "log")
        task = self.fx.make_task()
        self.fx.sync(task)
        self.assertTrue(self.fx.remote_exists("debug.log"))
        task.excludes = ["*.log"]
        result = self.fx.sync(task)
        self.assertEqual(result.deleted_remote, 0)
        self.assertTrue(self.fx.remote_exists("debug.log"))
        self.assertTrue(self.fx.local_exists("debug.log"))


class EdgeCaseTests(SyncTestCase):
    def test_unicode_and_spaces(self) -> None:
        names = ["文档 说明.txt", "子目录/图片 🚀.png", "100% 完成.md", "a#b&c.txt"]
        for index, name in enumerate(names):
            self.fx.write_local(name, ("内容 %d" % index).encode("utf-8"))
        task = self.fx.make_task()
        result = self.fx.sync(task)
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual(result.uploaded, len(names))
        for name in names:
            self.assertTrue(self.fx.remote_exists(name), name)
        self.fx.write_remote("新增 文件.txt", "来自 NAS")
        self.fx.sync(task)
        self.assertEqual(self.fx.read_local("新增 文件.txt"), "来自 NAS".encode("utf-8"))

    def test_remote_mtime_is_applied_locally(self) -> None:
        stamp = time.time() - 86400
        self.fx.write_remote("old.txt", "old", mtime=stamp)
        task = self.fx.make_task()
        self.fx.sync(task)
        local_mtime = os.stat(str(self.fx.local / "old.txt")).st_mtime
        self.assertAlmostEqual(local_mtime, stamp, delta=3)

    def test_auth_failure_reports_error(self) -> None:
        self.fx.write_local("a.txt", "a")
        self.fx.config.server.set_password("wrong")
        task = self.fx.make_task()
        result = self.fx.sync(task)
        self.assertEqual(result.status, "error")
        self.assertIn("认证", result.message)

    def test_missing_local_root_errors(self) -> None:
        task = self.fx.make_task()
        task.local_path = str(self.fx.root / "does-not-exist")
        result = self.fx.sync(task)
        self.assertEqual(result.status, "error")
        self.assertIn("不存在", result.message)

    def test_local_versions_created_on_overwrite(self) -> None:
        self.fx.write_local("a.txt", "v1")
        task = self.fx.make_task()
        self.fx.sync(task)
        self.fx.write_remote("a.txt", "v2")
        self.fx.sync(task)
        versions = util.app_paths()["versions"] / task.id / "a.txt"
        backups = list(versions.glob("*")) if versions.exists() else []
        self.assertTrue(backups, "应存在本地历史版本")
        self.assertEqual(backups[0].read_bytes(), b"v1")

    def test_large_file_roundtrip(self) -> None:
        payload = os.urandom(3 * 1024 * 1024 + 123)
        self.fx.write_local("big.bin", payload)
        task = self.fx.make_task()
        result = self.fx.sync(task)
        self.assertEqual(result.uploaded, 1)
        self.assertEqual(self.fx.read_remote("big.bin"), payload)
        (self.fx.local / "big.bin").unlink()
        self.fx.write_remote("big2.bin", payload)
        self.fx.sync(task)
        self.assertEqual(self.fx.read_local("big2.bin"), payload)


if __name__ == "__main__":
    unittest.main()
