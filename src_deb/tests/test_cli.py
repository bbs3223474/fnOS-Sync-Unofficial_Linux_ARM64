"""命令行入口测试（不依赖后台服务，直接操作配置与引擎）。"""

from __future__ import annotations

import io
import json
import unittest
from contextlib import redirect_stdout

from support import IsolatedEnvironment

from fnos_sync import cli, config as cfg, util

from mock_webdav import MockDAVServer


class CLITests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = IsolatedEnvironment()
        self.root = self.env.__enter__()
        self.remote = self.root / "remote"
        self.remote.mkdir()
        self.local = self.root / "local"
        self.local.mkdir()
        self.server = MockDAVServer(self.remote, "u", "p").start()
        config = cfg.AppConfig(path=util.config_file())
        config.server.url = self.server.url
        config.server.username = "u"
        config.server.set_password("p")
        config.save()

    def tearDown(self) -> None:
        self.server.stop()
        self.env.__exit__(None, None, None)

    def _run(self, argv, expect: int = 0):
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli.main(argv)
        self.assertEqual(code, expect, buffer.getvalue())
        return buffer.getvalue()

    def test_version(self) -> None:
        buffer = io.StringIO()
        with self.assertRaises(SystemExit) as ctx:
            with redirect_stdout(buffer):
                cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("fnos-sync", buffer.getvalue())

    def test_task_add_list_show(self) -> None:
        output = self._run(
            [
                "--json",
                "task",
                "add",
                "--name",
                "文档",
                "--local",
                str(self.local),
                "--remote",
                "/docs",
                "--mode",
                "upload",
                "--exclude",
                "*.tmp",
            ]
        )
        payload = json.loads(output)
        self.assertEqual(payload["name"], "文档")
        self.assertEqual(payload["mode"], "upload")

        output = self._run(["--json", "task", "list"])
        tasks = json.loads(output)
        self.assertEqual(len(tasks), 1)

        output = self._run(["--json", "task", "show", payload["id"]])
        self.assertEqual(json.loads(output)["remote_path"], "/docs")

    def test_status_without_daemon(self) -> None:
        output = self._run(["--json", "status"])
        payload = json.loads(output)
        self.assertEqual(payload["daemon"], "stopped")
        self.assertEqual(payload["server"]["url"], self.server.url)

    def test_config_show(self) -> None:
        output = self._run(["--json", "config", "show"])
        payload = json.loads(output)
        self.assertEqual(payload["server"]["username"], "u")
        self.assertEqual(payload["server"]["password"], "********")

    def test_config_server_updates(self) -> None:
        self._run(["config", "server", "--url", self.server.url, "--username", "u", "--password", "p", "--no-test"])
        config = cfg.AppConfig.load(util.config_file())
        self.assertEqual(config.server.get_password(), "p")

    def test_dry_run_sync(self) -> None:
        (self.local / "a.txt").write_text("hello", encoding="utf-8")
        self._run(["task", "add", "--local", str(self.local), "--remote", "/", "--name", "默认"])
        output = self._run(["sync", "--dry-run"])
        self.assertIn("预演", output)
        self.assertFalse((self.remote / "a.txt").exists())

    def test_sync_uploads(self) -> None:
        (self.local / "a.txt").write_text("hello", encoding="utf-8")
        self._run(["task", "add", "--local", str(self.local), "--remote", "/", "--name", "默认"])
        output = self._run(["sync"])
        self.assertIn("同步完成", output)
        self.assertEqual((self.remote / "a.txt").read_bytes(), b"hello")

    def test_conflicts_list_empty(self) -> None:
        output = self._run(["--json", "conflicts", "list"])
        self.assertEqual(json.loads(output), [])

    def test_history_empty(self) -> None:
        self.assertIn("暂无", self._run(["history"]))

    def test_doctor_offline(self) -> None:
        output = self._run(["doctor", "--no-network"])
        self.assertIn("飞牛同步", output)
        self.assertIn("Python", output)

    def test_unknown_command(self) -> None:
        with self.assertRaises(SystemExit):
            cli.main(["nosuch"])


if __name__ == "__main__":
    unittest.main()
