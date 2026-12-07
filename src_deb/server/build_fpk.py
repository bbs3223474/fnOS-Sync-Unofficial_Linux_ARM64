#!/usr/bin/env python3
"""构建 fnOS 校验服务 fpk，并修正 Windows 下丢失的可执行位。

用法::

    python3 server/build_fpk.py
    python3 server/build_fpk.py --fnpack /usr/local/bin/fnpack
"""

from __future__ import annotations

import argparse
import gzip
import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
APP_DIR = PROJECT / "server" / "fnos-sync-agent"
DIST = PROJECT / "dist"


def default_fnpack() -> Path:
    for candidate in (
        PROJECT / "build" / "fnpack" / "fnpack.exe",
        PROJECT / "build" / "fnpack" / "fnpack",
        Path("/usr/local/bin/fnpack"),
    ):
        if candidate.exists():
            return candidate
    return Path("fnpack")


def build(fnpack: Path) -> Path:
    result = subprocess.run(
        [str(fnpack), "build", "--nosign"],
        cwd=str(APP_DIR),
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise SystemExit("fnpack build failed:\n%s\n%s" % (result.stdout, result.stderr))
    produced_candidates = sorted(APP_DIR.glob("*.fpk"), key=lambda p: p.stat().st_mtime)
    if not produced_candidates:
        raise SystemExit("未找到 fnpack 输出")
    produced = produced_candidates[-1]

    # 重新打包 tar，修正可执行位（Windows 构建时 fnpack 会写成 0666）
    raw = produced.read_bytes()
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as source:
        members = [(m, source.extractfile(m).read() if m.isfile() else b"") for m in source.getmembers()]
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.GNU_FORMAT) as target:
        for member, payload in members:
            if member.isdir():
                member.mode = 0o755
            elif member.name.startswith("cmd/"):
                member.mode = 0o755
            else:
                member.mode = 0o644
            member.uid = member.gid = 0
            member.uname = member.gname = "root"
            target.addfile(member, io.BytesIO(payload) if member.isfile() else None)
    data = gzip.compress(buffer.getvalue(), 9, mtime=0)

    DIST.mkdir(parents=True, exist_ok=True)
    version = "1.0.0"
    appname = "sync-checksum-service"
    for line in (APP_DIR / "manifest").read_text(encoding="utf-8").splitlines():
        if line.strip().startswith("version"):
            version = line.split("=", 1)[1].strip()
        elif line.strip().startswith("appname"):
            appname = line.split("=", 1)[1].strip()
    output = DIST / ("%s_%s_all.fpk" % (appname, version))
    output.write_bytes(data)
    produced.unlink()
    return output


def verify(path: Path) -> None:
    with tarfile.open(path, mode="r:gz") as tar:
        members = {m.name: m for m in tar.getmembers()}
    problems = []
    for name in ("manifest", "config/privilege", "config/resource", "cmd/main", "cmd/install_callback", "app.tgz"):
        if name not in members:
            problems.append("缺少 %s" % name)
    for name in ("cmd/main", "cmd/install_callback", "cmd/config_callback"):
        if name in members and not members[name].mode & 0o100:
            problems.append("%s 没有可执行位" % name)
    if problems:
        raise SystemExit("fpk 校验失败：" + "；".join(problems))
    print("  fpk 校验通过：%d 个条目，main=%04o" % (len(members), members["cmd/main"].mode))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fnpack", default=str(default_fnpack()))
    args = parser.parse_args()
    fnpack = Path(args.fnpack)
    if not fnpack.exists():
        raise SystemExit("未找到 fnpack：%s" % fnpack)
    output = build(fnpack)
    verify(output)
    print("产物：%s（%.1f KB）" % (output, output.stat().st_size / 1024.0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
