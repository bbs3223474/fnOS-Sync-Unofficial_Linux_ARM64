"""配置与状态库单元测试。"""

from __future__ import annotations

import os
import time
import unittest

from support import IsolatedEnvironment

from fnos_sync import config as cfg, crypto, util
from fnos_sync.store import Baseline, StateStore


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = IsolatedEnvironment()
        self.root = self.env.__enter__()
        self.path = self.root / "config.json"

    def tearDown(self) -> None:
        self.env.__exit__(None, None, None)

    def test_defaults_and_roundtrip(self) -> None:
        config = cfg.AppConfig.load(self.path)
        self.assertEqual(config.version, cfg.CONFIG_VERSION)
        self.assertEqual(config.general.concurrency, 2)
        config.server.url = "http://nas.local:5005"
        config.server.username = "alice"
        config.server.set_password("s3cret")
        task = cfg.Task.from_dict(
            {
                "name": "文档",
                "local_path": str(self.root / "docs"),
                "remote_path": "我的文件/文档",
                "mode": cfg.MODE_UPLOAD,
                "excludes": ["*.tmp"],
            }
        )
        config.add_task(task)
        config.save()
        loaded = cfg.AppConfig.load(self.path)
        self.assertEqual(loaded.server.url, "http://nas.local:5005")
        self.assertEqual(loaded.server.get_password(), "s3cret")
        self.assertEqual(len(loaded.tasks), 1)
        self.assertEqual(loaded.tasks[0].mode, cfg.MODE_UPLOAD)
        self.assertEqual(loaded.tasks[0].remote_path, "/我的文件/文档")
        self.assertEqual(loaded.tasks[0].excludes, ["*.tmp"])

    def test_password_not_plaintext_on_disk(self) -> None:
        config = cfg.AppConfig.load(self.path)
        config.server.set_password("plain-text-password")
        config.save()
        raw = self.path.read_text(encoding="utf-8")
        self.assertNotIn("plain-text-password", raw)
        self.assertTrue(crypto.is_encrypted(config.server.password))

    def test_redacted(self) -> None:
        config = cfg.AppConfig.load(self.path)
        config.server.set_password("x")
        data = config.server.redacted()
        self.assertEqual(data["password"], "********")
        self.assertTrue(data["has_password"])

    def test_task_validation(self) -> None:
        task = cfg.Task.from_dict({"name": "", "local_path": "relative/path", "remote_path": "x", "interval": 1})
        errors = task.validate()
        self.assertTrue(any("绝对路径" in e for e in errors))
        self.assertEqual(task.interval, 5)
        self.assertEqual(task.remote_path, "/x")
        self.assertEqual(task.name, "path")

    def test_bandwidth_split_and_legacy(self) -> None:
        legacy = cfg.Task.from_dict(
            {"name": "a", "local_path": str(self.root), "remote_path": "/", "bandwidth_kbps": 100}
        )
        self.assertEqual(legacy.upload_bps, 100 * 1024)
        self.assertEqual(legacy.download_bps, 100 * 1024)

        split = cfg.Task.from_dict(
            {
                "name": "b",
                "local_path": str(self.root),
                "remote_path": "/",
                "upload_bps": 0,
                "download_bps": 2 * 1024 * 1024,
            }
        )
        self.assertEqual(split.upload_bps, 0)
        self.assertEqual(split.download_bps, 2 * 1024 * 1024)
        roundtrip = cfg.Task.from_dict(split.to_dict())
        self.assertEqual(roundtrip.upload_bps, 0)
        self.assertEqual(roundtrip.download_bps, 2 * 1024 * 1024)

    def test_add_update_remove(self) -> None:
        config = cfg.AppConfig.load(self.path)
        task = cfg.Task.from_dict({"name": "a", "local_path": str(self.root), "remote_path": "/"})
        config.add_task(task)
        task.name = "b"
        config.update_task(task)
        self.assertEqual(config.get_task(task.id).name, "b")
        self.assertTrue(config.remove_task(task.id))
        self.assertEqual(config.tasks, [])

    def test_config_validate(self) -> None:
        config = cfg.AppConfig.load(self.path)
        errors = config.validate()
        self.assertTrue(any("NAS 地址" in e for e in errors))
        self.assertTrue(any("用户名" in e for e in errors))
        config.server.url = "ftp://x"
        config.server.username = "u"
        errors = config.validate()
        self.assertTrue(any("http" in e for e in errors))

    def test_general_clamp(self) -> None:
        general = cfg.General.from_dict({"concurrency": 99, "max_versions": -3})
        self.assertEqual(general.concurrency, 8)
        self.assertEqual(general.max_versions, 0)


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = IsolatedEnvironment()
        self.root = self.env.__enter__()
        self.store = StateStore(self.root / "state.db")

    def tearDown(self) -> None:
        self.store.close()
        self.env.__exit__(None, None, None)

    def test_baseline_crud(self) -> None:
        item = Baseline(path="a/b.txt", kind="file", l_size=10, l_mtime=123, r_etag="etag", r_size=10, r_mtime=120)
        self.store.baseline_upsert("t1", [item])
        loaded = self.store.baseline_load("t1")
        self.assertIn("a/b.txt", loaded)
        self.assertEqual(loaded["a/b.txt"].r_etag, "etag")
        self.store.baseline_delete("t1", ["a/b.txt"])
        self.assertEqual(self.store.baseline_load("t1"), {})

    def test_baseline_upsert_updates(self) -> None:
        self.store.baseline_upsert("t1", [Baseline(path="x", l_size=1)])
        self.store.baseline_upsert("t1", [Baseline(path="x", l_size=2)])
        self.assertEqual(self.store.baseline_load("t1")["x"].l_size, 2)
        self.assertEqual(self.store.baseline_count("t1"), 1)

    def test_state(self) -> None:
        self.store.state_set("t1", last_run=100, last_result="ok", detail={"uploaded": 3})
        state = self.store.state_get("t1")
        self.assertEqual(state["last_run"], 100)
        self.assertEqual(state["detail"]["uploaded"], 3)
        self.store.state_set("t1", last_result="error")
        self.assertEqual(self.store.state_get("t1")["last_result"], "error")

    def test_history_and_prune(self) -> None:
        self.store.history_add("t1", "upload", "a.txt", size=5)
        rows = self.store.history_list()
        self.assertEqual(rows[0]["path"], "a.txt")
        self.store.history_add("t1", "download", "b.txt")
        self.assertEqual(len(self.store.history_list(limit=10)), 2)
        self.store.history_prune(keep_days=0)
        self.assertEqual(self.store.history_list(), [])

    def test_conflicts(self) -> None:
        cid = self.store.conflict_add("t1", "a.txt", note="冲突")
        self.assertEqual(self.store.conflict_count(), 1)
        rows = self.store.conflict_list()
        self.assertEqual(rows[0]["id"], cid)
        self.assertTrue(self.store.conflict_resolve(cid, "resolved", "ok"))
        self.assertEqual(self.store.conflict_count(), 0)

    def test_forget_task(self) -> None:
        self.store.baseline_upsert("t1", [Baseline(path="a")])
        self.store.state_set("t1", last_run=1)
        self.store.forget_task("t1")
        self.assertEqual(self.store.baseline_load("t1"), {})
        self.assertEqual(self.store.state_get("t1"), {})


if __name__ == "__main__":
    unittest.main()
