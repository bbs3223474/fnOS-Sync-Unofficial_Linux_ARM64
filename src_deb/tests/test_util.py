"""工具函数单元测试。"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from support import IsolatedEnvironment, TMP_ROOT

from fnos_sync import crypto, util


class PathUtilTests(unittest.TestCase):
    def test_normalize(self) -> None:
        self.assertEqual(util.normalize_rel("./a//b/"), "a/b")
        self.assertEqual(util.normalize_rel("/a/b"), "a/b")
        self.assertEqual(util.normalize_remote("a/b"), "/a/b")
        self.assertEqual(util.normalize_remote("//a//b/"), "/a/b")
        self.assertEqual(util.join_remote("/docs/", "a/b"), "/docs/a/b")
        self.assertEqual(util.join_remote("/", "a"), "/a")
        self.assertEqual(util.parent_remote("/a/b/c"), "/a/b")
        self.assertEqual(util.parent_remote("/a"), "/")

    def test_human_size(self) -> None:
        self.assertEqual(util.human_size(0), "0 B")
        self.assertEqual(util.human_size(999), "999 B")
        self.assertEqual(util.human_size(1024), "1.0 KB")
        self.assertEqual(util.human_size(1024 * 1024 * 3.5), "3.5 MB")

    def test_safe_local_path(self) -> None:
        with IsolatedEnvironment() as root:
            base = root / "base"
            base.mkdir()
            self.assertEqual(util.safe_local_path(base, "a/b"), base / "a" / "b")
            with self.assertRaises(ValueError):
                util.safe_local_path(base, "../escape")
            with self.assertRaises(ValueError):
                util.safe_local_path(base, "a/../../escape")

    def test_is_within(self) -> None:
        with IsolatedEnvironment() as root:
            child = root / "a" / "b"
            child.mkdir(parents=True)
            self.assertTrue(util.is_within(child, root))
            self.assertFalse(util.is_within(root, child))


class PatternTests(unittest.TestCase):
    def test_basename_rules(self) -> None:
        self.assertTrue(util.match_pattern("node_modules/x.js", "node_modules"))
        self.assertTrue(util.match_pattern("a/b/debug.log", "*.log"))
        self.assertTrue(util.match_pattern("deep/cache.tmp", "*.tmp"))
        self.assertFalse(util.match_pattern("keep.txt", "*.log"))

    def test_directory_rules(self) -> None:
        self.assertTrue(util.match_pattern(".git", ".git/"))
        self.assertTrue(util.match_pattern(".git/config", ".git/"))
        self.assertFalse(util.match_pattern("a.git/config", ".git/"))
        self.assertTrue(util.match_pattern("logs/2024/a.txt", "logs/"))
        self.assertTrue(util.match_pattern("build/output/a.o", "build/**"))
        self.assertTrue(util.match_pattern("a/b/c.txt", "a/**/c.txt"))

    def test_default_excludes(self) -> None:
        for path in (".git/config", "sub/.DS_Store", "@eaDir/thumb.jpg", "#recycle/x", "a.swp", "~$report.docx"):
            self.assertTrue(util.match_any(path, util.DEFAULT_EXCLUDES), path)
        self.assertFalse(util.match_any("docs/readme.md", util.DEFAULT_EXCLUDES))


class CryptoAndFileTests(unittest.TestCase):
    def test_secret_roundtrip(self) -> None:
        token = crypto.encrypt("密码 with unicode 🔐")
        self.assertTrue(crypto.is_encrypted(token))
        self.assertEqual(crypto.decrypt(token), "密码 with unicode 🔐")

    def test_tampered_secret_rejected(self) -> None:
        token = crypto.encrypt("secret")
        tampered = token[:-2] + ("AA" if token[-2:] != "AA" else "BB")
        self.assertEqual(crypto.decrypt(tampered), "")

    def test_empty_secret(self) -> None:
        self.assertEqual(crypto.encrypt(""), "")
        self.assertEqual(crypto.decrypt(""), "")

    def test_atomic_write_and_hash(self) -> None:
        with IsolatedEnvironment() as root:
            target = root / "data" / "file.bin"
            util.atomic_write_bytes(target, b"hello world")
            self.assertEqual(target.read_bytes(), b"hello world")
            import hashlib

            self.assertEqual(util.sha256_file(target), hashlib.sha256(b"hello world").hexdigest())
            util.atomic_write_text(target, "文本")
            self.assertEqual(target.read_text(encoding="utf-8"), "文本")

    def test_token_bucket_unlimited(self) -> None:
        bucket = util.TokenBucket(0)
        self.assertFalse(bucket.enabled)
        bucket.acquire(10 * 1024 * 1024)  # 不应阻塞

    def test_tail_log(self) -> None:
        with IsolatedEnvironment() as root:
            log = root / "log.txt"
            log.write_text("\n".join("line-%d" % i for i in range(50)), encoding="utf-8")
            lines = util.tail_log(log, lines=5)
            self.assertEqual(lines[-1], "line-49")
            self.assertEqual(len(lines), 5)


if __name__ == "__main__":
    unittest.main()
