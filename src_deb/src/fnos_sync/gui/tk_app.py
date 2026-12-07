"""Tk 备用界面：在缺少 python3-pyqt5 的麒麟 / UOS 环境仍可管理同步。

功能覆盖：任务列表、立即同步、新建/编辑/删除任务、服务器设置、日志与冲突处理。
样式从简，保证兼容性与可读性。
"""

from __future__ import annotations

import os
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Dict, List, Optional

from .. import __version__, config as cfg, desktop, schedule as sync_schedule, util
from .api import Api

BG = "#F3F5FA"
CARD = "#FFFFFF"
ACCENT = "#2F6FED"
TEXT = "#1F2937"
MUTED = "#6B7280"
GREEN = "#16A34A"
RED = "#DC2626"


def _status_text(task: Dict[str, Any]) -> str:
    if task.get("running"):
        progress = task.get("progress") or {}
        total = int(progress.get("total_files") or 0)
        done = int(progress.get("done_files") or 0)
        return "同步中 %d/%d" % (done, total) if total else "同步中…"
    if task.get("paused"):
        return "已暂停"
    result = task.get("last_result") or ""
    return {"ok": "正常", "partial": "部分失败", "error": "失败", "canceled": "已取消"}.get(result, "未运行")


class TkApp:
    def __init__(self, minimized: bool = False, config_path: Optional[str] = None, daemon_ok: bool = True):
        self.api = Api()
        self.config_path = config_path
        self.daemon_ok = daemon_ok
        self.tasks: List[Dict[str, Any]] = []
        self.selected_id = ""
        self.root = tk.Tk()
        self.root.title("飞牛同步（非官方）")
        self.root.geometry("1000x660")
        self.root.minsize(820, 520)
        self.root.configure(bg=BG)
        self._style()
        self._build()
        self.root.after(200, self.refresh)
        self.root.after(300, self.refresh_slow)
        self.root.after(1200, self._tick)

    # ------------------------------------------------------------------ 样式
    def _style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=TEXT, font=("Noto Sans CJK SC", 10))
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=CARD, relief="flat")
        style.configure("TLabel", background=BG, foreground=TEXT)
        style.configure("Card.TLabel", background=CARD, foreground=TEXT)
        style.configure("Title.TLabel", background=CARD, font=("Noto Sans CJK SC", 15, "bold"))
        style.configure("Muted.TLabel", background=BG, foreground=MUTED)
        style.configure("CardMuted.TLabel", background=CARD, foreground=MUTED)
        style.configure("TButton", padding=(10, 5))
        style.configure("Accent.TButton", background=ACCENT, foreground="white")
        style.map("Accent.TButton", background=[("active", "#1E56C8")])
        style.configure("Treeview", background=CARD, fieldbackground=CARD, rowheight=28, borderwidth=0)
        style.configure("Treeview.Heading", background="#F8FAFC", foreground=MUTED)
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(14, 6))
        style.configure("Horizontal.TProgressbar", background=ACCENT, troughcolor="#E7EBF3")

    # ------------------------------------------------------------------ 布局
    def _build(self) -> None:
        header = tk.Frame(self.root, bg=CARD, height=68)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="飞牛同步（非官方）", bg=CARD, fg=TEXT, font=("Noto Sans CJK SC", 16, "bold")).pack(
            side="left", padx=(18, 10)
        )
        self.server_label = tk.Label(header, text="正在读取…", bg=CARD, fg=MUTED, font=("Noto Sans CJK SC", 9))
        self.server_label.pack(side="left")
        tk.Button(header, text="设置", command=self.open_settings, relief="flat", padx=12, pady=4).pack(
            side="right", padx=(6, 16), pady=14
        )
        self.pause_btn = tk.Button(header, text="暂停同步全部", command=self.toggle_pause, relief="flat",
                                   padx=12, pady=4)
        self.pause_btn.pack(side="right", padx=6, pady=14)
        tk.Button(header, text="立即同步全部", command=self.sync_all, bg=ACCENT, fg="white",
                  relief="flat", padx=12, pady=4).pack(side="right", padx=(6, 0), pady=14)

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        left = tk.Frame(body, bg=CARD, width=330)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        top = tk.Frame(left, bg=CARD)
        top.pack(fill="x", padx=10, pady=(10, 4))
        tk.Label(top, text="同步任务", bg=CARD, fg=MUTED, font=("Noto Sans CJK SC", 9, "bold")).pack(side="left")
        tk.Button(top, text="＋ 新建", command=self.new_task, relief="flat", padx=8, pady=2).pack(side="right")
        self.tree = ttk.Treeview(left, columns=("mode", "status"), show="tree headings", height=18)
        self.tree.heading("#0", text="名称")
        self.tree.heading("mode", text="模式")
        self.tree.heading("status", text="状态")
        self.tree.column("#0", width=170)
        self.tree.column("mode", width=70, anchor="center")
        self.tree.column("status", width=80, anchor="center")
        self.tree.pack(fill="both", expand=True, padx=8, pady=6)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        self.detail = tk.Frame(right, bg=CARD)
        self.detail.pack(fill="x")
        self.detail_name = tk.Label(self.detail, text="请选择任务", bg=CARD, fg=TEXT,
                                    font=("Noto Sans CJK SC", 13, "bold"), anchor="w")
        self.detail_name.pack(fill="x", padx=14, pady=(12, 2))
        self.detail_info = tk.Label(self.detail, text="", bg=CARD, fg=MUTED, justify="left", anchor="w",
                                    font=("Noto Sans CJK SC", 9))
        self.detail_info.pack(fill="x", padx=14)
        self.progress = ttk.Progressbar(self.detail, mode="determinate", maximum=100)
        self.progress.pack(fill="x", padx=14, pady=(8, 6))
        self.progress_text = tk.Label(self.detail, text="", bg=CARD, fg=MUTED, anchor="w",
                                      font=("Noto Sans CJK SC", 9))
        self.progress_text.pack(fill="x", padx=14)
        buttons = tk.Frame(self.detail, bg=CARD)
        buttons.pack(fill="x", padx=10, pady=8)
        for text, command in (
            ("立即同步", self.sync_selected),
            ("暂停同步", self.toggle_task_pause),
            ("打开目录", self.open_local),
            ("编辑", self.edit_task),
            ("删除", self.delete_task),
        ):
            button = tk.Button(buttons, text=text, command=command, relief="flat", padx=12, pady=4)
            button.pack(side="left", padx=4)
            if text == "暂停同步":
                self.task_pause_btn = button

        self.tabs = ttk.Notebook(right)
        self.tabs.pack(fill="both", expand=True, pady=(10, 0))
        history_page = tk.Frame(self.tabs, bg=CARD)
        self.history = tk.Text(history_page, bg=CARD, fg=TEXT, relief="flat", font=("Noto Sans CJK SC", 9))
        self.history.pack(fill="both", expand=True, padx=8, pady=8)
        self.history.configure(state="disabled")
        self.tabs.add(history_page, text="同步记录")

        conflict_page = tk.Frame(self.tabs, bg=CARD)
        self.conflict_list = tk.Listbox(conflict_page, bg=CARD, relief="flat", font=("Noto Sans CJK SC", 9))
        self.conflict_list.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        row = tk.Frame(conflict_page, bg=CARD)
        row.pack(fill="x", padx=8, pady=(0, 8))
        tk.Button(row, text="保留本地", command=lambda: self.resolve("local"), relief="flat", padx=10).pack(
            side="left", padx=4
        )
        tk.Button(row, text="保留 NAS", command=lambda: self.resolve("remote"), relief="flat", padx=10).pack(
            side="left", padx=4
        )
        self.tabs.add(conflict_page, text="冲突")

        log_page = tk.Frame(self.tabs, bg=CARD)
        self.log = tk.Text(log_page, bg=CARD, fg=TEXT, relief="flat", font=("DejaVu Sans Mono", 9))
        self.log.pack(fill="both", expand=True, padx=8, pady=8)
        self.tabs.add(log_page, text="日志")

        self.status = tk.Label(self.root, text="", bg=CARD, fg=MUTED, anchor="w",
                               font=("Noto Sans CJK SC", 9))
        self.status.pack(fill="x", side="bottom")

    # ------------------------------------------------------------------ 刷新
    def _tick(self) -> None:
        self.refresh()
        self.refresh_slow()
        self.root.after(1500, self._tick)

    def refresh(self) -> None:
        try:
            status = self.api.call("status")
        except Exception as exc:
            self.daemon_ok = False
            self.status.configure(text="后台服务未运行：%s（可执行 fnos-sync daemon 启动）" % exc, fg=RED)
            self.server_label.configure(text="● 后台服务未运行", fg=RED)
            return
        self.daemon_ok = True
        self.tasks = status.get("tasks") or []
        server = status.get("server") or {}
        probe = server.get("status") or {}
        configured = bool(server.get("configured"))
        if configured and probe.get("ok"):
            self.server_label.configure(text="● 已连接 %s" % (server.get("url") or ""), fg=GREEN)
        elif configured and probe.get("error"):
            self.server_label.configure(text="● 连接失败：%s" % (probe.get("error") or ""), fg=RED)
        elif configured:
            self.server_label.configure(text="● 已配置，正在检测连接…", fg=MUTED)
        else:
            self.server_label.configure(text="● 未配置服务器，请点击「设置」", fg=RED)
        self.status.configure(
            text="后台服务运行中 · PID %s · 未处理冲突 %s  · 版本 %s"
            % (status.get("pid"), status.get("conflicts", 0), __version__),
            fg=MUTED,
        )
        self._paused = bool(status.get("paused"))
        try:
            self.pause_btn.configure(text="恢复同步全部" if self._paused else "暂停同步全部")
        except Exception:
            pass
        self._refresh_tree()
        self._refresh_detail()
        if not getattr(self, "_first_run_scheduled", False):
            self._first_run_scheduled = True
            self.root.after(300, self._maybe_first_run)

    def _refresh_tree(self) -> None:
        ids = [task.get("id") for task in self.tasks]
        existing = list(self.tree.get_children())
        if [self.tree.item(item, "tags")[0] if self.tree.item(item, "tags") else "" for item in existing] != ids:
            self.tree.delete(*existing)
            for task in self.tasks:
                self.tree.insert(
                    "",
                    "end",
                    iid=task.get("id"),
                    text="  " + (task.get("name") or ""),
                    values=(task.get("mode_label") or "", _status_text(task)),
                    tags=(task.get("id"),),
                )
        else:
            for task in self.tasks:
                if self.tree.exists(task.get("id")):
                    self.tree.item(
                        task.get("id"),
                        values=(task.get("mode_label") or "", _status_text(task)),
                    )
        if self.selected_id and self.tree.exists(self.selected_id):
            self.tree.selection_set(self.selected_id)

    def _refresh_detail(self) -> None:
        task = next((t for t in self.tasks if t.get("id") == self.selected_id), None)
        if task is None:
            self.detail_name.configure(text="请选择任务")
            self.detail_info.configure(text="在左侧选择任务，或点击「＋ 新建」创建同步任务。")
            self.progress["value"] = 0
            self.progress_text.configure(text="")
            return
        self.detail_name.configure(text=task.get("name") or "")
        self.task_pause_btn.configure(text="继续同步" if task.get("paused") else "暂停同步")
        self.detail_info.configure(
            text="本地：%s\nWebDAV：%s\n模式：%s    冲突：%s\n调度：%s\n上次：%s    %s"
            % (
                task.get("local_path") or "",
                task.get("remote_path") or "",
                task.get("mode_label") or "",
                task.get("conflict_label") or "",
                sync_schedule.format_rules(task.get("schedule")),
                util.format_ts(task.get("last_run")),
                _status_text(task),
            )
        )
        progress = task.get("progress") or {}
        total = int(progress.get("total_bytes") or 0)
        done = int(progress.get("done_bytes") or 0)
        value = int(done * 100 / total) if total else (100 if task.get("last_result") == "ok" else 0)
        self.progress["value"] = max(0, min(100, value))
        self.progress_text.configure(
            text=task.get("last_error") or (progress.get("message") or task.get("last_result") or "")
        )

    def refresh_slow(self) -> None:
        if not self.daemon_ok:
            return
        index = self.tabs.index(self.tabs.select())
        try:
            if index == 0:
                rows = self.api.call("history.list", limit=40)
                labels = {"upload": "上传", "download": "下载", "delete_local": "删除本地", "delete_remote": "删除 NAS"}
                lines = [
                    "%s  %-6s %s  %s"
                    % (
                        util.format_ts(row.get("ts")),
                        labels.get(row.get("op"), row.get("op") or ""),
                        row.get("path") or "",
                        "成功" if row.get("result") == "ok" else "失败",
                    )
                    for row in rows
                ]
                self.history.configure(state="normal")
                self.history.delete("1.0", "end")
                self.history.insert("end", "\n".join(lines) if lines else "暂无同步记录")
                self.history.configure(state="disabled")
            elif index == 1:
                rows = self.api.call("conflicts.list", status="open", limit=100)
                self._conflicts = rows
                self.conflict_list.delete(0, "end")
                if not rows:
                    self.conflict_list.insert("end", "没有待处理的冲突")
                for row in rows:
                    self.conflict_list.insert(
                        "end", "%s  %s  %s" % (util.format_ts(row.get("ts")), row.get("path"), row.get("note") or "")
                    )
            elif index == 2:
                lines = self.api.call("log.tail", lines=250)
                self.log.delete("1.0", "end")
                self.log.insert("end", "\n".join(lines))
                self.log.see("end")
        except Exception:
            pass

    def _on_select(self, _event=None) -> None:
        selection = self.tree.selection()
        if selection:
            self.selected_id = selection[0]
            self._refresh_detail()

    def _maybe_first_run(self) -> None:
        if getattr(self, "_first_run_done", False) or not self.daemon_ok:
            return
        self._first_run_done = True
        try:
            data = self.api.call("config.get")
            if not (data.get("server") or {}).get("url"):
                self.open_settings()
        except Exception:
            pass

    # ------------------------------------------------------------------ 动作
    def _selected_task(self) -> Optional[Dict[str, Any]]:
        return next((t for t in self.tasks if t.get("id") == self.selected_id), None)

    def sync_selected(self) -> None:
        task = self._selected_task()
        if task is None:
            messagebox.showinfo("提示", "请先选择一个任务")
            return
        try:
            self.api.call("task.run", id=task.get("id"))
            self.status.configure(text="已开始同步「%s」" % task.get("name"), fg=MUTED)
        except Exception as exc:
            messagebox.showerror("同步失败", str(exc))

    def sync_all(self) -> None:
        try:
            self.api.call("task.run", id="")
            self.status.configure(text="已提交全部同步任务", fg=MUTED)
        except Exception as exc:
            messagebox.showerror("同步失败", str(exc))

    def toggle_pause(self) -> None:
        try:
            if getattr(self, "_paused", False):
                self.api.call("resume")
                self._paused = False
            else:
                self.api.call("pause")
                self._paused = True
            self.pause_btn.configure(text="恢复同步全部" if self._paused else "暂停同步全部")
            self.status.configure(text="已暂停全部自动同步" if self._paused else "已恢复全部自动同步", fg=MUTED)
        except Exception as exc:
            messagebox.showerror("操作失败", str(exc))

    def toggle_task_pause(self) -> None:
        task = self._selected_task()
        if task is None:
            messagebox.showinfo("提示", "请先选择一个任务")
            return
        paused = not bool(task.get("paused"))
        try:
            self.api.call("task.pause" if paused else "task.resume", id=task.get("id"))
            self.status.configure(text="已暂停该任务的自动同步" if paused else "已恢复该任务的自动同步", fg=MUTED)
            self.refresh()
        except Exception as exc:
            messagebox.showerror("操作失败", str(exc))

    def open_local(self) -> None:
        task = self._selected_task()
        if task and Path(task.get("local_path") or "").exists():
            desktop.open_path(Path(task.get("local_path")))
        elif task:
            messagebox.showinfo("提示", "本地文件夹不存在")

    def new_task(self) -> None:
        dialog = TaskForm(self.root)
        self.root.wait_window(dialog.window)
        if dialog.result is None:
            return
        try:
            self.api.call("task.add", task=dialog.result)
            self.status.configure(text="已创建任务", fg=MUTED)
            self.refresh()
        except Exception as exc:
            messagebox.showerror("创建失败", str(exc))

    def edit_task(self) -> None:
        task = self._selected_task()
        if task is None:
            messagebox.showinfo("提示", "请先选择一个任务")
            return
        dialog = TaskForm(self.root, task)
        self.root.wait_window(dialog.window)
        if dialog.result is None:
            return
        try:
            self.api.call("task.update", task=dialog.result)
            self.status.configure(text="已保存任务", fg=MUTED)
            self.refresh()
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc))

    def delete_task(self) -> None:
        task = self._selected_task()
        if task is None:
            return
        if not messagebox.askyesno("删除任务", "确定删除「%s」？不会删除任何文件。" % task.get("name")):
            return
        try:
            self.api.call("task.remove", id=task.get("id"))
            self.selected_id = ""
            self.refresh()
        except Exception as exc:
            messagebox.showerror("删除失败", str(exc))

    def resolve(self, action: str) -> None:
        index = self.conflict_list.curselection()
        rows = getattr(self, "_conflicts", [])
        if not index or index[0] >= len(rows):
            return
        conflict_id = rows[index[0]].get("id")
        try:
            result = self.api.call("conflicts.resolve", id=conflict_id, action=action)
            self.status.configure(text=result.get("note") or "冲突已处理", fg=MUTED)
            self.refresh_slow()
        except Exception as exc:
            messagebox.showerror("处理失败", str(exc))

    def open_settings(self) -> None:
        dialog = ServerForm(self.root, self.api)
        self.root.wait_window(dialog.window)
        if dialog.saved:
            self.refresh()

    def run(self) -> int:
        self.root.mainloop()
        return 0


# --------------------------------------------------------------------------
# 表单
# --------------------------------------------------------------------------
class TaskForm:
    def __init__(self, parent: tk.Misc, task: Optional[Dict[str, Any]] = None):
        self.result: Optional[Dict[str, Any]] = None
        self.window = tk.Toplevel(parent)
        self.window.title("编辑同步任务" if task else "新建同步任务")
        self.window.geometry("560x560")
        self.window.configure(bg=CARD)
        self.window.transient(parent)
        self.window.grab_set()
        task = dict(task or {})

        def label(row: int, text: str) -> None:
            tk.Label(self.window, text=text, bg=CARD, anchor="e", width=12).grid(
                row=row, column=0, sticky="e", padx=(14, 6), pady=6
            )

        label(0, "任务名称")
        self.name = tk.Entry(self.window)
        self.name.insert(0, task.get("name") or "")
        self.name.grid(row=0, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=6)

        label(1, "本地文件夹")
        self.local = tk.Entry(self.window)
        self.local.insert(0, task.get("local_path") or "")
        self.local.grid(row=1, column=1, sticky="we", pady=6)
        tk.Button(self.window, text="浏览", command=self._browse, relief="flat").grid(
            row=1, column=2, padx=(4, 14), pady=6
        )

        label(2, "WebDAV 路径")
        self.remote = tk.Entry(self.window)
        self.remote.insert(0, task.get("remote_path") or "/")
        self.remote.grid(row=2, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=6)

        label(3, "同步模式")
        self.mode = ttk.Combobox(self.window, state="readonly", values=[cfg.MODE_LABELS[m] for m in cfg.MODES])
        self.mode.current(cfg.MODES.index(task.get("mode") or cfg.MODE_TWO_WAY))
        self.mode.grid(row=3, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=6)

        label(4, "冲突处理")
        self.conflict = ttk.Combobox(
            self.window, state="readonly", values=[cfg.CONFLICT_LABELS[c] for c in cfg.CONFLICTS]
        )
        self.conflict.current(cfg.CONFLICTS.index(task.get("conflict") or cfg.CONFLICT_NEWER))
        self.conflict.grid(row=4, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=6)

        label(5, "调度规则")
        self.schedule = tk.Text(self.window, height=3)
        self.schedule.insert("1.0", "\n".join("%d:%d" % (x["idle_minutes"], x["interval_minutes"]) for x in sync_schedule.normalize(task.get("schedule"))))
        self.schedule.grid(row=5, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=6)

        label(6, "过滤规则")
        self.excludes = tk.Text(self.window, height=4)
        self.excludes.insert("1.0", "\n".join(task.get("excludes") or []))
        self.excludes.grid(row=6, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=6)

        self.delete_propagation = tk.BooleanVar(
            value=bool(task.get("delete_propagation", (task.get("mode") or cfg.MODE_TWO_WAY) == cfg.MODE_TWO_WAY))
        )
        tk.Checkbutton(self.window, text="同步删除操作", variable=self.delete_propagation, bg=CARD).grid(
            row=7, column=1, sticky="w", pady=2
        )
        self.exclude_hidden = tk.BooleanVar(value=bool(task.get("exclude_hidden", False)))
        tk.Checkbutton(self.window, text="排除隐藏文件（. 开头）", variable=self.exclude_hidden, bg=CARD).grid(
            row=8, column=1, sticky="w", pady=2
        )
        self.keep_versions = tk.BooleanVar(value=bool(task.get("keep_versions", True)))
        tk.Checkbutton(self.window, text="保留历史版本", variable=self.keep_versions, bg=CARD).grid(
            row=9, column=1, sticky="w", pady=2
        )
        self.enabled = tk.BooleanVar(value=bool(task.get("enabled", True)))
        tk.Checkbutton(self.window, text="启用任务", variable=self.enabled, bg=CARD).grid(
            row=10, column=1, sticky="w", pady=2
        )

        buttons = tk.Frame(self.window, bg=CARD)
        buttons.grid(row=11, column=0, columnspan=3, sticky="e", padx=14, pady=12)
        tk.Button(buttons, text="保存", command=self._save, bg=ACCENT, fg="white", relief="flat",
                  padx=18, pady=4).pack(side="right", padx=6)
        tk.Button(buttons, text="取消", command=self.window.destroy, relief="flat", padx=18, pady=4).pack(
            side="right"
        )
        self.window.columnconfigure(1, weight=1)
        self.window.columnconfigure(2, weight=0)
        self._task = task

    def _browse(self) -> None:
        chosen = filedialog.askdirectory(initialdir=Path.home())
        if chosen:
            self.local.delete(0, "end")
            self.local.insert(0, chosen)
            if not self.name.get().strip():
                self.name.insert(0, Path(chosen).name)

    def _save(self) -> None:
        remote = self.remote.get().strip() or "/"
        if not remote.startswith("/"):
            remote = "/" + remote
        data = {
            "id": self._task.get("id") or "",
            "name": self.name.get().strip(),
            "local_path": os.path.abspath(os.path.expanduser(self.local.get().strip())),
            "remote_path": remote,
            "mode": cfg.MODES[self.mode.current()],
            "conflict": cfg.CONFLICTS[self.conflict.current()],
            "schedule": sync_schedule.normalize([line.strip() for line in self.schedule.get("1.0", "end").splitlines() if line.strip()]),
            "excludes": [line.strip() for line in self.excludes.get("1.0", "end").splitlines() if line.strip()],
            "exclude_hidden": self.exclude_hidden.get(),
            "min_size": int(self._task.get("min_size") or 0),
            "max_size": int(self._task.get("max_size") or 0),
            "agent_root": self._task.get("agent_root") or "",
            "delete_propagation": self.delete_propagation.get(),
            "keep_versions": self.keep_versions.get(),
            "enabled": self.enabled.get(),
        }
        task = cfg.Task.from_dict(data)
        errors = task.validate()
        if errors:
            messagebox.showwarning("请检查", "\n".join(errors), parent=self.window)
            return
        self.result = task.to_dict()
        self.window.destroy()


class ServerForm:
    def __init__(self, parent: tk.Misc, api: Api):
        self.api = api
        self.saved = False
        self.window = tk.Toplevel(parent)
        self.window.title("设置")
        self.window.geometry("520x340")
        self.window.configure(bg=CARD)
        self.window.transient(parent)
        self.window.grab_set()

        try:
            data = api.call("config.get")
            server = data.get("server") or {}
            general = data.get("general") or {}
        except Exception:
            config = cfg.AppConfig.load()
            server = config.server.redacted()
            general = config.general.to_dict()

        def label(row: int, text: str) -> None:
            tk.Label(self.window, text=text, bg=CARD, anchor="e", width=10).grid(
                row=row, column=0, sticky="e", padx=(14, 6), pady=8
            )

        label(0, "NAS 地址")
        self.url = tk.Entry(self.window)
        self.url.insert(0, server.get("url") or "http://")
        self.url.grid(row=0, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=8)

        label(1, "用户名")
        self.user = tk.Entry(self.window)
        self.user.insert(0, server.get("username") or "")
        self.user.grid(row=1, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=8)

        label(2, "密码")
        self.password = tk.Entry(self.window, show="*")
        self.password.grid(row=2, column=1, columnspan=2, sticky="we", padx=(0, 14), pady=8)
        self.password_hint = tk.Label(self.window, text="留空表示不修改已保存的密码", bg=CARD, fg=MUTED,
                                      font=("Noto Sans CJK SC", 8))
        self.password_hint.grid(row=2, column=3, sticky="w")

        self.verify = tk.BooleanVar(value=bool(server.get("verify_tls", True)))
        tk.Checkbutton(self.window, text="校验 HTTPS 证书（自签证书请取消）", variable=self.verify, bg=CARD).grid(
            row=3, column=1, columnspan=3, sticky="w", pady=4
        )
        self.autostart = tk.BooleanVar(value=bool(general.get("autostart", desktop.autostart_enabled())))
        tk.Checkbutton(self.window, text="登录后自动启动", variable=self.autostart, bg=CARD).grid(
            row=4, column=1, columnspan=3, sticky="w", pady=4
        )

        self.test_label = tk.Label(self.window, text="", bg=CARD, fg=MUTED, anchor="w")
        self.test_label.grid(row=5, column=1, columnspan=3, sticky="we", padx=(0, 14))

        buttons = tk.Frame(self.window, bg=CARD)
        buttons.grid(row=6, column=0, columnspan=4, sticky="e", padx=14, pady=12)
        tk.Button(buttons, text="测试连接", command=self._test, relief="flat", padx=12, pady=4).pack(
            side="left", padx=4
        )
        tk.Button(buttons, text="保存", command=self._save, bg=ACCENT, fg="white", relief="flat",
                  padx=18, pady=4).pack(side="right", padx=4)
        tk.Button(buttons, text="取消", command=self.window.destroy, relief="flat", padx=18, pady=4).pack(
            side="right"
        )
        self.window.columnconfigure(1, weight=1)

    def _payload(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "url": self.url.get().strip(),
            "username": self.user.get().strip(),
            "verify_tls": self.verify.get(),
        }
        if self.password.get():
            data["password"] = self.password.get()
        return data

    def _save(self) -> None:
        try:
            self.api.call("config.set_server", test=False, **self._payload())
            self.api.call("config.set_general", general={"autostart": self.autostart.get()})
            self.saved = True
            self.window.destroy()
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self.window)

    def _test(self) -> None:
        self.test_label.configure(text="正在连接…", fg=MUTED)

        def job() -> Dict[str, Any]:
            self.api.call("config.set_server", test=False, **self._payload())
            return self.api.call("server.test")

        def run() -> None:
            try:
                result = job()
                if result.get("ok"):
                    text, color = "连接成功 · %s" % (result.get("server") or "WebDAV"), GREEN
                else:
                    text, color = "连接失败：%s" % (result.get("error") or "未知错误"), RED
            except Exception as exc:
                text, color = "连接失败：%s" % exc, RED
            self.window.after(0, lambda: self.test_label.configure(text=text, fg=color))

        threading.Thread(target=run, daemon=True).start()


def run_tk(minimized: bool = False, config_path: Optional[str] = None, daemon_ok: bool = True) -> int:
    app = TkApp(minimized=minimized, config_path=config_path, daemon_ok=daemon_ok)
    if minimized:
        app.root.deiconify()
    return app.run()
