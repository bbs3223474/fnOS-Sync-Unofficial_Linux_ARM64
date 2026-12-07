"""后台服务集成测试：启动守护进程、通过 IPC 触发同步并检查结果。"""

from __future__ import annotations

import threading
import time
import unittest
from pathlib import Path

from support import IsolatedEnvironment

from fnos_sync import client as ipc, config as cfg, util
from fnos_sync.daemon import SyncDaemon
from fnos_sync.store import StateStore

from mock_webdav import MockDAVServer


class DaemonIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = IsolatedEnvironment()
        self.root = self.env.__enter__()
        self.local = self.root / "local"
        self.local.mkdir()
        self.remote = self.root / "remote"
        self.remote.mkdir()
        self.server = MockDAVServer(self.remote, "u", "p").start()
        (self.local / "hello.txt").write_text("hello daemon", encoding="utf-8")

        config = cfg.AppConfig(path=util.config_file())
        config.server.url = self.server.url
        config.server.username = "u"
        config.server.set_password("p")
        config.general.notify = False
        task = cfg.Task.from_dict(
            {
                "name": "守护进程任务",
                "local_path": str(self.local),
                "remote_path": "/",
                "mode": cfg.MODE_TWO_WAY,
                "interval": 3600,
            }
        )
        config.add_task(task)
        config.save()
        self.task_id = task.id

        # 避免守护进程启动时立即自动同步，测试里手动触发
        bootstrap = StateStore()
        bootstrap.state_set(task.id, next_run=int(time.time()) + 3600, last_run=1)
        bootstrap.close()

        self.daemon = SyncDaemon(util.config_file())
        self.thread = threading.Thread(target=self.daemon.start, name="daemon-test", daemon=True)
        self.thread.start()
        deadline = time.time() + 10
        self.client = None
        while time.time() < deadline:
            try:
                self.client = ipc.DaemonClient(timeout=3)
                self.client.call("ping")
                break
            except Exception:
                self.client = None
                time.sleep(0.2)
        self.assertIsNotNone(self.client, "后台服务未能在 10 秒内启动")

    def tearDown(self) -> None:
        if self.client is not None:
            try:
                self.client.call("shutdown")
            except Exception:
                pass
            self.client.close()
        self.daemon.stop()
        self.thread.join(timeout=10)
        self.server.stop()
        self.env.__exit__(None, None, None)

    def _wait_task(self, timeout: float = 40.0) -> dict:
        deadline = time.time() + timeout
        last = {}
        while time.time() < deadline:
            status = self.client.call("status")
            for task in status.get("tasks") or []:
                if task.get("id") == self.task_id:
                    last = task
                    if not task.get("running") and task.get("last_result"):
                        return task
            time.sleep(0.4)
        self.fail("任务未在 %.0f 秒内完成：%s" % (timeout, last))

    def test_daemon_lifecycle_and_sync(self) -> None:
        status = self.client.call("status")
        self.assertEqual(status.get("daemon"), "running")
        self.assertEqual(len(status.get("tasks") or []), 1)

        self.client.call("task.run", id=self.task_id)
        task = self._wait_task()
        self.assertEqual(task.get("last_result"), "ok", task.get("last_error"))
        self.assertEqual((self.remote / "hello.txt").read_bytes(), b"hello daemon")

        history = self.client.call("history.list", limit=10)
        self.assertTrue(any(row.get("path") == "hello.txt" for row in history))

        self.client.call("pause")
        self.assertTrue(self.client.call("status").get("paused"))
        self.client.call("resume")
        self.assertFalse(self.client.call("status").get("paused"))

        config = self.client.call("config.get")
        self.assertEqual(config["server"]["password"], "********")
        self.assertTrue(config["server"]["has_password"])

        logs = self.client.call("log.tail", lines=20)
        self.assertTrue(logs)

    def test_task_add_update_remove(self) -> None:
        new_task = cfg.Task.from_dict(
            {"name": "第二个任务", "local_path": str(self.local), "remote_path": "/second", "interval": 600}
        )
        self.client.call("task.add", task=new_task.to_dict())
        self.assertEqual(len(self.client.call("task.list")), 2)
        data = new_task.to_dict()
        data["name"] = "改名后"
        self.client.call("task.update", task=data)
        names = [t["name"] for t in self.client.call("task.list")]
        self.assertIn("改名后", names)
        self.client.call("task.remove", id=new_task.id)
        self.assertEqual(len(self.client.call("task.list")), 1)


if __name__ == "__main__":
    unittest.main()
