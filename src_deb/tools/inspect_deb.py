#!/usr/bin/env python3
"""检查 .deb 内容并可选地解包到目录，便于在开发机上做安装模拟。

    python3 tools/inspect_deb.py dist/fnos-sync_1.0.1_arm64.deb
    python3 tools/inspect_deb.py dist/....deb --extract build/extracted
"""

from __future__ import annotations

import argparse
import io
import sys
import tarfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from build_deb import parse_ar, read_tar  # noqa: E402


def human(n: int) -> str:
    for unit in ("B", "KB", "MB"):
        if n < 1024:
            return "%d %s" % (n, unit)
        n //= 1024
    return "%d GB" % n


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("deb")
    parser.add_argument("--extract", help="解包 data 到指定目录")
    parser.add_argument("--full", action="store_true", help="列出全部文件")
    args = parser.parse_args()

    path = Path(args.deb)
    members = parse_ar(path)
    print("文件：%s（%s）" % (path, human(path.stat().st_size)))
    print("成员：%s" % ", ".join(members))

    control_files = read_tar(members["control.tar.gz"])
    control_key = "./control" if "./control" in control_files else "control"
    print("\n--- control ---")
    print(control_files[control_key][1].decode("utf-8").rstrip())

    print("\n--- 维护脚本 ---")
    for name in ("./postinst", "./prerm", "./postrm"):
        if name in control_files:
            mode = control_files[name][0].mode
            print("  %-14s %4o  %d 字节" % (name, mode, len(control_files[name][1])))

    data_files = read_tar(members["data.tar.gz"])
    files = [(name, info, payload) for name, (info, payload) in data_files.items() if info.isfile()]
    total = sum(len(payload) for _n, _i, payload in files)
    print("\n--- data ---")
    print("  条目 %d，文件 %d，解包大小 %s" % (len(data_files), len(files), human(total)))
    for name, info, payload in sorted(files):
        if args.full or len(payload) > 200 or name.endswith((".py", ".desktop", ".service", ".conf")):
            print("  %-7s %s" % (human(len(payload)), name))

    if args.extract:
        target = Path(args.extract)
        target.mkdir(parents=True, exist_ok=True)
        for name, (info, payload) in data_files.items():
            rel = name[2:] if name.startswith("./") else name
            destination = target / Path(*rel.split("/"))
            if info.isdir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(payload)
        print("\n已解包到 %s（%d 个条目）" % (target, len(data_files)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
