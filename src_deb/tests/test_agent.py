"""fnOS 校验服务（fpk 应用）接口测试。"""

from __future__ import annotations

import hashlib
import os
import socket
import subprocess
import sys
import time
import unittest
from pathlib import Path

from support import PROJECT_ROOT, TMP_ROOT, IsolatedEnvironment

from fnos_sync.agent import AgentClient, AgentError

AGENT = PROJECT_ROOT / "server" / "fnos-sync-agent" / "app" / "agent" / "agent.py"


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


class AgentServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = IsolatedEnvironment()
        self.base = self.env.__enter__()
        self.root = self.base / "photos"
        self.root.mkdir()
        (self.root / "a.txt").write_text("hello-agent", encoding="utf-8")
        (self.root / "sub").mkdir()
        (self.root / "sub" / "b.bin").write_bytes(bytes(range(256)) * 32)
        self.data = self.base / "data"
        self.data.mkdir()
        self.token = "test-token-0123456789"
        config = self.base / "config.json"
        config.write_text('{"token": "%s"}' % self.token, encoding="utf-8")
        self.port = _free_port()
        self.proc = subprocess.Popen(
            [
                sys.executable,
                str(AGENT),
                "--config",
                str(config),
                "--data",
                str(self.data),
                "--port",
                str(self.port),
                "--roots",
                str(self.root),
                "--interval",
                "3600",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.client = AgentClient("http://127.0.0.1:%d" % self.port, self.token, timeout=20)
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                self.client.ping()
                break
            except AgentError:
                time.sleep(0.2)
        else:
            self.fail("校验服务未启动")
        # 服务默认不后台扫描，主动触发一次
        self.client.rescan()
        time.sleep(0.3)

    def tearDown(self) -> None:
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.env.__exit__(None, None, None)

    def _wait_manifest(self, count: int = 2, timeout: float = 20.0):
        deadline = time.time() + timeout
        last = ({}, {})
        while time.time() < deadline:
            try:
                last = self.client.manifest(str(self.root))
            except AgentError:
                time.sleep(0.2)
                continue
            if len(last[0]) >= count:
                return last
            time.sleep(0.3)
        return last

    def test_manifest_and_md5(self) -> None:
        hashes, meta = self._wait_manifest()
        self.assertIn("a.txt", hashes)
        self.assertIn("sub/b.bin", hashes)
        self.assertEqual(hashes["a.txt"], hashlib.md5(b"hello-agent").hexdigest())
        self.assertEqual(hashes["sub/b.bin"], hashlib.md5((self.root / "sub" / "b.bin").read_bytes()).hexdigest())
        self.assertEqual(meta["root"], str(self.root.resolve()))

    def test_rehash_after_change(self) -> None:
        self._wait_manifest()
        time.sleep(1.1)
        (self.root / "a.txt").write_text("hello-agent-v2", encoding="utf-8")
        os.utime(str(self.root / "a.txt"), None)
        import urllib.request

        req = urllib.request.Request(
            "http://127.0.0.1:%d/v1/rescan" % self.port,
            data=b"{}",
            headers={"X-Auth-Token": self.token, "Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=10).read()
        deadline = time.time() + 20
        expected = hashlib.md5(b"hello-agent-v2").hexdigest()
        while time.time() < deadline:
            hashes, _ = self.client.manifest(str(self.root))
            if hashes.get("a.txt") == expected:
                return
            time.sleep(0.4)
        self.fail("修改后的文件未被重新计算")

    def test_auth_and_root_validation(self) -> None:
        bad = AgentClient("http://127.0.0.1:%d" % self.port, "wrong-token-000000", timeout=10)
        with self.assertRaises(AgentError):
            bad.ping()
        good = AgentClient("http://127.0.0.1:%d" % self.port, self.token, timeout=10)
        with self.assertRaises(AgentError) as ctx:
            good.manifest(str(self.base))
        self.assertIn("403", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
