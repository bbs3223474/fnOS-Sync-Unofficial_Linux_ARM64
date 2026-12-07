"""重命名/移动复用测试（需要校验服务提供 MD5）。"""

from __future__ import annotations

import hashlib
import os
import time
import unittest

from support import PROJECT_ROOT, SRC  # noqa: F401

import fnos_sync.engine as engine_mod


class MoveTests(unittest.TestCase):
    def _fixture(self):
        from support import SyncFixture

        fx = SyncFixture("move").start()
        self.addCleanup(fx.stop)
        return fx

    def _agent(self, hashes):
        class FakeAgent:
            def __init__(self, *args, **kwargs):
                pass

            def manifest(self, root):
                return dict(hashes), {"scan": {"scanning": False}}

            def rescan(self):
                return {}

        return FakeAgent

    def test_local_rename_reuses_remote_move(self) -> None:
        fx = self._fixture()
        payload = b"rename-me-" * 100
        fx.write_local("old.txt", payload)
        task = fx.make_task()
        first = fx.sync(task)
        self.assertEqual(first.status, "ok", first.message)

        os.replace(fx.local / "old.txt", fx.local / "new.txt")
        task.agent_root = "/vol1/test"
        fx.config.server.agent_url = "http://agent.invalid:5123"
        fx.config.server.set_agent_token("token")
        fake = self._agent({"old.txt": hashlib.md5(payload).hexdigest()})
        original = engine_mod.AgentClient
        engine_mod.AgentClient = fake
        try:
            result = fx.sync(task)
        finally:
            engine_mod.AgentClient = original
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual(result.moved, 1, result.message)
        self.assertEqual(result.uploaded, 0, result.message)
        self.assertTrue((fx.remote / "new.txt").exists())
        self.assertFalse((fx.remote / "old.txt").exists())
        self.assertEqual(fx.read_remote("new.txt"), payload)

    def test_local_move_into_new_directory(self) -> None:
        fx = self._fixture()
        payload = b"move-into-new-dir-" * 90
        fx.write_local("A/old.jpg", payload)
        task = fx.make_task()
        first = fx.sync(task)
        self.assertEqual(first.status, "ok", first.message)

        (fx.local / "B").mkdir()
        os.replace(fx.local / "A" / "old.jpg", fx.local / "B" / "old.jpg")
        task.agent_root = "/vol1/test"
        fx.config.server.agent_url = "http://agent.invalid:5123"
        fx.config.server.set_agent_token("token")
        fake = self._agent({"A/old.jpg": hashlib.md5(payload).hexdigest()})
        original = engine_mod.AgentClient
        engine_mod.AgentClient = fake
        try:
            result = fx.sync(task)
        finally:
            engine_mod.AgentClient = original
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual(result.moved, 1, result.message)
        self.assertEqual(result.uploaded, 0, result.message)
        self.assertTrue((fx.remote / "B" / "old.jpg").exists())
        self.assertFalse((fx.remote / "A" / "old.jpg").exists())
        self.assertEqual(fx.read_remote("B/old.jpg"), payload)

    def test_remote_rename_reuses_local_replace(self) -> None:
        fx = self._fixture()
        payload = b"remote-rename-" * 80
        fx.write_local("old.txt", payload)
        task = fx.make_task()
        first = fx.sync(task)
        self.assertEqual(first.status, "ok", first.message)

        os.replace(fx.remote / "old.txt", fx.remote / "new.txt")
        task.agent_root = "/vol1/test"
        fx.config.server.agent_url = "http://agent.invalid:5123"
        fx.config.server.set_agent_token("token")
        fake = self._agent({"new.txt": hashlib.md5(payload).hexdigest()})
        original = engine_mod.AgentClient
        engine_mod.AgentClient = fake
        try:
            result = fx.sync(task)
        finally:
            engine_mod.AgentClient = original
        self.assertEqual(result.status, "ok", result.message)
        self.assertEqual(result.moved, 1, result.message)
        self.assertEqual(result.downloaded, 0, result.message)
        self.assertTrue((fx.local / "new.txt").exists())
        self.assertFalse((fx.local / "old.txt").exists())
        self.assertEqual((fx.local / "new.txt").read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
