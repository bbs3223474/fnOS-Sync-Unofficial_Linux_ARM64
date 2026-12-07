"""图形界面冒烟测试：真实后台服务 + 真实状态数据，渲染后检查关键控件。

缺少 PyQt5 或没有显示环境时自动跳过，不影响核心测试。
"""

from __future__ import annotations

import os
import threading
import time
import unittest

from support import IsolatedEnvironment

from fnos_sync import client as ipc, config as cfg, util
from fnos_sync.daemon import SyncDaemon
from fnos_sync.store import StateStore

from mock_webdav import MockDAVServer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _start_daemon(env_root):
    local = env_root / "local"
    local.mkdir(exist_ok=True)
    (local / "hello.txt").write_text("hi", encoding="utf-8")
    config = cfg.AppConfig(path=util.config_file())
    config.server.url = _start_daemon.server.url
    config.server.username = "u"
    config.server.set_password("p")
    config.general.notify = False
    task = cfg.Task.from_dict(
        {"name": "界面任务", "local_path": str(local), "remote_path": "/", "interval": 3600}
    )
    config.add_task(task)
    config.save()
    store = StateStore()
    store.state_set(task.id, next_run=int(time.time()) + 3600)
    store.close()
    daemon = SyncDaemon(util.config_file())
    thread = threading.Thread(target=daemon.start, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            with ipc.DaemonClient(timeout=1) as probe:
                probe.call("ping")
            break
        except Exception:
            time.sleep(0.2)
    return daemon, thread, task


class GuiSmokeTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            import PyQt5  # noqa: F401
            self.has_qt = True
        except Exception:
            self.has_qt = False
        self.env = IsolatedEnvironment()
        self.root = self.env.__enter__()
        self.remote = self.root / "remote"
        self.remote.mkdir()
        self.server = MockDAVServer(self.remote).start()
        _start_daemon.server = self.server
        self.daemon, self.thread, self.task = _start_daemon(self.root)

    def tearDown(self) -> None:
        try:
            with ipc.DaemonClient(timeout=2) as client:
                client.call("shutdown")
        except Exception:
            pass
        self.daemon.stop()
        self.thread.join(timeout=10)
        self.server.stop()
        self.env.__exit__(None, None, None)

    def test_qt_main_window(self) -> None:
        if not self.has_qt:
            self.skipTest("未安装 PyQt5")
        from PyQt5.QtWidgets import QApplication

        from fnos_sync.gui.api import Api
        from fnos_sync.gui.qt_app import MainWindow

        app = QApplication.instance() or QApplication([])
        window = MainWindow(Api(), daemon_ok=True)
        window.refresh()
        deadline = time.time() + 8
        while time.time() < deadline and "已连接" not in window.server_chip.text():
            time.sleep(0.15)
            window.refresh()
            app.processEvents()
        for _ in range(5):
            app.processEvents()
        self.assertEqual(len(window.cards), 1)
        self.assertEqual(window.detail_name.text(), "界面任务")
        self.assertIn("已连接", window.server_chip.text())
        self.assertEqual(window.pause_button.text(), "暂停同步全部")
        self.assertIn("background:#FFFFFF", window.statusBar().styleSheet())
        window.api.call("pause")
        window.refresh()
        app.processEvents()
        self.assertEqual(window.pause_button.text(), "恢复同步全部")
        window.api.call("resume")
        window.refresh()
        app.processEvents()
        self.assertEqual(window.pause_button.text(), "暂停同步全部")
        window.selected_id = self.task.id
        window._update_detail()
        self.assertEqual(window.info_labels["local"].text(), str(self.root / "local"))
        window._quitting = True
        window.api.close()
        window.close()

    def test_tk_main_window(self) -> None:
        try:
            import tkinter  # noqa: F401
        except Exception:
            self.skipTest("未安装 tkinter")
        from fnos_sync.gui.tk_app import TkApp

        try:
            app = TkApp()
        except Exception as exc:
            self.skipTest("无法创建 Tk 窗口：%s" % exc)
        try:
            app.refresh()
            deadline = time.time() + 8
            while time.time() < deadline and "已连接" not in app.server_label.cget("text"):
                time.sleep(0.15)
                app.refresh()
                app.root.update()
            app.root.update()
            self.assertEqual(len(app.tasks), 1)
            self.assertIn("已连接", app.server_label.cget("text"))
            self.assertEqual(app.pause_btn.cget("text"), "暂停同步全部")
            app.api.call("pause")
            app.refresh()
            app.root.update()
            self.assertEqual(app.pause_btn.cget("text"), "恢复同步全部")
            app.api.call("resume")
        finally:
            app.api.close()
            app.root.destroy()


if __name__ == "__main__":
    unittest.main()
