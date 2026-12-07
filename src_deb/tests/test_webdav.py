"""WebDAV 客户端测试（对着模拟服务器）。"""

from __future__ import annotations

import unittest
from pathlib import Path

from support import IsolatedEnvironment, TMP_ROOT

from fnos_sync import util
from fnos_sync.webdav import WebDAVClient, WebDAVError

from mock_webdav import MockDAVServer


class WebDAVTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = IsolatedEnvironment()
        self.root = self.env.__enter__()
        self.remote = self.root / "remote"
        self.remote.mkdir()
        self.local = self.root / "local"
        self.local.mkdir()
        self.server = MockDAVServer(self.remote, "user", "pass").start()
        self.client = WebDAVClient(self.server.url, "user", "pass")

    def tearDown(self) -> None:
        self.client.close()
        self.server.stop()
        self.env.__exit__(None, None, None)

    def test_auth_success_and_failure(self) -> None:
        info = self.client.test()
        self.assertTrue(info["ok"], info)
        bad = WebDAVClient(self.server.url, "user", "wrong")
        with self.assertRaises(WebDAVError) as ctx:
            bad.stat("/")
        self.assertEqual(ctx.exception.kind, "auth")

    def test_put_stat_get(self) -> None:
        source = self.local / "hello.txt"
        source.write_bytes(b"hello dav")
        written, etag = self.client.put_file(source, "/hello.txt")
        self.assertEqual(written, 9)
        info = self.client.stat("/hello.txt")
        self.assertIsNotNone(info)
        self.assertEqual(info.size, 9)
        self.assertFalse(info.is_dir)
        target = self.local / "downloaded.txt"
        size, _, _ = self.client.get_file("/hello.txt", target)
        self.assertEqual(size, 9)
        self.assertEqual(target.read_bytes(), b"hello dav")

    def test_makedirs_and_list(self) -> None:
        self.client.makedirs("/a/b/c")
        self.assertTrue((self.remote / "a" / "b" / "c").is_dir())
        (self.remote / "a" / "b" / "c" / "x.txt").write_bytes(b"x")
        children = self.client.list_dir("/a/b/c")
        self.assertEqual([c.path for c in children], ["/a/b/c/x.txt"])
        self.assertTrue(self.client.exists("/a/b/c"))

    def test_walk(self) -> None:
        (self.remote / "docs" / "sub").mkdir(parents=True)
        (self.remote / "docs" / "a.txt").write_bytes(b"a")
        (self.remote / "docs" / "sub" / "b.txt").write_bytes(b"b")
        items = self.client.walk("/docs")
        paths = {item.path for item in items}
        self.assertIn("/docs/a.txt", paths)
        self.assertIn("/docs/sub/b.txt", paths)

    def test_delete_and_move(self) -> None:
        (self.remote / "old.txt").write_bytes(b"1")
        self.client.move("/old.txt", "/new.txt")
        self.assertFalse((self.remote / "old.txt").exists())
        self.assertTrue((self.remote / "new.txt").exists())
        self.client.delete("/new.txt")
        self.assertFalse((self.remote / "new.txt").exists())
        # 删除不存在的文件不应报错
        self.client.delete("/new.txt")

    def test_unicode_paths(self) -> None:
        source = self.local / "报告 2026.txt"
        source.write_bytes(b"data")
        self.client.put_file(source, "/我的文件/报告 100%.txt")
        self.assertTrue((self.remote / "我的文件" / "报告 100%.txt").exists())
        target = self.local / "out.txt"
        self.client.get_file("/我的文件/报告 100%.txt", target)
        self.assertEqual(target.read_bytes(), b"data")

    def test_missing_paths(self) -> None:
        self.assertIsNone(self.client.stat("/nope.txt"))
        with self.assertRaises(WebDAVError) as ctx:
            self.client.list_dir("/nope")
        self.assertEqual(ctx.exception.status, 404)

    def test_quota_and_probe(self) -> None:
        info = self.client.test()
        self.assertTrue(info["ok"])
        self.assertTrue(info["root_writable"])
        self.assertIsInstance(info.get("quota"), dict)

    def test_network_error(self) -> None:
        offline = WebDAVClient("http://127.0.0.1:1", "u", "p", timeout=2)
        with self.assertRaises(WebDAVError) as ctx:
            offline.stat("/")
        self.assertEqual(ctx.exception.kind, "network")

    def test_hash_is_consistent(self) -> None:
        source = self.local / "hash.bin"
        payload = bytes(range(256)) * 64
        source.write_bytes(payload)
        self.client.put_file(source, "/hash.bin")
        self.assertEqual(util.sha256_file(source), util.sha256_file(self.remote / "hash.bin"))


if __name__ == "__main__":
    unittest.main()
