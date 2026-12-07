"""同步状态库（SQLite）。

用于保存「三方比对」所需的基线（上次成功同步时两端的指纹）、
任务运行状态、传输历史与冲突记录。数据库文件位于
``~/.local/share/fnos-sync/state.db``，权限 0600。

基线只记录「已确认成功」的状态，因此进程被杀死或断电后再次运行时，
未完成的文件会被重新比对并续传，不会丢失数据。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import util

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS baseline (
    task_id  TEXT NOT NULL,
    path     TEXT NOT NULL,
    kind     TEXT NOT NULL DEFAULT 'file',
    l_size   INTEGER DEFAULT 0,
    l_mtime  INTEGER DEFAULT 0,
    l_hash   TEXT DEFAULT '',
    r_etag   TEXT DEFAULT '',
    r_size   INTEGER DEFAULT 0,
    r_mtime  INTEGER DEFAULT 0,
    updated  INTEGER DEFAULT 0,
    PRIMARY KEY (task_id, path)
);
CREATE INDEX IF NOT EXISTS idx_baseline_task ON baseline(task_id);

CREATE TABLE IF NOT EXISTS task_state (
    task_id     TEXT PRIMARY KEY,
    last_run    INTEGER DEFAULT 0,
    last_result TEXT DEFAULT '',
    last_error  TEXT DEFAULT '',
    next_run    INTEGER DEFAULT 0,
    files       INTEGER DEFAULT 0,
    bytes       INTEGER DEFAULT 0,
    duration    REAL DEFAULT 0,
    detail      TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS history (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       INTEGER NOT NULL,
    task_id  TEXT NOT NULL,
    op       TEXT NOT NULL,
    path     TEXT NOT NULL,
    size     INTEGER DEFAULT 0,
    result   TEXT DEFAULT 'ok',
    message  TEXT DEFAULT '',
    duration REAL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_history_ts ON history(ts);
CREATE INDEX IF NOT EXISTS idx_history_task ON history(task_id);

CREATE TABLE IF NOT EXISTS conflicts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         INTEGER NOT NULL,
    task_id    TEXT NOT NULL,
    path       TEXT NOT NULL,
    local_path TEXT DEFAULT '',
    remote_path TEXT DEFAULT '',
    kind       TEXT DEFAULT 'modify',
    status     TEXT DEFAULT 'open',
    note       TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_conflicts_status ON conflicts(status);

CREATE TABLE IF NOT EXISTS local_hashes (
    task_id  TEXT NOT NULL,
    path     TEXT NOT NULL,
    size     INTEGER DEFAULT 0,
    mtime_ns INTEGER DEFAULT 0,
    md5      TEXT DEFAULT '',
    updated  INTEGER DEFAULT 0,
    PRIMARY KEY (task_id, path)
);

CREATE TABLE IF NOT EXISTS task_schedule (
    task_id       TEXT PRIMARY KEY,
    last_activity INTEGER DEFAULT 0,
    auto_synced   INTEGER DEFAULT 0,
    updated       INTEGER DEFAULT 0
);
"""


@dataclass
class Baseline:
    path: str
    kind: str = "file"
    l_size: int = 0
    l_mtime: int = 0
    l_hash: str = ""
    r_etag: str = ""
    r_size: int = 0
    r_mtime: int = 0
    updated: int = 0


class StateStore:
    """线程安全的状态库封装（daemon 中会被多个同步线程共享）。"""

    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else util.state_file()
        util.ensure_private_dir(self.path.parent)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('schema', ?)", (str(SCHEMA_VERSION),)
            )
            self._conn.commit()
        try:
            os.chmod(str(self.path), 0o600)
        except OSError:
            pass

    # ---------------------------------------------------------------- 基础设施
    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.close()
            except sqlite3.Error:
                pass

    def __del__(self) -> None:  # pragma: no cover - 兜底释放
        try:
            self._conn.close()
        except Exception:
            pass

    def _execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            cursor = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cursor

    def _query(self, sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, tuple(params)).fetchall())

    # ---------------------------------------------------------------- 基线
    def baseline_load(self, task_id: str) -> Dict[str, Baseline]:
        rows = self._query("SELECT * FROM baseline WHERE task_id=?", (task_id,))
        result: Dict[str, Baseline] = {}
        for row in rows:
            result[row["path"]] = Baseline(
                path=row["path"],
                kind=row["kind"],
                l_size=row["l_size"] or 0,
                l_mtime=row["l_mtime"] or 0,
                l_hash=row["l_hash"] or "",
                r_etag=row["r_etag"] or "",
                r_size=row["r_size"] or 0,
                r_mtime=row["r_mtime"] or 0,
                updated=row["updated"] or 0,
            )
        return result

    def baseline_upsert(self, task_id: str, entries: Iterable[Baseline]) -> None:
        rows = [
            (
                task_id,
                item.path,
                item.kind,
                int(item.l_size or 0),
                int(item.l_mtime or 0),
                item.l_hash or "",
                item.r_etag or "",
                int(item.r_size or 0),
                int(item.r_mtime or 0),
                int(item.updated or time.time()),
            )
            for item in entries
        ]
        if not rows:
            return
        with self._lock:
            self._conn.executemany(
                "INSERT INTO baseline(task_id,path,kind,l_size,l_mtime,l_hash,r_etag,r_size,r_mtime,updated)"
                " VALUES(?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(task_id,path) DO UPDATE SET kind=excluded.kind, l_size=excluded.l_size,"
                " l_mtime=excluded.l_mtime, l_hash=excluded.l_hash, r_etag=excluded.r_etag,"
                " r_size=excluded.r_size, r_mtime=excluded.r_mtime, updated=excluded.updated",
                rows,
            )
            self._conn.commit()

    def baseline_delete(self, task_id: str, paths: Iterable[str]) -> None:
        items = [(task_id, str(p)) for p in paths]
        if not items:
            return
        with self._lock:
            self._conn.executemany("DELETE FROM baseline WHERE task_id=? AND path=?", items)
            self._conn.commit()

    def baseline_clear(self, task_id: str) -> None:
        self._execute("DELETE FROM baseline WHERE task_id=?", (task_id,))

    def baseline_count(self, task_id: str) -> int:
        rows = self._query("SELECT COUNT(*) AS n FROM baseline WHERE task_id=?", (task_id,))
        return int(rows[0]["n"]) if rows else 0

    # ---------------------------------------------------------------- 任务状态
    def state_get(self, task_id: str) -> Dict[str, Any]:
        rows = self._query("SELECT * FROM task_state WHERE task_id=?", (task_id,))
        if not rows:
            return {}
        row = rows[0]
        data = {key: row[key] for key in row.keys()}
        if data.get("detail"):
            try:
                data["detail"] = json.loads(data["detail"])
            except ValueError:
                data["detail"] = {}
        else:
            data["detail"] = {}
        return data

    def state_all(self) -> Dict[str, Dict[str, Any]]:
        result: Dict[str, Dict[str, Any]] = {}
        for row in self._query("SELECT * FROM task_state"):
            data = {key: row[key] for key in row.keys()}
            try:
                data["detail"] = json.loads(data.get("detail") or "{}")
            except ValueError:
                data["detail"] = {}
            result[row["task_id"]] = data
        return result

    def state_set(self, task_id: str, **fields: Any) -> None:
        allowed = {
            "last_run",
            "last_result",
            "last_error",
            "next_run",
            "files",
            "bytes",
            "duration",
            "detail",
        }
        payload = {k: v for k, v in fields.items() if k in allowed}
        if not payload:
            return
        if "detail" in payload and not isinstance(payload["detail"], str):
            payload["detail"] = json.dumps(payload["detail"], ensure_ascii=False)
        with self._lock:
            self._conn.execute("INSERT OR IGNORE INTO task_state(task_id) VALUES(?)", (task_id,))
            assignments = ", ".join("%s=?" % key for key in payload)
            self._conn.execute(
                "UPDATE task_state SET %s WHERE task_id=?" % assignments,
                tuple(payload.values()) + (task_id,),
            )
            self._conn.commit()

    # ---------------------------------------------------------------- 历史
    def history_add(
        self,
        task_id: str,
        op: str,
        path: str,
        size: int = 0,
        result: str = "ok",
        message: str = "",
        duration: float = 0.0,
    ) -> None:
        self._execute(
            "INSERT INTO history(ts, task_id, op, path, size, result, message, duration)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (int(time.time()), task_id, op, path, int(size or 0), result, message or "", float(duration or 0)),
        )

    def history_list(self, limit: int = 100, task_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if task_id:
            rows = self._query(
                "SELECT * FROM history WHERE task_id=? ORDER BY id DESC LIMIT ?", (task_id, int(limit))
            )
        else:
            rows = self._query("SELECT * FROM history ORDER BY id DESC LIMIT ?", (int(limit),))
        return [{key: row[key] for key in row.keys()} for row in rows]

    def history_prune(self, keep_days: int = 30) -> int:
        if int(keep_days) <= 0:
            cursor = self._execute("DELETE FROM history")
            return cursor.rowcount or 0
        cutoff = int(time.time()) - max(1, int(keep_days)) * 86400
        cursor = self._execute("DELETE FROM history WHERE ts < ?", (cutoff,))
        return cursor.rowcount or 0

    # ---------------------------------------------------------------- 本地哈希缓存
    def local_hash_get(self, task_id: str, path: str, size: int, mtime_ns: int) -> Optional[str]:
        rows = self._query(
            "SELECT md5 FROM local_hashes WHERE task_id=? AND path=? AND size=? AND mtime_ns=?",
            (task_id, path, int(size), int(mtime_ns)),
        )
        return rows[0]["md5"] if rows else None

    def local_hash_set(self, task_id: str, path: str, size: int, mtime_ns: int, md5: str) -> None:
        self._execute(
            "INSERT INTO local_hashes(task_id,path,size,mtime_ns,md5,updated) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(task_id,path) DO UPDATE SET size=excluded.size, mtime_ns=excluded.mtime_ns,"
            " md5=excluded.md5, updated=excluded.updated",
            (task_id, path, int(size), int(mtime_ns), md5, int(time.time())),
        )

    # ---------------------------------------------------------------- 调度
    def schedule_get(self, task_id: str) -> Tuple[int, int]:
        rows = self._query(
            "SELECT last_activity, auto_synced FROM task_schedule WHERE task_id=?", (task_id,)
        )
        if not rows:
            return 0, 0
        return int(rows[0]["last_activity"] or 0), int(rows[0]["auto_synced"] or 0)

    def schedule_reset(self, task_id: str, timestamp: Optional[int] = None) -> None:
        now = int(timestamp if timestamp is not None else time.time())
        self._execute(
            "INSERT INTO task_schedule(task_id,last_activity,auto_synced,updated) VALUES(?,?,0,?) "
            "ON CONFLICT(task_id) DO UPDATE SET last_activity=excluded.last_activity,"
            " auto_synced=0, updated=excluded.updated",
            (task_id, now, now),
        )

    def schedule_mark_auto(self, task_id: str) -> None:
        self._execute(
            "INSERT INTO task_schedule(task_id,last_activity,auto_synced,updated) VALUES(?,?,?,?) "
            "ON CONFLICT(task_id) DO UPDATE SET auto_synced=auto_synced+1, updated=excluded.updated",
            (task_id, int(time.time()), 1, int(time.time())),
        )

    def schedule_set_auto(self, task_id: str, value: int) -> None:
        """把自动同步计数推进到指定值（用于长时间空闲后避免连续补跑）。"""
        now = int(time.time())
        self._execute(
            "INSERT INTO task_schedule(task_id,last_activity,auto_synced,updated) VALUES(?,?,?,?) "
            "ON CONFLICT(task_id) DO UPDATE SET auto_synced=excluded.auto_synced, updated=excluded.updated",
            (task_id, now, max(0, int(value)), now),
        )

    def forget_schedule(self, task_id: str) -> None:
        self._execute("DELETE FROM task_schedule WHERE task_id=?", (task_id,))

    # ---------------------------------------------------------------- 冲突
    def conflict_add(
        self,
        task_id: str,
        path: str,
        local_path: str = "",
        remote_path: str = "",
        kind: str = "modify",
        note: str = "",
        status: str = "open",
    ) -> int:
        cursor = self._execute(
            "INSERT INTO conflicts(ts, task_id, path, local_path, remote_path, kind, status, note)"
            " VALUES(?,?,?,?,?,?,?,?)",
            (int(time.time()), task_id, path, local_path, remote_path, kind, status, note or ""),
        )
        return int(cursor.lastrowid or 0)

    def conflict_list(self, status: str = "open", limit: int = 200) -> List[Dict[str, Any]]:
        if status in ("all", "", "*"):
            rows = self._query("SELECT * FROM conflicts ORDER BY id DESC LIMIT ?", (int(limit),))
        else:
            rows = self._query(
                "SELECT * FROM conflicts WHERE status=? ORDER BY id DESC LIMIT ?", (status, int(limit))
            )
        return [{key: row[key] for key in row.keys()} for row in rows]

    def conflict_get(self, conflict_id: int) -> Optional[Dict[str, Any]]:
        rows = self._query("SELECT * FROM conflicts WHERE id=?", (int(conflict_id),))
        if not rows:
            return None
        return {key: rows[0][key] for key in rows[0].keys()}

    def conflict_resolve(self, conflict_id: int, status: str = "resolved", note: str = "") -> bool:
        cursor = self._execute(
            "UPDATE conflicts SET status=?, note=? WHERE id=?", (status, note or "", int(conflict_id))
        )
        return (cursor.rowcount or 0) > 0

    def conflict_count(self) -> int:
        rows = self._query("SELECT COUNT(*) AS n FROM conflicts WHERE status='open'")
        return int(rows[0]["n"]) if rows else 0

    # ---------------------------------------------------------------- 维护
    def forget_task(self, task_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM baseline WHERE task_id=?", (task_id,))
            self._conn.execute("DELETE FROM task_state WHERE task_id=?", (task_id,))
            self._conn.execute("DELETE FROM task_schedule WHERE task_id=?", (task_id,))
            self._conn.commit()

    def stats(self) -> Dict[str, Any]:
        def scalar(sql: str, params: Iterable[Any] = ()) -> int:
            rows = self._query(sql, params)
            return int(rows[0][0]) if rows else 0

        return {
            "baseline": scalar("SELECT COUNT(*) FROM baseline"),
            "history": scalar("SELECT COUNT(*) FROM history"),
            "conflicts": self.conflict_count(),
            "size_bytes": self.path.stat().st_size if self.path.exists() else 0,
        }
