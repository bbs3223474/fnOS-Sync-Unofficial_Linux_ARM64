#!/usr/bin/env python3
"""导出 fpk 源码包（tar.gz + zip），保留可执行位。"""
from __future__ import annotations

import shutil
import tarfile
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
SRC = PROJECT / "server" / "fnos-sync-agent"
STAGE = PROJECT / "build" / "fpk-src"
OUT = PROJECT / "dist"
VERSION = "1.0.6"
for _line in (SRC / "manifest").read_text(encoding="utf-8").splitlines():
    if _line.strip().startswith("version"):
        VERSION = _line.split("=", 1)[1].strip()

README = PROJECT / "server" / "fpk-src-readme.md"
BUILD = PROJECT / "server" / "build-fpk.sh"
LICENSE = """MIT License

Copyright (c) 2026 Asahi380_dsh

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""


def main() -> int:
    if STAGE.exists():
        shutil.rmtree(STAGE)
    target = STAGE / "syncchecksum"
    target.mkdir(parents=True)
    for item in SRC.iterdir():
        if item.name.endswith(".fpk") or item.name == ".DS_Store":
            continue
        if item.is_dir():
            shutil.copytree(item, target / item.name, ignore=shutil.ignore_patterns("__pycache__", "*.fpk", ".DS_Store"))
        else:
            shutil.copy2(item, target / item.name)
    shutil.copy2(README, STAGE / "README.md")
    (STAGE / "LICENSE").write_text(LICENSE, encoding="utf-8")
    build = STAGE / "build.sh"
    build.write_text(BUILD.read_text(encoding="utf-8"), encoding="utf-8")
    build.chmod(0o755)

    # 确保 cmd 脚本可执行
    for script in (target / "cmd").iterdir():
        if script.is_file():
            script.chmod(0o755)

    OUT.mkdir(parents=True, exist_ok=True)
    tar_path = OUT / f"sync-checksum-service-{VERSION}-fpk-src.tar.gz"
    with tarfile.open(tar_path, "w:gz", compresslevel=9) as tar:
        for path in sorted(STAGE.rglob("*")):
            rel = path.relative_to(STAGE).as_posix()
            arc = f"sync-checksum-service-{VERSION}-fpk-src/" + rel
            info = tarfile.TarInfo(arc)
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            info.mtime = int(path.stat().st_mtime)
            if path.is_dir():
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
                continue
            executable = path.name == "build.sh" or path.parent.name == "cmd"
            info.mode = 0o755 if executable else 0o644
            data = path.read_bytes()
            info.size = len(data)
            info.type = tarfile.REGTYPE
            tar.addfile(info, __import__("io").BytesIO(data))

    zip_path = OUT / f"sync-checksum-service-{VERSION}-fpk-src.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(STAGE.rglob("*")):
            rel = path.relative_to(STAGE).as_posix()
            arc = f"sync-checksum-service-{VERSION}-fpk-src/" + rel
            if path.is_dir():
                zf.writestr(arc + "/", b"")
                continue
            info = zipfile.ZipInfo(arc)
            info.external_attr = (0o755 if path.name in ("build.sh",) or path.parent.name == "cmd" else 0o644) << 16
            zf.writestr(info, path.read_bytes())

    import hashlib

    for path in (tar_path, zip_path):
        print(path.name, path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
