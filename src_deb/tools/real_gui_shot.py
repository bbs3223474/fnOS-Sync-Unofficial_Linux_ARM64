#!/usr/bin/env python3
"""用真实 NAS 启动后台服务并渲染主界面截图（离屏 Qt）。

任务默认停用，只建立连接、展示状态，不触发下载。
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
RUN_ROOT = PROJECT / "build" / "real_probe"
ENV_ROOT = RUN_ROOT / "env_gui"
for key, sub in (("XDG_CONFIG_HOME", "config"), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache")):
    os.environ[key] = str(ENV_ROOT / sub)
    Path(os.environ[key]).mkdir(parents=True, exist_ok=True)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "build" / "pylibs"))

from PyQt5.QtWidgets import QApplication  # noqa: E402

from fnos_sync import client as ipc, config as cfg, util  # noqa: E402
from fnos_sync.daemon import SyncDaemon  # noqa: E402
from fnos_sync.gui.api import Api  # noqa: E402
from fnos_sync.gui.qt_app import MainWindow  # noqa: E402
from fnos_sync.store import StateStore  # noqa: E402

URL = os.environ.get("FNOS_URL", "")
USER = os.environ.get("FNOS_USER", "")
PASSWORD = os.environ.get("FNOS_PASSWORD", "")
LEAF = os.environ.get("FNOS_LEAF", "/团队文件-历年会议照片/2026年工作照片/20260727无会标")


def main() -> int:
    local = RUN_ROOT / "gui_local"
    local.mkdir(parents=True, exist_ok=True)
    config = cfg.AppConfig(path=ENV_ROOT / "config" / "config.json")
    config.server.url = URL
    config.server.username = USER
    config.server.set_password(PASSWORD)
    config.server.verify_tls = False
    config.general.notify = False
    task = cfg.Task.from_dict({
        "name": "历年会议照片（示例）",
        "local_path": str(local),
        "remote_path": LEAF,
        "mode": cfg.MODE_DOWNLOAD,
        "interval": 3600,
        "enabled": False,
    })
    config.add_task(task)
    config.save()
    store = StateStore(ENV_ROOT / "state.db")
    store.state_set(task.id, next_run=int(time.time()) + 3600)
    store.close()

    daemon = SyncDaemon(ENV_ROOT / "config" / "config.json")
    thread = threading.Thread(target=daemon.start, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while time.time() < deadline:
        try:
            with ipc.DaemonClient(timeout=2) as probe:
                status = probe.call("status")
            if (status.get("server") or {}).get("status", {}).get("ok"):
                break
        except Exception:
            pass
        time.sleep(0.3)

    app = QApplication.instance() or QApplication([])
    window = MainWindow(Api(), daemon_ok=True)
    window.resize(1120, 760)
    window.show()
    window.selected_id = task.id
    deadline = time.time() + 15
    while time.time() < deadline and "已连接" not in window.server_chip.text():
        window.refresh()
        app.processEvents()
        time.sleep(0.2)
    window.refresh()
    for _ in range(20):
        app.processEvents()
        time.sleep(0.05)
    out = PROJECT / "docs" / "images" / "real-nas.png"
    window.grab().save(str(out))
    print("screenshot:", out)
    print("chip:", window.server_chip.text())

    window._quitting = True
    window.api.close()
    window.close()
    try:
        with ipc.DaemonClient(timeout=2) as probe:
            probe.call("shutdown")
    except Exception:
        pass
    daemon.stop()
    thread.join(timeout=10)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
