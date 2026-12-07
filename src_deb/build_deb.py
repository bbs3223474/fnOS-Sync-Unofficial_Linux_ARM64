#!/usr/bin/env python3
"""构建飞牛同步的 .deb 安装包（纯 Python 实现，无需 dpkg-deb）。

用法::

    python3 build_deb.py --arch arm64 --version 1.0.0
    python3 build_deb.py --arch all  --version 1.0.0   # 便于在 x86 上试装

产物：``dist/fnos-sync-unofficial_<version>_<arch>.deb`` 与 SHA256 校验文件。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
import shutil
import stat
import sys
import tarfile
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

PROJECT = Path(__file__).resolve().parent
SRC = PROJECT / "src"
PACKAGING = PROJECT / "packaging"
ASSETS = PROJECT / "assets"
BUILD = PROJECT / "build"
DIST = PROJECT / "dist"

PACKAGE = "fnos-sync-unofficial"
DISPLAY_NAME = "飞牛同步"
INSTALL_LIB = "usr/lib/fnos-sync-unofficial"
VERSION_FILE = SRC / "fnos_sync" / "__init__.py"


def project_version() -> str:
    for line in VERSION_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("__version__"):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return "0.0.0"


# --------------------------------------------------------------------------
# 暂存目录
# --------------------------------------------------------------------------
EXECUTABLES = {
    "usr/bin/fnos-sync-unofficial",
    "usr/bin/fnos-sync-unofficial-gui",
    "DEBIAN/postinst",
    "DEBIAN/prerm",
    "DEBIAN/postrm",
}


def write_text(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    os.chmod(str(path), mode)


def copy_tree(src: Path, dst: Path, *, skip: Iterable[str] = ()) -> None:
    for item in sorted(src.rglob("*")):
        rel = item.relative_to(src)
        if any(part in skip for part in rel.parts):
            continue
        target = dst / rel
        if item.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(item), str(target))


def stage_package(version: str, arch: str) -> Path:
    stage = BUILD / ("stage-%s-%s" % (version, arch))
    if stage.exists():
        shutil.rmtree(str(stage))
    stage.mkdir(parents=True)

    # 1. Python 包
    lib_dir = stage / INSTALL_LIB / "fnos_sync"
    copy_tree(SRC / "fnos_sync", lib_dir, skip=("__pycache__",))

    # 2. 启动器
    launcher = """#!/usr/bin/python3
# -*- coding: utf-8 -*-
# 飞牛同步启动器（由 .deb 安装，请勿手工修改）
import os
import sys

sys.path.insert(0, "/usr/lib/fnos-sync-unofficial")
for _name in ("XDG_RUNTIME_DIR",):
    if not os.environ.get(_name):
        os.environ[_name] = "/tmp/runtime-%d" % os.getuid() if hasattr(os, "getuid") else "/tmp"
        try:
            os.makedirs(os.environ[_name], mode=0o700, exist_ok=True)
        except OSError:
            pass

from fnos_sync.cli import main

if __name__ == "__main__":
    sys.exit(main())
"""
    write_text(stage / "usr/bin/fnos-sync-unofficial", launcher, 0o755)

    gui_launcher = """#!/usr/bin/python3
# -*- coding: utf-8 -*-
# 飞牛同步图形界面启动器（由 .deb 安装，请勿手工修改）
import os
import sys

sys.path.insert(0, "/usr/lib/fnos-sync-unofficial")
os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")

from fnos_sync.gui import run_gui

if __name__ == "__main__":
    sys.exit(run_gui(minimized="--minimized" in sys.argv))
"""
    write_text(stage / "usr/bin/fnos-sync-unofficial-gui", gui_launcher, 0o755)

    # 3. 桌面入口、图标
    desktop = (PACKAGING / "debian" / "fnos-sync-unofficial.desktop").read_text(encoding="utf-8")
    write_text(stage / "usr/share/applications/fnos-sync-unofficial.desktop", desktop, 0o644)
    svg = ASSETS / "fnos-sync.svg"
    if svg.exists():
        write_text(stage / "usr/share/icons/hicolor/scalable/apps/fnos-sync-unofficial.svg", svg.read_text(encoding="utf-8"))
    for size in (16, 24, 32, 48, 64, 128, 256, 512):
        png = ASSETS / "icons" / ("fnos-sync-%d.png" % size)
        if png.exists():
            target = stage / "usr/share/icons/hicolor" / ("%dx%d" % (size, size)) / "apps" / "fnos-sync-unofficial.png"
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(str(png), str(target))

    # 4. systemd 用户服务
    unit = (PACKAGING / "debian" / "fnos-sync-unofficial.service").read_text(encoding="utf-8")
    write_text(stage / "usr/lib/systemd/user/fnos-sync-unofficial.service", unit, 0o644)

    # 5. 手册页
    man = PACKAGING / "debian" / "fnos-sync-unofficial.1"
    if man.exists():
        target = stage / "usr/share/man/man1/fnos-sync-unofficial.1.gz"
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(str(man), "rb") as fh, gzip.GzipFile(str(target), "wb", mtime=0) as gz:
            gz.write(fh.read())

    # 6. 文档
    doc_dir = stage / "usr/share/doc/fnos-sync-unofficial"
    doc_dir.mkdir(parents=True, exist_ok=True)
    for name in ("README.md", "功能对照.md", "CHANGELOG.md", "安装与卸载.md", "使用手册.md", "兼容性说明.md"):
        source = PROJECT / "docs" / name if (PROJECT / "docs" / name).exists() else PROJECT / name
        if source.exists():
            shutil.copy2(str(source), str(doc_dir / name))
    copyright_text = (PACKAGING / "debian" / "copyright").read_text(encoding="utf-8")
    write_text(doc_dir / "copyright", copyright_text)
    changelog = "fnos-sync-unofficial (%s) unstable; urgency=medium\n\n  * 首个 Linux ARM64 版本，支持银河麒麟 V10 与统信 UOS 20。\n\n -- %s  %s\n" % (
        version,
        "fnOS Sync Maintainer",
        time.strftime("%a, %d %b %Y %H:%M:%S +0800", time.localtime()),
    )
    with gzip.GzipFile(str(doc_dir / "changelog.gz"), "wb", mtime=0) as gz:
        gz.write(changelog.encode("utf-8"))

    # 7. 维护脚本
    for name in ("postinst", "prerm", "postrm"):
        source = PACKAGING / "debian" / name
        if source.exists():
            target = stage / "DEBIAN" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            # 维护脚本必须是 LF 换行：CRLF 会让内核把 "#!/bin/sh\\r" 当成解释器路径
            target.write_bytes(source.read_bytes().replace(b"\\r\\n", b"\\n"))
            os.chmod(str(target), 0o755)

    # 8. 控制文件
    installed_size = installed_size_kb(stage)
    control = control_text(version, arch, installed_size)
    write_text(stage / "DEBIAN" / "control", control)

    # 9. md5sums
    write_text(stage / "DEBIAN" / "md5sums", md5sums_text(stage))
    return stage


def installed_size_kb(stage: Path) -> int:
    total = 0
    for root, _dirs, files in os.walk(stage):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return max(1, (total + 1023) // 1024)


def md5sums_text(stage: Path) -> str:
    lines: List[str] = []
    for root, dirs, files in os.walk(stage):
        dirs.sort()
        for name in sorted(files):
            path = Path(root) / name
            rel = path.relative_to(stage).as_posix()
            if rel.startswith("DEBIAN/"):
                continue
            digest = hashlib.md5(path.read_bytes()).hexdigest()
            lines.append("%s  %s" % (digest, rel))
    return "\n".join(lines) + "\n"


def control_text(version: str, arch: str, installed_size: int) -> str:
    description = (
        " 飞牛同步 Linux 客户端，面向 ARM64（aarch64）平台的银河麒麟 V10\n"
        " 与统信 UOS 20。通过 fnOS 自带的 WebDAV 服务与 NAS 保持文件同步，\n"
        " 支持双向 / 仅上传 / 仅下载三种模式、实时变更检测、过滤规则、\n"
        " 冲突处理、本地历史版本、托盘常驻与开机自启。\n"
        " .\n"
        " 无需在 NAS 端安装额外组件，安装后运行 fnos-sync-unofficial-gui 或从开始菜单\n"
        " 打开「飞牛同步」即可配置服务器与同步任务。"
    )
    return (
        "Package: %s\n"
        "Version: %s\n"
        "Architecture: %s\n"
        "Maintainer: fnOS Sync Maintainer <fnos-sync-unofficial@example.com>\n"
        "Installed-Size: %d\n"
        "Depends: python3 (>= 3.7)\n"
        "Recommends: python3-pyqt5, python3-tk, libnotify-bin, xdg-utils\n"
        "Suggests: systemd\n"
        "Section: net\n"
        "Priority: optional\n"
        "Homepage: https://www.fnnas.com/\n"
        "Description: %s\n"
        "%s\n"
        % (PACKAGE, version, arch, installed_size, DESCRIPTION_TITLE, description)
    )


DESCRIPTION_TITLE = "fnOS Sync（非官方） - 与 fnOS NAS 保持文件同步的桌面客户端"


# --------------------------------------------------------------------------
# tar / ar 打包
# --------------------------------------------------------------------------
def add_tree(
    tar: tarfile.TarFile,
    base: Path,
    prefix: str = "./",
    skip_top: Tuple[str, ...] = (),
    executables: Tuple[str, ...] = (),
) -> None:
    mtime = int(time.time())
    entries: List[Tuple[Path, str]] = []
    for root, dirs, files in os.walk(base):
        dirs[:] = sorted(name for name in dirs if name not in skip_top)
        for name in dirs:
            path = Path(root) / name
            rel = path.relative_to(base).as_posix()
            entries.append((path, rel))
        for name in sorted(files):
            path = Path(root) / name
            rel = path.relative_to(base).as_posix()
            entries.append((path, rel))
    for path, rel in entries:
        info = tarfile.TarInfo(prefix + rel + ("/" if path.is_dir() else ""))
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        info.mtime = mtime
        if path.is_dir():
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
            tar.addfile(info)
            continue
        data = path.read_bytes()
        info.size = len(data)
        info.mode = 0o755 if rel in executables else 0o644
        info.type = tarfile.REGTYPE
        tar.addfile(info, io.BytesIO(data))


def build_tar_gz(
    base: Path,
    output: Path,
    prefix: str = "./",
    skip_top: Tuple[str, ...] = (),
    executables: Tuple[str, ...] = (),
) -> None:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.GNU_FORMAT) as tar:
        add_tree(tar, base, prefix, skip_top=skip_top, executables=executables)
    raw = buffer.getvalue()
    with open(str(output), "wb") as fh:
        with gzip.GzipFile(fileobj=fh, mode="wb", mtime=0, compresslevel=9) as gz:
            gz.write(raw)


def ar_member(name: str, data: bytes, mtime: int) -> bytes:
    header = (
        "%-16s%-12d%-6d%-6d%-8s%-10d`\n"
        % (name, mtime, 0, 0, "100644", len(data))
    ).encode("ascii")
    payload = header + data
    if len(data) % 2:
        payload += b"\n"
    return payload


def build_deb(stage: Path, version: str, arch: str, output: Path) -> Path:
    control_tar = BUILD / "control.tar.gz"
    data_tar = BUILD / "data.tar.gz"
    build_tar_gz(stage / "DEBIAN", control_tar, executables=("postinst", "prerm", "postrm"))
    # DEBIAN/ 只能进 control.tar.gz，绝不能出现在 data.tar.gz 里
    build_tar_gz(
        stage,
        data_tar,
        skip_top=("DEBIAN",),
        executables=("usr/bin/fnos-sync-unofficial", "usr/bin/fnos-sync-unofficial-gui"),
    )

    mtime = int(time.time())
    output.parent.mkdir(parents=True, exist_ok=True)
    with open(str(output), "wb") as fh:
        fh.write(b"!<arch>\n")
        fh.write(ar_member("debian-binary", b"2.0\n", mtime))
        fh.write(ar_member("control.tar.gz", control_tar.read_bytes(), mtime))
        fh.write(ar_member("data.tar.gz", data_tar.read_bytes(), mtime))
    return output


# --------------------------------------------------------------------------
# 校验
# --------------------------------------------------------------------------
class DebError(Exception):
    pass


def parse_ar(path: Path) -> Dict[str, bytes]:
    data = path.read_bytes()
    if not data.startswith(b"!<arch>\n"):
        raise DebError("不是 ar 归档")
    offset = 8
    members: Dict[str, bytes] = {}
    while offset + 60 <= len(data):
        header = data[offset : offset + 60]
        if header[58:60] != b"`\n":
            raise DebError("ar 头部损坏 @%d" % offset)
        name = header[0:16].decode("ascii", "replace").strip().rstrip("/")
        try:
            size = int(header[48:58].decode("ascii").strip())
        except ValueError as exc:
            raise DebError("ar 长度字段损坏：%s" % exc)
        start = offset + 60
        members[name] = data[start : start + size]
        offset = start + size + (size % 2)
    return members


def read_tar(data: bytes) -> Dict[str, Tuple[tarfile.TarInfo, bytes]]:
    result: Dict[str, Tuple[tarfile.TarInfo, bytes]] = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar.getmembers():
            payload = b""
            if member.isfile():
                handle = tar.extractfile(member)
                payload = handle.read() if handle else b""
            result[member.name] = (member, payload)
    return result


def validate_deb(path: Path, expect_arch: str) -> Dict[str, object]:
    problems: List[str] = []
    members = parse_ar(path)
    for required in ("debian-binary", "control.tar.gz", "data.tar.gz"):
        if required not in members:
            problems.append("缺少成员 %s" % required)
    if members.get("debian-binary", b"").strip() != b"2.0":
        problems.append("debian-binary 内容不是 2.0")

    control_files = read_tar(members["control.tar.gz"])
    control_name = "./control" if "./control" in control_files else "control"
    if control_name not in control_files:
        raise DebError("control.tar.gz 中缺少 control 文件")
    control_text_value = control_files[control_name][1].decode("utf-8")
    fields: Dict[str, str] = {}
    for line in control_text_value.splitlines():
        if ":" in line and not line.startswith(" "):
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    for field in ("Package", "Version", "Architecture", "Maintainer", "Description", "Installed-Size"):
        if not fields.get(field):
            problems.append("control 缺少字段 %s" % field)
    if fields.get("Architecture") not in (expect_arch, "all"):
        problems.append("Architecture=%s 与期望 %s 不符" % (fields.get("Architecture"), expect_arch))

    data_files = read_tar(members["data.tar.gz"])
    for name, (member, _payload) in data_files.items():
        if name.startswith("./DEBIAN/") or name == "./DEBIAN":
            problems.append("data.tar.gz 不应包含 DEBIAN 目录：%s" % name)
        if not name.startswith("./"):
            problems.append("data 条目缺少 ./ 前缀：%s" % name)
        if member.name.startswith("/"):
            problems.append("data 条目为绝对路径：%s" % name)
        if ".." in Path(name).parts:
            problems.append("data 条目包含 ..：%s" % name)
        if member.uid != 0 or member.gid != 0:
            problems.append("data 条目属主不是 root：%s" % name)

    # md5sums 校验
    md5_name = "./md5sums" if "./md5sums" in control_files else "md5sums"
    verified = 0
    if md5_name in control_files:
        for line in control_files[md5_name][1].decode("utf-8").splitlines():
            if not line.strip():
                continue
            digest, _, rel = line.partition("  ")
            key = "./" + rel
            if key not in data_files:
                problems.append("md5sums 指向不存在的文件：%s" % rel)
                continue
            actual = hashlib.md5(data_files[key][1]).hexdigest()
            if actual != digest:
                problems.append("md5 校验失败：%s" % rel)
            verified += 1
    else:
        problems.append("缺少 md5sums")

    # 必需文件
    required_files = [
        "./usr/bin/fnos-sync-unofficial",
        "./usr/bin/fnos-sync-unofficial-gui",
        "./usr/lib/fnos-sync-unofficial/fnos_sync/__init__.py",
        "./usr/share/applications/fnos-sync-unofficial.desktop",
        "./usr/share/icons/hicolor/scalable/apps/fnos-sync-unofficial.svg",
        "./usr/share/icons/hicolor/256x256/apps/fnos-sync-unofficial.png",
    ]
    for item in required_files:
        if item not in data_files:
            problems.append("缺少文件 %s" % item)
    for script in ("./postinst", "./prerm", "./postrm"):
        if script in control_files:
            mode = control_files[script][0].mode
            if not mode & stat.S_IXUSR:
                problems.append("%s 没有可执行权限" % script)

    if problems:
        raise DebError("；".join(problems))
    return {
        "path": str(path),
        "size": path.stat().st_size,
        "fields": fields,
        "files": len(data_files),
        "verified_md5": verified,
        "installed_size": fields.get("Installed-Size"),
    }


# --------------------------------------------------------------------------
# 入口
# --------------------------------------------------------------------------
def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="构建飞牛同步 .deb 安装包")
    parser.add_argument("--arch", default="arm64", help="目标架构：arm64 / all / amd64")
    parser.add_argument("--version", default=None, help="版本号，默认取源码 __version__")
    parser.add_argument("--out", default=None, help="输出目录，默认 dist/")
    parser.add_argument("--keep-stage", action="store_true", help="保留 build/stage-* 便于检查")
    args = parser.parse_args(argv)

    version = args.version or project_version()
    arch = args.arch
    out_dir = Path(args.out) if args.out else DIST
    if not (ASSETS / "icons" / "fnos-sync-256.png").exists():
        print("警告：图标缺失，先执行 python3 assets/make_icons.py", file=sys.stderr)

    print("== 打包 %s %s (%s) ==" % (PACKAGE, version, arch))
    stage = stage_package(version, arch)
    output = out_dir / ("%s_%s_%s.deb" % (PACKAGE, version, arch))
    build_deb(stage, version, arch, output)
    info = validate_deb(output, arch)
    print("   文件数：%s    安装后大小：%s KB    MD5 校验：%s 个" % (
        info["files"], info["installed_size"], info["verified_md5"]))
    print("   产物：%s（%.1f KB）" % (output, info["size"] / 1024.0))
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    (out_dir / (output.name + ".sha256")).write_text(
        "%s  %s\n" % (digest, output.name), encoding="utf-8"
    )
    print("   SHA256：%s" % digest)
    if not args.keep_stage:
        shutil.rmtree(str(stage), ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
