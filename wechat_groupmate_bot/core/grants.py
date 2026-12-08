"""DSH 授权：哪些群被主人授权可以调用 DSH。持久化，直到主人收回。"""
from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass

_SCHEMA = """
CREATE TABLE IF NOT EXISTS dsh_grants (
    chat_id    TEXT PRIMARY KEY,
    chat_name  TEXT NOT NULL,
    granted_by TEXT NOT NULL,
    granted_at REAL NOT NULL
);
"""


@dataclass(frozen=True)
class Grant:
    chat_id: str
    chat_name: str
    granted_by: str
    granted_at: float


class GrantStore:
    """可以和 MemoryStore 共用同一个 SQLite 文件（各自一个连接）。"""

    def __init__(self, path: str = ":memory:") -> None:
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def grant(self, chat_id: str, chat_name: str, granted_by: str) -> bool:
        """授权；已经授权过返回 False。"""
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO dsh_grants (chat_id, chat_name, granted_by, granted_at) VALUES (?,?,?,?)",
                (chat_id, chat_name, granted_by, time.time()),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def revoke(self, chat_id: str) -> bool:
        """收回；本来就没授权返回 False。"""
        with self._lock:
            cur = self._conn.execute("DELETE FROM dsh_grants WHERE chat_id=?", (chat_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def is_granted(self, chat_id: str) -> bool:
        with self._lock:
            r = self._conn.execute("SELECT 1 FROM dsh_grants WHERE chat_id=?", (chat_id,)).fetchone()
        return r is not None

    def list(self) -> list[Grant]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT chat_id, chat_name, granted_by, granted_at FROM dsh_grants ORDER BY granted_at"
            ).fetchall()
        return [Grant(*r) for r in rows]
